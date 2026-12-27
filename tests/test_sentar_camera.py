"""Known screen geometry, unrecognizable footage and automatic camera options."""
import base64
import contextlib
import io
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from tools.sentar import smb_screen as screen
from tools.sentar.route import options


def terrain(glare=False):
    """Synthetic 1-1-like landmarks without any cartridge graphics."""
    sky = bytes([90, 110, 250])
    frame = bytearray(sky * 256 * 240)
    seed = 333
    for y in range(240):
        for x in range(256):
            if (16 <= y < 32 or (47 < y < 72 and 132 < x < 166) or y >= 208
                    or (y >= 172 and (x < 80 or x > 195))):
                seed = seed * 48271 % 2147483647
                if y < 208 and seed % 3 == 0:
                    continue
                off = (x + 256*y) * 3
                bright = [255]*3 if y < 208 or glare else [240, 180, 70]
                color = bright if (seed // 3) % 2 else [50, 40, 10]
                frame[off:off+3] = bytes(color)
    return bytes(frame)


def scene(rgb):
    # Non-centred twofold enlargement with another bright object in the margin.
    top, left, width = 18, 148, 702
    output = bytearray(width * 535 * 3)
    for y in range(480):
        start = (top + y) * width * 3
        output[start:start+120] = b"\x80\x90\xff"*40
        row = rgb[(y//2)*768:(y//2+1)*768]
        offset = start + left*3
        output[offset:offset+1536] = b"".join(row[x:x+3]*2 for x in range(0, 768, 3))
    return width, 535, output


class TestCamera(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "camera fitting uses Node on the host")
    def test_screen_from_asymmetric_frame(self):
        rgb = terrain()
        bank = {"opening": base64.b64encode(rgb)}
        estimate = screen.locate(bank, *scene(rgb))
        self.assertNotIn("opening", bank)
        self.assertEqual(estimate["sky"], [148, 18, 660, 434])
        for u in (-.8, 0, .7):
            for v in (-.8, 0, .7):
                x, y = screen.project(u, v, estimate["crt"]["model"])
                self.assertAlmostEqual(x, 404 + u*256, delta=1.5)
                self.assertAlmostEqual(y, 258 + v*240, delta=1.5)

    @unittest.skipUnless(shutil.which("node"), "camera fitting uses Node on the host")
    def test_white_floor_can_extend_the_initial_mask(self):
        rgb = terrain(glare=True)
        estimate = screen.locate({"opening": base64.b64encode(rgb)}, *scene(rgb))
        self.assertGreater(estimate["sky"][3], 434)
        for u in (-.8, 0, .7):
            for v in (-.8, 0, .7):
                x, y = screen.project(u, v, estimate["crt"]["model"])
                self.assertAlmostEqual(x, 404 + u*256, delta=1.5)
                self.assertAlmostEqual(y, 258 + v*240, delta=1.5)

    @unittest.skipUnless(shutil.which("node"), "camera fitting uses Node on the host")
    def test_missing_sky(self):
        cmd = ["node", str(Path(screen.__file__).with_name("smb_camera.js")), "256", "240"]
        result = subprocess.run(cmd, input=terrain() + bytes(256*240*3), capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"No 1-1 sky", result.stderr)

    def test_options(self):
        with tempfile.TemporaryDirectory() as d:
            args = ["rom", "-o", d+"/out", "--locate-screen"]
            self.assertTrue(options(args + ["--video", "cam", "--frames", "1", "--measure-only"]).locate_screen)
            invalid = [["--plan", "a"], ["--video", "cam", "--frames", "1", "--raw"],
                       ["--video", "cam", "--guide", "guide", "--crop", "auto"]]
            for bad in invalid:
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    options(args + bad)
