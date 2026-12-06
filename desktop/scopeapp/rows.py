"""Decoded packets as the views show them: table rows, the detail of one packet, the boxes drawn
along the waveform. Text only - no Qt - so the mapping from decode to table can be tested.

    capture_rows(capture, decoded, measured)        one PacketRow per packet
    detail(capture, decoded, measured, index)       title, checksum, name / value fields, hex dump
    lane(decoded, measured)                         Lane: boxes per byte, per field, per packet

A capture read at 2 or 1 samples per bit carries doubts instead of content errors (measure): such
a row has the state PART and says `3 bytes uncertain` or `checksum unsure`, its marked bytes are
drawn as `doubt` boxes with a question mark, and nothing of it is red.
"""
from dataclasses import dataclass, field
from typing import Optional

from scopedecode import ByteFlag, PacketKind

from . import limits, rdm, units, window

OK, BAD, PART = "ok", "bad", "part"            # the state of a check: tick, cross, dash
DOUBT_WORDS = {"checksum": "checksum unsure", "framing": "stop bit unsure", "break": "break unsure", "mab": "MAB unsure",
               "delay": "delay unsure", "no_reply": "reply unsure", "break_to_break": "break to break unsure",
               "slots": "slot count unsure"}


@dataclass
class PacketRow:
    n: int
    time: str                   # `0.400 ms` from the start of the record
    state: str                  # OK, BAD or PART
    check: str                  # `ok`, `checksum bad`, `cut off`, `break 84 µs`
    kind: str                   # `RDM GET`, `RDM reply`, `DMX`, `other`, `fragment`
    family: str                 # rdm, dmx or other (the colour of the kind)
    route: str                  # `→ 7FF1:00000101`, `← 7FF1:00000101`, `controller`
    content: str                # `DEVICE_INFO (0060)`, `ACK, 19 bytes`, `start 00 · 60 slots seen`
    text: str                   # route and content in one line, as the packet table shows it
    measured: str               # `after 412 µs`, `limit 92 µs or more`
    is_error: bool = False
    is_nack: bool = False
    start: int = 0              # samples: where the packet lies in the record
    end: int = 0
    uid: Optional[str] = None   # the device the packet is to or from
    pid: Optional[int] = None
    flagged: int = 0            # bytes the decoder marked as uncertain (2 or 1 samples per bit)
    is_doubt: bool = False      # something in it cannot be relied on at this rate; never an error

    def matches(self, needle):
        """Does the row contain the filter text (case does not matter)?"""
        needle = needle.strip().lower()
        hay = " ".join((self.check, self.kind, self.route, self.content, self.measured,
                        "" if self.pid is None else f"{self.pid:04x}")).lower()
        return all(word in hay for word in needle.split())


@dataclass
class Detail:
    title: str                  # `Packet 1 · RDM GET`
    checksum: str               # `checksum 04D2`, `checksum bad`, or "" where there is none
    checksum_state: str
    fields: list                # (name, value)
    hex: list                   # (text, role): role is header, plain, bright, ok or bad


@dataclass
class Box:
    start: int                  # samples
    end: int
    text: str
    style: str                  # byte, mark, rdm, bad, ghost
    packet: int = 0             # index of the packet it belongs to


@dataclass
class Lane:
    bytes: list = field(default_factory=list)       # one box per byte, break and mark after break
    fields: list = field(default_factory=list)      # what the bytes mean
    packets: list = field(default_factory=list)     # one box per packet (the overview, and zoomed out)
    timing: list = field(default_factory=list)      # the gaps between packets that are measured
    slot: Optional[float] = None                    # seconds one byte box is wide; None: a DMX slot (44 µs)


def _time(decoded, sample):
    return units.millis(decoded.time_of(sample))


def _command(header):
    return rdm.REQUESTS.get(header.command_class) or rdm.REPLIES.get(header.command_class) or f"CC {header.command_class:02X}"


def _slots(packet):
    return max(0, len(packet.data) - 1)


def _first_bad_byte(packet):
    return next((k for k, f in enumerate(packet.flags) if f is ByteFlag.FRAMING_ERROR), None)


def _doubt_check(m):
    """The check column of a row that has doubts: the marked bytes first, else what is in doubt."""
    first = m.doubts[0]
    return first.text if first.code == "flagged" else DOUBT_WORDS.get(first.code, "unsure")


def _other(decoded):
    """scopeapp.protocols when the capture was read as another protocol than DMX / RDM, else None:
    that module makes the rows, the detail and the boxes of its packets."""
    if decoded.protocol == "dmx":
        return None
    from . import protocols
    return protocols


def packet_row(decoded, p, m):
    if _other(decoded):
        return _other(decoded).packet_row(decoded, p, m)
    packet, header = p.packet, m.header
    uid = pid = None
    if m.role == "request":
        kind, family = f"RDM {_command(header)}", "rdm"
        route = f"→ {header.destination}"
        content = rdm.pid_text(header.pid)
        short = rdm.pid_name(header.pid)
        uid, pid = header.destination, header.pid
    elif m.role == "reply":
        kind, family = "RDM reply", "rdm"
        route = f"← {header.source}"
        uid, pid = header.source, header.pid
        if m.wrong_start is not None:
            content = f"bytes 1-2: {m.wrong_start[0]:02X} {m.wrong_start[1]:02X}, not CC 01"
        elif rdm.is_nack(header):
            content = f"NACK, {rdm.nack_reason(header)}"
        else:
            content = f"{rdm.response_name(header)}, {header.parameter_length} bytes"
        short = content
    elif m.role == "dmx":
        kind, family, route = "DMX", "dmx", "controller"
        bad = None if m.doubts else _first_bad_byte(packet)
        if bad is not None:
            content = f"slot {bad}: stop bit low" if bad else "start code: stop bit low"
        else:
            content = f"start 00 · {_slots(packet)} slots" + ("" if packet.complete else " seen")
        short = content
    elif m.role == "fragment":
        kind, family, route = "fragment", "other", ""
        answered = rdm.branch_reply(packet.data)
        if answered is not None and not m.doubts:           # a discovery reply has no break by design
            content = f"discovery reply from {answered}"
            uid = answered
        else:
            content = f"{len(packet.data)} bytes with no break in front: {packet.data[:6].hex(' ').upper()}"
        short = content
    else:
        kind, family, route = "other", "other", "controller"
        content = f"start {packet.data[0]:02X} · {len(packet.data)} bytes"
        short = content
    if m.problems:
        state, check, measured = BAD, m.problems[0].text, m.problems[0].measured
    elif m.doubts:
        state, check = PART, _doubt_check(m)
        measured = f"at {window.per_bit(decoded.samples_per_bit)}: not counted"
    else:
        if m.role == "fragment":
            state, check = PART, "no break"
        elif not packet.complete:
            state, check = PART, "cut off"
        else:
            state, check = OK, "ok"
        if m.response_delay_us is not None:
            measured = f"after {units.micros(m.response_delay_us)}"
        elif m.break_us is not None:
            measured = f"break {units.micros(m.break_us)} · MAB {units.micros(m.mab_us)}"
        else:
            measured = ""
    return PacketRow(p.index, _time(decoded, p.start), state, check, kind, family, route, content,
                     f"{route} {short}".strip() if m.role in ("request", "reply") else short, measured,
                     is_error=m.is_error, is_nack=m.is_nack, start=p.start, end=p.end, uid=uid, pid=pid,
                     flagged=m.flagged, is_doubt=bool(m.doubts))


def capture_rows(decoded, measured):
    return [packet_row(decoded, p, m) for p, m in zip(decoded.packets, measured.packets)]


# ---- the detail of one packet ----

def _levels_text(levels):
    if levels.diff_mark is not None:
        return (f"A−B {units.volts(levels.diff_mark, signed=True)[:-2]} / {units.volts(levels.diff_space, signed=True)}"
                f" · CM {units.volts(levels.common)}")
    for name, high, low in (("A", levels.a_high, levels.a_low), ("B", levels.b_high, levels.b_low)):
        if high is not None:
            return f"{name} {high:.2f} / {low:.2f} V"
    return "–"


def _timing_text(m, tolerance, judged=True):
    if m.break_us is None and m.mab_us is None:
        return "no break in the record"
    parts = []
    if m.break_us is not None:
        parts.append(f"break {units.micros(m.break_us)}")
    if m.mab_us is not None:
        parts.append(f"MAB {units.micros(m.mab_us)}")
    bad = [p.text for p in m.problems if p.code in ("break", "mab")]
    unsure = [p.text for p in m.doubts if p.code in ("break", "mab")]
    parts.append("outside the limits" if bad else "not judged" if judged is False or unsure else "ok")
    return " · ".join(parts)


def _frame_fields(m):
    """Duration, break to break and refresh rate of a DMX frame, as detail fields."""
    out = []
    if m.duration_us is not None:
        out.append(("Duration", f"{units.micros(m.duration_us)}, break to the last stop bit"))
    elif m.break_us is None:
        out.append(("Duration", "not known: its break began before the record"))
    else:
        out.append(("Duration", "not known: the record ends inside the frame"))
    if m.break_to_break_us is not None:
        bad = [q for q in m.problems if q.code == "break_to_break"]
        unsure = [q for q in m.doubts if q.code == "break_to_break"]
        verdict = f"limit {limits.BREAK_TO_BREAK.text}" if bad else "not judged" if unsure else "ok"
        out.append(("Break to break", f"{units.micros(m.break_to_break_us)} to packet {m.next_break} · {verdict}"))
    elif m.break_us is not None:
        out.append(("Break to break", "no break after it in this capture"))
    if m.refresh_hz is not None:
        out.append(("Refresh rate", f"{units.hertz(m.refresh_hz)}: the next DMX frame is packet {m.next_frame}"))
    return out


def detail(decoded, measured, index):
    if _other(decoded):
        return _other(decoded).detail(decoded, measured, index)
    p, m = decoded.packets[index - 1], measured.packets[index - 1]
    row = packet_row(decoded, p, m)
    packet, header = p.packet, m.header
    fields = []
    checksum, state = "", OK
    if header is not None:
        fields.append(("Route", f"{header.source} → {header.destination}"))
        name = rdm.pid_text(header.pid)
        if m.role == "reply":
            answer = f"NACK: {rdm.nack_reason(header)}" if rdm.is_nack(header) else rdm.response_name(header)
            fields.append(("Command", f"{_command(header)} reply {name} · {answer}"))
            fields.append(("Transaction", f"{header.transaction:02X} · sub-device {header.sub_device} · "
                                          f"{header.parameter_length} bytes of data"))
        else:
            fields.append(("Command", f"{_command(header)} {name}"))
            fields.append(("Transaction", f"{header.transaction:02X} · port {header.port_or_response} · "
                                          f"sub-device {header.sub_device}"))
        length = header.message_length
        if m.wrong_start is not None:
            checksum, state = "checksum bad", BAD
        elif header.checksum_ok is None:
            checksum, state = "checksum not in the record", PART
        elif header.checksum_ok:
            checksum = f"checksum {packet.data[length]:02X}{packet.data[length + 1]:02X}"
        else:
            checksum, state = "checksum bad", BAD
        if m.doubts and state == BAD:
            checksum, state = "checksum unsure", PART
    elif m.role == "dmx":
        fields.append(("Start code", "00"))
        many = _slots(packet) > limits.DMX_SLOTS
        fields.append(("Slots", f"{_slots(packet)}" + ("" if packet.complete else " seen, the record ends inside the frame")
                       + (f": more than the {limits.DMX_SLOTS} DMX512 allows" if many else "")))
        fields.append(("Values", " ".join(str(v) for v in packet.data[1:17]) + (" …" if _slots(packet) > 16 else "")))
    else:
        fields.append(("Bytes", f"{len(packet.data)}" + ("" if packet.complete else ", the record ends inside")))
    fields.append(("Timing", _timing_text(m, measured.tolerance_us, measured.samples_per_bit != 1)))
    if m.role == "dmx":
        fields += _frame_fields(m)
    fields.append(("Levels", _levels_text(m.levels)))
    if measured.reduced:                    # what the low-rate decoder made of it (the rate stands above the table)
        if m.flagged:
            reading = f"{m.flagged} of {len(packet.data)} bytes uncertain"
        elif m.doubts:
            reading = ", ".join(DOUBT_WORDS.get(q.code, q.code) for q in m.doubts)
        else:
            reading = "no byte flagged"
        fields.append(("Reading", reading))
    if m.role == "request":
        if m.reply is not None:
            reply = measured.packets[m.reply - 1]
            verdict = "ok" if not [q for q in reply.problems if q.code == "delay"] else "outside the limits"
            fields.append(("Reply", f"packet {m.reply} after {units.micros(reply.response_delay_us)} · {verdict}"))
        elif [q for q in m.problems if q.code == "no_reply"]:
            fields.append(("Reply", f"none in {m.reply_window_us / 1000:.1f} ms"))
        elif m.reply_window_us is not None:
            fields.append(("Reply", f"not in this capture ({m.reply_window_us / 1000:.2f} ms seen)"))
    elif m.role == "reply" and m.request is not None:
        verdict = "ok" if not [q for q in m.problems if q.code == "delay"] else "outside the limits"
        fields.append(("Request", f"packet {m.request}, answered after {units.micros(m.response_delay_us)} · {verdict}"))
    return Detail(f"Packet {index} · {row.kind}", checksum, state, fields, _hex(packet, header, m))


def _hex(packet, header, m, limit=42):
    """The bytes with the parts of the message marked: (text, role) pieces."""
    data = packet.data
    roles = ["plain"] * len(data)
    wrong = "doubt" if m.doubts else "bad"          # at 2 or 1 samples per bit nothing is called bad
    if header is not None:
        for k in range(min(3, len(data))):
            roles[k] = wrong if m.wrong_start is not None and k < 2 else "header"
        for k in list(range(9, 15)) + list(range(20, 23)):
            if k < len(data):
                roles[k] = "bright"
        length = header.message_length
        if header.checksum_ok is not None:
            for k in (length, length + 1):
                if k < len(data):
                    roles[k] = "ok" if header.checksum_ok and m.wrong_start is None else wrong
    elif data and packet.kind is not PacketKind.NO_BREAK:
        roles[0] = "header"
    for k, flag in enumerate(packet.flags):
        if flag is ByteFlag.FRAMING_ERROR:
            roles[k] = wrong
        elif flag is ByteFlag.UNCERTAIN:
            roles[k] = "doubt"
    out = []
    for k in range(min(len(data), limit)):
        text = f"{data[k]:02X}" + ("?" if roles[k] == "doubt" and packet.flags[k] is not ByteFlag.OK else "")
        if out and out[-1][1] == roles[k]:
            out[-1] = (out[-1][0] + " " + text, roles[k])
        else:
            out.append((text, roles[k]))
    if len(data) > limit:
        out.append((f"… {len(data) - limit} more", "plain"))
    return out


# ---- boxes along the waveform ----

def _packet_label(row, p, m, long=False):
    packet = p.packet
    marked = f" · {m.flagged} uncertain" if m.flagged else ""
    if m.role == "request":
        return row.kind + marked
    if m.role == "reply":
        if m.problems:
            return f"RDM reply · {m.problems[0].text.replace('reply ', '')}"
        return f"RDM reply · {'NACK' if m.is_nack else rdm.response_name(m.header)}{marked}"
    if m.role == "dmx":
        text = f"DMX · {_slots(packet)} slots"
        if long and not packet.complete:
            text += ", runs past the end"
        return text + marked
    return row.kind + marked


def lane(decoded, measured):
    """The boxes for one decoded capture."""
    if _other(decoded):
        return _other(decoded).lane(decoded, measured)
    out = Lane()
    for p, m in zip(decoded.packets, measured.packets):
        packet, header = p.packet, m.header
        row = packet_row(decoded, p, m)
        rdm_like = m.role in ("request", "reply")
        style = "bad" if m.problems else "rdm" if rdm_like else "mark"
        out.packets.append(Box(p.start, p.end + 1, _packet_label(row, p, m, long=True), style, p.index))
        if not p.bytes:
            continue
        if p.break_span is not None:
            bad = [q for q in m.problems if q.code in ("break", "mab")]
            out.bytes.append(Box(p.break_span[0], p.break_span[1], "Break", "bad" if bad else "mark", p.index))
            out.bytes.append(Box(p.break_span[1], p.bytes[0].start, "MAB", "bad" if bad else "mark", p.index))
            out.fields.append(Box(p.break_span[0], p.bytes[0].start,
                                  f"Break {units.micros(packet.break_us)} · MAB {units.micros(packet.mab_us)}",
                                  "bad" if bad else "mark", p.index))
        doubt = bool(m.doubts)
        for k, b in enumerate(p.bytes):
            if measured.reduced and b.flag is not ByteFlag.OK:      # a byte the low-rate decoder marked
                out.bytes.append(Box(b.start, b.end + 1, f"{b.value:02X}?", "doubt", p.index))
                continue
            wrong = b.flag is ByteFlag.FRAMING_ERROR or (m.wrong_start is not None and k < 2)
            out.bytes.append(Box(b.start, b.end + 1, f"{b.value:02X}", "doubt" if wrong and doubt else "bad" if wrong
                                 else "byte", p.index))

        def span(first, last, text, style="rdm"):
            if first < len(p.bytes):
                out.fields.append(Box(p.bytes[first].start, p.bytes[min(last, len(p.bytes) - 1)].end + 1, text, style, p.index))

        if header is not None:
            data = packet.data
            if m.wrong_start is not None:
                span(0, 1, "not CC 01", "doubt" if doubt else "bad")
            else:
                span(0, 0, f"Start {data[0]:02X}")
                span(1, 1, f"Sub {data[1]:02X}")
            span(2, 2, f"Length {data[2]}" if len(data) > 2 else "Len")
            span(3, 8, f"To {header.destination}")
            span(9, 14, f"From {header.source}")
            span(15, 15, f"TN {header.transaction:02X}")
            span(16, 16, rdm.response_name(header) if m.role == "reply" else f"Port {header.port_or_response}")
            span(17, 17, f"Msgs {header.message_count}")
            span(18, 19, f"Sub-device {header.sub_device}")
            span(20, 20, _command(header) + (" reply" if m.role == "reply" else ""))
            span(21, 22, rdm.pid_name(header.pid))
            span(23, 23, f"PDL {header.parameter_length}")
            if header.parameter_length:
                span(24, 23 + header.parameter_length, f"Data, {header.parameter_length} bytes")
            length = header.message_length
            if header.checksum_ok is not None:
                good = header.checksum_ok and m.wrong_start is None
                span(length, length + 1, "Checksum ok" if good else "Checksum unsure" if doubt else "Checksum bad",
                     "rdm" if good else "doubt" if doubt else "bad")
        elif m.role == "dmx":
            span(0, 0, "Start 00", "mark")
            bad = None if doubt else _first_bad_byte(packet)
            if bad:
                if bad > 1:
                    span(1, bad - 1, f"Slots 1–{bad - 1}", "mark")
                span(bad, bad, f"Slot {bad}: stop bit low", "bad")
                if bad + 1 < len(p.bytes):
                    span(bad + 1, len(p.bytes) - 1, f"Slots {bad + 1}–{_slots(packet)}", "mark")
            elif len(p.bytes) > 1:
                span(1, len(p.bytes) - 1, f"Slots 1–{_slots(packet)}", "mark")
        else:
            span(0, len(p.bytes) - 1, row.content, "mark")
        if m.role == "reply" and m.request is not None:
            request = decoded.packets[m.request - 1]
            verdict = limits.RESPONSE_DELAY.judge(m.response_delay_us, measured.tolerance_us)
            text = f"Response delay {units.micros(m.response_delay_us)} · " + (
                "in limits" if verdict == "ok" else "limit 2.0 ms" if verdict == "high" else "limit 176 µs")
            out.timing.append(Box(request.end + 1, p.start, text, "ghost" if verdict == "ok" else "bad", p.index))
    return out


def summary_line(decoded, measured):
    """One line for the compact window: the packet of the capture that says most.
    Returns (state, kind, family, text) or None when there is no packet."""
    rows = capture_rows(decoded, measured)
    if not rows:
        return None
    pick = next((r for r in rows if r.is_error), None) or next((r for r in reversed(rows) if r.kind == "RDM reply"), None) \
        or next((r for r in rows if r.family == "rdm"), rows[0])
    m = measured.packets[pick.n - 1]
    text = pick.text
    if m.role == "reply" and m.header is not None and not m.problems and m.wrong_start is None:
        text = f"{pick.route} {rdm.response_name(m.header)} {rdm.pid_name(m.header.pid)}"
    if m.problems:
        text += f" · {pick.measured}" if pick.measured else ""
    elif m.response_delay_us is not None:
        text += f" · after {units.micros(m.response_delay_us)}"
    return pick.state, pick.kind, pick.family, text, pick.check
