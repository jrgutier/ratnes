"""Fallback for small Mario in a dim, already rectified television image.

Classify many pixels at once with independent byte lanes. Per-channel order
and contrast survive a brightness change better than absolute RGB values.
"""
from __future__ import annotations

from .capture import RGB_SIZE
from .smb_vision import SITES

SIZE = RGB_SIZE // 3
HIGH = int.from_bytes(b"\x80" * SIZE, "little")
LOW = HIGH >> 7
LEVEL = bytes(min(i // 2, 106) for i in range(256))
HALO = ((0, 0), (14, 0), (15, 14), (0, 14), (0, 4), (0, 8), (15, 5), (15, 8),
        (2, 16), (10, 17), (7, 17))


def richer(a, b, delta):
    # Set bit 0 of each byte if a >= b + delta. The spare high bit prevents
    # borrows across channels (106 + max delta 21 < 128).
    return (((a | HIGH) - b - LOW * delta) & HIGH) >> 7


def scores(rgb):
    r, g, b = (int.from_bytes(rgb[i::3].translate(LEVEL), "little") for i in range(3))
    red = richer(r, g, 6) & richer(r, b, 7) & richer(r, 0, 17)
    yellow = richer(g, b, 8) & richer(r, b, 9) & richer(g, 0, 21) & richer(r, 0, 21)
    olive = richer(g, b, 6) & richer(r, b, 3) & richer(g, 0, 15)
    total = 0
    for sites, mark, weight in zip((*SITES, HALO), (red, yellow, olive, LOW ^ red), (3, 2, 1, 2)):
        for x, y in sites:
            total += (mark >> ((256 * y + x) * 8)) * weight
    return total.to_bytes(SIZE, "little")


def opening_pose(rgb, scroll):
    data = scores(rgb)
    # Once the camera moves, prefer the part of the screen where it tracks
    # the player, to avoid mistaking distant brickwork for clothing.
    lo, hi = (102, 125) if scroll > 46 else (9, 139)
    strength, k = max(((max(data[i + lo:i + hi]), i) for i in range(256 * 32, 256 * 201, 256)),
                      key=lambda item: item[0])
    if strength < 58:
        return None
    x = data.index(strength, k + lo, k + hi) - k
    return x - .5, k // 256 - .5
