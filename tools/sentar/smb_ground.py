"""Estimate cumulative camera motion from two strips and a periodic floor.

A dark or empty strip does not set an absolute position. Phase is relative to
the first picture of each scene. Keep the full cost arrays in the detections.
"""
from __future__ import annotations

import base64
from math import sqrt
import operator


def texture(row):
    pixels = base64.b64decode(row["floor"], validate=True)
    if len(pixels) != 256:
        raise ValueError("missing 16 by 16 floor signature")
    data = []
    for i in range(0, 256, 16):
        strip = pixels[i:i + 16]
        average = sum(strip) / 16
        data.extend(q - average for q in strip)
    return data


def phases(rows):
    """Return normalized correlations with 16 rotations of the starting floor."""
    template = texture(rows[0])
    first = sqrt(sum(v*v for v in template))
    kernels = [[template[(i & ~15) + (i+j) % 16] for i in range(256)] for j in range(16)]
    result = []
    for row in rows:
        data = texture(row)
        norm = first * sqrt(sum(v*v for v in data)) or 1
        result.append([round(1000 * sum(map(operator.mul, k, data)) / norm) for k in kernels])
    return result


def best_shift(row):
    costs = row["bottom"]
    return costs.index(min(costs)) - 2 if costs else 0


def motion_cost(row, dx, running, repeats):
    """Compare offsets in a 16-pixel strip with a weak regularity prior.

    A sprint filmed at about 30 fps often moves five pixels, or ten after a
    repeat. In a room with an eight-pixel floor, ten can also look like two.
    Only enable this prior where nearby pictures support it.
    """
    low, mid = row["bottom"], row["main"]
    i = (dx if dx <= 16 else dx - 16) + 2
    base = min(low)
    cost = (low[i] - base) / 190 + min(.16, (mid[i] - min(mid)) / 4600)
    if running:
        if dx % 5:
            cost += 1.33 if dx in (2, 7, 12) else .75
        if low[7] == base and dx != 5:
            cost += .68
        if low[12] == base and dx != 10:
            cost += .65
        if dx not in (10, 20):
            cost += .07 * abs(5 - dx)
    if dx == 20 and repeats >= 3:
        cost -= .85
    if dx == 0 and low[2] > max(140, base + 38):
        cost += .8
    if dx >= 11:
        cost += .5 if dx == 15 else .75
    return cost + (.035 if dx not in (0, 3, 5, 10) else 0)


def transitions(row, i, shifts):
    preceding = shifts[max(0, i-10):i]
    nearby = preceding + shifts[i+1:i+11]
    running = nearby.count(5) + nearby.count(10) >= 10 and nearby.count(4) + nearby.count(3) < 4
    repeats = preceding[-5:].count(0) if running else 0
    # Three repeated images can hide a 20 px advance that aliases to 4.
    costs = [motion_cost(row, j, running, repeats) for j in range(21 if repeats >= 3 else 17)]
    # A flash on an otherwise stationary floor can make a full tile
    # displacement marginally cheaper than zero. Both have the same phase.
    if nearby.count(0) >= max(4, len(nearby) * .8):
        costs[16] += 1.
    return costs


def sparse(rows, times, positions):
    """Resolve half-tile aliases in a three-update sprint.

    A repeating eight-pixel floor can turn alternating seven/eight pixel
    strides into seven/zero. Preserve exact repeated pictures even in
    a sprint. Moving into a full stop requires stronger evidence than
    continuing to run.
    """
    delta = [0] + [b-a for a, b in zip(positions, positions[1:])]
    out, extra = [], 0
    for i, (row, x) in enumerate(zip(rows, positions)):
        if (0 < i < len(rows)-1 and abs(times[i]-times[i-1]-3) < .18
                and not row.get("repeat") and delta[i-1] == 7):
            low, mid = row["bottom"], row["main"]
            sprint = i >= 4 and out[-2]-out[-3] == 8 and out[-3]-out[-4] == 7
            if (delta[i] == 0 and low[10]-low[2] < 400
                    and (delta[i+1] == 7 or braking_alias(mid, delta[i+1], sprint))):
                extra += 8
            elif delta[i] == 5 and best_shift(row) == 13 and mid.index(min(mid)) == 15:
                extra += 8
        out.append(x+extra)
    return out


def braking_alias(costs, following, sprint=False):
    """A sprint can end at a wall before the next full stride.

    If the floor alone cannot separate zero from eight, look for a clear
    preference for eight in the playfield. Without motion on the far
    side require a sustained sprint and at least a twofold reduction.
    A tie or a flat playfield carries no additional information.
    """
    if costs[10] != min(costs):
        return False
    if following == 0:
        return sprint and 2*costs[10] < costs[2]
    return 0 < following < 7 and 4*costs[10] < 3*costs[2]


def supports_stride(row, current, dx):
    """A half-tile can hide a longer displacement. Require a second peak."""
    if row.get("repeat") or dx-current != 8 or not 8 <= dx <= 15:
        return False
    low, mid = row["bottom"], row["main"]
    j = dx+2
    if low[j] >= min(low[j-1], low[j+1]) or low[j]-min(low) >= 400:
        return False
    return mid[j]-mid[current+2] < 400


def stride_trial(rows, steps, center, extra, fraction):
    """Test one of two half-pixel phases against a whole sprint.

    Three undisturbed intervals must agree on each side. Only the
    longer stride and its immediate neighbours can be ambiguous.
    """
    changes = []
    for i in range(center-4, center+5):
        ticks = 3 + (extra if i == center else 0)
        dx, fraction = divmod(5*ticks+fraction, 2)
        if steps[i] != dx:
            if abs(i-center) > 1 or not supports_stride(rows[i], steps[i], dx):
                return []
            changes.append([rows[i]["i"], steps[i], dx])
    return changes


def unwrap(rows, camera, gaps, extra):
    """Revisit half-tile aliases around independently predicted long strides."""
    steps = [0]+[b-a for a, b in zip(camera, camera[1:])]
    changes = []
    for i in range(5, len(steps)-4):
        if rows[i]["i"] not in gaps:
            continue
        for fraction in (0, 1):
            proposal = stride_trial(rows, steps, i, extra, fraction)
            if proposal:
                changes.extend(proposal)
                break
    if not changes:
        return camera, []
    patches = {i: dx-old for i, old, dx in changes}
    offset, result = 0, []
    for row, x in zip(rows, camera):
        offset += patches.get(row["i"], 0)
        result.append(x+offset)
    return result, changes


def scroll(rows):
    """Keep one path for each floor phase, tracing the final path back to zero."""
    if not rows:
        return []
    patterns = phases(rows)
    eight = sum(max(q) - q[q.index(max(q)) ^ 8] < 90 for q in patterns) > len(rows) * .3
    shifts = [best_shift(row) for row in rows]
    previous = {0: (0., 0, 0)}
    trace = []
    for i in range(1, len(rows)):
        phase = patterns[i]
        peak = max(phase)
        if eight:
            phase = [max(v, phase[j ^ 8]) for j, v in enumerate(phase)]
        weight = .0026 * min(1, max(0, (peak - 200) / 450))
        cells = [weight * (peak - score) for score in phase]
        costs = transitions(rows[i], i, shifts)
        next_row = {}
        for k, (loss, x, last) in previous.items():
            for j, price in enumerate(costs):
                h = (k + j) % 16
                score = loss + price + cells[h] + .019 * abs(last - j)
                if h not in next_row or next_row[h][0] > score:
                    next_row[h] = score, x+j, j
        trace.append(next_row)
        previous = next_row
    k = min(previous, key=lambda j: previous[j][0])
    tail = []
    for step in reversed(trace):
        _, x, change = step[k]
        tail.append(x)
        k = (k-change) % 16
    return [0] + tail[::-1]
