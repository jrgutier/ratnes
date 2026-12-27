"""Compare split times and the inputs of several movies, optionally aligned at each split."""
import tempfile

from . import movies, snapshots
from .emulator import Unjudged, ordered_replays


def compare(emulator, rom, paths, category, *, breakdown=False, jobs=1, state_at=()):
    """One dict for each movie. All but the first say how they differ from the first."""
    out = []
    first = None

    def attempt(path):
        return measure(emulator, rom, path, category, breakdown, state_at)

    for row, frames, states in ordered_replays(attempt, paths, jobs):
        if state_at:
            if first is None:
                reference = states
            other = reference if first and row["region"] == first[0]["region"] else {}
            row["states"] = {name: snapshots.describe(states.get(name), other.get(name)) for name in state_at}
        if first is None:
            first = row, frames
        else:
            against(row, frames, *first)
            if breakdown and row["segments"] and first[0]["segments"]:
                align(row, frames, *first)
        out.append(row)
    return out


def measure(emulator, rom, path, category, breakdown, state_at):
    row = {"problem": None, "region": None, "power-on": None, "frames": None, "splits": None, "interval": None}
    if breakdown:
        row["segments"] = None
    if state_at:
        row["state-problem"] = None
    try:
        info = emulator.movie_info(path)
        row["region"] = info["region"]
        row["power-on"] = {key: value for key, value in info.items() if key.startswith("power-on.")}
        with tempfile.TemporaryDirectory(prefix="ratnes_speedrun_") as folder:
            movie = movies.parse(emulator.canonical_movie(path, folder))
        replay = emulator.replay(rom, path, info["region"], category.splits, category.start, category.end,
                                 frame_starts=bool(movie.events))
        if replay.refused:
            raise Unjudged(replay.refused)
    except (Unjudged, movies.MovieError) as err:
        row["problem"] = str(err)
        return row, None, {}
    row["frames"] = replay.totals["frames"]
    row["splits"] = {name: split_row(replay, category, name) for name in category.splits}
    if breakdown:
        order = list(category.splits)
        row["segments"] = [segment(replay.splits, a, b) for a, b in zip(order, order[1:])]
    if replay.interval is not None:
        row["interval"] = {"frames": replay.interval.frames, "master": replay.interval.master,
                           "time": replay.interval.time}
    try:
        states = snapshots.collect(emulator, rom, path, info["region"], replay.splits, state_at)
    except Unjudged as err:
        row["state-problem"] = str(err)
        states = {}
    return row, movies.timeline(movie, replay.starts, replay.totals["cycles"]), states


def segment(splits, start, end):
    """A half-open range of actual frame boundaries, including end-of-frame splits."""
    a, b = splits.get(start), splits.get(end)
    part = {"from": start, "to": end, "problem": None, "difference": None, "input-ranges": None}
    if a is None or b is None:
        part["problem"] = "missing split"
    elif b.boundary < a.boundary or b.master < a.master:
        part["problem"] = "splits out of order"
    else:
        part.update(begin=a.boundary, stop=b.boundary, frames=b.boundary - a.boundary, master=b.master - a.master)
    return part


def align(row, frames, first, first_frames):
    for part, ref in zip(row["segments"], first["segments"]):
        if part["problem"] or ref["problem"] or row["region"] != first["region"]:
            continue
        part["difference"] = {key: part[key] - ref[key] for key in ("frames", "master")}
        part["input-ranges"] = input_ranges(first_frames, ref, frames, part)


def input_ranges(first, ref, frames, part):
    """Compare equal offsets from the two segment starts. Preserve an unmatched tail separately."""
    common = min(ref["frames"], part["frames"])
    a, b = ref["begin"], part["begin"]
    different = (i for i in range(common) if first[a + i] != frames[b + i])
    ranges = []
    for i, j in movies.stretches(different):
        ranges.append({"offset": i, "frames": j - i + 1, "first": a + i, "this": b + i,
                       "first-input": describe(first[a + i]), "this-input": describe(frames[b + i])})
    if ref["frames"] != part["frames"]:
        ranges.append({"offset": common, "frames": abs(part["frames"] - ref["frames"]),
                       "first": a + common if ref["frames"] > common else None,
                       "this": b + common if part["frames"] > common else None})
    return ranges


def split_row(replay, category, name):
    """When a split happened, counted from the start of the interval, or None.

    `since-start` is None if the start itself did not happen.
    """
    split = replay.splits.get(name)
    if split is None:
        return None
    row = {"frame": split.frame, "master": split.master, "since-start": None}
    start = replay.splits.get(category.start)
    if start is not None:
        row["since-start"] = {"frames": split.boundary - start.boundary, "master": split.master - start.master}
    return row


def against(row, frames, first, first_frames):
    """Adds how a movie differs from the first: each split's time since the start, and the input."""
    row["difference"] = {}
    row["first-different-input"] = None
    row["input"] = None
    if frames is None or first_frames is None:
        return
    for name, split in row["splits"].items():
        other = first["splits"][name]
        if split and other and split["since-start"] and other["since-start"]:
            row["difference"][name] = {key: split["since-start"][key] - other["since-start"][key]
                                       for key in ("frames", "master")}
    k = movies.first_difference(first_frames, frames)
    if k is not None:
        row["first-different-input"] = {"frame": k, "first": describe(first_frames[k]), "this": describe(frames[k])}
        row["input"] = "differs"
    elif len(frames) != len(first_frames):
        row["input"] = "longer" if len(frames) > len(first_frames) else "shorter"
    else:
        row["input"] = "same"


def describe(spans):
    """A frame's input as in a movie: both controllers, then r and p, and the cycle of any later change."""
    out = []
    for span in spans:
        text = movies.written(span.pads) + (" reset" if span.reset else "") + (" power" if span.power else "")
        out.append("%s at cycle +%d" % (text, span.offset) if span.offset else text)
    return ", then ".join(out)
