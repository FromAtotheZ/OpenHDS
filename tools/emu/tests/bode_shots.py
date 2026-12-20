#!/usr/bin/env python3
"""The Bode sweep in the emulated firmware, as report lines and pictures (PC only; not a unittest).

    python tools/emu/tests/bode_shots.py [--package fw/build/usb/Scope.upp] [--out analysis/bode_dev]

The emulator has no signal and no generator output. As gain_shots.py does, Fpga.sample is replaced by a made-up
record, here one that looks at the emulated scope at every readout: the frequency is the DDS word the firmware wrote
(FPGA registers 0x80 .. 0x82), the sample rate and both V/div are read from the firmware's RAM, and the two channels
are a 1 V sine and the same sine behind an RC low-pass with its corner at 1.59 kHz. `:DECode PROTO BODE`,
`:DECode OPT 0 6 12` (5 points a decade, 1 kHz .. 100 kHz), `:DECode RUN`, then the main loop runs until the sweep
has ended. Exit code 0 = the report is as expected and the scope's time base and V/div are as before.
"""
import argparse
import math
import os
import struct
import sys

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
sys.path.insert(0, ROOT)

from tools.emu import Machine                    # noqa: E402

FC = 1591.55
RATES = [1000000000, 500000000, 250000000, 125000000, 100000000, 62500000, 50000000, 25000000, 12500000,
         10000000, 5000000, 2500000, 1250000, 1000000, 500000, 250000, 125000, 100000, 50000, 25000, 12500,
         10000, 5000, 2500, 1250, 1000, 500, 250, 125, 100, 50, 25, 12, 10, 5, 2, 1, 1]


class Circuit:
    """Stands in for Fpga.sample (plog_shots.Record): two throwaway pairs, then CH1 and CH2 in turn."""

    def __init__(self, m, peak=0.0):
        self.m, self.writes, self.pos, self.data, self.seen, self.peak = m, -1, 0, (b"", b""), [], peak

    def make(self):
        m, w = self.m, self.m.fpga.w
        f = ((w[0x82] & 0xFFFF) << 32 | (w[0x81] & 0xFFFF) << 16 | (w[0x80] & 0xFFFF)) * 125e6 / 2 ** 48
        if m.t.name.startswith("O"):             # (the old generation: whole-number V/div, 40000 = 1 V, in records of 0x18 bytes)
            sys.path.insert(0, os.path.join(ROOT, "tools"))
            import targets
            ram = targets.load(m.t.name.lower()).FW_RAM
            rate = RATES[m.rd(ram[0x20001BE8], 1)[0]]
            vd = [struct.unpack("<i", m.rd(ram[0x20001C80] + 4 + 0x18 * ch, 4))[0] / 40000 for ch in (0, 1)]
        else:
            rate = RATES[m.rd(0x20001BE8, 1)[0]]
            vd = [struct.unpack("<d", m.rd(0x20001C88 + 0x30 * ch, 8))[0] for ch in (0, 1)]
        g, ph = 1 / math.sqrt(1 + (f / FC) ** 2), -math.atan(f / FC)
        if self.peak:                            # a band-pass with Q = 30 at `peak` Hz in place of the low-pass
            x = f / self.peak
            re, im = 1 - x * x, x / 30.0
            g, ph = im / math.hypot(re, im), math.pi / 2 - math.atan2(im, re)
        self.seen.append((round(f, 2), rate, vd[0], vd[1]))
        out = []
        for amp, p, v in ((1.0, 0.0, vd[0]), (g, ph, vd[1])):
            k = amp / v * 25
            out.append(bytes(max(-128, min(127, round(k * math.sin(2 * math.pi * f * i / rate + p)))) & 0xFF for i in range(8000)))
        self.data = tuple(out)

    def __and__(self, mask):
        if self.m.fpga.writes != self.writes:    # a register was written: a new readout
            self.writes, self.pos = self.m.fpga.writes, -4
            self.make()
        i, self.pos = self.pos, self.pos + 1
        if i < 0:
            return 0
        d = self.data[i & 1]
        return d[i >> 1] & mask if i >> 1 < len(d) else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--package", default=os.path.join(ROOT, "fw", "build", "usb", "Scope.upp"))
    ap.add_argument("--out", default=os.path.join(ROOT, "analysis", "bode_dev"))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    m = Machine(a.package)
    print(f"build {m.image.build_id()}")
    ok = True
    m.scpi(":ACQuire:DEPMem 8K")
    m.scpi(":CH2:DISPlay ON")
    before = (m.scpi(":HORizontal:SCALe?").strip(), m.scpi(":CH1:SCALe?").strip(), m.scpi(":CH2:SCALe?").strip())
    print("before:", before)
    m.scpi(":DECode PROTO BODE")
    m.scpi(":DECode OPT 0 6 12")
    for k in (10, 14, 4):                        # Save list, its first row: the Decode menu; Settings: the list
        m.key(k, settle_ms=150)
    m.wait_ms(300)
    m.screenshot().save(os.path.join(a.out, "bode_list.png"))
    m.key(8, settle_ms=200)
    c = Circuit(m)
    m.fpga.sample = c
    m.scpi(":DECode RUN", settle_ms=200)
    r = []
    for step in range(400):
        m.wait_ms(250)
        r = m.scpi(":DECode?").strip().split("\n")
        if step == 12:
            m.screenshot().save(os.path.join(a.out, "bode_sweeping.png"))
            print("after 3 s:", r[1] if len(r) > 1 else r)
        if "hunt=off" in r[0]:
            break
    print(f"ended after {step + 1} x 250 ms;", len(c.seen), "readouts")
    for s in c.seen[:6]:
        print("  readout: f %.2f Hz, %d Sa/s, V/div %g %g" % s)
    print(*r[1:-1], sep="\n  ")
    m.wait_ms(300)
    m.screenshot().save(os.path.join(a.out, "bode_done.png"))
    text = "\n".join(r)
    for want in ("Bode 11/11  -3dB 2.1", "#1 1.000kHz -1.5dB -32.1deg", "#2 1.585kHz -3.0dB -44.9deg", "#11 100.0kHz -35.8dB -89.1deg"):   # (3 dB under the highest point, which is the first: -1.5 dB)
        if want not in text:
            ok = False
            print(f"  MISSING: {want!r}")
    after = (m.scpi(":HORizontal:SCALe?").strip(), m.scpi(":CH1:SCALe?").strip(), m.scpi(":CH2:SCALe?").strip())
    print("after: ", after)
    if after != before:
        ok = False
        print("  NOT PUT BACK")
    m.fpga.sample = 0
    print("as expected" if ok else "NOT as expected")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
