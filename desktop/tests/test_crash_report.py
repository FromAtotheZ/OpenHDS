"""Every test run leaves a traceback if the process crashes: 2026-12-06 one full run ended in a segmentation fault
after 121 tests and 27 runs after it did not show it again; with this, the next one says which test and which line
each thread was at (Python's faulthandler, switched on by helpers.py, which every app test imports)."""
import faulthandler
import unittest

import helpers  # noqa: F401  (switches it on)


class CrashReport(unittest.TestCase):
    def test_a_crash_prints_every_threads_traceback(self):
        self.assertTrue(faulthandler.is_enabled())
