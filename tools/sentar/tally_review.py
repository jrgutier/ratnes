"""A local contact sheet of endpoint states and successive counter readings."""
from __future__ import annotations

from html import escape
from pathlib import Path

from .review import png
from .tally import describe, extract


def scene(report, capture, index, phase):
    frame = report["first"] + index
    boxes, tally = report["layout"], report["endpoints"]
    regions = []
    occupied = 0
    for n, (rect, item) in enumerate(zip(boxes["sites"], tally[phase]), 1):
        x, y, w, h = rect
        state = item["state"]
        occupied += state == "occupied"
        regions.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" class="{state}">'
                       f'<title>Site {n} · {state}</title></rect>')
    for name, box in [("guard", boxes["guard"]), *(("counter", b) for b in boxes["counters"])]:
        x, y, w, h = box
        regions.append(f'<rect class="{name}" x="{x}" y="{y}" width="{w}" height="{h}"/>')
    return (f'<figure><figcaption>{phase.capitalize()} · {occupied} occupied · sample {frame}</figcaption>'
            f'<div class="screen"><img src="{png(capture.picture(index))}" alt="Video picture {frame}">'
            f'<svg viewBox="0 0 256 240">{"".join(regions)}</svg></div></figure>')


def reading(rgb, boxes):
    images = []
    for i, box in enumerate(boxes, 1):
        w, h = box[2:]
        data = png(extract(rgb, box), w, h)
        images.append(f'<img alt="Counter {i}" width="{w * 3}" src="{data}">')
    return '<td class="digits">' + "".join(images) + "</td>"


def row(event, start, capture, boxes):
    frame = event["video_frame"]
    index = frame - start
    status = "All" if event["passes"][2] else "Some"
    at = "" if event["seconds"] is None else f' · {event["seconds"]:.3f} s'
    count = " / ".join(map(str, event["counts"][1]))
    return (f'<tr><th scope="row">{frame}{at}</th>'
            + reading(capture.picture(index - 1), boxes)
            + reading(capture.picture(index), boxes)
            + f'<td>{count}</td><td>{status}</td></tr>')


def page(report, capture):
    template = Path(__file__).with_name("tally.html").read_text(encoding="utf-8")
    mid = report["endpoints"]["window"] // 2
    selected = report["events"][:64]
    boxes = report["layout"]["counters"]
    events = "".join(row(event, report["first"], capture, boxes) for event in selected)
    return (template.replace("@result@", escape(describe(report)))
            .replace("@scope@", escape(report["scope"])).replace("@window@", str(report["endpoints"]["window"]))
            .replace("@first@", scene(report, capture, mid, "start"))
            .replace("@last@", scene(report, capture, len(capture.index) - 1 - mid, "end"))
            .replace("@count@", f'{len(selected)} of {len(report["events"])}').replace("@rows@", events)
            .replace("@source@", report["video_sha256"]))
