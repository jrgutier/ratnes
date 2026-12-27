"""Show the observed skip and repeat pattern between two marked pictures."""
from __future__ import annotations

from .input_chart import label, path
from .record import Clock, with_clock


def changes(pictures, first, last):
    """Yield deviations from one movie row per picture. A compact record can span hours."""
    frame = pictures[0]["video_frame"]
    row = pictures[first - frame]["movie_frame"]
    compact = isinstance(pictures, Clock)
    if compact:
        entries = ((i, j) for i, j in pictures.changes if first < i <= last)
    else:
        indices = range(first - frame + 1, last - frame + 1)
        entries = ((pictures[k]["video_frame"], pictures[k]["movie_frame"]) for k in indices)
    prior = first
    for i, j in entries:
        if (type(i) is not int or type(j) is not int or j < row or not prior < i <= last
                or not compact and i != prior + 1):
            raise ValueError("invalid picture sequence in timing report")
        shift = (j - row) - (i - prior)
        if shift:
            yield i, shift
        prior, row = i, j


def counts(pictures, first, last):
    skipped = repeated = 0
    for _, shift in changes(pictures, first, last):
        if shift > 0:
            skipped += shift
        else:
            repeated -= shift
    return dict(unsampled=skipped, repeated=repeated, net=skipped - repeated)


def series(pictures, start, end):
    points = [(start, 0)]
    total = 0
    for frame, shift in changes(pictures, start, end):
        total += shift
        points.append((frame, total))
    if points[-1][0] != end:
        points.append((end, total))
    return points


def graph(points):
    first, last = points[0][0], points[-1][0]
    low, high = min(v for _, v in points), max(v for _, v in points)
    if high == low:
        low, high = -1, 1

    def x(i):
        return 94 + 904 * (i - first) / (last - first)

    def y(v):
        return 272 - 129 * (v - low) / (high - low)

    for v in sorted({low, high, 0}):
        if v and (y(0) - y(v)) ** 2 < 18 ** 2:
            continue
        coord = round(y(v), 2)
        yield label(77, coord + 5, f"{v:+,}" if v else "0", 15, anchor="end")
        yield path([f"M94 {coord}h904"], "#90aaa4" if v == 0 else "#d2deda", 1)
    starts, repeats = [], []
    line = ["M94 " + str(round(y(0), 2))]
    previous = 0
    for frame, value in points[1:]:
        at = f"{x(frame):.2f}"
        line.append(f"H{at}V{y(value):.2f}")
        if value > previous:
            starts.append(f"M{at} 304v17")
        if value < previous:
            repeats.append(f"M{at} 327v17")
        previous = value
    yield '<g fill="none">' + path(line, "#076f66", 2.5) + "</g>"
    yield label(77, 318, "Skip", 15, "#ab460d", anchor="end")
    yield label(77, 341, "Repeat", 15, "#6c44a4", anchor="end")
    yield path(starts, "#ab460d", 2)
    yield path(repeats, "#6c44a4", 2)
    for frame in sorted({first + round(k * (last - first) / 5) for k in range(6)}):
        yield label(x(frame), 374, f"{frame:,}", 16, anchor="middle")


def chart(report, result):
    start, end = (result[k]["video_frame"] for k in ("start", "end"))
    points = series(with_clock(report)["pictures"], start, end)
    c = result["sampling"]
    rows, intervals = result["movie_frames"], end - start
    headline = f"{result['elapsed']}   ·   {rows:,} console frames in {intervals:,} video intervals"
    detail = (f"{c['unsampled']:,} steps without a picture     /     {c['repeated']:,} repeated pictures"
              f"     /     Net difference {c['net']:+,} steps")
    return "\n".join([
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1080 432" role="img" '
        'font-family="system-ui, sans-serif">',
        '<title>Replay steps minus video picture intervals since the first mark</title>',
        '<rect width="1080" height="432" rx="14" fill="#f7faf8"/>',
        label(30, 43, headline, 26, weight=750), label(30, 78, detail, 19),
        label(30, 115, "CUMULATIVE DIFFERENCE IN STEPS", 14, weight=700),
        *graph(points),
        label(546, 406, "Source video picture   ·   One possible alignment on this replay", 16, anchor="middle"),
        "</svg>\n",
    ])
