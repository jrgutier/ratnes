import itertools
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

from tools.liftcheck import horizon, impact, separator


A, B, C, D, E, F = range(impact.GATE, impact.GATE + 6)


def routing(edges):
    return horizon.Routing({u: [v for v, _ in e] for u, e in edges.items()},
                           {u: [c for _, c in e] for u, e in edges.items()})


def failures(edges, requests, limits):
    """Enumerate simple paths. Removing cycles cannot increase the price."""
    todo = [((u,), n) for u, n in requests.items()]
    result = set()
    while todo:
        path, n = todo.pop()
        u = path[-1]
        if n > limits.get(u, n if u in edges else 0):
            result.add(path)
        todo.extend((path + (v,), n - c) for v, c in edges.get(u, ()) if c < n and v not in path)
    return result


def cheapest(paths, costs):
    prices = []
    for mask in itertools.product((False, True), repeat=len(costs)):
        cut = set(itertools.compress(costs, mask))
        if all(cut.intersection(p) for p in paths):
            prices.append(sum(costs[u] for u in cut))
    return min(prices, default=None)


def enumerate_entries(edges, requests, region, limits):
    """Enumerate (label, remaining credit) states, including reentries."""
    def walk(todo, allowed):
        seen = set()
        while todo:
            u, n = todo.pop()
            if (u, n) in seen:
                continue
            seen.add((u, n))
            if u in allowed:
                todo.extend((v, n - c) for v, c in edges[u] if c < n)
        return seen

    def loss(u, n):
        return max([0] + [m - limits[v] for v, m in walk([(u, n)], region) if v in limits])

    rows, exits, starts, upstream = {}, {}, {}, {}
    for u, n in requests.items():
        if u in region and loss(u, n):
            starts[u] = loss(u, n)
    for u, n in walk(list(requests.items()), edges):
        if u in region:
            short = loss(u, n)
            if short:
                rows[u] = max(rows.get(u, 0), short)
            continue
        for j, (v, c) in enumerate(edges.get(u, ())):
            if v in region and c < n:
                short = loss(v, n - c)
                if short:
                    exits[u, j] = max(exits.get((u, j), 0), short)
                    upstream[u] = min(upstream.get(u, n), n - short)
    return separator.Entries(rows, exits, starts, upstream)


class LastEntries(unittest.TestCase):
    def test_reentry_and_parallel_exits(self):
        g = routing({A: [(B, 0), (C, 9)], B: [(C, 1), (C, 4), (C, 6)],
                     C: [(A, 0), (4, 1)]})
        trace = separator.Trace(g, {A: 9, C: 4})
        got = trace.last_entries({A, C}, {4: 2})
        self.assertEqual(got.rows, {C: 5})
        self.assertEqual(got.starts, {C: 1})
        self.assertEqual(got.exits, {(B, 0): 5, (B, 1): 2})
        self.assertEqual(got.upstream, {B: 4})
        self.assertEqual(trace.last_entries({B}, got.upstream).exits, {(A, 0): 5})

    def test_explicit_limits_and_starts(self):
        g = routing({A: [(B, 0), (4, 0)], B: [(C, 0)], C: [(B, 0)]})
        trace = separator.Trace(g, {A: 10, B: 0, C: 1})
        self.assertEqual(trace.last_entries([B, C], {C: 2}),
                         separator.Entries({B: 8, C: 8}, {(A, 0): 8}, {}, {A: 2}))
        for region, limits in [([], {4: 0}), ([A], {C: 0}), ([A, B], {C: 10}), ([A], {})]:
            self.assertEqual(trace.last_entries(region, limits), ({}, {}, {}, {}))
        self.assertEqual(trace.last_entries(g.dest, {4: 0, C: 0}).starts, {A: 10, C: 1})

    def test_against_finite_walk_enumeration(self):
        rng = random.Random(38161)
        labels = [A, B, C, D, E, F]
        for _ in range(250):
            edges = {u: [(rng.choice(labels + [4]), rng.randrange(4))
                         for _ in range(rng.randrange(5))] for u in labels}
            g = routing(edges)
            requests = {u: rng.randrange(9) for u in rng.sample(labels, 2)}
            trace = separator.Trace(g, requests)
            for _ in range(2):
                limits = {u: rng.randrange(5) for u in labels if rng.randrange(3) == 0}
                limits.update({u: rng.randrange(4) for u in g.members})
                region = {u for u in labels if rng.randrange(2)}
                self.assertEqual(trace.last_entries(region, limits),
                                 enumerate_entries(edges, requests, region, limits))

    def test_long_zero_cost_cycle(self):
        n = 5000
        edges = {A + j: [(A + (j + 1) % n, 0)] for j in range(n)}
        trace = separator.Trace(routing(edges), {A: 1 << 80})
        result = trace.last_entries(range(A + 1, A + n), {A: 7})
        self.assertEqual(result.exits, {(A, 0): (1 << 80) - 7})
        self.assertEqual(result.upstream, {A: 7})
        self.assertEqual(len(result.rows), n - 1)

    def test_refuse_ambiguous_or_invalid_queries(self):
        g = routing({A: [(4, 1)]})
        alt = horizon.Routing({A: [4]}, {A: [1]}, [(A, 0, 5, 2)])
        with self.assertRaises(ValueError):
            separator.Trace(alt, {A: 4})
        for goals in [{}, {B: 1}, {A: -1}, {A: True}, {4: 1}]:
            with self.assertRaises(ValueError):
                separator.Trace(g, goals)
        for region, limits in [([B], {}), ([4], {}), ([], {B: 2}), ([A], {4: -1}),
                               ([A], {A: True})]:
            with self.assertRaises(ValueError):
                separator.Trace(g, {A: 4}).last_entries(region, limits)


class Separator(unittest.TestCase):
    def test_shared_suffix_or_two_changes(self):
        g = routing({A: [(B, 2), (C, 3)], B: [(D, 1)], C: [(D, 1)], D: [(4, 2)]})
        goals = {A: 9}
        plan = separator.plan(g, goals, {B: 4, C: 5, D: 8})
        self.assertEqual(plan["rows"], [(D, 6, 2)])
        self.assertEqual((plan["lower"], plan["cost"]), (8, 8))
        plan = separator.plan(g, goals, {B: 4, C: 5, D: 12})
        self.assertEqual(plan["rows"], [(B, 7, 3), (C, 6, 3)])
        self.assertEqual((plan["lower"], plan["cost"]), (9, 9))

    def test_competing_requests_and_parallel_links(self):
        g = routing({A: [(B, 6), (B, 1)], B: [(A, 0), (C, 3)], C: []})
        result = separator.plan(g, {A: 9, B: 7}, {B: 1}, {C: 4})
        self.assertEqual(result["rows"], [(B, 8, 7)])
        self.assertEqual(result["witnesses"], [(1, [A, B, C])])
        self.assertEqual(separator.plan(g, {A: 8}, {}, {C: 4})["cost"], 0)
        self.assertEqual(separator.plan(g, {A: 9}, {}, {C: 4})["uncovered"], [A, B, C])

    def test_zero_cycle_and_member_bound(self):
        g = routing({A: [(A, 0), (B, 0)], B: [(A, 0), (3, 2)]})
        self.assertEqual(separator.plan(g, {A: 7}, {A: 2}, {3: 5})["rows"], [])
        plan = separator.plan(g, {A: 7}, {B: 9}, {3: 4})
        self.assertEqual(plan["rows"], [(B, 7, 6)])
        self.assertEqual(plan["witnesses"], [(9, [A, B, 3])])
        self.assertEqual(separator.plan(g, {A: 7}, {A: 9}, {A: 1})["witnesses"], [(9, [A])])

    def test_mixing_paths_may_create_a_funded_walk(self):
        # A-C-4 has price four. Both its edges are also on shorter paths.
        e = {A: [(B, 0), (C, 2)], B: [(C, 0)], C: [(D, 0), (4, 2)], D: [(4, 0)]}
        g = routing(e)
        result = separator.plan(g, {A: 3}, {B: 1, D: 1}, retries=0)
        self.assertTrue(result["feasible"])
        self.assertFalse(result["exact"])
        self.assertEqual(result["cost"], 2)
        self.assertEqual(result["lower"], 0)
        # A cheap cut of the union may also overpay. Exclude a funded
        # path from the packing even if the flow uses its edges.
        plan = separator.plan(g, {A: 3}, {B: 1, C: 10, D: 1})
        self.assertLessEqual(plan["lower"], 2)
        self.assertEqual(plan["cost"], 10)
        self.assertFalse(plan["exact"])

    def test_deep_path(self):
        e = {u: [(u + 1, 0)] for u in range(A, A + 3000)}
        e[A + 3000] = [(2, 0)]
        result = separator.plan(routing(e), {A: 1}, {A + 5: 1})
        self.assertEqual(result["rows"], [(A + 5, 1, 0)])
        self.assertEqual(len(result["witnesses"][0][1]), 3002)

    def test_invalid_arguments(self):
        g = routing({A: [(4, 0)]})
        for goals, costs in (({}, {}), ({B: 1}, {}), ({A: -1}, {}), ({A: 1}, {4: 1}),
                             ({A: 1}, {A: True}), ({A: 1}, {A: 0})):
            with self.assertRaises(ValueError):
                separator.plan(g, goals, costs)
        menu = horizon.Routing({A: [4]}, {A: [1]}, [(A, 0, 5, 1)])
        with self.assertRaises(ValueError):
            separator.plan(menu, {A: 2}, {A: 1})
        with self.assertRaises(ValueError):
            separator.plan(g, {A: 1}, {}, {5: 0})
        with self.assertRaises(ValueError):
            separator.plan(g, {A: 0}, {}, retries=-1)

    def test_exhaustive_short_paths_and_all_subsets(self):
        rand = random.Random(327)
        for _ in range(400):
            e = {u: [(rand.choice([A, B, C, D, E, F, 4, 5]), rand.randrange(5))
                     for _ in range(rand.randrange(5))] for u in range(A, F + 1)}
            costs = {u: rand.randint(1, 9) for u in e if rand.randrange(4)}
            req = {A: rand.randrange(10), B: rand.randrange(10)}
            labels = sorted(e.keys() | {v for arcs in e.values() for v, _ in arcs})
            caps = {u: rand.randrange(8) for u in labels if rand.randrange(4) == 0}
            paths = failures(e, req, caps)
            best = cheapest(paths, costs)
            p = separator.plan(routing(e), req, costs, caps)
            self.assertEqual(p["feasible"], best is not None)
            if best is None:
                self.assertIn(tuple(p["uncovered"]), paths)
                self.assertTrue(costs.keys().isdisjoint(p["uncovered"]))
                continue
            cut = {u for u, _, _ in p["rows"]}
            self.assertTrue(all(cut.intersection(path) for path in paths))
            self.assertEqual(sum(costs[u] for u in cut), p["cost"])
            self.assertLessEqual(p["lower"], best)
            self.assertLessEqual(best, p["cost"])
            self.assertEqual(p["exact"], p["cost"] == p["lower"])
            budget = costs.copy()
            self.assertEqual(p["lower"], sum(n for n, path in p["witnesses"]))
            for n, path in p["witnesses"]:
                self.assertGreater(n, 0)
                self.assertIn(tuple(path), paths)
                for u in set(path).intersection(costs):
                    budget[u] -= n
                    self.assertGreaterEqual(budget[u], 0)

    def test_cli(self):
        with tempfile.TemporaryDirectory() as directory:
            top = Path(directory)
            index, prices, req, costs = (top / n for n in ("index", "prices", "req", "costs"))
            files = [dict(path="book", sha256="a" * 64, gate_rows=1)]
            pin = impact.save_index(index, {A: [4]}, files)
            prices.write_text(f"source\texit\ttarget\tspare\n{A}\t0\t4\t15\n")
            req.write_text(f"label\tcredit\n{A}\t16\n")
            costs.write_text(f"label\tcost\n{A}\t5\n")

            def invoke():
                return subprocess.run([sys.executable, "-B", separator.__file__, "--index", index,
                                       "--expect", pin, "--prices", prices, "--requests", req,
                                       "--costs", costs], capture_output=True, text=True)

            out = invoke()
            self.assertEqual(out.returncode, 0, out.stderr)
            data = json.loads(out.stdout)
            self.assertEqual(data["rows"], [[A, 16, 15]])
            self.assertEqual(data["lower"], 5)
            self.assertEqual(data["index_sha256"], pin)
            self.assertEqual(set(data["inputs"]), {"prices", "requests", "costs"})
            costs.write_text(costs.read_text() + f"{A}\t5\n")
            self.assertIn("duplicate row cost", invoke().stderr)


if __name__ == "__main__":
    unittest.main()
