"""Relate measured pictures to completed lift steps for a second route pass."""
from __future__ import annotations

from bisect import bisect_right
from statistics import median

from .smb_scroll import camera
from .smb_trace import decode


def local_time(rows, i):
    """Avoid teaching the solver to compensate for a bad jump by changing time.

    A sustained local shift is plausible. Near a periodic long stride its
    boundary can be uncertain by one picture. Keep the actual registration
    there and on explicit repeats. This affects only the optimization cost.
    """
    row = rows[i]
    if row.get("repeat") or not 0 < i < len(rows)-1 or "nominal" not in row:
        return row["row"]
    a, b = rows[i-1]["nominal"], rows[i+1]["nominal"]
    if abs(2*row["nominal"]-a-b) >= 1:
        return row["row"]
    offsets = [r["offset"] for r in rows[max(i-16, 0):i+17] if r.get("row")]
    return round(row["nominal"]+median(offsets))


def patch_position(p, match):
    from .smb_patches import MIN_MATCH
    if match and match[2] >= MIN_MATCH:
        p[2:4] = match[:2]
        p[8] = round(match[2]*1000)
    else:
        p[8] = -1
    p[9] = 0


def targets(plan, packet, rows, patches=None):
    # Prefer the most recent registration of a scene (e.g. a staircase retry).
    observed = {}
    for stage in plan["stages"]:
        if "observations" in stage:
            for p in plan["observations"][stage["observations"]]:
                observed[p[0]] = p
    raw = decode(packet["trace"]["ram"])
    if len(raw) != 2048*packet["rows"]:
        raise ValueError("wrong number of RAM images for refinement")
    for n, row in enumerate(rows):
        i, j = row["picture"], row.get("row")
        if i not in observed or not j:
            continue
        if patches is not None:
            j = local_time(rows, n)
            if not 1 <= j < packet["rows"]:
                continue
        # A rendered sprite comes from the preceding prepared picture.
        # Lag rows do not constitute new completed steps.
        at = bisect_right(packet["complete"], j-1) - 1
        if at < 0:
            continue
        # During a long update even the camera registers may have
        # partially changed. Use the RAM at a completed step for the lift.
        j0 = packet["complete"][at]
        c = raw[j0*2048:(j0+1)*2048]
        t = at + packet["t0"]
        # Scrolling can continue after control ends. Score the approach
        # and the visible part of a pipe animation together.
        visible = c[14] == 8 or (patches is not None and c[14] in (2, 3))
        if t < 1 or not visible or c[0x770] != 1:
            continue
        p = observed[i][:]
        p[1] = t
        scroll = camera(c)
        p[4] = scroll - ((scroll-p[4]+512) % 1024 - 512)
        if patches is not None:
            patch_position(p, patches.get(i))
        elif p[8] < 765 or p[3] > 198:
            p[8] = -1
        yield p


def extend(plan, packet, rows, titles, ranking, patches=None):
    """Append measurements only. Recreate every prefix with the original stages."""
    refined = dict(plan, stages=plan["stages"][:], observations=dict(plan["observations"]))
    measurements = list(targets(plan, packet, rows, patches))
    if measurements:
        name = "Local motion" if patches is not None else "Jump timing"
        refined["observations"][name] = measurements
        stage = dict(method="retime", name=name, observations=name, reach=5, settle=1550)
        if patches is not None:
            stage["motion"] = True
        refined["stages"].append(stage)
    if ranking:
        scores = [[r["delay"], r["error"]] for r in ranking]
        refined["stages"].append(dict(method="start", name="Opening animation",
                                      end=titles["through"], scores=scores))
    return refined
