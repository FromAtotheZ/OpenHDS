#!/usr/bin/env python3
"""Read-only backup of the scope's main chip (GD32F303, 512 KB flash) over SWD. docs/RECOVERY.md says how to wire
the probe and what to do with the backup.

    python tools/mcu_backup.py jlink [outdir]          SEGGER J-Link, through SEGGER's J-Link Commander
    python tools/mcu_backup.py stlink [outdir]         ST-Link, through OpenOCD
    python tools/mcu_backup.py cmsis-dap [outdir]      a CMSIS-DAP probe (a Raspberry Pi Pico with debugprobe, ...),
                                                       through OpenOCD

It never halts, resets, erases or writes the chip. It reads the whole flash twice (OWON's bootloader, the program,
the settings and the factory calibration), checks that both reads are the same and not blank, and writes
outdir/flash.bin, outdir/summary.txt and outdir/probe.log (default outdir: backups/mcu_<date>_<time>, which git
ignores). Exit code 0 = BACKUP OK.

The J-Link connects as a generic "Cortex-M4" on purpose: a chip-specific profile may offer to "unlock" or
"unsecure" a chip it cannot read, which erases it. Never accept such an offer.

Where the programs are: J-Link Commander from the JLINK environment variable, else JLinkExe / JLink on the PATH,
else the newest C:\\Program Files\\SEGGER\\JLink*\\JLink.exe; OpenOCD from the OPENOCD environment variable, else
openocd on the PATH.

Tried on one HDS2202S with a J-Link. The OpenOCD route uses OpenOCD's own configuration for this chip family and
has not been tried on the scope.
"""
import datetime
import glob
import os
import shutil
import struct
import subprocess
import sys
import zlib

WS = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
FLASH = (0x08000000, 0x80000)                     # 512 KB from 0x08000000
APP_BASE = 0x0800C800                             # the program; below it OWON's bootloader
OPENOCD_PROBES = {
    "stlink": ["source [find interface/stlink.cfg]", "transport select swd"],
    "cmsis-dap": ["source [find interface/cmsis-dap.cfg]", "transport select swd"],
}


def program(env, names, windows_glob=None):
    if os.environ.get(env):
        return os.environ[env]
    for n in names:
        if shutil.which(n):
            return shutil.which(n)
    found = sorted(glob.glob(windows_glob)) if windows_glob else []
    if found:
        return found[-1]
    sys.exit(f"{names[0]} not found: set the {env} environment variable to the program")


def run_openocd(probe, f1, f2):
    tcl = lambda p: "{" + p.replace("\\", "/") + "}"
    cmds = OPENOCD_PROBES[probe] + [
        "adapter speed 1000",
        "set CPUTAPID 0",                         # the GD32F303 is a Cortex-M4: skip the STM32F1 (M3) ID check
        "source [find target/stm32f1x.cfg]",
        "reset_config none",                      # never a reset: the scope would switch off
        "init",
        f"dump_image {tcl(f1)} {FLASH[0]:#x} {FLASH[1]:#x}",
        f"dump_image {tcl(f2)} {FLASH[0]:#x} {FLASH[1]:#x}",
        "shutdown",
    ]
    args = [program("OPENOCD", ["openocd"])]
    for c in cmds:
        args += ["-c", c]
    p = subprocess.run(args, capture_output=True, text=True, timeout=600)
    return p.stdout + p.stderr


def run_segger(out, f1, f2):
    script = os.path.join(out, "backup.jlink")
    with open(script, "w") as f:
        f.write("\n".join([
            "connect",
            f"savebin {f1}, {FLASH[0]:08X}, {FLASH[1]:X}",
            f"savebin {f2}, {FLASH[0]:08X}, {FLASH[1]:X}",
            "exit",
        ]) + "\n")
    exe = program("JLINK", ["JLinkExe", "JLink"], r"C:\Program Files\SEGGER\JLink*\JLink.exe")
    args = [exe, "-NoGui", "1", "-ExitOnError", "1", "-device", "CORTEX-M4", "-if", "SWD",
            "-speed", "1000", "-CommandFile", script]
    p = subprocess.run(args, capture_output=True, text=True, timeout=600)
    return p.stdout + p.stderr


def vectors_ok(blob, off, lo, hi):
    sp, reset = struct.unpack_from("<II", blob, off)
    return bool(0x20000000 < sp <= 0x20010000 and lo <= reset < hi and reset & 1)


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("jlink", *OPENOCD_PROBES):
        sys.exit(__doc__)
    probe = sys.argv[1]
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    out = os.path.abspath(sys.argv[2] if len(sys.argv) > 2 else os.path.join(WS, "backups", f"mcu_{stamp}"))
    os.makedirs(out, exist_ok=True)
    f1, f2 = os.path.join(out, "flash.bin"), os.path.join(out, "flash_read2.bin")

    print(f"reading the scope's flash with {probe} (read-only) ...")
    log = run_segger(out, f1, f2) if probe == "jlink" else run_openocd(probe, f1, f2)
    with open(os.path.join(out, "probe.log"), "w") as f:
        f.write(log)

    report, ok = [], os.path.exists(f1) and os.path.getsize(f1) == FLASH[1]
    if ok:
        a = open(f1, "rb").read()
        b = open(f2, "rb").read() if os.path.exists(f2) else b""
        blank = a.count(0) == len(a) or a.count(0xFF) == len(a)
        boot, app = vectors_ok(a, 0, FLASH[0], APP_BASE), vectors_ok(a, APP_BASE - FLASH[0], APP_BASE, FLASH[0] + FLASH[1])
        report += [f"flash read: {len(a)} bytes, crc32 {zlib.crc32(a):#010x}",
                   f"second read the same: {a == b}",
                   f"blank: {blank}",
                   f"bootloader looks like one: {boot}",
                   f"program at {APP_BASE:#x} looks like one: {app}"]
        ok = a == b and not blank and boot
        if blank:
            report.append("A blank read: stop here. Do not let any tool unlock, unsecure or erase the chip.")
        if ok:
            os.remove(f2)                         # (the same bytes as flash.bin)
    else:
        report.append("the flash was not read: see probe.log")
        report += [l for l in log.splitlines() if any(w in l.lower() for w in ("error", "fail", "could not", "cannot"))][:15]

    summary = "\n".join(report)
    with open(os.path.join(out, "summary.txt"), "w") as f:
        f.write(summary + "\n")
    print(summary)
    print(f"\n{'BACKUP OK' if ok else 'BACKUP NOT COMPLETE'} -> {out}")
    if ok:
        print("Keep it private: it is OWON's firmware and your scope's own calibration.")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
