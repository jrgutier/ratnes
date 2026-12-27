"""Compare a recording to a pre-existing TAS, without inferring or exporting keys."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import tempfile

from .align import Index, nominal_steps
from .capture import Capture, decode, digest
from .cli import check_paths, check_recording, recording_options
from .evidence import inspect_path, registration, segments
from .reference import playback
from .vision import View


def arguments(argv):
    parser = argparse.ArgumentParser(
        prog="sentar scan", description="Search for aligned excerpts of one known RNM or FM2 movie.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    recording_options(parser)
    parser.add_argument("--tas", dest="candidate", required=True, help="reference input movie")
    parser.add_argument("--send-tas", dest="send_candidate", action="store_true",
                        help="send a local movie to the builder")
    parser.add_argument("-o", "--output", required=True, type=Path, help="new JSON report")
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
    if opts.send_candidate and not opts.builder:
        parser.error("--send-tas requires --builder")
    if not 0 <= opts.max_mae <= 255 or not 0 < opts.min_motion_score <= 1:
        parser.error("use --max-mae in 0..255 and --min-motion-score in (0, 1]")
    if opts.min_run < 2 or opts.min_motion < 1:
        parser.error("require at least two pictures and one distinct change")
    if not 0 <= opts.max_conflict <= 64:
        parser.error("use --max-conflict in 0..64")
    if opts.output.suffix != ".json":
        parser.error("--output must end in .json")
    check_paths(parser, opts, [opts.output])
    return opts


def scan(capture, reference, info, view, options):
    steps = nominal_steps(capture, info["region"])
    if any(b < a for a, b in zip(steps, steps[1:])):
        raise ValueError("backwards timestamps, specify --fps")
    path = Index(reference, view, options.progress).path(capture, steps, options.progress)
    shift = registration(capture, reference, path, view)
    rows = inspect_path(capture, reference, view, path, steps, shift, info, options)
    spans = segments(rows, options)
    settings = {k: getattr(options, k) for k in
                ("skip", "frames", "fps", "raw", "crop", "auto_crop", "corners", "overscan",
                 "ignore", "shift", "min_run", "min_motion", "min_motion_score", "max_mae", "max_conflict")}
    return dict(tool="sentar", version=1, mode="scan", status="review" if spans else "no_segment",
                video_sha256=options.video_sha256, capture_sha256=capture.signature.hexdigest(),
                reference={k: v for k, v in info.items() if k != "pads"}, settings=settings,
                shift=list(shift), compared_pixels=view.pixels, picture_count=len(rows),
                segments=spans, pictures=rows,
                scope="Proposed visual alignment only. All pads are from the supplied reference.")


def scan_main(argv):
    options = arguments(argv)
    view = View(options)
    options.video_sha256 = digest(options.video)
    with tempfile.TemporaryFile() as scratch:
        capture = Capture(scratch)
        decode(capture, options)
        with playback(options) as (info, reference):
            result = scan(capture, reference, info, view, options)
            if options.review:
                from .scan_review import page
                markup = page(result, view, capture, reference)
    with options.output.open("x", encoding="utf-8") as file:
        json.dump(result, file, indent=2, allow_nan=False)
        file.write("\n")
    if options.review:
        with options.review.open("x", encoding="utf-8") as file:
            file.write(markup)
    print(f"{len(result['segments'])} spans for review in {options.output}")
    for row in result["segments"][:16]:
        print(f"Video {row['video_start']}–{row['video_end']} ↔ TAS {row['movie_start']}–{row['movie_end']}, "
              f"{row['distinct_motion']} changing pictures, motion overlap {row['motion_score']:.3f}, "
              f"mean error {row['mean_mae']:.3f}")
    print("All inputs are from the supplied movie. No cheating verdict.")
    return 0
