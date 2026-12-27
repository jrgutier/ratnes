import contextlib
import io
import random
import unittest

from tools.liftcheck import motion


def brute_force(caps, edges, width):
    """Relax literal integer inequalities, in the original units.

    Try a full period of smaller displacements too. Moving one more period
    to the left only makes the inequality easier to satisfy.
    """
    prices = {}
    for u, f, limit in caps:
        key = u, f
        prices[key] = min(limit, prices.get(key, limit))
    nodes = {u for u, _ in prices} | {v for _, v, _, _ in edges}
    for _ in range(len(nodes) * width + 1):
        out = prices.copy()
        for (u, f), value in prices.items():
            for x in range(f - width + 1, f + 1):
                carry, r = divmod(x, width)
                cap = value - carry * width
                out[u, r] = min(cap, out.get((u, r), cap))
            for src, v, limit, credit in edges:
                if src == u:
                    for d in range(limit - width + 1, limit + 1):
                        carry, r = divmod(f + d, width)
                        cap = value + credit - carry * width
                        out[v, r] = min(cap, out.get((v, r), cap))
        if out == prices:
            return {u: tuple(out[u, f] for f in range(width))
                    for u, r in out if r == 0}
        prices = out
    raise ValueError("impossible")


class MotionTests(unittest.TestCase):
    def test_sparse_constraints_and_wrap(self):
        caps = [(10, 3, 7), (10, 3, 5), (10, 1, 3), (13, 0, -1)]
        self.assertEqual(motion.ceilings(caps, [], 5), {
            10: (3, 3, 5, 5, 8), 13: (-1, 4, 4, 4, 4)})
        self.assertEqual(motion.requirements(caps, [], 5), {
            10: (2, 3, 3, 7, 7), 13: (-1, -1, -1, -1, -1)})
        self.assertEqual(motion.ceilings([], [(0, 0, 3, 0)]), {})

    def test_negative_and_multiple_carries(self):
        graph = [(1, 2, 10, 1), (1, 3, -11, 3)]
        prices = motion.ceilings([(1, 3, 0)], graph, 4)
        self.assertEqual(prices[2], (-11, -11, -7, -7))
        self.assertEqual(prices[3], (11, 15, 15, 15))
        for start, end, delta, credit in graph:
            for f in range(4):
                for d in range(-17, delta + 1):
                    q, j = divmod(f + d, 4)
                    self.assertLessEqual(prices[end][j] + 4 * q, prices[start][f] + credit)

    def test_cycles(self):
        # An exact-speed cycle shifts by an odd number of subpixels.
        graph = [(0, 1, 5, 0), (1, 0, -2, 3)]
        self.assertEqual(motion.ceilings([(0, 7, 7)], graph, 8)[0], tuple(range(8)))
        bad = [(4, 5, 17, 1), (5, 4, -15, 0)]
        self.assertEqual(motion.ceilings([(1, 0, 0)], bad, 1), {1: (0,)})
        with self.assertRaisesRegex(ValueError, "cycle"):
            motion.ceilings([(1, 0, 0)], bad + [(1, 4, 0, 1)], 2)
        with self.assertRaisesRegex(ValueError, "cycle"):
            motion.requirements([(1, 0, 0)], bad + [(5, 1, 0, 1)], 2)
        with self.assertRaisesRegex(ValueError, "cycle"):
            motion.ceilings([(0, 0, 0)], [(0, 0, 1, 0)])

    def test_aligned_grid_matches_literal_phases(self):
        for stride in (2, 4, 8):
            graph = [(0, 1, 2 * stride, 3), (1, 2, -stride, 1),
                     (2, 1, stride, 0), (0, 2, stride, 5)]
            caps = [(0, stride - 1, 6), (0, 7, 10), (2, 7, 7)]
            self.assertEqual(motion.ceilings(caps, graph, 8), brute_force(caps, graph, 8))
            for u, row in motion.requirements([(2, 0, 5)], graph, 8).items():
                for f, limit in enumerate(row):
                    for extra in (-1, 0):
                        out = brute_force([(u, f, limit + extra)], graph, 8)
                        self.assertEqual(out[2][0] >= 5, extra == 0)

    def test_random_graphs(self):
        rng = random.Random(426)
        for _ in range(150):
            width = rng.randrange(1, 9)
            caps = [(rng.randrange(4), rng.randrange(width), rng.randrange(-9, 10))
                    for _ in range(rng.randrange(1, 5))]
            edges = [(rng.randrange(4), rng.randrange(4), rng.randrange(-7, 9), rng.randrange(7))
                     for _ in range(rng.randrange(1, 8))]
            try:
                expected = brute_force(caps, edges, width)
            except ValueError:
                with self.assertRaisesRegex(ValueError, "cycle"):
                    motion.ceilings(caps, edges, width)
            else:
                self.assertEqual(motion.ceilings(iter(caps), iter(edges), width), expected)

    def test_reverse_matches_forward_feasibility(self):
        # Include an exact-speed cycle and two ways to reach the goal.
        edges = [(0, 1, 8, 7), (1, 2, 1, 2), (2, 1, 0, 0), (0, 2, -1, 0)]
        goals = [(2, 0, 3), (2, 4, 8), (1, 2, -2)]
        needed = motion.requirements(goals, edges, 6)
        for u, limits in needed.items():
            for f, cap in enumerate(limits):
                for extra in (-1, 0):
                    prices = motion.ceilings([(u, f, cap + extra)], edges, 6)
                    valid = all(prices[v][r] >= x for v, r, x in goals if v in prices)
                    self.assertEqual(valid, extra == 0)

    def test_moving_boundary_preserves_credit(self):
        steps = [(i, i + 1, 16 * v, 640) for i, v in enumerate(range(17, 30, 2))]
        prices = motion.ceilings([(0, 255, 25088)], steps)
        self.assertEqual(motion.bands(prices[7], 128), [
            (0, 16, 26752), (16, 128, 27008), (128, 256, 26880)])
        # Round to one residual at every intermediate handoff instead.
        value = 24960
        for u, v, advance, credit in steps:
            caps = [(u, 127, value), (u, 255, value + 128)]
            moved = motion.ceilings(caps, [(u, v, advance, credit)])
            value = min(z for _, _, z in motion.bands(moved[v], 128))
        self.assertEqual(value, 26368)

    def test_cli_reports_only_the_affected_half(self):
        args = ["--base", "25088", "--credit", "640", "--quantum", "128",
                "--require", "27265"] + [str(16 * v) for v in range(17, 40, 2)]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            motion.main(args)
        self.assertEqual(out.getvalue().splitlines()[-3:], [
            "start\tbegin\tend\tshortfall", "0\t0\t128\t0", "0\t128\t256\t1"])

    def test_invalid_inputs(self):
        for cap in ((0, -1, 2), (0, 256, 2), (-1, 0, 2), (False, 0, 1), (0, 0, 1.0)):
            with self.assertRaises(ValueError):
                motion.ceilings([cap], [])
        for edge in ((0, -1, 1, 2), (1, 0, 0.5, 0), (1, 1, 1, True)):
            with self.assertRaises(ValueError):
                motion.requirements([], [edge])
        for width in (0, -1, True):
            with self.assertRaises(ValueError):
                motion.ceilings([], [], width)
        for quantum in (3, 0, -1):
            with self.assertRaises(ValueError):
                motion.bands((0, 0, 2, 2), quantum)
