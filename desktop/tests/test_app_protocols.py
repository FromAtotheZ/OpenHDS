"""The other protocols in the app: the simulator's made-up records decoded as UART, LIN, I2C, SPI, CAN,
WS2812 and NEC, laid out for the packet table and the waveform; the protocol choice in the Decoder
section; and that DMX / RDM stays as it was. Nothing here can reach the real scope (app_helpers)."""
import contextlib
import io
import unittest

import app_helpers as ah
import numpy as np
from test_app_gui import BenchCase, sets

from scopedecode import ByteFlag
from scopeapp import app as appmod, export, hunt, protocols, rows, simbench, simproto, stats, synthproto as sp
from scopeapp.analysis import analyse
from scopeapp.capture import Capture
from scopeapp.decoding import DecoderSettings
from scopeapp.views import plot


def record_capture(protocol, k=0, number=1):
    """Record k of the simulator's set for a protocol as a Capture."""
    name, a, b, rate = simproto.records(protocol)[k]
    return Capture.from_codes(a, b, sample_rate=rate, offset=simproto.A_ZERO, offset2=simproto.B_ZERO, number=number,
                              extra={"record": name})


def read(protocol, k=0, **settings):
    return analyse(record_capture(protocol, k), DecoderSettings(protocol=protocol, **settings))


def table(result):
    return [(r.check, r.kind, r.text) for r in result.rows]


class SimulatorRecords(unittest.TestCase):
    """Every made-up record, read with the settings the simulator starts the app with."""

    def test_uart(self):
        good = read("uart")
        self.assertEqual(table(good), [("ok", "UART", '10 bytes: "ID 17 ok\\r\\n"'),
                                       ("ok", "UART", '11 bytes: "TEMP 21.5\\r\\n"')])
        self.assertEqual((good.decoded.signal, good.decoded.inverted, good.decoded.error), ("A-B", False, None))
        self.assertLess(abs(good.decoded.bit_rate - 115_200), 3000)
        self.assertTrue(good.decoded.note.startswith("bit rate measured: 11"), good.decoded.note)
        bad = read("uart", 1)
        self.assertEqual([(r.check, r.state, r.is_error) for r in bad.rows], [("framing error", rows.BAD, True)])
        self.assertEqual(bad.decoded.packets[0].packet.flags[4], ByteFlag.FRAMING_ERROR)
        self.assertEqual(bad.errors, 1)

    def test_lin(self):
        good = read("lin")
        self.assertEqual(table(good), [("ok", "LIN", "ID 12 · 4 data bytes: 01 02 03 04 · checksum ok (classic)")])
        self.assertEqual(good.decoded.signal, "A")                       # nothing on CH2: the wire that has the signal
        self.assertTrue(good.rows[0].measured.startswith("break 6"))     # 13 bits at 19200 bit/s: 677 µs
        self.assertEqual(table(read("lin", 1))[0][0], "checksum bad")

    def test_i2c(self):
        good = read("i2c")
        self.assertEqual(table(good), [("ok", "I2C write", "write to 50 · 00 10"),
                                       ("ok", "I2C read", "read from 50 (repeated start) · DE AD BE EF")])
        bad = read("i2c", 1)
        self.assertEqual(table(bad), [("NACK", "I2C write", "write to 3C · no answer")])
        self.assertTrue(bad.rows[0].is_nack and bad.rows[0].is_error)

    def test_spi(self):
        self.assertEqual(table(read("spi")), [("ok", "SPI", "4 bytes: 9F 00 00 00"), ("ok", "SPI", "6 bytes: 03 00 10 00 A5 5A")])
        self.assertEqual([r.check for r in read("spi", 1).rows], ["ok", "partial byte", "ok"])

    def test_can(self):
        good = read("can")
        self.assertEqual(table(good), [("ok", "CAN", "ID 123 · 3 bytes: 11 22 33"),
                                       ("ok", "CAN", "ID 18DAF110 (29 bit) · 3 bytes: 02 10 03")])
        self.assertEqual(good.rows[0].measured, "125 000 bit/s")
        self.assertEqual([r.check for r in read("can", 1).rows], ["CRC bad", "ok"])
        self.assertEqual(table(read("can", baud=125_000)), table(good))

    def test_ws2812(self):
        self.assertEqual(table(read("ws2812")), [("ok", "WS2812", "2 LEDs (RGB): FF1000 01807F"),
                                                ("ok", "WS2812", "2 LEDs (RGB): 200000 002000")])

    def test_nec(self):
        self.assertEqual(table(read("nec")), [("ok", "NEC", "address 04 · command 45"),
                                             ("ok", "NEC repeat", "repeat code: the key is held down")])
        self.assertEqual(table(read("nec", 1)), [("check byte bad", "NEC", "address 04 · command 46 · check byte bad")])

    def test_records_are_made_up_in_code_and_fit_the_scope(self):
        for protocol in simproto.PROTOCOLS:
            for name, a, b, rate in simproto.records(protocol):
                self.assertTrue(name.startswith(f"sim {protocol} "), name)
                self.assertEqual((len(a), a.dtype), (8000, np.int8))
                self.assertTrue(b is None or len(b) == 8000)
        self.assertEqual(simproto.PROTOCOLS, tuple(key for key, _ in protocols.PROTOCOLS[1:]))


class Settings(unittest.TestCase):
    def test_which_channel_is_the_clock(self):
        name, scl, sda, rate = simproto.records("i2c")[0]
        swapped = Capture.from_codes(sda, scl, sample_rate=rate, offset=simproto.A_ZERO, offset2=simproto.B_ZERO)
        wrong = analyse(swapped, DecoderSettings(protocol="i2c"))
        right = analyse(swapped, DecoderSettings(protocol="i2c", clock="B"))
        self.assertNotEqual(table(wrong), table(read("i2c")))
        self.assertEqual(table(right), table(read("i2c")))

    def test_uart_polarity(self):
        level = sp.uart(b"inverted line", 1e6 / 115_200, inverted=True)
        capture = Capture.from_codes(sp.codes(level), None, offset=0)
        for polarity, inverted in (("auto", True), ("inverted", True)):
            result = analyse(capture, DecoderSettings(protocol="uart", signal="A", polarity=polarity))
            self.assertEqual(table(result), [("ok", "UART", '13 bytes: "inverted line"')], polarity)
            self.assertEqual(result.decoded.inverted, inverted)
        wrong = analyse(capture, DecoderSettings(protocol="uart", signal="A", polarity="normal", baud=115_200))
        self.assertNotEqual(table(wrong), [("ok", "UART", '13 bytes: "inverted line"')])

    def test_uart_format_and_baud(self):
        level = sp.uart(b"\x81\x7e\x33", 1e6 / 9600, parity="E", bad_parity=(1,))
        capture = Capture.from_codes(sp.codes(level), None, offset=0)
        result = analyse(capture, DecoderSettings(protocol="uart", signal="A", format="8E1", baud=9600))
        self.assertEqual(table(result), [("parity error", "UART", "3 bytes: 81 7E 33")])

    def test_a_measured_bit_rate_that_is_not_sure_is_said(self):
        level = sp.uart(bytes([0xE6] * 20), 1e6 / 19_200)           # bit for bit also 10 x AD at 9600
        capture = Capture.from_codes(sp.codes(level), None, offset=0)
        result = analyse(capture, DecoderSettings(protocol="uart", signal="A"))
        self.assertIn("bit rate measured: 9 6", result.decoded.note)
        self.assertIn("unsure: 19 2", result.decoded.note)
        plain = analyse(record_capture("uart"), DecoderSettings(protocol="uart"))
        self.assertNotIn("unsure", plain.decoded.note)

    def test_bytes_read_before_the_line_is_in_sync(self):
        level = sp.uart(b"Hello, bus", 8.68, lead_bits=0, gap_before={5: 12})[30:]
        capture = Capture.from_codes(sp.codes(level), None, offset=0)
        result = analyse(capture, DecoderSettings(protocol="uart", signal="A", baud=115_200))
        row, = result.rows
        self.assertEqual((row.state, row.check, row.is_error), (rows.PART, "5 bytes unsure", False))
        boxes = result.lane.bytes
        self.assertEqual([b.style for b in boxes], ["doubt"] * 5 + ["byte"] * 5)
        self.assertTrue(all(b.text.endswith("?") for b in boxes[:5]))
        d = rows.detail(result.decoded, result.measured, 1)
        self.assertEqual(d.checksum_state, rows.PART)
        self.assertEqual([role for _, role in d.hex], ["doubt", "bright"])
        self.assertTrue(d.hex[0][0].endswith("?"))
        self.assertIn("Sync", dict(d.fields))

    def test_more_uart_formats_and_msb_first(self):
        level = sp.uart([0x1A5, 0x0FF, 0x100], 1e6 / 115_200, data_bits=9, msb_first=True)
        capture = Capture.from_codes(sp.codes(level), None, offset=0)
        result = analyse(capture, DecoderSettings(protocol="uart", signal="A", format="9N1", bit_order="msb"))
        self.assertEqual(table(result), [("ok", "UART", "3 words: 1A5 0FF 100")])
        self.assertEqual([b.text for b in result.lane.bytes], ["1A5", "0FF", "100"])
        d = rows.detail(result.decoded, result.measured, 1)
        self.assertEqual(" ".join(text for text, _ in d.hex), "1A5 0FF 100")
        self.assertEqual(protocols.summary(DecoderSettings(protocol="uart", baud=115200, format="9N1", bit_order="msb")),
                         "UART · A − B · 115200 9N1 MSB first")
        self.assertEqual([v for v, _ in protocols.formats("uart")[:6]], ["8N1", "8N2", "8E1", "8O1", "7E1", "7O1"])
        self.assertEqual(len(protocols.formats("uart")), 50)

    def test_spi_mode_word_size_and_bit_order(self):
        clock, mosi = sp.spi(((0xABC, 0x123), (0x0F0,)), mode=3, bits=12, msb_first=False, gap=400)
        capture = Capture.from_codes(sp.codes(clock), sp.codes(mosi), offset=0, offset2=0)
        result = analyse(capture, DecoderSettings(protocol="spi", spi_mode=3, spi_bits=12, spi_order="lsb"))
        self.assertEqual(table(result), [("ok", "SPI", "2 words: ABC 123"), ("ok", "SPI", "1 word: 0F0")])
        self.assertEqual(protocols.uses("spi"), ("clock", "spi_mode", "spi_bits", "order"))
        self.assertEqual(protocols.summary(DecoderSettings(protocol="spi", spi_mode=3, spi_bits=12, spi_order="lsb")),
                         "SPI · clock CH1 · mode 3, 12 bit, LSB first")
        self.assertEqual(protocols.summary(DecoderSettings(protocol="spi")), "SPI · clock CH1 · mode 0, 8 bit")
        wrong = analyse(capture, DecoderSettings(protocol="spi"))
        self.assertNotEqual(table(wrong), table(result))

    def test_i2c_ten_bit_address_in_the_table(self):
        pair = [np.concatenate([wire, np.ones(100, dtype=np.uint8)]) for wire in sp.i2c([((0xF4, False), (0xA5, False),
                                                                                           (0x12, False))])]
        capture = Capture.from_codes(sp.codes(pair[0]), sp.codes(pair[1]), offset=0, offset2=0)       # past the read tail
        self.assertEqual(table(analyse(capture, DecoderSettings(protocol="i2c"))),
                         [("ok", "I2C write", "write to 2A5 (10 bit) · 12")])

    def test_can_error_frame_and_sample_point(self):
        frames = [sp.can_broken(sp.can_frame(0x123, [0x11, 0x22, 0x33]), 30), sp.can_frame(0x321, [0x55])]
        capture = Capture.from_codes(sp.codes(sp.can(frames, gap=3, tail=40)), None, offset=0)
        result = analyse(capture, DecoderSettings(protocol="can", signal="A", baud=125_000))
        self.assertEqual([(r.check, r.kind) for r in result.rows],
                         [("stuff error", "CAN"), ("error frame", "CAN error frame"), ("ok", "CAN")])
        self.assertEqual(result.lane.packets[1].style, "bad")
        self.assertEqual(hunt.match(hunt.HuntSettings(), result.decoded, result.measured), ["framing error"])
        self.assertEqual(protocols.uses("can"), ("signal", "baud", "sample_point", "polarity"))
        self.assertEqual(protocols.summary(DecoderSettings(protocol="can", signal="A", sample_point=87.5)),
                         "CAN · A · auto · sample point 87.5 %")
        slow = Capture.from_codes(sp.codes(sp.can(spb=8, slow_rise=0.6, tail=40)), None, offset=0)
        given = dict(protocol="can", signal="A", baud=125_000)       # pulses this uneven cannot be measured
        self.assertEqual([r.check for r in analyse(slow, DecoderSettings(**given)).rows], ["ok", "ok"])
        self.assertNotEqual([r.check for r in analyse(slow, DecoderSettings(sample_point=50.0, **given)).rows], ["ok", "ok"])

    def test_ws2812_unsure_bit(self):
        levels = sp.ws2812(((0x10, 0xFF, 0x00),), rate=25_000_000, odd={(0, 1, 2): 0.6})
        capture = Capture.from_codes(sp.codes(np.concatenate([levels, np.zeros(100, dtype=np.uint8)])), None,
                                     sample_rate=25_000_000, offset=0)
        row, = analyse(capture, DecoderSettings(protocol="ws2812", signal="A")).rows
        self.assertEqual((row.state, row.check), (rows.PART, "1 byte unsure"))

    def test_can_as_a_pair_is_found_inverted(self):
        """CAN high on CH1 and CAN low on CH2: in A − B the dominant level is the high one."""
        level = sp.can(spb=8)
        capture = Capture.from_codes(sp.codes(1 - level, 60, 10), sp.codes(level, 60, 10), offset=0, offset2=0)
        result = analyse(capture, DecoderSettings(protocol="can"))
        self.assertEqual((result.decoded.signal, result.decoded.inverted), ("A-B", True))
        self.assertEqual(len(result.rows), 2)

    def test_summary_of_the_settings(self):
        self.assertEqual(protocols.summary(DecoderSettings()), "DMX / RDM · A − B · 250000")
        self.assertEqual(protocols.summary(DecoderSettings(protocol="uart", baud=115200, format="8E1")),
                         "UART · A − B · 115200 8E1")
        self.assertEqual(protocols.summary(DecoderSettings(protocol="can", signal="A")), "CAN · A · auto")
        self.assertEqual(protocols.summary(DecoderSettings(protocol="i2c", clock="B")), "I2C · clock CH2")
        self.assertEqual(protocols.summary(DecoderSettings(protocol="nec", signal="B")), "NEC IR · B")


class WhatCannotBeDecoded(unittest.TestCase):
    def test_a_sample_rate_too_low_is_said(self):
        name, a, b, rate = simproto.records("ws2812")[0]
        slow = Capture.from_codes(a[::25], None, sample_rate=1_000_000, offset=simproto.A_ZERO)
        result = analyse(slow, DecoderSettings(protocol="ws2812"))
        self.assertEqual(result.rows, [])
        self.assertIn("too slow for WS2812", result.message)
        self.assertIn("5 MSa/s", result.decoded.error)
        fast = analyse(record_capture("uart"), DecoderSettings(protocol="uart", baud=1_000_000))
        self.assertEqual(fast.rows, [])
        self.assertIn("1 samples per bit", fast.message)

    def test_a_flat_line(self):
        flat = Capture.from_codes(np.full(8000, 20, dtype=np.int8), np.full(8000, -60, dtype=np.int8), offset=20, offset2=-60)
        for protocol in simproto.PROTOCOLS:
            result = analyse(flat, DecoderSettings(protocol=protocol))
            self.assertEqual(result.rows, [], protocol)
            self.assertRegex(result.message, "shows? (no|a) signal", protocol)       # `neither channel shows a signal`

    def test_two_wires_are_needed(self):
        result = analyse(record_capture("can"), DecoderSettings(protocol="spi"))
        self.assertEqual(result.rows, [])
        self.assertIn("MOSI on CH2 was not captured", result.message)
        name, scl, sda, rate = simproto.records("i2c")[0]
        one = Capture.from_codes(scl, np.full(8000, -100, dtype=np.int8), offset=10, offset2=-100)
        self.assertEqual(analyse(one, DecoderSettings(protocol="i2c")).message, "SDA (CH2) shows no signal")

    def test_a_record_too_short_for_nec(self):
        short = Capture.from_codes(simproto.records("lin")[0][1], None, offset=simproto.A_ZERO)
        result = analyse(short, DecoderSettings(protocol="nec"))
        self.assertIn("A NEC frame takes 68 ms", result.message)

    def test_dmx_read_as_something_else_and_back(self):
        capture = ah.sim_capture("sim ok transaction")
        as_dmx = analyse(capture)
        self.assertEqual([r.kind for r in as_dmx.rows], ["RDM GET", "RDM reply", "DMX"])
        as_i2c = analyse(capture, DecoderSettings(protocol="i2c"))
        self.assertFalse(any(r.family in ("rdm", "dmx") for r in as_i2c.rows))
        self.assertEqual(table(analyse(capture, DecoderSettings(protocol="dmx"))), table(as_dmx))
        as_uart = analyse(capture, DecoderSettings(protocol="uart", baud=250_000, format="8N2"))       # DMX is a UART
        self.assertEqual([len(p.packet.data) for p in as_uart.decoded.packets][:2], [26, 45])
        self.assertEqual(as_uart.decoded.packets[0].packet.data[0], 0xCC)


class ForTheViews(unittest.TestCase):
    def test_bytes_are_boxes_under_the_waveform(self):
        result = read("i2c")
        lane = result.lane
        self.assertEqual([b.text for b in lane.bytes], ["A0", "00", "10", "A1", "DE", "AD", "BE", "EF N"])
        self.assertTrue(all(b.style == "byte" for b in lane.bytes))
        self.assertEqual([b.text for b in lane.fields][:3], ["START", "write to 50", "Data, 2 bytes"])
        self.assertEqual([(b.packet, b.style) for b in lane.packets], [(1, "mark"), (2, "mark")])
        self.assertTrue(all(0 <= b.start < b.end <= 8000 for b in lane.bytes + lane.fields + lane.packets))
        self.assertAlmostEqual(lane.slot, 175e-6, delta=10e-6)          # nine clocks of 20 µs, less the last low half
        bad = read("i2c", 1).lane
        self.assertEqual([(b.text, b.style) for b in bad.bytes], [("78 N", "bad")])
        self.assertEqual(bad.packets[0].style, "bad")

    def test_error_bytes_are_marked(self):
        uart = read("uart", 1).lane
        self.assertEqual([b.style for b in uart.bytes].count("bad"), 1)
        self.assertEqual(uart.bytes[4].style, "bad")
        spi = read("spi", 1).lane
        self.assertEqual([b.text for b in spi.bytes if b.style == "bad"], ["0B"])
        can = read("can", 1).lane
        self.assertIn(("CRC bad", "bad"), [(b.text, b.style) for b in can.fields])
        lin = read("lin").lane
        self.assertEqual([b.text for b in lin.bytes][:3], ["Break", "Mark", "55"])

    def test_byte_boxes_show_at_the_zoom_that_fits_the_protocol(self):
        ah.qapp()
        lane = plot.ByteLane()
        lane.resize(1000, 52)
        slow = read("lin")
        lane.set_lane(slow.lane, 1_000_000)
        lane.set_range(0.0, 0.008)                  # a byte of 521 µs is 65 px wide in 8 ms
        self.assertTrue(lane.detailed())
        lane.set_lane(read("ws2812").lane, 25_000_000)
        lane.set_range(0.0, 0.008)                  # a byte of 10 µs is not
        self.assertFalse(lane.detailed())
        dmx = analyse(ah.sim_capture("sim ok transaction"))
        self.assertIsNone(dmx.lane.slot)
        lane.set_lane(dmx.lane, 1_000_000)
        lane.set_range(0.0, 0.008)
        self.assertFalse(lane.detailed())           # as before: a DMX slot of 44 µs needs 16 px
        lane.set_range(0.0, 0.002)
        self.assertTrue(lane.detailed())

    def test_detail_of_a_packet(self):
        result = read("can", 1)
        d = rows.detail(result.decoded, result.measured, 1)
        self.assertEqual((d.title, d.checksum, d.checksum_state), ("Packet 1 · CAN", "CRC bad", rows.BAD))
        names = [name for name, _ in d.fields]
        self.assertEqual(names[:3], ["Content", "Identifier", "Length code"])
        self.assertIn("Levels", names)
        self.assertEqual(" ".join(text for text, _ in d.hex), "02 A0 02 DE AD")
        good = read("i2c")
        self.assertEqual(rows.detail(good.decoded, good.measured, 2).checksum, "ok")
        self.assertEqual(rows.summary_line(good.decoded, good.measured)[1:4], ("I2C write", "other", "write to 50 · 00 10"))

    def test_the_dmx_and_rdm_pages_have_nothing_and_say_so(self):
        result = read("spi")
        self.assertEqual(result.slots.frames, [])
        self.assertIsNone(result.slots.chosen)
        self.assertEqual(result.slots.lines, ["The decoder is set to SPI: this page shows the slots of DMX frames only."])
        self.assertEqual(result.transactions, [])

    def test_no_dmx_limit_is_judged_and_the_statistics_stay_out_of_it(self):
        result = read("lin", 1)
        m = result.measured.packets[0]
        self.assertEqual((m.role, [q.code for q in m.problems], m.is_error), ("fragment", ["checksum"], True))
        self.assertEqual(result.measured.samples_per_bit, 0)
        self.assertIsNotNone(m.levels.a_high)
        self.assertIsNone(m.levels.diff_mark)
        book = stats.SessionStats()
        book.add(record_capture("lin", 1), result.measured)
        self.assertEqual((book.captures, book.packets, book.senders), (1, 0, {}))
        pair = read("uart")
        self.assertGreater(pair.measured.packets[0].levels.diff_mark, 3.0)       # an RS-485 pair: A − B means something

    def test_the_hunt_sees_their_errors(self):
        settings = hunt.HuntSettings()
        settings.set_any_error(True)
        settings.nack = True
        for protocol, k, reasons in (("uart", 1, ["framing error"]), ("can", 1, ["bad checksum"]), ("i2c", 1, ["NACK"]),
                                     ("spi", 1, ["framing error"]), ("nec", 0, []), ("i2c", 0, [])):
            result = read(protocol, k)
            self.assertEqual(hunt.match(settings, result.decoded, result.measured), reasons, (protocol, k))

    def test_packets_csv(self):
        text = export.packets_csv(record_capture("can"), read("can"))
        lines = [line for line in text.strip().split("\r\n") if not line.startswith("# ")]
        self.assertEqual(len(lines), 3)
        self.assertIn(",ok,CAN,,ID 123 · 3 bytes: 11 22 33,125 000 bit/s,,,01 23 03 11 22 33", lines[1])


class CommandLine(unittest.TestCase):
    def test_sim_takes_a_protocol(self):
        for protocol in simproto.PROTOCOLS:
            self.assertEqual(appmod.parse(["--sim", protocol]).sim, protocol)
        self.assertEqual(appmod.parse(["--sim"]).sim, "bus")
        sim = appmod.make_simulator("can")
        self.assertIsInstance(sim, simproto.ProtocolSim)
        self.assertEqual([r.name for r in sim.loaded], ["sim can two frames", "sim can bad crc"])
        self.assertEqual(sim.build, simbench.CURRENT_BUILD)
        self.assertEqual(appmod.sim_decoder("can").protocol, "can")
        self.assertIsNone(appmod.sim_decoder("bus"))
        self.assertIsInstance(appmod.make_simulator("bus"), simbench.BenchSim)

    def test_sim_model_chooses_the_model_the_simulator_is(self):
        self.assertEqual(appmod.parse(["--sim"]).sim_model, "HDS2202S_LS")
        self.assertEqual(appmod.parse(["--sim", "--sim-model", "HDS2102S_LS"]).sim_model, "HDS2102S_LS")
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            appmod.parse(["--sim", "--sim-model", "HDS1234X_LS"])          # only the models of the family
        for kind in ("bus", "can", "stock", "safe", "offline"):
            sim = appmod.make_simulator(kind, model="HDS272_1")
            self.assertEqual((sim.model, sim.spec.display, sim.idn.split(",")[3]), ("HDS272_1", "HDS272", "V8.8.2"), kind)
        self.assertEqual(appmod.make_simulator("bus").model, "HDS2202S_LS")

    def test_the_simulator_starts_at_the_time_base_of_its_records(self):
        for protocol, rate in (("i2c", 1e6), ("ws2812", 25e6), ("nec", 5e4)):
            sim = simproto.ProtocolSim(protocol, realistic=False)
            self.assertAlmostEqual(sim._rate(), rate, delta=1e-3, msg=protocol)
            self.assertEqual([sim.plan(shot) for shot in (1, 2, 3)], [0, 1, 0])


class InTheWindow(BenchCase):
    def capture_one(self, bench):
        bench.view.toolbar.mode.button("loop").click()
        self.loop_to(bench, 1)
        self.stop_loop(bench)

    def packet_rows(self, bench):
        return [row[2:] for row in bench.view.results.packets.table.rows_text()]

    def test_protocol_choice_in_the_decoder_section(self):
        bench, sim = self.make_bench()
        s = bench.view.settings
        before = sets(sim)
        self.assertEqual(s.mode.value, "dmx")
        self.assertEqual([text for _, text, _ in s.mode._options],
                         ["DMX / RDM", "UART", "Modbus RTU", "LIN", "I2C", "SPI", "CAN", "WS2812", "NEC IR"])
        self.assertEqual((s.baud.text(), s.format.text()), ("250000", "8N2"))
        self.assertEqual(s.sections["decoder"]._summary_text, "DMX / RDM · A − B · 250000")

        s.mode.chosen.emit("uart")
        self.assertEqual((bench.decoder.protocol, s.mode.text()), ("uart", "UART"))
        self.assertEqual([text for _, text, _ in s.baud._options][:3], ["Auto", "9600", "19200"])
        self.assertEqual([text for value, text, _ in s.format._options if value not in s.format._groups],
                         ["8N1", "8N2", "8E1", "8O1", "7E1", "7O1"])                  # the scope's six at the top
        self.assertEqual((s.baud.text(), s.format.text()), ("Auto", "8N1"))
        self.assertEqual([key for key, row in s.decoder_rows.items() if not row.isHidden()],
                         ["signal", "baud", "format", "order", "polarity"])
        s.baud.chosen.emit(115200)
        s.format.chosen.emit("8E1")
        self.assertEqual((bench.decoder.baud, bench.decoder.format), (115200, "8E1"))
        self.assertEqual((s.baud.text(), s.format.text()), ("115200", "8E1"))
        self.assertEqual(s.sections["decoder"]._summary_text, "UART · A − B · 115200 8E1")
        self.assertEqual(s.format._groups["9S2"], "9 data bits")                    # the rest in a list per size
        self.assertNotIn("8N1", s.format._groups)
        self.assertEqual(s.order.value, "lsb")
        s.order.chosen.emit("msb")
        self.assertEqual(bench.decoder.bit_order, "msb")
        self.assertEqual(s.sections["decoder"]._summary_text, "UART · A − B · 115200 8E1 MSB first")

        s.mode.chosen.emit("modbus")                                # its own format list and setting
        self.assertEqual([text for _, text, _ in s.format._options], ["Auto", "8E1", "8O1", "8N2", "8N1"])
        self.assertEqual((s.format.text(), s.baud.text()), ("Auto", "115200"))
        s.format.chosen.emit("8N2")
        self.assertEqual((bench.decoder.modbus_format, bench.decoder.format), ("8N2", "8E1"))
        self.assertEqual(s.sections["decoder"]._summary_text, "Modbus RTU · A − B · 115200 8N2")
        s.mode.chosen.emit("uart")
        self.assertEqual(s.format.text(), "8E1")

        s.mode.chosen.emit("i2c")
        self.assertEqual([key for key, row in s.decoder_rows.items() if not row.isHidden()], ["clock"])
        s.clock.chosen.emit("B")
        self.assertEqual((bench.decoder.clock, s.clock.text()), ("B", "CH2 clock · CH1 data"))
        s.mode.chosen.emit("spi")
        self.assertEqual([key for key, row in s.decoder_rows.items() if not row.isHidden()],
                         ["clock", "spi_mode", "spi_bits", "order"])
        self.assertEqual((s.order.value, s.spi_mode.text(), s.spi_bits.text()), ("msb", "0 · low, rising", "8 bit"))
        s.order.chosen.emit("lsb")
        s.spi_mode.chosen.emit(2)
        s.spi_bits.chosen.emit(16)
        self.assertEqual((bench.decoder.spi_order, bench.decoder.bit_order), ("lsb", "msb"))
        self.assertEqual((bench.decoder.spi_mode, bench.decoder.spi_bits), (2, 16))
        self.assertEqual(s.sections["decoder"]._summary_text, "SPI · clock CH2 · mode 2, 16 bit, LSB first")
        s.mode.chosen.emit("can")
        self.assertEqual([key for key, row in s.decoder_rows.items() if not row.isHidden()],
                         ["signal", "baud", "sample_point", "polarity"])
        self.assertEqual((s.baud.text(), s.sample_point.text()), ("115200", "75 %"))
        s.sample_point.chosen.emit(87.5)
        self.assertEqual(bench.decoder.sample_point, 87.5)
        s.mode.chosen.emit("ws2812")
        self.assertEqual([key for key, row in s.decoder_rows.items() if not row.isHidden()], ["signal", "polarity"])

        s.mode.chosen.emit("dmx")                                   # and back: as it was
        self.assertEqual((s.baud.text(), s.format.text()), ("250000", "8N2"))
        self.assertEqual([key for key, row in s.decoder_rows.items() if not row.isHidden()],
                         ["signal", "baud", "format", "polarity"])
        self.assertEqual(sets(sim), before)                         # the decoder is this program's: nothing was sent

    def test_packets_reach_the_table_and_the_waveform(self):
        sim = simproto.ProtocolSim("i2c", realistic=False)
        sim.fixed_record = 0
        bench, sim = self.make_bench(sim)
        v = bench.view
        v.settings.mode.chosen.emit("i2c")
        self.capture_one(bench)
        self.assertEqual(self.packet_rows(bench), [["ok", "I2C write", "write to 50 · 00 10"],
                                                   ["ok", "I2C read", "read from 50 (repeated start) · DE AD BE EF"]])
        self.assertEqual(v.results.packets.detail().title, "Packet 1 · I2C write")
        lane = v.plot.lane._lane
        self.assertEqual([b.text for b in lane.bytes], ["A0", "00", "10", "A1", "DE", "AD", "BE", "EF N"])
        self.assertEqual(v.results.tabs["packets"].text(), "Packets  2")
        v.results.packets.table.rowChosen.emit(2)                   # a click on the second packet
        self.assertEqual(v.results.packets.detail().title, "Packet 2 · I2C read")
        # the pages that are for DMX and RDM alone say that they have nothing
        self.assertEqual(v.results.slots.empty.text(), "The decoder is set to I2C: this page shows the slots of DMX frames only.")
        self.assertIn("The decoder is set to I2C", v.results.rdm.notice.text())
        self.assertFalse(v.results.rdm.notice.isHidden())
        self.assertIn("The decoder is set to I2C", v.results.stats.notice.text())
        self.assertEqual(v.results.rdm.shown(), [])
        self.assertEqual(bench.stats.packets, 0)
        self.assertEqual(sim.crashes, [])

    def test_an_error_is_marked_and_the_hunt_finds_it(self):
        sim = simproto.ProtocolSim("can", realistic=False)
        sim.fixed_record = 1
        bench, sim = self.make_bench(sim)
        v = bench.view
        v.settings.mode.chosen.emit("can")
        v.toolbar.hunt.button.click()                               # as it comes: any error, and keep the capture
        v.toolbar.log.button.click()
        self.capture_one(bench)
        self.assertEqual(self.packet_rows(bench), [["CRC bad", "CAN", "ID 2A0 · 2 bytes: DE AD · CRC bad"],
                                                   ["ok", "CAN", "ID 123 · 3 bytes: 11 22 33"]])
        self.assertEqual(v.results.packets.chips["errors"].text().split()[-1], "1")
        self.assertEqual(v.plot.lane._lane.packets[0].style, "bad")
        self.assertEqual((bench.history.current.pinned, bench.history.current.label), (True, "bad checksum"))
        taken = bench.history.taken                                 # each capture: two packets, one of them bad
        self.assertEqual((bench.log.packets, bench.log.errors), (2 * taken, taken))
        self.assertIn("bit rate measured: 125", v.settings.decoder_note.text.text())

    def test_a_time_base_too_slow_for_the_protocol_is_said(self):
        sim = simproto.ProtocolSim("ws2812", realistic=False)
        sim.fixed_record = 0
        sim.s["tb"] = 17                                            # 500 µs/div: 1 MSa/s
        bench, sim = self.make_bench(sim)
        v = bench.view
        v.settings.mode.chosen.emit("ws2812")
        self.capture_one(bench)
        self.assertEqual(self.packet_rows(bench), [])
        self.assertIn("too slow for WS2812", v.results.packets.empty.text())
        self.assertFalse(v.results.packets.empty.isHidden())
        self.assertIn("too slow for WS2812", v.settings.decoder_note.text.text())

    def test_dmx_is_as_before_and_comes_back(self):
        bench, sim = self.make_bench()
        sim.fixed_record = 0
        v = bench.view
        self.capture_one(bench)
        dmx = [["ok", "RDM GET", "→ 7FF1:00000101 DEVICE_INFO"], ["ok", "RDM reply", "← 7FF1:00000101 ACK, 19 bytes"],
               ["cut off", "DMX", "start 00 · 59 slots seen"]]
        self.assertEqual(self.packet_rows(bench), dmx)
        self.assertTrue(v.results.rdm.notice.isHidden())
        self.assertTrue(v.results.stats.notice.isHidden())
        frame_title = v.results.slots.title.text()
        self.assertIn("DMX FRAME", frame_title)
        v.settings.mode.chosen.emit("spi")
        self.assertNotEqual(self.packet_rows(bench), dmx)
        self.assertEqual(v.results.slots.title.text(), "NO DMX FRAME")
        self.assertFalse(v.results.rdm.notice.isHidden())
        v.settings.mode.chosen.emit("dmx")
        self.assertEqual(self.packet_rows(bench), dmx)
        self.assertEqual(v.results.slots.title.text(), frame_title)
        self.assertTrue(v.results.rdm.notice.isHidden())

    def test_the_session_keeps_the_decoder_settings(self):
        sim = simproto.ProtocolSim("uart", realistic=False)
        sim.fixed_record = 0
        bench, sim = self.make_bench(sim)
        s = bench.view.settings
        s.set_decoder(DecoderSettings(protocol="uart", signal="A", polarity="normal", baud=115200, format="8N1", clock="B"))
        self.assertEqual(s.mode.value, "uart")
        self.capture_one(bench)
        rows_before = self.packet_rows(bench)
        self.assertEqual(len(rows_before), 2)
        path = bench.save_session()
        s.set_decoder(DecoderSettings())
        self.assertNotEqual(self.packet_rows(bench), rows_before)
        self.assertTrue(bench.open_session(path))
        self.assertEqual(bench.decoder, DecoderSettings(protocol="uart", signal="A", polarity="normal", baud=115200,
                                                        format="8N1", clock="B"))
        self.assertEqual((s.mode.value, s.baud.text()), ("uart", "115200"))
        self.assertEqual(self.packet_rows(bench), rows_before)


if __name__ == "__main__":
    unittest.main()
