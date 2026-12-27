"""Relate two visible events to the replay clock without assuming every row was captured."""
from __future__ import annotations

import argparse
from fractions import Fraction
import json
import math
from pathlib import Path

from tools.video.presets import region_fps


def endpoint(pictures, position):
    picture = pictures[position]
    frame, row = picture["video_frame"], picture["movie_frame"]
    if type(row) is not int or row < 0:
        raise ValueError("invalid movie frame in the picture map")
    result = dict(video_frame=frame, movie_frame=row, row_window=None, seconds=picture["seconds"])
    if position == 0:
        result["warning"] = "no preceding observation"
        return result
    previous = pictures[position - 1]
    left = previous["movie_frame"]
    if (previous["video_frame"] != frame - 1 or type(left) is not int or
            left < 0 or left > row):
        raise ValueError("invalid preceding observation in picture map")
    result["previous_movie_frame"] = left
    if left == row:
        result["warning"] = "same movie row as the preceding picture"
    else:
        result["row_window"] = [left + 1, row]
    return result


def timestamp(seconds):
    """Round the rational time once, to milliseconds, across minute boundaries."""
    minutes, millis = divmod(round(seconds * 1000), 60000)
    return f"{minutes}:{millis // 1000:02}.{millis % 1000:03}"


def measure(report, start, end):
    """A window assumes each mark is the first observation after the event."""
    if (not isinstance(report, dict) or report.get("tool") != "sentar" or
            report.get("status") not in ("replayed", "partial") or not report.get("pictures")):
        raise ValueError("time needs an extraction report with a verified replay")
    pictures = report["pictures"]
    first = pictures[0]["video_frame"]
    last = first + len(pictures) - 1
    if not first <= start < end <= last:
        raise ValueError(f"choose two increasing source picture numbers in {first}..{last}")
    a, b = (endpoint(pictures, frame - first) for frame in (start, end))
    if a["video_frame"] != start or b["video_frame"] != end or a["movie_frame"] > b["movie_frame"]:
        raise ValueError("invalid timing map in report")
    rate = region_fps(report["region"])
    gap = b["movie_frame"] - a["movie_frame"]
    duration = Fraction(gap) / rate
    result = dict(start=a, end=b, region=report["region"], fps=str(rate), movie_frames=gap,
                  seconds=float(duration), elapsed=timestamp(duration), frame_range=None,
                  video_frames=end - start, video_seconds=None)
    if a["seconds"] is not None and b["seconds"] is not None:
        delta = b["seconds"] - a["seconds"]
        if not math.isfinite(delta) or delta < 0:
            raise ValueError("invalid timing in report")
        result["video_seconds"] = round(delta, 9)
    if a["row_window"] and b["row_window"]:
        lo = b["row_window"][0] - a["row_window"][1]
        hi = b["row_window"][1] - a["row_window"][0]
        result.update(frame_range=[lo, hi], seconds_range=[float(lo / rate), float(hi / rate)])
    result["scope"] = ("Assumes the marked pictures are the first to show each event. "
                       "The range covers unsampled rows on this alignment only.")
    edits = report.get("search", {}).get("clock_edits")
    if edits:
        between = [e["shift"] for e in edits if start < e["video_frame"] <= end]
        result["clock_correction"] = dict(events=len(between), steps=sum(map(abs, between)),
                                          net=sum(between), nominal_frames=gap - sum(between))
    return result


def describe(result):
    a, b = result["start"], result["end"]
    lines = [f"Video {a['video_frame']} ↔ movie {a['movie_frame']}. "
             f"Video {b['video_frame']} ↔ movie {b['movie_frame']}.",
             f"{result['elapsed']} between mapped rows, {result['movie_frames']} "
             f"{result['region'].upper()} frames and {result['video_frames']} source picture intervals."]
    if result["video_seconds"] is not None:
        lines.append(f"Recording clock difference {result['video_seconds']:.6f} s.")
    if "clock_correction" in result:
        clock = result["clock_correction"]
        lines.append(f"{clock['events']} clock adjustments between marks. "
                     f"Net {clock['net']:+d} rows relative to the original {clock['nominal_frames']} intervals.")
    if result["frame_range"]:
        lo, hi = result["frame_range"]
        if lo != hi:
            lines.append(f"Missing pictures allow {lo}–{hi} console frames between events.")
    else:
        for point in (a, b):
            if "warning" in point:
                lines.append(f"Cannot bracket picture {point['video_frame']}, {point['warning']}.")
    return "\n".join([*lines, result["scope"]])


def time_main(argv):
    parser = argparse.ArgumentParser(prog="sentar time", description="Measure two marked event onsets.")
    parser.add_argument("report", type=Path, help="sentar extraction JSON")
    parser.add_argument("start", type=int, help="first video picture showing the start event")
    parser.add_argument("end", type=int, help="first video picture showing the end event")
    parser.add_argument("--json", action="store_true", help="print a machine-readable interval")
    opts = parser.parse_args(argv)
    try:
        report = json.loads(opts.report.read_text(encoding="utf-8"))
        measurement = measure(report, opts.start, opts.end)
    except (KeyError, TypeError, IndexError, AttributeError, OverflowError) as exc:
        raise ValueError("invalid sentar timing report") from exc
    print(json.dumps(measurement, indent=2, allow_nan=False) if opts.json else describe(measurement))
    return 0
