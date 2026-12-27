"""Reuse an extraction's picture positions without importing any controller guesses."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

from tools.video.presets import REGION_FPS
from .record import Clock, positions, with_clock


def read_report(options, path):
    source = Path(path).read_bytes()
    report = with_clock(json.loads(source))
    if (not isinstance(report, dict) or report.get("tool") != "sentar" or
            report.get("status") not in ("replayed", "partial") or
            not isinstance(report.get("pictures"), (list, Clock)) or not report["pictures"]):
        raise ValueError("--map needs a sentar report with a replayed movie")
    if report.get("video_sha256") != options.video_sha256:
        raise ValueError("--map needs an extraction from this exact recording")
    if not isinstance(report.get("region"), str) or report["region"] not in REGION_FPS:
        raise ValueError("invalid region in --map")
    for field in ("rom_sha256", "replay_chain_sha256"):
        if not isinstance(report.get(field), str) or not re.fullmatch("[0-9a-f]{64}", report[field]):
            raise ValueError(f"invalid {field} in --map")
    first = report["pictures"][0]
    if not isinstance(first, dict) or type(first.get("video_frame")) is not int or first["video_frame"] < 0:
        raise ValueError("invalid first picture in --map")
    if type(report.get("start_frame")) is not int or not 0 <= report["start_frame"] < 2**32:
        raise ValueError("invalid start row in --map")
    return report, hashlib.sha256(source).hexdigest()


def compose(options):
    """A later report supersedes its overlap. Never fill in unverified pictures."""
    paths = options.mapping if isinstance(options.mapping, list) else [options.mapping]
    first, fingerprint = read_report(options, paths[0])
    hashes = [fingerprint]
    frames = first["pictures"]
    origin = frames[0]["video_frame"]
    previous = first.get("movie_sha256")
    for path in paths[1:]:
        next_report, fingerprint = read_report(options, path)
        if any(first[key] != next_report[key] for key in ("rom_sha256", "region")):
            raise ValueError("successive maps need the same ROM and region")
        settings = next_report.get("settings")
        if isinstance(settings, dict) and settings.get("resume"):
            if not previous or previous != next_report.get("prefix_sha256"):
                raise ValueError("resumed map does not follow the preceding movie")
        previous = next_report.get("movie_sha256")
        added = next_report["pictures"]
        if isinstance(frames, Clock) or isinstance(added, Clock):
            raise ValueError("join full reports so resumed movie hashes can be checked")
        offset = added[0]["video_frame"] - origin
        if offset < 0 or offset > len(frames) or offset + len(added) <= len(frames):
            raise ValueError("each successive map must extend the previous coverage without a gap")
        frames[offset:] = added
        hashes.append(fingerprint)
    return first, hashes


def selection(report, options):
    pictures = report["pictures"]
    first = pictures[0]["video_frame"]
    options.skip = options.skip or first
    index = options.skip - first
    options.frames = options.frames or len(pictures) - index
    if index < 0 or options.frames < 1 or index + options.frames > len(pictures):
        raise ValueError("choose --skip and --frames within the pictures covered by --map")
    return index


def select(report, options):
    pictures = report["pictures"]
    index = selection(report, options)
    rows = []
    for n, picture in enumerate(pictures[index:index + options.frames], options.skip):
        if (not isinstance(picture, dict) or type(picture.get("video_frame")) is not int or
                picture["video_frame"] != n or type(picture.get("movie_frame")) is not int):
            raise ValueError("invalid or missing picture in --map")
        row = picture["movie_frame"]
        if row < report["start_frame"] or (rows and not 0 <= row - rows[-1] <= 64):
            raise ValueError("backwards or widely separated rows in --map")
        rows.append(row)
    return rows


def prepend(options, rows, start):
    """Extend a fixed clock backwards one-to-one, including the picture before a cue."""
    count = options.preroll
    if count > min(options.skip, start):
        raise ValueError("not enough preceding pictures or movie rows for --preroll")
    options.skip -= count
    options.frames += count
    if isinstance(rows, dict):
        rows["changes"][0] = [options.skip, start - count]
        rows["start_frame"] -= count
        rows["picture_count"] += count
    else:
        rows[:0] = range(start - count, start)
    return start - count


def prepare(options):
    """Keep the full report local. Transfer just the row numbers and provenance."""
    report, fingerprints = compose(options)
    pictures = report["pictures"]
    if isinstance(pictures, Clock):
        index = selection(report, options)
        rows = dict(changes=pictures.segment(index, options.frames), picture_count=options.frames,
                    movie_frames=report["movie_frames"], start_frame=report["start_frame"])
        a = pictures[index]["movie_frame"]
        b = pictures[index + options.frames - 1]["movie_frame"]
        length = report["movie_frames"] - report["start_frame"]
    else:
        rows = select(report, options)
        a, b = rows[0], rows[-1]
        length = len(report["inputs"]) if isinstance(report.get("inputs"), list) else None
    first = options.skip == pictures[0]["video_frame"]
    start = report["start_frame"] if first else a
    if getattr(options, "preroll", 0):
        if not first or start != a:
            raise ValueError("--preroll requires the beginning of a map with no unsampled lead")
        start = a = prepend(options, rows, start)
    if options.start is None:
        if start and not (options.candidate or options.prefix or options.boot):
            raise ValueError(f"--map begins at movie row {start}. Supply an opening or explicit --start {start}")
        options.start = start
    if options.start != start:
        raise ValueError(f"--start disagrees with --map. Expected row {start}")
    if a - start > 100000:
        raise ValueError("excessive unseen lead in --map")
    table = json.dumps(rows, separators=(",", ":")).encode("ascii")
    options.map_table = table
    options.mapping = dict(report_sha256=fingerprints, table_sha256=hashlib.sha256(table).hexdigest(),
                           table_bytes=len(table), steps=b - start + 1,
                           region=report.get("region"), rom_sha256=report.get("rom_sha256"))
    if getattr(options, "preroll", 0):
        options.mapping["preroll"] = options.preroll
    if len(fingerprints) == 1 and first and options.frames == len(pictures) and length == options.mapping["steps"]:
        options.mapping["source_chain"] = report.get("replay_chain_sha256")


def groups(capture, region, options):
    if not options.mapping:
        return [[] for _ in range(options.lead)] + capture.timeline(region, getattr(options, "phase", 0))
    info = options.mapping
    if region != info["region"]:
        raise ValueError("--map was recorded in another region")
    if hashlib.sha256(options.map_table).hexdigest() != info["table_sha256"]:
        raise ValueError("picture mapping changed during transfer")
    rows = json.loads(options.map_table)
    compact = isinstance(rows, dict)
    if (rows["picture_count"] if compact else len(rows)) != len(capture.index):
        raise ValueError("picture count differs from --map")
    result = [[] for _ in range(info["steps"])]
    if compact:
        rows = (row for _, row in positions(rows))
    for index, row in enumerate(rows):
        result[row - options.start].append(index)
    return result
