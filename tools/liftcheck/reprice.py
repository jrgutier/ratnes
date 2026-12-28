#!/usr/bin/env python3
"""Compare independent changes in receiver fees without rereading the proof.

The scores describe positions and byte masks only. Validate every proposed
transfer with the ordinary checker before relying on it.
"""
import argparse
from array import array
from collections import defaultdict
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


_BYTE_COUNT = not hasattr(int, "bit_count")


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
    members = defaultdict(list)
    for i, label in enumerate(labels):
        group = offers[label][1]
        if group:
            members[group].append(i)
    return {group: maskplan.bitmap(indices) for group, indices in members.items()}


def filters(labels, offers, changes, original):
    return edited(group_masks(labels, offers), changes, original)


def _without(active, removed):
    """Subtract the intersection so wide receiver masks stay unsigned."""
    return active ^ (active & removed)


def edited(groups, changes, original):
    """Apply whole-group edits. Index equal receiver sets just once."""
    positions = {}
    indices = {}
    for name, edits in changes.items():
        remove = 0
        for group in edits:
            remove |= groups[group]
        for cutoff, active in original.items():
            mask = _without(active, remove)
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


class _Batch:
    """The minimum multiplicity of every conflict shared by adjacent queries."""

    def __init__(self, rows):
        if len(rows) == 1:
            self.key, self.pc, self.weights = rows[0]
            self.children = ()
            return
        mid = len(rows) // 2
        left, right = _Batch(rows[:mid]), _Batch(rows[mid:])
        self.children = left, right
        self.weights = maskplan.common_weights(left.weights, right.weights)

    def costs(self, masks, common, initial):
        # Each child owes only the additional multiplicities above its parent.
        # At a leaf these increments sum to exactly the original query weights.
        terms = ((masks[i], n) for i, n in maskplan.residual(self.weights, common))
        planes = compatibility.distances(terms, initial)
        if not self.children:
            yield self.key, self.pc, planes
        for child in self.children:
            yield from child.costs(masks, self.weights, planes)


def costs(plan):
    """Share bit planes within bounded batches while preserving query order."""
    stream = plan.weights()
    while True:
        rows = list(islice(stream, 32))
        if not rows:
            break
        # For short bitsets or unrelated queries the extra intersections can
        # cost more than they save. Sample only to choose the summation order.
        first = rows[0][2]
        if (len(plan.receivers) >= 2048 and len(rows) > 2 and first and
                len(first.keys() & rows[1][2].keys()) * 2 >= len(first)):
            yield from _Batch(rows).costs(plan.masks, {}, ())
        else:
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


class _Minimum:
    """Reuse a low-distance candidate set across filters for one query."""

    def __init__(self, planes, pc, count):
        self.planes = planes
        self.near = 0
        # Splitting short rows or a single search seldom repays the extra pass.
        if count >= 3 and len(planes) >= 6 and pc.bit_length() >= 2048:
            bits = (len(planes) + 1) // 2
            high = 0
            for mask in planes[bits:]:
                high |= mask
            self.near = _without(pc, high)
            self.low = planes[:bits]

    def find(self, eligible):
        # If any receiver has all high bits zero, every minimum and every
        # tie is in this subset. Otherwise use all the original bits.
        if self.near:
            hits = eligible & self.near
            if hits:
                return compatibility.minimum(self.low, hits)
        return compatibility.minimum(self.planes, eligible)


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
        search = _Minimum(planes, pc, len(order))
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
                distance, hits = search.find(eligible[i])
            winners[i] = hits
            first = (hits & -hits).bit_length() - 1
            # The byte counter would scan all the zeros before the first hit.
            # Keep the original positions in winners for later filter edits.
            span = hits >> first if _BYTE_COUNT and first > 0 else hits
            scores[i] = (distance, first, maskplan.count(span), counts[i])
        yield key, winners, scores


def _base_bytes(count, width, filters):
    per_row = 256 + filters * (256 + 4 * ((width + 29) // 30))
    return per_row * count


def base_cache(saved, width, original, budget=64 << 20):
    """Keep the full winning sets so subsets with ties stay exact."""
    base = list(dict.fromkeys(original))
    if _base_bytes(len(saved), width, len(base)) > budget:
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


SUMMARY = ("scenario", "cutoff", "exact", "one_cell", "multiple", "unavailable", "missing_cells")
UNAVAILABLE = 65535  # A valid distance is at most 2,051.


def report(totals, indices):
    yield SUMMARY
    for (name, cutoff), i in indices.items():
        yield (name, cutoff, *totals[i])


def adjust(counts, distance, step):
    if distance == UNAVAILABLE:
        counts[3] += step
    else:
        counts[min(distance, 2)] += step
        counts[4] += step * distance


def group_budget(count, groups, original):
    # Per distinct cutoff, each query can affect at most one removal.
    return len(set(original.values())) * (1024 + 4 * count + 512 * min(count, len(groups)))


def _promote(delta, nearest, original):
    # A cheaper match can change a bucket or reduce the cost in place.
    # Newly eligible queries add the new cost and have no old cost to remove.
    exact = one = admitted = cost = 0
    for best, prior in zip(nearest, original):
        if best >= prior:
            continue
        if best == 0:
            exact += 1
        elif best == 1:
            one += 1
        if prior == 1:
            one -= 1
        if prior == UNAVAILABLE:
            admitted += 1
        else:
            cost -= prior
        cost += best
    # Each newly admitted query enters exactly one of the first three buckets.
    delta[:] = exact, one, admitted - exact - one, -admitted, cost


class GroupSummary:
    """How the nearest distances change when one receiver group leaves or joins."""

    def __init__(self, rows, labels, offers, groups, original, cache=None, retain=False,
                 gain_budget=0):
        self.base = list(dict.fromkeys(original.values()))
        self.groups = groups
        self.gain_budget = gain_budget
        self.raised = {}
        self.nearest = {}
        self.totals = [[0] * 5 for _ in self.base]
        self.loss = [{} for _ in self.base]
        self.distances = [array("H") for _ in self.base]
        # Higher cutoffs are subsets. A surviving winner is still optimal.
        order = sorted(range(len(self.base)), key=self.base.__getitem__, reverse=True)
        for j, (_, pc, planes) in enumerate(rows):
            hits = 0
            backup = None
            search = _Minimum(planes, pc, len(order))
            for i in order:
                eligible = pc & self.base[i]
                if cache is None:
                    hits &= eligible
                    if not hits:
                        distance, hits = search.find(eligible)
                else:
                    winners, scores = cache[1][j]
                    hits = winners[i]
                    distance = scores[i][0]
                if distance is None:
                    distance = UNAVAILABLE
                if retain:
                    self.distances[i].append(distance)
                adjust(self.totals[i], distance, 1)
                if hits:
                    # Removal changes the minimum only if all hits belong to
                    # one group. Any hit identifies that candidate group.
                    group = offers[labels[hits.bit_length() - 1]][1]
                    backup = self.remove(i, search, eligible, group, hits, distance, backup)

    def remove(self, i, search, eligible, group, hits, distance, backup=None):
        # Only a group containing every tied winner can change the distance.
        if not group or hits & self.groups[group] != hits:
            return
        # For the same exclusion, the next cutoff can only remove receivers.
        # Retain every tie outside the group so any survivor proves the minimum.
        survivors = 0
        if backup is not None and backup[0] == group:
            _, other, tied = backup
            survivors = tied & eligible
        if not survivors:
            remaining = _without(eligible, self.groups[group])
            other, survivors = search.find(remaining)
        delta = self.loss[i].setdefault(group, [0] * 5)
        adjust(delta, distance, -1)
        adjust(delta, UNAVAILABLE if other is None else other, 1)
        return group, other, survivors

    def _measure(self, rows, gains, strictest):
        # A group's closest distance for a query is independent of the fee.
        # Save it if a higher fee could still qualify at a new cutoff. Give
        # priority to the smaller aggregate results requested this round.
        space = self.gain_budget - sum((512 + len(g)) * len(v) for g, v in gains.items())
        pending = {}
        searches = {}
        for group, targets in gains.items():
            known = self.nearest.get(group)
            if known is not None:
                for i, delta in targets.items():
                    _promote(delta, known, self.distances[i])
                continue
            n = len(self.distances[0])
            size = 512 + len(group) + n * self.distances[0].itemsize
            column = None
            if size <= space and strictest not in targets:
                column = array("H", [UNAVAILABLE]) * n
                pending[group] = column
                space -= size
            searches[group] = (self.groups[group], targets, column)
        if not searches:
            return
        for j, (_, pc, planes) in enumerate(rows):
            search = _Minimum(planes, pc, len(searches))
            for mask, targets, column in searches.values():
                best, _ = search.find(pc & mask)
                if best is None:
                    continue
                if column is not None:
                    column[j] = best
                for i, delta in targets.items():
                    prior = self.distances[i][j]
                    if best < prior:
                        adjust(delta, prior, -1)
                        adjust(delta, best, 1)
        for group, column in pending.items():
            self.nearest[group] = column
            self.gain_budget -= 512 + len(group) + column.itemsize * len(column)

    def evaluate(self, rows, original, changes):
        # Setting a group's fee either admits the entire group or excludes it.
        # Price increases can use the same group minimum at several cutoffs.
        positions = {mask: i for i, mask in enumerate(self.base)}
        gains = {}
        requests = {}
        for name, edits in changes.items():
            for cutoff, mask in original.items():
                i = positions[mask]
                delta = None
                if edits:
                    (group, fee), = edits.items()
                    if fee is None or fee < cutoff:
                        delta = self.loss[i].get(group)
                    elif self.groups[group] & mask != self.groups[group]:
                        delta = self.raised.get((group, i))
                        if delta is None:
                            delta = gains.setdefault(group, {}).setdefault(i, [0] * 5)
                requests[name, cutoff] = i, delta
        if gains:
            self._measure(rows, gains, positions[original[max(original)]])
            # A promoted group and the original eligible set determine the
            # same improvement at any fee that meets the cutoff. Publish
            # only complete totals, even if the caller stops reading early.
            for group, targets in gains.items():
                size = 512 + len(group)
                for i, delta in targets.items():
                    if size <= self.gain_budget:
                        self.raised[group, i] = delta
                        self.gain_budget -= size
        yield SUMMARY
        for (name, cutoff), (i, delta) in requests.items():
            counts = self.totals[i]
            if delta:
                counts = [a + b for a, b in zip(counts, delta)]
            yield name, cutoff, *counts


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
def prepare(plan, fees, cutoffs, gpu=None, *, cpu_mib=96):
    """Cache one plan for independent rounds of pricing in a single process.

    The returned function takes a TSV in bytes and returns report rows.
    Use one caller at a time, and keep the plan unchanged during the session.
    cpu_mib sets the CPU distance budget independently of the 64 MiB cache.
    """
    offers, original = maskplan.prices(fees, plan.receivers, set(), cutoffs)
    if not original or any(type(c) is not int or c < 0 for c in original):
        raise ValueError("provide at least one nonnegative integer cutoff")
    groups = group_masks(plan.receivers, offers)
    with ExitStack() as stack:
        cache = None
        summary = None
        can_index = False
        if gpu is None:
            if type(cpu_mib) is not int or cpu_mib < 1:
                raise ValueError("expected a positive CPU distance budget in MiB")
            # Budget twelve bit planes per query, plus Python integer overhead.
            size = (len(plan.receivers) + 7) // 8
            if plan.count * (1024 + 14 * size) > cpu_mib << 20:
                raise ValueError("plan exceeds the resident CPU limit, use streaming reprice.py")
            saved = list(costs(plan))
            reserve = group_budget(len(saved), groups, original)
            can_index = reserve <= 64 << 20
            budget = (64 << 20) - (reserve if can_index else 0)
            cache = base_cache(saved, len(plan.receivers), original.values(), budget)
            if cache is not None:
                budget -= _base_bytes(len(saved), len(plan.receivers), len(cache[0]))
        else:
            saved = stack.enter_context(backend().resident(plan, gpu))

        def evaluate(data, *, detail=False):
            nonlocal summary
            if saved is None:
                raise RuntimeError("pricing session is closed")
            changes = scenarios(data, offers, groups)
            if (gpu is None and not detail and can_index and
                    (summary is not None or len(changes) > 2) and
                    all(len(edit) <= 1 for edit in changes.values())):
                if summary is None:
                    summary = GroupSummary(saved, plan.receivers, offers, groups, original,
                                           cache, retain=True, gain_budget=budget)
                return summary.evaluate(saved, original, changes)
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
            summary = None


def run(args):
    plan = maskplan.load(args.plan, args.expect)
    offers, original = maskplan.prices(args.fees.read_bytes(), plan.receivers, set(), args.cutoff)
    changes = scenarios(args.changes.read_bytes(), offers)
    if (args.gpu is None and not args.details and len(changes) > 2 and
            all(not edit or list(edit.values()) == [None] for edit in changes.values())):
        groups = group_masks(plan.receivers, offers)
        if group_budget(plan.count, groups, original) <= 64 << 20:
            summary = GroupSummary(costs(plan), plan.receivers, offers, groups, original)
            return summary.evaluate((), original, changes)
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
