"""SPI bytes from the clock and one data wire (mode 0: the data is taken on the rising clock edge,
most significant bit first).

The rules are those of fw/proto.c (spi_feed): there is no chip-select input, so a pause in the
clock of more than 8 clock periods starts a new frame; the clock period is the distance between
the last two rising edges. Bits left over when a frame ends are a partial byte.

    decode_spi(clock, data, sample_rate)

A packet is one frame. A partial byte carries ByteFlag.PARTIAL (its value: the bits that came,
as a number) and is an error (`partial byte`) - except at the end of the record, when the clock
was still running: then the packet is not complete, and nothing is called wrong.
"""
import numpy as np

from . import logic
from .core import BadSamples
from .decoders import Event
from .packets import ByteFlag
from .protocol import Span, count, hex_bytes, packet

PAUSE_PERIODS = 8


def events(clock, data):
    """Events from the levels of clock and data: "K" the first clock edge after a pause, "B" a byte,
    "X" a partial byte (flags "p"). A byte lies from its first rising clock edge to the end of
    its eighth clock period."""
    return _read(clock, data)[0]


def _read(clock, data):
    """(events, the last clock period in samples)."""
    clock, data = np.asarray(clock).astype(np.int8), np.asarray(data).astype(np.int8)
    n = len(clock)
    rises = np.flatnonzero(np.diff(clock) > 0) + 1
    if n and clock[0]:
        rises = np.concatenate(([0], rises))                    # the clock is taken to have been low before the record
    out = []
    started, period, bits, byte, first, last = False, 0, 0, 0, 0, 0
    for i in rises.tolist():
        idle = i - last
        if not started or (period and idle > PAUSE_PERIODS * period):
            if bits:
                out.append(Event("X", byte, first, min(last + max(period, 1), i) - 1, "p"))
            out.append(Event("K", 0, i, i, ""))
            bits, byte, started = 0, 0, True
        else:
            period = idle
        if bits == 0:
            first = i
        last = i
        byte = (byte << 1 | int(data[i])) & 0xFF
        bits += 1
        if bits == 8:
            out.append(Event("B", byte, first, min(i + max(period, 1), n) - 1, ""))
            bits, byte = 0, 0
    if bits:
        out.append(Event("X", byte, first, min(last + max(period, 1), n) - 1, "p"))
    for k in range(len(out) - 1):                               # a byte never reaches into the next one
        if out[k].kind in "BX" and out[k].end >= out[k + 1].start:
            out[k] = out[k]._replace(end=max(out[k].start, out[k + 1].start - 1))
    return out, period


def decode_spi(clock, data, sample_rate):
    """The SPI frames of a record (module text): `clock` and `data` are the signed 8-bit codes of
    the two wires, equally long. Raises BadSamples, or NoLevels when either wire shows no two levels."""
    a, b = logic.digital(clock), logic.digital(data)
    if len(a) != len(b):
        raise BadSamples(f"the two wires must be equally long, not {len(a)} and {len(b)} samples")
    found, period = _read(a, b)
    n = len(a)
    out = []
    i = 0
    while i < len(found):
        first = i = i + 1 if found[i].kind == "K" else i
        while i < len(found) and found[i].kind in "BX":
            i += 1
        own = found[first:i]
        if not own:
            continue
        values = bytes(e.value for e in own)
        flags = [ByteFlag.PARTIAL if e.flags else ByteFlag.OK for e in own]
        partial = own[-1].flags == "p"
        # the clock was still running when the record ended: cut off, not a partial byte
        cut = partial and i == len(found) and n - own[-1].end <= PAUSE_PERIODS * max(period, 1)
        errors = ("partial byte",) if partial and not cut else ()
        whole = len(own) - partial
        summary = f"{count(whole, 'byte')}: {hex_bytes(values[:whole])}" if whole else "no whole byte"
        if partial:
            summary += " · the record ends inside the next byte" if cut else " · then a partial byte"
        fields = [Span(own[0].start, own[-1].end + 1, summary, bool(errors))]
        details = (("Clock", f"{sample_rate / period:,.0f} Hz" if period else "one edge only"),
                   ("Mode", "0: data taken on the rising clock edge, MSB first"))
        out.append(packet("SPI", "SPI", summary, own[0].start, values, flags, [(e.start, e.end) for e in own],
                          errors, fields, details, complete=not cut))
    return out
