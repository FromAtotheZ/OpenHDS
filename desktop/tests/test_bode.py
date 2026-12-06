"""The Bode page's arithmetic, with no window: the log grid, the single-bin DFT at the frequency
played, gain and phase of CH2 against CH1, the flag for a CH2 too weak for a phase, complex averaging,
the -3 dB corners, the notch or centre and the margins - on exact responses of known circuits; and
the simulated scope's circuit between the generator and CH2 (scopelink.sim, scopeapp.simbench)."""
import cmath
import math
import unittest

import helpers  # noqa: F401  (puts desktop/ on the import path)
import numpy as np

from scopeapp import bode, simbench
from scopeapp.capture import Capture
from scopelink import sim as simscope

RC = (1000.0, 159.1549e-9)                              # 1 kOhm, 159 nF: the corner at 1 kHz
FC = 1 / (2 * math.pi * RC[0] * RC[1])
LOOP = (10.0, (100.0, 1e3, 1e4))                        # 20 dB and three poles: fc 780 Hz, PM 54.9 deg, GM 21.7 dB


def exact(response, freqs, v1=1.0):
    """Points as an ideal measurement of `response` would give them."""
    return [bode.Point(f, complex(response(f)), v1, v1 * abs(response(f)), 1) for f in freqs]


def sine_codes(n, rate, freq, amp_codes, phase=0.0, offset=0.0, noise=0.0, seed=1):
    t = np.arange(n) / rate
    rng = np.random.default_rng(seed)
    x = offset + amp_codes * np.cos(2 * math.pi * freq * t + phase) + rng.normal(0, noise, n) if noise else \
        offset + amp_codes * np.cos(2 * math.pi * freq * t + phase)
    return np.clip(np.round(x), -128, 127).astype(np.int8)


class Grid(unittest.TestCase):
    def test_log_spaced_from_start_to_stop(self):
        g = bode.grid(10.0, 1e5, 41)
        self.assertEqual(len(g), 41)
        self.assertAlmostEqual(g[0], 10.0)
        self.assertAlmostEqual(g[-1], 1e5)
        ratios = g[1:] / g[:-1]
        self.assertTrue(np.allclose(ratios, ratios[0]))
        self.assertAlmostEqual(g[10], 100.0)              # ten points a decade
        self.assertEqual(list(bode.grid(50.0, 50.0, 5)), [50.0])

    def test_the_settings_are_checked(self):
        s = bode.Settings()
        self.assertEqual((s.start, s.stop, s.points, s.amplitude, s.repeats), (10.0, 100e3, 31, 1.0, 1))
        self.assertEqual(bode.Settings(start=10, stop=1e5, points=31).problem(), "")
        self.assertIn("lower", bode.Settings(start=1e5, stop=10).problem())
        self.assertIn("0.1 Hz", bode.Settings(start=0.01).problem())
        self.assertIn("25 MHz", bode.Settings(stop=30e6).problem())
        self.assertIn("points", bode.Settings(points=1).problem())
        self.assertIn("points", bode.Settings(points=500).problem())
        self.assertIn("repeats", bode.Settings(repeats=0).problem())
        self.assertIn("repeats", bode.Settings(repeats=17).problem())


class SingleBin(unittest.TestCase):
    def test_amplitude_and_phase_at_a_frequency_that_is_no_bin(self):
        rate, f = 1e6, 1037.3                           # 4000 samples: 4.149 periods would be no bin of an FFT
        t = np.arange(8000) / rate
        for amp, phase in ((1.0, 0.0), (0.25, -1.0), (2.0, 2.5)):
            c = bode.tone(0.3 + amp * np.cos(2 * math.pi * f * t + phase), rate, f)
            self.assertAlmostEqual(abs(c), amp, delta=amp * 2e-3)
            self.assertAlmostEqual(cmath.phase(c), phase, delta=2e-3)

    def test_gain_and_phase_of_a_capture(self):
        rate, f = 1e6, 2500.0                           # 8000 samples at 1 MSa/s: 20 periods
        ch1 = sine_codes(8000, rate, f, 80, noise=0.6)
        ch2 = sine_codes(8000, rate, f, 40, phase=-math.pi / 4, offset=-10, noise=0.6, seed=2)
        cap = Capture.from_codes(ch1, ch2, sample_rate=rate, scale=1.0, offset=0)
        m = bode.measure(cap, f)
        self.assertAlmostEqual(20 * math.log10(abs(m.h)), -6.02, delta=0.05)
        self.assertAlmostEqual(math.degrees(cmath.phase(m.h)), -45.0, delta=0.5)
        self.assertAlmostEqual(m.v1, 2 * 80 / 25, delta=0.02)            # Vpp at 1 V/div
        self.assertAlmostEqual(m.v2, 2 * 40 / 25, delta=0.02)
        self.assertFalse(m.weak)
        self.assertEqual(m.clipped, (False, False))

    def test_a_ch2_too_weak_for_a_phase(self):
        rate, f = 1e6, 2500.0
        ch1 = sine_codes(8000, rate, f, 80, noise=0.6)
        for amp_codes in (1.2, 0.0):                    # under 2 codes peak, and nothing at all
            ch2 = sine_codes(8000, rate, f, amp_codes, noise=0.6, seed=3)
            m = bode.measure(Capture.from_codes(ch1, ch2, sample_rate=rate, scale=1.0, offset=0), f)
            self.assertTrue(m.weak, amp_codes)
            p = bode.Point(f, m.h, m.v1, m.v2, 1, weak=True)
            self.assertIsNone(p.phase)
            self.assertTrue(math.isfinite(p.gain) or amp_codes == 0.0)

    def test_clipping_and_a_trace_that_is_too_small_are_seen(self):
        rate, f = 1e6, 2500.0
        big = sine_codes(8000, rate, f, 140)            # beyond the codes: flat tops
        small = sine_codes(8000, rate, f, 20)
        m = bode.measure(Capture.from_codes(big, small, sample_rate=rate, scale=1.0, offset=0), f)
        self.assertEqual(m.clipped, (True, False))
        self.assertEqual(bode.range_step(big[:7968]), +1)                # a bigger V/div
        self.assertEqual(bode.range_step(small[:7968]), -1)              # a smaller one
        self.assertEqual(bode.range_step(sine_codes(8000, rate, f, 80)), 0)
        self.assertEqual(bode.range_step(sine_codes(8000, rate, f, 25, offset=-58), zero=-58), 0)     # it would run off
        self.assertEqual(bode.range_step(sine_codes(8000, rate, f, 10, offset=-58), zero=-58), -1)

    def test_the_next_v_per_div(self):
        steps = (0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1.0, 2.0, 5.0, 10.0)
        rate, f = 1e6, 2500.0
        self.assertEqual(bode.next_vdiv(sine_codes(8000, rate, f, 140), 0, steps, 6), 8)     # ran off: two up
        self.assertEqual(bode.next_vdiv(sine_codes(8000, rate, f, 140), 0, steps, 9), 9)
        self.assertEqual(bode.next_vdiv(sine_codes(8000, rate, f, 80), 0, steps, 6), 6)
        self.assertEqual(bode.next_vdiv(sine_codes(8000, rate, f, 10), 0, steps, 6), 3)      # x 10: 100 codes
        self.assertEqual(bode.next_vdiv(sine_codes(8000, rate, f, 2), 0, steps, 6), 1)       # x 50: 100 codes

    def test_complex_averaging(self):
        shots = [bode.Shot(cmath.rect(0.5, math.radians(a)), 1.0, 0.5, False, (False, False)) for a in (-40, -45, -50)]
        p = bode.average(1000.0, shots)
        self.assertAlmostEqual(p.phase, -45.0, delta=1e-9)
        self.assertAlmostEqual(abs(p.h), 0.5 * (1 + 2 * math.cos(math.radians(5))) / 3, delta=1e-9)
        self.assertEqual((p.repeats, p.weak), (3, False))
        self.assertTrue(bode.average(1000.0, shots[:2] + [shots[2]._replace(weak=True)]).weak is False)
        self.assertTrue(bode.average(1000.0, [s._replace(weak=True) for s in shots]).weak)


class Figures(unittest.TestCase):
    def test_rc_low_pass_corner(self):
        a = bode.analyse(exact(simbench.rc_lowpass(*RC), bode.grid(10, 1e5, 31)))
        self.assertAlmostEqual(a.f2, FC, delta=FC * 0.01)
        self.assertIsNone(a.f1)
        self.assertIsNone(a.notch)
        self.assertIsNone(a.centre)
        self.assertAlmostEqual(a.reference, 0.0, delta=0.01)
        self.assertIsNone(a.phase_margin)               # it never rises over 0 dB
        self.assertIsNone(a.gain_margin)                # nor reaches -180 deg

    def test_rc_high_pass_corner(self):
        a = bode.analyse(exact(simbench.rc_highpass(*RC), bode.grid(10, 1e5, 31)))
        self.assertAlmostEqual(a.f1, FC, delta=FC * 0.01)
        self.assertIsNone(a.f2)

    def test_twin_t_notch_and_its_edges(self):
        f0 = 1000.0
        a = bode.analyse(exact(simbench.twin_t(f0), bode.grid(10, 1e5, 41)))
        self.assertAlmostEqual(a.notch, f0, delta=f0 * 0.01)
        self.assertLess(a.notch_depth, -30.0)
        self.assertAlmostEqual(a.f1, f0 * (math.sqrt(5) - 2), delta=f0 * (math.sqrt(5) - 2) * 0.02)
        self.assertAlmostEqual(a.f2, f0 * (math.sqrt(5) + 2), delta=f0 * (math.sqrt(5) + 2) * 0.02)
        self.assertIsNone(a.centre)

    def test_band_pass_centre(self):
        lo, hi = simbench.rc_highpass(1000.0, 1.59155e-6), simbench.rc_lowpass(1000.0, 15.9155e-9)     # 100 Hz, 10 kHz
        a = bode.analyse(exact(lambda f: lo(f) * hi(f), bode.grid(10, 1e5, 41)))
        self.assertAlmostEqual(a.f1, 100.0, delta=2.0)
        self.assertAlmostEqual(a.f2, 10e3, delta=200.0)
        self.assertAlmostEqual(a.centre, 1000.0, delta=20.0)            # the geometric middle of f1 and f2
        self.assertIsNone(a.notch)

    def test_gain_and_phase_margins(self):
        a = bode.analyse(exact(simbench.loop_gain(*LOOP), bode.grid(10, 1e5, 41)))
        self.assertAlmostEqual(a.crossover, 779.8, delta=779.8 * 0.02)
        self.assertAlmostEqual(a.phase_margin, 54.9, delta=1.0)
        self.assertAlmostEqual(a.phase_crossover, 3331.7, delta=3331.7 * 0.02)
        self.assertAlmostEqual(a.gain_margin, 21.7, delta=0.3)

    def test_points_without_a_figure_are_left_out(self):
        points = exact(simbench.rc_lowpass(*RC), bode.grid(10, 1e5, 31))
        points[3] = bode.Point(points[3].freq, None, None, None, 0, note="no trigger")
        points[5] = bode.Point(points[5].freq, points[5].h, 1.0, 0.0, 1, weak=True)
        a = bode.analyse(points)
        self.assertAlmostEqual(a.f2, FC, delta=FC * 0.01)
        self.assertIsNone(points[3].gain)
        self.assertIsNone(bode.analyse([]).f2)

    def test_the_figures_in_words(self):
        a = bode.analyse(exact(simbench.twin_t(1000.0), bode.grid(10, 1e5, 41)))
        words = a.words()
        self.assertTrue(any(w.startswith("notch f0 ") for w in words), words)
        self.assertTrue(any(w.startswith("f1 −3 dB ") for w in words), words)


class SimulatedCircuit(unittest.TestCase):
    def capture(self, sim, freq, amp=1.0, scale=0.2):
        """CH1 and CH2 of the simulator as the app would read them, without a link: the generator on."""
        g = sim.s["gen"]
        g.update(freq=freq, period=1 / freq, amp=amp, out="ON")
        for c in sim.s["ch"]:
            c.update(offset=0, probe="1X", idx=4 + [0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1.0].index(scale))
        tb = next(k for k, s in enumerate(simscope.TB_SECONDS) if 12 * s >= 8 / freq)
        sim.s.update(tb=tb, depth="8K", stopped=True, trig_src="CH1", trig_edge="RISe")
        sim.capture = dict(seed=7, tb=sim.s["tb"])
        rate = sim._rate()
        times = [(i - 4000) / rate for i in range(8000)]
        ch1 = np.array(sim._samples(0, times, 7), dtype=np.int8)
        ch2 = np.array(sim._samples(1, times, 7), dtype=np.int8)
        return Capture.from_codes(ch1, ch2, sample_rate=rate, scale=scale, offset=0), freq

    def test_ch2_is_the_circuit_on_the_generators_signal(self):
        sim = simbench.BenchSim(realistic=False)
        sim.circuit = simbench.rc_lowpass(*RC)
        for f in (100.0, 1000.0, 5000.0):
            m = bode.measure(*self.capture(sim, f))
            h = simbench.rc_lowpass(*RC)(f)
            self.assertAlmostEqual(20 * math.log10(abs(m.h)), 20 * math.log10(abs(h)), delta=0.15, msg=f)
            self.assertAlmostEqual(math.degrees(cmath.phase(m.h)), math.degrees(cmath.phase(h)), delta=1.0, msg=f)

    def test_the_generator_off_is_nothing_on_either_channel(self):
        sim = simbench.BenchSim(realistic=False)
        sim.circuit = simbench.twin_t(1000.0)
        cap, f = self.capture(sim, 1000.0)
        sim.s["gen"]["out"] = "OFF"
        rate = sim._rate()
        flat = np.array(sim._samples(0, [(i - 4000) / rate for i in range(8000)], 7))
        self.assertLessEqual(int(flat.max()) - int(flat.min()), 6)       # noise only
        self.assertIsNone(sim._trigger_time())                           # nothing to trigger on

    def test_without_a_circuit_the_channels_are_as_before(self):
        sim = simbench.BenchSim(realistic=False)
        self.assertIsNone(sim.circuit)
        sim.fixed_record = 0
        self.assertEqual(sim._trigger_time(), 0.0)      # a record plays: its middle is the trigger


if __name__ == "__main__":
    unittest.main()
