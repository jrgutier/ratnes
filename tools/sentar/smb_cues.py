"""Learn a takeoff sound from visible jumps in the same recording.

This is an optional timing cue. No reference soundtrack, movie or player
input is used, and a peak by itself never authorizes a game transition.
"""
from __future__ import annotations

from collections import Counter
from math import ceil
from statistics import median
from subprocess import CalledProcessError

from tools.video.presets import region_fps
from .smb_audio import bands, spectra

RATE = float(region_fps("ntsc"))
OFFSETS = range(-8, 26)  # 10 ms spectral windows relative to takeoff


def takeoffs(scenes):
    """Estimate an onset only for a clear lift-off from a stationary height."""
    for group in scenes:
        rows = group["points"]
        for a, b, c in zip(rows, rows[1:], rows[2:]):
            if min(a[8], b[8], c[8]) < 700 or abs(b[3]-a[3]) > 2:
                continue
            floor = 16*round((b[3]-1)/16)+1
            dy = floor-c[3]
            if 30 < floor <= 195 and abs(floor-b[3]) <= 2 and 7 < dy < 24:
                # Back-project the first upward displacement. The constant
                # is a fit in pixels per update, not a required velocity.
                yield group["level"], c[1]-dy/4.75


def kernel(masks, centers):
    """Weight frequent spectral peaks by excess over their background rate."""
    background = Counter(b for m in masks for b in bands(m))
    for dt in OFFSETS:
        seen = Counter(b for i in centers for b in bands(masks[i+dt]))
        for b, count in sorted(seen.items()):
            weight = count/len(centers) - background[b]/len(masks) - .12
            if weight > 0:
                yield dt, b, weight


def correlate(masks, taps):
    active = {}
    for i, mask in enumerate(masks):
        for b in bands(mask):
            active.setdefault(b, []).append(i)
    result = [0.] * len(masks)
    for dt, b, weight in taps:
        for i in active.get(b, ()):
            if 0 <= i-dt < len(result):
                result[i-dt] += weight
    return result


def maxima(values, threshold, distance=12):
    """Keep one response per local pulse. Distance is in 10 ms windows."""
    selected = []
    blocked = set()
    for i in sorted(range(len(values)), key=values.__getitem__, reverse=True):
        if values[i] < threshold:
            break
        if i not in blocked:
            selected.append(i)
            blocked.update(range(i-distance, i+distance+1))
    return sorted(selected)


def detect(scenes, masks, origin):
    """Return recording-clock positions and scores, or abstain on weak sound."""
    anchors = [(level, round((t/RATE+origin)*100)) for level, t in takeoffs(scenes)]
    anchors = [(level, j) for level, j in anchors if 8 <= j < len(masks)-25]
    report = dict(anchors=len(anchors))
    if len(anchors) < 12 or len({k for k, _ in anchors}) < 2:
        return [], dict(report, reason="too few isolated takeoffs")
    centers = [j for _, j in anchors]
    taps = list(kernel(masks, centers))
    if len({dt for dt, _, _ in taps}) < 8:
        return [], dict(report, reason="no recurring spectral pattern")
    strength = correlate(masks, taps)
    typical = median(max(strength[i-2:i+3]) for i in centers)
    floor = median(strength)
    if typical <= max(.01, 4*floor):
        return [], dict(report, reason="insufficient contrast")
    threshold = .60*typical
    peaks = maxima(strength, threshold)
    hits = sum(any(abs(i-j) <= 4 for j in peaks) for i in centers)
    report.update(hits=hits, threshold=round(threshold, 4), background=round(floor, 4))
    if hits < len(centers)*.75:
        return [], dict(report, reason="inconsistent takeoff sound")
    values = [[round((i/100-origin)*RATE, 5), round(strength[i]/typical, 4)] for i in peaks]
    return values, report


def measure(scenes, path, origin):
    """Decode only the current attempt. Soundless recordings can still be searched."""
    if len(list(takeoffs(scenes))) < 12:
        return dict(reason="too few isolated takeoffs")
    start = max(0, int(origin)-1)
    seconds = ceil(origin-start + scenes[-1]["points"][-1][1]/RATE) + 1
    try:
        # Silent footage is valid here. Record the abstention in metadata
        # instead of printing a fatal-looking decoder error to the user.
        masks = spectra(path=path, interval=(start, seconds), capture_errors=True)
    except CalledProcessError:
        return dict(reason="no decodable soundtrack")
    peaks, report = detect(scenes, masks, origin-start)
    total = 0
    for group in scenes:
        rows = group["points"]
        group["cues"] = [v for v in peaks if rows[0][1] <= v[0] <= rows[-1][1]]
        total += len(group["cues"])
    return dict(report, peaks=total)
