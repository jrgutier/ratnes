#!/usr/bin/env python3
"""Find a small set of rows that meets every underfunded path in a fixed routing.

A row chosen for replacement must take the full demand reaching it. This
prices search work only. No replacement or proof is checked here.
"""
import argparse
from collections import namedtuple
import csv
from heapq import heapify, heappop, heappush
import json
from pathlib import Path
import sys

if __package__:
    from . import frontier, horizon, impact
else:
    import frontier
    import horizon
    import impact


def _demand(graph, requests, stops):
    """Maximum residual demand from any root, stopping at the first chosen row."""
    need = {u: n for u, n in requests.items() if n}
    queue = [(-n, u) for u, n in need.items()]
    heapify(queue)
    parent = {}
    while queue:
        neg, u = heappop(queue)
        if -neg != need[u] or u in stops:
            continue
        for j, v in enumerate(graph.dest.get(u, ())):
            n = -neg - graph.spare[u][j]
            if n > need.get(v, 0):
                need[v] = n
                parent[v] = u
                heappush(queue, (-n, v))
    return need, parent


Entries = namedtuple("Entries", "rows exits starts upstream")


class Trace:
    """Reuse one forward search for many questions about a fixed routing."""

    def __init__(self, graph, requests):
        if graph.menu:
            raise ValueError("choose a fixed receiver for each exit first")
        if not requests or any(horizon.natural(u) not in graph.dest for u in requests):
            raise ValueError("request at least one indexed row")
        self.graph = graph
        self.requests = {u: horizon.natural(n) for u, n in requests.items()}
        self.need, _ = _demand(graph, self.requests, ())

    def last_entries(self, region, limits):
        """Find deficient walks ending with a nonempty run of rows in region.

        The run may end at a limit in the region or take one final exit
        to a limit outside. Only explicitly supplied limits are used.
        The prefix may have left and reentered the region any number of
        times. Parallel exits keep their separate indices.

        rows, exits and starts report maximum deficits on that final run,
        at its incoming (source, exit) pairs and at roots starting it.
        upstream maps the outside sources to the tightest bound implied
        by those exits. Use it as limits for a prior region.
        """
        g = self.graph
        inside = {horizon.natural(u) for u in region}
        if not inside <= g.dest.keys():
            raise ValueError("region contains an unknown row")
        cost = {}
        for u, n in limits.items():
            if horizon.natural(u) not in g.dest and u not in g.members:
                raise ValueError("limit on an unknown label")
            if horizon.natural(n) < self.need.get(u, 0):
                cost[u] = n
        queue = [(n, u) for u, n in cost.items()]
        heapify(queue)
        rows, exits, starts, upstream = {}, {}, {}, {}
        while queue:
            n, u = heappop(queue)
            if n != cost[u]:
                continue
            if u in inside:
                rows[u] = self.need[u] - n
                if self.requests.get(u, 0) > n:
                    starts[u] = self.requests[u] - n
            for key in g.back.get(u, ()):
                v, j = key >> 16, key & 65535
                price = n + g.spare[v][j]
                # A prefix with too little demand cannot participate.
                # Even the most demanding one has need[u] >= need[v] - spare.
                if price >= self.need.get(v, 0):
                    continue
                if v in inside:
                    if price < cost.get(v, self.need[v]):
                        cost[v] = price
                        heappush(queue, (price, v))
                elif u in inside:
                    exits[v, j] = self.need[v] - price
                    upstream[v] = min(upstream.get(v, price), price)
        return Entries(rows, exits, starts, upstream)


def _miss(graph, requests, limits, stops):
    """Produce an uncovered path, or the demands at a sufficient cut."""
    need, parent = _demand(graph, requests, stops)
    for u, n in need.items():
        if u not in stops and u in limits and n > limits[u]:
            path = [u]
            while path[-1] in parent:
                path.append(parent[path[-1]])
            return path[::-1], {}
    return None, {u: n for u, n in need.items() if u in stops}


class _Flow:
    """Dinic's algorithm with explicit stacks for long routes."""

    def __init__(self, n):
        self.links = [[] for _ in range(n)]
        self.to = []
        self.cap = []

    def link(self, u, v, capacity):
        k = len(self.to)
        self.links[u].append(k)
        self.links[v].append(k + 1)
        self.to.extend((v, u))
        self.cap.extend((capacity, 0))

    def levels(self, start, stop):
        depth = [-1] * len(self.links)
        depth[start] = 0
        queue = [start]
        for u in queue:
            if u == stop:
                break
            for k in self.links[u]:
                v = self.to[k]
                if self.cap[k] and depth[v] < 0:
                    depth[v] = depth[u] + 1
                    queue.append(v)
        return depth

    def send(self, start, stop, depth, limit):
        pos = [0] * len(depth)
        path = []
        u, sent = start, 0
        while sent < limit:
            if u == stop:
                amount = min(self.cap[k] for k in path)
                sent += amount
                for k in path:
                    self.cap[k] -= amount
                    self.cap[k ^ 1] += amount
                path.clear()
                u = start
                continue
            edges = self.links[u]
            while pos[u] < len(edges):
                k = edges[pos[u]]
                if self.cap[k] and depth[self.to[k]] == depth[u] + 1:
                    path.append(k)
                    u = self.to[k]
                    break
                pos[u] += 1
            else:
                if not path:
                    break
                u = self.to[path.pop() ^ 1]
                pos[u] += 1
        return sent

    def solve(self, start, stop, limit):
        total = 0
        while total < limit:
            depth = self.levels(start, stop)
            if depth[stop] < 0:
                return depth
            total += self.send(start, stop, depth, limit - total)
        return None

    def paths(self, start, stop):
        """Decompose positive flow. Subtract cycles separately."""
        links = [[k for k in edges if not k % 2 and self.cap[k + 1]]
                 for edges in self.links]
        while True:
            u, path, seen = start, [], {}
            while u != stop and u not in seen:
                while links[u] and not self.cap[links[u][-1] + 1]:
                    links[u].pop()
                if not links[u]:
                    if u == start:
                        return
                    raise ValueError("flow conservation failure")
                seen[u] = len(path)
                k = links[u][-1]
                path.append(k)
                u = self.to[k]
            used = path if u == stop else path[seen[u]:]
            amount = min(self.cap[k + 1] for k in used)
            for k in used:
                self.cap[k + 1] -= amount
            if u == stop:
                yield amount, [self.to[k] for k in path[:-1:2]]


def _network(graph, requests, limits, costs, available):
    """Only include edges that occur on a short walk.

    Combining edges from different short walks may give a funded walk.
    The cut is sufficient, but a flow path must be checked independently.
    """
    need, _ = _demand(graph, requests, ())
    credit = {u: available.credit(u) for u in need}
    labels = sorted(u for u in need if need[u] > credit[u])
    ix = {u: 2 * k for k, u in enumerate(labels)}
    start, stop = 2 * len(ix), 2 * len(ix) + 1
    inf = sum(costs.values()) + 1
    net = _Flow(stop + 1)
    for u, i in ix.items():
        net.link(i, i + 1, costs.get(u, inf))
        if requests.get(u, 0) > credit[u]:
            net.link(start, i, inf)
        if u in limits and need[u] > limits[u]:
            net.link(i + 1, stop, inf)
        linked = set()
        for j, v in enumerate(graph.dest.get(u, ())):
            if (v != u and v in ix and v not in linked
                    and need[u] - graph.spare[u][j] > credit[v]):
                linked.add(v)
                net.link(i + 1, ix[v], inf)
    depth = net.solve(start, stop, inf)
    if depth is None:
        return None, []
    cut = {u for u, i in ix.items() if depth[i] >= 0 and depth[i + 1] < 0}
    packed = [(n, [labels[i // 2] for i in path]) for n, path in net.paths(start, stop)]
    return cut, packed

def _short(graph, requests, limits, path):
    """Use the cheapest transfer when several exits have the same destination."""
    spare = limits[path[-1]]
    for u, v in zip(path, path[1:]):
        spare += min(graph.spare[u][j] for j, t in enumerate(graph.dest[u]) if t == v)
    return spare < requests[path[0]]


def _pack(graph, requests, limits, costs, paths, upper, retries):
    # Any cover must pay at least the total weight of these underfunded
    # paths. A row's weight can be spent only once across the whole list.
    left = dict(costs)
    total = 0
    result = []
    for n, path in paths:
        if _short(graph, requests, limits, path):
            for u in path:
                if u in left:
                    left[u] -= n
            total += n
            result.append((n, path))
    saturated = {u for u in left if not left[u]}
    for _ in range(retries):
        if total >= upper:
            break
        path, _ = _miss(graph, requests, limits, saturated)
        if path is None:
            break
        n = min(left[u] for u in path if u in left)
        for u in path:
            if u in left:
                left[u] -= n
                if not left[u]:
                    saturated.add(u)
        total += n
        result.append((n, path))
    return total, result


def plan(graph, requests, costs, bounds=None, retries=32):
    """Bound the minimum cost of meeting every deficient path by a row change.

    Use a horizon.Routing with fixed destinations and positive integer row
    costs. Only rows explicitly listed in costs may change. A chosen row
    replaces its entire continuation, including any bound at that row.
    Members have zero available credit unless overridden by bounds.
    """
    horizon.natural(retries)
    if graph.menu:
        raise ValueError("choose a fixed receiver for each exit first")
    if not requests or any(horizon.natural(u) not in graph.dest for u in requests):
        raise ValueError("request at least one indexed row")
    if any(horizon.natural(u) not in graph.dest or not horizon.natural(w) for u, w in costs.items()):
        raise ValueError("expected positive costs on indexed rows")
    limit = max(map(horizon.natural, requests.values()))
    available = graph.solve(limit, bounds)
    limits = dict.fromkeys(graph.members, 0)
    if bounds is not None:
        limits.update(bounds)
    cut, paths = _network(graph, requests, limits, costs, available)
    # An uncuttable walk in the union may have enough credit. Test the
    # actual margins before declaring the candidate list insufficient.
    miss, needed = _miss(graph, requests, limits, costs if cut is None else cut)
    if miss is not None:
        return dict(feasible=False, uncovered=miss)
    needed = {u: n for u, n in needed.items() if n > available.credit(u)}
    price = sum(costs[u] for u in needed)
    lower, packed = _pack(graph, requests, limits, costs, paths, price, retries)
    rows = [(u, needed[u], available.credit(u)) for u in sorted(needed)]
    return dict(feasible=True, rows=rows, cost=price, lower=lower, exact=price == lower,
                witnesses=packed)


def run(args):
    graph, _ = impact.read_index(args.index, args.expect)
    pins = {}
    prices = horizon.prices(graph, horizon.integers(args.prices, horizon.LINK, pins))
    routing = horizon.Routing(graph, prices)
    del graph, prices
    requests = horizon.credits(args.requests, pins)
    bounds = horizon.credits(args.bounds, pins) if args.bounds else {}
    costs = {}
    for u, weight in horizon.integers(args.costs, ("label", "cost"), pins):
        if u in costs:
            raise ValueError("duplicate row cost")
        costs[u] = weight
    answer = plan(routing, requests, costs, bounds, args.retries)
    answer["index_sha256"] = args.expect
    answer["inputs"] = {k: pins[getattr(args, k)] for k in ("prices", "requests", "bounds", "costs")
                        if getattr(args, k) is not None}
    return answer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", required=True, type=Path, help="routing index from impact.py")
    parser.add_argument("--expect", required=True, help="expected routing index SHA-256")
    parser.add_argument("--prices", required=True, type=Path, help="source, exit, target, spare TSV")
    parser.add_argument("--requests", required=True, type=Path, help="label, credit TSV")
    parser.add_argument("--bounds", type=Path, help="label, credit TSV giving available credit")
    parser.add_argument("--costs", required=True, type=Path, help="label, cost TSV of eligible rows")
    parser.add_argument("--retries", type=frontier.number, default=32,
                        help="maximum extra searches for lower bound witnesses")
    try:
        print(json.dumps(run(parser.parse_args()), sort_keys=True))
    except (OSError, ValueError, OverflowError, csv.Error) as exc:
        print("separator: %s" % exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
