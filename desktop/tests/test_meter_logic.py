"""The multimeter panel's arithmetic, with no scope and no window: reading the replies (functions,
ranges, units, overload, REL), MIN / AVG / MAX / count, the charge counter, the trend's columns
and their memory bound, and the log file written, cut off and read back."""
import datetime
import math
import os
import shutil
import tempfile
import unittest

import helpers  # noqa: F401  (puts desktop/ on the import path)
import numpy as np

from scopeapp import meterlog, meterread, meterstats, metertrend
from scopeapp.meterread import OHM, OVERLOAD, VALUE, ZERO_OR_OL

F = meterread.BY_KEY
BAD = "��"                                # what the link's ASCII reader makes of the ohm sign


class Functions(unittest.TestCase):
    def test_the_eight_functions_and_what_selects_each(self):
        self.assertEqual([(f.key, f.short, f.unit, f.path, f.word) for f in meterread.FUNCTIONS], [
            ("dcv", "DCV", "V", ":DMM:CONFigure:VOLTage", "DC"), ("acv", "ACV", "V", ":DMM:CONFigure:VOLTage", "AC"),
            ("dca", "DCA", "A", ":DMM:CONFigure:CURRent", "DC"), ("aca", "ACA", "A", ":DMM:CONFigure:CURRent", "AC"),
            ("res", "R", OHM, ":DMM:CONFigure", "RESistance"), ("cont", "CONT", OHM, ":DMM:CONFigure", "CONTinuity"),
            ("diode", "DIODE", "V", ":DMM:CONFigure", "DIODe"), ("cap", "CAP", "F", ":DMM:CONFigure", "CAPacitance")])
        from scopelink.table import build_set
        for f in meterread.FUNCTIONS:                           # each is a command the table builds
            self.assertEqual(str(build_set(f.path, f.word)), f"{f.path} {f.word}")

    def test_each_query_names_its_own_group_and_says_error_for_the_rest(self):
        self.assertIs(meterread.function_from(":DMM:CONFigure:VOLTage", "DC"), F["dcv"])
        self.assertIs(meterread.function_from(":DMM:CONFigure:VOLTage", "AC\n"), F["acv"])
        self.assertIs(meterread.function_from(":DMM:CONFigure:CURRent", "DC"), F["dca"])
        self.assertIs(meterread.function_from(":DMM:CONFigure:CURRent", " AC "), F["aca"])
        for word, key in (("RESistance", "res"), ("DIODe", "diode"), ("CONTinuity", "cont"), ("CAPacitance", "cap")):
            self.assertIs(meterread.function_from(":DMM:CONFigure", word), F[key])
        for path in (":DMM:CONFigure", ":DMM:CONFigure:VOLTage", ":DMM:CONFigure:CURRent"):
            self.assertIsNone(meterread.function_from(path, "error"))
        for path, bad in ((":DMM:CONFigure", "DC"), (":DMM:CONFigure:VOLTage", "RESistance"), (":DMM:CONFigure", ""),
                          (":DMM:CONFigure:CURRent", "dc"), (":DMM:CONFigure", "ERROR"), (":DMM:CONFigure", None)):
            with self.assertRaises(meterread.ReadError, msg=(path, bad)):
                meterread.function_from(path, bad)


class Ranges(unittest.TestCase):
    def test_every_label_of_the_firmware(self):
        for reply, label, shown, full in (("200mV", "200mV", "200 mV", 0.2), ("2V", "2V", "2 V", 2.0), ("1000V", "1000V", "1000 V", 1000.0),
                                          ("750V", "750V", "750 V", 750.0), ("200mA", "200mA", "200 mA", 0.2), ("10A", "10A", "10 A", 10.0),
                                          ("200" + BAD, "200" + OHM, "200 Ω", 200.0), ("2k" + BAD, "2k" + OHM, "2 kΩ", 2e3),
                                          ("100M" + BAD, "100M" + OHM, "100 MΩ", 1e8), ("20k" + OHM, "20k" + OHM, "20 kΩ", 2e4),
                                          ("20nF", "20nF", "20 nF", 2e-8), ("2uF", "2uF", "2 µF", 2e-6), ("20mF", "20mF", "20 mF", 2e-2)):
            self.assertEqual(meterread.clean_range(reply), label, reply)
            self.assertEqual(meterread.range_text(label), shown)
            self.assertAlmostEqual(meterread.full_scale(label), full)

    def test_the_blank_of_diode_and_continuity(self):
        self.assertEqual(meterread.clean_range(" "), "")
        self.assertEqual(meterread.clean_range(""), "")
        self.assertEqual(meterread.range_text(""), "–")
        self.assertIsNone(meterread.full_scale(""))

    def test_what_is_no_label(self):
        for bad in ("OFF", "error", "2 V", "V", "20X", "1e3", None, 5, "200" + BAD + "x"):
            with self.assertRaises(meterread.ReadError, msg=repr(bad)):
                meterread.clean_range(bad)

    def test_the_input_is_read_from_the_label(self):
        self.assertEqual(meterread.input_of(F["dcv"], "200mV"), "mV")
        self.assertEqual(meterread.input_of(F["acv"], "750V"), "V")
        self.assertEqual(meterread.input_of(F["dca"], "200mA"), "mA")
        self.assertEqual(meterread.input_of(F["aca"], "10A"), "A")
        self.assertEqual(meterread.input_of(F["res"], "2k" + OHM), "")
        self.assertEqual(meterread.input_of(F["dcv"], ""), "")          # not known yet
        self.assertEqual(meterread.input_of(None, "2V"), "")

    def test_which_functions_have_a_range_to_step(self):
        self.assertTrue(meterread.can_step_range(F["dcv"], "20V"))
        self.assertTrue(meterread.can_step_range(F["acv"], "750V"))
        self.assertTrue(meterread.can_step_range(F["res"], "200" + OHM))
        for function, label in ((F["dcv"], "200mV"), (F["dca"], "10A"), (F["dca"], "200mA"), (F["cap"], "20nF"), (F["diode"], ""),
                                (F["cont"], ""), (None, "2V"), (F["dcv"], "")):
            self.assertFalse(meterread.can_step_range(function, label), (function, label))


class Readings(unittest.TestCase):
    def test_numbers_in_base_units(self):
        for reply, value in (("1.2345e+00", 1.2345), ("-4.0000e+00", -4.0), ("9.9800e+03", 9980.0), ("4.7000e-08", 4.7e-8),
                             ("1.9999e-01", 0.19999), ("1.2340e+07", 1.234e7), (" 5.0000e-02\n", 0.05), ("1.0000e-04", 1e-4)):
            r = meterread.parse_reading(reply)
            self.assertEqual((r.kind, r.value), (VALUE, value), reply)
            self.assertTrue(r.is_value)

    def test_plus_zero_is_zero_or_overload_and_never_a_number(self):
        """`:DMM:MEAS?` prints 0.0000e+00 for the screen text OL (atof) and for a display of zeros."""
        for reply in ("0.0000e+00", "0.0000e+00\n", "+0.0000e+00", "0.0000E+00", "0", "0.0", "0e0"):
            r = meterread.parse_reading(reply)
            self.assertEqual(r.kind, ZERO_OR_OL, reply)
            self.assertFalse(r.is_value)

    def test_a_zero_with_a_minus_sign_can_only_be_a_reading(self):
        r = meterread.parse_reading("-0.0000e+00")
        self.assertEqual((r.kind, r.value), (VALUE, 0.0))
        self.assertEqual(math.copysign(1.0, r.value), 1.0)

    def test_the_text_ol_is_an_overload(self):
        for reply in ("OL", " OL ", "ol", "0L", "OL\n"):
            self.assertEqual(meterread.parse_reading(reply).kind, OVERLOAD, reply)

    def test_what_is_no_reading(self):
        for bad in ("", "error", "OFF", "1.2.3", "nan", "inf", "-inf", "1e999", "12 V", "1,5", None, 5, 1.5, b"1.0"):
            with self.assertRaises(meterread.ReadError, msg=repr(bad)):
                meterread.parse_reading(bad)

    def test_shown_with_the_digits_of_the_scopes_own_screen(self):
        for value, key, label, expected in (
                (1.2345, "dcv", "2V", "1.2345 V"), (12.345, "dcv", "20V", "12.345 V"), (150.0, "dcv", "200V", "150.00 V"),
                (999.9, "dcv", "1000V", "999.9 V"), (230.0, "acv", "750V", "230.0 V"), (0.12346, "dcv", "200mV", "123.46 mV"),
                (-4.0, "dcv", "20V", "−4.000 V"), (0.0123, "dca", "200mA", "12.30 mA"), (1.234, "dca", "10A", "1.234 A"),
                (47.11, "res", "200" + OHM, "47.11 Ω"), (9980.0, "res", "20k" + OHM, "9.980 kΩ"),
                (1.5e6, "res", "2M" + OHM, "1.5000 MΩ"), (4.7e7, "res", "100M" + OHM, "47.00 MΩ"),
                (4.7e-9, "cap", "20nF", "4.700 nF"), (4.7e-8, "cap", "200nF", "47.00 nF"), (2.2e-6, "cap", "20uF", "2.200 µF"),
                (2.2e-4, "cap", "2mF", "0.2200 mF"), (0.612, "diode", "", "0.6120 V"), (0.5, "cont", "", "0.50 Ω")):
            self.assertEqual(meterread.text(value, F[key], label), expected)

    def test_shown_without_a_known_range_with_five_digits(self):
        for value, key, expected in ((1.2345, "dcv", "1.2345 V"), (12.345, "dcv", "12.345 V"), (0.05, "dcv", "50.000 mV"),
                                     (9980.0, "res", "9.9800 kΩ"), (4.7e-8, "cap", "47.000 nF"), (2.5e6, "res", "2.5000 MΩ"),
                                     (0.0, "dcv", "0.0000 V"), (-0.00012, "dca", "−120.00 µA")):
            self.assertEqual(meterread.text(value, F[key]), expected)

    def test_signed_and_nothing(self):
        self.assertEqual(meterread.text(0.5, F["dcv"], "20V", signed=True), "+0.500 V")
        self.assertEqual(meterread.text(-0.5, F["dcv"], "20V", signed=True), "−0.500 V")
        self.assertEqual(meterread.text(-0.00001, F["dcv"], "20V"), "0.000 V")          # no minus in front of zeros
        self.assertEqual(meterread.show(None, F["dcv"], "20V"), ("–", "V"))
        self.assertEqual(meterread.show(float("nan"), F["res"]), ("–", OHM))
        self.assertEqual(meterread.show(1.0, None), ("1.0000", ""))


class Rel(unittest.TestCase):
    def test_off_and_the_reference_as_the_screen_has_it(self):
        self.assertIsNone(meterread.parse_rel("OFF"))
        self.assertIsNone(meterread.parse_rel(" OFF\n"))
        for reply, value, shown in (("12.345 V", 12.345, "12.345 V"), ("1.2345 V", 1.2345, "1.2345 V"),
                                    ("-0.6120 V", -0.612, "−0.6120 V"), ("09.980 k" + BAD, 9980.0, "9.980 kΩ"),
                                    ("000.00 " + BAD, 0.0, "0.00 Ω"), ("123.46 mV", 0.12346, "123.46 mV"),
                                    ("012.30 mA", 0.0123, "12.30 mA"), ("047.00 nF", 4.7e-8, "47.00 nF"),
                                    ("2.2000 uF", 2.2e-6, "2.2000 µF"), ("01.500 M" + OHM, 1.5e6, "1.500 MΩ")):
            ref = meterread.parse_rel(reply)
            self.assertAlmostEqual(ref.value, value, places=12, msg=reply)
            self.assertEqual(ref.text, shown)

    def test_what_is_no_rel_reply_and_hold(self):
        for bad in ("ON", "error", "", "V", None):
            with self.assertRaises(meterread.ReadError, msg=repr(bad)):
                meterread.parse_rel(bad)
        self.assertEqual((meterread.parse_hold("ON"), meterread.parse_hold("OFF\n")), (True, False))
        for bad in ("on", "1", "", None):
            with self.assertRaises(meterread.ReadError, msg=repr(bad)):
                meterread.parse_hold(bad)


class Statistics(unittest.TestCase):
    def test_min_avg_max_and_count(self):
        s = meterstats.Stats()
        self.assertEqual((s.count, s.minimum, s.maximum, s.mean), (0, None, None, None))
        for v in (12.30, 12.35, 12.28, 12.41):
            s.add(v)
        self.assertEqual((s.count, s.minimum, s.maximum), (4, 12.28, 12.41))
        self.assertAlmostEqual(s.mean, 12.335, places=12)

    def test_what_is_no_number_is_counted_apart_and_never_enters(self):
        s = meterstats.Stats()
        s.add(5.0)
        s.leave_out("OL")
        s.leave_out("0/OL")
        s.leave_out("0/OL")
        s.add(float("nan"))
        s.add(7.0)
        self.assertEqual((s.count, s.minimum, s.maximum, s.mean), (2, 5.0, 7.0, 6.0))
        self.assertEqual(s.left_out, {"OL": 1, "0/OL": 2, "not a number": 1})
        self.assertEqual(s.skipped, 4)

    def test_reset(self):
        s = meterstats.Stats()
        s.add(1.0)
        s.leave_out("OL")
        s.reset()
        self.assertEqual((s.count, s.minimum, s.maximum, s.mean, s.left_out), (0, None, None, None, {}))

    def test_the_average_stays_exact_over_a_long_run(self):
        s = meterstats.Stats()
        s.add(1e9)
        for _ in range(100000):
            s.add(0.1)
        s.add(-1e9)
        self.assertAlmostEqual(s.total, 10000.0, places=6)

    def test_rows_of_a_file_merge_into_the_same_figures(self):
        whole, parts = meterstats.Stats(), meterstats.Stats()
        for row in ((1.0, 2.0, 3.0), (10.0, 0.5), (4.0,)):
            for v in row:
                whole.add(v)
            parts.merge(len(row), min(row), max(row), sum(row) / len(row))
        parts.merge(0, None, None, None)
        self.assertEqual((parts.count, parts.minimum, parts.maximum), (whole.count, whole.minimum, whole.maximum))
        self.assertAlmostEqual(parts.mean, whole.mean, places=12)


class ChargeCounter(unittest.TestCase):
    def test_trapezoids_between_readings(self):
        c = meterstats.Charge()
        self.assertEqual(c.paused, "no reading yet")
        for t, amps in ((0.0, 1.0), (1.0, 1.0), (2.0, 3.0)):
            c.add(t, amps)
        self.assertAlmostEqual(c.coulombs, 1.0 + 2.0)
        self.assertAlmostEqual(c.amp_hours, 3.0 / 3600)
        self.assertEqual((c.measured, c.paused, c.pauses), (2.0, "", 0))

    def test_it_is_signed(self):
        c = meterstats.Charge()
        for t, amps in ((0.0, 2.0), (1.0, 2.0), (2.0, -2.0), (3.0, -2.0), (4.0, -2.0)):
            c.add(t, amps)
        self.assertAlmostEqual(c.coulombs, 2.0 + 0.0 - 2.0 - 2.0)

    def test_a_gap_of_more_than_two_seconds_is_not_bridged(self):
        c = meterstats.Charge()
        c.add(0.0, 1.0)
        c.add(1.0, 1.0)
        c.idle(2.5)
        self.assertEqual(c.paused, "")
        c.idle(3.5)                                             # the last reading is too old to join to
        self.assertEqual(c.paused, "no reading for more than 2 s")
        c.add(10.0, 1.0)                                        # nine seconds nobody measured: nothing for them
        self.assertAlmostEqual(c.coulombs, 1.0)
        self.assertEqual((c.measured, c.pauses, c.paused), (1.0, 1, ""))
        c.add(12.0, 1.0)                                        # exactly two seconds still joins
        self.assertAlmostEqual(c.coulombs, 3.0)

    def test_an_overload_stops_it_and_the_next_pair_starts_afresh(self):
        c = meterstats.Charge()
        c.add(0.0, 1.0)
        c.add(1.0, 1.0)
        c.gap("overload")
        self.assertEqual((c.paused, c.pauses), ("overload", 1))
        c.gap("overload")                                       # still the same pause
        self.assertEqual(c.pauses, 1)
        c.add(1.5, 5.0)                                         # not joined to the reading before the overload
        self.assertAlmostEqual(c.coulombs, 1.0)
        c.add(2.5, 5.0)
        self.assertAlmostEqual(c.coulombs, 6.0)
        self.assertEqual(c.measured, 2.0)

    def test_a_clock_that_does_not_move_adds_nothing(self):
        c = meterstats.Charge()
        c.add(5.0, 1.0)
        c.add(5.0, 1.0)
        c.add(4.0, 1.0)
        self.assertEqual(c.coulombs, 0.0)

    def test_restore_and_reset(self):
        c = meterstats.Charge()
        c.restore(-0.25, measured=1800.0)
        self.assertEqual((c.amp_hours, c.measured, c.paused), (-0.25, 1800.0, "opened from a file"))
        c.reset()
        self.assertEqual((c.coulombs, c.measured, c.pauses), (0.0, 0.0, 0))

    def test_as_text(self):
        self.assertEqual(meterstats.charge_text(1.23456), "+1.2346 Ah")
        self.assertEqual(meterstats.charge_text(-0.01234), "−12.340 mAh")
        self.assertEqual(meterstats.charge_text(0.0000005), "+0.50 µAh")
        self.assertEqual(meterstats.charge_text(0.0), "+0.00 µAh")


class TrendColumns(unittest.TestCase):
    def test_readings_fall_into_columns_by_time(self):
        t = metertrend.Trend(capacity=8, dt=1.0)
        for when, value in ((100.0, 5.0), (100.4, 7.0), (100.9, 6.0), (102.5, 1.0)):
            t.add(when, value)
        times, lo, hi, mean, n, marks = t.columns()
        self.assertEqual(list(times), [100.0, 101.0, 102.0])
        self.assertEqual((lo[0], hi[0], mean[0], n[0]), (5.0, 7.0, 6.0, 3))
        self.assertTrue(np.isnan(lo[1]) and np.isnan(hi[1]) and np.isnan(mean[1]) and n[1] == 0)     # nothing came: a gap
        self.assertEqual((lo[2], hi[2], n[2]), (1.0, 1.0, 1))
        self.assertEqual((t.start, t.end, t.span, t.used), (100.0, 103.0, 3.0, 3))
        self.assertEqual(t.limits(), (1.0, 7.0))

    def test_columns_join_two_by_two_and_keep_every_extreme(self):
        t = metertrend.Trend(capacity=8, dt=1.0)
        values = [3.0, 9.0, -4.0, 1.0, 2.0, 2.5, 8.0, 0.0]
        for k, v in enumerate(values):
            t.add(k + 0.5, v)
        self.assertEqual((t.dt, t.used, t.joins), (1.0, 8, 0))
        t.add(8.5, 5.0)                                         # past the last column
        self.assertEqual((t.dt, t.used, t.joins), (2.0, 5, 1))
        times, lo, hi, mean, n, marks = t.columns()
        self.assertEqual(list(times), [0.5, 2.5, 4.5, 6.5, 8.5])
        self.assertEqual(list(lo), [3.0, -4.0, 2.0, 0.0, 5.0])
        self.assertEqual(list(hi), [9.0, 1.0, 2.5, 8.0, 5.0])
        self.assertEqual(list(mean), [6.0, -1.5, 2.25, 4.0, 5.0])
        self.assertEqual(list(n), [2, 2, 2, 2, 1])
        self.assertEqual(t.limits(), (-4.0, 9.0))

    def test_memory_is_the_same_after_a_minute_and_after_a_day(self):
        t = metertrend.Trend()
        size = t.nbytes
        self.assertLess(size, 200_000)
        rng = np.random.default_rng(3)
        when, low, high = 1_000_000.0, math.inf, -math.inf
        for k in range(86400):                                  # a reading every second for a day
            v = float(rng.normal(12.0, 0.2))
            low, high = min(low, v), max(high, v)
            t.add(when + k, v)
            if k == 60:
                self.assertEqual((t.dt, t.used), (0.25, 241))
        self.assertEqual(t.nbytes, size)
        self.assertEqual((t.capacity, len(t.lo)), (3600, 3600))
        self.assertTrue(t.capacity // 2 <= t.used <= t.capacity)
        self.assertEqual(t.dt, 32.0)                            # 0.25 s doubled seven times
        self.assertAlmostEqual(t.span, 86400, delta=t.dt)
        self.assertEqual(t.limits(), (low, high))               # no extreme was lost on the way
        times, lo, hi, mean, n, marks = t.columns()
        self.assertEqual(int(n.sum()), 86400)
        self.assertAlmostEqual(float((mean * n).sum() / n.sum()), 12.0, delta=0.01)

    def test_what_is_no_number_is_marked_where_it_was(self):
        t = metertrend.Trend(capacity=8, dt=1.0)
        t.add(0.0, 1.0)                                         # the first reading is where column 0 begins
        t.mark(1.5)
        t.mark(1.6)
        t.add(2.1, 3.0)
        times, lo, hi, mean, n, marks = t.columns()
        self.assertEqual(list(marks), [0, 2, 0])
        self.assertEqual(list(n), [1, 0, 1])
        self.assertTrue(np.isnan(lo[1]))
        for k in range(3, 20):
            t.add(k + 0.2, 1.0)
        self.assertGreater(t.joins, 0)
        self.assertEqual(int(t.columns()[5].sum()), 2)          # the marks survive the joining

    def test_the_cursor_read_out(self):
        t = metertrend.Trend(capacity=8, dt=2.0)
        t.add(10.0, 4.0)
        t.add(11.0, 6.0)
        t.mark(13.0)
        self.assertEqual(t.at(10.5), dict(t0=10.0, t1=12.0, n=2, marks=0, lo=4.0, hi=6.0, mean=5.0))
        self.assertEqual(t.at(13.9), dict(t0=12.0, t1=14.0, n=0, marks=1, lo=None, hi=None, mean=None))
        self.assertIsNone(t.at(9.9))
        self.assertIsNone(t.at(14.0))
        self.assertIsNone(metertrend.Trend().at(0.0))

    def test_reset_and_a_clock_that_went_back(self):
        t = metertrend.Trend(capacity=8, dt=1.0)
        t.add(5.0, 1.0)
        t.add(4.0, 99.0)                                        # before the start: left out
        self.assertEqual(t.limits(), (1.0, 1.0))
        t.reset()
        self.assertEqual((t.used, t.start, t.limits(), t.dt), (0, None, None, 1.0))
        self.assertEqual(len(t.columns()[0]), 0)

    def test_a_row_of_a_file_fills_the_columns_it_covers(self):
        t = metertrend.Trend(capacity=16, dt=1.0)
        t.add_span(0.0, 4.0, 1.0, 9.0, 5.0, 10, marks=3)
        times, lo, hi, mean, n, marks = t.columns()
        self.assertEqual((list(lo), list(hi), list(mean)), ([1.0] * 4, [9.0] * 4, [5.0] * 4))
        self.assertEqual((list(n), list(marks)), ([3, 3, 2, 2], [3, 0, 0, 0]))
        t.add_span(4.0, 5.0, 0.0, 0.0, 0.0, 0, marks=2)         # a row with no number in it
        self.assertEqual(int(t.columns()[4][4]), 0)
        self.assertEqual(int(t.columns()[5][4]), 2)

    def test_capacity_must_be_even(self):
        for bad in (0, 2, 7):
            with self.assertRaises(ValueError):
                metertrend.Trend(capacity=bad)


class LogCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="scopeapp_meterlog_")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.path = os.path.join(self.folder, "log.csv")
        self.t0 = datetime.datetime(2026, 12, 1, 14, 3, 5, 204000).timestamp()

    def lines(self, path=None):
        with open(path or self.path, encoding="utf-8") as f:
            return f.read().splitlines()

    def log(self, interval="1s", band=None, duration=0.0, **kw):
        log = meterlog.MeterLog(sync=False, **kw)
        self.assertTrue(log.start(self.path, interval, self.t0, band=band, duration=duration))
        self.addCleanup(lambda: log.stop(self.t0 + 10 ** 6))
        return log


class LogWriting(LogCase):
    def test_head_and_one_row_per_interval(self):
        log = self.log("1s")
        self.assertEqual((log.running, log.rows, log.elapsed(self.t0 + 2.5)), (True, 0, 2.5))
        for dt, v in ((0.1, 12.30), (0.5, 12.38), (0.9, 12.34), (1.2, 12.31), (1.7, 12.29)):
            log.take(self.t0 + dt, F["dcv"], "20V", v)
        log.take(self.t0 + 2.1, F["dcv"], "20V", 12.5)
        log.stop(self.t0 + 2.4)
        self.assertEqual(self.lines(), [
            "# Scope bench multimeter log,2",
            "# started,2026-12-01T14:03:05.204",
            "# interval,1 s",
            "# exact zero,left out",
            "time,t_s,function,range,n,min,max,avg,unit,charge_Ah,flags,status",
            "2026-12-01T14:03:06.204,1.000,DCV,20V,3,12.3,12.38,12.34,V,,,ok",
            "2026-12-01T14:03:07.204,2.000,DCV,20V,2,12.29,12.31,12.3,V,,,ok",
            "2026-12-01T14:03:07.604,2.400,DCV,20V,1,12.5,12.5,12.5,V,,part,ok",
            "# stopped,2026-12-01T14:03:07.604,rows,3",
            "# end=2026-12-01T14:03:07.604,t_s=2.400,count=6,min=12.29,max=12.5,avg=12.3533333,unit=V,function=DCV"])
        self.assertEqual((log.running, log.rows, log.readings, log.error), (False, 3, 6, ""))
        self.assertAlmostEqual(log.elapsed(self.t0 + 99), 2.4, places=6)

    def test_every_reading_its_own_row(self):
        log = self.log("every")
        log.take(self.t0 + 0.104, F["res"], "20k" + OHM, 9980.0)
        log.take(self.t0 + 0.211, F["res"], "20k" + OHM, flag="0/OL")
        log.take(self.t0 + 0.317, F["res"], "100M" + OHM, 4.7e7)
        log.stop(self.t0 + 1.0)
        self.assertEqual(self.lines()[2], "# interval,every reading")
        self.assertEqual(self.lines()[5:8], [
            "2026-12-01T14:03:05.308,0.104,R,20k" + OHM + ",1,9980,9980,9980,Ohm,,,ok",
            "2026-12-01T14:03:05.415,0.211,R,20k" + OHM + ",0,,,,Ohm,,0/OL,overload",
            "2026-12-01T14:03:05.521,0.317,R,100M" + OHM + ",1,47000000,47000000,47000000,Ohm,,,ok"])

    def test_what_is_no_number_is_flagged_with_its_count_and_stays_out_of_the_figures(self):
        log = self.log("10s")
        for k in range(5):
            log.take(self.t0 + k, F["dcv"], "2V", 1.0 + k / 10)
        for k in range(5, 8):
            log.take(self.t0 + k, F["dcv"], "2V", flag="0/OL")
        log.take(self.t0 + 8, F["dcv"], "2V", flag="hold")
        log.tick(self.t0 + 9.9)
        self.assertEqual(log.rows, 0)                           # the interval is not over
        log.tick(self.t0 + 10.05)
        self.assertEqual(log.rows, 1)
        self.assertEqual(self.lines_after_save(log)[5], "2026-12-01T14:03:15.204,10.000,DCV,2V,5,1,1.4,1.2,V,,0/OL x3 hold,overload")

    def lines_after_save(self, log):
        log._save(self.t0)
        return self.lines()

    def test_a_row_of_nothing_but_overload_is_still_written_and_silence_is_one_row_of_no_data(self):
        log = self.log("1s")
        log.take(self.t0 + 0.5, F["res"], "100M" + OHM, flag="0/OL")
        log.tick(self.t0 + 1.01)
        log.tick(self.t0 + 3.0)
        log.tick(self.t0 + 5.0)                                 # four seconds in which nothing arrived
        log.take(self.t0 + 5.5, F["res"], "200" + OHM, 47.0)
        log.stop(self.t0 + 6.0)
        rows = [r.split(",") for r in self.lines()[5:-2]]
        self.assertEqual([(r[1], r[4], r[11]) for r in rows], [("1.000", "0", "overload"), ("3.000", "0", "no data"),
                                                               ("5.000", "0", "no data"), ("6.000", "1", "ok")])
        self.assertEqual(rows[0][4:8], ["0", "", "", ""])
        self.assertEqual(rows[1][4:11], ["0", "", "", "", "Ohm", "", ""])     # nothing came: no figures, no flags

    def test_silence_while_the_scopes_hold_is_on_is_held(self):
        log = self.log("1s")
        log.take(self.t0 + 0.5, F["dcv"], "20V", 12.0)
        log.set_held(True)                                      # the scope's HOLD: the readings stand still
        log.tick(self.t0 + 4.0)
        log.set_held(False)
        log.take(self.t0 + 4.5, F["dcv"], "20V", 12.1)
        log.stop(self.t0 + 5.0)
        rows = [r.split(",") for r in self.lines()[5:-2]]
        self.assertEqual([(r[1], r[11]) for r in rows], [("1.000", "ok"), ("4.000", "held"), ("5.000", "ok")])

    def test_a_jump_of_the_clock_is_one_row_not_thousands(self):
        log = self.log("1s")
        log.take(self.t0 + 0.5, F["dcv"], "20V", 12.0)
        log.tick(self.t0 + 1.1)
        log.tick(self.t0 + 8 * 3600.0)                          # the PC slept the night
        log.stop(self.t0 + 8 * 3600.0 + 0.5)
        rows = [r.split(",") for r in self.lines()[5:-2]]
        self.assertEqual([(r[1], r[11]) for r in rows], [("1.000", "ok"), ("28800.000", "no data")])

    def test_a_change_of_function_cuts_the_row(self):
        log = self.log("10s")
        log.take(self.t0 + 1, F["dcv"], "20V", 12.0)
        log.take(self.t0 + 2, F["dcv"], "20V", 12.2)
        log.take(self.t0 + 3, F["dca"], "10A", 0.5)
        log.stop(self.t0 + 4)
        rows = [r.split(",") for r in self.lines()[5:-2]]
        self.assertEqual([(r[1], r[2], r[4], r[8], r[10], r[11]) for r in rows],
                         [("3.000", "DCV", "2", "V", "part", "ok"), ("4.000", "DCA", "1", "A", "part", "other function")])
        self.assertTrue(self.lines()[-1].startswith("# end=2026-12-01T14:03:09.204,t_s=4.000,count=2,min=12,max=12.2,"
                                                    "avg=12.1,unit=V,function=DCV"))      # the log's own function only

    def test_the_charge_counter_is_written_in_dc_current_only(self):
        log = self.log("1s")
        log.set_charge(0.0125)
        log.take(self.t0 + 0.5, F["dca"], "10A", 1.5)
        log.set_charge(-0.5)
        log.tick(self.t0 + 1.1)
        log.set_charge(None)
        log.take(self.t0 + 1.5, F["dcv"], "20V", 12.0)
        log.stop(self.t0 + 2.0)
        rows = [r.split(",") for r in self.lines()[5:-2]]
        self.assertEqual([r[9] for r in rows], ["-0.5", ""])

    def test_autosave_puts_the_rows_on_the_disk_every_few_seconds(self):
        log = self.log("1s", autosave=5.0)
        self.assertEqual(len(self.lines()), 5)                  # the head is on the disk at once
        for k in range(1, 5):
            log.take(self.t0 + k - 0.5, F["dcv"], "20V", 12.0)
            log.tick(self.t0 + k + 0.01)
        self.assertEqual((log.rows, log.saved_rows), (4, 0))
        self.assertEqual(log.saved_at, self.t0)
        log.take(self.t0 + 4.5, F["dcv"], "20V", 12.0)
        log.tick(self.t0 + 5.01)
        self.assertEqual((log.rows, log.saved_rows, log.saved_at), (5, 5, self.t0 + 5.01))
        self.assertEqual(len(self.lines()), 10)                 # readable by anybody while the log still runs
        self.assertTrue(log.running)

    def test_a_file_that_cannot_be_made(self):
        log = meterlog.MeterLog(sync=False)
        self.assertFalse(log.start(os.path.join(self.folder, "no\0such", "x.csv"), "1s", self.t0)
                         if os.name != "nt" else log.start(os.path.join(self.folder, "a<b>.csv"), "1s", self.t0))
        self.assertFalse(log.running)
        self.assertIn("could not be made", log.error)
        log.take(self.t0, F["dcv"], "2V", 1.0)                  # nothing to write into: ignored
        log.stop(self.t0)

    def test_no_such_interval(self):
        with self.assertRaises(ValueError):
            meterlog.MeterLog(sync=False).start(self.path, "2s", self.t0)

    def test_on_change_a_row_when_the_reading_leaves_the_band(self):
        log = self.log("event", band=1.0)
        d = 1e-3                                                # the 20 V range: one digit is 1 mV
        for dt, v in ((0.1, 10.00), (0.2, 10.05), (0.3, 10.09), (0.4, 10.11), (0.5, 10.15), (0.6, 10.005)):
            log.take(self.t0 + dt, F["dcv"], "20V", v, digit=d)
        log.take(self.t0 + 0.7, F["dcv"], "20V", flag="OL")
        log.take(self.t0 + 0.8, F["dcv"], "20V", flag="OL")
        log.take(self.t0 + 0.9, F["dcv"], "20V", 10.005, digit=d)
        log.take(self.t0 + 1.0, F["dcv"], "200mV", 0.0, digit=1e-5)     # near zero the floor of 5 digits counts
        log.take(self.t0 + 1.1, F["dcv"], "200mV", 0.00004, digit=1e-5)
        log.take(self.t0 + 1.2, F["dcv"], "200mV", 0.00006, digit=1e-5)
        log.take(self.t0 + 1.3, F["res"], "200" + OHM, 47.0, digit=0.1)
        log.stop(self.t0 + 2.0)
        lines = self.lines()
        self.assertEqual(lines[2:5], ["# interval,on change", "# band,1 %,5 digits", "# exact zero,left out"])
        rows = [r.split(",") for r in lines[6:-2]]
        self.assertEqual([(r[1], r[7], r[10], r[11]) for r in rows], [
            ("0.100", "10", "", "ok"),                          # the first reading
            ("0.400", "10.11", "", "ok"),                       # 1.1 % from 10.00 (10.05 and 10.09 were inside)
            ("0.600", "10.005", "", "ok"),                      # 1.04 % down from 10.11 (10.15 was inside)
            ("0.700", "", "OL", "overload"),                    # no number: a row, once
            ("0.900", "10.005", "", "ok"),                      # a number again
            ("1.000", "0", "", "ok"),
            ("1.200", "6e-05", "", "ok"),                       # 6 digits from 0 (4 were inside the floor)
            ("1.300", "47", "", "other function")])
        self.assertEqual([r[4] for r in rows], ["1", "1", "1", "0", "1", "1", "1", "1"])
        self.assertEqual(lines[-1], "# end=2026-12-01T14:03:07.204,t_s=2.000,count=10,min=0,max=10.15,avg=7.04101,"
                                    "unit=V,function=DCV")      # every reading of the log's function, not only its rows
        self.assertEqual((log.rows, log.readings), (8, 11))

    def test_silence_on_change_and_every_reading_is_a_row_after_five_seconds(self):
        for interval in ("event", "every"):
            log = self.log(interval)
            log.take(self.t0 + 0.5, F["dcv"], "20V", 12.0, digit=1e-3)
            log.tick(self.t0 + 5.4)
            self.assertEqual(log.rows, 1, interval)
            log.tick(self.t0 + 5.6)
            log.tick(self.t0 + 9.0)
            log.take(self.t0 + 9.5, F["dcv"], "20V", 12.0, digit=1e-3)
            log.stop(self.t0 + 10.0)
            rows = [r.split(",") for r in self.lines()[6 if interval == "event" else 5:-2]]
            self.assertEqual([(r[1], r[11]) for r in rows], [("0.500", "ok"), ("5.500", "no data"), ("9.500", "ok")],
                             interval)

    def test_a_set_duration_stops_the_log_by_itself(self):
        log = self.log("1min", duration=600.0)
        for k in range(700):
            log.take(self.t0 + k, F["dcv"], "20V", 12.0 + (k % 10) / 100)
            log.tick(self.t0 + k)
        self.assertFalse(log.running)
        self.assertEqual(log.ended, "the set duration of 10 min is over")
        self.assertEqual(log.error, "")
        lines = self.lines()
        self.assertEqual(lines[3], "# duration,10 min")
        rows = [r.split(",") for r in lines[6:-2]]
        self.assertEqual(len(rows), 10)
        self.assertEqual((rows[-1][1], rows[-1][4], rows[-1][10]), ("600.000", "60", ""))
        self.assertEqual(lines[-2], "# stopped,2026-12-01T14:13:05.204,rows,10,the set duration of 10 min is over")
        self.assertTrue(lines[-1].startswith("# end=2026-12-01T14:13:05.204,t_s=600.000,count=600,min=12,max=12.09,"))
        self.assertAlmostEqual(log.elapsed(self.t0 + 9999), 600.0)

    def test_the_choices(self):
        self.assertEqual([key for key, _, _ in meterlog.INTERVALS], ["every", "1s", "10s", "1min", "event"])
        self.assertEqual(meterlog.BANDS, (0.1, 0.5, 1.0, 5.0))
        self.assertEqual(meterlog.BAND_DEFAULT, 1.0)
        self.assertEqual([key for key, _, _ in meterlog.DURATIONS], ["none", "10min", "1h", "8h", "24h"])
        self.assertEqual(meterlog.STATUSES, ("ok", "overload", "held", "other function", "no data"))

    def test_default_path(self):
        path = meterlog.default_path(datetime.datetime(2026, 12, 1, 14, 3, 5), self.folder)
        self.assertEqual(path, os.path.join(self.folder, "meter 2026-12-01 14-03-05.csv"))
        self.assertTrue(meterlog.DEFAULT_DIR.replace("\\", "/").endswith("desktop/meterlogs"))


class LogReading(LogCase):
    def written(self, interval="1s", stop=True):
        log = self.log(interval)
        rng = np.random.default_rng(11)
        values = []
        for k in range(600):                                    # a minute at ten readings a second
            now = self.t0 + k * 0.1
            if 200 <= k < 230:
                log.take(now, F["dca"], "10A", flag="0/OL")
            else:
                v = float(np.round(rng.normal(1.5, 0.05), 3))
                values.append(v)
                log.set_charge(len(values) * 0.0001)
                log.take(now, F["dca"], "10A", v)
            log.tick(now)
        if stop:
            log.stop(self.t0 + 60.0)
        else:
            log._save(self.t0 + 60.0)
        return log, values

    def test_read_back_row_for_row(self):
        log, values = self.written()
        got = meterlog.load(self.path)
        self.assertEqual((got.interval, got.zero, got.dropped), ("1 s", "left out", 0))
        self.assertEqual(got.started, datetime.datetime(2026, 12, 1, 14, 3, 5, 204000))
        self.assertEqual(got.stopped, datetime.datetime(2026, 12, 1, 14, 4, 5, 204000))
        self.assertEqual(len(got.rows), 60)
        self.assertEqual(sum(r.n for r in got.rows), len(values))
        self.assertEqual(sum(r.marks for r in got.rows), 30)
        first = got.rows[0]
        self.assertEqual((first.function, first.label, first.n, first.unit, first.t_s), ("DCA", "10A", 10, "A", 1.0))
        self.assertEqual((first.lo, first.hi), (min(values[:10]), max(values[:10])))
        empty = got.rows[21]
        self.assertEqual((empty.n, empty.lo, empty.hi, empty.mean, empty.flags, empty.marks), (0, None, None, None, "0/OL x10", 10))
        self.assertAlmostEqual(got.seconds, 60.0)

    def test_replayed_into_the_same_statistics_trend_and_charge(self):
        log, values = self.written()
        replay = meterlog.replay(meterlog.load(self.path))
        self.assertIs(replay.function, F["dca"])
        self.assertEqual((replay.label, replay.earlier, len(replay.rows)), ("10A", 0, 60))
        s = replay.stats
        self.assertEqual((s.count, s.minimum, s.maximum), (len(values), min(values), max(values)))
        self.assertAlmostEqual(s.mean, sum(values) / len(values), places=6)
        self.assertEqual(s.left_out, {"no number": 30})
        self.assertAlmostEqual(replay.charge, len(values) * 0.0001)
        t = replay.trend
        self.assertEqual(t.limits(), (min(values), max(values)))
        self.assertAlmostEqual(t.start, self.t0, places=3)
        self.assertAlmostEqual(t.span, 60.0, delta=0.5)
        times, lo, hi, mean, n, marks = t.columns()
        self.assertEqual((int(n.sum()), int(marks.sum())), (len(values), 30))
        gap = (times >= self.t0 + 20.2) & (times < self.t0 + 22.8)
        self.assertTrue(np.isnan(lo[gap]).all())                # the overload stretch has no line drawn through it

    def test_a_log_cut_off_by_a_crash_still_opens(self):
        log, values = self.written(stop=False)                  # never stopped: no closing line
        with open(self.path, "rb") as f:
            data = f.read()
        cut = os.path.join(self.folder, "cut.csv")
        with open(cut, "wb") as f:
            f.write(data[:-17])                                 # and the last line is half there
        got = meterlog.load(cut)
        self.assertIsNone(got.stopped)
        self.assertEqual(got.dropped, 1)
        self.assertEqual(len(got.rows), len(meterlog.load(self.path).rows) - 1)
        replay = meterlog.replay(got)
        self.assertGreater(replay.stats.count, 500)

    def test_only_the_last_function_is_replayed_and_the_rest_is_counted(self):
        log = self.log("1s")
        for k in range(30):
            log.take(self.t0 + k / 10, F["dcv"], "20V", 12.0)
        for k in range(30, 80):
            log.take(self.t0 + k / 10, F["res"], "200" + OHM, 47.0 + k / 100)
        log.stop(self.t0 + 8.0)
        replay = meterlog.replay(meterlog.load(self.path))
        self.assertIs(replay.function, F["res"])
        self.assertEqual((replay.earlier, replay.stats.count, replay.label), (3, 50, "200" + OHM))
        self.assertIsNone(replay.charge)

    def test_every_reading_replays_reading_by_reading(self):
        log = self.log("every")
        for k in range(40):
            log.take(self.t0 + k * 0.25, F["dcv"], "2V", 1.0 + k / 100)
        log.take(self.t0 + 10.0, F["dcv"], "2V", flag="0/OL")
        log.stop(self.t0 + 10.5)
        replay = meterlog.replay(meterlog.load(self.path))
        self.assertEqual((replay.stats.count, replay.stats.minimum, replay.stats.maximum), (40, 1.0, 1.39))
        self.assertEqual(int(replay.trend.columns()[4].sum()), 40)
        self.assertEqual(int(replay.trend.columns()[5].sum()), 1)

    def test_the_end_line_and_the_status_come_back(self):
        log, values = self.written()
        got = meterlog.load(self.path)
        self.assertEqual(got.version, "2")
        s = got.summary
        self.assertEqual((s.count, s.minimum, s.maximum, s.unit, s.function), (len(values), min(values), max(values), "A",
                                                                                "DCA"))
        self.assertAlmostEqual(s.mean, sum(values) / len(values), places=6)
        self.assertEqual(s.time, datetime.datetime(2026, 12, 1, 14, 4, 5, 204000))
        self.assertEqual({r.status for r in got.rows}, {"ok", "overload"})
        self.assertEqual(got.rows[21].status, "overload")
        self.assertEqual((got.band, got.duration, got.stop_why), ("", None, ""))

    def test_a_version_1_log_still_opens(self):
        old = os.path.join(self.folder, "old.csv")
        with open(old, "w", encoding="utf-8", newline="") as f:
            f.write("# Scope bench multimeter log,1\n# started,2026-12-01T14:03:05.204\n# interval,1 s\n"
                    "# exact zero,left out\ntime,t_s,function,range,n,min,max,avg,unit,charge_Ah,flags\n"
                    "2026-12-01T14:03:06.204,1.000,DCV,20V,3,12.3,12.38,12.34,V,,\n"
                    "2026-12-01T14:03:07.204,2.000,DCV,20V,2,12.29,12.31,12.3,V,,0/OL x2\n"
                    "2026-12-01T14:03:07.604,2.400,R,200" + OHM + ",1,47,47,47,Ohm,,part\n"
                    "# stopped,2026-12-01T14:03:07.604,rows,3\n")
        got = meterlog.load(old)
        self.assertEqual((got.version, got.interval, got.summary, got.dropped), ("1", "1 s", None, 0))
        self.assertEqual([(r.n, r.flags, r.status) for r in got.rows],
                         [(3, "", "ok"), (2, "0/OL x2", "overload"), (1, "part", "other function")])
        self.assertEqual(got.stopped, datetime.datetime(2026, 12, 1, 14, 3, 7, 604000))
        replay = meterlog.replay(got)
        self.assertEqual((replay.function, replay.stats.count, replay.earlier), (F["res"], 1, 2))

    def test_a_log_of_a_newer_version_says_so(self):
        newer = os.path.join(self.folder, "newer.csv")
        with open(newer, "w", encoding="utf-8", newline="") as f:
            f.write("# Scope bench multimeter log,3\n# started,2026-12-01T14:03:05.204\ntime,t_s,something,else\n")
        with self.assertRaises(meterlog.NotALog) as caught:
            meterlog.load(newer)
        self.assertIn("newer version", str(caught.exception))

    def test_a_log_on_change_replays_with_the_numbers_of_its_end_line(self):
        log = self.log("event", band=5.0)
        for k in range(100):
            log.take(self.t0 + k * 0.1, F["dcv"], "20V", 12.0 + (k % 3) * 0.01, digit=1e-3)
        log.take(self.t0 + 10.0, F["dcv"], "20V", 14.0, digit=1e-3)
        log.stop(self.t0 + 11.0)
        got = meterlog.load(self.path)
        self.assertEqual((got.interval, got.band), ("on change", "5 %"))
        self.assertEqual(len(got.rows), 2)
        replay = meterlog.replay(got)
        self.assertEqual((replay.stats.count, replay.stats.minimum, replay.stats.maximum), (101, 12.0, 14.0))
        self.assertEqual(int(replay.trend.columns()[4].sum()), 2)           # the trend: the rows

    def test_rows_of_silence_are_gaps_in_the_replay(self):
        log = self.log("1s")
        log.take(self.t0 + 0.5, F["dcv"], "20V", 12.0)
        log.tick(self.t0 + 6.0)
        log.take(self.t0 + 6.5, F["dcv"], "20V", 12.2)
        log.stop(self.t0 + 7.0)
        replay = meterlog.replay(meterlog.load(self.path))
        self.assertEqual((replay.stats.count, replay.stats.skipped, len(replay.rows)), (2, 0, 3))
        self.assertEqual(int(replay.trend.columns()[5].sum()), 0)            # no marks: silence is no reading at all

    def test_what_is_no_log(self):
        other = os.path.join(self.folder, "other.csv")
        with open(other, "w", encoding="utf-8") as f:
            f.write("time,CH1,CH2\n0,1,2\n")
        with self.assertRaises(meterlog.NotALog):
            meterlog.load(other)
        with open(other, "w", encoding="utf-8") as f:
            f.write("")
        with self.assertRaises(meterlog.NotALog):
            meterlog.load(other)
        with self.assertRaises(OSError):
            meterlog.load(os.path.join(self.folder, "missing.csv"))

    def test_an_empty_log_replays_to_nothing(self):
        log = self.log("1s")
        log.stop(self.t0 + 1.0)
        replay = meterlog.replay(meterlog.load(self.path))
        self.assertEqual((replay.function, replay.stats.count, replay.charge), (None, 0, None))
        self.assertEqual([r.status for r in replay.rows], ["no data"])     # its one second: nothing came

    def test_the_list_of_saved_logs(self):
        self.written()
        os.utime(self.path, (self.t0, self.t0))
        newer = os.path.join(self.folder, "newer.csv")
        shutil.copy(self.path, newer)
        os.utime(newer, (self.t0 + 100, self.t0 + 100))
        with open(os.path.join(self.folder, "notes.txt"), "w") as f:
            f.write("x")
        self.assertEqual([name for _, name, _ in meterlog.saved_logs(self.folder)], ["newer", "log"])
        self.assertEqual(meterlog.saved_logs(os.path.join(self.folder, "none")), [])


if __name__ == "__main__":
    unittest.main()
