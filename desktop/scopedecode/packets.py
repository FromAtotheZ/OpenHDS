"""From a decoder's events to packets: grouping, kind, timing, per-byte flags, the RDM header, and
where in the record the break and every byte lie.

Grouping follows fw/packets.c as lowrate.packets() does: a packet is a break, the mark after it and
every byte up to the next break. Bytes with no break in front (the record starts inside a packet,
or the decoder read noise as bytes) are grouped the same way and get the kind NO_BREAK.
"""
import dataclasses
import enum
from dataclasses import dataclass, field
from typing import Optional, Tuple


class PacketKind(enum.Enum):
    DMX = "DMX"                 # break, start code 0x00
    RDM = "RDM"                 # break, start code 0xCC
    OTHER = "other"             # break, any other start code
    NO_BREAK = "no break"       # bytes with no break in front: there is no start code to go by
    PROTOCOL = "protocol"       # a packet of another protocol (protocol.ProtoPacket says which and what)


class ByteFlag(enum.Enum):
    OK = "ok"
    UNCERTAIN = "uncertain"     # decided on weak evidence (the decoders' W): usually right, not to be relied on
    FRAMING_ERROR = "framing error"     # a stop bit was not mark; the value is what the data bits read
    # ---- the other protocols (scopedecode.protocol) ----
    PARITY_ERROR = "parity error"       # UART: the parity bit does not fit the data bits
    NACK = "not acknowledged"           # I2C: the ninth clock found SDA high (the end of a read, or nobody there)
    PARTIAL = "partial byte"            # SPI: the clock stopped inside the byte; the value is the bits that came


RDM_COMMANDS = {0x10: "DISC", 0x11: "DISC_RESP", 0x20: "GET", 0x21: "GET_RESP", 0x30: "SET", 0x31: "SET_RESP"}


@dataclass(frozen=True)
class RdmHeader:
    """The fixed part of an RDM message (ANSI E1.20), read from the first 24 bytes of the packet."""
    sub_start: int              # 0x01 in every standard message
    message_length: int         # bytes from the start code to the last parameter byte (the checksum follows)
    destination: str            # UID as the scope prints it: `7FF1:00000101`
    source: str
    transaction: int
    port_or_response: int       # port id in a request, response type in a response
    message_count: int
    sub_device: int
    command_class: int
    pid: int                    # parameter id
    parameter_length: int       # as the message says
    parameter_data: bytes       # as far as it is in the packet
    checksum_ok: Optional[bool]     # None: the message is not all there, or its length byte is below 24

    @property
    def command(self):
        """DISC, DISC_RESP, GET, GET_RESP, SET, SET_RESP (the firmware's names), or None."""
        return RDM_COMMANDS.get(self.command_class)


@dataclass(frozen=True)
class Packet:
    kind: PacketKind
    start: int                  # index of the first sample: of the break, or of the first start bit (NO_BREAK)
    break_us: Optional[float]   # length of the break; None without a break, or when it was already
    #                             going on at the first sample of the record
    mab_us: Optional[float]     # mark after break, up to the first start bit
    data: bytes                 # every byte, the start code first
    flags: Tuple[ByteFlag, ...]     # one per byte
    complete: bool              # False: the record ends inside the packet, as far as the samples show -
    #                             the decoder met a start bit with less than a slot of record left, or
    #                             less than a slot of samples follows the last byte and no break; for RDM:
    #                             fewer bytes than the length byte says. True is no proof that a sender
    #                             that pauses between slots was not going to send more.
    rdm: Optional[RdmHeader]    # for an RDM packet of at least 24 bytes
    # ---- where it is in the record (sample indexes, as the decoder's events give them) ----
    spans: Tuple[Tuple[int, int], ...] = ()     # one per byte: the first sample of its start bit and the last
    #                                             sample taken for it (the end of its 2nd stop bit; with 2
    #                                             samples per bit one sample earlier; a byte with a framing
    #                                             error: where its slot would have ended)
    break_span: Optional[Tuple[int, int]] = None    # the first low sample of the break and the first sample of
    #                                             the mark after it; None without a break. A break already
    #                                             going on at the first sample starts there (break_us is None)
    local: bool = field(default=False, compare=False)   # found by decode_senders() in a stretch of the record
    #                                             decoded on its own, with the levels of that stretch. How a
    #                                             packet was found is not part of what it is: not compared

    @property
    def start_code(self):
        return None if self.kind is PacketKind.NO_BREAK or not self.data else self.data[0]

    @property
    def mab_span(self):
        """The mark after break: its first sample and the first sample of the start bit that ends it."""
        if self.break_span is None or not self.spans:
            return None
        return self.break_span[1], self.spans[0][0]

    @property
    def end(self):
        """The last sample of the last byte."""
        return self.spans[-1][1] if self.spans else self.start

    def moved(self, offset, local=None):
        """The same packet in a record that begins `offset` samples earlier (its positions shifted)."""
        return dataclasses.replace(
            self, start=self.start + offset, spans=tuple((a + offset, b + offset) for a, b in self.spans),
            break_span=None if self.break_span is None else (self.break_span[0] + offset, self.break_span[1] + offset),
            local=self.local if local is None else local)

    @property
    def trailing(self):
        """The bytes behind the checksum of an RDM message that is all there, b"" otherwise. A packet
        ends at the next break only, so a discovery reply (it has no break) lands here, and so does
        interference that a low-rate decoder read as bytes."""
        if self.rdm is None or self.rdm.checksum_ok is None:
            return b""
        return self.data[self.rdm.message_length + 2:]


def _uid(b):
    return "%02X%02X:%02X%02X%02X%02X" % tuple(b)


def rdm_header(data):
    """RdmHeader of the bytes of an RDM packet, or None when there are fewer than 24."""
    if len(data) < 24:
        return None
    length = data[2]
    checksum_ok = None
    if length >= 24 and len(data) >= length + 2:
        checksum_ok = (sum(data[:length]) & 0xFFFF) == (data[length] << 8 | data[length + 1])
    return RdmHeader(sub_start=data[1], message_length=length, destination=_uid(data[3:9]), source=_uid(data[9:15]),
                     transaction=data[15], port_or_response=data[16], message_count=data[17],
                     sub_device=data[18] << 8 | data[19], command_class=data[20], pid=data[21] << 8 | data[22],
                     parameter_length=data[23], parameter_data=bytes(data[24:24 + data[23]]), checksum_ok=checksum_ok)


def build_packets(events, cut_at, n_samples, samples_per_bit, sample_rate, first_sample=0):
    """The packets of one decode.

    events, cut_at   what the decoder returned
    n_samples        length of the record it was given
    first_sample     the first sample the decoder looks at (the reference decoder: 1): a break that
                     starts there was going on before, and its length is not known"""
    us = 1e6 / sample_rate
    slot = 11 * samples_per_bit
    last_break = max((k for k, e in enumerate(events) if e.kind == "K"), default=-1)
    out = []
    i, n = 0, len(events)
    while i < n:
        brk = None
        if events[i].kind == "K":
            brk = events[i]
            i += 1
        if i < n and events[i].kind == "M":
            i += 1
        first = i
        while i < n and events[i].kind in "BX":
            i += 1
        if i == first:
            if brk is None and i < n and events[i].kind == "M":
                i += 1
            continue
        own = events[first:i]
        data = bytes(e.value for e in own)
        flags = tuple(ByteFlag.FRAMING_ERROR if e.kind == "X" else ByteFlag.UNCERTAIN if e.flags else ByteFlag.OK
                      for e in own)
        if brk is None:
            kind, start, break_us, mab_us = PacketKind.NO_BREAK, own[0].start, None, None
        else:
            kind = {0x00: PacketKind.DMX, 0xCC: PacketKind.RDM}.get(data[0], PacketKind.OTHER)
            start = brk.start
            break_us = (brk.end - brk.start) * us if brk.start > first_sample else None
            mab_us = (own[0].start - brk.end) * us
        if kind is PacketKind.RDM and len(data) >= 3 and data[2] >= 24:
            complete = len(data) >= data[2] + 2
        else:
            complete = last_break >= i or (cut_at is None and n_samples - 1 - own[-1].end >= slot)
        out.append(Packet(kind, int(start), break_us, mab_us, data, flags, complete,
                          rdm_header(data) if kind is PacketKind.RDM else None,
                          spans=tuple((int(e.start), int(e.end)) for e in own),
                          break_span=None if brk is None else (int(brk.start), int(brk.end))))
    return out
