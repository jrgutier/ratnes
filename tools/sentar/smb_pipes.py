"""Local SMB route searches for a low ceiling, room changes and pipe entries."""
from __future__ import annotations

from itertools import product

from .smb_beam import BRAKE, advance, coins, world_x
from .smb_scroll import camera
from .smb_search import A, B, DOWN, RUN, jump, signed
from .smb_vision import sprite
from .smb_warp import span


def under(lift, seed, first, job, launch, hold, brake, length, hop, turn=(0, 0)):
    c, keys, next_jump = seed, bytearray(), None
    for t in range(first, job["end"] + 1):
        p = BRAKE if brake <= t < brake + length else RUN
        if launch - turn[0] <= t < launch + turn[1]:
            p = BRAKE
        if launch <= t < launch + hold:
            p |= A
        if t > launch + 12 and c[0x1d] == 0 and next_jump is None:
            next_jump = t + hop
        if hop >= 0 and next_jump is not None and next_jump <= t < next_jump + 2:
            p |= A
        c = lift.step(c, p)
        keys.append(p)
        if c[14] != 8 or t > launch + 24 and world_x(c) < job["min_x"]:
            return None
        if t > launch + 18 and (sprite(c)[1] < 135 or coins(c) > job["coins"]):
            return None
    if sprite(c)[1] != 161 or sprite(c)[0] < 123:
        return None
    return c, bytes(keys)


def release_choices(lift, seed, path, start, job):
    """Try different exits from a wall after a running jump.

    The camera can reach the same pixel with different player positions.
    Score them separately and break ties near the center of a pixel.
    """
    for offset, hold, pad in product(range(20), range(1, 10), (B, 128, 0)):
        i = start + offset
        if i < 0 or i + hold > len(path):
            continue
        trial = path[:i] + bytes([pad]) * hold + path[i + hold:]
        c = advance(lift, seed, trial)
        if c[14] != 8 or c[0x1d] or sprite(c)[1] != 161 or c[0x57] != 40:
            continue
        loss = abs(camera(c) - job["scroll"]) + 3 * abs(sprite(c)[0] - job["screen_x"])
        yield loss, abs(c[0x400] - 128), trial


def tune_exit(lift, seed, first, job):
    for launch, hold in product(span(job["take"]), range(2, 8)):
        turns = product(range(1, 4), range(4)) if job.get("backwards") else [(0, 0)]
        for turn in turns:
            for brake, length, hop in product(span(job["reverse"]), range(10, 26), (-1, 0)):
                result = under(lift, seed, first, job, launch, hold, brake, length, hop, turn)
                if not result:
                    continue
                c, h = result
                if abs(sprite(c)[0] - job["screen_x"]) <= 2:
                    yield from release_choices(lift, seed, h, brake + length - first, job)


def clip(lift, seed, prefix, job):
    if "screen_x" in job:
        best, count = None, 0
        for candidate in tune_exit(lift, seed, len(prefix) + 1, job):
            count += 1
            if best is None or candidate[:2] < best[:2]:
                best = candidate
        if best is None:
            raise ValueError("no wall approach reached the target")
        return prefix + best[2], dict(options=count, loss=best[0])
    lengths = (0, 3, 6, 9, 12, 14, 17, 20)
    choices = []
    for launch, hold in product(span(job["take"]), range(2, 10)):
        for brake, length in product(span(job["reverse"]), lengths):
            if length == 0 and brake != job["reverse"][0]:
                continue
            for hop in (-1, 0, 1):
                trial = under(lift, seed, len(prefix) + 1, job, launch, hold, brake, length, hop)
                if trial:
                    state, path = trial
                    loss = abs(camera(state) - job["scroll"])
                    choices.append((loss, path, camera(state)))
    if not choices:
        raise ValueError("no path through the low ceiling")
    loss, path, scroll = min(choices, key=lambda item: item[0])
    return prefix + path, dict(options=len(choices), scroll=scroll, loss=loss)


def last_jump(lift, seed, history):
    states = [seed]
    last = 0
    for t, p in enumerate(history, 1):
        after = lift.step(states[-1], p)
        if jump(states[-1], after, p):
            last = t
        states.append(after)
    release = next((i for i in range(last, len(history) + 1) if not history[i - 1] & A), None)
    if last < 5 or release is None:
        raise ValueError("pipe search requires a preceding jump and release")
    return states, last, release - last


def try_pipe(lift, seed, job, last, take, length, reverse):
    c, path, ground = seed, bytearray(), None
    dest = job["destination"]
    for t in range(take, last + 87):
        if t > take and not c[0x1d] and ground is None:
            ground = t - 1
        if ground is None:
            p = BRAKE if t >= reverse else RUN
        else:
            p = BRAKE
            vx = signed(c[0x57])
            if vx <= 15 and t >= job["end"]:
                d = lift.step(c, DOWN)
                timer = d[0x7f8]*100 + d[0x7f9]*10 + d[0x7fa]
                if d[14] == 3 and d[0x750] == dest and timer == job.get("timer", timer):
                    d = advance(lift, d, bytes(51))
                    if d[0x750] == dest:
                        return bytes(path) + bytes([DOWN]), t, vx, camera(c)
            if vx < -14:
                return None
        if t < take + length:
            p |= A
        c = lift.step(c, p)
        path.append(p)
        if t == take and c[0x1d] != 1:
            return None
        if c[14] != 8 or c[0x750] != dest or camera(c) >= job["scroll"] + 3:
            return None
    return None


def pipe(lift, initial, history, job):
    states, last, original = last_jump(lift, initial, history)
    choices = []
    for delta in range(-4, 4):
        take = last + delta
        anchor = states[min(last, take) - 1]
        hold = bytes([RUN]) * max(0, delta)
        prefix = history[:min(take, last) - 1] + hold
        anchor = advance(lift, anchor, hold)
        for length in range(max(1, original - 4), original + 3):
            for reverse in range(last + 23, last + 51):
                result = try_pipe(lift, anchor, job, last, take, length, reverse)
                if not result:
                    continue
                path, t, vx, scroll = result
                loss = (abs(t - job["end"]) + abs(scroll - job["scroll"]) * 1.5
                        + abs(length - original) * 1.5 + abs(delta) + abs(vx) * .33)
                choices.append((loss, prefix + path, t))
    if not choices:
        raise ValueError("no route kept the requested pipe destination")
    loss, path, contact = min(choices, key=lambda item: item[0])
    return path, dict(loss=round(loss, 5), contact=contact, options=len(choices))


def short(lift, seed, prefix, job):
    paths = {}
    for take, hold in product(span(job["take"]), range(1, 11)):
        c, keys = seed, bytearray()
        for t in range(len(prefix) + 1, take + 36):
            if t >= take and c[0x1d] == 0:
                d = lift.step(c, DOWN | B)
                if d[14] == 3:
                    later = advance(lift, d, bytes(39))
                    item = (t, camera(c), signed(c[0x57]), camera(later))
                    paths.setdefault(item, bytes(keys) + bytes([DOWN | B]))
                    if t > take + 27:
                        break
            pad = RUN | A if take <= t < take + hold else RUN
            keys.append(pad)
            c = lift.step(c, pad)
            if t == take and c[0x1d] != 1:
                break
    if not paths:
        raise ValueError("no short jump reached the pipe")
    first = min(paths)
    return prefix + paths[first], dict(contact=first[0], options=len(paths))
