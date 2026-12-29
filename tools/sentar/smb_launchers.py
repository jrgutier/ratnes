"""SMB 8-2. Use launcher tracks to distinguish title phases and locate the stop."""
from __future__ import annotations

from itertools import groupby
from math import ceil
from statistics import median

from .smb_beam import camera, points
from .smb_tempo import anchor, drift, trough


def weak_tracks(shots, rows):
    """Fit projectile velocity in world space before using single-frame facing.

    A blurred missile can match the mirrored template a few pixels to
    one side. A dense line through six pictures can recover the direction
    even when none of those individual poses were decisive.
    """
    from collections import Counter, defaultdict
    by_pic = {p[0]: p for p in rows}
    support = Counter()
    dots = defaultdict(list)
    for i, x, y, weight, face, _ in shots:
        if i not in by_pic:
            continue
        tick, scroll = by_pic[i][1], by_pic[i][4]
        wx = x + scroll
        support.update((wx+d, y) for d in (-1, 0, 1))
        dots[y].append((tick, wx, weight, face))
    result = []
    for y, points in dots.items():
        moving = [p for p in sorted(points) if support[p[1], y] <= 3]
        for speed in (-24, 24):
            oriented = [p[:3] for p in moving if p[3]*(speed//24) >= 65]
            strong = [run for run in segments(oriented, speed) if dense(run)]
            result.extend([t, speed, y, x] for run in strong for t, x, _ in run)
            for run in motion_lines(moving, speed):
                if not any(nearby(run, other, speed) for other in strong):
                    result.extend([t, speed, y, x] for t, x, _ in run)
    return sorted(result)


def dense(run):
    # Reject two pairs separated by a long gap. A single unrelated pair
    # on a second piece of masonry can complete such a line by chance.
    ticks = sorted(t for t, *_ in run)
    return any(b-a <= 12 and c-b <= 12 for a, b, c in zip(ticks, ticks[1:], ticks[2:]))


def nearby(a, b, speed):
    """Prefer the facing-supported measurements of the same flight."""
    def intercept(run):
        return median(x-t*speed/16 for t, x, *_ in run)

    return (a[0][0] <= b[-1][0]+6 and b[0][0] <= a[-1][0]+6 and
            abs(intercept(a)-intercept(b)) <= 8)


def motion_lines(points, speed):
    """Hough votes in half-pixel intercept bins. Limit each picture to one vote."""
    from collections import defaultdict
    bins = defaultdict(dict)
    for t, x, q, _ in points:
        h = 2*x-speed*t//8
        for k in range(h-2, h+3):
            if t not in bins[k] or bins[k][t][2] < q:
                bins[k][t] = (t, x, q)
    lines = sorted((list(v.values()) for v in bins.values() if len(v) >= 6),
                   key=lambda run: (-len(run), -sum(p[2] for p in run)))
    chosen = []
    for line in lines:
        for run in contiguous(line):
            if len(run) >= 6 and not any(nearby(run, other, speed) for other in chosen):
                chosen.append(run)
                yield run


def contiguous(line):
    begin = 0
    for j in range(1, len(line)+1):
        if j == len(line) or line[j][0]-line[j-1][0] > 8:
            yield line[begin:j]
            begin = j


def segments(points, speed):
    """Extract nonoverlapping tracks, keeping at most one hit per picture."""
    i = 0
    while i < len(points):
        first, start, _ = points[i]
        track = {}
        for j in range(i, len(points)):
            t, x, q = points[j]
            if t-first >= 40:
                break
            if abs(x-start-speed*(t-first)/16) <= 2.5 and (t not in track or q > track[t][2]):
                track[t] = t, x, q
        i += 1
        if len(track) >= 4 and max(t[2] for t in track.values()) >= 560:
            yield list(track.values())
            while i < len(points) and points[i][0] <= max(track):
                i += 1


def tracks(group, rows):
    """Cluster by direction and height, rejecting outliers in world coordinates."""
    by_time = {p[0]: p for p in rows}
    lines = {}
    for i, x, y, weight, facing, _ in group["shots"]:
        if i not in by_time or weight < 600 or abs(facing) < 120:
            continue
        t, camera = by_time[i][1], by_time[i][4]
        velocity = 24 if facing > 0 else -24
        lines.setdefault((velocity, y), []).append([t, velocity, y, x + camera])
    for (vx, y), samples in lines.items():
        begin = 0
        for j in range(1, len(samples)+1):
            if j < len(samples) and samples[j][0] <= samples[j-1][0] + 16:
                continue
            batch, begin = samples[begin:j], j
            intercept = median(x-vx*t/16 for t, _, _, x in batch)
            clean = [p for p in batch if abs(p[3]-vx*p[0]/16-intercept) <= 4]
            if len(clean) >= 4 and clean[-1][0] - clean[0][0] >= 7:
                yield clean


def stop_window(rows):
    spans = []
    for scroll, members in groupby(rows, key=lambda p: p[4]):
        if not 100 < scroll < rows[-1][4]-40:
            continue
        run = list(members)
        duration = run[-1][1] - run[0][1]
        if duration >= 26:
            spans.append((duration, run))
    if not spans:
        raise ValueError("no sustained stop before the 8-2 flag")
    return max(spans, key=lambda v: v[0])[1]


def launchers(planner, group):
    start, rows = planner.room(group)
    wait = stop_window(rows)
    stop = wait[0][1]
    slow = trough(rows, start+(stop-start)//2, stop-125, 24)
    before = slow-38
    tracks_in_motion = [v for v in tracks(group, rows) if v[-1][0] < before]
    if len(tracks_in_motion) < 2:
        raise ValueError("fewer than two moving launcher tracks")
    marks = sorted(v[len(v)//2] for v in tracks_in_motion)
    planner.add("beam", "8-2 launchers", rows, width=48, end=before, mode="score")
    planner.add("phase", "8-2 projectiles", delays=list(range(26, 490, 21)), marks=marks)
    trials = planner.cursor.reports[-1]["trials"]
    best = min(trials, key=lambda row: row["loss"])
    if sum(r is not None and abs(r) <= 4 for r in best["residuals"]) < 2:
        raise ValueError("no title phase matched at least two launcher tracks")
    return rows, slow


def coast(group, rows, slow, offset):
    """Switch to the recording clock as Mario slows down below a launcher.

    Rolling the full-speed extrapolation through the slowdown would create a
    discontinuity when the two clocks fall out of agreement.
    """
    ref = anchor(group)
    start, origin = rows[ref][1], group["points"][ref][1]
    bias = drift(group, rows, start, slow-67, slow-30)
    path = [p[:] for p in rows]
    for p, q in zip(path, group["points"]):
        if p[1] >= slow-33:
            correction = bias + offset if p[1] < slow+30 else bias
            p[1] = start + round(q[1]-origin) + correction
    return path


def approach(planner, rows, wait, slow):
    stop = wait[0][1]
    score = int(median([p[6] for p in wait if p[6] >= 0]))
    since = next(p[1] for p in rows if p[6] == score)
    turn = next((p[1] for p in rows if stop-55 < p[1] < stop
                 and p[8] >= 740 and p[9] < -70), None)
    if turn is None:
        raise ValueError("no visible turn before the stop")
    windows = [[slow-36, slow+36, "ACCEL"], [turn-15, turn+15, "ACCEL"]]
    option = planner.attempt("beam", "8-2 approach", rows, width=144, mode="score", facing=2,
                             through=slow-55, end=stop-2, windows=windows,
                             points_after=since+6, points=score)
    c = option[2].current
    if points(c) == score and abs(camera(c)-wait[0][4]) < 6 and c[14] == 8:
        return option


def pause(planner, rows, wait, first, x):
    stop = wait[0][1]
    start = stop-10
    end = first-1
    windows = [[start, stop+6, "WALK"], [stop+7, end-30, "IDLE"], [end-29, end, "WALK"]]
    expect = [[stop+20, end, "screen_x", x, 5], [stop+20, end, "face", 2, 4],
              [stop+20, end, "speed", 0, 7]]
    planner.add("beam", "8-2 pause", rows, width=104, mode="score", through=start-1,
                end=end, windows=windows, expect=expect)


def landing(rows, wait):
    """Use the first award and a later tick of the countdown as constraints."""
    score = int(median([p[6] for p in wait if p[6] >= 0]))
    first = next(p[1] for p in rows if p[4] > wait[-1][4])
    second = next((p[1] for p in rows if first+32 < p[1] < first+60
                   and p[8] >= 800 and p[9] > 70), None)
    if second is None:
        raise ValueError("no reversal in the final jump")
    crossing = next(p for p in rows if p[1] > second+40 and p[6] > score)
    # The first scrolling picture follows takeoff. HUD changes also appear
    # after contact. Allow a small timing search around both cues.
    later = next(p for p in rows if p[1] >= crossing[1]+8 and p[6] > crossing[6])
    return first-2, second+3, crossing[1]-1, later[1]-1, later[6]


def finish(planner, group):
    original, slow = launchers(planner, group)
    for slip in (-1, 0, 1, -2, 2):
        rows = coast(group, original, slow, slip)
        wait = stop_window(rows)
        option = approach(planner, rows, wait, slow)
        if option:
            planner.choose(option)
            break
    else:
        raise ValueError("missed the score or camera at the 8-2 stop")
    first, second, contact, end, score = landing(rows, wait)
    x = ceil(median(p[2] for p in wait if p[8] >= 700))
    pause(planner, rows, wait, first, x)
    planner.add("landing", "8-2 landing", rows, through=first-2, second=second, contact=contact,
                end=end, score=score, reach=2)
