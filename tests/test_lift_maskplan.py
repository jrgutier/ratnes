"""Reference checks for repeated continuation searches."""
import csv
import hashlib
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest

from tests.test_lift_compatibility import PC, Row, compact, exact, scalar
from tools.liftcheck import compatibility as masks, maskplan as plans


def build(rows, receivers=(11, 12, 13)):
    return plans.encode(bytes(128), receivers, rows)


class MaskPlan(unittest.TestCase):
    def test_receiver_counts_with_and_without_native_bit_count(self):
        rng = random.Random(917)
        for n in (0, 1, 7, 8, 63, 64, 65, 2048, 85468):
            for bits in (rng.getrandbits(n), (1 << n) - 1, -(1 << n)):
                expected = bin(bits).count("1")
                self.assertEqual(plans._count_bytes(bits), expected)
                self.assertEqual(plans.count(bits), expected)

    def test_receiver_bitmaps_and_sparse_thresholds(self):
        for start in (0, 1, 7, 8, 31, 32, 4095):
            for n in (0, 1, 7, 8, 9, 31, 129):
                for step in (1, 3):
                    positions = list(range(start, start + n * step, step))
                    self.assertEqual(plans.bitmap(positions), sum(1 << i for i in positions))

        labels = list(range(4099))
        random.Random(44).shuffle(labels)
        data = "label\tfee\tgroup\n" + "".join(
            f"{i}\t{i}\t{i % 3}\n" for i in sorted(labels))
        for cutoffs in ([], [5000], [4098, 0, 517, 517, 4099, 2, 517, 1, 90]):
            _, filters = plans.prices(data.encode(), labels, {"2"}, iter(cutoffs))
            self.assertEqual(list(filters), list(dict.fromkeys(cutoffs)))
            for fee, bits in filters.items():
                self.assertEqual(bits, sum(1 << i for i, label in enumerate(labels)
                                           if label >= fee and label % 3 != 2))

    def test_four_input_digests_at_fixed_offsets(self):
        digests = b"".join(bytes([i]) * 32 for i in range(4))
        plan = plans.Plan(plans.encode(digests, [7], [(11, 1, [])]))
        self.assertEqual(bytes(plan.footprint), digests)
        for other in (digests[1:], digests + b"x"):
            with self.assertRaises(ValueError):
                plans.encode(other, [7], [(11, 1, [])])

    def test_repriced_subsets_against_scalar(self):
        rng = random.Random(501)
        for width in (1, 7, 65, 129, 256):
            def projection(n):
                base = tuple(rng.randrange(1, 16) for _ in range(width))
                table = {}
                for i in range(n):
                    cells = {c: rng.randrange(1, 16) for c in range(width) if rng.randrange(3) == 0}
                    table[i] = masks.Row(rng.choice((None, 0, 1)), cells)
                return masks.Projection(base, table)

            q = projection(16)
            r = projection(75)
            keys = list(r.rows) + [0, 0]
            index = masks.Index(r, keys)
            labels = [i * 3 + 7 for i in range(len(keys))]
            pairs = index.comparisons(q, q.rows)
            plan = plans.Plan(build(((k, pc, pos) for k, (pc, pos) in zip(q.rows, pairs)), labels))
            oracle = [scalar(row, q.defaults, r, keys) for row in q.rows.values()]
            for _ in range(2):
                filters = {cut: rng.getrandbits(len(keys)) for cut in range(5)}
                filters[5] = 0
                for i, cut, hit in plan.rank(filters):
                    vals = {j: v for j, v in oracle[i].items() if filters[cut] & (1 << j)}
                    dist = min((len(v) for v in vals.values()), default=None)
                    best = [j for j in vals if len(vals[j]) == dist]
                    fail = vals[best[0]] if best else ()
                    self.assertEqual(hit, masks.Result(sum(1 << j for j in vals),
                                                        sum(1 << j for j in best), dist, fail))

    def test_all_positions_and_repeated_masks(self):
        rows = [(0, 7, [(i, 0b111 if i < 2048 else 0b100) for i in range(2051)])]
        plan = plans.Plan(build(rows))
        self.assertEqual(len(plan.masks), 2)
        self.assertEqual(list(plan.weights()), [(0, 7, {0: 2048, 1: 3})])
        a, b, c = [v for _, _, v in plan.rank({10: 7, 20: 4, 30: 0})]
        self.assertEqual(a, masks.Result(7, 3, 2048, tuple(range(2048))))
        self.assertEqual(b, masks.Result(4, 4, 2051, tuple(range(2051))))
        self.assertEqual(c, masks.Result(0, 0, None, ()))

    def test_shared_blocks_preserve_order_multiplicity_and_independent_results(self):
        n = plans.BLOCK_CELLS
        prefix = [(c, 2 if c % 3 else 1) for c in range(n)]
        suffix = [(c, 2) for c in range(n, 2 * n + 3)]
        plan = plans.Plan(build([(0, 7, prefix + suffix), (1, 3, prefix + suffix),
                                 (2, 7, prefix + [(n + 1, 4)]), (3, 7, [])]))
        expected = [(k, pc, [(i, len(v)) for i, v in g.items()])
                    for k, pc, g in plan.queries()]
        for _ in range(2):
            actual = []
            for k, pc, weights in plan.weights():
                actual.append((k, pc, list(weights.items())))
                weights.clear()
            self.assertEqual(actual, expected)

    def test_repeated_block_still_checks_previous_cell_and_changed_bytes(self):
        n = plans.BLOCK_CELLS
        prefix = [(c, 1) for c in range(n)]
        suffix = [(c, 2) for c in range(n, n * 2)]
        bad = prefix[:-1] + [(n, 1)] + suffix
        for cells in (bad, prefix + suffix):
            data = build([(0, 7, prefix + suffix), (1, 7, cells)])
            stream = plans.Plan(data).weights()
            next(stream)
            if cells != bad:
                data[-4:] = struct.pack("<I", 999)
            with self.assertRaisesRegex(ValueError, "invalid conflict"):
                next(stream)

    def test_shared_prefix_keeps_the_cached_counts_private(self):
        n = plans.BLOCK_CELLS
        prefix = [(i, (1, 4, 2)[i % 3]) for i in range(3 * n)]
        rows = [(k, 7, prefix + [(i, k) for i in range(3 * n, 4 * n + k)])
                for k in (1, 2, 3)]
        plan = plans.Plan(build(rows))
        expected = [(k, pc, [(i, len(v)) for i, v in cells.items()])
                    for k, pc, cells in plan.queries()]
        actual = []
        for k, pc, groups in plan.weights():
            actual.append((k, pc, list(groups.items())))
            groups.clear()
        self.assertEqual(actual, expected)

    def test_cached_prefix_rechecks_the_join_and_mutable_input(self):
        n = plans.BLOCK_CELLS
        cells = [(i, 1) for i in range(4 * n)]
        for pos in (1, 3 * n):
            with self.subTest(position=pos):
                data = build([(0, 7, cells), (1, 7, cells)])
                stream = plans.Plan(data).weights()
                next(stream)
                # Repeat the preceding cell inside the prefix or at the join.
                start = len(data) - (len(cells) - pos) * plans.CELL.size
                struct.pack_into("<H", data, start, pos - 1)
                with self.assertRaisesRegex(ValueError, "invalid conflict"):
                    next(stream)

    def test_prefix_cache_reuses_sparse_counts_and_evicts_the_oldest(self):
        # Exercise the limits on record count, key bytes and distinct terms.
        n = plans.BLOCK_CELLS
        for length, dense, capacity in ((2 * n, False, 512),
                                        (31 * n, False, (2 << 20) // (31 * n * plans.CELL.size)),
                                        (31 * n, True, 32768 // (31 * n))):
            with self.subTest(length=length, dense=dense):
                cache = plans._prefix_cache()
                tail = b"".join(plans.CELL.pack(c, c if dense else 0)
                                for c in range(1, length))

                def lookup(k):
                    data = plans.CELL.pack(0, 2048 + k) + tail
                    return cache(data, 4096, plans._decode)[1]

                first, second = lookup(0), lookup(1)
                for k in range(2, capacity):
                    lookup(k)
                self.assertIs(lookup(0), first)
                lookup(capacity)
                self.assertIs(lookup(0), first)
                rebuilt = lookup(1)
                self.assertIsNot(rebuilt, second)
                self.assertEqual(rebuilt, second)

    def test_cached_prefix_still_validates_a_smaller_mask_table(self):
        cache = plans._prefix_cache()
        data = b"".join(plans.CELL.pack(i, 7) for i in range(2 * plans.BLOCK_CELLS))
        cache(data, 8, plans._decode)
        with self.assertRaisesRegex(ValueError, "invalid conflict"):
            cache(data, 7, plans._decode)

    def test_unrelated_blocks_and_short_rows_match_cell_lists(self):
        rng = random.Random(22)
        rows = [(key, 7, [(c, rng.randrange(1, 8)) for c in range(size)])
                for key, size in enumerate([0, 1, 63, 64, 65] + [2051] * 21)]
        plan = plans.Plan(build(rows))
        self.assertEqual(list(plan.weights()), [
            (key, pc, {i: len(v) for i, v in g.items()})
            for key, pc, g in plan.queries()])

    def test_equal_prices_file_order_and_exclusions(self):
        costs = b"label\tfee\tgroup\n12\t7\thold\n11\t7\tkeep\n13\t12\tkeep\n"
        _, limits = plans.prices(costs, [13, 12, 11], {"hold"}, [9, 7, 13, 7])
        self.assertEqual(list(limits.items()), [(9, 1), (7, 5), (13, 0)])
        with self.assertRaises(ValueError):
            plans.prices(costs, [13, 12, 11], {"keeeep"}, [0])
        for extra in (b"", b"1\t2\n", b"2\t-1\n", b"2\t7\n3\t2\n"):
            with self.assertRaises(ValueError):
                plans.prices(b"label\tfee\n1\t3\n" + extra, [1, 2], set(), [0])

    def test_price_runs_preserve_group_changes_and_quoted_fields(self):
        data = (b'fee\tunused\tgroup\tlabel\r\n'
                b'7\tx\t"red\tblue"\t4\r\n\r\n'
                b'7\t"two\nlines"\t"red\tblue"\t3\r\n'
                b'7\tx\tgreen\t1\r\n'
                b'9\tx\tgreen\t2\r\n'
                b'09\tx\t\t5\r\n')
        costs, masks = plans.prices(data, [1, 2, 3, 4, 5], {"red\tblue"}, [7, 9])
        self.assertEqual(costs, {4: (7, "red\tblue"), 3: (7, "red\tblue"),
                                 1: (7, "green"), 2: (9, "green"), 5: (9, "")})
        self.assertEqual(masks, {7: 0b10011, 9: 0b10010})

    def test_price_runs_still_check_every_row(self):
        prefix = b"label\tfee\n1\t4\n2\t4\n"
        with self.assertRaisesRegex(ValueError, "duplicate price label"):
            plans.prices(prefix + b"02\t4\n", [1, 2], set(), [4])
        for bad in (b"3\t4\tx\n", b"3\n", b"3\t4 \n", b"3\t\n"):
            with self.subTest(row=bad), self.assertRaises(ValueError):
                plans.prices(prefix + bad, [1, 2, 3], set(), [4])
        with self.assertRaises(ValueError):
            plans.prices(b"fee\tlabel\tlabel\n4\t1\t1\n", [1], set(), [4])
        prices, limits = plans.prices(prefix, [2, 1], set(), [4, 5])
        self.assertEqual(prices, {1: (4, ""), 2: (4, "")})
        self.assertEqual(limits, {4: 3, 5: 0})

    def test_strict_table_consumers_handle_quoted_and_missing_fields(self):
        raw = b'a\tb\n\n"red\nblue"\t1\n'
        cols = ("b", "a")
        self.assertEqual(list(plans.frontier.records(raw, cols, exact=True)),
                         [{"a": "red\nblue", "b": "1"}])
        with self.assertRaises(ValueError):
            list(plans.frontier.records(raw, ("b",), exact=True))
        with self.assertRaisesRegex(ValueError, "wrong number of fields on line 6"):
            list(plans.frontier.records(raw + b"\nshort\n", cols))
        with self.assertRaises(csv.Error):
            list(plans.frontier.records(raw + b'1\t"unfinished\n', cols))

    def test_invalid_indices_and_record_lengths(self):
        data = build([(0, 7, [(2, 4)])])
        for bad in (data[:-1], data + b"x", b"!" + data[1:],
                    build([(0, 7, [(2, 1), (2, 4)])]), build([(0, 8, [])]),
                    build([(0, 7, [(2051, 4)])]), build([(0, 3, [])], (1, 1))):
            with self.assertRaises((ValueError, struct.error)):
                list(plans.Plan(bad).queries())
            with self.assertRaises((ValueError, struct.error)):
                list(plans.Plan(bad).weights())
        data[-4:] = struct.pack("<I", 9000)
        with self.assertRaises(ValueError):
            list(plans.Plan(data).queries())
        with self.assertRaises(ValueError):
            list(plans.Plan(data).weights())
        with self.assertRaises(ValueError):
            build([(1, 1, []), (1, 7, [])])
        with self.assertRaises(ValueError):
            build([(1 << 64, 1, [])])

class MaskPlanCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.plan = self.path / "selection.mask"
        self.fees = self.path / "fees.tsv"
        one = Row("one", PC, 1, {42: exact(1)})
        two = Row("two", PC, 1, {42: exact(2)})
        stop = Row("stop", PC + 1, 1, {})
        self.book = self.path / "source.rltj"
        self.dest = self.path / "receiver.rltj"
        self.book.write_bytes(compact([(two, [one, stop])]))
        self.dest.write_bytes(compact([(two, []), (one, []), (one, [])]))
        q, r = self.path / "query.tsv", self.path / "receiver.tsv"
        q.write_text("label\tcontract\texit\n9\t0\t0\n5\t0\t1\n")
        r.write_text("label\tcontract\n13\t0\n7\t1\n1\t2\n")
        self.fees.write_text("label\tfee\tgroup\n7\t1\tA\n1\t1\tA\n13\t3\tB\n")
        self.build = ("build", self.book, q, r, "--into", self.dest, "--out", self.plan)
        self.sweep = ("sweep", self.plan, self.fees, "--cutoff", "1", "--expect")

    def run_plan(self, args, status=0):
        result = subprocess.run([sys.executable, "-B", plans.__file__, *args], text=True,
                                capture_output=True, cwd=self.path)
        self.assertEqual(result.returncode, status, result.stderr)
        return result.stdout if not status else result.stderr

    def test_build_and_reprice_offline(self):
        digest = self.run_plan(self.build).strip()
        self.assertEqual(digest, hashlib.sha256(self.plan.read_bytes()).hexdigest())
        self.assertIn("File exists", self.run_plan(self.build, 2))
        self.book.unlink()
        self.dest.unlink()
        lines = self.run_plan(self.sweep + (digest, "--cutoff", "2")).splitlines()
        self.assertEqual(lines[1:], ["9\t1\t3\t7\t1\t0\t2\t", "9\t2\t1\t13\t3\t1\t1\t42",
                                    "5\t1\t0\t\t\t\t0\t", "5\t2\t0\t\t\t\t0\t"])
        missing = self.run_plan(self.sweep + (digest, "--exclude", "A")).splitlines()
        self.assertEqual(missing[1], "9\t1\t1\t13\t3\t1\t1\t42")
        self.fees.write_text("label\tfee\n1\t1\n13\t4\n7\t0\n")
        self.assertEqual(self.run_plan(self.sweep + (digest,)).splitlines()[1],
                         "9\t1\t2\t1\t1\t0\t1\t")

    def test_tamper_and_missing_fees(self):
        digest = self.run_plan(self.build).strip()
        self.fees.write_text("label\tfee\n7\t2\n")
        self.assertIn("every receiver", self.run_plan(self.sweep + (digest,), 2))
        self.plan.write_bytes(self.plan.read_bytes()[:-1])
        self.assertIn("digest mismatch", self.run_plan(self.sweep + (digest,), 2))
