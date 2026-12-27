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
_BITS = bytes(bin(i).count("1") for i in range(256))


def packed(pixels, table):
    return int.from_bytes(pixels.translate(table), "little")


def loss(rendered, observed, size):
    delta = (rendered - observed).to_bytes(size, "little")
    return sum(delta.translate(_LOSS))


@lru_cache(maxsize=4)
def lanes(size):
    ones = int.from_bytes(b"\x01\x00" * ((size + 1) // 2), "little")
    return ones * 255, ones << 8


def absolute(a, b):
    """Exact bytewise absolute differences, using 16-bit lanes to isolate borrows."""
    size = len(a)
    if len(b) != size:
        raise ValueError("mismatched picture sizes")
    mask, guard = lanes(size)
    x, y = int.from_bytes(a, "little"), int.from_bytes(b, "little")
    result = 0
    for shift in (0, 8):
        diff = (guard | ((x >> shift) & mask)) - ((y >> shift) & mask)
        negative = (guard ^ (diff & guard)) >> 8
        result |= (((diff ^ (negative * 255)) + negative) & mask) << shift
    return result.to_bytes(size, "little")


@lru_cache(maxsize=16)
def threshold(tolerance):
    return bytes(i > tolerance for i in range(256))


def outside(delta, tolerance):
    """One low bit per pixel, set if any channel exceeds the limit."""
    flags = delta.translate(threshold(tolerance))
    return (int.from_bytes(flags[::3], "little") | int.from_bytes(flags[1::3], "little")
            | int.from_bytes(flags[2::3], "little"))


def population(bits):
    if hasattr(int, "bit_count"):
        return bits.bit_count()
    return sum(bits.to_bytes((bits.bit_length() + 7) // 8, "little").translate(_BITS))


def count_outliers(a, b, tolerance, limit):
    """Count bad pixels once each. Return None as soon as the budget is exceeded."""
    if a == b:
        return 0
    if not limit and not tolerance:
        return None
    if not limit and any(abs(x - y) > tolerance for x, y in zip(a[:96], b[:96])):
        return None
    count = population(outside(absolute(a, b), tolerance))
    return count if count <= limit else None


class Edges:
    """Ternary brightness comparisons, insensitive to small shifts and contrast differences."""

    def __init__(self, mask):
        self.size = WIDTH * HEIGHT
        self.ones = int.from_bytes(b"\1" * self.size, "little")
        self.quarter = bytes(i // 4 for i in range(256))
        self.polarity = bytes((i < 122) + 2 * (i > 134) for i in range(256))
        visible = int.from_bytes(mask, "little")
        # Endpoints must both be visible. A horizontal comparison must stay in its scanline.
        within = int.from_bytes((b"\1" * (WIDTH - 5) + bytes(5)) * HEIGHT, "little")
        horizontal = visible & (visible >> 40) & within
        vertical = visible & (visible >> (40 * WIDTH))
        self.valid = 3 * horizontal + 12 * vertical
        self.left = int.from_bytes((b"\x0f" + bytes(WIDTH - 1)) * HEIGHT, "little")
        self.right = self.left << (8 * (WIDTH - 1))
        if not self.valid:
            raise ValueError("edge scoring needs visible pixels five places apart")

    def describe(self, rgb):
        # Byte lanes sum to at most 253. Halve before subtracting to prevent borrows.
        y = packed(rgb[::3], self.quarter) + packed(rgb[1::3], _LOW) + packed(rgb[2::3], self.quarter)
        low = (y & (254 * self.ones)) >> 1
        high = 128 * self.ones + low
        code = 0
        for step, shift in ((40, 0), (40 * WIDTH, 2)):
            delta = (high - (low >> step)).to_bytes(self.size, "little")
            code |= int.from_bytes(delta.translate(self.polarity), "little") << shift
        return code

    def neighborhood(self, code, dx=0, dy=0):
        distance = 8 * (dx + WIDTH * dy)
        bits = (code >> distance if distance >= 0 else code << -distance) & self.valid
        nearby = bits
        for _ in range(2):
            nearby |= ((nearby & ~self.left) >> 8) | ((nearby & ~self.right) << 8)
            nearby |= (nearby >> (8 * WIDTH)) | (nearby << (8 * WIDTH))
        return bits, nearby

    @staticmethod
    def distance(a, b):
        # Count an edge missing from either view. Both direction and polarity matter.
        return population(a[0] & ~b[1]) + population(b[0] & ~a[1])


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
        self.blocks = self.tile_spans()
        self.tile_limit = options.backtrack if options.backtrack is not None else getattr(options, "track", None)
        self.ranking = self.tile_limit is None and options.exhaustive is None
        self.edges = Edges(mask) if getattr(options, "metric", None) == "edges" else None
        if self.tile_limit:
            self.hot = None
            self.block_of = [0] * (3 * self.pixels)
            for k, (_, spans, _) in enumerate(self.blocks):
                for start, end in spans:
                    self.block_of[start:end] = [k] * (end - start)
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

    def tile_spans(self):
        """Map each 8x8 tile to its ranges in the contiguous visible RGB stream."""
        offset = 0
        blocks = [[] for _ in range(WIDTH * HEIGHT // 64)]
        for i in range(0, len(self.mask), 8):
            size = self.mask.count(1, i, i + 8) * 3
            if size:
                tile = (i // (WIDTH * 8)) * (WIDTH // 8) + (i % WIDTH) // 8
                blocks[tile].append((offset, offset + size))
                offset += size
        return [(i, spans, sum(b - a for a, b in spans))
                for i, spans in enumerate(blocks) if spans]

    def tiles_fit(self, a, b):
        """Exact per-tile RGB error bound, without rounding the reported mean."""
        if a == b:
            return True
        if self.tile_limit == 0:
            return False
        if self.hot is not None:
            # Failed branches often all miss the same small moving object.
            _, spans, size = self.blocks[self.hot]
            total = sum(abs(a[i] - b[i]) for start, end in spans for i in range(start, end))
            if total > self.tile_limit * size:
                return False
        delta = absolute(a, b)
        # A tile can only fail if some channel in it exceeds the limit.
        # Search the packed flags in C, summing only those tiles and only once.
        flags = delta.translate(threshold(self.tile_limit))
        if flags.count(1) > len(self.blocks):
            for k, (_, spans, size) in enumerate(self.blocks):
                if sum(sum(delta[l:r]) for l, r in spans) > self.tile_limit * size:
                    self.hot = k
                    return False
            return True
        checked = set()
        i = flags.find(1)
        while i >= 0:
            k = self.block_of[i]
            if k not in checked:
                _, spans, size = self.blocks[k]
                if sum(sum(delta[l:r]) for l, r in spans) > self.tile_limit * size:
                    self.hot = k
                    return False
                checked.add(k)
            i = flags.find(1, i + 1)
        return True

    def extract(self, rgb, dx=0, dy=0):
        if self.pixels == WIDTH * HEIGHT:
            return rgb
        offset = (dx + dy * WIDTH) * 3
        return b"".join(rgb[a + offset:b + offset] for a, b in self.spans)

    def metrics(self, actual, observation, shift, tolerance=None):
        """Full precision, independently of search quantization and clipping."""
        a, b = self.extract(actual), self.extract(observation, *shift)
        if a == b:
            return dict(mae=0.0, max_error=0, different_pixels=0, worst_tile_mae=0.0,
                        worst_tile_xy=None, shift=list(shift), outliers=None if tolerance is None else 0)
        delta = absolute(a, b)
        peak = max(delta)
        different = population(outside(delta, 0))
        outliers = None if tolerance is None else population(outside(delta, tolerance))
        total, worst, at = 0, 0, 0
        for i, spans, size in self.blocks:
            subtotal = sum(sum(delta[a:b]) for a, b in spans)
            total += subtotal
            if subtotal / size >= worst:
                worst, at = subtotal / size, i
        return dict(mae=round(total / (self.pixels * 3), 5), max_error=peak,
                    different_pixels=different, worst_tile_mae=round(worst, 5),
                    worst_tile_xy=[at % (WIDTH // 8) * 8, at // (WIDTH // 8) * 8] if worst else None,
                    shift=list(shift), outliers=outliers)


class Observation:
    """For noisy captures, register by a coarse grid then score every unmasked pixel."""

    def __init__(self, view, rgb):
        self.view = view
        self.rgb = rgb
        if not view.ranking:
            return
        self.center = view.extract(rgb)
        self.low = packed(self.center, _LOW)
        if view.edges:
            self.descriptor = view.edges.describe(rgb)
            self.features = {}
        self.samples = []
        if len(view.shifts) > 1:
            for shift in view.shifts:
                sample = view.extract(rgb, *shift)[::37]
                self.samples.append((shift, packed(sample, _LOW)))

    def compare(self, pixels, high, tolerance, features=None):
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
        if self.view.edges:
            if shift not in self.features:
                self.features[shift] = self.view.edges.neighborhood(self.descriptor, *shift)
            error = self.view.edges.distance(features, self.features[shift])
            # Retain some color evidence even when the entire screen is flat.
            value = error * 128 + value // 8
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

    def prepare(self, actual):
        pixels = self.view.extract(actual)
        high = packed(pixels, _HIGH) if self.view.ranking else None
        edges = self.view.edges
        features = edges.neighborhood(edges.describe(actual)) if edges else None
        return pixels, high, features

    def compare(self, step, video):
        if not self.groups[step]:
            return 0
        key = (step, video)
        if key in self.cache:
            return self.cache[key]
        pixels, high, features = self.prepare(self.renderer.rgb(video))
        total = 0
        for index in self.groups[step]:
            score, _ = self.observe(index).compare(pixels, high, self.tolerance, features)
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
        pixels, high, features = self.prepare(actual)
        score, shift = observation.compare(pixels, high, self.tolerance, features)
        if score is None:
            raise ValueError("fresh replay violates the requested pixel tolerance")
        metrics = self.view.metrics(actual, observation.rgb, shift, self.tolerance)
        if self.tolerance is not None and metrics["outliers"] != score:
            raise ValueError("recount disagrees with image comparison")
        if self.view.tile_limit is not None and metrics["worst_tile_mae"] > self.view.tile_limit:
            raise ValueError("fresh replay violates the requested tile error limit")
        return score, metrics
