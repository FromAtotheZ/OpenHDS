"""The signal generator of the simulated scope: its parameters, their limits and its replies.

Written from analysis/device/dmm_and_generator.md part 2 (the parameter block 2.1, the limits of
this model 2.9, load 2.8, output 2.7) and scpi.md 3.7 (argument forms, replies), not from the
command table. The state is the dict `scope.s["gen"]`, in the units the queries print: Hz, s, V,
percent. It starts as the real scope answered on 2026-12-01 with its generator untouched
(tests/data/real_2026-12-01/generator_queries.txt), which is not a tidy state: amplitude 0 V beside
high +0.5 V and low -0.5 V, symmetry 0.0, and the duty cycle 500.000 (the stored 5000 permille).

What a setter does, as the firmware does it: parse the argument (an `e` anywhere: a plain number
in base units; else a unit letter at a fixed place from the end), store the value, run the limit
check for that parameter, and put the old value back when the check fails. Nothing is reported.

    frequency    0.1 Hz .. 25 MHz sine, 5 MHz square / pulse / arbitrary, 1 MHz ramp; the period follows
    amplitude    10 mV steps; at least max(10 mV, 20 mV x k), and amplitude + 2 |offset| <= 5 V x k,
                 with k = R / (R + 50) for a load of R ohm and 1 for High Z; high and low follow
    offset       the same bound; high and low follow
    high, low    amplitude and offset follow, and must pass the same bound
    symmetry     0 .. 100 %
    duty         the width must stay 40 ns away from both ends of the period; 50 % only from 1 MHz on
    width        40 ns .. period - 40 ns; the duty follows
    rise, fall   max(8 ns, period / 10240) .. 0.625 x min(width, period - width)
    load         INF = High Z, 1 .. 10000 ohm; amplitude, offset, high and low are rescaled so that the
                 open-circuit signal stays the same. DEF sets 50 ohm and stops before the rescaling
    waveform     always switches the output on; the frequency is clamped to the new waveform's maximum

Estimated, not read from the firmware: which way the 10 mV step rounds (here: toward zero), and how
a pulse is refitted after a change of frequency (here: the duty is kept and the width follows).
"""
import re

WAVES = ("SINe", "SQUare", "RAMP", "PULSe", "AMPalt", "ATTalt", "STairD", "STairUD", "STairUp", "BESSelJ",
         "BESSelY", "SINC")
F_MIN = 0.1
F_MAX = {"SINe": 25e6, "SQUare": 5e6, "RAMP": 1e6, "PULSe": 5e6}       # every arbitrary waveform: 5 MHz
F_MAX_ARB = 5e6
EDGE_MIN, WIDTH_MIN = 8e-9, 40e-9
_FLOAT = re.compile(r"\s*[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_UNITS = {"freq": ({"m": 1e-3, "u": 1e-6, "U": 1e-6, "k": 1e3, "K": 1e3, "M": 1e6}, 3),      # letter -> factor, place from the end
          "time": ({"n": 1e-9, "u": 1e-6, "U": 1e-6, "m": 1e-3, "k": 1e3, "K": 1e3}, 2),
          "volt": ({"m": 1e-3, "k": 1e3, "K": 1e3}, 2)}
# node name -> (state key, kind of argument, printf format of the reply)
NODES = (("FREQuency", "freq", "freq", "%e"), ("PERiod", "period", "time", "%e"), ("AMPLitude", "amp", "volt", "%e"),
         ("OFFSet", "offset", "volt", "%e"), ("HIGHt", "high", "volt", "%e"), ("LOW", "low", "volt", "%e"),
         ("SYMMetry", "symm", "percent", "%.1f"), ("DTYCycle", "duty", "percent", "%.3f"), ("WIDTh", "width", "time", "%e"),
         ("RISing", "rise", "time", "%e"), ("FALing", "fall", "time", "%e"))


def defaults():
    """The generator as the real scope reported it, untouched (2026-12-01)."""
    return dict(wave="SINe", out="OFF", freq=1000.0, period=1e-3, amp=0.0, offset=0.0, high=0.5, low=-0.5, symm=0.0,
                duty=500.0, width=5e-4, rise=1.95312e-6, fall=1.95312e-6, highz=True, ohms=50, buzzer="ON")


def f_max(wave):
    return F_MAX.get(wave, F_MAX_ARB)


def load_factor(g):
    """k: the part of the open-circuit signal that reaches the load."""
    return 1.0 if g["highz"] else g["ohms"] / (g["ohms"] + 50.0)


def _atof(text):
    m = _FLOAT.match(text)
    return float(m.group()) if m else 0.0


def parse(kind, arg):
    """The argument of a generator setter as the firmware reads it (scpi.md 3.7)."""
    if "e" in arg or "E" in arg or kind == "percent":
        return _atof(arg)                                    # plain number, any suffix ignored
    letters, place = _UNITS[kind]
    return _atof(arg) * letters.get(arg[-place:len(arg) - place + 1], 1.0)


def _step(volts):
    """Quantised to the 10 mV step (toward zero: an estimate)."""
    return int(round(volts * 1000, 6) / 10) / 100.0


def _levels_ok(g, amp, offset):
    k = load_factor(g)
    return amp >= max(0.010, 0.020 * k) - 1e-9 and amp + 2 * abs(offset) <= 5.0 * k + 1e-9


def _fit_pulse(g):
    """A pulse after its period changed: the duty is kept (50 % from 1 MHz on), width and edges follow."""
    period = g["period"]
    duty = 50.0 if g["freq"] >= 1e6 else min(99.9, max(0.1, g["duty"]))
    width = min(period - WIDTH_MIN, max(WIDTH_MIN, duty / 100.0 * period))
    g["width"], g["duty"] = width, width / period * 100.0
    low, high = edge_limits(g)
    for key in ("rise", "fall"):
        g[key] = min(max(g[key], low), max(low, high))


def edge_limits(g):
    """(least, most) rise or fall time for the period and width as they are."""
    period, width = g["period"], g["width"]
    return max(EDGE_MIN, period / 10240.0), 0.625 * min(width, period - width)


def set_value(g, key, value):
    """One parameter through its limit check. Returns the status: 0 taken, 4 refused (nothing changed)."""
    if key in ("freq", "period"):
        if value <= 0:
            return 4
        freq = value if key == "freq" else 1.0 / value
        if not F_MIN * (1 - 1e-9) <= freq <= f_max(g["wave"]) * (1 + 1e-9):
            return 4
        g["freq"], g["period"] = (value, 1.0 / value) if key == "freq" else (1.0 / value, value)
        if g["wave"] == "PULSe":
            _fit_pulse(g)
    elif key in ("amp", "offset"):
        amp, offset = (_step(value), g["offset"]) if key == "amp" else (g["amp"], _step(value))
        if not _levels_ok(g, amp, offset):
            return 4
        g.update(amp=amp, offset=offset, high=round(offset + amp / 2, 6), low=round(offset - amp / 2, 6))
    elif key in ("high", "low"):
        high, low = (_step(value), g["low"]) if key == "high" else (g["high"], _step(value))
        amp, offset = round(high - low, 6), round((high + low) / 2, 6)
        if not _levels_ok(g, amp, offset):
            return 4
        g.update(high=high, low=low, amp=amp, offset=offset)
    elif key == "symm":
        if not 0.0 <= value <= 100.0:
            return 4
        g["symm"] = round(value, 1)
    elif key in ("duty", "width"):
        period = g["period"]
        width = value / 100.0 * period if key == "duty" else value
        if not WIDTH_MIN * (1 - 1e-9) <= width <= (period - WIDTH_MIN) * (1 + 1e-9):
            return 4
        if key == "duty" and not 0.1 <= value <= 99.9:
            return 4
        if g["freq"] >= 1e6 and abs(width / period - 0.5) > 1e-6:
            return 4                                         # from 1 MHz on the duty is 50 %
        g["width"], g["duty"] = width, width / period * 100.0
    elif key in ("rise", "fall"):
        low, high = edge_limits(g)
        if not low * (1 - 1e-9) <= value <= high * (1 + 1e-9):
            return 4
        g[key] = value
    else:
        return 3
    return 0


def set_wave(g, wave):
    """A waveform: the output goes on, and the frequency is clamped to what the waveform takes."""
    g["wave"], g["out"] = wave, "ON"
    if g["freq"] > f_max(wave):
        g["freq"], g["period"] = f_max(wave), 1.0 / f_max(wave)
    if wave == "PULSe":
        _fit_pulse(g)


def set_load(g, arg):
    """:FUNCtion:LOAD as the setter 0x0802B3E8 does it. Returns the status."""
    before = load_factor(g)
    if "DEF" in arg:
        g["highz"], g["ohms"] = False, 50
    if "INF" in arg and not g["highz"]:
        g["highz"] = True
    else:
        m = re.match(r"\s*[+-]?\d+", arg)
        ohms = int(m.group()) if m else 0
        if not 1 <= ohms <= 10000:
            return 3                                         # `DEF` ends here: 50 ohm, nothing rescaled
        g["highz"], g["ohms"] = False, ohms
    factor = load_factor(g) / before
    for key in ("amp", "offset", "high", "low"):
        g[key] = _step(g[key] * factor)
    return 0


def load_text(g):
    return "INF" if g["highz"] else "DEF" if g["ohms"] == 50 else "%d" % g["ohms"]
