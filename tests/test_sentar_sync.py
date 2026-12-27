"""Registrations, long tracking and visual comparison need no external ROM or capture."""
from __future__ import annotations

from contextlib import redirect_stderr
import io
import itertools
from fractions import Fraction
import json
import math
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

from test_sentar import RATNES, SENTAR, frames, sprite_rom
from tools.sentar.align import Index, area, steady_path
from tools.sentar import pace
from tools.sentar import inputs, preset, record as records, verify
from tools.sentar.input_chart import chart
from tools.sentar.calibrate import Registered, estimate, excluded, mapping
from tools.sentar.capture import Capture, RGB_SIZE
from tools.sentar.cli import arguments, validate
from tools.sentar import clock_audit, cue_transfer, history, holdout, late_clock, onset
from tools.sentar.clockfit import candidates, fit_counter, smooth
from tools.sentar.continuation import controls, seam
from tools.sentar.challenge import measure, replacements, windows
from tools.sentar.display import by_counter, bridge, counter, exclusion, profile, resets
from tools.sentar.evidence import contradiction, interior
from tools.sentar.emulator import append_inputs
from tools.sentar.events import events, introduces_opposition
from tools.sentar.holds import Holds
from tools.sentar.opposition import Removal, variants
from tools.sentar.rescue import axes, axis_choices, coast, coast_choices, crossing, drift, reopen, turn_row, turns
from tools.sentar.retime import Edit, at_first_slip, delayed_change, flat_run, retry_burst, stutter, undo_gap
from tools.sentar.long_hold import (after_tap, combined, interrupted_turn, pauses, pulse_lengths, retap, simplified,
                                    transient_release, turn_and_release, turn_on_press, two_edges)
from tools.sentar.menu import Menu, audit as audit_menu, pulse
from tools.sentar import menu_cues
from tools.sentar.search import extend
from tools.sentar.scan import scan, summarize
from tools.sentar.scan_review import page
from tools.sentar.splits import chains, find_marks
from tools.sentar.sync import locate
from tools.sentar.timing import describe, measure as interval, presentation, timestamp
from tools.sentar.track import Track
from tools.sentar.viewport import Transition, bounds, changes, discover, transform
from tools.sentar.vision import Edges, View, absolute, count_outliers, luma, population
from tools.video.presets import region_fps


def sequence(pictures, fps=0):
    capture = Capture(io.BytesIO())
    for i, picture in enumerate(pictures):
        capture.append(i / fps if fps else -1, picture)
    return capture


def screen(index):
    """Two independently moving rectangles on a mostly stationary screen."""
    rgb = bytearray([8, 12, 24] * (256 * 240))
    for y in range(240):
        x = (index * 3 + 2 * (y // 24)) % 160
        pos = (y * 256 + x) * 3
        rgb[pos:pos + 84] = b"\xc0\xd0\xbb" * 28
    for y in range(24):
        pos = (((index * 5) % 210 + y) * 256 + 200) * 3
        rgb[pos:pos + 144] = b"\x9a\x12\x4e" * 48
    return bytes(rgb)


def defaults():
    opts = arguments().parse_args(["game.nes", "video", "-o", "out.rnm", "--progress", "0"])
    opts.max_mae = 15
    opts.max_conflict = 32
    opts.challenge = 12
    opts.min_motion_score = 0.65
    opts.min_run = 10
    opts.min_motion = 6
    opts.auto_crop = False
    opts.video_sha256 = "capture"
    return opts


class SentarVideoSync(unittest.TestCase):
    def test_preceding_picture_survives_transport_without_changing_the_first_observation(self):
        from tools.sentar.capture import decode
        pictures = [screen(i) for i in range(4)]
        with tempfile.TemporaryDirectory() as folder:
            opts = defaults()
            opts.video = Path(folder, "example.rgb")
            opts.video.write_bytes(b"".join(pictures))
            opts.raw = True
            opts.frames = 1
            clip = Capture(io.BytesIO(), preceding=True)
            with self.assertRaisesRegex(ValueError, "predecessor"):
                decode(clip, opts)
            opts.skip = 2
            decode(clip, opts)
        payload = clip.file.getvalue()
        remote = Capture(io.BytesIO(), preceding=True)
        with self.assertRaisesRegex(ValueError, "missing picture"):
            remote.receive(io.BytesIO(payload[:RGB_SIZE-1]))
        remote.receive(io.BytesIO(payload))
        self.assertEqual(remote.previous, pictures[1])
        self.assertEqual(len(remote.index), 1)
        self.assertEqual(remote.picture(0), pictures[2])
        self.assertEqual(remote.signature.digest(), clip.signature.digest())
        offsets = [1, 1, -1, -1]
        registered = Registered(remote, offsets)
        expected = Registered(sequence(pictures), offsets).picture(1)
        self.assertEqual(onset.prior(registered, 0, opts, {}), expected)

    def test_timing_a_shifted_start_requires_the_replay_clock_to_agree(self):
        pictures = [screen(i) for i in range(7)]
        opts = defaults()
        opts.track, opts.skip, opts.cue_window = 0, 0, 2
        opts.cues, opts.cue_source = [[0, 0, 256, 240]] * 2, "source"
        view = onset.area(opts, opts.cues[0])
        opts.cue_hashes = [onset.signature(view, pictures[i]) for i in (2, 6)]
        # The right picture appears one observation later than the clock predicts.
        video = sequence([pictures[i] for i in (0, 1, 1, 2, 4, 5, 6)])
        locator = cue_transfer.Locator(video, list(range(7)), opts, dict(offsets=None))
        for i, rgb in enumerate(pictures):
            locator.consider(i, rgb)
        result = locator.aligned(dict(movie_frame=6, video_frame=6))
        self.assertEqual(result["marks"], [3, 6])
        self.assertFalse(result["aligned"])

    def test_shifted_cue_moves_the_target_box_without_moving_the_video(self):
        opts = defaults()
        opts.track, opts.skip, opts.cue_window = 0, 0, 2
        opts.cue_shift = 1
        self.assertEqual(set(cue_transfer.offsets([0, 0, 8, 8], opts)), {(0, 0), (1, 0), (0, 1), (1, 1)})
        opts.cues = [[31, 20, 8, 8], [30, 20, 8, 8]]
        original = opts.cues.copy()

        def block(color):
            frame = bytearray(RGB_SIZE)
            for y in range(20, 28):
                i = (y * 256 + 30) * 3
                frame[i:i + 24] = bytes((color,)) * 24
            return bytes(frame)

        black, on, off = block(0), block(140), block(45)
        view = onset.area(opts, opts.cues[1])
        opts.cue_source = "example"
        opts.cue_hashes = [onset.signature(view, patch) for patch in (on, off)]
        frames = SimpleNamespace(picture=[black, on, off].__getitem__)
        record = dict(offsets=None, start_frame=0, changes=[[0, 0]], movie_frames=3, picture_count=3)
        result = cue_transfer.locate(frames, frames, opts, record)
        self.assertEqual(result["marks"], [1, 2])
        self.assertEqual(result["shifts"], [[-1, 0], [0, 0]])
        self.assertEqual(opts.cues, original)
        opts.cue_shift = 0
        self.assertEqual(cue_transfer.locate(frames, frames, opts, record)["status"], "no_match")

    def test_unique_event_pair_must_be_in_order_on_both_clocks(self):
        rand = random.Random(80)
        for _ in range(100):
            a, b = [[(rand.randrange(9), rand.randrange(9)) for _ in range(rand.randrange(6))] for _ in range(2)]
            expected = [[x, y] for x in a for y in b if x[0] < y[0] and x[1] < y[1]]
            actual = cue_transfer.ordered(a, b)
            self.assertEqual(len(actual), min(2, len(expected)))
            for pair in actual:
                self.assertIn(pair, expected)

    def test_auto_marks_need_both_video_and_replay_and_ignore_the_template_times(self):
        black, red, white = bytes(RGB_SIZE), bytes([255, 0, 0]) * (RGB_SIZE // 3), bytes([255]) * RGB_SIZE
        opts = defaults()
        opts.track, opts.skip, opts.cue_window = 1, 0, 3
        opts.cues = [(40, 40, 8, 8)] * 2
        view = onset.area(opts, opts.cues[0])
        audit = {name: dict(box=list(opts.cues[0]), after_rgb_sha256=onset.signature(view, patch),
                            video_frame=999999, movie_frame=42) for name, patch in (("start", red), ("end", white))}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sample.json"
            path.write_text(json.dumps(dict(cue_audit=audit)))
            opts.cues, opts.cue_hashes, opts.cue_source = cue_transfer.template(path)
            path.write_text("{}")
            with self.assertRaises(ValueError):
                cue_transfer.template(path)
        pictures = [black, red, red, black, black, white]
        record = dict(offsets=None, start_frame=0, changes=[[0, 0]], movie_frames=6, picture_count=6)
        video = SimpleNamespace(picture=pictures.__getitem__)
        replay = SimpleNamespace(picture=pictures.copy().__getitem__)
        self.assertEqual(cue_transfer.locate(video, replay, opts, record)["marks"], [1, 5])
        pictures[1] = black
        self.assertEqual(cue_transfer.locate(video, replay, opts, record)["marks"], [2, 5])
        pictures[4] = white
        pictures[5] = white
        pictures[2] = black
        self.assertEqual(cue_transfer.locate(video, replay, opts, record)["status"], "no_match")
        pictures[1] = pictures[3] = red
        pictures[4] = black
        self.assertEqual(cue_transfer.locate(video, replay, opts, record)["status"], "ambiguous")

    def test_hidden_areas_require_one_clock_even_when_each_fits_in_isolation(self):
        pictures = [dict(video_frame=100 + i, movie_frame=50 + i) for i in range(4)]
        # To explain both middle observations the clock would have to go backwards.
        choices = [{50: 0}, {51: 1, 52: 0}, {51: 0, 52: 3}, {53: 0}]
        result = holdout.summarize([(0, 0, 10, 1), (20, 0, 8, 2)], pictures, choices, 1)
        self.assertEqual(result["intervals"], [[101, 102]])
        self.assertEqual(result["regions"][1]["intervals"], [[102, 102]])
        self.assertEqual((result["failed"], result["minimum_failed"]), (2, 1))
        self.assertEqual(len(result["moves"]), 1)
        choices[2][52] = 0
        fixed = holdout.summarize([(0, 0, 10, 1)], pictures, choices, 1)
        self.assertEqual((fixed["remaining"], fixed["moves"]), ([], [[101, 52]]))

    def test_hidden_area_clock_matches_brute_force(self):
        rand = random.Random(73)
        rows = [2, 3, 3, 4, 5]
        for _ in range(70):
            choices = [{j: rand.randrange(3) for j in range(i - 1, i + 2)} for i in rows]
            def cost(path):
                return (sum(bool(domain[j]) for domain, j in zip(choices, path)),
                        sum(i != j for i, j in zip(rows, path)), sum(abs(i - j) for i, j in zip(rows, path)))
            best = min(cost(x) for x in itertools.product(*choices) if list(x) == sorted(x))
            path = holdout.minimize(rows, choices)
            self.assertEqual(path, sorted(path))
            self.assertEqual(cost(path), best)

    def test_hidden_region_registration_must_also_fit_the_main_image(self):
        opts = defaults()
        opts.track, opts.shift = 0, 1
        opts.ignore = [(10, 10, 6, 4)]
        opts.holdout = [(10, 10, 7, 4)]
        with self.assertRaisesRegex(ValueError, "ignored region"):
            holdout.regions(opts)
        opts.holdout = [(10, 10, 6, 4)]
        views = holdout.regions(opts)
        observed = bytes(RGB_SIZE)
        alternate = bytearray(observed)
        alternate[3 * (180 * 256 + 100)] = 1
        hidden = bytearray(observed)
        hidden[3 * (12 * 256 + 13)] = 1
        frames = SimpleNamespace(picture=[hidden, alternate, observed].__getitem__)
        result = holdout.measure(views, View(opts), observed, frames,
                                 dict(movie_frame=0, shift=(0, 0)), [0, 1, 2])
        self.assertEqual(result, {0: 1, 2: 0})

    def test_cues_see_explicit_masked_areas_and_require_distinguishable_transitions(self):
        opts = defaults()
        opts.track, opts.ignore = 3, [(20, 20, 16, 16)]
        view = onset.area(opts, (20, 20, 16, 16))
        self.assertEqual((view.pixels, opts.ignore), (256, [(20, 20, 16, 16)]))
        off, on = bytes(RGB_SIZE), bytes([168]) * RGB_SIZE
        rows = [(i, view.project(p)) for i, p in enumerate([off, on, on, off, on], 20)]
        self.assertEqual(onset.candidates(view, rows, off, on), {21: (0, 0), 24: (0, 0)})
        self.assertEqual(onset.candidates(view, rows, off, off), {})
        opts.track = 255
        self.assertEqual(onset.candidates(onset.area(opts, (20, 20, 16, 16)), rows, off, on), {})
        opts.shift = 2
        for invalid in [(1, 10, 50, 8), (10, 10, 0, 10), (20, 12, 10), (90, 200, 20, 44)]:
            with self.assertRaises(ValueError):
                onset.area(opts, invalid)

    def test_cue_pair_order_and_timing_uniqueness(self):
        def span(a, b):
            return onset.interval(dict(rows=a), dict(rows=b), "ntsc")
        self.assertEqual(span([10, 11], [9, 10])["status"], "unresolved")
        self.assertEqual(span([], [20])["pairs"], 0)
        self.assertEqual(span([10, 11], [11, 12]), dict(status="ambiguous", pairs=3, range=[1, 2]))
        only = span([2, 100], [99])
        self.assertEqual((only["status"], only["frames"], only["elapsed"]), ("unique", 97, "0:01.614"))
        first = dict(video_frame=1, movie_frame=2, rows=[2])
        last = dict(video_frame=98, movie_frame=99, rows=[99])
        audit = onset.result(first, last, 8, "ntsc")
        report = dict(cue_audit=audit, movie_frames=100, region="ntsc")
        audit["interval"]["frames"] = 0
        self.assertEqual(onset.recorded(report, first, last)["interval"]["frames"], 97)
        self.assertIsNone(onset.recorded(report, first, dict(last, video_frame=99)))
        audit["end"]["rows"] = [100]
        with self.assertRaises(ValueError):
            onset.recorded(report, first, last)

    def test_clock_bounds_match_every_ordered_assignment_in_short_sequences(self):
        rng = random.Random(8713)
        for _ in range(300):
            data = [sorted(rng.sample(range(6), rng.randrange(1, 5))) for _ in range(5)]
            paths = [p for p in itertools.product(*data) if list(p) == sorted(p)]
            if not paths:
                with self.assertRaises(ValueError):
                    clock_audit.feasible(data)
                continue
            expected = [sorted(set(column)) for column in zip(*paths)]
            self.assertEqual(clock_audit.feasible(data), expected)
            pictures = [dict(movie_frame=row, video_frame=i+300) for i, row in enumerate(paths[0])]
            audit = dict(radius=5, pictures=5,
                         alternatives=[[i+300, rows] for i, rows in enumerate(expected) if len(rows) > 1])
            for i, j in ((0, 3), (1, 2), (1, 4), (2, 4)):
                info = clock_audit.timing(audit, pictures, i, j)
                gaps = [p[j]-p[i] for p in paths]
                self.assertEqual(info["mapped_range"], [min(gaps), max(gaps)])
                repeated = [sum(p[k - 1] == p[k] for k in range(i + 1, j + 1)) for p in paths]
                skipped = [g - (j - i) + r for g, r in zip(gaps, repeated)]
                self.assertEqual(info["minimum"], dict(repeated=min(repeated), unsampled=min(skipped)))
                if not i or any(p[i-1] == p[i] or p[j-1] == p[j] for p in paths):
                    self.assertIsNone(info["frame_range"])
                else:
                    lo = min(p[j-1]+1-p[i] for p in paths)
                    hi = max(p[j]-p[i-1]-1 for p in paths)
                    self.assertEqual(info["frame_range"], [lo, hi])
        self.assertEqual(clock_audit.gap([[0, 1], [0, 2], [1, 2]]), [1, 2])

    def test_every_counter_reading_can_fit_separately_but_fail_together(self):
        audit = dict(alternatives=[[12, [2, 3]], [13, [2, 4]], [14, [3, 4]]])
        pictures = [dict(video_frame=12+i, movie_frame=row) for i, row in enumerate([2, 2, 3])]
        for readings, accepted, together in (({12: 13, 14: 13}, 2, False),
                                              ({12: 13, 14: 14}, 2, True),
                                              ({12: 12, 13: 13, 14: 14}, 2, False)):
            result = clock_audit.check_counter(audit, pictures, readings, 10)
            self.assertEqual(result, dict(included=accepted, jointly_possible=together))

    def test_compare_published_movies_even_with_different_boot_and_frame_clocks(self):
        directory = Path(SENTAR) / "examples"
        first = inputs.read(directory / "kryisu-reconstruction.rnm")
        second = inputs.read(directory / "kryisu-hidden.rnm")
        result = inputs.compare(first, second, 1)
        self.assertEqual((result["first"], result["last"], result["pictures"]), (664, 19517, 18854))
        self.assertEqual(result["equal"], 9995)
        self.assertEqual(result["offsets"], [dict(rows=-1, count=140), dict(rows=0, count=18695),
                                            dict(rows=1, count=19)])
        self.assertIsNone(result["same_raw_chain"])
        edge = result["buttons"]["A"]["press"]
        self.assertEqual(edge["exact"], 195)
        self.assertEqual(set(edge["reference"]) - set(edge["other"]), {1218, 7610})
        self.assertEqual(set(edge["other"]) - set(edge["reference"]), {4006})
        self.assertEqual(result["buttons"]["A"]["release"]["exact"], 146)
        self.assertEqual(chart(result, "A"), (directory / "kryisu-run.svg").read_text())
        self.assertEqual(inputs.compare(second, first, 2)["equal"], 18854)
        with self.assertRaises(ValueError):
            inputs.read(directory / "kryisu-hidden.rnm", directory / "kryisu-reconstruction.json")

    def test_compare_sampled_controller_edges_in_a_short_overlap(self):
        info = dict(video_sha256="a", movie_sha256="b", rom_sha256="c", region="ntsc",
                    replay_chain_sha256="d", start_frame=8, movie_frames=12)
        first = dict(info, changes=[[5, 8], [7, 9], [8, 11]], picture_count=4), [0, 256, 1, 0]
        second = dict(info, changes=[[6, 8]], picture_count=4), [0, 256, 0, 0]
        result = inputs.compare(first, second, 2)
        self.assertTrue(result["same_raw_chain"])
        self.assertEqual(result["pictures"], 3)
        self.assertEqual(result["equal"], 2)
        self.assertEqual(result["buttons"]["A"]["press"], dict(reference=[], other=[7], exact=0))
        self.assertEqual(result["buttons"]["A"]["release"]["exact"], 1)
        self.assertEqual(sum(v["equal"] for v in result["intervals"]), 2)
        with self.assertRaisesRegex(ValueError, "same video"):
            inputs.compare(first, (dict(second[0], video_sha256="z"), second[1]), 1)
        with self.assertRaisesRegex(ValueError, "overlapping"):
            inputs.compare(first, (dict(second[0], changes=[[9, 8]]), second[1]), 1)

    def test_all_subsets_of_disjoint_hold_edits_rejoin_the_original_state(self):
        class Machine:
            def save(self):
                return self.t, self.last

            def restore(self, state):
                self.t, self.last = state

            def play(self, pad):
                shown = self.t // 16 % 2
                self.t += 1
                self.last = pad
                return bytes([pad * shown])

        opts = defaults()
        opts.pads, opts.players, opts.trim_holds, opts.rest_pads = [0, 1], 1, 16, [0]
        source = [1] * 104
        machine = Machine()
        machine.restore((0, 0))
        original = [machine.play(p) for p in source]
        chain = b""
        for image in original:
            chain = extend(chain, image)
        solution = SimpleNamespace(pads=source.copy(), state=machine.save(), chain=chain)
        result = Holds(machine, solution, opts).run((0, 0), solution, 0)
        blocks = result["independent_blocks"]
        self.assertEqual([b["rejoined_before"] for b in blocks], [24, 56, 88])
        self.assertEqual(result["minimum_histories"], "2^3")
        self.assertEqual(result["changed"], 56)
        histories = set()
        for selected in itertools.product((True, False), repeat=len(blocks)):
            pads = source.copy()
            for change, block in zip(selected, blocks):
                if change:
                    i, j = block["first"], block["last"] + 1
                    pads[i:j] = [0] * (j-i)
            machine.restore((0, 0))
            self.assertEqual([machine.play(p) for p in pads], original)
            self.assertEqual(machine.save(), (104, 1))
            histories.add(tuple(pads))
        self.assertEqual(len(histories), 8)

    def test_hold_edits_require_state_equality_or_a_complete_tail(self):
        class Machine:
            def save(self):
                return self.t, self.count

            def restore(self, state):
                self.t, self.count = state

            def play(self, pad):
                if not pad & 256:
                    raise AssertionError("the second controller changed")
                self.count += pad & 1
                self.t += 1
                return bytes([int(self.t == 32 and self.count < 32)])

        opts = defaults()
        opts.pads, opts.players = [256, 257], 2
        opts.trim_holds, opts.rest_pads = 16, [0]
        source = [257] * 48
        chain = b""
        for _ in source:
            chain = extend(chain, b"\0")
        for budget in (2, 200):
            opts.max_trials = budget
            solution = SimpleNamespace(pads=source.copy(), state=(48, 48), chain=chain)
            hold = Holds(Machine(), solution, opts)
            info = hold.run((0, 0), solution, 20)
            self.assertEqual(info["limited"], budget == 2)
            self.assertEqual(solution.pads[:32], source[:32])
            if budget == 2:
                self.assertEqual(solution.pads, source)
                self.assertEqual(info["trial_steps"], 2)
            else:
                self.assertEqual(solution.pads[32:], [256] * 16)
                self.assertEqual(solution.state, (48, 32))
                self.assertEqual((info["edits"][0]["first"], info["edits"][0]["last"]), (52, 67))

    def test_extension_moves_before_an_unseen_row_and_includes_repeats(self):
        positions = [19, 19, 20, 21, 21, 24, 25]
        info = seam(dict(pictures=[dict(video_frame=i, movie_frame=r)
                                   for i, r in enumerate(positions, 41)]), 26, 4)
        self.assertEqual(info, dict(start=21, overlap=5, video_frame=44, previous_pictures=4))
        self.assertEqual(controls([".......A", "R......."]), ([1, 128], [0]))
        self.assertEqual(controls([".......A/......B.", ".......A/.......A",
                                   "R......./......B.", "R......./.......A"]), ([1, 128], [2, 1]))
        with self.assertRaises(ValueError):
            controls([".......A/......B.", "R......./.......A"])

    def test_mario_defaults_leave_user_choices_and_checked_movies_intact(self):
        def parse(name, *flags):
            parser = arguments()
            options = preset.parse(parser, ["game", "video", "-o", "test.rnm", "--preset", name, *flags])
            validate(parser, options)
            return options

        stream = parse("smb")
        self.assertEqual((stream.crop, stream.overscan, stream.fps, stream.fit_menu), ("sync", 8, 0, 60))
        self.assertEqual(sum(n for _, n in stream.boot), 195)
        self.assertIn(130, stream.pads)
        self.assertEqual(stream.ignore, [(0, 0, 256, 64)])
        explicit = parse("smb", "--fps", "timestamps", "--overscan", "0", "--ignore", "2,3,4,5",
                         "--crop", "11,2,360,240", "--sync", "3400", "--track", "14", "--rescue", "0")
        self.assertEqual(explicit.ignore, [(2, 3, 4, 5)])
        self.assertEqual((explicit.crop, explicit.overscan), ((11, 2, 360, 240), 0))
        self.assertEqual((explicit.track, explicit.rescue, explicit.fps, explicit.sync), (14, 0, None, 3400))
        combo = parse("smb-combo", "--raw")
        self.assertEqual(sum(n for _, n in combo.boot), 602)
        self.assertEqual((combo.scale_filter, combo.ignore), ("area", [(0, 216, 48, 24)]))
        live = parse("smb-combo-stream")
        self.assertEqual((live.crop, live.boot, live.ignore), ("sync", combo.boot, stream.ignore))
        self.assertEqual((live.fit_menu, live.menu_cues, live.sync), (60, True, 1800))
        self.assertEqual((live.max_trials, combo.max_trials, stream.max_trials), (750000, 390000, 390000))
        self.assertEqual(parse("smb-combo-stream", "--max-trials", "16000").max_trials, 16000)
        self.assertFalse(parse("smb-combo-stream", "--skip", "14").menu_cues)
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            parse("smb", "--menu-cues", "--skip", "100")
        for mode in (("--prefix", "prior.rnm", "--resume", "30"), ("--candidate", "guess.rnm")):
            ready = parse("smb", *mode)
            self.assertIsNone(ready.boot)
            self.assertIsNone(ready.sync)
            self.assertIsNone(ready.fit_menu)
        self.assertIsNone(ready.track)
        self.assertEqual(ready.jitter, 0)
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            parse("smb", "--candidate", "guess.rnm", "--trim-holds", "20", "--refine", "1")

    def test_presentation_windows_stay_independent_of_movie_and_search_clocks(self):
        pts = [15.0, 15.025, 15.041, 15.072]
        timing = presentation(301, 303, pts, 300)
        self.assertEqual(timing["start_window"], [15.0, 15.025])
        self.assertEqual(timing["end_window"], [15.041, 15.072])
        self.assertEqual((timing["seconds"], timing["range_seconds"]), (.047, [.016, .072]))
        self.assertIsNone(presentation(0, 3, pts, 0)["range_seconds"])
        self.assertIsNone(presentation(1, 3, [1, 1, 2, 3], 0)["range_seconds"])
        for broken in ([], [1, 2, 3], [1, 4, 3, 5], [0, math.nan, 1, 2]):
            with self.assertRaises(ValueError):
                presentation(1, 3, broken, 0)

    def test_compact_check_keeps_skips_repeats_and_rejects_untrusted_options(self):
        record = dict(tool="sentar", format="check-v1", start_frame=40, movie_frames=48,
                      picture_count=6, changes=[[59, 41], [61, 42], [63, 46]],
                      settings={}, offsets=None, marks=[60, 64], region="ntsc",
                      measurements_sha256="a" * 64, capture_sha256=None)
        record.update({name: "1" * 64 for name in records.BINDINGS})
        self.assertEqual(list(records.positions(records.validate(record))),
                         [(59, 41), (60, 42), (61, 42), (62, 43), (63, 46), (64, 47)])
        result = interval(record, 60, 63)
        self.assertEqual(result["sampling"], dict(repeated=1, unsampled=2, net=1))
        self.assertEqual(interval(record, 61, 62)["sampling"], dict(repeated=0, unsampled=0, net=0))
        self.assertEqual(interval(record, 63, 64)["sampling"], dict(repeated=0, unsampled=0, net=0))
        self.assertEqual(result["frame_range"], [2, 4])
        self.assertEqual(result["movie_frames"], 4)
        self.assertIsNone(result["video_seconds"])
        for invalid in ([], [[-1, 42]], [[59, 42], [61, 41]], [[59, 42], [59, 43]],
                        [[59, 43]], [[59, 41], [65, 47]], [[59, True]]):
            with self.assertRaises(ValueError):
                records.validate(dict(record, changes=invalid))
        for invalid in (dict(ratnes="test"), dict(crop=[0, 0, "42", 11]), dict(fps=1e-322),
                        dict(fps=-2), dict(metric="invalid"), dict(track=2, exhaustive=0)):
            with self.assertRaises(ValueError):
                verify.parameters(None, SimpleNamespace(video="test"), dict(record, settings=invalid))

    def test_balanced_clock_matches_enumeration_including_gaps_and_ties(self):
        rng = random.Random(771)
        for _ in range(180):
            n = rng.randrange(3, 8)
            nominal = sorted(rng.choices(range(n + 2), k=n))
            rows = [0] + sorted(rng.choices(range(n), k=n-2)) + [n-1]
            schedule = [(row, i) for i, row in enumerate(rows)]
            domains = [[0]]
            for i in range(1, n-1):
                domains.append(sorted(rng.sample(range(n), rng.randrange(1, 4))))
            domains.append([n-1])

            def cost(path):
                change = [a - b for a, b in zip(path, nominal)]
                slips = sum(abs(a-b) for a, b in zip(change, change[1:]))
                return slips, sum(abs(a-b) for a, b in zip(path, rows)), list(path)

            candidates = [cost(p) for p in itertools.product(*domains) if list(p) == sorted(p)]
            expected = min(candidates) if candidates else None
            best = expected[2] if expected and expected[0] <= cost(rows)[0] else None
            self.assertEqual(late_clock.placements(schedule, domains, nominal), best)

    def test_joint_repair_moves_a_pair_of_slips_and_two_earlier_releases(self):
        correct = [130] * 6 + [2] * 3 + [66, 66, 130, 67, 2] + [130] * 32
        guide = [130] * 4 + [2] * 5 + [66, 66, 130, 67, 3] + [131] * 31
        wanted = list(range(46))
        wanted[36], wanted[38] = 35, 39

        class Machine:
            state = b""

            def save(self):
                return self.state

            def restore(self, state):
                self.state = state

            def play(self, pad):
                i = len(self.state)
                self.state += bytes([pad])
                if self.state != bytes(correct[:i+1]):
                    return bytes([255 if i == 45 else wanted[i]])
                return bytes([35 if i == 36 else i])

        class Match:
            def measure(self, indices, raw):
                return 0 if all(wanted[i] == raw[0] for i in indices) else None

            def compare(self, step, raw):
                return self.measure(self.groups[step], raw)

        for budget in (15, 3000):
            opts = defaults()
            opts.pads, opts.previous_pad, opts.jitter = [130, 131, 2, 3, 66, 67], 0, 1
            opts.max_trials, opts.rewind = budget, 48
            match = Match()
            match.groups = [[i] for i in range(46)]
            track = Track(Machine(), match, opts)
            match.groups[35:37] = [[35, 36], []]
            late_clock.update(track, None, 0)
            original = match.groups[:]
            track.checkpoints[0] = b"", b""
            for pad in guide:
                track.accept(pad, track.machine.play(pad))
            if budget == 15:
                self.assertFalse(late_clock.balance(track, 45))
                self.assertEqual((track.pads, match.groups), (guide, original))
                self.assertEqual(track.failure, "trial_limit")
            else:
                self.assertTrue(late_clock.balance(track, 45))
                self.assertEqual(track.pads, correct)
                self.assertEqual(match.groups[35:40], [[35], [36], [37], [], [38, 39]])
                self.assertEqual((track.slips, track.drift_steps), (2, 0))
                self.assertEqual([i for g in match.groups for i in g], list(range(46)))

    def test_clock_burst_can_really_be_a_missed_hold(self):
        class Machine:
            state = b""

            def save(self):
                return self.state

            def restore(self, state):
                self.state = state

            def play(self, pad):
                j = len(self.state)
                self.state += bytes([pad])
                if j < 6:
                    return bytes([j])
                if self.state[:3] == bytes([0, 0, 1]):
                    return bytes([j if j != 7 else 6])
                return bytes([j - 1 if j <= 9 else 99])

        class Match:
            def compare(self, step, video):
                return 0 if all(video[0] == (i if i != 7 else 6) for i in self.groups[step]) else None

        for budget in (11, 300):
            opts = defaults()
            opts.pads, opts.previous_pad, opts.jitter, opts.max_trials = [0, 1], 0, 4, budget
            match = Match()
            match.groups = [[i] for i in range(12)]
            track = Track(Machine(), match, opts)
            match.groups[6:9] = [[], [6, 7], [], [8]]
            track.stats["clock_edits"] = [dict(video_frame=k, shift=d, step=s, drift=u) for k, d, s, u in
                                          [(6, 1, 6, 1), (7, -1, 7, 0), (8, 1, 8, 1)]]
            track.n, track.drift_steps, track.slips = 13, 1, 3
            track.checkpoints[0] = b"", b""
            for i in range(10):
                track.accept(0, track.try_step(i, 0))
            if budget == 11:
                self.assertFalse(retry_burst(track, 10))
                self.assertEqual((track.n, track.drift_steps, track.slips), (13, 1, 3))
                self.assertEqual(match.groups[6:10], [[], [6, 7], [], [8]])
                self.assertEqual(track.failure, "trial_limit")
            else:
                self.assertTrue(retry_burst(track, 10))
                self.assertEqual(track.pads, [0, 0] + [1] * 8)
                self.assertEqual(track.stats["withdrawn_edits"], 3)
                self.assertEqual(match.groups, [[i] for i in range(12)])
                self.assertEqual((track.n, track.drift_steps, track.slips), (12, 0, 0))

    def test_simplifications_keep_buttons_and_the_other_port_intact(self):
        opts = defaults()
        opts.pads = [(1 << 8) | p for p in (2, 3, 66, 67, 130, 131)]
        opts.previous_pad = 130 | (1 << 8)
        track = Track(None, SimpleNamespace(groups=[]), opts)
        track.checkpoints[4] = (b"", b"")
        noisy = [130] * 16 + [66] * 9 + [2, 66, 66] + [3] * 9 + [131, 67] + [3] * 7 + [131] * 6 + [66] * 3
        track.pads = [p | 256 for p in noisy]
        goal = [130] * 12 + [2] * 5 + [66] * 11 + [3] * 18 + [131] * 6 + [130] * 4
        original = track.pads + [track.held()]
        found = False
        for start, trial in simplified(track, len(track.pads)):
            self.assertGreaterEqual(start, 4)
            combined_path = track.pads[:start] + trial
            self.assertEqual(len(combined_path), len(original))
            self.assertTrue(all((a ^ b) & ~192 == 0 for a, b in zip(original, combined_path)))
            self.assertTrue(set(trial) <= set(opts.pads))
            if combined_path == [p | 256 for p in goal]:
                found = True
        self.assertTrue(found)

    def test_interacting_coasts_move_both_earlier_edges_on_one_axis(self):
        opts = defaults()
        opts.pads = [p | 512 for p in (1, 65, 129, 3, 67, 131)]
        opts.previous_pad = 0
        track = Track(None, SimpleNamespace(groups=[]), opts)
        track.checkpoints[2] = (b"", b"")
        before = [65] * 7 + [1] * 5 + [129] * 9 + [131] * 11 + [3] * 3 + [67] * 5 + [3] + [67] * 7
        expected = [65] * 7 + [1] * 3 + [129] * 11 + [131] * 7 + [3] * 7 + [67] * 14
        track.pads = [p | 512 for p in before]
        found = False
        for i, moves in pauses(track, len(before)):
            self.assertGreaterEqual(i, 2)
            revised = track.pads[:i] + moves
            self.assertEqual(len(revised), len(before) + 1)
            self.assertTrue(set(moves) <= track.allowed)
            self.assertTrue(all((x ^ y) & ~192 == 0 for x, y in zip(revised, track.pads)))
            if revised == [p | 512 for p in expected]:
                found = True
        self.assertTrue(found)

    def test_sparse_rewind_rechecks_intervening_pictures_and_rebuilds_the_chain(self):
        class Machine:
            state = (0, None, 0)

            def restore(self, state):
                self.state = state

            def save(self):
                return self.state

            def play(self, pad):
                i, release, last = self.state
                if release is None and not pad & 128:
                    release = i
                self.state = i + 1, release, pad
                if i == 201:
                    return bytes([release or 0, last, pad])
                # A shift of -1 passes the final picture but fails earlier.
                return bytes([i, int(i == 157 and release == 70), pad & 3])

        opts = defaults()
        opts.previous_pad, opts.pads, opts.lookback = 130, [130, 131, 2, 3, 66], 160
        opts.rewind, opts.max_states = 16, 20
        opts.seed = [130 + (i % 3 == 1) - 128 * (71 <= i < 80) for i in range(200)] + [130]
        pictures = [bytes([i, 0, pad & 3]) for i, pad in enumerate(opts.seed)]

        def compare(i, raw):
            if i == 201:
                return 0 if raw[0] in (69, 70) and raw[1:] == b"BB" else None
            return 0 if raw == pictures[i] else None

        matcher = SimpleNamespace(groups=[[i] for i in range(202)], compare=compare)
        track = Track(Machine(), matcher, opts)
        self.assertTrue(track.run())
        self.assertEqual(track.pads[69:80], [pad ^ (128 if i in (69, 70, 78, 79) else 0)
                                            for i, pad in enumerate(opts.seed[69:80], 69)])
        self.assertEqual(track.pads[-2:], [66, 66])
        self.assertEqual(track.stats["history_repairs"], 1)
        self.assertEqual(track.stats["history_attempts"], 3)
        self.assertLessEqual(track.stats["peak_states"], opts.max_states)
        chain = b""
        machine = Machine()
        for i, pad in enumerate(track.pads):
            if i in track.history or i in track.checkpoints:
                self.assertEqual(track.history.get(i, track.checkpoints.get(i)), (machine.save(), chain))
            chain = extend(chain, machine.play(pad))
        self.assertEqual(track.checkpoints[202], (machine.save(), chain))

    def test_sparse_turn_reopens_a_tap_and_a_release_since_the_last_jump(self):
        class Machine:
            state = 0, False, False

            def restore(self, state):
                self.state = state

            def save(self):
                return self.state

            def play(self, pad):
                i, tap, coast = self.state
                self.state = i + 1, (pad == 67 if i == 67 else tap), (pad == 2 if i == 77 else coast)
                return bytes([pad & 3, int(i == 169 and tap and coast)])

        opts = defaults()
        opts.previous_pad, opts.pads = 130, [130, 131, 2, 3, 66, 67]
        opts.lookback, opts.rewind, opts.max_states = 112, 16, 20
        opts.seed = [130 + (i % 3 == 1) for i in range(78)] + [66] * 91
        expected = opts.seed + [66]
        expected[67], expected[77] = 67, 2
        pictures = [bytes([pad & 3, int(i == 169)]) for i, pad in enumerate(expected)]
        matcher = SimpleNamespace(groups=[[i] for i in range(170)],
                                  compare=lambda i, x: 0 if x == pictures[i] else None)
        track = Track(Machine(), matcher, opts)
        self.assertTrue(track.run())
        self.assertEqual(track.pads, expected)
        self.assertEqual(track.stats["history_repairs"], 1)
        self.assertLessEqual(track.stats["peak_states"], opts.max_states)
        self.assertEqual(track.replaced_from, 67)

    def test_sparse_turn_requires_room_for_both_edits_and_allowed_controls(self):
        path = [0x8003] * 20 + [0x4003] * 80
        track = SimpleNamespace(pads=path, options=SimpleNamespace(lookback=83),
                                history={0: ()}, checkpoints={60: ()}, allowed={0x8003, 0x4003})
        self.assertEqual(list(history.approaches(track, 100)), [])
        track.allowed.add(3)
        self.assertEqual(list(history.approaches(track, 100)),
                         [(17, [0x4003, 0x8003, 3], 0x4000, 0xc000), (17, [3, 0x8003, 3], 0x4000, 0xc000)])
        self.assertEqual(list(history.approaches(track, 100, True)),
                         [(17, [0x4003, 0x8003, 0x8003, 3], 0x4000, 0xc000),
                          (17, [3, 0x8003, 0x8003, 3], 0x4000, 0xc000)])
        track.options.lookback = 82
        self.assertEqual(list(history.approaches(track, 100)), [])
        track.options.lookback = 120
        path[21] = 3
        self.assertEqual(list(history.approaches(track, 100)), [])

    def test_sparse_turn_scores_later_motion_before_committing_the_first_repair(self):
        class Machine:
            state = (0, 0, False)

            def restore(self, state):
                self.state = state

            def save(self):
                return self.state

            def play(self, pad):
                i, tap, coast = self.state
                if i < 80 and pad == 66:
                    tap = i
                if i == 79:
                    coast = pad == 2
                self.state = i + 1, tap, coast
                return bytes([int(i == 169 and tap in (69, 77) and coast), int(i == 185 and tap == 69)])

        opts = defaults()
        opts.previous_pad, opts.pads = 130, [130, 2, 66]
        opts.lookback, opts.rewind, opts.max_states = 120, 16, 20
        opts.seed = [130] * 80 + [66] * 89
        target = [bytes([int(i == 169), int(i == 185)]) for i in range(190)]
        matcher = SimpleNamespace(groups=[[i] for i in range(190)],
                                  compare=lambda i, x: 0 if x == target[i] else None)
        track = Track(Machine(), matcher, opts)
        self.assertTrue(track.run())
        self.assertEqual(track.pads[69:81], [66] + [130] * 9 + [2, 66])
        self.assertEqual(track.stats["history_repairs"], 1)

    def test_sparse_boundaries_budget_and_second_port(self):
        opts = defaults()
        opts.pads, opts.previous_pad = [0x2001, 0x2002, 1, 2], 0
        opts.lookback, opts.rewind, opts.max_states, opts.max_trials = 600, 16, 19, 1
        machine = SimpleNamespace(save=lambda: b"state", restore=lambda state: None, play=lambda pad: b"")
        track = Track(machine, SimpleNamespace(groups=[[]] * 601, compare=lambda i, x: 0), opts)
        track.checkpoints[0] = (b"state", b"")
        for i in range(600):
            track.accept((0 if 475 <= i < 479 else 0x2000) | (i % 2 + 1), b"")
        self.assertEqual(list(track.history), [448, 512, 576])
        self.assertEqual(track.retained(), opts.max_states - 1)
        opts.lookback = 124
        self.assertEqual(list(history.gaps(track, 600)), [])
        opts.lookback = 126
        gap, = history.gaps(track, 600)
        self.assertEqual(gap[:4], (475, 479, 0x2000, 0x3000))
        edits = list(history.shifts(track, *gap))
        self.assertEqual([i for i, _ in edits], [474, 475, 475, 475, 475])
        for i, pads in edits:
            self.assertEqual([v & 255 for v in pads], [p & 255 for p in track.pads[i:i+len(pads)]])
        before = track.pads[:], track.history.copy(), track.checkpoints.copy()
        self.assertFalse(history.retry(track, 600))
        self.assertEqual(track.failure, "trial_limit")
        self.assertEqual((track.pads, track.history, track.checkpoints), before)

    def test_sparse_release_before_a_group_of_recent_turns(self):
        pads = [130] * 16 + [2] * 5 + [130] * 350 + [2, 2, 66, 130, 67, 2] + [130] * 81
        track = SimpleNamespace(pads=pads, history={0: ()}, checkpoints={300: ()},
                                options=SimpleNamespace(lookback=512))
        self.assertEqual(list(history.gaps(track, len(pads))), [(16, 21, 128, 192, 0)])
        track.pads += [130] * 64
        self.assertEqual(list(history.gaps(track, len(track.pads))), [])

    def test_matching_images_do_not_license_skipping_different_states_or_clocks(self):
        class Machine:
            state = b""

            def restore(self, state):
                self.state = state

            def save(self):
                return self.state

            def play(self, pad):
                self.state = bytes([pad])
                return b"indistinguishable"

        opts = defaults()
        opts.pads, opts.previous_pad, opts.rescue, opts.rewind = [0, 1], 0, 2, 32
        matcher = SimpleNamespace(groups=[[i] for i in range(26)], compare=lambda i, x: 0)
        track = Track(Machine(), matcher, opts)
        track.checkpoints[0] = (b"", b"")
        for _ in range(24):
            track.accept(0, track.draw(0))
        pads = [1] + [0] * 23 + [1]
        self.assertEqual(track.evaluate(0, pads, 25, 12, [], 24), 25)
        self.assertEqual(track.stats["rejoined_steps"], 22)
        self.assertEqual(track.machine.state, b"\1")
        matcher.compare = lambda i, x: None if i == 7 else 0
        self.assertEqual(track.evaluate(0, pads, 25, 12, [], 7), 7)
        self.assertEqual(track.stats["rejoined_steps"], 22)

    def test_two_visible_title_cuts_break_a_pilot_tie_without_changing_visual_scores(self):
        # Reference cuts are 18 and 30 rows before the level appears.
        # Video cuts are 16 and 36 rows before it. This favors a later
        # Start with a shorter wait, even though the level arrives later.
        pads = [0] * 20 + [8] + [0] * 23
        ref = [0] * 10 + [50] * 12 + [0] * 18 + [60] * 4
        footage = [0] * 21 + [50] * 20 + [0] * 16 + [60] * 4
        pattern = (ref.__getitem__, lambda a, b: abs(a - b), 1, 40, 60)
        cues = menu_cues.find(pads, 10, 57, pattern, footage.__getitem__, range(len(footage)), 400)
        cursor = pads.copy()
        cursor[12] = cursor[15] = menu_cues.SELECT
        toggled = menu_cues.find(cursor, 10, 57, pattern, footage.__getitem__, range(len(footage)), 400)
        self.assertEqual(cues, toggled)
        self.assertEqual(menu_cues.pulse(cursor)[0], 16)
        self.assertEqual([c["video_frame"] for c in cues], [421, 441])
        self.assertEqual([c["delta"] for c in cues], [6, -2])
        trials = [dict(press=20, start_frame=44, loss=7), dict(press=28, start_frame=50, loss=7),
                  dict(press=26, start_frame=50, loss=7)]
        winner = menu_cues.choose(trials, cues, 20, 44)
        self.assertEqual(winner["press"], 28)
        self.assertEqual(winner["cue_errors"], {"before": 0, "after": 0})
        self.assertEqual(menu_cues.choose(trials, [], 20, 44)["press"], 20)
        trials[0]["loss"] -= 1
        self.assertEqual(menu_cues.choose(trials, cues, 20, 44)["press"], 20)

    def test_menu_cuts_ignore_flicker_weak_steps_and_missing_or_repeated_transitions(self):
        ref = [0] * 6 + [50] * 5 + [49] * 12
        pattern = (ref.__getitem__, lambda a, b: abs(a - b), 1, 20, 60)
        pads = [0] * 10 + [8] + [0] * 12
        frames = [0] * 5 + [50, 0, 50] + [50] * 15
        cues = menu_cues.find(pads, 5, 20, pattern, frames.__getitem__, range(23), 0)
        self.assertEqual([c["status"] for c in cues], ["ambiguous", "no_cut"])
        frames = [0] * 23
        cues = menu_cues.find(pads, 5, 20, pattern, frames.__getitem__, range(23), 0)
        self.assertEqual(cues[0]["status"], "missing")
        self.assertEqual(menu_cues.residuals(cues, dict(start_frame=25, press=11), 10, 23), {})

    def test_menu_press_relocates_transition_and_reports_other_equivalent_waits(self):
        class Machine:
            cold = (0, None)

            def save(self):
                return self.state

            def restore(self, state):
                self.state = state

            def step_n(self, count, pad, other):
                t, last = self.state
                self.state = t + count, t if pad == 8 else last

            def play(self, pad):
                t, last = self.state
                self.step_n(1, pad, 0)
                # The same visible transition follows the menu. Actual
                # gameplay then depends on the phase of the earlier press.
                if pad:
                    return bytes([last % 4])
                return bytes([232 if t - last >= 6 else 0])

        opts = defaults()
        opts.fit_menu = 4
        view = View(opts)
        renderer = SimpleNamespace(rgb=lambda video: video * RGB_SIZE)
        matcher = SimpleNamespace(renderer=renderer, view=view, compare=lambda i, p: p[0])
        menu = Menu(Machine(), matcher, opts)
        opening = [0] * 9 + [8] * 2 + [0] * 10
        selected, result = menu.run(opening, [2, 2], None)
        self.assertEqual(result["tied_presses"], [8, 12])
        self.assertEqual(result["press"], 8)
        self.assertEqual(result["anchor"], 14)
        self.assertEqual(result["start_frame"], 20)
        self.assertEqual([r["press"] for r in result["attempts"] if r["same_raw"]], [8, 12])
        self.assertEqual(selected, [0] * 8 + [8] * 2 + [0] * 10)
        self.assertEqual(pulse([1, 0, 0, 8, 0, 0]), (1, 3, 4))
        for pads in ([], [0, 8, 1, 0, 0], [0, 8, 0], [8, 2]):
            with self.assertRaisesRegex(ValueError, "Start alone"):
                pulse(pads)
        self.check_start_alternatives(Machine(), matcher, opts, selected)
        opts.max_trials = 4
        with self.assertRaisesRegex(ValueError, "max-trials"):
            Menu(Machine(), matcher, opts).run(opening, [2, 2], None)

    def check_start_alternatives(self, machine, matcher, opts, selected):
        opts.audit_menu, opts.skip = 4, 100
        opts.review = Path("unused.html")
        matcher.groups = [[0], [1, 2]]
        matcher.compare = lambda i, video: 0 if i == 0 or video == b"\0" else None
        matcher.measure = lambda group, video: None if 2 in group and video != b"\0" else 0
        matcher.menu_misses = {}
        winner = SimpleNamespace(pads=[2, 2], chain=extend(extend(b"", b"\0"), b"\0"))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "opening.rnm")
            append_inputs(path, 0, selected)
            before = path.read_bytes()
            report = dict(start_frame=len(selected))
            answer = audit_menu(machine, matcher, opts, path, winner, report)
            self.assertEqual(answer["status"], "complete")
            self.assertEqual(answer["fits"], [4, 12])
            self.assertEqual(answer["review_pictures"], [102])
            self.assertEqual(matcher.menu_misses[2], (7, 20, b"\x03"))
            self.assertEqual((answer["tested"], answer["unresolved"]), (8, 0))
            for item in answer["attempts"]:
                if item["press"] in answer["fits"]:
                    self.assertTrue(item["same_raw"])
                else:
                    self.assertEqual(item["video_frames"], [101, 102])
            opts.max_trials = 2
            short = audit_menu(machine, matcher, opts, path, winner, report)
            self.assertEqual(short["status"], "trial_limit")
            self.assertEqual((short["tested"], short["unresolved"]), (0, 8))
            self.assertEqual(short["review_pictures"], [])
            self.assertEqual(path.read_bytes(), before)

    def test_shifting_an_early_turn_can_also_require_a_later_release(self):
        opts = defaults()
        opts.pads, opts.previous_pad = [2, 3, 66, 130, 131], 130
        track = Track(None, SimpleNamespace(groups=[]), opts)
        track.pads = [130] * 16 + [66] * 3 + [3] * 3 + [131] * 10
        track.checkpoints[13] = (b"", b"")
        possible = list(two_edges(track, 32))
        self.assertIn((21, [131] * 8 + [130] * 4), possible)
        self.assertIn((21, [131] * 9 + [130] * 3), possible)
        for index, presses in possible:
            self.assertGreaterEqual(index, 13)
            self.assertEqual(index + len(presses), 33)
            self.assertTrue(set(presses) <= set(opts.pads))

    def test_a_short_jump_and_an_old_direction_change_first_show_up_together(self):
        for shift in (0, 8):
            other = 1 << (8 - shift)
            def joint(pad):
                return (pad << shift) | other

            opts = defaults()
            opts.pads = [joint(v) for v in (2, 3, 66, 67, 130, 131)]
            opts.previous_pad = joint(130)
            track = Track(None, SimpleNamespace(groups=[]), opts)
            path = [131] * 12 + [67, 66, 67] + [131] * 24 + [130] * 73 + [131] * 4
            track.pads = [joint(v) for v in path]
            track.checkpoints[7] = (b"", b"")
            desired = path[:14] + [3] + path[15:113] + [130] * 4
            trials = list(turn_and_release(track, len(path)))
            self.assertIn((14, [joint(v) for v in desired[14:]]), trials)
            for i, pads in trials:
                self.assertGreaterEqual(i, 7)
                self.assertEqual(i + len(pads), len(path) + 1)
                self.assertTrue(set(pads) <= track.allowed)
            track.checkpoints.clear()
            track.checkpoints[15] = (b"", b"")
            self.assertEqual(list(turn_and_release(track, len(path))), [])

    def test_invisible_retap_stays_within_the_same_hold_and_pad_alphabet(self):
        opts = defaults()
        held = 131 + (67 << 8)
        opts.pads = [held, held ^ 1, held ^ 512]
        opts.previous_pad = held
        track = Track(None, SimpleNamespace(groups=[]), opts)
        track.checkpoints[12] = (b"", b"")
        track.pads = [held] * 13 + [held ^ 1] + [held] * 100
        moves = list(retap(track, 114))
        self.assertIn((56, [held ^ 1] + [held] * 58), moves)
        self.assertIn((78, [held ^ 512] + [held] * 36), moves)
        for i, pads in moves:
            self.assertGreaterEqual(i, 18)
            self.assertLessEqual(i, 106)
            self.assertEqual(i + len(pads), 115)
            self.assertTrue(set(pads) <= track.allowed)
        track.pads = track.pads[:27]
        self.assertEqual(list(retap(track, 27)), [])

    def test_pause_after_an_old_reversal_prioritizes_the_earlier_direction_change(self):
        opts = defaults()
        opts.pads = [2, 3, 66, 67, 130, 131]
        opts.previous_pad = 131
        opts.jitter, opts.rescue = 2, 12
        track = Track(None, SimpleNamespace(groups=[]), opts)
        track.checkpoints[8] = (b"", b"")
        track.pads = [131] * 50 + [67] * 27 + [3] + [67] * 2 + [66] + [67] * 4
        self.assertTrue(interrupted_turn(track, 85))
        target = [131] * 48 + [3] * 4 + [67] * 28 + [66] + [67] * 5
        self.assertTrue(any(track.pads[:i] + values == target for i, values in track.action_edits(85)))
        track.pads[77] = 67
        self.assertFalse(interrupted_turn(track, 85))

    def test_long_hold_and_later_reversal_can_need_one_joint_change(self):
        class Machine:
            state = b""

            def save(self):
                return self.state

            def restore(self, state):
                self.state = state

            def play(self, pad):
                self.state += bytes([pad])
                return self.state

        class Match:
            groups = [[i] for i in range(66)]

            def compare(self, step, video):
                if step < 65 or video == bytes([130] * 59 + [2] * 4 + [66] * 3):
                    return 0
                return None

        opts = defaults()
        opts.pads, opts.previous_pad, opts.rewind = [2, 66, 130], 130, 100
        track = Track(Machine(), Match(), opts)
        track.checkpoints[0] = (b"", b"")
        for pad in [130] * 8 + [2] * 3 + [130] * 52 + [66] * 2:
            track.accept(pad, track.draw(pad))
        self.assertIsNone(track.repair(65, turns(track, 65)))
        revised = track.repair(65, combined(track, 65))
        self.assertIsNotNone(revised)
        track.replace(*revised)
        self.assertEqual(track.pads, [130] * 59 + [2] * 4 + [66] * 3)
        self.assertGreater(track.stats["reused_steps"], 50)

    def test_repair_failure_cache_stops_at_the_first_reassigned_picture(self):
        class Machine:
            state = b""

            def save(self):
                return self.state

            def restore(self, state):
                self.state = state

            def play(self, pad):
                self.state += bytes([pad])
                return bytes([pad])

        opts = defaults()
        opts.pads, opts.previous_pad, opts.rewind, opts.rescue = [0, 1], 0, 16, 2
        match = SimpleNamespace(groups=[[0]] * 4)
        match.compare = lambda i, x: 0 if match.groups[i] == list(x) else None
        track = Track(Machine(), match, opts)
        track.checkpoints[0] = (b"", b"")
        for _ in range(3):
            track.accept(0, track.draw(0))
        self.assertIsNone(track.repair(3, iter([(0, [0, 1, 1, 1]), (1, [1]*3), (0, [0, 1, 0, 0])])))
        self.assertEqual(track.stats["rejected_prefixes"], 1)
        match.groups[1] = [1]
        revised = track.repair(3, iter([(0, [0, 1, 0, 0])]), verified=1)
        self.assertEqual(revised, (0, [0, 1, 0, 0]))
        track.replace(*revised)
        self.assertFalse(track.dead)

    def test_withdraw_a_false_gap_or_keep_the_original_clock_if_it_fails(self):
        class Machine:
            state = b""

            def save(self):
                return self.state

            def restore(self, state):
                self.state = state

            def play(self, pad):
                self.state += bytes([pad])
                return bytes([len(self.state) - 1])

        class Match:
            def compare(self, step, video):
                return 0 if self.groups[step] == list(video) else None

        opts = defaults()
        opts.pads, opts.previous_pad, opts.jitter, opts.rewind = [0], 0, 1, 20
        for budget in (6, 60):
            opts.max_trials = budget
            matcher = Match()
            matcher.groups = [[0], [1], [], [2], [3], [4], [5]]
            track = Track(Machine(), matcher, opts)
            track.checkpoints[0] = (b"", b"")
            for j in range(5):
                track.accept(0, track.draw(0))
            track.drift_steps = track.slips = 1
            track.stats["clock_edits"] = [dict(step=2, shift=1, video_frame=2)]
            if budget == 6:
                self.assertFalse(undo_gap(track, 5))
                self.assertEqual((track.slips, track.n, len(track.pads)), (1, 7, 5))
                self.assertEqual(matcher.groups, [[0], [1], [], [2], [3], [4], [5]])
            else:
                self.assertTrue(undo_gap(track, 5))
                self.assertEqual((track.slips, track.drift_steps, track.n), (0, 0, 6))
                self.assertEqual(track.stats["clock_edits"], [])
                self.assertEqual(matcher.groups, [[i] for i in range(6)])
                self.assertEqual(track.checkpoints[5][0], bytes(5))

        # Use the real event writer. The reported step is the picture
        # after two skipped rows. The first failure comes one row later.
        matcher = Match()
        matcher.groups = [[i] for i in range(7)]
        opts.jitter = 2
        track = Track(Machine(), matcher, opts)
        track.checkpoints[0] = (b"", b"")
        Edit([], [[], [], [2]]).apply(track, 2, 1)
        self.assertEqual(track.stats["clock_edits"][0]["step"], 4)
        for j in range(5):
            track.accept(0, track.draw(0))
        self.assertTrue(undo_gap(track, 5))
        self.assertEqual(track.n, 7)
        self.assertEqual(matcher.groups, [[i] for i in range(7)])
        self.assertEqual(track.pads, [0] * 4)

    def test_press_release_and_later_direction_move_together(self):
        opts = defaults()
        opts.pads = [130, 131, 162, 163, 2]
        opts.previous_pad = 130
        track = Track(None, SimpleNamespace(groups=[]), opts)
        track.checkpoints[6] = (b"", b"")
        track.pads = [130] * 10 + [131] * 10 + [130] * 4 + [2] * 5
        repairs = list(after_tap(track, len(track.pads)))
        for i, pads in repairs:
            self.assertGreaterEqual(i, 6)
            self.assertEqual(i + len(pads), len(track.pads) + 1)
            self.assertTrue(set(pads) <= track.allowed)
        self.assertIn((10, [131]*4 + [130]*3 + [162]*13), repairs)
        self.assertIn((10, [131]*6 + [163]*4 + [162]*10), repairs)

    def test_revisit_a_short_second_controller_press_after_a_long_delay(self):
        opts = defaults()
        held = 130 | 64 << 8
        down = held | 1 << 8
        opts.pads, opts.previous_pad = [held, down], held
        track = Track(None, SimpleNamespace(groups=[]), opts)
        track.checkpoints[5] = (b"", b"")
        track.pads = [held] * 8 + [down] * 19 + [130] * 2
        moves = list(pulse_lengths(track, 29, latest=17))
        self.assertEqual([i for i, _ in moves], list(range(9, 18)))
        self.assertIn((12, [held] * 18), moves)
        self.assertEqual(list(pulse_lengths(track, 29, latest=8)), [])
        track.checkpoints = {9: (b"", b"")}
        self.assertEqual(list(pulse_lengths(track, 29)), [])

    def test_frozen_screen_prefers_a_button_change_to_repeated_clock_edits(self):
        class Machine:
            state = b""

            def save(self):
                return self.state

            def restore(self, state):
                self.state = state

            def play(self, pad):
                self.state += bytes([pad])
                return bytes([int(len(self.state) > 32 and bool(pad & 2))])

        class Match:
            def compare(self, i, frame):
                return self.measure(self.groups[i], frame)

            def measure(self, indices, frame):
                return 0 if not indices or frame == bytes(1) else None

        opts = defaults()
        opts.pads, opts.previous_pad = [0, 128, 130], 130
        opts.rewind, opts.rescue, opts.jitter = 20, 8, 40
        match = Match()
        match.groups = [[i] for i in range(95)]
        tracker = Track(Machine(), match, opts)
        self.assertTrue(tracker.run())
        self.assertEqual(tracker.slips, 0)
        self.assertEqual(tracker.pads, [130] * 32 + [128] * 63)

    def test_static_approach_uses_first_visible_change_to_place_an_old_retap(self):
        class Machine:
            state = b""

            def save(self):
                return self.state

            def restore(self, state):
                self.state = state

            def play(self, pad):
                step = len(self.state)
                self.state += bytes([pad])
                # The next transition occurs early without a second press.
                first = self.state.find(bytes([130, 131]), 25, 42)
                transition = 60 if first < 0 else first + 39
                return bytes([step >= transition])

        class Match:
            groups = [[i] for i in range(82)]

            def compare(self, i, image):
                return self.measure(self.groups[i], image)

            def measure(self, indices, image):
                return 0 if all((i >= 68) == bool(image[0]) for i in indices) else None

        opts = defaults()
        opts.pads, opts.previous_pad = [130, 131], 131
        opts.rewind, opts.rescue, opts.jitter, opts.lookahead = 64, 3, 12, 2
        track = Track(Machine(), Match(), opts)
        self.assertTrue(track.run())
        self.assertEqual(track.slips, 0)
        self.assertEqual(track.pads, [131] * 29 + [130] + [131] * 52)
        costly, = track.stats["costliest"]
        self.assertEqual(costly["video_frame"], 60)
        self.assertEqual(costly["rewind"], 31)
        self.assertTrue(costly["resolved"])
        self.assertLess(costly["trials"], track.stats["trials"])

    @staticmethod
    def delayed_clock(shift):
        class Machine:
            state = b""

            def restore(self, state):
                self.state = state

            def save(self):
                return self.state

            def play(self, pad):
                self.state += bytes([pad])
                return bytes([len(self.state) - 1, pad])

        class Match:
            groups = [[i] for i in range(32)]

            def compare(self, step, image):
                for index in self.groups[step]:
                    if index == 5 and image[1] != 1:
                        return None
                    if index >= 20 and image[0] != index + shift:
                        return None
                return 0

        opts = defaults()
        opts.pads, opts.previous_pad = [0, 1], 0
        opts.rewind, opts.rescue, opts.jitter, opts.lookahead = 32, 4, 2, 3
        opts.skip = 150
        track = Track(Machine(), Match(), opts)
        track.checkpoints[0] = (b"", b"")
        # A real repeat and skip already accepted *after* the missing edit.
        Edit([12], []).apply(track, 12, 3)
        Edit([], [[], [13]]).apply(track, 12, 3)
        for pad in [0] * 5 + [1] * 15:
            track.accept(pad, track.draw(pad))
        return track

    def test_delayed_clock_correction_rebases_both_later_edits(self):
        for shift in (-1, 1):
            track = self.delayed_clock(shift)
            self.assertTrue(late_clock.revisit(track, 20))
            self.assertEqual(track.n, 32 + shift)
            self.assertEqual(len(track.pads), 21 + shift)
            self.assertEqual(list(itertools.chain(*track.matcher.groups)), list(range(32)))
            self.assertEqual(track.slips, 3)
            self.assertEqual(track.drift_steps, shift)
            edits = track.stats["clock_edits"]
            self.assertEqual([e["video_frame"] for e in edits], [155, 162, 163])
            self.assertEqual([e["step"] for e in edits], [5 + shift, 11 + shift, 13 + shift])
            self.assertEqual([e["drift"] for e in edits], [shift, shift - 1, shift])
            self.assertEqual([e["shift"] for e in edits], [shift, -1, 1])
            self.assertEqual([e["preview_matches"] for e in edits], [4, 3, 3])
            self.assertEqual(track.stats["retimed_windows"], 1)
            track.machine.restore(b"")
            for step, pad in enumerate(track.pads):
                self.assertIsNotNone(track.try_step(step, pad))

    def test_hidden_retiming_preserves_original_on_failure_and_obeys_intermediate_bounds(self):
        for budget in (21, 10000):
            track = self.delayed_clock(-1)
            track.options.jitter = 1
            self.assertFalse(late_clock.in_bounds(track, 5, -1))
            self.assertTrue(late_clock.in_bounds(track, 5, 1))
            track.options.max_trials = budget
            expected = [g.copy() for g in track.matcher.groups]
            edits = [e.copy() for e in track.stats["clock_edits"]]
            self.assertFalse(late_clock.revisit(track, 20))
            self.assertEqual(track.matcher.groups, expected)
            self.assertEqual(track.stats["clock_edits"], edits)
            self.assertEqual((track.slips, track.drift_steps, track.n), (2, 0, 32))
            self.assertEqual(track.pads, [0] * 5 + [1] * 15)
            self.assertEqual(track.failure, "trial_limit" if budget == 21 else None)

    def test_revisit_a_pair_of_edges_at_the_first_clock_error(self):
        opts = defaults()
        opts.pads, opts.previous_pad = [2, 66, 130, 162], 130
        t = Track(None, SimpleNamespace(groups=[]), opts)
        prefix = [130] * 21 + [66] * 7 + [162] * 2 + [130] * 4
        t.pads = prefix + [2, 66, 2, 66, 2]
        for i in range(10, len(t.pads)+1):
            t.checkpoints[i] = (b"", b"")
        original = t.pads.copy()
        expected = [130] * 19 + [66] * 9 + [162] + [130] * 10
        found = False
        for i, revised in at_first_slip(t, len(prefix), 38):
            self.assertTrue(10 <= i <= len(prefix))
            self.assertEqual(i + len(revised), 39)
            if t.pads[:i] + revised == expected:
                found = True
        self.assertTrue(found)
        self.assertEqual(t.pads, original)
        self.assertIn(39, t.checkpoints)

    def test_release_after_a_tap_may_become_visible_dozens_of_steps_later(self):
        opts = defaults()
        opts.pads, opts.previous_pad = [0, 2, 66, 67], 67
        track = Track(None, SimpleNamespace(groups=[]), opts)
        track.pads = [67] * 12 + [66] + [67] * 62
        track.checkpoints[6] = (b"", b"")
        moves = list(transient_release(track, 73, 69))
        self.assertIn((14, [0, 0] + [67] * 58), moves)
        for i, pads in moves:
            self.assertGreater(i, 6)
            self.assertEqual(i + len(pads), 74)
            self.assertTrue(set(pads) <= track.allowed)

    def test_a_coast_before_an_early_turn_can_explain_later_clock_slips(self):
        opts = defaults()
        opts.pads, opts.previous_pad = [p + 256 for p in [2, 66, 130, 162]], 130 + 256
        track = Track(None, SimpleNamespace(groups=[]), opts)
        prefix = [130] * 17 + [66] * 9 + [162] + [130] * 12
        track.pads = [p + 256 for p in prefix + [2, 130, 2, 66]]
        for i in range(10, len(track.pads)+1):
            track.checkpoints[i] = (b"", b"")
        wanted = [130] * 16 + [2] * 3 + [66] * 7 + [130] * 18
        found = False
        for i, moves in at_first_slip(track, len(prefix), 43):
            self.assertEqual(i + len(moves), 44)
            self.assertTrue(set(moves) <= track.allowed)
            if track.pads[:i] + moves == [p + 256 for p in wanted]:
                found = True
        self.assertTrue(found)

    def test_line_allowance_counts_visible_rows_only_and_keeps_tile_bound(self):
        opts = defaults()
        opts.ignore = [(0, 0, 256, 16), (20, 21, 40, 1), (0, 22, 256, 8)]
        opts.track, opts.pixel_limit, opts.bad_lines = 40, 48, 1
        for opts.metric in ("rgb", "luma"):
            view = View(opts)
            empty = view.project(bytes(RGB_SIZE))
            rgb = bytearray(RGB_SIZE)
            for y in (2, 21, 24):
                i = 3 * y * 256
                rgb[i:i + 768] = bytes([240]) * 768
            data = view.project(rgb)
            self.assertEqual(view.lines.rows(data), [21])
            self.assertTrue(view.lines.accepts(data))
            # Check the pixel limit independently of a permissive tile test.
            view.tile_limit = 255
            self.assertTrue(view.tiles_fit(data, empty))
            for intensity, rows in [(48, [21]), (49, [21, 30])]:
                k = 3 * 256 * 30
                rgb[k:k+3] = bytes([intensity] * 3)
                self.assertEqual(view.lines.rows(view.project(rgb)), rows)
                self.assertEqual(view.tiles_fit(view.project(rgb), empty), len(rows) == 1)
            view.tile_limit = 1
            self.assertFalse(view.tiles_fit(data, empty))
        opts.bad_lines = 240 - 16 - 8
        with self.assertRaisesRegex(ValueError, "one visible scanline"):
            View(opts)

    def test_turns_release_the_direction_before_a_reversal(self):
        opts = defaults()
        opts.pads, opts.previous_pad = [2, 3, 66, 130, 131], 131
        track = Track(None, SimpleNamespace(groups=[]), opts)
        track.pads = [131] * 15 + [66] * 2
        track.checkpoints[4] = (b"", b"")
        choices = list(turns(track, 17))
        self.assertIn((8, [2] * 6 + [66] * 4), choices)
        for start, pads in choices:
            self.assertGreaterEqual(start, 4)
            self.assertEqual(start + len(pads), 18)
            self.assertTrue(set(pads) <= set(opts.pads))
        track.pads = [131] * 15 + [3] * 2
        self.assertEqual(list(turns(track, 17)), [])

    def test_earlier_edge_is_required_when_the_first_response_was_dropped(self):
        class Machine:
            state = b""

            def save(self):
                return self.state

            def restore(self, state):
                self.state = state

            def play(self, pad):
                self.state += bytes([pad])
                return bytes([len(self.state) - 1, (b"\0\0" + self.state)[-3]])

        class Match:
            def __init__(self):
                self.groups = [[i] for i in range(5)]
                self.expected = [(0, 0), (1, 0), (3, 1), (4, 1), (5, 1)]

            def compare(self, step, video):
                return self.measure(self.groups[step], video)

            def measure(self, indices, video):
                return 0 if all(self.expected[k] == tuple(video) for k in indices) else None

        opts = defaults()
        opts.pads, opts.previous_pad, opts.jitter = [0, 1], 0, 1
        track = Track(Machine(), Match(), opts)
        self.assertEqual(track.run()[0].state, bytes([0, 1, 1, 1, 1, 1]))
        self.assertEqual(track.matcher.groups, [[0], [1], [], [2], [3], [4]])
        self.assertEqual(track.slips, 1)
        # Abort while trying a new clock. The accepted prefix and source
        # pictures must still refer to the original, unmodified clock.
        track = Track(Machine(), Match(), opts)
        track.checkpoints[0] = (b"", b"")
        for _ in range(2):
            track.accept(0, track.draw(0))
        opts.max_trials = 3
        self.assertFalse(delayed_change(track, 2))
        self.assertEqual(track.failure, "trial_limit")
        self.assertEqual(track.pads, [0, 0])
        self.assertEqual(track.matcher.groups, Match().groups)
        self.assertEqual((track.n, track.slips), (5, 0))

    def test_jump_gap_and_two_repeats_replay_as_one_clock_change(self):
        class Machine:
            state = b""

            def restore(self, state):
                self.state = state

            def save(self):
                return self.state

            def play(self, pad):
                self.state += bytes([pad])
                return self.state

        class Match:
            times = [0, 1, 2, 3, 4, 5, 8, 8, 8, 9]
            groups = [[i] for i in range(10)]

            def similar(self, a, b):
                return self.times[a] == self.times[b]

            def compare(self, step, video):
                return self.measure(self.groups[step], video)

            def measure(self, indices, video):
                for i in indices:
                    if self.times[i] != len(video) - 1 or (i >= 6 and video[4:9] != bytes([1, 2, 2, 2, 2])):
                        return None
                return 0

        opts = defaults()
        opts.pads, opts.previous_pad, opts.jitter, opts.rescue = [0, 1, 2], 0, 2, 4
        track = Track(Machine(), Match(), opts)
        self.assertEqual(flat_run(track, 6), 2)
        self.assertEqual(flat_run(track, 7), 0)
        original = track.matcher.groups.copy()
        opts.jitter = 1
        self.assertEqual(flat_run(track, 6), 0)
        opts.max_trials, opts.jitter = 7, 2
        track.checkpoints[0] = (b"", b"")
        for _ in range(6):
            track.accept(0, track.draw(0))
        self.assertFalse(stutter(track, 6))
        self.assertEqual((track.matcher.groups, track.drift_steps, track.slips), (original, 0, 0))
        opts.max_trials = 20000
        track = Track(Machine(), Match(), opts)
        self.assertEqual(track.run()[0].state, bytes([0, 0, 0, 0, 1, 2, 2, 2, 2, 2]))
        self.assertEqual((track.drift_steps, track.slips, track.stats["stutters"]), (0, 4, 1))
        self.assertEqual(track.matcher.groups[6:], [[], [], [6, 7, 8], [9]])
        self.assertEqual([(e["step"], e["shift"]) for e in track.stats["clock_edits"]], [(8, 2), (8, -1), (8, -1)])

    def test_turn_on_press_preserves_the_other_player_and_only_uses_allowed_chords(self):
        left, tap, right, jump = [128 | (v << 8) for v in (66, 67, 130, 131)]
        path = [tap] * 6 + [left, tap, tap, left, left, left]
        track = SimpleNamespace(pads=path, checkpoints={0: None}, allowed={left, tap, right, jump})
        choices = list(turn_on_press(track, len(path)))
        self.assertIn((5, [left, left, jump] + [right] * 5), choices)
        for start, move in choices:
            self.assertEqual(len(move) + start, len(path) + 1)
            self.assertTrue(set(move).issubset(track.allowed))
            self.assertTrue(all(v & 255 == 128 for v in move))
        track.allowed.remove(right)
        self.assertEqual(list(turn_on_press(track, len(path))), [])

    def test_coast_moves_a_pause_before_a_turn_without_changing_facing_or_actions(self):
        class Machine:
            def restore(self, state):
                self.state = state

            def save(self):
                return self.state

            def play(self, pad):
                self.state += bytes([pad & 255])
                return self.state

        class Match:
            groups = [[i] for i in range(23)]

            def compare(self, step, video):
                if step >= 10 and video[6:10] != bytes([3, 3, 131, 3]):
                    return None
                if step >= 16 and video[10:14] != bytes([66, 3, 131, 131]):
                    return None
                return 0

        guide = [131] * 9 + [3, 66, 3, 3] + [131] * 9
        opts = defaults()
        opts.lookahead, opts.previous_pad = 4, 0
        opts.pads = [p | 256 for p in [131, 66, 3, 2]]
        track = Track(Machine(), Match(), opts)
        track.pads = [p | 256 for p in guide]
        for i in range(len(guide) + 1):
            track.checkpoints[i] = (bytes(guide[:i]), b"")
        self.assertEqual(turn_row(track.pads, 0, 22, 192), 10)
        self.assertEqual(coast_choices(track.pads, 10, 10, 192, track.allowed), [66 | 256])
        self.assertIsNone(turn_row(track.pads, 0, 22, 192 << 8))
        start, pads = coast(track, 22, 24)
        self.assertEqual(start, 2)
        self.assertEqual([p & ~192 for p in pads], [p & ~192 for p in track.pads[2:] + [track.held()]])
        self.assertEqual([p & 255 for p in pads[4:12]], [3, 3, 131, 3, 66, 3, 131, 131])
        self.assertTrue(set(pads).issubset(track.allowed))

    def test_reopen_one_axis_preserves_other_buttons_and_prioritizes_holds(self):
        allowed = {0, 2, 66, 130, 194, 192, 34}
        self.assertEqual(axis_choices(allowed, 66, 130, 192), [130, 2, 66, 194])
        self.assertEqual(axis_choices(allowed, 34, 130, 192), [34])
        self.assertEqual(axis_choices({0, 64 << 8, 128 << 8}, 0, 64 << 8, 192 << 8),
                         [64 << 8, 0, 128 << 8])

        class Machine:
            def restore(self, state):
                self.state = state

            def save(self):
                return self.state

            def play(self, pad):
                if not self.state:
                    self.state = bytes([pad])
                return self.state

        class Match:
            groups = [[i] for i in range(30)]

            def compare(self, i, image):
                return 0 if i < 29 or image == bytes([66]) else None

        opts = defaults()
        opts.pads, opts.previous_pad = sorted(allowed), 2
        track = Track(Machine(), Match(), opts)
        track.pads = [2] * 28 + [130]
        track.checkpoints[0] = (b"", b"")
        start, pads = axes(track, 29, 4)
        self.assertEqual((start, len(pads), pads[0]), (0, 30, 66))
        self.assertTrue(all((pad & 63) == 2 for pad in pads))

    def test_only_existing_opposing_pairs_can_change_on_either_pad(self):
        self.assertEqual(list(variants(0x8081)), [0x8081])
        choices = set(variants(0xfff1))
        self.assertEqual(len(choices), 256)
        self.assertIn(0x0f01, choices)
        self.assertEqual({value & 0x0f0f for value in choices}, {0x0f01})

    def test_change_of_axis_can_require_a_new_approach_and_an_independent_down_press(self):
        class Machine:
            def restore(self, state):
                self.state = state

            def save(self):
                return self.state

            def play(self, pad):
                step, approach, enter = self.state
                if step == 5:
                    approach = pad == (67 << 8) + 3
                if step == 21:
                    enter = pad == (34 << 8) + 3
                self.state = bytes([step + 1, approach, enter])
                return self.state

        opts = defaults()
        opts.previous_pad = 3
        opts.pads = [(v << 8) + 3 for v in (2, 3, 66, 67, 130, 131, 162, 34)]
        opts.jitter, opts.lookahead = 2, 3
        matcher = SimpleNamespace(groups=[[i] for i in range(24)],
                                  compare=lambda i, img: 0 if i < 23 or all(img[1:]) else None)
        track = Track(Machine(), matcher, opts)
        path = [131] * 9 + [130, 131] + [130] * 9 + [162] * 3
        track.pads = [(v << 8) + 3 for v in path]
        track.checkpoints[5] = (bytes([5, 0, 0]), b"")
        self.assertIsNone(crossing(track, 0, 23, 24, 0))
        start, pads = crossing(track, 0, 23, 24, 8)
        self.assertEqual((start, pads[0], pads[16]), (5, (67 << 8) + 3, (34 << 8) + 3))
        self.assertTrue(set(pads) <= track.allowed)
        for i, pad in enumerate(pads, start):
            self.assertEqual(pad & 0x0fff, ((path[min(i, len(path)-1)] & 3) << 8) + 3)
        self.assertEqual(track.stats["crossings"], 1)

    def test_mapping_checks_file_region_and_streams_only_the_row_numbers(self):
        from tools.sentar.mapping import groups, prepare
        from tools.sentar.worker import receive_inputs, stage_inputs

        with tempfile.TemporaryDirectory() as folder:
            opts = defaults()
            path = Path(folder, "old.json")
            report = dict(tool="sentar", status="partial", region="ntsc", start_frame=0,
                          video_sha256=opts.video_sha256, rom_sha256="0"*64, replay_chain_sha256="1"*64,
                          pictures=[dict(video_frame=42+j, movie_frame=row) for j, row in enumerate([0, 0, 2])],
                          inputs=[{"pad": "secret guesses"}] * 3)
            path.write_text(json.dumps(report))
            opts.mapping = path
            prepare(opts)
            buffer = io.BytesIO()
            opts.attachments = stage_inputs(opts, buffer)
            self.assertEqual(buffer.getvalue(), b"[0,0,2]")
            with self.assertRaisesRegex(ValueError, "changed during transfer"):
                receive_inputs(opts, io.BytesIO(b"[0,0,3]"), folder)
            buffer.write(b"picture data")
            buffer.seek(0)
            receive_inputs(opts, buffer, folder)
            self.assertEqual(buffer.read(), b"picture data")
            capture = SimpleNamespace(index=[0, 1, 2])
            self.assertEqual(groups(capture, "ntsc", opts), [[0, 1], [], [2]])
            with self.assertRaisesRegex(ValueError, "another region"):
                groups(capture, "pal", opts)
            for fault in ({"video_sha256": "wrong"}, {"rom_sha256": "bad"}, {"pictures": [{}]},
                          {"pictures": list(reversed(report["pictures"]))}):
                opts.mapping = path
                path.write_text(json.dumps(dict(report, **fault)))
                with self.assertRaises(ValueError):
                    prepare(opts)

    def test_resumed_beam_checks_a_tap_against_the_earlier_continuation(self):
        class Machine:
            def restore(self, state):
                self.state = state

            def save(self):
                return self.state

            def play(self, pad):
                self.state += bytes([pad])
                return self.state

        class Match:
            groups = [[i] for i in range(3)]

            def compare(self, i, image):
                if i == 0 or image == bytes([1, 0, 0][:i+1]):
                    return 0
                return None

        opts = defaults()
        opts.pads, opts.previous_pad, opts.lookahead = [0, 1], 0, 1
        track = Track(Machine(), Match(), opts)
        track.pads = [0]
        track.checkpoints[0] = (b"", b"")
        self.assertIsNone(reopen(track, 1, 1))
        track.seed = [0]
        self.assertEqual(reopen(track, 1, 1), (0, [1, 0]))

    def test_keep_a_rescue_beam_until_a_later_picture_breaks_the_tie(self):
        class Machine:
            state = b""

            def restore(self, state):
                self.state = state

            def save(self):
                return self.state

            def play(self, pad):
                self.state += bytes([pad])
                return self.state

        class Match:
            groups = [[i] for i in range(6)]

            def compare(self, i, image):
                if i <= 1 or (i < 5 and image == bytes([1, 0, 1, 0, 1][:i+1])):
                    return 0
                return None

        opts = defaults()
        opts.pads, opts.previous_pad, opts.lookahead = [0, 1], 0, 0
        opts.rescue, opts.rescue_window = 4, 2
        track = Track(Machine(), Match(), opts)
        track.pads = [0]
        track.checkpoints[0] = (b"", b"")
        self.assertEqual(reopen(track, 1, 4), (0, [0, 0]))
        opts.rescue_ahead = 4
        self.assertEqual(reopen(track, 1, 4), (0, [1, 0, 1, 0, 1]))
        self.assertEqual(track.stats["rescue_ahead_rows"], 3)
        opts.max_trials = track.stats["trials"] + 9
        self.assertEqual(reopen(track, 1, 4), (0, [0, 0]))
        self.assertIsNone(track.failure)

    def test_tracker_keeps_all_observations_when_correcting_the_frame_clock(self):
        class Machine:
            state = b""

            def restore(self, state):
                self.state = state

            def save(self):
                return self.state

            def play(self, pad):
                self.state += bytes([pad])
                return bytes([len(self.state) - 1])

        class Match:
            def compare(self, step, video):
                return self.measure(self.groups[step], video)

            def measure(self, indices, video):
                return 0 if all(self.observed[k] == video[0] for k in indices) else None

        opts = defaults()
        opts.pads, opts.previous_pad, opts.jitter = [0], 0, 2
        opts.skip = 30
        for mapped, groups in [([0, 1, 1, 2, 5, 6, 7, 7], [[i] for i in range(8)]),
                               ([0, 1, 2, 3, 4], [[0], [1, 2], [3], [4]]),
                               ([0, 0, 1, 2, 3], [[0], [1, 2], [3], [4]]),
                               ([0, 1, 1, 2, 3], [[0], [1], [], [2], [3], [4]]),
                               ([0, 1, 2, 3], [[0], [1], [], [2], [3]])]:
            matcher = Match()
            matcher.observed, matcher.groups = mapped, groups
            track = Track(Machine(), matcher, opts)
            result = track.run()
            self.assertIsNone(track.failure, mapped)
            self.assertEqual(len(result[0].state), mapped[-1] + 1)
            self.assertEqual([k for g in groups for k in g], list(range(len(mapped))))
            self.assertEqual([row for row, g in enumerate(groups) for _ in g], mapped)
            self.assertEqual(track.slips, sum(abs(e["shift"]) for e in track.stats["clock_edits"]))
            self.assertTrue(all(abs(e["drift"]) <= 2 for e in track.stats["clock_edits"]))
        matcher.observed, matcher.groups = [0, 4, 5], [[0], [1], [2]]
        track = Track(Machine(), matcher, opts)
        self.assertEqual(track.run(), [])
        self.assertEqual(track.failure, "tracking_lost")

    def test_joint_direction_edits_keep_complete_histories_through_state_merges(self):
        class Machine:
            def branch(self, state, pad):
                self.state = bytes([pad]) if not state else b"done"
                if not state:
                    return b"no feedback"
                return b"match" if state == bytes([pad]) else b"unequal"

            def save(self):
                return self.state

        opts = defaults()
        opts.players = 1
        matcher = SimpleNamespace(groups=[[0], [1]])
        chain = extend(extend(b"", b"no feedback"), b"match")
        original = SimpleNamespace(pads=[192, 192], alignment=[0, 1], chain=chain, state=b"done")
        report, alt = Removal(Machine(), b"", original, matcher, opts).run(50)
        self.assertEqual(report["histories"], "4")
        self.assertEqual(report["minimum_rows"], 0)
        self.assertEqual(report["source_rows"], [50, 51])
        self.assertEqual(report["required_rows"], [])
        self.assertEqual([r["movie_frame"] for r in report["edits"]], [50, 51])
        self.assertEqual(alt.pads[0], alt.pads[1])
        self.assertIn(alt.pads[0], (64, 128))
        self.assertEqual(original.pads, [192, 192])
        self.assertTrue(report["all_raw_equal"] and report["same_final_state"])
        opts.max_states = 3
        incomplete, alt = Removal(Machine(), b"", original, matcher, opts).run(50)
        self.assertEqual(incomplete["status"], "state_limit")
        self.assertIsNone(alt)
        self.assertNotIn("minimum_rows", incomplete)

    def test_removing_an_unsampled_opposing_pair_can_change_the_unseen_picture(self):
        class Echo:
            def branch(self, state, pad):
                return bytes([pad])

            def save(self):
                return b"ok"

        opts = defaults()
        opts.players = 1
        matcher = SimpleNamespace(groups=[[], [0]])
        chain = extend(extend(b"", bytes([192])), bytes([48]))
        source = SimpleNamespace(pads=[192, 48], alignment=[0, 1], chain=chain, state=b"ok")
        result, alt = Removal(Echo(), b"ok", source, matcher, opts).run(0)
        self.assertEqual(result["required_rows"], [1])
        self.assertEqual(result["minimum_rows"], 1)
        self.assertEqual(result["histories"], "4")
        self.assertFalse(result["all_raw_equal"])
        self.assertNotEqual(alt.chain, chain)

    def test_long_hold_can_hide_separated_nudges_on_one_axis(self):
        opts = defaults()
        opts.pads = [2, 3, 131, 66]
        opts.previous_pad = 2
        track = Track(None, SimpleNamespace(groups=[[]] * 32), opts)
        track.pads = [3] * 5 + [2] * 26
        track.checkpoints[3] = None
        edits = list(drift(track, 31))
        self.assertIn((4, [131, 2, 66] + [2] * 25), edits)
        for i, pads in edits:
            self.assertGreaterEqual(i, 3)
            self.assertEqual(len(pads), 32 - i)
            self.assertTrue(set(pads) <= set(opts.pads))

    def test_luma_and_partial_tiles_match_direct_integer_calculation(self):
        rng = random.Random(671)
        rgb = rng.randbytes(3 * 2999)
        self.assertEqual(luma(rgb), bytes((77*r + 150*g + 29*b + 128) // 256
                                         for r, g, b in zip(rgb[::3], rgb[1::3], rgb[2::3])))
        opts = defaults()
        opts.metric, opts.track = "luma", 5
        opts.ignore = [(0, 0, 7, 8), (7, 1, 1, 7)]
        view = View(opts)
        a = bytes(RGB_SIZE)
        b = bytearray(RGB_SIZE)
        b[:24] = bytes([5] * 24)
        self.assertTrue(view.tiles_fit(view.project(a), view.project(b)))
        b[21:24] = bytes([6] * 3)
        self.assertFalse(view.tiles_fit(view.project(a), view.project(b)))
        score = view.metrics(a, b, (0, 0))
        self.assertEqual((score["worst_luma_mae"], score["worst_luma_xy"]), (6, [0, 0]))
        b[21:24] = bytes([0, 0, 40])
        self.assertTrue(view.tiles_fit(view.project(a), view.project(b)))
        self.assertGreater(view.metrics(a, b, (0, 0))["worst_tile_mae"], 5)

    def test_split_context_rejects_an_identical_local_fade_to_black(self):
        opts = defaults()
        opts.ref = defaults()
        opts.mark = [(1, 200, 0, 48, 24)]
        opts.min_change = .5
        a = screen(0)
        b = bytearray(a)
        for i in range(24):
            start = 3 * (256 * i + 200)
            b[start:start + 144] = bytes(144)
        result = find_marks(opts, sequence([a, bytes(b)]),
                            sequence([a, bytes(RGB_SIZE), a, bytes(b)]))
        self.assertEqual(result["status"], "aligned")
        self.assertEqual(result["marks"][0]["selected"]["video_frame"], 3)

    def test_split_sequence_uses_order_and_retains_second_best(self):
        def entry(frame, score):
            return dict(video_frame=frame, score=score)

        paths = chains([[entry(3, .7), entry(9, 1)], [entry(3, .9), entry(8, .9), entry(10, .4)]])
        self.assertEqual([[row["video_frame"] for row in p] for _, p in paths], [[3, 8], [9, 10]])
        self.assertEqual(chains([[entry(4, 1)], [entry(4, 1)]]), [])
        self.assertEqual(chains([[entry(7, 1)], []]), [])

    def test_repeated_and_missing_splits_have_no_definite_timing(self):
        opts = defaults()
        opts.ref = defaults()
        opts.mark = [(1, 0, 0, 200, 150)]
        opts.min_change = 0.5
        a, b = screen(0), screen(1)
        result = find_marks(opts, sequence([a, b]), sequence([a, b, a, b]))
        self.assertEqual(result["status"], "ambiguous")
        self.assertEqual(result["runner_up"], [3])
        self.assertEqual(result["margin"], 0)
        self.assertIsNone(result["marks"][0]["selected"]["seconds"])
        result = find_marks(opts, sequence([a, b]), sequence([b, a, a, a]))
        self.assertEqual(result["status"], "no_match")
        self.assertIsNone(result["marks"][0]["selected"])
        opts.ignore = [(0, 0, 200, 150)]
        with self.assertRaisesRegex(ValueError, "too little visible"):
            find_marks(opts, sequence([a, b]), sequence([a, b]))

    def test_transfer_marks_to_different_clocks_and_check_movie_binding(self):
        from hashlib import sha256

        def display(left, right, dx=0):
            image = bytearray(RGB_SIZE)
            for x, value in [(40, left), (160, right)]:
                for y in range(42, 50):
                    i = 3 * (y * 256 + x + dx)
                    image[i:i+24] = bytes([value] * 24)
            return image

        with tempfile.TemporaryDirectory() as folder:
            ref, src = Path(folder, "ref.rgb"), Path(folder, "target.rgb")
            ref.write_bytes(b"".join(display(250 * (i >= 3), 250 * (i >= 5)) for i in range(7)))
            src.write_bytes(b"".join(display(5 + 210 * (i >= 6), 6 + 220 * (i >= 10), 2)
                                     for i in range(14)))
            report = dict(tool="sentar", status="replayed", region="ntsc",
                          video_sha256=sha256(src.read_bytes()).hexdigest(),
                          pictures=[dict(video_frame=i, movie_frame=2*i+1, seconds=i/30) for i in range(14)])
            mapping = Path(folder, "trace.json")
            mapping.write_text(json.dumps(report))
            target, html = Path(folder, "out.json"), Path(folder, "review.html")
            cmd = [sys.executable, "-B", str(SENTAR), "splits", str(ref), str(src),
                   "--raw", "--fps", "30", "--ref-raw", "--ref-fps", "60",
                   "--skip", "3", "--ref-skip", "2", "--shift", "2", "--map", str(mapping),
                   "--mark", "3,38,39,12,14", "--mark", "5,158,39,12,14",
                   "--review", str(html), "-o", str(target)]
            done = subprocess.run(cmd, timeout=30, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            data = json.loads(target.read_text())
            self.assertEqual([m["selected"]["video_frame"] for m in data["marks"]], [6, 10])
            self.assertEqual(data["marks"][0]["selected"]["shift"], [2, 0])
            self.assertEqual(data["marks"][0]["selected"]["seconds"], 0.2)
            self.assertEqual(data["elapsed"]["recording"]["pictures"], 4)
            self.assertEqual(data["elapsed"]["recording"]["range_seconds"], [0.1, 0.166666666])
            self.assertEqual(data["timing"]["movie_frames"], 8)
            self.assertEqual(data["timing"]["frame_range"], [7, 9])
            self.assertEqual(html.read_text().count("data:image/png"), 8)
            report["video_sha256"] = "another recording"
            mapping.write_text(json.dumps(report))
            done = subprocess.run(cmd[:-4] + ["-o", str(Path(folder, "bad.json"))],
                                  timeout=30, capture_output=True, text=True)
            self.assertEqual(done.returncode, 2)
            self.assertIn("same recording", done.stderr)

    def test_press_shifts_keep_adjacent_transitions_and_the_other_player(self):
        moves = list(events([0, 0x40, 0x8040, 0x8040, 0x8000, 0, 0], 3))
        self.assertEqual(moves, [(0x40, 1, 1, 3), (0x40, 4, 2, 6),
                                 (0x8000, 2, 1, 4), (0x8000, 5, 3, 6)])
        self.assertTrue(introduces_opposition(0xc080, 0x40))
        self.assertTrue(introduces_opposition(0x1000, 0x2000))
        self.assertFalse(introduces_opposition(0xc000, 0x40))
        self.assertFalse(introduces_opposition(0xc0, 0x40))
        self.assertEqual(list(events([0, 1, 0], 9)), [(1, 1, 1, 1), (1, 2, 2, 2)])

    def test_reopen_interacting_hidden_changes_and_honor_the_budget(self):
        class Machine:
            def restore(self, state):
                self.state = state

            def save(self):
                return self.state

            def play(self, pad):
                self.state += bytes([pad])
                return self.state

        class Match:
            groups = [[i] for i in range(6)]

            def compare(self, step, video):
                if step == 5 and video != bytes([1, 0, 1, 0, 0, 1]):
                    return None
                return 0

        opts = defaults()
        opts.pads, opts.previous_pad, opts.lookahead = [0, 1], 0, 2
        opts.max_states, opts.rescue = 80, 32
        track = Track(Machine(), Match(), opts)
        track.pads = [0] * 5
        track.checkpoints.update({i: (bytes(i), b"") for i in range(6)})
        self.assertEqual(list(track.alternatives(5)), [(0, [1, 0, 1, 0, 0, 1])])
        self.assertLessEqual(track.stats["peak_states"], opts.max_states)
        opts.max_trials = track.stats["trials"] + 2
        self.assertEqual(list(track.alternatives(5)), [])
        self.assertEqual(track.failure, "trial_limit")

    def test_time_uses_supplied_or_saved_marks_and_writes_an_svg(self):
        from xml.etree import ElementTree
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "run.json"
            svg = Path(tmp) / "time.svg"
            pictures = [dict(video_frame=90+i, movie_frame=row, seconds=i/30)
                        for i, row in enumerate((8, 10, 10, 11, 14, 15))]
            report = dict(tool="sentar", region="ntsc", status="replayed", pictures=pictures)
            report["timing"] = interval(report, 91, 94)
            source.write_text(json.dumps(report))
            cmd = [sys.executable, "-B", str(SENTAR), "time", str(source), "--json"]
            found = subprocess.run(cmd + ["--chart", str(svg)], capture_output=True, text=True, timeout=20)
            self.assertEqual(found.returncode, 0, found.stderr)
            self.assertEqual(json.loads(found.stdout), report["timing"])
            self.assertTrue(ElementTree.parse(svg).getroot().tag.endswith("svg"))
            self.assertIn("2 steps without a picture", svg.read_text())
            for extra in (["--chart", str(svg)], ["92"]):
                self.assertEqual(subprocess.run(cmd + extra, capture_output=True, timeout=20).returncode, 2)
            given = subprocess.run(cmd + ["90", "95"], capture_output=True, text=True, timeout=20)
            self.assertEqual(given.returncode, 0, given.stderr)
            self.assertEqual(json.loads(given.stdout)["sampling"], dict(unsampled=3, repeated=1, net=2))

    def test_timing_keeps_video_clock_separate_from_console_event_windows(self):
        pictures = [dict(video_frame=90+i, movie_frame=row, seconds=i/30)
                    for i, row in enumerate((8, 10, 10, 11, 14, 15))]
        report = dict(tool="sentar", region="ntsc", status="replayed", pictures=pictures)
        result = interval(report, 91, 94)
        self.assertEqual(result["sampling"], dict(repeated=1, unsampled=2, net=1))
        self.assertEqual(result["movie_frames"], 4)
        self.assertEqual(result["frame_range"], [2, 5])
        self.assertEqual(result["video_seconds"], 0.1)
        self.assertEqual(result["start"]["row_window"], [9, 10])
        self.assertEqual(result["end"]["row_window"], [12, 14])
        self.assertIn("2–5", describe(result))
        self.assertIsNone(interval(report, 90, 94)["frame_range"])
        self.assertIn("same movie row", describe(interval(report, 92, 95)))
        self.assertEqual(timestamp(Fraction(599997, 10000)), "1:00.000")
        for a, b in [(89, 93), (95, 95), (91, 96)]:
            with self.assertRaises(ValueError):
                interval(report, a, b)
        report["status"] = "no_match"
        with self.assertRaisesRegex(ValueError, "verified replay"):
            interval(report, 91, 94)

    def test_screen_detection_requires_a_large_transition_and_handles_borders(self):
        a, b = bytes(RGB_SIZE), bytearray(RGB_SIZE)
        for y in range(8, 232):
            start = (y * 256 + 4) * 3
            b[start:start+248*3] = b"\x00\x00\x80" * 248
        model = bounds(changes(a, b), 256, 240)
        self.assertEqual(model, (4, 8, 252, 232))
        self.assertEqual(transform((108, 16, 604, 464), model, 640, 480, 0), (100, 0, 512, 480))
        self.assertEqual(transform((2, 8, 250, 232), model, 256, 240, 0), (0, 0, 254, 240))
        self.assertIsNone(transform((0, 0, 256, 240), (20, 0, 236, 240), 256, 240, 0))
        view = View(defaults())
        with self.assertRaisesRegex(ValueError, "large opening transition"):
            Transition(screen(1), screen(2), view, 0)
        transition = Transition(a, b, view, 0)
        self.assertIsNone(transition.candidate(b, a))
        self.assertIsNone(transition.candidate(a, a))
        self.assertEqual(transition.candidate(a, b), (0, (0, 0, 256, 240)))

    @unittest.skipUnless(shutil.which("ffmpeg"), "requires FFmpeg")
    def test_detect_off_center_gameplay_amid_colored_stream_graphics(self):
        opts = defaults()
        opts.up_to, opts.skip, opts.frames, opts.fps = True, 1, 10, 0
        ref = sequence([bytes(RGB_SIZE), bytes([128, 160, 224]) * (256 * 240)])
        with tempfile.TemporaryDirectory() as folder:
            opts.video = str(Path(folder, "stream.mkv"))
            command = ["ffmpeg", "-nostdin", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                       "-s", "256x240", "-r", "60", "-i", "pipe:0", "-vf",
                       "scale=512:480:flags=neighbor,pad=960:540:370:38:color=green",
                       "-c:v", "ffv1", "-pix_fmt", "bgr0", opts.video]
            subprocess.run(command, input=ref.picture(0) * 4 + ref.picture(1) * 2, check=True)
            measurement = discover(opts, ref, 1, View(opts))
            self.assertEqual(measurement["crop"], (370, 38, 512, 480))
            self.assertEqual(measurement["transition_video_frame"], 4)

    def test_directional_alternatives_keep_other_buttons_on_both_players(self):
        axes, repairs = replacements([0xc1, 0x3002])
        self.assertEqual(axes, [(0, 0xc0), (1, 0x3000)])
        self.assertEqual(sorted(repairs), [[p, q] for p in (1, 65, 129) for q in (2, 4098, 8194)])
        self.assertEqual(replacements([0xc0] * 4)[1], [])

    def test_edges_tolerate_small_displacements_and_respect_masks(self):
        self.assertEqual(population(0x030800ff), 11)
        def column(x):
            row = bytes(3 * x) + bytes([192]) * (3 * 24) + bytes(3 * (256 - 24 - x))
            return row * 240
        opts = defaults()
        edges = Edges(View(opts).mask)
        def features(x):
            return edges.neighborhood(edges.describe(column(x)))
        self.assertEqual(edges.distance(features(24), features(26)), 0)
        self.assertGreater(edges.distance(features(24), features(54)), 0)
        self.assertGreater(edges.distance(features(0), features(232)), 0)
        opts.ignore = [(0, 0, 80, 240)]
        edges = Edges(View(opts).mask)
        self.assertEqual(edges.distance(features(24), features(54)), 0)

    def test_steady_clock_and_local_timing_residuals(self):
        path, info = steady_path([None, 8, 9, 10, 68, 13], [0, 1, 2, 3, 4, 5], 12)
        self.assertEqual(info["reference_offset"], 7)
        self.assertEqual(info["within_one"], 4)
        self.assertEqual(path, [7, 8, 9, 10, 11, None])

    def test_calibration_restores_translated_scene_without_peeking_at_overlay(self):
        frame = screen(10)
        shifted = bytearray(RGB_SIZE)
        for y in range(240 - 3):
            src = y * 256 * 3
            dst = ((y + 3) * 256 + 2) * 3
            shifted[dst:dst + 254*3] = frame[src:src + 254*3]
        opts = defaults()
        opts.ignore = [[55, 124, 32, 22]]
        view = View(opts)
        fit = estimate(frame, shifted, view, 5)
        self.assertEqual(fit["offsets"], [2, 3, 2, 3])
        for y in range(124, 146):
            start = 3 * (y * 256 + 55)
            shifted[start:start + 96] = bytes([255] * 96)
        self.assertEqual(estimate(frame, shifted, view, 5), fit)
        masked = list(excluded(fit["offsets"], opts))
        self.assertIn([53, 121, 32, 22], masked)
        opts.ignore.extend(masked)
        image = Registered(sequence([shifted]), fit["offsets"]).picture(0)
        view = View(opts)
        self.assertEqual(view.extract(image), view.extract(frame))
        self.assertEqual(mapping(5, 2, -2), [2, 2, 2, 2, 2])

    def test_two_recordings_report_original_frames_and_times_without_a_rom(self):
        with tempfile.TemporaryDirectory() as folder:
            ref, src = Path(folder, "ref.rgb"), Path(folder, "src.rgb")
            ref.write_bytes(b"".join(screen(i) for i in range(90)))
            src.write_bytes(b"".join(screen(i) for i in range(12, 72, 2)))
            out, page_path = Path(folder, "out.json"), Path(folder, "out.html")
            cmd = [sys.executable, "-B", str(SENTAR), "compare", str(ref), str(src),
                   "--ref-raw", "--raw", "--ref-fps", "60", "--fps", "30",
                   "--ref-skip", "3", "--skip", "2", "--min-run", "20",
                   "--motion-window", "3", "--steady", "1",
                   "--review", str(page_path), "-o", str(out)]
            done = subprocess.run(cmd, timeout=30, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            result = json.loads(out.read_text())
            self.assertEqual(result["mode"], "compare")
            self.assertEqual(len(result["segments"]), 1)
            span = result["segments"][0]
            self.assertEqual((span["video_start"], span["video_end"]), (2, 29))
            self.assertEqual((span["reference_start"], span["reference_end"]), (16, 70))
            self.assertAlmostEqual(span["video_time_start"], 2 / 30)
            self.assertAlmostEqual(span["reference_time_start"], 16 / 60)
            self.assertNotIn("reference_pad", result["pictures"][0])
            self.assertNotIn("sampled_opposing_rows", span)
            self.assertIn("data:image/png", page_path.read_text())

    def test_holdout_masks_translated_edges(self):
        self.assertEqual(exclusion([0, 8, 7, 1], 2), [0, 6, 9, 5])
        self.assertEqual(exclusion([255, 239, 1, 1], 4), [251, 235, 5, 5])

    def test_challenge_counts_only_interior_blocks_and_visible_effects(self):
        spans = [dict(movie_start=1, movie_end=23), dict(movie_start=36, movie_end=46)]
        self.assertEqual(list(windows(spans, 12)), [[12], []])
        a, b = sequence([screen(0)]), sequence([screen(1)])
        view = View(defaults())
        def check(observed, trial):
            return measure([(0, 0, 0)], view, a, observed, trial, (0, 0))["gain"]
        self.assertIsNone(check(a, a))
        self.assertEqual(check(a, b), 1)
        self.assertEqual(check(b, b), -1)

    def test_track_proposals_do_not_edit_rows_before_retained_checkpoints(self):
        opts = defaults()
        opts.pads = [0, 1, 2]
        opts.previous_pad = 2
        track = Track(None, type("Screen", (), {"groups": [[]] * 8}), opts)
        self.assertEqual(track.held(), 2)
        track.pads = [0, 1, 1, 1, 2, 1]
        track.checkpoints.update(dict.fromkeys(range(2, 7)))
        self.assertIn((2, [2, 1, 1, 1, 1]), list(track.taps(6)))
        self.assertIn((3, [0, 2, 0, 1]), list(track.pairs(6)))
        for method in (track.proposals, track.taps, track.pivots, track.pairs, track.pauses,
                       track.pulses, track.slides, track.rolls, track.echoes):
            for i, pads in method(6):
                self.assertIn(i, track.checkpoints)
                self.assertEqual(len(pads) + i, 7)
                self.assertTrue(set(pads) <= set(opts.pads))

    def test_repair_can_reuse_a_tap_pair_before_a_long_quiet_interval(self):
        opts = defaults()
        opts.pads = [0, 1, 2, 3, 4]
        track = Track(None, type("Screen", (), {"groups": [[]] * 24}), opts)
        track.pads = [1, 0, 4, 4, 4, 0, 0, 1, 1, 1, 3, 2, 2, 2, 2]
        track.checkpoints.update(dict.fromkeys(range(16)))
        self.assertIn((3, [0] * 4 + [1, 0, 4, 3, 0, 4] + [0] * 3), list(track.echoes(15)))
        track.pads = [1, 1, 4, 4] + [0] * 11
        old = list(track.rolls(15, True))
        self.assertIn((1, [4, 0, 1] + [0] * 10 + [3, 3]), old)
        self.assertTrue(all(i + len(pads) == 16 for i, pads in old))

    def test_change_a_held_button_without_losing_later_changes(self):
        opts = defaults()
        opts.pads = list(range(8))
        track = Track(None, type("Screen", (), {"groups": [[]] * 16}), opts)
        track.pads = [0, 0] + [1] * 9 + [5, 0, 5, 1]
        track.checkpoints.update(dict.fromkeys(range(2, 16)))
        variants = list(track.chords(15))
        self.assertIn((2, [3] * 9 + [7, 2, 7, 3, 3]), variants)
        self.assertIn((2, [3] * 9 + [7, 7, 7, 3, 6]), variants)
        self.assertTrue(all(i >= 2 and i + len(pads) == 16 for i, pads in variants))
        self.assertIn((12, [5, 5, 6, 6]), list(track.filled(15)))
        self.assertIn((7, [0, 0, 1, 1, 5, 0, 5, 3, 3]), list(track.interruptions(15)))

    def test_rolling_proposals_respect_history_bounds_and_allowed_inputs(self):
        opts = defaults()
        opts.previous_pad = 0
        opts.pads = [0, 1, 2, 3, 0x80, 0x82, 0xc2, 0x201]
        rng = random.Random(1387)
        track = Track(None, type("Screen", (), {"groups": [[]] * 40}), opts)
        for size, first in ((0, 0), (1, 0), (6, 2), (18, 4), (22, 18), (32, 0), (39, 39)):
            track.pads = [rng.choice(opts.pads) for _ in range(size)]
            track.checkpoints.clear()
            track.checkpoints.update(dict.fromkeys(range(first, size + 1)))
            for proposals in track.methods(size):
                for start, trial in proposals:
                    self.assertIn(start, track.checkpoints)
                    self.assertEqual(len(trial) + start, size + 1)
                    self.assertTrue(set(trial) <= track.allowed)

    def test_counter_dropouts_and_gaps(self):
        self.assertEqual(list(resets([80, 81, 1, 2, 2, 4, 5, 0, 2, 4, 6, 8])), [2, 7])
        self.assertEqual(list(resets([0, 0, 2, 2, 4])), [0])
        for values in ([1, 1, 1, 1, 1], [8, 9, None, 11, 12], [31, 32, 33, 34, 35],
                       [0, 1, 2, 3], [51, 0, 1, 6, 7, 8]):
            self.assertEqual(list(resets(values)), [])
        self.assertEqual(by_counter([7, 8, 8, 10, None, 12]), [[0], [1, 2], [], [3], [4], [5]])
        for values in ([5, 4], [8, None], [None, 4], [0, 79]):
            with self.assertRaises(ValueError):
                by_counter(values)
        self.assertEqual(bridge([{}, {0: 1}, {}, {}, {2: 1}, {}], (1,)),
                         [[0, 1], [0], [0, 1, 2], [0, 1, 2], [2], [1, 2]])
        data, _ = profile(SENTAR / "examples" / "kryisu.json")
        clock = data["counter"]
        pic = bytearray(b"\xff" * RGB_SIZE)
        for n, value in enumerate([0, 1, 8, 9, 4]):
            for i in range(20):
                if (clock["templates"][value] >> i) & 1:
                    k = 3 * ((225 + i // 4) * 256 + 16 + n * 5 + i % 4)
                    pic[k:k+3] = bytes(3)
        self.assertEqual(counter(pic, clock), 1894)

    def test_counter_fit_is_local_to_the_measured_digits_and_preserves_strong_repeats(self):
        templates = list(range(10))
        bright = bytes([100, 202, 103, 211])
        self.assertEqual(candidates([bright, bright], templates)[0], (0, 55))
        self.assertEqual(candidates([bytes([80, 82, 78, 85])], templates), [])
        choices = [[(0, 1)], [(0, 1), (0.03, 2)], [(0, 3)], [(0, 3), (0.6, 4)], [(0, 5)]]
        values, fit = fit_counter(choices, [0, 1, 2, 3, 4], [1, 1, 3, 3, None], 55)
        self.assertEqual(values, [1, 2, 3, 3, 5])
        self.assertEqual(fit["changed"], 2)
        self.assertEqual(fit["temporal"], 1)
        self.assertEqual(fit["edits"][0], dict(video_frame=56, nearest=1, selected=2, strict=1))
        self.assertEqual(smooth([[(0, 8)], [], [(0, 10)]], [0, 1, 2]), [8, None, 10])
        self.assertEqual(smooth([[(0, 3)], [(0, 4), (0.03, 5)]], [0, 2]), [3, 5])
        with self.assertRaisesRegex(ValueError, "no continuous counter path"):
            smooth([[(0, 140)], [(0, 2)]], [0, 1])

    def test_local_disagreement_excludes_masks_and_allows_small_shift(self):
        shown = defaults()
        marked = bytearray(RGB_SIZE)
        for y in range(16, 24):
            start = 3 * (256 * y + 80)
            marked[start:start + 24] = b"\xff" * 24
        mask = interior(View(shown))
        self.assertEqual(contradiction(marked, bytes(RGB_SIZE), (0, 0), mask), (64, [80, 16]))
        self.assertEqual(contradiction(marked, marked, (2, 0), mask), (0, None))
        shown.ignore = [(80, 16, 8, 8)]
        mask = interior(View(shown))
        self.assertEqual(contradiction(marked, bytes(RGB_SIZE), (0, 0), mask), (0, None))

    def test_full_precision_error_matches_independent_scalar_counts(self):
        rng = random.Random(73)
        a = bytes(x for x in range(256) for _ in range(256))
        b = bytes(range(256)) * 256
        self.assertEqual(absolute(a, b), bytes(abs(i - j) for i, j in zip(a, b)))
        for size in (0, 3, 303, RGB_SIZE):
            a, b = rng.randbytes(size), rng.randbytes(size)
            diff = bytes(abs(i - j) for i, j in zip(a, b))
            self.assertEqual(absolute(a, b), diff)
            for tol in (0, 45, 255):
                bad = sum(max(diff[i:i + 3]) > tol for i in range(0, size, 3))
                self.assertEqual(count_outliers(a, b, tol, bad), bad)
                if bad:
                    self.assertIsNone(count_outliers(a, b, tol, bad - 1))

    def test_partial_tile_translation_matches_direct_calculation(self):
        opts = defaults()
        opts.shift, opts.ignore = 2, [(8, 7, 22, 17), (15, 8, 76, 44)]
        view = View(opts)
        a, b = screen(3), screen(7)
        cells = {}
        for i, keep in enumerate(view.mask):
            if keep:
                j = i + 256 - 2
                tile = i // 2048 * 32 + (i % 256) // 8
                cells.setdefault(tile, []).extend(abs(a[3*i+k] - b[3*j+k]) for k in range(3))
        metrics = view.metrics(a, b, (-2, 1), 26)
        score, block = max((sum(v)/len(v), k) for k, v in cells.items())
        self.assertEqual(metrics["worst_tile_mae"], round(score, 5))
        self.assertEqual(metrics["worst_tile_xy"], [block % 32 * 8, block // 32 * 8])
        self.assertEqual(metrics["mae"], round(sum(map(sum, cells.values())) / (3 * view.pixels), 5))

    def test_tile_bound_matches_scalar_with_sparse_dense_and_repeated_errors(self):
        rng = random.Random(11)
        opts = defaults()
        opts.ignore = [(9, 0, 30, 19), (23, 83, 233, 46), (64, 177, 128, 38)]
        opts.shift, opts.overscan = 1, 7
        frame = bytes([100]) * RGB_SIZE
        for bound in (0, 9, 28, 120, 255):
            opts.track = bound
            view = View(opts)
            target = view.extract(frame)
            for stride, value in ((1, 0), (1, 0), (4, 210), (800, 255), (12, 106), (3, 114)):
                source = bytearray(frame)
                for j in range(rng.randrange(stride), len(source), stride):
                    source[j] = value
                source = view.extract(source, 1, -1)
                fits = all(sum(abs(target[i] - source[i]) for lo, hi in spans
                               for i in range(lo, hi)) <= bound * size for _, spans, size in view.blocks)
                self.assertEqual(view.tiles_fit(target, source), fits, (bound, stride, value))

    def test_registration_can_reverse_an_apparent_direction_preference(self):
        opts = defaults()
        opts.shift = 1
        view = View(opts)
        frame = screen(41)
        shifted = frame[3:] + bytes(3)
        ref = sequence([frame])
        trial = measure([(0, 0, 0)], view, ref, ref, sequence([shifted]), (0, 0), vary_shift=True)
        self.assertEqual(trial["gain"], 1)
        self.assertEqual(trial["gain_range"], [-1, 1])

    def test_known_opening_with_intro_and_unobserved_first_input(self):
        ref = sequence([bytes(RGB_SIZE)] * 6 + [screen(7)] * 5)
        src = sequence([bytes(RGB_SIZE)] * 13 + [screen(7)] * 8, 30)
        result = locate(src, ref, "ntsc", View(defaults()))
        self.assertEqual(result["status"], "aligned")
        self.assertEqual(result["anchor_movie_frame"], 6)
        best = result["alternatives"][0]
        self.assertEqual((best["anchor_video_frame"], best["video_frame"], best["lead"]), (13, 16, 1))

    def test_timing_phase_is_relative_to_anchor_even_if_intro_was_trimmed(self):
        ref = sequence([bytes(RGB_SIZE)] * 6 + [screen(7)] * 5)
        # One video picture per 1.2 console rows, so a residual fraction
        # carries over from the anchor into the first inferred pictures.
        rate = float(region_fps("ntsc")) / 1.2
        for intro in (11, 12, 14):
            src = sequence([bytes(RGB_SIZE)] * intro + [screen(7)] * 12, rate)
            result = locate(src, ref, "ntsc", View(defaults()))
            best = result["alternatives"][0]
            self.assertEqual(best["video_frame"], intro + 4)
            self.assertEqual(best["lead"], 0)
            self.assertAlmostEqual(best["phase"], -0.2)
            take = sequence([screen(7)] * 6, rate)
            self.assertEqual(take.timeline("ntsc", best["phase"]), [[0], [1], [2], [3], [], [4], [5]])

    def test_repeated_anchors_and_static_controls(self):
        seq = [bytes(RGB_SIZE)] * 7 + [screen(0)] * 3
        ref = sequence(seq)
        view = View(defaults())
        result = locate(sequence(seq * 3), ref, "ntsc", view)
        self.assertEqual(result["status"], "ambiguous")
        self.assertEqual([r["video_frame"] for r in result["alternatives"]], [10, 20])
        still = sequence([screen(0)] * 20)
        self.assertEqual(locate(still, ref, "ntsc", view)["status"], "no_match")
        with self.assertRaisesRegex(ValueError, "no visible change"):
            locate(still, still, "ntsc", view)

    def test_scanner_finds_a_reordered_excerpt_at_half_rate(self):
        opts = defaults()
        video = [screen(i) for i in range(280)]
        indexes = [*range(150, 270, 2), *range(12, 132, 2)]
        capture = sequence([video[i] for i in indexes], 30)
        reference = sequence(video)
        info = dict(pads=[0] * len(video), region="ntsc", tas_sha256="abc")
        view = View(opts)
        result = scan(capture, reference, info, view, opts)
        self.assertEqual([r["movie_frame"] for r in result["pictures"]], indexes)
        self.assertEqual([(s["video_start"], s["video_end"]) for s in result["segments"]],
                         [(0, 59), (60, 119)])
        html = page(result, view, capture, reference)
        self.assertNotIn("__MODEL__", html)
        self.assertIn("data:image/png;base64", html)

    def test_scan_rejects_frozen_and_repeating_screens(self):
        opts = defaults()
        for pictures in ([screen(0)] * 60, [screen(3), screen(4)] * 30):
            same = sequence(pictures)
            report = scan(same, same, dict(pads=[0] * 60, region="ntsc"), View(opts), opts)
            self.assertEqual(report["status"], "no_segment")
            self.assertEqual(report["segments"], [])
            self.assertEqual(summarize(report["segments"]), {"spans": 0, "pictures": 0})

    def test_retrieval_averages_complete_unmasked_cells_only(self):
        light = random.Random(7519).randbytes(256 * 240)
        result = area(int.from_bytes(light, "little"))
        expected = bytearray()
        for y in range(0, 240, 4):
            for x in range(0, 256, 4):
                start = 256 * y + x
                expected.append((sum(light[start + i + 256*j] for i in range(4) for j in range(4)) + 8) // 16)
        self.assertEqual(result, expected)
        self.assertEqual(area(int.from_bytes(b"\xff" * len(light), "little")), b"\xff" * 3840)
        opts = defaults()
        opts.ignore = [(0, 0, 1, 1)]
        base = bytes(RGB_SIZE)
        index = Index(sequence([base]), View(opts), smooth=True)
        self.assertEqual(index.pixels, 3839)
        self.assertEqual(index.grid(b"\xff" * 3 + base[3:]), index.grid(base))

    def test_speed_fit_handles_bad_matches_and_declines_short_or_inconsistent_runs(self):
        for num, den in [(1, 2), (3, 4), (2, 1), (1, 1)]:
            pairs = [(j * den, 250 + j * num + (0 if j % 11 else 83)) for j in range(100)]
            fit = pace.estimate(pairs)
            self.assertEqual(fit["status"], "estimated")
            self.assertEqual(fit["speed"], num / den)
            self.assertEqual(fit["inliers"], 90)
        for pairs in ([], [(j, 1) for j in range(100)], [(j, j) for j in range(17)],
                      [(j, j if j < 40 else (j + 42) % 80) for j in range(80)]):
            self.assertEqual(pace.estimate(pairs)["status"], "inconclusive")
        self.assertEqual(pace.speed("3/4"), 0.75)

    def test_auto_speed_detects_a_half_speed_excerpt_and_keeps_video_times(self):
        opts = defaults()
        opts.speed, opts.smooth, opts.motion_window = "auto", True, 3
        opts.challenge = 0
        pictures = [screen(i) for i in range(76)]
        reference = sequence(pictures, 30)
        reference.origin = 45.0
        indices = [j // 2 + 3 for j in range(120)]
        capture = sequence([pictures[i] for i in indices], 30)
        capture.origin = 72.0
        info = dict(video_sha256="ref", settings=dict(skip=1350))
        report = scan(capture, reference, info, View(opts), opts)
        self.assertEqual(report["pace"]["status"], "estimated")
        self.assertEqual(report["pace"]["speed"], 0.5)
        self.assertEqual([p["reference_frame"] for p in report["pictures"]], [i + 1350 for i in indices])
        self.assertEqual(report["pictures"][0]["reference_time"], 45.1)
        self.assertEqual(report["pictures"][0]["video_time"], 72.0)
        self.assertEqual(report["segments"][0]["pictures"], 120)


class SentarSyncReplay(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.game = self.root / "cart.nes"
        self.game.write_bytes(sprite_rom())
        self.raw = self.root / "take.rgb"

    def invoke(self, name, pictures, *args, command=None, code=0):
        self.raw.write_bytes(b"".join(pictures))
        out = self.root / (name + (".json" if command else ".rnm"))
        cmd = [sys.executable, "-B", str(SENTAR)]
        if command:
            cmd.append(command)
        cmd += [str(self.game), str(self.raw), "--raw", "--ratnes", RATNES,
                "--progress", "0", "-o", str(out), *map(str, args)]
        done = subprocess.run(cmd, timeout=90, capture_output=True, text=True)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return json.loads(out.with_suffix(".json").read_text())

    def test_preroll_brackets_the_first_observation_in_full_and_compact_maps(self):
        pictures = frames(self.game, [0, 0, 1, 1, 0, 2, 2, 1])
        result = self.invoke("tail", pictures, "--skip", 2, "--start", 9, "--track", 0,
                             "--pads", ".,A,B", "--time", 2, 6)
        self.assertIsNone(result["timing"]["frame_range"])
        record = self.root / "compact.json"
        record.write_text(json.dumps(records.pack(result)))
        for name in ("compact", "tail"):
            replay = self.invoke("earlier_" + name, pictures, "--map", self.root / (name + ".json"),
                                 "--candidate", self.root / "tail.rnm", "--preroll", 2,
                                 "--track", 0, "--audit-clock", 2, "--time", 2, 6)
            self.assertEqual(replay["movie_sha256"], result["movie_sha256"])
            self.assertEqual(replay["pictures"][2:], result["pictures"])
            self.assertEqual(replay["timing"]["frame_range"], [4, 4])
            self.assertEqual(replay["clock_audit"]["ambiguous"], 0)
            self.assertEqual(replay["timing"]["clock_audit"]["mapped_range"], [4, 4])
            self.assertNotIn("same_raw", replay["mapping"])

    def test_verify_cues_also_check_the_unselected_predecessor_and_masked_pixels(self):
        pictures = frames(self.game, [0, 0, 1, 1, 0, 2, 2, 1])
        result = self.invoke("cue", pictures, "--skip", 2, "--start", 9, "--track", 0,
                             "--pads", ".,A,B", "--time", 2, 6, "--ignore", "0,152,256,32")
        self.assertIsNone(result["timing"]["frame_range"])
        output = self.root / "validation.json"
        review = self.root / "validation.html"
        cmd = [sys.executable, "-B", str(SENTAR), "verify", str(self.game), str(self.raw),
               str(self.root / "cue.rnm"), "--ratnes", RATNES, "--cues", "0,152,256,32", "0,152,256,32"]
        bad = subprocess.run(cmd + ["--cue-window", "0"], timeout=90, capture_output=True, text=True)
        self.assertEqual(bad.returncode, 2)
        self.assertIn("--cue-window", bad.stderr)
        check = subprocess.run(cmd + ["-o", str(output), "--review", str(review)], timeout=90,
                               capture_output=True, text=True)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        saved = json.loads(output.read_text())
        self.assertEqual(saved["cue_audit"]["start"]["rows"], [9])
        self.assertEqual(saved["cue_audit"]["end"]["rows"], [13])
        self.assertEqual(saved["cue_audit"]["interval"]["frames"], 4)
        self.assertEqual(interval(saved, 2, 6)["cue_audit"]["interval"]["frames"], 4)
        self.assertNotIn("cue_audit", interval(saved, 3, 6))
        self.assertIn("cue_patches", review.read_text())
        self.assertNotIn("data:image", output.read_text())
        for mark in ("start", "end"):
            self.assertRegex(saved["cue_audit"][mark]["after_rgb_sha256"], r"^[0-9a-f]{64}$")
        template = json.loads(output.read_bytes())
        template["marks"] = []
        source = self.root / "unmarked.json"
        source.write_text(json.dumps(template))
        target = self.root / "found.json"
        locate_cmd = cmd[:cmd.index("--cues")] + ["--record", str(source), "--cues-from", str(output)]
        auto = subprocess.run(locate_cmd + ["-o", str(target)], timeout=90, capture_output=True, text=True)
        self.assertEqual(auto.returncode, 0, auto.stdout + auto.stderr)
        timing = json.loads(target.read_text())
        self.assertEqual(timing["marks"], [2, 6])
        self.assertEqual(timing["location"]["status"], "unique")
        template["cue_audit"]["end"]["after_rgb_sha256"] = "a" * 64
        wrong = self.root / "other.json"
        wrong.write_text(json.dumps(template))
        unresolved = self.root / "unknown.json"
        args = cmd[:cmd.index("--cues")] + ["--cues-from", str(wrong), "-o", str(unresolved)]
        missing = subprocess.run(args, timeout=90, capture_output=True, text=True)
        self.assertEqual(missing.returncode, 1, missing.stdout + missing.stderr)
        failed = json.loads(unresolved.read_text())
        self.assertEqual(failed["marks"], [])
        self.assertEqual(failed["location"]["status"], "no_match")
        self.assertNotIn("cue_audit", failed)

    def test_track_through_a_replayed_patch_truncates_the_capture_and_verifies_independently(self):
        pictures = frames(self.game, [0] * 10)
        box = [0, 152, 256, 32]
        opts = defaults()
        opts.track = 0
        view = onset.area(opts, box)
        before = dict(box=box, after_rgb_sha256=onset.signature(view, pictures[2]))
        after = dict(box=box, after_rgb_sha256=onset.signature(view, pictures[6]))
        template = self.root / "template.json"
        template.write_text(json.dumps(dict(cue_audit=dict(start=before, end=after))))
        args = ["--skip", 2, "--start", 9, "--track", 0, "--pads", ".", "--through", template,
                "--ignore", "0,152,256,32", "--audit-clock", 2]
        review = self.root / "cut.html"
        result = self.invoke("cut", pictures, *args, "--review", review)
        self.assertEqual(result["status"], "replayed")
        self.assertEqual(result["through"]["match"]["video_frame"], 6)
        self.assertEqual(result["through"]["match"]["movie_frame"], 13)
        self.assertTrue(result["location"]["aligned"])
        self.assertEqual(result["location"]["marks"], [2, 6])
        self.assertEqual(result["timing"]["movie_frames"], 4)
        self.assertTrue(result["through"]["timed"])
        self.assertNotIn("cue_patches", result)
        self.assertIn('"cue_patches":', review.read_text())
        self.assertEqual((result["picture_count"], result["available_pictures"]), (5, 8))
        self.assertNotEqual(result["capture_sha256"], result["available_sha256"])
        self.assertEqual(result["clock_audit"]["pictures"], 5)
        cmd = [sys.executable, "-B", str(SENTAR), "verify", str(self.game), str(self.raw),
               str(self.root / "cut.rnm"), "--ratnes", RATNES, "--cues-from", str(template)]
        replay = subprocess.run(cmd, timeout=90, capture_output=True, text=True)
        self.assertEqual(replay.returncode, 0, replay.stdout + replay.stderr)
        self.assertIn("Selected video pictures 2 and 6", replay.stdout)
        # Tracking can still stop when the start's left neighbor was lost.
        changed = pictures.copy()
        changed[1] = changed[2]
        no_start = self.invoke("nostart", changed, *args)
        self.assertIsNotNone(no_start["through"]["match"])
        self.assertFalse(no_start["location"]["aligned"])
        self.assertNotIn("timing", no_start)
        # A matching patch in the replay alone cannot end the search.
        pictures[6] = pictures[5]
        no_cut = self.invoke("nocut", pictures, *args, code=1)
        self.assertIsNone(no_cut["through"]["match"])
        self.assertEqual(no_cut["picture_count"], 8)

    def test_verify_can_save_and_independently_recheck_a_fitted_clock(self):
        # The moving clock sprite is hidden throughout tracking. One
        # duplicate picture and a later gap cancel out in the video length.
        clean = frames(self.game, [0] * 8)
        sample = [0, 1, 2, 2, 3, 4, 6, 7]
        pictures = [clean[j] for j in sample]
        self.invoke("untimed", pictures, "--start", 7, "--track", 0, "--pads", ".",
                    "--ignore", "0,152,256,32", "--time", 1, 5)
        movie = self.root / "untimed.rnm"
        original = movie.read_bytes(), movie.with_suffix(".json").read_bytes()
        cmd = [sys.executable, "-B", str(SENTAR), "verify", str(self.game), str(self.raw),
               str(movie), "--ratnes", RATNES, "--holdout", "0,152,256,32"]
        fitted, audit = self.root / "fitted.json", self.root / "audit.json"
        args = cmd + ["--fit-clock", str(fitted), "-o", str(audit)]
        missing = subprocess.run(args, timeout=90, capture_output=True, text=True)
        self.assertEqual(missing.returncode, 2)
        self.assertIn("--audit-clock", missing.stderr)
        check = subprocess.run(args + ["--audit-clock", "1"], timeout=90, capture_output=True, text=True)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        before = json.loads(audit.read_bytes())
        after = json.loads(fitted.read_bytes())
        self.assertEqual(before["holdout"]["failed"], 3)
        self.assertEqual(before["changes"], [[0, 7]])
        self.assertEqual(after["clock_fit"]["moved"], 3)
        self.assertEqual(after["clock_fit"]["original_measurements_sha256"], before["measurements_sha256"])
        self.assertNotIn("clock_audit", after)
        self.assertNotIn("holdout", after)
        self.assertEqual([r for _, r in records.positions(after)], [j + 7 for j in sample])
        self.assertEqual(interval(after, *after["marks"])["movie_frames"], 3)
        self.assertEqual((movie.read_bytes(), movie.with_suffix(".json").read_bytes()), original)
        again = subprocess.run(cmd + ["--record", str(fitted)], timeout=90, capture_output=True, text=True)
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        self.assertIn("8/8 pictures", again.stdout)

    def test_verify_scores_masked_region_after_a_successful_replay(self):
        pictures = frames(self.game, [0, 0, 1, 1, 0, 2, 2, 1])
        changed = bytearray(pictures[4])
        at = 3 * (154 * 256 + 60)
        changed[at] ^= 255
        pictures[4] = bytes(changed)
        self.invoke("hidden", pictures, "--start", 7, "--track", 0, "--pads", ".,A,B",
                    "--ignore", "0,152,256,32")
        cmd = [sys.executable, "-B", str(SENTAR), "verify", str(self.game), str(self.raw),
               str(self.root / "hidden.rnm"), "--ratnes", RATNES, "--holdout", "55,152,10,8",
               "--holdout", "0,152,5,5", "--audit-clock", "2"]
        output, review = self.root / "held.json", self.root / "held.html"
        check = subprocess.run(cmd + ["-o", str(output), "--review", str(review)], timeout=90,
                               capture_output=True, text=True)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        saved = json.loads(output.read_text())["holdout"]
        self.assertEqual((saved["failed"], saved["minimum_failed"]), (1, 1))
        self.assertEqual([v["intervals"] for v in saved["regions"]], [[[4, 4]], []])
        self.assertIn('"holdout_examples"', review.read_text())
        self.assertNotIn("data:image", output.read_text())
        fitted = self.root / "no-fit.json"
        failed = subprocess.run(cmd + ["--fit-clock", str(fitted)], timeout=90, capture_output=True, text=True)
        self.assertEqual(failed.returncode, 1, failed.stdout + failed.stderr)
        self.assertIn("No fitted check saved", failed.stdout)
        self.assertFalse(fitted.exists())

    def test_verify_recomputes_a_retimed_replay_and_checks_the_record(self):
        clean = frames(self.game, [1] * 4 + [2] * 4 + [0] * 4)
        pictures = [bytes(RGB_SIZE)] + [clean[j] for j in (0, 1, 2, 2, 3, 4, 6, 7, 8, 9, 10, 11)]
        self.invoke("source", pictures, "--start", 7, "--skip", 1, "--pads", ".,A,B", "--jitter", 1,
                    "--metric", "luma", "--track", 0, "--pixel-limit", 0, "--time", 2, 6)
        copy = self.root / "check.json"
        review = self.root / "check.html"
        movie = self.root / "source.rnm"

        def check(*args, error=None):
            cmd = [sys.executable, "-B", str(SENTAR), "verify", str(self.game), str(self.raw),
                   str(movie), "--ratnes", RATNES, *map(str, args)]
            done = subprocess.run(cmd, timeout=90, capture_output=True, text=True)
            self.assertEqual(done.returncode, 2 if error else 0, done.stdout + done.stderr)
            self.assertIn(error or "Verified 19 movie rows and 12 video measurements", done.stderr + done.stdout)
            return done.stdout

        self.assertIn("4 source picture intervals", check("-o", copy))
        original = json.loads(copy.read_text())
        self.assertEqual(original["changes"], [[1, 7], [4, 9], [7, 13]])
        self.assertEqual(original["marks"], [2, 6])
        audited = self.root / "audited.json"
        self.assertIn("All ordered placements", check("--audit-clock", 2, "--time", 2, 7, "-o", audited))
        compared = self.invoke("hard_check", pictures, "--map", copy, "--candidate", movie, "--metric", "luma",
                               "--track", 0, "--pixel-limit", 0, "--audit-clock", 2, "--time", 2, 7)
        record = json.loads(audited.read_text())
        self.assertEqual(record["clock_audit"], compared["clock_audit"])
        self.assertEqual(record["marks"], [2, 7])
        self.assertEqual(interval(record, 2, 7)["clock_audit"], compared["timing"]["clock_audit"])
        trial = self.root / "tampered.json"
        for key, error in (("replay_chain_sha256", "replay_chain_sha256"), ("rom_sha256", "rom_sha256"),
                           ("capture_sha256", "decoded RGB"), ("measurements_sha256", "measurements")):
            trial.write_text(json.dumps(dict(original, **{key: "f"*64})))
            check("--record", trial, "--review", review, error=error)
            self.assertFalse(review.exists())
        trial.write_text(json.dumps(dict(original, changes=[[1, 7]])))
        check("--record", trial, error="fresh replay")
        check("--record", copy, "--review", review)
        self.assertIn("timing", review.read_text())
        replay = self.invoke("from_compact", pictures, "--map", copy, "--candidate", movie)
        self.assertTrue(replay["mapping"]["same_raw"])
        short = self.invoke("within_compact", pictures, "--map", copy, "--candidate", movie,
                            "--skip", 3, "--frames", 6)
        self.assertEqual(replay["pictures"][2:8], short["pictures"])
        lines = movie.read_bytes().splitlines(keepends=True)
        lines[-7] = b"f . ........ ........\n"
        movie.write_bytes(b"".join(lines))
        check("--record", copy, error="tas_sha256")
        self.raw.write_bytes(self.raw.read_bytes() + bytes(RGB_SIZE))
        check("--record", copy, error="different video")

    def test_automatic_sync_and_independent_rnm_replay(self):
        keys = [0]*16 + [1, 2, 1, 2, 0]
        take = [bytes(RGB_SIZE)]*5 + frames(self.game, keys, start=0)
        sync = self.invoke("sync", take, "--boot", ".:16", "--anchor", 12, command="sync")
        self.assertEqual(sync["alternatives"][0]["video_frame"], 21)
        result = self.invoke("solve", take, "--boot", ".:16", "--sync", 31, "--frames", 5,
                             "--anchor", 12, "--pads", ".,A,B", "--exhaustive", 0)
        self.assertEqual(result["synchronization"]["anchor_movie_frame"], 12)
        self.assertEqual(result["start_frame"], 16)
        self.assertEqual(result["summary"]["exact_pictures"], 5)
        self.assertEqual(result["pictures"][0]["video_frame"], 21)
        self.assertEqual(result["inputs"][0]["pad"], ".......A")
        checked = self.invoke("checked", take, "--candidate", self.root / "solve.rnm",
                              "--start", 16, "--sync", 31, "--frames", 5, "--anchor", 12)
        self.assertEqual(result["movie_sha256"], checked["movie_sha256"])
        edges = self.invoke("edges", take, "--boot", ".:16", "--sync", 31, "--frames", 5,
                            "--anchor", 12, "--pads", ".,A,B", "--calibrate", 4,
                            "--metric", "edges", "--review", self.root / "edge.html")
        self.assertEqual(edges["synchronization"]["calibration"]["offsets"], [0, 0, 0, 0])
        self.assertEqual(edges["summary"]["exact_pictures"], 5)
        self.assertEqual(edges["movie_sha256"], result["movie_sha256"])

    def test_trim_invisible_direction_and_preserve_the_real_picture_chain(self):
        self.game.write_bytes(sprite_rom(two_players=True))
        take = frames(self.game, [130] * 36)
        prior = self.invoke("right-b", take, "--start", 7, "--track", 0, "--pads", "RB")
        result = self.invoke("short", take, "--start", 7, "--candidate", self.root / "right-b.rnm",
                             "--trim-holds", 12, "--rest-pads", ".,B", "--review", self.root / "trim.html")
        self.assertEqual(result["history_scope"], "hold_variants")
        self.assertNotEqual(prior["movie_sha256"], result["movie_sha256"])
        self.assertEqual(prior["replay_chain_sha256"], result["replay_chain_sha256"])
        self.assertEqual(prior["pictures"], result["pictures"])
        self.assertEqual(result["holds"]["changed"], 36)
        self.assertEqual(result["inputs"][0]["possible"], ["......B.", "R.....B."])
        self.assertEqual(result["inputs"][0]["common"], "?.....B.")
        self.assertEqual(result["inputs"][0]["pad"], "......B.")

    def test_extend_rechecks_the_seam_and_rejects_changed_sources(self):
        keys = [1] * 4 + [2] * 4 + [0] * 4 + [2, 1]
        take = frames(self.game, keys)
        prior = self.invoke("first", take, "--start", 7, "--track", 0, "--pads", ".,A,B",
                            "--metric", "luma", "--frames", 9, "--rewind", 12, "--pixel-limit", 0)
        path = self.root / "next.rnm"
        cmd = [sys.executable, "-B", str(SENTAR), str(self.game), str(self.raw),
               "--ratnes", RATNES, "--extend", str(self.root / "first.json"),
               "--resume", "4", "--max-trials", "900", "-o", str(path)]

        def run(extra=(), error=None):
            done = subprocess.run(cmd + list(extra), timeout=90, capture_output=True, text=True)
            self.assertEqual(done.returncode, 2 if error else 0, done.stdout + done.stderr)
            if error:
                self.assertIn(error, done.stderr)
                self.assertFalse(path.exists())

        alternate = self.root / "wrong.rnm"
        alternate.write_bytes((self.root / "first.rnm").read_bytes() + b"f . ........ ........\n")
        run(["--prefix", str(alternate)], error="different prefix movie")
        self.raw.write_bytes(b"".join(take[1:]))
        run(error="exact video")
        self.raw.write_bytes(b"".join(take))
        run()
        report = json.loads(path.with_suffix(".json").read_text())
        self.assertEqual(report["start_frame"], 12)
        self.assertEqual(report["continuation"]["movie_sha256"], prior["movie_sha256"])
        self.assertEqual(report["settings"]["skip"], 5)
        self.assertEqual(report["settings"]["max_trials"], 900)
        self.assertEqual(report["settings"]["rewind"], 12)
        self.assertEqual(report["pictures"][:4], prior["pictures"][-4:])
        self.assertEqual(report["summary"]["exact_pictures"], 9)
        self.assertEqual(report["search"]["resumed"], 4)
        combined = self.invoke("again", take, "--extend", self.root / "first.json", "--extend",
                               self.root / "next.json", "--resume", 12)
        self.assertEqual(combined["start_frame"], 9)
        self.assertEqual(combined["continuation"]["previous_pictures"], 12)
        self.assertEqual(len(combined["continuation"]["reports"]), 2)
        self.assertEqual(combined["settings"]["max_trials"], 900)
        self.assertEqual(combined["movie_sha256"], report["movie_sha256"])

    def test_menu_fit_and_sync_replay_actual_prefix_and_leave_the_source_unchanged(self):
        opening = [0] * 10 + [8] + [0] * 9
        keys = [1, 1, 2, 2, 0]
        take = frames(self.game, opening + keys, start=0)
        self.invoke("pilot", take[20:], "--boot", ".:10,T,.:9", "--track", 0, "--pads", ".,A,B")
        movie = self.root / "pilot.rnm"
        original = movie.read_bytes()
        result = self.invoke("fit-menu", take, "--candidate", movie, "--start", 20, "--anchor", 16,
                             "--fit-menu", 2, "--sync", 25, "--frames", 5, "--review", self.root / "menu.html")
        self.assertEqual(movie.read_bytes(), original)
        self.assertEqual((self.root / "fit-menu.rnm").read_bytes(), original)
        self.assertEqual(result["pictures"][0]["video_frame"], 20)
        self.assertEqual(result["summary"]["exact_pictures"], 5)
        self.assertEqual(result["menu_fit"]["tied_presses"], [8, 9, 10, 11, 12])
        self.assertEqual(result["menu_fit"]["press"], 10)
        self.assertTrue(all(q["same_raw"] for q in result["menu_fit"]["attempts"]))
        self.assertIn("tied_presses", (self.root / "menu.html").read_text())

    def test_menu_pilot_hypothesis_is_fitted_without_an_input_movie_and_can_be_revised(self):
        opening = [0] * 10 + [8] + [0] * 9
        keys = [1] * 15 + [2, 2, 0]
        take = frames(self.game, opening + keys, start=0)
        result = self.invoke("pilot-fit", take, "--boot", ".:10,T,.:9", "--sync", 38,
                             "--anchor", 16, "--frames", 18, "--fit-menu", 2,
                             "--metric", "luma", "--pixel-limit", 0, "--pads", ".,A,B", "--track", 0)
        self.assertEqual(result["menu_fit"]["pilot"],
                         dict(steps=18, hold=".......A", tied=[".......A"], tested=3))
        self.assertEqual(result["menu_fit"]["press"], 10)
        self.assertEqual(result["summary"]["exact_pictures"], 18)
        self.assertEqual(result["inputs"][-2]["pad"], "......B.")
        self.assertEqual(result["inputs"][-1]["pad"], "........")

    def test_menu_cues_retain_the_original_anchor_and_the_full_set_of_ties(self):
        take = frames(self.game, [0] * 10 + [8] + [0] * 9 + [1] * 5, start=0)
        result = self.invoke("cuts", take, "--boot", ".:10,T,.:9", "--sync", 25, "--anchor", 16,
                             "--menu-cues", "--fit-menu", 2, "--frames", 5, "--pads", ".,A", "--track", 0)
        self.assertEqual(result["menu_fit"]["cues"], result["synchronization"]["menu_cues"])
        self.assertEqual(len(result["menu_fit"]["cues"]), 2)
        self.assertEqual(result["menu_fit"]["tied_presses"], [8, 9, 10, 11, 12])
        self.assertEqual(result["menu_fit"]["anchor"], 16)
        self.assertEqual(result["summary"]["exact_pictures"], 5)

    def test_menu_audit_retains_candidate_and_uses_the_fixed_picture_map(self):
        take = frames(self.game, [0] * 10 + [8] + [0] * 9 + [1, 1, 2, 2, 0], start=0)[20:]
        self.invoke("before", take, "--boot", ".:10,T,.:9", "--track", 0, "--pads", ".,A,B")
        movie = self.root / "before.rnm"
        original = movie.read_bytes()
        args = ["--candidate", movie, "--map", self.root / "before.json", "--track", 0,
                "--anchor", 16, "--audit-menu", 2]
        result = self.invoke("after", take, *args, "--review", self.root / "timings.html")
        self.assertEqual(result["menu_audit"]["status"], "complete")
        self.assertEqual(sorted(result["menu_audit"]["fits"]), [8, 9, 11, 12])
        self.assertTrue(all(row["same_raw"] for row in result["menu_audit"]["attempts"]))
        self.assertIn('"menu_audit"', (self.root / "timings.html").read_text())
        short = self.invoke("limited", take, *args, "--max-trials", 1)
        self.assertEqual(short["menu_audit"]["status"], "trial_limit")
        self.assertEqual(short["menu_audit"]["unresolved"], 4)
        for stem in ("before", "after", "limited"):
            self.assertEqual((self.root / (stem + ".rnm")).read_bytes(), original)

    def test_luma_tracking_replays_color_distortion_with_independent_rgb_metrics(self):
        keys = [0, 1, 1, 2, 2, 0]
        take = [bytearray(frame) for frame in frames(self.game, keys)]
        for rgb in take:
            rgb[:24*8] = b"\0\0\x20" * 64
        recovered = self.invoke("luma", take, "--start", 7, "--metric", "luma", "--track", 5,
                                "--pads", ".,A,B", "--review", self.root / "luma.html")
        self.assertEqual(recovered["settings"]["metric"], "luma")
        self.assertEqual(recovered["summary"]["exact_pictures"], 0)
        self.assertGreater(recovered["summary"]["worst_tile_mae"], recovered["summary"]["worst_luma_mae"])
        self.assertEqual([r["pad"] for r in recovered["inputs"]],
                         ["........", ".......A", ".......A", "......B.", "......B.", "........"])
        self.assertIn("worst_luma_mae", (self.root / "luma.html").read_text())

    def test_one_damaged_line_replays_but_two_stop_the_search(self):
        take = [bytearray(frame) for frame in frames(self.game, [0, 1, 1, 2, 2, 0])]
        take[1][0:48] = b"\xff" * 48
        take[4][3:54] = b"\xff" * 51
        common = ["--start", 7, "--metric", "luma", "--pixel-limit", 48, "--bad-lines", 1]
        opts = [*common, "--track", 40, "--pads", ".,A,B"]
        result = self.invoke("lines", take, *opts, "--review", self.root / "lines.html")
        check = dict(limit=48, allowed=1, affected=2, maximum=1, violations=0)
        self.assertEqual(result["summary"]["line_check"], check)
        self.assertEqual(result["summary"]["exact_pictures"], 4)
        self.assertEqual(result["pictures"][1]["over_limit_lines"], [0])
        self.assertIn("over_limit_lines", (self.root / "lines.html").read_text())
        take[4][768*8:768*8+3] = b"\xff" * 3
        result = self.invoke("two", take, *opts, "--keep-prefix", code=3)
        self.assertEqual(result["picture_count"], 4)
        checked = self.invoke("diagnose", take, *common, "--candidate", self.root / "lines.rnm")
        self.assertEqual(checked["summary"]["line_check"], dict(check, maximum=2, violations=1))
        self.assertEqual(checked["pictures"][4]["over_limit_lines"], [0, 8])

    def test_direction_audit_replays_the_companion_and_withholds_it_on_cutoff(self):
        from hashlib import sha256

        self.game.write_bytes(sprite_rom(delayed=True))
        take = frames(self.game, [192] * 3)
        args = ["--start", 7, "--pads", "RL", "--track", 0, "--audit-opposites"]
        result = self.invoke("paired", take, *args, "--review", self.root / "paired.html")
        audit = result["direction_audit"]
        self.assertEqual(audit["source_rows"], [7, 8, 9])
        self.assertEqual(audit["required_rows"], [7, 8])
        self.assertEqual((audit["histories"], audit["minimum_rows"]), ("4", 2))
        self.assertTrue(audit["all_raw_equal"])
        self.assertFalse(audit["same_final_state"])
        companion = self.root / "paired.reduced.rnm"
        self.assertEqual(sha256(companion.read_bytes()).hexdigest(), audit["movie_sha256"])
        checked = self.invoke("checked", take, "--start", 7, "--candidate", companion)
        self.assertEqual(checked["replay_chain_sha256"], result["replay_chain_sha256"])
        self.assertIn("direction-count", (self.root / "paired.html").read_text())
        limited = self.invoke("capped", take, "--start", 7, "--candidate", self.root / "paired.rnm",
                              "--audit-opposites", "--max-trials", 1, code=3)
        self.assertEqual(limited["direction_audit"]["status"], "trial_limit")
        self.assertNotIn("minimum_rows", limited["direction_audit"])
        self.assertFalse((self.root / "capped.reduced.rnm").exists())

    def test_resume_revises_only_the_requested_tail_and_checks_new_observations(self):
        prior = frames(self.game, [1, 2, 2, 2])
        self.invoke("seed", prior, "--start", 7, "--pads", "A,B", "--track", 0)
        old = self.root / "seed.rnm"
        original = old.read_bytes()
        updated = frames(self.game, [1, 2, 1, 2, 1, 0])
        result = self.invoke("extended", updated, "--skip", 2, "--prefix", old, "--resume", 2,
                             "--track", 0, "--pads", ".,A,B", "--review", self.root / "extended.html")
        self.assertEqual((result["start_frame"], result["summary"]["exact_pictures"]), (9, 4))
        self.assertEqual(result["search"]["resumed"], 2)
        self.assertEqual(result["search"]["revised"], 1)
        self.assertEqual([r.get("previous_pad") for r in result["inputs"]],
                         ["......B.", "......B.", None, None])
        self.assertIn('"overlap": {"resumed": 2, "revised": 1}', (self.root / "extended.html").read_text())
        self.assertEqual([r["pad"] for r in result["inputs"]],
                         [".......A", "......B.", ".......A", "........"])
        self.assertEqual(old.read_bytes(), original)
        new = (self.root / "extended.rnm").read_bytes().splitlines()
        self.assertEqual(new[:-4], original.splitlines()[:-2])
        checked = self.invoke("extended_check", updated, "--candidate", self.root / "extended.rnm",
                              "--start", 7)
        self.assertEqual(checked["summary"]["exact_pictures"], 6)
        # A failed prior guess must be undone before retrying the ordinary hold.
        hold = frames(self.game, [1] * 6)
        retry = self.invoke("hold", hold, "--skip", 1, "--prefix", old, "--resume", 3,
                            "--track", 0, "--pads", "A,B")
        self.assertEqual((retry["search"]["trials"], retry["search"]["revised"]), (8, 3))
        self.assertEqual(retry["summary"]["exact_pictures"], 5)
        for i, args in enumerate([["--resume", 99], ["--resume", 2, "--pads", "A"],
                                  ["--resume", 1, "--start", 9], ["--resume", 7]]):
            cmd = [sys.executable, "-B", str(SENTAR), str(self.game), str(self.raw), "--raw",
                   "--prefix", str(old), "--ratnes", RATNES, "--track", "0", *map(str, args),
                   "-o", str(self.root / f"wrong{i}.rnm")]
            done = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            self.assertEqual(done.returncode, 2, done.stdout + done.stderr)

    def test_tracking_drops_and_repeats_with_a_bound_and_checked_replay(self):
        keys = [0] * 4 + [2] * 8 + [1] * 7 + [2] * 8
        source = frames(self.game, keys)
        mapping = [*range(8), 7, *range(8, 14), *range(16, 24), 23, *range(24, 27)]
        take = [source[j] for j in mapping]
        result = self.invoke("slips", take, "--start", 7, "--track", 0, "--jitter", 1,
                             "--pads", ".,A,B", "--time", 1, 15, "--review", self.root / "slips.html")
        self.assertEqual(result["slips"], 4)
        self.assertEqual(result["timing"]["frame_range"], [13, 15])
        self.assertEqual(result["timing"]["clock_correction"],
                         dict(events=2, steps=3, net=1, nominal_frames=14))
        self.assertEqual([p["movie_frame"] for p in result["pictures"]], [j + 7 for j in mapping])
        self.assertEqual(result["summary"]["exact_pictures"], len(mapping))
        self.assertEqual(result["summary"]["missing_pictures"], 2)
        self.assertEqual(result["summary"]["repeated_pictures"], 2)
        self.assertEqual([(e["video_frame"], e["movie_frame"], e["shift"], e["drift"])
                          for e in result["search"]["clock_edits"]], [(8, 14, -1, -1), (15, 23, 2, 1), (23, 30, -1, 0)])
        self.assertIn('"clock_edits":', (self.root / "slips.html").read_text())
        checked = self.invoke("steady", source, "--start", 7, "--candidate", self.root / "slips.rnm")
        self.assertEqual(checked["summary"]["exact_pictures"], len(source))
        partial = self.invoke("no_slips", take, "--start", 7, "--track", 0, "--pads", ".,A,B",
                              "--keep-prefix", code=3)
        self.assertEqual(partial["picture_count"], 8)

    def test_reuse_a_checked_alignment_without_reusing_the_inputs(self):
        keys = [1] * 4 + [2] * 4 + [0] * 4
        clean = frames(self.game, keys)
        take = [bytes(RGB_SIZE)] + [clean[j] for j in (0, 1, 2, 2, 3, 4, 6, 7, 8, 9, 10, 11)]
        prior = self.invoke("timing", take, "--start", 7, "--skip", 1, "--track", 0,
                            "--jitter", 1, "--pads", ".,A,B")
        mapping = self.root / "timing.json"
        candidate = self.root / "timing.rnm"
        full = self.invoke("reuse", take, "--map", mapping, "--candidate", candidate)
        self.assertEqual(full["summary"]["exact_pictures"], 12)
        self.assertTrue(full["mapping"]["same_raw"])
        self.assertEqual(full["movie_sha256"], prior["movie_sha256"])
        self.assertEqual(full["pictures"], prior["pictures"])
        # Change a single unobserved picture. The video still agrees and
        # the complete chain must now disagree with the original chain.
        edited = self.root / "alternate.rnm"
        lines = candidate.read_bytes().splitlines(keepends=True)
        lines[-7] = b"f . ........ ........\n"
        edited.write_bytes(b"".join(lines))
        other = self.invoke("in_gap", take, "--map", mapping, "--candidate", edited)
        self.assertFalse(other["mapping"]["same_raw"])
        self.assertEqual(other["summary"]["exact_pictures"], 12)
        part = self.invoke("submap", take, "--map", mapping, "--skip", 4, "--frames", 6,
                           "--prefix", candidate, "--track", 0, "--pads", ".,A,B")
        self.assertNotIn("same_raw", part["mapping"])
        self.assertEqual(part["pictures"], prior["pictures"][3:9])
        self.assertEqual(part["start_frame"], 9)
        for n, extra in enumerate([["--jitter", 1], ["--start", 2], ["--frames", 99]]):
            cmd = [sys.executable, "-B", str(SENTAR), str(self.game), str(self.raw), "--raw",
                   "--map", str(mapping), "--candidate", str(candidate), "--ratnes", RATNES, *map(str, extra),
                   "-o", str(self.root / f"wrong-map{n}.rnm")]
            done = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            self.assertEqual(done.returncode, 2, done.stdout + done.stderr)

    def test_input_change_and_a_missing_picture_can_coincide(self):
        take = frames(self.game, [1] * 4 + [2] * 5)
        result = self.invoke("jump", take[:3] + take[4:], "--start", 7, "--track", 0,
                             "--jitter", 1, "--pads", "A,B")
        self.assertEqual(result["summary"]["exact_pictures"], 8)
        self.assertEqual(result["summary"]["missing_pictures"], 1)
        self.assertEqual([r["pad"] for r in result["inputs"]], [".......A"] * 4 + ["......B."] * 5)
        self.assertEqual(result["search"]["clock_edits"][0]["movie_frame"], 11)

    def test_join_rechecks_the_prefix_and_takes_the_newer_clock_at_the_seam(self):
        source = frames(self.game, [1] * 4 + [2] * 8)
        take = [source[j] for j in (0, 1, 2, 2, 3, 4, 5, 7, 8, 9, 10, 11)]
        args = ["--track", 0, "--jitter", 1, "--pads", "A,B"]
        first = self.invoke("start", take, "--start", 7, "--frames", 7, *args)
        self.assertEqual(len(first["inputs"]), 6)
        second = self.invoke("continue", take, "--skip", 5, "--prefix", self.root / "start.rnm",
                             "--resume", 2, *args)
        prior = self.root / "start.json"
        current = self.root / "continue.json"
        joined = self.invoke("combined", take, "--map", prior, "--map", current,
                             "--candidate", self.root / "continue.rnm")
        self.assertEqual(joined["summary"]["exact_pictures"], 12)
        self.assertEqual(joined["pictures"], first["pictures"][:5] + second["pictures"])
        self.assertEqual(joined["movie_sha256"], second["movie_sha256"])
        self.assertNotIn("same_raw", joined["mapping"])
        self.assertEqual(len(joined["mapping"]["report_sha256"]), 2)

    def test_unseen_response_can_require_an_earlier_press(self):
        self.game.write_bytes(sprite_rom(delayed=True))
        take = frames(self.game, [1] * 3 + [2] * 8)
        # The first picture after the press is missing. The next one
        # includes a visible delay and requires the new pad.
        result = self.invoke("late", take[:3] + take[4:], "--start", 7,
                             "--track", 0, "--jitter", 1, "--pads", "A,B")
        self.assertEqual(result["summary"]["exact_pictures"], 10)
        self.assertEqual(result["summary"]["missing_pictures"], 1)

    def test_check_entire_button_holds_in_a_real_replay_and_hide_images_from_json(self):
        pads = [0, 1, 1, 0, 0, 2, 0, 0, 0]
        pictures = frames(self.game, pads)
        html = self.root / "holds.html"
        checked = self.invoke("holds", pictures, "--start", 7, "--pads", ".,A,B", "--track", 0,
                              "--audit-presses", "AB", "--review", html)
        self.assertEqual(checked["press_audit"]["counts"], dict(conflict=2))
        self.assertEqual(checked["press_audit"]["events"][0]["length"], 2)
        self.assertNotIn("press_patches", checked)
        model = html.read_text().split('<script id="model" type="application/json">')[1].split("</script>")[0]
        images = json.loads(model)["press_patches"]
        self.assertEqual(len(images), 2)
        for sample in images:
            self.assertEqual(sample["size"], 80)
            self.assertEqual(sample["replay"], sample["observed"])
            self.assertNotEqual(sample["without"], sample["observed"])
        first = images[0]
        # The square spans y=65..72 without A and 97..104 with A.
        self.assertLessEqual(first["xy"][1], 65)
        self.assertGreaterEqual(first["xy"][1] + first["size"], 105)
        args = ["--candidate", self.root / "holds.rnm", "--start", 7, "--track", 0, "--audit-presses", "A"]
        # One wrong button can conflict on the very first simulated row.
        # Testing two holds guarantees the second hits a one-step budget.
        limited = self.invoke("limited", pictures, *args[:-1], "AB", "--max-trials", 1, code=3)
        self.assertEqual(limited["status"], "replayed")
        self.assertEqual(limited["press_audit"]["status"], "trial_limit")
        self.assertEqual(limited["movie_sha256"], checked["movie_sha256"])
        masked = self.invoke("masked", pictures, *args, "--ignore", "16,60,16,52", "--save-fewer")
        self.assertEqual(masked["press_audit"]["counts"], dict(fits=1))
        alternate = masked["press_audit"]["alternate"]
        self.assertFalse(alternate["same_raw"])
        self.assertEqual((alternate["removed"], alternate["changed_rows"]), (1, 2))
        self.assertEqual(masked["movie_sha256"], checked["movie_sha256"])
        second = self.root / "masked.fewer.rnm"
        record = self.root / "masked.fewer.json"
        self.assertEqual(json.loads(record.read_text()), alternate["record"])
        cmd = [sys.executable, "-B", str(SENTAR), "verify", str(self.game), str(self.raw),
               str(second), "--ratnes", RATNES]
        done = subprocess.run(cmd, timeout=90, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_timed_review_includes_both_markers_and_their_predecessors(self):
        take = [bytes(RGB_SIZE)] * 2 + frames(self.game, [0, 1, 0, 2] * 12)
        html = self.root / "interval.html"
        result = self.invoke("marked", take, "--start", 7, "--skip", 2, "--time", 7, 43,
                             "--pads", ".,A,B", "--review", html)
        self.assertEqual(result["timing"]["frame_range"], [36, 36])
        self.assertEqual(result["summary"]["exact_pictures"], 48)
        self.assertIsNone(result["timing"]["video_seconds"])
        page = html.read_text()
        for frame in (6, 7, 42, 43):
            self.assertIn(f'"video_frame": {frame},', page)
        cmd = [sys.executable, "-B", str(SENTAR), "time", str(self.root / "marked.json"), "7", "43", "--json"]
        self.assertEqual(json.loads(subprocess.check_output(cmd)), result["timing"])

    def test_timing_audit_distinguishes_hidden_rows_and_raw_replay(self):
        keys = [0, 0, 1, 1, 1, 0, 0]
        take = frames(self.game, keys)
        original = self.invoke("full", take, "--start", 7, "--pads", ".,A", "--exhaustive", 0,
                               "--audit-edges", 3)
        self.assertEqual(original["edge_audit"]["alternatives"], 0)
        self.assertEqual(original["edge_audit"]["tested"], 2)
        result = self.invoke("half", take[::2], "--candidate", self.root / "full.rnm", "--start", 7,
                             "--fps", 30, "--audit-edges", 3, "--max-states", 1,
                             "--review", self.root / "half.html")
        self.assertEqual(result["movie_sha256"], original["movie_sha256"])
        audit = result["edge_audit"]
        self.assertEqual(audit["alternatives"], 2)
        press, release = audit["events"]
        self.assertEqual(press["sampled_matches"], [8, 9])
        self.assertEqual(press["raw_matches"], [9])
        self.assertEqual(release["sampled_matches"], [12, 13])
        self.assertEqual(release["raw_matches"], [12])

    def test_unseen_first_row_and_terminal_projection(self):
        self.game.write_bytes(sprite_rom(delayed=True))
        pictures = frames(self.game, [1, 2, 0])[1:]
        opts = ["--start", 7, "--lead", 1, "--pads", ".,A,B,RL", "--exhaustive", 0]
        expected = self.invoke("a", pictures, *opts)
        folded = self.invoke("b", pictures, *opts, "--fold-final")
        for key in ("constraints", "histories", "inputs", "pictures", "summary",
                    "movie_sha256", "replay_chain_sha256"):
            self.assertEqual(expected[key], folded[key])
        self.assertEqual(folded["histories"], "4")
        self.assertEqual([row["movie_frame"] for row in folded["pictures"]], [8, 9])
        self.assertEqual(folded["summary"]["missing_pictures"], 1)
        check = self.invoke("checked", pictures, "--candidate", self.root / "b.rnm",
                            "--start", 7, "--lead", 1)
        self.assertEqual(check["movie_sha256"], folded["movie_sha256"])

    def test_tracking_repairs_delayed_changes_and_stops_at_trial_limit(self):
        self.game.write_bytes(sprite_rom(delayed=True))
        keys = ([0]*6 + [1]*10 + [2]*13 + [3]*11)*3
        take = frames(self.game, keys)
        opts = ["--start", 7, "--pads", ".,A,B,AB", "--track", 0, "--rewind", 4]
        result = self.invoke("track", take, *opts)
        self.assertGreater(result["search"]["corrections"], 5)
        self.assertLessEqual(result["search"]["peak_states"], 4)
        self.assertEqual(result["summary"]["exact_pictures"], len(keys))
        short = self.invoke("part", take, *opts, "--max-trials", 5, "--keep-prefix",
                            "--review", self.root / "part.html", code=3)
        self.assertEqual(short["status"], "partial")
        self.assertEqual(short["requested_pictures"], len(keys))
        self.assertEqual(short["picture_count"], 5)
        self.assertEqual(short["search"]["reason"], "trial_limit")
        self.assertEqual(short["summary"]["exact_pictures"], 5)
        self.assertTrue((self.root / "part.html").exists())

    def test_tracking_lost_is_inconclusive(self):
        take = frames(self.game, [0, 0, 1, 1])
        result = self.invoke("lost", take, "--start", 7, "--pads", ".", "--track", 0, code=3)
        self.assertEqual(result["status"], "tracking_lost")
        self.assertFalse((self.root / "lost.rnm").exists())
        review = self.root / "lost.html"
        prefix = self.invoke("kept", take, "--start", 7, "--pads", ".", "--track", 0, "--keep-prefix",
                             "--pixel-limit", 0, "--metric", "luma", "--review", review, code=3)
        rejected = prefix["search"]["rejected"]
        self.assertEqual(rejected["video_frame"], prefix["pictures"][-1]["video_frame"] + 1)
        self.assertEqual(rejected["movie_frame"], prefix["inputs"][-1]["frame"] + 1)
        self.assertEqual(rejected["pad"], "........")
        self.assertGreater(rejected["worst_luma_mae"], 0)
        self.assertTrue(rejected["over_limit_lines"])
        self.assertNotIn("images", rejected)
        self.assertIn('"rejected": {', review.read_text())
        self.assertEqual(prefix["summary"]["worst_tile_mae"], 0)

    def test_display_recovers_hidden_pad_and_searches_a_missing_row(self):
        self.game.write_bytes(sprite_rom(delayed=True))
        keys = [0, 1, 1, 0, 0, 1]
        cfg = self.root / "overlay.json"
        clock = dict(x=20, y=0, width=4, height=1, digits=1, step=4, threshold=80,
                     templates=list(range(10)))
        cfg.write_text(json.dumps(dict(buttons={"A": [0, 0, 1, 1]}, threshold=200, counter=clock)))
        displayed = []
        for i, frame in enumerate(frames(self.game, keys)):
            rgb = bytearray(frame)
            rgb[:3] = bytes([255 if keys[i] else 0]) * 3
            for x in range(4):
                k = (20 + x) * 3
                rgb[k:k+3] = bytes([0 if (i >> x) & 1 else 255]) * 3
            if i != 1:
                displayed.append(rgb)
            if i == 2:
                displayed.append(rgb)
        r = self.invoke("display", displayed, "--display", cfg, "--start", 7)
        self.assertEqual(r["display"]["observed"], 5)
        self.assertEqual(r["display"]["gaps"], 1)
        self.assertEqual(r["history_scope"], "display")
        self.assertEqual(r["inputs"][1]["source"], "gap")
        self.assertEqual(r["inputs"][1]["tried"], ["........", ".......A"])
        self.assertEqual(r["inputs"][1]["pad"], ".......A")
        self.assertEqual(r["inputs"][-1]["pad"], ".......A")
        self.assertEqual(r["summary"]["exact_pictures"], 6)
        self.assertEqual(r["summary"]["repeated_pictures"], 1)

    def test_display_start_uses_a_confirmed_reset_and_retains_absolute_video_numbers(self):
        cfg = self.root / "start.json"
        clock = dict(x=20, y=0, width=4, height=1, digits=2, step=4, threshold=80,
                     templates=list(range(10)))
        cfg.write_text(json.dumps(dict(buttons={"A": [0, 0, 1, 1]}, threshold=200, counter=clock)))
        keys = [0, 1, 0, 0, 1, 1]
        images = [bytes(RGB_SIZE)] * 2 + frames(self.game, keys)
        displayed = []
        for i, (frame, row) in enumerate(zip(images, [45, 46, 7, 8, 9, 10, 11, 12])):
            rgb = bytearray(frame)
            if i >= 2:
                rgb[:3] = bytes([keys[i - 2] * 255]) * 3
            for digit, value in enumerate(divmod(row, 10)):
                for x in range(4):
                    k = (20 + digit * 4 + x) * 3
                    rgb[k:k+3] = bytes([0 if (value >> x) & 1 else 255]) * 3
            displayed.append(rgb)
        result = self.invoke("reset", displayed, "--display", cfg, "--counter-start", 20,
                             "--frames", 6, "--time", 3, 7)
        self.assertEqual(result["counter_start"]["previous"], 46)
        self.assertEqual(result["counter_start"]["assumed_idle"], 7)
        self.assertEqual(result["start_frame"], 7)
        self.assertEqual(result["pictures"][0]["video_frame"], 2)
        self.assertEqual(result["summary"]["exact_pictures"], 6)
        self.assertEqual(result["timing"]["movie_frames"], 4)
        adaptive = self.invoke("fit", displayed, "--display", cfg, "--counter-start", 20, "--fit-counter")
        self.assertEqual(adaptive["display"]["counter_fit"]["changed"], 0)
        self.assertEqual(adaptive["movie_sha256"], result["movie_sha256"])

    def test_masked_display_is_checked_after_search_only(self):
        cfg = self.root / "held.json"
        cfg.write_text(json.dumps(dict(buttons={"A": [12, 30, 1, 1]}, threshold=200)))
        take = frames(self.game, [0, 1, 1, 0, 1, 0])
        opts = ["--check-display", cfg, "--start", 7, "--pads", ".,A", "--exhaustive", 0]
        def sample(name, levels):
            marked = []
            for frame, level in zip(take, levels):
                rgb = bytearray(frame)
                start = 3 * (30 * 256 + 12)
                rgb[start:start + 3] = bytes([level * 255]) * 3
                marked.append(rgb)
            return self.invoke(name, marked, *opts)
        good = sample("honest", [0, 1, 1, 0, 1, 0])
        bad = sample("reversed", [1, 0, 0, 1, 0, 1])
        self.assertEqual(good["movie_sha256"], bad["movie_sha256"])
        self.assertEqual(good["summary"]["exact_pictures"], 6)
        self.assertEqual(good["display_check"]["equal"], 6)
        self.assertEqual(bad["display_check"]["equal"], 0)
        button = good["display_check"]["buttons"]["A"]
        self.assertEqual(button["press"], dict(displayed=[1, 4], inferred=[1, 4], exact=2))
        self.assertEqual(button["release"]["exact"], 2)

    def test_scan_cli_and_recorded_tas_rows(self):
        keys = [0] * 7 + [1, 2, 0, 3] * 24
        take = frames(self.game, keys, start=0)
        movie = self.root / "reference.rnm"
        movie.write_text("rnm 1\nregion ntsc\npower-on.ram fill:00\npower-on.alignment 0\n"
                         "port0 gamepad\nport1 gamepad\nport2 none\n")
        append_inputs(movie, 0, keys)
        result = self.invoke("scan", take[12:57], "--tas", movie, "--min-run", 30,
                             "--review", self.root / "scan.html", command="scan")
        self.assertEqual(result["segments"][0]["movie_start"], 12)
        self.assertEqual(result["segments"][0]["exact_pictures"], 45)
        self.assertEqual(result["pictures"][0]["reference_pad"], "......B.")
        for mode in ("release", "hold"):
            stats = result["segments"][0][mode]
            self.assertEqual(stats, dict(tested=3, visible=3, favored=3, contradicted=0))
        self.assertEqual(result["challenge"]["frames"], 72)
        self.assertEqual(result["summary"]["pictures"], 45)
        self.assertEqual(result["summary"]["hold"], result["segments"][0]["hold"])
        self.assertEqual(result["summary"]["unresponsive_spans"], 0)
        self.assertNotIn("inputs", result)
        self.assertFalse((self.root / "scan.rnm").exists())

    def test_scan_changes_only_the_opposing_pair(self):
        keys = [0] * 7 + [1, 2, 0, 3] * 24
        keys[25] = 0xc3
        take = frames(self.game, keys, start=0)
        movie = self.root / "pair.rnm"
        movie.write_text("rnm 1\nregion ntsc\npower-on.ram fill:00\npower-on.alignment 0\n"
                         "port0 gamepad\nport1 gamepad\nport2 none\n")
        append_inputs(movie, 0, keys)
        result = self.invoke("pairs", take, "--tas", movie, "--min-run", 30,
                             "--review", self.root / "pair.html", command="scan")
        span = result["segments"][0]
        self.assertEqual(span["directions"]["favors_reference"], 1)
        evidence = next(b["directions"] for b in span["blocks"] if "directions" in b)
        self.assertEqual(evidence["rows"], [25])
        replacements_used = [v["pads"] for v in evidence["repairs"]]
        self.assertEqual(replacements_used, [["......BA"], [".L....BA"], ["R.....BA"]])
        self.assertTrue(all(v["gain"] == 1 for v in evidence["repairs"]))

    def test_scan_overlapping_axes_and_complete_hold_from_one_restore_point(self):
        import csv
        keys = [0] * 7 + [1, 2, 0, 3] * 24
        keys[25:28] = [0xf3, 0xc2, 0xc1]
        take = frames(self.game, keys, start=0)
        movie = self.root / "overlap.rnm"
        movie.write_text("rnm 1\nregion ntsc\npower-on.ram fill:00\npower-on.alignment 0\n"
                         "port0 gamepad\nport1 gamepad\nport2 none\n")
        append_inputs(movie, 0, keys)
        timeline = self.root / "timeline.csv"
        review = self.root / "overlap.html"
        result = self.invoke("overlap", take, "--tas", movie, "--min-run", 30,
                             "--challenge", 0, "--test-opposites", 12, "--timeline", timeline,
                             "--review", review, command="scan")
        holds = result["segments"][0]["opposite_holds"]
        self.assertEqual([(h["axis"], h["movie_start"], h["movie_end"]) for h in holds],
                         [("P1 LR", 25, 27), ("P1 UD", 25, 25)])
        self.assertEqual(result["opposition_test"]["frames"], (15 + 13) * 3)
        self.assertEqual([r["keep"] for r in holds[0]["repairs"]], ["neither", "L", "R"])
        self.assertEqual([r["keep"] for r in holds[1]["repairs"]], ["neither", "U", "D"])
        with timeline.open() as f:
            rows = list(csv.DictReader(f))
        self.assertEqual([r["opposites"] for r in rows if r["opposites"]], ["P1 LR P1 UD", "P1 LR", "P1 LR"])
        self.assertEqual(rows[25]["reference_p1"], "RLDU..BA")
        self.assertNotIn("__MODEL__", review.read_text())
        self.assertNotIn("challenge", result)

    def test_smb_recovery_rejects_an_unrecognized_cartridge(self):
        self.raw.write_bytes(bytes(256 * 240 * 3))
        out = self.root / "capture.json"
        folder = self.root / "candidates"
        args = [sys.executable, "-B", str(SENTAR), "scan", str(self.game), str(self.raw),
                "--raw", "--ratnes", RATNES, "--tas", str(SENTAR / "examples" / "klmz-1080m.rnm"),
                "--recover", str(folder), "-o", str(out)]
        done = subprocess.run(args, timeout=30, capture_output=True, text=True)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("SMB recovery requires the exact ROM", done.stderr)
        self.assertFalse(out.exists())
        self.assertFalse(folder.exists())
