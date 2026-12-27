"""Verify the returned SMB evidence and write a portable movie bundle."""
from __future__ import annotations

import csv
import gzip
from hashlib import sha256
import json
import wave

from tools.video.movie_util import format_pad_str
from .smb_ambiguity import validate
from .smb_branches import signature
from .smb_lift import RAM
from .smb_movie import header
from .smb_replay import movie_bytes
from .smb_scroll import camera
from .smb_search import signed
from .smb_trace import Trace, decode
from .smb_vision import sprite


def check(packet):
    raw = packet["witness"].encode("ascii")
    rows, pads, complete = packet["rows"], packet["keys"], packet["complete"]
    validate(pads)
    if (len(pads) != rows or len(packet["hashes"]) != rows or len(packet["cycles"]) != rows
            or sha256(raw).hexdigest() != packet["movie_sha256"]):
        raise ValueError("changed RNM or row counts")
    header(raw, pads)
    if (not complete or sorted(set(complete)) != complete or complete[0] < 0
            or complete[-1] != rows - 1 or not 0 <= -packet["t0"] < len(complete)):
        raise ValueError("invalid step-to-movie map")
    gaps = [j for i, end in zip(complete, complete[1:]) for j in range(i + 1, end)]
    if gaps != packet["lag"]:
        raise ValueError("inconsistent lag rows")
    trace = Trace.unpack(packet["trace"], rows)
    full = sha256()
    for j in complete:
        full.update(trace.ram[j])
    if full.hexdigest() != packet["complete_sha"]:
        raise ValueError("completed RAM digest changed")
    return trace


def save_states(folder, packet):
    offsets, digest = [0], sha256()
    if packet["states"]:
        with (folder / "states.bin").open("xb") as stream:
            for content in packet["states"]:
                state = decode(content)
                if not state.startswith(b"RNST"):
                    raise ValueError("invalid Ratnes state")
                digest.update(state)
                stream.write(state)
                offsets.append(stream.tell())
        if len(offsets) != packet["rows"] + 1 or digest.hexdigest() != packet["state_sha"]:
            raise ValueError("incomplete console states")
    return offsets


def save_pictures(folder, packet, trace):
    if not packet["video"]:
        return
    digest = sha256()
    (folder / "palette.rgb").write_bytes(decode(packet["palette"]))
    with gzip.open(folder / "screens.idx.gz", "xb", compresslevel=2) as stream:
        for j, content in enumerate(packet["video"]):
            pixels = decode(content)
            if len(pixels) != 256 * 240 or j >= packet["rows"]:
                raise ValueError("bad picture size or count")
            stream.write(pixels)
            video = bytearray(len(pixels) * 2)
            video[::2] = pixels
            pcm = trace.pcm[2 * trace.samples[j]:2 * trace.samples[j + 1]]
            if signature(video, pcm) != packet["hashes"][j]:
                raise ValueError(f"changed picture or audio on row {j}")
            digest.update(video)
    if len(packet["video"]) != packet["rows"] or digest.hexdigest() != packet["video_sha"]:
        raise ValueError("incomplete console pictures")


def save_alternatives(folder, packet, branches):
    rows = packet["rows"]
    if not branches:
        return [None] * rows, []
    mask = bytes.fromhex(branches["bits"])
    if len(mask) != rows:
        raise ValueError("incomplete substitution mask")
    info = []
    prefix = header(packet["witness"].encode("ascii"), packet["keys"])
    for n, alt in enumerate(branches["verified"], 1):
        contents = alt["movie"].encode("ascii")
        pads = bytes.fromhex(alt["pads"])
        validate(pads)
        count = sum(p != q for p, q in zip(packet["keys"], pads))
        if (len(pads) != rows or alt["rows"] != rows or not count or count != alt["changes"]
                or contents != movie_bytes(prefix, [], pads, 0)
                or sha256(contents).hexdigest() != alt["sha256"]):
            raise ValueError("alternative RNM differs from certified playback")
        name = f"alternate-{n}.rnm"
        (folder / name).write_bytes(contents)
        info.append(dict(name=name, sha256=alt["sha256"], changes=count, rows=rows))
    first, stop = branches["range"]
    return [b if first <= j < stop else None for j, b in enumerate(mask)], info


def timeline(folder, packet, trace, offsets, flags):
    times = {j: i + packet["t0"] for i, j in enumerate(packet["complete"])}
    lag = set(packet["lag"])
    with (folder / "rows.csv").open("x", newline="", encoding="ascii") as stream:
        w = csv.writer(stream)
        w.writerow(("row", "completed_tick", "partial", "p1", "mask", "interchangeable_bits",
                    "sprite_x_next", "sprite_y_next", "camera", "world_x", "y", "vx", "vy",
                    "engine_mode", "task", "world", "level", "timer", "score", "coins",
                    "cycles", "first_sample", "past_sample", "ram_offset", "state_offset",
                    "state_size", "ram_sha256", "av_sha256"))
        for j, (p, c) in enumerate(zip(packet["keys"], trace.ram)):
            off = (offsets[j], offsets[j + 1] - offsets[j]) if len(offsets) > 1 else ("", "")
            digits = lambda first, n: "".join(str(k) if k <= 9 else "?" for k in c[first:first + n])
            bits = "" if flags[j] is None else format_pad_str(flags[j])
            w.writerow((j, times.get(j, ""), int(j in lag), format_pad_str(p), f"{p:02x}", bits,
                        *sprite(c), camera(c), 256 * c[0x6d] + c[0x86], c[0xce], signed(c[0x57]),
                        signed(c[0x9f]), c[14], c[0x770], c[0x75f] + 1, c[0x75c] + 1,
                        digits(0x7f8, 3), digits(0x7de, 5) + "0", digits(0x7ed, 2), packet["cycles"][j],
                        trace.samples[j], trace.samples[j + 1], RAM * j, *off,
                        sha256(c).hexdigest(), packet["hashes"][j]))


def dump(path, data):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, allow_nan=False, indent=2)
        stream.write("\n")


def bundle(folder, plan, result):
    packet = result["replay"]
    trace = check(packet)
    offsets = save_states(folder, packet)
    save_pictures(folder, packet, trace)
    flags, alts = save_alternatives(folder, packet, result.get("branches"))
    (folder / "replay.rnm").write_text(packet["witness"], encoding="ascii")
    with (folder / "ram.bin").open("xb") as stream:
        stream.writelines(trace.ram)
    with wave.open(str(folder / "replay.wav"), "wb") as wav:
        wav.setparams((1, 2, 48000, 0, "NONE", ""))
        wav.writeframes(trace.pcm)
    timeline(folder, packet, trace, offsets, flags)
    dump(folder / "measurements.json", plan)
    if "lift" in result:
        with gzip.open(folder / "lift.json.gz", "xt", encoding="ascii") as stream:
            json.dump(result["lift"], stream, separators=(",", ":"))
    report = dict(rom_sha256=packet["rom"], ratnes_sha256=result["ratnes"],
                  movie_sha256=packet["movie_sha256"], rows=packet["rows"],
                  checked_steps=len(packet["complete"]), partial_rows=packet["lag"],
                  ram_sha256=packet["trace"]["ram_sha256"], pcm_sha256=packet["trace"]["pcm_sha256"],
                  state_sha256=packet["state_sha"], video_sha256=packet["video_sha"],
                  stages=result["stages"], alternatives=alts, boot=result["boot"],
                  scope="One candidate. A missing alternative never proves a unique input.")
    if "branches" in result:
        report["probes"] = {k: v for k, v in result["branches"].items() if k not in ("bits", "verified")}
        report["probes"]["rows_with_alternatives"] = sum(bool(x) for x in flags)
    if "lift" in result:
        report["lift_horizon"] = result["lift"]["horizon"]
    if "source" in result:
        report["source"] = result["source"]
    dump(folder / "report.json", report)
    return report
