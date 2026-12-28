#!/usr/bin/env python3
"""Specialize a row relation at a known byte in a single-sided compact book.

Use only the row's own bits and sets. Keep every machine state, price,
control decision, contract declaration and binding. The proof checker must
still validate the candidate, including the instructions after each edit.
"""
import argparse
import hashlib
import json
import mmap
import os
from pathlib import Path
import struct
import tempfile

if __package__:
    from . import fold
else:
    import fold


FULL = (1 << 256) - 1


def pc(row):
    return struct.unpack_from("<H", row.state, 10)[0]


class Tables:
    def __init__(self, reader):
        data = self.data = reader.data
        at = reader.sets_at
        self.sets = [int.from_bytes(data[i:i + 32], "little")
                     for i in range(at, at + 32 * reader.set_count, 32)]
        self.index = {}
        for i, values in enumerate(self.sets):
            self.index.setdefault(values, i)
        self.start = at + 32 * reader.set_count + 4
        self.count = (reader.kinds_at - self.start) // 8192

    def values(self, row, cell):
        values = FULL
        for c, key in row.sets:
            if c == cell:
                if not 0 <= key < len(self.sets):
                    raise ValueError("unknown set")
                values &= self.sets[key]
        value, mask = row.ram.get(cell, (0, 0))
        if mask:
            values &= sum(1 << n for n in range(256) if n & mask == value)
        return values

    def section(self, key, fixed, column):
        if not 0 <= key < self.count:
            raise ValueError("unknown relation")
        pos = self.start + 8192 * key
        if column:
            cells = self.data[pos + fixed // 8:pos + 8192:32]
            return sum(1 << i for i, byte in enumerate(cells) if byte & (1 << (fixed % 8)))
        pos += 32 * fixed
        return int.from_bytes(self.data[pos:pos + 32], "little")


def specialize(row, tables, left, right, caller=None):
    """Remove one pair only if its exact remainder is already expressible."""
    found = [key for c, d, key in row.relations if (c, d) == (left, right)]
    if len(found) != 1:
        return row
    if caller is not None and (left, right, found[0]) in caller.relations:
        return row
    x = tables.values(row, left)
    y = tables.values(row, right)
    if not x or not y:
        return row
    if x & (x - 1) == 0:
        cell, values = right, y
        allowed = tables.section(found[0], x.bit_length() - 1, False)
    elif y & (y - 1) == 0:
        cell, values = left, x
        allowed = tables.section(found[0], y.bit_length() - 1, True)
    else:
        return row
    sets = row.sets
    if values & ~allowed:
        remaining = values & allowed
        if not remaining or remaining not in tables.index:
            return row
        kept = [item for item in sets if item[0] != cell]
        sets = tuple(sorted(kept + [(cell, tables.index[remaining])]))
    pair = left, right, found[0]
    return row._replace(sets=sets, relations=tuple(p for p in row.relations if p != pair))


def entries(reader, summed, pairs):
    """Advance a second cursor over entry deltas in step with the listings."""
    previous = fold.START
    for _ in range(reader.book(pairs)):
        previous = fold.decode(reader, previous, summed)
        reader.writes()
        for _ in range(reader.number()):
            reader.row(summed)
        yield previous


def listing(reader, out, head, count, end, summed, tables, args):
    """Re-encode a row delta only if either of its endpoints changed."""
    before = emitted = head
    edits = 0
    caller = None
    for i in range(count):
        start = reader.pos
        row = fold.decode(reader, before, summed)
        way = reader.pos
        call = reader.number()
        for _ in range(reader.number()):
            reader.number()
        new = row
        if call:
            caller = row if pc(row) == args.after_call else None
        elif pc(row) != args.pc:
            caller = None
        elif i and (args.after_call is None or caller is not None):
            new = specialize(row, tables, *args.pair, caller)
            edits += new is not row
        if before is not emitted or new is not row:
            out.write(fold.encode(emitted, new))
            start = way
        out.write(reader.data[start:reader.pos])
        before, emitted = row, new
    if reader.pos != end:
        raise ValueError("listing length mismatch")
    return edits


def copy_range(data, out, start, end):
    for at in range(start, end, 1 << 20):
        out.write(data[at:min(at + (1 << 20), end)])


def rewrite(data, out, args):
    if len(args.pair) != 2 or len(set(args.pair)) != 2 or not all(0 <= c < 2048 for c in args.pair):
        raise ValueError("expected two distinct RAM addresses")
    if any(x is not None and not 0 <= x <= 65535 for x in (args.pc, args.entry_pc, args.after_call)):
        raise ValueError("PC outside 0..65535")
    first = fold.Reader(data)
    version, scale, pairs, sides = first.tables()
    if sides != 1 or not scale:
        raise ValueError("expected a single side and positive price scale")
    tables = Tables(first)
    reader = fold.Reader(data)
    _, counts, _ = reader.header()
    total = counts[0][0]
    selected = set(args.contract)
    if any(k < 0 or k >= total for k in selected):
        raise ValueError("contract index out of range")
    copy_range(data, out, 0, reader.pos)
    changed = edits = 0
    for k, head in enumerate(entries(first, version == 7, pairs)):
        n, size = reader.word(), reader.word()
        if n * 3 > size or reader.pos + size > len(data):
            raise ValueError("invalid listing length")
        if (selected and k not in selected) or (args.entry_pc is not None and pc(head) != args.entry_pc):
            start = reader.skip(size)
            copy_range(data, out, start - 8, reader.pos)
            continue
        at = out.tell()
        out.write(struct.pack("<II", n, size))
        hits = listing(reader, out, head, n, reader.pos + size, version == 7, tables, args)
        if hits:
            changed += 1
            edits += hits
            end = out.tell()
            if end - at - 8 > fold.U32:
                raise ValueError("listing too large")
            out.seek(at + 4)
            out.write(struct.pack("<I", end - at - 8))
            out.seek(end)
    if reader.pos != len(data):
        raise ValueError("trailing bytes after compact listings")
    if not edits:
        raise ValueError("no matching relation could be specialized")
    return dict(contracts=total, changed_contracts=changed, changed_rows=edits)


def run(args):
    if args.book.is_symlink() or not args.book.is_file():
        raise ValueError("expected a regular input book")
    if os.path.lexists(args.output):
        raise ValueError("output already exists")
    with args.book.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        if hashlib.sha256(data).hexdigest() != args.expect:
            raise ValueError("unexpected input digest")
        with tempfile.NamedTemporaryFile(dir=args.output.parent) as out:
            report = rewrite(data, out, args)
            out.seek(0)
            digest = hashlib.sha256()
            for block in iter(lambda: out.read(1 << 20), b""):
                digest.update(block)
            os.link(out.name, args.output)
    report.update(input_sha256=args.expect, candidate_sha256=digest.hexdigest(), requires_replay=True)
    print(json.dumps(report, sort_keys=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("book", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--expect", required=True, help="SHA-256 of the input book")
    parser.add_argument("--pc", type=fold.integer, required=True, help="instruction to simplify")
    parser.add_argument("--pair", type=fold.integer, nargs=2, required=True, metavar=("LEFT", "RIGHT"))
    parser.add_argument("--entry-pc", type=fold.integer, help="restrict by contract entry PC")
    parser.add_argument("--after-call", type=fold.integer,
                        help="only consecutive rows after a call at this PC that lacks the pair")
    parser.add_argument("--contract", type=fold.integer, action="append", default=[],
                        help="restrict to a zero-based contract index (repeatable)")
    try:
        run(parser.parse_args())
    except (ValueError, OSError) as err:
        parser.error(str(err))


if __name__ == "__main__":
    main()
