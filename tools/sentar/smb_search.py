"""Heuristic controller search for a single SMB room, starting at a verified prefix."""
from __future__ import annotations

from collections import Counter
from heapq import nsmallest

from .smb_scroll import camera
from .smb_vision import sprite

# Packed RNM gamepad masks. Never introduce simultaneous directions while
# searching. This is deliberately narrower than the exhaustive sentar mode.
RIGHT, LEFT, DOWN, B, A = 128, 64, 32, 2, 1
RUN = RIGHT | B
FAST = (RUN, RUN | A, LEFT | B, LEFT | B | A)
MOVE = FAST + (B, B | A, RIGHT, RIGHT | A)
LAND = MOVE + (0, A, LEFT, LEFT | A)
ENTER = MOVE + (0, DOWN | B, DOWN | RUN, DOWN | LEFT | B, DOWN)
CHANGES = tuple(bin(n).count("1") for n in range(256))


def moves(c, early, pipe):
    if c[14] == 7:
        return 0, RUN, LEFT | B, RIGHT
    if c[14] != 8:
        return (0,)
    if pipe:
        return ENTER
    if early:
        return LAND
    if c[0x57] == 40 and c[0x1d] and c[0x9f] < 120:
        return FAST
    return MOVE


def signed(v):
    return v - 256 if v > 127 else v


def velocity(state):
    return signed(state[0x57]), signed(state[0x9f])


def jump(before, after, pad):
    return (before[0x1d] != 1 and after[0x1d] == 1 and bool(pad & A)
            and after[0x9f] > 240 and after[14] == 8)


def group(c, pad):
    """Dominance heuristic, NOT a proof of equivalent futures."""
    return (c[0x86], c[0xce], c[0x6d], c[0x57], c[0x9f], c[0x1d], c[0x33], c[0x45],
            c[0x70a], c[14], c[0x71c], pad & A, c[0x400] >> 7, c[0x433] >> 6)


def choose(branches, width):
    ordered = nsmallest(max(width * 3, 50), branches.values(), key=lambda b: b[0])
    kept, extra, counts = [], [], Counter()
    for candidate in ordered:
        c = candidate[1]
        key = (c[0x86] // 2, c[0xce] // 2, c[0x57] // 5, c[0x9f], c[0x1d], c[14], c[0x33])
        if counts[key] >= max(3, width // 12):
            extra.append(candidate)
        else:
            kept.append(candidate)
            counts[key] += 1
        if len(kept) >= width:
            break
    return kept + extra[:width - len(kept)]


def distance(c, aim):
    current = camera(c)
    if aim > 1024 and current < 410:
        current += 1024
    return current - aim


def cost(c, target):
    _, x, y, aim, speed, dy = target
    cx, cy = sprite(c)
    if c[14] in (6, 11) or c[0x770] == 3:
        return 400
    score = 0
    if x >= 0:
        score += min(16, max(0, abs(x - cx) - .65)) * 1.25
        score += min(36, max(0, abs(y - cy) - .60)) * 1.35
    score += min(30, max(0, abs(distance(c, aim)) - .48)) * 1.05
    if speed is not None:
        score += min(5, abs(signed(c[0x57]) - speed) * .14)
    if dy is not None:
        score += min(4.5, abs(signed(c[0x9f]) - dy) * .75)
    return score


def brake(c, turn, future):
    cx, cy = sprite(c)
    vx = signed(c[0x57])
    if turn:
        predicted, limit = turn
        stop = cx + max(0, vx) ** 2 / 58
        return abs(cx - predicted) * 1.25 + min(100, 2 * max(0, stop - limit + 2))
    if future and c[14] == 8:
        h, target = future
        offset = distance(c, target[3]) + cx - target[1]
        excess = offset + (vx * h - .79 * h * h) / 16
        return (min(38, excess * 1.25) if excess > 1 else 0) + (10 if cy < 32 and c[0x1d] == 1 else 0)
    return 0


def integer_keys(data):
    return {int(k): v for k, v in data.items()}


def destination(c):
    return [c[0x75f], c[0x75c], c[0x750]]


def reached(c, job):
    return c[14] == job["goal"] and destination(c) == job["destination"]


def retime(job, extra):
    """Test a dropped picture during a long occlusion, retaining both schedules."""
    if not extra:
        return job
    changed = dict(job, end=job["end"] + extra)
    first = max(map(int, job["turn"]))
    for key in ("obs", "face", "cues"):
        changed[key] = {j + extra if j >= first else j: v for j, v in integer_keys(job.get(key, {})).items()}
    return changed


def solve(lift, job, anchor, phase):
    """Project positions in advance. The selected full state always travels with its path."""
    obs, face = integer_keys(job["obs"]), integer_keys(job["face"])
    turns, cues = integer_keys(job["turn"]), integer_keys(job.get("cues", {}))
    ceiling = max((k for k, row in obs.items() if turns and k < min(turns) and row[1] >= 0), default=0)
    return_at = max(turns, default=0)
    frontier = [(0., anchor, b"")]
    steps = merged = 0
    for j in range(job["start"] + 1 - phase, job["end"] + 1):
        target, direction = obs.get(j), face.get(j, 0)
        pipe = j > job["end"] - 116
        early = j + phase < job["start"] + 96
        backward = not turns and any(face.get(k) == -1 for k in range(j + 1, j + 11))
        if backward and target and target[5] is not None and target[5] < -2:
            direction = -1
        future = None
        if pipe and not turns:
            future = next(((h, obs[j + h]) for h in range(12, 31, 3)
                           if j + h in obs and obs[j + h][1] >= 0
                           and obs[j + h][4] is not None and obs[j + h][4] < -3), None)
        branch = {}
        for prior, before, history in frontier:
            last = history[-1] if history else 0
            for pad in moves(before, early, pipe):
                c = lift.step(before, pad)
                steps += 1
                price = prior + .29 * CHANGES[pad ^ last] + (.025 if pad != RUN and not pipe else 0)
                if target:
                    price += cost(c, target)
                if ceiling < j < return_at:
                    y = sprite(c)[1]
                    if 35 <= y < 232:
                        price += 30
                if direction and c[0x33] in (1, 2) and ((direction < 0) != (c[0x33] == 2)):
                    price += (38 if direction < 0 else 4) if job["vine"] else 11
                if backward and not before[0x1d] and c[0x1d] == 1 and c[0x33] == 1:
                    price += 44
                if return_at and return_at - 42 <= j <= return_at and jump(before, c, pad):
                    price += 80
                if job["vine"] and 0x2f in c[0x16:0x1c] and c[14] == 8:
                    price -= 6
                if future and c[0x750] != job["destination"][-1]:
                    vx = max(0, signed(c[0x57]))
                    predicted = camera(c) + vx * vx / 48
                    price += min(18, max(0, future[1][3] - predicted) * 2)
                elif future or j in turns:
                    price += brake(c, turns.get(j), future)
                if cues and jump(before, c, pad):
                    price += cues.get(j, 0)
                if j >= job["end"] - 10 and reached(c, job):
                    price -= 50
                key = group(c, pad)
                if key in branch:
                    merged += 1
                    if branch[key][0] <= price:
                        continue
                branch[key] = price, c, history + bytes([pad])
        frontier = choose(branch, job["width"])
    price, state, pads = frontier[0]
    return dict(phase=phase, price=round(price, 4), steps=steps, merged=merged,
                pads=pads, reached=reached(state, job), destination=destination(state))


def positions(ram, job, phase):
    """Measure observed coordinates against RAM after the last input, omitting hidden poses."""
    for j, target in integer_keys(job["obs"]).items():
        i = j + phase - job["start"] - 1
        if not 0 <= i < len(ram):
            continue
        c = ram[i]
        x, y = sprite(c)
        error = max(abs(x - target[1]), abs(y - target[2])) if target[1] >= 0 else None
        yield target[0], i, round(error, 3) if error is not None else None, abs(distance(c, target[3]))


def predict(lift, anchor, job, trial):
    state, ram = anchor, []
    for pad in trial["pads"]:
        state = lift.step(state, pad)
        ram.append(state[:2048])
    errors = [max(e, d) for _, _, e, d in positions(ram, job, trial["phase"]) if e is not None]
    trial.update(visible=len(errors), within_four=sum(x <= 4 for x in errors),
                 mean_px=round(sum(errors) / max(1, len(errors)), 4),
                 vine_seen=any(0x2f in c[0x16:0x1c] for c in ram))
    return ram


def search(lift, job, anchor):
    attempts = []
    best = None
    clocks = [(0, 0), (-1, 0), (1, 0), (-2, 0), (2, 0)]
    if job["turn"]:
        clocks.insert(2, (-1, job["scene"]["stride"]))
    for phase, extra in clocks:
        if min(map(int, job["obs"])) + phase <= job["start"]:
            continue
        proposal = retime(job, extra)
        trial = solve(lift, proposal, anchor, phase)
        trial["extra_steps"] = extra
        ram = predict(lift, anchor, proposal, trial)
        pads = trial.pop("pads")
        attempts.append(trial)
        rank = (not trial["reached"], job["vine"] and not trial["vine_seen"],
                trial["mean_px"], -trial["within_four"], trial["price"])
        if best is None or rank < best[0]:
            best = rank, trial, pads, ram
        if not any(rank[:2]) and trial["mean_px"] < 2.1 and trial["within_four"] >= .95 * trial["visible"]:
            break
    return best[1], best[2], best[3], attempts
