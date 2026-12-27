"""Align a recording to a pre-existing TAS or another video, without inferring keys."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from copy import copy
import json
from pathlib import Path
import tempfile

from .align import BAND, Index, nominal_steps, refine_path, steady_path
from .capture import Capture, decode, digest
from .cli import check_paths, check_recording, recording_options
from .evidence import inspect_path, registration, segments
from . import pace
from .reference import playback
from .vision import View


def arguments(argv, comparison=False):
    source = "a reference recording" if comparison else "one known RNM or FM2 movie"
    parser = argparse.ArgumentParser(
        prog="sentar compare" if comparison else "sentar scan",
        description=f"Search for aligned excerpts of {source}.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    recording_options(parser, comparison=comparison)
    if comparison:
        parser.set_defaults(challenge=0, send_candidate=False)
    else:
        parser.add_argument("--tas", dest="candidate", required=True, help="reference input movie")
        parser.add_argument("--send-tas", dest="send_candidate", action="store_true",
                            help="send a local movie to the builder")
        parser.add_argument("--challenge", type=int, default=12, metavar="N",
                            help="test holds, releases and repairs of opposing directions per N rows, 0 disables")
    parser.add_argument("-o", "--output", required=True, type=Path, help="new JSON report")
    parser.add_argument("--steady", type=int, metavar="N",
                        help="assume one uninterrupted clock offset and allow ±N reference rows")
    parser.add_argument("--speed", type=pace.speed, metavar="RATIO|auto",
                        help="reference time per second of video, e.g. 1/2 for a slow replay")
    parser.add_argument("--smooth", action="store_true",
                        help="average 4x4 cells for scene retrieval on noisy or dithered screens")
    parser.add_argument("--motion-window", type=int, default=1, metavar="N",
                        help="measure movement over N pictures to accommodate repeated frames")
    parser.add_argument("--min-run", type=int, default=90, help="minimum consecutive video pictures")
    parser.add_argument("--min-motion", type=int, default=20, help="minimum distinct changing reference pictures")
    parser.add_argument("--min-motion-score", type=float, default=0.60,
                        help="minimum overlap of moving pixels (0–1)")
    parser.add_argument("--max-mae", type=float, default=22, help="maximum mean RGB error per picture")
    parser.add_argument("--max-conflict", type=float, default=32,
                        help="maximum average number of strongly conflicting pixels in the worst 8x8 tile")
    parser.set_defaults(exhaustive=None, backtrack=None, outliers=0, send_prefix=False, progress=1000)
    opts = parser.parse_args(argv)
    check_recording(parser, opts)
    if comparison:
        ref = copy(opts)
        for key, value in vars(opts).items():
            if key.startswith("ref_"):
                setattr(ref, key[4:], value)
        check_recording(parser, ref)
        opts.ref = ref
    if opts.send_candidate and not opts.builder:
        parser.error("--send-tas requires --builder")
    if not 0 <= opts.max_mae <= 255 or not 0 < opts.min_motion_score <= 1:
        parser.error("use --max-mae in 0..255 and --min-motion-score in (0, 1]")
    if opts.min_run < 2 or opts.min_motion < 1:
        parser.error("require at least two pictures and one distinct change")
    if not 0 <= opts.max_conflict <= 64:
        parser.error("use --max-conflict in 0..64")
    if opts.challenge < 0:
        parser.error("use nonnegative --challenge")
    if opts.steady is not None and not 0 <= opts.steady <= 12:
        parser.error("use --steady in 0..12")
    if not 1 <= opts.motion_window <= 60:
        parser.error("use --motion-window in 1..60")
    if opts.output.suffix != ".json":
        parser.error("--output must end in .json")
    check_paths(parser, opts, [opts.output])
    return opts


def comparison_steps(capture, reference):
    """Estimate reference rows per second. Permit local deviations in the alignment."""
    if (capture.index[0][0] < 0) != (reference.index[0][0] < 0):
        raise ValueError("specify rates for both recordings or use --fps native --ref-fps native")
    if reference.index[0][0] < 0:
        return list(range(len(capture.index))), None
    if (reference.index[-1][0] <= 0 or
            any(a[0] > b[0] for a, b in zip(reference.index, reference.index[1:]))):
        raise ValueError("reference needs increasing timestamps, specify --ref-fps")
    rate = (len(reference.index) - 1) / reference.index[-1][0]
    return [round(rate * t) for t, _, _ in capture.index], rate


@contextmanager
def recording(options):
    with tempfile.TemporaryFile() as scratch:
        reference = Capture(scratch)
        info = dict(video_sha256=digest(options.video))
        decode(reference, options)
        info.update(frames=len(reference.index), capture_sha256=reference.signature.hexdigest(),
                    settings={k: getattr(options, k) for k in
                              ("skip", "frames", "fps", "raw", "crop", "auto_crop", "corners", "overscan",
                               "scale_filter")})
        yield info, reference


def label_comparison(result, reference):
    """Translate internal reference indices back to absolute source video frames."""
    start = result["reference"]["settings"]["skip"]
    result.update(mode="compare", scope="Visual alignment of two recordings. No controller data.")
    for row in result["pictures"]:
        j = row.pop("movie_frame")
        row["reference_frame"] = j + start if j is not None else None
        row["reference_time"] = reference.time(j) if j is not None else None
    for span in result["segments"]:
        del span["sampled_opposing_rows"]
        for side in ("start", "end"):
            j = span.pop("movie_" + side)
            span["reference_" + side] = j + start
            span["reference_time_" + side] = reference.time(j)


def scan(capture, reference, info, view, options):
    if "pads" in info:
        steps = nominal_steps(capture, info["region"])
    else:
        steps, info["average_fps"] = comparison_steps(capture, reference)
    if any(b < a for a, b in zip(steps, steps[1:])):
        raise ValueError("backwards timestamps, specify --fps")
    index = Index(reference, view, options.progress, getattr(options, "smooth", False))
    rate = None
    if getattr(options, "speed", None) is not None:
        positions = steps
        if "pads" in info:
            positions = capture.timing(info["region"])
        elif info["average_fps"] is not None:
            positions = [t * info["average_fps"] for t, _, _ in capture.index]
        steps, rate = pace.adjust(index, capture, positions, options.speed)
    path = index.path(capture, steps, options.progress)
    clock, band = None, BAND
    if getattr(options, "steady", None) is not None:
        path, clock = steady_path(path, steps, len(reference.index))
        band = options.steady
    shift = registration(capture, reference, path, view)
    if band:
        path = refine_path(capture, reference, path, steps, view, shift, band)
    rows = inspect_path(capture, reference, view, path, steps, shift, info, options)
    spans = segments(rows, options)
    settings = {k: getattr(options, k) for k in
                ("skip", "frames", "fps", "raw", "crop", "auto_crop", "corners", "overscan", "scale_filter",
                 "ignore", "shift", "min_run", "min_motion", "min_motion_score", "max_mae",
                 "max_conflict", "challenge")}
    settings.update(steady=getattr(options, "steady", None), motion_window=getattr(options, "motion_window", 1),
                    smooth=getattr(options, "smooth", False), speed=getattr(options, "speed", None))
    result = dict(tool="sentar", version=1, mode="scan", status="review" if spans else "no_segment",
                  video_sha256=options.video_sha256, capture_sha256=capture.signature.hexdigest(),
                  reference={k: v for k, v in info.items() if k != "pads"}, settings=settings,
                  clock=clock, shift=list(shift), compared_pixels=view.pixels, picture_count=len(rows),
                  segments=spans, pictures=rows,
                  scope="Proposed visual alignment only. All pads are from the supplied reference.")
    if rate is not None:
        result["pace"] = rate
    for span in spans:
        for side in ("start", "end"):
            span["video_time_" + side] = capture.time(span["video_" + side] - options.skip)
    if "pads" not in info:
        label_comparison(result, reference)
    return result


def summarize(spans):
    """Count aligned pictures and local interventions, including inconclusive trials."""
    totals = dict(spans=len(spans), pictures=sum(s["pictures"] for s in spans))
    if spans and "hold" in spans[0]:
        for mode in ("hold", "release", "directions"):
            totals[mode] = {key: sum(s[mode][key] for s in spans) for key in spans[0][mode]}
        totals["unresponsive_spans"] = sum(
            s["hold"]["tested"] > 0 and not (s["hold"]["visible"] or s["release"]["visible"])
            for s in spans)
    return totals


def scan_main(argv, comparison=False):
    options = arguments(argv, comparison)
    area = copy(options)
    if comparison:
        area.overscan = max(options.overscan, options.ref.overscan)
    view = View(area)
    options.video_sha256 = digest(options.video)
    with tempfile.TemporaryFile() as scratch:
        capture = Capture(scratch)
        decode(capture, options)
        with (recording(options.ref) if comparison else playback(options)) as (info, reference):
            result = scan(capture, reference, info, view, options)
            if options.challenge and result["segments"]:
                from .challenge import challenge
                challenge(result, capture, reference, info, view, options)
            result["summary"] = summarize(result["segments"])
            if options.review:
                from .scan_review import page
                markup = page(result, view, capture, reference)
    with options.output.open("x", encoding="utf-8") as file:
        json.dump(result, file, indent=2, allow_nan=False)
        file.write("\n")
    if options.review:
        with options.review.open("x", encoding="utf-8") as file:
            file.write(markup)
    describe_scan(result, options.output)
    return 0


def describe_scan(result, output):
    count = len(result["segments"])
    compare = result["mode"] == "compare"
    key, name = ("reference", "reference") if compare else ("movie", "TAS")
    totals = result["summary"]
    if "pace" in result:
        rate = result["pace"]
        if rate["status"] == "inconclusive":
            print("Insufficient evidence for one speed. Scanned at the nominal rate.")
        else:
            print(f"Using {rate['speed']:.6g}× reference playback speed ({rate['status']}).")
    print(f"{count} {'span' if count == 1 else 'spans'} covering "
          f"{totals['pictures']}/{result['picture_count']} pictures for review in {output}")
    if "hold" in totals:
        for mode in ("hold", "release"):
            trial = totals[mode]
            print(f"Against {mode}, {trial['visible']}/{trial['tested']} blocks affected a picture. "
                  f"{trial['favored']} favored the reference and {trial['contradicted']} favored the change.")
        print(f"No visible response to either test in {totals['unresponsive_spans']} tested spans.")
    for row in result["segments"][:16]:
        print(f"Video {row['video_start']}–{row['video_end']} ↔ {name} {row[key+'_start']}–{row[key+'_end']}, "
              f"{row['distinct_motion']} changing pictures, motion overlap {row['motion_score']:.3f}, "
              f"mean error {row['mean_mae']:.3f}")
        if "hold" in row:
            print(f"  Of {row['hold']['tested']} blocks, {row['hold']['favored']} favored the reference over "
                  f"holding the prior buttons and {row['release']['favored']} over releasing all buttons.")
            d = row["directions"]
            if any(d.values()):
                print(f"  Changing only opposing directions, {d['favors_reference']} blocks favored the reference, "
                      f"{d['favors_repair']} favored a repair, {d['inconclusive']} inconclusive, "
                      f"{d['too_many_axes']} skipped. Other buttons and prior states are fixed.")
    print(result["scope"] + " No cheating verdict.")
