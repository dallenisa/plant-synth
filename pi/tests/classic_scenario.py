"""A fixed script of MIDI messages and preset changes played into mushroom_synth.Player, recording every
FluidSynth call. tests/golden_v1_calls.json holds what the classic engine did (before routing existed)
for this script; test_routing.py checks that a v1 presets.json still gives exactly those calls."""
import types
from unittest import mock


class FakeSynth:
    def __init__(self):
        self.log = []

    def __getattr__(self, name):
        def call(*a):
            self.log.append([name] + list(a))
        return call


def msg(type, **kw):
    return types.SimpleNamespace(type=type, **kw)


def note_on(ch, note, vel):
    return msg("note_on", channel=ch, note=note, velocity=vel)


def note_off(ch, note):
    return msg("note_off", channel=ch, note=note, velocity=0)


def cc(ch, control, value):
    return msg("control_change", channel=ch, control=control, value=value)


def preset(n):
    return msg("program_change", channel=15, program=n)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def v1_copy(q):
    """A preset as a version 1 file has it: no routing block (the engine derives it from the melody's font)."""
    c = dict(q["classic"])
    c.pop("routing", None)
    return dict(q, classic=c)


def run(ms, presets, bowls=7):
    """Play the script; returns the list of synth calls."""
    fs = FakeSynth()
    clock = Clock()
    with mock.patch.object(ms.time, "monotonic", clock):
        p = ms.Player(fs, 1, bowls, presets)
        p.set_preset(0)
        script = [
            # preset 1 (GM vibraphone + pad): notes, CCs, odd messages
            note_on(0, 60, 100), note_on(0, 64, 1), note_on(0, 67, 127), note_on(1, 48, 64),
            cc(0, 1, 0), cc(0, 1, 50), cc(0, 1, 127), cc(1, 11, 0), cc(1, 11, 64), cc(1, 11, 127),
            cc(0, 7, 100), cc(1, 64, 127), note_on(0, 60, 0), note_off(0, 64), note_off(1, 48),
            note_off(0, 99), note_on(0, 62, 80), note_on(0, 62, 90), note_off(0, 62), note_off(0, 62),
            msg("program_change", channel=5, program=17), msg("clock"), msg("pitchwheel", channel=14, pitch=100),
            cc(0, 123, 0), note_off(0, 67),
            # a note held across a preset change, released afterwards
            note_on(0, 72, 100), note_on(1, 40, 90), preset(1), cc(0, 1, 30), cc(1, 11, 70),
            note_on(0, 55, 1), note_on(0, 65, 64), note_off(0, 72), note_off(1, 40), note_off(0, 55),
            preset(1), preset(2), cc(0, 1, 99), note_on(0, 50, 120), note_off(0, 50),
            preset(5), note_on(1, 36, 80), note_off(1, 36), cc(1, 11, 100),
            preset(0), note_on(0, 69, 110), preset(3), note_off(0, 69), preset(4),
        ]
        for m in script:
            p.handle(m)
        p.all_off()
        # a preview: the phrase is played on a fake clock
        p.board_select(1)
        p.start_preview(3, now=10.0)
        for i in range(1, 80):
            clock.t += 0.1
            p.tick(10.0 + i * 0.1)
        p.board_select(1)                       # the board's repeat, ignored during a preview
        p.board_select(4)                       # a real press ends it
        p.tick(100.0)
        # editing presets while running: instruments of another preset, then of the playing one
        new = [v1_copy(q) for q in p.presets]
        new[2]["classic"]["melody"] = {"font": "gm", "bank": 0, "program": 46}
        p.apply_presets(new)
        new = [v1_copy(q) for q in new]
        new[4]["classic"]["melody"] = {"font": "gm", "bank": 128, "program": 0}
        new[4]["classic"]["drone"] = None
        p.apply_presets(new)
        p.handle(note_on(1, 40, 90))            # no drone now
        p.handle(note_on(0, 60, 100))
        p.handle(note_off(0, 60))
        p.handle(preset(3))
        p.handle(note_on(0, 61, 100))
    return fs.log


def run_all(ms, defaults):
    return {"bowls": run(ms, defaults(), 7), "no_bowls": run(ms, defaults(), None)}
