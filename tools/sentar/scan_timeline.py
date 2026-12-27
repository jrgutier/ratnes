"""Timestamp an aligned movie without mistaking intervening rows for observations."""
from __future__ import annotations

import csv

from .emulator import format_input
from .search import HORIZONTAL, VERTICAL


AXES = ((HORIZONTAL, "P1 LR"), (VERTICAL, "P1 UD"),
        (HORIZONTAL << 8, "P2 LR"), (VERTICAL << 8, "P2 UD"))


def intervals(result):
    """Walk the source, retaining the holes between accepted spans."""
    spans = iter(enumerate(result["segments"], 1))
    number, span = next(spans, (0, None))
    for row in result["pictures"]:
        frame = row["video_frame"]
        while span and frame > span["video_end"]:
            number, span = next(spans, (0, None))
        yield row, number if span and frame >= span["video_start"] else 0


def interpolate(before, after, frame):
    """Use actual capture timestamps, if present. Never bridge a segment boundary."""
    start, end = before["video_time"], after["video_time"]
    if start is None or end is None or end <= start:
        return None
    distance = after["movie_frame"] - before["movie_frame"]
    fraction = (frame - before["movie_frame"]) / distance
    return round(start + fraction * (end - start), 9)


def timeline(result, pads):
    """One row per picture, plus any reference inputs between adjacent pictures."""
    previous = None
    last = 0
    for row, number in intervals(result):
        if not number:
            yield row, None, None, "gap", None, None
            previous = None
            continue
        frame = row["movie_frame"]
        link = "aligned"
        if previous and last == number:
            prior = previous["movie_frame"]
            if prior == frame:
                link = "repeat"
            for j in range(prior + 1, frame):
                time = interpolate(previous, row, j)
                yield row, number, j, "between", time, pads[j]
        yield row, number, frame, link, row["video_time"], pads[frame]
        previous, last = row, number


def write_timeline(file, result, pads):
    writer = csv.writer(file, lineterminator="\n")
    writer.writerow(("video_frame", "video_time_s", "span", "movie_frame", "link",
                     "mapped_time_s", "reference_p1", "reference_p2", "opposites"))
    for row, span, frame, link, time, pad in timeline(result, pads):
        controls, flags = ("", ""), ""
        if pad is not None:
            controls = format_input(pad, 2).split("/")
            flags = " ".join(label for mask, label in AXES if pad & mask == mask)
        writer.writerow((row["video_frame"], row["video_time"], span, frame, link,
                         time, *controls, flags))
