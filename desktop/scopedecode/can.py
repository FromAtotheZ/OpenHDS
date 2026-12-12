"""CAN frames (classic CAN, 11 and 29 bit identifiers) from the bus as one logic signal: low =
dominant, as at the RX pin of a transceiver or on one wire against ground.

The rules are those of fw/proto.c (can_feed, can_bit): a frame starts at a falling edge after 7
bit times of recessive bus; every bit is read at its centre, and the bit clock is set again at
every falling edge; from the start of frame through the CRC a sixth equal bit in a row is a stuff
error, which ends the frame, and the bit after five equal ones is a stuff bit and is left out (also
right after a CRC that ends in five equal bits: that stuff bit comes before the CRC delimiter, where
fw/proto.c still takes it for the delimiter and so reads the ACK one bit late); the CRC-15 runs over
the start of frame through the data.

    decode_can(samples, sample_rate, bit_rate=None, inverted=False, sample_point=75)

bit_rate=None measures the bit time from the record. sample_point: where in the bit it is read, in
per cent (50 to 90); the firmware reads at the centre, a CAN controller usually at 75 to 87.5 %,
which leaves room for a bus that is slow to let go of the dominant level. `events` keeps 50. `inverted` is for a signal whose dominant
level is the high one (CAN high alone, or CAN high minus CAN low). A packet is one frame; its
bytes are what the scope lists: the identifier (2 bytes, or 4 for a 29 bit one), the length code,
the data. Its errors: `stuff error`, `CRC bad`, `no ACK`. A frame the record ends in comes as a
packet that is not complete, once its length code has been read (the scope lists nothing for it).

Error and overload frames (not on the scope): bit stuffing never lets six bits in a row be equal,
so a dominant stretch of 6 to 12 bits (one node's flag, or several nodes' flags on top of each
other) followed by 8 recessive bits (the delimiter; 7 are taken) is a flag. It is an overload
frame when it starts in the last bit of a frame's end of frame or in the 3 bits of intermission
behind it, else an error frame (`error frame`, an error): inside a frame it is what broke that
frame off with a stuff error, in the ACK delimiter it is the sender finding that nobody
acknowledged the frame, in the end of frame it is a node that found the frame wrong (a CRC error,
say). Such a packet has no bytes; its fields are the flag and the delimiter. A frame that
would start with the flag itself is not listed. Longer dominant stretches are no flag (a line held
low, or the wrong polarity).
"""
import numpy as np

from . import logic
from .decoders import Event
from .protocol import Span, count, hex_bytes, packet

(SOF, ID, RTR1, IDE, IDEXT, RTR2, R1, R0, DLC, DATA, CRC, CRCDEL, ACK, ACKDEL) = range(14)
IDLE_BITS = 7
STUFF_ERROR, CRC_OK, ACKED = 4, 1, 2            # the status bits of the firmware's closing event
SAMPLE_POINT = 75.0                             # % of the bit where decode_can reads it
FLAG_BITS = (5.5, 12.5)                         # a dominant stretch this many bits long is a flag
DELIMITER_BITS = 7.5                            # ... when this many recessive bits follow it (8 are sent)


class _Frame:
    """One frame as it is read, bit by bit (fw/proto.c can_bit)."""

    def __init__(self, start):
        self.start = start
        self.field, self.count = SOF, 0
        self.last, self.run = 0, 0
        self.crc = self.crc_rx = 0
        self.ident = self.ext = self.rtr = self.dlc = self.length = 0
        self.acc, self.data = 0, []
        self.acked = False
        self.status = None                      # set when the frame is over
        self.at = {}                            # field -> the samples its bits were read at
        self.byte_at = []                       # per data byte: (first, last) sample of its bits

    def bit(self, bit, s):
        # bit stuffing from the start of frame through the CRC, the stuff bit after a CRC that ends in five equal bits
        # included (it comes before the CRC delimiter)
        if self.field < CRCDEL or (self.field == CRCDEL and self.run == 5):
            if self.run == 5:
                if bit == self.last:
                    self.status = STUFF_ERROR
                    self.at.setdefault("error", []).append(s)
                    return
                self.last, self.run = bit, 1
                return                          # a stuff bit: not part of the frame
            if self.field == SOF or bit != self.last:
                self.last, self.run = bit, 1
            else:
                self.run += 1
            if self.field < CRC:
                carry = bit ^ ((self.crc >> 14) & 1)
                self.crc = (self.crc << 1) & 0x7FFF
                if carry:
                    self.crc ^= 0x4599
        self.at.setdefault(self.field, []).append(s)
        f = self.field
        if f == SOF:
            self.field = ID
        elif f == ID:
            self.ident = self.ident << 1 | bit
            self.count += 1
            if self.count == 11:
                self.field, self.count = RTR1, 0
        elif f == RTR1:
            self.rtr = bit                      # the substitute remote request bit if the frame turns out extended
            self.field = IDE
        elif f == IDE:
            self.ext = bit
            self.field = IDEXT if bit else R0
        elif f == IDEXT:
            self.ident = self.ident << 1 | bit
            self.count += 1
            if self.count == 18:
                self.field, self.count = RTR2, 0
        elif f == RTR2:
            self.rtr = bit
            self.field = R1
        elif f == R1:
            self.field = R0
        elif f == R0:
            self.field = DLC
        elif f == DLC:
            self.dlc = self.dlc << 1 | bit
            self.count += 1
            if self.count == 4:
                self.length = 0 if self.rtr else min(self.dlc, 8)
                self.field, self.count = (DATA if self.length else CRC), 0
        elif f == DATA:
            self.acc = (self.acc << 1 | bit) & 0xFF
            if self.count % 8 == 0:
                self.byte_at.append([s, s])
            self.byte_at[-1][1] = s
            self.count += 1
            if self.count % 8 == 0:
                self.data.append(self.acc)
                if len(self.data) == self.length:
                    self.field, self.count = CRC, 0
        elif f == CRC:
            self.crc_rx = self.crc_rx << 1 | bit
            self.count += 1
            if self.count == 15:
                self.field = CRCDEL
        elif f == CRCDEL:
            self.field = ACK
        elif f == ACK:
            self.acked = not bit
            self.field = ACKDEL
        else:                                   # the ACK delimiter: the frame is complete
            self.status = (CRC_OK if self.crc == self.crc_rx else 0) | (ACKED if self.acked else 0)

    @property
    def id_bytes(self):
        return self.ident.to_bytes(4 if self.ext else 2, "big")


def frames(level, spb_q8, sample_point=50.0):
    """The frames in the levels of a bus (0 = dominant), read with spb_q8 / 256 samples per bit at
    `sample_point` % of the bit: (frames that ended, the frame the record ends in or None), as
    _Frame objects."""
    level = np.asarray(level).astype(np.int8)
    n = len(level)
    spb_q8 = int(spb_q8)
    offset_q8 = int(spb_q8 * sample_point / 100)
    step = np.diff(level)
    falls = np.flatnonzero(step < 0) + 1
    rises = np.flatnonzero(step > 0) + 1
    done, pos = [], 0                           # pos: the first sample of the idle bus being watched
    k = 0
    while k < len(falls):
        f = int(falls[k])
        k += 1
        if f < pos:
            continue
        r = int(np.searchsorted(rises, f)) - 1
        high_from = int(rises[r]) if r >= 0 else 0
        if ((f - max(high_from, pos)) << 8) < IDLE_BITS * spb_q8:
            continue
        frame = _Frame(f)
        next_q8 = (f << 8) - 128 + offset_q8
        seen = f                                # the last sample dealt with
        while frame.status is None:
            s = (next_q8 + 128) >> 8
            e = int(np.searchsorted(falls, seen + 1))
            if e < len(falls) and falls[e] <= s:            # a falling edge first: the bit clock starts again there
                seen = int(falls[e])
                next_q8 = (seen << 8) - 128 + offset_q8
                continue
            if s >= n:
                return done, frame
            frame.bit(int(level[s]), s)
            next_q8 += spb_q8
            seen = s
        frame.end = seen
        done.append(frame)
        pos = seen + 1
        k = int(np.searchsorted(falls, pos))
    return done, None


def _spans(frame, bit):
    """(identifier, length code, [data bytes]) as (first, last) samples; None where no bit was read.
    bit: (samples of a bit before the point it is read at, samples after it)."""
    at = frame.at
    before, after = bit
    ident = at.get(ID, []) + at.get(IDEXT, [])
    return ((ident[0] - before, ident[-1] + after - 1) if ident else None,
            (at[DLC][0] - before, at[DLC][-1] + after - 1) if DLC in at else None,
            [(a - before, b + after - 1) for a, b in frame.byte_at[:len(frame.data)]])


def _bit(spb_q8, sample_point=50.0):
    """(samples before, samples after) the point a bit is read at."""
    offset_q8 = int(int(spb_q8) * sample_point / 100)
    return offset_q8 >> 8, (int(spb_q8) - offset_q8) >> 8


def _frame_events(frame, bit):
    ident, dlc, data = _spans(frame, bit)
    here = (frame.end, frame.end)
    out = [Event("K", frame.ext | frame.rtr << 1, frame.start, frame.start, "")]
    id_bytes = frame.id_bytes
    a, b = ident or here
    width = b + 1 - a
    for j, value in enumerate(id_bytes):                    # the identifier's bytes share its place evenly
        out.append(Event("B", value, a + j * width // len(id_bytes), max(a, a + (j + 1) * width // len(id_bytes) - 1), ""))
    out.append(Event("B", frame.dlc, *(dlc or here), ""))
    out += [Event("B", value, lo, hi, "") for value, (lo, hi) in zip(frame.data, data)]
    out.append(Event("M", frame.status, frame.end, frame.end, ""))
    return out


def events(level, spb_q8):
    """Events as the firmware lists them, per frame: "K" (value: bit 0 extended, bit 1 remote
    request), the identifier's bytes, the length code, the data bytes, "M" (value: bit 0 CRC right,
    bit 1 acknowledged, bit 2 stuff error). Nothing for a frame the record ends in."""
    done, _ = frames(level, spb_q8)
    return [e for frame in done for e in _frame_events(frame, _bit(spb_q8))]


def _packet(frame, bit, bit_rate, sample_point, complete=True):
    before, after = bit
    found = _frame_events(frame, bit)
    own = found[1:-1]
    status = frame.status if complete else CRC_OK | ACKED
    errors = ["stuff error"] if status & STUFF_ERROR else \
        ([] if status & CRC_OK else ["CRC bad"]) + ([] if status & ACKED else ["no ACK"])
    ident = f"{frame.ident:08X} (29 bit)" if frame.ext else f"{frame.ident:03X}"
    at = frame.at
    fields = [Span(own[0].start, own[len(frame.id_bytes) - 1].end + 1, f"ID {ident}")]
    if status & STUFF_ERROR:
        summary = f"ID {ident} · stuff error: six equal bits in a row"
        fields[0] = Span(fields[0].start, fields[0].end, f"ID {ident}?")       # the frame broke off: it may not be whole
        fields.append(Span(at["error"][0] - before, at["error"][0] + after, "Stuff error", True))
    else:
        dlc = own[len(frame.id_bytes)]
        fields.append(Span(dlc.start, dlc.end + 1, f"DLC {frame.dlc}"))
        if frame.data:
            fields.append(Span(own[-len(frame.data)].start, own[-1].end + 1, "Data"))
        if frame.rtr:
            summary = f"ID {ident} · RTR, asks for {count(frame.dlc, 'byte')}"
        elif frame.dlc:
            summary = f"ID {ident} · {count(len(frame.data), 'byte')}: {hex_bytes(frame.data)}"
        else:
            summary = f"ID {ident} · no data"
        if complete:
            crc_ok = bool(status & CRC_OK)
            fields.append(Span(at[CRC][0] - before, at[CRC][-1] + after, "CRC ok" if crc_ok else "CRC bad", not crc_ok))
            fields.append(Span(at[ACK][0] - before, at[ACK][0] + after, "ACK" if frame.acked else "no ACK", not frame.acked))
            if errors:
                summary += " · " + ", ".join(errors)
        else:
            summary += " · the record ends inside the frame"
    details = [("Identifier", f"{ident}{'' if frame.ext else ' (11 bit)'}{', remote request' if frame.rtr else ''}"),
               ("Length code", str(frame.dlc))]
    if complete and not status & STUFF_ERROR:
        details.append(("CRC", f"{frame.crc_rx:04X}, " + ("right" if status & CRC_OK else f"computed {frame.crc:04X}")))
        details.append(("Acknowledged", "yes" if frame.acked else "no"))
    details.append(("Bit rate", f"{bit_rate:,.0f} bit/s"))
    details.append(("Sample point", f"{sample_point:g} % of the bit"))
    return packet("CAN", "CAN", summary, frame.start, bytes(e.value for e in own), None, [(e.start, e.end) for e in own],
                  errors, fields, details, complete=complete, bit_rate=bit_rate)


def _runs(level, value):
    """(first, end) of every stretch of `value` whose start was seen (not the first of the record)."""
    level = np.asarray(level).astype(np.int8)
    edges = np.flatnonzero(np.diff(level)) + 1
    bounds = np.concatenate((edges, [len(level)]))
    return [(int(a), int(b)) for a, b in zip(bounds[:-1], bounds[1:]) if level[a] == value]


def _flags(level, spb):
    """(first sample, first sample after it, recessive samples behind it, delimiter all seen) of every
    dominant stretch that is a flag (module text)."""
    n = len(level)
    out = []
    recessive = dict(_runs(level, 1))
    for a, b in _runs(level, 0):
        if not FLAG_BITS[0] <= (b - a) / spb <= FLAG_BITS[1]:
            continue                                # longer: a line held low, or the wrong polarity
        if b >= n:
            out.append((a, b, 0, False))            # the record ends in it: a flag, or a line held low
            continue
        rest = recessive.get(b, b) - b
        whole = rest >= DELIMITER_BITS * spb
        if whole or b + rest >= n:
            out.append((a, b, rest, whole))
    return out


def _flag_packet(flag, frames_before, spb, bit, rate, numbers, n):
    """The packet of an error or overload flag; frames_before: the frames that started before it."""
    a, b, rest, whole = flag
    bits = (b - a) / spb
    where, overload, start = "on an idle bus", False, a
    if frames_before:
        last = frames_before[-1]
        number = numbers[id(last)]
        if last.status & STUFF_ERROR and a <= last.end + spb:
            where = f"inside packet {number}: what broke it off"
            start = max(a, last.end + bit[1])           # from where that packet ends: its stuff error
        else:
            later = (a - (last.end + bit[1])) / spb          # bits after the end of the ACK delimiter
            if not last.acked and later < 1.5:
                where = f"right after packet {number}: nobody acknowledged it (an ACK error)"
            elif later < 5.5:
                where = f"in the end of frame of packet {number}: a node found it wrong"
            elif later < 10.5:
                where, overload = f"after the end of frame of packet {number}", True
    word = "overload" if overload else "error"
    delimiter = min(b + int(round(8 * spb)), n)
    fields = [Span(start, b, f"{word.capitalize()} flag")]
    if b >= n:
        summary = f"{word} flag: {bits:.0f} bits dominant or more, and the record ends in it (or the line is held dominant)"
        seen = "not in the record"
    else:
        summary = f"{word} flag: {bits:.0f} bits dominant, then " + ("the delimiter" if whole else
                                                                      "the record ends in its delimiter")
        seen = f"{rest / spb:.1f} bits recessive" + ("" if whole else ", the record ends inside it")
        fields.append(Span(b, max(delimiter, b + 1), "Delimiter"))
    details = (("Flag", f"{bits:.1f} bits dominant: 6 from one node, up to 12 when others join in"), ("Where", where),
               ("Delimiter", seen), ("Bit rate", f"{rate:,.0f} bit/s"))
    return packet("CAN", f"CAN {word} frame", summary, start, b"", (), (), () if overload else ("error frame",), fields,
                  details, complete=whole, bit_rate=rate)


def decode_can(samples, sample_rate, bit_rate=None, inverted=False, differential=False, sample_point=SAMPLE_POINT):
    """The CAN frames of a record (module text). Raises BadSamples, NoLevels, NoBitRate (no bit
    rate given and too few edges to measure one), UnsupportedRate (fewer than 2.5 samples per bit),
    or ValueError for a sample point outside 50 to 90 %."""
    if not 50 <= sample_point <= 90:
        raise ValueError(f"CAN sample point {sample_point!r} %: 50 to 90")
    x = logic.as_codes(samples)
    threshold, band = logic.find_threshold(x, differential)
    plain = logic.slice_levels(x, threshold, band)
    spb = logic.samples_per_bit(1 - plain if inverted else plain, sample_rate, bit_rate)
    spb_q8 = int(round(spb * 256))
    level = logic.slice_levels(x, threshold, band, max(spb_q8 >> 10, 1))        # pulses under a quarter bit are dropped
    level = 1 - level if inverted else level
    done, cut = frames(level, spb_q8, sample_point)
    bit = _bit(spb_q8, sample_point)
    rate = sample_rate / spb
    flags = _flags(level, spb)
    starts = {a for a, _, _, _ in flags}
    done = [frame for frame in done if frame.start not in starts]       # a "frame" that is a flag is the flag
    listed = [(frame.start, frame) for frame in done]
    if cut is not None and cut.field > DLC and cut.start not in starts:
        cut.end = len(x) - 1
        listed.append((cut.start, cut))
    listed += [(flag[0], flag) for flag in flags]
    listed.sort(key=lambda item: item[0])
    numbers = {id(item): k for k, (_, item) in enumerate(listed, start=1)}
    out = []
    for _, item in listed:
        if isinstance(item, tuple):
            before = [f for f in done if f.start < item[0]]
            out.append(_flag_packet(item, before, spb, bit, rate, numbers, len(x)))
        else:
            out.append(_packet(item, bit, rate, sample_point, complete=item is not cut))
    return out
