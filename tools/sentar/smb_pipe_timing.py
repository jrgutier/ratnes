"""Test a relative sound offset against two consecutive pipe rooms.

No isolated timing can win. A proposal requires agreement across other
exits, a stronger fit to the background and a playable continuation that
rejoins every byte of the original lift before the subsequent room.
"""
from __future__ import annotations

from collections import Counter
from statistics import median

from .smb_beam import BRAKE, camera, sprite, world_x
from .smb_search import A, B, CHANGES, DOWN, RUN
from .smb_tempo import active
from .smb_track import Miss, pipe_scroll, score, scroll_error, track, valid


def predictions(delays, rooms):
    # If the time of j minus that of i is d, fixing j predicts i at
    # j-d. The event being estimated never votes for its own timestamp.
    votes = [[] for _ in rooms]
    for i, j, d, _ in delays:
        votes[i].append(rooms[j]["accepted"]-d)
        votes[j].append(rooms[i]["accepted"]+d)
    for i, values in enumerate(votes):
        if len(values) < 4:
            continue
        center = median(values)
        nearby = [v for v in values if abs(v-center) <= .32]
        if len(nearby) >= max(4, .7*len(values)):
            yield i, dict(estimate=round(median(nearby), 4), support=len(nearby), pairs=len(values))


def prune(candidates, width):
    """Reserve space for different player positions relative to the camera."""
    ranked = sorted(candidates.values(), key=lambda v: v[0])
    front, extra, counts = [], [], Counter()
    for branch in ranked:
        c = branch[1]
        cell = world_x(c)-camera(c), c[0x400] >> 6, c[0x57] >> 2
        counts[cell] += 1
        if counts[cell] <= 2:
            front.append(branch)
        else:
            extra.append(branch)
    return (front+extra)[:width]


def directions(lift, front, t, old, pads, room, picture):
    """Keep the jump schedule and vary braking, coasting and acceleration."""
    candidates = {}
    for value, state, path in front:
        previous = path[-1] if path else pads[t-2]
        for direction in (RUN, B, BRAKE):
            pad = direction | (pads[t-1] & A)
            c = lift.step(state, pad)
            if c[14] != 8 or c[0x770] != 1 or (old[14] == 8 and c[255] != old[255]):
                continue
            cost = value+.32*CHANGES[pad^previous]+.01*(pad != pads[t-1])
            if picture:
                obs, later = picture
                error = scroll_error(c, obs)
                if error > 2:
                    continue
                cost += score(c, obs, room["mode"], later)+15*(error != 0)
            key = world_x(c), c[0x400], c[0x57], camera(c), c[0x705] >> 6, c[0xce], c[0x416]
            if key not in candidates or cost < candidates[key][0]:
                candidates[key] = cost, c, path+bytes([pad])
    return candidates


def enter(lift, front, goal, tick, pictures, target):
    """Score the entire descent before merging paths at the same exit."""
    best = None
    for value, state, path in front:
        if best and value >= best[0]:
            break
        for pad in (DOWN | B, DOWN, DOWN | RUN, DOWN | BRAKE):
            c = lift.step(state, pad)
            if c[14] != 3 or not valid(c, goal) or c[0x750] != target:
                continue
            tail = pipe_scroll(lift, c, tick, goal["end"], pictures)
            if tail["pictures"] < 5 or tail["worst"]:
                continue
            best = value, path+bytes([pad]), c, tail
            break
    return best


def approach(lift, pads, states, room, rows, first, tick, destination):
    pictures = {p[1]: (p, q) for p, q in zip(rows, rows[1:]+rows[-1:])}
    front = [(0., states[first-1], b"")]
    for t in range(first, tick):
        proposals = directions(lift, front, t, states[t], pads, room, pictures.get(t))
        if not proposals:
            return None
        front = prune(proposals, 1024)
    front.sort(key=lambda v: v[0])
    return enter(lift, front, room, tick, pictures, destination)


def fit(states, start, rows):
    """Only compare common recording times. Clip isolated pose outliers."""
    scroll, pose, count = 0, 0., 0
    for p in rows:
        i = p[1]-start
        if not 0 <= i < len(states):
            continue
        c = states[i]
        scroll += min(4, scroll_error(c, p))
        if p[8] >= 700 and 7 <= p[3] <= 198 and c[14] == 8:
            x, y = sprite(c)
            pose += min(6., max(abs(x-p[2]), abs(y-p[3])))
            count += 1
    return dict(scroll=scroll, pose=round(pose, 3), count=count)


def improves(old, new):
    # A better descent cannot excuse drift in the next scene.
    if new[0]["scroll"] >= old[0]["scroll"] or new[1]["scroll"] > old[1]["scroll"]:
        return False
    for before, after in zip(old, new):
        if after["count"]+1 < before["count"]:
            return False
        if after["pose"] > before["pose"] + max(2., .5*before["count"]):
            return False
    return True


class Pair:
    def __init__(self, lift, pads, states, index, parts, rooms):
        self.lift, self.pads, self.states = lift, pads, states
        self.current, self.following = rooms[index:index+2]
        self.exit = self.current["accepted"]
        self.next = self.following["accepted"]
        self.limit = min(rooms[index+2]["origin"]-1, self.next+500, len(pads))
        self.first = max(self.current["origin"]+1, self.exit-114, 2)
        self.room, self.other = parts[index][0], parts[index+1][0]
        self.rows = [[p[:4]+[p[4]+room["base"]]+p[5:] for p in rows]
                     for (_, rows), room in zip(parts[index:index+2], rooms[index:index+2])]
        self.before = self.measure(states[self.first:self.limit+1])

    def measure(self, states):
        return [fit(states, self.first, r) for r in self.rows]

    def continuation(self, trail, tick):
        """A player still inside a pipe at the desired time may have entered early."""
        origin = None
        for t, c in enumerate(trail, self.first):
            if t <= tick:
                continue
            if origin is None and active(c):
                if camera(c) != self.following["base"]:
                    return None
                origin = t
            if origin is not None and t < self.next and c[14] in (2, 3):
                return None
        old = self.states[self.next]
        if (trail[-1][14], trail[-1][255]) != (old[14], old[255]):
            return None
        return origin

    def compare(self, path, tick, report):
        """Return the following entrance time only for a strictly better continuation."""
        start = self.first
        if len(path) != self.next-start+1:
            return None
        state = self.states[start-1]
        trail = []
        for t, pad in enumerate(path, start):
            state = self.lift.step(state, pad)
            if (state[0xff] == 128) != (self.states[t][0xff] == 128):
                return None
            if t == tick and state[0xff] != self.states[self.exit][0xff]:
                return None
            trail.append(state)
        origin = self.continuation(trail, tick)
        if origin is None or not valid(state, self.other):
            return None
        for t in range(self.next, self.limit+1):
            if state == self.states[t]:
                report["rejoin"] = t
                break
            if t < self.limit:
                state = self.lift.step(state, self.pads[t])
                trail.append(state)
        else:
            return None
        trail.extend(self.states[t+1:self.limit+1])
        report["fit"] = self.measure(trail)
        if improves(self.before, report["fit"]):
            return origin
        return None

    def choices(self, tick, prefix, state):
        """Prefer the existing continuation. Search again only after a time change."""
        after = bytes(max(0, self.exit-tick))+self.pads[max(self.exit, tick):self.next]
        yield prefix+after, None
        if tick == self.exit:
            return
        try:
            exits = track(self.lift, state, tick+1, self.other, self.rows[1])
        except Miss:
            return
        for path, stats in exits:
            if stats["accepted"] == self.next:
                yield prefix+path, stats

    def attempt(self, tick, info):
        result = approach(self.lift, self.pads, self.states, self.room, self.rows[0],
                          self.first, tick, self.states[self.exit][0x750])
        note = dict(entry=tick, trials=[])
        info["attempts"].append(note)
        if not result:
            return False
        _, prefix, state, tail = result
        for path, stats in self.choices(tick, prefix, state):
            outcome = dict(searched=bool(stats))
            note["trials"].append(outcome)
            origin = self.compare(path, tick, outcome)
            if origin is None:
                continue
            self.pads[self.first-1:self.next] = path
            self.current.update(accepted=tick, pipe_scroll=tail)
            if stats:
                self.following.update(stats)
            self.following["origin"] = origin
            info.update(selected=tick, rejoined=outcome["rejoin"])
            return True
        return False


def refine(lift, seed, path, parts, rooms, marks, delays):
    hints = list(predictions(delays, rooms))
    if not hints:
        return path
    attempts, through = 0, 0
    pads, states = bytearray(path), [seed]
    for key in pads:
        states.append(lift.step(states[-1], key))
    for i, hint in hints:
        r = rooms[i]
        at, expected = r["accepted"], round(hint["estimate"])
        r["pipe_sound"] = dict(hint, original=at)
        if i+2 >= len(rooms) or i < through or attempts >= 3:
            continue
        if not 1 <= abs(at-expected) <= 2 or abs(expected-hint["estimate"]) > .32:
            continue
        if states[at][14] != 3 or not r.get("pipe_scroll", {}).get("loss"):
            continue
        if rooms[i+1]["goal"] != "pipe" or parts[i][0]["mode"] != "score":
            continue
        pair = Pair(lift, pads, states, i, parts, rooms)
        if pair.first >= min(expected, at) or any(pair.first <= t <= pair.limit for t, *_ in marks):
            continue
        attempts += 1
        result = r["pipe_sound"]
        result.update(first=pair.first, before=pair.before, attempts=[])
        if pair.attempt(expected, result) or pair.attempt(at, result):
            through = i+2
    return bytes(pads)
