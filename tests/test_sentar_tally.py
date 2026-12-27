"""Run the scene counter check on synthetic observations with known changes."""
from __future__ import annotations

import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools.sentar import tally
from tools.sentar.capture import Capture, RGB_SIZE

BOXES = dict(sites=[[10, 20, 4, 2], [20, 20, 4, 2]],
             counters=[[0, 8, 16, 1], [32, 8, 16, 1]], guard=[64, 8, 16, 1])


def picture(lit=2, value=0, *, partial=False, guard=0, strength=226):
    img = bytearray(RGB_SIZE)
    for i, site in enumerate(BOXES["sites"]):
        for pixel in tally.pixels(site):
            img[3 * pixel:3 * pixel + 3] = bytes([100 if i < lit else 0]) * 3
    for i, box in enumerate([*BOXES["counters"], BOXES["guard"]]):
        state = guard if i == 2 else 0 if i == 1 and partial else value
        for j, pixel in enumerate(tally.pixels(box)):
            level = 245 if j == 15 else strength if j < 12 and j // 6 < state else 0
            img[3 * pixel:3 * pixel + 3] = bytes([level]) * 3
    return bytes(img)


def check(images):
    capture = Capture(io.BytesIO())
    for rgb in images:
        capture.append(-1, rgb)
    return tally.compare(capture, BOXES, 40, 2)


class SentarVideoTally(unittest.TestCase):
    def test_one_or_more_sites_can_disappear_at_a_single_update(self):
        for removed in (1, 2):
            report = check([picture()] * 3 + [picture(2 - removed, 1)] * 3)
            self.assertEqual(report["updates"], [1, 1, 1])
            self.assertEqual(len(report["endpoints"]["removed"]), removed)
            self.assertEqual(report["status"], "within_bound")
            self.assertEqual(report["events"][0]["video_frame"], 43)
        report = check([picture()] * 3 + [picture(2, 1, partial=True)] * 3)
        self.assertEqual(report["updates"], [0, 0, 0])

    def test_two_changes_for_one_removal_are_visible_in_both_fields(self):
        report = check([picture()] * 2 + [picture(1, 1), picture(1, 2)] + [picture(1, 2)] * 2)
        self.assertEqual(report["updates"], [2, 2, 2])
        self.assertEqual(report["endpoints"]["removed"], [2])
        self.assertEqual(report["status"], "excess_updates")
        self.assertEqual([event["video_frame"] for event in report["events"]], [42, 43])

    def test_blank_flicker_new_sites_motion_and_unsteady_ends_are_inconclusive(self):
        before, after = picture(), picture(1, 1)
        for sequence in ([before] * 2 + [after] + [before] * 3,
                         [before] * 2 + [bytes(RGB_SIZE)] + [after] * 3,
                         [before] * 2 + [picture(1, 1, guard=2)] * 4,
                         [after] * 3 + [before] * 3,
                         [before] + [after] * 4,
                         [before] * 4 + [after]):
            report = check(sequence)
            self.assertEqual(report["status"], "inconclusive")
            self.assertTrue(report["issues"])
        with self.assertRaisesRegex(ValueError, "endpoint windows"):
            check([before, before, after, after])

    def test_a_threshold_dependent_excess_is_reported_as_such(self):
        report = check([picture()] * 3 + [picture(2, 1, strength=99)] * 3)
        self.assertEqual(report["status"], "threshold_sensitive")
        self.assertEqual(report["updates"], [1, 1, 0])

    def test_untrusted_layout_requires_independent_visible_areas(self):
        self.assertEqual(tally.layout(BOXES, 8), BOXES)
        for bad in (None, {}, dict(BOXES, extra=1), dict(BOXES, sites=[BOXES["guard"]]),
                    dict(BOXES, counters=BOXES["counters"][:1]), dict(BOXES, guard=[0, 0, 64, 1]),
                    dict(BOXES, guard=[0, 100, 1, 1]), dict(BOXES, sites=[[0, 130, 270, 1]])):
            with self.assertRaises(ValueError):
                tally.layout(bad, 8)

    def test_raw_review_contains_counter_crops_and_no_external_requests(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            raw, layout = root / "stream.rgb", root / "boxes.json"
            raw.write_bytes(picture() * 4 + picture(1, 1) + picture(1, 2) * 3)
            layout.write_text(json.dumps(BOXES))
            output, review = root / "out.json", root / "out.html"
            command = [sys.executable, "-B", str(Path(__file__).resolve().parents[1] / "tools/sentar"),
                       "tally", str(raw), "--raw", "--layout", str(layout), "--skip", "1",
                       "--window", "2", "-o", str(output), "--review", str(review)]
            done = subprocess.run(command, capture_output=True, text=True, timeout=30)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            record = json.loads(output.read_text())
            self.assertEqual([record["first"], record["last"]], [1, 7])
            self.assertEqual(record["status"], "excess_updates")
            self.assertNotIn("data:image", output.read_text())
            page = review.read_text()
            self.assertIn("2 of 2 candidates", page)
            self.assertIn(record["video_sha256"], page)
            self.assertEqual(page.count("data:image/png"), 10)
            self.assertNotIn("https://", page)
