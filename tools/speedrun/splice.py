"""Try joining the opening of one movie to the rest of a second movie."""
from collections import defaultdict
from pathlib import Path
import re
import tempfile

from . import checkpoints, movies, retime, shift


def compatible(first, donor):
    for key in ("region", "port0", "port1", "port2", "microphone", "fds"):
        if first.header.get(key, "0") != donor.header.get(key, "0"):
            raise movies.MovieError("the movies disagree on " + key)
    for key in ("rom-sha256", "rom-md5"):
        if key in first.header and key in donor.header and first.header[key] != donor.header[key]:
            raise movies.MovieError("the movies disagree on " + key)


def changes(frames, donor, window, offsets):
    first, last = window
    if not 0 <= first <= last <= len(frames):
        raise movies.MovieError("window must be an ordered pair of input boundaries in the movie")
    if any(first + d < 0 or last + d >= len(donor) for d in offsets):
        raise movies.MovieError("the shifted window must fit inside the donor movie")
    if not all(map(retime.ordinary, frames[first:])) or not all(map(retime.ordinary, donor[first + min(offsets):])):
        raise movies.MovieError("cannot splice across reset, power or other console commands")
    yield None, None, 0
    for d in offsets:
        # Moving the join by one changes exactly one frame. Once the aligned
        # tails agree all the way to the end, the original already covers them.
        stop = len(frames) + 1
        if len(frames) + d == len(donor):
            stop -= 1
            while stop > first and frames[stop - 1] == donor[stop - 1 + d]:
                stop -= 1
        for i in range(first, min(stop, last + 1)):
            if i == first or frames[i - 1] != donor[i - 1 + d]:
                yield i, i + d, d


def matching(frames, donor, left, right, report):
    """Keep the first matching cut for each distinct input stream."""
    by_key = defaultdict(list)
    for j, key in right:
        by_key[key].append(j)
    # A join on this diagonal may be identical to the original.
    aligned = len(donor) - len(frames)
    same = len(frames)
    while same > 0 and same + aligned > 0 and frames[same - 1] == donor[same - 1 + aligned]:
        same -= 1
    yield None, None, 0
    previous = {}
    for i, key in left:
        for j in by_key.get(key, ()):
            report["eligible"] += 1
            d = j - i
            if d == aligned and i >= same:
                continue
            last = previous.get(d)
            previous[d] = i
            # With a fixed offset the two cuts differ only in the intervening
            # frames. Even cuts with no matching boundary in between can tie.
            if last is None or frames[last:i] != donor[last + d:j]:
                yield i, j, d
    report["offsets"] = sorted(previous)


def aligned_changes(emulator, rom, region, base, other, lines, tail, window, target, addresses, report):
    if not 0 <= window[0] <= window[1] <= len(base.frames):
        raise movies.MovieError("the opening window must fit the input boundaries")
    if not 0 <= target[0] <= target[1] < len(other.frames):
        raise movies.MovieError("the donor window must fit the donor frames")
    if not re.fullmatch(r"[0-9a-fA-F]{1,4}(?:\+[0-9a-fA-F]{1,4})*", addresses):
        raise movies.MovieError("--match-ram needs hexadecimal addresses joined with +")
    cells = [int(c, 16) for c in addresses.split("+")]
    if max(cells) >= 2048 or len(set(cells)) != len(cells):
        raise movies.MovieError("--match-ram needs distinct RAM addresses 0000..07FF")
    if not all(map(retime.ordinary, base.frames)) or not all(map(retime.ordinary, other.frames)):
        raise movies.MovieError("--match-ram requires movies without console commands")
    pairs = (window[1] - window[0] + 1) * (target[1] - target[0] + 1)
    report.update({"eligible": 0, "match-ram": cells, "donor-window": target, "pairs": pairs})
    with tempfile.TemporaryDirectory(prefix="ratnes_join_") as folder:
        first, second = Path(folder) / "opening.rnm", Path(folder) / "donor.rnm"
        first.write_bytes("\n".join(lines).encode())
        second.write_bytes("\n".join(tail).encode())
        left = checkpoints.boundaries(emulator, rom, first, region, window, cells)
        right = checkpoints.boundaries(emulator, rom, second, region, target, cells)
        yield from matching(base.frames, other.frames, left, right, report)


def search(emulator, rom, movie, category, *, donor, window, offsets, jobs, tie, save,
           store=None, shard=None, screen=None, donor_window=None, match_ram=None):
    base, lines, pos = shift.edit_source(emulator, movie, "splice")
    other, tail, at = shift.edit_source(emulator, donor, "splice")
    compatible(base, other)
    if not pos or not at:
        raise movies.MovieError("splice needs at least one frame in each movie")
    if (donor_window is None) != (match_ram is None):
        raise movies.MovieError("use --donor-window and --match-ram together")
    report = {"window": window, "donor": str(donor)}
    if donor_window is not None:
        edits = aligned_changes(emulator, rom, category.region, base, other, lines, tail,
                                window, donor_window, match_ram, report)
    else:
        offsets = list(dict.fromkeys(offsets or [0]))
        edits = changes(base.frames, other.frames, window, offsets)
        report.update({"offsets": offsets, "eligible": (window[1] - window[0] + 1) * len(offsets)})
    # Joining at the boundary after the last input extends an unfinished run.
    pos.append(pos[-1] + 1)

    def candidate(change):
        join, start, _ = change
        output = lines if join is None else lines[:pos[join]] + tail[at[start]:]
        return "\n".join(output).encode("utf-8")

    return shift.sweep(emulator, rom, category, edits, candidate, report, jobs, tie, save, store, shard, screen)
