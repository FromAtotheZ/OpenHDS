"""The three DMX512 / RDM decoders (250 kbit/s, 8 data bits LSB first, 2 stop bits), one per sample rate.

Ported from experiments/low_rate/lowrate.py as that file stands (gold_decode, amp2_decode, and
amp1_decode with track=False, slipflag=False, which the write-up calls mid1); the tests compare
every event with it. What each one was measured to do is in analysis/low_rate_decode.md.

All three take the samples as integers with mark high (flip an inverted capture first) and the
Levels of the same samples, and return (events, cut_at):

  events   a list of Event(kind, value, start, end, flags), in order. start / end are sample indexes.
             "B"  a byte; flags "W" = decided on weak evidence, the value may be wrong
             "X"  a byte with a framing error (a stop bit was not mark)
             "K"  a break, from its first low sample (start) to the first sample of the mark after
                  it (end); value = its length in bits, at most 255
             "M"  the mark after a break, placed at the start bit that ends it; value = its length in
                  microseconds, at most 255
  cut_at   the index of a start bit for whose slot the record was too short, or None. Nothing is
           emitted for that slot.

A break that the record ends in gives no event. The RDM checksum is never used to choose between
readings.
"""
from typing import NamedTuple

import numpy as np

from .levels import released_mask


class Event(NamedTuple):
    kind: str
    value: int
    start: int
    end: int
    flags: str


def reference_decode(x, lv, spb):
    """The full-rate reference: `spb` samples per bit, a whole number, 4 or more.

    Needs: levels from cluster_levels(). Checked on real captures at 4 samples per bit (and in the
    experiment at 5); higher whole numbers follow the same rule but no real capture was decoded there.

    The start is the first sample more than half way from the resting level (driven mark, or the
    released level) down to low. Every bit is decided on the mean of its middle samples, all but
    the first and the last one, against the middle of low and high; a stop bit is a mark when its
    middle is above the mark threshold, so a released bus counts as mark. After a framing error a
    new start needs one bit of mark first."""
    L, H, Z, T0 = lv.low, lv.high, lv.released, lv.mark_threshold
    Tm = (L + H) / 2.0
    zh = (Z + H) / 2.0 if Z is not None else None
    n = len(x)
    ev = []
    cut_at = None
    i = 1
    base = H
    after_brk = -1
    need_idle = 0
    mark_run = spb

    def mid(i0, k):
        return float(np.mean(x[i0 + k * spb + 1: i0 + (k + 1) * spb - 1]))

    while i < n:
        s = x[i]
        if s > T0:
            mark_run += 1
            if zh is not None:
                base = H if s > zh else Z
            i += 1
            continue
        thr_s = (base + L) / 2.0
        if s >= thr_s or (need_idle and mark_run < spb):
            if s <= T0:
                mark_run = 0
            i += 1
            continue
        if i + 11 * spb > n:
            cut_at = i
            break
        if mid(i, 0) >= thr_s:                     # not a start bit
            mark_run = 0
            i += 1
            continue
        need_idle = 0
        val = 0
        for k in range(1, 9):
            if mid(i, k) > Tm:
                val |= 1 << (k - 1)
        s1, s2 = mid(i, 9), mid(i, 10)
        if after_brk >= 0:
            ev.append(Event('M', min(int((i - after_brk) * 4 / spb), 255), i, i, ''))
            after_brk = -1
        if s1 > T0 and s2 > T0:
            ev.append(Event('B', val, i, i + 11 * spb - 1, ''))
            i += 10 * spb + spb // 2
            mark_run = spb
            continue
        if val == 0 and s1 <= T0:                  # break: until the line is high for half a bit
            j = i + 9 * spb
            need = max(spb // 2, 2)
            run = 0
            while j < n:
                run = run + 1 if x[j] > Tm else 0
                if run >= need:
                    break
                j += 1
            if j >= n:
                break
            end = j + 1 - run
            ev.append(Event('K', min((end - i) // spb, 255), i, end, ''))
            after_brk = end
            i = j + 1
            base = H
            mark_run = spb
            continue
        ev.append(Event('X', val, i, i + 11 * spb - 1, ''))
        need_idle = 1
        mark_run = 0
        i += 9 * spb
    return ev, cut_at


def amp2_decode(y, lv):
    """2 samples per bit (500 kSa/s), deciding on amplitudes.

    Needs: levels from peak_levels(); a signal with at least about 40 codes between space and mark.
    Measured: every slot of the generator captures right; on the live bus thinned to this rate no
    wrong byte without a flag, but stray bytes between packets where interference dips below the
    middle of the swing (they come out as short packets with no break in front).

    A bit is decided on the two samples that lie in it, weighted by how well each of them read the
    start bit of the slot (3:1, 1:1 or 1:3), against the middle of low and high: a sample that fell
    on an edge is outvoted by its partner in the middle of the bit, and with equal weights a noise
    spike has to be a whole swing high to flip a bit.
    Start: the first sample more than half way down from the resting level whose pair is low on
    balance; a sample that has only begun to fall (20 %) starts the slot when the pair after it is
    not low any more. Single-sample dips are not start bits.
    A bit whose two samples contradict each other with equal weights means the sampling instant has
    walked over the bit edges inside this slot; the slot is flagged "W". Which of the two samples
    belongs to the bit is settled by the slot spacing: with slots sent back to back, the next start
    arrives one sample late (trust the 2nd sample) or early (trust the 1st), and the byte already
    emitted is corrected. Until then, and afterwards, the direction last learned is used.
    A released RS-485 bus is a mark; from there a start needs two samples below the mark threshold."""
    L, H, Z, T0 = lv.low, lv.high, lv.released, lv.mark_threshold
    sw = H - L
    Tm2 = L + H
    zh = (Z + H) / 2.0 if Z is not None else None
    rel = released_mask(y, lv)
    n = len(y)
    ev = []
    cut_at = None
    i = 0
    base = H
    after_brk = -1
    drift = 0                                      # +1: trust the 2nd sample of a pair, -1: the 1st
    last_start, spacing, steady = -1, 0, 0
    pend = None                                    # (event index, value if early, value if late)
    while i < n - 2:
        if rel[i]:
            base = Z
            last_start = -1
            i += 1
            continue
        a, b, c = y[i], y[i + 1], y[i + 2]
        if base == H:
            if 2 * a < Tm2:
                begun = a + b < Tm2
            elif a < H - 0.2 * sw:
                begun = a + b < Tm2 and not b + c < Tm2
            else:
                begun = False
        else:
            begun = a < T0 and b < T0
        if begun and i + 21 < n and rel[i:i + 21].any():
            begun = False                          # the driver let go
        if not begun:
            if zh is not None and a > zh:
                base = H
            i += 1
            continue
        if i + 21 >= n:
            cut_at = i
            break
        # slot spacing: settles a slot left open, and the drift direction
        if last_start >= 0:
            d = i - last_start
            if steady >= 3 and abs(d - spacing) == 1:
                drift = 1 if d > spacing else -1
                if pend is not None and pend[0] < len(ev) and ev[pend[0]][0] in 'BX':
                    t = ev[pend[0]]
                    ev[pend[0]] = Event(t[0], pend[1] if drift > 0 else pend[2], t[2], t[3], t[4])
            elif d == spacing:
                steady += 1
            else:
                spacing, steady = d, 0
        pend = None
        last_start = i
        da, db = max(H - a, 0.0), max(H - b, 0.0)
        r = da / (da + db) if da + db > 0 else 0.5
        wa, wb = (3, 1) if r > 0.65 else (1, 3) if r < 0.35 else (1, 1)
        val = v_early = v_late = 0
        weak, prev, open_ = 0, 0, 0
        for k in range(1, 9):
            a, b = y[i + 2 * k], y[i + 2 * k + 1]
            m = wa * (2 * a - Tm2) + wb * (2 * b - Tm2)
            bit = be = bl = 1 if m > 0 else 0
            if wa == wb and abs(a - b) > 0.6 * sw:  # the pair straddles a bit boundary
                weak = 1
                bl = 1 if 2 * a > Tm2 else 0       # late grid: the 1st sample is the bit
                be = 1 - bl                        # early grid: the 2nd sample is
                if bl != prev:                     # a new level in the 1st sample: only a late grid
                    drift = -1                     # can show that
                if drift == 0:
                    open_ = 1
                bit = bl if drift < 0 else be
            val |= bit << (k - 1)
            v_early |= be << (k - 1)
            v_late |= bl << (k - 1)
            prev = bit
        a, b = y[i + 18], y[i + 19]
        c = y[i + 20]
        if after_brk >= 0:
            ev.append(Event('M', min((i - after_brk) * 2, 255), i, i, ''))
            after_brk = -1
        stop1 = wa * a + wb * b > (wa + wb) * T0
        if stop1 and prev == 0 and a < T0 < b:
            drift = 1                              # tail of data bit 7 in the stop bit: the grid is early
            val = v_early if open_ else val
            open_ = 0
        if stop1 and c > T0:
            if open_:
                pend = (len(ev), v_early, v_late)
            ev.append(Event('B', val, i, i + 20, 'W' if weak else ''))
            i += 21
            base = H
            continue
        if val == 0 and not stop1:                 # break: until two samples are high
            j = i + 18
            while j < n - 1 and not (2 * y[j] > Tm2 and 2 * y[j + 1] > Tm2) and not rel[j]:
                j += 1
            if j >= n - 1:
                break
            last_start = -1
            if rel[j]:                             # ... or the bus was released
                i = j
                continue
            ev.append(Event('K', min((j - i) // 2, 255), i, j, ''))
            after_brk = j
            i = j + 1
            base = H
            continue
        if stop1:                                  # 2nd stop bit low: the next start came early
            drift = -1
            ev.append(Event('X', v_late if weak else val, i, i + 20, 'W' if weak else ''))
            i += 20
            base = H
            continue
        ev.append(Event('X', val, i, i + 20, 'W' if weak else ''))
        i += 18
        while i < n and y[i] <= T0:                # wait for a mark
            i += 1
        base = H
    return ev, cut_at


def mid1_decode(y, lv):
    """1 sample per bit (250 kSa/s): a threshold in the middle of low and high, and careful framing.

    Needs: levels from peak_levels(); a clean, crystal-timed source. Every sample is a bit, so a
    noise spike over half the swing is a wrong value, and each time the sampling instant crosses a
    bit edge one slot is damaged (a transmitter more than a few hundred ppm off does that often).
    Measured: every slot of the generator captures right; on the live bus thinned to this rate 0.16 %
    of the bytes wrong without a flag and a quarter of the RDM messages lost. Not for RDM replies.

    Start: the first sample past the middle. Both stop bits are checked; a start edge in the place
    of the 2nd stop bit after a high 1st one is taken as the next slot, and the slot before it is
    marked "X" (a sample was skipped somewhere in it). A decision within 12 % of the swing from the
    middle, or a start that is not solid, flags the byte "W".
    A released RS-485 bus is a mark; from there a start needs a sample near low."""
    L, H, Z = lv.low, lv.high, lv.released
    sw = float(H - L)
    Tm = (L + H) / 2.0
    zh = (Z + H) / 2.0 if Z is not None else None
    rel = released_mask(y, lv)
    n = len(y)
    ev = []
    cut_at = None
    base = H
    after_brk = -1
    i = 0

    def start_hit(i):
        """Does sample i (line resting at driven mark) begin a slot? Returns the excursion or -1."""
        e = (H - y[i]) / sw
        return e if e > 0.5 else -1.0

    while i < n:
        s = y[i]
        # ---- idle: look for a start
        if rel[i]:
            base = Z
            i += 1
            continue
        if base == H:
            e = start_hit(i)
        else:
            if s > zh:
                base = H
                i += 1
                continue
            e = 1.0 if (Z - s) / float(Z - L) > 0.7 else -1.0
        if e < 0:
            i += 1
            continue
        if i + 10 >= n:
            cut_at = i
            break
        # ---- slot: sample i is the start edge
        while True:
            start = i
            if rel[start:start + 11].any():        # the driver let go: no slot, no break
                i = start + int(np.argmax(rel[start:start + 11]))
                base = Z
                break
            prev, val, weak = 0, 0, 1 if e < 0.8 else 0
            ok, nxt = True, -1.0
            for k in range(1, 11):
                s = y[start + k]
                if k == 10 and prev:               # 2nd stop bit: may already be the next start edge
                    nxt = start_hit(start + 10)
                    if nxt >= 0:
                        break
                e2 = (H - s) / sw if prev else (s - L) / sw
                if abs(e2 - 0.5) < 0.12:
                    weak = 1
                if e2 > 0.5:                       # past the middle: the level has changed
                    prev ^= 1
                if k <= 8:
                    val |= prev << (k - 1)
                elif k == 9 and not prev:
                    ok = False
                    break
            base = H
            if not ok and val == 0:                # break: until two samples are clearly high
                j = start + 9
                while j < n and not rel[j] and not (y[j] > Tm and (j + 1 >= n or y[j + 1] > Tm)):
                    j += 1
                if j >= n:
                    i = n
                    break
                if rel[j]:                         # ... or the bus was released
                    i = j
                    base = Z
                    break
                ev.append(Event('K', min(j - start, 255), start, j, ''))
                after_brk = j
                i = j + 1
                break
            if after_brk >= 0:
                ev.append(Event('M', min((start - after_brk) * 4, 255), start, start, ''))
                after_brk = -1
            if ok and nxt < 0:                     # 1st stop bit high, 2nd not a start
                ev.append(Event('B' if prev else 'X', val, start, start + 10, 'W' if weak else ''))
                i = start + 11
                if not prev:
                    while i < n and y[i] <= Tm and not rel[i]:    # wait for a mark
                        i += 1
                break
            if ok:                                 # the 2nd stop bit is the next start edge
                ev.append(Event('X', val, start, start + 10, 'W' if weak else ''))
                i = start + 10
                e = nxt
                if i + 10 >= n:
                    cut_at = i
                    i = n
                    break
                continue                           # decode the next slot from this sample
            ev.append(Event('X', val, start, start + 9, 'W' if weak else ''))
            i = start + 9
            while i < n and y[i] <= Tm and not rel[i]:            # wait for a mark
                i += 1
            break
    return ev, cut_at
