"""Compare repricing against per-cutoff CPU searches and a scalar oracle."""
import hashlib
import os
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from tools.liftcheck import maskgpu, maskplan, reprice


def tiny():
    return maskplan.encode(bytes(128), [53, 19, 32, 17], [
        (100, 0b1111, [(0, 0b0011), (1, 0b0111)]),
        (101, 0b0001, []),
        (102, 0, []),
    ])


FEES = b"label\tfee\tgroup\n32\t4\tB\n19\t5\tA\n17\t2\tB\n53\t8\tA\n"
HEADER = b"scenario\tgroup\tfee\n"
CHANGES = HEADER + b"boost\tB\t5\ncheap\tA\t0\nwithout\tA\t-\ncombo\tB\t6\ncombo\tA\t-\n"


class Repricing(unittest.TestCase):
    def test_promotion_counts_across_all_distance_buckets(self):
        values = [0, 1, 2, 3, 2048, 2051, reprice.UNAVAILABLE]
        for old in values:
            for new in values:
                expected = [0] * 5
                reprice.adjust(expected, old, -1)
                reprice.adjust(expected, min(new, old), 1)
                actual = [0] * 5
                reprice._promote(actual, [new], [old])
                self.assertEqual(actual, expected, (old, new))

    def test_group_promotions_fall_back_when_only_distant_matches_exist(self):
        labels = list(range(2051))
        offers = {k: (0, "") for k in labels}
        offers.update({0: (0, "A"), 1: (0, "B"), 2048: (0, "A"),
                       2049: (0, "C"), 2050: (1, "")})
        groups = reprice.group_masks(labels, offers)
        # At seven bits the short search sees only distances below 16.
        # Group A also has a 64, which looks like zero in the low bits.
        near, far, last, base = 1, 2, (1 << 2048) | (1 << 2049), 1 << 2050
        rows = [(7, near | far | last | base, [near] * 4 + [far, 0, last | base])]
        original = {1: base, 2: 0}
        summary = reprice.GroupSummary(rows, labels, offers, groups, original,
                                       retain=True, gain_budget=4096)
        changes = {name: {name: 1} for name in "ABC"}
        minimum = reprice.compatibility.minimum
        with mock.patch.object(reprice.compatibility, "minimum", wraps=minimum) as search:
            result = list(summary.evaluate(rows, original, changes))
        self.assertEqual([len(call.args[0]) for call in search.call_args_list], [4, 7, 7])
        self.assertIn(("A", 1, 0, 0, 1, 0, 15), result)
        self.assertIn(("B", 1, 0, 0, 1, 0, 16), result)
        self.assertIn(("C", 1, 0, 0, 1, 0, 64), result)
        later = {name: {name: 2} for name in "ABC"}
        result = list(summary.evaluate(rows, original, later))
        for name, distance in zip("ABC", [15, 16, 64]):
            self.assertIn((name, 2, 0, 0, 1, 0, distance), result)

    def test_rising_fee_reuses_group_distances_at_new_cutoffs(self):
        plan = maskplan.Plan(tiny())
        cuts = [0, 4, 5, 9]
        offers, original = maskplan.prices(FEES, plan.receivers, set(), cuts)
        first = HEADER + b"up\tB\t4\ndown\tA\t-\n"
        later = HEADER + b"high\tB\t12\n"

        def reference(data):
            edits = reprice.scenarios(data, offers)
            masks, indices = reprice.filters(plan.receivers, offers, edits, original)
            return list(reprice.summarize(reprice.cpu(plan, masks), indices))

        expected = reference(later)
        with reprice.prepare(plan, FEES, cuts) as evaluate:
            self.assertEqual(list(evaluate(first)), reference(first))
            # The new cutoffs exclude different receivers. Query 101 has no
            # match in B and query 102 has no compatible receiver at all.
            with mock.patch.object(reprice.compatibility, "minimum",
                                   side_effect=AssertionError("rescanned group B")):
                self.assertEqual(list(evaluate(later)), expected)

    def test_distance_column_budget_and_interruption(self):
        plan = maskplan.Plan(tiny())
        offers, original = maskplan.prices(FEES, plan.receivers, set(), [4, 5, 9])
        rows = list(reprice.costs(plan))
        groups = reprice.group_masks(plan.receivers, offers)
        edits = {"partial": {"B": 4}}
        later = {"all": {"B": 9}}
        masks, indices = reprice.edited(groups, later, original)
        expected = list(reprice.summarize(reprice.cpu(plan, masks), indices))

        def interrupted():
            yield rows[0]
            raise RuntimeError("interrupted")

        for budget, columns in [(0, 0), (600, 0), (1 << 20, 1)]:
            summary = reprice.GroupSummary(rows, plan.receivers, offers, groups, original,
                                           retain=True, gain_budget=budget)
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                list(summary.evaluate(interrupted(), original, edits))
            self.assertEqual((summary.raised, summary.nearest, summary.gain_budget),
                             ({}, {}, budget))
            list(summary.evaluate(rows, original, edits))
            self.assertEqual(len(summary.nearest), columns)
            self.assertEqual(list(summary.evaluate(rows, original, later)), expected)
            remaining = summary.gain_budget
            self.assertGreaterEqual(remaining, 0)
            self.assertEqual(list(summary.evaluate(rows, original, later)), expected)
            self.assertEqual(summary.gain_budget, remaining)

    def test_repeat_promotions_use_the_original_receiver_set(self):
        plan = maskplan.Plan(tiny())
        # 9 and 10 have the same empty base. B qualifies at just one of
        # those cutoffs in round one, then at both under a different name.
        cuts = [10, 9, 5, 4, 2]
        offers, original = maskplan.prices(FEES, plan.receivers, set(), cuts)
        first = HEADER + b"up\tB\t9\ndrop\tB\t-\n"
        later = HEADER + b"higher\tB\t10\nlower\tB\t4\nunchanged\tB\t2\n"

        def reference(data):
            edits = reprice.scenarios(data, offers)
            masks, indices = reprice.filters(plan.receivers, offers, edits, original)
            return list(reprice.summarize(reprice.cpu(plan, masks), indices))

        expected = reference(later)
        with reprice.prepare(plan, FEES, cuts) as evaluate:
            self.assertEqual(list(evaluate(first)), reference(first))
            with mock.patch.object(reprice.compatibility, "minimum",
                                   side_effect=AssertionError("recomputed a completed gain")):
                self.assertEqual(list(evaluate(later)), expected)
        with reprice.prepare(plan, FEES, cuts) as evaluate:
            self.assertEqual(list(evaluate(later)), expected)

    def test_promotion_budget_and_interrupted_pass(self):
        plan = maskplan.Plan(tiny())
        offers, original = maskplan.prices(FEES, plan.receivers, set(), [2, 4, 5, 9])
        rows = list(reprice.costs(plan))
        groups = reprice.group_masks(plan.receivers, offers)
        edits = {"base": {}, "raise": {"B": 10}}
        masks, indices = reprice.edited(groups, edits, original)
        expected = list(reprice.summarize(reprice.cpu(plan, masks), indices))

        def interrupted():
            yield rows[0]
            raise RuntimeError("interrupted")

        for budget, retained in [(0, 0), (600, 1)]:
            summary = reprice.GroupSummary(rows, plan.receivers, offers, groups, original,
                                           retain=True, gain_budget=budget)
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                list(summary.evaluate(interrupted(), original, edits))
            self.assertEqual(summary.raised, {})
            self.assertEqual(summary.gain_budget, budget)
            for _ in range(2):
                self.assertEqual(list(summary.evaluate(rows, original, edits)), expected)
                self.assertEqual(len(summary.raised), retained)
                self.assertGreaterEqual(summary.gain_budget, 0)

    def test_counting_a_high_tie_preserves_positions_for_edits(self):
        tail = (1 << 60003) | (1 << 60008)
        last = 1 << 60008
        rows = [(19, tail | 1, [1])]
        masks = [tail | 1, last, 1, 0]
        expected = [(0, 60003, 2, 3), (0, 60008, 1, 1),
                    (1, 0, 1, 1), (None, -1, 0, 0)]
        for compact in (False, True):
            with mock.patch.object(reprice, "_BYTE_COUNT", compact), \
                    mock.patch.object(maskplan, "count", wraps=maskplan._count_bytes) as count:
                ranked = list(reprice.rank_rows(rows, masks, masks[:1], None))
                self.assertEqual(ranked, [(19, [tail, last, 1, 0], expected)])
                calls = [c.args[0] for c in count.call_args_list[-4:]]
                self.assertEqual(calls, [33, 1, 1, 0] if compact else [tail, last, 1, 0])
                cache = reprice.base_cache(rows, 60009, masks[:1])
                self.assertEqual(list(reprice.score(rows, masks, masks[:1], cache)),
                                 [(19, expected)])

    def test_wide_cutoffs_keep_low_ties_and_fall_back_to_full_distance(self):
        # Seven planes put the split between 15 and 16. The low four bits
        # alone would incorrectly rank 16 and 64 ahead of 15.
        near = (1 << 1) | (1 << 2051)
        far = (1 << 2048) | (1 << 2055)
        last = 1 << 4096
        pc = near | far | last
        planes = [near] * 4 + [far, 0, last]
        masks = [pc, far | last, last, 0]
        minimum = reprice.compatibility.minimum
        with mock.patch.object(reprice.compatibility, "minimum", wraps=minimum) as search:
            rows = list(reprice.score([(7, pc, planes)], masks, ()))
        self.assertEqual(rows, [(7, [(15, 1, 2, 5), (16, 2048, 2, 3),
                                    (64, 4096, 1, 1), (None, -1, 0, 0)])])
        self.assertEqual([len(call.args[0]) for call in search.call_args_list], [4, 7, 7, 7])

    def test_wide_group_removal_recomputes_when_low_candidates_are_gone(self):
        labels = list(range(2050))
        offers = {k: (0, "") for k in labels}
        offers.update({0: (1, "A"), 1: (2, "B"), 2048: (2, "B"), 2049: (3, "C")})
        groups = reprice.group_masks(labels, offers)
        a, b, c = 1, 2 | (1 << 2048), 1 << 2049
        original = {1: a | b | c, 2: b | c, 3: c}
        # Only A is below eight in the first row. In the second, B wins
        # with both its receivers and the PC excludes A.
        rows = [(7, a | b | c, [a, 0, 0, b, 0, c]), (9, b | c, [b, 0, 0, 0, 0, c])]
        changes = {"base": {}, "dropA": {"A": None}, "dropB": {"B": None}}
        masks, indices = reprice.edited(groups, changes, original)
        expected = list(reprice.summarize(reprice.score(rows, masks, original.values()), indices))
        for cache in (None, reprice.base_cache(rows, len(labels), original.values())):
            summary = reprice.GroupSummary(rows, labels, offers, groups, original, cache)
            result = list(summary.evaluate(rows, original, changes))
            self.assertEqual(result, expected)
            self.assertIn(("dropA", 1, 0, 1, 1, 0, 9), result)
            self.assertIn(("dropB", 2, 0, 0, 2, 0, 64), result)

    def test_group_masks_keep_original_offsets(self):
        labels = list(range(4200, 0, -1))
        groups = ["left"] * 4097 + [""] + ["top", "right", "left"] * 34
        offers = {label: (7, group) for label, group in zip(labels, groups)}
        self.assertEqual(reprice.group_masks(labels, offers), {
            group: sum(1 << i for i, name in enumerate(groups) if name == group)
            for group in ("left", "top", "right")})

    def test_wide_removal_ties_keep_the_first_receiver_in_detail(self):
        labels = list(range(4097, 0, -1))
        offers = {k: (9, "") for k in labels}
        offers[4097] = offers[2] = (9, "A")
        offers[1] = (9, "B")
        groups = reprice.group_masks(labels, offers)
        original = {0: (1 << len(labels)) - 1}
        changes = {"base": {}, "no_a": {"A": None}, "no_b": {"B": None}}
        high = 1 << 4096
        # Only the middle query loses all winners when A leaves. The others
        # retain a tie in B or a receiver with no group.
        rows = [(1, high | 1, []), (2, high | (high >> 1) | 1, [high]),
                (3, (high >> 2) | 1, [])]
        masks, indices = reprice.edited(groups, changes, original)
        for cache in (None, reprice.base_cache(rows, len(labels), original.values())):
            summary = reprice.GroupSummary(rows, labels, offers, groups, original, cache)
            self.assertEqual(list(summary.evaluate(rows, original, changes))[1:], [
                ("base", 0, 3, 0, 0, 0, 0), ("no_a", 0, 2, 1, 0, 0, 1),
                ("no_b", 0, 3, 0, 0, 0, 0)])
            scores = reprice.score(rows, masks, original.values(), cache)
            details = reprice.details(scores, indices, labels, offers, changes)
            self.assertEqual([r[4] for r in details if r[0] == "base"], [4097] * 3)

    def test_removal_keeps_all_tied_alternatives_until_they_expire(self):
        # A wins at every cutoff. Of the tied runners-up at distance one,
        # only the second survives cutoff 2. Both are gone by cutoff 4.
        fees = b"label\tfee\tgroup\n0\t9\tA\n1\t1\tB\n2\t3\tB\n3\t5\tC\n4\t7\tD\n"
        labels = list(range(5))
        offers, original = maskplan.prices(fees, labels, set(), [8, 0, 6, 2, 4, 9])
        groups = reprice.group_masks(labels, offers)
        rows = [(17, 0b11111, [0b10110, 0b11000])]
        changes = reprice.scenarios(HEADER + b"drop\tA\t-\n", offers)
        minimum = reprice.compatibility.minimum
        cache = reprice.base_cache(rows, len(labels), original.values())
        with mock.patch.object(reprice.compatibility, "minimum", wraps=minimum) as search:
            summary = reprice.GroupSummary(rows, labels, offers, groups, original, cache)
        self.assertEqual([call.args[1] for call in search.call_args_list if call.args[1]],
                         [0b11110, 0b11000, 0b10000])
        result = list(summary.evaluate(rows, original, changes))
        self.assertEqual({r[1]: (r[-2], r[-1]) for r in result if r[0] == "drop"},
                         {0: (0, 1), 2: (0, 1), 4: (0, 2), 6: (0, 3),
                          8: (1, 0), 9: (1, 0)})

    def test_removal_changes_winning_group_and_resets_between_rows(self):
        fees = b"label\tfee\tgroup\n0\t1\tA\n1\t4\tB\n2\t7\tC\n"
        labels = [0, 1, 2]
        offers, original = maskplan.prices(fees, labels, set(), [0, 2, 6])
        groups = reprice.group_masks(labels, offers)
        changes = reprice.scenarios(HEADER + b"first\tA\t-\nsecond\tB\t-\nthird\tC\t-\n", offers)
        # After A leaves, its former alternative B must itself be excluded
        # when pricing removal of B. The next row has a different order.
        rows = [(0, 7, [2, 4]), (1, 7, [4, 2]), (2, 7, [4]), (3, 0, [])]
        masks, indices = reprice.edited(groups, changes, original)
        expected = list(reprice.summarize(reprice.score(rows, masks, original.values()), indices))
        for cache in (None, reprice.base_cache(rows, len(labels), original.values())):
            summary = reprice.GroupSummary(rows, labels, offers, groups, original, cache)
            self.assertEqual(list(summary.evaluate(rows, original, changes)), expected)

    def test_shared_conflicts_across_batch_boundaries(self):
        # Adjacent queries share masks at different depths. The final batch
        # is uneven, and an empty row breaks sharing in the middle batch.
        rng = random.Random(668)
        width = 2053
        masks = [rng.getrandbits(width) for _ in range(37)]
        rows = []
        for i in range(69):
            repeated = [masks[0]] * (7 + i % 3) + [masks[1 + i // 8]] * 5
            repeated += [masks[10 + i // 4]] * (1 + i % 4)
            if i == 32:
                repeated = []
            if i == 68:
                repeated = [masks[0]] * 2048 + [masks[1]] * 3
            rows.append((100 - i, rng.getrandbits(width), list(enumerate(repeated))))
        plan = maskplan.Plan(maskplan.encode(bytes(128), range(width), rows))
        actual = list(reprice.costs(plan))
        self.assertEqual(len(rows), len(actual))
        for (key, pc, conflicts), (label, eligible, planes) in zip(rows, actual):
            expected = reprice.compatibility.distances((bits, 1) for _, bits in conflicts)
            self.assertEqual((key, pc, expected), (label, eligible, planes))

    def test_local_sums_survive_an_unrelated_neighbor(self):
        # There is no mask common to all 32 rows. Each group of eight
        # repeats its own contribution, with one extra cell on odd rows.
        rows = [(i, 1, [(c, 1 << (i // 8)) for c in range(3 + i % 2)]) for i in range(32)]
        plan = maskplan.Plan(maskplan.encode(bytes(128), range(2048), rows))
        add = reprice.compatibility.distances
        terms = []

        def counted(weights, initial=()):
            batch = list(weights)
            terms.extend(batch)
            return add(batch, initial)

        with mock.patch.object(reprice.compatibility, "distances", counted):
            self.assertEqual(len(list(reprice.costs(plan))), len(rows))
        self.assertLess(sum(weight for _, weight in terms), sum(len(c) for _, _, c in rows))

    def test_repeat_pricing(self):
        self.check_session(None)

    def check_session(self, gpu):
        plan = maskplan.Plan(tiny())
        cutoffs = [0, 4, 5, 9]
        offers, original = maskplan.prices(FEES, plan.receivers, set(), cutoffs)
        with reprice.prepare(plan, FEES, cutoffs, gpu) as evaluate:
            with self.assertRaises(ValueError):
                evaluate(HEADER + b"invalid\tmissing\t1")
            for data in (CHANGES, HEADER + b"none\tA\t-\nnone\tB\t-", CHANGES):
                changes = reprice.scenarios(data, offers)
                masks, indices = reprice.filters(plan.receivers, offers, changes, original)
                scores = list(reprice.cpu(plan, masks))
                self.assertEqual(list(evaluate(data)), list(reprice.summarize(scores, indices)))
                expected = reprice.details(scores, indices, plan.receivers, offers, changes)
                self.assertEqual(list(evaluate(data, detail=True)), list(expected))
        with self.assertRaisesRegex(RuntimeError, "closed"):
            evaluate(CHANGES)

    def test_resident_limits(self):
        plan = maskplan.Plan(tiny())
        for cutoffs in ([], [-1]):
            with self.assertRaises(ValueError), reprice.prepare(plan, FEES, cutoffs):
                self.fail("invalid cutoffs")
        for budget in (0, -1, 1.5, True):
            with self.assertRaisesRegex(ValueError, "CPU distance"), \
                    reprice.prepare(plan, FEES, [0], cpu_mib=budget):
                self.fail("invalid budget")
        plan.count = 100000
        with self.assertRaisesRegex(ValueError, "resident CPU"), reprice.prepare(plan, FEES, [0]):
            self.fail("excessive CPU plan")
        with self.assertRaisesRegex(ValueError, "resident GPU"), maskgpu.resident(plan, "unused"):
            self.fail("excessive GPU plan")

    def test_only_a_sole_winning_group_needs_a_replacement(self):
        # Dropping A loses the two tied winners for query 7. Query 8 keeps
        # a winner from B and query 9 loses its only eligible receiver.
        data = maskplan.encode(bytes(128), [53, 19, 32, 17], [
            (7, 15, [(0, 12), (1, 8)]), (8, 15, []), (9, 1, []), (10, 0, [])])
        plan = maskplan.Plan(data)
        sweep = HEADER + b"left\tA\t-\nright\tB\t-\n"
        with reprice.prepare(plan, FEES, [0]) as evaluate:
            with mock.patch.object(reprice, "score", side_effect=AssertionError):
                self.assertEqual(list(evaluate(sweep))[1:], [
                    ("base", 0, 3, 0, 0, 1, 0),
                    ("left", 0, 1, 1, 0, 2, 1),
                    ("right", 0, 3, 0, 0, 1, 0)])
                with mock.patch.object(reprice.compatibility, "minimum", side_effect=AssertionError):
                    self.assertEqual(list(evaluate(HEADER + b"again\tA\t-"))[-1],
                                     ("again", 0, 1, 1, 0, 2, 1))

    def test_group_summaries_match_complete_search(self):
        rng = random.Random(482)
        width = 69
        rows = [(i, rng.getrandbits(width), [(c, rng.getrandbits(width))
                 for c in range(i % 17)]) for i in range(41)]
        rows.append((41, 1 << 68, [(c, 1 << 68) for c in range(2051)]))
        plan = maskplan.Plan(maskplan.encode(bytes(128), range(width), rows))
        fees = "label\tfee\tgroup\n" + "".join(
            "%d\t%d\t%s\n" % (i, 2 * (i % 6), ("A", "B", "", "C")[i % 4])
            for i in range(width))
        cuts = [13, 0, 9, 1, 9, 2, 3, 11, 15]
        offers, original = maskplan.prices(fees.encode(), plan.receivers, set(), cuts)
        sweep = HEADER + b"drop\tA\t-\nraise\tC\t15\ncut\tB\t3\nagain\tC\t15\n"
        for mode in ("cached", "uncached", "fallback"):
            patches = {"return_value": None} if mode == "uncached" else {"wraps": reprice.base_cache}
            budget = (1 << 30) if mode == "fallback" else 50000
            with mock.patch.object(reprice, "base_cache", **patches), \
                    mock.patch.object(reprice, "group_budget", return_value=budget), \
                    reprice.prepare(plan, fees.encode(), cuts) as evaluate:
                for data in (sweep, HEADER, CHANGES, HEADER + b"raise\tA\t99", sweep):
                    changes = reprice.scenarios(data, offers)
                    masks, indices = reprice.filters(plan.receivers, offers, changes, original)
                    scores = list(reprice.cpu(plan, masks))
                    self.assertEqual(list(evaluate(data)), list(reprice.summarize(scores, indices)))
                    details = reprice.details(scores, indices, plan.receivers, offers, changes)
                    self.assertEqual(list(evaluate(data, detail=True)), list(details))

    def test_cached_base_survives_edits(self):
        plan = maskplan.Plan(tiny())
        rows = list(reprice.costs(plan))
        baseline = [15, 3, 3, 0]
        cache = reprice.base_cache(rows, 4, baseline)
        self.assertIsNotNone(cache)
        for masks in ([15, 3, 0, 2, 8], [15, 3, 0, 4], [15, 3, 0, 2, 8]):
            self.assertEqual(list(reprice.score(rows, masks, baseline, cache)),
                             list(reprice.cpu(plan, masks)))
        with self.assertRaisesRegex(ValueError, "base receiver"):
            list(reprice.score(rows, [15, 1, 0], baseline, cache))
        self.assertIsNone(reprice.base_cache(rows, 1 << 29, baseline))

    @unittest.skipUnless(os.environ.get("RATNES_MASK_GPU"), "requires an OpenCL GPU")
    def test_resident_opencl(self):
        self.check_session(os.environ["RATNES_MASK_GPU"])

    def test_independent_edits_and_ties(self):
        plan = maskplan.Plan(tiny())
        offers, original = maskplan.prices(FEES, plan.receivers, set(), [5, 0, 9])
        changes = reprice.scenarios(CHANGES, offers)
        masks, pairs = reprice.filters(plan.receivers, offers, changes, original)
        self.assertLess(len(masks), len(pairs))
        for (name, cutoff), i in pairs.items():
            expected = 0
            for j, label in enumerate(plan.receivers):
                price, group = offers[label]
                new = changes[name].get(group, price)
                if new is not None and new >= cutoff:
                    expected |= 1 << j
            self.assertEqual(masks[i], expected)
        scores = dict(reprice.cpu(plan, masks))
        self.assertEqual(scores[100][pairs["base", 5]], (2, 0, 2, 2))
        self.assertEqual(scores[100][pairs["boost", 5]], (0, 3, 1, 4))
        self.assertEqual(scores[100][pairs["cheap", 5]], (None, -1, 0, 0))
        self.assertEqual(scores[101][pairs["cheap", 0]], (0, 0, 1, 1))
        self.assertEqual(scores[101][pairs["without", 0]], (None, -1, 0, 0))

    def test_input_validation(self):
        offers, _ = maskplan.prices(FEES, [53, 19, 32, 17], set(), [0])
        self.assertIsNone(reprice.scenarios(HEADER + b"ok\tA\t-", offers)["ok"]["A"])
        for line in (b"base\tA\t1", b"1\tA\t4", b"ok\tbad\t12", b"ok\tA\t-2", b"ok\tA",
                     b"ok\tA\t0\nok\tA\t4", b"ok\t\t3", b"ok\tA\t"):
            with self.assertRaises(ValueError, msg=line):
                reprice.scenarios(HEADER + line, offers)

    def test_reuse_with_additions_and_removing_all_best_choices(self):
        rng = random.Random(3234)
        for width in (1, 8, 65, 180):
            plan, _, _ = vectors(width)
            offers = {j: (rng.randrange(5), str(j % 7)) for j in plan.receivers}
            cutoffs = [3, 8, 0, 1, 2]
            original = {c: sum(1 << j for j, (p, _) in offers.items() if p >= c)
                        for c in cutoffs}
            variants = {"base": {}}
            for n in range(32):
                variants[n] = {g: rng.choice([0, 2, 3, 8, None]) for _, g in offers.values()
                               if rng.randrange(4) == 0}
            masks, _ = reprice.filters(plan.receivers, offers, variants, original)
            self.assertEqual(list(reprice.cpu(plan, masks, original.values())),
                             list(reprice.cpu(plan, masks)))

    def test_shared_counts_across_batches_and_retained_ties(self):
        # Three winners in the first batch. Dropping the loser changes only
        # the eligible count, then removing the first winner changes the tie.
        rows = [(i, 15, [(j, 15) for j in range(i + 1)] + [(40, 8)]) for i in range(32)]
        rows.extend([(32, 15, []), (33, 3, [(7, 1)]), (34, 0, [(7, 8)])])
        plan = maskplan.Plan(maskplan.encode(bytes(128), range(4), rows))
        scores = dict(reprice.cpu(plan, [15, 7, 6, 8], [15]))
        for i in range(32):
            self.assertEqual(scores[i], [(i + 1, 0, 3, 4), (i + 1, 0, 3, 3),
                                         (i + 1, 1, 2, 2), (i + 2, 3, 1, 1)])
        self.assertEqual(scores[32][0], (0, 0, 4, 4))
        self.assertEqual(scores[33][0], (0, 1, 1, 2))
        self.assertEqual(scores[34], [(None, -1, 0, 0)] * 4)

    def test_cli_reports_and_pin(self):
        with tempfile.TemporaryDirectory() as d:
            files = [Path(d) / f for f in ("test.mask", "fees.tsv", "changes.tsv")]
            for path, data in zip(files, (tiny(), FEES, CHANGES)):
                path.write_bytes(data)
            args = [sys.executable, "-B", reprice.__file__, *files, "--cutoff", "5",
                    "--cutoff", "9", "--expect", hashlib.sha256(tiny()).hexdigest()]
            summary = subprocess.check_output(args, text=True).splitlines()
            self.assertEqual(len(summary), 11)
            self.assertEqual(summary[1], "base\t5\t1\t0\t1\t1\t2")
            self.assertEqual(summary[2], "base\t9\t0\t0\t0\t3\t0")
            details = subprocess.check_output(args + ["--details"], text=True).splitlines()
            self.assertEqual(len(details), 31)
            self.assertIn("base\t5\t100\t2\t53\t8\t2\t2", details)
            self.assertIn("combo\t5\t100\t2\t17\t6\t0\t1", details)
            self.assertIn("boost\t9\t100\t0\t\t\t\t0", details)
            files[2].write_bytes(HEADER + b"a\tA\t-\nb\tB\t-")
            removed = subprocess.check_output(args, text=True).splitlines()
            self.assertEqual(removed[3:5], ["a\t5\t0\t0\t0\t3\t0", "a\t9\t0\t0\t0\t3\t0"])
            self.assertEqual(removed[5], "b\t5\t1\t0\t1\t1\t2")
            files[0].write_bytes(tiny() + b"x")
            bad = subprocess.run(args, text=True, capture_output=True)
            self.assertEqual(bad.returncode, 2)
            self.assertIn("digest mismatch", bad.stderr)
            self.assertEqual(bad.stdout, "")


def vectors(width):
    rng = random.Random(8157 + width)
    all_bits = (1 << width) - 1
    shared = rng.getrandbits(width)
    options = [shared, all_bits, rng.getrandbits(width), rng.getrandbits(width)]
    records = [(1, all_bits, [(i, shared) for i in range(2051)])]
    for key in range(2, 9):
        cells = [(i, shared if i < 27 else rng.choice(options)) for i in range(24 * key)]
        records.append((key, rng.getrandbits(width), cells))
    masks = [0, 1, 1 << (width - 1), all_bits, rng.getrandbits(width)]
    plan = maskplan.Plan(maskplan.encode(bytes(128), range(width), records))
    return plan, masks, records


class PackedScores(unittest.TestCase):
    def test_distance_width_covers_each_power_of_two(self):
        for n in [0, 1, 2, 3, 7, 8, 255, 256, 511, 512, 1023, 1024, 2047, 2048, 2051]:
            conflicts = [(j, 1) for j in range(n)]
            raw = maskplan.encode(bytes(128), [0], [(1, 1, []), (2, 1, conflicts)])
            plan = maskplan.Plan(bytes(raw))
            bits = maskgpu.distance_bits(plan)
            self.assertEqual(bits, max(1, n.bit_length()))
            rows = list(maskgpu.queries(plan))
            _, _, shared = maskgpu.packed(rows[1:], plan.masks, 128, bits)
            self.assertEqual(len(shared), bits * 512)
            self.assertEqual(sum(shared[j * 512] << j for j in range(bits)), n)
            if bits > 1:
                with self.assertRaisesRegex(ValueError, "distance width"):
                    maskgpu.packed(rows, plan.masks, 128, bits - 1)

    def test_distance_sizing_keeps_validation(self):
        view = memoryview(bytearray(tiny())).toreadonly()
        self.assertEqual(maskgpu.distance_bits(maskplan.Plan(view)), maskgpu.BITS)
        with self.assertRaisesRegex(ValueError, "truncated"):
            maskgpu.distance_bits(maskplan.Plan(bytes(tiny()[:-1])))
        plan = maskplan.Plan(bytes(tiny()) + b"x")
        self.assertEqual(maskgpu.distance_bits(plan), 2)
        with self.assertRaisesRegex(ValueError, "trailing"):
            list(maskgpu.queries(plan))
        for bits in (0, maskgpu.BITS + 1):
            with self.assertRaisesRegex(ValueError, "distance width"):
                maskgpu.shape(1, 1, 1, bits)

    def test_exact_resident_storage_limit(self):
        plan = maskplan.Plan(bytes(tiny()))
        words, _ = maskgpu.shape(4, len(plan.masks), 1)
        size = 4 * (words * len(plan.masks) + plan.count * (1 + words * 2))
        with mock.patch.object(maskgpu, "RESIDENT", size - 1):
            with self.assertRaisesRegex(ValueError, "resident GPU"), maskgpu.resident(plan, "test"):
                self.fail("one byte over capacity")
        with mock.patch.object(maskgpu, "RESIDENT", size), \
                mock.patch.object(maskgpu, "setup", return_value=(object(), None)) as setup, \
                mock.patch.object(maskgpu, "save_batches", return_value=[]) as save, \
                maskgpu.resident(plan, "test"):
            self.assertEqual(setup.call_args[0][-1], 2)
            self.assertEqual(save.call_args[0][-1], 2)

    @unittest.skipUnless(os.environ.get("RATNES_MASK_GPU"), "requires an OpenCL GPU")
    def test_narrow_resident_and_streamed_carries(self):
        device = os.environ["RATNES_MASK_GPU"]
        for n in (1, 7, 8, 511, 512, 951, 1024, 2048):
            # Carry from shared conflicts into the last allocated bit.
            rows = [(i, 7, [(j, 7) for j in range(i)]) for i in (n - 1, n)]
            plan = maskplan.Plan(bytes(maskplan.encode(bytes(128), range(3), rows)))
            self.assertEqual(maskgpu.distance_bits(plan), n.bit_length())
            masks = [0, 1, 6, 7]
            want = list(reprice.cpu(plan, masks))
            self.assertEqual(list(maskgpu.gpu(plan, masks, device)), want)
            with maskgpu.resident(plan, device) as run:
                self.assertEqual(list(run(masks)), want)

    def test_device_keeps_the_encoded_pc_index(self):
        raw = maskplan.encode(bytes(128), [14, 32, 33],
                              [(4, 3, []), (5, 4, [(7, 3)]), (9, 3, [])])
        # Equal masks at different offsets are legal. The index travels
        # with the query, while the CPU interface returns the actual mask.
        offset = len(raw) - len(maskplan.Plan(raw).body)
        raw[offset - 1] = 3
        plan = maskplan.Plan(raw)
        self.assertEqual(plan.masks, [3, 3])
        self.assertEqual(list(maskgpu.queries(plan)), [(4, 0, {}), (5, 1, {0: 1}), (9, 0, {})])
        self.assertEqual(list(plan.weights()), [(4, 3, {}), (5, 3, {0: 1}), (9, 3, {})])
        struct.pack_into("<I", raw, offset + maskplan.QUERY.size + 8, 2)
        with self.assertRaisesRegex(ValueError, "invalid query"):
            list(maskgpu.queries(plan))

    def test_dense_and_sparse_shared_counts_pack_identically(self):
        rows = [(i, 0, {0: 3, 1: i % 7 + 1, 3: 10}) for i in range(16)]
        masks = [15, 2, 6, 8]
        expected = maskgpu.packed(rows, masks, 128)
        for extra in (44, 45, 4096):
            with self.subTest(extra=extra):
                self.assertEqual(maskgpu.packed(rows, masks + [0] * extra, 128), expected)

    def test_final_row_reduces_common_weights(self):
        masks = [15, 5, 6, 8]
        rows = [(k, 0, {2: 6, 1: 3, 3: 1}) for k in range(63)]
        rows.append((63, 0, {1: 2, 2: 1}))
        original = [weights.copy() for _, _, weights in rows]
        common, planes = maskplan.shared(rows, masks)
        self.assertEqual(common, {1: 2, 2: 1})
        self.assertEqual(planes, [6, 5])
        offsets, terms, initial = maskgpu.packed(rows, masks, 128)
        # Subtracting the common sum leaves five copies of mask 2,
        # one each of masks 1 and 3, and an empty final row.
        self.assertEqual(terms, struct.pack("<4I", 2, (2 << 28) | 2, 1, 3) * 63)
        self.assertEqual(offsets, struct.pack("<65I", *range(0, 253, 4), 252))
        self.assertEqual(initial, maskgpu.bitsets(planes + [0] * (maskgpu.BITS - 2), 128))
        self.assertEqual(original, [weights for _, _, weights in rows])

    def test_residual_bits_preserve_mask_order_at_small_counts(self):
        masks = [1, 2, 4, 8]
        rows = [(n, 0, {3: 2 + n, 2: 3, 0: n % 4 + 1, 1: 4 - n % 4})
                for n in range(16)]
        offsets, terms, _ = maskgpu.packed(rows, masks, 128)
        expected = []
        starts = [0]
        for _, _, weights in rows:
            for i, count in weights.items():
                left = count - min(w[i] for _, _, w in rows)
                expected.extend((bit << 28) | i for bit in range(maskgpu.BITS)
                                if left & (1 << bit))
            starts.append(len(expected))
        self.assertEqual(offsets, struct.pack("<17I", *starts))
        self.assertEqual(terms, struct.pack("<%dI" % len(expected), *expected))

    def test_no_common_mask_after_last_intersection(self):
        rows = [(0, 0, {1: 3, 2: 4}), (1, 0, {2: 5}), (2, 0, {1: 1})]
        masks = [7, 5, 6]
        self.assertEqual(maskplan.shared(rows[:2], masks), ({2: 4}, [0, 0, 6]))
        self.assertEqual(maskplan.shared(rows, masks), ({}, []))
        self.assertEqual(maskplan.shared(rows + [(3, 0, {})], masks), ({}, []))

    def test_resident_summary_reuse_and_eviction(self):
        plan = maskplan.Plan(tiny())
        calls = []

        def reduce_masks(q, size, words, masks, pcs, costs, filters, cuts, width, start):
            chosen = [int.from_bytes(filters[i:i + 4 * words], "little")
                      for i in range(0, len(filters), 4 * words)]
            self.assertEqual(len(chosen), cuts)
            calls.append(chosen)
            return b"".join(maskgpu.COUNTS.pack(*row, 0, 0, 0)
                            for row in expected(chosen))

        def expected(chosen):
            indices = {("edit", i): i for i in range(len(chosen))}
            report = reprice.summarize(reprice.cpu(plan, chosen), indices)
            self.assertEqual(next(report), reprice.SUMMARY)
            return [list(row[2:]) for row in report]

        with mock.patch.object(maskgpu, "SUMMARY_CACHE", 3 * (8 * 128 + 512)), \
                mock.patch.object(maskgpu, "setup", return_value=(object(), None)), \
                mock.patch.object(maskgpu, "save_batches", return_value=[(range(3), 0, 0)]), \
                mock.patch.object(maskgpu, "upload", side_effect=lambda q, stack, data: data), \
                mock.patch.object(maskgpu, "scan", side_effect=reduce_masks), \
                maskgpu.resident(plan, "test") as run:
            for chosen in ([1, 2, 1], [3, 2], [1, 4, 1], [4, 1], [2, 3], [0, 1, 2, 3]):
                rows = run(chosen, summary=True)
                self.assertEqual(rows, expected(chosen))
                rows[0][0] = 123456
            self.assertEqual(calls, [[1, 2], [3], [4], [2], [0, 1, 2, 3]])
            for invalid in ([], [-1], [16], [3, 16]):
                with self.assertRaises(ValueError):
                    run(invalid, summary=True)
            with mock.patch.object(maskgpu, "scan", return_value=b""):
                with self.assertRaisesRegex(RuntimeError, "incomplete GPU summary"):
                    run([9, 1], summary=True)
            self.assertEqual(run([9, 1], summary=True), expected([9, 1]))
            self.assertEqual(calls[-1], [9])
        with self.assertRaisesRegex(RuntimeError, "closed"):
            run([3], summary=True)

    def test_propagation_matches_scalar(self):
        for width in (1, 31, 32, 33, 4096, 4097):
            plan, filters, records = vectors(width)
            words, _ = maskgpu.shape(width, len(plan.masks), len(filters))
            self.assertGreaterEqual(words * 32, width)
            rows = list(maskgpu.queries(plan))
            offsets, terms, initial = maskgpu.packed(rows, plan.masks, words)
            offsets = [n for n, in struct.iter_unpack("<I", offsets)]
            terms = [n for n, in struct.iter_unpack("<I", terms)]
            planes = [int.from_bytes(initial[i:i + 4 * words], "little")
                      for i in range(0, len(initial), 4 * words)]
            scores = dict(reprice.cpu(plan, filters))
            for r, (key, pc, cells) in enumerate(records):
                weights = terms[offsets[r]:offsets[r + 1]]
                for i in {0, width // 2, width - 1}:
                    value = sum((m >> i & 1) << k for k, m in enumerate(planes))
                    value += sum((plan.masks[t & 0x0fffffff] >> i & 1) << (t >> 28)
                                 for t in weights)
                    self.assertEqual(value, sum(m >> i & 1 for _, m in cells))
                for i, mask in enumerate(filters):
                    result = next(row for k, _, row in plan.rank({0: mask}) if k == key)
                    first = (result.winners & -result.winners).bit_length() - 1
                    self.assertEqual(scores[key][i], (result.distance, first,
                                                      maskplan.count(result.winners),
                                                      maskplan.count(mask & pc)))

    def test_limits_and_empty_terms(self):
        plan = maskplan.Plan(tiny())
        row = list(maskgpu.queries(plan))[1]
        offsets, terms, shared = maskgpu.packed([row], plan.masks, 128)
        self.assertEqual((offsets, terms), (bytes(8), bytes(4)))
        self.assertFalse(any(shared))
        for shape in [(0, 1, 1), (1, 0, 1), (1, 1, 0), (1 << 26, 33, 1)]:
            with self.assertRaises(ValueError):
                maskgpu.shape(*shape)
        for mask in (16, -1):
            with self.assertRaises(ValueError):
                list(maskgpu.gpu(plan, [mask], "unused"))

    def test_device_response_format(self):
        rows = [(3, 0, {})]
        missing = struct.pack("<4I", 0xffffffff, 0xffffffff, 0, 0)
        tied = struct.pack("<4I", 2051, 3, 2, 2)
        self.assertEqual(list(maskgpu.unpack(missing + tied, rows, 2, 8)),
                         [(3, [(None, -1, 0, 0), (2051, 3, 2, 2)])])
        for data in (b"", bytes(16), struct.pack("<4I", 2052, 0, 1, 1),
                     struct.pack("<4I", 2, 8, 1, 1), struct.pack("<4I", 2, 6, 3, 1)):
            with self.assertRaises(RuntimeError):
                list(maskgpu.unpack(data, rows, 1, 8))

    def test_summary_reduction(self):
        def counts(*fields):
            return maskgpu.COUNTS.pack(*fields)
        edge = counts(1, 1, 1, 1, 2052, 0, 0, 0)
        empty = counts(0, 0, 0, 4, 0, 0, 0, 0)
        parts = [(range(4), edge + empty), (range(4), empty + edge)]
        self.assertEqual(maskgpu.accumulate(parts, 2), [[1, 1, 1, 5, 2052]] * 2)
        for invalid in (b"", edge + empty, counts(1, 1, 1, 1, 2053, 0, 0, 0),
                        counts(1, 1, 1, 1, 2, 0, 0, 0), counts(4, 0, 0, 0, 0, 1, 0, 0),
                        counts(4, 0, 0, 0, 0, 0, 0, 1), counts(4, 1, 0, 0, 1, 0, 0, 0)):
            with self.assertRaisesRegex(RuntimeError, "GPU summary"):
                maskgpu.accumulate([(range(4), invalid)], 1)

    @unittest.skipUnless(os.environ.get("RATNES_MASK_GPU"), "requires an OpenCL GPU")
    def test_opencl(self):
        device = os.environ["RATNES_MASK_GPU"]
        for width in (1, 32, 33, 4096, 4097, 32993):
            plan, masks, _ = vectors(width)
            cpu = list(reprice.cpu(plan, masks))
            self.assertEqual(list(reprice.ranks(plan, masks, device)), cpu)
            indices = {("check", i): i for i in range(len(masks))}
            totals = maskgpu.totals(plan, masks, device)
            self.assertEqual(list(reprice.report(totals, indices)),
                             list(reprice.summarize(cpu, indices)))
        plan = maskplan.Plan(maskplan.encode(bytes(128), [1], [(i, 1, []) for i in range(1025)]))
        self.assertEqual(list(reprice.ranks(plan, [0, 1], device)),
                         list(reprice.cpu(plan, [0, 1])))

    @unittest.skipUnless(os.environ.get("RATNES_MASK_GPU"), "requires an OpenCL GPU")
    def test_multibatch_resident(self):
        records = [(i, 15 if i < 1024 else 1, [(j, 15) for j in range(i % 5)]) for i in range(1025)]
        plan = maskplan.Plan(maskplan.encode(bytes(128), range(4), records))
        with maskgpu.resident(plan, os.environ["RATNES_MASK_GPU"]) as run:
            for masks in ([0, 1, 15], [8], [15, 8, 3, 15], [0, 1, 15]):
                indices = {("test", i): i for i in range(len(masks))}
                cpu = list(reprice.cpu(plan, masks))
                self.assertEqual(list(run(masks)), cpu)
                self.assertEqual(list(reprice.report(run(masks, summary=True), indices)),
                                 list(reprice.summarize(cpu, indices)))
        with self.assertRaisesRegex(RuntimeError, "closed"):
            run([1])

    @unittest.skipUnless(os.environ.get("RATNES_MASK_GPU"), "requires an OpenCL GPU")
    def test_resident_many_filters(self):
        # A wide price edit needs smaller scratch batches than the original
        # propagation. Make offsets observable in both the PC and cost masks.
        records = [(i, 1023 ^ (1 << (i % 10)), [(0, i), (1, 1023 - i)])
                   for i in range(130)]
        plan = maskplan.Plan(maskplan.encode(bytes(128), range(10), records))
        active = list(range(701))
        with mock.patch.object(maskgpu, "LIMIT", 1 << 20):
            saved = maskgpu.shape(10, len(plan.masks), 1)[1]
            scan = maskgpu.shape(10, len(plan.masks), len(active))[1]
            self.assertLess(scan, saved)
            self.assertLess(saved, plan.count)
            cpu = list(reprice.cpu(plan, active))
            indices = {("test", i): i for i in active}
            with maskgpu.resident(plan, os.environ["RATNES_MASK_GPU"]) as run:
                self.assertEqual(list(run(active)), cpu)
                self.assertEqual(list(reprice.report(run(active, summary=True), indices)),
                                 list(reprice.summarize(cpu, indices)))
                self.assertEqual(list(run([3])), list(reprice.cpu(plan, [3])))
