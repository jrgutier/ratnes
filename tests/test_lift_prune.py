"""Call closure, compact numbering and a fresh replay with the gate checker."""
from dataclasses import replace
import hashlib
import io
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

from tests import compact_book, test_lift_gate as gate
from tools.liftcheck import prune


def compact(joint):
    return compact_book.compact(gate.pack_joint(joint))


def rewrite(data):
    out = io.BytesIO()
    info = prune.rewrite(data, out)
    return out.getvalue(), info


def graph(ids, calls, roots, version=7):
    """Independent writer. Name contracts before choosing their physical order."""
    index = {k: i for i, k in enumerate(ids)}
    contracts = []
    for k in ids:
        a = 1 + k % 8
        entry = gate.Row(str(k), 0x8000 + k, k * 192, {a: gate.exact(k % 256)},
                         ones=[(a, k % 3)], twos=[(1, 2, 0)], wait=65536 - k,
                         caps=[(0, k)] if version == 7 else [])
        rows = [replace(entry, call=index[t] + 1, cuts=[1, 193]) for t in calls.get(k, ())]
        rows.append(replace(entry, g=k, ram={}))
        exits = [replace(entry, pc=0x8042, ones=[])]
        contracts.append(gate.joint.Contract(entry, [a], exits, rows, puts=[(a, 0)]))
    joint = gate.Joint([gate.Side(contracts, {1, 2}, {0})], relations=[{(0, 1)}], pairs=[(1, 2, 0)])
    if version >= 6:
        joint.terms = [(1, gate.itself())]
    if version == 7:
        joint.weights, joint.sums = [gate.itself()], [[(1, 0)]]
    joint.bonds = [(gate.name(0, j), [index[k]], [gate.name(1, j)]) for j, k in enumerate(roots)]
    return joint


class Prune(unittest.TestCase):
    def test_shared_callees_cycles_and_entry_deltas(self):
        calls = {1: [5, 6], 3: [5], 5: [3], 6: [6], 2: [4], 4: [2]}
        for version in (5, 6, 7):
            with self.subTest(version=version):
                roots = [3, 1]
                data = compact(graph(range(8), calls, roots, version))
                result, info = rewrite(data)
                expected = compact(graph([1, 3, 5, 6], calls, roots, version))
                self.assertEqual(result, expected)
                self.assertEqual(info, dict(contracts=8, retained=4, bonds=2, rows=15,
                                            retained_rows=9, input_bytes=len(data), output_bytes=len(result)))
                self.assertEqual(rewrite(result)[0], result)

    def test_shrinking_call_width_changes_listing_length(self):
        calls = {0: [197, 194, 1, 197], 197: [1]}
        data = compact(graph(range(198), calls, [0]))
        result, info = rewrite(data)
        self.assertEqual(info["retained"], 4)
        self.assertEqual(result, compact(graph([0, 1, 194, 197], calls, [0])))

    def test_multiple_bonds_to_one_root_and_no_change(self):
        data = compact(graph([0, 1], {1: [0]}, [1, 1]))
        self.assertEqual(rewrite(data)[0], data)

    def test_reject_ambiguous_or_missing_roots(self):
        for bonds in ([], [(1, [2], [0])], [(1, [0], [])], [(2, [0], [0]), (2, [1], [0])]):
            book = graph([0, 1], {}, [0])
            book.bonds = bonds
            with self.assertRaisesRegex(ValueError, "bond|contract"):
                rewrite(compact(book))
        with self.assertRaisesRegex(ValueError, "single side"):
            rewrite(compact(gate.joint.make_joint()))

    def test_reject_lost_calls_and_framing(self):
        book = graph([0, 1], {}, [1])
        data = compact(book)
        book.sides[0].contracts[1].rows[0].call = 3
        with self.assertRaisesRegex(ValueError, "call outside"):
            rewrite(compact(book))
        for invalid in (data[:9], data[:-1], data + b"x"):
            with self.assertRaises(ValueError):
                rewrite(invalid)
        obj = prune.Book(data)
        corrupt = bytearray(data)
        struct.pack_into("<I", corrupt, obj.offset(1), 0)
        with self.assertRaisesRegex(ValueError, "listing length"):
            rewrite(corrupt)

    def test_command_pins_input_and_refuses_overwrite(self):
        data = compact(graph([0, 1], {}, [1]))
        with tempfile.TemporaryDirectory() as directory:
            src, dst = (Path(directory) / name for name in ("input", "candidate"))
            src.write_bytes(data)
            cmd = [sys.executable, "-B", prune.__file__, str(src), str(dst), "--expect"]

            def invoke(pin):
                return subprocess.run(cmd + [pin], capture_output=True, text=True)

            self.assertNotEqual(invoke("0" * 64).returncode, 0)
            self.assertFalse(dst.exists())
            pin = hashlib.sha256(data).hexdigest()
            info = json.loads(invoke(pin).stdout)
            self.assertTrue(info["requires_replay"])
            self.assertEqual(info["candidate_sha256"], hashlib.sha256(dst.read_bytes()).hexdigest())
            self.assertNotEqual(invoke(pin).returncode, 0)
            self.assertEqual(src.read_bytes(), data)
            self.assertEqual(dst.read_bytes(), compact(graph([1], {}, [1])))


class Replay(gate.ThreeBooks):
    def test_remapped_call_and_price_control(self):
        joint = self.books[2]
        tag, _, dest = joint.bonds[0]
        original, = joint.sides[0].contracts
        # The first row must still cover its own instruction. Extract the
        # second instruction into a callee with the third row as its exit.
        first, second, third = original.rows[:3]
        leaf = replace(original, entry=second, rows=[second], exits=[third])
        caller = replace(original, rows=[first, replace(second, call=2), *original.rows[2:]])
        joint.sides[0].contracts = [original, leaf, original, caller]
        joint.bonds = [(tag, [3], dest)]
        books = [compact(j) for j in self.books]
        self.accepts(self.run_gates(self.gates, books))
        books[2], info = rewrite(books[2])
        self.assertEqual(info["retained"], 2)
        self.accepts(self.run_gates(self.gates, books, extra=("--threads", "2")))
        self.gates[2].claim += 1
        self.rejects(self.run_gates(self.gates, books), f"gate=2 row=0 exit=0: {gate.PRICE} [b2]")
