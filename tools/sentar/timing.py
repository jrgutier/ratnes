"""Relate two visible events to the replay clock without assuming every row was captured."""
from __future__ import annotations

import argparse
from fractions import Fraction
import json
import math
from pathlib import Path
import subprocess

from tools.video.presets import region_fps
from .capture import digest, timestamps
from .record import with_clock
from .time_chart import counts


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
    report = with_clock(report)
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
                  video_frames=end - start, video_seconds=None, sampling=counts(pictures, start, end))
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
    if "clock_audit" in report:
        from .clock_audit import timing
        result["clock_audit"] = timing(report["clock_audit"], pictures, start - first, end - first)
        result["scope"] = ("Assumes the marked pictures are the first to show each event. "
                           "Clock alternatives keep this movie and the image limits fixed.")
    if "cue_audit" in report:
        from .onset import recorded
        cues = recorded(report, a, b)
        if cues is not None:
            result["cue_audit"] = cues
    edits = report.get("search", {}).get("clock_edits")
    if edits:
        between = [e["shift"] for e in edits if start < e["video_frame"] <= end]
        result["clock_correction"] = dict(events=len(between), steps=sum(map(abs, between)),
                                          net=sum(between), nominal_frames=gap - sum(between))
    return result


def presentation(start, end, times, first):
    """Read original recording times separately from an assumed sampling rate."""
    i, j = start - first, end - first
    if (not 0 <= i < j < len(times) or not all(math.isfinite(t) for t in times)
            or any(b < a for a, b in zip(times, times[1:]))):
        raise ValueError("missing or backwards presentation timestamps near the marks")
    delta = round(times[j] - times[i], 9)
    result = dict(start=times[i], end=times[j], seconds=delta,
                  start_window=None, end_window=None, range_seconds=None)
    if i and times[i - 1] < times[i]:
        result["start_window"] = times[i - 1:i + 1]
    if times[j - 1] < times[j]:
        result["end_window"] = times[j - 1:j + 1]
    if result["start_window"] and result["end_window"]:
        result["range_seconds"] = [round(times[j-1] - times[i], 9), round(times[j] - times[i-1], 9)]
    return result


def source_times(result, path, required=False):
    """Keep timing from a native-rate search usable even when the file lacks PTS."""
    start, end = (result[k]["video_frame"] for k in ("start", "end"))
    first = max(0, start - 1)
    try:
        pts = timestamps(str(Path(path).resolve(strict=True)), first, end - first + 1, relative=False)
        result["presentation"] = presentation(start, end, pts, first)
    except (OSError, ValueError, subprocess.CalledProcessError):
        if required:
            raise
        result["presentation_warning"] = "No usable source presentation clock."


def describe(result):
    a, b = result["start"], result["end"]
    lines = [f"Video {a['video_frame']} ↔ movie {a['movie_frame']}. "
             f"Video {b['video_frame']} ↔ movie {b['movie_frame']}.",
             f"{result['elapsed']} between mapped rows, {result['movie_frames']} "
             f"{result['region'].upper()} frames and {result['video_frames']} source picture intervals."]
    if result["video_seconds"] is not None:
        lines.append(f"Comparison clock difference {result['video_seconds']:.6f} s.")
    if result.get("sampling"):
        samples = result["sampling"]
        lines.append(f"{samples['unsampled']} unsampled steps and {samples['repeated']} repeated pictures "
                     f"on this alignment. Net {samples['net']:+d} steps.")
    if "presentation" in result:
        pts = result["presentation"]
        lines.append(f"Source timestamps {pts['start']:.6f} s → {pts['end']:.6f} s. "
                     f"Elapsed {pts['seconds']:.6f} s.")
        if pts["range_seconds"]:
            low, high = pts["range_seconds"]
            lines.append(f"Sampling allows {low:.6f}–{high:.6f} s on that clock.")
    if "presentation_warning" in result:
        lines.append(result["presentation_warning"])
    if "clock_correction" in result:
        clock = result["clock_correction"]
        lines.append(f"{clock['events']} clock adjustments between marks. "
                     f"Net {clock['net']:+d} rows relative to the original {clock['nominal_frames']} intervals.")
    if "clock_audit" in result:
        audit = result["clock_audit"]
        low, high = audit["mapped_range"]
        span = str(low) if low == high else f"{low}–{high}"
        lines.append(f"All ordered placements within ±{audit['radius']} rows give {span} frames "
                     "between the sampled pictures on this movie.")
        if "minimum" in audit:
            minimum = audit["minimum"]
            lines.append(f"Every such placement needs at least {minimum['unsampled']} unsampled steps "
                         f"and at least {minimum['repeated']} repeated pictures.")
        if audit["frame_range"]:
            lower, upper = audit["frame_range"]
            duration = str(lower) if lower == upper else f"{lower}–{upper}"
            lines.append(f"Including gaps, the events are {duration} console frames apart on this test.")
        else:
            lines.append("Some placements lack a distinct predecessor for a mark. No joint onset bracket.")
    if result["frame_range"]:
        lo, hi = result["frame_range"]
        if lo != hi:
            lines.append(f"Missing pictures allow {lo}–{hi} console frames between events.")
    else:
        for point in (a, b):
            if "warning" in point:
                lines.append(f"Cannot bracket picture {point['video_frame']}, {point['warning']}.")
    if "cue_audit" in result:
        from .onset import describe as describe_cues
        lines.append("Saved cue check. " + describe_cues(result["cue_audit"]))
    return "\n".join([*lines, result["scope"]])


def saved_marks(report):
    if report.get("format") == "check-v1":
        marks = report.get("marks")
    else:
        timing = report.get("timing", {})
        marks = [timing.get(k, {}).get("video_frame") for k in ("start", "end")]
    if not isinstance(marks, list) or len(marks) != 2 or not all(type(t) is int for t in marks):
        raise ValueError("no saved marks, give the first and last source picture numbers")
    return marks


def time_main(argv):
    parser = argparse.ArgumentParser(prog="sentar time", description="Measure two marked event onsets.")
    parser.add_argument("report", type=Path, help="sentar extraction JSON")
    parser.add_argument("start", nargs="?", type=int, help="first start picture, default to saved marks")
    parser.add_argument("end", nargs="?", type=int, help="first finish picture")
    parser.add_argument("--video", type=Path, help="check the recording hash and include its original timestamps")
    parser.add_argument("--chart", type=Path, help="new SVG of movie steps versus video picture intervals")
    parser.add_argument("--json", action="store_true", help="print a machine-readable interval")
    opts = parser.parse_intermixed_args(argv)
    if opts.start is not None and opts.end is None:
        parser.error("give both picture numbers or use the saved marks")
    if opts.chart and (opts.chart.exists() or opts.chart.is_symlink() or not opts.chart.parent.is_dir()):
        parser.error("--chart needs a new file in an existing directory")
    try:
        report = json.loads(opts.report.read_text(encoding="utf-8"))
        marks = saved_marks(report) if opts.start is None else [opts.start, opts.end]
        measurement = measure(report, *marks)
        if opts.video:
            if not opts.video.is_file() or digest(opts.video) != report.get("video_sha256"):
                raise ValueError("--video needs the exact recording in the report")
            source_times(measurement, opts.video, required=True)
        if opts.chart:
            from .time_chart import chart
            svg = chart(report, measurement)
            with opts.chart.open("x", encoding="utf-8") as out:
                out.write(svg)
    except (KeyError, TypeError, IndexError, AttributeError, OverflowError) as exc:
        raise ValueError("invalid sentar timing report") from exc
    print(json.dumps(measurement, indent=2, allow_nan=False) if opts.json else describe(measurement))
    return 0
