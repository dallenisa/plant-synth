"""Host tests for the board's sensor code:  python -m unittest discover -s tests -v"""
import json
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import fakes  # noqa: E402
import record_divider  # noqa: E402

SOURCE = os.path.join(HERE, "..", "mushroom.py")


def period_us(r2, r1=10000, c_nf=0.22):
    return 0.693 * (r1 + 2 * r2) * c_nf / 1000


class Maths(unittest.TestCase):
    def setUp(self):
        self.m = fakes.load(fakes.World(), SOURCE)

    def test_period_to_resistance(self):
        for r2 in (1e6, 4e6, 12e6, 50e6):
            self.assertAlmostEqual(self.m.period_to_r2(period_us(r2), 10000, 0.22), r2, delta=1)
        self.assertAlmostEqual(self.m.period_to_r2(period_us(4e6, 22000, 2.2), 22000, 2.2),
                               4e6, delta=1)
        self.assertEqual(self.m.period_to_r2(1.0, 10000, 0.22), 0.0)   # never negative


class Timer(unittest.TestCase):
    def make(self, r2=12e6, has_pulseio=True):
        self.world = fakes.World()
        self.world.has_pulseio = has_pulseio
        self.r2 = r2
        self.world.period = lambda ms: None if self.r2 is None else period_us(self.r2)
        self.m = fakes.load(self.world, SOURCE)
        self.timer = self.m.Timer555("A1", 10000, 0.22, 12000000)

    def read_for(self, ms, step=10):
        for _ in range(ms // step):
            self.world.ms += step
            x = self.timer.read()
        return x

    def test_reading(self):
        for r2 in (1e6, 4e6, 12e6, 50e6):
            self.make(r2)
            self.assertAlmostEqual(self.read_for(500), r2 / (r2 + 12e6), delta=0.001)
            self.assertAlmostEqual(self.timer.hz * period_us(r2) / 1e6, 1.0, delta=0.005)
        self.assertEqual(self.timer.how, "pulseio")

    def test_mismatched_high_and_low_in_either_order(self):
        for first, second in ((3000, 2000), (2000, 3000)):
            self.make()
            self.world.period = lambda ms: None
            self.world.pulsein.buf[:] = [first, second, first, second, first]
            self.world.ms = 10
            self.timer.read()
            self.assertAlmostEqual(self.timer.hz, 200)

    def test_open(self):
        self.make()
        self.assertEqual(self.timer.read(), 1.0)          # nothing yet
        self.read_for(500)
        self.r2 = None
        self.assertLess(self.read_for(150), 0.99)         # holds the last value
        self.assertEqual(self.read_for(150), 1.0)
        self.assertEqual(self.timer.hz, 0.0)
        self.r2 = 12e6
        self.assertAlmostEqual(self.read_for(100), 0.5, delta=0.001)

    def test_capped_pulse_is_open(self):
        self.make(500e6)
        self.assertEqual(self.read_for(1000), 1.0)

    def test_short(self):
        self.make()
        self.world.period = lambda ms: 12.0
        self.assertEqual(self.read_for(50), 0.0)
        self.assertTrue(self.world.pulsein.paused)        # no interrupt storm
        self.assertEqual(self.read_for(1000), 0.0)        # stays shorted between probes
        self.assertGreater(self.world.pulsein.resumes, 2)
        self.world.period = lambda ms: period_us(12e6)
        self.assertAlmostEqual(self.read_for(600), 0.5, delta=0.001)

    def test_restarts_after_pulseio_pauses_itself(self):
        self.make()
        self.read_for(100)
        self.world.pulsein.paused = True
        self.read_for(100)
        self.assertFalse(self.world.pulsein.paused)

    def test_countio_fallback(self):
        self.make(has_pulseio=False)
        self.assertEqual(self.timer.how, "countio")
        self.assertAlmostEqual(self.read_for(1600), 0.5, delta=0.02)
        self.r2 = None
        self.assertEqual(self.read_for(1200), 1.0)


class Run(unittest.TestCase):
    def test_555_mode_streams_the_reading_and_prints_status(self):
        world = fakes.World()
        world.period = lambda ms: period_us(12e6) if ms < 8000 else None
        m = fakes.load(world, SOURCE)
        fakes.run(m, world, 12000, SENSOR="555", SENSOR_PIN="A1",
                  TIMER_C_NF=0.22, R_REF=12000000)
        bends = [b[1] | b[2] << 7 for _, b in world.midi if b[0] == 0xEE]
        self.assertGreater(len(bends), 100)
        for v in bends[:100]:
            self.assertAlmostEqual(v / 16383, 0.5, delta=0.002)
        text = "\n".join(world.lines)
        self.assertIn("measured with pulseio", text)
        hz = float(re.search(r"555: ([\d.]+) Hz \| leaf ~\d+ kOhm", text).group(1))
        self.assertAlmostEqual(hz, 273, delta=1)
        self.assertIn("No contact", text)
        self.assertIn("555: 0.0 Hz | leaf open circuit", text)
        self.assertEqual(world.analog_pins, [])

    def test_divider_mode_is_unchanged(self):
        with open(os.path.join(HERE, "golden_divider.json")) as f:
            golden = json.load(f)
        self.assertEqual(record_divider.record(SOURCE), golden)                   # default
        self.assertEqual(record_divider.record(SOURCE, SENSOR="divider", SENSOR_PIN="A1",
                                               TIMER_R1=10000, TIMER_C_NF=0.22,
                                               R_REF=12000000), golden)

    def test_unknown_sensor(self):
        world = fakes.World()
        with self.assertRaises(ValueError):
            fakes.load(world, SOURCE).run(SENSOR="556")


if __name__ == "__main__":
    unittest.main()
