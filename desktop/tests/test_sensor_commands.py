"""The multimeter sensors on the command layer (builds from 29202363 on): the SENsor words of the table in one
spelling, the gate, `:DECode? S` and its parser, the simulator, and what a change needs sent.

The rules are fw/sensor.c sen_command / sen_words and fw/meter.c meter_sensor_words, as docs/USING.md states them:
seven sensors, the thermocouple's type / cold junction / unit, the clamp's factor, the RTD's type, dB's reference,
the 4-20 mA points, Scale's m / b / unit, the limit alarm and its two limits."""
import unittest

import helpers  # noqa: F401  (the path to the packages)
from scopelink import SimScope, gate, sensors
from scopelink.errors import BadArgument
from scopelink.sensors import DEFAULTS, SENSOR_BUILD, commands, parse_report, word_of
from scopelink.table import build_query, build_set


class Words(unittest.TestCase):
    GOOD = ["SENsor OFF", "SENsor TC", "SENsor CLAMP", "SENsor SCALE", "SENsor RTD", "SENsor DB", "SENsor LOOP",
            "SENsor TYPE K", "SENsor TYPE N", "SENsor CJ 0", "SENsor CJ 25", "SENsor CJ 50", "SENsor UNIT C", "SENsor UNIT K",
            "SENsor MVA 0.1", "SENsor MVA 66.7", "SENsor MVA 10000", "SENsor MVA 1.234", "SENsor PT 100", "SENsor PT 1000",
            "SENsor REF 600", "SENsor REF 4", "SENsor REF V", "SENsor MA0 0", "SENsor MA0 4", "SENsor MA100 20.5",
            "SENsor MA100 50", "SENsor M 2", "SENsor M -1.25", "SENsor M 0.000123", "SENsor M 123456789",
            "SENsor B -123456789.12", "SENsor SU bar", "SENsor SU kPa", "SENsor SU m3", "SENsor SU -", "SENsor SU a.b",
            "SENsor ALARM OFF", "SENsor ALARM ABOVE", "SENsor ALARM BELOW", "SENsor ALARM OUTSIDE", "SENsor HI 130",
            "SENsor LO -40.5", "SENsor SCOPE ON", "SENsor SCOPE OFF"]
    BAD = ["SENsor", "SENsor ", "SENsor off", "SENsor Tc", "SENsor TCX", "SENsor TC 1", "SENsor TYPE", "SENsor TYPE k",
           "SENsor TYPE X", "SENsor CJ", "SENsor CJ 51", "SENsor CJ -1", "SENsor CJ 025", "SENsor CJ 2.5", "SENsor UNIT c",
           "SENsor MVA 0.05", "SENsor MVA 10001", "SENsor MVA 1.2345", "SENsor MVA 5.", "SENsor PT 500", "SENsor PT",
           "SENsor REF 10", "SENsor REF v", "SENsor MA0 50.001", "SENsor MA0 -1", "SENsor MA100 1.2345", "SENsor M 1e3",
           "SENsor M 1.2.3", "SENsor M -", "SENsor M 1234567890", "SENsor B 1.1234567", "SENsor SU", "SENsor SU abcde",
           "SENsor SU a b", "SENsor SU %", "SENsor SU m/s", "SENsor ALARM", "SENsor ALARM up", "SENsor ALARM above",
           "SENsor HI", "SENsor HI x", "SENsor SCOPE on", "SENsor SCOPE", "SENsor SCOPE YES", "SENsor  TC", "SENsor TC ", "SENSOR TC", "SEN TC", "sensor TC"]

    def test_the_words_of_the_firmware_in_one_spelling(self):
        for word in self.GOOD:
            self.assertEqual(build_set(":DECode", word).data, b":DECode " + word.encode(), word)
        for word in self.BAD:
            with self.assertRaises(BadArgument, msg=repr(word)):
                build_set(":DECode", word)

    def test_every_word_fits_and_passes_the_gate(self):
        longest = ["SENsor LO -123456789.12", "SENsor B 123456789.1234", "SENsor MA100 50.000"]
        for word in self.GOOD + longest:
            try:
                data = build_set(":DECode", word).data
            except BadArgument:
                continue
            self.assertLessEqual(len(data), 35, word)
            gate.check(data)

    def test_the_query(self):
        self.assertEqual(build_query(":DECode", "S").data, b":DECode? S")
        gate.check(build_query(":DECode", "S").data)


class Model(unittest.TestCase):
    def test_word_of_each_setting(self):
        self.assertEqual(word_of("kind", "loop"), "SENsor LOOP")
        self.assertEqual(word_of("cj", 30), "SENsor CJ 30")
        self.assertEqual(word_of("sunit", ""), "SENsor SU -")
        self.assertEqual(word_of("ref", "v"), "SENsor REF V")
        self.assertEqual(word_of("alarm", "outside"), "SENsor ALARM OUTSIDE")
        self.assertEqual(word_of("rtd", "1000"), "SENsor PT 1000")
        for name, bad in (("cj", 51), ("cj", True), ("m", "1e3"), ("sunit", "%"), ("mva", "0.01"), ("ma0", "60"),
                          ("kind", "thermo"), ("nope", "1")):
            with self.assertRaises(ValueError, msg=(name, bad)):
                word_of(name, bad)

    def test_commands_send_what_differs_and_the_sensor_last(self):
        current = dict(DEFAULTS)
        wanted = dict(DEFAULTS, kind="scale", m="6250", b="-25", sunit="bar", alarm="above", hi="90")
        self.assertEqual(commands(current, wanted), ["SENsor M 6250", "SENsor B -25", "SENsor SU bar", "SENsor ALARM ABOVE",
                                                     "SENsor HI 90", "SENsor SCALE"])
        self.assertEqual(commands(current, dict(current)), [])
        self.assertEqual(commands(None, {"kind": "tc", "cj": 22}), ["SENsor CJ 22", "SENsor TC"])
        with self.assertRaises(ValueError):
            commands(current, {"m": "x"})

    def test_the_loop_range_from_scales_m_and_b(self):
        # fw/sensor.c sen_key_text: Range low = b, Range high = 100 m + b, no trailing zeros
        for m, b, want in (("1", "0", ("0", "100")), ("0.1", "0", ("0", "10")), ("2", "-50", ("-50", "150")),
                           ("6250", "-25", ("-25", "624975")), ("-0.1", "10", ("10", "0")), ("0.16", "4.0", ("4", "20")),
                           ("0", "5", ("5", "5")), ("x", "0", ("", ""))):
            self.assertEqual(sensors.loop_range(m, b), want, (m, b))

    def test_the_loop_ranges_m_and_b_as_the_firmware_sets_them(self):
        # fw/sensor.c sen_key_set: m = (high - low) / 100 to the micro-unit, b = low; texts without trailing zeros
        for lo, hi, want in (("0", "10", ("0.1", "0")), ("-50", "150", ("2", "-50")), ("4", "20", ("0.16", "4")),
                             ("0", "0.0001", ("0.000001", "0")), ("10", "0", ("-0.1", "10")), ("5", "5", ("0", "5")),
                             ("-0.5", "-0.25", ("0.0025", "-0.5")), ("0", "999999999", ("9999999.99", "0"))):
            self.assertEqual(sensors.loop_mb(lo, hi), want, (lo, hi))
        for lo, hi in (("1e3", "5"), ("0", "1.12345"), ("1234567890", "0"), ("", "10"), ("0", "-"), ("0", "+5")):
            with self.assertRaises(ValueError, msg=(lo, hi)) as e:
                sensors.loop_mb(lo, hi)
            self.assertIn("Range", str(e.exception))

    def test_the_loop_range_goes_out_as_m_and_b(self):
        current = dict(DEFAULTS, kind="loop")
        wanted = sensors.with_loop_range(current, dict(current, range_lo="0", range_hi="10", sunit="bar"))
        self.assertNotIn("range_lo", wanted)
        self.assertEqual(commands(current, wanted), ["SENsor M 0.1", "SENsor SU bar"])
        same = sensors.with_loop_range(current, dict(current, range_lo="0", range_hi="100"))   # what m 1, b 0 make
        self.assertEqual(commands(current, same), [])
        typed = dict(current, m="0.10")                    # the scope's own text stays when the range is the same
        self.assertEqual(commands(typed, sensors.with_loop_range(typed, dict(typed, range_lo="0", range_hi="10"))), [])
        scale = sensors.with_loop_range(current, dict(current, kind="scale", m="3", range_lo="0", range_hi="10"))
        self.assertEqual(commands(current, scale), ["SENsor M 3", "SENsor SCALE"])   # another sensor: the range is not used
        with self.assertRaises(ValueError):
            sensors.with_loop_range(current, dict(current, range_lo="a", range_hi="10"))

    def test_show_on_screen(self):
        # the meter's reading on the scope screen (fw/sensor.c `scope=`, builds from SCOPE_BUILD on)
        self.assertEqual(word_of("scope", "on"), "SENsor SCOPE ON")
        self.assertEqual(word_of("scope", "off"), "SENsor SCOPE OFF")
        with self.assertRaises(ValueError):
            word_of("scope", "yes")
        self.assertEqual(commands(dict(DEFAULTS), dict(DEFAULTS, scope="on")), ["SENsor SCOPE ON"])
        older = {k: v for k, v in DEFAULTS.items() if k != "scope"}        # a build from before: no scope= in its answer
        self.assertEqual(commands(older, dict(older, scope="on")), [])
        self.assertEqual(commands(None, {"scope": "on"}), [])
        line = "# sensor kind=off alarm=off hi=0 lo=0 scope=ON fits=0 val=- vunit=- trip=0 file=ok"
        self.assertEqual(parse_report(line)["scope"], "on")
        self.assertEqual(sensors.SCOPE_BUILD, 29255684)

    def test_parse_report(self):
        line = ("# sensor kind=scale type=K cj=25 tunit=C mva=100.000 rtd=1000 ref=v ma0=4.000 ma100=20.000 m=2 b=0 sunit=bar "
                "alarm=above hi=2 lo=0 fits=1 val=2.468 vunit=bar trip=1 file=ok\n# end\n")
        r = parse_report(line)
        self.assertEqual((r["kind"], r["cj"], r["mva"], r["rtd"], r["ref"], r["m"], r["sunit"], r["alarm"], r["hi"]),
                         ("scale", 25, "100.000", "1000", "v", "2", "bar", "above", "2"))
        self.assertEqual((r["fits"], r["val"], r["vunit"], r["trip"], r["file"]), (True, "2.468", "bar", 1, "ok"))
        old = parse_report("# sensor kind=tc type=J cj=0 tunit=F mva=10.000 fits=0 val=- vunit=- file=pending\n# end\n")
        self.assertEqual((old["kind"], old["type"], old["fits"], old["val"], old["trip"], old["file"]), ("tc", "J", False, None, None, "pending"))
        self.assertNotIn("m", old)
        self.assertEqual(parse_report("# sensor kind=off sunit=- fits=0")["sunit"], "")
        for no in ("", "# dmm on fn=DCV", "# sensor fits=0", None, 5):
            self.assertIsNone(parse_report(no), no)


class Simulator(unittest.TestCase):
    def ask(self, sim, data):
        sim.feed(data)
        return sim.take().decode("ascii")

    def test_commands_and_the_answer(self):
        sim = SimScope(build=SENSOR_BUILD)
        for word in ("SENsor SCALE", "SENsor M 2", "SENsor SU bar", "SENsor ALARM ABOVE", "SENsor HI 2", "SENsor REF V",
                     "SENsor MA100 10.5", "SENsor M 1e3", "SENsor SU a b"):
            sim.feed(b":DECode " + word.encode())
        r = parse_report(self.ask(sim, b":DECode? S"))
        self.assertEqual((r["kind"], r["m"], r["sunit"], r["alarm"], r["hi"], r["ref"], r["ma100"]),
                         ("scale", "2", "bar", "above", "2", "v", "10.500"))

    def test_show_on_screen_from_its_build(self):
        sim = SimScope(build=sensors.SCOPE_BUILD)
        self.assertEqual(parse_report(self.ask(sim, b":DECode? S"))["scope"], "off")
        sim.feed(b":DECode SENsor SCOPE ON")
        self.assertEqual(parse_report(self.ask(sim, b":DECode? S"))["scope"], "on")
        older = SimScope(build=sensors.SCOPE_BUILD - 1)                 # sensors, but no Show on screen yet
        older.feed(b":DECode SENsor SCOPE ON")
        self.assertNotIn("scope", parse_report(self.ask(older, b":DECode? S")))
        self.assertNotIn("scope=", self.ask(older, b":DECode? S"))

    def test_an_older_build_knows_no_sensors(self):
        sim = SimScope(build=SENSOR_BUILD - 100000)
        sim.feed(b":DECode SENsor TC")
        self.assertIsNone(parse_report(self.ask(sim, b":DECode? S")))

    def test_apply_as_the_firmware_reads(self):
        s = dict(DEFAULTS)
        self.assertTrue(sensors.apply(s, "tc") and s["kind"] == "tc")
        self.assertTrue(sensors.apply(s, "unit f") and s["tunit"] == "F")
        self.assertTrue(sensors.apply(s, "SU   %") and s["sunit"] == "%")      # (the file / the firmware take it)
        self.assertFalse(sensors.apply(s, "CJ 51") or sensors.apply(s, "SU abcde") or sensors.apply(s, "TC 1"))


if __name__ == "__main__":
    unittest.main()
