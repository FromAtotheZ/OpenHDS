"""The live trace arrives as one (max, min) pair per screen column. Seen on the real scope 2026-12-01: a clean
sine was drawn as a sawtooth, because the plot always went max -> min inside a column and then jumped back up
to the next column's max. A column must be entered where the last one was left: bottom first on a rising
signal, top first on a falling one."""
import unittest

import numpy as np

import app_helpers as ah

from scopeapp.views.plot import ScopePlot


def drawn(plot, name="ch1"):
    x, y = plot.curves[name].getData()
    return np.asarray(x), np.asarray(y)


class EnvelopeDrawing(unittest.TestCase):
    def setUp(self):
        ah.qapp()
        self.plot = ScopePlot()
        self.t = np.arange(50) * 1e-3

    def test_a_clean_rising_ramp_has_no_teeth(self):
        bottom = np.arange(50) * 0.1                 # each column spans 0.1 and the next starts where it ends
        self.plot.set_envelope("ch1", self.t, bottom + 0.1, bottom)
        x, y = drawn(self.plot)
        self.assertEqual(len(y), 100)
        self.assertTrue(np.all(np.diff(y) >= -1e-12), "the drawn line goes down on a rising signal")

    def test_a_clean_falling_ramp_has_no_teeth(self):
        top = 5.0 - np.arange(50) * 0.1
        self.plot.set_envelope("ch1", self.t, top, top - 0.1)
        x, y = drawn(self.plot)
        self.assertTrue(np.all(np.diff(y) <= 1e-12), "the drawn line goes up on a falling signal")

    def test_every_column_still_shows_its_whole_span(self):
        rng = np.random.default_rng(1)
        mid = np.sin(np.arange(50) / 5.0)
        top, bottom = mid + rng.uniform(0.1, 0.5, 50), mid - rng.uniform(0.1, 0.5, 50)
        self.plot.set_envelope("ch1", self.t, top, bottom)
        x, y = drawn(self.plot)
        np.testing.assert_allclose(x[0::2], self.t)
        np.testing.assert_allclose(x[1::2], self.t)
        np.testing.assert_allclose(np.maximum(y[0::2], y[1::2]), top)
        np.testing.assert_allclose(np.minimum(y[0::2], y[1::2]), bottom)

    def test_a_sine_changes_direction_at_its_peaks(self):
        mid = np.sin(np.linspace(0, 2 * np.pi, 50))
        step = np.abs(np.gradient(mid)) / 2
        self.plot.set_envelope("ch1", self.t, mid + step, mid - step)
        x, y = drawn(self.plot)
        up = np.diff(y)[:20]                         # the first quarter rises
        self.assertTrue(np.all(up >= -1e-9))

    def test_one_column_and_none(self):
        self.plot.set_envelope("ch1", self.t[:1], np.array([1.0]), np.array([0.5]))
        x, y = drawn(self.plot)
        self.assertEqual(sorted(y.tolist()), [0.5, 1.0])
        self.plot.set_envelope("ch1", self.t[:0], np.array([]), np.array([]))


if __name__ == "__main__":
    unittest.main()
