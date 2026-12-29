"""Polish the timing of jumps without changing the rest of a lifted route.

For each jump from a previously *searched* prefix, move the two edges of
its A press independently. Retain only candidates that rejoin every byte
of the old lifted state. Output and timing still need full Ratnes replay.
"""
from __future__ import annotations

from .smb_beam import coins, error, points
from .smb_search import A, jump


def loss(c, obs):
    if obs is None:
        return 0.
    q = error(c, obs)
    if obs[6] >= 0 and points(c) != obs[6]:
        q += 5
    if obs[5] >= 0 and coins(c) != obs[5]:
        q += 2
    return q


def replace(pads, start, stop, a, b):
    """One-based ticks. Both release times are exclusive."""
    left, right = min(start, a), max(stop, b)
    if left < 2 or b <= a or right > len(pads):
        return None
    # Do not merge this press with either neighbour or erase another one.
    if any(pads[i - 1] & A for i in range(left - 1, start)):
        return None
    if any(pads[i - 1] & A for i in range(stop, right + 1)):
        return None
    block = bytearray(pads[left - 1:right - 1])
    for i in range(left, right):
        block[i - left] = (block[i - left] & ~A) | int(a <= i < b)
    return left, block


def try_change(lift, pads, states, scores, targets, replacement, a, limit, metric=loss):
    left, block = replacement
    right = left + len(block)
    c = states[left - 1]
    trail = []
    before, after = 0., 0.
    for t in range(left, limit + 1):
        p = block[t - left] if t < right else pads[t - 1]
        d = lift.step(c, p)
        if t == a and not jump(c, d, p):
            return None
        if d[14] in (6, 11):
            return None
        before += scores[t]
        after += metric(d, targets.get(t))
        trail.append(d)
        c = d
        if t >= right - 1 and c == states[t]:
            return trail, before, after
        # Cost pruning is a search heuristic. The byte equality above is
        # mandatory, including when numerical scores tie.
        if t in (right + 50, right + 110) and before - after < 4:
            return None
    return None


def best_change(lift, pads, states, scores, targets, start, job, stats, metric=loss):
    stop = start
    while stop <= len(pads) and pads[stop - 1] & A:
        stop += 1
    if stop > len(pads) or stop - start > 50:
        return None
    radius = job.get("reach", 3)
    if sum(scores[max(0, start - radius):start + 70]) < 8:
        return None
    best, chosen = 4., None
    limit = min(start + job.get("settle", 360), len(pads))
    for a in range(start - radius, start + radius + 1):
        for b in range(stop - radius, stop + radius + 1):
            if a == start and b == stop:
                continue
            replacement = replace(pads, start, stop, a, b)
            if replacement is None:
                continue
            stats["tested"] += 1
            trial = try_change(lift, pads, states, scores, targets, replacement, a, limit, metric)
            if trial is None:
                continue
            stats["rejoined"] += 1
            trail, before, after = trial
            if job.get("motion"):
                from .smb_repair import compatible
                if any(not compatible(c, states[t]) for t, c in enumerate(trail, replacement[0])):
                    continue
            gain = before - after - .16 * (abs(start - a) + abs(stop - b)) - .5 * max(0, 3 - (b - a))
            if gain > best:
                event = [start, stop, a, b, len(trail), round(before, 3), round(after, 3)]
                best, chosen = gain, (replacement, trail, event)
    return chosen


def motion_targets(job, measurements):
    # Keep the plan's ten numerical measurement fields unchanged.
    # Only the motion objective receives the predicted animation class.
    poses = {i: bytes.fromhex(tag) for i, tag in job.get("poses", [])}
    return {o[1]: o+[poses[o[0]]] if o[0] in poses else o for o in measurements}


def retime(lift, seed, history, job, measurements, signals=()):
    targets = motion_targets(job, measurements)
    if not history or not any(1 <= t <= len(history) for t in targets):
        raise ValueError("no jump measurements inside the searched route")
    pads, states = bytearray(history), [seed]
    for p in pads:
        states.append(lift.step(states[-1], p))
    from . import smb_repair
    metric = smb_repair.loss if job.get("motion") else loss
    scores = [metric(c, targets.get(i)) for i, c in enumerate(states)]
    stats = dict(before=round(sum(scores), 4), edits=[], tested=0, rejoined=0)
    # A later takeoff must not cause the same press to be visited twice.
    launches = [t for t, p in enumerate(history, 1)
                if t > 1 and jump(states[t - 1], states[t], p)]
    for t in launches:
        if not jump(states[t - 1], states[t], pads[t - 1]):
            continue
        chosen = best_change(lift, pads, states, scores, targets, t, job, stats, metric)
        if chosen is None:
            continue
        (first, new), trail, event = chosen
        pads[first - 1:first - 1 + len(new)] = new
        states[first:first + len(trail)] = trail
        for i in range(first, first + len(trail)):
            scores[i] = metric(states[i], targets.get(i))
        stats["edits"].append(event)
    if job.get("motion"):
        reach = job.get("reach", 3) if job.get("poses") else 0
        stats["motion"] = smb_repair.improve(lift, pads, states, targets,
                                              job.get("settle", 360), reach, signals)
        scores = [metric(c, targets.get(i)) for i, c in enumerate(states)]
    stats["loss"] = round(sum(scores), 4)
    return bytes(pads), stats
