"""Quiet direction changes can affect the next visible movement much later."""
from __future__ import annotations

from .search import HORIZONTAL, VERTICAL

AXES = HORIZONTAL, VERTICAL, HORIZONTAL << 8, VERTICAL << 8


def interruptions(path, first, end, axis, horizon):
    """Find short pauses ending in a resumption or a change of direction."""
    for stop in range(end - horizon, first + 1, -1):
        if not path[stop] & axis or path[stop - 1] & axis:
            continue
        start = stop - 1
        while start > first and not path[start - 1] & axis and stop - start <= 16:
            start -= 1
        if start <= first or stop - start > 16:
            continue
        direction = path[start - 1] & axis
        if direction and direction != axis:
            yield start, stop, direction


def bridges(track, end):
    """Keep a direction through a short interruption. Preserve other buttons."""
    first = next(iter(track.checkpoints))
    path = [*track.pads, track.held()]
    for axis in AXES:
        for start, stop, direction in interruptions(path, first, end, axis, 12):
            revised = [pad | direction for pad in path[start:stop]]
            if all(pad in track.allowed for pad in revised):
                yield start, revised, stop
            # A release of another button may have come at this earlier edge.
            other = path[stop] & ~axis
            after = other | direction
            if other and after in track.allowed and revised != [after] * len(revised):
                yield start, [after] * len(revised), stop


def endings(track, end):
    """Try preserving an earlier hold or pausing during the last reversal."""
    from .rescue import turns
    first = next(iter(track.checkpoints))
    path = [*track.pads, track.held()]
    yield end, [path[-1]]
    for j in range(end, max(first, end - 9), -1):
        if path[j - 1] != path[j]:
            yield j, [path[j - 1]] * (end - j + 1)
    yield from turns(track, end)


def combined(track, end):
    """Group related trials so repair can cache their long shared prefix."""
    path = [*track.pads, track.held()]
    for start, replacement, stop in bridges(track, end):
        for last, tail in endings(track, end):
            if last >= stop:
                yield start, replacement + path[stop:last] + tail


def two_edges(track, end):
    """Move an earlier edge by a few rows while changing the last hold."""
    path = [*track.pads, track.held()]
    first = next(iter(track.checkpoints))
    durations = (2, 1, 3, 4, 5, 6)
    for i in range(end - 2, max(first, end - 25), -1):
        a, b = path[i - 1], path[i]
        if a == b:
            continue
        for distance in (1, 2, 3, 4):
            if i - distance >= first and path[i - distance:i] == [a] * distance:
                yield from track.endings(i - distance, [b] * distance + path[i:], durations)
            if i + distance < end and path[i:i + distance] == [b] * distance:
                yield from track.endings(i, [a] * distance + path[i + distance:], durations)


def smooth(values, width):
    """Close brief excursions that return to a stable direction or to neutral."""
    result = values.copy()
    for i in range(2, len(values) - 1):
        before = result[i - 1]
        if result[i] == before or result[i - 2] != before:
            continue
        for j in range(i + 1, min(len(values) - 1, i + width + 1)):
            if result[j] == result[j + 1] == before:
                result[i:j] = [before] * (j - i)
                break
    return result


def steady(values):
    """Try continuing the previous direction through the final switch as well."""
    yield values
    for i in range(len(values) - 1, max(1, len(values) - 10), -1):
        if values[i - 1] == values[i]:
            continue
        if values[i - 2] == values[i - 1]:
            yield values[:i] + [values[i - 1]] * (len(values) - i)
        break


def transitions(values, axis):
    """Vary the amount of neutral travel at an older sustained reversal."""
    for i in range(len(values) - 4, 2, -1):
        left, right = values[i - 1], values[i]
        if not left or not right or left ^ right != axis:
            continue
        if values[i - 3] != left or values[i + 2] != right:
            continue
        for shift in (0, 1, -1, 2, -2, 3, -3):
            j = i + shift
            if j < 1 or j >= len(values):
                continue
            for duration in range(0, 13):
                start = j - duration
                if start < 0:
                    break
                a, b = min(start, i), max(i, j)
                if values[a:i] != [left] * (i - a):
                    break
                if values[i:b] != [right] * (b - i):
                    continue
                patch = [left] * (start - a) + [0] * duration + [right] * (b - j)
                yield values[:a] + patch + values[b:]


def simplified(track, end):
    """Try simpler histories on each axis, without touching a jump or the other port."""
    first = max(next(iter(track.checkpoints)), end - 95)
    path = track.pads[first:] + [track.held()]
    for axis in AXES:
        original = [pad & axis for pad in path]
        if not any(original):
            continue
        seen = set()
        for width in (2, 1, 4, 6, 0):
            closed = smooth(original, width)
            for base in steady(closed):
                if tuple(base) in seen:
                    continue
                seen.add(tuple(base))
                yield from revisions(track, path, base, axis, first)


def interrupted_turn(track, end):
    """A one-row pause in a long direction hold may be compensating for an earlier turn."""
    start = max(next(iter(track.checkpoints)), end - 95)
    path = track.pads
    for axis in AXES:
        for i in range(end - 2, max(start + 8, end - 17), -1):
            move = path[i - 1] & axis
            if not move or move == axis or path[i] & axis or path[i + 1] & axis != move:
                continue
            j = i - 1
            while j > start and path[j - 1] & axis == move:
                j -= 1
            if j > start and i - j >= 8 and path[j - 1] & axis == axis ^ move:
                return True
    return False


def revisions(track, path, values, axis, first):
    from itertools import chain
    for directions in chain((values,), transitions(values, axis)):
        start = next((i for i, (a, b) in enumerate(zip(path, directions)) if a & axis != b), None)
        if start is None:
            continue
        revised = [(pad & ~axis) | move for pad, move in zip(path[start:], directions[start:])]
        if all(pad in track.allowed for pad in revised):
            yield first + start, revised


def departures(values):
    """Contiguous coasting intervals with a non-neutral direction on both sides."""
    stop = len(values) - 1
    while stop > 0:
        if not values[stop] or values[stop - 1]:
            stop -= 1
            continue
        start = stop - 1
        while start and not values[start - 1]:
            start -= 1
        if start and stop - start <= 16:
            yield start, stop
        stop = start - 1


def retake(values, start):
    """Allow the previous return from neutral to have arrived a little early or late."""
    yield values
    for a, b in departures(values[:start]):
        if start - b < 6:
            continue
        for d in (1, 2, 3):
            if b - a >= d:
                yield values[:b-d] + [values[b]] * d + values[b:]
            if values[b:b+d+1] == [values[b]] * (d + 1):
                yield values[:b] + [0] * d + values[b+d:]
        break


def coasting(values, axis):
    """Adjust the two releases around a sustained reversal together."""
    for start, stop in departures(values):
        left, right = values[start - 1], values[stop]
        if left ^ right != axis or len(values) - stop < 5 or values[stop:stop+4] != [right] * 4:
            continue
        for base in retake(values, start):
            for delta in (0, -1, 1, -2, 2):
                turn = stop + delta
                if turn < start or base[stop:turn] != [right] * max(delta, 0):
                    continue
                for n in range(13):
                    a = turn - n
                    if a < 0 or (a < start and base[a:start] != [left] * (start - a)):
                        break
                    l, r = min(start, a), max(turn, stop)
                    patch = [left] * (a - l) + [0] * n + [right] * (r - turn)
                    yield base[:l] + patch + base[r:]
        break


def pauses(track, end):
    """Correct a late direction change while preserving other controls."""
    first = max(next(iter(track.checkpoints)), end - 95)
    path = track.pads[first:] + [track.held()]
    for axis in AXES:
        original = [pad & axis for pad in path]
        if not any(original):
            continue
        for base in (smooth(original, 1), original):
            for revised in coasting(base, axis):
                start = next((i for i, (a, b) in enumerate(zip(original, revised)) if a != b), None)
                if start is None:
                    continue
                pads = [(p & ~axis) | move for p, move in zip(path[start:], revised[start:])]
                if all(p in track.allowed for p in pads):
                    yield first + start, pads
            if base == original:
                break


def after_tap(track, end):
    """Reconsider movement during a tap whose duration is only weakly observed."""
    first = max(next(iter(track.checkpoints)), end - 28)
    path = track.pads + [track.held()]
    for start in range(end - 4, first, -1):
        before, pressed = path[start - 1:start + 1]
        changed = pressed ^ before
        if not changed or changed & ~0x0303 or changed & pressed != changed:
            continue
        # Prefer a single added direction while keeping the first chord.
        # A short press can be released at, before or after that change.
        for i in range(start + 1, min(end, start + 14) + 1):
            for axis in AXES:
                if before & axis:
                    continue
                for move in (axis & -axis, axis & (axis - 1)):
                    last = before | move
                    if last not in track.allowed:
                        continue
                    extra = min(4, end - i) if pressed | move in track.allowed else 0
                    for delay in range(extra + 1):
                        yield start, ([pressed] * (i - start) + [pressed | move] * delay +
                                      [last] * (end - i - delay + 1))
                    for gap in range(1, min(i - start, 5)):
                        yield start, ([pressed] * (i - start - gap) + [before] * gap +
                                      [last] * (end - i + 1))
        break


def pulse_lengths(track, end, latest=None):
    """A short button press may affect motion long after the button was released."""
    first = max(next(iter(track.checkpoints)), end - 40)
    last = end if latest is None else min(end, latest)
    for i in range(last - 1, first, -1):
        before, pressed = track.pads[i - 1:i + 1]
        edges = (pressed & ~before) & 0x0303  # A or B on either controller.
        if not edges:
            continue
        for duration in range(1, min(16, last - i) + 1):
            j = i + duration
            yield j, [before] * (end - j + 1)
            if j < len(track.pads) and track.pads[j] != pressed:
                break
        break


def turn_on_press(track, end):
    """A tap can start a reversal while a sprite still faces the old direction."""
    first = max(next(iter(track.checkpoints)), end - 14)
    for i in range(end - 1, first, -1):
        before, pressed = track.pads[i - 1:i + 1]
        change = pressed ^ before
        if change not in (1, 2, 256, 512) or not change & pressed:
            continue
        for axis in AXES:
            if (axis > 255) != (change > 255) or before & axis in (0, axis):
                continue
            tap, coast = pressed ^ axis, before ^ axis
            if tap not in track.allowed or coast not in track.allowed:
                continue
            for length in range(1, min(end - i, 4) + 1):
                move = [tap] * length + [coast] * (end - i + 1 - length)
                yield i, move
                if i - 2 >= first and track.pads[i - 2] == pressed:
                    yield i - 2, [before, before] + move
        break


def turn_and_release(track, end):
    """An old turn can first show up during the release of a much later tap."""
    from .rescue import nudge
    releases = list(pulse_lengths(track, end))
    if not releases:
        return
    path = track.pads
    first = next(iter(track.checkpoints))
    # Work from the most recent changes on each axis. Group every
    # release with the same turn so Track can share the long replay.
    for axis in AXES:
        changes = 0
        for pivot in range(min(releases[0][0], end - 8), first, -1):
            if not (path[pivot - 1] ^ path[pivot]) & axis:
                continue
            for i in (pivot - 1, pivot):
                for pad in nudge(path[i], axis, track.allowed):
                    for j, tail in releases:
                        if i < j:
                            yield i, [pad, *path[i + 1:j], *tail]
            changes += 1
            if changes >= 4:
                break


def retap(track, end):
    """A one-row release in a long hold can start another action out of view."""
    first = max(next(iter(track.checkpoints)), end - 96)
    held = track.held()
    start = end
    while start > first and track.pads[start - 1] == held:
        start -= 1
    if end - start < 16:
        return
    # The last eight rows are already covered by the quick tap trials.
    for bit in (1, 256, 2, 512):
        lifted = held & ~bit
        if held != lifted and lifted in track.allowed:
            for i in range(end - 8, start - 1, -1):
                yield i, [lifted] + [held] * (end - i)


def transient_release(track, end, latest):
    """A tap near a long hold can be followed by a brief release, then a resumption."""
    path = track.pads
    first = max(next(iter(track.checkpoints)), latest - 95)
    for start in range(min(latest - 8, len(path) - 9), first, -1):
        base = path[start]
        if not base or path[start-1] == base or path[start:start+8] != [base] * 8:
            continue
        choices = ([0] if 0 in track.allowed else []) + track.subsets(base)
        for offset in (1, 2, 3, 4):
            i = start + offset
            for duration in (1, 2, 3, 4):
                for pad in choices:
                    if pad != base:
                        yield i, [pad] * duration + [base] * (end + 1 - i - duration)
        break


def coast_into_turn(track, end):
    """A short reversal can begin with a coast and end with a return to the original chord."""
    path = [*track.pads, track.held()]
    first = max(next(iter(track.checkpoints)), end - 48)
    for axis in AXES:
        for pivot in range(end - 3, first, -1):
            original = path[pivot-1]
            back = path[pivot]
            direction = original & axis
            if not direction or not back & axis or (original ^ back) != axis:
                continue
            rest = original & ~axis
            if rest not in track.allowed:
                continue
            stop = pivot
            while stop <= end and path[stop] == back:
                stop += 1
            if stop > end or stop - pivot < 3 or path[stop] & axis != direction:
                continue
            # A stray extra button at the end may have been an attempt to
            # explain a delayed consequence of the turn. Try both endings.
            tails = [path[stop:]]
            if all(v & axis == direction for v in path[stop:]) and path[stop] != original:
                tails.append([original] * (end + 1 - stop))
            for delta in (0, 1, -1, 2, -2, 3, -3):
                turn = pivot + delta
                if turn > stop:
                    continue
                for coast in range(1, 9):
                    start = turn - coast
                    if start < first or path[start:pivot] != [original] * max(0, pivot - start):
                        break
                    if start > pivot:
                        continue
                    for tail in tails:
                        yield start, [rest] * coast + [back] * (stop - turn) + tail
            break

def coast_length(track, latest):
    """Just before a brief turn, move the release and optionally shorten the reversal."""
    path = track.pads
    first = max(next(iter(track.checkpoints)), latest - 96)
    for axis in AXES:
        directions = [pad & axis for pad in path[first:latest]]
        for left, right in departures(directions):
            before, back = directions[left - 1], directions[right]
            if before ^ back != axis or right + 4 >= len(directions):
                continue
            size = 1
            while size < 5 and directions[right + size] == back:
                size += 1
            if size > 4:
                continue
            start, turn = first + left, first + right
            for release in range(turn - 1, max(first, turn - 13) - 1, -1):
                if release < start and path[release] & axis != before:
                    break
                i = min(start, release)
                for length in dict.fromkeys((size, 1, size - 1)):
                    if not length or (length == size and release == start):
                        continue
                    values = [before] * (release - i) + [0] * (turn - release)
                    values.extend([back] * length + [0] * (size - length))
                    revised = [(pad & ~axis) | value for pad, value in zip(path[i:], values)]
                    if all(pad in track.allowed for pad in revised):
                        yield i, revised
            break
