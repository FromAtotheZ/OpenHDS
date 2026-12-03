#!/usr/bin/env python3
"""How many frames does a key cost with strips on? (PC only; not a unittest.)

    python tools/emu/tests/key_frames.py [--package fw/build/usb/Scope.upp]

With Screen memory = Strips the screen is drawn again only when it has changed, and a frame takes a quarter of
a second on the scope. A key should cost one frame. This decodes the generator's DMX recording in the emulated
firmware, then counts the frames (the third number of the report's st= field) each key makes: in the Details
list, in the Settings list, and with no list open. Prints one line per key.
"""
import argparse
import os
import re
import sys

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tools.emu import Machine                    # noqa: E402
from lane_shots import CAPTURES, Record          # noqa: E402


def frames(m):
    r = m.scpi(":DECode?").split("\n")[0]
    g = re.search(r" st=(\d+)/(\d+)/(\d+)/(\d+)/(\d+)", r)
    return int(g.group(3)), int(g.group(1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--package", default=os.path.join(ROOT, "fw", "build", "usb", "Scope.upp"))
    a = ap.parse_args()
    m = Machine(a.package)
    print(f"build {m.image.build_id()}")
    m.scpi(":ACQuire:DEPMem 8K")
    m.scpi(":HORizontal:SCALe 500us")
    m.scpi(":DECode X 1")
    m.wait_ms(11000)                             # strips draw from 10 s after the start on
    m.key(18, settle_ms=400)                     # stop
    for k in (10, 14):                           # Save list, its first row: the Decode soft keys
        m.key(k, settle_ms=300)
    m.fpga.sample = Record(m.fpga, open(os.path.join(CAPTURES, "gen_dmx_inverted_1M_0.bin"), "rb").read())
    m.scpi(":DECode RUN", settle_ms=600)
    m.wait_ms(1500)
    print("strips drawing:", frames(m)[1], "| report:", m.scpi(":DECode?").split("\n")[0][:60])

    def key(n, what):
        m.wait_ms(1500)                          # everything before has been drawn
        f0 = frames(m)[0]
        m.key(n, settle_ms=100)
        m.wait_ms(2500)
        print(f"  {what:34} {frames(m)[0] - f0} frames")

    key(2, "F2: open Details")
    for _ in range(3):
        key(12, "Down in Details")
    key(11, "Up in Details")
    key(14, "Right in Details (next packet)")
    key(13, "Left in Details")
    key(2, "F2: close Details")
    key(4, "F4: open Settings")
    for _ in range(3):
        key(12, "Down in Settings")
    key(11, "Up in Settings")
    key(4, "F4: close Settings")
    key(1, "F1: Run (decode again)")
    m.fpga.sample = 0


if __name__ == "__main__":
    main()
