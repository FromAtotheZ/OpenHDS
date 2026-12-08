"""The allow-list: every command this package can send to the HDS2202S, and nothing else.

The other models of the HDS200 / HDS300 family run the same firmware program, so the same table
serves them; what differs per model (timebases, the generator) is in `models`, whose `refusal`
the link asks before every command, on top of this table.

Source: analysis/device/scpi.md (stock firmware V2.5.1) and the SCPI comment block of fw/decode_ui.c
(the patch's :DECode / :MEMory / :SNAP). One entry per node, keyed by the path in scpi.md spelling.
A node that is missing here cannot be sent; a node that is here can only be sent in the listed
direction(s) and with an argument its validator has rewritten into the form the firmware needs.
A validator also takes the scope's own reply to the same node (`1e+00`, `1.00 V`, `0.00pV`,
`30min`), checked against the replies saved from the scope on 2026-12-01. `requires` names what
must be true on the scope before a command goes out; the link enforces it.

Left out on purpose: everything on scpi.md's do-not-send list, the branch nodes, the aliases under
:TRIGger:SINGle, current-probe mode, the arrow keys of KEYSET, :FUNCtion:RISing as a setter (its
limit check is marked inferred), :DMM:RANGe by range name (`2V`, `200mA`: a key sequence of up to a
second that rests on an inferred assumption about the meter chip), :FUNCtion:LOAD DEF (exits
half-way), *ODN and `end`; of the patch: `:DECode KEY 9` (the System key) and `:MEMory? W`
(experimental, a query with an argument).

`:MEMory? F <start> <count>` (builds from FLASH_BUILD on, fw/decode_ui.c flash_send) reads `count` bytes of the
scope's internal flash from byte `start`: the backup of OWON's bootloader, the program, the settings and the factory
calibration. It only reads. The entry's `app_query` takes its text, and only build_flash_read builds it: build_query
never does, so neither a typed line nor the SCPI bridge can send it (the link's read_flash is the one user).

One query carries a text: `:DECode? M`, the multimeter in one line (fw/decode_ui.c scpi_decode,
fw/meter.c meter_reply; builds from 28899978 on, an older build answers it with the :DECode? report),
`:DECode? L`, the scope's packet log (builds from 28915367 on), `:DECode? T`, the chosen theme
and the eight own theme slots (theme_report; builds from 29184522 on), `:DECode? S`, the sensor,
and from build 29350435 on `:DECode? C`, what the build has (caps_report), and `:DECode? R <list>`,
the rows of one of the scope's list menus (rows_report; `R` alone names the lists; ROW_LISTS).
The firmware looks at the first letter behind `? ` in either case, so `:DECode? m` and
`:DECode? M 1` would do the same; the table has the one spelling of the firmware's command list
(for R: R and each list's whole name, upper case), and nothing else behind a `?` can be built
(`query_args` of the entry, empty for every other node).

:DMM:RANGe is a setter for its five keywords only (scpi.md 3.9, dmm_and_generator.md 1.7; the
setter 0x08036A38 read again in the decompile): `ON` sends the meter chip's RANGE key, the one the
scope's own Measure key sends in multimeter mode (the next manual range); `MV` / `V` swap the mV
and the V input and `MA` / `A` the mA and the 10 A input, as soft key F3 does. The firmware's
switch falls through from `V` into `MA`: `V` sent in a current function switches A to mA. So
`MV` / `V` belong in a voltage function and `MA` / `A` in a current function only; the caller has
to see to that (scopeapp.meter does), the table cannot.
"""
import dataclasses
import enum
import math
import re
from dataclasses import dataclass
from types import MappingProxyType
from typing import FrozenSet, Optional, Tuple

from . import sensors
from .errors import BadArgument, NotAllowed, UnknownCommand

SET, QUERY = "set", "query"
ANY, PATCH, PATCH_OR_SAFE = "any", "patch", "patch-or-safe"     # which firmware serves a command


class Reply(enum.Enum):
    NONE = "none"        # nothing comes back
    LINE = "line"        # one text line ending in \n
    FRAMED = "framed"    # u32 little-endian length + that many bytes
    TEXT = "text"        # several lines: read up to the line `# end`, or (older builds, which do not
    #                      send it) until the scope goes quiet


# ---- argument validators: value from the caller -> the exact text to send, or BadArgument ----

_NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")


def _to_float(value):
    """A finite float from an int, a float or a plain decimal string. Nothing else."""
    if isinstance(value, bool):
        raise BadArgument(f"not a number: {value!r}")
    if isinstance(value, (int, float)):
        v = float(value)
    elif isinstance(value, str) and _NUMBER.fullmatch(value):
        v = float(value)
    else:
        raise BadArgument(f"not a number: {value!r}")
    if not math.isfinite(v):
        raise BadArgument(f"not a finite number: {value!r}")
    return v


class Keywords:
    """One word out of a fixed list. The match ignores case and returns the listed spelling, so
    `unlimited` goes out as `UNLIMITED`. With exact=True the spelling must match as well.
    unit: what the scope appends to a number in its reply (`30min`, `50%`); such a reply is taken too."""

    def __init__(self, *words, exact=False, unit=None):
        self.choices = tuple(words)
        self.exact = exact
        self.unit = unit
        self._by_upper = {w.upper(): w for w in words}

    def __call__(self, value):
        if isinstance(value, int) and not isinstance(value, bool):
            value = str(value)
        if isinstance(value, str):
            if self.exact:
                if value in self.choices:
                    return value
            elif value.upper() in self._by_upper:
                return self._by_upper[value.upper()]
            elif self.unit and value.endswith(self.unit):
                number = value[:-len(self.unit)]
                if number.isdigit() and number in self.choices:
                    return number
        raise BadArgument(f"{value!r} is not one of {', '.join(self.choices)}")

    def samples(self):
        return list(self.choices)


class Number:
    """A number inside [lo, hi], sent with a fixed printf format."""

    def __init__(self, lo, hi, fmt):
        self.lo, self.hi, self.fmt = lo, hi, fmt
        self.choices = None

    def __call__(self, value):
        v = _to_float(value)
        if not self.lo <= v <= self.hi:
            raise BadArgument(f"{v:g} is outside {self.lo:g} .. {self.hi:g}")
        return self.fmt % v

    def samples(self):
        return [self.lo, self.hi] + ([0] if self.lo < 0 < self.hi else [])


class Volts:
    """Volts inside [lo, hi], from a number or from text as the scope prints it: `200mV`, `1.00 V`,
    `0.00pV`, `1.00kV`, or the read-back `2e-01`. The prefixes are the scope's own p n u m k M G.

    Sent as plain volts (`0.2V`): :CHx:SCALe and the trigger level scale by the first of the letters
    p n u m k M G they find anywhere in the argument, and plain volts leave nothing to find."""

    _TEXT = re.compile(r"(" + _NUMBER.pattern + r") ?([pnumkMG])?V?")
    _SI = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "k": 1e3, "M": 1e6, "G": 1e9, None: 1.0}

    def __init__(self, lo, hi):
        self.lo, self.hi = lo, hi
        self.choices = None

    def __call__(self, value):
        if isinstance(value, str):
            m = self._TEXT.fullmatch(value)
            if not m:
                raise BadArgument(f"not a voltage: {value!r}")
            v = float(m.group(1)) * self._SI[m.group(2)]
        else:
            v = _to_float(value)
        if not (math.isfinite(v) and self.lo <= v <= self.hi):
            raise BadArgument(f"{v:g} V is outside {self.lo:g} .. {self.hi:g} V")
        text = f"{v:.6f}".rstrip("0").rstrip(".")
        return ("0" if text in ("-0", "") else text) + "V"

    def samples(self):
        return [self.lo, self.hi] + ([0] if self.lo < 0 < self.hi else [])


TIMEBASES = tuple(f"{n}.0{u}" if n < 10 else f"{n}{u}"
                  for u in ("ns", "us", "ms", "s") for n in (1, 2, 5, 10, 20, 50, 100, 200, 500)) + ("1000s",)
_TB_SECONDS = {tb: float(re.match(r"[\d.]+", tb).group()) * {"ns": 1e-9, "us": 1e-6, "ms": 1e-3, "s": 1.0}[
    re.search(r"[a-z]+", tb).group()] for tb in TIMEBASES}


class Timebase:
    """One of the 37 timebases of the 200 MHz boards (scpi.md 3.2), sent in lower case with the `.0`
    below 10. A model with fewer (models.Model.timebases) is refused the others by the link.

    Takes the list text in any case, with or without the decimal (`2MS` -> `2.0ms`), seconds as a
    number (0.002), or the scope's own read-back (`2e-03`). A bare `20` as text is refused: the
    firmware would read it as 20 ns."""

    _TEXT = re.compile(r"(\d+)(?:\.0)?(ns|us|ms|s)")
    _READBACK = re.compile(r"\d(?:\.\d+)?[eE][+-]?\d+")
    choices = TIMEBASES

    def __call__(self, value):
        if isinstance(value, str):
            m = self._TEXT.fullmatch(value.lower())
            if m:
                n = int(m.group(1))
                text = f"{n}.0{m.group(2)}" if n < 10 else f"{n}{m.group(2)}"
                if text in _TB_SECONDS:
                    return text
                raise BadArgument(f"{value!r} is not a timebase of this model")
            if not self._READBACK.fullmatch(value):
                raise BadArgument(f"not a timebase: {value!r}")
        seconds = _to_float(value)
        for text, s in _TB_SECONDS.items():
            if abs(seconds - s) <= s * 1e-6:
                return text
        raise BadArgument(f"{value!r} is not a timebase of this model")

    def samples(self):
        return list(TIMEBASES)


class Load:
    """:FUNCtion:LOAD: `INF` (High-Z) or 1..10000 ohm. `DEF` is left out (the setter exits half-way)."""
    choices = None

    def __call__(self, value):
        if isinstance(value, str) and value.upper() == "INF":
            return "INF"
        if isinstance(value, str) and re.fullmatch(r"[1-9]\d{0,4}", value):
            value = int(value)
        if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 10000:
            return str(value)
        raise BadArgument(f"{value!r} is not INF or 1 .. 10000")

    def samples(self):
        return ["INF", 1, 50, 10000]


class DecodeArg:
    """The argument of the patch's :DECode. The firmware acts on the first letter of most words (any
    `G...` drives the generator, on older builds any `U...` arms a firmware update), on the first
    three of UPDATE, REBOOT, COLour, KEY and THEme. So only the words of its command list pass
    (fw/decode_ui.c), spelled exactly as there: one space between two words, no case folding, nothing
    extra, one spelling per value.

    THEme <0..15>            choose a theme: 0 Stock, 1 Matrix, 2 Synthwave, 3 Vaporwave, 4 Game Boy, 5 Amber,
                             6 Ice, 7 High contrast, 8..15 the own slots 1..8. 5..15 from build 29184522 on; an
                             older build knows 0..4 and leaves the others alone
    THEme P <s> <e> <hh..>   own slot s = 1..8: 1 to 3 colours from palette entry e = 3..15 on, each RGB565 as four
                             hex digits (upper case here), no blank between them, all inside e..15. In the scope's
                             RAM; if slot s is the chosen theme, on its screen at once. The firmware takes up to 4,
                             but 4 do not fit the 35 characters behind `:DECode ` (`:DECode THEme P 8 13 ` is 21)
    THEme N <s> <name>       the slot's name: 1 to 15 characters, letters, digits, `. + -` and one blank between two
                             words: what the gate lets through. The firmware keeps 15 and makes '?' of what is not
                             printable; the app refuses such names instead of sending them
    THEme SAVE <s>           writes slot s to 1:/THEMEs.TXT on the scope's drive (from its main loop, a pass later)
    THEme DEL <s>            empties slot s at once and writes an empty file: a caution word
    The four slot words come with build 29184522; an older build leaves them alone (one from before
    THEme at all reads every `T...` as TEST). The firmware reads only the first letter of the second
    word (PUT = P, NAME = N); the table has the one-letter spelling, which leaves room for a name of
    15 characters (`:DECode THEme N 8 ` is 18).
    COLour <3..16> <hhhh>    one palette entry, RGB565 as exactly four hex digits (upper case here)
    KEY <n>                  one press and release of a key: 1-4 soft keys, 5 Mode, 6 CH, 7 Hori, 8 Back,
                             10 Save, 11 up, 12 down, 13 left, 14 right, 15 Measure, 16 Auto, 17 Trigger,
                             18 Run/Stop. Not 9, System: its menu holds the factory reset.
    SENsor <word> [<value>]  one setting of the multimeter's sensors and limit alarm (builds from 29202363 on; an
                             older build from 29186088 knows some, one from before reads it as STOP): the words of
                             scopelink.sensors, spelled as there; SCOPE ON|OFF (Show on screen) from 29255684 on"""

    SINGLE = ("RUN", "HUNT", "STOP", "CH1", "CH2", "DIFF", "LEARN", "UPDATE", "REBOOT")   # (TEST went with build 29194953)
    SECOND = {
        "LOG": ("ON", "OFF", "CLEAR"),         # CLEAR empties the packet log (builds from 28915367 on; before: OFF)
        "FILTER": ("Any", "RDM", "Resp", "NACK", "Error", "PID", "UID", "DMX", "Disc"),
        "PROTO": ("DMX", "UART", "LIN", "I2C", "SPI", "CAN", "WS2812", "IR", "Modbus", "Meas", "Math", "FFT", "Mask",
                  "Pulse"),                     # Pulse: builds from 28921840 on, Modbus from 29355032 on (an older
        #                                         one stays in its mode: none of its modes starts with those letters)
        "OPT": ("0", "1", "2", "3"),
        "GEN": ("DMX", "RDM", "INV", "OFF"),
        "BAUD": ("AUTO", "9600", "19200", "38400", "57600", "115200", "125000", "250000", "500000", "1000000"),
        "FORMAT": tuple(f + i for i in ("", "I") for f in ("8N1", "8N2", "8E1", "8O1", "7E1", "7O1")),
        "THEme": tuple(str(n) for n in range(16)),                 # the slot words: _theme_word
        "KEY": tuple(str(k) for k in range(1, 19) if k != 9),      # exactly what remote_key() accepts
        "X": ("0", "1"),               # Screen memory: 0 Full, 1 Strips (builds from 28892151 on). The firmware's other
        #                                numbers are bench runs (timing, experiments) and are not for an app
    }
    UPDATE_DELAY = (10, 240)       # seconds; a bare UPDATE means the firmware's default of 45
    COLOUR_INDEX = (3, 16)         # 3..15 the framebuffer colours, 16 the last palette register (0xCD)
    _COLOUR = re.compile(r"(?:[3-9]|1[0-6]) [0-9A-F]{4}")
    _SYSTEM_KEY = re.compile(r"0*9")       # the firmware reads up to three digits: 9, 09, 009
    OWN_SLOTS = 8                  # THEme P / N / SAVE / DEL <1..8>
    PUT_MAX = 3                    # colours in one THEme P (the firmware takes 4; 35 characters leave room for 3)
    NAME_MAX = 15                  # characters of a theme's name the scope keeps
    NAME_CHARS = "letters, digits, . + - and one blank between two words"
    _PUT = re.compile(r"P ([1-8]) ([3-9]|1[0-5]) ((?:[0-9A-F]{4}){1,3})")
    _NAME = re.compile(r"N [1-8] ([A-Za-z0-9.+-]+(?: [A-Za-z0-9.+-]+)*)")
    _SLOT = re.compile(r"(?:SAVE|DEL) [1-8]")
    choices = None

    @classmethod
    def _theme_word(cls, second):
        """THEme P / N / SAVE / DEL with what follows them (second: the text behind `THEme `)."""
        if cls._SLOT.fullmatch(second):
            return True
        put = cls._PUT.fullmatch(second)
        if put:                                                    # all of them inside e..15
            return int(put.group(2)) + len(put.group(3)) // 4 - 1 <= 15
        name = cls._NAME.fullmatch(second)
        return bool(name) and len(name.group(1)) <= cls.NAME_MAX

    def __call__(self, value):
        if isinstance(value, str):
            if value in self.SINGLE:
                return value
            first, sep, second = value.partition(" ")
            if sep and second in self.SECOND.get(first, ()):
                return value
            if first == "UPDATE" and re.fullmatch(r"[1-9]\d{1,2}", second) and \
                    self.UPDATE_DELAY[0] <= int(second) <= self.UPDATE_DELAY[1]:
                return value
            if first == "COLour" and self._COLOUR.fullmatch(second):
                return value
            if first == "THEme" and self._theme_word(second):
                return value
            if first == "SENsor" and sensors.command_ok(second):
                return value
            if first == "KEY" and self._SYSTEM_KEY.fullmatch(second):
                raise BadArgument("KEY 9 is the System key: its menu holds the factory reset (Default setting) and a "
                                  "long press of it arms a firmware update. The firmware refuses it; so does this table")
        raise BadArgument(f"{value!r} is not a documented :DECode word")

    def samples(self):
        lo, hi = self.COLOUR_INDEX
        return (list(self.SINGLE) + [f"{a} {b}" for a, seconds in self.SECOND.items() for b in seconds]
                + ["UPDATE 10", "UPDATE 45", "UPDATE 240"]
                + [f"COLour {n} {v}" for n in range(lo, hi + 1) for v in ("0000", "FFFF")] + ["COLour 5 F800"]
                + ["THEme P 1 3 0000", "THEme P 8 3 FFFF0000F800", "THEme P 4 13 07E0001FFFFF", "THEme P 8 15 ABCD",
                   "THEme P 2 14 12345678", "THEme N 1 A", "THEme N 8 Night shift 2.0", "THEme N 5 a+b-c.d"]
                + [f"THEme {word} {s}" for word in ("SAVE", "DEL") for s in (1, self.OWN_SLOTS)]
                + ["SENsor TC", "SENsor LOOP", "SENsor CJ 30", "SENsor MVA 66.7", "SENsor M -1.25", "SENsor SU bar",
                   "SENsor SU -", "SENsor ALARM OUTSIDE", "SENsor HI 130", "SENsor REF V", "SENsor PT 1000", "SENsor MA100 20",
                   "SENsor SCOPE ON", "SENsor SCOPE OFF"])


# `:MEMory? F <start> <count>`: the flash read (fw/decode_ui.c flash_send, docs/SCPI.md)
FLASH_BUILD = 29354375          # the first build that answers it
FLASH_CAPS_BUILD = 29359584     # the first build whose `:DECode? C` names it (has=...,flash)
FLASH_SIZE = 0x80000            # the chip's internal flash: 512 KB at 0x08000000
FLASH_PIECE = 32768             # the most one read gives


class FlashRange:
    """The text behind `:MEMory? F`: `F <start> <count>`, both decimal with no leading zeros, count 1..FLASH_PIECE,
    every byte inside the FLASH_SIZE bytes of the flash. Takes (start, count) of two ints, or that text (the gate's
    check); gives the text. Anything else: BadArgument."""

    _TEXT = re.compile(r"F (0|[1-9][0-9]{0,5}) ([1-9][0-9]{0,4})")
    choices = None

    def __call__(self, value):
        if isinstance(value, str):
            m = self._TEXT.fullmatch(value)
            if not m:
                raise BadArgument(f"{value!r} is not `F <start> <count>`")
            start, count = int(m.group(1)), int(m.group(2))
        elif isinstance(value, tuple) and len(value) == 2 and all(type(v) is int for v in value):
            start, count = value
        else:
            raise BadArgument(f"not (start, count) of the flash: {value!r}")
        if not (0 <= start and 1 <= count <= FLASH_PIECE and start + count <= FLASH_SIZE):
            raise BadArgument(f"{count} bytes from {start} are not 1 to {FLASH_PIECE} bytes inside the {FLASH_SIZE} of "
                              "the flash")
        return f"F {start} {count}"


# ---- entries ----

@dataclass(frozen=True)
class Entry:
    path: str                                    # canonical path, scpi.md spelling
    can_set: bool = False
    can_query: bool = False
    query_args: Tuple[str, ...] = ()             # texts a query may carry behind one blank, each spelled exactly
    #                                              so (`:DECode? M`); the reply kind is the plain query's
    app_query: Optional[object] = None           # validator of the one query text with numbers (`:MEMory? F <start>
    #                                              <count>`, FlashRange): made by build_flash_read only, never by
    #                                              build_query, so a typed line or a bridge line cannot carry it
    arg: Optional[object] = None                 # validator of the set argument; None = the set takes none
    default: Optional[str] = None                # argument used when the caller gives none (the dummy `1`)
    reply: Reply = Reply.NONE                    # what the query returns
    lengths: Optional[Tuple[int, ...]] = None    # framed: the payload lengths that can occur
    max_len: Optional[int] = None                # framed: upper bound where the length varies
    timeout: float = 1.0                         # seconds for the complete reply
    caution: object = False                      # True: every set needs a confirmation; a set of first
    #                                              words / arguments: only those do
    needs: str = ANY                             # firmware that serves the setter
    needs_query: Optional[str] = None            # ... and the query, when it differs
    safe_words: FrozenSet[str] = frozenset()     # first words of the argument still served in safe mode
    final_words: FrozenSet[str] = frozenset()    # first words after which the scope restarts
    readback: bool = True                        # follow a set with the query and report what it returns
    settle: float = 0.0                          # seconds to leave the scope alone after a set (estimates)
    readback_wait: float = 0.0                   # seconds the read-back may keep asking while the scope is deaf
    #                                              (0: one question)
    stray_reply: bool = False                    # the set leaves a reply in the IN pipe that nobody asked for
    merge: str = "path"                          # queued sets collapse to the latest: per "path", per "word"
    #                                              (all words of the argument but the last: `PROTO`, `COLour 5`;
    #                                              a single word is never merged), or "never" (each one counts)
    never_merge: FrozenSet[str] = frozenset()    # merge "word": first words, or first two, that are events all the
    #                                              same (KEY; THEme SAVE, whose place among the colours counts)
    requires: Tuple[Tuple[str, str, str], ...] = ()   # preconditions the link enforces: (kinds, fact, wanted)
    #                                              with kinds "set" / "query" / "both"; facts in FACT_QUERY
    note: str = ""                               # a precondition the GUI should respect (not enforced here)


@dataclass(frozen=True)
class Command:
    """One command ready for the gate: made by build_set / build_query only."""
    entry: Entry
    kind: str                                    # SET or QUERY
    arg: Optional[str]                           # of a set; of a query the text behind `? `, None for a plain one
    data: bytes

    @property
    def _word(self):
        return (self.arg or "").partition(" ")[0]

    @property
    def caution(self):
        c = self.entry.caution
        if self.kind != SET or not c:
            return False
        return True if c is True else (self._word in c or self.arg in c)

    @property
    def final(self):
        return self.kind == SET and self._word in self.entry.final_words

    @property
    def needs(self):
        if self.kind == QUERY:
            return self.entry.needs_query or self.entry.needs
        if self.entry.needs == PATCH and self._word in self.entry.safe_words:
            return PATCH_OR_SAFE
        return self.entry.needs

    @property
    def requires(self):
        """(fact, wanted) pairs that must hold on the scope before this command goes out."""
        return tuple((fact, wanted) for kinds, fact, wanted in self.entry.requires if kinds in (self.kind, "both"))

    @property
    def merge_key(self):
        """Queued sets with the same key collapse to the latest one; None = never merged."""
        if self.kind != SET or self.entry.merge == "never":
            return None
        if self.entry.merge == "word":
            words = self.arg.split(" ")
            if len(words) < 2 or words[0] in self.entry.never_merge or " ".join(words[:2]) in self.entry.never_merge:
                return None
            return (self.entry.path, *words[:-1])
        return self.entry.path

    def __str__(self):
        return self.data.decode("ascii")


def framed_timeout(length):
    """Seconds allowed for a framed reply of `length` bytes: 1 s plus 0.25 ms per byte.
    Measured on the scope (2026-12-01): about 26 ms to the first byte, then 0.25 ms per 64-byte packet,
    so 600 bytes take about 30 ms and the 8004 bytes of :MEMory? about 60 ms. The timeout is ample."""
    return 1.0 + length / 4000.0


# Facts the link keeps about the scope to check preconditions, and the plain query that tells each one.
# Wanted values: "ON", "DMM", "STOP", or "not STOP".
FACT_QUERY = {"CH1": ":CH1:DISPlay", "CH2": ":CH2:DISPlay", "run": ":TRIGger:STATus", "mode": ":MODe"}


_OFF_ON = ("OFF", "ON")
_entries = []


def _both(path, arg, **kw):
    _entries.append(Entry(path, can_set=True, can_query=True, arg=arg, reply=kw.pop("reply", Reply.LINE), **kw))


def _query(path, reply=Reply.LINE, **kw):
    _entries.append(Entry(path, can_query=True, reply=reply, **kw))


def _set(path, arg, **kw):
    _entries.append(Entry(path, can_set=True, arg=arg, readback=False, **kw))


# identity and device (scpi.md 3.8)
_query("*IDN")
_set("*RST", None, caution=True, settle=1.0, note="resets every setting")
_query(":MODel")
_both(":MODe", Keywords("OSC", "DMM", "AG"), caution=True, settle=1.0,
      readback_wait=15.0)                        # (deaf 0.35 s; the first time back from AG 4.75 s and 4.9 s: measured 2026-12-07/08)
_set(":AUToseton", Keywords("1"), default="1", caution=True, settle=3.0,
     note="turns both channels on and searches V/div and timebase")
_both(":RUNNing", Keywords("RUN", "STOP"), note="RUN does not re-arm a finished single shot; set :TRIGger:SWEep SINGle")
_both(":SHUTdown:TIMe", Keywords("10", "30", "60", "UNLIMITED", unit="min"))
_both(":DISPlay:BRIGhtness", Keywords(*(str(n) for n in range(10, 101, 10)), unit="%"))
_both(":DISPlay:BACKlighttime", Keywords("30", "60", "120", "UNLIMITED", unit="s"))
_both(":DISPlay:MENutime", Keywords("5", "10", "20", "30", "60", unit="s"))

# channels (3.1)
for _ch in ("CH1", "CH2"):
    _both(f":{_ch}:DISPlay", Keywords(*_OFF_ON), note="refused in XY mode")
    _both(f":{_ch}:COUPling", Keywords("DC", "AC", "GND"))
    _both(f":{_ch}:BANDwidth", Keywords(*_OFF_ON))
    _both(f":{_ch}:PROBe", Keywords("1X", "10X", "100X", "1000X", "10000X"), note="voltage probes only")
    _both(f":{_ch}:PROBe:UNIT", Keywords("V"), note="only V can be set; the query may still read A")
    _both(f":{_ch}:SCALe", Volts(0.01, 1e5), settle=0.15, requires=(("set", _ch, "ON"),),
          note="tip V/div, rounded up to a 1-2-5 step; only on a channel that is ON")
    _both(f":{_ch}:OFFSet", Number(-20, 20, "%.2f"), note="divisions; the scope clamps")

# horizontal (3.2) and acquisition (3.3)
_both(":HORizontal:SCALe", Timebase(), settle=0.15, note="while stopped only zooms inside the record")
_both(":HORizontal:OFFSet", Number(-1000, 1000, "%.2f"), note="divisions; the scope clamps")
_both(":HORizontal:COUNter", Keywords(*_OFF_ON), note="the query returns OFF or the raw counter text")
_both(":HORizontal:REFResh", Keywords("HIGH", "LOW"))
_both(":HORizontal:XY", Keywords(*_OFF_ON), note="ON turns both channels on and runs")
_both(":ACQuire:MODe", Keywords("SAMPle", "PEAK"))
_both(":ACQuire:DEPMem", Keywords("4K", "8K"), requires=(("set", "run", "not STOP"),), note="only while running")

# screen data (3.4)
for _ch in ("CH1", "CH2"):
    _query(f":DATa:WAVe:SCReen:{_ch}", Reply.FRAMED, lengths=(300, 600), timeout=framed_timeout(600))
_query(":DATa:WAVe:SCReen:HEAD", Reply.FRAMED, max_len=650, timeout=framed_timeout(650))

# trigger (3.5)
_query(":TRIGger:STATus")
_both(":TRIGger:EDGe", Keywords("RISe", "FALL"))
_both(":TRIGger:EDGe:LEVel", Volts(-1e6, 1e6), note="tip volts; clamped to 4 divisions around the centre")
_both(":TRIGger:SOURce", Keywords("CH1", "CH2"))
_both(":TRIGger:COUPling", Keywords("DC", "AC"))
_both(":TRIGger:SWEep", Keywords("AUTo", "NORMal", "SINGle"), note="SINGle also arms")

# measurements (3.6)
_both(":MEASurement:DISPlay", Keywords(*_OFF_ON), note="refused in XY mode")
for _ch in ("CH1", "CH2"):
    for _item in ("FREQuency", "PERiod", "VAMP", "MIN", "MAX", "PKPK", "AVERage", "RMS", "RTime", "FTime",
                  "PWIDth", "NWIDth"):
        _query(f":MEASurement:{_ch}:{_item}")

# generator (3.7). Numbers go out in exponent form, which the firmware reads as plain base units.
# scpi.md gives no limits (the firmware reverts a refused value silently); these bounds are wide guards.
_both(":FUNCtion", Keywords("SINe", "SQUare", "RAMP", "PULSe", "AMPalt", "ATTalt", "STairD", "STairUD", "STairUp",
                            "BESSelJ", "BESSelY", "SINC"), caution=True, note="always switches the output ON")
_both(":FUNCtion:FREQuency", Number(1e-3, 5e7, "%.6e"), note="Hz")
_both(":FUNCtion:PERiod", Number(2e-8, 1e3, "%.6e"), note="s")
_both(":FUNCtion:AMPLitude", Number(0.0, 10.0, "%.6e"), note="V")
_both(":FUNCtion:OFFSet", Number(-5.0, 5.0, "%.6e"), note="V")
_both(":FUNCtion:HIGHt", Number(-5.0, 5.0, "%.6e"), note="V")
_both(":FUNCtion:LOW", Number(-5.0, 5.0, "%.6e"), note="V")
_both(":FUNCtion:SYMMetry", Number(0.0, 100.0, "%.1f"), note="percent")
_both(":FUNCtion:DTYCycle", Number(0.0, 100.0, "%.1f"),
      note="percent. Until it is set the query reads `500.000` (the factory default as stored, outside 0..100): "
           "not a value to send back")
_both(":FUNCtion:WIDTh", Number(0.0, 1e3, "%.6e"), note="s")
_query(":FUNCtion:RISing")
_both(":FUNCtion:FALing", Number(0.0, 1e3, "%.6e"), note="s")
_both(":FUNCtion:LOAD", Load(), note="ohm, or INF")
_both(":FUNCtion:BUZZer", Keywords(*_OFF_ON), note="key click")
_both(":CHANnel", Keywords(*_OFF_ON), caution=frozenset({"ON"}), note="generator output")

# multimeter (3.9)
_DMM = dict(requires=(("both", "mode", "DMM"),), note="only in :MODe DMM")
_query(":DMM:MEAS", **_DMM)
_both(":DMM:CONFigure", Keywords("RESistance", "DIODe", "CONTinuity", "CAPacitance"), settle=1.0, **_DMM)
_both(":DMM:CONFigure:VOLTage", Keywords("DC", "AC"), settle=1.0, **_DMM)
_both(":DMM:CONFigure:CURRent", Keywords("DC", "AC"), settle=1.0, **_DMM)
_both(":DMM:REL", Keywords("ON", "OFF"), settle=0.5, **_DMM)
_both(":DMM:HOLD", Keywords(*_OFF_ON), **_DMM)
_both(":DMM:AUTo", Keywords("ON"), settle=1.0, **_DMM)
_both(":DMM:RANGe", Keywords("ON", "MV", "V", "MA", "A", exact=True), settle=1.0, requires=_DMM["requires"],
      note="only in :MODe DMM. ON: the next manual range (the Measure key). MV / V only in a voltage function, "
           "MA / A only in a current function: V in a current function switches A to mA (a firmware slip). "
           "The query returns the range text")

# remote keypad (3.10): 1-4 soft keys, 5 mode, 6 Channel, 7 Acquire, 8 back, 9 System, 10 Save, 15 Measure,
# 16 Auto, 17 Trigger, 18 Run/Stop. No arrows (11-14): they act once and then as a held key.
_set(":PRACTISE:KEYSET", Keywords(*(str(k) for k in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 15, 16, 17, 18))),
     caution=frozenset({"5", "9", "16"}), settle=0.7, stray_reply=True, merge="never",
     note="9 opens the System menu (Default setting, Auto Calibration)")

# the patch (fw/decode_ui.c)
# The list menus `:DECode? R <list>` reads (rows_report LIST_NAME, builds from 29350435 on): the scope matches the first
# three letters (CH: two); the table sends each one by its whole name.
ROW_LISTS = ("TRIGGER", "CH", "HORIZONTAL", "MEASURE", "ITEMS", "MULTIMETER", "SAVE", "REFERENCES", "SYSTEM", "ABOUT",
             "DECODE", "METER")
# THEme P / N / SAVE / DEL are never merged while queued: a P of three colours and a later one of one colour from
# the same entry are different settings, and a SAVE must stay behind the colours it is to write.
_both(":DECode", DecodeArg(), reply=Reply.TEXT, needs=PATCH, needs_query=PATCH_OR_SAFE,
      query_args=("M", "L", "T", "S", "C", "R") + tuple("R " + name for name in ROW_LISTS),
      caution=frozenset({"UPDATE", "REBOOT", "GEN", "KEY 5", "KEY 16"} | {f"THEme DEL {s}" for s in range(1, 9)}),
      safe_words=frozenset({"UPDATE", "REBOOT"}), final_words=frozenset({"UPDATE", "REBOOT"}), merge="word",
      never_merge=frozenset({"KEY", "THEme P", "THEme N", "THEme SAVE", "THEme DEL"}),
      note="the report ends with the line `# end`; on builds before it, 0.3 s of silence ends it. KEY 5 (Mode) and "
           "KEY 16 (Auto) change what the scope is doing; KEY 9 (System) cannot be sent. The query with the text M "
           "(`:DECode? M`, builds from 28899978 on) answers with the multimeter in one line and `# end`: "
           "parsers.parse_dmm_line; with the text L (builds from 28915367 on) with the scope's packet log: "
           "parsers.parse_packet_log; with the text T (builds from 29184522 on) with the chosen theme and the own "
           "theme slots: parsers.parse_theme_list; with the text C (builds from 29350435 on) with what the build has: "
           "parsers.parse_caps; with R and a list's name (the same builds) with that list menu's rows as the scope "
           "shows them: parsers.parse_rows. An older build answers each of them with its report. THEme DEL "
           "deletes an own theme from the scope's drive")
_both(":MEMory", Keywords("CH1", "CH2", "DIFF", "BOTH", exact=True), reply=Reply.FRAMED,
      lengths=(0, 4000, 8000, 16000), timeout=framed_timeout(16000), needs=PATCH, readback=False, merge="never",
      requires=(("query", "run", "STOP"),), app_query=FlashRange(),
      note="samples only while stopped (the firmware answers length 0 otherwise). CH1 / CH2 / DIFF also set the "
           "decoder's source; after BOTH the query sends CH1, CH2 byte pairs (twice the depth) until one of them. "
           "`:MEMory? F <start> <count>` reads the flash instead, in any mode: build_flash_read")
_query(":SNAP", Reply.FRAMED, lengths=(153600,), timeout=10.0, needs=PATCH_OR_SAFE,
       note="5.5 s measured (2026-12-01); scrambled in DMM mode on builds before the fixed per-block wait")

TABLE = MappingProxyType({e.path: e for e in _entries})
assert len(TABLE) == len(_entries), "duplicate path in the command table"
del _entries


# ---- the only two ways to make a Command ----

def _entry(path):
    if not isinstance(path, str) or path not in TABLE:
        raise UnknownCommand(f"{path!r} is not in the command table")
    return TABLE[path]


def build_query(path, arg=None):
    """The query of a node. arg: the text behind `? ` for the one query that carries one
    (`build_query(":DECode", "M")` is `:DECode? M`); it must be spelled as the entry lists it."""
    e = _entry(path)
    if not e.can_query:
        raise NotAllowed(f"{path} has no query")
    if arg is None:
        return Command(e, QUERY, None, (path + "?").encode("ascii"))
    if not isinstance(arg, str) or arg not in e.query_args:
        allowed = f"only {', '.join(e.query_args)}" if e.query_args else "no text"
        raise BadArgument(f"{path}? takes {allowed} behind it, not {arg!r}")
    return Command(e, QUERY, arg, f"{path}? {arg}".encode("ascii"))


def build_flash_read(start, count=FLASH_PIECE):
    """`:MEMory? F <start> <count>`: `count` bytes of the scope's internal flash from byte `start` (builds from
    FLASH_BUILD on; only reads). The one way to make it: build_query does not take its text. Its reply is framed,
    the length `count` or 0 (refused: safe mode, a range the firmware does not take), and it needs no stopped
    capture: the entry the command carries is the :MEMory entry with those two things changed."""
    e = _entry(":MEMory")
    text = e.app_query((start, count))
    read = dataclasses.replace(e, lengths=(0, count), max_len=None, timeout=framed_timeout(count), requires=(),
                               note="the flash read: build_flash_read")
    return Command(read, QUERY, text, f":MEMory? {text}".encode("ascii"))


def build_set(path, value=None):
    e = _entry(path)
    if not e.can_set:
        raise NotAllowed(f"{path} cannot be set")
    if e.arg is None:                              # *RST: the one setter that takes no argument
        if value is not None:
            raise BadArgument(f"{path} takes no argument")
        return Command(e, SET, None, path.encode("ascii"))
    if value is None:
        value = e.default
    arg = e.arg(value)
    return Command(e, SET, arg, f"{path} {arg}".encode("ascii"))


def sample_arguments(entry):
    """Arguments that exercise a setter: every keyword, or both ends of a range (for tests and the simulator)."""
    return [None] if entry.arg is None else entry.arg.samples()


def query_arguments(entry):
    """Every form of an entry's query: None for the plain one, then each text it may carry; empty
    for a node without a query."""
    return [None, *entry.query_args] if entry.can_query else []
