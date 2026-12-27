"""Find a rectangular gameplay screen using a large change in the known opening."""
from __future__ import annotations

from copy import copy
import io
from pathlib import Path
import subprocess
import tempfile

from .capture import Capture, HEIGHT, WIDTH, decode
from .vision import _HIGH, _LOW, loss, packed

# The difference of the packed half-intensity values is biased by 128.
_CHANGED = bytes(abs(v - 128) > 26 for v in range(256))


def changes(before, after):
    """One flag per pixel. Limit the size of temporary integers on high resolution video."""
    result = bytearray()
    step = WIDTH * HEIGHT * 3
    for k in range(0, len(before), step):
        a, b = before[k:k + step], after[k:k + step]
        delta = packed(a, _HIGH) - packed(b, _LOW)
        flags = delta.to_bytes(len(a), "little").translate(_CHANGED)
        channels = [int.from_bytes(flags[i::3], "little") for i in range(3)]
        result.extend((channels[0] | channels[1] | channels[2]).to_bytes(len(a) // 3, "little"))
    return result


def longest(profile):
    """Find the strongest contiguous run, ignoring isolated gaps and distant activity."""
    floor = max(1, max(profile) * 0.45)
    best = start = end = 0
    left = right = 0
    for i, score in enumerate(profile):
        if score < floor:
            continue
        if not end or i > end + 2:
            start = i
        end = i + 1
        if end - start > best:
            left, right, best = start, end, end - start
    return left, right


def bounds(mask, width, height):
    if mask.count(1) < width * height // 24:
        return None
    x0, x1 = longest([mask[x::width].count(1) for x in range(width)])
    if x1 - x0 < width / 6:
        return None
    y0, y1 = longest([mask[k + x0:k + x1].count(1) for k in range(0, len(mask), width)])
    if y1 - y0 < height / 6:
        return None
    # A second column pass discards simultaneous changes above or below the game.
    x0, x1 = longest([mask[y0 * width + x:y1 * width:width].count(1) for x in range(width)])
    if x1 - x0 < width / 6:
        return None
    return x0, y0, x1, y1


def transform(rect, model, width, height, trim):
    """Extrapolate to the game borders if the reference change stops short of them."""
    x, y, r, b = rect
    x0, y0, x1, y1 = model
    dx = (r - x) / (x1 - x0)
    dy = (b - y) / (y1 - y0)
    left, top = round(x - x0 * dx), round(y - y0 * dy)
    right, bottom = round(r + (WIDTH - x1) * dx), round(b + (HEIGHT - 2 * trim - y1) * dy)
    if min(left / width, top / height, 1 - right / width, 1 - bottom / height) < -0.04:
        return None
    left, top = max(0, left), max(0, top)
    return left, top, min(right, width) - left, min(bottom, height) - top


class Transition:
    def __init__(self, before, after, view, trim):
        self.trim = trim
        height = HEIGHT - trim * 2
        mask = changes(before, after)[trim * WIDTH:(HEIGHT - trim) * WIDTH]
        self.model = bounds(mask, WIDTH, height)
        if not self.model or mask.count(1) < WIDTH * height / 4:
            raise ValueError("--crop sync needs a large opening transition, set --anchor or use a fixed crop")
        self.points = [(x, y) for y in range(trim + 2, HEIGHT - trim, 5) for x in range(2, WIDTH, 5)
                       if view.mask[y * WIDTH + x]]
        if not self.points:
            raise ValueError("no visible samples for --crop sync")
        self.before = self.extract(before, (0, 0, WIDTH, height))
        self.after = self.extract(after, (0, 0, WIDTH, height))

    def extract(self, image, rect):
        x, y, w, h = rect
        height = HEIGHT - 2 * self.trim
        centers = (3 * ((y + int((j + 0.5 - self.trim) * h / height)) * WIDTH
                        + x + int((i + 0.5) * w / WIDTH)) for i, j in self.points)
        return b"".join(image[k:k + 3] for k in centers)

    def candidate(self, before, after):
        rect = bounds(changes(before, after), WIDTH, HEIGHT)
        if rect is None:
            return None
        box = transform(rect, self.model, WIDTH, HEIGHT, self.trim)
        if box is None:
            return None
        a, b = self.extract(before, box), self.extract(after, box)
        n = len(a)
        def cost(left, right):
            return loss(packed(left, _HIGH), packed(right, _LOW), n)
        expected = cost(a, self.before) + cost(b, self.after)
        reverse = cost(a, self.after) + cost(b, self.before)
        strength = cost(self.before, self.after) * 2
        if not strength or reverse - expected < strength * 0.25:
            return None
        return round(expected / n, 5), box


def original_pair(video, start):
    """Ask FFmpeg for two full-resolution RGB frames, including any rotation it applies."""
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(Path(video).resolve()),
           "-map", "0:v:0", "-vf", f"trim=start_frame={start}", "-frames:v", "2",
           "-fps_mode", "passthrough", "-c:v", "ppm", "-f", "image2pipe", "pipe:1"]
    stream = io.BytesIO(subprocess.check_output(cmd))
    pictures = []
    dimensions = None
    for _ in range(2):
        if stream.readline() != b"P6\n":
            raise ValueError("could not read full-size pictures for --crop sync")
        width, height = map(int, stream.readline().split())
        if stream.readline() != b"255\n" or (dimensions and dimensions != (width, height)):
            raise ValueError("incompatible source pictures for --crop sync")
        dimensions = width, height
        image = stream.read(3 * width * height)
        if len(image) != 3 * width * height:
            raise ValueError("incomplete source picture for --crop sync")
        pictures.append(image)
    return width, height, pictures


def discover(source, reference, row, view):
    """Find a coarse change, then measure it on the source pixel grid before final decoding."""
    model = Transition(reference.picture(row - 1), reference.picture(row), view, source.overscan)
    whole = copy(source)
    whole.crop, whole.overscan = None, 0
    candidates = []
    with tempfile.TemporaryFile() as scratch:
        capture = Capture(scratch)
        decode(capture, whole)
        previous = capture.picture(0)
        for i in range(1, len(capture.index)):
            current = capture.picture(i)
            match = model.candidate(previous, current)
            if match:
                candidates.append((match[0], i + whole.skip, match[1]))
            previous = current
    if not candidates:
        raise ValueError("no screen found with --crop sync, try --anchor or a fixed crop")
    cost, frame, coarse = min(candidates)
    width, height, pictures = original_pair(whole.video, frame - 1)
    rect = bounds(changes(*pictures), width, height)
    box = transform(rect, model.model, width, height, source.overscan) if rect else None
    if not box or any(abs(a / n - b / m) > 0.05 for a, b, n, m in
                      zip(box, coarse, (width, height) * 2, (WIDTH, HEIGHT) * 2)):
        raise ValueError("inconsistent screen boundaries at two scales, use a fixed crop")
    return dict(crop=box, transition_video_frame=frame, transition_movie_frame=row,
                candidates=len(candidates), template_error=cost)
