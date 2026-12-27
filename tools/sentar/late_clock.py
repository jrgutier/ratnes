"""Reconsider a repeat or a gap that first becomes visible much later."""
from __future__ import annotations


def positions(track, end):
    """Try boundaries at earlier input changes, then one row on either side."""
    first = max(next(iter(track.checkpoints)), track.options.lead, end - 127)
    path = track.pads
    changes = [i for i in range(end - 7, first, -1) if path[i - 1] != path[i]]
    seen = set()
    groups = track.matcher.groups
    for offset in (0, -1, 1):
        for i in changes[:16]:
            j = i + offset
            if j in seen or not first < j < end or not groups[j - 1] or not groups[j]:
                continue
            seen.add(j)
            yield j


def in_bounds(track, step, shift):
    """Check every later drift, including any from existing timing edits."""
    groups = track.matcher.groups
    bound = track.options.jitter
    # From the end of the checked prefix to the last requested picture
    # the clock follows the original schedule plus the current drift.
    if abs(track.drift_steps + shift) > bound:
        return False
    for k in range(step, len(track.pads)):
        for index in groups[k]:
            if abs(k + shift - track.nominal[index]) > bound:
                return False
    return True


def update(track, changed, preview):
    """Recover the actual shifts in order. An earlier edit can cancel a later one."""
    from .retime import record
    previous = {e["video_frame"]: e for e in track.stats.get("clock_edits", ())}
    track.stats["clock_edits"] = []
    track.drift_steps = 0
    track.slips = 0
    for step, group in enumerate(track.matcher.groups):
        for index in group:
            shift = step - track.nominal[index] - track.drift_steps
            if not shift:
                continue
            old = previous.get(index + track.options.skip, {})
            count = preview if index == changed else old.get("preview_matches", 0)
            record(track, index, step, shift, count)
    track.stats["retimed_windows"] = track.stats.get("retimed_windows", 0) + 1


def trial(track, end, pivot, shift):
    """Move a clock boundary and the adjacent pad together. Check the complete suffix."""
    groups = track.matcher.groups
    start = pivot - 1
    before, after = groups[start:pivot + 1]
    revised = [before + after] if shift < 0 else [before, [], after]
    a, b = track.pads[start:pivot + 1]
    tail = track.pads[pivot + 1:] + [track.held()]
    groups[start:pivot + 1] = revised
    track.n += shift
    accepted = None
    try:
        stop = end + shift + 1
        target = min(track.n, stop + track.options.lookahead)
        for pad in dict.fromkeys((b, a)):
            moves = ([pad] if shift < 0 else [a, pad, b]) + tail
            reached = track.evaluate(start, moves, target, 0, [], start)
            if track.failure:
                return False
            if reached == target:
                accepted = moves
                break
    finally:
        if accepted is None:
            groups[start:start + len(revised)] = [before, after]
            track.n -= shift
    if accepted is None:
        return False
    matches = sum(len(g) for g in groups[stop - 1:target])
    update(track, after[0], matches)
    track.replace(start, accepted)
    return True


def revisit(track, end):
    """Require every reassigned picture to fit, including the held-input preview."""
    for pivot in positions(track, end):
        for shift in (-1, 1):
            if in_bounds(track, pivot, shift) and trial(track, end, pivot, shift):
                return True
            if track.failure:
                return False
    return False

def placements(schedule, domains, nominal):
    """Minimize absolute clock edits, then movement. Keep the two endpoints fixed."""
    best = {}
    baseline = 0
    previous = None
    for (row, index), choices in zip(schedule, domains):
        if previous is not None:
            baseline += abs(row - nominal[index] - previous)
        previous = row - nominal[index]
        following = {}
        for target in choices:
            drift = target - nominal[index]
            if not best:
                following[target] = (0, 0, [target])
                continue
            candidates = [(cost + abs(drift - (k - nominal[index - 1])),
                           motion + abs(row - target), rows + [target])
                          for k, (cost, motion, rows) in best.items() if k <= target]
            if candidates:
                following[target] = min(candidates)
        if not following:
            return None
        best = following
    cost, _, rows = min(best.values())
    return rows if cost <= baseline else None


def realign(track, first, end, frames):
    """Every picture must still match. Only move internal observations up to two rows."""
    groups = track.matcher.groups
    schedule = [(k, i) for k in range(first, end + 1) for i in groups[k]]
    if len(schedule) < 3 or len(schedule) > 64:
        return None
    domains = []
    for row, index in schedule:
        low, high = max(first, row - 2), min(end, row + 2)
        if row == schedule[0][0] or row == end:
            low = high = row
        choices = [j for j in range(low, high + 1)
                   if abs(j - track.nominal[index]) <= track.options.jitter
                   and track.matcher.measure([index], frames[j-first]) is not None]
        if not choices:
            return None
        domains.append(choices)
    rows = placements(schedule, domains, track.nominal)
    if rows is None:
        return None
    revised = [[] for _ in frames]
    for (_, index), step in zip(schedule, rows):
        revised[step - first].append(index)
    return revised


def releases(track, i, change):
    """Preserve the other controls, then try lifting the first new action after one row."""
    pads = change + track.pads[i + len(change):] + [track.held()]
    yield pads
    for k in range(len(change), min(len(pads) - 1, len(change) + 6)):
        added = (pads[k] & ~pads[k-1]) & 0x0303
        if not added:
            continue
        stop = k + 1
        while stop < len(pads) and pads[stop] & added:
            stop += 1
        early = [pad & ~added for pad in pads[k+1:stop]]
        if early and all(p in track.allowed for p in early):
            yield pads[:k+1] + early + pads[stop:]
        break


def balance(track, end):
    """Retry a release that might have caused a cancelling pair of timing changes."""
    from .long_hold import coast_length
    first = max(next(iter(track.checkpoints)), end - 14, track.options.lead)
    events = track.stats.get("clock_edits", ())
    if len(events) < 2 or not track.matcher.groups[end]:
        return False
    a, b = events[-2:]
    if a["step"] <= first or a["shift"] + b["shift"] != 0:
        return False
    for i, change in coast_length(track, first):
        for pads in releases(track, i, change):
            track.machine.restore(track.checkpoints[i][0])
            frames = []
            for j, pad in enumerate(pads, i):
                video = track.draw(pad)
                if track.failure:
                    return False
                if j >= first:
                    frames.append(video)
                elif track.matcher.compare(j, video) is None:
                    break
            if len(frames) != end + 1 - first:
                continue
            revised = realign(track, first, end, frames)
            if revised is None:
                continue
            track.matcher.groups[first:end+1] = revised
            update(track, None, 0)
            track.replace(i, pads)
            track.stats["balanced_windows"] = track.stats.get("balanced_windows", 0) + 1
            return True
    return False
