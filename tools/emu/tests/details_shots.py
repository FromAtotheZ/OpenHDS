#!/usr/bin/env python3
"""Step 22: the decode result as one line at the plot's edge and the Details list, in the emulated firmware, as
pictures (PC only; not a unittest).

    python tools/emu/tests/details_shots.py [--package fw/build/usb/Scope.upp] [--out analysis/step22_dev]

A recording of the scope's own generator (its DMX test frame) is lent to the emulated sample FIFOs as in
lane_shots.py and decoded. Writes
    details_line.png      the result: one line above the channel bar, nothing else on the plot
    details_dmx.png       soft key 2 (Details): the frame's values as a list
    details_next.png      right arrow: the next packet
    details_down.png      a few rows further down
    details_closed.png    Back: the list away, the line still there
    details_hex_line.png  View = Hex: its one line
    details_hex.png       ... and every event as a list
and prints the report's first line after each decode. The emulator shows the MCU's layer only: no waveform.
"""
import argparse
import os
import sys

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tools.emu import Machine                    # noqa: E402
from lane_shots import CAPTURES, Record          # noqa: E402


def decode(m, name):
    m.fpga.sample = Record(m.fpga, open(os.path.join(CAPTURES, name), "rb").read())
    m.scpi(":DECode RUN", settle_ms=400)
    return m.scpi(":DECode?").split("\n")[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--package", default=os.path.join(ROOT, "fw", "build", "usb", "Scope.upp"))
    ap.add_argument("--out", default=os.path.join(ROOT, "analysis", "step22_dev"))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    shot = lambda n: m.screenshot().save(os.path.join(a.out, n))
    m = Machine(a.package)
    print(f"build {m.image.build_id()}")
    m.scpi(":ACQuire:DEPMem 8K")
    m.scpi(":HORizontal:SCALe 500us")
    m.wait_ms(800)
    m.key(18, settle_ms=400)                     # stop
    for k in (10, 14):                           # Save list, its first row: the Decode menu
        m.key(k, settle_ms=150)
    print(decode(m, "gen_dmx_inverted_1M_0.bin"))
    m.wait_ms(300)
    shot("details_line.png")
    m.key(2, settle_ms=300)                      # Details
    shot("details_dmx.png")
    m.key(14, settle_ms=300)                     # the next packet
    shot("details_next.png")
    for _ in range(10):
        m.key(12, settle_ms=80)
    m.wait_ms(200)
    shot("details_down.png")
    m.key(8, settle_ms=300)                      # Back
    shot("details_closed.png")
    m.key(4, settle_ms=200)                      # Settings: the View row to Hex
    for _ in range(5):
        m.key(12, settle_ms=80)
    m.key(14, settle_ms=150)
    m.key(8, settle_ms=200)
    print(decode(m, "gen_dmx_inverted_1M_0.bin"))
    m.wait_ms(300)
    shot("details_hex_line.png")
    m.key(2, settle_ms=300)
    shot("details_hex.png")
    m.key(8, settle_ms=200)
    m.fpga.sample = 0
    print("pictures in", a.out)


if __name__ == "__main__":
    main()
