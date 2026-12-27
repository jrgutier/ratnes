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


def png(rgb, width=WIDTH, height=HEIGHT):
    """Unfiltered RGB8 PNG for embedding. No imaging library required."""
    if len(rgb) != width * height * 3 or not (0 < width <= WIDTH and 0 < height <= HEIGHT):
        raise ValueError("invalid review image dimensions")
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    stride = width * 3
    rows = b"".join(b"\0" + rgb[i:i + stride] for i in range(0, len(rgb), stride))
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


def highlights(report, options, solution, groups):
    """Keep timing marks and up to 24 audited rows. Use actual alignment, including gaps."""
    total = report["picture_count"]
    selected = [n - options.skip for n in (options.time or ())]
    if selected and selected[-1] >= total:
        selected = []
    selected.extend(i - options.skip for i in report.get("menu_audit", {}).get("review_pictures", ()))
    selected.extend(event["video_frame"] - options.skip for event in report["search"].get("clock_edits", ())[:12])
    selected.extend(event["video_frame"] - options.skip for event in report["search"].get("costliest", ())
                    if event["resolved"])
    directions = report.get("direction_audit", {})
    rows = [e["movie_frame"] for e in directions.get("edits", ())]
    rows.extend(report["start_frame"] + i for i, (previous, pad) in
                enumerate(zip(getattr(options, "seed", ()), solution.pads)) if previous != pad)
    rows.extend(directions.get("source_rows", ()))
    edges = report.get("edge_audit", {}).get("events", ())
    rows.extend(e["movie_frame"] for e in edges if len(e["sampled_matches"]) > 1)
    rows.extend(e["movie_frame"] for e in edges)
    if solution.directions is not None:
        from .search import opposing
        rows.extend(report["start_frame"] + i for i, p in enumerate(solution.possible) if all(map(opposing, p)))
    if rows:
        at = {}
        for step, group in zip(solution.alignment, groups):
            if group:
                at.setdefault(report["start_frame"] + step, group[0])
        selected.extend(list(dict.fromkeys(at[i] for i in rows if i in at))[:24])
    return selected


class Gallery:
    """Retain local error peaks, plus marked events and their preceding pictures."""

    def __init__(self, total, marks=()):
        self.total = total
        self.samples = [None] * min(total, 16)
        self.luma = [None] * len(self.samples)
        self.lines = None
        self.marked = {j: None for i in marks for j in (i - 1, i) if 0 <= j < total}
        self.line_samples = 0

    def consider(self, index, video, metrics):
        slot = index * len(self.samples) // self.total
        peak = metrics["worst_tile_mae"]
        current = self.samples[slot]
        if current is None or peak > current[0]:
            self.samples[slot] = peak, index, video, metrics["shift"]
        luma = metrics.get("worst_luma_mae")
        if luma is not None and (self.luma[slot] is None or luma > self.luma[slot][0]):
            self.luma[slot] = luma, index, video, metrics["shift"]
        lines = len(metrics.get("over_limit_lines", ()))
        if lines and (self.lines is None or lines > self.lines[0]):
            self.lines = lines, index, video, metrics["shift"]
        if self.line_samples < 12 and metrics.get("over_limit_lines"):
            self.line_samples += 1
            self.marked[index] = peak, index, video, metrics["shift"]
        elif index in self.marked:
            self.marked[index] = peak, index, video, metrics["shift"]

    def encode(self, matcher, capture):
        data = []
        selected = {p[1]: p for p in self.samples}
        selected.update((p[1], p) for p in self.luma if p is not None)
        if self.lines:
            selected[self.lines[1]] = self.lines
        selected.update(self.marked)
        for _, index, video, shift in sorted(selected.values(), key=lambda p: p[1]):
            images = panels(matcher.view, capture.picture(index), matcher.renderer.rgb(video), shift)
            data.append((index, images))
            if index in getattr(matcher, "menu_misses", {}):
                press, row, wrong = matcher.menu_misses[index]
                rendered, observed = matcher.renderer.rgb(wrong), capture.picture(index)
                alt = panels(matcher.view, observed, rendered, shift)
                metrics = matcher.view.metrics(rendered, observed, shift)
                data.append((dict(index=index, press=press, row=row, metrics=metrics), alt[1:]))
        if matcher.rejected:
            index, video = matcher.rejected
            data.append((None, panels(matcher.view, capture.picture(index), matcher.renderer.rgb(video), (0, 0))))
        return data


def illustrations(report, gallery):
    samples = []
    rejected = None
    for index, images in gallery:
        if isinstance(index, dict):
            if samples[-1]["picture"] != report["pictures"][index["index"]]:
                raise ValueError("menu comparison does not follow its original picture")
            samples[-1]["alternate"] = dict(index, images=images)
            continue
        if index is None:
            rejected = dict(report["search"]["rejected"], images=images)
            continue
        picture = report["pictures"][index]
        row = report["inputs"][picture["movie_frame"] - report["start_frame"]]
        samples.append(dict(picture=picture, row=row, images=images))
    return samples, rejected


def page(report, gallery):
    samples, rejected = illustrations(report, gallery)
    fields = ("summary", "picture_count", "mode", "region", "history_scope", "movie_sha256")
    model = {key: report[key] for key in fields}
    if "timing" in report:
        model["timing"] = report["timing"]
    if "cue_audit" in report:
        model.update(cue_audit=report["cue_audit"], cue_patches=report["cue_patches"])
    if "clock_audit" in report:
        model["clock_audit"] = {k: v for k, v in report["clock_audit"].items() if k != "alternatives"}
    if "edge_audit" in report:
        model["edges"] = report["edge_audit"]
    if "direction_audit" in report:
        model["directions"] = report["direction_audit"]
    if "counter_start" in report:
        model["counter_start"] = report["counter_start"]
    if "resumed" in report["search"]:
        model["overlap"] = {key: report["search"][key] for key in ("resumed", "revised")}
    if report["search"].get("clock_edits"):
        model["clock_edits"] = report["search"]["clock_edits"]
    if report["search"].get("costliest"):
        model["costliest"] = report["search"]["costliest"]
    if "mapping" in report:
        model["mapping"] = report["mapping"]
    if "menu_fit" in report:
        model["menu_fit"] = report["menu_fit"]
    if "menu_audit" in report:
        model["menu_audit"] = {k: v for k, v in report["menu_audit"].items() if k != "attempts"}
    if "holds" in report:
        model["holds"] = report["holds"]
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
    elif report["settings"].get("track") is not None:
        model["tile_limit"] = report["settings"]["track"]
    if report["status"] == "partial":
        model["requested"] = report["requested_pictures"]
        if rejected:
            model["rejected"] = rejected
    if "constraints" in report:
        model.update(constraints=report["constraints"], tolerance=report["settings"]["exhaustive"],
                     outliers=report["settings"]["outliers"], pad_count=len(report["pads"]))
    observations = [[] for _ in report["inputs"]]
    for picture in report["pictures"]:
        observations[picture["movie_frame"] - report["start_frame"]].append(picture["video_frame"])
    model.update(samples=samples, first=report["pictures"][0]["video_frame"],
                 input_count=len(report["inputs"]), inputs=report["inputs"], observations=observations,
                 extra_samples=len(samples) > 16)
    template = Path(__file__).with_name("review.html").read_text(encoding="utf-8")
    return template.replace("__MODEL__", json.dumps(model, allow_nan=False).replace("<", "\\u003c"))
