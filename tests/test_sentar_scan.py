"""Controls for the scan, game-specific recovery, and independent visual checks."""
from __future__ import annotations

from contextlib import redirect_stderr
import csv
import io
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest

from tools.sentar import scan, scan_holds, scan_pairs, scan_timeline
from tools.sentar import smb_audio, smb_clock, smb_flash, smb_hud, smb_lift, smb_measure
from tools.sentar import smb_replay, smb_rooms, smb_seam, smb_search, smb_sources, smb_timeline
from tools.sentar import timecode
from tools.sentar.capture import Capture, RGB_SIZE
from tools.sentar.smb_trace import Trace


def rectangular_frame(top, lower, cut=31):
    image = bytearray(RGB_SIZE)
    for y in range(20, 52):
        x = top if y < cut else lower
        pos = (y * 256 + x) * 3
        image[pos:pos + 36] = bytes([208, 49, 10]) * 12
    return image


def stream(images):
    c = Capture(io.BytesIO())
    c.origin = 0.
    for i, image in enumerate(images):
        c.append(i / 30, image)
    return c


def alignment():
    pics = [dict(movie_frame=m, video_frame=10 + i, video_time=i / 10, nominal_step=i * 2)
            for i, m in enumerate([1, 3, 3, 5, 8, 10])]
    spans = [dict(video_start=10, video_end=13, movie_start=1, movie_end=5),
             dict(video_start=15, video_end=15, movie_start=10, movie_end=10)]
    return dict(settings=dict(skip=10, ignore=[]), segments=spans, pictures=pics)


class SentarVideoScan(unittest.TestCase):
    def test_no_source_comparison_in_a_short_or_empty_room(self):
        tiny = stream([bytes(RGB_SIZE)])
        for count in (0, 1, 4, 23):
            self.assertEqual(list(smb_sources.candidates(tiny, tiny, [0], 0, count, 1)), [])

    def test_presets_and_missing_comparison_input(self):
        with tempfile.TemporaryDirectory() as path:
            args = ["rom", "clip", "--preset=badabun", "-o", str(Path(path, "scan.json"))]
            opts = scan.arguments(args)
            self.assertTrue(opts.candidate.endswith("klmz-1080m.rnm"))
            self.assertEqual(opts.timecode, (110, 696, 256, 68))
            self.assertEqual(opts.test_opposites, 39)
            self.assertEqual(opts.challenge, 0)
            changed = scan.arguments(args + ["--timecode", "off", "--shift", "0"])
            self.assertEqual((changed.timecode, changed.shift), (None, 0))
            with redirect_stderr(io.StringIO()):
                for extra in (["--timecode", "4,3"], ["--test-pair", "-1"], ["--audio"],
                              ["--test-opposites", "-1"], ["--timeline", "no-suffix"],
                              ["--compare-run", "sample", "missing", "0,0,44,33"]):
                    with self.assertRaises(SystemExit):
                        scan.arguments(args + extra)

    def test_scan_timeline_preserves_unsampled_rows_repeats_and_breaks(self):
        out = io.StringIO()
        pads = [0] * 11
        pads[2] = 0xc1
        scan_timeline.write_timeline(out, alignment(), pads)
        rows = list(csv.DictReader(io.StringIO(out.getvalue())))
        self.assertEqual([r["link"] for r in rows],
                         ["aligned", "between", "aligned", "repeat", "between", "aligned", "gap", "aligned"])
        self.assertEqual((rows[1]["mapped_time_s"], rows[1]["reference_p1"]), ("0.05", "RL.....A"))
        self.assertEqual(rows[1]["opposites"], "P1 LR")
        self.assertEqual(rows[-2]["movie_frame"], "")
        self.assertEqual(rows[-2]["reference_p1"], "")

    def test_hold_keeps_other_buttons_and_both_ports(self):
        pads = [0x3100, 0x30c3, 0x30c2, 0xc1, 0x01]
        self.assertEqual(list(scan_holds.runs(pads, 0, 4)),
                         [(1, 0xc0, 3, "P1 LR"), (0, 0x3000, 3, "P2 UD")])
        self.assertEqual(list(scan_holds.replacement(pads, 0x3000, 3, 1)),
                         [0x1100, 0x10c3, 0x10c2, 0xc1, 0x01])
        self.assertEqual(list(scan_holds.replacement(pads[1:], 0xc0, 3, 2)),
                         [0x3083, 0x3082, 0x81, 0x01])

    def test_hold_times_do_not_mark_a_skipped_input_as_seen(self):
        report = alignment()
        _, jobs = scan_holds.plan(report, [0, 0, 0xc0] + [0] * 8, 2)
        self.assertEqual(jobs[0][-2], dict(at=11, time=.05, sampled=False))
        self.assertEqual(jobs[0][-1], jobs[0][-2])

    def test_pair_scope_and_common_buttons(self):
        pads = [0, 0xc1, 0xc2, 1] + [0] * 7
        self.assertEqual(scan_pairs.select(alignment(), pads, "longest"), (1, 10, 12))
        self.assertIsNone(scan_pairs.select(alignment(), pads, 5))
        pairs = ((a, b, a & 0xc0 == 0xc0 and b & 1) for a in range(256) for b in range(256))
        totals = scan_pairs.pair_counts(1, [1, 2, 3], 0, pairs)
        self.assertEqual(totals["tested"], 65536)
        self.assertEqual(totals["matches"], 8192)
        self.assertEqual(totals["matches_without_opposites"], 0)
        self.assertEqual(totals["shared_buttons"], ["RL......", ".......A"])
        repair = scan_pairs.pair_counts(1, [0] * 3, 0, [(0, 0, True), (192, 1, True)])
        self.assertEqual(repair["matches_without_opposites"], 1)

    def test_timecode_excludes_normal_drop_frame_skips(self):
        self.assertEqual(timecode.number("01;00;02") - timecode.number("00;59;29"), 1)
        self.assertEqual(timecode.number("10;00;00") - timecode.number("09;59;29"), 1)
        self.assertIsNone(timecode.number("01;00;00"))
        self.assertIsNone(timecode.number("00;00;30"))
        self.assertEqual(timecode.number("05;12;12"), 9362)
        labels = [None, "00;00;00", "00;00;01", "00;00;03", None, "00;00;05"] + ["00;00;06"] * 15
        t = timecode.measure(labels, [i / 30 for i in range(len(labels))], 20)
        self.assertEqual((t["video_start"], t["video_end"], t["unreadable"]), (21, 26, 1))
        self.assertEqual(t["steps"], {1: 2, 2: 1})
        self.assertEqual([v["video_frame"] for v in t["changes"]], [23])

    def test_flat_timer_has_no_reading(self):
        self.assertEqual(timecode.glyphs(bytes(68 * 256)), ())
        self.assertEqual(timecode.audit([()] * 125, [0] * 125, 0)["status"], "no_templates")
        self.assertEqual(timecode.measure([None] * 20, list(range(20)), 0)["status"], "no_zero")

    def test_masked_counter_needs_one_joint_picture(self):
        values = [(10, 2, 3), (11, 1, 3), (11, 2, 4)]
        lookup = lambda j: values[j] if 0 <= j < len(values) else None
        self.assertIsNone(smb_clock.nearest((11, 2, 3), 1, lookup))
        self.assertEqual(smb_clock.nearest((11, 2, 4), 0, lookup), 2)
        self.assertIsNone(smb_clock.nearest((11, 2, 4), -1, lookup))
        self.assertIsNone(smb_clock.nearest((None,) * 3, 1, lookup))
        self.assertTrue(smb_clock.bonus((200, 4, 2), (150, 4, 3)))
        self.assertFalse(smb_clock.bonus((200, 4, 1), (150, 4, 3)))
        self.assertFalse(smb_clock.excluded({"ignore": [(0, 0, 255, 45)]}))
        self.assertTrue(smb_clock.excluded({"ignore": [(0, 0, 256, 35)]}))

    def test_brightness_controls_require_two_coins_and_signed_transitions(self):
        sequence = [40, 40, 85, 120, 85, 40, 40]
        rows = [[v, v, v] for v in sequence]
        self.assertEqual([x["lag"] for x in smb_flash.compare(rows, 40, 20)["changes"]], [0] * 4)
        for i in range(1, len(rows)):
            rows[i][0] = sequence[i-1]
        self.assertEqual([x["lag"] for x in smb_flash.compare(rows, 40, 20)["changes"]], [1] * 4)
        rows[2][2] = 40
        self.assertEqual(smb_flash.compare(rows, 40, 20)["status"], "inconclusive")

    def test_held_out_split_beats_both_singles_and_reverse_only_on_mixed_source(self):
        a, b = rectangular_frame(40, 40), rectangular_frame(148, 148)
        mix = rectangular_frame(40, 148)
        reverse = rectangular_frame(148, 40)
        tas, comparison = stream([a]), stream([b])
        def check(source, count=22):
            pairs = [(i, 0, 0) for i in range(count)]
            return smb_seam.measure(stream(source), tas, comparison, pairs, (1, 0, 1, 0), 4)
        result = check([mix] * 22)
        self.assertEqual(result["status"], "split_fits_better")
        self.assertEqual(result["cut"], 31)
        self.assertEqual(result["samples"][0]["video_frame"], 4)
        for t in result["tests"]:
            self.assertEqual(t["validation"]["split"], 0)
            self.assertGreater(t["gain"], 0)
        for take in ([a] * 22, [b] * 22, [reverse] * 22, [mix, a] * 11):
            self.assertEqual(check(take)["status"], "inconclusive")
        self.assertEqual(check([mix], 1)["status"], "too_short")

    def test_exact_ram_check_defers_incomplete_nmi_and_rejects_bad_anchor(self):
        from hashlib import sha256
        def state(i):
            return bytes(2047) + bytes([i])
        lift = SimpleNamespace(reset=state(0), step=lambda v, pad: state(v[-1] + pad))
        pads = [0, 0, 2, 88, 1] + [1] * 12
        ram = [state(99), state(0), state(50), state(2)] + [state(i) for i in range(3, 16)]
        check = smb_lift.calibrate(lift, pads, ram)
        self.assertEqual(check, dict(first=1, through=16, lag=[2], checked=15))
        wanted = {4: sha256(state(3)).hexdigest()}
        self.assertEqual(smb_lift.anchors(lift, check, pads, wanted), {4: state(3)})
        for invalid in [2, 4, 17]:
            with self.assertRaises(ValueError):
                smb_lift.anchors(lift, check, pads, {invalid: "bogus"})
        with self.assertRaisesRegex(ValueError, "diverge"):
            smb_lift.calibrate(lift, pads, ram[:3] + [state(3)] + ram[4:])
        with self.assertRaisesRegex(ValueError, "power-on"):
            smb_lift.calibrate(lift, pads, ram[2:])

    def test_trace_requires_full_ram_and_valid_sample_boundaries(self):
        trace = Trace(True)
        trace.append(SimpleNamespace(peek=lambda a, n: bytes(n)), b"\x05\x02")
        packed = trace.pack()
        saved = Trace.unpack(packed, 1)
        self.assertEqual((saved.samples, saved.pcm, saved.ram), ([0, 1], b"\x05\x02", [bytes(2048)]))
        for bad in (dict(ram_sha256=""), dict(pcm_sha256=""), dict(samples=[0, 3]), dict(ram="aaaa")):
            with self.assertRaises(ValueError):
                Trace.unpack(dict(packed, **bad), 1)
        with self.assertRaises(ValueError):
            Trace.unpack(packed, 2)
        with self.assertRaises(ValueError):
            trace.append(SimpleNamespace(peek=lambda a, n: bytes(n - 1)), b"")

    def test_spectral_ties_do_not_invent_a_pitch_shift_or_a_delay(self):
        # Quantization leaves a flat optimum on either side of unity.
        signal = [sum(1 << k for k in (12, 25, 39, 67, 107))] * 160
        fit = smb_audio.fit(signal, signal, list(zip(range(160), range(160))))
        self.assertEqual((fit["pitch"], fit["lag_ms"]), (1., 0))
        self.assertEqual(fit["overlap"], fit["uncorrected"])

    def test_audio_shift_and_tones_are_independent_of_the_frame_rate(self):
        import random
        random_source = random.Random(5)
        mask = lambda: sum(1 << k for k in random_source.sample(range(12, 100), 5))
        replay = [mask() for _ in range(240)]
        source = [mask() for _ in range(12)] + [smb_audio.warp(m, 1.12) for m in replay]
        self.assertIsNone(smb_audio.fit(source, replay, [(4, 3)]))
        fit = smb_audio.fit(source, replay, list(zip(range(240), range(240))))
        self.assertAlmostEqual(fit["pitch"], 1.12, delta=.001)
        self.assertEqual(fit["lag_ms"], 120)
        self.assertGreater(fit["overlap"], fit["uncorrected"] + .6)
        tones = [0] * 164
        for at in [30, 82, 134]:
            tones[at + 2] = 1 << 50
        template = smb_audio.learn(tones, [30, 82, 134], 1.12)
        self.assertEqual(template, [(2, 56, 1.)])
        observed = [smb_audio.warp(m, 1.12) for m in tones]
        self.assertEqual(smb_audio.correlation(observed, template, 30), 1.)
        self.assertEqual(smb_audio.correlation(observed, template, 31), 0.)
        self.assertEqual(smb_audio.correlation(observed, template, -1), 0.)

    def test_bright_header_gaps_exclude_blackout_and_ambiguous_digit(self):
        blank = bytes(RGB_SIZE)
        scene = bytearray(blank)
        scene[51 * 768 + 48] = 188
        header = bytearray(scene)
        header[23 * 768:24 * 768] = b"\xff" * 768
        c = stream([header, scene, scene, blank, scene, header])
        self.assertEqual([(r["video_start"], r["video_end"]) for r in smb_hud.missing(c, 88, 0, 5)],
                         [(89, 90), (92, 92)])
        self.assertEqual(smb_hud.digit(blank, 24, {"0": 0, "6": 1}), "?")
        missing = dict(score=55, coins=None, timer=3)
        seen = dict(score=65, coins=2, timer=3)
        tally = smb_hud.disagreements([{"observed": missing, "replayed": seen}])
        self.assertEqual(tally["score"]["max_delta"], 10)
        self.assertEqual(tally["coins"]["both_readable"], 0)
        self.assertEqual(tally["timer"]["different"], 0)

    def test_blackout_timing_and_camera_skip_are_on_different_clocks(self):
        dark, light = bytes(RGB_SIZE), bytes([145]) * RGB_SIZE
        c = stream([light, light, dark, dark, light])
        self.assertEqual(list(smb_rooms.blanks(c)), [(2, 3)])
        check = dict(offset=0, predicted_rows=1, tail=3)
        scene = dict(stop=10, stride=2, blackout_seen=True)
        steps = smb_measure.transition(c, check, {11: (7,)}, scene)
        self.assertEqual(steps, dict(steps_to_black=1, pictures_to_black=3, difference_steps=5))
        scene["blackout_seen"] = False
        self.assertIsNone(smb_measure.transition(c, check, {11: (7,)}, scene)["difference_steps"])
        measured = dict(first=2, last=4, at=35, found={2: (51, 70), 4: (54, 71)}, face={},
                        fit=(1., 0., 1., 0.), scroll={2: 20, 3: 25, 4: 35})
        rows, _ = smb_rooms.waypoints(measured, 2)
        self.assertEqual(list(rows), [35, 37, 41])
        self.assertEqual(rows[37][1:3], [-1, -1])

    def test_no_synthetic_inputs_at_restarts_and_clock_jumps(self):
        data = alignment()
        mapping = [("reference", 1, "aligned"), None, ("reference", 5, "aligned"),
                   ("pipe", 9, "searched"), None, ("reference", 8, "aligned")]
        rows = smb_timeline.bridge(mapping, data["pictures"])
        self.assertEqual(rows[1], ("reference", 3, "interpolated"))
        self.assertIsNone(rows[4])
        controls = {"reference": [0] * 9, "pipe": [1] * 10}
        out = list(smb_timeline.timeline(data, rows, controls))
        self.assertEqual([r[4] for r in out],
                         ["restart", "between", "picture", "between", "picture", "restart", "", "restart"])
        self.assertIsNone(out[-2][-1])
        with self.assertRaises(ValueError):
            list(smb_timeline.timeline(data, rows, dict(controls, pipe=[])))

    def test_search_preserves_observations_and_checks_every_ram_byte(self):
        job = dict(end=10, turn={6: 1}, obs={4: "a", 6: "b"}, face={5: 1}, cues={7: -9})
        changed = smb_search.retime(job, 2)
        self.assertEqual(changed["obs"], {4: "a", 8: "b"})
        self.assertEqual(changed["cues"], {9: -9})
        self.assertEqual(job["obs"], {4: "a", 6: "b"})
        for pad in (*smb_search.MOVE, *smb_search.LAND, *smb_search.ENTER):
            self.assertNotEqual(pad & 0xc0, 0xc0)
            self.assertNotEqual(pad & 0x30, 0x30)
        a, b = bytes(2048), bytes(2047) + b"\x01"
        check = smb_replay.check_states([a, b], [a, a, a], 173)
        self.assertEqual(check["ram_mismatch_rows"], [175])
        self.assertNotEqual(check["predicted_sha256"], check["replay_sha256"])
        with self.assertRaises(ValueError):
            smb_replay.check_states([b], [], 0)
        self.assertEqual(smb_replay.movie_bytes("rnm 1\n", [0x80], [2], 1).splitlines(),
                         [b"rnm 1", b"f . R....... ........", b"f . ......B. ........", b"f . ........ ........"])

    def test_band_is_not_used_to_register_comparison_video(self):
        a = rectangular_frame(42, 42)
        b = rectangular_frame(160, 160)
        self.assertEqual(smb_sources.grid(a), smb_sources.grid(b))

        tables = smb_sources.lookup()
        self.assertEqual(smb_sources.features(a, tables), smb_sources.features(b, tables))
        self.assertIsNone(smb_sources.lookup((1., 0., 1., -13.)))
