"""Repair a connected series of jumps on the way to a measured pipe.

An early brake can change the facing throughout one flight and the
fractional position on landing. The next several jumps may have to
change together before the two paths reach an identical state again.
"""
from __future__ import annotations

from heapq import nsmallest

from .smb_beam import BRAKE, camera, world_x
from .smb_repair import compatible, loss, prior, residual, wrong_pose
from .smb_search import A, B, DOWN, LEFT, RUN, signed
from .smb_track import diverse, valid


def start(states, targets, room):
    """Find repeated pose conflicts too far apart for the short repair."""
    exit_at = room["accepted"]
    first = max(room["origin"]+1, exit_at-540, 2)
    conflicts = []
    for t in range(first, exit_at):
        obs = targets.get(t)
        if obs is None or obs[8] < 750 or states[t][14] != 8:
            continue
        if not wrong_pose(states[t], obs) and max(residual(states[t], obs)[1:]) < 2:
            continue
        if not conflicts or t-conflicts[-1][-1] > 75:
            conflicts.append([])
        conflicts[-1].append(t)
    for times in conflicts:
        if times[-1]-times[0] < 20 or sum(wrong_pose(states[t], targets[t]) for t in times) < 5:
            continue
        begin = max(times[0]-44, first)
        if sum(s[255] == 128 for s in states[begin:exit_at]) >= 3:
            return begin


def flexible(pads, first, last):
    """A release can move by six updates without touching another press."""
    choices = set()
    for t in range(first, last+1):
        if not pads[t-2] & A or pads[t-1] & A:
            continue
        for j in range(t-1, max(t-7, first-1), -1):
            if not pads[j-2] & A:
                break
            choices.add(j)
        for j in range(t, min(t+6, last)):
            if pads[j] & A:
                break
            choices.add(j)
    return choices


def moves(pads, t, previous, can_release):
    pad = pads[t-1]
    if pad & DOWN:
        if not pad & A or bool(previous & A) == bool(pads[t-2] & A):
            yield pad, 0.
        return
    held = pad & A
    buttons = (held,)
    if can_release:
        buttons = (0, A) if previous & A else (0,)
    directions = (RUN, B, BRAKE)
    if pad & ~A not in directions:
        directions += (pad & ~A,)
    for a in buttons:
        if bool(a and not previous & A) == bool(held and not pads[t-2] & A):
            for direction in directions:
                yield direction | a, .12*(a != held)


def prune(options, old, width, guided):
    """Reserve part of the beam for paths close to a known feasible motion.

    The proximity terms are for ranking only. Keep the accumulated cost
    without them, and require byte equality at the eventual rejoin.
    """
    ranked = {}
    for key, (price, z, path) in options.items():
        dv = abs(signed(z[0x57])-signed(old[0x57]))
        dc = camera(z)-camera(old)
        dx = world_x(z)-world_x(old)
        bias = 1.5*dv+3.*abs(dc)+min(2*abs(dx-dc), 6)
        dist = abs(dx+(z[0x400]-old[0x400])/256.)
        close = .13*price+14*abs(dc)+4*dist+3*dv+4*(z[0x33] != old[0x33])+5*abs(z[0xce]-old[0xce])
        ranked[key] = (price+bias if guided else price), z, path, price, close
    chosen = nsmallest(width//5, ranked.values(), key=lambda p: p[4])
    seen = {p[2] for p in chosen}
    chosen.extend(p for p in diverse(ranked, width) if p[2] not in seen)
    return [(price, z, path) for _, z, path, price, _ in chosen[:width]]


def key(c, pad):
    return (c[0x86], c[0x71c], c[0x57], c[0x400], c[0x705] >> 5, c[0xce],
            c[0x416], c[0x9f], c[0x45], c[0x33], pad)


def allowed(c, old, obs):
    if c[255] != old[255] or not compatible(c, old):
        return False
    if obs and obs[4] >= 0:
        return abs(camera(c)-obs[4]) <= abs(camera(old)-obs[4])
    return True


def extend(lift, front, pads, t, old, obs, can_release, guided):
    options = {}
    for price, state, path in front:
        previous = path[-1] if path else pads[t-2]
        for pad, penalty in moves(pads, t, previous, can_release):
            c = lift.step(state, pad)
            if not allowed(c, old, obs):
                continue
            cost = price+prior(pad, previous, pads[t-1])+penalty+loss(c, obs)
            k = key(c, pad)
            if k not in options or cost < options[k][0]:
                options[k] = cost, c, path+bytes([pad])
    return prune(options, old, 192, guided)


def finish(lift, pads, states, targets, first, last, limit, front, goal):
    """Include all the effects of the fixed suffix in the comparison."""
    original = sum(loss(states[t], targets.get(t))+prior(pads[t-1], pads[t-2], pads[t-1])
                   for t in range(first, last+1))
    best, choice = 12., None
    for score, state, path in sorted(front, key=lambda q: q[0]):
        if score > original-3:
            break
        if path[-1] & A != pads[last-1] & A or not valid(state, goal):
            continue
        gain = original-score
        for t in range(last, limit+1):
            if t > last:
                state = lift.step(state, pads[t-1])
                obs = targets.get(t)
                if not allowed(state, states[t], obs):
                    break
                gain += loss(states[t], obs)-loss(state, obs)
            if state == states[t]:
                if gain > best:
                    choice, best = (path, t), gain
                break
    return choice


def trial(lift, pads, states, targets, info, goal, guided=True):
    first, last = info["first"], info["last"]
    choices = flexible(pads, first, last)
    front = [(0., states[first-1], b"")]
    for t in range(first, last+1):
        front = extend(lift, front, pads, t, states[t], targets.get(t), t in choices, guided)
        if not front:
            info["exhausted"] = t
            return
    info["arrivals"] = len(front)
    result = finish(lift, pads, states, targets, first, last, info["limit"], front, goal)
    if not result:
        return
    path, end = result
    state = states[first-1]
    before, after = 0., 0.
    for t in range(first, end+1):
        pad = path[t-first] if t <= last else pads[t-1]
        state = lift.step(state, pad)
        before += loss(states[t], targets.get(t))
        after += loss(state, targets.get(t))
    if state != states[end]:
        raise ValueError("jump sequence failed to rejoin")
    if before-after < 12:
        return
    info.update(rejoined=end, before=round(before, 4), after=round(after, 4))
    pads[first-1:last] = path


def earlier_brake(pads, room, first):
    """Fractional motion from a previous brake can survive several jumps."""
    floor = max(room["origin"]+1, room["accepted"]-540, 2)
    for t in range(first-1, floor-1, -1):
        if pads[t-1] & LEFT and not pads[t-2] & LEFT:
            return max(t-44, floor)


def revisit(lift, pads, states, targets, info, goal, room, marks, settle):
    """If motion guidance failed, try one wider, observation-ranked beam."""
    first = earlier_brake(pads, room, info["first"])
    if first is None or any(first <= t < info["first"] for t, *_ in marks):
        return info
    limit = min(first+settle, info["limit"])
    if limit < info["last"]:
        return info
    retry = dict(room=info["room"], first=first, last=info["last"], limit=limit, previous=info)
    trial(lift, pads, states, targets, retry, goal, guided=False)
    return retry


def refine(lift, initial, path, track, rooms, targets, settle):
    """Try disjoint multi-jump neighborhoods on generated pipe approaches."""
    pads, states = bytearray(path), [initial]
    for pad in pads:
        states.append(lift.step(states[-1], pad))
    trials = []
    for i, goal in enumerate(track[0]["rooms"][:-1]):
        if goal["goal"] != "pipe" or goal["mode"] == "swim":
            continue
        first = start(states, targets, rooms[i])
        if first is None:
            continue
        last = rooms[i]["accepted"]
        limit = min(first+settle, last+200, rooms[i+1]["origin"]-1, len(pads))
        if last > limit or any(first <= t <= limit for t, *_ in track[0]["marks"]):
            continue
        info = dict(room=i, first=first, last=last, limit=limit)
        trial(lift, pads, states, targets, info, goal)
        if "rejoined" not in info:
            info = revisit(lift, pads, states, targets, info, goal, rooms[i], track[0]["marks"], settle)
        trials.append(info)
        if len(trials) >= 3:
            break
    return bytes(pads), trials
