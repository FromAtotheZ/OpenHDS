"""The spectrum's arithmetic, with no scope and no window: the five windows and their corrections (a
sine of amplitude A reads A / sqrt 2 volts rms, so 20 log10 of that in dBV, under every window),
power averaging, the peak list (interpolated frequency, level without scalloping), THD with its
refusals, SINAD and ENOB, and the records taken from a capture or a live frame.

Everything is checked on made-up signals of known amplitude and frequency."""
import math
import unittest

import helpers  # noqa: F401  (puts desktop/ on the import path)
import numpy as np

from scopeapp import spectrum, units
from scopeapp.capture import Capture

RATE = 1_000_000.0
N = 8000
KEYS = [key for key, _ in spectrum.WINDOWS]
TAPERED = [k for k in KEYS if k != "rect"]


def tone(freq, amplitude=1.0, n=N, rate=RATE, phase=0.3):
    t = np.arange(n) / rate
    return amplitude * np.cos(2 * np.pi * freq * t + phase)


def record(volts, rate=RATE, **kw):
    return spectrum.Record(np.asarray(volts, dtype=float), rate, **kw)


def db(x):
    return 10 * math.log10(x)


class Hertz(unittest.TestCase):
    def test_frequencies_as_the_ui_prints_them(self):
        self.assertEqual([units.hertz(f) for f in (0, 62.5, 125, 10_000, 125_490, 500_000, 1_000_000)],
                         ["0 Hz", "62.5 Hz", "125 Hz", "10.0 kHz", "125 kHz", "500 kHz", "1.00 MHz"])
        self.assertEqual(units.hertz(10_002.3, 5), "10.002 kHz")
        self.assertEqual(units.hertz(999.96), "1.00 kHz")
        self.assertEqual(units.hertz(None), "–")


class Settings(unittest.TestCase):
    def test_the_choices_and_what_is_turned_away(self):
        settings = spectrum.Settings()
        self.assertEqual((settings.source, settings.window, settings.average, settings.scale), ("ch1", "hann", 1, "dbv"))
        for key, value in (("source", "diff"), ("window", "flattop"), ("average", 16), ("scale", "vrms")):
            self.assertTrue(settings.choose(key, value))
            self.assertEqual(getattr(settings, key), value)
        for key, value in (("source", "ch3"), ("window", "kaiser"), ("average", 8), ("scale", "dbm"), ("colour", "red")):
            self.assertFalse(settings.choose(key, value))
        self.assertEqual((settings.source, settings.window, settings.average, settings.scale), ("diff", "flattop", 16, "vrms"))


class Windows(unittest.TestCase):
    def test_the_five_windows_in_the_order_offered(self):
        self.assertEqual(spectrum.WINDOWS, (("rect", "Rect"), ("hann", "Hann"), ("hamming", "Hamming"),
                                            ("blackman", "Blackman"), ("flattop", "Flat-top")))
        self.assertEqual(spectrum.AVERAGES, (1, 4, 16, 64))

    def test_coherent_gain_and_noise_bandwidth_are_the_textbook_ones(self):
        expected = {"rect": (1.0, 1.0), "hann": (0.5, 1.5), "hamming": (0.54, 1.3628), "blackman": (0.42, 1.7268),
                    "flattop": (0.2156, 3.7702)}
        for key, (gain, enbw) in expected.items():
            w = spectrum.window(key)
            self.assertAlmostEqual(w.coherent_gain(N), gain, places=3, msg=key)
            self.assertAlmostEqual(w.enbw(N), enbw, places=3, msg=key)

    def test_a_window_is_the_periodic_form_and_peaks_at_one(self):
        for key in TAPERED:
            values = spectrum.window(key).values(N)
            self.assertEqual(len(values), N)
            self.assertAlmostEqual(float(values.max()), 1.0, places=2, msg=key)
            self.assertAlmostEqual(float(values[1]), float(values[-1]), places=12, msg=key)     # symmetric about N/2


class Levels(unittest.TestCase):
    def test_a_sine_on_a_bin_reads_its_rms_under_every_window(self):
        bin_width = RATE / N
        for key in KEYS:
            s = spectrum.compute(record(tone(80 * bin_width, 2.0)), key)
            self.assertEqual((s.n, s.window, s.count), (N, key, 1))
            self.assertAlmostEqual(s.bin_width, bin_width)
            k = int(np.argmax(s.power))
            self.assertEqual(k, 80)
            self.assertAlmostEqual(s.freq[k], 80 * bin_width)
            self.assertAlmostEqual(math.sqrt(s.power[k]), 2.0 / math.sqrt(2), places=6, msg=key)
            self.assertAlmostEqual(s.values("dbv")[k], 20 * math.log10(2.0 / math.sqrt(2)), places=4, msg=key)
            self.assertAlmostEqual(s.values("vrms")[k], math.sqrt(2.0), places=6, msg=key)

    def test_the_band_runs_from_zero_to_half_the_sample_rate(self):
        s = spectrum.compute(record(tone(10_000)), "hann")
        self.assertEqual(len(s.freq), N // 2 + 1)
        self.assertEqual((s.freq[0], s.freq[-1]), (0.0, RATE / 2))

    def test_dc_is_taken_out_and_said_apart(self):
        s = spectrum.compute(record(tone(10_000, 0.5) + 2.0), "hann")
        self.assertAlmostEqual(s.dc, 2.0, places=3)
        self.assertLess(s.power[0], 1e-6)
        self.assertGreater(np.argmax(s.power), 3)

    def test_white_noise_sums_to_its_variance_under_every_window(self):
        rng = np.random.default_rng(7)
        sigma = 0.1
        noise = rng.normal(0, sigma, N)
        for key in KEYS:
            s = spectrum.compute(record(noise), key)
            total = float(s.power[1:].sum()) / s.enbw
            self.assertAlmostEqual(total / sigma ** 2, 1.0, delta=0.06, msg=key)

    def test_noise_floor_is_the_median_per_bin(self):
        rng = np.random.default_rng(3)
        s = spectrum.compute(record(rng.normal(0, 0.1, N) + tone(50_000, 1.0)), "hann")
        floor = spectrum.floor(s)
        self.assertAlmostEqual(floor, float(np.median(s.power[spectrum.window("hann").lobe + 1:])), delta=floor * 0.05)
        self.assertLess(floor, 1e-4)

    def test_a_record_too_short_is_refused(self):
        with self.assertRaises(ValueError):
            spectrum.compute(record(np.zeros(8)), "hann")
        with self.assertRaises(ValueError):
            spectrum.window("kaiser")


class Averaging(unittest.TestCase):
    def noisy(self, seed, key="hann", **kw):
        rng = np.random.default_rng(seed)
        return spectrum.compute(record(tone(20_000, 1.0) + rng.normal(0, 0.05, N), **kw), key)

    def test_power_is_averaged_and_the_noise_settles(self):
        one = self.noisy(1)
        many = spectrum.average([self.noisy(seed) for seed in range(16)])
        self.assertEqual(many.count, 16)
        noise = slice(400, 3000)                                # far from the tone

        def spread(s):
            return float(np.std(spectrum.dbv(s.power[noise])))
        self.assertGreater(spread(one), 4.0)                    # one record: the floor wanders by 5 dB or so
        self.assertLess(spread(many), spread(one) / 3)
        tone_bin = int(round(20_000 / one.bin_width))
        self.assertAlmostEqual(db(many.power[tone_bin]), db(one.power[tone_bin]), delta=0.1)
        mean = np.mean([self.noisy(seed).power for seed in range(16)], axis=0)
        np.testing.assert_allclose(many.power, mean)

    def test_one_spectrum_averages_to_itself(self):
        one = self.noisy(1)
        same = spectrum.average([one])
        np.testing.assert_array_equal(same.power, one.power)
        self.assertEqual(same.count, 1)

    def test_what_is_said_of_the_records_carries_over(self):
        a = self.noisy(1, clipped=False, volts_per_code=0.04)
        b = self.noisy(2, clipped=True, volts_per_code=0.08)
        both = spectrum.average([a, b])
        self.assertTrue(both.clipped)
        self.assertEqual(both.volts_per_code, 0.08)             # the coarser step
        self.assertAlmostEqual(both.dc, (a.dc + b.dc) / 2)

    def test_spectra_that_do_not_match_are_not_averaged(self):
        a = self.noisy(1)
        for other in (self.noisy(2, "flattop"), spectrum.compute(record(tone(20_000)[:4000]), "hann"),
                      spectrum.compute(record(tone(20_000), rate=RATE / 2), "hann")):
            with self.assertRaises(ValueError):
                spectrum.average([a, other])
        with self.assertRaises(ValueError):
            spectrum.average([])


class Peaks(unittest.TestCase):
    def test_tones_are_listed_strongest_first_with_their_frequency_and_level(self):
        rng = np.random.default_rng(5)
        volts = tone(10_000, 1.0) + tone(23_300, 0.3, phase=1.0) + tone(151_700, 0.1, phase=2.0) + rng.normal(0, 0.002, N)
        s = spectrum.compute(record(volts), "hann")
        found = spectrum.peaks(s, 5)
        self.assertEqual(len(found), 3)                         # the noise has none that stands out
        for peak, (freq, amplitude) in zip(found, ((10_000, 1.0), (23_300, 0.3), (151_700, 0.1))):
            self.assertLess(abs(peak.frequency - freq), 0.05 * s.bin_width)
            self.assertAlmostEqual(peak.dbv, 20 * math.log10(amplitude / math.sqrt(2)), delta=0.05)
            self.assertAlmostEqual(peak.vrms, amplitude / math.sqrt(2), delta=amplitude * 0.01)
            self.assertEqual(peak.bin, int(round(freq / s.bin_width)))
        self.assertEqual(len(spectrum.peaks(s, 2)), 2)

    def test_between_two_bins_the_frequency_is_better_than_a_bin_and_the_level_has_no_scalloping(self):
        bin_width = RATE / N
        for offset in (0.0, 0.17, 0.37, 0.5):
            freq = (80 + offset) * bin_width
            for key in KEYS:
                s = spectrum.compute(record(tone(freq, 1.0)), key)
                peak = spectrum.peaks(s, 1)[0]
                good = key in ("hann", "hamming", "blackman")
                self.assertLess(abs(peak.frequency - freq) / bin_width, 0.05 if good else 0.2, msg=(key, offset))
                self.assertAlmostEqual(peak.dbv, db(0.5), delta=0.5 if key == "rect" else 0.05, msg=(key, offset))

    def test_the_bin_value_itself_does_scallop(self):
        """What the curve shows is the bin: half a bin off, Hann reads 1.4 dB low there (the peak list does not)."""
        bin_width = RATE / N
        s = spectrum.compute(record(tone(80.5 * bin_width, 1.0)), "hann")
        self.assertAlmostEqual(float(spectrum.dbv(s.power).max()), db(0.5) - 1.42, delta=0.05)

    def test_noise_alone_has_no_peak(self):
        rng = np.random.default_rng(11)
        for key in KEYS:
            self.assertEqual(spectrum.peaks(spectrum.compute(record(rng.normal(0, 0.1, N)), key), 5), [], key)

    def test_a_tone_in_the_lobe_of_dc_is_not_a_peak(self):
        s = spectrum.compute(record(tone(2 * RATE / N, 1.0)), "hann")
        self.assertEqual(spectrum.peaks(s, 5), [])

    def test_the_sidelobes_of_a_noise_free_tone_are_not_peaks(self):
        """With no noise the floor is far down and a tone's sidelobes stand out of it; their lobe would hold
        the tone's own energy. Two peaks' lobes may not overlap: within two lobes the weaker is the
        stronger one's skirt."""
        bin_width = RATE / N
        volts = tone(80.3 * bin_width, 1.0) + tone(239.04 * bin_width, 0.1, phase=0.4)
        for key in TAPERED:
            s = spectrum.compute(record(volts), key)
            self.assertEqual([p.bin for p in spectrum.peaks(s, 5)], [80, 239], key)

    def test_two_tones_a_few_lobes_apart_are_both_found(self):
        bin_width = RATE / N
        s = spectrum.compute(record(tone(100 * bin_width) + tone(110.3 * bin_width, 0.5, phase=0.9)), "hann")
        found = spectrum.peaks(s, 5)
        self.assertEqual([p.bin for p in found[:2]], [100, 110])


def harmonics(f0, levels, noise=1e-4, seed=1, n=N, rate=RATE, amplitude=1.0):
    """A tone of f0 with harmonics: levels maps a harmonic's number to its amplitude against the
    fundamental's; white noise of `noise` volts rms on top."""
    volts = tone(f0, amplitude, n, rate)
    for number, level in levels.items():
        volts = volts + tone(number * f0, amplitude * level, n, rate, phase=0.7 * number)
    return volts + np.random.default_rng(seed).normal(0, noise, n)


class Distortion(unittest.TestCase):
    def test_thd_of_known_harmonics_under_every_tapered_window(self):
        volts = harmonics(10_000, {2: 10 ** (-30 / 20), 3: 10 ** (-40 / 20)})
        expected = math.sqrt(10 ** -3 + 10 ** -4)
        for key in TAPERED:
            d = spectrum.distortion(spectrum.compute(record(volts), key))
            self.assertEqual(d.why, "", key)
            self.assertAlmostEqual(d.thd_db, 20 * math.log10(expected), delta=0.2, msg=key)
            self.assertAlmostEqual(d.thd_percent, 100 * expected, delta=0.08, msg=key)
            self.assertEqual([h.number for h in d.harmonics], list(range(2, 10)))
            self.assertEqual(d.highest, 9)
            h2, h3 = d.harmonics[:2]
            self.assertAlmostEqual(db(h2.power / d.fundamental.power), -30, delta=0.2, msg=key)
            self.assertAlmostEqual(db(h3.power / d.fundamental.power), -40, delta=0.3, msg=key)
            self.assertAlmostEqual(h2.frequency, 20_000, delta=5)

    def test_the_odd_harmonics_of_a_square_wave(self):
        volts = harmonics(10_000, {3: 1 / 3, 5: 1 / 5, 7: 1 / 7, 9: 1 / 9, 11: 1 / 11})
        d = spectrum.distortion(spectrum.compute(record(volts), "blackman"))
        self.assertAlmostEqual(d.thd, math.sqrt(1 / 9 + 1 / 25 + 1 / 49 + 1 / 81), delta=0.003)      # H11 is not counted

    def test_a_clean_tone_has_next_to_no_thd(self):
        d = spectrum.distortion(spectrum.compute(record(harmonics(10_000, {}, noise=1e-3)), "hann"))
        self.assertEqual(d.why, "")
        self.assertLess(d.thd_db, -60)

    def test_only_the_harmonics_inside_the_band_are_counted(self):
        volts = harmonics(90_000, {2: 0.1, 3: 0.1})             # H5 at 450 kHz is the last under 500 kHz
        d = spectrum.distortion(spectrum.compute(record(volts), "hann"))
        self.assertEqual(d.why, "")
        self.assertEqual(d.highest, 5)
        self.assertAlmostEqual(d.thd, math.sqrt(0.02), delta=0.002)

    def test_sinad_and_enob_of_a_tone_in_known_noise(self):
        d = spectrum.distortion(spectrum.compute(record(harmonics(10_000, {}, noise=0.01)), "hann"))
        self.assertAlmostEqual(d.sinad, 10 * math.log10(0.5 / 1e-4), delta=0.3)
        self.assertAlmostEqual(d.enob, (d.sinad - 1.76) / 6.02, places=9)

    def test_an_ideal_8_bit_record_of_a_full_scale_sine_has_8_bits(self):
        codes = np.round(127 * np.sin(2 * np.pi * 10_007.3 * np.arange(N) / RATE + 0.1))
        d = spectrum.distortion(spectrum.compute(record(codes, volts_per_code=1.0), "hann"))
        self.assertAlmostEqual(d.enob, math.log2(254), delta=0.2)

    # ---- the refusals: each says why, and SINAD goes with THD where the reason is the record's ----

    def test_noise_alone_has_no_fundamental(self):
        d = spectrum.distortion(spectrum.compute(record(np.random.default_rng(2).normal(0, 0.1, N)), "hann"))
        self.assertIsNone(d.thd)
        self.assertIsNone(d.sinad)
        self.assertIn("no tone", d.why.lower())
        self.assertEqual(d.why_sinad, d.why)

    def test_a_fundamental_near_dc_is_refused(self):
        bin_width = RATE / N
        d = spectrum.distortion(spectrum.compute(record(harmonics(5 * bin_width, {2: 0.1})), "hann"))
        self.assertIsNone(d.thd)
        self.assertIsNone(d.sinad)
        self.assertIn("DC", d.why)
        self.assertIn("slower timebase", d.why)
        ok = spectrum.distortion(spectrum.compute(record(harmonics(9 * bin_width, {2: 0.1})), "hann"))
        self.assertEqual(ok.why, "")

    def test_h2_past_the_band_is_refused_and_sinad_stays(self):
        d = spectrum.distortion(spectrum.compute(record(harmonics(300_000, {})), "hann"))
        self.assertIsNone(d.thd)
        self.assertIn("H2", d.why)
        self.assertIn("faster timebase", d.why)
        self.assertEqual(d.why_sinad, "")
        self.assertIsNotNone(d.sinad)

    def test_a_clipped_record_is_refused(self):
        d = spectrum.distortion(spectrum.compute(record(harmonics(10_000, {2: 0.1}), clipped=True), "hann"))
        self.assertIsNone(d.thd)
        self.assertIsNone(d.sinad)
        self.assertIn("clipped", d.why)
        self.assertIn("V/div", d.why)

    def test_a_tone_of_a_few_codes_is_too_small(self):
        volts = harmonics(10_000, {}, amplitude=0.2)            # 5 codes at 1 V/div (0.04 V a code)
        d = spectrum.distortion(spectrum.compute(record(volts, volts_per_code=0.04), "hann"))
        self.assertIsNone(d.thd)
        self.assertIn("5 codes", d.why)
        self.assertIn("smaller V/div", d.why)
        self.assertIsNotNone(d.sinad)                           # SINAD of a small signal is low, not wrong
        big = spectrum.distortion(spectrum.compute(record(harmonics(10_000, {}, amplitude=1.0), volts_per_code=0.04),
                                                   "hann"))
        self.assertEqual(big.why, "")

    def test_a_tone_buried_in_noise_is_refused(self):
        d = spectrum.distortion(spectrum.compute(record(harmonics(10_000, {}, noise=0.5)), "hann"))
        self.assertIsNone(d.thd)
        self.assertIn("noise", d.why)

    def test_rect_is_refused_for_its_leakage(self):
        d = spectrum.distortion(spectrum.compute(record(harmonics(10_000, {2: 0.1})), "rect"))
        self.assertIsNone(d.thd)
        self.assertIsNone(d.sinad)
        self.assertIn("Rect", d.why)

    def test_a_record_that_says_why_not(self):
        d = spectrum.distortion(spectrum.compute(record(harmonics(10_000, {2: 0.1}), refuse="Min/max pairs."), "hann"))
        self.assertEqual((d.thd, d.sinad, d.why, d.why_sinad), (None, None, "Min/max pairs.", "Min/max pairs."))
        self.assertIsNotNone(d.fundamental)


def sine_codes(freq, amplitude, n=8000, rate=RATE, centre=0, phase=0.0):
    """A sine as an 8-bit ADC gives it: rounded, and held at -128 / 127 beyond them."""
    x = np.round(centre + amplitude * np.sin(2 * np.pi * freq * np.arange(n) / rate + phase))
    return np.clip(x, -128, 127).astype(np.int8)


def live_frame(ch1, ch2=None, timebase=1e-3, scale=1.0):
    """A LiveFrame of screen payloads: 300 bytes are samples, 600 are (max, min) pairs."""
    from types import SimpleNamespace
    from scopelink import parsers
    from scopeapp.live import LiveFrame
    infos = tuple(SimpleNamespace(display=payload is not None, scale=scale, offset=0) for payload in (ch1, ch2))
    head = SimpleNamespace(timebase=timebase, hoffset=0, channels=infos)
    waves = [None if payload is None else parsers.parse_waveform(bytes(np.asarray(payload, np.int8).tobytes()), head, k + 1)
             for k, payload in enumerate((ch1, ch2))]
    return LiveFrame(head, waves[0], waves[1], 0.1)


class Records(unittest.TestCase):
    def test_clipping_is_more_than_one_sample_in_512_at_the_adc_limits(self):
        codes = sine_codes(10_000, 60)
        self.assertFalse(spectrum.is_clipped(codes))
        for limit in (127, -127, -128):
            some = codes.copy()
            some[:15] = limit                                   # 15 of 8000 is under 1 in 512
            self.assertFalse(spectrum.is_clipped(some), limit)
            some[:16] = limit
            self.assertTrue(spectrum.is_clipped(some), limit)
        self.assertTrue(spectrum.is_clipped(codes, sine_codes(10_000, 200)))     # either of two
        self.assertFalse(spectrum.is_clipped(None))

    def test_a_channel_of_a_capture_in_volts(self):
        capture = Capture.from_codes(sine_codes(10_000, 50), sine_codes(30_000, 20), offset=-10, scale=2.0)
        rec, why = spectrum.from_capture(capture, "ch1")
        self.assertEqual(why, "")
        np.testing.assert_array_equal(rec.volts, capture.volts(1))
        self.assertEqual(len(rec.volts), capture.valid)
        self.assertEqual((rec.sample_rate, rec.volts_per_code, rec.clipped, rec.coarse, rec.refuse),
                         (RATE, 2.0 / 25, False, False, ""))
        rec2, _ = spectrum.from_capture(capture, "ch2")
        np.testing.assert_array_equal(rec2.volts, capture.volts(2))

    def test_a_minus_b_of_a_capture(self):
        capture = Capture.from_codes(sine_codes(10_000, 50), sine_codes(10_000, 127), scale=1.0, scale2=0.5)
        rec, why = spectrum.from_capture(capture, "diff")
        self.assertEqual(why, "")
        np.testing.assert_allclose(rec.volts, capture.volts(1) - capture.volts(2))
        self.assertEqual(rec.volts_per_code, 1.0 / 25)          # the coarser of the two
        self.assertTrue(rec.clipped)                            # B is

    def test_a_channel_the_capture_has_not(self):
        capture = Capture.from_codes(sine_codes(10_000, 50))
        self.assertEqual(spectrum.from_capture(capture, "ch2"), (None, "CH2 is not in this capture."))
        self.assertEqual(spectrum.from_capture(capture, "diff"), (None, "A−B needs both channels in the capture."))
        self.assertEqual(spectrum.from_capture(None, "ch1"), (None, "No capture on show."))

    def test_a_live_frame_is_the_coarse_screen_trace(self):
        frame = live_frame(sine_codes(1000, 40, n=300, rate=25_000), sine_codes(2000, 40, n=300, rate=25_000))
        rec, why = spectrum.from_frame(frame, "ch1")
        self.assertEqual(why, "")
        self.assertEqual(len(rec.volts), 300)
        self.assertAlmostEqual(rec.sample_rate, 300 / (12 * 1e-3))
        self.assertTrue(rec.coarse)
        self.assertEqual(rec.refuse, "")
        peak = spectrum.peaks(spectrum.compute(rec, "hann"), 1)[0]
        self.assertAlmostEqual(peak.frequency, 1000, delta=0.1 * rec.sample_rate / 300)
        diff, why = spectrum.from_frame(frame, "diff")
        np.testing.assert_allclose(diff.volts, frame.ch1.v - frame.ch2.v)
        self.assertEqual(spectrum.from_frame(live_frame(sine_codes(1000, 40, n=300)), "ch2"),
                         (None, "CH2 is off on the scope."))

    def test_a_live_frame_of_min_max_pairs_gives_no_distortion_figures(self):
        pairs = np.repeat(sine_codes(1000, 40, n=300, rate=25_000), 2)
        rec, why = spectrum.from_frame(live_frame(pairs), "ch1")
        self.assertEqual(len(rec.volts), 300)
        self.assertIn("min/max", rec.refuse)


class Averager(unittest.TestCase):
    def one(self, seed, window_key="hann", n=N):
        rng = np.random.default_rng(seed)
        return spectrum.compute(record(tone(20_000, 1.0, n=n) + rng.normal(0, 0.05, n)), window_key)

    def test_the_newest_are_averaged_and_64_are_kept(self):
        stack = spectrum.Averager()
        for seed in range(70):
            stack.add(self.one(seed))
        self.assertEqual(len(stack), 64)
        np.testing.assert_allclose(stack.mean(4).power, spectrum.average([self.one(s) for s in range(66, 70)]).power)
        self.assertEqual(stack.mean(64).count, 64)
        self.assertEqual(stack.mean(1).count, 1)

    def test_a_spectrum_of_another_kind_starts_afresh(self):
        stack = spectrum.Averager()
        for seed in range(5):
            stack.add(self.one(seed))
        stack.add(self.one(9, "flattop"))
        self.assertEqual(len(stack), 1)
        self.assertEqual(stack.mean(16).count, 1)
        stack.clear()
        self.assertIsNone(stack.mean(4))


class Together(unittest.TestCase):
    def test_the_captures_averaged_end_at_the_one_on_show_and_stop_at_a_change(self):
        def capture(number, rate=RATE):
            return Capture.from_codes(sine_codes(10_000, 50), number=number, sample_rate=rate)
        captures = [capture(1, RATE / 2), capture(2), capture(3), capture(4), capture(5), capture(6)]
        self.assertEqual([c.number for c in spectrum.together(captures, captures[4], 3)], [3, 4, 5])
        self.assertEqual([c.number for c in spectrum.together(captures, captures[4], 16)], [2, 3, 4, 5])    # 1 is at 500 kSa/s
        self.assertEqual([c.number for c in spectrum.together(captures, captures[5], 1)], [6])
        loose = capture(9)                                      # not in the history (gone meanwhile): itself alone
        self.assertEqual(spectrum.together(captures, loose, 4), [loose])


class Analyse(unittest.TestCase):
    def test_peaks_and_distortion_in_one_go(self):
        s = spectrum.compute(record(harmonics(10_000, {2: 0.01})), "hann")
        result = spectrum.analyse(s, 3)
        self.assertIs(result.spectrum, s)
        self.assertEqual(len(result.peaks), 2)
        self.assertIs(result.distortion.fundamental, result.peaks[0])
        self.assertAlmostEqual(result.distortion.thd, 0.01, delta=0.0005)


if __name__ == "__main__":
    unittest.main()
