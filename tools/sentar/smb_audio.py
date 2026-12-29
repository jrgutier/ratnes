"""Calibrate a game soundtrack against Ratnes, then score candidate jump times.

All timestamps below count 10 ms windows unless a unit is shown explicitly.
Pitch and audiovisual lag are independent of the fitted picture clock.
"""
from __future__ import annotations

from array import array
from cmath import exp
from collections import Counter
from math import cos, tau
from pathlib import Path
from statistics import mean
import subprocess
import sys

from .smb_search import jump
from .vision import population

N = 256
ORDER = [int(f"{i:08b}"[::-1], 2) for i in range(N)]
WINDOW = [.5 - .5 * cos(tau * i / N) for i in ORDER]


def butterfly():
    for bits in range(8):
        size = 1 << bits
        factors = [exp(-1j * tau * j / (2 * size)) for j in range(size)]
        for base in range(0, N, size * 2):
            for j, factor in enumerate(factors):
                yield base + j, base + j + size, factor


FFT = list(butterfly())


def signature(block):
    """Eight strongest local spectral peaks of a Hann-windowed 32 ms block."""
    x = [block[i] * k for i, k in zip(ORDER, WINDOW)]
    for a, b, r in FFT:
        k = x[b] * r
        x[b] = x[a] - k
        x[a] += k
    power = [abs(v) for v in x[:128]]
    peaks = sorted((i for i in range(4, 126) if power[i - 1] < power[i] >= power[i + 1]),
                   key=power.__getitem__, reverse=True)[:8]
    if not peaks or power[peaks[0]] < 10000:
        return 0
    threshold = power[peaks[0]] * .09
    return sum(1 << j for j in peaks if power[j] >= threshold)


def spectra(path=None, pcm=None, interval=None, *, capture_errors=False):
    args = (["-i", str(Path(path).resolve())] if path is not None else
            ["-f", "s16le", "-ar", "48000", "-ac", "1", "-i", "pipe:0"])
    if interval is not None:
        first, duration = interval
        args = ["-ss", str(first), *args, "-t", str(duration)]
    data = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", *args, "-map", "0:a:0",
                           "-ar", "8000", "-ac", "1", "-f", "s16le", "pipe:1"],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE if capture_errors else None,
                          input=pcm, check=True).stdout
    samples = array("h", data)
    if sys.byteorder != "little":
        samples.byteswap()
    padding = array("h", [0]) * (N // 2)
    raw = padding + samples + padding
    return [signature(raw[i:i + N]) for i in range(0, len(samples), 80)]


def bands(mask):
    while mask:
        yield (mask & -mask).bit_length() - 1
        mask &= mask - 1


def warp(mask, pitch):
    values = 0
    for k in bands(mask):
        values |= 1 << min(127, round(k * pitch))
    return values


def broad(mask):
    return mask | (mask << 1) | (mask >> 1)


def agreement(a, b):
    return 2 * population(a & b) / max(8, population(a) + population(b))


def fit(source, replay, pairs):
    """Estimate one independent pitch multiplier and audio lag, in 10 ms units."""
    points = [(a, b) for a, b in pairs if 53 <= a < len(source) - 53
              and 0 <= b < len(replay) and replay[b] and source[a]]
    if len(points) < 50:
        return None
    points = points[::max(1, len(points) // 480)]
    lines = [(a, list(bands(replay[b]))) for a, b in points]

    def score(ratio, lag, use, wide):
        total = 0
        for offset, frequencies in use:
            mask = 0
            for i in frequencies:
                mask |= 1 << min(127, round(i * ratio))
            actual = source[offset + lag]
            total += agreement(broad(mask), broad(actual)) if wide else agreement(mask, actual)
        return total / len(use)

    def best(scales, lags, unit, use, wide):
        # Quantized peaks can give identical results over a range of ratios.
        # A tuple max on (overlap, ratio, lag) falsely reports a pitch increase
        # even for a sound compared with itself. Prefer the smallest correction.
        return max((score(i / unit, t, use, wide), -abs(i - unit), -abs(t), i, t)
                   for i in scales for t in lags)

    coarse = lines[::3]
    *_, mult, delay = best(range(80, 126, 2), range(-48, 49, 3), 100, coarse, True)
    strength, _, _, value, lag = best(range(mult * 10 - 25, mult * 10 + 26),
                                      range(delay - 4, delay + 5), 1000, lines, False)
    scale = value / 1000
    control = score(1, 0, lines, False)
    shifted = score(scale, lag, lines, True)
    return dict(pitch=scale, lag_ms=10 * lag, samples=len(lines),
                overlap=round(strength, 4), uncorrected=round(control, 4),
                wide_overlap=round(shifted, 4))


def learn(replay, events, pitch):
    """Retain tones systematically present just after upward takeoff in the replay."""
    baseline, onset = Counter(), Counter()
    for t in events:
        for dt in range(0, 22):
            if t + dt >= len(replay) or t - 30 < 0:
                continue
            onset.update((dt, k) for k in bands(replay[t + dt]))
            baseline.update((dt, k) for k in bands(replay[t + dt - 30]))
    return [(dt, round(k * pitch), (n - baseline[dt, k]) / len(events))
            for (dt, k), n in onset.items() if n - baseline[dt, k] >= .5 * len(events)
            and k >= 10]


def correlation(source, template, t):
    if t < 0 or t + 22 > len(source) or not template:
        return 0.
    total = sum(weight for _, _, weight in template)
    present = sum(weight for dt, k, weight in template if broad(source[t + dt]) & (1 << k))
    return present / total


def calibrate(path, result, trace, pads):
    rows, skip = result["pictures"], result["settings"]["skip"]
    pairs = [(round(100 * rows[i]["video_time"]), round(trace.samples[rows[i]["movie_frame"]] / 480))
             for span in result["segments"]
             for i in range(span["video_start"] - skip, span["video_end"] + 1 - skip)]
    source = spectra(path=path)
    replay = spectra(pcm=trace.pcm)
    config = fit(source, replay, pairs)
    if config is None or config["overlap"] < .18:
        return dict(status="insufficient_alignment"), source, []
    events = [round(trace.samples[i] / 480) for i in range(1, len(pads))
              if jump(trace.ram[i - 1], trace.ram[i], pads[i])]
    template = learn(replay, events, config["pitch"]) if len(events) >= 10 else []
    config.update(status="estimated", reference_jumps=len(events), template_tones=len(template))
    return config, source, template


def cues(job, result, config, source, template):
    """Reward rather than require takeoff sounds. Some cuts change or mask them."""
    if not template:
        return {}
    rows = result["pictures"]
    costs = {}
    for j, target in job["obs"].items():
        center = 100 * rows[target[0]]["video_time"] + config["lag_ms"] / 10
        for delta in range(job["scene"]["stride"]):
            t = round(center - 1.66 * (delta + 1))
            weight = max(correlation(source, template, t + k) for k in range(-3, 4))
            if weight > .5:
                costs[j - delta] = round(-18 * (weight - .5), 4)
    return costs


def check(jobs, trace, config, source, comparisons):
    """Score the newly generated soundtrack at the fixed pitch and lag."""
    if config.get("status") != "estimated":
        return
    sounds = spectra(pcm=trace.pcm)
    shifted = [broad(warp(s, config["pitch"])) for s in sounds]
    for job, rows in zip(jobs, comparisons):
        scores = []
        for row in rows:
            i = job["offset"] + row["movie_frame"] - job["start"] - 1
            t = round(row["video_time"] * 100 + config["lag_ms"] / 10)
            u = round(trace.samples[i] / 480)
            if 0 <= t < len(source) and 0 <= u < len(sounds) and (source[t] or sounds[u]):
                score = agreement(broad(source[t]), shifted[u])
                scores.append(score)
                row["sound_overlap"] = round(score, 4)
        job["audio_pictures"] = len(scores)
        job["sound_overlap"] = round(mean(scores), 4) if scores else None
