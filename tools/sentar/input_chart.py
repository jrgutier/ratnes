"""Draw the input comparison using only measurements, with no game images."""
from __future__ import annotations

from xml.sax.saxutils import escape


def label(x, y, text, size=16, color="#193637", anchor="start", weight=500):
    return (f'<text x="{x:.1f}" y="{y}" fill="{color}" font-size="{size}" text-anchor="{anchor}" '
            f'font-weight="{weight}">{escape(text)}</text>')


def path(d, color, width=1.6):
    return f'<path stroke="{color}" stroke-width="{width}" d="{" ".join(d)}"/>' if d else ""


def ticks(edges, y, scale):
    """Keep first-only and second-only edges on separate sides of the axis."""
    a, b = set(edges["reference"]), set(edges["other"])
    shared = [f"M{scale(i):.2f} {y-12}v24" for i in sorted(a & b)]
    first = [f"M{scale(i):.2f} {y-19}v17" for i in sorted(a - b)]
    second = [f"M{scale(i):.2f} {y+2}v17" for i in sorted(b - a)]
    return [path(shared, "#076f66"), path(first, "#ab460d", 3), path(second, "#6c44a4", 3)]


def plot(result, button):
    edges = result["buttons"][button]
    start, n = result["first"], result["pictures"]

    def scale(frame):
        return 235 + (frame - start + 0.5) * 825 / n

    for i in sorted({round((n-1) * j / 5) + start for j in range(6)}):
        x = scale(i)
        yield path([f"M{x:.1f} 116V341"], "#cfdbd4", 1)
        yield label(x, 368, f"{i:,}", 15, "#445c59", "middle")
    for key, y in (("press", 144), ("release", 213)):
        edge = edges[key]
        yield label(30, y-2, f"{button} {key}", 20, weight=700)
        yield label(30, y+19, f"{edge['exact']:,} in common", color="#445c59")
        yield path([f"M235 {y}H1060"], "#dce5df")
        yield from ticks(edge, y, scale)
    yield label(30, 289, "Whole pad", 20, weight=700)
    yield label(30, 312, f"{result['equal'] / n:.1%} agreement", color="#445c59")
    for span in result["intervals"]:
        x = scale(span["first"]-0.5) + 1
        width = 825 * span["count"] / n - 2
        height = 70 * span["equal"] / span["count"]
        yield f'<rect x="{x:.2f}" y="267" width="{width:.2f}" height="70" fill="#dce5df"/>'
        yield f'<rect x="{x:.2f}" y="{337-height:.2f}" width="{width:.2f}" height="{height:.2f}" fill="#076f66"/>'
    yield label(30, 368, "Source picture", color="#445c59")


def chart(result, button):
    event = result["buttons"][button]["press"]
    n = result["pictures"]
    headline = f"{button} presses  ·  {len(event['reference']):,} in the first movie, {len(event['other']):,} in the second"
    detail = (f"{event['exact']:,} presses coincide. The full pad agrees on "
              f"{result['equal']:,} of {n:,} source pictures.")
    lines = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1110 436" role="img" aria-labelledby="title desc">',
             f'<title id="title">{escape(headline)}</title>', f'<desc id="desc">{escape(detail)}</desc>',
             '<rect width="1110" height="436" rx="14" fill="#f3f5ef"/>',
             '<g font-family="system-ui, sans-serif">',
             label(30, 46, headline, 25, weight=700),
             label(1075, 44, f"Player {result['player']}  /  {n:,} pictures", 17, "#445c59", "end")]
    for x, color, desc, stroke in ((31, "#076f66", "Same picture", 21), (235, "#ab460d", "First movie only", 12),
                                   (452, "#6c44a4", "Second movie only", 12)):
        y = 70 if x != 452 else 79
        lines.extend((path([f"M{x+3} {y}v{stroke}"], color, 5), label(x+19, 86, desc, 17, color, weight=650)))
    lines.extend(plot(result, button))
    lines.extend([path(["M30 387H1080"], "#cfdbd4", 1),
                  label(30, 416, f"Bars show the share of matching pads per interval. "
                        f"All eight buttons agree on {result['equal']:,} of {n:,} pictures.", color="#355351"),
                  "</g>", "</svg>"])
    return "\n".join(line for line in lines if line) + "\n"
