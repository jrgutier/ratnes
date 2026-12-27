"""Video-only SMB route planning. Stand-in images and motion, no game data."""
import base64
import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools.sentar import route, smb_auto, smb_ground, smb_scenes, smb_worker
from tools.sentar.smb_launchers import landing, stop_window, tracks
from tools.sentar.smb_route import check_job
from tools.sentar.smb_tempo import drift, pace, trough


def digits(number):
    return [[920 if i == int(n) else 250 for i in range(10)] for n in str(number)]


def view(i, x=0, dx=0, level=11):
    line = bytes((73*((j+x) % 16)+15) % 256 for j in range(16))
    costs = [400 if j != dx else 0 for j in range(-2, 17)]
    hud = dict(c=digits(3), t=digits(311), s=digits(300), w=digits(level), align=[[0, 0, 860]])
    return dict(i=i, seconds=i/30, hud=hud, light=[465, 540, 233],
                pose=[[112, 145, 0, 920, 123]], main=costs, bottom=costs,
                floor=base64.b64encode(line*16).decode("ascii"))


class TestSurvey(unittest.TestCase):
    def test_floor_relative_to_first_with_duplicates_and_gap(self):
        path = [0, 5, 10, 10, 20, 25, 30, 35]
        rows = [view(i, x, x-path[i-1] if i else 0) for i, x in enumerate(path)]
        self.assertEqual(smb_ground.scroll(rows), path)
        rows[1]["floor"] = ""
        with self.assertRaises(ValueError):
            smb_ground.scroll(rows)

    def test_survey_preserves_picture_indices_and_masks_missing_pose(self):
        rows = [view(i, level=11 if i < 52 else 12) for i in range(20, 80)]
        rows[3]["pose"] = []
        rows[1]["hud"]["c"] = digits(8)  # isolated OCR error
        rows[9]["light"][0] = 0
        for i in range(24, 32):
            rows[i]["light"][0] = 0
        first, last = smb_scenes.survey(rows)
        self.assertEqual(first["span"], [20, 43])
        self.assertEqual(first["points"][3][8], -1)
        self.assertEqual(first["events"]["coins"], [[22, 3]])
        self.assertAlmostEqual(first["points"][3][1], 6.00988, places=4)
        self.assertEqual(last["level"], 12)
        self.assertEqual(last["span"], [52, 79])

    def test_survey_rejects_unsupported_evidence(self):
        rows = [view(i) for i in range(48)]
        for bad in (rows[:8], rows[1:6]+rows[7:], rows+[dict(rows[-1], i=48, seconds=None)],
                    rows+[dict(rows[-1], i=48, seconds=-1)]):
            with self.assertRaises(ValueError):
                smb_scenes.survey(bad)
        for row in rows:
            row["hud"]["w"] = [[100]*10]
        with self.assertRaisesRegex(ValueError, "world"):
            smb_scenes.survey(rows)

    def test_player_uses_motion_and_local_redetection(self):
        rows = [view(i) for i in range(12)]
        rows[5]["extra"] = rows[5]["pose"]
        rows[5]["pose"] = [[14, 40, 0, 995, 0]]
        poses = smb_scenes.player(rows, list(range(12)), [0]*12)
        self.assertEqual(poses[5][:2], [112, 145])

    def test_sprint_before_slowdown(self):
        group = smb_scenes.survey([view(i, i*5, 5) for i in range(40)])[0]
        probe = [(i*2.5, 112, 145) for i in range(8)]
        ticks = pace(group, 100, probe, 0)
        self.assertEqual(ticks, list(range(100, 180, 2)))
        self.assertEqual(drift(group, [[p[0], t] for p, t in zip(group["points"], ticks)],
                               100, 105, 154), 0)
        with self.assertRaises(ValueError):
            trough([], 100, 200, 10)

    def test_projectiles_allow_outliers_but_exclude_distractors(self):
        points = [[i, i*2, 112, 165, 100+5*i] for i in range(22)]
        shots = [[i, 200-8*i, 192, 800, -250, 0] for i in range(12)]
        shots.extend([[3, 41, 192, 850, -230, 0], [4, 42, 176, 840, 200, 0],
                      [14, 40, 192, 201, -230, 0], [16, 41, 192, 800, -43, 0]])
        values, = tracks({"shots": sorted(shots)}, points)
        self.assertEqual(len(values), 12)
        self.assertEqual(values[6], [12, -24, 192, 282])

    def test_contact_from_scroll_facing_and_score(self):
        points = []
        for i in range(81):
            c = 110 if i < 20 else 110 + 2*(i-19)
            s = 300 if i < 70 else 450 + 100*(i-70)
            points.append([i, i*2, 109, 161, c, 3, s, 99, 980, 90 if i > 37 else -100])
        wait = stop_window(points)
        self.assertEqual(len(wait), 20)
        self.assertEqual(landing(points, wait), (38, 79, 139, 147, 850))
        with self.assertRaises(ValueError):
            stop_window(points[21:])


class TestAuto(unittest.TestCase):
    def test_no_plan_or_guide_in_automatic_mode(self):
        with tempfile.TemporaryDirectory() as d:
            args = ["rom", "-o", d+"/out", "--auto"]
            vid = ["--video", "cam"]
            self.assertTrue(route.options(args + vid).locate_screen)
            self.assertIsNone(route.options(args + vid).frames)
            self.assertFalse(route.options(args + vid + ["--raw"]).locate_screen)
            self.assertTrue(route.options(args + vid + ["--measure-only"]).measure_only)
            bad = [["--plan", "foo"], vid+["--guide", "f"], vid+["--boot", "50"], vid+["--width", "2"]]
            for a in bad:
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    route.options(args + a)

    def test_wrong_scene_order_does_not_call_solver(self):
        for ids in ([], [11, 11], [11, 11, 21], [11, 11, 11, 12, 12, 41, 82]):
            with self.assertRaisesRegex(ValueError, "scene order"):
                smb_auto.solve(None, [dict(level=n) for n in ids])

    def test_validation(self):
        with self.assertRaisesRegex(ValueError, "recording survey"):
            smb_worker.run(dict(scenes=[], plan={}))
        for value in (-1, True, 7):
            with self.assertRaisesRegex(ValueError, "landing window"):
                check_job(dict(method="landing", reach=value, name="a", score=1, observations="one",
                               contact=20, second=100, end=150), {"one": []})

    def test_worker_cannot_substitute_inputs_or_a_different_survey(self):
        with tempfile.TemporaryDirectory() as d:
            opts = route.options(["rom", "-o", d+"/out", "--video", "cam", "--auto"])
            with patch.object(route, "run", return_value={"scenes_sha256": "wrong"}) as run:
                with self.assertRaisesRegex(ValueError, "different recording"):
                    route.execute(opts, [dict(level=11)])
            request, = run.call_args[0]
            self.assertNotIn("plan", request)
            self.assertEqual(request["scenes"], [dict(level=11)])

    @unittest.skipUnless(shutil.which("node"), "survey uses Node on the host")
    def test_detector_handles_eof_but_rejects_partial_frame(self):
        tile = [(i%3 == 1) for i in range(64)]
        config = dict(poses=[], glyphs=[tile]*36, windows=[], origin=33, frames=None,
                      projectile=[i % 3 for i in range(256)])
        detector = Path(smb_auto.__file__).with_name("smb_observe.js")
        sky = bytes([85, 127, 205]) * 256 * 240
        with tempfile.TemporaryDirectory() as root:
            path = Path(root, "setup")
            path.write_text(json.dumps(config))
            out = Path(root, "observed")
            cmd = ["node", str(detector), str(path), str(out)]
            subprocess.run(cmd, input=sky*2, check=True)
            first, second = map(json.loads, out.read_text().splitlines())
            self.assertEqual((first["i"], second["i"]), (33, 34))
            self.assertEqual(second["light"][1], 1000)
            self.assertEqual(len(base64.b64decode(first["floor"])), 256)
            self.assertFalse(first["projectiles"])
            out.unlink()
            proc = subprocess.run(cmd, input=sky[:-1], capture_output=True)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn(b"partial RGB frame", proc.stderr)
