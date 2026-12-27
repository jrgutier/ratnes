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
from .replay import ROOT, solve

DEFAULT_PADS = ".,A,B,BA,T,S,U,D,L,R,LA,RA,LB,RB,LBA,RBA,UL,UR,DL,DR"


def pads(text):
    if text.lower() == "all":
        return list(range(256))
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
        "Infer player-one inputs from video using ratnes. A replay is not a cheating verdict."),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    parser.add_argument("rom", help="ROM path, on the Linux builder if using --builder")
    parser.add_argument("video", help="local recording")
    parser.add_argument("-o", "--output", required=True, type=Path, help="new .rnm file")
    parser.add_argument("--report", type=Path, help="new JSON report (default beside movie)")
    parser.add_argument("--ratnes", help="path to the ratnes executable")
    parser.add_argument("--builder", action="store_true", help="decode here and solve via tools/builder.sh")
    parser.add_argument("--progress", type=int, default=100, metavar="N", help="report every N steps, 0 to mute")
    source = parser.add_argument_group("recording")
    source.add_argument("--skip", type=int, default=0, help="discard this many video pictures first")
    source.add_argument("--frames", type=int, help="take exactly this many pictures after --skip")
    source.add_argument("--fps", type=rate, help="override timestamps with a rate or native (one per step)")
    source.add_argument("--raw", action="store_true", help="packed 256x240 RGB24 file, default native rate")
    box = source.add_mutually_exclusive_group()
    box.add_argument("--crop", type=coordinates, metavar="X,Y,W,H", help="source viewport")
    box.add_argument("--corners", type=coordinates, metavar="X0,Y0,...,X3,Y3",
                     help="screen corners in source pixels, TL TR BL BR")
    source.add_argument("--overscan", type=int, default=0, help="NES rows absent at both top and bottom")
    source.add_argument("--ignore", type=coordinates, action="append", default=[], metavar="X,Y,W,H",
                        help="exclude a rectangle in NES coordinates, repeatable")
    source.add_argument("--shift", type=int, default=0, help="allow this many pixels of translation (0-4)")
    search = parser.add_argument_group("input search")
    search.add_argument("--prefix", help="known .rnm or .fm2 opening, on the same host as the ROM")
    search.add_argument("--start", type=int, help="known movie rows or idle frames before picture 0")
    search.add_argument("--find-start", type=int, default=0, metavar="N", help="try 0..N additional idle frames")
    search.add_argument("--pads", type=pads, default=DEFAULT_PADS, help="candidate pad combinations or all")
    search.add_argument("--beam", type=int, default=8, help="surviving branches per step")
    search.add_argument("--lookahead", type=int, default=1, help="future held-input frames for ranking")
    search.add_argument("--jitter", type=int, default=0, help="allow up to N frames of accumulated drift")
    search.add_argument("--exhaustive", type=int, metavar="T", help="keep all paths within T per RGB channel")
    search.add_argument("--max-states", type=int, default=4096, help="exhaustive frontier limit")
    return parser


def validate(parser, opts):
    for name in ("skip", "start", "progress", "find_start", "lookahead", "jitter"):
        if (getattr(opts, name) or 0) < 0:
            parser.error(f"--{name.replace('_', '-')} must be nonnegative")
    for name in ("frames", "beam", "max_states"):
        value = getattr(opts, name)
        if value is not None and value <= 0:
            parser.error(f"--{name.replace('_', '-')} must be positive")
    if not 0 <= opts.shift <= 4 or not 0 <= opts.overscan < HEIGHT // 2 - opts.shift:
        parser.error("invalid --shift or --overscan")
    for box in opts.ignore + ([opts.crop] if opts.crop is not None else []):
        if len(box) != 4 or min(box[:2]) < 0 or min(box[2:]) <= 0:
            parser.error("rectangles need X,Y,W,H with nonnegative origin and positive size")
    if any(x + w > WIDTH or y + h > HEIGHT for x, y, w, h in opts.ignore):
        parser.error("--ignore must be within the NES screen")
    if opts.corners and (len(opts.corners) != 8 or min(opts.corners) < 0):
        parser.error("--corners needs four X,Y pairs")
    if opts.raw and (opts.crop or opts.corners or opts.overscan):
        parser.error("--raw already has NES dimensions, use --ignore to mask borders")
    if opts.exhaustive is not None:
        if not 0 <= opts.exhaustive <= 255:
            parser.error("--exhaustive tolerance must be in 0..255")
        if opts.jitter or opts.find_start:
            parser.error("--exhaustive requires fixed timing and start")
    if opts.output.suffix != ".rnm":
        parser.error("--output must end in .rnm")
    opts.report = opts.report or opts.output.with_suffix(".json")
    if opts.report.resolve() == opts.output.resolve():
        parser.error("movie and report must have different paths")
    for path in (opts.output, opts.report):
        if path.exists() or path.is_symlink() or not path.parent.is_dir():
            parser.error(f"choose a new file in an existing directory for {path}")


def remote(capture, options):
    # Transfer only the normalized screen pictures and solver parameters.
    args = vars(options).copy()
    for key in ("output", "report", "video"):
        del args[key]
    args["ratnes"] = args["ratnes"] or "/work/build/ratnes-dev"
    command = ["tools/builder.sh", "run", "env", "TMPDIR=/work", "python3", "-B",
               "-m", "tools.sentar.worker", json.dumps(args)]
    capture.file.seek(0)
    reply = subprocess.run(command, cwd=ROOT, stdin=capture.file, stdout=subprocess.PIPE, check=True)
    report, text = json.loads(reply.stdout)
    if report["picture_count"] != len(capture.index):
        raise ValueError("builder received a different number of pictures")
    return report, text


def publish(options, report, text):
    if text is not None:
        with options.output.open("x", encoding="utf-8", newline="\n") as file:
            file.write(text)
    with options.report.open("x", encoding="utf-8") as file:
        json.dump(report, file, indent=2, allow_nan=False)
        file.write("\n")
    if text is None:
        at = report["search"]["stopped_at_step"]
        if report["status"] == "state_limit":
            print(f"Inconclusive at step {at}, state limit exceeded. See {options.report}")
            return 3
        print(f"No match under the specified constraints at step {at}. See {options.report}")
        return 1
    info = report["summary"]
    print(f"Replayed {options.output} from power-on. Report in {options.report}")
    print(f"{info['exact_pictures']}/{report['picture_count']} exact pictures, "
          f"mean RGB error {info['mean_mae']}, worst 8x8 error {info['worst_tile_mae']} "
          f"at video frame {info['worst_video_frame']}")
    label = "matching histories" if report["mode"] == "exhaustive" else "retained ties (heuristic)"
    print(f"{report['histories']} {label}, {info['ambiguous_inputs']}/{len(report['inputs'])} "
          "inputs with alternatives. No cheating verdict.")
    return 0


def main(argv=None):
    parser = arguments()
    options = parser.parse_args(argv)
    validate(parser, options)
    try:
        options.video_sha256 = digest(options.video)
        with tempfile.TemporaryFile() as scratch:
            capture = Capture(scratch)
            decode(capture, options)
            report, text = (remote if options.builder else solve)(capture, options)
        return publish(options, report, text)
    except (OSError, PipeClientError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"sentar: {exc}", file=sys.stderr)
        return 2
