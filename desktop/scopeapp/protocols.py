"""The protocols other than DMX / RDM on a capture: UART, Modbus RTU, LIN, I2C, SPI, CAN, WS2812, NEC
infrared.

scopedecode reads them (scopedecode.decode_protocol); this module is what scopeapp.decoding,
measure and rows are for DMX, in one place, so that the same views show the result:

    analyse(capture, settings)      the analysis.Analysis of a capture read as settings.protocol

    decode(capture, settings)       a decoding.Decoded whose packets carry scopedecode.ProtoPackets
    measure(capture, decoded)       a measure.CaptureMeasure: per packet its errors as Problems and
                                    the levels of the wires. No limit is judged: the DMX and RDM
                                    limits do not apply, and there are none here for the others
    packet_row / detail / lane      the table row, the detail and the boxes under the waveform

What the settings mean per protocol (`uses` tells which ones a protocol has):

    signal     UART, Modbus, LIN, CAN, WS2812, NEC: A - B, A (CH1) or B (CH2), as for DMX
    clock      I2C, SPI: which channel is the clock - "A": clock on CH1 and data on CH2 (the
               scope's wiring), "B": the other way round
    baud       UART, Modbus, LIN, CAN: bits per second; 0 measures it from the capture
    format     UART: data bits 5-9, parity N E O M S, stop bits 1 or 2 (8N1 ... 9S2; the scope's six
               first, the others in a list per size); Modbus (its own setting, `modbus_format`): auto,
               8E1, 8O1, 8N2, 8N1 - `formats` and `format_key` say which
    order      UART, SPI: the data bit sent first, LSB or MSB (each its own setting: `bit_order`,
               `spi_order`; `order_key` says which)
    spi_mode   SPI: 0-3; spi_bits: the word size, 4-16
    sample_point  CAN: where in the bit it is read, 50 to 87.5 % (75 unless set)
    polarity   normal, inverted (a line that idles low; a CAN signal whose dominant level is high;
               an infrared receiver that is high during a burst), or auto. Auto for UART, Modbus and
               LIN is the scope's rule: the usual polarity first, and when that gives a byte with an
               error, or no good byte, the other one - the one with the better score stays. For
               CAN, WS2812 and NEC it is: inverted only when normal finds no packet at all.

In the statistics and in the RDM lists these packets do not appear: every one has the role
"fragment" there, which those count nothing for. The hunt sees their errors: framing, parity, a
partial byte or word, a stuff error, a CAN error frame and a Modbus frame too short as "framing",
a wrong CRC, checksum or check byte as "checksum", and a NACK (I2C) or a frame nobody acknowledged
(CAN) as a NACK. A Modbus exception is a NACK as well, but no error: like an RDM NACK it is an
answer. Bytes in doubt (read before a UART line was in sync, a WS2812 pulse between a 0 and a 1)
make a row "unsure", never an error.
"""
from dataclasses import dataclass

import numpy as np

import scopedecode
from scopedecode import ByteFlag

from . import decoding, units
from . import measure as measuring
from . import rows as rowing
from . import slots as slotting
from .analysis import Analysis

PROTOCOLS = (("dmx", "DMX / RDM"), ("uart", "UART"), ("modbus", "Modbus RTU"), ("lin", "LIN"), ("i2c", "I2C"),
             ("spi", "SPI"), ("can", "CAN"), ("ws2812", "WS2812"), ("nec", "NEC IR"))
NAMES = dict(PROTOCOLS)
BAUDS = (0, 9600, 19200, 38400, 57600, 115200, 125000, 250000, 500000, 1000000)       # the scope's list; 0 = auto
FORMATS = scopedecode.uart.ALL_FORMATS
SPI_MODES = ((0, "0 · low, rising"), (1, "1 · low, falling"), (2, "2 · high, falling"),
             (3, "3 · high, rising"))      # the level the clock rests at, the edge that takes a bit
SPI_BITS = tuple((n, f"{n} bit") for n in scopedecode.spi.WORD_SIZES)
ORDERS = (("lsb", "LSB first"), ("msb", "MSB first"))
SAMPLE_POINTS = tuple((p, f"{p:g} %") for p in (50.0, 62.5, 70.0, 75.0, 80.0, 87.5))
MODBUS_FORMATS = ("auto",) + scopedecode.modbus.FORMATS
UART_FAMILY = ("uart", "modbus", "lin")         # bytes read as UART characters: scored by their errors
CLOCKS = (("A", "CH1 clock · CH2 data"), ("B", "CH2 clock · CH1 data"))
WIRES = {"i2c": ("SCL", "SDA"), "spi": ("clock", "MOSI")}
_USES = {"dmx": ("signal", "polarity"), "uart": ("signal", "baud", "format", "order", "polarity"),
         "modbus": ("signal", "baud", "format", "polarity"),
         "lin": ("signal", "baud", "polarity"), "i2c": ("clock",), "spi": ("clock", "spi_mode", "spi_bits", "order"),
         "can": ("signal", "baud", "sample_point", "polarity"), "ws2812": ("signal", "polarity"), "nec": ("signal", "polarity")}
NEC_FRAME_SECONDS = 0.068
ERROR_CODES = {"framing error": "framing", "parity error": "framing", "partial byte": "framing", "partial word": "framing",
               "too short": "framing", "stuff error": "framing", "error frame": "framing",
               "CRC bad": "checksum", "checksum bad": "checksum", "check byte bad": "checksum", "ID parity bad": "checksum",
               "NACK": "nack", "no ACK": "nack"}
BAD_FLAGS = (ByteFlag.FRAMING_ERROR, ByteFlag.PARITY_ERROR, ByteFlag.PARTIAL)


def uses(protocol):
    """The settings a protocol has, of signal, clock, baud, format, polarity."""
    return _USES[protocol]


def baud_text(baud):
    return "Auto" if not baud else str(int(baud))


def formats(protocol):
    """The Format list of a protocol: (value, text) pairs; for UART the formats past the scope's six
    also say the list they belong in: (value, text, True, `9 data bits`)."""
    if protocol == "modbus":
        return tuple((f, "Auto" if f == "auto" else f) for f in MODBUS_FORMATS)
    return tuple((f, f) if f in scopedecode.UART_FORMATS else (f, f, True, f"{f[0]} data bits") for f in FORMATS)


def order_key(protocol):
    """The field of DecoderSettings that holds the bit order of the protocol."""
    return "spi_order" if protocol == "spi" else "bit_order"


def format_key(protocol):
    """The field of DecoderSettings that holds the protocol's format."""
    return "modbus_format" if protocol == "modbus" else "format"


def format_of(settings):
    """The format the decoder is set to for its protocol; one the protocol does not take is its first."""
    value = getattr(settings, format_key(settings.protocol))
    allowed = [option[0] for option in formats(settings.protocol)]
    return value if value in allowed else allowed[0]


def summary(settings):
    """The decoder settings in a line, for the folded Decoder section: `UART · A − B · 115200 8N1`."""
    protocol = settings.protocol
    if protocol == "dmx":
        return f"DMX / RDM · {_short(settings.signal)} · 250000"
    parts = [NAMES[protocol]]
    has = uses(protocol)
    if "clock" in has:
        parts.append("clock CH1" if settings.clock == "A" else "clock CH2")
    if "spi_mode" in has:
        parts.append(f"mode {settings.spi_mode}, {settings.spi_bits} bit" + (", LSB first" if settings.spi_order == "lsb" else ""))
    if "signal" in has:
        parts.append(_short(settings.signal))
    if "baud" in has:
        fmt = format_of(settings) if "format" in has else ""
        if fmt == "auto":
            parts += [baud_text(settings.baud).lower(), "format auto"]
        else:
            msb = " MSB first" if "order" in has and settings.bit_order == "msb" else ""
            parts.append(baud_text(settings.baud).lower() + (f" {fmt}{msb}" if fmt else ""))
    if "sample_point" in has and settings.sample_point != scopedecode.can.SAMPLE_POINT:
        parts.append(f"sample point {settings.sample_point:g} %")
    return " · ".join(parts)


def _short(signal):
    return {"A-B": "A − B", "A": "A", "B": "B"}[signal]


# ---- decode ----

def _score(packets):
    """The scope's measure of a UART reading: a good byte counts 1, a byte with an error -4096."""
    bad = sum(flag in BAD_FLAGS for p in packets for flag in p.flags)
    return sum(len(p.data) for p in packets) - 4097 * bad


def _one_wire(protocol, codes, rate, settings, differential):
    """(packets, inverted, error) for a protocol on one wire, with the polarity rule of the module text."""
    options = {"differential": differential} if protocol in UART_FAMILY + ("can",) else {}
    if protocol in UART_FAMILY:
        options["baud"] = settings.baud or None
    if protocol in ("uart", "modbus"):
        options["fmt"] = format_of(settings)
    if protocol == "uart":
        options["msb_first"] = settings.bit_order == "msb"
    if protocol == "can":
        options["bit_rate"] = settings.baud or None
        options["sample_point"] = settings.sample_point
    first = settings.polarity == "inverted"
    results, error = {}, None
    for inverted in ((first, not first) if settings.polarity == "auto" else (first,)):
        try:
            results[inverted] = scopedecode.decode_protocol(protocol, codes, rate, inverted=inverted, **options)
        except scopedecode.DecodeError as e:
            error = error or str(e)
            continue
        found = results[inverted]
        if protocol in UART_FAMILY:
            if found and _score(found) > 0:
                break
        elif found:
            break
    if not results:
        return [], first, error
    if protocol in UART_FAMILY:
        best = max(results, key=lambda inv: (_score(results[inv]) if results[inv] else -10 ** 9, inv == first))
    else:
        best = max(results, key=lambda inv: (bool(results[inv]), inv == first))
    return results[best], best, None


def decode(capture, settings):
    """Decode one capture as settings.protocol. Never raises for a record that cannot be decoded:
    `error` says why."""
    protocol = settings.protocol
    if protocol not in scopedecode.PROTOCOL_NAMES:
        raise ValueError(f"protocol {protocol!r}")
    rate = capture.sample_rate
    if protocol in scopedecode.TWO_WIRE:
        clock, data = (1, 2) if settings.clock == "A" else (2, 1)
        names = WIRES[protocol]
        out = decoding.Decoded(asked="A", signal="A" if clock == 1 else "B", inverted=False, sample_rate=rate,
                               protocol=protocol, decoder=protocol)
        for channel, name in ((clock, names[0]), (data, names[1])):
            if capture.codes(channel) is None or not capture.channels[channel - 1].on:
                out.error = f"{NAMES[protocol]} reads two wires: {name} on CH{channel} was not captured"
                return out
        out.codes = capture.codes(clock)[:capture.valid].astype(np.int64)
        out.volts_per_code = capture.channels[clock - 1].volts_per_code
        options = dict(mode=settings.spi_mode, bits=settings.spi_bits,
                       msb_first=settings.spi_order != "lsb") if protocol == "spi" else {}
        try:
            found = scopedecode.decode_protocol(protocol, capture.codes(clock)[:capture.valid], rate,
                                                second=capture.codes(data)[:capture.valid], **options)
        except scopedecode.DecodeError as e:
            flat = [f"{name} (CH{channel})" for channel, name in ((clock, names[0]), (data, names[1]))
                    if not capture.has_signal(channel)]
            out.error = f"{' and '.join(flat)} show{'s' if len(flat) == 1 else ''} no signal" if flat else str(e)
            return out
        out.packets = decoding.located(found)
        return out
    codes, vpc, used, note = decoding.signal_codes(capture, settings.signal)
    out = decoding.Decoded(asked=settings.signal, signal=used, inverted=settings.polarity == "inverted", sample_rate=rate,
                           codes=codes, volts_per_code=vpc, note=note, protocol=protocol, decoder=protocol)
    if codes is None:
        out.error = note
        return out
    found, out.inverted, out.error = _one_wire(protocol, codes, rate, settings, used == "A-B")
    out.packets = decoding.located(found)
    rates = [p.bit_rate for p in found if p.bit_rate]
    if rates:
        out.bit_rate = rates[0]
        if "baud" in uses(protocol) and not settings.baud:
            measured = f"bit rate measured: {_rounded(out.bit_rate)} bit/s"
            others = next((p.other_rates for p in found if p.other_rates), ())
            if others:                      # another rate reads it as well (scopedecode.uart.harmonic_read)
                measured += f" · unsure: {' and '.join(_rounded(r) for r in others)} read it without an error too"
            out.note = f"{out.note} · {measured}" if out.note else measured
    if protocol == "nec" and not found and out.error is None and capture.duration < NEC_FRAME_SECONDS:
        out.error = (f"A NEC frame takes {NEC_FRAME_SECONDS * 1000:.0f} ms and this record is {units.seconds(capture.duration)} "
                     "long: use a slower time base (10 ms/div holds 160 ms)")
    return out


def _rounded(rate):
    return units.thousands(round(rate, -1 if rate >= 2000 else 0))


# ---- measure ----

@dataclass
class ProtocolMeasure(measuring.PacketMeasure):
    """The PacketMeasure of a packet of another protocol: its errors as problems, the levels of the
    wires, and nothing of what only DMX and RDM have."""
    nack: bool = False                      # not acknowledged, and that is an error (I2C), or nobody acknowledged (CAN);
    #                                         or a Modbus exception, which is no error

    @property
    def is_nack(self):
        return self.nack


def measure(capture, decoded):
    """Every packet of `decoded` with its errors and levels (module text)."""
    va, vb = (capture.volts(1) if capture.has_a else None), (capture.volts(2) if capture.has_b else None)
    n = capture.valid
    pair = decoded.signal == "A-B"          # only then is A - B a quantity of this bus

    def levels(lo, hi):
        found = measuring._levels(va, vb, lo, hi)
        if not pair:
            found.diff_mark = found.diff_space = found.common = None
        return found

    out = []
    for p in decoded.packets:
        packet = p.packet
        m = ProtocolMeasure(p.index, "fragment", "", break_us=packet.break_us, mab_us=packet.mab_us)
        m.problems = [measuring.Problem(ERROR_CODES.get(text, "framing"), text) for text in packet.errors]
        m.nack = any(q.code == "nack" for q in m.problems) or getattr(packet, "refused", False)
        m.bit_rate = packet.bit_rate
        m.levels = levels(max(p.start, 0), min(p.end + 1, n))
        out.append(m)
    spans = [(max(p.start, 0), min(p.end + 1, n)) for p in decoded.packets if p.end > p.start]
    overall = measuring.Levels()
    if spans:
        index = np.concatenate([np.arange(lo, hi) for lo, hi in spans])
        overall = measuring._levels(None if va is None else va[index], None if vb is None else vb[index], 0, len(index))
        if not pair:
            overall.diff_mark = overall.diff_space = overall.common = None
    return measuring.CaptureMeasure(out, measuring.IdleLevels(), overall, 1e6 / decoded.sample_rate, 0)


# ---- rows, detail, boxes ----

def _rate_text(packet):
    return "" if not packet.bit_rate else f"{units.thousands(round(packet.bit_rate, -1 if packet.bit_rate >= 2000 else 0))} bit/s"


def _check(packet):
    """(state, check) of a packet: its errors; else bytes in doubt (read before the line was in sync,
    a WS2812 pulse between 0 and 1); else cut off; else ok."""
    unsure = sum(flag is ByteFlag.UNCERTAIN for flag in packet.flags)
    if packet.errors:
        return rowing.BAD, ", ".join(packet.errors)
    if unsure:
        return rowing.PART, f"{unsure} byte{'' if unsure == 1 else 's'} unsure"
    if not packet.complete:
        return rowing.PART, "cut off"
    return rowing.OK, "ok"


def packet_row(decoded, p, m):
    packet = p.packet
    state, check = _check(packet)
    measured = f"break {units.micros(packet.break_us)}" if packet.break_us is not None else _rate_text(packet)
    return rowing.PacketRow(p.index, units.millis(decoded.time_of(p.start)), state, check, packet.title, "other", "",
                            packet.summary, packet.summary, measured, is_error=m.is_error, is_nack=m.is_nack,
                            start=p.start, end=p.end)


def _bad_byte(packet, k):
    flag = packet.flags[k]
    return flag in BAD_FLAGS or (flag is ByteFlag.NACK and "NACK" in packet.errors and
                                 not (packet.title == "I2C read" and k == len(packet.data) - 1 and k))


def _hex(packet, limit=42):
    out = []
    values = scopedecode.protocol.values(packet)
    for k in range(min(len(values), limit)):
        unsure = packet.flags[k] is ByteFlag.UNCERTAIN
        role = "bad" if _bad_byte(packet, k) else "doubt" if unsure else             "header" if k == 0 and packet.protocol in ("I2C", "LIN") else "bright"
        text = scopedecode.protocol.value_text(packet, values[k]) + ("?" if unsure else "")
        if out and out[-1][1] == role:
            out[-1] = (out[-1][0] + " " + text, role)
        else:
            out.append((text, role))
    if len(packet.data) > limit:
        out.append((f"… {len(packet.data) - limit} more", "plain"))
    return out


def detail(decoded, measured, index):
    p, m = decoded.packets[index - 1], measured.packets[index - 1]
    packet = p.packet
    fields = [("Content", packet.summary)] + list(packet.details)
    fields.append(("Bytes", f"{len(packet.data)}" + ("" if packet.complete else ", the record ends inside")))
    if packet.break_us is not None:
        fields.append(("Timing", f"break {units.micros(packet.break_us)} · mark {units.micros(packet.mab_us)}"))
    fields.append(("Levels", rowing._levels_text(m.levels)))
    state, check = _check(packet)
    return rowing.Detail(f"Packet {index} · {packet.title}", check, state, fields, _hex(packet))


def lane(decoded, measured):
    """The boxes for one capture: a box per byte (and for a break), the named parts, a box per packet."""
    out = rowing.Lane()
    widths = []
    for p in decoded.packets:
        packet = p.packet
        style = "bad" if packet.errors else "mark"
        out.packets.append(rowing.Box(p.start, p.end + 1, f"{packet.title} · {packet.summary}", style, p.index))
        if p.break_span is not None and p.bytes:
            out.bytes.append(rowing.Box(p.break_span[0], p.break_span[1], "Break", "mark", p.index))
            out.bytes.append(rowing.Box(p.break_span[1], p.bytes[0].start, "Mark", "mark", p.index))
        for k, b in enumerate(p.bytes):
            unsure = b.flag is ByteFlag.UNCERTAIN
            text = scopedecode.protocol.value_text(packet, b.value) + (" N" if b.flag is ByteFlag.NACK else "?" if unsure else "")
            style = "bad" if _bad_byte(packet, k) else "doubt" if unsure else "byte"
            out.bytes.append(rowing.Box(b.start, b.end + 1, text, style, p.index))
            widths.append(b.end + 1 - b.start)
        for span in packet.fields:
            out.fields.append(rowing.Box(span.start, span.end, span.text, "bad" if span.bad else "mark", p.index))
    if widths:
        out.slot = float(np.median(widths)) / decoded.sample_rate
    return out


def capture_rows(decoded, measured):
    return [packet_row(decoded, p, m) for p, m in zip(decoded.packets, measured.packets)]


def analyse(capture, settings):
    """Decode a capture as settings.protocol and lay the result out for the views. The DMX page and
    the RDM lists have nothing to show for it, and say so."""
    decoded = decode(capture, settings)
    measured = measure(capture, decoded)
    name = NAMES[settings.protocol]
    no_slots = slotting.SlotView(lines=[f"The decoder is set to {name}: this page shows the slots of DMX frames only."])
    return Analysis(decoded, measured, capture_rows(decoded, measured), lane(decoded, measured), no_slots, [])
