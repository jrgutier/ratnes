"""Estimate local soundtrack shifts without using the fitted picture clock."""
from __future__ import annotations

from array import array
from dataclasses import dataclass
from statistics import median

from .smb_audio import fit, spectra, warp
from .vision import population


@dataclass
class Audio:
    settings: dict
    sums: list
    hop: int


def curves(source, replay, delta, radius=120, hop=5):
    """Cumulative peak agreement per lag. The underlying grid is 10 ms."""
    left = [population(v) for v in source]
    right = [population(v) for v in replay]
    result = []
    for shift in range(-radius, radius+1):
        offset = shift + delta
        values = array("d", [0.])
        total = 0.
        for i in range(0, len(source)-hop+1, hop):
            for j in range(i, i+hop):
                k = j+offset
                if 0 <= k < len(replay) and source[j] and replay[k]:
                    total += 2*population(source[j] & replay[k])/max(8, left[j]+right[k])
            values.append(total)
        result.append(values)
    return result


def soundtrack(video, replay, start, duration, cue_sample):
    """Use nominal time only. Both files must start at their first audio samples."""
    actual = spectra(path=video)
    first = round(100*start)
    if first < 0:
        actual = [0]*min(-first, round(100*duration)) + actual
        first = 0
    source = actual[first:first+round(100*duration)]
    reference = spectra(path=replay)
    delta = round(cue_sample/480)
    info = fit(source, reference, [(i, i+delta) for i in range(len(source))])
    if not info or info["overlap"] < .15:
        return Audio(dict(status="no reliable soundtrack match", estimate=info), [], 5)
    info.update(status="estimated", radius_ms=1200, step_ms=10)
    matched = [warp(v, info["pitch"]) for v in reference]
    return Audio(info, curves(source, matched, delta), 5)


def window(audio, start, stop):
    """Positive lag means *recorded* sound arrives later than replay sound."""
    if not audio.sums:
        return None
    lo = max(0, round(start*100/audio.hop))
    hi = min(len(audio.sums[0])-1, round(stop*100/audio.hop))
    if hi-lo < 50/audio.hop:
        return None
    width = (hi-lo)*audio.hop
    scores = [(row[hi]-row[lo])/width for row in audio.sums]
    center = len(scores)//2
    j = max(range(len(scores)), key=lambda q: (scores[q], -abs(q-center)))
    other = max(value for k, value in enumerate(scores) if abs(j-k) >= 6)
    gap = scores[j]-other
    # A music loop or silence can produce many distant ties.
    clear = scores[j] >= .15 and gap >= .03 and 0 < j < len(scores)-1
    return dict(lag_ms=(center-j)*10, overlap=round(scores[j], 4),
                margin=round(gap, 4), median=round(median(scores), 4), clear=clear)
