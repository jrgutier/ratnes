"""Separate waits with the same opening time by their early animation.

Test nearby Start timings only if they rejoin the full searched lift before
the coin room. Rendering does not reuse any machine state from the search.
"""
from __future__ import annotations

from hashlib import sha256

from tools.video.pipe_client import PipeSession
from .smb_beam import advance, start_game
from .smb_movie import match
from .smb_trace import encode


def alternatives(lift, selected, path, end):
    seed, source = start_game(lift, selected)
    original = advance(lift, seed, path[:end])
    for delay in range(max(0, selected-20), selected+21):
        try:
            c, title = start_game(lift, delay)
        except ValueError:
            continue
        if len(source) == len(title) and advance(lift, c, path[:end]) == original:
            yield delay, title


def render(lift, command, rom, prefix, history):
    with PipeSession(command, str(rom)) as pipe:
        state = lift.reset
        pads = []
        match(pipe, state, 0, pads, 18)
        for p in prefix:
            state = lift.step(state, p)
            match(pipe, state, p, pads, 9)
        frames, signature = [], sha256()
        for p in history:
            state = lift.step(state, p)
            for _ in range(9):
                frame, _audio = pipe.step(p)
                frames.append(encode(frame[::2]))
                signature.update(frame)
                if pipe.peek(0, 2048) == state[:2048]:
                    break
            else:
                raise ValueError("RAM mismatch while testing opening animation")
        return dict(first=len(pads), video=frames, sha256=signature.hexdigest())


def rejoin_limit(result):
    """Some phase differences persist through the first pipe animation."""
    stage = result["stages"][0]
    rooms = stage.get("rooms", [])
    if len(rooms) > 1:
        return min(len(result["pads"]), rooms[1]["origin"])
    first = rooms[0]["accepted"] if rooms else stage["steps"]
    return min(len(result["pads"]), first+16)


def candidates(lift, command, rom, result):
    selected = result["boot"]
    path = result["pads"]
    stop = rejoin_limit(result)
    choices = []
    for delay, title in alternatives(lift, selected, path, stop):
        candidate = render(lift, command, rom, title, path[:stop])
        choices.append(dict(delay=delay, **candidate))
    return dict(through=stop, boot=selected, candidates=choices)


def choose(lift, previous, history, job):
    """Recheck the convergence condition, including after movement refinements."""
    stop = job["end"]
    if not 0 < stop <= len(history):
        raise ValueError("title comparison outside search")
    valid = dict(alternatives(lift, previous, history, stop))
    options = [(score, delay != previous, delay) for delay, score in job["scores"] if delay in valid]
    if not options:
        raise ValueError("no compatible title waits")
    score, _, winner = min(options)
    return winner, dict(loss=score, alternatives=len(options), rejoin_by=stop)
