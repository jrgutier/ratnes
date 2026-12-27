"""Split independent movie edits and keep completed replays in a trusted directory."""
import hashlib
import json
import os
from pathlib import Path
import tempfile

from . import movies, verdict
from .emulator import Unjudged, file_sha256


def partition(edits, shard, report):
    """Include the baseline in every part, then distribute distinct edits in order."""
    index, count = shard or (1, 1)
    if not 1 <= index <= count:
        raise movies.MovieError("use --shard INDEX COUNT with 1 <= INDEX <= COUNT")
    seen = 0
    baseline = False
    for change in edits:
        # For splice, later zero offsets are actual edits.
        if change[2] == 0 and not baseline:
            baseline = True
            yield change, True
        else:
            if seen % count == index - 1:
                yield change, False
            seen += 1
    if shard:
        report["shard"] = {"index": index, "count": count, "total-edits": seen}


def encode(value):
    return (json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":")) + "\n").encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def identity(emulator, rom, category):
    folder = Path(__file__).parent
    modules = ("category", "claims", "emulator", "movies", "regions", "verdict")
    return {"format": verdict.FORMAT, "rom-sha256": file_sha256(rom),
            "category-sha256": category.sha256, "executable-sha256": emulator.sha256(),
            "sources": {name: file_sha256(folder / (name + ".py")) for name in modules}}


def complete(receipt):
    return (receipt["verdict"] in (verdict.VERIFIED, verdict.REJECTED)
            and not any(reason["result"] == verdict.NOT_JUDGED for reason in receipt["reasons"]))


def trial_record(receipt):
    """Use one representation if a rejected edit is later replayed as the original."""
    if receipt["format"] == verdict.FORMAT and receipt["checks"]["events"] == verdict.FAILED:
        missing = [name for name, s in receipt["splits"].items() if not s["happened"]]
        return {**receipt, "format": verdict.MISSED, "missing": missing,
                "splits": None, "final-state-sha256": None}
    return receipt


class Store:
    def __init__(self, directory, emulator, rom, category):
        self.inputs = identity(emulator, rom, category)
        self.endpoints = (category.start, category.end)
        self.folder = Path(directory) / digest(encode(self.inputs))
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)

    def matches(self, receipt, movie):
        if receipt["format"] == verdict.MISSED:
            if (receipt["verdict"] != verdict.REJECTED or receipt["checks"]["events"] != verdict.FAILED
                    or receipt["interval"] is not None or receipt["splits"] is not None
                    or not any(name in receipt["missing"] for name in self.endpoints)):
                return False
        elif receipt["format"] != verdict.FORMAT:
            return False
        return (all(receipt[k] == v for k, v in self.inputs.items() if k not in ("sources", "format"))
                and receipt["movie-sha256"] == movie and receipt["claim"] is None
                and receipt["tolerance-frames"] == 1 and complete(receipt))

    def read(self, movie):
        path = self.folder / (movie + ".json")
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            return None
        try:
            record = json.loads(data)
            receipt = record["receipt"]
            if (record["inputs"] == self.inputs and self.matches(receipt, movie)
                    and record["sha256"] == digest(encode(receipt))):
                return receipt
        except (KeyError, ValueError, TypeError):
            pass
        raise Unjudged("damaged or mismatched trial record " + str(path))

    def publish(self, movie, receipt):
        if not complete(receipt):
            return
        receipt = trial_record(receipt)
        if not self.matches(receipt, movie):
            raise Unjudged("the replay inputs changed during the search")
        record = {"inputs": self.inputs, "receipt": receipt, "sha256": digest(encode(receipt))}
        path = self.folder / (movie + ".json")
        # Only expose closed files. Two workers may finish the same movie.
        with tempfile.TemporaryDirectory(dir=self.folder) as d:
            temp = Path(d) / "result"
            temp.write_bytes(encode(record))
            try:
                os.link(temp, path)
            except FileExistsError:
                if self.read(movie) != receipt:
                    raise Unjudged("different replay results for the same movie")
