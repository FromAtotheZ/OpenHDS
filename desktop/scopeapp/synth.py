"""Made-up records of a DMX / RDM bus, for the simulator and the tests.

A record is what the scope's memory would hold for the A wire: signed 8-bit codes, the released
bus at an idle level, driven mark high and space low, 250 kbit/s, 8 data bits LSB first, 2 stop
bits. Nothing here is measured data; the simulator labels what it shows as simulated.
"""
from dataclasses import dataclass, field
from typing import Optional, Tuple

import numpy as np

BIT_RATE = 250_000


def uid_bytes(uid):
    """`7FF1:00000101` -> 6 bytes."""
    return bytes.fromhex(uid.replace(":", ""))


def rdm_packet(destination, source, transaction, port_or_response, command_class, pid, parameter_data=b"",
               sub_device=0, message_count=0):
    """The bytes of an RDM message (E1.20), start code and checksum included."""
    body = bytes([0xCC, 0x01, 24 + len(parameter_data)]) + uid_bytes(destination) + uid_bytes(source) + bytes(
        [transaction & 0xFF, port_or_response & 0xFF, message_count & 0xFF, sub_device >> 8 & 0xFF, sub_device & 0xFF,
         command_class & 0xFF, pid >> 8 & 0xFF, pid & 0xFF, len(parameter_data)]) + bytes(parameter_data)
    checksum = sum(body) & 0xFFFF
    return body + bytes([checksum >> 8, checksum & 0xFF])


def branch_reply(uid, preamble=7):
    """The bytes a device answers DISC_UNIQUE_BRANCH with (no break, no start code): see rdm.branch_reply."""
    sent = b"".join(bytes([b | 0xAA, b | 0x55]) for b in uid_bytes(uid))
    checksum = sum(sent) & 0xFFFF
    high, low = checksum >> 8, checksum & 0xFF
    return bytes([0xFE] * preamble + [0xAA]) + sent + bytes([high | 0xAA, high | 0x55, low | 0xAA, low | 0x55])


def dmx_packet(slots):
    """Start code 0 and the slot values."""
    return bytes([0]) + bytes(slots)


@dataclass
class Burst:
    """One packet as a driver puts it on the bus."""
    at_us: float                              # where its break starts (its first start bit without a break)
    data: bytes
    break_us: Optional[float] = 180.0         # None: no break (a discovery reply)
    mab_us: float = 20.0
    high: int = 26                            # codes of the driven levels
    low: int = -42
    interslot_us: float = 0.0
    lead_us: float = 40.0                     # the driver holds mark this long before the break
    hold_us: float = 30.0                     # ... and after the last stop bit
    stop_low: Tuple[int, ...] = ()            # indexes of bytes whose first stop bit is space (framing error)
    weak: dict = field(default_factory=dict)  # byte index -> (high, low) codes for that byte alone


def record(bursts, n=8000, rate=1_000_000, idle=-10, noise=0.6, seed=1):
    """The A-wire codes of a record holding these bursts (numpy int8, length n). What runs past the
    end of the record is cut off, as on the scope."""
    spb = rate / BIT_RATE
    us = rate / 1e6
    x = np.full(n, float(idle))

    def put(start, stop, level):
        a, b = int(round(start)), int(round(stop))
        if b > 0 and a < n:
            x[max(a, 0):min(b, n)] = level
        return stop

    for burst in bursts:
        pos = burst.at_us * us
        put(pos - burst.lead_us * us, pos, burst.high)
        if burst.break_us is not None:
            pos = put(pos, pos + burst.break_us * us, burst.low)
            pos = put(pos, pos + burst.mab_us * us, burst.high)
        for k, value in enumerate(burst.data):
            high, low = burst.weak.get(k, (burst.high, burst.low))
            bits = [0] + [(value >> b) & 1 for b in range(8)] + [0 if k in burst.stop_low else 1, 1]
            for bit in bits:
                pos = put(pos, pos + spb, high if bit else low)
            if burst.interslot_us:
                pos = put(pos, pos + burst.interslot_us * us, burst.high)
        put(pos, pos + burst.hold_us * us, burst.high)
    if noise:
        x = x + np.random.default_rng(seed).normal(0.0, noise, n)
    return np.clip(np.round(x), -128, 127).astype(np.int8)


def other_wire(a, idle, bias=4):
    """The B wire for a record of the A wire whose released bus rests at the code `idle`: the mirror
    image of A about a level `bias` codes below that, so that the idle bus has A above B (fail-safe
    bias)."""
    a = np.asarray(a).astype(np.int16)
    mid = int(idle) - bias
    return np.clip(2 * mid - a, -128, 127).astype(np.int8)


def shift(codes, by):
    """The same record with its zero line moved by `by` codes (a channel position change)."""
    return np.clip(np.asarray(codes).astype(np.int16) + by, -128, 127).astype(np.int8)
