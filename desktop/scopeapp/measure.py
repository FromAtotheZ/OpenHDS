"""Per-packet timing and levels of a decoded capture, checked against the limits.

`measure_capture(capture, decoded)` returns a CaptureMeasure: one PacketMeasure per decoded packet
and the levels of the idle bus.

Timing (microseconds, from sample positions, so good to one sample period):
    break, mark after break     as scopedecode reports them
    inter-slot                  the longest mark between two slots of the packet (4 or more samples
                                per bit only)
    bit rate                    from the falling edges inside each slot against the slot's start
                                edge, edges placed between samples by interpolation
    response delay              from the end of a request's last stop bit to the start of the reply's
                                break, when both are in the capture
    no reply                    a GET / SET to one device followed by at least 2.0 ms of record
                                with no packet in it
    duration                    of a packet that is all in the record: from the first sample of its
                                break to the last of its last stop bit
    break to break              from its break to the next break in the record, whatever packet
                                that starts; a DMX frame (start code 0) is held to 1196 µs or more
    refresh rate                of a DMX frame: 1 / the time from its break to the next DMX frame's
    slots                       a DMX frame of more than 512 slots is an error

Levels (volts): for each wire the medians of the samples above and below the middle of the swing
inside the packet; with both wires A − B (mark and space) and the common mode (A + B) / 2.

At 2 and at 1 sample per bit (the 16 ms and 32 ms windows) the decoders mark bytes they are not sure
of, and they can lose or misread a byte without a mark (analysis/low_rate_decode.md). There nothing
that rests on the value of a byte is called an error: a packet with a marked byte (`flagged`), a
checksum that does not add up, a low stop bit - they go to `doubts`, not to `problems`. At 2 samples
per bit the timing limits are still judged on packets that carry no mark; at 1 sample per bit
nothing is judged at all. A doubt is shown; it is never counted.

Who sent a packet: an RDM reply names its sender; everything else with a break is put down to the
controller. A packet that follows a request, is no RDM message by its first two bytes, but carries
the request's addresses and transaction number is taken for the reply with its start damaged
(`wrong_start`): the fault this bus is known for.
"""
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from scopedecode import ByteFlag, PacketKind
from scopedecode.packets import rdm_header

from . import limits, rdm, units

MARGIN_US = 60.0                # around a packet, samples that are not counted as idle bus


@dataclass
class Levels:
    a_high: Optional[float] = None
    a_low: Optional[float] = None
    b_high: Optional[float] = None
    b_low: Optional[float] = None
    diff_mark: Optional[float] = None
    diff_space: Optional[float] = None
    common: Optional[float] = None


@dataclass
class IdleLevels:
    a: Optional[float] = None
    b: Optional[float] = None
    diff: Optional[float] = None
    common: Optional[float] = None
    samples: int = 0


@dataclass
class Problem:
    code: str                   # checksum, framing, slots, break, mab, break_to_break, delay, no_reply;
    #                             as a doubt also: flagged
    text: str                   # `break 84 µs`, `checksum bad`, `reply late`
    measured: str = ""          # `limit 92 µs or more`, `2.31 ms, max 2.0 ms`
    verdict: str = ""           # for a timing value: "low" or "high"

    @property
    def timing(self):
        return self.code in TIMING_CODES


TIMING_CODES = ("break", "mab", "break_to_break", "delay", "no_reply")


@dataclass
class PacketMeasure:
    index: int
    role: str                               # request, reply, dmx, other, fragment
    sender: str                             # "controller", a responder's UID, or "" for a fragment
    uid: Optional[str] = None               # the sender's UID where a header names it
    header: Optional[object] = None         # the RdmHeader (read past a damaged start for wrong_start)
    break_us: Optional[float] = None
    mab_us: Optional[float] = None
    interslot_us: Optional[float] = None
    bit_rate: Optional[float] = None
    response_delay_us: Optional[float] = None       # on a reply
    request: Optional[int] = None           # on a reply: index of its request
    reply: Optional[int] = None             # on a request: index of its reply
    reply_window_us: Optional[float] = None         # on a request: record seen after it without a reply
    wrong_start: Optional[bytes] = None     # on a reply: its first two bytes when they are not CC 01
    weak_diff: Optional[float] = None       # ... and A − B (or the wire) at mark over those two bytes
    duration_us: Optional[float] = None     # break to the last stop bit, when all of it is in the record
    break_to_break_us: Optional[float] = None       # to the next break in the record
    next_break: Optional[int] = None        # ... the index of the packet that starts there
    refresh_hz: Optional[float] = None      # a DMX frame: 1 / the time to the next DMX frame's break
    next_frame: Optional[int] = None        # ... the index of that frame
    levels: Levels = field(default_factory=Levels)
    problems: list = field(default_factory=list)
    flagged: int = 0                        # at 2 or 1 samples per bit: bytes the decoder marked (uncertain, or a low stop bit)
    doubts: list = field(default_factory=list)      # at those rates: what would be a problem but cannot be relied on

    @property
    def is_error(self):
        return bool(self.problems)

    @property
    def is_nack(self):
        return self.header is not None and self.role == "reply" and rdm.is_nack(self.header) and not self.doubts


@dataclass
class CaptureMeasure:
    packets: list
    idle: IdleLevels
    overall: Levels                         # the levels over all packets of the capture
    tolerance_us: float = 1.0
    samples_per_bit: int = 0                # of the decode (0: nothing was decoded)

    @property
    def reduced(self):
        """Read at 2 or 1 samples per bit: doubts instead of content errors (see the module text)."""
        return 0 < self.samples_per_bit < 4

    def of(self, index):
        return self.packets[index - 1]

    @property
    def errors(self):
        return [m for m in self.packets if m.is_error]


def two_levels(v):
    """(high, low) of a two-level signal: the medians of the samples above and below the middle
    of its swing. (None, None) for a flat one."""
    if v is None or len(v) < 8:
        return None, None
    lo, hi = np.percentile(v, [2, 98])
    if hi - lo <= 0:
        return None, None
    mid = (lo + hi) / 2
    up, down = v[v > mid], v[v <= mid]
    if len(up) == 0 or len(down) == 0:
        return None, None
    return float(np.median(up)), float(np.median(down))


def _levels(va, vb, lo, hi):
    out = Levels()
    a = None if va is None else va[lo:hi]
    b = None if vb is None else vb[lo:hi]
    out.a_high, out.a_low = two_levels(a)
    out.b_high, out.b_low = two_levels(b)
    if a is not None and b is not None and len(a) == len(b) and len(a):
        out.diff_mark, out.diff_space = two_levels(a - b)
        out.common = float(np.mean((a + b) / 2))
    return out


def _edges(x, mid):
    """Positions (fractions of a sample) where the codes fall through `mid`."""
    k = np.nonzero((x[:-1] > mid) & (x[1:] <= mid))[0]
    if len(k) == 0:
        return np.empty(0)
    hi, lo = x[k].astype(float), x[k + 1].astype(float)
    return k + (hi - mid) / (hi - lo)


def bit_rate(x, marks, spb, sample_rate, least=24):
    """The bit rate of a packet from its falling edges, or None when there are too few.

    x: the decoded codes with mark high; marks: the ByteMarks of the packet. Every falling edge
    inside a slot lies a whole number of bits after the slot's start edge; the bit time is the
    least-squares slope of those distances."""
    if spb < 4 or len(marks) < 4:
        return None
    lo, hi = max(marks[0].start - 2, 0), min(marks[-1].end + 2, len(x))
    part = x[lo:hi]
    top, bottom = np.percentile(part, [95, 5])
    if top - bottom < 8:
        return None
    edges = _edges(part, (top + bottom) / 2) + lo
    starts = np.array([m.start for m in marks], dtype=float)
    owner = np.searchsorted(starts, edges + 1.5) - 1          # the slot each edge belongs to
    num = den = 0.0
    count = 0
    first = {}                                                # slot -> its start edge
    for edge, slot in zip(edges, owner):
        if slot < 0:
            continue
        if slot not in first:
            if abs(edge - starts[slot]) <= 1.5:
                first[slot] = edge
            continue
        d = edge - first[slot]
        k = round(d / spb)
        if 1 <= k <= 9 and abs(d - k * spb) < 0.4 * spb:
            num += k * d
            den += k * k
            count += 1
    if count < least or num <= 0:
        return None
    return sample_rate * den / num


def _timing_problem(code, name, value, limit, tolerance):
    verdict = limit.judge(value, tolerance)
    if verdict in (None, "ok"):
        return None
    return Problem(code, f"{name} {units.micros(value)}", f"limit {limit.text}", verdict)


def _damaged_reply(packet, request):
    """The RdmHeader of `packet` read as a reply to `request` whose first two bytes arrived wrong,
    or None when it is not that."""
    data = packet.data
    if packet.kind is not PacketKind.OTHER or len(data) < 24 or request is None:
        return None
    header = rdm_header(b"\xCC\x01" + data[2:])
    if header is None or header.destination != request.source or header.source != request.destination \
            or header.transaction != request.transaction or header.command_class != request.command_class + 1:
        return None
    return header


def measure_capture(capture, decoded):
    """Measure every packet of `decoded` (a decoding.Decoded of `capture`)."""
    rate = decoded.sample_rate
    us = 1e6 / rate
    spb = decoded.samples_per_bit
    va, vb = (capture.volts(1) if capture.has_a else None), (capture.volts(2) if capture.has_b else None)
    n = capture.valid
    x = decoded.codes
    if x is not None and decoded.inverted:
        x = np.minimum(-x, 127)
    out = []
    last_request = None                     # (PacketMeasure, DecodedPacket) of the request still waiting for its reply
    for p in decoded.packets:
        packet = p.packet
        m = PacketMeasure(p.index, "other", "controller", break_us=packet.break_us, mab_us=packet.mab_us)
        header = packet.rdm
        if packet.kind is PacketKind.NO_BREAK:
            m.role, m.sender = "fragment", ""
        elif packet.kind is PacketKind.DMX:
            m.role = "dmx"
        elif header is not None and rdm.is_reply(header):
            m.role, m.sender, m.uid = "reply", header.source, header.source
        elif header is not None:
            m.role, m.uid = "request", header.source
        else:
            damaged = _damaged_reply(packet, last_request[1].packet.rdm if last_request else None)
            if damaged is not None:
                header = damaged
                m.role, m.sender, m.uid, m.wrong_start = "reply", damaged.source, damaged.source, bytes(packet.data[:2])
        m.header = header
        # levels and the finer timing
        if p.bytes:
            m.levels = _levels(va, vb, p.start, min(p.end + 1, n))
            if spb >= 4 and len(p.bytes) > 1:
                gaps = [b.start - (a.start + 11 * spb) for a, b in zip(p.bytes, p.bytes[1:])]
                m.interslot_us = max(0.0, max(gaps) * us)
            if x is not None:
                m.bit_rate = bit_rate(x, p.bytes, spb, rate)
        # the checks
        if header is not None and header.checksum_ok is False or m.wrong_start is not None:
            text = ""
            if m.wrong_start is not None:
                lo, hi = p.bytes[0].start, p.bytes[1].end + 1
                weak = _levels(va, vb, lo, hi)
                m.weak_diff = weak.diff_mark if weak.diff_mark is not None else weak.a_high if weak.a_high is not None else weak.b_high
                if m.weak_diff is not None:
                    text = f"{'A−B' if weak.diff_mark is not None else 'level'} {units.volts(m.weak_diff, signed=True)} there"
            m.problems.append(Problem("checksum", "checksum bad", text))
        if ByteFlag.FRAMING_ERROR in packet.flags:
            m.problems.append(Problem("framing", "framing error", ""))
        if m.role == "dmx" and len(packet.data) - 1 > limits.DMX_SLOTS:
            m.problems.append(Problem("slots", f"{len(packet.data) - 1} slots", f"DMX512 allows {limits.DMX_SLOTS}"))
        if m.role != "fragment":
            responder = m.role == "reply"
            for code, name, value, limit in (
                    ("break", "break", m.break_us, limits.RESPONDER_BREAK if responder else limits.CONTROLLER_BREAK),
                    ("mab", "MAB", m.mab_us, limits.RESPONDER_MAB if responder else limits.CONTROLLER_MAB)):
                problem = _timing_problem(code, name, value, limit, us)
                if problem:
                    m.problems.append(problem)
        # request and reply
        if m.role == "reply" and last_request is not None and p.bytes and last_request[1].bytes:
            request_m, request_p = last_request
            asked = request_p.packet.rdm
            if header.source == asked.destination and header.transaction == asked.transaction:
                m.request, request_m.reply = request_m.index, m.index
                m.response_delay_us = (p.start - (request_p.bytes[-1].end + 1)) * us
                verdict = limits.RESPONSE_DELAY.judge(m.response_delay_us, us)
                if verdict == "high":
                    m.problems.append(Problem("delay", "reply late", f"{units.micros(m.response_delay_us)}, max 2.0 ms", "high"))
                elif verdict == "low":
                    m.problems.append(Problem("delay", "reply early", f"{units.micros(m.response_delay_us)}, min 176 µs", "low"))
        if m.role != "fragment":
            if last_request is not None and last_request[0].reply is None:
                _no_reply(last_request, p.start, us, x)
            last_request = None
        if m.role == "request" and packet.complete and header.checksum_ok and p.bytes:
            last_request = (m, p)
        out.append(m)
    if last_request is not None and last_request[0].reply is None:
        _no_reply(last_request, n, us, x)
    _frame_timing(out, decoded.packets, us)
    if 0 < spb < 4:
        _doubts(out, decoded.packets, spb)
    return CaptureMeasure(out, _idle(va, vb, decoded.packets, n, rate), _overall(va, vb, decoded.packets, n), us, spb)


def _frame_timing(measures, packets, us):
    """Duration, break to break and refresh rate of every packet with a break (module text). A
    break that was already going on at the first sample has no known start: nothing is measured
    from it."""
    broken = [(m, p) for m, p in zip(measures, packets) if m.role != "fragment" and p.break_span is not None]
    for k, (m, p) in enumerate(broken):
        if p.packet.break_us is None:
            continue
        if p.packet.complete and p.bytes:
            m.duration_us = (p.end + 1 - p.break_span[0]) * us
        after = broken[k + 1:]
        if after:
            m.next_break = after[0][0].index
            m.break_to_break_us = (after[0][1].break_span[0] - p.break_span[0]) * us
            if m.role == "dmx":
                problem = _timing_problem("break_to_break", "break to break", m.break_to_break_us,
                                          limits.BREAK_TO_BREAK, us)
                if problem:
                    m.problems.append(problem)
        if m.role == "dmx":
            frame = next(((q, r) for q, r in after if q.role == "dmx"), None)
            if frame is not None:
                m.next_frame = frame[0].index
                m.refresh_hz = 1e6 / ((frame[1].break_span[0] - p.break_span[0]) * us)


def _doubts(measures, packets, spb):
    """The rule for 2 and 1 samples per bit (module text): move what cannot be relied on from
    `problems` to `doubts`, the count of marked bytes first."""
    for m, p in zip(measures, packets):
        m.flagged = sum(flag is not ByteFlag.OK for flag in p.packet.flags)
        content = [q for q in m.problems if not q.timing]
        if spb == 1 or m.flagged or content:
            marked = [Problem("flagged", f"{m.flagged} byte{'' if m.flagged == 1 else 's'} uncertain")] if m.flagged else []
            m.doubts, m.problems = marked + m.problems, []


def _no_reply(waiting, next_start, us, x):
    """Note on a request how much record was seen after it, and flag it when that covers the whole
    response window with a quiet bus. Requests that get no reply by design are left alone, and so
    is a window with a signal in it that was not decoded."""
    m, p = waiting
    header = p.packet.rdm
    if header.command_class not in (0x20, 0x30) or rdm.is_broadcast(header.destination):
        return
    end = p.bytes[-1].end + 1
    m.reply_window_us = (next_start - end) * us
    if m.reply_window_us < limits.NO_REPLY_WINDOW_US + us:
        return
    if x is not None:
        window = x[end + int(100 / us):end + int(limits.NO_REPLY_WINDOW_US / us)]
        if len(window) and int(window.max()) - int(window.min()) >= 16:
            return
    m.problems.append(Problem("no_reply", "no reply", f"window seen: {m.reply_window_us / 1000:.1f} ms"))


def _idle(va, vb, packets, n, rate):
    """The levels of the bus where no packet is, away from the packets by MARGIN_US."""
    busy = np.zeros(n, dtype=bool)
    margin = int(MARGIN_US * rate / 1e6)
    for p in packets:
        busy[max(0, p.start - margin):min(n, p.end + 1 + margin)] = True
    free = ~busy
    out = IdleLevels(samples=int(free.sum()))
    if out.samples < 50:
        return out
    if va is not None:
        out.a = float(np.median(va[:n][free]))
    if vb is not None:
        out.b = float(np.median(vb[:n][free]))
    if va is not None and vb is not None:
        out.diff = float(np.median((va[:n] - vb[:n])[free]))
        out.common = float(np.median(((va[:n] + vb[:n]) / 2)[free]))
    return out


def _overall(va, vb, packets, n):
    spans = [(p.start, min(p.end + 1, n)) for p in packets if p.bytes and p.packet.kind is not PacketKind.NO_BREAK]
    if not spans:
        return Levels()
    index = np.concatenate([np.arange(lo, hi) for lo, hi in spans])
    return _levels(None if va is None else va[index], None if vb is None else vb[index], 0, len(index))


def outer_levels(v):
    """(high, low) a trace dwells at on its outside: the medians of the samples in the top and the
    bottom tenth of its swing. (None, None) for a flat trace."""
    if v is None or len(v) < 8:
        return None, None
    lo, hi = np.percentile(v, [2, 98])
    if hi - lo <= 0:
        return None, None
    up, down = v[v >= hi - 0.1 * (hi - lo)], v[v <= lo + 0.1 * (hi - lo)]
    return float(np.median(up)), float(np.median(down))


def levels_of_trace(va, vb):
    """Levels straight from two traces in volts (the live screen trace, which is too coarse to
    decode): (Levels, IdleLevels). High and low are the outer levels the traces dwell at; the idle
    bus is taken to be the level between them where the traces rest longest, if there is one."""
    out = Levels()
    out.a_high, out.a_low = outer_levels(va)
    out.b_high, out.b_low = outer_levels(vb)
    if va is not None and vb is not None and len(va) == len(vb):
        out.diff_mark, out.diff_space = outer_levels(va - vb)
        out.common = float(np.mean((va + vb) / 2))
    idle = IdleLevels()

    def rest(v, high, low):
        if v is None or high is None or high - low <= 0:
            return None
        inner = v[(v > low + 0.25 * (high - low)) & (v < high - 0.25 * (high - low))]
        if len(inner) < max(8, len(v) // 20):
            return None
        return float(np.median(inner))

    idle.a, idle.b = rest(va, out.a_high, out.a_low), rest(vb, out.b_high, out.b_low)
    if idle.a is not None and idle.b is not None:
        idle.diff, idle.common = idle.a - idle.b, (idle.a + idle.b) / 2
    return out, idle
