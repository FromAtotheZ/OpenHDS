"""WS2812 colour bytes from the data line of an LED strip.

The rules are those of fw/proto.c (ws_feed): every high pulse is one bit, a 1 when it lasts 0.6 µs
or longer; bits come most significant first; a low stretch of 20 µs or more (and at least 8
samples) is a reset gap, and the next pulse starts a new frame.

    decode_ws2812(samples, sample_rate, inverted=False)

A packet is one frame: its bytes in the order they are sent, green, red, blue for every LED. The
pulses are 0.4 and 0.8 µs long, so the record must be taken at 5 MSa/s or faster; anything slower
is refused. (The firmware compares a pulse with 0.6 µs rounded down to whole samples, which at
5 MSa/s reads every bit as a 1; here the comparison is exact.) Bits left over when a frame ends
are dropped, as on the scope.
"""
import numpy as np

from . import logic
from .core import UnsupportedRate
from .decoders import Event
from .protocol import Span, count, packet

ONE_SECONDS = 0.6e-6
RESET_SECONDS = 20e-6
MIN_RATE = 5_000_000


def events(level, sample_rate):
    """Events from the levels of the data line: "K" at the first pulse after a reset gap (and at the
    first pulse of the record), "B" a byte. A byte lies from the rising edge of its first bit to
    the rising edge of the next byte, or to the end of its last pulse."""
    level = np.asarray(level).astype(np.int8)
    n = len(level)
    step = np.diff(level)
    rises = (np.flatnonzero(step > 0) + 1).tolist()
    falls = (np.flatnonzero(step < 0) + 1).tolist()
    if n and level[0]:
        rises = [0] + rises                                     # the line is taken to have been low before the record
    one = ONE_SECONDS * sample_rate - 1e-9
    gap = max(int(sample_rate) // 50_000, 8)
    out = []
    started, bits, byte, first, low_from = False, 0, 0, 0, 0
    f = 0
    for r in rises:
        if not started or r - low_from >= gap:
            out.append(Event("K", 0, r, r, ""))
            bits, byte, started = 0, 0, True
        while f < len(falls) and falls[f] <= r:
            f += 1
        if f >= len(falls):
            break                                               # the record ends in this pulse
        end = falls[f]
        if bits == 0:
            first = r
        byte = (byte << 1 | (end - r >= one)) & 0xFF
        bits += 1
        low_from = end
        if bits == 8:
            out.append(Event("B", byte, first, end - 1, ""))
            bits, byte = 0, 0
    for k in range(len(out) - 1):                               # up to the next byte of the same frame
        if out[k].kind == "B" and out[k + 1].kind == "B":
            out[k] = out[k]._replace(end=out[k + 1].start - 1)
    return out


def decode_ws2812(samples, sample_rate, inverted=False):
    """The WS2812 frames of a record (module text). Raises BadSamples, NoLevels, or UnsupportedRate
    under 5 MSa/s."""
    if sample_rate < MIN_RATE:
        raise UnsupportedRate(f"{sample_rate:g} Sa/s is too slow for WS2812: its bits are pulses of 0.4 and 0.8 µs, which "
                              "takes 5 MSa/s or faster (100 µs/div at 8 k points, or a shorter time base)")
    level = logic.digital(samples, inverted)
    found = events(level, sample_rate)
    out = []
    i = 0
    while i < len(found):
        first = i = i + 1 if found[i].kind == "K" else i
        while i < len(found) and found[i].kind == "B":
            i += 1
        own = found[first:i]
        if not own:
            continue
        data = bytes(e.value for e in own)
        leds = len(data) // 3
        colours = " ".join(f"{data[3 * k + 1]:02X}{data[3 * k]:02X}{data[3 * k + 2]:02X}" for k in range(min(leds, 8)))
        summary = f"{count(leds, 'LED')} (RGB): {colours}" + (" …" if leds > 8 else "")
        if len(data) % 3:
            summary += f" · and {count(len(data) % 3, 'byte')} more"
        fields = [Span(own[3 * k].start, own[3 * k + 2].end + 1,
                       f"LED {k + 1}: {data[3 * k + 1]:02X}{data[3 * k]:02X}{data[3 * k + 2]:02X}") for k in range(leds)]
        details = (("LEDs", str(leds)), ("Byte order", "green, red, blue on the wire; shown as red green blue"))
        out.append(packet("WS2812", "WS2812", summary, own[0].start, data, None, [(e.start, e.end) for e in own],
                          (), fields, details))
    return out
