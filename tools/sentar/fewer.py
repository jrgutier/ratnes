"""Save a separate replay after removing an independently tested set of presses."""
from __future__ import annotations

from copy import copy
import hashlib
import json

from .emulator import format_input, gamepads
from .record import pack
from .search import extend
from .presses import buttons


def omitted(pads, audit):
    result = pads.copy()
    for index in audit["independent"]:
        event = audit["events"][index]
        bit = buttons(event["button"]) << (8 * (event["player"] - 1))
        first = event["movie_frame"] - audit["first_row"]
        for i in range(first, first + event["length"]):
            if not result[i] & bit:
                raise ValueError("press audit disagrees with the original buttons")
            result[i] &= ~bit
    return result


def companion(text, audit):
    """Edit only canonical gamepad rows in the measured suffix, preserving the opening."""
    n = audit["end_row"] + 1 - audit["first_row"]
    lines = text.splitlines(keepends=True)
    pads = gamepads([line.encode() for line in lines[-n:]])
    suffix = []
    for pad in omitted(pads, audit):
        a, b = format_input(pad, 2).split("/")
        suffix.append(f"f . {a} {b}\n")
    return "".join(lines[:-n] + suffix)


def test(machine, initial, winner, matcher, audit):
    """Check the combined change at the original clock before writing a second movie."""
    if not audit["independent"] or audit["status"] != "complete":
        return None
    candidate = copy(winner)
    candidate.pads = omitted(winner.pads, audit)
    groups = {}
    for i, indices in zip(winner.alignment, matcher.groups):
        groups.setdefault(i, []).extend(indices)
    machine.restore(initial)
    candidate.chain = b""
    candidate.loss = 0
    for i, pad in enumerate(candidate.pads):
        video = machine.play(pad)
        candidate.chain = extend(candidate.chain, video)
        score = matcher.measure(groups.get(i, ()), video)
        if score is None:
            raise ValueError("combined button removals failed the recording limits")
        candidate.loss = max(candidate.loss, score)
    candidate.state = machine.save()
    return candidate


def verify(command, options, movie, capture, matcher, trial, report, text):
    from .replay import replay, summary
    audit = report["press_audit"]
    data = companion(text, audit).encode()
    movie.write_bytes(data)
    pictures = replay(command, options, movie, capture, matcher, trial, report["start_frame"], None)
    alternate = dict(report, pictures=pictures, movie_sha256=hashlib.sha256(data).hexdigest(),
                     replay_chain_sha256=trial.chain.hex())
    inputs = [{"possible": [p]} for p in trial.pads]
    audit["alternate"] = dict(record=pack(alternate), removed=len(audit["independent"]),
                              changed_rows=sum(audit["events"][i]["length"] for i in audit["independent"]),
                              summary=summary(pictures, inputs, matcher.view.lines),
                              same_raw=alternate["replay_chain_sha256"] == report["replay_chain_sha256"])


def paths(output):
    return output.with_suffix(".fewer.rnm"), output.with_suffix(".fewer.json")


def publish(output, text, audit):
    movie, check = paths(output)
    alternate = audit["alternate"]
    data = companion(text, audit).encode()
    record = alternate["record"]
    if hashlib.sha256(data).hexdigest() != record["movie_sha256"]:
        raise ValueError("alternate movie changed after replay")
    with movie.open("xb") as out:
        out.write(data)
    with check.open("x", encoding="utf-8") as out:
        json.dump(record, out, indent=2, allow_nan=False)
        out.write("\n")
    same = "identical" if alternate["same_raw"] else "different"
    print(f"Replayed {movie} with {alternate['removed']} fewer holds and {same} raw pictures. "
          f"Independent verification record in {check}.")
