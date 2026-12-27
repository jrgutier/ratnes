"""Whole button holds in a noisy recording, including unsampled and delayed effects."""
from __future__ import annotations

import argparse
import io
import json
from types import SimpleNamespace
import unittest

from tools.sentar import fewer, presses
from tools.sentar.capture import Capture, RGB_SIZE
from tools.sentar.cli import arguments
from tools.sentar.search import extend
from tools.sentar.verify import RGB
from tools.sentar.vision import Matcher


class Delay:
    """One row of delay. The second player affects a different image channel."""

    def __init__(self):
        self.last = 0

    def restore(self, data):
        self.last = int.from_bytes(data, "little")

    def save(self):
        return self.last.to_bytes(2, "little")

    def play(self, pad):
        frame = bytes((self.last & 255, self.last >> 8, 0)) * 64 + bytes(RGB_SIZE - 192)
        self.last = pad
        return frame


def example(pads, groups, limit=0, trials=1000, states=128):
    opts = arguments().parse_args(["rom", "video", "-o", "result.rnm", "--skip", "42",
                                   "--audit-presses", "BA/A", "--track", "0", "--review", "new.html"])
    opts.track, opts.max_trials, opts.max_states = limit, trials, states
    machine = Delay()
    initial = machine.save()
    images = [machine.play(pad) for pad in pads]
    chain = b""
    capture = Capture(io.BytesIO())
    for image, group in zip(images, groups):
        chain = extend(chain, image)
        for _ in group:
            capture.append(-1, image)
    solution = SimpleNamespace(pads=pads, alignment=list(range(len(pads))), state=machine.save(), chain=chain)
    matcher = Matcher(capture, groups, RGB, opts)
    report = presses.PressAudit(machine, initial, solution, matcher, opts).run(8)
    return report, matcher, images


class SentarVideoPresses(unittest.TestCase):
    def test_button_syntax_and_contiguous_holds_include_the_clip_boundaries(self):
        self.assertEqual(presses.buttons("ab/BA"), 0x303)
        self.assertEqual(presses.buttons("./r"), 0x8000)
        for invalid in ("AA", ".", "a//B", "", ",", "x", ".a", "A/"):
            with self.assertRaises(argparse.ArgumentTypeError):
                presses.buttons(invalid)
        self.assertEqual(sorted(presses.holds([0x101, 0x103, 1, 2, 3], 0x101)),
                         [(0, 2, 256), (0, 3, 1), (4, 5, 1)])

    def test_one_omission_replays_only_the_observed_rows_and_handles_both_ports(self):
        seq = [0x101, 0x101, 0x100, 0, 2]
        result, matcher, images = example(seq, [[0], [], [], [1, 2], [3]])
        self.assertEqual(result["counts"], dict(unchanged=1, unsampled=1, conflict=1))
        short, long, final = result["events"]
        self.assertEqual((short["length"], short["first_raw_change"], short["rejoined"]), (2, 9, 11))
        self.assertTrue(short["at_start"])
        self.assertEqual((long["player"], long["first_sampled_change"]), (2, 11))
        self.assertEqual(long["comparison"]["video_frame"], 43)
        self.assertEqual(final["button"], "B")
        self.assertTrue(final["at_end"])
        self.assertEqual(len(matcher.press_samples), 1)
        presses.collect(matcher, 1, images[3])
        sample, = matcher.press_samples[1]
        self.assertEqual(sample["observed"], sample["replay"])
        self.assertNotEqual(sample["observed"], sample["without"])
        self.assertEqual(seq, [0x101, 0x101, 0x100, 0, 2])
        self.assertNotIn("data:image", json.dumps(result))

    def test_a_changed_raw_picture_can_fit_and_trial_limits_remain_explicit(self):
        pads = [0, 1, 1, 0, 1, 0]
        groups = [[i] for i in range(6)]
        result, _, _ = example(pads, groups, limit=1, states=1)
        self.assertEqual(result["counts"], dict(fits=2))
        self.assertEqual(result["events"][0]["comparison"]["video_frame"], 44)
        result, _, _ = example(pads, groups, trials=2, states=1)
        self.assertEqual(result["status"], "trial_limit")
        self.assertEqual((result["trials"], result["tested"], result["total"]), (2, 0, 2))
        self.assertEqual(result["events"][0]["status"], "trial_limit")
        self.assertIn("0/2", presses.describe(result))

    def test_matches_must_survive_every_picture_even_after_release(self):
        pads = [0, 1, 0, 0, 0]
        groups = [[i] for i in range(5)]
        result, _, _ = example(pads, groups)
        event, = result["events"]
        self.assertEqual(event["status"], "conflict")
        self.assertEqual(event["movie_frame"], 9)
        self.assertEqual(event["length"], 1)
        self.assertEqual(event["comparison"]["movie_frame"], 10)
        self.assertEqual(event["comparison"]["video_frame"], 44)

    def test_earliest_exact_rejoin_selects_disjoint_edits_even_on_different_ports(self):
        trials = [dict(status="fits", button="A", player=1, movie_frame=5, length=3, rejoined=10),
                  dict(status="unchanged", button="B", player=1, movie_frame=6, length=1, rejoined=8),
                  dict(status="fits", button="A", player=2, movie_frame=8, length=1, rejoined=10),
                  dict(status="conflict", button="A", player=1, movie_frame=9, length=1),
                  dict(status="unsampled", button="A", player=1, movie_frame=11, length=1)]
        chosen = presses.independent(trials, 12)
        self.assertEqual(chosen, [1, 2, 4])
        audit = dict(first_row=5, end_row=11, events=trials, independent=chosen, status="complete")
        pads = [1, 3, 1, 256, 1, 0, 1]
        self.assertEqual(fewer.omitted(pads, audit), [1, 1, 1, 0, 1, 0, 0])
        with self.assertRaisesRegex(ValueError, "disagrees"):
            fewer.omitted([0] * 7, audit)
        audit["status"] = "trial_limit"
        self.assertIsNone(fewer.test(None, None, None, None, audit))
