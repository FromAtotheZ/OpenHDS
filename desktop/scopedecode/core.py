"""The plain decode, step by step: which decoder a sample rate gets, the samples as codes, and one
pass of levels, decoder and packets over a row of codes. `scopedecode.decode()` is these three in
a row; `senders` runs the last one on parts of a record as well.
"""
import math
import numbers

import numpy as np

from . import decoders, levels, packets

BIT_RATE = 250_000          # DMX512 and RDM
RATE_TOLERANCE = 0.001      # the scope's sample rates are exact multiples of the bit rate; this much only
#                             absorbs rounding in the caller's number, not a sample rate that is really off


class DecodeError(ValueError):
    """The record cannot be decoded honestly."""


class UnsupportedRate(DecodeError):
    """No decoder for this sample rate."""


class NoLevels(DecodeError):
    """The samples do not show two signal levels."""


class BadSamples(DecodeError):
    """Not a one-dimensional row of signed 8-bit codes."""


class NoBitRate(DecodeError):
    """No bit time could be measured from the record (too few edges): the bit rate must be given."""


def decoder_for(sample_rate):
    """(name, samples per bit) of the decoder that takes this sample rate: ("mid1", 1), ("amp2", 2)
    or ("reference", n) with n a whole number from 4 up. UnsupportedRate for every other rate."""
    if isinstance(sample_rate, bool) or not isinstance(sample_rate, numbers.Real):
        raise UnsupportedRate(f"the sample rate must be a number of samples per second, not {sample_rate!r}")
    rate = float(sample_rate)
    if not math.isfinite(rate) or rate <= 0:
        raise UnsupportedRate(f"the sample rate must be a positive number, not {sample_rate!r}")
    ratio = rate / BIT_RATE
    n = int(round(ratio))
    if n < 1 or abs(ratio - n) > RATE_TOLERANCE * n:
        raise UnsupportedRate(f"{rate:g} Sa/s is {ratio:.4g} samples per bit at {BIT_RATE} bit/s: the decoders "
                              "need 1, 2 or a whole number from 4 up")
    if n == 3:
        raise UnsupportedRate(f"{rate:g} Sa/s is 3 samples per bit: no decoder was made or tried for that")
    return ("mid1", "amp2")[n - 1] if n <= 2 else "reference", n


def as_codes(samples, inverted=False):
    """The caller's samples as int64 codes with mark high (flipped for an inverted line: -128
    becomes +127, the top code). BadSamples for what is no row of signed 8-bit codes."""
    try:
        a = np.asarray(samples)
    except Exception as e:
        raise BadSamples(f"not an array of samples: {e}") from None
    if a.dtype.kind not in "iu":
        raise BadSamples(f"samples must be the raw signed 8-bit codes (whole numbers), not {a.dtype}")
    if a.ndim != 1 or a.size == 0:
        raise BadSamples(f"samples must be one row of codes, not an array of shape {a.shape}")
    if int(a.min()) < -128 or int(a.max()) > 127:
        raise BadSamples(f"samples must be signed 8-bit codes, -128..127; these go from {a.min()} to {a.max()} "
                         "(bytes read as unsigned? use dtype int8)")
    x = a.astype(np.int64)
    return np.minimum(-x, 127) if inverted else x


def decode_codes(x, name, spb, sample_rate):
    """One pass over mark-high codes with the decoder `name`: levels, events, packets. NoLevels when
    the codes do not show two levels."""
    lv = levels.cluster_levels(x) if name == "reference" else levels.peak_levels(x)
    if lv is None:
        raise NoLevels("the samples do not show two signal levels (a flat line, or a signal too small on the screen)")
    if name == "reference":
        events, cut_at = decoders.reference_decode(x, lv, spb)
    elif name == "amp2":
        events, cut_at = decoders.amp2_decode(x, lv)
    else:
        events, cut_at = decoders.mid1_decode(x, lv)
    return packets.build_packets(events, cut_at, len(x), spb, sample_rate, first_sample=1 if name == "reference" else 0)
