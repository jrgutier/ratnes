"""Exercise isolated packet diagnostics with real, synthetic gate books."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

from tests import test_lift_gate as gate
from tests.compact_book import compact
from tests.test_liftcheck import LIFTCHECK
from tools.liftcheck import screen
from tools.liftcheck.pack import pack


def sha(data):
    return hashlib.sha256(data).hexdigest()


class GateScreen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sample = gate.ThreeBooks()
        sample.setUp()
        prefix, pages = pack(gate.opening())
        cls.rom = sample.ROM()
        cls.data = {"prefix": prefix, "pages": pages, "g": gate.pack_gates(sample.gates),
                    "t": gate.table(gate.member(1, 3), gate.goal_member())}
        for i, book in enumerate(sample.books):
            cls.data["b%d" % i] = compact(gate.pack_joint(book))
        body = sample.books[1].sides[0].contracts[0]
        del body.rows[body.at("load 2")]
        cls.broken = compact(gate.pack_joint(sample.books[1]))

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "image").write_bytes(self.rom)
        self.args = ["prefix", "--blocks", "pages", "--jobs", "1", *gate.batch.CheckpointTests.args,
                     "--via-delay", "2", "--segment", "t", "--remaining", "3", "--gates", "0", "g",
                     "--gate-joint", "b0", "--gate-joint", "b1", "--gate-joint", "b2"]
        self.write()

    def write(self, **changes):
        cases = json.dumps([{"name": "example", "args": self.args}]).encode()
        records = []
        files = {**self.data, **changes, "cases.json": cases}
        for name, data in files.items():
            (self.root / name).write_bytes(data)
            records.append(sha(data) + "  " + name + "\n")
        raw = "".join(records).encode()
        (self.root / "SHA256SUMS").write_bytes(raw)
        self.pin = sha(raw)

    def go(self, *extra, code=0):
        cmd = [sys.executable, "-B", screen.__file__, self.root, "--case", "example", "--expect", self.pin]
        if "--files" not in extra:
            cmd.extend(["--image", self.root / "image", "--checker", LIFTCHECK])
        p = subprocess.run([*cmd, *extra], capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, code, (p.stdout, p.stderr))
        if code == 2:
            self.assertEqual(p.stdout, "")
            self.assertIn("screen: ", p.stderr)
            return p.stderr
        self.assertEqual(p.stderr, "")
        lines = p.stdout.splitlines()
        return lines if "--files" in extra else [json.loads(s) for s in lines]

    def test_group_preserves_flags_and_full_packet_still_accepts(self):
        rows = self.go("--threads", "2", "--group", "2")
        self.assertEqual([r["status"] for r in rows], ["unserved", "unserved"])
        self.assertEqual([r["code"] for r in rows], [1, 1])
        for row in rows:
            self.assertGreaterEqual(row["maxrss_kib"], 0)
        self.assertEqual([r["books"] for r in rows],
                         [{"b0": sha(self.data["b0"]), "b1": sha(self.data["b1"])}, {"b2": sha(self.data["b2"])}])
        self.assertEqual(rows[0]["argv"][2:], self.args[:-2] + ["--threads", "2"])
        self.assertIn("gate=2 row=0: no contract starts", rows[0]["stderr"])
        self.assertTrue(rows[0]["diagnostic"])
        self.assertEqual(rows[0]["manifest"], self.pin)
        self.assertEqual(rows[0]["image"], sha(self.rom))
        whole = subprocess.run([str(Path(LIFTCHECK).resolve()), "image", *self.args], cwd=self.root,
                               capture_output=True, text=True, timeout=30)
        self.assertEqual((whole.returncode, whole.stderr), (0, ""))
        self.assertIn("segment lower=5 ", whole.stdout)

    def test_shards_can_run_without_the_other_books(self):
        common = ["SHA256SUMS", "cases.json", "prefix", "pages", "t", "g"]
        self.assertEqual(self.go("--files", "--shard", "1", "2"), common + ["b0", "b2"])
        self.assertEqual(self.go("--files", "--shard", "2", "2"), common + ["b1"])
        (self.root / "b1").unlink()
        rows = self.go("--shard", "1", "2")
        self.assertEqual([list(r["books"]) for r in rows], [["b0"], ["b2"]])
        self.assertTrue(all(r["status"] == "unserved" for r in rows))

    def test_weighted_shards_are_deterministic_and_keep_coverage(self):
        weights = self.root / "weights"
        weights.write_text("b2 10\nb1 1\nb0 1\n")
        flags = ["--weights", weights, "--shard"]
        self.assertEqual(self.go("--files", *flags, "1", "2")[-1:], ["b2"])
        (self.root / "b2").unlink()
        a, b = self.go(*flags, "2", "2")
        self.assertEqual([list(r["books"]) for r in (a, b)], [["b0"], ["b1"]])
        self.assertEqual(a["shard"], [2, 2])
        self.assertEqual(a["status"], "unserved")
        self.assertEqual(self.go("--book", "b1", "--book", "b0", "--files", *flags, "1", "2")[-1], "b1")

    def test_weight_file_needs_one_positive_estimate_per_selected_book(self):
        weights = self.root / "weights"
        for last in ("", "b1 1", "b2 1\nb2 2", "b2 -1", "b2 0", "b2 1.2", "x 8", "b2 2 extra"):
            with self.subTest(line=last):
                weights.write_text("b1 1\nb0 1\n" + last)
                self.assertIn("weight", self.go("--weights", weights, "--files", code=2))

    def records(self, name, rows):
        path = self.root / name
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))
        return path

    def test_resume_stages_only_missing_groups_and_retains_job_numbers(self):
        plan, = self.go("--schedule", "1", "--group", "2")
        flags = ["--group", "2", "--expect-schedule", plan["schedule"]]
        first, last = self.go(*flags)
        log = self.records("partial", [dict(first, seconds=123.125)])
        (self.root / "b0").unlink()
        (self.root / "b1").unlink()
        opts = [*flags, "--resume", log]
        files = self.go(*opts, "--files", "--image", self.root / "image", "--checker", LIFTCHECK)
        self.assertEqual(set(files), {"SHA256SUMS", "cases.json", "prefix", "pages", "g", "t", "b2"})
        resumed = self.go(*opts)
        self.assertEqual([r["job"] for r in resumed], [0, 1])
        self.assertEqual(resumed[0], dict(first, seconds=123.125))
        self.assertEqual(resumed[1]["argv"], last["argv"])
        new = self.records("combined", resumed)
        report, = self.go("--schedule", "1", *flags, "--collect", new)
        self.assertEqual(report["jobs"], 2)
        for name in ("prefix", "pages", "g", "t", "b2"):
            (self.root / name).unlink()
        self.assertEqual(self.go(*flags, "--resume", new), resumed)

    def test_resume_retries_stops_rejections_and_changed_thread_counts(self):
        plan, = self.go("--schedule", "1")
        flags = ["--expect-schedule", plan["schedule"]]
        a, b, c = self.go(*flags)
        stopped = dict(a, status="inconclusive", code=-9, stderr="", stopped="timeout")
        rejected = dict(b, status="rejected", stderr="rejected: bad body\n")
        stale = dict(c, argv=c["argv"][:-1] + ["2"])
        log = self.records("retry", [stale, stopped, rejected])
        rows = self.go(*flags, "--resume", log)
        self.assertEqual([r["status"] for r in rows], ["unserved"] * 3)
        self.assertEqual([r["argv"] for r in rows], [r["argv"] for r in (a, b, c)])
        self.go(*flags, "--schedule", "1", "--collect", log, code=2)

    def test_cap_a_large_book_without_replaying_the_other_books(self):
        plan, = self.go("--schedule", "1")
        flags = ["--expect-schedule", plan["schedule"], "--threads", "3"]
        a, b, c = self.go(*flags)
        cap = ["--thread-cap", "b1", "1"]
        log = self.records("partial", [a, dict(b, status="inconclusive", stopped="RSS"), c])
        (self.root / "b0").unlink()
        (self.root / "b2").unlink()
        opts = [*flags, *cap, "--resume", log]
        files = self.go(*opts, "--files", "--image", self.root / "image", "--checker", LIFTCHECK)
        self.assertEqual(set(files), {"SHA256SUMS", "cases.json", "prefix", "pages", "g", "t", "b1"})
        combined = self.go(*opts)
        self.assertEqual(combined[:2], [a, c])
        self.assertEqual(combined[-1]["job"], 1)
        self.assertEqual(combined[-1]["argv"][-2:], ["--threads", "1"])
        self.assertEqual(combined[-1]["status"], "unserved")
        complete = self.records("complete", combined)
        target = self.root / "times"
        collect = ["--schedule", "1", "--collect", complete, "--weights-out", target]
        self.assertIn("mixed thread", self.go(*collect, code=2))
        self.assertFalse(target.exists())
        report, = self.go(*collect, *cap)
        self.assertEqual([r["threads"] for r in report["results"]], [3, 1, 3])
        self.assertEqual(len(target.read_text().splitlines()), 3)
        (self.root / "b1").unlink()
        self.assertEqual(self.go(*flags, *cap, "--resume", complete), [a, combined[-1], c])

    def test_group_uses_the_strictest_thread_cap(self):
        caps = ["--thread-cap", "b1", "2", "--thread-cap", "b0", "3"]
        rows = self.go("--threads", "4", "--group", "2", *caps)
        self.assertEqual([r["argv"][-1] for r in rows], ["2", "4"])
        rows = self.go("--group", "2", *caps)
        self.assertEqual([r["argv"][-1] for r in rows], ["1", "1"])
        log = self.records("over", self.go("--threads", "4"))
        self.assertIn("exceeds", self.go("--schedule", "1", "--collect", log, *caps, code=2))
        for flags in (("b0", "0"), ("b0", "17"), ("b0", "2", "--thread-cap", "b0", "2"),
                      ("missing", "1"), ("b1", "2.5")):
            with self.subTest(flags=flags):
                self.assertIn("--thread-cap", self.go("--thread-cap", *flags, code=2))
        self.go("--threads", "17", code=2)
        self.go("--rss-limit-mib", "0", code=2)

    @unittest.skipUnless(sys.platform == "linux", "uses procfs")
    def test_rss_guard_stops_and_reaps_a_large_checker(self):
        options = SimpleNamespace(packet=self.root, timeout=5, reserve_mib=1, rss_limit_mib=1)
        command = [sys.executable, "-B", "-c", "import time; x=bytearray(8<<20); time.sleep(8)",
                   "--gates", "0", "g"]
        result = screen.probe(options, command, 3)
        self.assertEqual(result["status"], "inconclusive")
        self.assertIn("RSS", result["stopped"])
        self.assertGreater(result["sampled_peak_kib"], 1024)
        self.assertLess(result["code"], 0)
        self.assertGreater(result["min_available_kib"], 1024)
        rows = self.go("--rss-limit-mib", "512", "--reserve-mib", "1")
        self.assertTrue(all(row["status"] == "unserved" for row in rows))

    def test_resume_fails_closed_before_replay(self):
        plan, = self.go("--schedule", "2")
        flags = ["--expect-schedule", plan["schedule"], "--shard", "1", "2"]
        a, b = self.go(*flags)
        other, = self.go("--shard", "2", "2")
        log = self.records("partial", [a])
        self.go("--resume", log, code=2)
        self.go(*flags, "--resume", log, "--replace", "b2", self.root / "b2", sha(self.data["b2"]), code=2)
        self.go("--schedule", "2", "--resume", log, code=2)
        for bad in (a, other, dict(b, argv=b["argv"] + ["--bad"]), dict(b, image="x"),
                    dict(b, checker="y"), dict(b, status="inconclusive"), dict(b, books={}),
                    dict(b, schedule="old"), dict(b, stopped="timeout"), dict(b, job=True)):
            self.records("partial", [a, bad])
            self.go(*flags, "--resume", log, code=2)
        log.write_text('{"partial":')
        self.go(*flags, "--resume", log, code=2)

    def test_collect_offline_and_schedule_again_with_measured_costs(self):
        plan, = self.go("--schedule", "2")
        flags = ["--expect-schedule", plan["schedule"]]
        left = self.go(*flags, "--shard", "1", "2")
        right = self.go(*flags, "--shard", "2", "2", "--threads", "2")
        for name in self.data:
            (self.root / name).unlink()
        # Simulate known timings on two hosts with different local paths.
        a, b = [dict(row, seconds=t, maxrss_kib=m) for row, t, m in
                zip(left, [1.125, 0.0], [1025, 1024])]
        c = dict(right[0], seconds=2, maxrss_kib=4050)
        c["argv"][:2] = ["/other/liftcheck", "/local/image"]
        one = self.records("one", [b, a])
        two = self.records("two", [c])
        out = self.root / "costs"
        args = [*flags, "--schedule", "2", "--collect", two, one]
        report, = self.go(*args, "--weights-out", out, "--pad-mib", "10")
        self.assertTrue(report["diagnostic"])
        self.assertEqual((report["jobs"], report["rejected"]), (3, 0))
        self.assertEqual(report["shard_seconds"], [1.125, 2])
        self.assertEqual([r["threads"] for r in report["results"]], [1, 1, 2])
        self.assertEqual(out.read_text(), "b0 1125 12\nb2 1 11\nb1 2000 14\n")
        self.assertIn("exist", self.go(*args, "--weights-out", out, code=2))
        workers = self.root / "hosts"
        workers.write_text("1 12\n2 19\n")
        new, = self.go("--schedule", "2", "--weights", out, "--workers", workers)
        self.assertEqual(new["assignments"], [["b0"], ["b1", "b2"]])
        self.assertNotEqual(new["schedule"], plan["schedule"])

    def test_collect_rejects_missing_duplicate_or_inconsistent_jobs(self):
        a, b, c = self.go()
        args = ["--schedule", "1", "--collect"]
        self.assertIn("missing", self.go(*args, self.records("part", [a, c]), code=2))
        self.assertIn("duplicate", self.go(*args, self.records("dup", [a, a, b]), code=2))
        wrong = [dict(books=c["books"]), dict(checker="changed"), dict(image="changed"),
                 dict(manifest="changed"), dict(case_sha256="changed"), dict(schedule="changed"),
                 dict(shard=[0, 1]), dict(job=True), dict(diagnostic=1), dict(seconds=float("nan")),
                 dict(maxrss_kib=-4), dict(argv=b["argv"]), dict(stdout="extra"), dict(stopped="reserve"),
                 dict(code=0), dict(status="rejected"), dict(stderr="rejected: different reason\n")]
        for change in wrong:
            with self.subTest(change=change):
                self.go(*args, self.records("changed", [dict(a, **change), b, c]), code=2)
        bad = self.root / "dupkey"
        bad.write_text('{"job": 1, "job": 1}\n')
        self.assertIn("duplicate field", self.go(*args, bad, code=2))

    def test_group_and_body_rejections_are_not_weight_estimates(self):
        self.write(b1=self.broken)
        rows = self.go("--group", "2", code=1)
        path = self.records("log", rows)
        flags = ["--group", "2", "--schedule", "1", "--collect", path]
        report, = self.go(*flags, code=1)
        self.assertEqual(report["rejected"], 1)
        self.assertEqual(report["results"][0]["books"], ["b0", "b1"])
        out = self.root / "costs"
        self.assertIn("single-book", self.go(*flags, "--weights-out", out, code=2))
        self.assertFalse(out.exists())
        self.assertIn("--schedule", self.go("--collect", path, code=2))
        self.assertIn("--collect", self.go("--weights-out", out, code=2))

    def test_collect_scales_worker_speeds_and_requires_real_rss_for_memory(self):
        weights, hosts, out = [self.root / k for k in ("costs", "hosts", "out")]
        weights.write_text("b0 9 2\nb1 3 1\nb2 2 1\n")
        hosts.write_text("1 1\n3 2\n")
        common = ["--weights", weights, "--workers", hosts]
        rows = []
        for part in ("1", "2"):
            for row in self.go(*common, "--shard", part, "2"):
                row.pop("maxrss_kib", None)
                rows.append(dict(row, seconds=0.25))
        log = self.records("results", rows)
        flags = [*common, "--schedule", "2", "--collect", log, "--weights-out", out]
        self.assertIn("peak RSS", self.go(*flags, "--pad-mib", "1", code=2))
        self.assertFalse(out.exists())
        self.go(*flags)
        self.assertEqual(dict(line.split() for line in out.read_text().splitlines()),
                         {"b0": "750", "b1": "250", "b2": "750"})

    def test_schedule_pins_the_whole_partition_before_copying_large_books(self):
        weights = self.root / "costs"
        weights.write_text("b1 9\nb0 3\nb2 5\n")
        (self.root / "b1").unlink()
        flags = ("--weights", weights)
        plan, = self.go("--schedule", "2", *flags)
        self.assertEqual(plan["assignments"], [["b1"], ["b2", "b0"]])
        check = ("--expect-schedule", plan["schedule"], "--shard", "2", "2")
        self.assertEqual(self.go("--files", *flags, *check)[-2:], ["b2", "b0"])
        result = self.go(*flags, *check)
        self.assertEqual([r["schedule"] for r in result], [plan["schedule"]] * 2)
        self.assertIn("unexpected schedule", self.go(*flags, *check, "--group", "2", code=2))
        weights.write_text("b1 1\nb0 9\nb2 5\n")
        self.assertIn("unexpected schedule", self.go("--files", *flags, *check, code=2))
        self.assertIn("separately", self.go("--files", "--schedule", "2", code=2))

    def test_large_books_only_go_to_a_worker_with_enough_memory(self):
        costs, workers = self.root / "costs", self.root / "workers"
        costs.write_text("b0 8 2\nb1 2 5\nb2 4 2\n")
        workers.write_text("2 4\n1 6\n")
        opts = ["--weights", costs, "--workers", workers, "--shard"]
        self.assertEqual(self.go("--files", *opts, "2", "2")[-1:], ["b1"])
        (self.root / "b1").unlink()
        self.assertEqual(self.go("--files", *opts, "1", "2")[-2:], ["b0", "b2"])
        workers.write_text("2 4\n1 4\n")
        self.assertIn("enough memory", self.go("--files", *opts, "1", "2", code=2))
        workers.write_text("2 1\n1 6\n")
        self.assertEqual(self.go("--files", *opts, "1", "2"), [])

    def test_detached_case_and_packet_are_both_pinned(self):
        manifest = self.root / "PACKET.sha256"
        raw = (self.root / "SHA256SUMS").read_bytes().splitlines(keepends=True)[:-1]
        manifest.write_bytes(b"".join(raw))
        self.pin = sha(manifest.read_bytes())
        path = self.root / "external"
        (self.root / "cases.json").rename(path)
        digest = sha(path.read_bytes())
        options = ["--book", "b1", "--manifest", manifest.name, "--case-file", path, digest]
        self.assertEqual(self.go(*options, "--files"), [manifest.name, "prefix", "pages", "t", "g", "b1"])
        row, = self.go(*options)
        self.assertEqual((row["manifest"], row["case_sha256"]), (self.pin, digest))
        self.assertEqual(row["status"], "unserved")
        self.assertIn("mismatch", self.go(*options[:-1], "0" * 64, code=2))
        manifest.write_bytes(b"")
        self.assertIn("mismatch", self.go(*options, code=2))

    def test_auxiliary_tables_and_handoffs_are_shared_by_all_workers(self):
        extra = ["--also", "u", "--also-joint", "j", "--also", "v",
                 "--hand", "1", "1", "0", "1", "--hand", "2", "1", "0", "1"]
        i = self.args.index("--gates")
        self.args[i:i] = extra
        out = dict(gate.member(1, 3, []), kind=gate.lift.KIND_UNTIL_PC, stop_pc=0)
        aux = gate.table(gate.member(1, 3), out)
        self.write(u=aux, v=aux, j=self.data["b1"])
        common = ["SHA256SUMS", "cases.json", "prefix", "pages", "t", "u", "j", "v", "g"]
        self.assertEqual(self.go("--files", "--shard", "2", "2"), common + ["b1"])
        row, = self.go("--book", "b0")
        self.assertEqual(row["argv"][2:], self.args[:-4] + ["--threads", "1"])
        self.assertEqual(row["status"], "unserved", row["stderr"])
        (self.root / "j").write_bytes(b"bad")
        self.assertIn("mismatch", self.go("--files", "--book", "b0", code=2))

    def two_tables(self, first=("a0", "a1", "a2")):
        i = self.args.index("--gates")
        fixed = ["--also", "u", "--gates", "0", "early"]
        for name in first:
            fixed += ["--gate-joint", name]
        self.args[i:i + 2] = fixed + ["--gates", "1"]
        self.write(u=self.data["t"], early=self.data["g"],
                   **{"a%d" % i: self.data["b%d" % i] for i in range(3)})

    def test_split_later_table_and_keep_first_group(self):
        self.two_tables()
        flags = ["--gate-table", "1"]
        whole = subprocess.run([str(Path(LIFTCHECK).resolve()), "image", *self.args], cwd=self.root,
                               capture_output=True, text=True, timeout=30)
        self.assertEqual((whole.returncode, whole.stderr), (0, ""))
        self.assertIn("tables=2 exits=0", whole.stdout)
        self.assertEqual(self.go(*flags, "--files", "--book", "b1"),
                         ["SHA256SUMS", "cases.json", "prefix", "pages", "t", "u",
                          "early", "a0", "a1", "a2", "g", "b1"])
        rows = self.go(*flags, "--group", "2")
        self.assertEqual([r["status"] for r in rows], ["unserved", "unserved"])
        self.assertEqual(rows[0]["argv"][2:], self.args[:-2] + ["--threads", "1"])
        self.assertIn("no contract starts at the row [g]", rows[0]["stderr"])
        (self.root / "a0").write_bytes(b"changed")
        self.assertIn("mismatch", self.go(*flags, "--book", "b1", code=2))

    def test_split_first_table_preserves_following_books(self):
        self.two_tables()
        row, = self.go("--book", "a0")
        last = self.args.index("--gates", self.args.index("--gates") + 1)
        self.assertEqual(row["argv"][2:], self.args[:last - 4] + self.args[last:] + ["--threads", "1"])
        self.assertEqual(row["status"], "unserved")
        self.assertIn("[early]", row["stderr"])
        self.go("--gate-table", "1", "--book", "a0", code=2)

    def test_wrong_gate_diagnostic_never_completes_a_shard(self):
        self.two_tables(first=("a0",))
        flags = ["--gate-table", "1", "--book", "b2"]
        row, = self.go(*flags, code=1)
        self.assertIn("no contract starts at the row [early]", row["stderr"])
        self.assertEqual(row["status"], "rejected")
        log = self.records("mislabelled", [dict(row, status="unserved")])
        self.assertIn("inconsistent", self.go(*flags, "--schedule", "1", "--collect", log, code=2))

    def test_second_table_schedule_resume_and_collect(self):
        self.two_tables()
        flags = ["--gate-table", "1", "--group", "2"]
        plan, = self.go(*flags, "--schedule", "1")
        self.assertEqual(plan["gate_table"], 1)
        pin = ["--expect-schedule", plan["schedule"]]
        self.assertIn("unexpected schedule", self.go("--group", "2", *pin, code=2))
        first, last = self.go(*flags, *pin)
        self.assertEqual(first["gate_table"], 1)
        wrong = self.records("wrong", [dict(first, gate_table=0), last])
        self.assertIn("mismatched", self.go(*flags, *pin, "--schedule", "1", "--collect", wrong, code=2))
        previous = self.records("first", [first])
        (self.root / "b0").unlink()
        resumed = self.go(*flags, *pin, "--resume", previous)
        self.assertEqual(resumed[0], first)
        self.assertEqual(resumed[1]["argv"], last["argv"])
        log = self.records("both", resumed)
        report, = self.go(*flags, *pin, "--schedule", "1", "--collect", log)
        self.assertEqual((report["jobs"], report["rejected"]), (2, 0))

    def test_reject_ambiguous_groups_before_staging(self):
        self.two_tables()
        self.go("--files", "--gate-table", "2", code=2)
        self.go("--files", "--gate-table", "-1", code=2)
        i = self.args.index("early")
        for j, value in ((i - 1, "1"), (i - 1, "2"), (i - 1, "no"), (i, "g"), (i + 2, "b2")):
            args = self.args.copy()
            args[j] = value
            with self.subTest(j=j, value=value), self.assertRaises(ValueError):
                screen.separate(args, 1)

    def test_reject_broken_chain_or_nonconsecutive_books(self):
        i = self.args.index("--gates")
        for extra in (["--hand", "0", "1", "1", "2"], ["--hand", "0", "0", "0", "2"],
                      ["--hand", "0"], ["--also-joint", "j"], ["--also", "../u"]):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                screen.separate(self.args[:i] + extra + self.args[i:])
        job = self.args.index("--jobs")
        without = self.args[:job] + self.args[job + 2:]
        with self.assertRaisesRegex(ValueError, "misplaced"):
            screen.separate(without[:-2] + ["--jobs", "1"] + without[-2:])

    def test_rejection_identifies_body_and_later_jobs_still_run(self):
        self.write(b1=self.broken)
        a, b = self.go("--book", "b1", "--book", "b0", code=1)
        self.assertEqual((a["status"], b["status"]), ("rejected", "unserved"))
        self.assertIn("condition 2", a["stderr"])
        self.assertTrue(a["stderr"].endswith(" [b1]\n"))
        replacement = self.root / "new"
        replacement.write_bytes(self.data["b1"])
        options = ["--book", "b1", "--replace", "b1", replacement]
        self.assertIn("mismatch", self.go(*options, sha(self.broken), code=2))
        row, = self.go(*options, sha(self.data["b1"]))
        self.assertEqual(row["status"], "unserved")
        self.assertEqual(row["books"]["b1"], sha(self.data["b1"]))
        self.assertEqual((self.root / "b1").read_bytes(), self.broken)

    def test_checks_all_selected_files_before_replay(self):
        for name in ("b2", "cases.json", "prefix", "g", "SHA256SUMS"):
            with self.subTest(name=name):
                self.write()
                (self.root / name).write_bytes(b"changed")
                self.assertIn("mismatch", self.go(code=2))

    def test_select_the_right_case_and_pin_the_manifest(self):
        self.pin = "0" * 64
        self.assertIn("mismatch", self.go("--files", code=2))
        self.write()
        duplicate = (self.root / "SHA256SUMS").read_bytes() + (sha(self.data["g"]) + "  g\n").encode()
        (self.root / "SHA256SUMS").write_bytes(duplicate)
        self.pin = sha(duplicate)
        self.assertIn("duplicate", self.go("--files", code=2))
        self.write()
        self.assertIn("expected one argument list", self.go("--case", "absent", code=2))

    def test_low_available_memory_stops_before_checking_the_first_book(self):
        self.assertIn("available", self.go("--reserve-mib", str(1 << 50), code=2))

    def test_reject_invalid_selection_and_unsupported_inputs(self):
        for flags in (("--book", "b5"), ("--book", "b1", "--book", "b1"), ("--shard", "0", "2"),
                      ("--shard", "3", "4"), ("--group", "3"), ("--group", "0")):
            with self.subTest(flags=flags):
                self.go(*flags, code=2)
        self.args[0] = "../prefix"
        self.write()
        self.assertIn("simple names", self.go(code=2))
        self.args[0] = "prefix"
        self.args += ["--also", "t"]
        self.write()
        self.assertIn("unsupported option", self.go(code=2))

    def test_only_the_exact_unserved_diagnostic_counts(self):
        line = "rejected: gate=2 row=0: no contract starts at the row [g]\n"
        self.assertEqual(screen.outcome(1, "", line, "g"), "unserved")
        for code, out, err in ((1, "", line * 2), (1, "extra", line), (1, "", line.replace("[g]", "[b0]")),
                               (-5, "", line), (0, "", ""), (2, "", line), (1, "", line.rstrip())):
            self.assertNotEqual(screen.outcome(code, out, err, "g"), "unserved")


if __name__ == "__main__":
    unittest.main()
