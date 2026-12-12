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
            self.decode(sp.uart(b"A", self.SPB), fmt="4N1")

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

    def test_a_sender_a_little_fast_at_four_samples_per_bit(self):
        """The stop bit is read from three samples; the next start bit may come one sample after them."""
        data = bytes(range(0x30, 0x40))
        p, = scopedecode.decode_uart(sp.codes(sp.uart(data, 4 / 1.012)), 1_000_000, baud=250_000)
        self.assertEqual((p.data, p.errors), (data, ()))

    def test_a_packet_that_ended_before_the_record_did_is_complete(self):
        levels = np.concatenate([sp.uart(b"AB", 10, tail_bits=40), np.zeros(5, dtype=np.uint8)])
        p, = scopedecode.decode_uart(sp.codes(levels), 1_000_000, baud=100_000)
        self.assertEqual((p.data, p.complete), (b"AB", True))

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

    def test_a_stuff_bit_right_after_the_crc(self):
        """Stuffing runs through the CRC's last bit: when the CRC ends in five equal bits, a stuff bit comes before
        the CRC delimiter. Taken for the delimiter, it put the ACK one bit late: "no ACK" on a good frame."""
        for ident, data, tail in ((0x015, [0x11, 0x22], "00000"), (0x02A, [0x11, 0x22], "11111"),
                                  (0x011, [0x11, 0x22], "10000"), (0x00F, [0x55], "01111"), (0x123, [0x11, 0x22, 0x33], None)):
            levels = sp.can([sp.can_frame(ident, data)])
            (frame,), _ = can.frames(levels, 8 * 256, 75)
            crc = format(frame.crc_rx, "015b")
            if tail:
                self.assertTrue(crc.endswith(tail), f"{ident:03X}: CRC {crc} is not the case this frame is here for")
            else:
                self.assertGreater(len(set(crc[-4:])), 1, f"{ident:03X}: CRC {crc}")      # the plain case
            p, = self.decode(levels)
            self.assertEqual((p.data[2:], p.errors), (bytes([len(data)] + data), ()), f"{ident:03X}, CRC {crc}")
            self.assertIn("ACK", [f.text for f in p.fields])
            self.assertTrue(text(can.events(levels, 8 * 256)).endswith("MAB(3)"), f"{ident:03X}")
        frame = sp.can_frame(0x02A, [0x11, 0x22])           # the same frame without its stuff bit: six equal bits
        p, = self.decode(sp.can([frame[:-11] + frame[-10:]]))
        self.assertEqual(p.errors, ("stuff error",))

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
        self.assertEqual(scopedecode.PROTOCOL_NAMES, ("uart", "modbus", "lin", "i2c", "spi", "can", "ws2812", "nec"))
        with self.assertRaises(ValueError):
            scopedecode.decode_protocol("usb", sp.codes(sp.can()), 1e6)
        with self.assertRaises(ValueError):
            scopedecode.decode_protocol("spi", sp.codes(sp.can()), 1e6)          # needs both wires


class UartSync(unittest.TestCase):
    """A record that starts in the middle of a stream can frame it wrongly: bytes are doubtful
    (ByteFlag.UNCERTAIN, no error) until a whole frame of idle line or a break has been seen."""
    UNSURE = ByteFlag.UNCERTAIN

    def decode(self, levels, **kw):
        kw.setdefault("baud", 100_000)
        return scopedecode.decode_uart(sp.codes(levels), 1_000_000, **kw)

    def test_a_stream_entered_in_the_middle_is_unsure(self):
        levels = sp.uart(b"Hello, bus", 10, lead_bits=0)[35:]       # in the 4th bit of the first byte
        p, = self.decode(levels)
        self.assertEqual(set(p.flags), {self.UNSURE})
        self.assertEqual(p.errors, ())
        self.assertIn("not in sync", p.summary)
        self.assertIn("no idle frame or break", dict(p.details)["Sync"])

    def test_a_frame_of_idle_line_brings_it_in_sync(self):
        levels = sp.uart(b"Hello, bus", 10, lead_bits=0, gap_before={5: 10})[35:]
        p, = self.decode(levels)
        self.assertEqual(p.data[-5:], b", bus")
        self.assertEqual(p.flags[-5:], (OK,) * 5)
        self.assertTrue(all(f is self.UNSURE for f in p.flags[:-5]))
        self.assertEqual(p.errors, ())
        short = sp.uart(b"Hello, bus", 10, lead_bits=0, gap_before={5: 8})[35:]       # with the stop bit 9: a byte FF
        self.assertEqual(set(self.decode(short)[0].flags), {self.UNSURE})

    def test_a_framing_error_before_the_sync_is_no_error(self):
        levels = sp.uart(bytes.fromhex("10203040"), 10, lead_bits=0, bad_stop=(1,), gap_before={2: 12})[15:]
        p, = self.decode(levels)
        self.assertEqual(p.errors, ())
        self.assertIs(p.flags[0], self.UNSURE)
        self.assertEqual(p.data[-2:], bytes.fromhex("3040"))
        self.assertEqual(p.flags[-2:], (OK, OK))

    def test_idle_line_at_the_start_is_in_sync(self):
        p, = self.decode(sp.uart(b"Hi", 10, lead_bits=10))
        self.assertEqual(p.flags, (OK, OK))
        p, = self.decode(sp.uart(b"Hi", 10, lead_bits=8))           # less than a frame of 10 bits
        self.assertEqual(p.flags, (self.UNSURE, self.UNSURE))

    def test_a_break_brings_it_in_sync(self):
        p, = self.decode(sp.uart(bytes.fromhex("0102"), 10, lead_bits=0, break_bits=20, mab_bits=3))
        self.assertEqual((p.data, p.flags), (bytes.fromhex("0102"), (OK, OK)))

    def test_lin_before_its_first_break(self):
        levels = np.concatenate([sp.uart(b"AB", 1e6 / 19_200, lead_bits=0, tail_bits=30)[20:],
                                 sp.lin(0x12, [1, 2], 1e6 / 19_200)])
        first, frame = scopedecode.decode_lin(sp.codes(levels), 1_000_000, baud=19_200)
        self.assertTrue(all(f is ByteFlag.UNCERTAIN for f in first.flags))
        self.assertEqual(frame.flags, (OK,) * len(frame.data))

    def test_events_mark_the_bytes(self):
        found, _ = uart.events(sp.uart(b"AB", 10, lead_bits=0)[35:], 10 * 256)
        self.assertTrue(all("?" in e.flags for e in found))
        self.assertEqual(uart.events(sp.uart(b"AB", 10), 10 * 256)[0][0].flags, "")


class MoreFormats(unittest.TestCase):
    """UART with 5 to 9 data bits, mark and space parity, MSB first; SPI modes 1-3, LSB first and
    words of 4 to 16 bits; I2C with 10-bit addresses."""

    def uart(self, data, fmt, msb_first=False, bad_parity=()):
        levels = sp.uart(data, 10, data_bits=int(fmt[0]), parity=fmt[1], stop_bits=int(fmt[2]), lead_bits=14,
                         msb_first=msb_first, bad_parity=bad_parity)
        return scopedecode.decode_uart(sp.codes(levels), 1_000_000, baud=100_000, fmt=fmt, msb_first=msb_first)

    def test_every_uart_format(self):
        self.assertEqual(len(uart.ALL_FORMATS), 50)
        self.assertEqual(uart.ALL_FORMATS[:6], uart.FORMATS)            # the scope's six first
        for fmt in uart.ALL_FORMATS:
            top = (1 << int(fmt[0])) - 1
            data = [0, top, 0x55 & top, 0x2A & top, 1]
            p, = self.uart(data, fmt)
            self.assertEqual((p.errors, list(p.words or p.data)), ((), data), fmt)

    def test_nine_data_bits_are_words(self):
        p, = self.uart([0x1A5, 0x0FF, 0x100], "9N1")
        self.assertEqual(p.words, (0x1A5, 0x0FF, 0x100))
        self.assertEqual(p.data, bytes([0xA5, 0xFF, 0x00]))             # the low eight bits, one per word
        self.assertEqual(p.summary, "3 words: 1A5 0FF 100")
        p, = self.uart(b"ok", "8N1")
        self.assertEqual(p.words, ())

    def test_mark_and_space_parity(self):
        p, = self.uart(bytes.fromhex("010203"), "8M1", bad_parity=(1,))
        self.assertEqual((p.errors, p.flags[1]), (("parity error",), ByteFlag.PARITY_ERROR))
        p, = self.uart(bytes.fromhex("010203"), "7S2", bad_parity=(0,))
        self.assertEqual(p.flags[0], ByteFlag.PARITY_ERROR)

    def test_msb_first(self):
        p, = self.uart(bytes.fromhex("018035"), "8N1", msb_first=True)
        self.assertEqual(p.data, bytes.fromhex("018035"))
        self.assertIn("MSB first", dict(p.details)["Format"])
        p, = scopedecode.decode_uart(sp.codes(sp.uart(bytes.fromhex("018035"), 10, msb_first=True)), 1_000_000, baud=100_000)
        self.assertEqual(p.data, bytes.fromhex("8001AC"))                     # read LSB first: each byte turned round

    def test_formats_that_do_not_exist(self):
        for fmt in ("4N1", "8N3", "8X1", "10N1", "8n1"):
            with self.assertRaises(ValueError, msg=fmt):
                uart.parse_format(fmt)
        self.assertEqual(uart.parse_format("9S2"), (9, "S", 2))

    def test_spi_modes(self):
        frames = ((0x9F, 0x00, 0x5A), (0xEF, 0x40, 0x17))
        for mode in range(4):
            clock, mosi = sp.spi(frames, mode=mode)
            packets = scopedecode.decode_spi(sp.codes(clock), sp.codes(mosi), 1_000_000, mode=mode)
            self.assertEqual([p.data for p in packets], [bytes(f) for f in frames], mode)
            self.assertEqual([p.errors for p in packets], [(), ()], mode)
            self.assertTrue(dict(packets[0].details)["Mode"].startswith(f"{mode}: "), mode)
        clock, mosi = sp.spi(frames, mode=1)
        self.assertNotEqual([p.data for p in scopedecode.decode_spi(sp.codes(clock), sp.codes(mosi), 1_000_000)],
                            [bytes(f) for f in frames])

    def test_spi_lsb_first_and_word_sizes(self):
        clock, mosi = sp.spi(((0x01, 0x80, 0x35),), msb_first=False)
        p, = scopedecode.decode_spi(sp.codes(clock), sp.codes(mosi), 1_000_000, msb_first=False)
        self.assertEqual(p.data, bytes.fromhex("018035"))
        for bits, words in ((4, (0x9, 0xF, 0x0)), (12, (0xABC, 0x123)), (16, (0xBEEF, 0x0001))):
            clock, mosi = sp.spi((words,), bits=bits)
            p, = scopedecode.decode_spi(sp.codes(clock), sp.codes(mosi), 1_000_000, bits=bits)
            self.assertEqual((p.words or tuple(p.data), p.errors), (words, ()), bits)
            self.assertEqual(len(p.spans), len(words))
        p, = scopedecode.decode_spi(*map(sp.codes, sp.spi(((0xABC, 0x123),), bits=12)), 1_000_000, bits=12)
        self.assertEqual(p.summary, "2 words: ABC 123")
        with self.assertRaises(ValueError):
            scopedecode.decode_spi(*map(sp.codes, sp.spi()), 1_000_000, bits=17)
        with self.assertRaises(ValueError):
            scopedecode.decode_spi(*map(sp.codes, sp.spi()), 1_000_000, mode=4)

    def test_spi_partial_word(self):
        first, second = scopedecode.decode_spi(*map(sp.codes, sp.spi(((0xABC, (0b101, 3)), (0x123,)), bits=12)),
                                               1_000_000, bits=12)
        self.assertEqual((first.words, first.flags, first.errors), ((0xABC, 0b101), (OK, PARTIAL), ("partial word",)))

    def test_i2c_ten_bit_address(self):
        address = 0x2A5
        first = 0xF0 | (address >> 8) << 1                              # 11110 A9 A8, then R/W
        pair = sp.i2c([((first, False), (address & 0xFF, False), (0x12, False), (0x34, False))])
        p, = scopedecode.decode_i2c(sp.codes(pair[0]), sp.codes(pair[1]), 1_000_000)
        self.assertEqual((p.title, p.data, p.errors), ("I2C write", bytes([0xF4, 0xA5, 0x12, 0x34]), ()))
        self.assertEqual(p.summary, "write to 2A5 (10 bit) · 12 34")
        self.assertEqual([f.text for f in p.fields], ["START", "write to 2A5 (10 bit)", "Data, 2 bytes", "STOP"])
        self.assertEqual(dict(p.details)["Address"], "2A5 (10 bit), write, sent as F4 A5")

    def test_i2c_ten_bit_read(self):
        pair = sp.i2c([((0xF4, False), (0xA5, False)), ((0xF5, False), (0xDE, False), (0xAD, True))])
        write, read = scopedecode.decode_i2c(sp.codes(pair[0]), sp.codes(pair[1]), 1_000_000)
        self.assertEqual(write.summary, "write to 2A5 (10 bit)")
        self.assertEqual((read.title, read.errors), ("I2C read", ()))
        self.assertEqual(read.summary, "read from 2A5 (10 bit) (repeated start) · DE AD")
        alone = sp.i2c([((0xF5, False), (0xDE, True))])
        p, = scopedecode.decode_i2c(sp.codes(alone[0]), sp.codes(alone[1]), 1_000_000)
        self.assertEqual(p.summary, "read from 2xx (10 bit, low byte not in this transfer) · DE")

    def test_i2c_ten_bit_address_not_acknowledged(self):
        pair = sp.i2c([((0xF4, False), (0xA5, True))])
        p, = scopedecode.decode_i2c(sp.codes(pair[0]), sp.codes(pair[1]), 1_000_000)
        self.assertEqual(p.errors, ("NACK",))
        self.assertEqual(p.summary, "write to 2A5 (10 bit) · no answer")


class CanSamplePointAndFlags(unittest.TestCase):
    """CAN read at 75 % of the bit (or where it is set), and the error and overload frames: a flag of
    six dominant bits or more (stuffing never allows six) and its delimiter of eight recessive."""
    FRAME = sp.can_frame(0x123, [0x11, 0x22, 0x33])

    def decode(self, levels, **kw):
        kw.setdefault("bit_rate", 125_000)
        return scopedecode.decode_can(sp.codes(levels), 1_000_000, **kw)

    def test_a_bus_slow_to_let_go_is_read_at_75_percent(self):
        levels = sp.can(spb=8, slow_rise=0.6)                       # recessive arrives 60 % into the bit
        std, ext = self.decode(levels)
        self.assertEqual((std.data, std.errors), (bytes.fromhex("012303112233"), ()))
        self.assertEqual(ext.errors, ())
        self.assertIn("75 %", dict(std.details)["Sample point"])
        at_half = self.decode(levels, sample_point=50)
        self.assertNotEqual([(p.data, p.errors) for p in at_half], [(std.data, ()), (ext.data, ())])
        self.assertEqual([p.errors for p in self.decode(sp.can(spb=8), sample_point=87.5)], [(), ()])
        with self.assertRaises(ValueError):
            self.decode(levels, sample_point=95)

    def test_an_error_frame_inside_a_frame(self):
        frames = [sp.can_broken(self.FRAME, 30), sp.can_frame(0x321, [0x55])]
        broken, flag, good = self.decode(sp.can(frames, gap=3))
        self.assertEqual(broken.errors, ("stuff error",))
        self.assertEqual((flag.title, flag.errors, flag.data), ("CAN error frame", ("error frame",), b""))
        self.assertTrue(flag.summary.startswith("error flag: 8 bits dominant"), flag.summary)     # 2 of the frame's, 6
        self.assertEqual([f.text for f in flag.fields], ["Error flag", "Delimiter"])
        self.assertGreater(flag.start, broken.start)
        self.assertEqual((good.data, good.errors), (bytes.fromhex("03210155"), ()))

    def test_an_error_flag_in_the_end_of_frame(self):
        frames = [sp.can_broken(sp.can_frame(0x123, [0x11], bad_crc=True), -7), sp.can_frame(0x321, [0x55])]
        bad, flag, good = self.decode(sp.can(frames, gap=3))
        self.assertEqual(bad.errors, ("CRC bad",))
        self.assertEqual((flag.title, flag.errors), ("CAN error frame", ("error frame",)))
        self.assertIn("end of frame of packet 1", dict(flag.details)["Where"])

    def test_an_ack_error(self):
        """Nobody acknowledged: the sender's error flag starts in the ACK delimiter."""
        frames = [sp.can_broken(sp.can_frame(0x123, [0x11], ack=False), -8), sp.can_frame(0x321, [0x55])]
        unanswered, flag, good = self.decode(sp.can(frames, gap=3))
        self.assertEqual(unanswered.errors, ("no ACK",))
        self.assertEqual((flag.title, flag.errors), ("CAN error frame", ("error frame",)))
        self.assertIn("nobody acknowledged", dict(flag.details)["Where"])

    def test_a_record_that_ends_in_a_dominant_stretch(self):
        levels = np.concatenate([sp.can(spb=8), np.zeros(56, dtype=np.uint8)])
        found = self.decode(levels)
        self.assertEqual([p.title for p in found], ["CAN", "CAN", "CAN error frame"])     # not a frame "ID 000"
        self.assertFalse(found[-1].complete)
        self.assertIn("the record ends in it", found[-1].summary)

    def test_an_overload_frame(self):
        frames = [self.FRAME, sp.ERROR_FLAG, sp.can_frame(0x321, [0x55])]
        first, overload, second = self.decode(sp.can(frames, gap=0))
        self.assertEqual((first.errors, second.errors), ((), ()))
        self.assertEqual((overload.title, overload.errors), ("CAN overload frame", ()))
        self.assertTrue(overload.summary.startswith("overload flag: 6 bits dominant"), overload.summary)
        self.assertEqual([f.text for f in overload.fields], ["Overload flag", "Delimiter"])

    def test_a_line_held_dominant_is_no_flag(self):
        levels = np.concatenate([np.ones(200, dtype=np.uint8), np.zeros(200, dtype=np.uint8), sp.can(spb=8)])
        found = self.decode(levels)                                 # 25 bits dominant: a broken frame, not a flag
        self.assertEqual([(p.title, p.errors) for p in found], [("CAN", ("stuff error",)), ("CAN", ()), ("CAN", ())])
        self.assertEqual(self.decode(sp.can(inverted=True)), [])


class Ws2812ResetAndDoubt(unittest.TestCase):
    def test_the_reset_is_50_us(self):
        frames = ((1, 2, 3), (4, 5, 6))
        joined, = scopedecode.decode_ws2812(sp.codes(sp.ws2812(frames, reset_us=30.0)), 50_000_000)
        self.assertEqual(joined.data, bytes(range(1, 7)))
        two = scopedecode.decode_ws2812(sp.codes(sp.ws2812(frames, reset_us=55.0)), 50_000_000)
        self.assertEqual([p.data for p in two], [bytes([1, 2, 3]), bytes([4, 5, 6])])
        self.assertEqual(ws2812.RESET_SECONDS, 50e-6)

    def test_a_frame_cut_by_the_record(self):
        levels = sp.ws2812(((0x01, 0x80, 0x7F, 0x22, 0x11, 0x33),), reset_us=60.0)
        start = 3000 + 62 * 4 + 10                                  # inside the first byte
        first, = scopedecode.decode_ws2812(sp.codes(levels[start:]), 50_000_000)
        self.assertFalse(first.complete)
        self.assertTrue(first.summary.startswith("the record starts inside a frame"), first.summary)
        whole, = scopedecode.decode_ws2812(sp.codes(levels), 50_000_000)
        self.assertTrue(whole.complete)
        end = 3000 + 62 * 8 * 5 + 10                                # inside the sixth byte
        last, = scopedecode.decode_ws2812(sp.codes(levels[:end]), 50_000_000)
        self.assertFalse(last.complete)
        self.assertIn("the record ends inside the frame", last.summary)

    def test_a_pulse_between_a_0_and_a_1_is_unsure(self):
        levels = sp.ws2812(((0x10, 0xFF, 0x00, 0x80, 0x01, 0x7F),), odd={(0, 4, 3): 0.6})
        p, = scopedecode.decode_ws2812(sp.codes(levels), 50_000_000)
        self.assertEqual(p.errors, ())
        self.assertEqual(p.flags, (OK,) * 4 + (ByteFlag.UNCERTAIN, OK))
        self.assertIn("11807F?", p.summary)                         # 0.6 µs reads as a 1: 01 became 11
        self.assertIn("1 bit unsure", p.summary)
        self.assertIn("0.55", dict(p.details)["Unsure bits"])
        for high in (0.5, 0.7):                                     # outside the band: decided, and sure
            p, = scopedecode.decode_ws2812(sp.codes(sp.ws2812(((0x10,),), odd={(0, 0, 0): high})), 50_000_000)
            self.assertEqual((p.flags, p.data[0] >> 7), ((OK,), int(high > 0.6)))


class AutobaudHarmonics(unittest.TestCase):
    """baud=None: the bit time is measured from the shortest common pulse, which is two or three bits
    long when the data has few single bits. Half and a third of it are tried as well."""
    RATE = 1_000_000

    def decode(self, data, baud, **kw):
        return scopedecode.decode_uart(sp.codes(sp.uart(data, self.RATE / baud, **kw)), self.RATE)

    def test_a_bit_time_twice_too_long_is_caught(self):
        data = bytes([0xE6] * 6 + [0x00] + [0xE6] * 6 + [0x00] + [0xE6] * 5)       # runs of 2, 4 and 9 bits
        line = uart.Line(sp.codes(sp.uart(data, self.RATE / 19_200)), self.RATE, None, False, False)
        self.assertLess(abs(self.RATE / line.spb - 9600), 100)          # what the pulses alone say
        p, = self.decode(data, 19_200)
        self.assertEqual((p.data, p.errors), (data, ()))
        self.assertLess(abs(p.bit_rate - 19_200), 200)
        self.assertEqual(p.other_rates, ())

    def test_a_bit_time_three_times_too_long_is_caught(self):
        data = bytes([0x1C] * 6 + [0x1F] + [0x1C] * 6 + [0x1F] + [0x1C] * 5)       # runs of 3 bits, and one of 1
        p, = self.decode(data, 9600, gap_before={k: 2 for k in range(len(data))})
        self.assertEqual((p.data, p.errors, p.other_rates), (data, (), ()))
        self.assertLess(abs(p.bit_rate - 9600), 100)

    def test_two_clean_readings_make_the_rate_unsure(self):
        """20 x E6 back to back at 19200 bit/s is, bit for bit, 10 x AD at 9600: both read cleanly."""
        p, = self.decode(bytes([0xE6] * 20), 19_200)
        self.assertEqual(p.errors, ())
        self.assertLess(abs(p.bit_rate - 9600), 100)                    # the measured bit time stays
        self.assertEqual(len(p.other_rates), 2)
        self.assertLess(abs(p.other_rates[0] - 19_200), 200)
        self.assertIn("unsure", dict(p.details)["Bit rate"])
        self.assertIn("19,2", dict(p.details)["Bit rate"])

    def test_a_measured_bit_time_that_is_right_stays(self):
        data = bytes([0xE6] * 6 + [0x00, 0xFF] + [0xE6] * 6 + [0x00, 0xFF] + [0xE6] * 5)
        p, = self.decode(data, 19_200)
        self.assertEqual((p.data, p.errors), (data, ()))
        self.assertLess(abs(p.bit_rate - 19_200), 200)

    def test_plain_text_is_not_unsure(self):
        for baud in (9600, 115_200):
            p, = self.decode(b"The quick brown fox", baud)
            self.assertEqual(p.other_rates, (), baud)
            self.assertNotIn("Bit rate", dict(p.details))

    def test_a_baud_that_is_set_is_taken(self):
        p, = scopedecode.decode_uart(sp.codes(sp.uart(bytes([0xE6] * 20), self.RATE / 19_200)), self.RATE, baud=19_200)
        self.assertEqual((p.data, p.other_rates), (bytes([0xE6] * 20), ()))

    def test_lin_has_it_too(self):
        levels = sp.lin(0x12, [0xE6] * 6 + [0x00] + [0xE6], self.RATE / 19_200)
        p, = scopedecode.decode_lin(sp.codes(levels), self.RATE)
        self.assertEqual(p.errors, ())
        self.assertLess(abs(p.bit_rate - 19_200), 200)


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
