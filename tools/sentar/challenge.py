"""Check whether a visual correspondence depends on the reference's controller changes."""
from __future__ import annotations

from collections import defaultdict
from copy import copy
from hashlib import sha256
from itertools import product, repeat

from .emulator import Machine, advance, format_input
from .search import HORIZONTAL, VERTICAL
from .vision import Renderer, absolute

# A little more than a single pixel or a few palette rounding errors.
MIN_SIGNAL = 32 * 3 * 32
MAX_AXES = 3


def replacements(pads):
    """Change just the conflicting directions. A simultaneous pair has three repairs."""
    axes = [(i, mask) for i, pad in enumerate(pads)
            for mask in (HORIZONTAL, VERTICAL, HORIZONTAL << 8, VERTICAL << 8)
            if pad & mask == mask]
    variants = []
    if 0 < len(axes) <= MAX_AXES:
        for values in product((0, 1, 2), repeat=len(axes)):
            revised = list(pads)
            for (i, mask), value in zip(axes, values):
                revised[i] = (revised[i] & ~mask) | ((mask & -mask) * value)
            variants.append(revised)
    return axes, variants


def plan(blocks, width, pads):
    trials, index = [], {}
    size = 0
    for s in blocks:
        axes, variants = replacements(pads[s:s + width])
        trials.append([s, width, pads[s - 1] if s else 0, variants])
        index[s] = size, axes, variants
        size += (2 + len(variants)) * width
    return trials, index, size


def render_trials(command, rom, options, output, folder):
    """Render alternatives and hash a separate unmodified playback over the same intervals."""
    check = sha256()
    cursor = 0
    with Machine(command, str(rom), options.candidate, folder) as machine:
        renderer = Renderer(machine.lut)
        for first, length, held, variants in options.trials:
            if first < cursor or length <= 0 or first + length > machine.movie_total:
                raise ValueError("invalid challenge interval")
            advance(machine, first - cursor)
            state = machine.save()
            for choices in (repeat(0, length), repeat(held, length), *variants):
                for pad in choices:
                    output.append(-1.0, renderer.rgb(machine.play(pad)))
                machine.restore(state)
            for _ in range(length):
                frame = machine.step_movie()
                if frame is None:
                    raise ValueError("reference ended during a controller challenge")
                check.update(renderer.rgb(frame[0]))
            cursor = first + length
    return dict(region=machine.region, frames=len(output.index), baseline_sha256=check.hexdigest(),
                reference_sha256=output.signature.hexdigest())


def windows(spans, width):
    """Only test complete, non-overlapping blocks inside a continuous visual alignment."""
    for span in spans:
        start = (span["movie_start"] + width - 1) // width * width
        yield list(range(start, span["movie_end"] + 2 - width, width))


def measure(samples, view, reference, capture, other, shift, vary_shift=False):
    strength = changed = 0
    deltas = dict.fromkeys(view.shifts if vary_shift else [tuple(shift)], 0)
    for movie_frame, video_frame, trial in samples:
        original = view.extract(reference.picture(movie_frame))
        alternative = view.extract(other.picture(trial))
        if original == alternative:
            continue
        strength += sum(absolute(original, alternative))
        source = capture.picture(video_frame)
        for offset in deltas:
            recorded = view.extract(source, *offset)
            deltas[offset] += sum(absolute(recorded, alternative)) - sum(absolute(recorded, original))
        changed += 1
    # Identical scenery contributes zero even when the palette is wrong. Gain
    # lies in [-1, 1] by the triangle inequality, not a calibrated probability.
    difference = deltas[tuple(shift)]
    gain = round(difference / strength, 6) if strength >= MIN_SIGNAL else None
    result = dict(signal=strength, gain=gain, changed=changed, error_delta=difference)
    if vary_shift and gain is not None:
        gains = [round(v / strength, 6) for v in deltas.values()]
        result["gain_range"] = [min(gains), max(gains)]
    return result


def directions(start, axes, variants, original, compare):
    rows = sorted({i for i, _ in axes})
    players = 2 if any(original[start + i] >> 8 for i in rows) else 1
    details = dict(rows=[start + i for i in rows], axes=len(axes),
                   original=[format_input(original[start + i], players) for i in rows], repairs=[])
    if not variants:
        details["status"] = "too_many_axes"
        return details
    for i, choice in enumerate(variants):
        details["repairs"].append(dict(pads=[format_input(choice[j], players) for j in rows],
                                       **compare(i + 2)))
    details["status"] = preference(details["repairs"])
    return details


def preference(repairs):
    # A one-pixel translation can reverse a close result. Require the sign
    # and margin to hold over *every* allowed fixed translation of this block.
    ranges = [repair.get("gain_range", [0, 0]) for repair in repairs]
    if ranges and all(low > 0.10 for low, high in ranges):
        return "favors_reference"
    if any(high < -0.10 for low, high in ranges):
        return "favors_repair"
    return "inconclusive"


def score_blocks(result, view, capture, reference, other, starts, index, width, pads):
    first = result["settings"]["skip"]
    shift = result["shift"]
    for span, blocks in zip(result["segments"], starts):
        rows = defaultdict(list)
        for i in range(span["video_start"] - first, span["video_end"] - first + 1):
            j = result["pictures"][i]["movie_frame"]
            rows[j - j % width].append((j, i))
        scored = []
        for start in blocks:
            position, axes, variants = index[start]

            def compare(k):
                trials = [(j, i, position + k * width + j - start) for j, i in rows[start]]
                return measure(trials, view, reference, capture, other, shift, vary_shift=k >= 2)

            entry = dict(movie_start=start, movie_end=start + width - 1, pictures=len(rows[start]))
            entry.update(release=compare(0), hold=compare(1))
            if axes:
                entry["directions"] = directions(start, axes, variants, pads, compare)
            scored.append(entry)
        span["blocks"] = scored
        votes = [b["directions"]["status"] for b in scored if "directions" in b]
        span["directions"] = {k: votes.count(k) for k in
                              ("favors_reference", "inconclusive", "favors_repair", "too_many_axes")}
        for mode in ("release", "hold"):
            gains = [block[mode]["gain"] for block in scored if block[mode]["gain"] is not None]
            span[mode] = dict(tested=len(scored), visible=len(gains), favored=sum(g > 0.10 for g in gains),
                              contradicted=sum(g < -0.10 for g in gains))


def challenge(result, capture, reference, info, view, options):
    from .reference import playback
    width = options.challenge
    starts = list(windows(result["segments"], width))
    blocks = sorted({start for group in starts for start in group})
    trials, index, count = plan(blocks, width, info["pads"])
    if not blocks:
        score_blocks(result, view, capture, reference, None, starts, index, width, info["pads"])
        return
    trial = copy(options)
    trial.trials = trials
    with playback(trial) as (metadata, other):
        check = sha256()
        for start in blocks:
            for j in range(start, start + width):
                check.update(reference.picture(j))
        keys = ("rom_sha256", "tas_sha256", "region", "ratnes_sha256")
        if (any(metadata[k] != info[k] for k in keys) or metadata["baseline_sha256"] != check.hexdigest()
                or len(other.index) != count):
            raise ValueError("control replay changed during the controller challenge")
        result["challenge"] = metadata
        score_blocks(result, view, capture, reference, other, starts, index, width, info["pads"])
