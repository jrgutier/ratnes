"""Timing, HUD and second-pass contracts on synthetic pictures. No game files."""
import csv
import gzip
import itertools
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools.sentar import route, smb_align, smb_audit, smb_fit, smb_title
from tools.sentar.smb_route import check, check_job
from tools.sentar.smb_trace import encode


class TestTiming(unittest.TestCase):
    def test_forced_costs_against_exhaustive_search(self):
        # Ranges widen, contract and overlap. Include equal costs, repeated
        # pictures and a row that only one global path can reach cheaply.
        rows = [(4, [.5, .3]), (3, [.6, 0, 0, .2]), (6, [.4, .1, .7]), (8, [0, 0])]
        times = [0, 2, 4.1, 6]
        for repeat in ((), (1,), (1, 2)):
            paths = {}
            for path in itertools.product(*(range(a, a+len(v)) for a, v in rows)):
                if tuple(sorted(path)) != path:
                    continue
                price = sum(v[j-root] for j, (root, v) in zip(path, rows))
                for i in range(1, len(path)):
                    edge = smb_align.transitions(times[i]-times[i-1], i in repeat, i-1 in repeat)
                    price += edge[path[i]-path[i-1]]
                paths[path] = price
            best = min(paths.values())
            actual = smb_align.align(rows, times, repeat)
            self.assertAlmostEqual(paths[tuple(j for j, _, _ in actual)], best)
            for i, (j, options, gap) in enumerate(actual):
                feasible = {p[i] for p, q in paths.items() if q <= best+.600001}
                self.assertEqual(options, sorted(feasible))
                other = [q for p, q in paths.items() if p[i] != j]
                self.assertAlmostEqual(gap, min(other)-best, places=5)

    def test_disconnected_timing_and_bad_clock(self):
        for rows, times in (([], []), ([(1, [])], [0]), ([(0, [1])], []),
                            ([(9, [0]), (7, [0])], [0, 2]),
                            ([(0, [0]), (100, [0])], [0, 1]),
                            ([(0, [0]), (1, [0])], [1, .5])):
            with self.assertRaises(ValueError):
                smb_align.align(rows, times)

    def test_ties_and_only_candidate(self):
        self.assertEqual(smb_align.align([(11, [2, 2])], [0]), [(11, [11, 12], 0.)])
        self.assertEqual(smb_align.align([(4, [1])], [0]), [(4, [4], None)])

    def test_hold_then_catch_up(self):
        rows = [(9, [0]), (9, [.6, .2, .1]), (11, [0, 0, 0])]
        got = smb_align.align(rows, [0, 2, 4], [1])
        self.assertEqual([j for j, _, _ in got], [9, 9, 13])


def point(i, strength=960):
    return [i, 240, 112, 145, 13, 0, 0, 400, strength, 150]


def gameplay():
    ram = bytearray(2048)
    ram[14], ram[0x770] = 8, 1
    ram[0x217], ram[0x214] = 112, 144
    ram[0x71a] = 4
    return ram


class TestMeasurements(unittest.TestCase):
    def test_previous_picture_lag_and_wrap(self):
        # Tick one completes on movie row 2. The next update finishes on 4.
        active = gameplay()
        data = bytes(4096) + active*3 + bytes(2048)
        packet = dict(rows=6, complete=[1, 2, 4, 5], t0=0, trace=dict(ram=encode(data)))
        plan = dict(version=1, boot=26, stages=[dict(method="beam", width=6, end=4,
                    name="step", observations="group")],
                    observations={"group": [point(53), point(54), point(55, 725), point(56)]})
        rows = [dict(picture=52+j, row=j) for j in range(6)] + [dict(picture=58)]
        refined = smb_fit.extend(plan, packet, rows, {"through": 2}, [{"delay": 330, "error": 33}])
        check(refined)
        values = refined["observations"]["Jump timing"]
        self.assertEqual([(p[0], p[1], p[4]) for p in values], [(55, 1, 1037), (56, 1, 1037)])
        self.assertEqual(values[0][8], -1)
        self.assertEqual(len(plan["stages"]), 1)
        self.assertEqual(plan["observations"]["group"][2], point(55, 725))
        self.assertEqual(refined["stages"][-1]["scores"], [[330, 33]])
        with self.assertRaisesRegex(ValueError, "RAM"):
            list(smb_fit.targets(plan, dict(packet, rows=1), rows))

    def test_measurement_bounds_and_facing(self):
        c = gameplay()
        self.assertEqual(smb_audit.pose(point(0), c), (0., 0., 0))
        c[0x216] = 64
        self.assertEqual(smb_audit.pose(point(1), c), (0., 0., 1))
        self.assertIsNone(smb_audit.pose(point(0, 900), c))
        c[14] = 4
        self.assertIsNone(smb_audit.pose(point(1), c))

    def test_changed_prefix_cannot_be_reported(self):
        draft = dict(boot=26, stages=[dict(path_sha256="A")], ratnes="emulator",
                     replay=dict(rom="cart", movie_sha256="movie"),
                     plan={}, plan_sha256="hash", scenes_sha256="source")
        other = dict(draft, stages=[dict(path_sha256="B")])
        with tempfile.TemporaryDirectory() as d:
            opts = route.options(["rom", "--auto", "--video", "v", "--states", "--probe", "2",
                                  "--lift-probe", "6", "-o", d+"/out"])
            with patch.object(route, "execute", side_effect=[draft, other]) as run, \
                    patch.object(route, "check_replay"), patch.object(smb_fit, "extend", return_value={}), \
                    patch.object(smb_audit, "audit", return_value=({"opening": []}, [])):
                with self.assertRaisesRegex(ValueError, "did not reproduce"):
                    route.automatic(opts, Path(d), [], {"_digits": []})
            a, b = [v[0][0] for v in run.call_args_list]
            self.assertEqual((a.auto, a.states, a.probe, a.lift_probe), (True, False, 0, 0))
            self.assertEqual((b.auto, b.states, b.probe, b.lift_probe), (False, True, 2, 6))

    def test_no_title_result_without_a_compatible_rejoin(self):
        # A low score cannot override a different hidden state or title length.
        scores = [[18, 0], [19, 1], [20, 1], [21, 0]]
        job = dict(method="start", name="title", end=2, scores=scores)
        check_job(job, {})
        def opening(lift, delay):
            return bytes([int(delay not in (19, 20, 21))]), bytes(2 if delay == 21 else 1)
        with patch.object(smb_title, "start_game", side_effect=opening), \
                patch.object(smb_title, "advance", side_effect=lambda l, c, h: c):
            winner, info = smb_title.choose(None, 20, b"12", job)
            self.assertEqual((winner, info["alternatives"]), (20, 2))
            with self.assertRaisesRegex(ValueError, "compatible"):
                smb_title.choose(None, 20, b"12", dict(job, scores=[[18, 0]]))
            with self.assertRaisesRegex(ValueError, "outside"):
                smb_title.choose(None, 20, b"1", job)
        for bad in ([], [[True, 12]], [[2, -1]], [[99, float("inf")]], [[3]]):
            with self.assertRaisesRegex(ValueError, "title scores"):
                check_job(dict(job, scores=bad), {})



def screen_tiles():
    glyphs = [[int(column == digit) for column in range(64)] for digit in range(10)]
    pixels = bytearray(256*240)
    hud = {"w": "11", "t": "400", "c": "02", "s": "000300"}
    ranks = {}
    for k, columns in smb_audit.FIELDS.items():
        ranks[k] = [[900 if i == int(n) else 100 for i in range(10)] for n in hud[k]]
        for x, n in zip(columns, hud[k]):
            pixels[(24+int(n)//8)*256+x+int(n)%8] = 48 if x % 16 else 32
    return glyphs, pixels, ranks


class TestPictureComparison(unittest.TestCase):
    def test_counter_tiles_and_corruption(self):
        glyphs, pixels, _ = screen_tiles()
        tiles = {bytes(g): i for i, g in enumerate(glyphs)}
        self.assertEqual(smb_audit.counters(pixels, tiles), dict(w=11, t=400, c=2, s=300))
        pixels[24*256+224] = 0
        self.assertEqual(smb_audit.counters(pixels, tiles)["t"], -1)

    @unittest.skipUnless(shutil.which("node"), "RGB comparison uses Node on the host")
    def test_registration_with_nonzero_origin_and_incomplete_tail(self):
        # Render a solid field. Compare with two waits of equal length,
        # one with a completely different underlying colour.
        glyphs, pixels, scores = screen_tiles()
        scene = dict(span=[81, 82], offsets=[0., 0.], points=[point(81), point(82)])
        pic, other = encode(pixels), encode(bytes([2])*61440)
        packet = dict(rows=6, video=[pic]*6, palette=encode(bytes([0]*6+[255]*3+[0]*183)),
                      complete=[1, 2, 3, 4, 5], t0=-1,
                      trace={"ram": encode(gameplay()*6)})
        options = [dict(first=2, video=[img]*3, sha256="mock", delay=i)
                   for i, img in enumerate((other, pic))]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with gzip.open(root / "features.jsonl.gz", "wt") as stream:
                for i in range(8):
                    print(json.dumps(dict(hud=scores, seconds=None, repeat=i == 1)), file=stream)
            script = Path(smb_audit.__file__).with_name("smb_sample.js")
            count = int(subprocess.check_output(["node", "-e",
                        "console.log(require(process.argv[1]).points.length)", str(script)]))
            samples = root / "lattice"
            samples.write_bytes(bytes(8*3*count))
            args = root, packet, [scene], glyphs, 81, samples
            report, rows = smb_audit.audit(*args, radius=1, initial=True, titles=options)
            self.assertEqual((report["pictures"], report["compared"], report["repeats"]), (8, 5, 1))
            self.assertEqual([r["delay"] for r in report["opening"]], [1, 0])
            self.assertGreater(report["opening"][1]["error"], 0)
            self.assertEqual(report["opening"][0]["error"], 0)
            self.assertEqual(report["pose"]["within_one"], 2)
            self.assertEqual(rows[-1]["flags"], "outside")
            self.assertEqual(rows[0]["picture"], 81)
            self.assertEqual(rows[0]["hud_diff"], "")
            self.assertEqual(rows[0]["replay_x"], 112)
            smb_audit.audit(*args, radius=1)
            for path in ("initial-alignment.csv", "alignment.csv"):
                with (root / path).open() as file:
                    self.assertEqual(len(list(csv.DictReader(file))), 8)
