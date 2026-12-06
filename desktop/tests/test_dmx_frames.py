"""DMX frame checks on made-up records: BREAK-to-BREAK time and refresh rate when a capture holds two
breaks (E1.11: 1196 µs or more), a frame of more than 512 slots, and the packet's duration - in the
measurements, the packet detail, the DMX tab, the statistics and the hunt. Synthetic signals only."""
import unittest

from scopeapp import hunt, limits, measure, rows, stats, synth
from scopeapp.analysis import analyse
from scopeapp.capture import Capture
from scopeapp.decoding import DecoderSettings


def dmx(at_us, slots, **kw):
    """A DMX frame from the controller, which holds mark in front of its break (no released bus)."""
    kw.setdefault("lead_us", 100.0)
    return synth.Burst(at_us, synth.dmx_packet(slots), **kw)


def capture_of(bursts, n=8000, number=1):
    return Capture.from_codes(synth.record(bursts, n=n), offset=0, number=number)


def read(bursts, n=8000, number=1):
    capture = capture_of(bursts, n, number)
    return capture, analyse(capture, DecoderSettings(signal="A"))


class Measured(unittest.TestCase):
    def test_two_frames_give_break_to_break_refresh_and_duration(self):
        capture, result = read([dmx(200.0, range(1, 31)), dmx(1900.0, range(2, 32)), dmx(3600.0, range(3, 33))])
        first, second, third = result.measured.packets
        self.assertEqual([m.role for m in result.measured.packets], ["dmx", "dmx", "dmx"])
        self.assertEqual(first.break_to_break_us, 1700.0)
        self.assertAlmostEqual(first.refresh_hz, 1e6 / 1700, places=3)
        self.assertEqual(first.duration_us, 1564.0)                 # break 180 + MAB 20 + 31 slots of 44 µs
        self.assertEqual((second.break_to_break_us, second.duration_us), (1700.0, 1564.0))
        self.assertIsNone(third.break_to_break_us)                  # no break after it in the record
        self.assertIsNone(third.refresh_hz)
        self.assertEqual([m.problems for m in result.measured.packets], [[], [], []])

    def test_refresh_is_from_dmx_frame_to_dmx_frame(self):
        request = synth.rdm_packet("7FF0:00000001", "7FF1:00000002", 1, 1, 0x20, 0x0060)
        bursts = [dmx(200.0, range(1, 25)), synth.Burst(1700.0, request, lead_us=100.0), dmx(3300.0, range(1, 25))]
        capture, result = read(bursts)
        frame, rdm_request, _ = result.measured.packets
        self.assertEqual(rdm_request.role, "request")
        self.assertEqual(frame.break_to_break_us, 1500.0)           # to the next break, whatever its packet
        self.assertAlmostEqual(frame.refresh_hz, 1e6 / 3100, places=3)      # to the next DMX frame
        self.assertIsNone(rdm_request.refresh_hz)

    def test_a_break_to_break_under_1196_us_is_a_timing_error(self):
        capture, result = read([dmx(200.0, range(1, 21), break_us=100.0, mab_us=12.0),
                                dmx(1300.0, range(1, 21), break_us=100.0, mab_us=12.0, lead_us=30.0)])
        first = result.measured.packets[0]
        self.assertEqual(first.break_to_break_us, 1100.0)
        problem, = first.problems
        self.assertEqual((problem.code, problem.text, problem.measured, problem.verdict),
                         ("break_to_break", "break to break 1.10 ms", "limit 1196 µs or more", "low"))
        self.assertTrue(problem.timing)
        self.assertEqual(result.rows[0].check, "break to break 1.10 ms")
        self.assertEqual(limits.BREAK_TO_BREAK.text, "1196 µs or more")

    def test_1196_us_exactly_is_in_the_limit(self):
        capture, result = read([dmx(200.0, range(1, 24), break_us=92.0, mab_us=12.0),
                                dmx(1396.0, range(1, 24), break_us=92.0, mab_us=12.0, lead_us=30.0)])
        self.assertEqual(result.measured.packets[0].break_to_break_us, 1196.0)
        self.assertEqual(result.measured.packets[0].problems, [])

    def test_a_frame_of_513_slots_is_flagged(self):
        capture, result = read([dmx(200.0, [k & 0xFF for k in range(513)])], n=24000)
        m = result.measured.packets[0]
        self.assertTrue(result.decoded.packets[0].packet.complete)
        self.assertEqual(len(result.decoded.packets[0].packet.data), 514)
        self.assertEqual([(q.code, q.text, q.measured) for q in m.problems],
                         [("slots", "513 slots", "DMX512 allows 512")])
        self.assertFalse(m.problems[0].timing)
        self.assertEqual(m.duration_us, 200.0 + 514 * 44)

    def test_512_slots_are_fine(self):
        capture, result = read([dmx(200.0, [k & 0xFF for k in range(512)])], n=24000)
        self.assertEqual(result.measured.packets[0].problems, [])

    def test_a_frame_the_record_ends_in_has_no_duration(self):
        capture, result = read([dmx(5000.0, range(1, 200))])
        self.assertFalse(result.decoded.packets[0].packet.complete)
        self.assertIsNone(result.measured.packets[0].duration_us)

    def test_a_break_that_began_before_the_record_gives_no_break_to_break(self):
        capture, result = read([dmx(-100.0, range(1, 31)), dmx(1600.0, range(1, 31), lead_us=100.0)])
        first = result.measured.packets[0]
        self.assertIsNone(first.break_us)
        self.assertIsNone(first.break_to_break_us)
        self.assertIsNone(first.duration_us)


class Shown(unittest.TestCase):
    def test_detail_of_a_frame(self):
        capture, result = read([dmx(200.0, range(1, 31)), dmx(1900.0, range(2, 32))])
        d = rows.detail(result.decoded, result.measured, 1)
        fields = dict(d.fields)
        self.assertEqual(fields["Duration"], "1.56 ms, break to the last stop bit")
        self.assertEqual(fields["Break to break"], "1.70 ms to packet 2 · ok")
        self.assertEqual(fields["Refresh rate"], "588 Hz: the next DMX frame is packet 2")
        last = dict(rows.detail(result.decoded, result.measured, 2).fields)
        self.assertEqual(last["Break to break"], "no break after it in this capture")
        self.assertNotIn("Refresh rate", last)

    def test_detail_of_a_frame_with_too_many_slots(self):
        capture, result = read([dmx(200.0, [k & 0xFF for k in range(513)])], n=24000)
        fields = dict(rows.detail(result.decoded, result.measured, 1).fields)
        self.assertEqual(fields["Slots"], "513: more than the 512 DMX512 allows")

    def test_dmx_tab_says_the_refresh_rate(self):
        capture, result = read([dmx(200.0, range(1, 31)), dmx(1900.0, range(2, 32))])
        self.assertIn("Refresh rate 588 Hz: 1.70 ms from this frame's break to the next frame's.", result.slots.lines)
        single = read([dmx(200.0, range(1, 31))])[1]
        self.assertFalse(any("Refresh" in line for line in single.slots.lines))

    def test_dmx_tab_says_when_there_are_too_many_slots(self):
        capture, result = read([dmx(200.0, [k & 0xFF for k in range(513)])], n=24000)
        self.assertIn("This frame has 513 slots: DMX512 allows 512.", result.slots.lines)

    def test_statistics_of_the_controller(self):
        book = stats.SessionStats()
        for number, gap in ((1, 1700.0), (2, 1900.0)):
            capture, result = read([dmx(200.0, range(1, 31)), dmx(200.0 + gap, range(1, 31))], number=number)
            book.add(capture, result.measured)
        table = {r.key: r for r in book.timing_rows(stats.CONTROLLER)}
        b2b = table["break_to_break"]
        self.assertEqual((b2b.name, b2b.min, b2b.max, b2b.limit, b2b.check, b2b.n),
                         ("Break to break", "1.70 ms", "1.90 ms", "1196 µs or more", "in limits", 2))
        self.assertEqual((b2b.min_capture, b2b.max_capture), (1, 2))
        refresh = table["refresh"]
        self.assertEqual((refresh.name, refresh.min, refresh.max, refresh.limit), ("Refresh rate", "526 Hz", "588 Hz",
                                                                                   "836 Hz or less"))
        length = table["duration"]
        self.assertEqual((length.name, length.min, length.max, length.limit, length.check, length.n),
                         ("DMX packet length", "1.56 ms", "1.56 ms", "–", "not judged", 4))
        again = stats.SessionStats.from_json(book.to_json())
        self.assertEqual([r.min for r in again.timing_rows(stats.CONTROLLER)],
                         [r.min for r in book.timing_rows(stats.CONTROLLER)])

    def test_one_sample_short_is_not_counted(self):
        """1195 µs at 1 µs a sample may be a legal 1196: neither break to break nor the refresh rate is called out."""
        book = stats.SessionStats()
        capture, result = read([dmx(200.0, range(1, 24), break_us=92.0, mab_us=12.0),
                                dmx(1395.0, range(1, 24), break_us=92.0, mab_us=12.0, lead_us=30.0),
                                dmx(2590.0, range(1, 24), break_us=92.0, mab_us=12.0, lead_us=30.0)])
        self.assertEqual(result.measured.packets[0].break_to_break_us, 1195.0)
        self.assertEqual(result.measured.packets[0].problems, [])
        book.add(capture, result.measured)
        table = {r.key: r for r in book.timing_rows(stats.CONTROLLER)}
        self.assertEqual((table["break_to_break"].check, table["refresh"].check), ("in limits", "in limits"))

    def test_a_short_break_to_break_is_counted_too_short(self):
        book = stats.SessionStats()
        capture, result = read([dmx(200.0, range(1, 21), break_us=100.0, mab_us=12.0),
                                dmx(1300.0, range(1, 21), break_us=100.0, mab_us=12.0, lead_us=30.0)])
        book.add(capture, result.measured)
        b2b = {r.key: r for r in book.timing_rows(stats.CONTROLLER)}["break_to_break"]
        self.assertEqual((b2b.ok, b2b.check, b2b.min_bad), (False, "1 too short", True))

    def test_the_hunt_finds_them(self):
        settings = hunt.HuntSettings()
        short = read([dmx(200.0, range(1, 21), break_us=100.0, mab_us=12.0),
                      dmx(1300.0, range(1, 21), break_us=100.0, mab_us=12.0, lead_us=30.0)])[1]
        self.assertEqual(hunt.match(settings, short.decoded, short.measured), ["short break to break"])
        long = read([dmx(200.0, [k & 0xFF for k in range(513)])], n=24000)[1]
        self.assertEqual(hunt.match(settings, long.decoded, long.measured), ["over 512 slots"])
        settings.set_any_error(False)
        self.assertEqual(hunt.match(settings, short.decoded, short.measured), [])


class ReducedRates(unittest.TestCase):
    def read(self, rate):
        a = synth.record([dmx(200.0, range(1, 21)), dmx(1350.0, range(1, 21), lead_us=50.0)], rate=rate, n=8000 * rate // 1_000_000)
        return analyse(Capture.from_codes(a, sample_rate=rate, offset=0), DecoderSettings(signal="A")).measured.packets[0]

    def test_at_two_samples_per_bit_it_is_judged(self):
        first = self.read(500_000)
        self.assertEqual(first.break_to_break_us, 1150.0)
        self.assertEqual([q.code for q in first.problems], ["break_to_break"])

    def test_at_one_sample_per_bit_nothing_is_judged(self):
        first = self.read(250_000)
        self.assertEqual(first.problems, [])
        self.assertEqual([q.code for q in first.doubts], ["break_to_break"])
        self.assertEqual(rows.DOUBT_WORDS["break_to_break"], "break to break unsure")


if __name__ == "__main__":
    unittest.main()
