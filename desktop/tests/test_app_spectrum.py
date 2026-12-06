"""The Spectrum tab of the Oscilloscope page on the simulated scope: the spectrum of the capture on
show (and, coarse, of the live screen trace), its controls - channel, window, averaging, scale - the
peak table, THD / SINAD / ENOB with their reasons, and the read-out under the mouse.

The simulator plays one record: a 10 kHz sine of 60 codes with a third harmonic of 6 codes (-20 dB)
on A, a 25 kHz sine of 40 codes on B, at 1 MSa/s."""
import math
import unittest

import app_helpers as ah  # noqa: F401
import numpy as np
from PySide6 import QtCore
from test_app_screens import ScreenCase

from scopeapp import simbench, units
from scopeapp.views import results

RATE = simbench.RECORD_RATE


def sine_record():
    t = np.arange(8000) / RATE
    a = simbench.A_ZERO + 60 * np.sin(2 * np.pi * 10_000 * t) + 6 * np.sin(2 * np.pi * 30_000 * t + 0.4)
    b = simbench.B_ZERO + 40 * np.sin(2 * np.pi * 25_000 * t + 1.0)
    return ("sines", np.round(a).astype(np.int8), np.round(b).astype(np.int8))


class SpectrumCase(ScreenCase):
    def start(self):
        bench, sim = self.bench(simbench.BenchSim(records=[sine_record()], realistic=False))
        self.b, self.sim, self.page = bench, sim, bench.view.results.spectrum
        return bench

    def captures(self, n, stop=True):
        """Run the capture loop until n captures are in, then (stop) stop it."""
        b = self.b
        if b.mode != "loop":
            b.view.toolbar.mode.button("loop").click()
        ah.pump(lambda: b.history.taken >= n, f"{n} captures")
        if stop:
            if b.loop.running:
                b.view.toolbar.run.click()
            ah.pump(lambda: not b.loop.running and b.client.outstanding == 0, "the loop to stop")

    def open_tab(self):
        self.b.view.results.tabs["spectrum"].click()

    def top(self):
        return self.b.spectrum.result.peaks[0]


class TheTab(SpectrumCase):
    def test_the_tab_is_there_beside_readings(self):
        self.start()
        self.assertEqual(results.TABS[1], ("spectrum", "Spectrum"))
        self.open_tab()
        self.assertEqual(self.b.view.results.tab, "spectrum")
        self.assertIs(self.b.view.results.stack.currentWidget(), self.page)
        self.assertEqual(self.b.view.results.height(), results.HEIGHTS["spectrum"])

    def test_a_capture_shows_its_tones_its_peaks_and_its_thd(self):
        b = self.start()
        self.captures(2)
        self.open_tab()
        capture = b.history.current
        self.assertEqual(b.spectrum.number, capture.number)
        bin_width = capture.sample_rate / capture.valid
        result = b.spectrum.result
        self.assertEqual((result.spectrum.n, result.spectrum.window, result.spectrum.count), (capture.valid, "hann", 1))
        top = self.top()
        self.assertLess(abs(top.frequency - 10_000), 0.1 * bin_width)
        amplitude = 60 * capture.channels[0].volts_per_code
        self.assertAlmostEqual(top.dbv, 20 * math.log10(amplitude / math.sqrt(2)), delta=0.1)
        rows = self.page.table.rows_text()
        self.assertEqual(rows[0], ["1", units.hertz(top.frequency, 5), f"{top.dbv:+.1f} dBV".replace("-", "−")])
        third = result.peaks[1]
        self.assertLess(abs(third.frequency - 30_000), 0.1 * bin_width)
        self.assertEqual(rows[1][1], units.hertz(third.frequency, 5))
        self.assertAlmostEqual(result.distortion.thd_db, -20, delta=0.3)       # H3 is a tenth of the fundamental
        texts = self.page.texts()
        thd = result.distortion
        self.assertEqual(texts["thd"], f"{thd.thd_db:.1f} dB · {thd.thd_percent:.1f} %".replace("-", "−"))
        self.assertTrue(texts["sinad"].endswith(" dB"), texts["sinad"])
        self.assertTrue(texts["enob"].endswith(" bits"), texts["enob"])
        self.assertEqual(texts["why"], "")
        r = b.view.results                                      # short enough to stand whole beside nine tabs
        self.assertEqual(r.caption.text(), f"capture {capture.number} · {units.hertz(bin_width, 4)} a bin")
        self.assertEqual(r.caption.shown(), r.caption.text())
        self.assertTrue(texts["note"].startswith(f"{units.thousands(capture.valid)} points at 1 MSa/s · Hann"),
                        texts["note"])
        x, y = self.page.plot.curve.getData()
        self.assertEqual(len(x), capture.valid // 2 + 1)
        np.testing.assert_allclose(y, result.spectrum.values("dbv"))
        self.assertEqual(len(self.page.plot.markers.data), len(result.peaks))
        for part in (self.page.plot.curve, self.page.plot.markers, self.page.plot.cursor):     # still on the plot
            self.assertIs(part.getViewBox(), self.page.plot.box)                               # after an empty page

    def test_each_new_capture_is_shown_as_it_comes(self):
        b = self.start()
        self.open_tab()
        self.captures(2, stop=False)
        first = b.spectrum.number
        ah.pump(lambda: b.spectrum.number is not None and b.spectrum.number >= first + 2, "two captures more")
        self.assertEqual(b.spectrum.number, b.history.current.number)
        self.captures(b.history.taken)                         # stop

    def test_nothing_on_show_says_so(self):
        b = self.start()
        b.disconnect_clicked()
        ah.pump(lambda: not b.online, "the link to close")
        self.open_tab()
        self.assertIsNone(b.spectrum.result)
        self.assertTrue(self.page.texts()["note"])
        self.assertEqual(self.page.table.rows_text(), [])


class Controls(SpectrumCase):
    def test_the_channel_choice(self):
        b = self.start()
        self.captures(2)
        self.open_tab()
        self.page.source.button("ch2").click()
        self.assertEqual(b.spectrum.settings.source, "ch2")
        self.assertEqual(self.page.source.value, "ch2")
        self.assertAlmostEqual(self.top().frequency, 25_000, delta=20)
        self.page.source.button("diff").click()
        found = sorted(round(p.frequency / 1000) for p in b.spectrum.result.peaks[:2])
        self.assertEqual(found, [10, 25])                       # both tones in A - B

    def test_the_window_choice(self):
        b = self.start()
        self.captures(2)
        self.open_tab()
        self.page.window.chosen.emit("flattop")
        self.assertEqual(self.page.window.text(), "Flat-top")
        self.assertEqual(b.spectrum.result.spectrum.window, "flattop")
        self.assertIn("Flat-top", self.page.texts()["note"])
        self.assertLess(abs(self.top().frequency - 10_000), 30)
        self.page.window.chosen.emit("rect")
        texts = self.page.texts()
        self.assertEqual((texts["thd"], texts["sinad"]), ("–", "–"))
        self.assertIn("Rect", texts["why"])
        self.assertEqual(len(self.page.table.rows_text()), 5)
        ah.pump_for(0.05)
        table = self.page.table                                 # the reason takes no row of the peak table
        self.assertGreaterEqual(table.viewport().height(), 5 * table.rowHeight(0))
        self.assertGreaterEqual(self.page.note.width(), self.page.note.sizeHint().width())     # the line over the plot is whole
        (_, _), (low, high) = self.page.plot.box.viewRange()                # room over the highest bin for its number
        self.assertGreaterEqual(high, float(b.spectrum.result.spectrum.values("dbv")[1:].max()) + 10)

    def test_averaging_takes_the_captures_before_the_one_on_show(self):
        b = self.start()
        self.captures(5)
        self.open_tab()
        self.page.average.button(4).click()
        self.assertEqual(b.spectrum.settings.average, 4)
        self.assertEqual(b.spectrum.result.spectrum.count, 4)
        self.assertIn("4 captures", self.page.texts()["note"])
        self.page.average.button(64).click()
        kept = b.history.kept
        self.assertEqual(b.spectrum.result.spectrum.count, kept)
        self.assertIn(f"{kept} of 64 captures", self.page.texts()["note"])
        b.history.older()                                       # one back: one fewer before it
        ah.pump_for(0.05)
        self.assertEqual(b.spectrum.number, b.history.current.number)
        self.assertEqual(b.spectrum.result.spectrum.count, kept - 1)

    def test_the_scale_choice(self):
        b = self.start()
        self.captures(2)
        self.open_tab()
        self.page.scale.button("vrms").click()
        self.assertEqual(b.spectrum.settings.scale, "vrms")
        x, y = self.page.plot.curve.getData()
        np.testing.assert_allclose(y, np.sqrt(b.spectrum.result.spectrum.power))
        level = self.page.table.rows_text()[0][2]
        self.assertTrue(level.endswith(" V rms"), level)
        self.assertIn(self.page.plot.getPlotItem().getAxis("left").labelUnits, ("V", "V rms"))

    def test_the_read_out_under_the_mouse(self):
        b = self.start()
        self.captures(2)
        self.open_tab()
        ah.pump_for(0.05)
        plot = self.page.plot
        top = self.top()
        plot._mouse_moved(plot.box.mapViewToScene(QtCore.QPointF(top.frequency, -20)))
        text = self.page.readout.text()
        s = b.spectrum.result.spectrum
        k = int(round(top.frequency / s.bin_width))
        self.assertTrue(text.startswith(units.hertz(s.freq[k], 5)), text)
        self.assertIn("dBV", text)
        self.assertTrue(plot.cursor.isVisible())


class Live(SpectrumCase):
    def test_the_live_screen_trace_is_coarse_and_says_so(self):
        b = self.start()
        self.assertEqual(b.mode, "live")
        self.open_tab()
        ah.pump(lambda: b.spectrum.result is not None, "a live spectrum")
        s = b.spectrum.result.spectrum
        self.assertTrue(s.coarse)
        self.assertEqual(s.n, 300)
        self.assertIsNone(b.spectrum.number)
        r = b.view.results
        self.assertEqual(r.caption.text(), f"live, coarse · {units.hertz(s.bin_width, 4)} a bin")
        self.assertEqual(r.caption.shown(), r.caption.text())
        self.assertTrue(self.page.texts()["note"].startswith("Coarse: 300 screen points at "), self.page.texts()["note"])
        self.assertIn("min/max pairs", self.page.texts()["why"])             # the frames of this simulator are pairs
        self.page.average.button(4).click()
        ah.pump(lambda: b.spectrum.result.spectrum.count == 4, "four live frames averaged")


if __name__ == "__main__":
    unittest.main()
