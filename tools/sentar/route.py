"""Search a standalone SMB route and verify an RNM without a reference movie."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import tempfile

from tools.video.pipe_client import default_ratnes_cmd
from .capture import Capture, decode
from .cli import check_recording, source_options
from .replay import ROOT
from .smb_export import bundle
from .smb_opening import compare_capture, opening
from .smb_route import check
from .smb_worker import identity, run


def options(argv):
    parser = argparse.ArgumentParser(prog="sentar route", description=__doc__)
    parser.add_argument("rom", help="standalone cartridge path, inside the sandbox with --builder")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--video", help="short 1-1 opening, select from the first visible 400")
    source.add_argument("--plan", type=Path, help="longer route with measured poses and time windows")
    source_options(parser.add_argument_group("opening clip"), "--")
    parser.add_argument("--width", type=int, default=64, help="automatic opening beam width")
    parser.add_argument("--boot", type=int, default=26, help="neutral ticks before Start in opening mode")
    parser.add_argument("--ratnes", help="Ratnes executable")
    parser.add_argument("--builder", action="store_true", help="search on the project builder")
    parser.add_argument("--states", action="store_true", help="save every full machine state")
    parser.add_argument("--pictures", action="store_true", help="export Ratnes screens and palette")
    parser.add_argument("--probe", type=int, default=0, metavar="ROWS",
                        help="check single-bit alternatives on the full console, typically 2")
    parser.add_argument("--lift-probe", type=int, default=0, metavar="TICKS",
                        help="test all 144 non-opposing P1 choices in the lift, typically 6")
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("-o", "--output", type=Path, required=True, help="new directory for results")
    parser.set_defaults(shift=0, send_rom=False, progress=1, ignore=[])
    opts = parser.parse_args(argv)
    if opts.output.exists() or opts.output.is_symlink():
        parser.error("choose a new output directory")
    if not 0 <= opts.probe <= 60 or not 0 <= opts.lift_probe <= 60:
        parser.error("each substitution window must be between 0 and 60")
    if opts.video:
        check_recording(parser, opts)
        if not opts.frames:
            parser.error("choose the number of opening pictures with --frames")
        if opts.raw and opts.fps is None:
            opts.fps = 0
    elif (opts.skip or opts.frames or opts.fps is not None or opts.raw or opts.crop or opts.corners
          or opts.overscan or opts.scale_filter != "area" or opts.boot != 26 or opts.width != 64):
        parser.error("use clip and opening options with --video only")
    return opts


def solve(opts):
    if opts.plan:
        plan = json.loads(opts.plan.read_bytes())
        return plan, execute(opts, plan)
    with tempfile.TemporaryFile() as scratch:
        capture = Capture(scratch)
        decode(capture, opts)
        plan = opening(capture, opts.skip, opts.width, opts.boot)
        metadata = dict(capture_sha256=capture.signature.hexdigest(), skip=opts.skip,
                        pictures=len(capture.index), first_picture_time=capture.origin)
        result = execute(opts, plan)
        ticks = result["stages"][0]["ticks"]
        metadata.update(compare_capture(capture, result["replay"], ticks, opts.skip))
        result["source"] = metadata
        if not opts.pictures:
            result["replay"]["video"] = []
        return plan, result


def execute(opts, plan):
    check(plan)
    default = "/work/build/ratnes-dev" if opts.builder else default_ratnes_cmd(str(ROOT))[0]
    request = dict(rom=opts.rom, ratnes=opts.ratnes or default, plan=plan,
                   pictures=opts.pictures or bool(opts.video), states=opts.states, probe=opts.probe,
                   lift_probe=opts.lift_probe, verbose=not opts.quiet)
    if opts.builder:
        command = ["tools/builder.sh", "run", "python3", "-B", "-m", "tools.sentar.smb_worker"]
        reply = subprocess.run(command, cwd=ROOT, input=json.dumps(request, allow_nan=False).encode(),
                               stdout=subprocess.PIPE, check=True)
        result = json.loads(reply.stdout)
    else:
        result = run(request)
    if result["plan_sha256"] != identity(plan):
        raise ValueError("received results for a different observation plan")
    return result


def route_main(argv):
    opts = options(argv)
    plan, result = solve(opts)
    dest = opts.output
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        folder = Path(temp, "route")
        folder.mkdir()
        report = bundle(folder, plan, result)
        if dest.exists() or dest.is_symlink():
            raise ValueError("output appeared while searching")
        folder.rename(dest)
    print("Saved", dest / "replay.rnm", "with", report["rows"], "rows.")
    print("Matched all 2 KiB on", report["checked_steps"], "completed steps including reset.")
    if "source" in report:
        print("Identical decoded RGB pictures", report["source"]["identical"], "/", opts.frames)
    for alt in report["alternatives"]:
        print(alt["name"], "changes", alt["changes"], "rows with identical Ratnes picture and sound.")
    print(report["scope"])
    return 0
