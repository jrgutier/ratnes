"""Reproduce an RNM and its video measurements from a full or compact report."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import tempfile

from . import cli
from .calibrate import Registered
from .capture import Capture, decode, digest
from .clock_audit import Audit, describe as describe_clock
from .reference import playback
from .record import SETTINGS, fingerprint, integers, pack, positions, validate
from .replay import input_row, progress, summary
from .review import Gallery, page
from .timing import describe, measure, source_times
from .vision import Matcher


def parameters(parser, request, data):
    """Only read numeric geometry and scoring choices. Paths and commands come from the CLI."""
    settings = data["settings"]
    if not isinstance(settings, dict) or set(settings) - set(SETTINGS):
        raise ValueError("unknown verification settings")
    opts = cli.arguments().parse_args(["game", "video", "-o", "out.rnm"])
    for name, value in settings.items():
        setattr(opts, name, value)
    opts.skip, opts.frames = data["changes"][0][0], data["picture_count"]
    opts.video = request.video
    if opts.scale_filter not in ("area", "neighbor") or opts.metric not in ("rgb", "luma", "edges"):
        raise ValueError("unknown color metric or sampling mode")
    if type(opts.raw) is not bool or not all(type(v) is int for v in (
            opts.shift, opts.overscan, opts.outliers, opts.bad_lines)):
        raise ValueError("invalid capture options")
    if opts.fps is not None and (type(opts.fps) not in (int, float)
                                 or not 0 <= opts.fps < math.inf
                                 or opts.fps and not math.isfinite(2**32 / opts.fps)):
        raise ValueError("invalid capture rate")
    if not isinstance(opts.ignore, list) or not all(integers(box, 4) for box in opts.ignore):
        raise ValueError("invalid mask")
    if opts.crop is not None and not integers(opts.crop, 4):
        raise ValueError("invalid crop")
    if opts.corners is not None and (opts.crop or not integers(opts.corners, 8)):
        raise ValueError("invalid screen corners")
    if not all(t is None or (type(t) is int and 0 <= t <= 255)
               for t in (opts.pixel_limit, opts.track, opts.backtrack, opts.exhaustive)):
        raise ValueError("invalid measurement limits")
    if opts.outliers < 0 or opts.bad_lines < 0:
        raise ValueError("negative error allowance")
    if (sum(t is not None for t in (opts.exhaustive, opts.backtrack, opts.track)) > 1
            or opts.exhaustive is not None and (opts.metric != "rgb" or opts.pixel_limit is not None)
            or opts.metric == "edges" and any(t is not None for t in (opts.backtrack, opts.track, opts.pixel_limit))
            or opts.pixel_limit is None and opts.bad_lines):
        raise ValueError("inconsistent measurement limits")
    cli.check_recording(parser, opts)
    return opts


def read(path):
    data = json.loads(path.read_bytes())
    try:
        if not isinstance(data, dict) or data["tool"] != "sentar":
            raise ValueError("expected a sentar extraction report or compact check")
        if data.get("format") == "check-v1":
            return validate(data)
        return validate(pack(data))
    except (IndexError, AttributeError, KeyError, TypeError) as exc:
        raise ValueError("missing or invalid field in sentar record") from exc


class RGB:
    @staticmethod
    def rgb(frame):
        return frame  # Reference playback already applied the emulator palette.


def remeasure(source, reference, info, data, opts, review):
    """The reference comes from an independent movie playback, never from cached trials."""
    capture = Registered(source, data["offsets"]) if data["offsets"] else source
    matcher = Matcher(capture, [], RGB, opts)
    marks = [v - opts.skip for v in data["marks"]]
    gallery = Gallery(opts.frames, marks) if review else None
    pictures = []
    for index, (frame, row) in enumerate(positions(data)):
        video = reference.picture(row)
        _, measurements = matcher.inspect(index, video)
        if gallery:
            gallery.consider(index, video, measurements)
        t = source.index[index][0]
        pictures.append(dict(video_frame=frame, movie_frame=row, seconds=t if t >= 0 else None, **measurements))
        progress(opts, "remeasured", index + 1, opts.frames)
    if fingerprint(pictures) != data["measurements_sha256"]:
        raise ValueError("video measurements or picture positions differ from the record")
    pads = info["pads"]
    players = 2 if any(p >> 8 for p in pads) else 1
    inputs = [input_row(i, pad, [pad], players) for i, pad in enumerate(pads, data["start_frame"])]
    report = dict(tool="sentar", status="replayed", mode="candidate", region=data["region"],
                  movie_sha256=data["movie_sha256"], start_frame=data["start_frame"],
                  picture_count=len(pictures), history_scope="candidate", settings=data["settings"],
                  summary=summary(pictures, inputs, matcher.view.lines), search={}, pictures=pictures, inputs=inputs)
    if opts.audit_clock:
        audit = Audit(matcher, [p["movie_frame"] for p in pictures], opts.audit_clock)
        for row in range(data["start_frame"], data["movie_frames"]):
            audit.consider(row, reference.picture(row))
            progress(opts, "tested alignment of", row - data["start_frame"] + 1, len(pads))
        report["clock_audit"] = audit.report(opts.skip)
    if getattr(opts, "holdout", None):
        from .holdout import check as hidden
        target = data if getattr(opts, "fit_clock", False) else None
        report["holdout"] = hidden(capture, reference, matcher, opts, report, review, target)
    if marks:
        report["timing"] = measure(report, *data["marks"])
        if not opts.raw:
            source_times(report["timing"], opts.video)
        if getattr(opts, "cues", None):
            from .onset import check as check_cues
            patches = report.setdefault("cue_patches", []) if review else None
            report["cue_audit"] = check_cues(capture, reference, opts, data, report["timing"], patches)
    return report, gallery.encode(matcher, capture) if gallery else None


def check(options, data, opts):
    if digest(opts.video) != data["video_sha256"]:
        raise ValueError("different video file from verification record")
    options.verify_from = data["start_frame"]
    with playback(options) as (info, ref):
        expected = dict(rom_sha256=data["rom_sha256"], region=data["region"], frames=data["movie_frames"],
                        tas_sha256=data["movie_sha256"], replay_chain_sha256=data["replay_chain_sha256"])
        for key, value in expected.items():
            if info[key] != value:
                raise ValueError(f"{key} differs from the recorded replay")
        with tempfile.TemporaryFile() as file:
            capture = Capture(file)
            decode(capture, opts)
            if data["capture_sha256"] and capture.signature.hexdigest() != data["capture_sha256"]:
                raise ValueError("decoded RGB or timestamps differ, check the FFmpeg build and video settings")
            if options.cues_from:
                from .cue_transfer import locate, translated
                data["location"] = locate(capture, ref, opts, data)
                data["marks"] = data["location"]["marks"]
                if data["marks"]:
                    opts.cues = [translated(box, s) for box, s in zip(opts.cues, data["location"]["shifts"])]
            report, gallery = remeasure(capture, ref, info, data, opts, options.review)
            if options.cues_from:
                report["location"] = data["location"]
            return report, gallery


def checks(parser, options, data):
    opts = parameters(parser, options, data)
    opts.progress = options.progress
    data.pop("clock_audit", None)
    data.pop("cue_audit", None)
    data.pop("holdout", None)
    data.pop("location", None)
    opts.holdout = options.holdout
    opts.fit_clock = options.fit_clock is not None
    if opts.fit_clock and not (opts.holdout and options.audit_clock):
        parser.error("--fit-clock needs --holdout and --audit-clock")
    if opts.holdout:
        from .holdout import regions
        regions(opts)
    opts.audit_clock = options.audit_clock
    cli.check_clock(parser, opts)
    if options.time:
        data["marks"] = options.time
        validate(data)
    opts.cues = options.cues
    if options.cues_from:
        from .cue_transfer import template
        if options.cues or options.time:
            parser.error("--cues-from replaces --time and --cues")
        opts.cues, opts.cue_hashes, opts.cue_source = template(options.cues_from)
        opts.cue_shift = options.cue_shift or 0
        if not 0 <= opts.cue_shift <= 4:
            parser.error("--cue-shift must be 0..4 pixels")
    elif options.cue_shift is not None:
        parser.error("--cue-shift needs --cues-from")
    if opts.cues:
        from .onset import area
        if not options.cues_from and (not data["marks"] or not data["marks"][0]):
            parser.error("--cues requires --time or saved marks, with a preceding picture for each")
        if opts.track is None and opts.backtrack is None:
            parser.error("--cues needs a recorded --track or --backtrack tile limit")
        opts.cue_window = 8 if options.cue_window is None else options.cue_window
        if not 1 <= opts.cue_window <= 120:
            parser.error("--cue-window must be between 1 and 120 rows")
        for box in opts.cues:
            area(opts, box)
    elif options.cue_window is not None:
        parser.error("--cue-window needs --cues or --cues-from")
    return opts


def arguments():
    parser = argparse.ArgumentParser(prog="sentar verify", description=(
        "Recheck an RNM and image measurements without rerunning the input search."))
    parser.add_argument("rom")
    parser.add_argument("video")
    parser.add_argument("candidate", metavar="movie.rnm", help="the recovered controller movie")
    parser.add_argument("--record", type=Path, help="report or compact check (default .json beside the movie)")
    parser.add_argument("-o", "--output", type=Path, help="write a new compact check after successful verification")
    parser.add_argument("--review", type=Path, help="recreate an offline visual comparison")
    parser.add_argument("--audit-clock", type=int, default=0, metavar="N",
                        help="check all ordered placements within N rows under recorded image limits (1..16)")
    parser.add_argument("--time", type=int, nargs=2, metavar=("FIRST", "LAST"),
                        help="replace any marks with two source picture numbers")
    parser.add_argument("--cues", type=cli.coordinates, nargs=2, metavar=("X,Y,W,H", "X,Y,W,H"),
                        help="check the two marked transitions in explicit rectangles, even inside masks")
    parser.add_argument("--cues-from", type=Path, metavar="CHECK",
                        help="locate both events using replay patch digests from a previous --cues check")
    parser.add_argument("--cue-shift", type=int, metavar="N",
                        help="also look for each cue up to N pixels away in the new replay (0..4)")
    parser.add_argument("--cue-window", type=int, metavar="N",
                        help="search up to N rows either side of each mapped mark, default 8 (1..120)")
    parser.add_argument("--holdout", action="append", type=cli.coordinates, metavar="X,Y,W,H",
                        help="check a masked region on every picture after replay, repeat for more areas")
    parser.add_argument("--fit-clock", type=Path, metavar="FILE",
                        help="save a separate check if every --holdout fits on one --audit-clock alignment")
    parser.add_argument("--builder", action="store_true", help="replay on the builder, measure video here")
    parser.add_argument("--send-rom", action="store_true", help="use a local ROM with the builder")
    parser.add_argument("--send-movie", dest="send_candidate", action="store_true", help="use a local RNM with the builder")
    parser.add_argument("--ratnes", help="path to the ratnes executable")
    parser.add_argument("--progress", type=int, default=1000)
    parser.set_defaults(send_prefix=False)
    return parser


def verify_main(argv):
    parser = arguments()
    options = parser.parse_args(argv)
    if options.progress < 0 or ((options.send_candidate or options.send_rom) and not options.builder):
        parser.error("use nonnegative --progress and only send files with --builder")
    cli.check_paths(parser, options, [p for p in (options.output, options.fit_clock) if p])
    data = read(options.record or Path(options.candidate).with_suffix(".json"))
    opts = checks(parser, options, data)
    report, gallery = check(options, data, opts)
    if "location" in report:
        from .cue_transfer import describe as describe_location
        print(describe_location(report["location"]))
    if "clock_audit" in report:
        data["clock_audit"] = report["clock_audit"]
        print(describe_clock(report["clock_audit"]))
    if "cue_audit" in report:
        from .onset import describe as describe_cues
        data["cue_audit"] = report["cue_audit"]
        print(describe_cues(report["cue_audit"]))
    if "holdout" in report:
        from .holdout import describe as describe_hidden
        data["holdout"] = report["holdout"]
        print(describe_hidden(report["holdout"]))
    if options.review:
        with options.review.open("x", encoding="utf-8") as out:
            out.write(page(report, gallery))
    if options.output:
        with options.output.open("x", encoding="utf-8") as out:
            json.dump(data, out, indent=2, allow_nan=False)
            out.write("\n")
    print(f"Verified {data['movie_frames']} movie rows and {opts.frames} video measurements. "
          f"Raw picture check starts at row {options.verify_from}.")
    if "timing" in report:
        print(describe(report["timing"]))
    print("This reproduces the recorded comparison. It cannot establish who supplied the inputs.")
    if options.fit_clock:
        fitted = report["fitted"]
        if fitted is None:
            print("No ordered alignment fits all hidden regions with unchanged image shifts. No fitted check saved.")
            return 1
        with options.fit_clock.open("x", encoding="utf-8") as out:
            json.dump(fitted, out, indent=2, allow_nan=False)
            out.write("\n")
        count = fitted["clock_fit"]["moved"]
        print(f"Separate fit in {options.fit_clock}. Moved {count} pictures using the hidden regions.")
        if fitted["marks"]:
            print(describe(measure(fitted, *fitted["marks"])))
    return 1 if options.cues_from and not data["marks"] else 0
