"""From samples to logic levels, for the protocols other than DMX: the threshold, the slicer, and the
bit time measured from the record.

These follow fw/decoder.c (th_estimate, th_range, slice_feed, ab_estimate_q8) and what
fw/decode_ui.c does with them, with three differences that a PC can afford:

  - a level that holds less than 1/64 of the samples (one short frame in a long record) is still
    found: the search is repeated with a smaller share before it gives up;
  - the slicer's output is not late: the firmware's lags by its minimum pulse length and takes
    that off the positions afterwards, here an edge stays at the sample it happened at;
  - the bit time is looked for among runs of up to 4096 samples, not 63.
"""
import numpy as np

from .core import NoBitRate, NoLevels, UnsupportedRate, as_codes

SHARES = (64, 256, 1024)        # a level holds at least 1/64 of the samples (the firmware's rule); then less
MAX_RUN = 4096                  # samples: a longer run is an idle line, not a row of bits
MIN_SAMPLES_PER_BIT = 2.5       # below this a bit cannot be read reliably (the firmware's limit)


def clusters(x, share=64):
    """Centres of the populated runs of 4-code bins, lowest first: a level holds at least 1/share of
    the samples, and bins side by side are one level."""
    x = np.asarray(x)
    bins = np.bincount((x + 128) >> 2, minlength=64)
    least = max(len(x) // share, 2 if share > 64 else 1)
    out, b = [], 0
    while True:
        while b < 64 and bins[b] < least:
            b += 1
        if b >= 64:
            return out
        peak = b
        while b < 64 and bins[b] >= least:
            if bins[b] > bins[peak]:
                peak = b
            b += 1
        out.append(peak * 4 + 2 - 128)


def find_threshold(x, differential=False):
    """(threshold, half band) for a row of codes: the threshold lies midway between the lowest level
    and the next one above it (the idle level of a released RS-485 bus, or mark), the band is 1/16 of
    the swing and at least 2 codes. differential: the codes are a wire pair's difference; when its
    levels lie on both sides of zero it is decided at 0, as a receiver does. NoLevels for a row that
    does not show two levels."""
    found = []
    for share in SHARES:
        found = clusters(x, share)
        if len(found) >= 2:
            break
    if len(found) < 2:
        raise NoLevels("the samples do not show two signal levels (a flat line, or a signal too small on the screen)")
    low, high = found[0], found[-1]
    band = max((high - low) // 16, 2)
    if differential and low < -band and high > band:
        return 0, band
    return int((found[0] + found[1]) / 2), band


def slice_levels(x, threshold, band=0, minrun=1):
    """The codes as levels (numpy uint8, 1 = above the threshold). A level changes only when a sample
    leaves the band threshold +- band on the other side, and only when `minrun` samples in a row do
    so: shorter pulses are dropped. The first sample takes the nearer side."""
    x = np.asarray(x)
    n = len(x)
    low, high = threshold - band, threshold + band + 1
    side = np.zeros(n, dtype=np.int8)               # +1 at or above the band, -1 at or below it, 0 inside
    side[x >= high] = 1
    side[x <= low] = -1
    first = 1 if 2 * int(x[0]) > low + high else 0
    change = np.flatnonzero(np.diff(side)) + 1
    starts = np.concatenate(([0], change))
    lengths = np.diff(np.concatenate((starts, [n])))
    keep = (side[starts] != 0) & (lengths >= minrun)
    wants = (side[starts[keep]] > 0).astype(np.int64)
    before = np.concatenate(([first], wants[:-1]))
    toggles = np.zeros(n, dtype=np.int64)
    toggles[starts[keep][wants != before]] = 1
    return ((first + np.cumsum(toggles)) & 1).astype(np.uint8)


def digital(samples, inverted=False, differential=False, minrun=1):
    """One wire as levels: validated, thresholded with the band, turned over for an inverted line.
    Raises BadSamples or NoLevels."""
    x = as_codes(samples)
    threshold, band = find_threshold(x, differential)
    level = slice_levels(x, threshold, band, minrun)
    return (1 - level).astype(np.uint8) if inverted else level


def run_lengths(level):
    """The lengths of the whole runs of equal levels: the first and the last run of the record are
    left out, because their other end was not seen."""
    change = np.flatnonzero(np.diff(np.asarray(level).astype(np.int8)))
    return np.diff(change)


def auto_samples_per_bit(level):
    """Samples per bit measured from the runs between level changes, or 0.0 when there are too few.

    The shortest run that makes up at least 1/16 of all runs (and occurs twice) is about one bit;
    runs of a single sample are glitches. The answer is the bit time near it - 0.75 to 1.5 times,
    so that a run one sample short still fits and twice the bit time stays out of reach - that
    brings every run closest to a whole number of bits."""
    runs = run_lengths(level)
    runs = runs[(runs >= 2) & (runs < MAX_RUN)]
    if len(runs) == 0:
        return 0.0
    lengths, counts = np.unique(runs, return_counts=True)
    need = max(int(counts.sum()) // 16, 2)
    common = lengths[counts >= need]
    if len(common) == 0:
        return 0.0
    m = int(common[0])
    use = lengths <= 16 * m                          # longer ones are pauses between bytes
    lengths, counts = lengths[use].astype(np.int64), counts[use].astype(np.int64)
    period = np.arange((m << 8) * 3 // 4, (m << 8) * 3 // 2 + 1, 4, dtype=np.int64)       # 8.8 fixed point, as the firmware
    in_bits = (lengths[None, :] << 16) // period[:, None]
    frac = in_bits & 0xFF
    cost = (np.minimum(frac, 256 - frac) * counts[None, :]).sum(axis=1)
    return float(period[int(np.argmin(cost))]) / 256.0


def samples_per_bit(level, sample_rate, bit_rate=None, what="bit"):
    """Samples per bit for a bit-rate based protocol: from the rate given, or measured from the
    levels. Raises NoBitRate when nothing can be measured, UnsupportedRate below 2.5 samples per bit."""
    if bit_rate:
        spb = float(sample_rate) / float(bit_rate)
        if spb < MIN_SAMPLES_PER_BIT:
            raise UnsupportedRate(f"{sample_rate:g} Sa/s is {spb:.3g} samples per {what} at {bit_rate:g} bit/s: it takes "
                                  f"{MIN_SAMPLES_PER_BIT} or more. Use a faster time base.")
        return spb
    spb = auto_samples_per_bit(level)
    if not spb:
        raise NoBitRate("no bit time could be measured from this record (too few edges): set the bit rate by hand")
    if spb < MIN_SAMPLES_PER_BIT:
        raise UnsupportedRate(f"the shortest pulses are {spb:.3g} samples long: about {spb:.3g} samples per {what}, it takes "
                              f"{MIN_SAMPLES_PER_BIT} or more. Use a faster time base.")
    return spb
