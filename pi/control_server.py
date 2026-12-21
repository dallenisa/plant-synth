#!/usr/bin/env python3
"""Web control page for the singing-bowl engine.

Open http://<pi>:9999 from a phone or laptop on the same Wi-Fi, move the sliders, press
"Save & apply". The server edits bowl_settings.txt (keeping its comments and layout) and restarts
the engine service so you hear the change.

It also edits presets.json (what each of the Circuit Playground's six buttons sounds like); the running
engine notices the change within about a second, so nothing needs restarting. "Preview" asks the engine,
over a localhost-only UDP port, to play a preset for 20 s.

Needs only python3-flask (sudo apt install python3-flask). Run it with the system Python:

    python3 control_server.py [--port 9999] [--settings bowl_settings.txt] [--presets presets.json] [--dry-run]

There is NO login: anyone on the same network can use it. Don't expose the port to the internet.
--dry-run doesn't touch systemd (it pretends), for trying the page on a PC.
"""
import argparse
import logging
import json
import math
import os
import re
import subprocess
import tempfile
import threading
import time

from flask import Flask, jsonify, request, send_from_directory

import presets as pst

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(HERE, "web")

SERVICES = {"bowl": "plantbowl", "classic": "plantsynth"}     # the only units this server may touch
SYSTEMCTL = ["sudo", "-n", "/usr/bin/systemctl"]               # see sudoers.d/plantui
LOG_UNITS = {"bowl": ["plantbowl"], "classic": ["plantsynth"], "ui": ["plantui"],
             "all": ["plantbowl", "plantsynth", "plantui"]}    # the only units whose logs may be read
LOG_DEFAULT, LOG_MAX = 200, 2000
STALE_AFTER = 3.5                                              # s without a status.json update

# key, group, default, min, max, step, help -- ranges and wording follow README.md's settings table
SETTINGS = [
    ("sensitivity", "plant", 1.0, 1.0, 3.0, 0.1,
     "How strongly touches swell the bowl and how small a touch can strike. Safe to raise: it never "
     "drops below the plant's own noise."),
    ("smoothing", "plant", 2.0, 0.5, 10.0, 0.5,
     "Seconds of smoothing on slow tone changes. Higher = steadier."),
    ("hum", "bowl", 0.1, 0.0, 0.3, 0.01,
     "Resting hum level: 0 = silent until touched, 0.3 = steady drone."),
    ("brightness", "bowl", 0.40, 0.0, 1.0, 0.05,
     "0 dark and warm ... 1 bright and shimmery (overtone balance)."),
    ("resonance", "bowl", 20.0, 8.0, 40.0, 1.0,
     "Seconds the main bowl rings after being struck (8 short ... 40 very long)."),
    ("root", "bowl", 50.0, 36.0, 72.0, 1.0,
     "Pitch of preset 1 and octave of the others, as a MIDI note: 50 = D3, 57 = A3 (easier on small "
     "speakers), 60 = C4."),
    ("pitch_drift", "bowl", 6.0, 0.0, 20.0, 1.0,
     "Cents of gentle pitch movement with the plant (0 = fixed pitch)."),
    ("strike_density", "percussion", 0.35, 0.0, 1.0, 0.05,
     "0 = no mallet strikes ... 1 = most frequent; also how closely strikes can follow each other."),
    ("wood", "percussion", 0.4, 0.0, 1.0, 0.05,
     "Level of the rare muted wooden touches (0 = none)."),
    ("reverb", "space", 0.25, 0.0, 0.6, 0.05,
     "0 dry ... 0.6 spacious."),
    ("volume", "space", 0.0, -20.0, 10.0, 1.0,
     "dB: +6 or +10 if too quiet, -6 if too loud. A limiter prevents clipping."),
]
GROUPS = [("plant", "Plant"), ("bowl", "Bowl"), ("percussion", "Percussion"), ("space", "Space & level")]
BY_KEY = {s[0]: s for s in SETTINGS}


def decimals(step):
    return 0 if step >= 1 else len(("%.4f" % step).rstrip("0").split(".")[1])


def fmt(key, value):
    d = decimals(BY_KEY[key][5])
    return "%d" % round(value) if d == 0 else ("%.*f" % (d, value))


class Store:
    """bowl_settings.txt with its comments, plus the one-step undo copy."""

    LINE = re.compile(r"^(\s*)([A-Za-z_]\w*)(\s*=\s*)([^\s#]*)(\s*)(#.*)?$")

    def __init__(self, path):
        self.path = path
        self.prev = os.path.join(os.path.dirname(path), "bowl_settings.prev.txt")
        self.lock = threading.Lock()

    def _read(self):
        try:
            with open(self.path, newline="") as f:
                return f.read()
        except FileNotFoundError:
            return ""

    def _atomic_write(self, path, text):
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", prefix=".tmp-", suffix=".txt")
        try:
            with os.fdopen(fd, "w", newline="") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, 0o644)
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def values(self):
        out = {k: s[2] for k, s in BY_KEY.items()}
        for line in self._read().splitlines():
            m = self.LINE.match(line)
            if m and m.group(2) in out:
                try:
                    out[m.group(2)] = float(m.group(4))
                except ValueError:
                    pass
        return out

    def _rewrite(self, text, new):
        nl = "\r\n" if "\r\n" in text else "\n"
        lines = text.split(nl) if text else []
        done = set()
        for i, line in enumerate(lines):
            m = self.LINE.match(line)
            if not (m and m.group(2) in new):
                continue
            key = m.group(2)
            if key in done:
                continue                                    # a duplicate line: the first one wins
            done.add(key)
            try:
                if float(m.group(4)) == new[key]:
                    continue                                # unchanged: leave the line exactly as written
            except ValueError:
                pass
            v = fmt(key, new[key])
            if m.group(6):                                  # keep the comment in its column
                pad = max(1, len(m.group(4)) + len(m.group(5)) - len(v))
                lines[i] = m.group(1) + key + m.group(3) + v + " " * pad + m.group(6)
            else:
                lines[i] = m.group(1) + key + m.group(3) + v
        missing = [k for k in new if k not in done]
        if missing:                                         # a deleted line comes back at the end
            if lines and lines[-1] == "":
                lines.pop()
            lines += ["%s = %s" % (k, fmt(k, new[k])) for k in missing]
            lines.append("")
        return nl.join(lines)

    def save(self, new):
        """Write the values (a dict of key -> float) into the file, keeping the old file as .prev."""
        with self.lock:
            text = self._read()
            if text:
                self._atomic_write(self.prev, text)
            self._atomic_write(self.path, self._rewrite(text, new))

    def undo(self):
        with self.lock:
            if not os.path.exists(self.prev):
                return False
            cur, old = self._read(), None
            with open(self.prev, newline="") as f:
                old = f.read()
            self._atomic_write(self.path, old)
            if cur:
                self._atomic_write(self.prev, cur)          # undo twice = redo
            return True

    def has_prev(self):
        return os.path.exists(self.prev)


class PresetStore:
    """presets.json plus the one-step undo copy (presets.prev.json). The file is always written whole,
    through a temp file and a rename, so the engines never read half of it."""

    def __init__(self, path):
        self.path = path
        self.prev = os.path.join(os.path.dirname(path), "presets.prev.json")
        self.lock = threading.Lock()

    def _read(self, path):
        try:
            with open(path, encoding="utf-8") as f:
                return f.read()
        except FileNotFoundError:
            return None

    def state(self):
        """(presets, file_state, problem): file_state is "ok", "missing" or "invalid" (then the defaults show)."""
        presets, problem = pst.load(self.path)
        if problem is None:
            return presets, "ok", None
        return presets, ("missing" if self._read(self.path) is None else "invalid"), problem

    def save(self, presets):
        with self.lock:
            cur = self._read(self.path)
            if cur is not None:
                pst.atomic_write(self.prev, cur)
            pst.atomic_write(self.path, pst.dumps(presets))

    def undo(self):
        with self.lock:
            old = self._read(self.prev)
            if old is None:
                return False
            cur = self._read(self.path)
            pst.atomic_write(self.path, old)
            if cur is not None:
                pst.atomic_write(self.prev, cur)            # undo twice = redo
            return True

    def has_prev(self):
        return os.path.exists(self.prev)


def clean(raw):
    """Validate a {key: number} dict. Returns (values, clamped_keys) or raises ValueError."""
    if not isinstance(raw, dict) or not raw:
        raise ValueError("send a JSON object of setting values")
    out, clamped = {}, []
    for k, v in raw.items():
        if k not in BY_KEY:
            raise ValueError("unknown setting %r" % k)
        if isinstance(v, bool) or not isinstance(v, (int, float, str)):
            raise ValueError("%s must be a number" % k)
        try:
            x = float(v)
        except ValueError:
            raise ValueError("%s must be a number" % k)
        if not math.isfinite(x):
            raise ValueError("%s must be a finite number" % k)
        _, _, _, lo, hi, step, _ = BY_KEY[k]
        y = min(hi, max(lo, x))
        y = round(y, decimals(step))
        if y != round(x, decimals(step)):
            clamped.append(k)
        out[k] = y
    return out, clamped


def create_app(settings_path, status_path, dry_run=False, presets_path=None, bowls_path=None,
               control_port=pst.CONTROL_PORT):
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 16 * 1024
    store = Store(settings_path)
    here = os.path.dirname(os.path.abspath(settings_path))
    pstore = PresetStore(presets_path or os.path.join(here, "presets.json"))
    bowls_path = bowls_path or os.path.join(here, "bowls.sf2")
    fake = {"plantbowl": "active", "plantsynth": "inactive"}      # --dry-run only
    fake_enabled = {"plantbowl": True, "plantsynth": False}       # --dry-run only
    enabled_cache = {"at": 0.0, "value": {}}
    fake_lock = threading.Lock()

    def unit_state(unit):
        if dry_run:
            with fake_lock:
                return fake[unit]
        try:
            r = subprocess.run(["systemctl", "is-active", unit], capture_output=True, text=True, timeout=5)
            return r.stdout.strip() or "unknown"
        except (OSError, subprocess.TimeoutExpired):
            return "unknown"

    def unit_enabled(unit):
        """True if the unit starts at boot. Cached for a few seconds: the page polls often."""
        if dry_run:
            with fake_lock:
                return fake_enabled[unit]
        c = enabled_cache
        if time.monotonic() - c["at"] > 10 or unit not in c["value"]:
            try:
                r = subprocess.run(["systemctl", "is-enabled", unit], capture_output=True, text=True, timeout=5)
                c["value"][unit] = r.stdout.strip() == "enabled"
            except (OSError, subprocess.TimeoutExpired):
                c["value"][unit] = False
            c["at"] = time.monotonic()
        return c["value"][unit]

    def systemctl(action, unit):
        """Only these reach systemd, for the two engine units: start / stop / restart, and
        enable --now / disable --now (which also set whether the engine starts at boot)."""
        if action not in ("start", "stop", "restart", "enable", "disable") or unit not in SERVICES.values():
            raise ValueError("not allowed")
        args = [action] + (["--now"] if action in ("enable", "disable") else []) + [unit]
        if dry_run:
            print("[dry-run] systemctl %s" % " ".join(args), flush=True)
            with fake_lock:
                if action in ("enable", "disable"):
                    fake_enabled[unit] = action == "enable"
                fake[unit] = "inactive" if action in ("stop", "disable") else "active"
            return True, ""
        try:
            r = subprocess.run(SYSTEMCTL + args, capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired) as e:
            return False, str(e)
        enabled_cache["at"] = 0.0
        return r.returncode == 0, (r.stderr or r.stdout).strip()

    def unit_exists(unit):
        """True if systemd knows the unit (LoadState=loaded). The unit name is always one of SERVICES."""
        if dry_run:
            return True
        try:
            r = subprocess.run(["systemctl", "show", "-p", "LoadState", "--value", unit],
                               capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return r.returncode == 0 and r.stdout.strip() == "loaded"

    def active_engine():
        for name, unit in SERVICES.items():
            if unit_state(unit) == "active":
                return name
        return None

    def payload():
        vals = store.values()
        return {
            "groups": [{"id": g, "title": t} for g, t in GROUPS],
            "settings": [{"key": k, "group": g, "value": vals[k], "default": d, "min": lo, "max": hi,
                          "step": st, "decimals": decimals(st), "help": h}
                         for k, g, d, lo, hi, st, h in SETTINGS],
            "can_undo": store.has_prev(),
        }

    def body():
        if not request.is_json:                    # also blocks cross-site form posts
            raise ValueError("send JSON (Content-Type: application/json)")
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise ValueError("body must be a JSON object")
        return data

    def err(msg, code=400):
        return jsonify({"ok": False, "error": msg}), code

    @app.after_request
    def no_cache(resp):
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/")
    def index():
        return send_from_directory(WEB, "index.html")

    @app.get("/app.css")
    def css():
        return send_from_directory(WEB, "app.css")

    @app.get("/app.js")
    def js():
        return send_from_directory(WEB, "app.js")

    @app.get("/api/settings")
    def get_settings():
        return jsonify(payload())

    @app.put("/api/settings")
    def put_settings():
        try:
            data = body()
            vals, clamped = clean(data.get("settings", data))
            merged = store.values()
            merged.update(vals)
            store.save(merged)
        except ValueError as e:
            return err(str(e))
        except OSError as e:
            return err("couldn't write the settings file: %s" % e, 500)
        return jsonify(dict(payload(), ok=True, clamped=clamped))

    @app.post("/api/settings/undo")
    def undo():
        try:
            body()
            if not store.undo():
                return err("nothing to undo", 409)
        except ValueError as e:
            return err(str(e))
        except OSError as e:
            return err("couldn't write the settings file: %s" % e, 500)
        return jsonify(dict(payload(), ok=True))

    @app.post("/api/settings/reset")
    def reset():
        try:
            body()
            store.save({k: s[2] for k, s in BY_KEY.items()})
        except ValueError as e:
            return err(str(e))
        except OSError as e:
            return err("couldn't write the settings file: %s" % e, 500)
        return jsonify(dict(payload(), ok=True))

    @app.post("/api/engine")
    def engine():
        try:
            name = body().get("engine")
            if name not in SERVICES:
                return err('engine must be "bowl" or "classic"')
            target = SERVICES[name]
            other = SERVICES["classic" if name == "bowl" else "bowl"]
            if not unit_exists(target):                   # check first: never stop the other engine for nothing
                return err("%s.service isn't installed on this Pi, so nothing was changed" % target, 404)
            other_was_on = unit_state(other) == "active" or unit_enabled(other)
            # one engine at a time (both use the sound card), and the chosen one is also the one
            # that starts at boot: "disable --now" stops the other and un-enables it
            if unit_exists(other):
                ok1, m1 = systemctl("disable", other)
                if not ok1:
                    return err("couldn't switch off %s: %s" % (other, m1 or "unknown error"), 500)
            ok2, m2 = systemctl("enable", target)
            if not ok2:
                msg = "couldn't start %s: %s" % (target, m2 or "unknown error")
                systemctl("disable", target)              # undo a half-done enable
                if other_was_on and unit_exists(other):   # never leave silence
                    ok3, m3 = systemctl("enable", other)
                    msg += ("; %s is running again" % other) if ok3 else ("; ALSO couldn't restart %s: %s" % (other, m3 or "unknown error"))
                return err(msg, 500)
        except ValueError as e:
            return err(str(e))
        return jsonify({"ok": True, "engine": name, "boot": name})

    @app.post("/api/restart")
    def restart():
        try:
            name = body().get("engine") or active_engine() or "bowl"
            if name not in SERVICES:
                return err('engine must be "bowl" or "classic"')
            ok, msg = systemctl("restart", SERVICES[name])
        except ValueError as e:
            return err(str(e))
        if not ok:
            return err("systemctl failed: %s" % (msg or "unknown error"), 500)
        return jsonify({"ok": True, "engine": name})

    # ---------------------------------------------------------------- presets
    def presets_payload():
        presets, file_state, problem = pstore.state()
        return {"presets": presets, "defaults": pst.defaults(), "can_undo": pstore.has_prev(),
                "file": file_state, "problem": problem if file_state == "invalid" else None}

    def presets_error(e):
        return jsonify({"ok": False, "error": "; ".join(e.errors[:3]), "errors": e.errors}), 400

    @app.get("/api/presets")
    def get_presets():
        return jsonify(presets_payload())

    @app.put("/api/presets")
    def put_presets():
        try:
            data = body()
            clean_list = pst.validate({"version": pst.VERSION, "presets": data.get("presets")})
            pstore.save(clean_list)
        except pst.PresetError as e:
            return presets_error(e)
        except ValueError as e:
            return err(str(e))
        except OSError as e:
            return err("couldn't write presets.json: %s" % e, 500)
        return jsonify(dict(presets_payload(), ok=True))

    @app.post("/api/presets/undo")
    def undo_presets():
        try:
            body()
            if not pstore.undo():
                return err("nothing to undo", 409)
        except ValueError as e:
            return err(str(e))
        except OSError as e:
            return err("couldn't write presets.json: %s" % e, 500)
        return jsonify(dict(presets_payload(), ok=True))

    @app.post("/api/presets/reset")
    def reset_presets():
        try:
            body()
            pstore.save(pst.defaults())
        except ValueError as e:
            return err(str(e))
        except OSError as e:
            return err("couldn't write presets.json: %s" % e, 500)
        return jsonify(dict(presets_payload(), ok=True))

    @app.get("/api/instruments")
    def instruments():
        bowls, bowls_note = [], None
        if os.path.exists(bowls_path):
            try:
                bowls = pst.read_sf2_programs(bowls_path)
            except pst.Sf2Error as e:
                bowls_note = "couldn't read %s: %s" % (os.path.basename(bowls_path), e)
        else:
            bowls_note = "%s not found (make it with make_bowls.py); General MIDI stand-ins play instead" % os.path.basename(bowls_path)
        return jsonify({
            "gm": pst.GM_NAMES,
            "families": [{"name": n, "start": st} for n, st in pst.GM_FAMILIES],
            "drums": pst.DRUM_KIT,
            "bowls": bowls,
            "bowls_note": bowls_note,
            # for the classic engine's routing editor
            "scales": pst.SCALES,
            "drum_notes": [{"note": n, "name": nm} for n, nm in sorted(pst.DRUM_NAMES.items())],
            "drum_kits": [{"program": n, "name": nm} for n, nm in pst.DRUM_KITS],
            "cc_targets": list(pst.CC_TARGETS),
        })

    @app.post("/api/preview")
    def preview():
        try:
            n = body().get("preset")
        except ValueError as e:
            return err(str(e))
        if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= pst.N_PRESETS:
            return err("preset must be a number from 1 to %d" % pst.N_PRESETS)
        if dry_run:
            print("[dry-run] preview preset %d" % n, flush=True)
            return jsonify({"ok": True, "preset": n, "seconds": pst.PREVIEW_SECONDS, "dry_run": True})
        try:
            r = pst.send_command({"cmd": "preview", "preset": n}, control_port)
        except TimeoutError:
            return err("the engine didn't answer: is it running, and is it the version with live presets?", 503)
        except (OSError, ValueError) as e:
            return err("couldn't reach the engine: %s" % e, 503)
        if not r.get("ok"):
            return err(r.get("error") or "the engine refused", 500)
        return jsonify(dict(r, ok=True))

    @app.get("/api/logs")
    def logs():
        unit = request.args.get("unit", "all")
        if unit not in LOG_UNITS:
            return err("unit must be one of: " + ", ".join(LOG_UNITS))
        try:
            n = int(request.args.get("lines", LOG_DEFAULT))
        except ValueError:
            return err("lines must be a whole number")
        n = min(LOG_MAX, max(1, n))
        if dry_run:
            now = time.strftime("%Y-%m-%dT%H:%M:%S%z")
            sample = [
                "%s pi plantbowl[812]: bowl engine started (input: live)" % now,
                "%s pi plantbowl[812]: sensor connected on /dev/ttyACM0" % now,
                "%s pi plantsynth[640]: Failed to open audio device (busy)" % now,
                "%s pi plantui[455]: Control page on http://0.0.0.0:9999" % now,
                "%s pi plantbowl[812]: ERROR: no plant signal for 30 s" % now,
            ]
            keep = {"plantbowl": "plantbowl[", "plantsynth": "plantsynth[", "plantui": "plantui["}
            want = [keep[u] for u in LOG_UNITS[unit]]
            lines = [l for l in sample if any(w in l for w in want)][-n:]
            return jsonify({"ok": True, "unit": unit, "lines": lines})
        cmd = ["journalctl", "-b", "--no-pager", "-o", "short-iso", "-n", str(n)]
        for u in LOG_UNITS[unit]:
            cmd += ["-u", u]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=10)
        except (OSError, subprocess.TimeoutExpired) as e:
            return err("couldn't run journalctl: %s" % e, 500)
        if r.returncode != 0:
            return err("journalctl failed: %s" % (r.stderr.strip() or "unknown error"), 500)
        lines = [l for l in r.stdout.splitlines() if not l.startswith("-- ")]
        return jsonify({"ok": True, "unit": unit, "lines": lines})

    @app.get("/api/status")
    def status():
        st, age = None, None
        try:
            with open(status_path) as f:
                st = json.load(f)
            age = max(0.0, time.time() - float(st["timestamp"]))
        except (OSError, ValueError, KeyError, TypeError):
            st = None
        units = {name: unit_state(unit) for name, unit in SERVICES.items()}
        return jsonify({
            "services": units,
            "engine": next((n for n, s in units.items() if s == "active"), None),
            "boot": next((n for n, u in SERVICES.items() if unit_enabled(u)), None),
            "status": st if age is not None and age <= STALE_AFTER else None,
            "age": age,
            "server_time": time.time(),
        })

    return app


def quiet_request_log():
    """Stop werkzeug logging one INFO line per request (the page polls every second or two, which
    floods journald). Warnings and errors still appear; set before app.run so werkzeug keeps the level."""
    logging.getLogger("werkzeug").setLevel(logging.WARNING)


def main():
    ap = argparse.ArgumentParser(description="Web control page for the singing-bowl engine.")
    ap.add_argument("--port", type=int, default=9999)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--settings", default=os.path.join(HERE, "bowl_settings.txt"))
    ap.add_argument("--status", default=os.path.join(HERE, "status.json"))
    ap.add_argument("--presets", default=None, help="presets.json (default: next to the settings file)")
    ap.add_argument("--bowls", default=None, help="bowls.sf2 for the instrument list (default: next to the settings file)")
    ap.add_argument("--control-port", type=int, default=pst.CONTROL_PORT, help="the engines' preview port (UDP, localhost)")
    ap.add_argument("--dry-run", action="store_true", help="don't touch systemd (for trying it on a PC)")
    args = ap.parse_args()
    app = create_app(args.settings, args.status, args.dry_run, args.presets, args.bowls, args.control_port)
    print("Control page on http://%s:%d  (settings: %s)" % (args.host, args.port, args.settings), flush=True)
    quiet_request_log()
    app.run(host=args.host, port=args.port, threaded=True)


if __name__ == "__main__":
    main()
