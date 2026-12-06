"""Modbus RTU frames from one wire, or from A - B of an RS-485 pair.

Every byte is a UART character (uart.events): a start bit, 8 data bits LSB first, a parity bit -
even, as the standard has it, or odd - or a second stop bit, and a stop bit. fmt="auto" reads the
record as 8E1, 8O1 and 8N1 and keeps the reading with the most frames whose CRC is right, then the
fewest bytes with an error, 8E1 first; when every byte of a frame has a bit of idle line behind it
the 8N1 reading is called 8N2.

    decode_modbus(samples, sample_rate, baud=None, fmt="auto", inverted=False, differential=False)

baud=None measures the bit time from the record; half and a third of it are tried as well (the
harmonic check of uart), and here the CRC judges first: the reading with the most frames whose CRC
is right is kept. A packet is a frame:

  - a silence of 3.5 characters or more ends a frame (t3.5; a character is the bits of the format,
    11 for 8E1); above 19200 bit/s it is a fixed 1.75 ms, as the standard says. So does a pause of
    1.5 characters or more (t1.5; 0.75 ms above 19200 bit/s) behind bytes whose CRC is right: a
    reply sent sooner than the standard allows, which many devices do. Its details say so
    ("Silence"). A pause of more than t1.5 inside a frame whose CRC is not right there breaks the
    standard too: the details say so ("Gaps"); neither is called an error.
  - a frame is the address (0: broadcast, 1-247), the function code, its data, and a CRC-16
    (polynomial 0xA001, starting at 0xFFFF) low byte first. A wrong CRC is the error `CRC bad`,
    a frame of fewer than 4 bytes `too short`.
  - request or reply: by its length for the function, and by what came before it - a frame that
    fits as the answer to the request just before it (the same address, the same function, or
    the function with bit 7 set: an exception) is that answer. The requests and replies of
    functions 5, 6, 8 and 22 look alike: the order decides. A request names its reply in the
    details with the time between them, a reply its request.
  - an exception (the function code with 0x80 added, then an exception code) is an answer, not an
    error: the packet's `refused` is set, as for an RDM NACK.
  - the bytes in front of the first silence of the record belong to a frame that began before it
    (unless their CRC is right), and a frame whose CRC is not right and that the record ends in
    (less than 3.5 characters after its last byte) may go on past it: both come as packets that are
    not complete, and nothing in them is checked.

A packet's `data` is the frame as sent, CRC included. The names of functions and exception codes
are those of the Modbus Application Protocol specification.
"""
from . import uart
from .protocol import Span, count, hex_bytes, packet

FORMATS = ("8E1", "8O1", "8N2", "8N1")          # what fmt takes besides "auto"
AUTO = ("8E1", "8O1", "8N1")                    # what "auto" tries, in this order
FAST = 19_200                                   # above this bit rate the silences are fixed times
T35_FAST, T15_FAST = 1.75e-3, 0.75e-3
BROADCAST = 0

FUNCTIONS = {1: "Read Coils", 2: "Read Discrete Inputs", 3: "Read Holding Registers", 4: "Read Input Registers",
             5: "Write Single Coil", 6: "Write Single Register", 7: "Read Exception Status", 8: "Diagnostics",
             11: "Get Comm Event Counter", 12: "Get Comm Event Log", 15: "Write Multiple Coils",
             16: "Write Multiple Registers", 17: "Report Server ID", 20: "Read File Record", 21: "Write File Record",
             22: "Mask Write Register", 23: "Read/Write Multiple Registers", 24: "Read FIFO Queue",
             43: "Encapsulated Interface Transport"}
EXCEPTIONS = {1: "Illegal Function", 2: "Illegal Data Address", 3: "Illegal Data Value", 4: "Server Device Failure",
              5: "Acknowledge", 6: "Server Device Busy", 8: "Memory Parity Error", 10: "Gateway Path Unavailable",
              11: "Gateway Target Device Failed to Respond"}
_UNITS = {1: "coil", 2: "input", 3: "register", 4: "register", 15: "coil", 16: "register"}
_FLAGS = uart._FLAGS


def crc16(data):
    """The Modbus CRC-16 of some bytes; over a whole frame (its CRC included) it is 0."""
    crc = 0xFFFF
    for value in bytes(data):
        crc ^= value
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def silences(bit_rate, char_bits=11):
    """(t3.5, t1.5) in seconds at a bit rate: 3.5 and 1.5 characters, or 1.75 and 0.75 ms above
    19200 bit/s (a measured rate up to 10 % over 19200 still counts as 19200)."""
    if bit_rate > FAST * 1.1:
        return T35_FAST, T15_FAST
    return 3.5 * char_bits / bit_rate, 1.5 * char_bits / bit_rate


def _shapes(function, body):
    """(can be a request, can be a reply) of a frame by the length of its data (`body`: what lies
    between the function code and the CRC)."""
    n = len(body)
    counted = n >= 1 and body[0] == n - 1           # a byte count, then that many bytes
    if function in (1, 2, 3, 4):
        return n == 4, counted
    if function in (5, 6):
        return n == 4, n == 4
    if function == 7:
        return n == 0, n == 1
    if function == 8:
        return n >= 2, n >= 2
    if function == 11:
        return n == 0, n == 4
    if function in (12, 17):
        return n == 0, counted
    if function in (15, 16):
        return n >= 5 and body[4] == n - 5, n == 4
    if function in (20, 21):
        return counted, counted
    if function == 22:
        return n == 6, n == 6
    if function == 23:
        return n >= 9 and body[8] == n - 9, counted
    if function == 24:
        return n == 2, n >= 4 and (body[0] << 8 | body[1]) == n - 2
    if function == 43:
        return n >= 1, n >= 1
    return False, False


def _duration(seconds):
    return f"{seconds * 1e3:.2f} ms" if seconds >= 1e-3 else f"{seconds * 1e6:.0f} µs"


def function_text(function):
    """`Read Holding Registers (03)`, `function 41`."""
    name = FUNCTIONS.get(function & 0x7F)
    return f"{name} ({function & 0x7F:02X})" if name else f"function {function:02X}"


def _reg(address):
    return f"{address} ({address:04X})"


def _content(function, body, role):
    """(text, [(first, last, name)]) for the data of a frame; byte numbers count from the address."""
    word = [body[k] << 8 | body[k + 1] for k in range(0, len(body) - 1, 2)]
    unit = _UNITS.get(function, "")
    if role == "exception":
        code = body[0]
        return f"exception {code:02X}: {EXCEPTIONS.get(code, 'not a code the standard names')}", \
            [(2, 2, f"Exception {code:02X}")]
    if function in (1, 2, 3, 4) and role == "request":
        return f"{count(word[1], unit)} from {_reg(word[0])}", [(2, 3, f"Start {word[0]}"), (4, 5, f"Quantity {word[1]}")]
    if function in (1, 2, 3, 4, 12, 17, 23) and role == "reply":
        data = body[1:]
        return f"{count(len(data), 'byte')}: {hex_bytes(data)}", \
            [(2, 2, f"Byte count {body[0]}")] + ([(3, 2 + len(data), f"Data, {count(len(data), 'byte')}")] if data else [])
    if function == 5:
        value = {0xFF00: "ON", 0x0000: "OFF"}.get(word[1], f"{word[1]:04X} (neither ON nor OFF)")
        return f"{_reg(word[0])} = {value}" + (", done" if role == "reply" else ""), \
            [(2, 3, f"Coil {word[0]}"), (4, 5, f"Value {value.split()[0]}")]
    if function == 6:
        return f"{_reg(word[0])} = {_reg(word[1])}" + (", done" if role == "reply" else ""), \
            [(2, 3, f"Register {word[0]}"), (4, 5, f"Value {word[1]}")]
    if function in (15, 16) and role == "request":
        data = body[5:]
        return f"{count(word[1], unit)} from {_reg(word[0])}: {hex_bytes(data)}", \
            [(2, 3, f"Start {word[0]}"), (4, 5, f"Quantity {word[1]}"), (6, 6, f"Byte count {body[4]}"),
             (7, 6 + len(data), f"Data, {count(len(data), 'byte')}")]
    if function in (15, 16) and role == "reply":
        return f"{count(word[1], unit)} from {_reg(word[0])}, done", [(2, 3, f"Start {word[0]}"), (4, 5, f"Quantity {word[1]}")]
    if function == 8 and len(word) >= 1:
        return f"sub-function {word[0]:04X}" + (f" · {hex_bytes(body[2:])}" if len(body) > 2 else ""), \
            [(2, 3, f"Sub-function {word[0]:04X}")] + ([(4, 1 + len(body), "Data")] if len(body) > 2 else [])
    if function == 7 and role == "reply":
        return f"status {body[0]:02X}", [(2, 2, f"Status {body[0]:02X}")]
    if not body:
        return "", []
    return f"{count(len(body), 'byte')}: {hex_bytes(body)}", [(2, 1 + len(body), f"Data, {count(len(body), 'byte')}")]


class _Frame:
    """One frame of a reading: its byte events and what was worked out about it."""

    def __init__(self, own, gap_before):
        self.own = own                  # the byte events
        self.gap_before = gap_before    # samples of silence in front of it (None: the record starts in it)
        self.data = bytes(e.value for e in own)
        self.crc_ok = len(self.data) >= 4 and crc16(self.data) == 0
        self.cut = False                # the record ends inside it, or starts inside it
        self.short = False              # the silence in front of it is under t3.5 (its CRC ended the frame before)
        self.role = "frame"             # request, reply, exception, frame
        self.notes = []                 # (name, value) for the details


def _frames(found, cut_at, n, spb, t35, t15):
    """The byte events grouped into frames (module text): a silence of t35 samples or more, or a
    break, lies between two frames, and so does one of t15 or more behind bytes whose CRC is right.
    Each silence may be half a bit short, for the measurement."""
    out, own, last_end = [], [], -1
    gap_before = None
    slack = spb / 2
    for e in found:
        if e.kind not in "BX":
            if own:
                out.append(_Frame(own, gap_before))
                own = []
            last_end, gap_before = e.end, 0         # nothing after a break is the silence in front of a frame
            continue
        gap = e.start - (last_end + 1)
        if own and (gap >= t35 - slack or (gap >= t15 - slack and len(own) >= 4
                                           and crc16(bytes(x.value for x in own)) == 0)):
            out.append(_Frame(own, gap_before))
            own = []
        if not own:
            gap_before = gap if (gap >= t35 - slack or out) else None
        own.append(e)
        last_end = e.end
    if own:
        out.append(_Frame(own, gap_before))
    for f in out[1:]:
        f.short = f.gap_before is not None and f.gap_before < t35 - slack
    if out and out[0].gap_before is None and not out[0].crc_ok:
        out[0].cut = True
    if out and not out[-1].crc_ok:
        end = out[-1].own[-1].end + 1
        if n - end < t35 - slack or (cut_at is not None and cut_at - end < t35 - slack):
            out[-1].cut = True
    return out


def _roles(frames, sample_rate):
    """Request, reply or exception for every whole frame, and the pairs (module text)."""
    pending = None                                  # (packet number, frame) of a request not yet answered
    for k, f in enumerate(frames, start=1):
        if f.cut or len(f.data) < 4:
            if f.cut and pending is not None and len(f.data) >= 2 and f.data[0] == pending[1].data[0] \
                    and f.data[1] & 0x7F == pending[1].data[1] and f.gap_before is not None:
                pending[1].notes.append(("Reply", f"packet {k}, the record ends inside it"))
                pending = None
            continue
        address, function, body = f.data[0], f.data[1], f.data[2:-2]
        as_request, as_reply = _shapes(function & 0x7F, body)
        answers = pending is not None and pending[1].data[0] == address and pending[1].data[1] == function & 0x7F
        if function & 0x80 and len(body) == 1:
            f.role = "exception"
        elif answers and as_reply:
            f.role = "reply"
        elif as_request and not function & 0x80:
            f.role = "request"
        elif as_reply and not function & 0x80:
            f.role = "reply"
        if f.role in ("reply", "exception") and answers:
            number, request = pending
            after = (f.own[0].start - (request.own[-1].end + 1)) / sample_rate
            request.notes.append(("Reply", f"packet {k}, {_duration(after)} after the request"
                                  + (": an exception" if f.role == "exception" else "")))
            f.notes.append(("Request", f"packet {number}, answered after {_duration(after)}"))
            pending = None
        elif f.role == "request":
            if pending is not None:
                pending[1].notes.append(("Reply", f"none before the next request (packet {k})"))
            if address == BROADCAST:
                f.notes.append(("Reply", "none expected: a broadcast"))
                pending = None
            else:
                pending = (k, f)
    if pending is not None:
        pending[1].notes.append(("Reply", "not in this capture"))


def _reading(line, fmt, sample_rate, spb):
    """(frames, char bits, t1.5 in samples) of the record read as `fmt` at `spb` samples per bit."""
    data_bits, parity, stop_bits = uart.parse_format(fmt)
    char = 1 + data_bits + (parity != "N") + stop_bits
    found, cut_at = line.events(data_bits, parity, stop_bits, spb=spb)
    t35, t15 = silences(sample_rate / spb, char)
    frames = _frames(found, cut_at, len(line.x), spb, t35 * sample_rate, t15 * sample_rate)
    return frames, char, t15 * sample_rate


def _score(frames):
    bad = sum(e.kind == "X" for f in frames for e in f.own)
    return sum(f.crc_ok for f in frames), -bad


def _stop_bits(frames, spb):
    """8N2 when every byte of a frame is followed by a bit of idle line or more (and there is one)."""
    gaps = [b.start - (a.end + 1) for f in frames for a, b in zip(f.own, f.own[1:])]
    return "8N2" if gaps and min(gaps) >= 0.8 * spb else "8N1"


def _packet(f, fmt_text, spb, char, t15, sample_rate, others=()):
    own, data = f.own, f.data
    flags = [_FLAGS[e.flags] for e in own]
    errors = [text for flag, text in (("F", "framing error"), ("P", "parity error")) if any(e.flags == flag for e in own)]
    fields, details = [], []
    rate = sample_rate / spb

    def span(first, last, text, bad=False):
        last = min(last, len(own) - 1)
        if first <= last:
            fields.append(Span(own[first].start, own[last].end + 1, text, bad))

    if others:
        details.append(("Bit rate", uart.unsure_text(others, sample_rate)))
    if f.cut:
        if f.gap_before is None:
            summary = f"the record starts inside a frame: {count(len(data), 'byte')}: {hex_bytes(data)}"
        else:
            head = f"address {data[0]} · {function_text(data[1])}" if len(data) >= 2 else f"address {data[0]}"
            summary = f"{head} · the record ends inside the frame ({count(len(data), 'byte')} seen)"
        span(0, len(own) - 1, summary)
        details.append(("Format", f"{fmt_text} at {rate:,.0f} baud"))
        return packet("Modbus", "Modbus", summary, own[0].start, data, flags, [(e.start, e.end) for e in own],
                      errors, fields, details, complete=False, bit_rate=rate)
    if len(data) < 4:
        summary = f"{count(len(data), 'byte')}: {hex_bytes(data)} · too short for a frame"
        span(0, len(own) - 1, summary, True)
        details.append(("Format", f"{fmt_text} at {rate:,.0f} baud"))
        return packet("Modbus", "Modbus", summary, own[0].start, data, flags, [(e.start, e.end) for e in own],
                      ["too short"] + errors, fields, details, bit_rate=rate)
    address, function, body = data[0], data[1], data[2:-2]
    role = f.role
    if role == "request":
        who = "to all (broadcast)" if address == BROADCAST else f"to {address}"
    elif role in ("reply", "exception"):
        who = f"from {address}"
    else:
        who = f"address {address}"
    text, parts = _content(function & 0x7F, body, role) if role != "frame" else _content(-1, body, role)
    if role == "frame" and function & 0x7F in FUNCTIONS:
        text += " (fits neither a request nor a reply)"
    summary = " · ".join([who, function_text(function)] + ([text] if text else []))
    if not f.crc_ok:
        errors.insert(0, "CRC bad")
        summary += " · CRC bad"
    span(0, 0, "Broadcast" if address == BROADCAST else f"Address {address}")
    span(1, 1, FUNCTIONS.get(function & 0x7F, f"Function {function:02X}"))
    for first, last, name in parts:
        span(first, last, name)
    span(len(data) - 2, len(data) - 1, "CRC ok" if f.crc_ok else "CRC bad", not f.crc_ok)
    received = data[-2] | data[-1] << 8
    details.append(("Address", "0: broadcast" if address == BROADCAST else str(address)))
    details.append(("Function", f"{function:02X}: " + (f"exception to {function_text(function)}" if role == "exception"
                                                       else FUNCTIONS.get(function & 0x7F, "not a function the standard names"))))
    if role == "exception":
        details.append(("Exception", f"{body[0]:02X}: {EXCEPTIONS.get(body[0], 'not a code the standard names')}"))
    details.append(("CRC", f"{received:04X}, " + ("right" if f.crc_ok else f"computed {crc16(data[:-2]):04X}")))
    if f.short:
        before = f"{_duration(f.gap_before / sample_rate)}" if rate > FAST * 1.1 else \
            f"{f.gap_before / (char * spb):.1f} characters"
        least = "1.75 ms" if rate > FAST * 1.1 else "3.5"
        details.append(("Silence", f"{before} in front of it: less than the {least} the standard asks for between frames"))
    inner = [b.start - (a.end + 1) for a, b in zip(own, own[1:])]
    if inner and max(inner) > t15:
        widest = max(inner)
        if rate > FAST * 1.1:
            details.append(("Gaps", f"{_duration(widest / sample_rate)} inside the frame: more than the 0.75 ms the standard allows"))
        else:
            details.append(("Gaps", f"{widest / (char * spb):.1f} characters inside the frame: more than the 1.5 the "
                                    "standard allows"))
    details += f.notes
    details.append(("Format", f"{fmt_text} at {rate:,.0f} baud"))
    title = {"request": "Modbus request", "reply": "Modbus reply", "exception": "Modbus exception"}.get(role, "Modbus")
    return packet("Modbus", title, summary, own[0].start, data, flags, [(e.start, e.end) for e in own], errors,
                  fields, details, bit_rate=rate, refused=role == "exception",
                  other_rates=tuple(sample_rate / s for s in others))


def decode_modbus(samples, sample_rate, baud=None, fmt="auto", inverted=False, differential=False):
    """The Modbus RTU frames of a record (module text). Raises BadSamples, NoLevels, NoBitRate (no
    baud given and too few edges), UnsupportedRate (fewer than 2.5 samples per bit), or ValueError
    for a format that is not one of FORMATS or "auto"."""
    if fmt != "auto" and fmt not in FORMATS:
        raise ValueError(f"Modbus RTU format {fmt!r}: auto or one of {', '.join(FORMATS)}")
    line = uart.Line(samples, sample_rate, baud, inverted, differential)
    tries = AUTO if fmt == "auto" else (fmt,)
    readings = []                                   # (score, spb, format, (frames, char, t15))
    for spb in line.bit_times():
        fit = line.fit(spb) if len(line.bit_times()) > 1 else 1.0
        for f in tries:
            reading = _reading(line, f, sample_rate, spb)
            readings.append(((_score(reading[0]), round(fit, 2), spb, -tries.index(f)), spb, f, reading))
    score, spb, chosen, (frames, char, t15) = max(readings, key=lambda r: r[0])
    others = tuple(sorted({r[1] for r in readings if r[1] != spb and r[0][0][0] and r[0][0] == score[0]}, reverse=True))
    if fmt == "auto":
        found_by_crc = any(f.crc_ok for f in frames)
        if chosen == "8N1":
            chosen = _stop_bits(frames, spb)
        fmt_text = chosen + (" (found by its CRC)" if found_by_crc else " (assumed: no frame has a right CRC)")
    else:
        fmt_text = fmt
    if inverted:
        fmt_text += " inverted"
    _roles(frames, sample_rate)
    return [_packet(f, fmt_text, spb, char, t15, sample_rate, others) for f in frames]
