"""Turn a sequence of SMB lift inputs into a verified, cold-start RNM.

The first Ratnes instance determines the row count, accounting for partial
handlers by matching all of CPU RAM. A separate movie playback checks every
completed handler again. Neither pass writes RAM or loads a savestate.
"""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path

from tools.video.pipe_client import PipeClientError, PipeSession
from .capture import digest
from .emulator import Machine, Record
from .smb_ambiguity import validate
from .smb_beam import start_game
from .smb_branches import signature
from .smb_lift import RAM
from .smb_replay import movie_bytes
from .smb_trace import Trace, encode


def match(pipe, state, pad, rows, limit):
    """Keep holding the pad through incomplete frames. Never skip an input."""
    for _ in range(limit):
        pipe.step(pad)
        rows.append(pad)
        if pipe.peek(0, RAM) == state[:RAM]:
            return len(rows) - 1
    raise ValueError(f"lift RAM differs from Ratnes through row {len(rows) - 1}")


def header(movie, pads):
    lines = movie.splitlines(keepends=True)
    if not pads or len(lines) <= len(pads):
        raise ValueError("missing RNM header or rows")
    prefix = b"".join(lines[:-len(pads)]).decode("ascii")
    if not prefix.startswith("rnm 1\n") or "\nf " in prefix or movie_bytes(prefix, [], pads, 0) != movie:
        raise ValueError("recorded movie does not encode the inferred gamepads")
    return prefix


def record(command, rom, lift, folder, controls):
    path = Path(folder, "record.rnm")
    c, rows, lag = lift.reset, [], []
    with PipeSession(command, str(rom), console=Record(path)) as pipe:
        complete = [match(pipe, c, 0, rows, 18)]
        for pad in controls:
            c = lift.step(c, pad)
            j = match(pipe, c, pad, rows, 9)
            lag.extend(range(complete[-1] + 1, j))
            complete.append(j)
        pipe._send("quit")
        if pipe._readline() != "ok bye" or pipe.proc.wait() != 0:
            raise PipeClientError("could not finish SMB movie recording")
    movie = path.read_bytes()
    header(movie, rows)
    return dict(rows=len(rows), complete=complete, keys=rows, lag=lag,
                witness=movie.decode("ascii"), movie_sha256=sha256(movie).hexdigest())


def replay(pipe, lift, result, controls, pictures, save):
    if pipe.movie_total != result["rows"] or pipe.region != "ntsc":
        raise ValueError("new RNM does not have the expected region and length")
    series = Trace(True)
    states, video, cycles, hashes = [], [], [], []
    ram_digest, display_digest, state_digest = sha256(), sha256(), sha256()
    offsets, covered, c = result["complete"], 0, lift.reset
    for j in range(result["rows"]):
        pair = pipe.step_movie()
        if not pair:
            raise ValueError(f"new RNM ended early on row {j}")
        frame, sound = pair
        ram = series.append(pipe, sound)
        cycles.append(pipe.cycles)
        if j == offsets[covered]:
            if covered:
                c = lift.step(c, controls[covered - 1])
            if ram != c[:RAM]:
                raise ValueError(f"RAM changed on playback at row {j}")
            ram_digest.update(ram)
            covered += 1
        display_digest.update(frame)
        hashes.append(signature(frame, sound))
        if pictures:
            if frame[1::2].count(0) != len(frame) // 2:
                raise ValueError("8-bit frame export cannot represent palette emphasis")
            video.append(encode(frame[::2]))
        if save:
            raw = pipe.save()
            state_digest.update(raw)
            states.append(encode(raw))
    if covered != len(offsets) or pipe.step_movie() is not None:
        raise ValueError("incomplete coverage or trailing RNM rows")
    return dict(complete_sha=ram_digest.hexdigest(), video_sha=display_digest.hexdigest(),
                hashes=hashes, palette=encode(b"".join(pipe.lut)), video=video, cycles=cycles,
                states=states, state_sha=state_digest.hexdigest() if save else None, trace=series.pack())


def verify(command, rom, lift, folder, solution, pictures=False, save=False):
    validate(solution["pads"])
    _, title = start_game(lift, solution["boot"])
    controls = title + bytes(solution["pads"])
    result = record(command, rom, lift, folder, controls)
    path = Path(folder, "witness.rnm")
    path.write_bytes(result["witness"].encode("ascii"))
    with Machine(command, str(rom), path, folder) as pipe:
        data = replay(pipe, lift, result, controls, pictures, save)
    result.update(data, rom=digest(rom), t0=-len(title))
    return result
