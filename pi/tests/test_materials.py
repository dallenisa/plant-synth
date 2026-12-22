"""Tests for the five bowl materials: they build, render finite audio at similar loudness, and
presets accept exactly those names. Run from the pi/ folder:  python -m unittest discover -s tests -v"""
import copy
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PI = os.path.dirname(HERE)
sys.path.insert(0, PI)

import numpy as np  # noqa: E402

import bowl_resonator as br  # noqa: E402
import presets as pst  # noqa: E402

ALL = ("metal", "crystal", "glass", "bronze", "wood")
CTRL = {"excitation": 0.5, "brightness": 0.4, "cents": 0.0, "shimmer": 1.0, "fifth": 0.0}


def scenario(material, seed, rub=True, strike=True, seconds=14, vel=0.6, times=(1, 4, 7, 10)):
    """Rubbing at a steady touch plus a strike every 3 s at the same velocity."""
    bank = br.BowlBank(br.SR, 261.63, 6.0, 0.0, material, (7, 12), False, seed)
    c = dict(CTRL, excitation=CTRL["excitation"] if rub else 0.0)
    if rub:
        bank.precharge(c)
    hits = {int(t * br.SR / br.BLOCK) for t in times} if strike else set()
    out = []
    for i in range(int(seconds * br.SR / br.BLOCK)):
        if i in hits:
            bank.strike(0, vel, 0.4)
        out.append(bank.render(br.BLOCK, c))
    return np.concatenate(out, axis=1)


def rms(material, seeds=range(1, 9), **kw):
    return float(np.sqrt(np.mean([np.mean(scenario(material, s, **kw) ** 2) for s in seeds])))


class Materials(unittest.TestCase):
    def test_the_five_names(self):
        self.assertEqual(tuple(br.MATERIALS), ALL)
        self.assertEqual(tuple(pst.MATERIALS), ALL)

    def test_tables_are_complete_and_small(self):
        for m, d in br.MATERIALS.items():
            n = len(d["modes"])
            self.assertLessEqual(n, 4, m)
            for key in ("rub", "strike", "split", "twin"):
                self.assertEqual(len(d[key]), n, (m, key))
            self.assertGreater(d["t60"], 0)
            self.assertGreater(d["gain"], 0)

    def test_each_builds_with_companions_and_binaural(self):
        for m in ALL:
            for comp, bi in (((), False), ((7, 12), False), ((4, 7, 12), True)):
                bank = br.BowlBank(br.SR, 261.63, 6.0, 0.4, m, comp, bi)
                self.assertEqual(bank.n_bowls, 1 + len(comp), m)
                self.assertLessEqual(len(bank.f0), 2 * (4 + 3 * 3) + 3, m)       # 2 twins per mode + 3 wood knocks
                self.assertTrue(np.isfinite(bank.f0).all() and (bank.f0 > 0).all(), m)

    def test_each_renders_finite_non_silent_audio(self):
        for m in ALL:
            a = scenario(m, 11)
            self.assertTrue(np.isfinite(a).all(), m)
            self.assertGreater(np.abs(a).max(), 0.01, m)
            self.assertLess(np.abs(a).max(), 0.5, m)                       # nowhere near clipping
            self.assertGreater(rms(m, seeds=[3], strike=False) + rms(m, seeds=[3], rub=False), 0.001, m)

    def test_wood_is_mostly_struck_and_the_others_can_be_rubbed(self):
        self.assertGreater(rms("wood", rub=False), 3 * rms("wood", strike=False))
        for m in ("metal", "crystal", "glass", "bronze"):
            self.assertGreater(rms(m, strike=False), 0.005, m)

    def test_similar_loudness(self):
        levels = {m: rms(m) for m in ALL}
        mean = float(np.mean(list(levels.values())))
        for m, v in levels.items():
            self.assertLess(abs(v / mean - 1), 0.15, (m, levels))

    def test_ring_lengths(self):
        """glass and bronze ring longer than the metal bowl, wood much shorter: how much of the
        level 0.5-1.5 s after a strike is left 3-4 s after it."""
        def left(m):
            early = late = 0.0
            for seed in range(1, 9):                                     # beating makes one seed noisy
                a = scenario(m, seed, rub=False, seconds=7, times=(1,))
                t0 = int(1 * br.SR / br.BLOCK) * br.BLOCK                # the strike is at block 1 s
                early += np.mean(a[:, t0 + int(0.5 * br.SR):t0 + int(1.5 * br.SR)] ** 2)
                late += np.mean(a[:, t0 + int(3 * br.SR):t0 + int(4 * br.SR)] ** 2)
            return float(late / early)
        self.assertGreater(left("glass"), left("metal"))
        self.assertGreater(left("bronze"), left("metal"))
        self.assertLess(left("wood"), 0.5 * left("metal"))

    def test_decay_times_of_the_main_mode(self):
        def t60(m):
            bank = br.BowlBank(br.SR, 261.63, 6.0, 0.0, m, ())
            return float(bank.t60[(bank.bowl == 0) & (bank.mode == 0)].max())
        self.assertGreater(t60("glass"), t60("metal"))
        self.assertGreater(t60("bronze"), t60("metal"))
        self.assertGreater(t60("crystal"), t60("metal"))
        self.assertLess(t60("wood"), 0.5 * t60("metal"))

    def test_materials_are_distinct(self):
        spectra = []
        for m in ALL:
            a = scenario(m, 11, rub=False, seconds=4)[0]
            sp = np.abs(np.fft.rfft(a))
            spectra.append(sp / sp.sum())
        for i in range(len(ALL)):
            for j in range(i + 1, len(ALL)):
                self.assertGreater(np.abs(spectra[i] - spectra[j]).sum(), 0.2, (ALL[i], ALL[j]))


class EngineWithEachMaterial(unittest.TestCase):
    def test_engine_and_preview(self):
        for m in ALL:
            p = pst.defaults()
            p[4]["bowl"]["material"] = m
            eng = br.Engine(dict(br.DEFAULTS), preset=0, presets=p)
            for _ in range(int(7 * br.SR / br.BLOCK)):
                eng.step(eng.t, [])
            eng.start_preview(4, now=0.0)                                 # preview of preset 5 (that material)
            self.assertEqual(eng.preset, 4)
            out = np.concatenate([eng.step(eng.t, []) for _ in range(int(3 * br.SR / br.BLOCK))], axis=1)
            self.assertTrue(np.isfinite(out).all(), m)
            self.assertGreater(np.abs(out).max(), 0.001, m)


def doc(mutate=None):
    d = pst.document(pst.defaults())
    if mutate:
        mutate(d["presets"])
    return d


class PresetValidation(unittest.TestCase):
    def test_each_material_validates_and_round_trips(self):
        for m in ALL:
            d = doc(lambda p, m=m: p[0]["bowl"].update(material=m))
            out = pst.validate(copy.deepcopy(d))
            self.assertEqual(out[0]["bowl"]["material"], m)
            self.assertEqual(pst.validate(json.loads(pst.dumps(out)))[0]["bowl"]["material"], m)

    def test_unknown_material_is_still_rejected_and_the_message_lists_all_five(self):
        for bad in ("steel", "Glass", "", None, 3):
            with self.assertRaises(pst.PresetError) as cm:
                pst.validate(doc(lambda p, bad=bad: p[2]["bowl"].update(material=bad)))
            msg = "; ".join(cm.exception.errors)
            self.assertIn("preset 3.bowl.material", msg)
            for m in ALL:
                self.assertIn('"%s"' % m, msg)

    def test_existing_files_are_still_valid(self):
        with open(os.path.join(PI, "presets.json"), encoding="utf-8") as f:
            pst.validate(json.load(f))
        v1 = doc()
        v1["version"] = 1
        for p in v1["presets"]:
            p["classic"].pop("routing", None)
        out = pst.validate(v1)
        self.assertEqual([p["bowl"]["material"] for p in out], [p["bowl"]["material"] for p in pst.defaults()])


class Files(unittest.TestCase):
    def test_new_files_have_unix_line_endings(self):
        with open(os.path.abspath(__file__), "rb") as f:
            self.assertNotIn(b"\r", f.read())


if __name__ == "__main__":
    unittest.main()
