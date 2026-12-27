"""Test which nearby press and release times can yield the same sampled raw pictures."""
from __future__ import annotations

from hashlib import sha256
import sys

from tools.video.movie_util import PAD_ORDER
from .search import HORIZONTAL, VERTICAL, extend


def introduces_opposition(pad, bit):
    for axis in (HORIZONTAL, VERTICAL, HORIZONTAL << 8, VERTICAL << 8):
        if bit & axis and (pad ^ bit) & axis == axis:
            return True
    return False


def events(pads, radius):
    """Preserve the other edges, including the initial and final state of each button."""
    count = len(pads)
    for index in range(16):
        bit = 1 << index
        edges = [i for i in range(1, count) if (pads[i - 1] ^ pads[i]) & bit]
        for before, at, after in zip([0, *edges], edges, [*edges[1:], count]):
            lo, hi = max(at - radius, before + 1), min(at + radius, after - 1)
            yield bit, at, lo, hi


class ReplayIndex:
    """Bound memory with sparse checkpoints and a digest of every raw picture."""

    def __init__(self, machine, initial, solution, matcher, options):
        self.machine = machine
        self.pads = solution.pads
        self.observed = {i for i, g in zip(solution.alignment, matcher.groups) if g}
        limit = max(1, min(options.max_states, (32 << 20) // len(initial)))
        self.stride = (len(self.pads) + limit - 1) // limit
        self.states = {}
        self.images = []
        self.steps = 0
        self.machine.restore(initial)
        chain = b""
        for i, pad in enumerate(self.pads):
            if not i % self.stride:
                self.states[i] = self.machine.save()
            image = self.machine.play(pad)
            self.images.append(sha256(image).digest())
            chain = extend(chain, image)
        if chain != solution.chain or self.machine.save() != solution.state:
            raise ValueError("replay changed before the input audit")


class EdgeAudit(ReplayIndex):
    """Vary one edge at a time. An edit cannot be combined with another without a new test."""

    def trial(self, bit, start, stop):
        """Stop after a sampled change or exact state reconvergence beyond the edit."""
        base = start - start % self.stride
        self.machine.restore(self.states[base])
        changed = False
        for i in range(base, len(self.pads)):
            pad = self.pads[i] ^ bit if start <= i < stop else self.pads[i]
            video = self.machine.play(pad)
            self.steps += 1
            if sha256(video).digest() != self.images[i]:
                changed = True
                if i in self.observed:
                    return False, False
            if i + 1 >= stop and i + 1 in self.states and self.machine.save() == self.states[i + 1]:
                break
        return True, not changed

    def audit(self, first, bit, at, lo, hi):
        index = bit.bit_length() - 1
        row = dict(movie_frame=first + at, player=index // 8 + 1, button=PAD_ORDER[7 - index % 8],
                   event="press" if self.pads[at] & bit else "release", tested=hi - lo,
                   first_tested=first + lo, last_tested=first + hi,
                   sampled_matches=[], raw_matches=[], introduces_opposition=[])
        for j in range(lo, hi + 1):
            start, stop = sorted((at, j))
            sampled, raw = (True, True) if j == at else self.trial(bit, start, stop)
            if sampled:
                row["sampled_matches"].append(first + j)
                if raw:
                    row["raw_matches"].append(first + j)
                if any(introduces_opposition(p, bit) for p in self.pads[start:stop]):
                    row["introduces_opposition"].append(first + j)
        return row

    def run(self, options, first):
        results = []
        for change in events(self.pads, options.audit_edges):
            results.append(self.audit(first, *change))
            if options.progress and len(results) % options.progress == 0:
                print(f"sentar audited {len(results)} press/release times, {self.steps} trial steps", file=sys.stderr)
        return dict(radius=options.audit_edges, events=sorted(results, key=lambda r: r["movie_frame"]),
                    alternatives=sum(len(r["sampled_matches"]) > 1 for r in results),
                    tested=sum(r["tested"] > 0 for r in results), trial_steps=self.steps,
                    scope="One button edge at a time, all other inputs and timing fixed. "
                          "Equal raw pictures at sampled steps. Other histories or image tolerances may also fit.")
