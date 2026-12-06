"""Shared by the tests: puts `desktop/` on the import path and builds fast links to the simulator."""
import faulthandler
import os
import sys
import tempfile
import time
import unittest

DESKTOP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECT = os.path.dirname(DESKTOP)
SCPI_MD = os.path.join(PROJECT, "analysis", "device", "scpi.md")
if DESKTOP not in sys.path:
    sys.path.insert(0, DESKTOP)

# A crash of the test process (a segmentation fault in Qt or numpy) prints every thread's Python traceback to
# stderr, so the log says which test it was in (2026-12-06: one such crash in a full run, not seen again).
faulthandler.enable(all_threads=True)

WAIT = 10.0          # upper bound for any Future in a test; real waits are milliseconds

# Replies saved from the real scope on 2026-12-01 (V2.5.1 + patch build 28856937, running, 1 ms/div, 4K,
# both channels on at 1 V/div 10X, no signal): the framed payloads as received, and line replies.
REAL = os.path.join(DESKTOP, "tests", "data", "real_2026-12-01")


# The 44 sample-rate texts of the firmware's table (strings in extracted/mcu_app.bin): kilo is an upper-case K.
RATE_TEXTS = ("1GSa/s 500MSa/s 250MSa/s 125MSa/s 100MSa/s 62.5MSa/s 50MSa/s 25MSa/s 12.5MSa/s 10MSa/s 5MSa/s 2.5MSa/s "
              "1.25MSa/s 1MSa/s 500KSa/s 250KSa/s 125KSa/s 100KSa/s 50KSa/s 25KSa/s 12.5KSa/s 10KSa/s 5KSa/s 2.5KSa/s "
              "1.25KSa/s 1KSa/s 500Sa/s 250Sa/s 125Sa/s 100Sa/s 50Sa/s 25Sa/s 12.5Sa/s 10Sa/s 5Sa/s 2.5Sa/s 1.25Sa/s "
              "1Sa/s 0.5Sa/s 0.25Sa/s 0.125Sa/s 0.1Sa/s 0.05Sa/s 0.025Sa/s").split()


def real(name):
    with open(os.path.join(REAL, name), "rb") as f:
        return f.read()


def real_queries(name="queries.txt"):
    """queries.txt as {command: reply}: one `command<TAB>reply` per entry, the reply with its own newline.

    generator_queries.txt: the 15 :FUNCtion / :CHANnel replies of the same day, generator untouched,
    copied out of the link's log of the check_real.py run (desktop/logs/scopelink-20261201.log, 01:20:46)."""
    out = {}
    for line in real(name).decode("ascii").splitlines():
        if line.strip():
            command, _, reply = line.partition(chr(9))
            out[command] = reply
    return out


def fast_link(sim=None, listener=None, connect=True, **kw):
    """A Link on a simulator with every wait scaled down, so a timeout costs about 30 ms.

    Returns (link, sim, log_path). The caller closes the link and removes the log."""
    from scopelink import Link, SimScope, SimTransport
    sim = sim or SimScope()
    fd, log_path = tempfile.mkstemp(prefix="scopelink_", suffix=".log")
    os.close(fd)
    opts = dict(time_scale=0.03, text_gap=0.02, set_settle=0.0, drain_quiet=0.001, min_gap=0.001,
                log_path=log_path)
    opts.update(kw)
    link = Link(SimTransport(sim), listener=listener, **opts)
    if connect:
        link.connect().result(WAIT)
    return link, sim, log_path


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


class LinkCase(unittest.TestCase):
    """A test case that makes links and cleans them up."""

    def make(self, sim=None, **kw):
        link, sim, self.log_path = fast_link(sim, **kw)
        self.addCleanup(_remove, self.log_path)
        self.addCleanup(link.close)                    # runs first: cleanups are last in, first out
        return link, sim

    def log_text(self):
        with open(self.log_path, encoding="utf-8") as f:
            return f.read()

    def wait_for(self, condition, what="condition", seconds=WAIT):
        end = time.perf_counter() + seconds
        while not condition():
            if time.perf_counter() > end:
                self.fail(f"timed out waiting for {what}")
            time.sleep(0.002)
