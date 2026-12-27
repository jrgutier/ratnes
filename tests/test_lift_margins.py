"""Synthetic arrivals with direct and conditional transfers into shared slots."""
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "liftcheck" / "batch.py"
SOURCE = """root row seed charge
0 12 0 40
1 19 0 31
1 34 1 51
"""
LAYOUT = """seed arm dest
0 0 0
0 1 1
1 0 2
"""
ROUTES = """root original_row seed arm new_index dest stage slot price fee total
0 12 0 0 0 0 first 3 40 20 60
0 12 0 1 1 1 first 3 42 20 62
1 19 0 0 0 0 first 3 31 20 51
1 19 0 1 1 1 first 3 33 20 53
1 34 1 0 2 2 second 3 51 10 61
"""


class BranchMargins(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.pending = self.folder / "work.tsv"

    def run_cost(self, source=SOURCE, layout=LAYOUT, routes=ROUTES, target=8, json_mode=True,
                 credits=(), projected=False):
        args = [sys.executable, "-B", SCRIPT, "margins", "--prefix", "2", "--scale", "10",
                "--target", str(target), "--projected-pending" if projected else "--pending", self.pending]
        for root, amount in credits:
            args.extend(("--project-credit", str(root), str(amount)))
        for key, data in (("source", source), ("layout", layout), ("routes", routes)):
            path = self.folder / (key + ".tsv")
            path.write_text(data.replace(" ", "\t"), encoding="ascii")
            args += ["--" + key, path]
        if json_mode:
            args.append("--json")
        return subprocess.run(args, capture_output=True, text=True, timeout=30)

    def test_strict_cutoff_and_shared_assignments(self):
        result = self.run_cost()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["threshold"], 61)
        self.assertEqual((report["arrivals"], report["starts"]), (3, 2))
        self.assertEqual(report["overall"], dict(visits=5, minimum_margin=-10, short_visits=3,
                                                 short_starts=1, short_destinations=2, short_slots=1))
        self.assertEqual(report["roots"]["0"]["minimum_margin"], -1)
        self.assertEqual(report["books"]["second"]["minimum_margin"], 0)
        self.assertEqual(report["inputs"]["routes"], hashlib.sha256(ROUTES.replace(" ", "\t").encode()).hexdigest())
        with self.pending.open() as f:
            rows = list(csv.DictReader(f, delimiter="\t"))
        self.assertEqual(rows, [dict(stage="first", slot="3", visits="4", short_visits="3",
                                     destinations="2", root="1", row="19", seed="0", arm="0",
                                     price="31", fee="20", deficit="10", extra_ticks="1")])
        original = self.pending.read_bytes()
        self.assertEqual(self.run_cost(target=9).returncode, 2)
        self.assertEqual(self.pending.read_bytes(), original)

    def test_one_job_per_book_and_slot_including_ties(self):
        result = self.run_cost(target=9, routes=ROUTES.replace("33 20 53", "31 20 51"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["overall"]["short_slots"], 2)
        with self.pending.open() as f:
            rows = list(csv.DictReader(f, delimiter="\t"))
        self.assertEqual([(r["stage"], r["arm"], r["extra_ticks"]) for r in rows],
                         [("first", "0", "2"), ("second", "0", "1")])
        self.pending.unlink()
        result = self.run_cost(target=7, json_mode=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("no checker verdict", result.stdout)
        self.assertEqual(len(self.pending.read_text().splitlines()), 1)

    def test_root_credits_recompute_the_worst_visit_without_changing_the_original(self):
        raw = self.run_cost(credits=[(1, 10)])
        self.assertEqual(raw.returncode, 0, raw.stderr)
        data = json.loads(raw.stdout)
        self.assertEqual(data["overall"]["short_visits"], 3)
        self.assertEqual(data["projection"]["credits"], {"1": 10})
        self.assertEqual(data["projection"]["overall"]["short_visits"], 1)
        self.assertEqual(data["projection"]["roots"]["1"]["minimum_margin"], 0)
        with self.pending.open() as f:
            row, = csv.DictReader(f, delimiter="\t")
        self.assertEqual((row["root"], row["deficit"]), ("1", "10"))
        self.assertNotIn("projected_credit", row)
        self.pending.unlink()
        result = self.run_cost(credits=[(1, 10)], projected=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), data)
        with self.pending.open() as f:
            row, = csv.DictReader(f, delimiter="\t")
        self.assertEqual((row["root"], row["deficit"], row["projected_credit"]), ("0", "1", "0"))
        self.pending.unlink()
        result = self.run_cost(credits=[(0, 1), (1, 9)], projected=True, json_mode=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Projected only", result.stdout)
        with self.pending.open() as f:
            row, = csv.DictReader(f, delimiter="\t")
        self.assertEqual((row["root"], row["deficit"], row["projected_credit"]), ("1", "1", "9"))
        self.assertEqual(row["price"], "31")

    def test_credit_estimates_cannot_override_validation(self):
        for credits in ([], [(2, 10)], [(0, -1)], [(0, 1), ("00", 1)], [("?", 1)], [(0, "1.5")]):
            with self.subTest(credits=credits):
                self.reject(dict(credits=credits, projected=True))
        self.reject(dict(credits=[(0, 500)], routes=ROUTES.replace("40 20 60", "40 20 59")))

    def test_refuse_missing_or_duplicated_branches_and_visits(self):
        for options in [
            dict(layout=LAYOUT.replace("0 1 1\n", "")),
            dict(layout=LAYOUT + "0 1 1\n"),
            dict(layout=LAYOUT.replace("0 1 1", "0 2 1")),
            dict(layout=LAYOUT + "2 0 3\n"),
            dict(source=SOURCE + "2 0 0 1\n"),
            dict(routes=ROUTES.replace("0 12 0 1 1 1 first 3 42 20 62\n", "")),
            dict(routes=ROUTES + "0 12 0 0 2 0 first 3 40 20 60\n"),
            dict(routes=ROUTES.replace("1 34 1 0 2", "1 34 1 0 0")),
            dict(routes=ROUTES.replace("1 34 1 0 2", "1 34 1 0 3")),
            dict(source=SOURCE.splitlines()[0], layout=LAYOUT.splitlines()[0], routes=ROUTES.splitlines()[0]),
        ]:
            with self.subTest(options=options):
                self.reject(options)

    def test_refuse_inconsistent_routing_and_cost(self):
        for old, new in [
            ("0 12 0 0 0", "0 12 1 0 0"),
            ("0 12 0 0 0 0", "0 12 0 0 0 1"),
            ("first 3 40", "first 9 40"),
            ("first 3 40", "other 3 40"),
            ("40 20 60", "40 21 61"),
            ("31 20 51", "31 20 52"),
            ("33 20 53", "30 20 50"),
            ("51 10 61", "52 10 62"),
            ("51 10 61", "51 -1 50"),
        ]:
            with self.subTest(change=new):
                self.reject(dict(routes=ROUTES.replace(old, new)))
        self.reject(dict(target=2))

    def reject(self, options):
        result = self.run_cost(**options)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("batch:", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(self.pending.exists())


if __name__ == "__main__":
    unittest.main()
