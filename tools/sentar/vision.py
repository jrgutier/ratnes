"""Compare RGB pictures, retaining the correct location of small moving sprites."""
from __future__ import annotations

from collections import OrderedDict
from functools import lru_cache

from tools.video.pipe_client import VIDEO_BYTES, pixels_to_rgb24
from .capture import HEIGHT, WIDTH, RGB_SIZE


class Renderer:
    """Use the pipe's region-specific palette, including all nine bits of each pixel."""

    def __init__(self, lut):
        self.lut = lut
        self.channels = [bytes(c[i] for c in lut[:256]) for i in range(3)]

    def rgb(self, video):
        if len(video) != VIDEO_BYTES:
            raise ValueError("invalid video length from ratnes pipe")
        if video[1::2].count(0) != WIDTH * HEIGHT:
            return pixels_to_rgb24(video, self.lut)
        indices = video[::2]
        result = bytearray(RGB_SIZE)
        for i, table in enumerate(self.channels):
            result[i::3] = indices.translate(table)
        return bytes(result)


# A byte per channel, with one guard bit so that a packed subtraction cannot
# borrow from adjacent channels. The result byte is 128 + a//2 - b//2.
_HIGH = bytes(128 + i // 2 for i in range(256))
_LOW = bytes(i // 2 for i in range(256))
_LOSS = bytes(min(abs(i - 128), 56) for i in range(256))


def packed(pixels, table):
    return int.from_bytes(pixels.translate(table), "little")


def loss(rendered, observed, size):
    delta = (rendered - observed).to_bytes(size, "little")
    return sum(delta.translate(_LOSS))


def count_outliers(a, b, tolerance, limit):
    """Count bad pixels once each. Return None as soon as the budget is exceeded."""
    if a == b:
        return 0
    if not limit:
        if tolerance and all(abs(x - y) <= tolerance for x, y in zip(a, b)):
            return 0
        return None
    count = 0
    for i in range(0, len(a), 3):
        if (abs(a[i] - b[i]) > tolerance or abs(a[i + 1] - b[i + 1]) > tolerance
                or abs(a[i + 2] - b[i + 2]) > tolerance):
            count += 1
            if count > limit:
                return None
    return count


class View:
    """All offsets use the same screen pixels and the same normalization."""

    def __init__(self, options):
        margin = options.shift
        top = options.overscan + margin
        mask = bytearray(WIDTH * HEIGHT)
        for y in range(top, HEIGHT - top):
            start = y * WIDTH + margin
            mask[start:start + WIDTH - 2 * margin] = b"\x01" * (WIDTH - 2 * margin)
        for x, y, w, h in options.ignore:
            for row in range(y, y + h):
                start = row * WIDTH + x
                mask[start:start + w] = bytes(w)
        self.pixels = sum(mask)
        if not self.pixels:
            raise ValueError("no screen pixels left to compare")
        self.outliers = options.outliers
        if self.outliers >= self.pixels:
            raise ValueError("--outliers must leave at least one pixel to compare")
        self.mask = mask
        self.tile_limit = options.backtrack
        self.ranking = self.tile_limit is None and options.exhaustive is None
        if self.tile_limit is not None:
            self.tiles = self.tile_groups()
        self.spans = []
        start = mask.find(1)
        while start >= 0:
            end = mask.find(0, start)
            if end < 0:
                end = len(mask)
            self.spans.append((start * 3, end * 3))
            start = mask.find(1, end)
        self.shifts = sorted(((x, y) for x in range(-margin, margin + 1)
                              for y in range(-margin, margin + 1)),
                             key=lambda p: (abs(p[0]) + abs(p[1]), p))

    def tile_groups(self):
        # Offsets into a *masked* picture, grouped by original screen location.
        groups = [[] for _ in range(WIDTH * HEIGHT // 64)]
        offset = 0
        for i, keep in enumerate(self.mask):
            if keep:
                tile = (i // (WIDTH * 8)) * (WIDTH // 8) + (i % WIDTH) // 8
                groups[tile].append(offset)
                offset += 3
        return [group for group in groups if group]

    def tiles_fit(self, a, b):
        """Exact per-tile RGB error bound, without rounding the reported mean."""
        if a == b:
            return True
        if self.tile_limit == 0:
            return False
        for k, tile in enumerate(self.tiles):
            left = self.tile_limit * 3 * len(tile)
            for i in tile:
                left -= (abs(a[i] - b[i]) + abs(a[i + 1] - b[i + 1]) + abs(a[i + 2] - b[i + 2]))
                if left < 0:
                    # Try this location first on the next branch.
                    self.tiles[0], self.tiles[k] = tile, self.tiles[0]
                    return False
        return True

    def extract(self, rgb, dx=0, dy=0):
        if self.pixels == WIDTH * HEIGHT:
            return rgb
        offset = (dx + dy * WIDTH) * 3
        return b"".join(rgb[a + offset:b + offset] for a, b in self.spans)

    def metrics(self, actual, observation, shift, tolerance=None):
        """Full precision, independently of search quantization and clipping."""
        offset = (shift[0] + shift[1] * WIDTH) * 3
        totals = [0] * (WIDTH * HEIGHT // 64)
        counts = [0] * len(totals)
        total = peak = different = outside = 0
        for i, keep in enumerate(self.mask):
            if not keep:
                continue
            j = i * 3
            k = j + offset
            r = abs(actual[j] - observation[k])
            g = abs(actual[j + 1] - observation[k + 1])
            b = abs(actual[j + 2] - observation[k + 2])
            total += r + g + b
            peak = max(peak, r, g, b)
            different += (r + g + b > 0)
            if tolerance is not None and max(r, g, b) > tolerance:
                outside += 1
            block = (i // (WIDTH * 8)) * (WIDTH // 8) + (i % WIDTH) // 8
            totals[block] += r + g + b
            counts[block] += 3
        worst, at = max((s / c, i) for i, (s, c) in enumerate(zip(totals, counts)) if c)
        return dict(mae=round(total / (self.pixels * 3), 5), max_error=peak,
                    different_pixels=different, worst_tile_mae=round(worst, 5),
                    worst_tile_xy=[at % (WIDTH // 8) * 8, at // (WIDTH // 8) * 8] if worst else None,
                    shift=list(shift), outliers=None if tolerance is None else outside)


class Observation:
    """For noisy captures, register by a coarse grid then score every unmasked pixel."""

    def __init__(self, view, rgb):
        self.view = view
        self.rgb = rgb
        if not view.ranking:
            return
        self.center = view.extract(rgb)
        self.low = packed(self.center, _LOW)
        self.samples = []
        if len(view.shifts) > 1:
            for shift in view.shifts:
                sample = view.extract(rgb, *shift)[::37]
                self.samples.append((shift, packed(sample, _LOW)))

    def compare(self, pixels, high, tolerance):
        if self.view.tile_limit is not None:
            for shift in self.view.shifts:
                if self.view.tiles_fit(pixels, self.view.extract(self.rgb, *shift)):
                    return 0, shift
            return None, None
        if tolerance is not None:
            # Find the smallest sufficient outlier budget over all allowed offsets.
            best, offset = None, None
            limit = self.view.outliers
            for shift in self.view.shifts:
                count = count_outliers(pixels, self.view.extract(self.rgb, *shift), tolerance, limit)
                if count is not None:
                    best, offset = count, shift
                    if count == 0:
                        break
                    limit = count - 1
            return best, offset
        shift = (0, 0)
        if self.samples and self.center != pixels:
            sample = pixels[::37]
            short = packed(sample, _HIGH)
            shift, _ = min(self.samples, key=lambda item: loss(short, item[1], len(sample)))
        low = self.low if shift == (0, 0) else packed(self.view.extract(self.rgb, *shift), _LOW)
        value = loss(high, low, len(pixels))
        if value == 0 and pixels != self.view.extract(self.rgb, *shift):
            value = 1
        return value, shift


class Matcher:
    """Cache score by complete picture, never use a picture as the machine key."""

    def __init__(self, capture, groups, renderer, options):
        self.view = View(options)
        self.renderer = renderer
        self.groups = groups
        self.tolerance = options.exhaustive
        self.cache = OrderedDict()

        @lru_cache(maxsize=options.lookahead + 4)
        def observe(index):
            return Observation(self.view, capture.picture(index))

        self.observe = observe

    def compare(self, step, video):
        if not self.groups[step]:
            return 0
        key = (step, video)
        if key in self.cache:
            return self.cache[key]
        pixels = self.view.extract(self.renderer.rgb(video))
        high = packed(pixels, _HIGH) if self.view.ranking else None
        total = 0
        for index in self.groups[step]:
            score, _ = self.observe(index).compare(pixels, high, self.tolerance)
            if score is None:
                total = None
                break
            # The budget is per picture, including repeated observations of one step.
            total = total + score if self.tolerance is None else max(total, score)
        self.cache[key] = total
        if len(self.cache) > 96:
            self.cache.popitem(last=False)
        return total

    def inspect(self, index, video):
        observation = self.observe(index)
        actual = self.renderer.rgb(video)
        pixels = self.view.extract(actual)
        high = packed(pixels, _HIGH) if self.view.ranking else None
        score, shift = observation.compare(pixels, high, self.tolerance)
        if score is None:
            raise ValueError("fresh replay violates the requested pixel tolerance")
        metrics = self.view.metrics(actual, observation.rgb, shift, self.tolerance)
        if self.tolerance is not None and metrics["outliers"] != score:
            raise ValueError("recount disagrees with image comparison")
        if self.view.tile_limit is not None and metrics["worst_tile_mae"] > self.view.tile_limit:
            raise ValueError("fresh replay violates the requested tile error limit")
        return score, metrics
