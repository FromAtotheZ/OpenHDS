"""The multimeter log: readings to a CSV file while they come in, and the same file read back.

A log is one file. It is written row by row and put on the disk (flush and fsync) every `autosave`
seconds and when it stops, so a crash of the app or of the PC loses at most that much. No Qt.

    # Scope bench multimeter log,2
    # started,2026-12-01T14:03:05.204
    # interval,10 s
    # duration,1 h                                      (only when a duration was set)
    # exact zero,left out
    time,t_s,function,range,n,min,max,avg,unit,charge_Ah,flags,status
    2026-12-01T14:03:15.204,10.000,DCV,20V,48,12.301,12.388,12.34412,V,,,ok
    2026-12-01T14:03:25.204,20.000,DCV,20V,31,12.297,12.305,12.3011,V,,0/OL x17,overload
    ...
    # stopped,2026-12-01T15:03:05.204,rows,360,the set duration of 1 h is over
    # end=2026-12-01T15:03:05.204,t_s=3600.000,count=17210,min=12.297,max=12.388,avg=12.3401,unit=V,function=DCV

A row per interval (1 s, 10 s, 1 min), a row per reading, or a row on change:

    time       the end of the row's interval on the PC's clock (a reading's own time for a row per reading
               and on change); t_s: the same in seconds since the start
    n          readings that were numbers; min, max and avg are over those and empty when n is 0
    unit       V, A, Ohm or F: always the base unit, whatever the range
    charge_Ah  the charge counter at the end of the row, in DC current only (signed, ampere-hours)
    flags      what else the interval held, with how often: `OL`, `0/OL` (a reading of exactly 0, which the
               scope also sends for an overload), `hold`; `part` for a row that a change of function or
               the end of the log cut short
    status     one word for the row (STATUSES): `ok` every reading a number; `overload` OL or 0/OL among
               them; `held` nothing came because the scope's HOLD was on; `no data` nothing came at all
               (no link, another mode, the link busy); `other function` the row is of another function
               than the log's own, the function of its first reading (its figures are kept all the same)

Silence has a row of its own: in a row per interval, one `no data` (or `held`) row stands for every
run of empty intervals, at the end of the last of them (so a night of sleep is one row, not
thousands); a row per reading and on change write one after QUIET seconds without a reading. A
change of function ends the row that is open and starts a new one, so a row never mixes two
quantities.

On change (`event`): a row when a reading leaves the band around the last reading written: ± `band`
percent of it, and never less than EVENT_FLOOR digits of the reading (so a reading near zero does not
write a row for every last digit). The first reading, a change of function, a change between a number
and no number (OL) and the first reading after a silence make a row as well. Each such row is that
one reading (n = 1, or 0 with its flag); the readings inside the band are in the end line only.

A set duration (`duration` seconds, 0: none) ends the log by itself: readings after it are not
taken, and `ended` says why it stopped. When the log stops, the closing `# stopped` line is followed
by the end line, `# end=`: the time, and count, minimum, maximum and average of every reading of
the log's own function that was a number (all of them, also those on change did not write).

Versions. Version 2 added the status column, the end line, on change and the duration. Version 1
files (no status column) still open: their status is worked out from the flags. An app that knows
only version 1 does not open a version 2 file (it checks the columns), and this one refuses a
version it does not know with a word why.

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
VERSION = "2"
COLUMNS_1 = ("time", "t_s", "function", "range", "n", "min", "max", "avg", "unit", "charge_Ah", "flags")
COLUMNS = COLUMNS_1 + ("status",)
COLUMNS_OF = {"1": COLUMNS_1, "2": COLUMNS}         # the versions this app reads
INTERVALS = (("every", "every reading", 0.0), ("1s", "1 s", 1.0), ("10s", "10 s", 10.0), ("1min", "1 min", 60.0),
             ("event", "on change", 0.0))
EVENT = "event"
SECONDS = {key: seconds for key, _, seconds in INTERVALS}
TITLES = {key: title for key, title, _ in INTERVALS}
BANDS = (0.1, 0.5, 1.0, 5.0)        # percent: the band of a log on change
BAND_DEFAULT = 1.0
EVENT_FLOOR = 5                     # digits: the band is never narrower than this
DURATIONS = (("none", "no limit", 0.0), ("10min", "10 min", 600.0), ("1h", "1 h", 3600.0), ("8h", "8 h", 28800.0),
             ("24h", "24 h", 86400.0))
DURATION_SECONDS = {key: seconds for key, _, seconds in DURATIONS}
QUIET = 5.0                         # seconds: a row per reading and on change write a row for a silence this long
OK, OVERLOAD, HELD, OTHER, NO_DATA = "ok", "overload", "held", "other function", "no data"
STATUSES = (OK, OVERLOAD, HELD, OTHER, NO_DATA)
_OVERLOADS = ("OL", "0/OL")         # flags that make a row's status `overload`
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


def duration_text(seconds):
    """`10 min`, `1 h`, `90 s`: a duration as the head line and the panel say it."""
    for _, title, s in DURATIONS:
        if s and abs(s - seconds) < 1e-9:
            return title
    if seconds < 120:
        return f"{seconds:g} s"
    if seconds < 7200:
        return f"{seconds / 60:g} min"
    return f"{seconds / 3600:g} h"


def band_text(band):
    return f"{band:g} %"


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
    held: bool = False              # the scope's HOLD was on while it was open (an empty row is `held`)


class MeterLog:
    def __init__(self, autosave=AUTOSAVE, sync=True):
        self.autosave, self._sync = float(autosave), sync
        self.running = False
        self.path = ""
        self.interval = "1s"
        self.band = BAND_DEFAULT        # percent, for a log on change
        self.duration = 0.0             # seconds after which it ends by itself; 0: none
        self.started = None             # time.time() of the start
        self.stopped = None
        self.rows = 0                   # rows written
        self.readings = 0               # readings taken that were numbers (on change: also those no row holds)
        self.error = ""                 # why the log ended by itself because something went wrong
        self.ended = ""                 # why it ended by itself as it was told to (the set duration)
        self.saved_at = None            # when the file was last put on the disk
        self.saved_rows = 0
        self.function = ""              # the log's own function: that of its first reading (`DCV`)
        self.unit = ""
        self.summary = meterstats.Stats()   # every number of the log's own function: the end line
        self.recent = collections.deque(maxlen=RECENT)      # the newest rows written, for the panel's table
        self._file = None
        self._writer = None
        self._open = None
        self._floor = 0                 # the first interval a new row may belong to: rows never go back in time
        self._charge = None             # the charge counter to print (ampere-hours), None outside DC current
        self._held = False              # the scope's HOLD is on now
        self._held_since = False        # ... or was, since the last row
        self._last = None               # (function short, label, unit) of the last reading: for a row of silence
        self._last_input = None         # time of the last reading taken
        self._quiet = False             # a row of silence has been written since that reading
        self._ref = None                # on change: (function, "value" or the flag, value) of the last row

    # ---- start and stop ----

    def start(self, path, interval, now, zero_counts=False, band=None, duration=0.0):
        """Begin a new file. False, with `error` set, when it cannot be made. band: percent (on
        change); duration: seconds after which the log ends by itself (0: none)."""
        if self.running:
            return False
        if interval not in SECONDS:
            raise ValueError(f"no such interval: {interval!r}")
        band = BAND_DEFAULT if band is None else float(band)
        duration = float(duration or 0.0)
        if not (band > 0 and duration >= 0):
            raise ValueError(f"no such band or duration: {band!r}, {duration!r}")
        self.error = self.ended = ""
        head = [(f"# {MAGIC}", VERSION), ("# started", _iso(now)), ("# interval", TITLES[interval])]
        if interval == EVENT:
            head.append(("# band", band_text(band), f"{EVENT_FLOOR} digits"))
        if duration:
            head.append(("# duration", duration_text(duration)))
        head += [("# exact zero", "counted as 0" if zero_counts else "left out"), COLUMNS]
        try:
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            self._file = open(path, "w", encoding="utf-8", newline="")
            self._writer = csv.writer(self._file, lineterminator="\n")
            for line in head:
                self._writer.writerow(line)
        except (OSError, ValueError) as e:              # (ValueError: a path with a NUL in it, on Linux and macOS)
            self._abandon(f"The log file could not be made: {e}")
            return False
        self.running, self.path, self.interval, self.band, self.duration = True, path, interval, band, duration
        self.started, self.stopped = now, None
        self.rows = self.readings = self.saved_rows = self._floor = 0
        self._open, self._charge, self._last, self._ref = None, None, None, None
        self._held = self._held_since = self._quiet = False
        self._last_input = now
        self.function = self.unit = ""
        self.summary = meterstats.Stats()
        self.recent.clear()
        self._save(now)
        return True

    def stop(self, now, why=""):
        """Close the open row, write the closing lines, put everything on the disk and close the file.
        why: what ended it, when it was not the user (it goes into the closing line)."""
        if not self.running:
            return
        self._silence(now)
        row = self._open
        seconds = self._seconds
        self._close_row(now, part=bool(seconds) and row is not None and
                        now - self.started < (row.index + 1) * seconds - 1e-6)
        s = self.summary
        try:
            self._writer.writerow(("# stopped", _iso(now), "rows", self.rows) + ((why,) if why else ()))
            self._writer.writerow((f"# end={_iso(now)}", f"t_s={now - self.started:.3f}", f"count={s.count}",
                                   f"min={_number(s.minimum)}", f"max={_number(s.maximum)}", f"avg={_number(s.mean)}",
                                   f"unit={self.unit}", f"function={self.function}"))
        except (OSError, ValueError) as e:
            self.error = f"The log could not be finished: {e}"
        self._save(now)
        self._abandon(self.error)
        self.ended = why if not self.error else ""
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

    def left(self, now):
        """Seconds until the set duration is over; None without one."""
        if not self.duration or self.started is None:
            return None
        return max(0.0, self.started + self.duration - now)

    @property
    def _seconds(self):
        return SECONDS[self.interval]

    # ---- what goes in ----

    def set_charge(self, amp_hours):
        """The charge counter as it stands (None: this function has none)."""
        self._charge = amp_hours

    def set_held(self, on):
        """The scope's HOLD as the meter reports it: an interval in which nothing came is `held`."""
        self._held = bool(on)
        self._held_since = self._held_since or self._held

    def take(self, now, function, label, value=None, flag="", digit=None):
        """One reading: a number (`value`), or what it was instead (`flag`: OL, 0/OL, hold).
        function: a meterread.Function; label: the range label as the scope gave it; digit: the size
        of the reading's last place (meterread.digit), for the band of a log on change."""
        if not self.running or (self.duration and now >= self.started + self.duration - 1e-9):
            return
        unit = meterread.CSV_UNIT.get(function.unit, function.unit)
        if not self.function:
            self.function, self.unit = function.short, unit
        if value is not None:
            self.readings += 1
            if function.short == self.function:
                self.summary.add(value)
        self._last, self._last_input, self._quiet = (function.short, label, unit), now, False
        seconds = self._seconds
        if self.interval == EVENT and not self._event(function.short, value, flag, digit):
            return
        index = max(self._floor, int((now - self.started) // seconds)) if seconds else -1      # (a late reading: the open row)
        row = self._open
        if row is not None and (row.index != index or row.function != function.short or not seconds):
            self._close_row(now, part=bool(seconds) and row.index == index)
            row = None
        if row is None:
            row = self._open = _Open(index, function.short, unit, label)
        row.label, row.last = label or row.label, now
        if value is None:
            row.flags[flag or "?"] = row.flags.get(flag or "?", 0) + 1
        else:
            row.n += 1
            row.lo, row.hi, row.total = min(row.lo, value), max(row.hi, value), row.total + value
        if not seconds:
            self._close_row(now)

    def _event(self, function, value, flag, digit):
        """On change: does this reading make a row? It becomes the reference when it does."""
        kind = "value" if value is not None else (flag or "?")
        ref = self._ref
        new = ref is None or ref[0] != function or ref[1] != kind
        if not new and value is not None:
            band = max(self.band / 100.0 * abs(ref[2]), EVENT_FLOOR * digit if digit else 0.0)
            new = abs(value - ref[2]) > band * (1 + 1e-9)
        if new:
            self._ref = (function, kind, value)
        return new

    def tick(self, now):
        """Between readings: write a row whose interval is over (or a row of silence), save when it
        is time, and end the log when its set duration is over."""
        if not self.running:
            return
        end = self.started + self.duration if self.duration else None
        at = min(now, end) if end is not None else now
        row, seconds = self._open, self._seconds
        if row is not None and seconds and (at - self.started) // seconds > row.index:
            self._close_row(at)
        self._silence(at)
        if end is not None and now >= end - 1e-9:
            return self.stop(end, f"the set duration of {duration_text(self.duration)} is over")
        if self.rows > self.saved_rows and now - (self.saved_at or 0) >= self.autosave:
            self._save(now)

    def _silence(self, now):
        """A row for the silence up to `now`, if there is one to write."""
        if self._open is not None or self._last_input is None:
            return
        seconds = self._seconds
        if seconds:
            current = int((now - self.started) // seconds)          # the interval running now
            if current > self._floor:                               # intervals floor .. current - 1 had nothing
                self._open = _Open(current - 1, *self._quiet_names())
                self._close_row(now)
        elif not self._quiet and now - self._last_input >= QUIET:
            self._open = _Open(-1, *self._quiet_names())
            self._open.last = self._last_input + QUIET
            self._quiet, self._ref = True, None                     # (on change: the next reading is a row again)
            self._close_row(now)

    def _quiet_names(self):
        function, label, unit = self._last or ("", "", "")
        return function, unit, label

    # ---- writing ----

    def _status(self, row):
        if self.function and row.function and row.function != self.function:
            return OTHER
        if any(flag in _OVERLOADS for flag in row.flags):
            return OVERLOAD
        if row.n == 0 and not row.flags:
            return HELD if row.held else NO_DATA
        if row.n == 0 and set(row.flags) == {"hold"}:
            return HELD
        return OK

    def _close_row(self, now, part=False):
        row, self._open = self._open, None
        if row is None:
            return
        row.held = row.held or self._held_since
        seconds = self._seconds
        if seconds and not part:
            self._floor = row.index + 1
        t_s = (row.index + 1) * seconds if seconds and not part else (now if part else row.last) - self.started
        flags = [name if count == 1 or not seconds else f"{name} x{count}" for name, count in row.flags.items()]
        if part:
            flags.append("part")
        have = row.n > 0
        status = self._status(row)
        self._held_since = self._held
        try:
            self._writer.writerow((_iso(self.started + t_s), f"{t_s:.3f}", row.function, row.label, row.n,
                                   _number(row.lo if have else None), _number(row.hi if have else None),
                                   _number(row.total / row.n if have else None), row.unit, _number(self._charge),
                                   " ".join(flags), status))
            self.rows += 1
            self.recent.append(Row(datetime.datetime.fromtimestamp(self.started + t_s), t_s, row.function, row.label, row.n,
                                   row.lo if have else None, row.hi if have else None, row.total / row.n if have else None,
                                   row.unit, self._charge, " ".join(flags), status))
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
    status: str = OK            # one of STATUSES (worked out from the flags for a version 1 file)

    @property
    def silent(self):
        """A row of silence: nothing at all came in it (no data, or the scope's HOLD)."""
        return self.n == 0 and not self.flags.replace("part", "").strip()

    @property
    def marks(self):
        """How many readings of the row were no numbers."""
        total = 0
        for word in self.flags.replace(" x", "×").split():
            name, _, count = word.partition("×")
            if name not in ("part",):
                total += int(count) if count.isdigit() else 1
        return total


@dataclass(frozen=True)
class Summary:
    """The end line of a log: every number of its own function."""
    time: datetime.datetime
    count: int
    minimum: object             # float, or None when count is 0
    maximum: object
    mean: object
    unit: str
    function: str


@dataclass
class LogFile:
    path: str
    started: datetime.datetime
    interval: str               # the title: `10 s`, `on change`
    zero: str                   # `left out` / `counted as 0`
    rows: list
    stopped: object = None      # datetime of the closing line, None when the log was cut off
    dropped: int = 0            # lines that could not be read (a last line cut off by a crash)
    version: str = VERSION
    summary: object = None      # Summary of the end line; None without one (version 1, or cut off)
    band: str = ""              # on change: `1 %`
    duration: object = None     # the set duration in seconds, None without one
    stop_why: str = ""          # what ended it, when it was not the user

    @property
    def seconds(self):
        return self.rows[-1].t_s if self.rows else 0.0


def _float(text):
    return float(text) if text != "" else None


def _derived_status(row, first):
    """The status a version 1 row would have had."""
    if first and row.function != first:
        return OTHER
    if any(word.partition("×")[0] in _OVERLOADS for word in row.flags.replace(" x", "×").split()):
        return OVERLOAD
    return OK


def _summary(cells):
    """`# end=<time>`, `count=..`, ... as a Summary; None when it is not one."""
    said = dict(cell.partition("=")[::2] for cell in cells[1:])
    try:
        time = datetime.datetime.fromisoformat(cells[0].partition("=")[2])
        return Summary(time, int(said["count"]), _float(said.get("min", "")), _float(said.get("max", "")),
                       _float(said.get("avg", "")), said.get("unit", ""), said.get("function", ""))
    except (KeyError, ValueError):
        return None


def _duration_seconds(title):
    for _, name, seconds in DURATIONS:
        if name == title:
            return seconds
    number, _, unit = title.partition(" ")
    try:
        return float(number) * {"s": 1.0, "min": 60.0, "h": 3600.0}[unit]
    except (KeyError, ValueError):
        return None


def load(path):
    """Read a log file of version 1 or 2. Raises NotALog (a ValueError) or OSError."""
    name = os.path.basename(path)
    meta, rows, dropped, columns, summary = {}, [], 0, None, None
    with open(path, encoding="utf-8", newline="") as f:
        for cells in csv.reader(f):
            if not cells:
                continue
            if cells[0].startswith("#"):
                if cells[0].startswith("# end="):
                    summary = _summary(cells)
                else:
                    meta[cells[0][1:].strip()] = cells[1:]
                continue
            if columns is None:
                version = (meta.get(MAGIC) or [""])[0]
                if MAGIC in meta and version not in COLUMNS_OF and version.isdigit() and int(version) > int(VERSION):
                    raise NotALog(f"{name} is a multimeter log of a newer version of the app (log version {version}); "
                                  f"this one reads versions up to {VERSION}")
                columns = COLUMNS_OF.get(version)
                if MAGIC not in meta or tuple(cells) != columns:
                    raise NotALog(f"{name} is not a multimeter log of this app")
                continue
            if len(cells) != len(columns):
                dropped += 1                                    # a line the crash cut off
                continue
            try:
                when, t_s, function, label, n, lo, hi, mean, unit, charge, flags = cells[:11]
                rows.append(Row(datetime.datetime.fromisoformat(when), float(t_s), function, label, int(n), _float(lo),
                                _float(hi), _float(mean), unit, _float(charge), flags,
                                cells[11] if len(cells) > 11 else OK))
            except ValueError:
                dropped += 1
    if MAGIC not in meta or columns is None:
        raise NotALog(f"{name} is not a multimeter log of this app")
    try:
        started = datetime.datetime.fromisoformat(meta["started"][0])
    except (KeyError, IndexError, ValueError):
        raise NotALog(f"{name}: no start time") from None
    stopped, why = None, ""
    if "stopped" in meta:
        try:
            stopped = datetime.datetime.fromisoformat(meta["stopped"][0])
            why = meta["stopped"][3] if len(meta["stopped"]) > 3 else ""
        except (IndexError, ValueError):
            stopped = None
    version = meta[MAGIC][0]
    if version == "1":
        first = rows[0].function if rows else ""
        rows = [Row(*(getattr(r, f) for f in Row.__dataclass_fields__ if f != "status"), _derived_status(r, first))
                for r in rows]
    duration = _duration_seconds(meta["duration"][0]) if meta.get("duration") else None
    return LogFile(path, started, (meta.get("interval") or ["?"])[0], (meta.get("exact zero") or ["left out"])[0], rows,
                   stopped, dropped, version, summary, (meta.get("band") or [""])[0], duration, why)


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
        if row.silent:                                          # nothing came: a gap in the trend
            previous = row.t_s
            continue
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
    s = log.summary
    if (s is not None and s.count and log.interval == TITLES[EVENT] and not first and shown
            and s.function == shown[-1].function):              # on change the rows hold only some readings: the
        left_out = stats.left_out                               # end line has every one
        stats = meterstats.Stats()
        stats.merge(s.count, s.minimum, s.maximum, s.mean)
        stats.left_out = left_out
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
