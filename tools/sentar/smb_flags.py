"""Search the short approach to an immediate SMB pole award.

A pose-only beam often finds an ordinary slide. Retry using the measured
score transition, the launch from the staircase and a local collision
search. These restrictions are hypotheses about a route, not a test of
whether a different route can exist.
"""
from __future__ import annotations

from functools import lru_cache
from itertools import product

from .smb_beam import BRAKE, advance, error, facing, points, world_x
from .smb_search import A, B, CHANGES, RUN, jump
from .smb_vision import sprite

HEADINGS = (RUN, BRAKE, B)
HOPS = tuple(p | A for p in HEADINGS)
CONTACT_LIMIT = 9


def collision_key(c, p):
    return (c[0x86], c[0x57], c[0x400], c[0x705], c[0xce], c[0x9f],
            c[0x45], c[0x1d], c[0x33], c[0x490], p & A)


def collision(lift, seed, heading, pole):
    """Keep velocity, facing and fractional X through contact with the base."""
    frontier = [(0., seed, b"")]
    best = None
    for i in range(CONTACT_LIMIT):
        branches = {}
        for cost, c, path in frontier:
            old = path[-1] if path else heading
            pads = HOPS if c[0x1d] == 0 else HOPS + HEADINGS if old & A else HEADINGS
            for p in pads:
                q = cost + CHANGES[p ^ old] + .1 * (p != old) + .008 * (p != RUN)
                if best and q >= best[0]:
                    # We stop at the earliest contact. An equal cost here
                    # cannot improve its tie break or start a later layer.
                    continue
                d = lift.step(c, p)
                if d[14] == 5:
                    if best is None or q < best[0]:
                        best = q, d, path + bytes([p])
                    continue
                if d[14] != 8 or d[0xce] < seed[0xce]:
                    continue
                if world_x(d) < pole - 5 - max(0, 2 - i) * 2:
                    continue
                if d[0x1d] == 0 and d[0xce] != 176:
                    continue
                key = collision_key(d, p)
                if key not in branches or q < branches[key][0]:
                    branches[key] = q, d, path + bytes([p])
        if not branches or best:
            break
        frontier = branches.values()
    return best


def flight(lift, history, c, first, takeoff, brake, count):
    states, pads = [], bytearray()
    for j in range(first, takeoff + 34):
        p = BRAKE if brake <= j < brake + count else RUN
        if j >= takeoff or j <= takeoff - 2 and history[j - 1] & A:
            p |= A
        d = lift.step(c, p)
        if j == takeoff and (not jump(c, d, p) or sprite(d)[1] != 92):
            return None
        states.append(d)
        pads.append(p)
        c = d
    return states, bytes(pads)


def approaches(lift, history, anchor, launch, reach, pole):
    first = launch - 11
    starts = range(launch - reach, launch + reach + 1)
    for take, brake, count in product(starts, range(first, launch + 6), range(14)):
        if not count and brake != launch:
            continue
        trial = flight(lift, history, anchor, first, take, brake, count)
        if not trial:
            continue
        states, pads = trial
        for hold in range(26, 33):
            k = take + hold - first
            c, path = states[k - 1], pads[:k]
            for _ in range(62):
                c = lift.step(c, RUN)
                path += bytes([RUN])
                if c[0x9f] == 4 and 156 <= c[0xce] <= 159 and c[0xb5] == 1:
                    if world_x(c) == pole - 7:
                        yield c, path, (take, hold, brake, count)
                    break


def measure(lift, targets, path, start, state, impact, cost):
    positions = {}
    for j, p in enumerate(path + bytes(15), start + 1):
        state = lift.step(state, p)
        positions[j] = state
    candidates = []
    for offset in range(-3, 4):
        v = 0.
        for o in targets:
            c = positions.get(o[1] + offset)
            if c:
                v += error(c, o) + 7 * facing(c, o)
        v += 4 * abs(start + len(path) - impact - offset) + abs(offset) * 1.3 + cost * 1.3
        candidates.append((v, offset))
    return min(candidates)


def flag(lift, initial, history, job, targets):
    launch, pole, c = 0, None, initial
    for t, p in enumerate(history, 1):
        d = lift.step(c, p)
        if jump(c, d, p) and sprite(c)[1] == 97:
            launch = t
        if d[0x1b] == 48:
            pole = d[0x73] * 256 + d[0x8c]
        c = d
    if launch < 13 or pole is None:
        raise ValueError("missing staircase takeoff or pole in tentative route")
    start = launch - 12
    prefix = history[:start]
    anchor = advance(lift, initial, prefix)
    pts = [v for v in targets if v[1] >= start + 3]
    hits = [v[1] for v in pts if v[6] == job["score"] and v[1] >= launch]
    impact = min(hits, default=launch + 84) - 1
    options = []
    # Distinct staircase approaches often reach a byte-for-byte identical
    # machine. Cache the local search, but measure every distinct prefix.
    solve = lru_cache(maxsize=512)(collision)
    for c, path, events in approaches(lift, history, anchor, launch, job.get("reach", 3), pole):
        if "contact" in job and not 1 <= job["contact"] - start - len(path) <= CONTACT_LIMIT:
            continue
        solution = solve(lift, c, path[-1], pole)
        if not solution or points(solution[1]) != job["score"]:
            continue
        cost, d, rest = solution
        trial = path + rest
        time = int("".join(map(str, d[0x7f8:0x7fb])))
        if "timer" in job and time != job["timer"]:
            continue
        if "contact" in job and start + len(trial) != job["contact"]:
            continue
        loss, offset = measure(lift, pts, trial, start, anchor, impact, cost)
        options.append((loss, offset, events, trial, time))
    if not options:
        raise ValueError("no immediate award met the requested score and timing")
    loss, offset, events, path, time = min(options, key=lambda v: v[0])
    return prefix + path, dict(loss=round(loss, 6), offset=offset, options=len(options),
                               events=events, timer=time, pole=pole)
