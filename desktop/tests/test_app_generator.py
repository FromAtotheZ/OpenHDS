"""The Generator panel's controller on the simulated scope: reading only asks, every change is one
command with its read-back, values outside the model's limits are not sent, the output is switched
on only after a question, and a waveform choice does not leave the output on behind the user's back."""
import app_helpers as ah

from scopeapp import genparams as gp, simbench
from scopeapp.generator import BUS_SIGNALS, Generator
from scopelink import simgen


def sent(sim):
    return [p.decode("ascii") for p in sim.received]


def sets(sim):
    return [p for p in sent(sim) if not p.endswith("?")]


class GeneratorCase(ah.AppCase):
    def make(self, sane=True, read=True, firmware="patched", **kw):
        sim = simbench.BenchSim(realistic=False, firmware=firmware)
        if sane:                                                # a generator somebody has set up: 1 V sine into High Z
            sim.s["gen"].update(amp=1.0, symm=50.0, duty=25.0, width=2.5e-4)
        else:                                                   # as the real scope answered, untouched
            sim.s["gen"] = simgen.defaults()
        client, sim = self.make_client(sim)
        self.asked, self.answer, self.blocked = [], True, ""
        gen = Generator(client, lambda title, text: (self.asked.append((title, text)), self.answer)[1],
                        blocked=lambda: self.blocked, **kw)
        self.said = []
        gen.said.connect(self.said.append)
        if read:
            self.assertTrue(gen.refresh())
            ah.pump(lambda: not gen.reading, "the generator to be read")
        return gen, client, sim

    def settled(self, gen, client):
        ah.pump(lambda: not gen.pending and not gen.reading and client.outstanding == 0, "the read-back")


class Reading(GeneratorCase):
    def test_one_read_is_fourteen_questions_and_no_set(self):
        gen, client, sim = self.make()
        asked = [c for c in sent(sim) if c.startswith((":FUNCtion", ":CHANnel"))]
        self.assertEqual(asked, [path + "?" for path in gp.EVERYTHING])
        self.assertEqual((sets(sim), client.sets), ([], []))
        self.assertIs(gen.value("wave"), gp.BY_WORD["SINe"])
        self.assertEqual([gen.text(k) for k in ("wave", "freq", "period", "amp", "offset", "high", "low", "load", "out")],
                         ["Sine", "1 kHz", "1 ms", "1.00 V", "0.00 V", "0.50 V", "−0.50 V", "High Z", "OFF"])
        self.assertEqual(gen.limits_text("freq"), "100 mHz to 25 MHz for sine")
        self.assertEqual(gen.limits_text("amp"), "0.02 V to 5.00 V into High Z")
        self.assertIsNotNone(gen.read_at)
        self.assertEqual(self.asked, [])

    def test_the_untouched_real_scope_is_shown_as_it_answers(self):
        """Amplitude 0 V beside high and low of half a volt, duty cycle 500 %: shown, called strange,
        and nothing is sent to tidy it."""
        gen, client, sim = self.make(sane=False)
        self.assertEqual([gen.text(k) for k in ("amp", "high", "low", "duty", "symm", "rise")],
                         ["0.00 V", "0.50 V", "−0.50 V", "500.0 %", "0.0 %", "1.95312 µs"])
        self.assertIn("outside the limits", gp.strange("amp", gen.value("amp"), gen.values))
        self.assertIn("outside the limits", gp.strange("duty", gen.value("duty"), gen.values))
        self.assertEqual(sets(sim), [])

    def test_it_reads_in_every_mode_and_never_touches_the_mode(self):
        for mode in ("OSC", "DMM", "AG"):
            sim_mode = mode
            gen, client, sim = self.make(read=False)
            sim.s["mode"] = sim_mode
            gen.refresh()
            ah.pump(lambda: not gen.reading and gen.read_at is not None, "the read")
            self.assertEqual(gen.text("freq"), "1 kHz", mode)
            gen.request("freq", 2000.0)
            self.settled(gen, client)
            self.assertEqual(gen.text("freq"), "2 kHz", mode)
            self.assertEqual([c for c in sent(sim) if c.startswith(":MODe ")], [], mode)
            self.assertEqual(sim.s["mode"], sim_mode)

    def test_watching_asks_and_sees_a_key_pressed_on_the_scope(self):
        gen, client, sim = self.make(read=False, period=0.03)
        gen.watch(True)
        ah.pump(lambda: gen.read_at is not None, "the first read")
        sim.s["gen"]["out"] = "ON"                              # Run/Stop on the scope in generator mode
        ah.pump(lambda: gen.value("out") is True, "the output to show")
        sim.s["gen"]["freq"], sim.s["gen"]["period"] = 5000.0, 2e-4
        ah.pump(lambda: gen.value("freq") == 5000.0, "the frequency to show")
        gen.watch(False)
        self.assertEqual((sets(sim), self.asked), ([], []))
        self.assertEqual(sim.crashes, [])

    def test_no_scope_and_blocked(self):
        gen, client, sim = self.make()
        self.blocked = "A firmware update is running."
        self.assertFalse(gen.refresh())
        self.assertFalse(gen.request("freq", 2000.0))
        self.assertEqual(gen.notes["freq"].text, "not sent: A firmware update is running.")
        self.blocked = ""
        sim.disappear()
        gen.refresh()                                           # the next question finds the scope gone
        ah.pump(lambda: client.state == "lost", "the link to go")
        self.assertEqual(gen.why_not(), "No scope connected.")
        for action in (lambda: gen.request("freq", 2000.0), lambda: gen.set_output(True), lambda: gen.set_wave("RAMP"),
                       lambda: gen.set_load(50.0), lambda: gen.bus_signal("DMX")):
            self.assertFalse(action())
        self.assertEqual((sets(sim), self.asked), ([], []))
        self.assertEqual(gen.text("freq"), "1 kHz")             # the last known values stay on show


class Parameters(GeneratorCase):
    def test_a_parameter_is_sent_once_and_read_back(self):
        gen, client, sim = self.make()
        self.assertTrue(gen.request("freq", 2500.0))
        self.assertEqual(gen.pending["freq"], 2500.0)           # shown as waiting
        self.assertEqual(gen.value("freq"), 1000.0)             # the scope's word still stands
        self.settled(gen, client)
        self.assertEqual((gen.value("freq"), gen.value("period")), (2500.0, 4e-4))      # the period was read again too
        self.assertRegex(gen.notes["freq"].text, r"^read back 2\.5 kHz in \d+ ms$")
        self.assertTrue(gen.notes["freq"].ok)
        self.assertEqual(sets(sim), [":FUNCtion:FREQuency 2.500000e+03"])
        commands = sent(sim)
        self.assertEqual(commands[commands.index(":FUNCtion:FREQuency 2.500000e+03") + 1], ":FUNCtion:FREQuency?")

    def test_typed_values(self):
        gen, client, sim = self.make()
        for key, text, command, shown in (("freq", "2.5k", ":FUNCtion:FREQuency 2.500000e+03", "2.5 kHz"),
                                          ("amp", "250 mV", ":FUNCtion:AMPLitude 2.500000e-01", "0.25 V"),
                                          ("offset", "-0.5", ":FUNCtion:OFFSet -5.000000e-01", "−0.50 V"),
                                          ("period", "2 ms", ":FUNCtion:PERiod 2.000000e-03", "2 ms"),
                                          ("amp", "1.234", ":FUNCtion:AMPLitude 1.230000e+00", "1.23 V")):     # the 10 mV step
            self.assertTrue(gen.request_text(key, text), (key, text))
            self.settled(gen, client)
            self.assertEqual((sets(sim)[-1], gen.text(key)), (command, shown))
        self.assertFalse(gen.request_text("freq", "fast"))
        self.assertIn("For example: 1000, 1k, 2.5 MHz", gen.notes["freq"].text)
        self.assertEqual(len(sets(sim)), 5)

    def test_outside_the_limits_of_this_model_nothing_is_sent(self):
        gen, client, sim = self.make()
        for key, value, words in (("freq", 30e6, "30 MHz is outside what the scope takes: 100 mHz to 25 MHz for sine"),
                                  ("freq", 0.05, "50 mHz is outside"), ("amp", 6.0, "0.02 V to 5.00 V into High Z"),
                                  ("amp", 0.01, "0.01 V is outside"), ("offset", 2.5, "−2.00 V to 2.00 V"),
                                  ("high", 3.0, "to 2.50 V"), ("low", 0.49, "to 0.48 V"), ("symm", 101.0, "0 to 100 %"),
                                  ("period", 1e-9, "40 ns to 10 s"), ("freq", float("nan"), "not a number")):
            self.assertFalse(gen.request(key, value), (key, value))
            self.assertIn(words, gen.notes[key].text)
            self.assertTrue(gen.notes[key].text.startswith("not sent: "))
            self.assertFalse(gen.notes[key].ok)
        ah.pump_for(0.05)
        self.assertEqual(sets(sim), [])
        self.assertEqual(gen.pending, {})

    def test_the_rise_time_is_shown_and_not_sent(self):
        gen, client, sim = self.make()
        self.assertFalse(gen.request("rise", 3e-6))
        self.assertIn("does not send it", gen.notes["rise"].text)
        self.assertEqual(sets(sim), [])

    def test_limits_follow_the_waveform_and_the_load(self):
        gen, client, sim = self.make()
        self.assertTrue(gen.request("freq", 20e6))              # fine for a sine
        self.settled(gen, client)
        sim.s["gen"]["wave"] = "RAMP"                           # the scope's F1 key, say
        sim.s["gen"].update(freq=1e6, period=1e-6)
        gen.refresh()
        self.settled(gen, client)
        self.assertFalse(gen.request("freq", 2e6))
        self.assertIn("100 mHz to 1 MHz for ramp", gen.notes["freq"].text)
        gen.set_load(50.0)
        self.settled(gen, client)
        self.assertEqual(gen.limits_text("amp"), "0.01 V to 2.50 V into 50 Ω")
        self.assertFalse(gen.request("amp", 3.0))

    def test_before_anything_was_read_nothing_is_guessed(self):
        gen, client, sim = self.make(read=False)
        self.assertFalse(gen.request("freq", 2000.0))
        self.assertEqual(gen.notes["freq"].text, "not sent: the waveform is not known yet. Refresh reads it.")
        self.assertEqual(sets(sim), [])

    def test_what_the_scope_keeps_is_what_is_shown(self):
        """A scope that takes the command and keeps its old value, as the real one does when its own
        limit check says no."""
        class Stubborn(simbench.BenchSim):
            def _set_gen(self, key, kind, arg):
                return 4
        sim = Stubborn(realistic=False)
        sim.s["gen"].update(amp=1.0)
        client, sim = self.make_client(sim)
        gen = Generator(client, lambda *a: True)
        gen.refresh()
        ah.pump(lambda: not gen.reading, "the read")
        self.assertTrue(gen.request("freq", 2000.0))
        self.settled(gen, client)
        self.assertEqual(gen.value("freq"), 1000.0)
        self.assertRegex(gen.notes["freq"].text, r"read back 1 kHz in \d+ ms: the scope kept its own value \(asked for 2 kHz\)")
        self.assertFalse(gen.notes["freq"].ok)

    def test_pulse_parameters(self):
        gen, client, sim = self.make()
        sim.s["gen"]["wave"] = "PULSe"
        gen.refresh()
        self.settled(gen, client)
        self.assertTrue(gen.request_text("duty", "10 %"))
        self.settled(gen, client)
        self.assertEqual((gen.text("duty"), gen.text("width"), sets(sim)[-1]), ("10.0 %", "100 µs", ":FUNCtion:DTYCycle 10.0"))
        self.assertTrue(gen.request_text("width", "250u"))
        self.settled(gen, client)
        self.assertEqual((gen.text("duty"), sets(sim)[-1]), ("25.0 %", ":FUNCtion:WIDTh 2.500000e-04"))
        self.assertTrue(gen.request_text("fall", "5 us"))
        self.settled(gen, client)
        self.assertEqual((gen.text("fall"), sets(sim)[-1]), ("5 µs", ":FUNCtion:FALing 5.000000e-06"))
        self.assertFalse(gen.request("fall", 1e-3))
        self.assertIn("with this width", gen.notes["fall"].text)

    def test_load(self):
        gen, client, sim = self.make()
        self.assertTrue(gen.set_load(50.0))
        self.settled(gen, client)
        self.assertEqual((gen.text("load"), gen.text("amp"), sets(sim)[-1]), ("50 Ω", "0.50 V", ":FUNCtion:LOAD 50"))
        self.assertRegex(gen.notes["load"].text, r"^read back 50 Ω in \d+ ms$")
        self.assertTrue(gen.set_load_text("High Z"))
        self.settled(gen, client)
        self.assertEqual((gen.text("load"), gen.text("amp"), sets(sim)[-1]), ("High Z", "1.00 V", ":FUNCtion:LOAD INF"))
        self.assertTrue(gen.set_load_text("600 ohm"))
        self.settled(gen, client)
        self.assertEqual((gen.text("load"), gen.text("amp"), sets(sim)[-1]), ("600 Ω", "0.92 V", ":FUNCtion:LOAD 600"))
        for bad in ("0", "20000", "50.5", "lots"):
            self.assertFalse(gen.set_load_text(bad), bad)
        self.assertEqual(len(sets(sim)), 3)
        self.assertNotIn(":FUNCtion:LOAD DEF", sets(sim))       # never the form that stops half-way


class OutputAndWaveform(GeneratorCase):
    def test_on_asks_first_and_off_does_not(self):
        gen, client, sim = self.make()
        self.answer = False
        self.assertFalse(gen.set_output(True))
        self.assertEqual(sets(sim), [])
        title, text = self.asked[-1]
        self.assertEqual(title, "Switch the output on?")
        self.assertIn("Sine at 1 kHz, 1.00 V around 0.00 V (worked out for High Z)", text)
        self.answer = True
        self.assertTrue(gen.set_output(True))
        self.assertIs(gen.pending["out"], True)
        self.settled(gen, client)
        self.assertIs(gen.value("out"), True)
        self.assertRegex(gen.notes["out"].text, r"^read back ON in \d+ ms$")
        asked = len(self.asked)
        self.assertTrue(gen.set_output(False))
        self.settled(gen, client)
        self.assertEqual((gen.value("out"), len(self.asked)), (False, asked))
        self.assertEqual(sets(sim), [":CHANnel ON", ":CHANnel OFF"])

    def test_a_waveform_choice_does_not_leave_the_output_on(self):
        gen, client, sim = self.make()
        self.assertIs(gen.value("out"), False)
        self.assertTrue(gen.set_wave("SQUare"))
        title, text = self.asked[-1]
        self.assertEqual(title, "Choose Square?")
        self.assertIn("switches its generator output ON with every waveform", text)
        self.assertIn("sends OFF again right after the waveform", text)
        self.settled(gen, client)
        self.assertEqual(sets(sim), [":FUNCtion SQUare", ":CHANnel OFF"])
        self.assertEqual((gen.text("wave"), gen.value("out"), sim.s["gen"]["out"]), ("Square", False, "OFF"))
        self.assertRegex(gen.notes["wave"].text, r"read back Square in \d+ ms; the output was on for a moment and is off again")
        self.assertEqual(gen.limits_text("freq"), "100 mHz to 5 MHz for square")

    def test_with_the_output_on_it_stays_on_and_nothing_follows(self):
        gen, client, sim = self.make()
        gen.set_output(True)
        self.settled(gen, client)
        self.assertTrue(gen.set_wave("RAMP"))
        self.assertIn("The output is on already and stays on.", self.asked[-1][1])
        self.settled(gen, client)
        self.assertEqual(sets(sim), [":CHANnel ON", ":FUNCtion RAMP"])
        self.assertEqual((gen.text("wave"), gen.value("out")), ("Ramp", True))

    def test_declined_or_unknown(self):
        gen, client, sim = self.make()
        self.answer = False
        self.assertFalse(gen.set_wave("PULSe"))
        self.assertEqual(sets(sim), [])
        gen2, client2, sim2 = self.make(read=False)             # nothing read yet: the output state is not known
        self.answer = True
        self.assertTrue(gen2.set_wave("PULSe"))
        self.assertIn("Whether the output is on now is not known, so it will be on afterwards.", self.asked[-1][1])
        self.settled(gen2, client2)
        self.assertEqual(sets(sim2), [":FUNCtion PULSe"])       # nothing is put back that was not known
        self.assertIs(gen2.value("out"), True)

    def test_the_arbitrary_waveforms(self):
        gen, client, sim = self.make()
        for wave in gp.ARBITRARY:
            self.assertTrue(gen.set_wave(wave.word))
            self.settled(gen, client)
            self.assertEqual((gen.text("wave"), gen.value("out")), (wave.name, False))
        self.assertEqual(sim.crashes, [])


class BusSignals(GeneratorCase):
    def test_four_signals_each_with_a_sentence(self):
        self.assertEqual([word for word, _, _ in BUS_SIGNALS], ["DMX", "RDM", "INV", "OFF"])
        from scopelink.table import build_set
        for word, name, text in BUS_SIGNALS:
            self.assertTrue(build_set(":DECode", f"GEN {word}").caution)
            self.assertGreater(len(text), 40)

    def test_a_test_frame_asks_first_and_is_only_known_as_sent(self):
        gen, client, sim = self.make()
        self.assertIn("No test frame was sent from this app", gen.bus_text())
        self.answer = False
        self.assertFalse(gen.bus_signal("DMX"))
        self.assertEqual(sets(sim), [])
        title, text = self.asked[-1]
        self.assertEqual(title, "DMX frame?")
        self.assertIn("180 slots", text)
        self.assertIn("takes the place of the waveform set above until you choose Normal waveform", text)
        self.assertIn("output on / off stay as they are", text)
        self.answer = True
        self.assertTrue(gen.bus_signal("DMX"))
        ah.pump(lambda: "bus" not in gen.pending, "the command to go out")
        self.assertEqual((sets(sim), sim.dec["gen"]), ([":DECode GEN DMX"], "DMX"))
        self.assertIn("the scope has no reply that says what it plays", gen.notes["bus"].text)
        self.assertRegex(gen.bus_text(), r"^DMX frame asked for at \d\d:\d\d:\d\d\.$")
        self.assertIs(gen.value("out"), False)                  # the output switch is not touched

    def test_a_setting_after_it_puts_it_in_doubt(self):
        gen, client, sim = self.make()
        gen.bus_signal("INV")
        ah.pump(lambda: "bus" not in gen.pending, "the command")
        gen.set_output(True)                                    # the output switch loads nothing
        self.settled(gen, client)
        self.assertEqual(gen.bus.doubt, "")
        gen.request("freq", 2000.0)
        self.settled(gen, client)
        self.assertIn("a setting was sent after it", gen.bus_text())
        self.assertEqual(sim.dec["gen"], "OFF")                 # as the simulated firmware does: its own waveform again
        gen.bus_signal("OFF")
        ah.pump(lambda: "bus" not in gen.pending, "the command")
        self.assertRegex(gen.bus_text(), r"^Normal waveform asked for at")
        self.assertEqual(sets(sim), [":DECode GEN INV", ":CHANnel ON", ":FUNCtion:FREQuency 2.000000e+03", ":DECode GEN OFF"])

    def test_stock_and_safe_firmware_have_none(self):
        gen, client, sim = self.make(firmware="stock")
        self.assertFalse(gen.bus_signal("DMX"))
        self.assertIn("come with the patched firmware", gen.notes["bus"].text)
        gen2, client2, sim2 = self.make(firmware="safe")
        self.assertFalse(gen2.bus_signal("RDM"))
        self.assertIn("safe mode", gen2.notes["bus"].text)
        self.assertEqual((sets(sim), sets(sim2), self.asked), ([], [], []))
        self.assertTrue(gen.request("freq", 2000.0))            # the generator itself is the stock firmware's
        self.settled(gen, client)
        self.assertEqual(gen.text("freq"), "2 kHz")


if __name__ == "__main__":
    import unittest
    unittest.main()
