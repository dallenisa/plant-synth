"""Unit tests for presets.py (validation, loading, sf2 names, watcher, control port).
Run from the pi/ folder:  python -m unittest discover -s tests -v"""
import copy
import json
import os
import struct
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PI = os.path.dirname(HERE)
sys.path.insert(0, PI)

import presets as pst  # noqa: E402


def doc(mutate=None):
    p = pst.defaults()
    if mutate:
        mutate(p)
    return {"version": 2, "presets": p}


class Validation(unittest.TestCase):
    def errors(self, mutate=None, data=None):
        with self.assertRaises(pst.PresetError) as cm:
            pst.validate(data if data is not None else doc(mutate))
        return "\n".join(cm.exception.errors)

    def test_defaults_are_valid_and_unchanged_by_validation(self):
        self.assertEqual(pst.validate(doc()), pst.defaults())

    def test_shipped_presets_json_is_the_defaults(self):
        presets, problem = pst.load(os.path.join(PI, "presets.json"))
        self.assertIsNone(problem)
        self.assertEqual(presets, pst.defaults())

    def test_defaults_match_the_old_built_in_tables(self):
        # bowl_resonator.py PRESETS before presets.json: material, pitch class, companions, binaural
        old = [("metal", None, [7, 12], False), ("crystal", 0, [7, 12], False), ("metal", 0, [7, 9], False),
               ("crystal", 1, [7, 14], False), ("metal", 0, [5, 10], False), ("crystal", 0, [4, 7], True)]
        got = [(p["bowl"]["material"], p["bowl"]["pitch_class"], p["bowl"]["companions"], p["bowl"]["binaural"])
               for p in pst.defaults()]
        self.assertEqual(got, old)
        # mushroom_synth.py: preset 1 = GM 11 / 89, then bowls.sf2 programs
        mel = [(p["classic"]["melody"]["font"], p["classic"]["melody"]["program"]) for p in pst.defaults()]
        dr = [(p["classic"]["drone"]["font"], p["classic"]["drone"]["program"]) for p in pst.defaults()]
        self.assertEqual(mel, [("gm", 11), ("bowls", 0), ("bowls", 1), ("bowls", 0), ("bowls", 1), ("bowls", 0)])
        self.assertEqual(dr, [("gm", 89), ("bowls", 2), ("bowls", 3), ("bowls", 2), ("bowls", 3), ("bowls", 4)])

    def test_drone_may_be_null_melody_may_not(self):
        d = doc(lambda p: p[2]["classic"].__setitem__("drone", None))
        self.assertIsNone(pst.validate(d)[2]["classic"]["drone"])
        self.assertIn("preset 3.classic.melody: can't be null",
                      self.errors(lambda p: p[2]["classic"].__setitem__("melody", None)))

    def test_drum_kit_is_allowed_for_gm(self):
        d = doc(lambda p: p[0]["classic"]["melody"].update(bank=128, program=0))
        self.assertEqual(pst.validate(d)[0]["classic"]["melody"]["bank"], 128)

    def test_clear_messages(self):
        cases = [
            (lambda p: p[0]["bowl"].update(material="steel"), 'preset 1.bowl.material: must be "metal", "crystal", "glass", "bronze" or "wood"'),
            (lambda p: p[1]["bowl"].update(pitch_class=12), "preset 2.bowl.pitch_class"),
            (lambda p: p[1]["bowl"].update(pitch_class=True), "preset 2.bowl.pitch_class"),
            (lambda p: p[3]["bowl"].update(companions=[1, 2, 3, 4]), "preset 4.bowl.companions: must be a list of at most 3"),
            (lambda p: p[3]["bowl"].update(companions=[7, 25]), "preset 4.bowl.companions[2]"),
            (lambda p: p[3]["bowl"].update(companions=[-1]), "preset 4.bowl.companions[1]"),
            (lambda p: p[3]["bowl"].update(companions=[7.5]), "preset 4.bowl.companions[1]"),
            (lambda p: p[4]["bowl"].update(binaural="yes"), "preset 5.bowl.binaural: must be true or false"),
            (lambda p: p[5].update(colour="red"), "preset 6.colour"),
            (lambda p: p[5].update(name="  "), "preset 6.name"),
            (lambda p: p[0]["classic"]["melody"].update(font="sf3"), 'preset 1.classic.melody.font: must be "gm" or "bowls"'),
            (lambda p: p[0]["classic"]["melody"].update(program=128), "preset 1.classic.melody.program"),
            (lambda p: p[0]["classic"]["drone"].update(bank=5), "preset 1.classic.drone.bank: General MIDI has bank 0"),
            (lambda p: p[0].update(bonus=1), "preset 1: unknown key 'bonus'"),
            (lambda p: p[0].pop("bowl"), "preset 1: missing 'bowl'"),
            (lambda p: p[0]["bowl"].pop("binaural"), "preset 1.bowl: missing 'binaural'"),
        ]
        for mutate, want in cases:
            self.assertIn(want, self.errors(mutate), want)

    def test_all_problems_are_reported_together(self):
        def bad(p):
            p[0]["bowl"]["material"] = "x"
            p[2]["colour"] = "x"
        e = self.errors(bad)
        self.assertIn("preset 1.bowl.material", e)
        self.assertIn("preset 3.colour", e)

    def test_structure(self):
        self.assertIn("exactly 6", self.errors(data={"presets": pst.defaults()[:5]}))
        self.assertIn("exactly 6", self.errors(data={"presets": "x"}))
        self.assertIn("JSON object", self.errors(data=[1]))
        self.assertIn("version", self.errors(data={"version": 3, "presets": pst.defaults()}))
        self.assertIn("unknown top-level key", self.errors(data={"presets": pst.defaults(), "x": 1}))

    def test_name_is_trimmed_and_colour_lowercased(self):
        def m(p):
            p[0]["name"] = "  Calm  "
            p[0]["colour"] = "#ABCDEF"
        out = pst.validate(doc(m))
        self.assertEqual((out[0]["name"], out[0]["colour"]), ("Calm", "#abcdef"))

    def test_input_is_not_modified(self):
        d = doc()
        before = copy.deepcopy(d)
        pst.validate(d)
        self.assertEqual(d, before)


class Loading(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "presets.json")

    def test_missing_falls_back_with_a_reason(self):
        presets, problem = pst.load(self.path)
        self.assertEqual(presets, pst.defaults())
        self.assertIn("not found", problem)

    def test_bad_json_and_bad_content(self):
        for text, want in (("{oops", "not valid JSON"), ('{"presets": []}', "exactly 6"), ("", "not valid JSON")):
            with open(self.path, "w") as f:
                f.write(text)
            presets, problem = pst.load(self.path)
            self.assertEqual(presets, pst.defaults())
            self.assertIn("presets.json is invalid", problem)
            self.assertIn(want, problem)

    def test_round_trip_and_atomic_write(self):
        p = pst.defaults()
        p[1]["name"] = "Mine"
        p[1]["bowl"]["companions"] = [3, 7, 10]
        pst.atomic_write(self.path, pst.dumps(p))
        got, problem = pst.load(self.path)
        self.assertIsNone(problem)
        self.assertEqual(got, p)
        self.assertEqual([f for f in os.listdir(self.dir) if f.startswith(".tmp")], [])

    def test_long_error_lists_are_shortened(self):
        p = pst.defaults()
        for q in p:
            q["colour"] = "x"
        with open(self.path, "w") as f:
            json.dump({"presets": p}, f)
        self.assertIn("and 2 more", pst.load(self.path)[1])


def build_sf2(path, presets):
    """A minimal SoundFont: RIFF sfbk with an INFO list, a (fake) sdta list and a pdta list with phdr."""
    def chunk(cid, data):
        return cid + struct.pack("<I", len(data)) + data + (b"\0" if len(data) & 1 else b"")

    def lst(kind, *chunks):
        body = kind + b"".join(chunks)
        return chunk(b"LIST", body)
    phdr = b"".join(struct.pack("<20sHHHIII", n.encode("latin-1").ljust(20, b"\0"), prog, bank, 0, 0, 0, 0)
                    for n, bank, prog in presets)
    phdr += struct.pack("<20sHHHIII", b"EOP".ljust(20, b"\0"), 0, 0, 0, 0, 0, 0)
    body = b"sfbk" + lst(b"INFO", chunk(b"ifil", b"\x02\x00\x01\x00")) + lst(b"sdta", chunk(b"smpl", b"\0" * 64)) \
        + lst(b"pdta", chunk(b"phdr", phdr), chunk(b"pbag", b"\0" * 4))
    with open(path, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", len(body)) + body)


class Sf2Names(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def test_reads_names_banks_and_programs(self):
        path = os.path.join(self.dir, "t.sf2")
        build_sf2(path, [("Crystal Bowl", 0, 0), ("Tibetan Bowl", 0, 1), ("Odd Name", 3, 17)])
        self.assertEqual(pst.read_sf2_programs(path), [
            {"bank": 0, "program": 0, "name": "Crystal Bowl"},
            {"bank": 0, "program": 1, "name": "Tibetan Bowl"},
            {"bank": 3, "program": 17, "name": "Odd Name"}])

    def test_rejects_garbage_and_truncation(self):
        path = os.path.join(self.dir, "bad.sf2")
        with open(path, "wb") as f:
            f.write(b"this is not a soundfont at all")
        with self.assertRaises(pst.Sf2Error):
            pst.read_sf2_programs(path)
        good = os.path.join(self.dir, "good.sf2")
        build_sf2(good, [("A", 0, 0)])
        with open(good, "rb") as f:
            data = f.read()
        with open(path, "wb") as f:
            f.write(data[:len(data) - 60])
        with self.assertRaises(pst.Sf2Error):
            pst.read_sf2_programs(path)
        with self.assertRaises(pst.Sf2Error):
            pst.read_sf2_programs(os.path.join(self.dir, "missing.sf2"))

    def test_reads_the_bowls_soundfont_that_make_bowls_writes(self):
        try:
            import make_bowls
        except ImportError:
            self.skipTest("numpy not available")
        path = os.path.join(self.dir, "bowls.sf2")
        make_bowls.main(path)
        progs = pst.read_sf2_programs(path)
        self.assertEqual([(p["bank"], p["program"]) for p in progs], [(0, 0), (0, 1), (0, 2), (0, 3), (0, 4)])
        self.assertTrue(all(p["name"] for p in progs))
        print("  bowls.sf2 programs:", [p["name"] for p in progs])


class Instruments(unittest.TestCase):
    def test_gm_names(self):
        self.assertEqual(len(pst.GM_NAMES), 128)
        self.assertEqual(pst.GM_NAMES[0], "Acoustic Grand Piano")
        self.assertEqual(pst.GM_NAMES[11], "Vibraphone")
        self.assertEqual(pst.GM_NAMES[89], "Pad 2 (warm)")
        self.assertEqual(pst.GM_NAMES[127], "Gunshot")
        self.assertEqual([s for _, s in pst.GM_FAMILIES], list(range(0, 128, 8)))


class Watching(unittest.TestCase):
    def test_detects_change_create_and_delete(self):
        d = tempfile.mkdtemp()
        a = os.path.join(d, "a.txt")
        w = pst.Watcher([a], every=0)
        self.assertEqual(w.poll(), [])
        with open(a, "w") as f:
            f.write("1")
        self.assertEqual(w.poll(), [a])
        self.assertEqual(w.poll(), [])
        pst.atomic_write(a, "22")
        self.assertEqual(w.poll(), [a])
        os.unlink(a)
        self.assertEqual(w.poll(), [a])

    def test_rate_limited_unless_forced(self):
        d = tempfile.mkdtemp()
        a = os.path.join(d, "a.txt")
        w = pst.Watcher([a], every=60)
        w.poll()
        with open(a, "w") as f:
            f.write("1")
        self.assertEqual(w.poll(), [])
        self.assertEqual(w.poll(force=True), [a])


class ControlPortTests(unittest.TestCase):
    def serve(self, port_obj, stop, engine_preview):
        while not stop.is_set():
            for msg, addr in port_obj.poll():
                port_obj.reply(addr, pst.handle_command(msg, engine_preview, lambda: None))
            time.sleep(0.01)

    def test_round_trip_and_validation(self):
        port = pst.ControlPort(0)
        number = port.sock.getsockname()[1]
        stop, seen = threading.Event(), []
        t = threading.Thread(target=self.serve, args=(port, stop, lambda i: seen.append(i) or "ok"))
        t.start()
        try:
            r = pst.send_command({"cmd": "preview", "preset": 3}, number)
            self.assertTrue(r["ok"])
            self.assertEqual((seen, r["preset"], r["seconds"]), ([2], 3, 20.0))
            for bad in ({"cmd": "preview", "preset": 7}, {"cmd": "preview", "preset": "1"}, {"cmd": "explode"}, {}):
                self.assertFalse(pst.send_command(bad, number)["ok"])
            self.assertEqual(seen, [2])
        finally:
            stop.set()
            t.join()
            port.close()

    def test_nobody_listening_times_out(self):
        s = pst.ControlPort(0)                     # grab a free port, then close it
        number = s.sock.getsockname()[1]
        s.close()
        with self.assertRaises(TimeoutError):
            pst.send_command({"cmd": "preview", "preset": 1}, number, timeout=0.3)

    def test_listens_on_localhost_only(self):
        port = pst.ControlPort(0)
        try:
            self.assertEqual(port.sock.getsockname()[0], "127.0.0.1")
        finally:
            port.close()


if __name__ == "__main__":
    unittest.main()
