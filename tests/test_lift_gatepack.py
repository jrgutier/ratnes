"""RLTG dictionary compaction, with independent encodings and stock replays."""
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from tests import test_lift_gate as gate
from tools.liftcheck import gatepack


def example(padded):
    # The last row is the only user of a set, a relation and a sum.
    # Its change also removes an earlier RAM fact.
    many = set(range(256))
    relation = {(2, 7), (0, 255)}
    count = list(range(256))
    rows = [gate.Row("first", 0x8057, 42, {4: (6, 255), 17: (2, 3)}),
            gate.Row("last", 0x805a, 3, {4: (6, 255), 32: (5, 7)})]
    if padded:
        rows[1] = replace(rows[1], ones=[(33, 4)], twos=[(7, 11, 3)], caps=[(2, 174)])
        return gate.Gate(rows, sets=[many, set(), {33}, {77}, {1, 3}],
                         relations=[set(), {(3, 4)}, set(), relation],
                         kinds={2047: 2}, pairs=[(8, 9, 1)],
                         sums=[[], [(1, 0)], [(17, 3), (5, 1)], []],
                         weights=[[5] * 256, count, [8] * 256, [12] * 256])
    rows[1] = replace(rows[1], ones=[(33, 2)], twos=[(7, 11, 1)], caps=[(0, 174)])
    return gate.Gate(rows, sets=[many, {33}, {1, 3}], relations=[{(3, 4)}, relation],
                     kinds={2047: 1}, pairs=[(8, 9, 0)], sums=[[(17, 1), (5, 0)]],
                     weights=[count, [12] * 256])


def fixture(padded):
    empty = gate.Gate([], kinds={}, pairs=[], sets=[set()], relations=[],
                      terms=[], weights=[], sums=[])
    return gate.pack_gates([example(padded), empty, example(False)],
                           [(11, gate.name(2, 1)), (3, gate.name(0))])


class Compaction(unittest.TestCase):
    def test_only_live_definitions_remain_in_order(self):
        source, expected = fixture(True), fixture(False)
        self.assertLess(len(expected), len(source))
        self.assertEqual(gatepack.compact(source), expected)
        self.assertEqual(gatepack.compact(expected), expected)

    def test_out_of_range_ids(self):
        g = example(True)
        row = g.rows[-1]
        for kind, edits in [("set", dict(kinds={1: 5})),
                            ("relation", dict(pairs=[(6, 7, 4)])),
                            ("weight", dict(sums=[[], [], [(1, 4)]])),
                            ("set", dict(rows=[replace(row, ones=[(1, 5)])])),
                            ("relation", dict(rows=[replace(row, twos=[(2, 3, 4)])])),
                            ("sum", dict(rows=[replace(row, caps=[(4, 3)])]))]:
            with self.subTest(edits=edits), self.assertRaisesRegex(ValueError, kind):
                gatepack.compact(gate.pack_gates([replace(g, **edits)]))

    def test_bad_lengths_and_format(self):
        data = fixture(True)
        for bad in [b"", data[:10], b"RLTJ" + data[4:], data[:4] + b"\2" + data[5:],
                    data[:12] + b"\xff\xff", data[:1052] + b"\xff" * 4,
                    data[:len(data) // 2], data[:-1], data + b"\0"]:
            with self.subTest(size=len(bad)), self.assertRaises(ValueError):
                gatepack.compact(bad)
        with self.assertRaisesRegex(ValueError, "terms"):
            gatepack.compact(gate.pack_gates([replace(example(True), sums=[[(1, 1)] * 17])]))

    def test_never_replace_an_input_or_leave_a_partial_file(self):
        with tempfile.TemporaryDirectory() as folder:
            src, dst = Path(folder) / "a", Path(folder) / "b"
            data = fixture(True)
            src.write_bytes(data[:-1])
            with self.assertRaises(ValueError):
                gatepack.convert(src, dst)
            self.assertFalse(dst.exists())
            src.write_bytes(data)
            with self.assertRaises(FileExistsError):
                gatepack.convert(src, src)
            expected = fixture(False)
            self.assertEqual(gatepack.convert(src, dst), (len(data), len(expected)))
            self.assertEqual(dst.read_bytes(), expected)
            with self.assertRaises(FileExistsError):
                gatepack.convert(src, dst)
            self.assertEqual(src.read_bytes(), data)
            self.assertEqual(dst.read_bytes(), expected)


class StockReplay(gate.ThreeBooks):
    def packed_gates(self):
        data = gate.pack_gates(self.gates)
        result = gatepack.compact(data)
        self.assertLess(len(result), len(data))
        return result

    def test_transfers_and_price_refusal(self):
        for g in self.gates:
            g.relations.insert(0, set())
            g.pairs = [(gate.Q, gate.P, 1)]
        self.accepts(self.run_gates(self.packed_gates(), self.books))
        self.gates[2].claim += 1
        self.rejects(self.run_gates(self.packed_gates(), self.books),
                     f"gate=2 row=0 exit=0: {gate.PRICE} [b2]")

    def test_required_pair_survives_renumbering(self):
        self.gates[1].relations = [self.gates[1].relations[0], set()]
        self.gates[1].pairs = [(gate.Q, gate.P, 1)]
        for data in (gate.pack_gates(self.gates), self.packed_gates()):
            self.rejects(self.run_gates(data, self.books),
                         f"gate=0 row=0 exit=0 byte=${gate.Q:04X}: {gate.PAIR} [b0]")
