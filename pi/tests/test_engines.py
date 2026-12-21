"""Tests for the live-reload / preview logic of both engines (no audio hardware needed).
Run from the pi/ folder:  python -m unittest discover -s tests -v"""
import copy
import os
import sys
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PI = os.path.dirname(HERE)
sys.path.insert(0, PI)

import numpy as np  # noqa: E402

import bowl_resonator as br  # noqa: E402
import presets as pst  # noqa: E402


def run(eng, seconds):
    n = int(seconds * br.SR / br.BLOCK)
    out = []
    for _ in range(n):
        out.append(eng.step(eng.t, []))
    return np.concatenate(out, axis=1) if out else np.zeros((2, 0))


class BowlEngineReload(unittest.TestCase):
    def engine(self, preset=0, **settings):
        s = dict(br.DEFAULTS, **settings)
        eng = br.Engine(s, preset=preset, presets=pst.defaults())
        run(eng, 7)                                   # past the first 6 s, when changes crossfade
        return eng

    def test_scaling_settings_do_not_rebuild(self):
        eng = self.engine()
        bank = eng.bank
        new = dict(eng.s, volume=6.0, reverb=0.5, brightness=0.8, hum=0.2, sensitivity=2.0,
                   strike_density=0.7, pitch_drift=10.0, wood=0.9, smoothing=4.0)
        eng.apply_settings(new)
        self.assertIs(eng.bank, bank)
        self.assertEqual(eng.fading, [])
        self.assertAlmostEqual(eng.gain, 10 ** (6 / 20))
        self.assertEqual(eng.mix, 0.5)
        self.assertEqual(eng.bank.wood_level, 0.9)
        self.assertEqual((eng.tracker.sens, eng.tracker.hum, eng.tracker.smooth), (2.0, 0.2, 4.0))
        run(eng, 1)                                   # still renders

    def test_tracker_state_survives_configure(self):
        eng = self.engine()
        tr = eng.tracker
        for i in range(100):
            tr.push(eng.t + i * 0.04, 0.33)
        base, n = tr.base, tr.n_data
        eng.apply_settings(dict(eng.s, sensitivity=2.5))
        self.assertEqual((tr.base, tr.n_data, tr.connected), (base, n, True))

    def test_root_or_resonance_rebuild_with_crossfade(self):
        for key, val in (("root", 55.0), ("resonance", 30.0)):
            eng = self.engine()
            old = eng.bank
            eng.apply_settings(dict(eng.s, **{key: val}))
            self.assertIsNot(eng.bank, old, key)
            self.assertEqual(len(eng.fading), 1, key)
            self.assertIs(eng.fading[0][0], old)
            run(eng, 5)
            self.assertEqual(eng.fading, [], key)     # faded out

    def test_editing_the_current_preset_rebuilds_other_presets_do_not(self):
        eng = self.engine(preset=0)
        bank = eng.bank
        new = pst.defaults()
        new[3]["bowl"]["material"] = "metal"          # preset 4 is not playing
        new[0]["name"] = "Renamed"
        new[0]["colour"] = "#000000"
        eng.apply_presets(new)
        self.assertIs(eng.bank, bank)
        new = copy.deepcopy(new)
        new[0]["bowl"]["companions"] = [3, 10]
        eng.apply_presets(new)
        self.assertIsNot(eng.bank, bank)
        self.assertEqual(len(eng.fading), 1)

    def test_pitch_class_follows_root_or_fixed_note(self):
        eng = self.engine(root=50.0)
        self.assertEqual(eng.root_note(None), 50.0)
        self.assertEqual(eng.root_note(0), 48)        # C nearest D3
        p = pst.defaults()
        p[0]["bowl"]["pitch_class"] = 9
        eng.apply_presets(p)
        self.assertAlmostEqual(eng.root_hz, 440.0 * 2 ** ((45 - 69) / 12))   # A2: the A nearest the root

    def test_zero_to_three_companions_play(self):
        for comp in ([], [7], [7, 12], [3, 7, 10]):
            p = pst.defaults()
            p[0]["bowl"]["companions"] = comp
            eng = br.Engine(dict(br.DEFAULTS), preset=0, presets=p)
            for b in range(4):                         # strikes on a bowl that doesn't exist wrap around
                eng.bank.strike(b, 0.8, 0.5)
            out = run(eng, 2)
            self.assertTrue(np.isfinite(out).all(), comp)
            self.assertGreater(np.abs(out).max(), 0.001, comp)
            self.assertEqual(eng.bank.n_bowls, 1 + len(comp))

    def test_binaural_and_crystal(self):
        p = pst.defaults()
        p[0]["bowl"].update(material="crystal", binaural=True)
        eng = br.Engine(dict(br.DEFAULTS), preset=0, presets=p)
        out = run(eng, 2)
        self.assertTrue(np.isfinite(out).all())


class Preview(unittest.TestCase):
    def setUp(self):
        self.eng = br.Engine(dict(br.DEFAULTS), preset=0, presets=pst.defaults())
        run(self.eng, 7)

    def test_preview_switches_ignores_board_resend_then_returns(self):
        e = self.eng
        e.board_select(1)                              # the board is on preset 2
        self.assertEqual(e.preset, 1)
        e.start_preview(4, now=100.0)
        self.assertEqual(e.preset, 4)
        for t in (101, 105, 110, 115):                 # the board re-sends preset 2 every 5 s
            e.board_select(1)
            e.tick(t)
            self.assertEqual(e.preset, 4)
        e.tick(119.9)
        self.assertEqual(e.preset, 4)
        e.tick(120.0)                                  # 20 s are up
        self.assertEqual(e.preset, 1)
        self.assertIsNone(e.preview_until)

    def test_a_real_button_press_ends_the_preview(self):
        e = self.eng
        e.board_select(1)
        e.start_preview(4, now=0.0)
        e.board_select(2)                              # different number: a press
        self.assertEqual(e.preset, 2)
        e.tick(25.0)
        self.assertEqual(e.preset, 2)

    def test_preview_strikes_the_new_bowl(self):
        e = self.eng
        e.start_preview(2, now=0.0)
        self.assertEqual(len(e.queue), 1)
        run(e, 2)
        self.assertEqual(e.queue, [])


class FakeSynth:
    def __init__(self):
        self.log = []

    def __getattr__(self, name):
        def call(*a):
            self.log.append((name,) + a)
        return call


def load_mushroom():
    for name in ("mido", "fluidsynth"):
        sys.modules.setdefault(name, types.ModuleType(name))
    import mushroom_synth
    return mushroom_synth


class ClassicPlayer(unittest.TestCase):
    def setUp(self):
        self.ms = load_mushroom()
        self.fs = FakeSynth()

    def player(self, bowls=7, presets=None):
        p = self.ms.Player(self.fs, 1, bowls, presets or pst.defaults())
        p.set_preset(0)
        return p

    def selects(self):
        return [c[1:] for c in self.fs.log if c[0] == "program_select"]

    def test_default_programs_match_the_old_hard_coded_ones(self):
        expected = {0: [(0, 1, 0, 11), (1, 1, 0, 89)],
                    1: [(0, 7, 0, 0), (1, 7, 0, 2)], 2: [(0, 7, 0, 1), (1, 7, 0, 3)],
                    3: [(0, 7, 0, 0), (1, 7, 0, 2)], 4: [(0, 7, 0, 1), (1, 7, 0, 3)], 5: [(0, 7, 0, 0), (1, 7, 0, 4)]}
        for n, want in expected.items():
            self.fs.log.clear()
            p = self.player()
            p.preset = None
            self.fs.log.clear()
            p.set_preset(n)
            self.assertEqual(self.selects(), want, n)

    def test_bowls_missing_uses_gm_stand_ins(self):
        p = self.player(bowls=None)
        self.fs.log.clear()
        p.set_preset(5)
        self.assertEqual(self.selects(), [(0, 1, 0, 98), (1, 1, 0, 94)])

    def test_instrument_edit_reselects_live_other_edits_do_not(self):
        p = self.player()
        self.fs.log.clear()
        new = pst.defaults()
        new[0]["name"] = "Calm"
        new[3]["classic"]["melody"] = {"font": "gm", "bank": 0, "program": 46}   # preset 4: not playing
        p.apply_presets(new)
        self.assertEqual(self.selects(), [])
        new = copy.deepcopy(new)
        new[0]["classic"]["melody"] = {"font": "gm", "bank": 128, "program": 0}   # drum kit
        p.apply_presets(new)
        self.assertEqual(self.selects(), [(0, 1, 128, 0), (1, 1, 0, 89)])

    def test_no_drone_silences_the_drone_channel(self):
        new = pst.defaults()
        new[0]["classic"]["drone"] = None
        p = self.player(presets=new)
        self.fs.log.clear()
        msg = types.SimpleNamespace(type="note_on", channel=self.ms.DRONE, note=40, velocity=90)
        p.handle(msg)
        self.assertEqual([c for c in self.fs.log if c[0] == "noteon"], [])
        msg = types.SimpleNamespace(type="note_on", channel=self.ms.MELODY, note=60, velocity=90)
        p.handle(msg)
        self.assertEqual([c[0] for c in self.fs.log], ["noteon"])

    def test_bowl_melody_keeps_the_velocity_floor_and_no_vibrato(self):
        p = self.player()
        p.set_preset(1)
        self.assertTrue(p.bowl_sounds)
        self.fs.log.clear()
        p.handle(types.SimpleNamespace(type="note_on", channel=self.ms.MELODY, note=60, velocity=1))
        p.handle(types.SimpleNamespace(type="control_change", channel=self.ms.MELODY, control=1, value=50))
        self.assertEqual(self.fs.log, [("noteon", 0, 60, 60)])
        p.set_preset(0)
        self.assertFalse(p.bowl_sounds)

    def test_preview_plays_a_phrase_and_ignores_the_board_resend(self):
        p = self.player()
        p.board_select(1)
        self.fs.log.clear()
        p.start_preview(3, now=10.0)
        self.assertEqual(p.preset, 3)
        self.assertEqual(len(p.timeline), 4 + 4 + 2)
        p.timeline = [(0, a) for _, a in p.timeline]   # make everything due
        p.tick(11.0)
        ons = [c for c in self.fs.log if c[0] == "noteon"]
        self.assertEqual(len(ons), 5)                  # 4 melody notes + the drone
        p.board_select(1)
        self.assertEqual(p.preset, 3)
        p.tick(30.0)
        self.assertEqual(p.preset, 1)


if __name__ == "__main__":
    unittest.main()
