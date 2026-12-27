"""Compare two sentar movies on the source video clock without replaying either."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

from tools.video.movie_util import PAD_ORDER, parse_pad_str
from . import cli, verify
from .display import button_events
from .emulator import gamepads
from .record import Clock


def read(path, record=None):
    data = verify.read(record or path.with_suffix(".json"))
    source = path.read_bytes()
    if hashlib.sha256(source).hexdigest() != data["movie_sha256"]:
        raise ValueError(f"different movie from the record for {path}")
    lines = source.splitlines()
    start = data["start_frame"]
    total = data["movie_frames"]
    if not lines or lines[0] != b"rnm 1" or sum(line.startswith((b"f ", b"fraw ")) for line in lines) != total:
        raise ValueError("expected an RNM with the recorded number of rows")
    return data, gamepads(lines[-(total - start):])


def rows(movie, first, stop, player):
    data, pads = movie
    clock = Clock(data)
    for i in range(first, stop):
        row = clock[i - clock.first]["movie_frame"]
        pad = pads[row - data["start_frame"]]
        yield row, pad >> (8 * (player - 1)) & 255


def agreement(pairs, key):
    result = button_events(pairs, parse_pad_str(key))
    for edge in ("press", "release"):
        values = result[edge]
        values["reference"] = values.pop("displayed")
        values["other"] = values.pop("inferred")
    return result


def groups(samples, width=64):
    """Summarize equal-sized spans, keeping the last bin even for very short clips."""
    n = len(samples)
    count = min(n, width)
    for i in range(count):
        block = samples[n*i//count:n*(i+1)//count]
        yield dict(first=block[0][0], count=len(block),
                   equal=sum(a == b for _, a, b in block))


def compare(reference, other, player):
    a, b = reference[0], other[0]
    if a["video_sha256"] != b["video_sha256"]:
        raise ValueError("the two reports must describe the same video file")
    clocks = Clock(a), Clock(b)
    first = max(c.first for c in clocks)
    stop = min(c.first + len(c) for c in clocks)
    if first >= stop:
        raise ValueError("no overlapping source pictures")
    left, right = (rows(m, first, stop, player) for m in (reference, other))
    pairs, shifts = [], Counter()
    for i, ((ra, pa), (rb, pb)) in enumerate(zip(left, right), first):
        pairs.append((i, pa, pb))
        shifts[rb - ra] += 1
    offset, aligned = shifts.most_common(1)[0]
    same = None
    if all(a[k] == b[k] for k in ("start_frame", "movie_frames", "region", "rom_sha256")):
        same = a["replay_chain_sha256"] == b["replay_chain_sha256"]
    return dict(tool="sentar", format="inputs-v1", player=player, first=first, last=stop-1,
                video_sha256=a["video_sha256"], movie_sha256=[a["movie_sha256"], b["movie_sha256"]],
                same_rom=a["rom_sha256"] == b["rom_sha256"], same_raw_chain=same,
                pictures=len(pairs), equal=sum(pa == pb for _, pa, pb in pairs),
                modal_offset=offset, aligned=aligned,
                offsets=[dict(rows=i, count=n) for i, n in sorted(shifts.items())],
                buttons={k: agreement(pairs, k) for k in PAD_ORDER}, intervals=list(groups(pairs)),
                scope="Sampled inputs on the shared video clock. Offsets are other minus reference. "
                      "The two reconstructions may both be wrong. No replay was performed.")


def describe(result):
    rows = result["pictures"]
    print(f"Player {result['player']}, video pictures {result['first']}–{result['last']}. "
          f"{result['equal']}/{rows} whole pads agree.")
    print(f"Movie row difference {result['modal_offset']:+d} on {result['aligned']}/{rows} pictures.")
    print("Button   Equal   Presses (shared/ref/other)   Releases (shared/ref/other)")
    for key, button in result["buttons"].items():
        cells = []
        for kind in ("press", "release"):
            edge = button[kind]
            cells.append(f"{edge['exact']}/{len(edge['reference'])}/{len(edge['other'])}")
        print(f"{key:6} {button['equal']:7}   {cells[0]:28} {cells[1]}")
    if result["same_raw_chain"] is not None:
        print("Recorded raw picture chains", "agree." if result["same_raw_chain"] else "differ.")
    print(result["scope"])


def inputs_main(argv):
    parser = argparse.ArgumentParser(prog="sentar inputs", description=__doc__)
    parser.add_argument("reference", type=Path, help="first .rnm with adjacent .json")
    parser.add_argument("other", type=Path, help="second .rnm from the same recording")
    parser.add_argument("--reference-report", type=Path, help="override first report or check record")
    parser.add_argument("--other-report", type=Path, help="override second report or check record")
    parser.add_argument("--player", type=int, choices=(1, 2), default=1)
    parser.add_argument("--button", choices=PAD_ORDER, default="A", help="button to chart (default A)")
    parser.add_argument("--chart", type=Path, dest="review", help="new SVG chart")
    parser.add_argument("-o", "--output", type=Path, help="new JSON report")
    opts = parser.parse_args(argv)
    cli.check_paths(parser, opts, [opts.output] if opts.output else [])
    result = compare(read(opts.reference, opts.reference_report), read(opts.other, opts.other_report), opts.player)
    if opts.output:
        with opts.output.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, indent=2)
            stream.write("\n")
    if opts.review:
        from .input_chart import chart
        with opts.review.open("x", encoding="utf-8") as stream:
            stream.write(chart(result, opts.button))
    describe(result)
    return 0
