"""Constrained local search between full lifted states on a generated route.

Use the first replay to find persistent disagreements. Inside each window
try different directions and nearby jump edges. Continue with the original
inputs until every byte of state agrees again. Never splice saved RAM.
"""
from __future__ import annotations

from .smb_beam import bucket, camera, coins, points, sprite
from .smb_search import A, B, CHANGES, DOWN, LEFT, RIGHT, RUN
from .smb_track import diverse, pulses, score_sound

DIRECTIONS = (RUN, LEFT | B, B, RIGHT, 0, LEFT)


def residual(c, obs):
    x, y = sprite(c)
    scroll = abs(camera(c)-obs[4]) if obs[4] >= 0 else 0
    if obs[8] < 680:
        return scroll, 0, 0
    return scroll, abs(x-obs[2]), abs(y-obs[3])


def wrong_pose(c, obs):
    """Compare the tile and attribute class identified in another video block."""
    if len(obs) <= 10:
        return False
    return c[0x215:0x224:4]+c[0x216:0x224:4] != obs[10]


def loss(c, obs):
    if obs is None:
        return 0.
    dc, dx, dy = residual(c, obs)
    value = 2.6*min(6, dc)+2.*min(dx, 9)+1.9*min(dy, 10)
    if wrong_pose(c, obs):
        value += 4.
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
        if not scroll and (obs[8] < 750 or max(x, y) < 2) and not wrong_pose(states[t], obs):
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
    def __init__(self, lift, pads, states, targets, span, settle, stats, reach=0, audio=None):
        self.lift, self.pads, self.states, self.targets = lift, pads, states, targets
        self.stats = stats
        first = max(span[0]-58, 2)
        while first < span[0] and states[first][14] != 8:
            first += 1
        self.first, self.last = first, min(span[-1]+24, len(pads)-1)
        self.limit = min(self.last+settle, len(pads))
        self.flexible, self.attacks = edges(pads, first, self.last)
        self.reach = reach
        self.audio = audio
        if reach:
            self.schedule = [t for t in range(first, self.last+2) if (pads[t-1]^pads[t-2]) & A]
        self.scores = {first: 0.}
        for t in range(first, self.limit+1):
            cost = loss(states[t], targets.get(t))+prior(pads[t-1], pads[t-2], pads[t-1])
            self.scores[t+1] = self.scores[t]+cost

    def proposals(self, t, before, previous, used):
        original = self.pads[t-1]
        if not self.reach:
            for pad in controls(before, original, previous, t, self.flexible, self.attacks):
                penalty = 2.*abs(t-self.attacks.get(t, t)) if pad & A and not previous & A else 0.
                yield pad, penalty, used
            return
        for change, price, count in transitions(self.schedule, used, t, self.last+1, self.reach):
            held = (previous & A) ^ change
            if before[14] != 8 or original & DOWN:
                if original & A == held:
                    yield original, price, count
            else:
                for direction in DIRECTIONS:
                    yield direction | held, price, count

    def expand(self, t, front, width):
        original = self.pads[t-1]
        obs = self.targets.get(t)
        candidates = {}
        for price, before, path, used in front:
            previous = path[-1] if path else self.pads[t-2]
            for pad, penalty, count in self.proposals(t, before, previous, used):
                c = self.lift.step(before, pad)
                self.stats["expanded"] += 1
                if not compatible(c, self.states[t]):
                    continue
                if self.reach and obs and obs[4] >= 0 and camera(c) != obs[4]:
                    continue
                value = price+loss(c, obs)+prior(pad, previous, original)+penalty
                if pad & A and not previous & A:
                    # Small Mario's jump or swim sound request. Never
                    # require it for the unmodified controller schedule.
                    if c[0xff] not in (128, 4) and pad != original:
                        continue
                key = bucket(c, pad, "castle")+(c[0x400], c[0x705], c[0x707], c[0x416], pad, count)
                if key not in candidates or value < candidates[key][0]:
                    candidates[key] = value, c, path+bytes([pad]), count
        return diverse(candidates, width)

    def follow(self, cost, c, path, used, best_gain):
        """Price the downstream consequences until exact convergence."""
        begin, stop = self.first, self.last+1
        pads = self.pads
        before, after = pads[begin-2], pads[stop-1]
        if self.reach:
            # The last edge may fall on the fixed pad just outside this
            # window. Price it and require the complete schedule there.
            changed = (path[-1]^after) & A
            final = next((price for edge, price, n in
                          transitions(self.schedule, used, stop, stop, self.reach)
                          if edge == changed and n == len(self.schedule)), None)
            if final is None:
                return None
            cost += final
        elif presses(before, path, after) != presses(before, pads[begin-1:stop-1], after):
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

    def preserves_cues(self, path, end):
        """Require the extra pass to preserve or improve the measured sounds.

        Include one complete cue window on each side. An earlier picture
        alignment can otherwise move the takeoff off a clear audio peak.
        """
        if not self.audio:
            return True
        first, stop = max(1, self.first-6), min(len(self.pads), end+6)
        if not any(t in self.audio for t in range(first, stop+1)):
            return True
        old = self.pads[first-1:stop]
        new = bytearray(old)
        new[self.first-first:self.last-first+1] = path
        state = self.states[first-1]
        prior_cost = score_sound(self.lift, state, first, old, self.audio)
        if score_sound(self.lift, state, first, new, self.audio) <= prior_cost+1e-6:
            return True
        self.stats["sound_vetoes"] += 1
        return False

    def search(self):
        if self.first > self.last:
            return None
        front = [(0., self.states[self.first-1], b"", 0)]
        for t in range(self.first, self.last+1):
            front = self.expand(t, front, 640 if self.reach else 144)
            if not front:
                return None
        best, gain = None, 2.
        for branch in sorted(front, key=lambda v: v[0])[:48]:
            candidate = self.follow(*branch, gain)
            if candidate and candidate[0] > gain and self.preserves_cues(candidate[1], candidate[2]):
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
        edit = dict(first=first, last=self.last, rejoin=end, gain=round(gain, 3))
        if self.reach:
            edit.update(ordered_edges=len(self.schedule), reach=self.reach)
        self.stats["edits"].append(edit)


def transitions(schedule, used, t, stop, reach):
    """One state per number of A edges consumed, including the exit boundary.

    A branch that spent two presses near the first onset cannot stand in
    for one that still owes a press. Preserve the order of both edges.
    """
    remaining = len(schedule)-used
    if not remaining:
        yield 0, 0., used
        return
    dt = t-schedule[used]
    if dt < reach and stop-t >= remaining:
        yield 0, 0., used
    if abs(dt) <= reach:
        yield 1, .35*abs(dt), used+1


def missed_arcs(states, targets):
    """Bound the wider search to repeated, substantial vertical residuals."""
    for span in regions(states, targets):
        count = sum(residual(states[t], targets[t])[2] >= 4 for t in span)
        if count >= 2 and sum(loss(states[t], targets[t]) for t in span) >= 19:
            yield span


def improve(lift, pads, states, targets, settle, reach=0, signals=()):
    spans = regions(states, targets)
    stats = dict(regions=len(spans), expanded=0, followed=0, rejoined=0, edits=[])
    for span in spans[:32]:
        window = Window(lift, pads, states, targets, span, settle, stats)
        best = window.search()
        if best:
            window.apply(*best)
    if reach:
        # A second proposal can assume exact integer scroll, since the
        # original, noise-tolerant result is retained if this is wrong.
        extra = list(missed_arcs(states, targets))[:8]
        stats.update(arc_trials=len(extra), sound_vetoes=0)
        audio = pulses(signals)
        for span in extra:
            window = Window(lift, pads, states, targets, span, settle, stats, reach, audio)
            best = window.search()
            if best:
                window.apply(*best)
    return stats
