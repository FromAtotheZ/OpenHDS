"""The Bode sweep on the simulated scope, whose CH2 is a known circuit on the generator's output: it
asks before the output goes on, never sends a waveform (`:FUNCtion <name>` switches the output on),
measures the RC low-pass corner, the twin-T notch and the margins of a loop gain where they are,
averages repeats, and puts the generator and the channels back as they were. And the page."""
import math
import os
import shutil
import tempfile
import unittest

import app_helpers as ah

from scopeapp import bode, simbench
from scopeapp.bodesweep import BodeSweep
from test_app_gui import BenchCase

RC = (1000.0, 159.1549e-9)                              # the corner at 1 kHz
FC = 1 / (2 * math.pi * RC[0] * RC[1])
SNAPSHOT = ("tb", "sweep", "trig_src", "depth")


def sent(sim):
    return [p.decode("ascii") for p in sim.received]


def sets(sim):
    return [p for p in sent(sim) if not p.endswith("?") and "? " not in p]


def state(sim):
    """What the sweep may touch, as the simulator holds it."""
    s = sim.s
    return (dict(s["gen"]), [dict(c) for c in s["ch"]], {k: s[k] for k in SNAPSHOT},
            {k: round(v, 6) for k, v in s["levels"].items()}, sim.dec["src"], sim.dec["mem_both"], s["stopped"])


class BodeCase(ah.AppCase):
    def make(self, circuit=None, mode="OSC", wave="SINe", firmware="patched", model="HDS2202S_LS", **kw):
        sim = simbench.BenchSim(realistic=False, firmware=firmware, model=model)
        sim.circuit = circuit
        sim.s["mode"] = mode
        sim.s["gen"]["wave"] = wave
        for c in sim.s["ch"]:
            c["probe"] = "1X"                           # probes x1, as a Bode plot wants them
        sim.s["levels"][("CH1", "DC")] = 0.2            # (a level on the screen at 1X)
        client, sim = self.make_client(sim)
        self.asked, self.answer, self.blocked, self.held = [], True, "", []
        sweep = BodeSweep(client, lambda title, text: (self.asked.append((title, text)), self.answer)[1],
                          blocked=lambda: self.blocked, hold=lambda: self.held.append("hold"),
                          release=lambda: self.held.append("release"), settle_periods=0.0, settle_min=0.0, **kw)
        self.said = []
        sweep.said.connect(self.said.append)
        self.addCleanup(sweep.shutdown)
        return sweep, client, sim

    def run_sweep(self, sweep, settings, seconds=60.0):
        self.assertTrue(sweep.start(settings), self.said)
        ah.pump(lambda: not sweep.running, "the sweep", seconds)


class Sweep(BodeCase):
    def test_rc_low_pass_corner_gain_and_phase(self):
        sweep, client, sim = self.make(simbench.rc_lowpass(*RC))
        before = state(sim)
        self.run_sweep(sweep, bode.Settings(100.0, 20e3, 15, 1.0, 1))
        self.assertEqual(sweep.why, "")
        title, text = self.asked[0]
        self.assertEqual(title, "Switch the generator output on?")
        self.assertIn("Gen Out", text)
        self.assertIn("1.00 V", text)
        self.assertIn("puts", text)
        self.assertEqual(len(sweep.points), 15)
        for p in sweep.points:
            h = simbench.rc_lowpass(*RC)(p.freq)
            self.assertAlmostEqual(p.gain, 20 * math.log10(abs(h)), delta=0.25, msg=p.freq)
            self.assertAlmostEqual(p.phase, math.degrees(math.atan2(h.imag, h.real)), delta=2.0, msg=p.freq)
            self.assertFalse(p.weak)
        self.assertAlmostEqual(sweep.analysis.f2, FC, delta=FC * 0.03)
        self.assertIsNone(sweep.analysis.f1)
        self.assertEqual(state(sim), before)            # generator, channels, timebase, trigger, memory: as they were
        self.assertEqual(sim.crashes, [])
        self.assertEqual(self.held, ["hold", "release"])

    def test_it_never_sends_a_waveform_and_switches_the_output_on_once(self):
        sweep, client, sim = self.make(simbench.rc_lowpass(*RC))
        self.run_sweep(sweep, bode.Settings(500.0, 2000.0, 3, 0.5, 1))
        commands = sets(sim)
        self.assertEqual([c for c in commands if c.startswith(":FUNCtion ")], [])         # no waveform, ever
        self.assertEqual([c for c in commands if c.startswith(":CHANnel")], [":CHANnel ON", ":CHANnel OFF"])
        on, off = commands.index(":CHANnel ON"), commands.index(":CHANnel OFF")
        frequencies = [k for k, c in enumerate(commands) if c.startswith(":FUNCtion:FREQuency")]
        self.assertEqual(len(frequencies), 4)           # three points, and the old frequency back
        self.assertLess(on, frequencies[0])             # the output goes on last, right before the first point ...
        self.assertLess(frequencies[2], off)            # ... and off first, right after the last
        self.assertLess(off, frequencies[3])
        self.assertEqual(commands[frequencies[3]], ":FUNCtion:FREQuency 1.000000e+03")
        amplitudes = [c for c in commands if c.startswith(":FUNCtion:AMPLitude")]
        self.assertEqual(amplitudes, [":FUNCtion:AMPLitude 5.000000e-01", ":FUNCtion:AMPLitude 1.000000e+00"])
        self.assertLess(commands.index(amplitudes[0]), on)

    def test_twin_t_notch(self):
        sweep, client, sim = self.make(simbench.twin_t(1500.0))
        before = state(sim)
        self.run_sweep(sweep, bode.Settings(20.0, 100e3, 37, 1.0, 1))       # into the pass band on either side
        a = sweep.analysis
        self.assertAlmostEqual(a.notch, 1500.0, delta=1500.0 * 0.03)
        self.assertLess(a.notch_depth, -25.0)
        self.assertAlmostEqual(a.f1, 1500.0 * (math.sqrt(5) - 2), delta=1500.0 * (math.sqrt(5) - 2) * 0.05)
        self.assertAlmostEqual(a.f2, 1500.0 * (math.sqrt(5) + 2), delta=1500.0 * (math.sqrt(5) + 2) * 0.05)
        self.assertEqual(state(sim), before)

    def test_a_ch2_too_weak_for_a_phase_is_flagged(self):
        """With 10X probes the finest V/div at the tip is 0.1 V: the bottom of the notch is under 2 codes."""
        sweep, client, sim = self.make(simbench.twin_t(1000.0))
        for c in sim.s["ch"]:
            c["probe"] = "10X"
        self.run_sweep(sweep, bode.Settings(800.0, 1250.0, 3, 1.0, 1))      # 800 Hz, 1 kHz, 1.25 kHz
        middle = [p for p in sweep.points if abs(p.freq - 1000.0) < 1.0]
        self.assertEqual(len(middle), 1)
        self.assertTrue(middle[0].weak)
        self.assertIsNone(middle[0].phase)
        self.assertFalse(sweep.points[0].weak)

    def test_margins_of_a_loop_gain(self):
        sweep, client, sim = self.make(simbench.loop_gain(10.0, (100.0, 1e3, 1e4)))
        self.run_sweep(sweep, bode.Settings(100.0, 10e3, 21, 0.2, 1))
        a = sweep.analysis
        self.assertAlmostEqual(a.phase_margin, 54.9, delta=2.0)
        self.assertAlmostEqual(a.crossover, 779.8, delta=779.8 * 0.04)
        self.assertAlmostEqual(a.gain_margin, 21.7, delta=0.7)
        self.assertAlmostEqual(a.phase_crossover, 3331.7, delta=3331.7 * 0.04)

    def test_repeats_are_averaged_as_complex_numbers(self):
        sweep, client, sim = self.make(simbench.rc_lowpass(*RC))
        self.run_sweep(sweep, bode.Settings(1000.0, 1000.0, 2, 1.0, 3))
        self.assertEqual(len(sweep.points), 1)
        self.assertEqual(sweep.points[0].repeats, 3)
        self.assertGreaterEqual(sent(sim).count(":MEMory?"), 3)
        self.assertAlmostEqual(sweep.points[0].gain, -3.01, delta=0.2)
        self.assertAlmostEqual(sweep.points[0].phase, -45.0, delta=1.5)


class Refusals(BodeCase):
    def test_declined_nothing_is_sent(self):
        sweep, client, sim = self.make(simbench.rc_lowpass(*RC))
        self.answer = False
        before = state(sim)
        self.assertTrue(sweep.start(bode.Settings(100.0, 1000.0, 3)))
        ah.pump(lambda: not sweep.running, "the end")
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(sets(sim), [])
        self.assertEqual(state(sim), before)
        self.assertEqual(sweep.points, [])
        self.assertIn("Nothing was changed", sweep.why)

    def test_another_waveform_is_left_alone(self):
        sweep, client, sim = self.make(simbench.rc_lowpass(*RC), wave="SQUare")
        self.assertTrue(sweep.start(bode.Settings(100.0, 1000.0, 3)))
        ah.pump(lambda: not sweep.running, "the end")
        self.assertEqual((self.asked, sets(sim)), ([], []))
        self.assertIn("Square", sweep.why)
        self.assertIn("Generator page", sweep.why)

    def test_another_mode(self):
        sweep, client, sim = self.make(simbench.rc_lowpass(*RC), mode="DMM")
        self.assertTrue(sweep.start(bode.Settings(100.0, 1000.0, 3)))
        ah.pump(lambda: not sweep.running, "the end")
        self.assertEqual((self.asked, sets(sim)), ([], []))
        self.assertIn("multimeter mode", sweep.why)

    def test_what_cannot_start_at_all(self):
        sweep, client, sim = self.make(simbench.rc_lowpass(*RC))
        self.assertIn("lower", sweep.why_not(bode.Settings(1000.0, 100.0)))
        self.blocked = "The capture loop is running."
        self.assertEqual(sweep.why_not(bode.Settings()), "The capture loop is running.")
        self.assertFalse(sweep.start(bode.Settings()))
        self.blocked = ""
        stock, client2, sim2 = self.make(firmware="stock")
        self.assertIn("patched firmware", stock.why_not(bode.Settings()))
        none, client3, sim3 = self.make(model="HDS2202_LS")
        self.assertIn("no signal generator", none.why_not(bode.Settings()))
        self.assertEqual(sets(sim) + sets(sim2) + sets(sim3), [])

    def test_an_amplitude_the_generator_does_not_take(self):
        sweep, client, sim = self.make(simbench.rc_lowpass(*RC))
        self.assertTrue(sweep.start(bode.Settings(100.0, 1000.0, 3, 8.0)))
        ah.pump(lambda: not sweep.running, "the end")
        self.assertEqual((self.asked, sets(sim)), ([], []))
        self.assertIn("8.00 V", sweep.why)


class Stopping(BodeCase):
    def test_stop_in_the_middle_puts_everything_back(self):
        sweep, client, sim = self.make(simbench.rc_lowpass(*RC))
        before = state(sim)
        self.assertTrue(sweep.start(bode.Settings(100.0, 20e3, 40, 1.0, 1)))
        ah.pump(lambda: len(sweep.points) >= 3, "three points")
        self.assertTrue(any("output" in c for c in sweep.changes))
        sweep.stop()
        ah.pump(lambda: not sweep.running, "the end")
        self.assertLess(len(sweep.points), 40)
        self.assertIn("stopped", sweep.why)
        self.assertEqual(state(sim), before)
        self.assertEqual(sweep.changes, [])

    def test_a_value_that_cannot_be_put_back_does_not_stop_the_rest(self):
        sweep, client, sim = self.make(simbench.rc_lowpass(*RC))
        self.assertTrue(sweep.start(bode.Settings(100.0, 20e3, 40, 1.0, 1)))
        ah.pump(lambda: len(sweep.points) >= 2, "two points")
        sweep.held[":TRIGger:EDGe:LEVel"] = "nonsense"         # (what no setter takes)
        sweep.stop()
        ah.pump(lambda: not sweep.running, "the end")
        self.assertTrue(any("trigger level could not be put back" in p for p in sweep.problems), sweep.problems)
        self.assertEqual(sim.s["gen"]["out"], "OFF")
        self.assertEqual(sim.s["gen"]["freq"], 1000.0)
        self.assertEqual(sweep.held, {})

    def test_a_lost_link_says_what_was_left_changed(self):
        sweep, client, sim = self.make(simbench.rc_lowpass(*RC))
        self.assertTrue(sweep.start(bode.Settings(100.0, 20e3, 40, 1.0, 1)))
        ah.pump(lambda: len(sweep.points) >= 2, "two points")
        sim.disappear()
        ah.pump(lambda: not sweep.running, "the end")
        self.assertTrue(any("output ON" in c for c in sweep.left_changed), sweep.left_changed)
        self.assertIn("link", sweep.why)


class PageCase(BenchCase):
    def make(self, circuit=None, model="HDS2202S_LS"):
        sim = simbench.BenchSim(realistic=False, model=model)
        sim.circuit = circuit
        for c in sim.s["ch"]:
            c["probe"] = "1X"
        bench, sim = self.make_bench(sim)
        bench.bode.settle_periods = bench.bode.settle_min = 0.0
        bench.confirm = lambda title, text: (bench.asked.append(title), True)[1]
        return bench, sim, bench.window.bode


class ThePage(PageCase):
    def test_in_the_rail_after_the_generator(self):
        bench, sim, bv = self.make()
        nav = bench.window.nav
        self.assertEqual(nav.analysis["bode"].text(), "Bode plot")
        order = [nav.layout().itemAt(k).widget() for k in range(nav.layout().count())]
        self.assertEqual(order.index(nav.analysis["bode"]), order.index(nav.instruments["generator"]) + 1)
        nav.analysis["bode"].click()
        self.assertEqual(bench.window.page, "bode")
        self.assertTrue(nav.analysis["bode"].isChecked())
        ah.pump(lambda: bench.generator.read_at is not None, "the generator read")
        bench._show_panel()
        self.assertIn("Sine", bv.generator_text.text())
        self.assertTrue(bv.sine.isHidden())

    def test_a_sweep_from_the_page(self):
        bench, sim, bv = self.make(simbench.rc_lowpass(*RC))
        bench.window.nav.analysis["bode"].click()
        bv.fields["start"].setText("200")
        bv.fields["start"].editingFinished.emit()
        bv.fields["stop"].setText("5k")
        bv.fields["stop"].editingFinished.emit()
        bv.fields["points"].setValue(7)
        self.assertEqual((bench.bode.settings.start, bench.bode.settings.stop, bench.bode.settings.points),
                         (200.0, 5000.0, 7))
        bv.run.click()
        ah.pump(lambda: bench.asked, "the question")              # (asked once the scope has been read)
        self.assertEqual(bench.asked, ["Switch the generator output on?"])
        ah.pump(lambda: bench.bode.phase == "sweeping", "the sweep")
        bench.refresh_chrome()
        self.assertEqual(bench.window.nav.status.texts()[1], "BODE")
        ah.pump(lambda: not bench.bode.running, "the end of the sweep", 60)
        bench._show_panel()
        self.assertEqual(len(bv.table.rows_text()), 7)
        self.assertRegex(bv.figures.text(), r"f2 −3 dB (0\.9[7-9]|1\.0[0-3]) kHz")      # (7 points: within 3 %)
        self.assertEqual(len(bv.plot.gain_curve.getData()[0]), 7)
        self.assertEqual(bv.run.text(), "Start the sweep")
        folder = tempfile.mkdtemp(prefix="scopeapp_bode_")
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, "rc.csv")
        bench.ask_save = lambda title, path_, pattern: path
        bv.export.click()
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
        self.assertEqual(lines[0], "# Scope bench Bode sweep,1")
        self.assertIn("freq_hz,gain_db,phase_deg,ch1_vpp,ch2_vpp,repeats,weak,note", lines)
        self.assertTrue(any(line.startswith("# f2_hz,") for line in lines))

    def test_while_the_sweep_runs_the_meter_and_the_loop_wait(self):
        bench, sim, bv = self.make(simbench.rc_lowpass(*RC))
        bench.window.nav.analysis["bode"].click()
        bv.fields["points"].setValue(30)
        bv.run.click()
        ah.pump(lambda: bench.bode.running, "the sweep")
        self.assertIn("Bode", bench._mode_blocked())
        self.assertIn("Bode", bench.generator.why_not())
        bv.run.click()                                  # Stop
        ah.pump(lambda: not bench.bode.running, "the end")
        self.assertEqual(bench._mode_blocked(), "")

    def test_a_model_without_a_generator_greys_it(self):
        bench, sim, bv = self.make(model="HDS2202_LS")
        self.assertFalse(bench.window.nav.analysis["bode"].isEnabled())
        self.assertIn("no signal generator", bench.window.nav.analysis["bode"].toolTip())


class PlotRanges(unittest.TestCase):
    """The plot's axes while a sweep comes in (the user 2026-12-07: "the bode plot in the app changes shape a lot,
    widening in x and tightening"): the frequency axis is the sweep's span from its first point on, the gain and
    phase axes only grow while it runs, and a refresh without new points keeps what the user zoomed to."""

    SPAN = (100.0, 100e3)

    def setUp(self):
        ah.qapp()
        from scopeapp.views.bodepage import BodePlot
        self.plot = BodePlot()
        self.plot.resize(600, 400)
        self.plot.show()                                 # (pyqtgraph ranges a shown plot)
        self.addCleanup(self.plot.close)
        ah.pump_for(0.05)
        fc = 2e3
        self.points = [bode.Point(f, 1 / complex(1, f / fc), 1.0, 1.0, 1) for f in bode.grid(*self.SPAN, 13)]

    def x(self):
        return tuple(round(v, 6) for v in self.plot.gain.getViewBox().viewRange()[0])

    def y(self, plot):
        return tuple(plot.getViewBox().viewRange()[1])

    def feed(self, span=SPAN):
        """The points one at a time, as a sweep delivers them: the ranges after each."""
        out = []
        for k in range(1, len(self.points) + 1):
            self.plot.set_points(self.points[:k], bode.Analysis(), span=span)
            ah.pump_for(0.02)
            out.append((self.x(), self.y(self.plot.gain), self.y(self.plot.phase)))
        return out

    def test_the_frequency_axis_is_the_sweeps_span_from_the_first_point(self):
        xs = {r[0] for r in self.feed()}
        self.assertEqual(len(xs), 1, xs)
        lo, hi = xs.pop()
        self.assertLessEqual(lo, math.log10(self.SPAN[0]))
        self.assertGreaterEqual(hi, math.log10(self.SPAN[1]))
        self.assertLess(hi - lo, 3.4)                   # three decades and a little room, not more

    def test_the_gain_and_phase_axes_only_grow(self):
        ranges = self.feed()
        for which in (1, 2):
            for before, after in zip(ranges, ranges[1:]):
                self.assertLessEqual(after[which][0], before[which][0] + 1e-9, (which, before, after))
                self.assertGreaterEqual(after[which][1], before[which][1] - 1e-9, (which, before, after))
        lo, hi = ranges[-1][1]
        self.assertLessEqual(lo, min(p.gain for p in self.points))
        self.assertGreaterEqual(hi, max(p.gain for p in self.points))

    def test_a_flat_curve_is_not_blown_up(self):
        self.points = [bode.Point(f, complex(1, 0), 1.0, 1.0, 1) for f in bode.grid(*self.SPAN, 5)]
        self.feed()
        lo, hi = self.y(self.plot.gain)
        self.assertGreaterEqual(hi - lo, 6.0)

    def test_a_refresh_keeps_a_zoom_and_a_new_sweep_shows_its_span(self):
        self.feed()
        self.plot.gain.setXRange(3.0, 4.0, padding=0)    # the user zooms in on the frequency axis
        self.plot.set_points(self.points, bode.Analysis(), span=self.SPAN)
        ah.pump_for(0.05)
        self.assertEqual(self.x(), (3.0, 4.0))
        self.feed(span=(10.0, 1000.0))                   # another sweep: its span
        lo, hi = self.x()
        self.assertTrue(lo <= 1.0 and hi >= 3.0 and hi - lo < 2.4, (lo, hi))
        self.plot.gain.setXRange(1.5, 2.0, padding=0)
        self.feed(span=(10.0, 1000.0))                   # the same span again, a new sweep (fewer points first): shown whole
        lo, hi = self.x()
        self.assertTrue(lo <= 1.0 and hi >= 3.0, (lo, hi))


class SimKind(ah.AppCase):
    def test_sim_bode_has_a_notch_on_ch2(self):
        from scopeapp import app as appmod
        self.assertEqual(appmod.parse(["--sim", "bode"]).sim, "bode")
        sim = appmod.make_simulator("bode")
        self.assertAlmostEqual(abs(sim.circuit(1000.0)), 0.0)
        self.assertAlmostEqual(abs(sim.circuit(10.0)), 1.0, delta=0.001)
        self.assertEqual({c["probe"] for c in sim.s["ch"]}, {"1X"})
