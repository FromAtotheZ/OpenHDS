"""tools/usb_backup.py without a scope: the reading and its checks against a stand-in for the scope's framed reply,
and main() against a stand-in for tools/scope_usb.py (no USB).
python tools/test_usb_backup.py"""
import contextlib
import io
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import usb_backup  # noqa: E402

SIZE = usb_backup.FLASH_SIZE


def image():
    return bytes((k * 7 + (k >> 9) + 3) & 255 for k in range(SIZE))


class Scope:
    """`:MEMory? F <start> <count>` as the firmware answers it; `flip` changes one byte of the second read."""

    def __init__(self, data, old_build=False, flip=None):
        self.data, self.old, self.flip, self.asked = data, old_build, flip, []

    def framed(self, cmd):
        self.asked.append(cmd)
        if self.old:                                   # a build without F: the capture
            return bytes(8000)
        word, start, count = cmd.split()[1:]
        start, count = int(start), int(count)
        if word != "F" or not 1 <= count <= 32768 or start + count > SIZE:
            return b""
        out = bytearray(self.data[start:start + count])
        reads = sum(1 for c in self.asked if c.endswith(f" {start} {count}"))
        if self.flip is not None and reads == 2 and start <= self.flip < start + count:
            out[self.flip - start] ^= 1
        return bytes(out)


class ReadFlash(unittest.TestCase):
    def test_two_equal_reads_give_the_image(self):
        scope = Scope(image())
        self.assertEqual(usb_backup.read_flash(scope.framed), image())
        self.assertEqual(len(scope.asked), 2 * SIZE // usb_backup.PIECE)
        self.assertTrue(all(c.startswith(":MEMory? F ") for c in scope.asked))

    def test_reads_that_differ_are_refused(self):
        with self.assertRaisesRegex(usb_backup.BackupError, "differ"):
            usb_backup.read_flash(Scope(image(), flip=300000).framed)

    def test_a_build_without_F_is_refused(self):
        with self.assertRaisesRegex(usb_backup.BackupError, "29353879|does not know"):
            usb_backup.read_flash(Scope(image(), old_build=True).framed)

    def test_a_blank_flash_is_refused(self):
        with self.assertRaisesRegex(usb_backup.BackupError, "blank"):
            usb_backup.read_flash(Scope(b"\xff" * SIZE).framed)

    def test_the_files_written(self):
        with tempfile.TemporaryDirectory() as d:
            folder = usb_backup.write_backup(image(), d)
            with open(os.path.join(folder, "flash.bin"), "rb") as f:
                self.assertEqual(f.read(), image())
            with open(os.path.join(folder, "flash.bin.sha256"), encoding="ascii") as f:
                self.assertEqual(f.read().split()[0], usb_backup.sha256(image()))
            with open(os.path.join(folder, "README.txt"), encoding="utf-8") as f:
                self.assertIn("do not share", f.read().lower())


STATUS = b"# proto=DMX status=none spb=0.00 events=0 packets=0 hunt=off up=5000 warn=0 build=29377627\n# end\n"


class Link(Scope):
    """What main() uses of scope_usb.Scope: query_text and framed. reply: the answer to `:DECode?`, or an OSError
    to raise (pyusb's USBError is one: a firmware that does not answer). stock: framed() gets no answer either, as
    on OWON's own firmware, which has no `:MEMory` node. fail_at: framed() raises from that call on."""

    def __init__(self, data, reply=STATUS, stock=False, fail_at=None):
        super().__init__(data)
        self.reply, self.stock, self.fail_at = reply, stock, fail_at

    def query_text(self, cmd):
        self.asked.append(cmd)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    def framed(self, cmd):
        if self.stock or (self.fail_at is not None and len(self.asked) >= self.fail_at):
            self.asked.append(cmd)
            raise OSError("[Errno 10060] Operation timed out")
        return super().framed(cmd)


def run(link, out):
    """usb_backup.main with `link` as the scope -> (exit code, stdout, stderr). Any other exception goes up."""
    so, se = io.StringIO(), io.StringIO()
    with mock.patch.dict(sys.modules, {"scope_usb": types.SimpleNamespace(Scope=lambda: link)}), \
            contextlib.redirect_stdout(so), contextlib.redirect_stderr(se):
        try:
            code = usb_backup.main(["--out", out])
        except SystemExit as e:
            code = e.code
    return code, so.getvalue(), se.getvalue()


class Main(unittest.TestCase):
    def test_a_backup(self):
        with tempfile.TemporaryDirectory() as d:
            code, out, err = run(Link(image()), d)
            self.assertEqual((code, err), (0, ""))
            folder, = os.listdir(d)
            with open(os.path.join(d, folder, "flash.bin"), "rb") as f:
                self.assertEqual(f.read(), image())
            self.assertIn("BACKUP OK", out)

    def test_owons_own_firmware_gets_a_plain_message(self):
        """OWON's firmware has no `:DECode` and no `:MEMory`: it does not answer, or answers something else. The tool
        says what that means and exits 1; no `:MEMory?` goes out, nothing is written, no traceback."""
        for reply in (OSError("[Errno 10060] Operation timed out"), b"1.000e-03\n", b"", b"\xff\xfe\x00"):
            link = Link(image(), reply=reply, stock=True)
            with tempfile.TemporaryDirectory() as d:
                code, out, err = run(link, d)
                self.assertEqual(code, 1, f"{reply!r}: {out} {err}")
                self.assertIn("OWON's own firmware", err, f"{reply!r}")
                self.assertNotIn("Traceback", out + err)
                self.assertEqual(link.asked, [":DECode?"], f"{reply!r}: only the status query may go out")
                self.assertEqual(os.listdir(d), [], f"{reply!r}: something was written")

    def test_safe_mode_gets_a_plain_message(self):
        for reply in (b"# safe mode: patch off until power-off build=29377627\n# end\n",
                      b"# safe mode: patch off until power-off\n"):
            link = Link(image(), reply=reply, stock=True)
            with tempfile.TemporaryDirectory() as d:
                code, out, err = run(link, d)
                self.assertEqual((code, link.asked, os.listdir(d)), (1, [":DECode?"], []), f"{reply!r}")
                self.assertIn("safe mode", err)

    def test_a_usb_error_while_reading(self):
        link = Link(image(), fail_at=5)
        with tempfile.TemporaryDirectory() as d:
            code, out, err = run(link, d)
            self.assertEqual((code, os.listdir(d)), (1, []), err)
            self.assertIn("BACKUP FAILED", err)
            self.assertIn("timed out", err)


if __name__ == "__main__":
    unittest.main()
