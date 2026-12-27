"""Estimate horizontal scroll by registering static scenery in a replay panorama."""
from __future__ import annotations

from bisect import bisect_left
from functools import lru_cache

from .vision import population


def camera(ram):
    return ram[0x71a] * 256 + ram[0x71c]


def cameras(ram, start, end):
    """Unwrap the repeating castle section. Disallow backwards scrubbing."""
    result = []
    offset = 0
    for j in range(start, end + 1):
        scroll = camera(ram[j]) + offset
        if result and scroll < result[-1] - 900:
            offset += 1024
            scroll += 1024
        if result and scroll < result[-1]:
            return []
        result.append(scroll)
    return result


def lit(frame, y, order, threshold):
    """High-contrast scenery against black. Ignore the foreground color."""
    line = frame[768 * y:768 * (y + 1)]
    bits = 0
    for i, j in enumerate(order):
        if line[j] + line[j + 1] + line[j + 2] > threshold:
            bits |= 1 << i
    return bits


def panorama(reference, start, positions, rows):
    """Use strips from multiple scroll offsets to suppress moving sprites."""
    width = positions[-1] - positions[0]
    order = range(0, 256 * 3, 3)
    votes = []
    for edge in (-120, -45, 45, 120):
        acc = [0] * len(rows)
        cursor = 0
        for x in [*range(0, width, 31), width]:
            index = bisect_left(positions, x + positions[0])
            pos = positions[index] - positions[0]
            stop = width + 256 if x == width else min(width + 256, pos + 131 + edge)
            if stop <= cursor:
                continue
            frame = reference.picture(start + index + 1)
            mask = (1 << stop) - (1 << max(cursor, pos))
            for i, y in enumerate(rows):
                acc[i] |= (lit(frame, y, order, 94) << pos) & mask
            cursor = stop
        votes.append(acc)
    return [(a & b) | (c & d) | ((a | b) & (c | d)) for a, b, c, d in zip(*votes)]


WINDOW = (1 << 244) - (1 << 14)


def register(bits, prior, nominal, width, pattern):
    """Coarse search, then individual pixels. Permit large jumps across edits."""
    def cost(x):
        return population(bits ^ pattern(x))
    candidates = set(range(max(0, prior - 5), min(width, prior + 11) + 1))
    candidates.update(range(max(0, nominal - 72), min(width, nominal + 72) + 1, 4))
    best = min(candidates, key=lambda x: (cost(x) + min(55, abs(x - prior - 3) * 3), x))
    return min(range(max(0, best - 4), min(width, best + 4) + 1), key=cost)


def track(reference, source, ram, room, fit, first, last):
    positions = cameras(ram, room["start"], room["finish"])
    if not positions or positions[-1] - positions[0] > 8192:
        return {}
    width = positions[-1] - positions[0]
    if not width:
        return dict.fromkeys(range(first, last + 1), positions[0])
    sx, tx, sy, ty = fit
    order = [3 * max(0, min(255, round(tx + (x + .5) * sx - .5))) for x in range(256)]
    rows = range(49 if width > 2048 else 52, 222, 7)
    board = panorama(reference, room["start"], positions, rows)

    @lru_cache(256)
    def pattern(x):
        return sum(((line >> x) & WINDOW) << (256 * k) for k, line in enumerate(board))

    result = {}
    prior = 0
    for i in range(first, last + 1):
        rgb = source.picture(i)
        bits = sum((lit(rgb, round(y * sy + ty), order, 83) & WINDOW) << (256 * k)
                   for k, y in enumerate(rows))
        nominal = positions[min(len(positions) - 1, round((i - first) * room["stride"]))] - positions[0]
        prior = register(bits, prior, nominal, width, pattern)
        result[i] = prior + positions[0]
    return result
