"""scopedecode's other protocols (UART, LIN, I2C, SPI, CAN, WS2812, NEC infrared) on the computed
signals of fw/test/gen_proto.py and on made-up error cases.

The expected content is what gen_proto.py prints for its files; where gcc is at hand the firmware's
own decoder (fw/proto.c through fw/test/test_proto.c) is run on the same signals and its event
list is compared with the one decoded here.
"""
import os
import shutil
import subprocess
import tempfile
import unittest

import helpers
import numpy as np

import scopedecode
from scopedecode import ByteFlag, NoBitRate, NoLevels, PacketKind, UnsupportedRate
from scopedecode import can, i2c, logic, nec, protocol, spi, uart, ws2812
from scopeapp import synthproto as sp

FW = os.path.join(helpers.PROJECT, "fw")
DATA = os.path.join(FW, "test", "data")
HAVE_FILES = os.path.isfile(os.path.join(DATA, "synth_i2c.bin"))
OK, NACK, PARTIAL = ByteFlag.OK, ByteFlag.NACK, ByteFlag.PARTIAL


def fw_file(name):
    return np.fromfile(os.path.join(DATA, f"synth_{name}.bin"), dtype=np.int8)


def text(events):
    return protocol.notation(events)


@unittest.skipUnless(HAVE_FILES, "fw/test/data/synth_*.bin not found")
class SameSignalsAsTheFirmwareTests(unittest.TestCase):
    """synthproto's defaults are the files gen_proto.py wrote, sample for sample."""

    def test_two_wire_files(self):
        for name, pair in (("i2c", sp.i2c()), ("spi", sp.spi())):
            self.assertTrue(np.array_equal(sp.interleave(sp.codes(pair[0]), sp.codes(pair[1])), fw_file(name)), name)

    def test_one_wire_files(self):
        for name, levels in (("can", sp.can()), ("ws2812", sp.ws2812()), ("ir", sp.nec())):
            self.assertTrue(np.array_equal(sp.codes(levels), fw_file(name)), name)

    def test_the_files_decode_to_what_gen_proto_prints(self):
        scl_sda = fw_file("i2c")
        packets = scopedecode.decode_i2c(scl_sda[0::2], scl_sda[1::2], 1_000_000)
        self.assertEqual([(p.data, p.flags) for p in packets], [(bytes.fromhex("A01234"), (OK, OK, NACK))])
        clk_mosi = fw_file("spi")
        self.assertEqual([p.data for p in scopedecode.decode_spi(clk_mosi[0::2], clk_mosi[1::2], 1_000_000)],
                         [bytes.fromhex("9F0000"), bytes.fromhex("EF4017")])
        self.assertEqual([p.data for p in scopedecode.decode_can(fw_file("can"), 1_000_000, bit_rate=125_000)],
                         [bytes.fromhex("012303112233"), bytes.fromhex("18DAF11003021003")])
        self.assertEqual([p.data for p in scopedecode.decode_ws2812(fw_file("ws2812"), 50_000_000)],
                         [bytes.fromhex("10FF0080017F")])
        self.assertEqual([p.data for p in scopedecode.decode_nec(fw_file("ir"), 100_000)], [bytes.fromhex("00FF45BA"), b""])


class Levels(unittest.TestCase):
    def test_a_flat_line_has_no_levels(self):
        flat = np.full(4000, 17, dtype=np.int8)
        noisy = (17 + np.random.default_rng(1).normal(0, 0.7, 4000)).round().astype(np.int8)
        for line in (flat, noisy):
            for call in (lambda x: scopedecode.decode_uart(x, 1e6, baud=115200), lambda x: scopedecode.decode_lin(x, 1e6),
                         lambda x: scopedecode.decode_i2c(x, x, 1e6), lambda x: scopedecode.decode_spi(x, x, 1e6),
                         lambda x: scopedecode.decode_can(x, 1e6, bit_rate=125000),
                         lambda x: scopedecode.decode_ws2812(x, 50e6), lambda x: scopedecode.decode_nec(x, 1e5)):
                with self.assertRaises(NoLevels):
                    call(line)

    def test_one_flat_wire_of_two_is_no_levels(self):
        scl, sda = sp.i2c()
        with self.assertRaises(NoLevels):
            scopedecode.decode_i2c(sp.codes(scl), np.full(len(sda), -40, dtype=np.int8), 1e6)

    def test_threshold_lies_between_the_two_lowest_levels(self):
        x = np.concatenate([np.full(500, -60), np.full(500, 10), np.full(500, 80)])
        self.assertEqual(logic.find_threshold(x)[0], -24)
        self.assertEqual(logic.find_threshold(x, differential=True)[0], 0)        # a pair is decided at 0 V

    def test_a_rare_pulse_is_still_a_level(self):
        x = np.full(8000, 40)
        x[4000:4040] = -40                                  # 0.5 % of the samples: under the 1/64 share
        thresh, band = logic.find_threshold(x)
        self.assertTrue(-40 < thresh < 40)

    def test_slicer_drops_short_pulses_and_keeps_edges_where_they_are(self):
        x = np.array([40] * 10 + [-40] * 2 + [40] * 10 + [-40] * 10 + [40] * 5)
        level = logic.slice_levels(x, 0, 5, minrun=3)
        self.assertEqual(level.tolist(), [1] * 22 + [0] * 10 + [1] * 5)
        self.assertEqual(logic.slice_levels(x, 0, 5).tolist(), [1] * 10 + [0] * 2 + [1] * 10 + [0] * 10 + [1] * 5)

    def test_slicer_has_hysteresis(self):
        x = np.array([40, 40, 3, -3, 3, -40, -3, 3, -3, 40])
        self.assertEqual(logic.slice_levels(x, 0, 5).tolist(), [1, 1, 1, 1, 1, 0, 0, 0, 0, 1])

    def test_samples_must_be_codes(self):
        with self.assertRaises(scopedecode.BadSamples):
            scopedecode.decode_can(np.zeros(100), 1e6)


class Uart(unittest.TestCase):
    SPB = 1_000_000 / 115_200

    def decode(self, levels, **kw):
        kw.setdefault("baud", 115_200)
        return scopedecode.decode_uart(sp.codes(levels), 1_000_000, **kw)

    def test_bytes_8n1(self):
        packets = self.decode(sp.uart(b"Hello, bus\r\n", self.SPB))
        self.assertEqual(len(packets), 1)
        p = packets[0]
        self.assertEqual((p.protocol, p.title, p.data), ("UART", "UART", b"Hello, bus\r\n"))
        self.assertEqual(p.flags, (OK,) * 12)
        self.assertEqual(p.errors, ())
        self.assertIs(p.kind, PacketKind.PROTOCOL)
        self.assertIsNone(p.start_code)
        self.assertTrue(p.complete)
        self.assertIn("Hello, bus", p.summary)
        self.assertEqual(round(p.bit_rate), 115_200)

    def test_every_byte_has_its_place(self):
        levels = sp.uart(b"AB", 10, lead_bits=12)
        p = scopedecode.decode_uart(sp.codes(levels), 1_000_000, baud=100_000)[0]
        self.assertEqual(p.spans, ((120, 219), (220, 319)))                 # start bit .. stop bit, 10 bits of 10 samples
        self.assertEqual((p.start, p.end), (120, 319))

    def test_every_format(self):
        for fmt in scopedecode.UART_FORMATS:
            data = bytes([0x00, 0x7F, 0x55, 0x2A, 0x01]) if fmt[0] == "7" else bytes([0x00, 0xFF, 0x55, 0xAA, 0x81])
            levels = sp.uart(data, self.SPB, data_bits=int(fmt[0]), parity=fmt[1], stop_bits=int(fmt[2]))
            packets = self.decode(levels, fmt=fmt)
            self.assertEqual([(p.data, p.errors) for p in packets], [(data, ())], fmt)

    def test_unknown_format(self):
        with self.assertRaises(ValueError):
            self.decode(sp.uart(b"A", self.SPB), fmt="9N1")

    def test_parity_error(self):
        levels = sp.uart(b"\x10\x20\x30\x40", self.SPB, parity="E", bad_parity=(2,))
        p, = self.decode(levels, fmt="8E1")
        self.assertEqual(p.data, b"\x10\x20\x30\x40")
        self.assertEqual(p.flags, (OK, OK, ByteFlag.PARITY_ERROR, OK))
        self.assertEqual(p.errors, ("parity error",))

    def test_framing_error(self):
        levels = sp.uart(b"\x10\x20\x30\x40", self.SPB, bad_stop=(1,), gap_before={2: 6})
        p, = self.decode(levels)
        self.assertEqual(p.data, b"\x10\x20\x30\x40")
        self.assertEqual(p.flags, (OK, ByteFlag.FRAMING_ERROR, OK, OK))
        self.assertEqual(p.errors, ("framing error",))

    def test_inverted_line(self):
        levels = sp.uart(b"inverted", self.SPB, inverted=True)
        p, = self.decode(levels, inverted=True)
        self.assertEqual((p.data, p.errors), (b"inverted", ()))
        wrong = self.decode(levels)
        self.assertTrue(not wrong or any(q.errors for q in wrong) or wrong[0].data != b"inverted")

    def test_auto_baud(self):
        for baud in (9600, 115_200, 250_000):
            spb = 1_000_000 / baud
            p, = self.decode(sp.uart(b"The quick brown fox", spb), baud=None)
            self.assertEqual(p.data, b"The quick brown fox", baud)
            self.assertLess(abs(p.bit_rate - baud) / baud, 0.03, baud)

    def test_auto_baud_needs_edges(self):
        with self.assertRaises(NoBitRate):
            self.decode(sp.uart(b"\xFF", self.SPB), baud=None)

    def test_too_few_samples_per_bit_is_said(self):
        levels = sp.uart(b"fast", 2)
        with self.assertRaises(UnsupportedRate) as caught:
            scopedecode.decode_uart(sp.codes(levels), 1_000_000, baud=500_000)
        self.assertIn("2 samples per bit", str(caught.exception))
        with self.assertRaises(UnsupportedRate):
            scopedecode.decode_uart(sp.codes(levels), 1_000_000, baud=None)     # measured: 2 samples per bit

    def test_a_break_starts_a_packet(self):
        levels = sp.uart(b"\x01\x02", 10, break_bits=20, mab_bits=3)
        p, = scopedecode.decode_uart(sp.codes(levels), 1_000_000, baud=100_000)
        self.assertEqual(p.data, b"\x01\x02")
        self.assertEqual((p.break_us, p.mab_us), (200.0, 30.0))
        self.assertEqual(p.break_span, (120, 320))
        self.assertEqual(p.start, 120)

    def test_a_pause_starts_a_new_packet(self):
        levels = sp.uart(b"one" + b"two", self.SPB, gap_before={3: 60})
        self.assertEqual([p.data for p in self.decode(levels)], [b"one", b"two"])

    def test_record_that_ends_inside_a_byte(self):
        levels = sp.uart(b"cut", 10, tail_bits=0)[:-25]
        p, = scopedecode.decode_uart(sp.codes(levels), 1_000_000, baud=100_000)
        self.assertEqual((p.data, p.complete), (b"cu", False))

    def test_binary_data_is_shown_as_hex(self):
        p, = self.decode(sp.uart(bytes([0x02, 0x10, 0xFE, 0x80]), self.SPB))
        self.assertIn("02 10 FE 80", p.summary)

    def test_events_in_the_firmware_notation(self):
        level = sp.uart(b"\x41\x42", 10, break_bits=20, mab_bits=3, bad_stop=(1,))
        self.assertEqual(text(uart.events(level, 10 * 256)[0]), "BRK(20) MAB(12) 41 42!")


class Lin(unittest.TestCase):
    SPB = 1_000_000 / 19_200

    def decode(self, levels, **kw):
        return scopedecode.decode_lin(sp.codes(levels), 1_000_000, **kw)

    def test_frame(self):
        for baud in (19_200, None):
            p, = self.decode(sp.lin(0x12, [1, 2, 3, 4], self.SPB), baud=baud)
            self.assertEqual((p.protocol, p.title), ("LIN", "LIN"))
            self.assertEqual(p.data, bytes([0x55, sp.lin_pid(0x12), 1, 2, 3, 4, sp.lin_checksum([1, 2, 3, 4])]))
            self.assertEqual(p.errors, ())
            self.assertIn("ID 12", p.summary)
            self.assertIn("checksum ok (classic)", p.summary)
            self.assertLess(abs(p.break_us - 13e6 / 19_200), 60)
            self.assertLess(abs(p.bit_rate - 19_200) / 19_200, 0.03)

    def test_enhanced_checksum(self):
        p, = self.decode(sp.lin(0x2A, [0x10, 0x20], self.SPB, enhanced=True), baud=19_200)
        self.assertEqual(p.errors, ())
        self.assertIn("checksum ok (enhanced)", p.summary)

    def test_bad_checksum_and_bad_id_parity(self):
        p, = self.decode(sp.lin(0x12, [1, 2, 3, 4], self.SPB, bad_checksum=True), baud=19_200)
        self.assertEqual(p.errors, ("checksum bad",))
        p, = self.decode(sp.lin(0x12, [1, 2, 3, 4], self.SPB, bad_parity=True), baud=19_200)
        self.assertIn("ID parity bad", p.errors)

    def test_header_without_a_response(self):
        p, = self.decode(sp.lin(0x3C, [], self.SPB), baud=19_200)
        self.assertEqual(len(p.data), 2)
        self.assertIn("no response", p.summary)
        self.assertEqual(p.errors, ())

    def test_fields_name_the_parts(self):
        p, = self.decode(sp.lin(0x12, [1, 2, 3, 4], self.SPB), baud=19_200)
        self.assertEqual([f.text for f in p.fields], ["Break", "Sync", "ID 12", "Data, 4 bytes", "Checksum ok"])
        self.assertTrue(all(a.end <= b.start for a, b in zip(p.fields, p.fields[1:])))

    def test_too_slow_a_sample_rate(self):
        with self.assertRaises(UnsupportedRate):
            scopedecode.decode_lin(sp.codes(sp.lin(0x12, [1], 2)), 38_400, baud=19_200)


class I2c(unittest.TestCase):
    def decode(self, pair):
        return scopedecode.decode_i2c(sp.codes(pair[0]), sp.codes(pair[1]), 1_000_000)

    def test_write_with_a_nacked_byte(self):
        p, = self.decode(sp.i2c())
        self.assertEqual((p.protocol, p.title, p.data), ("I2C", "I2C write", bytes.fromhex("A01234")))
        self.assertEqual(p.flags, (OK, OK, NACK))
        self.assertEqual(p.errors, ("NACK",))
        self.assertIn("50", p.summary)
        self.assertTrue(p.complete)
        self.assertEqual(text(i2c.events(*sp.i2c())), "BRK(0) A0 12 34! MAB(0)")

    def test_spans_follow_the_clock(self):
        p, = self.decode(sp.i2c())
        self.assertEqual(len(p.spans), 3)
        self.assertEqual(p.spans[0][0], 40)                         # the first rising clock edge of the address byte
        self.assertTrue(all(b[0] > a[1] for a, b in zip(p.spans, p.spans[1:])))
        self.assertEqual([f.text for f in p.fields][:2], ["START", "write to 50"])
        self.assertEqual(p.fields[-1].text, "STOP")

    def test_repeated_start_and_a_read(self):
        pair = sp.i2c([((0xA0, False), (0x10, False)), ((0xA1, False), (0x55, False), (0x66, True))])
        self.assertEqual(text(i2c.events(*pair)), "BRK(0) A0 10 BRK(1) A1 55 66! MAB(0)")
        write, read = self.decode(pair)
        self.assertEqual((write.title, write.data, write.errors), ("I2C write", bytes.fromhex("A010"), ()))
        self.assertEqual((read.title, read.data), ("I2C read", bytes.fromhex("A15566")))
        self.assertEqual(read.flags, (OK, OK, NACK))
        self.assertEqual(read.errors, ())                           # the master ends a read with a NACK
        self.assertIn("repeated start", read.summary)

    def test_address_not_acknowledged(self):
        p, = self.decode(sp.i2c([((0x3C << 1, True),)]))
        self.assertEqual(p.errors, ("NACK",))
        self.assertIn("no answer", p.summary)

    def test_record_ends_before_the_stop(self):
        p, = self.decode(sp.i2c([((0xA0, False), (0x12, False))], stop=False))
        self.assertEqual((p.data, p.complete), (bytes.fromhex("A012"), False))

    def test_wires_swapped_gives_no_such_packet(self):
        scl, sda = sp.i2c()
        swapped = scopedecode.decode_i2c(sp.codes(sda), sp.codes(scl), 1_000_000)
        self.assertNotEqual([p.data for p in swapped], [bytes.fromhex("A01234")])


class Spi(unittest.TestCase):
    def decode(self, pair):
        return scopedecode.decode_spi(sp.codes(pair[0]), sp.codes(pair[1]), 1_000_000)

    def test_two_frames(self):
        first, second = self.decode(sp.spi())
        self.assertEqual((first.protocol, first.title, first.data), ("SPI", "SPI", bytes.fromhex("9F0000")))
        self.assertEqual(second.data, bytes.fromhex("EF4017"))
        self.assertEqual((first.errors, second.errors), ((), ()))
        self.assertEqual(text(spi.events(*sp.spi())), "BRK(0) 9F 00 00 BRK(0) EF 40 17")
        self.assertEqual(first.spans, ((35, 114), (115, 194), (195, 274)))      # 8 clocks of 10 samples each

    def test_partial_byte_at_a_gap(self):
        pair = sp.spi(((0x9F, (0b101, 3)), (0xEF,)))
        self.assertEqual(text(spi.events(*pair)), "BRK(0) 9F 05! BRK(0) EF")
        first, second = self.decode(pair)
        self.assertEqual((first.data, first.flags), (bytes.fromhex("9F05"), (OK, PARTIAL)))
        self.assertEqual(first.errors, ("partial byte",))
        self.assertEqual((second.data, second.errors), (b"\xEF", ()))

    def test_partial_byte_at_the_end_of_the_record_is_cut_off(self):
        p, = self.decode(sp.spi(((0x9F, (0b101, 3)),), tail=30))
        self.assertEqual((p.data, p.flags, p.errors, p.complete), (bytes.fromhex("9F05"), (OK, PARTIAL), (), False))
        p, = self.decode(sp.spi(((0x9F, (0b101, 3)),), tail=300))
        self.assertEqual((p.errors, p.complete), (("partial byte",), True))


class Can(unittest.TestCase):
    def decode(self, levels, **kw):
        kw.setdefault("bit_rate", 125_000)
        return scopedecode.decode_can(sp.codes(levels), 1_000_000, **kw)

    def test_standard_and_extended_frame(self):
        std, ext = self.decode(sp.can())
        self.assertEqual((std.protocol, std.title, std.data), ("CAN", "CAN", bytes.fromhex("012303112233")))
        self.assertEqual(std.errors, ())
        self.assertIn("ID 123", std.summary)
        self.assertIn("11 22 33", std.summary)
        self.assertEqual(ext.data, bytes.fromhex("18DAF11003021003"))
        self.assertIn("18DAF110", ext.summary)
        self.assertEqual(ext.errors, ())
        self.assertEqual(text(can.events(sp.can(), 8 * 256)),
                         "BRK(0) 01 23 03 11 22 33 MAB(3) BRK(1) 18 DA F1 10 03 02 10 03 MAB(3)")

    def test_fields_and_spans(self):
        std, _ = self.decode(sp.can())
        self.assertEqual([f.text for f in std.fields], ["ID 123", "DLC 3", "Data", "CRC ok", "ACK"])
        self.assertEqual(std.start, 160)                            # the first sample of the start of frame
        self.assertEqual(len(std.spans), 6)
        self.assertTrue(all(a[1] < b[0] for a, b in zip(std.spans, std.spans[1:])))
        self.assertTrue(all(std.start <= a and b <= std.end for a, b in std.spans))

    def test_auto_bit_rate(self):
        std, ext = self.decode(sp.can(), bit_rate=None)
        self.assertEqual((std.data, ext.data), (bytes.fromhex("012303112233"), bytes.fromhex("18DAF11003021003")))
        self.assertLess(abs(std.bit_rate - 125_000), 2500)

    def test_bad_crc(self):
        p, = self.decode(sp.can([sp.can_frame(0x123, [0x11, 0x22, 0x33], bad_crc=True)]))
        self.assertEqual(p.data, bytes.fromhex("012303112233"))
        self.assertEqual(p.errors, ("CRC bad",))
        self.assertEqual(text(can.events(sp.can([sp.can_frame(0x123, [0x11, 0x22, 0x33], bad_crc=True)]), 8 * 256)),
                         "BRK(0) 01 23 03 11 22 33 MAB(2)")

    def test_stuff_error(self):
        frames = [sp.can_frame(0x7FF, [0x00, 0x00], stuff_error=True), sp.can_frame(0x123, [0x11])]
        bad, good = self.decode(sp.can(frames, gap=10))
        self.assertEqual(bad.errors, ("stuff error",))
        self.assertEqual((good.data, good.errors), (bytes.fromhex("01230111"), ()))

    def test_no_ack_and_remote_frame(self):
        p, = self.decode(sp.can([sp.can_frame(0x321, [0x55], ack=False)]))
        self.assertEqual(p.errors, ("no ACK",))
        p, = self.decode(sp.can([sp.can_frame(0x321, [0, 0], rtr=True)]))
        self.assertEqual((p.data, p.errors), (bytes.fromhex("032102"), ()))
        self.assertIn("RTR", p.summary)

    def test_inverted_bus(self):
        std, ext = self.decode(sp.can(inverted=True), inverted=True)
        self.assertEqual(std.data, bytes.fromhex("012303112233"))
        self.assertEqual(self.decode(sp.can(inverted=True)), [])

    def test_too_few_samples_per_bit_is_said(self):
        with self.assertRaises(UnsupportedRate) as caught:
            self.decode(sp.can(spb=2), bit_rate=500_000)
        self.assertIn("2 samples per bit", str(caught.exception))

    def test_fractional_samples_per_bit(self):
        levels = sp.can(spb=1_000_000 / 83_333)
        std, ext = scopedecode.decode_can(sp.codes(levels), 1_000_000, bit_rate=83_333)
        self.assertEqual((std.data, ext.errors), (bytes.fromhex("012303112233"), ()))

    def test_record_that_ends_inside_a_frame(self):
        levels = sp.can([sp.can_frame(0x123, [0x11, 0x22, 0x33])])[:-200]
        p, = self.decode(levels)
        self.assertFalse(p.complete)
        self.assertEqual(p.errors, ())
        self.assertEqual(p.data[:3], bytes.fromhex("012303"))


class Ws2812(unittest.TestCase):
    def test_two_leds(self):
        p, = scopedecode.decode_ws2812(sp.codes(sp.ws2812()), 50_000_000)
        self.assertEqual((p.protocol, p.title, p.data), ("WS2812", "WS2812", bytes.fromhex("10FF0080017F")))
        self.assertEqual(p.errors, ())
        self.assertIn("2 LEDs", p.summary)
        self.assertIn("FF1000", p.summary)                          # red green blue of the first LED
        self.assertEqual(text(ws2812.events(sp.ws2812(), 50_000_000)), "BRK(0) 10 FF 00 80 01 7F")
        self.assertEqual(p.spans[0], (3000, 3495))                  # 8 bits of 62 samples at 50 MSa/s

    def test_reset_gap_starts_a_new_frame(self):
        levels = sp.ws2812(((1, 2, 3), (4, 5, 6, 7, 8, 9)))
        first, second = scopedecode.decode_ws2812(sp.codes(levels), 50_000_000)
        self.assertEqual((first.data, second.data), (bytes([1, 2, 3]), bytes([4, 5, 6, 7, 8, 9])))
        self.assertEqual(text(ws2812.events(levels, 50_000_000)), "BRK(0) 01 02 03 BRK(0) 04 05 06 07 08 09")

    def test_at_5_megasamples(self):
        p, = scopedecode.decode_ws2812(sp.codes(sp.ws2812(rate=5_000_000)), 5_000_000)
        self.assertEqual(p.data, bytes.fromhex("10FF0080017F"))

    def test_too_slow_a_sample_rate_is_said(self):
        with self.assertRaises(UnsupportedRate) as caught:
            scopedecode.decode_ws2812(sp.codes(sp.ws2812(rate=1_000_000)), 1_000_000)
        self.assertIn("5 MSa/s", str(caught.exception))


class Nec(unittest.TestCase):
    def test_frame_and_repeat_code(self):
        frame, repeat = scopedecode.decode_nec(sp.codes(sp.nec()), 100_000)
        self.assertEqual((frame.protocol, frame.title, frame.data), ("NEC", "NEC", bytes.fromhex("00FF45BA")))
        self.assertEqual(frame.errors, ())
        self.assertIn("address 00", frame.summary)
        self.assertIn("command 45", frame.summary)
        self.assertEqual((repeat.title, repeat.data, repeat.errors), ("NEC repeat", b"", ()))
        self.assertEqual(text(nec.events(sp.nec(), 100_000)), "BRK(0) 00 FF 45 BA BRK(1) 00")
        self.assertEqual(frame.start, 200)                          # the leader burst
        self.assertEqual(len(frame.spans), 4)
        self.assertGreater(repeat.end, repeat.start)

    def test_extended_address_and_bad_check_byte(self):
        p, = scopedecode.decode_nec(sp.codes(sp.nec(0x1234, 0x0C, repeats=0)), 100_000)
        self.assertIn("address 1234", p.summary)
        self.assertEqual(p.errors, ())
        p, = scopedecode.decode_nec(sp.codes(sp.nec(0x04, 0x0C, repeats=0, bad_check=True)), 100_000)
        self.assertEqual(p.errors, ("check byte bad",))

    def test_inverted(self):
        frame, repeat = scopedecode.decode_nec(sp.codes(1 - sp.nec()), 100_000, inverted=True)
        self.assertEqual(frame.data, bytes.fromhex("00FF45BA"))

    def test_too_slow_a_sample_rate_is_said(self):
        with self.assertRaises(UnsupportedRate):
            scopedecode.decode_nec(sp.codes(sp.nec(rate=2000)), 2000)

    def test_frame_cut_off_gives_nothing(self):
        self.assertEqual(scopedecode.decode_nec(sp.codes(sp.nec(repeats=0)[:5000]), 100_000), [])


class ByName(unittest.TestCase):
    def test_decode_protocol(self):
        pair = sp.i2c()
        self.assertEqual(scopedecode.decode_protocol("i2c", sp.codes(pair[0]), 1e6, second=sp.codes(pair[1])),
                         scopedecode.decode_i2c(sp.codes(pair[0]), sp.codes(pair[1]), 1e6))
        self.assertEqual([p.data for p in scopedecode.decode_protocol("can", sp.codes(sp.can()), 1e6, bit_rate=125000)],
                         [bytes.fromhex("012303112233"), bytes.fromhex("18DAF11003021003")])
        self.assertEqual(scopedecode.PROTOCOL_NAMES, ("uart", "lin", "i2c", "spi", "can", "ws2812", "nec"))
        with self.assertRaises(ValueError):
            scopedecode.decode_protocol("usb", sp.codes(sp.can()), 1e6)
        with self.assertRaises(ValueError):
            scopedecode.decode_protocol("spi", sp.codes(sp.can()), 1e6)          # needs both wires


GCC = shutil.which("gcc")


@unittest.skipUnless(GCC and os.path.isfile(os.path.join(FW, "test", "test_proto.c")), "needs gcc and fw/test/test_proto.c")
class AgreesWithTheFirmware(unittest.TestCase):
    """fw/proto.c, built for the PC, on the same signals: the same events."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix="scopedecode_fw_")
        cls.exe = os.path.join(cls.dir, "test_proto.exe")
        built = subprocess.run([GCC, "-O1", "-I", FW, os.path.join(FW, "test", "test_proto.c"),
                                os.path.join(FW, "proto.c"), os.path.join(FW, "decoder.c"), os.path.join(FW, "packets.c"),
                                "-o", cls.exe, "-lm"], capture_output=True, text=True)
        if built.returncode:
            shutil.rmtree(cls.dir, ignore_errors=True)
            raise unittest.SkipTest("fw/test/test_proto.c did not build: " + built.stderr[-300:])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    def firmware(self, name, codes, *args):
        path = os.path.join(self.dir, "signal.bin")
        np.asarray(codes, dtype=np.int8).tofile(path)
        out = subprocess.run([self.exe, name, path, *[str(a) for a in args]], capture_output=True, text=True, check=True)
        return out.stdout.splitlines()[0].split("events:", 1)[1].strip()

    def test_i2c(self):
        for pair in (sp.i2c(), sp.i2c([((0xA0, False), (0x10, False)), ((0xA1, False), (0x55, False), (0x66, True))]),
                     sp.i2c([((0x78, True),)]), sp.i2c([((0xA0, False), (0x12, False))], stop=False), sp.i2c(spb=4)):
            self.assertEqual(text(i2c.events(*pair)), self.firmware("i2c", sp.interleave(sp.codes(pair[0]), sp.codes(pair[1]))))

    def test_spi(self):
        for pair in (sp.spi(), sp.spi(((0x9F, (0b101, 3)), (0xEF,))), sp.spi(((0x9F, (0b101, 3)),)), sp.spi(half=2, gap=40)):
            self.assertEqual(text(spi.events(*pair)), self.firmware("spi", sp.interleave(sp.codes(pair[0]), sp.codes(pair[1]))))

    def test_can(self):
        cases = [(sp.can(), 8), (sp.can(spb=5), 5), (sp.can(spb=12.5), 12.5),
                 (sp.can([sp.can_frame(0x123, [0x11, 0x22, 0x33], bad_crc=True)]), 8),
                 (sp.can([sp.can_frame(0x7FF, [0, 0], stuff_error=True), sp.can_frame(0x123, [0x11])], gap=10), 8),
                 (sp.can([sp.can_frame(0x321, [0x55], ack=False), sp.can_frame(0x321, [0, 0], rtr=True)]), 8),
                 (sp.can([sp.can_frame(0x1ABCDEF0, list(range(8)), ext=True)]), 8)]
        for levels, spb in cases:
            self.assertEqual(text(can.events(levels, int(spb * 256))), self.firmware("can", sp.codes(levels), 1_000_000, spb))

    def test_ws2812(self):
        for levels in (sp.ws2812(), sp.ws2812(((1, 2, 3), (4, 5, 6, 7, 8, 9)))):
            self.assertEqual(text(ws2812.events(levels, 50_000_000)), self.firmware("ws2812", sp.codes(levels), 50_000_000))

    def test_nec(self):
        for levels in (sp.nec(), sp.nec(0x1234, 0x0C, repeats=3), sp.nec(repeats=0)[:5000]):
            self.assertEqual(text(nec.events(levels, 100_000)), self.firmware("ir", sp.codes(levels), 100_000))


if __name__ == "__main__":
    unittest.main()
