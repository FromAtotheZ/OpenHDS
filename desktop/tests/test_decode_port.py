"""scopedecode against the code it was ported from, experiments/low_rate/lowrate.py: the same levels,
the same events and the same packets, sample for sample, on every capture the experiment's device
figures rest on and on the live-bus captures thinned 2:1 and 4:1 at every phase."""
import unittest

import numpy as np

import decode_data as dd
import scopedecode
from scopedecode import ByteFlag, PacketKind, decoders, levels

if dd.missing():
    raise unittest.SkipTest(dd.missing())
lr = dd.lowrate()


def ours(lv):
    return None if lv is None else (lv.low, lv.high, lv.released, lv.mark_threshold)


def theirs(lv):
    return None if lv is None else (lv.L, lv.H, lv.Z, lv.thr_fw)


def stream(raw, inverted):
    """What lowrate.py is given: the samples as integers, negated for an inverted line."""
    x = raw.astype(np.int64)
    return -x if inverted else x


def whole(names):
    """(label, raw samples, inverted) for each capture: whole and without its tail, in the right
    polarity and in the wrong one."""
    for name in names:
        for cut in (0, dd.TAIL):
            for inverted in (False, True):
                raw = dd.raw(name)
                yield f"{name} cut {cut} inverted {inverted}", raw[:len(raw) - cut], inverted


def thinned(step):
    """Every 1 MSa/s capture with only every `step`-th sample kept, at every phase."""
    for name in dd.GEN["1M"] + dd.BUS:
        raw = dd.raw(name)[:-dd.TAIL]
        for phase in range(step):
            yield f"{name} every {step}th from {phase}", raw[phase::step], name.startswith("gen")


def full_rate():
    yield from whole(dd.GEN["1M"] + dd.BUS)


def two_per_bit():
    yield from whole(dd.GEN["500k"])
    yield from thinned(2)


def one_per_bit():
    yield from whole(dd.GEN["250k"])
    yield from thinned(4)


class LevelEstimates(unittest.TestCase):
    def test_both_estimates_and_the_released_bus_mask_on_every_stream(self):
        n = with_released = 0
        for group in (full_rate(), two_per_bit(), one_per_bit()):
            for label, raw, inverted in group:
                x = stream(raw, inverted)
                self.assertEqual(ours(levels.cluster_levels(x)), theirs(lr.levels(x)), label)
                mine, ref = levels.peak_levels(x), lr.levels2(x)
                self.assertEqual(ours(mine), theirs(ref), label)
                if ref is not None:
                    mask = levels.released_mask(x, mine)
                    self.assertTrue(np.array_equal(mask, lr.released_mask(x, ref)), label)
                    with_released += bool(mask.any())
                n += 1
        self.assertEqual(n, 4 * 14 + 4 * 6 + 2 * 14 + 4 * 6 + 4 * 14)
        self.assertGreater(with_released, 40)              # the live bus is released between its packets

    def test_no_two_levels(self):
        for x in (np.zeros(500, dtype=np.int64), np.full(500, -37, dtype=np.int64), np.zeros(0, dtype=np.int64)):
            self.assertIsNone(lr.levels(x))
            self.assertIsNone(levels.cluster_levels(x))
            self.assertIsNone(lr.levels2(x))
            self.assertIsNone(levels.peak_levels(x))


class Decoders(unittest.TestCase):
    def same(self, mine, ref, label):
        events, cut_at = mine
        self.assertEqual([tuple(e) for e in events], ref, label)
        self.assertTrue(cut_at is None or 0 <= cut_at, label)
        return len(ref)

    def test_reference_on_every_full_rate_capture(self):
        n = events = 0
        for label, raw, inverted in full_rate():
            x = stream(raw, inverted)
            events += self.same(decoders.reference_decode(x, levels.cluster_levels(x), 4),
                                lr.gold_decode(x, lr.levels(x), 4), label)
            n += 1
        self.assertEqual(n, 56)
        self.assertGreater(events, 5000)

    def test_amp2_on_every_500k_capture_and_every_2_to_1_thinning(self):
        n = events = 0
        for label, raw, inverted in two_per_bit():
            x = stream(raw, inverted)
            events += self.same(decoders.amp2_decode(x, levels.peak_levels(x)), lr.amp2_decode(x, lr.levels2(x)), label)
            n += 1
        self.assertEqual(n, 24 + 28)
        self.assertGreater(events, 5000)

    def test_mid1_on_every_250k_capture_and_every_4_to_1_thinning(self):
        n = events = 0
        for label, raw, inverted in one_per_bit():
            x = stream(raw, inverted)
            ref = lr.amp1_decode(x, lr.levels2(x), track=False, slipflag=False)
            events += self.same(decoders.mid1_decode(x, levels.peak_levels(x)), ref, label)
            n += 1
        self.assertEqual(n, 24 + 56)
        self.assertGreater(events, 10000)

    def test_made_up_noisy_signals(self):
        """Paths the captures may not take: framing errors, a released bus, spikes, slow edges, a
        sample clock that drifts against the bits."""
        rng = np.random.default_rng(20261201)
        decoded = 0
        seen = set()
        for k in range(240):
            spb = (4, 5, 2, 1)[k % 4]
            x = dd.random_signal(rng, spb)
            label = f"signal {k} at {spb} per bit"
            if spb >= 4:
                lv, ref_lv = levels.cluster_levels(x), lr.levels(x)
                self.assertEqual(ours(lv), theirs(ref_lv), label)
                if lv is None:
                    continue
                mine, ref = decoders.reference_decode(x, lv, spb), lr.gold_decode(x, ref_lv, spb)
            else:
                lv, ref_lv = levels.peak_levels(x), lr.levels2(x)
                self.assertEqual(ours(lv), theirs(ref_lv), label)
                if lv is None:
                    continue
                if spb == 2:
                    mine, ref = decoders.amp2_decode(x, lv), lr.amp2_decode(x, ref_lv)
                else:
                    mine, ref = decoders.mid1_decode(x, lv), lr.amp1_decode(x, ref_lv, track=False, slipflag=False)
            self.same(mine, ref, label)
            decoded += 1
            seen.update((spb, e[0], e[4]) for e in ref)
        self.assertGreater(decoded, 200)
        for spb in (4, 5, 2, 1):                           # every decoder met bytes, framing errors and breaks
            for kind in "BXK":
                self.assertIn((spb, kind, ""), seen)
        self.assertIn((2, "B", "W"), seen)                 # and the weak decisions of the two low-rate decoders
        self.assertIn((1, "B", "W"), seen)


class Packets(unittest.TestCase):
    """decode(), the entry point, against lowrate.packets() and lowrate.rdm_cs() on the same stream."""

    FLAG = {("B", ""): ByteFlag.OK, ("B", "W"): ByteFlag.UNCERTAIN, ("X", ""): ByteFlag.FRAMING_ERROR,
            ("X", "W"): ByteFlag.FRAMING_ERROR}

    def compare(self, label, raw, inverted, rate, events):
        packets = scopedecode.decode(raw, rate, inverted=inverted)
        ref = lr.packets(events)
        self.assertEqual(len(packets), len(ref), label)
        us = 1e6 / rate
        for p, q in zip(packets, ref):
            self.assertEqual(list(p.data), q["bytes"], label)
            self.assertEqual(p.kind is not PacketKind.NO_BREAK, q["brk"], label)
            own = events[q["first"]:q["first"] + len(q["bytes"])]
            self.assertEqual(list(p.flags), [self.FLAG[e[0], e[4]] for e in own], label)
            if q["brk"]:
                before = events[:q["first"]]
                k = [e for e in before if e[0] == "K"][-1]
                self.assertEqual(p.start, k[2], label)
                if k[2] > (1 if rate == 1_000_000 else 0):
                    self.assertEqual(p.break_us, (k[3] - k[2]) * us, label)
                else:                                      # low from the first sample on: length not known
                    self.assertIsNone(p.break_us, label)
                self.assertEqual(p.mab_us, (own[0][2] - k[3]) * us, label)
                self.assertEqual(before[-1][0], "M", label)
                if before[-1][1] < 255:                    # the experiment's own figure, where it is not clipped
                    self.assertEqual(p.mab_us, before[-1][1], label)
            else:
                self.assertEqual((p.start, p.break_us, p.mab_us), (q["t"], None, None), label)
            checksum = lr.rdm_cs(q)
            if p.kind is PacketKind.RDM and len(p.data) >= 24:
                self.assertEqual(p.rdm.checksum_ok, {1: True, 0: False, -1: None}[checksum], label)
            else:
                self.assertIsNone(p.rdm, label)
                self.assertEqual(checksum, -1, label)
            if checksum != -1:
                self.assertTrue(p.complete, label)
        return len(packets), sum(f is ByteFlag.UNCERTAIN for p in packets for f in p.flags)

    def test_packets_at_four_two_and_one_sample_per_bit(self):
        totals = np.zeros(2, dtype=int)                    # packets, doubtful bytes
        for label, raw, inverted in full_rate():
            x = stream(raw, inverted)
            totals += self.compare(label, raw, inverted, 1_000_000, lr.gold_decode(x, lr.levels(x), 4))
        self.assertEqual(tuple(totals), (100, 0))          # the reference decoder has no weak decisions
        for label, raw, inverted in two_per_bit():
            x = stream(raw, inverted)
            totals += self.compare(label, raw, inverted, 500_000, lr.amp2_decode(x, lr.levels2(x)))
        for label, raw, inverted in one_per_bit():
            x = stream(raw, inverted)
            events = lr.amp1_decode(x, lr.levels2(x), track=False, slipflag=False)
            totals += self.compare(label, raw, inverted, 250_000, events)
        self.assertEqual(tuple(totals), (440, 273))        # doubtful bytes: the thinned live captures and
        #                                                    the streams decoded in the wrong polarity


if __name__ == "__main__":
    unittest.main()
