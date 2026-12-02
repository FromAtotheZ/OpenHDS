"""The two public hooks an application needs from scopelink, so that it need not reach into
private parts: watching the traffic of a Link (`observe`), and giving the simulator capture records
to play (`SimScope.load_records`)."""
import struct
import time
import unittest

import numpy as np

import helpers
from scopelink import parsers
from scopelink.sim import Record, SimScope


def ask(sim, data):
    sim.feed(data)
    return sim.take()


def frame(reply):
    n = struct.unpack_from("<I", reply)[0]
    assert len(reply) == 4 + n, (n, len(reply))
    return reply[4:]


class Observe(helpers.LinkCase):
    def test_an_observer_gets_every_line_of_the_log(self):
        seen = []
        link, sim = self.make(connect=False, observer=lambda mark, text: seen.append((mark, text)))
        link.connect().result(helpers.WAIT)
        self.assertEqual(link.query(":CH1:SCALe").result(helpers.WAIT), "1e+00")
        self.assertEqual(link.set(":CH1:COUPling", "AC").result(helpers.WAIT), "AC")
        link.close()
        sent = [text for mark, text in seen if mark == ">"]
        self.assertEqual(sent, ["*IDN?", ":MODel?", ":DECode?", ":CH1:SCALe?", ":CH1:COUPling AC", ":CH1:COUPling?"])
        self.assertIn(("<", "1e+00"), seen)
        states = [text.split(":")[0] for mark, text in seen if mark == "--"]
        self.assertEqual(states, ["connecting", "connected", "closed"])
        # the same lines, in the same order, as the log file holds
        lines = [line.split(" ", 2)[1:] for line in self.log_text().splitlines()]
        self.assertEqual([tuple(line) for line in lines], seen)

    def test_the_observer_is_an_option_of_connect_sim_too(self):
        import os
        import tempfile
        import scopelink
        fd, path = tempfile.mkstemp(suffix=".log")
        os.close(fd)
        self.addCleanup(os.remove, path)
        seen = []
        link = scopelink.connect_sim(scopelink.SimScope(), observer=lambda mark, text: seen.append(mark),
                                     log_path=path, time_scale=0.03, min_gap=0.001)
        self.addCleanup(link.close)
        link.ready.result(helpers.WAIT)
        self.assertEqual(seen.count(">"), 3)

    def test_a_broken_observer_does_not_stop_the_link(self):
        calls = []

        def broken(mark, text):
            calls.append(mark)
            raise RuntimeError("a bug in the GUI")
        link, sim = self.make(observer=broken)
        self.assertEqual(link.query(":CH1:SCALe").result(helpers.WAIT), "1e+00")
        self.assertEqual(calls[-2:], [">", "<"])
        self.assertEqual(link.state.value, "connected")
        self.assertNotIn("a bug in the GUI", self.log_text())

    def test_troubles_and_dropped_bytes_are_observed_too(self):
        seen = []
        link, sim = self.make(observer=lambda mark, text: seen.append((mark, text)))
        sim.stray(b"7\n")
        link.query(":CH1:SCALe").result(helpers.WAIT)
        self.assertTrue(any(mark == "~" and "stray" in text for mark, text in seen), seen)
        sim.drop_replies(1)
        with self.assertRaises(Exception):
            link.query(":CH1:SCALe").result(helpers.WAIT)
        self.assertTrue(any(mark == "!!" and "timeout" in text for mark, text in seen), seen)


def pair(depth=8000, seed=3):
    """Two made-up channels: a slow square on CH1, a ramp on CH2."""
    rng = np.random.default_rng(seed)
    a = np.where((np.arange(depth) // 500) % 2 == 0, 60, -20) + rng.integers(-1, 2, depth)
    b = (np.arange(depth) * 100 // depth) - 50
    return a.astype(np.int8), b.astype(np.int8)


def single_shot(sim):
    ask(sim, b":TRIGger:SWEep SINGle")
    for _ in range(4):
        if ask(sim, b":TRIGger:STATus?") == b"STOP\n":
            return True
    return False


def memory(sim, word=b"BOTH"):
    ask(sim, b":MEMory " + word)
    return np.frombuffer(frame(ask(sim, b":MEMory?")), dtype=np.int8)


class Records(unittest.TestCase):
    def loaded(self, records=None, **kw):
        sim = SimScope(**kw)
        a, b = pair()
        sim.load_records(records if records is not None else [Record(a, b, name="one")])
        ask(sim, b":ACQuire:DEPMem 8K")
        ask(sim, b":HORizontal:SCALe 500us")                 # 8K at 500 us/div: 1 MSa/s, the record's own rate
        return sim, a, b

    def test_a_single_shot_reads_the_record_back_code_for_code(self):
        sim, a, b = self.loaded()
        self.assertTrue(single_shot(sim))
        raw = memory(sim)
        self.assertEqual(len(raw), 16000)
        self.assertTrue(np.array_equal(raw[0::2], a) and np.array_equal(raw[1::2], b))
        self.assertTrue(np.array_equal(memory(sim, b"CH2"), b))
        self.assertEqual(sim.shots, 1)
        self.assertEqual(sim.crashes, [])

    def test_the_records_come_round_in_turn_and_a_plan_can_choose(self):
        a, b = pair()
        records = [Record(np.full(8000, k * 10, dtype=np.int8), b, name=f"r{k}") for k in range(3)]
        sim, _, _ = self.loaded(records)
        seen = []
        for _ in range(5):
            self.assertTrue(single_shot(sim))
            seen.append(int(memory(sim)[0]))
        self.assertEqual(seen, [0, 10, 20, 0, 10])

        class Planned(SimScope):
            def plan(self, shot):                             # the record that shot 1, 2, ... stops on
                return 2 if shot % 2 else 0
        sim = Planned()
        sim.load_records(records)
        ask(sim, b":ACQuire:DEPMem 8K")
        ask(sim, b":HORizontal:SCALe 500us")
        seen = []
        for _ in range(4):
            single_shot(sim)
            seen.append(int(memory(sim)[0]))
        self.assertEqual(seen, [20, 0, 20, 0])

    def test_volts_per_division_position_and_coupling_act_on_what_is_served(self):
        sim, a, b = self.loaded()
        ask(sim, b":CH1:SCALe 2V")                             # half the height
        ask(sim, b":CH2:OFFSet 1.00")                          # one division (25 counts) up
        single_shot(sim)
        raw = memory(sim)
        self.assertTrue(bool(np.all(np.abs(raw[0::2] - a / 2) <= 0.51)))
        self.assertTrue(np.array_equal(raw[1::2], b + 25))
        sim = self.loaded()[0]
        ask(sim, b":CH1:COUPling GND")
        single_shot(sim)
        self.assertEqual(set(memory(sim)[0::2].tolist()), {0})

    def test_the_zero_line_and_scale_a_record_was_taken_with(self):
        a, b = pair()
        sim = SimScope()
        sim.load_records([Record(a, b, scale=(2.0, 1.0), zero=(10, -30))])
        ask(sim, b":ACQuire:DEPMem 8K")
        ask(sim, b":HORizontal:SCALe 500us")
        single_shot(sim)                                       # the simulator: 1 V/div, zero in the middle
        raw = memory(sim)
        self.assertTrue(np.array_equal(raw[0::2], np.clip((a.astype(int) - 10) * 2, -128, 127)))
        self.assertTrue(np.array_equal(raw[1::2], np.clip(b.astype(int) + 30, -128, 127)))

    def test_a_record_with_one_channel(self):
        a, _ = pair()
        sim, _, _ = self.loaded([Record(a)])
        single_shot(sim)
        raw = memory(sim)
        self.assertTrue(np.array_equal(raw[0::2], a))
        self.assertEqual(set(raw[1::2].tolist()), {0})

    def test_the_live_screen_shows_a_record(self):
        sim, a, b = self.loaded()
        head = parsers.parse_head(frame(ask(sim, b":DATa:WAVe:SCReen:HEAD?")))
        self.assertEqual(head.run_status, "TRIG")
        wave = parsers.parse_waveform(frame(ask(sim, b":DATa:WAVe:SCReen:CH1?")), head, 1)
        self.assertTrue(wave.envelope)
        self.assertGreater(float(wave.v_max.max()), 2.0)       # 60 counts at 1 V/div
        self.assertLess(float(wave.v_min.min()), -0.6)

    def test_nothing_on_the_line_never_triggers(self):
        sim, a, b = self.loaded()
        sim.triggers = False
        self.assertFalse(single_shot(sim))
        self.assertEqual(ask(sim, b":TRIGger:STATus?"), b"READy\n")
        self.assertEqual(sim.shots, 0)
        sim.triggers = True
        self.assertTrue(single_shot(sim))

    def test_the_live_record_changes_with_time_and_can_be_chosen(self):
        b = pair()[1]
        records = [Record(np.full(8000, k * 20, dtype=np.int8), b) for k in range(3)]
        sim, _, _ = self.loaded(records)
        sim.live_period = 0.01
        seen = set()
        end = time.perf_counter() + 0.5
        while len(seen) < 3 and time.perf_counter() < end:
            seen.add(frame(ask(sim, b":DATa:WAVe:SCReen:CH1?"))[0])
        self.assertEqual(seen, {0, 20, 40})

        class Fixed(SimScope):
            def live_record(self):
                return 2
        sim = Fixed()
        sim.load_records(records)
        self.assertEqual(set(frame(ask(sim, b":DATa:WAVe:SCReen:CH1?"))), {40})

    def test_without_records_the_test_signals_are_as_before(self):
        sim = SimScope()
        self.assertEqual(sim.loaded, ())
        single_shot(sim)
        raw = memory(sim, b"CH1")
        self.assertEqual(len(raw), 4000)
        self.assertGreater(int(raw.max()) - int(raw.min()), 40)   # the 2 V sine at 1 V/div

    def test_bad_records_are_refused_when_loaded(self):
        sim = SimScope()
        a, b = pair()
        for bad in ([Record(a, b[:100])], [Record(a.astype(float) / 3)], [Record(np.zeros((2, 4), dtype=np.int8))],
                    [Record(np.zeros(0, dtype=np.int8))], [Record(a, sample_rate=0)]):
            with self.assertRaises(ValueError):
                sim.load_records(bad)
        self.assertEqual(sim.loaded, ())


if __name__ == "__main__":
    unittest.main()
