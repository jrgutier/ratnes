#!/usr/bin/env python3
"""Run a lift-exact search on an explicitly selected Linux GPU host.

The C sources and the named ROM, step pads and optional key file travel over
SSH to a private temporary directory. No copy of the repository, remote
checkout or installed service is needed. The driver can reuse its kernel cache.
"""
import argparse
import io
from pathlib import Path
import shlex
import subprocess
import tarfile

HERE = Path(__file__).resolve().parent
SOURCES = ("Makefile", "lift.c", "lift.h", "bfs.c", "bfs.h", "main.c",
           "pad.c", "pad.h", "instr.c", "instr.h", "gpu.c", "gpu.h", "search.cl")


def pack(files):
    # Use fixed archive names. In particular, don't send local directory names,
    # symlinks, extended attributes, or any other files from a checkout.
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w") as archive:
        for name, path in files.items():
            content = path.read_bytes()
            entry = tarfile.TarInfo(name)
            entry.size = len(content)
            entry.mode = 0o600
            archive.addfile(entry, io.BytesIO(content))
    return data.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", help="SSH destination, e.g. user@gpu-host")
    parser.add_argument("search", choices=("bfs", "buttons"))
    parser.add_argument("rom", type=Path)
    parser.add_argument("pads", type=Path)
    parser.add_argument("options", nargs=argparse.REMAINDER,
                        help="lift-exact search options (default --gpu)")
    args = parser.parse_args()
    files = {name: HERE / name for name in SOURCES}
    files.update({"game.nes": args.rom, "steps.pad": args.pads})
    opts = args.options
    csv = None
    for i, option in enumerate(opts):
        if option not in ("--key", "--write-csv"):
            continue
        if i + 1 == len(opts):
            parser.error(f"missing value for {option}")
        value = opts[i + 1]
        if option == "--key" and value.startswith("@"):
            files["mask.txt"] = Path(value[1:])
            opts[i + 1] = "@mask.txt"
        if option == "--write-csv":
            if args.search != "buttons" or csv is not None:
                parser.error("--write-csv belongs to a single buttons output")
            csv = Path(value)
            opts[i + 1] = "counts.csv"
    if not any(o in ("--cpu", "--gpu", "--gpu-check") for o in opts):
        opts.append("--gpu")
    cmd = shlex.join(["./lift-exact", args.search, "game.nes", "steps.pad", *opts])
    if csv is not None:
        cmd += " >&2 && cat counts.csv"
    script = """set -eu
umask 077
work=$(mktemp -d /tmp/ratnes-lift.XXXXXXXX)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
tar -xf -
make -s -j4 >&2
""" + cmd
    ssh = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
           "-o", "ClearAllForwardings=yes", "-o", "StrictHostKeyChecking=yes",
           "--", args.host, script]
    try:
        run = subprocess.run(ssh, input=pack(files), stdout=subprocess.PIPE if csv else None)
        if csv is not None and run.returncode == 0:
            csv.write_bytes(run.stdout)
    except OSError as exc:
        parser.error(str(exc))
    return run.returncode


if __name__ == "__main__":
    raise SystemExit(main())
