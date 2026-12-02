"""tools/realcheck.py - the check to run on the real scope - tried here on the simulated one only:
how two readings of the settings are compared, and both phases from start to exit code."""
import io
import os
import shutil
import sys
import tempfile
import unittest

import app_helpers as ah

sys.path.insert(0, os.path.join(ah.helpers.DESKTOP, "tools"))
import realcheck  # noqa: E402

from scopelink import TABLE  # noqa: E402
from scopeapp import safety, simbench  # noqa: E402


class Comparison(unittest.TestCase):
    def test_the_settings_it_reads(self):
        paths = realcheck.setting_paths()
        for path in (":CH1:SCALe", ":CH2:OFFSet", ":HORizontal:SCALe", ":ACQuire:DEPMem", ":TRIGger:SWEep",
                     ":TRIGger:EDGe:LEVel", ":RUNNing", ":MODe", ":FUNCtion:FREQuency", ":CHANnel"):
            self.assertIn(path, paths)
        for path in (":MEMory", ":DECode", ":SNAP", "*IDN", ":AUToseton", "*RST", ":PRACTISE:KEYSET",
                     ":DATa:WAVe:SCReen:HEAD", ":MEASurement:CH1:PKPK"):
            self.assertNotIn(path, paths)                              # no setting, or not one line to read
        self.assertTrue(all(TABLE[p].can_query for p in paths))

    def test_equal_readings_have_no_difference(self):
        before = {":CH1:SCALe": "1e+00", ":TRIGger:SWEep": "AUTo", ":DECode src": "CH1"}
        self.assertEqual(realcheck.differences(before, dict(before)), [])

    def test_each_difference_is_named_with_both_values(self):
        before = {":CH1:SCALe": "1e+00", ":TRIGger:SWEep": "AUTo", ":DECode src": "CH1", ":RUNNing": "RUN"}
        after = {":CH1:SCALe": "1e+00", ":TRIGger:SWEep": "SINGle", ":DECode src": "CH1-CH2", ":RUNNing": "STOP"}
        self.assertEqual(realcheck.differences(before, after),
                         [(":TRIGger:SWEep", "AUTo", "SINGle"), (":DECode src", "CH1", "CH1-CH2"), (":RUNNing", "RUN", "STOP")])

    def test_what_moves_by_itself_is_not_a_difference(self):
        """The trigger status of a running scope says AUTo, TRIG or READy by the moment; a counter
        that is on answers with the frequency it counts."""
        before = {":TRIGger:STATus": "TRIG", ":HORizontal:COUNter": "1.000kHz", ":RUNNing": "RUN"}
        after = {":TRIGger:STATus": "AUTo", ":HORizontal:COUNter": "1.002kHz", ":RUNNing": "RUN"}
        self.assertEqual(realcheck.differences(before, after), [])
        self.assertEqual(realcheck.differences(before, {**after, ":TRIGger:STATus": "STOP"}),
                         [(":TRIGger:STATus", "TRIG", "STOP")])
        self.assertEqual(realcheck.differences(before, {**after, ":HORizontal:COUNter": "OFF"}),
                         [(":HORizontal:COUNter", "1.000kHz", "OFF")])
        self.assertEqual(realcheck.normalise(":CH1:COUPling", " DC\n"), "DC")

    def test_a_setting_that_can_no_longer_be_read_is_a_difference(self):
        before = {":CH1:SCALe": "1e+00", ":DMM:REL": realcheck.NOT_READ}
        self.assertEqual(realcheck.differences(before, {":DMM:REL": realcheck.NOT_READ}),
                         [(":CH1:SCALe", "1e+00", realcheck.NOT_READ)])
        self.assertEqual(realcheck.differences(before, {**before, ":MODe": "DMM"}), [(":MODe", realcheck.NOT_READ, "DMM")])

    def test_the_settings_in_the_decode_report(self):
        text = ("# proto=DMX status=ok spb=4.00 events=37 packets=2 hunt=off tries=1 logged=0 rate=1000000 "
                "up=123456 src=CH1 pol=norm warn=0 theme=2 build=28771234\nDMX 513 slots 0 1\n# end")
        self.assertEqual(realcheck.report_settings(text),
                         {":DECode proto": "DMX", ":DECode src": "CH1", ":DECode pol": "norm", ":DECode warn": "0",
                          ":DECode theme": "2", ":DECode hunt": "off", ":DECode build": "28771234"})
        self.assertEqual(realcheck.report_settings("nonsense"), {})


class OnTheSimulator(unittest.TestCase):
    def setUp(self):
        ah.qapp()
        self.folder = tempfile.mkdtemp(prefix="scopeapp_realcheck_")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.sim = simbench.BenchSim(realistic=False)
        self.options = dict(ah.FAST, log_path=os.path.join(self.folder, "link.log"))

    def run_check(self, *argv, sim="mine"):
        out = io.StringIO()
        code = realcheck.main([os.path.join(self.folder, "out"), *argv], sim=self.sim if sim == "mine" else sim, out=out,
                              **self.options)
        return code, out.getvalue()

    def sent(self):
        return [p.decode("ascii") for p in self.sim.received]

    def path(self, name):
        return os.path.join(self.folder, "out", name)

    def test_phase_1_only_asks_and_writes_its_files(self):
        code, text = self.run_check("--seconds", "0.4")
        self.assertEqual(code, 0, text)
        self.assertIn("phase 1 only (nothing is set)", text)
        self.assertIn("identity: OWON,HDS2202S,SIM00001,V2.5.1 | model HDS2202S_LS | patched firmware, build 28771234", text)
        self.assertRegex(text, r"settings: \d+ read and saved \(\d+ not readable in this mode\); run state (TRIG|AUTo)")
        self.assertIn("report:   proto=DMX src=CH1 pol=norm warn=0 theme=0 hunt=off build=28771234", text)
        self.assertRegex(text, r"live view: \d+ updates in 0\.\d s = \d+\.\d per second")
        self.assertIn("500 µs/div, 1e+06 Sa/s, depth 8000", text)
        self.assertRegex(text, r"screen picture: 153600 bytes in \d+\.\d s; snap\.png written")
        self.assertTrue(text.rstrip().endswith("PASS  (exit code 0)"))
        commands = self.sent()
        self.assertEqual([c for c in commands if not c.endswith("?")], [])       # not one set
        self.assertEqual(commands.count(":SNAP?"), 1)
        for path in realcheck.setting_paths():
            if not path.startswith(":DMM"):
                self.assertIn(path + "?", commands)
        self.assertFalse([c for c in commands if c.startswith(":DMM")])           # not in DMM mode: not even asked
        for name in ("report.txt", "settings_before.txt", "live.png", "snap.png"):
            self.assertTrue(os.path.getsize(self.path(name)) > 0, name)
        self.assertFalse(os.path.exists(self.path("settings_after.txt")))
        with open(self.path("report.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), text)
        with open(self.path("settings_before.txt"), encoding="utf-8") as f:
            saved = dict(line.rstrip("\n").split("\t") for line in f)
        self.assertEqual((saved[":TRIGger:SWEep"], saved[":ACQuire:DEPMem"], saved[":DECode src"], saved[":CH1:PROBe"]),
                         ("AUTo", "8K", "CH1", "10X"))
        self.assertEqual(saved[":DMM:REL"], realcheck.NOT_READ)
        from PySide6 import QtGui
        self.assertEqual((QtGui.QImage(self.path("snap.png")).width(), QtGui.QImage(self.path("live.png")).width()), (320, 900))
        self.assertEqual(self.sim.crashes, [])

    def test_phase_2_runs_the_loop_and_finds_the_scope_as_it_was(self):
        self.sim.s["ch"][0]["coupling"] = "AC"                         # some settings that are not the defaults
        self.sim.dec["src"] = 2
        self.sim.dec["theme"] = 3
        state_before = (self.sim.s["sweep"], self.sim.s["stopped"], self.sim.dec["src"], self.sim.dec["mem_both"])
        code, text = self.run_check("--seconds", "0.2", "--loop", "3")
        self.assertEqual(code, 0, text)
        self.assertRegex(text, r"capture loop: 3 captures in \d+\.\d s = \d+\.\d per second")
        self.assertIn("held meanwhile: sweep Single (was Auto); memory read both channels (was CH1 − CH2); "
                      "single shots (was running)", text)
        self.assertIn("last capture: 8000 samples per channel at 1e+06 Sa/s, read as pair", text)
        self.assertRegex(text, r"settings after the loop: \d+ read, 0 differ from before")
        self.assertIn("sets sent by the loop: :MEMory BOTH / :TRIGger:SWEep SINGle / :TRIGger:SWEep SINGle / "
                      ":TRIGger:SWEep SINGle / :MEMory DIFF / :TRIGger:SWEep AUTo", text)
        self.assertTrue(text.rstrip().endswith("PASS  (exit code 0)"))
        self.assertEqual((self.sim.s["sweep"], self.sim.s["stopped"], self.sim.dec["src"], self.sim.dec["mem_both"]),
                         state_before)
        for name in ("settings_after.txt", "capture.png"):
            self.assertTrue(os.path.getsize(self.path(name)) > 0, name)
        self.assertEqual(self.sim.crashes, [])

    def test_a_scope_found_stopped_is_left_stopped(self):
        self.sim._stop()
        code, text = self.run_check("--seconds", "0.2", "--loop", "2")
        self.assertEqual(code, 0, text)
        self.assertIn("run state STOP", text)
        self.assertTrue(self.sim.s["stopped"])
        self.assertEqual(self.sent()[-1][:1], ":")
        self.assertIn(":RUNNing STOP", self.sent())

    def test_a_setting_that_does_not_come_back_is_printed_and_fails(self):
        class Sticky(simbench.BenchSim):
            """A scope that takes Single sweep and never leaves it again."""

            def feed(self, packet):
                if bytes(packet) == b":TRIGger:SWEep AUTo":
                    self.received.append(bytes(packet))
                    return
                super().feed(packet)
        self.sim = Sticky(realistic=False)
        code, text = self.run_check("--seconds", "0.2", "--loop", "2")
        self.assertEqual(code, 2, text)
        self.assertIn("DIFFERENT :TRIGger:SWEep: was 'AUTo', is now 'SINGle'", text)
        self.assertRegex(text, r"settings after the loop: \d+ read, [12] differ from before")
        self.assertIn("FAIL: see DIFFERENT / PROBLEM above  (exit code 2)", text)

    def test_no_trigger_means_incomplete_and_the_settings_are_still_checked(self):
        self.sim.triggers = False
        old, realcheck.LOOP_SECONDS = realcheck.LOOP_SECONDS, 0.4
        self.addCleanup(setattr, realcheck, "LOOP_SECONDS", old)
        code, text = self.run_check("--seconds", "0.2", "--loop", "5")
        self.assertEqual(code, 3, text)
        self.assertIn("capture loop: 0 captures", text)
        self.assertRegex(text, r"settings after the loop: \d+ read, 0 differ from before")
        self.assertIn("INCOMPLETE: no capture was taken", text)
        self.assertEqual((self.sim.s["sweep"], self.sim.s["stopped"], self.sim.dec["mem_both"]), ("AUTo", False, False))

    def test_stock_firmware_passes_phase_1_and_cannot_do_phase_2(self):
        self.sim = simbench.BenchSim(realistic=False, firmware="stock")
        code, text = self.run_check("--seconds", "0.2")
        self.assertEqual(code, 0, text)
        self.assertIn("screen picture: not taken", text)
        code, text = self.run_check("--seconds", "0.2", "--loop", "2")
        self.assertEqual(code, 2, text)
        self.assertIn("capture loop: not started", text)

    def test_no_scope(self):
        self.sim.disappear()
        code, text = self.run_check()
        self.assertEqual(code, 1, text)
        self.assertIn("no scope: lost", text)
        self.assertTrue(os.path.isfile(self.path("report.txt")))

    def test_the_link_lost_in_the_loop_says_what_was_left(self):
        class Dropping(simbench.BenchSim):
            def feed(self, packet):
                super().feed(packet)
                if bytes(packet) == b":MEMory?":
                    self.disappear()                                   # the cable comes out after the first capture
        self.sim = Dropping(realistic=False)
        code, text = self.run_check("--seconds", "0.2", "--loop", "5")
        self.assertEqual(code, 1, text)
        self.assertIn("LEFT ON THE SCOPE: sweep Single (was Auto)", text)
        self.assertIn("FAIL: the link was lost", text)

    def test_the_real_scope_is_refused_while_the_switch_is_set(self):
        self.assertTrue(safety.real_forbidden())
        code, text = self.run_check(sim=None)                          # no --sim: it would be the scope on USB
        self.assertEqual(code, 1, text)
        self.assertIn(safety.ENV, text)
        self.assertIn("the scope on USB", text)


if __name__ == "__main__":
    unittest.main()


class ConsoleThatCannotShowEverything(unittest.TestCase):
    """Seen on the real scope 2026-12-01: in the resistance function the range text holds an ohm
    sign, and printing it to a Windows console (cp1252) stopped the check half-way."""

    def test_an_ohm_sign_does_not_stop_the_check(self):
        raw = io.BytesIO()
        out = io.TextIOWrapper(raw, encoding="cp1252", newline="\n")
        check = realcheck.Check(None, None, out, None)
        check.say("multimeter: resistance, range 100 M\u03a9")
        out.flush()
        self.assertEqual(raw.getvalue(), b"multimeter: resistance, range 100 M?\n")
        self.assertEqual(check.lines, ["multimeter: resistance, range 100 M\u03a9"])   # the report keeps the sign
