"""Compare simultaneous counter changes with disappearing objects in a stationary scene."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import tempfile

from .capture import Capture, decode, digest
from .display import rectangle
from .vision import luma

# Sensitivity check in increasing order of strictness. A changed pixel
# must meet the luma delta, and every counter needs enough such pixels.
LIMITS = ((80, 4), (96, 5), (112, 6))


def pixels(box):
    x, y, w, h = box
    return [row * 256 + col for row in range(y, y + h) for col in range(x, x + w)]


def layout(config, overscan):
    if not isinstance(config, dict) or set(config) != {"sites", "counters", "guard"}:
        raise ValueError("a tally layout needs sites, counters and guard")
    used = set()
    for key, minimum in (("sites", 1), ("counters", 2), ("guard", 1)):
        boxes = config[key] if key != "guard" else [config[key]]
        if not isinstance(boxes, list) or len(boxes) < minimum:
            raise ValueError(f"expected at least {minimum} rectangles in {key}")
        for box in boxes:
            x, y, w, h = rectangle(box)
            if y < overscan or y + h > 240 - overscan:
                raise ValueError("tally rectangles must be inside the visible recording")
            if key != "sites" and w * h < LIMITS[-1][1]:
                raise ValueError("each counter and guard needs at least six pixels")
            points = pixels(box)
            if not used.isdisjoint(points):
                raise ValueError("tally rectangles must be disjoint")
            used.update(points)
    return config


def extract(rgb, box):
    x, y, w, h = box
    return b"".join(rgb[3 * (256 * j + x):3 * (256 * j + x + w)] for j in range(y, y + h))


def occupancy(images, sites):
    """Require four fifths of the endpoint pictures to support the same classification."""
    counts = [[0, 0] for _ in sites]
    n = 0
    for rgb in images:
        n += 1
        for box, count in zip(sites, counts):
            row = luma(extract(rgb, box))
            total = sum(row)
            count[0] += total <= 8 * len(row)
            count[1] += total >= 24 * len(row)
    result = []
    for dark, lit in counts:
        state = "unknown"
        if dark * 5 >= n * 4:
            state = "empty"
        elif lit * 5 >= n * 4:
            state = "occupied"
        result.append(dict(state=state, dark=dark, lit=lit))
    return result


def endpoints(capture, sites, window):
    n = len(capture.index)
    if window < 2 or n <= 2 * window:
        raise ValueError("need two separate endpoint windows of at least two pictures and an interval between")
    start = occupancy((capture.picture(j) for j in range(window)), sites)
    end = occupancy((capture.picture(j) for j in range(n - window, n)), sites)
    removed = []
    issues = []
    for j, (left, right) in enumerate(zip(start, end)):
        pair = left["state"], right["state"]
        if "unknown" in pair:
            issues.append(f"Unclear endpoint at site {j + 1}.")
        if pair == ("empty", "occupied"):
            issues.append(f"New object at site {j + 1}.")
        if pair == ("occupied", "empty"):
            removed.append(j + 1)
    return dict(start=start, end=end, removed=removed, issues=issues, window=window)


def changes(a, b, delta):
    return sum(abs(x - y) >= delta for x, y in zip(a, b))


def measure(capture, boxes, skip, window):
    """Count coincident edges only. Do not assume one update for every pickup."""
    old, previous, guard = None, None, None
    events, issues = [], set()
    for i in range(len(capture.index)):
        rgb = capture.picture(i)
        now = [luma(extract(rgb, box)) for box in boxes["counters"]]
        fixed = luma(extract(rgb, boxes["guard"]))
        if not i:
            guard = fixed
        if any(max(x) - min(x) < 80 for x in [*now, fixed]):
            issues.add("A counter or guard loses contrast.")
        if changes(guard, fixed, 80) >= 4:
            issues.add("The guard changes. Check for cuts, movement or overlays.")
        if previous:
            counts = [[changes(a, b, limit) for a, b in zip(previous, now)] for limit, _ in LIMITS]
            passes = [min(row) >= size for row, (_, size) in zip(counts, LIMITS)]
            if passes[0]:
                events.append(dict(video_frame=skip + i, seconds=capture.time(i), counts=counts, passes=passes))
                if i < window or i > len(capture.index) - window:
                    issues.add("The counters change inside an endpoint window.")
                if old and all(changes(a, b, 80) < 4 for a, b in zip(old, now)):
                    issues.add("Both counters appear to flicker back to the previous reading.")
        old, previous = previous, now
    return events, sorted(issues)


def compare(capture, boxes, skip, window):
    ends = endpoints(capture, boxes["sites"], window)
    events, warnings = measure(capture, boxes, skip, window)
    issues = ends.pop("issues") + warnings
    counts = [sum(event["passes"][k] for event in events) for k in range(len(LIMITS))]
    removed = len(ends["removed"])
    if issues:
        status = "inconclusive"
    elif min(counts) > removed:
        status = "excess_updates"
    elif max(counts) > removed:
        status = "threshold_sensitive"
    else:
        status = "within_bound"
    return dict(tool="sentar", version=1, mode="tally", status=status, issues=issues,
                layout=boxes, endpoints=ends, events=events, limits=LIMITS, updates=counts,
                picture_count=len(capture.index), first=skip, last=skip + len(capture.index) - 1,
                scope="Assumes a fixed scene where each disappearance can cause at most one joint update, "
                      "with no other sources, flicker or changes in animation in the counter boxes. "
                      "Several pickups may share one update. This checks a visual pattern only.")


def describe(report):
    lo, mid, hi = report["updates"]
    total = len(report["endpoints"]["removed"])
    extra = " ".join(report["issues"])
    limits = "at all three settings" if lo == hi else f"({hi}–{lo} across settings)"
    return (f"{total} sites emptied. {mid} joint counter changes {limits}. "
            f"{report['status'].replace('_', ' ').capitalize()}. " + extra).strip()


def arguments(argv):
    from .cli import check_paths, check_recording, source_options
    parser = argparse.ArgumentParser(prog="sentar tally",
                                     description="Compare disappearing objects and counters in a stationary scene.")
    parser.add_argument("video")
    source_options(parser, "--")
    parser.set_defaults(send_rom=False, shift=0, ignore=[], progress=0)
    parser.add_argument("--layout", required=True, type=Path, help="JSON file of sites, counters and fixed guard")
    parser.add_argument("--window", type=int, default=12, help="pictures at each end used to classify objects")
    parser.add_argument("--review", type=Path, help="offline HTML with the sites and counter changes")
    parser.add_argument("-o", "--output", required=True, type=Path, help="new JSON report")
    opts = parser.parse_args(argv)
    check_recording(parser, opts)
    check_paths(parser, opts, [opts.output])
    return opts


def tally_main(argv):
    opts = arguments(argv)
    boxes = layout(json.loads(opts.layout.read_bytes()), opts.overscan)
    with tempfile.TemporaryFile() as scratch:
        capture = Capture(scratch)
        decode(capture, opts)
        report = compare(capture, boxes, opts.skip, opts.window)
        settings = {k: getattr(opts, k) for k in ("fps", "skip", "frames", "crop", "corners",
                                                   "scale_filter", "overscan", "raw")}
        report.update(video_sha256=digest(opts.video), capture_sha256=capture.signature.hexdigest(),
                      settings=settings)
        if opts.review:
            from .tally_review import page
            with opts.review.open("x", encoding="utf-8") as out:
                out.write(page(report, capture))
        with opts.output.open("x", encoding="utf-8") as out:
            json.dump(report, out, allow_nan=False, indent=2)
            out.write("\n")
    print(describe(report))
    print(report["scope"])
    return 1 if report["issues"] or report["status"] == "threshold_sensitive" else 0
