#!/usr/bin/env python3
"""
Plant / mushroom synth for Raspberry Pi 3: plays the Circuit Playground's MIDI
through FluidSynth and out of the Pi's headphone jack (or HDMI).

Per preset (presets.json, edited on the web page's Presets tab) the notes can also be snapped to a scale,
transposed and clamped, their velocity reshaped, the board's CC1 / CC11 sent to other controllers, or the
melody played as GM drums on channel 10. Without any of that the board's notes play as sent.

Presets -- switched with the Circuit Playground's buttons (A = next, B = previous). These are the
defaults; presets.json (edited from the web page, re-read about once a second) says what each one plays:
  1 Original    --melody / --drone General MIDI instruments (vibraphone + warm pad)
  2 Diatonic    crystal bowls, C D E F G A B C
  3 Pentatonic  Tibetan metal bowls, C D E G A
  4 Endocrine   crystal bowls, C# D# F# G# A#
  5 Chromatic   Tibetan metal bowls, all 12 notes
  6 Triad       crystal bowls on C E G, binaural drone (use headphones to hear the pulse)
The bowl sounds live in bowls.sf2, kept in the same folder as this script
(make it with make_bowls.py). Without it, General MIDI stand-ins are used.

One-time setup on Raspberry Pi OS:
    sudo apt install -y fluidsynth fluid-soundfont-gm python3-mido python3-rtmidi
    python3 -m venv --system-site-packages ~/mushroom
    ~/mushroom/bin/pip install pyfluidsynth

Run (Circuit Playground plugged into a Pi USB port):
    ~/mushroom/bin/python mushroom_synth.py -v --device plughw:CARD=Headphones --gain 1.5
    ~/mushroom/bin/python mushroom_synth.py --list          # show MIDI inputs

`aplay -l` lists sound cards; on a Pi 3 the 3.5 mm jack is CARD=Headphones.
If it's quiet: amixer -c Headphones sset PCM 100%  &&  sudo alsactl store

Handy General MIDI programs (0-based) for the Original preset: 8 celesta,
11 vibraphone, 12 marimba, 14 tubular bells, 46 harp, 108 kalimba,
88 new-age pad, 89 warm pad, 91 choir pad, 95 sweep pad.
"""
import argparse
import json
import os
import signal
import sys
import time
from collections import deque

import mido
import fluidsynth

import presets as pst

HERE = os.path.dirname(os.path.abspath(__file__))
MELODY, DRONE = 0, 1
PRESET_CH = 15          # the Circuit Playground sends its preset as a Program Change on channel 16

# Programs in bowls.sf2, and the General MIDI sounds used if it's missing
CRYSTAL, TIBETAN, CRYSTAL_DRONE, TIBETAN_DRONE, BINAURAL_DRONE = range(5)
GM_STAND_IN = {CRYSTAL: 98, TIBETAN: 14, CRYSTAL_DRONE: 92, TIBETAN_DRONE: 93, BINAURAL_DRONE: 94}

GM_STAND_IN_OTHER = 98      # for any other bowls.sf2 program number, if the SoundFont is missing

PREVIEW_PHRASE = [(0.0, 60), (0.45, 64), (0.9, 67), (1.35, 72)]      # a short rising phrase on the melody
PREVIEW_DRONE = 48                                                   # and a drone note under it

NOTE_NAMES = "C C# D D# E F F# G G# A A# B".split()


def note_name(n):
    return "%s%d" % (NOTE_NAMES[n % 12], n // 12 - 1)


def find_port(hint):
    for name in mido.get_input_names():
        low = name.lower()
        if hint.lower() in low and "through" not in low:
            return name
    return None


class SimpleMsg:
    """Just enough of a mido message for the preview phrase to go through the same code as real MIDI."""

    def __init__(self, type, channel, note=0, velocity=0):
        self.type, self.channel, self.note, self.velocity = type, channel, note, velocity


class Player:
    """Turns incoming MIDI into FluidSynth calls, switching sounds and routing per preset."""

    ACTIVITY = 20                          # notes remembered for the web page's MIDI activity strip

    def __init__(self, fs, gm, bowls, presets, verbose=False):
        self.fs, self.gm, self.bowls = fs, gm, bowls
        self.presets = presets
        self.verbose = verbose
        self.preset = None
        self.sig = None
        self.routing = None                   # the routing in force (the preset's classic.routing)
        self.bowl_sounds = False
        self.drone_on = True
        self.board_preset = 0                 # what the board last asked for
        self.preview_until = None
        self.timeline = []                    # (when, action) for the preview phrase
        self.held = {}                        # (input channel, input note) -> (output channel, output note)
        self.orphans = {}                     # the same, for notes already released by an all-notes-off
        self.notes_seen = deque(maxlen=self.ACTIVITY)
        self.cc_seen = {}
        self.changed = False                  # activity since the status file was last written

    # ---- sounds
    def _select(self, ch, spec):
        fs = self.fs
        if spec["font"] == "bowls" and self.bowls is None:
            fs.program_select(ch, self.gm, 0, GM_STAND_IN.get(spec["program"], GM_STAND_IN_OTHER))
        else:
            fs.program_select(ch, self.gm if spec["font"] == "gm" else self.bowls, spec["bank"], spec["program"])

    def _signature(self, n):
        c = self.presets[n]["classic"]
        return (c["melody"], c["drone"])

    def _routing(self, n):
        return pst.routing_of(self.presets[n])

    def _melody_ch(self, routing=None):
        r = routing or self.routing
        return pst.DRUM_CH if r is not None and r["drums"]["enabled"] else pst.MELODY_CH

    def set_preset(self, n, force=False):
        if (n == self.preset and not force) or not 0 <= n < len(self.presets):
            return
        p = self.presets[n]
        mel, dr = p["classic"]["melody"], p["classic"]["drone"]
        routing = self._routing(n)
        fs = self.fs
        chans = [MELODY, DRONE] + ([pst.DRUM_CH] if routing["drums"]["enabled"] or self._melody_ch() == pst.DRUM_CH else [])
        for ch in chans:
            fs.cc(ch, 123, 0)                 # let current notes ring out
        self._orphan_all()
        self._select(MELODY, mel)
        if dr is not None:
            self._select(DRONE, dr)
        self.drone_on = dr is not None
        self.bowl_sounds = mel["font"] == "bowls"
        self._apply_routing(routing, force_drums=True)
        self.preset = n
        self.sig = self._signature(n)
        print("Preset %d: %s" % (n + 1, p["name"]), flush=True)

    # ---- routing
    def _apply_routing(self, new, force_drums=False):
        """Make `new` the routing in force: the drum kit, pitch-bend range, and neutral values for controllers
        that stop being driven. Notes are handled elsewhere."""
        old, fs = self.routing, self.fs
        if new["drums"]["enabled"] and (force_drums or old is None or not old["drums"]["enabled"]
                                        or old["drums"]["kit_program"] != new["drums"]["kit_program"]):
            fs.program_select(pst.DRUM_CH, self.gm, 128, new["drums"]["kit_program"])
        for src, (src_ch, _) in pst.CC_SOURCES.items():
            m = new["cc_map"][src]
            out_ch = pst.DRONE_CH if src_ch == pst.DRONE_CH else self._melody_ch(new)
            was = old["cc_map"][src]["target"] if old else None
            was_ch = (pst.DRONE_CH if src_ch == pst.DRONE_CH else self._melody_ch(old)) if old else out_ch
            if m["target"] == "off":
                if src == "cc1":
                    fs.cc(out_ch, 1, 0)       # nothing drives vibrato: keep it off (bowls wobble otherwise)
                elif was not in (None, "off"):
                    self._neutral(was_ch, was)
            elif was not in (None, "off") and (was != m["target"] or was_ch != out_ch):
                self._neutral(was_ch, was)
            if m["target"] == "pitch_bend":   # the bend range in semitones (RPN 0), then back to "no RPN"
                for c, v in ((101, 0), (100, 0), (6, m["bend"]), (38, 0), (101, 127), (100, 127)):
                    fs.cc(out_ch, c, v)
        self.routing = new

    def _neutral(self, ch, target):
        if target == "pitch_bend":
            self.fs.pitch_bend(ch, 0)
        elif target in pst.CC_NEUTRAL:
            self.fs.cc(ch, pst.CC_TARGETS[target], pst.CC_NEUTRAL[target])

    def _orphan_all(self, channels=None):
        """All notes were just released with an all-notes-off: remember what they were so their note-offs
        still name the same output note."""
        for key in [k for k in self.held if channels is None or k[0] in channels]:
            self.orphans[key] = self.held.pop(key)

    def _reroute(self, new):
        """The routing of the playing preset changed while running."""
        old = self.routing
        notes_change = any(old[k] != new[k] for k in ("scale", "transpose", "melody_octave_range", "drums"))
        if notes_change:                      # held melody notes would otherwise stay on the old mapping
            for ch in {self._melody_ch(old), self._melody_ch(new)}:
                self.fs.cc(ch, 123, 0)
            self._orphan_all({MELODY})
        self._apply_routing(new)

    # ---- live changes
    def apply_presets(self, new):
        """New presets.json: re-select the current preset's instruments if they changed, and re-apply its
        routing if that changed (no restart, no stuck notes)."""
        self.presets = new
        if self.preset is None:
            return
        if self._signature(self.preset) != self.sig:
            self.set_preset(self.preset, force=True)
        elif self._routing(self.preset) != self.routing:
            self._reroute(self._routing(self.preset))

    def board_select(self, n):
        """A preset number from the board. It re-sends its preset every 5 s: that repeat is ignored
        while a preview plays; a different number is a real button press and ends the preview."""
        if self.preview_until is not None and n == self.board_preset:
            return
        self.preview_until = None
        self.timeline = []
        self.board_preset = n
        self.set_preset(n)

    def preview_phrase(self):
        """(seconds, note) pairs: a rising phrase, or on drums a run through the scale's degrees."""
        r = self.routing
        if r["drums"]["enabled"]:
            sc = r["scale"]
            pcs = [(sc["root"] + i) % 12 for i in sc["intervals"]] if sc else [0, 2, 4, 5, 7, 9, 11]
            degrees = (pcs * 2)[:max(len(r["drums"]["notes"]), 4) + 1]
            return [(0.25 * k, 60 + (pc - 60) % 12) for k, pc in enumerate(degrees)], 0.2
        return PREVIEW_PHRASE, 1.2

    def start_preview(self, n, now):
        n = max(0, min(len(self.presets) - 1, n))
        self.preview_until = now + pst.PREVIEW_SECONDS
        self.all_off()
        self.set_preset(n, force=True)
        t = time.monotonic()
        phrase, hold = self.preview_phrase()
        mel = pst.MELODY_CH
        self.timeline = [(t + 0.3 + dt, ("on", mel, note, 100)) for dt, note in phrase]
        self.timeline += [(t + 0.3 + dt + hold, ("off", mel, note, 0)) for dt, note in phrase]
        if self.drone_on:
            self.timeline += [(t + 0.3, ("on", DRONE, PREVIEW_DRONE, 90)), (t + 4.5, ("off", DRONE, PREVIEW_DRONE, 0))]
        return "preset %d: %s" % (n + 1, self.presets[n]["name"])

    def tick(self, now):
        mono = time.monotonic()
        due = [a for when, a in self.timeline if when <= mono]
        if due:
            self.timeline = [(w, a) for w, a in self.timeline if w > mono]
            for kind, ch, note, vel in due:
                self.handle(SimpleMsg("note_on" if kind == "on" else "note_off", ch, note, vel))
        if self.preview_until is not None and now >= self.preview_until:
            self.preview_until = None
            self.timeline = []
            self.all_off()
            self.set_preset(self.board_preset)

    # ---- notes and controllers
    def note_on(self, ch, note, vel):
        """A note from the board through the routing. Returns the velocity played."""
        if ch == MELODY:
            out_ch, out_note, out_vel = pst.route_note(note, vel, self.routing)
        else:
            out_ch, out_note, out_vel = ch, note, vel
        self.orphans.pop((ch, note), None)
        self.held[(ch, note)] = (out_ch, out_note)
        self.fs.noteon(out_ch, out_note, out_vel)
        self._seen(ch, note, out_ch, out_note, out_vel)
        return out_vel, out_ch, out_note

    def note_off(self, ch, note):
        """Release the note this input note produced, whatever the routing is now."""
        rec = self.held.pop((ch, note), None)
        if rec is not None:
            if rec not in self.held.values():           # another held input may share this output note
                self.fs.noteoff(*rec)
        else:
            rec = self.orphans.pop((ch, note), None)    # already released: say so again, harmlessly
            if rec is not None:
                if rec not in self.held.values():
                    self.fs.noteoff(*rec)
            elif ch != MELODY or pst.is_identity(self.routing):
                self.fs.noteoff(ch, note)               # never seen: as it always was
                rec = (ch, note)
        self.changed = True

    def control(self, ch, control, value):
        src = "cc1" if (ch, control) == pst.CC_SOURCES["cc1"] else "cc11" if (ch, control) == pst.CC_SOURCES["cc11"] else None
        if src is None:
            out_ch = self._melody_ch() if ch == MELODY else ch
            if control == 123:
                self._orphan_all({ch})
            self.fs.cc(out_ch, control, value)
            return
        m = self.routing["cc_map"][src]
        out_ch = self._melody_ch() if ch == MELODY else ch
        out = pst.scale_cc(value, m)
        if m["target"] == "pitch_bend":
            self.fs.pitch_bend(out_ch, pst.bend_value(out))
        elif m["target"] != "off":
            self.fs.cc(out_ch, pst.CC_TARGETS[m["target"]], out)
        self.cc_seen[control] = {"value": value, "out": None if m["target"] == "off" else out, "target": m["target"],
                                 "at": round(time.time(), 2)}
        self.changed = True

    def _seen(self, ch, note, out_ch, out_note, vel):
        """Remember a note that was played (not the releases) for the activity strip."""
        self.notes_seen.append({"ch": ch + 1, "note": note, "och": out_ch + 1, "out": out_note, "vel": vel,
                                "at": round(time.time(), 2)})
        self.changed = True

    def snapshot(self):
        """What the web page's MIDI activity strip shows (written into status.json)."""
        return {"engine": "classic", "preset": (self.preset or 0) + 1,
                "preset_name": self.presets[self.preset or 0]["name"],
                "midi": {"notes": list(self.notes_seen), "cc": {str(k): v for k, v in self.cc_seen.items()}},
                "live_reload": True, "timestamp": round(time.time(), 1)}

    def handle(self, msg):
        fs = self.fs
        if msg.type == "program_change" and msg.channel == PRESET_CH:
            self.board_select(msg.program)
        elif msg.type in ("note_on", "note_off", "control_change") and msg.channel == DRONE and not self.drone_on:
            return                             # this preset has no drone
        elif msg.type == "note_on" and msg.velocity > 0:
            vel, out_ch, out_note = self.note_on(msg.channel, msg.note, msg.velocity)
            if self.verbose:
                shown = note_name(msg.note) if out_note == msg.note else "%s>%s" % (note_name(msg.note), note_name(out_note))
                print("ch%d  %-4s vel %d" % (out_ch + 1, shown, vel))
        elif msg.type in ("note_on", "note_off"):
            self.note_off(msg.channel, msg.note)
        elif msg.type == "control_change":
            self.control(msg.channel, msg.control, msg.value)
        elif msg.type == "program_change":
            fs.program_change(msg.channel, msg.program)

    def all_off(self):
        for ch in range(16):
            self.fs.cc(ch, 123, 0)
        self._orphan_all()


def load_soundfonts(fs, gm_path, bowls_path):
    gm = fs.sfload(gm_path)
    if gm == -1:
        sys.exit("Couldn't load soundfont %s (sudo apt install fluid-soundfont-gm)" % gm_path)
    bowls = None
    if os.path.exists(bowls_path):
        bowls = fs.sfload(bowls_path)
        if bowls == -1:
            print("Couldn't load %s -- using General MIDI stand-ins for the bowls" % bowls_path)
            bowls = None
    else:
        print("%s not found -- using General MIDI stand-ins for the bowls" % bowls_path)
    return gm, bowls


def main():
    ap = argparse.ArgumentParser(description="Play plant/mushroom MIDI through FluidSynth")
    ap.add_argument("--soundfont", default="/usr/share/sounds/sf2/FluidR3_GM.sf2")
    ap.add_argument("--bowls", default=os.path.join(HERE, "bowls.sf2"),
                    help="singing-bowl SoundFont (default: bowls.sf2 next to this script)")
    ap.add_argument("--preset", type=int, default=1,
                    help="preset to use until the Circuit Playground reports its own (1-6)")
    ap.add_argument("--port", default="circuit",
                    help="part of the MIDI input name to look for (default: circuit)")
    ap.add_argument("--driver", default="alsa", help="alsa, pulseaudio, pipewire, ...")
    ap.add_argument("--device", default=None, help="audio device, e.g. plughw:CARD=Headphones")
    ap.add_argument("--presets", default=os.path.join(HERE, "presets.json"),
                    help="what each of the board's 6 presets sounds like (edited from the web page)")
    ap.add_argument("--status", default=os.path.join(HERE, "status.json"),
                    help="write a status snapshot (preset, recent notes and CCs) here; read by control_server.py")
    ap.add_argument("--control-port", type=int, default=pst.CONTROL_PORT,
                    help="UDP port on 127.0.0.1 for the web page's Preview (0 = off)")
    ap.add_argument("--melody", type=int, default=11,
                    help="GM program for the Original preset's melody (only if presets.json is missing)")
    ap.add_argument("--drone", type=int, default=89,
                    help="GM program for the Original preset's drone (only if presets.json is missing)")
    ap.add_argument("--gain", type=float, default=0.5)
    ap.add_argument("--list", action="store_true", help="list MIDI inputs and exit")
    ap.add_argument("-v", "--verbose", action="store_true", help="print notes as they play")
    args = ap.parse_args()

    if args.list:
        for name in mido.get_input_names():
            print(name)
        return

    # Let "systemctl stop" shut down cleanly (runs the finally: block below)
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))

    fs = fluidsynth.Synth(gain=args.gain)
    fs.start(driver=args.driver, device=args.device)
    if not getattr(fs, "audio_driver", True):
        # Exit with an error so a boot-time service retries until audio is ready
        sys.exit("Couldn't open audio (driver %s, device %s)" % (args.driver, args.device))
    gm, bowls = load_soundfonts(fs, args.soundfont, args.bowls)
    try:
        fs.set_reverb(0.85, 0.3, 0.9, 0.7)    # roomsize, damping, width, level
    except Exception:
        pass                                   # older pyfluidsynth: default reverb is fine

    presets, problem = pst.load(args.presets)
    if problem:
        print("presets: %s -- using the built-in presets" % problem, flush=True)
        presets = pst.defaults(args.melody, args.drone)
    player = Player(fs, gm, bowls, presets, args.verbose)
    first = max(1, min(len(presets), args.preset)) - 1
    player.board_preset = first
    player.set_preset(first)

    watch = pst.Watcher([args.presets])
    control = None
    if args.control_port:
        try:
            control = pst.ControlPort(args.control_port)
        except OSError as e:
            print("Preview port %d unavailable (%s) -- the web page can't preview" % (args.control_port, e), flush=True)

    def reload_files(force=False):
        if watch.poll(force):
            new, why = pst.load(args.presets)
            if why:
                print("presets: %s -- keeping the presets already playing" % why, flush=True)
            elif new != player.presets:
                player.apply_presets(new)
                print("Presets reloaded", flush=True)

    status_at = [0.0]

    def write_status():
        """status.json for the web page's MIDI activity strip: soon after new activity, else once a second."""
        if not args.status:
            return
        mono = time.monotonic()
        if mono - status_at[0] >= (0.4 if player.changed else 1.0):
            status_at[0] = mono
            player.changed = False
            snap = player.snapshot()
            snap["input"] = "live MIDI" if connected[0] else "waiting for the Circuit Playground"
            pst.write_status(args.status, snap)

    connected = [False]

    def housekeeping():
        """Hot reload of presets.json (about once a second) and the web page's Preview requests."""
        reload_files()
        now = time.monotonic()
        if control is not None:
            for msg, addr in control.poll():
                control.reply(addr, pst.handle_command(msg, lambda i: player.start_preview(i, now),
                                                       lambda: reload_files(True)))
        player.tick(now)
        write_status()

    waiting_said = False
    try:
        while True:
            name = find_port(args.port)
            if not name:
                if not waiting_said:
                    print("Waiting for a MIDI input matching %r... (inputs: %s)"
                          % (args.port, mido.get_input_names() or "none"))
                    waiting_said = True
                for _ in range(40):                # 2 s, but still serving reload / preview
                    housekeeping()
                    time.sleep(0.05)
                continue
            waiting_said = False
            print("Listening to", name)
            connected[0] = True
            with mido.open_input(name) as inport:
                last_check = time.monotonic()
                while True:
                    for msg in inport.iter_pending():
                        player.handle(msg)
                    housekeeping()
                    if time.monotonic() - last_check > 2:
                        last_check = time.monotonic()
                        if name not in mido.get_input_names():
                            print("Lost", name)
                            break
                    time.sleep(0.002)
            connected[0] = False
            player.all_off()
    except KeyboardInterrupt:
        pass
    finally:
        player.all_off()
        if control:
            control.close()
        fs.delete()


if __name__ == "__main__":
    main()
