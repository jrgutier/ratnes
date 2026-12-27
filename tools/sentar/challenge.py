"""Check whether a visual correspondence depends on the reference's controller changes."""
from __future__ import annotations

from collections import defaultdict
from copy import copy
from hashlib import sha256

from .emulator import Machine, advance
from .vision import Renderer, absolute

# A little more than a single pixel or a few palette rounding errors.
MIN_SIGNAL = 32 * 3 * 32


def render_trials(command, rom, options, output, folder):
    """Return two counterfactuals per row, plus a digest of independent unmodified playback."""
    check = sha256()
    cursor = 0
    with Machine(command, str(rom), options.candidate, folder) as machine:
        renderer = Renderer(machine.lut)
        for first, length, held in options.trials:
            if first < cursor or length <= 0 or first + length > machine.movie_total:
                raise ValueError("invalid challenge interval")
            advance(machine, first - cursor)
            state = machine.save()
            for pad in (0, held):
                for _ in range(length):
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


def measure(samples, view, reference, capture, other, shift):
    strength = difference = changed = 0
    for movie_frame, video_frame, trial in samples:
        original = view.extract(reference.picture(movie_frame))
        alternative = view.extract(other.picture(trial))
        if original == alternative:
            continue
        recorded = view.extract(capture.picture(video_frame), *shift)
        strength += sum(absolute(original, alternative))
        difference += sum(absolute(recorded, alternative)) - sum(absolute(recorded, original))
        changed += 1
    # Identical scenery contributes zero even when the palette is wrong. Gain
    # lies in [-1, 1] by the triangle inequality, not a calibrated probability.
    gain = round(difference / strength, 6) if strength >= MIN_SIGNAL else None
    return dict(signal=strength, gain=gain, changed=changed)


def score_blocks(result, view, capture, reference, other, starts, index, width):
    first = result["settings"]["skip"]
    shift = result["shift"]
    for span, blocks in zip(result["segments"], starts):
        rows = defaultdict(list)
        for i in range(span["video_start"] - first, span["video_end"] - first + 1):
            j = result["pictures"][i]["movie_frame"]
            rows[j - j % width].append((j, i))
        scored = []
        for start in blocks:
            entry = dict(movie_start=start, movie_end=start + width - 1, pictures=len(rows[start]))
            for mode, offset in (("release", 0), ("hold", width)):
                trials = [(j, i, index[start] + offset + j - start) for j, i in rows[start]]
                entry[mode] = measure(trials, view, reference, capture, other, shift)
            scored.append(entry)
        span["blocks"] = scored
        for mode in ("release", "hold"):
            gains = [block[mode]["gain"] for block in scored if block[mode]["gain"] is not None]
            span[mode] = dict(tested=len(scored), visible=len(gains), favored=sum(g > 0.10 for g in gains),
                              contradicted=sum(g < -0.10 for g in gains))


def challenge(result, capture, reference, info, view, options):
    from .reference import playback
    width = options.challenge
    starts = list(windows(result["segments"], width))
    blocks = sorted({start for group in starts for start in group})
    index = {start: 2 * i * width for i, start in enumerate(blocks)}
    if not blocks:
        score_blocks(result, view, capture, reference, None, starts, index, width)
        return
    trial = copy(options)
    trial.trials = [[s, width, info["pads"][s - 1] if s else 0] for s in blocks]
    with playback(trial) as (metadata, other):
        check = sha256()
        for start in blocks:
            for j in range(start, start + width):
                check.update(reference.picture(j))
        keys = ("rom_sha256", "tas_sha256", "region", "ratnes_sha256")
        if (any(metadata[k] != info[k] for k in keys) or metadata["baseline_sha256"] != check.hexdigest()
                or len(other.index) != 2 * len(blocks) * width):
            raise ValueError("control replay changed during the controller challenge")
        result["challenge"] = metadata
        score_blocks(result, view, capture, reference, other, starts, index, width)
