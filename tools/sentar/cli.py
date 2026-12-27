"""Command line for sentar, the offline inverse of ratnes."""
from __future__ import annotations

import argparse
from fractions import Fraction
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile

from tools.video.movie_util import PAD_ORDER
from tools.video.pipe_client import PipeClientError
from .capture import Capture, HEIGHT, WIDTH, decode, digest
from .replay import solve
from .review import page
from .search import opposing
from .worker import remote, stage_inputs


def pads(text):
    if text.lower() == "common":
        directions = ("", "U", "D", "L", "R", "UL", "UR", "DL", "DR", "RL", "UD")
        choices = [d + a or "." for d in directions for a in ("", "A", "B", "BA")]
        text = ",".join(choices + ["T", "S"])
    if text.lower() == "all":
        return list(range(256))
    if text.lower() == "no-opposites":
        return [p for p in range(256) if not opposing(p)]
    result = []
    for token in text.upper().split(","):
        token = token.strip()
        letters = token.replace(".", "")
        if (not token or any(c not in PAD_ORDER for c in letters)
                or len(letters) != len(set(letters))):
            raise argparse.ArgumentTypeError("use comma-separated pads like .,R,RB,RA,T or all")
        value = sum(128 >> PAD_ORDER.index(c) for c in letters)
        if value not in result:
            result.append(value)
    return result


def coordinates(text):
    return tuple(int(v) for v in text.split(","))


def viewport(text):
    return "auto" if text == "auto" else coordinates(text)


def rate(text):
    if text == "native":
        return 0
    try:
        value = float(Fraction(text))
        if math.isfinite(value) and value > 0:
            return value
    except (ValueError, OverflowError, ZeroDivisionError):
        pass
    raise argparse.ArgumentTypeError("use native, a positive number or a ratio like 60000/1001")


def arguments():
    parser = argparse.ArgumentParser(prog="sentar", description=(
        "Infer controller inputs from video using ratnes. A replay cannot establish cheating."),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    parser.add_argument("rom", help="ROM path or single-ROM ZIP (use --send-rom for a local file with --builder)")
    parser.add_argument("video", help="local recording")
    parser.add_argument("-o", "--output", required=True, type=Path, help="new .rnm file")
    parser.add_argument("--report", type=Path, help="new JSON report (default beside movie)")
    parser.add_argument("--review", type=Path, metavar="FILE.html", help="write a visual comparison offline")
    parser.add_argument("--ratnes", help="path to the ratnes executable")
    parser.add_argument("--builder", action="store_true", help="decode here and solve via tools/builder.sh")
    parser.add_argument("--send-rom", action="store_true", help="transfer a local ROM to the builder sandbox")
    parser.add_argument("--send-prefix", action="store_true", help="transfer the local --prefix to the builder sandbox")
    parser.add_argument("--send-candidate", action="store_true",
                        help="transfer the local --candidate to the builder sandbox")
    parser.add_argument("--progress", type=int, default=100, metavar="N",
                        help="report every N steps (trials in backtracking), 0 to mute")
    source = parser.add_argument_group("recording")
    source.add_argument("--skip", type=int, default=0, help="discard this many video pictures first")
    source.add_argument("--frames", type=int, help="take exactly this many pictures after --skip")
    source.add_argument("--fps", type=rate, help="override timestamps with a rate or native (one per step)")
    source.add_argument("--raw", action="store_true", help="packed 256x240 RGB24 file, default native rate")
    box = source.add_mutually_exclusive_group()
    box.add_argument("--crop", type=viewport, metavar="X,Y,W,H|auto",
                     help="source viewport or auto to detect black bars")
    box.add_argument("--corners", type=coordinates, metavar="X0,Y0,...,X3,Y3",
                     help="screen corners in source pixels, TL TR BL BR")
    source.add_argument("--overscan", type=int, default=0, help="NES rows absent at both top and bottom")
    source.add_argument("--ignore", type=coordinates, action="append", default=[], metavar="X,Y,W,H",
                        help="exclude a rectangle in NES coordinates, repeatable")
    source.add_argument("--shift", type=int, default=0, help="allow this many pixels of translation (0-4)")
    search = parser.add_argument_group("input search")
    movie = search.add_mutually_exclusive_group()
    movie.add_argument("--prefix", help="known .rnm or .fm2 opening, on the builder unless sent explicitly")
    movie.add_argument("--candidate", help="check a supplied movie from --start instead of running the beam")
    search.add_argument("--start", type=int, help="known movie rows or idle frames before picture 0")
    search.add_argument("--find-start", type=int, default=0, metavar="N", help="try 0..N additional idle frames")
    search.add_argument("--pads", type=pads, default="common",
                        help="player one combinations like .,R,RA,T or common, no-opposites, all")
    search.add_argument("--pads2", type=pads, default=".",
                        help="player two choices, tried in combination with every --pads choice")
    search.add_argument("--beam", type=int, default=8, help="surviving branches per step")
    search.add_argument("--lookahead", type=int, default=2, help="future held-input frames for ranking")
    search.add_argument("--jitter", type=int, default=0, help="allow up to N frames of accumulated drift")
    search.add_argument("--refine", type=int, default=0, metavar="N",
                        help="try up to N single-input corrections with full suffix replay, then audit")
    search.add_argument("--audit", action="store_true",
                        help="check which individual input changes preserve sampled replay pictures")
    mode = search.add_mutually_exclusive_group()
    mode.add_argument("--exhaustive", type=int, metavar="T", help="keep all paths within T per RGB channel")
    mode.add_argument("--backtrack", type=int, metavar="T", help="find one path with every 8x8 tile MAE at most T")
    search.add_argument("--max-trials", type=int, default=20000, help="limit controller trials in --backtrack")
    search.add_argument("--outliers", type=int, default=0, metavar="N",
                        help="allow N pixels per picture to exceed --exhaustive T")
    search.add_argument("--max-states", type=int, default=4096,
                        help="frontier, backtracking state limit or beam batch size")
    return parser


def check_corners(parser, coordinates):
    if len(coordinates) != 8 or min(coordinates) < 0:
        parser.error("--corners needs four X,Y pairs")
    # FFmpeg expects top-left, top-right, bottom-left, bottom-right.
    points = [(coordinates[i], coordinates[i + 1]) for i in (0, 2, 6, 4)]
    for i, (x, y) in enumerate(points):
        a, b = points[i - 1]
        c, d = points[(i + 1) % 4]
        if (x - a) * (d - y) <= (y - b) * (c - x):
            parser.error("--corners must form a convex screen in TL TR BL BR order")


def validate(parser, opts):
    for name in ("rom", "prefix", "candidate"):
        if getattr(opts, "send_" + name) and not (opts.builder and getattr(opts, name)):
            parser.error(f"--send-{name} requires --builder and a {name} file")
    if opts.candidate and (opts.exhaustive is not None or opts.backtrack is not None or
                           opts.jitter or opts.find_start):
        parser.error("--candidate checks one movie at a fixed start and timing, optionally with --refine or --audit")
    for name in ("skip", "start", "progress", "find_start", "lookahead", "jitter", "refine"):
        if (getattr(opts, name) or 0) < 0:
            parser.error(f"--{name.replace('_', '-')} must be nonnegative")
    for name in ("frames", "beam", "max_states", "max_trials"):
        value = getattr(opts, name)
        if value is not None and value <= 0:
            parser.error(f"--{name.replace('_', '-')} must be positive")
    if not 0 <= opts.shift <= 4 or not 0 <= opts.overscan < HEIGHT // 2 - opts.shift:
        parser.error("invalid --shift or --overscan")
    opts.auto_crop = opts.crop == "auto"
    for box in opts.ignore + ([opts.crop] if opts.crop and not opts.auto_crop else []):
        if len(box) != 4 or min(box[:2]) < 0 or min(box[2:]) <= 0:
            parser.error("rectangles need X,Y,W,H with nonnegative origin and positive size")
    if any(x + w > WIDTH or y + h > HEIGHT for x, y, w, h in opts.ignore):
        parser.error("--ignore must be within the NES screen")
    if opts.corners:
        check_corners(parser, opts.corners)
    if opts.raw and (opts.crop or opts.corners or opts.overscan):
        parser.error("--raw already has NES dimensions, use --ignore to mask borders")
    if opts.outliers < 0 or (opts.outliers and opts.exhaustive is None):
        parser.error("--outliers must be nonnegative and requires --exhaustive")
    if opts.backtrack is not None:
        if not 0 <= opts.backtrack <= 255:
            parser.error("--backtrack tolerance must be in 0..255")
        if opts.jitter or opts.find_start or opts.refine:
            parser.error("--backtrack requires fixed timing and start and cannot use --refine")
    if opts.exhaustive is not None:
        if not 0 <= opts.exhaustive <= 255:
            parser.error("--exhaustive tolerance must be in 0..255")
        if opts.audit or opts.refine:
            parser.error("--exhaustive already enumerates matches and cannot use --audit or --refine")
        if opts.jitter or opts.find_start:
            parser.error("--exhaustive requires fixed timing and start")
    if opts.output.suffix != ".rnm":
        parser.error("--output must end in .rnm")
    opts.report = opts.report or opts.output.with_suffix(".json")
    paths = [opts.output, opts.report]
    if opts.review:
        paths.append(opts.review)
    if len({p.resolve() for p in paths}) != len(paths):
        parser.error("outputs must have different paths")
    for path in paths:
        if path.exists() or path.is_symlink() or not path.parent.is_dir():
            parser.error(f"choose a new file in an existing directory for {path}")


def print_constraints(c):
    baseline = c["minimum_outliers_without_opposites"]
    restricted = str(baseline) if baseline is not None else "no match within budget"
    print(f"Smallest per-picture outlier budget is {c['minimum_outliers']}. "
          f"Without opposing directions, {restricted}.")
    low, high = c["min_opposing_frames"], c["max_opposing_frames"]
    if low == high:
        unit = "row" if high == 1 else "rows"
        print(f"Every match has {low} inferred {unit} with opposing directions.")
    else:
        print(f"Matching histories include {low} to {high} inferred rows with opposing directions.")
    rows = c["forced_opposing_rows"]
    if rows:
        where = ", ".join(map(str, rows[:10]))
        rest = f" (and {len(rows) - 10} more)" if len(rows) > 10 else ""
        unit = "row" if len(rows) == 1 else "rows"
        print(f"All matches require opposing directions on movie {unit} {where}{rest}.")


def publish(options, report, text, gallery):
    if text is not None:
        with options.output.open("x", encoding="utf-8", newline="\n") as file:
            file.write(text)
    with options.report.open("x", encoding="utf-8") as file:
        json.dump(report, file, indent=2, allow_nan=False)
        file.write("\n")
    if text is None:
        at = report["search"]["movie_frame"]
        if report["status"] in ("trial_limit", "state_limit"):
            limit = report["status"].replace("_", " ")
            print(f"Inconclusive at movie frame {at}, {limit} reached. See {options.report}")
            return 3
        print(f"No match under the specified constraints at movie frame {at}. See {options.report}")
        return 1
    if gallery:
        with options.review.open("x", encoding="utf-8") as file:
            file.write(page(report, gallery))
        print(f"Visual review in {options.review}")
    info = report["summary"]
    print(f"Replayed {options.output} from power-on. Report in {options.report}")
    print(f"{info['exact_pictures']}/{report['picture_count']} exact pictures, "
          f"mean RGB error {info['mean_mae']}, worst 8x8 error {info['worst_tile_mae']} "
          f"at video frame {info['worst_video_frame']}")
    if report["history_scope"] in ("first_match", "candidate"):
        action = "Checked the supplied movie" if report["history_scope"] == "candidate" else (
            "Stopped at the first matching movie")
        print(f"{action}. Alternatives unchecked. No cheating verdict.")
        return 0
    count = report["histories"]
    labels = {"all_matches": ("matching history", "matching histories"),
              "retained_ties": ("retained history (heuristic)", "retained ties (heuristic)"),
              "single_edits": ("replay after checking single-input alternatives",
                               "replays including single-input alternatives"),
              "sampled_edits": ("replay preserving the sampled pictures", "replays preserving the sampled pictures")}
    label = labels[report["history_scope"]][0 if count == "1" else 1]
    if len(count) > 18:
        count = (f"{len(count)}-digit count of" if count.isdecimal() else "Large number of")
    print(f"{count} {label}, {info['ambiguous_inputs']}/{len(report['inputs'])} "
          "inputs with alternatives. No cheating verdict.")
    if report["history_scope"] == "sampled_edits":
        print(f"{report['refinement']['raw_histories']} of these also preserve all "
              f"{info['missing_pictures']} unsampled pictures.")
    if "constraints" in report:
        print_constraints(report["constraints"])
    return 0


def main(argv=None):
    parser = arguments()
    options = parser.parse_args(argv)
    validate(parser, options)
    try:
        options.video_sha256 = digest(options.video)
        with tempfile.TemporaryFile() as scratch:
            attachments = stage_inputs(options, scratch)
            capture = Capture(scratch)
            decode(capture, options)
            if options.builder:
                result = remote(capture, options, attachments)
            else:
                result = solve(capture, options)
        return publish(options, *result)
    except subprocess.CalledProcessError as exc:
        print(f"sentar: {exc.cmd[0]} exited with status {exc.returncode}", file=sys.stderr)
        return 2
    except (OSError, PipeClientError, ValueError) as exc:
        print(f"sentar: {exc}", file=sys.stderr)
        return 2
