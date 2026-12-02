"""tools/emu_screen.py as a program: PNG out, steps in command-line order, exit codes.

    python -m unittest discover -s tools/emu/tests
"""
import os
import subprocess
import sys
import tempfile
import unittest

import emu_support as S
from PIL import Image

CLI = os.path.join(S.ROOT, "tools", "emu_screen.py")


def run(*args):
    return subprocess.run([sys.executable, CLI, *args], capture_output=True, text=True, cwd=S.ROOT, timeout=600)


class CommandLine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        S.need(S.PACKAGES["step2b"], S.STOCK)
        cls.tmp = tempfile.TemporaryDirectory(prefix="emu_cli_")
        cls.dir = cls.tmp.name

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_picture_equals_the_library(self):
        out = os.path.join(self.dir, "a.png")
        r = run("--package", S.PACKAGES["step2b"], "--scpi", ":DECode THEme 1", "--inject", "17", "--key", "12",
                "--wait-ms", "200", "--out", out, "--scale", "1", "--no-margin")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("build 28873518", r.stdout)
        m, _ = S.machine("step2b")
        S.steps(m, [":DECode THEme 1", 17, "k12", "w200"])
        with Image.open(out) as img:
            self.assertEqual(img.size, (320, 240))
            self.assertEqual(img.convert("RGB").tobytes(), m.screenshot().rgb)

    def test_default_png_has_the_explaining_strip(self):
        out, mid = os.path.join(self.dir, "b.png"), os.path.join(self.dir, "b_mid.png")
        r = run("--package", S.STOCK, "--key", "15", "--shot", mid, "--key", "8", "--out", out)
        self.assertEqual(r.returncode, 0, r.stderr)
        with Image.open(out) as img, Image.open(mid) as img2:
            self.assertEqual(img.size[0], 640)
            self.assertGreater(img.size[1], 480)                # the strip that says what the picture is
            self.assertEqual(img.size, img2.size)
            self.assertNotEqual(img.tobytes(), img2.tobytes())  # Measure menu open / closed again

    def test_steps_run_in_the_order_given(self):
        a, b = os.path.join(self.dir, "c1.png"), os.path.join(self.dir, "c2.png")
        base = ["--package", S.PACKAGES["step2b"], "--scale", "1", "--no-margin", "--quiet"]
        self.assertEqual(run(*base, "--inject", "17", "--key", "12", "--out", a).returncode, 0)
        self.assertEqual(run(*base, "--key", "12", "--inject", "17", "--out", b).returncode, 0)
        with Image.open(a) as ia, Image.open(b) as ib:
            self.assertNotEqual(ia.tobytes(), ib.tobytes())     # row 2 selected / row 1 selected

    def test_fault_gives_exit_code_1_and_a_report(self):
        out = os.path.join(self.dir, "d.png")
        r = run("--package", S.STOCK, "--scpi", ":MEAS?", "--out", out)
        self.assertEqual(r.returncode, 1)
        self.assertIn("FIRMWARE FAULT", r.stderr)
        self.assertIn("pc      0x00000000", r.stderr)
        self.assertIn("calls (oldest first)", r.stderr)         # from the second run, with tracing
        self.assertFalse(os.path.exists(out))

    def test_bad_arguments(self):
        out = os.path.join(self.dir, "e.png")
        self.assertEqual(run("--package", CLI, "--out", out).returncode, 2)             # not an image
        self.assertEqual(run("--package", S.STOCK, "--key", "99", "--out", out).returncode, 2)


if __name__ == "__main__":
    unittest.main()
