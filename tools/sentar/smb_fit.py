"""Relate measured pictures to completed lift steps for a second route pass."""
from __future__ import annotations

from bisect import bisect_right

from .smb_scroll import camera
from .smb_trace import decode


def targets(plan, packet, rows):
    # Prefer the most recent registration of a scene (e.g. a staircase retry).
    observed = {}
    for stage in plan["stages"]:
        if "observations" in stage:
            for p in plan["observations"][stage["observations"]]:
                observed[p[0]] = p
    raw = decode(packet["trace"]["ram"])
    if len(raw) != 2048*packet["rows"]:
        raise ValueError("wrong number of RAM images for refinement")
    for row in rows:
        i, j = row["picture"], row.get("row")
        if i not in observed or not j:
            continue
        # A rendered sprite comes from the preceding prepared picture.
        # Lag rows do not constitute new completed steps.
        c = raw[(j-1)*2048:j*2048]
        t = bisect_right(packet["complete"], j-1) - 1 + packet["t0"]
        if t < 1 or c[14] != 8 or c[0x770] != 1:
            continue
        p = observed[i][:]
        p[1] = t
        scroll = camera(c)
        p[4] = scroll - ((scroll-p[4]+512) % 1024 - 512)
        if p[8] < 765 or p[3] > 198:
            p[8] = -1
        yield p


def extend(plan, packet, rows, titles, ranking):
    """Append measurements only. Recreate every prefix with the original stages."""
    refined = dict(plan, stages=plan["stages"][:], observations=dict(plan["observations"]))
    measurements = list(targets(plan, packet, rows))
    if measurements:
        name = "Jump timing"
        refined["observations"][name] = measurements
        refined["stages"].append(dict(method="retime", name=name, observations=name,
                                      reach=5, settle=1550))
    if ranking:
        scores = [[r["delay"], r["error"]] for r in ranking]
        refined["stages"].append(dict(method="start", name="Opening animation",
                                      end=titles["through"], scores=scores))
    return refined
