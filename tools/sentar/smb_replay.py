"""Search a room and independently replay its new RNM through the complete console."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import sys

from tools.video.pipe_client import PipeClientError, PipeSession
from .emulator import advance, format_input
from .search import extend
from .smb_lift import Lift, anchors
from .smb_search import destination, reached, search
from .smb_trace import Trace
from .vision import Renderer


def movie_bytes(header, prefix, pads, tail):
    """Materialize exactly what will be replayed and saved. No savestate or RAM injection."""
    data = bytearray(header, "ascii")
    for p in [*prefix, *pads, *bytes(tail)]:
        data.extend(("f . " + format_input(p, 2).replace("/", " ") + "\n").encode("ascii"))
    return bytes(data)


def check_states(predicted, actual, start):
    if len(actual) < len(predicted):
        raise ValueError("fresh playback did not cover the search")
    mismatches = [start + i + 1 for i, expected in enumerate(predicted) if expected != actual[i]]
    return dict(predicted_rows=len(predicted), ram_matches=len(predicted) - len(mismatches),
                ram_mismatch_rows=mismatches, predicted_sha256=sha256(b"".join(predicted)).hexdigest(),
                replay_sha256=sha256(b"".join(actual[:len(predicted)])).hexdigest())


def replay(command, rom, movie, job, predicted, trace, output, total):
    start, offset = job["start"], len(trace.ram)
    chain = b""
    with PipeSession(command, str(rom), movie=str(movie)) as pipe:
        if pipe.movie_total != total or pipe.region != "ntsc":
            raise ValueError("recovered RNM has a different length or region")
        advance(pipe, start + 1)
        if sha256(pipe.peek(0, 2048)).hexdigest() != job["digest"]:
            raise ValueError("fresh power-on replay disagrees with the room anchor")
        renderer = Renderer(pipe.lut)
        for _ in range(start + 1, total):
            pair = pipe.step_movie()
            if not pair:
                raise ValueError("recovered RNM ended early")
            img, sound = pair
            output.append(-1.0, renderer.rgb(img))
            trace.append(pipe, sound)
            chain = extend(chain, img)
        pipe._send("quit")
        if pipe._readline() != "ok bye" or pipe.proc.wait() != 0:
            raise PipeClientError("could not finish recovered RNM playback")
    checks = check_states(predicted, trace.ram[offset:], start)
    return dict(**checks, replay_chain_sha256=chain.hex(), offset=offset, frames=total,
                start=start, anchor_ram_sha256=job["digest"])


def render_rooms(command, rom, options, output, folder):
    payload = options.trials
    jobs, pads = payload["rooms"], payload["pads"]
    lift = Lift(rom, folder)
    seeds = anchors(lift, payload["clock"], pads, {j["start"]: j["digest"] for j in jobs})
    trace = Trace(options.audio)
    results = []
    for job in jobs:
        start = job["start"]
        if options.progress:
            print(f'sentar searching {job["name"]} from row {start + 1}', file=sys.stderr, flush=True)
        trial, keys, predicted, attempts = search(lift, job, seeds[start])
        if not keys:
            raise ValueError("empty room search")
        content = movie_bytes(payload["header"], pads[:start + 1], keys, job["tail"])
        movie = Path(folder, "recovered.rnm")
        movie.write_bytes(content)
        total = start + 1 + len(keys) + job["tail"]
        check = replay(command, rom, movie, job, predicted, trace, output, total)
        last = trace.ram[check["offset"] + len(keys) - 1]
        check.update(name=job["name"], pads=keys.hex(), tail=job["tail"],
                     movie_sha256=sha256(content).hexdigest(), trial=trial, attempts=attempts,
                     destination=destination(last), exit_reached=reached(last, job))
        results.append(check)
        if options.progress:
            print(f'  replay matched {check["ram_matches"]}/{len(keys)} RAM snapshots, '
                  f'exit reached {check["exit_reached"]}', file=sys.stderr, flush=True)
    return dict(region="ntsc", frames=len(output.index), rooms=results, trace=trace.pack(),
                reference_sha256=output.signature.hexdigest())
