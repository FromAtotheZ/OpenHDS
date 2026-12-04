"""desktop/check_real.py, the read-only check to run on the real scope - here against the simulator.
The point to prove: it asks, parses and times, and never sends anything that changes a setting."""
import io
import os
import pathlib
import re
import shutil
import tempfile
import unittest

import helpers
import check_real
from scopelink import SimScope, parsers

FAST = dict(min_gap=0.0, drain_quiet=0.0, text_gap=0.005, time_scale=0.05)      # simulator only


def run(scope, *args, **link_options):
    out = io.StringIO()
    fd, log_path = tempfile.mkstemp(prefix="scopelink_", suffix=".log")
    os.close(fd)
    try:
        code = check_real.main(["--seconds", "0.2", "--log", log_path, *args], scope=scope, out=out,
                               **(link_options or FAST))
    finally:
        helpers._remove(log_path)
    return code, out.getvalue()


class CheckReal(unittest.TestCase):
    def only_queries(self, sim):
        self.assertTrue(sim.received)
        for packet in sim.received:
            self.assertTrue(packet.endswith(b"?"), packet)           # a query: nothing was set
            self.assertNotIn(b" ", packet)
        self.assertEqual(sim.crashes, [])
        self.assertEqual(sim.rejected, [b":DECode?"] if sim.firmware == "stock" else [])    # stock: the identity gate
        self.assertEqual(len(sim.statuses), len(sim.rejected))        # and no setter ran at all

    def test_the_source_has_no_way_to_set(self):
        with open(check_real.__file__, encoding="utf-8") as f:
            source = f.read()
        for forbidden in (".set(", "build_set(", ".poll(", "confirmed", "_transport", ".write("):
            self.assertNotIn(forbidden, source)

    def test_patched_scope(self):
        sim = SimScope()
        code, text = run(sim)
        self.assertEqual(code, 0, text)
        self.only_queries(sim)
        self.assertIn("patched firmware, build 28771234", text)
        self.assertRegex(text, r"live loop 0\.\d s: \d+ updates = [\d.]+ per second")
        self.assertIn("unexpected replies: none", text)
        self.assertRegex(text, r"\d+ queries sent, no setter")
        for query in (b"*IDN?", b":MODel?", b":DECode?", b":CH1:SCALe?", b":CH2:OFFSet?", b":HORizontal:SCALe?",
                      b":TRIGger:STATus?", b":TRIGger:EDGe:LEVel?", b":ACQuire:DEPMem?", b":MEASurement:CH1:PKPK?",
                      b":MEASurement:CH2:NWIDth?", b":DATa:WAVe:SCReen:HEAD?", b":DATa:WAVe:SCReen:CH1?",
                      b":DATa:WAVe:SCReen:CH2?", b":SHUTdown:TIMe?", b":FUNCtion:FREQuency?", b":MODe?"):
            self.assertIn(query, sim.received)
        for query in (b":SNAP?", b":MEMory?", b":DMM:MEAS?"):          # slow, needs a stopped scope, needs DMM mode
            self.assertNotIn(query, sim.received)
        self.assertGreaterEqual(sim.received.count(b":DATa:WAVe:SCReen:CH1?"), 3)

    def test_what_it_reads_into_the_replies(self):
        code, text = run(SimScope())
        self.assertRegex(text, r":CH1:SCALe +[\d.]+ +1e\+00 +setter form 1V")
        self.assertRegex(text, r":HORizontal:SCALe +[\d.]+ +1e-03 +setter form 1\.0ms")
        self.assertRegex(text, r":SHUTdown:TIMe +[\d.]+ +30min +setter form 30")
        self.assertRegex(text, r":MEASurement:CH1:FREQuency +[\d.]+ +1\.0000e\+03 +1000")
        self.assertRegex(text, r":TRIGger:STATus +[\d.]+ +TRIG +status")
        self.assertRegex(text, r"header: 5\d\d bytes; 1 ms/div, 250000 Sa/s, 4000 points, TRIG")
        self.assertRegex(text, r"CH1: 600 bytes, 300 \(max, min\) pairs, -1\.\d+ \.\. 1\.\d+ V")
        self.assertRegex(text, r"decode report: proto=DMX status=none build=28771234 up=\d+ ms, theme 0, "
                               r"0 packet lines, ended by `# end`")

    def test_a_report_from_before_the_end_line(self):
        code, text = run(SimScope(report_end=False), text_gap=0.05, min_gap=0.0, drain_quiet=0.0, time_scale=0.05)
        self.assertEqual(code, 0, text)
        self.assertRegex(text, r"decode report: proto=DMX status=none build=28771234 up=\d+ ms, theme None, "
                               r"0 packet lines, ended by silence")

    def test_the_duty_cycle_of_an_untouched_generator(self):
        """The real scope answered :FUNCtion:DTYCycle? with `500.000` (2026-12-01): the factory default
        as stored, which nobody has set and no setter would take. It is shown as such and is no
        unexpected reply; a duty cycle that was set reads back as a percentage and is taken as one."""
        sim = SimScope()
        self.assertEqual(sim.s["gen"]["duty"], 500.0)
        code, text = run(sim)
        self.assertEqual(code, 0, text)
        self.assertRegex(text, r":FUNCtion:DTYCycle +[\d.]+ +500\.000 +a state this app does not set")
        self.assertIn("unexpected replies: none", text)
        sim = SimScope()
        sim.feed(b":FUNCtion:DTYCycle 25.0")
        sim.received.clear()
        code, text = run(sim)
        self.assertEqual(code, 0, text)
        self.assertRegex(text, r":FUNCtion:DTYCycle +[\d.]+ +25\.000 +setter form 25\.0")
        sim = SimScope()
        sim.s["gen"]["duty"] = 250.0                                   # any other value over 100 is not known
        code, text = run(sim)
        self.assertEqual(code, 3, text)
        self.assertRegex(text, r":FUNCtion:DTYCycle.*UNEXPECTED")

    def test_dmm_queries_only_in_dmm_mode(self):
        sim = SimScope()
        sim.feed(b":MODe DMM")
        sim.received.clear()
        code, text = run(sim)
        self.assertEqual(code, 0, text)
        self.only_queries(sim)
        self.assertIn(b":DMM:MEAS?", sim.received)
        self.assertRegex(text, r":DMM:MEAS +[\d.]+ +1\.2345e\+00 +1\.2345")

    def test_stock_and_safe_mode(self):
        sim = SimScope(firmware="stock")
        code, text = run(sim)
        self.assertEqual(code, 0, text)
        self.only_queries(sim)
        self.assertIn("stock firmware", text)
        self.assertEqual(sim.received.count(b":DECode?"), 1)           # the identity gate only
        sim = SimScope(firmware="safe")
        code, text = run(sim)
        self.assertEqual(code, 0, text)
        self.only_queries(sim)
        self.assertIn("decode report: safe mode", text)

    def test_a_foreign_device_gets_the_identity_queries_only(self):
        sim = SimScope(idn="OWON,HDS1234X,SIM00002,V4.0.1")
        code, text = run(sim)
        self.assertEqual(code, 2)
        self.assertEqual(sim.received, [b"*IDN?"])
        self.assertIn("not a known model of the HDS200 / HDS300 family", text)

    def test_another_model_and_one_without_generator(self):
        for model, generator in (("HDS2102S_LS", True), ("HDS2202_LS", False)):
            sim = SimScope(model=model)
            code, text = run(sim)
            self.assertEqual(code, 0, text)
            self.only_queries(sim)
            self.assertIn(f"model {model} ({sim.spec.display})", text)
            self.assertEqual(any(p.startswith((b":FUNCtion", b":CHANnel")) for p in sim.received), generator, model)
            if not generator:
                self.assertRegex(text, r":FUNCtion:FREQuency +- +skipped: :FUNCtion:FREQuency\? not sent: the HDS2202 "
                                       r"has no signal generator")

    def test_a_scope_that_stops_answering(self):
        class Dies(SimScope):
            def feed(self, packet):
                if len(self.received) == 10:
                    self.go_silent()
                super().feed(packet)
        sim = Dies()
        code, text = run(sim)
        self.assertEqual(code, 1)
        self.assertIn("the link is lost", text)
        self.assertLessEqual(len(sim.received), 13)                    # the command, one probe, then nothing

    def test_no_scope(self):
        sim = SimScope()
        sim.disappear()
        code, text = run(sim)
        self.assertEqual(code, 1)

    def test_an_unexpected_reply_is_pointed_out(self):
        class Odd(SimScope):                                           # as the real header surprised the parser
            def _rate_text(self):
                return "250 kilosamples"
        sim = Odd()
        sim.s["ch"][0]["coupling"] = "FLOAT"                           # a word the table does not know
        code, text = run(sim)
        self.assertEqual(code, 3, text)
        self.only_queries(sim)
        self.assertRegex(text, r"unexpected replies: 2")
        self.assertRegex(text, r":CH1:COUPling.*UNEXPECTED")
        self.assertRegex(text, r"header.*UNEXPECTED.*250 kilosamples")

    def test_at_the_real_pace_the_live_loop_gives_about_ten_updates_per_second(self):
        sim = SimScope(realistic=True)
        out = io.StringIO()
        fd, log_path = tempfile.mkstemp(prefix="scopelink_", suffix=".log")
        os.close(fd)
        self.addCleanup(helpers._remove, log_path)
        code = check_real.main(["--seconds", "1", "--log", log_path, "--only-live"], scope=sim, out=out)
        self.assertEqual(code, 0, out.getvalue())
        rate = float(re.search(r"= ([\d.]+) per second", out.getvalue()).group(1))
        self.assertGreater(rate, 5.0)                                  # 3 queries of 26 ms + drain + gap each
        self.assertLess(rate, 13.0)
        self.only_queries(sim)

    def test_save_writes_the_same_layout_as_the_saved_real_replies(self):
        folder = tempfile.mkdtemp(prefix="scopelink_save_")
        self.addCleanup(shutil.rmtree, folder, True)
        sim = SimScope()
        code, text = run(sim, "--save", folder)
        self.assertEqual(code, 0, text)
        self.only_queries(sim)
        names = sorted(os.listdir(folder))
        self.assertEqual(names, ["ch1.bin", "ch2.bin", "decode_report.txt", "head.json", "queries.txt"])
        read = lambda name: pathlib.Path(folder, name).read_bytes()            # noqa: E731
        head = parsers.parse_head(read("head.json"))
        self.assertEqual(len(read("ch1.bin")), head.datalen)
        parsers.parse_waveform(read("ch2.bin"), head, 2)
        parsers.parse_decode_report(read("decode_report.txt"))
        lines = [ln for ln in read("queries.txt").decode("ascii").splitlines() if ln]
        self.assertGreater(len(lines), 60)
        self.assertIn(":CH1:SCALe?\t1e+00", lines)
        real = [ln for ln in helpers.real("queries.txt").decode("ascii").splitlines() if ln]
        self.assertTrue(all("\t" in ln for ln in real + lines))


if __name__ == "__main__":
    unittest.main()
