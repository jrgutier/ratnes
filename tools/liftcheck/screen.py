#!/usr/bin/env python3
"""Check selected gate books with the stock checker before a full replay.

An incomplete group normally reaches the missing-gate diagnostic. No result
from this command certifies a bound. Only the local checker is executed.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

if __package__:
    from . import batch, frontier, scheduling
else:
    import batch
    import frontier
    import scheduling


NAME = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*")
VALUE_FLAGS = {"--jobs", "--via", "--via-idle", "--via-delay", "--remaining",
               "--expect-before", "--expect-bound", "--expect-clock", "--expect-dmc-silent",
               "--expect-flags", "--expect-goals", "--expect-prg-len", "--expect-prg-sha256",
               "--expect-shifts"}


def pinned(path, expected, read=False):
    if path.is_symlink() or not path.is_file():
        raise ValueError("expected a regular file: " + str(path))
    data = path.read_bytes() if read else None
    actual = hashlib.sha256(data).hexdigest() if read else frontier.digest(path)
    if expected != actual:
        raise ValueError("SHA-256 mismatch for " + str(path))
    return data


def read_case(args):
    raw = pinned(args.packet / args.manifest, args.expect, read=True)
    hashes = {}
    for line in raw.decode("ascii").splitlines():
        parts = line.split()
        if (len(parts) != 2 or not re.fullmatch("[0-9a-f]{64}", parts[0])
                or not NAME.fullmatch(parts[1]) or parts[1] in hashes):
            raise ValueError("invalid or duplicate manifest entry")
        hashes[parts[1]] = parts[0]
    path, digest = args.case_file or (args.packet / "cases.json", hashes.get("cases.json"))
    cases = json.loads(pinned(Path(path), digest, read=True))
    if not isinstance(cases, list) or not all(isinstance(c, dict) for c in cases):
        raise ValueError("expected a list of named cases")
    selected = [c.get("args") for c in cases if c.get("name") == args.case]
    if len(selected) != 1 or not isinstance(selected[0], list) or not selected[0]:
        raise ValueError("expected one argument list for case " + args.case)
    return hashes, selected[0], digest


def auxiliary(argv, i, table_count):
    """Consume an auxiliary table and its optional joint or one numeric handoff."""
    if argv[i] == "--also":
        end = i + 4 if argv[i + 2:i + 3] == ["--also-joint"] else i + 2
        if end > len(argv):
            raise ValueError("missing auxiliary table or joint")
        return end, argv[i + 1:end:2]
    hand = argv[i + 1:i + 5]
    if len(hand) != 4 or not all(re.fullmatch("[0-9]+", x) for x in hand):
        raise ValueError("expected --hand TABLE COUNT TABLE ROW")
    if int(hand[1]) == 0 or max(int(hand[0]), int(hand[2])) >= table_count:
        raise ValueError("unknown table or zero count in --hand")
    return i + 5, []


def gate_group(argv, i, table_count, gates):
    """Read a gate file and the consecutive books belonging to it."""
    if i + 3 > len(argv) or not re.fullmatch("[0-9]+", argv[i + 1]):
        raise ValueError("expected --gates TABLE FILE")
    table, gate = int(argv[i + 1]), argv[i + 2]
    if table >= table_count or table in gates:
        raise ValueError("unknown or duplicate gate table")
    # The missing-row diagnostic identifies the gate file by name.
    if gate in gates.values():
        raise ValueError("use distinct filenames for gate tables")
    gates[table] = gate
    i += 3
    books = []
    while i < len(argv) and argv[i] == "--gate-joint":
        if i + 1 == len(argv) or argv[i + 1].startswith("--"):
            raise ValueError("missing gate book")
        books.append(argv[i + 1])
        i += 2
    if len(books) != len(set(books)):
        raise ValueError("duplicate gate book")
    return i, table, gate, books


def separate(argv, selected=0):
    """Split one gate group and keep the surrounding command in order."""
    if not argv or not all(isinstance(s, str) and s and "\0" not in s for s in argv):
        raise ValueError("invalid checker arguments")
    shared, books, seen = [argv[0]], [], set()
    fixed = [argv[0]]
    gates = {}
    table_count = 1
    i = 1
    while i < len(argv):
        flag = argv[i]
        if flag in ("--also", "--hand") and "--segment" in seen and not gates:
            end, files = auxiliary(argv, i, table_count)
            table_count += int(flag == "--also")
            shared.extend(files)
            fixed.extend(argv[i:end])
            i = end
            continue
        if flag == "--gates":
            end, table, gate, group = gate_group(argv, i, table_count, gates)
            shared.append(gate)
            if table == selected:
                fixed.extend(argv[i:i + 3])
                split = len(fixed)
                books = group
            else:
                shared.extend(group)
                fixed.extend(argv[i:end])
            i = end
            continue
        if flag == "--gate-joint":
            raise ValueError("misplaced gate book")
        if i + 2 > len(argv) or argv[i + 1].startswith("--"):
            raise ValueError("missing argument for " + flag)
        if flag in seen:
            raise ValueError("duplicate option " + flag)
        seen.add(flag)
        value = argv[i + 1]
        if flag in ("--blocks", "--segment"):
            shared.append(value)
        elif flag not in VALUE_FLAGS:
            raise ValueError("unsupported option " + flag)
        if flag == "--jobs" and value != "1":
            raise ValueError("use one checker job")
        fixed.extend([flag, value])
        i += 2
    if selected not in gates:
        raise ValueError("selected gate table is absent")
    if len(books) < 2 or not {"--segment", "--remaining"} <= seen or len({"--via", "--via-idle"} & seen) != 1:
        raise ValueError("expected a segment with at least two gate books")
    if not all(NAME.fullmatch(s) for s in shared + books) or set(shared).intersection(books):
        raise ValueError("expected separate files with simple names")
    return shared, books, fixed[:split], fixed[split:]


def distribution(args, books, case_digest):
    names = args.book or books
    if len(set(names)) != len(names) or not set(names) <= set(books):
        raise ValueError("duplicate or unknown --book")
    part, count = args.shard
    if args.schedule is not None:
        if args.files or args.shard != [1, 1]:
            raise ValueError("use --schedule separately from --shard and --files")
        count = args.schedule
    if not 1 <= part <= count <= len(names):
        raise ValueError("expected 1 <= shard <= count <= selected books")
    groups = scheduling.assign(names, count, args.weights, args.workers, books)
    if any(min(args.group, len(group)) == len(books) for group in groups):
        raise ValueError("use liftcheck for the complete packet")
    plan = dict(manifest=args.expect, case=args.case, case_sha256=case_digest,
                assignments=groups, group=args.group)
    if args.gate_table:
        plan["gate_table"] = args.gate_table
    digest = batch.sha(batch.encode(plan))
    if args.expect_schedule is not None and args.expect_schedule != digest:
        raise ValueError("unexpected schedule")
    return dict(plan, schedule=digest)


def schedule_identity(plan):
    keys = ("manifest", "case", "case_sha256", "schedule", "gate_table")
    return {k: plan[k] for k in keys if k in plan}


def thread_caps(entries, books):
    caps = {}
    for name, value in entries:
        if name not in books or name in caps or not re.fullmatch("[1-9]|1[0-6]", value):
            raise ValueError("expected a distinct known book and 1 to 16 threads for --thread-cap")
        caps[name] = int(value)
    return caps


def group_threads(default, caps, books):
    # One invocation processes a group serially with the same number of threads.
    return min([default] + [caps[book] for book in books if book in caps])


def prepare(args, hashes, shared, names):
    files = dict.fromkeys(shared + names) if names else {}
    replacements = {}
    for name, path, digest in args.replace:
        if name not in names or name in replacements or args.files:
            raise ValueError("--replace must identify one selected book for a replay")
        replacements[name] = str(Path(path).absolute())
        hashes[name] = digest
    for name in files:
        path = Path(replacements[name]) if name in replacements else args.packet / name
        pinned(path, hashes.get(name))
        files[name] = hashes[name]
    return files, replacements


def outcome(code, stdout, stderr, gate):
    missing = r"rejected: gate=[0-9]+ row=[0-9]+: no contract starts at the row \[" + re.escape(gate) + r"\]\n"
    if code == 1 and not stdout and re.fullmatch(missing, stderr):
        return "unserved"
    if code == 1 and not stdout and stderr.startswith("rejected: "):
        return "rejected"
    return "inconclusive"


def unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate field in diagnostic record")
    return result


def check_record(row, expected, hashes, before, after, names, retry=False):
    """Reconstruct a single command. The two paths are local to each worker."""
    if any(row.get(k) != v for k, v in expected.items()) or row.get("diagnostic") is not True:
        raise ValueError("mismatched packet, case, schedule, checker or image")
    if row.get("books") != {name: hashes[name] for name in names}:
        raise ValueError("unexpected books or digests in diagnostic record")
    command = row.get("argv")
    options = [arg for name in names for arg in ("--gate-joint", name)]
    if (not isinstance(command, list) or len(command) < 4 or
            not all(isinstance(s, str) and s and "\0" not in s for s in command) or
            command[2:-1] != before + options + after + ["--threads"] or
            not re.fullmatch("[1-9]|1[0-6]", command[-1])):
        raise ValueError("unexpected diagnostic command")
    gate = before[-1]
    if (type(row.get("code")) is not int or
            not all(isinstance(row.get(k), str) for k in ("stdout", "stderr"))):
        raise ValueError("incomplete diagnostic record")
    status = outcome(row["code"], row["stdout"], row["stderr"], gate)
    if "stopped" in row:
        if not isinstance(row["stopped"], str) or not row["stopped"]:
            raise ValueError("invalid diagnostic stop reason")
        status = "inconclusive"
    if (status == "inconclusive" and not retry) or row.get("status") != status:
        raise ValueError("inconclusive or inconsistent diagnostic result")
    seconds = row.get("seconds")
    if type(seconds) not in (int, float) or not 0 <= seconds <= sys.maxsize:
        raise ValueError("invalid diagnostic timing")
    rss = row.get("maxrss_kib")
    if rss is not None and (type(rss) is not int or rss <= 0):
        raise ValueError("invalid diagnostic memory usage")
    return dict(books=names, threads=int(command[-1]), seconds=seconds, maxrss_kib=rss, status=status)


def read_records(paths, assignments, group, expected, hashes, before, after, retry=False):
    pending = {}
    for part, books in enumerate(assignments, 1):
        for start in range(0, len(books), group):
            pending[part, start // group] = books[start:start + group]
    records = {}
    for path in paths:
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line, object_pairs_hook=unique_fields)
                shard = row.get("shard") if isinstance(row, dict) else None
                if (not isinstance(shard, list) or len(shard) != 2 or
                        not all(type(n) is int for n in shard) or shard[1] != len(assignments) or
                        type(row.get("job")) is not int):
                    raise ValueError("invalid diagnostic shard or job")
                key = shard[0], row["job"]
                if key not in pending:
                    raise ValueError("unknown or duplicate diagnostic job %s" % (key,))
                summary = check_record(row, expected, hashes, before, after, pending.pop(key), retry)
                records[key] = row if retry else summary
    if retry:
        return records
    if pending:
        first = min(pending)
        raise ValueError("missing %d diagnostic jobs, first on shard %d job %d" %
                         (len(pending), first[0], first[1]))
    return [dict(part=part, job=job, **records[part, job]) for part, job in sorted(records)]


def previous(args, plan, identity, hashes, before, after):
    """Only a complete missing-gate result can avoid another diagnostic replay."""
    if not args.resume:
        return {}
    if args.replace or not args.expect_schedule:
        raise ValueError("--resume requires --expect-schedule and cannot use --replace")
    rows = read_records([args.resume], plan["assignments"], args.group, identity,
                        hashes, before, after, retry=True)
    return {job: row for (_, job), row in rows.items()
            if row["status"] == "unserved" and
            int(row["argv"][-1]) == group_threads(args.threads, args.caps, row["books"])}


def write_weights(args, rows):
    if args.group != 1 or any(row["status"] != "unserved" for row in rows):
        raise ValueError("weights require single-book jobs with only missing-gate results")
    workers = scheduling.read_workers(args.workers, args.schedule)
    threads, lines = {}, []
    for row in rows:
        part = row["part"]
        threads[part] = max(threads.get(part, 0), row["threads"])
    for row in rows:
        part = row["part"]
        speed, _ = workers[part - 1]
        if group_threads(threads[part], args.caps, row["books"]) != row["threads"]:
            raise ValueError("mixed thread counts on one shard without matching --thread-cap")
        work = max(1, math.ceil(row["seconds"] * 1000)) * speed
        fields = [row["books"][0], str(work)]
        if args.pad_mib is not None:
            if row["maxrss_kib"] is None:
                raise ValueError("memory weights require a peak RSS for every job")
            fields.append(str((row["maxrss_kib"] + 1023) // 1024 + args.pad_mib))
        lines.append(" ".join(fields) + "\n")
    with args.weights_out.open("x", encoding="ascii") as output:
        output.writelines(lines)


def collect(args, plan, hashes, before, after):
    if not args.image or not args.checker:
        raise ValueError("provide the reference --image and --checker for collection")
    expected = schedule_identity(plan)
    expected.update(image=frontier.digest(args.image), checker=frontier.digest(args.checker))
    rows = read_records(args.collect, plan["assignments"], args.group, expected, hashes, before, after)
    elapsed = [0] * args.schedule
    for row in rows:
        if group_threads(row["threads"], args.caps, row["books"]) != row["threads"]:
            raise ValueError("recorded thread count exceeds --thread-cap")
        elapsed[row["part"] - 1] += row["seconds"]
    if args.weights_out:
        write_weights(args, rows)
    rejected = sum(row["status"] == "rejected" for row in rows)
    report = dict(expected, diagnostic=True, jobs=len(rows), rejected=rejected, results=rows,
                  shard_seconds=[round(n, 6) for n in elapsed])
    print(json.dumps(report, sort_keys=True))
    return int(rejected > 0)


def wait_probe(proc, details):
    """Watch the checker itself. Books can have sharp peaks as listings decode."""
    if "rss_limit_mib" not in details:
        return batch.wait_writer(proc, details)
    deadline = time.monotonic() + details["timeout"]
    path = Path("/proc") / str(proc.pid) / "status"
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            raise subprocess.TimeoutExpired(proc.args, details["timeout"])
        try:
            return batch.wait_measured(proc, min(0.05, left), details)
        except subprocess.TimeoutExpired:
            batch.check_reserve(details)
        # A child that has just exited may already have dropped its address space.
        match = re.search(rb"^VmHWM:\s+([0-9]+) kB$", path.read_bytes(), re.M)
        if match:
            peak = int(match[1])
            details["sampled_peak_kib"] = peak
            if peak > 1024 * details["rss_limit_mib"]:
                raise batch.MemoryPressure("checker RSS reached %d KiB" % peak)


def probe(args, command, number, gate=None):
    details = {"job": number, "timeout": args.timeout}
    if args.reserve_mib is not None:
        details["reserve_mib"] = args.reserve_mib
    if args.rss_limit_mib is not None:
        details["rss_limit_mib"] = args.rss_limit_mib
    batch.check_reserve(details)
    start = time.monotonic()
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        with subprocess.Popen(command, cwd=args.packet, stdin=subprocess.DEVNULL, stdout=out, stderr=err) as proc:
            try:
                wait_probe(proc, details)
            except (subprocess.TimeoutExpired, batch.MemoryPressure) as exc:
                details["stopped"] = str(exc)
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
        details.update(seconds=round(time.monotonic() - start, 6), code=proc.returncode)
        out.seek(0)
        err.seek(0)
        stdout, stderr = out.read().decode("utf-8"), err.read().decode("utf-8")
    if gate is None:
        gate = command[command.index("--gates") + 2]
    state = "inconclusive" if "stopped" in details else outcome(proc.returncode, stdout, stderr, gate)
    return dict(details, status=state, argv=command, stdout=stdout, stderr=stderr)


def run(args):
    if not 1 <= args.threads <= 16:
        raise ValueError("expected --threads from 1 to 16")
    if min(args.group, args.timeout) < 1 or (args.reserve_mib is not None and args.reserve_mib < 1):
        raise ValueError("limits and group size must be positive")
    if args.rss_limit_mib is not None and args.rss_limit_mib < 1:
        raise ValueError("--rss-limit-mib must be positive")
    if args.collect and args.schedule is None:
        raise ValueError("--collect requires --schedule N")
    if args.weights_out and not args.collect:
        raise ValueError("--weights-out requires --collect")
    if args.pad_mib is not None and (not args.weights_out or args.pad_mib < 0):
        raise ValueError("provide a nonnegative --pad-mib with --weights-out")
    hashes, argv, case_digest = read_case(args)
    shared, books, before, after = separate(argv, args.gate_table)
    args.caps = thread_caps(args.thread_cap, books)
    plan = distribution(args, books, case_digest)
    if args.schedule is not None:
        if args.resume:
            raise ValueError("--resume is for a worker, not --schedule")
        if args.replace:
            raise ValueError("use --replace only for a replay")
        selected = {name for shard in plan["assignments"] for name in shard}
        if not (set(shared) | selected) <= hashes.keys():
            raise ValueError("scheduled input missing from manifest")
        if args.collect:
            return collect(args, plan, hashes, before, after)
        print(json.dumps(plan, sort_keys=True))
        return 0
    return worker(args, plan, hashes, shared, before, after)


def worker(args, plan, hashes, shared, before, after):
    names = plan["assignments"][args.shard[0] - 1]
    identity = schedule_identity(plan)
    if args.resume or (names and not args.files):
        if not args.image or not args.checker:
            raise ValueError("provide a local --image and --checker")
        identity.update(image=frontier.digest(args.image), checker=frontier.digest(args.checker),
                        shard=args.shard, diagnostic=True)
    if args.resume and not (set(shared) | set(names)) <= hashes.keys():
        raise ValueError("scheduled input missing from manifest")
    done = previous(args, plan, identity, hashes, before, after)
    pending = [name for i, name in enumerate(names) if i // args.group not in done]
    files, replacements = prepare(args, hashes, shared, pending)
    if not names:
        return 0
    if args.files:
        meta = [args.manifest] if args.case_file else [args.manifest, "cases.json"]
        print(*meta, *files, sep="\n")
        return 0
    if args.rss_limit_mib is not None and (sys.platform != "linux" or not Path("/proc/self/status").is_file()):
        raise ValueError("--rss-limit-mib needs Linux /proc status")
    tool = [str(args.checker.resolve()), str(args.image.resolve())]
    failed = False
    # Preserve later completed groups even if the first retry is stopped again.
    for job in sorted(done):
        print(json.dumps(done[job], sort_keys=True), flush=True)
    for i in range(0, len(names), args.group):
        if i // args.group in done:
            continue
        group = names[i:i + args.group]
        options = [s for name in group for s in ("--gate-joint", replacements.get(name, name))]
        threads = group_threads(args.threads, args.caps, group)
        command = tool + before + options + after + ["--threads", str(threads)]
        result = probe(args, command, i // args.group, before[-1])
        row = dict(identity, **result, books={name: files[name] for name in group})
        print(json.dumps(row, sort_keys=True), flush=True)
        if result["status"] == "inconclusive":
            return 2
        failed |= result["status"] == "rejected"
    return int(failed)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("packet", type=Path)
    p.add_argument("--expect", required=True, help="trusted SHA-256 of the chosen manifest")
    p.add_argument("--manifest", choices=("SHA256SUMS", "PACKET.sha256"), default="SHA256SUMS")
    p.add_argument("--case-file", nargs=2, metavar=("PATH", "SHA256"), help="separately pinned case list")
    p.add_argument("--case", required=True, help="case name in cases.json")
    p.add_argument("--gate-table", type=int, default=0, metavar="N",
                   help="screen books at --gates N and retain all other tables (default 0)")
    p.add_argument("--book", action="append", help="gate book to check, repeatable in desired order")
    p.add_argument("--shard", type=int, nargs=2, metavar=("I", "N"), default=[1, 1])
    p.add_argument("--schedule", type=int, metavar="N", help="print all assignments and their digest")
    p.add_argument("--expect-schedule", metavar="SHA256", help="require matching assignments and grouping")
    p.add_argument("--collect", type=Path, nargs="+", metavar="JSONL",
                   help="audit raw worker diagnostics for --schedule N without replay")
    p.add_argument("--resume", type=Path, metavar="JSONL",
                   help="reuse this shard's verified missing-gate records in a fresh diagnostic log")
    p.add_argument("--weights-out", type=Path, metavar="FILE",
                   help="create weights from complete individual missing-gate diagnostics")
    p.add_argument("--pad-mib", type=int, metavar="N",
                   help="include measured peak RSS rounded up to MiB plus N in new weights")
    scheduling.options(p)
    p.add_argument("--group", type=int, default=1, help="books per checker invocation")
    p.add_argument("--replace", nargs=3, action="append", default=[], metavar=("BOOK", "PATH", "SHA256"))
    p.add_argument("--files", action="store_true", help="only list the verified files needed for this worker")
    p.add_argument("--image", type=Path)
    p.add_argument("--checker", type=Path, help="trusted local liftcheck executable")
    p.add_argument("--threads", type=int, default=1)
    p.add_argument("--thread-cap", nargs=2, action="append", default=[], metavar=("BOOK", "N"),
                   help="use at most N threads in any group containing BOOK, repeatable")
    p.add_argument("--timeout", type=int, default=600, help="seconds per invocation")
    p.add_argument("--reserve-mib", type=int, help="stop on low available memory (Linux)")
    p.add_argument("--rss-limit-mib", type=int, metavar="N",
                   help="stop when the checker's observed peak resident memory exceeds N MiB (Linux)")
    try:
        return run(p.parse_args())
    except (ValueError, OSError, RecursionError) as exc:
        print("screen: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
