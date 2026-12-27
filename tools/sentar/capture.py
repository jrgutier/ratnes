"""Decode pictures without dropping or manufacturing frames, and index them for replay."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
from pathlib import Path
import struct
import subprocess
import zlib

from tools.video.pipe_client import FRAME_HEIGHT as HEIGHT, FRAME_WIDTH as WIDTH
from tools.video.presets import region_fps

RGB_SIZE = WIDTH * HEIGHT * 3
_PACKET = struct.Struct("<dI")  # relative seconds (negative for one sample per step), zlib byte count


def digest(path):
    result = hashlib.sha256()
    with open(path, "rb") as source:
        for chunk in iter(lambda: source.read(1 << 20), b""):
            result.update(chunk)
    return result.hexdigest()


def unpack_picture(data):
    decoder = zlib.decompressobj()
    try:
        rgb = decoder.decompress(data, RGB_SIZE + 1)
    except zlib.error as exc:
        raise ValueError("bad compressed RGB picture") from exc
    if not decoder.eof or decoder.unused_data or len(rgb) != RGB_SIZE:
        raise ValueError("bad compressed RGB picture")
    return rgb


class Capture:
    """Keep only an index and a few active pictures in memory, even for an entire run."""

    def __init__(self, file, preceding=False):
        self.file = file
        self.index = []
        self.origin = None
        self.signature = hashlib.sha256()
        self.preceding = preceding
        self.previous = None

    def read_previous(self, stream):
        """A left neighbor for timing. Keep it outside the measured sequence and clock."""
        self.previous = stream.read(RGB_SIZE)
        if len(self.previous) != RGB_SIZE:
            raise ValueError("missing picture before the timing interval")
        self.file.write(self.previous)

    def time(self, i):
        if self.origin is not None:
            return round(self.origin + self.index[i][0], 9)
        return None

    def identify(self, seconds, rgb):
        # Stable across different compression levels and independent of the
        # source container. This is the data actually presented to the solver.
        self.signature.update(struct.pack("<d", seconds))
        self.signature.update(rgb)

    def append(self, seconds, frame):
        if len(frame) != RGB_SIZE:
            raise ValueError("truncated RGB24 picture")
        self.identify(seconds, frame)
        data = zlib.compress(frame, 1)
        self.file.write(_PACKET.pack(seconds, len(data)))
        self.index.append((seconds, self.file.tell(), len(data)))
        self.file.write(data)

    def prefix_digest(self, count):
        """Bind a deliberately shortened replay to just the observations it used."""
        prefix = Capture(None)
        for index in range(count):
            prefix.identify(self.index[index][0], self.picture(index))
        return prefix.signature.hexdigest()

    def receive(self, stream):
        """The Mac has FFmpeg. The Linux builder only needs this stream."""
        if self.preceding:
            self.read_previous(stream)
        while True:
            header = stream.read(_PACKET.size)
            if not header:
                break
            if len(header) != _PACKET.size:
                raise ValueError("truncated capture header")
            seconds, size = _PACKET.unpack(header)
            if not math.isfinite(seconds) or size > 2 * RGB_SIZE:
                raise ValueError("invalid capture packet")
            data = stream.read(size)
            if len(data) != size:
                raise ValueError("truncated capture packet")
            self.identify(seconds, unpack_picture(data))
            self.index.append((seconds, self.file.tell(), size))
            self.file.write(data)

    def picture(self, index):
        _, pos, size = self.index[index]
        self.file.seek(pos)
        return unpack_picture(self.file.read(size))

    def timing(self, region):
        rate = float(region_fps(region))
        return [number if seconds < 0 else seconds * rate
                for number, (seconds, _, _) in enumerate(self.index)]

    def timeline(self, region, phase=0):
        """One group of observation indices per emulator frame. Empty groups are real gaps."""
        if not self.index:
            raise ValueError("no video frames in the selected range")
        groups = []
        for number, position in enumerate(self.timing(region)):
            at = math.floor(position + phase + 0.5)
            if at < len(groups) - 1 or at > len(groups) + 30:
                raise ValueError("backwards or widely separated timestamps, specify --fps")
            while len(groups) <= at:
                groups.append([])
            groups[at].append(number)
        return groups


def timestamps(path, skip, limit, relative=True):
    cmd = ["ffprobe", "-v", "error", "-select_streams", "v:0",
           "-show_entries", "frame=best_effort_timestamp_time", "-of", "json"]
    if limit:
        # read_intervals counts packets, including those needed for decoder reordering.
        cmd += ["-read_intervals", f"%+#{skip + limit + 64}"]
    result = subprocess.run(cmd + [path], stdout=subprocess.PIPE, check=True)
    rows = json.loads(result.stdout).get("frames", [])[skip:]
    if limit:
        rows = rows[:limit]
    try:
        pts = [float(row["best_effort_timestamp_time"]) for row in rows]
    except (ValueError, KeyError) as exc:
        raise ValueError("video lacks usable timestamps, specify --fps or --fps native") from exc
    return [t - pts[0] for t in pts] if relative else pts


def centered_crop(active, width, height, overscan):
    """Keep dark in-game borders when the opposite sides imply a centered screen."""
    x, y, w, h = active
    dx = min(x, width - x - w)
    dy = min(y, height - y - h)
    outer_w, outer_h = width - 2 * dx, height - 2 * dy
    # Limit this heuristic to small asymmetries. A capture in a corner or a
    # custom layout is better served by the active area or an explicit crop.
    if min(dx, dy) < 0 or outer_w - w > w / 8 or outer_h - h > h / 8:
        return active
    aspects = (4 / 3, WIDTH / (HEIGHT - 2 * overscan))
    if any(abs(w - h * ratio) <= 1 for ratio in aspects):
        return active
    for ratio in aspects:
        # Video padding may round the left edge down to an even coordinate.
        if abs(outer_w - outer_h * ratio) > 4:
            continue
        cw = max(outer_w, 2 * round(outer_h * ratio / 2))
        ch = max(outer_h, 2 * round(outer_w / ratio / 2))
        if cw > width or ch > height:
            continue
        left = (width - cw) // 4 * 2
        top = (height - ch) // 4 * 2
        if left <= x and top <= y and left + cw >= x + w and top + ch >= y + h:
            return left, top, cw, ch
    return active


def detect_crop(path, skip, limit, overscan=0):
    """Ask FFmpeg for the union of active areas in up to 300 selected pictures."""
    chain = f"trim=start_frame={skip},cropdetect=limit=28:round=2:reset=0:skip=0,showinfo=checksum=0"
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-i", path, "-map", "0:v:0",
           "-vf", chain, "-frames:v", str(min(limit or 300, 300)), "-f", "null", "-"]
    proc = subprocess.run(cmd, stderr=subprocess.PIPE, check=True)
    rectangles = re.findall(rb"crop=(\d+):(\d+):(\d+):(\d+)", proc.stderr)
    if not rectangles:
        raise ValueError("no active screen detected, set --crop X,Y,W,H manually")
    w, h, x, y = map(int, rectangles[-1])
    if min(w, h) < 16:
        raise ValueError("detected crop too small, set --crop X,Y,W,H manually")
    size = re.search(rb"showinfo[^\n]*\bs:(\d+)x(\d+)", proc.stderr)
    if size:
        return centered_crop((x, y, w, h), int(size[1]), int(size[2]), overscan)
    return x, y, w, h


def filters(options, preceding=False):
    chain = []
    if options.skip > preceding:
        chain.append(f"trim=start_frame={options.skip - preceding}")
    if options.crop:
        x, y, w, h = options.crop
        chain.append(f"crop={w}:{h}:{x}:{y}:exact=1")
    if options.corners:
        coords = ":".join(str(v) for v in options.corners)
        chain.append(f"perspective={coords}:sense=source:interpolation=cubic")
    height = HEIGHT - 2 * options.overscan
    sampling = getattr(options, "scale_filter", "area")
    chain += [f"scale={WIDTH}:{height}:flags={sampling}", "format=rgb24"]
    if options.overscan:
        chain.append(f"pad={WIDTH}:{HEIGHT}:0:{options.overscan}")
    return ",".join(chain)


def read_frames(capture, stream, options, pts):
    if options.raw:
        for _ in range(options.skip - capture.preceding):
            if len(stream.read(RGB_SIZE)) != RGB_SIZE:
                raise ValueError("raw input ended before --skip")
    if capture.preceding:
        capture.read_previous(stream)
    while options.frames is None or len(capture.index) < options.frames:
        data = stream.read(RGB_SIZE)
        if not data:
            break
        number = len(capture.index)
        if pts is not None:
            if number >= len(pts):
                raise ValueError("missing video timestamps, specify --fps")
            seconds = pts[number]
            if not math.isfinite(seconds) or seconds < 0:
                raise ValueError("invalid video timestamps, specify --fps")
        else:
            seconds = number / options.fps if options.fps else -1.0
        capture.append(seconds, data)
    if options.frames is not None and len(capture.index) != options.frames and not getattr(options, "up_to", False):
        raise ValueError(f"requested {options.frames} pictures, decoded {len(capture.index)}")
    if not capture.index:
        raise ValueError("no video frames in the selected range")


def decode(capture, options):
    if capture.preceding and not options.skip:
        raise ValueError("the first video picture has no predecessor")
    path = str(Path(options.video).resolve(strict=True))
    if not os.path.isfile(path):
        raise ValueError("video must be a regular file")
    if options.fps:
        capture.origin = options.skip / options.fps
    if options.raw:
        with open(path, "rb") as stream:
            read_frames(capture, stream, options, None)
        return
    if options.crop == "auto":
        options.crop = detect_crop(path, options.skip, options.frames, options.overscan)
    pts = None
    if options.fps is None:
        stamps = timestamps(path, options.skip, options.frames, relative=False)
        if stamps:
            capture.origin = stamps[0]
            pts = [t - stamps[0] for t in stamps]
        else:
            pts = []
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", path, "-map", "0:v:0",
           "-vf", filters(options, capture.preceding), "-fps_mode", "passthrough"]
    if options.frames:
        cmd += ["-frames:v", str(options.frames + capture.preceding)]
    cmd += ["-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
        try:
            read_frames(capture, proc.stdout, options, pts)
        except BaseException:
            proc.kill()
            raise
        if proc.wait():
            raise ValueError("FFmpeg could not decode the recording")
