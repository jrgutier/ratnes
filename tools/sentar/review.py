"""A bounded set of frame comparisons for an offline human review."""
from __future__ import annotations

import base64
import json
from pathlib import Path
import struct
import zlib

from .capture import WIDTH, HEIGHT, RGB_SIZE


def chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))


def png(rgb):
    """Fixed-size, unfiltered RGB8 PNG for embedding. No imaging library required."""
    header = struct.pack(">IIBBBBB", WIDTH, HEIGHT, 8, 2, 0, 0, 0)
    stride = WIDTH * 3
    rows = b"".join(b"\0" + rgb[i:i + stride] for i in range(0, RGB_SIZE, stride))
    data = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))
    return "data:image/png;base64," + base64.b64encode(data).decode("ascii")


def panels(view, captured, rendered, shift):
    actual = bytearray(rendered)
    observed = bytearray(captured)
    heat = bytearray(RGB_SIZE)
    offset = (shift[0] + WIDTH * shift[1]) * 3
    for pixel, visible in enumerate(view.mask):
        i = pixel * 3
        if not visible:
            observed[i:i + 3] = actual[i:i + 3] = heat[i:i + 3] = b"\x35\x3b\x45"
            continue
        start = i + offset
        observed[i:i + 3] = captured[start:start + 3]
        diff = max(abs(actual[j] - observed[j]) for j in range(i, i + 3))
        heat[i:i + 3] = bytes((min(255, diff * 4), min(255, diff * 2), diff // 2))
    return [png(rgb) for rgb in (observed, actual, heat)]


class Gallery:
    """Retain local error peaks, plus marked events and their preceding pictures."""

    def __init__(self, total, marks=()):
        self.total = total
        self.samples = [None] * min(total, 16)
        self.marked = {j: None for i in marks for j in (i - 1, i) if 0 <= j < total}

    def consider(self, index, video, metrics):
        slot = index * len(self.samples) // self.total
        peak = metrics["worst_tile_mae"]
        current = self.samples[slot]
        if current is None or peak > current[0]:
            self.samples[slot] = peak, index, video, metrics["shift"]
        if index in self.marked:
            self.marked[index] = peak, index, video, metrics["shift"]

    def encode(self, matcher, capture):
        data = []
        selected = {p[1]: p for p in self.samples}
        selected.update(self.marked)
        for _, index, video, shift in sorted(selected.values(), key=lambda p: p[1]):
            images = panels(matcher.view, capture.picture(index), matcher.renderer.rgb(video), shift)
            data.append((index, images))
        return data


def page(report, gallery):
    samples = []
    for index, images in gallery:
        picture = report["pictures"][index]
        row = report["inputs"][picture["movie_frame"] - report["start_frame"]]
        samples.append(dict(picture=picture, row=row, images=images))
    fields = ("summary", "picture_count", "mode", "region", "history_scope", "movie_sha256")
    model = {key: report[key] for key in fields}
    if "timing" in report:
        model["timing"] = report["timing"]
    if "edge_audit" in report:
        model["edges"] = report["edge_audit"]
    if "counter_start" in report:
        model["counter_start"] = report["counter_start"]
    if "synchronization" in report:
        sync = report["synchronization"]
        model.update(anchor=sync["anchor_movie_frame"], start=sync["alternatives"][0])
    if "display_check" in report:
        model["check"] = report["display_check"]
    if "display" in report:
        model["display"] = {key: report["display"][key] for key in ("observed", "gaps", "conflicts")}
        if "counter_fit" in report["display"]:
            model["display"]["changed"] = report["display"]["counter_fit"]["changed"]
    model["metric"] = report["settings"].get("metric", "rgb")
    if report["mode"] in ("backtrack", "track"):
        model["tile_limit"] = report["settings"][report["mode"]]
    if report["status"] == "partial":
        model["requested"] = report["requested_pictures"]
    if "constraints" in report:
        model.update(constraints=report["constraints"], tolerance=report["settings"]["exhaustive"],
                     outliers=report["settings"]["outliers"], pad_count=len(report["pads"]))
    observations = [[] for _ in report["inputs"]]
    for picture in report["pictures"]:
        observations[picture["movie_frame"] - report["start_frame"]].append(picture["video_frame"])
    model.update(samples=samples, first=report["pictures"][0]["video_frame"],
                 input_count=len(report["inputs"]), inputs=report["inputs"], observations=observations)
    template = Path(__file__).with_name("review.html").read_text(encoding="utf-8")
    return template.replace("__MODEL__", json.dumps(model, allow_nan=False).replace("<", "\\u003c"))
