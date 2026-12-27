"""Find one replay within hard local image bounds, returning to earlier inputs as needed."""
from __future__ import annotations

from collections import OrderedDict
from functools import lru_cache
import sys

from .search import Node, Trace, extend, opposing


class Backtrack:
    exhaustive = False  # Stop at the first match, with no count of other matches.

    def __init__(self, machine, matcher, options):
        self.machine = machine
        self.matcher = matcher
        self.options = options
        self.failure = None
        self.stats = dict(trials=0, backtracks=0, deepest=0, cached_failures=0, peak_states=1)
        self.dead = OrderedDict()
        self.allowed = set(options.pads)
        self.probe = None

        @lru_cache(maxsize=16)
        def order(pad):
            return sorted(options.pads, key=lambda v: (bin(pad ^ v).count("1"),
                                                       opposing(v), bin(v).count("1"), v))

        self.order = order

    def alternatives(self, pad):
        if self.probe:
            from .lift import Alternatives
            return Alternatives(self.choices(pad), self.probe)
        return self.choices(pad)

    def choices(self, pad):
        # Try a held button first, with a small edit to it next. Sort lazily
        # after the hold so a long hold on a wide alphabet stays cheap.
        if pad in self.allowed:
            yield pad
        # A suspended generator must not retain a 65,536-element list per row.
        for i in range(len(self.options.pads)):
            new = self.order(pad)[i]
            if new != pad:
                yield new

    def stop(self, reason, i):
        self.failure = reason
        self.stats["stopped_at_step"] = i
        self.stats["video_frames"] = [n + self.options.skip for n in self.matcher.groups[i]]
        return []

    def run(self):
        root = Node(self.machine.save(), Trace(0))
        stack = [(root, self.alternatives(0))]
        total = len(self.matcher.groups)
        while stack:
            parent, choices = stack[-1]
            i = parent.trace.end
            pad = next(choices, None)
            if pad is None:
                # Memoize failure only once *all* continuations have failed.
                self.dead[i, parent.state] = True
                stack.pop()
                self.stats["backtracks"] += 1
                continue
            if self.stats["trials"] >= self.options.max_trials:
                return self.stop("trial_limit", i)
            video = self.machine.branch(parent.state, pad)
            self.stats["trials"] += 1
            if self.options.progress and self.stats["trials"] % self.options.progress == 0:
                print(f"sentar {self.stats['trials']} trials, reached {self.stats['deepest']}/{total} "
                      f"steps, now at {i}", file=sys.stderr, flush=True)
            accepted = self.matcher.compare(i, video) is not None
            check = self.probe and choices.active and (not accepted or i + 1 < total)
            state = self.machine.save() if accepted or check else None
            if check:
                choices.observe(parent.state, pad, state, video, accepted, i + 1 < total)
            if not accepted:
                continue
            if (i + 1, state) in self.dead:
                self.stats["cached_failures"] += 1
                continue
            child = Node(state, Trace(i + 1, [(parent.trace, pad)]),
                         chain=extend(parent.chain, video), pad=pad)
            self.stats["deepest"] = max(self.stats["deepest"], i + 1)
            if i + 1 == total:
                return [child]
            if len(stack) >= self.options.max_states:
                return self.stop("state_limit", i)
            # Evicting a failure can cost extra trials, never a valid path.
            while len(self.dead) + len(stack) >= self.options.max_states:
                self.dead.popitem(last=False)
            stack.append((child, self.alternatives(pad)))
            self.stats["peak_states"] = max(self.stats["peak_states"], len(stack) + len(self.dead))
        return self.stop("no_match", self.stats["deepest"])
