"""Fast forward through holds. At a mismatch, test changes to recent inputs."""
from __future__ import annotations

from collections import OrderedDict
import sys

from .backtrack import Backtrack
from .search import Node, Trace, extend, opposing


class Track(Backtrack):
    """Keep a rolling interval of exact emulator checkpoints and one accepted path."""

    def __init__(self, machine, matcher, options):
        super().__init__(machine, matcher, options)
        self.n = len(matcher.groups)
        self.width = min(options.max_states, options.rewind)
        self.checkpoints = OrderedDict()
        self.pads = []
        self.stats = dict(trials=0, corrections=0, proposals=0, peak_states=1, deepest=0)

    def try_step(self, i, pad):
        if self.stats["trials"] >= self.options.max_trials:
            self.failure = "trial_limit"
            return None
        self.stats["trials"] += 1
        video = self.machine.play(pad)
        if self.matcher.compare(i, video) is None:
            return None
        return video

    def proposals(self, end):
        """A change can be held to the present or released back into the current path."""
        for i in reversed(self.checkpoints):
            original = self.pads[i] if i < end else self.held()
            for new in self.choices(original):
                if new == original:
                    continue
                hold = [new] * (end - i + 1)
                if i < end:
                    tap = [new, *self.pads[i + 1:end], self.held()]
                    if tap != hold and opposing(new):
                        yield i, tap
                yield i, hold
                if i < end and tap != hold and not opposing(new):
                    yield i, tap

    def pairs(self, end):
        """Two neighbouring changes sometimes become visible at the same time."""
        path = [*self.pads, self.held()]
        for i in reversed(self.checkpoints):
            if i == end:
                continue
            for new in self.choices(path[i]):
                if new == path[i]:
                    continue
                for after in self.choices(new):
                    if after != new and after != path[i + 1]:
                        yield i, [new, after, *path[i + 2:]]

    def evaluate(self, i, pads, target):
        """Score by first failing step. The lookahead is advisory and never committed."""
        self.stats["proposals"] += 1
        self.machine.restore(self.checkpoints[i][0])
        for j in range(i, target):
            pad = pads[min(j - i, len(pads) - 1)]
            if self.try_step(j, pad) is None:
                return j
        return target

    def repair(self, end, proposals):
        best = end
        chosen = None
        target = min(self.n, end + self.options.lookahead + 1)
        for i, pads in proposals:
            reached = self.evaluate(i, pads, target)
            if self.failure:
                return None
            if reached > best:
                best = reached
                chosen = i, pads
                if reached == target:
                    break
        return chosen

    def held(self):
        if self.pads:
            pad = self.pads[-1]
            # Do not prolong a menu press or an opposing pair by default.
            if pad & 0x0c0c and 0 in self.allowed:
                return 0
            if opposing(pad):
                for choice in self.choices(pad):
                    if not opposing(choice):
                        return choice
            return pad
        return 0 if 0 in self.allowed else self.options.pads[0]

    def accept(self, pad, video):
        i = len(self.pads)
        chain = extend(self.checkpoints[i][1], video)
        self.pads.append(pad)
        if len(self.checkpoints) == self.width:
            self.checkpoints.popitem(last=False)
        self.checkpoints[i + 1] = self.machine.save(), chain
        self.stats["peak_states"] = max(self.stats["peak_states"], len(self.checkpoints))
        self.stats["deepest"] = max(self.stats["deepest"], i + 1)

    def replace(self, start, choices):
        self.machine.restore(self.checkpoints[start][0])
        while len(self.pads) > start:
            self.checkpoints.popitem()
            self.pads.pop()
        for pad in choices:
            video = self.machine.play(pad)
            if self.matcher.compare(len(self.pads), video) is None:
                raise ValueError("correction changed during replay")
            self.accept(pad, video)
        self.stats["corrections"] += 1

    def frontier(self):
        trace = Trace(0)
        for i, pad in enumerate(self.pads):
            trace = Trace(i + 1, [(trace, pad)])
        state, chain = self.checkpoints[len(self.pads)]
        return [Node(state, trace, chain=chain)]

    def run(self):
        self.checkpoints[0] = self.machine.save(), b""
        for i in range(self.n):
            pad = self.held()
            video = self.try_step(i, pad)
            if video is not None:
                self.accept(pad, video)
            else:
                choice = None if self.failure else self.repair(i, self.proposals(i))
                if choice is None and not self.failure:
                    choice = self.repair(i, self.pairs(i))
                if choice is None:
                    self.stop(self.failure or "tracking_lost", i)
                    return self.frontier() if i and self.options.keep_prefix else []
                self.replace(*choice)
            if self.options.progress and (i + 1) % self.options.progress == 0:
                print(f"sentar tracked {i+1}/{self.n} steps, {self.stats['corrections']} corrections, "
                      f"{self.stats['trials']} trials", file=sys.stderr, flush=True)
        return self.frontier()
