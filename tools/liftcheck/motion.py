#!/usr/bin/env python3
"""Find tight monotone movement prices for use by a certificate writer.

A price P at position x has P(x + width) = P(x) + width. An edge
(u, v, advance, credit) requires P_v(x + d) <= P_u(x) + credit for
every integer x and every d <= advance. Prices and positions use the same
integer unit. Nodes may represent different speed ranges or control states.

The caller supplies the graph and the bounds on advance and credit. This
planner does not verify those assumptions or establish a console bound.
"""
import argparse
from collections import defaultdict, deque
from heapq import heappop, heappush
from math import gcd


def _integer(x):
    if type(x) is not int:
        raise ValueError("expected an integer")
    return x


def _node(x):
    if _integer(x) < 0:
        raise ValueError("negative node")
    return x


def _offsets(seeds, links):
    """Shortest unphased distances, used to make every search cost nonnegative."""
    distance = {}
    for node, f, cap in seeds:
        value = cap - f
        if node not in distance or value < distance[node]:
            distance[node] = value
    queue = deque(distance)
    queued = set(distance)
    depth = dict.fromkeys(distance, 0)
    while queue:
        u = queue.popleft()
        queued.remove(u)
        for v, _, weight in links[u]:
            candidate = distance[u] + weight
            if v in distance and candidate >= distance[v]:
                continue
            # A strictly improving walk that repeats a node contains a
            # negative cycle. No finite periodic price can pay for it.
            depth[v] = depth[u] + 1
            if depth[v] >= len(links):
                raise ValueError("reachable cycle advances farther than its credit")
            distance[v] = candidate
            if v not in queued:
                queue.append(v)
                queued.add(v)
    return distance


def _search(seeds, links, width, stride):
    """Prices are constant within aligned cells in the greatest solution.

    Rounding each coordinate up to its cell's last fraction preserves all
    caps and commutes with every maximal advance. By monotonicity this
    can only increase the prices. Search just the cell endpoints.
    """
    offset = _offsets(seeds, links)
    rows = {v: [None] * (width // stride) for v in offset}
    heap = []

    def relax(v, f, value):
        old = rows[v][f // stride]
        if old is None or value < old:
            rows[v][f // stride] = value
            heappush(heap, (value, v, f))

    # Store P_v(f) - f - offset[v]. Movement translates the phase and
    # adds credit - advance, even across zero or multiple pixel boundaries.
    for v, f, cap in seeds:
        relax(v, f, cap - f - offset[v])
    while heap:
        value, u, f = heappop(heap)
        if value != rows[u][f // stride]:
            continue
        # P(x - stride) <= P(x) also applies at the first cell.
        relax(u, (f - stride) % width, value + stride)
        for v, advance, weight in links[u]:
            relax(v, (f + advance) % width, value + weight + offset[u] - offset[v])

    for v, row in rows.items():
        prev = offset[v] + stride - 1
        for j, value in enumerate(row):
            row[j] = value + prev + j * stride
    return rows


def _solve(bounds, edges, width, reverse):
    if _integer(width) < 1:
        raise ValueError("width must be positive")
    links = defaultdict(list)
    seeds = []
    stride = width
    for node, f, cap in bounds:
        _node(node)
        _integer(cap)
        if not 0 <= _integer(f) < width:
            raise ValueError("fraction out of range")
        if reverse:
            f, cap = width - 1 - f, -cap
        stride = gcd(stride, f + 1)
        seeds.append((node, f, cap))
        links.setdefault(node, [])
    for u, v, advance, credit in edges:
        if reverse:
            u, v = v, u
        weight = _integer(credit) - _integer(advance)
        links[_node(u)].append((_node(v), advance % width, weight))
        links.setdefault(v, [])
        stride = gcd(stride, advance)

    rows = _search(seeds, links, width, stride)
    for v, row in rows.items():
        if reverse:
            row = [-x for x in reversed(row)]
        rows[v] = tuple(x for x in row for _ in range(stride))
    return rows


def ceilings(bounds, edges, width=256):
    """Greatest prices satisfying the edges and (node, fraction, upper) caps.

    Return one tuple of length width per reachable node. Unreachable nodes
    are omitted. Negative positions and displacements use floor division.
    Raise ValueError on a reachable cycle with insufficient total credit.
    """
    return _solve(bounds, edges, width, False)


def requirements(bounds, edges, width=256):
    """Least prices needed upstream of (node, fraction, lower) demands.

    Reflect the coordinate and negate prices. This reverses the edges while
    preserving their signed advances and credits. Nodes with no path to a
    demand have no finite lower constraint and are omitted.
    """
    return _solve(bounds, edges, width, True)


def bands(prices, quantum=256):
    """Coalesce equal residual prices into half-open fractional ranges.

    The existing positional term already pays f rounded down to a multiple
    of quantum. Set quantum to the full width for a whole-pixel term.
    """
    if not prices or _integer(quantum) < 1 or len(prices) % quantum:
        raise ValueError("quantum must divide the width")
    result = []
    start = 0
    price = _integer(prices[0])
    for f, p in enumerate(prices):
        value = _integer(p) - f // quantum * quantum
        if value != price:
            result.append((start, f, price))
            start, price = f, value
    result.append((start, len(prices), price))
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=int, required=True, help="initial whole-pixel cap")
    parser.add_argument("--credit", type=int, required=True, help="credit per step")
    parser.add_argument("--quantum", type=int, default=256, help="resolution of the existing term")
    parser.add_argument("--require", type=int, help="requested final residual price")
    parser.add_argument("advance", nargs="+", type=int, help="signed advances in 1/256 pixels")
    args = parser.parse_args(argv)
    if args.quantum <= 0 or 256 % args.quantum:
        parser.error("quantum must be a positive divisor of 256")
    edges = [(i, i + 1, d, args.credit) for i, d in enumerate(args.advance)]
    rows = ceilings([(0, 255, args.base)], edges)
    print("step\tbegin\tend\tresidual")
    for i in range(len(edges) + 1):
        for lo, hi, p in bands(rows[i], args.quantum):
            print(i, lo, hi, p, sep="\t")
    if args.require is not None:
        targets = [(len(edges), f, args.require + f) for f in range(0, 256, args.quantum)]
        need = requirements(targets, edges)[0]
        print("start\tbegin\tend\tshortfall")
        for lo, hi, p in bands(tuple(max(0, v - args.base) for v in need)):
            print(0, lo, hi, p, sep="\t")


if __name__ == "__main__":
    main()
