"""The numbers kept over a run of multimeter readings: MIN / AVG / MAX / count, and the charge
counter of the DC current function. No Qt.

Stats    Only readings that are numbers enter it. What is left out is counted by its reason (an
         overload, a `0.0000e+00` that may be one) and shown beside the count, so that nobody takes
         the average for the whole story. `reset()` starts it again; the controller calls that when
         the function, the input or REL changes: the readings are then another quantity.

Charge   The integral of the current over time, signed, in ampere-seconds: a trapezoid between two
         readings that follow each other within GAP seconds. Anything else is not joined - an
         overload, a hold, a reading that may be an overload, a silence of more than GAP: the
         counter stands still (`paused`, with the reason) and goes on from the next pair of valid
         readings. Nothing is made up for the time in between; `measured` is the time that was
         really integrated, so the gaps can be seen against the time on the clock.
"""
import math

GAP = 2.0                       # seconds: two readings further apart are not joined


class Stats:
    def __init__(self):
        self.reset()

    def reset(self):
        self.count = 0
        self.minimum = self.maximum = None
        self.left_out = {}              # reason -> readings not counted
        self._sum = self._carry = 0.0

    def add(self, value):
        value = float(value)
        if not math.isfinite(value):
            return self.leave_out("not a number")
        self.count += 1
        self.minimum = value if self.minimum is None else min(self.minimum, value)
        self.maximum = value if self.maximum is None else max(self.maximum, value)
        total = self._sum + value                               # Neumaier: the sum stays exact over hours
        self._carry += (self._sum - total) + value if abs(self._sum) >= abs(value) else (value - total) + self._sum
        self._sum = total

    def leave_out(self, reason):
        self.left_out[reason] = self.left_out.get(reason, 0) + 1

    @property
    def total(self):
        return self._sum + self._carry

    @property
    def mean(self):
        return self.total / self.count if self.count else None

    @property
    def skipped(self):
        return sum(self.left_out.values())

    def merge(self, count, minimum, maximum, mean):
        """Take in a row of a log file: `count` readings with these three figures."""
        if count <= 0:
            return
        self.minimum = minimum if self.minimum is None else min(self.minimum, minimum)
        self.maximum = maximum if self.maximum is None else max(self.maximum, maximum)
        self.count += count
        self._sum += mean * count


class Charge:
    def __init__(self):
        self.reset()

    def reset(self):
        self.coulombs = 0.0             # ampere-seconds, signed
        self.measured = 0.0             # seconds that were integrated
        self.pauses = 0                 # how many times the counter had to stand still
        self.paused = "no reading yet"  # why it is not counting right now, or ""
        self._last = None               # (time, amperes) of the last valid reading

    def add(self, t, amperes):
        """A valid reading at time t (seconds, any steady clock)."""
        last, self._last = self._last, (t, float(amperes))
        if last is None:
            self.paused = ""
            return
        dt = t - last[0]
        if dt <= 0:
            return
        if dt > GAP:
            self.pauses += 1                                    # a silence: nothing is put in for it
            self.paused = ""
            return
        self.coulombs += (last[1] + amperes) / 2 * dt
        self.measured += dt
        self.paused = ""

    def gap(self, reason):
        """What came was no valid reading (overload, hold, ...): the next reading starts afresh."""
        if self._last is not None:
            self.pauses += 1
        self._last = None
        self.paused = reason

    def idle(self, now):
        """Called between readings: says so when the last one is too old to be joined to."""
        if self._last is not None and now - self._last[0] > GAP and not self.paused:
            self.paused = f"no reading for more than {GAP:g} s"

    @property
    def amp_hours(self):
        return self.coulombs / 3600.0

    def restore(self, amp_hours, measured=0.0):
        """Take the counter of a log file."""
        self.reset()
        self.coulombs, self.measured = amp_hours * 3600.0, measured
        self.paused = "opened from a file"


def charge_text(amp_hours):
    """`+1.2345 Ah`, `−12.34 mAh`, `+0.5 µAh`: signed, with the prefix that suits it."""
    a = abs(amp_hours)
    sign = "−" if amp_hours < 0 else "+"
    if a >= 0.99995:
        return f"{sign}{a:.4f} Ah"
    if a >= 0.99995e-3:
        return f"{sign}{a * 1e3:.3f} mAh"
    return f"{sign}{a * 1e6:.2f} µAh"
