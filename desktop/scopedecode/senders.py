"""Decoding a record that holds more than one sender, or whose levels sit badly in the level bins.

The plain decode finds one set of levels for the whole record: the lowest and the highest level
there is. On an RS-485 bus with a controller and responders that is not enough. A sender whose
space level lies above the mark threshold worked out from the other sender's levels is read wrongly
or not at all; and because the level search sorts the samples into bins of four codes, a trace
that sits two codes higher or lower can decide whether two senders' levels fall together.

`decode_senders()` therefore takes three more steps. None of them looks at an RDM checksum; each is
kept only when it reads more good bytes (`good_bytes`: bytes in packets that have a break and no
framing error) than the reading before it:

  1. a doubtful reading (`doubtful`) is tried again with the codes moved by half a bin (2 codes);
  2. each stretch of the record that no packet covers and that shows a signal is decoded on its own,
     with its own levels;
  3. where the bus has an idle level of its own (a biased RS-485 bus rests between mark and space
     while nobody drives it), the record is cut at the idle stretches into bursts (`bursts`) and
     each burst is decoded with its own levels: one sender per burst.

A packet found in step 2 or 3 has `local` set. Its positions are those in the whole record.

How far this goes, measured on the real captures (tests/test_decode_senders.py): every one of the
eight is read the same when moved by -4 .. +4 codes, where the plain decode loses the packet of one
of them at four shifts; with the controller's swing made 10 to 30 % smaller than recorded both
senders are read, where the plain decode loses the controller. It is still a search by level: a
sender with less than about 40 codes between space and mark is not found by any step, and at some
ratios between two senders (60 % on one capture) a packet is still read wrongly or lost.
"""
import numpy as np

from .core import DecodeError, as_codes, decode_codes, decoder_for
from .packets import ByteFlag, PacketKind

HALF_BIN = 2                # codes: half a bin of the level search
BRIDGE, LEAST, MARGIN = 48, 120, 100        # bursts(): samples; see there
QUIET_SWING = 16            # codes: a stretch with less than this between its extremes holds no signal


def good_bytes(packets):
    """Bytes in packets that have a break and no framing error: what a choice between two readings
    of the same record goes by (the levels moved or not, one polarity or the other)."""
    return sum(len(p.data) for p in packets
               if p.kind is not PacketKind.NO_BREAK and ByteFlag.FRAMING_ERROR not in p.flags)


def doubtful(packets):
    """Does this reading call for a second try? Yes when it has no packet with a break, a framing
    error, two or more bytes with no break in front, or a packet found in a stretch of its own that
    the record cuts off."""
    return not any(p.kind is not PacketKind.NO_BREAK for p in packets) or any(
        ByteFlag.FRAMING_ERROR in p.flags or (p.kind is PacketKind.NO_BREAK and len(p.data) >= 2)
        or (p.local and not p.complete) for p in packets)


def bursts(x, bridge=BRIDGE, least=LEAST, margin=MARGIN):
    """Where the senders are, for a bus with an idle level of its own: [(first, last + 1), ...] of the
    stretches away from that level - gaps of up to `bridge` samples inside one are bridged, shorter
    ones than `least` samples are left out - each with up to `margin` samples of idle bus around it.
    None when the record has no such level (a line that rests at mark, like the scope's generator)."""
    x = np.asarray(x)
    n = len(x)
    bins = np.bincount((x + 128) >> 2, minlength=64)
    idle_bin = int(bins.argmax())
    idle = idle_bin * 4 + 2 - 128
    low, high = np.percentile(x, [0.5, 99.5])
    swing = high - low
    if swing < QUIET_SWING or bins[idle_bin] < n / 8:
        return None
    limit = max(6.0, 0.15 * swing)
    if idle - low < 2 * limit or high - idle < 2 * limit:
        return None
    busy = np.flatnonzero(np.abs(x - idle) > limit)
    if len(busy) == 0:
        return []
    cuts = np.flatnonzero(np.diff(busy) > bridge)
    firsts = np.concatenate(([busy[0]], busy[cuts + 1]))
    lasts = np.concatenate((busy[cuts], [busy[-1]])) + 1
    runs = [(int(a), int(b)) for a, b in zip(firsts, lasts) if b - a >= least]
    out = []
    for k, (a, b) in enumerate(runs):
        before = runs[k - 1][1] if k else 0
        after = runs[k + 1][0] if k + 1 < len(runs) else n
        out.append((max(before + (a - before) // 2, a - margin), min(b + (after - b) // 2, b + margin)))
    return out


def _part(x, how, offset=0, local=False):
    """The plain decode of codes that begin at sample `offset` of the record."""
    found = decode_codes(x, *how)
    return [p.moved(offset, local) for p in found] if offset or local else found


def _uncovered(x, how, found, offset):
    """Step 2: every stretch between the packets in `found` that shows a signal, decoded on its own."""
    spb = how[1]
    extra = []
    edges = [0] + [v - offset for p in found for v in (p.start, p.end + 1)] + [len(x)]
    for lo, hi in zip(edges[0::2], edges[1::2]):
        lo, hi = max(lo, 0), min(hi, len(x))
        if hi - lo < 30 * spb:
            continue
        part = x[lo:hi]
        if int(part.max()) - int(part.min()) < QUIET_SWING:
            continue
        try:
            more = _part(part, how, offset + lo, True)
        except DecodeError:
            continue
        extra += [p for p in more if p.kind is not PacketKind.NO_BREAK]
    return extra


def _once(x, how, offset, local):
    found = _part(x, how, offset, local)
    return sorted(found + _uncovered(x, how, found, offset), key=lambda p: p.start)


def _reading(x, how, offset=0, local=False):
    """Steps 1 and 2 on codes that begin at sample `offset` of the record."""
    best = _once(x, how, offset, local)
    if doubtful(best):
        moved = np.clip(x - HALF_BIN if int(x.max()) > 127 - HALF_BIN else x + HALF_BIN, -128, 127)
        try:
            again = _once(moved, how, offset, local)
        except DecodeError:
            again = []
        if good_bytes(again) > good_bytes(best):
            best = again
    return best


def decode_senders(samples, sample_rate, inverted=False):
    """The packets in one record, like scopedecode.decode(), for a record that may hold more than
    one sender or whose levels straddle the bins of the level search (see the module text).

    Same arguments, same errors, same list of Packet in the order they appear; a record that
    decode() reads without anything doubtful comes out the same."""
    how = (*decoder_for(sample_rate), sample_rate)
    x = as_codes(samples, inverted)
    best = _reading(x, how)
    parts = bursts(x)
    if parts and len(parts) > 1:
        apart = []
        for lo, hi in parts:
            try:
                apart += _reading(x[lo:hi], how, lo, True)
            except DecodeError:
                continue
        if good_bytes(apart) > good_bytes(best):
            best = apart
    return sorted(best, key=lambda p: p.start)
