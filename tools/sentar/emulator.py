"""Branch a real ratnes pipe session. All files here are private to this invocation."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from tools.video.movie_util import format_pad_str, parse_pad_str
from tools.video.pipe_client import PipeClientError, PipeSession


@dataclass
class Record:
    path: Path

    def to_pipe_args(self):
        return ["--record", str(self.path)]


def advance(pipe, count):
    if count and pipe.skip_movie(count) != count:
        raise ValueError("movie ended before the requested start")


def record_prefix(command, options, path, capture):
    """Let ratnes interpret the movie and produce a canonical header and frame rows."""
    source = options.prefix or options.candidate
    with PipeSession(command, options.rom, movie=source, console=Record(path)) as pipe:
        start = options.start
        if options.candidate:
            start = start or 0
            if options.mapping:
                count = options.mapping["steps"]
            else:
                count = len(capture.timeline(pipe.region, getattr(options, "phase", 0))) + options.lead
            if start + count > pipe.movie_total:
                raise ValueError("candidate ends before the last selected picture")
            advance(pipe, start + count)
        elif options.prefix:
            if start is None:
                start = pipe.movie_total
            advance(pipe, start)
            if options.resume:
                if options.resume > start:
                    raise ValueError("--resume exceeds the length of the prefix")
                start -= options.resume
                count = options.resume
        else:
            start = start or 0
            pipe.step_n(start)
        pipe._send("quit")
        if pipe._readline() != "ok bye" or pipe.proc.wait() != 0:
            raise PipeClientError("could not record the initial movie")
    return start, split_candidate(path, count) if options.candidate or options.resume else None


def split_candidate(path, count):
    """Leave only the known prefix on disk. Use ratnes's own FM2 frame numbering."""
    lines = path.read_bytes().splitlines(keepends=True)
    pads = gamepads(lines[-count:])
    path.write_bytes(b"".join(lines[:-count]))
    return pads


def gamepads(lines):
    """Read a sequence of canonical sentar movie rows."""
    pads = []
    for line in lines:
        fields = line.split()
        if len(fields) != 4 or fields[:2] != [b"f", b"."]:
            raise ValueError("candidate segment must have only ordinary gamepad rows without commands")
        a, b = (parse_pad_str(token.decode("ascii")) for token in fields[2:])
        if (format_pad_str(a).encode(), format_pad_str(b).encode()) != tuple(fields[2:]):
            raise ValueError("candidate requires two standard gamepad ports")
        pads.append(a | (b << 8))
    return pads


def previous_pad(path):
    """Use the last ordinary row in a canonical prefix to seed the next hold."""
    with path.open("rb") as movie:
        movie.seek(max(0, path.stat().st_size - 128))
        rows = movie.read().splitlines()
    fields = rows[-1].split() if rows else []
    if len(fields) == 4 and fields[:2] == [b"f", b"."]:
        return parse_pad_str(fields[2].decode()) | (parse_pad_str(fields[3].decode()) << 8)
    return 0


def append_inputs(path, idle, pads):
    with path.open("a", encoding="utf-8", newline="\n") as movie:
        for _ in range(idle):
            movie.write("f . ........ ........\n")
        for pad in pads:
            movie.write(f"f . {format_pad_str(pad & 255)} {format_pad_str(pad >> 8)}\n")


def format_input(pad, players):
    """One joint action packs player one in the low byte and player two in the high byte."""
    first = format_pad_str(pad & 255)
    return first if players == 1 else first + "/" + format_pad_str(pad >> 8)


class Machine(PipeSession):
    """A pair of scratch filenames suffices even for a wide search."""

    def __init__(self, command, rom, movie, folder):
        self.source = Path(folder, "parent")
        self.target = Path(folder, "child")
        self.written = None
        self.opening = (command, rom, str(movie))
        super().__init__(command, rom, movie=str(movie))
        self.cold = self.save()

    def save(self):
        self._send(f"save {self.target}")
        reply = self._readline()
        if not reply.startswith("ok saved "):
            raise PipeClientError(f"save failed: {reply}")
        state = self.target.read_bytes()
        if not state or reply != f"ok saved {len(state)}":
            raise PipeClientError("short savestate")
        return state

    def restore(self, state):
        # Output is deliberately absent from savestates (docs/design.md). The
        # partial power-on frame can leave pixels in the host buffer untouched.
        # A clean pipe gives exactly the same initial picture as movie replay.
        if state == self.cold:
            self.close()
            command, rom, movie = self.opening
            super().__init__(command, rom, movie=movie)
            return
        if state is not self.written:
            self.source.write_bytes(state)
            self.written = state
        self._send(f"load {self.source}")
        reply = self._readline()
        if not reply.startswith("ok loaded "):
            raise PipeClientError(f"load failed: {reply}")

    def branch(self, state, pad):
        self.restore(state)
        return self.play(pad)

    def play(self, pad):
        return self.step(pad & 255, pad >> 8)[0]
