"""scopedecode.decode(), the one entry point: which decoder it picks, what it refuses, and what a
packet says - on made-up signals with known content and on the live-bus captures."""
import re
import time
import unittest

import numpy as np

import decode_data as dd
import scopedecode
from scopedecode import (BadSamples, ByteFlag, DecodeError, NoLevels, PacketKind, UnsupportedRate, decode,
                         decoder_for)

RATE = {4: 1_000_000, 5: 1_250_000, 2: 500_000, 1: 250_000}       # samples per bit -> samples per second


def rdm_message(dest, src, tn, port, cc, pid, pd=b"", sub=0, count=0):
    body = bytes([0xCC, 0x01, 24 + len(pd)]) + bytes.fromhex(dest) + bytes.fromhex(src) + bytes(
        [tn, port, count, sub >> 8, sub & 0xFF, cc, pid >> 8, pid & 0xFF, len(pd)]) + bytes(pd)
    return body + sum(body).to_bytes(2, "big")


def line(message, spb, before=20, after=40):
    """A quiet line carrying one packet: `before` bits of mark, break, mark after break, the bytes."""
    return dd.uart([("mark", before)] + dd.packet(message[0], message[1:]) + [("mark", after)], spb)


class WhichDecoder(unittest.TestCase):
    def test_from_the_samples_per_bit(self):
        self.assertEqual(scopedecode.BIT_RATE, 250_000)
        for rate, expected in ((250e3, ("mid1", 1)), (500e3, ("amp2", 2)), (1e6, ("reference", 4)),
                               (1.25e6, ("reference", 5)), (2.5e6, ("reference", 10)), (5e6, ("reference", 20)),
                               (125e6, ("reference", 500)), (1e9, ("reference", 4000)), (1_000_000, ("reference", 4)),
                               (250_000.2, ("mid1", 1)), (499_900, ("amp2", 2)), (1_000_900.0, ("reference", 4))):
            self.assertEqual(decoder_for(rate), expected, rate)

    def test_every_sample_rate_of_the_scope_from_1_msa_up_is_a_whole_number_per_bit(self):
        for rate in (1e9, 500e6, 250e6, 125e6, 100e6, 62.5e6, 50e6, 25e6, 12.5e6, 10e6, 5e6, 2.5e6, 1.25e6, 1e6):
            name, spb = decoder_for(rate)
            self.assertEqual((name, spb), ("reference", rate / 250e3), rate)

    def test_rates_no_decoder_can_take_honestly(self):
        """Not about 1, about 2 or a whole number from 4 up: an error, never the nearest decoder."""
        for rate in (125e3, 100e3, 50e3, 1.0, 375e3, 625e3, 750e3, 875e3, 900e3, 1.1e6, 1.125e6, 1.4e6, 251e3, 249e3,
                     498e3, 505e3, 1.002e6, 0.998e6, 0, 0.0, -250e3, float("nan"), float("inf")):
            with self.assertRaises(UnsupportedRate, msg=repr(rate)):
                decoder_for(rate)
            with self.assertRaises(UnsupportedRate, msg=repr(rate)):
                decode(line(bytes(8), 4), rate)
        for rate in (None, "1M", "250000", True, [1e6], 1e6 + 0j):
            with self.assertRaises(UnsupportedRate, msg=repr(rate)):
                decoder_for(rate)
        self.assertTrue(issubclass(UnsupportedRate, DecodeError) and issubclass(DecodeError, ValueError))


class Refusals(unittest.TestCase):
    def test_no_two_levels(self):
        rng = np.random.default_rng(1)
        for x in (np.zeros(8000, dtype=np.int8), np.full(8000, 100, dtype=np.int8),
                  rng.integers(-1, 2, 8000).astype(np.int8)):                   # a flat line with noise
            for rate in RATE.values():
                with self.assertRaises(NoLevels):
                    decode(x, rate)
        self.assertTrue(issubclass(NoLevels, DecodeError))

    def test_samples_must_be_a_row_of_8_bit_codes(self):
        good = line(bytes(8), 4)
        for bad in (good.astype(np.float64), good.astype(np.float32) / 25, good.reshape(2, -1), np.int8(5),
                    good.astype(np.int16) * 4, good.view(np.uint8), good.astype(bool), np.zeros(0, dtype=np.int8),
                    None, "samples", good.tobytes(), [0.5, 1.5], np.array(["a", "b"])):
            with self.assertRaises(BadSamples, msg=repr(bad)[:60]):
                decode(bad, 1_000_000)
        self.assertTrue(issubclass(BadSamples, DecodeError))

    def test_other_ways_to_hand_over_the_same_codes(self):
        good = line(bytes(range(8)), 4)
        expected = decode(good, 1_000_000)
        self.assertEqual(len(expected), 1)
        for same in (good.astype(np.int64), good.astype(np.int16), good.tolist(), np.frombuffer(good.tobytes(), np.int8),
                     good[::-1][::-1], np.ascontiguousarray(good)):
            self.assertEqual(decode(same, 1_000_000), expected)

    def test_the_callers_array_is_left_alone(self):
        x = line(bytes(range(8)), 2)
        before = x.copy()
        decode(x, 500_000)
        decode(x, 500_000, inverted=True)
        self.assertTrue(np.array_equal(x, before))


class OnePacket(unittest.TestCase):
    """A made-up quiet line with one packet, at 5, 4, 2 and 1 samples per bit."""

    def test_dmx(self):
        data = bytes([0]) + bytes(range(1, 25))
        for spb, rate in RATE.items():
            (p,) = decode(line(data, spb), rate)
            self.assertIs(p.kind, PacketKind.DMX, spb)
            self.assertEqual((p.start_code, p.data), (0, data), spb)
            self.assertEqual(p.start, 20 * spb, spb)                           # the first sample of the break
            self.assertEqual((p.break_us, p.mab_us), (100.0, 12.0), spb)       # 25 bits and 3 bits
            self.assertEqual(p.flags, (ByteFlag.OK,) * 25, spb)
            self.assertTrue(p.complete, spb)
            self.assertIsNone(p.rdm, spb)

    def test_another_start_code(self):
        for spb, rate in RATE.items():
            (p,) = decode(line(b"\x17hello", spb), rate)
            self.assertIs(p.kind, PacketKind.OTHER, spb)
            self.assertEqual((p.start_code, p.data), (0x17, b"\x17hello"), spb)
            self.assertIsNone(p.rdm, spb)

    def test_rdm_header_and_checksum(self):
        message = rdm_message("7FF100000101", "7FF200000045", 0x92, 1, 0x20, 0xAFFF, bytes.fromhex("120408241801"))
        self.assertEqual(len(message), 32)
        for spb, rate in RATE.items():
            (p,) = decode(line(message, spb), rate)
            self.assertIs(p.kind, PacketKind.RDM, spb)
            self.assertEqual((p.start_code, p.data, p.complete), (0xCC, message, True), spb)
            h = p.rdm
            self.assertEqual((h.sub_start, h.message_length), (1, 30), spb)
            self.assertEqual((h.destination, h.source), ("7FF1:00000101", "7FF2:00000045"), spb)
            self.assertEqual((h.transaction, h.port_or_response, h.message_count, h.sub_device), (0x92, 1, 0, 0), spb)
            self.assertEqual((h.command_class, h.command, h.pid), (0x20, "GET", 0xAFFF), spb)
            self.assertEqual((h.parameter_length, h.parameter_data), (6, bytes.fromhex("120408241801")), spb)
            self.assertIs(h.checksum_ok, True, spb)

    def test_rdm_command_classes(self):
        for cc, name in ((0x10, "DISC"), (0x11, "DISC_RESP"), (0x20, "GET"), (0x21, "GET_RESP"), (0x30, "SET"),
                         (0x31, "SET_RESP"), (0x99, None)):
            message = rdm_message("FFFFFFFFFFFF", "7FF200000045", 1, 1, cc, 0x0001, sub=0x0102, count=3)
            (p,) = decode(line(message, 4), 1_000_000)
            self.assertEqual((p.rdm.command_class, p.rdm.command), (cc, name))
            self.assertEqual((p.rdm.sub_device, p.rdm.message_count, p.rdm.destination), (0x0102, 3, "FFFF:FFFFFFFF"))
            self.assertIs(p.rdm.checksum_ok, True)

    def test_rdm_wrong_checksum(self):
        message = bytearray(rdm_message("7FF100000101", "7FF200000045", 7, 1, 0x20, 0x0060))
        message[15] ^= 0x10                                                    # the transaction number, misread
        for spb, rate in RATE.items():
            (p,) = decode(line(bytes(message), spb), rate)
            self.assertIs(p.rdm.checksum_ok, False, spb)
            self.assertTrue(p.complete, spb)
            self.assertEqual(p.rdm.transaction, 0x17, spb)

    def test_rdm_cut_off_by_the_end_of_the_record(self):
        message = rdm_message("7FF100000101", "7FF200000045", 7, 1, 0x21, 0x0060, bytes(range(40)))
        for spb, rate in RATE.items():
            whole = line(message, spb, after=0)
            for bytes_kept in (60, 30, 24):
                (p,) = decode(whole[:(20 + 25 + 3 + 11 * bytes_kept) * spb + spb // 2], rate)
                self.assertEqual(p.data, message[:bytes_kept], (spb, bytes_kept))
                self.assertFalse(p.complete, (spb, bytes_kept))
                self.assertIsNone(p.rdm.checksum_ok, (spb, bytes_kept))
                self.assertEqual((p.rdm.command, p.rdm.pid, p.rdm.parameter_length), ("GET_RESP", 0x0060, 40))
                self.assertEqual(p.rdm.parameter_data, bytes(range(bytes_kept - 24)), (spb, bytes_kept))
            (p,) = decode(whole[:(20 + 25 + 3 + 11 * 10) * spb + spb // 2], rate)      # not even the header
            self.assertEqual((p.kind, p.data, p.complete, p.rdm), (PacketKind.RDM, message[:10], False, None), spb)

    def test_rdm_shorter_than_its_length_byte_says_is_not_complete_wherever_it_is(self):
        message = rdm_message("7FF100000101", "7FF200000045", 7, 1, 0x20, 0x0060, bytes(4))
        items = [("mark", 20)] + dd.packet(0xCC, message[1:20]) + [("mark", 50)] + dd.packet(0, [1, 2, 3]) + [("mark", 40)]
        first, second = decode(dd.uart(items, 4), 1_000_000)
        self.assertEqual((first.kind, len(first.data), first.complete, first.rdm), (PacketKind.RDM, 20, False, None))
        self.assertEqual((second.kind, second.data, second.complete), (PacketKind.DMX, bytes([0, 1, 2, 3]), True))


class RecordEdges(unittest.TestCase):
    def test_a_packet_running_into_the_end_of_the_record_is_not_complete(self):
        data = bytes(range(40))
        for spb, rate in RATE.items():
            whole = line(data, spb, after=0)
            self.assertEqual(len(whole), (20 + 25 + 3 + 11 * 40) * spb)
            for cut_bits in (0, 3, 11, 30, 115):                               # the record ends this much earlier
                (p,) = decode(whole[:len(whole) - cut_bits * spb], rate)
                self.assertFalse(p.complete, (spb, cut_bits))
                self.assertEqual(p.data, data[:len(p.data)], (spb, cut_bits))
                self.assertGreaterEqual(len(p.data), 40 - cut_bits // 11 - 2, (spb, cut_bits))
                self.assertEqual(p.kind, PacketKind.DMX)

    def test_a_quiet_line_after_the_last_byte_makes_it_complete(self):
        data = bytes(range(12))
        for spb, rate in RATE.items():
            for after, complete in ((0, False), (5, False), (10, False), (13, True), (40, True), (400, True)):
                (p,) = decode(line(data, spb, after=after), rate)
                self.assertEqual((p.data, p.complete), (data, complete), (spb, after))

    def test_a_break_after_the_last_byte_makes_it_complete(self):
        for spb, rate in RATE.items():
            items = [("mark", 20)] + dd.packet(0, range(1, 12)) + [("mark", 2), ("break", 30), ("mark", 2)]
            packets = decode(dd.uart(items, spb), rate)
            self.assertEqual([(p.data, p.complete) for p in packets], [(bytes(range(12)), True)], spb)

    def test_a_slot_starting_after_a_gap_and_cut_off_says_the_packet_went_on(self):
        for spb, rate in RATE.items():
            items = [("mark", 20)] + dd.packet(0, range(1, 12)) + [("mark", 30), ("byte", 0x55)]
            x = dd.uart(items, spb)
            (p,) = decode(x[:len(x) - 6 * spb], rate)                           # the record ends inside that slot
            self.assertEqual((p.data, p.complete), (bytes(range(12)), False), spb)
            (p,) = decode(np.concatenate([x, dd.uart([("mark", 30)], spb)]), rate)
            self.assertEqual((p.data, p.complete), (bytes(range(12)) + b"\x55", True), spb)

    def test_a_record_that_starts_inside_a_packet(self):
        """Bytes with no break in front are no packet with a start code: their kind says so."""
        for spb, rate in RATE.items():
            items = ([("mark", 12)] + [("byte", v) for v in (0, 0xCC, 7, 8)] + [("mark", 3)]
                     + dd.packet(0, [1, 2, 3]) + [("mark", 40)])
            first, second = decode(dd.uart(items, spb), rate)
            self.assertIs(first.kind, PacketKind.NO_BREAK, spb)
            self.assertEqual((first.data, first.start_code, first.break_us, first.mab_us, first.rdm),
                             (bytes([0, 0xCC, 7, 8]), None, None, None, None), spb)
            self.assertEqual(first.start, 12 * spb, spb)                        # the start bit of its first byte
            self.assertTrue(first.complete, spb)                                # its end is in the record
            self.assertEqual((second.kind, second.data), (PacketKind.DMX, bytes([0, 1, 2, 3])), spb)

    def test_a_record_that_starts_inside_a_break(self):
        """The packet is all there, but how long its break was cannot be told: no figure is given."""
        for spb, rate in RATE.items():
            items = [("break", 15), ("mark", 3)] + [("byte", v) for v in (0, 9, 8, 7)] + [("mark", 40)]
            (p,) = decode(dd.uart(items, spb), rate)
            self.assertEqual((p.kind, p.data, p.complete), (PacketKind.DMX, bytes([0, 9, 8, 7]), True), spb)
            self.assertLessEqual(p.start, 1, spb)
            self.assertEqual((p.break_us, p.mab_us), (None, 12.0), spb)
            (p,) = decode(dd.uart([("mark", 1)] + items, spb), rate)            # one bit of mark in front: measured
            self.assertEqual((p.start, p.break_us, p.mab_us), (spb, 60.0, 12.0), spb)

    def test_no_packet_at_all(self):
        for spb, rate in RATE.items():
            quiet = dd.uart([("mark", 300), ("break", 40), ("mark", 300)], spb)      # two levels, no byte
            self.assertEqual(decode(quiet, rate), [], spb)

    def test_a_byte_with_a_framing_error_is_marked(self):
        for spb, rate in RATE.items():
            items = ([("mark", 20)] + dd.packet(0, [1, 2]) + [("byte", 0x41, False), ("mark", 6), ("byte", 3),
                                                             ("mark", 40)])
            (p,) = decode(dd.uart(items, spb), rate)
            self.assertEqual(p.data, bytes([0, 1, 2, 0x41, 3]), spb)
            self.assertEqual(p.flags, (ByteFlag.OK,) * 3 + (ByteFlag.FRAMING_ERROR, ByteFlag.OK), spb)


class Polarity(unittest.TestCase):
    def test_an_inverted_line(self):
        data = bytes(range(20))
        for spb, rate in RATE.items():
            x = line(data, spb)
            flipped = (-x.astype(np.int16)).astype(np.int8)
            self.assertEqual(decode(flipped, rate, inverted=True), decode(x, rate), spb)
            wrong = decode(flipped, rate)                                       # told nothing: not the packet
            self.assertNotEqual([p.data for p in wrong], [data], spb)

    def test_an_inverted_line_resting_on_the_most_negative_code(self):
        """-128 has no positive twin among 8-bit codes: flipped it becomes +127, the top code, so a
        mark level clipped at the bottom of an inverted capture is still a level."""
        items = [("mark", 20)] + dd.packet(0, range(1, 9)) + [("mark", 40)]
        upright = dd.uart(items, 4, low=-99, high=127)
        flipped = np.where(upright > 0, -128, 99).astype(np.int8)               # mark at -128, space at +99
        (p,) = decode(flipped, 1_000_000, inverted=True)
        self.assertEqual((p.kind, p.data), (PacketKind.DMX, bytes(range(9))))
        self.assertEqual(decode(flipped, 1_000_000, inverted=True), decode(upright, 1_000_000))

    @unittest.skipIf(dd.missing(), dd.missing())
    def test_generator_captures_need_the_flag_and_bus_captures_must_not_have_it(self):
        gen = dd.raw("gen_dmx_inverted_500k_2")[:-dd.TAIL]
        self.assertEqual([p.data for p in decode(gen, 500_000, inverted=True)][1], dd.FRAME)
        self.assertNotIn(dd.FRAME, [p.data for p in decode(gen, 500_000)])
        bus = dd.raw("bus_rdm_1M_5")[:-dd.TAIL]
        self.assertEqual([p.rdm.checksum_ok for p in decode(bus, 1_000_000)], [True])
        self.assertNotIn(True, [p.rdm and p.rdm.checksum_ok for p in decode(bus, 1_000_000, inverted=True)])


SCOPE_LINE = re.compile(r"RDM (\S+) ([0-9A-F]{4}:[0-9A-F]{8})>([0-9A-F]{4}:[0-9A-F]{8}) tn=([0-9A-F]{2}) "
                        r"port/resp=(\d+) sub=(\d+) pid=([0-9A-F]{4})(?:\(\w+\))? pd=([0-9A-F]*) cs=OK "
                        r"brk=(\d+)us mab=(\d+)us")


@unittest.skipIf(dd.missing(), dd.missing())
class LiveBus(unittest.TestCase):
    def test_a_request_and_its_reply(self):
        request, reply = decode(dd.raw("bus_rdm_1M_1")[:-dd.TAIL], 1_000_000)
        self.assertEqual((request.kind, request.start, request.break_us, request.mab_us, request.complete),
                         (PacketKind.RDM, 1313, 183.0, 21.0, True))
        self.assertEqual(request.data.hex(" ").upper(), "CC 01 1D 7F F1 00 00 01 02 7F F2 00 00 00 45 F8 01 00 00 00 20 "
                                                         "AF FF 05 82 03 02 10 00 06 B3")
        h = request.rdm
        self.assertEqual((h.command, h.source, h.destination, h.transaction, h.port_or_response, h.sub_device, h.pid),
                         ("GET", "7FF2:00000045", "7FF1:00000102", 0xF8, 1, 0, 0xAFFF))
        self.assertEqual((h.message_length, h.parameter_length, h.parameter_data.hex(), h.checksum_ok),
                         (29, 5, "8203021000", True))
        self.assertEqual((reply.start, reply.break_us, reply.mab_us, len(reply.data), reply.complete),
                         (3733, 182.0, 21.0, 42, True))
        self.assertEqual((reply.rdm.command, reply.rdm.source, reply.rdm.destination, reply.rdm.transaction),
                         ("GET_RESP", "7FF1:00000102", "7FF2:00000045", 0xF8))
        self.assertEqual(set(request.flags + reply.flags), {ByteFlag.OK})

    def test_a_reply_cut_off_by_the_end_of_the_record(self):
        request, reply = decode(dd.raw("bus_rdm_1M_2")[:-dd.TAIL], 1_000_000)
        self.assertTrue(request.complete and request.rdm.checksum_ok)
        self.assertEqual((reply.kind, len(reply.data), reply.complete), (PacketKind.RDM, 41, False))
        self.assertEqual((reply.rdm.command, reply.rdm.message_length, reply.rdm.parameter_length), ("GET_RESP", 108, 84))
        self.assertEqual((len(reply.rdm.parameter_data), reply.rdm.checksum_ok), (41 - 24, None))

    def test_bytes_before_the_first_break(self):
        tail, reply = decode(dd.raw("bus_rdm_1M_3")[:-dd.TAIL], 1_000_000)
        self.assertEqual((tail.kind, tail.start, len(tail.data), tail.start_code, tail.break_us, tail.rdm, tail.complete),
                         (PacketKind.NO_BREAK, 60, 12, None, None, None, True))
        self.assertEqual((reply.kind, len(reply.data), reply.rdm.checksum_ok), (PacketKind.RDM, 110, True))

    def test_what_the_scope_itself_read_with_a_right_checksum_is_read_the_same(self):
        """The .txt beside each capture is the scope's own decode of it. Its lines that end `cs=OK`
        must be found again field by field; the break it prints in whole bits (180 us = 45 bits)."""
        compared = 0
        for name in dd.BUS:
            packets = decode(dd.raw(name)[:-dd.TAIL], 1_000_000)
            for m in SCOPE_LINE.finditer(dd.scope_report(name)):
                command, source, destination, tn, port, sub, pid, pd, brk, mab = m.groups()
                match = [p for p in packets if p.rdm and (p.rdm.source, p.rdm.destination) == (source, destination)]
                self.assertEqual(len(match), 1, (name, m.group()))
                p, h = match[0], match[0].rdm
                self.assertEqual((h.command, h.transaction, h.port_or_response, h.sub_device, h.pid),
                                 (command, int(tn, 16), int(port), int(sub), int(pid, 16)), name)
                self.assertEqual((h.parameter_data.hex().upper(), h.checksum_ok), (pd, True), name)
                self.assertEqual((int(p.break_us // 4) * 4, p.mab_us), (int(brk), float(mab)), name)
                compared += 1
        self.assertEqual(compared, 4)                      # captures 1 (the reply), 2 (the request), 4 and 7

    def test_two_samples_and_one_sample_per_bit_of_the_same_capture(self):
        raw = dd.raw("bus_rdm_1M_7")[:-dd.TAIL]
        (full,) = decode(raw, 1_000_000)
        self.assertIs(full.rdm.checksum_ok, True)
        self.assertEqual(full.trailing, b"")
        checksums = {2: [], 4: []}
        for step, rate in ((2, 500_000), (4, 250_000)):
            for phase in range(step):
                (found,) = [p for p in decode(raw[phase::step], rate) if p.kind is PacketKind.RDM]
                self.assertAlmostEqual(found.start * step + phase, full.start, delta=step)
                self.assertAlmostEqual(found.break_us, full.break_us, delta=2e6 / rate)
                self.assertAlmostEqual(found.mab_us, full.mab_us, delta=2e6 / rate)
                message = found.data[:len(full.data)]
                wrong = [k for k in range(len(full.data)) if message[k] != full.data[k]]
                self.assertEqual(found.rdm.checksum_ok, not wrong, (step, phase))
                for k in wrong:                            # no wrong byte goes unflagged in this capture
                    self.assertIs(found.flags[k], ByteFlag.UNCERTAIN, (step, phase, k))
                # interference after the message is read as bytes at these rates; with no break in
                # between they are in the same packet, behind the checksum
                self.assertGreater(len(found.data), len(full.data), (step, phase))
                if not wrong:
                    self.assertEqual(found.data, full.data + found.trailing, (step, phase))
                checksums[step].append(found.rdm.checksum_ok)
        self.assertEqual(checksums[2], [True, True])       # two samples per bit: the message, at both phases
        self.assertEqual(checksums[4], [True, False, False, True])     # one per bit: a wrong byte at two of four


class Speed(unittest.TestCase):
    def test_a_16000_sample_record_takes_tens_of_milliseconds(self):
        """Measured 2026-12-01 on this PC: 10 to 35 ms per decoder (the slowest: one sample per bit,
        slots back to back). The bound here is loose on purpose: it catches a blunder, not a slow day."""
        rng = np.random.default_rng(3)
        for spb, rate in ((4, 1_000_000), (2, 500_000), (1, 250_000)):
            items = []
            while len(items) * 11 * spb < 17000:
                items += dd.packet(0, rng.integers(0, 256, 180).tolist(), brk=44) + [("mark", 10)]
            x = dd.uart(items, spb)[:16000]
            best = 9.0
            for _ in range(3):
                t0 = time.perf_counter()
                packets = decode(x, rate)
                best = min(best, time.perf_counter() - t0)
            self.assertGreater(sum(len(p.data) for p in packets), 16000 // (12 * spb), spb)
            self.assertLess(best, 0.5, spb)


if __name__ == "__main__":
    unittest.main()
