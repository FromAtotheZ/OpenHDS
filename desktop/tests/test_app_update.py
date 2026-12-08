"""The firmware update: the package check, the drive side, and the whole sequence with its failure
paths. Everything here runs against a simulated scope and a simulated drive - a temp folder - as
tools/test_usb_update.py does for the command-line tool. No test opens USB, a drive letter or a volume.
"""
import contextlib
import ctypes
import hashlib
import io
import os
import re
import shutil
import struct
import sys
import tempfile
import types
import unittest
import zlib
from unittest import mock

import app_helpers as ah

from scopeapp import drive, links, package, simbench
from scopeapp.connection import ConnectionPolicy
from scopeapp.simdrive import SimDrives
from scopeapp.updater import Status, Timing, Updater, judge, verdict

OLD, NEW = 28853997, 28861502
SPEED = 100.0                   # the simulated scope and every wait of the update run this much faster
PROJECT_PACKAGE = os.path.join(ah.helpers.PROJECT, "fw", "build", "usb", "Scope.upp")


def put(path, data):
    with open(path, "wb") as f:
        f.write(data)
    return path


def get(path):
    with open(path, "rb") as f:
        return f.read()


class TempCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="scopeapp_update_")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def package_file(self, build=NEW, name="new.upp", **kw):
        return put(os.path.join(self.tmp, name), package.pack(package.app_with_build(build), **kw))


class Packages(TempCase):
    def test_a_package_says_what_is_in_it(self):
        path = self.package_file()
        p = package.read(path)
        self.assertEqual((p.version, p.model, p.build, p.has_fpga), ("V2.5.1", "HDS2202S_LS", NEW, False))
        self.assertEqual((p.size, p.path), (os.path.getsize(path), os.path.abspath(path)))
        self.assertEqual(p.sha256, hashlib.sha256(get(path)).hexdigest())
        self.assertEqual(p.app_size, 4096)

    def test_a_package_without_a_patch_has_no_build_number(self):
        p = package.read(self.package_file(build=None))
        self.assertIsNone(p.build)
        with_fpga = put(os.path.join(self.tmp, "full.upp"), package.pack(package.app_with_build(NEW), fpga=bytes(1000)))
        self.assertTrue(package.read(with_fpga).has_fpga)

    def test_what_is_no_intact_package_is_refused_with_the_reason(self):
        good = get(self.package_file())
        plain = bytearray(package.decode(good))

        def repacked(change):
            p = bytearray(plain)
            change(p)
            struct.pack_into("<I", p, 0, zlib.crc32(bytes(p[4:])))
            return package.encode(p)
        cases = {
            "file CRC": good[:-1] + bytes([good[-1] ^ 1]),
            "no package size": b"short",
            "not an UpgradePack": repacked(lambda p: p.__setitem__(slice(0x14, 0x1F), b"SomethingEl")),
            "CRC of the application": repacked(lambda p: struct.pack_into("<I", p, 0x6C, 12345)),
            "no application": repacked(lambda p: p.__setitem__(slice(0x60, 0xA0), bytes(0x40))),
            "does not describe": repacked(lambda p: struct.pack_into("<I", p, 0x68, 10 ** 7)),
            "after the application": repacked(lambda p: p.extend(b"more")),
        }
        for words, data in cases.items():
            with self.assertRaises(package.PackageError, msg=words) as caught:
                package.parse(data)
            self.assertIn(words, str(caught.exception))
        with self.assertRaises(package.PackageError):
            package.read(os.path.join(self.tmp, "missing.upp"))
        with self.assertRaises(package.PackageError):
            package.read(self.tmp)                              # a folder
        with self.assertRaises(package.PackageError):
            package.read(put(os.path.join(self.tmp, "empty.upp"), b""))

    def test_the_scope_it_is_for(self):
        ident = types.SimpleNamespace(model="HDS2202S_LS", idn="OWON,HDS2202S,SIM00001,V2.5.1")
        self.assertEqual(package.mismatch(package.read(self.package_file()), ident), "")
        other = package.read(self.package_file(model="HDS272S", name="other.upp"))
        self.assertIn("made for HDS272S", package.mismatch(other, ident))
        older = package.read(self.package_file(version="V2.4.0", name="older.upp"))
        self.assertIn("V2.4.0", package.mismatch(older, ident))
        self.assertIn("no scope", package.mismatch(other, None))

    def test_the_model_name_and_the_major_version_must_be_the_scopes(self):
        """The bootloader takes a package only for the scope's own internal model name and the major
        version it runs; the app says why before anything is armed. The file name counts for nothing."""
        def ident(model, idn):
            return types.SimpleNamespace(model=model, idn=idn)
        hds2102s = ident("HDS2102S_LS", "OWON,HDS2102S,SIM00001,V4.7.1")
        mine = package.read(self.package_file(model="HDS2102S_LS", version="V4.7.1", name="mine.upp"))
        self.assertEqual(package.mismatch(mine, hds2102s), "")
        for model in ("HDS2202S_LS", "HDS2102SE_LS", "HDS2102_LS", "HDS2102S"):     # same board line or not: another name
            other = package.read(self.package_file(model=model, version="V4.7.1", name="other.upp"))
            self.assertIn(f"made for {model}, the scope says it is HDS2102S_LS", package.mismatch(other, hds2102s))
        named = package.read(self.package_file(name="HDS2102S_LS_V4.7.1_build28935677.upp"))      # inside: HDS2202S_LS
        self.assertIn("made for HDS2202S_LS", package.mismatch(named, hds2102s))
        v2 = package.read(self.package_file(model="HDS2102S_LS", version="V2.5.1", name="v2.upp"))
        why = package.mismatch(v2, hds2102s)
        for words in ("made from stock firmware V2.5.1", "the scope runs V4.7.1", "bootloader", "V4.x"):
            self.assertIn(words, why)
        v8 = package.read(self.package_file(model="HDS242S_1", version="V8.8.2", name="v8.upp"))
        self.assertEqual(package.mismatch(v8, ident("HDS242S_1", "OWON,HDS242S,SIM00001,V8.8.2")), "")
        self.assertIn("takes only a V4.x package", package.mismatch(v8, ident("HDS242S_1", "OWON,HDS242S,SIM00001,V4.7.1")))
        unreadable = package.read(self.package_file(model="HDS2102S_LS", version="4.7.1", name="odd.upp"))
        self.assertIn("major version", package.mismatch(unreadable, hds2102s))
        self.assertIn("major version", package.mismatch(mine, ident("HDS2102S_LS", "OWON,HDS2102S,SIM00001")))
        self.assertIn("V4.6.0", package.mismatch(mine, ident("HDS2102S_LS", "OWON,HDS2102S,SIM00001,V4.6.0")))

    def test_encode_and_decode_are_the_tools(self):
        data = bytes(range(256)) * 3
        self.assertEqual(package.decode(package.encode(data)), data)
        self.assertEqual(package.encode(b"\x00" * 8), package.KEY)

    @unittest.skipUnless(os.path.isfile(PROJECT_PACKAGE), "fw/build/usb/Scope.upp not built")
    def test_the_projects_own_package_is_read(self):
        p = package.read(PROJECT_PACKAGE)                       # read only
        self.assertEqual((p.version, p.model, p.has_fpga), ("V2.5.1", "HDS2202S_LS", False))
        self.assertIn(p.app_size, (458684, 0x70800))             # the stock length, or the whole slot (step 5a on)
        self.assertGreater(p.build, 28_000_000)


class FakeDrives:
    """A folder as the scope's drive, always there, for the drive functions on their own."""

    def __init__(self, folder, letter="Q", total=8 << 20, free=7 << 20, kind=2):
        self.folder, self.letter, self.total, self.free, self._kind = folder, letter, total, free, kind
        self.there = True
        self.digests = []                                       # wrong answers for the next read-backs

    def letters(self):
        return {"C", "D"} | ({self.letter} if self.there else set())

    def root(self, letter):
        return self.folder + os.sep if letter == self.letter else letter + ":\\nowhere\\"

    def kind(self, root):
        return self._kind

    def space(self, root):
        if not self.there:
            raise OSError(21, "The device is not ready")
        return self.total, self.free

    def digest(self, path, progress=None):
        data = get(path)
        if progress:
            progress(len(data), len(data))
        return self.digests.pop() if self.digests else hashlib.sha256(data).hexdigest()


PACKAGE_BYTES = bytes(range(256)) * 700 + b"tail"               # several chunks, not a sector multiple


class Drives(TempCase):
    def scope_drive(self, name="drive"):
        folder = os.path.join(self.tmp, name)
        os.makedirs(os.path.join(folder, "system"))
        put(os.path.join(folder, "system", "keep.bin"), b"not ours")
        return folder

    def test_drive_problem(self):
        scope, plain, odd = (os.path.join(self.tmp, n) for n in ("scope", "plain", "odd"))
        os.makedirs(os.path.join(scope, "system"))
        os.makedirs(plain)
        os.makedirs(odd)
        put(os.path.join(odd, "system"), b"a file, not a directory")
        mb = 1 << 20
        self.assertIsNone(drive.drive_problem(scope, 8 * mb))
        self.assertIn("system", drive.drive_problem(plain, 8 * mb))
        self.assertIn("system", drive.drive_problem(odd, 8 * mb))
        self.assertIn("MB", drive.drive_problem(scope, 64 * mb))
        self.assertIsNone(drive.drive_problem(scope, 64 * mb - 1))
        self.assertIn("removable", drive.drive_problem(scope, 8 * mb, 3))          # a fixed disk
        self.assertIn("removable", drive.drive_problem(scope, 8 * mb, 4))          # a network drive

    def test_the_scopes_drive_is_the_new_letter_that_qualifies(self):
        drives = FakeDrives(self.scope_drive())
        self.assertEqual(drive.find_drive(drives, {"C", "D"}), ("Q", None))
        self.assertEqual(drive.find_drive(drives, {"C", "D", "Q"}), (None, "no new drive letter"))   # it was there before
        drives.there = False
        self.assertEqual(drive.find_drive(drives, {"C", "D"}), (None, "no new drive letter"))
        big = FakeDrives(self.scope_drive("big"), total=64 << 20)
        self.assertIn("MB", drive.find_drive(big, {"C", "D"})[1])
        fixed = FakeDrives(big.folder, kind=3)
        self.assertEqual(drive.find_drive(fixed, {"C"}), (None, "Q: not a removable drive"))
        empty = FakeDrives(os.path.join(self.tmp, "nothing"))
        os.makedirs(empty.folder)
        self.assertEqual(drive.find_drive(empty, {"C", "D"}), (None, "Q: no 'system' directory in its root"))

    def test_a_volume_that_is_not_ready_yet_is_not_the_drive_yet(self):
        drives = FakeDrives(self.scope_drive())
        drives.space = lambda root: (_ for _ in ()).throw(OSError(21, "The device is not ready"))
        self.assertEqual(drive.find_drive(drives, {"C", "D"}), (None, "Q: The device is not ready"))

    def test_copy_and_read_back(self):
        drives = FakeDrives(self.scope_drive())
        dst = put(os.path.join(drives.folder, "Scope.upp"), b"an older, longer package" * 20000)
        seen = []
        digest = drive.copy_verified(drives, PACKAGE_BYTES, dst, progress=seen.append)
        self.assertEqual(digest, hashlib.sha256(PACKAGE_BYTES).hexdigest())
        self.assertEqual(get(dst), PACKAGE_BYTES)
        self.assertEqual(seen, sorted(seen))                    # progress only goes forward
        self.assertTrue(0 < seen[0] <= 0.5 and seen[-1] == 1.0)

    def test_one_bad_copy_is_retried_once_and_two_end_it(self):
        drives = FakeDrives(self.scope_drive())
        dst = os.path.join(drives.folder, "Scope.upp")
        real_write, writes = drive.write_synced, []

        def damaged(times):                                     # the first `times` copies land with one wrong byte
            def write(data, path, progress=None):
                writes.append(path)
                real_write(data[:-1] + b"?" if len(writes) <= times else data, path)
            return write
        said = []
        with mock.patch.object(drive, "write_synced", damaged(1)):
            drive.copy_verified(drives, PACKAGE_BYTES, dst, say=said.append)
        self.assertEqual((writes, get(dst)), ([dst, dst], PACKAGE_BYTES))
        self.assertIn("copying again", said[0])
        del writes[:]
        with mock.patch.object(drive, "write_synced", damaged(9)):
            with self.assertRaises(drive.DriveError) as caught:
                drive.copy_verified(drives, PACKAGE_BYTES, dst)
        self.assertEqual(writes, [dst, dst])                    # two copies, then it gives up
        self.assertIn("2 copies", str(caught.exception))
        drives.digests = ["0" * 64]                             # the same through the read-back alone
        self.assertEqual(drive.copy_verified(drives, PACKAGE_BYTES, dst), hashlib.sha256(PACKAGE_BYTES).hexdigest())

    def test_the_package_must_fit_before_anything_is_written(self):
        folder = self.scope_drive()
        src = put(os.path.join(self.tmp, "src.upp"), PACKAGE_BYTES)
        dst = os.path.join(folder, "Scope.upp")
        size = len(PACKAGE_BYTES)
        with self.assertRaises(drive.DriveError) as caught:
            drive.install_package(FakeDrives(folder, free=size - 1), src, folder + os.sep)
        self.assertIn("does not fit", str(caught.exception))
        self.assertFalse(os.path.exists(dst))
        drive.install_package(FakeDrives(folder, free=size), src, folder + os.sep)             # an exact fit
        self.assertEqual(get(dst), PACKAGE_BYTES)
        put(dst, b"x" * 1000)                                   # an old package counts as room: it is overwritten
        drive.install_package(FakeDrives(folder, free=size - 1000), src, folder + os.sep)
        self.assertEqual(get(dst), PACKAGE_BYTES)
        self.assertEqual(get(os.path.join(folder, "system", "keep.bin")), b"not ours")
        self.assertEqual(sorted(os.listdir(folder)), ["Scope.upp", "system"])                  # nothing else was touched

    @unittest.skipUnless(os.name == "nt", "the uncached read is a Windows call")
    def test_sha256_as_the_disk_returns_it(self):
        for size in (0, 1, 4096, 65536, 65537, len(PACKAGE_BYTES)):
            data = (PACKAGE_BYTES * 2)[:size]
            path = put(os.path.join(self.tmp, f"f{size}"), data)
            self.assertEqual(drive.sha256_on_disk(path), hashlib.sha256(data).hexdigest(), size)
        with self.assertRaises(OSError):
            drive.sha256_on_disk(os.path.join(self.tmp, "missing"))

    @unittest.skipUnless(os.name == "nt", "drive letters are a Windows thing")
    def test_the_real_drive_queries_on_this_pc(self):
        """Read-only questions about the temp folder's own drive; no volume is opened."""
        drives = drive.WindowsDrives()
        self.assertTrue(drives.supported())
        letter = os.path.splitdrive(os.path.abspath(self.tmp))[0][:1].upper()
        if not letter.isalpha():
            self.skipTest("the temp folder is on a network share")
        self.assertIn(letter, drives.letters())
        self.assertIn(drives.kind(drives.root(letter)), range(2, 7))
        total, free = drives.space(self.tmp)
        self.assertTrue(0 < free <= total)
        self.assertEqual(drives.digest(put(os.path.join(self.tmp, "x"), b"abc")), hashlib.sha256(b"abc").hexdigest())

    def test_where_the_platform_cannot_do_it_it_says_so(self):
        with mock.patch.object(drive, "PLATFORM", "posix"):
            self.assertFalse(drive.WindowsDrives.supported())
        self.assertIn("needs Windows", drive.WindowsDrives.why_not())


class FakeKernel32:
    """Stand-in for drive.kernel32() in release_volume: records the steps and refuses one of them
    with ERROR_ACCESS_DENIED. (As in tools/test_usb_update.py.)"""
    HANDLE = 0x5C0BE
    IOCTLS = {0x00090018: "lock", 0x00090020: "dismount"}       # any other code is a KeyError: no eject

    def __init__(self, refuse=None):
        self.refuse, self.steps, self.opened = refuse, [], None

    def step(self, name, handle=HANDLE):
        assert handle == self.HANDLE, f"{name} on handle {handle!r}"
        self.steps.append(name)
        if name == self.refuse:
            ctypes.set_last_error(5)
            return 0
        return 1

    def CreateFileW(self, path, access, share, security, disposition, flags, template):
        self.opened = (path, access, share, security, disposition, flags, template)
        return self.HANDLE if self.step("open") else drive.INVALID_HANDLE

    def FlushFileBuffers(self, handle):
        return self.step("flush", handle)

    def DeviceIoControl(self, handle, code, inbuf, insize, outbuf, outsize, returned, overlapped):
        assert (inbuf, insize, outbuf, outsize, overlapped) == (None, 0, None, 0, None) and returned is not None
        return self.step(self.IOCTLS[code], handle)

    def CloseHandle(self, handle):
        return self.step("close", handle)


@unittest.skipUnless(os.name == "nt", "volume handles are a Windows thing")
class ReleaseVolume(unittest.TestCase):
    def test_flush_lock_dismount_close(self):
        k32 = FakeKernel32()
        self.assertEqual(drive.release_volume("Q", k32=k32), (True, "Q: flushed and dismounted"))
        self.assertEqual(k32.steps, ["open", "flush", "lock", "dismount", "close"])
        self.assertEqual(k32.opened, ("\\\\.\\Q:", 0xC0000000, 3, None, 3, 0, None))    # the volume, read + write, shared

    def test_the_first_refusal_ends_it_and_never_raises(self):
        for refuse, steps in (("open", ["open"]), ("flush", ["open", "flush", "close"]),
                              ("lock", ["open", "flush", "lock", "close"]),          # and no dismount unlocked
                              ("dismount", ["open", "flush", "lock", "dismount", "close"])):
            k32 = FakeKernel32(refuse)
            released, text = drive.release_volume("Q", k32=k32)
            self.assertFalse(released)
            self.assertEqual(k32.steps, steps, refuse)
            self.assertIn(f"Q: {refuse} of the volume refused (error 5", text)
            self.assertIn("already verified by the uncached read-back", text)

    def test_the_real_calls_on_what_is_no_volume(self):
        released, text = drive.release_volume("no-such-drive")                      # \\.\no-such-drive: is nobody's
        self.assertFalse(released)
        self.assertIn("open of the volume refused", text)


class Verdicts(unittest.TestCase):
    def test_verdict_as_the_tool_judges(self):
        S = Status
        ok = lambda *a, **k: verdict(*a, **k)[0]                 # noqa: E731
        self.assertTrue(ok(S(1, 9, False), S(2, 5000, False)))
        self.assertTrue(ok(S(None, None, False), S(2, 5000, False)))
        self.assertTrue(ok(S(1, None, True), S(2, 5000, False)))                    # an update from safe mode
        self.assertFalse(ok(S(2, None, True), S(2, 5000, False)))
        self.assertFalse(ok(S(2, 9, False), S(2, 5000, False)))
        self.assertIn("rejected or not found", verdict(S(2, 9, False), S(2, 5000, False))[1])
        self.assertTrue(ok(S(2, 9, False), S(2, 5000, False), same_ok=True))
        self.assertTrue(ok(S(2, 9, False), S(2, 59999, False), same_ok=True))
        self.assertFalse(ok(S(2, 9, False), S(2, 60000, False), same_ok=True))      # 60 s is not fresh
        self.assertFalse(ok(S(2, 9, False), S(2, None, False), same_ok=True))
        self.assertIn("cannot tell", verdict(S(None, None, True), S(None, None, True))[1])
        self.assertFalse(ok(S(2, 10000, False), S(2, 27000, False), same_ok=True, elapsed_ms=17000))   # it never restarted

    def test_the_outcome_in_words(self):
        S = Status
        o = judge(S(OLD, 900000, False), S(NEW, 4000, False), NEW, True)
        self.assertEqual((o.confirmed, o.headline, o.build), (True, f"Installed. The scope runs build {NEW}.", NEW))
        self.assertIn(f"It ran {OLD} · 30 Nov 2026 before", o.detail)
        o = judge(S(OLD, 900000, False), S(OLD, 4000, False), NEW, True)
        self.assertEqual((o.confirmed, o.headline), (False, f"Not installed. The scope runs build {OLD} · 30 Nov 2026 as before."))
        self.assertIn("rejected or not found", o.detail)
        o = judge(S(OLD, 900000, False), S(NEW + 5, 4000, False), NEW, True)       # neither the old nor the package's
        self.assertFalse(o.confirmed)
        self.assertIn("neither", o.detail)
        o = judge(S(NEW, 900000, False), S(NEW, 4000, False), NEW, True, elapsed_ms=60000)    # the same build again
        self.assertEqual((o.confirmed, o.headline), (False, f"Not confirmed. The scope restarted and runs build {NEW} as before."))
        o = judge(S(OLD, 900000, False), S(OLD, 4000, False), NEW, False, why_not_copied="No scope drive appeared.")
        self.assertFalse(o.confirmed)
        self.assertTrue(o.headline.startswith("Not installed."))
        self.assertIn("No scope drive appeared.", o.detail)
        o = judge(S(OLD, 900000, False), S(None, None, False), None, True)         # a package without a patch
        self.assertEqual((o.confirmed, o.headline), (True, "Installed. The scope no longer reports a patch build."))
        o = judge(S(OLD, 900000, False), S(NEW, 4000, False), NEW, False, why_not_copied="The copy failed.")
        self.assertTrue(o.confirmed)                            # the scope's own answer counts
        self.assertIn("The copy failed.", o.detail)


class Sequence(ah.AppCase, TempCase):
    """The whole update on a simulated scope whose drive is a temp folder."""

    def setUp(self):
        TempCase.setUp(self)

    def world(self, firmware="patched", build=OLD, realistic=True, package_build=NEW, model="HDS2202S_LS", package_for=None,
              **timing):
        """package_for: (model name, version) the package is made for; default the HDS2202S's."""
        sim = simbench.BenchSim(realistic=realistic, speed=SPEED if realistic else 1.0, build=build, firmware=firmware,
                                model=model)
        client, sim = self.make_client(sim)
        folder = os.path.join(self.tmp, "drive")
        drives = SimDrives(sim, folder=folder, mount_seconds=4.0 if realistic else 4.0 / SPEED)
        put(os.path.join(folder, "system", "keep.bin"), b"not ours")
        self.policy = ConnectionPolicy(auto=False)
        up = Updater(client, drives, presence=links.SimPresence(sim), connection=self.policy,
                     timing=Timing(speed=SPEED, **timing), log_dir=os.path.join(self.tmp, "logs"))
        made_for = dict(zip(("model", "version"), package_for)) if package_for else {}
        self.path = self.package_file(package_build, **made_for)
        self.finished = []
        up.finished.connect(lambda: self.finished.append(up.outcome))
        self.addCleanup(up.close)
        return up, client, sim, drives

    def run_update(self, up, expect_start=True, **kw):
        self.assertTrue(up.choose(self.path), up.package_problem)
        self.assertEqual(up.start(**kw), expect_start)
        if expect_start:
            ah.pump(lambda: up.phase == "done", "the update to end")
        return up.outcome

    @staticmethod
    def sent(sim):
        return [p.decode("ascii") for p in sim.received]

    def states(self, up):
        return [s.state for s in up.steps]

    # ---- the good path ----

    def test_install_and_confirm(self):
        up, client, sim, drives = self.world()
        self.assertEqual(up.why_not(), "No package chosen.")
        self.assertTrue(up.choose(self.path))
        self.assertEqual((up.comparison(), up.why_not()), ("newer", ""))
        before = len(sim.received)
        self.assertTrue(up.start())
        self.assertEqual((up.phase, self.policy.held), ("running", "firmware update"))
        ah.pump(lambda: up.phase == "done", "the update to end")
        o = up.outcome
        self.assertEqual((o.confirmed, o.headline), (True, f"Installed. The scope runs build {NEW}."))
        self.assertIn("read back from the scope after the restart", o.detail)
        self.assertEqual(self.states(up), ["done"] * 5)
        self.assertEqual(self.sent(sim)[before:], [":DECode?", ":DECode UPDATE 45", "*IDN?", ":MODel?", ":DECode?", ":DECode?"])
        self.assertEqual((sim.updates_armed, sim.update_delay, sim.build), (1, 45, NEW))
        self.assertEqual(drives.installed, get(self.path))             # the bootloader got the package, byte for byte
        self.assertEqual(drives.released, ["Q"])
        self.assertEqual(drives.files(), ["system"])                   # and removed it; nothing else was touched
        self.assertEqual(get(os.path.join(drives.folder, "system", "keep.bin")), b"not ours")
        self.assertEqual((client.state, client.identity.build, self.policy.held), ("connected", NEW, ""))
        self.assertEqual(self.finished, [o])
        self.assertEqual(client.sets, [(":DECode", "UPDATE 45")])       # the one thing it set
        self.assertEqual(sim.crashes, [])
        self.assertEqual(up.step("copy").note.split(" · ")[1], "verified")
        self.assertRegex(up.step("arm").note, r"^drive Q: after \d+\.\d s$")
        self.assertEqual(up.step("confirm").note, f"build {NEW} · 1 Dec 2026")
        self.assertGreater(up.elapsed(), 45)                           # in the scope's seconds
        # the update's own log
        self.assertTrue(os.path.isfile(up.log_path))
        with open(up.log_path, encoding="utf-8") as f:
            text = f.read()
        for words in ("sent :DECode UPDATE 45", "Q: is the scope's drive", "verified (sha256", "Q: let go of",
                      f"build before: {OLD}", f"build after: {NEW}", "CONFIRMED: Installed."):
            self.assertIn(words, text)

    def test_progress_and_what_is_on_show_while_it_runs(self):
        up, client, sim, drives = self.world()
        seen = []
        up.changed.connect(lambda: seen.append((up._stage, tuple(s.state for s in up.steps), up.step("copy").fraction,
                                                up.step("restart").note)))
        self.run_update(up)
        stages = [stage for stage, _, _, _ in seen]
        for stage in ("check", "arm", "drive", "copying", "return", "confirm"):
            self.assertIn(stage, stages)
        fractions = [f for stage, _, f, _ in seen if stage == "copying" and f is not None]
        self.assertEqual(fractions, sorted(fractions))
        self.assertTrue(any(note.startswith("restarts in ") for _, _, _, note in seen))
        doing = [states.index("doing") for _, states, _, _ in seen if "doing" in states]
        self.assertEqual(doing, sorted(doing))                         # the steps are taken in order, one at a time
        self.assertTrue(all(states.count("doing") <= 1 for _, states, _, _ in seen))

    def test_from_safe_mode(self):
        up, client, sim, drives = self.world(firmware="safe")
        o = self.run_update(up)
        self.assertTrue(o.confirmed)
        self.assertEqual((sim.firmware, sim.build, client.patch), ("patched", NEW, True))
        self.assertTrue(up.old.safe_mode)

    def test_a_package_with_an_fpga_image_and_one_without_a_patch(self):
        up, client, sim, drives = self.world()
        self.path = put(os.path.join(self.tmp, "stock.upp"), package.pack(package.app_with_build(None), fpga=bytes(2000)))
        self.assertTrue(up.choose(self.path))
        self.assertEqual(up.comparison(), "no patch build in it")
        self.assertTrue(up.package.has_fpga)
        o = self.run_update(up)
        self.assertEqual((o.confirmed, o.headline), (True, "Installed. The scope no longer reports a patch build."))
        self.assertIsNone(sim.build)

    # ---- nothing is sent when it must not start ----

    def nothing_sent(self, up, sim, reason, **kw):
        before = len(sim.received)
        self.assertIn(reason, up.why_not(**kw))
        self.assertFalse(up.start(**kw))
        ah.pump_for(0.05)
        self.assertEqual((len(sim.received), sim.updates_armed, up.phase, self.policy.held), (before, 0, "idle", ""))

    def test_refused_while_a_capture_loop_or_a_hunt_runs(self):
        up, client, sim, drives = self.world()
        up.choose(self.path)
        self.nothing_sent(up, sim, "capture loop", blocked="The capture loop is running: stop it first.")
        self.nothing_sent(up, sim, "hunt", blocked="The hunt is running: stop it first.")

    def test_refused_without_a_scope_a_package_or_the_right_firmware(self):
        up, client, sim, drives = self.world()
        self.nothing_sent(up, sim, "No package chosen.")
        self.assertFalse(up.choose(put(os.path.join(self.tmp, "broken.upp"), get(self.path)[:-7])))
        self.nothing_sent(up, sim, "broken.upp: the file CRC is wrong")
        other = put(os.path.join(self.tmp, "other.upp"), package.pack(package.app_with_build(NEW), model="HDS272S"))
        self.assertTrue(up.choose(other))
        self.nothing_sent(up, sim, "not for this scope: it is made for HDS272S")
        up.choose(self.path)
        client.close()
        self.nothing_sent(up, sim, "No scope connected.")
        up, client, sim, drives = self.world(firmware="stock")
        up.choose(self.path)
        self.nothing_sent(up, sim, "comes with the patched firmware")

    def test_another_model_takes_a_package_made_for_it(self):
        """An HDS2102S (V4.x) and an HDS272 (V8.x, no generator), each with a package of its own model and version."""
        for model, version in (("HDS2102S_LS", "V4.7.1"), ("HDS272_1", "V8.8.2")):
            up, client, sim, drives = self.world(model=model, package_for=(model, version))
            self.assertEqual((client.identity.model_name, client.identity.idn.split(",")[3]), (model, version))
            o = self.run_update(up)
            self.assertEqual((o.confirmed, sim.build, drives.rejected), (True, NEW, 0), o.detail)
            self.assertEqual(drives.installed, get(self.path))

    def test_a_package_for_another_model_or_major_version_sends_nothing(self):
        up, client, sim, drives = self.world(model="HDS2102S_LS")       # the package: HDS2202S_LS, V2.5.1
        self.assertTrue(up.choose(self.path))
        self.nothing_sent(up, sim, "not for this scope: it is made for HDS2202S_LS, the scope says it is HDS2102S_LS")
        named = put(os.path.join(self.tmp, "HDS2102S_LS_V2.5.1_build1.upp"),
                    package.pack(package.app_with_build(NEW), model="HDS2102S_LS"))         # right model, V2.5.1
        self.assertTrue(up.choose(named))
        self.nothing_sent(up, sim, "its bootloader takes only a V4.x package")

    def test_the_simulated_bootloader_refuses_another_major_version_as_the_real_one(self):
        up, client, sim, drives = self.world(model="HDS2102S_LS", realistic=False)
        put(os.path.join(drives.folder, package.NAME_ON_DRIVE), package.pack(package.app_with_build(NEW), model="HDS2102S_LS"))
        drives._bootloader(sim, True)
        self.assertEqual((drives.rejected, drives.installed, sim.build), (1, None, OLD))
        put(os.path.join(drives.folder, package.NAME_ON_DRIVE),
            package.pack(package.app_with_build(NEW), model="HDS2102S_LS", version="V4.7.1"))
        drives._bootloader(sim, True)
        self.assertEqual((drives.rejected, sim.build), (1, NEW))

    def test_refused_where_the_platform_has_no_drive_letters(self):
        up, client, sim, drives = self.world()
        up.choose(self.path)
        with mock.patch.object(drive, "PLATFORM", "posix"):
            up.drives = drive.WindowsDrives()                          # the real drive side, on a system that is not Windows
            self.nothing_sent(up, sim, "needs Windows")

    def test_a_package_that_changed_after_it_was_chosen(self):
        up, client, sim, drives = self.world()
        up.choose(self.path)
        put(self.path, package.pack(package.app_with_build(NEW + 1)))  # rebuilt in the meantime
        self.assertFalse(up.start())
        o = up.outcome
        self.assertEqual((o.confirmed, o.headline), (False, "Not started. Nothing was sent to the scope."))
        self.assertIn("changed since it was chosen", o.detail)
        self.assertEqual((sim.updates_armed, self.policy.held, up.step("check").state), (0, "", "failed"))

    # ---- failure paths after the scope was asked ----

    def test_the_bootloader_rejects_the_package(self):
        up, client, sim, drives = self.world()
        drives.accepts = False
        o = self.run_update(up)
        self.assertEqual((o.confirmed, o.headline), (False, f"Not installed. The scope runs build {OLD} · 30 Nov 2026 as before."))
        self.assertIn("probably rejected or not found", o.detail)
        self.assertEqual((sim.build, drives.rejected, client.state), (OLD, 1, "connected"))
        self.assertEqual(self.states(up), ["done", "done", "done", "done", "failed"])

    def test_no_drive_appears(self):
        # the restart (120 s) well after the drive timeout (30 s): at SPEED a 45 s delay left 0.15 s of real time
        # between them, and a busy runner that ran the timeout check late saw the scope back already
        up, client, sim, drives = self.world(delay=120)
        drives.mounts = False                                           # Windows gives it no letter
        o = self.run_update(up)
        self.assertFalse(o.confirmed)
        self.assertTrue(o.headline.startswith("Not installed."))
        self.assertIn("No scope drive appeared within 30 s", o.detail)
        self.assertIn("no usable drive letter", o.detail)
        self.assertEqual((up.step("arm").state, up.step("arm").note), ("failed", "no drive after 30 s"))
        self.assertEqual(up.step("copy").state, "todo")                 # never started
        self.assertEqual((drives.files(), drives.released, sim.build), (["system"], [], OLD))
        self.assertEqual(client.state, "connected")                     # it came back by itself, unchanged

    def test_the_drive_appears_too_late_to_copy(self):
        up, client, sim, drives = self.world(drive_timeout=44.0)
        drives.mount_seconds = 42.0                                     # 3 s before the restart
        o = self.run_update(up)
        self.assertFalse(o.confirmed)
        self.assertIn("too late to start the copy", o.detail)
        self.assertEqual((up.step("copy").state, drives.files(), sim.build), ("failed", ["system"], OLD))

    def test_one_bad_read_back_is_retried(self):
        up, client, sim, drives = self.world()
        drives.bad_reads = 1
        o = self.run_update(up)
        self.assertTrue(o.confirmed)
        self.assertTrue(any("copying again" in text for _, text in up.lines))

    def test_a_copy_that_stays_wrong_is_given_up_and_the_scope_keeps_its_firmware(self):
        up, client, sim, drives = self.world()
        real_write = drive.write_synced
        with mock.patch.object(drive, "write_synced", lambda data, dst, progress=None: real_write(data[:-1] + b"?", dst)):
            o = self.run_update(up)
        self.assertFalse(o.confirmed)
        self.assertTrue(o.headline.startswith("Not installed."))
        self.assertIn("2 copies", o.detail)
        self.assertEqual((up.step("copy").state, drives.released), ("failed", []))
        self.assertEqual((sim.build, drives.rejected), (OLD, 1))        # the bootloader's CRC check threw the damaged copy out

    def test_the_drive_is_full(self):
        up, client, sim, drives = self.world()
        drives.free = 100
        o = self.run_update(up)
        self.assertIn("does not fit", o.detail)
        self.assertEqual((drives.files(), sim.build), (["system"], OLD))

    def test_the_scope_does_not_come_back_and_then_it_does(self):
        up, client, sim, drives = self.world()
        sim.update_seconds = 10 ** 7                                    # it stays away
        self.assertTrue(up.choose(self.path))
        self.assertTrue(up.start())
        ah.pump(lambda: up.outcome is not None, "the not-confirmed outcome")
        o = up.outcome
        self.assertEqual((o.confirmed, o.headline, o.still_looking), (False, "Not confirmed. The scope has not come back.", True))
        self.assertIn("copied and read back correctly", o.detail)
        # At least the time it waits for; how far past depends on the PC: the look runs on a timer, and at the test's
        # speed a pause of half a second on a slow runner is 50 s more (the CI said 118 s on 2026-12-06).
        waited = re.search(r"no USB device has appeared for (\d+) s\.", o.detail)
        self.assertIsNotNone(waited, o.detail)
        self.assertGreaterEqual(int(waited.group(1)), Timing.unconfirmed_after)
        self.assertEqual(len(o.advice), 3)
        self.assertEqual(self.states(up), ["done", "done", "done", "failed", "todo"])
        self.assertEqual((up.step("confirm").note, up.phase, up.looking), ("not reached", "done", True))
        self.assertEqual(self.policy.held, "firmware update")          # it is still the one that looks
        count = len(sim.received)
        ah.pump_for(0.1)
        self.assertEqual(len(sim.received), count)                      # looking lists the bus; nothing is sent
        self.assertIsNotNone(up.last_look)
        sim.restart()                                                   # switched off and on
        up.look_now()
        ah.pump(lambda: not up.looking, "the last step to finish by itself")
        self.assertEqual((up.outcome.confirmed, up.outcome.headline), (True, f"Installed. The scope runs build {NEW}."))
        self.assertEqual(self.states(up), ["done"] * 5)
        self.assertEqual((len(self.finished), self.policy.held), (2, ""))

    def test_a_scope_stuck_in_drive_mode(self):
        """A firmware that does not restart by itself: the advice is to switch it off and on."""
        up, client, sim, drives = self.world(realistic=False)
        self.assertTrue(up.choose(self.path))
        self.assertTrue(up.start())
        ah.pump(lambda: up.outcome is not None, "the not-confirmed outcome")
        o = up.outcome
        self.assertIn("still in drive mode", o.detail)
        self.assertTrue(o.advice[0].startswith("Switch the scope off and on"))
        self.assertEqual(get(os.path.join(drives.folder, "Scope.upp")), get(self.path))   # the package stays on the drive
        other = Updater(client, drives, presence=links.SimPresence(sim), timing=Timing(speed=SPEED))
        self.assertIn("The scope is in drive mode: an update is armed.", other.why_not())  # no second update on top
        sim.restart()
        ah.pump(lambda: not up.looking)
        self.assertTrue(up.outcome.confirmed)

    def test_back_on_usb_but_silent(self):
        up, client, sim, drives = self.world()
        bootloader = sim.on_restart
        sim.on_restart = lambda scope, updating: (bootloader(scope, updating), scope.go_silent())
        o = self.run_update(up)
        self.assertEqual((o.confirmed, o.headline), (False, "Not confirmed. The scope does not answer."))
        self.assertIn("back on USB but does not answer", o.detail)
        self.assertEqual(up.step("restart").state, "failed")
        self.assertEqual(self.sent(sim).count(":DECode UPDATE 45"), 1)  # asked once, never again

    def test_the_same_build_again(self):
        up, client, sim, drives = self.world(package_build=OLD)
        up.choose(self.path)
        self.assertEqual(up.comparison(), "same build")
        o = self.run_update(up)
        self.assertEqual((o.confirmed, o.headline), (False, f"Not confirmed. The scope restarted and runs build {OLD} as before."))
        self.assertIn("cannot show whether it was installed again", o.detail)

    def test_closing_while_it_still_looks_hands_the_looking_back(self):
        up, client, sim, drives = self.world()
        sim.update_seconds = 10 ** 7
        up.choose(self.path)
        up.start()
        self.assertFalse(up.close())                                    # not in the middle of the sequence
        self.assertEqual(up.phase, "running")
        ah.pump(lambda: up.outcome is not None)
        self.assertTrue(up.close())
        self.assertEqual((up.looking, self.policy.held), (False, ""))


class RealUpdateTool(TempCase):
    """tools/realupdate.py, the Update dialog's sequence without a window, on the simulator of another model."""

    def run_tool(self, *argv):
        ah.qapp()
        tools = os.path.join(ah.helpers.DESKTOP, "tools")
        if tools not in sys.path:
            sys.path.insert(0, tools)
        import realupdate
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = realupdate.main([*argv, "--log-dir", os.path.join(self.tmp, "logs")])
        return code, out.getvalue()

    def test_a_package_for_another_model_is_refused_before_anything_is_armed(self):
        code, text = self.run_tool(self.package_file(), "--sim", "--sim-model", "HDS2102S_LS", "--delay", "10")
        self.assertEqual(code, 1, text)
        self.assertIn("scope: HDS2102S (HDS2102S_LS), build", text)
        self.assertIn("not started: This package is not for this scope: it is made for HDS2202S_LS, the scope says it is "
                      "HDS2102S_LS.", text)
        self.assertNotIn("UPDATE", text)

    def test_the_models_own_package_is_installed(self):
        path = self.package_file(model="HDS242_1", version="V8.8.2")
        code, text = self.run_tool(path, "--sim", "--sim-model", "HDS242_1", "--delay", "10")
        self.assertEqual(code, 0, text)
        self.assertIn("scope: HDS242 (HDS242_1)", text)
        self.assertIn(f"CONFIRMED: Installed. The scope runs build {NEW}.", text)


if __name__ == "__main__":
    unittest.main()
