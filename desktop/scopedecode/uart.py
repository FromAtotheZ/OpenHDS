"""UART bytes (RS-232, RS-485) and LIN frames from one wire.

The bit recovery is that of fw/decoder.c (dec_feed), frame by frame instead of sample by sample:
a start is a falling edge; every bit is read at its centre, counted from that edge in 8.8 fixed
point - from 4 samples per bit on as the majority of the three samples there; the parity bit is
checked; a stop bit that reads low makes the byte a framing error, after which a new start needs
one bit of idle line; a frame that is low from its start bit through its first stop bit is a
break, which lasts until the line has been high for half a bit.

Two things the firmware does not do. After a stop bit read from three samples (4 or more samples
per bit) the next start bit is looked for from the sample after its centre, not after the three:
a sender a little fast, or one sample of jitter, puts it there. And a record that starts in the
middle of a stream of bytes can take a data bit for a start bit and frame every byte after it
wrongly. So the bytes are not in sync - flag "?", ByteFlag.UNCERTAIN, and a framing or parity
error among them is no error - until the line has been idle (mark) for a whole frame (the longest
mark a stream of bytes can hold is one bit less: a byte FF and its stop bits) or a break has been
seen. Idle line from the first sample of the record on counts.

    decode_uart(samples, sample_rate, baud=None, fmt="8N1", inverted=False, msb_first=False)
    decode_lin(samples, sample_rate, baud=None, inverted=False)

A UART format is data bits (5 to 9), parity (N none, E even, O odd, M mark: always 1, S space:
always 0) and stop bits (1 or 2): `8N1`, `9S2` (ALL_FORMATS; FORMATS are the scope's six). Bytes of
9 bits come as `words` (the packet's `data` holds their low eight bits). msb_first: the data bits
come most significant first.

baud=None measures the bit time from the record (logic.auto_samples_per_bit). That takes the
shortest pulse that is common, and data with few single bits (01 10 patterns) makes it two or three
bits long. So half and a third of the bit time are tried as well (`harmonic_read`), and the
reading that is kept is: the one with the fewest bytes in error; of those, the one whose pulses are
whole numbers of its bits most often; of those, the one nearest the measured bit time. When
another bit rate reads the record without an error and fits its pulses as well, nothing tells
the two apart: the packets carry it in `other_rates` and say "unsure" in their details. `inverted`
is for a line that idles low. Both return ProtoPackets:

  UART   a packet is a break with the bytes behind it, as on the scope - and, which the scope does
         not do, a pause of more than two character times also ends a packet, so that messages
         with silence between them are listed one by one.
  LIN    a packet is a break and the bytes up to the next one: sync (55), the protected identifier
         with its parity checked, the data, and the checksum (classic: over the data; enhanced:
         over identifier and data - whichever fits is named).
"""
import re

import numpy as np

from . import logic
from .decoders import Event
from .packets import ByteFlag
from .protocol import Span, count, hex_bytes, hex_words, packet

FORMATS = ("8N1", "8N2", "8E1", "8O1", "7E1", "7O1")       # data bits, parity, stop bits: the scope's list
ALL_FORMATS = FORMATS + tuple(f for f in (f"{d}{p}{s}" for d in range(5, 10) for p in "NEOMS" for s in (1, 2))
                              if f not in FORMATS)          # every one decode_uart takes, the scope's first
PAUSE_FRAMES = 2.0              # UART: idle line longer than this many character times ends a packet
HARMONICS = (2, 3)              # baud=None: the measured bit time is also tried divided by these
FIT_BITS = 12                   # pulses longer than this many bits are idle line: not looked at for the fit


def parse_format(fmt):
    """`8E1` -> (8, "E", 1). ValueError for what is not one of ALL_FORMATS."""
    if not isinstance(fmt, str) or not re.fullmatch(r"[5-9][NEOMS][12]", fmt):
        raise ValueError(f"UART format {fmt!r}: data bits 5-9, parity N, E, O, M or S, stop bits 1 or 2 (like 8N1)")
    return int(fmt[0]), fmt[1], int(fmt[2])


def events(level, spb_q8, data_bits=8, parity="N", stop_bits=1, msb_first=False):
    """(events, cut_at) from the levels of a line that idles high. spb_q8: samples per bit times 256.

    "B" a byte; "X" a byte with flags "F" (a stop bit read low) or "P" (parity); either with "?" in
    front of its flags while not in sync (module text); "K" a break, value its length in bits (at
    most 255); "M" at the start bit that ends the mark after a break, value its length in quarter
    bits (at most 255). cut_at: the start bit of a frame the record ends in."""
    level = np.asarray(level).astype(np.int64)
    n = len(level)
    spb_q8 = int(spb_q8)
    highs = np.concatenate(([0], np.cumsum(level)))             # highs[i]: high samples before index i
    step = np.diff(level)
    falls = np.flatnonzero(step < 0) + 1                        # first low sample after a high one
    rises = np.flatnonzero(step > 0) + 1
    if n and level[0] == 0:
        falls = np.concatenate(([0], falls))                    # the line is taken to have idled before the record
    majority = spb_q8 >= 4 << 8
    frame_bits = 1 + data_bits + (parity != "N") + stop_bits
    length = (frame_bits * spb_q8 + 128) >> 8
    sync_q8 = frame_bits * spb_q8 - (spb_q8 >> 1)       # mark this long (half a bit short, for the slicer) syncs
    out, cut_at = [], None
    pos, idle_from, need_idle, after_break, synced = 0, 0, False, None, False
    while True:
        k = int(np.searchsorted(falls, pos))
        if k >= len(falls):
            break
        i = int(falls[k])
        if need_idle and (int(highs[i] - highs[idle_from]) << 8) < spb_q8:
            pos = i + 1
            continue
        need_idle = False
        if not synced and i > 0:
            r = int(np.searchsorted(rises, i)) - 1
            mark_from = int(rises[r]) if r >= 0 else 0 if level[0] else None
            synced = mark_from is not None and ((i - mark_from) << 8) >= sync_q8
        unsure = "" if synced else "?"
        if after_break is not None:
            quarter_bits = (int(highs[i] - highs[after_break]) << 10) // spb_q8
            out.append(Event("M", min(quarter_bits, 255), i, i, ""))
            after_break = None
        next_q8 = (i << 8) - 128 + (spb_q8 >> 1)
        value, all_low, parity_error, framing, is_break, glitch = 0, True, False, False, False, False
        t = i
        for b in range(frame_bits):
            centre = (next_q8 + 128) >> 8
            t = centre + 1 if majority else centre
            if t >= n:
                cut_at = i
                break
            bit = int(level[centre - 1] + level[centre] + level[centre + 1] >= 2) if majority else int(level[centre])
            next_q8 += spb_q8
            if b == 0:
                if bit:
                    glitch = True
                    break
            elif b <= data_bits:
                if msb_first:
                    value = value << 1 | bit
                elif bit:
                    value |= 1 << (b - 1)
                if bit:
                    all_low = False
            elif parity != "N" and b == data_bits + 1:
                if parity in "EO":
                    ones = bit + bin(value).count("1")
                    parity_error = (ones & 1) != (parity == "O")
                else:
                    parity_error = bit != (parity == "M")
                if bit:
                    all_low = False
            elif not bit:
                if all_low and b == frame_bits - stop_bits:
                    is_break = True
                else:
                    framing = True
                break
        if cut_at is not None:
            break
        if glitch:
            pos = idle_from = t + 1
            continue
        if is_break:                                            # until the line is high for half a bit
            need = max(spb_q8 >> 9, 2)
            j = t + 1
            end = None
            while j < n:
                if not level[j]:
                    r = int(np.searchsorted(rises, j))
                    if r >= len(rises):
                        break
                    j = int(rises[r])
                f = int(np.searchsorted(falls, j + 1))
                stop = int(falls[f]) if f < len(falls) else n
                if stop - j >= need:
                    end = j
                    break
                j = stop
            if end is None:
                break                                           # the record ends in the break: no event
            out.append(Event("K", min(((end - i) << 8) // spb_q8, 255), i, end, ""))
            after_break = idle_from = end
            synced = True
            pos = end + need
            continue
        if framing:
            out.append(Event("X", value, i, i + length - 1, unsure + "F"))
            need_idle = True
        else:
            out.append(Event("X" if parity_error else "B", value, i, i + length - 1, unsure + ("P" if parity_error else "")))
        pos = idle_from = centre + 1        # not t + 1: a start bit may fall on the last sample the stop bit was read from
    for k in range(len(out) - 1):                               # a slot never reaches into the next event
        if out[k].kind in "BX" and out[k].end >= out[k + 1].start:
            out[k] = out[k]._replace(end=max(out[k].start, out[k + 1].start - 1))
    return out, cut_at


_FLAGS = {"": ByteFlag.OK, "F": ByteFlag.FRAMING_ERROR, "P": ByteFlag.PARITY_ERROR, "?": ByteFlag.UNCERTAIN,
          "?F": ByteFlag.UNCERTAIN, "?P": ByteFlag.UNCERTAIN}


def _groups(found, pause):
    """The events as packets: (break event or None, mark event or None, byte events). A break starts
    one; so does, with `pause` samples given, a gap that long between two bytes."""
    out, i, n = [], 0, len(found)
    while i < n:
        brk = mark = None
        if found[i].kind == "K":
            brk = found[i]
            i += 1
        if i < n and found[i].kind == "M":
            mark = found[i]
            i += 1
        first = i
        while i < n and found[i].kind in "BX":
            if pause and i > first and found[i].start - found[i - 1].end > pause:
                break
            i += 1
        if i > first:
            out.append((brk, mark if brk is not None else None, found[first:i]))
    return out


class Line:
    """One wire (or A - B) as the UART decoders read it: its codes, threshold and band, and the
    samples per bit given or measured (the firmware's first pass)."""

    def __init__(self, samples, sample_rate, baud, inverted, differential):
        self.x = logic.as_codes(samples)
        self.threshold, self.band = logic.find_threshold(self.x, differential)
        self.inverted = inverted
        self.given = bool(baud)
        plain = logic.slice_levels(self.x, self.threshold, self.band)
        self.spb = logic.samples_per_bit(1 - plain if inverted else plain, sample_rate, baud)
        self._levels = {}

    def bit_times(self):
        """Samples per bit to try: the one given; or the one measured, then half and a third of it
        as far as they keep 2.5 samples per bit."""
        if self.given:
            return [self.spb]
        return [self.spb] + [self.spb / k for k in HARMONICS if self.spb / k >= logic.MIN_SAMPLES_PER_BIT]

    def fit(self, spb):
        """The share of the pulses (up to FIT_BITS bits long) that last a whole number of bits, give
        or take a fifth of a bit (or 1.2 samples, at few samples per bit)."""
        runs = logic.run_lengths(self.level(spb)).astype(float)
        runs = runs[runs < FIT_BITS * spb]
        if not len(runs):
            return 0.0
        bits = runs / spb
        whole = np.round(bits)
        return float(np.mean((np.abs(bits - whole) <= max(0.2, 1.2 / spb)) & (whole >= 1)))

    def level(self, spb):
        """The levels with pulses under a quarter bit dropped (the second pass), mark high."""
        minrun = max(int(round(spb * 256)) >> 10, 2)
        if minrun not in self._levels:
            level = logic.slice_levels(self.x, self.threshold, self.band, minrun)
            self._levels[minrun] = 1 - level if self.inverted else level
        return self._levels[minrun]

    def events(self, data_bits=8, parity="N", stop_bits=1, spb=None, msb_first=False):
        """(events, cut_at) at the line's bit time, or at `spb`."""
        spb = self.spb if spb is None else spb
        return events(self.level(spb), int(round(spb * 256)), data_bits, parity, stop_bits, msb_first)


def harmonic_read(line, data_bits, parity, stop_bits, msb_first=False):
    """(samples per bit, events, cut_at, other samples per bit that read as well): the reading kept
    of those at line.bit_times() (module text)."""
    tried = []
    for spb in line.bit_times():
        found, cut_at = line.events(data_bits, parity, stop_bits, spb=spb, msb_first=msb_first)
        n = sum(e.kind in "BX" for e in found)
        bad = sum(e.kind == "X" for e in found)
        fit = round(line.fit(spb), 2) if len(line.bit_times()) > 1 else 1.0
        tried.append((spb, found, cut_at, n, bad, fit))
    best = min(tried, key=lambda t: (t[4] / t[3] if t[3] else 2.0, -t[5], -t[0]))
    others = tuple(t[0] for t in tried if t is not best and t[3] >= 2 and not t[4] and t[5] >= best[5] - 0.02)
    return best[0], best[1], best[2], others


def _read(samples, sample_rate, baud, inverted, differential, data_bits, parity, stop_bits, msb_first=False):
    """(events, cut_at, samples per bit, record length, other samples per bit that read as well):
    the two passes of the firmware - levels to measure the bit time, then levels with pulses under
    a quarter bit dropped to decode - at the bit time harmonic_read keeps."""
    line = Line(samples, sample_rate, baud, inverted, differential)
    spb, found, cut_at, others = harmonic_read(line, data_bits, parity, stop_bits, msb_first)
    return found, cut_at, spb, len(line.x), others


def unsure_text(others, sample_rate):
    """The detail that says a measured bit rate is not sure, or None."""
    if not others:
        return None
    rates = " and ".join(f"{sample_rate / spb:,.0f}" for spb in others)
    return (f"unsure: {rates} baud read{'s' if len(others) == 1 else ''} it without an error as well. Set the baud "
            "if you know it")


def _errors(own):
    return tuple(text for flag, text in (("F", "framing error"), ("P", "parity error")) if any(e.flags == flag for e in own))


def unsure_bytes(own):
    """How many of the byte events were read before the line was in sync."""
    return sum(e.flags.startswith("?") for e in own)


def sync_detail(own):
    """The detail that says the first bytes were read before the line was in sync, or None."""
    n = unsure_bytes(own)
    if not n:
        return None
    which = "all of them" if n == len(own) else f"the first {count(n, 'byte')}"
    return f"not yet for {which}: no idle frame or break was seen in front of them, so they may be framed wrongly"


def _text(data):
    """The bytes as text when at least 4 in 5 are printable (the scope's rule), else as hex."""
    printable = sum(0x20 <= c < 0x7F or c in (9, 10, 13) for c in data)
    if data and printable * 5 >= len(data) * 4:
        shown = "".join(chr(c) if 0x20 <= c < 0x7F else {9: "\\t", 10: "\\n", 13: "\\r"}.get(c, ".") for c in data[:48])
        return f'"{shown}"' + (" …" if len(data) > 48 else "")
    return hex_bytes(data)


def _timing(brk, own, sample_rate):
    us = 1e6 / sample_rate
    if brk is None:
        return dict(start=own[0].start)
    return dict(start=brk.start, break_us=(brk.end - brk.start) * us, mab_us=(own[0].start - brk.end) * us,
                break_span=(int(brk.start), int(brk.end)))


def decode_uart(samples, sample_rate, baud=None, fmt="8N1", inverted=False, differential=False, msb_first=False):
    """UART packets of one wire (module text). differential: the samples are the difference of an
    RS-485 pair, decided at 0 when its levels lie on both sides of it.

    Raises BadSamples, NoLevels, NoBitRate (baud=None and too few edges), UnsupportedRate (fewer
    than 2.5 samples per bit) or ValueError (a format that is not one)."""
    data_bits, parity, stop_bits = parse_format(fmt)
    found, cut_at, spb, n, others = _read(samples, sample_rate, baud, inverted, differential, data_bits, parity, stop_bits,
                                          msb_first)
    unsure = unsure_text(others, sample_rate)
    frame = (1 + data_bits + (parity != "N") + stop_bits) * spb
    groups = _groups(found, PAUSE_FRAMES * frame)
    out = []
    for k, (brk, mark, own) in enumerate(groups):
        words = tuple(e.value for e in own) if data_bits > 8 else ()
        data = bytes(e.value & 0xFF for e in own)
        errors = _errors(own)
        last = k == len(groups) - 1
        fields = [] if brk is None else [Span(brk.start, brk.end, "Break")]
        content = f"{count(len(words), 'word')}: {hex_words(words, data_bits)}" if words else \
            f"{count(len(data), 'byte')}: {_text(data)}"
        fields.append(Span(own[0].start, own[-1].end + 1, content, bool(errors)))
        summary = content
        sync = sync_detail(own)
        if sync:
            n = unsure_bytes(own)
            summary += " · not in sync: " + ("all unsure" if n == len(own) else f"the first {n} unsure")
        out.append(packet("UART", "UART", summary,
                          data=data, flags=[_FLAGS[e.flags] for e in own], spans=[(e.start, e.end) for e in own],
                          errors=errors, fields=fields,
                          complete=not (last and cut_at is not None and cut_at - own[-1].end <= PAUSE_FRAMES * frame),
                          details=(("Format", f"{fmt}{' MSB first' if msb_first else ''}{' inverted' if inverted else ''} "
                                              f"at {sample_rate / spb:,.0f} baud"),)
                          + ((("Bit rate", unsure),) if unsure else ()) + ((("Sync", sync),) if sync else ()),
                          bit_rate=sample_rate / spb, other_rates=tuple(sample_rate / s for s in others), words=words,
                          word_bits=data_bits,
                          **_timing(brk, own, sample_rate)))
    return out


def lin_parity_ok(pid):
    """Do the two parity bits of a LIN protected identifier fit its 6-bit id?"""
    b = [(pid >> k) & 1 for k in range(6)]
    return (pid >> 6) == ((b[0] ^ b[1] ^ b[2] ^ b[4]) | (1 ^ b[1] ^ b[3] ^ b[4] ^ b[5]) << 1)


def lin_sum(data):
    """The LIN checksum of some bytes: their sum with the carry added back, inverted."""
    total = 0
    for value in data:
        total += value
        if total > 255:
            total -= 255
    return ~total & 0xFF


def decode_lin(samples, sample_rate, baud=None, inverted=False, differential=False):
    """LIN frames of one wire (module text). Raises as decode_uart does."""
    found, cut_at, spb, n, others = _read(samples, sample_rate, baud, inverted, differential, 8, "N", 1)
    unsure = unsure_text(others, sample_rate)
    groups = _groups(found, 0)
    out = []
    for k, (brk, mark, own) in enumerate(groups):
        data = bytes(e.value for e in own)
        errors = list(_errors(own))
        fields = [] if brk is None else [Span(brk.start, brk.end, "Break")]
        details = []

        def span(first, last, text, bad=False):
            fields.append(Span(own[first].start, own[last].end + 1, text, bad))

        if brk is not None and len(data) >= 2 and data[0] == 0x55:
            ident = data[1] & 0x3F
            parity_ok = lin_parity_ok(data[1])
            if not parity_ok:
                errors.append("ID parity bad")
            span(0, 0, "Sync")
            span(1, 1, f"ID {ident:02X}" + ("" if parity_ok else ": parity bad"), not parity_ok)
            details.append(("Identifier", f"{ident:02X} (sent as {data[1]:02X}, parity {'ok' if parity_ok else 'bad'})"))
            if len(data) >= 4:
                body = data[2:-1]
                kind = "classic" if data[-1] == lin_sum(body) else "enhanced" if data[-1] == lin_sum(data[1:-1]) else None
                if kind is None:
                    errors.append("checksum bad")
                check = f"checksum ok ({kind})" if kind else "checksum bad"
                span(2, len(data) - 2, f"Data, {count(len(body), 'byte')}")
                span(len(data) - 1, len(data) - 1, "Checksum ok" if kind else "Checksum bad", kind is None)
                summary = f"ID {ident:02X} · {count(len(body), 'data byte')}: {hex_bytes(body)} · {check}"
                details.append(("Checksum", f"{data[-1]:02X}, {kind or 'fits neither rule'}"))
            elif len(data) == 3:
                span(2, 2, "1 byte")
                summary = f"ID {ident:02X} · 1 byte behind it, no checksum"
            else:
                summary = f"ID {ident:02X} · no response"
        else:
            why = "no break in front" if brk is None else "no sync byte 55"
            fields.append(Span(own[0].start, own[-1].end + 1, f"{count(len(data), 'byte')}, {why}"))
            summary = f"{count(len(data), 'byte')}, {why}: {hex_bytes(data)}"
        last = k == len(groups) - 1
        if sync_detail(own):
            details.append(("Sync", sync_detail(own)))
        details.append(("Bit rate", f"{sample_rate / spb:,.0f} bit/s" + (f", {unsure}" if unsure else "")))
        out.append(packet("LIN", "LIN", summary, data=data, flags=[_FLAGS[e.flags] for e in own],
                          spans=[(e.start, e.end) for e in own], errors=errors, fields=fields, details=details,
                          complete=not (last and cut_at is not None), bit_rate=sample_rate / spb,
                          other_rates=tuple(sample_rate / s for s in others),
                          **_timing(brk, own, sample_rate)))
    return out
