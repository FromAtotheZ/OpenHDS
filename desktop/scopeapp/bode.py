"""The Bode page's arithmetic: gain and phase of CH2 against CH1 at the frequency the generator played,
and the figures of a sweep. No Qt, no link (bodesweep drives the scope).

One capture holds both channels. Each is looked at with a single-bin DFT at exactly the frequency
the generator read back (`tone`): the mean taken off, a Hann window, and the sum of the samples
against e^(-j 2 pi f t). That is no FFT bin: the frequency need not fit the record a whole number of
times, and the window keeps the mean and the mirror frequency out. It gives each channel's amplitude
and phase; their ratio H = CH2 / CH1 is the circuit's gain and phase, whatever the trigger did.

    weak     CH2 under 2 codes peak (0.08 div) or under 3 times its own noise (what is left of it
             when the tone and its mean are taken off): the gain is still shown, the phase is not
    repeats  the captures of one frequency are averaged as complex numbers: the mean of H, not of
             the dB and the degrees, so noise does not bias the gain upwards nor wrap the phase

The figures of a sweep (`analyse`), each interpolated between the two points around it, in
log frequency:

    reference      the highest gain: the pass band
    f1, f2         where the gain is 3 dB under the reference: below and above the peak (a high-pass
                   has f1, a low-pass f2, a band-pass both) or, with a notch, on either side of it
    notch f0       the lowest gain, when it lies inside the sweep and 10 dB or more under both of its
                   ends; placed where H, drawn as a straight line in the complex plane between the
                   lowest point and a neighbour, passes nearest to zero (H goes through zero there)
    centre f0      a band-pass: the geometric middle of f1 and f2
    margins        of a loop gain: the phase margin is 180 deg plus the phase where the gain falls
                   through 0 dB; the gain margin is minus the gain where the phase falls through
                   -180 deg. The phase is unwrapped from the lowest frequency, where it is taken
                   between -180 and +180 deg; points without a phase are left out
"""
import cmath
import math
from dataclasses import dataclass, field
from typing import NamedTuple, Optional

import numpy as np

from . import units

F_MIN, F_MAX = 0.1, 25e6            # the generator's sine (genparams)
POINTS_MAX = 201
REPEATS_MAX = 16
WEAK_CODES = 2.0                    # CH2 under this many codes peak has no phase
WEAK_SNR = 3.0                      # ... nor one under this many times its noise (rms against rms)
CLIP = 127                          # a code at the end of the range: the trace is cut off
EDGE = 120                          # codes from the centre: a trace that reaches this far wants a bigger V/div
FIT = 110                           # ... and the V/div chosen keeps it within this many
SMALLER = 2.5                       # the most a step down of V/div (1-2-5) makes a trace grow
NOTCH_DB = 10.0
CORNER_DB = 3.0


@dataclass
class Settings:
    start: float = 10.0             # Hz
    stop: float = 100e3
    points: int = 31                # over the whole sweep, log spaced
    amplitude: float = 1.0          # Vpp of the generator
    repeats: int = 1                # captures per frequency, averaged

    def problem(self):
        """Why these cannot be swept, or ""."""
        if not (F_MIN <= self.start <= F_MAX and F_MIN <= self.stop <= F_MAX):
            return f"The sweep runs from 0.1 Hz to 25 MHz (the generator's sine), not {units.hertz(self.start)} to " \
                   f"{units.hertz(self.stop)}."
        if self.stop < self.start:
            return "The start frequency is the lower one."
        if not 2 <= self.points <= POINTS_MAX:
            return f"A sweep has 2 to {POINTS_MAX} points."
        if not 1 <= self.repeats <= REPEATS_MAX:
            return f"Each frequency takes 1 to {REPEATS_MAX} repeats."
        return ""


def grid(start, stop, points):
    """`points` frequencies from start to stop, log spaced (one when start and stop are the same)."""
    if start == stop:
        return np.array([float(start)])
    return np.logspace(math.log10(start), math.log10(stop), int(points))


# ---- one capture ----

def tone(volts, rate, freq):
    """The complex amplitude (peak volts, phase of a cosine) of `freq` in a record sampled at `rate`."""
    x = np.asarray(volts, dtype=float)
    x = x - x.mean()
    n = len(x)
    w = np.hanning(n) if n > 2 else np.ones(n)
    e = np.exp(-2j * math.pi * freq * np.arange(n) / rate)
    return 2 * complex(np.dot(x * w, e)) / float(w.sum())


def _noise(volts, rate, freq, c):
    """The rms of what is left of a record when its mean and the tone c are taken off."""
    x = np.asarray(volts, dtype=float)
    fit = (c * np.exp(2j * math.pi * freq * np.arange(len(x)) / rate)).real
    return float(np.sqrt(np.mean((x - x.mean() - fit) ** 2)))


def range_step(codes, zero=0):
    """+1: a bigger V/div is needed (the trace reaches the end of the codes), -1: a smaller one
    would still fit (the trace is small), 0: fine. zero: the channel's zero line in codes."""
    c = np.asarray(codes, dtype=int)
    if not len(c):
        return 0
    hi, lo = int(c.max()), int(c.min())
    if hi >= EDGE or lo <= -EDGE:
        return +1
    if max(abs(zero + (hi - zero) * SMALLER), abs(zero + (lo - zero) * SMALLER)) <= FIT:
        return -1
    return 0


def next_vdiv(codes, zero, steps, index):
    """The index into `steps` (V/div, smallest first) for the next capture of a channel whose codes
    these were at steps[index]: two steps up when it ran off (how far is not known), the smallest
    step it fits into when it is small, else the same."""
    move = range_step(codes, zero)
    if move > 0:
        return min(index + 2, len(steps) - 1)
    if move < 0:
        c = np.asarray(codes, dtype=int)
        hi, lo = int(c.max()) - zero, int(c.min()) - zero
        for j in range(index + 1):
            k = steps[index] / steps[j]
            if abs(zero + hi * k) <= FIT and abs(zero + lo * k) <= FIT:
                return j
    return index


class Shot(NamedTuple):
    """What one capture says at one frequency."""
    h: complex                      # CH2 / CH1
    v1: float                       # Vpp of the tone at CH1
    v2: float
    weak: bool                      # CH2 too weak for a phase
    clipped: tuple                  # (CH1, CH2): codes at the end of the range


def measure(capture, freq):
    """A Shot from a capture of both channels (scopeapp.capture.Capture) at the frequency played."""
    rate = capture.sample_rate
    parts = []
    for ch in (1, 2):
        volts = capture.volts(ch)
        codes = capture.codes(ch)[:capture.valid]
        c = tone(volts, rate, freq)
        parts.append((c, volts, codes, capture.channels[ch - 1].volts_per_code))
    (c1, _, codes1, _), (c2, volts2, codes2, per_code) = parts
    noise = _noise(volts2, rate, freq, c2)
    weak = abs(c2) < WEAK_CODES * per_code or abs(c2) / math.sqrt(2) < WEAK_SNR * noise
    h = c2 / c1 if abs(c1) > 0 else complex("nan")
    clipped = tuple(bool(len(c) and (int(c.max()) >= CLIP or int(c.min()) <= -CLIP)) for c in (codes1, codes2))
    return Shot(h, 2 * abs(c1), 2 * abs(c2), bool(weak), clipped)


# ---- one frequency ----

@dataclass
class Point:
    freq: float                     # Hz: what the generator read back
    h: Optional[complex]            # CH2 / CH1, averaged; None: no measurement
    v1: Optional[float]             # Vpp of the tone at CH1 and at CH2
    v2: Optional[float]
    repeats: int                    # captures averaged
    weak: bool = False              # CH2 too weak for a phase
    note: str = ""                  # why there is no measurement, or what to know about it

    @property
    def gain(self):
        """dB, or None."""
        if self.h is None or not cmath.isfinite(self.h):
            return None
        return 20 * math.log10(max(abs(self.h), 1e-12))

    @property
    def phase(self):
        """Degrees between -180 and +180, or None (no measurement, or CH2 too weak)."""
        if self.h is None or self.weak or not cmath.isfinite(self.h):
            return None
        return math.degrees(cmath.phase(self.h))


def average(freq, shots, note=""):
    """The Point of a frequency from its shots: H averaged as complex numbers."""
    if not shots:
        return Point(freq, None, None, None, 0, note=note or "no capture")
    h = sum(s.h for s in shots) / len(shots)
    weak = sum(1 for s in shots if s.weak) * 2 > len(shots)
    return Point(freq, complex(h), float(np.mean([s.v1 for s in shots])), float(np.mean([s.v2 for s in shots])),
                 len(shots), weak, note)


# ---- the figures of a sweep ----

@dataclass
class Analysis:
    reference: Optional[float] = None       # dB
    f1: Optional[float] = None              # Hz
    f2: Optional[float] = None
    notch: Optional[float] = None
    notch_depth: Optional[float] = None     # dB: the lowest gain measured
    centre: Optional[float] = None
    crossover: Optional[float] = None       # where the gain falls through 0 dB
    phase_margin: Optional[float] = None    # degrees
    phase_crossover: Optional[float] = None     # where the phase falls through -180 deg
    gain_margin: Optional[float] = None     # dB
    notes: list = field(default_factory=list)

    def words(self):
        """The figures as short texts for the page: `f2 −3 dB 1.00 kHz`, `phase margin 54.9° at 780 Hz`."""
        out = []
        if self.f1 is not None:
            out.append(f"f1 −3 dB {units.hertz(self.f1)}")
        if self.f2 is not None:
            out.append(f"f2 −3 dB {units.hertz(self.f2)}")
        if self.notch is not None:
            out.append(f"notch f0 {units.hertz(self.notch)} ({_db(self.notch_depth)})")
        if self.centre is not None:
            out.append(f"centre f0 {units.hertz(self.centre)}")
        if self.gain_margin is not None:
            out.append(f"gain margin {_db(self.gain_margin)} at {units.hertz(self.phase_crossover)}")
        if self.phase_margin is not None:
            out.append(f"phase margin {_deg(self.phase_margin)} at {units.hertz(self.crossover)}")
        return out


def _db(value):
    return f"{value:+.1f} dB".replace("-", units.MINUS) if value is not None and math.isfinite(value) else "–"


def _deg(value):
    return f"{value:.1f}°".replace("-", units.MINUS)


def _cross(x, y, level, i, j):
    """x where y passes `level` between points i and j (linear)."""
    if y[i] == y[j]:
        return x[i]
    return x[i] + (x[j] - x[i]) * (y[i] - level) / (y[i] - y[j])


def analyse(points):
    """The figures of a sweep (Analysis) from its Points; points without a gain are left out."""
    a = Analysis()
    usable = sorted((p for p in points if p.gain is not None and p.freq > 0), key=lambda p: p.freq)
    if len(usable) < 2:
        return a
    f = np.array([p.freq for p in usable])
    x = np.log10(f)
    g = np.array([p.gain for p in usable])
    n = len(g)
    a.reference = float(g.max())
    level = a.reference - CORNER_DB
    k_min = int(np.argmin(g))
    if 0 < k_min < n - 1 and g[k_min] <= min(g[0], g[-1]) - NOTCH_DB:
        a.notch = _notch(usable, k_min)
        a.notch_depth = float(g[k_min])
        below = [j for j in range(k_min - 1, -1, -1) if g[j] >= level]
        above = [j for j in range(k_min + 1, n) if g[j] >= level]
        if below:
            a.f1 = 10 ** _cross(x, g, level, below[0], below[0] + 1)
        if above:
            a.f2 = 10 ** _cross(x, g, level, above[0] - 1, above[0])
    else:
        k = int(np.argmax(g))
        below = [j for j in range(k - 1, -1, -1) if g[j] < level]
        above = [j for j in range(k + 1, n) if g[j] < level]
        if below:
            a.f1 = 10 ** _cross(x, g, level, below[0], below[0] + 1)
        if above:
            a.f2 = 10 ** _cross(x, g, level, above[0] - 1, above[0])
        if a.f1 is not None and a.f2 is not None:
            a.centre = math.sqrt(a.f1 * a.f2)
    _margins(a, [p for p in usable if p.phase is not None])
    for name in ("f1", "f2", "notch", "centre", "crossover", "phase_crossover"):
        value = getattr(a, name)
        if value is not None:
            setattr(a, name, float(value))
    return a


def _notch(usable, k):
    """Where H passes nearest to zero: on the straight line in the complex plane from the lowest
    point to either neighbour, in log frequency."""
    best = None
    for j in (k - 1, k + 1):
        p, q = usable[min(k, j)], usable[max(k, j)]
        d = q.h - p.h
        t = 0.0 if abs(d) == 0 else min(1.0, max(0.0, -((p.h.conjugate() * d).real) / abs(d) ** 2))
        size = abs(p.h + t * d)
        if best is None or size < best[0]:
            best = (size, p.freq * (q.freq / p.freq) ** t)
    return best[1]


def _margins(a, phased):
    if len(phased) < 2:
        return
    f = np.array([p.freq for p in phased])
    x = np.log10(f)
    g = np.array([p.gain for p in phased])
    ph = np.degrees(np.unwrap(np.radians([p.phase for p in phased])))
    for i in range(len(g) - 1):
        if g[i] >= 0.0 > g[i + 1]:
            xc = _cross(x, g, 0.0, i, i + 1)
            a.crossover = 10 ** xc
            a.phase_margin = float(180.0 + ph[i] + (ph[i + 1] - ph[i]) * (xc - x[i]) / (x[i + 1] - x[i]))
            break
    for i in range(len(ph) - 1):
        if ph[i] > -180.0 >= ph[i + 1]:
            xc = _cross(x, ph, -180.0, i, i + 1)
            a.phase_crossover = 10 ** xc
            a.gain_margin = float(-(g[i] + (g[i + 1] - g[i]) * (xc - x[i]) / (x[i + 1] - x[i])))
            break
