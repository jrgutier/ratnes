"""Reconsider a sequence of swim strokes after the camera refinement.

A press while already swimming can trigger another stroke. There is no
grounded takeoff to retime. Search both A choices at each update and
measure the trajectory between the recorded entry and the generated
pipe exit. The directions and every input outside the room stay fixed.
"""
from __future__ import annotations

from heapq import nsmallest

from .smb_repair import compatible, loss
from .smb_search import A
from .smb_track import make_key, stroke_loss, strokes


def effort(pad, prev, original, trigger):
    change = .15*(pad != prev) + .01*(pad != original)
    if pad & A and not prev & A:
        change += 1.55
        if not trigger:
            change += 2.
    return change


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
                if not compatible(state, prior) or loss(state, point) != loss(prior, point):
                    break
        return None

    def refine(self):
        original = self.measure(self.pads[self.start-1:self.end])
        result = dict(first=self.start, last=self.end, before=original)
        front = [(0., self.states[self.start-1], b"", -100)]
        for t in range(self.start, self.end+1):
            front = self.step(t, front)
            if not front:
                break
        result.update(expanded=self.expanded)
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
