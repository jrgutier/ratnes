"""Timestamped, filterable observations. A mismatch is not a claim of tampering."""
from __future__ import annotations

from collections import Counter
import csv

from .smb_clock import FIELDS, bonus


def point(i, t, scope, movie, field, video, replay, note=""):
    return i, i, t, t, scope, movie, field, video, replay, note


def room_events(room):
    for r in room["pictures"]:
        p = r["video_frame"], r["video_time"], "search", room["name"]
        for field in FIELDS:
            a, b = r["observed"][field], r["replayed"][field]
            if a is not None and b is not None and a != b:
                yield point(*p, field, a, b)
        x, y = r["sprite_px"], r["scroll_px"]
        if x is None:
            yield point(*p, "position", "unmeasured", "", "no sprite observation")
        elif max(x, y) > 4:
            yield point(*p, "position", "", "", f"sprite error {x} px, scroll error {y} px")
    fade = room["fade"]
    if fade["difference_steps"]:
        yield point(room["video_end"], room["pictures"][-1]["video_time"], "fade", room["name"],
                    "distance to black", fade["pictures_to_black"] * room["scene"]["stride"],
                    fade["steps_to_black"], "RNM rows from last measurement to first blackout")
    if not room["exit_reached"] or room["status"] != "reproduced":
        yield point(room["video_end"], room["pictures"][-1]["video_time"], "replay", room["name"],
                    "verification", "", room["status"], f"exit reached {room['exit_reached']}")


def hud_events(rows):
    for i, t, basis, j, seen, expected, delta, mapped in rows:
        for scope, replay in (("fixed clock", expected), (basis, mapped)):
            if replay is None:
                if scope == "fixed clock":
                    yield point(i, t, scope, "reference", "movie boundary", j, "", "outside the reference")
                continue
            if scope == "fixed clock":
                note = f"nearest offset {delta}" if delta is not None else "no joint match within two rows"
            else:
                note = "score + 50 × time agrees" if bonus(seen, mapped) else ""
            for field, a, b in zip(FIELDS, seen, replay):
                if a is not None and b is not None and a != b:
                    yield point(i, t, scope, "reference", field, a, b, note)


def records(result, rows):
    recovery = result["recovery"]
    for r in recovery["status_bar"]["source"]:
        msg = f'{r["pictures"]} pictures, {r.get("before") or "?"} to {r.get("after") or "?"}'
        yield (r["video_start"], r["video_end"], r["start_time"], r["end_time"], "recording",
               "", "status bar", "absent over scenery", "", msg)
    for room in recovery["rooms"]:
        yield from room_events(room)
    for r in result.get("timecode", {}).get("changes", []):
        yield point(r["video_frame"], r["time"], "recording", "", "timecode", r["after"], "",
                    f'previous {r["before"]}, advance {r["step"]}')
    yield from layers(result)
    for span in result["segments"]:
        for hold in span.get("opposite_holds", []):
            a, b = hold["begin"], hold["end"]
            note = f'RNM {hold["movie_start"]} to {hold["movie_end"]}'
            if not a["sampled"] or not b["sampled"]:
                note += ", interpolated endpoint"
            yield (a["at"], b["at"], a["time"], b["time"], "opposing directions",
                   "reference", hold["axis"], "", hold["status"], note)
    yield from hud_events(rows)


def layers(result):
    recovery = result["recovery"]
    skip = result["settings"]["skip"]
    times = [p["video_time"] for p in result["pictures"]]
    for room in recovery["flashes"]["rooms"]:
        for r in room["source"].get("changes", []):
            if r["lag"]:
                i, j = sorted((r["field"], r["icon"]))
                yield (i, j, times[i-skip], times[j-skip], "recording", "", "coin flash",
                       r["field"], "", f'icon at {r["icon"]}, lag {r["lag"]} pictures')
    for run in recovery["comparisons"]:
        for trial in run["rooms"]:
            seam = trial.get("seam", {})
            if seam.get("status") != "split_fits_better":
                continue
            for sample in seam["samples"]:
                i = sample["video_frame"]
                note = f'TAS above line {seam["cut"]}, {run["name"]} below. Region-level hypothesis.'
                yield point(i, times[i-skip], "image split", trial["room"], "joint overlap", "", "", note)


def write(file, result, rows):
    writer = csv.writer(file, lineterminator="\n")
    writer.writerow(("start_picture", "end_picture", "start_s", "end_s", "comparison",
                     "movie", "field", "source", "replay", "note"))
    entries = sorted(records(result, rows), key=lambda entry: entry[0])
    writer.writerows(entries)
    return dict(Counter(entry[4] for entry in entries))
