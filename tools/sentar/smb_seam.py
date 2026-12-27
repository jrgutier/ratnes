"""Test a horizontal split between two fixed, independently timed images.

Only moving reddish objects in the top band are useful for this diagnostic.
Use even source pictures to choose the cut. Retain odd pictures for scoring.
"""
from __future__ import annotations

from .vision import population

TOP, END = 15, 56
COIN_ICON = (84, 99, 33)
LEVELS = (90, 110, 130)


def masks(image, geometry=(1., 0., 1., 0.)):
    """Threshold in 256x240 coordinates. Ignore the static coin icon and borders."""
    sx, tx, sy, ty = geometry
    red = [[0] * END for _ in LEVELS]
    for y in range(7, END + 13):
        v = round(sy * (y + .5) - .5 + ty)
        if not TOP <= v < END:
            continue
        line = image[y * 768:(y + 1) * 768]
        for x in range(7, 246):
            r = line[x * 3]
            if r < LEVELS[0] or 100 * r < 143 * max(line[x * 3 + 1], line[x * 3 + 2]):
                continue
            u = round(sx * (x + .5) - .5 + tx)
            if not 16 <= u < 233 or (v < COIN_ICON[2] and COIN_ICON[0] <= u < COIN_ICON[1]):
                continue
            for k, threshold in enumerate(LEVELS):
                if r >= threshold:
                    red[k][v] |= 1 << u
    return red


def stats(take, replay, other):
    return [(population(x ^ y), population(x ^ z), population(x & y), population(x & z))
            for x, y, z in zip(take, replay, other)]


def totals(rows):
    return [(sum(q[0] for q in line), sum(q[1] for q in line)) for line in zip(*rows)]


def scores(values, cut):
    """A pixel counts once whether it is missing or extra. Lower is better."""
    tas = sum(row[0] for row in values)
    second = sum(row[1] for row in values)
    mixed = sum(row[0 if y < cut else 1] for y, row in enumerate(values))
    return dict(tas=tas, second=second, split=mixed, reverse=tas + second - mixed)


def model(rows, level):
    train = totals(v for i, v in rows if i % 2 == 0)
    test = totals(v for i, v in rows if i % 2)
    cut = min(range(TOP, END + 1), key=lambda y: scores(train, y)["split"])
    costs = scores(test, cut)
    gain = min(costs["tas"], costs["second"], costs["reverse"]) - costs["split"]
    return dict(threshold=level, cut=cut, validation=costs, training=scores(train, cut), gain=gain)


def examples(rows, cut):
    """Keep joint hits, including weak examples. These select pictures for inspection only."""
    result = []
    for i, sample in rows:
        top = sum(r[2] for r in sample[:cut])
        bottom = sum(r[3] for r in sample[cut:])
        if min(top, bottom) >= 3:
            result.append(dict(video_frame=i, upper=top, lower=bottom))
    return result


def changes(rows, cut):
    """Find the strongest gain in the top strip and in the playfield separately."""
    def gain(item, top):
        _, sample = item
        if top:
            return sum(b - a for a, b, _, _ in sample[:cut])
        return sum(a - b for a, b, _, _ in sample[cut:])

    return [max(rows, key=lambda item: gain(item, top))[0] for top in (True, False)]


def measure(source, reference, other, pairs, fit, skip):
    rows = [[] for _ in LEVELS]
    for i, j, k in pairs:
        if not 0 <= j < len(reference.index):
            continue
        observed = masks(source.picture(i))
        tas = masks(reference.picture(j))
        second = masks(other.picture(k), fit)
        for table, a, b, c in zip(rows, observed, tas, second):
            table.append((i + skip, stats(a, b, c)))
    if len(rows[0]) < 20:
        return dict(status="too_short")
    tests = [model(table, level) for table, level in zip(rows, LEVELS)]
    cuts = [t["cut"] for t in tests]
    stable = max(cuts) - min(cuts) <= 2 and all(t["gain"] > 0 for t in tests)
    middle = tests[1]["cut"]
    hits = examples(rows[1], middle)
    return dict(status="split_fits_better" if stable and len(hits) >= 3 else "inconclusive",
                tests=tests, band=[TOP, END], cut=middle, samples=hits, peaks=changes(rows[1], middle))
