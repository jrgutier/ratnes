"""A self-contained side-by-side review of event onsets and competing assignments."""
from __future__ import annotations

from .review import png


STYLE = """
*{box-sizing:border-box}
body{margin:0 auto;max-width:1130px;background:#f6f5f0;color:#16292c;padding:28px 4vw;
     font:16px/1.5 system-ui,-apple-system,sans-serif;font-variant-numeric:tabular-nums}
header,section{display:flex;gap:1rem;align-items:baseline;flex-wrap:wrap}
header{border-bottom:2px solid;margin-bottom:24px}
h1{font-size:1.7rem;letter-spacing:-.05em;margin:0 0 12px}
h2{font-size:1.25rem;margin:0}
h3,p{margin:.45em 0}
h3,small{font-size:.82rem;letter-spacing:.045em;text-transform:uppercase}
small{margin-left:auto}
article{margin-top:28px;border-top:1px solid #c3ccc4;padding-top:18px}
strong,b{color:#00695d}
section>div{flex:1 1 350px;min-width:0}
summary{cursor:pointer;color:#00695d;margin:8px 0}
summary:hover{text-decoration:underline}
.pair{display:grid;grid-template-columns:1fr 1fr;gap:6px}
figure{margin:0}
.screen{position:relative}
img{display:block;width:100%;image-rendering:pixelated}
i{position:absolute;border:2px solid #ffe05a;box-shadow:0 0 0 1px #132725;pointer-events:none}
figcaption,.note{font-size:.88rem;color:#465d60}
.warn{color:#933d11}
"""


def frame(capture, skip, number, box, shift, side):
    x, y, w, h = box
    image = png(capture.picture(number - skip))
    style = (f"left:{(x+shift[0])/2.56}%;top:{(y+shift[1])/2.4}%;"
             f"width:{w/2.56}%;height:{h/2.4}%")
    return (f'<figure><div class="screen"><img src="{image}" alt="{side} picture {number}">'
            f'<i style="{style}"></i></div><figcaption>{side} · {number:,}</figcaption></figure>')


def pair(label, capture, skip, row, box):
    shift = row.get("shift", [0, 0])
    title = label
    if row["seconds"] is not None:
        title += f' · {row["seconds"]:.6f} s'
    before = frame(capture, skip, row["video_frame"] - 1, box, shift, "Before")
    after = frame(capture, skip, row["video_frame"], box, shift, "Onset")
    note = ""
    if "change" in row:
        note = (f'<p class="note">Transition {row["change"]:.3f} · Score {row["score"]:.3f} · '
                f'Offset ({shift[0]}, {shift[1]})</p>')
    return f'<div><h3>{title}</h3><div class="pair">{before}{after}</div>{note}</div>'


def event(index, item, ref, other):
    box = item["box"]
    parts = [f'<article><h2>Mark {index}</h2><section>',
             pair("Reference", *ref, item["reference"], box)]
    if item["selected"]:
        parts.append(pair("Recording", *other, item["selected"], box))
    parts.append("</section>")
    alternatives = [v for v in item["alternatives"] if v != item["selected"]]
    if alternatives:
        parts.append(f'<details><summary>Inspect {len(alternatives)} other candidates '
                     f'({item["candidates"]} total)</summary><section>')
        for row in alternatives:
            parts.append(pair("Alternative", *other, row, box))
        parts.append("</section></details>")
    return "".join(parts) + "</article>"


def page(result, reference, capture):
    parts = ['<!doctype html><html lang="en"><meta charset="utf-8">'
             '<meta name="viewport" content="width=device-width,initial-scale=1">'
             f'<title>sentar · Timing review</title><style>{STYLE}</style>'
             '<body><header><h1><b>◀◀</b> sentar</h1>Timing review<small>Two recordings</small></header>']
    if result["status"] == "ambiguous":
        parts.append('<h2 class="warn">Several timings fit</h2><p>The best sequence is shown. '
                     f'The next best uses pictures {", ".join(map(str, result["runner_up"]))}.</p>')
    elif result["status"] == "no_match":
        parts.append('<h2 class="warn">No complete sequence found</h2>')
    else:
        parts.append('<h2>Matched in order</h2>')
    if "elapsed" in result:
        info = result["elapsed"]["recording"]
        if info["seconds"] is not None:
            lo, hi = info["range_seconds"]
            parts.append(f'<p>Recording time from first to last mark <strong>{info["seconds"]:.6f} s</strong>'
                         f' · Sampling range {lo:.6f}–{hi:.6f} s</p>')
    if "timing" in result:
        parts.append(f'<p>Replay clock <strong>{result["timing"]["elapsed"]}</strong></p>')
    parts.append('<p>Check the yellow rectangles. Each onset should be the first picture after the event. '
                 'The sampling range assumes the selected events are correct. Scores rank candidates.</p>')
    ref = reference, result["reference"]["settings"]["skip"]
    other = capture, result["recording"]["settings"]["skip"]
    for i, item in enumerate(result["marks"], 1):
        parts.append(event(i, item, ref, other))
    return "".join(parts) + "</body></html>"
