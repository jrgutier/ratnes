"""A compact replay record with a piecewise linear video-to-movie clock."""
from __future__ import annotations

from bisect import bisect_right
import hashlib
import json
import re

from tools.video.presets import REGION_FPS

BINDINGS = ("video_sha256", "movie_sha256", "rom_sha256", "replay_chain_sha256")
SETTINGS = ("fps", "raw", "crop", "corners", "overscan", "ignore", "shift", "scale_filter", "metric",
            "track", "backtrack", "exhaustive", "outliers", "pixel_limit", "bad_lines")


def fingerprint(pictures):
    data = json.dumps(pictures, allow_nan=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode("ascii")).hexdigest()


def schedule(pictures):
    first = pictures[0]["video_frame"]
    changes, last = [], None
    for i, picture in enumerate(pictures, first):
        if picture["video_frame"] != i:
            raise ValueError("missing video observation in extraction")
        row = picture["movie_frame"]
        if last is None or row != last + 1:
            changes.append([i, row])
        last = row
    return changes


def pack(report):
    """Keep absolute row changes, not the candidate inputs or original search decisions."""
    if report.get("status") not in ("partial", "replayed") or not report.get("pictures"):
        raise ValueError("verification needs an extraction with a replayed movie")
    values = {k: report[k] for k in BINDINGS}
    settings = {k: report["settings"][k] for k in SETTINGS if k in report["settings"]}
    changes = schedule(report["pictures"])
    if len(report["pictures"]) != report["picture_count"]:
        raise ValueError("inconsistent picture count in extraction")
    calibration = report.get("synchronization", {}).get("calibration", {})
    interval = report.get("timing")
    marks = [interval[k]["video_frame"] for k in ("start", "end")] if interval else []
    return dict(values, tool="sentar", format="check-v1", region=report["region"],
                start_frame=report["start_frame"], movie_frames=report["start_frame"] + len(report["inputs"]),
                picture_count=len(report["pictures"]), changes=changes, settings=settings,
                offsets=report.get("registration", calibration.get("offsets")), marks=marks,
                capture_sha256=report["capture_sha256"] if report["status"] == "replayed" else None,
                measurements_sha256=fingerprint(report["pictures"]))


def integers(values, length):
    return (isinstance(values, list) and len(values) == length
            and all(type(x) is int and 0 <= x < 2**32 for x in values))


def validate(data):
    if data.get("region") not in REGION_FPS:
        raise ValueError("unknown verification region")
    for key in BINDINGS + ("measurements_sha256", "capture_sha256"):
        if key == "capture_sha256" and data[key] is None:
            continue
        if not isinstance(data[key], str) or not re.fullmatch("[a-f0-9]{64}", data[key]):
            raise ValueError(f"invalid {key} in verification record")
    if not all(type(data[k]) is int and 0 <= data[k] < 2**32
               for k in ("start_frame", "movie_frames", "picture_count")):
        raise ValueError("invalid lengths in verification record")
    if data["start_frame"] >= data["movie_frames"] or not data["picture_count"]:
        raise ValueError("verification needs a nonempty movie interval")
    changes = data["changes"]
    if not isinstance(changes, list) or not changes or not all(integers(v, 2) for v in changes):
        raise ValueError("invalid video-to-movie positions")
    first, row = changes[0]
    stop = first + data["picture_count"]
    if stop > 2**32 or not data["start_frame"] <= row < data["movie_frames"]:
        raise ValueError("invalid initial picture position")
    for (i, r), (j, s) in zip(changes, changes[1:]):
        if not (i < j < stop and r + j - i - 1 <= s < data["movie_frames"]):
            raise ValueError("invalid or backwards clock change")
    if changes[-1][1] + stop - changes[-1][0] > data["movie_frames"]:
        raise ValueError("observations extend past the movie")
    marks = data["marks"]
    if marks != [] and not (integers(marks, 2) and first <= marks[0] < marks[1] < stop):
        raise ValueError("invalid video marks")
    offsets = data["offsets"]
    if offsets is not None and not (isinstance(offsets, list) and len(offsets) == 4 and all(
            type(x) in (int, float) and -24 <= x <= 24 for x in offsets)):
        raise ValueError("invalid calibration offsets")
    return data


def positions(data):
    """Expand only as each observation is measured. Never allocate a claimed movie length."""
    changes = data["changes"]
    first, current = changes[0]
    last, index = data["start_frame"], 0
    for i in range(first, first + data["picture_count"]):
        if index < len(changes) and changes[index][0] == i:
            current = changes[index][1]
            index += 1
        if not last <= current < data["movie_frames"]:
            raise ValueError("invalid or backwards movie row")
        yield i, current
        last, current = current, current + 1
    if index != len(changes):
        raise ValueError("unused or out-of-order clock change")


class Clock:
    """Query a few marks or a subrange without materializing a claimed picture count."""

    def __init__(self, data):
        self.changes = data["changes"]
        self.first = self.changes[0][0]
        self.length = data["picture_count"]

    def __len__(self):
        return self.length

    def __getitem__(self, index):
        if not 0 <= index < self.length:
            raise IndexError("outside the comparison")
        frame = self.first + index
        i = bisect_right(self.changes, [frame, 2**32]) - 1
        at, value = self.changes[i]
        return dict(video_frame=frame, movie_frame=value + frame - at, seconds=None)

    def segment(self, offset, count):
        """Keep only changes in the selected range, plus an absolute initial row."""
        first = self.first + offset
        start = self[offset]["movie_frame"]
        result = [[first, start]]
        for frame, row in self.changes:
            if first < frame < first + count:
                i, r = result[-1]
                if not 0 <= row - (r + frame - i - 1) <= 64:
                    raise ValueError("backwards or widely separated rows in --map")
                result.append([frame, row])
        return result


def with_clock(report):
    if not isinstance(report, dict) or report.get("format") != "check-v1":
        return report
    try:
        if report["tool"] != "sentar" or report["region"] not in REGION_FPS:
            raise ValueError("expected a sentar check with a known region")
        return dict(report, status="replayed", pictures=Clock(validate(report)))
    except (IndexError, KeyError, TypeError) as exc:
        raise ValueError("invalid sentar check") from exc
