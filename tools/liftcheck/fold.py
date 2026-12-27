#!/usr/bin/env python3
"""Generate smaller terminal contracts for a fresh, independent liftcheck replay.

Input and output are compact one-sided RLTJ books. No gate is removed and no
verdict is produced. The semantics of rows and bonds are in docs/semantics-lift.md.
"""
import argparse
from collections import namedtuple
import hashlib
import json
import mmap
import os
from pathlib import Path
import struct
import sys
import tempfile

if __package__:
    from .bookstats import Reader
else:
    from bookstats import Reader


Row = namedtuple("Row", "state ram price sets relations limits")
START = Row(bytes(13) + bytes([2] * 5 + [0] * 4 + [2] + [0] * 4), {}, 0, (), (), ())
FIELDS = tuple((n, 2) for n in range(0, 12, 2)) + ((12, 11), (23, 4))
U32 = (1 << 32) - 1


def number(value):
    if not 0 <= value <= U32:
        raise ValueError("compact number out of range")
    if value < 192:
        return bytes([value])
    if value < 16320:
        upper, lower = divmod(value - 192, 256)
        return bytes([192 + upper, lower])
    return struct.pack("<BI", 255, value)


class Projection:
    """Reuse the retained sets until a delta touches one of their cells."""

    def __init__(self, cells):
        self.cells = frozenset(cells)
        self.cached = None

    def changed(self, cell):
        if cell >= 2048 or cell in self.cells:
            self.cached = None

    def sets(self, pairs):
        if self.cached is None:
            self.cached = tuple(p for p in pairs if p[0] >= 2048 or p[0] in self.cells)
        return self.cached


def patch(reader, before, width, projection=None):
    items = []
    pos = 0
    for _ in range(reader.number()):
        count, kind = divmod(reader.number(), 4)
        end = pos + count
        if end > len(before) or (kind < 2 and end == len(before)) or kind == 3:
            raise ValueError("invalid list edit")
        items.extend(before[pos:end])
        if kind == 0:
            items.append((*before[end][:-1], reader.number()))
        elif kind == 2:
            items.append(tuple(reader.number() for _ in range(width + 1)))
        if projection is not None:
            projection.changed(before[end][0] if kind == 1 else items[-1][0])
        pos = end + (kind != 2)
    items.extend(before[pos:])
    return tuple(items)


def registers(reader, before):
    fields = reader.byte()
    state = bytearray(before)
    for bit, (start, length) in enumerate(FIELDS):
        if fields & (1 << bit):
            if bit == 7:
                ticks = struct.unpack_from("<I", state, start)[0]
                struct.pack_into("<I", state, start, (ticks - reader.number()) & U32)
            else:
                at = reader.skip(length)
                state[start:start + length] = reader.data[at:at + length]
    return bytes(state)


def ram_delta(reader, before):
    ram = before.copy()
    for _ in range(reader.number()):
        cell, value, mask = struct.unpack_from("<HBB", reader.data, reader.skip(4))
        if cell >= 2048:
            raise ValueError("invalid RAM address")
        if mask:
            ram[cell] = (value, mask)
        else:
            ram.pop(cell, None)
    return ram


def decode(reader, before, summed, projection=None):
    flags = reader.byte()
    if flags & (128 if summed else 192) or flags & 12 == 12:
        raise ValueError("invalid compact row flags")
    state = registers(reader, before.state) if flags & 1 else before.state
    ram = ram_delta(reader, before.ram) if flags & 2 else before.ram
    price = before.price
    if flags & 12:
        price += reader.number() * (1 if flags & 4 else -1)
        if not 0 <= price <= U32:
            raise ValueError("invalid price delta")
    sets = patch(reader, before.sets, 1, projection) if flags & 16 else before.sets
    relations = patch(reader, before.relations, 2) if flags & 32 else before.relations
    limits = patch(reader, before.limits, 1) if flags & 64 else before.limits
    return Row(state, ram, price, sets, relations, limits)


def edits(old, new):
    """Delta-code list edits, including consecutive insertions at the same cursor."""
    if old == new:
        return b""
    out = bytearray()
    i = j = kept = count = 0
    while i < len(old) or j < len(new):
        if i < len(old) and j < len(new) and old[i] == new[j]:
            kept += 1
            i += 1
            j += 1
            continue
        if j == len(new) or i < len(old) and old[i][:-1] < new[j][:-1]:
            out += number(4 * kept + 1)
            i += 1
        elif i < len(old) and old[i][:-1] == new[j][:-1]:
            out += number(4 * kept) + number(new[j][-1])
            i += 1
            j += 1
        else:
            out += number(4 * kept + 2)
            for field in new[j]:
                out += number(field)
            j += 1
        kept = 0
        count += 1
    return number(count) + out


def state_bytes(old, new):
    result = bytearray()
    flags = 0
    for bit, (start, length) in enumerate(FIELDS):
        a, b = old[start:start + length], new[start:start + length]
        if a != b:
            flags |= 1 << bit
            if bit == 7:
                result += number((int.from_bytes(a, "little") - int.from_bytes(b, "little")) & U32)
            else:
                result += b
    return bytes([flags]) + result


def encode(old, new):
    buf = bytearray()
    flags = 0
    if old.state != new.state:
        flags |= 1
        buf += state_bytes(old.state, new.state)
    if old.ram != new.ram:
        changed = [c for c in old.ram.keys() | new.ram.keys() if old.ram.get(c) != new.ram.get(c)]
        flags |= 2
        buf += number(len(changed))
        for addr in sorted(changed):
            buf += struct.pack("<HBB", addr, *new.ram.get(addr, (0, 0)))
    if old.price != new.price:
        flags |= 4 if old.price < new.price else 8
        buf += number(abs(new.price - old.price))
    for bit in range(3):
        delta = edits(old[3 + bit], new[3 + bit])
        if delta:
            flags |= 16 << bit
            buf += delta
    return bytes([flags]) + buf


def project(row, options, projection=None):
    """Retain the PC, register and console state, RAM bits, price and selected sets."""
    s = row.state
    if s[12] != 1:
        return None
    pc = s[10] + (s[11] << 8)
    if pc not in options.pc and not (s[15] == 0 and pc in options.idle_pc):
        return None
    if projection is None:
        projection = Projection(options.keep_cell)
    return Row(s, row.ram, row.price, projection.sets(row.sets), (), ())


def listing(reader, initial, summed, options):
    total, size = reader.word(), reader.word()
    end = reader.pos + size
    if total * 3 > size or end > len(reader.data):
        raise ValueError("invalid listing size")
    seen = set()
    payload = bytearray()
    source = output = initial
    projection = Projection(options.keep_cell)
    written = 0
    for index in range(total):
        source = decode(reader, source, summed, projection)
        start = reader.pos
        call = reader.number()
        for _ in range(reader.number()):
            reader.number()
        way = reader.data[start:reader.pos]
        candidate = project(source, options, projection) if index and not call else None
        if candidate is not None:
            key = (candidate.state, tuple(sorted(candidate.ram.items())), candidate.price, candidate.sets, way)
            if key in seen:
                continue
            seen.add(key)
        candidate = candidate or source
        payload += encode(output, candidate)
        payload += way
        output = candidate
        written += 1
    if reader.pos != end:
        raise ValueError("listing size differs from row data")
    return total, written, struct.pack("<II", written, len(payload)) + payload


def bonds(reader, pairs, summed):
    """Find bound roots before rewriting exits. Require one binding per root."""
    start = reader.pos
    total, _ = reader.contracts(summed, pairs)
    count = reader.word()
    by_id = {}
    tags = set()
    for _ in range(count):
        tag, root, n = reader.word(), reader.word(), reader.short()
        if root in by_id or tag in tags or root >= total:
            raise ValueError("expected one distinct binding per selected root")
        tags.add(tag)
        dest = struct.unpack_from("<%dI" % n, reader.data, reader.skip(4 * n))
        by_id[root] = (tag, dest)
    end = reader.pos
    reader.pos = start
    return by_id, end


def fold_exits(reader, entry, targets, scale, summed, options):
    count = reader.number()
    if count != len(targets):
        raise ValueError("binding and contract differ in exit count")
    original = entry
    summary = {}
    exact = []
    for target in targets:
        original = decode(reader, original, summed)
        if target == options.terminal and original.price - entry.price >= scale:
            # A terminal member may absorb a wider state at the same price. The
            # full checker will still have to show that this new exit fits it.
            key = original.state, original.price
            # Without listing changes the old exits still cover all returns.
            # Retain common RAM bits so a small group need not explicitly
            # clear most of its entry RAM in the delta encoding.
            ram = {}
            if not options.pc and not options.idle_pc:
                ram = original.ram
                if key in summary and summary[key].ram != ram:
                    ram = {c: pair for c, pair in summary[key].ram.items() if ram.get(c) == pair}
            summary[key] = Row(original.state, ram, original.price, (), (), ())
        else:
            exact.append((target, original))
    if not summary:
        return None
    emitted = [(options.terminal, row) for row in summary.values()] + exact
    buf = bytearray(number(len(emitted)))
    previous = entry
    for _, row in emitted:
        buf += encode(previous, row)
        previous = row
    return buf, tuple(target for target, _ in emitted)


def declarations(reader, out, pairs, scale, summed, options):
    by_id, end = bonds(reader, pairs, summed)
    count = reader.book(pairs)
    untouched = 0
    saved = 0
    selected = {}
    entry = START
    for root in range(count):
        entry = decode(reader, entry, summed)
        reader.writes()
        binding = by_id.get(root)
        if binding and binding[0] >> 16 == (1 << 15) + options.gate and options.terminal in binding[1]:
            start = reader.pos
            folded = fold_exits(reader, entry, binding[1], scale, summed, options)
            if folded:
                payload, new = folded
                out.write(reader.data[untouched:start])
                out.write(payload)
                untouched = reader.pos
                selected[root] = entry
                by_id[root] = (binding[0], new)
                saved += len(binding[1]) - len(new)
        else:
            for _ in range(reader.number()):
                reader.row(summed)
    if not selected:
        raise ValueError("no paid exits to the selected terminal at this gate")
    out.write(reader.data[untouched:reader.pos])
    out.write(struct.pack("<I", len(by_id)))
    for root, (tag, dest) in by_id.items():
        out.write(struct.pack("<IIH", tag, root, len(dest)))
        out.write(struct.pack("<%dI" % len(dest), *dest))
    reader.pos = end
    return count, selected, saved


def rewrite(data, out, options):
    reader = Reader(data)
    version, scale, pairs, sides = reader.tables()
    if sides != 1 or not scale:
        raise ValueError("expected a single side with positive price scale")
    summed = version == 7
    count, selected, saved = declarations(reader, out, pairs, scale, summed, options)
    total = reduced = 0
    for index in range(count):
        if index in selected and (options.pc or options.idle_pc):
            rows, kept, payload = listing(reader, selected.pop(index), summed, options)
            out.write(payload)
            total += rows
            reduced += kept
        else:
            start = reader.pos
            rows, size = reader.word(), reader.word()
            if rows * 3 > size:
                raise ValueError("invalid listing size")
            reader.skip(size)
            out.write(data[start:reader.pos])
            total += rows
            reduced += rows
    if reader.pos != len(data):
        raise ValueError("trailing bytes after compact listings")
    return dict(contracts=count, removed_exits=saved, rows_before=total, rows_after=reduced)


def run(args):
    if not 0 <= args.gate < 32768 or not 0 <= args.terminal < 1 << 31:
        raise ValueError("expected a gate index and an ordinary table member")
    if not all(0 <= n <= 65535 for n in args.pc + args.idle_pc):
        raise ValueError("PC outside 0..65535")
    if not all(0 <= c < 2048 for c in args.keep_cell):
        raise ValueError("RAM address outside 0..2047")
    if args.book.is_symlink() or not args.book.is_file():
        raise ValueError("expected a regular input book")
    if os.path.lexists(args.output):
        raise ValueError("output already exists")
    with args.book.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        if hashlib.sha256(data).hexdigest() != args.expect:
            raise ValueError("unexpected input digest")
        with tempfile.NamedTemporaryFile(dir=args.output.parent) as out:
            report = rewrite(data, out, args)
            out.flush()
            out.seek(0)
            digest = hashlib.sha256()
            for block in iter(lambda: out.read(1 << 20), b""):
                digest.update(block)
            os.link(out.name, args.output)
    report.update(input_sha256=args.expect, candidate_sha256=digest.hexdigest(), requires_replay=True)
    print(json.dumps(report, sort_keys=True))


def integer(text):
    return int(text, 0)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("book", type=Path)
    p.add_argument("output", type=Path, help="new candidate book on a filesystem supporting hard links")
    p.add_argument("--expect", required=True, help="expected input SHA-256")
    p.add_argument("--gate", required=True, type=integer, help="gate whose terminal contracts to fold")
    p.add_argument("--terminal", required=True, type=integer, help="unrestricted zero-height table member")
    p.add_argument("--pc", action="append", default=[], type=integer, help="also simplify instruction rows here")
    p.add_argument("--idle-pc", action="append", default=[], type=integer,
                   help="simplify rows here only when NMI pending is known false")
    p.add_argument("--keep-cell", action="append", default=[], type=integer, help="preserve this RAM set")
    try:
        run(p.parse_args())
    except (OSError, ValueError, OverflowError, struct.error) as exc:
        print("fold: %s" % exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
