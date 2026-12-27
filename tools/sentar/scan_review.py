"""A bounded, self-contained HTML review of a reference scan."""
from __future__ import annotations

import json
from pathlib import Path

from .review import panels


def sample_rows(rows, spans):
    """Include boundaries plus local highs and lows. Keep the page small for long movies."""
    selected = set()
    for span in sorted(spans, key=lambda s: -s["pictures"])[:6]:
        selected.add(span["video_start"])
        selected.add(span["video_end"])
    width = (len(rows) + 7) // 8
    for i in range(0, len(rows), width):
        moving = [r for r in rows[i:i + width] if r["motion_score"] is not None]
        if moving:
            selected.add(max(moving, key=lambda r: r["motion_score"])["video_frame"])
            selected.add(max(moving, key=lambda r: r["mae"])["video_frame"])
    if not selected:
        selected.update(r["video_frame"] for r in rows if r["movie_frame"] is not None)
    return sorted(selected)[:28]


def page(report, view, capture, reference):
    rows, spans = report["pictures"], report["segments"]
    start = rows[0]["video_frame"]
    samples = []
    for frame in sample_rows(rows, spans):
        row = rows[frame - start]
        images = panels(view, capture.picture(frame - start), reference.picture(row["movie_frame"]),
                        report["shift"])
        samples.append(dict(row=row, images=images))
    model = dict(first=start, count=len(rows), segments=spans, samples=samples,
                 reference=report["reference"]["tas_sha256"], settings=report["settings"])
    template = Path(__file__).with_name("scan.html").read_text(encoding="utf-8")
    return template.replace("__MODEL__", json.dumps(model, allow_nan=False).replace("<", "\\u003c"))
