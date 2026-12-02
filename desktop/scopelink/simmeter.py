"""The multimeter of the simulated scope: function, range, auto / manual, REL, HOLD and overload.

Written from analysis/device/dmm_and_generator.md part 1 (functions and frame fields 1.3, ranges
and overload 1.5, keys 1.6, the :DMM tree 1.7) and scpi.md 3.9, with the reply texts read from the
firmware image (the range labels at 0x080484C0.., the unit texts at 0x08047690). Its state is the
dict `scope.s["dmm"]`; what is on its input comes from `scope.dmm_input(function, t)`: volts,
amperes, ohms or farads for the function selected, `math.inf` for an open circuit.

What the real meter does and this one repeats:
  - the chip ranges by itself (auto) until the RANGE key makes the range manual; AUTO goes back.
    From auto the first RANGE press lands on the lowest range, as the firmware's own range
    sequences assume (marked inferred in the write-up); every further press is one range up, and
    from the highest back to the lowest;
  - the mV function has the one range 200 mV, the mA function 200 mA, the A function reports 10 A;
  - overload ("OL" on the screen): more counts than the range holds, more than 1000 V DC, 750 V AC,
    11 A or 110 Mohm. `:DMM:MEAS?` runs the text on the screen through atof, so an overload reads
    `0.0000e+00`, exactly as a reading of zero does;
  - `:DMM:MEAS?` prints the reading in V, A, ohm or F with `%.04e`: the digits of the display;
  - `:DMM:RANGe?` and `:DMM:AUTo?` return the range label (`200mV`, `2k` and the ohm sign as two
    UTF-8 bytes, one blank for diode and continuity); neither says whether the range is automatic;
  - `:DMM:REL?` returns `OFF` or the reference with its unit (`1.2345 V`);
  - `:DMM:HOLD` freezes the scope's display only: `:DMM:MEAS?` goes on. The Run/Stop key holds the
    chip as well, and then the reading stands still;
  - `:DMM:RANGe V` in a current function switches A to mA (the fall-through in the setter).

Simplified: the chip settles at once after a change of function, capacitance has no zero offset,
and a new frame is there every `scope.dmm_frame` seconds (0: with every command).

The patch's side (fw/meter.c), for its `:DECode? M` line: `seq` counts the frames of the chip while
the scope is a multimeter, from 0 at every start; and with the meter screen (`screen_new`, the
default; False is "Meter screen = Stock") every frame is a sample of the statistics as mm_sample
takes it: MIN / AVG / MAX / n in whole nV, nA, mOhm or 0.1 pF, begun again when the function, the
input or REL changes, the first two readings after that left out, an overload and a held frame
never counted, and in DC current the charge between readings at most 2 s apart. The frames are
taken when a command arrives (`advance`), each at its own time, so the numbers are those of a main
loop that never stood still. `reply_words()` gives the words of the line as meter_reply does.
"""
import math
import time

OHM = "Ω"                                  # sent as the two bytes CE A9
NAMES = {1: "AC", 2: "DC", 3: "DIODe", 4: "CAPacitance", 5: "RESistance", 6: "AC", 7: "DC", 8: "CONTinuity"}
CONF_WORDS = ("RESistance", "DIODe", "CONTinuity", "CAPacitance")
CONF_FUNC = (5, 3, 8, 4)
INPUT = {1: 0.0, 2: 1.2345, 3: 0.612, 4: 4.7e-8, 5: 9980.0, 6: 0.0, 7: 0.0123, 8: 0.5}     # the steady default input
# family -> ranges: (label, full scale, one count, printf format of the screen, screen unit per base unit, unit text)
RANGES = {
    "V": (("2V", 2.0, 1e-4, "%06.4f", 1.0, " V"), ("20V", 20.0, 1e-3, "%06.3f", 1.0, " V"),
          ("200V", 200.0, 1e-2, "%06.2f", 1.0, " V"), ("1000V", 2000.0, 1e-1, "%06.1f", 1.0, " V")),
    "mV": (("200mV", 0.2, 1e-5, "%06.2f", 1e3, " mV"),),
    "A": (("10A", 20.0, 1e-3, "%06.3f", 1.0, " A"),),
    "mA": (("200mA", 0.2, 1e-5, "%06.2f", 1e3, " mA"),),
    "R": (("200" + OHM, 200.0, 1e-2, "%06.2f", 1.0, " " + OHM), ("2k" + OHM, 2e3, 1e-1, "%06.4f", 1e-3, " k" + OHM),
          ("20k" + OHM, 2e4, 1.0, "%06.3f", 1e-3, " k" + OHM), ("200k" + OHM, 2e5, 10.0, "%06.2f", 1e-3, " k" + OHM),
          ("2M" + OHM, 2e6, 100.0, "%06.4f", 1e-6, " M" + OHM), ("20M" + OHM, 2e7, 1e3, "%06.3f", 1e-6, " M" + OHM),
          ("100M" + OHM, 2e8, 1e4, "%06.2f", 1e-6, " M" + OHM)),
    "CONT": ((" ", 200.0, 1e-2, "%06.2f", 1.0, " " + OHM),),
    "DIODE": ((" ", 2.0, 1e-4, "%6.4f", 1.0, " V"),),
    "CAP": (("20nF", 2e-8, 1e-12, "%06.3f", 1e9, " nF"), ("200nF", 2e-7, 1e-11, "%06.2f", 1e9, " nF"),
            ("2uF", 2e-6, 1e-10, "%06.4f", 1e6, " uF"), ("20uF", 2e-5, 1e-9, "%06.3f", 1e6, " uF"),
            ("200uF", 2e-4, 1e-8, "%06.2f", 1e6, " uF"), ("2mF", 2e-3, 1e-7, "%06.4f", 1e3, " mF")),
}
LIMIT = {1: 750.0, 2: 1000.0, 6: 11.0, 7: 11.0, 5: 110e6}       # beyond these the screen says OL whatever the counts
# fw/meter.c, the statistics of the meter screen: per quantity (V, A, ohm, F) the counts per unit (nV, nA, mOhm,
# 0.1 pF), what min / avg / max are divided by for the line, their decimals there, and the unit they are sent in
STAT = {"V": (10 ** 9, 1000, 6, "V"), "A": (10 ** 9, 1000, 6, "A"), "R": (10 ** 3, 1, 3, "ohm"), "F": (10 ** 13, 1, 4, "nF")}
SETTLE = 2                                  # readings left out after a new function (MM_SETTLE)
CHARGE_GAP = 2.0                            # seconds: two readings further apart are not joined (MM_GAP_MS)
CATCH_UP = 6000                             # frames worked through after a long silence; older ones are only counted
FN_VOLT = {(1, 0): "ACmV", (1, 1): "ACV", (2, 0): "DCmV", (2, 1): "DCV"}                # (function, VSEL)
FN_AMP = {0: "uA", 1: "mA", 2: "A"}                                                     # ASEL
FN_OTHER = {3: "DIODE", 4: "CAP", 5: "OHM", 8: "CONT"}
MODE_NUMBER = {"OSC": 0, "AG": 1, "DMM": 2}  # FW_MODE


def defaults():
    return dict(func=2, vsel=1, asel=2, auto=True, range=0, rel=False, ref=0.0, ref_text="", hold="OFF", frozen=None)


def _trunc(a, b):
    """a / b toward zero, as the firmware's 64-bit division."""
    return abs(a) // b * (-1 if a < 0 else 1)


def _put_dec(m, decimals):
    """mm_put_dec: the integer m with its last `decimals` digits behind the point."""
    digits = str(abs(m)).rjust(decimals + 1, "0")
    return ("-" if m < 0 else "") + (digits[:-decimals] + "." + digits[-decimals:] if decimals else digits)


def charge_text(na_ms):
    """mm_put_charge: nA x ms as `12.345mAh` below 100 mAh, `123.45mAh` below 1000 mAh, then `1.234Ah`."""
    uah = _trunc(na_ms, 3_600_000_000)
    if abs(uah) < 100_000:
        return _put_dec(uah, 3) + "mAh"
    if abs(uah) < 1_000_000:
        return _put_dec(_trunc(uah, 10), 2) + "mAh"
    return _put_dec(_trunc(uah, 1000), 3) + "Ah"


def blank_zeros(text):
    """mm_blank_zeros: `012.34` -> `12.34`, `000.03` -> `0.03`."""
    sign, digits = ("-", text[1:]) if text.startswith("-") else ("", text)
    while len(digits) > 1 and digits[0] == "0" and digits[1].isdigit():
        digits = digits[1:]
    return sign + digits


class SimMeter:
    def __init__(self, scope):
        self.scope = scope
        self.screen_new = True              # "Meter screen" = New: the patch's screen, with its statistics
        self.restart()

    def restart(self):
        """The scope starts: no reading counted yet, the meter screen's numbers begin from nothing."""
        self.seq = 0                        # frames of the chip taken in multimeter mode since the start
        self._frame = None                  # the number of the last frame taken, while frames come by the clock
        self.block = None                   # the meter screen's statistics (fw/meter.c MM); made with the first frame
        self.snap = None                    # what the meter screen shows: (number text, unit, overload), frozen in HOLD

    @property
    def d(self):
        return self.scope.s["dmm"]

    # ---- what is measured ----

    def family(self):
        d = self.d
        if d["func"] in (1, 2):
            return "V" if d["vsel"] else "mV"
        if d["func"] in (6, 7):
            return "A" if d["asel"] == 2 else "mA"
        return {5: "R", 8: "CONT", 3: "DIODE", 4: "CAP"}[d["func"]]

    def _ranges(self):
        return RANGES[self.family()]

    def _input(self, t=None):
        """What is on the input at the time of the chip's latest frame, or of the frame taken at t."""
        scope = self.scope
        if t is None:
            t = time.perf_counter() - scope._t0
            if scope.dmm_frame:
                t = math.floor(t / scope.dmm_frame) * scope.dmm_frame
        source = scope.dmm_input
        return float(source(self.d["func"], t)) if source is not None else INPUT[self.d["func"]]

    def _measure(self, t=None):
        """(counts-quantised value or None for overload) of the input, the range following in auto."""
        d, ranges = self.d, self._ranges()
        value = self._input(t)
        if d["auto"] or self.family() == "CAP":                 # capacitance always ranges by itself
            d["range"] = next((k for k, r in enumerate(ranges) if abs(value) < r[1]), len(ranges) - 1)
        d["range"] = min(d["range"], len(ranges) - 1)
        label, full, count, fmt, scale, unit = ranges[d["range"]]
        limit = LIMIT.get(d["func"])
        if not math.isfinite(value) or abs(value) >= full or (limit is not None and abs(value) > limit):
            return None
        return round(value / count) * count

    def reading(self, t=None):
        """The value on the screen in base units, or None for OL. A held chip repeats its last frame."""
        d = self.d
        if d["frozen"] is not None:
            return d["frozen"][0]
        value = self._measure(t)
        if value is not None and d["rel"]:
            count = self._ranges()[d["range"]][2]
            value = round((value - d["ref"]) / count) * count
        return value

    # ---- the patch: the chip's frames counted, the meter screen's numbers, the line for the PC ----

    def _quantity(self):
        """V, A, R or F: what the function measures in (mm_fbase; the diode in volts, continuity in ohms)."""
        func = self.d["func"]
        return "A" if func in (6, 7) else "R" if func in (5, 8) else "F" if func == 4 else "V"

    def _shown(self, value, blank=True):
        """(number text, unit, overload) of a reading for the line: `12.34`, `mV`. blank: as the meter
        screen shows it, its leading zeros blanked; else the stock firmware's own text (`012.34`)."""
        if value is None:
            return "OL", "-", True                                  # (the unit is blank beside OL)
        label, full, count, fmt, scale, unit = self._ranges()[self.d["range"]]
        digits = (fmt % abs(value * scale)).strip()
        text = ("-" if value < 0 else "") + (blank_zeros(digits) if blank else digits)
        return text, unit.strip().replace(OHM, "ohm"), False

    def advance(self):
        """Time has passed (a command came): take the frames the chip has sent since the last look.
        Only in multimeter mode; what it sent while the scope was something else is not counted."""
        scope = self.scope
        if scope.s["mode"] != "DMM":
            self._frame = None
            return
        now = time.perf_counter() - scope._t0
        if not scope.dmm_frame:
            self._frame = None
            times, skipped = [now], 0                               # a new frame with every command
        else:
            k = math.floor(now / scope.dmm_frame)
            last = k - 1 if self._frame is None or self._frame > k else self._frame
            first = max(last + 1, k - CATCH_UP + 1)
            times, skipped = [j * scope.dmm_frame for j in range(first, k + 1)], first - last - 1
            self._frame = k
        self.seq += skipped
        for t in times:
            self.seq += 1
            if self.screen_new:
                self._sample(t)

    def _sample(self, t):
        """mm_sample and the end of meter_tick for the frame taken at t."""
        d = self.d
        func = d["func"]
        sub = (d["vsel"] if func in (1, 2) else d["asel"] if func in (6, 7) else 0, bool(d["rel"]))
        b = self.block
        if b is None or (b["func"], b["sub"]) != (func, sub):       # another quantity: the numbers begin again
            b = self.block = dict(func=func, sub=sub, skip=SETTLE, n=0, min=0, max=0, sum=0, charge=0, last=0,
                                  last_t=0.0, last_ok=False)
        if d["hold"] == "ON":                                       # nothing is counted, the reading stands
            b["last_ok"] = False
            if self.snap is None:
                self.snap = self._shown(self.reading(t))
            return
        value = self.reading(t)
        self.snap = self._shown(value)
        if value is None:
            b["last_ok"] = False
            return
        if b["skip"]:
            b["skip"] -= 1
            return
        v = int(round(value * STAT[self._quantity()][0]))
        if not b["n"]:
            b["min"] = b["max"] = v
            b["sum"] = 0
        b["min"], b["max"] = min(b["min"], v), max(b["max"], v)
        b["sum"] += v
        b["n"] += 1
        if func == 7 and b["last_ok"] and 0 <= t - b["last_t"] <= CHARGE_GAP:
            b["charge"] += _trunc((b["last"] + v) * int(round((t - b["last_t"]) * 1000)), 2)
        b["last"], b["last_t"], b["last_ok"] = v, t, True

    def reply_words(self):
        """The words of the `:DECode? M` line (meter_reply): `fn=DCV`, `range=2V`, ..., `q=-`; outside
        multimeter mode `off` and `mode=<n>`."""
        scope, d = self.scope, self.d
        if scope.s["mode"] != "DMM":
            return ["off", "mode=%d" % MODE_NUMBER.get(scope.s["mode"], 0)]
        func, ours = d["func"], self.screen_new
        if func in (1, 2):
            fn = FN_VOLT[(func, 1 if d["vsel"] == 1 else 0)]
        elif func in (6, 7):
            fn = ("AC" if func == 6 else "DC") + FN_AMP.get(d["asel"], "A")
        else:
            fn = FN_OTHER.get(func, "DMM")
        if ours and self.snap is not None:                          # the meter screen: its own text, frozen in HOLD
            text, unit, overload = self.snap
        else:                                                       # the stock screen: the firmware's text as it is now
            text, unit, overload = self._shown(self.reading(), blank=ours)
        label = "-" if func in (3, 8) else self.range_text().replace(OHM, "ohm")
        b = self.block if ours else None
        have = b is not None and b["n"] > 0
        if have:
            scale, divide, decimals, su = STAT[self._quantity()]
            numbers = [_put_dec(_trunc(v, divide), decimals) for v in (b["min"], _trunc(b["sum"], b["n"]), b["max"])]
        else:
            numbers, su = ["-", "-", "-"], "-"
        charge = charge_text(b["charge"]) if b is not None and func == 7 else "-"
        return ["fn=" + fn, "range=" + label, "auto=%d" % bool(d["auto"]), "hold=%d" % (d["hold"] == "ON"),
                "rel=%d" % bool(d["rel"]), "val=" + text, "unit=" + unit, "ol=%d" % overload, "seq=%d" % self.seq,
                "scr=" + ("new" if ours else "stock"), "n=%d" % (b["n"] if b is not None else 0), "min=" + numbers[0],
                "avg=" + numbers[1], "max=" + numbers[2], "su=" + su, "q=" + charge]

    def meas(self):
        """:DMM:MEAS? - atof of the screen text, scaled to base units, `%.04e`. OL reads as zero."""
        value = self.reading()
        return "%.4e" % (0.0 if value is None else value + 0.0)

    def screen_text(self, value=None, absolute=False):
        """The reading as the screen shows it, with its unit: `1.2345 V`, `OL`."""
        if not absolute:
            value = self.reading()
        if value is None:
            return "OL"
        label, full, count, fmt, scale, unit = self._ranges()[self.d["range"]]
        return ("-" if value < 0 else "") + fmt % abs(value * scale) + unit

    def range_text(self):
        d = self.d
        self._measure()                                         # an auto range follows the input
        label = self._ranges()[d["range"]][0]
        return "750V" if label == "1000V" and d["func"] == 1 else label

    # ---- the chip's keys ----

    def key_range(self):
        d = self.d
        if self.family() in ("mV", "mA", "A", "CONT", "DIODE", "CAP"):
            return                                              # one range, or always automatic
        if d["auto"]:
            d["auto"], d["range"] = False, 0
        else:
            d["range"] = (d["range"] + 1) % len(self._ranges())

    def key_auto(self):
        self.d["auto"] = True

    def key_rel(self):
        d = self.d
        if d["rel"]:
            d["rel"] = False
            return
        value = self._measure()
        if value is None:
            return                                              # nothing to refer to
        d.update(rel=True, ref=value, ref_text=self.screen_text(value, absolute=True))

    def key_hold(self):
        """Run/Stop: the chip holds its frame and the display freezes."""
        d = self.d
        if d["frozen"] is None:
            d["frozen"], d["hold"] = (self.reading(),), "ON"
        else:
            d["frozen"], d["hold"] = None, "OFF"

    def leave(self):
        """The Mode key takes REL off before it leaves the multimeter (0x0803DB70); :MODe does not."""
        self.d["rel"] = False

    def _function(self, func):
        d = self.d
        if d["func"] != func:
            d.update(func=func, auto=True, range=0, rel=False, frozen=None)

    # ---- the :DMM tree ----

    def conf(self, arg, keyword):
        i = keyword(arg, CONF_WORDS)
        if i < 0:
            return 3
        self._function(CONF_FUNC[i])
        return 0

    def conf_query(self):
        return NAMES[self.d["func"]] if self.d["func"] in (3, 4, 5, 8) else "error"

    def acdc(self, dc, ac, sel, first):
        """Setter and query of :DMM:CONFigure:VOLTage / :CURRent. Coming from another function the V
        (or A) input is taken; within the function only DC and AC change."""
        def setter(arg, keyword):
            i = keyword(arg, ("DC", "AC"))
            if i < 0:
                return 3
            d = self.d
            if d["func"] not in (dc, ac):
                d[sel] = first
            self._function((dc, ac)[i])
            return 0
        return setter, lambda: {dc: "DC", ac: "AC"}.get(self.d["func"], "error")

    def rel_set(self, arg, keyword):
        i = keyword(arg, ("ON", "OFF"))
        if i < 0:
            return 3
        if (i == 0) != self.d["rel"]:
            self.key_rel()
        return 0

    def rel_query(self):
        return self.d["ref_text"] if self.d["rel"] else "OFF"

    def auto_set(self, arg, keyword):
        if keyword(arg, ("ON", "OFF")) != 0:
            return 3
        self.key_auto()
        return 0

    def _input_swap(self, word):
        """MV / V / MA / A as the setter's switch does them, its fall-through included."""
        d = self.d
        status = 0
        if word == "MV":
            if d["func"] in (1, 2):
                if d["vsel"] == 1:
                    d.update(vsel=0, auto=True, range=0, rel=False)
            else:
                status = 3
        if word == "V":
            if d["func"] in (1, 2):
                if d["vsel"] == 0:
                    d.update(vsel=1, auto=True, range=0, rel=False)
            else:
                status = 3
        if word in ("V", "MA"):                                 # case 2 falls into case 3
            if d["func"] in (6, 7):
                if d["asel"] == 2:
                    d.update(asel=1, auto=True, range=0, rel=False)
            else:
                status = 3
        if word == "A":                                         # case 4 falls into the error return
            if d["func"] in (6, 7) and d["asel"] != 2:
                d.update(asel=2, auto=True, range=0, rel=False)
            status = 3
        return status

    def range_set(self, arg, keyword):
        d = self.d
        for name, func, sel, value, presses in (("200mV", 2, "vsel", 0, 0), ("2V", 2, "vsel", 1, 1), ("20V", 2, "vsel", 1, 2),
                                                ("200V", 2, "vsel", 1, 3), ("1000V", 2, "vsel", 1, 4),
                                                ("200mA", 7, "asel", 1, 0), ("10A", 7, "asel", 2, 0)):
            if name in arg:                                     # strstr, in this order
                if d["func"] not in ((1, 2) if sel == "vsel" else (6, 7)):
                    self._function(func)
                d.update({sel: value}, auto=True, range=0)
                for _ in range(presses):
                    self.key_range()
                return 0
        i = keyword(arg, ("ON", "MV", "V", "MA", "A"))
        if i < 0:
            return 3
        if i == 0:
            self.key_range()
            return 0
        return self._input_swap(("ON", "MV", "V", "MA", "A")[i])
