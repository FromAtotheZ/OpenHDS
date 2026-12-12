#!/usr/bin/env python3
"""Self-test of tools/usb_update.py without the scope.

    python tools/test_usb_update.py        prints `all passed`, or the failures (exit 1)

Covers the pure helpers, the copy + read-back on temp files, the volume release against a stand-in
for kernel32, and the whole flow against a simulated scope (class World) on a fake clock, with
stand-ins for pyusb and scope_usb; the scope reports strips (st=) and takes `:DECode X 0 / 1`.
It talks to no USB device, writes only below a temp directory and never opens a volume. Needs
Windows (the Win32 API) but no pyusb.
"""
import contextlib
import ctypes
import hashlib
import io
import os
import sys
import tempfile
import traceback
import types
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import usb_update as uu  # noqa: E402

USB_MODULES = {"usb", "libusb_package", "scope_usb"} & set(sys.modules)   # must be none: lazy imports

# `:DECode?` status lines: a build from before UPDATE <delay> / REBOOT, normal and in safe mode...
OLD_LINE = "# proto=DMX status=none spb=0.00 events=0 packets=0 hunt=off tries=0 logged=0 rate=250000"
OLD_SAFE_LINE = "# safe mode: patch off until power-off"
# ...and as fw/decode_ui.c writes them now
NEW_LINE = ("# proto=DMX status=ok spb=4.00 events=37 packets=2 hunt=off tries=1 logged=0 rate=1000000 "
            "up=123456 src=CH1 pol=norm warn=0 build=28771234")
SAFE_LINE = "# safe mode: patch off until power-off build=28771234"
# ...and from build 28892151 on, which reports strips (st=<1 while they draw the screen>/...)
STRIPS_LINE = ("# proto=DMX status=none spb=0.00 events=0 packets=0 hunt=off tries=0 logged=0 rate=1000000 "
               "up=123456 src=CH1 pol=norm warn=0 theme=0 sf=0/0 sp=0/0 st=1/3/17/238/5120 build=28892151")
# what usb_update.py prints about strips; every such line starts with "strips"
STRIPS_IDLE = "strips: not drawing (st=0); :DECode X 0 sent so that they cannot start during the update"
STRIPS_ON = "strips are on: switching them off for the update (:DECode X 0)"
STRIPS_OFF = "strips: off"
STRIPS_STAY = ("strips are still on: no st=0 in 5 status reads after :DECode X 0. An update with strips on is "
               "untested, so nothing was armed: the update was not started.")
STRIPS_REMINDER = ("strips were on before the update and were switched off for it; to switch them on again "
                   "send: :DECode X 1")
# what a build that reports st= gets before the update is armed: X 0 whatever st= says, and a look
X0_FIRST = [":DECode?", ":DECode X 0", ":DECode?"]
PACKAGE = bytes(range(256)) * 700 + b"tail"     # 179204 B: several read chunks, not a sector multiple
READ_BACK, RELEASE = uu.sha256_on_disk, uu.release_volume       # the real ones, where World patches them


def check(cond, what):
    if not cond:
        raise AssertionError(what)


def raises(exc, fn, *args, **kw):
    try:
        fn(*args, **kw)
    except exc as e:
        return e
    raise AssertionError(f"{fn.__name__} did not raise {exc.__name__}")


@contextlib.contextmanager
def captured():
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        yield out


def strips_lines(out):
    return [line for line in out.splitlines() if line.startswith("strips")]


def put(path, data):
    with open(path, "wb") as f:
        f.write(data)
    return path


def get(path):
    with open(path, "rb") as f:
        return f.read()


# ---- pure helpers ------------------------------------------------------------------------------

def test_no_usb_import():
    check(not USB_MODULES, f"importing usb_update pulled in {USB_MODULES}")


def test_parse_status():
    check(uu.parse_status(OLD_LINE) == (None, None, False), "old firmware line")
    check(uu.parse_status(OLD_SAFE_LINE) == (None, None, True), "old firmware, safe mode")
    check(uu.parse_status(NEW_LINE) == (28771234, 123456, False), "new firmware line")
    check(uu.parse_status(SAFE_LINE) == (28771234, None, True), "safe mode line")
    check(uu.parse_status(SAFE_LINE.encode() + b"\n") == (28771234, None, True), "safe mode as bytes")
    check(uu.parse_status("# proto=DMX status=ok spb=4.00 events=37 packets=2 hunt=off tries=1 logged=0 "
                          "rate=1000000 src=CH1 pol=norm warn=0 up=123456 build=28771234")
          == (28771234, 123456, False), "the fields in another order")
    reply = (NEW_LINE + "\nDMX 513 slots build=1 up=2\n").encode()
    check(uu.parse_status(reply) == (28771234, 123456, False), "packet lines after the status line")
    check(uu.parse_status(OLD_LINE + "\ntext up=2 build=1\n") == (None, None, False), "only the first line counts")
    check(uu.parse_status("# setup=7 rebuild=9") == (None, None, False), "longer names are other fields")
    check(uu.parse_status("# up=5 build=12ab").build is None, "a build id that is not all digits")
    check(uu.parse_status("") == (None, None, False), "empty reply")


def test_parse_strips():
    check(uu.parse_strips(STRIPS_LINE) is True, "strips draw the screen")
    check(uu.parse_strips(STRIPS_LINE.replace(" st=1/3/17/238/5120", " st=0/3/0/0/0")) is False, "strips off")
    check(uu.parse_strips((STRIPS_LINE + "\n# end\n").encode()) is True, "as bytes, with the end line")
    check(uu.parse_strips("# up=5 st=2/0/0/0/0 build=7") is True, "only 0 is off")
    check(uu.parse_status(STRIPS_LINE) == (28892151, 123456, False), "build= and up= next to st=")
    for line in (NEW_LINE, OLD_LINE, SAFE_LINE, OLD_SAFE_LINE, ""):
        check(uu.parse_strips(line) is None, f"no st= in {line[:24]!r}")
    check(uu.parse_strips(NEW_LINE + "\ntext st=1/3/17/238/5120\n") is None, "only the first line counts")
    check(uu.parse_strips("# last=1/3/17/238/5120 test=1 build=7") is None, "longer names are other fields")
    check(uu.parse_strips("# up=5 st=x/3/0/0/0 build=7") is None, "a first figure that is not a number")


def test_drive_problem():
    with tempfile.TemporaryDirectory() as tmp:
        scope, plain, odd = (os.path.join(tmp, n) for n in ("scope", "plain", "odd"))
        os.makedirs(os.path.join(scope, "system"))
        os.makedirs(plain)
        os.makedirs(odd)
        put(os.path.join(odd, "system"), b"a file, not a directory")
        mb = 1 << 20
        check(uu.drive_problem(scope, 8 * mb) is None, "the scope's drive must qualify")
        check(uu.drive_problem(scope, 8 * mb, uu.DRIVE_REMOVABLE) is None, "explicit removable type")
        check("system" in uu.drive_problem(plain, 8 * mb), "no system directory")
        check("system" in uu.drive_problem(odd, 8 * mb), "system is a file")
        check("MB" in uu.drive_problem(scope, 64 * mb), "64 MB is too big")
        check(uu.drive_problem(scope, 64 * mb - 1) is None, "just below 64 MB")
        check("removable" in uu.drive_problem(scope, 8 * mb, 3), "fixed disk")
        check("removable" in uu.drive_problem(scope, 8 * mb, 4), "network drive")


def test_drive_letter():
    for arg in ("e", "E", "e:", "E:\\"):
        check(uu.drive_letter(arg) == "E", arg)
    for arg in ("", "EE", "1:", "E:/x", "\\\\server\\share"):
        raises(Exception, uu.drive_letter, arg)


def test_verdict():
    S = uu.Status
    ok = lambda *a, **k: uu.verdict(*a, **k)[0]                      # noqa: E731
    check(ok(S(1, 9, False), S(2, 5000, False)), "new build")
    check(ok(S(None, None, False), S(2, 5000, False)), "old firmware -> first build id")
    check(ok(S(None, None, True), S(2, 5000, False)), "old firmware in safe mode -> build id")
    check(ok(S(1, None, True), S(2, 5000, False)), "update from safe mode")
    check(not ok(S(2, None, True), S(2, 5000, False)), "same build from safe mode")
    check(ok(S(2, None, True), S(2, 5000, False), same_ok=True), "same build from safe mode, --same-ok")
    check(not ok(S(2, 9, False), S(2, 5000, False)), "same build")
    msg = uu.verdict(S(2, 9, False), S(2, 5000, False))[1]
    check("same build" in msg and "rejected or not found" in msg, msg)
    check(ok(S(2, 9, False), S(2, 5000, False), same_ok=True), "--same-ok, fresh")
    check(ok(S(2, 9, False), S(2, 59999, False), same_ok=True), "--same-ok, 59.999 s")
    check(not ok(S(2, 9, False), S(2, 60000, False), same_ok=True), "--same-ok, 60 s is not fresh")
    check(not ok(S(2, 9, False), S(2, None, False), same_ok=True), "--same-ok without up=")
    check("cannot tell" in uu.verdict(S(None, None, True), S(None, None, True))[1], "no build id at all")
    # a reply after the restart without build= says nothing about what was installed: never a success
    for new in (S(None, None, False), S(None, 3000, False), S(None, None, True)):
        for same_ok in (False, True):
            msg = uu.verdict(S(2, 9, False), new, same_ok=same_ok)
            check(not msg[0] and "cannot tell" in msg[1] and "changed" not in msg[1], f"no build= after: {new} {msg}")
    msg = uu.verdict(S(2, 900000, False), S(None, 3000, False), reboot=True)
    check(not msg[0] and "cannot tell" in msg[1] and "changed" not in msg[1], f"reboot, no build= after: {msg}")
    check(ok(S(2, 900000, False), S(2, 3000, False), reboot=True), "reboot")
    check(not ok(S(2, 900000, False), S(2, 915000, False), reboot=True), "reboot: still counting up")
    check(not ok(S(2, 900000, False), S(3, 3000, False), reboot=True), "reboot: build changed")
    check(ok(S(2, None, True), S(2, 3000, False), reboot=True), "reboot out of safe mode")
    msg = uu.verdict(S(2, None, True), S(2, None, True), reboot=True)
    check(not msg[0] and "safe mode" in msg[1], f"reboot: still in safe mode: {msg}")
    check(not ok(S(2, 9000, False), S(2, None, False), reboot=True), "reboot: no up=")
    # switched on 10 s before a command it ignored: a small uptime, but older than the command
    check(not ok(S(2, 10000, False), S(2, 27000, False), reboot=True, elapsed_ms=17000), "reboot ignored")
    check(ok(S(2, 10000, False), S(2, 3500, False), reboot=True, elapsed_ms=8500), "reboot of a young scope")
    check(not ok(S(2, 10000, False), S(2, 27000, False), same_ok=True, elapsed_ms=17000), "--same-ok, no restart")


def test_parse_args():
    a = uu.parse_args([])
    check((a.delay, a.drive, a.drive_timeout, a.return_timeout) == (45, None, 30, 150), "defaults")
    check(a.package.replace("\\", "/").endswith("fw/build/usb/Scope.upp") and os.path.isabs(a.package),
          "default package")
    check(not a.same_ok and not a.reboot and a.release, "default switches")
    a = uu.parse_args(["x.upp", "--delay", "240", "--drive", "f:", "--same-ok", "--no-release"])
    check((a.package, a.delay, a.drive, a.same_ok, a.release) == ("x.upp", 240, "F", True, False), "options")
    check(uu.parse_args(["--delay", "10"]).delay == 10 and uu.parse_args(["--reboot"]).reboot, "limits")
    with captured():
        for bad in (["--delay", "9"], ["--delay", "241"], ["--delay", "4.5"], ["--drive", "usb"]):
            check(raises(SystemExit, uu.parse_args, bad).code == 2, f"{bad} accepted")


# ---- copy and read-back on temp files ----------------------------------------------------------

def test_sha256_on_disk():
    with tempfile.TemporaryDirectory() as tmp:
        for size in (0, 1, 4096, 65536, 65537, len(PACKAGE)):
            data = (PACKAGE * 2)[:size]
            path = put(os.path.join(tmp, f"f{size}"), data)
            check(uu.sha256_on_disk(path) == hashlib.sha256(data).hexdigest(), f"{size} bytes")
        raises(OSError, uu.sha256_on_disk, os.path.join(tmp, "missing"))


def test_copy_verified():
    with tempfile.TemporaryDirectory() as tmp:
        src = put(os.path.join(tmp, "src.upp"), PACKAGE)
        dst = put(os.path.join(tmp, "Scope.upp"), b"an older, longer package" * 20000)
        check(uu.copy_verified(src, dst) == hashlib.sha256(PACKAGE).hexdigest(), "digest")
        check(get(dst) == PACKAGE and get(src) == PACKAGE, "content")


def test_copy_mismatch():
    with tempfile.TemporaryDirectory() as tmp:
        src = put(os.path.join(tmp, "src.upp"), PACKAGE)
        dst = os.path.join(tmp, "Scope.upp")
        real_write, writes = uu.write_synced, []

        def damaged(times):                     # the first `times` copies land with one wrong byte
            def write(data, path):
                writes.append(path)
                real_write(data[:-1] + b"?" if len(writes) <= times else data, path)
            return write

        with mock.patch.object(uu, "write_synced", damaged(1)), captured() as out:
            uu.copy_verified(src, dst)
        check(writes == [dst, dst] and get(dst) == PACKAGE, "one bad copy must be retried once")
        check("copying again" in out.getvalue(), out.getvalue())

        del writes[:]
        with mock.patch.object(uu, "write_synced", damaged(9)), captured():
            e = raises(uu.UpdateError, uu.copy_verified, src, dst)
        check(writes == [dst, dst], f"{len(writes)} copies, want 2 and then give up")
        check("2 copies" in str(e), str(e))

        # the same through the read-back alone: a drive that returns something else once
        digests = ["0" * 64]
        reread = lambda path: digests.pop() if digests else hashlib.sha256(get(path)).hexdigest()  # noqa: E731
        with mock.patch.object(uu, "sha256_on_disk", reread), captured():
            check(uu.copy_verified(src, dst) == hashlib.sha256(PACKAGE).hexdigest(), "retry after bad read")


def test_install_package():
    with tempfile.TemporaryDirectory() as tmp:
        src = put(os.path.join(tmp, "src.upp"), PACKAGE)
        root = os.path.join(tmp, "drive") + os.sep
        os.makedirs(os.path.join(root, "system"))
        other = put(os.path.join(root, "system", "keep.bin"), b"not ours")
        dst = os.path.join(root, "Scope.upp")
        size = len(PACKAGE)

        with mock.patch.object(uu, "volume_bytes", lambda r: (8 << 20, size - 1)):
            e = raises(uu.UpdateError, uu.install_package, src, root)
        check("does not fit" in str(e) and not os.path.exists(dst), "too big: must fail before writing")

        with mock.patch.object(uu, "volume_bytes", lambda r: (8 << 20, size)):
            uu.install_package(src, root)
        check(get(dst) == PACKAGE, "exact fit")

        put(dst, b"x" * 1000)                   # an old package counts as room: it is overwritten
        with mock.patch.object(uu, "volume_bytes", lambda r: (8 << 20, size - 1000)):
            uu.install_package(src, root)
        check(get(dst) == PACKAGE, "fit by overwriting")
        check(get(other) == b"not ours" and sorted(os.listdir(root)) == ["Scope.upp", "system"],
              "other files on the drive were touched")


class FakeKernel32:
    """Stand-in for uu.kernel32() in release_volume: records the steps and refuses one of them
    with ERROR_ACCESS_DENIED."""
    HANDLE = 0x5C0BE
    IOCTLS = {0x00090018: "lock", 0x00090020: "dismount"}       # any other code is a KeyError: no eject

    def __init__(self, refuse=None):
        self.refuse, self.steps, self.opened = refuse, [], None

    def step(self, name, handle=HANDLE):
        check(handle == self.HANDLE, f"{name} on handle {handle!r}")
        self.steps.append(name)
        if name == self.refuse:
            ctypes.set_last_error(5)
            return 0
        return 1

    def CreateFileW(self, path, access, share, security, disposition, flags, template):
        self.opened = (path, access, share, security, disposition, flags, template)
        return self.HANDLE if self.step("open") else uu.INVALID_HANDLE

    def FlushFileBuffers(self, handle):
        return self.step("flush", handle)

    def DeviceIoControl(self, handle, code, inbuf, insize, outbuf, outsize, returned, overlapped):
        check((inbuf, insize, outbuf, outsize, overlapped) == (None, 0, None, 0, None) and returned is not None,
              "DeviceIoControl arguments")
        return self.step(self.IOCTLS[code], handle)

    def CloseHandle(self, handle):
        return self.step("close", handle)


def test_release_volume():
    k32 = FakeKernel32()
    with captured() as out:
        uu.release_volume("Q", k32=k32)
    check(k32.steps == ["open", "flush", "lock", "dismount", "close"], k32.steps)
    # the volume itself, read + write, shared read + write, OPEN_EXISTING
    check(k32.opened == ("\\\\.\\Q:", 0xC0000000, 3, None, 3, 0, None), k32.opened)
    check(out.getvalue() == "Q: flushed and dismounted\n", out.getvalue())

    for refuse, steps in (("open", ["open"]), ("flush", ["open", "flush", "close"]),
                          ("lock", ["open", "flush", "lock", "close"]),      # and no dismount unlocked
                          ("dismount", ["open", "flush", "lock", "dismount", "close"])):
        k32 = FakeKernel32(refuse)
        with captured() as out:
            uu.release_volume("Q", k32=k32)                 # must not raise
        text = out.getvalue()
        check(k32.steps == steps, f"{refuse} refused: {k32.steps}")
        check(text.count("\n") == 1 and f"Q: {refuse} of the volume refused (error 5" in text
              and "already verified by the uncached read-back" in text, text)


def test_release_volume_real_calls():
    """The real kernel32 prototypes, on things that cannot be a volume."""
    with captured() as out:
        uu.release_volume("no-such-drive")                  # \\.\no-such-drive: is nobody's drive
    check(out.getvalue().count("\n") == 1 and "open of the volume refused" in out.getvalue(), out.getvalue())

    real = uu.kernel32()
    events = ctypes.WinDLL("kernel32")
    events.CreateEventW.restype = ctypes.c_void_p
    events.CreateEventW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p)
    # the "volume" is an event object: the real file calls on it fail before they reach any driver
    for flush, refused in ((real.FlushFileBuffers, "flush"), (lambda handle: 1, "lock")):
        k32 = types.SimpleNamespace(CreateFileW=lambda *args: events.CreateEventW(None, 1, 0, None),
                                    FlushFileBuffers=flush, DeviceIoControl=real.DeviceIoControl,
                                    CloseHandle=real.CloseHandle)
        with captured() as out:
            uu.release_volume("Q", k32=k32)
        check(f"Q: {refused} of the volume refused" in out.getvalue(), out.getvalue())


def test_windows_drive_queries():
    here = os.path.abspath(tempfile.gettempdir())
    letter = os.path.splitdrive(here)[0][:1].upper()
    if not letter.isalpha():                    # temp directory on a network share
        return
    check(letter in uu.logical_drives(), f"{letter} not in {sorted(uu.logical_drives())}")
    check(uu.drive_type(uu.drive_root(letter)) in range(2, 7), "GetDriveTypeW of the temp drive")
    total, free = uu.volume_bytes(here)
    check(0 < free <= total, "disk usage")


# ---- the whole flow against a simulated scope --------------------------------------------------

class World:
    """A scope that behaves as usb_update.py expects, on a fake clock. Its drive is a temp
    directory that shows up as drive Q:. Stands in for time, pyusb, scope_usb and the drive
    queries; `quirks` switch on the ways a real run can go wrong."""
    LETTER = "Q"

    def __init__(self, tmp, build=100, new_build=101, **quirks):
        self.q = dict(mounts=True, mount_s=4.0, copy_s=0.0, boot_s=20.0, restarts=True, accepts=True,
                      reboots=True, deaf=0, up_s=123.456, stock=None, safe=False,
                      strips=False, meter=False, x0_ignored=False, x0_late=0, x0_deaf=0)
        self.q.update(quirks)
        self.root = os.path.join(tmp, "drive") + os.sep
        os.makedirs(os.path.join(self.root, "system"))
        put(os.path.join(self.root, "system", "keep.bin"), b"not ours")
        self.src = put(os.path.join(tmp, "new.upp"), PACKAGE)
        self.build, self.new_build = build, new_build     # None: a firmware from before build=
        self.safe = self.q["safe"]              # safe mode; a restart of the current firmware ends it
        # the strips switch (X 1 / X 0, kept with the settings); None: a build from before strips,
        # without st=. st= is not the switch: it says whether strips draw right now (drawing())
        self.switch = self.q["strips"]
        self.x0_late = 0                        # after X 0: the status lines that still say st=1
        self.now = self.t0 = 5000.0
        self.booted = self.now - self.q["up_s"]
        self.away = None                        # (from, to): the control device is off the bus
        self.armed = None                       # (from, to): the scope is a drive; it restarts at `to`
        self.sent, self.released, self.installed = [], [], None

    # time
    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        if self.armed and self.now >= self.armed[1]:        # the restart: the bootloader's turn
            path = os.path.join(self.root, "Scope.upp")
            if os.path.isfile(path):
                data = get(path)
                os.remove(path)                 # it deletes the package after every attempt
                if self.q["accepts"]:
                    self.installed, self.build = data, self.new_build
                    self.switch = False         # the package's build reports st=; an install starts with strips off
            self.safe = self.safe and self.build is None
            self.booted = self.away[1] - 1.0
            self.armed = None

    # USB
    def control_present(self):
        return not (self.away and self.away[0] <= self.now < self.away[1])

    def usb_find(self, ids):
        if ids == (0x5345, 0x1234):
            return object() if self.control_present() else None
        if ids == (0x28E9, 0x0285):
            return object() if self.armed and self.now < self.armed[1] else None
        raise AssertionError(f"unexpected USB id {ids}")

    def command(self, cmd):
        check(self.control_present(), f"{cmd} sent to a scope that is not there")
        self.sent.append(cmd)
        words = cmd.split(" ")
        if words[:2] == [":DECode", "UPDATE"]:
            check(not self.armed, "a second UPDATE (the firmware ignores it: the restart time would be off)")
            # strips could start while it is armed, whatever st= said: untested on hardware
            check(not self.switch, "UPDATE while the strips switch is on (X 0 must come first)")
            end = self.now + int(words[2]) if self.q["restarts"] else float("inf")
            self.armed, self.away = (self.now, end), (self.now, end + self.q["boot_s"])
        elif cmd == ":DECode REBOOT" and self.q["reboots"] and self.build is not None:
            self.away, self.booted, self.safe = (self.now + 0.5, self.now + 6.0), self.now + 5.0, False
        elif cmd == ":DECode X 0" and self.switch and not self.q["x0_ignored"]:
            self.switch, self.x0_late = False, self.q["x0_late"]
        elif cmd == ":DECode X 1" and self.switch is not None:
            self.switch, self.x0_late = True, 0

    def drawing(self):
        """st=1 (fw/strips.c): the switch is on, scope mode, 10 s or more after the start."""
        return bool(self.switch) and not self.q["meter"] and self.now - self.booted >= 10.0

    def strips_fields(self):
        """What a build with strips reports before build=. After X 0 the next `x0_late` status
        lines still say st=1: the display pass that lets go of the screen has not come yet."""
        if self.switch is None:
            return ""
        late = self.x0_late > 0
        if late:
            self.x0_late -= 1
        return " theme=0 sf=0/0 sp=0/0 st=" + ("1/3/17/238/5120" if late or self.drawing() else "0/3/0/0/0")

    def status(self):
        if self.build is None:
            return (OLD_SAFE_LINE if self.safe else OLD_LINE) + "\n"
        if self.safe:
            return f"# safe mode: patch off until power-off build={self.build}\n"
        up = int((self.now - self.booted) * 1000)
        return (f"# proto=DMX status=none spb=0.00 events=0 packets=0 hunt=off tries=0 logged=0 "
                f"rate=250000 up={up} src=CH1 pol=norm warn=0{self.strips_fields()} build={self.build}\n")

    def modules(self):
        world = self

        class USBError(Exception):
            pass

        class Scope:
            def __init__(self):
                if not world.control_present():
                    sys.exit("scope not found")
                self.dev = object()

            def send(self, cmd):
                world.command(cmd)

            def query_text(self, cmd):
                world.command(cmd)
                if world.away and world.q["deaf"]:          # after the restart only
                    world.q["deaf"] -= 1
                    raise USBError("timed out")
                if world.q["x0_deaf"] and ":DECode X 0" in world.sent:      # the reads after X 0 only
                    world.q["x0_deaf"] -= 1
                    raise USBError("timed out")
                if world.q["stock"] == "silent":            # a firmware without :DECode
                    raise USBError("timed out")
                if world.q["stock"]:
                    return world.q["stock"].encode("ascii")
                return world.status().encode("ascii")

        core = types.SimpleNamespace(
            USBError=USBError, find=lambda idVendor, idProduct, backend=None: world.usb_find((idVendor, idProduct)))
        util = types.SimpleNamespace(dispose_resources=lambda dev: None)
        return {"usb": types.SimpleNamespace(core=core, util=util), "usb.core": core, "usb.util": util,
                "libusb_package": types.SimpleNamespace(get_libusb1_backend=lambda: None),
                "scope_usb": types.SimpleNamespace(Scope=Scope)}

    # the drive
    def mounted(self):
        return bool(self.q["mounts"] and self.armed
                    and self.armed[0] + self.q["mount_s"] <= self.now < self.armed[1])

    def letters(self):
        return {"C", "D"} | ({self.LETTER} if self.mounted() else set())

    def volume_bytes(self, root):
        if not self.mounted():
            raise OSError(21, "The device is not ready")
        return 8 << 20, 7 << 20

    def read_back(self, path):
        self.sleep(self.q["copy_s"])            # a slow drive
        return READ_BACK(path)

    def release(self, letter):                  # in place of release_volume: no volume is opened
        self.released.append(letter)

    def run(self, *argv):
        """usb_update.main(argv) in this world -> (exit code, everything it printed)."""
        argv = list(argv) if "--reboot" in argv else [self.src, *argv]
        with mock.patch.dict(sys.modules, self.modules()), captured() as out, \
             mock.patch.multiple(uu, time=self, logical_drives=self.letters, drive_type=lambda root: 2,
                                 drive_root=lambda letter: self.root, volume_bytes=self.volume_bytes,
                                 sha256_on_disk=self.read_back, release_volume=self.release):
            try:
                code = uu.main(argv)
            except SystemExit as e:
                code = e.code
        return code, out.getvalue()

    def drive_files(self):
        return sorted(os.listdir(self.root))


def test_flow_update():
    with tempfile.TemporaryDirectory() as tmp:
        w = World(tmp)
        code, out = w.run()
        check(code == 0, out)
        check(w.sent == X0_FIRST + [":DECode UPDATE 45", ":DECode?"], w.sent)
        check(w.installed == PACKAGE, "the bootloader did not get the package")
        check(w.released == ["Q"], f"released {w.released}")
        check(get(os.path.join(w.root, "system", "keep.bin")) == b"not ours", "another file was touched")
        check("build before: 100" in out and "build after:  101" in out and "up=" in out, out)
        check("WARNING" not in out, out)

        w = World(os.path.join(tmp, "b"))
        code, out = w.run("--delay", "240", "--no-release")
        check(code == 0 and w.sent[3] == ":DECode UPDATE 240" and w.released == [], out)


def test_flow_same_build():
    with tempfile.TemporaryDirectory() as tmp:
        w = World(tmp, accepts=False)
        code, out = w.run()
        check(code == 1 and "same build (100)" in out and "rejected or not found" in out, out)
        w = World(os.path.join(tmp, "b"), accepts=False)
        code, out = w.run("--same-ok")
        check(code == 0, out)


def test_flow_no_build_after_the_restart():
    """The scope comes back, but its status line has no build= (another firmware, a reply cut short): the tool
    cannot tell whether the package went in, so it says so and fails, also with --same-ok."""
    with tempfile.TemporaryDirectory() as tmp:
        for name, argv in (("a", ()), ("b", ("--same-ok",))):
            w = World(os.path.join(tmp, name), new_build=None)
            code, out = w.run(*argv)
            check(w.installed == PACKAGE, "the world did not install the package")
            check(code == 1 and "build after:  none reported" in out and "cannot tell" in out, out)
            check("the build changed" not in out and "was installed" not in out.replace("whether the package was "
                                                                                       "installed", ""), out)


def test_flow_no_drive():
    with tempfile.TemporaryDirectory() as tmp:
        w = World(tmp, mounts=False)
        code, out = w.run()
        check(code == 1 and "no scope drive within 30 s" in out and "comes back unchanged" in out, out)
        check("no usable drive letter" in out, out)
        check(w.sent == X0_FIRST + [":DECode UPDATE 45"], w.sent)
        check(30 <= w.now - w.t0 <= 31, f"gave up after {w.now - w.t0} s")
        check(w.drive_files() == ["system"] and w.released == [], "something was written or released")


def test_flow_forced_drive():
    with tempfile.TemporaryDirectory() as tmp:
        w = World(tmp)
        code, out = w.run("--drive", "q:")
        check(code == 0 and w.installed == PACKAGE and w.released == ["Q"], out)
        w = World(os.path.join(tmp, "b"))
        code, out = w.run("--drive", "c")
        check(code == 1 and "in use" in out and w.sent == [], f"{w.sent} {out}")


def test_flow_too_late():
    with tempfile.TemporaryDirectory() as tmp:
        w = World(tmp, mount_s=7.0)            # the drive shows up 3 s before the restart
        code, out = w.run("--delay", "10")
        check(code == 1 and "too late" in out and w.drive_files() == ["system"], out)


def test_flow_slow_copy():
    with tempfile.TemporaryDirectory() as tmp:
        w = World(tmp, copy_s=3.0)             # drive after 4 s, copy done 3 s before the restart
        code, out = w.run("--delay", "10")
        check(code == 0 and "WARNING" in out and "raced the copy" in out, out)
        check(w.released == ["Q"], "the volume must still be released")


def test_flow_bad_copy():
    with tempfile.TemporaryDirectory() as tmp:
        w = World(tmp)
        w.read_back = lambda path: "0" * 64    # the drive never returns what was written
        code, out = w.run()
        check(code == 1 and "copy to" in out and "2 copies" in out, out)
        check(w.sent == X0_FIRST + [":DECode UPDATE 45"] and w.released == [], f"{w.sent} {w.released}")


def test_flow_missing_package():
    with tempfile.TemporaryDirectory() as tmp:
        w = World(tmp)
        os.remove(w.src)
        code, out = w.run()
        check(code == 1 and "not a package file" in out and w.sent == [], f"{w.sent} {out}")


def test_flow_old_firmware():
    with tempfile.TemporaryDirectory() as tmp:
        w = World(tmp, build=None)             # no build=: None -> 101 counts as changed
        code, out = w.run()
        check(code == 0 and "may not restart by itself" in out, out)

        w = World(os.path.join(tmp, "b"), build=None, restarts=False)    # ...and nobody power-cycles it
        code, out = w.run()
        check(code == 1 and "did not come back" in out and "still in drive mode" in out, out)
        check(194 <= w.now - w.t0 <= 198, f"gave up {w.now - w.t0} s after the command, want 45 + 150")
        check(get(os.path.join(w.root, "Scope.upp")) == PACKAGE, "the package must stay on the drive")

        w = World(os.path.join(tmp, "c"), build=None, safe=True, restarts=False)     # its safe mode: no build=
        code, out = w.run()
        check(code == 1 and w.sent == [":DECode?", ":DECode UPDATE 45"], f"{w.sent} {out}")
        check("none reported (safe mode)" in out and "may not restart by itself" in out, out)


def test_flow_safe_mode():
    with tempfile.TemporaryDirectory() as tmp:
        w = World(tmp, safe=True)              # safe mode reports its build; the restart ends it
        code, out = w.run()
        check(code == 0 and w.sent == [":DECode?", ":DECode UPDATE 45", ":DECode?"], f"{w.sent} {out}")
        check("build before: 100 (safe mode)" in out and "build after:  101  (up=" in out, out)

        w = World(os.path.join(tmp, "b"), safe=True, accepts=False)      # the package was rejected
        code, out = w.run()
        check(code == 1 and "same build (100)" in out, out)
        w = World(os.path.join(tmp, "c"), safe=True, accepts=False)
        code, out = w.run("--same-ok")
        check(code == 0, out)

        w = World(os.path.join(tmp, "d"), safe=True)
        code, out = w.run("--reboot")
        check(code == 0 and w.sent == [":DECode?", ":DECode REBOOT", ":DECode?"], f"{w.sent} {out}")
        check("build before: 100 (safe mode)" in out and "build after:  100  (up=" in out, out)

        w = World(os.path.join(tmp, "e"), safe=True, reboots=False)      # REBOOT ignored: still safe mode
        code, out = w.run("--reboot")
        check(code == 1 and "safe mode, which a restart ends" in out, out)


def test_flow_release_refused():
    with tempfile.TemporaryDirectory() as tmp:
        w = World(tmp)                         # the real release_volume on a kernel32 that refuses the lock
        k32 = FakeKernel32("lock")
        w.release = lambda letter: RELEASE(letter, k32=k32)
        code, out = w.run()
        check(code == 0 and w.installed == PACKAGE, out)
        check(k32.opened[0] == "\\\\.\\Q:" and k32.steps == ["open", "flush", "lock", "close"], k32.steps)
        check("Q: lock of the volume refused" in out and "already verified" in out, out)

        w = World(os.path.join(tmp, "b"))      # even a bug in that step must not fail the update

        def broken(letter):
            raise ctypes.ArgumentError("argument 2: wrong type")
        w.release = broken
        code, out = w.run()
        check(code == 0 and w.installed == PACKAGE, out)
        check("Q: release failed" in out and "already verified" in out and "build after:  101" in out, out)


def test_flow_query_retry():
    with tempfile.TemporaryDirectory() as tmp:
        w = World(tmp, deaf=2)
        code, out = w.run()
        check(code == 0 and w.sent[4:] == [":DECode?"] * 3, f"{w.sent} {out}")
        w = World(os.path.join(tmp, "b"), deaf=99)
        code, out = w.run()
        check(code == 1 and "does not answer" in out, out)


def test_flow_reboot():
    with tempfile.TemporaryDirectory() as tmp:
        w = World(tmp)
        code, out = w.run("--reboot")
        check(code == 0 and w.sent == [":DECode?", ":DECode REBOOT", ":DECode?"], f"{w.sent} {out}")
        check(w.drive_files() == ["system"] and w.released == [], "--reboot touched the drive")

        for name, up_s in (("b", 900.0), ("b2", 10.0)):     # ignored, also by a scope just switched on
            w = World(os.path.join(tmp, name), reboots=False, up_s=up_s)
            code, out = w.run("--reboot")
            check(code == 1 and "did not leave USB" in out and "did not restart" in out, out)

        w = World(os.path.join(tmp, "b3"), up_s=4.0)        # restarting a scope that has just started
        code, out = w.run("--reboot")
        check(code == 0, out)

        for name, safe in (("c", False), ("c2", True)):     # old firmware reads REBOOT as RUN, or ignores it
            w = World(os.path.join(tmp, name), build=None, safe=safe)
            code, out = w.run("--reboot")
            check(code == 1 and w.sent == [":DECode?"] and "predates" in out, f"{w.sent} {out}")


def test_flow_scope_absent():
    with tempfile.TemporaryDirectory() as tmp:
        w = World(tmp)
        w.away = (0, float("inf"))
        code, out = w.run()
        check(code not in (0, None) and w.sent == [], f"{code!r} {w.sent}")


def test_flow_not_patched():
    with tempfile.TemporaryDirectory() as tmp:
        for name, stock in (("a", "silent"), ("b", "1.000e-03\n")):      # nothing but the query goes out
            for argv in ((), ("--reboot",)):
                w = World(os.path.join(tmp, name + str(len(argv))), stock=stock)
                code, out = w.run(*argv)
                check(code == 1 and w.sent == [":DECode?"] and ":DECode?" in out, f"{w.sent} {out}")


# ---- strips: off before the update is armed, never on again by the tool ------------------------

def test_world_strips():
    """The simulated scope itself: the strips switch, what st= says of it, X 0 / X 1, the quirks."""
    with tempfile.TemporaryDirectory() as tmp:
        w = World(tmp, strips=True)
        check(w.status().endswith(" warn=0 theme=0 sf=0/0 sp=0/0 st=1/3/17/238/5120 build=100\n"), w.status())
        raises(AssertionError, w.command, ":DECode UPDATE 45")      # no test may arm it like this
        w.command(":DECode X 0")
        check(w.switch is False and " st=0/" in w.status() and " st=0/" in w.status(), "X 0")
        w.command(":DECode X 1")
        check(w.switch is True and " st=1/" in w.status(), "X 1")

        w = World(os.path.join(tmp, "b"), strips=True, meter=True)  # the switch is on, st=0: multimeter mode
        check(w.switch is True and " st=0/" in w.status(), w.status())
        raises(AssertionError, w.command, ":DECode UPDATE 45")      # ...nor like this
        w = World(os.path.join(tmp, "c"), strips=True, up_s=9.8)    # ...and the first 10 s after a start
        check(w.switch is True and " st=0/" in w.status(), w.status())
        raises(AssertionError, w.command, ":DECode UPDATE 45")
        w.sleep(0.5)
        check(" st=1/" in w.status(), "strips start 10 s after the start")
        w.command(":DECode X 0")
        check(w.switch is False and " st=0/" in w.status(), "X 0")
        w.command(":DECode UPDATE 45")                              # X 0 first: this is the way

        w = World(os.path.join(tmp, "d"), strips=True, x0_ignored=True)
        w.command(":DECode X 0")
        check(w.switch is True and " st=1/" in w.status(), "X 0 ignored")
        w = World(os.path.join(tmp, "e"), strips=True, x0_late=2)
        w.command(":DECode X 0")
        check(w.switch is False, "X 0, st=0 two lines late")
        check([" st=1/" in w.status() for _ in range(4)] == [True, True, False, False], "X 0 two lines late")
        w = World(os.path.join(tmp, "f"), strips=None)              # a build from before strips
        w.command(":DECode X 1")
        check(w.switch is None and w.status().endswith(" warn=0 build=100\n"), w.status())
        w = World(os.path.join(tmp, "g"))                           # the default: a build with strips, off
        w.command(":DECode X 0")
        check(w.switch is False and " st=0/" in w.status(), w.status())


def test_flow_strips_on():
    with tempfile.TemporaryDirectory() as tmp:
        w = World(tmp, strips=True)            # off first, then the update; the tool never sends X 1
        code, out = w.run()
        check(code == 0 and w.installed == PACKAGE, out)
        check(w.sent == [":DECode?", ":DECode X 0", ":DECode?", ":DECode UPDATE 45", ":DECode?"], w.sent)
        lines = out.splitlines()
        check(strips_lines(out) == [STRIPS_ON, STRIPS_OFF, STRIPS_REMINDER] and lines[-1] == STRIPS_REMINDER, out)
        check(lines.index(STRIPS_OFF) < lines.index("sent :DECode UPDATE 45, waiting for the scope's drive"), out)
        check("build before: 100" in out and "build after:  101" in out and w.released == ["Q"], out)

        # st=0 shows two status lines late, or two of the reads get no reply: read again, then arm
        for name, quirk in (("b", dict(x0_late=2)), ("c", dict(x0_deaf=2))):
            w = World(os.path.join(tmp, name), strips=True, **quirk)
            code, out = w.run("--delay", "60")
            check(code == 0 and w.installed == PACKAGE, out)
            check(w.sent == [":DECode?", ":DECode X 0"] + [":DECode?"] * 3 + [":DECode UPDATE 60", ":DECode?"],
                  w.sent)
            check(strips_lines(out) == [STRIPS_ON, STRIPS_OFF, STRIPS_REMINDER], out)


def test_flow_strips_idle():
    with tempfile.TemporaryDirectory() as tmp:
        # st=0 does not say that the switch is off, so X 0 goes out all the same before the update
        # is armed: the switch off; on in multimeter mode; on in the first 10 s after the start
        for name, how in (("a", dict()), ("b", dict(strips=True, meter=True)), ("c", dict(strips=True, up_s=4.0))):
            w = World(os.path.join(tmp, name), **how)
            check(" st=0/" in w.status(), w.status())
            code, out = w.run()
            check(code == 0 and w.installed == PACKAGE, out)
            check(w.sent == X0_FIRST + [":DECode UPDATE 45", ":DECode?"], w.sent)
            check(strips_lines(out) == [STRIPS_IDLE] and ":DECode X 1" not in out, out)      # no reminder
            check(out.index(STRIPS_IDLE) < out.index("sent :DECode UPDATE 45, waiting"), out)

        # it is X 0 that switches off, not the install; and no reminder after a failure either
        w = World(os.path.join(tmp, "d"), strips=True, meter=True, mounts=False)
        code, out = w.run()
        check(code == 1 and w.sent == X0_FIRST + [":DECode UPDATE 45"] and w.switch is False, f"{w.sent} {out}")
        check(strips_lines(out) == [STRIPS_IDLE] and "no scope drive within 30 s" in out, out)

        # st=1 for two status lines after X 0 (strips had just started), or two reads without a
        # reply: read again, then arm
        for name, how in (("e", dict(strips=True, up_s=9.8, x0_late=2)), ("f", dict(x0_deaf=2))):
            w = World(os.path.join(tmp, name), **how)
            code, out = w.run()
            check(code == 0 and w.installed == PACKAGE, out)
            check(w.sent == [":DECode?", ":DECode X 0"] + [":DECode?"] * 3 + [":DECode UPDATE 45", ":DECode?"],
                  w.sent)
            check(strips_lines(out) == [STRIPS_IDLE], out)


def test_flow_strips_unknown():
    with tempfile.TemporaryDirectory() as tmp:
        # no st= in the status line: a build from before strips, one from before build=, safe mode
        for name, how in (("a", dict(strips=None)), ("b", dict(build=None)), ("c", dict(safe=True)),
                          ("d", dict(safe=True, strips=None))):
            w = World(os.path.join(tmp, name), **how)
            check(" st=" not in w.status(), w.status())
            code, out = w.run()
            check(code == 0 and w.installed == PACKAGE, out)
            check(w.sent == [":DECode?", ":DECode UPDATE 45", ":DECode?"], w.sent)
            check(strips_lines(out) == [] and "DECode X" not in out, out)


def test_flow_strips_stay_on():
    with tempfile.TemporaryDirectory() as tmp:
        # X 0 changes nothing, or no status line comes after it: give up before anything is armed.
        # From st=1, and from st=0 (9.8 s after the start: strips start before the next status line)
        for name, how, first in (("a", dict(strips=True, x0_ignored=True), STRIPS_ON),
                                 ("b", dict(strips=True, x0_deaf=99), STRIPS_ON),
                                 ("c", dict(strips=True, up_s=9.8, x0_ignored=True), STRIPS_IDLE),
                                 ("d", dict(x0_deaf=99), STRIPS_IDLE)):
            w = World(os.path.join(tmp, name), **how)
            code, out = w.run()
            check(code == 1 and w.sent == [":DECode?", ":DECode X 0"] + [":DECode?"] * 5, f"{w.sent} {out}")
            check(w.armed is None and w.away is None, "the scope was armed")
            check(strips_lines(out) == [first, STRIPS_STAY] and out.splitlines()[-1] == STRIPS_STAY, out)
            check(w.drive_files() == ["system"] and w.released == [] and w.installed is None, "the drive was used")
            check(w.now - w.t0 == 2.5, f"gave up after {w.now - w.t0} s")


def test_flow_strips_failed_update():
    with tempfile.TemporaryDirectory() as tmp:
        # switched off, and then the update fails: the reminder comes all the same, before the error
        for name, quirk, error in (("a", dict(accepts=False), "same build (100)"),
                                   ("b", dict(mounts=False), "no scope drive within 30 s")):
            w = World(os.path.join(tmp, name), strips=True, **quirk)
            code, out = w.run()
            check(code == 1 and w.sent[:4] == [":DECode?", ":DECode X 0", ":DECode?", ":DECode UPDATE 45"],
                  f"{w.sent} {out}")
            check(strips_lines(out) == [STRIPS_ON, STRIPS_OFF, STRIPS_REMINDER], out)
            check(out.index(STRIPS_REMINDER) < out.index(error) and ":DECode X 1" not in w.sent, out)


def test_flow_strips_reboot():
    with tempfile.TemporaryDirectory() as tmp:
        # --reboot arms nothing: as before, whatever strips do (drawing, switched on but idle, off)
        for name, how in (("a", dict(strips=True)), ("b", dict(strips=True, meter=True)), ("c", dict())):
            w = World(os.path.join(tmp, name), **how)
            code, out = w.run("--reboot")
            check(code == 0 and w.sent == [":DECode?", ":DECode REBOOT", ":DECode?"], f"{w.sent} {out}")
            check(strips_lines(out) == [] and w.switch is how.get("strips", False), out)


def main():
    tests = [(name, fn) for name, fn in globals().items() if name.startswith("test_") and callable(fn)]
    failed = []
    for name, fn in tests:
        try:
            fn()
        except Exception:
            failed.append(name)
            print(f"FAIL {name}\n{traceback.format_exc()}")
    if failed:
        print(f"{len(failed)} of {len(tests)} tests failed: {' '.join(failed)}")
        return 1
    print("all passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
