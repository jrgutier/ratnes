"""Gate slicing, complete routing checks and an independent stock replay."""
from dataclasses import replace
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tests import test_lift_gate as gate
from tests.test_lift_prune import compact
from tools.liftcheck import impact, sliceproof


def reduce(data, graph):
    entries = sliceproof.layout(data, graph)
    labels = sliceproof.renumber(graph, entries)
    out = io.BytesIO()
    sliceproof.gates(data, labels, out)
    return out.getvalue(), labels


def command(src, dst, index, graph, files):
    pin = impact.save_index(index, graph, files)
    return [sys.executable, "-B", sliceproof.__file__, src, dst, "--expect",
            sha256(src.read_bytes()).hexdigest(), "--index", index, "--index-sha256", pin]


class GateRows(unittest.TestCase):
    def test_changes_across_a_gap(self):
        rows = [gate.Row(str(k), 0x8057 + k, 16 + k, ram) for k, ram in enumerate([
            {7: (5, 255), 13: (6, 255)}, {7: (4, 255), 22: (3, 3)},
            {7: (8, 255), 22: (3, 3)}, {7: (8, 255), 22: (3, 3), 27: (1, 1)}])]
        a, b, c, d = (gate.name(0, i) for i in range(4))
        e = gate.name(1)
        graph = {a: (d, d), b: (e,), c: (b,), d: (a, 4), e: (e,)}
        data = gate.pack_gates([gate.Gate(rows), gate.Gate(rows[:1])])
        result, labels = reduce(data, graph)
        self.assertEqual(labels, {a: a, d: b})
        expected = gate.pack_gates([gate.Gate([rows[0], rows[-1]]), gate.Gate([])])
        self.assertEqual(result, expected)
        self.assertEqual(reduce(result, {a: (b, b), b: (a, 4)})[0], result)

    def test_two_entrances_and_empty_gates(self):
        a, b, c = gate.name(0), gate.name(0, 1), gate.name(2)
        x = gate.Row("ram", 0x8057, 0, {})
        gates = [gate.Gate([x, x]), gate.Gate([]), gate.Gate([x])]
        data = gate.pack_gates(gates, [(1, b), (5, c), (6, b)])
        result, labels = reduce(data, {a: (), b: (b,), c: (3,)})
        self.assertEqual(labels, {b: a, c: c})
        gates[0].rows = [x]
        self.assertEqual(result, gate.pack_gates(gates, [(1, a), (5, c), (6, a)]))

    def test_reject_mismatched_layout(self):
        a, b = gate.name(0), gate.name(1)
        g = [gate.Gate([gate.start(1)])]
        data = gate.pack_gates(g)
        for bad in [b"", b"RLTJ" + data[4:], data[:-2], data + bytes(4),
                    gate.pack_gates(g, []), gate.pack_gates(g, [(1, b)])]:
            with self.assertRaises(ValueError):
                reduce(bad, {a: (4,)})
        for graph in ({}, {a: (b,)}, {a: (), b: ()}):
            with self.assertRaises(ValueError):
                reduce(data, graph)

    def test_reuse_and_omit(self):
        a, b = gate.name(0), gate.name(1)
        graph = {a: (4,), b: (b,)}
        remaining = set(graph)
        for u, action in [(a, "reuse"), (b, "omit")]:
            book = gate.section(1, 2)
            book.bonds = [(u, [0], list(graph[u]))]
            data = compact(book)
            dst = io.BytesIO()
            state = sliceproof.reduce_book(data, graph, remaining, {a: a}, dst)
            self.assertEqual(state, action)
            self.assertEqual(dst.getvalue(), b"")
        self.assertFalse(remaining)

    def test_bad_index_does_not_publish_output(self):
        with tempfile.TemporaryDirectory() as folder:
            top = Path(folder)
            src, b, dst = (top / name for name in ("table", "book", "out"))
            src.write_bytes(gate.pack_gates([gate.Gate([gate.start(1)])]))
            book = gate.section(1, 2)
            book.bonds = [(gate.name(0), [0], [4])]
            b.write_bytes(compact(book))
            graph, files = impact.inventory([b])
            bad = {gate.name(0): (3,)}
            cmd = command(src, dst, top / "mismatch", bad, files)
            out = subprocess.run(cmd, capture_output=True, text=True)
            self.assertIn("disagree on destinations", out.stderr)
            self.assertFalse(dst.exists())
            cmd = command(src, dst, top / "original", graph, files)
            b.write_bytes(b.read_bytes() + b"1")
            out = subprocess.run(cmd, capture_output=True, text=True)
            self.assertIn("digest mismatch", out.stderr)
            self.assertFalse(dst.exists())

class Stock(gate.ThreeBooks):
    def test_interleaved_dead_rows_and_contracts(self):
        # Gate zero's entrance moves. The second book loses a contract.
        # The third book can be reused byte for byte.
        for k in (0, 1):
            self.gates[k].rows *= 2
            book = self.books[k]
            book.sides[0].contracts *= 2
            book.bonds = [(gate.name(k, j), [j], [gate.name(k + 1, j if k == 0 else 0)])
                          for j in range(2)]
        data = gate.pack_gates(self.gates, [(gate.START, gate.name(0, 1))])
        books = [compact(j) for j in self.books]
        self.accepts(self.run_gates(data, books))
        with tempfile.TemporaryDirectory() as folder:
            top = Path(folder)
            src, dst = top / "table", top / "out"
            src.write_bytes(data)
            paths = [top / ("b%d" % j) for j in range(len(books))]
            for p, raw in zip(paths, books):
                p.write_bytes(raw)
            graph, files = impact.inventory(paths)
            cmd = command(src, dst, top / "index", graph, files)
            out = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stderr)
            info = json.loads(out.stdout)
            self.assertTrue(info["requires_replay"])
            self.assertEqual((info["rows"], info["retained_rows"]), (5, 3))
            self.assertEqual([b["action"] for b in info["books"]], ["replace", "replace", "reuse"])
            self.assertEqual(info["books"][1]["pruning"]["retained"], 1)
            result = (dst / "table").read_bytes()
            self.assertEqual(sha256(result).hexdigest(), info["candidate_sha256"])
            smaller = [(dst / "b0").read_bytes(), (dst / "b1").read_bytes(), books[2]]
            self.assertFalse((dst / "b2").exists())
            self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
        self.accepts(self.run_gates(result, smaller, extra=("--threads", "2")))
        normal = [replace(g, rows=g.rows[-1:]) for g in self.gates]
        self.assertEqual(result, gate.pack_gates(normal))
        normal[2].claim += 1
        self.rejects(self.run_gates(normal, smaller), f"gate=2 row=0 exit=0: {gate.PRICE} [b2]")
