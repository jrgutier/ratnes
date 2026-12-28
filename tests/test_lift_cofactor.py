"""Exact relation sections, compact delta preservation and independent replay."""
from dataclasses import replace
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

from tests import compact_book, test_lift_gate as gate
from tools.liftcheck import cofactor, fold


def compact(joint):
    return compact_book.compact(gate.pack_joint(joint))


def example(book):
    book.relations.append({(3, i) for i in range(8)})
    rows = book.sides[0].contracts[0].rows
    rows[1].twos = [(gate.COUNT, gate.P, 1)]
    return rows


def transform(data, **changes):
    options = dict(pc=0x8042, pair=(gate.COUNT, gate.P), contract=[], entry_pc=None, after_call=None)
    out = io.BytesIO()
    info = cofactor.rewrite(data, out, SimpleNamespace(**dict(options, **changes)))
    return out.getvalue(), info


class RelationSections(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        book = gate.section(3)
        cls.pairs = {(255, 0), (255, 1), (255, 2), (255, 253), (0, 255), (4, 255), (6, 17)}
        book.relations.append(cls.pairs)
        book.sets.extend([{255}, {0, 2}, {0, 4}, {1, 255}])
        rd = fold.Reader(compact(book))
        rd.tables()
        cls.tables = cofactor.Tables(rd)

    def test_all_slices_in_both_orders(self):
        for key in range(256):
            row = sum(1 << b for a, b in self.pairs if a == key)
            col = sum(1 << a for a, b in self.pairs if b == key)
            self.assertEqual(self.tables.section(1, key, False), row)
            self.assertEqual(self.tables.section(1, key, True), col)

    def test_fixed_by_set_and_bits(self):
        row = fold.START._replace(ram={1: (128, 128), 2: (0, 1)}, sets=((1, 11), (2, 7), (3, 2)),
                                  relations=((1, 2, 1), (2, 3, 0)))
        got = cofactor.specialize(row, self.tables, 1, 2)
        self.assertEqual(got, row._replace(sets=((1, 11), (2, 9), (3, 2)), relations=((2, 3, 0),)))

    def test_fixed_right_and_implied_pair(self):
        row = fold.START._replace(sets=((2, 8),), relations=((1, 2, 1),))
        got = cofactor.specialize(row, self.tables, 1, 2)
        self.assertEqual(got, row._replace(sets=((1, 10), (2, 8)), relations=()))
        implied = row._replace(sets=got.sets)
        self.assertEqual(cofactor.specialize(implied, self.tables, 1, 2), got)

    def test_preserve_unknown_ambiguous_empty_and_unrepresentable(self):
        row = fold.START._replace(relations=((1, 2, 1),))
        for item in (row, row._replace(ram={1: (255, 255)}),
                     row._replace(ram={1: (7, 255)}), row._replace(sets=((1, 1), (1, 2))),
                     row._replace(sets=((2, 8),), relations=row.relations * 2)):
            self.assertIs(cofactor.specialize(item, self.tables, 1, 2), item)
        self.assertIs(cofactor.specialize(row, self.tables, 2, 1), row)
        with self.assertRaisesRegex(ValueError, "unknown relation"):
            cofactor.specialize(row._replace(sets=((2, 8),), relations=((1, 2, 20),)), self.tables, 1, 2)
        with self.assertRaisesRegex(ValueError, "unknown set"):
            cofactor.specialize(row._replace(sets=((1, 256),)), self.tables, 1, 2)


class EditListing(unittest.TestCase):
    def setUp(self):
        self.book = gate.section(3)
        self.rows = example(self.book)

    def test_consecutive_rows_and_next_delta_match_independent_writer(self):
        self.rows[0].call = 1
        self.rows.insert(2, replace(self.rows[1], cuts=[gate.P]))
        self.rows.insert(4, replace(self.rows[1]))
        data = compact(self.book)
        result, report = transform(data, entry_pc=0x8040, after_call=0x8040, contract=[0])
        self.assertEqual(report, dict(contracts=1, changed_contracts=1, changed_rows=2))
        for r in self.rows[1:3]:
            r.ones, r.twos = [(gate.P, 7)], []
        self.assertEqual(result, compact(self.book))
        for changes in (dict(after_call=1), dict(entry_pc=1), dict(pc=0x8040), dict(pair=(0, 1))):
            with self.assertRaisesRegex(ValueError, "no matching"):
                transform(data, **changes)

    def test_preserve_call_entry_and_caller_pair(self):
        self.rows[0].call = 1
        self.rows[0].twos = self.rows[1].twos
        with self.assertRaisesRegex(ValueError, "no matching"):
            transform(compact(self.book), after_call=0x8040)
        self.rows[1].call = 1
        with self.assertRaisesRegex(ValueError, "no matching"):
            transform(compact(self.book))
        self.rows[0].call = 0
        with self.assertRaisesRegex(ValueError, "no matching"):
            transform(compact(self.book), pc=0x8040)

    def test_reject_bad_requests_and_incomplete_books(self):
        data = compact(self.book)
        for changes in (dict(pc=65536), dict(pair=(1, 1)), dict(pair=(2048, 0)), dict(after_call=-1),
                        dict(entry_pc=-1), dict(contract=[1]), dict(contract=[-1])):
            with self.assertRaises(ValueError):
                transform(data, **changes)
        for bad in (data[:9], data[:-1], data + b"x"):
            with self.assertRaises(ValueError):
                transform(bad)
        self.book.sides *= 2
        with self.assertRaisesRegex(ValueError, "single side"):
            transform(compact(self.book))

    def test_pin_new_file_and_no_partial_output(self):
        data = compact(self.book)
        script = Path(cofactor.__file__)
        with tempfile.TemporaryDirectory() as td:
            a, b = Path(td) / "source", Path(td) / "new"
            a.write_bytes(data)
            cmd = [sys.executable, "-B", str(script), str(a), str(b), "--pair", "0", "0x30",
                   "--pc", "0x8042", "--expect"]
            pin = hashlib.sha256(data).hexdigest()
            for extra in (["0" * 64], [pin, "--entry-pc", "1"]):
                self.assertEqual(subprocess.run(cmd + extra, capture_output=True).returncode, 2)
                self.assertFalse(b.exists())
            info = json.loads(subprocess.check_output(cmd + [pin]))
            self.assertTrue(info["requires_replay"])
            self.assertEqual(info["candidate_sha256"], hashlib.sha256(b.read_bytes()).hexdigest())
            b.write_bytes(b"keep")
            self.assertEqual(subprocess.run(cmd + [pin], capture_output=True).returncode, 2)
            self.assertEqual(b.read_bytes(), b"keep")
            self.assertEqual(a.read_bytes(), data)


class CheckedCandidate(gate.ThreeBooks):
    def test_replay_and_insufficient_price(self):
        example(self.books[2])
        data, report = transform(compact(self.books[2]))
        self.assertEqual(report["changed_rows"], 1)
        books = [compact(j) for j in self.books[:2]] + [data]
        self.accepts(self.run_gates(self.gates, books, extra=("--threads", "2")))
        self.gates[2].claim += 1
        self.rejects(self.run_gates(self.gates, books), f"gate=2 row=0 exit=0: {gate.PRICE} [b2]")
