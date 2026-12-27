"""Check the SMB status bar on one clock determined by the gameplay scan."""
from __future__ import annotations

import csv
from functools import lru_cache
from statistics import median_low

from . import smb_hud, smb_timeline
from .scan_timeline import intervals


FIELDS = tuple(smb_hud.FIELDS)
WINDOW = 2  # In RNM rows. Match all readable fields on the same picture.
DELTAS = sorted(range(-WINDOW, WINDOW + 1), key=abs)


def clock(result):
    """Use every accepted gameplay alignment. No status digit enters this fit."""
    offsets = [row["movie_frame"] - row["nominal_step"] for row, n in intervals(result) if n]
    return median_low(offsets) if offsets else None


def excluded(settings):
    return any(x == 0 and w >= 256 and y <= 16 and y + h >= 32
               for x, y, w, h in settings["ignore"])


def values(image, templates):
    fields = smb_hud.read(image, templates)
    return tuple(fields[k] for k in FIELDS)


def nearest(seen, j, lookup):
    if all(v is None for v in seen):
        return None
    for delta in DELTAS:
        other = lookup(j + delta)
        if other and all(a is None or a == b for a, b in zip(seen, other)):
            return delta
    return None


def bonus(a, b):
    """Score differences during the countdown can equal the time difference × 50."""
    s, _, t = a
    score, _, timer = b
    return (None not in (s, t, score, timer) and s != score and
            s + 50 * t == score + 50 * timer)


def events(rooms, predicted, lookup):
    """Check score transitions where two consecutive readings include coins and score."""
    output = []
    for room in rooms:
        rows = room["pictures"]
        for prev, row in zip(rows, rows[1:]):
            i = row["video_frame"]
            before, after = [tuple(r["observed"][k] for k in ("score", "coins")) for r in (prev, row)]
            if (prev["video_frame"] != i - 1 or None in before + after or before[0] == after[0]
                    or i not in predicted):
                continue
            j = predicted[i]
            match = next((k for k in (j + d for d in DELTAS) if lookup(k - 1) and lookup(k)
                          and lookup(k - 1)[:2] == before and lookup(k)[:2] == after), None)
            output.append(dict(video_frame=i, video_time=row["video_time"], movie=room["name"],
                               before=before, after=after, predicted=j, matched=match))
    return output


def audit(result, capture, reference, templates):
    """Return compact counts and per-picture data for both clocks, including failures."""
    offset = clock(result)
    if offset is None:
        return dict(status="no_alignment"), []
    if len(templates) != 10:
        return dict(status="missing_digits"), []

    @lru_cache(maxsize=2048)
    def lookup(k):
        if 0 <= k < len(reference.index):
            return values(reference.picture(k), templates)
        return None

    rooms = result["recovery"]["rooms"]
    mapping = smb_timeline.map_rooms(result, rooms)
    rows = []
    predicted = {}
    counts = dict(readable=0, matched=0, exact=0, all_readable=0, all_matched=0)
    for i, (r, item) in enumerate(zip(result["pictures"], mapping)):
        if item is None:
            continue
        name, k, basis = item
        frame = r["video_frame"]
        j = r["nominal_step"] + offset
        predicted[frame] = j
        seen = values(capture.picture(i), templates)
        delta = nearest(seen, j, lookup)
        if any(v is not None for v in seen):
            counts["readable"] += 1
            counts["matched"] += int(delta is not None)
            counts["exact"] += int(delta == 0)
            if None not in seen:
                counts["all_readable"] += 1
                counts["all_matched"] += int(delta is not None)
        mapped = lookup(k) if name == "reference" else None
        rows.append((frame, r["video_time"], basis, j, seen, lookup(j), delta, mapped))
    checks = events(rooms, predicted, lookup)
    return dict(status="measured", offset=offset, radius=WINDOW, **counts,
                masked=excluded(result["settings"]), score_events=checks,
                events_matched=sum(r["matched"] is not None for r in checks),
                bonus_pictures=sum(other is not None and bonus(obs, other)
                                   for _, _, _, _, obs, _, _, other in rows)), rows


def write(file, rows):
    writer = csv.writer(file, lineterminator="\n")
    writer.writerow(("video_frame", "video_time_s", "basis", "predicted_movie_frame",
                     *FIELDS, *("predicted_" + name for name in FIELDS), "nearest_delta",
                     *("mapped_" + name for name in FIELDS)))
    blank = (None,) * len(FIELDS)
    for i, t, basis, j, seen, expected, delta, mapped in rows:
        writer.writerow((i, t, basis, j, *seen, *(expected or blank), delta, *(mapped or blank)))
