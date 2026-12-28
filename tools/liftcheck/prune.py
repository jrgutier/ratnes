#!/usr/bin/env python3
"""Remove uncalled contracts from a one-sided compact RLTJ gate book.

Only for an auxiliary --gate-joint whose public entries are its bonds. A
separate reference to a contract number would become stale. The output is
a candidate for a fresh liftcheck replay. See docs/semantics-lift.md.
"""
import argparse
from array import array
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


def bindings(reader, counts):
    tags = set()
    result = []
    for _ in range(reader.word()):
        tag, root, n = reader.word(), reader.word(), reader.short()
        if tag in tags or root >= len(counts) or n != counts[root]:
            raise ValueError("duplicate bond tag, unknown contract or wrong exit count")
        tags.add(tag)
        result.append((tag, root, n, reader.skip(4 * n)))
    if not result:
        raise ValueError("expected at least one bond")
    return result


def listing_index(reader, count):
    offsets = array("Q")
    rows = 0
    for _, _, n in reader.listings([(count, 0)]):
        # The generator stops at the end of each length-delimited listing.
        offsets.append(reader.pos)
        rows += n
    return offsets, rows


class Book:
    def __init__(self, data):
        self.data = data
        reader = fold.Reader(data)
        version, scale, pairs, sides = reader.tables()
        if sides != 1 or not scale:
            raise ValueError("expected a single side and positive price scale")
        self.summed = version == 7
        self.count_at = reader.pos + 256 + (pairs + 7) // 8
        exits = array("I")
        self.count, _ = reader.contracts(self.summed, pairs, exits)
        self.bonds_at = reader.pos
        self.bonds = bindings(reader, exits)
        self.start = reader.pos
        self.ends, self.rows = listing_index(reader, self.count)

    def offset(self, k):
        return self.ends[k - 1] if k else self.start

    def calls(self, reader, k):
        reader.pos = self.offset(k)
        rows = reader.word()
        reader.skip(4)
        for _ in range(rows):
            reader.row(self.summed)
            at = reader.pos
            call = reader.number()
            if call > self.count:
                raise ValueError("call outside the book")
            if call:
                yield at, call - 1
            for _ in range(reader.number()):
                reader.number()
        if reader.pos != self.ends[k]:
            raise ValueError("listing length mismatch")

    def closure(self):
        """Follow every call, including forward references and cycles."""
        todo = {root for _, root, _, _ in self.bonds}
        sites = {}
        reader = fold.Reader(self.data)
        while todo:
            k = todo.pop()
            sites[k] = array("Q")
            for at, target in self.calls(reader, k):
                sites[k].append(at)
                if target not in sites:
                    todo.add(target)
        return sites

    def declarations(self, out, ids):
        reader = fold.Reader(self.data)
        copy_range(self.data, out, 0, self.count_at)
        out.write(struct.pack("<I", len(ids)))
        reader.pos = self.count_at + 4
        previous = emitted = fold.START
        for k in range(self.count):
            start = reader.pos
            entry = fold.decode(reader, previous, self.summed)
            if k in ids and k and k - 1 not in ids:
                # Only the entry delta spans contracts. Writes start empty,
                # and the first exit and first listing row start at entry.
                out.write(fold.encode(emitted, entry))
                start = reader.pos
            reader.writes()
            for _ in range(reader.number()):
                reader.row(self.summed)
            if k in ids:
                out.write(self.data[start:reader.pos])
                emitted = entry
            previous = entry
        if reader.pos != self.bonds_at:
            raise ValueError("misaligned compact declarations")
        out.write(struct.pack("<I", len(self.bonds)))
        for tag, root, n, at in self.bonds:
            out.write(struct.pack("<IIH", tag, ids[root], n))
            out.write(self.data[at:at + 4 * n])

    def write_listing(self, reader, out, k, sites, ids):
        start = self.offset(k)
        reader.pos = start
        rows, size = reader.word(), reader.word()
        dest = out.tell()
        for at in sites:
            reader.pos = at
            old = reader.number() - 1
            if ids[old] != old:
                out.write(self.data[start:at])
                out.write(fold.number(ids[old] + 1))
                start = reader.pos
        copy_range(self.data, out, start, self.ends[k])
        end = out.tell()
        if end - dest - 8 != size:
            out.seek(dest + 4)
            out.write(struct.pack("<I", end - dest - 8))
            out.seek(end)
        return rows


def copy_range(data, out, start, end):
    for at in range(start, end, 1 << 20):
        out.write(data[at:min(at + (1 << 20), end)])


def rewrite(data, out):
    book = Book(data)
    sites = book.closure()
    ids = {k: i for i, k in enumerate(sorted(sites))}
    if len(ids) == book.count:
        copy_range(data, out, 0, len(data))
        rows = book.rows
    else:
        book.declarations(out, ids)
        reader = fold.Reader(data)
        rows = sum(book.write_listing(reader, out, k, sites[k], ids) for k in ids)
    return dict(contracts=book.count, retained=len(ids), bonds=len(book.bonds),
                rows=book.rows, retained_rows=rows, input_bytes=len(data), output_bytes=out.tell())


def run(args):
    if args.book.is_symlink() or not args.book.is_file():
        raise ValueError("expected a regular input book")
    if os.path.lexists(args.output):
        raise ValueError("output already exists")
    with args.book.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        if hashlib.sha256(data).hexdigest() != args.expect:
            raise ValueError("unexpected input digest")
        with tempfile.NamedTemporaryFile(dir=args.output.parent) as out:
            report = rewrite(data, out)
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
    try:
        run(parser.parse_args())
    except (OSError, ValueError) as err:
        parser.error(str(err))


if __name__ == "__main__":
    main()
