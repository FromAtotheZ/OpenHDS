"""The multimeter sensors of the patched firmware (fw/sensor.c, fw/meter.c): the words of `:DECode SENsor`, the
answer of `:DECode? S`, and what a change of the settings needs sent. One model for the command table
(table.DecodeArg), the simulator (sim.SimScope) and the Sensors panel (scopeapp.sensors).

The firmware's rules (docs/USING.md "Sensors"): one setting per command, behind `:DECode SENsor `:

    OFF | TC | CLAMP | SCALE | RTD | DB | LOOP     the sensor (LOOP = 4-20 mA)
    TYPE K|J|T|E|N    CJ 0..50    UNIT C|F|K       the thermocouple (UNIT also the RTD's)
    MVA <0.1 .. 10000, 3 decimals>                 the clamp's mV per A
    PT 100|1000                                    the RTD
    REF 600|50|75|8|4|V                            dB: dBm against that load, or dBV
    MA0 / MA100 <0 .. 50, 3 decimals>              4-20 mA: the currents of 0 % and 100 %, in mA
    M <num> | B <num> | SU <unit, - for none>      Scale: m x + b in a unit of up to 4 characters
    ALARM OFF|ABOVE|BELOW|OUTSIDE | HI <num> | LO <num>    the limit alarm
A <num> is [-]digits[.digits]: 1 to 9 digits before the point, 0 to 6 after it, 13 characters at most.

The table spells each word one way (upper case, as above). The firmware takes a Scale unit of any 4 printable
characters but `#`, `=` and blanks; the command gate (scopelink.gate) lets only letters, digits and `. + -`
through, so a unit like `%` or `m/s` can only be set in the scope's file METER.TXT. SENSOR_BUILD is the first
build with all seven sensors and `trip=` in the answer; on a build from before the sensors `:DECode SEN...` is
read as STOP.
"""
import re

SENSOR_BUILD = 29202363
KINDS = ("off", "tc", "clamp", "scale", "rtd", "db", "loop")
KIND_NAMES = ("Off", "Thermocouple", "Clamp / shunt", "Scale", "RTD", "dB", "4-20 mA")
TC_TYPES = ("K", "J", "T", "E", "N")
UNITS = ("C", "F", "K")
RTD_TYPES = ("100", "1000")
REFS = ("600", "50", "75", "8", "4", "v")
REF_NAMES = ("dBm 600 Ohm", "dBm 50 Ohm", "dBm 75 Ohm", "dBm 8 Ohm", "dBm 4 Ohm", "dBV")
ALARMS = ("off", "above", "below", "outside")
ALARM_NAMES = ("Off", "Above", "Below", "Outside")
FUNCTIONS = ("", "DC mV", "V or mV", "any", "Ohm", "AC V", "DC A")      # what each sensor needs of the meter

# The settings as `:DECode? S` names them, with the firmware's defaults (fw/sensor.c sen_defaults); numbers as
# their texts, cj as an int, an empty Scale unit as "".
DEFAULTS = {"kind": "off", "type": "K", "cj": 25, "tunit": "C", "mva": "10.000", "rtd": "100", "ref": "600",
            "ma0": "4.000", "ma100": "20.000", "m": "1", "b": "0", "sunit": "", "alarm": "off", "hi": "0", "lo": "0"}
SETTINGS = tuple(DEFAULTS)
# the command word of each setting (the kind is its own word)
WORD = {"type": "TYPE", "cj": "CJ", "tunit": "UNIT", "mva": "MVA", "rtd": "PT", "ref": "REF", "ma0": "MA0",
        "ma100": "MA100", "m": "M", "b": "B", "sunit": "SU", "alarm": "ALARM", "hi": "HI", "lo": "LO"}

_NUMBER = re.compile(r"-?\d{1,9}(?:\.\d{1,6})?")
_FIXED3 = re.compile(r"\d{1,9}(?:\.\d{1,3})?")
_UNIT_GATE = re.compile(r"[A-Za-z0-9.+-]{1,4}")        # what the gate lets through (and the firmware takes)


def number_ok(text):
    """m, b, a limit: the firmware's number form."""
    return isinstance(text, str) and len(text) <= 13 and bool(_NUMBER.fullmatch(text))


def thousandths(text):
    """A 3-decimal text (the clamp's factor, a 4-20 mA point) in thousandths, or None."""
    if not isinstance(text, str) or not _FIXED3.fullmatch(text):
        return None
    whole, _, frac = text.partition(".")
    return int(whole) * 1000 + int((frac + "000")[:3])


def mva_ok(text):
    v = thousandths(text)
    return v is not None and 100 <= v <= 10_000_000


def ma_ok(text):
    v = thousandths(text)
    return v is not None and v <= 50_000


def unit_ok(text):
    """Scale's unit as the app can send it: empty (sent as `-`) or 1 to 4 letters, digits, `. + -`; `-` alone is
    the firmware's word for none."""
    return text == "" or (isinstance(text, str) and bool(_UNIT_GATE.fullmatch(text)))


def word_of(name, value):
    """The text behind `:DECode ` that sets one setting (name in SETTINGS), or ValueError if the value is none of
    the firmware's."""
    if name == "kind":
        if value not in KINDS:
            raise ValueError(f"no sensor {value!r}")
        return "SENsor " + value.upper()
    if name == "cj":
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 50:
            raise ValueError(f"the cold junction is 0 to 50 C, not {value!r}")
        return f"SENsor CJ {value}"
    ok = {"type": lambda v: v in TC_TYPES, "tunit": lambda v: v in UNITS, "mva": mva_ok, "rtd": lambda v: v in RTD_TYPES,
          "ref": lambda v: v in REFS, "ma0": ma_ok, "ma100": ma_ok, "m": number_ok, "b": number_ok, "sunit": unit_ok,
          "alarm": lambda v: v in ALARMS, "hi": number_ok, "lo": number_ok}.get(name)
    if ok is None:
        raise ValueError(f"no setting {name!r}")
    if not ok(value):
        raise ValueError(f"{value!r} is not a value of {name}")
    if name == "sunit":
        value = value or "-"
    elif name in ("alarm", "ref"):
        value = value.upper()
    return f"SENsor {WORD[name]} {value}"


def command_ok(rest):
    """Is `rest` (the text behind `SENsor `) one of the firmware's commands, in the table's one spelling?"""
    if not isinstance(rest, str):
        return False
    if rest in tuple(k.upper() for k in KINDS):
        return True
    first, sep, value = rest.partition(" ")
    names = {w: n for n, w in WORD.items()}
    name = names.get(first)
    if not sep or name is None:
        return False
    try:
        if name == "cj":
            if not re.fullmatch(r"\d{1,2}", value):
                return False
            return word_of(name, int(value)) == "SENsor " + rest
        if name == "sunit":
            return value == "-" or (value != "" and word_of(name, value) == "SENsor " + rest)
        if name in ("alarm", "ref"):
            if value != value.upper():
                return False
            return word_of(name, value.lower()) == "SENsor " + rest
        return word_of(name, value) == "SENsor " + rest
    except ValueError:
        return False


def commands(current, wanted):
    """The `:DECode` words that make the scope's settings `current` into `wanted` (two dicts of SETTINGS; a setting
    missing from wanted stays): the settings first, the sensor last. ValueError if a wanted value is no value."""
    out, kind = [], None
    for name in SETTINGS:
        if name not in wanted or (current is not None and current.get(name) == wanted[name]):
            continue
        if name == "kind":
            kind = word_of(name, wanted[name])
        else:
            out.append(word_of(name, wanted[name]))
    return out + ([kind] if kind else [])


def parse_report(text):
    """`:DECode? S`: a dict of SETTINGS (what the build reports; missing ones from an older build are not in it)
    plus "fits" (bool), "val" (text or None), "vunit" (text or None), "trip" (0..2 or None), "file" (text or None).
    None if the text is no sensor line."""
    if isinstance(text, (bytes, bytearray)):
        text = bytes(text).decode("ascii", "replace")
    if not isinstance(text, str):
        return None
    line = text.strip().splitlines()[0] if text.strip() else ""
    words = line.split()
    if words[:2] != ["#", "sensor"]:
        return None
    fields = {}
    for word in words[2:]:
        name, eq, value = word.partition("=")
        if eq and name:
            fields.setdefault(name, value)
    out = {}
    for name in SETTINGS:
        if name in fields:
            value = fields[name]
            if name == "cj":
                try:
                    value = int(value)
                except ValueError:
                    continue
            elif name == "sunit" and value == "-":
                value = ""
            elif name in ("kind", "alarm", "ref"):
                value = value.lower()
            out[name] = value
    if "kind" not in out:
        return None
    out["fits"] = fields.get("fits") == "1"
    out["val"] = None if fields.get("val") in (None, "", "-") else fields["val"]
    out["vunit"] = None if fields.get("vunit") in (None, "", "-") else fields["vunit"]
    trip = fields.get("trip")
    out["trip"] = int(trip) if trip in ("0", "1", "2") else None
    out["file"] = fields.get("file")
    return out


def apply(state, rest):
    """The simulator: `:DECode SENsor <rest>` on the settings dict `state` as the firmware takes it (either case,
    blanks before the value); True if it was a command. Units and numbers as the firmware checks them."""
    rest = rest.strip() if isinstance(rest, str) else ""
    first, _, value = rest.partition(" ")
    value = value.strip()
    up = first.upper()
    if up in tuple(k.upper() for k in KINDS) and not value:
        state["kind"] = up.lower()
        return True
    names = {w: n for n, w in WORD.items()}
    name = names.get(up)
    if name is None or not value:
        return False
    if name == "cj":
        if not re.fullmatch(r"\d{1,3}", value) or int(value) > 50:
            return False
        state["cj"] = int(value)
        return True
    if name == "sunit":
        if value == "-":
            value = ""
        elif len(value) > 4 or any(c <= " " or c > "~" or c in "#=" for c in value):
            return False
        state["sunit"] = value
        return True
    for name2, choices in (("type", TC_TYPES), ("tunit", UNITS), ("rtd", RTD_TYPES), ("ref", REFS), ("alarm", ALARMS)):
        if name == name2:
            match = [c for c in choices if c.lower() == value.lower()]
            if not match:
                return False
            state[name] = match[0]
            return True
    if name == "mva" and mva_ok(value) or name in ("ma0", "ma100") and ma_ok(value):
        v = thousandths(value)
        state[name] = f"{v // 1000}.{v % 1000:03d}"
        return True
    if name in ("m", "b", "hi", "lo") and number_ok(value):
        state[name] = value
        return True
    return False


def report(state, fits=False, val=None, vunit=None, trip=0, file="ok"):
    """The simulator's `:DECode? S` line (without `# end`)."""
    s = dict(DEFAULTS)
    s.update(state)
    return ("# sensor kind=%s type=%s cj=%d tunit=%s mva=%s rtd=%s ref=%s ma0=%s ma100=%s m=%s b=%s sunit=%s alarm=%s "
            "hi=%s lo=%s fits=%d val=%s vunit=%s trip=%d file=%s"
            % (s["kind"], s["type"], s["cj"], s["tunit"], s["mva"], s["rtd"], s["ref"], s["ma0"], s["ma100"], s["m"], s["b"],
               s["sunit"] or "-", s["alarm"], s["hi"], s["lo"], 1 if fits else 0, val or "-", vunit or "-", trip, file))
