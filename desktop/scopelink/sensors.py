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
    SCOPE ON|OFF                                   Show on screen: the meter's reading on the scope screen
                                                   (builds from SCOPE_BUILD on; `scope=` in the answer)
A <num> is [-]digits[.digits]: 1 to 9 digits before the point, 0 to 6 after it, 13 characters at most.

The table spells each word one way (upper case, as above). The firmware takes a Scale unit of any 4 printable
characters but `#`, `=` and blanks; the command gate (scopelink.gate) lets only letters, digits and `. + -`
through, so a unit like `%` or `m/s` can only be set in the scope's file METER.TXT. SENSOR_BUILD is the first
build with all seven sensors and `trip=` in the answer; on a build from before the sensors `:DECode SEN...` is
read as STOP.
"""
import re

SENSOR_BUILD = 29202363
SCOPE_BUILD = 29255684                                  # the first build with SCOPE (Show on screen)
KINDS = ("off", "tc", "clamp", "scale", "rtd", "db", "loop")
KIND_NAMES = ("Off", "Thermocouple", "Clamp / shunt", "Scale", "RTD", "dB", "4-20 mA")
TC_TYPES = ("K", "J", "T", "E", "N")
UNITS = ("C", "F", "K")
RTD_TYPES = ("100", "1000")
REFS = ("600", "50", "75", "8", "4", "v")
REF_NAMES = ("dBm 600 Ohm", "dBm 50 Ohm", "dBm 75 Ohm", "dBm 8 Ohm", "dBm 4 Ohm", "dBV")
ALARMS = ("off", "above", "below", "outside")
ALARM_NAMES = ("Off", "Above", "Below", "Outside")
SCOPES = ("off", "on")
FUNCTIONS = ("", "DC mV", "V or mV", "any", "Ohm", "AC V", "DC A")      # what each sensor needs of the meter

# The settings as `:DECode? S` names them, with the firmware's defaults (fw/sensor.c sen_defaults); numbers as
# their texts, cj as an int, an empty Scale unit as "".
DEFAULTS = {"kind": "off", "type": "K", "cj": 25, "tunit": "C", "mva": "10.000", "rtd": "100", "ref": "600",
            "ma0": "4.000", "ma100": "20.000", "m": "1", "b": "0", "sunit": "", "alarm": "off", "hi": "0", "lo": "0",
            "scope": "off"}
SETTINGS = tuple(DEFAULTS)
NEWER = ("scope",)                      # settings an older sensor build does not have: sent only to a scope that reports them
# the command word of each setting (the kind is its own word)
WORD = {"type": "TYPE", "cj": "CJ", "tunit": "UNIT", "mva": "MVA", "rtd": "PT", "ref": "REF", "ma0": "MA0",
        "ma100": "MA100", "m": "M", "b": "B", "sunit": "SU", "alarm": "ALARM", "hi": "HI", "lo": "LO", "scope": "SCOPE"}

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


_RANGE = re.compile(r"-?\d{1,9}(?:\.\d{1,4})?")        # an end of the 4-20 mA range, as the scope's keypad takes it
NUM_MAX = 13                                            # fw/sensor.h SEN_NUM_MAX


def micro(text):
    """A number's text (number_ok's form) in micro-units, exactly; None if it is no such number."""
    if not number_ok(text):
        return None
    neg = text.startswith("-")
    whole, _, frac = text.lstrip("-").partition(".")
    v = int(whole) * 1_000_000 + int((frac + "000000")[:6])
    return -v if neg else v


def micro_text(v, most=NUM_MAX):
    """Micro-units as the firmware writes them (fw/sensor.c sen_put_micro): no trailing zeros ("-2.5", "625"),
    decimals dropped (cut, not rounded) to fit `most` characters, "OL" when the whole part does not fit."""
    whole, frac = divmod(abs(v), 1_000_000)
    w, dec = str(whole), 6
    while dec and frac % 10 == 0:
        frac //= 10
        dec -= 1
    sign = 1 if v < 0 else 0
    if len(w) + sign > most:
        return "OL"
    while dec and len(w) + sign + 1 + dec > most:
        frac //= 10
        dec -= 1
    out = ("-" if v < 0 and (w != "0" or dec) else "") + w
    return out + (f".{frac:0{dec}d}" if dec else "")


def loop_range(m, b):
    """4-20 mA: the ends of the sensor's range from Scale's m and b (the value is m x % + b, fw/sensor.c sen_loop):
    (Range low, Range high) = (b, 100 m + b) as the scope shows them; ("", "") if m or b is no number."""
    mm, bb = micro(m), micro(b)
    if mm is None or bb is None:
        return "", ""
    return micro_text(bb), micro_text(bb + 100 * mm)


def loop_mb(low, high):
    """The other way, as the scope's keypad sets it (fw/sensor.c sen_key_set): m = (high - low) / 100 to the
    micro-unit (halves away from zero), b = low. Each end: a sign, up to 9 digits, up to 4 decimals; ValueError
    naming the end otherwise."""
    ends = []
    for name, text in (("Range low", low), ("Range high", high)):
        if not isinstance(text, str) or len(text) > NUM_MAX or not _RANGE.fullmatch(text):
            raise ValueError(f"{name} {text!r} is no number of the scope's: a sign, up to 9 digits, up to 4 decimals")
        ends.append(micro(text))
    d = ends[1] - ends[0]
    m = -((50 - d) // 100) if d < 0 else (d + 50) // 100
    m_text, b_text = micro_text(m), micro_text(ends[0])
    if not (number_ok(m_text) and number_ok(b_text)):
        raise ValueError(f"Range low {low} and Range high {high} do not fit Scale's m and b")
    return m_text, b_text


def with_loop_range(current, wanted):
    """`wanted` (a dict of SETTINGS) with the Sensors panel's Range low / high (`range_lo`, `range_hi`) turned into
    m and b when the sensor is 4-20 mA; without those two keys in any case. A range that is what the scope's m and b
    (or the wanted ones) already make leaves m and b as they are, so nothing is sent for it. ValueError (naming the
    range's end) if an end is no number."""
    out = {k: v for k, v in wanted.items() if k not in ("range_lo", "range_hi")}
    if out.get("kind") != "loop" or "range_lo" not in wanted or "range_hi" not in wanted:
        return out
    ends = (wanted["range_lo"], wanted["range_hi"])
    if ends == loop_range(out.get("m"), out.get("b")):
        return out
    m, b = loop_mb(*ends)
    for name, text in (("m", m), ("b", b)):               # the scope's own text, if it is the same number ("0.10")
        have = (current or {}).get(name)
        out[name] = have if have is not None and micro(have) == micro(text) else text
    return out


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
          "alarm": lambda v: v in ALARMS, "hi": number_ok, "lo": number_ok, "scope": lambda v: v in SCOPES}.get(name)
    if ok is None:
        raise ValueError(f"no setting {name!r}")
    if not ok(value):
        raise ValueError(f"{value!r} is not a value of {name}")
    if name == "sunit":
        value = value or "-"
    elif name in ("alarm", "ref", "scope"):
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
        if name in ("alarm", "ref", "scope"):
            if value != value.upper():
                return False
            return word_of(name, value.lower()) == "SENsor " + rest
        return word_of(name, value) == "SENsor " + rest
    except ValueError:
        return False


def commands(current, wanted):
    """The `:DECode` words that make the scope's settings `current` into `wanted` (two dicts of SETTINGS; a setting
    missing from wanted stays): the settings first, the sensor last. ValueError if a wanted value is no value.
    A NEWER setting goes only to a scope whose answer has it (an older build would not know the word)."""
    out, kind = [], None
    for name in SETTINGS:
        if name not in wanted or (current is not None and current.get(name) == wanted[name]):
            continue
        if name in NEWER and (current is None or name not in current):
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
            elif name in ("kind", "alarm", "ref", "scope"):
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


def apply(state, rest, build=None):
    """The simulator: `:DECode SENsor <rest>` on the settings dict `state` as the firmware takes it (either case,
    blanks before the value); True if it was a command. Units and numbers as the firmware checks them. `build`: a
    build from before SCOPE_BUILD does not know SCOPE (None = the newest)."""
    rest = rest.strip() if isinstance(rest, str) else ""
    first, _, value = rest.partition(" ")
    value = value.strip()
    up = first.upper()
    if up == "SCOPE" and build is not None and build < SCOPE_BUILD:
        return False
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
    for name2, choices in (("type", TC_TYPES), ("tunit", UNITS), ("rtd", RTD_TYPES), ("ref", REFS), ("alarm", ALARMS),
                           ("scope", SCOPES)):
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


def report(state, fits=False, val=None, vunit=None, trip=0, file="ok", build=None):
    """The simulator's `:DECode? S` line (without `# end`); `scope=` from SCOPE_BUILD on (build None = the newest)."""
    s = dict(DEFAULTS)
    s.update(state)
    scope = "" if build is not None and build < SCOPE_BUILD else " scope=" + s["scope"]
    return ("# sensor kind=%s type=%s cj=%d tunit=%s mva=%s rtd=%s ref=%s ma0=%s ma100=%s m=%s b=%s sunit=%s alarm=%s "
            "hi=%s lo=%s%s fits=%d val=%s vunit=%s trip=%d file=%s"
            % (s["kind"], s["type"], s["cj"], s["tunit"], s["mva"], s["rtd"], s["ref"], s["ma0"], s["ma100"], s["m"], s["b"],
               s["sunit"] or "-", s["alarm"], s["hi"], s["lo"], scope, 1 if fits else 0, val or "-", vunit or "-", trip, file))
