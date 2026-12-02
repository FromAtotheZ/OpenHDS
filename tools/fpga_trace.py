#!/usr/bin/env python3
"""Drive the FPGA write tracer (fw/trace.c) over SWD while changing settings over USB.

  fpga_trace.py start                  clear the shadow table and switch tracing on
  fpga_trace.py stop                   switch tracing off and clear the shadow (file buffer clean)
  fpga_trace.py show                   every register written since start: last value, write count
  fpga_trace.py try "<scpi>" ["<undo>"] snapshot, send the command, wait, snapshot, diff [, undo]

Only non-halting J-Link memory accesses; addresses from fw/build/patch.elf (trace_magic) and
fw/trace.c (shadow = FW_FILE_SCRATCH + 64: u16 val[256], u8 cnt[256]).
"""
import os
import re
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(__file__))
from scope_usb import Scope  # noqa: E402

JLINK = r"C:\Program Files\SEGGER\JLink_V794i\JLink.exe"
WS = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
SHADOW, SHADOW_LEN = 0x2000D80C + 64, 768
MAGIC = 0x7ACE0001


def magic_addr():
    nm = [g for g in __import__("glob").glob(os.path.join(os.path.expanduser("~"), "re-tools",
          "xpack-arm-none-eabi-gcc-*", "bin", "arm-none-eabi-nm.exe"))][0]
    out = subprocess.run([nm, os.path.join(WS, "fw", "build", "patch.elf")], capture_output=True,
                         text=True).stdout
    return int(re.search(r"^([0-9a-f]+) B trace_magic$", out, re.M).group(1), 16)


def jlink(cmds):
    with tempfile.NamedTemporaryFile("w", suffix=".jlink", delete=False) as f:
        f.write("\n".join(["connect"] + cmds + ["exit"]) + "\n")
    out = subprocess.run([JLINK, "-NoGui", "1", "-ExitOnError", "1", "-device", "CORTEX-M4", "-if", "SWD",
                          "-speed", "4000", "-CommandFile", f.name], capture_output=True, text=True,
                         errors="replace").stdout
    os.unlink(f.name)
    if "VTref=0" in out:
        sys.exit("scope not powered")
    return out


def read_shadow():
    out = jlink([f"mem8 {SHADOW:08X}, {SHADOW_LEN:X}"])
    data = bytearray()
    for m in re.finditer(r"^([0-9A-F]{8}) = ((?:[0-9A-F]{2} )+)", out, re.M):
        data += bytes.fromhex(m.group(2))
    data = bytes(data[:SHADOW_LEN])
    val = [data[2 * i] | data[2 * i + 1] << 8 for i in range(256)]
    return val, list(data[512:768])


def clear(enable):
    cmds = [f"w4 {magic_addr():08X}, 0"]
    cmds += [f"w4 {SHADOW + i:08X}, 0" for i in range(0, SHADOW_LEN, 4)]
    if enable:
        cmds.append(f"w4 {magic_addr():08X}, {MAGIC:08X}")
    jlink(cmds)


def diff(a, b):
    (va, ca), (vb, cb) = a, b
    rows = []
    for r in range(256):
        n = (cb[r] - ca[r]) & 0xFF
        if va[r] != vb[r]:
            rows.append(f"  reg {r:#04x}: {va[r]:#06x} -> {vb[r]:#06x}   ({n} writes)")
    quiet = [f"{r:#04x}x{(cb[r] - ca[r]) & 0xFF}" for r in range(256)
             if va[r] == vb[r] and (cb[r] - ca[r]) & 0xFF]
    return rows, quiet


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "show"
    if cmd == "start":
        clear(True)
        print(f"tracing on (trace_magic @ {magic_addr():#x})")
    elif cmd == "stop":
        clear(False)
        print("tracing off, shadow cleared")
    elif cmd == "show":
        val, cnt = read_shadow()
        for r in range(256):
            if cnt[r]:
                print(f"  reg {r:#04x} = {val[r]:#06x}  ({cnt[r]} writes, mod 256)")
    elif cmd == "try":
        scope = Scope()
        before = read_shadow()
        scope.send(sys.argv[2])
        time.sleep(1.5)
        after = read_shadow()
        rows, quiet = diff(before, after)
        print(f"{sys.argv[2]}: {len(rows)} registers changed value")
        print("\n".join(rows))
        print("  rewritten with the same value:", " ".join(quiet) or "-")
        if len(sys.argv) > 3:
            scope.send(sys.argv[3])
            time.sleep(1.5)
            print(f"undone with {sys.argv[3]}")


if __name__ == "__main__":
    main()
