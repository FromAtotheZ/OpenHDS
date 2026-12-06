"""SPI words from the clock and one data wire: mode 0 (the data is taken on the rising clock edge),
8-bit words, most significant bit first - as on the scope - or any other mode, word size and bit
order.

The rules are those of fw/proto.c (spi_feed): there is no chip-select input, so a pause in the
clock of more than 8 clock periods starts a new frame; the clock period is the distance between
the last two edges that take a bit. Bits left over when a frame ends are a partial word.

    decode_spi(clock, data, sample_rate, mode=0, bits=8, msb_first=True)

mode     0-3 as usual: CPOL = mode >> 1 is the level the clock rests at, CPHA = mode & 1 says which
         edge of a clock pulse takes the bit, the first (0) or the second (1). Modes 0 and 3 take
         it on the rising edge, 1 and 2 on the falling one.
bits     the word size, 4 to 16. Words other than 8 bits come as the packet's `words` (its `data`
         holds the low eight bits of each).

A packet is one frame. A partial word carries ByteFlag.PARTIAL (its value: the bits that came,
as a number) and is an error (`partial byte`, or `partial word`) - except at the end of the record,
when the clock was still running: then the packet is not complete, and nothing is called wrong.
"""
import numpy as np

from . import logic
from .core import BadSamples
from .decoders import Event
from .packets import ByteFlag
from .protocol import Span, count, hex_bytes, hex_words, packet

PAUSE_PERIODS = 8
MODES = (0, 1, 2, 3)
WORD_SIZES = tuple(range(4, 17))
MODE_TEXT = {0: "clock rests low, data taken on its rising edge", 1: "clock rests low, data taken on its falling edge",
             2: "clock rests high, data taken on its falling edge", 3: "clock rests high, data taken on its rising edge"}


def events(clock, data, bits=8, msb_first=True, rests_high=False):
    """Events from the levels of clock and data, the clock turned so that its rising edge takes a
    bit: "K" the first clock edge after a pause, "B" a word, "X" a partial word (flags "p"). A word
    lies from its first clock edge to the end of its last clock period. rests_high: the clock (so
    turned) rests high, and a record that starts with it high starts at rest, not in a bit."""
    return _read(clock, data, bits, msb_first, rests_high)[0]


def _read(clock, data, bits=8, msb_first=True, rests_high=False):
    """(events, the last clock period in samples)."""
    clock, data = np.asarray(clock).astype(np.int8), np.asarray(data).astype(np.int8)
    n = len(clock)
    size = bits
    rises = np.flatnonzero(np.diff(clock) > 0) + 1
    if n and clock[0] and not rests_high:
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
        byte = (byte << 1 | int(data[i])) if msb_first else byte | int(data[i]) << bits
        bits += 1
        if bits == size:
            out.append(Event("B", byte, first, min(i + max(period, 1), n) - 1, ""))
            bits, byte = 0, 0
    if bits:
        out.append(Event("X", byte, first, min(last + max(period, 1), n) - 1, "p"))
    for k in range(len(out) - 1):                               # a byte never reaches into the next one
        if out[k].kind in "BX" and out[k].end >= out[k + 1].start:
            out[k] = out[k]._replace(end=max(out[k].start, out[k + 1].start - 1))
    return out, period


def decode_spi(clock, data, sample_rate, mode=0, bits=8, msb_first=True):
    """The SPI frames of a record (module text): `clock` and `data` are the signed 8-bit codes of
    the two wires, equally long. Raises BadSamples, or NoLevels when either wire shows no two levels,
    ValueError for a mode or word size there is not."""
    if mode not in MODES:
        raise ValueError(f"SPI mode {mode!r}: 0, 1, 2 or 3")
    if bits not in WORD_SIZES:
        raise ValueError(f"SPI word size {bits!r}: 4 to 16 bits")
    a, b = logic.digital(clock), logic.digital(data)
    if len(a) != len(b):
        raise BadSamples(f"the two wires must be equally long, not {len(a)} and {len(b)} samples")
    falling = mode in (1, 2)                                    # the edge that takes a bit falls: turn the clock over
    found, period = _read(1 - a if falling else a, b, bits, msb_first, rests_high=mode in (1, 3))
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
        words = tuple(e.value for e in own) if bits != 8 else ()
        values = bytes(e.value & 0xFF for e in own)
        unit = "byte" if bits == 8 else "word"
        flags = [ByteFlag.PARTIAL if e.flags else ByteFlag.OK for e in own]
        partial = own[-1].flags == "p"
        # the clock was still running when the record ended: cut off, not a partial word
        cut = partial and i == len(found) and n - own[-1].end <= PAUSE_PERIODS * max(period, 1)
        errors = (f"partial {unit}",) if partial and not cut else ()
        whole = len(own) - partial
        shown = hex_words(words[:whole], bits) if words else hex_bytes(values[:whole])
        summary = f"{count(whole, unit)}: {shown}" if whole else f"no whole {unit}"
        if partial:
            summary += f" · the record ends inside the next {unit}" if cut else f" · then a partial {unit}"
        fields = [Span(own[0].start, own[-1].end + 1, summary, bool(errors))]
        order = "MSB first" if msb_first else "LSB first"
        details = (("Clock", f"{sample_rate / period:,.0f} Hz" if period else "one edge only"),
                   ("Mode", f"{mode}: {MODE_TEXT[mode]}, {order}" + ("" if bits == 8 else f", {bits}-bit words")))
        out.append(packet("SPI", "SPI", summary, own[0].start, values, flags, [(e.start, e.end) for e in own],
                          errors, fields, details, complete=not cut, words=words, word_bits=bits))
    return out
