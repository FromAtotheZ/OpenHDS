"""Shared by the scopeapp tests.

Importing this module is the test set-up of the hard rule: it sets SCOPEAPP_FORBID_REAL=1 before
anything of the app is imported, so no test can open the real scope, and it makes Qt run without a
screen. Every scope in these tests is a simulator.
"""
import os
import tempfile
import time
import unittest

os.environ["SCOPEAPP_FORBID_REAL"] = "1"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))

import helpers  # noqa: E402  (puts desktop/ on the import path)
import numpy as np  # noqa: E402

DEVICE = os.path.join(helpers.PROJECT, "experiments", "low_rate", "device")
WAIT = 20.0

# The app's settings file (scopeapp/prefs.py): never the user's in a test - a fresh one in a temporary folder
from scopeapp import prefs  # noqa: E402
prefs.PATH = os.path.join(tempfile.mkdtemp(prefix="scopeapp_test_prefs_"), "settings.json")

# every wait of the link scaled down, as tests/helpers.fast_link does
FAST = dict(time_scale=0.03, text_gap=0.02, set_settle=0.0, drain_quiet=0.001, min_gap=0.001)


def have_real_captures():
    return os.path.isfile(os.path.join(DEVICE, "bus_rdm_1M_1.bin"))


def real_codes(name):
    """The raw samples of a capture file of experiments/low_rate/device."""
    return np.fromfile(os.path.join(DEVICE, name + ".bin"), dtype=np.int8)


def real_capture(k, **kw):
    """bus_rdm_1M_<k> as a Capture: the A wire on CH1, 1 V/div, zero at -2 div, a pair read."""
    from scopeapp.capture import Capture
    return Capture.from_codes(real_codes(f"bus_rdm_1M_{k}"), **kw)


def sim_capture(name, number=1):
    """A record of the simulator's demo set as a Capture with both wires."""
    from scopeapp import simbench
    from scopeapp.capture import Capture
    for record_name, a, b in simbench.demo_records():
        if record_name == name:
            return Capture.from_codes(a, b, offset=simbench.A_ZERO, offset2=simbench.B_ZERO, number=number,
                                      extra={"record": name})
    raise KeyError(name)


def temp_log():
    fd, path = tempfile.mkstemp(prefix="scopeapp_", suffix=".log")
    os.close(fd)
    return path


def remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


_app = None


def qapp():
    """The one QApplication of the test run."""
    global _app
    from PySide6 import QtWidgets
    if _app is None:
        _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["test"])
        from scopeapp import gcguard
        gcguard.install(_app)                        # as the app does: cycles collected on the GUI thread only
    return _app


def pump(condition, what="condition", seconds=WAIT):
    """Run the Qt event loop until condition() is true."""
    app = qapp()
    end = time.perf_counter() + seconds
    while not condition():
        if time.perf_counter() > end:
            raise AssertionError(f"timed out waiting for {what}")
        app.processEvents()
        time.sleep(0.001)


def pump_for(seconds):
    app = qapp()
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.001)


def answered(client, prefix=""):
    """Run the event loop until every question asked so far whose path starts with `prefix` has its reply.

    A question already on its way when its asker stops cannot be called back (its reply is dropped). With a
    zero period the next question can already be on its way when a test sees the reply before it (seen on the
    Linux CI runner, 2026-12-06; two passes of the event loop per pump step and a slow link show it on any PC),
    so a test that checks nothing more is asked after a stop counts the scope's packets from here, not from
    the stop."""
    pump(lambda: not any(kind == "query" and str(path).startswith(prefix) for kind, path in client._kinds.values()),
         f"the {prefix} questions already on their way" if prefix else "the questions already on their way")


class AppCase(unittest.TestCase):
    """A test case with a Qt application, a fast simulated scope and a ScopeClient on it."""

    def make_client(self, sim=None, connect=True, **link_options):
        from scopeapp import links, simbench
        from scopeapp.worker import ScopeClient
        qapp()
        sim = sim if sim is not None else simbench.BenchSim(realistic=False)
        log = temp_log()
        self.addCleanup(remove, log)
        options = dict(FAST, log_path=log)
        options.update(link_options)
        client = ScopeClient(lambda tap: links.open_sim(sim, tap=tap, **options), simulated=True)
        self.addCleanup(client.shutdown)
        if connect:
            client.open()
            pump(lambda: client.state in ("connected", "lost", "foreign"), "the link to connect")
            self.assertEqual(client.state, "connected")
        return client, sim
