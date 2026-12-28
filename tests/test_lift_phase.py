import contextlib
import io
from itertools import product
import random
import unittest

from tools.liftcheck import phase


def exhaustive(start, steps, charges, width):
    """Try every schedule, executing the moves on sets of signed positions."""
    best = None
    for schedule in product(charges, repeat=len(steps)):
        values = set(range(start[0], start[1] + 1))
        bounds = [start]
        for (a, b, left, right), (count, _) in zip(steps, schedule):
            moved = {v + d for v in values for d in range(a, b + 1)}
            stride = width // count
            cells = {v // stride for v in moved}
            values = {c * stride + r for c in cells for r in range(stride)}
            if min(values) < left or max(values) > right:
                break
            bounds.append((min(values), max(values)))
        else:
            cost = sum(price for count, price in schedule)
            counts = tuple(count for count, price in schedule)
            candidate = (cost, counts, tuple(bounds))
            if best is None or candidate < best:
                best = candidate
    return best


class Phase(unittest.TestCase):
    def test_three_retained_boundaries(self):
        # Positions 33..46, any starting fraction, at most 3.5 pixels per move.
        start = (33 * 256, 47 * 256 - 1)
        step = (-896, 896, 0, 80 * 256 - 1)
        p = phase.plan(start, [step] * 9)
        self.assertEqual((p.cost, p.counts), (3, (1, 1, 1, 2, 1, 2, 1, 2, 1)))
        self.assertEqual(phase.bands(p.bounds[4], 2), ((0, 127, 18, 62), (128, 255, 17, 61)))
        self.assertEqual(p.bounds[-1], (0, 20479))
        self.assertIsNone(phase.plan(start, [step] * 9, [(1, 0)]))
        self.assertIsNone(phase.plan(start, [step] * 10, [(256, 0)]))

    def test_exhaustive_small_instances(self):
        rng = random.Random(544)
        solved = set()
        for _ in range(230):
            width = rng.choice([3, 4, 6, 8])
            charges = [(n, rng.randrange(5)) for n in range(1, width + 1) if width % n == 0]
            rng.shuffle(charges)
            start = tuple(sorted([rng.randrange(-5, 3), rng.randrange(-2, 8)]))
            steps = []
            for i in range(rng.randrange(1, 5)):
                a = rng.randrange(-8, 5)
                steps.append((a, a + rng.randrange(6), -rng.randrange(5, 29), rng.randrange(4, 25)))
            result = phase.plan(start, iter(steps), iter(charges), width)
            solved.add(result is not None)
            self.assertEqual(result, exhaustive(start, steps, charges, width))
        self.assertEqual(solved, {False, True})

    def test_bands_occupy_only_intersecting_cells(self):
        for lo in range(-15, 12):
            for hi in range(lo, 15):
                for n in (1, 2, 4, 8):
                    actual = set()
                    for first, last, left, right in phase.bands((lo, hi), n, 8):
                        self.assertEqual(last - first + 1, 8 // n)
                        actual.update(x * 8 + f for x in range(left, right + 1)
                                      for f in range(first, last + 1))
                    wanted = {v for v in range(-16, 16)
                              if any(v // (8 // n) == w // (8 // n) for w in range(lo, hi + 1))}
                    self.assertEqual(actual, wanted)

    def test_zero_steps_and_repeated_choices(self):
        self.assertEqual(phase.plan((-1, 2), []), (0, (), ((-1, 2),)))
        p = phase.plan((0, 0), [(0, 0, 0, 3)], [(1, 5), (2, 2), (1, 2)], 4)
        self.assertEqual(p, (2, (1,), ((0, 0), (0, 3))))

    def test_same_cost_requires_lexicographic_preference(self):
        p = phase.plan((0, 0), [(1, 2, 0, 9), (0, 1, 0, 6)], [(4, 0), (2, 0), (1, 0)], 4)
        self.assertEqual(p.counts, (1, 2))
        self.assertEqual(p.bounds[-1], (0, 5))

    def test_long_chain(self):
        moves = [(1, 1, i, i) for i in range(1, 1501)]
        p = phase.plan((0, 0), moves, [(1, 0), (4, 2)], 4)
        self.assertEqual((p.cost, p.bounds[-1]), (3000, (1500, 1500)))

    def test_no_change_to_reported_bounds_after_merging(self):
        step = (-896, 896, -10000000, 10000000)
        p = phase.plan((0, 255), [step] * 1000)
        self.assertEqual(p.cost, 0)
        self.assertEqual(p.bounds[1], (-1024, 1279))
        self.assertEqual(p.bounds[-1], (-1024000, 1024255))

    def test_sufficient_endpoints_can_cross(self):
        steps = [(0, 0, -5, 8), (-1, 1, 1, 3)]
        for start in ((2, 2), (0, 1), (-2, 3)):
            costs = [(3, 3), (2, 1), (6, 5)]
            self.assertEqual(phase.plan(start, steps, costs, 6),
                             exhaustive(start, steps, costs, 6))

    def test_invalid_parameters(self):
        for choices in ([], [(3, 0)], [(0, 0)], [(1, -1)], [(False, 0)], [(2, 0.5)]):
            with self.assertRaises(ValueError):
                phase.plan((0, 0), [], choices, 8)
        for bounds in ((1, 0), (0, False), (0.0, 1)):
            with self.assertRaises(ValueError):
                phase.plan(bounds, [])
        for step in ((2, -1, 1, 2), (0, 1, 2, 1)):
            with self.assertRaises(ValueError):
                phase.plan((0, 0), [step])
        with self.assertRaises(ValueError):
            phase.bands((0, 0), 1, 0)

    def test_cli(self):
        command = "--start 8448 12031 --move -896 896 --window 0 20479 --steps 9".split()
        with contextlib.redirect_stdout(io.StringIO()) as out:
            phase.main(command)
        self.assertIn("cost\t3\n", out.getvalue())
        self.assertIn("8\t2\t128\t255\t3\t75\n", out.getvalue())
        with contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit) as status:
                phase.main(command + ["--counts", "1"])
        self.assertEqual(status.exception.code, 1)
        self.assertIn("no schedule", err.getvalue())
