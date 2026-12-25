"""Just enough of CircuitPython to run mushroom.py on a PC, on a fake clock."""
import builtins
import importlib.util
import math
import sys
import types

PERIOD = 1 << 29


class Stop(Exception):
    pass


class World:
    def __init__(self):
        self.ms = 0
        self.end = None
        self.adc = lambda ms: 0.5        # divider: reading on A1, 0..1
        self.period = lambda ms: None    # 555: period in us; None = no output
        self.midi = []                   # (ms, bytes)
        self.lines = []                  # everything printed
        self.has_pulseio = True
        self.pulsein = self.counter = None
        self.analog_pins = []

    def sleep(self, seconds):
        self.ms += max(1, int(round(seconds * 1000)))
        if self.end is not None and self.ms >= self.end:
            raise Stop


class PulseIn:
    """Edges come from world.period(ms); high and low are half a period each."""

    def __init__(self, world, pin, maxlen):
        world.pulsein = self
        self.world, self.pin, self.maxlen = world, pin, maxlen
        self.paused = False
        self.buf = []
        self.next_us = world.ms * 1000.0
        self.resumes = 0

    def _fill(self):
        now = self.world.ms * 1000.0
        while not self.paused and self.next_us < now:
            period = self.world.period(int(self.next_us // 1000))
            if period is None:
                self.next_us += 1000
                continue
            self.next_us += period / 2
            if self.next_us > now:
                self.next_us -= period / 2
                break
            self.buf.append(min(65535, int(round(period / 2))))
            del self.buf[:-self.maxlen]

    def __len__(self):
        self._fill()
        return len(self.buf)

    def __getitem__(self, i):
        return self.buf[i]

    def clear(self):
        self._fill()
        del self.buf[:]

    def pause(self):
        self._fill()
        self.paused = True

    def resume(self):
        self.paused = False
        self.resumes += 1
        self.next_us = self.world.ms * 1000.0


class Counter:
    def __init__(self, world, pin):
        world.counter = self
        self.world, self.pin = world, pin
        self.reset()

    def reset(self):
        self.t0 = self.world.ms

    @property
    def count(self):
        period = self.world.period(self.world.ms)
        return 0 if period is None else int((self.world.ms - self.t0) * 1000 / period)


def _module(name, **attrs):
    m = types.ModuleType(name)
    m.__dict__.update(attrs)
    return m


def load(world, path):
    """Import the mushroom.py at `path` against the fake hardware."""
    class AnalogIn:
        def __init__(self, pin):
            world.analog_pins.append(pin)

        value = property(lambda self: int(world.adc(world.ms) * 65535))

    class Button:
        value = False

        def __init__(self, pin):
            pass

        def switch_to_input(self, pull=None):
            pass

    class Pixels(list):
        def __init__(self, pin, n, **kw):
            super().__init__([(0, 0, 0)] * n)

        def fill(self, c):
            self[:] = [c] * len(self)

        def show(self):
            pass

    port = types.SimpleNamespace(write=lambda b: world.midi.append((world.ms, bytes(b))))
    fakes = {
        "board": _module("board", A1="A1", A2="A2", NEOPIXEL="NP", BUTTON_A="BA", BUTTON_B="BB"),
        "analogio": _module("analogio", AnalogIn=AnalogIn),
        "digitalio": _module("digitalio", DigitalInOut=Button, Pull=types.SimpleNamespace(DOWN=0)),
        "neopixel": _module("neopixel", NeoPixel=Pixels),
        "supervisor": _module("supervisor", ticks_ms=lambda: world.ms % PERIOD),
        "usb_midi": _module("usb_midi", ports=(None, port)),
        "microcontroller": _module("microcontroller", nvm=bytearray(2)),
        "pulseio": _module("pulseio",
                           PulseIn=lambda pin, maxlen=2: PulseIn(world, pin, maxlen))
        if world.has_pulseio else None,  # None makes `import pulseio` fail
        "countio": _module("countio", Counter=lambda pin, edge=None: Counter(world, pin),
                           Edge=types.SimpleNamespace(RISE=1)),
    }
    saved = {k: sys.modules.get(k) for k in fakes}
    sys.modules.update(fakes)
    try:
        spec = importlib.util.spec_from_file_location("mushroom_under_test", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        # pulseio/countio are imported later, inside Timer555
        for k, v in saved.items():
            if k not in ("pulseio", "countio"):
                if v is None:
                    del sys.modules[k]
                else:
                    sys.modules[k] = v
    mod.time = _module("time", sleep=world.sleep)
    mod.gc = _module("gc", collect=lambda: None, mem_free=lambda: 12345)
    mod.print = lambda *a: world.lines.append(" ".join(str(x) for x in a))
    return mod


def run(mod, world, ms, **kw):
    world.end = world.ms + ms
    try:
        mod.run(**kw)
    except Stop:
        pass


def divider_signal(ms):
    """A repeatable script: calm, touches, a lost contact, a short, recovery."""
    if 20000 <= ms < 24000:
        return 1.0
    if 28000 <= ms < 31000:
        return 0.0
    x = 0.55 + 0.01 * math.sin(ms / 3000.0) + 0.001 * math.sin(ms / 37.0)
    if 8000 <= ms % 11000 < 8600:
        x -= 0.09
    return x
