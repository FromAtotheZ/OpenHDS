"""NEC infrared remote codes from the output of an infrared receiver (low while it sees the carrier).

The rules are those of fw/proto.c (ir_feed), on the lengths of the bursts and the spaces between
them: a burst of 7 to 11 ms is a leader; a space of 3.5 to 5.5 ms behind it starts a frame of 32
bits, one of 1.8 to 2.8 ms makes it a repeat code; a bit is a burst of 0.35 to 0.8 ms and a space of
0.3 to 0.8 ms (a 0) or 1.3 to 2.1 ms (a 1), least significant bit first. Anything else ends the
frame without a result.

    decode_nec(samples, sample_rate, inverted=False)

A packet is a frame - four bytes: address, its complement (or the high byte of a 16-bit address),
command, its complement; a complement that does not fit the command is the error `check byte bad` -
or a repeat code, which has no bytes. A frame takes about 68 ms, so the record has to be that long;
a frame the record ends in gives nothing. Under 10 kSa/s the pulses cannot be told apart: refused.
`inverted` is for a signal that is high during a burst.
"""
import numpy as np

from . import logic
from .core import UnsupportedRate
from .decoders import Event
from .protocol import Span, packet

MIN_RATE = 10_000
WAIT, LEADER, DATA = range(3)


def _within(v, lo, hi):
    return lo <= v <= hi


def events(level, sample_rate):
    """Events from the levels of the receiver's output: "K" 0 and four "B" for a frame, "K" 1 and one
    "B" 0 for a repeat code (the firmware's list). A "K" lies from the start of its leader burst to
    the first bit; a byte from the burst of its first bit to the end of the space of its last."""
    level = np.asarray(level).astype(np.int8)
    n = len(level)
    change = (np.flatnonzero(np.diff(level)) + 1).tolist()
    starts = [0] + change
    us = 1e6 / sample_rate
    out = []
    state, bits, code, leader, marks = WAIT, 0, 0, 0, []
    for k, end in enumerate(change):                            # every run that ended inside the record
        start = starts[k]
        length = (end - start) * us
        if not level[start]:                                    # a burst
            if _within(length, 7000, 11000):
                state, leader = LEADER, start
            elif state == DATA and not _within(length, 350, 800):
                state = WAIT
        elif state == LEADER:                                   # the space behind the leader
            if _within(length, 3500, 5500):
                state, bits, code, marks = DATA, 0, 0, []
            else:
                if _within(length, 1800, 2800):
                    out.append(Event("K", 1, leader, end, ""))
                    out.append(Event("B", 0, end, end, ""))
                state = WAIT
        elif state == DATA:                                     # the space of a bit
            if _within(length, 300, 800) or _within(length, 1300, 2100):
                marks.append(starts[k - 1])                     # the burst this bit began with
                if length > 1000:
                    code |= 1 << bits
                bits += 1
                if bits == 32:
                    out.append(Event("K", 0, leader, marks[0], ""))
                    for j in range(4):
                        last = marks[8 * j + 8] - 1 if j < 3 else end - 1
                        out.append(Event("B", (code >> (8 * j)) & 0xFF, marks[8 * j], last, ""))
                    state = WAIT
            else:
                state = WAIT
    return out


def decode_nec(samples, sample_rate, inverted=False):
    """The NEC frames and repeat codes of a record (module text). Raises BadSamples, NoLevels, or
    UnsupportedRate under 10 kSa/s."""
    if sample_rate < MIN_RATE:
        raise UnsupportedRate(f"{sample_rate:g} Sa/s is too slow for NEC infrared: its pulses are 0.56 ms long, which takes "
                              "10 kSa/s or faster")
    level = logic.digital(samples, inverted)
    found = events(level, sample_rate)
    out = []
    i = 0
    while i < len(found):
        head = found[i]
        i += 1
        if head.kind != "K":
            continue
        first = i
        while i < len(found) and found[i].kind == "B":
            i += 1
        own = found[first:i]
        if head.value == 1:
            out.append(packet("NEC", "NEC repeat", "repeat code: the key is held down", head.start,
                              fields=[Span(head.start, head.end + 1, "Repeat code")]))
            continue
        data = bytes(e.value for e in own)
        if len(data) < 4:
            continue
        wide = (data[0] ^ data[1]) != 0xFF
        address = f"{data[1] << 8 | data[0]:04X}" if wide else f"{data[0]:02X}"
        check_ok = (data[2] ^ data[3]) == 0xFF
        errors = () if check_ok else ("check byte bad",)
        summary = f"address {address} · command {data[2]:02X}" + ("" if check_ok else " · check byte bad")
        fields = [Span(head.start, head.end, "Leader"),
                  Span(own[0].start, own[1].end + 1, f"Address {address}"),
                  Span(own[2].start, own[2].end + 1, f"Command {data[2]:02X}"),
                  Span(own[3].start, own[3].end + 1, "Check ok" if check_ok else "Check bad", not check_ok)]
        details = (("Address", address + (" (16 bit)" if wide else "")), ("Command", f"{data[2]:02X}"),
                   ("Check byte", f"{data[3]:02X}, " + ("fits" if check_ok else f"should be {~data[2] & 0xFF:02X}")))
        out.append(packet("NEC", "NEC", summary, head.start, data, None, [(e.start, e.end) for e in own],
                          errors, fields, details))
    return out
