"""Terminal candidate folding with independent compact fixtures and real stock replays."""
from dataclasses import replace
import hashlib
import io
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

from tests import test_lift_gate as gate
from tests import compact_book
from tests.test_lift_sums import timers_joint
from tests.test_lift_terms import walk_joint
from tools.liftcheck import fold, bookstats


def options(**changes):
    defaults = dict(gate=2, terminal=gate.END, pc=[], idle_pc=[], keep_cell=[])
    return SimpleNamespace(**dict(defaults, **changes))


def compact(joint):
    return compact_book.compact(gate.pack_joint(joint))


def transform(data, **changes):
    output = io.BytesIO()
    report = fold.rewrite(data, output, options(**changes))
    return output.getvalue(), report


class TerminalFold(gate.ThreeBooks):
    def setUp(self):
        super().setUp()
        self.book = self.books[2]
        self.body = self.book.sides[0].contracts[0]
        self.body.exits.append(replace(self.body.exits[0], caps=[]))
        self.book.bonds[0][2].append(gate.END)

    def checked(self, body):
        books = [compact(j) for j in self.books[:2]] + [body]
        return self.run_gates(self.gates, books, extra=("--threads", "2"))

    def test_replays_original_and_reduced_book(self):
        original = compact(self.book)
        self.accepts(self.checked(original))
        data, report = transform(original)
        self.assertEqual(report["removed_exits"], 1)
        self.assertEqual(report["rows_before"], report["rows_after"])
        self.assertLess(len(data), len(original))
        self.accepts(self.checked(data))
        self.gates[2].claim += 1
        self.rejects(self.checked(data), f"gate=2 row=0 exit=0: {gate.PRICE} [b2]")

    def test_callers_keep_their_other_exits_and_prices(self):
        other = gate.name(2, 1)
        unpaid = replace(self.body.entry, caps=[])
        self.body.exits += [unpaid, replace(self.body.exits[0], g=unpaid.g),
                            replace(self.body.exits[0], g=unpaid.g + 2)]
        self.book.bonds[0][2].extend([other, gate.END, gate.END])
        data, report = transform(compact(self.book), pc=[0xffff])
        self.assertEqual(report["removed_exits"], 1)
        self.body.exits = [replace(self.body.exits[i], ram={}, caps=[]) for i in (0, 4)] + self.body.exits[2:4]
        self.book.bonds[0][2][:] = [gate.END, gate.END, other, gate.END]
        self.assertEqual(data, compact(self.book))

    def test_only_common_ram_survives_exit_folding(self):
        first, second = self.body.exits
        second.ram = {**first.ram, gate.P: (1, 255)}
        first.ram = {**first.ram, gate.P: (0, 255)}
        data, _ = transform(compact(self.book))
        common = {k: v for k, v in first.ram.items() if k != gate.P}
        self.assertTrue(common)
        self.body.exits = [replace(first, ram=common, caps=[])]
        self.book.bonds[0][2].pop()
        self.assertEqual(data, compact(self.book))

    def test_same_instruction_after_dropping_local_facts(self):
        # This continuation uses no further sum constraints. A duplicate row
        # with an extra local limit can be covered by the less restrictive row.
        for row in self.body.rows:
            row.caps = []
        row = self.body.row("high 4")
        self.body.rows.append(replace(row, caps=[(0, gate.MOST)]))
        original = compact(self.book)
        self.accepts(self.checked(original))
        data, report = transform(original, pc=[row.pc])
        self.assertEqual(report["rows_before"] - report["rows_after"], 1)
        self.accepts(self.checked(data))
        del self.body.rows[self.body.at("load 4")]
        broken, _ = transform(compact(self.book), pc=[row.pc])
        result = self.checked(broken)
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("rejected:", result.stderr)
        self.assertIn("[b2]", result.stderr)

    def test_cli_pin_and_new_path(self):
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "test.rltj"
            dst = Path(folder) / "proposal.rltj"
            data = compact(self.book)
            src.write_bytes(data)
            cmd = [sys.executable, "-B", fold.__file__, src, dst, "--gate", "2", "--terminal", "2",
                   "--idle-pc", "0x9000", "--keep-cell", "1", "--expect"]
            digest = hashlib.sha256(data).hexdigest()
            for pin, status in [("0" * 64, 2), (digest, 0), (digest, 2)]:
                run = subprocess.run(cmd + [pin], capture_output=True, text=True)
                self.assertEqual(run.returncode, status, run.stderr)
                if not status:
                    result = json.loads(run.stdout)
                    self.assertTrue(result["requires_replay"])
                    self.assertEqual(result["candidate_sha256"], hashlib.sha256(dst.read_bytes()).hexdigest())
                elif pin != digest:
                    self.assertFalse(dst.exists())
            self.assertEqual(dst.read_bytes(), transform(data, idle_pc=[0x9000], keep_cell=[1])[0])
            self.assertEqual(src.read_bytes(), data)

    def test_invalid_input_does_not_return_an_estimate_or_a_proposal(self):
        good = compact(self.book)
        for payload in (b"", good[:-1], good + b"x", compact(gate.joint.make_joint())):
            with self.assertRaises(ValueError):
                transform(payload)
        for settings in (dict(gate=1), dict(terminal=0)):
            with self.assertRaises(ValueError):
                transform(good, **settings)
        self.book.bonds *= 2
        with self.assertRaises(ValueError):
            transform(compact(self.book))


class CompactRows(unittest.TestCase):
    def test_number_boundaries(self):
        for n in (0, 191, 192, 193, 447, 448, 16319, 16320, 65537, (1 << 32) - 1):
            code = fold.number(n)
            self.assertEqual(code, compact_book.number(n))
            self.assertEqual(bookstats.Reader(code).number(), n)
        for n in (-1, 1 << 32):
            with self.assertRaises(ValueError):
                fold.number(n)

    def test_decoded_rows_match_the_independent_encoder(self):
        for book in [gate.joint.make_joint(), timers_joint(), walk_joint()]:
            data = compact(book)
            stream = bookstats.Reader(data)
            version, scale, pairs, sides = stream.tables()
            self.assertEqual(scale, book.per)
            self.assertEqual(sides, len(book.sides))
            for side in book.sides:
                self.assertEqual(stream.book(pairs), len(side.contracts))
                previous = fold.START
                for contract in side.contracts:
                    previous = self.check_row(stream, previous, contract.entry, version == 7)
                    stream.writes()
                    self.assertEqual(stream.number(), len(contract.exits))
                    last = previous
                    for row in contract.exits:
                        last = self.check_row(stream, last, row, version == 7)

    def check_row(self, stream, previous, expected, summed):
        start = stream.pos
        row = fold.decode(stream, previous, summed)
        self.assertEqual(stream.data[start:stream.pos], fold.encode(previous, row))
        self.assertEqual(row.price, expected.g)
        self.assertEqual(row.ram, {a: pair for a, pair in expected.ram.items() if pair[1]})
        self.assertEqual(list(row.sets), expected.ones)
        self.assertEqual(list(row.relations), expected.twos)
        self.assertEqual(list(row.limits), expected.caps if summed else [])
        return row

    def test_drop_duplicates_only_after_the_same_action(self):
        head = bytearray(fold.START.state)
        head[10:13] = struct.pack("<HB", 0x8040, 1)
        head[15] = 0
        source = fold.Row(bytes(head), {}, 1, ((3, 1), (4, 2), (2048, 7)), ((3, 4, 0),), ((2, 8),))
        row = fold.project(source, options(idle_pc=[0x8040], keep_cell=[4]))
        self.assertEqual(row.sets, ((4, 2), (2048, 7)))
        self.assertEqual((row.relations, row.limits), ((), ()))
        for pending in (1, 2):
            head[15] = pending
            self.assertIsNone(fold.project(source._replace(state=bytes(head)), options(idle_pc=[0x8040])))
        rows = [(source, b"\0\0"), (source, b"\0\0"), (source, b"\0\0"),
                (source, b"\0\1\5"), (source, b"\1\0"), (source, b"\1\0")]
        raw = b"".join(fold.encode(source, r) + how for r, how in rows)
        reader = bookstats.Reader(struct.pack("<II", len(rows), len(raw)) + raw)
        old, new, result = fold.listing(reader, source, True, options(pc=[0x8040]))
        self.assertEqual((old, new), (6, 5))
        check = bookstats.Reader(result)
        self.assertEqual(check.word(), new)
        self.assertEqual(check.word(), len(result) - 8)
        last = source
        for expected in (source, fold.project(source, options(pc=[0x8040])),
                         fold.project(source, options(pc=[0x8040])), source, source):
            last = fold.decode(check, last, True)
            self.assertEqual(last, expected)
            check.number()
            for _ in range(check.number()):
                check.number()
        self.assertEqual(check.pos, len(result))

    def test_invalid_compact_deltas(self):
        for data in (b"\x0c", b"\x80", b"\x08\x01", b"\x10\x01\x01", b"\x10\x01\x03",
                     b"\x40\x01\x06", b"\x02\x01\x00\x08\1\1", b"\x01\xff"):
            with self.assertRaises(ValueError):
                fold.decode(bookstats.Reader(data), fold.START, True)

    def test_cached_sets_follow_edits_even_across_unprojected_rows(self):
        cache = fold.Projection([7])
        prev = fold.START
        for sets, project_now in (
            ([(7, 2), (1024, 1), (2049, 3)], True),
            ([(1, 9), (7, 2), (2049, 3)], True),
            ([(7, 8), (2049, 3)], False),
            ([(7, 8), (55, 9), (2049, 3)], True),
            ([(7, 8), (2048, 1), (2049, 7)], True),
            ([(10, 9), (2048, 1)], True),
            ([], True),
        ):
            raw = fold.encode(prev, prev._replace(sets=tuple(sets)))
            prev = fold.decode(bookstats.Reader(raw), prev, False, cache)
            if project_now:
                self.assertEqual(cache.sets(prev.sets), tuple(x for x in sets if x[0] == 7 or x[0] >= 2048))
