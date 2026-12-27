"""Check two visible transitions against adjacent movie rows after verifying the replay."""
from __future__ import annotations

from copy import copy
from fractions import Fraction
import hashlib
import tempfile

from tools.video.presets import region_fps
from .calibrate import Registered
from .capture import Capture, HEIGHT, WIDTH, decode
from .timing import timestamp
from .vision import View


def area(opts, box):
    """Explicitly select an inspection area, even inside a masked HUD."""
    if len(box) != 4:
        raise ValueError("each cue must be X,Y,W,H")
    x, y, w, h = box
    margin = opts.shift
    vmargin = opts.shift + opts.overscan
    if not (margin <= x < x + w <= WIDTH - margin and vmargin <= y < y + h <= HEIGHT - vmargin):
        raise ValueError("each cue must be inside the visible screen after overscan and shift margins")
    options = copy(opts)
    options.ignore = [(0, 0, WIDTH, y), (0, y + h, WIDTH, HEIGHT - y - h),
                      (0, y, x, h), (x + w, y, WIDTH - x - w, h)]
    return View(options)


def prior(capture, index, opts, data):
    """The selected game interval can start on the very first marked picture."""
    if index:
        return capture.picture(index - 1)
    if not opts.skip:
        raise ValueError("a cue needs a picture preceding the mark")
    neighbor = getattr(capture, "previous", None)
    if neighbor is not None:
        return neighbor
    options = copy(opts)
    options.frames = 1
    options.skip -= 1
    with tempfile.TemporaryFile() as scratch:
        previous = Capture(scratch)
        decode(previous, options)
        if data["offsets"]:
            previous = Registered(previous, data["offsets"])
        return previous.picture(0)


def candidates(view, rows, before, after):
    """The same registration must distinguish both sides and reject the reverse pairing."""
    matched = {}
    for dx, dy in view.shifts:
        earlier = view.project(before, dx, dy)
        later = view.project(after, dx, dy)
        was_before = False
        for row, pixels in rows:
            old = view.tiles_fit(pixels, earlier)
            new = view.tiles_fit(pixels, later)
            if was_before and new and not old:
                matched.setdefault(row, (dx, dy))
            was_before = old and not new
    return matched


def signature(view, rgb, dx=0, dy=0):
    """Identify the replay patch without including the game's pixels in a record."""
    return hashlib.sha256(view.extract(rgb, dx, dy)).hexdigest()


def transition(capture, reference, opts, data, point, box, gallery):
    view = area(opts, box)
    frame, row = point["video_frame"], point["movie_frame"]
    index = frame - opts.skip
    before = prior(capture, index, opts, data)
    after = capture.picture(index)
    low, high = max(1, row - opts.cue_window), min(data["movie_frames"] - 1, row + opts.cue_window)
    rows = [(i, view.project(reference.picture(i))) for i in range(low - 1, high + 1)]
    hits = candidates(view, rows, before, after)
    result = dict(box=list(box), video_frame=frame, movie_frame=row, window=[low, high],
                  rows=sorted(hits), shifts=[list(hits[j]) for j in sorted(hits)])
    if len(hits) == 1:
        result["after_rgb_sha256"] = signature(view, reference.picture(min(hits)))
    if gallery is not None:
        from .review import png
        shift = hits[min(hits)] if len(hits) == 1 else (0, 0)
        original = [png(view.extract(rgb, *shift), *box[2:]) for rgb in (before, after)]
        replay = []
        if len(hits) == 1:
            replay = [png(view.extract(reference.picture(j)), *box[2:]) for j in (min(hits) - 1, min(hits))]
        gallery.append(dict(observed=original, replay=replay))
    return result


def interval(start, end, region):
    """Do not turn multiple plausible edges into one preferred duration."""
    pairs = [(a, b) for a in start["rows"] for b in end["rows"] if a < b]
    if not pairs:
        return dict(status="unresolved", pairs=0)
    lengths = [b - a for a, b in pairs]
    result = dict(status="unique" if len(pairs) == 1 else "ambiguous",
                  pairs=len(pairs), range=[min(lengths), max(lengths)])
    if result["status"] == "unique":
        a, b = pairs[0]
        result.update(start_row=a, end_row=b, frames=b - a, elapsed=timestamp(Fraction(b - a) / region_fps(region)))
    return result


def result(start, end, radius, region):
    return dict(start=start, end=end, radius=radius, interval=interval(start, end, region),
                scope="Local comparison of the specified rectangles, including any masked pixels. "
                      "Assumes adjacent movie rows show the same transition as adjacent video pictures.")


def recorded(report, start, end):
    """Read a previous measurement only at its own marks. Recompute the interval."""
    audit = report["cue_audit"]
    radius = audit["radius"]
    if type(radius) is not int or not 1 <= radius <= 120:
        raise ValueError("invalid cue window")
    points = []
    for key, point in (("start", start), ("end", end)):
        ref = audit[key]
        if ref["video_frame"] != point["video_frame"]:
            return None
        row = point["movie_frame"]
        rows = ref["rows"]
        if (ref["movie_frame"] != row or not isinstance(rows, list) or len(rows) > 2 * radius + 1
                or any(type(j) is not int or j < 1 or abs(j - row) > radius or
                       j >= report["movie_frames"] for j in rows)
                or rows != sorted(set(rows))):
            raise ValueError("invalid cue rows")
        points.append(dict(video_frame=point["video_frame"], movie_frame=row, rows=rows))
    return result(points[0], points[1], radius, report["region"])


def check(capture, reference, opts, data, timing, gallery=None):
    first, last = (transition(capture, reference, opts, data, timing[key], box, gallery)
                   for key, box in zip(("start", "end"), opts.cues))
    return result(first, last, opts.cue_window, data["region"])


def describe(check):
    result = check["interval"]
    a, b = check["start"]["rows"], check["end"]["rows"]
    detail = f"Matching adjacent transitions within ±{check['radius']} rows. Start {a}, end {b}."
    if result["status"] == "unique":
        detail += f" Cue interval {result['frames']} frames ({result['elapsed']})."
    elif result["status"] == "ambiguous":
        lo, hi = result["range"]
        detail += f" {result['pairs']} ordered pairs span {lo}–{hi} frames."
    else:
        detail += " No ordered pair. Check for missing pictures, overlays or incorrect marks."
    return detail + "\n" + check["scope"]
