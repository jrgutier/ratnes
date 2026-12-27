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
    radius = getattr(opts, "cue_shift", None) or 0
    steps = range(-radius, radius + 1)
    valid = [(i, j) for i in steps for j in steps if mx <= x + i and x + i + w <= WIDTH - mx
             and my <= y + j and y + j + h <= HEIGHT - my]
    return sorted(valid, key=lambda d: (abs(d[0]) + abs(d[1]), d))


def translated(box, shift):
    x, y, w, h = box
    return [x + shift[0], y + shift[1], w, h]


class Finish:
    """Stop tracking on entry into a known replay patch. Timing is checked separately."""

    def __init__(self, opts):
        self.box = opts.through["box"]
        self.digest = opts.through["after_rgb_sha256"]
        self.view = area(opts, self.box)
        self.offsets = offsets(self.box, opts)
        self.opts = opts

    def entered(self, matcher, raw, indices):
        """Require a new appearance in the video, even if the patch was masked."""
        if not indices or not indices[-1]:
            return None
        rgb = matcher.renderer.rgb(raw)
        for shift in self.offsets:
            if signature(self.view, rgb, *shift) != self.digest:
                continue
            box = translated(self.box, shift)
            region = area(self.opts, box) if any(shift) else self.view
            after = region.project(rgb)
            for index in indices:
                if not index:
                    continue
                previous, current = matcher.observe(index - 1).rgb, matcher.observe(index).rgb
                for dx, dy in region.shifts:
                    if (region.tiles_fit(after, region.project(current, dx, dy))
                            and not region.tiles_fit(after, region.project(previous, dx, dy))):
                        return dict(video_frame=index + self.opts.skip, box=box, shift=list(shift),
                                    registration=[dx, dy])
        return None


class Locator:
    """Check both edges as replay runs, retaining only the previous rendered picture."""

    def __init__(self, source, rows, opts, data):
        self.capture = Registered(source, data["offsets"]) if data["offsets"] else source
        self.rows, self.opts, self.data = rows, opts, data
        self.views = [area(opts, box) for box in opts.cues]
        self.search = [offsets(box, opts) for box in opts.cues]
        self.last = [False, False]
        self.previous = None
        self.occurrences = [0, 0]
        self.verified = [{}, {}]
        self.patches = [None, None]

    def consider(self, row, current):
        for k, view in enumerate(self.views):
            hits = [s for s in self.search[k] if signature(view, current, *s) == self.opts.cue_hashes[k]]
            if hits and not self.last[k] and self.previous is not None:
                self.occurrences[k] += 1
                for shift in hits:
                    region = area(self.opts, translated(self.opts.cues[k], shift)) if any(shift) else view
                    for pair in confirm(region, row, self.previous, current, self.rows,
                                        self.capture, self.opts, self.data):
                        if not self.verified[k] and self.opts.review:
                            self.patches[k] = (region, self.previous, current)
                        self.verified[k].setdefault(pair, shift)
            self.last[k] = bool(hits)
        self.previous = current

    def result(self):
        opts = self.opts
        pairs = ordered(*self.verified)
        status = ("no_match", "unique", "ambiguous")[len(pairs)]
        marks = [frame for _, frame in pairs[0]] if len(pairs) == 1 else []
        shifts = [list(table[pair]) for table, pair in zip(self.verified, pairs[0])] if marks else []
        return dict(status=status, marks=marks, source_sha256=opts.cue_source,
                    shift_limit=getattr(opts, "cue_shift", None) or 0, shifts=shifts,
                    boxes=opts.cues, after_rgb_sha256=opts.cue_hashes, radius=opts.cue_window,
                    appearances=self.occurrences, confirmed=list(map(len, self.verified)), examples=pairs)

    def aligned(self, stop):
        """Use automatic marks only if both exact row assignments agree with tracking."""
        result = self.result()
        if not result["marks"]:
            result["aligned"] = False
            return result
        first, last = result["examples"][0]
        result["aligned"] = (last == (stop["movie_frame"], stop["video_frame"])
                             and all(self.rows[frame - self.opts.skip] == row for row, frame in (first, last)))
        return result

    def preview(self):
        """Keep only two image pairs for an unambiguous, aligned review."""
        from .review import png
        result = []
        for k, (view, previous, current) in enumerate(self.patches):
            row, frame = next(iter(self.verified[k]))
            targets = [(row - 1, view.project(previous)), (row, view.project(current))]
            index = frame - self.opts.skip
            left = prior(self.capture, index, self.opts, self.data)
            right = self.capture.picture(index)
            shift = candidates(view, targets, left, right)[row]
            box = translated(self.opts.cues[k], self.verified[k][row, frame])
            result.append(dict(box=box, observed=[png(view.extract(im, *shift), *box[2:]) for im in (left, right)],
                               replay=[png(view.extract(im), *box[2:]) for im in (previous, current)]))
        return result


def locate(source, reference, opts, data):
    """Search by the first appearance of a patch in the independently replayed target."""
    rows = [r for _, r in positions(data)]
    start, end = max(1, rows[0] - opts.cue_window), min(data["movie_frames"], rows[-1] + opts.cue_window + 1)
    cues = Locator(source, rows, opts, data)
    for row in range(start - 1, end):
        cues.consider(row, reference.picture(row))
    return cues.result()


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
