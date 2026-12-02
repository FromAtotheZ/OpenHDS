"""The figures of analysis/low_rate_decode.md that the listed captures give, with scopedecode doing
the decoding. Scoring is the experiment's own (lowrate.score against lowrate's truth), and the stored
results in experiments/low_rate/results are compared row by row where they exist.

Not here, because the captures behind them are outside the list this package was built on: the
TUNE / HOLD figures (October captures in fw/test/data), the synthetic frames, the live bus at
500 kSa/s and 250 kSa/s, and the reference totals over all 32 captures (1406 bytes, 34 complete RDM
messages). The ninth live capture of the write-up's NEW group, bus_probe_hunt_hit_1M, is not read
either: where a NEW figure needs it, its rows are taken from the stored results/emulated.csv."""
import csv
import os
import re
import unittest

import numpy as np

import decode_data as dd
import scopedecode
from scopedecode import ByteFlag, PacketKind, decoders, levels

if dd.missing() or dd.missing_results():
    raise unittest.SkipTest(dd.missing() or dd.missing_results())
lr = dd.lowrate()

COUNTS = ("ref", "right", "right_flag", "wrong_flag", "wrong_silent", "missing", "extra", "extra_flag",
          "brk_ref", "brk_found", "brk_extra", "rdm_ref", "rdm_ok", "rdm_ok_wrong")


def events_of(spb, x):
    """The decoder the entry point picks for this many samples per bit, with the levels it gives it."""
    if spb >= 4:
        return decoders.reference_decode(x, levels.cluster_levels(x), spb)[0]
    if spb == 2:
        return decoders.amp2_decode(x, levels.peak_levels(x))[0]
    return decoders.mid1_decode(x, levels.peak_levels(x))[0]


def add(total, r):
    for k in COUNTS:
        total[k] = total.get(k, 0) + r[k]


def only(**nonzero):
    return {k: nonzero.get(k, 0) for k in COUNTS}


class Generator(unittest.TestCase):
    """'Device captures of the generator (measured, no rate error)', results/device.txt."""

    def test_slots_right_as_the_write_up_scores_them(self):
        """From the first complete break to 32 samples before the end of the record, against the known
        frame: 574 of 574 at 1 MSa/s, 1240 of 1240 at 500 kSa/s, 3583 of 3583 at 250 kSa/s; and the
        1 MSa/s records with every 2nd sample (2 phases) 1148, every 4th (4 phases) 2296."""
        totals = {}
        for rate, spb in (("1M", 4), ("500k", 2), ("250k", 1)):
            ts = 4.0 / spb
            for name in dd.GEN[rate]:
                x = dd.codes(name, inverted=True)
                _, truth = lr.device_truth(x, ts)
                t0 = min(e[2] for e in truth if e[0] == "K" and e[2] >= 0)
                t_hi = (len(x) - dd.TAIL) * ts
                r = lr.score(truth, events_of(spb, x), np.arange(len(x)) * ts, 4.0, t_lo=t0 - 8.0, t_hi=t_hi)
                add(totals.setdefault((spb, "as captured"), {}), r)
                if spb != 4:
                    continue
                for m in (2, 1):
                    step = 4 // m
                    for phase in range(step):
                        y = x[phase::step]
                        pos = (phase + np.arange(len(y)) * step) * ts
                        r = lr.score(truth, events_of(m, y), pos, 4.0, t_lo=t0 - 8.0, t_hi=t_hi)
                        add(totals.setdefault((m, "thinned"), {}), r)
        self.assertEqual(totals, {
            (4, "as captured"): only(ref=574, right=574, brk_ref=6, brk_found=6),
            (2, "as captured"): only(ref=1240, right=1240, brk_ref=9, brk_found=9),
            (1, "as captured"): only(ref=3583, right=3583, brk_ref=24, brk_found=24),
            (2, "thinned"): only(ref=1148, right=1148, brk_ref=12, brk_found=12),
            (1, "thinned"): only(ref=2296, right=2296, brk_ref=24, brk_found=24),
        })

    def test_the_same_counts_through_the_entry_point(self):
        """decode() on the record without its last 32 samples: every byte of every packet that starts
        with a break is the frame's byte, none is flagged, and there are 574, 1240 and 3583 of them.
        The generator's break is 176 us and its mark after break 12 us at every rate."""
        for rate, expected in (("1M", 574), ("500k", 1240), ("250k", 3583)):
            slots = 0
            for name in dd.GEN[rate]:
                packets = scopedecode.decode(dd.raw(name)[:-dd.TAIL], dd.RATES[rate], inverted=True)
                framed = [p for p in packets if p.kind is not PacketKind.NO_BREAK]
                self.assertTrue(framed, name)
                self.assertLessEqual(len(packets) - len(framed), 1, name)      # the slots before the first break
                for p in framed:
                    self.assertIs(p.kind, PacketKind.DMX, name)
                    self.assertEqual(p.data, dd.FRAME[:len(p.data)], name)
                    self.assertEqual(set(p.flags), {ByteFlag.OK}, name)
                    self.assertEqual((p.break_us, p.mab_us), (176.0, 12.0), name)
                    self.assertEqual(p.complete, len(p.data) == len(dd.FRAME), name)
                    slots += len(p.data)
            self.assertEqual(slots, expected, rate)

    def test_no_sample_in_the_middle_half_of_the_swing(self):
        """'in 18 generator captures (144 000 samples) not one sample lies in the middle half of the swing'"""
        samples = between = 0
        for names in dd.GEN.values():
            for name in names:
                x = dd.codes(name, inverted=True)
                lv = levels.peak_levels(x)
                swing = lv.high - lv.low
                between += int(np.sum((x > lv.low + 0.25 * swing) & (x < lv.high - 0.25 * swing)))
                samples += len(x)
        self.assertEqual((samples, between), (144000, 0))


# results/reference.txt, the eight listed captures: (kind, bytes, checksum) of each packet under the
# full-rate reference decoder. None = no checksum to check (no break in front, or the reply is cut off).
REFERENCE = {
    "bus_rdm_1M_1": [("RDM", 31, True), ("RDM", 42, True)],
    "bus_rdm_1M_2": [("RDM", 32, True), ("RDM", 41, None)],
    "bus_rdm_1M_3": [("NO_BREAK", 12, None), ("RDM", 110, True)],
    "bus_rdm_1M_4": [("NO_BREAK", 2, None), ("RDM", 110, True)],
    "bus_rdm_1M_5": [("RDM", 38, True)],
    "bus_rdm_1M_6": [("RDM", 31, True)],
    "bus_rdm_1M_7": [("RDM", 33, True)],
    "bus_rdm_1M_8": [("NO_BREAK", 1, None), ("RDM", 86, None)],
}


def stored_reference():
    """{capture: [bytes of each packet as hex text]} from the `gold :` lines of results/reference.txt."""
    out = {}
    with open(os.path.join(dd.RESULTS, "reference.txt"), encoding="ascii") as f:
        lines = f.read().splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"NEW (bus_rdm_1M_\d) ", line)
        if not m:
            continue
        packets = []
        for token in lines[i + 1].split(":", 1)[1].split():
            if token.startswith("BRK("):
                packets.append([])
            elif not token.startswith("MAB("):
                if not packets:
                    packets.append([])
                packets[-1].append(token)
        out[m.group(1)] = [" ".join(p) for p in packets]
    return out


class LiveBusAtFullRate(unittest.TestCase):
    """'Reference (step 1)', results/reference.txt: the eight listed live captures at 1 MSa/s."""

    def decode(self, name):
        return scopedecode.decode(dd.raw(name)[:-dd.TAIL], 1_000_000)

    def test_packets_of_every_capture(self):
        ok = bad = cut = total = 0
        for name, expected in REFERENCE.items():
            packets = self.decode(name)
            got = [(p.kind.name, len(p.data), p.rdm.checksum_ok if p.rdm else None) for p in packets]
            self.assertEqual(got, expected, name)
            for p in packets:
                self.assertEqual(set(p.flags), {ByteFlag.OK}, name)             # "+0 with framing error"
                total += len(p.data)
                if p.kind is PacketKind.RDM:
                    ok += p.rdm.checksum_ok is True
                    bad += p.rdm.checksum_ok is False
                    cut += not p.complete
                    self.assertEqual(p.complete, p.rdm.checksum_ok is not None, name)
        # of the write-up's 34 complete messages (33 right), 9 cut off and 1406 bytes over 32 captures,
        # these eight hold:
        self.assertEqual((ok, bad, cut, total), (8, 0, 2, 569))

    def test_bytes_are_the_stored_ones(self):
        stored = stored_reference()
        self.assertEqual(sorted(stored), sorted(REFERENCE))
        for name in REFERENCE:
            self.assertEqual([p.data.hex(" ").upper() for p in self.decode(name)], stored[name], name)

    def test_the_message_the_scope_itself_read_with_a_bad_checksum(self):
        """'bus_rdm_1M_1 (the scope's own decode says "cs=BAD err", the reference is right)'"""
        self.assertIn("pd=8203021000 cs=BAD err", dd.scope_report("bus_rdm_1M_1"))
        first = self.decode("bus_rdm_1M_1")[0]
        self.assertEqual(first.rdm.parameter_data.hex().upper(), "8203021000")
        self.assertIs(first.rdm.checksum_ok, True)


# What scopedecode gets on the eight listed captures with every 2nd sample kept (2 phases, amp2) and
# every 4th (4 phases, mid1), scored against the full-rate reference. The same counts are the sum of
# the stored rows of results/emulated.csv for these captures.
AMP2_8 = dict(ref=1046, right=1027, right_flag=13, wrong_flag=5, wrong_silent=0, missing=1, extra=166, extra_flag=12,
              rdm_ref=16, rdm_ok=15)
MID1_8 = dict(ref=2092, right=2006, right_flag=56, wrong_flag=9, wrong_silent=4, missing=17, extra=26, extra_flag=198,
              rdm_ref=32, rdm_ok=24)
NINTH = "bus_probe_hunt_hit_1M"


class LiveBusThinned(unittest.TestCase):
    """'Real bus captures, samples dropped (dec)', the NEW row: results/emulated.csv."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(dd.RESULTS, "emulated.csv"), newline="", encoding="ascii") as f:
            rows = [r for r in csv.DictReader(f) if r["set"] == "NEW" and r["kind"] == "dec"
                    and r["decoder"] in ("amp2", "mid1")]
        cls.stored = {(r["capture"], int(r["spb"]), int(float(r["phase"]))): {k: int(r[k]) for k in COUNTS}
                      for r in rows}
        cls.scores = {}
        for name in dd.BUS:
            x, _, truth = lr.bus_truth(name, 4)                 # lowrate's own truth for the capture
            assert np.array_equal(x, dd.codes(name, dd.TAIL))
            for spb in (2, 1):
                step = 4 // spb
                for phase in range(step):
                    y, pos = lr.emulate(x, step, float(phase), 0, "zoh")
                    assert np.array_equal(y, x[phase::step])
                    cls.scores[name, spb, phase] = lr.score(truth, events_of(spb, y), pos, 4)

    def total(self, spb, with_ninth=False):
        total = {}
        for (name, n, phase), r in self.scores.items():
            if n == spb:
                add(total, r)
        if with_ninth:
            for (name, n, phase), r in self.stored.items():
                if n == spb and name == NINTH:
                    add(total, r)
        return total

    def test_every_run_equals_its_stored_row(self):
        self.assertEqual(len(self.stored), 9 * (2 + 4))
        self.assertEqual(len(self.scores), 8 * (2 + 4))
        for key, r in self.scores.items():
            self.assertEqual({k: r[k] for k in COUNTS}, self.stored[key], key)

    def test_totals_of_the_eight_listed_captures(self):
        amp2, mid1 = self.total(2), self.total(1)
        self.assertEqual({k: amp2[k] for k in AMP2_8}, AMP2_8)
        self.assertEqual({k: mid1[k] for k in MID1_8}, MID1_8)

    def percent(self, total, key):
        return 100.0 * total[key] / total["ref"]

    def test_with_the_ninth_capture_the_figures_of_the_write_up_come_out(self):
        """'98.5 % right, 1.0 % right but flagged, 0.4 % wrong and flagged, 0.08 % missing, no wrong byte
        unflagged; 21 of 22 RDM messages' at 2 samples per bit, and '93.5 / 5.0 / 0.4 / 0.16 / 1.0;
        32 of 44' at 1. The ninth capture's rows are the stored ones: it is not decoded here."""
        amp2, mid1 = self.total(2, with_ninth=True), self.total(1, with_ninth=True)
        self.assertEqual((amp2["ref"], mid1["ref"]), (1256, 2512))
        self.assertEqual([round(self.percent(amp2, k), 1) for k in ("right", "right_flag", "wrong_flag")],
                         [98.5, 1.0, 0.4])
        self.assertEqual((amp2["wrong_silent"], round(self.percent(amp2, "missing"), 2)), (0, 0.08))
        self.assertEqual((amp2["rdm_ok"], amp2["rdm_ref"]), (21, 22))
        self.assertEqual([round(self.percent(mid1, k), 1) for k in ("right", "right_flag", "wrong_flag", "missing")],
                         [93.5, 5.0, 0.4, 1.0])
        self.assertEqual(round(self.percent(mid1, "wrong_silent"), 2), 0.16)
        self.assertEqual((mid1["rdm_ok"], mid1["rdm_ref"]), (32, 44))

    def test_false_bytes_per_record_are_not_the_figures_of_the_write_up(self):
        """The write-up's row 'false bytes per record, NEW' says 9.9 (+0.7 flagged) for amp2 and
        0.7 (+5.9) for mid1. Those are the counts of results/emulated_v1.txt (178 +13 and 26 +212),
        made by the decoders as they were before two later changes; that code is not kept. lowrate.py
        as it is, and so this package, gives 9.2 (+0.7) and 0.7 (+5.6): results/emulated.txt."""
        amp2, mid1 = self.total(2, with_ninth=True), self.total(1, with_ninth=True)
        self.assertEqual((amp2["extra"], amp2["extra_flag"], mid1["extra"], mid1["extra_flag"]), (166, 12, 26, 200))
        self.assertEqual([round(v, 1) for v in (amp2["extra"] / 18, amp2["extra_flag"] / 18)], [9.2, 0.7])
        self.assertEqual([round(v, 1) for v in (mid1["extra"] / 36, mid1["extra_flag"] / 36)], [0.7, 5.6])
        with open(os.path.join(dd.RESULTS, "emulated_v1.txt"), encoding="ascii") as f:
            new = f.read().split("NEW captures", 1)[1].split("HOLD captures", 1)[0]
        dec2 = new.split("2 sample(s) per bit, emulation dec", 1)[1].split("emulation zoh", 1)[0]
        dec1 = new.split("1 sample(s) per bit, emulation dec", 1)[1].split("emulation zoh", 1)[0]
        self.assertRegex(dec2, r"amp2 .*false bytes 178 \(\+13 flagged\)")
        self.assertRegex(dec1, r"mid1 .*false bytes 26 \(\+212 flagged\)")


if __name__ == "__main__":
    unittest.main()
