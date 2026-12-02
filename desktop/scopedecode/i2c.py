"""I2C transfers from the clock and the data wire.

The rules are those of fw/proto.c (i2c_feed): while SCL is high a falling SDA is a START (a
repeated one inside a transfer) and a rising SDA a STOP; every rising SCL edge takes one bit, most
significant first; the ninth of a byte is the acknowledge - SDA low: ACK, high: NACK.

    decode_i2c(scl, sda, sample_rate)

A packet is a START (or repeated START) with the bytes up to the STOP or the next START: the
address byte first, then the data. A byte that was not acknowledged carries ByteFlag.NACK. That is
an error (`NACK`) for the address and for a byte that was written; the NACK behind the last byte of
a read is how a controller ends it, and is not one. A transfer the record ends in is not complete.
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


def decode_i2c(scl, sda, sample_rate):
    """The I2C transfers of a record (module text): `scl` and `sda` are the signed 8-bit codes of
    the two wires, equally long. Raises BadSamples, or NoLevels when either wire shows no two levels."""
    a, b = logic.digital(scl), logic.digital(sda)
    if len(a) != len(b):
        raise BadSamples(f"the two wires must be equally long, not {len(a)} and {len(b)} samples")
    found = events(a, b)
    out = []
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
        address, read = data[0] >> 1, bool(data[0] & 1)
        nacked = [k for k, f in enumerate(flags) if f is ByteFlag.NACK]
        errors = []
        notes = []
        refused = [k for k in nacked if k and not (read and k == len(data) - 1)]
        if 0 in nacked:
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
        whom = f"{'read from' if read else 'write to'} {address:02X}"
        fields = [Span(start.start, max(own[0].start, start.start + 1), "Repeated START" if start.value else "START"),
                  Span(own[0].start, own[0].end + 1, whom + (", no answer" if 0 in nacked else ""), 0 in nacked)]
        if len(own) > 1:
            bad = bool(errors) and 0 not in nacked
            fields.append(Span(own[1].start, own[-1].end + 1, f"Data, {count(len(own) - 1, 'byte')}", bad))
        if stop is not None:
            fields.append(Span(min(own[-1].end + 1, stop.start), stop.start + 1, "STOP"))
        summary = whom + (" (repeated start)" if start.value else "")
        if len(data) > 1:
            summary += f" · {hex_bytes(data[1:])}"
        if notes:
            summary += " · " + ", ".join(notes)
        details = (("Address", f"{address:02X} (7 bit), {'read' if read else 'write'}, sent as {data[0]:02X}"),
                   ("Ends with", "STOP" if stop is not None else "a repeated START" if ended else "the record"))
        out.append(packet("I2C", "I2C read" if read else "I2C write", summary, start.start, data, flags,
                          [(e.start, e.end) for e in own], errors, fields, details, complete=ended))
    return out
