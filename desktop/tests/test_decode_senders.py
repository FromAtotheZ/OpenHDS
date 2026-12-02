"""What scopedecode gives beside the plain decode():

  - where things are: every Packet says at which samples its break, its mark after break and each
    of its bytes lie, so a caller need not run the decoder's steps again to draw or measure them;
  - decode_senders(): for a record with more than one sender (a controller and a responder at their
    own levels), or with levels that straddle the 4-code bins of the level search.

On made-up signals with known positions, and on the real RDM captures of experiments/low_rate:
moved up and down by a few codes, and with one of the two senders made weaker.
"""
import unittest

import numpy as np

import decode_data as dd
import scopedecode
from scopedecode import ByteFlag, PacketKind, decode, decode_senders, doubtful, good_bytes

RATE = {4: 1_000_000, 5: 1_250_000, 2: 500_000, 1: 250_000}
NEED = unittest.skipIf(dd.missing(), dd.missing())


def with_break(packets):
    return [p for p in packets if p.kind is not PacketKind.NO_BREAK]


def bus(k):
    """bus_rdm_1M_<k> without the tail that does not continue the signal, as whole numbers."""
    return dd.raw(f"bus_rdm_1M_{k}")[:-dd.TAIL].astype(np.int64)


class Positions(unittest.TestCase):
    def test_break_mark_and_every_byte_of_a_made_up_packet(self):
        data = bytes([0]) + bytes(range(1, 25))
        for spb, rate in RATE.items():
            items = [("mark", 20)] + dd.packet(data[0], data[1:], brk=25, mab=3) + [("mark", 40)]
            (p,) = decode(dd.uart(items, spb), rate)
            self.assertEqual(p.break_span, (20 * spb, 45 * spb), spb)          # first low sample, first mark sample
            self.assertEqual(p.mab_span, (45 * spb, 48 * spb), spb)            # up to the first start bit
            self.assertEqual(p.start, p.break_span[0], spb)
            self.assertEqual(len(p.spans), len(p.data), spb)
            for k, (first, last) in enumerate(p.spans):
                self.assertEqual(first, (48 + 11 * k) * spb, (spb, k))        # the first sample of its start bit
                nominal = (48 + 11 * (k + 1)) * spb - 1                        # the last sample of its 2nd stop bit
                self.assertIn(last, (nominal, nominal - 1) if spb == 2 else (nominal,), (spb, k))
            self.assertEqual(p.end, p.spans[-1][1], spb)

    def test_bytes_with_no_break_have_spans_and_no_break_span(self):
        for spb, rate in RATE.items():
            items = ([("mark", 12)] + [("byte", v) for v in (0, 0xCC, 7, 8)] + [("mark", 3)]
                     + dd.packet(0, [1, 2, 3]) + [("mark", 40)])
            first, second = decode(dd.uart(items, spb), rate)
            self.assertIs(first.kind, PacketKind.NO_BREAK)
            self.assertEqual((first.break_span, first.mab_span), (None, None), spb)
            self.assertEqual([a for a, b in first.spans], [(12 + 11 * k) * spb for k in range(4)], spb)
            self.assertEqual(first.start, first.spans[0][0], spb)
            self.assertIsNotNone(second.break_span, spb)

    def test_a_byte_with_a_framing_error_has_its_place_too(self):
        items = [("mark", 20)] + dd.packet(0, [1, 2]) + [("byte", 0x41, False), ("mark", 6), ("byte", 3), ("mark", 40)]
        (p,) = decode(dd.uart(items, 4), 1_000_000)
        self.assertEqual(p.flags[3], ByteFlag.FRAMING_ERROR)
        self.assertEqual(len(p.spans), 5)
        self.assertEqual(p.spans[3][0], (20 + 25 + 3 + 33) * 4)

    def test_a_break_that_was_going_on_at_the_start_has_a_place_but_no_length(self):
        items = [("break", 15), ("mark", 3)] + [("byte", v) for v in (0, 9, 8, 7)] + [("mark", 40)]
        (p,) = decode(dd.uart(items, 4), 1_000_000)
        self.assertIsNone(p.break_us)
        self.assertEqual(p.break_span[1], 15 * 4)
        self.assertLessEqual(p.break_span[0], 1)

    @NEED
    def test_the_first_real_capture(self):
        request, reply = decode(bus(1), 1_000_000)
        self.assertEqual(request.break_span, (1313, 1313 + 183))               # 183 us at 1 MSa/s
        self.assertEqual(request.mab_span, (1496, 1517))                       # 21 us
        self.assertEqual(request.spans[0], (1517, 1517 + 43))                  # 11 bits of 4 samples
        self.assertTrue(all(b - a == 43 for a, b in request.spans + reply.spans))
        starts = [a for a, b in reply.spans]
        self.assertTrue(all(43 <= y - x <= 68 for x, y in zip(starts, starts[1:])))   # this fixture pauses between slots
        self.assertEqual(reply.end, reply.spans[-1][1])
        self.assertLess(reply.end, 8000 - dd.TAIL)

    @NEED
    def test_positions_do_not_change_what_decode_returns_otherwise(self):
        """The fields the earlier tests pin are as they were; the positions come on top."""
        request, reply = decode(bus(1), 1_000_000)
        self.assertEqual((request.kind, request.start, request.break_us, request.mab_us, request.complete),
                         (PacketKind.RDM, 1313, 183.0, 21.0, True))
        self.assertEqual((reply.start, reply.break_us, reply.mab_us, len(reply.data), reply.complete),
                         (3733, 182.0, 21.0, 42, True))
        self.assertFalse(request.local or reply.local)


@NEED
class Senders(unittest.TestCase):
    """decode_senders() against decode() on the eight real captures."""

    def same(self, found, expected, label):
        """Packets with a break: the same in every field, the positions included."""
        found, expected = with_break(found), with_break(expected)
        self.assertEqual(len(found), len(expected), label)
        for p, q in zip(found, expected):
            self.assertEqual(p, q, label)                   # dataclass equality: all fields but `local`

    def alike(self, found, expected, label, noise=()):
        """Packets with a break: the same content, and the same place to within one sample (a
        threshold that moves by a code can move an edge by a sample). noise: indexes of bytes that
        are not compared."""
        def content(p):
            data = bytes(0 if k in noise else v for k, v in enumerate(p.data))
            return p.kind, data, p.flags, p.complete, p.rdm.checksum_ok if p.rdm else None
        found, expected = with_break(found), with_break(expected)
        self.assertEqual([content(p) for p in found], [content(p) for p in expected], label)
        for p, q in zip(found, expected):
            self.assertLessEqual(abs(p.start - q.start), 1, label)
            self.assertLessEqual(abs(p.break_us - q.break_us), 1.0, label)
            self.assertLessEqual(abs(p.mab_us - q.mab_us), 1.0, label)
            self.assertTrue(all(abs(a - c) <= 1 and abs(b - d) <= 1
                                for k, ((a, b), (c, d)) in enumerate(zip(p.spans, q.spans)) if k not in noise), label)
            self.assertTrue(all(abs(a - c) <= 1 for a, c in zip(p.break_span, q.break_span)), label)

    def test_a_record_that_decode_reads_is_read_the_same(self):
        for k in range(1, 9):
            x = bus(k)
            self.same(decode_senders(x, 1_000_000), decode(x, 1_000_000), f"capture {k}")

    def test_levels_moved_by_a_few_codes(self):
        """The level search sorts samples into bins of 4 codes. Moved by a code or two, the levels of
        two senders can fall into other bins, and decode() then loses a packet: capture 7 at four of
        the eight shifts. decode_senders() reads every capture the same at every shift.

        One byte is left out of that: byte 56 of capture 8 has a spike on its start edge and reads
        0x43 or 0x61, two samples apart, as the threshold moves - for decode() just the same. The
        capture is cut off before its checksum, so nothing says which is right."""
        lost, spike = [], []
        for k in range(1, 9):
            x = bus(k)
            expected = decode(x, 1_000_000)
            for shift in range(-4, 5):
                moved, label = x + shift, f"capture {k} moved by {shift}"
                plain = with_break(decode(moved, 1_000_000))
                found = with_break(decode_senders(moved, 1_000_000))
                if len(plain) != len(with_break(expected)):
                    lost.append((k, shift))
                else:                                   # what decode() reads of the moved record is not changed
                    self.same(found, plain, label)
                    if [p.data for p in plain] != [p.data for p in with_break(expected)]:
                        spike.append((k, shift))
                self.alike(found, expected, label, noise=(56,) if k == 8 else ())
        self.assertEqual(lost, [(7, -2), (7, -1), (7, 2), (7, 3)])
        self.assertEqual(spike, [(8, s) for s in (-3, -2, -1, 1, 2, 3)])

    def test_the_callers_array_is_left_alone_and_int8_is_taken(self):
        raw = dd.raw("bus_rdm_1M_7")[:-dd.TAIL]
        moved = (raw.astype(np.int16) + 2).astype(np.int8)
        before = moved.copy()
        (p,) = with_break(decode_senders(moved, 1_000_000))
        self.assertTrue(np.array_equal(moved, before))
        self.assertEqual((p.kind, len(p.data), p.rdm.checksum_ok), (PacketKind.RDM, 33, True))
        self.assertEqual(with_break(decode(moved, 1_000_000)), [])

    def weaker(self, k, sender, factor):
        """Capture k with the first (0) or second (1) sender's part of the record made smaller about
        the level of the idle bus: a driver with less swing than the one that was recorded."""
        x = bus(k)
        first, second = decode(x, 1_000_000)
        cut = (first.end + second.start) // 2
        idle = int(np.bincount(x + 128).argmax()) - 128
        part = slice(0, cut) if sender == 0 else slice(cut, None)
        y = x.astype(float)
        y[part] = idle + (y[part] - idle) * factor
        return np.clip(np.rint(y), -128, 127).astype(np.int64), [first, second]

    def test_two_senders_with_different_levels(self):
        """Captures 1 and 2 hold a request and its reply. With the controller's swing 10 to 30 %
        smaller than recorded, decode() finds one set of levels for the record, reads the fixture and
        loses the controller. decode_senders() reads both, each with the levels of its own burst."""
        for k in (1, 2):
            for factor in (0.9, 0.8, 0.7):
                x, expected = self.weaker(k, 0, factor)
                plain = with_break(decode(x, 1_000_000))
                self.assertEqual([p.data for p in plain], [expected[1].data], (k, factor))
                found = with_break(decode_senders(x, 1_000_000))
                self.assertEqual([(p.kind, p.data, p.flags, p.complete) for p in found],
                                 [(p.kind, p.data, p.flags, p.complete) for p in expected], (k, factor))
                self.assertEqual([p.rdm for p in found], [p.rdm for p in expected], (k, factor))
                for p, q in zip(found, expected):                       # and where: within a sample
                    self.assertLessEqual(abs(p.start - q.start), 1, (k, factor))
                    self.assertTrue(all(abs(a - c) <= 1 for (a, b), (c, d) in zip(p.spans, q.spans)), (k, factor))
                self.assertTrue(all(p.local for p in found), (k, factor))   # each decoded in its own stretch

    def test_a_weaker_responder(self):
        x, expected = self.weaker(2, 1, 0.5)
        self.assertEqual([p.data for p in with_break(decode(x, 1_000_000))], [expected[0].data])
        found = with_break(decode_senders(x, 1_000_000))
        self.assertEqual([p.data for p in found], [p.data for p in expected])
        self.assertEqual([p.local for p in found], [False, True])       # the reply came from a second look

    def test_what_it_cannot_decode_is_an_error_as_in_decode(self):
        for bad, error in ((np.zeros(8000, dtype=np.int8), scopedecode.NoLevels),
                           (np.zeros(8000), scopedecode.BadSamples)):
            with self.assertRaises(error):
                decode_senders(bad, 1_000_000)
        with self.assertRaises(scopedecode.UnsupportedRate):
            decode_senders(bus(1), 750_000)

    def test_inverted(self):
        x = bus(1)
        flipped = -x
        self.same(decode_senders(flipped, 1_000_000, inverted=True), decode(x, 1_000_000), "flipped")

    def test_lower_rates_go_through_the_same_steps(self):
        """Two samples per bit: the request and the reply of capture 1 are still both found."""
        raw = bus(1)
        found = with_break(decode_senders(raw[0::2], 500_000))
        self.assertEqual([(p.kind, p.rdm.checksum_ok) for p in found if p.rdm], [(PacketKind.RDM, True)] * 2)


@NEED
class Judging(unittest.TestCase):
    def test_good_bytes_counts_bytes_in_packets_with_a_break_and_no_framing_error(self):
        request, reply = decode(bus(1), 1_000_000)
        self.assertEqual(good_bytes([request, reply]), 31 + 42)
        tail, message = decode(bus(3), 1_000_000)
        self.assertIs(tail.kind, PacketKind.NO_BREAK)
        self.assertEqual(good_bytes([tail, message]), 110)
        self.assertEqual(good_bytes([]), 0)

    def test_doubtful_readings(self):
        self.assertTrue(doubtful([]))                                       # nothing with a break
        self.assertFalse(doubtful(decode(bus(1), 1_000_000)))
        self.assertTrue(doubtful(decode(bus(3), 1_000_000)))                # 12 bytes with no break in front
        wrong_way = decode(-bus(1), 1_000_000)                              # the wrong polarity: framing errors
        self.assertTrue(doubtful(wrong_way))
        self.assertLess(good_bytes(wrong_way), 31 + 42)


if __name__ == "__main__":
    unittest.main()
