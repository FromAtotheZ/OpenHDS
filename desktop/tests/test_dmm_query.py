"""`:DECode? M`, the multimeter in one line (patch builds from 28899978 on): the one query of the
table that carries a text, its parser, the simulator's answer and the link.

REAL holds the replies of the real scope of 2026-12-01 (build 28899978), as it sent them: DC volts
with open inputs, twice, 2 s apart; resistance with open leads; scope mode. Everything else here
follows the comment at meter_reply in fw/meter.c and the handler in fw/decode_ui.c.
"""
import math
import os
import random
import unittest

import helpers
from helpers import WAIT
from scopelink import SimScope, gate, parsers, table
from scopelink.errors import BadArgument, GateError, NotAllowed, ScopeLinkError, UnknownCommand
from scopelink.parsers import ParseError, parse_dmm_line
from scopelink.sim import DMM_LINE_BUILD
from scopelink.table import TABLE, build_query, build_set

NEW, OLD = 28899978, 28861502
DCV_1 = ("# dmm fn=DCV range=2V auto=1 hold=0 rel=0 val=0.0002 unit=V ol=0 seq=33 scr=new n=17 min=0.000200 "
         "avg=0.000241 max=0.000300 su=V q=- log=off rows=0")
DCV_2 = ("# dmm fn=DCV range=2V auto=1 hold=0 rel=0 val=0.0002 unit=V ol=0 seq=48 scr=new n=32 min=0.000200 "
         "avg=0.000222 max=0.000300 su=V q=- log=off rows=0")
OHM_OPEN = ("# dmm fn=OHM range=100Mohm auto=1 hold=0 rel=0 val=OL unit=- ol=1 seq=90 scr=new n=0 min=- avg=- max=- "
            "su=- q=- log=off rows=0")
SCOPE_MODE = "# dmm off mode=0"
REAL = (DCV_1, DCV_2, OHM_OPEN, SCOPE_MODE)
REPORT = ("# proto=DMX status=none spb=0.00 events=0 packets=0 hunt=off tries=0 logged=0 rate=1000000 "
          "up=123456 src=CH1 pol=norm warn=0 theme=0 build=28861502\n# end")


def ask(sim, data):
    sim.feed(data)
    return sim.take().decode("ascii")


class TheForm(unittest.TestCase):
    """Query only, in exactly one spelling."""

    def test_the_one_query_with_a_text(self):
        command = build_query(":DECode", "M")
        self.assertEqual((command.data, str(command)), (b":DECode? M", ":DECode? M"))
        self.assertEqual((command.kind, command.arg, command.entry), (table.QUERY, "M", TABLE[":DECode"]))
        self.assertFalse(command.caution or command.final)
        self.assertIsNone(command.merge_key)
        self.assertEqual(command.needs, table.PATCH_OR_SAFE)            # as :DECode? (safe mode answers with its own line)
        self.assertEqual(command.requires, ())                          # it answers in every mode
        self.assertEqual(TABLE[":DECode"].query_args[:6], ("M", "L", "T", "S", "C", "R"))   # L: the packet log, T: the themes,
        #                                                   S: the sensors, C: what the build has, R (and R <list>): the menus
        self.assertEqual(TABLE[":DECode"].reply, table.Reply.TEXT)      # read up to the line `# end`
        self.assertEqual(build_query(":DECode").data, b":DECode?")      # the report is asked for as before
        self.assertEqual(table.query_arguments(TABLE[":DECode"])[:7], [None, "M", "L", "T", "S", "C", "R"])
        self.assertEqual(table.query_arguments(TABLE[":CH1:SCALe"]), [None])
        self.assertEqual(table.query_arguments(TABLE[":AUToseton"]), [])

    def test_no_other_text_and_no_other_node(self):
        """The firmware looks at the first letter behind `? ` only, in either case (fw/decode_ui.c: `(FW_SCPI_ARG[0] |
        0x20) == 'm'`), so `m`, `Mx` and `M 1` would get the same answer. The list still has one spelling, as for
        every word of :DECode; any other text gets the decode report, which is `:DECode?`."""
        for text in ("W", "m", "M 1", "M1", "MM", "Mx", "ME", "METER", " M", "M ", "", "1", "M?", "?", "M;", "M\n", "M#",
                     b"M", 1, True, ["M"], ("M",), "RUN", "KEY 9", "UPDATE", "REBOOT"):
            with self.assertRaises(BadArgument, msg=repr(text)):
                build_query(":DECode", text)
        for path, entry in TABLE.items():
            if path != ":DECode":
                self.assertEqual(entry.query_args, (), path)
                with self.assertRaises((BadArgument, NotAllowed), msg=path):
                    build_query(path, "M")
        with self.assertRaises(UnknownCommand):
            build_query(":DECode?", "M")
        with self.assertRaises(UnknownCommand):
            build_query(":DECode? M")

    def test_it_is_no_set(self):
        for value in ("M", "? M", "?M", "M 1"):
            with self.assertRaises(BadArgument, msg=value):
                build_set(":DECode", value)

    def test_the_gate_takes_the_one_spelling(self):
        self.assertEqual(gate.lexical(b":DECode? M"), (":DECode", "query", "M"))
        self.assertEqual(gate.check(b":DECode? M"), (":DECode", "query", "M"))
        self.assertIsNone(gate.denied(b":DECode? M"))
        self.assertEqual(gate.check(b":DECode?"), (":DECode", "query", None))

    def test_the_gate_refuses_every_other_form(self):
        for data in (b":DECode? W", b":DECode? M 1", b":DECode? m", b":DECode? Mx", b":DECode? MM", b":DECode? METER",
                     b":DECode?M", b":DECode?  M", b":DECode? M ", b":DECode ? M", b":DECode ?M", b":DECode? M?",
                     b":DECode?? M", b":DECode? 1", b":DECode? M1", b":DECode? M.", b":DECode? M-", b":DECode? M;",
                     b":DECode? M\n", b":DECode? M#", b":DECode? M\0", b":DECODE? M", b":decode? m", b":decode? M",
                     b":DEC? M", b":DECod? M", b":DECode? KEY 9", b":DECode? UPDATE", b":DECode? REBOOT",
                     b":DECode? RUN", b":DECode M", b":DECode M?", b"DECode? M", b" :DECode? M", b":DECode? M M",
                     b":MEMory? M", b":MEMory? W", b":MEMory? W 0 100", b":SNAP? M", b":CH1:SCALe? M", b":MODe? M",
                     b":DMM:MEAS? M", b":DMM? M", b"*IDN? M", b":TRIGger:STATus? M", b":AUToseton? M", b":SECurity? M",
                     b":PRACTISE? M"):
            with self.assertRaises(GateError, msg=repr(data)):
                gate.check(data)

    def test_the_lexical_stage_alone_lets_one_word_of_letters_through_and_no_more(self):
        """What may stand behind a query is the table's to say; the shape is: one blank, one word of letters (or a
        letter, a blank and a word of letters, for `:DECode? R TRIGGER`: tests/test_caps.py)."""
        self.assertEqual(gate.lexical(b":CH1:SCALe? M"), (":CH1:SCALe", "query", "M"))      # (the table stage refuses it)
        for data in (b":DECode? 1", b":DECode? M 1", b":DECode?M", b":DECode?  M", b":DECode? M ", b":DECode? M1",
                     b":DECode? M?", b":DECode? ", b":DECode? M.5"):
            with self.assertRaises(GateError, msg=repr(data)):
                gate.lexical(data)

    def test_a_doctored_table_cannot_get_a_dangerous_text_out(self):
        import dataclasses
        bad = dict(TABLE)
        bad[":DECode"] = dataclasses.replace(TABLE[":DECode"], query_args=("M", "KEY", "W"))
        self.assertEqual(gate.check(b":DECode? W", table=bad), (":DECode", "query", "W"))
        for data in (b":DECode? KEY 9", b":DECode? M 1", b":DECode? m"):
            with self.assertRaises(GateError, msg=repr(data)):
                gate.check(data, table=bad)


class Parser(unittest.TestCase):
    def test_dc_volts_as_the_real_scope_sent_it(self):
        r = parse_dmm_line(DCV_1 + "\n# end")
        self.assertTrue(r.on and r.ended)
        self.assertEqual((r.function, r.range, r.auto, r.hold, r.rel), ("DCV", "2V", True, False, False))
        self.assertEqual((r.value_text, r.unit, r.value, r.overload, r.base_unit), ("0.0002", "V", 0.0002, False, "V"))
        self.assertEqual((r.seq, r.screen, r.count), (33, "new", 17))
        self.assertEqual((r.minimum, r.average, r.maximum, r.stat_unit), (0.0002, 0.000241, 0.0003, "V"))
        self.assertEqual((r.charge, r.log, r.rows, r.mode), (None, "off", 0, None))
        self.assertEqual(r.fields["q"], "-")                            # the text as it came is kept
        self.assertEqual(len(r.fields), 18)
        self.assertEqual(r.words, ())
        later = parse_dmm_line(DCV_2)
        self.assertEqual((later.seq, later.count, later.average, later.ended), (48, 32, 0.000222, False))
        self.assertEqual(later.seq - r.seq, later.count - r.count)      # 15 readings in the 2 s between the two

    def test_open_leads_in_resistance_are_an_overload(self):
        r = parse_dmm_line(OHM_OPEN)
        self.assertEqual((r.function, r.range, r.value_text, r.unit, r.value, r.overload), ("OHM", "100Mohm", "OL", None, None, True))
        self.assertEqual((r.count, r.minimum, r.average, r.maximum, r.stat_unit, r.seq), (0, None, None, None, None, 90))
        self.assertIsNone(r.base_unit)

    def test_scope_mode(self):
        r = parse_dmm_line(SCOPE_MODE + "\n# end\n")
        self.assertEqual((r.on, r.mode, r.words, r.ended), (False, 0, ("off",), True))
        for name in ("function", "range", "auto", "hold", "rel", "value_text", "unit", "value", "overload", "seq", "screen",
                     "count", "minimum", "average", "maximum", "stat_unit", "charge", "log", "rows"):
            self.assertIsNone(getattr(r, name), name)
        self.assertEqual(parse_dmm_line("# dmm off mode=1").mode, 1)    # the generator

    def test_every_documented_unit_and_function(self):
        for unit, factor, base in (("V", 1.0, "V"), ("mV", 1e-3, "V"), ("A", 1.0, "A"), ("mA", 1e-3, "A"), ("uA", 1e-6, "A"),
                                   ("ohm", 1.0, "ohm"), ("kohm", 1e3, "ohm"), ("Mohm", 1e6, "ohm"), ("nF", 1e-9, "F"),
                                   ("uF", 1e-6, "F"), ("mF", 1e-3, "F")):
            r = parse_dmm_line(f"# dmm fn=X val=-12.34 unit={unit} ol=0")
            self.assertAlmostEqual(r.value / factor, -12.34, places=9, msg=unit)
            self.assertEqual((r.base_unit, r.value_text), (base, "-12.34"))
        for fn in "DCV DCmV ACV ACmV DCA DCmA DCuA ACA ACmA ACuA OHM CAP DIODE CONT".split():
            self.assertEqual(parse_dmm_line(f"# dmm fn={fn}").function, fn)
        r = parse_dmm_line("# dmm fn=CAP range=200nF val=47.00 unit=nF ol=0 n=3 min=46.9900 avg=47.0012 max=47.0100 su=nF")
        self.assertAlmostEqual(r.value, 47e-9)
        self.assertAlmostEqual(r.minimum, 46.99e-9)                     # the statistics of a capacitance come in nF
        self.assertAlmostEqual(r.average, 47.0012e-9)
        r = parse_dmm_line("# dmm fn=OHM range=20kohm val=9.980 unit=kohm n=2 min=9980.000 avg=9980.500 max=9981.000 su=ohm")
        self.assertEqual((r.value, r.minimum, r.average, r.maximum), (9980.0, 9980.0, 9980.5, 9981.0))
        r = parse_dmm_line("# dmm fn=DCA range=10A val=1.234 unit=A q=12.345mAh log=on rows=17 scr=new")
        self.assertEqual((r.charge, r.log, r.rows), ("12.345mAh", "on", 17))
        self.assertEqual(parse_dmm_line("# dmm fn=DCA log=err rows=3").log, "err")
        self.assertEqual(parse_dmm_line("# dmm fn=DCV scr=stock n=0 min=- avg=- max=- su=-").screen, "stock")
        self.assertEqual(parse_dmm_line("# dmm fn=DIODE range=- val=0.6120 unit=V").range, None)
        self.assertEqual(parse_dmm_line("# dmm fn=DCV val=012.34 unit=mV").value, 0.01234)    # the stock screen's zeros

    def test_a_sensors_statistics_are_not_numbers_of_the_reading(self):
        # with a sensor on the scope (fw/meter.c) the statistics are in the sensor's unit, su=, while val= and unit=
        # stay the meter's own reading: a clamp's amps on a millivolt reading, a temperature. They are not numbers
        # of the reading's quantity, so the line has none
        r = parse_dmm_line("# dmm fn=DCmV range=200mV val=124.7 unit=mV ol=0 n=3 min=12.470000 avg=12.470000 max=12.470000 su=A")
        self.assertEqual((r.minimum, r.average, r.maximum, r.stat_unit), (None, None, None, "A"))
        r = parse_dmm_line("# dmm fn=DCmV range=200mV val=4.136 unit=mV ol=0 n=3 min=125.300 avg=125.300 max=125.300 su=C")
        self.assertEqual((r.minimum, r.average, r.maximum), (None, None, None))
        r = parse_dmm_line("# dmm fn=DCmA range=200mA val=12.34 unit=mA n=2 min=0.012340 avg=0.012340 max=0.012340 su=A")
        self.assertAlmostEqual(r.minimum, 0.01234)                      # the meter's own current keeps them

    def test_a_missing_word_is_none_and_an_unknown_one_is_kept(self):
        r = parse_dmm_line("# dmm fn=DCV val=1.2345 unit=V temp=23.5C future=1 odd")
        self.assertEqual((r.function, r.value), ("DCV", 1.2345))
        for name in ("range", "auto", "hold", "rel", "overload", "seq", "screen", "count", "minimum", "average", "maximum",
                     "stat_unit", "charge", "log", "rows", "mode"):
            self.assertIsNone(getattr(r, name), name)
        self.assertEqual((r.fields["temp"], r.fields["future"], r.words), ("23.5C", "1", ("odd",)))
        self.assertTrue(r.on)
        bare = parse_dmm_line("# dmm")
        self.assertTrue(bare.on)
        self.assertEqual((bare.function, bare.value, bare.fields, bare.words), (None, None, {}, ()))

    def test_a_word_in_another_form_is_none_not_a_crash(self):
        r = parse_dmm_line("# dmm fn= range== auto=2 hold=yes rel= val=1.2.3 unit=V ol=x seq=-4 scr= n=1e3 min=abc avg=--1 "
                           "max=0x10 su=V q= log= rows=1.5 mode=two =5 == a=b=c")
        self.assertEqual((r.function, r.range, r.auto, r.hold, r.rel, r.value, r.overload, r.seq, r.screen, r.count),
                         (None, "=", None, None, None, None, None, None, None, None))
        self.assertEqual((r.minimum, r.average, r.maximum, r.charge, r.log, r.rows, r.mode), (None,) * 7)
        self.assertEqual((r.value_text, r.fields["a"]), ("1.2.3", "b=c"))
        self.assertIsNone(parse_dmm_line("# dmm val=1.5 unit=furlong").value)       # a unit nobody knows: no number claimed
        self.assertIsNone(parse_dmm_line("# dmm val=1.5").value)
        self.assertIsNone(parse_dmm_line("# dmm val=1.5 unit=V ol=1").value)        # an overload is never a number
        self.assertIsNone(parse_dmm_line("# dmm val=" + "9" * 400 + " unit=V").value)
        self.assertIsNone(parse_dmm_line("# dmm n=5 min=1 avg=2 max=3").minimum)    # no su: the unit is not known
        self.assertEqual(parse_dmm_line("# dmm seq=" + "9" * 30).seq, None)
        self.assertEqual(parse_dmm_line("# dmm seq=5 seq=6").seq, 5)                # the first of two wins

    def test_what_is_no_multimeter_line_raises_parse_error(self):
        for text in (REPORT, "# safe mode: patch off until power-off build=28899978\n# end", "", "\n", "# end", "dmm fn=DCV",
                     "# dmmx fn=DCV", "#dmm fn=DCV", "1.2345e+00", "# proto=DMX", "OFF", None, 5, 1.5, ["# dmm"], object()):
            with self.assertRaises(ParseError, msg=repr(text)):
                parse_dmm_line(text)
        self.assertEqual(parse_dmm_line(b"# dmm off mode=0\r\n# end\r\n").mode, 0)          # bytes, CR LF
        self.assertEqual(parse_dmm_line("  # dmm   fn=DCV   val=1  unit=V \n").value, 1.0)   # blanks do not matter
        self.assertEqual(parse_dmm_line(bytes(range(256))[35:36] + b" dmm fn=\xce\xa9").function, "��")

    def test_fuzz_nothing_but_a_line_or_a_parse_error(self):
        rng = random.Random(11)
        alphabet = "#= -.0123456789abcdmnoqruvxDMOLV\n\r\t\0Ωµ"
        made = 0
        for _ in range(6000):
            text = list(rng.choice(REAL))
            for _ in range(rng.randrange(1, 6)):
                i = rng.randrange(len(text) + 1)
                roll = rng.random()
                if roll < 0.4:
                    text.insert(i, rng.choice(alphabet))
                elif roll < 0.7 and text:
                    del text[min(i, len(text) - 1)]
                elif text:
                    text[min(i, len(text) - 1)] = rng.choice(alphabet)
            text = "".join(text)
            for form in (text, text.encode("utf-8"), text[:rng.randrange(len(text) + 1)]):
                try:
                    r = parse_dmm_line(form)
                except ParseError:
                    continue
                made += 1
                self.assertIsInstance(r, parsers.DmmLine)
                self.assertTrue(r.value is None or math.isfinite(r.value))
                for number in (r.minimum, r.average, r.maximum):
                    self.assertTrue(number is None or math.isfinite(number))
                for whole in (r.seq, r.count, r.rows, r.mode):
                    self.assertTrue(whole is None or (isinstance(whole, int) and whole >= 0))
        self.assertGreater(made, 5000)


class Simulator(unittest.TestCase):
    """SimScope(build >= 28899978) answers as fw/meter.c says, and like the real scope's examples."""

    def setUp(self):
        self.sim = SimScope(build=NEW)
        self.input = {2: 0.0002, 5: math.inf}
        self.sim.dmm_input = lambda func, t: self.input.get(func, 0.0)

    def tearDown(self):
        self.assertEqual(self.sim.crashes, [])
        self.assertEqual(self.sim.rejected, [])

    def line(self, sim=None):
        text = ask(sim or self.sim, b":DECode? M")
        self.assertTrue(text.endswith("\n# end\n"), text)
        return parse_dmm_line(text)

    def test_the_build_that_first_has_it(self):
        self.assertEqual((DMM_LINE_BUILD, NEW), (28899978, 28899978))

    def test_scope_and_generator_mode(self):
        self.assertEqual(ask(self.sim, b":DECode? M"), "# dmm off mode=0\n# end\n")
        self.sim.feed(b":MODe AG")
        self.assertEqual(ask(self.sim, b":DECode? M"), "# dmm off mode=1\n# end\n")
        self.assertEqual(self.sim.meter.seq, 0)                         # nothing is counted outside multimeter mode

    def test_dc_volts_with_open_inputs_like_the_real_scope(self):
        self.sim.feed(b":MODe DMM")
        text = ask(self.sim, b":DECode? M")
        self.assertRegex(text, r"^# dmm fn=DCV range=2V auto=1 hold=0 rel=0 val=0\.0002 unit=V ol=0 seq=\d+ scr=new n=\d+ "
                               r"min=\S+ avg=\S+ max=\S+ su=\S+ q=- log=off rows=0\n# end\n$")
        self.assertEqual(text.split()[2:8], DCV_1.split()[2:8])         # fn .. val, word for word
        self.assertEqual([w.partition("=")[0] for w in text.split("\n")[0].split()],
                         [w.partition("=")[0] for w in DCV_1.split()])  # the same words in the same order
        self.input[2] = 0.0003
        for _ in range(5):
            r = self.line()
        self.input[2] = 0.0002
        for _ in range(20):
            r = self.line()
        self.assertEqual((r.minimum, r.maximum, r.stat_unit, r.value), (0.0002, 0.0003, "V", 0.0002))
        self.assertTrue(0.0002 < r.average < 0.0003)
        self.assertRegex(r.fields["avg"], r"^0\.0002\d\d$")             # six decimals, as min=0.000200 avg=0.000241

    def test_open_leads_in_resistance_like_the_real_scope(self):
        self.sim.feed(b":MODe DMM")
        self.sim.feed(b":DMM:CONFigure RESistance")
        for _ in range(4):
            text = ask(self.sim, b":DECode? M")
        words = text.split("\n")[0].split()
        expected = OHM_OPEN.split()
        self.assertEqual(words[:10] + words[11:], expected[:10] + expected[11:])            # all but seq=
        self.assertTrue(parse_dmm_line(text).overload)

    def test_seq_counts_the_chips_readings_and_n_what_was_counted(self):
        self.sim.feed(b":MODe DMM")
        first = self.line()
        second = self.line()
        self.assertEqual(second.seq, first.seq + 1)                     # without a clock: a new reading with every command
        self.assertEqual((first.count, second.count), (0, 0))           # the first two after a new function are left out
        third = self.line()
        self.assertEqual((third.seq, third.count), (second.seq + 1, 1))
        self.sim.feed(b":MODe OSC")
        self.sim.feed(b":MODe?")
        self.sim.feed(b":MODe DMM")
        self.sim.take()
        back = self.line()
        self.assertEqual(back.seq, third.seq + 2)                       # the two commands sent in multimeter mode since
        self.assertEqual(back.count, 3)                                 # the numbers went on: the same quantity
        self.sim.restart()
        self.sim.s["mode"] = "DMM"
        again = self.line()
        self.assertEqual((again.seq, again.count), (1, 0))              # from 0 at every start

    def test_with_a_clock_a_reading_is_repeated_until_the_chip_sends_the_next(self):
        import time
        self.sim.dmm_frame = 0.05
        self.sim.s["mode"] = "DMM"
        first = self.line()
        same = [self.line().seq for _ in range(5)]
        self.assertLessEqual(set(same), {first.seq, first.seq + 1})     # five questions at once: the same reading again
        time.sleep(0.16)
        later = self.line()
        self.assertIn(later.seq - same[-1], (3, 4))                     # three or four frames of 50 ms went by
        self.assertEqual(later.count, later.seq - 2)                    # every one of them was a sample of the numbers

    def test_the_real_scopes_pace_in_multimeter_mode(self):
        """Measured on the scope: a query takes about 220 ms in multimeter mode (26 ms to the first reply
        byte elsewhere), and the meter chip has about 7 readings a second."""
        import time
        real = SimScope(realistic=True, build=NEW)
        self.assertEqual((real.dmm_latency, real.latency), (0.2, 0.026))
        self.assertAlmostEqual(real.dmm_frame, 1 / 7)
        self.assertEqual((self.sim.dmm_latency, self.sim.dmm_frame), (0.0, 0.0))        # tests: at once
        fast = SimScope(realistic=True, build=NEW, speed=10)                             # 20 ms there, 2.6 ms elsewhere
        for mode, least, most in (("OSC", 0.002, 0.015), ("DMM", 0.019, 0.06)):
            fast.s["mode"] = mode
            for data in (b":DECode? M", b":MODe?"):                                      # every query, the new one too
                started = time.perf_counter()
                fast.feed(data)
                ready = fast.next_ready() - started
                self.assertTrue(least <= ready <= most, (mode, data, ready))
                fast.take()

    def test_the_first_letter_decides_in_either_case_and_an_older_build_gives_its_report(self):
        self.sim.s["mode"] = "DMM"
        for data in (b":DECode? m", b":DECode? M 1", b":DECode? Mx"):   # (forms the table does not send)
            self.assertTrue(ask(self.sim, data).startswith("# dmm fn=DCV"), data)
        for data in (b":DECode?", b":DECode? W", b":DECode? 1"):
            self.assertTrue(ask(self.sim, data).startswith("# proto=DMX"), data)
        for old in (SimScope(), SimScope(build=OLD), SimScope(build=NEW - 1), SimScope(build=None)):
            old.s["mode"] = "DMM"
            self.assertTrue(ask(old, b":DECode? M").startswith("# proto=DMX"))
            self.assertEqual(old.crashes, [])

    def test_safe_mode_and_stock(self):
        safe = SimScope(firmware="safe", build=NEW)
        self.assertEqual(ask(safe, b":DECode? M"), f"# safe mode: patch off until power-off build={NEW}\n# end\n")
        stock = SimScope(firmware="stock")
        self.assertEqual(ask(stock, b":DECode? M"), "")                 # no such node: ignored, as :DECode? is
        self.assertEqual((stock.crashes, stock.rejected), ([], [b":DECode? M"]))

    def test_function_input_and_range_words(self):
        self.sim.feed(b":MODe DMM")
        seen = {}
        for command, func, value in ((b":DMM:CONFigure:VOLTage DC", 2, 12.345), (b":DMM:RANGe MV", 2, 0.05),
                                     (b":DMM:CONFigure:VOLTage AC", 1, 0.05), (b":DMM:RANGe V", 1, 230.0),
                                     (b":DMM:CONFigure:CURRent DC", 7, 1.2345), (b":DMM:RANGe MA", 7, 0.0123),
                                     (b":DMM:CONFigure:CURRent AC", 6, 0.0123), (b":DMM:CONFigure RESistance", 5, 9980.0),
                                     (b":DMM:CONFigure CAPacitance", 4, 4.7e-8), (b":DMM:CONFigure DIODe", 3, 0.612),
                                     (b":DMM:CONFigure CONTinuity", 8, 0.5)):
            self.sim.feed(command)
            self.input[func] = value
            r = self.line()
            seen[command.decode()] = (r.function, r.range, r.value_text, r.unit)
            self.assertAlmostEqual(r.value, value, delta=abs(value) * 2e-3, msg=command)
            self.assertFalse(r.overload)
        self.assertEqual(seen, {
            ":DMM:CONFigure:VOLTage DC": ("DCV", "20V", "12.345", "V"), ":DMM:RANGe MV": ("DCmV", "200mV", "50.00", "mV"),
            ":DMM:CONFigure:VOLTage AC": ("ACmV", "200mV", "50.00", "mV"), ":DMM:RANGe V": ("ACV", "750V", "230.0", "V"),
            ":DMM:CONFigure:CURRent DC": ("DCA", "10A", "1.234", "A"), ":DMM:RANGe MA": ("DCmA", "200mA", "12.30", "mA"),
            ":DMM:CONFigure:CURRent AC": ("ACmA", "200mA", "12.30", "mA"),
            ":DMM:CONFigure RESistance": ("OHM", "20kohm", "9.980", "kohm"),
            ":DMM:CONFigure CAPacitance": ("CAP", "200nF", "47.00", "nF"), ":DMM:CONFigure DIODe": ("DIODE", None, "0.6120", "V"),
            ":DMM:CONFigure CONTinuity": ("CONT", None, "0.50", "ohm")})
        self.assertRegex(ask(self.sim, b":DECode? M"), r" range=- ")                        # no range on the screen: a dash

    def test_auto_manual_hold_rel_and_a_real_overload(self):
        self.sim.feed(b":MODe DMM")
        self.input[2] = 12.0
        self.assertEqual((self.line().auto, self.line().range), (True, "20V"))
        self.sim.feed(b":DMM:RANGe ON")                                 # RANGE from auto: the lowest range, manual
        r = self.line()
        self.assertEqual((r.auto, r.range, r.value_text, r.unit, r.overload, r.value), (False, "2V", "OL", None, True, None))
        self.assertEqual(ask(self.sim, b":DMM:MEAS?"), "0.0000e+00\n")  # what the stock query makes of that
        self.sim.feed(b":DMM:AUTo ON")
        r = self.line()
        self.assertEqual((r.auto, r.range, r.value, r.overload), (True, "20V", 12.0, False))
        self.input[2] = 0.0                                             # and a reading of zero is a zero
        r = self.line()
        self.assertEqual((r.value_text, r.value, r.overload), ("0.0000", 0.0, False))
        self.input[2] = 1.5
        self.line()
        self.sim.feed(b":DMM:REL ON")
        self.input[2] = 1.0
        r = self.line()
        self.assertEqual((r.rel, r.value_text, r.value), (True, "-0.5000", -0.5))
        self.sim.feed(b":DMM:REL OFF")
        self.sim.feed(b":DMM:HOLD ON")
        held = self.line()
        self.input[2] = 1.9
        r = self.line()
        self.assertEqual((held.hold, r.hold, r.value, r.count), (True, True, held.value, held.count))   # frozen, not counted
        self.assertGreater(r.seq, held.seq)                             # the chip goes on sending
        self.sim.feed(b":DMM:HOLD OFF")
        self.assertEqual(self.line().value, 1.9)

    def test_the_numbers_begin_again_with_another_quantity_and_leave_out_what_is_no_number(self):
        self.sim.feed(b":MODe DMM")
        self.input[2] = 1.5
        for _ in range(6):
            r = self.line()
        self.assertEqual((r.count, r.minimum, r.maximum), (4, 1.5, 1.5))
        self.input[2] = 5000.0                                          # over 1000 V: OL, in no number
        for _ in range(3):
            r = self.line()
        self.assertEqual((r.overload, r.count, r.maximum), (True, 4, 1.5))
        self.input[2] = 1.7
        self.assertEqual(self.line().maximum, 1.7)
        self.sim.feed(b":DMM:REL ON")                                   # REL: another quantity
        self.assertEqual(self.line().count, 0)
        self.sim.feed(b":DMM:REL OFF")
        self.sim.feed(b":DMM:CONFigure RESistance")
        self.input[5] = 119.6
        for _ in range(4):
            r = self.line()
        self.assertEqual((r.count, r.minimum, r.stat_unit, r.fields["min"]), (2, 119.6, "ohm", "119.600"))
        self.sim.meter.screen_new = False                               # Meter screen = Stock: no numbers of the patch
        r = self.line()
        self.assertEqual((r.screen, r.count, r.minimum, r.stat_unit, r.value_text, r.value), ("stock", 0, None, None, "119.60", 119.6))

    def test_charge_in_dc_current_and_the_scopes_own_log(self):
        self.sim.dmm_frame = 0.5                                        # two readings a second
        self.sim._t0 -= 100.0                                           # (the scope has been on for a while)
        self.sim.s["mode"] = "DMM"
        self.sim.meter._function(7)
        self.input[7] = 3.6
        self.line()
        self.assertEqual(self.line().charge, "0.000mAh")
        self.sim._t0 -= 10.0                                            # ten seconds later: twenty readings of 3.6 A
        r = self.line()
        self.assertEqual((r.function, r.charge, r.log, r.rows), ("DCA", "9.000mAh", "off", 0))   # 3.6 A x 9 s (2 readings settle)
        self.sim._t0 -= 100.0
        self.assertEqual(self.line().charge, "109.00mAh")               # two decimals from 100 mAh on
        self.sim._t0 -= 1000.0
        self.assertEqual(self.line().charge, "1.109Ah")
        self.input[7] = -3.6                                            # signed: it runs back
        self.sim._t0 -= 2000.0
        self.assertEqual(self.line().charge, "-890.50mAh")              # 1.109 Ah - 3.6 A x 1999.5 s
        self.sim.dec.update(logging=True, logged=12)
        r = self.line()
        self.assertEqual((r.log, r.rows), ("on", 12))
        self.sim.meter._function(2)
        self.assertIsNone(self.line().charge)                           # counted in DC current only


class OverTheLink(helpers.LinkCase):
    def test_the_reply_is_read_up_to_its_end_line(self):
        link, sim = self.make(SimScope(build=NEW))
        sim.s["mode"] = "DMM"
        text = link.query(":DECode", "M").result(WAIT)
        self.assertTrue(text.startswith("# dmm fn=DCV range=2V"))
        self.assertTrue(text.endswith("rows=0\n# end"))
        self.assertTrue(parse_dmm_line(text).ended)
        self.assertEqual(sim.received[-1], b":DECode? M")
        self.assertIn("> :DECode? M", self.log_text())
        self.assertTrue(link.query(":DECode").result(WAIT).startswith("# proto=DMX"))     # the report, as before
        self.assertEqual(sim.crashes, [])

    def test_it_is_refused_before_the_queue_in_every_other_spelling(self):
        link, sim = self.make(SimScope(build=NEW))
        before = list(sim.received)
        for path in TABLE:
            for text in ("m", "W", "M 1", "Mx", "", " M", "M ", "1", "RUN", "KEY 9", 5, b"M"):
                with self.assertRaises(ScopeLinkError, msg=(path, text)):
                    link.query(path, text)
                with self.assertRaises(ScopeLinkError, msg=(path, text)):
                    link.poll(path, 0.0, lambda *a: None, text)
            if path != ":DECode":
                with self.assertRaises(ScopeLinkError, msg=path):
                    link.query(path, "M")
        self.assertEqual(sim.received, before)

    def test_it_can_be_polled(self):
        link, sim = self.make(SimScope(build=NEW))
        sim.s["mode"] = "DMM"
        got = []
        poll = link.poll(":DECode", 0.0, lambda path, value, error: got.append((path, value, error)), "M")
        self.wait_for(lambda: len(got) >= 5, "five polls")
        poll.cancel()
        self.assertTrue(all(path == ":DECode" and error is None and value.startswith("# dmm fn=") for path, value, error in got))
        seqs = [parse_dmm_line(value).seq for _, value, _ in got]
        self.assertEqual(seqs, sorted(set(seqs)))

    def test_the_line_tells_the_link_the_mode(self):
        """A :DMM setter needs multimeter mode; the link takes the line's word for it, as a :MODe? reply's."""
        link, sim = self.make(SimScope(build=NEW), state_max_age=30.0)
        sim.s["mode"] = "DMM"
        link.query(":DECode", "M").result(WAIT)
        self.assertEqual(link.set(":DMM:HOLD", "ON").result(WAIT), "ON")
        self.assertNotIn(b":MODe?", sim.received)                       # it did not have to ask
        sim.s["mode"] = "OSC"
        link.query(":DECode", "M").result(WAIT)                         # `# dmm off mode=0`
        before = len(sim.received)
        with self.assertRaisesRegex(ScopeLinkError, "the scope is in mode OSC"):
            link.set(":DMM:HOLD", "OFF").result(WAIT)
        self.assertEqual(len(sim.received), before)                     # refused without a word to the scope
        link.query(":DECode").result(WAIT)                              # the report says nothing about the mode
        with self.assertRaisesRegex(ScopeLinkError, "the scope is in mode OSC"):
            link.set(":DMM:HOLD", "OFF").result(WAIT)

    def test_an_older_build_answers_with_its_report_and_nothing_breaks(self):
        link, sim = self.make(SimScope(build=OLD))
        sim.s["mode"] = "DMM"
        text = link.query(":DECode", "M").result(WAIT)
        with self.assertRaises(ParseError):
            parse_dmm_line(text)
        self.assertTrue(parsers.parse_decode_report(text).ended)
        self.assertEqual(sim.crashes, [])

    def test_stock_firmware_is_not_asked(self):
        link, sim = self.make(SimScope(firmware="stock"))
        before = len(sim.received)
        with self.assertRaisesRegex(ScopeLinkError, "needs the patched firmware"):
            link.query(":DECode", "M").result(WAIT)
        self.assertEqual(len(sim.received), before)


class FirmwareSource(unittest.TestCase):
    """The two things this rests on, read in the firmware source itself (skipped where it is not there)."""

    def source(self, name):
        path = os.path.join(helpers.PROJECT, "fw", name)
        if not os.path.isfile(path):
            self.skipTest(f"fw/{name} not found")
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()

    def test_the_handler_looks_at_the_first_letter_in_either_case(self):
        text = self.source("decode_ui.c")
        self.assertIn("if ((FW_SCPI_ARG[0] | 0x20) == 'm')\n            meter_report();", text)
        self.assertIn('reply_str("# dmm");', text)
        self.assertIn('reply_str(!S.logging ? " log=off rows=" : S.log_err ? " log=err rows=" : " log=on rows=");', text)
        self.assertIn('reply_str("\\n# end\\n");', text)

    def test_the_words_of_the_line(self):
        text = self.source("meter.c")
        self.assertIn('{"fn=", "range=", "auto=", "hold=", "rel=", "val=", "unit=", "ol=", "seq=", "scr=",', text)
        self.assertIn('"n=", "min=", "avg=", "max=", "su=", "q="};', text)
        # su=: V A ohm nF as before; with a sensor also C F K, dBm / dBV, % or Scale's own unit (the app leaves such
        # statistics empty)
        self.assertIn('static const char *const un[MM_T] = {"V", "A", "Ohm", "nF"};', text)
        self.assertIn('return sen.ref == 5 ? "dBV" : "dBm";', text)
        self.assertIn('s = b == MM_OHM ? "ohm" : mm_out_unit(b);', text)
        self.assertIn('p = mm_cpy(out, k ? "mode=" : "off");', text)
        for unit in parsers.DMM_STAT_UNITS:
            self.assertIn(f'"{unit}"', text)


if __name__ == "__main__":
    unittest.main()
