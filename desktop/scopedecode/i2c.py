"""I2C transfers from the clock and the data wire.

The rules are those of fw/proto.c (i2c_feed): while SCL is high a falling SDA is a START (a
repeated one inside a transfer) and a rising SDA a STOP; every rising SCL edge takes one bit, most
significant first; the ninth of a byte is the acknowledge - SDA low: ACK, high: NACK.

    decode_i2c(scl, sda, sample_rate)

A packet is a START (or repeated START) with the bytes up to the STOP or the next START: the
address byte first, then the data. A byte that was not acknowledged carries ByteFlag.NACK. That is
an error (`NACK`) for the address and for a byte that was written; the NACK behind the last byte of
a read is how a controller ends it, and is not one. A transfer the record ends in is not complete.

A first byte 11110xx0 starts a 10-bit address: xx are its top two bits and the next byte is the
rest, so both bytes are the address. A read from a 10-bit address sends only 11110xx1, after a
repeated START behind the write of the full address: it is named by the last 10-bit address
written with the same top bits (`2xx` when that is not in the record).
"""
import numpy as np

from . import logic
from .core import BadSamples
from .decoders import Event
from .packets import ByteFlag
from .protocol import Span, count, hex_bytes, packet


def events(scl, sda):
    """Events from the levels of both wires: "K" a START (value 1: a repeated one), "B" a byte that
    was acknowledged, "X" one that was not (flags "N") or one a STOP cut short (flags "p"), "M" a
    STOP. A byte lies from its first rising clock edge to the end of its acknowledge clock."""
    scl, sda = np.asarray(scl).astype(np.int8), np.asarray(sda).astype(np.int8)
    n = len(scl)
    index = np.flatnonzero((np.diff(scl) != 0) | (np.diff(sda) != 0)) + 1
    if n and (scl[0] != 1 or sda[0] != 1):
        index = np.concatenate(([0], index))                    # the bus is taken to have rested before the record
    clock_falls = np.flatnonzero(np.diff(scl) < 0) + 1
    out = []
    was_scl, was_sda, in_frame, bits, byte, first = 1, 1, False, 0, 0, 0
    for i in index.tolist():
        c, d = int(scl[i]), int(sda[i])
        if c and was_scl:                                       # SCL high: an SDA edge is START or STOP
            if was_sda and not d:
                out.append(Event("K", int(in_frame), i, i, ""))
                in_frame, bits, byte = True, 0, 0
            elif not was_sda and d and in_frame:
                if bits > 1:                                    # one rising clock edge always comes before a STOP
                    out.append(Event("X", byte, first, i - 1, "p"))
                out.append(Event("M", 0, i, i, ""))
                in_frame = False
        elif c and not was_scl and in_frame:                    # SCL rising: take SDA
            if bits == 0:
                first = i
            if bits < 8:
                byte = (byte << 1 | d) & 0xFF
                bits += 1
            else:
                k = int(np.searchsorted(clock_falls, i))
                end = int(clock_falls[k]) - 1 if k < len(clock_falls) else n - 1
                out.append(Event("X" if d else "B", byte, first, end, "N" if d else ""))
                bits, byte = 0, 0
        was_scl, was_sda = c, d
    return out


_FLAGS = {"": ByteFlag.OK, "N": ByteFlag.NACK, "p": ByteFlag.PARTIAL}
TEN_BIT = 0xF0                  # 11110xx_ in the first byte: a 10-bit address


def _address(data, last10):
    """(what the address is called, how many bytes it takes, the 10-bit address written or None)."""
    first = data[0]
    if first & 0xF8 != TEN_BIT:
        return f"{first >> 1:02X}", 1, None
    high = (first >> 1) & 3
    if not first & 1 and len(data) >= 2:
        address = high << 8 | data[1]
        return f"{address:03X} (10 bit)", 2, address
    if first & 1 and last10 is not None and last10 >> 8 == high:
        return f"{last10:03X} (10 bit)", 1, None
    return f"{high}xx (10 bit, low byte not in this transfer)", 1, None


def decode_i2c(scl, sda, sample_rate):
    """The I2C transfers of a record (module text): `scl` and `sda` are the signed 8-bit codes of
    the two wires, equally long. Raises BadSamples, or NoLevels when either wire shows no two levels."""
    a, b = logic.digital(scl), logic.digital(sda)
    if len(a) != len(b):
        raise BadSamples(f"the two wires must be equally long, not {len(a)} and {len(b)} samples")
    found = events(a, b)
    out = []
    last10 = None                                               # the 10-bit address written last
    i, n = 0, len(found)
    while i < n:
        if found[i].kind != "K":
            i += 1
            continue
        start = found[i]
        i += 1
        first = i
        while i < n and found[i].kind in "BX":
            i += 1
        own = found[first:i]
        stop = found[i] if i < n and found[i].kind == "M" else None
        ended = stop is not None or i < n                       # by a STOP, or by the next START
        if not own:
            continue                                            # a START with nothing behind it
        data = bytes(e.value for e in own)
        flags = [_FLAGS[e.flags] for e in own]
        read = bool(data[0] & 1)
        name, head, written = _address(data, last10)
        last10 = written if written is not None else last10
        nacked = [k for k, f in enumerate(flags) if f is ByteFlag.NACK]
        errors = []
        notes = []
        refused = [k for k in nacked if k >= head and not (read and k == len(data) - 1)]
        unanswered = any(k < head for k in nacked)
        if unanswered:
            errors.append("NACK")
            notes.append("no answer")
        elif refused:
            errors.append("NACK")
            notes.append(f"byte {refused[0]} not acknowledged")
        if ByteFlag.PARTIAL in flags:
            errors.append("partial byte")
            notes.append("stopped inside a byte")
        if not ended:
            notes.append("the record ends inside")
        whom = f"{'read from' if read else 'write to'} {name}"
        fields = [Span(start.start, max(own[0].start, start.start + 1), "Repeated START" if start.value else "START"),
                  Span(own[0].start, own[head - 1].end + 1, whom + (", no answer" if unanswered else ""), unanswered)]
        if len(own) > head:
            bad = bool(errors) and not unanswered
            fields.append(Span(own[head].start, own[-1].end + 1, f"Data, {count(len(own) - head, 'byte')}", bad))
        if stop is not None:
            fields.append(Span(min(own[-1].end + 1, stop.start), stop.start + 1, "STOP"))
        summary = whom + (" (repeated start)" if start.value else "")
        if len(data) > head:
            summary += f" · {hex_bytes(data[head:])}"
        if notes:
            summary += " · " + ", ".join(notes)
        sent = data[:head].hex(" ").upper()
        size = "" if "10 bit" in name else " (7 bit)"
        details = (("Address", f"{name}{size}, {'read' if read else 'write'}, sent as {sent}"),
                   ("Ends with", "STOP" if stop is not None else "a repeated START" if ended else "the record"))
        out.append(packet("I2C", "I2C read" if read else "I2C write", summary, start.start, data, flags,
                          [(e.start, e.end) for e in own], errors, fields, details, complete=ended))
    return out
