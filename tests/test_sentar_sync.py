"""Registrations, long tracking and visual comparison need no external ROM or capture."""
from __future__ import annotations

import io
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

from test_sentar import RATNES, SENTAR, frames, sprite_rom
from tools.sentar.capture import Capture, RGB_SIZE
from tools.sentar.cli import arguments
from tools.sentar.challenge import measure, windows
from tools.sentar.display import by_counter, bridge, counter, exclusion, profile
from tools.sentar.evidence import contradiction, interior
from tools.sentar.emulator import append_inputs
from tools.sentar.scan import scan
from tools.sentar.scan_review import page
from tools.sentar.sync import locate
from tools.sentar.track import Track
from tools.sentar.vision import View, absolute, count_outliers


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
    def test_two_recordings_report_original_frames_and_times_without_a_rom(self):
        with tempfile.TemporaryDirectory() as folder:
            ref, src = Path(folder, "ref.rgb"), Path(folder, "src.rgb")
            ref.write_bytes(b"".join(screen(i) for i in range(90)))
            src.write_bytes(b"".join(screen(i) for i in range(12, 72, 2)))
            out, page_path = Path(folder, "out.json"), Path(folder, "out.html")
            cmd = [sys.executable, "-B", str(SENTAR), "compare", str(ref), str(src),
                   "--ref-raw", "--raw", "--ref-fps", "60", "--fps", "30",
                   "--ref-skip", "3", "--skip", "2", "--min-run", "20",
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
        for method in (track.proposals, track.taps, track.pivots, track.pairs):
            for i, pads in method(6):
                self.assertIn(i, track.checkpoints)
                self.assertEqual(len(pads) + i, 7)
                self.assertTrue(set(pads) <= set(opts.pads))

    def test_counter_dropouts_and_gaps(self):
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

    def test_known_opening_with_intro_and_unobserved_first_input(self):
        ref = sequence([bytes(RGB_SIZE)] * 6 + [screen(7)] * 5)
        src = sequence([bytes(RGB_SIZE)] * 13 + [screen(7)] * 8, 30)
        result = locate(src, ref, "ntsc", View(defaults()))
        self.assertEqual(result["status"], "aligned")
        self.assertEqual(result["anchor_movie_frame"], 6)
        best = result["alternatives"][0]
        self.assertEqual((best["anchor_video_frame"], best["video_frame"], best["lead"]), (13, 16, 1))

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
        self.assertNotIn("inputs", result)
        self.assertFalse((self.root / "scan.rnm").exists())
