"""Locate partial, retimed or spliced appearances of a reference without a full cost matrix."""
from __future__ import annotations

from collections import Counter, defaultdict
from functools import lru_cache
import sys

from .capture import HEIGHT, WIDTH
from .vision import packed, loss, _HIGH, _LOW

# These are candidate selection heuristics, never the final acceptance test.
BLOCK = 120
STRIDE = 6
BAND = 3
SLIP = 0.055
CUT = 12.0
# A few luma levels from compression or rounding the per-picture mean can
# overwhelm the signal from one moving sprite. Ignore them for alignment.
_COST = bytes(max(0, min(abs(i - 128), 56) - 5) for i in range(256))
_QUARTER = bytes(i // 4 for i in range(256))
_CENTER = [bytes(max(0, min(255, 120 + i - mean)) for i in range(256)) for mean in range(256)]


def sample_grid(data, channels):
    """Read the centers of 4x4 cells from an RGB picture or a one-channel mask."""
    stride = WIDTH * channels
    step = 4 * channels
    return b"".join(data[y * stride + 2 * channels:(y + 1) * stride:step] for y in range(2, HEIGHT, 4))


@lru_cache(maxsize=1)
def masks():
    return (int.from_bytes(b"\xff\0" * (WIDTH * HEIGHT // 2), "little"),
            int.from_bytes(b"\xff\xff\0\0" * (WIDTH * HEIGHT // 4), "little"),
            int.from_bytes(b"\x08\0\0\0" * (WIDTH * HEIGHT // 16), "little"))


def area(light):
    """Round the mean of each 4x4 block of bytes. No horizontal or vertical wrap."""
    lo, mid, rounding = masks()
    pairs = (light & lo) + ((light >> 8) & lo)
    horizontal = ((pairs & mid) + ((pairs >> 16) & mid)).to_bytes(WIDTH * HEIGHT, "little")
    total = rounding
    for k in range(4):
        rows = range(k * WIDTH, len(horizontal), 4 * WIDTH)
        total += int.from_bytes(b"".join(horizontal[i:i + WIDTH] for i in rows), "little")
    return (total >> 4).to_bytes(WIDTH * HEIGHT // 4, "little")[::4]


def sample(rgb, mask, pixels=None, smooth=False):
    # Integer weights (1/4, 1/2, 1/4) ensure no carry into adjacent pixels.
    size = WIDTH * HEIGHT // 16
    red, green, blue = (rgb[c::3] if smooth else sample_grid(rgb[c:], 3) for c in range(3))
    value = packed(red, _QUARTER) + packed(green, _LOW) + packed(blue, _QUARTER)
    if smooth:
        value = int.from_bytes(area(value), "little")
    grid = (value & mask).to_bytes(size, "little")
    # Level offsets between palettes (especially blue skies) can exceed
    # the cost of a timing slip. Center for retrieval only, before scoring
    # the candidate again in the original RGB coordinates.
    if pixels:
        mean = sum(grid) // pixels
        grid = grid.translate(_CENTER[mean])
        if pixels != size:
            grid = (int.from_bytes(grid, "little") & mask).to_bytes(size, "little")
    return grid


def tags(grid):
    """Twelve interleaved sets of contrast bits. Ignore common, uninformative patches."""
    # Sum 4x4 luma samples using two passes with byte-wise sums.
    horizontal = sum(packed(grid[i::4], _QUARTER) for i in range(4))
    rows = horizontal.to_bytes(len(grid) // 4, "little")
    cols = WIDTH // 16
    sums = sum(packed(b"".join(rows[j:j + cols] for j in range(i * cols, len(rows), 4 * cols)),
                      _QUARTER) for i in range(4))
    cells = sums.to_bytes(len(grid) // 16, "little")
    median = sorted(cells)[len(cells) // 2]
    for polarity, threshold in enumerate((max(16, median - 20), min(239, median + 20))):
        bits = bytes(v > threshold for v in cells)
        for k in range(12):
            part = bits[k::12]
            if 0 < sum(part) < len(part):
                yield 12 * polarity + k, part


def nominal_steps(capture, region):
    return [int(t + 0.5) for t in capture.timing(region)]


def modes(votes, limit=3):
    """Select separate diagonal bands, giving near misses partial votes."""
    mass = Counter()
    for offset, weight in votes.items():
        for delta in (-1, 0, 1):
            mass[offset + delta] += (1 if delta else 2) * weight
    peaks = []
    for shift in sorted(mass, key=lambda d: (-mass[d], abs(d), d)):
        if not any(abs(shift - prev) <= 2 * BAND for prev in peaks):
            peaks.append(shift)
            if len(peaks) == limit:
                break
    return peaks


class Index:
    def __init__(self, reference, view, progress=0, smooth=False):
        self.smooth = smooth
        if smooth:
            # Require every pixel in a cell to be visible. Masked HUD
            # values must not leak into a neighbouring sample.
            averages = area(int.from_bytes(view.mask, "little") * 255)
            visible = bytes(v == 255 for v in averages)
        else:
            visible = sample_grid(view.mask, 1)
        self.mask = int.from_bytes(visible, "little") * 255
        self.pixels = sum(visible)
        if not self.pixels:
            raise ValueError("scan alignment needs a visible 4x4 cell")
        self.frames = []
        self.postings = defaultdict(list)
        prev = None
        for i in range(len(reference.index)):
            grid = self.grid(reference.picture(i))
            if grid != prev:
                for tag in tags(grid):
                    if len(self.postings[tag]) <= 192:
                        self.postings[tag].append(i)
                prev = grid
                low = packed(grid, _LOW)
            self.frames.append(low)
            if progress and (i + 1) % progress == 0:
                print(f"sentar indexed {i+1}/{len(reference.index)} reference pictures", file=sys.stderr)

    def grid(self, rgb):
        return sample(rgb, self.mask, self.pixels, self.smooth)

    def vote(self, grid, step, votes):
        """Look up a few plausible rows without comparing every pair of pictures."""
        hits = Counter()
        for key in tags(grid):
            rows = self.postings.get(key, ())
            if len(rows) <= 192:
                hits.update(rows)
        high = packed(grid, _HIGH)
        scores = sorted((loss(high, self.frames[i], len(grid)), i)
                        for i, _ in hits.most_common(64))
        for score, index in scores[:5]:
            if score <= scores[0][0] + self.pixels and score <= 14 * self.pixels:
                votes[index - step] += 1

    def bands(self, capture, steps):
        """Each block can have its own clock offset. Neighbours help during fades."""
        blocks = []
        for start in range(0, len(steps), BLOCK):
            votes = Counter()
            for i in range(start, min(start + BLOCK, len(steps)), STRIDE):
                self.vote(self.grid(capture.picture(i)), steps[i], votes)
            blocks.append(modes(votes))
        # Carry the last offset across empty blocks, in both directions.
        nearby = [list(offsets) for offsets in blocks]
        for direction in (range(len(blocks)), range(len(blocks) - 1, -1, -1)):
            previous = 0
            for i in direction:
                nearby[i].append(previous)
                if blocks[i]:
                    previous = blocks[i][0]
        # Some encoders write exactly 60 or 30 Hz for a native frame stream.
        # Keep the integer cadence hypothesis through long stationary scenes.
        cadence = round(steps[-1] / max(1, len(steps) - 1))
        for i, offsets in enumerate(nearby):
            at = i * BLOCK
            offsets.extend([0, cadence * at - steps[at]])
        return [sorted({k + j for k in offsets for j in range(-BAND, BAND + 1)})
                for offsets in nearby]

    def path(self, capture, steps, progress=0):
        """Banded dynamic programming with a paid restart after an edit."""
        bands = self.bands(capture, steps)
        previous = {}
        links = []
        for i, step in enumerate(steps):
            grid = self.grid(capture.picture(i))
            high = packed(grid, _HIGH)
            advance = step - steps[i - 1] if i else 0
            costs = {}
            for offset in bands[i // BLOCK]:
                j = step + offset
                if 0 <= j < len(self.frames):
                    delta = (high - self.frames[j]).to_bytes(len(grid), "little")
                    costs[j] = sum(delta.translate(_COST)) * 2 / self.pixels
            previous, link = advance_path(previous, costs, advance)
            links.append(link)
            if progress and (i + 1) % progress == 0:
                print(f"sentar aligned {i+1}/{len(steps)} pictures", file=sys.stderr)
        j = min(previous, key=previous.get)
        path = []
        for link in reversed(links):
            path.append(j)
            j = link[j]
        return path[::-1]


def advance_path(previous, costs, advance):
    """A None row leaves an observation outside the reference instead of pinning it to an endpoint."""
    if not previous:
        return {**costs, None: 26.0}, dict.fromkeys([*costs, None])
    best = min(previous, key=previous.get)
    base = previous[best]
    current, links = {}, {}
    for j, cost in costs.items():
        price, src = base + CUT, best
        for delta in (0, -1, 1, -2, 2):
            k = j - advance - delta
            if k <= j and k in previous:
                trial = previous[k] + abs(delta) * SLIP
                if trial < price:
                    price, src = trial, k
        current[j] = price - base + cost
        links[j] = src
    stay = previous[None] <= base + CUT
    current[None] = 26.0 + (previous[None] - base if stay else CUT)
    links[None] = None if stay else best
    return current, links


def steady_path(path, steps, length):
    """Estimate one clock offset for a simultaneous or uninterrupted recording."""
    votes = Counter(j - step for j, step in zip(path, steps) if j is not None)
    if not votes:
        return path, None
    offset = modes(votes, 1)[0]
    fixed = [t + offset if 0 <= t + offset < length else None for t in steps]
    return fixed, dict(reference_offset=offset, within_one=sum(votes[k] for k in range(offset - 1, offset + 2)),
                       aligned=sum(votes.values()))


def refine_path(capture, reference, path, steps, view, shift, band=BAND):
    """Resolve nearby rows after registration, using staggered RGB samples to avoid grid aliasing."""
    @lru_cache(maxsize=12)
    def rendered(j):
        return packed(view.extract(reference.picture(j))[::11], _LOW)

    result = [None] * len(path)
    links, previous = [], {}
    for i, position in enumerate(path):
        if position is not None:
            observed = view.extract(capture.picture(i), *shift)[::11]
            high = packed(observed, _HIGH)
            scores = {}
            for j in range(max(0, position - band), min(len(reference.index), position + band + 1)):
                scores[j] = 2 * loss(high, rendered(j), len(observed)) / len(observed)
            baseline = min(scores.values())
            costs = {j: score - baseline for j, score in scores.items()}
            previous, link = advance_path(previous, costs, steps[i] - steps[i - 1] if i else 0)
            links.append((i, link))
        if previous and (position is None or i == len(path) - 1):
            j = min(previous, key=previous.get)
            for k, link in reversed(links):
                result[k] = j
                j = link[j]
            links, previous = [], {}
    return result
