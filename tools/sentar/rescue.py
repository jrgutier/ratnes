"""Reopen a short suffix when a single edit cannot explain a mismatch."""
from __future__ import annotations

from dataclasses import dataclass

from .search import HORIZONTAL, VERTICAL, opposing


def nudge(pad, axis, allowed):
    """Move one axis or release it, leaving every other button untouched."""
    for value in (0, axis & -axis, axis & (axis - 1)):
        revised = (pad & ~axis) | value
        if revised != pad and revised in allowed:
            yield revised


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


def extend(track, prefix, i, pad):
    """Require this row to match. Rank by how far the held input keeps working."""
    track.machine.restore(prefix.state)
    if track.try_step(i, pad) is None:
        return None
    state = track.machine.save()
    j = i + 1
    while j < min(track.n, i + 1 + track.options.lookahead):
        if track.try_step(j, pad) is None:
            break
        j += 1
    return prefix.child(state, pad, j - i - 1)


def axes(track, end, width):
    """Revisit a longer window by keeping every button except one directional axis fixed."""
    start = max(next(iter(track.checkpoints)), end - 47)
    if end - start < 16:
        return None
    for axis in (HORIZONTAL, VERTICAL, HORIZONTAL << 8, VERTICAL << 8):
        if not any(p & axis for p in track.pads[start:]):
            continue
        track.stats["axis_windows"] = track.stats.get("axis_windows", 0) + 1
        result = reopen(track, end, width, axis)
        if result or track.failure:
            return result
    return None


def reopen(track, end, width, axis=0):
    """Retry a short stretch of rapid changes with several histories alive at once."""
    start = max(next(iter(track.checkpoints)), end - (47 if axis else 15))
    held = track.pads[start - 1] if start else track.options.previous_pad
    frontier = [Branch(track.checkpoints[start][0], [], held)]
    for step in range(start, end + 1):
        frontier = advance(track, frontier, step, width, axis)
        if not frontier:
            return None
    return start, frontier[0].pads


def axis_choices(allowed, current, last, axis):
    """At most four values to sort, even with a large two-player alphabet."""
    values = [current, (current & ~axis) | axis, *nudge(current, axis, allowed)]
    return sorted(set(values) & allowed, key=lambda choice: (
        opposing(choice), bin(last ^ choice).count("1"), bin(choice).count("1"), choice))


def advance(track, frontier, step, width, axis):
    best = {}
    current = track.pads[step] if step < len(track.pads) else track.held()
    for parent in frontier:
        pads = axis_choices(track.allowed, current, parent.last, axis) if axis else track.choices(parent.last)
        for pad in pads:
            trial = extend(track, parent, step, pad)
            if track.failure:
                return []
            if trial is None:
                continue
            peak = len(track.checkpoints) + len(frontier) + len(best) + 1
            track.stats["peak_states"] = max(track.stats["peak_states"], peak)
            if trial.state not in best or trial.rank() < best[trial.state].rank():
                best[trial.state] = trial
            if len(best) > width:
                del best[max(best.values(), key=Branch.rank).state]
            del trial
    return sorted(best.values(), key=Branch.rank)
