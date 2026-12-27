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
