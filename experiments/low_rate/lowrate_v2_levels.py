"""NOT the decoders the results were measured with: an attempt made after the live-bus captures
(device/bus_rdm_*) showed two transmitters driving different levels on one bus. Same file as
lowrate.py except amp2_decode / amp1_decode, which here take their levels per packet (low level of
the break, level of the mark after it) and follow the resting level of the line.

Outcome (results/levels_v2.txt): better at 1 sample per bit on the live captures, worse at 2 samples
per bit there and in the soft-edge emulation (silent errors). Kept as the starting point for that
work, not adopted. The docstring of the original file follows.
"""
"""Shared code for the low-rate DMX / RDM decode experiment (experiments/low_rate).

Everything here runs on the PC on stored captures; nothing talks to the scope.

  levels()        level estimate, the firmware's 64-bin histogram (fw/decoder.c th_*)
  emulate()       slower capture from a full-rate one (decimation, nearest sample, linear interpolation)
  fw_decode()     Python port of fw/decoder.c dec_feed (the existing hard decoder), any samples/bit
  gold_decode()   full-rate reference decoder (4 or 5 samples per bit), averages the middle of each bit
  amp2_decode()   2 samples per bit, works on amplitudes (sum of the two samples of a bit)
  amp1_decode()   1 sample per bit, works on amplitudes (edge-progress tracking, slip handling)
  score()         bytes right / wrong / missing / extra against a reference event list

Events are tuples (type, value, start, end, flags): type 'B' byte, 'X' byte with a framing error,
'K' break (value = length in bits), 'M' mark after break (value = quarter bits = us at 250 kbit/s).
start / end are sample indexes in the stream the decoder was given. flags: 'W' weak decision,
'S' slip suspected from the slot spacing.
"""
import os
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..', '..'))
DATA = os.path.join(ROOT, 'fw', 'test', 'data')
DEVICE = os.path.join(HERE, 'device')
RESULTS = os.path.join(HERE, 'results')
SCRATCH = os.environ.get(
    'LOWRATE_SCRATCH',
    r'C:\Users\you\AppData\Local\Temp\claude\371ba76dcf8ed7e0\a9a297c1-8b7b-4fe0-b01c-1a2b92b06cd1'
    r'\scratchpad\low_rate')

# Single-channel reads of the patched firmware have an invalid tail (312 samples): cut it off.
BAD_TAIL = 312
# Two-channel reads (experiments/low_rate/device) are the true record, but their last samples do not
# continue the signal either (seen on the generator captures, whose content is known): cut 32.
DEV_TAIL = 32

# Live-bus captures taken on the device after the decoders were frozen (1 MSa/s, 4 samples per bit).
NEW = [('bus_rdm_1M_%d' % i, 4) for i in range(1, 9)] + [('bus_probe_hunt_hit_1M', 4)]

# Real bus captures, (name, samples per bit at full rate). hunt_*: 1 MSa/s, packet_*: 1.25 MSa/s.
# Decoders were developed on TUNE only; HOLD was run once at the end.
TUNE = [('hunt_8k_1', 4), ('hunt_8k_1b', 4), ('hunt_8k_2', 4), ('hunt_8k_r1', 4), ('hunt_8k_s1', 4),
        ('hunt_8k_t1', 4), ('hunt_v4_1', 4), ('packet_1', 5), ('packet_6_noisy_idle', 5)]
HOLD = [('hunt_8k_3', 4), ('hunt_8k_after_recovery', 4), ('hunt_8k_r2', 4), ('hunt_8k_r3', 4),
        ('hunt_8k_s2', 4), ('hunt_8k_s3', 4), ('hunt_8k_s4', 4), ('hunt_8k_s5', 4), ('hunt_8k_t2', 4),
        ('hunt_8k_t3', 4), ('packet_2', 5), ('packet_3', 5), ('packet_4', 5), ('packet_5_below_zero', 5)]
# hunt_8k_1c.bin is byte-for-byte hunt_8k_1b.bin and is left out.


def load(name, cut_tail=True):
    """Samples of fw/test/data/<name>.bin, or of a path ending in .bin. cut_tail: True drops the
    invalid 312-sample tail of the single-channel reads, a number drops that many samples."""
    path = name if name.endswith('.bin') else os.path.join(DATA, name + '.bin')
    x = np.fromfile(path, dtype=np.int8).astype(np.int64)
    cut = BAD_TAIL if cut_tail is True else int(cut_tail)
    if cut:
        x = x[:len(x) - cut]
    return x


# ---- levels ------------------------------------------------------------------------------------

class Levels:
    """Lowest cluster L (space), highest cluster H (driven mark), middle cluster Z (released RS-485
    bus, None on a bus that is always driven). thr_fw is the firmware's threshold: midway between
    the lowest cluster and the next one."""

    def __init__(self, L, H, Z, thr_fw, band):
        self.L, self.H, self.Z, self.thr_fw, self.band = L, H, Z, thr_fw, band

    def __repr__(self):
        return 'L=%s Z=%s H=%s thr_fw=%s' % (self.L, self.Z, self.H, self.thr_fw)


def fw_clusters(x):
    """Cluster centres as fw/decoder.c finds them: 4 counts per bin, a level holds >= 1/64 of the
    samples, contiguous populated bins are one level."""
    n = len(x)
    bins = np.bincount((np.asarray(x) + 128) >> 2, minlength=64)
    mn = max(n // 64, 1)
    out, b = [], 0
    while True:
        while b < 64 and bins[b] < mn:
            b += 1
        if b >= 64:
            break
        peak = b
        while b < 64 and bins[b] >= mn:
            if bins[b] > bins[peak]:
                peak = b
            b += 1
        out.append(peak * 4 + 2 - 128)
    return out


def levels2(x):
    """Levels for the amplitude decoders, from the same 64-bin histogram as the firmware but by peaks
    instead of contiguous clusters (noise between two levels can join them into one cluster):
    L = lowest peak, H = highest peak, each refined to the weighted mean of its bin and the two
    neighbours. Z, the level of a released RS-485 bus, is looked for only among samples that stay
    between the two for a while (13 of 16 samples in a row inside the middle 60 % of the swing): a
    mid-level sample on a bit edge stands alone, a released bus does not. Z = the most common level
    of those samples (None if there are fewer than 32). thr_fw is midway between L and the next level
    up, as in the firmware."""
    x = np.asarray(x)
    n = len(x)
    bins = np.bincount((x + 128) >> 2, minlength=64).astype(float)
    sm = np.convolve(bins, [1, 2, 1], 'same') / 4.0
    mn = max(n / 64.0, 1.0)
    peaks = [b for b in range(64) if sm[b] >= mn and sm[b] >= sm[max(b - 1, 0)] and sm[b] > sm[min(b + 1, 63)]]
    if len(peaks) < 2:
        return None

    def centre(h, b):
        lo, hi = max(b - 1, 0), min(b + 1, 63)
        w = h[lo:hi + 1]
        return float(np.dot(w, np.arange(lo, hi + 1)) / w.sum()) * 4 + 2 - 128

    L, H = centre(bins, peaks[0]), centre(bins, peaks[-1])
    sw = H - L
    Z = None
    mid = (x > L + 0.2 * sw) & (x < H - 0.2 * sw)
    win = 16
    if n > win:
        c = np.concatenate(([0], np.cumsum(mid)))
        good = (c[win:] - c[:-win]) >= 13
        g = np.concatenate(([0], np.cumsum(good)))
        idx = np.arange(n)
        cover = (g[np.clip(idx + 1, 0, len(good))] - g[np.clip(idx - win + 1, 0, len(good))]) > 0
        zs = x[mid & cover]
        if len(zs) >= 32:
            hz = np.bincount((zs + 128) >> 2, minlength=64).astype(float)
            Z = centre(hz, int(np.argmax(np.convolve(hz, [1, 2, 1], 'same'))))
    L, H = int(round(L)), int(round(H))
    Z = int(round(Z)) if Z is not None else None
    thr = int((L + (Z if Z is not None else H)) / 2)
    return Levels(L, H, Z, thr, max((H - L) // 16, 2))


def levels_fine(x):
    """Levels from a histogram with 1-count bins (smoothed over 5 counts): for captures whose swing is
    too small for the 4-count bins (levels 10 codes apart). L = lowest peak, H = highest peak, Z = the
    biggest peak between them; a peak needs 2 % of the samples within +-2 counts."""
    n = len(x)
    h = np.bincount(np.asarray(x) + 128, minlength=256).astype(float)
    sm = np.convolve(h, np.ones(5), 'same')
    peaks = [b for b in range(2, 254) if sm[b] >= 0.02 * n and sm[b] == sm[b - 3:b + 4].max()
             and sm[b] > sm[b - 4] and sm[b] > sm[b + 4]]
    if len(peaks) < 2:
        return None
    L, H = peaks[0] - 128, peaks[-1] - 128
    Z = max(peaks[1:-1], key=lambda b: sm[b]) - 128 if len(peaks) > 2 else None
    thr = int((L + (Z if Z is not None else H)) / 2)
    return Levels(L, H, Z, thr, max((H - L) // 16, 2))


def levels(x):
    c = fw_clusters(x)
    if len(c) < 2:
        return None
    L, H = c[0], c[-1]
    Z = c[1] if len(c) >= 3 else None
    thr = int((c[0] + c[1]) / 2)                  # C division truncates toward zero
    band = max((H - L) // 16, 2)
    return Levels(L, H, Z, thr, band)


# ---- emulation of a slower capture ----------------------------------------------------------------

def emulate(x, step, phase=0.0, ppm=0.0, kind='lin'):
    """Samples of x at positions phase + n * step * (1 + ppm / 1e6) (in samples of x).
    kind 'zoh': the nearest stored sample (edges stay as sharp as stored);
    kind 'lin': linear interpolation (turns every stored edge into a ramp one stored sample long).
    Integer step and phase with ppm 0 give plain decimation with either kind.
    ppm > 0: the scope's sample clock is slow against the transmitter (fewer samples per bit).
    Returns (samples as integers, positions)."""
    st = step * (1.0 + ppm * 1e-6)
    n = int(np.floor((len(x) - 1 - phase) / st)) + 1
    pos = phase + np.arange(n) * st
    if kind == 'zoh':
        idx = np.floor(pos + 0.5).astype(np.int64).clip(0, len(x) - 1)
        y = x[idx]
    else:
        i0 = np.floor(pos).astype(np.int64).clip(0, len(x) - 2)
        f = pos - i0
        y = np.rint(x[i0] * (1 - f) + x[i0 + 1] * f).astype(np.int64)
    return y, pos


# ---- the firmware's decoder, ported ---------------------------------------------------------------

def fw_decode(x, thr, spb, band=None, minrun=1, fix1=False):
    """fw/decoder.c dec_feed, 8 data bits, 2 stop bits. band: hysteresis half band of the slicer in
    front of it (None = no slicer), minrun its minimum run. fix1: decide the start bit on the edge
    sample when its centre is not in the future (needed at 1 sample per bit, where the unmodified
    decoder waits for a centre that has already passed)."""
    ev = []
    spb_q8 = int(round(spb * 256))
    state = 0
    idle_run = start = next_q8 = bit = value = all_low = need_idle = after_brk = 0
    hist = 7
    need_brk = max(spb_q8 >> 9, 2)
    slev, pend = 2, 0
    if band is not None:
        slo, shi = thr - band, thr + band + 1

    for i in range(len(x)):
        s = x[i]
        if band is not None:
            if slev > 1:
                slev = 1 if s * 2 > slo + shi else 0
            else:
                other = (s <= slo) if slev else (s >= shi)
                if not other:
                    pend = 0
                else:
                    pend += 1
                    if pend >= minrun:
                        slev ^= 1
                        pend = 0
            s = 127 if slev else -128
        level = 1 if s > thr else 0
        hist = ((hist << 1) | level) & 7
        decide = -1
        if state == 0:
            if level:
                idle_run += 1
                continue
            if not (hist & 2):
                continue
            if need_idle and (idle_run << 8) < spb_q8:
                continue
            need_idle = 0
            if after_brk:
                ev.append(('M', min((idle_run << 10) // spb_q8, 255), i, i, ''))
                after_brk = 0
            state, start, bit, value, all_low = 1, i, 0, 0, 1
            next_q8 = (i << 8) - 128 + (spb_q8 >> 1)
            if fix1 and ((next_q8 + 128) >> 8) <= i:
                decide = level
            else:
                continue
        elif state == 1:
            centre = (next_q8 + 128) >> 8
            if spb_q8 >= (4 << 8):
                if i == centre + 1:
                    decide = 1 if ((hist & 1) + ((hist >> 1) & 1) + ((hist >> 2) & 1)) >= 2 else 0
            elif i == centre:
                decide = level
            if decide < 0:
                continue
        else:                                      # break
            if not level:
                idle_run = 0
                continue
            idle_run += 1
            if idle_run < need_brk:
                continue
            bits = ((i + 1 - idle_run - start) << 8) // spb_q8
            ev.append(('K', min(bits, 255), start, i, ''))
            state, after_brk = 0, 1
            continue

        # bit_decided
        b = bit
        bit += 1
        next_q8 += spb_q8
        if b == 0:
            if decide:
                state, idle_run = 0, 0
            continue
        if b <= 8:
            if decide:
                value |= 1 << (b - 1)
                all_low = 0
            continue
        if not decide:
            if all_low and b == 9:
                state, idle_run = 2, 0
                continue
            ev.append(('X', value, start, i, ''))
            state, idle_run, need_idle = 0, 0, 1
            continue
        if b == 10:
            ev.append(('B', value, start, i, ''))
            state, idle_run = 0, 0
    return ev


# ---- full-rate reference -------------------------------------------------------------------------

def gold_decode(x, lv, spb):
    """Reference decode at full rate (spb = 4 or 5, integer). The start is the first sample more
    than half way from the resting level (driven mark H or released Z) to L; every bit is decided
    on the mean of its middle samples against (L + H) / 2; a stop bit is a mark when its middle is
    above the firmware threshold (a released bus counts as mark)."""
    L, H, Z, T0 = lv.L, lv.H, lv.Z, lv.thr_fw
    Tm = (L + H) / 2.0
    zh = (Z + H) / 2.0 if Z is not None else None
    n = len(x)
    ev = []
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
            ev.append(('M', min(int((i - after_brk) * 4 / spb), 255), i, i, ''))
            after_brk = -1
        if s1 > T0 and s2 > T0:
            ev.append(('B', val, i, i + 11 * spb - 1, ''))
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
            ev.append(('K', min((end - i) // spb, 255), i, end, ''))
            after_brk = end
            i = j + 1
            base = H
            mark_run = spb
            continue
        ev.append(('X', val, i, i + 11 * spb - 1, ''))
        need_idle = 1
        mark_run = 0
        i += 9 * spb
    return ev


# ---- 2 samples per bit, on amplitudes ------------------------------------------------------------

def released_mask(y, lv, win=16, need=12):
    """True for samples that belong to a released RS-485 bus: the sample is at the level Z (between L
    and H) and so are at least `need` of some `win` samples in a row around it (interference spikes
    may knock a few out). Data does that only if every transition is sampled at exactly the released
    level. (A streaming decoder needs a delay line of `win` samples for this.)"""
    n = len(y)
    if lv.Z is None or n < win:
        return np.zeros(n, dtype=bool)
    zm = max(4.0, 0.15 * (lv.H - lv.L))
    inz = np.abs(np.asarray(y) - lv.Z) <= zm
    c = np.concatenate(([0], np.cumsum(inz)))
    good = (c[win:] - c[:-win]) >= need            # windows starting at 0 .. n - win
    g = np.concatenate(([0], np.cumsum(good)))
    idx = np.arange(n)
    lo = np.clip(idx - win + 1, 0, len(good))
    hi = np.clip(idx + 1, 0, len(good))
    return inz & ((g[hi] - g[lo]) > 0)


def _median(v):
    v = sorted(v)
    return v[len(v) // 2]


def amp2_decode(y, lv):
    """2 samples per bit. A bit is decided on the two samples that lie in it, weighted by how well
    each of them read the start bit of the slot (3:1, 1:1 or 1:3), against the middle of the two
    levels: a sample that fell on an edge (mid level) is outvoted by its partner in the middle of the
    bit, and with equal weights a noise spike has to be a whole swing high to flip a bit.
    Levels: the capture's lowest and highest level to begin with; after every break the low level of
    that break and the level of the mark after it (two transmitters on one bus need not drive the
    same levels); while the line rests (4 steady samples) the resting level is the mark level.
    Start: the first sample more than half way down from the resting level whose pair is low on
    balance; a sample that has only begun to fall (20 %) starts the slot when the pair after it is not
    low any more (a start bit shorter than two samples). Single-sample dips are not start bits.
    A bit whose two samples contradict each other with equal weights means the sampling instant has
    walked over the bit edges inside this slot; the slot is flagged weak ('W'). Which of the two
    samples belongs to the bit is settled by the slot spacing: with slots sent back to back, the next
    start arrives one sample late (trust the 2nd sample) or early (trust the 1st). Until then, and
    afterwards for the rest of the capture, the direction last learned is used.
    A released RS-485 bus (released_mask) is a mark; from there a start needs two samples below the
    firmware threshold."""
    Lg, Hg, Z, T0g = lv.L, lv.H, lv.Z, lv.thr_fw
    swg = float(Hg - Lg)
    L, H = float(Lg), float(Hg)
    zm = max(4.0, 0.15 * swg)
    rel = released_mask(y, lv)
    y = [int(v) for v in y]
    n = len(y)
    ev = []
    i = 0
    base = H                                       # resting at a driven mark (H) or released (Z)
    after_brk, brk_lo = -1, 0.0
    drift = 0                                      # +1: trust the 2nd sample of a pair, -1: the 1st
    last_start, spacing, steady = -1, 0, 0
    pend = None                                    # (event index, value if early, value if late)
    while i < n - 2:
        if rel[i]:
            base = Z
            L, H = float(Lg), float(Hg)
            last_start = -1
            i += 1
            continue
        a, b, c = y[i], y[i + 1], y[i + 2]
        sw = H - L
        Tm2 = L + H
        if base != Z:
            if i >= 3:                             # resting level = mark level of whoever drives
                w0, w1, w2 = y[i - 3], y[i - 2], y[i - 1]
                m = (w0 + w1 + w2 + a) / 4.0
                if max(w0, w1, w2, a) - min(w0, w1, w2, a) <= 0.12 * swg and abs(m - H) > 0.1 * swg \
                        and m - L >= 0.3 * swg:
                    H = m
                    sw = H - L
                    Tm2 = L + H
            if 2 * a < Tm2:
                begun = a + b < Tm2
            elif a < H - 0.2 * sw:
                begun = a + b < Tm2 and not b + c < Tm2
            else:
                begun = False
            if begun and Z is not None and abs(a - Z) <= zm and abs(b - Z) <= zm:
                begun = False                      # two samples at the released level: the driver let go
        else:
            if Z is not None and a > Z + zm and b > Z + zm:
                base = H                           # driven again
                H = max((a + b) / 2.0, L + 0.3 * swg)
                i += 1
                continue
            begun = a < T0g and b < T0g
        if not begun:
            i += 1
            continue
        if i + 21 >= n:
            break
        if after_brk >= 0 and i - after_brk >= 1:  # levels of this packet: its break and its mark
            hp = _median(y[after_brk:i])
            if hp - brk_lo >= 0.3 * swg:
                L, H = float(brk_lo), float(hp)
        sw = H - L
        Tm2 = L + H
        T0 = L + 0.3 * sw
        a, b = y[i], y[i + 1]
        # slot spacing: settles a slot left open, and the drift direction
        if last_start >= 0:
            d = i - last_start
            if steady >= 3 and abs(d - spacing) == 1:
                drift = 1 if d > spacing else -1
                if pend is not None and pend[0] < len(ev) and ev[pend[0]][0] in 'BX':
                    t = ev[pend[0]]
                    ev[pend[0]] = (t[0], pend[1] if drift > 0 else pend[2], t[2], t[3], t[4])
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
            ev.append(('M', min((i - after_brk) * 2, 255), i, i, ''))
            after_brk = -1
        stop1 = wa * a + wb * b > (wa + wb) * T0
        if stop1 and prev == 0 and a < T0 < b:
            drift = 1                              # tail of data bit 7 in the stop bit: the grid is early
            val = v_early if open_ else val
            open_ = 0
        base = H
        if stop1 and c > T0:
            if open_:
                pend = (len(ev), v_early, v_late)
            ev.append(('B', val, i, i + 20, 'W' if weak else ''))
            i += 21
            continue
        if val == 0 and not stop1:                 # break: until two samples are well above its level
            lb = _median(y[i + 2:i + 18])
            te = lb + 0.3 * swg
            j = i + 18
            while j < n - 1 and not (y[j] > te and y[j + 1] > te) and not rel[j]:
                j += 1
            if j >= n - 1:
                break
            last_start = -1
            if rel[j]:                             # ... or the bus was released
                i = j
                continue
            ev.append(('K', min((j - i) // 2, 255), i, j, ''))
            after_brk = j
            brk_lo = _median(y[i + 2:max(j - 1, i + 3)])
            H = max(float(_median(y[j:j + 2])), lb + 0.3 * swg)
            L = float(brk_lo)
            i = j + 1
            continue
        if stop1:                                  # 2nd stop bit low: the next start came early
            drift = -1
            ev.append(('X', v_late if weak else val, i, i + 20, 'W' if weak else ''))
            i += 20
            continue
        ev.append(('X', val, i, i + 20, 'W' if weak else ''))
        i += 18
        while i < n and y[i] <= T0 and not rel[i]:  # wait for a mark
            i += 1
    return ev


# ---- 1 sample per bit, on amplitudes --------------------------------------------------------------

def amp1_decode(y, lv, track=True, slipflag=True):
    """1 sample per bit. Every sample sits at one fixed place in its bit. When that place is on the
    bit edges, the sample of a transition is mid level (how far the edge has got: tf for falling, tr
    for rising edges, 1.0 = finished). Decisions are made against the level of the PREVIOUS bit: a
    transition is seen when the sample has moved more than half of the excursion transitions
    currently show. With tf = tr = 1 that is a plain mid-level threshold.

    Levels: the capture's lowest and highest level to begin with; after every break the low level of
    that break and the level of the mark after it (two transmitters on one bus need not drive the
    same levels); while the line rests (4 steady samples) the resting level is the mark level.

    track=True:
      - rising edges: tr follows the excursion of every detected rising transition (gain 1/2). While
        transitions are clean, pr follows the excursion of the sample just BEFORE each one: when that
        grows past 0.3 the rising edge is showing in the earlier sample and tr is set to it. The end
        of a break sets tr the same way.
      - falling edges: the start edge of every slot measures tf directly. An excursion above half the
        swing always starts a slot; one between 0.3 and 0.5 does so only while rising edges show
        mid-level samples too (otherwise it is the tail of the stop bit), and only if the next sample
        is not back at mark (a glitch).
      So the frame moves one sample earlier, at a slot boundary, when the sampling instant walks onto
      the edges slowly enough to be seen, and no bit is lost.
    track=False: fixed mid-level decisions (what a threshold decoder with good framing would do).

    Framing: both stop bits are checked. A solid low 2nd stop bit after a high 1st one is taken as the
    start of the next slot: a sample was skipped somewhere in the slot, which is flagged ('X').
    slipflag: a slot whose distance to the next start differs by one sample from a steady slot spacing
    is flagged 'S' (a sample was repeated or skipped inside it).
    A released RS-485 bus (released_mask) is a mark; from there a start needs a sample near L."""
    Lg, Hg, Z = lv.L, lv.H, lv.Z
    swg = float(Hg - Lg)
    L, H = float(Lg), float(Hg)
    sw = H - L
    Tm = (L + H) / 2.0
    zm = max(4.0, 0.15 * swg)
    rel = released_mask(y, lv)
    y = [int(v) for v in y]
    n = len(y)
    ev = []
    tf = tr = 1.0
    pr = 0.0
    G = 0.5
    base = H                                       # resting at a driven mark (not Z) or released (Z)
    after_brk, brk_lo = -1, 0.0
    last_start = -1
    spacing, steady = 0, 0
    i = 0

    def set_levels(lo, hi):
        nonlocal L, H, sw, Tm
        if hi - lo >= 0.3 * swg:
            L, H = float(lo), float(hi)
            sw = H - L
            Tm = (L + H) / 2.0

    def note_start(i):
        nonlocal last_start, spacing, steady
        if last_start >= 0:
            d = i - last_start
            if d == spacing:
                steady += 1
            elif slipflag and steady >= 4 and abs(d - spacing) == 1 and ev and ev[-1][0] in 'BX' \
                    and ev[-1][2] == last_start:
                t = ev[-1]
                ev[-1] = (t[0], t[1], t[2], t[3], t[4] + 'S')
            else:
                spacing, steady = d, 0
        last_start = i

    def start_hit(i):
        """Does sample i (line resting at driven mark) begin a slot? Returns the excursion or -1."""
        e = (H - y[i]) / sw
        if not track:
            thr = 0.5
        elif tf < 0.9:                             # falling edges are showing mid-level samples
            thr = tf / 2
        elif tr < 0.9 or pr > 0.2:                 # rising edges are: a small dip can be the start edge
            thr = 0.3
        else:
            thr = 0.5
        if e <= thr:
            return -1.0
        if track and e < 0.65 and i + 1 < n and (y[i + 1] - L) / sw > e + 0.35:
            return -1.0                            # back at mark at once: a glitch, not a start edge
        if Z is not None and abs(y[i] - Z) <= zm and i + 1 < n and abs(y[i + 1] - Z) <= zm:
            return -2.0                            # two samples at the released level: the driver let go
        return e

    def let_go():
        nonlocal base, tf, tr, pr, last_start, steady
        base = Z
        set_levels(Lg, Hg)
        tf = tr = 1.0
        pr = 0.0
        last_start = -1
        steady = 0

    while i < n:
        s = y[i]
        # ---- idle: look for a start
        if rel[i]:
            if base != Z or H != Hg or L != Lg:
                let_go()
            i += 1
            continue
        if base != Z:
            if i >= 3:                             # resting level = mark level of whoever drives
                w0, w1, w2 = y[i - 3], y[i - 2], y[i - 1]
                m = (w0 + w1 + w2 + s) / 4.0
                if max(w0, w1, w2, s) - min(w0, w1, w2, s) <= 0.12 * swg and abs(m - H) > 0.1 * swg \
                        and m - L >= 0.3 * swg:
                    set_levels(L, m)
                    tf = tr = 1.0
                    pr = 0.0
            e = start_hit(i)
            if e == -2.0:
                let_go()
        else:
            if s > Z + zm and i + 1 < n and y[i + 1] > Z + zm:
                base = H                           # driven again
                set_levels(L, max((s + y[i + 1]) / 2.0, L + 0.3 * swg))
                i += 1
                continue
            e = 1.0 if (Z - s) / float(Z - Lg) > 0.7 else -1.0
        if e < 0:
            i += 1
            continue
        if i + 10 >= n:
            break
        # ---- slot: sample i is the start edge
        while True:
            start = i
            if after_brk >= 0 and start - after_brk >= 1:   # levels of this packet: its break, its mark
                set_levels(brk_lo, _median(y[after_brk:start]))
                e = (H - y[start]) / sw
            weak0 = 0
            if track:
                ee = min(max(e, 0.0), 1.0)
                if ee < 0.8 and tf >= 0.9:         # a start that is not solid although edges were clean:
                    weak0 = 1                      # the edge zone begins here, or it was a noise spike
                tf = 1.0 if ee >= 0.9 else max(ee, 0.3)
                if ee <= 0.5 and tr >= 0.9:        # taken on a small dip: rising edges show as much
                    tr = tf
            elif e < 0.8:
                weak0 = 1
            prev, val, weak = 0, 0, weak0
            pre_e = -1.0                           # excursion of the last sample that was no transition
            ok, nxt = True, -1.0
            for k in range(1, 11):
                s = y[start + k]
                if k == 10 and prev:               # 2nd stop bit: may already be the next start edge
                    nxt = start_hit(start + 10)
                    if nxt >= 0:
                        break
                if prev:
                    e2 = (H - s) / sw
                    t = tf
                else:
                    e2 = (s - L) / sw
                    t = tr
                trans = e2 > t / 2
                if abs(e2 - t / 2) < 0.12:
                    weak = 1
                if trans:
                    if track:
                        ee = max(min(e2, 1.0), 0.3)
                        if prev:
                            tf += G * (ee - tf)
                        elif tr >= 0.9 and ee >= 0.9 and pre_e >= 0:
                            pr += G * (pre_e - pr)  # clean rise: what did the sample before show?
                            if pr > 0.3:
                                tr = pr
                                pr = 0.0
                        else:
                            tr += G * (ee - tr)
                    prev ^= 1
                    pre_e = -1.0
                else:
                    pre_e = min(max(e2, 0.0), 1.0) if not prev else -1.0
                if k <= 8:
                    val |= prev << (k - 1)
                elif k == 9 and not prev:
                    ok = False
                    break
            base = H
            if not ok and val == 0:                # break: until two samples are well above its level
                lb = _median(y[start + 1:start + 9])
                te = lb + 0.3 * swg
                j = start + 9
                while j < n and not rel[j] and not (y[j] > te and (j + 1 >= n or y[j + 1] > te)):
                    j += 1
                if j >= n:
                    i = n
                    break
                if rel[j]:                         # ... or the bus was released
                    i = j
                    let_go()
                    break
                ev.append(('K', min(j - start, 255), start, j, ''))
                after_brk = j
                brk_lo = _median(y[start + 1:max(j - 1, start + 2)])
                set_levels(brk_lo, max(float(y[j]), brk_lo + 0.3 * swg))
                last_start = -1
                steady = 0
                tf = tr = 1.0
                pr = 0.0
                if track:                          # the sample before the end of the break: was the
                    pe = (y[j - 1] - L) / sw       # rising edge already showing in it?
                    if 0.25 < pe < 0.9:
                        tr = pe
                i = j + 1
                break
            if after_brk >= 0:
                ev.append(('M', min((start - after_brk) * 4, 255), start, start, ''))
                after_brk = -1
            note_start(start)
            if ok and nxt < 0:                     # 1st stop bit high, 2nd not a start
                ev.append(('B' if prev else 'X', val, start, start + 10, 'W' if weak else ''))
                i = start + 11
                if not prev:
                    while i < n and y[i] <= Tm and not rel[i]:    # wait for a mark
                        i += 1
                break
            if ok:                                 # the 2nd stop bit is the next start edge
                planned = track and nxt < 0.65
                ev.append(('B' if planned else 'X', val, start, start + 10, 'W' if weak else ''))
                i = start + 10
                e = nxt
                if i + 10 >= n:
                    i = n
                    break
                continue                           # decode the next slot from this sample
            ev.append(('X', val, start, start + 9, 'W' if weak else ''))
            i = start + 9
            while i < n and y[i] <= Tm and not rel[i]:            # wait for a mark
                i += 1
            break
    return ev


# ---- packets (the rules of fw/packets.c) ----------------------------------------------------------

def packets(ev):
    """List of dicts: brk (bool), bytes (values), types, first (index of the first byte event)."""
    out = []
    i, n = 0, len(ev)
    while i < n:
        brk = False
        if ev[i][0] == 'K':
            brk = True
            i += 1
        if i < n and ev[i][0] == 'M':
            i += 1
        first = i
        while i < n and ev[i][0] in 'BX':
            i += 1
        if i < n and ev[i][0] == 'M' and i > first:
            i += 1
        if i > first:
            out.append({'brk': brk, 'bytes': [e[1] for e in ev[first:i] if e[0] in 'BX'],
                        'errs': sum(e[0] == 'X' for e in ev[first:i]), 'first': first,
                        't': ev[first][2]})
        elif i == first and not brk and i < n and ev[i][0] == 'M':
            i += 1
    return out


def rdm_cs(p):
    """1 checksum OK, 0 bad, -1 not an RDM message / not complete."""
    b = p['bytes']
    if not p['brk'] or len(b) < 3 or b[0] != 0xCC:
        return -1
    ln = b[2]
    if ln < 24 or len(b) < ln + 2:
        return -1
    return 1 if (sum(b[:ln]) & 0xFFFF) == (b[ln] << 8 | b[ln + 1]) else 0


# ---- scoring -------------------------------------------------------------------------------------

FIELDS = ['ref', 'right', 'right_flag', 'wrong_flag', 'wrong_silent', 'missing', 'extra', 'extra_flag',
          'brk_ref', 'brk_found', 'brk_extra', 'rdm_ref', 'rdm_ok', 'rdm_ok_wrong']


def score(ref, dec, pos, bit, t_lo=None, t_hi=None):
    """ref: reference events with start / end in reference time units; dec: decoded events with sample
    indexes into the low-rate stream; pos[idx] = reference time of that sample; bit = bit length in
    reference time units. Only reference events that lie fully inside [t_lo, t_hi] are scored.
    A decoded byte belongs to a reference byte when it starts between 0.6 bit before and 1.6 bit after
    the reference start edge."""
    t_lo = pos[0] + bit if t_lo is None else t_lo
    t_hi = pos[-1] - bit if t_hi is None else t_hi
    r = dict.fromkeys(FIELDS, 0)
    rb = [e for e in ref if e[0] in 'BX']
    db = [(pos[e[2]], e) for e in dec if e[0] in 'BX']
    used = [False] * len(db)
    j0 = 0
    ref_spans = []
    for e in rb:
        t = e[2]
        inside = t >= t_lo and e[3] <= t_hi
        best, bd = -1, 1e18
        while j0 < len(db) and db[j0][0] < t - 0.6 * bit:
            j0 += 1
        j = j0
        while j < len(db) and db[j][0] <= t + 1.6 * bit:
            d = abs(db[j][0] - t - 0.5 * bit)
            if not used[j] and d < bd:
                best, bd = j, d
            j += 1
        if best >= 0:
            used[best] = True
        ref_spans.append((t, e[3]))
        if not inside or e[0] == 'X':
            continue                               # outside the window or uncertain at full rate
        r['ref'] += 1
        if best < 0:
            r['missing'] += 1
            continue
        d = db[best][1]
        flagged = d[0] == 'X' or d[4] != ''
        if d[1] == e[1]:
            r['right_flag' if flagged else 'right'] += 1
        else:
            r['wrong_flag' if flagged else 'wrong_silent'] += 1
    for j, (t, d) in enumerate(db):
        if used[j] or t < t_lo or t > t_hi - 11 * bit:
            continue
        r['extra_flag' if (d[0] == 'X' or d[4] != '') else 'extra'] += 1

    rk = [e for e in ref if e[0] == 'K' and e[2] >= t_lo and e[3] <= t_hi]
    dk = [pos[e[2]] for e in dec if e[0] == 'K']
    usedk = [False] * len(dk)
    r['brk_ref'] = len(rk)
    for e in rk:
        for j, t in enumerate(dk):
            if not usedk[j] and abs(t - e[2]) <= 2.5 * bit:
                usedk[j] = True
                r['brk_found'] += 1
                break
    r['brk_extra'] = sum(1 for j, t in enumerate(dk) if not usedk[j] and t_lo <= t <= t_hi - 30 * bit)

    ref_ok = [tuple(p['bytes'][:p['bytes'][2] + 2]) for p in packets(ref) if rdm_cs(p) == 1
              and p['t'] >= t_lo and p['t'] + (p['bytes'][2] + 2) * 11 * bit <= t_hi]
    r['rdm_ref'] = len(ref_ok)
    pool = list(ref_ok)
    for p in packets(dec):
        if rdm_cs(p) != 1:
            continue
        key = tuple(p['bytes'][:p['bytes'][2] + 2])
        if key in pool:
            pool.remove(key)
            r['rdm_ok'] += 1
        elif pos[p['t']] >= t_lo and pos[p['t']] + len(key) * 11 * bit <= t_hi:
            r['rdm_ok_wrong'] += 1
    return r


def add(total, r):
    for k in FIELDS:
        total[k] = total.get(k, 0) + r[k]
    return total


def fmt_ev(ev, limit=None):
    out = []
    for e in ev[:limit]:
        if e[0] == 'K':
            out.append('BRK(%d)' % e[1])
        elif e[0] == 'M':
            out.append('MAB(%d)' % e[1])
        else:
            out.append('%02X%s%s' % (e[1], '!' if e[0] == 'X' else '', e[4].lower()))
    return ' '.join(out)


# ---- truth ---------------------------------------------------------------------------------------

def bus_truth(name, spb):
    """Reference events of a real bus capture at full rate: gold_decode, with a byte kept as truth
    only when it is certified: part of an RDM message whose checksum is right, or read the same by
    the firmware decoder both behind the slicer and plain. Other bytes become type 'X' (not scored).
    Returns (samples, levels, events)."""
    if os.path.exists(os.path.join(DEVICE, name + '.bin')):
        x = load(os.path.join(DEVICE, name + '.bin'), DEV_TAIL)
    else:
        x = load(name)
    lv = levels(x)
    gold = gold_decode(x, lv, spb)
    a = fw_decode(x, lv.thr_fw, spb, band=lv.band, minrun=max(int(spb * 256) >> 10, 2))
    b = fw_decode(x, lv.thr_fw, spb)
    cert = set()
    for p in packets(gold):
        if rdm_cs(p) == 1:
            cert.update(range(p['first'], p['first'] + p['bytes'][2] + 2))

    def has(evs, e):
        return any(f[0] == 'B' and f[1] == e[1] and abs(f[2] - e[2]) <= 2 for f in evs)

    out = []
    for i, e in enumerate(gold):
        if e[0] == 'B' and i not in cert and not (has(a, e) and has(b, e)):
            e = ('X',) + e[1:]
        out.append(e)
    return x, lv, out


GEN_PERIOD, GEN_BREAK, GEN_MAB, GEN_SLOT, GEN_SLOTS = 8192.0, 176.0, 12.0, 44.0, 181


def device_truth(x, ts):
    """Reference events (times in microseconds) of a capture of the scope's generator playing the
    known frame: break 176 us, mark 12 us, start code 0 and slots 1..180 (value = slot number), 44 us
    each, every 8192 us. x: samples with DMX polarity (already inverted), ts: sample period in us.
    The grid is anchored on the end of the first complete-looking break (a low run of 150..200 us)."""
    lv = levels(x)
    low = x < (lv.L + lv.H) / 2.0
    d = np.diff(low.astype(np.int8))
    falls = np.nonzero(d == 1)[0] + 1              # first low sample
    rises = np.nonzero(d == -1)[0] + 1             # first high sample
    anchor = None
    for f in falls:
        r = rises[rises > f]
        if len(r) and 150.0 <= (r[0] - f) * ts <= 200.0:
            anchor = r[0] * ts - 0.5 * ts          # end of the break
            break
    if anchor is None:
        return lv, None
    t_end = len(x) * ts
    k0 = int(np.floor((0 - anchor) / GEN_PERIOD)) - 1
    ev = []
    for k in range(k0, int(t_end / GEN_PERIOD) + 2):
        be = anchor + k * GEN_PERIOD
        ev.append(('K', int(GEN_BREAK / 4), be - GEN_BREAK, be, ''))
        ev.append(('M', int(GEN_MAB), be + GEN_MAB, be + GEN_MAB, ''))
        for s in range(GEN_SLOTS):
            t = be + GEN_MAB + s * GEN_SLOT
            ev.append(('B', s, t, t + GEN_SLOT - 0.5 * ts, ''))
    ev = [e for e in ev if e[3] > -GEN_SLOT and e[2] < t_end + GEN_SLOT]
    return lv, ev
