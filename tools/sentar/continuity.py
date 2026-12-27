"""Inspect a recording for held pictures, timing jumps and soundtrack shifts."""
from __future__ import annotations

import argparse
import csv
from math import isfinite
from pathlib import Path
import re
import tempfile

from .capture import digest
from .cli import coordinates
from .continuity_sound import Audio, soundtrack
from .continuity_steps import streaks, timed
from .continuity_video import FPS, RADIUS, capture, contrast, inspect, observations, rectangle, reference
from .smb_export import dump


def options(argv):
    parser = argparse.ArgumentParser(prog="sentar continuity", description=__doc__)
    parser.add_argument("video", type=Path, help="recording, starting at first 400 when using a route")
    parser.add_argument("--route", type=Path, help="independently searched route with --auto --pictures")
    parser.add_argument("--region", action="append", metavar="NAME=X,Y,W,H", default=[],
                        help="additional motion region in the original picture")
    parser.add_argument("--screen", type=coordinates, metavar="X,Y,W,H",
                        help="rectangular game area in place of the route camera")
    parser.add_argument("--first-picture", type=int, default=0,
                        help="numbering of this clip in the original stream, does not seek")
    parser.add_argument("--fps", type=float, help="use an index clock for a known fixed-rate capture")
    parser.add_argument("--no-audio", action="store_true", help="omit the soundtrack comparison")
    parser.add_argument("-o", "--output", type=Path, required=True, help="new directory for results")
    opts = parser.parse_args(argv)
    if not opts.video.is_file() or opts.first_picture < 0:
        parser.error("expected a recording file and a nonnegative starting number")
    if opts.fps is not None and not (isfinite(opts.fps) and .1 <= opts.fps <= 1000):
        parser.error("invalid frame rate")
    if opts.output.exists() or opts.output.is_symlink():
        parser.error("choose a new output directory")
    return opts


def panels(opts, size, box):
    areas = dict(screen=rectangle(box or (0, 0, *size), size))
    for text in opts.region:
        label, _, body = text.partition("=")
        if not re.fullmatch("[a-z][a-z0-9]{0,23}", label) or label in areas:
            raise ValueError("use distinct region names with lowercase letters and digits")
        try:
            areas[label] = rectangle(coordinates(body), size)
        except ValueError as exc:
            raise ValueError(f"invalid region {label}, expected NAME=X,Y,W,H within recording") from exc
    return areas


def save(path, rows):
    columns = list(dict.fromkeys(k for row in rows for k in row))
    with path.open("x", encoding="ascii", newline="") as stream:
        output = csv.DictWriter(stream, columns)
        output.writeheader()
        output.writerows(rows)


def analyze(opts, folder, scratch):
    source = inspect(opts.video.resolve(), opts.fps)
    ref, box = None, opts.screen
    if opts.route:
        ref, box = reference(opts.route, source.size, opts.screen)
    areas = panels(opts, source.size, box)
    raw = capture(source, areas, ref.model if ref else None, scratch)
    rows = list(observations(source, areas, raw, opts.first_picture))
    scope = ("A jump can reflect capture cadence, a replay mismatch or an edit. "
             "A continuous clock does not rule out a splice.")
    report = dict(video_sha256=digest(opts.video), pictures=len(rows), size=source.size,
                  first=opts.first_picture, period_ms=source.period*1000, fps_override=opts.fps,
                  regions=areas, repeats=sum(r["repeat"] for r in rows),
                  runs=list(streaks(rows)), pts_gaps=[r["picture"] for r in rows if r["pts_gap"]],
                  scope=scope)
    if ref:
        contrast(source, ref, scratch, folder, rows)
        audio = Audio(dict(status="disabled" if opts.no_audio else "missing"), [], 5)
        if source.audio_start is not None and not opts.no_audio:
            offset = source.pts[0]-source.audio_start
            audio = soundtrack(source.video, ref.root/"replay.wav", offset,
                               source.times[-1]+source.period, ref.sample)
        scan, changes = timed(rows, source.times, audio)
        dump(folder / "windows.json", scan)
        report.update(movie_sha256=ref.movie, cue=ref.cue, rows=ref.count, fps_ntsc=FPS,
                      contrast_radius=RADIUS, audio=audio.settings, **changes)
    save(folder / "pictures.csv", rows)
    dump(folder / "continuity.json", report)
    return report


def continuity_main(argv):
    opts = options(argv)
    dest = opts.output
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        folder = Path(temp, "results")
        folder.mkdir()
        report = analyze(opts, folder, Path(temp))
        if dest.exists() or dest.is_symlink():
            raise ValueError("output appeared during analysis")
        folder.rename(dest)
    print("Decoded", report["pictures"], "pictures with", report["repeats"], "adjacent repeats.")
    print("Unusual presentation intervals", len(report["pts_gaps"]))
    if opts.route:
        coverage = report["coverage"]
        print("Localized replay matches", report["clear"], "/", report["pictures"])
        print("Large local jumps", len(report["events"]), "including", report["catch_ups"],
              "after holds with a return to the previous timing.")
        print("Windows with both clocks measurable", coverage["joint"], "/", coverage["total"])
        print("Window centers with consistent shifts in both clocks",
              sum(r["signal"] == "both" for r in report["shifts"]))
    print(report["scope"])
    return 0
