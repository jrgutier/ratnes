"""Differential replay tests for lifted controller traces. No game images needed."""
from __future__ import annotations

from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

from test_sentar import H, RATNES, SENTAR, frames, solid_color_rom, sprite_rom
from tools.sentar import lift
from tools.sentar.emulator import Machine
from tools.sentar.search import Directions, opposing


class SentarVideoLift(unittest.TestCase):
    def test_explicit_membership_handles_adaptive_polling(self):
        # One path only needs A, the other asks for two more buttons.
        parts = lift.Partition(list(range(16)))
        self.assertEqual(parts.group(0, 1), tuple(range(0, 16, 2)))
        self.assertEqual(parts.group(1, 7), (1, 9))
        self.assertEqual(parts.group(3, lift.FULL), (3,))
        self.assertEqual(parts.group(5, 7), (5, 13))
        self.assertEqual(parts.group(7, 1), (7, 11, 15))
        self.assertFalse(parts.remaining)

    def test_opposition_bounds_count_every_label_on_both_ports(self):
        pads = list(range(65536))
        result = Directions().append_group(pads, 2)
        self.assertEqual((result.minimum, result.maximum), (0, 1))
        self.assertEqual(result.without, 144 ** 2)
        self.assertEqual(result.budget_without, 2)
        self.assertEqual(result.append_group([0x3000, 0xc0], 3), Directions(1, 2, 0, None))
        self.assertEqual(result.append_group(pads, 0).without, 144 ** 4)
        self.assertEqual(sum(not opposing(p) for p in pads), result.without)

    def test_reject_invalid_masks_and_truncated_observer(self):
        for reply in (b"", b"ok 33 34 0 0 0 0\n", b"ok 0 1 1 0 1 1\n", b"ok 0 65536 0 0 0 0\n"):
            probe = lift.Probe(SimpleNamespace(stdin=BytesIO(), stdout=BytesIO(reply)), "probe")
            with self.assertRaises(ValueError):
                probe.check(b"from", 3, b"to", bytes(122880), False)

    def test_refusal_preserves_every_candidate(self):
        probe = lift.Probe(SimpleNamespace(stdin=BytesIO(), stdout=BytesIO(b"skip observer\n")), "p")
        guard = probe.check(b"from", 1, b"to", bytes(122880), True)
        self.assertEqual(guard.choose(False, False), lift.FULL)
        self.assertEqual(guard.choose(True, True), lift.FULL)
        self.assertEqual(probe.stats["fallbacks"], {"observer": 1})

    def test_backtracking_only_skips_after_resuming_parent(self):
        probe = lift.Probe(SimpleNamespace(stdin=BytesIO(), stdout=BytesIO(b"ok 1 255 1 1 1 0\n")), "p")
        choices = lift.Alternatives(iter([0, 2, 3, 1]), probe)
        self.assertEqual(next(choices), 0)
        choices.observe(b"s", 0, b"t", bytes(122880), True, True)
        self.assertEqual(probe.stats["accepted_skips"], 0)
        self.assertEqual(next(choices), 3)
        self.assertEqual(probe.stats["accepted_skips"], 1)
        self.assertEqual(next(choices), 1)


def polling(kind):
    """Vary only the poll order in the test game's NMI."""
    # https://www.nesdev.org/wiki/Standard_controller
    # https://www.nesdev.org/wiki/Controller_reading
    rom = sprite_rom()
    latch = H("A2 01 8E 16 40 CA 8E 16 40")
    read = H("A2 08 AD 16 40 4A 66 00 CA D0 F7")
    assert rom.count(latch + read) == 1
    if kind == "previous":
        return rom.replace(latch + read, read + latch)
    if kind == "high":
        return rom.replace(latch + read, latch[:-3] + H("EA EA EA") + read)
    if kind == "unofficial":
        return rom.replace(latch + read, latch[:-3] + H("04 00 EA") + read)
    raise ValueError("unknown test fixture")


class SentarLiftReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        toolchain = Path(os.environ.get("RATTLE", "/rattle/rattle"))
        if not os.environ.get("SENTAR_PROBE") and not (toolchain / "build/rattle").is_file():
            raise unittest.SkipTest("requires the builder's Rattle toolchain")
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.program = lift.executable(temp.name)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.rom = self.folder / "game.nes"
        self.rom.write_bytes(sprite_rom())

    def run_search(self, name, pictures, *args, code=0, start=7):
        video = self.folder / "take.rgb"
        video.write_bytes(b"".join(pictures))
        movie = self.folder / (name + ".rnm")
        command = [sys.executable, "-B", str(SENTAR), str(self.rom), str(video), "--raw", "--ratnes",
                   RATNES, "--start", str(start), "-o", str(movie), *map(str, args)]
        done = subprocess.run(command, capture_output=True, text=True, timeout=90,
                              env=dict(os.environ, SENTAR_PROBE=str(self.program)))
        self.assertEqual(done.returncode, code, done.stderr + done.stdout)
        self.assertEqual(movie.exists(), code == 0)
        if code == 2:
            return done.stderr
        return json.loads(movie.with_suffix(".json").read_bytes())

    def compare(self, pictures, *args, start=7):
        args = (*args, "--exhaustive", 0)
        ordinary = self.run_search("ordinary", pictures, *args, start=start)
        lifted = self.run_search("lifted", pictures, *args, "--lift", start=start)
        for key in ("histories", "history_scope", "constraints", "inputs", "loss", "pictures", "summary",
                    "replay_chain_sha256", "movie_sha256"):
            self.assertEqual(ordinary[key], lifted[key], key)
        info = lifted["search"]["lift"]
        self.assertFalse(info["fallbacks"])
        self.assertLess(lifted["search"]["trials"], ordinary["search"]["trials"])
        return lifted

    def test_two_silent_ports_preserve_first_start_and_all_histories(self):
        self.rom.write_bytes(solid_color_rom(0x22))
        digits = ".,T,A,R,RL"
        report = self.compare(frames(self.rom, [0] * 4), "--pads", digits, "--pads2", digits)
        self.assertEqual(report["histories"], str(25 ** 4))
        self.assertEqual(report["constraints"]["histories_without_opposites"], str(16 ** 4))
        self.assertTrue(all(len(row["possible"]) == 25 for row in report["inputs"]))
        self.assertEqual(report["search"]["trials"], 4)
        self.assertEqual(report["search"]["lift"]["logical_trials"], 100)

    def test_partial_reads_on_both_ports_forward_all_unused_labels(self):
        pictures = frames(self.rom, [1, 32, 33])
        self.rom.write_bytes(sprite_rom(two_players=True))
        report = self.compare(pictures, "--pads", ".,A,R,RA,RL,RLA", "--pads2", ".,B,UD,UDB", "--fold-final")
        self.assertEqual(report["histories"], str(6 ** 3))
        self.assertEqual(report["search"]["peak_states"], 1)
        self.assertGreater(report["search"]["lift"]["overwrites"], 0)
        self.assertGreater(report["search"]["lift"]["rejected_skips"], 0)
        self.assertGreater(report["search"]["lift"]["accepted_skips"], 0)

    def test_latched_buttons_read_next_frame_are_not_erased(self):
        self.rom.write_bytes(polling("previous"))
        report = self.compare(frames(self.rom, [1, 2, 0]), "--pads", ".,A,B,BA", "--fold-final")
        self.assertEqual(report["histories"], "4")
        self.assertEqual(report["search"]["peak_states"], 4)
        self.assertEqual(report["search"]["lift"]["overwrites"], 0)
        self.assertEqual([len(r["possible"]) for r in report["inputs"]], [1, 1, 4])

    def test_continuous_high_strobe_reads_only_a(self):
        self.rom.write_bytes(polling("high"))
        report = self.compare(frames(self.rom, [1, 2]), "--pads", ".,A,B,BA,RL,RLA", "--fold-final")
        self.assertEqual(report["histories"], "9")
        self.assertEqual(report["search"]["trials"], 4)
        self.assertGreater(report["search"]["lift"]["high_reads"], 0)

    def test_reject_silent_row_once_even_with_backtracking_trial_limit(self):
        self.rom.write_bytes(solid_color_rom(0x22))
        pictures = frames(self.rom, [0, 0])
        pictures[1] = bytes([255]) * len(pictures[1])
        report = self.run_search("fail", pictures, "--pads", "all", "--backtrack", 0, "--lift",
                                 "--max-trials", 2, code=1)
        self.assertEqual(report["status"], "no_match")
        self.assertEqual(report["search"]["lift"]["accepted_skips"], 255)
        self.assertEqual(report["search"]["lift"]["rejected_skips"], 255)

    def test_unofficial_opcode_forces_full_enumeration(self):
        self.rom.write_bytes(polling("unofficial"))
        report = self.run_search("fallback", frames(self.rom, [0]), "--exhaustive", 0, "--pads", ".,A,B",
                                 "--lift", "--fold-final")
        self.assertEqual(report["search"]["trials"], 3)
        self.assertEqual(report["search"]["lift"]["fallbacks"], dict(observer=1))

    def test_check_representative_state_and_pixels_before_using_masks(self):
        self.run_search("initial", frames(self.rom, [0]), "--exhaustive", 0, "--pads", ".")
        with Machine([RATNES], str(self.rom), self.folder / "initial.rnm", self.folder) as machine:
            machine.skip_movie(7)
            state = machine.save()
            picture = machine.play(1)
            after = machine.save()
            with subprocess.Popen([str(self.program), str(self.rom)], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE) as proc:
                probe = lift.Probe(proc, "test")
                guard = probe.check(state, 1, after, picture, True)
                self.assertEqual(guard.picture, 255)
                self.assertTrue(guard.erased)
                self.assertEqual(probe.check(state, 1, state, picture, True), lift.Masks())
                self.assertEqual(probe.check(state, 1, after, bytes(len(picture)), True), lift.Masks())
                self.assertEqual(probe.stats["fallbacks"], {"replay": 2})
