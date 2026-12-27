"""Find marked visual transitions in another recording without assuming the same pace."""
from __future__ import annotations

import argparse
from copy import copy
from functools import lru_cache
import json
from pathlib import Path
import sys

from .capture import HEIGHT, WIDTH
from .cli import check_paths, check_recording, coordinates, recording_options
from .scan import recording
from .timing import measure
from .vision import View, population


def arguments(argv):
    parser = argparse.ArgumentParser(
        prog="sentar splits", description="Transfer visible event onsets between recordings.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    recording_options(parser, comparison=True)
    parser.add_argument("--mark", type=coordinates, required=True, action="append", metavar="FRAME,X,Y,W,H",
                        help="first reference picture showing a change, and the NES rectangle to watch")
    parser.add_argument("--min-change", type=float, default=0.35, help="minimum directed transition (0, 1]")
    parser.add_argument("--map", dest="mapping", type=Path,
                        help="also measure the interval using this recording's verified extraction report")
    parser.add_argument("-o", "--output", required=True, type=Path, help="new JSON report")
    parser.set_defaults(exhaustive=None, backtrack=None, outliers=0, progress=2000)
    opts = parser.parse_args(argv)
    check_recording(parser, opts)
    ref = copy(opts)
    for key, value in vars(opts).items():
        if key.startswith("ref_"):
            setattr(ref, key[4:], value)
    check_recording(parser, ref)
    opts.ref = ref
    prior = ref.skip
    for item in opts.mark:
        if len(item) != 5 or item[0] <= prior:
            parser.error("use --mark FRAME,X,Y,W,H in increasing order after the first reference picture")
        prior, x, y, w, h = item
        if min(x, y) < 0 or min(w, h) < 1 or x + w > WIDTH or y + h > HEIGHT:
            parser.error("each --mark rectangle must lie within 256x240")
    if ref.frames and ref.frames + ref.skip <= prior:
        parser.error("--ref-frames must include the last mark")
    ref.frames = prior - ref.skip + 1
    if not 0 < opts.min_change <= 1:
        parser.error("--min-change must be in (0, 1]")
    if opts.mapping and len(opts.mark) < 2:
        parser.error("--map needs at least two marks")
    if opts.output.suffix != ".json":
        parser.error("--output must end in .json")
    check_paths(parser, opts, [opts.output])
    return opts


def spaced(items, n):
    if len(items) <= n:
        return items
    return [items[(2 * j + 1) * len(items) // (2 * n)] for j in range(n)]


@lru_cache(maxsize=4096)
def preference(a, b):
    """Negative before the event, positive after. Clip each vote to its reference change."""
    return tuple(abs(p - a) - abs(p - b) for p in range(256))


def error(ref, source, points, offset):
    return sum(min(112, abs(ref[p] - source[p + offset])) for p in points) / max(len(points), 1)


def channels(pixels):
    return [3 * i + channel for i in pixels for channel in range(3)]


class Transition:
    """Use the most changed channel at each moving pixel, with context to reject cuts."""

    def __init__(self, mark, before, after, view):
        self.mark = mark
        self.before = before
        self.after = after
        frame, x, y, w, h = mark
        region = [v * WIDTH + u for v in range(y, y + h) for u in range(x, x + w) if view.mask[v * WIDTH + u]]
        moved = []
        for i in region:
            delta, channel = max((abs(after[p] - before[p]), p) for p in range(3 * i, 3 * i + 3))
            if delta >= 48:
                moved.append(channel)
        if len(moved) < 4:
            raise ValueError(f"too little visible change at reference picture {frame}")
        sample = spaced(moved, 64)
        self.points = [(p, preference(before[p], after[p])) for p in sample]
        self.strength = sum(abs(after[p] - before[p]) for p in sample)
        self.region = channels(spaced(region, 96))
        self.scene = channels([p for p in range(0, WIDTH * HEIGHT, 127) if view.mask[p]])
        self.edges = view.edges
        self.layouts = [self.edges.neighborhood(self.edges.describe(image)) for image in (before, after)]
        self.shifts = [(s, 3 * (s[0] + WIDTH * s[1])) for s in view.shifts]
        self.prior = [0] * len(self.shifts)
        self.choices = []

    def consider(self, previous, image, frame, threshold):
        best = None
        for j, (shift, offset) in enumerate(self.shifts):
            now = sum(table[image[p + offset]] for p, table in self.points)
            last, self.prior[j] = self.prior[j], now
            change = (now - last) / (2 * self.strength)
            if previous is None or change < threshold or last > 0 or now < 0:
                continue
            local = (error(self.before, previous, self.region, offset) +
                     error(self.after, image, self.region, offset)) / 2
            scene = (error(self.before, previous, self.scene, offset) +
                     error(self.after, image, self.scene, offset)) / 2
            score = round(change - local / 240 - scene / 250, 6)
            if score > 0 and (best is None or score > best["score"]):
                best = dict(video_frame=frame, shift=list(shift), score=score, change=round(change, 6),
                            local_error=round(local, 5), scene_error=round(scene, 5))
        if best:
            # A cut to black can mimic a small sprite disappearing. Check
            # whether the surrounding structures survive on both sides.
            distances = []
            for layout, rgb in zip(self.layouts, (previous, image)):
                other = self.edges.neighborhood(self.edges.describe(rgb), *best["shift"])
                total = population(layout[0]) + population(other[0])
                distances.append(self.edges.distance(layout, other) / max(1024, total))
            best["layout_error"] = round(sum(distances) / 2, 6)
            best["score"] = round(best["score"] - 0.8 * best["layout_error"], 6)
            if best["score"] > 0:
                self.choices.append(best)


def chains(sets):
    """Top two distinct increasing assignments. Only order matters, not elapsed time."""
    previous = [(-1, [(0.0, ())])]
    for rows in sets:
        following = []
        leaders = []
        cursor = 0
        for row in rows:
            while cursor < len(previous) and previous[cursor][0] < row["video_frame"]:
                leaders.extend(previous[cursor][1])
                leaders = sorted(leaders, key=lambda p: -p[0])[:2]
                cursor += 1
            if leaders:
                following.append((row["video_frame"],
                                  [(value + row["score"], path + (row,)) for value, path in leaders]))
        previous = following
    return sorted((p for _, items in previous for p in items), key=lambda p: -p[0])[:2]


def point(capture, skip, frame):
    i = frame - skip
    stamp = capture.time(i)
    window = [capture.time(i - 1), stamp] if stamp is not None else None
    return dict(video_frame=frame, seconds=stamp, window_seconds=window)


def elapsed(a, b):
    """Each mark is assumed to be the first picture after that event."""
    result = dict(pictures=b["video_frame"] - a["video_frame"], seconds=None, range_seconds=None)
    if a["seconds"] is not None and b["seconds"] is not None:
        result["seconds"] = round(b["seconds"] - a["seconds"], 9)
        result["range_seconds"] = [round(b["window_seconds"][0] - a["seconds"], 9),
                                   round(b["seconds"] - a["window_seconds"][0], 9)]
    return result


def find_marks(options, reference, capture):
    view_options = copy(options)
    view_options.overscan = max(options.overscan, options.ref.overscan)
    view_options.metric = "edges"
    view = View(view_options)
    ref_skip = options.ref.skip
    marks = []
    for item in options.mark:
        i = item[0] - ref_skip
        marks.append(Transition(item, reference.picture(i - 1), reference.picture(i), view))
    prior = None
    for i in range(len(capture.index)):
        picture = capture.picture(i)
        if i and capture.index[i][0] < capture.index[i - 1][0]:
            raise ValueError("backwards timestamps, specify --fps")
        for mark in marks:
            mark.consider(prior, picture, options.skip + i, options.min_change)
        prior = picture
        if options.progress and (i + 1) % options.progress == 0:
            print(f"sentar tested {i+1}/{len(capture.index)} pictures", file=sys.stderr)
    paths = chains([m.choices for m in marks])
    status = "no_match"
    margin = None
    if paths:
        margin = round(paths[0][0] - paths[1][0], 6) if len(paths) > 1 else None
        status = "ambiguous" if margin is not None and margin <= 0.05 else "aligned"
    results = []
    for j, mark in enumerate(marks):
        top = sorted(mark.choices, key=lambda r: -r["score"])[:8]
        selected = paths[0][1][j] if paths else None
        for row in top + ([selected] if selected else []):
            row.update(point(capture, options.skip, row["video_frame"]))
        results.append(dict(reference=point(reference, ref_skip, mark.mark[0]), box=mark.mark[1:],
                            candidates=len(mark.choices), alternatives=top, selected=selected))
    return dict(status=status, marks=results, margin=margin,
                runner_up=[row["video_frame"] for row in paths[1][1]] if len(paths) > 1 else None)


def summarize(result):
    print(f"Event transfer {result['status']}.")
    for item in result["marks"]:
        row = item["selected"]
        label = f"Reference {item['reference']['video_frame']}"
        if row is None:
            print(f"{label} has {item['candidates']} candidates.")
            continue
        stamp = "" if row["seconds"] is None else f" at {row['seconds']:.6f} s"
        print(f"{label} ↔ video {row['video_frame']}{stamp}, {item['candidates']} candidates.")
    if "elapsed" in result:
        duration = result["elapsed"]["recording"]
        if duration["seconds"] is not None:
            lo, hi = duration["range_seconds"]
            print(f"Between marks, {duration['seconds']:.6f} s on the recording clock "
                  f"({lo:.6f}–{hi:.6f} s allowing for sampling).")
    if "timing" in result:
        print(f"Mapped replay time {result['timing']['elapsed']}.")


def splits_main(argv):
    opts = arguments(argv)
    with recording(opts.ref) as (source, reference), recording(opts) as (target, capture):
        result = find_marks(opts, reference, capture)
        result.update(tool="sentar", version=1, mode="splits", reference=source, recording=target,
                      shift=opts.shift, ignore=opts.ignore, min_change=opts.min_change,
                      scope="Visual transition candidates in chronological order. Verify each onset and its "
                            "preceding picture. Sampling windows assume the first visible change was selected.")
        marks = result["marks"]
        if result["status"] == "aligned" and len(marks) > 1:
            a, b = marks[0], marks[-1]
            result["elapsed"] = dict(reference=elapsed(a["reference"], b["reference"]),
                                     recording=elapsed(a["selected"], b["selected"]))
            if opts.mapping:
                report = json.loads(opts.mapping.read_text(encoding="utf-8"))
                if not isinstance(report, dict) or report.get("video_sha256") != target["video_sha256"]:
                    raise ValueError("--map needs an extraction from the same recording")
                result["timing"] = measure(report, a["selected"]["video_frame"], b["selected"]["video_frame"])
        if opts.review:
            from .split_review import page
            review = page(result, reference, capture)
    with opts.output.open("x", encoding="utf-8") as f:
        json.dump(result, f, allow_nan=False, indent=2)
        f.write("\n")
    if opts.review:
        with opts.review.open("x", encoding="utf-8") as f:
            f.write(review)
    summarize(result)
    return 0 if result["status"] == "aligned" else 1
