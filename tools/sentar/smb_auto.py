"""Cartridge-specific route planning from the segmented recording.

The planner can only request an ordinary search stage. Keep the selected
observations and stages so the entire search can be repeated with --plan.
"""
from __future__ import annotations

from copy import copy
from statistics import median

from .smb_beam import camera, coins, points
from .smb_route import Route, check, check_job
from .smb_tempo import anchor, convert, drift, pace, sprint, transition, trough


class Planner:
    def __init__(self, lift, progress=None):
        self.cursor = Route(lift, 26)
        self.plan = dict(version=1, boot=26, observations={}, stages=[])
        self.progress = progress

    def attempt(self, method, name, targets=None, **settings):
        job = dict(method=method, name=name, **settings)
        if targets is not None:
            job["observations"] = name
        check_job(job, {name: targets})
        result = self.cursor.next(job, targets or [])
        return job, targets, result

    def choose(self, option):
        job, targets, result = option
        if targets is not None:
            name = job["observations"]
            if name in self.plan["observations"]:
                raise ValueError(f"duplicate search stage {name}")
            self.plan["observations"][name] = targets
        self.plan["stages"].append(job)
        self.cursor = result
        if self.progress:
            self.progress(result.reports[-1])

    def add(self, *args, **kwargs):
        self.choose(self.attempt(*args, **kwargs))

    def chain(self, first, middle, last):
        """Try neighbouring picture times without repeating the expensive first search."""
        fork = copy(self)
        wall = fork.attempt(**first)
        for delta in (0, -1, 1):
            fork.cursor = wall[2]
            approach = fork.attempt(**dict(middle, offset=middle["offset"]+delta))
            fork.cursor = approach[2]
            try:
                pipe = fork.attempt(**last)
            except ValueError as error:
                if not delta:
                    original = error
                continue
            for choice in (wall, approach, pipe):
                self.choose(choice)
            return
        raise original

    def room(self, group, shift=0):
        cursor = self.cursor
        start, state = transition(cursor.lift, cursor.current, len(cursor.history), group["level"])
        path, lead = sprint(cursor.lift, state)
        mapping = pace(group, start, path, lead, shift)
        return start, convert(group, mapping, camera(state))

    def export(self):
        check(self.plan)
        return self.plan, self.cursor.export()


def scene_end(rows):
    """Find a change to a new score that persists before the time bonus."""
    final = next((p[6] for p in reversed(rows) if p[6] >= 0 and p[7] == 0), None)
    if final is None:
        raise ValueError("the timer countdown is missing")
    plateaus = {}
    for p in rows:
        score, timer = p[6:8]
        if timer > 0 and score >= 0 and score + 50*timer == final:
            plateaus.setdefault((score, timer), []).append(p)
    valid = [group for group in plateaus.values() if group[-1][1]-group[0][1] >= 30]
    if not valid:
        raise ValueError("no sustained HUD award before the countdown")
    return max(valid, key=lambda v: v[0][0])[0]


def opening(planner, group):
    start, rows = planner.room(group)
    visible = [v[1] for v in rows if v[8] >= 790 and 80 <= v[2] <= 125 and 95 <= v[3] <= 155]
    if not visible or rows[-1][1] - visible[-1] > 90:
        raise ValueError("the recording does not show a pipe approach in 1-1")
    near = max(start, visible[-1] - 18)
    end = max(near + 10, rows[-1][1] - 5)
    planner.add("beam", "1-1 first pipe", rows, mode="opening", width=48, end=end,
                windows=[[near, end, "ENTER"]], goals=[[near, end, 3, 3]])
    if planner.cursor.current[14] != 3:
        raise ValueError("missed the first pipe in 1-1")


def bonus(planner, group):
    start, rows = planner.room(group)
    i, total = group["events"]["coins"][-1]
    target = next(v[1] for v in rows if v[0] == i)
    # Subtracting a fractional registration bias can turn the exit pixel
    # into 191.5. The actual gate is still checked by mode and coin count.
    entrance = [v[1] for v in rows if v[1] > target and v[8] > 940 and round(v[2]) >= 192]
    if not entrance:
        raise ValueError("cannot locate bonus room side exit")
    # Once the player moves behind the wall, the strongest response may
    # come from a rotating coin. Keep only the uninterrupted approach.
    rows = [p for p in rows if p[1] < entrance[0] or (p[1] < entrance[0]+10 and p[2] >= 190)]
    planner.add("beam", "1-1 bonus", rows, width=144, end=entrance[0]+36, coins=total,
                coin_after=target+5, windows=[[start, start+29, "ACCEL"]],
                goals=[[entrance[0]-3, entrance[0]+22, 2, 6]])
    result = planner.cursor.current
    if coins(result) != total or result[14] != 2:
        raise ValueError("bonus room coin count or exit mode missed")


def flag(planner, group):
    start, rows = planner.room(group)
    level = group["level"]
    award = scene_end(rows)
    contact, score, timer = award[1], award[6], award[7]
    name = f"{level//10}-{level%10}"
    settings = dict(width=44, end=contact+16)
    if level == 11:
        settings["windows"] = [[contact-106, contact-78, "ACCEL"]]
    planner.add("beam", name + " stairs", rows, **settings)
    planner.add("pole", name + " flag", rows, score=score, timer=timer)


def underground(planner, group):
    start, rows = planner.room(group)
    stop = rows[-1][1]
    # Find the wall where the camera briefly stops, and the final jump
    # from the top of the low passage into the warp room.
    wall = trough(rows, start + (stop-start)//2, stop-190, 16)
    # The full-speed projection ceases to be a useful clock during the
    # reversal. Read the two ledges and their heights on the capture clock.
    origin = group["points"][anchor(group)][1]
    for i, point in enumerate(rows):
        if point[1] >= wall - 29:
            point[1] = start + round(group["points"][i][1] - origin)
    drop = max((p for p in rows if wall-25 <= p[1] < wall-6 and p[8] > 700),
               key=lambda p: p[3])[1]
    ledge = next((p for p in rows if p[1] >= wall and p[2] >= 116
                  and p[3] >= 126 and p[8] > 750), None)
    if not ledge:
        raise ValueError("no landing after the wall")
    goal = ledge[1]
    height = 16 * round((ledge[3] - 17) / 16)
    ceiling = [p for p in rows if p[1] > wall+24 and p[4] > rows[-1][4]-177 and p[8] > 750]
    launch = next((p[1] for p in ceiling if p[3] < 126), None)
    if launch is None:
        raise ValueError("no takeoff over the last wall")
    lands = [p for p in ceiling if launch+38 <= p[1] <= launch+76]
    if not lands:
        raise ValueError("no landing in the warp room")
    land = max(lands, key=lambda p: p[3])[1]
    planner.add("beam", "1-2 underground", rows, width=36, end=wall-42)
    prefer = [[drop, drop, "state", 0, 90], [drop+1, drop+1, "state", 1, 90],
              [drop+1, drop+11, "face", 1, 24], [goal, goal+3, "y", height, 60]]
    planner.add("beam", "1-2 wall", rows, width=156, end=launch+13, through=wall-76,
                windows=[[drop-11, drop+36, "WALK"]], facing=2, offset=1, expect=prefer)
    crop = [ceiling[0][0], group["span"][1]]
    planner.add("warp", "1-2 warp", rows, through=launch-16, take=[launch-5, launch+4],
                reverse=[land-19, land+4], land=land, end=stop-25, crop=crop)


def ceiling(planner, group):
    """4-2. Detect the jump from ground and a sustained stop in mid-scroll."""
    start, rows = planner.room(group)
    origin = group["points"][anchor(group)][1]
    stop = rows[-1][1]
    wall = trough(rows, start+120, stop-230, 20)
    ground = [p for p in rows if wall-65 < p[1] < wall and p[8] >= 850 and p[3] > 190]
    if not ground:
        raise ValueError("missing a ground launch at the low ceiling")
    take = ground[-1][1] + 1
    for j, p in enumerate(rows):
        if p[1] > take:
            p[1] = start + round(group["points"][j][1]-origin)
    plateau = min(rows, key=lambda p: abs(p[1]-wall))[4]
    brake = next(p[1] for p in rows if p[4] >= plateau)
    exit_pose = next(p for p in rows if p[4] >= plateau+52 and p[8] >= 750)
    target = exit_pose[1]
    xs = [p[2] for p in rows if abs(p[1]-target) <= 12 and p[8] >= 750]
    planner.add("beam", "4-2 underground", rows, width=84, end=take+5)
    return rows, dict(method="clip", name="4-2 low ceiling", through=take-8,
                      take=[take-3, take+3], reverse=[brake-5, brake+3], end=target,
                      scroll=exit_pose[4], min_x=plateau+112, coins=exit_pose[5],
                      screen_x=round(median(xs)))


def climb(planner, group):
    """Identify the last two jumps before the down pipe into the upper warp."""
    rows, clip = ceiling(planner, group)
    scroll = rows[-1][4]
    entry = next(p[1] for p in rows if p[4] >= scroll) + 2
    last = [p for p in rows if entry-150 < p[1] < entry and p[8] >= 800]
    low = max((p[1] for p in last if p[3] >= 190), default=None)
    if not low:
        raise ValueError("missing the landing before the two jumps to the pipe")
    high = max((p for p in last if low+30 < p[1] < entry-42), key=lambda p: p[3])[1]
    turns = [[t-6, t+8, "ACCEL"] for t in (low, high)]
    expect = [[t+2, t+11, "face", 2, 26] for t in (low, high)]
    approach = dict(method="beam", name="4-2 approach", targets=rows, width=96, end=entry-24,
                    windows=turns, facing=6, destination=47, offset=1, expect=expect)
    timer = group["events"]["timer"][-1][1]
    exit_job = dict(method="pipe", name="4-2 pipe", end=entry, scroll=scroll, destination=47, timer=timer)
    # Rounding a detected sprite a pixel differently can change the exit
    # subpixel and miss the pipe hundreds of ticks later. Keep the measured
    # scroll, timer and destination fixed while testing the neighbours.
    for shift in (0, -1, 1, -2, 2):
        try:
            planner.chain(dict(clip, screen_x=clip["screen_x"]+shift), approach, exit_job)
            return
        except ValueError as error:
            if not shift:
                original = error
    raise original


def platforms(planner, group, world):
    """Search above the visible ceiling, then require the observed warp."""
    start, rows = planner.room(group)
    edge = rows[-1][4]
    top = [p for p in rows if p[4] >= edge - 57 and p[8] >= 740 and p[3] <= 47]
    if not top:
        raise ValueError("upper warp has no measured staircase jump")
    launch = top[0][1]
    emerge = next((p[1] for p in rows if p[1] > launch + 17 and p[8] > 0 and p[2] > 155), None)
    if emerge is None:
        raise ValueError("no reappearance in the warp room")
    planner.add("beam", "4-2 platforms", rows, width=55, end=launch+7)
    planner.add("upper", "4-2 warp", rows, through=launch-1,
                hidden=[launch+11, emerge-4], reverse=[emerge-17, emerge+17], world=world)


def slide(planner, group):
    """Find the start of the ordinary flag slide and the preceding point total."""
    _, rows = planner.room(group)
    award = scene_end(rows)
    enter = next(p[1] for p in rows if p[4] >= award[4])
    before = [p for p in rows if p[1] < enter and 0 <= p[6] < award[6]]
    if not before or award[1]-enter < 25:
        raise ValueError("expected a sliding flag")
    score = before[-1][6]
    since = next(p[1] for p in before if p[6] == score)
    name = "8-1 to flag"
    planner.add("beam", name, rows, width=56, end=enter+16, mode="score",
                points_after=since+15, points=score, points_stop=enter-3,
                goals=[[enter, enter+6, 4, 35]])
    c = planner.cursor.current
    if c[14] != 4 or points(c) != score:
        raise ValueError("missed the score or slide in 8-1")


def battlements(planner, group):
    """Re-anchor 8-3 after the gap in the track above the top of the picture."""
    start, rows = planner.room(group)
    award = scene_end(rows)
    hit = award[1]
    slow = trough(rows, start+(hit-start)//2, hit-130, 24)
    origin = group["points"][anchor(group)][1]
    delta = drift(group, rows, start, slow-114, slow-38)
    baseline = median(p[1]-p[4]/2.5 for p in rows if slow+30 < p[1] < hit-120)
    for p, q in zip(rows, group["points"]):
        if p[1] < slow-37:
            continue
        if slow+25 <= p[1] <= hit-94:
            p[1] = round(baseline + delta + p[4]/2.5)
        else:
            p[1] = start + round(q[1]-origin) + delta
    planner.add("beam", "8-3 opening", rows, width=52, end=slow-85, mode="score")
    planner.add("beam", "8-3 middle", rows, width=144, end=hit-88,
                windows=[[slow-48, slow+20, "WALK"]], mode="score")
    planner.add("beam", "8-3 stairs", rows, width=104, end=hit-9,
                windows=[[hit-96, hit-52, "ACCEL"]], through=hit-99)
    planner.add("pole", "8-3 award", rows, score=award[6], timer=award[7])

# A hypothesis about the order of rooms, never about input or source times.
# Index 3 and 6 are the game's automatic walks to the underground pipes.
ORDER = (11, 11, 11, 12, 12, 41, 42, 42, 42, 81, 82, 83, 84, 84, 84, 84, 84)


def solve(planner, scenes):
    """A bounded search for the two-warp route. Allow complete early splits."""
    from . import smb_castle, smb_launchers, smb_sparse

    observed = tuple(g["level"] for g in scenes)
    if len(observed) not in (3, 5, 6, 9, 10, 11, 12, 17) or observed != ORDER[:len(observed)]:
        raise ValueError(f"unsupported scene order {observed}, expected two-warp SMB route")
    if smb_sparse.eligible(scenes):
        return smb_sparse.prepare(planner, scenes)
    steps = [opening, bonus, flag, None, underground, flag, None, climb, platforms, slide,
             smb_launchers.finish, battlements, smb_castle.first, smb_castle.wall,
             smb_castle.turn, smb_castle.swim, smb_castle.bridge]
    for i, (step, scene) in enumerate(zip(steps, scenes)):
        if step is None:
            continue
        try:
            if step is platforms:
                world = scenes[i+1]["level"] // 10 if i+1 < len(scenes) else 8
                step(planner, scene, world)
            else:
                step(planner, scene)
        except (StopIteration, IndexError, ValueError) as exc:
            context = f"{scene['level']} at pictures {scene['span']}"
            problem = str(exc) or "missing a visual landmark"
            raise ValueError(f"automatic route stopped in {context}: {problem}") from exc


def automatic(lift, scenes, progress=None):
    planner = Planner(lift, progress)
    solve(planner, scenes)
    return planner.export()
