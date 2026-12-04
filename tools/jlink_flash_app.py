#!/usr/bin/env python3
"""Flash an MCU app straight over SWD and restart it without the scope switching off.

  jlink_flash_app.py [fw/build/mcu_app_patched.bin] [--no-rollback]

Order matters (analysis/NOTES.md, "Restarting / upgrading"; incident 2026-10-30 in NOTES.md):
  1. freeze the watchdog while the core is halted (DBG_CTL0 = 0x300; cleared at every power-on)
  2. halt; program the image's high part first (0x08048000.., patch code + tables), then the whole
     image, so the call sites into the patch are only rewritten once the patch code is in place;
     verify
  3. arm the Cortex-M vector catch (DEMCR: halt on HardFault / bus / usage / memory faults), then a
     core-only reset (VECTRESET): PA1 stays high, the bootloader starts the new app. If the app
     faults, the core halts instead of looping into a watchdog reset - the watchdog is frozen while
     halted, so the scope stays powered and can be repaired over SWD.
  4. health check 8 s later: core running -> disarm the vector catch, done. Core halted (crashed) ->
     print the fault registers and re-flash the official app (extracted/mcu_app.bin) the same way.
Never uses a system reset: that drops PA1 and the scope switches off.
Every J-Link session is appended to fw/build/flash_logs/flash_<time>.log.
"""
import os
import re
import subprocess
import sys
import tempfile
import time
import zlib

JLINK = os.environ.get("JLINK", r"C:\Program Files\SEGGER\JLink_V794i\JLink.exe")   # (or set JLINK to your J-Link Commander)
APP_BASE, SETTINGS, HIGH_FROM = 0x0800C800, 0x0807D000, 0x08048000
DEMCR_CATCH = 0x010007F0          # TRCENA | VC_HARDERR INTERR BUSERR STATERR CHKERR NOCPERR MMERR
WS = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
OFFICIAL = os.path.join(WS, "extracted", "mcu_app.bin")
LOG = os.path.join(WS, "fw", "build", "flash_logs", time.strftime("flash_%Y%m%d_%H%M%S.log"))


def jlink(cmds, label):
    with tempfile.NamedTemporaryFile("w", suffix=".jlink", delete=False) as f:
        f.write("\n".join(cmds + ["exit"]) + "\n")
    p = subprocess.run([JLINK, "-NoGui", "1", "-ExitOnError", "1", "-device", "GD32F303VE", "-if", "SWD",
                        "-speed", "4000", "-CommandFile", f.name], capture_output=True, text=True,
                       errors="replace")
    os.unlink(f.name)
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a") as lf:
        lf.write(f"\n===== {time.strftime('%H:%M:%S')} {label} (rc {p.returncode}) =====\n{p.stdout}\n")
    return p.returncode, p.stdout


def words(out, addr):
    m = re.search(rf"^{addr:08X} = ((?:[0-9A-F]{{8}} ?)+)", out, re.M)
    return [int(x, 16) for x in m.group(1).split()] if m else []


def vtref():
    _, out = jlink(["connect", "mem32 E0042004, 1"], "power check")
    vt = re.search(r"VTref=([\d.]+)V", out)
    return float(vt.group(1)) if vt else 0.0


def flash(app, catch):
    data = open(app, "rb").read()
    if APP_BASE + len(data) > SETTINGS:
        sys.exit(f"{app}: {len(data)} bytes would reach the settings page")
    if data[:4] != b"\xe8\xfd\x00\x20":
        sys.exit(f"{app}: initial SP is not 0x2000FDE8 - not a V2.5.1 app image?")
    high = os.path.join(os.path.dirname(LOG), "high_part.bin")
    open(high, "wb").write(data[HIGH_FROM - APP_BASE:])
    print(f"flashing {os.path.basename(app)} ({len(data)} bytes, crc32 {zlib.crc32(data):#010x})")
    for attempt in (1, 2):
        rc, out = jlink(["connect",
                         "w4 E0042004, 00000300",       # 1. watchdogs stop while halted
                         "rsettype 1",                   # any reset from here on: core only
                         "h",
                         f"loadbin {high}, {HIGH_FROM:#010x}",   # 2. patch code + tables first
                         f"loadbin {app}, {APP_BASE:#010x}",     #    then the rest (call sites)
                         f"verifybin {app}, {APP_BASE:#010x}",
                         "r",                            # 3. VECTRESET, halted at the reset vector
                         f"w4 E000EDFC, {DEMCR_CATCH if catch else 0x01000000:08X}",
                         "g"], f"flash attempt {attempt}: {os.path.basename(app)}")
        print("\n".join(l for l in out.splitlines()
                        if re.search(r"(?i)ranges affected|verify|reset type|error|fail", l)))
        problems = [l for l in out.splitlines()
                    if re.search(r"(?i)fail|error", l) and "will now exit on Error" not in l]
        if not rc and not problems and "Verify successful" in out:
            return True
        print(f"---- attempt {attempt} failed; full J-Link log in {LOG} ----")
        if vtref() < 3.0:
            print("scope has no power now")
            return False
    return False


def health():
    """True if the app is running; False (and the fault state printed) if the vector catch halted it."""
    rc, out = jlink(["connect", "mem32 E000EDF0, 1", "mem32 E000ED28, 2", "mem32 E000ED34, 2"], "health check")
    dhcsr = words(out, 0xE000EDF0)
    if not dhcsr:
        print("health check: no answer from the core")
        return False
    if not dhcsr[0] & (1 << 17):
        jlink(["connect", "w4 E000EDFC, 01000000"], "disarm vector catch")
        return True
    cfsr_hfsr, far = words(out, 0xE000ED28), words(out, 0xE000ED34)
    _, regs = jlink(["connect", "regs"], "fault registers")
    sp = re.search(r"SP\(R13\)\s*=\s*([0-9A-F]{8})", regs)
    frame = ""
    if sp:
        _, st = jlink(["connect", f"mem32 {int(sp.group(1), 16):08X}, 8"], "stacked frame")
        frame = " ".join(f"{w:08X}" for w in words(st, int(sp.group(1), 16)))
    print(f"CRASHED: DHCSR {dhcsr[0]:08X}, CFSR/HFSR {[hex(x) for x in cfsr_hfsr]}, MMFAR/BFAR {[hex(x) for x in far]}")
    print("registers:\n" + "\n".join(l for l in regs.splitlines() if re.search(r"R\d|PC|SP|LR|XPSR", l)))
    print("stacked R0 R1 R2 R3 R12 LR PC xPSR:", frame)
    return False


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    app = os.path.abspath(args[0] if args else os.path.join(WS, "fw", "build", "mcu_app_patched.bin"))
    if vtref() < 3.0:
        sys.exit("scope not powered or J-Link not connected")
    if not flash(app, catch=True):
        sys.exit(f"flash failed - see {LOG}. If the scope is still powered the core is halted with the "
                 "watchdog frozen: re-run this script now.")
    time.sleep(8)
    if health():
        print(f"done: app running, vector catch disarmed (log {LOG})")
        return
    if "--no-rollback" in sys.argv or not os.path.exists(OFFICIAL) or os.path.samefile(app, OFFICIAL):
        sys.exit("app crashed - core halted with power latched; fix over SWD (docs/RECOVERY.md: write OWON's "
                 "program, extracted/mcu_app.bin)")
    print("app crashed - restoring the official app")
    if flash(OFFICIAL, catch=False):
        time.sleep(8)
        print("official app restored" if health() else "official app did not start - investigate")
    else:
        sys.exit(f"rollback flash failed - see {LOG}")


if __name__ == "__main__":
    main()
