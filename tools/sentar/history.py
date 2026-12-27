"""Retry short changes of direction far outside the dense checkpoint ring."""
from __future__ import annotations

from collections import OrderedDict

from .long_hold import AXES

STRIDE = 64


def archive(track, step, checkpoint):
    """Reserve room for a temporary state. Prefer recent dense history under small caps."""
    distance = track.options.lookback
    if not distance or step % STRIDE:
        return
    count = max(0, track.options.max_states - track.width - 1)
    track.history[step] = checkpoint
    while track.history and (len(track.history) > count or
                             next(iter(track.history)) + distance + STRIDE <= len(track.pads)):
        track.history.popitem(last=False)


def gaps(track, end):
    """A short interruption before a sustained direction may leave a hidden offset."""
    first = max(next(iter(track.history)), end - track.options.lookback)
    path = track.pads
    for axis in AXES:
        if not path[-1] & axis:
            continue
        # A few intervening turns can hide the effect again until
        # steady motion resumes. Reconsider the approach on that axis.
        stop = end
        while stop > first and stop >= end - 128:
            finish = stop
            direction = path[finish - 1] & axis
            while stop > first and path[stop - 1] & axis == direction:
                stop -= 1
            if finish == end and finish - stop < 32:
                break
            if not direction or direction == axis or finish - stop < 32:
                continue
            if stop >= next(iter(track.checkpoints)):
                continue
            start = stop
            while start > first and not path[start - 1] & axis and stop - start < 16:
                start -= 1
            if first < start < stop and path[start - 1] & axis == direction:
                yield start, stop, direction, axis, first
                break


def shifts(track, start, stop, direction, axis, first):
    """Move the release without displacing any action buttons or the other player's pad."""
    for delta in (-1, 1, -2, 2, -3, 3, -4, 4):
        i, j = min(start, start + delta), max(stop, stop + delta)
        if i < first or any(track.pads[k] & axis != direction for k in range(i, start)):
            continue
        revised = [(track.pads[k] & ~axis) | (0 if start + delta <= k < stop + delta else direction)
                   for k in range(i, j)]
        if all(pad in track.allowed for pad in revised):
            yield i, revised


def approaches(track, end, delay=False):
    """A tap before a reversal can change the landing after a long, quiet interval."""
    path = track.pads
    first = max(next(iter(track.history)), end - track.options.lookback)
    turn = end - 1
    while turn > first and path[turn - 1] == path[-1]:
        turn -= 1
    # Only reopen a sustained hold that began outside the dense window.
    # Keep the tap and final release separate, with a row between them.
    if turn >= next(iter(track.checkpoints)) or end - turn < 64 or turn - first < 3:
        return
    for axis in AXES:
        direction = path[-1] & axis
        if not direction or direction == axis or path[turn - 1] & axis != (direction ^ axis):
            continue
        for start in range(turn - 3, max(first, turn - 16) - 1, -1):
            if any(pad & axis != (direction ^ axis) for pad in path[start:turn]):
                break
            for tap in (direction, 0):
                # Releasing on the first row of the turn postpones it
                # by one row. A release on the approach leaves it fixed.
                edit = path[start:turn + int(delay)]
                edit[0] = (edit[0] & ~axis) | tap
                edit[-1] &= ~axis
                if edit[0] in track.allowed and edit[-1] in track.allowed:
                    yield start, edit, direction, axis


def candidates(track, end):
    for args in gaps(track, end):
        for start, edit in shifts(track, *args):
            yield start, edit, args[2], args[3], 0
    for delay in (False, True):
        for start, edit, direction, axis in approaches(track, end, delay):
            # Quiet frames can leave several taps indistinguishable, even
            # after the first visible movement. Compare a longer forecast.
            yield start, edit, direction, axis, STRIDE


def finishes(track, direction, axis):
    """The first visible difference may itself involve a late turn or a release."""
    base = [track.pads[-1], track.held()]
    yield base
    for heading in (direction ^ axis, 0):
        changed = [(pad & ~axis) | heading for pad in base]
        if changed[0] in track.allowed and changed[1] in track.allowed:
            yield changed
            yield [base[0], changed[1]]


def replay(track, step, start, edit, end):
    track.machine.restore(track.history[step][0])
    for k in range(step, end - 1):
        pad = edit[k - start] if start <= k < start + len(edit) else track.pads[k]
        if track.try_step(k, pad) is None:
            return False
    return True


def finish(track, end, direction, axis, target):
    state = track.machine.save()
    best = None
    farthest = end
    for pair in finishes(track, direction, axis):
        track.machine.restore(state)
        j = end - 1
        while j < target and track.try_step(j, pair[int(j >= end)]) is not None:
            j += 1
        if track.failure:
            return None, end
        if j > farthest:
            best, farthest = pair, j
            if j == target:
                break
    return best, farthest


def commit(track, step, start, edit, ending):
    """Discard all dependent checkpoints. Rebuild the chain from the old anchor."""
    path = track.pads[step:-1] + ending
    path[start - step:start - step + len(edit)] = edit
    track.checkpoints = OrderedDict([(step, track.history[step])])
    while track.history and next(reversed(track.history)) >= step:
        track.history.popitem()
    del track.pads[step:]
    track.replace(step, path)
    track.replaced_from = start
    track.stats["history_repairs"] = track.stats.get("history_repairs", 0) + 1


def retry(track, end):
    if not track.history:
        return False
    best = None
    farthest = end
    for start, edit, direction, axis, preview in candidates(track, end):
        step = next(i for i in reversed(track.history) if i <= start)
        track.stats["history_attempts"] = track.stats.get("history_attempts", 0) + 1
        if replay(track, step, start, edit, end):
            track.stats["peak_states"] = max(track.stats["peak_states"], track.retained() + 1)
            target = min(track.n, end + 1 + max(preview, track.options.lookahead))
            ending, reach = finish(track, end, direction, axis, target)
            if reach > farthest:
                best, farthest = (step, start, edit, ending), reach
                if not preview or reach == target:
                    break
        if track.failure:
            return False
    if best:
        commit(track, *best)
    return best is not None
