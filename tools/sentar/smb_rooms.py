"""Propose SMB room searches from measured transitions, without a cut list."""
from __future__ import annotations

from hashlib import sha256
from statistics import median

from . import smb_scroll, smb_vision
from .smb_search import destination


def black(rgb):
    # Allow a bright border and one noisy scanline in an otherwise dark playfield.
    hits = 0
    for y in range(20, 229, 6):
        if max(rgb[768 * y + 36:768 * y + 702:12]) > 80:
            hits += 1
            if hits > 1:
                return False
    return True


def blanks(capture):
    start = None
    for i in range(len(capture.index)):
        if black(capture.picture(i)):
            if start is None:
                start = i
        elif start is not None:
            yield start, i - 1
            start = None


def reference_room(ram, start, finish):
    """Find play bracketed by black frames, with a recognizable pipe exit."""
    active = [i for i in range(start, finish + 1) if ram[i][14] == 8]
    if len(active) < 40 or ram[active[0]][0x74e] not in (2, 3):
        return None
    entry, exit_at = active[0], active[-1] + 1
    if exit_at > finish or ram[exit_at][14] not in (2, 3):
        return None
    state = ram[entry]
    level = f"{state[0x75f] + 1}-{state[0x75c] + 1}"
    vine = any(0x2f in r[0x16:0x1c] for r in ram[entry:exit_at])
    return dict(level=level, start=start, finish=finish, entry=entry, exit_at=exit_at,
                goal=ram[exit_at][14], destination=destination(ram[exit_at]), vine=vine)


def discover(result, source, reference, ram):
    """Match a fade-in to a nearby proposed reference scene, then check support."""
    rows, skip = result["pictures"], result["settings"]["skip"]
    covered = {i - skip for s in result["segments"] for i in range(s["video_start"], s["video_end"] + 1)}
    fades = list(blanks(source))
    scenes = list(blanks(reference))
    times = [t for t, _, _ in source.index]
    dt = [b - a for a, b in zip(times, times[1:]) if b > a]
    stride = round(median(dt) * 60) if dt else 1
    if not 1 <= stride <= 3:
        raise ValueError("SMB room recovery expects a capture near 20, 30 or 60 fps")
    claimed = set()
    for (_, m), (end, _) in zip(scenes, scenes[1:]):
        ref = reference_room(ram, m, end - 1)
        if not ref:
            continue
        for k, (_, v) in enumerate(fades):
            guess = rows[v]["movie_frame"]
            if v in claimed or guess is None or abs(guess - m) > 48:
                continue
            first = v + 1
            stop = fades[k + 1][0] if k + 1 < len(fades) else len(rows)
            last = min(stop - 1, first + round((ref["exit_at"] - m + 50) / stride))
            if last - first < 30 or sum(i in covered for i in range(first, last + 1)) > .8 * (last - first):
                continue
            claimed.add(v)
            yield dict(ref, first=first, last=last, stop=stop, stride=stride,
                       blackout_seen=stop < len(rows))


def measure(room, source, reference, ram, poses):
    """Measure visible positions first, then estimate geometry and camera motion."""
    found, face = {}, {}
    for i in range(room["first"], room["last"] + 1):
        image = source.picture(i)
        xy = smb_vision.locate(image)
        if xy:
            found[i] = xy
            face[i] = smb_vision.facing(image, *xy, poses)
    if len(found) < 25:
        return None
    left = next((i for i in found if i + 1 in found and i + 2 in found), None)
    right = next((i for i in reversed(found) if i - 1 in found), None)
    if left is None or right is None or right <= left:
        return None
    stride = room["stride"]
    end = min(room["stop"] - 1, right + round((8 if room["goal"] == 2 else 12) / stride))
    at = room["start"] + 2
    # The first unoccluded sprite may be emerging from a pipe.
    if room["entry"] - room["start"] > 32:
        at = room["entry"] - 3
    fit = smb_vision.geometry(source.picture(left + 1), reference.picture(at + 1))
    scroll = smb_scroll.track(reference, source, ram, room, fit, room["first"], end)
    if not scroll:
        return None
    return dict(found=found, face=face, first=left, last=end, at=at, fit=fit, scroll=scroll)


def waypoints(measured, stride):
    """Rows index the prepared sprite list. Its output is one picture later."""
    sx, tx, sy, ty = measured["fit"]
    scroll = measured["scroll"]
    table, directions = {}, {}
    j = measured["at"]
    for i in range(measured["first"], measured["last"] + 1):
        if i > measured["first"]:
            delta = scroll[i] - scroll[i - 1]
            j += stride
            # One missed camera sample at full running speed.
            if 4.5 * stride <= delta <= 6 * stride:
                j += stride
        x = y = -1
        if i in measured["found"]:
            a, b = measured["found"][i]
            x, y = round((a + .35 - tx) / sx - .02, 2), round((b - ty) / sy, 2)
        table[j] = [i, x, y, scroll[i], None, None]
        score = sum(measured["face"].get(k, 0) for k in range(i - 2, i + 3))
        directions[j] = -1 if score < -7 else 1 if score > 12 else 0
    for j, target in table.items():
        before, after = table.get(j - 2 * stride), table.get(j + 2 * stride)
        if before and after and min(before[1], after[1]) >= 0:
            distance = after[1] - before[1] + after[3] - before[3]
            target[4] = max(-40, min(40, 4 * distance / stride))
            target[5] = round((after[2] - before[2]) / (4 * stride), 2)
    return table, directions


def hidden_turn(table):
    """Weak braking prior where the player goes off the top and reappears.

    Keep this separate from measurements. Predicted positions must not
    count as observations in the final replay check.
    """
    seen = [(j, row) for j, row in table.items() if row[1] >= 0]
    for (a, left), (b, right) in zip(seen, seen[1:]):
        if b - a < 80 or right[2] > 64 or right[1] < left[1] + 20:
            continue
        stop = next((j for j, row in table.items() if a < j < b and row[3] == right[3]), None)
        if stop is None or not 8 < b - stop < 80:
            continue
        peak = round(right[1]) + 1
        return {j: [min(round(peak - .04 * (b + 2 - j) ** 2), left[1] + 2.5 * (j - stop + 2)),
                    peak + 1] for j in table if stop - 2 <= j <= b}
    return {}


def plan(result, source, reference, trace, width):
    ram = trace.ram
    poses = None
    for room in discover(result, source, reference, ram):
        if poses is None:
            poses = smb_vision.learn(reference, ram)
        measured = measure(room, source, reference, ram, poses)
        if not measured:
            continue
        table, face = waypoints(measured, room["stride"])
        start = max(room["start"], min(table) - 10)
        key = f'{room["level"]}-{measured["first"] + result["settings"]["skip"]:06d}'
        yield dict(name=key, scene=room, geometry=measured["fit"], start=start, end=max(table),
                   digest=sha256(ram[start]).hexdigest(), width=width, obs=table, face=face,
                   turn=hidden_turn(table), goal=room["goal"], destination=room["destination"], vine=room["vine"])
