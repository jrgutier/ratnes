"""Separate transient picture holds from sustained timing changes.

All shifts have the same sign convention. Positive means the action in the
recording moved forward relative to the replay clock. No test of intent.
"""
from __future__ import annotations

from bisect import bisect_left
from statistics import median

from .continuity_sound import window
from .continuity_video import FPS


def visual(rows, times, first, last):
    selected = rows[bisect_left(times, first):bisect_left(times, last)]
    good = [r for r in selected if r["clear"]]
    offsets = [r["offset"] for r in good]
    if not offsets:
        return dict(clear=False, count=0)
    position = median(offsets)
    spread = median(abs(v-position) for v in offsets)
    coverage = (good[-1]["seconds"]-good[0]["seconds"])/(last-first)
    distinct = len({r["row"] for r in good})
    clear = distinct >= 5 and coverage >= .35 and spread <= 2 and len(good) >= .2*len(selected)
    return dict(clear=clear, count=len(good), distinct=distinct, offset=round(position, 4),
                mad=round(spread, 4), coverage=round(coverage, 3))


def change(a, b, key, scale=1):
    if a and b and a["clear"] and b["clear"]:
        return round(scale*(b[key]-a[key]), 4)
    return None


def contrast(rows, times, audio, t, width, gap):
    v0 = visual(rows, times, t-width-gap, t-gap)
    v1 = visual(rows, times, t+gap, t+width+gap)
    a0 = window(audio, t-width-gap, t-gap)
    a1 = window(audio, t+gap, t+width+gap)
    return dict(video=change(v0, v1, "offset"), audio=change(a0, a1, "lag_ms", -1),
                image_before=v0, image_after=v1, audio_before=a0, audio_after=a1)


def step(near, far, threshold, tolerance):
    """Require support from both time scales and consistent direction."""
    return (near is not None and far is not None and min(abs(near), abs(far)) >= threshold
            and near*far > 0 and abs(near-far) <= tolerance)


def classify(near, far):
    visual_step = step(near["video"], far["video"], 3.5, 2.)
    audio_step = step(near["audio"], far["audio"], 60, 40)
    if visual_step and audio_step:
        same = near["video"]*near["audio"] > 0
        if same and abs(near["video"]*1000/FPS - near["audio"]) <= 45:
            return "both"
        return "different"
    if visual_step:
        return "picture"
    if audio_step:
        return "sound"
    return ""


def checks(rows, times, audio):
    """Test boundaries about every 0.2 s. Near and far windows are nested."""
    next_time = 2.
    for r, t in zip(rows, times):
        if t < next_time or t+2 > times[-1]:
            continue
        next_time = max(next_time+.2, t+.1)
        near = contrast(rows, times, audio, t, 2, .1)
        far = contrast(rows, times, audio, t, 5, .25)
        yield dict(picture=r["picture"], seconds=r["seconds"], near=near, far=far,
                   signal=classify(near, far))


def events(rows, times, audio):
    """Report jumps only where the two adjacent edge matches are localized."""
    for i, row in enumerate(rows):
        if abs(row.get("excess", 0)) < 3.5:
            continue
        t = times[i]
        prior = rows[bisect_left(times, t-.21):i]
        holds = [q["picture"] for q in prior if q.get("advance") == 0]
        local = contrast(rows, times, audio, t, .7, .22)
        broad = contrast(rows, times, audio, t, 2, 0.)
        resumed = local["video"] is not None and abs(local["video"]) <= 2.5
        yield dict(picture=row["picture"], seconds=row["seconds"], advance=row["advance"],
                   excess=row["excess"], held=holds, local=local, context=broad,
                   catch_up=bool(resumed and row["excess"] > 0 and holds))


def streaks(rows):
    """Preserve all runs of adjacent identical decoded pictures."""
    index = 1
    while index < len(rows):
        first = index-1
        while index < len(rows) and rows[index]["repeat"]:
            index += 1
        if index != first+1:
            yield dict(first=rows[first]["picture"], last=rows[index-1]["picture"],
                       repeats=index-first-1)
        index += 1


def timed(rows, times, audio):
    jumps = list(events(rows, times, audio))
    scan = list(checks(rows, times, audio))
    flags = [row for row in scan if row["signal"]]
    coverage = dict(total=len(scan), shifts=len(flags))
    for name in ("video", "audio"):
        values = [r["near"][name] for r in scan if r["near"][name] is not None
                  and r["far"][name] is not None]
        coverage[name] = len(values)
    coverage["joint"] = sum(all(r[k][f] is not None for k in ("near", "far")
                                for f in ("video", "audio")) for r in scan)
    return scan, dict(coverage=coverage, events=jumps, shifts=flags,
                      clear=sum(r["clear"] for r in rows),
                      paired=sum("advance" in r for r in rows),
                      holds=sum(r.get("advance") == 0 for r in rows),
                      catch_ups=sum(e["catch_up"] for e in jumps))
