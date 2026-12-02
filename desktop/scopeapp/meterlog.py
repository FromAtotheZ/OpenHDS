"""The multimeter log: readings to a CSV file while they come in, and the same file read back.

A log is one file. It is written row by row and put on the disk (flush and fsync) every `autosave`
seconds and when it stops, so a crash of the app or of the PC loses at most that much. No Qt.

    # Scope bench multimeter log,1
    # started,2026-12-01T14:03:05.204
    # interval,10 s
    # exact zero,left out
    time,t_s,function,range,n,min,max,avg,unit,charge_Ah,flags
    2026-12-01T14:03:15.204,10.000,DCV,20V,48,12.301,12.388,12.34412,V,,
    2026-12-01T14:03:25.204,20.000,DCV,20V,31,12.297,12.305,12.3011,V,,0/OL x17

One row per interval (1 s, 10 s, 1 min), or one row per reading:

    time       the end of the row's interval on the PC's clock; t_s: the same in seconds since the start
    n          readings that were numbers; min, max and avg are over those and empty when n is 0
    unit       V, A, Ohm or F: always the base unit, whatever the range
    charge_Ah  the charge counter at the end of the row, in DC current only (signed, ampere-hours)
    flags      what else the interval held, with how often: `OL`, `0/OL` (a reading of exactly 0, which the
               scope also sends for an overload), `hold`; `part` for a row that a change of function or
               the end of the log cut short

An interval in which nothing at all arrived has no row: the gap in `t_s` is the gap. A change of
function ends the row that is open and starts a new one, so a row never mixes two quantities.

`load(path)` reads a log back, also one that a crash cut off in the middle of its last line (that
line is dropped and counted). `replay(log)` works the statistics, the trend and the charge counter
out of its rows again, for the panel to show a session of yesterday as it shows a running one.
"""
import collections
import csv
import datetime
import math
import os
from dataclasses import dataclass, field

from . import meterread, meterstats, metertrend

MAGIC = "Scope bench multimeter log"
VERSION = "1"
COLUMNS = ("time", "t_s", "function", "range", "n", "min", "max", "avg", "unit", "charge_Ah", "flags")
INTERVALS = (("every", "every reading", 0.0), ("1s", "1 s", 1.0), ("10s", "10 s", 10.0), ("1min", "1 min", 60.0))
SECONDS = {key: seconds for key, _, seconds in INTERVALS}
TITLES = {key: title for key, title, _ in INTERVALS}
AUTOSAVE = 5.0
RECENT = 300
DEFAULT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "meterlogs")
SUFFIX = ".csv"


def default_path(now=None, folder=None):
    """meterlogs/meter 2026-12-01 14-03-05.csv"""
    now = now or datetime.datetime.now()
    return os.path.join(folder or DEFAULT_DIR, f"meter {now:%Y-%m-%d %H-%M-%S}{SUFFIX}")


def _iso(epoch):
    return datetime.datetime.fromtimestamp(epoch).isoformat(timespec="milliseconds")


def _number(value):
    return "" if value is None else f"{value:.9g}"


@dataclass
class _Open:
    """The row being collected."""
    index: int                      # which interval since the start (-1: every reading its own row)
    function: str
    unit: str
    label: str
    n: int = 0
    lo: float = math.inf
    hi: float = -math.inf
    total: float = 0.0
    flags: dict = field(default_factory=dict)
    last: float = 0.0               # time of the last thing that went into it


class MeterLog:
    def __init__(self, autosave=AUTOSAVE, sync=True):
        self.autosave, self._sync = float(autosave), sync
        self.running = False
        self.path = ""
        self.interval = "1s"
        self.started = None             # time.time() of the start
        self.stopped = None
        self.rows = 0                   # rows written
        self.readings = 0               # readings that went into them
        self.error = ""                 # why the log ended by itself
        self.saved_at = None            # when the file was last put on the disk
        self.saved_rows = 0
        self.recent = collections.deque(maxlen=RECENT)      # the newest rows written, for the panel's table
        self._file = None
        self._writer = None
        self._open = None
        self._floor = 0                 # the first interval a new row may belong to: rows never go back in time
        self._charge = None             # the charge counter to print (ampere-hours), None outside DC current

    # ---- start and stop ----

    def start(self, path, interval, now, zero_counts=False):
        """Begin a new file. False, with `error` set, when it cannot be made."""
        if self.running:
            return False
        if interval not in SECONDS:
            raise ValueError(f"no such interval: {interval!r}")
        self.error = ""
        try:
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            self._file = open(path, "w", encoding="utf-8", newline="")
            self._writer = csv.writer(self._file, lineterminator="\n")
            for line in ((f"# {MAGIC}", VERSION), ("# started", _iso(now)), ("# interval", TITLES[interval]),
                         ("# exact zero", "counted as 0" if zero_counts else "left out"), COLUMNS):
                self._writer.writerow(line)
        except OSError as e:
            self._abandon(f"The log file could not be made: {e}")
            return False
        self.running, self.path, self.interval = True, path, interval
        self.started, self.stopped = now, None
        self.rows = self.readings = self.saved_rows = self._floor = 0
        self._open, self._charge = None, None
        self.recent.clear()
        self._save(now)
        return True

    def stop(self, now):
        """Close the open row, put everything on the disk and close the file."""
        if not self.running:
            return
        self._close_row(now, part=self._seconds > 0)
        try:
            self._writer.writerow(("# stopped", _iso(now), "rows", self.rows))
        except (OSError, ValueError) as e:
            self.error = f"The log could not be finished: {e}"
        self._save(now)
        self._abandon(self.error)
        self.stopped = now

    def _abandon(self, error):
        self.error = error
        self.running = False
        if self._file is not None:
            try:
                self._file.close()
            except OSError:
                pass
        self._file = self._writer = self._open = None

    def elapsed(self, now):
        if self.started is None:
            return 0.0
        return (self.stopped if self.stopped is not None else now) - self.started

    @property
    def _seconds(self):
        return SECONDS[self.interval]

    # ---- what goes in ----

    def set_charge(self, amp_hours):
        """The charge counter as it stands (None: this function has none)."""
        self._charge = amp_hours

    def take(self, now, function, label, value=None, flag=""):
        """One reading: a number (`value`), or what it was instead (`flag`: OL, 0/OL, hold).
        function: a meterread.Function; label: the range label as the scope gave it."""
        if not self.running:
            return
        seconds = self._seconds
        index = max(self._floor, int((now - self.started) // seconds)) if seconds else -1      # (a late reading: the open row)
        row = self._open
        if row is not None and (row.index != index or row.function != function.short or not seconds):
            self._close_row(now, part=bool(seconds) and row.index == index)
            row = None
        if row is None:
            row = self._open = _Open(index, function.short, meterread.CSV_UNIT.get(function.unit, function.unit), label)
        row.label, row.last = label or row.label, now
        if value is None:
            row.flags[flag or "?"] = row.flags.get(flag or "?", 0) + 1
        else:
            row.n += 1
            row.lo, row.hi, row.total = min(row.lo, value), max(row.hi, value), row.total + value
            self.readings += 1
        if not seconds:
            self._close_row(now)

    def tick(self, now):
        """Between readings: write a row whose interval is over, and save when it is time."""
        if not self.running:
            return
        row, seconds = self._open, self._seconds
        if row is not None and seconds and (now - self.started) // seconds > row.index:
            self._close_row(now)
        if self.rows > self.saved_rows and now - (self.saved_at or 0) >= self.autosave:
            self._save(now)

    # ---- writing ----

    def _close_row(self, now, part=False):
        row, self._open = self._open, None
        if row is None or (row.n == 0 and not row.flags):
            return
        seconds = self._seconds
        if seconds and not part:
            self._floor = row.index + 1
        t_s = (row.index + 1) * seconds if seconds and not part else (now if part else row.last) - self.started
        flags = [name if count == 1 or not seconds else f"{name} x{count}" for name, count in row.flags.items()]
        if part:
            flags.append("part")
        have = row.n > 0
        try:
            self._writer.writerow((_iso(self.started + t_s), f"{t_s:.3f}", row.function, row.label, row.n,
                                   _number(row.lo if have else None), _number(row.hi if have else None),
                                   _number(row.total / row.n if have else None), row.unit, _number(self._charge),
                                   " ".join(flags)))
            self.rows += 1
            self.recent.append(Row(datetime.datetime.fromtimestamp(self.started + t_s), t_s, row.function, row.label, row.n,
                                   row.lo if have else None, row.hi if have else None, row.total / row.n if have else None,
                                   row.unit, self._charge, " ".join(flags)))
        except (OSError, ValueError) as e:
            self._abandon(f"The log stopped: {e}")

    def _save(self, now):
        if self._file is None:
            return
        try:
            self._file.flush()
            if self._sync:
                os.fsync(self._file.fileno())
            self.saved_at, self.saved_rows = now, self.rows
        except (OSError, ValueError) as e:
            self._abandon(f"The log stopped: it could not be written to the disk ({e})")


# ---- reading a log back ----

class NotALog(ValueError):
    """The file is not a multimeter log this version reads."""


@dataclass(frozen=True)
class Row:
    time: datetime.datetime
    t_s: float
    function: str               # the short name: DCV
    label: str                  # the range label
    n: int
    lo: object                  # float, or None when n is 0
    hi: object
    mean: object
    unit: str
    charge: object              # ampere-hours or None
    flags: str

    @property
    def marks(self):
        """How many readings of the row were no numbers."""
        total = 0
        for word in self.flags.replace(" x", "×").split():
            name, _, count = word.partition("×")
            if name not in ("part",):
                total += int(count) if count.isdigit() else 1
        return total


@dataclass
class LogFile:
    path: str
    started: datetime.datetime
    interval: str               # the title: `10 s`
    zero: str                   # `left out` / `counted as 0`
    rows: list
    stopped: object = None      # datetime of the closing line, None when the log was cut off
    dropped: int = 0            # lines that could not be read (a last line cut off by a crash)

    @property
    def seconds(self):
        return self.rows[-1].t_s if self.rows else 0.0


def _float(text):
    return float(text) if text != "" else None


def load(path):
    """Read a log file. Raises NotALog (a ValueError) or OSError."""
    meta, rows, dropped, seen_columns = {}, [], 0, False
    with open(path, encoding="utf-8", newline="") as f:
        for cells in csv.reader(f):
            if not cells:
                continue
            if cells[0].startswith("#"):
                meta[cells[0][1:].strip()] = cells[1:]
                continue
            if not seen_columns:
                if MAGIC not in meta or tuple(cells) != COLUMNS:
                    raise NotALog(f"{os.path.basename(path)} is not a multimeter log of this app")
                seen_columns = True
                continue
            try:
                when, t_s, function, label, n, lo, hi, mean, unit, charge, flags = cells
                rows.append(Row(datetime.datetime.fromisoformat(when), float(t_s), function, label, int(n), _float(lo),
                                _float(hi), _float(mean), unit, _float(charge), flags))
            except ValueError:
                dropped += 1                                    # a line the crash cut off
    if MAGIC not in meta or not seen_columns:
        raise NotALog(f"{os.path.basename(path)} is not a multimeter log of this app")
    try:
        started = datetime.datetime.fromisoformat(meta["started"][0])
    except (KeyError, IndexError, ValueError):
        raise NotALog(f"{os.path.basename(path)}: no start time") from None
    stopped = None
    if "stopped" in meta:
        try:
            stopped = datetime.datetime.fromisoformat(meta["stopped"][0])
        except (IndexError, ValueError):
            stopped = None
    return LogFile(path, started, (meta.get("interval") or ["?"])[0], (meta.get("exact zero") or ["left out"])[0], rows,
                   stopped, dropped)


@dataclass
class Replay:
    """A log worked out again: what the panel shows for it."""
    function: object            # meterread.Function of the rows shown (the last run of one function)
    label: str                  # its last range label
    stats: object               # meterstats.Stats
    trend: object               # metertrend.Trend (times: seconds on the PC's clock)
    charge: object              # ampere-hours at the end, or None
    rows: list                  # the rows shown
    earlier: int                # rows of other functions before them, not shown


_BY_SHORT = {f.short: f for f in meterread.FUNCTIONS}


def replay(log, capacity=metertrend.CAPACITY):
    """Statistics, trend and charge of the last run of rows that are one function."""
    rows = list(log.rows)
    first = len(rows)
    while first > 0 and rows[first - 1].function == rows[-1].function:
        first -= 1
    shown = rows[first:]
    stats, trend = meterstats.Stats(), metertrend.Trend(capacity)
    start = log.started.timestamp()
    step = interval_seconds(log.interval)
    previous = max(0.0, shown[0].t_s - step) if shown else 0.0
    for row in shown:
        begin = max(previous, row.t_s - step) if step else row.t_s
        if row.n:
            stats.merge(row.n, row.lo, row.hi, row.mean)
        marks = row.marks
        if marks:
            stats.left_out["no number"] = stats.left_out.get("no number", 0) + marks
        if step:
            trend.add_span(start + begin, start + row.t_s, row.lo, row.hi, row.mean, row.n, marks)
        elif row.n:
            trend.add(start + row.t_s, row.mean)
        else:
            trend.mark(start + row.t_s)
        previous = row.t_s
    function = _BY_SHORT.get(shown[-1].function) if shown else None
    charge = next((r.charge for r in reversed(shown) if r.charge is not None), None)
    return Replay(function, shown[-1].label if shown else "", stats, trend, charge, shown, first)


def interval_seconds(title):
    """Seconds of an interval title (`10 s`), 0 for `every reading` or a title nobody knows."""
    return next((seconds for _, name, seconds in INTERVALS if name == title), 0.0)


def saved_logs(folder=None):
    """The log files of a folder, newest first: (path, name, modified time)."""
    folder = folder or DEFAULT_DIR
    out = []
    if os.path.isdir(folder):
        for name in os.listdir(folder):
            if name.lower().endswith(SUFFIX):
                path = os.path.join(folder, name)
                try:
                    out.append((path, name[:-len(SUFFIX)], os.path.getmtime(path)))
                except OSError:
                    pass
    return sorted(out, key=lambda item: item[2], reverse=True)
