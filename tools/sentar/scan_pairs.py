"""Exhaust a two-input uncertainty window in one fixed power-on replay."""
from __future__ import annotations

from copy import copy

from .emulator import Machine, advance, format_input
from .scan_holds import runs
from .search import opposing
from .vision import Renderer


def pair_counts(first, second, third, pairs):
    mask = [255, 255]
    count = legal = total = 0
    example = None
    for p, q, match in pairs:
        total += 1
        if match:
            count += 1
            legal += not (opposing(p) or opposing(q))
            mask[0] &= p
            mask[1] &= q
            if example is None:
                example = [format_input(p, 1), format_input(q, 1)]
    return dict(movie_start=first, movie_rows=[first, first + 2], tested=total, matches=count,
                matches_without_opposites=legal, example=example, second_port=second,
                shared_buttons=[format_input(k, 1) for k in mask] if count else None,
                third_input=format_input(third, 1))


def enumerate_pairs(machine, start, baseline, second):
    """Compare raw output on the first and third row. The middle picture is unobserved."""
    for p in range(256):
        one = machine.branch(start, p | second[0] << 8)
        state = machine.save()
        for q in range(256):
            if one == baseline[0]:
                machine.branch(state, q | second[1] << 8)
                match = machine.play(second[2] << 8) == baseline[2]
            else:
                match = False
            yield p, q, match


def render_pairs(command, rom, options, output, folder):
    start, pads = options.trials["pair"]
    with Machine(command, str(rom), options.candidate, folder) as machine:
        if start < 0 or len(pads) != 3 or start + 3 > machine.movie_total:
            raise ValueError("pair window outside the input movie")
        advance(machine, start)
        state = machine.save()
        baseline = [machine.play(pad) for pad in pads]
        renderer = Renderer(machine.lut)
        for pic in baseline:
            output.append(-1.0, renderer.rgb(pic))
        other = [pad >> 8 for pad in pads]
        result = pair_counts(start, other, 0, enumerate_pairs(machine, state, baseline, other))
    return dict(region=machine.region, frames=3, reference_sha256=output.signature.hexdigest(),
                pair=result)


def select(result, pads, requested):
    eligible = []
    skip = result["settings"]["skip"]
    for span in result["segments"]:
        begin, end = span["video_start"] - skip, span["video_end"] - skip
        seen = {row["movie_frame"]: row["video_frame"] for row in result["pictures"][begin:end + 1]}
        if requested == "longest":
            candidates = [(n, size) for n, _, size, axis in runs(pads, span["movie_start"], span["movie_end"])
                          if axis.startswith("P1")]
        else:
            candidates = [(requested, 1)]
        for n, size in candidates:
            if n in seen and n + 2 in seen and n + 1 not in seen:
                eligible.append((-size, n, seen[n], seen[n + 2]))
    if not eligible:
        return None
    return min(eligible)[1:]


def check_pair(result, reference, info, options):
    from .reference import playback
    target = select(result, info["pads"], options.test_pair)
    result["settings"]["test_pair"] = options.test_pair
    if target is None:
        result["pair"] = dict(status="no_window")
        return
    first, left, right = target
    request = copy(options)
    request.trials = dict(pair=[first, info["pads"][first:first + 3]])
    with playback(request) as (packet, output):
        if (any(packet[k] != info[k] for k in ("rom_sha256", "tas_sha256", "region", "ratnes_sha256"))
                or any(output.picture(i) != reference.picture(first + i) for i in range(3))):
            raise ValueError("reference replay changed during pair enumeration")
        result["pair"] = dict(packet["pair"], status="tested", video_frames=[left, right],
                              scope="Exact TAS pictures only. Fixed prefix, port 2 and third-row P1 release.")
