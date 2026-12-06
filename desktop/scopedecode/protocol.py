"""What the decoders of the other protocols have in common: the packet they return, the events they
are built from, and the firmware's notation for a list of events.

A decoder works in two steps, as the firmware does (fw/proto.h, fw/packets.c):

  events    a list of decoders.Event(kind, value, start, end, flags) with the firmware's meaning per
            protocol - "B" a byte, "X" a byte marked as an error, "K" the firmware's EV_BREAK (a
            start, a gap, a frame's flags), "M" its EV_MAB (a stop, a status) - and, which the
            firmware's short list does not have, where each one lies in the record;
  packets   ProtoPacket, one per frame or transfer: a scopedecode.Packet (bytes, a flag per byte, a
            span per byte, complete or cut off) with the protocol's reading of it on top.

`notation(events)` prints events the way fw/test/test_proto.c does, so the two can be compared.
"""
from dataclasses import dataclass
from typing import Optional, Tuple

from .packets import ByteFlag, Packet, PacketKind


@dataclass(frozen=True)
class Span:
    """A part of a packet that has a name: where it lies (samples, end not included) and what it is."""
    start: int
    end: int
    text: str                   # `ID 123`, `Checksum ok`, `STOP`
    bad: bool = False           # an error is in it


@dataclass(frozen=True)
class ProtoPacket(Packet):
    """A packet of UART, Modbus, LIN, I2C, SPI, CAN, WS2812 or NEC. The fields of Packet mean what
    they mean for DMX (`rdm` is always None, `break_us` / `mab_us` / `break_span` are set where the
    protocol has a break: UART and LIN); `kind` is PacketKind.PROTOCOL."""
    protocol: str = ""          # UART, Modbus, LIN, I2C, SPI, CAN, WS2812, NEC
    title: str = ""             # what kind of packet, in a word or two: `I2C write`, `NEC repeat`
    summary: str = ""           # its content in a line: `to 50 · 12 34`, `ID 123 · 3 bytes: 11 22 33`
    errors: Tuple[str, ...] = ()        # what is wrong with it, the worst first: `framing error`, `parity error`,
    #                             `NACK`, `partial byte`, `CRC bad`, `no ACK`, `stuff error`, `checksum bad`,
    #                             `ID parity bad`, `check byte bad`. Empty: nothing.
    fields: Tuple[Span, ...] = ()       # its named parts, in order
    details: Tuple[Tuple[str, str], ...] = ()       # name and value pairs for a closer look
    bit_rate: Optional[float] = None    # bit/s it was read at (UART, LIN, CAN): the one given, or the one measured
    refused: bool = False       # an answer that refuses the request (a Modbus exception): no error, as an RDM NACK
    other_rates: Tuple[float, ...] = ()     # bit rate measured (UART, Modbus, LIN): others that read the record as
    #                             well - the rate is not sure (uart.harmonic_read)
    words: Tuple[int, ...] = ()         # values wider than a byte (UART with 9 data bits, SPI words other than
    #                             8 bits), one per span and flag; `data` then holds the low eight bits of each
    word_bits: int = 8                  # ... and how many bits each has

    @property
    def start_code(self):
        """None: only DMX has a start code."""
        return None

    @property
    def end(self):
        """The last sample of the packet."""
        last = self.spans[-1][1] if self.spans else self.start
        return max([last] + [f.end - 1 for f in self.fields])


def packet(protocol, title, summary, start, data=b"", flags=None, spans=(), errors=(), fields=(), details=(),
           complete=True, bit_rate=None, break_us=None, mab_us=None, break_span=None, refused=False, other_rates=(),
           words=(), word_bits=8):
    """A ProtoPacket; `flags` default to OK for every byte. With `words`, `data` is made from them."""
    words = tuple(int(w) for w in words)
    data = bytes(w & 0xFF for w in words) if words else bytes(data)
    flags = tuple(flags) if flags is not None else (ByteFlag.OK,) * len(data)
    return ProtoPacket(PacketKind.PROTOCOL, int(start), break_us, mab_us, data, flags, bool(complete), None,
                       spans=tuple((int(a), int(b)) for a, b in spans), break_span=break_span,
                       protocol=protocol, title=title, summary=summary, errors=tuple(errors),
                       fields=tuple(fields), details=tuple(details), bit_rate=bit_rate, refused=bool(refused),
                       other_rates=tuple(other_rates), words=words, word_bits=int(word_bits) if words else 8)


def notation(events):
    """Events as fw/test/test_proto.c prints them: `BRK(0) A0 12 34! MAB(0)`."""
    words = []
    for e in events:
        if e.kind == "K":
            words.append(f"BRK({e.value})")
        elif e.kind == "M":
            words.append(f"MAB({e.value})")
        else:
            words.append(f"{e.value:02X}" + ("!" if e.kind == "X" else ""))
    return " ".join(words)


def hex_bytes(data, limit=16):
    """`11 22 33`, cut with an ellipsis after `limit` bytes."""
    data = bytes(data)
    return data[:limit].hex(" ").upper() + (" …" if len(data) > limit else "")


def hex_words(words, bits, limit=16):
    """Words of `bits` bits in hex, as many digits as the size takes: `1A5 0FF`, cut after `limit`."""
    digits = (bits + 3) // 4
    return " ".join(f"{w:0{digits}X}" for w in words[:limit]) + (" …" if len(words) > limit else "")


def values(p):
    """A packet's values, one per span: its words where it has them, else its bytes."""
    return tuple(getattr(p, "words", ()) or p.data)


def value_text(p, value):
    """One value of a packet in hex, as wide as its words are: `A5`, `1A5`, `0ABC`."""
    return f"{value:0{max(2, (getattr(p, 'word_bits', 8) + 3) // 4) if getattr(p, 'words', ()) else 2}X}"


def count(n, word):
    """`1 byte`, `3 bytes`."""
    return f"{n} {word}" + ("" if n == 1 else "s")
