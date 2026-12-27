"""Turn SMB detections into scenes, player tracks and HUD events.

No replay, state, reference run or input sequence is used in this pass.
All positions are relative to the screen. A clock here is still an estimate.
"""
from __future__ import annotations

from collections import Counter
from itertools import groupby
from statistics import median

from tools.video.presets import region_fps
from .smb_ground import scroll
from .smb_guide import number


def intervals(rows):
    """Skip fades and intermissions, bridge short periods of HUD occlusion."""
    blocks = []
    for k, row in enumerate(rows):
        if min(v[2] for v in row["hud"]["align"]) < 510 or row["light"][0] < 42:
            continue
        if not blocks or k - blocks[-1][-1] > 5:
            blocks.append([])
        blocks[-1].append(k)
    return [(g[0], g[-1]) for g in blocks if len(g) > 22]


def clock(rows):
    rate = float(region_fps("ntsc"))
    ts = [row["seconds"] for row in rows]
    if all(v is None for v in ts):
        return list(range(len(ts)))
    if any(t is None or not 0 <= t < 1e8 for t in ts):
        raise ValueError("inconsistent route timestamps")
    if any(t > u for t, u in zip(ts, ts[1:])):
        raise ValueError("unsorted route timestamps")
    return [round((t-ts[0]) * rate, 5) for t in ts]


def chain(a, b, dt, dx):
    """A weak movement preference, with a finite cost for losing the player."""
    if not a or not b:
        return 0.
    horizontal = max(0, abs(b[0] - a[0] + dx) - 2.6*dt - 2)
    vertical = max(0, abs(b[1] - a[1]) - 5.1*dt - 3)
    return min(2.1, .22*horizontal + .17*vertical)


def player(rows, times, camera, upper=False):
    """Rank detections jointly, allowing an occlusion at every picture."""
    history, prev, last = [], [0.], [None]
    for i, row in enumerate(rows):
        poses = [v for v in row["pose"] + row.get("extra", []) if v[3] >= 480]
        if upper and camera[i] >= camera[-1] - 58:
            # Stationary warm responses below the 4-2 pipe mouths can look
            # stronger than the player disappearing over the ceiling.
            choices = row["pose"] + row.get("extra", [])
            poses = [v for v in choices if 7 <= v[1] < 149 and v[0] >= 26 and v[3] >= 400]
        poses.append(None)
        dt = 0 if not i else max(1, min(8, times[i] - times[i-1]))
        dx = 0 if not i else camera[i] - camera[i-1]
        dt = max(dt, dx / 2.5)
        back, values = [], []
        for b in poses:
            best, index = min((v + chain(a, b, dt, dx) + .69*(bool(a) != bool(b)), j)
                              for j, (a, v) in enumerate(zip(last, prev)))
            if b:
                best += (825 - b[3]) / 360
                if upper and camera[i] == camera[-1] and b[0] >= 155:
                    best -= 1.29
                if dx and abs(b[0] - 112) <= 4:
                    best -= .50
                if b[1] < 24 or b[1] > 198:
                    best += .37
            back.append((b, index))
            values.append(best)
        history.append(back)
        last, prev = poses, values
    k = prev.index(min(prev))
    output = []
    for entry in reversed(history):
        pose, k = entry[k]
        output.append(pose)
    return output[::-1]


def bias(poses, camera):
    """Estimate a small registration error from steady screen and ground heights."""
    x, y = [], []
    for i in range(1, len(poses)):
        a, b = poses[i-1:i+1]
        if not a or not b or b[3] < 850:
            continue
        if camera[i] > camera[i-1] and abs(b[0]-112) <= 2:
            x.append(b[0]-112)
        if b[1] >= 48 and abs(b[1]-a[1]) <= 1:
            diff = (b[1]+7) % 16 - 8
            if abs(diff) <= 2:
                y.append(diff)
    return [round((sum(v) + target*16) / (len(v)+16), 2) for v, target in ((x, .5), (y, 0))]


def observations(rows, times, upper=False):
    camera = scroll(rows)
    poses = player(rows, times, camera, upper)
    dx, dy = bias(poses, camera)
    points = []
    for row, t, c, p in zip(rows, times, camera, poses):
        x, y, _, strength, face = p or [-1, -1, -1, -1, 0]
        hud = [number(row["hud"][k]) for k in "cst"]
        points.append([row["i"], t, round(x-dx, 2), round(y-dy, 2), c, *hud, strength, face])
    return points, [dx, dy]


def changes(points, column):
    """Stabilize a counter by requiring at least two consecutive readings."""
    result = []
    for v, rows in groupby(points, key=lambda p: p[column]):
        group = list(rows)
        if v >= 0 and len(group) >= 2 and (not result or result[-1][1] != v):
            result.append([group[0][0], v])
    return result


def scene(rows, times):
    worlds = Counter(number(r["hud"]["w"]) for r in rows)
    worlds.pop(-1, None)
    if not worlds:
        raise ValueError(f"could not read world at picture {rows[0]['i']}")
    world, support = worlds.most_common(1)[0]
    if support < len(rows) * .5 or world // 10 not in range(1, 9) or world % 10 not in range(1, 5):
        raise ValueError(f"inconsistent world at picture {rows[0]['i']}")
    sky = median(r["light"][1] for r in rows)
    points, offset = observations(rows, times, world == 42 and sky > 400)
    events = {name: changes(points, i) for i, name in enumerate(("coins", "score", "timer"), 5)}
    shots = [[row["i"], *p] for row in rows for p in row.get("projectiles", [])
             if p[2] >= 640 and abs(p[3]) >= 100]
    return dict(level=world, votes=support, span=[rows[0]["i"], rows[-1]["i"]],
                sky=sky, offsets=offset,
                events=events, shots=shots, points=points)


def survey(rows):
    if not rows or any(r["i"] != i for i, r in enumerate(rows, rows[0]["i"])):
        raise ValueError("missing or out-of-order video measurements")
    times = clock(rows)
    groups = [scene(rows[a:b+1], times[a:b+1]) for a, b in intervals(rows)]
    if not groups:
        raise ValueError("no sustained SMB scene with a legible HUD")
    return groups
