#!/usr/bin/env python3
"""Read the stopped acquisition's full sample memory over SWD into a .bin of int8 samples.

  mem_grab.py out.bin [--ch 1|2] [--n 8000]

Same FPGA readout sequence as fw/decode_ui.c read_pass() and the firmware's CSV export, run with
the CPU halted (DBG_CTL0 = 0x300 first, watchdog frozen) so nothing else touches the FPGA. Sets the
firmware's wave-redraw flag (DAT_20002618) before resuming, as the export does, so the screen
window registers are restored. The scope must be stopped. Output feeds fw/test/test_decoder.
"""
import argparse
import os
import re
import subprocess
import tempfile

JLINK = r"C:\Program Files\SEGGER\JLink_V794i\JLink.exe"
REG = lambda r: 0x60000000 + r * 0x20000  # noqa: E731


def w(r, v):
    return f"w2 {REG(r):08X}, {v & 0xFFFF:04X}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--ch", type=int, default=1)
    ap.add_argument("--n", type=int, default=8000)
    ap.add_argument("--start", type=int, default=0, help="window start sample (default 0)")
    ap.add_argument("--no-refresh", action="store_true", help="skip the 0x11 = 1 write (experiment)")
    args = ap.parse_args()
    fifo = 0x4B if args.ch == 1 else 0x4C
    n = args.n
    cmds = ["connect", "w4 E0042004, 00000300", "h",
            "mem8 20000158, 1",                                   # firmware: 1 = stopped
            w(0x39, 1), "sleep 5", f"mem16 {REG(0x4E):08X}, 1",
            w(0x22, 0), w(0x23, 0), w(0x1C, args.start), w(0x1D, args.start >> 16), w(0x1E, 1), w(0x1F, 0),
            w(0x20, n), w(0x21, n >> 16), w(0x25, 1)] + ([] if args.no_refresh else [w(0x11, 1)]) + [
            w(0x3A, 1), "sleep 5", f"mem16 {REG(0x3B):08X}, 1",
            f"mem16 {REG(fifo):08X}, {n + 2:X}",
            w(0x39, 0), w(0x4D, 1),
            "w1 20002618, 01",                                    # fw_redraw_wave()
            "g", "exit"]
    with tempfile.NamedTemporaryFile("w", suffix=".jlink", delete=False) as f:
        f.write("\n".join(cmds) + "\n")
    out = subprocess.run([JLINK, "-NoGui", "1", "-ExitOnError", "1", "-device", "CORTEX-M4", "-if", "SWD",
                          "-speed", "4000", "-CommandFile", f.name], capture_output=True, text=True,
                         errors="replace").stdout
    os.unlink(f.name)
    stopped = re.search(r"^20000158 = ([0-9A-F]{2})", out, re.M)
    flags = {r: re.search(rf"^{REG(r):08X} = ([0-9A-F]{{4}})", out, re.M) for r in (0x4E, 0x3B)}
    vals = []
    for m in re.finditer(rf"^({REG(fifo) >> 16:04X}[0-9A-F]{{4}}) = ((?:[0-9A-F]{{4}} ?)+)", out, re.M):
        vals += [int(x, 16) for x in m.group(2).split()]
    print(f"stopped flag {stopped.group(1) if stopped else '?'}, 0x4E {flags[0x4E].group(1) if flags[0x4E] else '?'}, "
          f"0x3B {flags[0x3B].group(1) if flags[0x3B] else '?'}, {len(vals)} values read")
    samples = bytes((v & 0xFF) for v in vals[2:2 + n])              # 2 throwaway reads
    open(args.out, "wb").write(samples)
    print(f"wrote {len(samples)} samples to {args.out}")


if __name__ == "__main__":
    main()
