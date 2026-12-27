"""Search frame inputs. Only identical saved bytes may share an emulated future."""
from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
import sys

# About the loss from ten entirely different pixels. Charge both insertions and
# deletions, even a pair that cancels out before the end of the recording.
SLIP_COST = 1680


@dataclass(eq=False)
class Trace:
    end: int
    # (previous trace, pad). A difference in end of 0/1/2 means repeat picture,
    # ordinary step, or the same pad held across a missing picture, respectively.
    parents: list = field(default_factory=list)


@dataclass
class Node:
    state: bytes
    trace: Trace
    video: bytes = b""
    chain: bytes = b""
    pad: int = 0
    loss: int = 0
    slips: int = 0
    changes: int = 0
    pressed: int = 0
    ways: int = 1
    forecast: float = 0

    def rank(self):
        return (self.loss + self.slips * SLIP_COST + self.forecast,
                self.slips, self.changes, self.pressed, self.pad)


def extend(chain, video):
    return sha256(chain + sha256(video).digest()).digest()


def merge(table, node):
    # In jitter mode even the *previous output* may be compared again.
    key = (node.state, node.video, node.trace.end)
    old = table.get(key)
    if old is None:
        table[key] = node
        return
    if old.rank() <= node.rank():
        node, old = old, node
    if (node.loss, node.slips) == (old.loss, old.slips):
        node.trace.parents.extend(old.trace.parents)
        node.ways += old.ways
    table[key] = node


def witness(winner):
    """Follow the representative incoming edge and recover its observation alignment."""
    trace = winner.trace
    pads, alignment = [], []
    while trace.parents:
        parent, pad = trace.parents[0]
        pads.extend([pad] * (trace.end - parent.end))
        alignment.append(trace.end - 1)
        trace = parent
    return pads[::-1], alignment[::-1]


def support(frontier, winner):
    """Project complete surviving paths, excluding alternatives that later failed."""
    tails = [n for n in frontier if (n.loss, n.slips, n.trace.end) ==
             (winner.loss, winner.slips, winner.trace.end)]
    layer = {n.trace for n in tails}
    possible = [set() for _ in range(winner.trace.end)]
    while layer:
        earlier = set()
        for trace in layer:
            for prev, pad in trace.parents:
                for i in range(prev.end, trace.end):
                    possible[i].add(pad)
                earlier.add(prev)
        layer = earlier
    return possible, sum(n.ways for n in tails)


def find_start(machine, matcher, maximum):
    """Rank offsets under an explicit no-input assumption over the first few pictures."""
    window = min(8, len(matcher.groups))
    costs = [0] * (maximum + 1)
    initial = machine.save()
    for i in range(maximum + window):
        video = machine.step()[0]
        for offset in range(max(0, i + 1 - window), min(i, maximum) + 1):
            costs[offset] += matcher.compare(i - offset, video)
    best = costs.index(min(costs))
    machine.restore(initial)
    machine.step_n(best)
    return dict(idle=best, window=window, ties=costs.count(costs[best]))


class Search:
    def __init__(self, machine, matcher, options):
        self.machine = machine
        self.matcher = matcher
        self.options = options
        self.exhaustive = options.exhaustive is not None
        self.stats = dict(trials=0, forecast_steps=0, peak_states=1, pruned=0)
        self.failure = None

    def insert(self, table, parent, i, pad, count, video, chain):
        value = self.matcher.compare(i, video)
        self.stats["trials"] += 1
        if value is None:
            return
        state = self.machine.save() if count else parent.state
        trace = Trace(parent.trace.end + count, [(parent.trace, pad)])
        node = Node(state, trace, video if self.options.jitter else b"", chain, pad,
                    parent.loss + value, parent.slips + abs(count - 1),
                    parent.changes + bin(parent.pad ^ pad).count("1"),
                    parent.pressed + count * bin(pad).count("1"), parent.ways)
        merge(table, node)

    def expand(self, frontier, i):
        table = {}
        for parent in frontier:
            drift = parent.trace.end - i
            slack = self.options.jitter if i and self.matcher.groups[i] else 0
            if slack and drift > -slack:
                self.insert(table, parent, i, parent.pad, 0, parent.video, parent.chain)
            for pad in self.options.pads:
                video = self.machine.branch(parent.state, pad)
                chain = extend(parent.chain, video)
                self.insert(table, parent, i, pad, 1, video, chain)
                if slack and drift < slack:
                    video = self.machine.step(pad)[0]
                    self.insert(table, parent, i, pad, 2, video, extend(chain, video))
                if self.exhaustive and len(table) > self.options.max_states:
                    self.stats["peak_states"] = len(table)
                    self.failure = "state_limit"
                    return []
        return list(table.values())

    def prune(self, frontier, i):
        width = self.options.beam
        if self.exhaustive or len(frontier) <= width:
            return frontier
        # Peek ahead with the pad held. Forecasts are used only for pruning.
        # The next step still branches over every pad from the saved child.
        end = min(i + 1 + self.options.lookahead, len(self.matcher.groups))
        if i + 1 < end:
            for node in frontier:
                self.machine.restore(node.state)
                for step in range(i + 1, end):
                    video = self.machine.step(node.pad)[0]
                    self.stats["forecast_steps"] += 1
                    node.forecast += self.matcher.compare(step, video) / (2 ** (step - i))
        frontier.sort(key=Node.rank)
        self.stats["pruned"] += len(frontier) - width
        for node in frontier[:width]:
            node.forecast = 0
        return frontier[:width]

    def run(self):
        frontier = [Node(self.machine.save(), Trace(0))]
        total = len(self.matcher.groups)
        for i in range(total):
            children = self.expand(frontier, i)
            if not children:
                self.failure = self.failure or "no_match"
                self.stats["stopped_at_step"] = i
                self.stats["video_frames"] = [n + self.options.skip for n in self.matcher.groups[i]]
                return []
            self.stats["peak_states"] = max(self.stats["peak_states"], len(children))
            frontier = self.prune(children, i)
            if self.options.progress and (i + 1) % self.options.progress == 0:
                print(f"sentar {i + 1}/{total} steps, {len(frontier)} states, "
                      f"{self.stats['trials']} trials", file=sys.stderr, flush=True)
        return sorted(frontier, key=Node.rank)


@dataclass
class Solution:
    pads: list
    alignment: list
    possible: list
    histories: int
    state: bytes
    chain: bytes
    loss: int
    slips: int
    scope: str

    @classmethod
    def extract(cls, frontier, exhaustive):
        winner = frontier[0]
        pads, alignment = witness(winner)
        possible, ways = support(frontier, winner)
        return cls(pads, alignment, possible, ways, winner.state, winner.chain, winner.loss,
                   winner.slips, "all_matches" if exhaustive else "retained_ties")
