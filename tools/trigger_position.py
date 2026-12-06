#!/usr/bin/env python3
"""Where the trigger is in the capture record, measured with the scope's own generator (item 10 of
analysis/openosc_2026-12-06/README.md: the time from the trigger for each decoded packet needs it).

    desktop\\.venv\\Scripts\\python tools\\trigger_position.py [--depths 4K 8K] [--tbs 500us ...] [--hoffs 0 2 -2]
        [--log FILE]
    (tools\\test_trigger_position.py tests the parts that need no scope)

Needs: OpenHDS build 29362076 or newer (`:DECode GEN L`), CH1 wired to the generator output (Gen Out), the WinUSB
driver of tools/scope_usb.py.

The generator plays one pulse per period (the first 256 of the table's 8,192 samples high, the rest low) at a period
of 100 divisions of the time base, so every record holds exactly one rising edge: the one the scope triggered on.
For each memory depth, time base and horizontal offset: one single-shot capture (rising edge, CH1, 0 V), the whole
record read over USB as pairs (`:MEMory BOTH`, `:MEMory?`: the pair read is the true record, analysis/NOTES.md), and
the index of the rising edge printed with n and the sample rate. At the end, per depth and time base, the index at
offset 0 relative to n/2 and the samples per division of offset (a straight line through the offsets).

What it changes on the scope, and puts back at the end (also after an error or Ctrl+C):
- Screen memory: Strips (switched on if it is not, and left on); scope mode (`:MODe OSC`), CH1 200 mV/div at offset
  0, the memory depth, time base and horizontal offset of each case, the trigger (CH1, rising edge, level 0 V, DC,
  sweep Single), `:MEMory BOTH` for the read (then the decoder's source again, as `:DECode?` named it);
- the generator: its output on (`:CHANnel ON`) and its table (the pulse), then `:DECode GEN OFF` (its own waveform
  again) and the output as it was. Amplitude, offset and waveform settings of the generator are not changed.
Never sent: `:FUNCtion <name>` and everything on the do-not-send list. Nothing is written to the scope's flash.
"""
import argparse
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.join(ROOT, "desktop"))

import numpy as np  # noqa: E402

TABLE = 8192
PULSE = 256                              # table samples high at the start of each period
PERIOD_DIVS = 100                        # the period in divisions of the time base: longer than any record
DEPTHS = ("4K", "8K")
TBS = ("100us", "200us", "500us", "1.0ms", "2.0ms", "5.0ms")
HOFFS = (0.0, 2.0, -2.0)
KEEP_MORE = [":ACQuire:DEPMem"]


def tb_seconds(tb):
    """'500us' -> 5e-4 (the scope's list spelling)."""
    for unit, scale in (("ns", 1e-9), ("us", 1e-6), ("ms", 1e-3), ("s", 1.0)):
        if tb.endswith(unit):
            return float(tb[:-len(unit)]) * scale
    raise ValueError(f"not a time base: {tb!r}")


def pulse_wave(tb):
    """(levels, ns per table sample): one pulse per PERIOD_DIVS divisions of the time base `tb`."""
    ns = int(round(PERIOD_DIVS * tb_seconds(tb) * 1e9 / TABLE))
    if not 40 <= ns <= 1_000_000:
        raise ValueError(f"{tb}: {ns} ns per table sample is outside 40 to 1,000,000")
    return [1] * PULSE + [0] * (TABLE - PULSE), ns


def pairs(data):
    """The `:MEMory?` reply after `:MEMory BOTH`: n pairs CH1, CH2 of signed 8-bit samples."""
    b = np.frombuffer(bytes(data), dtype=np.int8)
    return b[0::2], b[1::2]


def rising_edges(samples, min_swing=20):
    """Indices where the samples cross the middle of their range going up (the first sample above it); none when
    the record holds no edge worth the name (a swing under `min_swing` counts)."""
    a = np.asarray(samples, dtype=float)
    if a.size < 2 or a.max() - a.min() < min_swing:
        return []
    above = a > (a.max() + a.min()) / 2
    return [int(i) + 1 for i in np.flatnonzero(~above[:-1] & above[1:])]


def fit(rows):
    """rows: (depth, tb, hoff, n, edge). Per (depth, tb): the edge at offset 0 minus n/2, and the samples per division
    of offset (least squares over the offsets measured), with the largest miss of that line in samples."""
    out = {}
    for key in sorted({(d, tb) for d, tb, _h, _n, _e in rows}):
        pts = [(h, e, n) for d, tb, h, n, e in rows if (d, tb) == key and e is not None]
        if not pts:
            continue
        h = np.array([p[0] for p in pts])
        e = np.array([p[1] for p in pts], dtype=float)
        n = pts[0][2]
        if len(set(h)) > 1:
            slope, icept = np.polyfit(h, e, 1)
        else:
            slope, icept = float("nan"), e.mean()
        miss = float(np.max(np.abs(e - (slope * h + icept)))) if len(set(h)) > 1 else 0.0
        out[key] = {"n": n, "at0_minus_half": icept - n / 2, "per_div": slope, "miss": miss}
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--depths", nargs="*", default=list(DEPTHS))
    p.add_argument("--tbs", nargs="*", default=list(TBS))
    p.add_argument("--hoffs", nargs="*", type=float, default=list(HOFFS))
    p.add_argument("--reads", type=int, default=1, help="read each capture this many times; a read that differs from the first is shown")
    p.add_argument("--log", default=os.path.join(ROOT, "analysis", "trigger_position.log"))
    a = p.parse_args(argv)
    for tb in a.tbs:
        pulse_wave(tb)                                    # every time base is checked before anything is sent

    from gen_protocol_test import FORM, KEEP, Bench, load
    from scopelink.table import Timebase
    keep = KEEP + KEEP_MORE
    rows = []
    with open(a.log, "a", encoding="utf-8") as log:
        b = Bench(log)
        report = b.q(":DECode?")
        build = next((int(w[6:]) for w in report.split() if w.startswith("build=")), 0)
        src = next((w[4:] for w in report.split() if w.startswith("src=")), "CH1")
        b.note(f"==== {time.strftime('%Y-%m-%d %H:%M:%S')} build {build}, decoder source {src}")
        if build < 29362076:
            b.note(f"build {build} has no `:DECode GEN L` (29362076 on): nothing measured")
            return 2
        before = {k: b.q(k + "?") for k in keep}
        if "|Strips" not in b.q(":DECode? R SYS"):
            b.send(":DECode X 1", 0.5)                    # Screen memory = Strips: switched on, and left on
        b.note("before: " + "  ".join(f"{k}={v}" for k, v in before.items()))
        try:
            b.send(":MODe OSC", 2.5)
            b.send(":CH1:SCALe 200mV", 0.4)
            b.send(":CH1:OFFSet 0.00", 0.3)
            b.send(":TRIGger:SOURce CH1", 0.2)
            b.send(":TRIGger:COUPling DC", 0.2)
            b.send(":TRIGger:EDGe RISe", 0.2)
            b.send(":TRIGger:EDGe:LEVel 0V", 0.2)
            b.send(":CHANnel ON", 0.8)
            for tb in a.tbs:
                load(b, pulse_wave(tb))
                for depth in a.depths:
                    for hoff in a.hoffs:
                        b.send(":TRIGger:SWEep NORMal", 0.2)
                        b.send(":RUNNing RUN", 0.5)
                        b.send(f":ACQuire:DEPMem {depth}", 0.5)       # (taken only while running)
                        b.send(f":HORizontal:SCALe {tb}", 0.4)
                        b.send(f":HORizontal:OFFSet {hoff:.2f}", 0.3)
                        b.send(":TRIGger:SWEep SINGle", 0.3)
                        b.send(":RUNNing RUN", 0.2)
                        t0 = time.time()
                        while time.time() - t0 < 4 + 200 * tb_seconds(tb):
                            time.sleep(0.3)
                            if not b.q(":RUNNing?").upper().startswith("RUN"):
                                break
                        else:
                            b.send(":RUNNing STOP", 0.4)
                        b.send(":MEMory BOTH", 0.2)
                        data = b.s.framed(":MEMory?")
                        again = [b.s.framed(":MEMory?") for _ in range(a.reads - 1)]
                        b.send(f":MEMory {src}", 0.2)
                        for k, other in enumerate(again, 2):
                            if other != data:
                                b.note(f"      read {k} differs from read 1: rising edges {rising_edges(pairs(other)[0])[:6]}")
                        rep = b.q(":DECode?")
                        rate = next((w[5:] for w in rep.split() if w.startswith("rate=")), "?")
                        ch1, _ch2 = pairs(data)
                        edges = rising_edges(ch1)
                        edge = edges[0] if len(edges) == 1 else None
                        rows.append((depth, tb, hoff, len(ch1), edge))
                        got = (f"{b.q(':ACQuire:DEPMem?')} {b.q(':HORizontal:SCALe?')} "
                               f"{b.q(':HORizontal:OFFSet?')}")
                        b.note(f"{depth:>3} {tb:>6} hoff {hoff:+5.2f}  n {len(ch1):5d}  rate {rate:>10}  edges {edges[:6]}"
                               f"{'' if edge is not None else '  (not exactly one: not used)'}  (scope: {got})")
        finally:
            b.send(":TRIGger:SWEep NORMal", 0.2)
            b.send(":RUNNing RUN", 0.5)
            b.send(f":ACQuire:DEPMem {before[':ACQuire:DEPMem']}", 0.5)
            b.send(f":MEMory {src}", 0.2)
            b.send(":DECode GEN OFF", 0.5)
            b.send(f":CHANnel {before[':CHANnel']}", 0.5)
            for k in (":TRIGger:SWEep", ":TRIGger:EDGe", ":TRIGger:EDGe:LEVel", ":TRIGger:SOURce", ":TRIGger:COUPling",
                      ":HORizontal:OFFSet", ":CH1:SCALe", ":CH1:OFFSet"):
                b.send(f"{k} {FORM.get(k, lambda v: v)(before[k])}", 0.3)
            b.send(f":HORizontal:SCALe {Timebase()(before[':HORizontal:SCALe'])}", 0.4)
            if not before[":RUNNing"].upper().startswith("RUN"):
                b.send(":RUNNing STOP", 0.3)
            b.send(f":MODe {before[':MODe']}", 2.5)
            after = {k: b.q(k + "?") for k in keep}
            differ = [k for k in keep if after[k] != before[k]]
            b.note("after:  " + "  ".join(f"{k}={v}" for k, v in after.items()))
            b.note(f"restored {len(keep) - len(differ)} of {len(keep)}" + (f"; differ: {', '.join(differ)}" if differ else ""))
        for (depth, tb), f in fit(rows).items():
            b.note(f"fit {depth:>3} {tb:>6}: n {f['n']}, edge at offset 0 = n/2 {f['at0_minus_half']:+.1f}, "
                   f"{f['per_div']:+.1f} samples per division of offset (largest miss {f['miss']:.1f})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
