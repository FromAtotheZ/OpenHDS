"""Parsers: header JSON, screen frames to volts and seconds, measurements, the :DECode? report."""
from not_published import not_published
import json
import os
import unittest

import numpy as np

import helpers
from scopelink import parsers
from scopelink.parsers import ParseError

# scpi.md section 5, the reconstructed example, without line breaks as the scope sends it
HEAD = (
    '{"TIMEBASE":{"SCALE":"20us","HOFFSET":250},'
    '"SAMPLE":{"FULLSCREEN":600,"SLOWMOVE":-1,"DATALEN":600,"SAMPLERATE":"1GSa/s","TYPE":"SAMPle","DEPMEM":"4K"},'
    '"CHANNEL":[{"NAME":"CH1","DISPLAY":"ON","COUPLING":"DC","PROBE":"10X","SCALE":"100mV","OFFSET":50,'
    '"FREQUENCE":1000.00000},'
    '{"NAME":"CH2","DISPLAY":"OFF","COUPLING":"AC","PROBE":"1X","SCALE":"1.00 V","OFFSET":-50,"FREQUENCE":0.00000}],'
    '"DATATYPE":"SCREEN","RUNSTATUS":"AUTo","IDN":"owon_v1.2","MODEL":"HDS2202S_LS",'
    '"Trig":{"Mode":"SINGle","Type":"Edge","Items":{"Channel":"CH1","Level":"1.20 V","Edge":"RISe",'
    '"Coupling":"DC","Sweep":"AUTo"}}}'
).encode("ascii")


class Quantity(unittest.TestCase):
    def test_texts_the_scope_prints(self):
        for text, value in (("20us", 20e-6), ("1.0ms", 1e-3), ("500ns", 500e-9), ("1000s", 1000.0), ("5.0s", 5.0),
                            ("100mV", 0.1), ("20.0mV", 0.02), ("1.00 V", 1.0), ("-1.20 V", -1.2), ("800mV", 0.8),
                            ("10.0 V", 10.0), ("1.00kV", 1000.0), ("1GSa/s", 1e9), ("1.25MSa/s", 1.25e6),
                            ("0.025Sa/s", 0.025), ("500kSa/s", 5e5), ("1.000kHz", 1000.0), ("2e-05", 2e-5),
                            ("1e+00", 1.0), ("2.00", 2.0), ("50%", 50.0), ("10min", 10.0), ("120s", 120.0),
                            ("1.5 A", 1.5), ("200mA", 0.2), ("47.0nF", 47e-9), ("1.000MHz", 1e6),
                            ("500.000", 500.0), ("25.000", 25.0), ("0.0", 0.0)):
            self.assertAlmostEqual(parsers.parse_quantity(text), value, delta=abs(value) * 1e-9, msg=text)

    def test_not_a_quantity(self):
        for text in ("", "  ?", "OFF", "abc", "<2Hz", "Unlimited", None, "1.2.3"):
            with self.assertRaises(ParseError, msg=repr(text)):
                parsers.parse_quantity(text)


class Head(unittest.TestCase):
    def test_fields(self):
        h = parsers.parse_head(HEAD)
        self.assertAlmostEqual(h.timebase, 20e-6)
        self.assertEqual(h.hoffset, 250)
        self.assertEqual(h.datalen, 600)
        self.assertAlmostEqual(h.sample_rate, 1e9)
        self.assertEqual(h.acq_mode, "SAMPle")
        self.assertEqual(h.depth, 4000)
        self.assertEqual(h.run_status, "AUTo")
        self.assertEqual(h.model, "HDS2202S_LS")
        ch1, ch2 = h.channels
        self.assertEqual((ch1.name, ch1.display, ch1.coupling, ch1.probe, ch1.offset), ("CH1", True, "DC", "10X", 50))
        self.assertAlmostEqual(ch1.scale, 0.1)
        self.assertAlmostEqual(ch1.frequency, 1000.0)
        self.assertEqual((ch2.name, ch2.display, ch2.coupling, ch2.probe, ch2.offset), ("CH2", False, "AC", "1X", -50))
        self.assertAlmostEqual(ch2.scale, 1.0)
        self.assertEqual((h.trigger.channel, h.trigger.edge, h.trigger.coupling, h.trigger.sweep),
                         ("CH1", "RISe", "DC", "AUTo"))
        self.assertAlmostEqual(h.trigger.level, 1.2)
        self.assertEqual(h.raw["IDN"], "owon_v1.2")

    def test_broken_headers(self):
        whole = json.loads(HEAD)
        no_channels = dict(whole, CHANNEL=[])
        no_timebase = {k: v for k, v in whole.items() if k != "TIMEBASE"}
        for bad in (b"", b"{", HEAD[:200], b"[1,2]", b'"text"', json.dumps(no_channels).encode(),
                    json.dumps(no_timebase).encode(), b"\xff\xfe", HEAD.replace(b'"20us"', b'"fast"')):
            with self.assertRaises(ParseError, msg=bad[:30]):
                parsers.parse_head(bad)


class Waveform(unittest.TestCase):
    def setUp(self):
        self.head = parsers.parse_head(HEAD)            # CH1: 100 mV/div, zero line at +50 counts, 20 us/div

    def test_plain_300_samples(self):
        raw = np.full(300, 50, dtype=np.int8)           # on the zero line
        raw[10] = 75                                    # one division up
        raw[20] = 0                                     # two divisions down
        w = parsers.parse_waveform(raw.tobytes(), self.head, 1)
        self.assertFalse(w.envelope)
        self.assertEqual(w.v.shape, (300,))
        self.assertEqual(w.t.shape, (300,))
        self.assertAlmostEqual(w.v[0], 0.0)
        self.assertAlmostEqual(w.v[10], 0.1)
        self.assertAlmostEqual(w.v[20], -0.2)
        self.assertIsNone(w.v_max)

    def test_600_bytes_are_300_max_min_pairs(self):
        raw = np.empty(600, dtype=np.int8)
        raw[0::2] = 100                                 # max: two divisions above the zero line
        raw[1::2] = 25                                  # min: one division below
        w = parsers.parse_waveform(raw.tobytes(), self.head, 1)
        self.assertTrue(w.envelope)
        self.assertEqual(w.t.shape, (300,))
        self.assertTrue(np.allclose(w.v_max, 0.2))
        self.assertTrue(np.allclose(w.v_min, -0.1))
        self.assertTrue(np.allclose(w.v, 0.05))         # the middle of each pair
        self.assertEqual(w.raw.dtype, np.int8)
        self.assertEqual(w.raw.shape, (600,))

    def test_time_axis(self):
        """12 divisions over 300 columns; HOFFSET (25 counts per division) moves the window later."""
        w = parsers.parse_waveform(bytes(300), self.head, 1)
        dt = 12 * 20e-6 / 300
        self.assertAlmostEqual(w.t[1] - w.t[0], dt)
        self.assertAlmostEqual(w.t[150], 250 / 25 * 20e-6)          # screen centre = trigger + 10 divisions
        self.assertAlmostEqual(w.t[299] - w.t[0], 299 * dt)

    def test_negative_counts_and_second_channel(self):
        raw = np.full(300, -75, dtype=np.int8)          # CH2: 1 V/div, zero at -50 -> one division down
        w = parsers.parse_waveform(raw.tobytes(), self.head, 2)
        self.assertTrue(np.allclose(w.v, -1.0))

    def test_wrong_sizes_and_channels(self):
        for n in (0, 1, 299, 301, 599, 601, 4000):
            with self.assertRaises(ParseError, msg=n):
                parsers.parse_waveform(bytes(n), self.head, 1)
        for ch in (0, 3, "CH1", None):
            with self.assertRaises(ParseError, msg=ch):
                parsers.parse_waveform(bytes(300), self.head, ch)

    def test_memory_samples(self):
        """:MEMory? gives the whole record of one channel at the sample rate."""
        raw = np.full(4000, 50, dtype=np.int8)
        raw[1] = 75
        m = parsers.parse_memory(raw.tobytes(), self.head, 1)
        self.assertEqual(m.v.shape, (4000,))
        self.assertAlmostEqual(m.v[1], 0.1)
        self.assertAlmostEqual(m.t[1] - m.t[0], 1e-9)               # 1 GSa/s
        self.assertEqual(parsers.parse_memory(b"", self.head, 1).v.shape, (0,))


class Measurement(unittest.TestCase):
    def test_values(self):
        m = parsers.parse_measurement("1.0000e+03")
        self.assertEqual((m.value, m.limit), (1000.0, None))
        m = parsers.parse_measurement("<1.0000e-03\n")
        self.assertEqual((m.value, m.limit), (0.001, "<"))
        m = parsers.parse_measurement(">1.2340e+00")
        self.assertEqual((m.value, m.limit), (1.234, ">"))
        m = parsers.parse_measurement("0.0000e+00")              # OFF, no signal and a real zero all look like this
        self.assertEqual((m.value, m.limit), (0.0, None))
        self.assertEqual(parsers.parse_measurement("-2.5000e-01").value, -0.25)

    def test_not_a_measurement(self):
        for text in ("", "OFF", "error", "1.0V", "<", None, "1e3 2e3"):
            with self.assertRaises(ParseError, msg=repr(text)):
                parsers.parse_measurement(text)


REPORT = ("# proto=DMX status=ok spb=4.00 events=30 packets=2 hunt=off tries=7 logged=0 rate=1000000 "
          "up=123456 src=CH1 pol=norm warn=0 build=28771234\n"
          "RDM GET 7FF2:00000045>7FF1:00000101 tn=C6 port/resp=1 sub=0 pid=AFFF(manufacturer) pd=12020824 cs=OK\n"
          "DMX 513 slots build=1 up=2\n")
OLD_REPORT = "# proto=UART status=none spb=0 events=0 packets=0 hunt=on tries=3 logged=0 rate=250000\n"
SAFE = "# safe mode: patch off until power-off build=28771234\n"


class DecodeReport(unittest.TestCase):
    def test_current_form(self):
        r = parsers.parse_decode_report(REPORT)
        self.assertFalse(r.safe_mode)
        self.assertEqual(r.build, 28771234)
        self.assertEqual(r.up_ms, 123456)
        self.assertEqual((r.proto, r.status, r.packets, r.hunting, r.source), ("DMX", "ok", 2, False, "CH1"))
        self.assertEqual(r.fields["pol"], "norm")
        self.assertEqual(r.fields["rate"], "1000000")
        self.assertEqual(len(r.lines), 2)
        self.assertTrue(r.lines[0].startswith("RDM GET"))

    def test_only_the_first_line_carries_fields(self):
        r = parsers.parse_decode_report(OLD_REPORT + "text up=2 build=1\n")
        self.assertIsNone(r.build)
        self.assertIsNone(r.up_ms)
        self.assertTrue(r.hunting)
        self.assertEqual(r.proto, "UART")

    def test_build_must_be_all_digits(self):
        self.assertIsNone(parsers.parse_decode_report("# proto=DMX status=none up=5 build=12ab\n").build)
        self.assertIsNone(parsers.parse_decode_report("# proto=DMX status=none rebuild=9\n").build)

    def test_safe_mode(self):
        r = parsers.parse_decode_report(SAFE)
        self.assertTrue(r.safe_mode)
        self.assertEqual(r.build, 28771234)
        self.assertIsNone(r.proto)
        self.assertEqual(r.lines, ())
        self.assertIsNone(parsers.parse_decode_report("# safe mode: patch off until power-off\n").build)

    def test_bytes_and_crlf(self):
        r = parsers.parse_decode_report(REPORT.replace("\n", "\r\n").encode("ascii"))
        self.assertEqual(r.build, 28771234)
        self.assertEqual(len(r.lines), 2)

    def test_not_a_report(self):
        for text in ("", "OWON,HDS2202S,1,V2", "proto=DMX", "#proto=DMX", "ON\n", None, "# end\n"):
            with self.assertRaises(ParseError, msg=repr(text)):
                parsers.parse_decode_report(text)


# The first line as fw/decode_ui.c builds it now (decode_report): theme= before build=, and `# end` as
# the last line. Not yet seen from the scope: the build that sends theme= is the one about to be installed.
NEW_REPORT = ("# proto=DMX status=ok spb=4.00 events=30 packets=2 hunt=off tries=7 logged=0 rate=1000000 "
              "up=123456 src=CH1 pol=norm warn=0 theme=3 build=28860000\n"
              "RDM GET 7FF2:00000045>7FF1:00000101 tn=C6 port/resp=1 sub=0 pid=AFFF(manufacturer) pd=12020824 cs=OK\n"
              "DMX 513 slots build=1 up=2\n"
              "# end\n")


class DecodeReportEnd(unittest.TestCase):
    """Builds from 28859066 on end the report with the line `# end`; the next one adds theme=."""

    def test_the_end_line_is_no_packet_line(self):
        r = parsers.parse_decode_report(NEW_REPORT)
        self.assertTrue(r.ended)
        self.assertEqual(len(r.lines), 2)
        self.assertEqual(r.lines[1], "DMX 513 slots build=1 up=2")
        self.assertEqual((r.build, r.packets, r.status), (28860000, 2, "ok"))
        self.assertEqual(r.text, NEW_REPORT)

    def test_reports_without_it_are_read_as_before(self):
        for text in (REPORT, OLD_REPORT, SAFE):
            self.assertFalse(parsers.parse_decode_report(text).ended, text)
        self.assertEqual(len(parsers.parse_decode_report(REPORT).lines), 2)

    def test_theme(self):
        r = parsers.parse_decode_report(NEW_REPORT)
        self.assertEqual(r.theme, 3)
        self.assertEqual(list(r.fields)[-3:], ["warn", "theme", "build"])
        for older in (REPORT, OLD_REPORT, SAFE, REPORT + "# end\n"):
            self.assertIsNone(parsers.parse_decode_report(older).theme, older)
        self.assertIsNone(parsers.parse_decode_report("# proto=DMX status=none theme=x build=5\n").theme)

    def test_status_words(self):
        """fw/decode_ui.c: none ok hunting no-levels no-baud no-packet."""
        for word in ("none", "ok", "hunting", "no-levels", "no-baud", "no-packet"):
            r = parsers.parse_decode_report(NEW_REPORT.replace("status=ok", "status=" + word))
            self.assertEqual(r.status, word)
            self.assertEqual(r.fields["spb"], "4.00")

    def test_safe_mode_with_the_end_line(self):
        r = parsers.parse_decode_report(SAFE + "# end\n")
        self.assertEqual((r.safe_mode, r.build, r.lines, r.ended), (True, 28771234, (), True))

    def test_nothing_after_the_end_line_belongs_to_the_report(self):
        r = parsers.parse_decode_report(NEW_REPORT + "18\nstray\n")
        self.assertTrue(r.ended)
        self.assertEqual(len(r.lines), 2)

    def test_only_the_whole_line_ends_it(self):
        text = NEW_REPORT.replace("DMX 513 slots build=1 up=2", "# endless text").replace("# end\n", "")
        r = parsers.parse_decode_report(text)
        self.assertFalse(r.ended)
        self.assertEqual(r.lines[1], "# endless text")
        self.assertTrue(parsers.parse_decode_report(NEW_REPORT.replace("# end\n", "# end")).ended)      # no last newline
        self.assertTrue(parsers.parse_decode_report(NEW_REPORT.replace("\n", "\r\n").encode()).ended)

    def test_real_reports_of_the_first_build_with_the_end_line(self):
        """The scope's own decode saved beside the live-bus captures (build 28859066): `# end`, no theme= yet."""
        folder = os.path.join(helpers.PROJECT, "experiments", "low_rate", "device")
        names = [os.path.join(folder, f"bus_rdm_1M_{k}.txt") for k in range(1, 9)]
        if not all(os.path.isfile(name) for name in names):
            self.skipTest("experiments/low_rate/device/bus_rdm_1M_*.txt not found")
        packets = 0
        for name in names:
            with open(name, "rb") as f:
                r = parsers.parse_decode_report(f.read())
            self.assertEqual((r.ended, r.build, r.status, r.proto, r.theme), (True, 28859066, "ok", "DMX", None), name)
            self.assertEqual(len(r.lines), r.packets, name)
            self.assertTrue(all(line.startswith("RDM ") for line in r.lines), name)
            packets += r.packets
        self.assertEqual(packets, 10)


class MemoryBoth(unittest.TestCase):
    """:MEMory BOTH makes :MEMory? send CH1, CH2 byte pairs."""

    def setUp(self):
        self.head = parsers.parse_head(HEAD)            # CH1: 100 mV/div, zero at +50; CH2: 1 V/div, zero at -50

    def test_pairs_become_two_waveforms(self):
        raw = np.empty(8000, dtype=np.int8)
        raw[0::2] = 75                                  # CH1 one division above its zero line
        raw[1::2] = -100                                # CH2 two divisions below its own
        raw[2], raw[3] = 50, -50
        ch1, ch2 = parsers.parse_memory_both(raw.tobytes(), self.head)
        self.assertEqual((ch1.channel, ch2.channel, ch1.v.shape, ch2.v.shape), (1, 2, (4000,), (4000,)))
        self.assertAlmostEqual(ch1.v[0], 0.1)
        self.assertAlmostEqual(ch2.v[0], -2.0)
        self.assertEqual((ch1.v[1], ch2.v[1]), (0.0, 0.0))
        self.assertTrue(np.array_equal(ch1.raw, raw[0::2]) and np.array_equal(ch2.raw, raw[1::2]))
        self.assertTrue(np.array_equal(ch1.t, ch2.t))
        self.assertAlmostEqual(ch1.t[1] - ch1.t[0], 1e-9)
        self.assertEqual(ch1.raw.dtype, np.int8)

    def test_only_twice_the_depth_is_a_record_of_pairs(self):
        """8000 bytes are both channels at 4K, or one channel at 8K: the header's depth tells which. A
        build from before :MEMory BOTH ignores the word and goes on sending one channel; read as
        pairs, that would be every second sample of it under two names."""
        self.assertEqual(self.head.depth, 4000)
        for n in (0, 8000):
            ch1, ch2 = parsers.parse_memory_both(bytes(n), self.head)
            self.assertEqual((len(ch1.v), len(ch2.v)), (n // 2, n // 2))
        for n in (4000, 16000, 1, 7999, 8001, 8002):
            with self.assertRaises(ParseError, msg=n):
                parsers.parse_memory_both(bytes(n), self.head)
        deep = parsers.parse_head(HEAD.replace(b'"DEPMEM":"4K"', b'"DEPMEM":"8K"'))
        self.assertEqual(len(parsers.parse_memory_both(bytes(16000), deep)[1].v), 8000)
        with self.assertRaisesRegex(ParseError, "one channel"):
            parsers.parse_memory_both(bytes(8000), deep)


class RealReplies(unittest.TestCase):
    """Every reply saved from the real scope must be taken as it is (tests/data/real_2026-12-01)."""

    def test_header(self):
        raw = helpers.real("head_running_1ms_4k.json")
        self.assertEqual(len(raw), 589)
        h = parsers.parse_head(raw)
        self.assertAlmostEqual(h.timebase, 1e-3)
        self.assertEqual((h.hoffset, h.datalen, h.depth, h.acq_mode), (0, 600, 4000, "SAMPle"))
        self.assertAlmostEqual(h.sample_rate, 250e3)                     # "250KSa/s"
        self.assertEqual((h.run_status, h.model), ("AUTo", "HDS2202S_LS"))
        ch1, ch2 = h.channels
        self.assertEqual((ch1.name, ch1.display, ch1.coupling, ch1.probe, ch1.offset), ("CH1", True, "DC", "10X", 50))
        self.assertEqual((ch2.name, ch2.display, ch2.coupling, ch2.probe, ch2.offset), ("CH2", True, "DC", "10X", -50))
        self.assertAlmostEqual(ch1.scale, 1.0)                           # "1.00 V": tip V/div at 10X
        self.assertEqual((ch1.frequency, ch2.frequency), (0.0, 0.0))
        t = h.trigger
        self.assertEqual((t.channel, t.level_text, t.edge, t.coupling, t.sweep), ("CH1", "0.00pV", "RISe", "DC", "AUTo"))
        self.assertEqual(t.level, 0.0)                                   # a zero level prints with the pico prefix

    def test_every_sample_rate_text_of_the_firmware(self):
        self.assertEqual(len(helpers.RATE_TEXTS), 44)
        values = [parsers.parse_quantity(text) for text in helpers.RATE_TEXTS]
        self.assertEqual(values, sorted(values, reverse=True))
        self.assertEqual((values[0], values[13], values[15], values[25], values[-1]), (1e9, 1e6, 250e3, 1e3, 0.025))

    @not_published
    def test_screen_frames(self):
        head = parsers.parse_head(helpers.real("head_running_1ms_4k.json"))
        for ch, name in ((1, "ch1_running_1ms_4k.bin"), (2, "ch2_running_1ms_4k.bin")):
            raw = helpers.real(name)
            self.assertEqual(len(raw), head.datalen)
            w = parsers.parse_waveform(raw, head, ch)
            self.assertTrue(w.envelope)
            self.assertTrue((w.v_max >= w.v_min).all())                  # 300 (max, min) pairs, from the first one on
            self.assertLess(float(np.abs(w.v).max()), 0.15)              # no signal: the trace sits on its zero line
            self.assertGreater(float((w.v_max - w.v_min).max()), 0.0)
            self.assertAlmostEqual(float(w.t[-1] - w.t[0]), 299 * 12e-3 / 300)

    def test_decode_report(self):
        r = parsers.parse_decode_report(helpers.real("decode_report_idle.txt"))
        self.assertEqual((r.safe_mode, r.build, r.up_ms), (False, 28856937, 232820))
        self.assertEqual((r.proto, r.status, r.packets, r.hunting, r.source), ("DMX", "none", 0, False, "CH1"))
        self.assertEqual(list(r.fields), ["proto", "status", "spb", "events", "packets", "hunt", "tries", "logged",
                                          "rate", "up", "src", "pol", "warn", "build"])
        self.assertEqual(r.lines, ())

    def test_line_replies(self):
        q = helpers.real_queries()
        self.assertEqual(len(q), 12)
        self.assertEqual(parsers.parse_measurement(q[":MEASurement:CH1:PKPK?"]).value, 0.16)
        self.assertEqual(parsers.parse_quantity(q[":CH1:SCALe?"].strip()), 1.0)
        self.assertEqual(parsers.parse_quantity(q[":CH1:OFFSet?"].strip()), 2.0)
        self.assertEqual(parsers.parse_quantity(q[":HORizontal:SCALe?"].strip()), 1e-3)
        self.assertEqual(parsers.parse_quantity(q[":HORizontal:OFFSet?"].strip()), 0.0)
        self.assertEqual(parsers.parse_quantity(q[":ACQuire:DEPMem?"].strip()), 4000.0)
        self.assertEqual(parsers.parse_quantity(q[":CH1:PROBe?"].strip()), 10.0)

    def test_generator_replies(self):
        """The 15 generator replies of the same day. The duty cycle reads 500.000: fw prints the stored
        value / 10 with %.3lf (scpi.md 3.7), and the generator's factory default stores 5000."""
        q = helpers.real_queries("generator_queries.txt")
        self.assertEqual(len(q), 15)
        self.assertEqual(q[":FUNCtion:DTYCycle?"], "500.000")
        self.assertEqual(parsers.parse_quantity(q[":FUNCtion:DTYCycle?"]), 500.0)
        for command in (":FUNCtion:FREQuency?", ":FUNCtion:PERiod?", ":FUNCtion:AMPLitude?", ":FUNCtion:OFFSet?",
                        ":FUNCtion:HIGHt?", ":FUNCtion:LOW?", ":FUNCtion:SYMMetry?", ":FUNCtion:WIDTh?",
                        ":FUNCtion:RISing?", ":FUNCtion:FALing?"):
            self.assertEqual(parsers.parse_quantity(q[command]), float(q[command]), command)
        self.assertEqual(parsers.parse_quantity(q[":FUNCtion:RISing?"]), 1.95312e-06)

    def test_header_and_line_replies_agree(self):
        """Header OFFSET is counts (25 per division); SCALE is the same tip V/div as :CHx:SCALe?."""
        q = helpers.real_queries()
        h = parsers.parse_head(helpers.real("head_running_1ms_4k.json"))
        self.assertEqual(h.channels[0].offset / 25, float(q[":CH1:OFFSet?"]))
        self.assertEqual(h.channels[0].scale, float(q[":CH1:SCALe?"]))
        self.assertEqual(h.timebase, float(q[":HORizontal:SCALe?"]))
        self.assertEqual(h.channels[0].probe, q[":CH1:PROBe?"].strip())
        self.assertEqual(h.run_status, q[":TRIGger:STATus?"].strip())


if __name__ == "__main__":
    unittest.main()


class DecodeReportContinuationLines(unittest.TestCase):
    """From the long packet list on (fw/decode_ui.c, REP_LINE_MAX) a packet line longer than 240 characters is
    sent in pieces; a piece that starts with '+' continues the line before it: take out every line break that
    is followed by '+', and that '+'. The first line is never broken; it gained lost= and list=."""

    TEXT = ("# proto=DMX status=ok spb=4.00 events=300 lost=0 list=long packets=1 build=28904761\n"
            "DMX n=299 brk=176us mab=12us: 1 2 3 4\n"
            "+ 5 6 7 8\r\n"
            "+ 9 10\n"
            "RDM GET DEVICE_INFO cs=OK\n"
            "# end\n")

    def test_pieces_are_joined_into_one_packet_line(self):
        r = parsers.parse_decode_report(self.TEXT)
        self.assertEqual(r.lines, ("DMX n=299 brk=176us mab=12us: 1 2 3 4 5 6 7 8 9 10", "RDM GET DEVICE_INFO cs=OK"))
        self.assertTrue(r.ended)

    def test_the_new_words_of_the_first_line_are_fields(self):
        r = parsers.parse_decode_report(self.TEXT)
        self.assertEqual((r.fields["events"], r.fields["lost"], r.fields["list"], r.build), ("300", "0", "long", 28904761))

    def test_a_plus_inside_a_line_is_left_alone(self):
        r = parsers.parse_decode_report("# proto=UART status=ok build=1\nUART n=3: 2B + 2B\n# end\n")
        self.assertEqual(r.lines, ("UART n=3: 2B + 2B",))
