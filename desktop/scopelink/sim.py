"""A simulated HDS2202S, or another model of the HDS200 / HDS300 family: the device side of the
USB link, for development and tests.

`SimScope(model=...)`: the internal name of a model in scopelink.models (`HDS2102S_LS`; the name on
the case, `HDS2102S`, is taken too and is then what :MODel? answers). The simulator answers *IDN?
with that model's name on the case and the stock version of its board line (`OWON,HDS2102S,SIM00001,
V4.7.1`; `idn=` puts any other text there) and keeps its limits: only its timebases are taken (any
other is refused with status 3, as an unknown word), autoset stops at its fastest. A model without
the generator has no :FUNCtion and :CHANnel nodes here (what the real firmware does with them there
is not known: a command that reaches them lands in `rejected`), refuses `:MODe AG`, plays no
`:DECode GEN` frame, and its Mode key goes round scope and multimeter only (also an assumption).
A model name that is not in scopelink.models still answers as given, with an HDS2202S's limits.

SimScope takes OUT packets with feed() and queues what the scope would send back. It follows
analysis/device/scpi.md: the splitter, queue, lexer and parser of section 1, the node tree with its
missing setters and queries, the argument parsers of section 2, and the replies of sections 3 and 5.
It is written from scpi.md on its own, not from the command table, so the two check each other.

Whatever would crash or damage the real scope is recorded in `crashes` (a NULL handler, `#`, a
calibration packet, a do-not-send command), and the simulator then stays silent like a scope that
has switched off. Tests assert that the list stays empty.

Three personalities: "patched" (fw/decode_ui.c: :DECode, :MEMory, :SNAP), "safe" (the patch in safe
mode) and "stock". build=None gives a patched firmware from before the `build=` field;
report_end=False one whose :DECode? report has neither the closing `# end` line nor theme= (builds
up to 28856937, which the saved report came from). The patch commands follow fw/decode_ui.c as it
is now: THEme, COLour, KEY, GEN INV, :MEMory BOTH. `keys` lists the keys pressed through :DECode
KEY, `palette` the entries written by :DECode COLour, `decode_status` is what a decode finds.

Formats follow the replies saved from the scope on 2026-12-01 (desktop/tests/data/real_2026-12-01):
set up the same way, the simulator's header is the real one byte for byte. The sample-rate texts are
the 44 strings of the firmware's own table.

Timing: instant by default (tests). SimScope(realistic=True) answers like the scope was measured:
`latency` 26 ms from a command to the first reply byte (the wait for the main-loop pass),
`packet_time` 0.25 ms per 64-byte packet, `snap_seconds` 5.5 s for a screenshot, back on the bus
`reboot_seconds` 3 s after :DECode REBOOT and `update_seconds` 7 s plus the delay after :DECode
UPDATE (with `next_build` as its build id, if set). `speed` divides all of these.

Simplified: one fixed test signal per channel (`signals`), a single shot completes two commands
after it was armed, a hunt ends after `hunt_seconds`, the screenshot is a colour-bar pattern.

The other two instruments (dmm_and_generator.md): the device mode (`:MODe OSC|DMM|AG`, and the Mode
key going round scope, multimeter, generator), the multimeter (`simmeter`: function, range, auto /
manual, REL, HOLD, overload; its input is `dmm_input(function, t)` in V, A, ohm or F, `math.inf` for
an open circuit, by default one steady value per function; a new reading every `dmm_frame` seconds)
and the generator (`simgen`: every parameter with the limits of this model and the reply forms the
real scope gave on 2026-12-01). In multimeter mode the keys Measure, Auto, Trigger and Run/Stop are
the meter's RANGE, AUTO, REL and HOLD. A build from DMM_LINE_BUILD on answers `:DECode? M` with the
multimeter in one line (fw/decode_ui.c meter_report, fw/meter.c meter_reply; the words are made in
`simmeter`): the reading as displayed, a real `OL`, auto / manual, `seq` and the meter screen's own
MIN / AVG / MAX; `# dmm off mode=<n>` outside multimeter mode. An older build gives its report for
it, as for any text behind `:DECode?`. With realistic timing a reply in multimeter mode starts
`dmm_latency` after its command (0.2 s: every query takes about 220 ms there on the real scope).

A circuit between the generator and the inputs, for a Bode plot: `circuit` = a callable(frequency
in Hz) -> complex gain. While it is set, CH1 is the generator's own output (its sine: amplitude,
offset and frequency as set, nothing while the output is OFF) and CH2 that signal through the
circuit - gain and phase at the generator's frequency, the offset through the gain at 0 Hz - in
place of records and test signals, with the usual count or two of noise. It plays every waveform as
a sine (a Bode plot uses nothing else).

Capture records in place of the test signals: `load_records([Record(ch1, ch2, ...), ...])`. Every
capture that completes (a single shot, :RUNNing STOP, the Run/Stop key) then holds the record
`plan(shot)` chooses - by default one after the other - and the running screen shows the record
`live_record()` chooses - by default a new one every `live_period` seconds. V/div, position,
coupling, timebase, horizontal position and depth act on what is served, so with the settings a
record was taken with :MEMory? returns it code for code. `triggers = False` is a line with nothing
on it: an armed single shot never fires. A subclass may override `plan` and `live_record`.

Colour themes (fw/decode_ui.c theme_command / theme_report, fw/theme.c): a build from THEME_BUILD on
has 8 built-in themes and 8 own slots, `:DECode THEme 0..15`, `THEme P|N|SAVE|DEL <s> ...` and the
query `:DECode? T`; an older one knows `THEme 0..4` only and leaves the rest alone. `theme_slots` is
the scope's RAM (slot 1 first: None, or {"c": 13 RGB565 values, "name": text}); `theme_files` is its
drive (slot number -> the text of 1:/THEMEn.TXT, "" for the empty file DEL leaves). The drive
survives a restart and the slots are read from it at the start (at once here; the firmware takes a
main-loop pass per file); SAVE writes a file at once (the firmware within a pass or so). A file is
read with Python's json, not with theme_parse's own scanner: the same files are themes.

For a firmware update: after :DECode UPDATE the scope is in `drive_mode` until it restarts, and
`on_restart(scope, updating)` - if set - runs when it comes back, before it answers anything: the
place for a test's bootloader to install a package (set `scope.build`). `restart()` brings a scope
that is off the bus back at once (switched off and on). `screen` replaces the colour bars of :SNAP?.

The flash read (fw/decode_ui.c flash_send): a build from FLASH_BUILD on answers `:MEMory? F <start> <count>` with
`count` bytes of `flash` from byte `start` - in any mode, running or not -, and with the length 0 for a range it does
not take (count 1..32768, all inside the 512 KB) and in safe mode; from FLASH_CAPS_BUILD on its `:DECode? C` names
it (`flash`). An older build answers the query as plain `:MEMory?`, as the firmware did then. `flash` is made up
(sim_flash): never bytes of a real scope; a test may put other bytes there.
"""
import cmath
import collections
import functools
import json
import math
import random
import re
import struct
import time
from dataclasses import dataclass
from typing import Optional, Tuple

from . import models, sensors, simgen, simmeter
from .errors import TransportError
from .parsers import CAPS_BUILD as _CAPS_BUILD
from .transport import Transport

_TOKEN_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz123")
_SI = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "k": 1e3, "M": 1e6, "G": 1e9}
_FLOAT = re.compile(r"\s*[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
STEPS = (0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1.0, 2.0, 5.0, 10.0)           # ADC V/div, index 4..13
PROBES = ("1X", "10X", "100X", "1000X", "10000X")
TIMEBASES = tuple(f"{n}.0{u}" if n < 10 else f"{n}{u}"
                  for u in ("ns", "us", "ms", "s") for n in (1, 2, 5, 10, 20, 50, 100, 200, 500)) + ("1000s",)
TB_SECONDS = tuple(n * m for m in (1e-9, 1e-6, 1e-3, 1.0) for n in (1, 2, 5, 10, 20, 50, 100, 200, 500)) + (1000.0,)
WAVES = simgen.WAVES
MEAS_ITEMS = ("FREQuency", "PERiod", "VAMP", "MIN", "MAX", "PKPK", "AVERage", "RMS", "RTime", "FTime", "PWIDth",
              "NWIDth")
MODES = ("DMX", "UART", "LIN", "I2C", "SPI", "CAN", "WS2812", "IR", "Meas", "Math", "FFT", "Mask")
FILTERS = ("Any", "RDM", "Resp", "NACK", "Error", "PID", "UID", "DMX", "Disc")
BAUDS = (0, 9600, 19200, 38400, 57600, 115200, 125000, 250000, 500000, 1000000)
DMM_READING = simmeter.INPUT             # what is on the multimeter's input unless `dmm_input` says otherwise
DMM_LINE_BUILD = 28899978                # the first build whose :DECode? answers the text M with the multimeter's line
STRIPS_BUILD = 28892151                  # the first build that can draw the screen in strips: st= in the report, `:DECode X n`
PLOG_BUILD = 28915367                    # the first build with the packet log: `:DECode? L`, `:DECode LOG CLEAR`
PULSE_BUILD = 28921840                   # the first build with the mode Pulse, the software pulse trigger
MODBUS_BUILD = 29355032                  # the first build with the mode Modbus (Modbus RTU), between IR and Meas
TEST_GONE_BUILD = 29194953               # the first build without `:DECode TEST` (the colour swatches, taken out 2026-12-04)
THEME_BUILD = 29184522                   # the first build with 8 built-in themes and 8 own slots: THEme 0..15,
#                                          THEme P / N / SAVE / DEL, `:DECode? T`
CAPS_BUILD = _CAPS_BUILD                 # the first build that answers `:DECode? C` (what it has) and `:DECode? R <list>`
# fw/decode_ui.c CAPS_HAS: what every build from CAPS_BUILD on says it has, in its order (SimScope.caps_has)
CAPS_HAS = ("strips", "lane", "plog", "themes", "sensors", "scope", "meter", "hv", "keypad", "guard", "glitch", "dmxtimes",
            "lowrate", "rows")
FFT_WINDOWS = ("Hann", "Rect", "Blackman")    # the FFT's options in the order of `:DECode OPT` (caps_report fft=)
FLASH_BUILD = 29354375                   # the first build that answers `:MEMory? F <start> <count>` (the flash read)
FLASH_CAPS_BUILD = 29359584              # the first build whose `:DECode? C` names it: `flash` behind CAPS_HAS
FLASH_SIZE = 0x80000                     # the chip's internal flash, 512 KB (fw FW_FLASH_SIZE)
FLASH_MARK = b"OpenHDS simulator: made up flash, no bytes of a real scope\n\0\0\0\0\0"    # 64 bytes
# the list menus `:DECode? R` reads (rows_report LIST_NAME), and words their rows show
ROW_LISTS = ("TRIGGER", "CH", "HORIZONTAL", "MEASURE", "ITEMS", "MULTIMETER", "SAVE", "REFERENCES", "SYSTEM", "ABOUT",
             "DECODE", "METER")
ANALYSIS_MODES = ("Meas", "Math", "FFT", "Mask", "Pulse")      # the modes whose Format row is their Option
THEME_NAMES = ("Stock", "Matrix", "Synthwave", "Vaporwave", "Game Boy", "Amber", "Ice", "High contrast")   # fw/theme.c
SENSOR_NAMES = dict(zip(sensors.KINDS, ("Off", "Thermocouple", "Clamp / shunt", "Scale", "RTD", "dB", "4-20 mA")))
ALARM_NAMES = dict(zip(sensors.ALARMS, ("Off", "Above", "Below", "Outside")))
THEME_OWN = 8
THEME_STOCK =(0x3A0C, 0x10A3, 0xFF20, 0x6E3E, 0x07E0, 0xCE9B, 0xF8E0, 0x4A69, 0x2187, 0x7431, 0xFBE4, 0x17DE,
               0xB9F7)                   # fw/theme.c PALETTE[0]: what an empty slot starts as
PLOG_RING = 128                          # entries the scope keeps (fw/packets.h)
PLOG_REPLY = 4000                        # characters of entry lines one reply holds (fw/decode_ui.c plog_report)
MODE_KEY = {"OSC": "DMM", "DMM": "AG", "AG": "OSC"}      # the Mode key goes round: scope, multimeter, generator
# sample-rate texts of the firmware (strings in extracted/mcu_app.bin): kilo is written K
RATE_TEXTS = ("1GSa/s 500MSa/s 250MSa/s 125MSa/s 100MSa/s 62.5MSa/s 50MSa/s 25MSa/s 12.5MSa/s 10MSa/s 5MSa/s 2.5MSa/s "
              "1.25MSa/s 1MSa/s 500KSa/s 250KSa/s 125KSa/s 100KSa/s 50KSa/s 25KSa/s 12.5KSa/s 10KSa/s 5KSa/s 2.5KSa/s "
              "1.25KSa/s 1KSa/s 500Sa/s 250Sa/s 125Sa/s 100Sa/s 50Sa/s 25Sa/s 12.5Sa/s 10Sa/s 5Sa/s 2.5Sa/s 1.25Sa/s "
              "1Sa/s 0.5Sa/s 0.25Sa/s 0.125Sa/s 0.1Sa/s 0.05Sa/s 0.025Sa/s").split()
RATE_VALUES = [float(re.match(r"[\d.]+", t).group()) * {"G": 1e9, "M": 1e6, "K": 1e3}.get(t[-5], 1.0) for t in RATE_TEXTS]
# a Modbus RTU request and its reply (the example of the Modbus specification), as a Modbus decode lists them
MODBUS_LINES = ("Modbus 1 Read Holding Registers CRC OK : 01 03 00 6B 00 03 74 17",
                "Modbus 1 Read Holding Registers CRC OK : 01 03 06 02 2B 00 00 00 64 05 7A")
PACKET_LINES = ("RDM GET 7FF2:00000045>7FF1:00000101 tn=C6 port/resp=1 sub=0 pid=AFFF(manufacturer) pd=12020824 cs=OK",
                "DMX 513 slots 0 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15")


@functools.lru_cache(maxsize=1)
def sim_flash():
    """The simulator's internal flash: 512 KB of a made-up pattern, never bytes of a real scope. FLASH_MARK, then every
    32-bit word its own address in the chip's memory map (0x08000000 + offset, little-endian), and the last 64 KB
    erased (0xFF) as unused flash reads. The same every time."""
    used = FLASH_SIZE - 0x10000
    words = struct.pack("<%dI" % (used // 4), *range(0x08000000, 0x08000000 + used, 4))
    return FLASH_MARK + words[len(FLASH_MARK):] + b"\xff" * (FLASH_SIZE - used)


def _forms(pattern):
    """(short form, long form) of a name pattern, upper case (scpi.md 1.4)."""
    m = re.search(r"[a-z]", pattern)
    return (pattern[:m.start()] if m else pattern).upper(), pattern.upper()


def _keyword(arg, words):
    """FUN_0801FE10: index of the first word whose short or long form equals the argument, else -1."""
    up = arg.upper()
    if len(up) < 20:
        for i, w in enumerate(words):
            if up in _forms(w):
                return i
    return -1


def _atof(text):
    m = _FLOAT.match(text)
    return float(m.group()) if m else 0.0


def _atoi(text):
    m = re.match(r"\s*[+-]?\d+", text)
    return int(m.group()) if m else 0


def _si_number(arg):
    """FUN_08042578: atof, scaled by the first of p n u m k M G found anywhere in the argument."""
    v = _atof(arg)
    for c in arg:
        if c in _SI:
            return v * _SI[c]
    return v


def _si3(v, unit):
    """Three digits with an SI prefix as the scope prints them: `800mV`, `1.20 V`, `20.0mV`, and
    `0.00pV` for zero (the smallest prefix of its table p n u m k M G; seen in the real header)."""
    a = abs(v)
    for mult, prefix in ((1e9, "G"), (1e6, "M"), (1e3, "k"), (1.0, " "), (1e-3, "m"), (1e-6, "u"), (1e-9, "n"),
                         (1e-12, "p")):
        if a >= mult * 0.9995 or prefix == "p":
            x = v / mult
            digits = 2 if abs(x) < 9.995 else 1 if abs(x) < 99.95 else 0
            return "%.*f%s%s" % (digits, x, prefix, unit)


def _divisions(counts):
    """A position in divisions as the scope's lists show it (fw/scope_lists.c sm_divisions): `-1.00 div`."""
    v = abs(counts) * 4                                           # hundredths of a division (25 counts each)
    return "%s%d.%02d div" % ("-" if counts < 0 else "", v // 100, v % 100)


def _seconds(value):
    """A time with three decimals and an SI prefix: `1.200ms`, `0.000s`."""
    a = abs(value)
    for mult, prefix in ((1.0, ""), (1e-3, "m"), (1e-6, "u"), (1e-9, "n")):
        if a >= mult or prefix == "n":
            return "%.3f%ss" % (value / mult, prefix) if a else "0.000s"


def _word2(arg):
    """The argument's second word (fw/decode_ui.c word2)."""
    return arg.partition(" ")[2].lstrip(" ")


def _word3(arg, letters):
    """fw/decode_ui.c word3: the first three characters are these letters, in either case."""
    return len(arg) >= 3 and all(ord(c) | 0x20 == ord(w) for c, w in zip(arg, letters))


def _arg_num(text, digits):
    """fw/decode_ui.c arg_num: (number, what follows it) for one to `digits` decimal digits at the
    start of the text, (-1, text) when there is none."""
    m = re.match(r"[0-9]{1,%d}" % digits, text)
    return (int(m.group()), text[m.end():]) if m else (-1, text)


def _printable(text, limit):
    """What the firmware keeps of a theme's name: `limit` characters, outside 0x20..0x7E a '?'."""
    return "".join(c if " " <= c <= "~" else "?" for c in text[:limit])


def theme_parse(text):
    """A theme file's text -> an own slot ({"c": 13 RGB565 values, "name": text}), or None when it is
    no theme (fw/theme.c theme_parse: "format" "hds2202s-theme", "version" 1, all 13 colours "3".."15"
    as "#RRGGBB"; other keys, blanks, a UTF-8 BOM and the order do not matter)."""
    try:
        data = json.loads(text.lstrip("﻿"))
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("format") != "hds2202s-theme" or type(data.get("version")) is not int \
            or data.get("version") != 1 or not isinstance(data.get("colours"), dict):
        return None
    values = []
    for n in range(3, 16):
        colour = data["colours"].get(str(n))
        if not (isinstance(colour, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", colour)):
            return None
        r, g, b = (int(colour[i:i + 2], 16) for i in (1, 3, 5))
        values.append((r >> 3) << 11 | (g >> 2) << 5 | (b >> 3))
    name = data.get("name")
    return {"c": values, "name": _printable(name if isinstance(name, str) else "", 15)}


def theme_json(slot):
    """An own slot as the firmware writes it to 1:/THEMEn.TXT (fw/theme.c theme_json): the theme
    editor's layout, each colour back from RGB565 with its top bits repeated."""
    name = slot["name"].replace("\\", "\\\\").replace('"', '\\"')
    lines = ["{", '  "format": "hds2202s-theme",', '  "version": 1,', f'  "name": "{name}",', '  "author": "",',
             '  "colours": {']
    for k, v in enumerate(slot["c"]):
        r, g, b = v >> 11, v >> 5 & 63, v & 31
        rgb = "#%02X%02X%02X" % (r << 3 | r >> 2, g << 2 | g >> 4, b << 3 | b >> 2)
        lines.append(f'    "{k + 3}": "{rgb}"' + ("," if k < 12 else ""))
    return "\n".join(lines + ["  }", "}"]) + "\n"


@dataclass(frozen=True)
class Record:
    """A capture for the simulator to play (SimScope.load_records): both channels as a scope
    recorded them, and the settings they were recorded with."""
    ch1: object                                   # signed 8-bit codes, one per sample (anything numpy takes)
    ch2: Optional[object] = None                  # None: nothing on channel 2 (a flat line at its zero)
    sample_rate: float = 1_000_000.0              # samples per second
    scale: Tuple[float, float] = (1.0, 1.0)       # volts per division at the probe tip, per channel
    zero: Tuple[int, int] = (0, 0)                # zero line of each channel, counts from the screen centre
    name: str = ""


def _record_codes(record):
    """The record's channels as int8 arrays (ch2 may be None); ValueError for what is no record."""
    import numpy as np
    out = []
    for codes in (record.ch1, record.ch2):
        if codes is None and out:
            out.append(None)
            continue
        a = np.asarray(codes)
        if a.dtype.kind not in "iu" or a.ndim != 1 or a.size == 0 or int(a.min()) < -128 or int(a.max()) > 127:
            raise ValueError("a record channel must be one row of signed 8-bit codes")
        out.append(a.astype(np.int8))
    if out[1] is not None and len(out[1]) != len(out[0]):
        raise ValueError(f"the channels of a record must be equally long, not {len(out[0])} and {len(out[1])}")
    if not (isinstance(record.sample_rate, (int, float)) and record.sample_rate > 0):
        raise ValueError(f"the sample rate of a record must be a positive number, not {record.sample_rate!r}")
    return tuple(out)


class _Node:
    def __init__(self, name, setter=None, query=None):
        self.name, self.setter, self.query, self.children = name, setter, query, []
        short, long = _forms(name)
        self.forms = (short, long[:13])                # node long forms are cut at 13 characters

    def add(self, name, setter=None, query=None):
        child = _Node(name, setter, query)
        self.children.append(child)
        return child

    def find(self, token):
        up = token.upper()
        for child in self.children:                    # the first match wins
            if up in child.forms:
                return child
        return None


class SimScope:
    def __init__(self, firmware="patched", build=28771234, model="HDS2202S_LS", idn=None,
                 seed=1, realistic=False, speed=1.0, report_end=True):
        if firmware not in ("patched", "safe", "stock"):
            raise ValueError(firmware)
        self.spec = models.lookup(model) or models.DEFAULT       # the model whose limits it keeps
        if idn is None:                                          # a made-up serial number
            idn = f"OWON,{self.spec.display},SIM00001,{self.spec.version}"
        self.firmware, self.build, self.model, self.idn = firmware, build, model, idn
        self.report_end = report_end and build is not None   # `# end` and theme= in the :DECode? report
        self.realistic, self.speed = realistic, speed
        self.latency = 0.026 if realistic else 0.0           # command -> first reply byte
        self.packet_time = 0.00025 if realistic else 0.0     # per 64-byte packet of a reply
        self.snap_seconds = 5.5 if realistic else 0.0        # the whole screenshot
        self.reboot_seconds = 3.0                            # off the bus after :DECode REBOOT (realistic only)
        self.update_seconds = 7.0                            # ... after :DECode UPDATE, on top of its delay
        self.next_build = None                               # build id after an update
        self.received = []           # every OUT packet, as written
        self.times = []              # time.perf_counter() of each
        self.crashes = []            # why the real scope would have crashed or been damaged
        self.statuses = []           # (command, status) for every non-zero status (scpi.md 1.6)
        self.rejected = []           # commands the lexer or parser refused: malformed or an unknown node
        self._gone = False           # off the bus: the transport raises
        self._back_at = None         # when it returns after a restart (realistic timing only)
        self._clock = self._per_packet = 0.0
        self.updates_armed = 0       # :DECode U... seen
        self.update_delay = None
        self.reboots = 0             # :DECode RE... seen
        self.gen_changes = 0         # :DECode G... seen
        self.keys = []               # keys pressed through :DECode KEY (the firmware refuses 9 and what is no key)
        self.palette = {}            # colour index -> RGB565 written by :DECode COLour; gone after a restart
        self.theme_files = {}        # own slot 1..8 -> the text of 1:/THEMEn.TXT on the drive ("" the empty file of
        #                              DEL); kept through a restart (builds from THEME_BUILD on)
        self.theme_slots = [None] * THEME_OWN   # the own slots in RAM, slot 1 first: None or {"c": [...], "name": ...}
        self.sensor = dict(sensors.DEFAULTS)    # the meter's sensor settings (builds from sensors.SENSOR_BUILD on)
        self._caps_has = None        # caps_has as a test set it; None: by the build
        self.flash = sim_flash()     # what `:MEMory? F` reads (builds from FLASH_BUILD on): made up; a test may change it
        self.sel_ch = 0              # the channel the scope's CH key selected (0 CH1, 1 CH2): `:DECode? R CH` reads its list
        self.items_ch = 0            # the measurements' source channel: `:DECode? R ITEMS` reads its items
        self.decode_status = "ok"    # what :DECode RUN finds in a capture: ok, no-levels, no-baud, no-packet
        self.hunt_seconds = 1.0
        self.dmm_input = None        # callable(function 1..8, seconds) -> V, A, ohm or F on the meter's input
        self.dmm_frame = 1 / 7.0 if realistic else 0.0       # seconds between two readings of the meter chip: about 7 a
        #                                                      second (the seq= of two replies of the real scope 2 s apart)
        self.dmm_latency = 0.2 if realistic else 0.0         # command -> first reply byte in multimeter mode: a query
        #                                                      takes about 220 ms there (measured 2026-12-01)
        self._query_text = ""        # what stood behind the `? ` of the query being served (FW_SCPI_ARG)
        self.plog = collections.deque(maxlen=PLOG_RING)      # the packet log: (number, seconds, result, text)
        self.plog_total = self.plog_bad = 0                  # logged since it was cleared, and the bad ones of them
        self._plog_t0 = time.perf_counter()
        self.meter = simmeter.SimMeter(self)
        self.packet_size = None      # set to 64 to hand a reply out one USB packet per read
        self.signals = [dict(kind="sine", freq=1000.0, vpp=2.0, dc=0.0),
                        dict(kind="square", freq=1000.0, vpp=3.0, dc=1.5)]
        self.circuit = None          # callable(frequency in Hz) -> complex gain from Gen Out to CH2 (CH1 on Gen Out);
        #                              None: the test signals or records play
        self.loaded = ()             # capture records to play instead of the signals (load_records)
        self._codes = ()             # their channels as arrays
        self.triggers = True         # with records: False = nothing on the line, a single shot never fires
        self.live_period = 0.4       # with records: seconds one record stays on the running screen
        self.shots = 0               # captures completed since the records were loaded
        self.on_restart = None       # callable(scope, updating), run when the scope comes back from a restart
        self.screen = None           # what :SNAP? sends: 153600 bytes (320 x 240 RGB565, low byte first), or
        #                              callable(scope) -> those bytes; None: colour bars
        self._restart_at = None      # when the restart after :DECode UPDATE happens (realistic timing only)
        self._in = collections.deque()
        self._silent = self._dead = self._muted = False
        # A switch of the device mode leaves the scope deaf for a while (measured 2026-12-07: 0.35 s mostly, 4.75 s the
        # first time back from generator mode). mode_busy: seconds after a :MODe set in which commands are dropped;
        # mode_busy_late: its last part, in which a command is taken but answered only when the busy time is over.
        self.mode_busy = self.mode_busy_late = 0.0
        self._busy_until = 0.0
        self._late_until = None
        self._drop = self._short = 0
        self._wrong = None
        self._seed, self._frame_no, self._t0 = seed, 0, time.perf_counter()
        self.dec = dict(proto="DMX", src=0, status="none", hunt=False, hunt_end=0.0, tries=0, logged=0, logging=False,
                        filter="Any", baud=0, fmt="8N1", opt=0, warn=0, packets=0, gen="OFF", theme=0, mem_both=False,
                        strips=False)
        self.strips_stuck = False    # True: `:DECode X 0` does not switch strips off (what an update must not trust)
        self._updating = False
        self._defaults()
        self._root = self._tree()

    # ---- test controls ----

    @property
    def caps_has(self):
        """The names `:DECode? C` says the build has (builds from CAPS_BUILD on): CAPS_HAS, and `flash` behind them
        from FLASH_CAPS_BUILD on. A test may set it, taking one out to play a later build without it."""
        if self._caps_has is not None:
            return self._caps_has
        return CAPS_HAS + (("flash",) if self.build is not None and self.build >= FLASH_CAPS_BUILD else ())

    @caps_has.setter
    def caps_has(self, names):
        self._caps_has = tuple(names)

    def go_silent(self):
        """Take every packet, answer nothing (a hung scope)."""
        self._silent = True

    @property
    def gone(self):
        """Off the bus. After a restart with realistic timing the scope comes back by itself."""
        if self._gone and self._back_at is not None and time.perf_counter() >= self._back_at:
            self.restart()
        return self._gone

    @property
    def drive_mode(self):
        """After :DECode UPDATE: on the bus as a drive, not as a scope, until it restarts (with
        realistic timing after the delay it was given; else when restart() is called)."""
        if not (self._gone and self._updating):
            return False
        return self._restart_at is None or time.perf_counter() < self._restart_at

    def restart(self):
        """Back on the bus, freshly started: what the end of a restart does, and what switching the
        scope off and on does. Runs `on_restart(scope, updating)`; updating: it was armed for an update."""
        updating, self._updating, self._restart_at = self._updating, False, None
        self._gone, self._back_at = False, None
        self._silent = self._dead = False
        self._t0 = time.perf_counter()                           # the uptime starts again
        self.meter.restart()                                     # ... and so does the count of the meter's readings
        self._plog_clear()                                       # the packet log is in RAM
        if self.firmware == "safe":
            self.firmware = "patched"                            # a restart ends safe mode
        if updating and self.next_build is not None:
            self.build = self.next_build
        if updating:
            self.dec["strips"] = False                           # an install resets the settings: Screen memory = Full
        self.dec.update(status="none", hunt=False, tries=0, logged=0, logging=False, packets=0, warn=0,
                        mem_both=False)                          # the theme is kept: it is in the settings file
        self.palette.clear()
        self.theme_load()                                        # the own slots: RAM, read again from the drive
        if self.on_restart is not None:
            self.on_restart(self, updating)

    def theme_load(self):
        """The own slots as the start leaves them: each read from its file on the drive, empty where
        there is no file or one that is no theme; a theme without a name is "Own n"."""
        for s in range(THEME_OWN):
            slot = theme_parse(self.theme_files.get(s + 1, ""))
            if slot is not None and not slot["name"]:
                slot["name"] = f"Own {s + 1}"
            self.theme_slots[s] = slot

    def disappear(self, back_after=None):
        """Leave the bus (switched off, cable pulled); back_after: seconds until it returns, if ever."""
        self._gone = True
        self._back_at = None if back_after is None else time.perf_counter() + back_after / self.speed
        self._in.clear()

    # ---- capture records ----

    def load_records(self, records):
        """Play these captures (a list of Record) instead of the test signals; an empty list goes back
        to the signals. Raises ValueError, and changes nothing, when one of them is no record."""
        records = tuple(records)
        codes = tuple(_record_codes(r) for r in records)
        self.loaded, self._codes, self.shots = records, codes, 0

    def plan(self, shot):
        """Index of the record that completed capture number `shot` (1, 2, ...) holds. Here: one
        after the other."""
        return (shot - 1) % len(self.loaded)

    def live_record(self):
        """Index of the record on the running screen right now. Here: a new one every `live_period`."""
        return int(time.perf_counter() / self.live_period) % len(self.loaded)

    def _record(self):
        """(Record, its channel arrays) to serve now, or None when the test signals are in use."""
        if not self.loaded:
            return None
        if self.s["stopped"] and self.capture and "record" in self.capture:
            k = self.capture["record"]
        else:
            k = self.live_record()
        k %= len(self.loaded)
        return self.loaded[k], self._codes[k]

    def drop_replies(self, n=1):
        """Swallow the replies to the next n queries."""
        self._drop = n

    def short_frames(self, n=1):
        """The next n framed replies stop half-way."""
        self._short = n

    def wrong_length(self, n):
        """The next framed reply announces and carries n bytes."""
        self._wrong = n

    def stray(self, data):
        """Put bytes nobody asked for into the IN pipe."""
        self._in.append((0.0, bytes(data)))

    def take(self):
        """Everything in the IN pipe, also what realistic timing has not delivered yet."""
        data = b"".join(chunk for _, chunk in self._in)
        self._in.clear()
        return data

    def pending_bytes(self):
        return sum(len(chunk) for _, chunk in self._in)

    def next_ready(self):
        """When the next reply bytes can be read (time.perf_counter()), or None if nothing is coming."""
        return self._in[0][0] if self._in else None

    def read_chunk(self, size):
        """What one USB read of `size` bytes returns right now (b"" when nothing has arrived)."""
        if not self._in or self._in[0][0] > time.perf_counter():
            return b""
        size = min(size, self.packet_size or size)
        ready, chunk = self._in.popleft()
        if len(chunk) > size:
            self._in.appendleft((ready, chunk[size:]))
            chunk = chunk[:size]
        return chunk

    # ---- state ----

    def _defaults(self):
        self.s = dict(mode="OSC", stopped=False, armed=0, xy="OFF", counter="OFF", refresh="HIGH", tb=18, hoffset=0,
                      acq="SAMPle", depth="4K", trig_src="CH1", trig_edge="RISe", trig_coup="DC", sweep="AUTo",
                      levels={}, meas="OFF", shutdown="30", bright="50", backlight="60", menutime="10",
                      ch=[dict(display="ON", coupling="DC", bw="OFF", probe="10X", unit="V", idx=7, offset=0),
                          dict(display="ON", coupling="DC", bw="OFF", probe="10X", unit="V", idx=7, offset=0)],
                      # duty: the factory default stores 5000 (dmm_and_generator.md 2.9) where a setter would
                      # store percent x 10, and the query prints stored / 10: the real scope said `500.000`
                      gen=simgen.defaults(), dmm=simmeter.defaults(), lang=0)
        self.capture = None

    def _tip(self, n):
        c = self.s["ch"][n]
        return STEPS[c["idx"] - 4] * 10 ** PROBES.index(c["probe"])

    def _depth(self):
        return 4000 if self.s["depth"] == "4K" else 8000

    def _rate(self):
        return min(1e9, self._depth() / (16 * TB_SECONDS[self.s["tb"]]))       # 4K at 200 us/div = 1.25 MSa/s

    def _roll(self):
        return self.s["tb"] >= 24 and self.s["sweep"] == "AUTo"

    def _signal(self, n):
        """What is on channel n: its test signal, or with a `circuit` the generator's sine (CH1) and
        that sine through the circuit (CH2): dict(kind, freq, vpp, dc, phase in radians)."""
        if self.circuit is None:
            return self.signals[n]
        g = self.s["gen"]
        if g["out"] != "ON":
            return dict(kind="dc", freq=g["freq"], vpp=0.0, dc=0.0)
        h = complex(self.circuit(g["freq"])) if n == 1 else 1.0 + 0j
        dc = g["offset"] * (complex(self.circuit(0.0)).real if n == 1 else 1.0)
        return dict(kind="sine", freq=g["freq"], vpp=g["amp"] * abs(h), dc=dc, phase=cmath.phase(h))

    def _wave(self, n, t):
        """Volts at the probe tip of channel n at time t, after the input coupling."""
        sig, c = self._signal(n), self.s["ch"][n]
        if c["coupling"] == "GND":
            return 0.0
        dc = 0.0 if c["coupling"] == "AC" else sig["dc"]
        phase = (t * sig["freq"]) % 1.0
        if sig["kind"] == "sine":
            return dc + sig["vpp"] / 2 * math.sin(2 * math.pi * phase + sig.get("phase", 0.0))
        if sig["kind"] == "square":
            return dc + (sig["vpp"] / 2 if phase < 0.5 else -sig["vpp"] / 2)
        return dc

    def _level_volts(self):
        """The trigger level, kept in volts per source and coupling: it stays put when the channel is
        moved (the real header read `0.00pV` with CH1 two divisions up)."""
        return self.s["levels"].get((self.s["trig_src"], self.s["trig_coup"]), 0.0)

    def _trigger_time(self):
        """Time at which the source crosses the level in the chosen direction, or None (no trigger)."""
        n = int(self.s["trig_src"][2]) - 1
        if self.loaded and self.circuit is None:                 # a record: its middle is the trigger
            return 0.0 if self.triggers and self.s["ch"][n]["display"] == "ON" else None
        sig, c = self._signal(n), self.s["ch"][n]
        if c["display"] == "OFF" or c["coupling"] == "GND" or sig["kind"] not in ("sine", "square") or not sig["vpp"]:
            return None
        x = (self._level_volts() - (0.0 if c["coupling"] == "AC" else sig["dc"])) / (sig["vpp"] / 2)
        if not -1.0 < x < 1.0:
            return None
        rising = self.s["trig_edge"] == "RISe"
        if sig["kind"] == "square":
            return (0.0 if rising else 0.5) / sig["freq"]
        phase = math.asin(x) / (2 * math.pi)
        return ((phase if rising else 0.5 - phase) - sig.get("phase", 0.0) / (2 * math.pi)) / sig["freq"]

    def _status_word(self):
        if self.s["stopped"]:
            return "STOP"
        if self.s["sweep"] == "SINGle":
            return "READy"
        if self._roll():
            return "SCAN"
        if self._trigger_time() is not None:
            return "TRIG"
        return "AUTo" if self.s["sweep"] == "AUTo" else "READy"

    def _stop(self):
        if not self.s["stopped"]:
            self._frame_no += 1
            self.capture = dict(seed=self._frame_no, tb=self.s["tb"])
            if self.loaded:
                self.shots += 1
                self.capture["record"] = self.plan(self.shots) % len(self.loaded)
            self.s["stopped"] = True
            self.s["armed"] = 0

    def _run(self):
        self.s["stopped"] = False

    def _tick(self):
        """Time passes between commands: an armed single shot fires, a hunt finds its packet, the
        multimeter chip has sent its frames."""
        self.meter.advance()
        if self.s["armed"] and not self.s["stopped"] and self._trigger_time() is not None:
            self.s["armed"] -= 1
            if not self.s["armed"]:
                self._stop()
        d = self.dec
        if d["hunt"] and time.perf_counter() >= d["hunt_end"]:
            d.update(hunt=False, status="ok", packets=len(PACKET_LINES), tries=d["tries"] + 1)
            self._plog_add()
            self._stop()

    # ---- sending ----

    def _out(self, data):
        """Queue reply bytes. With realistic timing each block becomes readable when its last packet is in."""
        if self._muted:
            return
        data = bytes(data)
        if self._late_until is not None:                        # (a command taken while busy: answered at its end)
            self._in.append((self._late_until, data))
            return
        if not self.realistic:
            self._in.append((0.0, data))
            return
        self._clock = max(self._clock, time.perf_counter())
        for i in range(0, len(data), 4096):
            block = data[i:i + 4096]
            self._clock += -(-len(block) // 64) * self._per_packet
            self._in.append((self._clock, block))

    def _frame(self, payload, split=False):
        n = len(payload)
        if self._wrong is not None:
            n, payload, self._wrong = self._wrong, bytes(self._wrong), None
        if self._short:
            self._short -= 1
            payload = payload[:len(payload) // 2]
        if split:                                   # the patch sends the length as a packet of its own
            self._out(struct.pack("<I", n))
            if payload:
                self._out(payload)
        else:
            self._out(struct.pack("<I", n) + payload)

    def _crash(self, why):
        self.crashes.append(why)
        self._dead = True
        self._in.clear()

    # ---- the USB OUT side (scpi.md 1.1 - 1.3) ----

    def feed(self, packet):
        packet = bytes(packet)
        self.received.append(packet)
        self.times.append(time.perf_counter())
        if self.gone or self._dead or self._silent:
            return
        now = time.perf_counter()
        if now < self._busy_until:                              # deaf after a mode switch
            if now < self._busy_until - self.mode_busy_late:
                return
            self._late_until = self._busy_until                 # taken, answered when the busy time is over
        try:
            self._feed(packet)
        finally:
            self._late_until = None

    def _feed(self, packet):
        if b"#" in packet:
            return self._crash(f"'#' enters binary download mode: {packet!r}")
        if packet.startswith((b"STARTCLC", b"CLCG", b"DMM")):
            return self._crash(f"factory calibration packet: {packet!r}")
        for piece in re.split(rb"[\r\n\0;]", packet):
            if self.gone or self._dead:
                break
            self._command(piece)

    def _status(self, cmd, status):
        if status:
            self.statuses.append((cmd, status))

    def _reject(self, cmd, status):
        """The lexer or parser threw the command away (status 1 or 2): it was malformed or unknown."""
        self.statuses.append((cmd, status))
        self.rejected.append(cmd)

    def _command(self, cmd):
        if not 3 <= len(cmd) <= 35 or cmd[0] < 0x20:
            return                                               # the queue drops it
        if any(not 0x20 <= b <= 0x7A for b in cmd):
            return self._reject(cmd, 1)
        self._tick()
        latency = self.dmm_latency if self.s["mode"] == "DMM" else self.latency
        self._clock = time.perf_counter() + latency / self.speed            # the reply starts after the main-loop pass
        self._per_packet = self.packet_time / self.speed
        text = cmd.decode("ascii")
        if text == "end":
            return self._out((self.model + "\n").encode())
        if text[0] == "*":
            star = text[1:4].upper()
            if star == "IDN":
                return self._reply(cmd, self.idn)
            if star == "ODN":
                return self._reply(cmd, self.idn.replace(self.spec.display, self.model, 1))
            if star == "RST":
                return self._defaults()
            return self._reject(cmd, 2)
        if text[0] != ":":
            return self._reject(cmd, 2)
        tokens, pos = [], 0
        while pos < len(text) and text[pos] == ":":
            start = pos = pos + 1
            while pos < len(text) and text[pos] in _TOKEN_CHARS:
                pos += 1
            tokens.append(text[start:pos][:13])
        rest = text[pos:]
        if len(tokens) > 6 or "" in tokens:
            return self._reject(cmd, 2)
        if rest.startswith("?"):
            arg = None
            self._query_text = rest[2:]                          # the lexer hands on what follows `?` and one more character
        elif rest.startswith(" ") and len(rest) > 1:
            arg = rest[1:]
        else:
            return self._reject(cmd, 2)                          # no argument, or a character no token takes
        if tokens[0].upper() in ("INT", "INTERNAL"):
            sub = tokens[1].upper() if len(tokens) > 1 else ""
            if sub == "SOFTWARERESET":
                return self._crash("software reset: the power latch drops and the scope switches off")
            if sub == "COLOR":
                return self._crash("FPGA palette register write")
            return self._reject(cmd, 1)
        if tokens[0].upper() == "AUT":
            return self._crash("AUT: autoset or self-calibration, by tree order (unverified); never send it")
        node = self._root
        for token in tokens:
            node = node.find(token)
            if node is None:
                return self._reject(cmd, 2)                      # unknown node: ignored
        if arg is None:
            if node.query is None:
                return self._crash(f"NULL handler: query on a node without one: {text}")
            if self._drop:
                self._drop -= 1
                self._muted = True
            try:
                reply = node.query()
                if reply is not None:
                    self._out((reply + "\n").encode("utf-8"))     # ASCII but for the ohm sign of a meter range
            finally:
                self._muted = False
        else:
            if node.setter is None:
                return self._crash(f"NULL handler: set on a node without setter: {text}")
            self._status(cmd, node.setter(arg) or 0)

    def _reply(self, cmd, text):
        if self._drop:
            self._drop -= 1
        else:
            self._out((text + "\n").encode("ascii"))

    # ---- the node tree (scpi.md section 3) ----

    def _tree(self):
        root = _Node("")
        s = lambda: self.s                                       # noqa: E731  (state is replaced by *RST)

        def kw(parent, name, words, key, where=s, bad=3, guard=None, after=None, show=None):
            """A keyword setting: setter matches the word list, query prints the stored word."""
            def setter(arg):
                i = _keyword(arg, words)
                if i < 0:
                    return bad
                if guard and guard(words[i]):
                    return 4
                where()[key] = words[i]
                if after:
                    after(words[i])
                return 0
            return parent.add(name, setter, lambda: (show or str)(where()[key]))

        def danger(why):
            return lambda arg: self._crash(why)

        # channels
        for n in (0, 1):
            ch = (lambda n: lambda: self.s["ch"][n])(n)
            c = root.add(f"CH{n + 1}")
            kw(c, "DISPlay", ("OFF", "ON"), "display", ch, guard=lambda w: self.s["xy"] == "ON")
            kw(c, "COUPling", ("DC", "AC", "GND"), "coupling", ch)
            kw(c, "BANDwidth", ("OFF", "ON"), "bw", ch)
            p = kw(c, "PROBe", PROBES, "probe", ch)
            p.add("UNIT", (lambda ch: lambda arg: ch().update(unit="V" if arg[:1] == "V" else "A"))(ch),
                  (lambda ch: lambda: ch()["unit"])(ch))
            c.add("SCALe", (lambda n: lambda arg: self._set_scale(n, arg))(n),
                  (lambda n: lambda: "%.0e" % self._tip(n))(n))
            c.add("OFFSet", (lambda n: lambda arg: self._set_offset(n, arg))(n),
                  (lambda ch: lambda: "%.2f" % (ch()["offset"] / 25))(ch))
        # horizontal, acquisition
        h = root.add("HORizontal")
        h.add("SCALe", self._set_timebase, lambda: "%.0e" % TB_SECONDS[self.s["tb"]])
        h.add("OFFSet", self._set_hoffset, lambda: "%.2f" % (self.s["hoffset"] / 25))
        kw(h, "COUNter", ("OFF", "ON"), "counter",
           show=lambda w: "OFF" if w == "OFF" else "%.3fkHz" % (self.signals[int(self.s["trig_src"][2]) - 1]["freq"] / 1e3))
        h.add("REFResh", lambda arg: self.s.update(refresh="HIGH") if arg[:1] in "Hh" else
              self.s.update(refresh="LOW") if arg[:1] in "Ll" else 4, lambda: self.s["refresh"])
        kw(h, "XY", ("OFF", "ON"), "xy", bad=4, after=self._xy)
        a = root.add("ACQuire")
        kw(a, "MODe", ("SAMPle", "PEAK"), "acq")
        kw(a, "DEPMem", ("4K", "8K"), "depth", guard=lambda w: self.s["stopped"])
        # screen data
        scr = root.add("DATa").add("WAVe").add("SCReen", None, lambda: self._frame(self._screen(0)))
        scr.add("CH1", None, lambda: self._frame(self._screen(0)))
        scr.add("CH2", None, lambda: self._frame(self._screen(1)))
        scr.add("HEAD", None, lambda: self._frame(self._head().encode("ascii")))
        # trigger
        t = root.add("TRIGger")
        t.add("STATus", None, self._status_word)

        def edge_nodes(parent):
            e = kw(parent, "EDGe", ("RISe", "FALL"), "trig_edge")
            e.add("LEVel", self._set_level, lambda: _si3(self._level_volts(), "V"))
            kw(e, "SOURce", ("CH1", "CH2"), "trig_src")
        edge_nodes(t)
        kw(t, "SOURce", ("CH1", "CH2"), "trig_src")
        kw(t, "COUPling", ("DC", "AC"), "trig_coup")
        kw(t, "SWEep", ("AUTo", "NORMal", "SINGle"), "sweep", after=self._sweep)
        edge_nodes(t.add("SINGle"))
        # measurements
        m = root.add("MEASurement")
        kw(m, "DISPlay", ("OFF", "ON"), "meas", guard=lambda w: self.s["xy"] == "ON")
        for n in (0, 1):
            mc = m.add(f"CH{n + 1}")
            for item in MEAS_ITEMS:
                mc.add(item, None, (lambda n, item: lambda: self._measure(n, item))(n, item))
        # generator (a model without one: no such nodes here)
        g = lambda: self.s["gen"]                                # noqa: E731
        if self.spec.generator:
            f = root.add("FUNCtion", self._set_wave, lambda: g()["wave"])
            for name, key, kind, fmt in simgen.NODES:
                f.add(name, (lambda key, kind: lambda arg: self._set_gen(key, kind, arg))(key, kind),
                      (lambda key, fmt: lambda: fmt % g()[key])(key, fmt))
            f.add("LOAD", self._set_load, lambda: simgen.load_text(g()))
            kw(f, "BUZZer", ("OFF", "ON"), "buzzer", g)
            kw(root, "CHANnel", ("OFF", "ON"), "out", g)
        # device (the meter's REL stays on: only the Mode key ends it)
        kw(root, "MODe", ("OSC", "DMM", "AG"), "mode", guard=lambda w: w == "AG" and not self.spec.generator,
           after=lambda w: setattr(self, "_busy_until", time.perf_counter() + self.mode_busy))
        root.add("MODel", None, lambda: self.model)
        root.add("AUToseton", lambda arg: self._autoset(), None)
        root.add("AUTocalibration", danger("self-calibration overwrites the calibration tables"), None)
        root.add("RUNNing", self._set_running, lambda: "STOP" if self.s["stopped"] else "RUN")
        root.add("SHUTdown").add("TIMe", lambda arg: self._set_time("shutdown", arg, (10, 30, 60), True),
                                 lambda: "Unlimited" if self.s["shutdown"] == "U" else self.s["shutdown"] + "min")
        d = root.add("DISPlay")
        d.add("BRIGhtness", lambda arg: self._set_time("bright", arg, range(10, 101, 10), False),
              lambda: self.s["bright"] + "%")
        d.add("BACKlighttime", lambda arg: self._set_time("backlight", arg, (30, 60, 120), True),
              lambda: "Unlimited" if self.s["backlight"] == "U" else self.s["backlight"] + "s")
        d.add("MENutime", lambda arg: self._set_time("menutime", arg, (5, 10, 20, 30, 60), False),
              lambda: self.s["menutime"] + "s")
        # multimeter (simmeter)
        m = self.meter
        key = lambda method: lambda arg: method(arg, _keyword)   # noqa: E731
        dmm = root.add("DMM", key(m.conf), m.conf_query)
        conf = dmm.add("CONFigure", key(m.conf), m.conf_query)
        for name, (setter, query) in (("VOLTage", m.acdc(2, 1, "vsel", 1)), ("CURRent", m.acdc(7, 6, "asel", 2))):
            conf.add(name, key(setter), query)
        dmm.add("REL", key(m.rel_set), m.rel_query)
        dmm.add("RANGe", key(m.range_set), m.range_text)
        dmm.add("AUTo", key(m.auto_set), m.range_text)
        dmm.add("MEAS", None, m.meas)
        kw(dmm, "HOLD", ("OFF", "ON"), "hold", lambda: self.s["dmm"])
        # factory test branch
        pr = root.add("PRACTISE", lambda arg: self._crash("key-test mode blocks every key")
                      if _keyword(arg, ("OFF", "ON")) == 1 else 0, lambda: "OFF")
        pr.add("KEYSET", self._keyset, None)
        pr.add("BNESS", lambda arg: self._set_time("bright", arg, range(10, 101, 10), False),
               lambda: self.s["bright"] + "%")
        pr.add("LANGE", lambda arg: self.s.update(lang=_atoi(arg)), lambda: "%d" % self.s["lang"])
        pr.add("BEEP", lambda arg: self._crash("continuous buzzer") if _keyword(arg, ("OFF", "ON")) == 1 else 0,
               lambda: "OFF")
        pr.add("KEY", None, lambda: "0")
        pr.add("DMMCAL", lambda arg: self._crash("DMM calibration mode") if _keyword(arg, ("OFF", "ON")) == 1 else 0,
               lambda: "OFF")
        pr.add("ADCTest", danger("ADC timing sweep changes the calibration"), None)
        pr.add("CRC", None, lambda: "CRC:0")
        pr.add("TXT", None, lambda: self._crash("writes the factory block to flash"))
        dl = root.add("DOWNload")
        dl.add("TXT", danger("replaces the factory block"), None)
        dl.add("STARt", None, lambda: self._crash("factory-block flash write and settings wipe"))
        root.add("Selfcorrec", danger("self-calibration overwrites the calibration tables"), None)
        # the four nodes the patch takes over
        if self.firmware == "stock":
            root.add("SECurity", danger("option bytes erased, read-out protection"), None)
            root.add("VIDEO", danger("raw LCD register write"), None)
            root.add("VOLFULL", danger("calibration table write"), None)
            root.add("SERial", danger("serial overwrite and flash write"), None)
        else:
            root.add("DECode", self._decode_set, self._decode_query)
            root.add("SNAP", lambda arg: 0, self._snap)
            root.add("MEMory", self._memory_set, self._memory)
            root.add("SERial", lambda arg: 0, lambda: None)
        return root

    # ---- setters ----

    def _set_scale(self, n, arg):
        c = self.s["ch"][n]
        if c["display"] == "OFF":
            return 4                                             # the firmware bug of scpi.md 6.12: nothing applied
        adc = _si_number(arg) / 10 ** PROBES.index(c["probe"])
        if adc <= 0.005 * (1 + 1e-9):
            return 3                                             # would land on the 5 mV step: index out of range
        for i, step in enumerate(STEPS):                         # rounded up to the next step
            if adc <= step * (1 + 1e-9):
                c["idx"] = i + 4
                return 0
        return 3

    def _set_offset(self, n, arg):
        counts = int(_atof(arg) * 25)                            # truncated toward zero
        self.s["ch"][n]["offset"] = max(-200, min(200, counts))
        return 0 if abs(counts) <= 200 else 4

    def _set_timebase(self, arg):
        digits = re.match(r"\d*", arg).group()
        n = int(digits or 0)
        text = ("%d.0%s" if n < 10 else "%d%s") % (n, "".join(c for c in arg if c.islower()))
        i = _keyword(text, TIMEBASES)
        if i < 0 or TIMEBASES[i] not in self.spec.timebases:    # not a timebase of this model
            return 3
        cap = self.capture
        if self.s["stopped"] and cap and not cap["tb"] - 8 <= i <= cap["tb"]:
            return 4                                             # only zooms inside the stored record
        self.s["tb"] = i
        return 0

    def _set_hoffset(self, arg):
        counts = int(_atof(arg) * 25)
        if self._roll():
            self.s["hoffset"] = 50
            return 4
        self.s["hoffset"] = max(-1250, min(1250, counts))
        return 0 if abs(counts) <= 1250 else 4

    def _xy(self, word):
        if word == "ON":
            self.s["ch"][0]["display"] = self.s["ch"][1]["display"] = "ON"
            self._run()

    def _set_level(self, arg):
        n = int(self.s["trig_src"][2]) - 1
        offset, per_count = self.s["ch"][n]["offset"], self._tip(n) / 25
        counts = _si_number(arg) / per_count + offset            # clamped to 4 divisions around the screen centre
        self.s["levels"][(self.s["trig_src"], self.s["trig_coup"])] = (max(-100.0, min(100.0, counts)) - offset) * per_count
        return 0 if abs(counts) <= 100 else 4

    def _sweep(self, word):
        self._run()
        self.s["armed"] = 2 if word == "SINGle" else 0

    def _set_running(self, arg):
        i = _keyword(arg, ("RUN", "STOP"))
        if i < 0:
            return 3
        if i == 0:
            self._run()                                          # no re-arm in this path (scpi.md 6.9)
        else:
            self._stop()

    def _set_time(self, key, arg, values, unlimited):
        if unlimited and "UNLIMITED" in arg:                     # upper case only, substring match
            self.s[key] = "U"
            return 0
        if _atoi(arg) not in values:
            return 4
        self.s[key] = str(_atoi(arg))

    def _set_wave(self, arg):
        i = _keyword(arg, WAVES)
        if i < 0:
            return 3
        simgen.set_wave(self.s["gen"], WAVES[i])
        self.dec["gen"] = "OFF"                                  # the firmware loads its own table again
        return 0

    def _set_gen(self, key, kind, arg):
        status = simgen.set_value(self.s["gen"], key, simgen.parse(kind, arg))
        if not status:
            self.dec["gen"] = "OFF"                              # every accepted change programs the waveform anew
        return status

    def _set_load(self, arg):
        return simgen.set_load(self.s["gen"], arg)

    def _autoset(self):
        for n in (0, 1):
            c = self.s["ch"][n]
            c["display"] = "ON"
            want = self.signals[n]["vpp"] / 4 / 10 ** PROBES.index(c["probe"])
            c["idx"] = next((i + 4 for i, step in enumerate(STEPS) if want <= step), 13)
        want = 3 / self.signals[0]["freq"] / 12
        fastest = TIMEBASES.index(self.spec.timebases[0])
        self.s["tb"] = max(fastest, next((i for i, tb in enumerate(TB_SECONDS) if tb >= want), 36))
        self._run()

    def _press(self, key):
        """What the key task does with a remote key (only what the simulator models: Mode in every
        mode; Run/Stop and Auto in scope mode; RANGE, AUTO, REL and HOLD in multimeter mode)."""
        mode = self.s["mode"]
        if key == 5:
            if mode == "DMM":
                self.meter.leave()
            mode = MODE_KEY[mode]
            self.s["mode"] = MODE_KEY[mode] if mode == "AG" and not self.spec.generator else mode
        elif mode == "DMM":
            action = {15: self.meter.key_range, 16: self.meter.key_auto, 17: self.meter.key_rel, 18: self.meter.key_hold}
            if key in action:
                action[key]()
        elif mode == "AG":
            if key == 18:                                        # Run/Stop in generator mode: the output on / off
                gen = self.s["gen"]
                gen["out"] = "OFF" if gen["out"] == "ON" else "ON"
        elif key == 18:
            self._run() if self.s["stopped"] else self._stop()
        elif key == 16:
            self._autoset()

    def _keyset(self, arg):
        key = _atoi(arg)
        self._press(key)
        self._in.append((0.0, b"%d\n" % key))                    # the status reply nobody asked for (NOTES)
        return key

    # ---- screen data, header, measurements ----

    def _points(self):
        cap = self.capture
        return 300 if self.s["stopped"] and cap and self.s["tb"] < cap["tb"] else 600

    def _samples(self, n, times, seed):
        """Counts of channel n at the given times (relative to the trigger)."""
        c = self.s["ch"][n]
        playing = self._record() if self.circuit is None else None
        if playing is not None:
            return self._record_samples(n, times, *playing)
        rng = random.Random(seed * 2 + n)
        shift = self._trigger_time()
        if shift is None:
            shift = random.Random(seed).random() / max(self._signal(n)["freq"], 1e-9)       # untriggered: any phase
        scale = 25 / self._tip(n)
        return [max(-128, min(127, round(self._wave(n, t + shift) * scale + c["offset"] + rng.gauss(0, 0.6))))
                for t in times]                                  # a count or two of noise, as on the real trace

    def _record_samples(self, n, times, record, codes):
        """Counts of channel n of a record at the given times: its samples, picked by time (the
        middle of the record is the trigger) and redrawn with the channel's V/div, position and coupling."""
        import numpy as np
        c = self.s["ch"][n]
        own = codes[n]
        if c["coupling"] == "GND" or own is None:
            return [max(-128, min(127, c["offset"]))] * len(times)
        depth = len(own)
        index = np.clip(np.round(np.asarray(times, dtype=float) * record.sample_rate + depth / 2).astype(int), 0, depth - 1)
        per_code = record.scale[n] / 25
        volts = (own[index].astype(float) - record.zero[n]) * per_code
        if c["coupling"] == "AC":
            volts = volts - float(np.mean((own.astype(float) - record.zero[n]) * per_code))
        counts = np.round(volts * 25 / self._tip(n) + c["offset"])
        return [int(v) for v in np.clip(counts, -128, 127)]

    def _frame_seed(self):
        if self.s["stopped"] and self.capture:
            return self.capture["seed"]
        self._frame_no += 1
        return self._frame_no

    def _screen(self, n):
        points = self._points()
        if self.s["ch"][n]["display"] == "OFF":
            return bytes(points)                                 # est.: scpi.md does not say what an OFF channel returns
        tb = TB_SECONDS[self.s["tb"]]
        dt = 12 * tb / 300
        start = -150 * dt + self.s["hoffset"] * tb / 25
        seed = self._frame_seed()
        if points == 300:
            counts = self._samples(n, [start + i * dt for i in range(300)], seed)
        else:                                                    # 300 (max, min) pairs
            fine = self._samples(n, [start + i * dt / 4 for i in range(1200)], seed)
            counts = []
            for i in range(0, 1200, 4):
                counts += [max(fine[i:i + 4]), min(fine[i:i + 4])]
        return bytes(v & 0xFF for v in counts)                   # no zero pad at the start (real frames, V2.5.1)

    def _rate_text(self):
        """The entry of the firmware's sample-rate table nearest to the rate (`250KSa/s`)."""
        r = self._rate()
        return min(zip(RATE_VALUES, RATE_TEXTS), key=lambda entry: abs(math.log(entry[0] / r)))[1]

    def _head(self):
        s, points = self.s, self._points()
        chans = ",".join(
            '{"NAME":"CH%d","DISPLAY":"%s","COUPLING":"%s","PROBE":"%s","SCALE":"%s","OFFSET":%d,"FREQUENCE":%.5f}'
            % (n + 1, c["display"], c["coupling"], c["probe"], _si3(self._tip(n), c["unit"]), c["offset"],
               self.signals[n]["freq"] if c["display"] == "ON" and self.signals[n]["kind"] != "dc" else 0.0)
            for n, c in enumerate(s["ch"]))
        return ('{"TIMEBASE":{"SCALE":"%s","HOFFSET":%d},"SAMPLE":{"FULLSCREEN":%d,"SLOWMOVE":-1,"DATALEN":%d,'
                '"SAMPLERATE":"%s","TYPE":"%s","DEPMEM":"%s"},"CHANNEL":[%s],"DATATYPE":"SCREEN","RUNSTATUS":"%s",'
                '"IDN":"owon_v1.2","MODEL":"%s","Trig":{"Mode":"SINGle","Type":"Edge","Items":{"Channel":"%s",'
                '"Level":"%s","Edge":"%s","Coupling":"%s","Sweep":"%s"}}}'
                % (TIMEBASES[s["tb"]], s["hoffset"], points, points, self._rate_text(), s["acq"], s["depth"], chans,
                   self._status_word(), self.model, s["trig_src"], _si3(self._level_volts(), "V"), s["trig_edge"],
                   s["trig_coup"], s["sweep"]))

    def _measure(self, n, item):
        sig, c = self.signals[n], self.s["ch"][n]
        if c["display"] == "OFF" or c["coupling"] == "GND" or sig["kind"] not in ("sine", "square"):
            return "0.0000e+00"                                  # OFF and "no signal" both read zero
        dc, a, f = (0.0 if c["coupling"] == "AC" else sig["dc"]), sig["vpp"] / 2, sig["freq"]
        sine = sig["kind"] == "sine"
        edge = 0.2952 / f if sine else 1e-8
        value = {"FREQuency": f, "PERiod": 1 / f, "VAMP": 2 * a, "MIN": dc - a, "MAX": dc + a, "PKPK": 2 * a,
                 "AVERage": dc, "RMS": math.sqrt(dc * dc + (a * a / 2 if sine else a * a)), "RTime": edge,
                 "FTime": edge, "PWIDth": 0.5 / f, "NWIDth": 0.5 / f}[item]
        return "%.4e" % value

    # ---- the patch (fw/decode_ui.c) ----

    def _update(self, arg):
        w = _word2(arg)
        self.update_delay = max(10, min(240, _atoi(w))) if w[:1].isdigit() else 45
        self.updates_armed += 1
        self._updating = True                                    # USB turns into the drive, then the restart
        self._restart_at = time.perf_counter() + self.update_delay / self.speed if self.realistic else None
        self.disappear(self.update_seconds + self.update_delay if self.realistic else None)

    def _reboot(self):
        self.reboots += 1
        self._updating = False
        self.disappear(self.reboot_seconds if self.realistic else None)

    def _remote_key(self, w):
        """:DECode KEY <n> (remote_key): 1..18 but not 9, System, whose menu holds the factory reset."""
        n, rest = _arg_num(w, 3)
        if rest or n < 1 or n > 18 or n == 9:
            return
        self.keys.append(n)
        self._press(n)

    def _set_colour(self, w):
        """:DECode COLour <n> <hhhh> (set_colour): n = 3..16, then exactly four hex digits and the end."""
        n, rest = _arg_num(w, 3)
        if n < 3 or n > 16 or rest[:1] != " ":
            return
        value = rest.lstrip(" ")
        if re.fullmatch(r"[0-9A-Fa-f]{4}", value):
            self.palette[n] = int(value, 16)

    def _decode_set(self, arg):
        first, second, d = arg[:1].lower(), arg[1:2].lower(), self.dec
        w = _word2(arg)
        if self.firmware == "safe":                              # only UPDATE and REBOOT are served
            if first == "u":
                self._update(arg)
            elif first == "r" and second == "e":
                self._reboot()
            return 0
        if first == "r":
            if second == "e":
                self._reboot()
            elif self.s["stopped"] and not d["hunt"] and self.s["mode"] == "OSC":
                d.update(status=self.decode_status, packets=len(PACKET_LINES))
                if self.decode_status == "ok":
                    self._plog_add()
        elif first == "h":
            if not d["hunt"] and self.s["mode"] == "OSC":
                d.update(hunt=True, status="hunting", hunt_end=time.perf_counter() + self.hunt_seconds)
                self._run()
        elif first == "g":
            if self.spec.generator:                              # a model without one plays nothing
                self.gen_changes += 1
                d["gen"] = {"d": "DMX", "r": "RDM", "i": "INV"}.get(w[:1].lower(), "OFF")
        elif first == "o":
            if w[:1].isdigit():
                d["opt"] = int(w[0]) % 4
        elif arg[:3].lower() == "sen" and self.build is not None and self.build >= sensors.SENSOR_BUILD:
            sensors.apply(self.sensor, w, build=self.build)      # (before STOP, as the firmware checks it)
        elif first == "s":                                       # stop_or_clear
            if d["hunt"]:
                d["hunt"] = False
                if d["status"] == "hunting":
                    d["status"] = "none"
            else:
                d["status"] = "none"                             # no hunt: the result goes off the screen
        elif first == "c":
            if _word3(arg, "col"):
                self._set_colour(w)
            else:
                d["src"] = 1 if arg[2:3] == "2" else 0
        elif first == "k":
            if _word3(arg, "key"):
                self._remote_key(w)
        elif first == "x":                                       # X <n>: strip drawing (strips.c strip_command)
            if self.build is not None and self.build >= STRIPS_BUILD and w[:1] in ("0", "1"):
                if w[:1] == "1" or not self.strips_stuck:
                    d["strips"] = w[:1] == "1"
        elif first == "d":
            d["src"] = 2
        elif first == "t":
            if _word3(arg, "the"):
                self._theme_command(w)
            elif self.build is not None and self.build < TEST_GONE_BUILD:
                d["warn"] ^= 0x80                                # (TEST, the colour swatches, on builds before it went)
        elif first == "u":
            self._update(arg)
        elif first == "l":
            if second != "e":
                if w[:1].lower() == "c" and self._has_plog():    # LOG CLEAR: the packet log (older builds: LOG OFF)
                    self._plog_clear()
                else:
                    d["logging"] = arg[-1:].lower() == "n"
        elif first == "p":
            for name in self._modes():                                   # the first three letters decide
                j = 0
                while j < 3 and j < len(name) and j < len(w) and w[j].lower() == name[j].lower():
                    j += 1
                if j == 3 or j == len(name):
                    d["proto"] = name
        elif first == "b":
            rate = _atoi(w) if w[:1].isdigit() else 0
            d["baud"] = rate if rate in BAUDS else 0
        elif first == "f":
            if second == "o":
                d["fmt"] = w[:4]
            else:
                for name in FILTERS:
                    if w[:3].lower() == name[:3].lower():
                        d["filter"] = name
        return 0

    # ---- colour themes (fw/decode_ui.c theme_command, theme_report) ----

    def _has_themes(self):
        return self.build is not None and self.build >= THEME_BUILD

    def _theme_slot(self, s):
        """Own slot s (0..7) for a PUT or NAME: an empty one starts as the stock colours, "Own s+1"."""
        if self.theme_slots[s] is None:
            self.theme_slots[s] = {"c": list(THEME_STOCK), "name": f"Own {s + 1}"}
        return self.theme_slots[s]

    def _theme_command(self, w):
        """`:DECode THEme ...`, w = what follows THEme. Anything malformed changes nothing."""
        if not self._has_themes():                               # THEme <0..4>: one digit, nothing after it
            n, rest = _arg_num(w, 1)
            if 0 <= n < 5 and not rest:
                self.dec["theme"] = n
            return
        c = w[:1].lower()
        if c.isdigit():                                          # <n>: up to two digits, 0..15, nothing after it
            n, rest = _arg_num(w, 2)
            if 0 <= n < 16 and not rest:
                self.dec["theme"] = n
            return
        if not c or c not in "pnsd":
            return
        n, w = _arg_num(_word2(w), 1)
        if n < 1 or n > THEME_OWN:
            return
        s = n - 1
        if c in "sd":                                            # SAVE <s> / DEL <s>: nothing after the slot
            if w:
                return
            if c == "d":
                self.theme_slots[s] = None
                self.theme_files[n] = ""
            elif self.theme_slots[s] is not None:
                self.theme_files[n] = theme_json(self.theme_slots[s])
            return
        if w[:1] != " ":
            return
        w = w.lstrip(" ")
        if c == "n":                                             # NAME <s> <text>: the rest of the line, 15 kept
            name = _printable(w, 15)
            if name:
                self._theme_slot(s)["name"] = name
            return
        e, w = _arg_num(w, 2)                                    # PUT <s> <e> <hhhh>{1,4}
        if e < 3 or e > 15 or w[:1] != " ":
            return
        w = w.lstrip(" ")
        values = []
        while w and len(values) < 4:
            if not re.fullmatch(r"[0-9A-Fa-f]{4}", w[:4]):
                return
            values.append(int(w[:4], 16))
            w = w[4:]
        if not values or w or e + len(values) - 1 > 15:
            return
        self._theme_slot(s)["c"][e - 3:e - 3 + len(values)] = values

    def _theme_report(self):
        lines = ["# themes cur=%d" % self.dec["theme"]]
        for s, slot in enumerate(self.theme_slots, 1):
            if slot is None:
                lines.append("# own %d used=0" % s)
            else:
                lines.append("# own %d used=1 c=%s name=%s" % (s, ",".join("%04X" % v for v in slot["c"]), slot["name"]))
        data = "".join(line + "\n" for line in (*lines, "# end")).encode("ascii")
        for i in range(0, len(data), 63):
            self._out(data[i:i + 63])

    # ---- the packet log (fw/decode_ui.c pkt_log, plog_report) ----

    def _has_plog(self):
        return self.build is not None and self.build >= PLOG_BUILD

    def _plog_clear(self):
        self.plog.clear()
        self.plog_total = self.plog_bad = 0
        self._plog_t0 = time.perf_counter()

    def _plog_add(self):
        """A decode's packets go into the ring: the rows the scope's list would show for PACKET_LINES."""
        seconds = time.perf_counter() - self._plog_t0
        for text in PACKET_LINES:
            words = text.split()
            row = " ".join(words[:2]) + " PID AFFF" if words[0] == "RDM" else "DMX 513 slots, start 00"
            self.plog_total += 1
            self.plog.append((self.plog_total & 0xFFFF, seconds, "ok", row))

    def _plog_report(self):
        lines, used = [], 0
        for number, seconds, result, row in reversed(self.plog):       # from the newest back: as many as fit
            line = "%d %d.%03d %s %s" % (number, int(seconds), int(seconds * 1000) % 1000, result, row)
            if used + len(line) + 1 > PLOG_REPLY:
                break
            used += len(line) + 1
            lines.append(line)
        head = "# log packets=%d bad=%d kept=%d sent=%d" % (self.plog_total, self.plog_bad, len(self.plog), len(lines))
        data = "".join(line + "\n" for line in (head, *reversed(lines), "# end")).encode("ascii")
        for i in range(0, len(data), 63):
            self._out(data[i:i + 63])

    def _meter_report(self):
        """`:DECode? M` (meter_report): the multimeter in one line, how its log is doing, `# end`."""
        text = "# dmm " + " ".join(self.meter.reply_words())
        if self.s["mode"] == "DMM":
            text += " log=%s rows=%d" % ("on" if self.dec["logging"] else "off", self.dec["logged"])
        data = (text + "\n# end\n").encode("ascii")
        for i in range(0, len(data), 63):                        # flushed 63 characters at a time, as the report
            self._out(data[i:i + 63])

    # ---- what the build has, and the list menus' rows (fw/decode_ui.c caps_report, rows_report; step 47) ----

    def _modes(self):
        """The Mode row's choices of this build, in the order of `:DECode PROTO`: Modbus after IR from MODBUS_BUILD on,
        Pulse last from PULSE_BUILD on."""
        newer = self.build is not None
        modes = MODES[:8] + ("Modbus",) + MODES[8:] if newer and self.build >= MODBUS_BUILD else MODES
        return modes + ("Pulse",) if newer and self.build >= PULSE_BUILD else modes

    def _has_caps(self):
        return self.build is not None and self.build >= CAPS_BUILD

    def _caps_report(self):
        """`:DECode? C`: one line of what the build has, `# end`."""
        text = ("# caps build=%d model=%s modes=%s fft=%s queries=C,L,M,R,S,T has=%s"
                % (self.build, self.model, ",".join(self._modes()), ",".join(FFT_WINDOWS), ",".join(self.caps_has)))
        data = (text + "\n# end\n").encode("ascii")
        for i in range(0, len(data), 63):
            self._out(data[i:i + 63])

    def _row_list(self, arg):
        """The list `R <arg>` names as rows_report reads it: blanks skipped, then the first three letters (CH: two)
        of the word that follows, in either case; None for a word under two characters or no list."""
        word = re.match(r"[!-~]*", arg.lstrip(" ")).group()
        if len(word) < 2:
            return None
        for name in ROW_LISTS:
            i = 0
            while i < 3 and i < len(name) and i < len(word) and word[i].lower() == name[i].lower():
                i += 1
            if i == 3 or i == len(name):
                return name
        return None

    def _rows_report(self, arg):
        """`:DECode? R <list>`: `# rows list=<name> n=<rows> [ch=<1|2>] title=<title>`, a line per row
        `<n>|<label>|<value>[|grey]`, `# end`; without a list, or with one not offered, `# lists <names>`, `# end`.
        TRIGGER, CH, HORIZONTAL, DECODE and METER follow the simulated scope; the other lists are plausible and fixed.
        Reading changes nothing."""
        name = self._row_list(arg)
        if name is None:
            text = "# lists " + " ".join(ROW_LISTS)
        else:
            title, ch, rows = getattr(self, "_rows_" + name.lower())()
            head = "# rows list=%s n=%d%s title=%s" % (name, len(rows), "" if ch is None else " ch=%d" % ch, title)
            lines = [head] + ["%d|%s|%s%s" % (k, label.replace("|", "/"), value.replace("|", "/"), "|grey" if grey else "")
                              for k, (label, value, grey) in enumerate(rows)]
            text = "\n".join(lines)
        data = (text + "\n# end\n").encode("ascii", "replace")
        for i in range(0, len(data), 63):
            self._out(data[i:i + 63])

    # the rows of each list: (title, ch or None, [(label, value, grey), ...]); fw/scope_lists.c, decode_ui.c, meter.c

    def _rows_trigger(self):
        s = self.s
        return "TRIGGER", None, [
            ("Level", _si3(self._level_volts(), "V"), False), ("Set level to 50 %", ">", False),
            ("Source", s["trig_src"], False), ("Slope", "Rising" if s["trig_edge"] == "RISe" else "Falling", False),
            ("Sweep", {"AUTo": "Auto", "NORMal": "Normal", "SINGle": "Single"}[s["sweep"]], False),
            ("Coupling", s["trig_coup"], False), ("Force trigger", ">", s["stopped"])]      # it acts only while running

    def _rows_ch(self):
        n = self.sel_ch & 1
        c = self.s["ch"][n]
        off = c["display"] == "OFF"
        fixed = self.s["xy"] == "ON"                                 # (stock refuses the channel switch in XY mode)
        return "CH%d" % (n + 1), n + 1, [
            ("V/div", _si3(self._tip(n), c["unit"]), off), ("Position", _divisions(c["offset"]), off),
            ("Position to 0", ">", off), ("Coupling", c["coupling"], False), ("Probe unit", c["unit"], False),
            ("Probe ratio", c["probe"], False), ("User ratio", "-", True), ("User digit", "-", True),
            ("Bandwidth limit", "20MHz" if c["bw"] == "ON" else "Full", False),
            ("Channel", "on" if not off else "off", fixed)]

    def _rows_horizontal(self):
        s = self.s
        tb = TB_SECONDS[s["tb"]]
        held = self._roll() and not s["stopped"]                     # roll mode holds the position while it runs
        return "HORIZONTAL", None, [
            ("Timebase", TIMEBASES[s["tb"]], False), ("Position", _seconds(s["hoffset"] * tb / 25), held),
            ("Position to centre", ">", held), ("Acquire", "Peak detect" if s["acq"] == "PEAK" else "Sample", False),
            ("Memory depth", s["depth"], s["stopped"]), ("XY mode", "on" if s["xy"] == "ON" else "off", False),
            ("Refresh rate", "Low" if s["refresh"] == "LOW" else "High", False),
            ("Counter", "off" if s["counter"] == "OFF" else "on", False)]

    def _rows_measure(self):
        return "MEASURE", None, [
            ("Multimeter", ">", False), ("Measurements", "on" if self.s["meas"] == "ON" else "off", False),
            ("Items CH1", ">", False), ("Items CH2", ">", False), ("Cursor", "None", False), ("Active cursor", "A", True),
            ("Cursor A", "-", True), ("Cursor B", "-", True), ("Both (delta)", "-", True)]

    def _rows_items(self):
        n = self.items_ch & 1
        names = ("Frequency", "Period", "Amplitude", "Minimum", "Maximum", "Peak-peak", "Mean", "RMS", "Rise time",
                 "Fall time", "+ Pulse width", "- Pulse width")
        return "ITEMS CH%d" % (n + 1), n + 1, [(item, "off", False) for item in names]

    def _rows_multimeter(self):
        show = self.sensor.get("scope") == "on"
        return "MULTIMETER", None, [
            ("Show on screen", "on" if show else "off", False), ("Function", "-", True), ("Input", "-", True),
            ("Range", "-", True), ("Hold", "off", True), ("Relative", "off", True), ("Reset statistics", ">", False),
            ("Sensor", SENSOR_NAMES[self.sensor["kind"]], False), ("Limit alarm", ALARM_NAMES[self.sensor["alarm"]], False),
            ("Voltage warning", "off", False)]

    def _rows_save(self):
        return "SAVE", None, [
            ("Decode menu", ">", False), ("File type", "Image", False), ("File name", "Auto", False),
            ("Wave source", "-", True), ("Save file", ">", False), ("References", ">", False), ("Setup slot", "1", False),
            ("Save setup", ">", False), ("Recall setup", ">", False)]

    def _rows_references(self):
        return "REFERENCES", None, [("Source", "CH1", False), ("Slot", "R1", False), ("Save reference", ">", False)] + [
            ("Show R%d" % k, "empty", True) for k in range(1, 5)]

    def _rows_system(self):
        s = self.s

        def timed(value, unit):
            return "Unlimited" if value == "U" else value + unit
        return "SYSTEM", None, [
            ("Brightness", s["bright"] + "%", False), ("Backlight", timed(s["backlight"], "s"), False),
            ("Menu time", s["menutime"] + "s", False), ("Shutdown time", timed(s["shutdown"], " min"), False),
            ("USB", "HID: commands", False), ("Menu style", "Side", False), ("Theme", self._theme_name(), False),
            ("Menus", "List", False), ("About", ">", False), ("Service", ">", False), ("Meter screen", "New", False),
            ("Screen memory", "Strips" if self.dec["strips"] else "Full", False), ("Grid", "Dots", False)]

    def _rows_about(self):
        fields = [f.strip() for f in self.idn.split(",")]
        return "ABOUT", None, [
            ("Model", fields[1] if len(fields) > 1 else self.model, False),
            ("SN", fields[2] if len(fields) > 2 else "-", False), ("Ver", fields[3] if len(fields) > 3 else "-", False),
            ("Checksum", "-", False), ("Build", str(self.build), False), ("Language", "English", False),
            ("Turned on", "%d s" % (time.perf_counter() - self._t0), False)]

    def _rows_decode(self):
        d = self.dec
        analysis = d["proto"] in ANALYSIS_MODES
        if analysis:
            option = FFT_WINDOWS[d["opt"] % 3] if d["proto"] == "FFT" else str(d["opt"])
            fmt_row = ("Option", option, False)
        else:
            fmt_row = ("Format", d["fmt"][:3] + (" inv" if d["fmt"][3:] == "I" else ""), False)
        return "DECODE", None, [
            ("Mode", d["proto"], False), ("Source", ("CH1", "CH2", "CH1-CH2")[d["src"]], False),
            ("Baud", "-" if analysis else str(d["baud"]) if d["baud"] else "Auto", False), fmt_row,
            ("Stop on", d["filter"], False), ("View", "List", False), ("Result text", "Bottom", False),
            ("Log to file", "on" if d["logging"] else "off", False), ("Serial out", "off", False),
            ("Menu style", "Side", False), ("Theme", self._theme_name(), False), ("Menus", "List", False),
            ("Packet log", ">", False)]

    def _rows_meter(self):
        """The multimeter's list: each setting with the rows of its own under it (indented by two blanks) as the
        sensor and the alarm make them."""
        sen = self.sensor
        unit = {"C": "degC", "F": "degF", "K": "K"}[sen["tunit"]]
        rows = [("Reset statistics", ">", False), ("Sensor", SENSOR_NAMES[sen["kind"]], False)]
        if sen["kind"] == "tc":
            rows += [("  Type", sen["type"], False), ("  Cold junction", "%d %s" % (sen["cj"], unit), False),
                     ("  Unit", unit, False)]
        elif sen["kind"] == "clamp":
            rows += [("  Factor", sen["mva"] + " mV/A >", False)]
        elif sen["kind"] == "scale":
            rows += [("  m", sen["m"] + " >", False), ("  b", sen["b"] + " >", False), ("  Unit", (sen["sunit"] or "-") + " >", False)]
        elif sen["kind"] == "rtd":
            rows += [("  Type", "PT1000" if sen["rtd"] == "1000" else "PT100", False), ("  Unit", unit, False)]
        rows.append(("Limit alarm", ALARM_NAMES[sen["alarm"]], False))
        limit_unit = unit if sen["kind"] in ("tc", "rtd") else "V"
        if sen["alarm"] in ("above", "outside"):
            rows += [("  High", "%s %s >" % (sen["hi"], limit_unit), False), ("  High = reading", ">", False)]
        if sen["alarm"] in ("below", "outside"):
            rows += [("  Low", "%s %s >" % (sen["lo"], limit_unit), False), ("  Low = reading", ">", False)]
        rows += [("Voltage warning", "off", False), ("Log to file", "on" if self.dec["logging"] else "off", False),
                 ("Log interval", "1 s", False), ("Trend span", "1 min", False),
                 ("Meter screen", "New" if self.meter.screen_new else "Stock", False), ("Range", "Measure key", False),
                 ("Auto range", "Auto key", False), ("Relative", "Trigger key", False), ("Hold", "Run/Stop key", False),
                 ("Log on / off", "Save key", False)]
        return "METER", None, rows

    def _theme_name(self):
        n = self.dec["theme"]
        if n < len(THEME_NAMES):
            return THEME_NAMES[n]
        slot = self.theme_slots[n - len(THEME_NAMES)] if n - len(THEME_NAMES) < THEME_OWN else None
        return slot["name"] if slot else "Own %d" % (n - len(THEME_NAMES) + 1)

    def _decode_query(self):
        if self.firmware == "safe":
            text = "# safe mode: patch off until power-off" + ("" if self.build is None else f" build={self.build}")
        elif self._query_text[:1].lower() == "m" and self.build is not None and self.build >= DMM_LINE_BUILD:
            return self._meter_report()                          # only the first letter is looked at, in either case
        elif self._query_text[:1].lower() == "l" and self._has_plog():
            return self._plog_report()
        elif self._query_text[:1].lower() == "t" and self._has_themes():
            return self._theme_report()
        elif self._query_text[:1].lower() == "s" and self.build is not None and self.build >= sensors.SENSOR_BUILD:
            text = sensors.report(self.sensor, build=self.build)
        elif self._query_text[:1].lower() == "c" and self._has_caps():
            return self._caps_report()
        elif self._query_text[:1].lower() == "r" and self._has_caps():
            return self._rows_report(self._query_text[1:])
        else:
            d = self.dec
            done = d["status"] == "ok"
            text = ("# proto=%s status=%s spb=%s events=%d packets=%d hunt=%s tries=%d logged=%d rate=%d"
                    % (d["proto"], d["status"], "4.00" if done else "0.00", 30 if done else 0, d["packets"] if done else 0,
                       "on" if d["hunt"] else "off", d["tries"], d["logged"], self._rate()))
            if self.build is not None:                           # builds from before build= end at rate=
                strips = " st=%d/2/0/238/0" % d["strips"] if self.build >= STRIPS_BUILD else ""
                text += (" up=%d src=%s pol=norm warn=%d%s%s build=%d"
                         % ((time.perf_counter() - self._t0) * 1000, ("CH1", "CH2", "CH1-CH2")[d["src"]], d["warn"],
                            " theme=%d" % d["theme"] if self.report_end else "", strips, self.build))
            if done:
                text += "\n" + "\n".join((MODBUS_LINES if d["proto"] == "Modbus" else PACKET_LINES)[:d["packets"]])
        if self.report_end:
            text += "\n# end"                                    # the host can stop reading here
        data = (text + "\n").encode("ascii")
        for i in range(0, len(data), 63):                        # the firmware flushes 63 characters at a time
            self._out(data[i:i + 63])

    def _memory_set(self, arg):
        if self.firmware == "patched":
            c = arg[:1].lower()
            if c == "b":                                         # BOTH: for :MEMory? only, the source stays
                self.dec["mem_both"] = True
            elif c == "c" or c == "d":
                self.dec["src"] = 2 if c == "d" else 1 if arg[2:3] == "2" else 0
                self.dec["mem_both"] = False
        return 0

    def _memory(self):
        if self.firmware == "patched" and self._query_text[:1].lower() == "f" and self._has_flash():
            return self._flash_read(self._query_text)
        ready = self.firmware == "patched" and self.s["stopped"] and self.s["mode"] == "OSC" and not self.dec["hunt"]
        if not ready:
            return self._frame(b"", split=True)
        depth, rate, src = self._depth(), self._rate(), self.dec["src"]
        times = [(i - depth // 2) / rate + self.s["hoffset"] * TB_SECONDS[self.s["tb"]] / 25 for i in range(depth)]
        seed = self._frame_seed()
        if self.dec["mem_both"]:                                 # CH1 CH2 CH1 CH2 ...: twice the depth
            a, b = self._samples(0, times, seed), self._samples(1, times, seed)
            counts = [v for pair in zip(a, b) for v in pair]
        elif src == 2:
            a, b = self._samples(0, times, seed), self._samples(1, times, seed)
            counts = [max(-128, min(127, x - y)) for x, y in zip(a, b)]
        else:
            counts = self._samples(src, times, seed)
        self._frame(bytes(v & 0xFF for v in counts), split=True)

    def _has_flash(self):
        return self.build is not None and self.build >= FLASH_BUILD

    def _flash_read(self, text):
        """`:MEMory? F <start> <count>` as fw/decode_ui.c flash_send reads it: the second word, up to 6 digits, blanks,
        up to 5 digits, nothing after them; count 1..32768, all inside the flash, else the length 0. Any mode."""
        start, rest = _arg_num(_word2(text), 6)
        count, rest = _arg_num(rest.lstrip(" "), 5)
        if start < 0 or not 1 <= count <= 32768 or rest or start + count > FLASH_SIZE:
            return self._frame(b"", split=True)
        self._frame(bytes(self.flash[start:start + count]), split=True)

    def _snap(self):
        picture = self.screen(self) if callable(self.screen) else self.screen
        if picture is None or len(picture) != 153600:
            bars = (0xFFFF, 0xFFE0, 0x07FF, 0x07E0, 0xF81F, 0xF800, 0x001F, 0x0000)    # RGB565 colour bars
            picture = b"".join(struct.pack("<H", bars[x * 8 // 320]) for x in range(320)) * 240
        if self.realistic:                                       # the FPGA read-back sets the pace, not USB
            self._per_packet = self.snap_seconds / self.speed / 2400
        self._frame(bytes(picture), split=True)


class SimTransport(Transport):
    """The simulator behind the transport interface. A read returns as soon as reply bytes are there
    and waits out its timeout when none come."""

    def __init__(self, scope=None):
        self.scope = scope if scope is not None else SimScope()
        self.closed = False

    def _check(self):
        if self.closed:
            raise TransportError("the transport is closed")
        if self.scope.gone:
            raise TransportError("the simulated scope has left the bus")

    def _send(self, data):
        self._check()
        self.scope.feed(data)

    def read(self, timeout, size=8192):
        deadline = time.perf_counter() + max(0.0, timeout)
        while True:
            self._check()
            chunk = self.scope.read_chunk(size)
            now = time.perf_counter()
            if chunk or now >= deadline:
                return chunk
            ready = self.scope.next_ready()
            time.sleep(max(0.0, (deadline if ready is None else min(deadline, ready)) - now))

    def close(self):
        self.closed = True
