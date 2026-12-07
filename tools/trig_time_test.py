#!/usr/bin/env python3
"""The time from the trigger in front of each decoded packet (`trig=`, build 29372294 on), checked on the real scope.

    desktop\\.venv\\Scripts\\python tools\\trig_time_test.py [--log FILE]

Needs CH1 wired to the generator output (Gen Out) and OpenHDS 29372294 or newer. The generator plays one UART byte 0x00
per period (the table's 8,192 samples, a period longer than any record here), so the record holds one falling edge: the
byte's start bit, the edge the scope triggers on. The packet that byte makes must then start at the trigger: `trig=`
within two samples of 0, at every depth, time base and horizontal offset below. A wrong K, a wrong sign of the offset
or samples per division off would put it hundreds or thousands of samples away.

What it changes on the scope and puts back at the end (also after an error or Ctrl+C), as tools/gen_protocol_test.py:
Screen memory Strips (switched on if it is not, and left on), scope mode, CH1 200 mV/div at offset 0, the memory depth,
time base and horizontal offset of each case, the trigger (CH1, falling edge, 0 V, DC, sweep Normal), the decoder's
mode, baud and format; the generator's output on and its table, then `:DECode GEN OFF` and the output as it was.
Never sent: `:FUNCtion <name>` and everything on the do-not-send list.
"""
import argparse
import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.join(ROOT, "desktop"))

from scopeapp import synthproto as sp  # noqa: E402

TRIG = re.compile(r"^trig=([+-])(\d+)(?:\.(\d{3}))?us (.*)$")

# name, time base, depth, offset (div), baud, ns per table sample, samples per second of that setting (for the tolerance).
# The baud is chosen so that the byte's low part (start bit and eight zeros) is about a tenth of the record: with less the
# decoder's level search finds no two levels (at 115200 baud and 1 MSa/s it is 78 of 8,000 samples: nothing decoded)
CASES = [
    ("1M 8K offset 0", "500us", "8K", 0, 9600, 1000, 1e6),
    ("1M 8K offset +2", "500us", "8K", 2, 9600, 1000, 1e6),
    ("1M 8K offset -2", "500us", "8K", -2, 9600, 1000, 1e6),
    ("500k 4K offset 0", "500us", "4K", 0, 9600, 1000, 5e5),
    ("500k 4K offset +3", "500us", "4K", 3, 9600, 1000, 5e5),
    ("12.5M 8K offset +2", "50us", "8K", 2, 115200, 1000, 12.5e6),
    ("250k 4K offset -1", "1.0ms", "4K", -1, 9600, 2500, 2.5e5),
]


def trig_us(line):
    """`trig=-60.416us UART ...` -> (-60.416, 'UART ...'); None for a line without it."""
    m = TRIG.match(line.strip())
    if not m:
        return None
    t = int(m.group(2)) + (int(m.group(3)) / 1000.0 if m.group(3) else 0.0)
    return (-t if m.group(1) == "-" else t), m.group(4)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--log", default=os.path.join(ROOT, "analysis", "trig_time_test.log"))
    a = p.parse_args(argv)
    from gen_protocol_test import FORM, KEEP, Bench, hunt, load, runs  # noqa: F401
    from scopelink.table import Timebase
    keep = KEEP + [":ACQuire:DEPMem"]
    results = []
    with open(a.log, "a", encoding="utf-8") as log:
        b = Bench(log)
        report = b.q(":DECode?")
        build = next((int(w[6:]) for w in report.split() if w.startswith("build=")), 0)
        b.note(f"==== {time.strftime('%Y-%m-%d %H:%M:%S')} build {build}")
        if build < 29372294:
            b.note(f"build {build} has no trig= (29372294 on): nothing tried")
            return 2
        before = {k: b.q(k + "?") for k in keep}
        if "|Strips" not in b.q(":DECode? R SYS"):
            b.send(":DECode X 1", 0.5)                    # Screen memory = Strips (positions): switched on, and left on
        b.note("before: " + "  ".join(f"{k}={v}" for k, v in before.items()))
        try:
            b.send(":MODe OSC", 2.5)
            b.send(":CH1:SCALe 200mV", 0.4)
            b.send(":CH1:OFFSet 0.00", 0.3)
            b.send(":TRIGger:SOURce CH1", 0.2)
            b.send(":TRIGger:COUPling DC", 0.2)
            b.send(":TRIGger:EDGe:LEVel 0V", 0.2)
            b.send(":CHANnel ON", 0.8)
            loaded = None
            for name, tb, depth, hoff, baud, ns, rate in CASES:
                if loaded != (baud, ns):
                    load(b, (sp.uart(b"\x00", 1e9 / ns / baud, lead_bits=10, tail_bits=10), ns))
                    loaded = (baud, ns)
                b.send(":TRIGger:SWEep NORMal", 0.2)
                b.send(":RUNNing RUN", 0.5)
                b.send(f":ACQuire:DEPMem {depth}", 0.5)
                b.send(f":HORizontal:SCALe {tb}", 0.4)
                b.send(f":HORizontal:OFFSet {hoff:.2f}", 0.3)
                b.send(":TRIGger:EDGe FALL", 0.2)
                for st in ("PROTO UART", f"BAUD {baud}", "FORMAT 8N1"):
                    b.send(f":DECode {st}", 0.15)
                b.send(":RUNNing RUN", 0.8)
                rep = hunt(b)
                timed = [t for t in (trig_us(ln) for ln in rep.splitlines()[1:]) if t]
                limit = 2e6 / rate                       # two samples, in us
                ok = len(timed) == 1 and abs(timed[0][0]) <= limit and timed[0][1].endswith(": 00")
                results.append((name, ok))
                got = f"trig={timed[0][0]:+.3f}us ({timed[0][1][:40]})" if timed else "no trig= line"
                b.note(f"{'PASS' if ok else 'FAIL'}  {name}: {got}; within {limit:.3f} us of 0 wanted")
                if not ok:
                    for line in rep.splitlines()[:6]:
                        b.note("      " + line[:200])
        finally:
            b.send(":DECode STOP", 0.3)
            b.send(":DECode GEN OFF", 0.5)
            b.send(":DECode PROTO DMX", 0.1)
            b.send(":DECode BAUD AUTO", 0.1)
            b.send(":DECode FORMAT 8N1", 0.1)
            b.send(":DECode FILTER Any", 0.1)
            b.send(":TRIGger:SWEep NORMal", 0.2)
            b.send(":RUNNing RUN", 0.5)
            b.send(f":ACQuire:DEPMem {before[':ACQuire:DEPMem']}", 0.5)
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
        b.note(f"{sum(ok for _, ok in results)} of {len(results)} passed" +
               ("" if all(ok for _, ok in results) else ": failed " + ", ".join(n for n, ok in results if not ok)))
    return 0 if results and all(ok for _, ok in results) else 1


if __name__ == "__main__":
    sys.exit(main())
