"""The holds the Multimeter page keeps itself, with no scope and no window: the size of one digit of
a reading, and Delayed, Stable and Auto hold (scopeapp.meterhold) fed reading by reading."""
import unittest

import helpers  # noqa: F401  (puts desktop/ on the import path)

from scopeapp import meterhold as mh, meterread as mr
from scopeapp.meterread import OHM

F = mr.BY_KEY


def value(v, text="", unit=""):
    return mr.Reading(mr.VALUE, v, text, unit)


OL = mr.Reading(mr.OVERLOAD, text="OL")
ZERO_OR_OL = mr.Reading(mr.ZERO_OR_OL)


class Digits(unittest.TestCase):
    def test_from_the_scopes_own_text(self):
        """The combined reply gives the screen's digits and unit: the last digit is the size."""
        for text, unit, size in (("12.345", "V", 1e-3), ("12.34", "mV", 1e-5), ("119.6", OHM, 0.1),
                                 ("9.980", "k" + OHM, 1.0), ("−0.0123", "V", 1e-4), ("47.0", "nF", 1e-10),
                                 ("1.250", "µA", 1e-9), ("230", "V", 1.0)):
            self.assertAlmostEqual(mr.digit(value(1.0, text, unit)), size, delta=size * 1e-9, msg=(text, unit))

    def test_from_the_range_when_the_reply_has_no_text(self):
        """:DMM:MEAS? gives five digits in exponent form: the range says how many the screen has."""
        self.assertAlmostEqual(mr.digit(value(12.345), F["dcv"], "20V"), 1e-3)
        self.assertAlmostEqual(mr.digit(value(0.1234), F["dcv"], "200mV"), 1e-5)
        self.assertAlmostEqual(mr.digit(value(9980.0), F["res"], "20k" + OHM), 1.0)
        self.assertAlmostEqual(mr.digit(value(0.612), F["diode"], ""), 1e-4)
        self.assertAlmostEqual(mr.digit(ZERO_OR_OL, F["dcv"], "2V"), 1e-4)      # a 0 or OL has the range's digit too

    def test_without_a_known_range_five_significant_digits(self):
        self.assertAlmostEqual(mr.digit(value(12.345), F["dcv"], ""), 1e-3)
        self.assertAlmostEqual(mr.digit(value(4.7e-8), F["cap"], ""), 1e-12)
        self.assertIsNone(mr.digit(OL, F["dcv"], ""))
        self.assertIsNone(mr.digit(None))


class HoldCase(unittest.TestCase):
    def hold(self, mode, delay=None, start=100.0):
        h = mh.AppHold()
        h.set_mode(mode, start, delay)
        return h

    def feed(self, h, t, reading, digit=1e-3, item=None):
        return h.feed(t, reading, item if item is not None else ("item", t), digit)


class Delayed(HoldCase):
    def test_the_first_reading_after_the_delay_is_held(self):
        h = self.hold(mh.DELAYED, 3)
        self.assertEqual((h.mode, h.state, h.delay, h.due), (mh.DELAYED, "armed", 3, 103.0))
        for k in range(29):                                     # 2.9 s of readings: nothing yet
            self.assertIsNone(self.feed(h, 100.1 + k / 10, value(1.0 + k)))
        self.assertAlmostEqual(h.left(102.5), 0.5)
        self.assertEqual(self.feed(h, 103.05, value(7.5)), "held")
        self.assertEqual((h.state, h.item, h.value, h.held_at), ("held", ("item", 103.05), 7.5, 103.05))
        self.assertIsNone(self.feed(h, 104.0, value(99.0)))      # it stays: Delayed lets go only when you say
        self.assertEqual(h.item, ("item", 103.05))

    def test_any_reading_is_held_even_an_overload(self):
        h = self.hold(mh.DELAYED, 1)
        self.assertEqual(self.feed(h, 101.5, OL), "held")
        self.assertIsNone(h.value)

    def test_the_default_and_the_limits_of_the_delay(self):
        self.assertEqual(self.hold(mh.DELAYED).delay, 6)
        self.assertEqual(self.hold(mh.DELAYED, 0).delay, 1)
        self.assertEqual(self.hold(mh.DELAYED, 99).delay, 60)
        self.assertEqual((mh.DELAY_MIN, mh.DELAY_DEFAULT, mh.DELAY_MAX), (1, 6, 60))

    def test_release_counts_down_again(self):
        h = self.hold(mh.DELAYED, 2)
        self.feed(h, 102.1, value(1.0))
        h.release(110.0)
        self.assertEqual((h.state, h.item, h.due), ("armed", None, 112.0))
        self.assertIsNone(self.feed(h, 111.0, value(2.0)))
        self.assertEqual(self.feed(h, 112.0, value(3.0)), "held")


class Stable(HoldCase):
    def test_held_once_the_readings_stayed_within_five_digits_for_a_second(self):
        h = self.hold(mh.STABLE)
        t, events = 100.0, []
        for v in (1.000, 1.020, 1.040, 1.2345, 1.2347, 1.2349, 1.2346):       # moving, then settling
            t += 0.2
            events.append(self.feed(h, t, value(v)))
        self.assertEqual(events, [None] * 7)                    # 0.6 s within 5 digits so far
        for v in (1.2348, 1.2345):
            t += 0.2
            events.append(self.feed(h, t, value(v)))
        self.assertEqual(events[-2:], [None, "held"])           # 1.0 s: 1.2345 .. 1.2349 is 4 digits wide
        self.assertEqual((h.state, h.value), ("held", 1.2345))
        self.assertIsNone(self.feed(h, t + 0.2, value(5.0)))    # Stable stays held until you let go
        self.assertEqual(h.value, 1.2345)

    def test_three_readings_at_least(self):
        """Two readings a second apart are not enough, however equal."""
        h = self.hold(mh.STABLE)
        self.assertIsNone(self.feed(h, 100.0, value(2.0)))
        self.assertIsNone(self.feed(h, 101.5, value(2.0)))
        self.assertEqual(self.feed(h, 101.6, value(2.0)), "held")

    def test_more_than_five_digits_starts_the_second_again(self):
        h = self.hold(mh.STABLE)
        for k in range(10):
            self.assertIsNone(self.feed(h, 100.0 + k * 0.1, value(1.000 + (0.006 if k == 8 else 0.0))))
        self.assertIsNone(self.feed(h, 101.0, value(1.000)))     # the 6-digit jump at 100.8 s: the stretch starts after it
        self.assertIsNone(self.feed(h, 101.8, value(1.003)))     # 0.9 s
        self.assertEqual(self.feed(h, 101.9, value(1.003)), "held")

    def test_what_is_no_number_breaks_the_stretch(self):
        h = self.hold(mh.STABLE)
        for k in range(8):
            self.feed(h, 100.0 + k * 0.1, value(3.0))
        self.feed(h, 100.8, OL)
        self.assertIsNone(self.feed(h, 101.2, value(3.0)))
        self.assertEqual(h.state, "armed")

    def test_the_digit_is_the_readings_own(self):
        """5 digits of the 200 mV range are 50 µV; of the 20 V range 5 mV."""
        h = self.hold(mh.STABLE)
        for k in range(11):
            self.feed(h, 100 + k / 10, value(0.1 + (k % 2) * 6e-5), digit=1e-5)
        self.assertEqual(h.state, "armed")
        for k in range(11):
            self.feed(h, 102 + k / 10, value(12.0 + (k % 2) * 0.004), digit=1e-3)
        self.assertEqual(h.state, "held")

    def test_release_looks_for_the_next_stable_reading(self):
        h = self.hold(mh.STABLE)
        for k in range(11):
            self.feed(h, 100 + k / 10, value(1.0))
        self.assertEqual(h.state, "held")
        h.release(102.0)
        self.assertEqual((h.state, h.item, h.why), ("armed", None, "let go by you"))
        for k in range(11):
            self.feed(h, 102.1 + k / 10, value(2.0))
        self.assertEqual((h.state, h.value), ("held", 2.0))

    def test_off_holds_nothing(self):
        h = mh.AppHold()
        self.assertEqual((h.mode, h.state), (mh.OFF, "off"))
        for k in range(30):
            self.assertIsNone(self.feed(h, 100 + k / 10, value(1.0)))
        h.set_mode(mh.STABLE, 104.0)
        h.set_mode(mh.OFF, 104.1)
        self.assertEqual((h.state, h.item), ("off", None))


class Auto(HoldCase):
    def settle(self, h, v, t0=100.0, digit=1e-3):
        for k in range(11):
            self.feed(h, t0 + k / 10, value(v), digit)
        self.assertEqual(h.state, "held")

    def test_held_like_stable_and_let_go_when_the_reading_moves_by_more_than_20_digits(self):
        h = self.hold(mh.AUTO)
        self.settle(h, 5.000)
        self.assertIsNone(self.feed(h, 101.2, value(5.020)))     # 20 digits: still held
        self.assertEqual(self.feed(h, 101.3, value(5.021)), "released")
        self.assertEqual((h.state, h.item), ("armed", None))
        self.assertIn("more than 20 digits", h.why)
        for k in range(1, 11):
            self.feed(h, 101.3 + k / 10, value(5.021))
        self.assertEqual((h.state, h.value), ("held", 5.021))   # and the next stable reading is held again

    def test_a_reading_near_zero_is_the_probe_taken_off(self):
        h = self.hold(mh.AUTO)
        self.settle(h, 12.000)
        self.assertEqual(self.feed(h, 101.2, value(0.050)), "released")      # within 50 digits of zero
        self.assertIn("probe", h.why)
        for k in range(30):                                     # a steady zero is never held
            self.assertIsNone(self.feed(h, 101.3 + k / 10, value(-0.004)))
        self.assertEqual(h.state, "armed")
        self.assertIsNone(self.feed(h, 105.0, value(0.051)))      # 51 digits counts again

    def test_an_overload_is_the_probe_taken_off_too(self):
        for reading in (OL, ZERO_OR_OL):
            h = self.hold(mh.AUTO)
            self.settle(h, 119.6, digit=0.1)
            self.assertEqual(self.feed(h, 101.2, reading, 0.1), "released")
            self.assertIn("probe", h.why)

    def test_the_text_says_what_is_going_on(self):
        h = self.hold(mh.AUTO)
        self.assertIn("within 5 digits", h.rule())
        self.assertIn("20 digits", h.rule())
        self.assertIn("50 digits of zero", h.rule())
        self.assertIn("first reading", self.hold(mh.DELAYED, 4).rule())
        self.assertIn("4 s", self.hold(mh.DELAYED, 4).rule())


if __name__ == "__main__":
    unittest.main()
