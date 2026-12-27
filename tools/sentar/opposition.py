"""Can simultaneous directions be removed together without changing the sampled replay?"""
from __future__ import annotations

from copy import copy
from dataclasses import dataclass
from itertools import product
import sys

from .emulator import format_input
from .search import HORIZONTAL, VERTICAL, extend, opposing

AXES = (HORIZONTAL, VERTICAL, HORIZONTAL << 8, VERTICAL << 8)


def variants(pad):
    """For each opposing pair keep both, either, or neither. Never add a button."""
    axes = [axis for axis in AXES if pad & axis == axis]
    for removed in product(*[(0, axis & -axis, axis & (axis - 1), axis) for axis in axes]):
        yield pad ^ sum(removed)


@dataclass
class Paths:
    chain: bytes = b""
    edits: tuple = ()
    rows: int = 0
    pairs: int = 0
    removed: int = 0
    ways: int = 1
    required: int = 0

    def rank(self):
        return self.rows, self.pairs, self.removed

    def advance(self, i, flag, original, pad, video):
        count = sum(pad & axis == axis for axis in AXES) if flag else 0
        edits = self.edits if original == pad else self.edits + ((i, pad),)
        return Paths(extend(self.chain, video), edits, self.rows + bool(count), self.pairs + count,
                     self.removed + bin(original ^ pad).count("1"), self.ways,
                     self.required | (flag if count else 0))

    def combine(self, other):
        # All merged histories see exactly the same set of future continuations.
        best = self if self.rank() <= other.rank() else other
        best.required = self.required & other.required
        best.ways = self.ways + other.ways
        return best


class Removal:
    """Track all surviving states, counting paths and remembering a minimum-cost witness."""

    def __init__(self, machine, initial, solution, matcher, options):
        self.machine = machine
        self.original = solution
        self.options = options
        self.observed = {i for i, group in zip(solution.alignment, matcher.groups) if group}
        self.conflicts = [i for i, pad in enumerate(solution.pads) if opposing(pad)]
        self.frontier = {initial: Paths()}
        self.baseline = initial
        self.chain = b""
        self.trials = 0
        self.peak = 1

    def step(self, i, flag, original):
        image = self.machine.branch(self.baseline, original)
        next_state = self.machine.save()
        self.chain = extend(self.chain, image)
        pads = list(variants(original)) if flag else [original]
        following = {}
        for state, paths in self.frontier.items():
            for pad in pads:
                if state == self.baseline and pad == original:
                    video, child = image, next_state
                else:
                    if self.trials >= self.options.max_trials:
                        return "trial_limit"
                    self.trials += 1
                    if self.options.progress and self.trials % 20000 == 0:
                        print(f"sentar {self.trials} alternate steps, checking {len(self.frontier)} states "
                              f"at direction audit step {i}", file=sys.stderr, flush=True)
                    video = self.machine.branch(state, pad)
                    if i in self.observed and video != image:
                        continue
                    child = self.machine.save()
                if child not in following and len(following) >= self.options.max_states:
                    return "state_limit"
                candidate = paths.advance(i, flag, original, pad, video)
                if child in following:
                    candidate = following[child].combine(candidate)
                following[child] = candidate
                self.peak = max(self.peak, len(following))
        self.frontier = following
        self.baseline = next_state
        return None

    def run(self, start):
        report = dict(source_rows=[i + start for i in self.conflicts], first_row=start,
                      end_row=start + len(self.original.pads) - 1,
                      scope="Delete directions only from existing opposing pairs in inferred rows. "
                            "Other inputs and timing fixed. Require identical sampled raw replay images. "
                            "This does not rule out other explanations for the recording.")
        flag = 0
        if self.conflicts:
            for i, pad in enumerate(self.original.pads):
                active = opposing(pad)
                if active:
                    flag = flag << 1 if flag else 1
                limit = self.step(i, flag if active else 0, pad)
                if limit:
                    report.update(status=limit, stopped_at=start + i, trials=self.trials, peak_states=self.peak)
                    return report, None
                if self.options.progress and (i + 1) % self.options.progress == 0:
                    print(f"sentar checked directions through row {start+i}, {len(self.frontier)} states, "
                          f"{self.trials} alternate steps", file=sys.stderr)
            if self.chain != self.original.chain or self.baseline != self.original.state:
                raise ValueError("original replay changed during the direction audit")
        return self.finish(report, start)

    def finish(self, report, start):
        from .replay import count_label
        state, best = min(self.frontier.items(), key=lambda p: p[1].rank())
        required = best.required
        for paths in self.frontier.values():
            required &= paths.required
        report.update(status="complete", trials=self.trials, peak_states=self.peak,
                      histories=count_label(sum(p.ways for p in self.frontier.values())),
                      minimum_rows=best.rows, pairs_at_minimum=best.pairs,
                      required_rows=[i + start for j, i in enumerate(self.conflicts) if required & (1 << j)],
                      edits=[])
        if not best.edits:
            return report, None
        alternative = copy(self.original)
        alternative.state, alternative.chain = state, best.chain
        alternative.pads = self.original.pads.copy()
        for i, pad in best.edits:
            report["edits"].append(dict(movie_frame=i + start,
                                        before=format_input(self.original.pads[i], self.options.players),
                                        after=format_input(pad, self.options.players)))
            alternative.pads[i] = pad
        report.update(all_raw_equal=best.chain == self.original.chain,
                      same_final_state=state == self.original.state, replay_chain_sha256=best.chain.hex())
        return report, alternative


def companion(text, audit):
    """Apply checked edits to ordinary pad rows in the canonical RNM suffix."""
    lines = text.splitlines(keepends=True)
    # Prefixes may carry additional metadata. Only the verified suffix
    # has exactly one ordinary gamepad line per movie row.
    header = len(lines) - audit["end_row"] - 1

    def row(pad):
        one, _, two = pad.partition("/")
        return f"f . {one} {two or '........'}\n"

    for change in audit["edits"]:
        i = header + change["movie_frame"]
        if not 0 <= i < len(lines) or lines[i] != row(change["before"]):
            raise ValueError("direction audit disagrees with the original RNM")
        lines[i] = row(change["after"])
    return "".join(lines)
