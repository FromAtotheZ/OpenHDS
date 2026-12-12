#!/usr/bin/env python3
"""Back up the scope's internal flash over USB, without a debug probe.

    python tools/usb_backup.py [--out backups]

Needs OpenHDS with `:MEMory? F` (build 29354375 on; docs/SCPI.md) running, not in safe mode, and the WinUSB driver
that tools/scope_usb.py uses. The scope keeps running and nothing on it changes: the query only reads. On OWON's own
firmware (no answer to `:DECode?`, or no OpenHDS status line) and in safe mode it says so and exits 1 before any
`:MEMory?` goes out; a USB error during the reads ends it the same way, with nothing written.

The 512 KB of flash are read twice, in pieces of 32 KB, and both reads must be the same and not blank. Then
backups/usb_<date>_<time>/ gets flash.bin, flash.bin.sha256 and a README.txt. The file is the same as the probe backup
of docs/RECOVERY.md (tools/mcu_backup.py): OWON's bootloader, the program, the settings and this scope's factory
calibration. It holds OWON's code and your scope's serial number and calibration: keep it on your PC, do not share it
and do not attach it to an issue. Writing it back needs a probe (docs/RECOVERY.md part 5).
"""
import argparse
import datetime
import hashlib
import os
import sys

FLASH_SIZE = 0x80000
PIECE = 32768
README = """A backup of the scope's internal flash (0x08000000, 512 KB), read over USB with `:MEMory? F` on {when}
(OpenHDS build {build}). SHA-256 {sha}.

It holds OWON's bootloader and program, the settings and this scope's factory calibration and serial number.
Keep it on your PC. Do not share it and do not attach it to an issue.
Writing it back needs a debug probe: docs/RECOVERY.md, part 5.
"""


class BackupError(Exception):
    pass


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def read_once(framed):
    """One read of the whole flash through framed(cmd) -> payload."""
    out = bytearray()
    for start in range(0, FLASH_SIZE, PIECE):
        piece = framed(f":MEMory? F {start} {PIECE}")
        if len(piece) != PIECE:
            raise BackupError(f"at {start}: {len(piece)} bytes instead of {PIECE}. This build does not know `:MEMory? F` "
                              "(it came with build 29354375), or it is in safe mode")
        out += piece
    return bytes(out)


def read_flash(framed):
    """The flash, read twice; BackupError unless both reads are the same and the flash is not blank."""
    first = read_once(framed)
    second = read_once(framed)
    if first != second:
        at = next(i for i in range(FLASH_SIZE) if first[i] != second[i])
        raise BackupError(f"the two reads differ (first at byte {at:#x}): nothing written, try again")
    if first.count(0xFF) == FLASH_SIZE or first.count(0) == FLASH_SIZE:
        raise BackupError("the flash reads blank: nothing written")
    return first


def write_backup(data, out_dir, build="?"):
    now = datetime.datetime.now()
    folder = os.path.join(out_dir, now.strftime("usb_%Y%m%d_%H%M%S"))
    os.makedirs(folder, exist_ok=False)
    digest = sha256(data)
    with open(os.path.join(folder, "flash.bin"), "wb") as f:
        f.write(data)
    with open(os.path.join(folder, "flash.bin.sha256"), "w", encoding="ascii", newline="\n") as f:
        f.write(f"{digest}  flash.bin\n")
    with open(os.path.join(folder, "README.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write(README.format(when=now.strftime("%Y-%m-%d %H:%M"), build=build, sha=digest))
    return folder


def fail(message):
    """A refusal or a failure: the message on stderr, exit code 1."""
    print(message, file=sys.stderr)
    return 1


def main(argv=None):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--out", default=os.path.join(root, "backups"), help="the folder for the backup's own folder")
    a = p.parse_args(argv)
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from scope_usb import Scope                     # (only here: the tests need no USB)
    scope = Scope()
    not_ours = ("the scope runs OWON's own firmware (it has no `:DECode` and no `:MEMory`) or an OpenHDS build too old "
                "to give its number: nothing was read. Install OpenHDS (build 29354375 or later) first, or back the "
                "flash up with a debug probe (docs/RECOVERY.md).")
    try:
        report = scope.query_text(":DECode?").decode("ascii", "replace")
    except OSError as e:                            # pyusb's USBError: OWON's firmware does not answer :DECode?
        return fail(f"no answer to :DECode? ({e}): {not_ours}")
    lines = report.strip().splitlines()
    if "safe mode" in report:
        return fail("the scope is in safe mode: switch it off and on, then try again")
    build = next((w[6:] for w in report.split() if w.startswith("build=")), None)
    if not lines or not lines[0].startswith("#") or build is None:
        return fail(f"the answer to :DECode? is not OpenHDS's status line ({report.strip()[:40]!r}): {not_ours}")
    print(f"build {build}: reading the flash twice (512 KB each) ...")
    try:
        data = read_flash(scope.framed)
    except BackupError as e:
        return fail(f"BACKUP FAILED: {e}")
    except OSError as e:                            # the USB link went away during the reads
        return fail(f"BACKUP FAILED: USB error during the reads ({e}): nothing written, try again")
    folder = write_backup(data, a.out, build)
    print(f"BACKUP OK  {folder}  sha256 {sha256(data)}")
    print("It holds OWON's code and this scope's calibration and serial number: keep it on your PC, do not share it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
