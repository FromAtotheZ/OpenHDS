"""The trend of the multimeter readings: columns of (lowest, highest, sum, count) over time, in a
memory that does not grow. No Qt.

Every reading falls into the column of its time; a column is `dt` seconds wide. When the last of
the `capacity` columns is passed, neighbours are joined two by two - the lowest of both, the
highest of both, their sums and counts added - and `dt` doubles. So the trend always holds between
capacity / 2 and capacity columns however long it runs: at 3600 columns of 0.25 s to start with,
15 minutes at full detail, an hour at 1 s per column, a day at 32 s. Minimum and maximum survive
every joining; only where exactly inside a column a peak was is lost.

A column without a reading stays empty and is drawn as a gap. Readings that were no numbers
(overload, a zero that may be one, hold) are counted per column in `marks`, so the chart can show
where they were without inventing a value for them.

Times are seconds on one steady clock (the controller uses time.time()); `start` is the time of
column 0.
"""
import math

import numpy as np

CAPACITY = 3600                 # columns at most (an even number)
FIRST_DT = 0.25                 # seconds per column to begin with


class Trend:
    def __init__(self, capacity=CAPACITY, dt=FIRST_DT):
        if capacity < 4 or capacity % 2:
            raise ValueError("the capacity is an even number of columns, 4 at least")
        self.capacity, self._first_dt = int(capacity), float(dt)
        self.lo = np.full(capacity, np.inf)
        self.hi = np.full(capacity, -np.inf)
        self.total = np.zeros(capacity)
        self.n = np.zeros(capacity, dtype=np.int64)
        self.marks = np.zeros(capacity, dtype=np.int64)
        self.reset()

    def reset(self, start=None):
        self.start = start              # time of column 0; None until the first reading
        self.dt = self._first_dt
        self.used = 0                   # columns in use: 0 .. used - 1
        self.joins = 0                  # how many times the columns were joined two by two
        self.lo.fill(np.inf)
        self.hi.fill(-np.inf)
        self.total.fill(0.0)
        self.n.fill(0)
        self.marks.fill(0)

    # ---- filling ----

    def _column(self, t):
        if self.start is None:
            self.start = float(t)
        k = int(math.floor((t - self.start) / self.dt))
        if k < 0:
            return None                                         # before the start: a clock that went back
        while k >= self.capacity:
            self._join()
            k = int(math.floor((t - self.start) / self.dt))
        self.used = max(self.used, k + 1)
        return k

    def _join(self):
        half = self.capacity // 2
        for a, combine, empty in ((self.lo, np.minimum, np.inf), (self.hi, np.maximum, -np.inf), (self.total, np.add, 0.0),
                                  (self.n, np.add, 0), (self.marks, np.add, 0)):
            a[:half] = combine(a[0::2], a[1::2])
            a[half:] = empty
        self.dt *= 2
        self.used = (self.used + 1) // 2
        self.joins += 1

    def add(self, t, value):
        """A reading at time t."""
        k = self._column(t)
        if k is None:
            return
        value = float(value)
        if value < self.lo[k]:
            self.lo[k] = value
        if value > self.hi[k]:
            self.hi[k] = value
        self.total[k] += value
        self.n[k] += 1

    def mark(self, t):
        """Something at time t that was no number."""
        k = self._column(t)
        if k is not None:
            self.marks[k] += 1

    def add_span(self, t0, t1, lowest, highest, mean, count, marks=0):
        """A stretch of time known only by its figures (a row of a log file): every column it
        touches gets the lowest and the highest; the count and the sum go to them in equal parts."""
        if t1 < t0:
            t0, t1 = t1, t0
        first = self._column(t0)
        last = self._column(max(t0, t1 - 1e-9))
        first = self._column(t0)                                # (a join for `last` may have moved it)
        if first is None or last is None:
            return
        columns = last - first + 1
        if count > 0:
            share, rest = divmod(int(count), columns)
            for k in range(first, last + 1):
                part = share + (1 if k - first < rest else 0)
                self.lo[k] = min(self.lo[k], lowest)
                self.hi[k] = max(self.hi[k], highest)
                self.total[k] += mean * part
                self.n[k] += part
        if marks:
            self.marks[first] += int(marks)

    # ---- reading ----

    @property
    def end(self):
        """The time the columns reach to (None while empty)."""
        return None if self.start is None else self.start + self.used * self.dt

    @property
    def span(self):
        return self.used * self.dt

    @property
    def nbytes(self):
        return sum(a.nbytes for a in (self.lo, self.hi, self.total, self.n, self.marks))

    def columns(self):
        """(time of each column's start, lowest, highest, mean, count, marks) as arrays over the
        columns in use; lowest / highest / mean are NaN where a column is empty."""
        u = self.used
        n = self.n[:u]
        filled = n > 0
        t = (self.start or 0.0) + np.arange(u) * self.dt
        lo = np.where(filled, self.lo[:u], np.nan)
        hi = np.where(filled, self.hi[:u], np.nan)
        mean = np.where(filled, self.total[:u] / np.maximum(n, 1), np.nan)
        return t, lo, hi, mean, n.copy(), self.marks[:u].copy()

    def at(self, t):
        """What the column holding time t says: a dict with t0, t1, lo, hi, mean, n, marks; None
        outside the trend."""
        if self.start is None:
            return None
        k = int(math.floor((t - self.start) / self.dt))
        if not 0 <= k < self.used:
            return None
        n = int(self.n[k])
        return dict(t0=self.start + k * self.dt, t1=self.start + (k + 1) * self.dt, n=n, marks=int(self.marks[k]),
                    lo=float(self.lo[k]) if n else None, hi=float(self.hi[k]) if n else None,
                    mean=float(self.total[k] / n) if n else None)

    def limits(self):
        """(lowest, highest) of everything in it, or None while it holds no reading."""
        u = self.used
        if not u or not (self.n[:u] > 0).any():
            return None
        return float(self.lo[:u].min()), float(self.hi[:u].max())
