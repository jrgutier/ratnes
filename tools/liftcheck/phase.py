"""Choose when to keep fractional position in a sequence of movement bounds.

This searches intervals supplied by a proof writer. It does not establish
the bounds or change the proof checker. Coordinates are signed integers
in the same units throughout. Each whole pixel contains width units.
"""
import argparse
from collections import namedtuple

Plan = namedtuple("Plan", "cost counts bounds")


def _integer(x):
    if type(x) is not int:
        raise ValueError("expected integer coordinates, counts and costs")
    return x


def _interval(lo, hi):
    if _integer(lo) > _integer(hi):
        raise ValueError("empty interval")
    return lo, hi


def _stride(count, width):
    if _integer(width) <= 0 or _integer(count) <= 0 or width % count:
        raise ValueError("band count must divide a positive width")
    return width // count


def bands(bounds, count, width=256):
    """Return each occupied fractional band and the whole pixels it intersects."""
    stride = _stride(count, width)
    lo, hi = _interval(*bounds)
    result = []
    for first in range(0, width, stride):
        last = first + stride - 1
        left = -((last - lo) // width)
        right = (hi - first) // width
        if left <= right:
            result.append((first, last, left, right))
    return tuple(result)


def _round(bounds, move, stride):
    # The occupied cells are the translated interval rounded outwards.
    left, right = bounds[0] + move[0], bounds[1] + move[1]
    return left // stride * stride, (right // stride + 1) * stride - 1


def _limits(steps, width):
    """Compute necessary limits and individually sufficient endpoints.

    Exact positions give the necessary ones. Rounding out to a whole
    pixel at every remaining step gives a sufficient left endpoint and
    a sufficient right endpoint. Each works regardless of the other.
    """
    limits = []
    for low, high, left, right in reversed(steps):
        if limits:
            required = max(left, least), min(right, most)
            safe = max(left, lower), min(right, upper)
        else:
            required = safe = left, right
        if required[0] > required[1]:
            return None
        limits.append((required, safe))
        least, most = required[0] - low, required[1] - high
        lower = -(-safe[0] // width) * width - low
        upper = (safe[1] + 1) // width * width - 1 - high
    limits.reverse()
    return limits


def _frontier(candidates):
    """Discard a bound when a no-costlier, tie-preferred subset exists.

    Visit larger left endpoints first. A prefix minimum over right
    endpoints then tests for containment. Scores include the path's
    lexicographic rank so ties agree with the unpruned search.
    """
    if len(candidates) < 2:
        return list(candidates)
    index = {v: i for i, v in enumerate(sorted({b for a, b in candidates}), 1)}
    minima = [None] * (len(index) + 1)
    kept = []
    for a, b in sorted(candidates, key=lambda p: (-p[0], p[1])):
        score = candidates[a, b]
        i = index[b]
        while i and (minima[i] is None or score < minima[i]):
            i -= i & -i
        if i:
            continue
        kept.append((a, b))
        i = index[b]
        while i < len(minima):
            if minima[i] is None or score < minima[i]:
                minima[i] = score
            i += i & -i
    return kept


def _advance(active, moves, limits, choices):
    limit, safe = limits
    candidates = {}
    for rank, (bounds, cost, _) in enumerate(active):
        for count, stride, extra in choices:
            dst = _round(bounds, moves, stride)
            if dst[0] < limit[0] or dst[1] > limit[1]:
                continue
            # Beyond these thresholds all suffixes meet that endpoint.
            # Merge equivalent prefixes before comparing their costs.
            dst = min(dst[0], safe[0]), max(dst[1], safe[1])
            score = cost + extra, rank, count
            if dst not in candidates or score < candidates[dst]:
                candidates[dst] = score
    kept = _frontier(candidates)
    result = []
    for dst in sorted(kept, key=lambda p: candidates[p][1:]):
        cost, rank, count = candidates[dst]
        result.append((dst, cost, (active[rank][2], count)))
    return result


def plan(start, steps, charges=((1, 0), (2, 1)), width=256):
    """Minimize total charge, then the sequence of band counts.

    Start is a closed interval. Each step gives the smallest and largest
    signed displacement followed by the allowed interval after the step.
    Each (count, cost) choice partitions a pixel into count equal bands.
    Bounds in the result include the unrounded start. None means there is
    no schedule in this model. It says nothing about actual console play.
    """
    start = _interval(*start)
    choices = []
    for count, cost in charges:
        stride = _stride(count, width)
        if _integer(cost) < 0:
            raise ValueError("negative charge")
        choices.append((count, stride, cost))
    if not choices:
        raise ValueError("no band choices")
    steps = [(*_interval(a, b), *_interval(c, d)) for a, b, c, d in steps]
    limits = _limits(steps, width)
    if limits is None:
        return None
    active = [(start, 0, None)]
    for step, limit in zip(steps, limits):
        active = _advance(active, step, limit, choices)
        if not active:
            return None
    # The frontier is in path order, so min keeps the first equal cost.
    _, cost, link = min(active, key=lambda item: item[1])
    counts = []
    while link is not None:
        link, count = link
        counts.append(count)
    counts.reverse()
    # Recover the chosen bounds without the search's endpoint merging.
    bounds = [start]
    for count, step in zip(counts, steps):
        bounds.append(_round(bounds[-1], step, width // count))
    return Plan(cost, tuple(counts), tuple(bounds))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--width", type=int, default=256)
    parser.add_argument("--start", type=int, required=True, nargs=2, metavar=("LO", "HI"))
    parser.add_argument("--move", type=int, required=True, nargs=2, metavar=("MIN", "MAX"))
    parser.add_argument("--window", type=int, required=True, nargs=2, metavar=("LO", "HI"))
    parser.add_argument("--steps", type=int, required=True)
    parser.add_argument("--counts", type=int, nargs="+", default=[1, 2],
                        help="allowed band counts, charged count minus one per step")
    args = parser.parse_args(argv)
    if args.steps < 0:
        parser.error("negative step count")
    try:
        steps = [(*args.move, *args.window)] * args.steps
        result = plan(args.start, steps, [(n, n - 1) for n in args.counts], args.width)
    except ValueError as e:
        parser.error(str(e))
    if result is None:
        parser.exit(1, "no schedule for these intervals and band counts\n")
    print("cost", result.cost, sep="\t")
    print("step\tcount\tfirst\tlast\tleft\tright")
    for i, count in enumerate(result.counts, 1):
        for row in bands(result.bounds[i], count, args.width):
            print(i, count, *row, sep="\t")


if __name__ == "__main__":
    main()
