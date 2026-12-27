#!/usr/bin/env python3
"""Find which proposed upgrades could cover every route from selected exits.

Each path needs one adequate replacement. A replacement stops that path,
so its gain cannot be added to a second replacement farther along. This is
a structural scheduling calculation. The checker must validate each link.
"""
import argparse
from bisect import bisect_left
from collections import defaultdict, deque
import csv
import hashlib
import json
from pathlib import Path
import sys

if __package__:
    from . import frontier, impact
else:
    import frontier
    import impact


def requests(raw, edits):
    needs = {}
    for row in frontier.records(raw, ("source", "exit", "need"), exact=True):
        key = frontier.number(row["source"]), frontier.number(row["exit"])
        if key not in edits or key in needs:
            raise ValueError("unexpected or repeated exit in needs")
        needs[key] = frontier.number(row["need"])
    if needs.keys() != edits.keys():
        raise ValueError("missing exit in needs")
    return needs


def offers(raw, graph):
    result = {}
    for row in frontier.records(raw, ("label", "group", "gain"), exact=True):
        tag = impact.gate(row["label"], graph)
        group = row["group"]
        gain = frontier.number(row["gain"])
        if not frontier.IDENTIFIER.fullmatch(group) or not gain:
            raise ValueError("each offer needs a group name and a positive gain")
        if (tag, group) in result:
            raise ValueError("duplicate offer for a row and group")
        result[tag, group] = gain
    return result


def retain(sets, mask):
    """The requirement to pick from a subset implies the one on a superset."""
    for prior in sets:
        if prior & mask == prior:
            return False
    sets.difference_update([prior for prior in sets if prior & mask == mask])
    sets.add(mask)
    return True


def ancestors(graph, altered, roots):
    """Build a reverse index including unpriced returns and mixed exits."""
    parents = {tag: [] for tag in roots}
    todo = list(parents)
    terminal = set()
    while todo:
        tag = todo.pop()
        for target in set(altered.get(tag, graph[tag])):
            if target < impact.GATE:
                terminal.add(tag)
            elif target != tag:
                if target not in graph:
                    raise ValueError("missing reachable gate row %d" % target)
                if target not in parents:
                    parents[target] = []
                    todo.append(target)
                parents[target].append(tag)
    return parents, terminal


def propagate(parents, terminal, available):
    """A bit for a group means that group can stop the path at some row.

    A path through a loop can only add choices to the loop-free path.
    Discarding supersets therefore preserves the answer even with cycles.
    """
    paths = {}
    queue = deque()
    for tag in terminal:
        mask = available.get(tag, 0)
        paths[tag] = (mask,)
        queue.append((tag, mask))
    while queue:
        tag, mask = queue.popleft()
        if mask not in paths[tag]:
            continue
        for parent in parents[tag]:
            if parent in terminal:
                # Its direct member exit already imposes a stronger requirement.
                continue
            prior = paths.get(parent)
            # Every stored mask already includes the offers at this parent.
            if prior is not None and mask in prior:
                continue
            extended = mask | available.get(parent, 0)
            # Most rows require just one choice list. Allocate a set only
            # when two paths impose incomparable requirements.
            if prior is None:
                paths[parent] = (extended,)
            elif isinstance(prior, tuple):
                only, = prior
                common = only & extended
                if common == only:
                    continue
                paths[parent] = (extended,) if common == extended else {only, extended}
            elif not retain(prior, extended):
                continue
            queue.append((parent, extended))
    if len(paths) != len(parents):
        raise ValueError("reachable gate row has no route to a member")
    return paths


def requirements(graph, edits, needs, choices, bits):
    """Share a walk among all deficits admitting exactly the same offers."""
    levels = sorted(set(choices.values()))
    batches = defaultdict(list)
    result = [()] * len(edits)
    for i, (key, (_, target)) in enumerate(edits.items()):
        if needs[key]:
            batches[bisect_left(levels, needs[key])].append((i, target))
    altered = impact.redirects(graph, edits)
    for level, batch in batches.items():
        eligible = {}
        if level < len(levels):
            for (tag, name), gain in choices.items():
                if gain >= levels[level]:
                    eligible[tag] = eligible.get(tag, 0) | bits[name]
        parents, terminal = ancestors(graph, altered, (tag for _, tag in batch))
        paths = propagate(parents, terminal, eligible)
        for i, tag in batch:
            result[i] = tuple(sorted(paths[tag]))
    return result, len(batches)


def minimal_plans(clauses):
    """Enumerate inclusion-minimal selections only when explicitly requested."""
    plans = {0}
    for mask in sorted(clauses, key=lambda x: bin(x).count("1")):
        next_plans = {p for p in plans if p & mask}
        for p in plans - next_plans:
            rest = mask
            while rest:
                bit = rest & -rest
                retain(next_plans, p | bit)
                rest ^= bit
        plans = next_plans
        if not plans:
            break
    return sorted(plans, key=lambda x: (bin(x).count("1"), x))


def describe(graph, edits, needs, choices, plans=False):
    groups = sorted({name for _, name in choices})
    bits = {name: 1 << i for i, name in enumerate(groups)}

    def names(mask):
        return [name for name in groups if mask & bits[name]]

    paths, walks = requirements(graph, edits, needs, choices, bits)
    profiles = defaultdict(list)
    clauses = set()
    for key, path in zip(edits, paths):
        profiles[path].append(list(key))
        for mask in path:
            retain(clauses, mask)
    report = dict(scope="conditional path coverage only", groups=groups,
                  selected=len(edits), walks=walks, blocked=len(profiles.get((0,), [])),
                  requirements=[names(m) for m in sorted(clauses)],
                  profiles=[dict(exits=refs, requirements=[names(m) for m in path])
                            for path, refs in profiles.items()])
    if plans:
        report["minimal_plans"] = [names(m) for m in minimal_plans(clauses)]
    return report


def run(args):
    graph, files = impact.read_index(args.index, args.expect)
    raw = {key: getattr(args, key).read_bytes() for key in ("edits", "needs", "offers")}
    edits = impact.changes(raw["edits"], graph)
    needs = requests(raw["needs"], edits)
    menu = offers(raw["offers"], graph)
    report = describe(graph, edits, needs, menu, args.plans)
    report["inputs"] = {key: hashlib.sha256(data).hexdigest() for key, data in raw.items()}
    report.update(index_sha256=args.expect, books=len(files))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", type=Path, required=True, help="routing index from impact.py")
    parser.add_argument("--expect", required=True, help="expected index SHA-256")
    parser.add_argument("--edits", type=Path, required=True, help="selected exits in impact.py format")
    parser.add_argument("--needs", type=Path, required=True, help="TSV with source, exit, need")
    parser.add_argument("--offers", type=Path, required=True, help="TSV with label, group, gain")
    parser.add_argument("--plans", action="store_true", help="list minimal group sets, potentially exponential")
    args = parser.parse_args()
    try:
        print(json.dumps(run(args), sort_keys=True))
    except (OSError, ValueError, OverflowError, csv.Error) as exc:
        print("offers: %s" % exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
