"""Deterministic assignment of independent diagnostic or search jobs."""
from pathlib import Path
import re


def options(parser):
    parser.add_argument("--weights", type=Path, metavar="FILE",
                        help="one TASK WORK per line, plus estimated MiB with --workers")
    parser.add_argument("--workers", type=Path, metavar="FILE",
                        help="one relative SPEED and job budget in MiB per shard, in shard order")


def numbers(fields, size, what):
    if len(fields) != size or not all(re.fullmatch("[0-9]+", s) and int(s) > 0 for s in fields):
        raise ValueError("expected %d positive integers for %s" % (size, what))
    return tuple(map(int, fields))


def read_weights(source, known, tasks, bounded):
    allowed = {str(task): task for task in known}
    weights = {}
    for row in source.read_text(encoding="ascii").splitlines():
        fields = row.split()
        if not fields or fields[0] not in allowed or allowed[fields[0]] in weights:
            raise ValueError("unknown or duplicate task in weights")
        values = numbers(fields[1:], 2 if bounded else 1, "task weight")
        weights[allowed[fields[0]]] = values if bounded else (values[0], 0)
    if not set(tasks) <= weights.keys():
        raise ValueError("missing weight for a selected task")
    return weights


def read_workers(source, count):
    if source is None:
        return [(1, 0)] * count
    workers = [numbers(line.split(), 2, "worker speed and memory")
               for line in source.read_text(encoding="ascii").splitlines()]
    if len(workers) != count:
        raise ValueError("expected one worker per shard")
    return workers


def place(weight, workers, loads):
    """Compare rational finish times exactly, breaking ties by worker number."""
    work, memory = weight
    best = None
    for i, (speed, budget) in enumerate(workers):
        if memory > budget:
            continue
        if best is None or (loads[i] + work) * workers[best][0] < (loads[best] + work) * speed:
            best = i
    return best


def assign(tasks, count, weights=None, workers=None, known=None):
    """Assign the full selection before considering any local results or claims."""
    if not 1 <= count <= len(tasks):
        raise ValueError("expected 1 <= shards <= selected tasks")
    if weights is None:
        if workers is not None:
            raise ValueError("--workers needs task weights and memory estimates")
        return [list(tasks[i::count]) for i in range(count)]
    costs = read_weights(weights, tasks if known is None else known, tasks, workers is not None)
    limits = read_workers(workers, count)

    def priority(task):
        work, memory = costs[task]
        return sum(budget >= memory for _, budget in limits), -work

    shards = [[] for _ in limits]
    loads = [0] * count
    for task in sorted(tasks, key=priority):
        target = place(costs[task], limits, loads)
        if target is None:
            raise ValueError("no worker has enough memory for task %s" % task)
        shards[target].append(task)
        loads[target] += costs[task][0]
    return shards
