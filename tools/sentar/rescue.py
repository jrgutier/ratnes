"""Reopen a short suffix when a single edit cannot explain a mismatch."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256

from .search import HORIZONTAL, VERTICAL, opposing


def nudge(pad, axis, allowed):
    """Move one axis or release it, leaving every other button untouched."""
    for value in (0, axis & -axis, axis & (axis - 1)):
        revised = (pad & ~axis) | value
        if revised != pad and revised in allowed:
            yield revised


def turns(track, end):
    """A turn may include a short neutral interval and a button release."""
    first = next(iter(track.checkpoints))
    path = [*track.pads, track.held()]
    for pivot in range(end - 1, max(first, end - 10), -1):
        before, after = path[pivot - 1:pivot + 1]
        for axis in (HORIZONTAL, VERTICAL, HORIZONTAL << 8, VERTICAL << 8):
            if (before ^ after) & axis != axis or not before & axis or not after & axis:
                continue
            for base in dict.fromkeys((before & ~axis, *track.subsets(before & ~axis), 0)):
                resume = base | (after & axis)
                if base not in track.allowed or resume not in track.allowed:
                    continue
                for delta in (0, -1, 1, -2, 2, -3, 3):
                    turn = pivot + delta
                    if turn <= first or turn > end:
                        continue
                    for start in range(min(turn, pivot) - 1, max(first - 1, turn - 17), -1):
                        if path[start] != before:
                            break
                        yield start, [base] * (turn - start) + [resume] * (end - turn + 1)


def drift(track, end):
    """Two short direction changes around a long hold can matter much later."""
    first = next(iter(track.checkpoints))
    path = [*track.pads, track.held()]
    stop = len(path)
    for pivot in range(end, first, -1):
        if path[pivot] == path[pivot - 1]:
            continue
        length, stop = stop - pivot, pivot
        if length < 16:
            continue
        for axis in (HORIZONTAL, VERTICAL, HORIZONTAL << 8, VERTICAL << 8):
            for gap in (1, 2, 3):
                for start in range(max(first, pivot - gap), pivot + 1):
                    j = start + gap
                    for a in nudge(path[start], axis, track.allowed):
                        for b in nudge(path[j], axis, track.allowed):
                            yield start, [a, *path[start + 1:j], b, *path[j + 1:]]


@dataclass
class Branch:
    state: bytes
    pads: list
    last: int
    changes: int = 0
    chords: int = 0
    buttons: int = 0
    forecast: int = 0

    def rank(self):
        return (-self.forecast, self.chords, self.changes, self.buttons, self.last)

    def child(self, state, pad, forecast):
        return Branch(state, self.pads + [pad], pad, self.changes + bin(pad ^ self.last).count("1"),
                      self.chords + opposing(pad), self.buttons + bin(pad).count("1"), forecast)


def extend(track, prefix, i, pad, guide):
    """Require this row to match. Only the score depends on the forecast."""
    track.machine.restore(prefix.state)
    if track.try_step(i, pad) is None:
        return None
    state = track.machine.save()
    j = i + 1
    while j < min(track.n, i + 1 + track.options.lookahead):
        future = guide[min(j, len(guide) - 1)] if guide else pad
        if track.try_step(j, future) is None:
            break
        j += 1
    branch = prefix.child(state, pad, j - i - 1)
    # In the guided beam, reserve slots for different predicted futures.
    # This only prunes guesses. The real child state is always the one
    # immediately after the chosen pad and must pass every later test.
    key = (j, sha256(track.machine.save()).digest()) if guide else state
    return key, branch


def axes(track, end, width):
    """Revisit directional movement while preserving the known action buttons."""
    start = max(next(iter(track.checkpoints)), end - 47)
    if end - start < 16:
        return None
    if track.options.jitter:
        for port in (0, 8):
            result = crossing(track, start, end, width, port)
            if result or track.failure:
                return result
    for axis in (HORIZONTAL, VERTICAL, HORIZONTAL << 8, VERTICAL << 8):
        if not any(p & axis for p in track.pads[start:]):
            continue
        track.stats["axis_windows"] = track.stats.get("axis_windows", 0) + 1
        result = reopen(track, end, width, axis)
        if result or track.failure:
            return result
    return None


def turn_row(path, first, end, axis):
    """Find a one-step reversal with a short pause possible on either side."""
    for i in range(end - 5, max(first + 3, end - 48), -1):
        direction = path[i] & axis
        if not direction or direction == axis:
            continue
        approach = direction ^ axis
        before = next((p & axis for p in reversed(path[i - 4:i]) if p & axis), 0)
        after = next((p & axis for p in path[i + 1:i + 5] if p & axis), 0)
        if before == after == approach:
            return i
    return None


def coast_choices(path, step, pivot, axis, allowed):
    """Allow new pauses before the reversal and adjust existing pauses after it."""
    pad = path[step]
    direction = pad & axis
    neighbors = [path[step - 1] & axis, path[step + 1] & axis]
    if direction and (direction not in neighbors or (step >= pivot and all(neighbors))):
        return [pad]
    base = pad & ~axis
    choices = [pad, base]
    if not direction:
        for j, sign in enumerate((-1, 1)):
            heading = neighbors[j]
            if heading and heading == path[step + 2 * sign] & axis:
                choices.append(base | heading)
    return [p for p in dict.fromkeys(choices) if p in allowed]


def coast(track, end, width):
    """Recover a brief change in speed without re-solving the jump or the facing."""
    first = next(iter(track.checkpoints))
    guide = track.pads + [track.held()] * 3
    for axis in (HORIZONTAL, VERTICAL, HORIZONTAL << 8, VERTICAL << 8):
        pivot = turn_row(guide, first, end, axis)
        if pivot is None:
            continue
        start = max(2, first, pivot - 8)
        frontier = [Branch(track.checkpoints[start][0], [], guide[start - 1])]
        for i in range(start, end + 1):
            pads = coast_choices(guide, i, pivot, axis, track.allowed)
            frontier = advance(track, frontier, i, width, axis, guide, pads)
            if not frontier:
                break
        if track.failure:
            return None
        if frontier:
            track.stats["coasting_turns"] = track.stats.get("coasting_turns", 0) + 1
            return start, frontier[0].pads
    return None


def crossing(track, first, end, width, port):
    """Revisit the approach to a change of axis, including the last action release."""
    guide = [*track.pads, track.held()]
    horizontal, vertical = HORIZONTAL << port, VERTICAL << port
    axes = horizontal | vertical
    if not all(any(p & axis for p in guide[first:]) for axis in (horizontal, vertical)):
        return None
    # A release after a sustained press is a useful landmark. Skip
    # isolated taps and keep the approach just before the release.
    start = first
    for i in range(end - 8, first + 2, -1):
        if guide[i - 3] & guide[i - 2] & guide[i - 1] & ~guide[i] & (3 << port):
            start = max(first, i - 4)
            break
    track.stats["crossings"] = track.stats.get("crossings", 0) + 1
    held = guide[start - 1] if start else track.options.previous_pad
    frontier = [Branch(track.checkpoints[start][0], [], held)]
    for step in range(start, end + 1):
        # Vary both axes only near moves that involve both. A long
        # approach along a single axis needs far fewer branches.
        nearby = guide[max(first, step - 12):step + 13]
        active = sum(axis for axis in (horizontal, vertical) if any(p & axis for p in nearby))
        frontier = advance(track, frontier, step, width, active or axes, guide)
        if not frontier:
            return None
    return start, frontier[0].pads


def reopen(track, end, width, axis=0):
    """Retry a short stretch of rapid changes with several histories alive at once."""
    rows = 48 if axis else track.options.rescue_window
    start = max(next(iter(track.checkpoints)), end + 1 - rows)
    held = track.pads[start - 1] if start else track.options.previous_pad
    frontier = [Branch(track.checkpoints[start][0], [], held)]
    guided = track.seed or track.options.jitter
    guide = [*track.pads, track.held()] if guided and not axis else None
    for step in range(start, end + 1):
        frontier = advance(track, frontier, step, width, axis, guide)
        if not frontier:
            return None
    # Dense changes may expose the wrong tie within a few more rows.
    # Advance from all the surviving states before committing one. Only
    # the best pad sequence is needed if the next layer has no survivors.
    best = frontier[0].pads
    for step in range(end + 1, min(track.n, end + 1 + track.options.rescue_ahead)):
        depth = min(track.n - step, 1 + track.options.lookahead)
        cost = len(frontier) * len(track.allowed) * depth
        # Leave enough room for Track.repair to replay and score the choice.
        reserve = end - start + 1 + track.options.lookahead
        if track.stats["trials"] + cost + reserve > track.options.max_trials:
            break
        frontier = advance(track, frontier, step, width, 0, None)
        if not frontier:
            break
        best = frontier[0].pads
        track.stats["rescue_ahead_rows"] = track.stats.get("rescue_ahead_rows", 0) + 1
    return start, best


def axis_choices(allowed, current, last, axis):
    """At most sixteen choices, even with a large two-player alphabet."""
    base = current & ~axis
    values = []
    bits = axis
    while True:
        if base | bits in allowed:
            values.append(base | bits)
        if not bits:
            break
        bits = (bits - 1) & axis
    return sorted(values, key=lambda choice: (
        opposing(choice), bin(last ^ choice).count("1"), bin(choice).count("1"), choice))


def advance(track, frontier, step, width, axis, guide, controls=None):
    best = {}
    current = track.pads[step] if step < len(track.pads) else track.held()
    for parent in frontier:
        pads = controls
        if pads is None:
            pads = axis_choices(track.allowed, current, parent.last, axis) if axis else track.choices(parent.last)
        for pad in pads:
            result = extend(track, parent, step, pad, guide)
            if track.failure:
                return []
            if result is None:
                continue
            key, trial = result
            peak = track.retained() + len(frontier) + len(best) + 1
            track.stats["peak_states"] = max(track.stats["peak_states"], peak)
            if key not in best or trial.rank() < best[key].rank():
                best[key] = trial
            if len(best) > width:
                del best[max(best, key=lambda k: best[k].rank())]
            del trial, key, result
    return sorted(best.values(), key=Branch.rank)
