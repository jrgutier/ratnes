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

    def test_alias_before_braking_needs_independent_playfield_evidence(self):
        rows = [dict(bottom=[80]*19, main=[100]*19) for _ in range(4)]
        times = [0, 3, 6, 9]

        def scroll(next_step=4):
            return smb_ground.sparse(rows, times, [0, 7, 7, 7+next_step])

        self.assertEqual(scroll(), [0, 7, 7, 11])
        mid = rows[2]["main"]
        mid[10] = 74
        self.assertEqual(scroll(), [0, 7, 15, 19])
        self.assertEqual(scroll(0), [0, 7, 7, 7])
        mid[5] = 55
        self.assertEqual(scroll(), [0, 7, 7, 11])
        mid[5] = 100
        rows[2]["repeat"] = True
        self.assertEqual(scroll(), [0, 7, 7, 11])
        rows[2]["repeat"] = False
        rows[2]["bottom"][10] = 500
        self.assertEqual(scroll(), [0, 7, 7, 11])

    def test_sprint_to_a_full_stop_requires_a_clear_preference(self):
        rows = [dict(bottom=[80]*19, main=[120]*19) for _ in range(6)]
        times = [3*n for n in range(len(rows))]
        x = [0, 7, 15, 22, 22, 22]
        rows[4]["main"][10] = 60
        self.assertEqual(smb_ground.sparse(rows, times, x), x)
        rows[4]["main"][10] = 59
        goal = [0, 7, 15, 22, 30, 30]
        self.assertEqual(smb_ground.sparse(rows, times, x), goal)
        self.assertEqual(smb_ground.sparse(rows, times, [0, 7, 7, 14, 14, 14]), goal)
        rows[4]["repeat"] = True
        self.assertEqual(smb_ground.sparse(rows, times, x), x)


class TestWeakSignals(unittest.TestCase):
    def test_optional_audio_abstains_quietly_without_hiding_required_errors(self):
        from unittest.mock import patch
        from tools.sentar.smb_audio import spectra
        scenes = [dict(points=readings())]
        before = deepcopy(scenes)
        error = subprocess.CalledProcessError(1, ["ffmpeg"], stderr=b"no audio")
        with patch.object(smb_cues, "takeoffs", return_value=range(12)), \
                patch("subprocess.run", side_effect=error) as decode:
            status = smb_cues.measure(scenes, "silent.mp4", 0.)
            self.assertEqual(status, dict(reason="no decodable soundtrack"))
            self.assertEqual(decode.call_args.kwargs["stderr"], subprocess.PIPE)
            with self.assertRaises(subprocess.CalledProcessError):
                spectra(path="silent.mp4")
            self.assertIsNone(decode.call_args.kwargs["stderr"])
        self.assertEqual(scenes, before)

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

    def test_motion_recovers_mirrored_low_contrast_launcher(self):
        rows = readings()[:14]
        shots = []
        for i, p in enumerate(rows):
            # An object moves left. Even the clearest individual match
            # faces right. Omit a picture in the middle of the flight.
            if i != 6:
                x = 200 - (p[1]*3//2) - p[4]
                shots.append([i, x, 160, 540, 240, 0])
                shots.append([i, x+1, 160, 514, 25, 0])
        tracks = smb_launchers.weak_tracks(shots, rows)
        self.assertEqual(tracks, [[p[1], -24, 160, 200-p[1]*3//2] for i, p in enumerate(rows)
                                  if i != 6])
        # Five distinct instants, even with two hypotheses each, cannot
        # establish a trajectory without corroboration from facing.
        self.assertEqual(smb_launchers.weak_tracks(shots[:10], rows), [])

    def test_reject_disconnected_launcher_pairs(self):
        rows = readings()[:14]
        shots = [[i, 210-rows[i][1]*3//2-rows[i][4], 176, 680, -160, 0]
                 for i in (0, 1, 12, 13)]
        self.assertEqual(smb_launchers.weak_tracks(shots, rows), [])

    def test_reject_sparse_lines_and_prefer_existing_oriented_hits(self):
        rows = readings()[:18]
        shots = [[i, 70+rows[i][1]*3//2-rows[i][4], 192, 520, 0, 0]
                 for i in (0, 3, 6, 9, 12, 15)]
        self.assertEqual(smb_launchers.weak_tracks(shots, rows), [])
        strong = [[i, 70+rows[i][1]*3//2-rows[i][4], 192, 600, 110, 0]
                  for i in range(3, 8)]
        shifted = [[i, 74+rows[i][1]*3//2-rows[i][4], 192, 535, -185, 0]
                   for i in range(9)]
        self.assertEqual(smb_launchers.weak_tracks(shifted+strong, rows),
                         [[rows[i][1], 24, 192, 70+rows[i][1]*3//2] for i in range(3, 8)])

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

    def test_visual_proposal_reinstates_audio_once_for_comparison(self):
        class Jump:
            def step(self, state, pad):
                c = bytearray(state)
                c[0x1d], c[0x9f], c[14] = pad & 1, 252, 8
                return bytes(c)
        model = Jump()
        cues = smb_track.pulses([[30, 1.]])
        def price(path):
            return smb_track.score_sound(model, bytes(2048), 28, path, cues)
        self.assertEqual(price([0, 0, 1, 1, 1]), 0)
        self.assertEqual(price([0, 1, 1, 1, 0]), price([0, 0, 0, 1, 0]))
        self.assertGreater(price(bytes(5)), price([0, 0, 0, 1, 0]))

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


class DelayedPickup(TwoExits):
    """Missing a pickup between pictures blocks the flag much later."""
    def step(self, state, pad):
        if not state[0x770]:
            return super().step(state, pad)
        c = bytearray(state)
        t = c[9] + 256*c[10] + 1
        c[10], c[9] = divmod(t, 256)
        c[0x71a], c[0x71c] = divmod(t*5//2, 256)
        c[14], c[0x217], c[0x214] = 8, 60, 144
        if t == 243 and pad & 1:
            c[0x7e2] = c[0x7ee] = 1
        if t == 1090 and c[0x7ee]:
            c[14], c[0x7e2] = 5, 2
        return bytes(c)


class TestDistantConflict(unittest.TestCase):
    def test_forward_momentum_only_after_an_earlier_brake(self):
        from tools.sentar.smb_search import RUN

        class Wall(TwoExits):
            def step(self, state, pad):
                if not state[0x770]:
                    return super().step(state, pad)
                c = bytearray(state)
                c[9] += 1
                tick = c[9]
                c[14], c[0x217], c[0x86], c[0x214] = 8, 114, 114, 144
                if tick == 55 and pad & 128:
                    c[14] = 6
                if tick == 220:
                    # The wall responds to Right+B regardless of A.
                    c[12] = int(pad & RUN == RUN)
                    if c[12]:
                        c[0x217] = 140  # Costly for one picture
                if tick >= 225 and not c[12]:
                    c[0x217] = 104
                if tick == 240 and c[12]:
                    c[14], c[0x7e2] = 5, 1
                return bytes(c)

        lift = Wall()
        seed, _ = start_game(lift, 0)
        rows = [[i, i, 114., 145., 0, 0, 0, 300, 900, 0] for i in range(1, 241)]
        job = dict(width=1, level=11, mode="score", goal="flag", end=248,
                   score=10, coins=0, timer=300, signals=[])
        (path, stats), = smb_track.track(lift, seed, 1, job, rows)
        self.assertEqual(stats["strategy"], "momentum")
        self.assertTrue(55 < stats["trials"][-1][0] < 220)
        self.assertFalse(path[54] & 128)
        self.assertEqual(path[219], RUN)
        self.assertTrue(smb_track.valid(advance(lift, seed, path), job))

    def problem(self):
        model = DelayedPickup()
        rows = [[i, t, 60., 145., t*5//2, int(t >= 243), 10*int(t >= 243), 300, 900, 0]
                for i, t in enumerate(range(1, 1097, 3))]
        job = dict(width=1, level=11, mode="score", goal="flag", end=1098,
                   score=20, coins=1, timer=300, signals=[])
        seed, _ = start_game(model, 0)
        return smb_track.Beam(model, seed, 1, job, rows)

    def test_recover_before_the_missed_pickup_even_with_wrong_final_score(self):
        beam = self.problem()
        (path, stats), = beam.solve(None)
        self.assertEqual(stats["strategy"], "diverse")
        self.assertLess(stats["trials"][-1][0], 243)
        self.assertTrue(path[242] & 1)
        self.assertEqual(len(path), 1090)
        self.assertLessEqual(len(beam.saved), 24)
        self.assertEqual(beam.saved[0][0], 1)
        self.assertEqual(beam.saved[-1][0] - beam.saved[-16][0], 15*24)
        seed, _ = start_game(beam.lift, 0)
        self.assertTrue(smb_track.valid(advance(beam.lift, seed, path), beam.job))

    def test_a_single_bad_counter_or_missing_digits_do_not_trigger_recovery(self):
        beam = self.problem()
        beam.pictures[10][0][5] = 1
        for t in range(13, 49, 3):
            beam.pictures[t][0][5:7] = [-1, -1]
        self.assertIsNone(beam.conflict(bytes(240), counters=True))
        self.assertIsNone(beam.conflict(bytes(300)))
        self.assertLessEqual(beam.conflict(bytes(300), counters=True), 244)


class TestCompetingExits(unittest.TestCase):
    def test_costly_recovery_compares_both_rooms_and_reuses_the_previews(self):
        from unittest.mock import patch
        plan = two_rooms()
        search = smb_follow.Search(TwoExits(), plan["stages"][0], plan["observations"]["measured"])
        seed, _ = start_game(search.lift, 0)

        def exits(state, delay, path, reports, phase):
            if not path:
                return [smb_follow.Branch(state, delay, bytes(t), [dict(loss=loss)], {})
                        for t, loss in ((5, 1), (6, 7))]
            # Both entrances reach the goal, but the earlier one
            # requires a recovery and fits the following room poorly.
            late = len(path) == 6
            report = dict(loss=2 if late else 13, recovered=not late)
            return [smb_follow.Branch(state, delay, path+b"X", reports+[report], {})]

        with patch.object(search, "expand", side_effect=exits) as visit:
            result = search.walk(seed, 0, b"", [], {})
        self.assertEqual(visit.call_count, 3)
        self.assertEqual(result[1], bytes(6)+b"X")
        self.assertEqual(search.comparisons, [dict(room=0, exits=[5, 6], losses=[14, 9], preferred=1)])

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

    def test_second_pass_rechecks_all_exits(self):
        plan = two_rooms()
        stage = dict(method="retime", name="polish", observations="measured", motion=True)
        plan["stages"].append(stage)
        result = smb_route.search(TwoExits(), plan)
        self.assertEqual(result["stages"][-1]["recheck"], {"exits": 2})
        stage["through"] = 11
        with self.assertRaisesRegex(smb_track.Miss, "missed"):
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


class TestPlayerPatches(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "patch measurement needs Node")
    def test_redetect_other_pose_at_separate_center_without_fold_leakage(self):
        script = Path(smb_scenes.__file__).with_name("smb_patches.js")
        a, b = "sky"+"01"*8, "sky"+"02"*8
        labels = [[a, 0, None]]*5 + [[b, 0, None]]*5
        labels += [[a, 1, [0, -25]], ["dark"+"01"*8, 1, [0, -25]]]
        labels += [[a, 0, [0, -25]], [a, 1, None]]
        images = bytearray([24, 35, 50])*36*44*len(labels)

        def draw(buf, index, code):
            for y in range(16):
                for x in range(16):
                    k = 3*((index*44+y+14)*36+x+10)
                    level = (x*11+y*127+x*y*code*19) % 241
                    buf[k:k+3] = bytes([level, 220 if code == 1 else 20, 255-level])

        for i in range(10):
            draw(images, i, 1 if i < 5 else 2)
        nearby = bytearray(images)
        for i in range(10, 14):
            draw(nearby, i, 2)
        js = ("const b=require('fs').readFileSync(0), n=b.length/2;"
              "const measure=require(process.argv[1]).measure;"
              "const labels=JSON.parse(process.argv[2]);"
              "const result=measure(b.subarray(0,n), labels, b.subarray(n));"
              "process.stdout.write(JSON.stringify(result));")
        out = subprocess.check_output(["node", "-e", js, str(script), json.dumps(labels)],
                                      input=images+nearby)
        result = json.loads(out)
        self.assertEqual(result[10][:3], [0, -25, 1])
        self.assertEqual(result[10][4], "02"*8)
        self.assertTrue(result[10][6])
        self.assertIsNone(result[11])  # Different background.
        self.assertIsNone(result[12])  # Insufficient data in the other fold.
        self.assertLess(result[13][2], .68)  # No separate detection.

    def test_regular_clock_stops_local_replay_delay_becoming_the_target(self):
        from tools.sentar.smb_fit import stable_clock, local_time
        rows = [dict(nominal=3*i, row=3*i, offset=0) for i in range(250)]
        for i in range(80, 120):
            rows[i].update(row=3*i-1, offset=-1)
        self.assertEqual(local_time(rows, 100), 299)
        self.assertTrue(stable_clock(rows))
        self.assertFalse(stable_clock(rows[:120]))
        self.assertFalse(stable_clock(rows[:155]))
        rows[75]["nominal"] += 2
        self.assertFalse(stable_clock(rows))

    def test_regular_clock_uses_the_last_completed_update_before_nominal_picture(self):
        from tools.sentar.smb_fit import targets
        from tools.sentar.smb_trace import encode

        observations = [[100, 0, 40, 145, 0, 0, 0, 0, 800, 0]]
        plan = dict(stages=[dict(observations="v")], observations={"v": observations})
        rows = [dict(picture=i, nominal=3*i, row=3*i, offset=0) for i in range(250)]
        for i in range(80, 120):
            rows[i].update(row=3*i-1, offset=-1)
        frame = bytearray(2048)
        frame[0x770], frame[14] = 1, 8
        packet = dict(t0=0, rows=750, complete=list(range(750)),
                      trace={"ram": encode(bytes(frame)*750)})
        patches = {100: [41, 144, .9, .8]}
        self.assertEqual(next(targets(plan, packet, rows, patches))[1:4], [299, 41, 144])
        self.assertEqual(next(targets(plan, packet, rows[:125], patches))[1], 298)
        packet["complete"].remove(299)
        self.assertEqual(next(targets(plan, packet, rows, patches))[1], 298)
        self.assertEqual(observations[0][1:4], [0, 40, 145])

    def test_pose_label_requires_a_unique_supported_picture(self):
        from tools.sentar.smb_repair import loss, wrong_pose
        from tools.sentar.smb_retime import motion_targets
        obs = [[i, i, 40, 140, 0, 0, 0, 0, 940 if i else 600, 0] for i in range(3)]
        tag = "3023312200004040"
        job = dict(method="retime", name="fine", observations="v", motion=True, poses=[[1, tag]])
        smb_route.check_job(job, {"v": obs})
        for bad in ([], [[0, tag]], [[1, tag], [1, tag]], [[1, "00"]], [[3, tag]],
                    [[1, "z"*16]], [[1, 0]], [[1]], [2]):
            with self.assertRaisesRegex(ValueError, "pose"):
                smb_route.check_job(dict(job, poses=bad), {"v": obs})
        with self.assertRaisesRegex(ValueError, "pose"):
            smb_route.check_job(dict(job, motion=False), {"v": obs})
        state = bytearray(2048)
        state[0x215:0x224:4], state[0x216:0x224:4] = bytes.fromhex(tag[:8]), bytes.fromhex(tag[8:])
        measured = obs[1]+[bytes.fromhex(tag)]
        targets = motion_targets(job, obs)
        self.assertEqual(targets[1], measured)
        self.assertEqual(targets[2], obs[2])
        self.assertEqual(len(obs[1]), 10)
        self.assertFalse(wrong_pose(state, measured))
        self.assertEqual(loss(state, measured), loss(state, obs[1]))
        state[0x216] ^= 64
        self.assertAlmostEqual(loss(state, measured)-loss(state, obs[1]), 4)

    @unittest.skipUnless(shutil.which("node"), "patch measurement needs Node")
    def test_offset_across_blocks_and_no_training_on_the_same_picture(self):
        script = Path(smb_scenes.__file__).with_name("smb_patches.js")
        probe = ("const data=require('fs').readFileSync(0);"
                 "const values=require(process.argv[1]).measure(data,JSON.parse(process.argv[2]));"
                 "process.stdout.write(JSON.stringify(values))")
        labels = [["a", 0]]*5 + [["a", 1]] + [["b", 0]]*6 + [["c", 1]]*5 + [["c", 0]]
        data = bytearray([25, 30, 50])*36*44*len(labels)
        for k, (name, fold) in enumerate(labels):
            if name == "c":
                continue
            dx, dy = (3, -6) if fold else (0, 0)
            for y in range(16):
                for x in range(16):
                    j = 3*((44*k+14+dy+y)*36 + 10+dx+x)
                    data[j:j+3] = bytes([200, 35+(11*x+3*y)%140, 13])
        output = subprocess.check_output(["node", "-e", probe, str(script), json.dumps(labels)], input=data)
        matches = json.loads(output)
        self.assertEqual(matches[5][:3], [3, -6, 1])
        self.assertLess(matches[5][3], matches[5][2])
        self.assertTrue(all(v is None for j, v in enumerate(matches) if j != 5))

    def test_changed_recording_is_rejected_before_scoring(self):
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from unittest.mock import patch
        from tools.sentar import smb_patches
        with TemporaryDirectory() as temp, patch.object(smb_patches, "read_video") as decode:
            decode.side_effect = lambda sink, opts: sink.append(0., bytes(256*240*3))
            with self.assertRaisesRegex(ValueError, "recording changed"):
                opts = SimpleNamespace(skip=0, locate_screen=False)
                smb_patches.extract(opts, Path(temp), "other", [(0, 10, 14, "a", 1)], temp)

    def test_consensus_clock_respects_holds_periodic_steps_and_real_shifts(self):
        from tools.sentar.smb_fit import local_time
        rows = [dict(nominal=3*i+12, row=3*i+14, offset=2) for i in range(50)]
        rows[20].update(offset=-2, row=70)
        self.assertEqual(local_time(rows, 20), 74)
        rows[20]["repeat"] = 1
        self.assertEqual(local_time(rows, 20), 70)
        rows[20]["repeat"] = 0
        rows[21]["nominal"] += 2
        self.assertEqual(local_time(rows, 20), 70)

    def test_time_and_camera_come_from_the_same_complete_update(self):
        from tools.sentar import smb_fit
        from tools.sentar.smb_trace import encode
        state = bytearray(2048)
        state[0x770], state[14], state[0x71a] = 1, 8, 8
        partial = bytearray(state)
        partial[0x71a] = 0
        packet = dict(rows=4, t0=0, complete=[0, 1, 3],
                      trace=dict(ram=encode(bytes(2048)+state+partial+state)))
        obs = [7, 0, 114, 128, 2051, 0, 0, 324, 950, 120]
        plan = dict(stages=[dict(observations="room")], observations=dict(room=[obs]))
        rows = [dict(picture=7, row=3)]
        result, = smb_fit.targets(plan, packet, rows, {7: [112, 130, .92, .3]})
        self.assertEqual(result, [7, 1, 112, 130, 2051, 0, 0, 324, 920, 0])
        weak, = smb_fit.targets(plan, packet, rows, {7: [115, 127, .5, .3]})
        self.assertEqual(weak[8:], [-1, 0])
        self.assertEqual(obs[8:], [950, 120])


class SideStep:
    """Horizontal movement is visible, but a hidden byte may never reset."""
    def __init__(self, sticky):
        self.sticky = sticky

    def step(self, state, pad):
        c = bytearray(state)
        c[9] += 1
        if c[9] <= 7 and pad & 128:
            c[0x86] += 2
        if c[9] >= 10:
            c[0x86] = 0
        if self.sticky and pad:
            c[-1] = 1
        c[0x217] = 40+c[0x86]
        return bytes(c)


class TestLocalSearch(unittest.TestCase):
    def test_wider_arc_search_respects_sound_and_exact_rejoin(self):
        from tools.sentar.smb_repair import Window

        class Hop:
            def step(self, state, pad):
                c = bytearray(state)
                c[9] += 1
                c[0x1d] = pad & 1
                c[0x9f] = 251 if pad & 1 else 0
                c[255] = 128 if pad & 1 and not state[0x1d] else 0
                c[0x214] = 104 if pad & 1 else 120
                return bytes(c)

        seed = bytearray(2070)
        seed[14], seed[0x770], seed[0x214], seed[0x217] = 8, 1, 120, 40
        original = bytearray(45)
        original[7:9] = b"\1\1"
        states, lift = [bytes(seed)], Hop()
        for pad in original:
            states.append(lift.step(states[-1], pad))
        targets = {t: [t, t, 40, 105 if t in (5, 6) else 121, 0, 0, 0, 0, 950, 0]
                   for t in range(2, 15)}
        stats = dict(expanded=0, followed=0, rejoined=0, sound_vetoes=0, edits=[])
        window = Window(lift, original, states, targets, [5, 6, 8, 9], 40, stats, 4)
        gain, keys, end = window.search()
        self.assertEqual([t for t, pad in enumerate(keys, window.first) if pad & 1], [5, 6])
        window.audio = smb_track.pulses([(8, 1.)])
        self.assertFalse(window.preserves_cues(keys, end))
        self.assertEqual(stats["sound_vetoes"], 1)
        window.audio = smb_track.pulses([(5, 1.)])
        self.assertTrue(window.preserves_cues(keys, end))
        final = states[-1]
        window.apply(gain, keys, end)
        self.assertEqual(advance(lift, bytes(seed), original), final)
        self.assertEqual(stats["edits"][0]["ordered_edges"], 2)

    def test_ordered_transitions_preserve_feasible_edges_and_boundary(self):
        from itertools import combinations
        from tools.sentar.smb_repair import transitions
        stop = 10
        for edges in ([], [2], [3, 4], [3, 5, 6, 9], [6, 8, 9, 10]):
            paths = {()}
            for t in range(2, stop+1):
                after = set()
                for path in paths:
                    for edge, cost, used in transitions(edges, len(path), t, stop, 2):
                        seq = path+(t,) if edge else path
                        self.assertEqual(used, len(seq))
                        self.assertAlmostEqual(cost, .35*abs(t-edges[used-1]) if edge else 0.)
                        after.add(seq)
                paths = after
            expected = {p for p in combinations(range(2, stop+1), len(edges))
                        if all(abs(t-u) <= 2 for t, u in zip(p, edges))}
            self.assertEqual(paths, expected)

    def test_entrance_clutter_moves_with_background_and_is_out_of_reach(self):
        rows = [[i, 3*i+1, 52-i, 48+i%2, i, 0, 0, 0, 800, 0] for i in range(9)]
        rows.append([9, 28, 70, 166, 0, 0, 0, 0, 800, 0])
        copy = deepcopy(rows)
        self.assertEqual(smb_track.entrance_clutter(rows, 1, 193), list(range(9)))
        self.assertEqual(rows, copy)
        self.assertEqual(smb_track.entrance_clutter(rows, 1, 48), [])
        self.assertEqual(smb_track.entrance_clutter(rows[:5], 1, 193), [])
        self.assertEqual(smb_track.entrance_clutter(rows, 1, 249), [])
        rows[3][1] += 18
        self.assertEqual(smb_track.entrance_clutter(rows, 1, 193), [])

    def test_move_in_a_window_requires_byte_exact_rejoin(self):
        from tools.sentar.smb_retime import retime
        seed = bytearray(2070)
        seed[14], seed[0x770], seed[0x214], seed[0x217] = 8, 1, 120, 40
        pads = bytes(50)
        targets = [[t, t, 40+2*min(t-1, 6), 121, 0, 0, 0, 0, 900, 0] for t in range(2, 10)]
        for sticky in (False, True):
            model = SideStep(sticky)
            revised, stats = retime(model, bytes(seed), pads, {"motion": True}, targets)
            self.assertEqual(advance(model, bytes(seed), pads), advance(model, bytes(seed), revised))
            if sticky:
                self.assertEqual(revised, pads)
                self.assertFalse(stats["motion"]["edits"])
            else:
                self.assertTrue(stats["motion"]["edits"])
                self.assertTrue(any(v & 128 for v in revised))
                self.assertEqual(stats["loss"], 0)
                self.assertFalse(any(v & 1 for v in revised))

    def test_unchanged_destination_cannot_hide_unexpected_pipe_scroll(self):
        from tools.sentar.smb_repair import compatible
        previous = bytearray(2070)
        previous[14], previous[0x71c] = 3, 45
        changed = bytearray(previous)
        changed[0x71c] += 1
        self.assertTrue(compatible(changed, previous))
        changed[0x71c] += 1
        self.assertFalse(compatible(changed, previous))
        changed[0x71c], changed[0x7ee] = 45, 1
        self.assertFalse(compatible(changed, previous))

    def test_refinement_flag_cannot_supply_inputs(self):
        plan = two_rooms()
        plan["stages"].append(dict(method="retime", observations="measured",
                                   name="timing", motion=[130, 131]))
        with self.assertRaisesRegex(ValueError, "boolean"):
            smb_route.check(plan)

    def test_flag_refinement_preserves_the_exact_camera(self):
        from tools.sentar.smb_repair import compatible
        for mode in (4, 5):
            previous = bytearray(2070)
            previous[14] = mode
            changed = bytearray(previous)
            self.assertTrue(compatible(changed, previous))
            changed[0x71c] = 1
            self.assertFalse(compatible(changed, previous))

    def test_start_candidates_can_rejoin_during_the_pipe(self):
        from tools.sentar.smb_title import rejoin_limit
        run = dict(pads=[0]*150, stages=[dict(steps=150)])
        self.assertEqual(rejoin_limit(run), 150)
        run["stages"][0]["rooms"] = [dict(accepted=50), dict(origin=85)]
        self.assertEqual(rejoin_limit(run), 85)


class TestAttemptSelection(unittest.TestCase):
    def test_sky_proposals_skip_flash_and_require_a_stable_interval(self):
        from tools.sentar.smb_attempt import rises
        areas = [0]*32+[3020]+[1700]*38+[0]*35+[3020]+[2510]*47
        self.assertEqual(list(rises(areas)), [33, 107])
        self.assertEqual(list(rises([2500]*20)), [0])
        self.assertEqual(list(rises([0]+[2500]*20)), [1])
        self.assertEqual(list(rises([0, 0]+[2500]*20)), [2])
        self.assertEqual(list(rises([0, 0, 0, 1950]*30)), [])
        self.assertEqual(list(rises([10]*42)), [])

    def test_amend_camera_only_after_repeated_timer_readings(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from tools.sentar import smb_attempt, smb_screen
        def digit(k):
            return [980 if j == k else 40 for j in range(10)]
        screen = dict(hud=dict(w=[digit(1), digit(1)], t=[digit(i) for i in (4, 0, 0)]))
        blank = dict(hud=dict(w=[digit(1), digit(1)], t=[digit(i) for i in (3, 2, 1)]))
        opts = SimpleNamespace(skip=0, video="demo")
        with (patch.object(smb_attempt, "propose", return_value=[2, 40]),
              patch.object(smb_screen, "first_frame", return_value=()),
              patch.object(smb_screen, "locate", return_value={}),
              patch.object(smb_attempt, "probe", side_effect=[[screen, blank], [screen]*8])):
            i, _, result = smb_attempt.opening(opts, {})
        self.assertEqual((i, opts.skip, result["opening_hits"]), (40, 0, 8))
        self.assertEqual(result["tried"], [2, 40])

    def test_calibrating_after_a_fade_keeps_the_clip_including_the_fade(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from tools.sentar import smb_attempt, smb_screen

        def digit(k):
            return [930 if j == k else 20 for j in range(10)]

        screen = dict(hud=dict(w=[digit(1), digit(1)], t=[digit(i) for i in (4, 0, 0)]))
        options = SimpleNamespace(skip=40, frames=4)
        bank = dict(opening="intact")
        bad = subprocess.CalledProcessError(1, "camera")
        with (patch.object(smb_screen, "first_frame", return_value=()) as frame,
              patch.object(smb_screen, "locate", side_effect=[bad, bad, dict(crt={})]),
              patch.object(smb_attempt, "probe", return_value=[screen, screen]) as check):
            fit = smb_attempt.clip_camera(options, bank)
        self.assertEqual([c.args[0].skip for c in frame.call_args_list], [40, 41, 42])
        self.assertEqual(check.call_args.args[-1], 2)
        self.assertEqual(fit["calibration"], dict(first=42, tried=[41, 42], opening_hits=2))
        self.assertEqual((options.skip, options.frames, bank["opening"]), (40, 4, "intact"))

    def test_calibration_retries_stop_at_eight_and_respect_clip_end(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from tools.sentar import smb_attempt, smb_screen
        bad = subprocess.CalledProcessError(1, "camera")
        for frames, attempts in [(None, 8), (20, 8), (4, 3), (1, 1)]:
            with (patch.object(smb_screen, "first_frame", return_value=()),
                  patch.object(smb_screen, "locate", side_effect=bad) as locate):
                with self.assertRaisesRegex(ValueError, "1-1 opening"):
                    smb_attempt.clip_camera(SimpleNamespace(skip=80, frames=frames), {})
            self.assertEqual(locate.call_count, attempts)

    def test_end_requires_final_timer_hold_and_subsequent_camera_movement(self):
        from tools.sentar.smb_attempt import ending
        rows = [[i, 3*i, min(i, 65)+147, 126, 500+max(i-100, 0),
                 6, 50, max(300, 310-i//6), 950, 0] for i in range(180)]
        timer = [[i*6, 310-i] for i in range(11)]
        scene = dict(level=84, points=rows, events=dict(timer=timer))
        # Move several pixels per picture until the hold.
        for p in rows[:65]:
            p[3] += 4*(65-p[0])
        self.assertEqual(ending(scene)["last"], 65)
        with self.assertRaisesRegex(ValueError, "held pose"):
            ending(dict(scene, points=rows[:96]))
        with self.assertRaisesRegex(ValueError, "countdown"):
            ending(dict(scene, events=dict(timer=timer[-4:])))
        with self.assertRaisesRegex(ValueError, "countdown"):
            ending(dict(scene, level=81))

    def test_automatic_selection_never_overrides_clip_options(self):
        import contextlib
        import io
        from tempfile import TemporaryDirectory
        from tools.sentar import route
        with TemporaryDirectory() as temp:
            base = ["rom", "--video", "capture", "--find-attempt", "-o", temp+"/out"]
            self.assertTrue(route.options(base+["--auto"]).locate_screen)
            for extra in ([], ["--auto", "--frames", "300"], ["--auto", "--raw"],
                          ["--auto", "--skip", "15"], ["--auto", "--fps", "30"]):
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    route.options(base+extra)


class CounterLift:
    """A jump changes the bonus timing. Two paths may share visible RAM forever."""
    reset = bytes(2070)

    def __init__(self, sticky=False):
        self.sticky = sticky

    def step(self, state, key):
        c = bytearray(state)
        tick = c[0] = c[0]+1
        c[14] = 8 if tick < 22 else 4 if tick < 26 else 5
        if not c[-1] and key & 1 and tick < 22:
            c[-1] = tick
            c[0x1d], c[0x9f] = 1, 252
        first = 39 if c[-1] == 12 else 40
        n = min(20, max(0, tick-first+1))
        if tick >= 60 and not self.sticky:
            c[-1] = 0
        c[0x7de:0x7e3] = bytes(map(int, str(100+5*n).zfill(5)))
        c[0x7f9], c[0x7fa] = divmod(20-n, 10)
        c[0x770] = 2 if tick == 70 else 1
        return bytes(c)


class TestTimeBonus(unittest.TestCase):
    def setUp(self):
        self.rows = [[i, 39+3*i, 0., 0., 0, 0, 1050+150*i, 19-3*i, -1, 0] for i in range(7)]
        self.flag = dict(goal="flag", score=1000, timer=20, coins=0, signals=[], level=11)
        axe = dict(goal="axe", score=2000, timer=0, coins=0, level=84)
        self.parts = [(self.flag, self.rows), (axe, self.rows)]
        self.reports = [dict(accepted=26, origin=1, base=0), dict(accepted=70, origin=70, base=0)]
        self.path = bytes([130]*12+[131]*4+[130]*6+[0]*48)

    def test_earlier_slowdown_in_a_long_sprint_respects_the_evidence_boundary(self):
        from unittest.mock import patch
        from tools.sentar.smb_countdown import Approach
        from tools.sentar.smb_search import RUN
        pads = bytes([RUN]*33+[2]+[RUN]*420)
        a = Approach(None, pads, [], self.flag, [], {}, dict(target=470), 32, 510)
        a.launch = 430
        with patch.object(a, "prefix", return_value=(0., bytes(2070), b"")) as cost:
            self.assertEqual([trial[0] for trial in a.prefixes()], [32])
            self.assertGreater(cost.call_count, 0)
            a.floor = 35
            self.assertEqual(list(a.prefixes()), [])

    def test_require_several_distinct_consistent_decrements(self):
        from tools.sentar.smb_countdown import anchor
        rows = self.rows
        self.assertIsNone(anchor(self.flag, rows[:5]*4))
        self.assertIsNone(anchor(dict(self.flag, coins=3), rows))
        rows[0][6] += 10
        self.assertEqual(anchor(self.flag, rows)["votes"], 6)
        rows[1][4] += 1
        self.assertIsNone(anchor(self.flag, rows))
        rows[0][6] -= 10
        self.assertEqual(anchor(self.flag, rows)["target"], 39)
        rows[2][1] += 1
        self.assertIsNone(anchor(self.flag, rows))

    def search(self, lift, marks=()):
        from tools.sentar.smb_countdown import refine
        p = refine(lift, lift.reset, self.path, self.parts, self.reports, marks)
        self.assertEqual(len(p), len(self.path))
        self.assertEqual(smb_follow.replay(lift, lift.reset, p, self.parts, self.reports),
                         advance(lift, lift.reset, self.path))
        return p

    def test_change_a_real_press_rejoin_and_enforce_during_recheck(self):
        lift = CounterLift()
        out = self.search(lift)
        stat = self.reports[0]["countdown"]
        self.assertEqual((stat["target"], stat["before"], stat["rejoined"]), (39, 40, 60))
        self.assertEqual(stat["takeoff"], [13, 12])
        self.assertTrue(out[11] & 1)
        self.assertEqual(out[39:], self.path[39:])
        with self.assertRaisesRegex(smb_track.Miss, "lost time bonus"):
            smb_follow.replay(lift, lift.reset, self.path, self.parts, self.reports)
        self.path = out
        self.assertEqual(self.search(lift), out)
        self.assertNotIn("tested", self.reports[0]["countdown"])

    def test_preview_can_change_the_next_entry_before_committing_a_suffix(self):
        from unittest.mock import patch
        from tools.sentar import smb_countdown
        lift = CounterLift()
        shift = 100
        original = self.path[:26], dict(self.reports[0], accepted=126, origin=101)
        rows = [p[:1]+[p[1]+shift]+p[2:] for p in self.rows]
        following = dict(level=12, first=0), [[1, 171]]
        args = lift, lift.reset, 101, original, self.flag, rows, following

        def enter(lift, c, tick, level):
            self.assertEqual((level, tick), (12, c[0]))
            return (70 if c[-1] == 12 else 91), c

        with patch.object(smb_countdown, "transition", side_effect=enter):
            keys, stats = smb_countdown.forecast(*args, [])
            self.assertIsNone(smb_countdown.forecast(*args, [[111, 0]]))
            self.assertIsNone(smb_countdown.forecast(*args[:3], (keys, stats), *args[4:], []))
        self.assertEqual(keys[:5], original[0][:5])
        self.assertEqual(len(keys), stats["accepted"]-shift)
        self.assertNotIn("flag_preview", original[1])
        note = stats["flag_preview"]
        self.assertEqual((note["before"], note["after"], note["expected"]), (191, 170, 171))
        self.assertEqual((note["target"], note["takeoff"]), (139, 112))
        self.assertTrue(smb_track.valid(advance(lift, lift.reset, keys), self.flag))
        self.assertTrue(smb_countdown.bonus(advance(lift, lift.reset, keys+bytes(13)), self.flag))
        with patch.object(smb_countdown, "transition", return_value=(91, b"")):
            self.assertIsNone(smb_countdown.forecast(*args, []))

    def test_identical_visible_state_cannot_hide_a_permanent_change(self):
        self.assertEqual(self.search(CounterLift(sticky=True)), self.path)
        hint = self.reports[0]["countdown"]
        self.assertGreater(hint["tested"], 0)
        self.assertNotIn("rejoined", hint)

    def test_countdown_can_distinguish_one_jump_from_two(self):
        class Twice(CounterLift):
            def step(self, state, key):
                c = bytearray(super().step(state, key))
                if c[0] == 17 or c[0] >= 22:
                    c[0x1d] = 0
                if 18 <= c[0] <= 21 and key & 1:
                    c[0x1d], c[0x9f] = 1, 252
                return bytes(c)

        self.path = self.path[:18]+bytes([131])+self.path[19:]
        reports = deepcopy(self.reports)
        self.flag["signals"] = [[19.2, 1.]]
        self.assertEqual(self.search(Twice()), self.path)
        self.assertNotIn("removed_takeoff", self.reports[0]["countdown"])
        self.reports = deepcopy(reports)
        self.flag["signals"] = []
        self.assertEqual(self.search(Twice(), [[11, 0]]), self.path)
        self.reports = reports
        out = self.search(Twice())
        self.assertEqual(self.reports[0]["countdown"]["removed_takeoff"], 19)
        self.assertTrue(out[11] & 1)
        self.assertFalse(out[18] & 1)
        self.assertEqual(out[39:], self.path[39:])

    def test_keep_prior_projectile_and_later_room_intact(self):
        self.assertEqual(self.search(CounterLift(), [[11, 0]]), self.path)
        self.assertEqual(self.search(CounterLift(), [[55, 0]]), self.path)
        self.reports[1]["origin"] = 60
        self.assertEqual(self.search(CounterLift()), self.path)
        self.assertNotIn("rejoined", self.reports[0]["countdown"])


class SprintLift:
    """An early turn leaves a hidden fraction until the next flag."""
    reset = bytes(2070)

    def __init__(self, sticky=False, shot=False, ghost=False):
        self.sticky, self.shot, self.ghost = sticky, shot, ghost

    def step(self, state, pad):
        c = bytearray(state)
        t = c[0] = state[0]+1
        c[14], c[0x770] = 8 if t < 114 else 4 if t < 120 else 5, 1
        if t == 40:
            c[0x400] = 16 if pad == 130 else 0
        if t == 73 and c[0x400]:
            if self.shot:
                c[15], c[22], c[30], c[207], c[88] = 1, 51, 1, 104, 2
            if self.ghost:
                c[0x2ff] = 1
        if t < 114 and not c[-1] and pad & 1:
            c[-1], c[0x1d], c[0x9f] = t, 1, 251
        c[0x217], c[0x214] = 60, 144
        if c[-1] and t < 114:
            c[0x214] -= 5*(t-c[-1]+1)
        on_time = c[-1]+bool(c[0x400]) == 101
        bonus = int(t >= 136 or (t == 135 and on_time))
        c[0x7de:0x7e3] = bytes([0, 0, 1, 0, 5*bonus])
        c[0x7f9], c[0x7fa] = divmod(20-bonus, 10)
        if t == 150 and not self.sticky:
            c[-1] = c[0x400] = 0
        return bytes(c)


class TestSprint(unittest.TestCase):
    def setUp(self):
        self.path = bytes([130]*39+[2]+[130]*60+[131]*5+[130]*9+[0]*66)
        self.rooms = [dict(level=11, accepted=120, origin=1, base=0,
                           countdown=dict(target=135, scroll=0)), dict(origin=170)]
        self.observations = [[i, t, 60, 145, 0, 0, 1000, 20, 950, 0]
                             for i, t in enumerate(range(1, 145, 3))]
        for row in self.observations:
            if 100 <= row[1] < 114:
                row[3] -= 5*(row[1]-99)
        self.track = dict(rooms=[dict(level=11, goal="flag", score=1000, timer=20, coins=0,
                                      size=len(self.observations))],
                          width=16, signals=[[100.1, .9]], marks=[[73, 2, 112, 0]])

    def solve(self, lift, settle=172):
        from tools.sentar.smb_sprint import refine
        return refine(lift, lift.reset, self.path, (self.track, self.observations), self.rooms,
                      {v[1]: v for v in self.observations}, settle)

    def test_cross_a_long_sprint_and_recheck_each_observed_projectile(self):
        lift = SprintLift()
        before = deepcopy((self.track, self.rooms, self.observations))
        revised, attempts = self.solve(lift)
        self.assertEqual((self.track, self.rooms, self.observations), before)
        self.assertEqual(len(revised), len(self.path))
        self.assertEqual(revised[39], 130)
        self.assertEqual(revised[40:93], self.path[40:93])
        self.assertTrue(revised[99] & 1)
        self.assertEqual(advance(lift, lift.reset, revised), advance(lift, lift.reset, self.path))
        info, = attempts
        self.assertGreaterEqual(info["positions"], 2)
        self.assertEqual((info["takeoff"], info["rejoined"], info["projectiles"]), (100, 150, 1))
        self.assertLess(info["after"], info["before"])

    def test_do_not_lose_any_sighting_or_change_hidden_suffix(self):
        for lift in (SprintLift(shot=True), SprintLift(sticky=True), SprintLift(ghost=True)):
            self.assertEqual(self.solve(lift)[0], self.path)
        self.assertEqual(self.solve(SprintLift(), 118)[0], self.path)
        self.track["marks"][0][0] = 40
        self.assertEqual(self.solve(SprintLift()), (self.path, []))

    def test_need_detections_and_sound(self):
        self.track["signals"] = []
        self.assertEqual(self.solve(SprintLift()), (self.path, []))
        self.track["signals"] = [[100.9, .9]]
        self.assertEqual(self.solve(SprintLift()), (self.path, []))
        self.track["signals"] = [[100.1, .9]]
        for r in self.observations:
            if r[1] != 103:
                r[8] = -1
        self.assertEqual(self.solve(SprintLift()), (self.path, []))


class TestJumpChain(unittest.TestCase):
    class Motion:
        def __init__(self, fault):
            self.fault = fault

        def step(self, state, pad):
            c = bytearray(state)
            c[0] = t = state[0]+1
            c[255] = 128 if pad & 1 and not c[1] & 1 else 0
            c[1] = pad
            # A short early brake selects the facing of several later
            # jumps. No subsequent change of facing works until the pipe.
            if t == 6:
                c[0x33] = 2 if pad & 64 else 1
            c[0x215] = c[0x33]
            if t >= 70:
                c[14], c[255] = 3, 16 if t == 70 else 0
            if c[0x33] == 2:
                if self.fault == "sound" and t == 45:
                    c[255] = 4
                if self.fault == "timer" and t == 70:
                    c[0x7fa] = 1
                if self.fault == "scroll" and t == 75:
                    c[0x71c] = 1
                if self.fault == "memory":
                    c[51] = 4
            if t >= 80:
                c[0x33] = c[0x215] = 0
            return bytes(c)

    def problem(self, fault="", marks=(), known=12):
        from tools.sentar.smb_jump_chain import refine
        lift = self.Motion(fault)
        seed = bytearray(2070)
        seed[0x214], seed[0x217] = 144, 60
        seed[14], seed[0x770] = 8, 1
        original = bytearray([130]*94)
        for t in (12, 29, 50):
            original[t-1:t+2] = bytes([131]*3)
        original[69:] = bytes([34])+bytes(24)
        rooms = [dict(origin=1, accepted=70), dict(origin=85, accepted=94)]
        goal = dict(mode="score", goal="pipe", coins=0, score=0, timer=0)
        track = dict(rooms=[goal, {}], marks=marks), []
        targets = {}
        for i in range(12):
            t = 11+i*5
            targets[t] = [i, t, 60, 145, 0, 0, 0, 0, 950, 0]
            if i < known:
                targets[t].append(bytes([2])+bytes(7))
        targets[75] = [13, 75, 60, 145, 0, 0, 0, 0, -1, 0]
        result, info = refine(lift, bytes(seed), bytes(original), track, rooms, targets, 140)
        self.assertEqual(advance(lift, seed, result), advance(lift, seed, original))
        return result, bytes(original), info

    def test_reopen_early_brake_without_supervised_controller_data(self):
        result, original, info = self.problem()
        self.assertEqual(result[5], 66)
        self.assertEqual([p & 1 for p in result], [p & 1 for p in original])
        self.assertEqual(result[69:], original[69:])
        self.assertEqual(info[0]["rejoined"], 80)
        self.assertEqual(info[0]["before"], 48.)
        self.assertEqual(info[0]["after"], 0.)

    def test_requires_pose_support_and_skips_protected_sightings(self):
        for settings in [dict(known=4), dict(marks=[[74, 24, 160, 127]])]:
            result, original, info = self.problem(**settings)
            self.assertEqual(info, [])
            self.assertEqual(result, original)

    def test_refuse_changed_sound_gate_descent_or_hidden_memory(self):
        for fault in ("sound", "timer", "scroll", "memory"):
            with self.subTest(fault=fault):
                result, original, info = self.problem(fault)
                self.assertNotIn("rejoined", info[0])
                self.assertEqual(result, original)

    class Delayed:
        """A brake makes later sprite differences that outlast a short repair."""
        def step(self, state, pad):
            c = bytearray(state)
            c[0] = t = state[0]+1
            c[255] = 128 if pad & 1 and not c[1] & 1 else 0
            c[1] = pad
            if t == 12:
                c[0x33] = 2 if pad & 64 else 1
            if t >= 65:
                c[0x215] = c[0x33]
            if t >= 120:
                c[14], c[255] = 3, 16 if t == 120 else 0
            if t >= 130:
                c[0x33] = c[0x215] = 0
            return bytes(c)

    def delayed(self, marks=(), settle=140):
        from tools.sentar.smb_jump_chain import refine
        lift = self.Delayed()
        seed = bytearray(2070)
        seed[0x214], seed[0x217] = 144, 60
        seed[14], seed[0x770] = 8, 1
        original = bytearray([130]*148)
        for t in (35, 57, 89):
            original[t-1:t+2] = bytes([131]*3)
        original[13:15] = bytes([66, 66])
        original[119:] = bytes([34])+bytes(28)
        rooms = [dict(origin=1, accepted=120), dict(origin=135, accepted=148)]
        goal = dict(mode="score", goal="pipe", coins=0, score=0, timer=0)
        track = dict(rooms=[goal, {}], marks=marks), []
        targets = {t: [i, t, 60, 145, 0, 0, 0, 0, 950, 0, bytes([2])+bytes(7)]
                   for i, t in enumerate(range(65, 119, 5))}
        result, info = refine(lift, bytes(seed), bytes(original), track, rooms, targets, settle)
        self.assertEqual(advance(lift, seed, result), advance(lift, seed, original))
        return result, bytes(original), info[0]

    def test_previous_deceleration_can_explain_a_delayed_conflict(self):
        result, original, info = self.delayed()
        self.assertEqual(result[11], 66)
        self.assertEqual(info["previous"]["first"], 21)
        self.assertNotIn("rejoined", info["previous"])
        self.assertEqual(info["first"], 2)
        self.assertEqual((info["rejoined"], info["after"]), (130, 0.))
        self.assertEqual([p & 1 for p in original], [p & 1 for p in result])
        self.assertEqual(original[119:], result[119:])

    def test_rewind_checks_projectiles_and_original_budget_again(self):
        for params in [dict(marks=[[14, 0, 0, 0]]), dict(settle=115), dict(settle=125)]:
            with self.subTest(params=params):
                result, original, info = self.delayed(**params)
                self.assertEqual(result, original)
                self.assertNotIn("rejoined", info)

    def test_rewind_stops_at_latest_left_edge_and_room_boundary(self):
        from tools.sentar.smb_jump_chain import earlier_brake
        pads = bytearray([130]*800)
        pads[144] = pads[499] = pads[500] = pads[538] = 66
        room = dict(origin=450, accepted=750)
        self.assertEqual(earlier_brake(pads, room, 539), 456)
        self.assertEqual(earlier_brake(pads, room, 541), 495)
        self.assertIsNone(earlier_brake(pads, room, 500))
        room["origin"] = 1
        self.assertIsNone(earlier_brake(pads, room, 500))

    def test_releases_never_erase_merge_or_add_a_press(self):
        from tools.sentar.smb_jump_chain import flexible, moves
        pads = bytes([130]*4+[131]*5+[130]*2+[131]*5+[130]*8+[34])
        choices = flexible(pads, 2, len(pads))
        self.assertIn(9, choices)
        self.assertNotIn(11, choices)
        self.assertNotIn(12, choices)
        states = {(pads[0], ())}
        for t in range(2, len(pads)+1):
            states = {(pad, times+((t,) if pad & 1 and not prev & 1 else ()))
                      for prev, times in states for pad, _ in moves(pads, t, prev, t in choices)}
        self.assertEqual(states, {(34, (5, 12))})


class TestHoldLengths(unittest.TestCase):
    class Model:
        def __init__(self, changed=None):
            self.changed = changed

        def step(self, state, pad):
            c = bytearray(state)
            c[0] = pad
            if self.changed is not None:
                c[self.changed] ^= pad
            return bytes(c)

    class Display:
        # Restoring deliberately resets the output phase. A replay of
        # the same interval without reset has different sample values.
        cold = b"\x00"

        def __init__(self, channel=None):
            self.channel = channel
            self.restore(self.cold)

        def step(self, pad):
            self.state = bytes([pad])
            self.phase += 1
            return bytes([pad if self.channel == "image" else 0]), bytes([
                self.phase, pad if self.channel == "sound" else 0])

        def save(self):
            return self.state

        def restore(self, state):
            self.phase, self.state = 0, state

    def setUp(self):
        seed = bytearray(2070)
        seed[14], seed[0x770] = 8, 1
        self.seed = bytes(seed)
        self.pads = bytes([130]*6 + [131]*8 + [130]*7)

    def test_keeps_the_order_of_holds_and_rejoins_the_same_state(self):
        from tools.sentar import smb_durations as dur
        model = self.Model()
        report, moves = dur.measure(model, self.seed, self.pads, 4)
        self.assertEqual(len(moves), 16)
        self.assertIn([7, 4, 11], report["bounds"])
        self.assertEqual(report["changed"], 8)
        chosen = dur.schedule(moves)
        shifted = dur.shifted(self.pads, chosen)
        self.assertEqual([p for i, p in enumerate(shifted) if i == 0 or p != shifted[i-1]],
                         [130, 131, 130])
        self.assertEqual(advance(model, self.seed, self.pads), advance(model, self.seed, shifted))

    def test_never_drop_a_chord_or_cover_other_edits(self):
        from tools.sentar import smb_durations as dur
        # The longest edit blocks two shorter ones with higher total weight.
        moves = [(0, 3, 4, 3, -3), (5, 8, 9, 8, -3), (1, 6, 7, 6, -5)]
        self.assertEqual(dur.schedule(moves), moves[:2])
        self.assertEqual(list(dur.spans([0, 1, 1, 2], 6)), [])
        with self.assertRaises(ValueError):
            dur.shifted([1, 2, 3], [(1, 2, 3, 1, 1)])
        with self.assertRaises(ValueError):
            dur.shifted(self.pads, [(4, 6, 7, 6, -2), (6, 8, 9, 6, 2)])

    def test_reject_changed_sound_sprite_and_hidden_state(self):
        from tools.sentar import smb_durations as dur
        for addr in (255, 0x215, 57):
            # An odd-length shift leaves a persistent change. Even
            # lengths can rejoin, but all visible changes still veto it.
            moves = dur.alternatives(self.Model(addr), self.seed, self.pads, 6)
            self.assertFalse(any(shift % 2 for *_, shift in moves))
            if addr != 57:
                self.assertEqual(moves, [])
        for limit in (0, 61, False):
            with self.assertRaises(ValueError):
                dur.measure(self.Model(), self.seed, self.pads, limit)

    def test_map_lag_rows_on_both_sides_of_an_edge(self):
        from tools.sentar import smb_durations as dur
        complete = [10, 11, 13, 15, 16, 17]
        moves = [(1, 2, 3, 2, -1), (2, 3, 4, 2, 1)]
        self.assertEqual(dur.display_moves(complete, [2, 2, 3, 3, 3], moves),
                         [(12, 14, 16, 14, -2), (14, 16, 17, 14, 2)])
        for invalid in ([], [1, 2, 3, 3, 4, 5]):
            with self.assertRaises(ValueError):
                dur.display_moves(invalid, [0]*5, moves)

    def test_full_machine_filters_sound_pixels_and_final_state(self):
        from tools.sentar import smb_branches as branch
        good = (4, 6, 7, 6, -2)
        stale = (4, 6, 6, 6, -2)
        for channel in ("image", "sound", None):
            machine = self.Display(channel)
            hashes = [branch.signature(*machine.step(p)) for p in self.pads]
            machine.restore(machine.cold)
            states = branch.snapshots(machine, self.pads, hashes)
            keys, report = branch.matching_holds(machine, states, self.pads, [stale, good])
            self.assertEqual(report["matched"], int(channel is None))
            self.assertEqual(keys != self.pads, channel is None)
            self.assertEqual(report["selected"], [[6, -2]] if channel is None else [])

    def test_only_uninterrupted_playback_can_certify_combined_hold_edits(self):
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from tools.sentar import smb_branches, smb_worker
        from tools.sentar.smb_replay import movie_bytes

        pads = [0]+list(self.pads)
        movie = movie_bytes("rnm 1\n", [], pads, 0)
        machine = self.Display()
        output = [machine.step(v) for v in pads]
        packet = dict(witness=movie.decode("ascii"), complete=[0], t0=0,
                      hashes=[smb_branches.signature(*q) for q in output],
                      keys=pads, rows=len(pads))
        for wrong in (True, False):
            with TemporaryDirectory() as folder, patch.object(smb_worker, "Machine") as source, \
                    patch.object(smb_branches, "PipeSession") as player:
                Path(folder, "witness.rnm").write_bytes(movie)
                source.return_value.__enter__.return_value = self.Display()
                run = player.return_value.__enter__.return_value
                run.movie_total, run.region = len(pads), "ntsc"
                reply = output.copy()
                if wrong:
                    reply[-1] = (reply[-1][0], b"changed final sample")
                run.step_movie.side_effect = reply+[None]
                report = smb_worker.probe([], "", folder, packet, 1, None, [(5, 7, 8, 7, -2)])
                self.assertEqual(report["holds"]["matched"], 1)
                self.assertEqual(report["holds"]["selected"], [[7, -2]])
                if wrong:
                    self.assertEqual(report["verified"], [])
                    self.assertNotIn("movie_sha256", report["holds"])
                    self.assertIn("output", report["rejected"][0])
                else:
                    alt, = report["verified"]
                    self.assertEqual(alt["changes"], 2)
                    self.assertEqual(report["holds"]["movie_sha256"], alt["sha256"])


class TestPipeSounds(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "relative audio measurement needs Node")
    def test_delayed_noisy_pulses_and_repeated_decoys(self):
        import random
        import struct
        from tools.sentar.smb_pipe_sound import intervals

        rng = random.Random(124)
        pulse = [rng.randint(-5000, 5000) for _ in range(760)]
        tape = [rng.randint(-150, 150) for _ in range(32000)]
        centers = [3000, 8700, 16100, 21900, 29400]

        def add(at, gain):
            for i, value in enumerate(pulse):
                tape[at+i] += value*gain

        def measure():
            return list(intervals(struct.pack("<%dh" % len(tape), *tape), centers))

        self.assertFalse(measure())
        add(3100, 1)
        add(8913, 2)
        # The last landmark has two equally convincing alignments.
        add(28900, 1)
        add(29800, 1)
        (i, j, dt, quality), = measure()
        self.assertEqual((i, j), (0, 1))
        self.assertAlmostEqual(dt, (8913-3100)/8000)
        self.assertGreater(quality, .9)
        self.assertFalse(list(intervals(bytes(len(tape)*2), centers)))

    def test_delay_conversion_and_validation(self):
        from types import SimpleNamespace
        clock = SimpleNamespace(stride=3, breaks=[], offset=21)
        parts = [(0, dict(pipe_delays=[[2, 42, .76], [1, 3, .5]])), (1, {}), (2, {})]
        rooms = [dict(goal="pipe", end=25), dict(goal="flag", end=38),
                 dict(goal="pipe", end=65)]
        links = smb_sparse.pipe_delays(clock, parts, rooms, (7, 11), (27, 71))
        self.assertEqual(links, [[0, 2, 40, .76]])
        smb_sparse.check_delays(links, rooms)
        for bad in [[], links*2, [[0, 1, 6, .6]], [[2, 0, 4, .5]], [[0, 2, 8, .3]],
                    [[0, 2, 0, .9]], [[0, 2, float("nan"), .8]], [[0, 7, 20, .4]]]:
            with self.assertRaises(ValueError):
                smb_sparse.check_delays(bad, rooms)

    def test_leave_one_out_and_outlier_threshold(self):
        from tools.sentar.smb_pipe_timing import predictions
        rooms = [dict(accepted=t) for t in (12, 42, 76, 93, 123, 150)]
        links = [[0, j, r["accepted"]-11, .9] for j, r in enumerate(rooms) if j]
        links[-1][2] += 7
        self.assertFalse(list(predictions(links[1:], rooms)))
        predicted = [(0, dict(estimate=11, support=4, pairs=5))]
        self.assertEqual(list(predictions(links, rooms)), predicted)
        rooms[0]["accepted"] += 1
        self.assertEqual(list(predictions(links, rooms)), predicted)

    class PipeLift:
        def __init__(self, defect=""):
            self.defect = defect

        def step(self, state, pad):
            c = bytearray(state)
            c[0] = t = state[0]+1
            c[0xff] = 0
            if t in (11, 12) and pad & 32 and not c[50]:
                c[50], c[0xff] = t, 16
            if t == 49 and pad & 32:
                c[0xff] = 16
            c[14] = 3 if c[50] and t < 35 or t >= 49 else 8
            c[0x71c] = int(13 <= t < 33 and c[50] == 12)
            if c[50] == 11:
                if self.defect == "silent" and t == 11:
                    c[0xff] = 0
                if self.defect == "scroll" and t == 40:
                    c[0x71c] = 1
                if self.defect == "jump" and t == 40:
                    c[0xff] = 128
                if self.defect == "early" and t == 48:
                    c[0xff], c[14] = 16, 3
            if t == 55 and self.defect != "memory":
                c[50] = 0
            return bytes(c)

    def search(self, defect="", marks=()):
        from tools.sentar.smb_pipe_timing import refine
        from unittest.mock import patch
        seed = bytearray(2070)
        seed[14], seed[0x770], seed[0x772] = 8, 1, 3
        seed[0x214], seed[0x217] = 144, 60
        pads = bytes([130]*11+[34]+[0]*22+[130]*14+[34]+[0]*26)
        rooms = [dict(origin=o, accepted=t, base=0, goal="pipe")
                 for o, t in [(1, 12), (35, 49), (70, 71), (72, 73), (74, 75)]]
        rooms[0]["pipe_scroll"] = dict(loss=90)
        parts = [(dict(goal="pipe", mode="score", end=end, timer=0, coins=0, score=0, level=11),
                  [[t, t, 60, 145, 0, 0, 0, 0, 980, 0] for t in range(origin, end+1)])
                 for origin, end in [(1, 32), (35, 54)]]
        delays = [[0, j, room["accepted"]-11, .9] for j, room in enumerate(rooms) if j]
        lift = self.PipeLift(defect)
        with patch("tools.sentar.smb_pipe_timing.track", return_value=[]):
            result = refine(lift, bytes(seed), pads, parts, rooms, marks, delays)
        self.assertEqual(advance(lift, seed, result), advance(lift, seed, pads))
        self.assertEqual(rooms[1]["accepted"], 49)
        return result, pads, rooms[0]

    def test_retime_by_playing_both_rooms_and_rejoining(self):
        after, before, room = self.search()
        self.assertEqual(after[10:12], bytes([34, 0]))
        self.assertEqual(after[12:], before[12:])
        self.assertEqual(room["accepted"], 11)
        self.assertEqual(room["pipe_sound"]["rejoined"], 55)
        self.assertEqual(room["pipe_scroll"]["loss"], 0)

    def test_refuse_downstream_drift_and_protected_evidence(self):
        for fault in ("scroll", "jump", "early", "memory", "silent", "projectile"):
            with self.subTest(fault=fault):
                marks = [(43, 0, 0, 0)] if fault == "projectile" else ()
                after, before, room = self.search(fault, marks)
                self.assertEqual(after, before)
                self.assertEqual(room["accepted"], 12)
                self.assertNotIn("selected", room["pipe_sound"])


class TestHudAudit(unittest.TestCase):
    def test_three_comparisons_separate_missing_evidence(self):
        from unittest.mock import patch
        hud = dict(s=100, c=-1, w=11, t=30)
        displayed = [dict(hud, s=70), dict(hud, s=90, t=-1), hud]
        rgb = dict(pixels=1, rows=[dict(root=1, scores=[4, 8])]*2)
        aligned = [(2, [2], 1)]*2
        colour = [(1, [1], 1)]*2
        with patch.object(smb_audit, "match", return_value=(colour, aligned)):
            rows = list(smb_audit.records(rgb, [0., 2.5], set(), displayed,
                                          [bytes(2048)]*3, {}, [hud]*2, 0))
        self.assertEqual(rows[0]["fixed_row"], 0)
        self.assertNotIn("fixed_row", rows[1])
        self.assertEqual(rows[0]["fixed_hud_diff"], "s")
        self.assertEqual(rows[0]["rgb_hud_diff"], "st")
        self.assertEqual(rows[0]["hud_diff"], "")
        self.assertEqual(smb_audit.hud_check(rows, "")["both_readable"], 6)
        check = smb_audit.hud_check(rows, "rgb_")
        self.assertEqual((check["both_readable"], check["different"], check["replay_unreadable"]), (4, 2, 2))
        fixed = smb_audit.hud_check(rows, "fixed_")
        self.assertEqual((fixed["both_readable"], fixed["different"], fixed["outside"]), (3, 1, 1))


class TestLandingAndSwimming(unittest.TestCase):
    def test_pipe_can_accept_down_during_landing(self):
        from tools.sentar.smb_search import DOWN, RUN

        class Landing:
            def step(self, before, mask):
                c = bytearray(before)
                c[0x1d] = 0
                if before[0x1d] and mask & DOWN:
                    c[14] = 3
                return bytes(c)

        c = bytearray(2070)
        c[14], c[0x770], c[0x1d] = 8, 1, 1
        job = dict(mode="score", goal="pipe", end=9, score=0, coins=0, timer=0)
        front = [(0., bytes(c), bytes([RUN]), -100)]
        live, exits, _ = smb_track.expand(Landing(), front, job, 3, (True, False), None, {}, True, False)
        self.assertTrue(exits)
        self.assertTrue(all(item[2][-1] & DOWN for item in exits.values()))
        self.assertEqual({item[2][-1] for item in live.values()}, {RUN, RUN | 1})
        # A failed landing probe must not insert gratuitous Down presses.
        c[0x1d] = 0
        front[0] = (0., bytes(c), b"", -100)
        _, exits, _ = smb_track.expand(Landing(), front, job, 3, (True, False), None, {}, True, False)
        self.assertFalse(exits)

    def test_swim_scores_actual_sound_not_just_the_button(self):
        class Sound:
            def step(self, before, mask):
                c = bytearray(before)
                c[0xff] = 4 if mask == 131 else 0
                return bytes(c)
        costs = smb_track.strokes([[51.25, .9], [58., .3]])
        def loss(keys):
            return smb_track.score_sound(Sound(), bytes(2048), 50, keys, {}, costs)
        self.assertLess(loss([130, 131, 130]), loss([130, 130, 131]))
        self.assertLess(loss([130, 130, 131]), loss([130, 1, 130]))
        self.assertLess(costs[58][0], costs[51][0])
        self.assertLess(loss([130]*10), 100)
        self.assertGreater(loss([131, 130, 131]), loss([131, 130, 130]))
        rapid = smb_track.strokes([[51.1, .8], [53., .6]])
        self.assertLess(rapid[51][2], rapid[53][1])
        self.assertEqual(smb_track.score_sound(Sound(), bytes(2048), 50, [130]*5, {}, rapid), 36.)

    def test_strokes_require_a_swim_and_ordered_correlation_measurements(self):
        plan = two_rooms()
        room = plan["stages"][0]["rooms"][0]
        room["strokes"] = [[1, .6], [4, .8]]
        with self.assertRaisesRegex(ValueError, "swim sounds"):
            smb_route.check(plan)
        room["mode"] = "swim"
        smb_route.check(plan)
        for invalid in ([], [[4, .4], [3, .9]], [[0, 1.1]], [[8, .8]], [[1, 0]], [[3, float("nan")]]):
            room["strokes"] = invalid
            with self.assertRaisesRegex(ValueError, "swim sounds"):
                smb_route.check(plan)

    def test_distinct_turns_and_abstention(self):
        from tools.sentar import smb_strokes
        self.assertEqual(smb_strokes.accept([[3, .8], [17, .5]], [2, 4, 16]), 2)
        rows = [[i, i*3., 52, v, 0, 0, 0, 300, 900, 0] for i, v in enumerate((108, 110, 112, 104))]
        self.assertEqual(list(smb_strokes.turns(rows)), [6])
        rows[1][8] = -1
        self.assertFalse(list(smb_strokes.turns(rows)))
        group = dict(level=84, sky=600, points=rows)
        report = smb_strokes.measure([group], None, 0)
        self.assertIn("reason", report)
        self.assertNotIn("strokes", group)

    @unittest.skipUnless(shutil.which("node"), "waveform comparison needs Node")
    def test_shifted_noisy_events_transfer_to_unseen_audio(self):
        import random
        import struct
        from tools.sentar.smb_strokes import correlate
        randomizer = random.Random(781)
        samples = [randomizer.randrange(-240, 241) for _ in range(42000)]
        effect = [randomizer.randrange(-5000, 5001) for _ in range(800)]
        anchors = [1000+2000*i for i in range(12)]
        held_out = [29500, 32600, 37000]
        # Deliberately include two completely wrong visual proposals.
        for n, time in enumerate(anchors[:-2]+held_out):
            shift = 20*(n%5-2) if time in anchors else 0
            for i, x in enumerate(effect):
                samples[time+shift+160+i] += x
        args = anchors, 27000, 40000
        measured = correlate(struct.pack("<42000h", *samples), *args)
        self.assertEqual([t for t, _ in measured["peaks"]], held_out)
        self.assertGreaterEqual(measured["support"], 9)
        self.assertIn("reason", correlate(bytes(84000), *args))
        self.assertIn("reason", correlate(bytes(2000), *args))
        self.assertIn("reason", correlate(b"", *args))
        noise = [randomizer.randrange(-400, 401) for _ in range(42000)]
        self.assertIn("reason", correlate(struct.pack("<42000h", *noise), *args))

    def test_search_compares_a_swim_even_with_two_playable_branches(self):
        from unittest.mock import patch
        plan = two_rooms()
        job = plan["stages"][0]
        job["rooms"][1].update(mode="swim", strokes=[[9, .8]])
        search = smb_follow.Search(TwoExits(), job, plan["observations"]["measured"])
        seed, _ = start_game(search.lift, 0)

        def children(state, delay, path, reports, phase):
            if not path:
                return [smb_follow.Branch(state, delay, bytes(t), [dict(loss=t)], {})
                        for t in (5, 6)]
            info = dict(loss=12 if len(path) == 5 else 2, recovered=False)
            return [smb_follow.Branch(state, delay, path+b"X", reports+[info], {})]

        with patch.object(search, "expand", side_effect=children) as expand:
            self.assertEqual(search.walk(seed, 0, b"", [], {})[1], bytes(6)+b"X")
        self.assertEqual(expand.call_count, 3)
        self.assertEqual(search.comparisons[0]["losses"], [17, 8])

    def test_swim_polish_requires_full_convergence(self):
        from tools.sentar.smb_swim import refine

        class Pool:
            def __init__(self, sticky):
                self.sticky = sticky

            def step(self, state, pad):
                c = bytearray(state)
                c[0] += 1
                c[14] = 8
                if pad & 1:
                    c[-1] = 1
                if c[0] >= 17 and not self.sticky:
                    c[-1] = 0
                c[0xff] = 4 if pad & 1 else 0
                c[0x214] = 99 if pad & 1 else 108
                return bytes(c)

        q, seed = bytes([130]*20), bytes(2070)
        track = dict(rooms=[dict(strokes=[[6, .9]]), {}])
        reports = [dict(origin=2, accepted=15), dict(origin=19, accepted=20)]
        points = {t: [t, t, 0, 100 if t == 6 else 109, 0, 0, 0, 0, 900, 0] for t in range(2, 16)}
        for sticky in (False, True):
            model = Pool(sticky)
            revised, records = refine(model, seed, q, track, reports, points, 10)
            self.assertEqual(advance(model, seed, q), advance(model, seed, revised))
            if sticky:
                self.assertEqual(q, revised)
                self.assertNotIn("rejoined", records[0])
            else:
                self.assertEqual(revised, q[:5]+bytes([131])+q[6:])
                self.assertEqual(records[0]["rejoined"], 17)
                self.assertEqual(records[0]["after"]["presses"], [6])
                self.assertEqual(records[0]["after"]["motion"], 0.)


class TestTiedPhases(unittest.TestCase):
    def test_distant_false_projectile_cannot_veto_a_supported_wait(self):
        from unittest.mock import patch
        # A missing object costs 1024 in the raw sum. Two distant
        # lookalikes can therefore win despite matching nothing.
        bad = dict(boot=26, loss=190, residuals=[-90, -70, 10, 10, 10])
        good = dict(boot=47, loss=2051, residuals=[None, None, 1, 1, 1])
        trial = dict(trials=[bad, good], best_loss=190)
        marks = [[t, -24, 32, 40] for t in range(1, 6)]
        with patch.object(smb_route, "phase", side_effect=lambda *args: (26, deepcopy(trial))):
            with self.assertRaises(smb_track.Miss):
                smb_follow.confirm(None, 26, b"", marks)
            result = smb_follow.confirm(None, 47, b"", marks)
            self.assertEqual(result["matched"], 3)
            self.assertEqual(result["fallback"]["uncorroborated"], [26])
            self.assertEqual(result["trials"], trial["trials"])
            self.assertEqual(result["fallback"]["exhausted"], [])
            # A credible third delay must still be considered.
            trial["trials"].append(dict(boot=68, loss=300, residuals=[0, 1, 2, 200, 97]))
            with self.assertRaises(smb_track.Miss):
                smb_follow.confirm(None, 47, b"", marks)

    def test_weak_raw_winner_needs_a_strict_majority_to_overrule(self):
        from unittest.mock import patch
        a = dict(boot=26, loss=60, residuals=[10]*6)
        b = dict(boot=47, loss=3072, residuals=[0, 0, 0, None, None, None])
        marks = [[t, -24, 32, 40] for t in range(1, 7)]
        with patch.object(smb_route, "phase", return_value=(26, dict(trials=[a, b], best_loss=60))):
            with self.assertRaises(smb_track.Miss):
                smb_follow.confirm(None, 47, b"", marks)

    def test_independent_scout_discards_keys_and_requires_full_confirmation(self):
        from unittest.mock import patch

        class Wait(TwoExits):
            def step(self, state, pad):
                if not state[0x770] and not pad:
                    return bytes([state[0]+1])+state[1:]
                return super().step(state, pad)

        plan = two_rooms()
        job = plan["stages"][0]
        job["width"] = 64
        job["marks"] = [[i, 24, 32, 12] for i in range(1, 5)]
        search = smb_follow.Search(Wait(), job, plan["observations"]["measured"])
        search.parts[0][0]["level"] = 82
        calls = []

        def follow(lift, state, start, room, rows, until=None):
            calls.append((state[0], room["width"], until))
            if state[0] == 26:
                raise smb_track.Miss("provisional path lost")
            if until is not None:
                return bytes([1])*until
            return [(bytes(4)+bytes([32]), dict(loss=1., accepted=5))]

        def score(lift, path, spec):
            if spec["delays"] == [68]:
                raise ValueError("no candidate produced a matching projectile")
            self.assertEqual(path, bytes([1])*4 if len(path) == 4 else bytes(4)+bytes([32]))
            delta = 7 if len(path) == 4 else 1
            item = dict(boot=47, residuals=[delta]*4, loss=delta*4)
            return 47, dict(trials=[item], best_loss=item["loss"])

        with patch.object(smb_follow, "DELAYS", [26, 47, 68]), \
                patch.object(smb_follow, "track", side_effect=follow), \
                patch.object(smb_route, "phase", side_effect=score), \
                patch.object(smb_follow, "register", return_value=(search.parts[0][1], 0)):
            seed, _ = start_game(search.lift, 26)
            winner, = search.expand(seed, 26, b"", [], {})
            self.assertEqual(winner.delay, 47)
            self.assertEqual(winner.path, bytes(4)+bytes([32]))
            self.assertEqual(winner.phase["full"]["matched"], 4)
            early = winner.phase["early"]
            self.assertEqual([q["boot"] for q in early["scout"]["failed"]], [26, 68])
            self.assertEqual(smb_follow.matches(early["trials"][0]), 0)
            self.assertEqual(calls, [(26, 64, 4), (26, 12, 4), (47, 12, 4),
                                     (68, 12, 4), (47, 64, None)])
            with self.assertRaises(smb_track.Miss):
                smb_follow.confirm(search.lift, 47, bytes([1])*4, job["marks"])
            calls.clear()
            with patch.object(smb_follow, "phase_probe", return_value=([26], dict(through=4))):
                rescued, = search.expand(seed, 26, b"", [], {})
            self.assertEqual(rescued.phase["early"]["common"]["contenders"], [26])
            self.assertEqual(rescued.phase["early"]["scout"]["exhausted"], [26])
            self.assertEqual(calls, [(26, 64, None), (47, 12, 4), (68, 12, 4),
                                     (47, 64, None)])
            search.marks[-1][0] = search.parts[0][0]["end"]
            with self.assertRaisesRegex(smb_track.Miss, "outside"):
                search.scout(b"", [], "bad marks")

    def test_false_track_cannot_decide_between_failed_and_playable_phases(self):
        from unittest.mock import patch
        a = dict(boot=26, loss=2354, residuals=[-150, -153, 0, None, None, 1, 1, 1])
        b = dict(boot=47, loss=4101, residuals=[None, None, -2, None, None, -1, -1, -1])
        trial = dict(trials=[a, b], best_loss=a["loss"])
        self.assertEqual(smb_follow.contenders(trial), [26, 47])
        self.assertEqual(smb_follow.capped_loss(a), 103)
        self.assertEqual(smb_follow.capped_loss(b), 107)
        marks = [[1, -24, 32, 12]]*8
        with patch.object(smb_route, "phase", side_effect=lambda *args: (26, deepcopy(trial))):
            with self.assertRaises(smb_track.Miss):
                smb_follow.confirm(None, 47, b"", marks)
            report = smb_follow.confirm(None, 47, b"", marks, [26])
            self.assertEqual(report["matched"], 4)
            self.assertEqual(report["best_loss"], a["loss"])
            self.assertEqual(report["fallback"], dict(exhausted=[26], loss=4101, capped=107, boot=47))
            b["residuals"][-1] = -4
            self.assertEqual(smb_follow.contenders(trial), [26])
            with self.assertRaises(smb_track.Miss):
                smb_follow.confirm(None, 47, b"", marks, [26])

    def test_candidates_are_bounded_and_require_agreement(self):
        trials = [dict(boot=i, loss=i, residuals=[0, 0, 0, i]) for i in range(7)]
        self.assertEqual(smb_follow.contenders(dict(trials=trials[::-1])), [0, 1, 2, 3])
        self.assertEqual(smb_follow.contenders(dict(trials=[trials[0], trials[4], trials[5]])), [0, 4])
        weak = dict(boot=5, loss=3, residuals=[0, None, None, 3])
        self.assertEqual(smb_follow.contenders(dict(trials=[weak])), [])

    def test_confirmation_uses_chosen_residuals_and_still_requires_best_cost(self):
        from unittest.mock import patch
        first = dict(boot=26, loss=6, residuals=[0, 0, 0, 6])
        second = dict(boot=47, loss=6, residuals=[1, 1, 2, 2])
        score = dict(trials=[first, second], best_loss=6)
        with patch.object(smb_route, "phase", return_value=(26, score)):
            marks = [[1, 24, 32, 12]]*4
            report = smb_follow.confirm(None, 47, b"", marks)
            self.assertEqual(report["matched"], 4)
            second.update(loss=7, residuals=[1, 2, 2, 2])
            with self.assertRaises(smb_track.Miss):
                smb_follow.confirm(None, 47, b"", marks)
            with self.assertRaises(smb_track.Miss):
                smb_follow.confirm(None, 68, b"", marks)

    def test_an_earlier_tied_delay_can_miss_the_goal(self):
        from unittest.mock import patch

        class Wait(TwoExits):
            def step(self, state, pad):
                if not state[0x770] and not pad:
                    c = bytearray(state)
                    c[0] += 1
                    return bytes(c)
                return super().step(state, pad)

        plan = two_rooms()
        job = plan["stages"][0]
        search = smb_follow.Search(Wait(), job, plan["observations"]["measured"])
        visited = []

        def follow(lift, state, start, room, rows):
            visited.append(state[0])
            if state[0] == 26:
                raise smb_track.Miss("missed the flag")
            return [(bytes(4)+bytes([32]), dict(loss=1., accepted=5))]

        with patch.object(smb_follow, "track", side_effect=follow), \
                patch.object(smb_follow, "confirm", return_value=dict(matched=4)):
            (winner,) = search.launchers(b"", [], [26, 47], {})
        self.assertEqual(visited, [26, 47])
        self.assertEqual(winner.delay, 47)
        self.assertEqual(winner.phase["contenders"], [26, 47])
        self.assertEqual(search.rejected[0]["delay"], 26)
        seed, _ = start_game(search.lift, winner.delay)
        self.assertEqual(advance(search.lift, seed, winner.path), winner.state)
        self.assertTrue(smb_track.valid(winner.state, job["rooms"][0]))


class TestOcclusionRecovery(unittest.TestCase):
    def test_bad_track_at_a_flag_room_entrance_can_coexist_with_a_later_outlier(self):
        from unittest.mock import patch
        rows = [[i, 3*i, 60, 55 if i < 8 or i == 13 else 145, 0, 0, 0, 300, 950, 0]
                for i in range(1, 22)]
        lift = TwoExits()
        seed, _ = start_game(lift, 0)
        job = dict(mode="score", level=11, width=8, goal="flag", end=67, signals=[])
        beam = smb_track.Beam(lift, seed, 1, job, rows)
        original = deepcopy(beam.rows)
        ordinary = [(bytes(60), dict(loss=85.))]
        alternate = [(bytes(58), dict(loss=44.))]
        with patch.object(beam, "run", return_value=ordinary), \
                patch.object(beam, "occlusion_trial", side_effect=[[], alternate]) as attempt:
            self.assertTrue(beam.contested(ordinary))
            self.assertEqual(beam.solve(None)[0][0], bytes(58))
            self.assertEqual(attempt.call_args_list[0][0][1], list(range(1, 8)))
            self.assertEqual(attempt.call_args_list[1][0][1], list(range(1, 8))+[13])
        self.assertEqual(beam.rows, original)

    def test_soft_search_leaves_counter_and_scroll_penalties_intact(self):
        state = bytes(2070)
        for strength in (499, 500, 548, 900):
            p = [1, 1, 4, 9, 2, 3, 100, 7, strength, -92]
            blank = p[:]
            blank[8] = -1
            common = smb_track.score(state, blank, "score", blank)
            self.assertGreater(common, 32.)
            normal = smb_track.picture_cost(state, p, "score", p, False)
            soft = smb_track.picture_cost(state, p, "score", p, True)
            self.assertTrue(soft >= common)
            self.assertAlmostEqual(soft-common, (normal-common)*smb_track.SOFT_POSE)
            self.assertEqual(smb_track.scored_pose(p), normal > common)

    def test_soft_pose_can_keep_a_camera_match_and_restore_every_cost(self):
        class Jitter(TwoExits):
            def step(self, state, pad):
                if not state[0x770]:
                    return super().step(state, pad)
                c = bytearray(state)
                c[9] += 1
                c[14], c[0x86], c[0x217], c[0x214] = 8, 60, 60, 144
                if c[9] == 50:
                    # Several alternatives fit the biased pose but all
                    # leave the camera one pixel short.
                    c[0x57] = 4*(pad % 4)
                    if pad & 128:
                        c[0x71c] = 1
                    else:
                        c[0x217] = 66
                if c[9] == 60 and c[0x71c]:
                    c[14], c[0x7e2] = 5, 1
                return bytes(c)

        lift = Jitter()
        seed, _ = start_game(lift, 0)
        rows = [[i, i, 60, 145, 0, 0, 0, 300, 980, 0] for i in range(2, 50, 2)]
        rows.append([50, 50, 66, 145, 1, 0, 0, 300, 980, 0])
        job = dict(level=11, goal="flag", end=68, mode="score", width=1,
                   timer=300, coins=0, score=10, signals=[])
        before = deepcopy(rows)
        beam = smb_track.Beam(lift, seed, 1, job, rows)
        (keys, report), = beam.solve(None)
        self.assertEqual(report["strategy"], "soft")
        self.assertTrue(keys[49] & 128)
        self.assertLess(report["proposal_loss"], report["loss"])
        self.assertAlmostEqual(report["loss"], beam.flag_loss(keys), places=4)
        self.assertEqual(rows, before)

    def test_reachable_pipe_can_still_be_a_poor_fit(self):
        from unittest.mock import patch
        # The fake lift keeps x=60, including at full speed. All
        # proposals must pass the opening reachability filter first.
        rows = [[i, 3*i, 60, 145-i, 0, 0, 0, 300, 1000, 0] for i in range(1, 9)]
        rows.extend([[i, 3*i, 60, 86, 0, 0, 0, 300, 1000, 0] for i in range(9, 24)])
        lift = TwoExits()
        seed, _ = start_game(lift, 0)
        job = dict(mode="score", level=11, width=8, goal="pipe", end=73, signals=[])
        beam = smb_track.Beam(lift, seed, 1, job, rows)
        original = deepcopy(beam.rows)
        ordinary = [(bytes(42), dict(loss=80.))]
        alternate = [(bytes(40), dict(loss=65.))]
        with patch.object(beam, "run", return_value=ordinary), \
                patch.object(beam, "occluded", return_value=alternate) as retry:
            self.assertTrue(beam.contested(ordinary))
            self.assertEqual(beam.solve(None)[0][0], bytes(40))
            alternate[0][1]["loss"] = 87.
            self.assertEqual(beam.solve(None)[0][0], bytes(42))
            with patch.object(beam, "conflict", return_value=None):
                self.assertFalse(beam.contested(ordinary))
            self.assertEqual(retry.call_count, 2)
        self.assertEqual(beam.rows, original)

    def test_long_background_track_cannot_outvote_a_coherent_approach(self):
        rows = [[i, 3*i, 135+6*i, 135, 0, 3, 450, 180, 900, 0] for i in range(9)]
        rows += [[i, 3*i, 85-i, 62+i%2, i, 3, 450, 180, 1200, 0] for i in range(9, 42)]
        old = deepcopy(rows)
        self.assertEqual(smb_track.stationary_clutter(rows), list(range(9, 42)))
        self.assertEqual(smb_track.consistent_poses(rows), [])
        self.assertEqual(rows[:9], old[:9])
        for a, b in zip(rows[9:], old[9:]):
            self.assertEqual(a[:8], b[:8])
            self.assertEqual(a[8], -1)

    def test_stop_must_have_a_broken_link_and_a_reliable_approach(self):
        rows = [[i, 3*i, min(112, 64+6*i), 164, 0, 0, 0, 350, 1000, 0] for i in range(34)]
        self.assertEqual(smb_track.stationary_clutter(rows), [])
        rows[8][2] = 210
        self.assertEqual(smb_track.stationary_clutter(rows), [])
        rows[8][2] = 112
        for row in rows[9:]:
            row[3] = 62
        self.assertEqual(smb_track.stationary_clutter(rows[:16]), [])
        for row in rows[9:]:
            row[1] += 50
        self.assertEqual(smb_track.stationary_clutter(rows), [])

    def test_a_late_pickup_needs_both_occlusion_and_diversity(self):
        class Pickup(TwoExits):
            def step(self, state, pad):
                if not state[0x770]:
                    return super().step(state, pad)
                c = bytearray(state)
                c[9] += 1
                t = c[9]
                if t == 10:
                    c[12] = pad & 1
                if not c[12] and t == 18 and pad & 1:
                    c[0x7ee] = 1
                c[14], c[0x217] = 8, 60
                c[0x214] = 168 if c[12] and t <= 12 else 64
                c[0x71c] = 5*t//2
                c[0x6d], c[0x86] = divmod(60+c[0x71c], 256)
                if t == 30 and c[0x7ee]:
                    c[14], c[0x7e2] = 5, 1
                return bytes(c)

        lift = Pickup()
        seed, _ = start_game(lift, 0)
        job = dict(mode="score", level=11, width=1, goal="flag", end=35, score=10,
                   coins=1, timer=300, signals=[])
        rows = [[i, i, 60, 169 if 10 <= i <= 12 else 65, 5*i//2, int(i > 18),
                 0, 300, 920, 0] for i in range(1, 31)]
        (keys, info), = smb_track.track(lift, seed, 1, job, rows)
        self.assertEqual(info["trials"][-2:], [[1, "occlusion"], [1, "diverse"]])
        self.assertEqual(info["masked_pictures"], [10, 11, 12])
        self.assertFalse(keys[9] & 1)
        self.assertTrue(keys[17] & 1)
        self.assertTrue(smb_track.valid(advance(lift, seed, keys), job))
        self.assertGreaterEqual(info["loss"], 3*23*1.42)

    def test_weight_and_link_pruning_match_exhaustive_subsequences(self):
        import random
        randomizer = random.Random(392)

        def feasible(track):
            for a, b in zip(track, track[1:]):
                dt = 3*(b[0]-a[0])
                if abs((a[2]+a[4])-(b[2]+b[4])) > 2.7*dt+4:
                    return False
                if abs(a[3]-b[3]) > 5.5*dt+5:
                    return False
            return True

        def weight(track):
            return sum(min(1200, row[8]) for row in track)

        for _ in range(30):
            rows = [[i, 3*i, 80+randomizer.randrange(64), 55+randomizer.randrange(90),
                     7*i, 0, 0, 0, randomizer.randrange(500, 1600), 0] for i in range(9)]
            tracks = ([p for j, p in enumerate(rows) if k >> j & 1] for k in range(1 << len(rows)))
            optimum = max(weight(t) for t in tracks if feasible(t))
            smb_track.consistent_poses(rows)
            result = [row for row in rows if row[8] >= 0]
            self.assertTrue(feasible(result))
            self.assertEqual(weight(result), optimum)

    def test_keep_links_across_gaps_in_world_coordinates(self):
        rows = [[i, 3*i, 112, 44, 7*i, 4, 200, 340, 940, 0] for i in range(18)]
        rows[5][8] = rows[10][8] = -1
        for n in range(6, 10):
            # A stationary part of the background is a plausible track
            # in isolation. It cannot connect to either neighbour.
            rows[n][2:4] = [144-7*n, 180]
            rows[n][8] = 9999
        before = deepcopy(rows)
        self.assertEqual(smb_track.consistent_poses(rows), [6, 7, 8, 9])
        for p, q in zip(rows, before):
            self.assertEqual(p[:8], q[:8])
            self.assertEqual(p[8], -1 if 5 <= p[0] <= 10 else q[8])
        self.assertEqual(smb_track.consistent_poses(rows), [])
        self.assertEqual(smb_track.consistent_poses([]), [])
        # A coherent track across an alias boundary, then a long gap.
        points = [[i, t, 20, y, x, 0, 0, 0, 900, 0]
                  for i, (t, x, y) in enumerate([(3, 1022, 60), (6, 6, 54), (100, 120, 180)])]
        self.assertEqual(smb_track.consistent_poses(points), [])

    def test_full_recovery_after_hidden_state_was_pruned(self):
        class Distraction(TwoExits):
            def step(self, state, pad):
                if not state[0x770]:
                    return super().step(state, pad)
                c = bytearray(state)
                c[9] += 1
                t = c[9]
                if t == 10:
                    c[12] = pad & 1
                c[0x71c] = 5*t//2
                c[0x6d], c[0x86] = divmod(60+c[0x71c], 256)
                c[14], c[0x217] = 8, 60
                c[0x214] = 168 if c[12] and t <= 12 else 64
                if t == 27 and not c[12]:
                    c[14], c[0x7e2] = 5, 1
                return bytes(c)

        lift = Distraction()
        seed, _ = start_game(lift, 0)
        job = dict(mode="score", level=11, width=1, goal="flag", end=35, score=10,
                   coins=0, timer=300, signals=[])
        rows = [[i, i, 60, 169 if 10 <= i <= 12 else 65, 5*i//2, 0, 0, 300, 920, 0]
                for i in range(1, 28)]
        original = deepcopy(rows)
        (keys, info), = smb_track.track(lift, seed, 1, job, rows)
        self.assertEqual(info["strategy"], "occlusion")
        self.assertEqual(info["masked_pictures"], [10, 11, 12])
        self.assertEqual(rows, original)
        self.assertEqual(keys[9] & 1, 0)
        self.assertTrue(smb_track.valid(advance(lift, seed, keys), job))
        # Masking helped the proposal, but the original cost still
        # includes all three false detections.
        self.assertGreaterEqual(info["loss"], 3*23*1.42)


class TestPipeMotion(unittest.TestCase):
    def test_persistent_subthreshold_scroll_error_reopens_the_approach(self):
        def shifted(count, errors):
            costs = [smb_track.scroll_loss(d) for d in errors]
            return smb_track.displaced_tail(dict(pipe_scroll=dict(
                pictures=count, worst=max(errors), loss=sum(costs))))

        self.assertFalse(smb_track.displaced_tail({}))
        self.assertFalse(shifted(5, [1]*5))
        self.assertFalse(shifted(16, [90]))
        self.assertFalse(shifted(16, [0]*16))
        self.assertFalse(shifted(10, [1]*7))
        self.assertTrue(shifted(10, [1]*8))
        self.assertTrue(shifted(16, [3]*16))

    class Slide:
        def step(self, state, pad):
            assert pad == 0
            c = bytearray(state)
            c[9] += 1
            c[0x71c] += c[0x57]
            if c[9] >= 9:
                c[14] = 0
            return bytes(c)

    @staticmethod
    def at(speed):
        c = bytearray(2070)
        c[9], c[14], c[0x770], c[0x57] = 2, 3, 1, speed
        return bytes(c)

    def test_merge_waits_for_motion_even_with_identical_exit_coordinates(self):
        class Coast(self.Slide):
            def step(self, state, pad):
                if state[14] == 8:
                    c = bytearray(state)
                    c[14] = 3
                    return bytes(c)
                return super().step(state, pad)

        def playing(speed):
            c = bytearray(self.at(speed))
            c[14] = 8
            return bytes(c)

        lift = Coast()
        front = [(1., playing(2), b"a", -100), (4., playing(1), b"b", -100)]
        job = dict(goal="pipe", mode="score", end=10, coins=0, score=0, timer=0)
        _, exits, _ = smb_track.expand(lift, front, job, 2, (False, False), None, {}, True, False)
        self.assertEqual(len(exits), 2)
        frames = {i: ([0, i, -1, -1, i-2], None) for i in (2, 5, 8)}
        candidates = {}
        smb_track.collect(lift, exits, candidates, job, 2, frames)
        self.assertEqual(len(candidates), 1)
        self.assertTrue(candidates[2, 2][1].startswith(b"b"))
        self.assertEqual(candidates[2, 2][-1]["pipe_scroll"]["worst"], 0)

    def test_background_distinguishes_same_tick_same_destination(self):
        # The cheaper entrance goes down the right pipe but its
        # background moves twice as fast. No visible sprite is needed.
        frames = {i: ([0, i, -1, -1, i-2], None) for i in (2, 5, 8)}
        ends = {1: (1., self.at(2), b"a"), 2: (4., self.at(1), b"b")}
        candidates = {}
        smb_track.collect(self.Slide(), ends, candidates, dict(goal="pipe", end=10), 2, frames)
        self.assertEqual(len(candidates), 1)
        loss, path, t, forecast, extra = candidates[2, 2]
        self.assertEqual((loss, path, t, forecast), (4., b"b", 2, 0.))
        self.assertEqual(extra["pipe_scroll"], dict(loss=0, pictures=2, worst=0))

    def test_no_double_count_or_comparison_after_transition(self):
        frames = {i: ([0, i, -1, -1, x], None)
                  for i, x in [(2, 50), (4, 1026), (6, 5), (8, 99), (9, 101)]}
        score = smb_track.pipe_scroll(self.Slide(), self.at(1), 2, 10, frames)
        self.assertEqual(score, dict(loss=22.5, pictures=3, worst=93))
        partial = smb_track.pipe_scroll(self.Slide(), self.at(1), 2, 6, frames)
        self.assertEqual(partial, dict(loss=4.5, pictures=2, worst=1))
        self.assertEqual(smb_track.pipe_scroll(self.Slide(), self.at(1), 2, 10, {})["loss"], 0.)


class TestExitRollouts(unittest.TestCase):
    def setUp(self):
        class Positions:
            def step(self, before, key):
                c = bytearray(before)
                c[0x770], c[0x772], c[14], c[0x7f8] = 1, 3, 8, 3
                c[0x86] = c[0x217] = c[12]
                c[0x214] = 144
                return bytes(c)

        plan = two_rooms()
        job = plan["stages"][0]
        rows = plan["observations"]["measured"][:2]
        rows.extend([[j+2, 15+3*j, 60., 145., 0, 0, 0, 300, 950, 0] for j in range(34)])
        job["rooms"][1].update(size=34, end=118, score=0)
        self.search = smb_follow.Search(Positions(), job, rows)
        self.children = []
        for i, x in enumerate((66, 64, 63, 60)):
            state = bytearray(2070)
            state[12] = x
            record = dict(accepted=i+5, loss=10+i)
            branch = smb_follow.Branch(bytes(state), 0, bytes(i+5), [record], {})
            self.children.append(branch)

    def test_fourth_exit_wins_and_keeps_its_original_path(self):
        ordered = self.search.rank(self.children, 1)
        self.assertIs(ordered[0], self.children[3])
        self.assertEqual(ordered[1:], self.children[:3])
        history = self.search.rollouts[0]
        self.assertEqual(history["preferred"], 3)
        self.assertEqual(history["through"], 87)
        self.assertEqual(history["exits"], [5, 6, 7, 8])
        # With no motion the synthetic lift keeps the neutral branch.
        # The ranking includes the idle cost of all 79 predicted steps.
        self.assertEqual(history["losses"][3], 13 + .02*(87-8))
        self.assertLess(history["losses"][3], history["losses"][0])

    def test_preview_replaces_forecast_and_failed_previews_keep_alternatives(self):
        from unittest.mock import patch
        self.assertEqual(smb_follow.exit_cost(dict(loss=15, forecast=13)), 2)
        with patch.object(smb_follow, "preview", side_effect=[15, smb_track.Miss(), 14, 12]):
            self.assertEqual(self.search.rank(self.children, 1), self.children)
        with patch.object(smb_follow, "preview", side_effect=smb_track.Miss()):
            self.assertEqual(self.search.rank(self.children, 1), self.children)
        self.assertEqual(self.search.rollouts[-1]["losses"], [None]*4)


class TestOrderedSwim(unittest.TestCase):
    """A synthetic pool. No game data or reference controller file."""

    class Pool:
        def __init__(self, fault):
            self.fault = fault

        def step(self, state, pad):
            c = bytearray(state)
            t = c[0] = state[0]+1
            c[1] = pad
            rise = pad & 1 and not state[1] & 1
            # To stroke at 7 the swimmer must ease off Right at 6.
            c[14] = 11 if rise and t == 7 and state[1] & 128 else 8
            c[0x214] = 99 if rise else 108
            c[255] = 4 if rise else 0
            if t == 6 and not pad & 128:
                c[-1] = 1
                if self.fault == "unrelated":
                    c[255] = 16
            if t == 16 and c[-1] and self.fault == "late":
                c[255] = 32
            if t >= 17 and self.fault != "sticky":
                c[-1] = 0
            return bytes(c)

    def window(self, fault="", strength=.9):
        from tools.sentar.smb_swim import Water
        model = self.Pool(fault)
        original = bytearray([130]*20)
        original[5] |= 1
        states = [bytes(2070)]
        for p in original:
            states.append(model.step(states[-1], p))
        obs = {t: [t, t, 0, 100 if t == 7 else 109, 0, 0, 0, 0, 900, 0] for t in range(2, 16)}
        return Water(model, original, states, obs, 2, 15, 18, [[7., strength]])

    def test_later_stroke_needs_earlier_direction_change(self):
        w = self.window()
        original = bytes(w.pads)
        q = w.refine()
        self.assertTrue(q["ordered"])
        self.assertEqual(q["rejoined"], 17)
        self.assertEqual(q["before"]["presses"], [6])
        self.assertEqual(q["after"]["presses"], [7])
        self.assertEqual(q["after"]["requests"], [7])
        self.assertLess(q["after"]["sound"], q["before"]["sound"])
        self.assertLess(q["after"]["motion"], q["before"]["motion"])
        self.assertFalse(w.pads[5] & 128)
        self.assertEqual(w.pads[:1]+w.pads[15:], original[:1]+original[15:])
        self.assertEqual(advance(w.lift, w.states[0], w.pads), w.states[-1])

    def test_cannot_trade_hidden_state_or_other_sound_for_pose(self):
        for fault in ("sticky", "unrelated", "late"):
            with self.subTest(fault=fault):
                w = self.window(fault)
                original = bytes(w.pads)
                q = w.refine()
                self.assertNotIn("after", q)
                self.assertFalse(q["ordered"])
                self.assertEqual(w.pads, original)

    def test_weak_peak_cannot_retime_ordered_attack(self):
        w = self.window(strength=.3)
        original = bytes(w.pads)
        trial = dict(before=w.measure(w.pads[w.start-1:w.end]))
        w.retry(trial)
        self.assertFalse(trial["ordered"])
        self.assertNotIn("after", trial)
        self.assertEqual(w.pads, original)

    def test_free_pass_can_skip_an_unconvincing_sound(self):
        w = self.window(strength=.3)
        result = w.refine()
        self.assertNotIn("ordered", result)
        self.assertEqual(result["after"]["presses"], [])
        self.assertLess(result["after"]["motion"], result["before"]["motion"])
        self.assertLess(result["after"]["sound"], result["before"]["sound"])
        self.assertEqual(w.states[-1], advance(w.lift, w.states[0], w.pads))

    def test_windows_keep_silent_attacks_and_spacing(self):
        from tools.sentar.smb_swim import windows
        peaks = smb_track.strokes([[8., .9], [14., .9], [20., .9]])
        slots = windows([7, 9, 13, 21], [7, 13, 21], peaks, 7, 21)
        self.assertEqual(slots[7], (7, 7, True))
        self.assertNotIn(8, slots)
        self.assertEqual(slots[9], (9, 9, False))
        self.assertEqual(slots[14], (13, 15, True))
        self.assertEqual(slots[20], (19, 21, True))
        self.assertFalse(windows([8], [7], peaks, 1, 21))
        self.assertFalse(windows([8], [], peaks, 1, 21))

    def test_press_occurs_exactly_once_even_on_three_update_window(self):
        from tools.sentar.smb_swim import attacks
        nodes = [(0, -100, [])]
        for t in (4, 5, 6):
            nodes = [(pad, t if hit else recent, marks+([t] if hit else []))
                     for prev, recent, marks in nodes
                     for pad, hit in attacks((4, 6, True), t, prev, recent)]
        self.assertEqual({tuple(m) for _, _, m in nodes}, {(4,), (5,), (6,)})
        self.assertFalse(list(attacks((6, 6, True), 6, 1, -100)))

    def test_guide_keeps_fractional_motion_without_charging_it(self):
        from tools.sentar.smb_swim import guide
        base = bytes(2070)
        shifted = bytearray(base)
        shifted[0x400] = 220
        opts = {i: (float(i), base if i == 8 else bytes(shifted), bytes([i]), 0)
                for i in range(9)}
        kept = guide(opts, base, 6)
        self.assertEqual(len(kept), 6)
        self.assertIn(opts[8], kept)
        self.assertIn(opts[0], kept)
        self.assertEqual(sorted(k[0] for k in kept), [k[0] for k in kept])

    def test_optional_direction_search_stays_on_horizontal_controls(self):
        from tools.sentar.smb_swim import steering
        self.assertEqual(steering(163, True), (162,))
        self.assertEqual(steering(131, False), (130,))
        self.assertEqual(steering(1, True), (0,))
        self.assertEqual(set(steering(131, True)), {130, 2, 66})

    def test_smoothing_keeps_the_a_bit(self):
        w = self.window()
        keys = bytearray(w.pads[w.start-1:w.end])
        keys[4] = 67
        # The harness remembers the brake until 17. With the initial full
        # path a shorter rejoin is possible, but this comparison is to 17.
        revised, changes = w.smooth(bytes(keys), 17)
        self.assertTrue(changes)
        self.assertNotIn(67, revised)
        self.assertEqual([p & 1 for p in revised], [p & 1 for p in keys])
        self.assertEqual(w.states[-1], advance(w.lift, w.states[0], w.pads[:1]+revised+w.pads[15:]))

    def test_no_coasting_over_a_different_sound(self):
        w = self.window("unrelated")
        keys = bytearray(w.pads[w.start-1:w.end])
        keys[4] = 67
        revised, changes = w.smooth(bytes(keys), 15)
        self.assertFalse(changes)
        self.assertEqual(revised, keys)


class TestPeriodicFloor(unittest.TestCase):
    def sprint(self, extra=1, phase=1, length=136):
        # The timestamps are regular. A longer displacement is visible in
        # most periods, but the floor repeats every eight pixels.
        ideal, raw, rows, expected = [], [], [], []
        for i in range(length):
            ticks = 3*i+extra*((i+10)//20)
            x = (ticks*5+phase)//2
            dx = x-ideal[-1] if i else 0
            old = dx-8 if abs(i-70) <= 1 and dx >= 8 else dx
            if old != dx:
                expected.append([23+i, old, dx])
            costs = [800]*19
            costs[dx+2] = 150
            costs[old+2] = 20
            digits = [[0, 900]]
            hud = dict(w=digits*2, c=digits, s=digits, t=digits)
            rows.append(dict(i=23+i, bottom=costs, main=costs[:], pose=[], hud=hud, light=[90, 700]))
            ideal.append(x)
            raw.append(old+(raw[-1] if i else 0))
        return rows, ideal, raw, expected

    def test_two_phases_and_three_lengths(self):
        for extra in (1, 2, 3):
            for fraction in (0, 1):
                with self.subTest(extra=extra, fraction=fraction):
                    rows, ideal, raw, expected = self.sprint(extra, fraction)
                    result, changes = smb_ground.unwrap(rows, raw, {93}, extra)
                    self.assertEqual(result, ideal)
                    self.assertEqual(changes, expected)
                    self.assertEqual(smb_ground.unwrap(rows, ideal, {93}, extra), (ideal, []))

    def test_ambiguous_pair_requires_two_supported_alternatives(self):
        rows, _, raw, expected = self.sprint()
        self.assertEqual(expected, [[93, 2, 10], [94, 0, 8]])
        for change in ("repeat", "weak", "flat", "main", "stop"):
            with self.subTest(change=change):
                sample, camera = deepcopy(rows), list(raw)
                if change == "repeat":
                    sample[71]["repeat"] = True
                if change == "weak":
                    sample[70]["bottom"][12] = 420
                if change == "flat":
                    sample[70]["bottom"][13] = sample[70]["bottom"][12]
                if change == "main":
                    sample[70]["main"][12] = 420
                if change == "stop":
                    camera[74] = camera[73]
                self.assertEqual(smb_ground.unwrap(sample, camera, {93}, 1), (camera, []))

    def test_clock_from_unaffected_strides_retracks_scene(self):
        rows, ideal, raw, expected = self.sprint()
        times = [3*i for i in range(len(rows))]
        before = [smb_scenes.scene(rows, times, raw)]
        saved = deepcopy(before)
        result = smb_scenes.periodic_motion(rows, times, before)
        self.assertEqual(before, saved)
        after = dict(smb_scenes.scene(rows, times, ideal), stride_repairs=expected)
        self.assertEqual(result, [after])
        self.assertEqual(smb_cadence.Display(result).breaks, list(range(33, 155, 20)))

    def test_too_few_long_strides_or_wrong_rate(self):
        for rate, length in ((3, 85), (2, 136), (4, 136)):
            rows, _, raw, _ = self.sprint(length=length)
            times = [rate*i for i in range(len(rows))]
            groups = [smb_scenes.scene(rows, times, raw)]
            self.assertIs(smb_scenes.periodic_motion(rows, times, groups), groups)

    def test_changing_clock_invalidates_repair(self):
        from unittest.mock import patch

        rows, _, raw, _ = self.sprint()
        times = [3*i for i in range(len(rows))]
        groups = [smb_scenes.scene(rows, times, raw)]
        with patch.object(smb_cadence, "mark", side_effect=[[93], [94]]) as fit:
            self.assertIs(smb_scenes.periodic_motion(rows, times, groups), groups)
            self.assertEqual(fit.call_count, 2)


class TestSparseCoasting(unittest.TestCase):
    def test_two_short_strides_relax_the_speed_prior_only_nearby(self):
        def scan(ticks, x):
            rows = [[i, t, 0, 0, y] for i, (t, y) in enumerate(zip(ticks, x))]
            travel = {t: (True, False) for t in range(60)}
            travel[10] = (False, True)
            travel[19] = (False, False)
            before = deepcopy(travel)
            result = smb_track.coasting(rows, travel)
            self.assertEqual(before, travel)
            return result

        self.assertEqual(scan([10, 13, 16], [15, 22, 29]), [7, 8, 9, *range(11, 19)])
        for x in ([15, 22, 30], [15, 23, 30], [15, 21, 29], [0, 8, 6]):
            self.assertEqual(scan([10, 13, 16], x), [])
        self.assertEqual(scan([9, 12, 16], [0, 7, 17]), [])  # 17.5 rounds down
        self.assertEqual(scan([7, 7, 13], [0, 0, 13]), [])
        self.assertEqual(scan([1, 4, 7], [-1, 6, 13]), [])
        self.assertEqual(scan([0, 10, 20], [0, 22, 44]), [])

    def test_horizontal_tempering_keeps_height_facing_scroll_and_hud(self):
        state = bytes(2070)
        for strength in (499, 500, 900):
            p = [3, 11, 9, 44, 3, 1, 10, 300, strength, -90]
            before = p[:]
            centered = p[:]
            centered[2] = 0
            full = smb_track.score(state, p, "score", p)
            kept = smb_track.score(state, centered, "score", p)
            value = smb_track.picture_cost(state, p, "score", p, False, horizontal=True)
            self.assertAlmostEqual(value, kept+smb_track.SOFT_POSE*(full-kept))
            self.assertEqual(p, before)

    def test_free_search_can_release_a_sprint_between_pictures(self):
        class MissedRelease(TwoExits):
            def step(self, state, pad):
                if not state[0x770]:
                    return super().step(state, pad)
                c = bytearray(state)
                c[9] += 1
                t = c[9]
                x = t*5//2-int(t >= 51)
                c[0x71c] = x
                c[0x6d], c[0x86] = divmod(60+x, 256)
                c[14], c[0x217], c[0x214] = 8, 60, 144
                if t == 51 and pad & 128:
                    c[14] = 6
                if t == 96:
                    c[14], c[0x7e2] = 5, 1
                return bytes(c)

        model = MissedRelease()
        seed, _ = start_game(model, 0)
        rows = [[i, t, 62, 145, t*5//2-int(t >= 51), 0, 0, 300, 980, 0]
                for i, t in enumerate(range(1, 96, 3))]
        job = dict(level=11, goal="flag", end=104, mode="score", width=2,
                   timer=300, coins=0, score=10, signals=[])
        beam = smb_track.Beam(model, seed, 1, job, rows)
        before = deepcopy((rows, job, beam.travel))
        self.assertEqual(beam.travel[51], (True, False))
        (keys, report), = beam.solve(None)
        self.assertEqual(report["strategy"], "coast")
        self.assertIn(51, report["coasting"])
        self.assertFalse(keys[50] & 128)
        self.assertLess(report["proposal_loss"], report["loss"])
        self.assertAlmostEqual(report["loss"], beam.flag_loss(keys), places=4)
        self.assertEqual((rows, job, beam.travel), before)


class TestPressRemoval(unittest.TestCase):
    def setUp(self):
        self.pads = bytes([130, 131, 131, 129, 129, 0, 1, 0])
        self.seed = bytes(2070)

    def test_try_the_whole_press_across_changes_of_chord(self):
        from tools.sentar import smb_durations as dur
        from tools.sentar.smb_branches import erase

        report, moves = dur.erasures(TestHoldLengths.Model(), self.seed, self.pads, 1)
        self.assertEqual(report["tested"], 4)
        self.assertIn([2, 5, 6, 1], report["proposals"])
        self.assertIn((1, 5, 6, 1), moves)
        self.assertEqual(erase(self.pads, moves), bytes(len(self.pads)))
        self.assertEqual(erase(self.pads, [(1, 5, 6, 1)]), bytes([130, 130, 130, 128, 128, 0, 1, 0]))
        for bad in ((1, 5, 6, 3), (2, 5, 6, 1), (1, 5, 4, 1), (0, 3, 9, 2)):
            with self.assertRaises(ValueError):
                erase(self.pads, [bad])

    def test_reject_sound_sprite_or_hidden_change_and_truncated_rejoin(self):
        from tools.sentar import smb_durations as dur

        for index in (255, 0x217, 57):
            model = TestHoldLengths.Model(index)
            _, moves = dur.erasures(model, self.seed, [1, 1, 1, 0, 1, 1, 0], 3)
            self.assertEqual(moves, [(4, 6, 7, 1)] if index == 57 else [])
        _, moves = dur.erasures(TestHoldLengths.Model(), self.seed, [1, 1], 1)
        self.assertFalse(moves)
        for invalid in (0, 61, True):
            with self.assertRaises(ValueError):
                dur.erasures(TestHoldLengths.Model(), self.seed, self.pads, invalid)

    def test_lag_rows_and_release(self):
        from tools.sentar import smb_durations as dur
        from tools.sentar.smb_branches import erase

        offsets = [1, 3, 4, 6, 7, 8, 10, 12, 13]
        proposal = [(1, 5, 6, 1)]
        mapped = dur.display_erasures(offsets, self.pads, proposal)
        self.assertEqual(mapped, [(4, 9, 11, 1)])
        pads = [0, 0, 130, 130, 131, 131, 131, 129, 129, 0, 0, 1, 1, 0]
        self.assertEqual(list(erase(pads, mapped)), pads[:4]+[130]*3+[128]*2+pads[9:])
        with self.assertRaises(ValueError):
            dur.display_erasures(offsets[:-1], self.pads, proposal)

    def test_replay_rejects_sound_change_then_rechecks_the_remaining_edit(self):
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from tools.sentar import smb_branches as branch, smb_worker
        from tools.sentar.smb_replay import movie_bytes

        pads = [0, 1, 1, 0, 2, 2, 0, 0]
        source = movie_bytes("rnm 1\n", [], pads, 0)
        proposals = [(1, 3, 4, 1), (4, 6, 7, 2)]
        output = [(b"picture", b"sample")]*len(pads)
        packet = dict(witness=source.decode("ascii"), complete=[0], t0=0,
                      hashes=[branch.signature(*q) for q in output], keys=pads, rows=len(pads))
        for row in (3, 7):
            with TemporaryDirectory() as folder, patch.object(smb_worker, "Machine"), \
                    patch.object(smb_worker, "checks", return_value=(bytes(len(pads)), None)), \
                    patch.object(branch, "PipeSession") as player:
                Path(folder, "witness.rnm").write_bytes(source)
                run = player.return_value.__enter__.return_value
                run.movie_total, run.region = len(pads), "ntsc"
                run.step_movie.side_effect = output[:row]+[(b"picture", b"wrong")]+output+[None]
                report = smb_worker.probe([], "", folder, packet, 1, None, removals=proposals)
                audit = report["erasures"]
                self.assertEqual(audit["conflicts"][0]["row"], row)
                if row == 3:
                    self.assertEqual(player.call_count, 2)
                    self.assertEqual(audit["selected"], [proposals[1]])
                    alt, = report["verified"]
                    self.assertEqual(audit["movie_sha256"], alt["sha256"])
                    self.assertEqual(bytes.fromhex(alt["pads"]), bytes(pads[:4]+[0]*4))
                else:
                    self.assertEqual(player.call_count, 1)
                    self.assertNotIn("movie_sha256", audit)
                    self.assertFalse(report["verified"])

    def test_attempt_limit_cannot_certify_a_failing_replay(self):
        from unittest.mock import Mock
        from tools.sentar import smb_branches, smb_worker

        pads = bytes([1, 0]*6)
        proposals = [(i, i+1, i+2, 1) for i in range(0, len(pads), 2)]
        report = dict(verified=[], rejected=[])
        failures = [smb_branches.OutputMismatch(p[0]) for p in proposals]
        play = Mock(side_effect=failures)
        smb_worker.verify_erasures(pads, report, proposals, play)
        self.assertEqual(play.call_count, 4)
        self.assertEqual(len(report["erasures"]["conflicts"]), 4)
        self.assertFalse(report["verified"])
        self.assertNotIn("movie_sha256", report["erasures"])


class TestCompetingContinuations(unittest.TestCase):
    class Fixed:
        def step(self, state, pad):
            c = bytearray(state)
            c[0x770], c[0x772], c[14], c[0x7f8] = 1, 3, 8, 3
            c[0x86] = c[0x217] = c[12]
            c[0x214] = 144
            return bytes(c)

    def setUp(self):
        plan = two_rooms()
        job = plan["stages"][0]
        rows = plan["observations"]["measured"]
        rows.extend([[4+j, 18+3*j, 60, 145, 0, 0, 0, 300, 950, 0] for j in range(34)])
        job["rooms"][1]["goal"] = "pipe"
        job["rooms"].append(dict(job["rooms"][1], size=34, end=122, goal="flag", score=0))
        self.search = smb_follow.Search(self.Fixed(), job, rows)
        self.parents = []
        self.branches = []
        for i, x in enumerate((67, 60)):
            state = bytearray(2070)
            state[12] = x
            reports = [dict(loss=6+4*i, forecast=1)]
            prefix = bytes([2+i])*(5+i)
            parent = smb_follow.Branch(bytes(state), 0, prefix, reports, {})
            following = dict(loss=8-3*i, forecast=0 if i else 7, recovered=True)
            self.parents.append(parent)
            self.branches.append(parent._replace(path=prefix+bytes(8), reports=reports+[following]))

    def test_a_supported_continuation_can_reverse_the_pair_order(self):
        from unittest.mock import patch

        # The first pair fits the past better. Only the second explains
        # what happens on the far side of the following pipe.
        branches = self.branches
        before = deepcopy(branches)
        with patch.object(self.search, "expand", side_effect=[[b] for b in branches]) as expand:
            options = self.search.choices(self.parents)
        self.assertEqual(expand.call_count, 2)
        self.assertEqual(options, [(self.parents[i], [branches[i]]) for i in (1, 0)])
        self.assertEqual(before, branches)
        report, = self.search.comparisons
        self.assertEqual(report["losses"], [13, 14])
        self.assertEqual(report["preferred"], 1)
        future = report["continuation"]
        self.assertEqual(future["through"], 90)
        self.assertEqual(future["previous"], 0)
        self.assertEqual(future["exits"], [13, 14])
        # Replace both forecasts and charge only the new trial steps.
        self.assertEqual(future["losses"][1], 9+5+.02*(90-14))
        self.assertGreater(future["losses"][0], future["losses"][1]+8)

    def test_both_sides_must_be_available_and_the_advantage_clear(self):
        from unittest.mock import patch

        for trials in ([10, smb_track.Miss()], [smb_track.Miss()], [12, 2], [14, 2]):
            report = dict(preferred=0)
            with patch.object(smb_follow, "preview", side_effect=trials):
                self.search.compare_future(1, self.branches, report)
            self.assertEqual(report["preferred"], int(trials == [14, 2]))
            if any(isinstance(v, smb_track.Miss) for v in trials):
                self.assertNotIn("continuation", report)

    def test_no_comparison_for_agreement_same_time_or_missing_observations(self):
        from unittest.mock import patch

        a, b = self.branches
        with patch.object(smb_follow, "preview") as check:
            self.search.compare_future(1, [a, b], dict(preferred=1))
            self.search.compare_future(1, [a, b._replace(path=a.path)], dict(preferred=0))
            self.search.compare_future(2, [a, b], dict(preferred=0))
            self.search.parts[2][0]["end"] = 61
            self.search.compare_future(1, [a, b], dict(preferred=0))
            check.assert_not_called()

    def test_cached_room_after_a_distant_failure_is_not_recomputed(self):
        from unittest.mock import patch

        search = self.search
        search.parts.append(search.parts[-1])
        for branch in self.branches:
            branch.reports[-1]["forecast"] = 0
        calls = []

        def expand(state, delay, path, reports, phase):
            depth = len(reports)
            search.visits[depth] += 1
            calls.append((depth, len(path)))
            if depth == 0:
                return self.parents
            if depth == 1:
                return [self.branches[len(path)-5]]
            if depth == 3 and path[0] == 2:
                return []
            child = smb_follow.Branch(state, delay, path+b"x", reports+[dict(loss=0)], phase)
            return [child]

        with patch.object(search, "expand", side_effect=expand):
            _, path, _, _ = search.walk(bytes(2070), 0, b"", [], {})
        # A naive two-room cutoff would throw away the already completed
        # second branch after an error first observed in room four.
        self.assertEqual(path, self.branches[1].path+b"xx")
        self.assertEqual(calls, [(0, 0), (1, 5), (1, 6), (2, 13), (3, 14), (2, 14), (3, 15)])

    def test_reuse_cannot_remove_visit_or_distance_limits(self):
        search = self.search
        search.visits[3] = 1
        self.assertTrue(search.within_budget(1, None))
        self.assertFalse(search.within_budget(0, None))
        self.assertFalse(search.within_budget(0, []))
        self.assertTrue(search.within_budget(0, self.branches))
        search.visits[4] = 1
        self.assertFalse(search.within_budget(0, self.branches))
        search.visits[4] = 6
        self.assertFalse(search.within_budget(1, self.branches))
        self.assertFalse(search.within_budget(2, None))


class TestFilteredEntrance(unittest.TestCase):
    class Obstacle(TwoExits):
        """A false match already visible before the player could reach it."""
        def step(self, state, pad):
            if not state[0x770]:
                return super().step(state, pad)
            c = bytearray(state)
            t = c[9] = state[9]+1
            c[14] = 8
            c[0x86] = c[0x217] = 60+(t-1)//3
            if t == 13:
                c[12] = pad & 1
            c[0x214] = 128 if c[12] and t <= 31 else 180
            if t == 40 and not c[12]:
                c[14], c[0x7e2] = 5, 1
            return bytes(c)

    def setUp(self):
        self.lift = self.Obstacle()
        self.seed, _ = start_game(self.lift, 0)
        self.job = dict(mode="score", level=11, width=1, goal="flag", end=48, score=10,
                        coins=0, timer=300, signals=[])
        self.rows = [[i, 3*i+1, 73, 129, 0, 0, 0, 300, 920, 0] for i in range(11)]
        self.rows.extend([[i, 3*i+1, 60+i, 181, 0, 0, 0, 300, 920, 0] for i in range(11, 14)])

    def test_horizontal_gate_cannot_hide_the_onset_of_clutter(self):
        original = deepcopy(self.rows)
        beam = smb_track.Beam(self.lift, self.seed, 1, self.job, self.rows)
        self.assertEqual([p[0] for p in beam.rows if p[8] == -1], [0, 1, 2, 3])
        self.assertEqual(smb_track.entrance_clutter(beam.rows, 1, 181), [])
        self.assertEqual(beam.clutter, list(range(4, 11)))
        self.assertEqual(self.rows, original)

    def test_recovery_replays_and_charges_the_surviving_hits(self):
        original = deepcopy(self.rows)
        (keys, report), = smb_track.track(self.lift, self.seed, 1, self.job, self.rows)
        self.assertEqual(report["strategy"], "occlusion")
        self.assertTrue(report["recovered"])
        self.assertEqual(report["masked_pictures"], list(range(4, 11)))
        self.assertEqual(self.rows, original)
        self.assertFalse(keys[12] & 1)
        self.assertTrue(smb_track.valid(advance(self.lift, self.seed, keys), self.job))
        self.assertGreaterEqual(report["loss"], 7*23*1.42)

    def test_no_extra_credit_from_later_frames_or_an_inactive_height(self):
        beam = smb_track.Beam(self.lift, self.seed, 1, self.job, self.rows)
        for end, height in ((13, 181), (48, 129), (48, 249)):
            rows = [p for p in beam.rows if p[1] <= end]
            self.assertEqual(smb_track.entrance_proposal(self.rows, rows, 1, end, height), [])
        # The first sightings must be real detections, even when they
        # were filtered out before the horizontal scoring stage.
        weak = deepcopy(self.rows)
        for p in weak[:4]:
            p[8] = 300
        self.assertEqual(smb_track.entrance_proposal(weak, beam.rows, 1, 48, 181), [])
        self.assertEqual(smb_track.entrance_proposal(self.rows, [], 1, 48, 181), [])



class TestRecoveredTrack(unittest.TestCase):
    class Wall(TwoExits):
        """Right without a jump stalls, so the scout misses a later arc."""
        def step(self, state, pad):
            if not state[0x770]:
                return super().step(state, pad)
            c = bytearray(state)
            t = c[9] = state[9]+1
            if t == 40:
                c[12] = int(not pad & 1)
            if t == 55:
                c[13] = pad & 1
            x = 2*(min(t, 40) if c[12] else t)
            c[0x71c], c[0x217] = x, 60
            c[0x6d], c[0x86] = divmod(x+60, 256)
            height = 2*max(0, min(t-54, 84-t, 10)) if c[13] else 0
            c[0x214], c[0xce] = 144-height, 145-height
            c[14] = 6 if c[12] or (t == 41 and pad & 1) else 8
            if t == 100 and not c[12]:
                c[14], c[0x7e2] = 5, 1
            return bytes(c)

    def setUp(self):
        self.model = self.Wall()
        self.seed, _ = start_game(self.model, 0)
        self.job = dict(mode="score", level=11, width=1, goal="flag", end=108,
                        score=10, coins=0, timer=300, signals=[])
        self.rows = []
        for i, t in enumerate(range(1, 101, 3)):
            height = 2*max(0, min(t-54, 84-t, 10))
            self.rows.append([i, t, 60, 145-height, 2*t, 0, 0, 300, 900, 0])

    def beam(self):
        return smb_track.Beam(self.model, self.seed, 1, self.job, self.rows)

    def test_a_playable_path_can_reveal_another_jump_beyond_a_wall(self):
        beam = self.beam()
        before = deepcopy((self.rows, self.job, beam.rows, beam.pictures, beam.travel))
        (keys, report), *others = beam.solve(None)
        original, prior = others[0]
        self.assertFalse(original[54] & 1)
        self.assertTrue(keys[54] & 1)
        self.assertEqual(report["strategy"], "reacquire")
        self.assertEqual(report["reacquired"]["pictures"], list(range(15, 27)))
        self.assertGreater(report["reacquired"]["before"], 90)
        self.assertEqual(report["reacquired"]["after"], 0.)
        self.assertLess(report["loss"], prior["loss"])
        self.assertAlmostEqual(beam.flag_loss(keys), report["loss"], places=4)
        self.assertTrue(smb_track.valid(advance(self.model, self.seed, keys), self.job))
        self.assertEqual(before, (self.rows, self.job, beam.rows, beam.pictures, beam.travel))

    def test_hidden_track_requires_anchors_and_a_continuous_sequence(self):
        beam = self.beam()
        self.assertEqual(len(beam.filtered), 1)
        first, last = 15, 26
        for i, field, value in [(first-1, 8, -1), (last+1, 8, 0), (first, 3, 44),
                                (last, 2, 199), (first+1, 8, 0), (first+2, 1, 55)]:
            original = deepcopy(self.rows)
            self.rows[i][field] = value
            self.assertEqual(self.beam().filtered, [])
            self.rows = original
        no_gap = deepcopy(self.rows)
        del self.rows[first+1:first+4]  # A genuine 12-update gap, still strictly ordered.
        self.assertEqual(self.beam().filtered, [])
        self.rows = no_gap
        self.assertEqual(smb_track.filtered_tracks(self.rows, beam.rows[first:], 1), [])
        self.assertEqual(smb_track.filtered_tracks(self.rows, beam.rows[:last+1], 1), [])

    def test_a_few_noisy_heights_cannot_wake_up_the_search(self):
        for row in self.rows:
            row[3] = 139 if row[0] in (18, 20, 22) else 145
        beam = self.beam()
        (_, report), = beam.solve(None)
        self.assertEqual(report["trials"], [[1, "observe"]])
        self.assertNotIn("reacquired", report)

    def test_only_a_confirmed_position_can_override_the_sprint_filter(self):
        group = self.beam().filtered[0]
        states = {}
        for p in group:
            c = bytearray(2070)
            c[14], c[0x217], c[0x214], c[0x71c] = 8, 60, 144, p[4]
            states[p[1]] = bytes(c)
        self.assertTrue(smb_track.supported_track(states, group))
        tick = group[1][1]
        for key, diff in [(14, -1), (0x217, -5), (0x71c, 2)]:
            bad = bytearray(states[tick])
            bad[key] += diff
            self.assertFalse(smb_track.supported_track({**states, tick: bytes(bad)}, group))
        del states[tick]
        self.assertFalse(smb_track.supported_track(states, group))

    def test_reject_a_higher_original_cost_or_early_exit(self):
        beam = self.beam()
        original = beam.run(beam.first, "observe")
        hidden = beam.filtered[0]
        pictures = dict(beam.pictures)
        for p in hidden:
            pictures[p[1]] = p, pictures[p[1]][1]
        trials = beam.run(beam.first, "reacquire", pictures=pictures)
        keys, report = trials[0]
        over = [(keys, dict(report, loss=original[0][1]["loss"]+1))]
        early = [(keys, dict(report, accepted=hidden[-1][1]-1))]
        for alternatives in [over, early, original, []]:
            self.assertEqual(beam.compare_tracks(original, alternatives, hidden, pictures), original)
        self.assertNotEqual(beam.compare_tracks(original, trials, hidden, pictures), original)
    def test_different_signs_do_not_combine_into_a_false_alarm(self):
        for row in self.rows:
            if 18 <= row[0] < 24:
                row[3] = 139 if row[0] % 2 else 151
            else:
                row[3] = 145
        beam = self.beam()
        self.assertTrue(beam.filtered)
        (keys, report), = beam.solve(None)
        self.assertEqual(report["trials"], [[1, "observe"]])
        self.assertTrue(smb_track.valid(advance(self.model, self.seed, keys), self.job))

    def test_preview_does_not_reuse_evidence_beyond_the_preview(self):
        beam = self.beam()
        partial = beam.solve(58)
        self.assertEqual(len(partial), 58)
        self.assertEqual(beam.trials, [[1, "observe"]])
        self.assertFalse(partial[54] & 1)
