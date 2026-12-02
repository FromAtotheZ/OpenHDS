#!/usr/bin/env python3
"""Snapshot the FPGA's readable registers over SWD (non-halting J-Link reads) next to a USB
screen capture, to work out what the FPGA's measurement registers hold.

  fpga_live.py [snapshots] [channel CH1|CH2]
Never reads the sample FIFOs (0x4B-0x4D) or the screen readback (0xA3): those reads consume data.
"""
import os
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(__file__))
from scope_usb import Scope  # noqa: E402

JLINK = r"C:\Program Files\SEGGER\JLink_V794i\JLink.exe"
READABLE = ([0x3B, 0x3C, 0x3E, 0x3F] + list(range(0x41, 0x4B)) + [0x4E, 0x62, 0x63, 0x65, 0x66,
            0x68, 0x69, 0x6A, 0x6B, 0xA4, 0xB0, 0xB1, 0xB2, 0xB3, 0xD4, 0xD5] +
            list(range(0xDA, 0xF2)) + list(range(0xF4, 0xF8)))
NAMES = {0x3B: "readout ready", 0x3C: "trig/signal?", 0x3E: "stopped", 0x3F: "roll count",
         0x41: "ch1 cnt A lo", 0x42: "ch1 cnt A hi", 0x43: "ch2 cnt A lo", 0x44: "ch2 cnt A hi",
         0x45: "ch1 cnt B lo", 0x46: "ch1 cnt B hi", 0x47: "ch2 cnt B lo", 0x48: "ch2 cnt B hi",
         0x62: "ch1 max?", 0x63: "ch1 min?", 0x65: "ch2 max?", 0x66: "ch2 min?",
         0x68: "ch1 sum lo", 0x69: "ch1 sum hi", 0x6A: "ch2 sum lo", 0x6B: "ch2 sum hi",
         0xF4: "ch1 sumsq lo", 0xF5: "ch1 sumsq hi", 0xF6: "ch2 sumsq lo", 0xF7: "ch2 sumsq hi"}


def snapshot(n):
    cmds = ["connect"]
    for _ in range(n):
        cmds += [f"mem16 {0x60000000 + r * 0x20000:08X}, 1" for r in READABLE]
        cmds.append("sleep 200")
    cmds.append("exit")
    with tempfile.NamedTemporaryFile("w", suffix=".jlink", delete=False) as f:
        f.write("\n".join(cmds) + "\n")
    out = subprocess.run([JLINK, "-NoGui", "1", "-ExitOnError", "1", "-device", "CORTEX-M4", "-if",
                          "SWD", "-speed", "4000", "-CommandFile", f.name],
                         capture_output=True, text=True, errors="replace").stdout
    os.unlink(f.name)
    vals = {}
    for m in re.finditer(r"^([0-9A-F]{8}) = ([0-9A-F]{4})", out, re.M):
        reg = (int(m.group(1), 16) - 0x60000000) // 0x20000
        vals.setdefault(reg, []).append(int(m.group(2), 16))
    return vals


def s16(v):
    return v - 0x10000 if v & 0x8000 else v


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    ch = sys.argv[2] if len(sys.argv) > 2 else "CH1"
    scope = Scope()
    head, chans = scope.capture()
    vals = snapshot(n)
    head2, chans2 = scope.capture()
    for reg in READABLE:
        v = vals.get(reg, [])
        print(f"  {reg:#04x} {NAMES.get(reg, ''):14} " + " ".join(f"{x:04x}({s16(x):6})" for x in v))
    for h, c in ((head, chans), (head2, chans2)):
        s = c.get(ch)
        if not s:
            print(f"{ch}: no data (channel off?)")
            continue
        body = s[10:]                                  # first samples read as padding
        print(f"{ch} screen ({len(s)} values): max {max(body)} min {min(body)} "
              f"sum {sum(s)} mean {sum(s)/len(s):.2f} sumsq {sum(x*x for x in s)} "
              f"rms {(sum(x*x for x in s)/len(s))**0.5:.2f}")
        zero = next(c["OFFSET"] for c in h["CHANNEL"] if c["NAME"] == ch)
        print(f"   zero {zero}: sum(x-zero) {sum(x - zero for x in s)}  "
              f"sum((x-zero)^2) {sum((x - zero) ** 2 for x in s)}  "
              f"sum((x-zero)^2) over body {sum((x - zero) ** 2 for x in s[10:])}")


if __name__ == "__main__":
    main()
