"""Turn SMB detections into scenes, player tracks and HUD events.

No replay, state, reference run or input sequence is used in this pass.
All positions are relative to the screen. A clock here is still an estimate.
"""
from __future__ import annotations

from collections import Counter
from itertools import groupby
from statistics import median

from tools.video.presets import region_fps
from .smb_ground import scroll, sparse, unwrap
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


def moving_warp(rows, camera):
    """Filter stationary detections while the warp room is in full view.

    In the final pan the faces on bricks and pipes repeatedly outscore
    the moving sprite. Count pictures supporting each 5 by 5 neighbourhood,
    including less prominent detections. Never count two templates twice.
    """
    still = [r for r, x in zip(rows, camera) if x == camera[-1]]
    support, first, last = Counter(), {}, {}
    for i, row in enumerate(still):
        cells = {(p[0]+dx, p[1]+dy) for p in row["pose"] + row.get("extra", [])
                 for dx in range(-2, 3) for dy in range(-2, 3)}
        support.update(cells)
        for cell in cells:
            first.setdefault(cell, i)
            last[cell] = i
    return {xy for xy, count in support.items() if count >= max(6, len(still)/5)
            or (count >= 4 and last[xy]-first[xy] > len(still)/3)}


def player(rows, times, camera, upper=False, warp=False, basement=False, low_rate=False):
    """Rank detections jointly, allowing an occlusion at every picture."""
    history, prev, last = [], [0.], [None]
    fixed = moving_warp(rows, camera) if low_rate and (upper or warp) else set()
    for i, row in enumerate(rows):
        poses = [v for v in row["pose"] + row.get("extra", []) if v[3] >= 480]
        if upper and camera[i] >= camera[-1] - 58:
            # Stationary warm responses below the 4-2 pipe mouths can look
            # stronger than the player disappearing over the ceiling.
            choices = row["pose"] + row.get("extra", [])
            poses = [v for v in choices if 7 <= v[1] < 149 and v[0] >= 26 and v[3] >= 400]
        stopped = low_rate and (upper or warp) and camera[i] == camera[-1]
        if stopped:
            poses = [v for v in poses if (v[0], v[1]) not in fixed]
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
                # In the warp rooms the background stops and the player
                # crosses the screen twice. Sparse pictures can miss a pose
                # between every two detections. Keep plausible isolated hits.
                if stopped and 7 <= b[1] <= 150:
                    best -= 2.12 if upper else 1.30
                if not low_rate and upper and camera[i] == camera[-1] and b[0] >= 155:
                    best -= 1.29
                if low_rate and basement and dx and 115 <= b[0] <= 144:
                    best -= .65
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


def continue_track(rows, times, camera, poses):
    """Link weak detections after a camera stop. Jump across short occlusions.

    The best isolated pose may be a projectile. Score whole chains starting
    at a trusted detection, constrain velocity on every edge and allow a
    few intervening pictures to have no detection.
    """
    last = next((i for i in range(len(rows)-1, -1, -1) if poses[i]), None)
    if (last is None or len(rows)-last < 5 or not camera[-1]
            or camera[last] != camera[-1] or poses[last][3] < 740):
        return
    fixed = moving_warp(rows, camera)
    paths = {last: [(0., poses[last], [])]}
    best = (0., [])
    for j in range(last+1, min(last+32, len(rows))):
        prior = [(times[j]-times[i], cost, a, path) for i, states in paths.items()
                 if 0 < times[j]-times[i] <= 10 for cost, a, path in states]
        if not prior:
            break
        paths[j] = []
        for b in rows[j]["pose"] + rows[j].get("extra", []):
            if b[3] < 460 or (b[0], b[1]) in fixed:
                continue
            choices = [(q+.001*(b[3]-455)-.01*dt, old) for dt, q, a, old in prior
                       if abs(a[0]-b[0]) <= 2.6*dt+3 and abs(a[1]-b[1]) <= 5.1*dt+3]
            if not choices:
                continue
            price, chain = max(choices, key=lambda pair: pair[0])
            path = chain+[(j, b)]
            paths[j].append((price, b, path))
            if price > best[0]:
                best = price, path
    if len(best[1]) >= 4 and best[0] >= 1. and abs(best[1][-1][1][0]-poses[last][0]) >= 16:
        for j, pose in best[1]:
            poses[j] = pose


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


def add_swimmers(row):
    if not row.get("swim"):
        return row
    extra = row["swim"][:]
    for p in row["extra"]:
        if not any(abs(p[0]-q[0]) <= 1 and abs(p[1]-q[1]) <= 1 and p[3] <= q[3] for q in extra):
            extra.append(p)
    return dict(row, extra=extra)


def observations(rows, times, upper=False, warp=False, basement=False, track=None):
    low_rate = times[-1]-times[0] > 2.75*(len(times)-1)
    camera = scroll(rows) if track is None else track
    if low_rate:
        if track is None:
            camera = sparse(rows, times, camera)
        rows = [add_swimmers(r) for r in rows]
    poses = player(rows, times, camera, upper, warp and camera[-1] > 0, basement, low_rate)
    if low_rate:
        continue_track(rows, times, camera, poses)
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


def scene(rows, times, track=None):
    worlds = Counter(number(r["hud"]["w"]) for r in rows)
    worlds.pop(-1, None)
    if not worlds:
        raise ValueError(f"could not read world at picture {rows[0]['i']}")
    world, support = worlds.most_common(1)[0]
    if support < len(rows) * .5 or world // 10 not in range(1, 9) or world % 10 not in range(1, 5):
        raise ValueError(f"inconsistent world at picture {rows[0]['i']}")
    sky = median(r["light"][1] for r in rows)
    points, offset = observations(rows, times, world == 42 and sky > 400, world == 12,
                                  world == 42 and sky <= 400, track)
    events = {name: changes(points, i) for i, name in enumerate(("coins", "score", "timer"), 5)}
    # At low sampling rates a coherent track may never reach the usual
    # single-picture threshold. Keep the weaker hits only for that solver.
    sparse_view = world == 82 and times[-1]-times[0] > 2.75*(len(times)-1)
    shots = [[row["i"], *p] for row in rows for p in row.get("projectiles", [])
             if sparse_view or (p[2] >= 640 and abs(p[3]) >= 100)]
    return dict(level=world, votes=support, span=[rows[0]["i"], rows[-1]["i"]],
                sky=sky, offsets=offset,
                events=events, shots=shots, points=points)


def periodic_motion(rows, times, groups):
    """Look for hidden whole repeats of the floor after measuring the clock.

    A long stride can look like a short one, which can also conceal
    the next full stride. The global clock may still be recoverable
    from other scenes. Re-track only affected scenes and refuse an
    interpretation that changes the clock used to propose it.
    """
    from .smb_cadence import cadence, mark

    def timing(scenes):
        motion = cadence([g["points"] for g in scenes])
        if not motion or motion[0] != 3:
            return None
        _, extra, hits = motion
        gaps = mark(scenes[0]["span"][0], scenes[-1]["span"][1], hits)
        if gaps:
            return set(gaps), extra

    clock = timing(groups)
    if not clock:
        return groups
    updated = list(groups)
    for i, g in enumerate(groups):
        first, last = g["span"]
        lo, hi = first-rows[0]["i"], last+1-rows[0]["i"]
        camera = [p[4] for p in g["points"]]
        track, changes = unwrap(rows[lo:hi], camera, *clock)
        if changes:
            updated[i] = dict(scene(rows[lo:hi], times[lo:hi], track), stride_repairs=changes)
    if updated == groups or timing(updated) != clock:
        return groups
    return updated


def survey(rows):
    if not rows or any(r["i"] != i for i, r in enumerate(rows, rows[0]["i"])):
        raise ValueError("missing or out-of-order video measurements")
    times = clock(rows)
    groups = [scene(rows[a:b+1], times[a:b+1]) for a, b in intervals(rows)]
    if not groups:
        raise ValueError("no sustained SMB scene with a legible HUD")
    return periodic_motion(rows, times, groups)
