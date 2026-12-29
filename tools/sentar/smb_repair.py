"""Constrained local search between full lifted states on a generated route.

Use the first replay to find persistent disagreements. Inside each window
try different directions and nearby jump edges. Continue with the original
inputs until every byte of state agrees again. Never splice saved RAM.
"""
from __future__ import annotations

from .smb_beam import bucket, camera, coins, points, sprite
from .smb_search import A, B, CHANGES, DOWN, LEFT, RIGHT, RUN
from .smb_track import diverse

DIRECTIONS = (RUN, LEFT | B, B, RIGHT, 0, LEFT)


def residual(c, obs):
    x, y = sprite(c)
    scroll = abs(camera(c)-obs[4]) if obs[4] >= 0 else 0
    if obs[8] < 680:
        return scroll, 0, 0
    return scroll, abs(x-obs[2]), abs(y-obs[3])


def loss(c, obs):
    if obs is None:
        return 0.
    dc, dx, dy = residual(c, obs)
    value = 2.6*min(6, dc)+2.*min(dx, 9)+1.9*min(dy, 10)
    if obs[6] >= 0 and points(c) != obs[6]:
        value += 5
    if obs[5] >= 0 and coins(c) != obs[5]:
        value += 3
    return value


def regions(states, targets):
    """Group nearby disagreements. Ignore single-picture outliers."""
    spans = []
    for t, obs in sorted(targets.items()):
        if not 1 <= t < len(states) or states[t][14] != 8:
            continue
        scroll, x, y = residual(states[t], obs)
        if not scroll and (obs[8] < 750 or max(x, y) < 2):
            continue
        if not spans or t-spans[-1][-1] > 44 or t-spans[-1][0] > 135:
            spans.append([])
        spans[-1].append(t)
    return [span for span in spans if len(span) > 1]


def controls(before, original, previous, t, flexible, attacks):
    # Keep pipe entry and automatic movement. Inside an A press only
    # the direction and run button vary, except near either edge.
    if before[14] != 8 or original & DOWN:
        return (original,)
    held = original & A
    choices = (held, 1-held) if t in flexible else (held,)
    return [p | a for a in choices if not a or previous & A or t in attacks
            for p in DIRECTIONS]


def edges(pads, first, last):
    flexible, attacks = set(), {}
    for i in range(max(2, first-5), min(last+5, len(pads))+1):
        if (pads[i-2] ^ pads[i-1]) & A:
            press = pads[i-1] & A
            radius = 2 if press else 5
            for t in range(i-radius, i+radius+1):
                flexible.add(t)
                if press:
                    attacks[t] = i
    return flexible, attacks


def prior(pad, previous, original):
    return .22*CHANGES[pad ^ previous]+.015*CHANGES[pad ^ original]


def compatible(c, expected):
    """Do not change room transitions or the counters at a gate."""
    if c[14] != expected[14] or c[0x770] != expected[0x770] or c[0x750] != expected[0x750]:
        return False
    if c[14] == 8:
        return True
    # A time bonus is anchored at an exact scroll. Discard an edit
    # here instead of invalidating the entire route at final replay.
    if c[14] in (4, 5) and camera(c) != camera(expected):
        return False
    # A one-pixel change on the lip of a pipe can start a scroll that
    # lasts through the entire descent, even if the next room rejoins.
    return (abs(camera(c)-camera(expected)) <= 1
            and (points(c), coins(c)) == (points(expected), coins(expected)))


def presses(before, block, after):
    sequence = bytes([before])+block+bytes([after])
    return sum(1 for a, b in zip(sequence, sequence[1:]) if b & A and not a & A)


class Window:
    def __init__(self, lift, pads, states, targets, span, settle, stats):
        self.lift, self.pads, self.states, self.targets = lift, pads, states, targets
        self.stats = stats
        first = max(span[0]-58, 2)
        while first < span[0] and states[first][14] != 8:
            first += 1
        self.first, self.last = first, min(span[-1]+24, len(pads)-1)
        self.limit = min(self.last+settle, len(pads))
        self.flexible, self.attacks = edges(pads, first, self.last)
        self.scores = {first: 0.}
        for t in range(first, self.limit+1):
            cost = loss(states[t], targets.get(t))+prior(pads[t-1], pads[t-2], pads[t-1])
            self.scores[t+1] = self.scores[t]+cost

    def expand(self, t, front, width):
        original = self.pads[t-1]
        candidates = {}
        for price, before, path in front:
            previous = path[-1] if path else self.pads[t-2]
            for pad in controls(before, original, previous, t, self.flexible, self.attacks):
                c = self.lift.step(before, pad)
                self.stats["expanded"] += 1
                if not compatible(c, self.states[t]):
                    continue
                value = price+loss(c, self.targets.get(t))+prior(pad, previous, original)
                if pad & A and not previous & A:
                    # Small Mario's jump or swim sound request. Never
                    # require it for the unmodified controller schedule.
                    if c[0xff] not in (128, 4) and pad != original:
                        continue
                    value += 2.*abs(t-self.attacks.get(t, t))
                key = bucket(c, pad, "castle")+(c[0x400], c[0x705], c[0x707], c[0x416], pad)
                if key not in candidates or value < candidates[key][0]:
                    candidates[key] = value, c, path+bytes([pad])
        return diverse(candidates, width)

    def follow(self, cost, c, path, best_gain):
        """Price the downstream consequences until exact convergence."""
        begin, stop = self.first, self.last+1
        pads = self.pads
        before, after = pads[begin-2], pads[stop-1]
        if presses(before, path, after) != presses(before, pads[begin-1:stop-1], after):
            return None
        cost += prior(after, path[-1], after)-prior(after, pads[stop-2], after)
        if self.scores[stop]-cost < 2:
            return None
        self.stats["followed"] += 1
        for t in range(stop, self.limit+1):
            c = self.lift.step(c, pads[t-1])
            if not compatible(c, self.states[t]):
                return None
            cost += prior(pads[t-1], pads[t-2], pads[t-1])+loss(c, self.targets.get(t))
            gain = self.scores[t+1]-cost
            if gain < best_gain-12:
                return None
            if c == self.states[t]:
                self.stats["rejoined"] += 1
                return gain, path, t
        return None

    def search(self):
        if self.first > self.last:
            return None
        front = [(0., self.states[self.first-1], b"")]
        for t in range(self.first, self.last+1):
            front = self.expand(t, front, 144)
            if not front:
                return None
        best, gain = None, 2.
        for branch in sorted(front, key=lambda v: v[0])[:48]:
            candidate = self.follow(*branch, gain)
            if candidate and candidate[0] > gain:
                best, gain = candidate, candidate[0]
        return best

    def apply(self, gain, path, end):
        first = self.first
        goal = self.states[end]
        self.pads[first-1:self.last] = path
        for t in range(first, end+1):
            self.states[t] = self.lift.step(self.states[t-1], self.pads[t-1])
        if self.states[end] != goal:
            raise ValueError("motion repair did not rejoin the original lift")
        self.stats["edits"].append(dict(first=first, last=self.last, rejoin=end,
                                        gain=round(gain, 3)))


def improve(lift, pads, states, targets, settle):
    spans = regions(states, targets)
    stats = dict(regions=len(spans), expanded=0, followed=0, rejoined=0, edits=[])
    for span in spans[:32]:
        window = Window(lift, pads, states, targets, span, settle, stats)
        best = window.search()
        if best:
            window.apply(*best)
    return stats
