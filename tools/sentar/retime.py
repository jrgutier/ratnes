"""Local capture-clock corrections for the long-run tracker."""
from __future__ import annotations

from collections import OrderedDict
from copy import copy
from dataclasses import dataclass


def record(track, first, step, shift, confirmations):
    track.drift_steps += shift
    track.slips += abs(shift)
    event = dict(video_frame=track.options.skip + first, step=step, shift=shift,
                 drift=track.drift_steps, preview_matches=confirmations)
    track.stats.setdefault("clock_edits", []).append(event)


@dataclass
class Edit:
    previous: list
    replacement: list

    def changes(self):
        """Report each change in offset at the first picture it affects."""
        if self.previous:
            yield self.previous[0], -1, -1
            if self.replacement:
                yield self.replacement[0][0], 0, 1
        elif self.replacement[0]:
            yield self.replacement[1][0], 1, 1
        else:
            shift = len(self.replacement) - 1
            yield self.replacement[-1][0], shift, shift

    def apply(self, track, step, confirmations):
        groups = track.matcher.groups
        for first, offset, shift in self.changes():
            record(track, first, step + offset, shift, confirmations)
        groups[step - 1].extend(self.previous)
        groups[step:step + 1] = self.replacement
        track.n = len(groups)


def prefix(matcher, group, video):
    for i, index in enumerate(group):
        if matcher.measure([index], video) is None:
            return i
    return len(group)


def proposals(track, step, current):
    group = track.matcher.groups[step]
    bound = track.options.jitter
    if track.drift_steps > -bound:
        count = prefix(track.matcher, group, track.last_video)
        if count:
            rest = [group[count:]] if count < len(group) else []
            yield Edit(group[:count], rest)
    if track.drift_steps < bound and len(group) > 1:
        # Two observations rounded to a single row can straddle a transition.
        count = prefix(track.matcher, group, current)
        if 0 < count < len(group):
            yield Edit([], [group[:count], group[count:]])
    for distance in range(1, min(3, bound - track.drift_steps) + 1):
        yield Edit([], [[] for _ in range(distance)] + [group])


def score(track, step, held, forecast, edit):
    # Reuse the same short continuation for every proposed clock. A gap
    # contributes zero evidence. Never drop a picture from the comparison.
    matches = min(3, len(edit.previous))
    tail = edit.replacement + track.matcher.groups[step+1:step+9]
    for offset, indices in enumerate(tail):
        if matches >= 3:
            break
        if not indices:
            continue
        while len(forecast) <= offset:
            video = track.draw(held)
            if video is None:
                return 0
            forecast.append(video)
        if track.matcher.measure(indices, forecast[offset]) is None:
            break
        matches += len(indices)
    return min(matches, 3)


def adjust(track, step, held, current):
    """Prefer the smallest clock change explaining the most nearby pictures."""
    if step <= track.options.lead or not track.matcher.groups[step]:
        return False
    best, count = None, 0
    forecast = [current]
    for edit in proposals(track, step, current):
        matches = score(track, step, held, forecast, edit)
        if track.failure:
            return False
        if matches > count:
            best, count = edit, matches
            if matches == 3:
                break
    if best is None:
        return revisit_gap(track, step)
    if (track.options.rescue and count == 1 and best.previous
            and static_change(track, step)):
        return True
    if track.failure:
        return False
    best.apply(track, step, count)
    return True


def static_change(track, step):
    """A static shot gives little support to repeatedly moving the same observation back."""
    if step < 8:
        return False
    groups = track.matcher.groups
    for group in groups[step-8:step]:
        if not group or track.matcher.measure(group, track.last_video) is None:
            return False
    # Try a local control correction on the unchanged clock before calling
    # another indistinguishable picture a repeat.
    moves = track.proposals(step)
    extra = 0
    if track.options.lookahead:
        # The next visible transition can disambiguate a hidden second
        # press. Preview through that transition without committing it.
        for j in range(step + 1, min(track.n, step + 25)):
            if track.matcher.measure(groups[j], track.last_video) is None:
                from itertools import chain
                from .long_hold import retap
                extra = j - step
                moves = chain(moves, retap(track, step))
                break
    result = track.repair(step, moves, extra_preview=extra)
    if result is None:
        return False
    track.replace(*result)
    return True


def revisit_gap(track, step):
    """A repeated picture can also coincide with a spurious timestamp gap."""
    groups = track.matcher.groups
    if groups[step - 1]:
        return False
    indices = groups[step]
    earliest = max(track.options.lead, next(iter(track.checkpoints)),
                   step - track.drift_steps - track.options.jitter)
    for j in range(step - 1, earliest - 1, -1):
        choices = [track.pads[j]] if groups[j] else track.choices(track.pads[j])
        for pad in choices:
            if pad == track.pads[j] and j == step - 1:
                continue
            track.machine.restore(track.checkpoints[j][0])
            video = track.draw(pad)
            if video is None:
                return False
            if track.matcher.measure(indices, video) is None:
                continue
            record(track, indices[0], j, j - step, len(indices))
            groups[j].extend(indices)
            del groups[j + 1:step + 1]
            track.n = len(groups)
            track.replace(j, [pad])
            return True
        if groups[j]:
            break
    return False


def change_across_gap(track, step, held):
    """An input edge and one or more missing pictures may coincide."""
    if step <= track.options.lead:
        return False
    group = track.matcher.groups[step]
    for distance in range(1, min(3, track.options.jitter - track.drift_steps) + 1):
        # Prefer continuing the old hold over the unobserved interval.
        for late in (True, False):
            for pad in track.choices(held):
                if pad == held:
                    continue
                pads = [held if late else pad] * distance + [pad]
                track.machine.restore(track.checkpoints[step][0])
                for choice in pads:
                    video = track.draw(choice)
                    if video is None:
                        return False
                if track.matcher.measure(group, video) is not None:
                    edit = Edit([], [[] for _ in range(distance)] + [group])
                    edit.apply(track, step, len(group))
                    track.replace(step, pads)
                    return True
    return delayed_change(track, step)


def delayed_change(track, step):
    """A dropped picture can hide the first response to an earlier input."""
    groups = track.matcher.groups
    current = groups[step]
    for distance in range(1, min(3, track.options.jitter - track.drift_steps) + 1):
        # Temporarily move the observation, preserving its identity in
        # the match cache. Lookahead uses the corresponding shifted clock.
        groups[step:step] = [[] for _ in range(distance)]
        track.n += distance
        try:
            moves = ((i, pads + [pads[-1]] * distance) for i, pads in track.proposals(step))
            fix = track.repair(step + distance, moves)
        finally:
            del groups[step:step + distance]
            track.n -= distance
        if track.failure:
            return False
        if fix is not None:
            edit = Edit([], [[] for _ in range(distance)] + [current])
            edit.apply(track, step, len(current))
            track.replace(*fix)
            return True
    return False


def flat_run(track, step):
    """Short runs of repeated pictures can immediately follow an equally large gap."""
    groups = track.matcher.groups
    if step <= track.options.lead or len(groups[step]) != 1:
        return 0
    similar = getattr(track.matcher, "similar", None)
    if not similar:
        return 0
    index = groups[step][0]
    if not groups[step - 1] or similar(groups[step - 1][-1], index):
        return 0
    last = step
    while last + 1 < len(groups):
        after = groups[last + 1]
        if len(after) != 1 or not similar(index, after[0]):
            break
        last += 1
        if last - step > min(3, track.options.jitter - track.drift_steps):
            return 0
    return last - step


def changes_before_gap(track, step, length):
    """Try two recent changes, including a one-row tap immediately before a hold."""
    from itertools import islice
    first = max(next(iter(track.checkpoints)), step - 6)
    options = list(islice(track.choices(track.held()), 16))
    for a in options:
        for b in options:
            if a == b:
                continue
            for i in range(step - 2, first - 1, -1):
                yield i, [a] + [b] * (step + length - i)
            for i in range(step - 1, first - 1, -1):
                yield i, [a] * (step - i) + [b] * (length + 1)


def stutter(track, step):
    """Test a burst of drops and repeats as one move, keeping the clock beyond it."""
    count = flat_run(track, step)
    if not count:
        return False
    end = step + count
    groups = track.matcher.groups
    original = groups[step:end + 1]
    indices = [g[0] for g in original]
    groups[step:end + 1] = [[] for _ in range(count)] + [indices]
    fix = None
    try:
        moves = changes_before_gap(track, step, count)
        fix = track.repair(end, moves, verified=step)
    finally:
        if not fix:
            groups[step:end + 1] = original
    if not fix:
        return False
    for j, index in enumerate(indices):
        record(track, index, end, -1 if j else count, len(indices))
    track.stats["stutters"] = track.stats.get("stutters", 0) + 1
    track.replace(*fix)
    return True


def undo_gap(track, end):
    """Retry a recent insertion as an input error, keeping every picture."""
    events = track.stats.get("clock_edits")
    if not events:
        return False
    event = events[-1]
    start, count = event["step"], event["shift"]
    groups = track.matcher.groups
    first = next(iter(track.checkpoints))
    # Edit.apply reports the first affected picture at its destination.
    # The gap starts *before* that row. A test or caller may also supply
    # the gap's first empty row directly.
    if 0 <= start < len(groups) and groups[start]:
        start -= count
    if count <= 0 or start < first or not count < end - start <= 8:
        return False
    if any(groups[start:start + count]) or not groups[start + count]:
        return False
    if groups[start + count][0] + track.options.skip != event["video_frame"]:
        return False
    from .long_hold import after_tap, combined, endings, pulse_lengths, two_edges

    def retry():
        yield start, track.pads[start + count:] + [track.held()]
        yield from pulse_lengths(track, end - count, start)
        for moves in (endings(track, end), combined(track, end), track.proposals(end),
                      after_tap(track, end), two_edges(track, end)):
            for i, pads in moves:
                if i <= start:
                    yield i, pads[:start - i] + pads[start - i + count:]
        yield from earlier_holds(track, end - count, start)
        yield from at_first_slip(track, start, end - count)

    # All candidate starts precede the gap, so their old checkpoints
    # remain valid even while the observation clock is being revised.
    del groups[start:start + count]
    track.n -= count
    chosen = None
    try:
        chosen = track.repair(end - count, retry(), verified=start)
    finally:
        if chosen is None:
            groups[start:start] = [[] for _ in range(count)]
            track.n += count
    if chosen is None:
        return False
    track.drift_steps -= count
    track.slips -= count
    events.pop()
    track.stats["withdrawn_gaps"] = track.stats.get("withdrawn_gaps", 0) + 1
    track.replace(*chosen)
    return True

def earlier_holds(track, end, latest):
    """Revisit a sustained hold, particularly one that began after a long pause."""
    from .long_hold import pulse_lengths, transient_release
    yield from pulse_lengths(track, end, latest)
    yield from transient_release(track, end, latest)
    first = max(next(iter(track.checkpoints)), latest - 63)
    path = track.pads
    if latest < first:
        return
    starts = []
    for i in range(latest, first, -1):
        if i < len(path) and path[i] != path[i - 1]:
            if path[max(first, i - 8):i] == [path[i - 1]] * min(8, i - first):
                starts.extend((i, i - 1))
    starts.extend(range(latest, max(first - 1, latest - 16), -1))
    starts.extend(range(latest - 16, first - 1, -8))
    starts.extend((first, first + 1))
    for i in dict.fromkeys(starts):
        if first <= i <= min(latest, end):
            held = path[i] if i < len(path) else track.held()
            for pad in track.choices(held):
                yield i, [pad] * (end - i + 1)


def at_first_slip(track, start, end):
    """On the original clock, revisit a pair of changes near the first bad prediction."""
    from .long_hold import after_tap, coast_into_turn, two_edges
    from .rescue import turns
    if start > end:
        return
    # Ignore guesses from the slipped portion. Their checkpoints may
    # refer to different rows. The trials themselves run on the full
    # machine and must satisfy all newly reassigned observations.
    guide = copy(track)
    guide.pads = track.pads[:start]
    guide.checkpoints = OrderedDict((i, p) for i, p in track.checkpoints.items() if i <= start)
    for generate in (turns, coast_into_turn, two_edges, after_tap):
        for i, moves in generate(guide, start):
            yield i, moves + [moves[-1]] * (end - start)


def original_groups(track, end, burst):
    """Undo a burst in a scratch interval, leaving earlier observations fixed."""
    groups = track.matcher.groups
    first = min(e["video_frame"] for e in burst) - track.options.skip
    drift = burst[0]["drift"] - burst[0]["shift"]
    last = end + drift - track.drift_steps
    start = min(track.nominal[first] + drift, min(e["step"] for e in burst))
    if not next(iter(track.checkpoints)) <= start <= min(end, last):
        return None
    target = [[] for _ in range(last - start + 1)]
    previous = start
    for step in range(start, end + 1):
        for i in groups[step]:
            j = step if i < first else track.nominal[i] + drift
            if not previous <= j <= last:
                return None
            target[j - start].append(i)
            previous = j
    if previous != last or target == groups[start:end + 1]:
        return None
    return start, target, drift


def retry_burst(track, end):
    """A wrong early input may look like several rapid frame drops and repeats."""
    events = track.stats.get("clock_edits")
    groups = track.matcher.groups
    if not events or not groups[end]:
        return False
    recent = track.options.skip + groups[end][-1] - 12
    cut = len(events)
    while cut and events[cut - 1]["video_frame"] >= recent:
        cut -= 1
    if len(events) - cut < 2:
        return False
    burst = events[cut:]
    trial = original_groups(track, end, burst)
    if trial is None:
        return False
    start, replacement, drift = trial
    original = groups[start:end + 1]
    last = start + len(replacement) - 1
    groups[start:end + 1] = replacement
    track.n = len(groups)
    result = None
    try:
        from itertools import chain
        moves = chain(earlier_holds(track, last, start), at_first_slip(track, start, last))
        result = track.repair(last, moves, verified=start)
    finally:
        if result is None:
            groups[start:last + 1] = original
            track.n = len(groups)
    if result is None:
        return False
    track.slips -= sum(abs(e["shift"]) for e in burst)
    track.drift_steps = drift
    del events[cut:]
    track.stats["withdrawn_edits"] = track.stats.get("withdrawn_edits", 0) + len(burst)
    track.replace(*result)
    return True
