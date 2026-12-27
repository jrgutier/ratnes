"""Linux half of --builder. No FFmpeg or shared writable directory needed."""
from argparse import Namespace
import json
import sys
import tempfile

from tools.video.pipe_client import PipeClientError
from .capture import Capture
from .replay import solve


def main():
    options = Namespace(**json.loads(sys.argv[1]))
    with tempfile.TemporaryFile() as scratch:
        capture = Capture(scratch)
        capture.receive(sys.stdin.buffer)
        result = solve(capture, options)
        json.dump(result, sys.stdout, allow_nan=False)


if __name__ == "__main__":
    try:
        main()
    except (OSError, PipeClientError, ValueError) as exc:
        sys.exit(f"sentar: {exc}")
