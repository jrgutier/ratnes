"""Read a visible controller overlay. This evidence is distinct from blind gameplay inference."""
from __future__ import annotations

from collections import Counter
from copy import copy
import json
from pathlib import Path
import tempfile

from tools.video.movie_util import PAD_ORDER, parse_pad_str
from .capture import WIDTH, HEIGHT, Capture, decode
from .clockfit import candidates, fit_counter
from .emulator import format_input


def rectangle(box):
    if not isinstance(box, list) or len(box) != 4 or any(type(v) is not int for v in box):
        raise ValueError("display rectangles are [x,y,width,height]")
    x, y, w, h = box
    if x < 0 or y < 0 or w < 1 or h < 1 or x + w > WIDTH or y + h > HEIGHT:
        raise ValueError("display rectangle outside the normalized screen")
    return box


def level(obj, key):
    if type(obj.get(key)) is not int or not 0 <= obj[key] <= 255:
        raise ValueError(f"display {key} must be an integer in 0..255")
    return obj[key]


def counter_box(clock):
    fields = {"x", "y", "width", "height", "step", "digits", "threshold", "templates"}
    if not isinstance(clock, dict) or set(clock) != fields:
        raise ValueError("counter needs x, y, width, height, step, digits, threshold, templates")
    if any(type(clock[k]) is not int for k in fields - {"templates"}):
        raise ValueError("expected integer counter geometry and threshold")
    if not 1 <= clock["digits"] <= 9 or not 1 <= clock["width"] <= clock["step"]:
        raise ValueError("use 1..9 counter digits with a step at least as wide as a digit")
    w = clock["width"] + clock["step"] * (clock["digits"] - 1)
    box = rectangle([clock["x"], clock["y"], w, clock["height"]])
    level(clock, "threshold")
    patterns = clock["templates"]
    bits = clock["width"] * clock["height"]
    if (bits > 256 or not isinstance(patterns, list) or len(patterns) != 10 or
            any(type(v) is not int or v < 0 or v.bit_length() > bits for v in patterns)
            or len(set(patterns)) != 10):
        raise ValueError("counter requires ten distinct integer masks of at most 256 pixels each")
    return box


def profile(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    fields = {"buttons", "threshold", "pressed", "margin", "counter", "ignore"}
    if not isinstance(data, dict) or set(data) - fields:
        raise ValueError("invalid display profile, see tools/sentar/README.md")
    if not isinstance(data.get("buttons"), dict) or not data["buttons"]:
        raise ValueError("the display needs at least one button")
    if any(len(k) != 1 or k not in PAD_ORDER for k in data["buttons"]):
        raise ValueError("name each display button with one letter in " + PAD_ORDER)
    data.setdefault("margin", 0)
    level(data, "threshold")
    level(data, "margin")
    if data.setdefault("pressed", "light") not in ("light", "dark"):
        raise ValueError("pressed must be light or dark")
    if not isinstance(data.setdefault("ignore", []), list):
        raise ValueError("display ignore must be an array of rectangles")
    for box in data["ignore"]:
        rectangle(box)
    regions = [rectangle(box) for box in data["buttons"].values()]
    if "counter" in data:
        regions.append(counter_box(data["counter"]))
    return data, data["ignore"] + regions


def exclusion(box, margin):
    """Keep overlays out of every tested translation, even against an image edge."""
    x, y, w, h = box
    left, top = max(0, x - margin), max(0, y - margin)
    right, bottom = min(WIDTH, x + w + margin), min(HEIGHT, y + h + margin)
    return [left, top, right - left, bottom - top]


def luma(rgb, x, y):
    i = 3 * (WIDTH * y + x)
    return (rgb[i] + 2 * rgb[i + 1] + rgb[i + 2]) // 4


def buttons(rgb, config):
    pad = 0
    for key, (x, y, w, h) in config["buttons"].items():
        value = sum(luma(rgb, a, b) for b in range(y, y + h) for a in range(x, x + w)) / (w * h)
        if abs(value - config["threshold"]) < config["margin"]:
            return None
        if (value >= config["threshold"]) == (config["pressed"] == "light"):
            pad |= parse_pad_str(key)
    return pad


def glyphs(rgb, clock):
    for digit in range(clock["digits"]):
        left = clock["x"] + digit * clock["step"]
        yield bytes(luma(rgb, left + x, clock["y"] + y)
                    for y in range(clock["height"]) for x in range(clock["width"]))


def counter(rgb, clock):
    """A fixed-width decimal counter. Bit zero is the top left of a glyph, dark is one."""
    value = 0
    for glyph in glyphs(rgb, clock):
        mask = sum(1 << i for i, v in enumerate(glyph) if v < clock["threshold"])
        if mask not in clock["templates"]:
            return None
        value = 10 * value + clock["templates"].index(mask)
    return value


def resets(values):
    """Require an initial low counter or a visible rewind, then four confirming pictures."""
    for i, value in enumerate(values):
        if value is None or value > 30 or i + 4 >= len(values):
            continue
        if i and (values[i - 1] is None or values[i - 1] <= value):
            continue
        run = values[i:i + 5]
        if None in run or run[-1] - value < 2:
            continue
        if all(0 <= b - a <= 4 for a, b in zip(run, run[1:])):
            yield i


def locate_counter(options):
    """The caller explicitly assumes a zero-based counter and an idle unseen prefix."""
    clock = options.display.get("counter")
    if not clock:
        raise ValueError("--counter-start requires a counter in the display profile")
    source = copy(options)
    source.frames = options.counter_start
    source.up_to = True
    with tempfile.TemporaryFile() as scratch:
        capture = Capture(scratch)
        decode(capture, source)
        options.crop = source.crop
        values = []
        for i in range(len(capture.index)):
            picture = capture.picture(i)
            if options.fit_counter:
                choices = candidates(list(glyphs(picture, clock)), clock["templates"])
                values.append(choices[0][1] if choices else None)
            else:
                values.append(counter(picture, clock))
        matches = list(resets(values))
        if not matches:
            raise ValueError("no confirmed counter start, adjust --skip or supply --start manually")
        if len(matches) > 1:
            frames = ", ".join(str(j + options.skip) for j in matches[:8])
            raise ValueError(f"multiple counter starts at video {frames}, narrow the window with --skip")
        i = matches[0]
        return dict(skip=options.skip, searched=len(values), video_frame=options.skip + i,
                    movie_frame=values[i], previous=values[i - 1] if i else None,
                    confirmed=values[i:i + 5], assumed_idle=values[i], seconds=capture.time(i))


def by_counter(values):
    """Keep duplicates and gaps. Only interpolate short, bounded unreadable stretches."""
    if values[0] is None or values[-1] is None:
        raise ValueError("unreadable endpoint counter, adjust --skip or --frames")
    last = 0
    groups = [[0]]
    for i, value in enumerate(values[1:], 1):
        if value is None:
            continue
        count = i - last
        distance = value - values[last]
        if count > 31 or not 0 <= distance <= count + 30:
            raise ValueError(f"counter discontinuity at selected picture {i}, check the profile or split the clip")
        origin = len(groups) - 1
        groups.extend([] for _ in range(distance))
        for k in range(1, count + 1):
            step = (k * distance + count // 2) // count
            groups[origin + step].append(last + k)
        last = i
    return groups


def bridge(rows, extra):
    """Try neighbouring observations across missing rows. A hidden tap is still possible."""
    if not any(rows):
        raise ValueError("no readable buttons in the selected pictures")
    before = {}
    choices = []
    end = 0
    for i, row in enumerate(rows):
        if row:
            before = row
            choices.append(sorted(row))
            continue
        if end <= i:
            end = i + 1
            while end < len(rows) and not rows[end]:
                end += 1
        after = rows[end] if end < len(rows) else {}
        choices.append(sorted(set(before) | set(after) | set(extra)))
    return choices


def schedule(capture, region, opts):
    config = opts.display
    clock = config.get("counter")
    values, readings, distributions = [], [], []
    for i in range(len(capture.index)):
        rgb = capture.picture(i)
        values.append(counter(rgb, clock) if clock else i)
        readings.append(buttons(rgb, config))
        if opts.fit_counter:
            distributions.append(candidates(list(glyphs(rgb, clock)), clock["templates"]))
    if distributions:
        values, fit = fit_counter(distributions, capture.timing(region), values, opts.skip)
    for i, value in enumerate(values):
        if value is None:
            readings[i] = None
    groups = by_counter(values) if clock else capture.timeline(region, getattr(opts, "phase", 0))
    groups = [[] for _ in range(opts.lead)] + groups
    observed = [Counter(readings[i] for i in group if readings[i] is not None) for group in groups]
    choices = bridge(observed, opts.gap_pads or ())
    sources = ["gap" if not r else "conflict" if len(r) > 1 else "display" for r in observed]
    info = dict(profile=config, observed=sources.count("display"), gaps=sources.count("gap"),
                conflicts=sources.count("conflict"), unreadable=sum(p is None for p in readings),
                clock_start=values[0] if clock else None, clock_end=values[-1] if clock else None,
                unreadable_video_frames=[i + opts.skip for i, p in enumerate(readings) if p is None],
                gap_pads=[format_input(p, 1) for p in opts.gap_pads or ()])
    if distributions:
        info["counter_fit"] = fit
    return groups, choices, sources, info


def button_events(pairs, bit):
    """Score edges at the same recorded picture, including false positives and misses."""
    observed, inferred = {"press": [], "release": []}, {"press": [], "release": []}
    for (prev, a0, b0), (frame, a, b) in zip(pairs, pairs[1:]):
        if frame != prev + 1:
            continue  # an edge inside a dropout has no observed timestamp
        if (a0 ^ a) & bit:
            observed["press" if a & bit else "release"].append(frame)
        if (b0 ^ b) & bit:
            inferred["press" if b & bit else "release"].append(frame)
    result = {"equal": sum(not (a ^ b) & bit for _, a, b in pairs)}
    for key in observed:
        shared = set(observed[key]) & set(inferred[key])
        result[key] = dict(displayed=observed[key], inferred=inferred[key], exact=len(shared))
    return result


def held_out(report, capture, config):
    """Read the masked display only *after* the blind solution has been replayed."""
    clock = config.get("counter")
    tested = sum(parse_pad_str(k) for k in config["buttons"])
    pairs = []
    offsets = Counter()
    readings = {}
    for i, picture in enumerate(report["pictures"]):
        pixels = capture.picture(i)
        frame = picture["movie_frame"]
        if clock:
            sample = counter(pixels, clock)
            if sample is None:
                continue
            offsets[sample - frame] += 1
            if "clock_audit" in report:
                readings[picture["video_frame"]] = sample
        pad = buttons(pixels, config)
        if pad is None:
            continue
        row = report["inputs"][frame - report["start_frame"]]
        inferred = parse_pad_str(row["pad"].split("/")[0])
        pairs.append((picture["video_frame"], pad, inferred))
    result = dict(profile=config, readable=len(pairs), unreadable=report["picture_count"] - len(pairs),
                  equal=sum(not (a ^ b) & tested for _, a, b in pairs),
                  buttons={k: button_events(pairs, parse_pad_str(k)) for k in config["buttons"]})
    if offsets:
        offset, count = offsets.most_common(1)[0]
        result["counter"] = dict(modal_offset=offset, aligned=count, readable=sum(offsets.values()))
        if readings:
            from .clock_audit import check_counter
            result["counter"]["audit"] = check_counter(report["clock_audit"], report["pictures"], readings, offset)
    return result
