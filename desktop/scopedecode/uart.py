"""UART bytes (RS-232, RS-485) and LIN frames from one wire.

The bit recovery is that of fw/decoder.c (dec_feed), frame by frame instead of sample by sample:
a start is a falling edge; every bit is read at its centre, counted from that edge in 8.8 fixed
point - from 4 samples per bit on as the majority of the three samples there; the parity bit is
checked; a stop bit that reads low makes the byte a framing error, after which a new start needs
one bit of idle line; a frame that is low from its start bit through its first stop bit is a
break, which lasts until the line has been high for half a bit.

    decode_uart(samples, sample_rate, baud=None, fmt="8N1", inverted=False)
    decode_lin(samples, sample_rate, baud=None, inverted=False)

baud=None measures the bit time from the record (logic.auto_samples_per_bit). `inverted` is for a
line that idles low. Both return ProtoPackets:

  UART   a packet is a break with the bytes behind it, as on the scope - and, which the scope does
         not do, a pause of more than two character times also ends a packet, so that messages
         with silence between them are listed one by one.
  LIN    a packet is a break and the bytes up to the next one: sync (55), the protected identifier
         with its parity checked, the data, and the checksum (classic: over the data; enhanced:
         over identifier and data - whichever fits is named).
"""
import numpy as np

from . import logic
from .decoders import Event
from .packets import ByteFlag
from .protocol import Span, count, hex_bytes, packet

FORMATS = ("8N1", "8N2", "8E1", "8O1", "7E1", "7O1")       # data bits, parity, stop bits: the scope's list
PAUSE_FRAMES = 2.0              # UART: idle line longer than this many character times ends a packet


def parse_format(fmt):
    """`8E1` -> (8, "E", 1). ValueError for what is not one of FORMATS."""
    if fmt not in FORMATS:
        raise ValueError(f"UART format {fmt!r}: one of {', '.join(FORMATS)}")
    return int(fmt[0]), fmt[1], int(fmt[2])


def events(level, spb_q8, data_bits=8, parity="N", stop_bits=1):
    """(events, cut_at) from the levels of a line that idles high. spb_q8: samples per bit times 256.

    "B" a byte; "X" a byte with flags "F" (a stop bit read low) or "P" (parity); "K" a break, value
    its length in bits (at most 255); "M" at the start bit that ends the mark after a break, value
    its length in quarter bits (at most 255). cut_at: the start bit of a frame the record ends in."""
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
    out, cut_at = [], None
    pos, idle_from, need_idle, after_break = 0, 0, False, None
    while True:
        k = int(np.searchsorted(falls, pos))
        if k >= len(falls):
            break
        i = int(falls[k])
        if need_idle and (int(highs[i] - highs[idle_from]) << 8) < spb_q8:
            pos = i + 1
            continue
        need_idle = False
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
                if bit:
                    value |= 1 << (b - 1)
                    all_low = False
            elif parity != "N" and b == data_bits + 1:
                ones = bit + bin(value).count("1")
                parity_error = (ones & 1) != (parity == "O")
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
            pos = end + need
            continue
        if framing:
            out.append(Event("X", value, i, i + length - 1, "F"))
            need_idle = True
        else:
            out.append(Event("X" if parity_error else "B", value, i, i + length - 1, "P" if parity_error else ""))
        pos = idle_from = t + 1
    for k in range(len(out) - 1):                               # a slot never reaches into the next event
        if out[k].kind in "BX" and out[k].end >= out[k + 1].start:
            out[k] = out[k]._replace(end=max(out[k].start, out[k + 1].start - 1))
    return out, cut_at


_FLAGS = {"": ByteFlag.OK, "F": ByteFlag.FRAMING_ERROR, "P": ByteFlag.PARITY_ERROR}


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


def _read(samples, sample_rate, baud, inverted, differential, data_bits, parity, stop_bits):
    """(events, cut_at, samples per bit, record length): the two passes of the firmware - levels to
    measure the bit time, then levels with pulses under a quarter bit dropped to decode."""
    x = logic.as_codes(samples)
    threshold, band = logic.find_threshold(x, differential)
    plain = logic.slice_levels(x, threshold, band)
    spb = logic.samples_per_bit(1 - plain if inverted else plain, sample_rate, baud)
    spb_q8 = int(round(spb * 256))
    level = logic.slice_levels(x, threshold, band, max(spb_q8 >> 10, 2))
    found, cut_at = events(1 - level if inverted else level, spb_q8, data_bits, parity, stop_bits)
    return found, cut_at, spb, len(x)


def _errors(own):
    return tuple(text for flag, text in (("F", "framing error"), ("P", "parity error")) if any(e.flags == flag for e in own))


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


def decode_uart(samples, sample_rate, baud=None, fmt="8N1", inverted=False, differential=False):
    """UART packets of one wire (module text). differential: the samples are the difference of an
    RS-485 pair, decided at 0 when its levels lie on both sides of it.

    Raises BadSamples, NoLevels, NoBitRate (baud=None and too few edges) or UnsupportedRate (fewer
    than 2.5 samples per bit)."""
    data_bits, parity, stop_bits = parse_format(fmt)
    found, cut_at, spb, n = _read(samples, sample_rate, baud, inverted, differential, data_bits, parity, stop_bits)
    frame = (1 + data_bits + (parity != "N") + stop_bits) * spb
    groups = _groups(found, PAUSE_FRAMES * frame)
    out = []
    for k, (brk, mark, own) in enumerate(groups):
        data = bytes(e.value for e in own)
        errors = _errors(own)
        last = k == len(groups) - 1
        fields = [] if brk is None else [Span(brk.start, brk.end, "Break")]
        fields.append(Span(own[0].start, own[-1].end + 1, f"{count(len(data), 'byte')}: {_text(data)}", bool(errors)))
        out.append(packet("UART", "UART", f"{count(len(data), 'byte')}: {_text(data)}",
                          data=data, flags=[_FLAGS[e.flags] for e in own], spans=[(e.start, e.end) for e in own],
                          errors=errors, fields=fields, complete=not (last and cut_at is not None),
                          details=(("Format", f"{fmt}{' inverted' if inverted else ''} at {sample_rate / spb:,.0f} baud"),),
                          bit_rate=sample_rate / spb, **_timing(brk, own, sample_rate)))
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
    found, cut_at, spb, n = _read(samples, sample_rate, baud, inverted, differential, 8, "N", 1)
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
        details.append(("Bit rate", f"{sample_rate / spb:,.0f} bit/s"))
        out.append(packet("LIN", "LIN", summary, data=data, flags=[_FLAGS[e.flags] for e in own],
                          spans=[(e.start, e.end) for e in own], errors=errors, fields=fields, details=details,
                          complete=not (last and cut_at is not None), bit_rate=sample_rate / spb,
                          **_timing(brk, own, sample_rate)))
    return out
