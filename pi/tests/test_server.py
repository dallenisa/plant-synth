"""API tests for control_server.py (Flask test client, --dry-run behaviour, mocked systemctl).
Run from the pi/ folder:  python -m unittest discover -s tests -v"""
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
PI = os.path.dirname(HERE)
sys.path.insert(0, PI)
sys.path.insert(0, HERE)

import control_server as cs  # noqa: E402
import presets as pst  # noqa: E402
from test_presets import build_sf2  # noqa: E402


class Base(unittest.TestCase):
    dry = True

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        shutil.copy(os.path.join(PI, "bowl_settings.txt"), self.dir)
        self.app = cs.create_app(os.path.join(self.dir, "bowl_settings.txt"), os.path.join(self.dir, "status.json"),
                                 dry_run=self.dry, control_port=1)
        self.c = self.app.test_client()

    def post(self, url, body=None):
        return self.c.post(url, json=body or {})

    def put(self, url, body):
        return self.c.put(url, json=body)


class PresetsApi(Base):
    def test_get_without_a_file_gives_defaults(self):
        j = self.c.get("/api/presets").get_json()
        self.assertEqual(j["presets"], pst.defaults())
        self.assertEqual((j["file"], j["problem"], j["can_undo"]), ("missing", None, False))
        self.assertEqual(j["defaults"], pst.defaults())

    def test_save_undo_redo_reset(self):
        p = self.c.get("/api/presets").get_json()["presets"]
        p[0]["name"] = "Mine"
        p[0]["bowl"]["companions"] = [3, 7, 10]
        r = self.put("/api/presets", {"presets": p})
        self.assertEqual(r.status_code, 200)
        j = r.get_json()
        self.assertTrue(j["ok"])
        self.assertEqual((j["presets"][0]["name"], j["file"]), ("Mine", "ok"))
        self.assertEqual(pst.load(os.path.join(self.dir, "presets.json"))[0][0]["name"], "Mine")
        self.assertEqual(os.listdir(self.dir).count("presets.prev.json"), 0)      # nothing to keep yet
        p[0]["name"] = "Mine 2"
        j = self.put("/api/presets", {"presets": p}).get_json()
        self.assertTrue(j["can_undo"])
        self.assertEqual(self.post("/api/presets/undo").get_json()["presets"][0]["name"], "Mine")
        self.assertEqual(self.post("/api/presets/undo").get_json()["presets"][0]["name"], "Mine 2")   # redo
        j = self.post("/api/presets/reset").get_json()
        self.assertEqual(j["presets"], pst.defaults())
        self.assertEqual(self.post("/api/presets/undo").get_json()["presets"][0]["name"], "Mine 2")
        self.assertEqual([f for f in os.listdir(self.dir) if f.startswith(".tmp")], [])

    def test_undo_with_nothing_to_undo(self):
        r = self.post("/api/presets/undo")
        self.assertEqual(r.status_code, 409)

    def test_invalid_put_is_a_clear_400_and_writes_nothing(self):
        p = pst.defaults()
        p[2]["bowl"]["companions"] = [1, 2, 3, 4]
        p[1]["colour"] = "pink"
        r = self.put("/api/presets", {"presets": p})
        self.assertEqual(r.status_code, 400)
        j = r.get_json()
        self.assertFalse(j["ok"])
        self.assertIn("preset 3.bowl.companions", " ".join(j["errors"]))
        self.assertIn("preset 2.colour", " ".join(j["errors"]))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "presets.json")))
        for bad in ({}, {"presets": "x"}, {"presets": []}):
            self.assertEqual(self.put("/api/presets", bad).status_code, 400)

    def test_needs_json(self):
        r = self.c.put("/api/presets", data="x", content_type="text/plain")
        self.assertEqual(r.status_code, 400)

    def test_invalid_file_on_disk_is_reported_and_defaults_shown(self):
        with open(os.path.join(self.dir, "presets.json"), "w") as f:
            f.write('{"presets": [1,2,3]}')
        j = self.c.get("/api/presets").get_json()
        self.assertEqual(j["file"], "invalid")
        self.assertIn("exactly 6", j["problem"])
        self.assertEqual(j["presets"], pst.defaults())
        # saving fixes it
        self.assertEqual(self.put("/api/presets", {"presets": pst.defaults()}).get_json()["file"], "ok")


class RoutingApi(Base):
    def test_save_and_reload_a_routing_block(self):
        p = self.c.get("/api/presets").get_json()["presets"]
        r = p[2]["classic"]["routing"]
        r["scale"] = {"root": 9, "intervals": [0, 3, 5, 7, 10]}
        r["transpose"] = -12
        r["melody_octave_range"] = {"low": 48, "high": 84}
        r["velocity"] = {"min": 30, "max": 110, "curve": "soft"}
        r["cc_map"]["cc1"] = {"target": "filter", "min": 20, "max": 100, "invert": True, "bend": 2}
        r["drums"] = {"enabled": True, "kit_program": 25, "notes": [36, 38, 42]}
        j = self.put("/api/presets", {"presets": p}).get_json()
        self.assertTrue(j["ok"])
        self.assertEqual(j["presets"][2]["classic"]["routing"], r)
        with open(os.path.join(self.dir, "presets.json")) as f:
            on_disk = json.load(f)
        self.assertEqual(on_disk["version"], 2)
        self.assertEqual(on_disk["presets"][2]["classic"]["routing"], r)
        self.assertEqual(self.c.get("/api/presets").get_json()["presets"][2]["classic"]["routing"], r)
        # a preset without routing is filled in
        q = copy.deepcopy(p)
        del q[0]["classic"]["routing"]
        got = self.put("/api/presets", {"presets": q}).get_json()["presets"][0]["classic"]["routing"]
        self.assertEqual(got, pst.default_routing("gm"))

    def test_invalid_routing_is_a_clear_400_and_writes_nothing(self):
        p = pst.defaults()
        p[1]["classic"]["routing"]["transpose"] = 40
        p[3]["classic"]["routing"]["cc_map"]["cc1"]["target"] = "tremolo"
        r = self.put("/api/presets", {"presets": p})
        self.assertEqual(r.status_code, 400)
        e = " ".join(r.get_json()["errors"])
        self.assertIn("preset 2.classic.routing.transpose", e)
        self.assertIn("preset 4.classic.routing.cc_map.cc1.target", e)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "presets.json")))

    def test_a_version_1_file_on_disk_loads_with_the_old_defaults(self):
        d = pst.defaults()
        for q in d:
            del q["classic"]["routing"]
        with open(os.path.join(self.dir, "presets.json"), "w") as f:
            json.dump({"version": 1, "presets": d}, f)
        j = self.c.get("/api/presets").get_json()
        self.assertEqual((j["file"], j["problem"]), ("ok", None))
        self.assertEqual(j["presets"], pst.defaults())
        # saving upgrades it, and Undo brings the v1 text back
        self.put("/api/presets", {"presets": j["presets"]})
        self.assertEqual(json.load(open(os.path.join(self.dir, "presets.json")))["version"], 2)
        self.post("/api/presets/undo")
        self.assertEqual(json.load(open(os.path.join(self.dir, "presets.json")))["version"], 1)

    def test_instruments_serves_what_the_routing_editor_needs(self):
        j = self.c.get("/api/instruments").get_json()
        self.assertEqual([s["id"] for s in j["scales"]][:2], ["major", "minor"])
        self.assertEqual(j["scales"][3]["intervals"], [0, 3, 5, 7, 10])
        names = {d["note"]: d["name"] for d in j["drum_notes"]}
        self.assertEqual((names[36], names[38], names[42], names[51], names[49]),
                         ("Bass Drum 1", "Acoustic Snare", "Closed Hi-Hat", "Ride Cymbal 1", "Crash Cymbal 1"))
        self.assertIn({"program": 25, "name": "TR-808"}, j["drum_kits"])
        self.assertEqual(j["cc_targets"], ["off", "vibrato", "volume", "expression", "filter", "reverb", "chorus", "pan", "pitch_bend"])

    def test_status_passes_the_classic_midi_activity_through(self):
        snap = {"engine": "classic", "preset": 2, "preset_name": "x", "live_reload": True,
                "midi": {"notes": [{"ch": 1, "note": 60, "out": 62, "vel": 90, "at": 1.0}],
                         "cc": {"1": {"value": 5, "out": 5, "target": "vibrato", "at": 1.0}}},
                "timestamp": round(time.time(), 1)}
        with open(os.path.join(self.dir, "status.json"), "w") as f:
            json.dump(snap, f)
        st = self.c.get("/api/status").get_json()["status"]
        self.assertEqual(st["midi"]["notes"][0]["out"], 62)
        self.assertEqual(st["midi"]["cc"]["1"]["target"], "vibrato")


class InstrumentsApi(Base):
    def test_without_bowls_sf2(self):
        j = self.c.get("/api/instruments").get_json()
        self.assertEqual(len(j["gm"]), 128)
        self.assertEqual(j["gm"][11], "Vibraphone")
        self.assertEqual(len(j["families"]), 16)
        self.assertEqual(j["drums"], {"bank": 128, "program": 0, "name": "Standard drum kit"})
        self.assertEqual(j["bowls"], [])
        self.assertIn("not found", j["bowls_note"])

    def test_with_bowls_sf2(self):
        build_sf2(os.path.join(self.dir, "bowls.sf2"), [("Crystal bowl", 0, 0), ("Tibetan bowl", 0, 1)])
        j = self.c.get("/api/instruments").get_json()
        self.assertEqual([b["name"] for b in j["bowls"]], ["Crystal bowl", "Tibetan bowl"])
        self.assertIsNone(j["bowls_note"])

    def test_damaged_bowls_sf2(self):
        with open(os.path.join(self.dir, "bowls.sf2"), "wb") as f:
            f.write(b"junk")
        j = self.c.get("/api/instruments").get_json()
        self.assertEqual(j["bowls"], [])
        self.assertIn("couldn't read", j["bowls_note"])


class PreviewApi(Base):
    def test_dry_run_preview_and_validation(self):
        j = self.post("/api/preview", {"preset": 4}).get_json()
        self.assertEqual((j["ok"], j["preset"], j["seconds"]), (True, 4, 20.0))
        for bad in (0, 7, "1", None, True, 2.5):
            self.assertEqual(self.post("/api/preview", {"preset": bad}).status_code, 400, bad)


class PreviewLive(unittest.TestCase):
    """Not a dry run: the server talks to a (fake) engine over the real localhost UDP port."""

    def test_round_trip_to_an_engine_and_no_engine(self):
        d = tempfile.mkdtemp()
        port = pst.ControlPort(0)
        number = port.sock.getsockname()[1]
        stop, seen = threading.Event(), []

        def serve():
            while not stop.is_set():
                for msg, addr in port.poll():
                    port.reply(addr, pst.handle_command(msg, lambda i: seen.append(i) or "x", lambda: None))
                time.sleep(0.01)
        t = threading.Thread(target=serve)
        t.start()
        try:
            c = cs.create_app(os.path.join(d, "bowl_settings.txt"), os.path.join(d, "s.json"), control_port=number).test_client()
            j = c.post("/api/preview", json={"preset": 5}).get_json()
            self.assertTrue(j["ok"])
            self.assertEqual(seen, [4])
        finally:
            stop.set()
            t.join()
            port.close()
        r = c.post("/api/preview", json={"preset": 5})                # nobody listening any more
        self.assertEqual(r.status_code, 503)
        self.assertIn("didn't answer", r.get_json()["error"])


class EngineSwitchDry(Base):
    def test_switch_sets_boot_engine(self):
        s = self.c.get("/api/status").get_json()
        self.assertEqual((s["engine"], s["boot"]), ("bowl", "bowl"))
        self.assertTrue(self.post("/api/engine", {"engine": "classic"}).get_json()["ok"])
        s = self.c.get("/api/status").get_json()
        self.assertEqual((s["engine"], s["boot"], s["services"]), ("classic", "classic", {"bowl": "inactive", "classic": "active"}))
        self.post("/api/engine", {"engine": "bowl"})
        s = self.c.get("/api/status").get_json()
        self.assertEqual((s["engine"], s["boot"]), ("bowl", "bowl"))

    def test_bad_engine(self):
        self.assertEqual(self.post("/api/engine", {"engine": "tuba"}).status_code, 400)


class FakeSystemd:
    """Stands in for subprocess.run: records the sudo systemctl commands."""

    def __init__(self, loaded=True, fail=None):
        self.loaded, self.fail, self.sudo = loaded, fail or set(), []

    def __call__(self, cmd, **kw):
        r = types_ns(returncode=0, stdout="", stderr="")
        if cmd[0] == "sudo":
            args = " ".join(cmd[3:])
            self.sudo.append(args)
            if args in self.fail:
                r.returncode, r.stderr = 1, "boom"
        elif cmd[1] == "show":
            r.stdout = "loaded\n" if self.loaded else "not-found\n"
        elif cmd[1] == "is-active":
            r.stdout = "active\n" if cmd[2] == "plantbowl" else "inactive\n"
        elif cmd[1] == "is-enabled":
            r.stdout = "enabled\n" if cmd[2] == "plantbowl" else "disabled\n"
        return r


def types_ns(**kw):
    import types
    return types.SimpleNamespace(**kw)


class EngineSwitchReal(unittest.TestCase):
    def switch(self, fake, engine="classic"):
        d = tempfile.mkdtemp()
        with mock.patch.object(subprocess, "run", fake):
            c = cs.create_app(os.path.join(d, "s.txt"), os.path.join(d, "st.json")).test_client()
            return c.post("/api/engine", json={"engine": engine})

    def test_success_uses_exactly_the_whitelisted_commands(self):
        f = FakeSystemd()
        r = self.switch(f)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(f.sudo, ["disable --now plantbowl", "enable --now plantsynth"])
        self.assertEqual(r.get_json()["boot"], "classic")

    def test_every_command_is_in_the_sudoers_file(self):
        with open(os.path.join(PI, "sudoers.d", "plantui")) as fh:
            text = fh.read()
        allowed = {l.strip().rstrip(",\\ ").replace("/usr/bin/systemctl ", "")
                   for l in text.splitlines() if "/usr/bin/systemctl" in l for l in [l.split("NOPASSWD:")[-1]]}
        for fake in (FakeSystemd(), FakeSystemd(fail={"enable --now plantsynth"}),
                     FakeSystemd(fail={"enable --now plantsynth", "enable --now plantbowl"})):
            self.switch(fake)
            for cmd in fake.sudo:
                self.assertIn(cmd, allowed, cmd)
        self.assertEqual(len(allowed), 10)

    def test_missing_target_changes_nothing(self):
        f = FakeSystemd(loaded=False)
        r = self.switch(f)
        self.assertEqual(r.status_code, 404)
        self.assertEqual(f.sudo, [])

    def test_failed_start_restores_the_previous_engine(self):
        f = FakeSystemd(fail={"enable --now plantsynth"})
        r = self.switch(f)
        self.assertEqual(r.status_code, 500)
        self.assertEqual(f.sudo, ["disable --now plantbowl", "enable --now plantsynth",
                                  "disable --now plantsynth", "enable --now plantbowl"])
        self.assertIn("plantbowl is running again", r.get_json()["error"])

    def test_failed_start_and_failed_restore_says_so(self):
        f = FakeSystemd(fail={"enable --now plantsynth", "enable --now plantbowl"})
        r = self.switch(f)
        self.assertIn("ALSO couldn't restart plantbowl", r.get_json()["error"])

    def test_failed_stop_of_the_other_engine_touches_nothing_else(self):
        f = FakeSystemd(fail={"disable --now plantbowl"})
        r = self.switch(f)
        self.assertEqual(r.status_code, 500)
        self.assertEqual(f.sudo, ["disable --now plantbowl"])


class RequestLog(Base):
    """The page polls every second or two; werkzeug must not log a line for each request."""

    def fetch(self):
        import logging
        import urllib.request
        from werkzeug.serving import make_server
        records = []

        class Grab(logging.Handler):
            def emit(self, record):
                records.append(record)

        lg = logging.getLogger("werkzeug")
        h = Grab()
        lg.addHandler(h)
        srv = make_server("127.0.0.1", 0, self.app)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/api/status" % srv.server_port, timeout=5).read()
        finally:
            srv.shutdown()
            t.join(5)
            lg.removeHandler(h)
        return records

    def test_a_request_logs_nothing_once_quieted(self):
        import logging
        lg = logging.getLogger("werkzeug")
        old = lg.level
        try:
            lg.setLevel(logging.INFO)
            self.assertTrue([r for r in self.fetch() if r.levelno == logging.INFO],
                            "control: at INFO werkzeug does log the request line")
            cs.quiet_request_log()
            self.assertEqual(lg.level, logging.WARNING)
            self.assertEqual([r.getMessage() for r in self.fetch()], [])
            self.assertTrue(lg.isEnabledFor(logging.WARNING) and lg.isEnabledFor(logging.ERROR))
        finally:
            lg.setLevel(old)


if __name__ == "__main__":
    unittest.main()
