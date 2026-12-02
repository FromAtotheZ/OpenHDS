#!/usr/bin/env python3
"""Screenshot of the composed screen (UI + FPGA-drawn traces) over SWD, no files on the scope.

  screen_grab.py out.png [--pre "w2 <addr>, <val>" ...] [--post "..."]

Same FPGA sequence as the firmware's Save -> Image (FUN_080410A0): 0xA5 = 1, then 40 chunks of
1920 RGB565 pixels (0xA1 = pixel offset, 0xA0 = 1, wait 0xA4, read 0xA3), 0xA5 = 0.
The CPU is halted while this runs (DBG_CTL0 = 0x300 first, so the watchdog is frozen), so the
firmware's own FPGA traffic cannot interleave; it resumes afterwards (~2 s).
Extra J-Link commands can run while halted, before (--pre) and after (--post) the grab.
"""
import argparse
import os
import re
import subprocess
import tempfile

from PIL import Image

JLINK = r"C:\Program Files\SEGGER\JLink_V794i\JLink.exe"
REG = lambda r: 0x60000000 + r * 0x20000  # noqa: E731
CHUNKS, PIX = 40, 1920


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--pre", action="append", default=[])
    ap.add_argument("--post", action="append", default=[])
    args = ap.parse_args()

    cmds = ["connect", "w4 E0042004, 00000300", "h"] + args.pre
    cmds += [f"w2 {REG(0xA5):08X}, 0001", "sleep 100"]
    for c in range(CHUNKS):
        off = c * PIX
        cmds += [f"w2 {REG(0xA1):08X}, {off & 0xFFFF:04X}", f"w2 {REG(0xA2):08X}, {off >> 16:04X}",
                 f"w2 {REG(0xA0):08X}, 0001", "sleep 50", f"mem16 {REG(0xA4):08X}, 1",
                 f"mem16 {REG(0xA3):08X}, {PIX:X}"]
    cmds += [f"w2 {REG(0xA5):08X}, 0000"] + args.post + ["g", "exit"]
    with tempfile.NamedTemporaryFile("w", suffix=".jlink", delete=False) as f:
        f.write("\n".join(cmds) + "\n")
    out = subprocess.run([JLINK, "-NoGui", "1", "-ExitOnError", "1", "-device", "CORTEX-M4", "-if", "SWD",
                          "-speed", "4000", "-CommandFile", f.name], capture_output=True, text=True,
                         errors="replace").stdout
    os.unlink(f.name)

    ready = [int(v, 16) for v in re.findall(rf"^{REG(0xA4):08X} = ([0-9A-F]{{4}})", out, re.M)]
    pix = []
    for m in re.finditer(r"^(6146[0-9A-F]{4}) = ((?:[0-9A-F]{4} ?)+)", out, re.M):
        pix += [int(x, 16) for x in m.group(2).split()]
    if ready.count(1) != CHUNKS or len(pix) != CHUNKS * PIX:
        print("warning: ready flags", "".join(map(str, ready)), f"/ {len(pix)} pixels - image may be torn")
    pix = (pix + [0] * (CHUNKS * PIX))[:CHUNKS * PIX]
    img = Image.new("RGB", (320, 240))
    img.putdata([(((v >> 11) & 31) << 3, ((v >> 5) & 63) << 2, (v & 31) << 3) for v in pix])
    img.save(args.out)
    print("saved", args.out)


if __name__ == "__main__":
    main()
