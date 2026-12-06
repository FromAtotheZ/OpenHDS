"""Software triggers ("hunt"): keep a capture when its decoded content matches, then act.

The scope triggers on an edge only. The hunt looks at every capture the loop brings in and picks
out those that have what was asked for:

    a NACK                        an RDM reply with response type NACK
    an error                      checksum, framing (also a DMX frame of more than 512 slots),
                                  timing (break, mark after break, break to break, response delay,
                                  no reply) - each can be switched on its own; the UI has one box
    a parameter id                any RDM message with this PID (hex)
    a device                      any RDM message to or from this UID (text as shown, `7FF1:00000101`)
    a start code                  any packet with this start code (hex)
    a break shorter than          any packet whose break is under this many microseconds

`match` returns the reasons; `Hunt.check` counts and says what to do: stop the loop, save (pin the
capture with a label naming the reason), beep. The loop sees only a few percent of the bus time,
so a hunt samples the traffic; it does not watch all of it.

A packet read at 2 or 1 samples per bit that carries doubts (measure: marked bytes, a checksum
that does not add up) matches nothing: what it says cannot be relied on.
"""
import re
from dataclasses import asdict, dataclass


@dataclass
class HuntSettings:
    nack: bool = True
    checksum: bool = True
    framing: bool = True
    timing: bool = True
    pid_on: bool = False
    pid: str = "0060"
    uid_on: bool = False
    uid: str = ""
    start_code_on: bool = False
    start_code: str = "CC"
    short_break_on: bool = False
    short_break: str = "92 µs"
    stop: bool = False
    save: bool = True
    beep: bool = True

    @property
    def any_error(self):
        return self.checksum and self.framing and self.timing

    def set_any_error(self, on):
        self.checksum = self.framing = self.timing = bool(on)

    def summary(self):
        """`NACK, any error · save, beep`, as the collapsed section shows it."""
        what = ["NACK"] * self.nack
        if self.any_error:
            what.append("any error")
        else:
            what += [name for name, on in (("checksum", self.checksum), ("framing", self.framing),
                                           ("timing", self.timing)) if on]
        if self.pid_on and parse_hex(self.pid, 4) is not None:
            what.append(f"PID {parse_hex(self.pid, 4):04X}")
        if self.uid_on and self.uid.strip():
            what.append(self.uid.strip().upper())
        if self.start_code_on and parse_hex(self.start_code, 2) is not None:
            what.append(f"start {parse_hex(self.start_code, 2):02X}")
        if self.short_break_on and parse_micros(self.short_break) is not None:
            what.append(f"break < {parse_micros(self.short_break):g} µs")
        then = [name for name, on in (("stop", self.stop), ("save", self.save), ("beep", self.beep)) if on]
        return f"{', '.join(what) or 'nothing'} · {', '.join(then) or 'count only'}"

    def to_json(self):
        return asdict(self)

    @classmethod
    def from_json(cls, data):
        known = {k: v for k, v in (data or {}).items() if k in cls.__dataclass_fields__}
        return cls(**known)


def parse_hex(text, digits):
    """A hex number of at most `digits` digits (`0060`, `60`, `0x60`), or None."""
    m = re.fullmatch(r"\s*(?:0[xX])?([0-9A-Fa-f]{1,%d})\s*" % digits, text or "")
    return int(m.group(1), 16) if m else None


def parse_micros(text):
    """`92 µs`, `92us`, `92`, `0.1 ms` -> microseconds, or None."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(µs|us|ms|)\s*", (text or "").replace("μ", "µ"))
    if not m:
        return None
    return float(m.group(1)) * (1000.0 if m.group(2) == "ms" else 1.0)


def _uid_key(text):
    return re.sub(r"[^0-9A-F]", "", (text or "").upper())


def match(settings, decoded, measured):
    """The reasons this capture is a hit, in the order found (empty: no hit). Each reason is a
    short label such as `NACK`, `bad reply`, `short break`, `PID 0060`."""
    reasons = []
    pid = parse_hex(settings.pid, 4) if settings.pid_on else None
    uid = _uid_key(settings.uid) if settings.uid_on else ""
    start_code = parse_hex(settings.start_code, 2) if settings.start_code_on else None
    shortest = parse_micros(settings.short_break) if settings.short_break_on else None

    def add(reason):
        if reason not in reasons:
            reasons.append(reason)

    for p, m in zip(decoded.packets, measured.packets):
        header = m.header
        if m.doubts:
            continue
        if settings.nack and m.is_nack:
            add("NACK")
        for problem in m.problems:
            if problem.code == "checksum" and settings.checksum:
                add("bad reply" if m.role == "reply" else "bad checksum")
            elif problem.code == "framing" and settings.framing:
                add("framing error")
            elif problem.code == "slots" and settings.framing:
                add("over 512 slots")
            elif problem.timing and settings.timing:
                short = problem.verdict == "low"
                add({"break": "short break" if short else "long break", "mab": "short MAB" if short else "long MAB",
                     "break_to_break": "short break to break" if short else "long break to break",
                     "delay": "early reply" if short else "late reply", "no_reply": "no reply"}[problem.code])
        if pid is not None and header is not None and header.pid == pid:
            add(f"PID {pid:04X}")
        if uid and header is not None and uid in (_uid_key(header.source), _uid_key(header.destination)):
            add(f"UID {settings.uid.strip().upper()}")
        if start_code is not None and p.packet.start_code == start_code:
            add(f"start {start_code:02X}")
        if shortest is not None and m.break_us is not None and m.break_us < shortest:
            add("short break")
    return reasons


class Hunt:
    """The running hunt: counts what it has checked and what it has found."""

    def __init__(self, settings=None):
        self.settings = settings or HuntSettings()
        self.running = False
        self.ended = False
        self.checked = 0
        self.hits = 0

    def start(self):
        self.running, self.ended, self.checked, self.hits = True, False, 0, 0

    def stop(self):
        if self.running:
            self.running, self.ended = False, True

    def check(self, decoded, measured):
        """Look at one capture. Returns the reasons (empty for no hit); nothing while not running."""
        if not self.running:
            return []
        self.checked += 1
        reasons = match(self.settings, decoded, measured)
        if reasons:
            self.hits += 1
        return reasons

    def status(self):
        """(text, lit): `412 checked · 1 hit` while running, `ended · 3 hits`, `off`."""
        hits = f"{self.hits} hit{'' if self.hits == 1 else 's'}"
        if self.running:
            return f"{self.checked} checked · {hits}", True
        return (f"ended · {hits}", False) if self.ended else ("off", False)

