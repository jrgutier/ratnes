"""Distributed continuation jobs use synthetic catalogues and an untrusted stub writer."""
import csv
import hashlib
import itertools
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

TOOLS = Path(__file__).resolve().parents[1] / "tools" / "liftcheck"
sys.path.insert(0, str(TOOLS.parent))
from liftcheck import batch, frontier, scheduling  # noqa: E402
sys.path.pop(0)

SCRIPT = TOOLS / "batch.py"


def word(n):
    return struct.pack("<I", n)


def blob(data):
    return word(len(data)) + data


def example_seeds(ids):
    head = b"BSD1" + word(248) + blob(b"literal header")
    head += (blob(word(2)) + blob(b"A") + blob(b"BC")) * 3 + word(1) + bytes(8192)
    cells = [bytes([i]) * 248 + word(1) + bytes([i + 1]) * 36 + word(1) + bytes([i + 2]) * 49 for i in ids]
    return head + word(len(ids)) + b"".join(cells)


def masked_starts(rows):
    head = b"BSD1" + word(248) + blob(b"header") + blob(word(0)) * 3 + word(0)
    cells = []
    for i, row in enumerate(rows):
        masks = b"".join(word(c) + m.to_bytes(32, "little") for c, m in row)
        cells.append(word(i) + bytes(244) + word(len(row)) + masks + word(0))
    return head + word(len(cells)) + b"".join(cells)


class ContinuationPlan(unittest.TestCase):
    def test_sum_limits_keep_complementary_ranges_apart(self):
        # Each pair can be safe separately while their Cartesian product is too wide.
        rows = [(192, 192, 223, 223), (40, 254, 2, 89), (254, 2, 89, 90),
                (192, 192, 40, 254), (192, 40, 254, 2)]
        raw = masked_starts([[(i, 1 | (1 << n)) for i, n in enumerate(row)] for row in rows])
        cat = frontier.Catalogue(raw)
        rules = [(0, 2, 415), (1, 3, 415)]
        pending = {i: 2 for i in reversed(range(5))}
        jobs = list(frontier.partition(pending, 16, None, False, cat, rules))
        self.assertEqual(jobs, [[0], [1, 2], [3], [4]])
        self.assertEqual(list(frontier.partition(pending, 1, None, False, cat, rules)),
                         [[0], [1], [2], [3], [4]])
        pending[2] = 3
        self.assertIn([2, 1], frontier.compatible_batches([2, 1], cat, rules))
        self.assertEqual(len(list(frontier.partition(pending, 16, None, True, cat, rules))), 5)

    def test_interval_groups_match_exhaustive_minimum(self):
        # Enumerate all multisets of three legal intervals over four possible points.
        pairs = [(i, j) for i in range(4) for j in range(4 - i)]
        for triple in itertools.combinations_with_replacement(pairs, 3):
            witness = next(n for n in range(1, 4) for points in itertools.combinations(range(4), n)
                           if all(any(i <= p <= 3-j for p in points) for i, j in triple))
            parts = frontier.separate(range(3), triple, 0, 1, 3)
            self.assertEqual(len(parts), witness)
            self.assertEqual(sorted(itertools.chain.from_iterable(parts)), [0, 1, 2])
            for part in parts:
                self.assertLessEqual(sum(max(triple[i][k] for i in part) for k in range(2)), 3)

    def test_over_budget_and_absent_masks_keep_all_starts(self):
        cat = frontier.Catalogue(masked_starts([[(0, 2)], [(0, 4)], [(0, 3)], [(0, 2), (1, 2)], []]))
        rules = [(0, 1, 255)]
        self.assertEqual(frontier.compatible_batches(range(5), cat, rules), [[0, 2], [1], [3], [4]])
        for row in [[(0, 1), (0, 1)], [(2048, 1)], [(2, 0)]]:
            bad = frontier.Catalogue(masked_starts([row]))
            with self.assertRaisesRegex(ValueError, "unary mask"):
                frontier.compatible_batches([0], bad, rules)
        for bad in [None, [1], [[1, 0]], [[1, 1, 1]], [[1, 2, True]], [[1, 2, -1]],
                    [[0, 2048, 0]], [[-1, 0, 255]], [[0, 1, 511]]]:
            with self.assertRaises(ValueError):
                list(frontier.partition({}, 2, None, limits=bad))

    def test_assignments_balance_work_with_exact_speed_and_memory_limits(self):
        with tempfile.TemporaryDirectory() as d:
            weights = Path(d) / "costs"
            workers = Path(d) / "workers"
            weights.write_text("0 9 1\n1 1 4\n2 3 1\n3 5 1\n4 1 4\n5 3 1\n")
            workers.write_text("1 4\n2 2\n")
            # The slow host is the only one that can fit jobs 1 and 4.
            groups = scheduling.assign(range(6), 2, weights, workers)
            self.assertEqual(groups, [[1, 4, 3], [0, 2, 5]])
            self.assertEqual(scheduling.assign(range(6), 2), [[0, 2, 4], [1, 3, 5]])
            workers.write_text("1000000000000000000001 4\n1000000000000000000002 4\n")
            self.assertEqual(scheduling.assign(range(6), 2, weights, workers)[1][0], 0)

    def test_catalogue_is_literal_and_bounded(self):
        raw = example_seeds([0, 1, 2])
        data = frontier.Catalogue(raw)
        self.assertEqual(data.subset([0, 1, 2]), raw)
        self.assertEqual(data.subset([2, 0]), example_seeds([2, 0]))
        for ids in ([], [-1], [0, 0], [3]):
            with self.assertRaises(ValueError):
                data.subset(ids)
        for bad in (raw[1:], raw[:7], raw[:-1], raw + b"x", raw[:8] + word(2**32 - 1), example_seeds([])):
            with self.assertRaises(ValueError):
                frontier.Catalogue(bad)

    def test_every_arrival_must_have_the_same_slot(self):
        original = {(0, 8): (0, 40, {}), (1, 8): (0, 11, {})}
        menu = {(0, 8): (0, 40, {"one": 2, "two": 1}), (1, 8): (0, 11, {"one": 9, "two": 1})}
        visits, allowed = frontier.reconcile(original, menu, 1)
        self.assertEqual(allowed[0], {("two", 1)})
        # A threshold of 41 needs 30 more units on the expensive visit.
        self.assertEqual(frontier.schedule(visits, allowed, {"one": 60, "two": 30}, 41, 10),
                         ({0: ["two", 1, 30]}, {}))
        self.assertEqual(frontier.schedule(visits, allowed, {"one": 60, "two": 29}, 41, 10),
                         ({}, {0: 2}))
        self.assertEqual(frontier.schedule(visits, allowed, {}, 42, 10), ({}, {0: 3}))
        self.assertEqual(frontier.schedule(visits, allowed, {}, 10, 10), ({}, {0: 1}))

    def test_missing_extra_repriced_and_wrong_seed(self):
        source = {(0, 5): (0, 10, {}), (1, 3): (1, 20, {})}
        for menu in ({(0, 5): source[0, 5]}, {**source, (1, 3): (1, 21, {})},
                     {**source, (2, 7): (0, 12, {})}, {**source, (0, 5): (1, 10, {})}):
            with self.assertRaises(ValueError):
                frontier.reconcile(source, menu, 2)
        with self.assertRaises(ValueError):
            frontier.reconcile(source, source, 3)
        with self.assertRaises(ValueError):
            frontier.arrivals(b"root\trow\tseed\tcharge\n0\t2\t1\t5\n0\t2\t1\t5\n")
        for choices in (["a=1", "a=3"], ["book=+4"], ["bad"], ["name=-1"], ["/path=7"]):
            with self.assertRaises(ValueError):
                frontier.assignments(choices)

    def test_groups_cover_exactly_pending_seeds(self):
        pending = {7: 4, 5: 3, 1: 4, 2: 7}
        self.assertEqual(list(frontier.partition(pending, 3, None)), [[2, 1, 7], [5]])
        header = b"seed\tgroup\n"
        valid = header + b"5\t2\n2\t1\n1\t2\n7\t1\n"
        self.assertEqual(list(frontier.partition(pending, 8, valid)), [[2, 7], [1, 5]])
        self.assertEqual(list(frontier.partition(pending, 8, valid, uniform=True)), [[2], [7], [1], [5]])
        for bad in (valid + b"7\t1\n", valid + b"9\t3\n", header, valid[:-4]):
            with self.assertRaises(ValueError):
                list(frontier.partition(pending, 8, bad))

    def test_import_rejects_ambiguous_transfers_and_projected_rows(self):
        source = b"root\trow\tseed\tcharge\n0\t4\t0\t9\n1\t5\t0\t10\n"
        header = b"root\trow\tseed\tprice\tslot\tpaid\n"
        row = b"0\t4\t0\t9\t2\t39\n"
        for rows in (b"", row + row, row.replace(b"\t4", b"\t3"), row.replace(b"\t9", b"\t8"),
                     row.replace(b"39", b"8"), row + b"1\t5\t0\t10\t2\t41\n"):
            with self.assertRaises(ValueError):
                frontier.extend_menu(source, None, None, [("part", header + rows)], [])
        conditional = header.rstrip() + b"\tarm\n" + row.rstrip() + b"\tlow\n"
        for offers in [[("part", conditional)], [("part", header + row)] * 2, [("x=1", header + row)]]:
            with self.assertRaises(ValueError):
                frontier.extend_menu(source, None, None, offers, [])
        # Disagreeing slots at different visits do not make this start reusable.
        menu, rates = frontier.extend_menu(source, None, None,
                                           [("part", header + row + b"1\t5\t0\t10\t4\t40\n")], [])
        self.assertEqual(rates, ["part=30"])
        _, common = frontier.reconcile(frontier.arrivals(source), frontier.arrivals(menu, menu=True), 1)
        self.assertEqual(common, {0: set()})


WRITER = """#!{python}
import os, sys, time
from pathlib import Path
config, image, dest = map(Path, sys.argv[1:])
mode = config.read_text()
assert image.read_bytes() == b'local image'
assert Path(os.environ['BWSEED']).read_bytes() == Path('sample.seed').read_bytes()
assert os.environ['RS6_ORDER'] == Path('depths').read_text().strip()
assert os.environ['RS6_DEPTH'] == Path('span').read_text().strip()
print('synthetic', mode, flush=True)
Path(os.environ['BWPROGRESS']).write_text('progress ' + mode)
if mode == 'fail': sys.exit(8)
if mode == 'sleep': time.sleep(30)
if mode == 'empty': sys.exit(0)
if mode == 'alter': Path('sample.ids').write_text('0')
if mode == 'rewrite': config.write_text('ok')
if mode == 'image': image.write_bytes(b'changed')
dest.write_bytes(b'RLTJ' + Path('sample.seed').read_bytes())
if mode in ('frames', 'alternate'):
    dest.with_name('candidate-frames.rltj').write_bytes(b'RLTJ' + mode.encode())
if mode == 'bad-frames': Path('candidate-frames.rltj').write_bytes(b'RLTJ')
if mode == 'link-frames': Path('candidate-frames.rltj').symlink_to(dest)
"""


class ContinuationQueue(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.queue = self.root / "q"
        self.image = self.root / "local image"
        self.image.write_bytes(b"local image")
        (self.root / "primary").write_bytes(b"primary identity")
        (self.root / "source").write_text("root\trow\tseed\tcharge\n0\t3\t0\t21\n0\t7\t1\t9\n1\t3\t0\t20\n2\t8\t2\t10\n")
        (self.root / "menu").write_text("seed\troot\trow\tcharge\tchoices\n1\t0\t7\t9\told=2\n"
                                        "0\t0\t3\t21\told=0\n0\t1\t3\t20\told=0\n2\t2\t8\t10\t\n")
        (self.root / "catalogue").write_bytes(example_seeds([0, 1, 2]))
        self.config = self.root / "config"
        self.config.write_text("ok")
        self.writer = self.root / "stub writer"
        self.writer.write_text(WRITER.format(python=sys.executable))
        self.writer.chmod(0o700)
        self.settings = ["--image", self.image, "--primary", "primary", "--source", "source",
                         "--coverage", "menu", "--seeds", "catalogue", "--credit", "old=21",
                         "--prefix", "2", "--scale", "10", "--target", "6", "--size", "1"]
        self.invoke("plan", self.queue, *self.settings)
        self.plan = (self.queue / "plan.json").read_bytes()
        self.campaign = hashlib.sha256(self.plan).hexdigest()
        self.worker = ["--image", self.image, "--writer", self.writer, "--config", self.config,
                       "--expect", self.campaign]

    def command(self, *args):
        return [sys.executable, "-B", SCRIPT, *map(str, args)]

    def invoke(self, *args, code=0):
        proc = subprocess.run(self.command(*args), cwd=self.root, capture_output=True, text=True, timeout=20)
        self.assertEqual(proc.returncode, code, (proc.stdout, proc.stderr))
        return proc.stdout

    def pool_spec(self, *, other_mask=4, other_relation=1):
        # Both catalogues name the same matrix with different indices. The
        # second also contains an unrelated, unselected start.
        def catalogue(order, relation, mask, extra=False):
            header = b"BSD1" + word(248) + blob(b"same") + blob(word(0)) * 3
            tables = b"".join(bytes([i]) * 8192 for i in order)
            unary = word(1) + word(0x123) + mask.to_bytes(32, "little") if mask else word(0)
            pair = word(1) + b"P" * 45 + word(relation)
            unused = (b"U" * 248 + word(0) * 2) if extra else b""
            return header + word(len(order)) + tables + word(1 + int(extra)) + unused + b"H" * 248 + unary + pair

        (self.root / "left").write_bytes(catalogue([7, 8], 0, 2))
        (self.root / "right").write_bytes(catalogue([8, 7], other_relation, other_mask, True))
        header = "root\trow\tseed\tcharge\n"
        (self.root / "early").write_text(header + "0\t3\t0\t20\n1\t2\t0\t33\n")
        (self.root / "late").write_text(header + "0\t3\t1\t19\n")
        return ["--input", "one", "primary", "left", "early", "4",
                "--input", "two", "primary", "right", "late", "6", "--scale", "10", "--image", self.image]

    def test_sum_limit_pins_plan_after_reuse_and_survives_split(self):
        inputs = masked_starts([[], [(1, 4), (2, 8)], [(1, 8), (2, 4)]])
        (self.root / "catalogue").write_bytes(inputs)
        options = [*self.settings, "--size", "4", "--sum-limit", "0x1", "2"]
        self.invoke("plan", "wide", *options, 6)
        self.invoke("plan", "narrow", *options, 5)
        raw = (self.root / "wide" / "plan.json").read_bytes()
        pin = hashlib.sha256(raw).hexdigest()
        data = json.loads(raw)
        self.assertEqual(data["settings"]["sum_limits"], [[1, 2, 6]])
        self.assertEqual(data["plan"]["reuse"], {"0": ["old", 0, 21]})
        self.assertEqual([s["ids"] for s in data["plan"]["shards"]], [[1, 2]])
        self.assertEqual((self.root / "wide" / "source.seed").read_bytes(), inputs)
        self.invoke("split", "wide", "two", "--pending", "--size", 1, "--expect", pin)
        split = json.loads((self.root / "two" / "plan.json").read_bytes())
        self.assertEqual(split["settings"]["sum_limits"], [[1, 2, 6]])
        small = json.loads((self.root / "narrow" / "plan.json").read_bytes())
        self.assertEqual(small["plan"], split["plan"])
        self.assertEqual([s["ids"] for s in small["plan"]["shards"]], [[1], [2]])
        self.invoke("status", "narrow", "--expect", pin, code=2)
        self.invoke("plan", "invalid", *options, 511, code=2)
        self.assertFalse((self.root / "invalid").exists())

    def test_pool_limits_use_effective_masks_after_merging(self):
        spec = self.pool_spec()
        limits = ["--sum-limit", "0x123", 0, 256, "--sum-limit", 1, 2, 510]
        self.invoke("pool", "separate", *spec, *limits)
        self.invoke("pool", "merged", *spec, *limits, "--merge-cell", "0x123")
        for name, count in (("separate", 2), ("merged", 1)):
            data = json.loads((self.root / name / "plan.json").read_bytes())
            self.assertEqual(data["settings"]["sum_limits"], [[0x123, 0, 256], [1, 2, 510]])
            self.assertEqual(len(data["plan"]["shards"]), count)
            self.assertEqual(sum(s["visits"] for s in data["plan"]["shards"]), 3)

    def test_pool_jobs_restore_each_original_price_and_identifier(self):
        q = self.root / "joined"
        self.invoke("pool", q, *self.pool_spec(), "--widen", "0x123")
        plan = json.loads((q / "plan.json").read_bytes())
        self.assertEqual(plan["plan"]["visits"], {"0": [[0, 3, 40], [1, 2, 53], [2, 3, 19]]})
        self.assertEqual(plan["plan"]["shards"], [{"ids": [0], "depths": [4], "visits": 3}])
        c = frontier.Catalogue((q / "source.seed").read_bytes())
        self.assertEqual(bytes(c.relations), b"\x07" * 8192)
        self.assertEqual(bytes(c.cells[0][248:288]), word(1) + word(0x123) + (6).to_bytes(32, "little"))
        self.assertEqual(bytes(c.cells[0][-49:]), b"P" * 45 + word(0))
        pin = hashlib.sha256((q / "plan.json").read_bytes()).hexdigest()
        self.invoke("export", q, "sent", "--expect", pin)
        self.invoke("work", "sent", *self.worker[:-1], pin)
        self.invoke("merge", q, "sent", "--expect", pin, "--source-expect", pin)
        self.invoke("collect", q, "all.tsv", "--expect", pin)
        with (self.root / "all.tsv").open() as f:
            rows = list(csv.DictReader(f, delimiter="\t"))
        fields = "origin root row seed charge".split()
        self.assertEqual([" ".join(r[k] for k in fields) for r in rows],
                         ["one 0 3 0 20", "one 1 2 0 33", "two 0 3 1 19"])
        self.assertEqual({(r["pool_seed"], r["slot"], r["planned_fee"]) for r in rows}, {("0", "0", "50")})
        self.assertEqual(len({r["book_sha256"] for r in rows}), 1)

    def test_pool_matches_relation_contents_and_keeps_unselected_masks(self):
        def count(tag, flags, **changes):
            self.invoke("pool", tag, *self.pool_spec(**changes), *flags)
            return len(frontier.Catalogue((self.root / tag / "source.seed").read_bytes()).cells)

        self.assertEqual(count("exact", [], other_mask=2), 1)
        self.assertEqual(count("different", []), 2)
        self.assertEqual(count("untouched", ["--widen", 292]), 2)
        self.assertEqual(count("pairs", ["--widen", 291], other_relation=0), 2)
        self.assertEqual(count("missing", ["--widen", 291], other_mask=0), 1)
        c = frontier.Catalogue((self.root / "missing" / "source.seed").read_bytes())
        self.assertEqual(bytes(c.cells[0][248:252]), word(0))

    def test_merge_one_cell_at_a_time_preserves_a_missing_corner(self):
        # Four starts make one complete rectangle. A fifth adds just one
        # point, so uniting both columns at once would invent a sixth.
        points = [(1, 4), (2, 4), (1, 8), (2, 8), (1, 16)]
        raw = b"BSD1" + word(248) + blob(b"x") + blob(word(0)) * 3 + word(0) + word(len(points))
        for x, y in points:
            raw += bytes(248) + word(2) + word(7) + x.to_bytes(32, "little")
            raw += word(8) + y.to_bytes(32, "little") + word(0)
        (self.root / "seeds").write_bytes(raw)
        visits = "".join(f"0\t{i}\t{i}\t{9 + i}\n" for i in range(len(points)))
        (self.root / "visits").write_text("root\trow\tseed\tcharge\n" + visits)
        spec = ["--input", "src", "primary", "seeds", "visits", "4", "--image", self.image, "--scale", 10]
        self.invoke("pool", "exact", *spec, "--merge-cell", 7, "--merge-cell", "0x8")
        path = self.root / "exact"
        plan = json.loads((path / "plan.json").read_bytes())
        self.assertEqual(plan["settings"]["pool"]["counts"], [3, 2])
        self.assertEqual(plan["settings"]["pool"]["merge_cells"], [7, 8])
        self.assertEqual(plan["plan"]["visits"]["0"], [[0, i, i + 9] for i in range(4)])
        self.assertEqual(plan["plan"]["visits"]["1"], [[0, 4, 13]])
        data = frontier.Catalogue((path / "source.seed").read_bytes())
        masks = [[int.from_bytes(v, "little") for _, v in struct.iter_unpack("<I32s", entry[252:-4])]
                 for entry in data.cells]
        self.assertEqual(masks, [[3, 12], [1, 16]])
        self.invoke("pool", "broad", *spec, "--widen", 7, "--widen", 8)
        self.assertEqual(len(frontier.Catalogue((self.root / "broad/source.seed").read_bytes()).cells), 1)

    def test_merge_with_pairs_and_invalid_options(self):
        spec = self.pool_spec(other_relation=0)
        self.invoke("pool", "apart", *spec, "--merge-cell", 1, "--merge-cell", 291)
        self.assertEqual(len(frontier.Catalogue((self.root / "apart/source.seed").read_bytes()).cells), 2)
        for flags in (["--widen", 1], ["--merge-cell", 291], ["--merge-cell", 2048]):
            self.invoke("pool", "bad", *spec, "--merge-cell", "0x123", *flags, code=2)
            self.assertFalse((self.root / "bad").exists())

    def test_merge_scan_hashes_unused_starts_and_checks_the_whole_file(self):
        spec = self.pool_spec() + ["--merge-cell", "0x123"]
        self.invoke("pool", "grouped", *spec)
        pin = (self.root / "grouped/plan.json").read_bytes()
        right = self.root / "right"
        raw = right.read_bytes()
        meta = json.loads(pin)["settings"]["pool"]["inputs"]
        self.assertEqual(meta["two"]["seeds"], hashlib.sha256(raw).hexdigest())
        # Unselected starts still belong to the named input.
        right.write_bytes(raw.replace(b"U" * 248, b"D" * 248))
        self.invoke("pool", "changed", *spec)
        self.assertNotEqual((self.root / "changed/plan.json").read_bytes(), pin)
        self.assertEqual((self.root / "changed/source.seed").read_bytes(),
                         (self.root / "grouped/source.seed").read_bytes())
        for data in (raw[:-1], raw + b"x", raw[:8] + word(0xffffffff), bytes(8)):
            right.write_bytes(data)
            self.invoke("pool", "bad", *spec, code=2)
            self.assertFalse((self.root / "bad").exists())

    def test_pool_rejects_different_tables_bad_selections_and_alias_mutation(self):
        spec = self.pool_spec()
        for flags in (["--widen", 2048], ["--widen", 291, "--widen", "0x123"],
                      ["--min-depth", 8], ["--min-depth", 0], ["--input", *spec[1:6]]):
            self.invoke("pool", "bad", *spec, *flags, code=2)
        p = self.root / "right"
        p.write_bytes(p.read_bytes().replace(b"same", b"diff"))
        self.invoke("pool", "bad", *spec, code=2)
        self.invoke("pool", "bad", *self.pool_spec(other_relation=2), code=2)
        self.pool_spec()
        visits = self.root / "late"
        visits.write_text(visits.read_text().replace("1\t19", "2\t19"))
        self.invoke("pool", "bad", *spec, code=2)
        self.assertFalse((self.root / "bad").exists())
        self.invoke("pool", "good", *self.pool_spec(), "--min-depth", 6)
        q = self.root / "good"
        doc = json.loads((q / "plan.json").read_bytes())
        self.assertEqual(doc["plan"]["shards"][0]["depths"], [6, 6])
        path = q / "source.tsv"
        path.write_bytes(path.read_bytes().replace(b"two", b"one"))
        self.invoke("status", q, code=2)

    def test_frame_books_travel_with_their_assignments(self):
        q = self.root / "frames"
        self.invoke("plan", q, *self.settings, "--with-frames")
        pin = hashlib.sha256((q / "plan.json").read_bytes()).hexdigest()
        self.assertNotEqual(pin, self.campaign)
        self.config.write_text("frames")
        self.invoke("work", q, *self.worker[:-1], pin, "--limit", 2)
        self.invoke("export", q, "copied", "--job", 1, "--job", 0, "--expect", pin)
        self.invoke("merge", self.queue, "copied", code=2)
        self.invoke("plan", "received", *self.settings, "--with-frames")
        self.invoke("merge", "received", "copied", "--source-expect", pin, "--expect", pin)
        self.invoke("collect", "received", "transfer")
        with (self.root / "transfer").open() as f:
            rows = list(csv.DictReader(f, delimiter="\t"))
        sha = hashlib.sha256(b"RLTJframes").hexdigest()
        self.assertEqual([r["frames_sha256"] for r in rows], ["", "", sha, sha])
        result = self.root / "received/results/1"
        self.assertEqual((result / "candidate-frames.rltj").read_bytes(), b"RLTJframes")
        (result / "candidate-frames.rltj").write_bytes(b"RLTJchanged")
        self.invoke("collect", "received", "tampered", code=2)
        self.assertFalse((self.root / "tampered").exists())

    def test_frame_book_is_required_only_when_planned(self):
        self.config.write_text("frames")
        self.invoke("work", self.queue, *self.worker)
        name = "candidate-frames.rltj"
        self.assertFalse((self.queue / "results/0" / name).exists())
        pool = self.pool_spec()
        self.invoke("pool", "both", *pool, "--with-frames")
        for mode in ("ok", "bad-frames", "link-frames"):
            self.config.write_text(mode)
            self.invoke("work", "both", *self.worker[:-2], "--job", 0, code=2)
            self.assertFalse((self.root / "both/results/0").exists())
        self.invoke("export", "both", "other")
        for q, mode in (("both", "frames"), ("other", "alternate")):
            self.config.write_text(mode)
            self.invoke("work", q, *self.worker[:-2], "--job", 0)
        self.invoke("merge", "both", "other", code=2)
        self.invoke("collect", "both", "pooled")
        with (self.root / "pooled").open() as f:
            rows = list(csv.DictReader(f, delimiter="\t"))
        self.assertEqual({r["origin"] for r in rows}, {"one", "two"})
        self.assertEqual({r["frames_sha256"] for r in rows}, {hashlib.sha256(b"RLTJframes").hexdigest()})

    def test_portable_queue_deterministic_plan_and_merge(self):
        other = self.root / "remote"
        self.invoke("plan", other, *self.settings)
        self.assertEqual(self.plan, (other / "plan.json").read_bytes())
        self.assertNotIn(b"local image", self.plan)
        self.assertEqual({p.name for p in other.iterdir() if p.is_file()},
                         {"source.tsv", "coverage.tsv", "plan.json", "source.seed"})
        report = json.loads(self.invoke("status", other, "--json", code=1))
        self.assertEqual((report["starts"], report["visits"], report["pending_starts"]), (3, 4, 2))
        self.invoke("work", other, *self.worker, "--job", "1")
        self.invoke("work", self.queue, *self.worker)
        self.invoke("collect", self.queue, "partial", code=1)
        self.assertFalse((self.root / "partial").exists())
        results = self.queue / "results"
        shutil.copytree(other / "results/1", results / "1")
        (results / "._0").write_bytes(b"metadata")
        (results / ".DS_Store").write_bytes(b"metadata")
        report = json.loads(self.invoke("status", self.queue, "--json"))
        self.assertEqual(report["pending_visits"], 0)
        self.assertEqual((results / "0/sample.seed").read_bytes(), example_seeds([1]))
        self.assertEqual((results / "0/depths").read_text(), "3\n")
        self.invoke("collect", self.queue, "out.tsv", "--expect", self.campaign)
        with (self.root / "out.tsv").open() as f:
            rows = list(csv.DictReader(f, delimiter="\t"))
        self.assertEqual([(r["seed"], r["kind"], r["planned_fee"]) for r in rows],
                         [("0", "reuse", "21"), ("0", "reuse", "21"),
                          ("1", "candidate", "40"), ("2", "candidate", "40")])
        self.invoke("collect", self.queue, "out.tsv", code=2)

    def test_rejects_bad_input_and_changed_campaign(self):
        self.invoke("plan", "other", *self.settings, "--target", "20", code=2)
        self.assertFalse((self.root / "other").exists())
        self.invoke("status", self.queue, "--expect", "0" * 64, code=2)
        self.invoke("work", self.queue, *self.worker, "--job", "-1", code=2)
        self.image.write_bytes(b"different image")
        self.invoke("work", self.queue, *self.worker, code=2)
        self.assertFalse(any((self.queue / "results").iterdir()))
        source = self.queue / "coverage.tsv"
        source.write_bytes(source.read_bytes().replace(b"old=0", b"old=2"))
        self.invoke("status", self.queue, code=2)

    def test_replan_from_previous_assignment_and_partial_offers(self):
        previous = ("seed\troot\trow\tprice\tstage\tslot\tfee\tpayment\n"
                    "0\t0\t3\t21\told\t0\t21\t42\n0\t1\t3\t20\told\t0\t21\t41\n"
                    "1\t0\t7\t9\told\t2\t21\t30\n2\t2\t8\t10\told\t3\t21\t31\n")
        path = self.root / "previous"
        offer = self.root / "new"
        offer.write_text("root\trow\tseed\tprice\tslot\tpaid\n0\t7\t1\t9\t7\t41\n0\t3\t0\t21\t6\t53\n")
        args = ["--image", self.image, "--primary", "primary", "--source", "source", "--seeds", "catalogue",
                "--prefix", 2, "--scale", 10, "--target", 6]
        for bad in (previous.replace("21\t41", "21\t40"), previous.rsplit("\n", 2)[0] + "\n"):
            path.write_text(bad)
            self.invoke("plan", "bad", *args, "--previous", path, code=2)
            self.assertFalse((self.root / "bad").exists())
        path.write_text(previous)
        self.invoke("plan", "next", *args, "--previous", path, "--offer", "longer", offer)
        new = self.root / "next"
        snap = json.loads((new / "plan.json").read_bytes())
        self.assertEqual(snap["plan"]["reuse"], {"0": ["old", 0, 21], "1": ["longer", 7, 32]})
        self.assertEqual(snap["settings"]["offers"], {"longer": hashlib.sha256(offer.read_bytes()).hexdigest()})
        self.assertEqual(snap["settings"]["previous"], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(snap["plan"]["shards"], [{"depths": [3], "ids": [2], "visits": 1}])
        self.invoke("plan", "alone", *args, "--offer", "longer", offer)
        result = json.loads(self.invoke("status", "alone", "--json", code=1))
        self.assertEqual(result["reused"], 1)
        self.invoke("plan", "same", *self.settings, "--offer", "old", offer, code=2)
        self.invoke("plan", "neither", *args, code=2)
        self.invoke("export", new, "new-copy")
        offer.unlink()
        path.unlink()
        self.assertEqual(self.invoke("status", "new-copy", code=1), self.invoke("status", new, code=1))

    def test_export_keeps_only_snapshot_and_selected_results(self):
        (self.queue / "extra").write_bytes(b"private data")
        (self.queue / "running/1").mkdir()
        self.invoke("work", self.queue, *self.worker)
        (self.queue / "results/0/other").write_bytes(b"not a declared product")
        fresh = self.root / "offline"
        self.invoke("export", self.queue, fresh, "--expect", self.campaign)
        self.assertEqual({p.name for p in fresh.iterdir()},
                         {"source.tsv", "coverage.tsv", "source.seed", "plan.json", "running", "results", "failures"})
        self.assertFalse(any((fresh / "results").iterdir()))
        self.assertFalse(any((fresh / "running").iterdir()))
        self.invoke("export", self.queue, fresh, code=2)
        self.invoke("export", self.queue, "partial", "--job", 1, code=2)
        self.assertFalse((self.root / "partial").exists())
        self.invoke("export", self.queue, "selected", "--job", 0)
        self.assertFalse((self.root / "selected/results/0/other").exists())
        self.invoke("work", fresh, *self.worker, "--job", 1)
        self.invoke("merge", fresh, "selected", "--source-expect", self.campaign)
        self.invoke("status", fresh)

    def test_longer_horizon_requires_a_capable_writer(self):
        # For the cheapest visit, 9 + (8 + 1) * 10 >= 91. Seven steps would fall short.
        args = [*self.settings, "--target", "11"]
        self.invoke("plan", "q8", *args, code=2)
        self.invoke("plan", "q8", *args, "--max-depth", 10, code=2)
        self.invoke("plan", "q8", *args, "--max-depth", 8)
        plan = json.loads((self.root / "q8/plan.json").read_text())
        self.assertEqual(plan["plan"]["shards"][0]["depths"], [8])
        self.invoke("plan", "q7", *self.settings, "--max-depth", 7)
        self.assertEqual((self.root / "q7/plan.json").read_bytes(), self.plan)

    def test_uniform_jobs_support_longer_countdowns(self):
        # The three minimum charges 20, 9, 10 need 10, 11, 11 steps for a cutoff of 121.
        args = [*self.settings, "--target", 14, "--size", 8, "--uniform-depth"]
        self.invoke("plan", "long", *args, "--max-depth", 10, code=2)
        self.invoke("plan", "long", *args, "--max-depth", 11)
        root = self.root / "long"
        raw = (root / "plan.json").read_bytes()
        shards = json.loads(raw)["plan"]["shards"]
        self.assertEqual([(s["ids"], s["depths"]) for s in shards], [([1, 2], [11, 11]), ([0], [10])])
        self.writer.write_text("""#!{python}
import os, sys
from pathlib import Path
assert 'RS6_ORDER' not in os.environ
d = os.environ['RS6_DEPTH']
assert d in ('10', '11')
assert Path('span').read_text().strip() == d
ids = Path('sample.ids').read_text().splitlines()
assert Path('depths').read_text().splitlines() == [d] * len(ids)
Path(sys.argv[3]).write_bytes(b'RLTJ' + d.encode())
""".format(python=sys.executable))
        worker = self.worker[:-1] + [hashlib.sha256(raw).hexdigest()]
        self.invoke("work", root, *worker, "--limit", 2)
        self.invoke("collect", root, "long.tsv")
        with (self.root / "long.tsv").open() as f:
            rows = list(csv.DictReader(f, delimiter="\t"))
        self.assertEqual([int(r["planned_fee"]) for r in rows], [110, 110, 120, 120])
        self.assertTrue(all(int(r["planned_fee"]) + int(r["charge"]) >= 121 for r in rows))

    def test_fresh_jobs_go_before_retries_and_respect_limit(self):
        self.invoke("work", self.queue, *self.worker, "--limit", 0, code=2)
        self.invoke("work", self.queue, *self.worker, "--limit", 2, "--job", 1, code=2)
        self.invoke("export", self.queue, "other")
        self.invoke("work", "other", *self.worker, "--limit", 2)
        self.invoke("status", "other")
        self.config.write_text("rewrite")
        self.invoke("work", self.queue, *self.worker, code=2)
        self.invoke("work", self.queue, *self.worker)
        self.assertIn("No unclaimed job", self.invoke("work", self.queue, *self.worker))
        states = json.loads(self.invoke("status", self.queue, "--json", code=1))
        self.assertEqual([a["state"] for a in states["assignments"]], ["failed", "candidate"])
        self.invoke("work", self.queue, *self.worker, "--job", 0)
        self.invoke("status", self.queue)

    def test_shards_stay_fixed_on_independent_queues_and_merge(self):
        self.invoke("export", self.queue, "remote")
        (self.root / "costs").write_text("0 7 1\n1 4 3\n")
        (self.root / "hosts").write_text("1 3\n2 1\n")
        options = ["--weights", "costs", "--workers", "hosts"]
        cmd = ["--shards", 2, "--expect", self.campaign, *options]
        info = json.loads(self.invoke("schedule", self.queue, *cmd))
        self.assertEqual(info["assignments"], [[1], [0]])
        self.assertEqual(info["campaign"], self.campaign)
        self.assertEqual(len(info["schedule"]), 64)
        run = [*self.worker, *options, "--expect-schedule", info["schedule"], "--limit", 5, "--shard"]
        self.invoke("work", self.queue, *run, 1, 2)
        self.assertIn("No unclaimed job", self.invoke("work", self.queue, *run, 1, 2))
        self.assertEqual(json.loads(self.invoke("schedule", self.queue, *cmd)), info)
        self.assertFalse((self.queue / "results/0").exists())
        self.invoke("work", "remote", *run, 2, 2)
        self.assertFalse((self.root / "remote/results/1").exists())
        self.invoke("merge", self.queue, "remote", "--source-expect", self.campaign)
        self.invoke("collect", self.queue, "assigned.tsv", "--expect", self.campaign)
        with (self.root / "assigned.tsv").open() as f:
            self.assertEqual(len(list(csv.DictReader(f, delimiter="\t"))), 4)

    def test_schedule_drift_and_unplaceable_jobs_stop_before_claim(self):
        hosts = self.root / "hosts"
        costs = self.root / "costs"
        hosts.write_text("1 3\n1 1\n")
        costs.write_text("0 5 1\n1 5 2\n")
        opts = ["--weights", costs, "--workers", hosts]
        info = json.loads(self.invoke("schedule", self.queue, "--shards", 2, *opts))
        hosts.write_text("1 1\n1 3\n")
        self.invoke("work", self.queue, *self.worker, "--shard", 1, 2, *opts,
                    "--expect-schedule", info["schedule"], code=2)
        for lines in ("1 1\n2 1\n", "1 2\n", "2 4\n0 3\n", "4 2\n1 -2\n", "one 2\n2 1\n"):
            with self.subTest(hosts=lines):
                hosts.write_text(lines)
                self.invoke("work", self.queue, *self.worker, "--shard", 1, 2, *opts, code=2)
        for flags in (("--shard", 0, 2), ("--shard", 1, 3), ("--weights", costs),
                      ("--shard", 1, 2, "--job", 1), ("--shard", 1, 2, "--workers", hosts)):
            with self.subTest(flags=flags):
                self.invoke("work", self.queue, *self.worker, *flags, code=2)
        for folder in ("results", "running", "failures"):
            self.assertEqual(list((self.queue / folder).iterdir()), [])

    def test_merge_reorders_only_identical_jobs(self):
        self.invoke("work", self.queue, *self.worker, "--job", "0")
        (self.root / "groups").write_text("seed\tgroup\n1\t1\n2\t0\n")
        new = self.root / "new"
        self.invoke("plan", new, *self.settings, "--groups", "groups")
        self.invoke("merge", new, self.queue, "--source-expect", "0" * 64, code=2)
        self.invoke("merge", new, self.queue, "--source-expect", self.campaign)
        report = json.loads(self.invoke("status", new, "--json", code=1))
        self.assertEqual([r["state"] for r in report["assignments"]], ["pending", "candidate"])
        self.assertEqual(report["assignments"][1]["receipt"]["job"], 1)
        self.assertNotEqual(report["campaign"], self.campaign)
        self.assertIn("Imported 0", self.invoke("merge", new, self.queue))
        self.invoke("work", new, "--image", self.image, "--config", self.config, "--writer", self.writer)
        self.invoke("status", new)
        self.invoke("plan", "combined", *self.settings, "--size", "2")
        self.assertIn("Imported 0", self.invoke("merge", "combined", new))
        self.invoke("status", "combined", code=1)
        self.invoke("plan", "other", *self.settings, "--target", "7")
        self.invoke("merge", "other", self.queue, code=2)
        (self.root / "primary").write_bytes(b"another source")
        self.invoke("plan", "replaced", *self.settings)
        self.invoke("merge", "replaced", self.queue, code=2)

    def test_split_failure_carries_both_books_and_validates_new_receipts(self):
        # Three seeds sorted by depth. Keep the second job and give it a new index.
        q = self.root / "large"
        self.invoke("plan", q, *self.settings, "--size", 2, "--target", 7, "--with-frames")
        old = (q / "plan.json").read_bytes()
        pin = hashlib.sha256(old).hexdigest()
        self.config.write_text("fail")
        self.invoke("work", q, *self.worker[:-1], pin, code=2)
        self.config.write_text("frames")
        self.invoke("work", q, *self.worker[:-1], pin)
        new = self.root / "smaller"
        output = self.invoke("split", q, new, "--expect", pin, "--size", 1, "--failed")
        self.assertIn("Candidates retained 1 jobs pending 2", output)
        self.assertEqual((q / "plan.json").read_bytes(), old)
        self.assertTrue((q / "failures/0.log").is_file())
        data = json.loads(self.invoke("status", new, "--json", code=1))
        self.assertEqual([x["state"] for x in data["assignments"]], ["pending", "pending", "candidate"])
        self.assertNotEqual(data["campaign"], pin)
        before = json.loads((q / "results/1/receipt.json").read_bytes())
        self.assertEqual(data["assignments"][2]["receipt"], dict(before, job=2, campaign=data["campaign"]))
        for name in ("candidate.rltj", "candidate-frames.rltj"):
            self.assertEqual((new / "results/2" / name).read_bytes(), (q / "results/1" / name).read_bytes())
        self.invoke("work", new, *self.worker[:-1], data["campaign"], "--limit", 5)
        self.invoke("collect", new, "ready")
        with (self.root / "ready").open() as f:
            visits = list(csv.DictReader(f, delimiter="\t"))
        self.assertEqual([row["planned_fee"] for row in visits], ["40", "40", "50", "50"])
        self.assertTrue(all(row["slot"] == "0" and len(row["frames_sha256"]) == 64 for row in visits))
        (q / "results/1/candidate-frames.rltj").write_bytes(b"RLTJaltered")
        self.invoke("split", q, "invalid", "--size", 1, "--failed", code=2)
        self.assertFalse((self.root / "invalid").exists())
        self.invoke("status", new)

    def test_split_selects_only_large_unclaimed_jobs_and_preserves_reuse(self):
        q = self.root / "wide"
        self.invoke("plan", q, *self.settings, "--size", 3)
        for options in (["--failed"], ["--job", 1], ["--job", -1], ["--job", 0, "--job", 0],
                        ["--size", 0, "--job", 0], ["--pending", "--expect", self.campaign]):
            self.invoke("split", q, "bad", "--size", 1, *options, code=2)
            self.assertFalse((self.root / "bad").exists())
        lock = q / "running/0"
        lock.mkdir()
        self.invoke("split", q, "bad", "--size", 1, "--job", 0, code=2)
        lock.rmdir()
        self.invoke("split", q, "new", "--size", 1, "--pending")
        self.invoke("split", q, "second", "--size", 1, "--job", 0)
        a = (self.root / "new/plan.json").read_bytes()
        self.assertEqual(a, (self.root / "second/plan.json").read_bytes())
        self.assertEqual(json.loads(a)["plan"], json.loads(self.plan)["plan"])
        self.invoke("split", q, "new", "--size", 1, "--pending", code=2)
        self.invoke("work", q, *self.worker[:-2])
        self.invoke("split", q, "bad", "--size", 1, "--job", 0, code=2)
        self.assertFalse((self.root / "bad").exists())

    def test_split_pooled_visits_maintains_original_roots(self):
        self.invoke("pool", "shared", *self.pool_spec())
        self.invoke("split", "shared", "pieces", "--pending", "--size", 1)
        self.invoke("work", "pieces", *self.worker[:-2], "--limit", 2)
        self.invoke("collect", "pieces", "hand")
        with (self.root / "hand").open() as f:
            rows = list(csv.DictReader(f, delimiter="\t"))
        self.assertCountEqual([(r["origin"], r["root"], r["seed"], r["charge"]) for r in rows],
                              [("one", "0", "0", "20"), ("one", "1", "0", "33"), ("two", "0", "1", "19")])

    def test_concurrent_workers_and_stale_receipt(self):
        processes = [subprocess.Popen(self.command("work", self.queue, *self.worker),
                                      cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                     for _ in range(2)]
        for proc in processes:
            out, err = proc.communicate(timeout=15)
            self.assertEqual(proc.returncode, 0, (out, err))
        self.invoke("status", self.queue)
        self.invoke("work", self.queue, *self.worker)
        dest = self.queue / "results"
        (dest / "01").mkdir()
        self.invoke("status", self.queue, code=2)
        (dest / "01").rmdir()
        for name in ("sample.ids", "sample.seed", "writer.log", "candidate.rltj", "receipt.json"):
            path = dest / "0" / name
            raw = path.read_bytes()
            path.write_bytes(raw + b"x")
            self.invoke("collect", self.queue, "output", code=2)
            self.assertFalse((self.root / "output").exists())
            path.write_bytes(raw)
        shutil.copyfile(dest / "0/receipt.json", dest / "1/receipt.json")
        self.invoke("status", self.queue, code=2)

    def test_attempt_history_survives_retries_and_never_completes_a_job(self):
        history = self.root / "trials"
        args = ["work", self.queue, *self.worker, "--job", "0", "--history", history]
        seen = set()
        for mode, outcome, exit_code in (("fail", "failed", 8), ("sleep", "timeout", None),
                                         ("empty", "failed", 0), ("ok", "candidate", 0)):
            self.config.write_text(mode)
            self.invoke(*args, "--timeout", 1, code=0 if mode == "ok" else 2)
            attempt, = set(history.iterdir()) - seen
            seen.add(attempt)
            record = json.loads((attempt / "attempt.json").read_bytes())
            self.assertEqual((record["outcome"], record["exit"]), (outcome, exit_code))
            self.assertEqual((record["job"], record["campaign"]), (0, self.campaign))
            self.assertGreater(record["elapsed_ns"], 0)
            if sys.platform in ("linux", "darwin") and exit_code is not None:
                self.assertGreater(record["maxrss_kib"], 0)
            self.assertEqual(record["provenance"]["config"], frontier.digest(self.config))
            self.assertEqual((attempt / "writer.progress").read_text(), "progress " + mode)
            self.assertEqual(record["logs"], {name: frontier.digest(attempt / name)
                                              for name in ("writer.log", "writer.progress")})
            self.assertEqual({p.name for p in attempt.iterdir()}, {"writer.log", "writer.progress", "attempt.json"})
            self.assertEqual((self.queue / "results/0").exists(), mode == "ok")
        self.assertEqual(record["receipt"], frontier.digest(self.queue / "results/0/receipt.json"))
        self.invoke(*args)
        self.assertEqual(set(history.iterdir()), seen)

    def test_low_memory_releases_job_for_another_host(self):
        history = self.root / "pressure"
        args = ["work", self.queue, *self.worker, "--history", history, "--reserve-mib", "3"]
        command = batch.parser().parse_args(list(map(str, args)))
        self.invoke(*args, "--reserve-mib", "0", code=2)
        for before_start in (True, False):
            self.config.write_text("sleep")
            readings = [3071] if before_start else [3072, 3071]
            earlier = set(history.iterdir()) if history.exists() else set()
            with mock.patch.object(batch, "available_kib", side_effect=readings):
                with self.assertRaises(batch.MemoryPressure):
                    batch.work(command)
            attempt, = set(history.iterdir()) - earlier
            record = json.loads((attempt / "attempt.json").read_bytes())
            self.assertEqual((record["outcome"], record["min_available_kib"]), ("memory", 3071))
            self.assertEqual(record["reserve_mib"], 3)
            self.assertEqual("writer.progress" in record["logs"], not before_start)
            self.assertEqual(list((self.queue / "running").iterdir()), [])
            report = json.loads(self.invoke("status", self.queue, "--json", code=1))
            self.assertEqual(report["assignments"][0]["state"], "pending")
        self.config.write_text("ok")
        with mock.patch.object(batch, "available_kib", return_value=3072):
            self.assertEqual(batch.work(command), 0)
        self.assertTrue((self.queue / "results/0/receipt.json").is_file())

    def test_changed_image_cannot_publish_a_candidate(self):
        self.config.write_text("image")
        self.invoke("work", self.queue, *self.worker, "--job", "0", code=2)
        self.assertFalse((self.queue / "results/0").exists())
        self.assertEqual(self.image.read_bytes(), b"changed")

    def test_refuse_torn_results_and_retry_after_timeout(self):
        claim = self.queue / "running/0"
        claim.mkdir()
        args = ["work", self.queue, *self.worker, "--job", "0"]
        self.invoke(*args, code=2)
        self.invoke("work", self.queue, *self.worker)
        self.assertTrue((self.queue / "results/1").is_dir())
        claim.rmdir()
        for mode in ("fail", "empty", "alter", "sleep"):
            self.config.write_text(mode)
            self.invoke(*args, "--timeout", "1", code=2)
            self.assertFalse((self.queue / "results/0").exists())
            self.assertFalse(claim.exists())
            report = json.loads(self.invoke("status", self.queue, "--json", code=1))
            self.assertEqual(report["assignments"][0]["state"], "failed")
            self.assertIn(mode, (self.queue / "failures/0.log").read_text())
        self.config.write_text("ok")
        self.invoke(*args)
        self.invoke("status", self.queue)


if __name__ == "__main__":
    unittest.main()
