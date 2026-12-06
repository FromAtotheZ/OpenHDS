"""The Multimeter page on a scope whose patch has the combined reply (`:DECode? M`, builds from
28899978 on): one question per reading, a real `OL`, auto / manual as the scope says it, every
reading of the meter chip counted once, the scope's own numbers beside the page's, the read-back of
a control taken from the next combined reply - and the stock questions, as before, for every scope
that has no such reply. (What the page does with the stock questions is tests/test_app_meter.py and
test_app_panels.py, which run on an older build and are as they were.)"""
import contextlib
import io
import math
import os
import shutil
import sys
import tempfile
import unittest

import app_helpers as ah
import helpers

sys.path.insert(0, os.path.join(helpers.DESKTOP, "tools"))
import realcheck  # noqa: E402

from scopeapp import commandlog, instmode, meterlog, meterread as mr, simbench, typed  # noqa: E402
from scopeapp.instmode import ModeWatch  # noqa: E402
from scopeapp.meter import Meter  # noqa: E402
from scopeapp.views import meterview  # noqa: E402
from scopelink import parsers  # noqa: E402
from scopelink.link import Firmware, Identity  # noqa: E402
from test_app_gui import BenchCase  # noqa: E402

NEW, OLD = mr.COMBINED_BUILD, 28861502
OHM = mr.OHM
ASK = ":DECode? M"
REAL_DCV = ("# dmm fn=DCV range=2V auto=1 hold=0 rel=0 val=0.0002 unit=V ol=0 seq=33 scr=new n=17 min=0.000200 "
            "avg=0.000241 max=0.000300 su=V q=- log=off rows=0")
REAL_OHM = ("# dmm fn=OHM range=100Mohm auto=1 hold=0 rel=0 val=OL unit=- ol=1 seq=90 scr=new n=0 min=- avg=- max=- "
            "su=- q=- log=off rows=0")


def sent(sim):
    return [p.decode("ascii") for p in sim.received]


def sets(sim):
    return [p for p in sent(sim) if not commandlog.is_query(p)]


def stock_questions(sim):
    return [c for c in sent(sim) if c.startswith(":DMM") and c.endswith("?")]


class TheLineInThePagesWords(unittest.TestCase):
    """meterread.has_combined and meterread.from_line: no scope, no Qt."""

    def identity(self, firmware=Firmware.PATCHED, build=NEW, patch=True, safe=False):
        return Identity("OWON,HDS2202S,1,V2.5.1", "HDS2202S_LS", firmware, build, patch, safe, False)

    def test_which_firmware_has_it(self):
        self.assertEqual((mr.COMBINED, mr.COMBINED_TEXT, mr.COMBINED_BUILD), (":DECode", "M", 28899978))
        self.assertTrue(mr.has_combined(self.identity()))
        self.assertTrue(mr.has_combined(self.identity(build=NEW + 1)))
        self.assertTrue(mr.has_combined(self.identity(build=29000000)))
        for other in (self.identity(build=NEW - 1), self.identity(build=OLD), self.identity(build=28771234),
                      self.identity(build=None), self.identity(build=True), self.identity(build=str(NEW)),
                      self.identity(patch=False),                                     # a build the link did not accept
                      self.identity(Firmware.SAFE_MODE, patch=False, safe=True),       # safe mode: the patch is off
                      self.identity(Firmware.STOCK, build=None, patch=False), None):
            self.assertFalse(mr.has_combined(other), other)

    def test_the_real_dc_volts_line(self):
        said = mr.from_line(parsers.parse_dmm_line(REAL_DCV))
        self.assertIs(said.function, mr.BY_KEY["dcv"])
        self.assertEqual((said.function_text, said.input, said.label, said.auto, said.hold, said.rel, said.seq),
                         ("DCV", "V", "2V", True, False, False, 33))
        self.assertEqual(said.reading, mr.Reading(mr.VALUE, 0.0002, "0.0002", "V"))
        self.assertEqual(said.scope, mr.ScopeNumbers("new", 17, 0.0002, 0.000241, 0.0003, "", "off", 0))

    def test_the_real_open_leads_line_is_an_overload(self):
        said = mr.from_line(parsers.parse_dmm_line(REAL_OHM))
        self.assertIs(said.function, mr.BY_KEY["res"])
        self.assertEqual((said.input, said.label, said.reading), ("", "100M" + OHM, mr.Reading(mr.OVERLOAD, text="OL")))
        self.assertEqual((said.scope.count, said.scope.minimum, said.scope.average, said.scope.maximum), (0, None, None, None))

    def test_every_function_name_of_the_firmware(self):
        expected = {"DCV": ("dcv", "V"), "DCmV": ("dcv", "mV"), "ACV": ("acv", "V"), "ACmV": ("acv", "mV"),
                    "DCA": ("dca", "A"), "DCmA": ("dca", "mA"), "DCuA": ("dca", "µA"), "ACA": ("aca", "A"),
                    "ACmA": ("aca", "mA"), "ACuA": ("aca", "µA"), "OHM": ("res", ""), "CAP": ("cap", ""),
                    "DIODE": ("diode", ""), "CONT": ("cont", "")}
        for name, (key, input_) in expected.items():
            said = mr.from_line(parsers.parse_dmm_line(f"# dmm fn={name}"))
            self.assertEqual((said.function.key, said.input), (key, input_), name)
        for name in ("DMM", "dcv", "TEMP", ""):                        # (`DMM` is the firmware's word for "none of them")
            said = mr.from_line(parsers.parse_dmm_line(f"# dmm fn={name} val=1 unit=V"))
            self.assertIsNone(said.function, name)

    def test_ranges_in_the_spelling_of_the_range_query(self):
        for text, label in (("2V", "2V"), ("750V", "750V"), ("200mV", "200mV"), ("200mA", "200mA"), ("10A", "10A"),
                            ("200ohm", "200" + OHM), ("20kohm", "20k" + OHM), ("100Mohm", "100M" + OHM), ("20nF", "20nF"),
                            ("2uF", "2uF"), ("20mF", "20mF"), ("-", ""), ("", ""), ("lots", ""), ("2 V", "")):
            line = parsers.parse_dmm_line(f"# dmm fn=DCV range={text}".rstrip("="))
            self.assertEqual(mr.from_line(line).label, label, text)
        self.assertEqual(mr.range_text(mr.from_line(parsers.parse_dmm_line("# dmm range=20kohm")).label), "20 k" + OHM)

    def test_the_reading_is_the_screens_own_text(self):
        def reading(words):
            return mr.from_line(parsers.parse_dmm_line("# dmm fn=DCV " + words)).reading
        self.assertEqual(reading("val=-12.34 unit=mV ol=0"), mr.Reading(mr.VALUE, -0.01234, "−12.34", "mV"))
        self.assertEqual(reading("val=012.34 unit=mV ol=0"), mr.Reading(mr.VALUE, 0.01234, "12.34", "mV"))    # the stock screen
        self.assertEqual(reading("val=-000.03 unit=V"), mr.Reading(mr.VALUE, -0.03, "−0.03", "V"))
        self.assertEqual(reading("val=0.0000 unit=V ol=0"), mr.Reading(mr.VALUE, 0.0, "0.0000", "V"))          # a zero is a zero
        self.assertEqual(reading("val=-0.0000 unit=V ol=0"), mr.Reading(mr.VALUE, 0.0, "0.0000", "V"))
        self.assertEqual(reading("val=9.980 unit=kohm"), mr.Reading(mr.VALUE, 9980.0, "9.980", "k" + OHM))
        self.assertEqual(reading("val=47.00 unit=uF").unit, "µF")
        self.assertEqual(reading("val=OL unit=- ol=1"), mr.Reading(mr.OVERLOAD, text="OL"))
        self.assertEqual(reading("val=OL unit=V"), mr.Reading(mr.OVERLOAD, text="OL"))        # the text says it too
        self.assertEqual(reading("val=1.234 unit=V ol=1"), mr.Reading(mr.OVERLOAD, text="OL"))
        self.assertEqual(reading("val=- unit=-"), mr.Reading(mr.NO_NUMBER))
        self.assertEqual(reading(""), mr.Reading(mr.NO_NUMBER))
        self.assertEqual(reading("val=---- unit=V"), mr.Reading(mr.NO_NUMBER, text="----", unit="V"))
        self.assertEqual(reading("val=1.234 unit=parsec").kind, mr.NO_NUMBER)                 # no unit known: no number claimed
        for kind in (mr.OVERLOAD, mr.NO_NUMBER):
            self.assertFalse(mr.Reading(kind).is_value)

    def test_the_scopes_own_charge_and_log(self):
        said = mr.from_line(parsers.parse_dmm_line("# dmm fn=DCA range=10A val=1.234 unit=A q=-12.345mAh log=on rows=17 "
                                                   "scr=new n=3 min=1.233000 avg=1.234012 max=1.235000 su=A"))
        self.assertEqual(said.scope, mr.ScopeNumbers("new", 3, 1.233, 1.234012, 1.235, "−12.345 mAh", "on", 17))
        self.assertEqual(mr.from_line(parsers.parse_dmm_line("# dmm q=1.234Ah")).scope.charge, "1.234 Ah")
        self.assertEqual(mr.from_line(parsers.parse_dmm_line("# dmm q=soon")).scope.charge, "soon")


class CombinedCase(ah.AppCase):
    def make(self, mode="DMM", active=True, build=NEW, **kw):
        sim = simbench.BenchSim(realistic=False, build=build)
        sim.dmm_input = lambda func, t: self.input.get(func, 0.0)
        self.input = {2: 1.2345, 1: 230.0, 7: 1.5, 6: 0.2, 5: 9980.0, 8: math.inf, 3: 0.612, 4: 4.7e-8}
        sim.s["mode"] = mode
        client, sim = self.make_client(sim)
        self.asked, self.answer, self.held = [], True, []
        confirm = lambda title, text: (self.asked.append((title, text)), self.answer)[1]     # noqa: E731
        self.watch = ModeWatch(client, confirm, period=0.03)
        self.folder = tempfile.mkdtemp(prefix="scopeapp_meter_")
        self.addCleanup(shutil.rmtree, self.folder, True)
        meter = Meter(client, self.watch, confirm, hold=lambda: self.held.append("hold"),
                      release=lambda: self.held.append("release"), period=0.0, settle=0.0, log_dir=self.folder, **kw)
        self.addCleanup(meter.shutdown)
        self.said = []
        meter.said.connect(self.said.append)
        self.watch.watch(True)
        if active:
            meter.set_active(True)
        if mode == "DMM" and active:
            ah.pump(lambda: meter.stats.count >= 1, "the first counted reading")
        return meter, client, sim

    def counted(self, meter, more=3):
        target = meter.stats.count + meter.stats.skipped + more
        ah.pump(lambda: meter.stats.count + meter.stats.skipped >= target, "readings to be counted")

    def settled(self, meter, client):
        ah.pump(lambda: not meter.pending and not meter._awaited and client.outstanding <= 1, "the read-back")

    def freeze_the_chip(self, sim):
        """The meter chip sends one more reading and then none for an hour: every reply after it
        repeats its `seq`. (The simulator's state is set, nothing is sent: the link's thread owns its pipe.)"""
        sim.dmm_frame = 3600.0


class OneQuestion(CombinedCase):
    def test_the_round_is_one_question(self):
        meter, client, sim = self.make()
        self.assertTrue(meter.combined)
        ah.pump_for(0.3)
        self.assertEqual(sets(sim), [])
        self.assertEqual(client.sets, [])
        self.assertLessEqual(set(sent(sim)), {"*IDN?", ":MODel?", ":DECode?", ":MODe?", ASK})
        self.assertEqual(stock_questions(sim), [])              # not one :DMM question
        self.assertGreater(sent(sim).count(ASK), 10)
        self.assertEqual(sim.crashes, [])
        self.assertEqual(self.held, ["hold"])

    def test_the_mode_watch_rests_while_the_line_keeps_naming_the_mode(self):
        meter, client, sim = self.make()
        ah.pump_for(0.1)
        before = sent(sim).count(":MODe?")
        ah.pump_for(0.4)                                        # a dozen periods of the watch
        self.assertLessEqual(sent(sim).count(":MODe?") - before, 1)
        self.assertEqual(self.watch.mode, "DMM")
        meter.set_active(False)                                 # nobody reads the line any more: the watch asks again
        ah.pump(lambda: sent(sim).count(":MODe?") >= before + 4, "the watch's own questions")

    def test_what_is_on_show(self):
        meter, client, sim = self.make()
        self.assertIs(meter.function, mr.BY_KEY["dcv"])
        self.assertEqual((meter.label, meter.label_known, meter.rel, meter.rel_known, meter.hold), ("2V", True, None, True, False))
        self.assertEqual((meter.ranging, meter.input, meter.input_name()), ("auto", "V", "V"))
        self.assertEqual(meter.shown.reading, mr.Reading(mr.VALUE, 1.2345, "1.2345", "V"))
        self.assertEqual(meter.shown.counted, "counted")
        ah.pump(lambda: meter.rate > 1.0, "the rate")
        self.assertFalse(meter.stale())
        self.assertEqual(meter.problem, "")

    def test_a_real_overload_and_a_real_zero(self):
        meter, client, sim = self.make()
        self.input[2] = 0.0
        ah.pump(lambda: meter.stats.minimum == 0.0, "the zeros to count")
        self.assertEqual(meter.shown.reading, mr.Reading(mr.VALUE, 0.0, "0.0000", "V"))      # a zero, and nothing in doubt
        self.assertEqual(meter.stats.left_out, {})
        self.assertFalse(meter.zero_counts)                     # nobody had to say so
        self.input[2] = 5000.0                                  # over 1000 V
        ah.pump(lambda: meter.stats.left_out.get("OL", 0) >= 5, "overloads")
        self.assertEqual(meter.shown.reading, mr.Reading(mr.OVERLOAD, text="OL"))
        self.assertEqual(meter.shown.counted, "left out: overload")
        self.assertEqual((meter.stats.minimum, meter.stats.maximum), (0.0, 1.2345))          # no overload in any number
        self.assertEqual(list(meter.stats.left_out), ["OL"])
        self.assertGreaterEqual(int(meter.trend.columns()[5].sum()), 5)                      # marked on the trend
        self.input[2] = 1.3
        ah.pump(lambda: meter.stats.maximum == 1.3, "readings after the overload")

    def test_open_leads_in_resistance(self):
        meter, client, sim = self.make()
        self.input[5] = math.inf
        sim.meter._function(5)
        ah.pump(lambda: meter.function is mr.BY_KEY["res"] and meter.stats.skipped >= 3, "the overload readings")
        self.assertEqual((meter.label, meter.stats.count, meter.stats.minimum), ("100M" + OHM, 0, None))
        self.assertEqual(meter.shown.reading.kind, mr.OVERLOAD)
        self.assertEqual(list(meter.stats.left_out), ["OL"])
        self.assertEqual(meter.since_why, "the function changed")

    def test_the_same_reading_again_is_counted_once(self):
        meter, client, sim = self.make()
        self.counted(meter, 3)
        self.freeze_the_chip(sim)
        ah.pump_for(0.1)
        count, columns, asked = meter.stats.count, int(meter.trend.n.sum()), sent(sim).count(ASK)
        ah.pump(lambda: sent(sim).count(ASK) >= asked + 25, "more questions")
        self.assertEqual((meter.stats.count, int(meter.trend.n.sum()), meter.stats.skipped), (count, columns, 0))
        self.assertFalse(meter.stale())                         # the reading on show is still the scope's
        self.assertEqual(meter.shown.counted, "counted")
        sim.dmm_frame = 0.0                                     # the chip sends again
        ah.pump(lambda: meter.stats.count >= count + 5, "new readings")

    def test_log_and_charge_take_each_reading_once(self):
        self.now = 1_800_000_000.0
        meter, client, sim = self.make(clock=lambda: self.now)
        meter.reading.connect(lambda: setattr(self, "now", self.now + 0.1))
        meter.set_function("dca")
        self.settled(meter, client)
        ah.pump(lambda: meter.charge.measured > 0.5, "some charge")
        path = os.path.join(self.folder, "once.csv")
        self.assertTrue(meter.start_log(path, "every"))
        ah.pump(lambda: meter.log.rows >= 4, "rows")
        self.freeze_the_chip(sim)
        ah.pump_for(0.1)
        rows, coulombs, asked = meter.log.rows, meter.charge.coulombs, sent(sim).count(ASK)
        ah.pump(lambda: sent(sim).count(ASK) >= asked + 25, "more questions")
        self.assertEqual((meter.log.rows, meter.charge.coulombs), (rows, coulombs))
        meter.stop_log()
        got = meterlog.load(path)
        self.assertEqual((got.zero, {r.function for r in got.rows}, {r.label for r in got.rows}), ("counted as 0", {"DCA"}, {"10A"}))
        self.assertTrue(all(r.n == 1 and r.lo == 1.5 for r in got.rows))
        self.assertEqual(sets(sim), [":DMM:CONFigure:CURRent DC"])

    def test_auto_and_manual_are_the_scopes_word(self):
        meter, client, sim = self.make()
        self.assertEqual(meter.ranging, "auto")
        sim.meter.key_range()                                   # RANGE on the scope's own keys
        ah.pump(lambda: meter.ranging == "manual", "manual")
        self.assertEqual(meter.label, "2V")
        sim.meter.key_range()
        ah.pump(lambda: meter.label == "20V", "the next range")
        since = meter.since
        sim.meter.key_auto()
        ah.pump(lambda: meter.ranging == "auto" and meter.label == "2V", "auto")
        self.assertEqual((meter.since, sets(sim), client.sets), (since, [], []))            # a range alone restarts nothing

    def test_a_key_on_the_scope_starts_the_numbers_again_and_mixes_nothing(self):
        meter, client, sim = self.make()
        self.counted(meter, 5)
        sim.meter._function(5)
        ah.pump(lambda: meter.function is mr.BY_KEY["res"] and meter.stats.count >= 3, "resistance readings")
        self.assertEqual(meter.since_why, "the function changed")
        self.assertEqual((meter.stats.minimum, meter.stats.maximum, meter.label), (9980.0, 9980.0, "20k" + OHM))
        self.assertEqual(meter.trend.limits(), (9980.0, 9980.0))
        sim.meter._function(2)
        ah.pump(lambda: meter.function is mr.BY_KEY["dcv"] and meter.stats.count >= 2, "volts again")
        self.input[2] = 0.05
        sim.meter._input_swap("MV")                             # F3 on the scope: the mV input
        ah.pump(lambda: meter.input == "mV" and meter.stats.count >= 2, "the mV input")
        self.assertEqual((meter.since_why, meter.label, meter.input_name()), ("the input changed", "200mV", "mV"))
        self.assertEqual((meter.stats.minimum, meter.stats.maximum), (0.05, 0.05))
        self.assertEqual(meter.shown.reading, mr.Reading(mr.VALUE, 0.05, "50.00", "mV"))
        self.assertEqual(sets(sim), [])

    def test_hold_and_rel_from_the_scopes_own_keys(self):
        meter, client, sim = self.make()
        self.counted(meter, 3)
        sim.meter.key_rel()                                     # the Trigger key in multimeter mode
        ah.pump(lambda: meter.rel is not None and meter.rel.text != "", "REL and its reference")
        self.assertEqual((meter.rel.text, meter.rel.value, meter.since_why), ("1.2345 V", 1.2345, "REL was switched on"))
        self.assertEqual(stock_questions(sim), [":DMM:REL?"])    # the one stock question: the line does not carry the reference
        self.input[2] = 1.5
        ah.pump(lambda: meter.stats.maximum is not None and meter.stats.maximum > 0.25, "relative readings")
        self.assertAlmostEqual(meter.stats.maximum, 0.2655, places=6)
        self.assertEqual(meter.stats.minimum, 0.0)              # at the reference itself: a zero, counted
        ah.pump_for(0.15)
        self.assertEqual(stock_questions(sim), [":DMM:REL?"])    # asked once, not with every reading
        sim.meter.key_rel()
        ah.pump(lambda: meter.rel is None, "REL off")
        self.assertEqual(meter.since_why, "REL was switched off")
        self.counted(meter, 2)
        sim.meter.key_hold()                                    # Run/Stop
        ah.pump(lambda: meter.hold is True, "HOLD")
        frozen, count = meter.shown, meter.stats.count
        self.input[2] = 1.9
        ah.pump_for(0.15)
        self.assertIs(meter.shown, frozen)
        self.assertEqual(meter.stats.count, count)
        sim.meter.key_hold()
        ah.pump(lambda: meter.stats.maximum == 1.9, "readings after the hold")
        self.assertEqual(sets(sim), [])

    def test_the_scopes_own_numbers_come_with_the_reading(self):
        meter, client, sim = self.make()
        for volts in (1.5, 1.1, 1.3):
            self.input[2] = volts
            self.counted(meter, 4)
        own = meter.scope
        self.assertEqual((own.screen, own.minimum, own.maximum, own.charge, own.log, own.rows), ("new", 1.1, 1.5, "", "off", 0))
        self.assertTrue(1.1 < own.average < 1.5)
        self.assertGreaterEqual(own.count, meter.stats.count)   # the scope sees every reading of its chip
        self.assertEqual((meter.stats.minimum, meter.stats.maximum), (1.1, 1.5))
        sim.meter.screen_new = False                            # Meter screen = Stock on the scope: it keeps none
        ah.pump(lambda: meter.scope.screen == "stock", "the stock screen")
        self.assertEqual((meter.scope.count, meter.scope.minimum), (0, None))
        self.assertEqual(meter.shown.reading, mr.Reading(mr.VALUE, 1.3, "1.3000", "V"))

    def test_a_mode_key_on_the_scope_is_heard_from_the_line(self):
        meter, client, sim = self.make()
        self.watch._timer.setInterval(60_000)                   # the watch itself would not notice for a minute
        sim.s["mode"] = "AG"
        ah.pump(lambda: not meter.polling, "the readings to stop")
        self.assertEqual((self.watch.mode, meter.why_idle()), ("AG", "The scope is in generator mode."))
        self.assertEqual(self.held, ["hold", "release"])
        ah.answered(client)
        asked = len(sim.received)
        ah.pump_for(0.15)
        self.assertEqual(sent(sim)[asked:], [])                 # nothing of the multimeter is asked there
        self.assertEqual(sets(sim), [])

    def test_a_line_without_seq_is_shown_and_not_counted(self):
        meter, client, sim = self.make()
        self.counted(meter, 2)
        words = sim.meter.reply_words
        sim.meter.reply_words = lambda: [w for w in words() if not w.startswith("seq=")]
        ah.pump(lambda: meter.problem, "the problem")
        self.assertIn("no seq=", meter.problem)
        count = meter.stats.count
        self.input[2] = 1.7
        ah.pump(lambda: meter.shown.reading.value == 1.7, "the reading on show")
        ah.pump_for(0.1)
        self.assertEqual((meter.stats.count, meter.stats.maximum), (count, 1.2345))

    def test_the_numbers_go_on_after_the_panel_was_away(self):
        meter, client, sim = self.make()
        self.counted(meter, 3)
        meter.set_active(False)
        self.assertFalse(meter.polling)
        count, since = meter.stats.count, meter.since
        ah.answered(client)
        self.assertEqual(meter.stats.count, count)              # a reply that came after the stop is not counted
        asked = len(sim.received)
        ah.pump_for(0.15)
        self.assertNotIn(ASK, sent(sim)[asked:])
        self.input[2] = 1.4
        meter.set_active(True)
        ah.pump(lambda: meter.stats.maximum == 1.4, "readings after the pause")
        self.assertEqual((meter.since, meter.stats.minimum, meter.ranging), (since, 1.2345, "auto"))
        self.assertGreater(meter.stats.count, count)

    def test_no_scope(self):
        meter, client, sim = self.make()
        sim.disappear()
        ah.pump(lambda: client.state == "lost", "the link to go")
        self.assertFalse(meter.polling)
        self.assertEqual(meter.why_idle(), "No scope connected.")
        self.assertTrue(meter.combined)                         # what was taken stays on show as it was
        self.assertFalse(meter.set_hold(True))


class Controls(CombinedCase):
    def spy(self, meter):
        """What stood on the page when a combined reply was taken as a read-back."""
        seen = []
        original = meter._read_backs

        def read_backs(said):
            if meter._awaited:
                seen.append((sorted(meter._awaited), sorted(meter.pending), said))
            return original(said)
        meter._read_backs = read_backs
        return seen

    def test_function_with_its_read_back_from_the_next_combined_reply(self):
        meter, client, sim = self.make()
        seen = self.spy(meter)
        self.assertTrue(meter.set_function("res"))
        self.assertIs(meter.pending["function"], mr.BY_KEY["res"])
        self.assertIs(meter.function, mr.BY_KEY["dcv"])                 # the scope's word still stands
        self.settled(meter, client)
        self.assertIs(meter.function, mr.BY_KEY["res"])
        self.assertRegex(meter.notes["function"].text, r"^read back Resistance in \d\.\d s$")
        self.assertTrue(meter.notes["function"].ok)
        self.assertEqual(len(seen), 1)
        awaited, pending, said = seen[0]
        self.assertEqual((awaited, pending, said.function.key), (["function"], ["function"], "res"))     # it waited for that reply
        commands = sent(sim)
        at = commands.index(":DMM:CONFigure RESistance")
        self.assertEqual(commands[at + 1], ":DMM:CONFigure?")           # the link's own read-back of the set ...
        self.assertIn(ASK, commands[at + 2:])                           # ... and then the reply the page takes it from
        self.assertEqual(sets(sim), [":DMM:CONFigure RESistance"])
        self.assertEqual(self.asked, [])
        for key, command in (("cont", ":DMM:CONFigure CONTinuity"), ("diode", ":DMM:CONFigure DIODe"),
                             ("cap", ":DMM:CONFigure CAPacitance"), ("acv", ":DMM:CONFigure:VOLTage AC"),
                             ("dcv", ":DMM:CONFigure:VOLTage DC")):
            meter.set_function(key)
            self.settled(meter, client)
            self.assertIs(meter.function, mr.BY_KEY[key])
            self.assertEqual(sets(sim)[-1], command)
            self.assertRegex(meter.notes["function"].text, f"^read back {mr.BY_KEY[key].name} in")
        self.assertEqual(sim.crashes, [])

    def test_a_current_function_asks_about_the_leads_first(self):
        meter, client, sim = self.make()
        self.answer = False
        self.assertFalse(meter.set_function("dca"))
        self.assertEqual((sets(sim), self.asked[-1][0]), ([], "Measure current?"))
        self.answer = True
        self.assertTrue(meter.set_function("dca"))
        self.settled(meter, client)
        self.assertIs(meter.function, mr.BY_KEY["dca"])
        self.assertEqual((meter.input, meter.label), ("A", "10A"))
        self.assertEqual(sets(sim), [":DMM:CONFigure:CURRent DC"])

    def test_range_step_and_auto_say_what_the_scope_reports(self):
        meter, client, sim = self.make()
        seen = self.spy(meter)
        self.assertTrue(meter.step_range())
        self.assertEqual((meter.pending["range"], meter.ranging), ("next", "auto"))     # not claimed before the scope says so
        self.settled(meter, client)
        self.assertEqual((meter.label, meter.ranging), ("2V", "manual"))
        self.assertRegex(meter.notes["range"].text, r"^read back 2 V, manual in \d\.\d s$")
        meter.step_range()
        self.settled(meter, client)
        self.assertEqual((meter.label, meter.ranging), ("20V", "manual"))
        self.assertTrue(meter.auto_range())
        self.settled(meter, client)
        self.assertEqual((meter.label, meter.ranging), ("2V", "auto"))
        self.assertRegex(meter.notes["range"].text, r"^read back 2 V, automatic in")
        self.assertEqual(sets(sim), [":DMM:RANGe ON", ":DMM:RANGe ON", ":DMM:AUTo ON"])
        self.assertEqual([entry[:2] for entry in seen], [(["range"], ["range"])] * 3)
        sim.meter._function(4)
        ah.pump(lambda: meter.function is mr.BY_KEY["cap"], "capacitance")
        self.assertFalse(meter.step_range())
        self.assertEqual(meter.notes["range"].text, "This function has no range to step through by hand.")
        self.assertEqual(len(sets(sim)), 3)

    def test_the_input_is_changed_only_after_the_scope_confirmed_the_function(self):
        meter, client, sim = self.make()
        self.assertTrue(meter.set_input("mV"))
        self.assertEqual(meter.pending["input"], "mV")
        self.settled(meter, client)
        self.assertEqual((meter.label, meter.input, meter.since_why), ("200mV", "mV", "the input changed"))
        self.assertRegex(meter.notes["input"].text, r"^read back the mV input, 200 mV in")
        commands = sent(sim)
        at = commands.index(":DMM:RANGe MV")
        self.assertIn(ASK, commands[at - 2:at])                 # asked just before, with the combined question
        self.assertNotIn(":DMM:CONFigure:VOLTage?", commands)
        self.assertFalse(meter.set_input("mA"))
        self.assertIn("mA is an input of the current functions only", meter.notes["input"].text)
        meter.set_input("V")
        self.settled(meter, client)
        self.assertEqual((meter.label, meter.input, sets(sim)), ("2V", "V", [":DMM:RANGe MV", ":DMM:RANGe V"]))

    def test_v_is_never_sent_into_a_current_function(self):
        """`:DMM:RANGe V` there would switch the 10 A input to mA."""
        meter, client, sim = self.make()
        self.freeze_the_chip(sim)                               # (so that the page does not learn of the key by itself)
        seen = meter._take_combined
        meter._take_combined = lambda said: False               # the page still believes in volts ...
        sim.meter._function(7)                                  # ... while a key on the scope went to DC current
        self.assertTrue(meter.set_input("mV"))
        ah.pump(lambda: "input" not in meter.pending and "input" in meter.notes, "the refusal")
        meter._take_combined = seen
        self.assertEqual(meter.notes["input"].text, "not sent: the scope is not in a voltage function any more")
        self.assertEqual(sets(sim), [])
        self.assertEqual(sim.s["dmm"]["asel"], 2)               # still the 10 A input

    def test_hold_freezes_the_reading_and_the_numbers(self):
        meter, client, sim = self.make()
        self.counted(meter, 3)
        self.assertTrue(meter.set_hold(True))
        self.assertIs(meter.pending["hold"], True)
        self.settled(meter, client)
        self.assertIs(meter.hold, True)
        self.assertRegex(meter.notes["hold"].text, r"^read back ON in \d\.\d s$")
        frozen, count = meter.shown, meter.stats.count
        self.input[2] = 1.9
        ah.pump_for(0.2)
        self.assertIs(meter.shown, frozen)
        self.assertEqual((meter.stats.count, meter.stats.maximum), (count, 1.2345))
        self.assertFalse(meter.stale())
        meter.set_hold(False)
        self.settled(meter, client)
        self.assertRegex(meter.notes["hold"].text, r"^read back OFF in")
        ah.pump(lambda: meter.stats.maximum == 1.9, "readings after the hold")
        self.assertEqual(sets(sim), [":DMM:HOLD ON", ":DMM:HOLD OFF"])

    def test_rel_with_its_reference(self):
        meter, client, sim = self.make()
        self.counted(meter, 2)
        self.assertTrue(meter.set_rel(True))
        self.settled(meter, client)
        self.assertEqual((meter.rel.text, meter.rel.value), ("1.2345 V", 1.2345))
        self.assertRegex(meter.notes["rel"].text, r"^read back reference 1\.2345 V in")
        self.assertEqual(meter.since_why, "REL was switched on")
        self.assertEqual(stock_questions(sim), [":DMM:REL?"])    # the link's read-back of the command: the reference
        self.input[2] = 1.5
        ah.pump(lambda: meter.stats.maximum is not None and meter.stats.maximum > 0.25, "relative readings")
        self.assertAlmostEqual(meter.stats.maximum, 0.2655, places=6)
        meter.set_rel(False)
        self.settled(meter, client)
        self.assertEqual((meter.rel, meter.since_why), (None, "REL was switched off"))
        self.assertRegex(meter.notes["rel"].text, r"^read back OFF in")
        self.assertEqual(sets(sim), [":DMM:REL ON", ":DMM:REL OFF"])

    def test_a_command_that_does_not_take_is_shown_as_what_the_scope_says(self):
        meter, client, sim = self.make()
        sim._root.find("DMM").find("HOLD").setter = lambda arg: 3       # a scope that refuses HOLD
        meter.set_hold(True)
        self.settled(meter, client)
        self.assertIs(meter.hold, False)
        self.assertRegex(meter.notes["hold"].text, r"^read back OFF in")       # asked for ON; the page shows the scope's word

    def test_leaving_the_page_does_not_leave_a_control_waiting_for_ever(self):
        meter, client, sim = self.make()
        meter.set_function("res")
        meter.set_active(False)
        ah.pump(lambda: not meter.pending and client.outstanding == 0, "the command to end")
        self.assertEqual((meter._awaited, sets(sim)), ({}, [":DMM:CONFigure RESistance"]))
        self.assertIn("function", meter.notes)

    def test_outside_multimeter_mode_nothing_is_asked_and_nothing_is_set(self):
        meter, client, sim = self.make(mode="OSC")
        ah.pump(lambda: self.watch.mode == "OSC", "the mode")
        ah.pump_for(0.2)
        self.assertTrue(meter.combined)                         # known from the identity, before anything is read
        self.assertFalse(meter.polling)
        self.assertNotIn(ASK, sent(sim))
        self.assertEqual(stock_questions(sim), [])
        for action in (lambda: meter.set_function("res"), meter.step_range, meter.auto_range, lambda: meter.set_input("mV"),
                       lambda: meter.set_hold(True), lambda: meter.set_rel(True), lambda: meter.start_log()):
            self.assertFalse(action())
        self.assertEqual((sets(sim), self.asked), ([], []))


class Fallback(CombinedCase):
    def test_an_older_build_is_read_with_the_stock_questions_only(self):
        for build in (NEW - 1, OLD):
            meter, client, sim = self.make(build=build)
            ah.pump(lambda: meter.label_known and meter.rel_known and meter.hold is not None, "the state")
            ah.pump_for(0.15)
            self.assertFalse(meter.combined)
            self.assertNotIn(ASK, sent(sim))
            self.assertLessEqual(set(sent(sim)), {":MODe?", ":DMM:MEAS?", ":DMM:CONFigure:VOLTage?", ":DMM:REL?", ":DMM:RANGe?",
                                                  ":DMM:HOLD?", "*IDN?", ":MODel?", ":DECode?"})
            self.assertEqual((meter.ranging, meter.scope, meter.input), (None, None, None))
            self.assertEqual(meter.shown.reading, mr.Reading(mr.VALUE, 1.2345))            # no text of the screen: as before
            self.input[2] = 0.0
            ah.pump(lambda: meter.stats.left_out.get("0/OL", 0) >= 3, "zeros that may be overloads")
            self.assertEqual(meter.shown.reading.kind, mr.ZERO_OR_OL)
            self.assertEqual(self.said, [])
            meter.shutdown()
            client.shutdown()

    def test_stock_firmware_and_safe_mode(self):
        for firmware in ("stock", "safe"):
            sim = simbench.BenchSim(realistic=False, firmware=firmware, build=NEW)
            sim.s["mode"] = "DMM"
            client, sim = self.make_client(sim)
            watch = ModeWatch(client, lambda *a: True, period=0.03)
            meter = Meter(client, watch, lambda *a: True, period=0.0, settle=0.0)
            watch.watch(True)
            meter.set_active(True)
            ah.pump(lambda: meter.stats.count >= 2, "readings")
            self.assertFalse(meter.combined, firmware)
            self.assertNotIn(ASK, sent(sim))
            meter.shutdown()
            client.shutdown()

    def test_a_scope_that_answers_with_something_else_is_read_the_stock_way_from_then_on(self):
        meter, client, sim = self.make(active=False)
        sim.build = NEW - 1                                     # the build number promised the line; the firmware has none
        meter.set_active(True)
        ah.pump(lambda: meter.stats.count >= 3, "readings by the stock questions")
        self.assertFalse(meter.combined)
        self.assertEqual(sent(sim).count(ASK), 1)               # asked once, and not again
        self.assertEqual(len(self.said), 1)
        self.assertIn("did not answer :DECode? M with its multimeter line", self.said[0])
        self.assertGreater(sent(sim).count(":DMM:MEAS?"), 3)
        self.assertIsNone(meter.ranging)
        meter.set_active(False)
        meter.set_active(True)                                  # the same connection: it is not tried again
        self.counted(meter, 2)
        self.assertEqual(sent(sim).count(ASK), 1)
        sim.build = NEW                                         # (an update, say) and a new connection: tried again
        client.close()
        client.open()
        ah.pump(lambda: client.state == "connected", "the link")
        ah.pump(lambda: meter.combined and meter.ranging == "auto", "the combined reply")
        self.assertEqual(sim.crashes, [])


class PanelCase(BenchCase):
    def make(self, mode="DMM", build=NEW, **kw):
        sim = simbench.BenchSim(realistic=False, build=build, **kw)
        sim.s["mode"] = mode
        sim.dmm_input = lambda func, t: self.input.get(func, 0.0)
        self.input = {2: 12.345, 7: 1.5, 5: 119.6, 8: math.inf}
        bench, sim = self.make_bench(sim)
        bench.instrument._timer.setInterval(30)
        bench.meter.period = bench.meter.settle = 0.0
        bench.meter.log_dir = os.path.join(bench.sessions_dir, "meterlogs")
        bench.confirm = lambda title, text: (bench.asked.append(title), True)[1]
        bench.window.nav.instruments["meter"].click()
        return bench, sim, bench.window.meter


class ThePage(PanelCase):
    def test_the_reading_the_chips_and_the_scopes_own_numbers(self):
        bench, sim, mv = self.make()
        ah.pump(lambda: bench.meter.stats.count >= 3 and not mv.scope_line.isHidden(), "readings")
        function, number, unit, kind, sub = mv.texts()
        self.assertEqual((function, number, unit, kind, sub), ("DC VOLTAGE", "12.345", "V", "value", ""))
        self.assertEqual((mv.chips["range"].text(), mv.chips["ranging"].text(), mv.chips["ranging"].lit), ("20 V", "AUTO", True))
        self.assertEqual(mv.chips["ranging"].toolTip(), "Automatic ranging, as the scope reports it")
        self.assertEqual(mv.ranging_note.shown_text(), "auto, as the scope reports it")
        self.assertEqual(mv.numbers()["min"][0], "12.345 V")
        ah.pump(lambda: "avg" in mv.scope_line.text(), "the scope's numbers")
        self.assertRegex(mv.scope_line.text(), r"^on the scope: n \d+ · min 12\.345 V · avg 12\.3450 V · max 12\.345 V$")
        self.assertTrue(mv.numbers_section.isHidden())          # no "A reading of exactly 0 is zero" to tick
        self.assertEqual(mv.reading_card.height(), meterview.CARD_HEIGHT_SCOPE)
        self.assertIn("this panel reads it", mv.mode.texts()[1])
        sim.meter.key_range()                                   # a key on the scope: the chip follows without a click here
        ah.pump(lambda: mv.chips["ranging"].text() == "MANUAL", "MANUAL")
        self.assertEqual(mv.chips["ranging"].toolTip(), "A manual range, as the scope reports it")
        self.assertEqual(sets(sim), [])

    def test_an_overload_is_ol_and_a_zero_is_zero(self):
        bench, sim, mv = self.make()
        self.input[5] = math.inf
        sim.meter._function(5)
        ah.pump(lambda: bench.meter.function is not None and bench.meter.function.key == "res"
                and bench.meter.stats.skipped >= 2, "the open-circuit readings")
        function, number, unit, kind, sub = mv.texts()
        self.assertEqual((function, number, unit, kind), ("RESISTANCE", "OL", "", "overload"))
        self.assertEqual(sub, meterview.OVERLOAD)
        self.assertEqual((mv.numbers()["min"][0], mv.numbers()["count"][0]), ("–", "0"))
        self.assertRegex(mv.numbers()["count"][1], r"^left out: \d+ × OL$")
        self.assertEqual(mv.scope_line.text(), "on the scope: n 0")
        self.input[2] = 0.0
        sim.meter._function(2)
        ah.pump(lambda: bench.meter.function is not None and bench.meter.function.key == "dcv"
                and bench.meter.stats.count >= 2, "the zero readings")
        self.assertEqual(mv.texts()[1:5], ("0.0000", "V", "value", ""))
        self.assertEqual(mv.numbers()["min"][0], "0.0000 V")
        self.assertEqual(mv.numbers()["count"][1], "")
        self.assertEqual(sets(sim), [])

    def test_controls_show_the_read_back_of_the_next_reply(self):
        bench, sim, mv = self.make()
        ah.pump(lambda: bench.meter.stats.count >= 1, "the meter's state")
        mv.function_rows[1].button("res").click()
        self.assertEqual(mv.notes["function"].shown_text(), "sent, waiting for the read-back")
        self.assertEqual(mv.function_rows[0].value, "dcv")
        ah.pump(lambda: not bench.meter.pending and bench.meter.function.key == "res", "the read-back")
        self.assertEqual((mv.function_rows[1].value, mv.function_rows[0].value), ("res", None))
        self.assertRegex(mv.notes["function"].shown_text(), r"read back Resistance in \d\.\d s")
        mv.next.click()
        ah.pump(lambda: not bench.meter.pending and bench.meter.ranging == "manual", "the range read-back")
        self.assertEqual((mv.chips["ranging"].text(), mv.ranging_note.shown_text()), ("MANUAL", "manual, as the scope reports it"))
        mv.toggles["hold"].click()
        ah.pump(lambda: bench.meter.hold is True and not bench.meter.pending, "HOLD")
        self.assertTrue(mv.chips["hold"].lit)
        self.assertIn("HOLD: this is the reading that was on show", mv.texts()[4])
        mv.toggles["hold"].click()
        ah.pump(lambda: bench.meter.hold is False and not bench.meter.pending, "HOLD off")
        mv.toggles["rel"].click()
        ah.pump(lambda: bench.meter.rel is not None and not bench.meter.pending, "REL")
        self.assertEqual(mv.toggle_texts["rel"].text(), "to 119.60 " + OHM)
        self.assertEqual(sets(sim), [":DMM:CONFigure RESistance", ":DMM:RANGe ON", ":DMM:HOLD ON", ":DMM:HOLD OFF", ":DMM:REL ON"])
        self.assertEqual(sim.crashes, [])

    def test_the_scopes_charge_and_log_in_dc_current(self):
        bench, sim, mv = self.make()
        sim.meter._function(7)
        sim.dec.update(logging=True, logged=4)
        ah.pump(lambda: bench.meter.function is not None and bench.meter.function.key == "dca"
                and bench.meter.stats.count >= 3, "current readings")
        ah.pump(lambda: "charge" in mv.scope_line.text(), "the scope's own charge")
        self.assertRegex(mv.scope_line.text(), r"^on the scope: n \d+ · min 1\.500 A · avg 1\.5000 A · max 1\.500 A · "
                                               r"charge \d+\.\d\d\d mAh · its log on, 4 rows$")
        self.assertRegex(mv.charge.text(), r"^charge ")            # the page's own counter stands beside it

    def test_with_an_older_build_the_page_is_as_it_was(self):
        bench, sim, mv = self.make(build=OLD)
        ah.pump(lambda: bench.meter.label_known and bench.meter.stats.count >= 1, "the meter's state")
        self.assertFalse(bench.meter.combined)
        self.assertEqual(mv.chips["ranging"].text(), "AUTO?")
        self.assertFalse(mv.numbers_section.isHidden())
        self.assertTrue(mv.scope_line.isHidden())
        self.assertEqual(mv.reading_card.height(), meterview.CARD_HEIGHT)
        self.assertEqual(mv.ranging_note.shown_text(), "auto or manual: the scope does not report it")
        self.input[2] = 0.0
        ah.pump(lambda: bench.meter.stats.skipped >= 2, "the zero readings")
        self.assertEqual(mv.texts()[1:4], ("0 or OL", "", "doubt"))
        self.assertNotIn(ASK, sent(sim))

    def test_the_command_log_knows_the_question(self):
        bench, sim, mv = self.make()
        ah.pump(lambda: bench.meter.stats.count >= 3, "readings")
        rows = [e for e in bench.client.log.exchanges() if e.sent == ASK]
        self.assertGreater(len(rows), 2)
        self.assertTrue(all(e.polling and e.state == "plain" and e.reply.startswith("# dmm fn=DCV") for e in rows[:-1]))
        self.assertEqual([e for e in bench.client.log.exchanges(hide_polling=True) if e.sent == ASK], [])


class SmallThings(unittest.TestCase):
    def test_the_typed_line_takes_the_one_spelling(self):
        t = typed.parse(":DECode? M")
        self.assertEqual((t.kind, t.path, t.value, t.command, t.refusal, t.caution), ("query", ":DECode", "M", ASK, None, False))
        self.assertEqual(typed.parse("  :DECode? M ").command, ASK)
        self.assertEqual(typed.parse(":DECode?").value, None)
        for text in (":DECode? m", ":DECode? W", ":DECode? M 1", ":DECode?  M", ":DECode?M", ":DECode? Mx", ":MEMory? M",
                     ":CH1:SCALe? M", ":MODe? M", ":DECode? KEY 9"):
            self.assertEqual(typed.parse(text).refusal, "not on the list", text)
            self.assertIsNone(typed.parse(text).command, text)
        self.assertEqual(typed.parse(":AUToseton? M").refusal, ":AUToseton has no query")

    def test_a_question_with_a_text_is_a_question_in_the_log(self):
        self.assertTrue(commandlog.is_query(ASK))
        self.assertTrue(commandlog.is_query(":CH1:SCALe?"))
        for text in (":DMM:HOLD ON", ":DECode KEY 5", "*RST", ":CH1:SCALe 0.2V"):
            self.assertFalse(commandlog.is_query(text), text)
        self.assertIn(ASK, commandlog.POLLING)
        log = commandlog.CommandLog()
        log.append(1.0, commandlog.SENT, ASK)
        log.append(1.2, commandlog.REPLY, "# dmm fn=DCV range=2V | # end")
        log.append(2.0, commandlog.SENT, ":DMM:HOLD ON")
        log.append(2.1, commandlog.SENT, ":DMM:HOLD?")
        log.append(2.3, commandlog.REPLY, "ON")
        first, second = log.exchanges()
        self.assertEqual((first.sent, first.reply, first.took, first.state, first.polling),
                         (ASK, "# dmm fn=DCV range=2V | # end", "200 ms", "plain", True))
        self.assertEqual((second.sent, second.reply, second.state), (":DMM:HOLD ON", "read back ON", "ok"))

    def test_the_mode_number_of_the_line(self):
        self.assertEqual(instmode.FROM_NUMBER, {0: "OSC", 1: "AG", 2: "DMM"})

    def test_the_scopes_numbers_as_a_line(self):
        f = mr.BY_KEY["dcv"]
        text = meterview.scope_text(mr.ScopeNumbers("new", 1234, 12.301, 12.34412, 12.388, "", "off", 0), f, "20V")
        self.assertEqual(text, "on the scope: n 1 234 · min 12.301 V · avg 12.3441 V · max 12.388 V")
        self.assertEqual(meterview.scope_text(mr.ScopeNumbers("new", 0, None, None, None, "", "off", 0), f, "20V"), "on the scope: n 0")
        self.assertEqual(meterview.scope_text(mr.ScopeNumbers("stock", 0, None, None, None, "", "", None), f, "20V"),
                         "on the scope: its stock meter screen keeps no numbers")
        self.assertEqual(meterview.scope_text(mr.ScopeNumbers("new", 2, 0.4, 0.41, 0.42, "12.345 mAh", "err", 3),
                                              mr.BY_KEY["dca"], "10A"),
                         "on the scope: n 2 · min 0.400 A · avg 0.4100 A · max 0.420 A · charge 12.345 mAh · its log: file error")
        self.assertEqual(meterview.scope_text(None, f, "20V"), "")
        self.assertEqual(meterview.scope_text(mr.ScopeNumbers("", None, None, None, None, "", "", None), f, "20V"), "")

    def test_reading_texts_of_the_combined_reply(self):
        f = mr.BY_KEY["dcv"]
        self.assertEqual(meterview.reading_texts(mr.Reading(mr.VALUE, 0.01234, "12.34", "mV"), f, "200mV"), ("12.34", "mV", "value"))
        self.assertEqual(meterview.reading_texts(mr.Reading(mr.OVERLOAD, text="OL"), f, "2V"), ("OL", "", "overload"))
        self.assertEqual(meterview.reading_texts(mr.Reading(mr.NO_NUMBER), f, "2V"), ("–", "V", "none"))
        self.assertEqual(meterview.reading_texts(mr.Reading(mr.NO_NUMBER, text="----", unit="V"), f, "2V"), ("----", "V", "text"))
        self.assertEqual(meterview.reading_texts(mr.Reading(mr.VALUE, 1.2345), f, "2V"), ("1.2345", "V", "value"))      # as before
        self.assertEqual(meterview.reading_texts(mr.Reading(mr.ZERO_OR_OL), f, "2V"), ("0 or OL", "", "doubt"))


class RealCheckMeterRead(unittest.TestCase):
    """tools/realcheck.py --meter-read on a build with the combined reply: it uses it, and only asks."""

    def setUp(self):
        ah.qapp()
        self.folder = tempfile.mkdtemp(prefix="scopeapp_realcheck_dmm_")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.sim = simbench.BenchSim(realistic=False, build=NEW)
        self.options = dict(ah.FAST, log_path=os.path.join(self.folder, "link.log"))

    def run_check(self, *argv):
        out = io.StringIO()
        code = realcheck.main([os.path.join(self.folder, "out"), "--meter-read", *argv], sim=self.sim, out=out, **self.options)
        return code, out.getvalue()

    def test_it_reads_with_the_combined_question_and_says_how_fast(self):
        self.sim.s["mode"] = "DMM"
        code, text = self.run_check("--seconds", "2.5")
        self.assertEqual(code, 0, text)
        self.assertIn("multimeter: read with :DECode? M, the combined reply of this build", text)
        self.assertIn("multimeter: DC voltage, range 20 V, auto, REL off, HOLD off", text)
        self.assertRegex(text, r"\d+ replies in 2\.\d s = \d+\.\d per second; \d+ of them a new reading = \d+\.\d readings per "
                               r"second \(the meter chip sent \d+ meanwhile\); \d+ counted: min 12\.\d\d\d V, avg 12\.\d{4} V, "
                               r"max 12\.\d\d\d V")
        self.assertRegex(text, r"last line: # dmm fn=DCV range=20V auto=1 hold=0 rel=0 val=12\.\d\d\d unit=V ol=0 seq=\d+ "
                               r"scr=new n=\d+ min=12\.\d{6} avg=12\.\d{6} max=12\.\d{6} su=V q=- log=off rows=0\n")
        self.assertTrue(text.rstrip().endswith("PASS  (exit code 0)"))
        commands = [p.decode("ascii") for p in self.sim.received]
        self.assertLessEqual(set(commands), {"*IDN?", ":MODel?", ":DECode?", ":MODe?", ASK})       # questions only
        self.assertGreater(commands.count(ASK), 3)
        self.assertEqual((self.sim.s["mode"], self.sim.crashes), ("DMM", []))
        with open(os.path.join(self.folder, "out", "meter_replies.txt"), encoding="utf-8") as f:
            lines = [line.rstrip("\n").split("\t") for line in f]
        self.assertTrue(all(len(line) == 3 and line[1] == ASK and line[2].startswith("'# dmm fn=DCV") for line in lines), lines[:2])
        self.assertEqual(len(lines), commands.count(ASK))
        with open(os.path.join(self.folder, "out", "report.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), text)

    def test_open_leads_are_an_overload_there(self):
        self.sim.s["mode"] = "DMM"
        self.sim.meter._function(5)
        self.sim.dmm_input = lambda func, t: math.inf
        code, text = self.run_check("--seconds", "2.5")
        self.assertEqual(code, 0, text)
        self.assertIn("multimeter: Resistance, range 100 MΩ, auto, REL off, HOLD off", text)
        self.assertRegex(text, r"left out: \d+ x OL\n")
        self.assertNotIn("0/OL", text)
        self.assertNotIn("counted:", text)
        self.assertRegex(text, r"last line: # dmm fn=OHM range=100Mohm auto=1 hold=0 rel=0 val=OL unit=- ol=1 seq=\d+ scr=new n=0 "
                               r"min=- avg=- max=- su=- q=- log=off rows=0\n")

    def test_in_another_mode_nothing_of_the_multimeter_is_asked(self):
        code, text = self.run_check("--seconds", "0.3")
        self.assertEqual(code, 3, text)
        self.assertEqual([p.decode("ascii") for p in self.sim.received], ["*IDN?", ":MODel?", ":DECode?", ":MODe?"])

    def test_an_older_build_is_read_as_before_and_the_report_says_why(self):
        self.sim = simbench.BenchSim(realistic=False, build=OLD)
        self.sim.s["mode"] = "DMM"
        code, text = self.run_check("--seconds", "2.5")
        self.assertEqual(code, 0, text)
        self.assertIn(f"multimeter: read with :DMM:MEAS? and the stock state questions; build {OLD} is from before the combined "
                      f"reply (28899978)", text)
        self.assertRegex(text, r"\d+ readings in 2\.\d s = \d+\.\d per second; \d+ counted")
        self.assertNotIn("last line", text)
        self.assertNotIn(ASK.encode(), self.sim.received)

    def test_a_build_that_should_have_it_and_does_not_is_a_problem(self):
        self.sim.s["mode"] = "DMM"
        self.sim.on_restart = None
        build = self.sim.build

        class Promise(simbench.BenchSim):
            """Reports the new build number and answers `:DECode? M` like an old firmware."""
            def _decode_query(inner):
                inner._query_text = ""
                return super()._decode_query()
        self.sim = Promise(realistic=False, build=build)
        self.sim.s["mode"] = "DMM"
        with contextlib.redirect_stderr(io.StringIO()):
            code, text = self.run_check("--seconds", "1.5")
        self.assertEqual(code, 2, text)
        self.assertIn("the scope did not answer :DECode? M with its multimeter line", text)
        self.assertIn(f"PROBLEM build {NEW} should have the combined reply", text)


if __name__ == "__main__":
    unittest.main()
