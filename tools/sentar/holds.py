"""Find a second input history by replacing parts of long constant holds."""
from __future__ import annotations

from itertools import groupby
import sys

from .emulator import format_input
from .search import extend


def stretches(pads, minimum):
    index = 0
    for pad, rows in groupby(pads):
        stop = index + sum(1 for _ in rows)
        if stop - index >= minimum:
            yield index, stop, pad
        index = stop


class Holds:
    """Accept a block only if replay reconverges or the entire remaining movie matches."""

    def __init__(self, machine, solution, options):
        self.machine = machine
        self.pads = list(solution.pads)
        self.allowed = set(options.pads)
        self.options = options
        self.size = min(16, options.trim_holds)
        self.edits = []
        self.independent = []
        self.steps = 0
        self.checked = 0
        self.limited = False
        self.chain = b""

    def reference(self, start, stop, end):
        # The state on entry incorporates all accepted edits so far. Save
        # enough of the *unchanged* tail to require exact state agreement.
        frames = []
        for i in range(start, end):
            frame = self.machine.play(self.pads[i])
            frames.append(frame)
            if i < stop:
                self.chain = extend(self.chain, frame)
            if i + 1 == stop:
                checkpoint = self.machine.save()
        return frames, checkpoint, self.machine.save()

    def test(self, start, stop, pad, expected, target):
        """Compare raw nine-bit video even when the recording has no picture of a step."""
        for i, wanted in enumerate(expected, start):
            if self.steps == self.options.max_trials:
                self.limited = True
                return None
            self.steps += 1
            if self.machine.play(pad if i < stop else self.pads[i]) != wanted:
                return None
            if i + 1 == stop:
                checkpoint = self.machine.save()
        if start + len(expected) < len(self.pads) and self.machine.save() != target:
            return None
        return checkpoint

    def replacements(self, held):
        for value in self.options.rest_pads:
            pad = (held & 0xff00) | value
            if pad == held:
                break
            if pad in self.allowed:
                yield pad

    def change(self, start, stop, pad):
        old = self.pads[start]
        self.pads[start:stop] = [pad] * (stop - start)
        if (self.edits and self.edits[-1][1] == start and self.edits[-1][2:] == [old, pad]):
            self.edits[-1][1] = stop
        else:
            self.edits.append([start, stop, old, pad])

    def block(self, start, stop, choices):
        state = self.machine.save()
        end = min(stop + 8, len(self.pads))
        expected, finish, target = self.reference(start, stop, end)
        self.checked += 1
        for pad in choices:
            self.machine.restore(state)
            replacement = self.test(start, stop, pad, expected, target)
            if replacement is not None:
                # The unmodified movie and our current trajectory agree
                # in full state eight rows after each accepted edit. If
                # we started past that boundary and rejoined again here,
                # this block can also be substituted on its own. Adjacent
                # edits and edits reaching the end get no such credit.
                if end < len(self.pads) and (not self.edits or start >= self.edits[-1][1] + 8):
                    self.independent.append((start, stop, end, self.pads[start], pad))
                self.change(start, stop, pad)
                finish = replacement
                break
            if self.limited:
                break
        self.machine.restore(finish)

    def report(self, first):
        edits = []
        for i, j, old, pad in self.edits:
            edits.append(dict(first=first+i, last=first+j-1, original=format_input(old, self.options.players),
                              replacement=format_input(pad, self.options.players)))
        blocks = [dict(first=first+i, last=first+j-1, rejoined_before=first+k,
                       original=format_input(a, self.options.players), replacement=format_input(b, self.options.players))
                  for i, j, k, a, b in self.independent]
        return dict(minimum=self.options.trim_holds, block=self.size, checked=self.checked,
                    trial_steps=self.steps, limited=self.limited, edits=edits,
                    independent_blocks=blocks, minimum_histories=f"2^{len(blocks)}",
                    changed=sum(e["last"] - e["first"] + 1 for e in edits),
                    preferred=[format_input(p, 1) for p in self.options.rest_pads],
                    scope="Each edit preserves the complete raw picture chain together with earlier edits. "
                          "The listed histories may finish in different states. Other changes were not ruled out.")

    def walk(self, start, stop):
        for i in range(start, stop):
            self.chain = extend(self.chain, self.machine.play(self.pads[i]))

    def run(self, initial, solution, first):
        self.machine.restore(initial)
        pos = 0
        for a, b, held in stretches(solution.pads, self.options.trim_holds):
            choices = list(self.replacements(held))
            if not choices:
                continue
            self.walk(pos, a)
            pos = a
            while pos < b and not self.limited:
                stop = min(pos + self.size, b)
                self.block(pos, stop, choices)
                pos = stop
                if self.options.progress and self.checked % self.options.progress == 0:
                    print(f"sentar tested {self.checked} hold blocks, {self.steps} trials", file=sys.stderr)
            if self.limited:
                break
        self.walk(pos, len(self.pads))
        if self.chain != solution.chain:
            raise ValueError("replay changed while shortening holds")
        if self.edits:
            solution.possible = [{a, b} for a, b in zip(self.pads, solution.pads)]
            solution.pads = self.pads
            solution.state = self.machine.save()
            solution.histories = 2
            solution.scope = "hold_variants"
        return self.report(first)
