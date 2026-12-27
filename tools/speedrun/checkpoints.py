"""Shortlist edits by a RAM condition at one frame. Only fresh runs can win."""
from itertools import islice
import operator
import os
from pathlib import Path
import re
import subprocess
import tempfile

from . import movies
from .emulator import Unjudged


OPS = {"eq": operator.eq, "ne": operator.ne, "ge": operator.ge, "le": operator.le}


def conditions(event):
    if not event.startswith("ram:") or "@" in event:
        raise movies.MovieError("--screen-at needs a RAM split without an occurrence number")
    tests = []
    for term in event[4:].split(","):
        match = re.fullmatch(r"(eq|ne|ge|le):([0-9a-fA-F]{1,4}(?:\+[0-9a-fA-F]{1,4}){0,7}):([0-9a-fA-F]{1,16})", term)
        if not match:
            raise movies.MovieError("unsupported RAM condition for --screen-at: " + term)
        op, cells, value = match.groups()
        addresses = [int(c, 16) for c in cells.split("+")]
        if max(addresses) >= 2048:
            raise movies.MovieError("--screen-at needs console RAM addresses 0000..07FF")
        tests.append((OPS[op], addresses, int(value, 16)))
    return tests


def matches(ram, tests):
    for op, addresses, value in tests:
        actual = int.from_bytes(bytes(ram[c] for c in addresses), "big")
        if not op(actual, value):
            return False
    return True


def inputs(data, count):
    # The edit commands have already canonicalized the inputs and refused cycle events.
    start = data.find(b"\nf ") + 1
    if not start:
        raise movies.MovieError("--screen-at requires a movie with frame inputs")
    rows = data[start:].splitlines(keepends=True)
    if not all(row.startswith(b"f . ") and row.endswith(b"\n") for row in rows):
        raise movies.MovieError("--screen-at needs ordinary frames without console commands")
    return data[:start], rows[:count]


def execute(emulator, rom, film, commands):
    try:
        result = subprocess.run([emulator.path, "pipe", rom, "--movie", str(film)],
                                input="".join(commands).encode("utf-8"), capture_output=True, timeout=emulator.timeout)
    except (OSError, subprocess.TimeoutExpired) as err:
        raise Unjudged("could not replay a checkpoint: %s" % err)
    if result.returncode or result.stderr:
        message = result.stderr.decode("utf-8", "replace").strip()
        raise Unjudged("checkpoint replay exited with %d: %s" % (result.returncode, message))
    return result.stdout.splitlines()


def transcript(raw, region, count):
    greeting = ("ok ratnes-pipe 1 %s 256 240 48000" % region).encode()
    if len(raw) != count + 2 or raw[0] != greeting or raw[-1] != b"ok bye":
        raise Unjudged("unexpected checkpoint transcript length or greeting")
    return iter(raw[1:-1])


def skipped(line, count, cursor, frame, clock):
    expected = ("ok skipped %d %d %d " % (count, cursor, frame)).encode()
    cycles = line[len(expected):]
    if not line.startswith(expected) or len(cycles) > 20 or not cycles.isdigit():
        raise Unjudged("ratnes skipped the wrong frames")
    if not clock < int(cycles) < 1 << 64:
        raise Unjudged("invalid clock at the screening frame")
    return int(cycles)


def peek(line):
    if not re.fullmatch(rb"ok peek 0000 [0-9A-Fa-f]{4096}", line):
        raise Unjudged("invalid RAM at the screening frame")
    return bytes.fromhex(line[13:].decode("ascii"))


def boundaries(emulator, rom, movie, region, window, cells):
    """Index selected RAM bytes immediately before each possible join."""
    first, last = window
    # At most 8 MiB of hex RAM in a subprocess reply. Later batches start
    # from power-on too and skip to the first requested boundary.
    for begin in range(first, last + 1, 2048):
        end = min(begin + 2048, last + 1)
        commands = ["skip_movie %d\n" % begin] if begin else []
        commands.append("peek 0000 2048\n")
        commands += ["skip_movie 1\n", "peek 0000 2048\n"] * (end - begin - 1)
        raw = execute(emulator, rom, movie, commands + ["quit\n"])
        stream = transcript(raw, region, len(commands))
        clock = 0
        for i in range(begin, end):
            if i:
                clock = skipped(next(stream), i if i == begin else 1, i, i, clock)
            ram = peek(next(stream))
            yield i, bytes(ram[c] for c in cells)


def replies(raw, region, start, length, copies):
    """The movie cursor keeps advancing through loads. The frame counter rewinds."""
    stream = transcript(raw, region, (start > 0) + 3 * copies)
    clock = skipped(next(stream), start, start, start, 0) if start else 0
    if not re.fullmatch(rb"ok saved [1-9][0-9]*", next(stream)):
        raise Unjudged("ratnes did not save the prefix")
    answers = []
    for i in range(copies):
        if i and next(stream) != ("ok loaded %d %d" % (start, clock)).encode():
            raise Unjudged("ratnes did not restore the checkpoint clock")
        cursor = start + (i + 1) * length
        cycles = skipped(next(stream), length, cursor, start + length, clock)
        answers.append((cycles, peek(next(stream))))
    if answers[0] != answers[-1]:
        raise Unjudged("restoring the checkpoint changed the reference replay")
    return [ram for cycles, ram in answers[:-1]]


def replay(emulator, rom, region, header, runs, stats):
    # Replay the first edit uninterrupted, then again after the last restore.
    # This also checks that the saved prefix still works after other edits.
    start = min(len(os.path.commonprefix(runs)), len(runs[0]) - 1)
    length = len(runs[0]) - start
    with tempfile.TemporaryDirectory(prefix="ratnes_probe_") as folder:
        path = Path(folder) / "input.rnm"
        state = Path(folder) / "prefix.sav"
        if "\n" in str(state) or "\r" in str(state):
            raise Unjudged("invalid temporary path for the pipe protocol")
        commands = ["skip_movie %d\n" % start] if start else []
        commands.append("save %s\n" % state)
        with path.open("xb") as f:
            f.write(header)
            f.writelines(runs[0][:start])
            for i, frames in enumerate(runs + runs[:1]):
                if i:
                    commands.append("load %s\n" % state)
                f.writelines(frames[start:])
                commands.extend(["skip_movie %d\n" % length, "peek 0000 2048\n"])
        raw = execute(emulator, rom, path, commands + ["quit\n"])
    stats["batches"] += 1
    stats["replayed-frames"] += start + length * (len(runs) + 1)
    return replies(raw, region, start, length, len(runs) + 1)


def select(emulator, rom, category, work, candidate, report, screen):
    number, name = screen
    if not re.fullmatch("[0-9]{1,20}", number) or name not in category.splits:
        raise movies.MovieError("--screen-at needs a zero-based frame and a split from the category")
    frame = int(number)
    event = category.splits[name]
    tests = conditions(event)
    stats = {"frame": frame, "split": name, "event": event, "edits": 0, "matched": 0,
             "too-short": 0, "batches": 0, "replayed-frames": 0}
    report["screen"] = stats
    # Bound the number of canonical frame records held for any one batch.
    size = max(1, min(128, 262144 // (frame + 1)))
    while group := list(islice(work, size)):
        header, slots, runs = None, [], []
        for i, (change, baseline) in enumerate(group):
            if baseline:
                continue
            stats["edits"] += 1
            head, rows = inputs(candidate(change), frame + 1)
            if len(rows) <= frame:
                stats["too-short"] += 1
                continue
            if header is not None and header != head:
                raise Unjudged("the edits have different power-on settings")
            header = head
            slots.append(i)
            runs.append(rows)
        keep = set()
        if runs:
            answers = replay(emulator, rom, category.region, header, runs, stats)
            keep = {i for i, ram in zip(slots, answers) if matches(ram, tests)}
            stats["matched"] += len(keep)
        for i, item in enumerate(group):
            if item[1] or i in keep:
                yield item
