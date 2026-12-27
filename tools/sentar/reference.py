"""Render a known input movie once. For scans the recording stays with the caller."""
from __future__ import annotations

from argparse import Namespace
from contextlib import contextmanager
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from tools.video.pipe_client import PipeClientError, PipeSession, default_ratnes_cmd
from .capture import Capture, digest
from .emulator import Record, split_candidate
from .replay import ROOT, unpack_rom
from .search import extend
from .vision import Renderer
from .worker import receive_inputs, stage_inputs


def trial_renderer(trials):
    if isinstance(trials, dict) and "holds" in trials:
        from .scan_holds import render_holds as render_trials
    elif isinstance(trials, dict) and "rooms" in trials:
        from .smb_replay import render_rooms as render_trials
    elif isinstance(trials, dict) and "pair" in trials:
        from .scan_pairs import render_pairs as render_trials
    else:
        from .challenge import render_trials
    return render_trials


def render(options, reference, folder):
    command = [options.ratnes] if options.ratnes else default_ratnes_cmd(str(ROOT))
    rom = options.rom
    metadata = dict(tas_sha256=digest(options.candidate))
    if Path(rom).suffix.lower() == ".zip":
        metadata["rom_archive_sha256"] = digest(rom)
        rom = Path(folder, "game.nes")
        unpack_rom(options.rom, rom)
    binary = shutil.which(command[0])
    metadata.update(rom_sha256=digest(rom), ratnes_sha256=digest(binary) if binary else None)
    if getattr(options, "trials", None):
        render_trials = trial_renderer(options.trials)
        metadata.update(render_trials(command, rom, options, reference, folder))
        return metadata
    recorded = Path(folder, "reference.rnm")
    trace = None
    if getattr(options, "recover", False):
        from .smb_lift import Lift, calibrate
        from .smb_trace import Trace
        lift = Lift(rom, folder)
        trace = Trace(options.audio)
    with PipeSession(command, str(rom), movie=options.candidate, console=Record(recorded)) as pipe:
        if not pipe.movie_total:
            raise ValueError("the reference movie is empty")
        renderer = Renderer(pipe.lut)
        chain = b""
        count = getattr(options, "limit", None) or pipe.movie_total
        if count > pipe.movie_total:
            raise ValueError("requested start is after the end of the reference")
        start = getattr(options, "verify_from", 0)
        if not 0 <= start < count:
            raise ValueError("verification begins outside the movie")
        for i in range(count):
            step = pipe.step_movie()
            if step is None:
                raise ValueError("reference movie ended early")
            frame = step[0]
            if trace is not None:
                trace.append(pipe, step[1])
            reference.append(-1.0, renderer.rgb(frame))
            if i >= start:
                chain = extend(chain, frame)
            if options.progress and (i + 1) % options.progress == 0:
                print(f"sentar rendered {i + 1}/{count} reference pictures", file=sys.stderr)
        pipe._send("quit")
        if pipe._readline() != "ok bye" or pipe.proc.wait() != 0:
            raise PipeClientError("could not finish reference playback")
        metadata.update(region=pipe.region, frames=count)
    # Use the emulator's canonical frame numbering, including for FM2.
    metadata.update(pads=split_candidate(recorded, count - start),
                    replay_chain_sha256=chain.hex(), reference_sha256=reference.signature.hexdigest())
    if trace is not None:
        if start or pipe.region != "ntsc" or any(p > 255 for p in metadata["pads"]):
            raise ValueError("SMB recovery needs a single-player NTSC reference from power-on")
        clock = calibrate(lift, metadata["pads"], trace.ram)
        metadata.update(trace=trace.pack(), clock=clock, header=recorded.read_text(encoding="ascii"))
    return metadata


def remote_reference(options, reference, request):
    # Only explicit --send-* files are sent. Room recovery additionally sends
    # numeric waypoints and sound scores. No source pixels or audio samples.
    info = dict(rom=options.rom, candidate=options.candidate, progress=options.progress,
                limit=getattr(options, "limit", None),
                recover=bool(getattr(options, "recover", False)),
                audio=getattr(options, "audio", False),
                verify_from=getattr(options, "verify_from", 0),
                ratnes=options.ratnes or "/work/build/ratnes-dev", attachments=stage_inputs(options, request))
    for key in info["attachments"]:
        info[key] = key + Path(info[key]).suffix.lower()
    if getattr(options, "trials", None):
        info["challenge_request"] = True
        request.write(json.dumps(options.trials).encode("ascii"))
    request.seek(0)
    command = ["tools/builder.sh", "run", "env", "TMPDIR=/work", "python3", "-B",
               "-m", "tools.sentar.reference", json.dumps(info)]
    with subprocess.Popen(command, cwd=ROOT, stdin=request, stdout=subprocess.PIPE) as builder:
        try:
            header = builder.stdout.readline()
            if not header:
                raise ValueError("no reference from the builder")
            metadata = json.loads(header)
            reference.receive(builder.stdout)
        except BaseException:
            builder.kill()
            raise
        if builder.wait():
            raise ValueError("reference playback failed on the builder")
    if (len(reference.index) != metadata["frames"]
            or ("pads" in metadata and len(metadata["pads"]) + info["verify_from"] != metadata["frames"])
            or reference.signature.hexdigest() != metadata["reference_sha256"]):
        raise ValueError("reference transfer was incomplete or changed")
    for name, attachment in info["attachments"].items():
        field = "tas" if name == "candidate" else "rom_archive" if "rom_archive_sha256" in metadata else "rom"
        if metadata[field + "_sha256"] != attachment["sha256"]:
            raise ValueError("builder used a different " + field)
    return metadata


@contextmanager
def playback(options):
    with tempfile.TemporaryFile() as frames:
        reference = Capture(frames)
        if options.builder:
            with tempfile.TemporaryFile() as request:
                info = remote_reference(options, reference, request)
        else:
            with tempfile.TemporaryDirectory() as folder:
                info = render(options, reference, folder)
        yield info, reference


def main():
    options = Namespace(**json.loads(sys.argv[1]))
    with tempfile.TemporaryDirectory(dir="/tmp") as folder, tempfile.TemporaryFile() as frames:
        receive_inputs(options, sys.stdin.buffer, folder)
        if getattr(options, "challenge_request", False):
            options.trials = json.load(sys.stdin.buffer)
        info = render(options, Capture(frames), folder)
        sys.stdout.buffer.write(json.dumps(info, separators=(",", ":")).encode("ascii") + b"\n")
        frames.seek(0)
        shutil.copyfileobj(frames, sys.stdout.buffer)


if __name__ == "__main__":
    try:
        main()
    except (OSError, PipeClientError, ValueError) as exc:
        sys.exit(f"sentar: {exc}")
