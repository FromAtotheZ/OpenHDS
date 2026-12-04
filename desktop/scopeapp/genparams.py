"""The signal generator's parameters as the panel knows them: which there are for each waveform,
the limits of this model, how a typed value is read, and what the configured waveform looks like.
No Qt, and nothing is sent from here.

Limits: analysis/device/dmm_and_generator.md 2.9 for the HDS2202S_LS (no `E`, `U` or `-5` in the
model name), each read from the firmware's own limit check:

    frequency   0.1 Hz at least; at most 25 MHz sine, 5 MHz square, pulse and arbitrary, 1 MHz ramp
    amplitude   10 mV steps. With k = R / (R + 50) for a load of R ohm (1 for High Z): at least the larger of
                10 mV and 20 mV x k, and amplitude + 2 x |offset| at most 5 V x k - the peaks stay within
                +-2.5 V x k. Into High Z that is 20 mV to 5 V, into 50 ohm 10 mV to 2.5 V
    pulse       width 40 ns to period - 40 ns; duty 0.1 to 99.9 %, and 50 % only from 1 MHz on; rise and
                fall time at least the larger of 8 ns and period / 10240, at most 0.625 x the shorter of
                width and period - width
    symmetry    0 to 100 % (of a ramp: the share of the period in which it rises)
    load        1 to 10 000 ohm, or High Z

The scope refuses a value outside these without a word (a short beep) and keeps the old one. The
panel checks first and says why (`check`); whatever was sent, the scope's read-back is what is shown.

Other models (scopelink.models): these limits are used for every model that has a generator. Only
the HDS2202S's have been read; the section above names `E` models (HDS3202S, HDS310S, HDS307S) as
going further for sine and square, which nobody has measured, so the narrower limits stay for them.
A model without a generator gets no generator command at all (the link refuses it).

Not settable from here: the rise time. Its command does not tell the firmware's limit check which
parameter is meant, so the check runs on whichever was edited last (scpi.md 3.7): the app shows the
rise time and leaves setting it to the scope's own menu. A square is always 50 %: the firmware
stores a square duty but never applies it (2.1).

Shapes (`shape`) follow the tables the firmware loads (2.3): the sine starts downward, a ramp falls
first and rises for its symmetry's share at the end, a pulse is rise, top, fall, base. Three
arbitrary tables are data in the firmware; `gen_shapes.npz` holds every eighth point of each.
"""
import math
import os
import re
from dataclasses import dataclass

import numpy as np

MICRO, MINUS, OHM = "µ", "−", "Ω"
HIGH_Z = math.inf                       # the load value that stands for High Z
F_MIN = 0.1
WIDTH_MIN, EDGE_MIN = 40e-9, 8e-9
SOURCE_OHMS = 50.0
VOLT_STEP = 0.010


@dataclass(frozen=True)
class Wave:
    word: str           # the :FUNCtion argument
    name: str           # as the panel names it
    kind: str           # sine, square, ramp, pulse, arb
    f_max: float


WAVES = (
    Wave("SINe", "Sine", "sine", 25e6), Wave("SQUare", "Square", "square", 5e6), Wave("RAMP", "Ramp", "ramp", 1e6),
    Wave("PULSe", "Pulse", "pulse", 5e6),
    Wave("AMPalt", "AmpALT", "arb", 5e6), Wave("ATTalt", "AttALT", "arb", 5e6), Wave("STairD", "StairDn", "arb", 5e6),
    Wave("STairUD", "StairUD", "arb", 5e6), Wave("STairUp", "StairUp", "arb", 5e6), Wave("BESSelJ", "Besselj", "arb", 5e6),
    Wave("BESSelY", "Bessely", "arb", 5e6), Wave("SINC", "Sinc", "arb", 5e6),
)
BY_WORD = {w.word: w for w in WAVES}
STANDARD = tuple(w for w in WAVES if w.kind != "arb")
ARBITRARY = tuple(w for w in WAVES if w.kind == "arb")


@dataclass(frozen=True)
class Param:
    key: str
    path: str
    name: str
    kind: str           # freq, time, volt, percent
    kinds: tuple        # the waveform kinds that have it; () = every waveform
    settable: bool = True
    why_not: str = ""


PARAMS = (
    Param("freq", ":FUNCtion:FREQuency", "Frequency", "freq", ()),
    Param("period", ":FUNCtion:PERiod", "Period", "time", ()),
    Param("amp", ":FUNCtion:AMPLitude", "Amplitude", "volt", ()),
    Param("offset", ":FUNCtion:OFFSet", "Offset", "volt", ()),
    Param("high", ":FUNCtion:HIGHt", "High level", "volt", ()),
    Param("low", ":FUNCtion:LOW", "Low level", "volt", ()),
    Param("symm", ":FUNCtion:SYMMetry", "Symmetry", "percent", ("ramp",)),
    Param("duty", ":FUNCtion:DTYCycle", "Duty cycle", "percent", ("pulse",)),
    Param("width", ":FUNCtion:WIDTh", "Width", "time", ("pulse",)),
    Param("rise", ":FUNCtion:RISing", "Rise time", "time", ("pulse",), False,
          "Shown only: the scope's rise-time command is checked against the limits of whichever parameter was set "
          "last, so the app does not send it. Set the rise time in the scope's own menu."),
    Param("fall", ":FUNCtion:FALing", "Fall time", "time", ("pulse",)),
)
BY_KEY = {p.key: p for p in PARAMS}
WAVE, LOAD, OUTPUT = ":FUNCtion", ":FUNCtion:LOAD", ":CHANnel"
EVERYTHING = (WAVE,) + tuple(p.path for p in PARAMS) + (LOAD, OUTPUT)       # what a full read of the generator asks


def params_of(wave):
    """The parameters a waveform has, in the order they are shown."""
    kind = wave.kind if wave is not None else None
    return [p for p in PARAMS if not p.kinds or kind in p.kinds]


# ---- replies ----

class ReplyError(ValueError):
    """A generator reply that is not in the documented form."""


_E = re.compile(r"[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?")


def parse_reply(path, text):
    """A read-back as the value kept: a float in Hz, s, V or percent; a Wave; HIGH_Z or ohms for
    the load; True / False for the output."""
    if not isinstance(text, str):
        raise ReplyError(f"{path}? answered {text!r}")
    text = text.strip()
    if path == WAVE:
        if text not in BY_WORD:
            raise ReplyError(f"{path}? answered {text!r}")
        return BY_WORD[text]
    if path == OUTPUT:
        if text not in ("ON", "OFF"):
            raise ReplyError(f"{path}? answered {text!r}")
        return text == "ON"
    if path == LOAD:
        if text == "INF":
            return HIGH_Z
        if text == "DEF":
            return 50.0
        if text.isdigit() and 1 <= int(text) <= 10000:
            return float(int(text))
        raise ReplyError(f"{path}? answered {text!r}")
    if not _E.fullmatch(text) or not math.isfinite(float(text)):
        raise ReplyError(f"{path}? answered {text!r}")
    return float(text)


# ---- limits ----

class NotKnown(ValueError):
    """A limit depends on a value the scope has not reported yet."""


@dataclass(frozen=True)
class Limits:
    lo: float
    hi: float
    text: str           # `0.1 Hz to 25 MHz`
    only: object = None  # the one value that is taken (duty and width from 1 MHz on), or None


def _need(state, *keys):
    values = []
    for key in keys:
        value = state.get(key)
        if value is None:
            name = BY_KEY[key].name.lower() if key in BY_KEY else {"wave": "waveform", "load": "load"}.get(key, key)
            raise NotKnown(f"the {name} is not known yet")
        values.append(value)
    return values[0] if len(values) == 1 else values


def load_factor(load):
    """k: the share of the open-circuit signal that reaches the load."""
    return 1.0 if load == HIGH_Z else load / (load + SOURCE_OHMS)


def limits(key, state):
    """The Limits of a parameter with everything else as `state` has it (a dict: wave, load and the
    parameter keys, each as parse_reply gives it). Raises NotKnown while a value it needs is missing."""
    if key in ("freq", "period"):
        wave = _need(state, "wave")
        if key == "freq":
            return Limits(F_MIN, wave.f_max, f"{show('freq', F_MIN)} to {show('freq', wave.f_max)} for {wave.name.lower()}")
        return Limits(1 / wave.f_max, 1 / F_MIN, f"{show('period', 1 / wave.f_max)} to {show('period', 1 / F_MIN)} "
                                                 f"for {wave.name.lower()}")
    if key in ("amp", "offset", "high", "low"):
        k = load_factor(_need(state, "load"))
        least, room = max(0.010, 0.020 * k), 5.0 * k
        into = "High Z" if k == 1.0 else f"{state['load']:g} {OHM}"
        if key == "amp":
            offset = _need(state, "offset")
            return Limits(least, round(room - 2 * abs(offset), 6),
                          f"{show('amp', least)} to {show('amp', room - 2 * abs(offset))} into {into}"
                          + (f" with the offset at {show('offset', offset)}" if offset else ""))
        if key == "offset":
            reach = round((room - _need(state, "amp")) / 2, 6)
            return Limits(-reach, reach, f"{show('offset', -reach)} to {show('offset', reach)} with this amplitude into {into}")
        high, low = _need(state, "high", "low")
        if key == "high":
            return Limits(round(low + least, 6), room / 2, f"{show('high', low + least)} to {show('high', room / 2)} into {into}")
        return Limits(-room / 2, round(high - least, 6), f"{show('low', -room / 2)} to {show('low', high - least)} into {into}")
    if key == "symm":
        return Limits(0.0, 100.0, "0 to 100 %")
    if key in ("duty", "width"):
        period, freq = _need(state, "period", "freq")
        if freq >= 1e6:
            only = 50.0 if key == "duty" else period / 2
            return Limits(only, only, f"{show(key, only)} only: from 1 MHz on a pulse is 50 %", only)
        if key == "width":
            return Limits(WIDTH_MIN, period - WIDTH_MIN, f"{show('width', WIDTH_MIN)} to {show('width', period - WIDTH_MIN)}")
        lo, hi = max(0.1, WIDTH_MIN / period * 100), min(99.9, (period - WIDTH_MIN) / period * 100)
        return Limits(lo, hi, f"{show('duty', lo)} to {show('duty', hi)}")
    if key in ("rise", "fall"):
        period, width = _need(state, "period", "width")
        lo, hi = max(EDGE_MIN, period / 10240), 0.625 * min(width, period - width)
        return Limits(lo, hi, f"{show(key, lo)} to {show(key, hi)} with this width")
    raise KeyError(key)


def tidy(key, value):
    """The value as it is sent: amplitudes and levels on the 10 mV step, percentages on a tenth."""
    if BY_KEY[key].kind == "volt":
        return round(round(value / VOLT_STEP) * VOLT_STEP, 6)
    if BY_KEY[key].kind == "percent":
        return round(value, 1)
    return float(value)


def check(key, value, state):
    """Why this value is not sent, or "" when it is within the limits. Raises NotKnown where the
    limits cannot be worked out yet."""
    param = BY_KEY[key]
    if not param.settable:
        return param.why_not
    if not math.isfinite(value):
        return "That is not a number."
    lim = limits(key, state)
    if _within(value, lim, 1e-9):
        return ""
    if lim.hi < lim.lo:
        return f"No {param.name.lower()} fits right now: {lim.text}."
    return f"{show(key, value)} is outside what the scope takes: {lim.text}."


def strange(key, value, state):
    """A read-back that lies outside the limits (the scope stores such values now and then: its
    untouched duty cycle reads 500 %), as a few words; "" when it is in order or cannot be judged."""
    if value is None:
        return ""
    try:
        lim = limits(key, state)
    except (NotKnown, KeyError):
        return ""
    if lim.hi < lim.lo or _within(value, lim, 1e-6):
        return ""
    return "as the scope reports it; outside the limits it takes"


def _within(value, lim, slack):
    """Inside the limits, give or take the rounding of a float (each end by its own size)."""
    return lim.lo - slack * abs(lim.lo) - 1e-15 <= value <= lim.hi + slack * abs(lim.hi) + 1e-15


def check_load(value):
    if value == HIGH_Z or (float(value).is_integer() and 1 <= value <= 10000):
        return ""
    return f"The load is High Z or a whole number of ohms from 1 to 10 000, not {value:g}."


# ---- typed values ----

class InputError(ValueError):
    """What was typed is not a value of this kind; the message says what would be."""


_TYPED = re.compile(r"([-+−]?)\s*(\d+(?:[.,]\d*)?|[.,]\d+)(?:[eE]([+-]?\d+))?\s*([GMkKmuµn]?)\s*([A-Za-z%Ω]*)")
_SCALE = {"G": 1e9, "M": 1e6, "k": 1e3, "K": 1e3, "": 1.0, "m": 1e-3, "u": 1e-6, MICRO: 1e-6, "n": 1e-9}
_UNITS = {"freq": ("", "hz"), "time": ("", "s"), "volt": ("", "v", "vpp"), "percent": ("", "%"),
          "ohm": ("", OHM.lower(), "ohm", "r")}                 # compared in lower case
_PREFIXES = {"freq": "GMkKmu" + MICRO, "time": "mu" + MICRO + "n", "volt": "m", "percent": "", "ohm": "kK"}
_EXAMPLE = {"freq": "1000, 1k, 2.5 MHz, 500 mHz", "time": "0.001, 1 ms, 250 us, 40 ns", "volt": "1, 0.5 V, 250 mV, -1.2",
            "percent": "50, 12.5 %", "ohm": "50, 600, 1k, or High Z"}


def parse_input(kind, text):
    """What the user typed, in base units. The prefix decides: `2.5M` and `2.5 MHz` are megahertz,
    `500m` millihertz or millivolts; a bare number is Hz, s, V, percent or ohm. Raises InputError."""
    raw = (text or "").strip()
    if kind == "ohm" and raw.lower().replace(" ", "").replace("-", "") in ("inf", "highz", "hiz", "z", "open"):
        return HIGH_Z
    m = _TYPED.fullmatch(raw)
    if not m:
        raise InputError(f"Not a value. For example: {_EXAMPLE[kind]}.")
    sign, digits, exponent, prefix, unit = m.groups()
    if unit.lower() not in _UNITS[kind] or (prefix and prefix not in _PREFIXES[kind]):
        raise InputError(f"`{prefix}{unit}` is no unit for this. For example: {_EXAMPLE[kind]}.")
    value = float(digits.replace(",", ".")) * (10.0 ** int(exponent) if exponent else 1.0) * _SCALE[prefix]
    return -value if sign in ("-", MINUS) else value


# ---- values as text ----

def _trim(x, digits=7):
    return f"{x:.{digits}g}"


def show(key, value):
    """A value as the panel prints it: `1 kHz`, `1.95312 µs`, `1.00 V`, `25.0 %`."""
    if value is None or not math.isfinite(value):
        return "–"
    kind = BY_KEY[key].kind
    sign = MINUS if value < 0 else ""
    a = abs(value)
    if kind == "volt":
        text = f"{a:.{2 if abs(a * 100 - round(a * 100)) < 1e-6 else 3}f}"     # the 10 mV step; a third digit where one is
        return f"{sign if float(text) else ''}{text} V"
    if kind == "percent":
        return f"{sign}{a:.1f} %"
    ladder = (((1e6, "MHz"), (1e3, "kHz"), (1.0, "Hz"), (1e-3, "mHz")) if kind == "freq" else
              ((1.0, "s"), (1e-3, "ms"), (1e-6, f"{MICRO}s"), (1e-9, "ns")))
    for factor, unit in ladder:
        if a >= factor * 0.9999995 or (factor, unit) == ladder[-1]:
            return f"{sign}{_trim(a / factor)} {unit}"


def show_load(value):
    if value is None:
        return "–"
    return "High Z" if value == HIGH_Z else f"{value:g} {OHM}"


def load_argument(value):
    """What goes to the table for a load: `INF`, or the ohms as a whole number."""
    return "INF" if value == HIGH_Z else int(value)


# ---- the shape of the configured waveform ----

_tables = None


def _stored(word):
    """A waveform table that is data in the firmware, as 0..1 over one period; None when the file is not there."""
    global _tables
    if _tables is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gen_shapes.npz")
        try:
            with np.load(path) as data:
                _tables = {name: data[name].astype(float) / 16383.0 for name in data.files}
        except (OSError, ValueError):
            _tables = {}
    name = "AMPalt" if word == "ATTalt" else word
    table = _tables.get(name)
    if table is None:
        return None
    return table[::-1] if word == "ATTalt" else table


def unit_shape(wave, state, points=512):
    """One period as the firmware's table has it, from 0 (the low level) to 1 (the high level), or
    None for a waveform whose table is not known here."""
    x = np.arange(points) / points
    if wave.kind == "sine":
        return 0.5 - 0.5 * np.sin(2 * np.pi * x)                # the table starts downward
    if wave.kind == "square":
        return (x >= 0.5).astype(float)                         # low first; always 50 %
    if wave.kind == "ramp":
        rise = min(0.999, max(0.001, (state.get("symm") or 0.0) / 100.0))
        fall = 1.0 - rise
        return np.where(x < fall, 1.0 - x / fall, (x - fall) / rise)
    if wave.kind == "pulse":
        period = state.get("period") or 0.0
        if period <= 0:
            return None
        r = 1.25 * (state.get("rise") or 0.0) / period          # a 10-90 % time as a 0-100 % ramp
        f = 1.25 * (state.get("fall") or 0.0) / period
        top = max(0.0, min(1.0, (state.get("width") or 0.0) / period) - (r + f) / 2)
        r, f = min(r, 1.0), min(f, 1.0)
        y = np.zeros(points)
        up = x < r
        y[up] = x[up] / r if r else 1.0
        y[(x >= r) & (x < r + top)] = 1.0
        down = (x >= r + top) & (x < r + top + f)
        y[down] = 1.0 - (x[down] - r - top) / f if f else 0.0
        return y
    word = wave.word
    if word == "STairD":
        return (7 - np.floor(8 * x)) / 7
    if word == "STairUp":
        return np.floor(8 * x) / 7
    if word == "STairUD":
        step = np.floor(16 * x)
        return np.where(step < 8, step, 15 - step) / 7
    if word == "SINC":
        u = (x - 0.5) * 2
        y = np.sinc(40 * u)                                     # sin(40 pi u) / (40 pi u)
        return (y - y.min()) / (y.max() - y.min())
    table = _stored(word)
    if table is None:
        return None
    return np.interp(x * (len(table) - 1), np.arange(len(table)), table)


def shape(state, periods=2, points=512):
    """(time in seconds, volts) of the waveform as the scope says it is set, over `periods` periods
    at the load; None while the waveform, the period or the levels are not known. The levels are the
    amplitude around the offset: what the generator's amplitude and offset stages are given."""
    wave, period, amp, offset = (state.get(k) for k in ("wave", "period", "amp", "offset"))
    if wave is None or not period or amp is None or offset is None:
        return None
    unit = unit_shape(wave, state, points)
    if unit is None:
        return None
    y = offset - amp / 2 + amp * np.tile(unit, periods)
    t = np.arange(points * periods) * (period / points)
    return t, y
