"""scopedecode on a capture, with what the views need on top: which signal, which polarity.

`decode_capture(capture, signal, polarity)` returns a Decoded:

    signal     "A-B" (CH1 - CH2), "A" (CH1) or "B" (CH2). When the other wire is missing or flat,
               A-B falls back to the wire that has a signal and says so in `note`.
    polarity   "normal", "inverted", or "auto": the usual one first (inverted for B alone), and if
               that gives framing errors or no packet, the other one; the one with more good bytes
               wins (the rule of the scope's own decoder).

What is decoded for A-B is half the difference, (A - B) / 2, as codes: on a balanced bus that is
the single-wire swing with the common mode gone, it always fits 8 bits, and the levels of two
drivers stay as close together as they are on one wire.

The decoding itself is scopedecode.decode_senders(): a bus has more than one sender, each at its
own levels, and that entry point copes with it (see scopedecode.senders). Its packets say where
their break and bytes lie; DecodedPacket only numbers them and hands those positions on in the
form the measurements and the views use. A packet that scopedecode found in a stretch decoded on
its own is marked `second_pass`.

One thing is added here, with scopedecode's own decode: the reply to an RDM DISC_UNIQUE_BRANCH has
no break, so scopedecode - which keeps only packets with a break from a stretch it decodes apart -
can pass it over. Behind such a request (complete, checksum right, nothing read behind it) the
quiet stretch is decoded on its own, and eight or more bytes found there come in as a packet with
no break in front (`discovery_replies`).
"""
from dataclasses import dataclass, field
from typing import Optional, Tuple

import numpy as np

import scopedecode
from scopedecode import ByteFlag

SIGNALS = ("A-B", "A", "B")
POLARITIES = ("auto", "normal", "inverted")
SIGNAL_NAMES = {"A-B": "A − B (CH1 − CH2)", "A": "A (CH1)", "B": "B (CH2)"}


@dataclass
class DecoderSettings:
    """What the user chose in the Decoder section (settings of this program, not of the scope).
    The fields after `polarity` are for the protocols other than DMX / RDM (scopeapp.protocols says
    which of them a protocol has)."""
    signal: str = "A-B"
    polarity: str = "auto"
    protocol: str = "dmx"       # dmx, uart, modbus, lin, i2c, spi, can, ws2812, nec
    baud: int = 0               # UART, Modbus, LIN, CAN: bits per second; 0 = measured from the capture
    format: str = "8N1"         # UART: data bits, parity, stop bits
    clock: str = "A"            # I2C, SPI: the channel with the clock - "A" (CH1; data on CH2) or "B" (CH2; data on CH1)
    modbus_format: str = "auto"     # Modbus RTU: auto (found by the CRC), 8E1, 8O1, 8N2, 8N1
    bit_order: str = "lsb"      # UART: "lsb" (the usual) or "msb" - the data bit sent first
    spi_mode: int = 0           # SPI: 0-3 (CPOL = mode >> 1, CPHA = mode & 1)
    spi_bits: int = 8           # SPI: the word size, 4-16
    spi_order: str = "msb"      # SPI: "msb" (the usual) or "lsb" - the data bit sent first
    sample_point: float = 75.0  # CAN: where a bit is read, per cent of the bit (50 to 90)


@dataclass(frozen=True)
class ByteMark:
    start: int                  # first sample of its start bit
    end: int                    # last sample of its second stop bit
    value: int
    flag: ByteFlag


@dataclass(frozen=True)
class DecodedPacket:
    index: int                              # 1, 2, ... in the capture
    packet: scopedecode.Packet
    bytes: Tuple[ByteMark, ...]             # one per byte of the packet
    break_span: Optional[Tuple[int, int]]   # samples of the break: first low sample, first mark sample
    end: int                                # last sample of the last byte
    second_pass: bool = False

    @property
    def start(self):
        return self.packet.start

    @property
    def mab_span(self):
        if self.break_span is None or not self.bytes:
            return None
        return self.break_span[1], self.bytes[0].start


@dataclass
class Decoded:
    asked: str                      # the signal that was asked for
    signal: str                     # the signal that was decoded
    inverted: bool
    sample_rate: float
    samples_per_bit: int = 0
    decoder: str = ""
    codes: Optional[np.ndarray] = None      # what was decoded (whole numbers, as recorded: not flipped)
    volts_per_code: float = 0.0
    packets: list = field(default_factory=list)
    error: Optional[str] = None     # why nothing could be decoded
    note: Optional[str] = None      # a fallback that was taken
    protocol: str = "dmx"           # what it was read as (DecoderSettings.protocol). For another protocol than DMX
    #                                 the packets carry scopedecode.ProtoPackets, samples_per_bit stays 0, and
    bit_rate: Optional[float] = None    # is the bit rate it was read at, where the protocol has one
    settings: Optional[object] = None   # the DecoderSettings it was read with (analysis.analyse sets it)

    def time_of(self, sample):
        return sample / self.sample_rate


def signal_codes(capture, signal):
    """(codes, volts per code, signal actually used, note) for a capture; codes is None when there
    is nothing to decode."""
    a_ok, b_ok = capture.has_signal(1), capture.has_signal(2)
    note = None
    if signal == "A-B" and not (a_ok and b_ok):
        if a_ok:
            signal, note = "A", "B (CH2) shows no signal: decoding A (CH1) alone"
        elif b_ok:
            signal, note = "B", "A (CH1) shows no signal: decoding B (CH2) alone"
        else:
            return None, 0.0, signal, "neither channel shows a signal"
    if signal == "A-B":
        unit = max(capture.channels[0].volts_per_code, capture.channels[1].volts_per_code)
        half = (capture.volts(1) - capture.volts(2)) / (2 * unit)
        return np.clip(np.rint(half), -128, 127).astype(np.int64), 2 * unit, signal, note
    channel = 1 if signal == "A" else 2
    if not capture.has_signal(channel):
        return None, 0.0, signal, f"{SIGNAL_NAMES[signal]} shows no signal"
    return (capture.codes(channel)[:capture.valid].astype(np.int64), capture.channels[channel - 1].volts_per_code,
            signal, note)


def located(packets):
    """scopedecode's packets as DecodedPacket, numbered 1, 2, ... in the order they appear. A packet
    with words (9-bit UART, SPI words other than 8 bits) has a ByteMark per word, its value whole."""
    out = []
    for k, packet in enumerate(packets):
        marks = tuple(ByteMark(first, last, value, flag)
                      for (first, last), value, flag in zip(packet.spans, scopedecode.protocol.values(packet), packet.flags))
        out.append(DecodedPacket(k + 1, packet, marks, packet.break_span, packet.end, packet.local))
    return out


BRANCH_WINDOW = 0.006              # seconds behind a DISC_UNIQUE_BRANCH in which its reply is looked for
BRANCH_LEAST = 8                   # bytes: fewer than this is noise, not a discovery reply


def discovery_replies(codes, sample_rate, inverted, found):
    """`found` (scopedecode's packets, in order) with the break-less replies to DISC_UNIQUE_BRANCH
    that the decode passed over (module text)."""
    extra = []
    for k, packet in enumerate(found):
        header = packet.rdm
        if header is None or header.command_class != 0x10 or header.pid != 0x0001 or not header.checksum_ok \
                or packet.trailing:
            continue
        lo = packet.end + 1
        hi = min(found[k + 1].start if k + 1 < len(found) else len(codes), lo + int(BRANCH_WINDOW * sample_rate))
        part = codes[lo:hi]
        if hi - lo < 100 or int(part.max()) - int(part.min()) < 16:
            continue
        try:
            more = scopedecode.decode(part, sample_rate, inverted)
        except scopedecode.DecodeError:
            continue
        extra += [p.moved(lo, True) for p in more if p.kind is scopedecode.PacketKind.NO_BREAK and len(p.data) >= BRANCH_LEAST]
    return sorted(list(found) + extra, key=lambda p: p.start) if extra else found


def decode_capture(capture, signal="A-B", polarity="auto"):
    """Decode one capture. Never raises for a record that cannot be decoded: `error` says why."""
    if signal not in SIGNALS or polarity not in POLARITIES:
        raise ValueError(f"signal {signal!r} / polarity {polarity!r}")
    codes, vpc, used, note = signal_codes(capture, signal)
    out = Decoded(asked=signal, signal=used, inverted=polarity == "inverted" or (polarity == "auto" and used == "B"),
                  sample_rate=capture.sample_rate, codes=codes, volts_per_code=vpc, note=note)
    if codes is None:
        out.error = note
        return out
    try:
        out.decoder, out.samples_per_bit = scopedecode.decoder_for(capture.sample_rate)
    except scopedecode.UnsupportedRate as e:
        out.error = str(e)
        return out
    results = {}
    for inverted in ([out.inverted, not out.inverted] if polarity == "auto" else [out.inverted]):
        try:
            found = scopedecode.decode_senders(codes, capture.sample_rate, inverted)
            results[inverted] = located(discovery_replies(codes, capture.sample_rate, inverted, found))
        except scopedecode.DecodeError as e:
            results[inverted] = None
            out.error = str(e)
        if results[inverted] is not None and not scopedecode.doubtful([p.packet for p in results[inverted]]):
            break
    usable = {inv: found for inv, found in results.items() if found is not None}
    if not usable:
        return out
    best = max(usable, key=lambda inv: (scopedecode.good_bytes([p.packet for p in usable[inv]]), inv == out.inverted))
    out.inverted, out.packets, out.error = best, usable[best], None
    return out
