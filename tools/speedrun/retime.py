"""Search the effect of moving the rest of both controllers' input together."""
from . import movies, shift


def ordinary(row):
    return not (row.reset or row.power or row.other)


def same_as_original(frames, first, balance, delta):
    """An edit inside a constant run up to and including the second edit cancels out."""
    if balance is None:
        return len(frames)
    stop = balance + max(1, delta)
    if stop > len(frames) or not all(ordinary(row) for row in frames[balance:stop]):
        raise movies.MovieError("the balancing edit needs ordinary frames inside the movie")
    unchanged = stop - 1
    while unchanged > first and frames[unchanged - 1] == frames[unchanged]:
        unchanged -= 1
    return unchanged


def changes(frames, window, delta, balance=None):
    first, last = window
    if not 0 <= first <= last < len(frames):
        raise movies.MovieError("window must be an ordered pair of frame numbers in the movie")
    width = -delta if delta < 0 else 1
    if width > last - first + 1 or delta <= -len(frames):
        raise movies.MovieError("the cut must fit inside the window and leave at least one frame")
    if balance is not None and balance <= last:
        raise movies.MovieError("--balance-at must come after the window")
    unchanged = same_as_original(frames, first, balance, delta)
    # Moving a cut one row to the right gives the same movie exactly when the
    # row put back matches the next one cut. Repeats have the same rule at width 1.
    edits = [(None, None, 0)]
    count = 0
    blocked = first - 1
    for end in range(first, last + 1):
        row = frames[end]
        if not ordinary(row):
            blocked = end
        begin = end - width + 1
        if begin <= blocked:
            continue
        count += 1
        if begin >= unchanged or (begin > blocked + 1 and frames[begin - 1] == row):
            continue
        edits.append((begin, end + 1, delta))
    if not count:
        raise movies.MovieError("no editable span without reset, power or other commands in the window")
    return edits, count


def search(emulator, rom, movie, category, *, window, delta, jobs, tie, save, balance=None,
           store=None, shard=None, screen=None):
    frames, lines, positions = shift.editable_movie(emulator, movie, "retime")
    edits, count = changes(frames, window, delta, balance)

    def candidate(change):
        begin, stop, offset = change
        output = lines.copy()
        # Apply the later edit first so both indices refer to the input file.
        if offset and balance is not None:
            i = positions[balance]
            if offset < 0:
                output[i:i] = [lines[i]] * -offset
            else:
                del output[i:positions[balance + offset - 1] + 1]
        if offset < 0:
            del output[positions[begin]:positions[stop - 1] + 1]
        elif offset > 0:
            i = positions[begin]
            output[i:i] = [lines[i]] * offset
        return "\n".join(output).encode("utf-8")

    report = {"window": window, "delta": delta, "eligible": count, "balance-at": balance}
    return shift.sweep(emulator, rom, category, edits, candidate, report, jobs, tie, save, store, shard, screen)
