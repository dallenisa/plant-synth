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
MATERIALS = ("metal", "crystal", "glass", "bronze", "wood")
FONTS = ("gm", "bowls")
MAX_COMPANIONS = 3
CONTROL_PORT = 9977             # UDP, 127.0.0.1 only: the running engine listens, the web page's Preview talks to it
PREVIEW_SECONDS = 20.0

# programs in bowls.sf2 (bank 0), see make_bowls.py
CRYSTAL, TIBETAN, CRYSTAL_DRONE, TIBETAN_DRONE, BINAURAL_DRONE = range(5)


# ------------------------------------------------------------------ classic engine routing (schema version 2)
VERSION = 2
MELODY_CH, DRONE_CH, DRUM_CH = 0, 1, 9          # 0-based MIDI channels: the board's melody / drone, and GM drums (10)

SCALES = [                                       # named scales offered by the page (the file stores root + intervals)
    {"id": "major", "name": "Major", "intervals": [0, 2, 4, 5, 7, 9, 11]},
    {"id": "minor", "name": "Natural minor", "intervals": [0, 2, 3, 5, 7, 8, 10]},
    {"id": "major_pentatonic", "name": "Major pentatonic", "intervals": [0, 2, 4, 7, 9]},
    {"id": "minor_pentatonic", "name": "Minor pentatonic", "intervals": [0, 3, 5, 7, 10]},
    {"id": "dorian", "name": "Dorian", "intervals": [0, 2, 3, 5, 7, 9, 10]},
    {"id": "mixolydian", "name": "Mixolydian", "intervals": [0, 2, 4, 5, 7, 9, 10]},
    {"id": "whole_tone", "name": "Whole tone", "intervals": [0, 2, 4, 6, 8, 10]},
    {"id": "blues", "name": "Blues", "intervals": [0, 3, 5, 6, 7, 10]},
    {"id": "chromatic", "name": "Chromatic", "intervals": list(range(12))},
]

CURVES = ("linear", "soft", "hard")
# what a CC from the board can be sent to (number = the MIDI CC it becomes; pitch_bend is not a CC)
CC_TARGETS = {"off": None, "vibrato": 1, "volume": 7, "expression": 11, "filter": 74, "reverb": 91,
              "chorus": 93, "pan": 10, "pitch_bend": "bend"}
CC_NEUTRAL = {"vibrato": 0, "volume": 100, "expression": 127, "filter": 64, "reverb": 40, "chorus": 0, "pan": 64}
CC_SOURCES = {"cc1": (MELODY_CH, 1), "cc11": (DRONE_CH, 11)}     # what the board sends: CC1 on the melody channel, CC11 on the drone's
DEFAULT_DRUM_NOTES = [36, 38, 42, 45, 47, 51, 49]               # kick, snare, closed hat, low tom, mid tom, ride, crash
DRUM_KITS = [(0, "Standard"), (8, "Room"), (16, "Power"), (24, "Electronic"), (25, "TR-808"), (32, "Jazz"),
             (40, "Brush"), (48, "Orchestra"), (56, "SFX")]      # GM drum-kit programs in bank 128
DRUM_NAMES = {
    27: "High Q", 28: "Slap", 29: "Scratch Push", 30: "Scratch Pull", 31: "Sticks", 32: "Square Click",
    33: "Metronome Click", 34: "Metronome Bell", 35: "Acoustic Bass Drum", 36: "Bass Drum 1", 37: "Side Stick",
    38: "Acoustic Snare", 39: "Hand Clap", 40: "Electric Snare", 41: "Low Floor Tom", 42: "Closed Hi-Hat",
    43: "High Floor Tom", 44: "Pedal Hi-Hat", 45: "Low Tom", 46: "Open Hi-Hat", 47: "Low-Mid Tom",
    48: "Hi-Mid Tom", 49: "Crash Cymbal 1", 50: "High Tom", 51: "Ride Cymbal 1", 52: "Chinese Cymbal",
    53: "Ride Bell", 54: "Tambourine", 55: "Splash Cymbal", 56: "Cowbell", 57: "Crash Cymbal 2", 58: "Vibraslap",
    59: "Ride Cymbal 2", 60: "Hi Bongo", 61: "Low Bongo", 62: "Mute Hi Conga", 63: "Open Hi Conga",
    64: "Low Conga", 65: "High Timbale", 66: "Low Timbale", 67: "High Agogo", 68: "Low Agogo", 69: "Cabasa",
    70: "Maracas", 71: "Short Whistle", 72: "Long Whistle", 73: "Short Guiro", 74: "Long Guiro", 75: "Claves",
    76: "Hi Wood Block", 77: "Low Wood Block", 78: "Mute Cuica", 79: "Open Cuica", 80: "Mute Triangle",
    81: "Open Triangle", 82: "Shaker", 83: "Jingle Bell", 84: "Bell Tree", 85: "Castanets", 86: "Mute Surdo",
    87: "Open Surdo",
}
MAX_DRUM_NOTES = 12


def default_routing(melody_font="gm"):
    """The routing that reproduces the sound from before routing existed: the board's notes as sent;
    CC1 -> vibrato (off for bowl sounds, which wobble); CC11 -> expression; for bowl sounds the melody
    velocity is lifted to 60-127 so soft notes stay audible."""
    bowls = melody_font == "bowls"
    return {
        "scale": None,
        "transpose": 0,
        "melody_octave_range": None,
        "velocity": {"min": 60 if bowls else 0, "max": 127, "curve": "linear"},
        "cc_map": {
            "cc1": {"target": "off" if bowls else "vibrato", "min": 0, "max": 127, "invert": False, "bend": 2},
            "cc11": {"target": "expression", "min": 0, "max": 127, "invert": False, "bend": 2},
        },
        "drums": {"enabled": False, "kit_program": 0, "notes": list(DEFAULT_DRUM_NOTES)},
    }


def routing_of(preset):
    """A preset's routing, with the defaults if it has none (a version 1 preset)."""
    c = preset["classic"]
    return c.get("routing") or default_routing(c["melody"]["font"])


# ---- the routing maths (pure functions, used by the engine and tested on their own)
def snap_to_scale(note, root, intervals):
    """The nearest note of the scale (root = pitch class 0-11, intervals = semitones above the root), staying
    inside MIDI notes 0-127; a note exactly between two scale notes goes down. Any note, any octave."""
    pcs = {(root + i) % 12 for i in intervals}
    if not pcs:
        return note
    for d in range(0, 13):
        if note - d >= 0 and (note - d) % 12 in pcs:
            return note - d
        if note + d <= 127 and (note + d) % 12 in pcs:
            return note + d
    return note


def scale_degree(note, scale):
    """Index (0 = the root) of a scale note among the scale's notes, by pitch class. With no scale the
    pitch class itself (C = 0 ... B = 11). The note should already have been snapped."""
    if scale is None:
        return note % 12
    order = sorted(scale["intervals"])
    rel = (note - scale["root"]) % 12
    return order.index(rel) if rel in order else min(range(len(order)), key=lambda k: abs(order[k] - rel))


def fit_range(note, low, high):
    """Move a note by whole octaves into low..high (keeping its pitch class); if the range is shorter than
    an octave and has no such note, the nearest bound."""
    while note > high and note - 12 >= low:
        note -= 12
    while note < low and note + 12 <= high:
        note += 12
    return max(low, min(high, note))


def velocity_out(vel, v):
    """Melody velocity (1-127) through the preset's {min, max, curve}. linear with 0-127 is exactly the identity,
    and linear with 60-127 is exactly the old bowl rule 60 + vel * 67 // 127."""
    lo, hi = v["min"], v["max"]
    if v["curve"] == "linear":
        out = lo + vel * (hi - lo) // 127
    else:
        x = vel / 127.0
        x = x ** (0.6 if v["curve"] == "soft" else 1.6)       # soft: quiet playing gets louder; hard: needs a firmer touch
        out = lo + int((hi - lo) * x + 0.5)
    return max(1, min(127, out))


def route_note(note, vel, routing):
    """A melody note through the routing. Returns (channel, note, velocity), 0-based channel."""
    v = velocity_out(vel, routing["velocity"])
    scale = routing["scale"]
    if scale is not None:
        note = snap_to_scale(note, scale["root"], scale["intervals"])
    d = routing["drums"]
    if d["enabled"]:
        return DRUM_CH, d["notes"][scale_degree(note, scale) % len(d["notes"])], v
    note += routing["transpose"]
    r = routing["melody_octave_range"]
    if r is not None:
        note = fit_range(note, r["low"], r["high"])
    return MELODY_CH, max(0, min(127, note)), v


def is_identity(routing):
    """True if melody notes pass through unchanged (velocity and CCs don't count)."""
    return (routing["scale"] is None and routing["transpose"] == 0 and routing["melody_octave_range"] is None
            and not routing["drums"]["enabled"])


def scale_cc(value, m):
    """A CC value 0-127 through {min, max, invert}: 0..127 maps onto min..max (invert flips it first)."""
    if m["invert"]:
        value = 127 - value
    return max(0, min(127, int(round(m["min"] + value * (m["max"] - m["min"]) / 127.0))))


def bend_value(out, semitones=None):
    """A 0-127 value as a signed 14-bit pitch bend: 64 is no bend, 0 / 127 the extremes."""
    return max(-8192, min(8191, (out - 64) * 8192 // 64))


# ------------------------------------------------------------------ defaults
def _bowl(material, pitch_class, companions, binaural):
    return {"material": material, "pitch_class": pitch_class, "companions": list(companions), "binaural": binaural}


def _inst(font, program, bank=0):
    return {"font": font, "bank": bank, "program": program}


def _with_routing(presets):
    for p in presets:
        p["classic"]["routing"] = default_routing(p["classic"]["melody"]["font"])
    return presets


def defaults(melody=11, drone=89):
    """The built-in presets: the same sounds the two engines had hard-coded before presets.json existed.
    `melody` / `drone` are the General MIDI programs of preset 1's classic sound (vibraphone, warm pad)."""
    return _with_routing(copy.deepcopy([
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
    ]))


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


def _int_in(v, lo, hi):
    return _is_int(v) and lo <= v <= hi


def _routing(obj, where, errs, font):
    """Validate a classic.routing block. Missing parts take their defaults. Returns the full block or None."""
    base = default_routing(font)
    n0 = len(errs)
    if not isinstance(obj, dict):
        errs.append("%s: must be an object" % where)
        return None
    _keys(obj, where, (), errs, optional=tuple(base))
    out = copy.deepcopy(base)
    if "scale" in obj:
        sc = obj["scale"]
        if sc is None:
            out["scale"] = None
        elif _keys(sc, where + ".scale", ("root", "intervals"), errs):
            ok = True
            if not _int_in(sc["root"], 0, 11):
                errs.append("%s.scale.root: must be a whole number 0-11 (0 = C)" % where)
                ok = False
            iv = sc["intervals"]
            if (not isinstance(iv, list) or not 1 <= len(iv) <= 12 or not all(_int_in(i, 0, 11) for i in iv)
                    or len(set(iv)) != len(iv)):
                errs.append("%s.scale.intervals: must be 1-12 different semitone numbers 0-11" % where)
                ok = False
            if ok:
                out["scale"] = {"root": sc["root"], "intervals": sorted(iv)}
    if "transpose" in obj:
        if not _int_in(obj["transpose"], -24, 24):
            errs.append("%s.transpose: must be a whole number of semitones -24 to 24" % where)
        else:
            out["transpose"] = obj["transpose"]
    if "melody_octave_range" in obj:
        r = obj["melody_octave_range"]
        if r is None:
            out["melody_octave_range"] = None
        elif _keys(r, where + ".melody_octave_range", ("low", "high"), errs):
            if not (_int_in(r["low"], 0, 127) and _int_in(r["high"], 0, 127)):
                errs.append("%s.melody_octave_range: low and high must be MIDI notes 0-127" % where)
            elif r["low"] > r["high"]:
                errs.append("%s.melody_octave_range: low must not be above high" % where)
            else:
                out["melody_octave_range"] = {"low": r["low"], "high": r["high"]}
    if "velocity" in obj:
        v = obj["velocity"]
        if _keys(v, where + ".velocity", ("min", "max", "curve"), errs):
            if not (_int_in(v["min"], 0, 127) and _int_in(v["max"], 0, 127)):
                errs.append("%s.velocity: min and max must be whole numbers 0-127" % where)
            elif v["min"] > v["max"]:
                errs.append("%s.velocity: min must not be above max" % where)
            elif v["curve"] not in CURVES:
                errs.append('%s.velocity.curve: must be "linear", "soft" or "hard"' % where)
            else:
                out["velocity"] = {"min": v["min"], "max": v["max"], "curve": v["curve"]}
    if "cc_map" in obj:
        cm = obj["cc_map"]
        if _keys(cm, where + ".cc_map", (), errs, optional=tuple(CC_SOURCES)):
            for src in CC_SOURCES:
                if src not in cm:
                    continue
                w = "%s.cc_map.%s" % (where, src)
                m = cm[src]
                if not _keys(m, w, ("target",), errs, optional=("min", "max", "invert", "bend")):
                    continue
                cur = dict(out["cc_map"][src], **{k: m[k] for k in m if k != "target"})
                cur["target"] = m["target"]
                bad = False
                if m["target"] not in CC_TARGETS:
                    errs.append("%s.target: must be one of %s" % (w, ", ".join(CC_TARGETS)))
                    bad = True
                if not (_int_in(cur["min"], 0, 127) and _int_in(cur["max"], 0, 127)):
                    errs.append("%s: min and max must be whole numbers 0-127" % w)
                    bad = True
                if not isinstance(cur["invert"], bool):
                    errs.append("%s.invert: must be true or false" % w)
                    bad = True
                if not _int_in(cur["bend"], 1, 12):
                    errs.append("%s.bend: pitch bend range must be 1-12 semitones" % w)
                    bad = True
                if not bad:
                    out["cc_map"][src] = {"target": cur["target"], "min": cur["min"], "max": cur["max"],
                                          "invert": cur["invert"], "bend": cur["bend"]}
    if "drums" in obj:
        d = obj["drums"]
        if _keys(d, where + ".drums", (), errs, optional=("enabled", "kit_program", "notes")):
            cur = dict(out["drums"], **d)
            if not isinstance(cur["enabled"], bool):
                errs.append("%s.drums.enabled: must be true or false" % where)
            elif not _int_in(cur["kit_program"], 0, 127):
                errs.append("%s.drums.kit_program: must be a GM drum-kit program 0-127 (0 = Standard)" % where)
            elif (not isinstance(cur["notes"], list) or not 1 <= len(cur["notes"]) <= MAX_DRUM_NOTES
                  or not all(_int_in(n, 0, 127) for n in cur["notes"])):
                errs.append("%s.drums.notes: must be 1-%d GM drum note numbers (0-127)" % (where, MAX_DRUM_NOTES))
            else:
                out["drums"] = {"enabled": cur["enabled"], "kit_program": cur["kit_program"], "notes": list(cur["notes"])}
    return out if len(errs) == n0 else None


def validate(data):
    """Check a parsed presets document ({"version": 2, "presets": [six presets]}); version 1 files (no routing) load too.
    Returns the cleaned list of six presets, or raises PresetError listing every problem."""
    errs = []
    if not isinstance(data, dict):
        raise PresetError(["the file must contain a JSON object with a \"presets\" list"])
    for k in data:
        if k not in ("version", "presets"):
            errs.append("unknown top-level key %r" % k)
    version = data.get("version", VERSION)
    if version not in (1, 2):
        errs.append("version: only versions 1 and 2 are understood")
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
                errs.append("%s.bowl.material: must be %s" % (w, ', '.join('"%s"' % m for m in MATERIALS[:-1]) + ' or "%s"' % MATERIALS[-1]))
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
        routing = None
        if _keys(classic, w + ".classic", ("melody", "drone"), errs, optional=("routing",)):
            mel = _instrument(classic["melody"], w + ".classic.melody", errs, False)
            drone = _instrument(classic["drone"], w + ".classic.drone", errs, True)
            font = mel["font"] if mel else "gm"
            if "routing" in classic:
                if version < 2:
                    errs.append('%s.classic.routing: needs "version": 2 at the top of the file' % w)
                else:
                    routing = _routing(classic["routing"], w + ".classic.routing", errs, font)
            else:
                routing = default_routing(font)
        p = dict(p, _routing=routing)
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
                        "drone": None if c["drone"] is None else {k: c["drone"][k] for k in ("font", "bank", "program")},
                        "routing": p["_routing"]},
        })
    return clean


def document(presets):
    return {"version": VERSION, "presets": presets}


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


def write_status(path, data):
    """Write a status JSON atomically (temp file, then rename). A convenience: never raises."""
    tmp = path + ".tmp"
    try:
        with open(tmp, "w") as f:
            json.dump(data, f)
        os.replace(tmp, path)
    except OSError:
        pass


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
