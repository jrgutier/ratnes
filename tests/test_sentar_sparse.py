"""Sparse video, weak observations and replay from reset. No cartridge required."""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess
import unittest

from tools.sentar import smb_audit, smb_cadence, smb_cues, smb_follow, smb_ground
from tools.sentar import smb_launchers, smb_route, smb_scenes, smb_sparse, smb_track
from tools.sentar.smb_beam import advance, start_game


def readings():
    # One weak picture every three updates. The long stride repeats every
    # twenty pictures. One such stride lands in a gap with no visible floor.
    rows = []
    for i in range(126):
        t = 3*i+2*(i//20)
        rows.append([i, 3*i, 112., 141., t*5//2, 2, 120, 387, 990, 85])
    return rows


class TestSparseClock(unittest.TestCase):
    def test_consensus_survives_unseen_cycle(self):
        rows = readings()
        scenes = [dict(points=rows[:52]), dict(points=rows[64:])]
        self.assertTrue(smb_sparse.eligible(scenes))
        clock = smb_cadence.Display(scenes)
        self.assertEqual(clock.breaks, [20, 40, 60, 80, 100, 120])
        self.assertEqual(clock.row(119), 367)
        self.assertEqual(clock.row(120), 372)
        # The sound clock is smooth even at the boundary.
        a, b = [smb_sparse.sound(clock, t, rows[0], rows[-1]) for t in (357, 360)]
        self.assertAlmostEqual(b-a, 3.1)

    def test_abstain_on_few_strides_ordinary_rate_or_irregular_timestamps(self):
        rows = readings()
        self.assertIsNone(smb_cadence.cadence([rows[:10]]))
        self.assertEqual(smb_cadence.mark(0, 150, [20, 40, 60, 80]), [])
        self.assertIsNone(smb_cadence.fit(list(range(300))))
        self.assertIsNone(smb_cadence.fit([12]*8))
        for p in rows:
            p[1] = 2*p[0]
        self.assertIsNone(smb_cadence.cadence([rows]))
        for p in rows:
            p[1] = 3*p[0] + p[0]%2
        self.assertIsNone(smb_cadence.cadence([rows]))

    def test_half_tile_alias_requires_both_neighbours_and_excludes_repeats(self):
        data = [dict(bottom=[2]*19, main=[1]*19) for _ in range(4)]
        ticks = [0, 3, 6, 9]
        repair = smb_ground.sparse
        self.assertEqual(repair(data, ticks, [0, 7, 7, 14]), [0, 7, 15, 22])
        self.assertEqual(repair(data, ticks, [0, 7, 7, 7]), [0, 7, 7, 7])
        data[2]["repeat"] = True
        self.assertEqual(repair(data, ticks, [0, 7, 7, 14]), [0, 7, 7, 14])

    def test_global_registration_leaves_local_exceptions_in_place(self):
        points = readings()
        times = [p[1] for p in points]
        choices = [dict(root=t-4, scores=[3, 2, 0, 1]) for t in times]
        choices[6]["scores"] = [0, 1, 2, 3]
        scenes = [dict(points=points)]
        self.assertEqual(smb_audit.registration(dict(rows=choices), times, scenes, 0), -2)
        self.assertEqual(smb_audit.registration(dict(rows=choices), times, [dict(points=points[:15])], 0), 0)


class TestWeakSignals(unittest.TestCase):
    def test_reject_static_background_and_accumulate_moving_hits(self):
        rows = readings()[:10]
        shots = []
        for i, p in enumerate(rows):
            shots.append([i, 161-p[4], 176, 819, 190, 0])  # brighter, stationary
            x = 205 - (p[1]*3//2) - p[4]
            shots.append([i, x, 176, 579, -99, 0])
        tracks = smb_launchers.weak_tracks(shots, rows)
        self.assertEqual(len(tracks), 10)
        self.assertEqual(tracks[-1], [27, -24, 176, 165])
        self.assertEqual(smb_launchers.weak_tracks(shots[:6], rows), [])

    def test_chain_crosses_missing_pictures_but_ignores_static_decoys(self):
        rows = [dict(pose=[[200, 90, 0, 750, 1]]) for _ in range(14)]
        poses = [[80, 135, 1, 950, 0]]+[None]*13
        for i in (2, 3, 5, 6, 8, 9, 10):
            rows[i]["extra"] = [[80+5*i, 135, 1, 670, 0]]
        smb_scenes.continue_track(rows, [i*3 for i in range(14)], [123]*14, poses)
        self.assertEqual(poses[10][0], 130)
        self.assertIsNone(poses[4])
        self.assertIsNone(poses[-1])

    def test_weak_audio_abstains_and_synthetic_pattern_generalizes(self):
        scenes = [dict(level=world, points=[]) for world in (11, 41)]
        frames = [0]*1800
        times = list(range(50, 1550, 100))
        for j, i in enumerate(times):
            for dt, y in ((-3, 145), (0, 145), (3, 130.75)):
                t = i*smb_cues.RATE/100 + dt
                scenes[j%2]["points"].append([0, t, 110, y, 12, 0, 0, 370, 910, -1])
        self.assertFalse(smb_cues.detect(scenes, frames, 0)[0])
        for i in times+[1660]:
            for j in range(14):
                frames[i+j] = 1 << (10+j)
        found, report = smb_cues.detect(scenes, frames, 0)
        self.assertEqual(report["hits"], len(times))
        self.assertEqual(len(found), len(times)+1)
        self.assertAlmostEqual(found[-1][0], 16.60*smb_cues.RATE, places=4)

    def test_audio_changes_rank_but_allows_a_missing_jump(self):
        cues = smb_track.pulses([[30, 1.]])
        def trial(at):
            return sum(smb_track.sound_loss(t, cue, at == t, at if t > at else -100)
                       for t, cue in cues.items())
        self.assertEqual(trial(30), 0)
        self.assertEqual(trial(29), trial(31))
        self.assertLess(trial(31), trial(100))
        self.assertLess(trial(100), 100)

    @unittest.skipUnless(shutil.which("node"), "proposal detector needs Node")
    def test_underwater_centroid_ignores_white_and_cold_regions(self):
        script = Path(smb_scenes.__file__).with_name("smb_survey.js")
        test = "const d=require(process.argv[1]);console.log(JSON.stringify(d.swimming(require('fs').readFileSync(0))))"
        data = bytearray([31, 16, 170])*256*240
        for x0, y0, color in [(70, 95, (120, 30, 12)), (123, 45, (220, 220, 220))]:
            for y in range(y0, y0+16):
                for x in range(x0, x0+16):
                    k = 3*(y*256+x)
                    data[k:k+3] = bytes(color)
        result = json.loads(subprocess.check_output(["node", "-e", test, str(script)], input=data))
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0][:2], [70, 95])
        self.assertEqual(result[0][-1], 0)


class TwoExits:
    """The earlier exit looks as good at the time but misses a later encounter."""
    reset = bytes(2070)

    def step(self, state, pad):
        c = bytearray(state)
        if not state[0x770]:
            if pad == 8:
                c[0x770], c[0x772], c[14] = 1, 3, 7
                c[0x7f8] = 3
            return bytes(c)
        c[9] += 1
        t = c[9]
        c[14] = 8
        c[0x86] = c[0x217] = 60
        c[0x214] = 144
        if not c[12] and t in (5, 6) and pad & 32:
            c[12], c[14] = t, 3
        if c[12] == 6 and t == 12 and pad & 1:
            c[0x7e2], c[14] = 1, 5
        return bytes(c)


def two_rooms():
    room = dict(size=2, level=11, goal="pipe", mode="score", first=0, end=7,
                coins=0, score=0, timer=300)
    flag = dict(room, goal="flag", end=18, score=10)
    job = dict(method="track", name="test", observations="measured",
               rooms=[room, flag], marks=[], signals=[], width=8)
    rows = [[i, t, 60., 145., 0, 0, 0, 300, 950, 0] for i, t in enumerate((1, 4, 7, 10))]
    return dict(boot=0, stages=[job], observations=dict(measured=rows), version=1)


class TestCompetingExits(unittest.TestCase):
    def test_later_observations_choose_the_exit_from_reset(self):
        plan = two_rooms()
        copy = deepcopy(plan)
        result = smb_route.search(TwoExits(), plan)
        self.assertEqual(plan, copy)
        self.assertEqual(result, smb_route.search(TwoExits(), json.loads(json.dumps(plan))))
        report = result["stages"][0]
        self.assertEqual(report["visits"], [1, 2])
        self.assertEqual(report["rejected"][0]["after"], 5)
        self.assertEqual([r["accepted"] for r in report["rooms"]], [6, 12])
        self.assertTrue(result["pads"][5] & 32)
        self.assertTrue(result["pads"][-1] & 1)
        seed, _ = start_game(TwoExits(), 0)
        state = advance(TwoExits(), seed, result["pads"])
        self.assertEqual((state[14], state[12], state[0x7e2]), (5, 6, 1))

    def test_no_invented_exit_when_hud_is_unreachable(self):
        plan = two_rooms()
        plan["stages"][0]["rooms"][-1]["coins"] = 1
        with self.assertRaisesRegex(ValueError, "no sparse route"):
            smb_route.search(TwoExits(), plan)

    def test_phase_replay_rechecks_the_prefix(self):
        plan = two_rooms()
        parts = smb_follow.split(plan["stages"][0], plan["observations"]["measured"])
        seed, _ = start_game(TwoExits(), 0)
        with self.assertRaisesRegex(smb_track.Miss, "missed"):
            smb_follow.replay(TwoExits(), seed, bytes(6), parts, [dict(accepted=6)])

    def test_ending_must_match_absolute_scroll_and_counters(self):
        c = bytearray(TwoExits.reset)
        c[0x770], c[0x71a], c[0x71c] = 2, 5, 101
        goal = dict(goal="axe", level=84, score=0, timer=0, coins=0)
        part = [(goal, [[0, 1, 0, 0, 97]])]
        stats = [dict(accepted=0, base=1280)]
        self.assertEqual(smb_follow.replay(TwoExits(), c, b"", part, stats), c)
        c[0x71c] += 1
        with self.assertRaisesRegex(smb_track.Miss, "scroll"):
            smb_follow.replay(TwoExits(), c, b"", part, stats)
        c[0x71c] -= 1
        c[0x7ee] = 1
        with self.assertRaisesRegex(smb_track.Miss, "missed"):
            smb_follow.replay(TwoExits(), c, b"", part, stats)

    def test_diversity_retains_a_different_motion_when_beam_is_full(self):
        options = {}
        for i in range(12):
            c = bytearray(TwoExits.reset)
            c[0x57] = 32 if i == 10 else 40
            options[i] = i, bytes(c), bytes([i]), -1
        kept = smb_track.diverse(options, 4)
        self.assertEqual(len(kept), 4)
        self.assertEqual({v[0] for v in kept}, {0, 1, 2, 10})

    def test_declines_keys_states_windows_overlaps_and_unordered_observations(self):
        for name, value in (("pads", [130]), ("state", "1234"), ("windows", []),
                            ("first", 2), ("timer", True), ("size", 4), ("end", 100000)):
            plan = two_rooms()
            plan["stages"][0]["rooms"][0][name] = value
            with self.subTest(field=name), self.assertRaises(ValueError):
                smb_route.check(plan)
        for field, invalid in (("through", 0), ("marks", [[1, 130, 112, 78]]),
                               ("signals", [[20, 2]]), ("width", 0)):
            plan = two_rooms()
            plan["stages"][0][field] = invalid
            with self.subTest(field=field), self.assertRaises(ValueError):
                smb_route.check(plan)
        plan = two_rooms()
        plan["observations"]["measured"][1][1] = 1
        with self.assertRaisesRegex(ValueError, "ordered"):
            smb_route.check(plan)
