"""Build a first-room SMB search plan from a short NES picture sequence.

This automatic pass is deliberately limited to small Mario in the first
overworld. Longer route plans can use other measurements and search stages.
"""
from __future__ import annotations

from .smb_contrast import opening_pose
from .smb_scroll import camera
from .smb_search import RUN
from .smb_vision import locate, sprite


def register(lift, seed, poses):
    """Retain repeated shots and recover jumps over dropped capture frames.

    Estimate scroll velocity on the cartridge itself during a free sprint.
    Only accept corrections within four steps of the capture clock.
    """
    c, measured = seed, [(0, 0)]
    for _ in range(100):
        c = lift.step(c, RUN)
        measured.append((camera(c), sprite(c)[0]))
    speed = (measured[100][0] - measured[80][0]) / 20
    if speed <= 0:
        raise ValueError("could not estimate opening camera speed")
    result = []
    previous = 1
    for o in poses:
        n, tick, x, _, scroll = o[:5]
        if not scroll:
            previous = max(previous, tick)
            result.append([n, previous, *o[2:]])
            continue

        def discrepancy(t):
            if t < len(measured):
                movement, player = measured[t]
            else:
                movement = int(measured[-1][0] + (t - 100) * speed)
                player = measured[-1][1]
            diff = abs(movement - scroll)
            if scroll < 45 and x >= 0:
                diff += min(6, max(0, abs(player - x) - 1))
            return diff + .15 * abs(t - tick)

        previous = min(range(max(previous, tick - 4), tick + 5), key=discrepancy)
        result.append([n, previous, *o[2:]])
    return result


def motion(previous, frame, limit):
    """Measure integer scroll in the two ground rows, away from the borders."""
    def samples(rgb, dx):
        return b"".join(rgb[(256 * y + 18 + dx) * 3:(256 * y + 226 + dx) * 3:6]
                        for y in (207, 210, 213, 217, 220, 223))
    b = samples(frame, 0)
    costs = []
    for dx in range(limit + 1):
        a = samples(previous, dx)
        costs.append(sum(min(75, abs(k - v)) for k, v in zip(a, b)))
    return min(range(len(costs)), key=costs.__getitem__)


def opening(capture, skip, width=64, delay=26):
    """The first selected picture should be the first 400 on the game clock."""
    times = capture.timing("ntsc")
    if not times or times[-1] > 500:
        raise ValueError("automatic opening needs 1 to 501 NTSC frames, or use a route plan")
    previous = None
    scroll, poses, last, entry = 0, [], 0, None
    for i, t in enumerate(times):
        tick = round(t) + 1
        if not last <= tick <= last + 6:
            raise ValueError("opening timestamps are out of order or too sparse")
        rgb = capture.picture(i)
        if previous is not None:
            scroll += motion(previous, rgb, min(15, (tick - last) * 6 + 1))
        if entry is None and scroll >= 690:
            entry = tick
        position = locate(rgb) or opening_pose(rgb, scroll)
        x, y = position if position else (-1, -1)
        strength = 1000 if position else -1
        poses.append([i + skip, tick, x, y, scroll, -1, -1, -1, strength, 0])
        last = tick
        previous = rgb
    if sum(o[8] > 0 for o in poses) < max(1, len(poses) // 4):
        raise ValueError("too few recognizable poses in the first overworld")
    # Sprite RAM is prepared one picture before display. Render the last
    # measured pose too. The final extra input is unconstrained by this pose.
    job = dict(name="opening", observations="opening", method="beam", mode="opening",
               width=width, end=last + 1, pool="BASE", register=True)
    if entry:
        job["windows"] = [[entry, last + 1, "ENTER"]]
    return dict(version=1, boot=delay, stages=[job], observations=dict(opening=poses))



def compare_capture(capture, packet, ticks, skip):
    """Compare each selected source picture with the actual next displayed frame."""
    from .smb_trace import decode as unpack
    from .capture import RGB_SIZE

    palette = unpack(packet["palette"])
    colors = [palette[c:768:3] for c in range(3)]
    output = []
    for i, tick in enumerate(ticks):
        row = packet["complete"][tick - packet["t0"]] + 1
        target = capture.picture(i)
        indices = unpack(packet["video"][row])
        rgb = bytearray(RGB_SIZE)
        for channel, table in enumerate(colors):
            rgb[channel::3] = indices.translate(table)
        exact = target == rgb
        error = 0 if exact else sum(abs(x - y) for x, y in zip(target, rgb))
        output.append(dict(picture=skip + i, row=row, exact=exact, mean_rgb_error=round(error / RGB_SIZE, 4)))
    return dict(comparisons=output, identical=sum(item["exact"] for item in output))
