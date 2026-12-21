"""Shared by bowl_resonator.py, mushroom_synth.py and control_server.py: the six Circuit Playground
presets (presets.json), their validation, the GM / bowls.sf2 instrument names, a file watcher for hot
reload, and the localhost control port used for "Preview".

Standard library only.
"""
import copy
import json
import os
import re
import socket
import struct
import tempfile
import time

N_PRESETS = 6
MATERIALS = ("metal", "crystal")
FONTS = ("gm", "bowls")
MAX_COMPANIONS = 3
CONTROL_PORT = 9977             # UDP, 127.0.0.1 only: the running engine listens, the web page's Preview talks to it
PREVIEW_SECONDS = 20.0

# programs in bowls.sf2 (bank 0), see make_bowls.py
CRYSTAL, TIBETAN, CRYSTAL_DRONE, TIBETAN_DRONE, BINAURAL_DRONE = range(5)


# ------------------------------------------------------------------ defaults
def _bowl(material, pitch_class, companions, binaural):
    return {"material": material, "pitch_class": pitch_class, "companions": list(companions), "binaural": binaural}


def _inst(font, program, bank=0):
    return {"font": font, "bank": bank, "program": program}


def defaults(melody=11, drone=89):
    """The built-in presets: the same sounds the two engines had hard-coded before presets.json existed.
    `melody` / `drone` are the General MIDI programs of preset 1's classic sound (vibraphone, warm pad)."""
    return copy.deepcopy([
        {"name": "Original - Tibetan bowl", "colour": "#e8b04b",
         "bowl": _bowl("metal", None, (7, 12), False),
         "classic": {"melody": _inst("gm", melody), "drone": _inst("gm", drone)}},
        {"name": "Diatonic - crystal bowls on C", "colour": "#6fb7e9",
         "bowl": _bowl("crystal", 0, (7, 12), False),
         "classic": {"melody": _inst("bowls", CRYSTAL), "drone": _inst("bowls", CRYSTAL_DRONE)}},
        {"name": "Pentatonic - Tibetan bowls on C", "colour": "#e07a5f",
         "bowl": _bowl("metal", 0, (7, 9), False),
         "classic": {"melody": _inst("bowls", TIBETAN), "drone": _inst("bowls", TIBETAN_DRONE)}},
        {"name": "Endocrine - crystal bowls on C#", "colour": "#b58bdc",
         "bowl": _bowl("crystal", 1, (7, 14), False),
         "classic": {"melody": _inst("bowls", CRYSTAL), "drone": _inst("bowls", CRYSTAL_DRONE)}},
        {"name": "Chromatic - Tibetan bowls on C, open fourths", "colour": "#6fcf97",
         "bowl": _bowl("metal", 0, (5, 10), False),
         "classic": {"melody": _inst("bowls", TIBETAN), "drone": _inst("bowls", TIBETAN_DRONE)}},
        {"name": "Triad - crystal C-E-G, binaural hum", "colour": "#f2c94c",
         "bowl": _bowl("crystal", 0, (4, 7), True),
         "classic": {"melody": _inst("bowls", CRYSTAL), "drone": _inst("bowls", BINAURAL_DRONE)}},
    ])


# ------------------------------------------------------------------ validation
class PresetError(ValueError):
    """`.errors` is a list of plain-English problems, each starting with where it is."""

    def __init__(self, errors):
        self.errors = list(errors)
        ValueError.__init__(self, "; ".join(self.errors))


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _keys(obj, where, required, errs, optional=()):
    """Check obj is a dict with exactly the wanted keys. Returns True if the keys are all there."""
    if not isinstance(obj, dict):
        errs.append("%s: must be an object" % where)
        return False
    ok = True
    for k in required:
        if k not in obj:
            errs.append("%s: missing %r" % (where, k))
            ok = False
    for k in obj:
        if k not in required and k not in optional:
            errs.append("%s: unknown key %r (allowed: %s)" % (where, k, ", ".join(list(required) + list(optional))))
    return ok


def _instrument(obj, where, errs, allow_none):
    if obj is None:
        if not allow_none:
            errs.append("%s: can't be null" % where)
        return None
    if not _keys(obj, where, ("font", "bank", "program"), errs):
        return None
    ok = True
    if obj["font"] not in FONTS:
        errs.append('%s.font: must be "gm" or "bowls"' % where)
        ok = False
    if not _is_int(obj["bank"]) or not 0 <= obj["bank"] <= 128:
        errs.append("%s.bank: must be a whole number 0-128" % where)
        ok = False
    elif obj["font"] == "gm" and obj["bank"] not in (0, 128):
        errs.append("%s.bank: General MIDI has bank 0 (instruments) and 128 (drum kit)" % where)
        ok = False
    if not _is_int(obj["program"]) or not 0 <= obj["program"] <= 127:
        errs.append("%s.program: must be a whole number 0-127" % where)
        ok = False
    return {"font": obj["font"], "bank": obj["bank"], "program": obj["program"]} if ok else None


def validate(data):
    """Check a parsed presets document ({"version": 1, "presets": [six presets]}).
    Returns the cleaned list of six presets, or raises PresetError listing every problem."""
    errs = []
    if not isinstance(data, dict):
        raise PresetError(["the file must contain a JSON object with a \"presets\" list"])
    for k in data:
        if k not in ("version", "presets"):
            errs.append("unknown top-level key %r" % k)
    if data.get("version", 1) != 1:
        errs.append("version: only version 1 is understood")
    plist = data.get("presets")
    if not isinstance(plist, list) or len(plist) != N_PRESETS:
        errs.append('"presets" must be a list of exactly %d presets' % N_PRESETS)
        raise PresetError(errs)
    out = []
    for i, p in enumerate(plist):
        w = "preset %d" % (i + 1)
        if not _keys(p, w, ("name", "colour", "bowl", "classic"), errs):
            out.append(None)
            continue
        name = p["name"]
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60:
            errs.append("%s.name: must be text, 1-60 characters" % w)
        colour = p["colour"]
        if not isinstance(colour, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", colour):
            errs.append('%s.colour: must look like "#e8b04b"' % w)
        bowl = p["bowl"]
        if _keys(bowl, w + ".bowl", ("material", "pitch_class", "companions", "binaural"), errs):
            if bowl["material"] not in MATERIALS:
                errs.append('%s.bowl.material: must be "metal" or "crystal"' % w)
            pc = bowl["pitch_class"]
            if pc is not None and (not _is_int(pc) or not 0 <= pc <= 11):
                errs.append("%s.bowl.pitch_class: must be null (follow the root setting) or a whole number 0-11 (0 = C)" % w)
            comp = bowl["companions"]
            if not isinstance(comp, list) or len(comp) > MAX_COMPANIONS:
                errs.append("%s.bowl.companions: must be a list of at most %d semitone numbers" % (w, MAX_COMPANIONS))
            else:
                for j, c in enumerate(comp):
                    if not _is_int(c) or not 0 <= c <= 24:
                        errs.append("%s.bowl.companions[%d]: must be a whole number of semitones 0-24" % (w, j + 1))
            if not isinstance(bowl["binaural"], bool):
                errs.append("%s.bowl.binaural: must be true or false" % w)
        classic = p["classic"]
        mel = drone = None
        if _keys(classic, w + ".classic", ("melody", "drone"), errs):
            mel = _instrument(classic["melody"], w + ".classic.melody", errs, False)
            drone = _instrument(classic["drone"], w + ".classic.drone", errs, True)
        out.append(p)
    if errs:
        raise PresetError(errs)
    clean = []
    for p in out:
        c = p["classic"]
        clean.append({
            "name": p["name"].strip(), "colour": p["colour"].lower(),
            "bowl": {"material": p["bowl"]["material"], "pitch_class": p["bowl"]["pitch_class"],
                     "companions": list(p["bowl"]["companions"]), "binaural": p["bowl"]["binaural"]},
            "classic": {"melody": {k: c["melody"][k] for k in ("font", "bank", "program")},
                        "drone": None if c["drone"] is None else {k: c["drone"][k] for k in ("font", "bank", "program")}},
        })
    return clean


def document(presets):
    return {"version": 1, "presets": presets}


def dumps(presets):
    return json.dumps(document(presets), indent=2) + "\n"


def parse(text):
    """JSON text -> cleaned presets. Raises PresetError with a readable message."""
    try:
        data = json.loads(text)
    except ValueError as e:
        raise PresetError(["not valid JSON: %s" % e])
    return validate(data)


def load(path):
    """(presets, problem). problem is None when the file is fine; otherwise a one-line reason and
    presets are the built-in defaults."""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        return defaults(), "%s not found" % os.path.basename(path)
    except OSError as e:
        return defaults(), "can't read %s: %s" % (os.path.basename(path), e)
    try:
        return parse(text), None
    except PresetError as e:
        shown = "; ".join(e.errors[:4]) + ("; and %d more" % (len(e.errors) - 4) if len(e.errors) > 4 else "")
        return defaults(), "%s is invalid: %s" % (os.path.basename(path), shown)


def atomic_write(path, text):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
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


# ------------------------------------------------------------------ instrument names
GM_FAMILIES = [
    ("Piano", 0), ("Chromatic percussion", 8), ("Organ", 16), ("Guitar", 24), ("Bass", 32), ("Strings", 40),
    ("Ensemble", 48), ("Brass", 56), ("Reed", 64), ("Pipe", 72), ("Synth lead", 80), ("Synth pad", 88),
    ("Synth effects", 96), ("Ethnic", 104), ("Percussive", 112), ("Sound effects", 120),
]

GM_NAMES = [
    "Acoustic Grand Piano", "Bright Acoustic Piano", "Electric Grand Piano", "Honky-tonk Piano",
    "Electric Piano 1", "Electric Piano 2", "Harpsichord", "Clavinet",
    "Celesta", "Glockenspiel", "Music Box", "Vibraphone", "Marimba", "Xylophone", "Tubular Bells", "Dulcimer",
    "Drawbar Organ", "Percussive Organ", "Rock Organ", "Church Organ", "Reed Organ", "Accordion", "Harmonica",
    "Tango Accordion",
    "Acoustic Guitar (nylon)", "Acoustic Guitar (steel)", "Electric Guitar (jazz)", "Electric Guitar (clean)",
    "Electric Guitar (muted)", "Overdriven Guitar", "Distortion Guitar", "Guitar Harmonics",
    "Acoustic Bass", "Electric Bass (finger)", "Electric Bass (pick)", "Fretless Bass", "Slap Bass 1",
    "Slap Bass 2", "Synth Bass 1", "Synth Bass 2",
    "Violin", "Viola", "Cello", "Contrabass", "Tremolo Strings", "Pizzicato Strings", "Orchestral Harp", "Timpani",
    "String Ensemble 1", "String Ensemble 2", "Synth Strings 1", "Synth Strings 2", "Choir Aahs", "Voice Oohs",
    "Synth Voice", "Orchestra Hit",
    "Trumpet", "Trombone", "Tuba", "Muted Trumpet", "French Horn", "Brass Section", "Synth Brass 1",
    "Synth Brass 2",
    "Soprano Sax", "Alto Sax", "Tenor Sax", "Baritone Sax", "Oboe", "English Horn", "Bassoon", "Clarinet",
    "Piccolo", "Flute", "Recorder", "Pan Flute", "Blown Bottle", "Shakuhachi", "Whistle", "Ocarina",
    "Lead 1 (square)", "Lead 2 (sawtooth)", "Lead 3 (calliope)", "Lead 4 (chiff)", "Lead 5 (charang)",
    "Lead 6 (voice)", "Lead 7 (fifths)", "Lead 8 (bass + lead)",
    "Pad 1 (new age)", "Pad 2 (warm)", "Pad 3 (polysynth)", "Pad 4 (choir)", "Pad 5 (bowed)", "Pad 6 (metallic)",
    "Pad 7 (halo)", "Pad 8 (sweep)",
    "FX 1 (rain)", "FX 2 (soundtrack)", "FX 3 (crystal)", "FX 4 (atmosphere)", "FX 5 (brightness)",
    "FX 6 (goblins)", "FX 7 (echoes)", "FX 8 (sci-fi)",
    "Sitar", "Banjo", "Shamisen", "Koto", "Kalimba", "Bag Pipe", "Fiddle", "Shanai",
    "Tinkle Bell", "Agogo", "Steel Drums", "Woodblock", "Taiko Drum", "Melodic Tom", "Synth Drum",
    "Reverse Cymbal",
    "Guitar Fret Noise", "Breath Noise", "Seashore", "Bird Tweet", "Telephone Ring", "Helicopter", "Applause",
    "Gunshot",
]
assert len(GM_NAMES) == 128

DRUM_KIT = {"bank": 128, "program": 0, "name": "Standard drum kit"}


class Sf2Error(ValueError):
    pass


def read_sf2_programs(path):
    """The presets (programs) in a SoundFont, read from its 'phdr' chunk: [{bank, program, name}, ...],
    in file order. Raises Sf2Error if the file isn't a readable SoundFont."""
    try:
        with open(path, "rb") as f:
            head = f.read(12)
            if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"sfbk":
                raise Sf2Error("not a SoundFont (no RIFF/sfbk header)")
            end = 8 + struct.unpack("<I", head[4:8])[0]
            while f.tell() + 8 <= end:
                cid, size = struct.unpack("<4sI", f.read(8))
                if cid == b"LIST":
                    kind = f.read(4)
                    if kind == b"pdta":
                        return _read_pdta(f, size - 4)
                    f.seek(size - 4, os.SEEK_CUR)
                else:
                    f.seek(size + (size & 1), os.SEEK_CUR)
    except OSError as e:
        raise Sf2Error("can't read: %s" % e)
    except struct.error:
        raise Sf2Error("truncated file")
    raise Sf2Error("no preset list (pdta) found")


def _read_pdta(f, remaining):
    while remaining >= 8:
        cid, size = struct.unpack("<4sI", f.read(8))
        remaining -= 8
        if cid == b"phdr":
            data = f.read(size)
            if len(data) < size or size % 38:
                raise Sf2Error("damaged preset list (phdr)")
            out = []
            for off in range(0, size - 38, 38):        # the last record is the terminal "EOP"
                name, prog, bank = struct.unpack_from("<20sHH", data, off)
                out.append({"bank": bank, "program": prog,
                            "name": name.split(b"\0", 1)[0].decode("latin-1").strip()})
            return out
        f.seek(size + (size & 1), os.SEEK_CUR)
        remaining -= size + (size & 1)
    raise Sf2Error("no preset list (phdr) found")


# ------------------------------------------------------------------ hot reload
class Watcher:
    """Notices when files change (mtime, size or inode), looking at the disk at most once per `every` s."""

    def __init__(self, paths, every=1.0):
        self.paths, self.every = list(paths), every
        self.next = 0.0
        self.seen = {p: self._sig(p) for p in self.paths}

    @staticmethod
    def _sig(path):
        try:
            st = os.stat(path)
            return (st.st_mtime_ns, st.st_size, st.st_ino)
        except OSError:
            return None

    def poll(self, force=False):
        now = time.monotonic()
        if not force and now < self.next:
            return []
        self.next = now + self.every
        changed = []
        for p in self.paths:
            s = self._sig(p)
            if s != self.seen[p]:
                self.seen[p] = s
                changed.append(p)
        return changed


# ------------------------------------------------------------------ control port (UDP on localhost)
class ControlPort:
    """The engine's side: listens on 127.0.0.1 for small JSON commands. Never blocks."""

    def __init__(self, port=CONTROL_PORT):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.sock.bind(("127.0.0.1", port))
        except OSError:
            self.sock.close()
            raise
        self.sock.setblocking(False)

    def poll(self):
        """[(command dict, reply address)] for every datagram waiting."""
        out = []
        while True:
            try:
                data, addr = self.sock.recvfrom(2048)
            except (BlockingIOError, InterruptedError):
                break
            except OSError:
                break
            try:
                msg = json.loads(data.decode("utf-8"))
            except ValueError:
                msg = None
            out.append((msg if isinstance(msg, dict) else {}, addr))
        return out

    def reply(self, addr, obj):
        try:
            self.sock.sendto(json.dumps(obj).encode("utf-8"), addr)
        except OSError:
            pass

    def close(self):
        self.sock.close()


def send_command(msg, port=CONTROL_PORT, timeout=1.5):
    """The web server's side: send one command and wait for the engine's answer.
    Raises TimeoutError if no engine answers."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.settimeout(timeout)
        s.sendto(json.dumps(msg).encode("utf-8"), ("127.0.0.1", port))
        try:
            data, _ = s.recvfrom(4096)
        except (socket.timeout, ConnectionResetError):       # Windows reports a closed UDP port as a reset
            raise TimeoutError("no engine answered on the control port")
        return json.loads(data.decode("utf-8"))
    finally:
        s.close()


def handle_command(msg, engine_preview, reload_now):
    """Shared command handling: returns the reply dict. engine_preview(i0) starts a preview of preset
    index i0 and returns a short description; reload_now() re-reads the files first."""
    if msg.get("cmd") != "preview":
        return {"ok": False, "error": "unknown command"}
    n = msg.get("preset")
    if not _is_int(n) or not 1 <= n <= N_PRESETS:
        return {"ok": False, "error": "preset must be 1-%d" % N_PRESETS}
    reload_now()
    return {"ok": True, "preset": n, "seconds": PREVIEW_SECONDS, "detail": engine_preview(n - 1)}
