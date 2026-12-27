"""Test whole runs of opposing directions, including rows the camera skipped."""
from __future__ import annotations

from bisect import bisect_left
from copy import copy
from hashlib import sha256

from .challenge import measure, preference
from .emulator import Machine, advance
from .scan_timeline import AXES, interpolate
from .vision import Renderer


def runs(pads, first, end):
    """Lengths describe the part of each axis hold inside this alignment."""
    for axis, label in AXES:
        i = first
        while i <= end:
            start = i
            while i <= end and pads[i] & axis == axis:
                i += 1
            if i > start:
                yield start, axis, i - start, label
            i += 1


def replacement(pads, axis, count, direction):
    """Only this axis is edited. Other axes, the other controller and the tail are fixed."""
    low_bit = axis & -axis
    for i, value in enumerate(pads):
        yield (value & ~axis) | (low_bit * direction) if i < count else value


def render_holds(command, rom, options, output, folder):
    """Targets can overlap. Restore the anchor before advancing the original movie cursor."""
    check = sha256()
    cursor = 0
    with Machine(command, str(rom), options.candidate, folder) as machine:
        renderer = Renderer(machine.lut)
        for first, axis, count, pads in options.trials["holds"]:
            if (first < cursor or not 0 < count <= len(pads) or first + len(pads) > machine.movie_total
                    or axis not in dict(AXES) or not all(p & axis == axis for p in pads[:count])):
                raise ValueError("invalid opposing hold interval")
            advance(machine, first - cursor)
            state = machine.save()
            for direction in range(3):
                for pad in replacement(pads, axis, count, direction):
                    output.append(-1.0, renderer.rgb(machine.play(pad)))
                machine.restore(state)
            for pad in pads:
                check.update(renderer.rgb(machine.play(pad)))
            machine.restore(state)
            cursor = first
    return dict(region=machine.region, frames=len(output.index), baseline_sha256=check.hexdigest(),
                reference_sha256=output.signature.hexdigest())


def locate(result, frames, offset, j):
    """Timestamp one row. Never pass off a between-picture estimate as a sample."""
    i = offset + bisect_left(frames, j)
    row = result["pictures"][i]
    direct = row["movie_frame"] == j
    time = row["video_time"] if direct else interpolate(result["pictures"][i - 1], row, j)
    return dict(at=row["video_frame"], sampled=direct, time=time)


def plan(result, pads, tail):
    """Deduplicate work across spans. Only the controls and indices go to the builder."""
    trials, jobs = {}, []
    skip = result["settings"]["skip"]
    for span in result["segments"]:
        span["opposite_holds"] = []
        first, end = span["movie_start"], span["movie_end"]
        offset = span["video_start"] - skip
        frames = [r["movie_frame"] for r in result["pictures"][offset:span["video_end"] + 1 - skip]]
        for start, axis, count, label in runs(pads, first, end):
            stop = min(end + 1, start + count + tail)
            key = start, axis, count, stop
            trials[key] = [start, axis, count, pads[start:stop]]
            samples = [(frames[i], offset + i) for i in range(bisect_left(frames, start),
                                                               bisect_left(frames, stop))]
            begin = locate(result, frames, offset, start)
            end_at = locate(result, frames, offset, start + count - 1)
            jobs.append((span, key, label, samples, begin, end_at))
    return trials, jobs


def score(result, samples, label, key, position, view, capture, reference, other):
    start, axis, count, stop = key
    original = [(j, i) for j, i in samples if j < start + count]
    entry = dict(axis=label, movie_start=start, movie_end=start + count - 1,
                 tested_through=stop - 1, pictures=len(samples), repairs=[],
                 sampled_rows=len({j for j, _ in original}),
                 video_start=result["pictures"][original[0][1]]["video_frame"] if original else None,
                 video_end=result["pictures"][original[-1][1]]["video_frame"] if original else None)
    for direction in ("neither", *label.split()[1]):
        choices = [(j, i, position + j - start) for j, i in samples]
        trial = measure(choices, view, reference, capture, other, result["shift"], vary_shift=True)
        entry["repairs"].append(dict(keep=direction, **trial))
        position += stop - start
    entry["status"] = preference(entry["repairs"])
    return entry


def check_holds(result, capture, reference, info, view, options):
    from .reference import playback
    tail = options.test_opposites
    result["settings"]["test_opposites"] = tail
    trials, jobs = plan(result, info["pads"], tail)
    if not trials:
        return
    request = copy(options)
    request.trials = dict(holds=[trials[k] for k in sorted(trials)])
    positions = {}
    count = 0
    check = sha256()
    for key in sorted(trials):
        positions[key] = count
        start, _, _, stop = key
        for frame in range(start, stop):
            check.update(reference.picture(frame))
        count += 3 * (stop - start)
    with playback(request) as (metadata, other):
        keys = ("rom_sha256", "tas_sha256", "region", "ratnes_sha256")
        if (any(metadata[k] != info[k] for k in keys) or metadata["baseline_sha256"] != check.hexdigest()
                or len(other.index) != count):
            raise ValueError("control replay changed during the opposing hold test")
        result["opposition_test"] = metadata
        for span, key, label, samples, begin, end_at in jobs:
            entry = score(result, samples, label, key, positions[key], view, capture, reference, other)
            entry.update(begin=begin, end=end_at)
            span["opposite_holds"].append(entry)
        for span in result["segments"]:
            span["opposite_holds"].sort(key=lambda row: (row["movie_start"], row["axis"]))
