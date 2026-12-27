"""Send normalized pictures to the project's builder and run a single local solver there."""
from argparse import Namespace
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from tools.video.pipe_client import PipeClientError
from .capture import Capture
from .replay import ROOT, solve


def stage_inputs(options, stream):
    """Only include files the caller explicitly selected for transfer."""
    attachments = {}
    for name in ("rom", "prefix", "candidate"):
        if not getattr(options, "send_" + name):
            continue
        path = Path(getattr(options, name))
        if not path.is_file():
            raise ValueError(f"expected a regular file for {name}")
        start = stream.tell()
        digest = hashlib.sha256()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1 << 20), b""):
                stream.write(chunk)
                digest.update(chunk)
        size = stream.tell() - start
        if not size:
            raise ValueError(f"empty {name}")
        attachments[name] = dict(size=size, sha256=digest.hexdigest())
    if getattr(options, "mapping", None):
        stream.write(options.map_table)
    return attachments


def receive_inputs(options, stream, folder):
    """Store transferred inputs in the sandbox's private, temporary /tmp."""
    for name in ("rom", "prefix", "candidate"):
        if name not in options.attachments:
            continue
        info = options.attachments[name]
        if name == "rom":
            suffix = ".zip" if options.rom.endswith(".zip") else ".nes"
        else:
            suffix = ".fm2" if getattr(options, name).lower().endswith(".fm2") else ".rnm"
        path = Path(folder, name + suffix)
        digest = hashlib.sha256()
        left = info["size"]
        with path.open("xb") as dest:
            while left > 0:
                chunk = stream.read(min(1 << 20, left))
                if not chunk:
                    raise ValueError(f"truncated {name} in builder input")
                dest.write(chunk)
                digest.update(chunk)
                left -= len(chunk)
        if digest.hexdigest() != info["sha256"]:
            raise ValueError(f"{name} changed during transfer")
        setattr(options, name, str(path))
    if getattr(options, "mapping", None):
        options.map_table = stream.read(options.mapping["table_bytes"])
        if hashlib.sha256(options.map_table).hexdigest() != options.mapping["table_sha256"]:
            raise ValueError("picture mapping changed during transfer")


def remote(capture, options, attachments):
    args = vars(options).copy()
    args.pop("map_table", None)
    for key in ("output", "report", "video"):
        del args[key]
    args["attachments"] = attachments
    args["previous_sha256"] = hashlib.sha256(capture.previous).hexdigest() if capture.preceding else None
    for name in attachments:
        args[name] = name + Path(args[name]).suffix.lower()
    args["review"] = bool(options.review)
    args["ratnes"] = args["ratnes"] or "/work/build/ratnes-dev"
    command = ["tools/builder.sh", "run", "env", "TMPDIR=/work", "python3", "-B",
               "-m", "tools.sentar.worker", json.dumps(args)]
    capture.file.seek(0)
    reply = subprocess.run(command, cwd=ROOT, stdin=capture.file, stdout=subprocess.PIPE, check=True)
    report, text, gallery = json.loads(reply.stdout)
    count = report.get("requested_pictures", report.get("available_pictures", report["picture_count"]))
    received = report.get("available_sha256", report["capture_sha256"])
    if count != len(capture.index) or received != capture.signature.hexdigest():
        raise ValueError("builder received different pictures or timestamps")
    for name, info in attachments.items():
        key = "rom_archive" if name == "rom" and "rom_archive_sha256" in report else name
        if report[key + "_sha256"] != info["sha256"]:
            raise ValueError(f"builder used a different {name}")
    return report, text, gallery


def main():
    options = Namespace(**json.loads(sys.argv[1]))
    with tempfile.TemporaryDirectory(dir="/tmp") as folder, tempfile.TemporaryFile() as scratch:
        receive_inputs(options, sys.stdin.buffer, folder)
        capture = Capture(scratch, preceding=bool(options.previous_sha256))
        capture.receive(sys.stdin.buffer)
        if capture.preceding and hashlib.sha256(capture.previous).hexdigest() != options.previous_sha256:
            raise ValueError("picture before the timing interval changed during transfer")
        result = solve(capture, options)
        json.dump(result, sys.stdout, allow_nan=False)


if __name__ == "__main__":
    try:
        main()
    except (OSError, PipeClientError, ValueError) as exc:
        sys.exit(f"sentar: {exc}")
