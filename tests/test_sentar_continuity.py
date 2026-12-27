"""Checks of picture timing on synthetic data, with no external recording."""
from pathlib import Path
import shutil
import tempfile
import unittest

from tools.sentar import continuity, continuity_steps as steps, continuity_video as video
from tools.sentar.continuity_sound import Audio, curves, window


class TestContinuity(unittest.TestCase):
    def test_tied_images_and_edges_of_search_are_ambiguous(self):
        q = [0]*31
        q[15] = 8000
        self.assertTrue(video.locate(q, 80, 80)["clear"])
        q[7] = 7990
        self.assertFalse(video.locate(q, 80, 80)["clear"])
        q[0] = 9500
        self.assertFalse(video.locate(q, 80, 80)["clear"])

    def test_inserted_clock_change_and_hold(self):
        times = [i/30 for i in range(420)]
        rows = [dict(picture=i, seconds=t, clear=True, offset=0 if i<210 else 6,
                     row=2*i+(0 if i<210 else 6), advance=2, excess=0)
                for i, t in enumerate(times)]
        empty = Audio({}, [], 5)
        rows[59].update(advance=0, excess=-2, offset=-2)
        rows[60].update(advance=0, excess=-2, offset=-4)
        rows[61].update(advance=6, excess=4)
        rows[210].update(advance=8, excess=6)
        a, b = list(steps.events(rows, times, empty))
        self.assertTrue(a["catch_up"])
        self.assertFalse(b["catch_up"])
        near = steps.contrast(rows, times, empty, 7, 2, .1)
        far = steps.contrast(rows, times, empty, 7, 5, .25)
        self.assertEqual(steps.classify(near, far), "picture")
        self.assertEqual(steps.classify(dict(near, audio=100), dict(far, audio=100)), "both")
        self.assertEqual(steps.classify(dict(near, audio=-100), dict(far, audio=-100)), "different")

    def test_audio_delay_and_silence(self):
        music = [sum(1 << ((i*i+i+7*j)%109) for j in range(4)) for i in range(300)]
        sound = Audio({}, curves([0]*8+music, music, 0, 18), 5)
        self.assertEqual(window(sound, .5, 2.5)["lag_ms"], 80)
        silence = Audio({}, curves([0]*300, music, 0, 18), 5)
        self.assertFalse(window(silence, .5, 2.5)["clear"])

    def test_repeats_include_first_and_last(self):
        rows = [dict(picture=8+i, repeat=r) for i, r in enumerate([0, 1, 1, 0, 1])]
        self.assertEqual(list(steps.streaks(rows)), [dict(first=8, last=10, repeats=2),
                                                    dict(first=11, last=12, repeats=1)])

    @unittest.skipUnless(shutil.which("node") and shutil.which("ffmpeg") and shutil.which("ffprobe"),
                         "video host tools required")
    def test_decoded_planes_and_numbering(self):
        import json
        import subprocess
        with tempfile.TemporaryDirectory() as folder:
            clip, dest = Path(folder, "clip.mkv"), Path(folder, "out")
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=32x32:r=30",
                            "-frames:v", "5", "-c:v", "ffv1", str(clip)], check=True)
            continuity.continuity_main([str(clip), "--first-picture", "90", "-o", str(dest)])
            report = json.loads((dest / "continuity.json").read_bytes())
            self.assertEqual(report["repeats"], 4)
            self.assertEqual(report["runs"][0]["first"], 90)
            self.assertFalse(report["pts_gaps"])
