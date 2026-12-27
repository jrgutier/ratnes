"""Estimate a small, fixed scale and translation error from a known opening picture."""
from __future__ import annotations

from .capture import WIDTH, HEIGHT
from .vision import _HIGH, _LOW, loss, packed


def mapping(size, head, tail):
    """Source coordinate of each template pixel. Keep the exact grid used for fitting."""
    return [i + round(head + (tail - head) * (i / (size - 1))) for i in range(size)]


def clamp(value, size):
    return min(size - 1, max(0, value))


def costs(expected, picture, mask, vertical, other, radius):
    """Score a small set of integer translations per scanline, at fixed other coordinates."""
    n, m, dx, dy = ((HEIGHT, WIDTH, 1, WIDTH) if vertical else
                    (WIDTH, HEIGHT, WIDTH, 1))
    columns = range(m)
    observed = []
    for k in range(n):
        positions = [3 * (k * dy + clamp(j, m) * dx) for j in other]
        line = b"".join(picture[p:p + 3] for p in positions)
        observed.append(packed(line, _LOW))
    for k in range(n):
        active = bytes(mask[k * dy + j * dx] for j in columns)
        if not any(active):
            continue
        keep = int.from_bytes(b"".join(bytes([v]) * 3 for v in active), "little") * 255
        positions = [3 * (k * dy + i * dx) for i in columns]
        line = b"".join(expected[p:p + 3] for p in positions)
        target = (packed(line, _LOW) & keep) + int.from_bytes(b"\x80" * len(line), "little")
        errors = [loss(target, observed[clamp(k + j, n)] & keep, len(line))
                  for j in range(-radius, radius + 1)]
        yield k / (n - 1), errors


def fit(lines, radius):
    """Search for endpoint displacements on a half pixel grid. Prefer small corrections."""
    def score(a, b):
        return sum(row[round(a + (b - a) * f) + radius] for f, row in lines)

    offsets = [i / 2 for i in range(-2 * radius, 2 * radius + 1)]
    # Penalize stretching more than translation. A flat image keeps identity.
    _, left, right = min((score(a, b) + 90 * (abs(a) + abs(b)) + 500 * abs(b - a), a, b)
                         for a in offsets for b in offsets)
    if round(left) == round(right):
        # Every sample takes the same integer shift. Report the effective displacement.
        return round(left), round(right)
    return left, right


def estimate(expected, picture, view, radius):
    """Alternate vertical and horizontal fits. Use no pixels from the unknown gameplay."""
    # Do not read a held-out overlay while trying translated versions of the screen.
    visible = int.from_bytes(b"".join(bytes([v]) * 3 for v in view.mask), "little") * 255
    picture = (int.from_bytes(picture, "little") & visible).to_bytes(len(picture), "little")
    xs, ys = range(WIDTH), range(HEIGHT)
    params = [0.0] * 4
    for _ in range(3):
        y0, y1 = fit(list(costs(expected, picture, view.mask, True, xs, radius)), radius)
        ys = mapping(HEIGHT, y0, y1)
        x0, x1 = fit(list(costs(expected, picture, view.mask, False, ys, radius)), radius)
        xs = mapping(WIDTH, x0, x1)
        updated = [x0, y0, x1, y1]
        if updated == params:
            break
        params = updated
    return dict(radius=radius, offsets=params)


def excluded(params, options):
    """Exclude unavailable borders and the preimages of all source masks."""
    x0, y0, x1, y1 = params
    xs, ys = mapping(WIDTH, x0, x1), mapping(HEIGHT, y0, y1)
    masked = list(options.ignore)
    extra = options.shift
    overscan = options.overscan
    # Treat all samples outside the physical picture as unavailable.
    margin = WIDTH
    masked.extend([(-margin, -margin, margin, 3 * margin), (WIDTH, -margin, margin, 3 * margin),
                   (-margin, -margin, 3 * margin, margin + overscan),
                   (-margin, HEIGHT - overscan, 3 * margin, margin + overscan)])
    for x, y, w, h in masked:
        columns = [i for i, v in enumerate(xs) if x <= v < x + w]
        rows = [i for i, v in enumerate(ys) if y <= v < y + h]
        if columns and rows:
            left = max(0, columns[0] - extra)
            top = max(0, rows[0] - extra)
            right = min(WIDTH, columns[-1] + 1 + extra)
            bottom = min(HEIGHT, rows[-1] + 1 + extra)
            yield [left, top, right - left, bottom - top]


class Registered:
    """Remap only the pixels used for matching. Keep controller readout in source coordinates."""

    def __init__(self, capture, params):
        self.capture = capture
        self.index = capture.index
        x0, y0, x1, y1 = params
        xs = [clamp(i, WIDTH) for i in mapping(WIDTH, x0, x1)]
        ys = [clamp(i, HEIGHT) for i in mapping(HEIGHT, y0, y1)]
        # Coalesce consecutive columns. Most lines need just a few copies.
        runs = []
        start = 0
        for i in range(1, WIDTH + 1):
            if i == WIDTH or xs[i] != xs[i - 1] + 1:
                runs.append((xs[start], xs[i - 1] + 1))
                start = i
        self.chunks = [(3 * (WIDTH * y + a), 3 * (WIDTH * y + b)) for y in ys for a, b in runs]

    def remap(self, source):
        return b"".join(source[a:b] for a, b in self.chunks)

    def picture(self, i):
        return self.remap(self.capture.picture(i))

    @property
    def previous(self):
        rgb = getattr(self.capture, "previous", None)
        return self.remap(rgb) if rgb is not None else None
