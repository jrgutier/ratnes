"""Join separate recovery attempts on the recording clock, preserving restarts."""
from __future__ import annotations

import csv

from .emulator import format_input
from .scan_timeline import AXES, intervals, interpolate


def map_rooms(result, rooms):
    """Use strong visual intervals and searched rooms. Bridge only short, plausible clocks."""
    skip = result["settings"]["skip"]
    mapping = [("reference", row["movie_frame"], "aligned") if number else None
               for row, number in intervals(result)]
    for room in rooms:
        name = room["name"]
        scene, checks = room["scene"], room["pictures"]
        first, last = checks[0], checks[-1]
        i, j = first["video_frame"] - skip, last["video_frame"] - skip
        for n in range(scene["first"], i):
            frame = first["movie_frame"] - (i - n) * scene["stride"]
            if frame >= 0:
                mapping[n] = (name, frame, "entrance")
        for row in checks:
            mapping[row["video_frame"] - skip] = (name, row["movie_frame"], "searched")
        for n in range(j + 1, scene["stop"]):
            frame = last["movie_frame"] + (n - j) * scene["stride"]
            if mapping[n] or frame >= room["frames"]:
                break
            mapping[n] = (name, frame, "exit")
        # At the next fade, put the reference back on its own clock.
        if (scene["stop"] < len(mapping) and not mapping[scene["stop"]]
                and scene["finish"] + 1 < result["reference"]["frames"]):
            mapping[scene["stop"]] = ("reference", scene["finish"] + 1, "fade")
    return bridge(mapping, result["pictures"])


def bridge(mapping, pictures):
    previous = None
    for i, item in enumerate(mapping):
        if not item:
            continue
        if previous is not None and 1 < i - previous <= 240:
            earlier = mapping[previous]
            count = item[1] - earlier[1]
            span = pictures[i]["nominal_step"] - pictures[previous]["nominal_step"]
            if (earlier[0] == "reference" and item[2] in ("aligned", "entrance", "fade")
                    and 0 <= count and abs(span - count) <= max(12, span * .08)):
                for v in range(previous + 1, i):
                    offset = round(count * (v - previous) / (i - previous))
                    mapping[v] = ("reference", earlier[1] + offset, "interpolated")
        previous = i
    return mapping


def timeline(result, mapping, controls):
    prev = None
    for row, item in zip(result["pictures"], mapping):
        if item is None:
            yield row, "", None, "outside", "", None, None
            prev = None
            continue
        name, j, kind = item
        if not 0 <= j < len(controls[name]):
            raise ValueError("mapped input falls outside its RNM")
        link = "restart"
        if prev and last == name and 0 <= j - prev["movie_frame"] <= 12:
            link = "repeat" if j == prev["movie_frame"] else "picture"
            for frame in range(prev["movie_frame"] + 1, j):
                seconds = interpolate(prev, dict(row, movie_frame=j), frame)
                yield row, name, frame, kind, "between", seconds, controls[name][frame]
        yield row, name, j, kind, link, row["video_time"], controls[name][j]
        prev, last = dict(row, movie_frame=j), name


def movie_controls(rooms, pads):
    controls = {"reference": pads}
    for room in rooms:
        controls[room["name"]] = [*pads[:room["start"] + 1], *bytes.fromhex(room["pads"]), *bytes(room["tail"])]
    return controls


def write_inputs(file, result, rooms, pads):
    controls = movie_controls(rooms, pads)
    mapping = map_rooms(result, rooms)
    writer = csv.writer(file, lineterminator="\n")
    writer.writerow(("video_frame", "video_time_s", "movie", "movie_frame", "basis", "link", "mapped_time_s",
                     "p1", "opposites"))
    for row, name, frame, kind, link, time, pad in timeline(result, mapping, controls):
        buttons = format_input(pad, 1) if pad is not None else ""
        flags = " ".join(label for mask, label in AXES if pad is not None and pad & mask == mask)
        writer.writerow((row["video_frame"], row["video_time"], name, frame, kind, link, time, buttons, flags))
    return sum(bool(item) for item in mapping)
