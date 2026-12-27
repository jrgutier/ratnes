#!/usr/bin/env python3
"""Trace edits through compact joint books before scheduling proof work.

Each selected exit owns one bit. Bits flow to every successor until a proposed
cut or an exit to a member. This measures structural reachability only.
"""
import argparse
from collections import Counter, deque
import csv
import hashlib
import json
import mmap
from pathlib import Path
import re
import sys

if __package__:
    from . import bookstats, frontier
else:
    import bookstats
    import frontier


GATE = 1 << 31
EDIT = ("source", "exit", "old", "new")


def bonds(data):
    """Read ordered targets. Preserve repeats, since edits select exit ordinals."""
    reader = bookstats.Reader(data)
    version, _, pairs, sides = reader.tables()
    if not sides:
        raise ValueError("a joint book must have a first side")
    exits = []
    counts = [reader.contracts(version == 7, pairs, exits)]
    for _ in range(1, sides):
        counts.append(reader.contracts(version == 7, pairs))
    graph = {}
    for _ in range(reader.word()):
        label = reader.word()
        roots = [reader.word() for _ in counts]
        if any(root >= n for root, (n, _) in zip(roots, counts)):
            raise ValueError("bond references an absent contract")
        count = reader.short()
        if count != exits[roots[0]]:
            raise ValueError("bond and first contract disagree on exit count")
        targets = tuple(reader.word() for _ in range(count))
        if label < GATE:
            continue
        if label in graph:
            raise ValueError("duplicate gate row %d" % label)
        graph[label] = targets
    for _ in reader.listings(counts):
        pass
    return graph


def include(graph, part):
    overlap = graph.keys() & part.keys()
    if overlap:
        raise ValueError("multiple books serve gate row %d" % min(overlap))
    graph.update(part)


def inventory(paths, shards=()):
    graph, files = {}, []
    for path, expected in shards:
        part, records = read_index(Path(path), expected)
        include(graph, part)
        files.extend(records)
    for path in paths:
        if path.is_symlink() or not path.is_file():
            raise ValueError("expected a regular compact book")
        with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
            part = bonds(data)
            files.append(dict(path=str(path), sha256=hashlib.sha256(data).hexdigest(), gate_rows=len(part)))
        include(graph, part)
    return graph, files


INDEX_TYPE = "ratnes-impact-1"


def save_index(path, graph, files):
    """A frozen routing graph. Re-reading it never consults a changed book."""
    rows = [[label, targets] for label, targets in graph.items()]
    payload = [INDEX_TYPE, files, rows]
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    with path.open("xb") as stream:
        stream.write(raw)
    return hashlib.sha256(raw).hexdigest()


def read_index(path, expected):
    if path.is_symlink() or not path.is_file():
        raise ValueError("expected a regular impact index")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("index digest mismatch")
    try:
        payload = json.loads(raw)
    except RecursionError:
        raise ValueError("excessively nested impact index") from None
    if not isinstance(payload, list) or len(payload) != 3 or payload[0] != INDEX_TYPE:
        raise ValueError("unknown impact index")
    _, files, rows = payload
    if not isinstance(files, list) or not files or not isinstance(rows, list):
        raise ValueError("invalid impact index")
    for info in files:
        if (not isinstance(info, dict) or not isinstance(info.get("path"), str)
                or not isinstance(info.get("sha256"), str)
                or not re.fullmatch("[a-f0-9]{64}", info["sha256"])
                or type(info.get("gate_rows")) is not int or info["gate_rows"] < 0):
            raise ValueError("invalid source record")
    graph = {}
    for row in rows:
        if not isinstance(row, list) or len(row) != 2:
            raise ValueError("invalid impact row")
        label, targets = row
        if type(label) is not int or not GATE <= label < 2 * GATE or label in graph:
            raise ValueError("invalid or duplicate gate row")
        if (not isinstance(targets, list) or len(targets) > 65535
                or any(type(x) is not int or not 0 <= x < 2 * GATE for x in targets)):
            raise ValueError("invalid target list")
        graph[label] = tuple(targets)
    if sum(info["gate_rows"] for info in files) != len(graph):
        raise ValueError("wrong number of indexed rows")
    return graph, files


def gate(text, graph):
    label = frontier.number(text)
    if label < GATE or label not in graph:
        raise ValueError("missing gate row %d" % label)
    return label


def changes(raw, graph):
    edits = {}
    for r in frontier.records(raw, EDIT, exact=True):
        tag = gate(r["source"], graph)
        index = frontier.number(r["exit"])
        if (tag, index) in edits:
            raise ValueError("duplicate selected exit")
        old = gate(r["old"], graph)
        new = gate(r["new"], graph)
        if index >= len(graph[tag]) or graph[tag][index] != old:
            raise ValueError("original target mismatch at row %d exit %d" % (tag, index))
        edits[tag, index] = old, new
    if not edits:
        raise ValueError("select at least one exit")
    return edits


def stops(raw, graph):
    result = set()
    for r in frontier.records(raw, ("label",), exact=True):
        label = gate(r["label"], graph)
        if label in result:
            raise ValueError("duplicate cut row %d" % label)
        result.add(label)
    return result


def redirects(graph, edits):
    """Apply each change to the shared graph, including returns to a selected row."""
    altered = {}
    for (tag, index), (_, new) in edits.items():
        if tag not in altered:
            altered[tag] = list(graph[tag])
        altered[tag][index] = new
    return {tag: tuple(targets) for tag, targets in altered.items()}


def propagate(graph, roots, cut, altered):
    """Only send newly arrived bits. Pending work for a row is coalesced."""
    owners, pending = {}, {}
    queue = deque()

    def add(label, bits):
        old = owners.get(label, 0)
        fresh = bits & ~old
        if fresh:
            owners[label] = old | fresh
            if label not in pending:
                queue.append(label)
            pending[label] = pending.get(label, 0) | fresh

    for i, tag in enumerate(roots):
        add(tag, 1 << i)
    while queue:
        tag = queue.popleft()
        bits = pending.pop(tag)
        if tag in cut:
            continue
        for target in altered.get(tag, graph[tag]):
            if target < GATE or target == tag:
                continue
            if target not in graph:
                raise ValueError("missing reachable gate row %d" % target)
            add(target, bits)
    return owners


def endpoints(graph, owners, cut, altered):
    """Keep a terminal row once, counting all its physical exits to members."""
    result = {}
    for tag, bits in owners.items():
        if tag in cut:
            result[tag] = ("cut", 0, bits)
        else:
            count = sum(x < GATE for x in altered.get(tag, graph[tag]))
            if count:
                result[tag] = ("terminal", count, bits)
    return result


def stats(owners, ends, selected):
    counts = Counter()
    hits = 0
    for kind, count, bits in ends.values():
        counts[kind] += 1
        counts["member_exits"] += count
        hits |= bits
    return dict(reached=len(owners), cuts=counts["cut"], terminals=counts["terminal"],
                member_exits=counts["member_exits"],
                origins_without_endpoint=selected - bin(hits).count("1"))


def analyze(graph, edits, cut):
    before = propagate(graph, [old for old, _ in edits.values()], cut, {})
    changed = redirects(graph, edits)
    after = propagate(graph, [new for _, new in edits.values()], cut, changed)
    first = endpoints(graph, before, cut, {})
    last = endpoints(graph, after, cut, changed)
    shared = first.keys() & last.keys()
    report = dict(selected=len(edits), retargeted=sum(a != b for a, b in edits.values()),
                  before=stats(before, first, len(edits)), after=stats(after, last, len(edits)),
                  gained=len(last) - len(shared), lost=len(first) - len(shared),
                  changed_owners=sum(first[k][2] != last[k][2] for k in shared))
    return report, first, last


def write_report(path, first, last):
    with path.open("x", encoding="utf-8", newline="") as stream:
        out = csv.writer(stream, delimiter="\t", lineterminator="\n")
        out.writerow(["gate", "row", "label", "kind", "member_exits", "before", "after"])
        for tag in sorted(first.keys() | last.keys()):
            kind, count, _ = first[tag] if tag in first else last[tag]
            before = first[tag][2] if tag in first else 0
            after = last[tag][2] if tag in last else 0
            out.writerow([(tag - GATE) >> 16, tag & 65535, tag, kind, count, hex(before), hex(after)])


def run(args):
    if args.index:
        graph, files = read_index(args.index, args.expect)
    else:
        graph, files = inventory(args.books, args.shard)
    if not args.edits:
        return dict(scope="structural inventory only", files=files, gate_rows=len(graph),
                    index_sha256=save_index(args.save_index, graph, files))
    raw = args.edits.read_bytes()
    edits = changes(raw, graph)
    cuts = args.cuts.read_bytes() if args.cuts else None
    cut = stops(cuts, graph) if cuts is not None else set()
    report, first, last = analyze(graph, edits, cut)
    report.update(files=files, edits_sha256=hashlib.sha256(raw).hexdigest(),
                  cuts_sha256=None if cuts is None else hashlib.sha256(cuts).hexdigest(),
                  scope="structural reachability only")
    if args.save_index:
        report["index_sha256"] = save_index(args.save_index, graph, files)
    elif args.index:
        report["index_sha256"] = args.expect
    if args.output:
        write_report(args.output, first, last)
        report["output_sha256"] = frontier.digest(args.output)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("books", nargs="*", type=Path, help="compact RLTJ files serving gate rows")
    parser.add_argument("--save-index", type=Path, help="new JSON file for repeated queries")
    parser.add_argument("--index", type=Path, help="query a saved graph without opening books")
    parser.add_argument("--expect", help="required SHA-256 of a saved graph")
    parser.add_argument("--shard", nargs=2, action="append", default=[], metavar=("FILE", "SHA256"),
                        help="include a pinned partial index before any books, repeatable")
    parser.add_argument("--edits", type=Path, help="TSV with source, exit, old, new")
    parser.add_argument("--cuts", type=Path, help="optional label column of stopping rows")
    parser.add_argument("--output", type=Path, help="new TSV for endpoints and their origin masks")
    args = parser.parse_args()
    if args.index:
        if args.books or args.shard or args.save_index or not args.expect:
            parser.error("--index requires --expect and excludes books, --shard and --save-index")
    elif not (args.books or args.shard) or args.expect is not None:
        parser.error("supply books, pinned shards or --index with --expect")
    if not args.edits and (not args.save_index or args.output or args.cuts):
        parser.error("supply --edits for a query or just --save-index to build an index")
    if args.output and args.output == args.save_index:
        parser.error("use distinct files for the report and index")
    try:
        print(json.dumps(run(args), sort_keys=True))
    except (OSError, ValueError, OverflowError, csv.Error) as exc:
        print("impact: %s" % exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
