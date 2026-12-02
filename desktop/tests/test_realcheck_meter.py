"""tools/realcheck.py --meter-read on the simulated scope: it asks for the mode, reads the
multimeter only when the scope already is one, and sends no setting - least of all a mode."""
import contextlib
import io
import math
import os
import shutil
import sys
import tempfile
import unittest

import app_helpers as ah
import helpers

sys.path.insert(0, os.path.join(helpers.DESKTOP, "tools"))
import realcheck  # noqa: E402

from scopeapp import safety, simbench  # noqa: E402


class MeterRead(unittest.TestCase):
    def setUp(self):
        ah.qapp()
        self.folder = tempfile.mkdtemp(prefix="scopeapp_realcheck_meter_")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.sim = simbench.BenchSim(realistic=False)
        self.options = dict(ah.FAST, log_path=os.path.join(self.folder, "link.log"))

    def run_check(self, *argv, sim="mine"):
        out = io.StringIO()
        code = realcheck.main([os.path.join(self.folder, "out"), "--meter-read", *argv],
                              sim=self.sim if sim == "mine" else sim, out=out, **self.options)
        return code, out.getvalue()

    def sent(self):
        return [p.decode("ascii") for p in self.sim.received]

    def path(self, name):
        return os.path.join(self.folder, "out", name)

    def test_in_another_mode_it_says_so_and_asks_nothing_more(self):
        for mode, words in (("OSC", "mode: OSC (oscilloscope mode)"), ("AG", "mode: AG (generator mode)")):
            self.sim = simbench.BenchSim(realistic=False)
            self.sim.s["mode"] = mode
            code, text = self.run_check("--seconds", "0.3")
            self.assertEqual(code, 3, text)
            self.assertIn("the multimeter, read-only (nothing is set, the mode is not changed)", text)
            self.assertIn(words, text)
            self.assertIn("multimeter: not read. The scope is not in multimeter mode, and this check does not change the mode",
                          text)
            self.assertTrue(text.rstrip().endswith("INCOMPLETE: the scope is not in multimeter mode; nothing was read and "
                                                   "nothing was changed  (exit code 3)"))
            self.assertEqual(self.sent(), ["*IDN?", ":MODel?", ":DECode?", ":MODe?"])      # the identity, the mode, the end
            self.assertEqual(self.sim.s["mode"], mode)
            self.assertFalse(os.path.exists(self.path("meter_replies.txt")))
            self.assertTrue(os.path.isfile(self.path("report.txt")))

    def test_in_multimeter_mode_it_reads_and_only_reads(self):
        self.sim.s["mode"] = "DMM"
        code, text = self.run_check("--seconds", "2.5")           # (a second of it is the meter settling)
        self.assertEqual(code, 0, text)
        self.assertIn("mode: DMM (multimeter mode)", text)
        self.assertIn("multimeter: DC voltage, range 20 V, REL off, HOLD off", text)
        self.assertRegex(text, r"\d+ readings in 2\.\d s = \d+\.\d per second; \d+ counted: min 12\.\d\d\d V, avg 12\.\d{4} V, "
                               r"max 12\.\d\d\d V")
        self.assertRegex(text, r"every answer as it came: meter_replies\.txt \(\d+ lines\)")
        self.assertTrue(text.rstrip().endswith("PASS  (exit code 0)"))
        commands = self.sent()
        self.assertEqual([c for c in commands if not c.endswith("?")], [])       # not one set
        self.assertLessEqual(set(commands), {"*IDN?", ":MODel?", ":DECode?", ":MODe?", ":DMM:MEAS?", ":DMM:CONFigure:VOLTage?",
                                             ":DMM:REL?", ":DMM:RANGe?", ":DMM:HOLD?"})
        self.assertGreater(commands.count(":DMM:MEAS?"), 3)
        self.assertEqual((self.sim.s["mode"], self.sim.crashes), ("DMM", []))
        with open(self.path("meter_replies.txt"), encoding="utf-8") as f:
            lines = [line.rstrip("\n").split("\t") for line in f]
        self.assertTrue(all(len(line) == 3 for line in lines))
        self.assertRegex(lines[0][0], r"^\d\d:\d\d:\d\d\.\d\d\d$")
        self.assertIn([":DMM:CONFigure:VOLTage?", "'DC'"], [line[1:] for line in lines])
        self.assertIn([":DMM:RANGe?", "'20V'"], [line[1:] for line in lines])
        self.assertTrue(any(line[1] == ":DMM:MEAS?" and line[2].startswith("'1.2") for line in lines))
        with open(self.path("report.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), text)

    def test_open_leads_in_resistance_are_reported_as_what_the_scope_sent(self):
        self.sim.s["mode"] = "DMM"
        self.sim.meter._function(5)
        self.sim.dmm_input = lambda func, t: math.inf
        code, text = self.run_check("--seconds", "2.5")
        self.assertEqual(code, 0, text)
        self.assertIn("multimeter: Resistance, range 100 MΩ, REL off, HOLD off", text)
        self.assertRegex(text, r"left out: \d+ x 0/OL \(0\.0000e\+00: zero, or OL on the scope's screen\)")
        self.assertNotIn("counted:", text)
        with open(self.path("meter_replies.txt"), encoding="utf-8") as f:
            replies = f.read()
        self.assertIn(":DMM:RANGe?\t'100M\\ufffd\\ufffd'", replies)       # the ohm sign as the link's ASCII reader hands it on
        self.assertIn(":DMM:MEAS?\t'0.0000e+00'", replies)

    def test_an_answer_nobody_understands_fails(self):
        self.sim.s["mode"] = "DMM"
        self.sim._root.find("DMM").find("MEAS").query = lambda: "error"
        code, text = self.run_check("--seconds", "0.4")
        self.assertEqual(code, 2, text)
        self.assertIn("PROBLEM a multimeter answer was not understood: not a reading: 'error'", text)
        self.assertEqual([c for c in self.sent() if not c.endswith("?")], [])

    def test_it_does_not_go_with_the_loop_and_not_to_the_real_scope_here(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.run_check("--loop", "3")
        self.assertEqual(self.sim.received, [])
        self.assertTrue(safety.real_forbidden())
        code, text = self.run_check(sim=None)                           # no --sim: it would be the scope on USB
        self.assertEqual(code, 1, text)
        self.assertIn(safety.ENV, text)

    def test_no_scope(self):
        self.sim.disappear()
        code, text = self.run_check()
        self.assertEqual(code, 1, text)
        self.assertIn("no scope: lost", text)


if __name__ == "__main__":
    unittest.main()
