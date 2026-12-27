"""No external cartridge or reference movie is needed for these controls."""
from __future__ import annotations

import csv
import io
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.sentar import smb_ambiguity as ambiguity
from tools.sentar import smb_beam as beam
from tools.sentar import smb_branches as branches
from tools.sentar import smb_contrast as contrast
from tools.sentar import smb_export as export
from tools.sentar import smb_flags as flags
from tools.sentar import smb_jumps as jumps
from tools.sentar import smb_movie as movie
from tools.sentar import smb_opening as opening
from tools.sentar import smb_pipes as pipes
from tools.sentar import smb_retime as timing
from tools.sentar import smb_route as route
from tools.sentar import smb_warp as warp
from tools.sentar.capture import Capture, RGB_SIZE
from tools.sentar.smb_replay import movie_bytes
from tools.sentar.smb_trace import Trace, encode


def stage():
    return dict(name="open", method="beam", observations="a", end=3, width=8)


def plan():
    # On the second tick, jump. The chosen presses have to come from the search.
    return dict(version=1, boot=0, stages=[stage()],
                observations={"a": [[i, i, 40, y, 0, -1, -1, -1, 1000, 0]
                                    for i, y in enumerate((160, 120, 160), 1)]})


class Model:
    reset = bytes(2070)

    def step(self, prev, p):
        data = bytearray(prev)
        if p == 8 and not prev[0x770]:
            data[14] = 7
            data[0x770] = 1
            data[0x772] = 3
            return bytes(data)
        data[14] = 8
        data[0x217] = 40
        data[0x214] = 119 if p & 1 else 159
        data[0x6fc] = p
        return bytes(data)


class Console:
    cold = bytes(2048)

    def __init__(self):
        self.state = self.cold

    def step(self, p):
        self.state = bytes([p]) + self.state[1:]
        return bytes([p & 1]), bytes([p & 128, 0])

    def restore(self, state):
        self.state = state

    def save(self):
        return self.state

    def peek(self, addr, n):
        return self.state[addr:addr + n]


class Hop(Model):
    def __init__(self, persistent=False):
        self.persistent = persistent

    def step(self, prev, pad):
        c = bytearray(super().step(prev, pad))
        if pad & 1:
            c[0x1d], c[0x9f] = 1, 252
        else:
            c[0x1d], c[0x9f] = 0, 0
        if self.persistent:
            c[-1] = (2 * prev[-1] + (pad & 1)) & 255
        return bytes(c)


class TestRoute(unittest.TestCase):
    def test_cold_search_and_replay(self):
        model = Model()
        s = route.search(model, plan())
        self.assertEqual((s["title_steps"], s["pads"]), (1, [130, 131, 130]))
        self.assertEqual(s["stages"][0]["path_sha256"], sha256(bytes(s["pads"])).hexdigest())
        with self.assertRaisesRegex(ValueError, "delay"):
            beam.start_game(model, 0x10000)
        with self.assertRaises(ValueError):
            beam.start_game(model, -1)

    def test_bad_plans_do_not_accept_movie_controls_or_unbounded_routing(self):
        invalid = [dict(plan(), seed=[]), dict(plan(), pads=[3]),
                   dict(plan(), stages=[]), dict(plan(), observations={"a": [[]]})]
        for changes in (dict(method="reuse"), dict(width=0), dict(observations="missing"),
                        dict(pool="__builtins__"), dict(windows=[[1, 2, "raw"]]),
                        dict(expect=[[1, 1, 0, 0, 20]]), dict(through=2),
                        dict(register=True), dict(pads=[130])):
            invalid.append(dict(plan(), stages=[dict(stage(), **changes)]))
        for p in invalid:
            with self.subTest(p=p), self.assertRaises(ValueError):
                route.search(Model(), p)

    def test_rewind_only_within_generated_path(self):
        p = plan()
        p["stages"].append(dict(stage(), name="again", through=1))
        x = route.search(Model(), p)
        self.assertEqual(x["pads"], [130, 131, 130])
        self.assertEqual(x["stages"][-1]["through"], 1)

    def test_clip_targets_and_early_turn(self):
        job = dict(method="clip", name="ceiling", end=8, scroll=41, coins=0, min_x=0,
                   take=[1, 2], reverse=[4, 6])
        route.check(dict(plan(), stages=[dict(job, screen_x=123, backwards=True)]))
        for bad in (dict(backwards=True), dict(screen_x=256), dict(screen_x=12, backwards=1)):
            with self.assertRaises(ValueError):
                route.check(dict(plan(), stages=[dict(job, **bad)]))

        class Clip(Model):
            def step(self, state, key):
                r = bytearray(super().step(state, key))
                r[0x214], r[0x217], r[0x57] = 160, 123, 40
                r[0x71c] = 41 if key == 2 else 42
                return bytes(r)

        model = Clip()
        _, path = pipes.under(model, model.reset, 1, job, 3, 2, 6, 2, -1, (1, 1))
        self.assertEqual(path[1:4], bytes([66, 67, 131]))
        loss, _, keys = min(pipes.release_choices(model, model.reset, path, 5, dict(job, screen_x=123)))
        self.assertEqual((loss, keys[-1]), (0, 2))

    def test_lower_warp_respects_pose_and_scroll_masks(self):
        target = [11, 9, 123, 158, -1, 0, 0, 0, -1, 0]
        model = Model()

        def loss(row):
            return warp.lower_loss(model, model.reset, bytes(14), 1, [row])[0]

        self.assertEqual(loss(target), 0)
        target[8] = 1000
        self.assertEqual(loss(target), 85)
        target[8], target[4] = -1, 100
        self.assertEqual(loss(target), 33)

    def test_facing_and_wrap(self):
        c = bytearray(2070)
        c[0x214], c[0x217], c[0x216] = 159, 40, 64
        o = [0, 0, 40, 160, 1024, -1, -1, -1, 1100, 101]
        self.assertGreater(beam.error(c, o), 0)
        self.assertEqual(beam.error(c, o, "castle"), 0)
        self.assertEqual(beam.facing(c, o), 1)
        o[-1] = -90
        self.assertEqual(beam.facing(c, o), 0)
        o[-1] = 20
        self.assertEqual(beam.facing(c, o), 0)

    def test_retime_rejoins_whole_lifted_state(self):
        pads = bytes([130, 130, 131, 130, 130, 130, 130])
        targets = [[t, t, 40, 120 if t in (4, 5) else 160, -1, -1, -1, -1, 1000, 0]
                   for t in range(1, 8)]
        for persistent in (False, True):
            model = Hop(persistent)
            seed, _ = beam.start_game(model, 0)
            changed, stats = timing.retime(model, seed, pads, {}, targets)
            self.assertEqual(beam.advance(model, seed, pads), beam.advance(model, seed, changed))
            if persistent:
                # The extra byte is deliberately invisible to the detector.
                self.assertEqual(changed, pads)
                self.assertFalse(stats["edits"])
            else:
                self.assertEqual(changed, bytes([130, 130, 130, 131, 131, 130, 130]))
                self.assertEqual(stats["loss"], 0)
                self.assertEqual(len(stats["edits"]), 1)

    def test_retime_preserves_other_buttons_and_neighbouring_presses(self):
        keys = bytes([131, 130, 67, 2, 32, 129])
        self.assertIsNone(timing.replace(keys, 3, 4, 2, 4))
        self.assertIsNone(timing.replace(keys, 3, 4, 3, 6))
        self.assertEqual(timing.replace(keys, 3, 4, 4, 5), (3, bytes([66, 3])))
        spec = dict(name="jump", method="retime", observations="a")
        for item in (dict(reach=9), dict(settle=0), dict(pads=[])):
            with self.assertRaises(ValueError):
                route.check(dict(plan(), stages=[stage(), dict(spec, **item)]))

    def test_fractional_states_in_swim_and_at_flag(self):
        c = bytearray(2070)
        d = c.copy()
        d[0x782] = 1
        self.assertEqual(beam.bucket(c, 1, "run"), beam.bucket(d, 1, "run"))
        self.assertNotEqual(beam.bucket(c, 1, "swim"), beam.bucket(d, 1, "swim"))
        d[0x705] = 1
        self.assertNotEqual(flags.collision_key(c, 1), flags.collision_key(d, 1))
        self.assertEqual(list(jumps.coasting(3, 1, 2, 2, 0)),
                         [b"\x02\x02\x02", b"\x02\x00\x02", b"\x02\x00\x00"])

    def test_lift_ambiguity_preserves_intermediate_observations(self):
        model = Model()
        seed, _ = beam.start_game(model, 0)
        self.assertEqual(len(ambiguity.MASKS), 144)
        options = ambiguity.alternatives(model, seed, [130, 130, 130], 2)
        self.assertIn((128, 2), options[0])
        self.assertNotIn(131, dict(options[0]))
        self.assertNotIn(130, dict(options[0]))
        self.assertEqual(options[-1], [])
        self.assertEqual(ambiguity.varying_bits(130, options[0]) & 3, 2)
        self.assertEqual(ambiguity.alternatives(model, seed, [0, 0], 1), [[], []])
        for mask in (-1, 256, True, 192, 48):
            with self.assertRaises(ValueError):
                ambiguity.validate([mask])

    def test_full_branch_rejects_changed_sound_and_visible_or_persistent_state(self):
        machine = Console()
        pads = bytes(4)
        hashes = [branches.signature(*machine.step(0))] * 4
        result = branches.audit(Console(), pads, hashes, 0, 4)
        self.assertEqual(result, bytes([126, 126, 126, 0]))
        self.assertEqual(branches.compose(pads, result, preference=(2,)), b"\x02\x00\x02\x00")
        self.assertEqual(branches.smoother([130, 128, 130, 130], result), bytes([130]) * 4)
        with self.assertRaisesRegex(ValueError, "output"):
            branches.snapshots(Console(), pads, ["bad"] * 4)
        with self.assertRaises(ValueError):
            branches.audit(Console(), pads, hashes, 0, 5)

    def test_lag_and_movie_validation(self):
        rows = []
        c = bytearray(2048)
        c[1] = 27
        pipe = Console()
        pipe.state = bytes(c)
        self.assertEqual(movie.match(pipe, c, 0, rows, 2), 0)
        c[1] = 5
        with self.assertRaisesRegex(ValueError, "differs"):
            movie.match(pipe, c, 2, rows, 3)
        self.assertEqual(rows, [0, 2, 2, 2])
        raw = movie_bytes("rnm 1\n", [], rows, 0)
        self.assertEqual(movie.header(raw, rows), "rnm 1\n")
        for pads in ([], [1] * 4, [2, 2]):
            with self.assertRaises(ValueError):
                movie.header(raw, pads)

    def test_contrast_lanes_and_duplicate_scroll(self):
        values = bytes(range(107))
        a = int.from_bytes(values, "little")
        b = int.from_bytes(values[::-1], "little")
        m = contrast.richer(a, b, 21).to_bytes(107, "little")
        self.assertEqual(list(m), [int(x - y >= 21) for x, y in zip(values, values[::-1])])
        self.assertIsNone(contrast.opening_pose(bytes(RGB_SIZE), 22))
        frame = bytes((i * 77 + i // 7) & 255 for i in range(RGB_SIZE))
        self.assertEqual(opening.motion(frame, frame, 14), 0)
        self.assertEqual(opening.motion(frame, frame[30:] + frame[:30], 14), 10)
        cap = Capture(io.BytesIO())
        cap.append(-1, bytes(RGB_SIZE))
        with self.assertRaisesRegex(ValueError, "too few"):
            opening.opening(cap, 0)

    def test_movie_bundle_rechecks_all_output(self):
        sound = b"\x00\x00"
        frame = bytes(61440)
        states = b"RNST-1"
        trace = Trace(True)
        trace.append(Console(), sound)
        raw = movie_bytes("rnm 1\n", [], [0], 0)
        packet = dict(rom="demo", witness=raw.decode(), movie_sha256=sha256(raw).hexdigest(),
                      keys=[0], complete=[0], lag=[], t0=0, cycles=[27], rows=1,
                      video=[encode(frame)], palette=encode(bytes(1536)),
                      hashes=[branches.signature(frame * 2, sound)], trace=trace.pack(),
                      video_sha=sha256(frame * 2).hexdigest(), complete_sha=sha256(bytes(2048)).hexdigest(),
                      states=[encode(states)], state_sha=sha256(states).hexdigest())
        result = dict(replay=packet, ratnes="test", stages=[], boot=0)
        with TemporaryDirectory() as folder:
            path = Path(folder)
            report = export.bundle(path, plan(), result)
            self.assertEqual((path / "states.bin").read_bytes(), states)
            self.assertEqual((path / "replay.rnm").read_bytes(), raw)
            self.assertEqual(json.loads((path / "report.json").read_bytes()), report)
            with (path / "rows.csv").open() as stream:
                self.assertEqual(next(csv.DictReader(stream))["state_size"], "6")
        for changes in (dict(keys=[1]), dict(lag=[0]), dict(complete=[]), dict(complete_sha=""),
                        dict(trace=dict(trace.pack(), pcm_sha256="")), dict(hashes=["bad"]),
                        dict(states=[encode(b"bad")]), dict(video=[encode(frame[1:])])):
            with TemporaryDirectory() as tmp, self.subTest(changes=tuple(changes)), self.assertRaises(ValueError):
                export.bundle(Path(tmp), plan(), dict(result, replay=dict(packet, **changes)))
