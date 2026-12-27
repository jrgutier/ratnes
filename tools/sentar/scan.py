"""Align a recording to a TAS or another video, with optional SMB room recovery."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from copy import copy
import json
from pathlib import Path
import re
import tempfile

from .align import BAND, Index, nominal_steps, refine_path, steady_path
from .capture import Capture, decode, digest
from .cli import check_paths, check_recording, coordinates, recording_options
from .evidence import inspect_path, registration, segments
from . import pace
from .reference import playback
from .vision import View


def scan_options(parser):
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--tas", dest="candidate", help="reference input movie")
    source.add_argument("--preset", choices=["badabun"], help="archived crop, timer and klmz 1080M reference")
    parser.add_argument("--send-tas", dest="send_candidate", action="store_true",
                        help="send a local movie to the builder")
    parser.add_argument("--challenge", type=int, default=12, metavar="N",
                        help="test holds, releases and repairs of opposing directions per N rows, 0 disables")
    parser.add_argument("--timeline", type=Path, metavar="FILE.csv",
                        help="write aligned reference inputs, intervening rows and unmatched video frames")
    parser.add_argument("--timecode", type=lambda s: None if s == "off" else coordinates(s), metavar="X,Y,W,H",
                        help="check a separate white MM;SS;FF drop-frame clock starting from zero, or off")
    parser.add_argument("--test-opposites", type=int, metavar="N",
                        help="replace each continuous opposing pair and measure up to N rows after it")
    parser.add_argument("--test-pair", metavar="ROW|longest",
                        help="enumerate P1 pairs from an aligned row or the longest sampled opposing hold")
    parser.add_argument("--recover", type=Path, metavar="DIR",
                        help="use the SMB lift to search room gaps and replay each RNM from power-on")
    parser.add_argument("--room-beam", type=int, default=64, metavar="N",
                        help="room search width, doubled for a vine route")
    parser.add_argument("--audio", action="store_true",
                        help="calibrate pitch and lag, use jump sounds in --recover and compare replay audio")
    parser.add_argument("--compare-run", nargs=3, action="append", default=[], metavar=("NAME", "FILE", "CROP"),
                        help="compare playfields locally in --recover with another run and crop X,Y,W,H")


def comparisons(parser, opts):
    seen, output = set(), []
    for name, path, text in opts.compare_run:
        if not opts.recover or opts.raw or opts.fps == 0:
            parser.error("--compare-run requires --recover and timed video")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,62}", name) or name in seen:
            parser.error("comparison names must be distinct short labels starting with a letter or digit")
        try:
            crop = coordinates(text)
        except ValueError:
            parser.error("--compare-run expects a crop X,Y,W,H")
        if len(crop) != 4 or min(crop) < 0 or min(crop[2:]) < 1:
            parser.error("--compare-run expects a crop X,Y,W,H")
        if not Path(path).is_file():
            parser.error(f"missing comparison recording {path}")
        seen.add(name)
        output.append((name, path, crop))
    return output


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
        scan_options(parser)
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
    if not comparison and opts.preset:
        parser.set_defaults(crop=(740, 17, 1179, 1030), overscan=8, shift=1, timecode=(110, 696, 256, 68),
                            ignore=[(0, 0, 256, 40), (0, 0, 4, 240), (248, 0, 8, 240)],
                            min_motion_score=.5, max_mae=45, challenge=0, test_opposites=39)
        opts = parser.parse_args(argv)
        home = Path("/ratnes/tools/sentar") if opts.builder and not opts.send_candidate else Path(__file__).parent
        opts.candidate = str(home / "examples" / "klmz-1080m.rnm")
    validate(parser, opts, comparison)
    return opts


def validate(parser, opts, comparison):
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
    paths = [opts.output]
    if not comparison:
        opts.compare_run = comparisons(parser, opts)
        if opts.timecode is not None:
            box = opts.timecode
            if len(box) != 4 or min(box) < 0 or min(box[2:]) < 1 or opts.raw or opts.fps == 0:
                parser.error("--timecode needs X,Y,W,H in a timed video")
        if opts.recover:
            paths.append(opts.recover)
            if not 1 <= opts.room_beam <= 256:
                parser.error("use --room-beam in 1..256")
        if opts.audio and (not opts.recover or opts.raw or opts.fps == 0):
            parser.error("--audio needs --recover and a video with timestamps or a numeric frame rate")
        if opts.timeline:
            if opts.timeline.suffix != ".csv":
                parser.error("--timeline must end in .csv")
            paths.append(opts.timeline)
        if opts.test_opposites is not None and opts.test_opposites < 0:
            parser.error("--test-opposites needs a nonnegative number of following rows")
        if opts.test_pair is not None and opts.test_pair != "longest":
            if not opts.test_pair.isdecimal() or len(opts.test_pair) > 10:
                parser.error("--test-pair expects a movie row or longest")
            opts.test_pair = int(opts.test_pair)
    check_paths(parser, opts, paths)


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
            packet, header = info.pop("trace", None), info.pop("header", None)
            result = scan(capture, reference, info, view, options)
            if not comparison and options.timecode:
                from .timecode import read
                result["timecode"] = read(options, capture)
            if options.challenge and result["segments"]:
                from .challenge import challenge
                challenge(result, capture, reference, info, view, options)
            if not comparison and options.test_opposites is not None:
                from .scan_holds import check_holds
                check_holds(result, capture, reference, info, view, options)
            if not comparison and options.test_pair is not None:
                from .scan_pairs import check_pair
                check_pair(result, reference, info, options)
            result["summary"] = summarize(result["segments"])
            assets = None
            if packet is not None:
                from .smb_recovery import recover
                assets = recover(result, capture, reference, info, options, packet, header)
            if options.review:
                from .scan_review import page
                markup = page(result, view, capture, reference, assets)
    with options.output.open("x", encoding="utf-8") as file:
        json.dump(result, file, indent=2, allow_nan=False)
        file.write("\n")
    if options.review:
        with options.review.open("x", encoding="utf-8") as file:
            file.write(markup)
    if not comparison and options.timeline:
        from .scan_timeline import write_timeline
        with options.timeline.open("x", encoding="utf-8", newline="") as file:
            write_timeline(file, result, info["pads"])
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
    if result["settings"].get("test_opposites") is not None:
        holds = [h for span in result["segments"] for h in span["opposite_holds"]]
        favored = sum(h["status"] == "favors_reference" for h in holds)
        alternate = sum(h["status"] == "favors_repair" for h in holds)
        print(f"Of {len(holds)} opposing holds, {favored} favored the reference, {alternate} favored a "
              f"replacement and {len(holds) - favored - alternate} were inconclusive.")
    if result.get("pair", {}).get("status") == "tested":
        pair = result["pair"]
        print(f'At row {pair["movie_start"]}, {pair["matches"]}/{pair["tested"]} pairs reproduced both TAS '
              f'pictures. {pair["matches_without_opposites"]} matched without opposing directions. '
              'The starting state and third-row release are fixed.')
    if "timecode" in result:
        clock = result["timecode"]
        if clock["status"] == "frozen":
            print(f'Timecode from zero to {clock["final_label"]} over {clock["elapsed"]:.3f} seconds. '
                  f'{len(clock["changes"])} steps other than one, {clock["unreadable"]} unreadable pictures.')
        else:
            print(f'Timecode check inconclusive ({clock["status"]}).')
    if "recovery" in result:
        describe_rooms(result["recovery"])
    print(result["scope"] + " No cheating verdict.")


def describe_rooms(recovery):
    for room in recovery["rooms"]:
        print(f'{room["name"]}.rnm matched {room["ram_matches"]}/{room["predicted_rows"]} predicted '
              f'RAM states on fresh replay. Exit reached {room["exit_reached"]}. '
              f'{room["within_four"]}/{room["visible"]} measured player and scroll positions within 4 px.')
    clock = recovery["status_clock"]
    if clock["status"] == "measured":
        print(f'One reference clock · {clock["all_matched"]}/{clock["all_readable"]} complete readings and '
              f'{clock["events_matched"]}/{len(clock["score_events"])} score transitions within two rows.')
    for run in recovery["comparisons"]:
        for trial in run["rooms"]:
            seam = trial.get("seam", {})
            if seam.get("status") == "split_fits_better":
                print(f'{trial["room"]} · TAS above line {seam["cut"]}, {run["name"]} below fits better '
                      'than either alone in the tested band. Inspect the pictures.')
