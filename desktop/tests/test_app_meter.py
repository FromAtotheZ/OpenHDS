"""The Multimeter panel's controller on the simulated scope: the mode rule (nothing of the meter is
asked outside multimeter mode, and the mode changes only on the user's click), what a reading
counts for, the read-back rule of every control, the charge counter and the log."""
import math
import os
import shutil
import tempfile

import app_helpers as ah

from scopeapp import instmode, meterlog, meterread as mr, simbench
from scopeapp.instmode import ModeWatch
from scopeapp.meter import Meter

OHM = mr.OHM


def sent(sim):
    return [p.decode("ascii") for p in sim.received]


def sets(sim):
    return [p for p in sent(sim) if not p.endswith("?")]


class MeterCase(ah.AppCase):
    def make(self, mode="DMM", active=True, **kw):
        sim = simbench.BenchSim(realistic=False)
        sim.dmm_input = lambda func, t: self.input.get(func, 0.0)
        self.input = {2: 1.2345, 1: 230.0, 7: 1.5, 6: 0.2, 5: 9980.0, 8: math.inf, 3: 0.612, 4: 4.7e-8}
        sim.s["mode"] = mode
        client, sim = self.make_client(sim)
        self.asked, self.answer, self.held, self.blocked = [], True, [], ""
        confirm = lambda title, text: (self.asked.append((title, text)), self.answer)[1]     # noqa: E731
        self.watch = ModeWatch(client, confirm, blocked=lambda: self.blocked, period=0.03)
        folder = tempfile.mkdtemp(prefix="scopeapp_meter_")
        self.addCleanup(shutil.rmtree, folder, True)
        self.folder = folder
        meter = Meter(client, self.watch, confirm, blocked=lambda: self.blocked, hold=lambda: self.held.append("hold"),
                      release=lambda: self.held.append("release"), period=0.0, settle=0.0, log_dir=folder, **kw)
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
        """Wait for `more` further readings to be counted."""
        target = meter.stats.count + meter.stats.skipped + more
        ah.pump(lambda: meter.stats.count + meter.stats.skipped >= target, "readings to be counted")

    def settled(self, meter, client):
        ah.pump(lambda: not meter.pending and client.outstanding <= 2, "the read-back")


class ModeRule(MeterCase):
    def test_outside_multimeter_mode_nothing_of_the_meter_is_asked_and_nothing_is_set(self):
        meter, client, sim = self.make(mode="OSC")
        ah.pump(lambda: self.watch.mode == "OSC", "the mode")
        ah.pump_for(0.3)
        self.assertEqual(meter.why_idle(), "The scope is in oscilloscope mode.")
        self.assertFalse(meter.polling)
        self.assertEqual([c for c in sent(sim) if c.startswith(":DMM")], [])
        self.assertGreater(sent(sim).count(":MODe?"), 2)                # it keeps asking which mode it is
        self.assertEqual(sets(sim), [])
        self.assertEqual((client.sets, self.watch.switches, self.asked, self.held), ([], [], [], []))
        self.assertIsNone(meter.shown)

    def test_no_control_sends_anything_there_either(self):
        meter, client, sim = self.make(mode="AG")
        ah.pump(lambda: self.watch.mode == "AG", "the mode")
        for action in (lambda: meter.set_function("res"), lambda: meter.set_function("dca"), meter.step_range, meter.auto_range,
                       lambda: meter.set_input("mV"), lambda: meter.set_hold(True), lambda: meter.set_rel(True),
                       lambda: meter.start_log()):
            self.assertFalse(action())
        ah.pump_for(0.1)
        self.assertEqual(sets(sim), [])
        self.assertEqual(self.asked, [])                                # not even the question about the leads
        self.assertIn("The scope is in generator mode.", meter.notes["function"].text)
        self.assertIn("The log was not started. The scope is in generator mode.", self.said)

    def test_the_switch_is_the_users_and_asks_first(self):
        meter, client, sim = self.make(mode="OSC")
        ah.pump(lambda: self.watch.mode == "OSC", "the mode")
        self.answer = False
        self.assertFalse(self.watch.switch("DMM"))                      # Cancel
        self.assertEqual((sets(sim), self.watch.switches), ([], []))
        title, text = self.asked[-1]
        self.assertEqual(title, "Switch to multimeter mode?")
        self.assertIn("from oscilloscope mode to multimeter mode", text)
        self.assertIn("The generator output stays as it is", text)
        self.answer = True
        self.assertTrue(self.watch.switch("DMM"))
        self.assertEqual(self.watch.pending, "DMM")
        ah.pump(lambda: self.watch.pending is None, "the read-back of the mode")
        self.assertEqual((self.watch.mode, self.watch.note_ok), ("DMM", True))
        self.assertRegex(self.watch.note, r"read back DMM in \d\.\d s")
        ah.pump(lambda: meter.stats.count >= 1, "readings")              # and now the meter is read
        self.assertEqual(sets(sim), [":MODe DMM"])
        self.assertEqual(self.watch.switches, ["DMM"])
        self.assertEqual(self.held, ["hold"])                           # the live view rests while the meter is read

    def test_what_is_asked_when_leaving_with_rel_on(self):
        text = instmode.question("DMM", "OSC", rel_on=True)
        self.assertIn("REL is on", text)
        self.assertIn("this command does not", text)
        self.assertNotIn("REL", instmode.question("DMM", "OSC"))
        self.assertNotIn("REL", instmode.question("OSC", "AG", rel_on=True))
        self.assertEqual(instmode.name("XYZ"), "a mode the app does not know")

    def test_no_switch_while_something_else_needs_the_scope_as_it_is(self):
        meter, client, sim = self.make(mode="OSC")
        ah.pump(lambda: self.watch.mode == "OSC", "the mode")
        self.blocked = "The capture loop is running."
        self.assertFalse(self.watch.switch("DMM"))
        self.assertEqual((self.watch.note, self.asked, sets(sim)), ("The capture loop is running.", [], []))
        self.assertEqual(meter.why_idle(), "The capture loop is running.")
        self.blocked = ""
        self.assertFalse(self.watch.switch("OSC"))
        self.assertEqual(self.watch.note, "The scope is in oscilloscope mode already.")

    def test_a_mode_key_on_the_scope_stops_the_readings_without_a_word_to_the_scope(self):
        meter, client, sim = self.make()
        sim.s["mode"] = "AG"                                            # somebody pressed Mode on the scope
        ah.pump(lambda: not meter.polling, "the readings to stop")
        self.assertEqual((self.watch.mode, meter.why_idle()), ("AG", "The scope is in generator mode."))
        self.assertEqual(self.held, ["hold", "release"])
        asked = len(sim.received)
        ah.pump_for(0.2)
        self.assertEqual([c for c in sent(sim)[asked:] if c != ":MODe?"], [])
        self.assertEqual(sets(sim), [])
        sim.s["mode"] = "DMM"                                           # and back: the readings go on by themselves
        ah.pump(lambda: meter.polling, "the readings to come back")
        self.assertEqual(sets(sim), [])

    def test_watching_only_asks(self):
        meter, client, sim = self.make()
        ah.pump_for(0.3)
        self.assertEqual(sets(sim), [])
        self.assertEqual(client.sets, [])
        allowed = {":MODe?", ":DMM:MEAS?", ":DMM:CONFigure:VOLTage?", ":DMM:REL?", ":DMM:RANGe?", ":DMM:HOLD?", "*IDN?", ":MODel?",
                   ":DECode?"}
        self.assertLessEqual(set(sent(sim)), allowed)
        self.assertEqual(sim.crashes, [])

    def test_no_scope(self):
        meter, client, sim = self.make()
        sim.disappear()
        ah.pump(lambda: client.state == "lost", "the link to go")
        self.assertFalse(meter.polling)
        self.assertEqual(meter.why_idle(), "No scope connected.")
        self.assertIsNone(self.watch.mode)
        self.assertFalse(meter.set_hold(True))


class Readings(MeterCase):
    def test_what_is_on_show(self):
        meter, client, sim = self.make()
        ah.pump(lambda: meter.label_known and meter.rel_known and meter.hold is not None, "the state")
        self.assertIs(meter.function, mr.BY_KEY["dcv"])
        self.assertEqual((meter.label, meter.rel, meter.hold, meter.ranging), ("2V", None, False, None))
        self.assertEqual((meter.shown.reading.kind, meter.shown.reading.value), (mr.VALUE, 1.2345))
        self.assertEqual(mr.text(meter.shown.reading.value, meter.function, meter.label), "1.2345 V")
        self.assertGreater(meter.rate, 1.0)
        self.assertFalse(meter.stale())

    def test_min_avg_max_over_what_was_measured(self):
        meter, client, sim = self.make()
        for volts in (1.5, 1.1, 1.3):
            self.input[2] = volts
            self.counted(meter, 4)
        s = meter.stats
        self.assertEqual((s.minimum, s.maximum), (1.1, 1.5))
        self.assertTrue(1.1 < s.mean < 1.5)
        self.assertGreaterEqual(s.count, 12)
        self.assertEqual(meter.trend.limits(), (1.1, 1.5))
        self.assertIsNotNone(meter.since)

    def test_a_zero_that_may_be_an_overload_is_shown_as_such_and_enters_no_number(self):
        meter, client, sim = self.make()
        before = meter.stats.count
        self.input[2] = 0.0
        ah.pump(lambda: meter.stats.left_out.get("0/OL", 0) >= 5, "zeros")
        self.assertEqual(meter.shown.reading.kind, mr.ZERO_OR_OL)
        self.assertFalse(meter.shown.reading.is_value)
        self.assertEqual(meter.stats.minimum, 1.2345)                   # the zeros are not in MIN
        self.input[2] = 1.3
        ah.pump(lambda: meter.stats.maximum == 1.3, "readings after the zeros")
        self.assertEqual((meter.stats.minimum, meter.stats.maximum), (1.2345, 1.3))
        self.assertGreater(meter.stats.count, before)
        self.assertGreaterEqual(int(meter.trend.columns()[5].sum()), 5)  # marked on the trend where they were

    def test_unless_the_user_says_a_zero_is_a_zero(self):
        meter, client, sim = self.make()
        meter.set_zero_counts(True)
        self.input[2] = 0.0
        ah.pump(lambda: meter.stats.minimum == 0.0, "the zeros to count")
        self.assertEqual(meter.stats.left_out, {})
        self.assertEqual(meter.shown.reading.kind, mr.ZERO_OR_OL)        # what the scope sent stays what it is

    def test_an_open_circuit_in_resistance(self):
        meter, client, sim = self.make()
        self.input[5] = math.inf
        sim.meter._function(5)                                          # the function key on the scope
        ah.pump(lambda: meter.function is mr.BY_KEY["res"] and meter.stats.skipped >= 3, "the overload readings")
        self.assertEqual((meter.label, meter.stats.count, meter.stats.minimum), ("100M" + OHM, 0, None))
        self.assertEqual(meter.shown.reading.kind, mr.ZERO_OR_OL)
        self.assertEqual(list(meter.stats.left_out), ["0/OL"])

    def test_a_function_key_on_the_scope_starts_the_numbers_again_and_mixes_nothing(self):
        meter, client, sim = self.make()
        self.counted(meter, 5)
        sim.meter._function(5)                                          # to resistance, on the scope
        ah.pump(lambda: meter.function is mr.BY_KEY["res"] and meter.stats.count >= 3, "resistance readings")
        self.assertEqual(meter.since_why, "the function changed")
        self.assertEqual((meter.stats.minimum, meter.stats.maximum), (9980.0, 9980.0))      # not one volt reading in it
        self.assertEqual(meter.trend.limits(), (9980.0, 9980.0))
        self.assertEqual(meter.label, "20k" + OHM)
        self.assertEqual(sets(sim), [])

    def test_error_from_another_groups_query_says_nothing_against_the_function(self):
        """`error` means "not one of mine". Only the query of the function's own group can say that
        the function has gone (a question asked just before a change of function is answered after it)."""
        meter, client, sim = self.make()
        self.counted(meter, 2)
        since = meter.since
        self.assertTrue(meter._take_state("function", mr.CONF, "error"))
        self.assertTrue(meter._take_state("function", mr.CURR, "error"))
        self.assertIs(meter.function, mr.BY_KEY["dcv"])
        self.assertEqual((meter.since, meter.since_why), (since, ""))
        self.assertFalse(meter._take_state("function", mr.VOLT, "DC"))          # its own group: confirmed
        self.assertTrue(meter._take_state("function", mr.VOLT, "error"))        # its own group says no: it has changed
        self.assertIsNone(meter.function)
        self.assertEqual(meter.since_why, "the function changed")

    def test_a_new_range_leaves_the_numbers_as_they_are(self):
        meter, client, sim = self.make()
        self.counted(meter, 3)
        count, since = meter.stats.count, meter.since
        self.input[2] = 12.345                                          # the meter ranges up by itself
        ah.pump(lambda: meter.label == "20V" and meter.stats.maximum == 12.345, "the new range")
        self.assertEqual((meter.stats.minimum, meter.since), (1.2345, since))
        self.assertGreater(meter.stats.count, count)

    def test_the_numbers_go_on_after_the_panel_was_away(self):
        meter, client, sim = self.make()
        self.counted(meter, 3)
        meter.set_active(False)
        self.assertFalse(meter.polling)
        count, since = meter.stats.count, meter.since
        ah.answered(client, ":DMM")
        self.assertEqual(meter.stats.count, count)                      # a reply that came after the stop is not counted
        asked = len(sim.received)
        ah.pump_for(0.15)
        self.assertEqual([c for c in sent(sim)[asked:] if c.startswith(":DMM")], [])
        self.input[2] = 1.4
        meter.set_active(True)
        ah.pump(lambda: meter.stats.maximum == 1.4, "readings after the pause")
        self.assertEqual((meter.since, meter.stats.minimum), (since, 1.2345))
        self.assertGreater(meter.stats.count, count)

    def test_but_start_again_when_the_function_is_another_on_the_way_back(self):
        meter, client, sim = self.make()
        self.counted(meter, 3)
        meter.set_active(False)
        sim.meter._function(7)
        meter.set_active(True)
        ah.pump(lambda: meter.function is mr.BY_KEY["dca"] and meter.stats.count >= 2, "current readings")
        self.assertEqual((meter.stats.minimum, meter.stats.maximum), (1.5, 1.5))

    def test_reset_is_the_users(self):
        meter, client, sim = self.make()
        self.counted(meter, 3)
        meter.reset_numbers()
        self.assertEqual((meter.stats.count, meter.trend.used, meter.since_why), (0, 0, "reset by you"))
        self.counted(meter, 2)
        self.assertEqual(sets(sim), [])

    def test_a_reply_that_is_no_reading_is_a_problem_not_a_number(self):
        meter, client, sim = self.make()
        sim._root.find("DMM").find("MEAS").query = lambda: "error"      # a scope that answers something else
        ah.pump(lambda: meter.problem, "the problem")
        self.assertIn("not a reading", meter.problem)
        ah.pump_for(0.1)                                                # what was read before is still counted
        count = meter.stats.count
        ah.pump_for(0.1)
        self.assertEqual(meter.stats.count, count)


class Controls(MeterCase):
    def test_function_with_its_read_back(self):
        meter, client, sim = self.make()
        self.assertTrue(meter.set_function("res"))
        self.assertIs(meter.pending["function"], mr.BY_KEY["res"])      # shown as waiting
        self.assertIs(meter.function, mr.BY_KEY["dcv"])                 # and the scope's word still stands
        self.settled(meter, client)
        self.assertIs(meter.function, mr.BY_KEY["res"])
        self.assertRegex(meter.notes["function"].text, r"read back Resistance in \d\.\d s")
        self.assertTrue(meter.notes["function"].ok)
        self.assertEqual(sets(sim), [":DMM:CONFigure RESistance"])
        self.assertIn(":DMM:CONFigure?", sent(sim)[sent(sim).index(":DMM:CONFigure RESistance") + 1:][:1])
        self.assertEqual(self.asked, [])
        for key, command in (("cont", ":DMM:CONFigure CONTinuity"), ("diode", ":DMM:CONFigure DIODe"),
                             ("cap", ":DMM:CONFigure CAPacitance"), ("acv", ":DMM:CONFigure:VOLTage AC"),
                             ("dcv", ":DMM:CONFigure:VOLTage DC")):
            meter.set_function(key)
            self.settled(meter, client)
            self.assertIs(meter.function, mr.BY_KEY[key])
            self.assertEqual(sets(sim)[-1], command)
        self.assertEqual(sim.crashes, [])

    def test_a_current_function_asks_about_the_leads_first(self):
        meter, client, sim = self.make()
        self.answer = False
        self.assertFalse(meter.set_function("dca"))
        self.assertEqual(sets(sim), [])
        title, text = self.asked[-1]
        self.assertEqual(title, "Measure current?")
        self.assertIn("short circuit", text)
        self.answer = True
        self.assertTrue(meter.set_function("dca"))
        self.settled(meter, client)
        self.assertIs(meter.function, mr.BY_KEY["dca"])
        self.assertEqual(sets(sim), [":DMM:CONFigure:CURRent DC"])
        asked = len(self.asked)
        meter.set_function("aca")                                       # within current: only DC to AC, no question
        self.settled(meter, client)
        self.assertEqual((len(self.asked), meter.function.key), (asked, "aca"))

    def test_range_step_and_auto(self):
        meter, client, sim = self.make()
        ah.pump(lambda: meter.label_known, "the range")
        self.assertIsNone(meter.ranging)                                # the scope does not say auto or manual
        self.assertTrue(meter.step_range())
        self.assertEqual(meter.pending["range"], "next")
        self.settled(meter, client)
        self.assertEqual((meter.label, meter.ranging), ("2V", "manual"))
        self.assertRegex(meter.notes["range"].text, r"read back 2 V in")
        meter.step_range()
        self.settled(meter, client)
        self.assertEqual(meter.label, "20V")
        self.assertTrue(meter.auto_range())
        self.settled(meter, client)
        self.assertEqual((meter.label, meter.ranging), ("2V", "auto"))
        self.assertEqual(sets(sim), [":DMM:RANGe ON", ":DMM:RANGe ON", ":DMM:AUTo ON"])
        sim.meter._function(4)                                          # a function key on the scope: who knows now
        ah.pump(lambda: meter.function is mr.BY_KEY["cap"], "capacitance")
        self.assertIsNone(meter.ranging)
        ah.pump(lambda: meter.label_known, "its range")
        self.assertFalse(meter.step_range())                            # nothing to step through there
        self.assertEqual(meter.notes["range"].text, "This function has no range to step through by hand.")
        self.assertEqual(len(sets(sim)), 3)

    def test_the_input_is_changed_only_after_the_scope_confirmed_the_function(self):
        meter, client, sim = self.make()
        ah.pump(lambda: meter.label_known, "the range")
        self.assertTrue(meter.set_input("mV"))
        self.assertEqual(meter.pending["input"], "mV")
        self.settled(meter, client)
        self.assertEqual((meter.label, mr.input_of(meter.function, meter.label)), ("200mV", "mV"))
        self.assertEqual(meter.since_why, "the input changed")
        commands = sent(sim)
        at = commands.index(":DMM:RANGe MV")
        self.assertIn(":DMM:CONFigure:VOLTage?", commands[at - 3:at])   # asked just before
        self.assertEqual(sets(sim), [":DMM:RANGe MV"])
        self.assertFalse(meter.set_input("mA"))                         # not an input of a voltage function
        self.assertIn("mA is an input of the current functions only", meter.notes["input"].text)
        self.assertEqual(sets(sim), [":DMM:RANGe MV"])
        meter.set_input("V")
        self.settled(meter, client)
        self.assertEqual((meter.label, sets(sim)[-1]), ("2V", ":DMM:RANGe V"))

    def test_v_is_never_sent_into_a_current_function(self):
        """`:DMM:RANGe V` there would switch the 10 A input to mA."""
        meter, client, sim = self.make()
        ah.pump(lambda: meter.label_known, "the range")
        sim.meter._function(7)                                          # to DC current on the scope, just before the click
        self.assertTrue(meter.set_input("mV"))                          # the panel still believes in volts
        ah.pump(lambda: "input" not in meter.pending and "input" in meter.notes, "the refusal")
        self.assertEqual(meter.notes["input"].text, "not sent: the scope is not in a voltage function any more")
        self.assertEqual(sets(sim), [])
        self.assertEqual(sim.s["dmm"]["asel"], 2)                       # still the 10 A input

    def test_the_milliamp_input_asks_first(self):
        meter, client, sim = self.make()
        meter.set_function("dca")
        self.settled(meter, client)
        ah.pump(lambda: meter.label_known, "the range")
        self.answer = False
        self.assertFalse(meter.set_input("mA"))
        self.assertEqual(self.asked[-1][0], "Change to the mA input?")
        self.answer = True
        meter.set_input("mA")
        self.settled(meter, client)
        self.assertEqual((meter.label, sets(sim)[-1]), ("200mA", ":DMM:RANGe MA"))

    def test_hold_freezes_the_reading_and_the_numbers(self):
        meter, client, sim = self.make()
        self.counted(meter, 3)
        self.assertTrue(meter.set_hold(True))
        self.assertIs(meter.pending["hold"], True)
        self.settled(meter, client)
        self.assertIs(meter.hold, True)
        self.assertRegex(meter.notes["hold"].text, r"read back ON in")
        frozen, count = meter.shown, meter.stats.count
        self.input[2] = 1.9                                             # the scope's :DMM:MEAS? goes on; the panel does not
        ah.pump_for(0.25)
        self.assertIs(meter.shown, frozen)
        self.assertEqual((meter.stats.count, meter.stats.maximum), (count, 1.2345))
        meter.set_hold(False)
        self.settled(meter, client)
        ah.pump(lambda: meter.stats.maximum == 1.9, "readings after the hold")
        self.assertEqual(sets(sim), [":DMM:HOLD ON", ":DMM:HOLD OFF"])

    def test_hold_from_the_scopes_own_key_is_seen_too(self):
        meter, client, sim = self.make()
        self.counted(meter, 3)
        sim.meter.key_hold()
        ah.pump(lambda: meter.hold is True, "the hold to be seen")
        count = meter.stats.count
        ah.pump_for(0.15)
        self.assertEqual(meter.stats.count, count)
        self.assertEqual(sets(sim), [])

    def test_rel_with_its_reference(self):
        meter, client, sim = self.make()
        self.counted(meter, 2)
        self.assertTrue(meter.set_rel(True))
        self.settled(meter, client)
        self.assertEqual((meter.rel.text, meter.rel.value), ("1.2345 V", 1.2345))
        self.assertRegex(meter.notes["rel"].text, r"read back reference 1\.2345 V in")
        self.assertEqual(meter.since_why, "REL was switched on")
        self.input[2] = 1.5
        ah.pump(lambda: meter.stats.count >= 2 and meter.stats.maximum is not None and meter.stats.maximum > 0.25, "relative readings")
        self.assertAlmostEqual(meter.stats.maximum, 0.2655, places=6)   # 1.5 V against the reference of 1.2345 V
        self.assertAlmostEqual(meter.stats.minimum, 0.2655, places=6)   # (at the reference itself the scope sent 0: 0 or OL)
        meter.set_rel(False)
        self.settled(meter, client)
        self.assertEqual((meter.rel, meter.since_why), (None, "REL was switched off"))
        self.assertEqual(sets(sim), [":DMM:REL ON", ":DMM:REL OFF"])

    def test_every_control_is_a_table_command(self):
        from scopelink.table import build_set
        for path, value in ((mr.RANGE, "ON"), (mr.AUTO, "ON"), (mr.RANGE, "MV"), (mr.RANGE, "V"), (mr.RANGE, "MA"), (mr.RANGE, "A"),
                            (mr.HOLD, "ON"), (mr.HOLD, "OFF"), (mr.REL, "ON"), (mr.REL, "OFF")):
            self.assertFalse(build_set(path, value).caution, (path, value))
            self.assertEqual(build_set(path, value).requires, (("mode", "DMM"),))


class ChargeAndLog(MeterCase):
    def clocked(self, **kw):
        """A meter on a clock the test moves: one tenth of a second per reading taken."""
        self.now = 1_800_000_000.0

        def clock():
            return self.now
        meter, client, sim = self.make(clock=clock, **kw)
        meter.reading.connect(lambda: setattr(self, "now", self.now + 0.1))
        self.counted(meter, 3)                                          # (the clock is moving now)
        return meter, client, sim

    def test_ampere_hours_in_dc_current_only(self):
        meter, client, sim = self.clocked()
        self.counted(meter, 5)
        self.assertEqual(meter.charge.coulombs, 0.0)                    # volts: nothing to count
        meter.set_function("dca")
        self.settled(meter, client)
        ah.pump(lambda: meter.stats.count >= 21, "current readings")
        seconds = meter.charge.measured
        self.assertGreater(seconds, 1.5)
        self.assertAlmostEqual(meter.charge.coulombs, 1.5 * seconds, places=6)
        self.assertEqual(meter.charge.paused, "")
        self.input[7] = -0.5                                            # signed: it runs back
        before = meter.charge.coulombs
        ah.pump(lambda: meter.charge.coulombs < before - 0.5, "the charge to fall")

    def test_the_counter_stands_still_on_what_may_be_an_overload(self):
        meter, client, sim = self.clocked()
        meter.set_function("dca")
        self.settled(meter, client)
        ah.pump(lambda: meter.charge.measured > 0.5, "some charge")
        self.input[7] = 12.0                                            # more than 11 A: OL on the scope, 0 in the reply
        ah.pump(lambda: meter.charge.paused != "", "the pause")
        self.assertEqual(meter.charge.paused, "a reading of 0, which may be an overload")
        still = meter.charge.coulombs
        ah.pump_for(0.15)
        self.assertEqual(meter.charge.coulombs, still)
        self.input[7] = 2.0
        ah.pump(lambda: meter.charge.coulombs > still + 0.5, "the counter to go on")
        self.assertGreaterEqual(meter.charge.pauses, 1)

    def test_log_rows_as_they_are_counted(self):
        meter, client, sim = self.clocked()
        path = os.path.join(self.folder, "run.csv")
        self.assertTrue(meter.start_log(path, "1s"))
        self.assertTrue(meter.log.running)
        ah.pump(lambda: meter.log.rows >= 3, "three rows")
        self.input[2] = 0.0
        ah.pump(lambda: meter.stats.left_out.get("0/OL", 0) >= 12, "zeros")
        self.input[2] = 1.3
        ah.pump(lambda: meter.log.rows >= 7, "more rows")
        meter.stop_log()
        self.assertFalse(meter.log.running)
        got = meterlog.load(path)
        self.assertEqual((got.interval, got.zero, got.dropped), ("1 s", "left out", 0))
        self.assertIsNotNone(got.stopped)
        self.assertEqual({r.function for r in got.rows}, {"DCV"})
        self.assertEqual({r.label for r in got.rows}, {"2V"})
        full = [r for r in got.rows if "part" not in r.flags and not r.marks]
        self.assertTrue(all(8 <= r.n <= 11 for r in full[:2]), [r.n for r in full])    # ten readings a second on this clock
        self.assertEqual((full[0].lo, full[0].hi, full[0].unit), (1.2345, 1.2345, "V"))
        self.assertGreaterEqual(sum(r.marks for r in got.rows), 12)
        self.assertTrue(any("0/OL" in r.flags for r in got.rows))
        self.assertEqual({r.status for r in got.rows}, {"ok", "overload"})
        self.assertEqual((got.summary.function, got.summary.unit), ("DCV", "V"))
        self.assertEqual(got.summary.count, sum(r.n for r in got.rows))
        self.assertEqual(sets(sim), [])                                 # logging only asks

    def test_a_log_on_change_that_ends_by_itself(self):
        meter, client, sim = self.clocked()
        path = os.path.join(self.folder, "change.csv")
        self.assertTrue(meter.start_log(path, "event", band=1.0, duration=3.0))
        self.assertEqual((meter.log.interval, meter.log.band, meter.log.duration), ("event", 1.0, 3.0))
        ah.pump(lambda: meter.log.readings >= 5, "readings")
        self.input[2] = 1.3
        ah.pump(lambda: not meter.log.running, "the end of the set duration")
        self.assertIn("the set duration of 3 s is over", self.said[-1])
        self.assertTrue(meter.polling)                                  # the panel is on show: the readings go on
        got = meterlog.load(path)
        self.assertEqual([r.mean for r in got.rows], [1.2345, 1.3])
        self.assertEqual({r.status for r in got.rows}, {"ok"})
        self.assertEqual(got.stop_why, "the set duration of 3 s is over")
        self.assertGreaterEqual(got.summary.count, 25)
        self.assertEqual(sets(sim), [])

    def test_the_log_takes_the_panels_choices(self):
        meter, client, sim = self.clocked()
        meter.log_interval, meter.log_band, meter.log_duration = "event", 5.0, "10min"
        self.assertTrue(meter.start_log(os.path.join(self.folder, "choices.csv")))
        self.assertEqual((meter.log.interval, meter.log.band, meter.log.duration), ("event", 5.0, 600.0))
        self.assertAlmostEqual(meter.log.left(meter.clock()), 600.0, delta=0.5)
        meter.stop_log()
        self.assertEqual(meter.log.ended, "")

    def test_while_the_scopes_hold_is_on_the_log_says_held(self):
        meter, client, sim = self.clocked()
        path = os.path.join(self.folder, "held.csv")
        meter.start_log(path, "1s")
        ah.pump(lambda: meter.log.rows >= 2, "rows")
        meter.set_hold(True)
        self.settled(meter, client)
        rows = meter.log.rows
        self.now += 5.0                                                 # five seconds of HOLD (this clock moves with the
        ah.pump(lambda: meter.log.rows > rows and meter.log.recent[-1].status == "held", "a held row")    # readings)
        meter.set_hold(False)
        self.settled(meter, client)
        meter.stop_log()
        self.assertIn("held", [r.status for r in meterlog.load(path).rows])

    def test_the_log_keeps_the_readings_going_when_the_panel_is_left(self):
        meter, client, sim = self.clocked()
        meter.start_log(os.path.join(self.folder, "away.csv"), "every")
        meter.set_active(False)                                         # the user looks at another page
        self.assertTrue(meter.polling)
        rows = meter.log.rows
        ah.pump(lambda: meter.log.rows >= rows + 5, "rows while away")
        meter.stop_log()
        self.assertFalse(meter.polling)                                 # nobody wants readings any more
        self.assertEqual(self.held[-1], "release")

    def test_the_charge_counter_goes_into_the_log_and_comes_back(self):
        meter, client, sim = self.clocked()
        meter.set_function("dca")
        self.settled(meter, client)
        path = os.path.join(self.folder, "charge.csv")
        meter.start_log(path, "1s")
        ah.pump(lambda: meter.log.rows >= 4, "rows")
        meter.stop_log()
        self.assertTrue(meter.open_log(path))
        replay = meter.replay
        self.assertIs(replay.function, mr.BY_KEY["dca"])
        self.assertGreater(replay.charge, 0.0)
        self.assertAlmostEqual(replay.charge, meter.replay.rows[-1].charge)
        self.assertEqual((replay.stats.minimum, replay.stats.maximum), (1.5, 1.5))
        meter.close_log()
        self.assertIsNone(meter.replay)
        self.assertFalse(meter.open_log(os.path.join(self.folder, "missing.csv")))
        self.assertIn("could not be opened as a multimeter log", self.said[-1])

    def test_a_log_is_not_started_twice_and_ends_with_the_app(self):
        meter, client, sim = self.clocked()
        self.assertTrue(meter.start_log(interval="10s"))
        self.assertFalse(meter.start_log())
        path = meter.log.path
        self.assertTrue(os.path.basename(path).startswith("meter 2027-"))
        self.assertEqual(os.path.dirname(path), self.folder)
        meter.shutdown()
        self.assertFalse(meter.log.running)
        self.assertIsNotNone(meterlog.load(path).stopped)


if __name__ == "__main__":
    import unittest
    unittest.main()
