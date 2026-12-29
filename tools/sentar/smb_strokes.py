"""Match a repeated sound between two parts of a sparse SMB recording.

The game can request the same effect for a bounce on land and a swim
stroke. Learn the waveform only on land and check its timing against
underwater reversals before proposing any additional soft evidence.
"""
from __future__ import annotations

import json
from math import ceil
from pathlib import Path
import subprocess

from .smb_cues import RATE

HZ = 8000


def pcm16(path, first, duration):
    args = ["ffmpeg", "-v", "error", "-nostdin", "-ss", str(first),
            "-i", str(Path(path).resolve()), "-t", str(duration), "-map", "0:a:0",
            "-ar", str(HZ), "-ac", "1", "-f", "s16le", "pipe:1"]
    return subprocess.check_output(args, stderr=subprocess.PIPE)


def landings(scenes):
    """Screen-space reversals after a fall. Exclude audible ordinary jumps."""
    for scene in scenes:
        rows = scene["points"]
        for a, b, c, d, e in zip(rows, rows[1:], rows[2:], rows[3:], rows[4:]):
            if min(p[8] for p in (a, b, c, d)) < 500 or not 50 < c[3] < 199:
                continue
            if not a[3] < b[3] <= c[3] or not 0 < c[3]-d[3] <= 17:
                continue
            if not 13 <= c[3]-a[3] <= 36:
                continue
            if e[8] >= 555 and (e[3] >= d[3]+2 or c[3]-e[3] > 22):
                continue
            if not any(abs(c[1]-t) <= 7 for t, _ in scene.get("cues", ())):
                yield c[1]-1


def turns(rows):
    """A few independent visual anchors. A stroke need not reverse motion."""
    for a, b, c, d in zip(rows, rows[1:], rows[2:], rows[3:]):
        if min(p[8] for p in (a, b, c, d)) < 740 or not 38 <= c[3] < 210:
            continue
        if a[3] <= b[3] <= c[3] and c[3]-a[3] >= 1.5 and c[3]-d[3] > 1.5:
            yield c[1]


def correlate(pcm, anchors, first, last):
    script = Path(__file__).with_name("smb_wave.js")
    args = dict(anchors=anchors, first=first, last=last)
    return json.loads(subprocess.check_output(["node", str(script), json.dumps(args)], input=pcm))


def accept(peaks, expected):
    """Count well-spaced visual turns with a distinct nearby audio peak."""
    hits, used = 0, set()
    for t in expected:
        near = [(abs(t-k), k) for k, _ in peaks if abs(t-k) <= 2.5 and k not in used]
        if near:
            used.add(min(near)[1])
            hits += 1
    return hits


def measure(scenes, path, origin):
    index = next((i for i, s in enumerate(scenes) if s["level"] == 84 and s.get("sky", 0) > 400), None)
    if index is None:
        return dict(reason="no swimming scene")
    group = scenes[index]
    rows = group["points"]
    seeds = list(landings(scenes[:index]))
    expected = list(turns(rows))
    report = dict(landings=len(seeds), turns=len(expected))
    if len(seeds) < 8 or len(expected) < 4:
        return dict(report, reason="too few clear turns")
    if len(seeds) > 32:
        seeds = [seeds[round(i*(len(seeds)-1)/31)] for i in range(32)]
    first = max(0, int(origin)-1)
    duration = ceil(origin-first + rows[-1][1]/RATE)+1
    if not 0 < duration <= 900 or rows[-1][1]-rows[0][1] > RATE*45:
        return dict(report, reason="outside waveform search limits")

    def sample(t):
        return round((t/RATE+origin-first)*HZ)

    try:
        pcm = pcm16(path, first, duration)
    except subprocess.CalledProcessError:
        return dict(report, reason="no decodable soundtrack")
    stats = correlate(pcm, [sample(t) for t in seeds], sample(rows[0][1]), sample(rows[-1][1]))
    aligned = stats.pop("peaks", [])
    if "reason" in stats:
        return dict(report, **stats)
    peaks = [[round((i/HZ+first-origin)*RATE, 5), v] for i, v in aligned]
    hits = accept(peaks, expected)
    report.update(stats, hits=hits, peaks=len(peaks))
    if hits < max(4, .65*len(expected)) or len(peaks) > 6*len(expected):
        return dict(report, reason="poor agreement with unseen turns")
    group["strokes"] = peaks
    return dict(report, used=True)
