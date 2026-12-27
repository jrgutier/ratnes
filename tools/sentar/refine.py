"""Retrospective single-input edits with the rest of the movie and alignment fixed."""
from __future__ import annotations

from collections import OrderedDict, deque
from hashlib import sha256
import sys

from tools.video.movie_util import PAD_ORDER
from .emulator import format_input
from .search import extend


def first_after(changes, offset):
    return changes[offset] if offset < len(changes) else None


class Sweep:
    def __init__(self, machine, initial, matcher, solution, options):
        self.machine = machine
        self.initial = initial
        self.matcher = matcher
        self.solution = solution
        self.options = options
        self.start = 0
        self.steps = 0
        self.reused = 0
        self.cache = OrderedDict()
        self.capacity = max(1, (16 << 20) // len(initial))
        self.rows = [[] for _ in solution.pads]
        for step, position in enumerate(solution.alignment):
            if matcher.groups[step]:
                self.rows[position].append(step)

    def cost(self, pos, video):
        return sum(self.matcher.compare(step, video) for step in self.rows[pos])

    def baseline(self):
        """Make a checkpoint before each input, including the first unknown one."""
        self.cache.clear()  # A changed movie has a different suffix.
        self.flips = [{} for _ in self.solution.pads]
        self.machine.restore(self.initial)
        self.states = [self.initial]
        self.hashes = []
        self.cumulative = [0]
        chain = b""
        for i, pad in enumerate(self.solution.pads):
            video = self.machine.play(pad)
            self.hashes.append(sha256(video).digest())
            chain = extend(chain, video)
            self.cumulative.append(self.cumulative[-1] + self.cost(i, video))
            self.states.append(self.machine.save())
        return self.states[-1], chain, self.cumulative[-1]

    def note_flip(self, pos, pad, changed, sampled):
        """Keep the first effect of a single-button flip, even for a losing trial."""
        bits = pad ^ self.solution.pads[pos]
        if not bits or bits & (bits - 1):
            return
        index = bits.bit_length() - 1
        key = PAD_ORDER[7 - index % 8]
        if getattr(self.options, "players", 1) == 2:
            key = f"P{1 + index // 8}.{key}"
        self.flips[pos][key] = dict(first_change=self.start + changed[0] if changed else None,
                                    first_sampled_change=self.start + sampled[0] if sampled else None)

    def trial(self, start, pad, cutoff):
        """Stop on reconvergence, or when even a perfect suffix cannot improve the score."""
        self.machine.restore(self.states[start])
        delta = 0
        changed = []
        sampled = []
        pending = deque(maxlen=self.capacity)
        for i in range(start, len(self.solution.pads)):
            video = self.machine.play(pad if i == start else self.solution.pads[i])
            self.steps += 1
            if sha256(video).digest() != self.hashes[i]:
                changed.append(i)
                if self.rows[i]:
                    sampled.append(i)
                    if cutoff:
                        delta += self.cost(i, video) - (self.cumulative[i + 1] - self.cumulative[i])
            if sampled and self.cumulative[i + 1] + delta >= cutoff:
                self.note_flip(start, pad, changed, sampled)
                return None
            if i + 1 == len(self.solution.pads):
                break
            state = self.machine.save()
            if state == self.states[i + 1]:
                break
            # The rest of the inputs and timing are fixed. Reuse a completed
            # trial only at the very same movie position and full saved bytes.
            key = (i + 1, state)
            if key in self.cache:
                self.reused += 1
                self.cache.move_to_end(key)
                rest, first, visible = self.cache[key]
                delta += rest
                if first is not None:
                    changed.append(first)
                if visible is not None:
                    sampled.append(visible)
                break
            pending.append((key, delta, len(changed), len(sampled)))
        # Every unfinished or cut-off path exits before this point. Store cost
        # relative to the baseline and the first different raw picture, if any.
        for key, prefix, n, m in pending:
            self.cache[key] = (delta - prefix, first_after(changed, n), first_after(sampled, m))
            if len(self.cache) > self.capacity:
                self.cache.popitem(last=False)
        self.note_flip(start, pad, changed, sampled)
        return self.cumulative[-1] + delta, first_after(changed, 0), first_after(sampled, 0)

    def scan(self, improve):
        best = self.cumulative[-1] if improve else 0
        edit = None
        possible = [{pad} for pad in self.solution.pads]
        raw = [{pad} for pad in self.solution.pads]
        for i, original in enumerate(self.solution.pads):
            # With the same improvement prefer touching fewer buttons.
            choices = sorted(self.options.pads, key=lambda v: (bin(v ^ original).count("1"), v))
            for pad in choices:
                if pad == original:
                    continue
                result = self.trial(i, pad, best)
                if result is None:
                    continue
                loss, changed, sampled = result
                if sampled is None:
                    possible[i].add(pad)
                    if changed is None:
                        raw[i].add(pad)
                elif loss < best:
                    best = loss
                    edit = (i, pad, changed, sampled, best)
            if self.options.progress and (i + 1) % self.options.progress == 0:
                phase = "refine" if improve else "audit"
                print(f"sentar {phase} {i + 1}/{len(self.solution.pads)} rows, "
                      f"{self.steps} cumulative trial steps", file=sys.stderr, flush=True)
        return edit, possible, raw

    def run(self, start):
        result = self.solution
        self.start = start
        if self.baseline() != (result.state, result.chain, result.loss):
            raise ValueError("input sequence disagrees with search before refinement")
        edits = []
        before = result.loss
        while True:
            edit, possible, raw = self.scan(len(edits) < self.options.refine)
            if edit is None:
                break
            i, pad, changed, sampled, expected = edit
            edits.append(dict(frame=start + i, old=format_input(result.pads[i], self.options.players),
                              new=format_input(pad, self.options.players), first_changed_frame=start + changed,
                              first_sampled_change=start + sampled, loss_after=expected))
            result.pads[i] = pad
            result.state, result.chain, result.loss = self.baseline()
            if result.loss != expected:
                raise ValueError("refined movie has an unexpected score")
            if self.options.progress:
                print(f"sentar changed row {start + i}, loss now {result.loss}", file=sys.stderr)
        # Each reported alternative is a complete witness on its own. Never
        # multiply these counts: two individually invisible edits can interact.
        result.possible = possible
        result.flips = self.flips
        result.scope = "single_edits"
        if not all(self.rows):
            result.scope = "sampled_edits"
            result.raw_possible = raw
        result.histories = 1 + sum(len(values) - 1 for values in possible)
        return dict(loss_before=before, loss_after=result.loss, edits=edits,
                    trial_steps=self.steps, reused_suffixes=self.reused,
                    raw_histories=1 + sum(len(values) - 1 for values in raw))
