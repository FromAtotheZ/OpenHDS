"""The Multimeter and the Generator page in the window, on the simulated scope: the navigation, the
mode strip at the top of each (which mode, what that means, the switch as the user's own click),
what a click sends, and that looking around sends nothing."""
import math
import os

import app_helpers as ah

from scopeapp import meterlog, simbench
from scopelink import simgen
from test_app_gui import BenchCase, sets


def sent(sim):
    return [p.decode("ascii") for p in sim.received]


class PanelCase(BenchCase):
    def make(self, mode="OSC", yes=True, **kw):
        sim = simbench.BenchSim(realistic=False, **kw)
        sim.s["mode"] = mode
        sim.dmm_input = lambda func, t: self.input.get(func, 0.0)
        self.input = {2: 12.345, 7: 1.5, 5: 119.6, 8: math.inf}
        bench, sim = self.make_bench(sim)
        bench.instrument._timer.setInterval(30)                 # the tests need not wait as a person would
        bench.meter.period = bench.meter.settle = 0.0
        bench.generator._timer.setInterval(40)
        bench.meter.log_dir = os.path.join(bench.sessions_dir, "meterlogs")
        if yes:
            bench.confirm = lambda title, text: (bench.asked.append(title), True)[1]
        return bench, sim

    def to_meter(self, bench):
        bench.window.nav.instruments["meter"].click()
        return bench.window.meter

    def to_generator(self, bench):
        bench.window.nav.instruments["generator"].click()
        ah.pump(lambda: bench.generator.read_at is not None and not bench.generator.reading, "the generator to be read")
        return bench.window.generator


class Navigation(PanelCase):
    def test_two_more_pages_beside_bench_and_remote(self):
        bench, sim = self.make()
        w = bench.window
        self.assertEqual(sorted(w.nav.instruments), ["generator", "meter"])
        self.assertEqual((w.nav.instruments["meter"].text(), w.nav.instruments["generator"].text()), ("Multimeter", "Generator"))
        for name, page in (("meter", w.meter), ("generator", w.generator)):
            w.nav.instruments[name].click()
            self.assertEqual(w.page, name)
            self.assertIs(w.pages.currentWidget(), page)
            self.assertTrue(w.nav.instruments[name].isChecked())
            self.assertFalse(w.nav.buttons["bench"].isChecked())
            ah.pump_for(0.15)
        w.nav.buttons["bench"].click()
        self.assertIs(w.pages.currentWidget(), w.bench)
        self.assertFalse(w.nav.instruments["generator"].isChecked())
        ah.pump(lambda: bench.live.running, "the live view")
        self.assertEqual(sets(sim), [])                          # looking around sends nothing
        self.assertEqual(sim.s["mode"], "OSC")
        self.assertEqual(bench.asked, [])

    def test_the_mode_is_asked_for_and_never_set_by_the_app_itself(self):
        bench, sim = self.make(mode="DMM")
        ah.pump(lambda: bench.instrument.mode == "DMM", "the mode, asked once after connecting")
        ah.pump(lambda: "multimeter mode" in bench.view.hint.text.text(), "the Bench's hint")
        self.assertIn("The scope is in multimeter mode: what it sends here is no oscilloscope picture.", bench.view.hint.text.text())
        for name in ("meter", "generator"):
            bench.window.nav.instruments[name].click()
            ah.pump_for(0.2)
        bench.window.nav.buttons["bench"].click()
        ah.pump_for(0.2)
        self.assertEqual([c for c in sent(sim) if c.startswith(":MODe ")], [])
        self.assertEqual((sets(sim), sim.s["mode"], bench.instrument.switches), ([], "DMM", []))
        sim.s["mode"] = "OSC"                                    # the Mode key on the scope: the hint goes by itself
        ah.pump(lambda: bench.instrument.mode == "OSC", "the mode to be asked again", seconds=8)
        ah.pump(lambda: "multimeter mode" not in bench.view.hint.text.text(), "the hint to go")
        self.assertEqual(sets(sim), [])

    def test_the_oscilloscope_page_offers_the_switch_back_too(self):
        """(the user 2026-12-07: "in multimeter mode you can change to multimeter or scope, but in scope mode you
        can't change to scope") The Oscilloscope page's hint has the button the other pages have: it asks, then
        switches; after it the hint offers the capture loop again."""
        for mode, word in (("AG", "generator mode"), ("DMM", "multimeter mode")):
            bench, sim = self.make(mode=mode, yes=False)
            hint = bench.view.hint
            ah.pump(lambda: word in hint.text.text(), "the Bench's hint")
            self.assertEqual((hint.link.text(), hint.link.isHidden()), ("Switch to oscilloscope mode", False))
            hint.link.click()                                    # Cancel
            ah.pump_for(0.1)
            self.assertEqual((bench.asked, sets(sim), sim.s["mode"]), (["Switch to oscilloscope mode?"], [], mode))
            bench.confirm = lambda title, text: (bench.asked.append(title), True)[1]
            hint.link.click()
            ah.pump(lambda: sim.s["mode"] == "OSC", "oscilloscope mode")
            self.assertEqual([c for c in sets(sim) if c.startswith(":MODe ")], [":MODe OSC"])
            ah.pump(lambda: word not in hint.text.text(), "the hint to go")
            ah.pump(lambda: hint.link.text() == "start the capture loop", "the capture loop's link again")


class MeterPage(PanelCase):
    def test_in_oscilloscope_mode_it_says_what_that_means_and_offers_the_switch(self):
        bench, sim = self.make()
        mv = self.to_meter(bench)
        ah.pump(lambda: mv.mode.texts()[0] == "OSCILLOSCOPE", "the mode strip")
        badge, text, switch, note = mv.mode.texts()
        self.assertIn("Its multimeter answers only in multimeter mode, so nothing is read or set from this panel now", text)
        self.assertEqual(switch, "Switch to multimeter mode")
        self.assertEqual(mv.texts()[3:], ("none", "The scope is in oscilloscope mode."))
        self.assertFalse(mv.function_rows[0].isEnabled())
        self.assertFalse(mv.log_switch.isEnabled())
        ah.pump_for(0.2)
        self.assertEqual([c for c in sent(sim) if c.startswith(":DMM")], [])
        self.assertTrue(bench.live.running)                      # nothing of the scope's own view is held back
        self.assertEqual(sets(sim), [])

    def test_the_switch_asks_and_only_yes_sends_it(self):
        bench, sim = self.make(yes=False)
        mv = self.to_meter(bench)
        ah.pump(lambda: mv.mode.texts()[2] == "Switch to multimeter mode", "the switch")
        mv.mode.switch.click()                                   # the answer is Cancel
        ah.pump_for(0.1)
        self.assertEqual((bench.asked, sets(sim), sim.s["mode"]), (["Switch to multimeter mode?"], [], "OSC"))
        bench.confirm = lambda title, text: (bench.asked.append(title), True)[1]
        mv.mode.switch.click()
        ah.pump(lambda: bench.meter.stats.count >= 3, "readings in multimeter mode")
        self.assertEqual((sets(sim), sim.s["mode"]), ([":MODe DMM"], "DMM"))
        badge, text, switch, note = mv.mode.texts()
        self.assertEqual((badge, switch), ("MULTIMETER", ""))
        self.assertIn("this panel reads it", text)
        function, number, unit, kind, sub = mv.texts()
        self.assertEqual((function, number, unit, kind), ("DC VOLTAGE", "12.345", "V", "value"))
        self.assertEqual(mv.numbers()["min"][0], "12.345 V")
        ah.pump(lambda: bench.window.nav.status.texts()[1:3] == ("DMM", "DC voltage"), "the status card")
        self.assertFalse(bench.live.running)                     # the scope shows no trace now: the live view rests
        self.assertIn("multimeter", bench._live_holds)

    def test_the_way_back_to_the_oscilloscope_is_a_button_that_asks_too(self):
        bench, sim = self.make(mode="DMM", yes=False)
        mv = self.to_meter(bench)
        ah.pump(lambda: bench.meter.stats.count >= 2, "readings")
        ah.pump(lambda: not mv.mode.back.isHidden(), "the way back")
        self.assertEqual((mv.mode.back.text(), mv.mode.texts()[2]), ("Switch to oscilloscope mode", ""))
        mv.mode.back.click()                                     # Cancel
        ah.pump_for(0.1)
        self.assertEqual((bench.asked, sets(sim), sim.s["mode"]), (["Switch to oscilloscope mode?"], [], "DMM"))
        bench.confirm = lambda title, text: (bench.asked.append(title), True)[1]
        mv.mode.back.click()
        ah.pump(lambda: bench.instrument.mode == "OSC" and bench.instrument.pending is None, "oscilloscope mode")
        self.assertEqual((sets(sim), sim.s["mode"]), ([":MODe OSC"], "OSC"))
        ah.pump(lambda: not bench.meter.polling and bench.live.running, "the readings to stop and the live view to come back")
        ah.pump(lambda: mv.mode.back.isHidden() and mv.mode.texts()[2] == "Switch to multimeter mode", "the strip")
        gv = self.to_generator(bench)                            # in oscilloscope mode the generator page offers no way back
        ah.pump(lambda: gv.mode.texts()[2] == "Switch to generator mode", "the generator's strip")
        self.assertTrue(gv.mode.back.isHidden())

    def test_leaving_the_page_stops_the_readings_and_leaves_the_mode(self):
        bench, sim = self.make(mode="DMM")
        self.to_meter(bench)
        ah.pump(lambda: bench.meter.stats.count >= 3, "readings")
        bench.window.nav.buttons["bench"].click()
        self.assertFalse(bench.meter.polling)
        ah.pump(lambda: bench.live.running, "the live view to come back")
        ah.answered(bench.client, ":DMM")                       # (the live view goes on asking its own questions)
        asked = len(sim.received)
        ah.pump_for(0.2)
        self.assertEqual([c for c in sent(sim)[asked:] if c.startswith(":DMM")], [])
        self.assertEqual((sets(sim), sim.s["mode"]), ([], "DMM"))

    def test_controls_send_one_command_and_show_the_read_back(self):
        bench, sim = self.make(mode="DMM")
        mv = self.to_meter(bench)
        ah.pump(lambda: bench.meter.label_known and bench.meter.stats.count >= 1, "the meter's state")
        self.assertEqual(mv.function_rows[0].value, "dcv")
        self.assertEqual(mv.chips["range"].text(), "20 V")
        self.assertEqual(mv.chips["ranging"].text(), "AUTO?")    # the scope does not report it
        mv.function_rows[1].button("res").click()
        self.assertEqual(mv.notes["function"].shown_text(), "sent, waiting for the read-back")
        self.assertEqual(mv.function_rows[0].value, "dcv")       # still what the scope said
        ah.pump(lambda: not bench.meter.pending and bench.meter.function.key == "res", "the read-back")
        self.assertEqual((mv.function_rows[1].value, mv.function_rows[0].value), ("res", None))
        self.assertRegex(mv.notes["function"].shown_text(), r"read back Resistance in \d\.\d s")
        ah.pump(lambda: bench.meter.label_known, "the range")
        mv.next.click()
        ah.pump(lambda: not bench.meter.pending and bench.meter.ranging == "manual", "the range read-back")
        self.assertEqual((mv.chips["ranging"].text(), mv.chips["ranging"].lit), ("MANUAL", True))
        mv.toggles["hold"].click()
        ah.pump(lambda: bench.meter.hold is True and not bench.meter.pending, "HOLD")
        self.assertTrue(mv.chips["hold"].lit)
        self.assertIn("HOLD: this is the reading that was on show", mv.texts()[4])
        self.assertEqual(sets(sim), [":DMM:CONFigure RESistance", ":DMM:RANGe ON", ":DMM:HOLD ON"])
        self.assertEqual(sim.crashes, [])

    def test_an_overload_is_never_shown_as_a_number(self):
        bench, sim = self.make(mode="DMM")
        mv = self.to_meter(bench)
        self.input[5] = math.inf
        sim.meter._function(5)                                   # resistance with open leads: OL on the scope's screen
        ah.pump(lambda: bench.meter.function is not None and bench.meter.function.key == "res"
                and bench.meter.stats.skipped >= 2, "the open-circuit readings")
        function, number, unit, kind, sub = mv.texts()
        self.assertEqual((function, number, unit, kind), ("RESISTANCE", "OL or 0", "", "doubt"))
        self.assertIn("The scope sends 0 for an overload as well as for a reading of zero", sub)
        self.assertEqual(mv.numbers()["min"][0], "–")
        self.assertEqual(mv.numbers()["count"][0], "0")
        self.assertRegex(mv.numbers()["count"][1], r"^left out: \d+ × 0/OL$")
        self.input[2] = 0.0
        sim.meter._function(2)                                   # zero volts: zero is the likelier, and still not claimed
        ah.pump(lambda: bench.meter.function is not None and bench.meter.function.key == "dcv"
                and bench.meter.stats.skipped >= 2, "the zero readings")
        self.assertEqual(mv.texts()[1:4], ("0 or OL", "", "doubt"))
        mv.zero.click()                                          # the user: here a 0 is a reading of zero
        ah.pump(lambda: bench.meter.stats.count >= 2, "zeros counted")
        self.assertEqual(mv.texts()[1:4], ("0.0000", "V", "zero"))
        self.assertEqual(sets(sim), [])

    def test_the_log_is_started_and_stopped_by_its_button_and_can_be_opened_again(self):
        bench, sim = self.make(mode="DMM")
        mv = self.to_meter(bench)
        ah.pump(lambda: bench.meter.stats.count >= 2, "readings")
        mv.interval.button("every").click()
        self.assertEqual(bench.meter.log_interval, "every")
        mv.log_switch.click()
        self.assertTrue(bench.meter.log.running)
        ah.pump(lambda: bench.meter.log.rows >= 6, "rows")
        ah.pump(lambda: len(mv.table.rows_text()) >= 5, "the rows on show")
        self.assertEqual(mv.log_switch.text(), "Stop the log")
        self.assertRegex(mv.log_status.text(), r"^logging 0:0\d · \d+ rows · a row per every reading · ")
        self.assertEqual(mv.table.rows_text()[0][2:4], ["DCV", "20 V"])
        bench.window.nav.buttons["bench"].click()               # the log keeps the readings going on another page
        rows = bench.meter.log.rows
        ah.pump(lambda: bench.meter.log.rows >= rows + 3, "rows while away")
        self.assertFalse(bench.live.running)
        self.to_meter(bench)
        mv.log_switch.click()
        self.assertFalse(bench.meter.log.running)
        path = bench.meter.log.path
        self.assertIsNotNone(meterlog.load(path).stopped)
        bench.ask_open = lambda title, folder, pattern: path
        mv.open.click()
        ah.pump(lambda: bench.meter.replay is not None, "the log to open")
        ah.pump(lambda: not mv.banner.isHidden(), "the banner")
        self.assertIn(os.path.basename(path), mv.banner_text.text())
        self.assertEqual(mv.numbers()["min"][0], "12.345 V")
        mv.close_log.click()
        self.assertIsNone(bench.meter.replay)
        self.assertEqual(sets(sim), [])

    def test_a_running_log_is_finished_when_the_app_closes(self):
        bench, sim = self.make(mode="DMM")
        mv = self.to_meter(bench)
        ah.pump(lambda: bench.meter.stats.count >= 2, "readings")
        mv.log_switch.click()
        ah.pump(lambda: bench.meter.log.rows >= 2, "rows")
        path = bench.meter.log.path
        bench.shutdown()
        got = meterlog.load(path)
        self.assertIsNotNone(got.stopped)
        self.assertGreaterEqual(len(got.rows), 2)

    def test_the_capture_loop_keeps_the_mode_and_the_meter_untouched(self):
        bench, sim = self.make()
        bench.view.toolbar.mode.button("loop").click()
        self.loop_to(bench, 1)
        mv = self.to_meter(bench)
        ah.pump(lambda: bench.instrument.mode == "OSC", "the mode")
        self.assertIn("The capture loop is running. Stop it first", mv.mode.texts()[1])
        self.assertFalse(mv.mode.switch.isEnabled())
        self.assertFalse(bench.instrument.switch("DMM"))
        self.assertEqual([c for c in sent(sim) if c.startswith(":MODe ")], [])
        self.assertEqual(bench.asked, [])
        bench.window.nav.buttons["bench"].click()
        self.stop_loop(bench)

    def test_no_scope(self):
        bench, sim = self.make(mode="DMM")
        mv = self.to_meter(bench)
        ah.pump(lambda: bench.meter.stats.count >= 2, "readings")
        sim.disappear()
        ah.pump(lambda: bench.client.state == "lost", "the link to go")
        ah.pump(lambda: mv.mode.texts()[0] == "NOT KNOWN", "the strip")
        self.assertIn("No scope connected.", mv.mode.texts()[1])
        self.assertIn("No scope connected.", mv.texts()[4])
        self.assertEqual(mv.numbers()["min"][0], "12.345 V")     # what was taken stays on show


class ModelWithoutGenerator(PanelCase):
    """An HDS2202 (no `S`): the Generator page is greyed, says why, and nothing of the generator is sent."""

    def test_the_page_is_greyed_and_says_why(self):
        bench, sim = self.make(model="HDS2202_LS")
        w = bench.window
        nav = w.nav.instruments["generator"]
        self.assertFalse(nav.isEnabled())
        self.assertEqual(nav.toolTip(), "The HDS2202 has no signal generator.")
        self.assertTrue(w.nav.instruments["meter"].isEnabled())
        w.show_page("generator")                                 # (the greyed button cannot do this; the page can be on show)
        ah.pump_for(0.3)
        gv, gen = w.generator, bench.generator
        badge, text, switch, note = gv.mode.texts()
        self.assertIn("The HDS2202 has no signal generator.", text)
        self.assertEqual(switch, "")                             # no way to generator mode either
        for control in (gv.waves, gv.arbitrary, gv.output, gv.refresh, gv.load, *gv.bus_buttons.values()):
            self.assertFalse(control.isEnabled(), control)
        self.assertEqual(gen.why_not(), "The HDS2202 has no signal generator.")
        for action in (gen.refresh, lambda: gen.request("freq", 2000.0), lambda: gen.set_output(True),
                       lambda: gen.set_wave("RAMP"), lambda: gen.set_load(50.0), lambda: gen.bus_signal("DMX")):
            self.assertFalse(action())
        self.assertFalse(bench.instrument.switch("AG"))
        self.assertIn("has no signal generator", bench.instrument.note)
        generator_words = (":FUNCtion", ":CHANnel", ":DECode GEN", ":MODe AG")
        self.assertEqual([c for c in sent(sim) if c.startswith(generator_words)], [])
        self.assertEqual((bench.asked, sets(sim)), ([], []))
        self.assertEqual(sim.rejected, [])

    def test_a_model_with_a_generator_keeps_its_page(self):
        bench, sim = self.make(model="HDS2102S_LS")
        self.assertTrue(bench.window.nav.instruments["generator"].isEnabled())
        gv = self.to_generator(bench)
        self.assertEqual(gv.rows["freq"].texts()[0], "1 kHz")
        self.assertTrue(gv.waves.isEnabled())
        self.assertEqual(bench.generator.why_not(), "")


class GeneratorPage(PanelCase):
    def test_it_reads_in_any_mode_and_says_so(self):
        bench, sim = self.make()
        gv = self.to_generator(bench)
        ah.pump(lambda: gv.mode.texts()[0] == "OSCILLOSCOPE", "the mode strip")
        badge, text, switch, note = gv.mode.texts()
        self.assertIn("The generator can be read and set from here all the same", text)
        self.assertEqual(switch, "Switch to generator mode")
        self.assertEqual([gv.rows[k].texts()[0] for k in ("freq", "period", "amp", "offset", "high", "low")],
                         ["1 kHz", "1 ms", "1.00 V", "0.00 V", "0.50 V", "−0.50 V"])
        self.assertEqual(gv.rows["freq"].texts()[1], "100 mHz to 25 MHz for sine")
        for key in ("symm", "duty", "width", "rise", "fall"):
            self.assertTrue(gv.rows[key].isHidden(), key)        # a sine has none of these
        self.assertEqual(gv.output_texts()[:2], ("OUTPUT OFF", "Switch on …"))
        self.assertTrue(gv.preview.has_shape())
        self.assertEqual(sets(sim), [])
        self.assertTrue(bench.live.running)                      # the generator page holds nothing back

    def test_a_typed_value_is_one_command_and_its_read_back(self):
        bench, sim = self.make()
        gv = self.to_generator(bench)
        gv.rows["freq"].entered.emit("2.5k")
        self.assertEqual(gv.rows["freq"].texts()[2], "sent, waiting for the read-back")
        ah.pump(lambda: not bench.generator.pending and not bench.generator.reading, "the read-back")
        field, limits, note = gv.rows["freq"].texts()
        self.assertEqual(field, "2.5 kHz")
        self.assertRegex(note, r"^read back 2\.5 kHz in \d+ ms$")
        self.assertEqual(gv.rows["period"].texts()[0], "400 µs")
        gv.rows["amp"].entered.emit("9")                          # more than this model gives: not sent
        self.assertIn("not sent: 9.00 V is outside what the scope takes", gv.rows["amp"].texts()[2])
        self.assertEqual(gv.rows["amp"].texts()[0], "1.00 V")
        self.assertEqual(sets(sim), [":FUNCtion:FREQuency 2.500000e+03"])

    def test_the_output_is_switched_on_only_after_yes(self):
        bench, sim = self.make(yes=False)
        gv = self.to_generator(bench)
        gv.output.click()
        ah.pump_for(0.1)
        self.assertEqual((bench.asked, sets(sim)), (["Switch the output on?"], []))
        bench.confirm = lambda title, text: (bench.asked.append(title), True)[1]
        gv.output.click()
        ah.pump(lambda: bench.generator.value("out") is True and not bench.generator.pending, "the output")
        self.assertEqual(gv.output_texts()[:2], ("OUTPUT ON", "Switch off"))
        self.assertEqual(bench.window.nav.status.texts()[1:3], ("RUN", "Trig'd"))      # the scope is still a scope
        gv.output.click()                                        # off needs no question
        ah.pump(lambda: bench.generator.value("out") is False and not bench.generator.pending, "the output off")
        self.assertEqual((sets(sim), len(bench.asked)), ([":CHANnel ON", ":CHANnel OFF"], 2))

    def test_a_waveform_and_its_own_rows(self):
        bench, sim = self.make()
        gv = self.to_generator(bench)
        gv.waves.button("PULSe").click()
        ah.pump(lambda: bench.generator.text("wave") == "Pulse" and not bench.generator.pending
                and not bench.generator.reading, "the pulse")
        self.assertEqual(bench.asked, ["Choose Pulse?"])
        self.assertEqual(sets(sim), [":FUNCtion PULSe", ":CHANnel OFF"])
        self.assertEqual(gv.output_texts()[0], "OUTPUT OFF")
        for key in ("duty", "width", "rise", "fall"):
            self.assertFalse(gv.rows[key].isHidden(), key)
        self.assertTrue(gv.rows["symm"].isHidden())
        self.assertTrue(gv.rows["rise"].field.isReadOnly())
        self.assertEqual(gv.rows["rise"].texts()[1], "shown only: set it in the scope's own menu")
        self.assertEqual(gv.waves.value, "PULSe")

    def test_the_untouched_scopes_odd_values_are_shown_and_flagged(self):
        bench, sim = self.make()
        sim.s["gen"] = simgen.defaults()
        gv = self.to_generator(bench)
        bench.generator.refresh()
        ah.pump(lambda: not bench.generator.reading and bench.generator.value("amp") == 0.0, "the read")
        self.assertEqual(gv.rows["amp"].texts()[0], "0.00 V")
        self.assertEqual(gv.rows["amp"].texts()[2], "as the scope reports it; outside the limits it takes")
        self.assertEqual(sets(sim), [])

    def test_bus_test_signals_are_a_group_of_their_own(self):
        bench, sim = self.make()
        gv = self.to_generator(bench)
        self.assertEqual(list(gv.bus_buttons), ["DMX", "RDM", "INV", "OFF"])
        self.assertTrue(all(b.isEnabled() for b in gv.bus_buttons.values()))
        gv.bus_buttons["RDM"].click()
        ah.pump(lambda: bench.generator.bus is not None and "bus" not in bench.generator.pending, "the test frame")
        self.assertEqual((bench.asked, sets(sim), sim.dec["gen"]), (["RDM discovery?"], [":DECode GEN RDM"], "RDM"))
        self.assertRegex(gv.bus_text.text(), r"^RDM discovery asked for at \d\d:\d\d:\d\d\.$")
        self.assertFalse(gv.preview_note.isHidden())
        self.assertEqual(gv.output_texts()[0], "OUTPUT OFF")     # the output switch is the user's alone

    def test_stock_firmware_has_the_generator_and_not_the_test_frames(self):
        bench, sim = self.make(firmware="stock")
        gv = self.to_generator(bench)
        self.assertFalse(any(b.isEnabled() for b in gv.bus_buttons.values()))
        self.assertIn("come with the patched firmware", gv.bus_text.text())
        self.assertEqual(gv.rows["freq"].texts()[0], "1 kHz")
        self.assertEqual(sets(sim), [])

    def test_generator_mode_by_the_switch(self):
        bench, sim = self.make()
        gv = self.to_generator(bench)
        ah.pump(lambda: gv.mode.texts()[2] == "Switch to generator mode", "the switch")
        gv.mode.switch.click()
        ah.pump(lambda: bench.instrument.mode == "AG" and bench.instrument.pending is None, "generator mode")
        ah.pump(lambda: gv.mode.texts()[0] == "GENERATOR", "the strip")
        self.assertEqual((sets(sim), bench.asked), ([":MODe AG"], ["Switch to generator mode?"]))
        self.assertEqual(gv.mode.texts()[2], "")
        ah.pump(lambda: bench.window.nav.status.texts()[1] == "GEN", "the status card")
        self.assertEqual(bench.window.nav.status.texts()[1:3], ("GEN", "Output off"))


if __name__ == "__main__":
    import unittest
    unittest.main()
