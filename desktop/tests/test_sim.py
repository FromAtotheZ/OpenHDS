"""The simulated scope, fed directly on its device side (no gate in the way): it must answer the
way scpi.md describes and record a crash for everything the real scope would crash on."""
from not_published import not_published
import json
import re
import struct
import time
import unittest

import numpy as np

import helpers
from scopelink import parsers, table
from scopelink.sim import TEST_GONE_BUILD, SimScope, SimTransport
from scopelink.table import TABLE, Reply, build_query, build_set


def ask(sim, data):
    sim.feed(data)
    return sim.take()


def frame(reply):
    n = struct.unpack_from("<I", reply)[0]
    assert len(reply) == 4 + n, (n, len(reply))
    return reply[4:]


class CrashRules(unittest.TestCase):
    """scpi.md 1.7: a NULL handler is called without a check."""

    def crashes(self, data, firmware="patched"):
        sim = SimScope(firmware=firmware)
        self.assertEqual(ask(sim, data), b"", data)
        self.assertEqual(len(sim.crashes), 1, f"{data!r}: {sim.crashes}")
        self.assertEqual(ask(sim, b"*IDN?"), b"", "a crashed scope is silent")

    def test_query_on_a_set_only_node(self):
        for data in (b":AUToseton?", b":PRACTISE:KEYSET?", b":AUT?"):
            self.crashes(data)
        for data in (b":SERial?", b":SECurity?", b":VIDEO?", b":VOLFULL?", b":Selfcorrec?", b":DOWNload:TXT?"):
            self.crashes(data, "stock")

    def test_set_on_a_query_only_node(self):
        for data in (b":MODel X", b":TRIGger:STATus 1", b":DATa:WAVe:SCReen:CH1 1", b":DATa:WAVe:SCReen:HEAD 1",
                     b":DATa:WAVe:SCReen 1", b":MEASurement:CH1:PKPK 1", b":MEAS:CH2:FREQ 1", b":DMM:MEAS 1",
                     b":PRACTISE:KEY 1"):
            self.crashes(data)

    def test_anything_on_a_branch_node(self):
        for branch in (b":CH1", b":CH2", b":HORizontal", b":HOR", b":ACQuire", b":DATa", b":DATa:WAVe", b":TRIGger",
                       b":TRIG", b":TRIGger:SINGle", b":MEASurement", b":MEAS", b":MEASurement:CH1", b":MEAS:CH2",
                       b":SHUTdown", b":DISPlay", b":DOWNload"):
            self.crashes(branch + b"?")
            self.crashes(branch + b" ON")

    def test_hash_calibration_packets_and_destructive_commands(self):
        for data in (b":CH1:SCALe 1#", b"#", b":DOWNload:TXT #12", b"STARTCLCS", b"STARTCLCG1#", b"CLCG1.0#",
                     b"DMM1.0", b":INTernal:SOFTWARERESET 1", b":INT:SOFTWARERESET?", b":INTernal:COLOR:1 5",
                     b":PRACTISE ON", b":PRACTISE:BEEP ON", b":PRACTISE:DMMCAL ON", b":PRACTISE:ADCTest ON",
                     b":PRACTISE:TXT?", b":DOWNload:STARt?", b":AUT 1", b":S 1"):
            self.crashes(data)
        for data in (b":SECurity ON", b":SEC OFF", b":VIDEO 01,0000", b":VOLFULL 1,2", b":SERial ABC",
                     b":Selfcorrec 1", b":SELFCORREC 1"):
            self.crashes(data, "stock")

    def test_what_the_real_scope_ignores_is_not_a_crash(self):
        """Unknown nodes, syntax errors and refused values: status only, no reply (scpi.md 1.6)."""
        sim = SimScope()
        for data in (b":FOO?", b":FOO:BAR 1", b":HORI:SCALe?", b":TRIGger:SINGle:SWEep?", b":CH1:SCALe:X?",
                     b":CH4:SCALe?", b":AUToseton", b":CH1:SCALe", b"*XYZ?", b"CH1:SCALe?", b":A", b"",
                     b":CH1:SCALe 1{", b":A:B:C:D:E:F:G?", b":CH1:COUPling XX", b":CH1:SCALe 5mV",
                     b":SECurity ON", b":VIDEO 1,2", b":VOLFULL 1,2", b":SERial x", b":SERial?",
                     b":DATa:WAVe:SCReen:HEAD? xxxxxxxxxxxxx"):
            self.assertEqual(ask(sim, data), b"", data)
        self.assertEqual(sim.crashes, [])
        self.assertTrue(ask(sim, b"*IDN?").startswith(b"OWON,HDS2202S,"))

    def test_first_letter_of_decode_arms_an_update(self):
        """Why the table takes exact words: the firmware looks at one letter (fw/decode_ui.c)."""
        for word in (b"UPGRADE", b"U", b"undo", b"UART"):
            sim = SimScope()
            sim.feed(b":DECode " + word)
            self.assertEqual(sim.updates_armed, 1, word)
            self.assertTrue(sim.gone, word)                    # USB turns into the drive
        for word in (b"RESET", b"reload", b"RE"):
            sim = SimScope()
            sim.feed(b":DECode " + word)
            self.assertEqual(sim.reboots, 1, word)
        sim = SimScope()
        sim.feed(b":DECode GO")
        self.assertEqual(sim.gen_changes, 1)


class Names(unittest.TestCase):
    def test_short_and_long_forms_but_nothing_between(self):
        sim = SimScope()
        for data in (b":HORizontal:SCALe?", b":HOR:SCAL?", b":HORIZONTAL:SCALE?", b":hor:scale?"):
            self.assertEqual(ask(sim, data), b"1e-03\n", data)
        for data in (b":HORI:SCALe?", b":HORizontal:SCA?", b":HORIZ:SCALE?"):
            self.assertEqual(ask(sim, data), b"", data)
        self.assertEqual(sim.crashes, [])

    def test_several_commands_in_one_packet(self):
        sim = SimScope()
        self.assertEqual(ask(sim, b":CH1:COUPling AC;:CH1:COUPling?\n:CH2:COUPling?"), b"AC\nDC\n")


class Settings(unittest.TestCase):
    def setUp(self):
        self.sim = SimScope()

    def q(self, data):
        return ask(self.sim, data).decode("ascii").rstrip("\n")

    def test_identity(self):
        self.assertRegex(self.q(b"*IDN?"), r"^OWON,HDS2202S,\w+,V[\d.]+$")
        self.assertEqual(self.q(b":MODel?"), "HDS2202S_LS")

    def test_scale_rounds_up_and_reads_back_with_one_digit(self):
        for arg, reply in ((b"1V", "1e+00"), (b"0.2V", "2e-01"), (b"0.3V", "5e-01"), (b"200mV", "2e-01"),
                           (b"0.11V", "2e-01"), (b"100V", "1e+02")):
            self.sim.feed(b":CH1:SCALe " + arg)
            self.assertEqual(self.q(b":CH1:SCALe?"), reply, arg)
        self.sim.feed(b":CH1:SCALe 0.05V")                   # below 10 mV x 10X: refused, value kept
        self.assertEqual(self.q(b":CH1:SCALe?"), "1e+02")
        self.sim.feed(b":CH1:PROBe 1X")
        self.assertEqual(self.q(b":CH1:PROBe?"), "1X")
        self.assertEqual(self.q(b":CH1:SCALe?"), "1e+01")    # tip V/div follows the probe factor

    def test_scale_on_a_channel_that_is_off_is_not_applied(self):
        self.sim.feed(b":CH2:DISPlay OFF")
        self.sim.feed(b":CH2:SCALe 5V")
        self.assertEqual(self.q(b":CH2:SCALe?"), "1e+00")

    def test_offset_in_divisions_truncated_to_a_count(self):
        self.sim.feed(b":CH1:OFFSet 1.00")
        self.assertEqual(self.q(b":CH1:OFFSet?"), "1.00")
        self.sim.feed(b":CH1:OFFSet -0.99")                  # -24.75 counts -> -24
        self.assertEqual(self.q(b":CH1:OFFSet?"), "-0.96")
        self.sim.feed(b":CH1:OFFSet 20.00")                  # clamped
        self.assertLess(float(self.q(b":CH1:OFFSet?")), 20.0)

    def test_timebase_needs_lower_case(self):
        self.sim.feed(b":HORizontal:SCALe 20us")
        self.assertEqual(self.q(b":HORizontal:SCALe?"), "2e-05")
        self.sim.feed(b":HORizontal:SCALe 2ms")              # V2.5.1 adds the .0 itself
        self.assertEqual(self.q(b":HORizontal:SCALe?"), "2e-03")
        self.sim.feed(b":HORizontal:SCALe 0.5ms")            # 0.0ms: refused
        self.assertEqual(self.q(b":HORizontal:SCALe?"), "2e-03")
        self.sim.feed(b":HORizontal:SCALe 20US")             # loses its unit: 20 ns
        self.assertEqual(self.q(b":HORizontal:SCALe?"), "2e-08")

    def test_keyword_settings(self):
        for path, arg, reply in ((b":CH1:COUPling", b"GND", "GND"), (b":CH2:BANDwidth", b"ON", "ON"),
                                 (b":CH1:DISPlay", b"OFF", "OFF"), (b":ACQuire:MODe", b"PEAK", "PEAK"),
                                 (b":ACQuire:DEPMem", b"8K", "8K"), (b":TRIGger:EDGe", b"FALL", "FALL"),
                                 (b":TRIGger:SOURce", b"CH2", "CH2"), (b":TRIGger:COUPling", b"AC", "AC"),
                                 (b":TRIGger:SWEep", b"NORMal", "NORMal"), (b":HORizontal:REFResh", b"LOW", "LOW"),
                                 (b":MEASurement:DISPlay", b"ON", "ON"), (b":SHUTdown:TIMe", b"30", "30min"),
                                 (b":SHUTdown:TIMe", b"UNLIMITED", "Unlimited"), (b":DISPlay:BRIGhtness", b"50", "50%"),
                                 (b":DISPlay:BACKlighttime", b"120", "120s"), (b":DISPlay:MENutime", b"5", "5s"),
                                 (b":MODe", b"DMM", "DMM"), (b":CHANnel", b"ON", "ON")):
            self.sim.feed(path + b" " + arg)
            self.assertEqual(self.q(path + b"?"), reply, path)
        self.assertEqual(self.sim.crashes, [])

    def test_case_traps(self):
        self.sim.feed(b":SHUTdown:TIMe unlimited")           # must be upper case: refused
        self.assertEqual(self.q(b":SHUTdown:TIMe?"), "30min")
        self.sim.feed(b":CH1:PROBe:UNIT v")                  # only upper-case V is voltage
        self.assertEqual(self.q(b":CH1:PROBe:UNIT?"), "A")
        self.sim.feed(b":CH1:PROBe:UNIT V")
        self.assertEqual(self.q(b":CH1:PROBe:UNIT?"), "V")

    def test_depth_is_refused_while_stopped(self):
        self.sim.feed(b":RUNNing STOP")
        self.assertEqual(self.q(b":RUNNing?"), "STOP")
        self.sim.feed(b":ACQuire:DEPMem 8K")
        self.assertEqual(self.q(b":ACQuire:DEPMem?"), "4K")
        self.sim.feed(b":RUNNing RUN")
        self.sim.feed(b":ACQuire:DEPMem 8K")
        self.assertEqual(self.q(b":ACQuire:DEPMem?"), "8K")

    def test_trigger_level_text_and_clamp(self):
        self.sim.feed(b":TRIGger:EDGe:LEVel 0.8V")
        self.assertEqual(self.q(b":TRIGger:EDGe:LEVel?"), "800mV")
        self.sim.feed(b":TRIGger:EDGe:LEVel -1.2V")
        self.assertEqual(self.q(b":TRIGger:EDGe:LEVel?"), "-1.20 V")
        self.sim.feed(b":TRIGger:EDGe:LEVel 1000V")          # 1 V/div: clamped to 4 divisions
        self.assertEqual(self.q(b":TRIGger:EDGe:LEVel?"), "4.00 V")

    def test_single_shot(self):
        self.assertIn(self.q(b":TRIGger:STATus?"), ("TRIG", "AUTo"))
        self.sim.feed(b":TRIGger:SWEep SINGle")
        seen = [self.q(b":TRIGger:STATus?") for _ in range(6)]
        self.assertEqual(seen[-1], "STOP")
        self.assertEqual(self.q(b":RUNNing?"), "STOP")
        self.sim.feed(b":RUNNing RUN")                       # scpi.md 6.9: RUN alone does not re-arm
        seen = [self.q(b":TRIGger:STATus?") for _ in range(6)]
        self.assertEqual(set(seen), {"READy"})
        self.sim.feed(b":TRIGger:SWEep SINGle")              # this does
        seen = [self.q(b":TRIGger:STATus?") for _ in range(6)]
        self.assertEqual(seen[-1], "STOP")

    def test_rst_restores_defaults(self):
        self.sim.feed(b":CH1:COUPling AC")
        self.sim.feed(b":MODe DMM")
        self.sim.feed(b"*RST")
        self.assertEqual(self.q(b":CH1:COUPling?"), "DC")
        self.assertEqual(self.q(b":MODe?"), "OSC")

    def test_generator(self):
        self.assertEqual(self.q(b":CHANnel?"), "OFF")
        self.sim.feed(b":FUNCtion SQUare")                   # selecting a waveform switches the output on
        self.assertEqual(self.q(b":FUNCtion?"), "SQUare")
        self.assertEqual(self.q(b":CHANnel?"), "ON")
        self.sim.feed(b":FUNCtion:FREQuency 2.500000e+03")
        self.assertEqual(self.q(b":FUNCtion:FREQuency?"), "2.500000e+03")
        self.sim.feed(b":FUNCtion:FREQuency 1kHz")           # unit read from the 3rd character from the end
        self.assertEqual(self.q(b":FUNCtion:FREQuency?"), "1.000000e+03")
        self.sim.feed(b":FUNCtion:FREQuency 1k")             # scpi.md 6.20: read as 1 Hz
        self.assertEqual(self.q(b":FUNCtion:FREQuency?"), "1.000000e+00")
        self.sim.feed(b":FUNCtion:DTYCycle 25.0")
        self.assertEqual(self.q(b":FUNCtion:DTYCycle?"), "25.000")
        self.sim.feed(b":FUNCtion:LOAD INF")
        self.assertEqual(self.q(b":FUNCtion:LOAD?"), "INF")

    def test_keyset_leaves_a_stray_reply(self):
        self.sim.feed(b":PRACTISE:KEYSET 18")                # Run/Stop key
        self.assertNotEqual(self.sim.take(), b"")
        self.assertEqual(self.q(b":RUNNing?"), "STOP")


class ScreenData(unittest.TestCase):
    def setUp(self):
        self.sim = SimScope()

    def head(self):
        return parsers.parse_head(frame(ask(self.sim, b":DATa:WAVe:SCReen:HEAD?")))

    def test_header_follows_the_settings(self):
        raw = frame(ask(self.sim, b":DATa:WAVe:SCReen:HEAD?"))
        self.assertLessEqual(len(raw), 650)
        self.assertNotIn(b"\n", raw)
        h = self.head()
        self.assertEqual((h.model, h.depth, h.datalen), ("HDS2202S_LS", 4000, 600))
        self.assertAlmostEqual(h.timebase, 1e-3)
        for cmd in (b":HORizontal:SCALe 200us", b":HORizontal:OFFSet 4.00", b":CH1:SCALe 2V", b":CH1:OFFSet -1.00",
                    b":CH2:COUPling AC", b":CH2:DISPlay OFF", b":ACQuire:DEPMem 8K", b":TRIGger:EDGe FALL",
                    b":TRIGger:SOURce CH2", b":TRIGger:SWEep NORMal", b":TRIGger:EDGe:LEVel 0.5V"):
            self.sim.feed(cmd)
        h = self.head()
        self.assertAlmostEqual(h.timebase, 200e-6)
        self.assertEqual(h.hoffset, 100)
        self.assertAlmostEqual(h.channels[0].scale, 2.0)
        self.assertEqual(h.channels[0].offset, -25)
        self.assertEqual((h.channels[1].coupling, h.channels[1].display), ("AC", False))
        self.assertEqual(h.depth, 8000)
        self.assertAlmostEqual(h.sample_rate, 2.5e6)             # 8K at 200 us/div (NOTES: 4K gives 1.25 MSa/s)
        self.assertEqual((h.trigger.edge, h.trigger.channel, h.trigger.sweep), ("FALL", "CH2", "NORMal"))
        self.assertAlmostEqual(h.trigger.level, 0.5)

    def test_frames_are_600_bytes_of_max_min_pairs_while_running(self):
        for ch in (b"CH1", b"CH2"):
            raw = frame(ask(self.sim, b":DATa:WAVe:SCReen:" + ch + b"?"))
            self.assertEqual(len(raw), 600)
            w = parsers.parse_waveform(raw, self.head(), int(ch[2:]))
            self.assertTrue((w.v_max >= w.v_min).all())

    def test_waveform_follows_volts_per_division_and_offset(self):
        self.sim.signals[0].update(kind="sine", freq=1000.0, vpp=2.0, dc=0.0)
        spans = {}
        for vdiv in (b"1V", b"2V"):
            self.sim.feed(b":CH1:SCALe " + vdiv)
            w = parsers.parse_waveform(frame(ask(self.sim, b":DATa:WAVe:SCReen:CH1?")), self.head(), 1)
            spans[vdiv] = int(w.raw[8:].max()) - int(w.raw[8:].min())
            self.assertAlmostEqual(w.v_max[8:].max() - w.v_min[8:].min(), 2.0, delta=0.25)   # still 2 Vpp in volts
        self.assertAlmostEqual(spans[b"1V"] / spans[b"2V"], 2.0, delta=0.3)                 # half the counts
        self.sim.feed(b":CH1:OFFSet 2.00")
        w = parsers.parse_waveform(frame(ask(self.sim, b":DATa:WAVe:SCReen:CH1?")), self.head(), 1)
        self.assertAlmostEqual(float(w.raw[8:].astype(int).mean()), 50.0, delta=4)           # 2 divisions up

    def test_waveform_follows_the_timebase(self):
        self.sim.signals[0].update(kind="sine", freq=1000.0, vpp=2.0, dc=0.0)
        self.sim.feed(b":CH1:SCALe 1V")

        def cycles():
            w = parsers.parse_waveform(frame(ask(self.sim, b":DATa:WAVe:SCReen:CH1?")), self.head(), 1)
            above = w.v[8:] > 0
            return int((above[1:] & ~above[:-1]).sum())          # rising zero crossings
        self.sim.feed(b":HORizontal:SCALe 1.0ms")                # 12 ms across: 12 cycles
        self.assertAlmostEqual(cycles(), 12, delta=1)
        self.sim.feed(b":HORizontal:SCALe 200us")                # 2.4 ms across
        self.assertAlmostEqual(cycles(), 2, delta=1)

    def test_stopped_and_zoomed_gives_300_plain_samples(self):
        self.sim.feed(b":HORizontal:SCALe 200us")
        self.sim.feed(b":RUNNing STOP")
        first = ask(self.sim, b":DATa:WAVe:SCReen:CH1?")
        self.assertEqual(ask(self.sim, b":DATa:WAVe:SCReen:CH1?"), first)        # a stopped capture does not change
        self.sim.feed(b":HORizontal:SCALe 20us")
        self.assertEqual(len(frame(ask(self.sim, b":DATa:WAVe:SCReen:CH1?"))), 300)
        self.assertEqual(self.head().datalen, 300)
        self.sim.feed(b":HORizontal:SCALe 5.0ms")                # zooming out of the record is refused
        self.assertAlmostEqual(self.head().timebase, 20e-6)

    def test_measurements(self):
        self.sim.signals[0].update(kind="sine", freq=1000.0, vpp=2.0, dc=0.5)
        m = {item: parsers.parse_measurement(ask(self.sim, f":MEASurement:CH1:{item}?".encode()).decode()).value
             for item in ("FREQuency", "PERiod", "PKPK", "MAX", "MIN", "AVERage", "VAMP", "RMS", "PWIDth")}
        self.assertAlmostEqual(m["FREQuency"], 1000.0)
        self.assertAlmostEqual(m["PERiod"], 1e-3)
        self.assertAlmostEqual(m["PKPK"], 2.0)
        self.assertAlmostEqual(m["MAX"], 1.5)
        self.assertAlmostEqual(m["MIN"], -0.5)
        self.assertAlmostEqual(m["AVERage"], 0.5)
        self.assertRegex(ask(self.sim, b":MEASurement:CH1:FREQuency?").decode(), r"^\d\.\d{4}e[+-]\d\d\n$")
        self.sim.feed(b":CH1:DISPlay OFF")                       # off reads as zero (scpi.md 6.16)
        self.assertEqual(ask(self.sim, b":MEASurement:CH1:PKPK?"), b"0.0000e+00\n")


class RealFormats(unittest.TestCase):
    """Set up like the scope was when its replies were saved (tests/data/real_2026-12-01), the
    simulator must answer in the same formats - to the byte where nothing was measured."""

    def like_the_real_scope(self, **kw):
        sim = SimScope(**kw)
        for signal in sim.signals:
            signal.update(kind="dc", dc=0.0)                         # nothing connected
        sim.feed(b":CH1:OFFSet 2.00")
        sim.feed(b":CH2:OFFSet -2.00")
        return sim

    def test_header_is_the_real_one_byte_for_byte(self):
        sim = self.like_the_real_scope()
        self.assertEqual(frame(ask(sim, b":DATa:WAVe:SCReen:HEAD?")), helpers.real("head_running_1ms_4k.json"))

    def test_line_replies_are_the_real_ones(self):
        sim = self.like_the_real_scope()
        real = helpers.real_queries()
        self.assertEqual(len(real), 12)
        for command, reply in real.items():
            got = ask(sim, command.encode("ascii")).decode("ascii")
            if command == "*IDN?":                                   # its own serial number, the same shape
                self.assertRegex(reply, r"^OWON,HDS2202S,\w+,V2\.5\.1$")
                self.assertRegex(got, r"^OWON,HDS2202S,\w+,V2\.5\.1\n$")
            elif command == ":MEASurement:CH1:PKPK?":                # the real one measured its noise
                self.assertRegex(reply, r"^\d\.\d{4}e[+-]\d\d$")
                self.assertRegex(got, r"^\d\.\d{4}e[+-]\d\d\n$")
            else:
                self.assertEqual(got, reply + "\n", command)

    def test_decode_report_is_the_real_one_but_for_the_uptime(self):
        """The saved report is of build 28856937, from before the `# end` line and the theme= field."""
        real = helpers.real("decode_report_idle.txt").decode("ascii")
        got = ask(self.like_the_real_scope(build=28856937, report_end=False), b":DECode?").decode("ascii")
        self.assertEqual(re.sub(r" up=\d+ ", " up=N ", got), re.sub(r" up=\d+ ", " up=N ", real))
        self.assertIn(" up=", got)

    def test_decode_report_of_the_current_build_adds_theme_and_the_end_line(self):
        """fw/decode_ui.c decode_report: ` theme=<n>` before ` build=<n>`, and `# end` as the last line."""
        real = helpers.real("decode_report_idle.txt").decode("ascii")
        got = ask(self.like_the_real_scope(build=28856937), b":DECode?").decode("ascii")
        expected = real.replace(" build=", " theme=0 build=").rstrip("\n") + "\n# end\n"
        self.assertEqual(re.sub(r" up=\d+ ", " up=N ", got), re.sub(r" up=\d+ ", " up=N ", expected))

    def test_generator_replies_are_the_real_ones_in_form(self):
        """The 15 generator replies saved from the scope: the simulator answers each in the same form,
        and its duty cycle, like the real one's, reads 500.000 until it is set (the factory default
        stores 5000 and the query prints the stored value / 10; scpi.md 3.7, dmm_and_generator.md 2.9)."""
        sim = self.like_the_real_scope()
        real = helpers.real_queries("generator_queries.txt")
        self.assertEqual(len(real), 15)
        for command, reply in real.items():
            got = ask(sim, command.encode("ascii")).decode("ascii").rstrip("\n")
            shape = re.sub(r"\d", "9", reply)
            if re.fullmatch(r"-?9\.9+e[+-]99", shape):          # %e: any value, the same form
                self.assertRegex(got, r"^-?\d\.\d{6}e[+-]\d\d$", command)
            elif command == ":FUNCtion:SYMMetry?":
                self.assertRegex(got, r"^\d+\.\d$", command)
            elif command == ":FUNCtion:LOAD?":
                self.assertIn(got, ("INF", "DEF"), command)
            else:
                self.assertEqual(got, reply, command)
        self.assertEqual(ask(sim, b":FUNCtion:DTYCycle?"), b"500.000\n")

    @not_published
    def test_frames_look_like_the_real_ones(self):
        sim = self.like_the_real_scope()
        for ch, name, zero in ((b"CH1", "ch1_running_1ms_4k.bin", 50), (b"CH2", "ch2_running_1ms_4k.bin", -50)):
            real = np.frombuffer(helpers.real(name), dtype=np.int8)
            got = np.frombuffer(frame(ask(sim, b":DATa:WAVe:SCReen:" + ch + b"?")), dtype=np.int8)
            self.assertEqual(got.shape, real.shape)
            for what, data in (("real", real), ("simulated", got)):  # the same statements hold for both
                self.assertTrue((data[0::2] >= data[1::2]).all(), what)          # (max, min) pairs
                self.assertTrue((np.abs(data.astype(int) - zero) <= 4).all(), what)   # flat, on the zero line
                self.assertGreater(int(data.max()) - int(data.min()), 0, what)   # with a count or two of noise
                self.assertTrue((data[:8] != 0).all(), what)                     # and no zero pad at the start

    def test_sample_rate_texts_come_from_the_firmware_table(self):
        sim = SimScope()
        seen = set()
        for depth in (b"4K", b"8K"):
            sim.feed(b":ACQuire:DEPMem " + depth)
            for tb in table.TIMEBASES:
                sim.feed(b":HORizontal:SCALe " + tb.encode())
                seen.add(json.loads(frame(ask(sim, b":DATa:WAVe:SCReen:HEAD?")))["SAMPLE"]["SAMPLERATE"])
        self.assertLessEqual(seen, set(helpers.RATE_TEXTS))
        for text in ("1GSa/s", "1.25MSa/s", "250KSa/s", "12.5KSa/s", "0.25Sa/s"):
            self.assertIn(text, seen)

    def test_level_and_scale_texts(self):
        sim = SimScope()
        level = lambda: json.loads(frame(ask(sim, b":DATa:WAVe:SCReen:HEAD?")))["Trig"]["Items"]["Level"]   # noqa: E731
        self.assertEqual(level(), "0.00pV")                          # zero takes the smallest prefix
        for arg, text in ((b"0.8V", "800mV"), (b"-1.2V", "-1.20 V"), (b"0.02V", "20.0mV"), (b"0V", "0.00pV")):
            sim.feed(b":TRIGger:EDGe:LEVel " + arg)
            self.assertEqual(level(), text)
            self.assertEqual(ask(sim, b":TRIGger:EDGe:LEVel?").decode().rstrip("\n"), text)
            self.assertEqual(parsers.parse_quantity(text), float(arg[:-1]))


class RealTiming(unittest.TestCase):
    """Measured on the scope (2026-12-01): about 26 ms to the first reply byte, 0.25 ms per 64-byte
    packet, :MEMory? 4004 bytes in 42 ms, :SNAP? in 5.5 s, back 3 s after REBOOT, 7 s + delay after UPDATE."""

    def collect(self, transport, command, size):
        t0 = time.perf_counter()
        transport.write(command)
        data = bytearray()
        while len(data) < size and time.perf_counter() - t0 < 5.0:
            data += transport.read(0.05)
        return bytes(data), time.perf_counter() - t0

    def test_replies_are_instant_unless_asked(self):
        sim = SimScope()
        transport = SimTransport(sim)
        transport.write(build_query(":MODel"))
        self.assertEqual(transport.read(0.0), b"HDS2202S_LS\n")
        self.assertEqual((SimScope(realistic=True).latency, SimScope(realistic=True).packet_time), (0.026, 0.00025))
        self.assertEqual((SimScope(realistic=True).snap_seconds, SimScope(realistic=True).reboot_seconds,
                          SimScope(realistic=True).update_seconds), (5.5, 3.0, 7.0))

    def test_first_byte_after_a_main_loop_pass(self):
        transport = SimTransport(SimScope(realistic=True))
        t0 = time.perf_counter()
        transport.write(build_query(":MODel"))
        self.assertEqual(transport.read(0.0), b"")                   # not there yet
        self.assertEqual(transport.read(0.010), b"")                 # nor 10 ms later
        self.assertEqual(transport.read(0.5), b"HDS2202S_LS\n")
        self.assertGreaterEqual(time.perf_counter() - t0, 0.026)
        self.assertLess(time.perf_counter() - t0, 0.2)

    def test_frames_take_a_quarter_millisecond_per_packet(self):
        sim = SimScope(realistic=True)
        transport = SimTransport(sim)
        data, seconds = self.collect(transport, build_query(":DATa:WAVe:SCReen:CH1"), 604)
        self.assertEqual(len(data), 604)
        self.assertGreaterEqual(seconds, 0.026 + 10 * 0.00025)
        sim.feed(b":RUNNing STOP")
        data, seconds = self.collect(transport, build_query(":MEMory"), 4004)
        self.assertEqual(len(data), 4004)
        self.assertGreaterEqual(seconds, 0.026 + 63 * 0.00025)       # the 42 ms that were measured
        self.assertLess(seconds, 0.3)

    def test_screenshot_time(self):
        sim = SimScope(realistic=True, speed=50)                     # 5.5 s in 110 ms
        data, seconds = self.collect(SimTransport(sim), build_query(":SNAP"), 153604)
        self.assertEqual(len(data), 153604)
        self.assertGreaterEqual(seconds, 5.5 / 50)
        self.assertLess(seconds, 2.0)

    def test_the_scope_comes_back_after_a_reboot_and_safe_mode_is_over(self):
        sim = SimScope(realistic=True, firmware="safe", speed=100)   # 3 s in 30 ms
        sim.feed(b":DECode REBOOT")
        self.assertTrue(sim.gone)
        time.sleep(0.06)
        self.assertFalse(sim.gone)
        report = parsers.parse_decode_report(ask(sim, b":DECode?"))
        self.assertFalse(report.safe_mode)
        self.assertLess(report.up_ms, 3000)                          # the uptime started again

    def test_the_scope_comes_back_after_an_update_with_the_new_build(self):
        sim = SimScope(realistic=True, build=100, speed=200)         # 7 s + 10 s in 85 ms
        sim.next_build = 101
        sim.feed(b":DECode UPDATE 10")
        time.sleep(0.04)
        self.assertTrue(sim.gone)                                    # the drive is on the bus, not the scope
        time.sleep(0.10)
        self.assertFalse(sim.gone)
        self.assertEqual(parsers.parse_decode_report(ask(sim, b":DECode?")).build, 101)

    def test_without_real_timing_a_restart_never_ends(self):
        sim = SimScope()
        sim.feed(b":DECode REBOOT")
        time.sleep(0.02)
        self.assertTrue(sim.gone)


class Patch(unittest.TestCase):
    def test_report_has_the_build_id(self):
        sim = SimScope(firmware="patched", build=28771234)
        r = parsers.parse_decode_report(ask(sim, b":DECode?"))
        self.assertEqual((r.safe_mode, r.build, r.proto, r.hunting, r.source), (False, 28771234, "DMX", False, "CH1"))
        self.assertIsNotNone(r.up_ms)
        for cmd, check in ((b":DECode PROTO UART", lambda r: r.proto == "UART"),
                           (b":DECode CH2", lambda r: r.source == "CH2"),
                           (b":DECode DIFF", lambda r: r.source == "CH1-CH2"),
                           (b":DECode HUNT", lambda r: r.hunting and r.status == "hunting"),
                           (b":DECode STOP", lambda r: not r.hunting)):
            sim.feed(cmd)
            self.assertTrue(check(parsers.parse_decode_report(ask(sim, b":DECode?"))), cmd)
        self.assertEqual(sim.crashes, [])

    def test_run_decodes_a_stopped_capture(self):
        sim = SimScope()
        sim.feed(b":DECode RUN")                                 # running: nothing to decode
        self.assertEqual(parsers.parse_decode_report(ask(sim, b":DECode?")).status, "none")
        sim.feed(b":RUNNing STOP")
        sim.feed(b":DECode RUN")
        r = parsers.parse_decode_report(ask(sim, b":DECode?"))
        self.assertEqual(r.status, "ok")
        self.assertEqual(len(r.lines), r.packets)
        self.assertGreater(r.packets, 0)

    def test_a_build_from_before_build_ids(self):
        r = parsers.parse_decode_report(ask(SimScope(firmware="patched", build=None), b":DECode?"))
        self.assertIsNone(r.build)
        self.assertEqual(r.proto, "DMX")

    def test_memory_only_when_stopped(self):
        sim = SimScope()
        self.assertEqual(ask(sim, b":MEMory?"), struct.pack("<I", 0))
        sim.feed(b":RUNNing STOP")
        self.assertEqual(len(frame(ask(sim, b":MEMory?"))), 4000)
        sim.feed(b":MEMory CH2")
        self.assertEqual(len(frame(ask(sim, b":MEMory?"))), 4000)
        sim.feed(b":RUNNing RUN")
        sim.feed(b":ACQuire:DEPMem 8K")
        sim.feed(b":RUNNing STOP")
        self.assertEqual(len(frame(ask(sim, b":MEMory?"))), 8000)
        sim.feed(b":DECode HUNT")                                # a hunt owns the acquisition
        self.assertEqual(ask(sim, b":MEMory?"), struct.pack("<I", 0))

    def test_snapshot(self):
        self.assertEqual(len(frame(ask(SimScope(), b":SNAP?"))), 153600)

    def test_safe_mode(self):
        sim = SimScope(firmware="safe", build=28771234)
        r = parsers.parse_decode_report(ask(sim, b":DECode?"))
        self.assertEqual((r.safe_mode, r.build), (True, 28771234))
        sim.feed(b":DECode HUNT")                                # ignored in safe mode
        self.assertTrue(parsers.parse_decode_report(ask(sim, b":DECode?")).safe_mode)
        self.assertEqual(ask(sim, b":MEMory?"), struct.pack("<I", 0))
        self.assertEqual(len(frame(ask(sim, b":SNAP?"))), 153600)
        self.assertEqual(ask(sim, b":CH1:SCALe?"), b"1e+00\n")   # the stock commands work as ever
        sim.feed(b":DECode REBOOT")
        self.assertEqual(sim.reboots, 1)
        self.assertTrue(sim.gone)

    def test_stock_firmware_does_not_know_the_patch_nodes(self):
        sim = SimScope(firmware="stock")
        for data in (b":DECode?", b":DECode RUN", b":MEMory?", b":SNAP?", b":MEMory CH1"):
            self.assertEqual(ask(sim, data), b"", data)
        self.assertEqual(sim.crashes, [])
        self.assertEqual(ask(sim, b":MODel?"), b"HDS2202S_LS\n")

    def test_report_ends_with_the_end_line_also_in_safe_mode(self):
        for firmware in ("patched", "safe"):
            sim = SimScope(firmware=firmware, build=28771234)
            raw = ask(sim, b":DECode?")
            self.assertTrue(raw.endswith(b"\n# end\n"), raw)
            self.assertEqual(raw.count(b"# end"), 1)
            r = parsers.parse_decode_report(raw)
            self.assertEqual((r.ended, r.build, r.safe_mode), (True, 28771234, firmware == "safe"))
        self.assertEqual(ask(SimScope(firmware="safe", build=7), b":DECode?"),
                         b"# safe mode: patch off until power-off build=7\n# end\n")
        sim = SimScope()
        sim.feed(b":RUNNing STOP")
        sim.feed(b":DECode RUN")
        r = parsers.parse_decode_report(ask(sim, b":DECode?"))
        self.assertEqual((r.ended, r.status, len(r.lines)), (True, "ok", r.packets))

    def test_report_of_a_build_from_before_the_end_line(self):
        for firmware in ("patched", "safe"):
            raw = ask(SimScope(firmware=firmware, report_end=False), b":DECode?")
            self.assertNotIn(b"# end", raw)
            self.assertNotIn(b"theme=", raw)
            r = parsers.parse_decode_report(raw)
            self.assertEqual((r.ended, r.theme, r.build), (False, None, 28771234))

    def test_no_colour_test_on_the_builds_without_it(self):
        sim = SimScope(build=TEST_GONE_BUILD)                    # (:DECode TEST was taken out of the firmware: nothing)
        sim.feed(b":DECode TEST")
        self.assertEqual(parsers.parse_decode_report(ask(sim, b":DECode?")).fields["warn"], "0")
        old = SimScope(build=TEST_GONE_BUILD - 1)
        old.feed(b":DECode TEST")
        self.assertEqual(parsers.parse_decode_report(ask(old, b":DECode?")).fields["warn"], "128")

    def test_theme(self):
        sim = SimScope()
        report = lambda: parsers.parse_decode_report(ask(sim, b":DECode?"))          # noqa: E731
        self.assertEqual(report().theme, 0)
        self.assertRegex(ask(sim, b":DECode?").decode().splitlines()[0], r" warn=0 theme=0 build=\d+$")
        for n in (3, 1, 4, 0, 2):
            sim.feed(b":DECode THEme %d" % n)
            self.assertEqual((report().theme, report().fields["warn"]), (n, "0"), n)   # and no colour test toggled
        for ignored in (b"THEme 5", b"THEme 9", b"THEme 12", b"THEme 01", b"THEme x", b"THEme", b"THEme 1 1", b"THEme -1"):
            sim.feed(b":DECode " + ignored)
            self.assertEqual((report().theme, report().fields["warn"]), (2, "0"), ignored)
        sim.feed(b":DECode THE 4")                               # three letters are enough for the firmware
        self.assertEqual(report().theme, 4)
        sim.feed(b":DECode TEST")                                # every other T word is still TEST
        self.assertEqual((report().theme, report().fields["warn"]), (4, "128"))
        sim.feed(b":DECode TH 1")
        self.assertEqual((report().theme, report().fields["warn"]), (4, "0"))
        self.assertEqual(sim.crashes, [])

    def test_status_words_of_a_decode(self):
        """What :DECode RUN finds in the capture; `no-packet` is new: no two levels, but the line is alive."""
        for found in ("ok", "no-levels", "no-baud", "no-packet"):
            sim = SimScope()
            sim.decode_status = found
            sim.feed(b":RUNNing STOP")
            sim.feed(b":DECode RUN")
            r = parsers.parse_decode_report(ask(sim, b":DECode?"))
            self.assertEqual(r.status, found)
            self.assertEqual((r.packets > 0, len(r.lines) > 0), (found == "ok", found == "ok"))
            sim.feed(b":DECode STOP")                            # no hunt running: takes the result off the screen
            self.assertEqual(parsers.parse_decode_report(ask(sim, b":DECode?")).status, "none")

    def test_stop_ends_a_hunt(self):
        sim = SimScope()
        sim.hunt_seconds = 0.0
        sim.feed(b":DECode HUNT")
        r = parsers.parse_decode_report(ask(sim, b":DECode?"))    # the hunt found its packet
        self.assertEqual((r.hunting, r.status), (False, "ok"))
        sim.hunt_seconds = 60.0
        sim.feed(b":DECode HUNT")
        self.assertTrue(parsers.parse_decode_report(ask(sim, b":DECode?")).hunting)
        sim.feed(b":DECode STOP")
        r = parsers.parse_decode_report(ask(sim, b":DECode?"))
        self.assertEqual((r.hunting, r.status), (False, "none"))

    def test_remote_keys(self):
        """:DECode KEY <n>: one press of key n, no reply left behind; exactly the numbers remote_key() takes."""
        sim = SimScope()
        self.assertEqual(ask(sim, b":DECode KEY 18"), b"")       # Run/Stop, and nothing in the IN pipe
        self.assertEqual(ask(sim, b":RUNNing?"), b"STOP\n")
        sim.feed(b":DECode KEY 18")
        self.assertEqual(ask(sim, b":RUNNing?"), b"RUN\n")
        for n in (1, 2, 3, 4, 5, 6, 7, 8, 10, 11, 12, 13, 14, 15, 17):
            sim.feed(b":DECode KEY %d" % n)
        sim.feed(b":DECode key 16")                              # Auto; the firmware folds the case of the word
        self.assertEqual(sim.keys, [18, 18, 1, 2, 3, 4, 5, 6, 7, 8, 10, 11, 12, 13, 14, 15, 17, 16])
        self.assertEqual((sim.crashes, sim.take()), ([], b""))

    def test_the_firmware_refuses_the_system_key_and_what_is_no_key(self):
        """remote_key(): `if (*w || n < 1 || n > 18 || n == 9) return;` - 9 is System (factory reset in its menu)."""
        sim = SimScope()
        for refused in (b"KEY 9", b"KEY 09", b"KEY 009", b"KEY 0", b"KEY 19", b"KEY 99", b"KEY 180", b"KEY 1x", b"KEY",
                        b"KEY x", b"KEY 1 2", b"KEY -1", b"KE 1", b"K 1"):
            sim.feed(b":DECode " + refused)
        self.assertEqual(sim.keys, [])
        self.assertEqual(ask(sim, b":RUNNing?"), b"RUN\n")
        sim.feed(b":DECode KEY 018")                             # three digits are read: 18
        self.assertEqual(sim.keys, [18])

    def test_palette_entries(self):
        sim = SimScope()
        sim.feed(b":DECode CH2")
        sim.feed(b":DECode COLour 5 F800")
        sim.feed(b":DECode COLour 16 07e0")                      # the firmware takes either case of the digits
        sim.feed(b":DECode COL 3 0001")
        self.assertEqual(sim.palette, {5: 0xF800, 16: 0x07E0, 3: 0x0001})
        for ignored in (b"COLour 2 F800", b"COLour 17 F800", b"COLour 5 F80", b"COLour 5 F8000", b"COLour 5 G800",
                        b"COLour 5", b"COLour", b"COLour 5F800", b"COLour x F800", b"COLour 5 F800 1"):
            sim.feed(b":DECode " + ignored)
        self.assertEqual(sim.palette, {5: 0xF800, 16: 0x07E0, 3: 0x0001})
        r = parsers.parse_decode_report(ask(sim, b":DECode?"))
        self.assertEqual(r.source, "CH2")                        # COL... is no longer read as CH1 / CH2
        sim.feed(b":DECode CH1")
        self.assertEqual(parsers.parse_decode_report(ask(sim, b":DECode?")).source, "CH1")
        self.assertEqual(sim.crashes, [])

    def test_generator_signals(self):
        sim = SimScope()
        for word, signal in ((b"DMX", "DMX"), (b"RDM", "RDM"), (b"INV", "INV"), (b"OFF", "OFF"), (b"inv", "INV")):
            sim.feed(b":DECode GEN " + word)
            self.assertEqual(sim.dec["gen"], signal)
        self.assertEqual(sim.gen_changes, 5)

    def test_memory_both_sends_ch1_ch2_pairs(self):
        sim = SimScope()
        sim.feed(b":DECode CH2")
        sim.feed(b":RUNNing STOP")
        ch2 = frame(ask(sim, b":MEMory?"))
        sim.feed(b":MEMory CH1")
        ch1 = frame(ask(sim, b":MEMory?"))
        self.assertEqual((len(ch1), len(ch2)), (4000, 4000))
        self.assertNotEqual(ch1, ch2)
        sim.feed(b":DECode CH2")
        sim.feed(b":MEMory BOTH")
        both = frame(ask(sim, b":MEMory?"))
        self.assertEqual(len(both), 8000)
        self.assertEqual((both[0::2], both[1::2]), (ch1, ch2))
        self.assertEqual(frame(ask(sim, b":MEMory?")), both)     # until :MEMory CH1 | CH2 | DIFF
        self.assertEqual(parsers.parse_decode_report(ask(sim, b":DECode?")).source, "CH2")     # the source is left alone
        sim.feed(b":DECode CH1")                                 # ... and :DECode CH1 does not end BOTH
        self.assertEqual(len(frame(ask(sim, b":MEMory?"))), 8000)
        sim.feed(b":MEMory CH2")
        self.assertEqual(frame(ask(sim, b":MEMory?")), ch2)
        self.assertEqual(parsers.parse_decode_report(ask(sim, b":DECode?")).source, "CH2")
        sim.feed(b":MEMory BOTH")
        sim.feed(b":MEMory DIFF")
        self.assertEqual(len(frame(ask(sim, b":MEMory?"))), 4000)

    def test_memory_both_lengths(self):
        sim = SimScope()
        sim.feed(b":MEMory BOTH")
        self.assertEqual(ask(sim, b":MEMory?"), struct.pack("<I", 0))            # running: no samples
        sim.feed(b":ACQuire:DEPMem 8K")
        sim.feed(b":RUNNing STOP")
        reply = ask(sim, b":MEMory?")
        self.assertEqual(reply[:4], struct.pack("<I", 16000))
        self.assertEqual(len(frame(reply)), 16000)
        ch1, ch2 = parsers.parse_memory_both(frame(reply), parsers.parse_head(frame(ask(sim, b":DATa:WAVe:SCReen:HEAD?"))))
        self.assertEqual((len(ch1.v), len(ch2.v)), (8000, 8000))
        self.assertAlmostEqual(float(ch1.v.max()), 1.0, delta=0.15)              # the 2 Vpp test sine on CH1
        self.assertAlmostEqual(float(ch2.v.max()), 3.0, delta=0.2)               # the 3 Vpp square at 1.5 V on CH2
        safe = SimScope(firmware="safe")
        safe.feed(b":MEMory BOTH")
        safe.feed(b":RUNNing STOP")
        self.assertEqual(ask(safe, b":MEMory?"), struct.pack("<I", 0))

    def test_update_and_reboot_take_the_scope_off_the_bus(self):
        sim = SimScope()
        sim.feed(b":DECode UPDATE 30")
        self.assertEqual((sim.updates_armed, sim.update_delay, sim.gone), (1, 30, True))
        sim = SimScope()
        sim.feed(b":DECode UPDATE")
        self.assertEqual(sim.update_delay, 45)
        sim = SimScope()
        sim.feed(b":DECode RUN")
        self.assertEqual((sim.updates_armed, sim.reboots, sim.gone), (0, 0, False))


class Misbehaviour(unittest.TestCase):
    def test_silent(self):
        sim = SimScope()
        sim.go_silent()
        self.assertEqual(ask(sim, b"*IDN?"), b"")
        self.assertEqual(sim.received, [b"*IDN?"])
        self.assertEqual(sim.crashes, [])

    def test_drop_one_reply(self):
        sim = SimScope()
        sim.drop_replies(1)
        self.assertEqual(ask(sim, b":MODel?"), b"")
        self.assertEqual(ask(sim, b":MODel?"), b"HDS2202S_LS\n")

    def test_short_frame(self):
        sim = SimScope()
        sim.short_frames(1)
        reply = ask(sim, b":DATa:WAVe:SCReen:CH1?")
        self.assertEqual(struct.unpack_from("<I", reply)[0], 600)
        self.assertLess(len(reply), 604)
        self.assertEqual(len(ask(sim, b":DATa:WAVe:SCReen:CH1?")), 604)

    def test_wrong_length(self):
        sim = SimScope()
        sim.wrong_length(123)
        reply = ask(sim, b":DATa:WAVe:SCReen:CH1?")
        self.assertEqual((struct.unpack_from("<I", reply)[0], len(reply)), (123, 127))

    def test_stray_reply(self):
        sim = SimScope()
        sim.stray(b"18\n")
        self.assertEqual(ask(sim, b":MODel?"), b"18\nHDS2202S_LS\n")


class TableSweep(unittest.TestCase):
    """Every command the table can build, on every firmware: never a crash, never a syntax or
    unknown-node status on the firmware that serves it, and a reply of the announced kind."""

    def commands(self):
        for path, e in TABLE.items():
            if e.can_query:
                yield build_query(path)
            if e.can_set:
                for a in table.sample_arguments(e):
                    yield build_set(path, a)

    def test_patched(self):
        n = 0
        for c in self.commands():
            sim = SimScope(firmware="patched")
            if c.entry.path == ":MEMory" and c.kind == "query":
                sim.feed(b":RUNNing STOP")
            reply = ask(sim, c.data)
            self.assertEqual(sim.crashes, [], c.data)
            self.assertEqual(sim.rejected, [], c.data)
            if c.kind == "set":
                if not c.entry.stray_reply:
                    self.assertEqual(reply, b"", c.data)
            elif c.entry.reply is Reply.LINE:
                self.assertTrue(reply.endswith(b"\n") and reply.count(b"\n") == 1 and len(reply) > 1, (c.data, reply))
            elif c.entry.reply is Reply.FRAMED:
                size = len(frame(reply))
                self.assertTrue(size in c.entry.lengths if c.entry.lengths else 0 < size <= c.entry.max_len, c.data)
            elif c.entry.reply is Reply.TEXT:
                self.assertTrue(reply.startswith(b"# proto="), c.data)
            n += 1
        self.assertGreater(n, 300)

    def test_safe_and_stock_never_crash(self):
        for firmware in ("safe", "stock"):
            for c in self.commands():
                sim = SimScope(firmware=firmware)
                sim.feed(c.data)
                self.assertEqual(sim.crashes, [], (firmware, c.data))

    def test_setters_take_effect(self):
        """A keyword setter followed by its query reads back the keyword (where the reply is the keyword)."""
        plain = (":CH1:COUPling", ":CH2:PROBe", ":ACQuire:MODe", ":TRIGger:SWEep", ":TRIGger:EDGe", ":FUNCtion",
                 ":HORizontal:XY", ":DMM:CONFigure", ":DMM:HOLD", ":FUNCtion:BUZZer", ":HORizontal:REFResh")
        for path in plain:
            for word in TABLE[path].arg.choices:
                sim = SimScope()
                if path.startswith(":DMM"):
                    sim.feed(b":MODe DMM")
                sim.feed(build_set(path, word).data)
                self.assertEqual(ask(sim, build_query(path).data), word.encode() + b"\n", (path, word))


if __name__ == "__main__":
    unittest.main()
