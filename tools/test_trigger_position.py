#!/usr/bin/env python3
"""tools/trigger_position.py without a scope: the pulse, the pair read, the edge finder and the fit."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np  # noqa: E402

import trigger_position as tp  # noqa: E402


class Pulse(unittest.TestCase):
    def test_one_pulse_per_hundred_divisions(self):
        levels, ns = tp.pulse_wave("500us")
        self.assertEqual((len(levels), sum(levels), levels[0], levels[-1]), (8192, 256, 1, 0))
        self.assertEqual(ns, round(100 * 500e-6 * 1e9 / 8192))           # 6104 ns: a period of 50 ms

    def test_a_time_base_the_generator_cannot_follow_is_refused_before_anything_is_sent(self):
        with self.assertRaises(ValueError):
            tp.pulse_wave("1.0us")                                        # 12 ns per sample: under 40
        with self.assertRaises(ValueError):
            tp.pulse_wave("200ms")


class Record(unittest.TestCase):
    def test_pairs(self):
        ch1, ch2 = tp.pairs(bytes([1, 255, 2, 254, 3, 128]))
        self.assertEqual((list(ch1), list(ch2)), ([1, 2, 3], [-1, -2, -128]))

    def test_the_one_rising_edge(self):
        a = np.full(8000, -60, dtype=np.int8)
        a[3936:3936 + 700] = 60
        self.assertEqual(tp.rising_edges(a), [3936])

    def test_noise_without_an_edge_finds_none(self):
        rng = np.random.default_rng(1)
        self.assertEqual(tp.rising_edges(rng.integers(-5, 5, 4000)), [])

    def test_two_edges_are_both_named(self):
        a = np.full(4000, -50)
        a[100:200] = 50
        a[2100:2200] = 50
        self.assertEqual(tp.rising_edges(a), [100, 2100])


class Fit(unittest.TestCase):
    def test_a_straight_line_through_the_offsets(self):
        rows = [("8K", "500us", h, 8000, int(4000 - 64 - 50 * h)) for h in (0.0, 2.0, -2.0)]
        rows.append(("4K", "500us", 0.0, 4000, None))                    # a capture without one edge: left out
        f = tp.fit(rows)
        self.assertEqual(list(f), [("8K", "500us")])
        self.assertAlmostEqual(f[("8K", "500us")]["at0_minus_half"], -64.0)
        self.assertAlmostEqual(f[("8K", "500us")]["per_div"], -50.0)
        self.assertAlmostEqual(f[("8K", "500us")]["miss"], 0.0)


if __name__ == "__main__":
    unittest.main()
