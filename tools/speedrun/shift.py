"""Adjust a hold or either of its edges, judging every candidate by a category."""
import hashlib
from pathlib import Path
import tempfile

from . import checkpoints, movies, trials, verdict
from .emulator import Unjudged, ordered_replays


def offsets(frames, pad, button, frame, radius, edge):
    """Return a half-open press and offsets that keep it separate from other presses."""
    def held(i):
        return frames[i].pads[pad - 1] & movies.BIT[button]

    if not 0 <= frame < len(frames) or not held(frame):
        raise movies.MovieError("controller %d does not hold %s on frame %d" % (pad, button, frame))
    start, stop = frame, frame + 1
    while start and held(start - 1):
        start -= 1
    while stop < len(frames) and held(stop):
        stop += 1
    low, high = 0, 0
    while low > -radius and start + low > 0:
        if start + low > 1 and held(start + low - 2):
            break
        low -= 1
    while high < radius and stop + high < len(frames):
        if stop + high + 1 < len(frames) and held(stop + high + 1):
            break
        high += 1
    # A moving edge can shrink the hold down to a single frame.
    if edge == "press":
        high = min(radius, stop - start - 1)
    elif edge == "release":
        low = max(-radius, start + 1 - stop)
    return start, stop, range(low, high + 1)


def selections(frames, pad, button, frame, window, radius, edge):
    if window is None:
        return [offsets(frames, pad, button, frame, radius, edge)]
    first, last = window
    if not 0 <= first <= last < len(frames):
        raise movies.MovieError("window must be an ordered pair of frame numbers in the movie")
    mask = movies.BIT[button]
    holds = []
    for i in range(first, last + 1):
        if frames[i].pads[pad - 1] & mask and (not i or not frames[i - 1].pads[pad - 1] & mask):
            holds.append(offsets(frames, pad, button, i, radius, edge))
    if not holds:
        raise movies.MovieError("no press of %s on controller %d begins in the window" % (button, pad))
    return holds


def changes(holds):
    """Try one edit at a time. Replay the unchanged movie just once."""
    for index, (start, stop, options) in enumerate(holds):
        for offset in options:
            if offset or index == 0:
                yield start, stop, offset


def move(lines, positions, pad, button, start, stop, offset, edge):
    """Change a single column. Keep every other field, including reset and power."""
    out = lines.copy()
    column = movies.BUTTONS.index(button)
    begin = start if edge == "release" else start + offset
    end = stop if edge == "press" else stop + offset
    for i in range(min(start, begin), max(stop, end)):
        was = start <= i < stop
        now = begin <= i < end
        if was != now:
            fields = lines[positions[i]].split(" ")
            buttons = list(fields[pad + 1])
            buttons[column] = button if now else "."
            fields[pad + 1] = "".join(buttons)
            out[positions[i]] = " ".join(fields)
    return "\n".join(out).encode("utf-8")


def result(change, receipt, category, tie):
    start, stop, offset = change
    part = receipt["interval"]
    row = {"begin": start, "stop": stop, "offset": offset,
           "verdict": receipt["verdict"], "reasons": receipt["reasons"],
           "movie-sha256": receipt["movie-sha256"], "frames": None, "master": None,
           "time": None, "tie-master": None}
    if part:
        for key in ("frames", "master", "time"):
            row[key] = part[key]
        if tie:
            split = receipt["splits"][tie]
            if split["happened"]:
                elapsed = split["master"] - receipt["splits"][category.start]["master"]
                if 0 <= elapsed <= part["master"]:
                    row["tie-master"] = elapsed
    return row


def rank(row):
    """Shortest time, then the optional intermediate split, then the smallest change."""
    elapsed = row["tie-master"]
    return row["master"], elapsed is None, elapsed, abs(row["offset"]), row["offset"]


def best(rows):
    if any(row["verdict"] == verdict.INCONCLUSIVE for row in rows):
        return verdict.INCONCLUSIVE, None
    valid = [row for row in rows if row["verdict"] == verdict.VERIFIED]
    if not valid:
        return verdict.REJECTED, None
    return verdict.VERIFIED, min(valid, key=rank)


def edit_source(emulator, movie, command):
    with tempfile.TemporaryDirectory(prefix="ratnes_shift_") as folder:
        text = emulator.canonical_movie(movie, folder)
    parsed = movies.parse(text)
    if parsed.events:
        raise movies.MovieError(command + " requires frame inputs without cycle-stamped events")
    lines = text.split("\n")
    positions = [i for i, line in enumerate(lines) if line.startswith("f ")]
    return parsed, lines, positions


def editable_movie(emulator, movie, command):
    parsed, lines, positions = edit_source(emulator, movie, command)
    return parsed.frames, lines, positions


def judge(emulator, rom, data, category, *, stop_on_miss=False):
    with tempfile.TemporaryDirectory(prefix="ratnes_shift_") as folder:
        path = Path(folder) / "candidate.rnm"
        path.write_bytes(data)
        return verdict.evaluate(emulator, rom, str(path), category, None, 1, stop_on_miss=stop_on_miss)


def save_verified(save, data, winner):
    if hashlib.sha256(data).hexdigest() != winner["movie-sha256"]:
        raise Unjudged("the selected movie changed since verification")
    with open(save, "xb") as f:
        f.write(data)


def search(emulator, rom, movie, category, *, pad, button, frame, radius, jobs,
           window=None, edge="hold", tie=None, save=None, store=None, shard=None, screen=None):
    frames, lines, positions = editable_movie(emulator, movie, "shift")
    holds = selections(frames, pad, button, frame, window, radius, edge)

    def candidate(change):
        return move(lines, positions, pad, button, *change, edge)

    report = {"pad": pad, "button": button, "window": window,
              "begin": holds[0][0] if len(holds) == 1 else None, "stop": holds[0][1] if len(holds) == 1 else None,
              "holds": [{"begin": a, "stop": b} for a, b, _ in holds], "edge": edge}
    return sweep(emulator, rom, category, changes(holds), candidate, report, jobs, tie, save, store, shard, screen)


def sweep(emulator, rom, category, edits, candidate, report, jobs, tie, save, store=None, shard=None, screen=None):
    """Judge whole movies in order. The first zero-offset trial is the original."""
    if tie is not None and tie not in category.splits:
        raise movies.MovieError("unknown split '%s'" % tie)

    def attempt(item):
        change, baseline = item
        data = candidate(change)
        if store and not baseline:
            receipt = store.read(trials.digest(data))
            if receipt is not None:
                return result(change, receipt, category, tie), True
        receipt = judge(emulator, rom, data, category, stop_on_miss=not baseline)
        if store:
            store.publish(trials.digest(data), receipt)
        return result(change, receipt, category, tie), False

    work = trials.partition(edits, shard, report)
    if screen is not None:
        work = checkpoints.select(emulator, rom, category, work, candidate, report, screen)
    results = list(ordered_replays(attempt, work, jobs))
    rows = [row for row, cached in results]
    status, winner = best(rows)
    if store:
        report["reused"] = sum(cached for _, cached in results)
        if winner and any(row is winner and cached for row, cached in results):
            change = winner["begin"], winner["stop"], winner["offset"]
            fresh, _ = attempt((change, True))
            if fresh != winner:
                raise Unjudged("could not reproduce the selected movie")
        if trials.identity(emulator, rom, category) != store.inputs:
            raise Unjudged("the replay inputs changed during the search")
    original = next(row for row in rows if row["offset"] == 0)
    report.update({"category": category.name, "tie-break": tie, "trials": rows, "verdict": status,
                   "best": winner, "saved-frames": None, "saved-master": None})
    if winner and original["verdict"] == verdict.VERIFIED:
        for key in ("frames", "master"):
            report["saved-" + key] = original[key] - winner[key]
    if winner and save:
        data = candidate((winner["begin"], winner["stop"], winner["offset"]))
        save_verified(save, data, winner)
    return report
