"""The spectrum of one channel's record: a windowed FFT in volts, power averaged over captures, the
strongest peaks, and THD / SINAD / ENOB where they can be trusted. No Qt; the Spectrum tab draws it.

Scaling (the textbook one for a windowed DFT):
  - the record's mean (DC) is taken out first and said apart (`Spectrum.dc`): left in, its leakage
    through the window would hide the low end of the band;
  - every bin is scaled by 2 / sum(w), so a sine of amplitude A that sits on a bin reads A there, and
    `power` holds A^2 / 2: the bin's volts rms squared. dBV is 10 log10 of it (0 dBV = 1 V rms);
  - energy spread over several bins (a tone between two bins, noise) sums to the power it stands for
    when the sum is divided by the window's equivalent noise bandwidth in bins (ENBW): a peak's level
    is the energy of the window's lobe around it, so it carries no scalloping loss.

A peak's frequency is refined by a parabola through the log power of the highest bin and its two
neighbours (better than a tenth of a bin under Hann, Hamming and Blackman, a fifth under Rect and
Flat-top). THD sums the lobe energy of H2 to H9 less the noise that lies under each lobe, against the
fundamental's; it is refused, with the reason, where it would mislead (see `distortion`).
"""
import collections
import functools
import math
from dataclasses import dataclass, field
from typing import List, Optional

import numpy as np

from .capture import COUNTS_PER_DIV

WINDOWS = (("rect", "Rect"), ("hann", "Hann"), ("hamming", "Hamming"), ("blackman", "Blackman"), ("flattop", "Flat-top"))
AVERAGES = (1, 4, 16, 64)
SOURCES = (("ch1", "CH1"), ("ch2", "CH2"), ("diff", "A−B"))
SCALES = (("dbv", "dBV"), ("vrms", "V rms"))
SHORTEST = 32                       # samples: a record shorter than this has no spectrum worth the name
CLIP_CODES = (127, -127)            # the ADC's limits (the FPGA clips at +127 / -127; -128 counts too)
CLIP_SHARE = 1 / 512                # more than this share of the samples there: clipped (the firmware's rule)
TINY = 1e-30                        # V^2: what 0 is taken as on a log scale (-300 dBV)


@dataclass
class Settings:
    """The Spectrum tab's choices."""
    source: str = "ch1"             # ch1, ch2 or diff (A - B)
    window: str = "hann"
    average: int = 1                # captures (or live frames) power averaged
    scale: str = "dbv"              # dbv or vrms

    def choose(self, key, value):
        """Take a choice; False for a key or value there is not."""
        allowed = {"source": [k for k, _ in SOURCES], "window": [k for k, _ in WINDOWS], "average": list(AVERAGES),
                   "scale": [k for k, _ in SCALES]}
        if value not in allowed.get(key, ()):
            return False
        setattr(self, key, value)
        return True


@dataclass(frozen=True)
class Window:
    key: str
    name: str
    terms: tuple                    # a0, a1, ... of w = a0 - a1 cos x + a2 cos 2x - ...
    lobe: int                       # bins either side of a peak's bin that hold its energy

    def values(self, n):
        """The periodic (DFT-even) form of n points: the one for spectral analysis (read-only: it is
        worked out once per length)."""
        return _values(self.terms, n)

    def coherent_gain(self, n):
        return float(self.values(n).sum() / n)

    def enbw(self, n):
        """Equivalent noise bandwidth in bins."""
        return _enbw(self.terms, n)


@functools.lru_cache(maxsize=32)
def _values(terms, n):
    x = 2 * np.pi * np.arange(n) / n
    w = np.zeros(n)
    for m, a in enumerate(terms):
        w += (-1) ** m * a * np.cos(m * x)
    w /= sum(terms)                                 # 1 at the middle
    w.flags.writeable = False
    return w


@functools.lru_cache(maxsize=32)
def _enbw(terms, n):
    w = _values(terms, n)
    return float(n * (w ** 2).sum() / w.sum() ** 2)


# Lobes: the bins either side of a peak that hold all but 0.01 dB of its energy wherever it falls between
# two bins (Rect has no lobe that does: its leakage falls off at 6 dB an octave; 2 bins hold all but 0.4 dB).
# The flat-top's terms are the ISO 18431 ones (as in MATLAB's flattopwin): 0.01 dB of scalloping at most.
_WINDOWS = {
    "rect": Window("rect", "Rect", (1.0,), 2),
    "hann": Window("hann", "Hann", (0.5, 0.5), 3),
    "hamming": Window("hamming", "Hamming", (0.54, 0.46), 3),
    "blackman": Window("blackman", "Blackman", (0.42, 0.5, 0.08), 3),
    "flattop": Window("flattop", "Flat-top", (0.21557895, 0.41663158, 0.277263158, 0.083578947, 0.006947368), 4),
}


def window(key):
    """The Window of this key; ValueError for one there is not."""
    try:
        return _WINDOWS[key]
    except KeyError:
        raise ValueError(f"no window called {key!r}: {', '.join(_WINDOWS)}") from None


@dataclass
class Record:
    """What a spectrum is taken of: one channel (or A - B) in volts, evenly sampled."""
    volts: np.ndarray
    sample_rate: float
    clipped: bool = False                   # samples at the ADC's limits
    volts_per_code: Optional[float] = None  # one step of the ADC, volts (None: not known)
    refuse: str = ""                        # why no distortion figure may be had from it ("": they may)
    coarse: bool = False                    # the scope's 300-point screen trace, not a record of its memory


@dataclass
class Spectrum:
    freq: np.ndarray                        # Hz, bins 0 .. n/2
    power: np.ndarray                       # V^2 rms per bin (see the module text)
    sample_rate: float
    n: int                                  # samples in the record
    window: str                             # its key
    dc: float = 0.0                         # the mean that was taken out, volts
    clipped: bool = False
    volts_per_code: Optional[float] = None
    refuse: str = ""
    coarse: bool = False
    count: int = 1                          # records averaged

    @property
    def bin_width(self):
        return self.sample_rate / self.n

    @property
    def enbw(self):
        return window(self.window).enbw(self.n)

    @property
    def lobe(self):
        return window(self.window).lobe

    def values(self, scale):
        """What is drawn: dBV (`dbv`) or volts rms (`vrms`) per bin."""
        return dbv(self.power) if scale == "dbv" else np.sqrt(self.power)


def dbv(power):
    """V^2 rms -> dBV (0 dBV = 1 V rms); 0 comes out as -300 dBV."""
    return 10 * np.log10(np.maximum(power, TINY))


def compute(rec, window_key="hann"):
    """The Spectrum of a Record under a window."""
    w_ = window(window_key)
    volts = np.asarray(rec.volts, dtype=np.float64)
    n = len(volts)
    if n < SHORTEST:
        raise ValueError(f"a record of {n} samples is too short for a spectrum (at least {SHORTEST})")
    dc = float(volts.mean())
    w = w_.values(n)
    amplitude = np.abs(np.fft.rfft((volts - dc) * w)) * (2.0 / w.sum())
    amplitude[0] /= 2                       # DC and the Nyquist bin have no mirror image to fold in
    if n % 2 == 0:
        amplitude[-1] /= 2
    power = amplitude ** 2 / 2
    power[0] *= 2                           # DC is its own rms
    if n % 2 == 0:
        power[-1] *= 2
    return Spectrum(np.fft.rfftfreq(n, 1.0 / rec.sample_rate), power, float(rec.sample_rate), n, window_key, dc,
                    bool(rec.clipped), rec.volts_per_code, rec.refuse, bool(rec.coarse))


def average(spectra):
    """The power average of spectra of one kind (same length, sample rate and window); ValueError
    for none or a mix. A spectrum that is itself an average counts as its `count` records."""
    spectra = list(spectra)
    if not spectra:
        raise ValueError("nothing to average")
    first = spectra[0]
    for s in spectra[1:]:
        if (s.n, s.sample_rate, s.window) != (first.n, first.sample_rate, first.window):
            raise ValueError(f"cannot average {s.n} samples at {s.sample_rate:g} Sa/s under {s.window} with "
                             f"{first.n} at {first.sample_rate:g} Sa/s under {first.window}")
    weights = np.array([s.count for s in spectra], dtype=float)
    power = np.average(np.array([s.power for s in spectra]), axis=0, weights=weights)
    steps = [s.volts_per_code for s in spectra if s.volts_per_code is not None]
    return Spectrum(first.freq, power, first.sample_rate, first.n, first.window,
                    float(np.average([s.dc for s in spectra], weights=weights)), any(s.clipped for s in spectra),
                    max(steps) if steps else None, next((s.refuse for s in spectra if s.refuse), ""),
                    any(s.coarse for s in spectra), int(weights.sum()))


def floor(s):
    """The noise floor: the median power of a bin, DC's lobe left out (V^2)."""
    return float(np.median(s.power[s.lobe + 1:]))


def noise_per_bin(s):
    """The mean noise power of a bin, from the median (`floor`): the power of a bin of noise averaged
    over `count` records is gamma distributed, and its median lies under its mean by the factor here
    (Wilson-Hilferty: ln 2 = 0.69 for one record, nearer 1 the more are averaged)."""
    return floor(s) / (1 - 1 / (9 * s.count)) ** 3


# ---- peaks ----

PEAK_ABOVE_FLOOR = 15.0             # dB over the median a peak must stand (noise alone stays under 11 dB in 4000 bins)
PEAK_PROMINENCE = 6.0               # dB a peak must rise over the lowest bin on either side within two lobes
DYNAMIC_RANGE = 120.0               # dB under the highest bin: below it is rounding, not signal (a noise-free record)
CANDIDATES = 200                    # local maxima looked at, the highest first


@dataclass
class Peak:
    frequency: float                # Hz, interpolated
    power: float                    # V^2 rms: the energy of its lobe, the noise under it taken off
    bin: int                        # the highest bin

    @property
    def vrms(self):
        return math.sqrt(self.power)

    @property
    def dbv(self):
        return float(dbv(self.power))


def interpolate(s, k):
    """The fraction of a bin (-0.5 .. 0.5) by which the top of the peak at bin k lies off it: the
    vertex of the parabola through the log power of bins k-1, k and k+1."""
    if k <= 0 or k >= len(s.power) - 1:
        return 0.0
    a, b, c = np.log(np.maximum(s.power[k - 1:k + 2], TINY))
    bend = a - 2 * b + c
    if bend >= 0:
        return 0.0
    return float(np.clip(0.5 * (a - c) / bend, -0.5, 0.5))


def lobe_power(s, k, noise=None):
    """The power of what stands at bin k: the energy of the window's lobe around it over the ENBW,
    less the noise that lies under the lobe (noise: V^2 per bin; None: worked out)."""
    lobe = s.lobe
    lo, hi = max(0, k - lobe), min(len(s.power), k + lobe + 1)
    noise = noise_per_bin(s) if noise is None else noise
    return max(float(s.power[lo:hi].sum()) - (hi - lo) * noise, 0.0) / s.enbw


def peaks(s, count=5):
    """The `count` strongest peaks, strongest first. A peak is a local maximum that stands
    PEAK_ABOVE_FLOOR over the floor and PEAK_PROMINENCE over its surroundings, outside the lobe of DC,
    and more than two lobes from any stronger peak: the lobes of two peaks may not overlap, and a
    weaker one nearer than that is the stronger one's sidelobe (with no noise to hide it)."""
    p, lobe = s.power, s.lobe
    if len(p) < 2 * lobe + 4:
        return []
    k = np.arange(lobe + 1, len(p) - 1)
    least = max(floor(s) * 10 ** (PEAK_ABOVE_FLOOR / 10), float(p.max()) * 10 ** (-DYNAMIC_RANGE / 10))
    above = p[k] > least
    local = (p[k] > p[k - 1]) & (p[k] >= p[k + 1]) & above
    found = k[local]
    found = found[np.argsort(p[found])[::-1][:CANDIDATES]]
    noise, reach, rise = noise_per_bin(s), 2 * lobe + 2, 10 ** (PEAK_PROMINENCE / 10)
    out = []
    for b in found:
        left = p[max(0, b - reach):b]
        right = p[b + 1:b + 1 + reach]
        base = max(left.min() if len(left) else 0.0, right.min() if len(right) else 0.0)
        if p[b] < base * rise:
            continue
        out.append(Peak((b + interpolate(s, int(b))) * s.bin_width, lobe_power(s, int(b), noise), int(b)))
    out.sort(key=lambda peak: peak.power, reverse=True)
    chosen = []
    for peak in out:
        if all(abs(peak.bin - other.bin) > 2 * lobe for other in chosen):
            chosen.append(peak)
            if len(chosen) == count:
                break
    return chosen


# ---- THD, SINAD, ENOB ----

HARMONICS = 9                       # THD sums H2 .. H9 (those inside the band)
MIN_CODES = 12.5                    # the fundamental's amplitude must be half a division (25 codes a division) or more
MIN_SNR = 20.0                      # dB the fundamental must stand over all the noise of the band


@dataclass
class Harmonic:
    number: int                     # 2 for H2
    frequency: float                # Hz: number times the fundamental's
    power: float                    # V^2 rms: its lobe less the noise under it (0 when nothing stands there)


@dataclass
class Distortion:
    fundamental: Optional[Peak]
    harmonics: List[Harmonic] = field(default_factory=list)
    thd: Optional[float] = None     # sqrt(sum of the harmonics' power / the fundamental's); None: see why
    sinad: Optional[float] = None   # dB: the fundamental against everything else but DC; None: see why_sinad
    why: str = ""                   # why there is no THD ("" when there is)
    why_sinad: str = ""

    @property
    def highest(self):
        """The highest harmonic counted (9, or fewer where the band ends first); None without a THD."""
        return self.harmonics[-1].number if self.harmonics and self.thd is not None else None

    @property
    def thd_db(self):
        return None if self.thd is None else 20 * math.log10(max(self.thd, 1e-15))

    @property
    def thd_percent(self):
        return None if self.thd is None else 100 * self.thd

    @property
    def enob(self):
        """Effective bits from SINAD, (SINAD - 1.76 dB) / 6.02 dB: for this signal as it fills the screen."""
        return None if self.sinad is None else (self.sinad - 1.76) / 6.02


def _refusal(s, fundamental):
    """Why neither THD nor SINAD can be had from this spectrum, or ""."""
    if s.refuse:
        return s.refuse
    if fundamental is None:
        return "No tone stands out of the noise."
    if s.clipped:
        return "The record is clipped at the ADC's limits, which makes harmonics of its own: use a larger V/div."
    if s.window == "rect":
        return ("Rect leaks the fundamental into every other bin and so into the harmonics: choose Hann, Hamming, "
                "Blackman or Flat-top.")
    need = 2 * s.lobe + 1
    if fundamental.frequency / s.bin_width < need:
        return (f"The fundamental ({_hertz(fundamental.frequency)}) is too near DC: {need} bins of "
                f"{_hertz(s.bin_width)} are needed under {window(s.window).name}. A slower timebase puts more "
                "cycles in the record.")
    return ""


def _hertz(value):
    from . import units
    return units.hertz(value)


def distortion(s, fundamental=None):
    """THD (H2 .. H9), SINAD and ENOB, with the reasons where they cannot be trusted.
    fundamental: the Peak to take as the fundamental; None: the strongest peak."""
    if fundamental is None:
        found = peaks(s, 1)
        fundamental = found[0] if found else None
    why = _refusal(s, fundamental)
    if why:
        return Distortion(fundamental, why=why, why_sinad=why)
    p, lobe, enbw = s.power, s.lobe, s.enbw
    last = len(p) - 1                           # the Nyquist bin
    noise = noise_per_bin(s)
    where = fundamental.frequency / s.bin_width
    centres = {}
    for number in range(1, HARMONICS + 1):
        centre = int(round(number * where))
        if centre + lobe >= last:
            break
        centres[number] = centre
    signal = lobe_power(s, fundamental.bin, noise)
    # SINAD: all but DC's lobe and the fundamental's, with the noise that lies under those two put back
    rest = np.ones(len(p), dtype=bool)
    rest[:lobe + 1] = False
    lo, hi = max(0, fundamental.bin - lobe), min(len(p), fundamental.bin + lobe + 1)
    rest[lo:hi] = False
    others = (float(p[rest].sum()) + (len(p) - int(rest.sum())) * noise) / enbw
    sinad = 10 * math.log10(signal / others) if signal > 0 and others > 0 else None
    harmonics = [Harmonic(number, number * fundamental.frequency, lobe_power(s, centre, noise))
                 for number, centre in centres.items() if number > 1]
    out = Distortion(fundamental, harmonics, None, sinad, "", "" if sinad is not None else "No noise to measure.")
    if 2 not in centres:
        out.why = (f"H2 ({_hertz(2 * fundamental.frequency)}) lies past the top of the band "
                   f"({_hertz(s.sample_rate / 2)}): a faster timebase.")
    elif s.volts_per_code and math.sqrt(2 * signal) / s.volts_per_code < MIN_CODES:
        codes = math.sqrt(2 * signal) / s.volts_per_code
        out.why = (f"The fundamental is only {codes:.0f} codes high (half a division is {MIN_CODES:g}): too small for "
                   "an 8-bit record to show its harmonics. Use a smaller V/div.")
    elif signal < noise * (last - lobe) / enbw * 10 ** (MIN_SNR / 10):
        out.why = f"The fundamental stands less than {MIN_SNR:.0f} dB over the noise: the harmonics would be noise."
    else:
        out.thd = math.sqrt(sum(h.power for h in harmonics) / signal) if signal > 0 else None
        if out.thd is None:
            out.why = "No tone stands out of the noise."
    if out.why:
        out.harmonics = []
    return out


def analyse(s, count=5):
    """The peaks and the distortion figures of a spectrum, the strongest peak taken as the fundamental."""
    found = peaks(s, count)
    return Analysis(s, found, distortion(s, found[0] if found else None))


@dataclass
class Analysis:
    spectrum: Spectrum
    peaks: List[Peak]
    distortion: Distortion


# ---- what a spectrum is taken of ----

def is_clipped(*codes):
    """Does any of these rows of codes sit at the ADC's limits for more than one sample in 512?"""
    for row in codes:
        if row is None or len(row) == 0:
            continue
        row = np.asarray(row)
        if int(np.count_nonzero((row >= CLIP_CODES[0]) | (row <= CLIP_CODES[1]))) > len(row) * CLIP_SHARE:
            return True
    return False


def _combine(parts, source, missing, both):
    """A Record from (volts, rate, volts per code, clipped, refuse) per channel; None where a channel is not there."""
    if source in ("ch1", "ch2"):
        part = parts[0 if source == "ch1" else 1]
        if part is None:
            return None, missing.format("CH1" if source == "ch1" else "CH2")
        volts, rate, step, clipped, refuse = part
    elif source == "diff":
        a, b = parts
        if a is None or b is None:
            return None, both
        volts, rate, step, clipped, refuse = a[0] - b[0], a[1], max(a[2], b[2]), a[3] or b[3], a[4] or b[4]
    else:
        raise ValueError(f"no source called {source!r}")
    return Record(volts, rate, clipped, step, refuse), ""


def from_capture(capture, source):
    """(Record, "") of CH1, CH2 or A - B (`ch1`, `ch2`, `diff`) of a capture: its valid samples in volts;
    (None, why) where the capture has not got it."""
    if capture is None:
        return None, "No capture on show."
    parts = []
    for channel in (1, 2):
        codes, setup = capture.codes(channel), capture.channels[channel - 1]
        if codes is None or not setup.on:
            parts.append(None)
            continue
        parts.append((capture.volts(channel), capture.sample_rate, setup.volts_per_code,
                      is_clipped(codes[:capture.valid]), ""))
    return _combine(parts, source, "{} is not in this capture.", "A−B needs both channels in the capture.")


ENVELOPE = ("At this timebase the screen trace is min/max pairs, not samples: no THD or SINAD from it. "
            "The capture loop's records have them.")


def from_frame(frame, source):
    """(Record, "") of the live screen trace (coarse: 300 points over the 12 divisions); for a trace of
    min/max pairs the middle of each pair, with no distortion figures. (None, why) where it is not there."""
    if frame is None:
        return None, "No live trace yet."
    parts = []
    for channel, wave in ((1, frame.ch1), (2, frame.ch2)):
        info = frame.head.channels[channel - 1]
        if wave is None or not info.display or len(wave.v) < 2:
            parts.append(None)
            continue
        parts.append((np.asarray(wave.v, dtype=np.float64), 1.0 / float(wave.t[1] - wave.t[0]),
                      info.scale / COUNTS_PER_DIV, is_clipped(wave.raw), ENVELOPE if wave.envelope else ""))
    rec, why = _combine(parts, source, "{} is off on the scope.", "A−B needs both channels on.")
    if rec is not None:
        rec.coarse = True
    return rec, why


# ---- averaging over captures ----

def together(captures, current, count):
    """The captures to average for the one on show: it and up to count - 1 before it in `captures`
    (oldest first), back to the first taken at another sample rate or length. Oldest first."""
    k = next((i for i, c in enumerate(captures) if c is current), -1)
    out = [current]
    if k < 0:
        return out
    kind = (current.sample_rate, current.valid)
    for c in reversed(captures[:k]):
        if len(out) >= count or (c.sample_rate, c.valid) != kind:
            break
        out.append(c)
    return out[::-1]


class Averager:
    """The newest `keep` spectra of one kind (length, sample rate, window): for the live trace, which
    has no history. One of another kind starts it afresh."""

    def __init__(self, keep=max(AVERAGES)):
        self._spectra = collections.deque(maxlen=keep)
        self._kind = None

    def __len__(self):
        return len(self._spectra)

    def add(self, s):
        kind = (s.n, s.sample_rate, s.window)
        if kind != self._kind:
            self._spectra.clear()
            self._kind = kind
        self._spectra.append(s)

    def mean(self, count):
        """The average of the newest `count`, or None with none held."""
        return average(list(self._spectra)[-count:]) if self._spectra else None

    def clear(self):
        self._spectra.clear()
        self._kind = None
