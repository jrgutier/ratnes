"""Look for interrupted motion in the recording and in independent replay matches."""
from __future__ import annotations

from array import array
import csv
from dataclasses import dataclass
import gzip
import json
from math import isfinite
from pathlib import Path
from statistics import median
import subprocess
import sys

from tools.video.presets import region_fps
from .capture import digest, timestamps
from .smb_guide import check_camera

FPS = float(region_fps("ntsc"))
RADIUS = 120
STATS = ("mad", "changed", "large", "high", "peak")


@dataclass
class Source:
    video: Path
    size: tuple
    pts: list
    times: list
    period: float
    audio_start: float | None


@dataclass
class Reference:
    root: Path
    model: list
    cue: int
    sample: int
    count: int
    movie: str


def inspect(video, fps=None):
    cmd = ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height,start_time",
           "-of", "json", str(video)]
    streams = json.loads(subprocess.check_output(cmd))["streams"]
    main = next((s for s in streams if s["codec_type"] == "video"), None)
    if main is None:
        raise ValueError("no video stream")
    width, height = main["width"], main["height"]
    if not 0 < width*height <= 4096*2160:
        raise ValueError("continuity analysis supports inputs up to 4K")
    sound = next((s for s in streams if s["codec_type"] == "audio"), None)
    pts = timestamps(str(video), 0, None, relative=False)
    if len(pts) < 2 or not all(isfinite(v) for v in pts):
        raise ValueError("at least two timed pictures required")
    period = 1/fps if fps else median(b-a for a, b in zip(pts, pts[1:]))
    if not 0 < period < 10:
        raise ValueError("invalid picture cadence")
    times = [i/fps for i in range(len(pts))] if fps else [t-pts[0] for t in pts]
    if any(b < a for a, b in zip(times, times[1:])):
        raise ValueError("backwards presentation times, specify --fps for an index clock")
    start = float(sound.get("start_time", pts[0])) if sound else None
    return Source(video, (width, height), pts, times, period, start)


def rectangle(box, size):
    x, y, w, h = box
    if min(x, y) < 0 or min(w, h) < 1 or x+w > size[0] or y+h > size[1]:
        raise ValueError("panel outside recording")
    return x, y, w, h


def camera(root, size, screen):
    """Reuse fixed camera geometry alone. No registered or inferred times."""
    if screen is not None or size == (256, 240):
        box = rectangle(screen or (0, 0, *size), size)
        x, y, w, h = box
        return [[x+w/2, w/2, 0]+[0]*7, [y+h/2, 0, h/2]+[0]*7], box
    file = root / "camera.json"
    if not file.is_file():
        raise ValueError("use --screen X,Y,W,H or a route with camera.json")
    crt = json.loads(file.read_bytes())["crt"]
    check_camera(crt)
    x, y, right, bottom = crt["box"]
    return crt["model"], rectangle((x, y, right-x, bottom-y), size)


def reference(root, size, screen):
    try:
        model, box = camera(root, size, screen)
        report = json.loads((root / "report.json").read_bytes())
        cue = report["source"]["alignment"]["cue"]
        if not (root / "screens.idx.gz").is_file():
            raise ValueError("continuity needs a route generated with --auto --pictures")
        if report["movie_sha256"] != digest(root / "replay.rnm"):
            raise ValueError("route movie digest mismatch")
        with (root / "rows.csv").open(encoding="ascii") as stream:
            row = next(q for q in csv.DictReader(stream) if int(q["row"]) == cue)
        return Reference(root, model, cue, int(row["first_sample"]), report["rows"],
                         report["movie_sha256"]), box
    except (KeyError, TypeError, IndexError, StopIteration) as exc:
        raise ValueError("incomplete route, generate one with --auto --pictures") from exc


def capture(source, areas, model, scratch):
    """Compare all decoded YUV420p bytes. Keep panel motion and contrast samples."""
    config = json.dumps([*source.size, list(areas.values()), model], allow_nan=False)
    decode = ["ffmpeg", "-v", "error", "-nostdin", "-xerror", "-threads", "3", "-noautorotate",
              "-i", str(source.video), "-map", "0:v:0", "-an", "-fps_mode", "passthrough",
              "-threads", "1", "-pix_fmt", "yuv420p", "-f", "rawvideo", "pipe:1"]
    measure = ["node", str(Path(__file__).with_name("continuity.js")), config, str(scratch / "edges")]
    with subprocess.Popen(decode, stdout=subprocess.PIPE) as pipe:
        try:
            data = subprocess.check_output(measure, stdin=pipe.stdout)
        finally:
            pipe.stdout.close()
        if pipe.wait():
            raise ValueError("could not decode all recording pictures")
    rows = json.loads(data)
    if len(rows) != len(source.times):
        raise ValueError("decoded picture count differs from timestamp count")
    return rows


def observations(source, areas, data, origin):
    for i, (digest, repeat, *panels) in enumerate(data):
        dt = source.pts[i]-source.pts[i-1] if i else None
        unusual = i > 0 and not .5*source.period < dt < 1.5*source.period
        row = dict(picture=origin+i, seconds=round(source.times[i], 7), pts=source.pts[i],
                   dt_ms=round(dt*1000, 4) if i else None, pts_gap=int(unusual),
                   yuv_sha256=digest, repeat=int(repeat))
        for j, name in enumerate(areas):
            for k, key in enumerate(STATS):
                row[f"{name}_{key}"] = panels[j][k] if i else None
        yield row


def locate(quality, center, nominal):
    """Strong, temporally localized edge matches. Reject static and repetitive scenes."""
    radius = len(quality)//2
    best = max(quality)
    place = min((i for i, q in enumerate(quality) if q == best), key=lambda i: abs(i-radius))
    rival = max(max(quality[:max(0, place-5)], default=0), max(quality[place+6:], default=0))
    selected = center+place-radius
    gap = best-rival
    clear = best >= 4500 and gap >= 200 and 0 < place < 2*radius
    return dict(row=selected, nominal=round(nominal, 5), offset=round(selected-nominal, 5),
                overlap=best/10000, margin=gap/10000, clear=int(clear))


def contrast(source, ref, scratch, folder, rows):
    """Save every candidate score so a spike cannot be hidden by a clock penalty."""
    nominal = [ref.cue+t*FPS for t in source.times]
    centers = [round(t) for t in nominal]
    config = dict(screens=str(ref.root/"screens.idx.gz"), palette=str(ref.root/"palette.rgb"),
                  centers=centers, span=RADIUS, rows=ref.count)
    path = scratch / "config.json"
    path.write_text(json.dumps(config, allow_nan=False))
    cmd = ["node", str(Path(__file__).with_name("continuity_match.js")), str(path), str(scratch/"edges")]
    data = subprocess.check_output(cmd)
    width = RADIUS*2+1
    if len(data) != 2*width*len(rows):
        raise ValueError("missing comparison scores")
    with gzip.open(folder / "contrast.u16.gz", "xb") as file:
        file.write(data)
    scores = array("H")
    scores.frombytes(data)
    if sys.byteorder != "little":
        scores.byteswap()
    for i, row in enumerate(rows):
        mark = locate(scores[width*i:width*(i+1)], centers[i], nominal[i])
        row.update(mark)
        if i and mark["clear"] and rows[i-1]["clear"]:
            row["advance"] = mark["row"] - rows[i-1]["row"]
            expected = nominal[i]-nominal[i-1]
            row["excess"] = round(row["advance"]-expected, 5)
