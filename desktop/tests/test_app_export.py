"""The exports, byte for byte on fixed inputs: a capture's waveform and its packets as CSV, and the
session report as one HTML file that needs nothing but itself - then the same through the Bench.

The files in tests/data/export are what the exports gave when they were written and looked at;
a change in any byte of an export shows up here.
"""
from not_published import not_published
import datetime
import hashlib
import os
import unittest
from html.parser import HTMLParser

import app_helpers as ah
import helpers

import scopeapp
from scopeapp import decoding, export, recorder as rec, report, simbench, simproto, synthproto as sp
from scopeapp.analysis import analyse
from scopeapp.capture import Capture
from scopeapp.sessionlog import SessionLog
from scopeapp.stats import SessionStats
from scopeapp.transactions import Book
from test_app_gui import BenchCase

DATA = os.path.join(helpers.DESKTOP, "tests", "data", "export")
T0 = datetime.datetime(2026, 12, 1, 14, 3, 5, 204000)
NEED = unittest.skipUnless(ah.have_real_captures(), "experiments/low_rate/device captures not found")
# the session of the report: the simulator's records in this order, five to a second
ORDER = ("sim ok transaction", "bus_rdm_1M_1", "sim NACK", "bus_rdm_1M_3", "sim bad reply", "sim ok transaction",
         "sim short break", "bus_rdm_1M_4", "sim late reply", "sim framing error", "sim no reply", "sim ok transaction")


def golden(name):
    with open(os.path.join(DATA, name), encoding="utf-8", newline="") as f:
        return f.read()


def tiny():
    """A capture small enough to read: 40 samples of both channels, so 8 valid ones."""
    ch1 = [-50, -50, 10, 10, -50, 10, 10, 10] + [0] * 32
    ch2 = [0, 0, -60, -60, 0, -60, -60, -60] + [0] * 32
    return Capture.from_codes(ch1, ch2, sample_rate=1_000_000, number=9, time=T0, scale=1.0, offset=-50, scale2=2.0, offset2=0)


def fixed_session():
    """A session as the Bench would have it after twelve captures with the log running: the kept
    captures, statistics, log, RDM book, a recorder that ran, and the way to analyse a capture."""
    captures, stats, log, book = [], SessionStats(), SessionLog(), Book()
    recorder = rec.Recorder(rec.RecorderSettings(every="1 s"))
    log.start(T0)
    recorder.start(T0)
    analyses = {}
    for k, name in enumerate(ORDER, start=1):
        capture = ah.sim_capture(name, number=k)
        capture.time = T0 + datetime.timedelta(seconds=0.2 * k)
        result = analyse(capture, decoding.DecoderSettings())
        capture.extra["errors"] = result.errors
        analyses[k] = result
        why = recorder.decide(capture.time, result.errors, ["NACK"] if any(r.is_nack for r in result.rows) else [])
        recorder.count(capture.time, why, result.errors, why.startswith("hit"), capture.duration)
        stats.add(capture, result.measured, 0.2)
        book.add(capture, result.transactions, result.measured)
        log.add_capture(capture, result.rows, listed=bool(why))
        if why:
            capture.extra["kept"] = why
            captures.append(capture)
    recorder.stop(T0 + datetime.timedelta(seconds=2.6), "stopped by the user")
    log.stop(T0 + datetime.timedelta(seconds=2.6))
    return captures, stats, log, book, recorder, lambda capture: analyses[capture.number]


def the_report():
    captures, stats, log, book, recorder, analysis = fixed_session()
    return report.build("2026-12-01 bench", T0 + datetime.timedelta(minutes=5), "simulated scope", T0, captures, len(ORDER),
                        stats, log, book, recorder, analysis, ["A note of the caller's."])


class Tags(HTMLParser):
    """Counts what a browser would be asked to fetch, and checks that every element is closed."""
    VOID = {"meta", "br", "hr", "img", "link", "input", "rect", "path", "polyline"}

    def __init__(self):
        super().__init__()
        self.open, self.fetches, self.seen = [], [], []

    def handle_starttag(self, tag, attrs):
        self.seen.append(tag)
        attrs = dict(attrs)
        if tag in ("script", "link", "img", "iframe", "object", "embed", "audio", "video", "source"):
            self.fetches.append(tag)
        if "src" in attrs or "href" in attrs:
            self.fetches.append(f"{tag} {attrs.get('src') or attrs.get('href')}")
        if tag not in self.VOID:
            self.open.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.seen.append(tag)

    def handle_endtag(self, tag):
        assert self.open and self.open[-1] == tag, f"</{tag}> closes {self.open[-1:]}"
        self.open.pop()


class WaveformCsv(unittest.TestCase):
    def test_a_small_capture_byte_for_byte(self):
        self.assertEqual(export.waveform_csv(tiny()),
                         "time_s,ch1_V,ch2_V\r\n"
                         "0,0,0\r\n"
                         "1e-06,0,0\r\n"
                         "2e-06,2.4,-4.8\r\n"
                         "3e-06,2.4,-4.8\r\n"
                         "4e-06,0,0\r\n"
                         "5e-06,2.4,-4.8\r\n"
                         "6e-06,2.4,-4.8\r\n"
                         "7e-06,2.4,-4.8\r\n")

    def test_one_channel(self):
        capture = Capture.from_codes([0] * 31 + [25] * 9, sample_rate=500_000, scale=0.5)
        text = export.waveform_csv(capture)                         # the 8 valid samples: codes 0, zero line at -50
        self.assertEqual(text.split("\r\n")[:3], ["time_s,ch1_V", "0,1", "2e-06,1"])
        self.assertEqual(len(text.split("\r\n")), 1 + 8 + 1)

    @NEED
    def test_a_real_capture(self):
        capture = ah.real_capture(1, number=1, time=T0)
        text = export.waveform_csv(capture)
        lines = text.split("\r\n")
        self.assertEqual((lines[0], len(lines), lines[-1]), ("time_s,ch1_V", 1 + capture.valid + 1, ""))
        self.assertEqual((lines[1], lines[1500], lines[-2]), ("0,1.4", "0.001499,2.44", "0.007967,1.92"))
        self.assertEqual(hashlib.sha256(text.encode("utf-8")).hexdigest(), WAVEFORM_SHA)
        self.assertEqual(text, export.waveform_csv(capture))        # the same bytes every time


class PacketsCsv(unittest.TestCase):
    @not_published
    def test_a_transaction_byte_for_byte(self):
        capture = ah.sim_capture("sim ok transaction", number=31)
        capture.time = T0
        self.assertEqual(export.packets_csv(capture, analyse(capture)), golden("packets.csv"))

    @not_published
    def test_the_columns_and_the_bytes_last(self):
        capture = ah.sim_capture("sim ok transaction", number=31)
        capture.time = T0
        meta, lines = metadata(export.packets_csv(capture, analyse(capture)))
        self.assertEqual(lines[0], "capture,capture_time,packet,time_ms,check,kind,route,content,measured,samples_per_bit,"
                                   "uncertain_bytes,bytes")
        self.assertEqual(lines[1], "31,2026-12-01T14:03:05.204,1,0.400,ok,RDM GET,→ 7FF1:00000101,DEVICE_INFO (0060),"
                                   "break 180 µs · MAB 20 µs,4,,CC 01 18 7F F1 00 00 01 01 7F F2 00 00 00 45 4A 01 00 00 00 20 "
                                   "00 60 00 04 D2")
        self.assertEqual((len(lines), lines[-1]), (5, ""))

    @NEED
    def test_flagged_bytes_are_named_at_reduced_rates(self):
        raw = ah.real_codes("bus_rdm_1M_1")[0::4]
        capture = Capture.from_codes(raw, sample_rate=250_000, number=2, time=T0)
        result = analyse(capture, decoding.DecoderSettings("A", "auto"))
        meta, lines = metadata(export.packets_csv(capture, result))
        request = lines[1].split(",")
        flags = result.decoded.packets[0].packet.flags
        self.assertEqual(request[4], "4 bytes uncertain")
        self.assertEqual((request[9], request[10]), ("1", " ".join(str(k) for k, f in enumerate(flags) if f.value != "ok")))
        self.assertEqual(len(request[10].split()), 4)


def metadata(text):
    """The `# key=value` lines in front of the header of a packet CSV, as a dict, and the lines after them."""
    lines = text.split("\r\n")
    meta = [line for line in lines if line.startswith("# ")]
    assert lines[:len(meta)] == meta, "the metadata lines come first"
    return dict(line[2:].split("=", 1) for line in meta), lines[len(meta):]


class PacketsCsvMetadata(unittest.TestCase):
    def test_dmx(self):
        capture = ah.sim_capture("sim ok transaction", number=31)
        capture.time = T0
        meta, rest = metadata(export.packets_csv(capture, analyse(capture)))
        self.assertEqual(rest[0], ",".join(export.PACKET_COLUMNS))          # the columns as they were
        self.assertEqual(list(meta)[0], "file")
        self.assertEqual(meta["app"], f"OpenHDS Desktop {scopeapp.__version__}")
        self.assertEqual((meta["capture"], meta["capture_time"]), ("31", "2026-12-01T14:03:05.204"))
        self.assertEqual((meta["protocol"], meta["mode"]), ("dmx", "DMX / RDM"))
        self.assertEqual((meta["signal"], meta["polarity"], meta["polarity_setting"]), ("A-B", "normal", "auto"))
        self.assertEqual((meta["sample_rate_Hz"], meta["samples_per_bit"]), ("1000000", "4"))
        self.assertEqual((meta["baud"], meta["baud_source"], meta["format"]), ("250000", "fixed", "8N2"))
        self.assertEqual(meta["band_V"], "none")
        self.assertLess(abs(float(meta["threshold_V"])), 1.5)
        self.assertEqual((meta["trigger_sample"], meta["trigger_source"], meta["trigger_edge"]), ("3936", "CH1", "rising"))
        self.assertEqual(meta["trigger_s"], "0.003936")

    def test_uart_measured_and_set(self):
        name, a, b, rate = simproto.records("uart")[0]
        capture = Capture.from_codes(a, b, sample_rate=rate, offset=simproto.A_ZERO, offset2=simproto.B_ZERO, time=T0)
        meta, rest = metadata(export.packets_csv(capture, analyse(capture, decoding.DecoderSettings(protocol="uart"))))
        self.assertEqual((meta["protocol"], meta["baud_source"], meta["format"], meta["bit_order"]),
                         ("uart", "measured", "8N1", "LSB first"))
        self.assertLess(abs(int(meta["baud"]) - 115_200), 3000)
        self.assertLess(abs(float(meta["samples_per_bit"]) - 8.68), 0.2)
        self.assertGreater(float(meta["band_V"]), 0.0)
        self.assertLess(abs(float(meta["threshold_V"])), 0.5)              # A − B of the pair: decided at 0 V
        settings = decoding.DecoderSettings(protocol="uart", baud=115_200, polarity="normal")
        meta, _ = metadata(export.packets_csv(capture, analyse(capture, settings)))
        self.assertEqual((meta["baud"], meta["baud_source"], meta["polarity_setting"]), ("115200", "set", "normal"))

    def test_two_wires_and_words(self):
        clock, mosi = sp.spi(((0xABC, 0x123),), bits=12, tail=80)
        capture = Capture.from_codes(sp.codes(clock), sp.codes(mosi), offset=0, offset2=0, time=T0)
        settings = decoding.DecoderSettings(protocol="spi", spi_bits=12)
        meta, rest = metadata(export.packets_csv(capture, analyse(capture, settings)))
        self.assertEqual((meta["clock"], meta["data"], meta["spi_mode"], meta["word_bits"]), ("CH1", "CH2", "0", "12"))
        self.assertIn("threshold_ch1_V", meta)
        self.assertIn("band_ch2_V", meta)
        self.assertNotIn("baud", meta)
        self.assertTrue(rest[1].endswith(",ABC 123"), rest[1])

    def test_modbus_format_found(self):
        name, a, b, rate = simproto.records("modbus")[0]
        capture = Capture.from_codes(a, b, sample_rate=rate, offset=simproto.A_ZERO, offset2=simproto.B_ZERO, time=T0)
        meta, _ = metadata(export.packets_csv(capture, analyse(capture, decoding.DecoderSettings(protocol="modbus"))))
        self.assertEqual((meta["format"], meta["format_setting"]), ("8E1", "auto"))


class SessionReport(unittest.TestCase):
    @not_published
    def test_byte_for_byte(self):
        self.assertEqual(export.report_html(the_report()), golden("report.html"))

    @not_published
    def test_it_is_one_file_with_nothing_to_fetch(self):
        text = export.report_html(the_report())
        self.assertNotIn("http", text)                              # no address of any kind
        self.assertNotIn("@import", text)
        self.assertNotIn("url(", text)
        page = Tags()
        page.feed(text)
        page.close()
        self.assertEqual((page.open, page.fetches), ([], []))
        self.assertEqual(page.seen[:4], ["html", "head", "meta", "meta"])
        self.assertTrue(text.startswith("<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"))
        self.assertEqual(page.seen.count("svg"), 5)                # the worst captures, as pictures
        self.assertEqual(page.seen.count("style"), 1)
        text.encode("utf-8")

    @not_published
    def test_what_it_says(self):
        r = the_report()
        self.assertEqual(dict(r.summary), {
            "Session started": "2026-12-01 14:03:05",
            "Captures": "12 taken, 9 kept (0.1 MB)",
            "Examined": "12 captures in 0:02 · 4.0 % of bus time.",
            "Window": "8 ms · 4 samples per bit (9 captures)",
            "Packets measured": "27",
            "Kept captures with an error": "5 of 9",
            "Session log": "27 packets, 5 errors, 1 NACK in 0:02",
            "Long-run recorder": "ended after 0:02 · 9 kept of 12 seen · 5 with an error · 3.7 % of bus time"})
        self.assertEqual([(x.sender, x.measure, x.lowest, x.highest, x.ok, x.result) for x in r.limits], [
            ("Controller 7FF2:00000045", "Break", "84 µs", "183 µs", False, "1 too short"),
            ("Controller 7FF2:00000045", "Mark after break", "20 µs", "21 µs", True, "in limits"),
            ("Controller 7FF2:00000045", "Bit rate", "249 960", "251 030", True, "in limits"),
            ("Fixture 7FF1:00000101", "Response delay", "396 µs", "2.31 ms", False, "1 too late"),
            ("Fixture 7FF1:00000101", "Break", "204 µs", "204 µs", True, "in limits"),
            ("Fixture 7FF1:00000101", "Mark after break", "16 µs", "16 µs", True, "in limits"),
            ("Fixture 7FF1:00000102", "Response delay", "852 µs", "852 µs", True, "in limits"),
            ("Fixture 7FF1:00000102", "Break", "182 µs", "182 µs", True, "in limits"),
            ("Fixture 7FF1:00000102", "Mark after break", "21 µs", "21 µs", True, "in limits")])
        self.assertEqual([(d.uid, d.manufacturer, d.good, d.bad, d.missed, d.nacks, d.delay, d.ok, d.result) for d in r.devices], [
            ("7FF1:00000101", "7FF1", 4, 2, 1, 1, "412 µs / 412 µs / 2.31 ms", False, "1 too late"),
            ("7FF1:00000102", "7FF1", 3, 0, 0, 0, "852 µs / 852 µs / 852 µs", True, "in limits")])
        self.assertEqual([(w.number, w.what) for w in r.worst], [
            (5, "checksum bad (A−B +1.44 V there)"), (7, "break 84 µs (limit 92 µs or more)"),
            (9, "reply late (2.31 ms, max 2.0 ms)"), (10, "framing error"), (11, "no reply (window seen: 2.4 ms)")])
        self.assertEqual(len(r.failed), 3)                          # two timing rows and the device with bad replies
        text = export.report_html(r)
        self.assertIn('<p class="verdict fail">✗ 3 checks outside the limits in what was captured.', text)
        self.assertIn("<td class=\"bad\">✗ FAIL · 1 too late</td>", text)
        self.assertIn("<td class=\"ok\">✓ pass · in limits</td>", text)
        self.assertIn("A note of the caller&#x27;s.", text)
        self.assertIn("published summaries of E1.11 and E1.20", text)
        self.assertIn("Counts are of what was captured, not of all traffic. A fault that happens once is caught about 1 "
                      "time in 25.", text)

    def test_a_session_with_nothing_wrong_passes_and_one_with_nothing_at_all_says_so(self):
        capture = ah.sim_capture("sim ok transaction", number=1)
        capture.time = T0
        result = analyse(capture)
        capture.extra["errors"] = 0
        stats, book = SessionStats(), Book()
        stats.add(capture, result.measured, 0.2)
        book.add(capture, result.transactions, result.measured)
        good = report.build("clean", T0, "simulated scope", T0, [capture], 1, stats, SessionLog(), book, None, lambda c: result)
        text = export.report_html(good)
        self.assertIn('<p class="verdict pass">✓ Nothing outside the limits in what was captured.</p>', text)
        self.assertIn("No kept capture carries an error.", text)
        self.assertEqual((good.failed, good.worst), ([], []))
        empty = report.build("empty", T0, "no scope connected", T0, [], 0, SessionStats(), SessionLog(), Book(), None, None)
        text = export.report_html(empty)
        self.assertIn("Nothing to judge: no packet with a break was captured in this session.", text)
        self.assertIn("No device was seen answering", text)

    @not_published
    def test_the_picture_of_a_capture(self):
        capture = ah.sim_capture("sim late reply", number=9)
        svg = export.picture_svg(capture, analyse(capture))
        self.assertTrue(svg.startswith('<svg viewBox="0 0 560 132" width="560" height="132" role="img" aria-label="capture 9">'))
        self.assertEqual((svg.count("<polyline"), svg.count("<rect"), svg.count("<text")), (2, 1 + 3, 3))
        self.assertIn('stroke="#F8E400"', svg)
        self.assertIn('fill="#3b1519" stroke="#ff6b6b"', svg)       # the late reply, as red as in the app
        self.assertIn(">RDM reply · late</text>", svg)
        self.assertEqual(hashlib.sha256(svg.encode("utf-8")).hexdigest(), PICTURE_SHA)
        one_wire = Capture.from_codes(capture.ch1, number=1)
        self.assertEqual(export.picture_svg(one_wire).count("<polyline"), 1)


class FromTheBench(BenchCase):
    def session(self):
        sim = simbench.BenchSim(realistic=False, fault_every=3)
        bench, sim = self.make_bench(sim)
        bench.view.toolbar.log.button.click()
        bench.view.toolbar.mode.button("loop").click()
        self.loop_to(bench, 12)
        self.stop_loop(bench)
        os.makedirs(bench.sessions_dir, exist_ok=True)
        return bench, sim

    def test_the_export_menu(self):
        bench, sim = self.make_bench()
        offered = [(text, on) for text, action, on in bench.export_actions() if text]
        self.assertEqual(offered, [("Save session…", False), ("Open session…", True),
                                   ("Waveform of this capture as CSV…", False), ("Packets of this capture as CSV…", False),
                                   ("Session log as CSV…", False), ("Statistics as CSV…", False),
                                   ("RDM transactions as CSV…", False), ("Session report as HTML…", False)])
        bench, sim = self.session()
        self.assertTrue(all(on for text, action, on in bench.export_actions() if text))

    def test_the_files_are_what_export_makes(self):
        bench, sim = self.session()
        capture = bench.history.current
        paths = {name: os.path.join(bench.sessions_dir, name) for name in ("w.csv", "p.csv", "r.html")}
        bench.export_capture(paths["w.csv"])
        bench.export_packets(paths["p.csv"])
        when = datetime.datetime(2026, 12, 1, 15, 0, 0)
        bench.export_report(paths["r.html"], generated=when)
        read = {}
        for name, path in paths.items():
            with open(path, encoding="utf-8", newline="") as f:
                read[name] = f.read()
        self.assertEqual(read["w.csv"], export.waveform_csv(capture))
        self.assertEqual(read["p.csv"], export.packets_csv(capture, bench.analysis(capture)))
        self.assertEqual(read["r.html"], export.report_html(bench.session_report(when)))
        self.assertIn("Session report written to", bench.view.hint.text.text())
        text = read["r.html"]
        self.assertIn(f"<h1>{bench.session_name}</h1>", text)
        self.assertIn("· simulated scope · written 2026-12-01 15:00</p>", text)
        self.assertIn("Recorded from the simulated scope", text)
        self.assertEqual(text.count("<svg"), len(report.worst_captures(bench.history.captures)))
        self.assertGreaterEqual(text.count("<svg"), 3)
        self.assertNotIn("http", text)
        self.assertEqual(sim.crashes, [])

    def test_the_report_of_an_opened_session_names_its_file(self):
        bench, sim = self.session()
        path = bench.save_session()
        gone = simbench.BenchSim(realistic=False)
        gone.disappear()
        other, gone = self.make_bench(gone, connect=False)
        other.open_session(path)
        r = other.session_report(datetime.datetime(2026, 12, 2, 9, 0, 0))
        self.assertEqual(r.source, f"session file {os.path.basename(path)}")
        self.assertEqual([x.sender for x in r.limits], [x.sender for x in bench.session_report().limits])
        self.assertEqual(len(r.worst), len(bench.session_report().worst))
        self.assertEqual(gone.received, [])


# sha256 of two exports too long to write out here: the waveform of bus_rdm_1M_1 (7968 lines) and one picture
WAVEFORM_SHA = "1dc8837cbbdeddd776ad142299eb931cc27f7b1c911e5956da3409131fca35cb"
PICTURE_SHA = "2115454d594ab01b38c9efbc8c11ae0671d58db9e20cfa14689703e070bb5f28"

if __name__ == "__main__":
    unittest.main()
