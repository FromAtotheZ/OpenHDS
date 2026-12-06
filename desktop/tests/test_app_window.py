"""The window length (8, 16, 32 ms): which timebase and decoder a choice means, what the notes say
and where their numbers come from, and how the flags of the 2 and 1 sample-per-bit decoders reach
the measurements, the rows, the boxes along the waveform, the statistics and the hunt - so that a
flagged byte never counts as an error on the bus. On the real capture files where there are any.
"""
from not_published import not_published
import os
import unittest

import app_helpers as ah
import helpers
import numpy as np

import scopedecode
from scopedecode import ByteFlag, PacketKind
from scopelink import table as command_table
from scopeapp import decoding, hunt, measure, rows, simbench, slots, synth, window
from scopeapp.analysis import analyse
from scopeapp.capture import Capture
from scopeapp.captureloop import CaptureLoop
from scopeapp.scopestate import ScopeState
from scopeapp.stats import SessionStats
from test_app_gui import BenchCase, sets

NEED = unittest.skipUnless(ah.have_real_captures(), "experiments/low_rate/device captures not found")
RATES = {"1M": 1_000_000, "500k": 500_000, "250k": 250_000}
FRAME = bytes(range(181))                       # the generator's frame: start code 0, slot k = k
# the eight bus captures at 2 and 1 samples per bit, every phase (48 records): bytes the decoders marked, packets
# and fragments holding them, and packets with a break that are left in doubt
FLAGGED, DOUBTFUL, UNCERTAIN = 315, 54, 35


def gen(rate, k):
    """A capture of the scope's generator (a 180-slot DMX frame, inverted), really sampled at this rate."""
    return Capture.from_codes(ah.real_codes(f"gen_dmx_inverted_{rate}_{k}"), sample_rate=RATES[rate], offset=0)


def thinned(k, step, phase=0, **kw):
    """bus_rdm_1M_<k> with every `step`-th sample kept, as the experiment made its lower rates."""
    return Capture.from_codes(ah.real_codes(f"bus_rdm_1M_{k}")[phase::step], sample_rate=1_000_000 // step, **kw)


def made_up(bursts, spb, n=8000, **kw):
    """A made-up record at `spb` samples per bit, both wires."""
    a = synth.record(bursts, n=n, rate=250_000 * spb, idle=20, **kw)
    return Capture.from_codes(a, synth.other_wire(a, 20), sample_rate=250_000 * spb, offset=-20, offset2=-20)


class FakeState:
    def __init__(self, **values):
        self.values = values

    def value(self, path):
        return self.values.get(path)


class Choices(unittest.TestCase):
    def test_three_windows_their_timebase_and_their_decoder(self):
        self.assertEqual([(w.key, w.seconds, w.timebase, w.timebase_text, w.sample_rate, w.samples_per_bit, w.decoder)
                          for w in window.WINDOWS],
                         [("8ms", 0.008, 500e-6, "500us", 1_000_000, 4, "reference"),
                          ("16ms", 0.016, 1e-3, "1.0ms", 500_000, 2, "amp2"),
                          ("32ms", 0.032, 2e-3, "2.0ms", 250_000, 1, "mid1")])
        self.assertEqual([w.title for w in window.WINDOWS],
                         ["8 ms, full detail", "16 ms, 2 samples per bit", "32 ms, whole DMX frame, clean signals only"])
        self.assertEqual([w.short for w in window.WINDOWS],
                         ["8 ms · 4 samples per bit", "16 ms · 2 samples per bit", "32 ms · 1 sample per bit"])
        for w in window.WINDOWS:                    # the decoder is the one scopedecode gives that rate
            self.assertEqual(scopedecode.decoder_for(w.sample_rate), (w.decoder, w.samples_per_bit))
            self.assertIn(w.timebase_text, command_table.TIMEBASES)
            self.assertEqual(str(command_table.build_set(window.TIMEBASE, w.timebase_text)),
                             f":HORizontal:SCALe {w.timebase_text}")

    def test_what_a_choice_asks_the_scope_for(self):
        w16 = window.BY_KEY["16ms"]
        self.assertEqual(window.requests(w16, FakeState(**{":ACQuire:DEPMem": "8K"})), [(":HORizontal:SCALe", "1.0ms")])
        self.assertEqual(window.requests(w16, FakeState()), [(":HORizontal:SCALe", "1.0ms")])
        self.assertEqual(window.requests(window.BY_KEY["32ms"], FakeState(**{":ACQuire:DEPMem": "4K"})),
                         [(":ACQuire:DEPMem", "8K"), (":HORizontal:SCALe", "2.0ms")])

    def test_what_the_scope_is_set_to_is_read_from_its_numbers(self):
        cases = [((1_000_000, 8000, 500e-6), ("8 ms · 4 samples per bit", "8ms", "reference")),
                 ((500_000, 8000, 1e-3), ("16 ms · 2 samples per bit", "16ms", "amp2")),
                 ((250_000, 8000, 2e-3), ("32 ms · 1 sample per bit", "32ms", "mid1")),
                 ((500_000, 4000, 500e-6), ("8 ms · 2 samples per bit", None, "amp2")),      # 4 k of memory
                 ((1_250_000, 4000, 200e-6), ("3.20 ms · 5 samples per bit", None, "reference")),
                 ((2_500_000, 8000, 200e-6), ("3.20 ms · 10 samples per bit", None, "reference")),
                 ((625_000, 8000, 800e-6), ("12.8 ms · 2.5 samples per bit, no decoder", None, "")),
                 ((125_000, 8000, 5e-3), ("64 ms · 0.5 samples per bit, no decoder", None, ""))]
        for (rate, depth, timebase), (text, key, decoder) in cases:
            now = window.describe(rate, depth, timebase)
            self.assertEqual((now.text, now.window.key if now.window else None, now.decoder), (text, key, decoder))
        self.assertIsNone(window.current(None))

    def test_every_note_is_one_line_with_the_write_ups_numbers(self):
        notes = {w.key: w.note for w in window.WINDOWS}
        self.assertEqual(notes, {
            "8ms": "Every byte and limit is checked. Holds about 177 DMX slots: a longer frame is cut off.",
            "16ms": "Live bus: 98.5 % of bytes right, 1.4 % flagged, none wrong without a flag.",
            "32ms": "Live bus: 5.4 % of bytes flagged, 0.16 % wrong unflagged, 1 % missing. Not for RDM."})
        details = {w.key: w.detail for w in window.WINDOWS}
        for key, words in {"8ms": ("4 samples per bit", "177 DMX slots", "22.7 ms"),
                           "16ms": ("98.5 %", "1.4 % were flagged (0.4 % wrong)", "none wrong without a flag", "0.08 % missing",
                                    "21 of 22 RDM messages", "not counted as bus errors"),
                           "32ms": ("1 sample per bit", "3583 of 3583", "5.4 % of the bytes were flagged",
                                    "0.16 % wrong without a flag", "1 % missing", "32 of 44 RDM messages",
                                    "Not for RDM replies", "no limit is judged")}.items():
            self.assertNotIn(chr(10), details[key])
            for word in words:
                self.assertIn(word, details[key])
        self.assertEqual(sorted(window.SOURCES), sorted(notes))

    @not_published
    def test_the_numbers_are_those_of_the_write_up(self):
        """The figures quoted stand in analysis/low_rate_decode.md and desktop_app_features.md as quoted."""
        folder = os.path.join(helpers.PROJECT, "analysis")
        paths = [os.path.join(folder, name) for name in ("low_rate_decode.md", "desktop_app_features.md")]
        if not all(os.path.isfile(p) for p in paths):
            self.skipTest("the write-ups are not there")
        with open(paths[0], encoding="utf-8") as f:
            low = f.read()
        with open(paths[1], encoding="utf-8") as f:
            features = f.read()
        self.assertIn("NEW (9), frozen decoders | 1256 / 2512 | 90.2 / 0.1 / 1.1 / **4.8** / 3.8 | "
                      "98.5 / 1.0 / 0.4 / **0** / 0.08 |", low)                 # 2 per bit, amp2: 1.0 + 0.4 flagged
        self.assertIn("| 93.5 / 5.0 / 0.4 / **0.16** / 1.0 |", low)             # 1 per bit, mid1: 5.0 + 0.4 flagged
        self.assertIn("| RDM messages right, NEW | 22 / 44 | 3 | 21 (+1) | 7 | 32 | 24 |", low)
        self.assertIn("`mid1` 3583, `amp1` 3583 right", low)
        self.assertIn("real drift over 22.7 ms", low)
        self.assertIn("not for RDM replies", low)
        self.assertIn("8 ms ≈ 177 DMX slots", features)

    def test_a_reduced_rate_says_so(self):
        self.assertEqual(window.caution(4), "")
        self.assertIn("not counted as bus errors", window.caution(2))
        self.assertIn("no limit is judged", window.caution(1))


@NEED
class GeneratorFrames(unittest.TestCase):
    """The scope's own DMX test signal, really sampled at the three rates: the app picks the decoder
    by the capture's rate and reads every whole frame right, without a flag."""

    def test_the_decoder_follows_the_capture(self):
        for rate, name, spb in (("1M", "reference", 4), ("500k", "amp2", 2), ("250k", "mid1", 1)):
            decoded = decoding.decode_capture(gen(rate, 0), "A")
            self.assertEqual((decoded.decoder, decoded.samples_per_bit, decoded.inverted), (name, spb, True))

    def test_whole_frames_at_2_and_1_samples_per_bit(self):
        whole = {"500k": 0, "250k": 0}
        for rate in whole:
            for k in range(6):
                capture = gen(rate, k)
                result = analyse(capture, decoding.DecoderSettings("A", "auto"))
                for p, m, row in zip(result.decoded.packets, result.measured.packets, result.rows):
                    self.assertEqual(m.problems, [], f"{rate} {k}")
                    self.assertFalse(row.is_error)
                    if p.packet.kind is PacketKind.DMX and p.packet.complete:
                        whole[rate] += 1
                        self.assertEqual(p.packet.data, FRAME)
                        self.assertEqual((m.flagged, m.doubts, row.state, row.check), (0, [], rows.OK, "ok"))
        self.assertEqual(whole, {"500k": 6, "250k": 18})          # one whole frame in 16 ms, three in 32 ms


@NEED
class FlagsAreNotErrors(unittest.TestCase):
    """The eight captures of a working bus, thinned to 2 and 1 samples per bit at every phase: at
    full rate none of them breaks a limit, so whatever the low-rate decoders make of them must not
    come out as an error anywhere."""

    def results(self):
        for k in range(1, 9):
            for step in (2, 4):
                for phase in range(step):
                    capture = thinned(k, step, phase, number=100 * k + 10 * step + phase)
                    yield (k, step, phase), capture, analyse(capture, decoding.DecoderSettings("A", "auto"))

    def test_no_error_in_measurements_rows_boxes_or_hunt(self):
        flagged = doubtful = 0
        settings = hunt.HuntSettings()
        for where, capture, result in self.results():
            self.assertEqual(result.errors, 0, where)
            self.assertEqual(hunt.match(settings, result.decoded, result.measured), [], where)
            self.assertNotIn("bad", [b.style for b in result.lane.bytes + result.lane.fields + result.lane.packets], where)
            for p, m, row in zip(result.decoded.packets, result.measured.packets, result.rows):
                marked = sum(f is not ByteFlag.OK for f in p.packet.flags)
                self.assertEqual((m.problems, m.flagged, row.flagged, row.is_error, m.is_nack), ([], marked, marked, False, False))
                flagged += marked
                if marked:
                    doubtful += 1
                    self.assertTrue(m.doubts and m.doubts[0].code == "flagged")
                    self.assertEqual((row.state, row.check), (rows.PART, f"{marked} byte{'s' if marked > 1 else ''} uncertain"))
                    self.assertTrue(row.is_doubt)
            boxes = [b for b in result.lane.bytes if b.style == "doubt"]
            self.assertEqual(len(boxes), sum(m.flagged for m in result.measured.packets), where)
            self.assertTrue(all(b.text.endswith("?") for b in boxes))
        self.assertEqual((flagged, doubtful), (FLAGGED, DOUBTFUL))

    def test_a_checksum_that_does_not_add_up_is_a_doubt_not_an_error(self):
        """Capture 1 at 1 sample per bit, first phase: the request reads with a wrong checksum (at
        full rate it is right)."""
        result = analyse(thinned(1, 4, 0), decoding.DecoderSettings("A", "auto"))
        request = result.measured.packets[0]
        self.assertIs(result.decoded.packets[0].packet.rdm.checksum_ok, False)
        self.assertEqual([q.code for q in request.doubts], ["flagged", "checksum", "framing"])
        self.assertEqual(request.problems, [])
        detail = rows.detail(result.decoded, result.measured, 1)
        self.assertEqual((detail.checksum, detail.checksum_state), ("checksum unsure", rows.PART))
        self.assertIn(("Reading", "4 of 31 bytes uncertain"), detail.fields)
        self.assertEqual([role for _, role in detail.hex if role == "bad"], [])
        self.assertIn("doubt", [role for _, role in detail.hex])

    def test_statistics_count_flags_apart_and_no_error(self):
        stats = SessionStats()
        for where, capture, result in self.results():
            stats.add(capture, result.measured)
        for key, sender in stats.senders.items():
            self.assertIn(key, ("controller", "7FF1:00000102", "7FF1:00000101"))    # no sender made from a doubtful header
            for stat in sender.timing.values():
                self.assertEqual((stat.low, stat.high), (0, 0))
        self.assertEqual((stats.flagged, stats.uncertain), (FLAGGED, UNCERTAIN))
        self.assertEqual(stats.uncertain_text(), f"{UNCERTAIN} packets with flagged or doubtful bytes ({FLAGGED} bytes flagged) "
                                                 "at 2 or 1 samples per bit: shown, not counted as errors")
        again = SessionStats.from_json(stats.to_json())
        self.assertEqual((again.flagged, again.uncertain, again.uncertain_text()),
                         (stats.flagged, stats.uncertain, stats.uncertain_text()))
        self.assertEqual(SessionStats().uncertain_text(), "")

    def test_full_rate_is_as_it_was(self):
        for k in range(1, 9):
            result = analyse(ah.real_capture(k), decoding.DecoderSettings("A", "auto"))
            self.assertEqual([(m.flagged, m.doubts) for m in result.measured.packets], [(0, [])] * len(result.rows))
            self.assertNotIn("doubt", [b.style for b in result.lane.bytes + result.lane.packets])


class TimingAtReducedRates(unittest.TestCase):
    """Made-up records: at 2 samples per bit a break that is too short is still an error when the
    packet carries no flag; at 1 sample per bit nothing is judged."""

    BURSTS = [synth.Burst(400.0, synth.dmx_packet(range(1, 61)), break_us=80.0, high=70, low=-30)]

    def test_two_samples_per_bit_judges_timing_on_clean_packets(self):
        result = analyse(made_up(self.BURSTS, 2))
        (m,), (row,) = result.measured.packets, result.rows
        self.assertEqual((result.decoded.decoder, m.flagged, m.doubts), ("amp2", 0, []))
        self.assertEqual([(q.code, q.text) for q in m.problems], [("break", "break 80 µs")])
        self.assertEqual((row.state, row.check, row.is_error), (rows.BAD, "break 80 µs", True))

    def test_one_sample_per_bit_judges_nothing(self):
        capture = made_up(self.BURSTS, 1)
        result = analyse(capture)
        (m,), (row,) = result.measured.packets, result.rows
        self.assertEqual((result.decoded.decoder, m.problems), ("mid1", []))
        self.assertEqual([(q.code, q.text) for q in m.doubts], [("break", "break 80 µs")])
        self.assertEqual((row.state, row.check, row.is_error, row.measured),
                         (rows.PART, "break unsure", False, "at 1 sample per bit: not counted"))
        stats = SessionStats()
        stats.add(capture, result.measured)
        self.assertEqual(stats.senders, {})                     # nothing judged, nothing recorded
        self.assertEqual(stats.uncertain, 1)

    def test_full_rate_still_calls_it_an_error(self):
        result = analyse(made_up(self.BURSTS, 4))
        self.assertEqual([q.text for q in result.measured.packets[0].problems], ["break 80 µs"])

    def test_a_flagged_slot_at_one_sample_per_bit(self):
        """A sample half way between the levels in slot 10: the decoder flags the byte, the row says so."""
        capture = made_up([synth.Burst(400.0, synth.dmx_packet(range(1, 61)), high=70, low=-30)], 1, noise=0)
        result = analyse(capture)
        slot10 = result.decoded.packets[0].bytes[10]
        codes = capture.ch1.copy()
        other = capture.ch2.copy()
        codes[slot10.start + 3] = 22                            # (70 - 30) / 2 + 2: a weak decision
        other[slot10.start + 3] = 18
        result = analyse(Capture.from_codes(codes, other, sample_rate=250_000, offset=-20, offset2=-20))
        (m,), (row,) = result.measured.packets, result.rows
        self.assertEqual(result.decoded.packets[0].packet.flags[10], ByteFlag.UNCERTAIN)
        self.assertEqual((m.flagged, row.check, row.state, row.is_error), (1, "1 byte uncertain", rows.PART, False))
        self.assertEqual([b.text for b in result.lane.bytes if b.style == "doubt"], ["0A?"])
        self.assertIn("· 1 uncertain", result.lane.packets[0].text)


class SlotTable(unittest.TestCase):
    @NEED
    def test_a_whole_frame_at_one_sample_per_bit(self):
        result = analyse(gen("250k", 0), decoding.DecoderSettings("A", "auto"))
        view = slots.view(result.decoded, result.measured)
        self.assertEqual([(f.packet, f.slots, f.whole) for f in view.frames], [(2, 180, True), (3, 180, True), (4, 180, True), (5, 110, False)])
        frame = view.chosen
        self.assertEqual((frame.packet, frame.start_code, frame.slots, frame.flagged), (2, 0, 180, 0))
        self.assertEqual([(r.slot, r.value, r.flagged) for r in frame.rows], [(k, k, False) for k in range(1, 181)])
        self.assertEqual(frame.window_text, "Slots 1–180 of 180: the whole frame is inside this 32 ms window.")
        self.assertEqual(view.before, 50)
        self.assertEqual(view.lines, [
            "Slots 1–180 of 180: the whole frame is inside this 32 ms window.",
            "4 frames in this window, 3 of them whole, all 3 with the same values.",
            "50 bytes came before the first break: the window opens inside a frame, their slot numbers are not known.",
            "Refresh rate 122 Hz: 8.19 ms from this frame's break to the next frame's.",    # 180 slots, break, MAB
            "Read at 1 sample per bit: no slot of this frame is flagged."])
        first = frame.rows[0]
        self.assertEqual(result.decoded.packets[1].bytes[1].start, first.start)

    @NEED
    def test_the_same_frame_in_the_shorter_windows(self):
        view = slots.view(*self.both(gen("500k", 0)))
        self.assertEqual((view.chosen.slots, view.chosen.whole, view.before), (180, True, 174))
        self.assertEqual(view.lines[0], "Slots 1–180 of 180: the whole frame is inside this 16 ms window.")
        self.assertEqual(view.lines[-1], "Read at 2 samples per bit: no slot of this frame is flagged.")
        view = slots.view(*self.both(gen("1M", 0)))
        self.assertEqual((view.chosen.slots, view.chosen.whole), (155, False))
        self.assertEqual(view.lines[0], "Slots 1–155 are inside this 8 ms window; the frame runs on past its end.")
        self.assertEqual(len(view.lines), 2)                    # and the bytes before the first break; nothing on flags

    @staticmethod
    def both(capture):
        result = analyse(capture, decoding.DecoderSettings("A", "auto"))
        return result.decoded, result.measured

    def test_a_512_slot_frame_fits_32_ms(self):
        values = [(3 * k) & 0xFF for k in range(1, 513)]
        capture = made_up([synth.Burst(900.0, synth.dmx_packet(values), high=70, low=-30)], 1)
        view = slots.view(*self.both(capture))
        frame = view.chosen
        self.assertEqual((frame.slots, frame.whole, frame.flagged, view.before), (512, True, 0, 0))
        self.assertEqual([r.value for r in frame.rows], values)
        self.assertEqual(view.lines, ["Slots 1–512 of 512: the whole frame is inside this 32 ms window.",
                                      "Read at 1 sample per bit: no slot of this frame is flagged."])
        # the same frame does not fit 16 ms or 8 ms
        for spb, seen, length in ((2, 336, "16 ms"), (4, 155, "8 ms")):
            frame = slots.view(*self.both(made_up([synth.Burst(900.0, synth.dmx_packet(values), high=70, low=-30)], spb))).chosen
            self.assertEqual((frame.slots, frame.whole), (seen, False))
            self.assertEqual(frame.window_text, f"Slots 1–{seen} are inside this {length} window; the frame runs on past its end.")

    def test_flagged_slots_are_named(self):
        capture = made_up([synth.Burst(400.0, synth.dmx_packet(range(1, 61)), high=70, low=-30)], 1, noise=0)
        result = analyse(capture)
        codes, other = capture.ch1.copy(), capture.ch2.copy()
        for slot in (10, 31):
            at = result.decoded.packets[0].bytes[slot].start + 3
            codes[at], other[at] = 22, 18
        result = analyse(Capture.from_codes(codes, other, sample_rate=250_000, offset=-20, offset2=-20))
        view = slots.view(result.decoded, result.measured)
        self.assertEqual([(r.slot, r.flag) for r in view.chosen.rows if r.flagged], [(10, "uncertain"), (31, "uncertain")])
        self.assertEqual(view.chosen.flagged, 2)
        self.assertEqual(view.lines[-1], "Read at 1 sample per bit: slots 10 and 31 are flagged, their values are not to be trusted.")

    def test_no_frame(self):
        capture = ah.sim_capture("sim NACK")
        view = slots.view(*self.both(capture))
        self.assertEqual([f.slots for f in view.frames], [59])
        empty = made_up([], 4)
        result = analyse(empty)
        view = slots.view(result.decoded, result.measured)
        self.assertEqual((view.frames, view.chosen), ([], None))
        self.assertEqual(view.lines, ["No DMX frame with a break in this capture."])


class SimulatorAtLongWindows(unittest.TestCase):
    """What the simulated scope plays at 1 ms/div and slower, so that the long windows can be tried."""

    @not_published
    def test_the_plan_at_slow_timebases(self):
        sim = simbench.BenchSim(realistic=False)
        names = [r.name for r in sim.loaded]
        self.assertEqual(sim.slow_plan(), [])                                 # 500 us/div: the demo set as before
        self.assertEqual(names[sim.plan(1)], "sim ok transaction")
        sim.s["tb"] = 18                                                       # 1 ms/div: 16 ms
        self.assertEqual([names[k] for k in sim.slow_plan()],
                         ["sim long 512 slots", "sim long universe", "gen_dmx_inverted_500k_0"] + list(simbench.REAL_NAMES))
        self.assertEqual([names[sim.plan(k)] for k in (1, 2, 3, 4)],
                         ["sim long 512 slots", "sim long universe", "gen_dmx_inverted_500k_0", "bus_rdm_1M_1"])
        sim.s["tb"] = 19                                                       # 2 ms/div: 32 ms
        self.assertEqual([names[k] for k in sim.slow_plan()][:3],
                         ["sim long 512 slots", "sim long universe", "gen_dmx_inverted_250k_0"])
        own = simbench.BenchSim(records=simbench.demo_records()[:2], realistic=False)
        own.s["tb"] = 19
        self.assertEqual(own.slow_plan(), [])                                 # a simulator given its own records plays those

    @NEED
    def test_the_generator_records_are_the_real_samples_on_the_b_wire(self):
        for name, a, b, rate in simbench.long_records():
            if not name.startswith("gen_"):
                self.assertEqual((len(a), rate), (32_000, 1_000_000))
                continue
            raw = ah.real_codes(name).astype(int)
            self.assertEqual(rate, {"gen_dmx_inverted_500k_0": 500_000, "gen_dmx_inverted_250k_0": 250_000}[name])
            self.assertEqual(len(set((b.astype(int) - raw).tolist())), 1)     # moved to B's place, nothing else
            self.assertEqual(len(set((a.astype(int) + b.astype(int)).tolist())), 1)   # A is its mirror image
            capture = Capture.from_codes(a, b, sample_rate=rate, offset=simbench.A_ZERO, offset2=simbench.B_ZERO)
            decoded = decoding.decode_capture(capture)                         # A - B, polarity found
            self.assertEqual((decoded.signal, decoded.inverted), ("A-B", False))
            whole = [p for p in decoded.packets if p.packet.kind is PacketKind.DMX and p.packet.complete]
            self.assertEqual([p.packet.data for p in whole], [FRAME] * (1 if rate == 500_000 else 3))


class LoopChangesASetting(ah.AppCase):
    """CaptureLoop.change: a setting asked for while the loop runs is sent between two shots, with the
    scope running, through ScopeState.request - and what the loop holds is put back as before."""

    def running(self, sim=None):
        client, sim = self.make_client(sim)
        state = ScopeState(client)
        loop = CaptureLoop(client, state)
        loop.headRead.connect(state.update_head)
        self.captures, self.ended, self.problems = [], [], []
        loop.captured.connect(self.captures.append)
        loop.finished.connect(self.ended.append)
        loop.problem.connect(self.problems.append)
        return client, sim, state, loop

    def test_the_timebase_between_two_shots(self):
        client, sim, state, loop = self.running()
        self.assertFalse(loop.change([(":HORizontal:SCALe", "2.0ms")]))     # not running: the caller asks the scope itself
        loop.start()
        ah.pump(lambda: len(self.captures) >= 2)
        before = len(sets(sim))
        self.assertTrue(loop.change([(":HORizontal:SCALe", "2.0ms")]))
        self.assertTrue(loop.changing)
        ah.pump(lambda: not loop.changing and self.captures[-1].sample_rate == 250_000, "a capture at the new timebase")
        sent = sets(sim)[before:]
        at = sent.index(":HORizontal:SCALe 2.0ms")
        self.assertEqual(sent[at - 1:at + 2], [":TRIGger:SWEep AUTo", ":HORizontal:SCALe 2.0ms", ":TRIGger:SWEep SINGle"])
        self.assertEqual(sent.count(":HORizontal:SCALe 2.0ms"), 1)          # sent once
        self.assertEqual(state.requests, [(":HORizontal:SCALe", "2.0ms")])  # through the one way a setting is written
        self.assertEqual(state.value(":HORizontal:SCALe"), 2e-3)            # ... and read back
        self.assertRegex(state.notes[":HORizontal:SCALe"].text, r"^read back 2 ms in \d+ ms$")
        newest = self.captures[-1]
        self.assertEqual((newest.timebase, newest.depth, newest.duration), (2e-3, 8000, (8000 - 32) / 250_000))
        self.assertIn("sweep Single (was Auto)", loop.changes)
        loop.stop()
        ah.pump(lambda: self.ended)
        self.assertEqual((self.ended, self.problems), ([""], []))
        self.assertEqual((sim.s["sweep"], sim.s["stopped"], sim.dec["mem_both"], sim.s["tb"]), ("AUTo", False, False, 19))
        self.assertEqual(sim.crashes, [])

    def test_a_scope_that_was_in_single_sweep_runs_freely_for_the_change_only(self):
        client, sim, state, loop = self.running()
        sim.s["sweep"] = "SINGle"
        sim._stop()
        held = []
        loop.changesChanged.connect(lambda: held.append(list(loop.changes)))
        loop.start()
        ah.pump(lambda: len(self.captures) >= 1)
        loop.change([(":HORizontal:SCALe", "1.0ms")])
        ah.pump(lambda: not loop.changing and self.captures[-1].sample_rate == 500_000)
        self.assertIn(["memory read both channels (was CH1)", "sweep Auto while a setting is changed (was Single)"], held)
        self.assertNotIn("sweep Auto while a setting is changed (was Single)", loop.changes)
        loop.stop()
        ah.pump(lambda: self.ended)
        self.assertEqual((sim.s["sweep"], sim.s["stopped"], sim.dec["mem_both"]), ("SINGle", True, False))

    def test_stopping_in_the_middle_of_a_change_still_puts_everything_back(self):
        client, sim, state, loop = self.running()
        loop.start()
        ah.pump(lambda: len(self.captures) >= 1)
        loop.change([(":HORizontal:SCALe", "1.0ms")])
        ah.pump(lambda: loop.phase == "changing")
        loop.stop()
        ah.pump(lambda: self.ended)
        self.assertEqual((sim.s["sweep"], sim.s["stopped"], sim.dec["mem_both"]), ("AUTo", False, False))
        self.assertFalse(loop.changing)
        self.assertEqual(loop.changes, [])

    def test_two_settings_in_the_order_given(self):
        client, sim, state, loop = self.running()
        sim.s["depth"] = "4K"
        loop.start()
        ah.pump(lambda: len(self.captures) >= 1)
        self.assertEqual(self.captures[0].depth, 4000)
        loop.change([(":ACQuire:DEPMem", "8K"), (":HORizontal:SCALe", "1.0ms")])
        ah.pump(lambda: not loop.changing and self.captures[-1].depth == 8000 and self.captures[-1].sample_rate == 500_000)
        sent = [c for c in sets(sim) if c.startswith((":ACQ", ":HOR"))]
        self.assertEqual(sent, [":ACQuire:DEPMem 8K", ":HORizontal:SCALe 1.0ms"])
        loop.stop()
        ah.pump(lambda: self.ended)


class OnTheBench(BenchCase):
    def cards(self, bench):
        return {key: (card.current, card.waiting) for key, card in bench.view.settings.window_cards.items()}

    def test_the_three_choices_with_their_notes_and_what_the_scope_is_at(self):
        bench, sim = self.make_bench()
        s = bench.view.settings
        self.assertEqual([(card.title, card.note) for card in s.window_cards.values()],
                         [(w.title, w.note) for w in window.WINDOWS])
        self.assertEqual([card.toolTip() for card in s.window_cards.values()], [w.detail for w in window.WINDOWS])
        self.assertEqual(self.cards(bench), {"8ms": (True, False), "16ms": (False, False), "32ms": (False, False)})
        self.assertEqual(s.sections["window"]._summary_text, "8 ms · 4 samples per bit")
        self.assertEqual(sets(sim), [])                           # looking sends nothing

    def test_choosing_a_window_sets_the_timebase_and_shows_the_read_back(self):
        sim = simbench.BenchSim(realistic=True)                   # the scope's pace, so the wait can be seen
        bench, sim = self.make_bench(sim, link=dict(time_scale=1.0, min_gap=0.010, set_settle=0.05))
        s = bench.view.settings
        s.window_cards["16ms"].click()
        ah.pump_for(0.02)
        self.assertEqual(self.cards(bench), {"8ms": (True, False), "16ms": (False, True), "32ms": (False, False)})
        self.assertEqual(s.window_note.text.text(), "sent, waiting for the read-back")
        self.assertEqual(s.steppers[":HORizontal:SCALe"].text(), "1 ms")        # the same setting, the same wait
        self.assertTrue(s.steppers[":HORizontal:SCALe"].waiting)
        s.window_cards["32ms"].click()                            # a second click while one is on its way: nothing more
        ah.pump(lambda: bench.windows.asked is None and not bench.state.pending)
        self.assertEqual(sets(sim), [":HORizontal:SCALe 1.0ms"])
        self.assertEqual(self.cards(bench), {"8ms": (False, False), "16ms": (True, False), "32ms": (False, False)})
        self.assertRegex(s.window_note.text.text(), r"^read back 1 ms in \d+ ms$")
        self.assertEqual(s.sections["window"]._summary_text, "16 ms · 2 samples per bit")
        ah.pump(lambda: bench.state.head is not None and bench.state.head.sample_rate == 500_000)
        self.assertEqual(bench.windows.current().window.key, "16ms")
        s.window_cards["16ms"].click()                            # already there: nothing is sent
        ah.pump_for(0.05)
        self.assertEqual(sets(sim), [":HORizontal:SCALe 1.0ms"])

    def test_four_k_of_memory_is_none_of_the_three_and_a_choice_asks_for_eight(self):
        bench, sim = self.make_bench()
        s = bench.view.settings
        s.segments[":ACQuire:DEPMem"].button("4K").click()
        ah.pump(lambda: not bench.state.pending and bench.state.head.depth == 4000)
        ah.pump(lambda: s.window_note.text.text().startswith("The scope is at"))
        self.assertEqual(s.window_note.text.text(), "The scope is at 8 ms · 2 samples per bit: none of the three.")
        self.assertEqual(self.cards(bench), {"8ms": (False, False), "16ms": (False, False), "32ms": (False, False)})
        s.window_cards["8ms"].click()
        ah.pump(lambda: bench.windows.asked is None and not bench.state.pending)
        self.assertEqual(sets(sim), [":ACQuire:DEPMem 4K", ":ACQuire:DEPMem 8K", ":HORizontal:SCALe 500us"])
        ah.pump(lambda: self.cards(bench)["8ms"] == (True, False))

    def test_a_stopped_scope_keeps_its_timebase_and_the_app_says_why(self):
        bench, sim = self.make_bench()
        bench.view.toolbar.run.click()
        ah.pump(lambda: bench.state.run_status == "STOP")
        bench.view.settings.window_cards["32ms"].click()
        ah.pump(lambda: bench.windows.asked is None and not bench.state.pending)
        self.assertEqual(sets(sim), [":RUNNing STOP", ":HORizontal:SCALe 2.0ms"])     # asked once, not repeated
        self.assertEqual(self.cards(bench)["8ms"], (True, False))
        self.assertIn("The scope kept 500 µs per division. It takes a slower timebase only while it runs",
                      bench.view.hint.text.text())
        self.assertIn("asked for 2 ms", bench.view.settings.window_note.text.text())

    def test_in_the_capture_loop_the_next_captures_have_the_new_window(self):
        bench, sim = self.make_bench()
        v = bench.view
        v.toolbar.mode.button("loop").click()
        self.loop_to(bench, 2)
        self.assertTrue(v.settings.sections["window"].is_open)
        v.settings.window_cards["32ms"].click()
        ah.pump(lambda: bench.windows.asked is None and bench.history.latest.sample_rate == 250_000,
                "a capture of 32 ms")
        self.assertTrue(bench.loop.running)                       # the loop went on by itself
        self.assertEqual(self.cards(bench)["32ms"], (True, False))
        capture = bench.history.latest
        self.assertEqual((capture.timebase, capture.depth), (2e-3, 8000))
        self.assertEqual(bench.analysis(capture).decoded.decoder, "mid1")
        self.assertIn("sweep Single (was Auto)", v.hint.text.text())
        self.assertFalse(v.settings.sections["trigger"].is_open)  # folded away in the loop: its line says what is held
        self.assertEqual(v.settings.sections["trigger"]._summary_text, "CH1 ↓ 800 mV · sweep held")
        self.stop_loop(bench)
        ah.pump(lambda: v.settings.sections["trigger"]._summary_text == "CH1 · Falling · 800 mV")
        self.assertEqual((sim.s["sweep"], sim.s["stopped"], sim.dec["mem_both"], sim.s["tb"]), ("AUTo", False, False, 19))
        self.assertEqual([c for c in sets(sim) if c.startswith(":HOR")], [":HORizontal:SCALe 2.0ms"])
        self.assertEqual(sim.crashes, [])

    def test_a_whole_512_slot_frame_at_32_ms(self):
        bench, sim = self.make_bench()
        v = bench.view
        sim.fixed_record = sim.index_of("sim long 512 slots")
        v.settings.window_cards["32ms"].click()
        ah.pump(lambda: bench.windows.asked is None and not bench.state.pending)
        v.toolbar.mode.button("loop").click()
        self.loop_to(bench, 1)
        self.stop_loop(bench)
        result = bench.analysis(bench.history.current)
        self.assertEqual((result.decoded.decoder, result.decoded.samples_per_bit), ("mid1", 1))
        self.assertEqual([row[2:] for row in v.results.packets.table.rows_text()],
                         [["ok", "DMX", "start 00 · 512 slots"], ["ok", "RDM GET", "→ 7FF1:00000101 DEVICE_INFO"],
                          ["ok", "RDM reply", "← 7FF1:00000101 ACK, 19 bytes"]])
        self.assertEqual(v.results.packets.caution.text(), window.caution(1))
        self.assertFalse(v.results.packets.caution.isHidden())
        self.assertIn("250 kSa/s · 1 sample per bit", v.plot.info.texts())
        self.assertTrue(v.plot.overview.label().endswith("· 32 ms"))
        v.results.tabs["slots"].click()
        page = v.results.slots
        self.assertIs(v.results.stack.currentWidget(), page)
        self.assertEqual(page.lines(), ["Slots 1–512 of 512: the whole frame is inside this 32 ms window.",
                                        "Read at 1 sample per bit: no slot of this frame is flagged."])
        table = page.table.rows_text()
        self.assertEqual(len(table), 512)
        self.assertEqual(table[0], ["1", "3", "03", "1 %", "ok"])
        self.assertEqual(table[511], ["512", "0", "00", "0 %", "ok"])
        self.assertEqual([r[1] for r in table], [str(value) for value in simbench.FULL_UNIVERSE])
        self.assertEqual(v.results.tabs["slots"].text(), "DMX  512")
        page.table.rowChosen.emit(300)                            # a slot: there on the waveform
        t0, t1 = v.plot.view()
        row = result.slots.chosen.rows[299]
        self.assertTrue(t0 < row.start / 250_000 < row.end / 250_000 < t1)
        self.assertLess(t1 - t0, 6 * 44e-6)
        self.assertEqual(bench.selected, 1)

    @not_published
    def test_a_real_bus_capture_at_16_ms_flags_without_errors(self):
        """bus_rdm_1M_5, thinned 2:1 by the simulator as the experiment thinned it."""
        bench, sim = self.make_bench()
        v = bench.view
        sim.fixed_record = sim.index_of("bus_rdm_1M_5")
        v.settings.window_cards["16ms"].click()
        ah.pump(lambda: bench.windows.asked is None and not bench.state.pending)
        v.toolbar.log.button.click()
        v.toolbar.hunt.button.click()
        v.toolbar.mode.button("loop").click()
        self.loop_to(bench, 3)
        self.stop_loop(bench)
        result = bench.analysis(bench.history.current)
        self.assertEqual(result.decoded.decoder, "amp2")
        flagged = sum(m.flagged for m in result.measured.packets)
        self.assertGreater(flagged, 0)
        self.assertEqual(result.errors, 0)
        page = v.results.packets
        self.assertFalse(page.chips["flagged"].isHidden())
        doubtful = sum(r.is_doubt for r in result.rows)
        self.assertEqual(page.chips["flagged"].text(), f"Uncertain  {doubtful}")
        self.assertTrue(page.chips["errors"].text().endswith("0"))
        page.chips["flagged"].click()
        self.assertTrue(all("uncertain" in row[2] or "unsure" in row[2] for row in page.table.rows_text()))
        self.assertEqual(len(page.table.rows_text()), doubtful)
        self.assertEqual(len([b for b in v.plot.lane._lane.bytes if b.style == "doubt"]), flagged)
        # the session: nothing of it is an error, a hit, or a red mark
        self.assertEqual((bench.log.errors, bench.hunt.hits, bench.history.pinned), (0, 0, 0))
        self.assertFalse(any(c.extra.get("errors") for c in bench.history.captures))
        self.assertEqual(bench.stats.flagged, flagged * bench.history.taken)
        v.results.tabs["stats"].click()
        self.assertEqual(v.results.stats.table.rows_text()[-1], [bench.stats.uncertain_text()])
        self.assertIn("not counted as errors", bench.stats.uncertain_text())

    def test_at_8_ms_nothing_speaks_of_flags(self):
        bench, sim = self.make_bench()
        sim.fixed_record = 0
        bench.view.toolbar.mode.button("loop").click()
        self.loop_to(bench, 1)
        self.stop_loop(bench)
        page = bench.view.results.packets
        self.assertTrue(page.chips["flagged"].isHidden() and page.caution.isHidden())
        self.assertIn("1 MSa/s · 8000 points", bench.view.plot.info.texts())
        bench.view.results.tabs["slots"].click()
        self.assertEqual(bench.view.results.slots.lines(),
                         ["Slots 1–59 are inside this 8 ms window; the frame runs on past its end."])
        self.assertEqual(bench.stats.uncertain_text(), "")


if __name__ == "__main__":
    unittest.main()
