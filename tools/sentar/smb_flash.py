"""Compare brightness changes of fixed, unobscured coins in the 1-1 bonus room.

The level coordinates are observations, not hardware assumptions. Compare
each clip with its own icon. Never infer an input from the flash cycle.
"""
from __future__ import annotations


SITES = ((91, 27), (120, 119), (136, 119))
THRESHOLDS = (16, 20, 24)


def brightness(image, x, y):
    # Trim the outline and the highlights in a 7x7 red-channel sample.
    red = [image[3 * (256 * j + i)] for j in range(y - 3, y + 4) for i in range(x - 3, x + 4)]
    return round(sum(sorted(red)[16:44]) / 28)


def transitions(rows, channel, threshold):
    return [(i, 1 if b[channel] > a[channel] else -1)
            for i, (a, b) in enumerate(zip(rows, rows[1:]), 1)
            if abs(a[channel] - b[channel]) > threshold]


def compare(rows, start, threshold):
    icon, one, two = [transitions(rows, k, threshold) for k in range(3)]
    result = dict(threshold=threshold, counts=[len(v) for v in (icon, one, two)], changes=[])
    if (len(one) < 4 or one != two or len(icon) != len(one)
            or any((x != y or abs(a - b) > 4) for (a, x), (b, y) in zip(one, icon))):
        return dict(result, status="inconclusive")
    for (i, direction), (j, _) in zip(one, icon):
        result["changes"].append(dict(field=start + i, icon=start + j, lag=j - i, sign=direction))
    return dict(result, status="measured")


def measure(capture, first, last, skip=0):
    if not 0 <= first < last < len(capture.index):
        return dict(status="incomplete")
    rows = [[brightness(image, x, y) for x, y in SITES]
            for image in (capture.picture(i) for i in range(first, last + 1))]
    tests = [compare(rows, first + skip, n) for n in THRESHOLDS]
    stable = all(r["status"] == "measured" and r["changes"] == tests[0]["changes"] for r in tests)
    return dict(start=first + skip, end=last + skip, samples=rows, tests=tests,
                status="measured" if stable else "inconclusive",
                changes=tests[0]["changes"] if stable else [])


def audit(result, source, reference):
    tests = []
    skip = result["settings"]["skip"]
    for room in result["recovery"]["rooms"]:
        scene = room["scene"]
        if scene["level"] != "1-1" or scene["goal"] != 2:
            continue
        rows = room["pictures"]
        start = next((x for x in rows if x["observed"]["coins"] is not None), None)
        if start is None:
            continue
        first, last = start["video_frame"] - skip, rows[-1]["video_frame"] - skip
        trial = measure(source, first, last, skip)
        control = measure(reference, start["movie_frame"], rows[-1]["movie_frame"])
        tests.append(dict(room=room["name"], source=trial, reference=control))
    return dict(sites=SITES, rooms=tests)
