"""Reopen a short suffix when a single edit cannot explain a mismatch."""
from __future__ import annotations

from dataclasses import dataclass

from .search import opposing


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


def reopen(track, end, width):
    """Retry a short stretch of rapid changes with several histories alive at once."""
    start = max(next(iter(track.checkpoints)), end - 15)
    held = track.pads[start - 1] if start else track.options.previous_pad
    frontier = [Branch(track.checkpoints[start][0], [], held)]
    for step in range(start, end + 1):
        best = {}
        for parent in frontier:
            for pad in track.choices(parent.last):
                trial = extend(track, parent, step, pad)
                if track.failure:
                    return None
                if trial is None:
                    continue
                peak = len(track.checkpoints) + len(frontier) + len(best) + 1
                track.stats["peak_states"] = max(track.stats["peak_states"], peak)
                other = best.get(trial.state)
                if other is None or trial.rank() < other.rank():
                    best[trial.state] = trial
                if len(best) > width:
                    worst = max(best.values(), key=Branch.rank)
                    del best[worst.state]
        if not best:
            return None
        frontier = sorted(best.values(), key=Branch.rank)
    return start, frontier[0].pads
