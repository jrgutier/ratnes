"""Optional grayscale template matching for a recompressed frame-counter overlay."""
from __future__ import annotations


def levels(values):
    """Fit dark and light intensities to this picture, rejecting nearly flat text."""
    ordered = sorted(values)
    k = len(ordered) // 20
    low, high = ordered[k], ordered[-1 - k]
    for _ in range(3):
        cut = (low + high) / 2
        dark = [v for v in ordered if v < cut]
        light = ordered[len(dark):]
        if not dark or not light:
            return None
        low, high = sum(dark) / len(dark), sum(light) / len(light)
    if high - low < 40:
        return None
    return (low + high) / 2, high - low


def candidates(glyphs, templates):
    """Keep the closest whole numbers, charging more for high-contrast pixel errors."""
    fit = levels(b"".join(glyphs))
    if not fit:
        return []
    middle, contrast = fit
    states = [(0.0, 0)]
    for glyph in glyphs:
        bits = sum(1 << i for i, v in enumerate(glyph) if v < middle)
        choices = []
        for digit, template in enumerate(templates):
            errors = bits ^ template
            cost = sum(abs(v - middle) for i, v in enumerate(glyph) if errors >> i & 1)
            if cost < 0.75 * contrast:
                choices.append((cost / contrast, digit))
        states = sorted((price + cost, count * 10 + digit)
                        for price, count in states for cost, digit in choices)[:8]
    return states


def smooth(distributions, steps):
    """Find a monotone path. Do not fabricate digits at a picture with no candidates."""
    previous = {}
    links = []
    last = None
    for i, choices in enumerate(distributions):
        if not choices:
            continue
        scores, parents = {}, {}
        for cost, value in choices:
            if last is None:
                scores[value], parents[value] = cost, None
                continue
            advance = steps[i] - steps[last]
            # The clock prior can lose to image evidence for true drops and repeats.
            paths = [(p + 0.10 * abs(value - v - advance), v) for v, p in previous.items()
                     if 0 <= value - v <= i - last + 30]
            if paths:
                price, parents[value] = min(paths)
                scores[value] = cost + price
        if not scores:
            raise ValueError(f"no continuous counter path at selected picture {i}, check the counter or split the clip")
        links.append((i, parents))
        previous, last = scores, i
    selected = [None] * len(distributions)
    if previous:
        tip = min(previous, key=previous.get)
        for i, parents in reversed(links):
            selected[i] = tip
            tip = parents[tip]
    return selected


def fit_counter(distributions, steps, strict, skip):
    selected = smooth(distributions, steps)
    edits = []
    temporal = 0
    for i, (observed, chosen) in enumerate(zip(strict, selected)):
        best = distributions[i][0][1] if distributions[i] else None
        temporal += best != chosen
        if (chosen, best) != (observed, observed):
            edits.append(dict(video_frame=skip + i, strict=observed, nearest=best, selected=chosen))
    info = dict(strict_unreadable=strict.count(None), unreadable=selected.count(None),
                changed=sum(a != b for a, b in zip(strict, selected)), temporal=temporal, edits=edits)
    return selected, info
