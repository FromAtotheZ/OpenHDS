"""What the multimeter says, read out of its SCPI replies. No Qt, nothing is sent from here.

The scope has no single "what are you showing" reply; the picture is put together from five kinds
(analysis/device/scpi.md 3.9, dmm_and_generator.md 1.7; the texts read from the firmware image):

    :DMM:CONFigure?            RESistance / DIODe / CONTinuity / CAPacitance, or `error` in any other function
    :DMM:CONFigure:VOLTage?    DC / AC, or `error` outside the voltage functions
    :DMM:CONFigure:CURRent?    DC / AC, or `error` outside the current functions
    :DMM:RANGe?                the range label: 200mV 2V 20V 200V 1000V (AC 750V), 200mA 10A, 200 2k .. 100M with
                               the ohm sign (two UTF-8 bytes, which the link's ASCII reader turns into two
                               U+FFFD), 20nF .. 20mF, and one blank for diode and continuity. `200mV` means
                               the mV input, `200mA` the mA input: these are inputs, not ranges of V and A
    :DMM:MEAS?                 the reading in V, A, ohm or F as `%.04e`: the five digits of the display
    :DMM:REL?                  OFF, or the reference as the screen has it: `12.345 V`, `09.980 k` + ohm sign
    :DMM:HOLD?                 OFF / ON

Two things these replies cannot say, and the app therefore does not claim:

  - **Overload.** `:DMM:MEAS?` runs the screen text through atof, so `OL` arrives as `0.0000e+00`,
    the same characters as a reading of zero. `parse_reading` calls that ZERO_OR_OL, and it is
    shown as such, never as the number 0. A zero with a minus sign (`-0.0000e+00`) can only be a
    reading. Should a reply ever carry the text `OL` (the scope's own log file does), it is OVERLOAD.
  - **Auto or manual range.** `:DMM:AUTo?` answers with the range label, like `:DMM:RANGe?`.

The patched firmware from build 28899978 on has one reply that says all of it, and both of these
(`:DECode? M`, scopelink.parsers.parse_dmm_line; `has_combined` tells whether the connected scope
has it): the function with its input, the range, auto or manual, HOLD, REL, the reading as the
screen shows it, a real `OL`, the number of the meter chip's reading and the scope's own MIN / AVG /
MAX. `from_line` puts such a line into the words of this module. It does not carry the REL
reference; that one still comes from `:DMM:REL?`.
"""
import math
import re
from dataclasses import dataclass
from typing import Optional

from scopelink.errors import ScopeLinkError

OHM, MICRO, MINUS = "Ω", "µ", "−"
VALUE, OVERLOAD, ZERO_OR_OL, NO_NUMBER = "value", "overload", "zero or overload", "no number"
CONF, VOLT, CURR = ":DMM:CONFigure", ":DMM:CONFigure:VOLTage", ":DMM:CONFigure:CURRent"
RANGE, MEAS, REL, HOLD, AUTO = ":DMM:RANGe", ":DMM:MEAS", ":DMM:REL", ":DMM:HOLD", ":DMM:AUTo"
NOT_THIS = "error"                  # what a function query says in a function that is not its own
COMBINED, COMBINED_TEXT = ":DECode", "M"    # the query that answers with the multimeter in one line: `:DECode? M`
COMBINED_BUILD = 28899978           # the first build of the patch that has it


class ReadError(ScopeLinkError, ValueError):
    """A multimeter reply that is not in a documented form."""


@dataclass(frozen=True)
class Function:
    key: str            # dcv acv dca aca res cont diode cap
    short: str          # DCV, as the scope's own log names it
    name: str           # DC voltage
    unit: str           # V A Ω F: the unit :DMM:MEAS? answers in
    group: str          # voltage, current, other: which query tells it
    path: str           # the setter that selects it ...
    word: str           # ... and its argument
    open_is_ol: bool    # nothing connected reads OL in this function


FUNCTIONS = (
    Function("dcv", "DCV", "DC voltage", "V", "voltage", VOLT, "DC", False),
    Function("acv", "ACV", "AC voltage", "V", "voltage", VOLT, "AC", False),
    Function("dca", "DCA", "DC current", "A", "current", CURR, "DC", False),
    Function("aca", "ACA", "AC current", "A", "current", CURR, "AC", False),
    Function("res", "R", "Resistance", OHM, "other", CONF, "RESistance", True),
    Function("cont", "CONT", "Continuity", OHM, "other", CONF, "CONTinuity", True),
    Function("diode", "DIODE", "Diode", "V", "other", CONF, "DIODe", True),
    Function("cap", "CAP", "Capacitance", "F", "other", CONF, "CAPacitance", False),
)
BY_KEY = {f.key: f for f in FUNCTIONS}
QUERY_OF_GROUP = {"voltage": VOLT, "current": CURR, "other": CONF}
_BY_REPLY = {(f.path, f.word): f for f in FUNCTIONS}
CSV_UNIT = {"V": "V", "A": "A", OHM: "Ohm", "F": "F"}


def function_from(path, reply):
    """The function a function query's reply names, or None for `error` (another group has it).
    Raises ReadError for a text the firmware does not have."""
    text = reply.strip() if isinstance(reply, str) else reply
    if text == NOT_THIS:
        return None
    found = _BY_REPLY.get((path, text))
    if found is None:
        raise ReadError(f"{path}? answered {reply!r}")
    return found


# ---- the range ----

_RANGE = re.compile(r"(\d+)([munkM]?)([VAF]|" + OHM + r")")
_PREFIX = {"": 1.0, "m": 1e-3, "u": 1e-6, "n": 1e-9, "k": 1e3, "M": 1e6}
# (unit, label) -> (prefix of the display, decimals): the digits the scope's own screen has in that range
_DISPLAY = {
    ("V", "200mV"): ("m", 2), ("V", "2V"): ("", 4), ("V", "20V"): ("", 3), ("V", "200V"): ("", 2), ("V", "1000V"): ("", 1),
    ("V", "750V"): ("", 1), ("A", "200mA"): ("m", 2), ("A", "2A"): ("", 4), ("A", "10A"): ("", 3),
    (OHM, "200" + OHM): ("", 2), (OHM, "2k" + OHM): ("k", 4), (OHM, "20k" + OHM): ("k", 3), (OHM, "200k" + OHM): ("k", 2),
    (OHM, "2M" + OHM): ("M", 4), (OHM, "20M" + OHM): ("M", 3), (OHM, "100M" + OHM): ("M", 2),
    ("F", "20nF"): ("n", 3), ("F", "200nF"): ("n", 2), ("F", "2uF"): ("u", 4), ("F", "20uF"): ("u", 3),
    ("F", "200uF"): ("u", 2), ("F", "2mF"): ("m", 4), ("F", "20mF"): ("m", 3),
}
_BLANK = {"cont": ("", 2), "diode": ("", 4)}            # no range label: 200 ohm with two decimals, volts with four


def clean_range(reply):
    """The range label as the firmware has it (`20k` + ohm sign), "" for the blank of diode and
    continuity. The ohm sign may arrive whole, or as the two U+FFFD the link's ASCII reader makes of it."""
    if not isinstance(reply, str):
        raise ReadError(f"not a range label: {reply!r}")
    text = reply.strip().replace("��", OHM).replace("Î©", OHM)
    if text and not _RANGE.fullmatch(text):
        raise ReadError(f"not a range label: {reply!r}")
    return text


def range_text(label):
    """`20 kΩ`, `200 mV`, `2 µF`; a dash where there is none."""
    m = _RANGE.fullmatch(label or "")
    if not m:
        return "–"
    return f"{m.group(1)} {MICRO if m.group(2) == 'u' else m.group(2)}{m.group(3)}"


def full_scale(label):
    """The range in base units (20e3 for `20k` + ohm sign), or None."""
    m = _RANGE.fullmatch(label or "")
    return float(m.group(1)) * _PREFIX[m.group(2)] if m else None


def input_of(function, label):
    """Which input a voltage or current function is on: `mV` / `V`, `mA` / `A`; "" for the others
    and while the range is not known."""
    if function is None or not label:
        return ""
    if function.group == "voltage":
        return "mV" if label == "200mV" else "V"
    if function.group == "current":
        return "mA" if label == "200mA" else "A"
    return ""


def can_step_range(function, label):
    """Has this function more than one range to step through by hand? Voltage on the V input and
    resistance. (The scope's own Measure key leaves the mV and mA inputs alone as well.)"""
    return function is not None and (function.key == "res" or (function.group == "voltage" and input_of(function, label) == "V"))


# ---- the reading ----

_NUMBER = re.compile(r"([+-]?)(\d+(?:\.\d*)?|\.\d+)(?:[eE]([+-]?\d+))?")


@dataclass(frozen=True)
class Reading:
    kind: str                   # VALUE, OVERLOAD, ZERO_OR_OL; from the combined reply also NO_NUMBER
    value: float = 0.0          # base units; meaningful for VALUE only
    text: str = ""              # from the combined reply: the reading as the scope's screen shows it (`12.34`) ...
    unit: str = ""              # ... and its unit there (`mV`); both empty for a :DMM:MEAS? reply

    @property
    def is_value(self):
        return self.kind == VALUE


def parse_reading(reply):
    """A :DMM:MEAS? reply. `0.0000e+00` (any spelling of plus zero) is ZERO_OR_OL: the firmware
    prints that for the screen text `OL` and for a display of all zeros alike."""
    if not isinstance(reply, str):
        raise ReadError(f"not a reading: {reply!r}")
    text = reply.strip()
    if text.upper() in ("OL", "0L", "O.L", "OVERLOAD"):
        return Reading(OVERLOAD)
    m = _NUMBER.fullmatch(text)
    if not m:
        raise ReadError(f"not a reading: {reply!r}")
    value = float(text)
    if not math.isfinite(value):
        raise ReadError(f"not a finite reading: {reply!r}")
    if value == 0.0 and m.group(1) != "-":
        return Reading(ZERO_OR_OL)
    return Reading(VALUE, value + 0.0)              # (-0.0 + 0.0 is plain zero)


def display_form(function, label):
    """(prefix, decimals) the scope's screen uses for this function and range, or None when the
    range is not one of the known labels."""
    if function is None:
        return None
    if function.key in _BLANK and not label:
        return _BLANK[function.key]
    return _DISPLAY.get((function.unit, label))


def show(value, function, label="", signed=False, extra=0):
    """(number, unit) as the panel prints a reading: `12.345`, `V`. With a known range the digits
    are the screen's (and `extra` more, for an average); else five significant digits with the
    prefix that suits the value."""
    unit = function.unit if function is not None else ""
    if value is None or not math.isfinite(value):
        return "–", unit
    form = display_form(function, label)
    if form is not None:
        prefix, decimals = form
        text = f"{abs(value) / _PREFIX[prefix]:.{decimals + extra}f}"
    else:
        prefix, text = _five_digits(abs(value))
    sign = MINUS if value < 0 and float(text) != 0 else "+" if signed and value > 0 else ""
    return sign + text, (MICRO if prefix == "u" else prefix) + unit


def _five_digits(a):
    if a == 0:
        return "", "0.0000"
    for prefix, factor in (("M", 1e6), ("k", 1e3), ("", 1.0), ("m", 1e-3), ("u", 1e-6), ("n", 1e-9)):
        if a >= factor * 0.99995 or prefix == "n":
            x = a / factor
            whole = max(1, len(str(int(x))))
            return prefix, f"{x:.{max(0, 5 - whole)}f}"


def text(value, function, label="", signed=False, extra=0):
    """`12.345 V` in one piece."""
    number, unit = show(value, function, label, signed, extra)
    return f"{number} {unit}".rstrip()


def digit(reading, function=None, label=""):
    """One digit of the last place of a reading, in base units: 0.001 for `12.345 V`, 1e-5 for
    `12.34 mV`, 1 for `9.980 kΩ`. From the scope's own text where the reply has one (the combined
    reply), else from the digits its screen has in this range, else from the five significant
    digits the panel shows. None when none of these is known (an overload with no range)."""
    if reading is None:
        return None
    if reading.text and any(c.isdigit() for c in reading.text):
        whole, dot, decimals = reading.text.partition(".")
        unit = reading.unit or ""
        prefix = unit[0] if len(unit) > 1 and unit[0] in ("m", "u", MICRO, "n", "k", "M") else ""
        return 10.0 ** -len(decimals if dot else "") * _PREFIX["u" if prefix == MICRO else prefix]
    form = display_form(function, label)
    if form is not None:
        prefix, decimals = form
        return 10.0 ** -decimals * _PREFIX[prefix]
    if reading.is_value and reading.value != 0 and math.isfinite(reading.value):
        prefix, shown = _five_digits(abs(reading.value))
        return 10.0 ** -len(shown.partition(".")[2]) * _PREFIX[prefix]
    return None


# ---- REL ----

_REL = re.compile(r"(-?)\s*(\d+(?:\.\d*)?)\s*([munkM]?)\s*([VAF]|" + OHM + r")?")


@dataclass(frozen=True)
class Reference:
    value: float                # base units
    text: str                   # as the scope gave it, tidied: `9.980 kΩ`


def parse_rel(reply):
    """None for OFF, else the reference value. Its text is the screen's (`09.980 k` + ohm sign)."""
    if not isinstance(reply, str):
        raise ReadError(f"not a REL reply: {reply!r}")
    raw = reply.strip().replace("��", OHM).replace("Î©", OHM)
    if raw == "OFF":
        return None
    m = _REL.fullmatch(raw)
    if not m:
        raise ReadError(f"not a REL reply: {reply!r}")
    sign, digits, prefix, unit = m.groups()
    value = float(digits) * _PREFIX[prefix] * (-1 if sign else 1)
    whole, dot, rest = digits.partition(".")
    shown = (whole.lstrip("0") or "0") + dot + rest                 # the screen pads with zeros: 09.980
    return Reference(value, f"{MINUS if sign else ''}{shown} {MICRO if prefix == 'u' else prefix}{unit or ''}".rstrip())


def parse_hold(reply):
    text_ = reply.strip() if isinstance(reply, str) else reply
    if text_ not in ("ON", "OFF"):
        raise ReadError(f"not a HOLD reply: {reply!r}")
    return text_ == "ON"


# ---- the combined reply: `:DECode? M` ----

def has_combined(identity):
    """Does the connected firmware answer `:DECode? M` with the multimeter's line? The patch has to
    be in use (not the stock firmware, not safe mode, a build the link accepts) and say it has
    `meter` (`:DECode? C`), or - a build that does not say - be of build 28899978 or later.
    identity: scopelink's Identity, or None."""
    from . import features                      # (features reads COMBINED_BUILD from here)
    return features.has(identity, "meter")


# fn= of the line (the function as the scope's header names it) -> (function key, input)
_LINE_FUNCTIONS = {
    "DCV": ("dcv", "V"), "DCmV": ("dcv", "mV"), "ACV": ("acv", "V"), "ACmV": ("acv", "mV"),
    "DCA": ("dca", "A"), "DCmA": ("dca", "mA"), "DCuA": ("dca", MICRO + "A"),
    "ACA": ("aca", "A"), "ACmA": ("aca", "mA"), "ACuA": ("aca", MICRO + "A"),
    "OHM": ("res", ""), "CAP": ("cap", ""), "DIODE": ("diode", ""), "CONT": ("cont", ""),
}
_LINE_UNITS = {"ohm": OHM, "kohm": "k" + OHM, "Mohm": "M" + OHM, "uA": MICRO + "A", "uF": MICRO + "F"}
_CHARGE = re.compile(r"(-?)(\d+(?:\.\d+)?)(m?Ah)")


@dataclass(frozen=True)
class ScopeNumbers:
    """The scope's own numbers (the patch's meter screen), as the combined reply reports them."""
    screen: str                     # `new`: the meter screen, which keeps them; `stock`: the stock screen, none
    count: Optional[int]            # readings in minimum / average / maximum
    minimum: Optional[float]        # base units
    average: Optional[float]
    maximum: Optional[float]
    charge: str                     # as the scope shows it (`12.345 mAh`); "" where it counts none
    log: str                        # its own Log to file: off, on, err; "" when the line did not say
    rows: Optional[int]             # rows that log has written


@dataclass(frozen=True)
class Combined:
    """One `:DECode? M` line in the words of this module."""
    function: Optional[Function]    # None: a function name this app does not know
    function_text: str              # fn= as it came
    input: str                      # V mV A mA µA; "" for the functions that have one input only
    label: str                      # the range in the spelling of :DMM:RANGe? (`20k` + ohm sign); "" where there is none
    auto: Optional[bool]            # automatic range (True), manual (False); None: not said
    hold: Optional[bool]
    rel: Optional[bool]
    reading: Reading
    seq: Optional[int]              # the number of the meter chip's reading: the same again = the same reading
    scope: ScopeNumbers


def _blank_zeros(text):
    """`012.34` -> `12.34`: the stock screen pads with zeros, the meter screen blanks them."""
    sign, digits = (text[0], text[1:]) if text[:1] in ("-", "+") else ("", text)
    while len(digits) > 1 and digits[0] == "0" and digits[1].isdigit():
        digits = digits[1:]
    return ("-" if sign == "-" else "") + digits


def _line_reading(line):
    shown = line.value_text or ""
    if line.overload or shown.upper() == "OL":
        return Reading(OVERLOAD, text="OL")
    unit = _LINE_UNITS.get(line.unit, line.unit or "")
    if line.value is None:                              # nothing on the screen, a text nobody knows, no unit
        return Reading(NO_NUMBER, text=shown, unit=unit)
    number = _blank_zeros(shown)
    if line.value == 0:
        number = number.lstrip("-")
    return Reading(VALUE, line.value + 0.0, number.replace("-", MINUS), unit)


def _line_charge(text):
    m = _CHARGE.fullmatch(text or "")
    return f"{MINUS if m.group(1) else ''}{m.group(2)} {m.group(3)}" if m else (text or "")


def from_line(line):
    """A parsed `:DECode? M` line of a scope in multimeter mode (scopelink.parsers.DmmLine with
    `on`) as a Combined. Whatever the line does not say stays None or empty; nothing is guessed."""
    key, input_ = _LINE_FUNCTIONS.get(line.function, (None, ""))
    label = (line.range or "").replace("ohm", OHM)
    numbers = ScopeNumbers(line.screen or "", line.count, line.minimum, line.average, line.maximum,
                           _line_charge(line.charge), line.log or "", line.rows)
    return Combined(BY_KEY.get(key), line.function or "", input_, label if _RANGE.fullmatch(label) else "", line.auto,
                    line.hold, line.rel, _line_reading(line), line.seq, numbers)


UNKNOWN_REFERENCE = Reference(math.nan, "")             # REL is on and the scope has not said to what
