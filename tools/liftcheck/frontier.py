"""Plan continuation work from a complete arrival table and a BSD1 start catalogue.

This is scheduling arithmetic. A menu, a digest or a writer's output cannot
establish that a transfer is legal or that a book covers its promised duration.
"""
import csv
import hashlib
import io
import re
import struct
from bisect import bisect_right
from collections import defaultdict
from itertools import groupby

IDENTIFIER = re.compile(r"[A-Za-z][A-Za-z0-9_.-]*")
ADDRESS = ("root", "row", "seed", "charge")


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class SeedReader:
    """The common layout for a catalogue in memory and a sequential scan."""

    def word(self):
        return int.from_bytes(self.take(4), "little")

    def blob(self):
        return self.take(self.word())

    def read_preamble(self):
        if self.take(4) != b"BSD1" or self.word() != 248:
            raise ValueError("expected BSD1 with 248-byte rows")
        self.blob()
        for _ in range(3):
            size = self.blob()
            if len(size) != 4:
                raise ValueError("invalid BSD1 vector count")
            for _ in range(int.from_bytes(size, "little")):
                self.blob()

    def read_start(self):
        self.take(248)
        self.take(self.word() * 36)
        self.take(self.word() * 49)


class Catalogue(SeedReader):
    """Split the writer's BSD1 format without rewriting any abstract state."""

    def __init__(self, raw):
        self.raw = memoryview(raw)
        self.pos = 0
        self.read_preamble()
        self.preamble = self.raw[:self.pos]
        self.relations = self.take(self.word() * 8192)
        self.header = self.raw[:self.pos]
        self.cells = []
        for _ in range(self.word()):
            start = self.pos
            self.read_start()
            self.cells.append(self.raw[start:self.pos])
        if self.pos != len(self.raw) or not self.cells:
            raise ValueError("empty BSD1 or trailing bytes")

    def take(self, n):
        start = self.pos
        self.pos += n
        if self.pos > len(self.raw):
            raise ValueError("truncated BSD1")
        return self.raw[start:self.pos]

    def subset(self, ids):
        if not ids or len(set(ids)) != len(ids) or min(ids) < 0 or max(ids) >= len(self.cells):
            raise ValueError("invalid selection of starts")
        return b"".join([self.header, struct.pack("<I", len(ids))] + [self.cells[i] for i in ids])


def number(text):
    if not text.isascii() or not text.isdigit():
        raise ValueError("expected a nonnegative integer, got %r" % text)
    return int(text)


def assignments(choices):
    """Parse NAME=NUMBER values. A name can only select one slot."""
    table = {}
    for choice in choices:
        key, sep, val = choice.partition("=")
        if not sep or not IDENTIFIER.fullmatch(key) or key in table:
            raise ValueError("invalid or duplicate choice %r" % choice)
        table[key] = number(val)
    return table


def _fields(reader, width):
    for fields in reader:
        if not fields:
            continue
        if len(fields) != width:
            raise ValueError("wrong number of fields on line %d" % reader.line_num)
        yield fields


def table(raw, columns, exact=False):
    """Read the header once and check every row before exposing its fields."""
    reader = csv.reader(io.StringIO(raw.decode("utf-8")), delimiter="\t", strict=True)
    names = next(reader, None)
    if not names or len(set(names)) != len(names) or not set(columns) <= set(names):
        raise ValueError("expected unique TSV columns including " + ", ".join(columns))
    if exact and set(columns) != set(names):
        raise ValueError("unexpected columns in a direct transfer table")
    return names, _fields(reader, len(names))


def records(raw, columns, exact=False):
    names, rows = table(raw, columns, exact)
    for fields in rows:
        yield dict(zip(names, fields))


def arrivals(raw, menu=False):
    rows = {}
    for row in records(raw, ADDRESS + (("choices",) if menu else ())):
        root, index, seed, price = (number(row[k]) for k in ADDRESS)
        if (root, index) in rows:
            raise ValueError("duplicate arrival at root %d row %d" % (root, index))
        choices = assignments(row["choices"].split(",")) if menu and row["choices"] else {}
        rows[root, index] = seed, price, choices
    return rows


def add_transfers(menu, credits, raw, book=None):
    """Import a complete earlier assignment or one book's direct transfers."""
    fields = ("root", "row", "seed", "price", "slot")
    extra = ("stage", "fee", "payment") if book is None else ("paid",)
    seen = set()
    for item in records(raw, fields + extra, exact=True):
        root, row, seed, price, slot = (number(item[k]) for k in fields)
        key = root, row
        if key in seen or key not in menu or menu[key][:2] != (seed, price):
            raise ValueError("unknown, duplicate or changed transfer at root %d row %d" % key)
        seen.add(key)
        name = item["stage"] if book is None else book
        fee = number(item[extra[-1]]) - price
        if not IDENTIFIER.fullmatch(name) or fee < 0 or credits.setdefault(name, fee) != fee:
            raise ValueError("invalid name or inconsistent fee for " + name)
        if book is None and number(item["fee"]) != fee:
            raise ValueError("previous payment does not match its fee")
        menu[key][2][name] = slot
    if not seen or (book is None and seen != menu.keys()):
        raise ValueError("empty transfers or incomplete previous assignment")


def extend_menu(source, coverage, previous, offers, credit):
    """Keep offers separate until the planner intersects all visits of each start."""
    menu = arrivals(coverage, menu=True) if coverage is not None else arrivals(source)
    credits = assignments(credit)
    if previous is not None:
        add_transfers(menu, credits, previous)
    names = {name for _, _, choices in menu.values() for name in choices}
    for name, raw in offers:
        if name in names or name in credits:
            raise ValueError("duplicate book name " + name)
        add_transfers(menu, credits, raw, name)
        names.add(name)
    output = io.StringIO()
    writer = csv.writer(output, delimiter="\t", lineterminator="\n")
    writer.writerow((*ADDRESS, "choices"))
    for (root, row), (seed, price, choices) in sorted(menu.items()):
        selected = ",".join("%s=%d" % pair for pair in sorted(choices.items()))
        writer.writerow((root, row, seed, price, selected))
    return output.getvalue().encode(), ["%s=%d" % pair for pair in credits.items()]


def reconcile(source, coverage, count):
    """Keep a (book, slot) only when that exact pair appears at *every* visit."""
    visits = defaultdict(list)
    allowed = {}
    if source.keys() != coverage.keys():
        raise ValueError("different arrival sets in source and coverage")
    for key, (seed, price, _) in sorted(source.items()):
        other, cost, choices = coverage[key]
        if (other, cost) != (seed, price):
            raise ValueError("seed or charge mismatch at root %d row %d" % key)
        visits[seed].append([*key, price])
        options = set(choices.items())
        allowed.setdefault(seed, options).intersection_update(options)
    if sorted(visits) != list(range(count)):
        raise ValueError("arrival table does not cover exactly the BSD1 starts")
    return visits, allowed


def schedule(visits, allowed, credits, threshold, scale):
    """Prefer the first adequate reusable book. Otherwise schedule the worst visit."""
    reuse, pending = {}, {}
    for seed in sorted(visits):
        price = min(p for _, _, p in visits[seed])
        options = dict(allowed[seed])
        for name, fee in credits.items():
            if name in options and price + fee >= threshold:
                reuse[seed] = [name, options[name], fee]
                break
        else:
            # One shared terminal interval, paid once. A writer needs at least
            # one interval even when price itself already clears the threshold.
            pending[seed] = max(1, (threshold - 1 - price) // scale)
    return reuse, pending


def unary_masks(raw):
    """Decode the sparse local masks from one structurally checked BSD1 start."""
    count, = struct.unpack_from("<I", raw, 248)
    masks = {}
    for cell, data in struct.iter_unpack("<I32s", raw[252:252 + 36 * count]):
        if cell >= 2048 or cell in masks or not any(data):
            raise ValueError("invalid or duplicate unary mask")
        masks[cell] = int.from_bytes(data, "little")
    return masks


def check_limits(limits):
    if not isinstance(limits, (list, tuple)):
        raise ValueError("invalid sum limits")
    for rule in limits:
        if (not isinstance(rule, (list, tuple)) or len(rule) != 3 or
                any(type(n) is not int for n in rule)):
            raise ValueError("expected two cells and a sum limit")
        left, right, limit = rule
        if not (0 <= left < 2048 and 0 <= right < 2048 and left != right and 0 <= limit <= 510):
            raise ValueError("sum limit needs distinct RAM cells in 0..2047 and a limit in 0..510")


def separate(ids, maxima, left, right, limit):
    """Group starts that can share a bound t on left and limit - t on right."""
    intervals = {}
    for i in ids:
        intervals[i] = maxima[i][left], limit - maxima[i][right]
    # The earliest ending unhit interval always needs a point. Its right
    # endpoint hits at least as many later intervals as any earlier point.
    points = []
    for lo, hi in sorted(intervals.values(), key=lambda pair: pair[1]):
        if lo <= hi and (not points or points[-1] < lo):
            points.append(hi)
    bins = defaultdict(list)
    for i, (lo, hi) in intervals.items():
        # Keep an already over-budget start with identical maxima only.
        # Otherwise choose the last compatible point and keep depth order.
        key = (1, lo, hi) if lo > hi else (0, bisect_right(points, hi) - 1)
        bins[key].append(i)
    return list(bins.values())


def compatible_batches(ids, catalogue, limits):
    if not limits:
        return [ids]
    cells = {c for left, right, _ in limits for c in (left, right)}
    maxima = {}
    for i in ids:
        masks = unary_masks(catalogue.cells[i])
        maxima[i] = {c: masks[c].bit_length() - 1 if c in masks else 255 for c in cells}
    batches = [ids]
    for rule in limits:
        batches = [part for group in batches for part in separate(group, maxima, *rule)]
    return batches


def partition(pending, size, groups, uniform=False, catalogue=None, limits=()):
    """Give related starts a common deadline. Never silently clip a depth."""
    check_limits(limits)
    bins = defaultdict(list)
    if groups is None:
        bins[0] = list(pending)
    else:
        seen = set()
        for row in records(groups, ("seed", "group")):
            seed = number(row["seed"])
            if seed in seen or seed not in pending:
                raise ValueError("duplicate or unexpected start in groups")
            seen.add(seed)
            bins[number(row["group"])].append(seed)
        if seen != pending.keys():
            raise ValueError("groups omit pending starts")
    for group in sorted(bins):
        order = sorted(bins[group], key=lambda i: (-pending[i], i))
        batches = (list(ids) for _, ids in groupby(order, pending.get)) if uniform else [order]
        for batch in batches:
            for part in compatible_batches(batch, catalogue, limits):
                for at in range(0, len(part), size):
                    yield part[at:at + size]


def inputs(catalogue, shard):
    ids, depths = shard["ids"], shard["depths"]
    # Legacy writers take one digit per start. A longer uniform job uses decimal lines.
    separator = "\n" if max(depths) > 9 else ""
    return {
        "sample.seed": catalogue.subset(ids),
        "sample.ids": "".join("%d\n" % i for i in ids).encode(),
        "depths": (separator.join(map(str, depths)) + "\n").encode(),
        "span": ("%d\n" % max(depths)).encode(),
    }


def prepare(source, coverage, seeds, groups, settings):
    """Return the deterministic assignment and the original state catalogue."""
    for key in ("prefix", "target", "scale", "size"):
        if type(settings[key]) is not int or settings[key] < (0 if key == "prefix" else 1):
            raise ValueError("invalid " + key)
    if settings["target"] <= settings["prefix"]:
        raise ValueError("target must exceed the prefix")
    limit = settings.get("max_depth", 7)
    uniform = settings.get("uniform_depth", False)
    frames = settings.get("with_frames", False)
    if type(frames) is not bool:
        raise ValueError("invalid frame book setting")
    if type(uniform) is not bool or type(limit) is not int or limit < 1:
        raise ValueError("invalid writer depth settings")
    if limit > 9 and not uniform:
        raise ValueError("a writer depth over 9 requires --uniform-depth")
    scale = settings["scale"]
    threshold = (settings["target"] - settings["prefix"]) * scale + 1
    catalogue = Catalogue(seeds)
    visits, allowed = reconcile(arrivals(source), arrivals(coverage, menu=True), len(catalogue.cells))
    credits = assignments(settings["credits"])
    reuse, pending = schedule(visits, allowed, credits, threshold, scale)
    minimum = settings.get("min_depth", 1)
    if type(minimum) is not int or not 1 <= minimum <= limit:
        raise ValueError("invalid minimum writer depth")
    if minimum > 1:
        pending = {seed: max(minimum, depth) for seed, depth in pending.items()}
    shards = []
    for ids in partition(pending, settings["size"], groups, uniform, catalogue, settings.get("sum_limits", ())):
        if pending[ids[0]] > limit:
            raise ValueError("depth %d exceeds the writer's limit %d" % (pending[ids[0]], limit))
        shard = {"ids": ids, "depths": [pending[i] for i in ids],
                 "visits": sum(len(visits[i]) for i in ids)}
        if frames:
            shard["with_frames"] = True
        shards.append(shard)
    return {"threshold": threshold, "shards": shards, "reuse": reuse, "visits": dict(visits)}, catalogue
