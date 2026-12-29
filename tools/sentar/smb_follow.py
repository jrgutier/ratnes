"""Bounded search over room exits and title phase on a continuous SMB path.

Keep several possible transition times until observations on the far side
separate them. A failed continuation can discard a branch. A phase change
requires replay from power-on, including checking every earlier exit.
"""
from __future__ import annotations

from collections import Counter
from typing import NamedTuple

from . import smb_countdown
from .smb_beam import advance, camera, start_game
from .smb_tempo import transition
from .smb_track import Miss, track, valid

DELAYS = list(range(26, 490, 21))  # Same title-phase family as smb_launchers


def split(job, targets):
    """Slice by scene. Scroll in the plan can be relative or re-registered."""
    parts = []
    i = 0
    for room in job["rooms"]:
        end = i+room["size"]
        rows = [p[:] for p in targets[i:end]]
        base = rows[0][4]
        for p in rows:
            p[4] -= base
        signals = [v for v in job["signals"] if rows[0][1]-1 <= v[0] <= rows[-1][1]+1]
        parts.append((dict(room, width=job["width"], signals=signals), rows))
        i = end
    for (a, _), (b, pic) in zip(parts, parts[1:]):
        if a["goal"] == "pipe":
            entry = b["first"]
            a["future"] = b["level"], [[p[1], p[4]] for p in pic[entry:entry+24]]
    return parts


def replay(lift, seed, path, parts, reports):
    """Changing the start delay must not invalidate any previous milestone."""
    state, prev = seed, 0
    for (room, targets), report in zip(parts, reports):
        at = report["accepted"]
        state = advance(lift, state, path[prev:at])
        if not valid(state, room):
            raise Miss(f"changed title phase missed {room['level']} exit at {at}")
        if room["goal"] == "axe" and abs(camera(state)-report["base"]-targets[-1][4]) > 4:
            raise Miss("ending scroll differs from the recording")
        hint = report.get("countdown")
        if hint and ("rejoined" in hint or hint["before"] == hint["target"]):
            counted = advance(lift, state, path[at:hint["target"]])
            if not smb_countdown.bonus(counted, room):
                raise Miss(f"lost time bonus in {room['level']} at {hint['target']}")
            if "rejoined" in hint and camera(counted) != hint["scroll"]:
                raise Miss(f"changed scroll during time bonus in {room['level']}")
        prev = at
    if prev != len(path):
        raise Miss("incomplete power-on path")
    return state


def register(lift, seed, start, job, targets):
    try:
        origin, state = transition(lift, seed, start-1, job["level"])
    except ValueError as exc:
        raise Miss(str(exc)) from exc
    if not start <= origin < job["end"]:
        raise Miss("entry outside the measured interval")
    base = camera(state)
    rows = [p[:4]+[base+p[4]]+p[5:] for p in targets]
    return rows, base


def phase_probe(lift, state, history, room, rows, marks):
    """Use a short prefix to rank title phases. Later check every sighting."""
    from .smb_route import phase
    if len(marks) < 4:
        return None
    prefix = marks[:8]
    stop = prefix[-1][0]
    if not len(history) < prefix[0][0] <= stop < room["end"]:
        raise Miss("launcher track outside the room")
    portion = track(lift, state, len(history)+1, room, rows, until=stop)
    try:
        delay, trial = phase(lift, history+portion, dict(marks=prefix, delays=DELAYS))
    except ValueError as exc:
        raise Miss(str(exc)) from exc
    best = min(trial["trials"], key=lambda r: r["loss"])
    if sum(d is not None and abs(d) <= 4 for d in best["residuals"]) < 3:
        raise Miss("insufficient projectile agreement for title phase")
    return delay, dict(through=stop, **trial)


def confirm(lift, delay, path, marks):
    """Rank with the entire generated path, including late launcher tracks."""
    from .smb_route import phase
    try:
        winner, trial = phase(lift, path, dict(marks=marks, delays=DELAYS))
    except ValueError as exc:
        raise Miss(str(exc)) from exc
    best = min(trial["trials"], key=lambda r: r["loss"])
    matches = sum(d is not None and abs(d) <= 4 for d in best["residuals"])
    if winner != delay or matches < max(3, len(marks)//2):
        raise Miss("later projectile sightings do not corroborate the start phase")
    return dict(matched=matches, total=len(marks), **trial)


def recheck(lift, initial, delay, path, track, report):
    """Check earlier gates and projectile evidence after changing the movie."""
    from .smb_route import phase
    job, targets = track
    replay(lift, initial, path, split(job, targets), report["rooms"])
    result = dict(exits=len(report["rooms"]))
    if job["marks"]:
        _, trial = phase(lift, path, dict(marks=job["marks"], delays=[delay]))
        residuals = trial["trials"][0]["residuals"]
        matched = sum(d is not None and abs(d) <= 4 for d in residuals)
        if matched < report["phase"]["full"]["matched"]:
            raise Miss("motion refinement lost projectile evidence")
        result.update(matched=matched, residuals=residuals)
    return result


class Branch(NamedTuple):
    state: bytes
    delay: int
    path: bytes
    reports: list[dict]
    phase: dict


class Search:
    """A bounded tree of generated prefixes, never a user supplied checkpoint."""
    def __init__(self, lift, job, targets):
        self.lift = lift
        self.parts = split(job, targets)
        self.marks = job["marks"]
        self.visits = Counter()
        self.rejected = []
        self.comparisons = []

    def solve(self, delay):
        seed, _ = start_game(self.lift, delay)
        result = self.walk(seed, delay, b"", [], {})
        if not result:
            last = max(self.rejected, key=lambda r: r["room"])
            raise ValueError(f"no sparse route in {last['level']} at pictures {last['pictures']}: "
                             f"{last['reason']}")
        delay, path, reports, phase = result
        seed, _ = start_game(self.lift, delay)
        final = replay(self.lift, seed, path, self.parts, reports)
        path = smb_countdown.refine(self.lift, seed, path, self.parts, reports, self.marks)
        if replay(self.lift, seed, path, self.parts, reports) != final:
            raise Miss("flag refinement changed the terminal state")
        stats = dict(rooms=reports, rejected=self.rejected, phase=phase, comparisons=self.comparisons,
                     visits=[self.visits[i] for i in range(len(self.parts))])
        return delay, path, stats

    def expand(self, state, delay, path, reports, phase):
        depth = len(reports)
        if self.visits[depth] >= 6:
            return []
        self.visits[depth] += 1
        room, targets = self.parts[depth]
        start = len(path)+1
        try:
            rows, base = register(self.lift, state, start, room, targets)
            if room["level"] == 82 and self.marks:
                trial = phase_probe(self.lift, state, path, room, rows, self.marks)
                if trial:
                    delay, early = trial
                    seed, _ = start_game(self.lift, delay)
                    state = replay(self.lift, seed, path, self.parts, reports)
                    rows, base = register(self.lift, state, start, room, targets)
                    phase = dict(early=early)
            exits = track(self.lift, state, start, room, rows)
            if room["goal"] == "flag":
                exits = exits[:1]
            if room["level"] == 82 and phase:
                phase["full"] = confirm(self.lift, delay, path+exits[0][0], self.marks)
        except Miss as exc:
            self.rejected.append(dict(room=depth, level=room["level"], after=len(path),
                                      pictures=[targets[0][0], targets[-1][0]], reason=str(exc)))
            return []
        children = []
        for keys, summary in exits:
            current = advance(self.lift, state, keys)
            report = dict(summary, base=base, goal=room["goal"], level=room["level"],
                          exits=len(exits))
            children.append(Branch(current, delay, path+keys, reports+[report], phase))
        return children

    def choices(self, children):
        """After a difficult recovery, check a competing entrance too.

        The cheaper exit can make the next room much harder to explain.
        Compare both rooms together before committing to the first path
        that reaches the next gate. Reuse the generated continuations.
        """
        choices = [(child, None) for child in children]
        if len(children) < 2 or len(children[0].reports) == len(self.parts):
            return choices
        first = self.expand(*children[0])
        choices[0] = children[0], first
        if not first or not first[0].reports[-1]["recovered"]:
            return choices
        second = self.expand(*children[1])
        choices[1] = children[1], second
        if second:
            costs = [round(sum(v["loss"] for v in branch[0].reports[-2:]), 5)
                     for branch in (first, second)]
            winner = int(costs[1] < costs[0])
            self.comparisons.append(dict(room=len(children[0].reports)-1,
                                         exits=[len(c.path) for c in children[:2]],
                                         losses=costs, preferred=winner))
            if winner:
                choices[0], choices[1] = choices[1], choices[0]
        return choices

    def walk(self, state, delay, path, reports, phase, prepared=None):
        depth = len(reports)
        if depth == len(self.parts):
            return delay, path, reports, phase
        children = self.expand(state, delay, path, reports, phase) if prepared is None else prepared
        for node, following in self.choices(children):
            result = self.walk(*node, prepared=following)
            if result:
                return result
            # Backtrack at most two rooms. Give a late failure priority
            # over enumerating every near-tie early in a long recording.
            deepest = max(self.visits)
            if deepest > depth+2 or (deepest > depth+1 and self.visits[deepest] >= 6):
                break
        return None
