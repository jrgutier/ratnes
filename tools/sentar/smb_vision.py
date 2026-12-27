"""Measure the player in SMB's black-background rooms using replay-trained poses.

The game fields used here are hypotheses about this exact ROM. They are
checked against full emulator replay. No sprite image or ROM data is stored.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from functools import lru_cache

from .vision import luma, population

# Relative sample sites on the hat, overalls, face and shoes. Each byte lane
# of a large integer accumulates one correlation score without carry.
SITES = (
    [(7, 1), (9, 1), (6, 2), (8, 2), (10, 2), (11, 2), (8, 10), (10, 10),
     (8, 11), (6, 11), (9, 12), (5, 12), (11, 12), (6, 13), (8, 13), (9, 13)],
    [(8, 4), (9, 4), (8, 5), (10, 5), (12, 5), (8, 6), (9, 6), (7, 7), (10, 7)],
    [(5, 4), (6, 5), (3, 9), (5, 9), (4, 8), (3, 10), (4, 10)])
LEVELS = (((116, 255), (0, 75), (0, 84)), ((142, 255), (98, 182), (0, 128)),
          ((58, 170), (60, 125), (0, 85)))
PALETTE = {b"\xc7\x2e\x00": 0, b"\x68\x7a\x00": 1, b"\xfc\xa0\x2a": 2}


@lru_cache(16)
def thresholds(lo, hi):
    return bytes(int(lo <= i <= hi) for i in range(256))


def locate(rgb):
    total = 0
    for sites, limits in zip(SITES, LEVELS):
        mask = -1
        for i, band in enumerate(limits):
            mask &= int.from_bytes(rgb[i::3].translate(thresholds(*band)), "little")
        for dx, dy in sites:
            total += mask >> ((dy * 256 + dx) * 8)
    scores = total.to_bytes(256 * 240, "little")
    begin, end = 256 * 34, 256 * 201
    strength = max(scores[begin:end])
    y, x = divmod(scores.index(strength, begin, end), 256)
    if strength < 18 or not 7 <= x <= 230:
        return None
    return x, y


def sprite(ram):
    # The game prepares this sprite list in RAM before it's displayed.
    return ram[0x217], ram[0x214] + 1


def template(rgb, x, y):
    masks = [0, 0, 0]
    for dy in range(16):
        for dx in range(16):
            k = 3 * ((y + dy) * 256 + x + dx)
            color = PALETTE.get(rgb[k:k + 3])
            if color is not None:
                masks[color] |= 1 << (24 * dy + dx)
    return tuple(masks)


def learn(reference, ram):
    """Use the modal unobstructed appearance of each small-player pose."""
    counts = defaultdict(Counter)
    for j in range(0, len(ram) - 1, 3):
        state = ram[j]
        x, y = sprite(state)
        if state[14] != 8 or not 38 <= y <= 197 or x > 224:
            continue
        key = state[0x215], state[0x219], state[0x21d], state[0x216] >> 6
        if key[2] not in (53, 67, 52, 59, 66, 56, 57) or len(counts[key]) > 12:
            continue
        masks = template(reference.picture(j + 1), x, y)
        if sum(map(population, masks)) > 105:
            counts[key][masks] += 1
    poses = []
    for key, candidates in counts.items():
        if not candidates:
            continue
        (masks, count), = candidates.most_common(1)
        if count > 4:
            kind = 2 if key[2] in (67, 66) else 1
            a, b, c = map(population, masks)
            poses.append((-kind if key[3] else kind, masks, 4 * a + 2 * b + 4 * c))
    return poses


def facing(rgb, x, y, poses):
    red = green = skin = 0
    for dy in range(-3, 20):
        for dx in range(-4, 20):
            i = 3 * ((y + dy) * 256 + x + dx)
            r, g, b = rgb[i:i + 3]
            bit = 1 << (24 * (dy + 3) + dx + 4)
            if r >= 116 and g <= 75 and b <= 84:
                red |= bit
            if r > 63 and 61 <= g <= 126 and b <= 78:
                green |= bit
            if r >= 142 and 98 <= g <= 186 and b <= 153:
                skin |= bit
    best = {}
    for dy in range(-2, 3):
        for dx in range(-3, 4):
            shift = (dy + 3) * 24 + dx + 4
            r, g, s = red >> shift, green >> shift, skin >> shift
            for kind, (a, b, c), scale in poses:
                score = (4 * population(r & a) + 2 * population(g & b)
                         + 4 * population(s & c) - population((s | r) & b))
                best[kind] = max(best.get(kind, 0), round(100 * score / scale, 1))
    if len(best) < 2:
        return 0
    first, second = sorted(best, key=best.get, reverse=True)[:2]
    margin = round(best[first] - best[second], 1)
    if best[first] < 38 or margin < 2:
        return 0
    return min(10, margin) * (1 if first > 0 else -1)


def fit_axis(source, ref, scale, offset, vertical, top=36):
    """Minimize clipped luma error on a static room entrance, excluding the HUD."""
    lines = []
    axis = range(top, 230) if vertical else range(9, 245)
    cross = range(10, 245, 3) if vertical else range(top, 227, 3)
    for i in axis:
        values = []
        for j in cross:
            u = round(scale * (j + .5) - .5 + offset)
            x, y = (j, i) if vertical else (i, j)
            if 0 <= u < (256 if vertical else 240):
                values.append((u if vertical else u * 256, ref[x + y * 256]))
        costs = {}
        step = 256 if vertical else 1
        radius = 12 if vertical else 14
        for k in range(max(0, i - radius), min(239 if vertical else 255, i + radius) + 1):
            costs[k] = sum(min(120, abs(a - source[pos + k * step])) for pos, a in values)
        lines.append((i, costs))

    def error(pair):
        s, t = pair
        residual = sum(table.get(round((i + .5) * s + t - .5), 3500) for i, table in lines)
        return residual, abs(s - 1), abs(t)
    return min(((1 + m * .005, t * .5) for m in range(-10, 13) for t in range(-20, 21)), key=error)


def geometry(image, template, top=36):
    source, ref = luma(image), luma(template)
    sy, ty = 1, 0
    for _ in range(2):
        sx, tx = fit_axis(source, ref, sy, ty, False, top)
        sy, ty = fit_axis(source, ref, sx, tx, True, top)
    return round(sx, 4), tx, round(sy, 4), ty
