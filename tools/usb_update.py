#!/usr/bin/env python3
"""Install a firmware package on the scope over plain USB, with no key presses.

  usb_update.py [Scope.upp] [--delay 45] [--drive X:] [--drive-timeout 30]
                [--return-timeout 150] [--same-ok] [--no-release]
  usb_update.py --reboot                 restart the scope and check that it comes back

Needs a firmware that knows `:DECode UPDATE <delay>` and `:DECode REBOOT` (fw/decode_ui.c) and
reports `build=` / `up=` in its `:DECode?` status line. The package defaults to
fw/build/usb/Scope.upp. Windows only (drive letters, Win32 volume calls).

1. `:DECode?` gives the running build. Safe mode reports `build=` too but no `up=`; both commands
   work there and the restart ends it. Builds from before these commands report no `build=`.
   Strips: builds from 28892151 on report `st=1/..` while strips draw the screen. An update with
   strips on is untested, so they are switched off first (`:DECode X 0`) and the status line must
   then say `st=0/..`; if it does not, nothing is armed and the exit code is 1. They are never
   switched on again here: a line at the end says how (`:DECode X 1`). `st=0/..` gets the same
   `:DECode X 0` and the same check, without that line at the end: strips that are switched on
   but do not draw right now (another mode, the first 10 s after a start) could start while the
   update is armed. A status line without `st=` (older builds, safe mode) changes nothing.
2. `:DECode UPDATE <delay>`: the scope arms its update, re-enumerates as a small removable FAT
   drive (VID 28E9 / PID 0285) and <delay> seconds later restarts into its bootloader, which
   installs Scope.upp from the drive root and starts the new firmware in control mode again.
3. The scope's drive is the drive letter that was not there before step 2 and is removable,
   below 64 MB and has a `system` directory (--drive X: skips the search, not the checks).
4. The package goes to <drive>\\Scope.upp: written, synced, read back past the Windows cache and
   compared by SHA-256, with one retry. No other file on the drive is touched.
5. The volume is flushed, locked and dismounted through its handle, so Windows has nothing
   pending on it at the restart. Best effort; the drive letter stays assigned, nothing is ejected.
6. Wait for the control device (VID 5345 / PID 1234) to come back, up to --return-timeout
   seconds after the restart, and read `:DECode?` again.
7. Exit 0 if `build=` changed (or, with --same-ok, if the scope came back freshly restarted),
   else 1: same build means the bootloader rejected the package or did not find it. A reply
   after the restart without `build=` (another firmware, a reply cut short) confirms nothing:
   it says it cannot tell and exits 1, with --same-ok too.

When step 3 or 4 fails the scope still restarts by itself after the delay; the bootloader checks
the package CRC before it erases anything (analysis/device/bootloader.md), so it comes back
unchanged.

Run with the venv that has pyusb + libusb-package:
    %USERPROFILE%\\re-tools\\pyenv\\Scripts\\python.exe tools\\usb_update.py
Self-test without the scope (any Python): python tools\\test_usb_update.py
"""
import argparse
import collections
import ctypes
import functools
import hashlib
import mmap
import os
import re
import shutil
import sys
import time

TOOLS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TOOLS)                      # scope_usb: imported only where the USB is used
PACKAGE = os.path.join(os.path.dirname(TOOLS), "fw", "build", "usb", "Scope.upp")

CONTROL_ID = (0x5345, 0x1234)                  # the scope in control mode (scope_usb.py)
DRIVE_ID = (0x28E9, 0x0285)                    # the scope as a mass-storage drive
DRIVE_REMOVABLE = 2                            # GetDriveTypeW
MAX_DRIVE_BYTES = 64 << 20                     # the scope's drive is 8 MB
MARGIN_S = 5                                   # the copy must be done this long before the restart
FRESH_UP_MS = 60000                            # an uptime below this means it has just restarted
LEAVE_S = 15                                   # --reboot: time for the device to drop off the bus
STRIPS_READS = 5                               # status reads, 0.5 s apart, for st=0 after :DECode X 0

# Win32: CreateFileW access / share / disposition / flag, volume control codes
GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
SHARE_READ, SHARE_WRITE, SHARE_DELETE = 1, 2, 4
OPEN_EXISTING = 3
FILE_FLAG_NO_BUFFERING = 0x20000000
FSCTL_LOCK_VOLUME, FSCTL_DISMOUNT_VOLUME = 0x00090018, 0x00090020
INVALID_HANDLE = ctypes.c_void_p(-1).value

UNRELEASED = "no harm, the copy was already verified by the uncached read-back"
STRIPS_REMINDER = ("strips were on before the update and were switched off for it; to switch them on again "
                   "send: :DECode X 1")

Status = collections.namedtuple("Status", "build up_ms safe_mode")
say = functools.partial(print, flush=True)


class UpdateError(Exception):
    """An expected failure; main() prints it and exits 1."""


# ---- pure helpers (tools/test_usb_update.py) ---------------------------------------------------

def status_line(reply):
    """The first line of a `:DECode?` reply (bytes or str): the status line."""
    if isinstance(reply, bytes):
        reply = reply.decode("ascii", "replace")
    return reply.lstrip().split("\n", 1)[0]


def parse_status(reply):
    """build= and up= of a `:DECode?` reply (bytes or str); None for a field that is not there."""
    line = status_line(reply)

    def field(name):
        m = re.search(rf"(?:^|\s){name}=(\d+)(?!\S)", line)
        return int(m.group(1)) if m else None
    return Status(field("build"), field("up"), line.startswith("# safe mode"))


def parse_strips(reply):
    """The first figure of st=<on>/<generation>/<frames>/<ms>/<passes> in a `:DECode?` reply: False
    for 0 (strips do not draw the screen), True for anything else, None without the field (a build
    before 28892151, safe mode)."""
    m = re.search(r"(?:^|\s)st=(\d+)/", status_line(reply))
    return bool(int(m.group(1))) if m else None


def drive_problem(root, total_bytes, drive_type=DRIVE_REMOVABLE):
    """Why the volume at `root` cannot be the scope's drive, or None if it qualifies."""
    if drive_type != DRIVE_REMOVABLE:
        return "not a removable drive"
    if total_bytes >= MAX_DRIVE_BYTES:
        return f"{total_bytes / 2**20:.0f} MB, the scope's drive is below {MAX_DRIVE_BYTES >> 20} MB"
    if not os.path.isdir(os.path.join(root, "system")):
        return "no 'system' directory in its root"
    return None


def build_text(status):
    return (("none reported" if status.build is None else str(status.build))
            + (" (safe mode)" if status.safe_mode else "")
            + (f"  (up={status.up_ms} ms)" if status.up_ms is not None else ""))


def verdict(old, new, same_ok=False, reboot=False, elapsed_ms=None):
    """(ok, message) from the status before and after the restart. elapsed_ms: time since the
    command went out; a scope that has been up for longer than that has not restarted."""
    fresh = (new.up_ms is not None and new.up_ms < FRESH_UP_MS
             and (elapsed_ms is None or new.up_ms < elapsed_ms))
    if new.build is None and old.build is not None:     # not a change of build: a reply that does not say
        return False, (f"the reply after the restart has no build= (before: {old.build}): cannot tell "
                       + ("what the scope runs now" if reboot else "whether the package was installed"))
    if reboot:
        if new.build != old.build:
            return False, f"the build changed over a plain restart ({old.build} -> {new.build})"
        if new.safe_mode:
            return False, "the scope is in safe mode, which a restart ends: it did not restart"
        if new.up_ms is None:
            return False, "no up= in the status line: cannot tell whether the scope restarted"
        if not fresh:
            return False, f"the scope did not restart (up={new.up_ms} ms)"
        return True, "restarted, same build"
    if new.build != old.build:
        return True, "the build changed: the package was installed"
    if same_ok and fresh:
        return True, "same build, freshly restarted (--same-ok)"
    if new.build is None:
        return False, "no build= before or after the restart: cannot tell whether the package was installed"
    return False, (f"the scope came back with the same build ({new.build}): the package was probably "
                   "rejected or not found")


def drive_letter(arg):
    """argparse type for --drive: 'e', 'E:' or 'E:\\' -> 'E'."""
    m = re.fullmatch(r"([A-Za-z]):?\\?", arg)
    if not m:
        raise argparse.ArgumentTypeError(f"{arg!r} is not a drive letter")
    return m.group(1).upper()


# ---- the drive ---------------------------------------------------------------------------------

def drive_root(letter):
    return letter + ":\\"


def logical_drives():
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    return {chr(ord("A") + i) for i in range(26) if mask >> i & 1}


def drive_type(root):
    return ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root))


def volume_bytes(root):
    """(total, free); OSError while a new letter's volume is not mounted yet."""
    usage = shutil.disk_usage(root)
    return usage.total, usage.free


def find_drive(before, forced=None):
    """One look for the scope's drive: (letter, None), or (None, why not)."""
    why = "no new drive letter"
    for letter in [forced] if forced else sorted(logical_drives() - before):
        root = drive_root(letter)
        try:
            problem = drive_problem(root, volume_bytes(root)[0], drive_type(root))
        except OSError as e:
            problem = e.strerror or str(e)
        if problem is None:
            return letter, None
        why = f"{letter}: {problem}"
    return None, why


def wait_for_drive(before, timeout, forced=None):
    t0 = time.monotonic()
    while True:
        letter, why = find_drive(before, forced)
        if letter:
            return letter
        if time.monotonic() - t0 >= timeout:
            break
        time.sleep(0.5)
    if usb_present(DRIVE_ID):
        # Windows may not give a volume a letter again once its letter was removed by hand
        hint = ("the scope is in drive mode (USB 28e9:0285) but Windows gave it no usable drive letter; "
                "assign one in Disk Management and pass --drive X:")
    elif usb_present(CONTROL_ID):
        hint = "the scope is still in control mode: this firmware did not take :DECode UPDATE"
    else:
        hint = "the scope is not on USB"
    raise UpdateError(f"no scope drive within {timeout:.0f} s ({why}); {hint}.\nNothing was copied: "
                      "once the delay is over the scope restarts by itself and comes back unchanged.")


def write_synced(data, dst):
    with open(dst, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def kernel32():
    """kernel32 with the prototypes of the calls made on raw handles here."""
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    k32.ReadFile.argtypes = (wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, wintypes.LPDWORD,
                             wintypes.LPVOID)
    k32.FlushFileBuffers.argtypes = (wintypes.HANDLE,)
    k32.DeviceIoControl.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                    wintypes.LPVOID, wintypes.DWORD, wintypes.LPDWORD, wintypes.LPVOID)
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    return k32


def sha256_on_disk(path):
    """SHA-256 of a file as the drive returns it. Read with FILE_FLAG_NO_BUFFERING: a normal read
    of a file that was just written is answered from the Windows cache and would prove nothing."""
    from ctypes import wintypes
    k32 = kernel32()
    handle = k32.CreateFileW(path, GENERIC_READ, SHARE_READ | SHARE_WRITE | SHARE_DELETE, None,
                             OPEN_EXISTING, FILE_FLAG_NO_BUFFERING, None)
    if handle in (None, INVALID_HANDLE):
        raise ctypes.WinError(ctypes.get_last_error())
    digest = hashlib.sha256()
    size = 1 << 16                             # unbuffered reads take whole sectors only...
    with mmap.mmap(-1, size) as page:          # ...into sector-aligned memory (this is page-aligned)
        buf = (ctypes.c_char * size).from_buffer(page)
        got = wintypes.DWORD()
        try:
            while True:
                if not k32.ReadFile(handle, buf, size, ctypes.byref(got), None):
                    raise ctypes.WinError(ctypes.get_last_error())
                if not got.value:
                    break
                digest.update(page[:got.value])
        finally:
            k32.CloseHandle(handle)
            del buf                            # the mmap cannot close while this points into it
    return digest.hexdigest()


def copy_verified(src, dst, attempts=2):
    """Write src to dst (synced to the device), read dst back and compare SHA-256; a mismatch is
    retried once. Returns the hex digest."""
    with open(src, "rb") as f:
        data = f.read()
    want = hashlib.sha256(data).hexdigest()
    for left in reversed(range(attempts)):
        write_synced(data, dst)
        if sha256_on_disk(dst) == want:
            return want
        say(f"{dst} reads back different from {src}" + (": copying again" if left else ""))
    raise UpdateError(f"{dst} still reads back wrong after {attempts} copies")


def install_package(src, root):
    """Step 4: src -> <root>Scope.upp, verified. Fails before writing if it cannot fit."""
    dst = os.path.join(root, "Scope.upp")
    size = os.path.getsize(src)
    # overwriting an old Scope.upp gives its clusters back first
    free = volume_bytes(root)[1] + (os.path.getsize(dst) if os.path.isfile(dst) else 0)
    if size > free:
        raise UpdateError(f"{src} ({size} bytes) does not fit on {root} ({free} bytes free)")
    return copy_verified(src, dst)


def release_volume(letter, k32=None):
    """Step 5: flush, lock and dismount the scope's volume, so that Windows has nothing cached or
    pending on it when the scope restarts. Done on the volume handle: the drive letter stays
    assigned (`mountvol /p` takes the volume offline and can lose the letter) and nothing is
    ejected. Best effort: the first step that is refused (not elevated, volume in use) ends it and
    is reported, nothing more. k32: stand-in for kernel32() in the self-test."""
    from ctypes import wintypes
    k32 = k32 or kernel32()
    done = wintypes.DWORD()

    def control(code):
        return k32.DeviceIoControl(handle, code, None, 0, None, 0, ctypes.byref(done), None)

    handle = k32.CreateFileW(f"\\\\.\\{letter}:", GENERIC_READ | GENERIC_WRITE, SHARE_READ | SHARE_WRITE, None,
                             OPEN_EXISTING, 0, None)
    if handle in (None, INVALID_HANDLE):
        failed, error = "open", ctypes.get_last_error()
    else:
        # no dismount without the lock: that would cut off whoever else has the volume open
        steps = (("flush", lambda: k32.FlushFileBuffers(handle)),
                 ("lock", lambda: control(FSCTL_LOCK_VOLUME)),
                 ("dismount", lambda: control(FSCTL_DISMOUNT_VOLUME)))
        failed = next((name for name, step in steps if not step()), None)
        error = ctypes.get_last_error()
        k32.CloseHandle(handle)                # gives the lock back too
    if failed:
        say(f"{letter}: {failed} of the volume refused (error {error}: {ctypes.FormatError(error).strip()}); "
            f"{UNRELEASED}")
    else:
        say(f"{letter}: flushed and dismounted")


# ---- the scope ---------------------------------------------------------------------------------

def usb_present(ids):
    """Whether a (VID, PID) is on the bus. Enumeration only: nothing is sent to the device."""
    import libusb_package
    import usb.core
    return usb.core.find(idVendor=ids[0], idProduct=ids[1],
                         backend=libusb_package.get_libusb1_backend()) is not None


def open_scope():
    from scope_usb import Scope
    return Scope()                             # exits if the device is not there


def close_scope(scope):
    import usb.util
    usb.util.dispose_resources(scope.dev)      # the handle is stale once the scope re-enumerates


def status_text(scope):
    return scope.query_text(":DECode?").decode("ascii", "replace").strip()


def first_status():
    """Step 1: (scope, its Status, its strips as parse_strips gives them)."""
    import usb.core
    if not usb_present(CONTROL_ID) and usb_present(DRIVE_ID):
        raise UpdateError("the scope is in drive mode (an update is armed): wait for it to restart, "
                          "or switch it off and on")
    scope = open_scope()
    try:
        text = status_text(scope)
    except usb.core.USBError as e:
        raise UpdateError(f"no reply to :DECode? ({e}): not the patched firmware?")
    if not text.startswith("#"):
        raise UpdateError(f"unexpected reply to :DECode?: {text[:60]!r}")
    status = parse_status(text)
    say(f"running build: {build_text(status)}")
    if status.safe_mode and status.build is not None:
        say("the scope is in safe mode; the restart ends that")
    return scope, status, parse_strips(text)


def strips_off(scope, strips):
    """Step 1, before anything is armed: an update while strips draw the screen is untested, so
    switch them off and see st=0 in the status line. strips: parse_strips of the status line just
    read; None (no st=) sends and prints nothing. st=0 gets the X 0 too: it says that strips do
    not draw right now, not that their switch is off (another mode than the scope, the first 10 s
    after a start), and X 0 with the switch off changes nothing. Returns whether they drew
    (st=1); raises if st=0 does not show after X 0."""
    import usb.core
    if strips is None:
        return False
    say("strips are on: switching them off for the update (:DECode X 0)" if strips else
        "strips: not drawing (st=0); :DECode X 0 sent so that they cannot start during the update")
    scope.send(":DECode X 0")
    for _ in range(STRIPS_READS):
        time.sleep(0.5)                        # st= follows on the firmware's next display pass
        try:
            if parse_strips(status_text(scope)) is False:
                if strips:
                    say("strips: off")
                return strips
        except usb.core.USBError:              # no reply: as good as no st=0
            pass
    raise UpdateError(f"strips are still on: no st=0 in {STRIPS_READS} status reads after :DECode X 0. An update "
                      "with strips on is untested, so nothing was armed: the update was not started.")


def wait_for_return(timeout, leave_s=0):
    """Step 6: wait for the control device to enumerate again; returns its Status.
    leave_s: first give a device that is still enumerated this long to drop off the bus."""
    import usb.core
    t0 = time.monotonic()
    stayed = False
    while leave_s and not stayed and usb_present(CONTROL_ID):
        time.sleep(0.25)
        stayed = time.monotonic() - t0 >= leave_s
    while not usb_present(CONTROL_ID):
        if time.monotonic() - t0 >= timeout:
            stuck = (": it is still in drive mode, switch it off and on to let the bootloader install "
                     "the package" if usb_present(DRIVE_ID) else "")
            raise UpdateError(f"the scope did not come back within {timeout:.0f} s{stuck}")
        time.sleep(2)
    say(f"the scope did not leave USB in {leave_s} s" if stayed else
        f"the scope is back on USB after {time.monotonic() - t0:.0f} s")
    err = None
    for _ in range(5):
        scope = None
        try:
            scope = open_scope()
            time.sleep(2)                      # let the firmware finish starting
            return parse_status(status_text(scope))
        # NotImplementedError: libusb while Windows is still binding the driver; SystemExit:
        # Scope() when the device has dropped off again
        except (usb.core.USBError, NotImplementedError, SystemExit) as e:
            err = e
            if scope is not None:
                close_scope(scope)
            time.sleep(2)
    raise UpdateError(f"the scope is back on USB but does not answer :DECode? ({err})")


def finish(old, new, sent_at, **how):
    """Step 7. sent_at: when the command that restarts the scope went out."""
    say(f"build before: {build_text(old)}\nbuild after:  {build_text(new)}")
    ok, message = verdict(old, new, elapsed_ms=(time.monotonic() - sent_at) * 1000, **how)
    if not ok:
        raise UpdateError(message)
    say(message)


def reboot(args):
    scope, old, _ = first_status()
    if old.build is None:
        # that firmware would take REBOOT as RUN, or ignore it in safe mode
        raise UpdateError("no build= in the status line: this firmware predates :DECode REBOOT")
    scope.send(":DECode REBOOT")
    sent_at = time.monotonic()
    close_scope(scope)
    say("sent :DECode REBOOT")
    finish(old, wait_for_return(args.return_timeout, leave_s=LEAVE_S), sent_at, reboot=True)


def update(args):
    src = args.package
    if not os.path.isfile(src) or not 0 < os.path.getsize(src) < MAX_DRIVE_BYTES:
        raise UpdateError(f"{src}: not a package file (build it first?)")
    # a new drive letter can exist before its volume is ready: no "insert a disk" dialog then
    ctypes.windll.kernel32.SetErrorMode(1)     # SEM_FAILCRITICALERRORS
    before = logical_drives()
    if args.drive in before:
        raise UpdateError(f"--drive {args.drive}: is in use now, so it cannot become the scope's drive")

    scope, old, strips = first_status()
    if old.build is None:
        say("no build= in the status line: this firmware may not restart by itself. If the scope "
            "stays in drive mode after the copy, switch it off and on.")
    strips_were_on = strips_off(scope, strips)
    try:
        arm_and_install(args, scope, old, before)
    finally:
        if strips_were_on:                     # however it ended; X 1 is never sent from here
            say(STRIPS_REMINDER)


def arm_and_install(args, scope, old, before):
    """Steps 2 to 7. The only place that arms an update; update() has dealt with strips by now.
    before: the drive letters in use before the scope becomes a drive."""
    src = args.package
    scope.send(f":DECode UPDATE {args.delay}")
    sent_at = time.monotonic()
    restart_at = sent_at + args.delay
    close_scope(scope)
    say(f"sent :DECode UPDATE {args.delay}, waiting for the scope's drive")

    letter = wait_for_drive(before, args.drive_timeout, args.drive)
    root = drive_root(letter)
    left = restart_at - time.monotonic()
    say(f"{letter}: is the scope's drive, {left:.0f} s before it restarts")
    if left < MARGIN_S:                        # a restart in mid-write could damage the FAT
        raise UpdateError("too late to start the copy: nothing was copied, the scope comes back "
                          "unchanged. Use a longer --delay.")
    t0 = time.monotonic()
    try:
        digest = install_package(src, root)
    except (OSError, UpdateError) as e:
        raise UpdateError(f"copy to {root} failed: {e}\nThe scope restarts by itself after the delay; "
                          "its bootloader rejects a package with a wrong CRC.")
    left = restart_at - time.monotonic()
    say(f"{src} -> {root}Scope.upp, {os.path.getsize(src)} bytes, verified (sha256 {digest[:16]}..) "
        f"in {time.monotonic() - t0:.1f} s; {left:.0f} s before the restart")
    if left < MARGIN_S:
        say(f"WARNING: under {MARGIN_S} s were left: the restart may have raced the copy. "
            "Use a longer --delay.")
    if args.release:
        try:
            release_volume(letter)
        except Exception as e:                 # an optional step: it must never fail the update
            say(f"{letter}: release failed ({e!r}); {UNRELEASED}")

    # --return-timeout counts from the restart, or a long --delay would use it up
    wait = max(restart_at - time.monotonic(), 0) + args.return_timeout
    say(f"waiting for the scope to restart, install the package and come back (up to {wait:.0f} s)")
    finish(old, wait_for_return(wait), sent_at, same_ok=args.same_ok)


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="Install a firmware package on the scope over USB.")
    ap.add_argument("package", nargs="?", default=PACKAGE, help="default: fw/build/usb/Scope.upp")
    ap.add_argument("--delay", type=int, default=45,
                    help="seconds from the command to the scope's restart, 10..240 (default 45)")
    ap.add_argument("--drive", type=drive_letter, help="the scope's drive letter instead of searching")
    ap.add_argument("--drive-timeout", type=float, default=30, help="seconds to wait for the drive")
    ap.add_argument("--return-timeout", type=float, default=150,
                    help="seconds after its restart to wait for the scope to come back")
    ap.add_argument("--same-ok", action="store_true",
                    help="succeed on an unchanged build= too, if the scope has freshly restarted")
    ap.add_argument("--no-release", dest="release", action="store_false",
                    help="skip the flush + dismount of the drive after the copy")
    ap.add_argument("--reboot", action="store_true", help="only restart the scope (:DECode REBOOT)")
    args = ap.parse_args(argv)
    if not 10 <= args.delay <= 240:
        ap.error("--delay must be 10..240 seconds")
    return args


def main(argv=None):
    args = parse_args(argv)
    try:
        (reboot if args.reboot else update)(args)
    except UpdateError as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
