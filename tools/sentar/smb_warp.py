"""Beam refinements for the lower and upper SMB warp rooms.

The plan locates the staircase, landing, and obscured portions in time.
Launch, reversal, hold and release lengths are searched. A successful
transition has to enter the requested pipe in the simulation.
"""
from __future__ import annotations

from itertools import product

from .smb_beam import BRAKE, advance, error
from .smb_scroll import camera
from .smb_search import A, B, DOWN, RUN, signed
from .smb_vision import sprite


def span(pair):
    return range(pair[0], pair[1] + 1)


def hold(lift, c, h, p, count):
    if count < 0:
        raise ValueError("negative hold in warp search")
    keys = bytes([p]) * count
    return advance(lift, c, keys), h + keys


def land(lift, c, h, p, limit):
    for _ in range(limit):
        if c[0x1d] == 0:
            break
        c = lift.step(c, p)
        h += bytes([p])
    return c, h


def approach(lift, seed, prefix, take, width, reverse, limit):
    a, h = hold(lift, seed, prefix, RUN, take - 1 - len(prefix))
    b, h = hold(lift, a, h, RUN | A, width)
    b, h = hold(lift, b, h, RUN, reverse - 1 - len(h))
    return land(lift, b, h, BRAKE, limit)


def hop(lift, c, h, width, limit=27):
    c, h = hold(lift, c, h, BRAKE | A, width)
    return land(lift, c, h, BRAKE, limit)


def enter(lift, c, h, width):
    c, h = hop(lift, c, h, width, 39)
    if sprite(c)[1] != 145:
        return c, h
    for _ in range(9):
        d = lift.step(c, DOWN | B)
        if d[14] == 3:
            return d, h + bytes([DOWN | B])
        c = lift.step(c, BRAKE)
        h += bytes([BRAKE])
    return c, h


def lower_pool(lift, seed, prefix, job):
    pool = {}
    for take, width, reverse in product(span(job["take"]), range(18, 22), span(job["reverse"])):
        c, h = approach(lift, seed, prefix, take, width, reverse, 42)
        if c[0x1d] or sprite(c)[1] != 193:
            continue
        for jump in range(7, 15):
            a, q = hop(lift, c, h, jump)
            if a[0x1d] or sprite(a)[1] != 145:
                continue
            key = len(q), sprite(a)[0], signed(a[0x57]), camera(a)
            price = abs(take - sum(job["take"]) // 2) + abs(width - 20) + abs(len(h) - job["land"])
            if key not in pool or pool[key][0] > price:
                pool[key] = price, q, a
    return pool.values()


def lower_loss(lift, c, path, first, targets):
    cells = {}
    for t, p in enumerate(path[first - 1:] + bytes(30), first):
        c = lift.step(c, p)
        cells[t] = (*sprite(c), camera(c))
    scores = []
    for offset in range(-3, 8):
        loss = 0.
        for o in targets:
            j = o[1] + offset
            if j in cells:
                x, y, scroll = cells[j]
                if o[8] >= 0:
                    loss += abs(x - o[2]) + abs(y - o[3])
                if o[4] >= 0:
                    loss += .33 * abs(scroll - o[4])
        scores.append((loss, offset))
    return min(scores)


def lower(lift, seed, prefix, job, targets):
    use = [v for v in targets if job["crop"][0] <= v[0] <= job["crop"][1]
           and (v[8] >= 0 or v[4] >= 0)]
    candidates = []
    for _, q, a in lower_pool(lift, seed, prefix, job):
        for delay in range(7):
            b, r = hold(lift, a, q, BRAKE, delay)
            for width in range(3, 14):
                d, z = enter(lift, b, r, width)
                if d[14] != 3 or len(z) > job["end"]:
                    continue
                loss, offset = lower_loss(lift, seed, z, len(prefix) + 1, use)
                candidates.append((loss, offset, z))
    if not candidates or not use:
        raise ValueError("no measured lower warp entry")
    loss, offset, path = min(candidates, key=lambda item: item[0])
    return path, dict(loss=round(loss, 5), offset=offset, options=len(candidates))


def upper_loss(lift, seed, first, job, targets, path):
    cost = [0.] * 7
    c = seed
    for j, p in enumerate(path[first - 1:] + bytes(5), first):
        c = lift.step(c, p)
        for offset in range(-3, 4):
            if job["hidden"][0] <= j <= job["hidden"][1]:
                if 29 <= sprite(c)[1] < 220:
                    cost[offset + 3] += 80
                continue
            obs = targets.get(j - offset)
            if obs and obs[8] >= 470:
                cost[offset + 3] += error(c, obs)
    return min((v, d - 3) for d, v in enumerate(cost))


def upper(lift, seed, prefix, job, targets):
    first = len(prefix) + 1
    obs = {o[1]: o for o in targets if o[1] >= first - 2}
    initial, middle, final = [], [], []
    for width, reverse in product(range(9, 31), span(job["reverse"])):
        c, h = approach(lift, seed, prefix, first, width, reverse, 63)
        x, y = sprite(c)
        if c[0x1d] or y != 145 or x < 150:
            continue
        loss, _ = upper_loss(lift, seed, first, job, obs, h)
        initial.append((loss, h, c))
    initial.sort(key=lambda item: item[0])
    for _, h, c in initial[:64]:
        for wait in range(13):
            d, k = hold(lift, c, h, BRAKE, wait)
            for width in range(1, 10):
                b, u = hop(lift, d, k, width)
                if b[0x1d] or sprite(b)[1] != 145 or not 81 < sprite(b)[0] < 126:
                    continue
                loss, _ = upper_loss(lift, seed, first, job, obs, u)
                middle.append((loss, b, u))
    middle.sort(key=lambda item: item[0])
    for _, b, k in middle[:70]:
        for wait in range(4):
            a, r = hold(lift, b, k, BRAKE, wait)
            for width in range(1, 11):
                c, q = enter(lift, a, r, width)
                if c[14] != 3 or c[0x75f] + 1 != job["world"]:
                    continue
                loss, offset = upper_loss(lift, seed, first, job, obs, q)
                final.append((loss, offset, q))
    if not final:
        raise ValueError("no eligible exit from upper warp")
    loss, offset, path = min(final)
    return path, dict(loss=round(loss, 5), offset=offset, options=len(final))
