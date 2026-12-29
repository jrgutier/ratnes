"""Measure how much a button hold can change without changing its neighbours.

The first test preserves the order of distinct masks. A separate test
removes one entire press, even across changes of chord. The lift can
reject candidates but cannot certify sound or pixels.
"""
from __future__ import annotations

from bisect import bisect_right
from itertools import groupby

from .presses import holds
from .smb_ambiguity import observations, validate


def spans(pads, width):
    """Zero-based half-open changed interval, original edge and signed shift."""
    edges = [i for i in range(1, len(pads)) if pads[i] != pads[i-1]]
    limits = [0, *edges, len(pads)]
    for i, at in enumerate(edges, 1):
        for direction in (-1, 1):
            length = abs(limits[i+direction]-at)
            for distance in range(1, min(width, length-2)+1):
                shift = direction*distance
                first, end = sorted((at, at+shift))
                yield first, end, at, shift


def rejoin(lift, pads, states, seen, first, end, keys, horizon):
    """Keep the sound request as well as the usual on-screen fields."""
    state = states[first]
    for j in range(first, min(len(pads), end+horizon)):
        state = lift.step(state, keys[j-first] if j < end else pads[j])
        old = states[j+1]
        if state[255] != old[255] or observations(state) != seen[j+1]:
            break
        if j+1 >= end and state == old:
            return j+1


def baseline(lift, seed, pads, horizon):
    validate(pads)
    if type(horizon) is not int or not 1 <= horizon <= 60:
        raise ValueError("hold horizon must be in 1..60")
    states = [seed]
    for pad in pads:
        states.append(lift.step(states[-1], pad))
    return states, [observations(s) for s in states]


def alternatives(lift, seed, pads, horizon):
    """Return (first, end, rejoin, at, shift) for each admissible move."""
    states, seen = baseline(lift, seed, pads, horizon)
    moves = []
    for first, end, at, shift in spans(pads, horizon):
        if states[at][14] != 8 or states[at][0x770] != 1:
            continue
        value = pads[at] if shift < 0 else pads[at-1]
        keys = bytes([value])*(end-first)
        joined = rejoin(lift, pads, states, seen, first, end, keys, horizon)
        if joined is not None:
            moves.append((first, end, joined, at, shift))
    return moves


def schedule(moves):
    """Maximize changed masks with a weighted interval schedule.

    Each job occupies the changed inputs and the fixed suffix up to
    the rejoin. Leave an additional unchanged mask so adjacent edges
    cannot cross, merge or move the same boundary in both directions.
    """
    order = sorted(moves, key=lambda v: (v[2], v[0]))
    ends = [v[2] for v in order]
    costs, take = [0], []
    for i, (first, end, _, _, _) in enumerate(order):
        prior = bisect_right(ends, first-1, hi=i)
        gain = costs[prior]+end-first
        take.append(prior if gain > costs[-1] else None)
        costs.append(max(gain, costs[-1]))
    path = []
    i = len(order)
    while i:
        prev = take[i-1]
        if prev is None:
            i -= 1
        else:
            path.append(order[i-1])
            i = prev
    return path[::-1]


def shifted(pads, path):
    """Apply selected disjoint edits. Retain the precise mask order."""
    result = bytearray(pads)
    next_free = 0
    for first, end, joined, at, shift in path:
        if (not next_free <= first < end <= joined <= len(pads)
                or not 0 < at < len(pads) or pads[at-1] == pads[at]
                or [first, end] != sorted((at, at+shift))):
            raise ValueError("invalid hold boundary")
        value = pads[at] if shift < 0 else pads[at-1]
        result[first:end] = bytes([value])*(end-first)
        next_free = joined+1
    if [k for k, _ in groupby(result)] != [k for k, _ in groupby(pads)]:
        raise ValueError("hold edits changed button order")
    return bytes(result)


def measure(lift, seed, pads, horizon):
    moves = alternatives(lift, seed, pads, horizon)
    chosen = schedule(moves)
    candidate = shifted(pads, chosen)
    summary = dict(bounds=[[at+1, shift, joined] for _, _, joined, at, shift in moves],
                   selected=[[at+1, shift] for _, _, _, at, shift in chosen],
                   changed=sum(p != q for p, q in zip(pads, candidate)))
    return summary, moves


def erasures(lift, seed, pads, horizon):
    """Try clearing each maximal single button press, including transitions.

    Rejoin only after releasing the button, even if the first step alone
    leaves no trace. Proposals on different buttons can overlap.
    """
    states, seen = baseline(lift, seed, pads, horizon)
    proposals = []
    tested = 0
    for first, end, bit in holds(pads, 255):
        tested += 1
        keys = bytes(p & ~bit for p in pads[first:end])
        joined = rejoin(lift, pads, states, seen, first, end, keys, horizon)
        if joined is not None:
            proposals.append((first, end, joined, bit))
    return dict(tested=tested, proposals=[[a+1, b, j, k] for a, b, j, k in proposals]), proposals


def check_map(complete, pads):
    if len(complete) != len(pads)+1 or complete[0] < 0:
        raise ValueError("invalid hold step map")
    if any(a >= b for a, b in zip(complete, complete[1:])):
        raise ValueError("unordered hold step map")


def display_erasures(complete, pads, proposals):
    """Zero-based, half-open display intervals including lag rows."""
    check_map(complete, pads)
    return [(complete[a]+1, complete[b]+1, complete[j]+1, bit) for a, b, j, bit in proposals]


def display_moves(complete, pads, moves):
    """Map completed updates to display rows, including repeats during lag.

    complete[0] is the movie row immediately before the first input
    in pads. complete[i+1] is the last row occupied by pads[i].
    """
    check_map(complete, pads)
    rows = []
    for first, end, joined, at, shift in moves:
        start, stop, finish = complete[first]+1, complete[end]+1, complete[joined]+1
        edge = complete[at]+1
        rows.append((start, stop, finish, edge, complete[at+shift]-complete[at]))
    return rows
