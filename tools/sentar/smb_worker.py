"""Builder side of the observation-driven SMB route command."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import shutil
import sys
import tempfile

from tools.video.pipe_client import PipeClientError
from .capture import digest
from .emulator import Machine
from .smb_ambiguity import alternatives
from .smb_beam import start_game
from .smb_branches import audit, compose, smoother, witness
from .smb_lift import Lift
from .smb_movie import header, verify
from .smb_route import search


def log(*args):
    print("sentar", *args, file=sys.stderr, flush=True)


def probe(command, rom, folder, packet, horizon, progress):
    pads, hashes = packet["keys"], packet["hashes"]
    movie = packet["witness"].encode("ascii")
    file = Path(folder, "witness.rnm")
    if file.read_bytes() != movie:
        raise ValueError("RNM changed before probes")
    first, stop = packet["complete"][-packet["t0"]] + 1, packet["rows"]
    with Machine(command, rom, file, folder) as machine:
        bits = audit(machine, pads, hashes, first, stop, horizon, progress)
    report = dict(bits=bits.hex(), horizon=horizon, range=[first, stop], verified=[], rejected=[])
    original = header(movie, pads)
    choices = (compose(pads, bits, horizon), smoother(pads, bits, horizon))
    for keys in dict.fromkeys(choices):
        if keys == bytes(pads):
            continue
        try:
            result = witness(command, rom, folder, original, pads, hashes, keys)
        except ValueError as exc:
            report["rejected"].append(str(exc))
            continue
        report["verified"].append(dict(result, pads=keys.hex()))
    return report


def identity(plan):
    raw = json.dumps(plan, ensure_ascii=True, allow_nan=False, sort_keys=True).encode("ascii")
    return sha256(raw).hexdigest()


def run(request):
    if ("scenes" in request) == ("plan" in request):
        raise ValueError("expected either a recording survey or an observation plan")
    command = [request["ratnes"]]
    rom = request["rom"]
    verbose = request["verbose"]

    def stage(row):
        if verbose:
            log(row["name"], "through tick", row["steps"], "score", row["end"]["score"])

    def progress(i, n):
        if verbose:
            log("substitution checks", i, "/", n)

    with tempfile.TemporaryDirectory() as folder:
        lift = Lift(rom, folder)
        if "scenes" in request:
            from .smb_auto import automatic
            plan, result = automatic(lift, request["scenes"], stage)
        else:
            plan = request["plan"]
            result = search(lift, plan, stage)
        if verbose:
            log("recording and replaying from power-on")
        packet = verify(command, rom, lift, folder, result, request["pictures"], request["states"])
        response = dict(replay=packet, stages=result["stages"], boot=result["boot"],
                        ratnes=digest(shutil.which(command[0]) or command[0]), plan_sha256=identity(plan))
        if "scenes" in request:
            response.update(plan=plan, scenes_sha256=identity(request["scenes"]))
            if any(s["method"] == "phase" or s.get("phase") for s in result["stages"]):
                from .smb_title import candidates
                if verbose:
                    log("testing opening animations with the same projectile timing")
                response["titles"] = candidates(lift, command, rom, result)
        if request["probe"]:
            response["branches"] = probe(command, rom, folder, packet, request["probe"], progress)
        if request["lift_probe"]:
            horizon = request["lift_probe"]
            seed, _ = start_game(lift, result["boot"])
            options = alternatives(lift, seed, result["pads"], horizon, progress)
            response["lift"] = dict(horizon=horizon, first_tick=1, options=options)
        return response


if __name__ == "__main__":
    try:
        json.dump(run(json.load(sys.stdin)), sys.stdout, separators=(",", ":"), allow_nan=False)
    except (OSError, ValueError, PipeClientError) as exc:
        sys.exit(f"sentar: {exc}")
