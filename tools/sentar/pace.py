"""Estimate a constant playback rate from separated visual matches in two recordings."""
from __future__ import annotations

import argparse
from collections import Counter
from fractions import Fraction
from statistics import median


def speed(text):
    if text == "auto":
        return text
    try:
        ratio = Fraction(text)
        if Fraction(1, 8) <= ratio <= 8:
            return float(ratio)
    except (ValueError, ZeroDivisionError):
        pass
    raise argparse.ArgumentTypeError("use auto or a speed from 1/8 to 8")


def anchors(index, capture, positions):
    """Skip ambiguous matches and avoid counting a frozen scene repeatedly."""
    seen = set()
    pairs = []
    stride = max(1, (len(positions) + 359) // 360)
    for i in range(0, len(positions), stride):
        votes = Counter()
        index.vote(index.grid(capture.picture(i)), 0, votes)
        if not votes or max(votes) - min(votes) > 8:
            continue
        row = median(votes)
        if row in seen:
            continue
        seen.add(row)
        pairs.append((positions[i], row))
    return pairs


def hypotheses(pairs, span):
    """Use widely separated observations. Quantize slopes to two rows over the clip."""
    votes = Counter()
    for i, (x, y) in enumerate(pairs):
        for t, u in pairs[i + 1:]:
            if t - x < span / 5:
                continue
            slope = (u - y) / (t - x)
            if 0.125 <= slope <= 8:
                votes[round(slope * span / 2)] += 1
    yield 1.0
    for bucket, _ in votes.most_common(12):
        yield max(0.125, min(8.0, 2 * bucket / span))


def line(pairs, slope):
    """Find a cluster with one start offset. Refit its slope on those observations."""
    offsets = sorted((y - slope * x, x, y) for x, y in pairs)
    start, best, count = 0, 0, 0
    for stop, (offset, _, _) in enumerate(offsets, 1):
        while offset - offsets[start][0] > 6:
            start += 1
        if stop - start > count:
            best, count = start, stop - start
    subset = [(x, y) for _, x, y in offsets[best:best + count]]
    for _ in range(2):
        if len(subset) < 2:
            return 0, 0, 1, 0
        x0 = sum(x for x, _ in subset) / len(subset)
        y0 = sum(y for _, y in subset) / len(subset)
        den = sum((x - x0)**2 for x, _ in subset)
        if not den:
            return 0, 0, 1, 0
        estimate = sum((x - x0) * (y - y0) for x, y in subset) / den
        slope = max(0.125, min(8.0, estimate))
        offset = y0 - slope * x0
        subset = [(x, y) for x, y in pairs if abs(y - slope * x - offset) <= 3]
    extent = max((x for x, _ in subset), default=0) - min((x for x, _ in subset), default=0)
    return len(subset), extent, slope, offset


def estimate(pairs):
    result = dict(status="inconclusive", anchors=len(pairs), speed=1.0)
    if len(pairs) < 10:
        return result
    span = pairs[-1][0] - pairs[0][0]
    if span < 24:
        return result
    fits = (line(pairs, rate) for rate in hypotheses(pairs, span))
    hits, length, slope, offset = max(fits, key=lambda fit: fit[:2])
    result.update(inliers=hits, fitted_speed=round(slope, 6), span=round(length, 3))
    if hits < max(10, len(pairs) * 0.6) or length < max(24, span / 2) or length * slope < 24:
        return result
    # Prefer a simple editing rate if it changes either end by at most a row.
    simple = float(Fraction(slope).limit_denominator(12))
    if abs(slope - simple) * length <= 1:
        slope = simple
    result.update(status="estimated", speed=round(slope, 9))
    return result


def adjust(index, capture, positions, speed):
    if speed == "auto":
        result = estimate(anchors(index, capture, positions))
    else:
        result = dict(status="supplied", speed=speed)
    return [round(t * result["speed"]) for t in positions], result
