"""Signal levels of a capture, found from its samples alone.

Ported from experiments/low_rate/lowrate.py (levels, levels2, released_mask) without change, so
that the decoders here work on the same numbers. Samples are signed 8-bit codes, mark high.

Both estimates use the firmware's histogram of 64 bins, 4 codes wide. With less than about 40 codes
between space and mark the two levels can fall together and nothing is found (the write-up's item
5); the caller then gets None and must not decode.
"""
from dataclasses import dataclass
from typing import Optional

import numpy as np


@dataclass(frozen=True)
class Levels:
    low: int                    # space: the driven low level
    high: int                   # mark: the driven high level
    released: Optional[int]     # level of an RS-485 bus that nobody drives, between the two; None if never seen
    mark_threshold: int         # above this a stop bit, or a resting line, counts as mark (a released bus does)


def _clusters(x):
    """Centres of the populated runs of bins, lowest first: a level holds at least 1/64 of the
    samples, and bins side by side are one level (fw/decoder.c)."""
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


def cluster_levels(x):
    """Levels for the reference decoder, as the firmware finds them: low = the lowest cluster, high =
    the highest, released = the second one when there are three or more. The mark threshold lies
    midway between the lowest cluster and the next. None when there are not two clusters."""
    c = _clusters(x)
    if len(c) < 2:
        return None
    return Levels(c[0], c[-1], c[1] if len(c) >= 3 else None, int((c[0] + c[1]) / 2))


def peak_levels(x):
    """Levels for amp2 and mid1: from the same histogram, but by its peaks, because at these rates
    noise between two levels can join them into one cluster. low = the lowest peak, high = the
    highest, each refined to the weighted mean of its bin and the two beside it.

    The released level is looked for only among samples that stay between the two for a while (13 of
    16 in a row inside the middle 60 % of the swing): a mid-level sample on a bit edge stands alone,
    a released bus does not. It is the most common level of those samples; None if there are fewer
    than 32. None for the whole result when the histogram has no two peaks.

    As in lowrate.py, the top bin (codes 124..127) is never taken as a peak: a capture whose mark
    level is clipped at the top of the screen gives None here."""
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
    return Levels(L, H, Z, int((L + (Z if Z is not None else H)) / 2))


def released_mask(y, lv, win=16, need=12):
    """True for the samples of a released RS-485 bus: the sample is at the released level and so are
    at least `need` of some `win` samples in a row around it. Data cannot do that: even with every
    transition sampled at mid level, a slot holds at most 10 such samples in a row before a solid
    stop bit."""
    n = len(y)
    if lv.released is None or n < win:
        return np.zeros(n, dtype=bool)
    zm = max(4.0, 0.15 * (lv.high - lv.low))
    inz = np.abs(np.asarray(y) - lv.released) <= zm
    c = np.concatenate(([0], np.cumsum(inz)))
    good = (c[win:] - c[:-win]) >= need            # windows starting at 0 .. n - win
    g = np.concatenate(([0], np.cumsum(good)))
    idx = np.arange(n)
    lo = np.clip(idx - win + 1, 0, len(good))
    hi = np.clip(idx + 1, 0, len(good))
    return inz & ((g[hi] - g[lo]) > 0)
