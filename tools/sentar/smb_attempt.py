"""Bounded first-attempt selection for fixed-screen SMB uploads with a lead-in.

A sky change only proposes an opening. The actual camera fit and repeated
1-1 HUD observations must agree. The last stable pose is an estimate for
the picture interval. Only a successful search can establish an axe state.
"""
from __future__ import annotations

from copy import copy
from pathlib import Path
from statistics import median
import subprocess
import tempfile

from .capture import timestamps
from .smb_guide import number


def rises(areas):
    """First stable pictures after the sky appears. Skip solid colour flashes."""
    previous = -20
    for i in range(len(areas)-7):
        sample = areas[i:i+8]
        middle = median(sample)
        if i-previous < 20 or middle < .18*64*48:
            continue
        if min(sample) < .91*middle or max(sample) > 1.09*middle:
            continue
        if i and sum(v < .66*middle for v in areas[max(0, i-10):i]) < min(i, 3):
            continue
        previous = i
        yield i


def propose(video):
    path = Path(video).resolve(strict=True)
    if not path.is_file():
        raise ValueError("attempt selection requires a regular file")
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(path),
           "-map", "0:v:0", "-vf", "scale=64:48:flags=area,format=rgb24",
           "-frames:v", "1800", "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1"]
    raw = subprocess.check_output(cmd)
    size = 64*48*3
    if len(raw) % size:
        raise ValueError("partial preview frame")
    areas = []
    for start in range(0, len(raw), size):
        rgb = raw[start:start+size]
        areas.append(sum(b > 82 and b+18 >= g and b > r+24
                         for r, g, b in zip(rgb[::3], rgb[1::3], rgb[2::3])))
    return list(rises(areas))[:8]


def probe(options, bank, camera, count):
    from .smb_screen import observe
    if count <= 0:
        raise ValueError("no timestamped video for attempt selection")
    opts = copy(options)
    opts.frames = count
    guide = dict(origin=opts.skip, crt=camera["crt"])
    with tempfile.TemporaryDirectory() as temp:
        sink, rows = observe(opts, guide, bank, temp)
    for t, row in zip(sink.index, rows):
        row["seconds"] = t
    return rows


def opening(options, bank):
    return check_openings(options, bank, propose(options.video))


def check_openings(options, bank, indices):
    from .smb_screen import first_frame, locate
    tried = []
    for i in indices:
        count = 8
        if getattr(options, "frames", None) is not None:
            count = min(count, options.skip+options.frames-i)
            if count < 2:
                break
        tried.append(i)
        opts = copy(options)
        opts.skip = i
        probe_bank = dict(bank)
        try:
            camera = locate(probe_bank, *first_frame(opts), quiet=True)
        except subprocess.CalledProcessError:
            continue
        rows = probe(opts, probe_bank, camera, count)
        hits = sum(number(r["hud"]["w"]) == 11 and number(r["hud"]["t"]) == 400 for r in rows)
        if hits >= 2:
            return i, camera, dict(first=i, tried=tried, opening_hits=hits)
    raise ValueError("could not find a 1-1 opening with 400. Use --skip and --frames")


def clip_camera(options, bank):
    """A clipped upload can start on the last black picture of a fade.

    Keep the entire requested interval, including the fade. Only the
    calibration picture can change. Require repeated 1-1 timer readings
    before accepting a later camera fit.
    """
    from .smb_screen import first_frame, locate
    initial = first_frame(options)
    try:
        return locate(dict(bank), *initial, quiet=True)
    except subprocess.CalledProcessError:
        indices = range(options.skip+1, options.skip+8)
        _, camera, evidence = check_openings(options, bank, indices)
        return dict(camera, calibration=evidence)


def ending(scene):
    """Look for the held pose after a countdown stops, before the victory walk."""
    readings, rows = scene["events"]["timer"], scene["points"]
    steps = [b[0]-a[0] for a, b in zip(readings, readings[1:]) if a[1]-b[1] == 1]
    if scene["level"] != 84 or len(steps) < 5 or not readings[-1][1]:
        raise ValueError("could not measure the final countdown")
    index, remaining = readings[-1]
    unit = median(steps[-12:])
    if rows[-1][0]-index >= 2*unit:
        for n, p in enumerate(rows):
            if not index <= p[0] <= index+unit+2:
                continue
            span = rows[n:n+6]
            if (len(span) == 6 and 150 <= p[2] <= 236 and 24 <= p[3] <= 197
                    and rows[-1][4]-p[4] >= 48
                    and all(q[7] == remaining and q[8] >= 650 and q[4] == p[4]
                            and abs(q[2]-p[2]) <= 2 and abs(q[3]-p[3]) <= 2 for q in span)):
                return dict(last=p[0], final_reading=index, remaining=remaining, held=len(span))
    raise ValueError("no clear held pose in 8-4. Select the clip with --skip and --frames")


def find(options, bank):
    from .smb_auto import ORDER
    from .smb_scenes import intervals, survey
    opts = copy(options)
    opts.skip, camera, selection = opening(opts, bank)
    params = dict(bank)
    params.pop("opening")
    times = timestamps(str(Path(opts.video).resolve()), opts.skip, 30000)
    count = sum(t < 480 for t in times)
    rows = probe(opts, params, camera, count)
    spans = intervals(rows)
    if len(spans) < len(ORDER):
        raise ValueError("no complete two-warp attempt after the first 1-1")
    scenes = survey(rows[:spans[len(ORDER)-1][1]+1])
    if tuple(g["level"] for g in scenes) != ORDER:
        raise ValueError("first opening did not lead to a two-warp run. Use --skip and --frames")
    selection.update(ending(scenes[-1]), previewed=count)
    return camera, selection
