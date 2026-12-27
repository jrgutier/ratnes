"""Combine scan, automatic room search, power-on replay and source measurements."""
from __future__ import annotations

from copy import copy
import gzip
from hashlib import sha256
import json
import sys

from . import smb_audio, smb_clock, smb_flash, smb_hud, smb_log, smb_measure, smb_rooms, smb_sources
from .game_lift import profile
from .reference import playback
from .smb_replay import movie_bytes
from .smb_timeline import write_inputs
from .smb_trace import Trace


def prepare(result, capture, reference, info, trace, options):
    config, sound, tones = dict(status="disabled"), [], []
    if options.audio:
        config, sound, tones = smb_audio.calibrate(options.video, result, trace, info["pads"])
    jobs = list(smb_rooms.plan(result, capture, reference, trace, options.room_beam))
    for job in jobs:
        job["cues"] = smb_audio.cues(job, result, config, sound, tones)
        if job["vine"]:
            job["width"] *= 2
        # Pad with releases for the scripted exit, including the last sprite picture.
        last = max(v[0] for v in job["obs"].values())
        job["tail"] = max(128, min(360, (job["scene"]["stop"] - last) * job["scene"]["stride"] + 1))
    return jobs, config, sound


def collect(capture, info, digits, options, header, jobs, packet, other):
    if any(packet[k] != info[k] for k in ("rom_sha256", "tas_sha256", "region", "ratnes_sha256")):
        raise ValueError("room search and reference used different inputs or emulator")
    measured = Trace.unpack(packet["trace"], packet["frames"])
    if len(packet["rooms"]) != len(jobs):
        raise ValueError("incomplete room results")
    rooms, files = [], {}
    cursor = 0
    for job, check in zip(jobs, packet["rooms"]):
        name = job["name"]
        if (name != check["name"] or check["start"] != job["start"] or check["offset"] != cursor
                or job["digest"] != check["anchor_ram_sha256"] or check["tail"] != job["tail"]):
            raise ValueError("incorrect room replay boundary")
        prefix = info["pads"][:job["start"] + 1]
        keys = bytes.fromhex(check["pads"])
        content = movie_bytes(header, prefix, keys, job["tail"])
        if (sha256(content).hexdigest() != check["movie_sha256"] or len(keys) != check["predicted_rows"]
                or len(prefix) + len(keys) + job["tail"] != check["frames"]):
            raise ValueError("export would differ from the recovered RNM that was replayed")
        checks, compact = smb_measure.compare(capture, other, measured, options, job, check, digits)
        compact["rom_sha256"] = info["rom_sha256"]
        row = smb_measure.summarize(check, checks, job["scene"], job["geometry"])
        row["fade"] = smb_measure.transition(other, check, job["obs"], job["scene"])
        row.update(width=job["width"], sound_cue_rows=len(job["cues"]))
        rooms.append(row)
        files[name + ".rnm"] = content
        files[name + ".json"] = (json.dumps(compact, indent=2, allow_nan=False) + "\n").encode()
        cursor += len(keys) + job["tail"]
    if cursor != len(other.index):
        raise ValueError("unexpected number of room replay pictures")
    return rooms, files, measured


def save(directory, result, info, trace, files, measured, fixed):
    directory.mkdir()
    for name, content in files.items():
        with (directory / name).open("xb") as f:
            f.write(content)
    recovery = result["recovery"]
    for name, states in [("reference", trace.ram), ("rooms", measured.ram)]:
        raw = b"".join(states)
        recovery[name + "_ram_sha256"] = sha256(raw).hexdigest()
        with (directory / (name + ".ram.gz")).open("xb") as f:
            f.write(gzip.compress(raw, compresslevel=3, mtime=0))
    with (directory / "discrepancies.csv").open("x", encoding="utf-8", newline="") as f:
        recovery["log_entries"] = smb_log.write(f, result, fixed)
    with (directory / "status.csv").open("x", encoding="utf-8", newline="") as f:
        smb_clock.write(f, fixed)
    with (directory / "inputs.csv").open("x", encoding="utf-8", newline="") as f:
        recovery["mapped_pictures"] = write_inputs(f, result, recovery["rooms"], info["pads"])


def recover(result, capture, reference, info, options, packet, header):
    trace = Trace.unpack(packet, info["frames"])
    if options.progress:
        print("sentar measuring SMB room entrances, poses and scroll", file=sys.stderr)
    jobs, audio, sound = prepare(result, capture, reference, info, trace, options)
    digits = smb_hud.learn(reference, trace.ram)
    rooms, files, measured, images = [], {}, Trace(False), {}
    if jobs:
        request = copy(options)
        request.trials = dict(rooms=jobs, header=header, clock=info["clock"], pads=info["pads"])
        with playback(request) as (data, other):
            rooms, files, measured = collect(capture, info, digits, options, header, jobs, data, other)
            smb_audio.check(rooms, measured, audio, sound, [r["pictures"] for r in rooms])
            if options.review:
                from .smb_review import searched
                images = searched(rooms, other)
    if options.progress:
        print("sentar checking the status bar against one reference clock", file=sys.stderr)
    gaps = smb_hud.audit(capture, reference, result, digits)
    result["recovery"] = dict(lift="smb", profile_sha256=profile("smb")["sha256"],
                              audio=audio, status_bar=gaps, rooms=rooms, beam=options.room_beam,
                              searched_rows=sum(r["predicted_rows"] for r in rooms),
                              matched_ram=sum(r["ram_matches"] for r in rooms))
    result["scope"] = ("Aligned spans use the supplied TAS. Each room restarts from its TAS prefix. "
                       "RAM checks compare the lifted search with Ratnes. Video and audio fits are estimates.")
    result["recovery"]["status_clock"], rows = smb_clock.audit(result, capture, reference, digits)
    result["recovery"]["flashes"] = smb_flash.audit(result, capture, reference)
    result["recovery"]["comparisons"], strips = smb_sources.compare(result, capture, reference, options)
    save(options.recover, result, info, trace, files, measured, rows)
    return options.recover, info["pads"], images, strips
