"""The generator panel's arithmetic, with no scope and no window: which parameters a waveform has,
the limits of this model (dmm_and_generator.md 2.9), how typed values and replies are read, and
the shape that is drawn. The limits are also held against the simulator's generator, which was
written from the same pages on its own."""
from not_published import not_published
import math
import unittest

import helpers
import numpy as np

from scopeapp import genparams as gp
from scopelink import simgen
from scopelink.table import TABLE, build_set

W = gp.BY_WORD


def state(**kw):
    """A sane generator: sine, 1 kHz, 1 V around 0 V into High Z, a 25 % pulse with 2 us edges."""
    base = dict(wave=W["SINe"], load=gp.HIGH_Z, freq=1000.0, period=1e-3, amp=1.0, offset=0.0, high=0.5, low=-0.5, symm=50.0,
                duty=25.0, width=2.5e-4, rise=2e-6, fall=2e-6, out=False)
    base.update(kw)
    return base


class Catalogue(unittest.TestCase):
    def test_the_twelve_waveforms_are_the_tables_words(self):
        self.assertEqual(tuple(w.word for w in gp.WAVES), TABLE[":FUNCtion"].arg.choices)
        self.assertEqual([w.name for w in gp.STANDARD], ["Sine", "Square", "Ramp", "Pulse"])
        self.assertEqual([w.name for w in gp.ARBITRARY],
                         ["AmpALT", "AttALT", "StairDn", "StairUD", "StairUp", "Besselj", "Bessely", "Sinc"])
        self.assertEqual({w.word: w.f_max for w in gp.STANDARD}, {"SINe": 25e6, "SQUare": 5e6, "RAMP": 1e6, "PULSe": 5e6})
        self.assertEqual({w.f_max for w in gp.ARBITRARY}, {5e6})
        for w in gp.WAVES:                                          # the simulator has the same tops
            self.assertEqual(simgen.f_max(w.word), w.f_max, w.word)

    def test_which_parameters_each_waveform_has(self):
        common = ["freq", "period", "amp", "offset", "high", "low"]
        self.assertEqual([p.key for p in gp.params_of(W["SINe"])], common)
        self.assertEqual([p.key for p in gp.params_of(W["SQUare"])], common)        # no duty: a square is always 50 %
        self.assertEqual([p.key for p in gp.params_of(W["RAMP"])], common + ["symm"])
        self.assertEqual([p.key for p in gp.params_of(W["PULSe"])], common + ["duty", "width", "rise", "fall"])
        self.assertEqual([p.key for p in gp.params_of(W["SINC"])], common)
        self.assertEqual([p.key for p in gp.params_of(None)], common)

    def test_every_parameter_is_a_table_node_and_only_the_rise_time_cannot_be_set(self):
        for p in gp.PARAMS:
            self.assertTrue(TABLE[p.path].can_query, p.path)
            self.assertEqual(TABLE[p.path].can_set, p.settable, p.path)
        self.assertEqual([p.key for p in gp.PARAMS if not p.settable], ["rise"])
        self.assertIn("does not send it", gp.BY_KEY["rise"].why_not)
        for path in gp.EVERYTHING:
            self.assertTrue(TABLE[path].can_query, path)
        self.assertEqual(len(gp.EVERYTHING), 14)


class Replies(unittest.TestCase):
    def test_the_fifteen_replies_of_the_real_scope(self):
        real = helpers.real_queries("generator_queries.txt")
        got = {command.rstrip("?"): gp.parse_reply(command.rstrip("?"), reply) for command, reply in real.items()
               if command.rstrip("?") in gp.EVERYTHING}
        self.assertEqual(len(got), 14)
        self.assertIs(got[":FUNCtion"], W["SINe"])
        self.assertEqual((got[":FUNCtion:FREQuency"], got[":FUNCtion:PERiod"]), (1000.0, 1e-3))
        self.assertEqual((got[":FUNCtion:AMPLitude"], got[":FUNCtion:HIGHt"], got[":FUNCtion:LOW"]), (0.0, 0.5, -0.5))
        self.assertEqual((got[":FUNCtion:SYMMetry"], got[":FUNCtion:DTYCycle"]), (0.0, 500.0))
        self.assertEqual((got[":FUNCtion:WIDTh"], got[":FUNCtion:RISing"]), (5e-4, 1.95312e-6))
        self.assertEqual((got[":FUNCtion:LOAD"], got[":CHANnel"]), (gp.HIGH_Z, False))

    def test_load_and_output_words(self):
        self.assertEqual([gp.parse_reply(":FUNCtion:LOAD", t) for t in ("INF", "DEF", "600", "1", "10000")],
                         [gp.HIGH_Z, 50.0, 600.0, 1.0, 10000.0])
        self.assertEqual((gp.parse_reply(":CHANnel", "ON"), gp.parse_reply(":CHANnel", " OFF\n")), (True, False))
        self.assertIs(gp.parse_reply(":FUNCtion", "BESSelJ"), W["BESSelJ"])

    def test_what_is_no_reply(self):
        for path, bad in ((":FUNCtion", "SINE"), (":FUNCtion", "error"), (":CHANnel", "on"), (":FUNCtion:LOAD", "0"),
                          (":FUNCtion:LOAD", "10001"), (":FUNCtion:LOAD", "50.5"), (":FUNCtion:FREQuency", "1 kHz"),
                          (":FUNCtion:FREQuency", ""), (":FUNCtion:AMPLitude", "nan"), (":FUNCtion:AMPLitude", "inf"),
                          (":FUNCtion:FREQuency", None)):
            with self.assertRaises(gp.ReplyError, msg=(path, bad)):
                gp.parse_reply(path, bad)


class LimitsOfThisModel(unittest.TestCase):
    def test_frequency_per_waveform(self):
        for word, top in (("SINe", 25e6), ("SQUare", 5e6), ("RAMP", 1e6), ("PULSe", 5e6), ("SINC", 5e6)):
            lim = gp.limits("freq", state(wave=W[word]))
            self.assertEqual((lim.lo, lim.hi), (0.1, top))
            self.assertEqual(gp.check("freq", top, state(wave=W[word])), "")
            self.assertEqual(gp.check("freq", 0.1, state(wave=W[word])), "")
            self.assertIn("outside what the scope takes", gp.check("freq", top * 1.01, state(wave=W[word])))
            self.assertIn("outside", gp.check("freq", 0.09, state(wave=W[word])))
        self.assertEqual(gp.limits("freq", state()).text, "100 mHz to 25 MHz for sine")
        self.assertEqual(gp.check("freq", 30e6, state()), "30 MHz is outside what the scope takes: 100 mHz to 25 MHz for sine.")
        lim = gp.limits("period", state(wave=W["RAMP"]))
        self.assertEqual((lim.lo, lim.hi, lim.text), (1e-6, 10.0, "1 µs to 10 s for ramp"))

    def test_amplitude_and_offset_share_five_volts_into_high_z(self):
        lim = gp.limits("amp", state())
        self.assertEqual((lim.lo, lim.hi, lim.text), (0.02, 5.0, "0.02 V to 5.00 V into High Z"))
        lim = gp.limits("amp", state(offset=-1.0))
        self.assertEqual((lim.lo, lim.hi), (0.02, 3.0))
        self.assertEqual(lim.text, "0.02 V to 3.00 V into High Z with the offset at −1.00 V")
        lim = gp.limits("offset", state(amp=1.0))
        self.assertEqual((lim.lo, lim.hi), (-2.0, 2.0))
        self.assertEqual(gp.check("amp", 5.0, state()), "")
        self.assertIn("outside", gp.check("amp", 5.01, state()))
        self.assertIn("outside", gp.check("amp", 0.01, state()))
        self.assertEqual(gp.check("offset", -2.0, state()), "")
        self.assertIn("outside", gp.check("offset", 2.01, state()))

    def test_a_load_takes_its_share(self):
        fifty = state(load=50.0)
        lim = gp.limits("amp", fifty)
        self.assertEqual((lim.lo, lim.hi, lim.text), (0.01, 2.5, "0.01 V to 2.50 V into 50 Ω"))
        lim = gp.limits("offset", fifty)
        self.assertEqual((lim.lo, lim.hi), (-0.75, 0.75))
        self.assertEqual(gp.load_factor(gp.HIGH_Z), 1.0)
        self.assertEqual(gp.load_factor(50.0), 0.5)
        self.assertAlmostEqual(gp.load_factor(150.0), 0.75)
        lim = gp.limits("amp", state(load=150.0))
        self.assertEqual((lim.lo, lim.hi), (0.015, 3.75))

    def test_high_and_low(self):
        lim = gp.limits("high", state(low=-0.5))
        self.assertEqual((lim.lo, lim.hi), (-0.48, 2.5))
        lim = gp.limits("low", state(high=0.5))
        self.assertEqual((lim.lo, lim.hi), (-2.5, 0.48))
        lim = gp.limits("high", state(load=50.0, low=0.0))
        self.assertEqual((lim.lo, lim.hi), (0.01, 1.25))

    def test_pulse_width_duty_and_edges(self):
        pulse = state(wave=W["PULSe"])
        lim = gp.limits("width", pulse)
        self.assertEqual((lim.lo, lim.hi), (40e-9, 1e-3 - 40e-9))
        lim = gp.limits("duty", pulse)
        self.assertEqual((lim.lo, lim.hi, lim.text), (0.1, 99.9, "0.1 % to 99.9 %"))
        lim = gp.limits("duty", state(wave=W["PULSe"], freq=1e5, period=1e-5))       # 40 ns of 10 us is 0.4 %
        self.assertAlmostEqual(lim.lo, 0.4)
        self.assertAlmostEqual(lim.hi, 99.6)
        lim = gp.limits("fall", pulse)
        self.assertAlmostEqual(lim.lo, 1e-3 / 10240)
        self.assertAlmostEqual(lim.hi, 0.625 * 2.5e-4)
        lim = gp.limits("fall", state(wave=W["PULSe"], freq=1e5, period=1e-5, width=8e-6))
        self.assertAlmostEqual(lim.lo, 8e-9)                        # never under 8 ns
        self.assertAlmostEqual(lim.hi, 0.625 * 2e-6)                # the shorter of width and what is left

    def test_from_one_megahertz_on_a_pulse_is_fifty_percent(self):
        fast = state(wave=W["PULSe"], freq=2e6, period=5e-7, width=2.5e-7, duty=50.0)
        lim = gp.limits("duty", fast)
        self.assertEqual((lim.lo, lim.hi, lim.only), (50.0, 50.0, 50.0))
        self.assertEqual(gp.check("duty", 50.0, fast), "")
        self.assertIn("50.0 % only: from 1 MHz on a pulse is 50 %", gp.check("duty", 25.0, fast))
        self.assertEqual(gp.limits("width", fast).only, 2.5e-7)

    def test_symmetry_and_load(self):
        self.assertEqual(gp.check("symm", 0.0, state()), "")
        self.assertEqual(gp.check("symm", 100.0, state()), "")
        self.assertIn("outside", gp.check("symm", 100.5, state()))
        for good in (gp.HIGH_Z, 1.0, 50.0, 10000.0):
            self.assertEqual(gp.check_load(good), "")
        for bad in (0.0, 10001.0, 50.5, -5.0):
            self.assertIn("1 to 10 000", gp.check_load(bad))

    def test_the_rise_time_is_never_sent(self):
        self.assertEqual(gp.check("rise", 2e-6, state(wave=W["PULSe"])), gp.BY_KEY["rise"].why_not)

    def test_a_limit_that_needs_what_is_not_known_yet(self):
        for key, missing in (("freq", "wave"), ("amp", "load"), ("amp", "offset"), ("offset", "amp"), ("duty", "period"),
                             ("fall", "width"), ("high", "low")):
            s = state()
            s[missing] = None
            with self.assertRaises(gp.NotKnown, msg=(key, missing)):
                gp.check(key, 1.0, s)
        with self.assertRaisesRegex(gp.NotKnown, "the waveform is not known yet"):
            gp.limits("freq", {})

    def test_values_are_sent_on_the_scopes_steps(self):
        self.assertEqual((gp.tidy("amp", 1.234), gp.tidy("offset", -0.006), gp.tidy("high", 0.5)), (1.23, -0.01, 0.5))
        self.assertEqual((gp.tidy("duty", 33.333), gp.tidy("freq", 1234.5678)), (33.3, 1234.5678))
        self.assertEqual(build_set(":FUNCtion:AMPLitude", gp.tidy("amp", 1.234)).data, b":FUNCtion:AMPLitude 1.230000e+00")

    def test_read_backs_outside_the_limits_are_called_strange_not_corrected(self):
        """The untouched real scope: amplitude 0 V, duty cycle 500 %."""
        real = state(amp=0.0, duty=500.0, symm=0.0, width=5e-4)
        self.assertIn("outside the limits", gp.strange("amp", 0.0, real))
        self.assertIn("outside the limits", gp.strange("duty", 500.0, real))
        self.assertEqual(gp.strange("symm", 0.0, real), "")
        self.assertEqual(gp.strange("freq", 1000.0, real), "")
        self.assertEqual(gp.strange("high", 0.5, real), "")
        self.assertEqual(gp.strange("freq", None, real), "")
        self.assertEqual(gp.strange("freq", 1000.0, {}), "")           # cannot be judged yet

    def test_the_simulator_agrees_on_every_edge(self):
        """Each limit, a hair inside and a hair outside, against the simulator's own limit check."""
        cases = [("SINe", gp.HIGH_Z), ("SQUare", 50.0), ("RAMP", 600.0), ("PULSe", gp.HIGH_Z), ("PULSe", 75.0)]
        tried = 0
        for word, load in cases:
            for key in ("freq", "period", "amp", "offset", "high", "low", "symm", "duty", "width", "fall"):
                g = simgen.defaults()
                simgen.set_wave(g, word)
                if load != gp.HIGH_Z:                               # (High Z is how it starts)
                    self.assertEqual(simgen.set_load(g, str(gp.load_argument(load))), 0)
                for k, v in (("freq", 2000.0), ("amp", 0.5), ("offset", 0.1), ("duty", 30.0), ("fall", 3e-6)):
                    self.assertEqual(simgen.set_value(g, k, v), 0, (word, load, k))
                now = dict(wave=W[word], load=load, **{k: g[k] for k in ("freq", "period", "amp", "offset", "high", "low", "symm",
                                                                         "duty", "width", "rise", "fall")})
                lim = gp.limits(key, now)
                step = 0.01 if gp.BY_KEY[key].kind == "volt" else 0.1 if gp.BY_KEY[key].kind == "percent" else None
                for edge, sign in ((lim.lo, -1), (lim.hi, +1)):
                    inside = edge - sign * (step if step else abs(edge) * 1e-6)
                    outside = edge + sign * (step if step else abs(edge) * 1e-4)
                    if key == "symm":
                        inside = edge
                    for value, wanted in ((inside, True), (outside, False)):
                        trial = dict(g)
                        taken = simgen.set_value(trial, key, gp.tidy(key, value)) == 0
                        self.assertEqual(taken, wanted, (word, load, key, value, lim))
                        self.assertEqual(gp.check(key, gp.tidy(key, value), now) == "", wanted, (word, load, key, value, lim))
                        tried += 1
        self.assertEqual(tried, 5 * 10 * 4)


class TypedValues(unittest.TestCase):
    def test_frequency(self):
        for text, value in (("1000", 1000.0), ("1k", 1e3), ("1 kHz", 1e3), ("1KHZ", 1e3), ("2.5M", 2.5e6), ("2.5 MHz", 2.5e6),
                            ("2,5MHz", 2.5e6), ("500m", 0.5), ("500 mHz", 0.5), ("0.1", 0.1), ("1e3", 1e3), ("1.5e3 Hz", 1500.0),
                            (" 440 Hz ", 440.0), ("100u", 1e-4), ("1G", 1e9)):
            self.assertAlmostEqual(gp.parse_input("freq", text), value, places=9, msg=text)

    def test_time_voltage_percent_and_load(self):
        for kind, text, value in (("time", "1ms", 1e-3), ("time", "250 us", 2.5e-4), ("time", "250µs", 2.5e-4), ("time", "40n", 4e-8),
                                  ("time", "40 ns", 4e-8), ("time", "0.001", 1e-3), ("time", "2 s", 2.0),
                                  ("volt", "1", 1.0), ("volt", "0.5 V", 0.5), ("volt", "250mV", 0.25), ("volt", "250 m", 0.25),
                                  ("volt", "-1.2", -1.2), ("volt", "−0.25 V", -0.25), ("volt", "+2", 2.0), ("volt", "1 Vpp", 1.0),
                                  ("percent", "50", 50.0), ("percent", "12.5 %", 12.5), ("percent", "12,5%", 12.5),
                                  ("ohm", "50", 50.0), ("ohm", "600 ohm", 600.0), ("ohm", "1k", 1000.0), ("ohm", "75 Ω", 75.0)):
            self.assertAlmostEqual(gp.parse_input(kind, text), value, places=12, msg=(kind, text))
        for text in ("inf", "INF", "High Z", "high-z", "HiZ", "open"):
            self.assertEqual(gp.parse_input("ohm", text), gp.HIGH_Z, text)

    def test_what_is_no_value_says_what_would_be(self):
        for kind, bad in (("freq", ""), ("freq", "fast"), ("freq", "1 V"), ("freq", "1 ms"), ("freq", "1 kk"), ("freq", "1.2.3"),
                          ("time", "1 Hz"), ("time", "1 M"), ("time", "5 k"), ("volt", "1 kV"), ("volt", "1 M"), ("volt", "5 %"),
                          ("percent", "50 m"), ("percent", "half"), ("ohm", "50 V"), ("ohm", "1 M"), ("freq", None)):
            with self.assertRaises(gp.InputError, msg=(kind, bad)) as raised:
                gp.parse_input(kind, bad)
            self.assertIn("For example", str(raised.exception))

    def test_values_as_text(self):
        for key, value, text in (("freq", 1000.0, "1 kHz"), ("freq", 1234.567, "1.234567 kHz"), ("freq", 25e6, "25 MHz"),
                                 ("freq", 0.1, "100 mHz"), ("freq", 440.0, "440 Hz"), ("freq", 0.05, "50 mHz"),
                                 ("period", 1e-3, "1 ms"), ("rise", 1.95312e-6, "1.95312 µs"), ("width", 4e-8, "40 ns"),
                                 ("period", 10.0, "10 s"), ("amp", 1.0, "1.00 V"), ("amp", 0.02, "0.02 V"), ("offset", -0.25, "−0.25 V"),
                                 ("offset", 0.0, "0.00 V"), ("offset", -0.001, "−0.001 V"), ("amp", 0.015, "0.015 V"),
                                 ("duty", 25.0, "25.0 %"), ("duty", 500.0, "500.0 %"), ("symm", 0.0, "0.0 %")):
            self.assertEqual(gp.show(key, value), text)
        self.assertEqual((gp.show("freq", None), gp.show("amp", float("nan"))), ("–", "–"))
        self.assertEqual([gp.show_load(v) for v in (gp.HIGH_Z, 50.0, 600.0, None)], ["High Z", "50 Ω", "600 Ω", "–"])
        self.assertEqual([gp.load_argument(v) for v in (gp.HIGH_Z, 50.0, 600.0)], ["INF", 50, 600])
        self.assertEqual(build_set(":FUNCtion:LOAD", gp.load_argument(600.0)).data, b":FUNCtion:LOAD 600")

    def test_what_is_typed_and_shown_reads_back_the_same(self):
        for key, kind, value in (("freq", "freq", 1234.567), ("freq", "freq", 2.5e6), ("freq", "freq", 0.1), ("width", "time", 2.5e-4),
                                 ("fall", "time", 1.95312e-6), ("amp", "volt", 1.23), ("offset", "volt", -0.5), ("duty", "percent", 12.5)):
            self.assertAlmostEqual(gp.parse_input(kind, gp.show(key, value)), value, delta=abs(value) * 1e-9, msg=key)


class Shapes(unittest.TestCase):
    def test_levels_are_the_amplitude_around_the_offset(self):
        t, y = gp.shape(state(amp=2.0, offset=0.5))
        self.assertEqual(len(t), 1024)
        self.assertAlmostEqual(float(t[-1]), 2e-3 * 1023 / 1024)       # two periods
        self.assertAlmostEqual(float(y.max()), 1.5, places=3)
        self.assertAlmostEqual(float(y.min()), -0.5, places=3)

    def test_the_sine_starts_downward_as_the_firmwares_table_does(self):
        y = gp.unit_shape(W["SINe"], state())
        self.assertAlmostEqual(float(y[0]), 0.5)
        self.assertLess(float(y[10]), 0.5)
        self.assertAlmostEqual(float(y[128]), 0.0, places=6)           # a quarter in: the low level
        self.assertAlmostEqual(float(y[384]), 1.0, places=6)

    def test_a_square_is_low_then_high_half_and_half(self):
        y = gp.unit_shape(W["SQUare"], state(duty=10.0))               # the duty is not the square's
        self.assertEqual((float(y[:256].max()), float(y[256:].min())), (0.0, 1.0))

    def test_a_ramp_falls_first_and_rises_for_its_symmetrys_share(self):
        y = gp.unit_shape(W["RAMP"], state(symm=25.0), points=400)
        self.assertEqual(float(y[0]), 1.0)
        self.assertEqual(int(np.argmin(y)), 300)                       # 75 % falling, 25 % rising
        self.assertTrue((np.diff(y[:300]) < 0).all() and (np.diff(y[300:]) > 0).all())
        for symm in (0.0, 100.0):                                      # the ends do not divide by zero
            self.assertTrue(np.isfinite(gp.unit_shape(W["RAMP"], state(symm=symm))).all())

    def test_a_pulse_is_rise_top_fall_base(self):
        y = gp.unit_shape(W["PULSe"], state(period=1e-3, width=2.5e-4, rise=4e-5, fall=8e-5), points=1000)
        self.assertEqual(float(y[0]), 0.0)
        self.assertEqual(int(np.argmax(y >= 1.0)), 50)                 # 1.25 x 40 us of 1 ms: 50 points of rise
        top = int((y >= 1.0).sum())
        self.assertAlmostEqual(top, 250 - (50 + 100) // 2, delta=1)    # the width is measured half way up the edges
        self.assertEqual(float(y[50 + top + 101:].max()), 0.0)

    @not_published
    def test_the_stairs_and_the_tables_from_the_firmware(self):
        self.assertEqual(sorted(set(np.round(gp.unit_shape(W["STairUp"], state()) * 7))), list(range(8)))
        self.assertEqual(float(gp.unit_shape(W["STairD"], state())[0]), 1.0)
        ud = gp.unit_shape(W["STairUD"], state())
        self.assertEqual((float(ud[0]), float(ud[255]), float(ud[-1])), (0.0, 1.0, 0.0))
        sinc = gp.unit_shape(W["SINC"], state())
        self.assertEqual(int(np.argmax(sinc)), 256)
        for word in ("AMPalt", "ATTalt", "BESSelJ", "BESSelY"):
            y = gp.unit_shape(W[word], state())
            self.assertEqual(len(y), 512, word)
            self.assertTrue(0.0 <= float(y.min()) < float(y.max()) <= 1.0, word)
        amp, att = gp.unit_shape(W["AMPalt"], state()), gp.unit_shape(W["ATTalt"], state())
        self.assertGreater(float(np.ptp(amp[384:])), 3 * float(np.ptp(amp[:128])))      # AmpALT swells towards its end
        self.assertGreater(float(np.ptp(att[:128])), 3 * float(np.ptp(att[384:])))      # AttALT is the same table backwards
        self.assertAlmostEqual(float(att[0]), float(amp[-1]), delta=0.05)

    def test_nothing_is_drawn_from_what_is_not_known(self):
        for missing in ("wave", "period", "amp", "offset"):
            s = state()
            s[missing] = None
            self.assertIsNone(gp.shape(s), missing)
        t, y = gp.shape(state(amp=0.0))                                # the untouched scope: a flat line at the offset
        self.assertEqual((float(y.min()), float(y.max())), (0.0, 0.0))


if __name__ == "__main__":
    unittest.main()
