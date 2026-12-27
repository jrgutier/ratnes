"""Prepare the optional local recovery player. Never embed the entire source video."""
from __future__ import annotations

import base64
import csv
from pathlib import Path

from .review import png
from .smb_timeline import map_rooms, movie_controls, timeline


def highlights(rooms):
    """Score changes plus both endpoints, bounded for long runs."""
    for room in rooms:
        rows = room["pictures"]
        for k, r in enumerate(rows):
            before = rows[k-1]["observed"]["score"] if k else None
            after = r["observed"]["score"]
            if k == 0 or k == len(rows) - 1 or (None not in (before, after) and before != after):
                yield room, r


def searched(rooms, other):
    """Take pictures from the hash-checked playback before the temporary stream closes."""
    result = {}
    for room, item in highlights(rooms):
        if len(result) >= 80:
            break
        k = item["movie_frame"] - room["start"] - 1 + room["offset"]
        result[item["video_frame"]] = png(other.picture(k))
    return result


def comparisons(report, capture, reference, selected):
    recovery = report["recovery"]
    offset = recovery["status_clock"].get("offset")
    skip = report["settings"]["skip"]
    frames = set(selected)
    for g in recovery["status_bar"]["source"][:12]:
        frames.update([g["video_end"], min(g["video_end"] + 1, skip + len(capture.index) - 1)])
    result = []
    for n in sorted(frames):
        j = report["pictures"][n - skip]["nominal_step"] + offset if offset is not None else None
        other = png(reference.picture(j)) if j is not None and 0 <= j < len(reference.index) else None
        result.append([n, png(capture.picture(n - skip)), other, selected.get(n), j])
    return result


def playback(report, pads):
    """One compact row per mapped RNM input. RAM indices point into the two gzip tracks."""
    rooms = report["recovery"]["rooms"]
    lookup = {r["name"]: r for r in rooms}
    mapping = map_rooms(report, rooms)
    names = ["reference", *lookup]
    controls = movie_controls(rooms, pads)
    rows = []
    for item, name, frame, basis, link, time, pad in timeline(report, mapping, controls):
        if not name:
            continue
        # Negative indices point to the concatenated room replays, encoded as -1-index.
        ram = frame
        if name != "reference" and frame > lookup[name]["start"]:
            r = lookup[name]
            ram = -(r["offset"] + frame - r["start"])
        rows.append([item["video_frame"], item["video_time"], names.index(name), frame,
                     basis, link, time, pad, ram])
    return names, rows


def model(report, capture, reference, assets):
    directory, pads, selected, strips = assets
    recovery = report["recovery"]
    names, rows = playback(report, pads)
    kept = ["name", "video_start", "video_end", "visible", "within_four", "ram_matches",
            "predicted_rows", "exit_reached", "hud", "fade", "mean_mae", "sound_overlap"]
    rooms = [{k: r.get(k) for k in kept} for r in recovery["rooms"]]
    ram = [base64.b64encode((directory / (k + ".ram.gz")).read_bytes()).decode("ascii")
           for k in ("reference", "rooms")]
    with (directory / "discrepancies.csv").open(encoding="utf-8", newline="") as file:
        logs = list(csv.reader(file))
    return dict(clock=recovery["status_clock"], audio=recovery["audio"], rooms=rooms,
                runs=recovery["comparisons"], strips=strips, flashes=recovery["flashes"],
                comparisons=comparisons(report, capture, reference, selected), names=names,
                rows=rows, ram=ram, logs=logs, video=report["video_sha256"])


def markup():
    return Path(__file__).with_name("smb_review.html").read_text(encoding="utf-8")
