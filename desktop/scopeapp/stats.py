"""Statistics across a session: min / mean / max / count of every measure, per sender, with the
capture that holds each extreme and how many values broke the limit.

`SessionStats.add(capture, measured, cycle_seconds)` takes one measured capture. The rows the
statistics view shows come from `timing_rows` and `level_cards`. Everything counts what was
captured, not all traffic: `coverage` says how much of the time that is.

The controller's DMX frames add three rows: break to break (to the next break in the capture,
held to 1196 µs or more), the refresh rate (to the next DMX frame), and the length of a frame that
is all in the capture (not judged). The first two need two breaks in one capture: at 8 ms that
takes frames shorter than about 170 slots.

Captures read at 2 or 1 samples per bit (the 16 ms and 32 ms windows): a packet with doubts
(measure) is counted in `uncertain`, its marked bytes in `flagged`, and nothing else of it is kept -
no timing value, no level, no sender made from a header that may be misread. At 1 sample per bit no
timing value is recorded at all, because none is judged there.
"""
from dataclasses import dataclass, field
from typing import Optional

from . import limits, units

CONTROLLER = "controller"
IDLE = "idle"

_WORDS = {"break": ("too short", "too long"), "mab": ("too short", "too long"), "delay": ("too early", "too late"),
          "bit_rate": ("too slow", "too fast"), "break_to_break": ("too short", "too long"),
          "refresh": ("too slow", "too fast"), "duration": ("too short", "too long")}
_NAMES = {"break": "Break", "mab": "Mark after break", "bit_rate": "Bit rate", "delay": "Response delay",
          "break_to_break": "Break to break", "refresh": "Refresh rate", "duration": "DMX packet length"}
NOT_JUDGED = limits.Limit(None, None, "–")
FRAME_KEYS = ("break_to_break", "refresh", "duration")
CONTROLLER_MEASURES = (("break", limits.CONTROLLER_BREAK), ("mab", limits.CONTROLLER_MAB), ("bit_rate", limits.BIT_RATE),
                       ("break_to_break", limits.BREAK_TO_BREAK), ("refresh", limits.REFRESH), ("duration", NOT_JUDGED))
RESPONDER_MEASURES = (("delay", limits.RESPONSE_DELAY), ("break", limits.RESPONDER_BREAK), ("mab", limits.RESPONDER_MAB))
LEVEL_KEYS = ("a_high", "a_low", "b_high", "b_low", "diff_mark", "diff_space", "common")


@dataclass
class Stat:
    n: int = 0
    total: float = 0.0
    lo: Optional[float] = None
    hi: Optional[float] = None
    lo_capture: Optional[int] = None
    hi_capture: Optional[int] = None
    low: int = 0                # values under the limit
    high: int = 0               # values over the limit

    def add(self, value, capture=None, verdict=None):
        if value is None:
            return
        self.n += 1
        self.total += value
        if self.lo is None or value < self.lo:
            self.lo, self.lo_capture = value, capture
        if self.hi is None or value > self.hi:
            self.hi, self.hi_capture = value, capture
        if verdict == "low":
            self.low += 1
        elif verdict == "high":
            self.high += 1

    @property
    def mean(self):
        return self.total / self.n if self.n else None


@dataclass
class Sender:
    key: str                    # CONTROLLER or a responder's UID
    uid: Optional[str] = None
    packets: int = 0
    dmx: int = 0
    timing: dict = field(default_factory=dict)      # measure -> Stat
    levels: dict = field(default_factory=dict)      # level -> Stat

    @property
    def title(self):
        return "Controller" if self.key == CONTROLLER else "Fixture"

    @property
    def summary(self):
        if self.key == CONTROLLER:
            return f"{units.thousands(self.packets)} packets, {units.thousands(self.dmx)} of them DMX"
        return f"{units.thousands(self.packets)} " + ("reply" if self.packets == 1 else "replies")


@dataclass
class StatRow:
    key: str
    name: str
    min: str
    mean: str
    max: str
    limit: str
    ok: bool
    check: str
    min_bad: bool
    max_bad: bool
    min_capture: Optional[int]
    max_capture: Optional[int]
    n: int


@dataclass
class LevelCard:
    name: str
    source: str
    levels: str
    note: str
    ok: Optional[bool]          # None: nothing to check against


def _value(key, value):
    if value is None:
        return "–"
    if key == "refresh":
        return units.hertz(value)
    return units.thousands(round(value, -1)) if key == "bit_rate" else units.micros(value)


class SessionStats:
    def __init__(self):
        self.reset()

    def reset(self):
        self.captures = 0
        self.packets = 0
        self.bus_seconds = 0.0          # record time examined
        self.wall_seconds = 0.0         # time the capture loop took for it
        self.senders = {}               # key -> Sender, in the order they were first seen
        self.idle = {key: Stat() for key in ("a", "b", "diff", "common")}
        self.uncertain = 0              # packets with doubts (2 or 1 samples per bit): shown, never counted as errors
        self.flagged = 0                # bytes the low-rate decoders marked, in those and in fragments

    def _sender(self, key, uid=None):
        sender = self.senders.get(key)
        if sender is None:
            sender = self.senders[key] = Sender(key, uid)
        if uid and not sender.uid:
            sender.uid = uid
        return sender

    def add(self, capture, measured, cycle_seconds=None):
        """Count one measured capture. cycle_seconds: how long the loop took for it (for coverage)."""
        number = capture.number
        self.captures += 1
        self.bus_seconds += capture.duration
        self.wall_seconds += capture.duration if cycle_seconds is None else max(cycle_seconds, capture.duration)
        tolerance = measured.tolerance_us
        judged = measured.samples_per_bit != 1
        for m in measured.packets:
            self.flagged += m.flagged
            if m.role == "fragment":
                continue
            self.packets += 1
            if m.doubts:
                self.uncertain += 1
                continue
            responder = m.role == "reply"
            sender = self._sender(m.sender if responder else CONTROLLER, m.uid)
            sender.packets += 1
            sender.dmx += m.role == "dmx"
            frame = m.role == "dmx"         # break to break, refresh and length: of the DMX frames
            values = {"break": m.break_us, "mab": m.mab_us, "bit_rate": m.bit_rate, "delay": m.response_delay_us,
                      "break_to_break": m.break_to_break_us if frame else None, "refresh": m.refresh_hz if frame else None,
                      "duration": m.duration_us if frame else None}
            for key, limit in (RESPONDER_MEASURES if responder else CONTROLLER_MEASURES) if judged else ():
                if values[key] is None and key in FRAME_KEYS and key not in sender.timing:
                    continue                # no empty entry for a sender that never had a frame to measure
                stat = sender.timing.setdefault(key, Stat())
                slack = 0.0 if key == "bit_rate" or values[key] is None else \
                    values[key] ** 2 * tolerance / 1e6 if key == "refresh" else tolerance      # one sample, in Hz
                stat.add(values[key], number, limit.judge(values[key], slack))
            for key in LEVEL_KEYS:
                sender.levels.setdefault(key, Stat()).add(getattr(m.levels, key), number)
        for key, stat in self.idle.items():
            stat.add(getattr(measured.idle, key), number)

    # ---- what the view shows ----

    @property
    def coverage(self):
        """Fraction of the time that was examined (0..1), or None before the first capture."""
        return self.bus_seconds / self.wall_seconds if self.wall_seconds > 0 else None

    def coverage_text(self):
        c = self.coverage
        return "–" if c is None else f"{c * 100:.1f} % of bus time"

    def headline(self):
        if not self.captures:
            return "No captures yet.", "Statistics build up while the capture loop runs."
        c = self.coverage or 0.0
        first = (f"{units.thousands(self.captures)} capture{'s' if self.captures != 1 else ''} in "
                 f"{units.elapsed(self.wall_seconds)} · {c * 100:.1f} % of bus time.")
        odds = f"A fault that happens once is caught about 1 time in {max(1, round(1 / c))}." if c > 0 else ""
        return first, odds

    def uncertain_text(self):
        """What the low-rate decoders left in doubt, as one line; "" when there is nothing."""
        if not (self.uncertain or self.flagged):
            return ""
        return (f"{units.thousands(self.uncertain)} packet{'' if self.uncertain == 1 else 's'} with flagged or doubtful "
                f"bytes ({units.thousands(self.flagged)} byte{'' if self.flagged == 1 else 's'} flagged) at 2 or 1 samples "
                "per bit: shown, not counted as errors")

    def timing_rows(self, key):
        sender = self.senders.get(key)
        if sender is None:
            return []
        out = []
        for name, limit in (CONTROLLER_MEASURES if key == CONTROLLER else RESPONDER_MEASURES):
            stat = sender.timing.get(name)
            if stat is None or not stat.n:
                continue
            low_word, high_word = _WORDS[name]
            parts = ([f"{stat.low} {low_word}"] if stat.low else []) + ([f"{stat.high} {high_word}"] if stat.high else [])
            unlimited = limit.lo is None and limit.hi is None
            out.append(StatRow(name, _NAMES[name], _value(name, stat.lo), _value(name, stat.mean), _value(name, stat.hi),
                               limit.text, not parts, ", ".join(parts) or ("not judged" if unlimited else "in limits"),
                               bool(stat.low), bool(stat.high), stat.lo_capture, stat.hi_capture, stat.n))
        return out

    def level_cards(self):
        cards = []
        for sender in self.senders.values():
            mean = {key: stat.mean for key, stat in sender.levels.items()}
            if mean.get("diff_mark") is not None:
                text = (f"A−B {units.volts(mean['diff_mark'], signed=True)[:-2]} / "
                        f"{units.volts(mean['diff_space'], signed=True)} · CM {units.volts(mean['common'])}")
                worst = min(sender.levels["diff_mark"].lo, -sender.levels["diff_space"].hi)
                note, ok = _margin(worst, 1.5)
            elif mean.get("a_high") is not None or mean.get("b_high") is not None:
                wire = "a" if mean.get("a_high") is not None else "b"
                text = f"{wire.upper()} {mean[wire + '_high']:.2f} / {mean[wire + '_low']:.2f} V"
                note, ok = "one wire only: nothing to check A − B against", None
            else:
                continue
            cards.append(LevelCard(sender.title, sender.uid or ("no RDM seen" if sender.key == CONTROLLER else sender.key),
                                   text, note, ok))
        if self.idle["diff"].n:
            text = f"A−B {units.volts(self.idle['diff'].mean, signed=True)} · CM {units.volts(self.idle['common'].mean)}"
            note, ok = _margin(self.idle["diff"].lo, 0.2)
            cards.append(LevelCard("Idle bus", "bias only", text, note, ok))
        elif self.idle["a"].n or self.idle["b"].n:
            wire = "a" if self.idle["a"].n else "b"
            cards.append(LevelCard("Idle bus", "bias only", f"{wire.upper()} {self.idle[wire].mean:.2f} V",
                                   "one wire only: nothing to check A − B against", None))
        return cards

    # ---- the session file ----

    def to_json(self):
        def stat(s):
            return [s.n, s.total, s.lo, s.hi, s.lo_capture, s.hi_capture, s.low, s.high]
        return {"captures": self.captures, "packets": self.packets, "bus_seconds": self.bus_seconds,
                "wall_seconds": self.wall_seconds, "uncertain": self.uncertain, "flagged": self.flagged,
                "senders": [{"key": s.key, "uid": s.uid, "packets": s.packets, "dmx": s.dmx,
                             "timing": {k: stat(v) for k, v in s.timing.items()},
                             "levels": {k: stat(v) for k, v in s.levels.items()}} for s in self.senders.values()],
                "idle": {k: stat(v) for k, v in self.idle.items()}}

    @classmethod
    def from_json(cls, data):
        out = cls()
        if not data:
            return out
        out.captures, out.packets = int(data.get("captures", 0)), int(data.get("packets", 0))
        out.bus_seconds, out.wall_seconds = float(data.get("bus_seconds", 0)), float(data.get("wall_seconds", 0))
        out.uncertain, out.flagged = int(data.get("uncertain", 0)), int(data.get("flagged", 0))
        for s in data.get("senders", []):
            sender = out._sender(s["key"], s.get("uid"))
            sender.packets, sender.dmx = int(s.get("packets", 0)), int(s.get("dmx", 0))
            sender.timing = {k: Stat(*v) for k, v in s.get("timing", {}).items()}
            sender.levels = {k: Stat(*v) for k, v in s.get("levels", {}).items()}
        for k, v in data.get("idle", {}).items():
            out.idle[k] = Stat(*v)
        return out


def _margin(value, limit):
    """(`0.9 V above the 1.5 V limit`, True) for the smallest value seen against a lower limit."""
    gap = value - limit
    digits = 1 if abs(gap) >= 0.5 else 2
    return f"{abs(gap):.{digits}f} V {'above' if gap >= 0 else 'below'} the {limit:g} V limit", gap >= 0
