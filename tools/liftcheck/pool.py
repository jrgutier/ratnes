"""Pool selected BSD1 starts across primary books and preserve every original visit.

Equivalence here is a scheduling decision. The checker still needs each original
incoming transfer, including its state, pair conditions and price.
"""
import csv
import hashlib
import io
import os
from pathlib import Path
import struct

if __package__:
    from . import frontier
else:
    import frontier

FULL = (1 << 256) - 1
EXTRA = ("origin", "original_root", "original_seed", "original_charge")


def word(n):
    return struct.pack("<I", n)


def address(text):
    return int(text, 16) if text.lower().startswith("0x") else frontier.number(text)


class Stream(frontier.SeedReader):
    """Hash all source bytes, retaining the relation table and just one start."""

    def __init__(self, file):
        self.file = file
        self.remaining = os.fstat(file.fileno()).st_size
        self.sha = hashlib.sha256()
        self.parts = []
        self.read_preamble()
        self.preamble = b"".join(self.parts)
        self.relations = memoryview(self.take(self.word() * 8192))
        self.count = self.word()
        self.parts.clear()

    def take(self, size):
        if size > self.remaining:
            raise ValueError("truncated BSD1")
        data = self.file.read(size)
        if len(data) != size:
            raise ValueError("truncated BSD1")
        self.sha.update(data)
        self.remaining -= size
        self.parts.append(data)
        return data

    def scan(self, pool, selected):
        if not self.count or max(selected) >= self.count:
            raise ValueError("unknown start in selection")
        slots = {}
        for i in range(self.count):
            self.read_start()
            if i in selected:
                slots[i] = pool.add(self, memoryview(b"".join(self.parts)))
            self.parts.clear()
        if self.remaining or self.file.read(1):
            raise ValueError("trailing bytes in BSD1")
        return slots, self.sha.hexdigest()


def decode(catalogue, raw, relations):
    """Intern on the full relation bytes. An index only has meaning in one input."""
    masks = frontier.unary_masks(raw)
    pairs = bytearray()
    for descriptor, index in struct.iter_unpack("<45sI", raw[256 + 36 * len(masks):]):
        table = catalogue.relations[index * 8192:(index + 1) * 8192]
        if len(table) != 8192:
            raise ValueError("pair refers to missing relation")
        pairs += descriptor + word(relations.setdefault(table, len(relations)))
    return bytes(raw[:248]), masks, bytes(pairs)


class Pool:
    def __init__(self, widen):
        self.preamble = None
        self.relations = {}
        self.entries = {}
        self.widen = tuple(sorted(widen))
        if len(set(widen)) != len(widen) or any(c < 0 or c >= 2048 for c in widen):
            raise ValueError("use distinct RAM addresses in 0..2047")

    def add(self, catalogue, raw):
        if self.preamble is None:
            self.preamble = bytes(catalogue.preamble)
        if self.preamble != catalogue.preamble:
            raise ValueError("incompatible BSD1 initial tables")
        header, masks, pairs = decode(catalogue, raw, self.relations)
        return self.insert(header, masks, pairs)

    def insert(self, header, masks, pairs):
        relaxed = [masks.pop(cell, FULL) for cell in self.widen]
        key = (header, tuple(sorted(masks.items())), pairs)
        # Missing means no local restriction. Union can only broaden a mask.
        index, values = self.entries.setdefault(key, (len(self.entries), relaxed))
        for i, mask in enumerate(relaxed):
            values[i] |= mask
        return index

    def items(self):
        for (header, fixed, pairs), (_, relaxed) in self.entries.items():
            masks = dict(fixed)
            for cell, value in zip(self.widen, relaxed):
                if value != FULL:
                    masks[cell] = value
            yield header, masks, pairs

    def merge_at(self, cell):
        """Union one byte at a time, leaving the previous bytes in the key."""
        new = Pool([cell])
        remap = [new.insert(*entry) for entry in self.items()]
        self.entries, self.widen = new.entries, new.widen
        return remap

    def encode(self):
        raw = bytearray(self.preamble)
        raw += word(len(self.relations)) + b"".join(self.relations)
        raw += word(len(self.entries))
        for header, masks, pairs in self.items():
            raw += header + word(len(masks))
            for cell, value in sorted(masks.items()):
                raw += word(cell) + value.to_bytes(32, "little")
            raw += word(len(pairs) // 49) + pairs
        return bytes(raw)


def read_inputs(inputs, pool, streaming):
    """Select just the requested visits. Pin all source files, including unused starts."""
    metadata, rows = {}, []
    for name, primary, seeds, source, span in inputs:
        if not frontier.IDENTIFIER.fullmatch(name) or name in metadata:
            raise ValueError("expected a distinct name for each input")
        remaining = frontier.number(span)
        raw = Path(source).read_bytes()
        arrivals = frontier.arrivals(raw)
        if not arrivals or remaining < 1:
            raise ValueError("each input needs visits and a positive remaining duration")
        selected = dict.fromkeys(arrivals[k][0] for k in sorted(arrivals))
        if streaming:
            with Path(seeds).open("rb") as f:
                slots, pin = Stream(f).scan(pool, selected)
        else:
            # Preserve the visit order used to number starts in existing campaigns.
            data = Path(seeds).read_bytes()
            catalogue = frontier.Catalogue(data)
            if max(selected) >= len(catalogue.cells):
                raise ValueError("unknown start in selection")
            slots = {i: pool.add(catalogue, catalogue.cells[i]) for i in selected}
            pin = hashlib.sha256(data).hexdigest()
        metadata[name] = dict(remaining=remaining, primary=frontier.digest(Path(primary)),
                              seeds=pin, visits=hashlib.sha256(raw).hexdigest())
        for (root, row), (seed, charge, _) in sorted(arrivals.items()):
            rows.append((name, root, row, seed, charge, slots[seed]))
    return metadata, rows


def combine(inputs, widen, scale, merge_cells=()):
    """Normalize charges to the longest duration, keeping every signed margin exact."""
    if merge_cells and (widen or len(set(merge_cells)) != len(merge_cells)):
        raise ValueError("use distinct merge cells without widening")
    # Merge the first cell during input so repeated large starts are never
    # all materialized as dictionaries. Keep the relation indices throughout.
    pool = Pool(merge_cells[:1] or widen)
    metadata, rows = read_inputs(inputs, pool, bool(merge_cells))
    slots = list(range(len(pool.entries)))
    sizes = [len(slots)]
    for cell in merge_cells[1:]:
        remap = pool.merge_at(cell)
        slots = [remap[s] for s in slots]
        sizes.append(len(pool.entries))
    span = max(m["remaining"] for m in metadata.values())
    source, coverage = io.StringIO(), io.StringIO()
    a = csv.writer(source, delimiter="\t", lineterminator="\n")
    b = csv.writer(coverage, delimiter="\t", lineterminator="\n")
    a.writerow(frontier.ADDRESS + EXTRA)
    b.writerow(frontier.ADDRESS + ("choices",))
    roots = {}
    for name, root, row, seed, charge, slot in rows:
        slot = slots[slot]
        key = roots.setdefault((name, root), len(roots))
        cost = charge + scale * (span - metadata[name]["remaining"])
        a.writerow((key, row, slot, cost, name, root, seed, charge))
        b.writerow((key, row, slot, cost, ""))
    data = [source.getvalue().encode(), coverage.getvalue().encode(), pool.encode(), None]
    info = dict(inputs=metadata, widen=tuple(sorted(widen)), aliases=hashlib.sha256(data[0]).hexdigest())
    if merge_cells:
        info.update(merge_cells=merge_cells, counts=sizes)
    return data, span, info


def origins(source, settings):
    """Undo price normalization when handing jobs back to independent primaries."""
    if hashlib.sha256(source).hexdigest() != settings["pool"]["aliases"]:
        raise ValueError("pooled visit map changed")
    result, seen = {}, set()
    inputs = settings["pool"]["inputs"]
    for item in frontier.records(source, frontier.ADDRESS + EXTRA, exact=True):
        key, row, slot, cost = (frontier.number(item[k]) for k in frontier.ADDRESS)
        name = item["origin"]
        root, seed, price = (frontier.number(item[k]) for k in EXTRA[1:])
        difference = settings["target"] - inputs[name]["remaining"]
        if (name, root, row) in seen or price + settings["scale"] * difference != cost:
            raise ValueError("duplicate or repriced pooled visit")
        seen.add((name, root, row))
        result[key, row, slot] = (name, root, seed, price)
    return result
