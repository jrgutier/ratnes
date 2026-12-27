#!/usr/bin/env python3
"""Save compact mask comparisons for repeated price or availability sweeps.

The answers only rank candidates. They do not authorize a proof transfer.
"""
import argparse
from bisect import bisect_right
from collections import OrderedDict, defaultdict
import csv
from functools import lru_cache
import hashlib
from operator import itemgetter
from pathlib import Path
import struct
import sys

if __package__:
    from . import compatibility, frontier
else:
    import compatibility
    import frontier


MAGIC = b"RMSK1"
HEADER = struct.Struct("<5sIII")
LABEL = struct.Struct("<Q")
QUERY = struct.Struct("<QIH")
CELL = struct.Struct("<HI")
BLOCK_CELLS = 64
HASH_SIZE = 32
INPUTS = ("source", "queries", "destination", "receivers")


def label(value):
    if not 0 <= value < 1 << 64:
        raise ValueError("mask plan labels must fit in 64 bits")
    return value


def encode(footprint, receivers, queries):
    """Store each distinct conflict bitset once, including PC eligibility."""
    if len(footprint) != HASH_SIZE * len(INPUTS):
        raise ValueError("expected exactly four input digests")
    body = bytearray()
    positions = {}
    seen = set()
    for key, eligible, conflicts in queries:
        if key in seen:
            raise ValueError("duplicate query")
        seen.add(key)
        pc = positions.setdefault(eligible, len(positions))
        cells = sorted(conflicts)
        body.extend(QUERY.pack(label(key), pc, len(cells)))
        for c, bits in cells:
            body.extend(CELL.pack(c, positions.setdefault(bits, len(positions))))
    header = bytearray(HEADER.pack(MAGIC, len(receivers), len(seen), len(positions)))
    header.extend(footprint)
    for key in receivers:
        header.extend(LABEL.pack(label(key)))
    size = (len(receivers) + 7) // 8
    for bits in positions:
        header.extend(bits.to_bytes(size, "little"))
    header.extend(body)
    return header


def take(data, position, size):
    if position + size > len(data):
        raise ValueError("truncated mask plan")
    return data[position:position + size]


def _decode(data, kinds, counts):
    """Check cell order and group the indices in order of first use."""
    groups = {} if counts else defaultdict(list)
    prev = -1
    for c, index in CELL.iter_unpack(data):
        if not prev < c <= 2050 or index >= kinds:
            raise ValueError("invalid conflict")
        if counts:
            groups[index] = groups.get(index, 0) + 1
        else:
            groups[index].append(c)
        prev = c
    return prev, groups


def _blocks(data, kinds, decode, prev=-1, groups=None):
    """Extend the counts, checking order across every block boundary."""
    size = BLOCK_CELLS * CELL.size
    if groups is None:
        groups = {}
    for start in range(0, len(data), size):
        # A Plan can be backed by a mutable buffer. Keep immutable cache keys
        # and check the boundary against this row even on a cache hit.
        block = bytes(data[start:start + size])
        if CELL.unpack_from(block)[0] <= prev:
            raise ValueError("invalid conflict")
        prev, partial = decode(block, kinds, True)
        for index, n in partial.items():
            groups[index] = groups.get(index, 0) + n
    return prev, groups


def _prefix_cache():
    """Bound a sweep by the bytes and histogram entries it actually retains."""
    recent = OrderedDict()
    size = groups = 0

    def prefix(data, kinds, decode):
        nonlocal size, groups
        key = data, kinds
        hit = recent.get(key)
        if hit is not None:
            recent.move_to_end(key)
            return hit
        prev, counts = _blocks(data, kinds, decode)
        size += len(data)
        groups += len(counts)
        # A single prefix has at most 2,051 cells. Sparse histograms can
        # share space even when the whole plan contains many distinct masks.
        while size > 2 << 20 or groups > 32768 or len(recent) >= 512:
            (old, _), (_, values) = recent.popitem(last=False)
            size -= len(old)
            groups -= len(values)
        recent[key] = prev, counts
        return prev, counts

    return prefix


def _weights(data, kinds, decode, prefix):
    """Share a long prefix when the last conflicts vary between rows."""
    size = BLOCK_CELLS * CELL.size
    split = (len(data) // size - 1) * size
    if split < 2 * size:
        return _blocks(data, kinds, decode)[1]
    # Retain immutable bytes and counts only within this sweep. Even a hit
    # has to validate the first suffix cell against the last prefix cell.
    prev, counts = prefix(bytes(data[:split]), kinds, decode)
    return _blocks(data[split:], kinds, decode, prev, counts.copy())[1]


class Plan:
    def __init__(self, data):
        data = memoryview(data)
        tag, width, self.count, kinds = HEADER.unpack_from(data)
        if tag != MAGIC or not min(width, self.count, kinds):
            raise ValueError("invalid mask plan header")
        offset = HEADER.size
        size = HASH_SIZE * len(INPUTS)
        self.footprint = take(data, offset, size)
        offset += size
        size = width * LABEL.size
        self.receivers = [k for k, in LABEL.iter_unpack(take(data, offset, size))]
        if len(set(self.receivers)) != width:
            raise ValueError("duplicate receiver")
        offset += size
        size = (width + 7) // 8
        table = take(data, offset, size * kinds)
        self.masks = [int.from_bytes(table[i:i + size], "little")
                      for i in range(0, len(table), size)]
        if any(bits.bit_length() > width for bits in self.masks):
            raise ValueError("mask has stray bits")
        self.body = data[offset + len(table):]

    def _queries(self, counts, indexed=False):
        position = 0
        seen = set()
        decode = lru_cache(maxsize=512)(_decode) if counts and self.count > 1 else None
        if decode is not None:
            prefix = _prefix_cache()
        for _ in range(self.count):
            kinds = len(self.masks)
            key, pc, n = QUERY.unpack_from(self.body, position)
            if key in seen or pc >= kinds or n > 2051:
                raise ValueError("invalid query")
            seen.add(key)
            position += QUERY.size
            data = take(self.body, position, n * CELL.size)
            if decode is not None and n >= 2 * BLOCK_CELLS:
                groups = _weights(data, kinds, decode, prefix)
                # Unrelated rows rarely share work. Fall back to one pass.
                info = decode.cache_info()
                if info.misses >= 64 and info.hits * 4 < info.misses:
                    prefix = decode = None
            else:
                _, groups = _decode(data, kinds, counts)
            position += n * CELL.size
            yield key, pc if indexed else self.masks[pc], groups
        if position != len(self.body):
            raise ValueError("trailing mask plan bytes")

    def queries(self):
        """Group the conflicting cells by their receiver mask."""
        yield from self._queries(False)

    def weights(self, *, indexed=False):
        """Count conflicts, optionally retaining the PC mask's table index."""
        yield from self._queries(True, indexed)

    def rank(self, filters):
        """Apply every fee filter to one sum. Keep all ties in receiver order."""
        for key, pc, groups in self.queries():
            counts = ((self.masks[i], len(cells)) for i, cells in groups.items())
            planes = compatibility.distances(counts)
            for cutoff, mask in filters.items():
                eligible = mask & pc
                distance, ties = compatibility.minimum(planes, eligible)
                first = ties & -ties
                missing = sorted(c for i, cells in groups.items()
                                 if self.masks[i] & first for c in cells)
                yield key, cutoff, compatibility.Result(eligible, ties, distance, tuple(missing))


def common_weights(left, right):
    """Return the contribution that can be counted once for both inputs."""
    if len(left) > len(right):
        left, right = right, left
    return {i: min(n, right[i]) for i, n in left.items() if i in right}


def _batch_weights(rows):
    """Only masks present in every row can contribute to the shared sum."""
    first = rows[0][2]
    if len(rows) == 1:
        return first.copy()
    if len(rows) == 2:
        return common_weights(first, rows[1][2])
    # A GPU batch can contain hundreds of rows. Intersect the indices first
    # to avoid building a new dictionary of partial minima at each step.
    indices = set(first)
    groups = [first]
    for _, _, weights in rows[1:]:
        indices.intersection_update(weights)
        if not indices:
            return {}
        groups.append(weights)
    return {i: min(map(itemgetter(i), groups)) for i in first if i in indices}


def shared(rows, masks):
    """Sum the minimum multiplicity of each conflict mask across a batch."""
    common = _batch_weights(rows)
    return common, compatibility.distances((masks[i], n) for i, n in common.items())


def residual(weights, common):
    for i, n in weights.items():
        left = n - common.get(i, 0)
        if left:
            yield i, left


def bitmap(positions):
    """Pack strictly increasing receiver positions without a wide shift per bit."""
    if not positions:
        return 0
    start, end = positions[0], positions[-1]
    if end - start + 1 == len(positions):
        return ((1 << len(positions)) - 1) << start
    bits = bytearray((end >> 3) + 1)
    for i in positions:
        bits[i >> 3] |= 1 << (i & 7)
    return int.from_bytes(bits, "little")


def _offers(data):
    names, rows = frontier.table(data, ("label", "fee"))
    label, price = names.index("label"), names.index("fee")
    group = names.index("group") if "group" in names else None
    offers = {}
    groups = set()
    previous = offer = None
    for row in rows:
        key = frontier.number(row[label])
        if key in offers:
            raise ValueError("duplicate price label")
        name = row[group] if group is not None else ""
        # Consecutive slots often share the same fee and group. Only reuse
        # the tuple if the fee text itself has already passed validation.
        if offer is None or row[price] != previous or name != offer[1]:
            previous = row[price]
            offer = (frontier.number(previous), name)
            if name:
                groups.add(name)
        offers[key] = offer
    return offers, groups


def prices(data, labels, exclude, cutoffs):
    """Build one bitmap per distinct requested threshold, in receiver order."""
    offers, groups = _offers(data)
    if offers.keys() != set(labels):
        raise ValueError("expected exactly one price for every receiver")
    if set(exclude) - groups:
        raise ValueError("unknown excluded group")
    # A receiver becomes eligible at the highest cutoff it meets. Prices
    # often come in long runs. Bucket zero never qualifies for this sweep.
    filters = dict.fromkeys(cutoffs)
    levels = sorted(filters)
    buckets = [[] for _ in range(len(levels) + 1)]
    previous, index = None, 0
    for i, key in enumerate(labels):
        fee, group = offers[key]
        if group in exclude:
            continue
        if fee != previous:
            index = bisect_right(levels, fee)
            previous = fee
        if index:
            buckets[index].append(i)
    active = 0
    for cutoff in reversed(levels):
        positions = buckets.pop()
        if positions:
            active |= bitmap(positions)
        filters[cutoff] = active
    return offers, filters


def stamps(paths):
    stats = (p.stat() for p in paths)
    return [(s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns) for s in stats]


def build(args):
    paths = (args.book, args.queries, args.into or args.book, args.receivers)
    before = stamps(paths)
    queries, receivers, source, index = compatibility.prepare(args)
    inputs = {path: bytes.fromhex(frontier.digest(path)) for path in dict.fromkeys(paths)}
    if before != stamps(paths):
        raise ValueError("input changed during indexing")
    comparisons = index.comparisons(source, queries.values())
    records = ((k, pc, cells) for k, (pc, cells) in zip(queries, comparisons))
    raw = encode(b"".join(inputs[p] for p in paths), receivers, records)
    with args.out.open("xb") as stream:
        stream.write(raw)
    print(hashlib.sha256(raw).hexdigest())


def load(path, expected):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("mask plan digest mismatch")
    return Plan(raw)


_BYTE_COUNTS = bytes(bin(i).count("1") for i in range(256))


def _count_bytes(bits):
    """Count wide masks on Python 3.9 without expanding them to binary text."""
    data = abs(bits).to_bytes((bits.bit_length() + 7) // 8, "little")
    return sum(data.translate(_BYTE_COUNTS))


count = getattr(int, "bit_count", _count_bytes)


def sweep(args):
    plan = load(args.plan, args.expect)
    fees, filters = prices(args.fees.read_bytes(), plan.receivers, set(args.exclude),
                           args.cutoff)
    out = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    out.writerow(("label", "cutoff", "eligible", "first", "fee", "distance", "ties", "cells"))
    for key, cutoff, result in plan.rank(filters):
        i = (result.winners & -result.winners).bit_length() - 1
        first = plan.receivers[i] if i >= 0 else None
        fee = fees[first][0] if first is not None else None
        out.writerow((key, cutoff, count(result.eligible), first, fee, result.distance,
                      count(result.winners), ",".join(map(str, result.cells))))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    save = commands.add_parser("build", help="index selected byte masks in a new file")
    save.add_argument("book", type=Path)
    save.add_argument("queries", type=Path)
    save.add_argument("receivers", type=Path)
    save.add_argument("--into", type=Path)
    save.add_argument("--out", required=True, type=Path)
    save.set_defaults(action=build)
    rank = commands.add_parser("sweep", help="rank receivers at one or more minimum fees")
    rank.add_argument("plan", type=Path)
    rank.add_argument("fees", type=Path, help="TSV with label, fee and optional group")
    rank.add_argument("--expect", required=True, help="SHA-256 printed by build")
    rank.add_argument("--cutoff", type=frontier.number, action="append", required=True)
    rank.add_argument("--exclude", action="append", default=[], help="omit a receiver group")
    rank.set_defaults(action=sweep)
    args = parser.parse_args()
    try:
        args.action(args)
    except (OSError, ValueError, csv.Error, struct.error) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
