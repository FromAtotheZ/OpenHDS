"""The session log: every decoded packet of every capture while the log runs, and events (link
lost, hunt hits), with counters and the filters of the log view.

No Qt. `SessionLog.add_capture` takes the rows of one capture (rows.capture_rows); `filtered`
gives what the view shows for a search text and the pressed chips.

For a run of hours (the long-run recorder) the list can be kept within bounds: with `limit` set,
the oldest entries make way (`trimmed` counts them), and a capture whose samples were not kept is
counted without its packets being listed (`listed=False`) - a line of the log should lead to a
capture that can be opened. The counters always count everything.
"""
import csv
import datetime
from dataclasses import asdict, dataclass
from typing import Optional

from . import units


@dataclass
class LogEntry:
    time: datetime.datetime
    capture: Optional[int]      # the capture it came from; None for an event
    state: str                  # rows.OK / BAD / PART
    check: str
    kind: str
    family: str                 # rdm, dmx, other or event
    route: str
    content: str
    measured: str
    is_error: bool = False
    is_nack: bool = False
    is_event: bool = False
    packet: Optional[int] = None        # index of the packet in its capture

    def matches(self, needle):
        hay = " ".join((self.check, self.kind, self.route, self.content, self.measured)).lower()
        return all(word in hay for word in needle.lower().split())


class SessionLog:
    def __init__(self):
        self.entries = []
        self.running = False
        self.started = None             # datetime of the first start
        self.ended = None
        self.seconds = 0.0              # time the log has run, finished stretches
        self._since = None
        self.captures = 0
        self.packets = 0
        self.errors = 0
        self.nacks = 0
        self.events = 0
        self.bus_seconds = 0.0
        self.limit = None               # entries held at most; None: all of them
        self.trimmed = 0                # entries that made way for newer ones

    # ---- running ----

    def start(self, now=None):
        now = now or datetime.datetime.now()
        if self.running:
            return
        self.running, self._since, self.ended = True, now, None
        if self.started is None:
            self.started = now

    def stop(self, now=None):
        now = now or datetime.datetime.now()
        if not self.running:
            return
        self.seconds += max(0.0, (now - self._since).total_seconds())
        self.running, self._since, self.ended = False, None, now

    def elapsed(self, now=None):
        now = now or datetime.datetime.now()
        return self.seconds + (max(0.0, (now - self._since).total_seconds()) if self.running else 0.0)

    def clear(self):
        running, limit = self.running, self.limit
        self.__init__()
        self.limit = limit
        if running:
            self.start()

    def _trim(self):
        if self.limit is not None and len(self.entries) > self.limit:
            extra = len(self.entries) - self.limit
            del self.entries[:extra]
            self.trimmed += extra

    # ---- adding ----

    def add_capture(self, capture, rows, listed=True):
        """Log the packets of one capture (nothing while the log is not running). listed=False: count
        them only (the capture's samples were not kept)."""
        if not self.running:
            return []
        self.captures += 1
        self.bus_seconds += capture.duration
        added = []
        for row in rows:
            if row.kind == "fragment":
                continue
            self.packets += 1
            self.errors += row.is_error
            self.nacks += row.is_nack
            if listed:
                entry = LogEntry(capture.time, capture.number, row.state, row.check, row.kind, row.family, row.route,
                                 row.content, row.measured, row.is_error, row.is_nack, False, row.n)
                self.entries.append(entry)
                added.append(entry)
        self._trim()
        return added

    def add_event(self, check, route="", content="", measured="", now=None, capture=None):
        """An event is logged whether or not the log runs (a lost link must not go unrecorded)."""
        entry = LogEntry(now or datetime.datetime.now(), capture, "part", check, "event", "event", route, content,
                         measured, False, False, True)
        self.entries.append(entry)
        self.events += 1
        self._trim()
        return entry

    # ---- reading ----

    def filtered(self, text="", errors=False, nack=False, events=False):
        """The entries to show: all of them, or with any chip pressed only those kinds; then the
        search text narrows it."""
        chosen = self.entries
        if errors or nack or events:
            chosen = [e for e in chosen if (errors and e.is_error) or (nack and e.is_nack) or (events and e.is_event)]
        if text.strip():
            chosen = [e for e in chosen if e.matches(text)]
        return chosen

    def status(self, now=None):
        """(text, lit) for the toolbar: `0:54 · 0 errors`, `ended 1:00:00 · 7 errors`, `off`."""
        errors = f"{self.errors} error{'' if self.errors == 1 else 's'}"
        if self.running:
            return f"{units.elapsed(self.elapsed(now))} · {errors}", True
        if self.ended is not None:
            return f"ended {units.elapsed(self.seconds)} · {errors}", False
        return "off", False

    def coverage_text(self, now=None):
        total = self.elapsed(now)
        if total <= 0 or not self.captures:
            return "–", ""
        seen = f"{self.bus_seconds:.0f}" if self.bus_seconds >= 10 else f"{self.bus_seconds:.1f}"
        return f"{self.bus_seconds / total * 100:.1f} %", f"{seen} s of {total:.0f} s"

    # ---- files ----

    def export_csv(self, path, entries=None):
        with open(path, "w", newline="", encoding="utf-8") as f:
            out = csv.writer(f)
            out.writerow(["time", "capture", "check", "kind", "route", "content", "measured"])
            for e in (self.entries if entries is None else entries):
                out.writerow([e.time.isoformat(timespec="milliseconds"), "" if e.capture is None else e.capture, e.check,
                              e.kind, e.route, e.content, e.measured])

    def to_json(self):
        entries = []
        for e in self.entries:
            d = asdict(e)
            d["time"] = e.time.isoformat()
            entries.append(d)
        return {"entries": entries, "started": self.started and self.started.isoformat(),
                "ended": self.ended and self.ended.isoformat(), "seconds": self.elapsed(), "captures": self.captures,
                "packets": self.packets, "errors": self.errors, "nacks": self.nacks, "events": self.events,
                "bus_seconds": self.bus_seconds, "trimmed": self.trimmed}

    @classmethod
    def from_json(cls, data):
        out = cls()
        if not data:
            return out
        for d in data.get("entries", []):
            d = dict(d)
            d["time"] = datetime.datetime.fromisoformat(d["time"])
            out.entries.append(LogEntry(**d))
        for key in ("captures", "packets", "errors", "nacks", "events", "trimmed"):
            setattr(out, key, int(data.get(key, 0)))
        out.seconds, out.bus_seconds = float(data.get("seconds", 0)), float(data.get("bus_seconds", 0))
        out.started = data.get("started") and datetime.datetime.fromisoformat(data["started"])
        out.ended = data.get("ended") and datetime.datetime.fromisoformat(data["ended"])
        if out.started and not out.ended:
            out.ended = out.started + datetime.timedelta(seconds=out.seconds)
        return out
