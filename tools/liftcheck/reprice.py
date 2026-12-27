#!/usr/bin/env python3
"""Compare independent changes in receiver fees without rereading the proof.

The scores describe positions and byte masks only. Validate every proposed
transfer with the ordinary checker before relying on it.
"""
import argparse
from contextlib import ExitStack, contextmanager
import csv
from itertools import islice
from pathlib import Path
import struct
import sys

if __package__:
    from . import compatibility, frontier, maskplan
else:
    import compatibility
    import frontier
    import maskplan


def scenarios(data, offers, known=None):
    """Every variant starts from the original prices, never the previous row."""
    if known is None:
        known = {group for _, group in offers.values() if group}
    changes = {"base": {}}
    for row in frontier.records(data, ("scenario", "group", "fee"), exact=True):
        name, group, fee = row["scenario"], row["group"], row["fee"]
        if not frontier.IDENTIFIER.fullmatch(name) or name == "base":
            raise ValueError("expected a scenario identifier other than base")
        if group not in known:
            raise ValueError("unknown receiver group %r" % group)
        edit = changes.setdefault(name, {})
        if group in edit:
            raise ValueError("duplicate group in scenario %r" % name)
        edit[group] = None if fee == "-" else frontier.number(fee)
    return changes


def group_masks(labels, offers):
    groups = {}
    for i, label in enumerate(labels):
        group = offers[label][1]
        if group:
            groups[group] = groups.get(group, 0) | (1 << i)
    return groups


def filters(labels, offers, changes, original):
    return edited(group_masks(labels, offers), changes, original)


def edited(groups, changes, original):
    """Apply whole-group edits. Index equal receiver sets just once."""
    positions = {}
    indices = {}
    for name, edits in changes.items():
        remove = 0
        for group in edits:
            remove |= groups[group]
        for cutoff, active in original.items():
            mask = active & ~remove
            for group, fee in edits.items():
                if fee is not None and fee >= cutoff:
                    mask |= groups[group]
            indices[name, cutoff] = positions.setdefault(mask, len(positions))
    return list(positions), indices


def pricing_order(masks, original):
    """For each edit, try the smallest base filter containing it first."""
    # Base cutoffs give a nested sequence. A change can also add eligible
    # receivers. Only a genuine superset allows reuse of a winning distance.
    lookup = {v: i for i, v in enumerate(masks)}
    baseline = sorted(set(original), key=maskplan.count)
    order = [(lookup[f], None) for f in baseline]
    for i, mask in enumerate(masks):
        if mask in original:
            continue
        lo, hi = 0, len(baseline)
        while lo < hi:
            mid = (lo + hi) // 2
            if mask & baseline[mid] == mask:
                hi = mid
            else:
                lo = mid + 1
        order.append((i, lookup[baseline[lo]] if lo < len(baseline) else None))
    return order


def costs(plan):
    """Build shared bit planes once for each small group of adjacent queries."""
    stream = plan.weights()
    while True:
        rows = list(islice(stream, 32))
        if not rows:
            break
        common, initial = maskplan.shared(rows, plan.masks)
        for key, pc, weights in rows:
            terms = ((plan.masks[i], n) for i, n in maskplan.residual(weights, common))
            yield key, pc, compatibility.distances(terms, initial)


def cpu(plan, masks, original=()):
    """A row of (distance, first index, number tied, number eligible) per query."""
    yield from score(costs(plan), masks, original)


def score(rows, masks, original, cache=None):
    for key, _, scores in rank_rows(rows, masks, original, cache):
        yield key, scores


def rank_rows(rows, masks, original, cache):
    prefix = 0
    if cache is not None:
        base, saved = cache
        prefix = len(base)
        # edited() inserts the base scenario first and skips duplicate filters.
        if masks[:prefix] != base:
            raise ValueError("base receiver filters changed during pricing")
    order = [(i, parent) for i, parent in pricing_order(masks, set(original)) if i >= prefix]
    prior = None
    for j, (key, pc, planes) in enumerate(rows):
        if pc is not prior:
            prior = pc
            eligible = [active & pc for active in masks]
            counts = [maskplan.count(m) for m in eligible]
        winners = [0] * len(masks)
        scores = [None] * len(masks)
        if cache is not None:
            winners[:prefix], scores[:prefix] = saved[j]
        for i, parent in order:
            hits = 0 if parent is None else winners[parent] & eligible[i]
            if hits and hits == winners[parent]:
                # The winning set is intact, but the number eligible can change.
                distance, first, tied, _ = scores[parent]
                scores[i] = (distance, first, tied, counts[i])
                winners[i] = hits
                continue
            if hits:
                distance = scores[parent][0]
            else:
                distance, hits = compatibility.minimum(planes, eligible[i])
            winners[i] = hits
            first = (hits & -hits).bit_length() - 1
            scores[i] = (distance, first, maskplan.count(hits), counts[i])
        yield key, winners, scores


def base_cache(saved, width, original):
    """Keep the full winning sets so subsets with ties stay exact."""
    base = list(dict.fromkeys(original))
    per_row = 256 + len(base) * (256 + 4 * ((width + 29) // 30))
    if per_row * len(saved) > 64 << 20:
        return None
    ranked = rank_rows(saved, base, (), None)
    return base, [(winners, scores) for _, winners, scores in ranked]


def backend():
    if __package__:
        from . import maskgpu
    else:
        import maskgpu
    return maskgpu


def ranks(plan, masks, device, original=()):
    if device is None:
        yield from cpu(plan, masks, original)
    else:
        yield from backend().gpu(plan, masks, device)


def summarize(rows, indices):
    # Only distinct receiver sets contribute work to this loop.
    totals = [[0] * 5 for _ in range(len(set(indices.values())))]
    for _, scores in rows:
        for counts, (distance, _, _, _) in zip(totals, scores):
            if distance is None:
                counts[3] += 1
            else:
                counts[min(distance, 2)] += 1
                counts[4] += distance
    yield from report(totals, indices)


def report(totals, indices):
    yield ("scenario", "cutoff", "exact", "one_cell", "multiple", "unavailable", "missing_cells")
    for (name, cutoff), i in indices.items():
        yield (name, cutoff, *totals[i])


def details(rows, indices, labels, offers, changes):
    yield ("scenario", "cutoff", "label", "eligible", "first", "fee", "distance", "ties")
    for key, scores in rows:
        for (name, cutoff), i in indices.items():
            distance, first, tied, eligible = scores[i]
            label = fee = None
            if first >= 0:
                label = labels[first]
                old, group = offers[label]
                fee = changes[name].get(group, old)
            yield (name, cutoff, key, eligible, label, fee, distance, tied)


@contextmanager
def prepare(plan, fees, cutoffs, gpu=None):
    """Cache one plan for independent rounds of pricing in a single process.

    The returned function takes a TSV in bytes and returns report rows.
    Use one caller at a time, and keep the plan unchanged during the session.
    """
    offers, original = maskplan.prices(fees, plan.receivers, set(), cutoffs)
    if not original or any(type(c) is not int or c < 0 for c in original):
        raise ValueError("provide at least one nonnegative integer cutoff")
    groups = group_masks(plan.receivers, offers)
    with ExitStack() as stack:
        cache = None
        if gpu is None:
            # Budget twelve bit planes per query, plus Python integer overhead.
            size = (len(plan.receivers) + 7) // 8
            if plan.count * (1024 + 14 * size) > 96 << 20:
                raise ValueError("plan exceeds the resident CPU limit, use streaming reprice.py")
            saved = list(costs(plan))
            cache = base_cache(saved, len(plan.receivers), original.values())
        else:
            saved = stack.enter_context(backend().resident(plan, gpu))

        def evaluate(data, *, detail=False):
            if saved is None:
                raise RuntimeError("pricing session is closed")
            changes = scenarios(data, offers, groups)
            masks, indices = edited(groups, changes, original)
            if gpu is None:
                rows = score(saved, masks, original.values(), cache)
            elif not detail:
                return report(saved(masks, summary=True), indices)
            else:
                rows = saved(masks)
            if detail:
                return details(rows, indices, plan.receivers, offers, changes)
            return summarize(rows, indices)

        try:
            yield evaluate
        finally:
            saved = None
            cache = None


def run(args):
    plan = maskplan.load(args.plan, args.expect)
    offers, original = maskplan.prices(args.fees.read_bytes(), plan.receivers, set(), args.cutoff)
    changes = scenarios(args.changes.read_bytes(), offers)
    masks, indices = filters(plan.receivers, offers, changes, original)
    if args.gpu is not None and not args.details:
        return report(backend().totals(plan, masks, args.gpu), indices)
    rows = ranks(plan, masks, args.gpu, original.values())
    if args.details:
        return details(rows, indices, plan.receivers, offers, changes)
    return summarize(rows, indices)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("fees", type=Path, help="TSV with label, fee and group")
    parser.add_argument("changes", type=Path, help="TSV with scenario, group and fee (- to exclude)")
    parser.add_argument("--expect", required=True, help="SHA-256 from maskplan.py build")
    parser.add_argument("--cutoff", type=frontier.number, action="append", required=True)
    parser.add_argument("--gpu", metavar="NAME", help="use a matching OpenCL GPU on Linux")
    parser.add_argument("--details", action="store_true", help="one nearest receiver per query")
    args = parser.parse_args()
    out = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    try:
        out.writerows(run(args))
    except (OSError, ValueError, csv.Error, struct.error, RuntimeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
