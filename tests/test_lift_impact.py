"""Independent graph walks and compact-file tests for the edit planner."""
import hashlib
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

from tests.compact_book import compact
from tests.test_lift_joint import make_joint, pack_joint
from tests.test_lift_sums import timers_joint
from tests.test_lift_terms import walk_joint
from tools.liftcheck import impact


FIRST = impact.GATE
A, B, C, D, E = [FIRST + i for i in range(5)]


def book(bonds):
    joint = make_joint()
    joint.bonds = bonds
    return compact(pack_joint(joint))


def one_walk_at_a_time(graph, roots, cut, altered):
    result = {}
    for i, root in enumerate(roots):
        visited = set()
        todo = [root]
        while todo:
            tag = todo.pop()
            if tag in visited or tag < FIRST:
                continue
            visited.add(tag)
            result[tag] = result.get(tag, 0) | (1 << i)
            if tag not in cut:
                todo.extend(altered.get(tag, graph[tag]))
    return result


class ImpactTests(unittest.TestCase):
    def test_compact_layouts_and_member_bonds(self):
        for joint in (make_joint(), walk_joint(), timers_joint()):
            with self.subTest(terms=joint.terms is not None, sums=joint.sums is not None):
                tag, ids, targets = joint.bonds[0]
                joint.bonds = [(tag, ids, targets), (A, ids, targets)]
                data = compact(pack_joint(joint))
                self.assertEqual(impact.bonds(data), {A: tuple(targets)})
                for bad in (b"", b"bad!" + data[4:], data[:-1], data + b"X"):
                    with self.assertRaises(ValueError):
                        impact.bonds(bad)

    def test_malformed_bonds(self):
        for bonds in ([(A, [0, 99], [4])], [(A, [0, 0], [])],
                      [(A, [0, 0], [4]), (A, [1, 0], [4])]):
            with self.subTest(bonds=bonds), self.assertRaises(ValueError):
                impact.bonds(book(bonds))

    def test_index_is_a_pinned_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "gate"
            path.write_bytes(book([(B, [1, 0], [C])]))
            graph, files = impact.inventory([path])
            with self.assertRaises(ValueError):
                impact.inventory([path, path])
            cache = path.with_name("index")
            key = impact.save_index(cache, graph, files)
            self.assertEqual(key, hashlib.sha256(cache.read_bytes()).hexdigest())
            path.unlink()
            self.assertEqual(impact.read_index(cache, key), (graph, files))
            with self.assertRaises(FileExistsError):
                impact.save_index(cache, graph, files)
            cache.write_bytes(cache.read_bytes() + b" ")
            with self.assertRaises(ValueError):
                impact.read_index(cache, key)
            for rows in ([[A, [-1]]], [[True, []]], [[A, [2 * FIRST]]],
                         [[A, [B]], [A, [C]]], [], [None]):
                raw = json.dumps([impact.INDEX_TYPE, files, rows]).encode()
                cache.write_bytes(raw)
                with self.subTest(rows=rows), self.assertRaises(ValueError):
                    impact.read_index(cache, hashlib.sha256(raw).hexdigest())

    def test_remote_shards_and_local_book_reproduce_full_graph(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            books = []
            for tag, dest in ((A, B), (B, 4), (C, B)):
                path = root / str(tag)
                path.write_bytes(book([(tag, [0, 0], [dest])]))
                books.append(path)
            cmd = [sys.executable, "-B", impact.__file__]

            def invoke(*args):
                data = subprocess.run([*cmd, *args], capture_output=True, check=True)
                return json.loads(data.stdout)

            edits = root / "links"
            edits.write_text(f"source\texit\told\tnew\n{A}\t0\t{B}\t{C}\n")
            full = invoke("--save-index", root / "full", "--edits", edits, *books)
            args = []
            for path in books[:2]:
                idx = path.with_suffix(".json")
                report = invoke("--save-index", idx, path)
                self.assertEqual(report["gate_rows"], 1)
                args.extend(["--shard", idx, report["index_sha256"]])
                path.unlink()
            joined = invoke(*args, "--save-index", root / "joined", "--edits", edits, books[2])
            self.assertEqual(joined, full)
            self.assertEqual((root / "full").read_bytes(), (root / "joined").read_bytes())
            # The new local book can change without transferring either old book.
            books[2].write_bytes(book([(C, [0, 0], [4])]))
            update = invoke(*args, "--edits", edits, books[2])
            self.assertEqual((update["gained"], update["lost"]), (1, 1))

    def test_shards_reject_bad_pins_overlaps_and_incomplete_walks(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            src, idx, edits, out = [root / k for k in ("gate", "index", "changes", "out")]
            src.write_bytes(book([(A, [0, 0], [B]), (B, [0, 0], [C])]))
            edits.write_text(f"source\texit\told\tnew\n{A}\t0\t{B}\t{B}\n")
            pin = impact.save_index(idx, *impact.inventory([src]))
            part = ["--shard", idx, pin]
            cmd = [sys.executable, "-B", impact.__file__, "--save-index", out]
            for args in ([*part, *part], [*part, src], [*part, "--edits", edits],
                         [*part, "--cuts", edits], [*part, "--output", edits],
                         ["--shard", idx, "0" * 64], [*part, "--index", idx, "--expect", pin]):
                with self.subTest(args=args):
                    result = subprocess.run([*cmd, *args], capture_output=True)
                    self.assertEqual((result.returncode, result.stdout), (2, b""))
                    self.assertFalse(out.exists())

    def test_ordinal_changes_apply_on_returns(self):
        graph = {A: (B, B), B: (B, C), C: (A, 4, 4, D), D: (4,), E: (E, 2)}
        edits = {(A, 0): (B, E), (A, 1): (B, B)}
        report, old, new = impact.analyze(graph, edits, {D})
        self.assertEqual(old, {C: ("terminal", 2, 3), D: ("cut", 0, 3)})
        self.assertEqual(new, {C: ("terminal", 2, 2), D: ("cut", 0, 2), E: ("terminal", 1, 3)})
        self.assertEqual((report["changed_owners"], report["gained"], report["lost"]), (2, 1, 0))
        self.assertEqual(report["after"]["member_exits"], 3)
        self.assertEqual(report["retargeted"], 1)

    def test_dangling_links_and_nonterminating_components(self):
        graph = {A: (B,), B: (D,), C: (C,)}
        edits = {(A, 0): (B, C)}
        with self.assertRaises(ValueError):
            impact.analyze(graph, edits, set())
        report, old, new = impact.analyze(graph, edits, {B})
        self.assertEqual(old, {B: ("cut", 0, 1)})
        self.assertEqual(new, {})
        self.assertEqual(report["after"]["origins_without_endpoint"], 1)

    def test_origin_bits_match_independent_walks(self):
        rng = random.Random(23851)
        nodes = [FIRST + i for i in range(61)]
        for _ in range(12):
            graph = {t: tuple(rng.choices(nodes + [0, 4], k=rng.randrange(7))) for t in nodes}
            roots = rng.choices(nodes, k=257)
            cut = set(rng.sample(nodes, 5))
            altered = {u: tuple(rng.sample(nodes, 2)) for u in rng.sample(nodes, 4)}
            expected = one_walk_at_a_time(graph, roots, cut, altered)
            self.assertEqual(impact.propagate(graph, roots, cut, altered), expected)

    def test_paired_walks_keep_original_and_redirected_routes_separate(self):
        graph = {A: (C,), B: (D,), C: (C,), D: (B,)}
        owners = impact.propagate(graph, [A, B], set(), {A: (E,)}, split=1)
        self.assertEqual(owners, {A: 1, B: 2, C: 1, D: 2})
        with self.assertRaisesRegex(ValueError, "missing reachable gate row"):
            impact.propagate(graph, [B, A], set(), {A: (E,)}, split=1)

    def test_both_reports_match_independent_walks(self):
        rng = random.Random(193)
        nodes = [FIRST + i for i in range(65)]
        for _ in range(8):
            graph = {t: tuple(rng.choices(nodes + [0, 4, 4], k=rng.randrange(6))) for t in nodes}
            changed = {t: list(out) for t, out in graph.items()}
            cut = set(rng.sample(nodes, 5))
            edits = {}
            for tag, out in changed.items():
                for i, target in enumerate(out):
                    if target >= FIRST and rng.randrange(4):
                        out[i] = rng.choice(nodes)
                        edits[tag, i] = (target, out[i])
            report, first, last = impact.analyze(graph, edits, cut)
            for side, edges, result, col in (("before", graph, first, 0), ("after", changed, last, 1)):
                roots = [pair[col] for pair in edits.values()]
                reached = one_walk_at_a_time(edges, roots, cut, {})
                ends = {}
                for tag, bits in reached.items():
                    count = sum(t < FIRST for t in edges[tag])
                    if tag in cut:
                        ends[tag] = ("cut", 0, bits)
                    elif count:
                        ends[tag] = ("terminal", count, bits)
                self.assertEqual(result, ends)
                self.assertEqual(report[side]["reached"], len(reached))

    def test_reject_stale_or_duplicate_edits(self):
        graph = {A: (B,), B: (4,), C: (A,)}
        head = "source\texit\told\tnew\n"
        valid = f"{A}\t0\t{B}\t{C}\n"
        self.assertEqual(impact.changes((head + valid).encode(), graph), {(A, 0): (B, C)})
        for row in ("", valid * 2, f"{A}\t0\t{C}\t{B}\n", f"{A}\t1\t{B}\t{C}\n",
                    f"{A}\t0\t{B}\t{D}\n", f"{A}\t0\t{B}\t4\n", f"{A}\t-1\t{B}\t{C}\n"):
            with self.subTest(row=row), self.assertRaises(ValueError):
                impact.changes((head + row).encode(), graph)
        with self.assertRaises(ValueError):
            impact.stops(f"label\n{B}\n{B}\n".encode(), graph)

    def test_cli_live_and_indexed_agree_and_do_not_overwrite(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            src, idx, changes, cuts, out = [root / k for k in ("gate", "index", "edits", "cuts", "out")]
            src.write_bytes(book([(A, [0, 0], [B]), (B, [0, 0], [4]), (C, [0, 0], [4])]))
            changes.write_text(f"source\texit\told\tnew\n{A}\t0\t{B}\t{C}\n")
            cuts.write_text(f"label\n{C}\n")
            cmd = [sys.executable, "-B", impact.__file__, "--edits", changes, "--cuts", cuts]
            result = subprocess.run([*cmd, "--save-index", idx, "--output", out, src],
                                    capture_output=True, text=True, check=True)
            first = json.loads(result.stdout)
            self.assertEqual(first["after"]["cuts"], 1)
            self.assertEqual(first["after"]["terminals"], 0)
            self.assertEqual(first["before"]["terminals"], 1)
            self.assertEqual(first["output_sha256"], hashlib.sha256(out.read_bytes()).hexdigest())
            expected = out.read_bytes()
            self.assertIn(f"0\t2\t{C}\tcut\t0\t0x0\t0x1\n".encode(), expected)
            replay = [*cmd, "--index", idx, "--expect", first["index_sha256"]]
            src.unlink()
            again = root / "other"
            second = subprocess.run([*replay, "--output", again], capture_output=True, check=True)
            self.assertEqual(first, json.loads(second.stdout))
            self.assertEqual(expected, again.read_bytes())
            for bad in ([*cmd], [*cmd, "--index", idx], [*replay, "--output", out],
                        [*replay, src], [*replay[:-1], "0" * 64]):
                failure = subprocess.run(bad, capture_output=True)
                self.assertEqual((failure.returncode, failure.stdout), (2, b""))
            self.assertEqual(out.read_bytes(), expected)
