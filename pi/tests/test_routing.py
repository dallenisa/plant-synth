"""Phase 3: scales, transpose, velocity, CC routing and drums in the classic engine.
Run from the pi/ folder:  python -m unittest discover -s tests -v"""
import copy
import json
import os
import random
import sys
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PI = os.path.dirname(HERE)
sys.path.insert(0, PI)
sys.path.insert(0, HERE)

import presets as pst  # noqa: E402
import classic_scenario as sc  # noqa: E402

for _name in ("mido", "fluidsynth"):
    sys.modules.setdefault(_name, types.ModuleType(_name))
import mushroom_synth as ms  # noqa: E402


def routing(**kw):
    r = pst.default_routing("gm")
    r.update(kw)
    return r


MAJOR = {"root": 0, "intervals": [0, 2, 4, 5, 7, 9, 11]}


class Scales(unittest.TestCase):
    def test_every_named_scale_is_valid_and_snaps_correctly_for_every_root_and_note(self):
        ids = [s["id"] for s in pst.SCALES]
        self.assertEqual(ids, ["major", "minor", "major_pentatonic", "minor_pentatonic", "dorian", "mixolydian",
                               "whole_tone", "blues", "chromatic"])
        for sc_ in pst.SCALES:
            iv = sc_["intervals"]
            self.assertEqual(iv, sorted(set(iv)), sc_["id"])
            self.assertEqual(iv[0], 0)
            for root in range(12):
                pcs = {(root + i) % 12 for i in iv}
                for note in range(128):
                    got = pst.snap_to_scale(note, root, iv)
                    self.assertIn(got % 12, pcs, (sc_["id"], root, note))
                    # nothing in the scale is closer; on a tie the lower note wins
                    best = min(abs(note - k) for k in range(0, 128) if k % 12 in pcs)
                    self.assertEqual(abs(got - note), best, (sc_["id"], root, note))
                    self.assertTrue(0 <= got <= 127)
                    if (note - best) >= 0 and (note + best) <= 127 and (note + best) % 12 in pcs \
                            and (note - best) % 12 in pcs:
                        self.assertEqual(got, note - best)            # a tie goes down

    def test_notes_already_in_the_scale_are_unchanged_and_chromatic_is_the_identity(self):
        for note in range(128):
            self.assertEqual(pst.snap_to_scale(note, 5, list(range(12))), note)
        self.assertEqual([pst.snap_to_scale(n, 0, MAJOR["intervals"]) for n in (60, 62, 64, 65, 67, 69, 71)],
                         [60, 62, 64, 65, 67, 69, 71])

    def test_examples(self):
        a_minor_pent = [0, 3, 5, 7, 10]
        # A minor pentatonic: A C D E G.  B(71) is between A(69) and C(72): nearer A... 2 vs 1 -> C
        self.assertEqual(pst.snap_to_scale(71, 9, a_minor_pent), 72)
        self.assertEqual(pst.snap_to_scale(61, 9, a_minor_pent), 60)       # C#: C is 1 below, D 1 above -> down
        self.assertEqual(pst.snap_to_scale(66, 9, a_minor_pent), 67)       # F#: E is 2 away, G only 1
        self.assertEqual(pst.snap_to_scale(61, 0, MAJOR["intervals"]), 60)  # tie C#: down

    def test_extreme_notes_stay_in_midi_range_through_route_note(self):
        r = routing(scale={"root": 0, "intervals": [0]})           # only C
        for note in (0, 1, 126, 127):
            ch, out, _ = pst.route_note(note, 100, r)
            self.assertTrue(0 <= out <= 127 and out % 12 == 0, (note, out))
        self.assertEqual(pst.route_note(127, 100, r)[1], 120)       # G9 -> C9
        self.assertEqual(pst.route_note(0, 100, routing(scale={"root": 1, "intervals": [0]}))[1], 1)   # C#: up, never below 0


class TransposeAndRange(unittest.TestCase):
    def test_transpose_after_snapping_and_clamped_to_midi(self):
        r = routing(scale=MAJOR, transpose=5)
        self.assertEqual(pst.route_note(61, 100, r)[1], 60 + 5)     # C# -> C -> +5
        for tr in (-24, 24):
            for n in (0, 5, 60, 122, 127):
                out = pst.route_note(n, 100, routing(transpose=tr))[1]
                self.assertTrue(0 <= out <= 127)
                self.assertEqual(out, max(0, min(127, n + tr)))

    def test_range_folds_by_octaves_keeping_the_pitch_class(self):
        r = routing(melody_octave_range={"low": 48, "high": 72})
        for note in range(0, 128):
            out = pst.route_note(note, 100, r)[1]
            self.assertTrue(48 <= out <= 72, (note, out))
            self.assertEqual(out % 12, note % 12)
        self.assertEqual(pst.route_note(96, 100, r)[1], 72)         # C7 -> C5
        self.assertEqual(pst.route_note(24, 100, r)[1], 48)

    def test_range_smaller_than_an_octave_clamps_to_the_nearest_bound(self):
        r = routing(melody_octave_range={"low": 60, "high": 64})
        self.assertEqual(pst.route_note(71, 100, r)[1], 64)        # B: no B in 60..64
        self.assertEqual(pst.route_note(53, 100, r)[1], 60)        # F: no F in 60..64
        self.assertEqual(pst.route_note(62, 100, r)[1], 62)

    def test_transpose_then_range(self):
        r = routing(transpose=12, melody_octave_range={"low": 48, "high": 72})
        self.assertEqual(pst.route_note(72, 100, r)[1], 72)         # 72 + 12 = 84, folded back to 72
        self.assertEqual(pst.route_note(60, 100, r)[1], 72)         # 60 + 12 = 72


class Velocity(unittest.TestCase):
    def test_linear_defaults_reproduce_the_old_rules_exactly(self):
        gm = pst.default_routing("gm")["velocity"]
        bowls = pst.default_routing("bowls")["velocity"]
        for v in range(1, 128):
            self.assertEqual(pst.velocity_out(v, gm), v)
            self.assertEqual(pst.velocity_out(v, bowls), 60 + v * 67 // 127)

    def test_curves(self):
        lin = {"min": 20, "max": 120, "curve": "linear"}
        soft, hard = dict(lin, curve="soft"), dict(lin, curve="hard")
        for v in range(1, 128):
            a, b, c = pst.velocity_out(v, lin), pst.velocity_out(v, soft), pst.velocity_out(v, hard)
            self.assertTrue(20 <= min(a, b, c) and max(a, b, c) <= 120, v)
            self.assertGreaterEqual(b, a - 1)                    # soft is at least as loud
            self.assertLessEqual(c, a + 1)                       # hard is at most as loud
        self.assertEqual(pst.velocity_out(127, soft), 120)
        self.assertEqual(pst.velocity_out(127, hard), 120)
        self.assertGreater(pst.velocity_out(32, soft), pst.velocity_out(32, hard) + 10)

    def test_never_silent_or_above_127(self):
        for curve in pst.CURVES:
            for lo, hi in ((0, 0), (0, 127), (127, 127), (0, 1)):
                for v in range(1, 128):
                    out = pst.velocity_out(v, {"min": lo, "max": hi, "curve": curve})
                    self.assertTrue(1 <= out <= 127)


class CcScaling(unittest.TestCase):
    M = {"target": "filter", "min": 0, "max": 127, "invert": False, "bend": 2}

    def test_identity_range_and_invert(self):
        for v in range(128):
            self.assertEqual(pst.scale_cc(v, self.M), v)
            self.assertEqual(pst.scale_cc(v, dict(self.M, invert=True)), 127 - v)
        m = dict(self.M, min=20, max=100)
        self.assertEqual((pst.scale_cc(0, m), pst.scale_cc(127, m)), (20, 100))
        self.assertEqual(pst.scale_cc(64, m), 60)
        m = dict(self.M, min=20, max=100, invert=True)
        self.assertEqual((pst.scale_cc(0, m), pst.scale_cc(127, m)), (100, 20))

    def test_min_above_max_also_inverts(self):
        m = dict(self.M, min=100, max=20)
        self.assertEqual((pst.scale_cc(0, m), pst.scale_cc(127, m)), (100, 20))

    def test_always_a_valid_cc_value(self):
        for lo, hi in ((0, 127), (127, 0), (50, 50), (0, 1)):
            for inv in (False, True):
                for v in range(128):
                    self.assertTrue(0 <= pst.scale_cc(v, dict(self.M, min=lo, max=hi, invert=inv)) <= 127)

    def test_pitch_bend_value(self):
        self.assertEqual(pst.bend_value(64), 0)
        self.assertEqual(pst.bend_value(0), -8192)
        self.assertEqual(pst.bend_value(127), (127 - 64) * 8192 // 64)
        self.assertTrue(-8192 <= pst.bend_value(127) <= 8191)


class Drums(unittest.TestCase):
    def test_degrees_map_onto_the_drum_notes(self):
        r = routing(scale=MAJOR, drums={"enabled": True, "kit_program": 0, "notes": list(pst.DEFAULT_DRUM_NOTES)})
        got = [pst.route_note(n, 100, r)[:2] for n in (60, 62, 64, 65, 67, 69, 71, 72)]
        self.assertEqual(got, [(9, 36), (9, 38), (9, 42), (9, 45), (9, 47), (9, 51), (9, 49), (9, 36)])

    def test_scale_root_and_snapping_choose_the_degree(self):
        r = routing(scale={"root": 9, "intervals": [0, 3, 5, 7, 10]},          # A minor pentatonic
                    drums={"enabled": True, "kit_program": 0, "notes": [36, 38, 42, 46, 49]})
        self.assertEqual([pst.route_note(n, 90, r)[1] for n in (57, 60, 62, 64, 67)], [36, 38, 42, 46, 49])
        self.assertEqual(pst.route_note(61, 90, r)[1], 38)          # C# snaps to C = degree 2
        self.assertEqual(pst.route_note(69 + 12, 90, r)[1], 36)     # any octave

    def test_no_scale_uses_the_pitch_class_and_short_lists_wrap(self):
        r = routing(drums={"enabled": True, "kit_program": 0, "notes": [36, 38, 42]})
        self.assertEqual([pst.route_note(n, 90, r)[1] for n in (60, 61, 62, 63, 71)], [36, 38, 42, 36, 42])

    def test_drums_ignore_transpose_and_range_and_keep_velocity(self):
        r = routing(transpose=7, melody_octave_range={"low": 60, "high": 61}, velocity={"min": 60, "max": 127, "curve": "linear"},
                    drums={"enabled": True, "kit_program": 0, "notes": [36]})
        self.assertEqual(pst.route_note(100, 127, r), (9, 36, 127))


class FakeSynthModel(sc.FakeSynth):
    """The fake synth, plus a model of what is sounding."""

    def __init__(self):
        super().__init__()
        self.sounding = set()

    def __getattr__(self, name):
        base = super().__getattr__(name)

        def call(*a):
            base(*a)
            if name == "noteon":
                self.sounding.add((a[0], a[1]))
            elif name == "noteoff":
                self.sounding.discard((a[0], a[1]))
            elif name == "cc" and a[1] == 123:
                self.sounding = {k for k in self.sounding if k[0] != a[0]}
        return call


def preset_list(**per_preset):
    p = pst.defaults()
    for i, r in per_preset.items():
        p[int(i[1:])]["classic"]["routing"] = r
    return p


def player(presets=None, bowls=7):
    fs = FakeSynthModel()
    p = ms.Player(fs, 1, bowls, presets or pst.defaults())
    p.set_preset(0)
    fs.log.clear()
    return p, fs


def on(ch, n, v=100):
    return sc.note_on(ch, n, v)


class HeldNotes(unittest.TestCase):
    def test_note_off_releases_the_output_note_even_after_a_scale_change(self):
        p, fs = player(preset_list(p0=routing(scale=MAJOR)))
        p.handle(on(0, 61))                                  # C# -> C
        self.assertEqual(fs.log[-1], ["noteon", 0, 60, 100])
        new = preset_list(p0=routing(scale={"root": 1, "intervals": [0, 2, 4, 5, 7, 9, 11]}, transpose=7))
        p.apply_presets(new)
        p.handle(sc.note_off(0, 61))
        self.assertEqual(fs.sounding, set())
        self.assertIn(["noteoff", 0, 60], fs.log)            # the same note it started

    def test_note_off_after_a_preset_change_and_into_drums(self):
        p, fs = player(preset_list(p0=routing(transpose=3),
                                   p1=routing(drums={"enabled": True, "kit_program": 8, "notes": [36, 38]})))
        p.handle(on(0, 60))
        p.handle(sc.preset(1))                               # to preset 2 (drums)
        self.assertEqual(fs.sounding, set())                 # all-notes-off released it
        self.assertIn(["cc", 0, 123, 0], fs.log)
        self.assertIn(["program_select", 9, 1, 128, 8], fs.log)
        p.handle(on(0, 61))                                  # a drum hit: C# is pitch class 1 -> the 2nd note
        self.assertEqual(fs.log[-1], ["noteon", 9, 38, 100])
        p.handle(sc.note_off(0, 60))                         # the pre-change note
        self.assertIn(["noteoff", 0, 63], fs.log)
        p.handle(sc.preset(0))                               # back: the drum channel is released too
        self.assertEqual(fs.sounding, set())
        self.assertIn(["cc", 9, 123, 0], fs.log)

    def test_two_inputs_on_one_output_note_release_it_together(self):
        p, fs = player(preset_list(p0=routing(scale={"root": 0, "intervals": [0]})))   # only C
        p.handle(on(0, 61))                                  # -> 60
        p.handle(on(0, 59))                                  # -> 60
        p.handle(sc.note_off(0, 61))
        self.assertEqual(fs.sounding, {(0, 60)})             # 59 still holds it
        p.handle(sc.note_off(0, 59))
        self.assertEqual(fs.sounding, set())

    def test_editing_notes_routing_releases_held_melody_but_not_the_drone(self):
        p, fs = player()
        p.handle(on(0, 60))
        p.handle(on(1, 48))
        p.apply_presets(preset_list(p0=routing(transpose=2)))
        self.assertEqual(fs.sounding, {(1, 48)})
        p.handle(sc.note_off(0, 60))
        p.handle(sc.note_off(1, 48))
        self.assertEqual(fs.sounding, set())

    def test_editing_only_velocity_or_cc_releases_nothing(self):
        p, fs = player()
        p.handle(on(0, 60))
        p.apply_presets(preset_list(p0=routing(velocity={"min": 10, "max": 90, "curve": "hard"})))
        self.assertEqual(fs.sounding, {(0, 60)})
        self.assertNotIn(["cc", 0, 123, 0], fs.log)

    def test_board_all_notes_off_then_late_note_off(self):
        p, fs = player(preset_list(p0=routing(transpose=5)))
        p.handle(on(0, 60))
        p.handle(sc.cc(0, 123, 0))
        self.assertEqual(fs.sounding, set())
        p.handle(sc.note_off(0, 60))
        self.assertEqual(fs.sounding, set())

    def test_never_seen_note_off_is_dropped_when_routing_remaps_but_passed_when_not(self):
        p, fs = player(preset_list(p0=routing(transpose=5)))
        p.handle(sc.note_off(0, 60))
        self.assertEqual(fs.log, [])
        p, fs = player()
        p.handle(sc.note_off(0, 60))
        self.assertEqual(fs.log, [["noteoff", 0, 60]])

    def test_random_sequences_never_leave_a_stuck_note(self):
        rng = random.Random(7)
        scales = [None, MAJOR, {"root": 9, "intervals": [0, 3, 5, 7, 10]}, {"root": 0, "intervals": [0]}]
        for trial in range(60):
            p, fs = player()
            down = []                                          # input notes currently held by the "board"
            for step in range(150):
                a = rng.random()
                if a < 0.35:
                    ch, n = rng.choice((0, 0, 0, 1)), rng.randint(30, 100)
                    p.handle(on(ch, n, rng.randint(1, 127)))
                    if (ch, n) not in down:
                        down.append((ch, n))
                elif a < 0.6 and down:
                    ch, n = down.pop(rng.randrange(len(down)))
                    p.handle(sc.note_off(ch, n))
                elif a < 0.7:
                    p.handle(sc.preset(rng.randrange(6)))
                elif a < 0.85:
                    new = pst.defaults()
                    for q in new:
                        q["classic"]["routing"] = routing(
                            scale=rng.choice(scales), transpose=rng.randint(-12, 12),
                            melody_octave_range=rng.choice([None, {"low": 48, "high": 72}]),
                            drums={"enabled": rng.random() < 0.3, "kit_program": rng.choice([0, 8, 25]),
                                   "notes": [36, 38, 42, 46]})
                        if rng.random() < 0.3:
                            q["classic"]["drone"] = None
                    p.apply_presets(new)
                elif a < 0.9:
                    p.handle(sc.cc(0, 123, 0))
                    p.handle(sc.cc(1, 123, 0))
            for ch, n in down:
                p.handle(sc.note_off(ch, n))
            self.assertEqual(fs.sounding, set(), "trial %d left %s" % (trial, fs.sounding))


class CcRouting(unittest.TestCase):
    def cc_map(self, **kw):
        base = pst.default_routing("gm")["cc_map"]
        for k, v in kw.items():
            base[k] = dict(base[k], **v)
        return base

    def test_defaults_vibrato_expression_and_bowls_drop_cc1(self):
        p, fs = player()
        p.handle(sc.cc(0, 1, 50))
        p.handle(sc.cc(1, 11, 70))
        self.assertEqual(fs.log, [["cc", 0, 1, 50], ["cc", 1, 11, 70]])
        p.handle(sc.preset(1))                               # bowl sound: CC1 off
        fs.log.clear()
        p.handle(sc.cc(0, 1, 50))
        self.assertEqual(fs.log, [])

    def test_cc1_to_filter_with_range_and_invert(self):
        r = routing(cc_map=self.cc_map(cc1={"target": "filter", "min": 30, "max": 110, "invert": True}))
        p, fs = player(preset_list(p0=r))
        for v, want in ((0, 110), (127, 30), (64, 70)):
            fs.log.clear()
            p.handle(sc.cc(0, 1, v))
            self.assertEqual(fs.log, [["cc", 0, 74, want]], v)

    def test_every_target_goes_to_its_controller(self):
        for target, num in (("volume", 7), ("expression", 11), ("filter", 74), ("reverb", 91), ("chorus", 93),
                            ("pan", 10), ("vibrato", 1)):
            p, fs = player(preset_list(p0=routing(cc_map=self.cc_map(cc11={"target": target}))))
            p.handle(sc.cc(1, 11, 99))
            self.assertEqual(fs.log, [["cc", 1, num, 99]], target)

    def test_target_off_is_dropped_and_keeps_vibrato_at_zero(self):
        r = routing(cc_map=self.cc_map(cc1={"target": "off"}))
        p, fs = player(preset_list(p0=r))
        self.assertEqual(fs.log, [])                         # (set up before: preset 1 was already selected)
        p.set_preset(0, force=True)
        self.assertIn(["cc", 0, 1, 0], fs.log)
        fs.log.clear()
        p.handle(sc.cc(0, 1, 90))
        self.assertEqual(fs.log, [])

    def test_pitch_bend_sets_range_and_bends(self):
        r = routing(cc_map=self.cc_map(cc1={"target": "pitch_bend", "bend": 5}))
        p, fs = player(preset_list(p0=r))
        p.set_preset(0, force=True)
        calls = [c for c in fs.log if c[0] == "cc" and c[2] in (101, 100, 6, 38)]
        # RPN 0 = pitch-bend range (5 semitones), then the "null" RPN so later CC6 messages do nothing else
        self.assertEqual(calls, [["cc", 0, 101, 0], ["cc", 0, 100, 0], ["cc", 0, 6, 5], ["cc", 0, 38, 0],
                                 ["cc", 0, 101, 127], ["cc", 0, 100, 127]])
        fs.log.clear()
        p.handle(sc.cc(0, 1, 64))
        p.handle(sc.cc(0, 1, 0))
        self.assertEqual(fs.log, [["pitch_bend", 0, 0], ["pitch_bend", 0, -8192]])

    def test_changing_a_target_resets_the_old_controller(self):
        p, fs = player(preset_list(p0=routing(cc_map=self.cc_map(cc1={"target": "filter"}, cc11={"target": "pitch_bend"}))))
        p.apply_presets(preset_list(p0=routing(cc_map=self.cc_map(cc1={"target": "reverb"}, cc11={"target": "expression"}))))
        fs.log.clear()
        p.apply_presets(preset_list(p0=routing(cc_map=self.cc_map(cc1={"target": "reverb"}, cc11={"target": "volume"}))))
        self.assertEqual(fs.log, [["cc", 1, 11, 127]])       # expression back to full
        fs.log.clear()
        p.apply_presets(preset_list(p0=routing(cc_map=self.cc_map(cc1={"target": "off"}))))
        self.assertIn(["cc", 0, 1, 0], fs.log)

    def test_other_ccs_pass_through_and_follow_the_melody_to_the_drum_channel(self):
        p, fs = player(preset_list(p0=routing(drums={"enabled": True, "kit_program": 0, "notes": [36]})))
        fs.log.clear()
        p.handle(sc.cc(0, 7, 90))
        p.handle(sc.cc(0, 1, 40))
        p.handle(sc.cc(1, 64, 127))
        self.assertEqual(fs.log, [["cc", 9, 7, 90], ["cc", 9, 1, 40], ["cc", 1, 64, 127]])


class Preview(unittest.TestCase):
    def run_preview(self, presets, n=0):
        p, fs = player(presets)
        clock = sc.Clock()
        from unittest import mock
        with mock.patch.object(ms.time, "monotonic", clock):
            p.start_preview(n, now=0.0)
            for i in range(80):
                clock.t += 0.1
                p.tick(i * 0.1)
        return p, fs

    def test_phrase_goes_through_the_scale_and_transpose(self):
        p, fs = self.run_preview(preset_list(p0=routing(scale={"root": 0, "intervals": [0, 2, 4, 7, 9]}, transpose=12)))
        ons = [c[2] for c in fs.log if c[0] == "noteon" and c[1] == 0]
        self.assertEqual(ons[:4], [72, 76, 79, 84])         # C E G C are all in C pentatonic; then +12
        self.assertEqual(fs.sounding & {(0, n) for n in ons}, set())    # all released at the end

    def test_drum_preview_plays_the_kit_on_channel_10(self):
        p, fs = self.run_preview(preset_list(p0=routing(scale=MAJOR, drums={"enabled": True, "kit_program": 25,
                                                                          "notes": list(pst.DEFAULT_DRUM_NOTES)})))
        self.assertIn(["program_select", 9, 1, 128, 25], fs.log)
        hits = [c[2] for c in fs.log if c[0] == "noteon" and c[1] == 9]
        self.assertEqual(hits[:7], list(pst.DEFAULT_DRUM_NOTES))
        self.assertTrue(any(c[0] == "noteon" and c[1] == 1 for c in fs.log))   # the drone pad stays on


class Activity(unittest.TestCase):
    def test_snapshot_keeps_the_last_20_notes_and_latest_ccs(self):
        p, fs = player(preset_list(p0=routing(scale=MAJOR)))
        for i in range(30):
            p.handle(on(0, 40 + i))
            p.handle(sc.note_off(0, 40 + i))
        p.handle(sc.cc(0, 1, 77))
        p.handle(sc.cc(1, 11, 5))
        snap = json.loads(json.dumps(p.snapshot()))
        notes = snap["midi"]["notes"]
        self.assertEqual(len(notes), 20)
        self.assertEqual((notes[-1]["note"], notes[-1]["out"], notes[-1]["vel"]), (69, 69, 100))
        self.assertEqual((notes[0]["note"], notes[0]["ch"]), (50, 1))      # the 20 most recent of 30
        self.assertEqual(snap["midi"]["cc"]["1"]["value"], 77)
        self.assertEqual(snap["midi"]["cc"]["11"]["target"], "expression")
        self.assertEqual(snap["engine"], "classic")
        self.assertTrue(p.changed)


class VersionOneFiles(unittest.TestCase):
    def v1_doc(self):
        d = pst.defaults()
        for q in d:
            del q["classic"]["routing"]
        return {"version": 1, "presets": d}

    def test_a_version_1_file_loads_with_the_old_behaviour(self):
        loaded = pst.validate(self.v1_doc())
        self.assertEqual(loaded, pst.defaults())
        self.assertEqual(loaded[0]["classic"]["routing"]["cc_map"]["cc1"]["target"], "vibrato")
        self.assertEqual(loaded[1]["classic"]["routing"]["cc_map"]["cc1"]["target"], "off")
        self.assertEqual(loaded[1]["classic"]["routing"]["velocity"], {"min": 60, "max": 127, "curve": "linear"})

    def test_a_version_1_file_gives_exactly_the_fluidsynth_calls_of_before(self):
        with open(os.path.join(HERE, "golden_v1_calls.json")) as f:
            golden = json.load(f)
        loaded = pst.validate(self.v1_doc())
        self.assertEqual(sc.run(ms, loaded, 7), golden["bowls"])
        self.assertEqual(sc.run(ms, loaded, None), golden["no_bowls"])
        self.assertEqual(sc.run(ms, pst.defaults(), 7), golden["bowls"])     # and so do the version 2 defaults

    def test_v1_with_the_melody_font_changed_follows_the_font(self):
        d = self.v1_doc()
        d["presets"][0]["classic"]["melody"] = {"font": "bowls", "bank": 0, "program": 0}
        r = pst.validate(d)[0]["classic"]["routing"]
        self.assertEqual((r["cc_map"]["cc1"]["target"], r["velocity"]["min"]), ("off", 60))

    def test_routing_in_a_version_1_file_is_refused(self):
        d = {"version": 1, "presets": pst.defaults()}
        with self.assertRaises(pst.PresetError) as cm:
            pst.validate(d)
        self.assertIn('needs "version": 2', cm.exception.errors[0])

    def test_shipped_presets_json_is_version_2_defaults(self):
        with open(os.path.join(PI, "presets.json")) as f:
            self.assertEqual(json.load(f)["version"], 2)


class RoutingValidation(unittest.TestCase):
    def errors(self, mutate):
        d = {"version": 2, "presets": pst.defaults()}
        mutate(d["presets"][2]["classic"]["routing"])
        with self.assertRaises(pst.PresetError) as cm:
            pst.validate(d)
        return "\n".join(cm.exception.errors)

    def test_messages(self):
        cases = [
            (lambda r: r.update(scale={"root": 12, "intervals": [0]}), "scale.root"),
            (lambda r: r.update(scale={"root": 0, "intervals": []}), "scale.intervals"),
            (lambda r: r.update(scale={"root": 0, "intervals": [0, 0, 2]}), "scale.intervals"),
            (lambda r: r.update(scale={"root": 0, "intervals": [0, 12]}), "scale.intervals"),
            (lambda r: r.update(transpose=25), "transpose: must be a whole number of semitones -24 to 24"),
            (lambda r: r.update(transpose=1.5), "transpose"),
            (lambda r: r.update(melody_octave_range={"low": 80, "high": 60}), "low must not be above high"),
            (lambda r: r.update(melody_octave_range={"low": -1, "high": 60}), "melody_octave_range"),
            (lambda r: r["velocity"].update(curve="loud"), "velocity.curve"),
            (lambda r: r["velocity"].update(min=100, max=50), "velocity: min must not be above max"),
            (lambda r: r["cc_map"]["cc1"].update(target="tremolo"), "cc_map.cc1.target: must be one of"),
            (lambda r: r["cc_map"]["cc1"].update(min=-1), "cc_map.cc1: min and max"),
            (lambda r: r["cc_map"]["cc11"].update(invert="no"), "cc_map.cc11.invert"),
            (lambda r: r["cc_map"]["cc11"].update(bend=13), "cc_map.cc11.bend"),
            (lambda r: r["cc_map"].update(cc2={}), "unknown key 'cc2'"),
            (lambda r: r["drums"].update(notes=[]), "drums.notes"),
            (lambda r: r["drums"].update(notes=[36] * 13), "drums.notes"),
            (lambda r: r["drums"].update(notes=[36, 200]), "drums.notes"),
            (lambda r: r["drums"].update(enabled=1), "drums.enabled"),
            (lambda r: r["drums"].update(kit_program=128), "drums.kit_program"),
            (lambda r: r.update(bonus=1), "unknown key 'bonus'"),
        ]
        for mutate, want in cases:
            e = self.errors(mutate)
            self.assertIn(want, e, want)
            self.assertIn("preset 3.classic.routing", e)

    def test_partial_routing_is_filled_with_defaults(self):
        d = {"version": 2, "presets": pst.defaults()}
        d["presets"][0]["classic"]["routing"] = {"transpose": 5, "drums": {"enabled": True}}
        r = pst.validate(d)[0]["classic"]["routing"]
        self.assertEqual(r["transpose"], 5)
        self.assertTrue(r["drums"]["enabled"])
        self.assertEqual(r["drums"]["notes"], pst.DEFAULT_DRUM_NOTES)
        self.assertEqual(r["cc_map"]["cc11"]["target"], "expression")

    def test_scale_intervals_are_sorted_and_round_trip(self):
        d = {"version": 2, "presets": pst.defaults()}
        d["presets"][4]["classic"]["routing"]["scale"] = {"root": 9, "intervals": [10, 0, 3, 7, 5]}
        d["presets"][4]["classic"]["routing"]["cc_map"]["cc1"] = {"target": "pitch_bend", "bend": 7}
        out = pst.validate(d)
        self.assertEqual(out[4]["classic"]["routing"]["scale"]["intervals"], [0, 3, 5, 7, 10])
        self.assertEqual(pst.parse(pst.dumps(out)), out)
        self.assertEqual(json.loads(pst.dumps(out))["version"], 2)

    def test_drum_names_cover_the_default_notes(self):
        for n in pst.DEFAULT_DRUM_NOTES:
            self.assertIn(n, pst.DRUM_NAMES)
        self.assertEqual([pst.DRUM_NAMES[n] for n in (36, 38, 42, 51, 49)],
                         ["Bass Drum 1", "Acoustic Snare", "Closed Hi-Hat", "Ride Cymbal 1", "Crash Cymbal 1"])


if __name__ == "__main__":
    unittest.main()
