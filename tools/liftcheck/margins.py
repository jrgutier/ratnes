"""Cost an existing assignment after an opening was partitioned into branches.

This is arithmetic on a supplied layout. Only the checker can establish that
the predicates cover the incoming states and that the fees are justified.
"""
from collections import defaultdict, namedtuple
import csv
import hashlib
import json

if __package__:
    from . import frontier
else:
    import frontier

Visit = namedtuple("Visit", "root row seed arm dest stage slot price fee margin")
ROUTE = "root original_row seed arm new_index dest stage slot price fee total".split()


def layout(raw, starts):
    arms = defaultdict(dict)
    for row in frontier.records(raw, ("seed", "arm", "dest"), exact=True):
        seed, arm, dest = (frontier.number(row[k]) for k in ("seed", "arm", "dest"))
        if arm in arms[seed]:
            raise ValueError("duplicate branch %d of start %d" % (arm, seed))
        arms[seed][arm] = dest
    if not starts or arms.keys() != starts:
        raise ValueError("the layout must cover exactly the original starts")
    for seed, choices in arms.items():
        if sorted(choices) != list(range(len(choices))):
            raise ValueError("branches of start %d must be consecutive from zero" % seed)
    return arms


def reconcile(source, branches, raw, threshold):
    destinations, fees, visits = {}, {}, {}
    indices = defaultdict(set)
    for row in frontier.records(raw, ROUTE):
        root, index, seed, arm, new, dest, slot, price, fee, total = (
            frontier.number(row[k]) for k in ROUTE if k != "stage")
        if (root, index) not in source or source[root, index][0] != seed:
            raise ValueError("unknown or changed arrival at root %d row %d" % (root, index))
        if branches[seed].get(arm) != dest:
            raise ValueError("unexpected branch or destination for start %d" % seed)
        if (root, index, arm) in visits or new in indices[root]:
            raise ValueError("duplicate branch visit or new row at root %d" % root)
        indices[root].add(new)
        stage = row["stage"]
        if not frontier.IDENTIFIER.fullmatch(stage) or fees.setdefault(stage, fee) != fee:
            raise ValueError("invalid book name or inconsistent fee for " + stage)
        if destinations.setdefault(dest, (stage, slot)) != (stage, slot):
            raise ValueError("destination %d has conflicting assignments" % dest)
        charge = source[root, index][1]
        if price < charge or (len(branches[seed]) == 1 and price != charge) or price + fee != total:
            raise ValueError("inconsistent payment at root %d row %d" % (root, index))
        visits[root, index, arm] = Visit(root, index, seed, arm, dest, stage, slot, price, fee, total - threshold)
    expected = sum(len(branches[seed]) for seed, _, _ in source.values())
    if len(visits) != expected:
        raise ValueError("expected %d branch visits, got %d" % (expected, len(visits)))
    for root, rows in indices.items():
        if sorted(rows) != list(range(len(rows))):
            raise ValueError("new rows of root %d must be consecutive from zero" % root)
    return list(visits.values())


def summary(rows):
    short = [v for v in rows if v.margin < 0]
    return {"visits": len(rows), "minimum_margin": min(v.margin for v in rows),
            "short_visits": len(short), "short_starts": len({v.seed for v in short}),
            "short_destinations": len({v.dest for v in short}),
            "short_slots": len({(v.stage, v.slot) for v in short})}


def groups(rows, key):
    bins = defaultdict(list)
    for v in rows:
        bins[key(v)].append(v)
    for label in sorted(bins):
        yield label, bins[label]


def pending(path, rows, scale, credits=None):
    """One work item per affected book and slot, using its least payment."""
    with path.open("x", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, delimiter="\t", lineterminator="\n")
        fields = "stage slot visits short_visits destinations root row seed arm price fee deficit extra_ticks".split()
        writer.writerow(fields + (["projected_credit"] if credits else []))
        for (stage, slot), group in groups(rows, lambda v: (v.stage, v.slot)):
            worst = min(group, key=lambda v: (v.margin, v.root, v.row, v.arm))
            if worst.margin < 0:
                values = [stage, slot, len(group), sum(v.margin < 0 for v in group),
                          len({v.dest for v in group}), worst.root, worst.row, worst.seed, worst.arm,
                          worst.price, worst.fee, -worst.margin, -(worst.margin // scale)]
                writer.writerow(values + ([credits.get(worst.root, 0)] if credits else []))


def summaries(rows):
    return {"overall": summary(rows),
            "roots": {str(k): summary(v) for k, v in groups(rows, lambda v: v.root)},
            "books": {k: summary(v) for k, v in groups(rows, lambda v: v.stage)}}


def project(rows, choices):
    """Keep the checked arithmetic and the hypothetical credits separate."""
    roots = {v.root for v in rows}
    credits = {}
    for root, units in choices:
        key, amount = frontier.number(root), frontier.number(units)
        if key not in roots or key in credits:
            raise ValueError("unknown or repeated root %d in --project-credit" % key)
        credits[key] = amount
    return credits, [v._replace(margin=v.margin + credits.get(v.root, 0)) for v in rows]


def print_counts(data):
    for name, s in [("all", data["overall"]), *data["books"].items()]:
        print("%s   minimum margin %+d   %d/%d visits short   %d slots to revisit" %
              (name, s["minimum_margin"], s["short_visits"], s["visits"], s["short_slots"]))


def report(args):
    if not 0 <= args.prefix < args.target or args.scale <= 0:
        raise ValueError("require 0 <= prefix < target and positive scale")
    threshold = (args.target - args.prefix) * args.scale + 1
    data = {name: getattr(args, name).read_bytes() for name in ("source", "layout", "routes")}
    source = frontier.arrivals(data["source"])
    branches = layout(data["layout"], {seed for seed, _, _ in source.values()})
    rows = reconcile(source, branches, data["routes"], threshold)
    out = {"prefix": args.prefix, "target": args.target, "scale": args.scale, "threshold": threshold,
           "inputs": {name: hashlib.sha256(raw).hexdigest() for name, raw in data.items()},
           "arrivals": len(source), "starts": len(branches), **summaries(rows)}
    if args.project_credit:
        credits, projected = project(rows, args.project_credit)
        out["projection"] = {"credits": {str(k): v for k, v in credits.items()}, **summaries(projected)}
        if args.projected_pending:
            pending(args.projected_pending, projected, args.scale, credits)
    elif args.projected_pending:
        raise ValueError("--projected-pending requires --project-credit")
    if args.pending:
        pending(args.pending, rows, args.scale)
    if args.json:
        print(json.dumps(out, sort_keys=True, indent=2))
    else:
        print("Cutoff %d units. Arithmetic only, no checker verdict." % threshold)
        print_counts(out)
        if "projection" in out:
            print("Projected only, assuming additional units per root " +
                  ", ".join("%s=%d" % (k, v) for k, v in sorted(credits.items())))
            print_counts(out["projection"])
    return 0
