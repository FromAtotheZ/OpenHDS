#!/usr/bin/env python3
"""Step 12: the Pulse mode (the software pulse trigger) in the emulated firmware, as pictures and
report lines (PC only; not a unittest).

    python tools/emu/tests/pulse_shots.py [--package fw/build/usb/Scope.upp] [--out analysis/step12_dev]

The emulator has no signal; as plog_shots.py does, Fpga.sample is replaced by an object that hands
out a record sample by sample, here a made-up one: a square wave of 1000 samples a period, 300 of
them high, with or without a fault. `:DECode PROTO PULSE`, `:DECode LEARN` on the good record, then
`:DECode RUN` on the good one and on records with a glitch, a missing pulse and a runt.
Writes pulse_list.png, pulse_learnt.png, pulse_glitch.png, pulse_missing.png, pulse_runt.png and
prints the report of each. Exit code 0 = every report is as expected.
"""
import argparse
import os
import re
import sys

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
sys.path.insert(0, ROOT)

from tools.emu import Machine                    # noqa: E402
from tools.emu.tests.plog_shots import Record    # noqa: E402

HIGH, LOW = 50, -50


def square(fault=None):
    codes = [HIGH if i % 1000 < 300 else LOW for i in range(8000)]
    if fault == "glitch":                        # 20 samples high in a low stretch
        codes[2600:2620] = [HIGH] * 20
    elif fault == "missing":                     # the pulse at 3000 is not there
        codes[3000:3300] = [LOW] * 300
    elif fault == "runt":                        # a bump to 60 % of the swing
        codes[2600:2650] = [10] * 50
    return bytes(c & 0xFF for c in codes)


def report(m):
    text = m.scpi(":DECode?")
    return [ln for ln in text.strip().split("\n")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--package", default=os.path.join(ROOT, "fw", "build", "usb", "Scope.upp"))
    ap.add_argument("--out", default=os.path.join(ROOT, "analysis", "step12_dev"))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    m = Machine(a.package)
    print(f"build {m.image.build_id()}")
    ok = True

    def shot(name):
        m.wait_ms(300)
        m.screenshot().save(os.path.join(a.out, name))

    def expect(lines, *words):
        nonlocal ok
        text = "\n".join(lines)
        for w in words:
            if w not in text:
                ok = False
                print(f"  MISSING: {w!r}")

    m.scpi(":ACQuire:DEPMem 8K")
    m.key(18, settle_ms=300)                     # stop: a run reads the stored record
    m.scpi(":DECode CH1")
    m.scpi(":DECode PROTO PULSE")
    for k in (10, 14, 4):                        # Save list, its first row: the Decode menu; Settings: the list
        m.key(k, settle_ms=150)
    shot("pulse_list.png")
    m.key(8, settle_ms=200)                      # Back: the list closes, the bar stays
    m.fpga.sample = Record(m.fpga, square())
    m.scpi(":DECode RUN", settle_ms=400)
    r = report(m)
    print("before Learn:", *r[1:-1], sep="\n  ")
    expect(r, "No limits yet")
    m.scpi(":DECode LEARN", settle_ms=400)
    m.scpi(":DECode RUN", settle_ms=400)
    r = report(m)
    print("learnt, then the same record:", *r[1:-1], sep="\n  ")
    rate = int(re.search(r"rate=(\d+)", r[0]).group(1))          # the emulated scope's sample rate sets the times
    us = 1e6 / rate

    def eng(samples):                            # as the firmware prints a time: four digits
        t = samples * us
        return f"{t / 1000:.3f}ms" if t >= 999.95 else f"{t:.1f}us" if t >= 99.995 else f"{t:.2f}us"
    print(f"  (rate {rate} Sa/s: 300 samples = {eng(300)})")
    expect(r, f"Pulse  +W {eng(300)}", f"-W {eng(700)}", "pass 1  hit 0")
    shot("pulse_learnt.png")
    for fault, words in (("glitch", (f"short +W {eng(20)}", "hit 1")), ("missing", (f"long -W {eng(1700)}", "hit 2")),
                         ("runt", ("runt + at div", "hit 3"))):
        m.fpga.sample = Record(m.fpga, square(fault))
        m.scpi(":DECode RUN", settle_ms=400)
        r = report(m)
        print(f"{fault}:", *r[1:-1], sep="\n  ")
        expect(r, *words)
        shot(f"pulse_{fault}.png")
    m.fpga.sample = Record(m.fpga, square("glitch"))
    m.scpi(":DECode OPT 2")                      # Long: the glitch is not one
    m.scpi(":DECode RUN", settle_ms=400)
    r = report(m)
    print("glitch with the option Long:", *r[1:-1], sep="\n  ")
    if any("short" in ln for ln in r[1:]) or not any("pass 2  hit 3" in ln for ln in r):
        ok = False
        print("  UNEXPECTED: a short find with the option Long")
    m.fpga.sample = 0
    print("as expected" if ok else "NOT as expected")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
