"""Turn replies into values: the header JSON, screen frames, deep memory, measurements, :DECode?.

Layouts from analysis/device/scpi.md (3.4, 3.6, 5) and fw/decode_ui.c. numpy is imported only by the
waveform functions, so the rest of the package works without it.

Checked against replies saved from the scope on 2026-12-01 (tests/data/real_2026-12-01): the header,
both screen frames at 1 ms/div, the idle :DECode? report and a dozen line replies; the `# end` line
against the reports of build 28859066 saved beside the live-bus captures. Still not checked (marked
est. where used): the sign of HOFFSET on the time axis, that 600 bytes are (max, min) pairs at every
timebase, the unit of :MEMory? samples, where the trigger lies in a :MEMory? record, and the theme=
field of the report (read from fw/decode_ui.c; the build that sends it was not installed yet).

The multimeter's line (`:DECode? M`, parse_dmm_line) follows three replies of the real scope of
2026-12-01 (build 28899978: DC volts with open inputs, twice, resistance with open leads, and scope
mode; they are the examples of tests/test_dmm_query.py) and, for every word and value those three
do not show, the comment at meter_reply in fw/meter.c.

The theme list (`:DECode? T`, parse_theme_list) is read from fw/decode_ui.c theme_report (build
29184522 on); no reply of the real scope to it has been saved here yet.
"""
import json
import math
import re
from dataclasses import dataclass, field
from typing import FrozenSet, Optional, Tuple

from .errors import ScopeLinkError

COUNTS_PER_DIV = 25          # vertical counts per division; also HOFFSET counts per division
COLUMNS = 300                # screen columns
DIVISIONS = 12               # horizontal divisions on the screen


class ParseError(ScopeLinkError, ValueError):
    """A reply did not have the documented layout."""


# The scope's 3-digit texts use p n u m k M G (`0.00pV`, `1.00 V`, `1.00kV`); its sample-rate and depth
# texts write kilo as an upper-case K (`250KSa/s`, `4K`). Both are read.
_SI = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9, None: 1.0}
_QUANTITY = re.compile(r"\s*([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?) ?(?:(min|%|X)|([pnumkKMG])?(Sa/s|Hz|Ohm|V|A|s|F)?)\s*")


def parse_quantity(text):
    """A number as the scope prints it, in base units: `1.0ms`, `1.00 V`, `0.00pV`, `250KSa/s`, `4K`,
    `10X`, `2e-05`, `50%`."""
    m = _QUANTITY.fullmatch(text) if isinstance(text, str) else None
    if not m:
        raise ParseError(f"not a quantity: {text!r}")
    return float(m.group(1)) * _SI[m.group(3)]


# ---- :DATa:WAVe:SCReen:HEAD? ----

@dataclass(frozen=True)
class ChannelInfo:
    name: str
    display: bool
    coupling: str
    probe: str               # `10X`
    scale: float             # volts per division at the probe tip
    offset: int              # zero line, counts from the screen centre (25 per division)
    frequency: float         # Hz, 0 when none


@dataclass(frozen=True)
class TriggerInfo:
    channel: str
    level: Optional[float]   # volts (None if the text could not be read)
    level_text: str
    edge: str
    coupling: str
    sweep: str


@dataclass(frozen=True)
class Head:
    timebase: float          # seconds per division
    hoffset: int             # horizontal offset, counts (25 per division)
    datalen: int             # bytes of a CHx frame: 300 or 600
    sample_rate: float       # samples per second
    acq_mode: str
    depth: int               # 4000 or 8000
    channels: Tuple[ChannelInfo, ...]
    run_status: str          # AUTo TRIG STOP SCAN READy
    model: str
    trigger: TriggerInfo
    raw: dict = field(compare=False, repr=False)


def parse_head(payload):
    """The header JSON (the payload of the framed reply, without its length word)."""
    try:
        if isinstance(payload, (bytes, bytearray)):
            payload = bytes(payload).decode("ascii")
        d = json.loads(payload)
        channels = tuple(ChannelInfo(c["NAME"], str(c["DISPLAY"]).upper() == "ON", c["COUPLING"], c["PROBE"],
                                     parse_quantity(c["SCALE"]), int(c["OFFSET"]), float(c["FREQUENCE"]))
                         for c in d["CHANNEL"])
        if len(channels) != 2:
            raise ParseError(f"{len(channels)} channels in the header")
        items = d["Trig"]["Items"]
        try:
            level = parse_quantity(items["Level"])
        except ParseError:
            level = None
        return Head(timebase=parse_quantity(d["TIMEBASE"]["SCALE"]), hoffset=int(d["TIMEBASE"]["HOFFSET"]),
                    datalen=int(d["SAMPLE"]["DATALEN"]), sample_rate=parse_quantity(d["SAMPLE"]["SAMPLERATE"]),
                    acq_mode=d["SAMPLE"]["TYPE"], depth=int(parse_quantity(d["SAMPLE"]["DEPMEM"])),
                    channels=channels, run_status=d["RUNSTATUS"], model=d["MODEL"],
                    trigger=TriggerInfo(items["Channel"], level, items["Level"], items["Edge"], items["Coupling"],
                                        items["Sweep"]),
                    raw=d)
    except ParseError:
        raise
    except (ValueError, KeyError, TypeError, AttributeError) as e:      # bad JSON, missing field, wrong type
        raise ParseError(f"header: {type(e).__name__}: {e}") from None


# ---- :DATa:WAVe:SCReen:CHx? and :MEMory? ----

@dataclass(frozen=True)
class Waveform:
    channel: int
    t: object                # numpy float64, seconds; 0 = the trigger
    v: object                # numpy float64, volts at the probe tip (the middle of each pair for an envelope)
    v_max: Optional[object]  # envelope only: the upper and lower value of each column
    v_min: Optional[object]
    raw: object              # numpy int8, as received

    @property
    def envelope(self):
        return self.v_max is not None


def _channel(head, channel):
    if isinstance(channel, bool) or channel not in (1, 2):
        raise ParseError(f"channel must be 1 or 2, not {channel!r}")
    return head.channels[channel - 1]


def _volts(counts, info):
    return (counts.astype("float64") - info.offset) * (info.scale / COUNTS_PER_DIV)


def parse_waveform(payload, head, channel, pairs=None):
    """A CHx frame as volts over seconds, scaled with the header that belongs to it.

    300 bytes are 300 samples. 600 bytes are taken as 300 (max, min) pairs, as seen at 20 us/div,
    1 ms/div and 200 ms/div (pass pairs=False for 600 plain samples). Frames of 2026-12-01 (V2.5.1)
    carry data from the first byte on; the 8-10 leading zeros noted on V2.3.0 were not there."""
    import numpy as np
    info = _channel(head, channel)
    if len(payload) not in (COLUMNS, 2 * COLUMNS):
        raise ParseError(f"a screen frame has 300 or 600 bytes, not {len(payload)}")
    raw = np.frombuffer(bytes(payload), dtype=np.int8)
    if pairs is None:
        pairs = len(raw) == 2 * COLUMNS
    n = len(raw) // 2 if pairs else len(raw)
    dt = DIVISIONS * head.timebase / n
    t = (np.arange(n) - n // 2) * dt + head.hoffset * head.timebase / COUNTS_PER_DIV     # sign of HOFFSET: est.
    if not pairs:
        return Waveform(channel, t, _volts(raw, info), None, None, raw)
    v_max, v_min = _volts(raw[0::2], info), _volts(raw[1::2], info)
    return Waveform(channel, t, (v_max + v_min) / 2, v_max, v_min, raw)


def parse_memory(payload, head, channel):
    """:MEMory? samples of CH1 or CH2 as volts; t starts at 0 and steps by 1 / sample rate (est.:
    same counts as the screen data). For :MEMory DIFF convert with the CH1 header values yourself."""
    import numpy as np
    info = _channel(head, channel)
    raw = np.frombuffer(bytes(payload), dtype=np.int8)
    return Waveform(channel, np.arange(len(raw)) / head.sample_rate, _volts(raw, info), None, None, raw)


def parse_memory_both(payload, head):
    """:MEMory? after :MEMory BOTH: CH1, CH2 byte pairs -> (Waveform of CH1, Waveform of CH2), each
    as parse_memory gives it. The two channels of a pair are one sampling instant; a pair read and a
    single-channel read of the same capture do not start at the same sample (NOTES, 2026-12-01).

    The payload must be twice the depth the header gives (or empty): 8000 bytes are pairs at 4K but
    one channel at 8K, and a build from before :MEMory BOTH ignores the word and sends one channel."""
    import numpy as np
    if len(payload) not in (0, 2 * head.depth):
        what = "one channel, not pairs: was :MEMory BOTH taken?" if len(payload) == head.depth else "not this record"
        raise ParseError(f"{len(payload)} bytes with a depth of {head.depth}: CH1, CH2 pairs would be "
                         f"{2 * head.depth} ({what})")
    raw = np.frombuffer(bytes(payload), dtype=np.int8)
    t = np.arange(len(raw) // 2) / head.sample_rate
    return tuple(Waveform(channel, t, _volts(raw[channel - 1::2], _channel(head, channel)), None, None,
                          raw[channel - 1::2]) for channel in (1, 2))


# ---- :MEASurement:CHx:<item>? and :DMM:MEAS? ----

@dataclass(frozen=True)
class Measurement:
    value: float             # base units: V, A, s, Hz. 0.0 also stands for "channel off" and "no signal"
    limit: Optional[str]     # `<` or `>` when the scope shows the value as clipped
    text: str


_MEASUREMENT = re.compile(r"([<>]?)([+-]?\d+\.\d+e[+-]\d+)")


def parse_measurement(text):
    m = _MEASUREMENT.fullmatch(text.strip()) if isinstance(text, str) else None
    if not m:
        raise ParseError(f"not a measurement reply: {text!r}")
    return Measurement(float(m.group(2)), m.group(1) or None, text.strip())


# ---- :DECode? ----

@dataclass(frozen=True)
class DecodeReport:
    safe_mode: bool          # True: the patch is switched off until power-off
    build: Optional[int]     # build= of the first line; None on builds from before it
    fields: dict             # name=value pairs of the first line, as text
    lines: Tuple[str, ...]   # one line per packet / analysis result
    text: str
    ended: bool = False      # the report closed with the line `# end` (builds from 28859066 on)

    def _int(self, name):
        value = self.fields.get(name, "")
        return int(value) if value.isdigit() else None

    @property
    def up_ms(self):
        return self._int("up")

    @property
    def packets(self):
        return self._int("packets")

    @property
    def proto(self):
        return self.fields.get("proto")

    @property
    def status(self):
        """none ok hunting no-levels (a flat line) no-baud no-packet (the line is alive, no two levels)."""
        return self.fields.get("status")

    @property
    def source(self):
        return self.fields.get("src")

    @property
    def hunting(self):
        return {"on": True, "off": False}.get(self.fields.get("hunt"))

    @property
    def theme(self):
        """0 = stock colours, 1 Matrix, 2 Synthwave, 3 Vaporwave, 4 Game Boy (5 Amber, 6 Ice, 7 High contrast,
        8..15 the own slots 1..8 from build 29184522 on); None on builds without it."""
        return self._int("theme")


END_LINE = "# end"           # the last line of a :DECode? report (fw/decode_ui.c decode_report)


def parse_decode_report(text):
    """The :DECode? reply. The first line is `# proto=... build=N` or `# safe mode: ... build=N`; the
    line `# end` closes the report and is no packet line (reports of older builds do not have it)."""
    if isinstance(text, (bytes, bytearray)):
        text = bytes(text).decode("ascii", "replace")
    if not isinstance(text, str):
        raise ParseError(f"not a :DECode? reply: {text!r}")
    # a packet line longer than 240 characters comes in pieces; a piece that starts with '+' continues the line
    # before it (fw/decode_ui.c REP_LINE_MAX): take out the line break in front of the '+', and the '+'
    lines = [ln.strip() for ln in re.sub(r"\r?\n\+", "", text.strip()).splitlines()]
    first = lines[0] if lines else ""
    safe = first.startswith("# safe mode")
    if not (safe or first.startswith("# proto=")):
        raise ParseError(f"not a :DECode? reply: {first[:40]!r}")
    fields = dict(m.groups() for m in re.finditer(r"(?:^|\s)([A-Za-z]+)=(\S*)", first))
    build = fields.get("build", "")
    rest = lines[1:]
    ended = END_LINE in rest
    if ended:
        rest = rest[:rest.index(END_LINE)]
    return DecodeReport(safe, int(build) if build.isdigit() else None, fields, tuple(ln for ln in rest if ln), text,
                        ended)


# ---- :DECode? M ----

DMM_PREFIX = "# dmm"         # the first words of the reply (fw/decode_ui.c meter_report)
# val= is the reading as the screen has it, in the unit of unit= (fw/meter.c meter_reply): its factor to V, A, ohm, F
DMM_UNITS = {"V": 1.0, "mV": 1e-3, "A": 1.0, "mA": 1e-3, "uA": 1e-6, "ohm": 1.0, "kohm": 1e3, "Mohm": 1e6,
             "nF": 1e-9, "uF": 1e-6, "mF": 1e-3}
# min= avg= max= are in the unit of su=, whatever the range was: V, A, ohm or nF
DMM_STAT_UNITS = {"V": 1.0, "A": 1.0, "ohm": 1.0, "nF": 1e-9}
DMM_STAT_BASE = {"V": "V", "A": "A", "ohm": "ohm", "nF": "F"}
# (with a sensor on the scope su= can also be C, F, K - a temperature - or A while the reading is volts: a clamp.
#  Such statistics are not numbers of the reading's quantity and are left out: parse_dmm_line.)
DMM_BASE = {"V": "V", "mV": "V", "A": "A", "mA": "A", "uA": "A", "ohm": "ohm", "kohm": "ohm", "Mohm": "ohm",
            "nF": "F", "uF": "F", "mF": "F"}
_DMM_NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)")
_DMM_FLAG = {"1": True, "0": False}


@dataclass(frozen=True)
class DmmLine:
    """The reply to `:DECode? M`: the multimeter in one line (fw/meter.c meter_reply, fw/decode_ui.c
    meter_report; builds from 28899978 on). Every attribute but `on`, `fields`, `words`, `text` and
    `ended` is None when its word is missing, is `-` (the firmware's "none") or is not in the
    documented form; `fields` has every `name=value` word as text, also names nobody knows.

        # dmm fn=DCV range=2V auto=1 hold=0 rel=0 val=0.0002 unit=V ol=0 seq=33 scr=new n=17
          min=0.000200 avg=0.000241 max=0.000300 su=V q=- log=off rows=0
        # dmm off mode=0                    (not in multimeter mode: 0 the scope, 1 the generator)"""
    on: bool                     # False: `# dmm off`, the scope is not in multimeter mode
    mode: Optional[int]          # with `off`: 0 oscilloscope, 1 generator
    function: Optional[str]      # fn: DCV DCmV ACV ACmV DCA DCmA DCuA ACA ACmA ACuA OHM CAP DIODE CONT
    range: Optional[str]         # as displayed: 200mV 2V .. 1000V (AC 750V), 200mA 2A 10A, 200ohm 2kohm .. 100Mohm,
    #                              20nF .. 20mF; None where the screen shows none (diode, continuity)
    auto: Optional[bool]         # True automatic range, False manual
    hold: Optional[bool]
    rel: Optional[bool]
    value_text: Optional[str]    # val: the reading as the screen shows it (`0.0002`, `-12.34`, `OL`)
    unit: Optional[str]          # its unit with the prefix: V mV A mA uA ohm kohm Mohm nF uF mF
    value: Optional[float]       # the reading in V, A, ohm or F; None for an overload and for what is no number
    overload: Optional[bool]     # ol
    seq: Optional[int]           # readings the meter chip has sent since the start: the same number = the same reading
    screen: Optional[str]        # scr: `new` the meter screen with its numbers, `stock` the stock screen (none)
    count: Optional[int]         # n: readings in minimum / average / maximum (the scope's own statistics)
    minimum: Optional[float]     # in V, A, ohm or F
    average: Optional[float]
    maximum: Optional[float]
    stat_unit: Optional[str]     # su: V A ohm nF, the unit min / avg / max were sent in
    charge: Optional[str]        # q: the charge counted in DC current, as displayed (`12.345mAh`, `1.234Ah`)
    log: Optional[str]           # the scope's own Log to file: off on err (a file error)
    rows: Optional[int]          # rows it has written since it was switched on
    fields: dict = field(compare=False, repr=False, default_factory=dict)
    words: Tuple[str, ...] = ()  # words of the line that are no `name=value` (`off`, and what nobody knows)
    text: str = field(compare=False, repr=False, default="")
    ended: bool = False          # the line `# end` followed

    @property
    def base_unit(self):
        """V, A, ohm or F: what `value` is in; None when the unit is not a known one."""
        return DMM_BASE.get(self.unit)


def _dmm_number(text):
    if not (isinstance(text, str) and _DMM_NUMBER.fullmatch(text)):
        return None
    value = float(text)
    return value if math.isfinite(value) else None


def _dmm_int(text):
    return int(text) if isinstance(text, str) and text.isascii() and text.isdigit() and len(text) <= 18 else None


def parse_dmm_line(text):
    """The `:DECode? M` reply. Raises ParseError when the text is no multimeter line at all (the
    decode report of a build from before the query, the safe-mode line, nothing); for a line that is
    one, whatever its words are, it returns a DmmLine."""
    if isinstance(text, (bytes, bytearray)):
        text = bytes(text).decode("ascii", "replace")
    if not isinstance(text, str):
        raise ParseError(f"not a :DECode? M reply: {text!r}")
    lines = [ln.strip() for ln in text.strip().splitlines()]
    first = lines[0] if lines else ""
    head = first.split()
    if head[:2] != DMM_PREFIX.split():
        raise ParseError(f"not a :DECode? M reply: {first[:40]!r}")
    fields, words = {}, []
    for word in head[2:]:
        name, equals, value = word.partition("=")
        if equals and name:
            fields.setdefault(name, value)
        else:
            words.append(word)

    def said(name):
        value = fields.get(name)
        return None if value in (None, "", "-") else value
    unit, stat_unit = said("unit"), said("su")
    number = _dmm_number(said("val"))
    scale = DMM_STAT_UNITS.get(stat_unit)
    if scale is not None and unit in DMM_BASE and DMM_BASE[unit] != DMM_STAT_BASE[stat_unit]:
        scale = None                    # a sensor's statistics (a clamp's A on a volts reading): not the reading's quantity

    def stat(name):
        value = _dmm_number(said(name))
        return value * scale if value is not None and scale is not None else None
    overload = _DMM_FLAG.get(fields.get("ol"))
    return DmmLine(
        on="off" not in words, mode=_dmm_int(said("mode")), function=said("fn"), range=said("range"),
        auto=_DMM_FLAG.get(fields.get("auto")), hold=_DMM_FLAG.get(fields.get("hold")), rel=_DMM_FLAG.get(fields.get("rel")),
        value_text=said("val"), unit=unit,
        value=number * DMM_UNITS[unit] if number is not None and unit in DMM_UNITS and not overload else None,
        overload=overload, seq=_dmm_int(said("seq")), screen=said("scr"), count=_dmm_int(said("n")),
        minimum=stat("min"), average=stat("avg"), maximum=stat("max"), stat_unit=stat_unit, charge=said("q"),
        log=said("log"), rows=_dmm_int(said("rows")), fields=fields, words=tuple(words), text=text,
        ended=END_LINE in lines[1:])


# ---- :DECode? L ----

LOG_PREFIX = "# log"         # the first words of the reply (fw/decode_ui.c plog_report)
LOG_BAD = ("framing", "checksum")                 # the results the scope counts as bad (fw/packets.c plog_result)
_LOG_HEAD = re.compile(r"# log packets=(\d+) bad=(\d+) kept=(\d+) sent=(\d+)")
_LOG_ROW = re.compile(r"(\d+) (\d+\.\d{3}) (ok|checksum|cut|framing:\d+|unsure:\d+) (\S.*)")


@dataclass(frozen=True)
class LogPacket:
    """One line of the scope's packet log."""
    number: int                  # the packet's running number since the log was cleared (after 65535 comes 0)
    seconds: float               # when its capture was decoded, since the log was cleared
    result: str                  # ok, framing, checksum, cut, unsure
    count: Optional[int]         # framing: the bytes with a framing error; unsure: the uncertain bytes; else None
    text: str                    # the row of the scope's list: "DMX 512 slots, start 00"

    @property
    def bad(self):
        return self.result in LOG_BAD


@dataclass(frozen=True)
class PacketLog:
    """The reply to `:DECode? L`: the scope's packet log (builds from 28915367 on)."""
    packets: int                 # logged since the log was cleared
    bad: int                     # ... of them with framing errors or a wrong checksum
    kept: int                    # in the scope's ring (at most 128)
    sent: int                    # lines of this reply: the newest that fit
    rows: Tuple[LogPacket, ...]  # oldest first
    text: str = field(default="", repr=False, compare=False)


def parse_packet_log(text):
    """The `:DECode? L` reply. Raises ParseError for anything that is not a whole packet log: the
    decode report of a build from before the query, the safe-mode line, a reply without its `# end`
    line or with fewer lines than its first line counts."""
    if isinstance(text, (bytes, bytearray)):
        text = bytes(text).decode("ascii", "replace")
    if not isinstance(text, str):
        raise ParseError(f"not a :DECode? L reply: {text!r}")
    lines = [ln.strip() for ln in text.strip().splitlines()]
    head = _LOG_HEAD.fullmatch(lines[0]) if lines else None
    if not head:
        raise ParseError(f"not a :DECode? L reply: {(lines[0] if lines else '')[:40]!r}")
    if END_LINE not in lines[1:]:
        raise ParseError("the packet log has no `# end` line: the reply was cut short")
    packets, bad, kept, sent = (int(n) for n in head.groups())
    rows = []
    for line in lines[1:lines.index(END_LINE, 1)]:
        m = _LOG_ROW.fullmatch(line)
        if not m:
            raise ParseError(f"not a line of the packet log: {line[:60]!r}")
        result, colon, count = m.group(3).partition(":")
        rows.append(LogPacket(int(m.group(1)), float(m.group(2)), result, int(count) if colon else None, m.group(4)))
    if len(rows) != sent:
        raise ParseError(f"the packet log says sent={sent} and has {len(rows)} lines")
    return PacketLog(packets, bad, kept, sent, tuple(rows), text)


# ---- :DECode? T ----

THEMES_PREFIX = "# themes"   # the first words of the reply (fw/decode_ui.c theme_report)
OWN_SLOTS = 8
THEME_NUMBERS = 16           # 0..7 built in, 8..15 the own slots 1..8
_THEMES_HEAD = re.compile(r"# themes cur=(\d{1,2})")
_OWN_EMPTY = re.compile(r"# own ([1-8]) used=0")
_OWN_USED = re.compile(r"# own ([1-8]) used=1 c=((?:[0-9A-Fa-f]{4},){12}[0-9A-Fa-f]{4}) name=(.*)")


@dataclass(frozen=True)
class OwnTheme:
    """One own theme slot of the scope, as `:DECode? T` reports it."""
    slot: int                    # 1..8 (theme number slot + 7)
    used: bool                   # False: the slot holds no theme
    colours: Tuple[int, ...] = ()    # palette entries 3..15 as RGB565; () when the slot holds none
    name: str = ""               # as the scope keeps it, up to 15 characters (blanks too); "" when empty


@dataclass(frozen=True)
class ThemeList:
    """The reply to `:DECode? T`: the chosen theme and the eight own slots (builds from 29184522 on).

        # themes cur=9
        # own 1 used=0
        # own 2 used=1 c=3A0C,10A3,FF20,6E3E,07E0,CE9B,F8E0,4A69,2187,7431,FBE4,17DE,B9F7 name=Night 2
        ... (slots 3 to 8)
        # end"""
    current: int                 # 0..15: 0..7 the built-in themes, 8..15 the own slots 1..8
    slots: Tuple[OwnTheme, ...]  # all eight, slot 1 first
    text: str = field(default="", repr=False, compare=False)

    def slot(self, number):
        """Own slot 1..8."""
        return self.slots[number - 1]


def parse_theme_list(text):
    """The `:DECode? T` reply. Raises ParseError for anything that is not the whole list: the decode
    report of a build from before the query, the safe-mode line, a reply cut short (no `# end`, a
    slot missing or out of order), a colour that is not four hex digits. The name is what follows
    `name=` to the end of its line, blanks included."""
    if isinstance(text, (bytes, bytearray)):
        text = bytes(text).decode("ascii", "replace")
    if not isinstance(text, str):
        raise ParseError(f"not a :DECode? T reply: {text!r}")
    lines = text.replace("\r\n", "\n").split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    head = _THEMES_HEAD.fullmatch(lines[0].strip()) if lines else None
    if not head:
        raise ParseError(f"not a :DECode? T reply: {(lines[0] if lines else '')[:40]!r}")
    current = int(head.group(1))
    if current >= THEME_NUMBERS:
        raise ParseError(f"cur={current} is no theme number (0..{THEME_NUMBERS - 1})")
    if len(lines) != OWN_SLOTS + 2 or lines[-1].strip() != END_LINE:
        raise ParseError(f"the theme list has {len(lines)} lines, not a head, {OWN_SLOTS} slots and `# end`")
    slots = []
    for number, line in enumerate(lines[1:1 + OWN_SLOTS], 1):
        empty, used = _OWN_EMPTY.fullmatch(line.strip()), _OWN_USED.fullmatch(line)
        found = empty or used
        if not found or int(found.group(1)) != number:
            raise ParseError(f"not slot {number} of the theme list: {line[:60]!r}")
        if empty:
            slots.append(OwnTheme(number, False))
        else:
            slots.append(OwnTheme(number, True, tuple(int(v, 16) for v in used.group(2).split(",")), used.group(3)))
    return ThemeList(current, tuple(slots), text)


# ---- :DECode? C ----

CAPS_BUILD = 29350435        # the first build that answers `:DECode? C` (and `:DECode? R`); an older one sends its report
CAPS_PREFIX = "# caps"       # the first words of the reply (fw/decode_ui.c caps_report)


@dataclass(frozen=True)
class Caps:
    """The reply to `:DECode? C`: what this build has (builds from CAPS_BUILD on). One line, then `# end`:

        # caps build=29350435 model=HDS2202S_LS modes=DMX,UART,...,Pulse fft=Hann,Rect,Blackman queries=C,L,M,R,S,T
          has=strips,lane,plog,themes,sensors,scope,meter,hv,keypad,guard,glitch,dmxtimes,lowrate,rows

    A word that is missing is empty here (None for the build); names nobody knows are kept: a later build adds them."""
    build: Optional[int]
    model: str                   # as the report names it (`HDS2202S_LS`)
    modes: Tuple[str, ...]       # the Mode row's choices, in the order of `:DECode PROTO`
    fft: Tuple[str, ...]         # the FFT's windows, in the order of `:DECode OPT`
    queries: Tuple[str, ...]     # the letters `:DECode?` answers
    has: FrozenSet[str]          # what the build can do (docs/SCPI.md lists the names)
    fields: dict = field(compare=False, repr=False, default_factory=dict)   # every `name=value` word, as text
    text: str = field(compare=False, repr=False, default="")
    ended: bool = False          # the line `# end` followed


def parse_caps(text):
    """The `:DECode? C` reply, or None when it is none: the report of a build from before the query (`# proto=...`),
    the safe-mode line, nothing. ParseError only for what is not text at all."""
    if isinstance(text, (bytes, bytearray)):
        text = bytes(text).decode("ascii", "replace")
    if not isinstance(text, str):
        raise ParseError(f"not a :DECode? C reply: {text!r}")
    lines = [ln.strip() for ln in text.strip().splitlines()]
    words = lines[0].split() if lines else []
    if words[:2] != CAPS_PREFIX.split():
        return None
    fields = {}
    for word in words[2:]:
        name, equals, value = word.partition("=")
        if equals and name:
            fields.setdefault(name, value)

    def listed(name):
        return tuple(v for v in fields.get(name, "").split(",") if v)
    build = fields.get("build", "")
    return Caps(int(build) if build.isascii() and build.isdigit() else None, fields.get("model", ""), listed("modes"),
                listed("fft"), listed("queries"), frozenset(listed("has")), fields, text, END_LINE in lines[1:])


# ---- :DECode? R <list> ----

ROWS_PREFIX, LISTS_PREFIX = "# rows", "# lists"   # the first words of the replies (fw/decode_ui.c rows_report)
_ROWS_HEAD = re.compile(r"# rows list=(\S+) n=(\d{1,4})(?: ch=([12]))? title=(.*)")


@dataclass(frozen=True)
class MenuRow:
    """One row of a list menu as the scope shows it."""
    index: int                   # 0, 1, ... from the top
    label: str                   # as shown; a row that belongs to the one above it starts with two blanks
    value: str                   # as shown: `on` / `off` for a switch, `>` for a row that opens or does something,
    #                              `deg` for the degree ring (`130 degC`); may be empty
    grey: bool                   # the row does not apply now: the scope draws it dim


@dataclass(frozen=True)
class MenuRows:
    """The reply to `:DECode? R <list>`: a list menu's rows (builds from 29350435 on).

        # rows list=TRIGGER n=7 title=TRIGGER
        0|Level|0.00pV
        ...
        6|Force trigger|>|grey
        # end"""
    name: str                    # the list: TRIGGER CH HORIZONTAL MEASURE ITEMS MULTIMETER SAVE REFERENCES SYSTEM ABOUT
    #                              DECODE METER
    ch: Optional[int]            # CH and ITEMS: the channel whose list it is (the one selected on the scope); else None
    title: str                   # the list's title as the scope shows it (may hold blanks: `ITEMS CH1`)
    rows: Tuple[MenuRow, ...]
    text: str = field(default="", repr=False, compare=False)

    def value(self, label):
        """The value of the first row with this label (as shown, blanks included), or None."""
        return next((row.value for row in self.rows if row.label == label), None)


def parse_rows(text):
    """The `:DECode? R <list>` reply. Raises ParseError for anything that is not one list's rows, whole: the
    `# lists` reply (no list, or one the scope does not offer: parse_list_names), the report of a build from before
    the query, a reply cut short (no `# end`, fewer rows than n), a row that is not `<n>|<label>|<value>[|grey]`.
    A label keeps its leading blanks."""
    if isinstance(text, (bytes, bytearray)):
        text = bytes(text).decode("ascii", "replace")
    if not isinstance(text, str):
        raise ParseError(f"not a :DECode? R reply: {text!r}")
    lines = [ln.rstrip("\r") for ln in text.replace("\r\n", "\n").split("\n")]
    while lines and not lines[-1].strip():
        lines.pop()
    head = _ROWS_HEAD.fullmatch(lines[0].strip()) if lines else None
    if not head:
        raise ParseError(f"not a :DECode? R reply: {(lines[0] if lines else '')[:40]!r}")
    name, count, ch, title = head.group(1), int(head.group(2)), head.group(3), head.group(4)
    if len(lines) != count + 2 or lines[-1].strip() != END_LINE:
        raise ParseError(f"the list {name} says n={count} and has {len(lines) - 2} lines between its head and "
                         f"`# end`, or no `# end`")
    rows = []
    for index, line in enumerate(lines[1:-1]):
        parts = line.split("|")              # (the scope writes a `|` inside a label or value as `/`)
        if len(parts) not in (3, 4) or parts[0] != str(index) or (len(parts) == 4 and parts[3] != "grey"):
            raise ParseError(f"not row {index} of the list {name}: {line[:60]!r}")
        rows.append(MenuRow(index, parts[1], parts[2], len(parts) == 4))
    return MenuRows(name, int(ch) if ch else None, title, tuple(rows), text)


def parse_list_names(text):
    """The names of the lists in the `# lists ...` reply (to `:DECode? R` alone, or to a list the scope does not
    offer), or None for any other text."""
    if isinstance(text, (bytes, bytearray)):
        text = bytes(text).decode("ascii", "replace")
    if not isinstance(text, str):
        return None
    lines = text.strip().splitlines()
    words = lines[0].split() if lines else []
    if words[:2] != LISTS_PREFIX.split():
        return None
    return tuple(words[2:])
