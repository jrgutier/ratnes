#!/usr/bin/env python3
"""Split a lower-bound search across machines and gather candidate books.

Only a caller-supplied local writer is executed. The queue contains data.
Neither a complete queue nor a successful writer is a proof.
"""
import argparse
from contextlib import contextmanager
import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time

if __package__:
    from . import frontier, margins, pool, scheduling
else:
    import frontier
    import margins
    import pool
    import scheduling

VERSION = 1
SOURCES = ("source.tsv", "coverage.tsv", "source.seed", "groups.tsv")
PRODUCTS = ("sample.ids", "sample.seed", "span", "depths", "candidate.rltj", "writer.log")
FRAME_BOOK = "candidate-frames.rltj"
DIRECTORIES = ("running", "results", "failures")


def encode(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def snapshot(data, settings):
    plan, catalogue = frontier.prepare(*data, settings)
    hashes = {name: sha(raw) for name, raw in zip(SOURCES, data) if raw is not None}
    blob = encode({"version": VERSION, "settings": settings, "inputs": hashes, "plan": plan})
    return blob, plan, catalogue


def create(args):
    paths = (args.source, args.coverage, args.seeds, args.groups)
    data = [p.read_bytes() if p else None for p in paths]
    settings = dict(prefix=args.prefix, target=args.target, scale=args.scale, size=args.size, credits=args.credit,
                    primary=frontier.digest(args.primary), image=frontier.digest(args.image))
    if args.previous or args.offer:
        previous = args.previous.read_bytes() if args.previous else None
        offers = [(name, Path(path).read_bytes()) for name, path in args.offer]
        data[1], settings["credits"] = frontier.extend_menu(data[0], data[1], previous, offers, args.credit)
        if previous is not None:
            settings["previous"] = sha(previous)
        settings["offers"] = {name: sha(raw) for name, raw in offers}
    elif not args.coverage:
        raise ValueError("supply --coverage, --previous or at least one --offer")
    return publish(args, data, settings)


def pool_inputs(args):
    if args.scale <= 0:
        raise ValueError("expected a positive price scale")
    data, span, metadata = pool.combine(args.input, args.widen, args.scale, args.merge_cell)
    settings = dict(prefix=0, target=span, scale=args.scale, size=args.size, credits=[],
                    primary=sha(encode(metadata)), image=frontier.digest(args.image),
                    pool=metadata, min_depth=args.min_depth)
    return publish(args, data, settings)


def publish(args, data, settings):
    # Keep the original seven-interval plan encoding stable for existing queues.
    if args.max_depth != 7:
        settings["max_depth"] = args.max_depth
    if args.uniform_depth:
        settings["uniform_depth"] = True
    if args.with_frames:
        settings["with_frames"] = True
    if args.sum_limit:
        settings["sum_limits"] = args.sum_limit
    blob, plan, _ = snapshot(data, settings)
    write_queue(args.queue, data, blob)
    print("Campaign", sha(blob))
    print("Visits", sum(map(len, plan["visits"].values())), "starts", len(plan["visits"]),
          "reused", len(plan["reuse"]), "pending", len(plan["visits"]) - len(plan["reuse"]),
          "jobs", len(plan["shards"]))
    return 0


def write_queue(root, data, blob):
    root.mkdir(mode=0o700)
    for name, raw in zip(SOURCES, data):
        if raw is not None:
            (root / name).write_bytes(raw)
    for name in DIRECTORIES:
        (root / name).mkdir()
    (root / "plan.json").write_bytes(blob)


def read_inputs(root):
    return [None if name == "groups.tsv" and not (root / name).exists() else (root / name).read_bytes()
            for name in SOURCES]


def load(args):
    root = args.queue
    for name in DIRECTORIES:
        folder = root / name
        if folder.is_symlink() or not folder.is_dir():
            raise ValueError("expected queue directory " + name)
    for name in (*SOURCES, "plan.json"):
        if (root / name).is_symlink():
            raise ValueError("expected regular snapshot file " + name)
    blob = (root / "plan.json").read_bytes()
    campaign = sha(blob)
    if args.expect and args.expect != campaign:
        raise ValueError("unexpected campaign")
    settings = json.loads(blob)["settings"]
    rebuilt, plan, catalogue = snapshot(read_inputs(root), settings)
    if rebuilt != blob:
        raise ValueError("plan or snapshot changed")
    return campaign, settings, plan, catalogue


def book_digest(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing candidate book")
    with path.open("rb") as f:
        if f.read(4) != b"RLTJ" or not f.read(1):
            raise ValueError("expected a joint book beginning with RLTJ")
    return frontier.digest(path)


def products(shard):
    return PRODUCTS + ((FRAME_BOOK,) if shard.get("with_frames") else ())


def receipt(folder, campaign, index, shard, catalogue, provenance):
    """Bind files to their assignment. Format and proof checks still belong to liftcheck."""
    for name, raw in frontier.inputs(catalogue, shard).items():
        file = folder / name
        if file.is_symlink() or file.read_bytes() != raw:
            raise ValueError("job %d has unexpected %s" % (index, name))
    log = folder / "writer.log"
    if log.is_symlink() or not log.is_file():
        raise ValueError("job %d has no writer log" % index)
    record = {"campaign": campaign, "job": index, "assignment": shard,
              "book": book_digest(folder / "candidate.rltj"),
              "log": frontier.digest(log), "provenance": provenance}
    if shard.get("with_frames"):
        record["frames"] = book_digest(folder / FRAME_BOOK)
    return encode(record)


def verify(folder, campaign, index, shard, catalogue):
    path = folder / "receipt.json"
    if folder.is_symlink() or not folder.is_dir() or path.is_symlink():
        raise ValueError("invalid result for job %d" % index)
    data = path.read_bytes()
    record = json.loads(data)
    provenance = record["provenance"]
    if not isinstance(provenance, dict) or set(provenance) != {"writer", "config"} or any(
            not isinstance(value, str) or len(value) != 64 or bytes.fromhex(value).hex() != value
            for value in provenance.values()):
        raise ValueError("invalid writer or configuration digest")
    if data != receipt(folder, campaign, index, shard, catalogue, provenance):
        raise ValueError("result mismatch for job %d" % index)
    return record


class MemoryPressure(ValueError):
    """The worker needs to leave this job for another machine or a later attempt."""


def available_kib():
    """Linux's estimate of usable memory, including reclaimable cache."""
    with open("/proc/meminfo", encoding="ascii") as info:
        for line in info:
            fields = line.split()
            if len(fields) == 3 and fields[0] == "MemAvailable:" and fields[2] == "kB":
                return int(fields[1])
    raise ValueError("--reserve-mib requires Linux MemAvailable in /proc/meminfo")


def check_reserve(details):
    if "reserve_mib" not in details:
        return
    available = available_kib()
    details["min_available_kib"] = min(available, details.get("min_available_kib", available))
    if available < 1024 * details["reserve_mib"]:
        raise MemoryPressure("only %d KiB available, releasing job %d" % (available, details["job"]))


def wait_measured(proc, seconds, details):
    """Reap just this invocation. RUSAGE_CHILDREN would mix jobs on the same worker."""
    if sys.platform not in ("linux", "darwin") or not hasattr(os, "wait4"):
        return proc.wait(timeout=seconds)
    deadline = time.monotonic() + seconds
    delay = 0.001
    while True:
        pid, status, usage = os.wait4(proc.pid, os.WNOHANG)
        if pid:
            proc.returncode = os.waitstatus_to_exitcode(status)
            rss = usage.ru_maxrss
            details["maxrss_kib"] = (rss + 1023) // 1024 if sys.platform == "darwin" else rss
            return proc.returncode
        left = deadline - time.monotonic()
        if left <= 0:
            raise subprocess.TimeoutExpired(proc.args, seconds)
        time.sleep(min(left, delay))
        delay = min(delay * 2, 0.05)


def wait_writer(proc, details):
    timeout = details["timeout"]
    if "reserve_mib" not in details:
        return wait_measured(proc, timeout, details)
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(proc.args, timeout)
        try:
            return wait_measured(proc, min(1, remaining), details)
        except subprocess.TimeoutExpired:
            check_reserve(details)


def invoke(folder, args, shard, details):
    # The adapter and its arguments come exclusively from the local command line.
    cmd = [str(p.resolve()) for p in (args.writer, args.config, args.image, folder / "candidate.rltj")]
    depth = max(shard["depths"])
    env = dict(os.environ, BWSEED=str((folder / "sample.seed").resolve()),
               BWPROGRESS=str((folder / "writer.progress").resolve()), RS6_DEPTH=str(depth))
    if depth <= 9:
        env["RS6_ORDER"] = "".join(map(str, shard["depths"]))
    else:
        env.pop("RS6_ORDER", None)
    check_reserve(details)
    with (folder / "writer.log").open("xb") as log:
        with subprocess.Popen(cmd, cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=log,
                              stderr=subprocess.STDOUT, start_new_session=True) as proc:
            try:
                code = wait_writer(proc, details)
            except BaseException:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                raise
    return code


def record_attempt(history, folder, details):
    """Keep each attempt separate, including attempts that end at a resource limit."""
    if history is None:
        return
    dest = Path(tempfile.mkdtemp(prefix="job-%d-" % details["job"], dir=history))
    logs = {}
    for name in ("writer.log", "writer.progress"):
        source = folder / name
        if source.is_file() and not source.is_symlink():
            shutil.copyfile(source, dest / name)
            logs[name] = frontier.digest(dest / name)
    # This file appears last. Diagnostic logs are never used to complete a job.
    (dest / "attempt.tmp").write_bytes(encode(dict(details, logs=logs)))
    (dest / "attempt.tmp").rename(dest / "attempt.json")
    print("Attempt", dest, flush=True)


def run_attempt(folder, args, campaign, index, shard, catalogue, provenance, image):
    details = dict(campaign=campaign, job=index, provenance=provenance,
                   timeout=args.timeout, exit=None, outcome="failed")
    if args.reserve_mib is not None:
        details["reserve_mib"] = args.reserve_mib
    start = time.monotonic_ns()
    try:
        details["exit"] = invoke(folder, args, shard, details)
        if details["exit"]:
            raise ValueError("writer exited with status %d" % details["exit"])
        for name, expected in dict(provenance, image=image).items():
            if frontier.digest(getattr(args, name)) != expected:
                raise ValueError(name + " changed while the writer ran")
        raw = receipt(folder, campaign, index, shard, catalogue, provenance)
        details.update(outcome="candidate", receipt=sha(raw))
        return raw
    except subprocess.TimeoutExpired:
        details["outcome"] = "timeout"
        raise
    except MemoryPressure:
        details["outcome"] = "memory"
        raise
    finally:
        details["elapsed_ns"] = time.monotonic_ns() - start
        record_attempt(args.history, folder, details)


def run_job(args, campaign, index, shard, catalogue, image):
    root, key = args.queue, str(index)
    provenance = {name: frontier.digest(getattr(args, name)) for name in ("writer", "config")}
    with tempfile.TemporaryDirectory(dir=root / "running", prefix=key + "-") as tmp:
        folder = Path(tmp)
        for name, raw in frontier.inputs(catalogue, shard).items():
            (folder / name).write_bytes(raw)
        try:
            raw = run_attempt(folder, args, campaign, index, shard, catalogue, provenance, image)
        except MemoryPressure:
            # A shortage is local to this worker. Leave fresh jobs available elsewhere.
            raise
        except (OSError, ValueError, subprocess.TimeoutExpired):
            log = folder / "writer.log"
            if log.is_file() and not log.is_symlink():
                log.replace(root / "failures" / (key + ".log"))
            raise
        # Rename the complete directory at once. Publish only the fixed data files.
        result = folder / "result"
        result.mkdir()
        for name in products(shard):
            (folder / name).rename(result / name)
        (result / "receipt.json").write_bytes(raw)
        result.rename(root / "results" / key)


@contextmanager
def claim(root, index, required):
    lock = root / "running" / str(index)
    try:
        lock.mkdir()
    except FileExistsError:
        if required:
            raise ValueError("job %d is already running" % index)
        yield False
        return
    try:
        yield True
    finally:
        lock.rmdir()


def distribution(args, campaign, shards, count):
    groups = scheduling.assign(range(len(shards)), count, args.weights, args.workers)
    plan = {"campaign": campaign, "assignments": groups}
    return dict(plan, schedule=sha(encode(plan)))


def schedule(args):
    campaign, _, plan, _ = load(args)
    print(json.dumps(distribution(args, campaign, plan["shards"], args.shards), indent=2))
    return 0


def work_indices(args, campaign, shards):
    if args.shard is None:
        if args.weights or args.workers or args.expect_schedule:
            raise ValueError("specify --shard I N when using a schedule")
        if args.job is None:
            return range(len(shards))
        if not 0 <= args.job < len(shards):
            raise ValueError("job out of range")
        return [args.job]
    part, count = args.shard
    if args.job is not None or not 1 <= part <= count:
        raise ValueError("use --shard I N without --job and with 1 <= I <= N")
    plan = distribution(args, campaign, shards, count)
    if args.expect_schedule is not None and args.expect_schedule != plan["schedule"]:
        raise ValueError("unexpected schedule")
    return plan["assignments"][part - 1]


def work(args):
    campaign, settings, plan, catalogue = load(args)
    if frontier.digest(args.image) != settings["image"]:
        raise ValueError("wrong image for this campaign")
    shards = plan["shards"]
    indices = work_indices(args, campaign, shards)
    if args.limit < 1:
        raise ValueError("job limit must be positive")
    if args.reserve_mib is not None and args.reserve_mib < 1:
        raise ValueError("memory reserve must be positive")
    if args.history is not None:
        args.history.mkdir(mode=0o700, exist_ok=True)
    finished = 0
    for i in indices:
        result = args.queue / "results" / str(i)
        failed = args.queue / "failures" / ("%d.log" % i)
        if result.is_symlink():
            raise ValueError("invalid result for job %d" % i)
        if result.exists():
            if args.job is not None:
                verify(result, campaign, i, shards[i], catalogue)
                print("Already has a candidate for job", i)
                return 0
            continue
        if args.job is None and failed.exists():
            continue
        with claim(args.queue, i, args.job is not None) as acquired:
            if not acquired or result.exists() or (args.job is None and failed.exists()):
                continue
            run_job(args, campaign, i, shards[i], catalogue, settings["image"])
            print("Candidate for job", i, "in campaign", campaign, flush=True)
            finished += 1
            if finished == args.limit:
                return 0
    if not finished:
        print("No unclaimed job. Use --job to retry a failed job.")
    return 0


def copy_result(src, dest, record, campaign, index, shard, catalogue):
    dest.mkdir()
    for name in products(shard):
        shutil.copyfile(src / name, dest / name)
    raw = receipt(dest, campaign, index, shard, catalogue, record["provenance"])
    if raw != encode(dict(record, job=index, campaign=campaign)):
        raise ValueError("job %d changed during transfer" % index)
    (dest / "receipt.json").write_bytes(raw)


def select_splits(args, jobs):
    if args.size < 1:
        raise ValueError("split size must be positive")
    if args.job:
        selected = set(args.job)
        if len(selected) != len(args.job) or min(selected) < 0 or max(selected) >= len(jobs):
            raise ValueError("duplicate or invalid job number")
    else:
        selected = {j["job"] for j in jobs if j["state"] == args.state and j["starts"] > args.size}
    if not selected:
        raise ValueError("no matching jobs larger than the requested size")
    for i in selected:
        if jobs[i]["state"] not in ("failed", "pending") or jobs[i]["starts"] <= args.size:
            raise ValueError("job %d must be pending or failed and exceed the split size" % i)
    return selected


def regroup(shards, selected, size):
    """Give each piece its own group, leaving other assignments in their original order."""
    groups = ["seed\tgroup\n"]
    pieces = []
    for i, shard in enumerate(shards):
        ids = shard["ids"]
        step = size if i in selected else len(ids)
        for first in range(0, len(ids), step):
            part = ids[first:first + step]
            groups.extend("%d\t%d\n" % (seed, len(pieces)) for seed in part)
            pieces.append((i, part))
    return "".join(groups).encode(), pieces


def split(args):
    """Retry smaller pieces in a fresh campaign without invalidating completed work."""
    if args.output.exists() or args.output.is_symlink():
        raise ValueError("split destination already exists")
    old, settings, plan, jobs = inventory(args)
    selected = select_splits(args, jobs)
    data = read_inputs(args.queue)
    if sha(snapshot(data, settings)[0]) != old:
        raise ValueError("source changed during split")
    data[-1], pieces = regroup(plan["shards"], selected, args.size)
    blob, new, catalogue = snapshot(data, settings)
    if [s["ids"] for s in new["shards"]] != [ids for _, ids in pieces]:
        raise ValueError("split changed the requested assignments")
    campaign = sha(blob)
    copied = 0
    with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
        stage = Path(tmp) / "queue"
        write_queue(stage, data, blob)
        for j, (i, _) in enumerate(pieces):
            record = jobs[i]["receipt"]
            if record is not None:
                src = args.queue / "results" / str(i)
                copy_result(src, stage / "results" / str(j), record, campaign, j, new["shards"][j], catalogue)
                copied += 1
        stage.rename(args.output)
    print("Campaign", campaign)
    print("Split", len(selected), "jobs from", old, "into", len(pieces) - len(jobs) + len(selected), "pieces")
    print("Candidates retained", copied, "jobs pending", len(pieces) - copied)
    return 0


def export(args):
    """Copy data for an offline worker, with only the explicitly requested results."""
    campaign, _, plan, catalogue = load(args)
    if args.output.exists() or args.output.is_symlink():
        raise ValueError("export destination already exists")
    if len(set(args.job)) != len(args.job) or any(i < 0 or i >= len(plan["shards"]) for i in args.job):
        raise ValueError("duplicate or invalid job number")
    with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
        stage = Path(tmp) / "queue"
        stage.mkdir(mode=0o700)
        for name in DIRECTORIES:
            (stage / name).mkdir()
        for name in (*SOURCES, "plan.json"):
            src = args.queue / name
            if src.exists():
                shutil.copyfile(src, stage / name)
        load(argparse.Namespace(queue=stage, expect=campaign))
        for i in args.job:
            shard = plan["shards"][i]
            src = args.queue / "results" / str(i)
            record = verify(src, campaign, i, shard, catalogue)
            copy_result(src, stage / "results" / str(i), record, campaign, i, shard, catalogue)
        stage.rename(args.output)
    print("Exported", campaign, "with", len(args.job), "candidate jobs")
    return 0


def merge(args):
    """Accept exact packets from an offline worker or an earlier grouping of the same problem."""
    campaign, settings, plan, catalogue = load(args)
    other = argparse.Namespace(queue=args.source_queue, expect=args.source_expect)
    source_id, old, _, jobs = inventory(other)
    for key in ("primary", "image", "scale", "target", "prefix", "credits"):
        if settings[key] != old[key]:
            raise ValueError("different " + key)
    if settings.get("with_frames", False) != old.get("with_frames", False):
        raise ValueError("different frame book requirements")
    for name in SOURCES[:3]:
        if frontier.digest(args.queue / name) != frontier.digest(args.source_queue / name):
            raise ValueError("different " + name)
    index = {encode(shard): i for i, shard in enumerate(plan["shards"])}
    added = 0
    for job in jobs:
        record = job["receipt"]
        if not record or encode(record["assignment"]) not in index:
            continue
        i = index[encode(record["assignment"])]
        with claim(args.queue, i, True):
            src = args.source_queue / "results" / str(job["job"])
            dest = args.queue / "results" / str(i)
            if dest.exists():
                current = verify(dest, campaign, i, plan["shards"][i], catalogue)
                if any(current.get(k) != record.get(k) for k in ("book", "frames")):
                    raise ValueError("different candidates for job %d" % i)
                continue
            with tempfile.TemporaryDirectory(dir=args.queue / "running") as tmp:
                stage = Path(tmp) / "result"
                copy_result(src, stage, record, campaign, i, plan["shards"][i], catalogue)
                stage.rename(dest)
                added += 1
    print("Imported", added, "matching jobs from", source_id)
    return 0


def inventory(args):
    campaign, settings, plan, catalogue = load(args)
    results = args.queue / "results"
    allowed = {str(i) for i in range(len(plan["shards"]))}
    for path in results.iterdir():
        # macOS on an NFS share may add an AppleDouble file beside each directory.
        metadata = path.name == ".DS_Store" or (path.name.startswith("._") and path.name[2:] in allowed)
        if metadata and not path.is_symlink() and path.is_file():
            continue
        if path.name not in allowed or path.is_symlink() or not path.is_dir():
            raise ValueError("unexpected or duplicate job in results")
    jobs = []
    for i, shard in enumerate(plan["shards"]):
        folder = results / str(i)
        record = None
        state = "pending"
        if folder.exists():
            record = verify(folder, campaign, i, shard, catalogue)
            state = "candidate"
        elif (args.queue / "running" / str(i)).exists():
            state = "running"
        elif (args.queue / "failures" / ("%d.log" % i)).exists():
            state = "failed"
        jobs.append(dict(job=i, state=state, starts=len(shard["ids"]), visits=shard["visits"], receipt=record))
    return campaign, settings, plan, jobs


def report(args):
    campaign, settings, plan, jobs = inventory(args)
    remaining = [job for job in jobs if job["state"] != "candidate"]
    summary = dict(campaign=campaign, target=settings["target"], threshold=plan["threshold"],
                   visits=sum(map(len, plan["visits"].values())), starts=len(plan["visits"]),
                   reused=len(plan["reuse"]), jobs=len(jobs), pending=len(remaining),
                   pending_starts=sum(job["starts"] for job in remaining),
                   pending_visits=sum(job["visits"] for job in remaining))
    if args.command == "status":
        if args.json:
            print(json.dumps(dict(summary, assignments=jobs), indent=2))
        else:
            print("Campaign", campaign, "target", settings["target"])
            for job in jobs:
                print("Job {job}  {state}  {starts} starts  {visits} visits".format(**job))
            print("Remaining", summary["pending_starts"], "starts,", summary["pending_visits"], "visits")
    elif not remaining:
        aliases = None
        if "pool" in settings:
            aliases = pool.origins((args.queue / "source.tsv").read_bytes(), settings)
        write_handoff(args.output, summary, settings, plan, jobs, aliases)
        print("Candidate handoff written to", args.output)
    if remaining:
        if args.command == "collect":
            print("Incomplete campaign, no handoff written", file=sys.stderr)
        return 1
    if not getattr(args, "json", False):
        print("All candidates accounted for. No checker verdict.")
    return 0


def write_handoff(path, summary, settings, plan, jobs, aliases=None):
    picks = {i: ("reuse", *values) for i, values in plan["reuse"].items()}
    for job in jobs:
        shard = job["receipt"]["assignment"]
        for slot, (seed, depth) in enumerate(zip(shard["ids"], shard["depths"])):
            picks[seed] = ("candidate", job["job"], slot, settings["scale"] * (1 + depth))
    with path.open("x", encoding="utf-8", newline="") as out:
        writer = csv.writer(out, delimiter="\t", lineterminator="\n")
        frames = ("frames_sha256",) if settings.get("with_frames") else ()
        extra = () if aliases is None else ("origin", "pool_seed")
        writer.writerow(("campaign", "root", "row", "seed", "charge", "kind", "book_or_job", "slot",
                         "planned_fee", "book_sha256") + frames + extra)
        for seed, visits in sorted(plan["visits"].items()):
            kind, name, slot, fee = picks[seed]
            record = jobs[name]["receipt"] if kind == "candidate" else {}
            for root, row, charge in visits:
                original = seed
                if aliases is not None:
                    origin, root, original, charge = aliases[root, row, seed]
                    extra = (origin, seed)
                writer.writerow((summary["campaign"], root, row, original, charge, kind, name, slot, fee,
                                 record.get("book", "")) + ((record.get("frames", ""),) if frames else ()) + extra)


def plan_options(plan, shared, cost):
    shared.add_argument("--input", nargs=5, action="append", required=True,
                        metavar=("NAME", "PRIMARY", "SEEDS", "VISITS", "REMAINING"),
                        help="selected visits and frames remaining after this prefix (repeatable)")
    merge = shared.add_mutually_exclusive_group()
    merge.add_argument("--widen", type=pool.address, action="append", default=[], metavar="CELL",
                       help="union the listed RAM masks together, allowing extra combinations (repeatable)")
    merge.add_argument("--merge-cell", type=pool.address, action="append", default=[], metavar="CELL",
                       help="merge one RAM mask per pass, decimal or 0x hex (repeatable, in order)")
    shared.add_argument("--min-depth", type=int, default=1, help="try at least this many intervals")
    shared.add_argument("--scale", type=int, required=True)
    for key in ("source", "layout", "routes"):
        cost.add_argument("--" + key, type=Path, required=True)
    cost.add_argument("--project-credit", nargs=2, action="append", default=[], metavar=("ROOT", "UNITS"),
                      help="also estimate the effect of extra credit on all visits from a root (repeatable)")
    pending = cost.add_mutually_exclusive_group()
    pending.add_argument("--pending", type=Path, help="write one row per underpaid book and slot to a new TSV")
    pending.add_argument("--projected-pending", type=Path,
                         help="write a separate estimate of unfinished work with --project-credit")
    cost.add_argument("--json", action="store_true")
    for key in ("primary", "source", "seeds"):
        plan.add_argument("--" + key, type=Path, required=True)
    menu = plan.add_mutually_exclusive_group()
    menu.add_argument("--coverage", type=Path, help="choices for every visit")
    menu.add_argument("--previous", type=Path, help="earlier assignment with per-book fees and payments")
    plan.add_argument("--offer", nargs=2, action="append", default=[], metavar=("BOOK", "TSV"),
                      help="add a book's direct transfers with price, slot and paid columns (repeatable)")
    plan.add_argument("--groups", type=Path, help="optional seed and group columns for pending starts")
    plan.add_argument("--credit", action="append", default=[], metavar="BOOK=UNITS",
                      help="allow this continuation including its terminal fee, in preference order")
    for key in ("target", "prefix", "scale"):
        plan.add_argument("--" + key, type=int, required=True)
        cost.add_argument("--" + key, type=int, required=True)
    for cmd in (plan, shared):
        cmd.add_argument("--size", type=int, default=32, help="maximum starts per job")
        cmd.add_argument("--sum-limit", type=pool.address, nargs=3, action="append", default=[],
                         metavar=("LEFT", "RIGHT", "LIMIT"),
                         help="avoid mixing starts whose combined byte maxima exceed LIMIT (repeatable)")
        cmd.add_argument("--max-depth", type=int, default=7, help="maximum supported writer depth (default 7)")
        cmd.add_argument("--uniform-depth", action="store_true",
                         help="give each job one depth, required for a maximum above 9")
        cmd.add_argument("--with-frames", action="store_true",
                         help="require and retain a second joint book named candidate-frames.rltj")


def worker_options(work):
    work.add_argument("--writer", type=Path, required=True, help="trusted executable on this host")
    work.add_argument("--config", type=Path, required=True, help="local configuration for the writer")
    work.add_argument("--timeout", type=int, default=600, help="stop this writer after N seconds")
    work.add_argument("--reserve-mib", type=int, metavar="N",
                      help="release this job if available memory drops below N MiB (Linux)")
    work.add_argument("--history", type=Path, metavar="DIR", help="retain logs and timings for each attempt here")
    work.add_argument("--shard", type=int, nargs=2, metavar=("I", "N"), help="work only on shard I of N")
    work.add_argument("--expect-schedule", metavar="SHA256", help="require this assignment digest")
    scheduling.options(work)
    selection = work.add_mutually_exclusive_group()
    selection.add_argument("--job", type=int, help="select or retry a zero-based job number")
    selection.add_argument("--limit", default=1, type=int, help="maximum fresh jobs to run in sequence (default 1)")


def parser():
    top = argparse.ArgumentParser(description=__doc__)
    commands = top.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan", help="freeze a new queue of continuation jobs")
    shared = commands.add_parser("pool", help="share overlapping starts across primary books")
    cost = commands.add_parser("margins", help="find underpaid slots in a branched assignment")
    work = commands.add_parser("work", help="take pending jobs, or select one by number")
    assign = commands.add_parser("schedule", help="assign a fixed set of job numbers to each worker")
    offline = commands.add_parser("export", help="make a fresh offline queue with optional completed jobs")
    combine = commands.add_parser("merge", help="import identical jobs from another queue")
    divide = commands.add_parser("split", help="retry smaller jobs in a new queue and retain completed candidates")
    status = commands.add_parser("status", help="check candidate receipts and list missing jobs")
    collect = commands.add_parser("collect", help="write a proposed assignment for every original visit")
    for cmd in (plan, shared, work, status, collect, combine, offline, divide, assign):
        cmd.add_argument("queue", type=Path)
        if cmd not in (plan, shared):
            cmd.add_argument("--expect", help="require this campaign SHA-256")
    for cmd in (plan, shared, work):
        cmd.add_argument("--image", type=Path, required=True, help="local image, hashed and never copied")
    plan_options(plan, shared, cost)
    worker_options(work)
    assign.add_argument("--shards", type=int, required=True)
    scheduling.options(assign)
    divide.add_argument("output", type=Path)
    divide.add_argument("--size", required=True, type=int, help="maximum starts in each new piece")
    which = divide.add_mutually_exclusive_group(required=True)
    which.add_argument("--job", action="append", type=int, help="split this pending or failed job (repeatable)")
    for state in ("failed", "pending"):
        which.add_argument("--" + state, dest="state", action="store_const", const=state,
                           help="split all %s jobs larger than --size" % state)
    offline.add_argument("output", type=Path)
    offline.add_argument("--job", action="append", default=[], type=int, help="include this candidate (repeatable)")
    combine.add_argument("source_queue", type=Path)
    combine.add_argument("--source-expect", help="require this source campaign SHA-256")
    status.add_argument("--json", action="store_true")
    collect.add_argument("output", type=Path)
    return top


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == "plan":
            return create(args)
        if args.command == "pool":
            return pool_inputs(args)
        if args.command == "margins":
            return margins.report(args)
        if args.command == "merge":
            return merge(args)
        if args.command == "split":
            return split(args)
        if args.command == "schedule":
            return schedule(args)
        if args.command == "export":
            return export(args)
        if args.command == "work":
            if args.timeout <= 0:
                raise ValueError("timeout must be positive")
            return work(args)
        return report(args)
    except (ValueError, TypeError, KeyError, AttributeError, OSError, csv.Error, subprocess.TimeoutExpired) as err:
        print("batch: %s" % err, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
