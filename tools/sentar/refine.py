"""Retrospective single-input edits with the rest of the movie and alignment fixed."""
from __future__ import annotations

from hashlib import sha256
import sys

from tools.video.movie_util import format_pad_str
from .search import extend


class Sweep:
    def __init__(self, machine, initial, matcher, solution, options):
        self.machine = machine
        self.initial = initial
        self.matcher = matcher
        self.solution = solution
        self.options = options
        self.steps = 0
        self.rows = [[] for _ in solution.pads]
        for step, position in enumerate(solution.alignment):
            self.rows[position].append(step)

    def cost(self, pos, video):
        return sum(self.matcher.compare(step, video) for step in self.rows[pos])

    def baseline(self):
        """Make a checkpoint before each input, including the first unknown one."""
        self.machine.restore(self.initial)
        self.states = [self.initial]
        self.hashes = []
        self.cumulative = [0]
        chain = b""
        for i, pad in enumerate(self.solution.pads):
            video = self.machine.step(pad)[0]
            self.hashes.append(sha256(video).digest())
            chain = extend(chain, video)
            self.cumulative.append(self.cumulative[-1] + self.cost(i, video))
            self.states.append(self.machine.save())
        return self.states[-1], chain, self.cumulative[-1]

    def trial(self, start, pad, cutoff):
        """Stop on reconvergence, or when even a perfect suffix cannot improve the score."""
        self.machine.restore(self.states[start])
        same = True
        delta = 0
        first_change = None
        for i in range(start, len(self.solution.pads)):
            video = self.machine.step(pad if i == start else self.solution.pads[i])[0]
            self.steps += 1
            if sha256(video).digest() != self.hashes[i]:
                if same:
                    first_change = i
                same = False
                if not cutoff:
                    return None
                delta += self.cost(i, video) - (self.cumulative[i + 1] - self.cumulative[i])
            if not same and self.cumulative[i + 1] + delta >= cutoff:
                return None
            if self.machine.save() == self.states[i + 1]:
                break
        return self.cumulative[-1] + delta, first_change

    def scan(self, improve):
        best = self.cumulative[-1] if improve else 0
        edit = None
        possible = [{pad} for pad in self.solution.pads]
        for i, original in enumerate(self.solution.pads):
            # With the same improvement prefer touching fewer buttons.
            choices = sorted(self.options.pads, key=lambda v: (bin(v ^ original).count("1"), v))
            for pad in choices:
                if pad == original:
                    continue
                result = self.trial(i, pad, best)
                if result is None:
                    continue
                loss, changed = result
                if changed is None:
                    possible[i].add(pad)
                elif loss < best:
                    best = loss
                    edit = (i, pad, changed, best)
        return edit, possible

    def run(self, start):
        result = self.solution
        if self.baseline() != (result.state, result.chain, result.loss):
            raise ValueError("input sequence disagrees with search before refinement")
        edits = []
        before = result.loss
        while True:
            edit, possible = self.scan(len(edits) < self.options.refine)
            if edit is None:
                break
            i, pad, changed, expected = edit
            edits.append(dict(frame=start + i, old=format_pad_str(result.pads[i]),
                              new=format_pad_str(pad), first_changed_frame=start + changed,
                              loss_after=expected))
            result.pads[i] = pad
            result.state, result.chain, result.loss = self.baseline()
            if result.loss != expected:
                raise ValueError("refined movie has an unexpected score")
            if self.options.progress:
                print(f"sentar changed row {start + i}, loss now {result.loss}", file=sys.stderr)
        # Each reported alternative is a complete witness on its own. Never
        # multiply these counts: two individually invisible edits can interact.
        result.possible = possible
        result.scope = "single_edits"
        result.histories = 1 + sum(len(values) - 1 for values in possible)
        return dict(loss_before=before, loss_after=result.loss, edits=edits, trial_steps=self.steps)
