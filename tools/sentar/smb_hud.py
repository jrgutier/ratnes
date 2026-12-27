"""Independent check of the status bar, outside the player's motion score."""
from __future__ import annotations

from collections import Counter, defaultdict

from .vision import population


FIELDS = {"score": (24, 6), "coins": (104, 2), "timer": (208, 3)}


def strip(rgb):
    return rgb[23 * 768:32 * 768]


def glyph(rgb, x, threshold):
    mask = 0
    for y in range(1, 8):
        a = (y * 256 + x) * 3
        for i in range(a, a + 24, 3):
            mask = (mask << 1) | (min(rgb[i], rgb[i + 1], rgb[i + 2]) > threshold)
    return mask


def learn(reference, ram):
    """Map modal bright shapes to digits, using stable RAM values as labels."""
    templates = defaultdict(Counter)
    for j in range(6, len(ram) - 1, 17):
        r = ram[j]
        if r[14] != 8 or r[0x7dd:0x7fb] != ram[j - 5][0x7dd:0x7fb]:
            continue
        rgb = strip(reference.picture(j + 1))
        for x, digits in [(24, r[0x7de:0x7e3] + b"\x00"), (104, r[0x7ed:0x7ef]), (208, r[0x7f8:0x7fb])]:
            for i, digit in enumerate(digits):
                mask = glyph(rgb, x + i * 8, 160)
                if digit < 10 and 10 <= population(mask) <= 48:
                    templates[digit][mask] += 1
    output = {}
    for i, shapes in templates.items():
        (mask, count), = shapes.most_common(1)
        if count >= 3:
            output[str(i)] = mask
    return output


def digit(rgb, x, templates):
    candidates = [glyph(rgb, x, t) for t in (120, 151, 184)]
    scores = sorted((min(population(mask ^ q) for q in candidates), k) for k, mask in templates.items())
    if len(scores) < 2 or scores[0][0] > 8 or scores[1][0] - scores[0][0] < 2:
        return "?"
    return scores[0][1]


def read(image, templates):
    rgb = strip(image)
    result = {}
    for field, (x, count) in FIELDS.items():
        value = "".join(digit(rgb, x + 8 * i, templates) for i in range(count))
        result[field] = None if "?" in value else int(value)
    return result


def disagreements(rows):
    """Missing digits stay missing. An OCR error can also cause a disagreement."""
    result = {}
    for field in FIELDS:
        pairs = [(row["observed"][field], row["replayed"][field]) for row in rows]
        seen = [(a, b) for a, b in pairs if a is not None and b is not None]
        different = [(a, b) for a, b in seen if a != b]
        result[field] = dict(both_readable=len(seen), different=len(different),
                             max_delta=max((abs(a - b) for a, b in different), default=0))
    return result


def status(rgb):
    """Is all the bright HUD text gone while detailed scenery stays visible?"""
    header = memoryview(rgb)[16 * 768:32 * 768]
    bright = 0
    for i in range(20 * 3, len(header), 6):
        if header[i] >= 165 and header[i + 1] >= 165 and header[i + 2] >= 165:
            bright += 1
            if bright >= 18:
                return "visible"
    if bright >= 5:
        return "unclear"
    # Measure variation away from the capture borders and from the HUD.
    samples = b"".join(rgb[y * 768 + 48:y * 768 + 708:15] for y in range(51, 220, 5))
    return "missing" if max(samples) - min(samples) >= 65 else "blank"


def missing(source, skip, start, end):
    """Source-only intervals for inspection, including transitions."""
    groups = []
    for i in range(start, end + 1):
        if status(source.picture(i)) != "missing":
            continue
        if not groups or groups[-1][-1] != i - 1:
            groups.append([i])
        else:
            groups[-1].append(i)
    return [dict(video_start=a[0] + skip, video_end=a[-1] + skip, pictures=len(a),
                 start_time=source.time(a[0]), end_time=source.time(a[-1])) for a in groups]


def world(rgb, templates):
    data = strip(rgb)
    level = "-".join(digit(data, x, templates) for x in (152, 168))
    return level if "?" not in level else None


def audit(capture, reference, result, digits):
    """Look for a missing status line in both streams, independent of input recovery."""
    skip = result["settings"]["skip"]
    spans = result["segments"]
    if not spans:
        return dict(source=[], reference=[])
    start, end = spans[0]["video_start"], spans[-1]["video_end"]
    seen = missing(capture, skip, start - skip, end - skip)
    for group in seen:
        left, right = group["video_start"] - skip - 1, group["video_end"] - skip + 1
        if 0 <= left < right < len(capture.index):
            group["before"] = world(capture.picture(left), digits)
            group["after"] = world(capture.picture(right), digits)
    return dict(source=seen, reference=missing(reference, 0, 0, len(reference.index) - 1),
                video_start=start, video_end=end)
