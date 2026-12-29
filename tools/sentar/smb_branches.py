"""Full-console ambiguity checks on a new RNM, including lag rows.

Check bit flips, hold lengths and whole press removals. Compare branches from
the same serialized machine. Restoring a machine resets the pipe's output
resampler, so only uninterrupted power-on replays can certify equality of
the delivered movie soundtrack.
"""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path

from .presses import holds
from .search import opposing
from .smb_ambiguity import validate
from .smb_durations import schedule, shifted
from .smb_replay import movie_bytes
from .smb_search import CHANGES
from tools.video.pipe_client import PipeSession

BUTTONS = (1, 2, 4, 8, 16, 32, 64, 128)


def signature(image, audio):
    h = sha256(image)
    h.update(audio)
    return h.hexdigest()


def snapshots(machine, pads, hashes):
    """Never start a test branch from a predicted or synthesized state."""
    states = [machine.cold]
    for j, p in enumerate(pads):
        if signature(*machine.step(p)) != hashes[j]:
            raise ValueError(f"output disagrees with original RNM on row {j}")
        states.append(machine.save())
    return states


def bit_changes(machine, states, pads, i, horizon):
    """Return the OR of single-bit substitutions passing this local test."""
    machine.restore(states[i])
    indices = range(i + 1, min(len(pads), i + horizon))
    control = [machine.step(pads[i])] + [machine.step(pads[j]) for j in indices]
    if machine.save() != states[i + len(control)]:
        raise ValueError(f"restore of unmodified inputs disagrees on row {i}")
    result = 0
    for bit in BUTTONS:
        p = pads[i] ^ bit
        if opposing(p):
            continue
        machine.restore(states[i])
        if machine.step(p) != control[0]:
            continue
        if any(machine.step(pads[j]) != control[j - i] for j in indices):
            continue
        if machine.save() == states[i + len(control)]:
            result |= bit
    return result


def matching_holds(machine, states, pads, moves):
    """Compare restored sessions with the same output resampler history."""
    previous, reference = None, []
    matches = []
    for move in sorted(moves, key=lambda q: (q[0], -q[2])):
        first, end, joined, at, shift = move
        if first != previous:
            machine.restore(states[first])
            reference = [machine.step(pads[j]) for j in range(first, joined)]
            if machine.save() != states[joined]:
                raise ValueError(f"original hold did not reproduce on row {first}")
            previous = first
        machine.restore(states[first])
        key = pads[at] if shift < 0 else pads[at-1]
        for j in range(first, joined):
            if machine.step(key if j < end else pads[j]) != reference[j-first]:
                break
        else:
            if machine.save() == states[joined]:
                matches.append(move)
    chosen = schedule(matches)
    return shifted(pads, chosen), dict(tested=len(moves), matched=len(matches),
                                       selected=[[at, d] for _, _, _, at, d in chosen])


def checks(machine, pads, hashes, start, stop, horizon, progress, moves):
    validate(pads)
    if len(pads) != len(hashes) or not 0 <= start < stop <= len(pads):
        raise ValueError("inconsistent probe range, inputs or hashes")
    if type(horizon) is not int or not 1 <= horizon <= 60:
        raise ValueError("probe horizon must be in 1..60")
    states = snapshots(machine, pads, hashes)
    result = bytearray(len(pads))
    for i in range(start, stop):
        if progress and (i - start) % 1000 == 0:
            progress(i, stop)
        result[i] = bit_changes(machine, states, pads, i, horizon)
    holds = matching_holds(machine, states, pads, moves) if moves else None
    return bytes(result), holds


def audit(machine, pads, hashes, start, stop, horizon=2, progress=None):
    return checks(machine, pads, hashes, start, stop, horizon, progress, [])[0]


def compose(pads, bits, horizon=2, preference=(1, 128, 64, 32, 2), offset=0):
    """Skip any changes that would overlap the previous comparison window."""
    if len(bits) != len(pads) or not 1 <= horizon <= 60 or offset < 0:
        raise ValueError("invalid substitution window")
    if any(bit not in BUTTONS for bit in preference):
        raise ValueError("only single button substitutions are supported")
    result = bytearray(pads)
    next_row = offset
    for j in range(offset, len(bits)):
        if j < next_row:
            continue
        for bit in preference:
            if bit & bits[j]:
                result[j] ^= bit
                next_row = j + horizon
                break
    validate(result)
    return bytes(result)


class OutputMismatch(ValueError):
    def __init__(self, row):
        self.row = row
        super().__init__(f"alternative RNM changes audiovisual output on row {row}")


def erase(pads, proposals):
    """Clear an entire button press without changing other buttons."""
    available = set(holds(pads, 255))
    result = bytearray(pads)
    for first, end, joined, bit in proposals:
        if (first, end, bit) not in available or not end <= joined <= len(pads):
            raise ValueError("incomplete or invalid button press")
        available.remove((first, end, bit))
        for j in range(first, end):
            result[j] &= ~bit
    return bytes(result)


def witness(command, rom, folder, header, pads, hashes, variant):
    """Reject even a single different pixel or audio sample in a combined movie."""
    validate(variant)
    if len(variant) != len(pads) or len(pads) != len(hashes):
        raise ValueError("alternative movie has the wrong length")
    changes = sum(p != q for p, q in zip(pads, variant))
    if not changes:
        raise ValueError("no input substitutions")
    content = movie_bytes(header, [], variant, 0)
    path = Path(folder, "alternative.rnm")
    path.write_bytes(content)
    with PipeSession(command, str(rom), movie=str(path)) as pipe:
        if pipe.movie_total != len(pads) or pipe.region != "ntsc":
            raise ValueError("unexpected alternative movie length or region")
        for i, expected in enumerate(hashes):
            pair = pipe.step_movie()
            if not pair or signature(*pair) != expected:
                raise OutputMismatch(i)
        if pipe.step_movie() is not None:
            raise ValueError("alternative RNM has extra rows")
    return dict(changes=changes, rows=len(pads), movie=content.decode("ascii"),
                sha256=sha256(content).hexdigest())


def smoother(pads, bits, horizon=2):
    """Choose a disjoint subset of changes to reduce edges and short pulses.

    A secondary witness for sensitivity analysis. This does not model hands.
    The state tracks each bit's run length (capped at three frames) and the
    earliest row available for another edit. The unmodified path is allowed.
    """
    if len(pads) != len(bits) or not 1 <= horizon <= 60:
        raise ValueError("invalid smoothing window")
    if not pads:
        return b""
    candidates = {(pads[0], 0, 0, 0): (0, None)}
    for j, (p, mask) in enumerate(zip(pads, bits)):
        choices = [0] + [bit for bit in (1, 2, 32, 64, 128) if mask & bit]
        result = {}
        for (prev, one, two, wait), (cost, earlier) in candidates.items():
            for bit in choices:
                if bit and wait:
                    continue
                value = p ^ bit
                if opposing(value):
                    continue
                edges = prev ^ value
                q = (cost + CHANGES[edges] * 8 + CHANGES[edges & one] * 24
                     + CHANGES[edges & two] * 7 + int(bool(bit)))
                key = (value, edges, one & ~edges, horizon - 1 if bit else max(wait - 1, 0))
                if key not in result or q < result[key][0]:
                    result[key] = (q, (j, bit, earlier) if bit else earlier)
        candidates = result
    _, path = min(candidates.values(), key=lambda item: item[0])
    result = bytearray(pads)
    while path:
        j, bit, path = path
        result[j] ^= bit
    return bytes(result)
