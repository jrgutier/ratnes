"""Revisit a pair of jumps when a good pose fit misses a score event.

In 8-2 the position on the first landing can decide the outcome at the
flag much later. Keep distinct approaches until the second jump resolves.
"""
from __future__ import annotations

from .smb_beam import BRAKE, advance, error, facing, points
from .smb_search import A, B, RIGHT, RUN, jump


def landing_time(lift, seed, first, second):
    c = seed
    for t in range(first, second):
        d = lift.step(c, RIGHT | A)
        if t == first and not jump(c, d, RIGHT | A):
            raise ValueError("no takeoff from the approach")
        if not d[0x1d]:
            return t
        c = d
    raise ValueError("no landing before the second jump")


def coasting(duration, left, right, pad, drift):
    """Allow a brief release of the direction while keeping the jump."""
    yield bytes([pad]) * duration
    for start in range(left, min(right, duration)):
        for hold in range(1, min(5, duration - start + 1)):
            yield bytes([pad]) * start + bytes([drift]) * hold + bytes([pad]) * (duration - start - hold)


def seeds(lift, seed, first, landing, second):
    seen = set()
    for pads in coasting(landing - first, 5, 15, RIGHT | A, A):
        h = pads + bytes([RIGHT])
        c = advance(lift, seed, h)
        if c[0x1d]:
            continue
        for take in range(max(landing + 1, second - 2), second + 2):
            hold = bytes([RUN]) * (take - landing - 1)
            d = advance(lift, c, hold)
            e = lift.step(d, RUN | A)
            if not jump(d, e, RUN | A) or (take, e) in seen:
                continue
            seen.add((take, e))
            yield take, h + hold + bytes([RUN | A]), e


def loss(lift, seed, first, h, observations):
    c, value = seed, 0.
    for t, pad in enumerate(h, first):
        c = lift.step(c, pad)
        obs = observations.get(t)
        if obs:
            value += error(c, obs) + 7 * facing(c, obs)
    return value


def rides(duration, change):
    if not change:
        yield bytes([RUN | A]) * (duration - 1)
        return
    for pad in (B | A, BRAKE | A):
        variants = coasting(duration - 1, 0, 5, RUN | A, pad)
        next(variants)
        yield from variants


def contacts(lift, ways, job, stop, change):
    contact = job["contact"]
    end = bytes(stop - contact)
    for take, h, state in ways:
        for duration in range(29, 34):
            for air in rides(duration, change):
                ride = air + bytes([RUN]) * (contact - take - len(air))
                c = advance(lift, state, ride)
                if c[14] == 5 and points(advance(lift, c, end)) == job["score"]:
                    yield h + ride + end


def attempts(lift, seed, first, second, reach):
    """Starting from rest, try the apparent takeoff and a few later ticks."""
    for lag in range(reach+1):
        try:
            launch = first+lag
            land = landing_time(lift, seed, launch, second)
        except ValueError:
            if not reach:
                raise
        else:
            yield lag, land, list(seeds(lift, seed, launch, land, second))
        if lag < reach:
            seed = lift.step(seed, 0)


def refine(lift, seed, history, job, targets):
    first, second = len(history) + 1, job["second"]
    contact, stop = job["contact"], job["end"]
    if not first < second or not second + 34 <= contact <= stop:
        raise ValueError("contact must follow the two jumps")
    obs = {o[1]: o for o in targets if first <= o[1] <= stop}
    choices = []
    ways = list(attempts(lift, seed, first, second, job.get("reach", 0)))
    for change in (False, True):
        for lag, landing, flights in ways:
            for h in contacts(lift, flights, job, stop, change):
                path = bytes(lag) + h
                distance = loss(lift, seed, first, path, obs)
                changes = sum(a != b for a, b in zip(path, path[1:]))
                choices.append((distance, changes, path, landing, lag))
            if change and choices:
                break
        if choices:
            break
    if not choices:
        raise ValueError("no pair of jumps reproduced the score after contact")
    distance, count, path, landing, lag = min(choices)
    return history + path, dict(loss=round(distance, 5), changes=count,
                                options=len(choices), landing=landing, takeoff=first+lag)
