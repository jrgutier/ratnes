"""Measure relative delays between sounds near the ends of pipe scenes.

The entry effect can be mixed with music, filtered or absent. Use the
time difference between two occurrences, without assuming a fixed audio
latency or knowing what an isolated pipe should sound like.
"""
from __future__ import annotations

import json
from math import ceil
from pathlib import Path
from statistics import median
import subprocess

from .smb_cues import RATE
from .smb_strokes import HZ, pcm16


def intervals(pcm, centers):
    script = Path(__file__).with_suffix(".js")
    raw = subprocess.check_output(["node", str(script), json.dumps(centers)], input=pcm)
    for i, j, votes in json.loads(raw):
        center = median(t for t, _ in votes)
        good = [(t, s) for t, s in votes if abs(t-center) <= 20]
        if len(good) < 2 or 2*len(good) <= len(votes):
            continue
        dt = median(t for t, _ in good)/HZ
        yield i, j, dt, round(min(1., median(s for _, s in good)), 5)


def measure(scenes, path, origin):
    # A coarse landmark in the video, never a required transition time.
    # Some horizontal pipes have a much longer outgoing animation. Those
    # sounds will usually fall outside this search and get no vote.
    near = [(i, s["points"][-1][1]/RATE-.75) for i, s in enumerate(scenes[:-1])
            if s["events"]["timer"] and s["events"]["timer"][-1][1] > 0]
    if not 5 <= len(near) <= 16:
        return dict(reason="too few or too many candidate transitions")
    start = max(0, int(origin)-1)
    span = ceil(origin-start+near[-1][1]+1)
    if not 0 < span <= 900:
        return dict(reason="outside waveform search limits")
    try:
        pcm = pcm16(path, start, span)
    except subprocess.CalledProcessError:
        return dict(reason="no decodable soundtrack")
    centers = [round((origin-start+t)*HZ) for _, t in near]
    links = list(intervals(pcm, centers))
    if len(links) < 4:
        return dict(reason="insufficient reciprocal matches", pairs=len(links))
    for i, j, dt, strength in links:
        scene = scenes[near[i][0]]
        delay = [near[j][0], round(dt*RATE, 6), strength]
        scene.setdefault("pipe_delays", []).append(delay)
    return dict(transitions=len(near), pairs=len(links))
