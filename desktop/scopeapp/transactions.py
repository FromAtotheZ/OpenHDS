"""RDM transactions: every request with what came back, in one capture and over a session.

`pair(capture, decoded, measured)` goes through the packets of one decoded capture and gives one
Transaction per request, and one per reply whose request is not in the window:

    a request and the reply behind it, when the reply comes from the device that was asked and
    goes back to the controller that asked. The reply is the next packet with a break; the
    transaction number, the parameter and the response delay are then checked. A reply that is
    damaged or in doubt cannot be held to its addresses: it is taken for the reply when it starts
    within 2.8 ms of the request.
    a request with nothing behind it: `no reply` when at least 2.0 ms of quiet record follow it
    (measure's rule), else `reply not in window` - the window ended, or the next packet came,
    before the reply was due. That is not an error.
    a broadcast (FFFF:FFFFFFFF, or all devices of one manufacturer): no reply is expected.
    DISC_UNIQUE_BRANCH: its reply has no break and no header. The bytes behind the request are
    read as that reply (rdm.branch_reply): one clean answer names its sender, anything else is
    a collision or a damaged answer, nothing is `nobody answered` once 2.8 ms of record follow.
    a reply with no request in front: the request lies before the window.

`Book` is the session's side: the transactions of every capture (the newest `limit` of them), and
the passive device list - every responder UID that was seen answering, with its manufacturer id,
when it was last seen, how many of its replies were good and bad, its response delay (minimum,
last, maximum, against the 176 us - 2.0 ms of limits.RESPONSE_DELAY) and its signal levels.

What may make a device entry: only a reply that is all there, with a right checksum and no byte in
doubt, or one clean discovery answer (it carries a checksum of its own). A reply with a wrong
checksum, a reply cut off by the end of the window, anything with a flagged byte (the 16 ms and
32 ms windows) is listed as a transaction and never creates a device; it is counted against a
device only when that device is already known and was the one asked. At 1 sample per bit no delay
is judged or recorded, as nothing is judged there.

No Qt. Limits as everywhere: summaries of E1.20, not the standard itself.
"""
import collections
import datetime
from dataclasses import asdict, dataclass, field
from typing import Optional, Tuple

from . import limits, rdm, units
from .stats import Stat

OK, BAD, PART = "ok", "bad", "part"
BRANCH_WINDOW_US = 2800.0           # how long a controller waits for the answers to DISC_UNIQUE_BRANCH
LEVEL_KEYS = ("a_high", "a_low", "b_high", "b_low", "diff_mark", "diff_space", "common")

# outcome -> (state, the check column)
OUTCOMES = {
    "ack": (OK, "ok"),
    "timer": (OK, "ok, ACK_TIMER"),
    "overflow": (OK, "ok, more follows"),
    "nack": (PART, "NACK"),
    "late": (BAD, "reply late"),
    "early": (BAD, "reply early"),
    "no_reply": (BAD, "no reply"),
    "tn": (BAD, "wrong transaction"),
    "pid": (BAD, "wrong parameter"),
    "damaged": (BAD, "reply damaged"),
    "unexpected": (BAD, "reply to broadcast"),
    "not_seen": (PART, "reply not in window"),
    "cut": (PART, "reply cut off"),
    "orphan": (PART, "request not seen"),
    "uncertain": (PART, "uncertain"),
    "broadcast": (OK, "broadcast"),
    "answer": (OK, "1 device answered"),
    "nobody": (OK, "nobody answered"),
    "collision": (PART, "collision / damaged"),
}
BAD_REPLIES = ("late", "early", "tn", "pid", "unexpected")        # a reply that is all there and still wrong


@dataclass
class Transaction:
    capture: int                            # the capture it was seen in
    time: datetime.datetime                 # of that capture
    at_ms: float                            # where it starts in the record
    request: Optional[int]                  # packet index of the request in the capture; None: not in the window
    reply: Optional[int]                    # ... of the reply; None: none, or one without a break (discovery)
    controller: str                         # UID
    responder: str                          # UID that was asked, or that answered a discovery
    command: str                            # GET, SET, DISC
    pid: Optional[int]
    tn: Optional[int]                       # transaction number of the request (of the reply for an orphan)
    outcome: str                            # a key of OUTCOMES
    response: str = ""                      # `ACK, 19 bytes`, `NACK: data out of range`, `ACK_TIMER, 300 ms`
    detail: str = ""                        # what goes with the outcome: `asked 4A, answered 4B`, `0.85 ms seen`
    delay_us: Optional[float] = None
    span: Tuple[int, int] = (0, 0)          # samples: from the request's break to the end of the reply
    trusted: bool = False                   # the reply is all there, checksum right, nothing in doubt

    @property
    def state(self):
        return OUTCOMES[self.outcome][0]

    @property
    def check(self):
        return OUTCOMES[self.outcome][1]

    @property
    def parameter(self):
        return "" if self.pid is None else rdm.pid_text(self.pid)

    @property
    def route(self):
        return f"{self.controller} → {self.responder}"

    @property
    def is_nack(self):
        return self.outcome == "nack"

    def matches(self, needle):
        hay = " ".join((self.check, self.command, self.parameter, self.route, self.response, self.detail,
                        "" if self.tn is None else f"tn{self.tn:02x}")).lower()
        return all(word in hay for word in needle.lower().split())

    def to_json(self):
        out = asdict(self)
        out["time"] = self.time.isoformat()
        out["span"] = list(self.span)
        return out

    @classmethod
    def from_json(cls, data):
        data = dict(data)
        data["time"] = datetime.datetime.fromisoformat(data["time"])
        data["span"] = tuple(data.get("span", (0, 0)))
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


# ---- one capture ----

def _response_text(header, verified=True):
    if rdm.is_nack(header):
        text = f"NACK: {rdm.nack_reason(header)}"
    elif header.port_or_response == rdm.ACK_TIMER:
        text = f"ACK_TIMER, {rdm.timer_text(header) or 'no time given'}"
    else:
        text = f"{rdm.response_name(header)}, {header.parameter_length} byte{'' if header.parameter_length == 1 else 's'}"
    return text if verified else text + " (header only)"


def _command(header):
    return rdm.REQUESTS.get(header.command_class) or rdm.REPLIES.get(header.command_class) or f"CC {header.command_class:02X}"


def _trusted(p, m):
    """Is this reply fit to be believed: all there, checksum right, no doubt, its start not damaged?"""
    header = p.packet.rdm
    return bool(header is not None and header.checksum_ok and p.packet.complete and not m.doubts and m.wrong_start is None)


def pair(capture, decoded, measured):
    """The transactions of one capture, in the order they appear (see the module text)."""
    out = []
    us = 1e6 / decoded.sample_rate if decoded.sample_rate else 1.0
    judged = measured.samples_per_bit != 1
    packets = list(zip(decoded.packets, measured.packets))

    def make(at, **fields):
        out.append(Transaction(capture.number, capture.time, round(at * us / 1000.0, 3), **fields))

    def unanswered(k):
        """The request at position k of `packets` had no reply with a break behind it."""
        p, m = packets[k]
        header = m.header
        base = dict(request=p.index, reply=None, controller=header.source, responder=header.destination,
                    command=_command(header), pid=header.pid, tn=header.transaction, span=(p.start, p.end))
        nxt = next((q for q, n in packets[k + 1:] if n.role != "fragment"), None)
        end = p.bytes[-1].end + 1 if p.bytes else p.end
        seen_us = ((nxt.start if nxt is not None else capture.valid) - end) * us
        seen = f"{seen_us / 1000:.2f} ms seen behind it" if nxt is None else f"the next packet came after {seen_us / 1000:.2f} ms"
        if m.doubts:
            return make(p.start, outcome="uncertain", detail="the request itself", **base)
        if header.checksum_ok is None:
            return make(p.start, outcome="not_seen", detail="the window ends inside the request", **base)
        if header.checksum_ok is False:
            return make(p.start, outcome="damaged", detail="the request itself", **base)
        if rdm.is_branch_request(header):
            data, first = _behind(k)
            if data:
                answered = rdm.branch_reply(data)
                delay = (first - end) * us
                if answered is not None:
                    return make(p.start, outcome="answer", response=f"discovery reply, {len(data)} bytes",
                                delay_us=delay, trusted=True, **{**base, "responder": answered})
                return make(p.start, outcome="collision", response=f"{len(data)} bytes, not one clean reply",
                            delay_us=delay, **base)
            if seen_us >= BRANCH_WINDOW_US:
                return make(p.start, outcome="nobody", detail=seen, **base)
            return make(p.start, outcome="not_seen", detail=seen, **base)
        if rdm.is_broadcast(header.destination):
            return make(p.start, outcome="broadcast", detail="no reply is expected", **base)
        if any(q.code == "no_reply" for q in m.problems):
            return make(p.start, outcome="no_reply", detail=f"none in {seen_us / 1000:.1f} ms", **base)
        return make(p.start, outcome="not_seen", detail=seen, **base)

    def _behind(k):
        """The bytes read behind the request at position k without a break: (bytes, first sample)."""
        p, m = packets[k]
        tail = p.packet.trailing
        if tail:
            return bytes(tail), p.bytes[len(p.bytes) - len(tail)].start
        for q, n in packets[k + 1:]:
            if n.role != "fragment":
                break
            if not n.doubts:
                return bytes(q.packet.data), q.start
        return b"", 0

    def answered(k, j):
        """The request at position k and the reply at position j belong together."""
        (p, m), (q, n) = packets[k], packets[j]
        asked, reply = m.header, n.header
        delay = (q.start - (p.bytes[-1].end + 1)) * us if p.bytes else None
        base = dict(request=p.index, reply=q.index, controller=asked.source, responder=asked.destination,
                    command=_command(asked), pid=asked.pid, tn=asked.transaction, delay_us=delay, span=(p.start, q.end))
        verified = reply.checksum_ok is True and n.wrong_start is None
        response = _response_text(reply, verified)
        if m.doubts or n.doubts:
            return make(p.start, outcome="uncertain", response=response, **base)
        if n.wrong_start is not None or reply.checksum_ok is False or asked.checksum_ok is not True:
            return make(p.start, outcome="damaged", response="checksum bad" if asked.checksum_ok else "", **base,
                        detail="" if asked.checksum_ok else "the request itself")
        if not q.packet.complete or reply.checksum_ok is None:
            return make(p.start, outcome="cut", response=response, detail="the window ends inside the reply", **base)
        trusted = dict(response=response, trusted=True)
        if reply.transaction != asked.transaction:
            return make(p.start, outcome="tn", detail=f"asked {asked.transaction:02X}, answered {reply.transaction:02X}",
                        **trusted, **base)
        if reply.pid != asked.pid and asked.pid != rdm.QUEUED_MESSAGE:
            return make(p.start, outcome="pid", detail=f"answered {rdm.pid_text(reply.pid)}", **trusted, **base)
        if rdm.is_broadcast(asked.destination):
            return make(p.start, outcome="unexpected", detail="no reply is expected", **trusted, **base)
        verdict = limits.RESPONSE_DELAY.judge(delay, us) if judged else "ok"
        if verdict in ("high", "low"):
            return make(p.start, outcome="late" if verdict == "high" else "early",
                        detail=f"limit {limits.RESPONSE_DELAY.text}", **trusted, **base)
        kind = {rdm.NACK: "nack", rdm.ACK_TIMER: "timer", rdm.ACK_OVERFLOW: "overflow"}.get(reply.port_or_response, "ack")
        return make(p.start, outcome=kind, **trusted, **base)

    def orphan(j):
        q, n = packets[j]
        reply = n.header
        base = dict(request=None, reply=q.index, controller=reply.destination, responder=reply.source,
                    command=_command(reply), pid=reply.pid, tn=reply.transaction, span=(q.start, q.end))
        if n.doubts:
            return make(q.start, outcome="uncertain", response=_response_text(reply, False), **base)
        if reply.checksum_ok is False:
            return make(q.start, outcome="damaged", response="checksum bad", **base)
        return make(q.start, outcome="orphan", response=_response_text(reply, reply.checksum_ok is True),
                    trusted=_trusted(q, n), detail="" if q.packet.complete else "the window ends inside the reply", **base)

    waiting = None                          # position in `packets` of a request that has no reply yet
    for j, (q, n) in enumerate(packets):
        if n.role == "fragment":
            continue
        if n.role == "reply" and n.header is not None:
            asked = packets[waiting][1].header if waiting is not None else None
            belongs = asked is not None and n.header.destination == asked.source and (
                n.header.source == asked.destination or rdm.is_broadcast(asked.destination))
            if asked is not None and not belongs and (n.doubts or n.header.checksum_ok is False):
                behind = packets[waiting][0]                # its addresses may be misread: go by where it is
                belongs = bool(behind.bytes) and (q.start - behind.bytes[-1].end) * us <= BRANCH_WINDOW_US
            if belongs:
                answered(waiting, j)
            else:
                if waiting is not None:
                    unanswered(waiting)
                orphan(j)
            waiting = None
            continue
        if waiting is not None:
            unanswered(waiting)
            waiting = None
        if n.role == "request" and n.header is not None:
            waiting = j
    if waiting is not None:
        unanswered(waiting)
    return out


# ---- the session ----

@dataclass
class Delay:
    """The response delay of one device: minimum, last, maximum, and how many broke a limit."""
    n: int = 0
    lo: Optional[float] = None
    hi: Optional[float] = None
    last: Optional[float] = None
    lo_capture: Optional[int] = None
    hi_capture: Optional[int] = None
    last_capture: Optional[int] = None
    early: int = 0
    late: int = 0

    def add(self, value, capture, verdict=None):
        self.n += 1
        self.last, self.last_capture = value, capture
        if self.lo is None or value < self.lo:
            self.lo, self.lo_capture = value, capture
        if self.hi is None or value > self.hi:
            self.hi, self.hi_capture = value, capture
        self.early += verdict == "low"
        self.late += verdict == "high"

    @property
    def ok(self):
        return not (self.early or self.late)

    @property
    def verdict(self):
        """`in limits`, `2 too late`, `1 too early, 2 too late`; "" before the first delay."""
        if not self.n:
            return ""
        parts = ([f"{self.early} too early"] if self.early else []) + ([f"{self.late} too late"] if self.late else [])
        return ", ".join(parts) or "in limits"


@dataclass
class Device:
    uid: str
    first_seen: Optional[datetime.datetime] = None
    last_seen: Optional[datetime.datetime] = None
    last_capture: Optional[int] = None      # the capture of its newest reply
    good: int = 0                           # replies that were all there and right
    bad: int = 0                            # damaged, wrong transaction number or parameter, outside the delay limits
    nacks: int = 0                          # of the good ones
    missed: int = 0                         # requests to it that got no reply in a full window
    discovered: int = 0                     # clean answers to DISC_UNIQUE_BRANCH
    delay: Delay = field(default_factory=Delay)
    levels: dict = field(default_factory=dict)      # level name -> stats.Stat

    @property
    def manufacturer(self):
        return rdm.manufacturer(self.uid)

    @property
    def levels_text(self):
        mean = {key: stat.mean for key, stat in self.levels.items()}
        if mean.get("diff_mark") is not None:
            return (f"A−B {units.volts(mean['diff_mark'], signed=True)[:-2]} / "
                    f"{units.volts(mean['diff_space'], signed=True)} · CM {units.volts(mean['common'])}")
        for wire in ("a", "b"):
            if mean.get(wire + "_high") is not None:
                return f"{wire.upper()} {mean[wire + '_high']:.2f} / {mean[wire + '_low']:.2f} V"
        return "–"

    @property
    def levels_short(self):
        """The same for a table column whose title names the unit: `+2.56 / −1.60 · CM 1.44`."""
        return self.levels_text.replace("A−B ", "").replace(" V", "")


class Book:
    """The transactions and the device list of a session."""

    def __init__(self, limit=5000):
        self.limit = limit
        self.reset()

    def reset(self):
        self.transactions = collections.deque(maxlen=self.limit)       # the newest ones
        self.total = 0                      # transactions seen in all
        self.counts = collections.Counter()         # by outcome
        self.devices = {}                   # UID -> Device, in the order first seen
        self.controllers = {}               # UID -> transactions it started
        self.unattributed = 0               # bad or missing replies of devices that are not on the list

    def add(self, capture, transactions, measured=None):
        """Take the transactions of one capture (from `pair`); measured: its measure.CaptureMeasure,
        for the levels of the replies."""
        for t in transactions:
            self.transactions.append(t)
            self.total += 1
            self.counts[t.outcome] += 1
            if t.request is not None and t.outcome not in ("uncertain", "damaged"):
                self.controllers[t.controller] = self.controllers.get(t.controller, 0) + 1
            if t.trusted:                   # a reply fit to be believed: only this makes a device
                device = self.devices.get(t.responder)
                if device is None:
                    device = self.devices[t.responder] = Device(t.responder, first_seen=t.time)
                device.last_seen, device.last_capture = t.time, t.capture
                if t.outcome == "answer":
                    device.discovered += 1
                    continue
                bad = t.outcome in BAD_REPLIES
                device.bad += bad
                device.good += not bad
                device.nacks += t.outcome == "nack"
                if measured is not None and t.reply is not None:
                    levels = measured.packets[t.reply - 1].levels
                    for key in LEVEL_KEYS:
                        device.levels.setdefault(key, Stat()).add(getattr(levels, key), t.capture)
                if t.delay_us is not None and t.request is not None and (measured is None or measured.samples_per_bit != 1):
                    verdict = limits.RESPONSE_DELAY.judge(t.delay_us, measured.tolerance_us if measured is not None else 1.0)
                    device.delay.add(t.delay_us, t.capture, verdict)
                continue
            device = self.devices.get(t.responder)
            if t.outcome in ("damaged", "no_reply"):
                if device is None or t.request is None:
                    self.unattributed += 1          # nobody on the list to count it against
                elif t.outcome == "damaged":
                    device.bad += 1
                else:
                    device.missed += 1

    # ---- reading ----

    def filtered(self, text="", nack=False, no_reply=False, faults=False):
        """The transactions to show, oldest first: all, or with a chip pressed only those kinds."""
        chosen = list(self.transactions)
        if nack or no_reply or faults:
            chosen = [t for t in chosen if (nack and t.is_nack) or (no_reply and t.outcome == "no_reply")
                      or (faults and t.state == BAD)]
        if text.strip():
            chosen = [t for t in chosen if t.matches(text)]
        return chosen

    @property
    def faults(self):
        return sum(n for outcome, n in self.counts.items() if OUTCOMES[outcome][0] == BAD)

    def headline(self):
        if not self.total:
            return "No RDM transaction seen yet."
        controllers = ", ".join(self.controllers) or "none seen asking"
        return (f"{units.thousands(self.total)} transaction{'' if self.total == 1 else 's'} · controller {controllers} · "
                f"{len(self.devices)} device{'' if len(self.devices) == 1 else 's'} seen answering")

    # ---- the session file ----

    def to_json(self):
        def stat(s):
            return [s.n, s.total, s.lo, s.hi, s.lo_capture, s.hi_capture, s.low, s.high]
        devices = []
        for d in self.devices.values():
            devices.append({"uid": d.uid, "first_seen": d.first_seen and d.first_seen.isoformat(),
                            "last_seen": d.last_seen and d.last_seen.isoformat(), "last_capture": d.last_capture,
                            "good": d.good, "bad": d.bad, "nacks": d.nacks, "missed": d.missed, "discovered": d.discovered,
                            "delay": asdict(d.delay), "levels": {k: stat(v) for k, v in d.levels.items()}})
        return {"total": self.total, "counts": dict(self.counts), "controllers": dict(self.controllers),
                "unattributed": self.unattributed, "devices": devices,
                "transactions": [t.to_json() for t in self.transactions]}

    @classmethod
    def from_json(cls, data, limit=5000):
        out = cls(limit)
        if not data:
            return out
        out.total, out.unattributed = int(data.get("total", 0)), int(data.get("unattributed", 0))
        out.counts.update({k: int(v) for k, v in data.get("counts", {}).items() if k in OUTCOMES})
        out.controllers = {k: int(v) for k, v in data.get("controllers", {}).items()}
        for d in data.get("devices", []):
            device = Device(d["uid"], d.get("first_seen") and datetime.datetime.fromisoformat(d["first_seen"]),
                            d.get("last_seen") and datetime.datetime.fromisoformat(d["last_seen"]), d.get("last_capture"),
                            int(d.get("good", 0)), int(d.get("bad", 0)), int(d.get("nacks", 0)), int(d.get("missed", 0)),
                            int(d.get("discovered", 0)), Delay(**d.get("delay", {})),
                            {k: Stat(*v) for k, v in d.get("levels", {}).items()})
            out.devices[device.uid] = device
        for t in data.get("transactions", []):
            out.transactions.append(Transaction.from_json(t))
        return out
