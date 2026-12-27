"""Build route observations from detector output and explicit visual annotations.

A guide describes the sampling clock, camera, unreadable intervals and
search hypotheses. It cannot provide a player trajectory or inputs.
"""
from __future__ import annotations

from .smb_route import check, integer, numbers

KEYS = {"version", "boot", "origin", "stride", "frames", "crt", "windows", "groups", "stages"}
GROUP = {"span", "ticks", "scroll", "offsets", "select", "hide", "track", "floor"}


def check_camera(crt):
    if set(crt) != {"model", "box"}:
        raise ValueError("the CRT calibration needs a cubic model and box")
    x, y = crt["model"]
    a, b, c, d = crt["box"]
    if not numbers(x, 10) or not numbers(y, 10) or not all(integer(k, 0, 65535) for k in crt["box"]):
        raise ValueError("invalid CRT coefficients or box")
    if not (a < c and b < d):
        raise ValueError("empty CRT box")


def review(guide, measure_only=False):
    try:
        if set(guide) - KEYS or guide["version"] != 1:
            raise ValueError("expected a version 1 SMB video guide")
        start, count = guide.get("origin", 0), guide["frames"]
        if not integer(start, 0, 10**9) or not integer(count, 1) or not integer(guide.get("stride", 2), 1, 30):
            raise ValueError("invalid source origin, frame count or tick stride")
        if "crt" in guide:
            check_camera(guide["crt"])
        names = {"full"}
        for name, first, last, x0, y0, x1, y1 in guide.get("windows", []):
            if (not isinstance(name, str) or not name or name in names
                    or not integer(first, start, start + count - 1)
                    or not integer(last, first, start + count - 1)):
                raise ValueError("invalid or repeated detector window")
            if (not all(integer(v) for v in (x0, y0, x1, y1))
                    or not (7 <= x0 < x1 <= 234 and 7 <= y0 <= y1 <= 211)):
                raise ValueError("invalid bounds in detector window")
            names.add(name)
        if measure_only and "groups" not in guide and "stages" not in guide:
            return
        groups = guide["groups"]
        check(dict(version=1, boot=guide.get("boot", 26), stages=guide["stages"],
                   observations={k: [[0]*10] for k in groups}))
        for group in groups.values():
            validate(group, names, start, start + count)
    except (TypeError, AttributeError, KeyError, IndexError) as exc:
        raise ValueError("malformed SMB video guide") from exc


def validate(group, names, start, stop):
    a, b = group["span"]
    if set(group) - GROUP or not integer(a, start, stop - 1) or not integer(b, a, stop - 1):
        raise ValueError("unknown group field or span outside capture")
    if group.get("track", "bottom") not in ("main", "bottom") or not integer(group.get("floor", 0)):
        raise ValueError("unknown scroll strip or invalid pose threshold")
    for key in ("ticks", "scroll", "offsets", "select", "hide"):
        last = a - 1
        for entry in group.get(key, ()):
            i = entry[0]
            if not integer(i, last + 1, b):
                raise ValueError(f"out-of-order or out-of-range {key} entry")
            last = i
            if key == "select":
                if len(entry) != 3 or entry[1] not in names or not integer(entry[2], 0, 4):
                    raise ValueError("expected a detector window name and rank in 0..4")
            elif key == "offsets":
                if not numbers(entry, 3) or max(map(abs, entry[1:])) > 4:
                    raise ValueError("offsets may only correct small registration errors")
            elif key == "hide":
                if len(entry) != 2 or not integer(entry[1], i, b):
                    raise ValueError("invalid pose mask")
                last = entry[1]
            elif len(entry) != 2 or not integer(entry[1], -512 if key == "ticks" else -1):
                raise ValueError(f"invalid {key} anchor")


def number(digits, minimum=630, gap=33):
    """Return -1 if even one digit had a weak score or a close runner-up."""
    value = 0
    for ranks in digits:
        second, first = sorted(ranks)[-2:]
        if first < minimum or first - second < gap:
            return -1
        value = 10 * value + ranks.index(first)
    return value


def choose(row, choice):
    name, rank = choice
    poses = row["pose"] if name == "full" else row["boxes"].get(name, [])
    if rank >= len(poses):
        if name != "full" or rank:
            raise ValueError(f"missing selected pose at source picture {row['i']}")
        return [-1]*5
    return poses[rank]


def group_rows(group, rows, origin, stride):
    a, b = group["span"]
    clock = dict(group.get("ticks", ()))
    anchors = dict(group.get("scroll", ()))
    offsets = {i: (x, y) for i, x, y in group.get("offsets", ())}
    selected = {i: (name, k) for i, name, k in group.get("select", ())}
    hidden = {i for first, last in group.get("hide", ()) for i in range(first, last+1)}
    result = []
    delta = (0, 0)
    tick, scroll = 1 + (a - origin - 1) * stride, -1
    for i in range(a, b + 1):
        row = rows[i - origin]
        tick = clock.get(i, tick + stride)
        if i in anchors:
            scroll = anchors[i]
        elif scroll >= 0:
            cost = row[group.get("track", "bottom")]
            scroll += cost.index(min(cost)) - 2
            if scroll < 0:
                raise ValueError(f"negative scroll at {i}, add a landmark or mask it")
        delta = offsets.get(i, delta)
        x, y, _, strength, face = choose(row, selected.get(i, ("full", 0)))
        if i in hidden or strength < group.get("floor", 0):
            strength = -1
        hud = [number(row["hud"][k]) for k in ("c", "s", "t")]
        result.append([i, tick, round(x - delta[0], 2), round(y - delta[1], 2),
                       scroll, *hud, strength, face])
    return result


def build(guide, rows):
    origin = guide.get("origin", 0)
    stride = guide.get("stride", 2)
    if len(rows) != guide["frames"] or any(v["i"] != j for j, v in enumerate(rows, origin)):
        raise ValueError("changed order or count in source detections")
    if "groups" not in guide:
        return None
    groups = {k: group_rows(g, rows, origin, stride) for k, g in guide["groups"].items()}
    plan = dict(version=1, boot=guide.get("boot", 26), stages=guide["stages"], observations=groups)
    check(plan)
    return plan
