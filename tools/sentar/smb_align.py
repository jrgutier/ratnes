"""Bounded monotone registration with an explicit near-optimal timing set.

Each row supplies a contiguous range of replay times and a cost at each.
The backward pass measures the cost of forcing *any* one pairing while
allowing the other pairings to change. These gaps are not probabilities.
"""
from __future__ import annotations

from math import ceil, inf, isfinite


def transitions(delta, same, after):
    """Penalize unlikely changes of cadence without forbidding a held picture."""
    target = 0 if same else delta * (2 if after else 1)
    gaps = range(max(12, ceil(delta)+10) + 1)
    if same:
        return [0. if g == 0 else 1.6 + .25*abs(g-delta) for g in gaps]
    result = []
    for gap in gaps:
        error = abs(target - gap)
        penalty = .24*error + .29*max(0, error - 2.5)
        if after and abs(gap-delta) < 1:
            penalty = min(penalty, .16)
        result.append(penalty)
    return result


def forward_step(previous, move, delta, costs):
    values, parents = [], []
    for k, local in enumerate(costs):
        j = k + delta
        a, b = max(0, j-len(move)+1), min(j+1, len(previous))
        price, arg = min(((previous[q] + move[j-q], q) for q in range(a, b)), default=(inf, None))
        values.append(local + price)
        parents.append(arg)
    return values, parents


def reverse_step(back, move, delta, local, length):
    total = [a+b for a, b in zip(back, local)]
    out = []
    for k in range(length):
        j = k-delta
        a, b = max(0, j), min(j+len(move), len(total))
        out.append(min((total[q] + move[q-j] for q in range(a, b)), default=inf))
    return out


def align(rows, times, repeats=(), margin=.6):
    """Input rows are (first index, costs), times are in replay-frame units."""
    if len(rows) != len(times) or not rows or margin < 0:
        raise ValueError("expected timing and costs for each picture")
    repeats = set(repeats)
    forward, parents, edges = [], [], []
    for i, (first, costs) in enumerate(rows):
        delta = times[i]-times[i-1] if i else 0
        if not costs or not isfinite(delta) or delta < 0 or delta > 1000:
            raise ValueError(f"no contiguous comparison window at picture {i}")
        edge = transitions(delta, i in repeats, i-1 in repeats)
        edges.append(edge)
        if not i:
            values, path = costs, None
        else:
            values, path = forward_step(forward[-1], edge, first-rows[i-1][0], costs)
        forward.append(values)
        parents.append(path)
    best = min(values)
    if not isfinite(best):
        raise ValueError("no monotone alignment inside the comparison windows")
    index, back, path = values.index(best), [0.]*len(values), []
    for i in range(len(rows)-1, -1, -1):
        first, costs = rows[i]
        excess = [a+b-best for a, b in zip(forward[i], back)]
        possible = [first+k for k, v in enumerate(excess) if v <= margin+1e-7]
        gap = min((v for k, v in enumerate(excess) if k != index), default=inf)
        path.append((first+index, possible, round(max(0, gap), 5) if isfinite(gap) else None))
        if i:
            n = len(rows[i-1][1])
            back = reverse_step(back, edges[i], first-rows[i-1][0], costs, n)
            index = parents[i][index]
    return path[::-1]
