"""Fit a second recording to the playfield alone, then look for horizontal seams."""
from __future__ import annotations

from copy import copy
from functools import lru_cache
from operator import itemgetter
from statistics import median
import sys
import tempfile

from . import smb_flash, smb_rooms, smb_seam, smb_vision
from .capture import Capture, decode, digest
from .vision import population

TABLES = [bytes(int(i > t) for i in range(256)) for t in (65, 138)]
RADIUS = 14


def grid(rgb):
    """Occupancy in 14 by 10 cells. Do not use the seam test band for retrieval."""
    values = []
    for y in range(64, 224, 16):
        for x in range(16, 240, 16):
            count = 0
            for j in range((y * 256 + x) * 3, ((y + 16) * 256 + x) * 3, 768 * 3):
                count += sum(max(rgb[k], rgb[k+1], rgb[k+2]) > 58 for k in range(j, j + 48, 9))
            values.append(count)
    return values


def candidates(source, other, starts, first, end, rate):
    n = end - first
    if n < 24:
        return
    samples = [4, min(13, n // 3), n // 4, n // 2, n * 3 // 4]
    seen = [grid(source.picture(first + k)) for k in samples]
    steps = [round(k * rate) for k in samples]
    for j in starts:
        if j < RADIUS + 1 or j + round(n * rate) + RADIUS + 1 >= len(other.index):
            continue
        probe = [grid(other.picture(j + k)) for k in steps]
        yield sum(abs(x - y) for a, b in zip(seen, probe) for x, y in zip(a, b)), j


def lookup(geometry=(1., 0., 1., 0.)):
    sx, tx, sy, ty = geometry
    cols = [round(sx * (x + .5) + tx - .5) for x in range(13, 243, 3)]
    rows = [round(sy * (y + .5) + ty - .5) for y in range(68, 220, 3)]
    # Exclude the display in both images, even after registration.
    if min(rows) < smb_seam.END or max(rows) >= 240 or min(cols) < 0 or max(cols) >= 256:
        return None
    ids = [(y * 256 + x) * 3 for y in rows for x in cols]
    return [itemgetter(*(a + k for a in ids)) for k in range(3)]


def features(data, tables):
    bands = [bytes(f(data)) for f in tables]
    result = []
    for table in TABLES:
        a, b, c = [int.from_bytes(band.translate(table), "little") for band in bands]
        result.append(a | b | c)
    return result


def distance(a, b):
    return sum(population(u ^ v) for u, v in zip(a, b))


def fit(target, other, count, rate):
    """Fit one rate and phase to every sixth picture. No retiming inside a room."""
    samples = []
    for t in range(6, count - 2, 6):
        a = target(t)
        k = round(t * rate)
        samples.append((t, k, [distance(a, other(k + b)) for b in range(-RADIUS, RADIUS + 1)]))

    def price(phase, speed):
        total = 0
        for t, k, costs in samples:
            i = round(phase + speed * t) - k + RADIUS
            if i < 0 or i >= len(costs):
                return float("inf")
            total += costs[i]
        return total

    _, _, _, phase, scale = min((price(b / 4, rate + k / 1000), abs(k), abs(b), b / 4, rate + k / 1000)
                                for b in range(-52, 53) for k in range(-14, 15))
    return phase, scale


def motion(target, other, offset, count, lag, left, right):
    """Overlap of signed pixel changes over 3 pictures, outside the clock-fit sample."""
    hits = expected = seen = 0
    for t in range(3, count):
        a, b = offset(t) + lag, offset(t - 3) + lag
        if t % 6 in (0, 3) or t in (4, 7) or not left <= b <= a < right:
            continue
        for x, y, p, q in zip(target(t), target(t - 3), other(a), other(b)):
            u, v = x ^ y, p ^ q
            hits += population(u & v & (x ^ q))
            seen += population(u)
            expected += population(v)
    if min(seen, expected) < 100:
        return None
    return round(2 * hits / (seen + expected), 5)


def match(source, other, first, start, count, rate):
    fit_at = min(count - 1, 4)
    geometry = smb_vision.geometry(source.picture(first + fit_at), other.picture(start + round(fit_at * rate)),
                                   top=68)
    a, b = lookup(geometry), lookup()
    if a is None:
        return None

    @lru_cache(maxsize=2048)
    def target(t):
        return features(source.picture(first + t), a)

    @lru_cache(maxsize=3072)
    def candidate(t):
        return features(other.picture(start + t), b)

    phase, scale = fit(target, candidate, count, rate)

    def offset(t):
        return round(phase + t * scale)

    if start + offset(0) < 0 or start + offset(count - 1) >= len(other.index):
        return None
    controls = {k: motion(target, candidate, offset, count, k, -start, len(other.index) - start)
                for k in (0, -9, -3, -1, 1, 3, 9)}
    return dict(start=start, phase=phase, scale=scale, geometry=geometry,
                motion=controls.pop(0), shifted=controls)


def frame(fit, t):
    return fit["start"] + round(fit["phase"] + fit["scale"] * t)


def cadence(capture):
    times = [v[0] for v in capture.index]
    gaps = [b - a for a, b in zip(times, times[1:]) if b > a]
    if not gaps:
        raise ValueError("source-run comparisons need timed video")
    return median(gaps)


def inspect(result, source, reference, other):
    recovery = result["recovery"]
    clock = recovery["status_clock"]
    starts = [end + 1 for _, end in smb_rooms.blanks(other)]
    rate = round(cadence(source) / cadence(other), 1)
    if not .4 <= rate <= 4:
        raise ValueError("unsupported frame rate ratio for comparison recording")
    skip = result["settings"]["skip"]
    trials = []
    for room in recovery["rooms"]:
        first = room["scene"]["first"]
        end = room["video_end"] - skip
        possible = sorted(candidates(source, other, starts, first, end, rate))
        trial = dict(room=room["name"], video_start=first + skip, video_end=end + skip,
                     candidates=possible[:3], status="inconclusive")
        trials.append(trial)
        if not possible or end - first < 24:
            continue
        fit_data = match(source, other, first, possible[0][1], end - first + 1, rate)
        if not fit_data:
            continue
        trial.update(fit_data, status="measured")
        for flash in recovery["flashes"]["rooms"]:
            if flash["room"] == trial["room"] and "start" in flash["source"]:
                start = frame(trial, flash["source"]["start"] - first - skip)
                trial["flashes"] = smb_flash.measure(other, start, frame(trial, end - first))
        if clock.get("masked"):
            pairs = [(i, result["pictures"][i]["nominal_step"] + clock["offset"], frame(trial, i - first))
                     for i in range(first, end + 1)]
            trial["seam"] = smb_seam.measure(source, reference, other, pairs, trial["geometry"], skip)
    return trials


def snapshots(result, source, reference, other, name, trials):
    """Preserve both entire source strips, never a synthetic splice."""
    from .review import png

    def strip(cap, i):
        return png(cap.picture(i)[:768 * 64], height=64)

    skip = result["settings"]["skip"]
    for trial in trials:
        seam = trial.get("seam", {})
        if seam.get("status") != "split_fits_better":
            continue
        hits = [s["video_frame"] for s in seam["samples"]]
        peak = max(seam["samples"], key=lambda r: min(r["upper"], r["lower"]))["video_frame"]
        targets = {v + delta for v in [*seam["peaks"], peak] for delta in range(-2, 3)}
        targets.update(hits[:18])
        for i in sorted(targets):
            if not trial["video_start"] <= i <= trial["video_end"]:
                continue
            j = result["pictures"][i - skip]["nominal_step"] + result["recovery"]["status_clock"]["offset"]
            if not 0 <= j < len(reference.index):
                continue
            k = frame(trial, i - trial["video_start"])
            yield dict(source=name, room=trial["room"], n=i, tas=j, other=k, cut=seam["cut"],
                       images=[strip(reference, j), strip(source, i - skip), strip(other, k)])


def compare(result, source, reference, options):
    reports, images = [], []
    for name, path, crop in options.compare_run:
        cfg = copy(options)
        cfg.video, cfg.crop = path, crop
        cfg.skip, cfg.frames, cfg.fps, cfg.overscan = 0, None, None, 0
        cfg.corners, cfg.raw, cfg.scale_filter = None, False, "area"
        if options.progress:
            print(f"sentar comparing gameplay with {name}", file=sys.stderr, flush=True)
        with tempfile.TemporaryFile() as scratch:
            other = Capture(scratch)
            decode(other, cfg)
            trials = inspect(result, source, reference, other)
            if options.review and len(images) < 96:
                for snap in snapshots(result, source, reference, other, name, trials):
                    images.append(snap)
                    if len(images) >= 96:
                        break
            reports.append(dict(name=name, sha256=digest(path), crop=crop, pictures=len(other.index), rooms=trials))
    return reports, images
