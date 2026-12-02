"""scopeapp.decoding and scopeapp.measure on the real captures and on made-up fault records."""
import unittest

import app_helpers as ah
import numpy as np

import scopedecode
from scopedecode import ByteFlag, PacketKind
from scopeapp import decoding, limits, measure, simbench, synth
from scopeapp.capture import Capture

NEED = unittest.skipUnless(ah.have_real_captures(), "experiments/low_rate/device captures not found")


def summary(decoded):
    return [(p.packet.kind, p.start, len(p.packet.data), p.packet.complete) for p in decoded.packets]


@NEED
class RealCaptures(unittest.TestCase):
    def test_packets_are_those_of_scopedecode(self):
        """The app decodes with scopedecode's own steps; on the real captures the result is decode()'s."""
        for k in range(1, 9):
            capture = ah.real_capture(k)
            expected = scopedecode.decode(capture.ch1[:capture.valid], capture.sample_rate)
            decoded = decoding.decode_capture(capture, "A", "normal")
            self.assertIsNone(decoded.error)
            self.assertEqual([p.packet for p in decoded.packets], expected, f"capture {k}")
            self.assertEqual([p.index for p in decoded.packets], list(range(1, len(expected) + 1)))

    def test_every_byte_has_its_place_in_the_record(self):
        capture = ah.real_capture(1)
        decoded = decoding.decode_capture(capture, "A")
        request, reply = decoded.packets
        self.assertEqual(bytes(b.value for b in request.bytes), request.packet.data)
        self.assertEqual(request.break_span[0], request.start)
        self.assertEqual((request.break_span[1] - request.break_span[0]), 183)          # 183 us at 1 MSa/s
        self.assertEqual(request.mab_span, (request.break_span[1], request.bytes[0].start))
        self.assertEqual(request.bytes[0].start - request.break_span[1], 21)
        starts = [b.start for b in reply.bytes]
        self.assertEqual(starts, sorted(starts))
        self.assertTrue(all(b.end - b.start == 43 for b in reply.bytes))                # 11 bits of 4 samples
        self.assertTrue(all(68 >= (b - a) >= 43 for a, b in zip(starts, starts[1:])))
        self.assertEqual(reply.end, reply.bytes[-1].end)
        self.assertLess(reply.end, capture.valid)

    def test_a_missing_b_wire_falls_back_to_a(self):
        decoded = decoding.decode_capture(ah.real_capture(1), "A-B")
        self.assertEqual((decoded.asked, decoded.signal), ("A-B", "A"))
        self.assertIn("B (CH2) shows no signal", decoded.note)
        self.assertEqual(len(decoded.packets), 2)

    def test_polarity_auto_finds_an_inverted_line(self):
        raw = ah.real_codes("gen_dmx_inverted_1M_0")
        capture = Capture.from_codes(raw, offset=0)
        auto = decoding.decode_capture(capture, "A", "auto")
        self.assertTrue(auto.inverted)
        frame = [p for p in auto.packets if p.packet.kind is PacketKind.DMX][0]
        self.assertEqual(frame.packet.data[:8], bytes(range(8)))
        self.assertEqual((frame.packet.break_us, frame.packet.mab_us), (176.0, 12.0))
        forced = decoding.decode_capture(capture, "A", "normal")
        self.assertFalse(forced.inverted)
        self.assertFalse([p for p in forced.packets if p.packet.kind is PacketKind.DMX])

    def test_both_wires_and_the_difference_read_the_same(self):
        """With the simulator's made-up B wire, A, B and A - B give the same packets. (In A - B the
        two senders of a capture differ by more than on one wire: scopedecode alone then loses one
        of them; decoding burst by burst does not.)"""
        def with_break(decoded):
            return [(p.packet.kind, len(p.packet.data), p.packet.complete) for p in decoded.packets
                    if p.packet.kind is not PacketKind.NO_BREAK]

        def data(decoded):
            return b"".join(p.packet.data for p in decoded.packets if p.packet.kind is not PacketKind.NO_BREAK)
        lost = other_bytes = 0
        for name, a, b in simbench.real_records():
            capture = Capture.from_codes(a, b, offset=simbench.A_ZERO, offset2=simbench.B_ZERO)
            readings = {signal: decoding.decode_capture(capture, signal) for signal in decoding.SIGNALS}
            self.assertFalse(readings["A"].inverted)
            self.assertTrue(readings["B"].inverted, name)
            self.assertTrue(with_break(readings["A"]), name)
            self.assertEqual(with_break(readings["A-B"]), with_break(readings["A"]), name)
            self.assertEqual(with_break(readings["B"]), with_break(readings["A"]), name)
            other_bytes += sum(x != y for x, y in zip(data(readings["A"]), data(readings["A-B"])))
            for one, other in zip(readings["A"].packets, readings["A-B"].packets):
                if one.packet.kind is not PacketKind.NO_BREAK:
                    self.assertLessEqual(abs(one.start - other.start), 2, name)
            plain = scopedecode.decode(readings["A-B"].codes, capture.sample_rate)
            lost += len(with_break(readings["A"])) - len([p for p in plain if p.kind is PacketKind.RDM and p.complete
                                                          and p.rdm is not None])
        self.assertGreater(lost, 0)             # the plain decode of A - B does lose packets on these captures
        self.assertLessEqual(other_bytes, 1)    # one byte of capture 8 sits under a noise spike

    def test_half_bin_retry_reads_capture_7_at_any_position(self):
        """scopedecode alone loses the request of capture 7 when the trace sits 2 codes higher (its
        level bins split the two drivers' space levels); the app's second try gets it back."""
        raw = ah.real_codes("bus_rdm_1M_7")
        moved = (raw.astype(np.int16) + 2).astype(np.int8)
        self.assertEqual([p.kind for p in scopedecode.decode(moved[:-32], 1_000_000)], [PacketKind.NO_BREAK])
        decoded = decoding.decode_capture(Capture.from_codes(moved, offset=-48), "A")
        self.assertEqual([(p.packet.kind, len(p.packet.data), p.packet.rdm.checksum_ok) for p in decoded.packets],
                         [(PacketKind.RDM, 33, True)])

    def test_timing_of_the_real_transactions(self):
        expected = {1: 852.0, 2: 1289.0}                      # response delay, us
        for k, delay in expected.items():
            capture = ah.real_capture(k)
            m = measure.measure_capture(capture, decoding.decode_capture(capture, "A"))
            request, reply = m.packets
            self.assertEqual((request.role, request.sender, request.uid), ("request", "controller", "7FF2:00000045"))
            self.assertEqual((reply.role, reply.sender), ("reply", "7FF1:00000102"))
            self.assertEqual((request.reply, reply.request), (2, 1))
            self.assertEqual(reply.response_delay_us, delay)
            self.assertIn(request.break_us, (182.0, 183.0))
            self.assertEqual((request.mab_us, reply.break_us, reply.mab_us), (21.0, 182.0, 21.0))
            self.assertEqual(reply.interslot_us, 24.0)        # this fixture pauses 24 us between slots
            self.assertLessEqual(request.interslot_us, 1.0)
            for packet in m.packets:
                self.assertEqual(packet.problems, [])
                self.assertEqual(limits.BIT_RATE.judge(packet.bit_rate), "ok")
                self.assertAlmostEqual(packet.bit_rate, 250_000, delta=1_500)

    def test_no_real_capture_is_flagged(self):
        """Eight captures of a working bus: no limit is broken, no reply is called missing."""
        for k in range(1, 9):
            capture = ah.real_capture(k)
            m = measure.measure_capture(capture, decoding.decode_capture(capture, "A"))
            self.assertEqual([p.text for packet in m.packets for p in packet.problems], [], f"capture {k}")
        # captures 6 and 7 end 0.85 and 1.76 ms after a GET: too little record to call the reply missing
        capture = ah.real_capture(7)
        request = measure.measure_capture(capture, decoding.decode_capture(capture, "A")).packets[0]
        self.assertEqual(request.reply_window_us, 1758.0)
        self.assertIsNone(request.reply)

    def test_levels_of_the_real_bus(self):
        capture = ah.real_capture(1)
        m = measure.measure_capture(capture, decoding.decode_capture(capture, "A"))
        request, reply = m.packets
        self.assertAlmostEqual(request.levels.a_high, 2.40, places=2)
        self.assertAlmostEqual(request.levels.a_low, 0.60, places=2)
        self.assertAlmostEqual(reply.levels.a_high, 2.96, places=2)
        self.assertAlmostEqual(reply.levels.a_low, 0.36, places=2)
        self.assertAlmostEqual(m.idle.a, 1.64, places=2)
        self.assertIsNone(reply.levels.diff_mark)             # one wire: no differential figures
        self.assertIsNone(m.idle.diff)

    def test_the_simulators_copies_are_the_real_files(self):
        for name in simbench.REAL_NAMES:
            copy = np.fromfile(f"{simbench.SIMDATA}/{name}.bin", dtype=np.int8)
            self.assertTrue(np.array_equal(copy, ah.real_codes(name)), name)


class MadeUpRecords(unittest.TestCase):
    def measured(self, name, signal="A-B"):
        capture = ah.sim_capture(name)
        decoded = decoding.decode_capture(capture, signal)
        return decoded, measure.measure_capture(capture, decoded)

    def test_healthy_transaction(self):
        decoded, m = self.measured("sim ok transaction")
        self.assertEqual([p.packet.kind for p in decoded.packets], [PacketKind.RDM, PacketKind.RDM, PacketKind.DMX])
        request, reply, dmx = m.packets
        self.assertEqual((request.break_us, request.mab_us, reply.break_us, reply.mab_us), (180.0, 20.0, 204.0, 16.0))
        self.assertEqual(reply.response_delay_us, 412.0)
        self.assertEqual([p.problems for p in m.packets], [[], [], []])
        self.assertFalse(decoded.packets[2].packet.complete)                  # the DMX frame runs past the record
        self.assertEqual(dmx.role, "dmx")
        # differential levels per sender: the controller drives harder than the fixture
        self.assertAlmostEqual(request.levels.diff_mark, 3.20, places=2)
        self.assertAlmostEqual(request.levels.diff_space, -2.24, places=2)
        self.assertAlmostEqual(reply.levels.diff_mark, 2.56, places=2)
        self.assertAlmostEqual(reply.levels.diff_space, -1.60, places=2)
        self.assertAlmostEqual(request.levels.common, 1.44, places=2)
        self.assertAlmostEqual(m.idle.diff, 0.32, places=2)
        self.assertEqual(limits.DIFF_IDLE.judge(m.idle.diff), "ok")
        self.assertEqual(limits.DIFF_MARK.judge(reply.levels.diff_mark), "ok")

    def test_a_weaker_second_driver_is_still_decoded(self):
        """scopedecode alone does not read the fixture (its space level is not the controller's);
        the second pass over the uncovered stretch does."""
        capture = ah.sim_capture("sim ok transaction")
        alone = scopedecode.decode(capture.ch1[:capture.valid], capture.sample_rate)
        self.assertEqual([p.kind for p in alone], [PacketKind.RDM, PacketKind.DMX])
        decoded = decoding.decode_capture(capture, "A")
        self.assertEqual([p.second_pass for p in decoded.packets], [False, True, False])
        self.assertTrue(decoded.packets[1].packet.rdm.checksum_ok)
        self.assertEqual(decoded.packets[1].start, 2156)

    def test_nack(self):
        decoded, m = self.measured("sim NACK")
        reply = m.packets[1]
        self.assertTrue(reply.is_nack)
        self.assertEqual(reply.problems, [])                                  # a NACK is an answer, not an error

    def test_reply_with_a_damaged_start(self):
        decoded, m = self.measured("sim bad reply")
        self.assertEqual(decoded.packets[1].packet.kind, PacketKind.OTHER)    # by its bytes no RDM message
        reply = m.packets[1]
        self.assertEqual((reply.role, reply.sender, reply.wrong_start), ("reply", "7FF1:00000101", b"\x4c\x81"))
        self.assertEqual([p.text for p in reply.problems], ["checksum bad"])
        self.assertEqual(reply.request, 1)
        self.assertEqual(reply.response_delay_us, 396.0)
        self.assertAlmostEqual(reply.weak_diff, 1.44, places=2)               # against 2.56 V for the rest
        self.assertEqual(reply.problems[0].measured, "A−B +1.44 V there")

    def test_short_break(self):
        decoded, m = self.measured("sim short break")
        dmx = m.packets[1]
        self.assertEqual(dmx.break_us, 84.0)
        self.assertEqual([(p.code, p.text, p.measured) for p in dmx.problems],
                         [("break", "break 84 µs", "limit 92 µs or more")])
        self.assertTrue(dmx.problems[0].timing)

    def test_a_break_one_sample_short_is_not_flagged(self):
        """91 us measured at 1 us per sample may be a legal 92: the tolerance is one sample period."""
        a = synth.record([synth.Burst(400.0, synth.dmx_packet(range(1, 100)), break_us=91.0)])
        capture = Capture.from_codes(a, offset=0)
        m = measure.measure_capture(capture, decoding.decode_capture(capture, "A"))
        self.assertEqual(m.packets[0].break_us, 91.0)
        self.assertEqual(m.packets[0].problems, [])

    def test_framing_error(self):
        decoded, m = self.measured("sim framing error")
        self.assertEqual(decoded.packets[0].packet.flags[37], ByteFlag.FRAMING_ERROR)
        self.assertEqual([p.text for p in m.packets[0].problems], ["framing error"])

    def test_late_reply(self):
        decoded, m = self.measured("sim late reply")
        reply = m.packets[1]
        self.assertEqual(reply.response_delay_us, 2310.0)
        self.assertEqual([(p.text, p.measured) for p in reply.problems], [("reply late", "2.31 ms, max 2.0 ms")])

    def test_no_reply(self):
        decoded, m = self.measured("sim no reply")
        request = m.packets[0]
        self.assertIsNone(request.reply)
        self.assertEqual([(p.text, p.measured) for p in request.problems], [("no reply", "window seen: 2.4 ms")])

    def test_a_flat_record_is_an_error_not_a_crash(self):
        capture = Capture.from_codes(np.zeros(8000, dtype=np.int8), np.zeros(8000, dtype=np.int8))
        decoded = decoding.decode_capture(capture, "A-B")
        self.assertEqual(decoded.packets, [])
        self.assertIn("neither channel", decoded.error)
        self.assertEqual(measure.measure_capture(capture, decoded).packets, [])

    def test_an_unsupported_rate_is_reported(self):
        capture = Capture.from_codes(ah.sim_capture("sim ok transaction").ch1, sample_rate=750_000, offset=simbench.A_ZERO)
        decoded = decoding.decode_capture(capture, "A")
        self.assertIn("3 samples per bit", decoded.error)

    def test_live_trace_levels(self):
        capture = ah.sim_capture("sim ok transaction")
        lv, idle = measure.levels_of_trace(capture.volts(1), capture.volts(2))
        self.assertAlmostEqual(lv.a_high, 3.04, places=1)
        self.assertAlmostEqual(lv.a_low, 0.32, places=1)
        self.assertGreater(lv.diff_mark, 2.5)
        self.assertLess(lv.diff_space, -1.5)


if __name__ == "__main__":
    unittest.main()
