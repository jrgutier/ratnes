"""Reconsider a sequence of swim strokes after the camera refinement.

A press while already swimming can trigger another stroke. There is no
grounded takeoff to retime. Search both A choices at each update and
measure the trajectory between the recorded entry and the generated
pipe exit. A second, ordered search can reconsider steering near a stroke.
Every input outside the room stays fixed.
"""
from __future__ import annotations

from heapq import nsmallest

from .smb_beam import BRAKE, sprite, world_x
from .smb_repair import compatible, loss
from .smb_search import A, B, RUN, signed
from .smb_track import diverse, make_key, stroke_loss, strokes


def effort(pad, prev, original, trigger):
    change = .15*(pad != prev) + .01*(pad != original)
    if pad & A and not prev & A:
        change += 1.55
        if not trigger:
            change += 2.
    return change


def windows(presses, requests, cues, start, end):
    """Keep the order of the original presses, including silent ones.

    A strong sound may move a press within its own observation window.
    Never cross the next press, or assign a sound to two presses.
    """
    voiced = set(requests)
    if not voiced or not voiced.issubset(presses):
        return {}
    slots = {}
    for i, t in enumerate(presses):
        lo = hi = t
        cue = cues.get(t)
        if t in voiced and cue and cue[0] >= .5:
            _, first, last, heard = cue
            left = max(start, first, presses[i-1]+2 if i else start)
            right = min(end, last, presses[i+1]-2 if i+1 < len(presses) else end)
            while lo > left and abs(lo-1-heard) <= abs(t-heard):
                lo -= 1
            while hi < right and abs(hi+1-heard) <= abs(t-heard):
                hi += 1
        for k in range(lo, hi+1):
            if k in slots:
                return {}
            slots[k] = lo, hi, t in voiced
    return slots


def attacks(slot, t, prev, recent):
    """Return the A bit and whether the step must request a stroke."""
    if slot is None or recent >= slot[0]:
        yield 0, False
        if prev & A:
            yield A, False
        return
    if not prev & A:
        yield A, slot[2]
    if t < slot[1]:
        yield 0, False
        if prev & A:
            yield A, False


def guide(options, original, width):
    """Reserve part of the beam for similar horizontal momentum.

    A stroke can change the fractional horizontal position. A fraction
    of a pixel lost now may only become important at a later obstacle.
    The proximity score is discarded after pruning.
    """
    def rank(item):
        cost, c = item[:2]
        dv = abs(signed(c[0x57])-signed(original[0x57]))
        dx = abs(world_x(c)-world_x(original)+(c[0x400]-original[0x400])/256.)
        dy = abs(sprite(c)[1]-sprite(original)[1])
        return cost+12*min(4, dx)+1.3*dv+.6*dy

    chosen = nsmallest(width//3, options.values(), key=rank)
    seen = {v[2] for v in chosen}
    chosen.extend(v for v in diverse(options, width) if v[2] not in seen)
    return sorted(chosen[:width], key=lambda v: v[0])


def steering(pad, active):
    """Allow a brief slowdown near an observed stroke, keeping B held."""
    base = pad & ~A
    if active and base in (RUN, B, BRAKE):
        return RUN, B, BRAKE
    return (base,)


def direction_cost(pad, previous, old):
    return .65*((pad ^ previous) & ~A != 0) + .07*((pad ^ old) & ~A != 0)


class Water:
    def __init__(self, lift, pads, states, targets, start, end, limit, peaks):
        self.lift, self.pads, self.states, self.targets = lift, pads, states, targets
        self.start, self.end, self.limit = start, end, limit
        self.cues = strokes(peaks)
        self.expanded = 0

    def step(self, t, front):
        original = self.pads[t-1]
        cue = self.cues.get(t)
        candidates = {}
        for cost, before, path, recent in front:
            prev = path[-1] if path else self.pads[t-2]
            for pad in (original & ~A, original | A):
                after = self.lift.step(before, pad)
                self.expanded += 1
                if not compatible(after, self.states[t]):
                    continue
                triggered = after[0xff] == 4
                last = t if triggered else recent
                value = cost + loss(after, self.targets.get(t))
                value += effort(pad, prev, original, triggered) + stroke_loss(cue, t, triggered, recent)
                # Preserve fractional movement and whether a cue has
                # already been used, even at the same screen position.
                key = make_key(after, pad, "swim") + (bool(cue and last >= cue[1]),)
                if key not in candidates or value < candidates[key][0]:
                    candidates[key] = value, after, path+bytes([pad]), last
        return nsmallest(160, candidates.values(), key=lambda item: item[0])

    def measure(self, path):
        state = self.states[self.start-1]
        recent = -100
        prev = self.pads[self.start-2]
        picture, sound, cost = 0., 0., 0.
        requests, attacks = [], []
        for t, pad in enumerate(path, self.start):
            state = self.lift.step(state, pad)
            picture += loss(state, self.targets.get(t))
            triggered = state[0xff] == 4
            sound += stroke_loss(self.cues.get(t), t, triggered, recent)
            cost += effort(pad, prev, self.pads[t-1], triggered)
            if triggered:
                recent = t
                requests.append(t)
            if pad & A and not prev & A:
                attacks.append(t)
            prev = pad
        return dict(motion=round(picture, 4), sound=round(sound, 4), requests=requests,
                    presses=attacks, cost=round(cost+sound+picture, 4))

    def rejoin(self, state):
        for t in range(self.end, self.limit+1):
            if state == self.states[t]:
                return t
            if t < self.limit:
                state = self.lift.step(state, self.pads[t])
                prior = self.states[t+1]
                point = self.targets.get(t+1)
                if (state[255] != prior[255] or not compatible(state, prior)
                        or loss(state, point) != loss(prior, point)):
                    break
        return None

    def coast(self, path, at, until):
        """Try releasing Right before an isolated reversal instead.

        Compare against the candidate, including the fixed suffix until
        full rejoin. Never trade a changed sound request for a simpler input.
        """
        seed = self.states[self.start-1]
        states = [seed]
        for p in path:
            states.append(self.lift.step(states[-1], p))
        first = at
        while first > max(0, at-24) and path[first-1] & ~A == RUN:
            first -= 1
        # Prefer holding Right through the whole stretch, then a short
        # coast. Try a one-update tap last, as in the smoother probe.
        for length in (0, 2, 3, 4, 5, 6, 1):
            starts = range(at-length+1, first-1, -1) if length else (at,)
            for i in starts:
                candidate = bytearray(path)
                candidate[at] = RUN | (path[at] & A)
                for k in range(i, i+length):
                    candidate[k] = B | (path[k] & A)
                if self.coast_matches(candidate, states, min(at, i), until):
                    return bytes(candidate), [at+self.start, i+self.start, length]
        return path, None

    def coast_matches(self, path, states, first, until):
        state = states[first]
        delta = 0.
        for j in range(first, len(path)):
            t = self.start+j
            state = self.lift.step(state, path[j])
            before = states[j+1]
            if (state[255] != before[255] or not compatible(state, before)
                    or not compatible(state, self.states[t])):
                return False
            obs = self.targets.get(t)
            delta += loss(state, obs)-loss(before, obs)
        return delta <= 0 and self.rejoin(state) == until

    def smooth(self, path, until):
        changes = []
        for i in range(1, len(path)-1):
            if (path[i] & ~A != BRAKE or self.pads[self.start-1+i] & ~A == BRAKE
                    or path[i-1] & ~A != RUN or path[i+1] & ~A != RUN):
                continue
            path, edit = self.coast(path, i, until)
            if edit:
                changes.append(edit)
            # Limit this optional post-pass to the first new reversal.
            break
        return path, changes

    def ordered_step(self, t, front, slot):
        cue = self.cues.get(t)
        original, target = self.pads[t-1], self.states[t]
        turn = (slot or cue) and self.states[t-1][14] == 8
        options = {}
        for cost, before, path, recent in front:
            prev = path[-1] if path else self.pads[t-2]
            for a, hit in attacks(slot, t, prev, recent):
                for keys in steering(original, turn):
                    pad = keys | a
                    after = self.lift.step(before, pad)
                    self.expanded += 1
                    if (after[255] == 4) != hit or not compatible(after, target):
                        continue
                    if after[255] != target[255] and {after[255], target[255]} != {0, 4}:
                        continue
                    last = t if hit else recent
                    value = cost+loss(after, self.targets.get(t))
                    value += effort(pad, prev, original, hit)+stroke_loss(cue, t, hit, recent)
                    value += direction_cost(pad, prev, original)
                    key = make_key(after, pad, "swim") + (after[0x416], pad, bool(cue and last >= cue[1]))
                    if key not in options or value < options[key][0]:
                        options[key] = value, after, path+bytes([pad]), last
        return guide(options, target, 160)

    def ordered(self, slots):
        # Keep the already feasible prefix through every pruning step.
        ref, recent = 0., -100
        front = [(ref, self.states[self.start-1], b"", recent)]
        for t in range(self.start, self.end+1):
            front = self.ordered_step(t, front, slots.get(t))
            prev, pad = self.pads[t-2:t]
            state = self.states[t]
            hit = state[255] == 4
            ref += loss(state, self.targets.get(t)) + stroke_loss(self.cues.get(t), t, hit, recent)
            ref += effort(pad, prev, pad, hit) + direction_cost(pad, prev, pad)
            if hit:
                recent = t
            path = bytes(self.pads[self.start-1:t])
            if not any(v[2] == path for v in front):
                front.append((ref, state, path, recent))
        return sorted(front, key=lambda v: v[0])

    def retry(self, result):
        old = result["before"]
        slots = windows(old["presses"], old["requests"], self.cues, self.start, self.end)
        if not slots:
            return
        result["ordered"] = False
        ref = self.pads[self.start-1:self.end]
        prior = sum(direction_cost(p, self.pads[t-2], p) for t, p in enumerate(ref, self.start))
        for value, state, path, _ in self.ordered(slots):
            if value >= old["cost"]+prior-2.:
                break
            if path[-1] & A != ref[-1] & A:
                continue
            joined = self.rejoin(state)
            if joined is None:
                continue
            trial = self.measure(path)
            if (trial["motion"] > old["motion"] or trial["sound"] > old["sound"]
                    or trial["cost"] >= old["cost"]-2.):
                continue
            path, coasts = self.smooth(path, joined)
            trial = self.measure(path)
            if (trial["cost"] >= old["cost"]-2. or trial["motion"] > old["motion"]
                    or trial["sound"] > old["sound"]):
                continue
            self.pads[self.start-1:self.end] = path
            result.update(after=trial, rejoined=joined, ordered=True, coasts=coasts)
            return

    def refine(self):
        original = self.measure(self.pads[self.start-1:self.end])
        result = dict(first=self.start, last=self.end, before=original)
        front = [(0., self.states[self.start-1], b"", -100)]
        for t in range(self.start, self.end+1):
            front = self.step(t, front)
            if not front:
                result["exhausted"] = t
                break
        for value, state, path, _ in front:
            if value >= original["cost"]-2.:
                break
            joined = self.rejoin(state)
            if joined is None:
                continue
            trial = self.measure(path)
            if trial["motion"] > original["motion"] or trial["sound"] > original["sound"]:
                continue
            self.pads[self.start-1:self.end] = path
            result.update(after=trial, rejoined=joined)
            break
        if "after" not in result:
            self.retry(result)
        result.update(expanded=self.expanded)
        return result


def refine(lift, seed, path, track, reports, targets, settle):
    """Consider each measured swim separately, preserving the rest of the route."""
    rooms = track["rooms"]
    if not any(room.get("strokes") for room in rooms):
        return path, []
    states, pads = [seed], bytearray(path)
    for key in path:
        states.append(lift.step(states[-1], key))
    results = []
    for i, (job, report) in enumerate(zip(rooms, reports)):
        if not job.get("strokes") or i+1 == len(reports):
            continue
        start, end = report["origin"], report["accepted"]
        limit = min(end+settle, reports[i+1]["origin"]-1)
        if not 2 <= start < end <= limit < len(states):
            continue
        if sum(1 for t, v in targets.items() if start <= t <= end and v[8] >= 680) < 12:
            continue
        window = Water(lift, pads, states, targets, start, end, limit, job["strokes"])
        results.append(window.refine())
    return bytes(pads), results
