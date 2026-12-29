"""Use the moving score and timer to check the approach to a flag.

The display can stay almost stationary while the HUD counts down. A
sequence of score/timer pairs can date the first point conversion much
more precisely than one picture of the flag. Change actual inputs only.
"""
from __future__ import annotations

from collections import Counter
from itertools import product

from .smb_beam import BRAKE, camera, coins, error, facing, points, world_x
from .smb_search import A, B, CHANGES, RUN, jump
from .smb_track import timer, valid


def anchor(goal, rows):
    """Vote for the update with the first 50-point time bonus."""
    score, time = goal["score"], goal["timer"]
    # Repeated pictures of the same update cannot provide extra votes.
    samples = {(r[1], r[7], r[4]) for r in rows if 0 < r[7] < time
               and r[5] == goal["coins"] and r[6] == score + 50*(time-r[7])}
    votes = [(tick-(time-value)+1, x) for tick, value, x in samples]
    if len(votes) < 6:
        return None
    (at, scroll), count = Counter(votes).most_common(1)[0]
    if count < max(6, .8*len(votes)):
        return None
    return dict(target=at, scroll=scroll, votes=count, samples=len(votes))


def bonus(c, goal):
    return (points(c) == goal["score"]+50 and coins(c) == goal["coins"]
            and timer(c) == goal["timer"]-1)


def endings(launch, hold, contact, adjust):
    """Local changes to a takeoff, its release and the landing direction."""
    end = contact+6
    edges = [(end, end, RUN)]
    if adjust:
        for n in range(1, 6):
            for t in (contact-1, contact, contact+1):
                edges.append((t-n+1, t+1, BRAKE))
        for n in (2, 4, 5, 7):
            edges.append((contact-n-1, contact-1, B))
    radius = 2 if adjust else 0
    for take, duration in product(range(launch-radius, launch+radius+1),
                                  range(max(1, hold-4), hold+5)):
        for lo, hi, heading in edges:
            controls = bytes((heading if lo <= t < hi else RUN) | (A if take <= t < take+duration else 0)
                             for t in range(launch-6, end))
            yield take, controls


def penalty(after, previous, pad, picture):
    price = .32*CHANGES[previous ^ pad]+.02*(pad != RUN)
    if picture:
        price += error(after, picture, "score")+3*facing(after, picture)
    return price


class Approach:
    def __init__(self, lift, pads, states, goal, rows, report, hint, floor, limit):
        self.lift, self.states, self.pads = lift, states, pads
        self.goal, self.report, self.hint = goal, report, hint
        self.target = hint["target"]
        self.pictures = {r[1]: r for r in rows if floor <= r[1] <= self.target}
        self.floor, self.limit = floor, limit
        self.best = None
        self.trials = 0

    def find(self):
        """Locate the climb and final jump from the generated path."""
        q, h = self.pads, self.states
        t = self.report["accepted"]
        while t > self.floor and h[t-1][14] == 4:
            t -= 1
        if h[t][14] != 4:
            return False
        self.contact = t
        while t > max(self.floor+6, self.contact-100):
            t -= 1
            if jump(h[t-1], h[t], q[t-1]):
                self.launch = t
                self.hold = next((n for n in range(1, self.contact-t+1)
                                  if not q[t+n-1] & A), self.contact-t+1)
                self.cue = min((v[0] for v in self.goal["signals"] if abs(v[0]-t) <= 3),
                               key=lambda v: abs(v-t), default=t)
                return True
        return False

    def prefixes(self):
        """Vary an earlier slowdown if a sprint from the final step is too late."""
        q, h = self.pads, self.states
        end = self.launch-7
        first = max(end-300, self.floor)
        stop = next((t for t in range(end, first, -1) if q[t-1] & ~A != RUN), None)
        if stop is None or stop+6 >= end:
            return
        lo = stop
        while lo > first and q[lo-2] & ~A != RUN and stop-lo < 20:
            lo -= 1
        start, last = max(first, lo-5), stop+5
        choices = {}
        for begin in range(max(start, lo-4), lo+5):
            for resume in range(max(begin, stop-4), last+2):
                for n in range(min(18, resume-begin)+1):
                    keys = bytes((BRAKE if 0 <= t-begin < n else B if begin <= t < resume else RUN)
                                 | (q[t-1] & A) for t in range(start, last+1))
                    trial = self.prefix(start, keys, last, end)
                    if trial is None:
                        continue
                    price, c, keys = trial
                    # Give each fractional arrival its own trial before
                    # considering more visually similar approaches.
                    key = world_x(c), c[0x400], c[0x57]
                    if key not in choices or price < choices[key][0]:
                        choices[key] = trial
        for trial in sorted(choices.values(), key=lambda item: item[0])[:96]:
            yield (start, *trial)

    def prefix(self, start, keys, last, end):
        c = self.states[start-1]
        cost = 0.
        previous = self.pads[start-2]
        keys += self.pads[last:end]
        for t, v in enumerate(keys, start):
            after = self.lift.step(c, v)
            old = self.states[t]
            if after[14] != 8 or abs(world_x(after)-world_x(old)) > 5:
                return None
            if after[255] != old[255] or after[0x1d] != old[0x1d]:
                return None
            cost += penalty(after, previous, v, self.pictures.get(t))
            previous, c = v, after
        return cost, c, keys

    def test(self, start, price, seed, prefix, take, controls):
        self.trials += 1
        h, q = self.states, self.pads
        first = self.launch-6
        previous = prefix[-1] if prefix else q[first-2]
        c = seed
        price += 4*(take-self.cue)**2
        for t, v in enumerate(controls, first):
            after = self.lift.step(c, v)
            if (t == take) != jump(c, after, v):
                return
            price += penalty(after, previous, v, self.pictures.get(t))
            c, previous = after, v
            if c[14] == 4:
                break
            if c[14] != 8:
                return
        else:
            return
        contact = t
        award = None
        for t in range(contact+1, self.target+1):
            c = self.lift.step(c, 0)
            if c[14] == 5 and award is None:
                if not valid(c, self.goal):
                    return
                award = t
            if t in self.pictures:
                price += error(c, self.pictures[t], "score")
        if award is None or not bonus(c, self.goal) or camera(c) != self.hint["scroll"]:
            return
        if self.best and price >= self.best[0]:
            return
        path = prefix+controls[:contact-first+1]+bytes(self.target-contact)
        for t in range(self.target+1, self.limit+1):
            c = self.lift.step(c, q[t-1])
            if c == h[t]:
                self.best = price, start, path, award, t, take
                return

    def solve(self):
        if not self.find():
            return
        start = self.launch-6
        for take, keys in endings(self.launch, self.hold, self.contact, True):
            self.test(start, 0., self.states[start-1], b"", take, keys)
        if not self.best:
            for first, price, seed, prefix in self.prefixes():
                for take, keys in endings(self.launch, self.hold, self.contact, False):
                    self.test(first, price, seed, prefix, take, keys)
        self.hint.update(tested=self.trials)
        if self.best:
            price, first, keys, award, joined, take = self.best
            self.hint.update(first=first, rejoined=joined, initial_award=self.report["accepted"],
                             cost=round(price, 4), takeoff=[self.launch, take])
            self.report["accepted"] = award
            self.pads[first-1:self.target] = keys


def refine(lift, seed, path, parts, reports, marks):
    """Repair disjoint flag approaches and preserve the entire suffix."""
    pads, states = bytearray(path), [seed]
    for key in path:
        states.append(lift.step(states[-1], key))
    for i, ((goal, rows), report) in enumerate(zip(parts, reports)):
        if goal["goal"] != "flag" or i+1 == len(reports):
            continue
        hint = anchor(goal, rows)
        if hint is None:
            continue
        hint["scroll"] += report["base"]
        at = hint["target"]
        limit = reports[i+1]["origin"]-1
        # Keep every projectile observation on the unchanged trajectory,
        # even if a noisy track extends across a scene boundary.
        limit = min(limit, min((v[0]-1 for v in marks if v[0] >= at), default=limit))
        if not report["accepted"]+6 <= at <= min(limit-5, report["accepted"]+300):
            continue
        before = next((t for t in range(at-5, at+6) if bonus(states[t], goal)), None)
        if before is None:
            continue
        report["countdown"] = dict(hint, before=before)
        if before == at:
            continue
        floor = max(2, report["origin"], max((v[0]+1 for v in marks if v[0] < at), default=0))
        images = [p[:4]+[p[4]+report["base"]]+p[5:] for p in rows]
        solver = Approach(lift, pads, states, goal, images, report, report["countdown"], floor, limit)
        solver.solve()
    return bytes(pads)
