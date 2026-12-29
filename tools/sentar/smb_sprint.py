"""Use later flag evidence to distinguish earlier, nearly identical sprints.

A sprint at the speed limit can hide a fractional position for hundreds
of updates. Regenerate a few different approaches at the previous change
of speed, then test each against the later jump, award and countdown.
The middle keeps the original controls. Every state comes from the lift.
"""
from __future__ import annotations

from heapq import nsmallest

from .smb_ambiguity import observations
from .smb_beam import BRAKE, camera, world_x
from .smb_countdown import Approach, bonus, endings
from .smb_repair import loss, prior, residual
from .smb_search import A, B, RUN


def slowdown(pads, entry, launch):
    """The last change of direction with room to reach a stable speed again."""
    stop = launch-7
    step = next((i for i in range(stop, entry, -1) if pads[i-1] & ~A != RUN), None)
    if step is None or stop-step < 16:
        return None
    return max(2, entry+1, step-18), step+12, stop


def key(c):
    return world_x(c), c[0x400], c[0x57], c[0x705]


def consistent(state, old, obs):
    if state[14] != 8 or state[0x770] != 1:
        return False
    if state[0xff] != old[0xff] or state[0x1d] != old[0x1d]:
        return False
    if obs and obs[4] >= 0 and camera(state) != obs[4]:
        return False
    return state[0x7d0:0x7ff] == old[0x7d0:0x7ff]


def expand(a, targets, front, t, previous):
    original = a.pads[t-1]
    obs = targets.get(t)
    candidates = {}
    for price, seed, path in front:
        prev = path[-1] if path else previous
        for direction in (RUN, B, BRAKE):
            pad = direction | (original & A)
            c = a.lift.step(seed, pad)
            if not consistent(c, a.states[t], obs):
                continue
            cost = price + loss(c, obs) + prior(pad, prev, original)
            cell = key(c) + (pad, c[0x33], c[0xce], c[0x416])
            if cell not in candidates or cost < candidates[cell][0]:
                candidates[cell] = cost, c, path+bytes([pad])
    return nsmallest(512, candidates.values(), key=lambda p: p[0])


def bridge(a, state, last, stop, marks):
    """An unchanged sprint must preserve even unsampled visible proxies."""
    from .smb_route import projectile
    for t in range(last+1, stop+1):
        state = a.lift.step(state, a.pads[t-1])
        old = a.states[t]
        if observations(state) != observations(old) or state[255] != old[255]:
            return None
        for velocity, y in marks.get(t, ()):
            if projectile(state, velocity, y) != projectile(old, velocity, y):
                return None
    return state


def ancestors(a, targets, span, marks, stats):
    """Keep the best prefix in each fractional arrival cell.

    Related ideas are MAP-Elites (https://arxiv.org/abs/1504.04909)
    and choosing ancestors for a trajectory conditional on later data
    (https://arxiv.org/abs/1401.0604). This beam is deterministic.
    """
    first, last, stop = span
    front = [(0., a.states[first-1], b"")]
    for t in range(first, last+1):
        if not front:
            return
        front = expand(a, targets, front, t, a.pads[first-2])
    seen, arrivals = set(), {}
    for cost, c, path in front:
        if key(c) in seen:
            continue
        seen.add(key(c))
        seed = bridge(a, c, last, stop, marks)
        if seed is None:
            continue
        cell = key(seed)
        if cell not in arrivals:
            arrivals[cell] = cost, seed, path+a.pads[last:stop]
    stats.update(approaches=len(seen), arrivals=len(arrivals))
    # Keep a representative of every position before allocating more
    # trials to the same position with a different acceleration phase.
    result = {}
    for cell, rep in arrivals.items():
        result.setdefault(cell[:2], rep)
    stats["positions"] = len(result)
    first_choices = list(result.values())[:16]
    added = [v for v in arrivals.values() if v not in first_choices]
    yield from (first_choices+added)[:32]


def discrepancy(a, targets):
    """Require repeated vertical errors and independent takeoff evidence."""
    if abs(a.cue-a.launch) < .65 or abs(round(a.cue)-a.launch) > 2:
        return False
    errors = []
    for t in range(a.launch, min(a.launch+20, a.contact)):
        obs = targets.get(t)
        if obs and obs[8] >= 750 and residual(a.states[t], obs)[2] >= 3:
            errors.append(t)
    return len(errors) >= 2


def price(a, path, targets, start):
    state = a.states[start-1]
    total = 0.
    for t, pad in enumerate(path, start):
        state = a.lift.step(state, pad)
        total += loss(state, targets.get(t))
    return total


def trial(a, span, targets, marks):
    first, last, stop = span
    takeoff = round(a.cue)
    report = dict(first=first, slowdown_end=last, launch=a.launch, observed=a.cue,
                  tested=0, positions=0, projectiles=sum(map(len, marks.values())))
    options = [v for t, v in endings(a.launch, a.hold, a.contact, True) if t == takeoff]
    for cost, seed, path in ancestors(a, targets, span, marks, report):
        for controls in options:
            a.test(first, cost, seed, path, takeoff, controls)
    report["tested"] = a.trials
    if a.best is None:
        return report
    _, _, keys, award, joined, take = a.best
    if award != a.report["accepted"]:
        return report
    # Require a measured improvement through the exact rejoin, including
    # the earlier change in direction. No credit for a cheaper prior.
    old = a.pads[first-1:joined]
    revised = keys+a.pads[a.target:joined]
    before = price(a, old, targets, first)
    after = price(a, revised, targets, first)
    report.update(before=round(before, 4), after=round(after, 4))
    if after+4 < before:
        a.pads[first-1:a.target] = keys
        report.update(takeoff=take, rejoined=joined)
    return report


def refine(lift, initial, path, track, rooms, targets, settle):
    """Extra proposal on well-observed flag approaches, after local search."""
    from .smb_follow import split
    if not track[0].get("signals"):
        return path, []
    pads = bytearray(path)
    states = [initial]
    for pad in pads:
        states.append(lift.step(states[-1], pad))
    edits = []
    for i, (goal, rows) in enumerate(split(*track)):
        if goal["goal"] != "flag" or i+1 >= len(rooms):
            continue
        room = rooms[i]
        hint = room.get("countdown")
        if not hint or not bonus(states[hint["target"]], goal):
            continue
        end = hint["target"]
        images = [r[:4]+[r[4]+room["base"]]+r[5:] for r in rows]
        limit = min(rooms[i+1]["origin"]-1, end+settle, len(path))
        a = Approach(lift, pads, states, goal, images, room, hint, room["origin"], limit)
        if not a.find() or not discrepancy(a, targets):
            continue
        span = slowdown(pads, room["origin"], a.launch)
        if not span or span[0]+settle <= end:
            continue
        a.limit = limit = min(limit, span[0]+settle)
        marks = {}
        for t, v, y, _ in track[0]["marks"]:
            if span[0] <= t <= limit:
                marks.setdefault(t, []).append((v, y))
        if any(not span[1] < t <= span[2] for t in marks):
            continue
        a.pictures.update({t: p[:10] for t, p in targets.items() if span[2] < t <= a.contact})
        edits.append(trial(a, span, targets, marks))
    return bytes(pads), edits
