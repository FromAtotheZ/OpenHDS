"""The long-run recorder: let the capture loop run for hours and keep only what matters.

While a recording runs, every capture the loop brings in is looked at (decoded, measured, counted
in the statistics and the RDM book as always), and then `decide` says whether its samples are kept:

    hit      it matches the hunt conditions (hunt.match with the settings of the Hunt section,
             whether or not the hunt itself is switched on)
    error    it carries an error (a packet outside a limit, a bad checksum, a framing error)
    sample   an ordinary capture: one is kept per interval (`every`), the first one at once
    -        everything else is counted and its samples are dropped

Memory: the samples of the kept captures stay within `memory`. When a new one would go over,
`plan` names older ones to let go - ordinary samples first, oldest first, then the oldest hits and
errors; a capture the user pinned is never let go, nor the one on show. If pinned captures alone
fill the bound, new ones are counted and not kept, and the recorder says so.

Counts per minute (`minutes`, the last 24 hours of them), the share of bus time that was actually
observed (`coverage`: record time examined over wall time; the loop sees a few percent, and a
longer window sees more), and when the session file is due to be written again (`autosave_due`):
the Bench writes it at that interval, so a crash or a pulled cable loses that much at most.

No Qt, no clock of its own: every method that needs the time takes it.
"""
import collections
import datetime
import re
from dataclasses import asdict, dataclass

from . import units

MINUTES_KEPT = 24 * 60
DEFAULT_EVERY, DEFAULT_MEMORY, DEFAULT_AUTOSAVE = 60.0, 100e6, 300.0
LEAST_MEMORY = 1e6                  # bytes: a bound below this would hold fewer than about 60 captures
LOG_LIMIT = 20_000                  # session log entries held while a recording runs


def parse_duration(text):
    """`60 s`, `5 min`, `2 h`, `90` (seconds), `0.5 min` -> seconds, or None."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(s|sec|seconds?|m|min|minutes?|h|hours?|)\s*", (text or "").lower())
    if not m:
        return None
    factor = {"s": 1.0, "m": 60.0, "h": 3600.0, "": 1.0}[m.group(2)[:1]]
    return float(m.group(1)) * factor


def parse_size(text):
    """`100 MB`, `1 GB`, `500` (megabytes), `64000 kB` -> bytes, or None."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(kb|mb|gb|)\s*", (text or "").lower())
    if not m:
        return None
    return float(m.group(1)) * {"kb": 1e3, "mb": 1e6, "gb": 1e9, "": 1e6}[m.group(2)]


@dataclass
class RecorderSettings:
    """What the user set on the Recorder page (settings of this program, as texts as typed)."""
    every: str = "60 s"             # one ordinary capture is kept per this interval
    memory: str = "100 MB"          # the samples of kept captures stay within this
    autosave: str = "5 min"         # the session file is written this often

    @property
    def every_seconds(self):
        value = parse_duration(self.every)
        return DEFAULT_EVERY if value is None else value

    @property
    def memory_bytes(self):
        value = parse_size(self.memory)
        return DEFAULT_MEMORY if value is None else max(value, LEAST_MEMORY)

    @property
    def autosave_seconds(self):
        value = parse_duration(self.autosave)
        return DEFAULT_AUTOSAVE if value is None or value <= 0 else value

    def problems(self):
        """What cannot be read, as sentences (the defaults are used for those)."""
        out = []
        if parse_duration(self.every) is None:
            out.append(f"`{self.every}` is no interval: 60 s is used")
        if parse_size(self.memory) is None:
            out.append(f"`{self.memory}` is no size: 100 MB is used")
        elif parse_size(self.memory) < LEAST_MEMORY:
            out.append("the memory bound is at least 1 MB")
        if not parse_duration(self.autosave):
            out.append(f"`{self.autosave}` is no interval: 5 min is used")
        return out

    def to_json(self):
        return asdict(self)

    @classmethod
    def from_json(cls, data):
        return cls(**{k: str(v) for k, v in (data or {}).items() if k in cls.__dataclass_fields__})


@dataclass
class Minute:
    start: datetime.datetime
    seen: int = 0                   # captures the loop brought in
    kept: int = 0
    errors: int = 0                 # captures with an error
    hits: int = 0                   # captures that matched the hunt conditions
    bus_seconds: float = 0.0        # record time examined

    @property
    def coverage(self):
        return self.bus_seconds / 60.0


def kept_as(capture):
    """Why the recorder kept a capture: `hit`, `error`, `sample`, or "" for one it did not judge."""
    return str(capture.extra.get("kept", "")).split(":")[0]


class Recorder:
    def __init__(self, settings=None):
        self.settings = settings or RecorderSettings()
        self.running = False
        self.started = None
        self.ended = None
        self.why_ended = ""
        self._clear()

    def _clear(self):
        self.seen = self.kept = self.dropped = self.errors = self.hits = self.samples = self.let_go = self.refused = 0
        self.bus_seconds = 0.0
        self.minutes = collections.deque(maxlen=MINUTES_KEPT)
        self.full = False               # pinned captures alone fill the memory bound
        self.last_sample = None         # when an ordinary capture was last kept
        self.last_autosave = None       # when the session file was last written (or the recording began)
        self.autosaves = 0
        self.autosave_path = ""
        self.autosave_error = ""

    # ---- running ----

    def start(self, now):
        self._clear()
        self.running, self.started, self.ended, self.why_ended = True, now, None, ""
        self.last_autosave = now

    def stop(self, now, why=""):
        if self.running:
            self.running, self.ended, self.why_ended = False, now, why

    def elapsed(self, now):
        if self.started is None:
            return 0.0
        return max(0.0, ((self.ended or now) - self.started).total_seconds())

    def coverage(self, now):
        """The share of the time since the recording began that was actually observed (0..1), or None."""
        total = self.elapsed(now)
        return self.bus_seconds / total if total > 0 and self.seen else None

    # ---- one capture ----

    def decide(self, now, errors=0, reasons=()):
        """Why this capture is kept - `hit: NACK`, `error`, `sample` - or "" to drop its samples."""
        if not self.running:
            return ""
        if reasons:
            return f"hit: {reasons[0]}"
        if errors:
            return "error"
        if self.last_sample is None or (now - self.last_sample).total_seconds() >= self.settings.every_seconds:
            return "sample"
        return ""

    def count(self, now, why, errors=0, hit=False, duration=0.0):
        """Count one capture: `why` as `decide` (and `plan`) left it."""
        if not self.running:
            return
        index = int(self.elapsed(now) // 60)
        start = self.started + datetime.timedelta(minutes=index)
        if not self.minutes or self.minutes[-1].start != start:
            self.minutes.append(Minute(start))
        minute = self.minutes[-1]
        self.seen += 1
        minute.seen += 1
        self.bus_seconds += duration
        minute.bus_seconds += duration
        if errors:
            self.errors += 1
            minute.errors += 1
        if hit:
            self.hits += 1
            minute.hits += 1
        if why:
            self.kept += 1
            minute.kept += 1
            if why == "sample":
                self.samples += 1
                self.last_sample = now
        else:
            self.dropped += 1

    def plan(self, captures, incoming, protect=()):
        """Make room within the memory bound for `incoming`, a capture about to be kept.

        captures: those held now, oldest first. Returns (keep, let_go): whether the new one may be
        kept at all, and which of the held ones to let go for it. Neither list is changed."""
        bound = self.settings.memory_bytes
        held = sum(c.nbytes for c in captures) + incoming.nbytes
        safe = {id(c) for c in protect}
        loose = [c for c in captures if not c.pinned and id(c) not in safe]
        order = [c for c in loose if kept_as(c) not in ("hit", "error")] + [c for c in loose if kept_as(c) in ("hit", "error")]
        let_go = []
        for capture in order:
            if held <= bound:
                break
            let_go.append(capture)
            held -= capture.nbytes
        self.full = held > bound
        if self.full:
            self.refused += 1
            return False, []
        self.let_go += len(let_go)
        return True, let_go

    # ---- the session file ----

    def autosave_due(self, now):
        return self.running and self.last_autosave is not None and \
            (now - self.last_autosave).total_seconds() >= self.settings.autosave_seconds

    def autosaved(self, now, path="", error=""):
        """The session file was written (or the attempt failed: the next one is due an interval on)."""
        self.last_autosave = now
        if error:
            self.autosave_error = error
        else:
            self.autosaves += 1
            self.autosave_path, self.autosave_error = path, ""

    # ---- what the page shows ----

    def status(self, now):
        """(text, lit): `recording 1:02:11 · 412 kept`, `ended 0:45:10 · 37 kept`, `off`."""
        kept = f"{units.thousands(self.kept)} kept"
        if self.running:
            return f"recording {units.elapsed(self.elapsed(now))} · {kept}", True
        if self.ended is not None:
            return f"ended after {units.elapsed(self.elapsed(now))} · {kept}", False
        return "off", False

    def rule(self, hunt_summary=""):
        """What is kept, in a sentence, with the hunt conditions as the Hunt section words them."""
        what = hunt_summary.split(" · ")[0] if hunt_summary else "the hunt conditions"
        return (f"Kept: every capture that matches the hunt conditions ({what}) or carries an error, and one ordinary "
                f"capture every {units.seconds(self.settings.every_seconds)}. The rest is counted, and its samples are dropped.")

    def to_json(self):
        return {"settings": self.settings.to_json(), "running": self.running,
                "started": self.started and self.started.isoformat(), "ended": self.ended and self.ended.isoformat(),
                "why_ended": self.why_ended, "seen": self.seen, "kept": self.kept, "dropped": self.dropped,
                "errors": self.errors, "hits": self.hits, "samples": self.samples, "let_go": self.let_go,
                "refused": self.refused, "bus_seconds": self.bus_seconds,
                "minutes": [[m.start.isoformat(), m.seen, m.kept, m.errors, m.hits, m.bus_seconds] for m in self.minutes]}

    @classmethod
    def from_json(cls, data, saved=None):
        """The recorder of a session file. A file written while the recording ran (an autosave that
        was never followed by a stop: a crash, a pulled plug) comes back as ended when it was saved."""
        out = cls(RecorderSettings.from_json((data or {}).get("settings")))
        if not data or not data.get("started"):
            return out
        out.started = datetime.datetime.fromisoformat(data["started"])
        if data.get("ended"):
            out.ended, out.why_ended = datetime.datetime.fromisoformat(data["ended"]), data.get("why_ended", "")
        else:
            last = max([out.started] + [datetime.datetime.fromisoformat(m[0]) for m in data.get("minutes", [])])
            out.ended = saved or last
            out.why_ended = "the file was written while the recording ran: what came after its last autosave is not in it"
        for key in ("seen", "kept", "dropped", "errors", "hits", "samples", "let_go", "refused"):
            setattr(out, key, int(data.get(key, 0)))
        out.last_autosave = saved
        out.bus_seconds = float(data.get("bus_seconds", 0.0))
        for start, seen, kept, errors, hits, bus in data.get("minutes", []):
            out.minutes.append(Minute(datetime.datetime.fromisoformat(start), int(seen), int(kept), int(errors), int(hits), float(bus)))
        return out
