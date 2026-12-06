"""tools/usb_backup.py without a scope: the reading and its checks against a stand-in for the scope's framed reply.
python tools/test_usb_backup.py"""
import os
import sys
import tempfile
import unittest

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


if __name__ == "__main__":
    unittest.main()
