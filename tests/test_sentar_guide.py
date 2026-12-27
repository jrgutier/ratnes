"""SMB video annotations, motion, masking, calibration and streaming checks."""
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from tools.sentar import smb_guide as guide
from tools.sentar import smb_screen as screen
from tools.sentar.capture import Capture, RGB_SIZE
from tools.sentar.route import options


def recipe():
    return dict(version=1, origin=20, frames=4, windows=[["ledge", 21, 22, 48, 24, 84, 89]],
                groups={"first": dict(span=[20, 23], ticks=[[20, 1], [22, 3]],
                                      scroll=[[20, 93], [23, -1]], offsets=[[21, .45, -.2]],
                                      select=[[21, "ledge", 1]], hide=[[22, 22]])},
                stages=[dict(name="go", method="beam", observations="first", width=4, end=6)])


def rank(digit):
    return [900 if i == digit else 800 for i in range(10)]


def row(i):
    a, b = [48, 77, 0, 1000, -89], [52, 81, 1, 905, 70]
    return dict(i=i, pose=[a], boxes={"ledge": [a, b]}, bottom=[40, 46, 12, 1, 22],
                main=[100, 2, 27], hud=dict(t=list(map(rank, [3, 9, 9])),
                                           c=[rank(0), rank(1)], s=[rank(8), rank(0)]))


class TestGuide(unittest.TestCase):
    def test_sparse_ticks_pose_selection_and_scroll(self):
        settings = recipe()
        guide.review(settings)
        rows = [row(k) for k in range(20, 24)]
        rows[3]["pose"] = []
        p = guide.build(settings, rows)
        data = p["observations"]["first"]
        self.assertEqual([v[1] for v in data], [1, 3, 3, 5])
        self.assertEqual(data[0][2:5], [48, 77, 93])
        self.assertEqual(data[1], [21, 3, 51.55, 81.2, 94, 1, 80, 399, 905, 70])
        self.assertEqual(data[2][4:9], [95, 1, 80, 399, -1])
        self.assertEqual(data[3][4], -1)
        self.assertEqual(data[3][8], -1)
        settings["groups"]["first"].update(track="main", floor=920)
        data = guide.build(settings, rows)["observations"]["first"]
        self.assertEqual(data[1][8], -1)
        self.assertEqual(data[2][4], 91)

    def test_guide_rejects_hidden_input_data(self):
        for item in (dict(pads=[130]), dict(movie="other.rnm"), dict(states=[]), dict(positions=[]),
                     dict(boot=1), dict(ticks=[[21, 2], [20, 1]]), dict(offsets=[[21, 10, 10]]),
                     dict(hide=[[21, 24]]), dict(span=[19, 22]), dict(select=[[22, "ledge", -1]])):
            spec = recipe()
            spec["groups"]["first"].update(item)
            with self.subTest(item=item), self.assertRaises(ValueError):
                guide.review(spec)
        for item in (dict(pads=[]), dict(crt={}), dict(stages=[]),
                     dict(windows=[["top", 0, 7, 1, 1, 2, 2]]), dict(frames=0)):
            with self.subTest(item=item), self.assertRaises(ValueError):
                guide.review(dict(recipe(), **item))

    def test_check_detection_order_and_presence(self):
        settings = recipe()
        rows = [row(k) for k in range(20, 24)]
        with self.assertRaisesRegex(ValueError, "order"):
            guide.build(settings, rows[::-1])
        with self.assertRaisesRegex(ValueError, "count"):
            guide.build(settings, rows[1:])
        rows[1]["boxes"]["ledge"].pop()
        with self.assertRaisesRegex(ValueError, "missing selected"):
            guide.build(settings, rows)

    def test_blank_detection_pass_and_digits(self):
        with self.assertRaises(ValueError):
            guide.review(dict(version=1, frames=4))
        spec = dict(version=1, frames=4)
        guide.review(spec, True)
        self.assertIsNone(guide.build(spec, [row(k) for k in range(4)]))
        self.assertEqual(guide.number([rank(0), rank(7)]), 7)
        self.assertEqual(guide.number([rank(0), [900, 879] + [0]*8]), -1)
        self.assertEqual(guide.number([[0]*9 + [609]]), -1)

    def test_cubic_camera_and_boundaries(self):
        model = [[128, 128, 0] + [0]*7, [120, 0, 120] + [0]*7]
        guide.check_camera(dict(model=model, box=[0, 0, 256, 240]))
        self.assertEqual(screen.project(.5, -.25, model), [192, 90])
        model[0][8] = 32
        self.assertEqual(screen.project(.5, -.25, model), [193, 90])
        with self.assertRaises(ValueError):
            guide.check_camera(dict(model=model, box=[20, 0, 10, 240]))

    def test_stream_digests_and_opening_compatibility(self):
        stream, capture = io.BytesIO(), Capture(io.BytesIO())
        receiver = screen.Stream(stream)
        for i in range(2):
            rgb = bytes([i]) * RGB_SIZE
            capture.append(i/30, rgb)
            receiver.append(i/30, rgb)
        self.assertEqual(capture.signature.digest(), receiver.signature.digest())
        self.assertEqual(len(stream.getvalue()), 2 * RGB_SIZE)
        with tempfile.TemporaryDirectory() as tmp:
            args = ["rom", "--video", "camera", "--raw", "-o", tmp + "/new"]
            self.assertEqual(options(args + ["--frames", "2"]).fps, 0)
            self.assertTrue(options(args + ["--guide", "settings", "--measure-only"]).measure_only)

    @unittest.skipUnless(shutil.which("node"), "guided video uses Node on the host")
    def test_node_reads_exact_pictures_and_finds_scroll(self):
        # Synthetic stripes move 5 pixels left. A black last frame has no pose.
        bank = dict(glyphs=[[0, 1]*32]*36, poses=[], origin=300, frames=3, windows=[])
        with tempfile.TemporaryDirectory() as tmp:
            config, rows = Path(tmp, "guide"), Path(tmp, "rows")
            config.write_text(json.dumps(bank))
            cmd = ["node", str(Path(screen.__file__).with_name("smb_observe.js")), str(config), str(rows)]
            striped = bytes((167*x + 11) % 256 for x in range(256) for _ in range(3))
            raw = striped * 240 + (striped[15:] + striped[:15]) * 240 + bytes(RGB_SIZE)
            subprocess.run(cmd, input=raw, check=True)
            a, b, c = map(json.loads, rows.read_text().splitlines())
            self.assertEqual([a["i"], b["i"], c["i"]], [300, 301, 302])
            self.assertEqual(b["bottom"].index(min(b["bottom"])) - 2, 5)
            self.assertEqual(c["pose"], [])
            self.assertEqual(guide.number(c["hud"]["t"]), -1)
