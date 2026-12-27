"""Summarize a witnessed frame with ratnes's proved port operations.

The observer, equality checks and search integration here are ordinary
runtime code. A new trace is required for every remaining representative.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import struct
import subprocess

from .capture import digest

ROOT = Path(__file__).resolve().parents[2]
FULL = 0xffff
MAX_STATE = 16 << 20


def build(path, toolchain):
    """Reuse the dev build's crate graph. Keep make output off the worker's JSON channel."""
    cmd = ["make", "-f", "Makefile", "-f", "tools/sentar/probe.mk", "RATTLE=" + str(toolchain),
           "SENTAR_PROBE=" + str(path), "sentar-probe"]
    result = subprocess.run(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if result.returncode:
        raise ValueError("failed to build the sentar lift probe\n" + result.stdout.decode(errors="replace")[-2000:])


def executable(folder):
    name = os.environ.get("SENTAR_PROBE")
    if name:
        return Path(name).resolve()
    toolchain = Path(os.environ.get("RATTLE", "/rattle/rattle"))
    if not (toolchain / "build/rattle").is_file():
        raise ValueError("--lift needs the Linux builder or a matching binary in SENTAR_PROBE")
    path = Path(folder, "probe")
    build(path, toolchain)
    return path


@contextmanager
def observer(pipe, options):
    if not getattr(options, "lift", False):
        yield None
        return
    # --console is never passed by sentar. A movie with a microphone
    # implicitly selects hardwired Famicom pads in src/console.rt.
    header = Path(pipe.opening[2]).read_bytes().split(b"\nf ", 1)[0].splitlines()
    if any(line.startswith(b"microphone ") for line in header):
        raise ValueError("--lift requires standard NES gamepads without a microphone")
    config = getattr(options, "game_lift", None)
    if config and config["rom_sha256"] != digest(options.rom):
        raise ValueError("game lift does not match this cartridge SHA-256")
    program = executable(pipe.source.parent)
    with subprocess.Popen([str(program), str(options.rom)], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
        yield Probe(child, digest(program), config)


@dataclass(frozen=True)
class Masks:
    picture: int = FULL
    state: int = FULL
    erased: bool = False
    shared: bool = False
    retained: tuple = ()

    def choose(self, accepted, terminal):
        if not accepted or terminal or self.erased:
            return self.picture
        return self.state


class Probe:
    def __init__(self, child, identity, config=None):
        self.child = child
        self.config = config
        self.stats = dict(probe_sha256=identity, probes=0, fallbacks={}, reads=0, latches=0, high_reads=0,
                          overwrites=0, rejected_skips=0, accepted_skips=0, logical_trials=0)
        if config:
            self.stats["game"] = dict(profile=config, groups=0, largest_group=0, checks=0,
                                      varying_reads=0, joins=0, carried=0, refusals={}, shared_actions=0)

    def skip(self, reason):
        counts = self.stats["fallbacks"]
        counts[reason] = counts.get(reason, 0) + 1
        return Masks()

    def check(self, parent, pad, child, picture, another, cells=()):
        self.stats["probes"] += 1
        if len(picture) != 256 * 240 * 2 or not (0 < len(parent) <= MAX_STATE and 0 < len(child) <= MAX_STATE):
            return self.skip("size")
        head = struct.pack("<IIHBB", len(parent), len(child), pad, another, len(cells))
        request = b"".join(struct.pack("<HB", address, mask) for address, mask in cells)
        self.child.stdin.write(head + request + parent + child + picture)
        self.child.stdin.flush()
        words = self.child.stdout.readline(256).split()
        if len(words) == 2 and words[0] == b"skip":
            return self.skip(words[1].decode("ascii"))
        if len(words) != 10 or words[0] != b"ok":
            raise ValueError("lost the sentar lift probe or received an invalid reply")
        read, full, erased, reads, latches, high, reason, ram_reads, pending = map(int, words[1:])
        if (not 0 <= read <= full <= FULL or read & ~full or erased not in (0, 1) or
                (erased and not another) or min(reads, latches, high, ram_reads) < 0 or high > reads
                or reason not in range(4) or not 0 <= pending < (1 << len(cells))
                or not cells and (reason or ram_reads)):
            raise ValueError("inconsistent lift masks")
        self.stats["reads"] += reads
        self.stats["latches"] += latches
        self.stats["high_reads"] += high
        self.stats["overwrites"] += erased
        if cells:
            stats = self.stats["game"]
            stats["checks"] += 1
            stats["varying_reads"] += ram_reads
            if reason:
                label = ("", "cpu", "bus", "dma")[reason]
                stats["refusals"][label] = stats["refusals"].get(label, 0) + 1
            else:
                stats["joins"] += 1
                stats["carried"] += int(bool(pending))
        retained = tuple(addr for i, (addr, _) in enumerate(cells) if pending & (1 << i))
        return Masks(read, full, bool(erased), bool(cells) and not reason, retained)

    def account(self, trials):
        shared = self.stats.get("game", {}).get("shared_actions", 0)
        self.stats["logical_trials"] = trials + shared + self.stats["rejected_skips"] + self.stats["accepted_skips"]


class Partition:
    """Remove the siblings justified by *this* witness, including path-dependent polls."""

    def __init__(self, actions):
        self.actions = actions
        self.remaining = set(actions)
        self.mask = None
        self.buckets = {}

    def group(self, pad, mask):
        if mask == FULL:
            self.remaining.remove(pad)
            return (pad,)
        if self.mask != mask:
            self.mask = mask
            self.buckets.clear()
            for p in self.actions:
                if p in self.remaining:
                    self.buckets.setdefault(p & mask, []).append(p)
        # The caller visits actions in rank order. A singleton may have
        # been taken since the previous query, without changing this mask.
        group = tuple(p for p in self.buckets.pop(pad & mask) if p in self.remaining)
        self.remaining.difference_update(group)
        return group


def order(actions, previous):
    from .search import opposing
    return sorted(actions, key=lambda p: (opposing(p), bin(previous ^ p).count("1"), bin(p).count("1"), p))


def branches(search, parent, step, actions, cells=()):
    """All skipped labels are retained on the corresponding incoming edge."""
    probe = search.probe
    another = step + 1 < len(search.matcher.groups)
    partition = Partition(order(actions, parent.pad))
    useful = True
    for pad in partition.actions:
        if pad not in partition.remaining:
            continue
        video = search.machine.branch(parent.state, pad)
        score = search.matcher.compare(step, video)
        search.stats["trials"] += 1
        checking = cells or (useful and len(partition.remaining) > 1)
        state = search.machine.save() if checking or score is not None else None
        result = Masks()
        if checking:
            result = probe.check(parent.state, pad, state, video, another and score is not None, cells)
            mask = result.choose(score is not None, search.terminal)
            # Once a trial actually consumed every varying bit, probing
            # the rest often costs more than ordinary enumeration. Missing
            # an optimization on a different control path is harmless.
            if not cells and (mask == FULL or (mask & 255 == 255 and all(p < 256 for p in partition.remaining))):
                useful = False
        choices = partition.group(pad, result.choose(score is not None, search.terminal))
        key = "rejected_skips" if score is None else "accepted_skips"
        probe.stats[key] += len(choices) - 1
        if score is not None or cells:
            yield choices, video, state, score, result


def successors(search, frontier, step):
    """Reuse one transition across parents only after this action's RAM check."""
    from .game_lift import carry, families
    probe = search.probe
    stats = probe.stats.get("game")
    for parents, cells in families(frontier, probe.config, stats):
        trials = branches(search, parents[0], step, search.options.pads, cells)
        for choices, video, state, score, result in trials:
            if score is not None:
                yield parents[0], choices, video, state, score
            if result.shared:
                stats["shared_actions"] += (len(parents) - 1) * len(choices)
                if score is not None:
                    for parent in parents[1:]:
                        child = carry(result.retained, parents[0].state, parent.state, state)
                        yield parent, choices, video, child, score
            else:
                # The entire class might behave differently on each
                # other parent, including when the first picture failed.
                for parent in parents[1:]:
                    for labels, raw, child, value, _ in branches(search, parent, step, choices):
                        yield parent, labels, raw, child, value


class Alternatives:
    """Lazy backtracking skips only branches already known to have failed.

    When a child survives, iteration of the parent cannot resume until
    every continuation of that child has failed. A trial or state cutoff
    exits the whole search. Store masks, never one big pad list per level.
    """

    def __init__(self, choices, probe):
        self.choices = choices
        self.probe = probe
        self.covered = {}
        self.active = True

    def __next__(self):
        while True:
            pad = next(self.choices)
            for mask, tested in self.covered.items():
                value = pad & mask
                if value in tested:
                    key = "accepted_skips" if tested[value] else "rejected_skips"
                    self.probe.stats[key] += 1
                    break
            else:
                return pad

    def observe(self, parent, pad, state, video, accepted, another):
        result = self.probe.check(parent, pad, state, video, accepted and another)
        mask = result.choose(accepted, not another)
        if mask == FULL:
            self.active = False
        else:
            self.covered.setdefault(mask, {})[pad & mask] = accepted
