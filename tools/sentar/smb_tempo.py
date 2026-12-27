"""Estimate the room clock from lift entry, the HUD and movement of the floor."""
from __future__ import annotations

from statistics import median

from .smb_beam import RUN, camera, sprite


def active(c):
    return c[0x770] == 1 and c[0x772] == 3 and c[14] == 8


def transition(lift, state, tick, level):
    """Probe the next entrance under the beam's default forward policy.

    The candidate search will have to reproduce it. No recorded trajectory
    or precomputed tick table is consulted.
    """
    for step in range(1800):
        pad = RUN if state[14] in (7, 8) and state[0x770] == 1 else 0
        state = lift.step(state, pad)
        if active(state):
            actual = (state[0x75f] + 1) * 10 + state[0x75c] + 1
            if actual != level:
                raise ValueError(f"entered {actual} when the video shows {level}")
            return tick + step + 1, state
    raise ValueError(f"no new playable room reached for {level}")


def sprint(lift, state):
    """Run until the camera is tracking the player at full speed."""
    base = camera(state)
    probe = []
    for step in range(115):
        if not active(state):
            break
        probe.append([camera(state)-base, *sprite(state)])
        if state[0x57] == 40 and probe[-1][0] >= 40 and probe[-1][1] >= 112:
            return probe, step - (probe[-1][0]+.25) / 2.5
        state = lift.step(state, RUN)
    return probe, None


def anchor(group):
    events = group["events"]["timer"]
    if not events:
        raise ValueError("room has no readable timer")
    return events[0][0] - group["span"][0]


def local_tick(point, nominal, probe, lead):
    """Use a local search during acceleration and extrapolate while sprinting."""
    _, _, x, _, scroll, _, _, _, quality, _ = point
    if lead is not None and scroll >= probe[-1][0]:
        return round(lead + scroll / 2.5)
    if nominal < -4 or nominal > len(probe) + 4:
        return nominal
    def loss(t):
        dx = min(abs(x-probe[t][1]), 6) if quality >= 820 else 0
        return abs(scroll-probe[t][0]) + .48*dx + .34*abs(t-nominal)
    return min(range(max(0, nominal-5), min(len(probe), nominal+6)), key=loss)


def pace(group, start, probe, lead, shift=0):
    """Map timestamps to source ticks, correcting for repeated pictures at speed."""
    rows = group["points"]
    first = anchor(group)
    origin = rows[first][1]
    ticks = [round(point[1]-origin) + start + shift for point in rows]
    moving = True
    for i in range(first, len(rows)):
        t = ticks[i] - start
        near = local_tick(rows[i], t, probe, lead)
        if t > 65 and abs(near - t) > 7:
            moving = False
        if moving and abs(near-t) <= 7:
            ticks[i] = start + near
        if i > first:
            ticks[i] = max(ticks[i-1], ticks[i])
    return ticks


def convert(group, times, base):
    return [[p[0], t, p[2], p[3], base+p[4], *p[5:]] for p, t in zip(group["points"], times)]


def trough(rows, start, stop, window):
    """Locate a slowdown by minimum travel over a fixed time, in an interval."""
    choices = []
    j = 0
    for i, p in enumerate(rows):
        if start <= p[1] <= stop:
            while j+1 < i and rows[j+1][1] <= p[1] - window:
                j += 1
            choices.append((p[4]-rows[j][4], (rows[j][1]+p[1])//2))
    if not choices:
        raise ValueError("no visible camera slowdown")
    return min(choices)[1]


def drift(group, rows, start, a, b):
    """Estimate the capture clock offset in the last sprint before a slow turn."""
    origin = group["points"][anchor(group)][1]
    offsets = [p[1]-start-(q[1]-origin) for p, q in zip(rows, group["points"]) if a <= p[1] <= b]
    if not offsets:
        raise ValueError("too few pictures to register sprint")
    return round(median(offsets))
