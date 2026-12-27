"""Transfer two verified visual transitions between replays without borrowing timestamps."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
import hashlib
import json
import re

from .calibrate import Registered
from .capture import HEIGHT, WIDTH
from .onset import area, candidates, prior, signature
from .record import integers, positions


def template(path):
    """Use only the rectangles and post-transition digests. The source movie may differ."""
    content = path.read_bytes()
    try:
        audit = json.loads(content)["cue_audit"]
        edges = [audit[k] for k in ("start", "end")]
        boxes = [edge["box"] for edge in edges]
        hashes = [edge["after_rgb_sha256"] for edge in edges]
        if any(not integers(box, 4) for box in boxes):
            raise ValueError("each cue template needs a valid box")
        if any(not re.fullmatch(r"[0-9a-f]{64}", x) for x in hashes):
            raise ValueError("each cue template needs an RGB digest")
        return boxes, hashes, hashlib.sha256(content).hexdigest()
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError("--cues-from needs a check saved with two uniquely matched --cues") from exc


def ordered(starts, ends):
    """Retain up to two witnesses, in order on both timelines."""
    pairs, first = [], []
    starts = sorted(starts)
    i = 0
    for row, frame in sorted(ends):
        while i < len(starts) and starts[i][0] < row:
            # Among all earlier rows only the two earliest pictures are
            # needed to decide whether there is more than one pair.
            first = sorted(first + [starts[i]], key=lambda v: v[1])[:2]
            i += 1
        for start in first:
            if start[1] < frame:
                pairs.append([start, (row, frame)])
                if len(pairs) == 2:
                    return pairs
    return pairs


def confirm(view, row, previous, current, rows, capture, opts, data):
    """Require both pictures to pass in this recording, including rejection in reverse."""
    targets = [(row - 1, view.project(previous)), (row, view.project(current))]
    start = bisect_left(rows, row - opts.cue_window)
    stop = bisect_right(rows, row + opts.cue_window)
    for index in range(start, stop):
        if index or opts.skip:
            left = prior(capture, index, opts, data)
            if candidates(view, targets, left, capture.picture(index)):
                yield row, opts.skip + index


def offsets(box, opts):
    """Search the rendered screen, independently of any camera registration."""
    x, y, w, h = box
    mx, my = opts.shift, opts.shift + opts.overscan
    radius = getattr(opts, "cue_shift", 0)
    steps = range(-radius, radius + 1)
    valid = [(i, j) for i in steps for j in steps if mx <= x + i and x + i + w <= WIDTH - mx
             and my <= y + j and y + j + h <= HEIGHT - my]
    return sorted(valid, key=lambda d: (abs(d[0]) + abs(d[1]), d))


def translated(box, shift):
    x, y, w, h = box
    return [x + shift[0], y + shift[1], w, h]


def locate(source, reference, opts, data):
    """Search by the first appearance of a patch in the independently replayed target."""
    capture = Registered(source, data["offsets"]) if data["offsets"] else source
    views = [area(opts, box) for box in opts.cues]
    rows = [r for _, r in positions(data)]
    start, end = max(1, rows[0] - opts.cue_window), min(data["movie_frames"], rows[-1] + opts.cue_window + 1)
    previous = reference.picture(start - 1)
    search = [offsets(box, opts) for box in opts.cues]
    last = [any(signature(view, previous, *s) == opts.cue_hashes[k] for s in search[k])
            for k, view in enumerate(views)]
    occurrences = [0, 0]
    verified = [{}, {}]
    for row in range(start, end):
        current = reference.picture(row)
        for k, view in enumerate(views):
            hits = [s for s in search[k] if signature(view, current, *s) == opts.cue_hashes[k]]
            if hits and not last[k]:
                occurrences[k] += 1
                for shift in hits:
                    region = area(opts, translated(opts.cues[k], shift)) if any(shift) else view
                    for pair in confirm(region, row, previous, current, rows, capture, opts, data):
                        verified[k].setdefault(pair, shift)
            last[k] = bool(hits)
        previous = current
    pairs = ordered(*verified)
    status = ("no_match", "unique", "ambiguous")[len(pairs)]
    marks = [frame for _, frame in pairs[0]] if len(pairs) == 1 else []
    shifts = [list(table[pair]) for table, pair in zip(verified, pairs[0])] if marks else []
    return dict(status=status, marks=marks, source_sha256=opts.cue_source,
                shift_limit=getattr(opts, "cue_shift", 0), shifts=shifts,
                boxes=opts.cues, after_rgb_sha256=opts.cue_hashes, radius=opts.cue_window,
                appearances=occurrences, confirmed=list(map(len, verified)), examples=pairs)


def describe(result):
    start, end = result["appearances"]
    a, b = result["confirmed"]
    summary = (f"Found {start} start and {end} finish patch appearances in the replay. "
               f"Confirmed {a} and {b} transitions in the video.")
    if result["marks"]:
        detail = " Selected video pictures " + " and ".join(map(str, result["marks"])) + "."
        if result["shift_limit"]:
            detail += f" Replay rectangle offsets {result['shifts']}."
        return summary + detail
    detail = "Multiple ordered pairs." if result["status"] == "ambiguous" else "No ordered pair."
    return summary + " " + detail + " No times selected."
