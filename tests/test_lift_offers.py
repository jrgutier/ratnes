import argparse
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

from tools.liftcheck import impact, offers


A, B, C, D, E, F = range(impact.GATE, impact.GATE + 6)


def all_stopped(graph, tag, chosen, gain, choices):
    """Independent forward walk for one group selection."""
    visited = set()
    todo = [tag] if gain else []
    while todo:
        current = todo.pop()
        if current in visited:
            continue
        if current < impact.GATE:
            return False
        visited.add(current)
        if not any(choices.get((current, name), 0) >= gain for name in chosen):
            todo.extend(graph[current])
    return True


class OfferTests(unittest.TestCase):
    def test_replacements_stop_the_path(self):
        graph = {A: (B,), B: (C, D), C: (4,), D: (4,)}
        edits = {(A, 0): (B, B)}
        menu = {(B, "early"): 4, (C, "left"): 6, (D, "right"): 6}
        result = offers.describe(graph, edits, {(A, 0): 4}, menu, True)
        self.assertEqual(result["minimal_plans"], [["early"], ["left", "right"]])
        result = offers.describe(graph, edits, {(A, 0): 6}, menu, True)
        self.assertEqual(result["minimal_plans"], [["left", "right"]])
        result = offers.describe(graph, edits, {(A, 0): 7}, menu, True)
        self.assertEqual((result["requirements"], result["blocked"]), ([[]], 1))
        self.assertEqual(result["minimal_plans"], [])

    def test_mixed_member_exit_dominates_children_and_returns(self):
        graph = {A: (B, E, C), B: (C, B, A), C: (B, D, D), D: (E, 4), E: (4,)}
        edits = {(A, 0): (B, B), (A, 1): (E, C), (A, 2): (C, B)}
        needs = {(A, 0): 5, (A, 1): 2, (A, 2): 0}
        result = offers.describe(graph, edits, needs, {(D, "mid"): 6, (E, "late"): 7}, True)
        self.assertEqual(result["walks"], 1)
        self.assertEqual(result["minimal_plans"], [["mid"]])
        self.assertEqual(result["profiles"][0]["exits"], [[A, 0], [A, 1]])
        self.assertEqual(result["profiles"][1]["requirements"], [])
        self.assertEqual(offers.describe(graph, edits, dict.fromkeys(edits, 0), {}, True)
                         ["minimal_plans"], [[]])

    def test_missing_rows_and_components_without_member(self):
        for value, message in [((C,), "missing reachable"), ((B,), "no route")]:
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, message):
                offers.describe({A: (B,), B: value}, {(A, 0): (B, B)}, {(A, 0): 1},
                                {(B, "here"): 2})

    def test_later_paths_replace_queued_requirements(self):
        # B receives a redundant path, a stricter one and an incomparable one.
        # Its own offer also makes two distinct arrivals identical.
        parents = {A: [], B: [A], C: [B], D: [B], E: [B], F: [B]}
        masks = {A: 16, B: 8, C: 3, D: 1, E: 9, F: 4}
        for order in [(C, D, E, F), (C, F, D, E), (F, E, D, C)]:
            with self.subTest(order=order):
                paths = offers.propagate(parents, order, masks)
                self.assertCountEqual(paths[B], [9, 12])
                self.assertCountEqual(paths[A], [25, 28])

    def test_uncovered_path_overrides_all_prior_alternatives(self):
        parents = {A: [], B: [A], C: [B], D: [B], E: [B]}
        for order in [(C, D, E), (E, D, C)]:
            paths = offers.propagate(parents, order, {A: 8, C: 1, D: 2})
            self.assertCountEqual(paths[B], [0])
            self.assertCountEqual(paths[A], [8])

    def test_distinct_gains_and_unbounded_bit_numbers(self):
        edits = {(A, 0): (B, B), (A, 1): (B, B)}
        menu = {(B, "work%d" % i): 1 + i for i in range(101)}
        result = offers.describe({A: (B, B), B: (4,)}, edits, {(A, 0): 6, (A, 1): 101}, menu, True)
        self.assertEqual(result["minimal_plans"], [["work100"]])
        self.assertEqual(result["walks"], 2)
        self.assertEqual(len(result["profiles"][0]["requirements"][0]), 96)

    def test_random_routes_against_one_walk_per_subset(self):
        rng = random.Random(486)
        groups = ["alpha", "beta", "gamma", "delta", "eta"]
        rows = [A, B, C, D, E, F]
        for case in range(100):
            # A separate fixed successor chain guarantees a way out of every cycle.
            graph = {row: (rng.choice(rows), rng.choice(rows), rows[i + 1] if i < 5 else 4)
                     for i, row in enumerate(rows)}
            if case % 2:
                graph[C] += (3,)
            edits = {(t, 0): (graph[t][0], rng.choice(rows)) for t in rows}
            needs = {k: rng.randrange(5) for k in edits}
            menu = {(t, g): rng.randint(1, 5) for g in groups for t in rows if rng.randrange(3) == 0}
            actual = offers.describe(graph, edits, needs, menu, True)
            altered = {t: (edits[t, 0][1],) + graph[t][1:] for t in rows}
            profiles = {tuple(k): p["requirements"] for p in actual["profiles"] for k in p["exits"]}
            passing = []
            for bits in range(1 << len(groups)):
                selected = frozenset(g for i, g in enumerate(groups) if bits & (1 << i))
                want = []
                for k, (_, root) in edits.items():
                    ok = all_stopped(altered, root, selected, needs[k], menu)
                    want.append(ok)
                    self.assertEqual(ok, all(selected.intersection(c) for c in profiles[k]))
                self.assertEqual(all(want), all(selected.intersection(c) for c in actual["requirements"]))
                if all(want):
                    passing.append(selected)
            least = {s for s in passing if not any(p < s for p in passing)}
            self.assertEqual(least, {frozenset(x) for x in actual["minimal_plans"]})

    def test_bad_tables(self):
        edits = {(A, 0): (B, B)}
        for rows in ["", f"{A}\t1\t2\n", f"{A}\t0\t1\n" * 2, f"{A}\t0\t-1\n"]:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                offers.requests(("source\texit\tneed\n" + rows).encode(), edits)
        for rows in [f"{B}\tbad name\t2\n", f"{B}\tx\t0\n", f"{C}\tx\t1\n", f"{B}\tx\t2\n" * 2]:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                offers.offers(("label\tgroup\tgain\n" + rows).encode(), {B: (4,)})

    def test_cli_checks_snapshot_and_retains_provenance(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = argparse.Namespace(index=root / "index", edits=root / "edits",
                                       needs=root / "needs", offers=root / "offers")
            pin = impact.save_index(paths.index, {A: (B,), B: (4,), C: (4,)},
                                    [dict(path="joint", sha256="1" * 64, gate_rows=3)])
            paths.edits.write_text(f"source\texit\told\tnew\n{A}\t0\t{B}\t{C}\n")
            paths.needs.write_text(f"source\texit\tneed\n{A}\t0\t3\n")
            paths.offers.write_text(f"label\tgroup\tgain\n{B}\told\t4\n{C}\tnew\t3\n")
            cmd = [sys.executable, "-B", offers.__file__, "--plans"]
            for name, path in vars(paths).items():
                cmd.extend(["--" + name, str(path)])
            cmd.extend(["--expect", pin])
            result = json.loads(subprocess.check_output(cmd))
            self.assertEqual(result["minimal_plans"], [["new"]])
            self.assertEqual(result["index_sha256"], pin)
            self.assertEqual(set(result["inputs"]), {"edits", "needs", "offers"})
            bad = subprocess.run(cmd[:-1] + ["a" * 64], capture_output=True)
            self.assertEqual(bad.returncode, 2)
            self.assertIn(b"index digest mismatch", bad.stderr)
