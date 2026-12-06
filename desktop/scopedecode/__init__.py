"""scopedecode: DMX512 / RDM packets from a record of the scope's samples, decoded on the PC.

No GUI, no USB: numpy arrays in, dataclasses out.

    import scopedecode
    packets = scopedecode.decode(samples, sample_rate)              # samples: the raw signed 8-bit codes
    packets = scopedecode.decode(samples, sample_rate, inverted=True)     # a line that rests low
    for p in packets:
        p.kind            # PacketKind.DMX (start code 0), RDM (0xCC), OTHER, NO_BREAK (no break in front)
        p.start           # index of its first sample
        p.break_us, p.mab_us
        p.data, p.flags   # the bytes, and per byte ByteFlag.OK / UNCERTAIN / FRAMING_ERROR
        p.complete        # False: the record ends inside it
        p.rdm             # RdmHeader (source, destination, command, pid, parameter_data, checksum_ok, ...)
        p.break_span      # where it is, as sample indexes: (first low sample of the break, first sample of the
        p.mab_span        #   mark after it), (that sample, first sample of the first start bit),
        p.spans           #   and per byte (first sample of its start bit, last sample of its 2nd stop bit)
        p.end             # the last sample of its last byte

A record with more than one sender (an RS-485 bus: a controller and responders, each at its own
levels), or a trace that happens to sit badly in the 4-code bins of the level search, can cost
decode() a packet, because it finds one set of levels for the whole record. For those:

    packets = scopedecode.decode_senders(samples, sample_rate)      # same arguments, same result type;
                                                                    # p.local: found in a stretch decoded on its own

It tries doubtful readings again half a bin away, decodes what no packet covers on its own, and
decodes a bus with an idle level burst by burst. What that reaches, and what it does not, is in
`senders`. `good_bytes(packets)` and `doubtful(packets)` are its two measures of a reading; a
caller that has to choose a polarity can use the same.

The bit rate is fixed at 250 000. The decoder follows from the samples per bit, sample rate / 250 000
(`decoder_for` tells which):

    4 or a higher whole number   "reference"   the full-rate decoder (1 MSa/s and faster on this scope)
    2                            "amp2"        500 kSa/s: good enough for a long window; doubtful bytes are flagged
    1                            "mid1"        250 kSa/s: a clean, crystal-timed DMX source only; not for RDM replies

What each needs and how it did on real captures is in `decoders` and in analysis/low_rate_decode.md.
Everything else is an error, never a guess: UnsupportedRate (3 samples per bit, 2.5, less than 1,
...), NoLevels (the samples do not show two signal levels: a flat line, or too small on the
screen), BadSamples (not a row of 8-bit codes). All are DecodeError, a ValueError.

The caller knows two things this package cannot find out:
  - the polarity. Mark must be the high level; say inverted=True for a line that rests low (the
    scope's generator output, a probe on the B wire). The wrong choice gives packets full of
    framing errors, not an error.
  - where the record stops being valid. A record read from the scope with both channels has a few
    samples at its end that do not continue the signal (the experiment cut 32, TAIL_SAMPLES): cut
    them off first, or the last byte may be read from them.

The decoders are those of experiments/low_rate/lowrate.py, ported unchanged; the tests compare
every event with that file on its device captures.

The other protocols the scope's firmware decodes (fw/proto.c, fw/decoder.c) are here as well, each
with a function of its own that returns ProtoPackets - a Packet (bytes, a flag and a span per byte,
complete or not) with `protocol`, `title`, `summary`, `errors`, `fields` and `details` on top:

    decode_uart(samples, sample_rate, baud=None, fmt="8N1", inverted=False,     RS-232 / RS-485 bytes; any of
                msb_first=False)                                            5-9 data bits, N E O M S, 1-2 stop
    decode_modbus(samples, sample_rate, baud=None, fmt="auto", inverted=False)  Modbus RTU frames (RS-485)
    decode_lin(samples, sample_rate, baud=None, inverted=False)                 LIN frames
    decode_i2c(scl, sda, sample_rate)                                           I2C transfers, 7 and 10 bit
    decode_spi(clock, data, sample_rate, mode=0, bits=8, msb_first=True)        SPI frames, modes 0-3
    decode_can(samples, sample_rate, bit_rate=None, inverted=False,             CAN frames, 11 and 29 bit;
               sample_point=75)                                             error and overload frames
    decode_ws2812(samples, sample_rate, inverted=False)                         WS2812 colour bytes
    decode_nec(samples, sample_rate, inverted=False)                            NEC infrared codes
    decode_protocol(name, samples, sample_rate, second=None, **options)         any of them, by name

A bit rate of None is measured from the record (UART, Modbus and LIN also try half and a third of
it: the packets' `other_rates` say when another rate reads as well). They raise the same errors as decode(), and
NoBitRate when a bit rate cannot be measured; a sample rate too low for the protocol is an
UnsupportedRate, never a guess. What each one reads and how is in its module (`uart`, `modbus`,
`i2c`, `spi`, `can`, `ws2812`, `nec`; `logic` for levels and bit time, `protocol` for the packet).
They were tried on computed signals only - the ones the firmware's host tests use - not on a real
bus. Modbus RTU is the app's own: the scope's firmware does not decode it.
"""
from . import can, core, decoders, i2c, levels, logic, modbus, nec, packets, protocol, senders, spi, uart, ws2812
from .can import decode_can
from .core import BIT_RATE, RATE_TOLERANCE, BadSamples, DecodeError, NoBitRate, NoLevels, UnsupportedRate, decoder_for
from .i2c import decode_i2c
from .modbus import decode_modbus
from .nec import decode_nec
from .packets import ByteFlag, Packet, PacketKind, RdmHeader
from .protocol import ProtoPacket, Span
from .senders import bursts, decode_senders, doubtful, good_bytes
from .spi import decode_spi
from .uart import FORMATS as UART_FORMATS
from .uart import decode_lin, decode_uart
from .ws2812 import decode_ws2812

__all__ = ["decode", "decode_senders", "decoder_for", "good_bytes", "doubtful", "bursts", "Packet", "PacketKind",
           "ByteFlag", "RdmHeader", "DecodeError", "UnsupportedRate", "NoLevels", "BadSamples", "BIT_RATE",
           "TAIL_SAMPLES", "core", "decoders", "levels", "packets", "senders",
           "decode_uart", "decode_modbus", "decode_lin", "decode_i2c", "decode_spi", "decode_can", "decode_ws2812",
           "decode_nec",
           "decode_protocol", "PROTOCOL_NAMES", "TWO_WIRE", "UART_FORMATS", "ProtoPacket", "Span", "NoBitRate",
           "logic", "protocol", "uart", "modbus", "i2c", "spi", "can", "ws2812", "nec"]

TAIL_SAMPLES = 32           # samples the experiment cut from the end of a two-channel record (see above)


def decode(samples, sample_rate, inverted=False):
    """The packets in one record: a list of Packet, in the order they appear (empty if there is none).

    samples      the record's signed 8-bit codes, one per sample (numpy int8 as read from the scope,
                 or any whole-number array within -128..127). Not changed.
    sample_rate  samples per second; it picks the decoder (see decoder_for)
    inverted     True for a line whose mark is the low level: the samples are flipped first (-128
                 becomes +127, the top code)

    Raises UnsupportedRate, BadSamples or NoLevels instead of decoding what it cannot decode."""
    name, spb = decoder_for(sample_rate)
    return core.decode_codes(core.as_codes(samples, inverted), name, spb, sample_rate)


PROTOCOL_NAMES = ("uart", "modbus", "lin", "i2c", "spi", "can", "ws2812", "nec")     # what decode_protocol takes
TWO_WIRE = ("i2c", "spi")                   # ... and which of them read two wires: clock, then data
_ONE_WIRE = {"uart": decode_uart, "modbus": decode_modbus, "lin": decode_lin, "can": decode_can,
             "ws2812": decode_ws2812, "nec": decode_nec}


def decode_protocol(name, samples, sample_rate, second=None, **options):
    """The packets of one record read as protocol `name` (one of PROTOCOL_NAMES): a list of ProtoPacket.

    samples   the signal - for I2C and SPI the clock wire
    second    for I2C and SPI the data wire (SDA, MOSI); not taken by the others
    options   what the protocol's own function takes (baud, fmt, bit_rate, inverted, differential)"""
    if name in TWO_WIRE:
        if second is None:
            raise ValueError(f"{name} reads two wires: the clock as samples, the data as second")
        return (decode_i2c if name == "i2c" else decode_spi)(samples, second, sample_rate, **options)
    if name not in _ONE_WIRE:
        raise ValueError(f"no decoder for {name!r}: one of {', '.join(PROTOCOL_NAMES)}")
    if second is not None:
        raise ValueError(f"{name} reads one wire")
    return _ONE_WIRE[name](samples, sample_rate, **options)
