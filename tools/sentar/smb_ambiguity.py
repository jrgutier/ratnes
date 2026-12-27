"""Test input ambiguity on a single power-on SMB path.

Try every non-opposing P1 mask, then hold the suffix fixed. Only report
substitutions which preserve the observed fields at each step AND return
to the same entire lifted state within the horizon. These are local
alternatives, not a count of possible movies. The lift has no APU or PPU.
"""
from __future__ import annotations

from .search import opposing
from .smb_scroll import camera
from .smb_search import CHANGES

MASKS = tuple(p for p in range(256) if not opposing(p))


def observations(state):
    """RAM proxies for sprites, HUD, game mode and camera, not video pixels."""
    return state[0x200:0x300], state[0x7d0:0x7ff], state[14], camera(state)


def validate(pads):
    if any(type(p) is not int or not 0 <= p <= 255 or opposing(p) for p in pads):
        raise ValueError("requires one P1 mask with no opposing directions per step")


def substitution(lift, states, pads, expected, i, p, end):
    state = states[i]
    for j in range(i, end):
        state = lift.step(state, p if j == i else pads[j])
        if state == states[j + 1]:
            return j - i + 1
        if observations(state) != expected[j]:
            return 0
    return 0


def alternatives(lift, seed, pads, horizon=6, progress=None):
    """Return (alternative mask, steps to rejoin) pairs by zero-based input index."""
    validate(pads)
    if type(horizon) is not int or not 1 <= horizon <= 60:
        raise ValueError("substitution horizon must be in 1..60")
    states = [seed]
    for p in pads:
        states.append(lift.step(states[-1], p))
    expected = [observations(s) for s in states[1:]]
    result = []
    for i, pad in enumerate(pads):
        if progress and i % 1000 == 0:
            progress(i, len(pads))
        row = []
        end = min(i + horizon, len(pads))
        for p in MASKS:
            if p == pad:
                continue
            span = substitution(lift, states, pads, expected, i, p, end)
            if span:
                row.append((p, span))
        result.append(row)
    return result


def varying_bits(pad, options):
    bits = 0
    for p, _ in options:
        bits |= pad ^ p
    return bits


def variant(pads, options, bits=0xe3, parity=0):
    """Combine changes that do not overlap. Still requires full RNM playback."""
    if len(pads) != len(options):
        raise ValueError("one alternative list per step required")
    result = bytearray(pads)
    available = 0
    for i in range(parity, len(pads), 2):
        if i < available:
            continue
        candidates = [(CHANGES[pads[i] ^ p], -span, p) for p, span in options[i]
                      if not (pads[i] ^ p) & ~bits]
        if candidates:
            _, negative, p = max(candidates)
            available = i - negative
            result[i] = p
    return bytes(result)
