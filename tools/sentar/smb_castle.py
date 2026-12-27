"""8-4. Read the pipe order, turns and bridge from the castle scenes."""
from __future__ import annotations

from itertools import groupby
from statistics import median

from .smb_beam import camera, coins, points


def award(group, rows):
    if not group["events"]["score"]:
        raise ValueError("no readable score in the castle")
    i, score = group["events"]["score"][-1]
    return next(p[1] for p in rows if p[0] == i), score


def require_pipe(planner, group, mode=3, destination=None):
    c = planner.cursor.current
    if c[14] != mode or (destination is not None and c[0x750] != destination):
        raise ValueError(f"missed the pipe on the way out of scene {group['span']}")
    if points(c) != group["events"]["score"][-1][1]:
        raise ValueError("score mismatch at the pipe")


def first(planner, group):
    _, rows = planner.room(group)
    since, score = award(group, rows)
    take = max(p[1] for p in rows if p[8] >= 950 and p[3] > 138)
    planner.add("beam", "8-4 first room", rows, width=80, end=take-2, points=score,
                points_after=since+6, mode="score", expect=[[take-28, take-13, "speed", 40, 30]])
    planner.add("short", "8-4 opening pipe", through=take-9, take=[take-4, take+5])
    require_pipe(planner, group)


def wall(planner, group):
    """The camera stops on the wall. Find the launch from the floor below."""
    _, rows = planner.room(group)
    low = max(p[1] for p in rows if p[8] > 950 and p[3] >= 191)
    still = max((list(v) for k, v in groupby(rows, key=lambda r: r[4]) if k > rows[0][4]),
                key=len)
    t = still[0][1] - 1
    height = 16 * round((still[0][3]-17) / 16)
    last = max(p[1] for p in rows if p[8] >= 840)
    planner.add("beam", "8-4 second room", rows, width=48, end=low-2, mode="castle", offset=1)
    windows = [[low-5, low+2, "ACCEL"], [last-10, last+1, "ENTER"]]
    expect = [[t, t, "state", 0, 120], [t, t, "y", height, 95], [t, t, "face", 2, 90]]
    planner.add("beam", "8-4 wall jump", rows, width=168, end=last+1, windows=windows,
                goals=[[last-9, last+1, 3, 13]], expect=expect, mode="castle", through=low-26)
    require_pipe(planner, group)


def turn(planner, group):
    start, rows = planner.room(group)
    stop = next(p[1] for p in rows if p[4] >= rows[-1][4])
    last = max(p[1] for p in rows if p[8] >= 1100 and 30 <= p[2] <= 75)
    low = max((p for p in rows if stop+11 < p[1] < last-8 and p[8] > 780),
              key=lambda p: p[3])[1]
    facing = median(p[9] for p in rows if stop+6 <= p[1] <= low-4 and p[8] > 780)
    planner.add("beam", "8-4 third room", rows, width=133, end=stop-25,
                windows=[[start, start+11, "WALK"]], mode="castle", offset=1)
    windows = [[stop+1, last-17, "WALK"], [last-16, last+3, "ENTER"]]
    # This ROM's destination 2 is the underwater room. A reversal a little
    # too early can duplicate the poses, but return to the wrong room.
    planner.add("beam", "8-4 turn", rows, width=168, end=last+1, dest=2, mode="castle",
                offset=1, through=stop-29, turn=[stop-25, stop-21, stop+3],
                windows=windows, goals=[[last-7, last+1, 3, 6]])
    face = 1 if facing > 0 else 2
    expect = [[low+1, low+1, "state", 0, 20], [stop+6, low-4, "face", face, 7],
              [low+3, low+8, "face", face, 2], [stop+5, stop+6, "speed", 0, 23],
              [stop+6, stop+6, "state", 1, 30]]
    planner.add("beam", "8-4 third pipe", rows, width=180, end=last+3, windows=windows,
                goals=[[last-5, last+2, 3, 24]], expect=expect,
                mode="castle", offset=1, through=stop+3)
    require_pipe(planner, group, destination=2)


def swim(planner, group):
    _, rows = planner.room(group)
    last = next(p[1] for p in rows if p[4] == rows[-1][4] and p[8] >= 880 and 174 <= p[2] < 200)
    planner.add("beam", "8-4 swim", rows, width=348, mode="swim", end=last+5,
                goals=[[last+1, last+5, 2, 9]])
    require_pipe(planner, group, mode=2)


def bridge(planner, group):
    """Require the ending state, including all three counters and the last scroll."""
    _, rows = planner.room(group)
    since, score = award(group, rows)
    planner.add("beam", "8-4 bridge", rows, width=64, mode="castle", end=rows[-1][1]+4,
                points=score, points_after=since+12, offset=1)
    c = planner.cursor.current
    if c[0x770] != 2 or points(c) != score or coins(c) != group["events"]["coins"][-1][1]:
        raise ValueError("no ending with the recorded score and coins")
    now = c[0x7f8]*100 + c[0x7f9]*10 + c[0x7fa]
    if now != group["events"]["timer"][-1][1] or abs(camera(c)-rows[-1][4]) > 4:
        raise ValueError("missed the timer or camera at the axe")
