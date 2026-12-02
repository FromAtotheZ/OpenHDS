"""The simulated scope's other two instruments, fed on the device side: the device mode, the
multimeter (dmm_and_generator.md part 1, scpi.md 3.9) and the generator (part 2, scpi.md 3.7) with
the limits of this model and the reply forms saved from the real scope."""
import math
import unittest

import helpers
from scopelink import gate, table
from scopelink.errors import BadArgument, GateError, PreconditionFailed
from scopelink.sim import SimScope
from scopelink.table import TABLE, build_query, build_set

OHM = b"\xce\xa9"


def ask(sim, data):
    sim.feed(data)
    return sim.take()


class Case(unittest.TestCase):
    def setUp(self):
        self.sim = SimScope()

    def q(self, data):
        return ask(self.sim, data).decode("utf-8").rstrip("\n")

    def tearDown(self):
        self.assertEqual(self.sim.crashes, [])


class Mode(Case):
    def test_three_modes_by_command(self):
        self.assertEqual(self.q(b":MODe?"), "OSC")
        for word in (b"DMM", b"AG", b"OSC"):
            self.sim.feed(b":MODe " + word)
            self.assertEqual(self.q(b":MODe?"), word.decode())
        self.sim.feed(b":MODe SCOPE")                        # no such word: nothing changes
        self.assertEqual(self.q(b":MODe?"), "OSC")

    def test_the_mode_key_goes_round_scope_multimeter_generator(self):
        seen = []
        for _ in range(4):
            self.sim.feed(b":DECode KEY 5")
            seen.append(self.q(b":MODe?"))
        self.assertEqual(seen, ["DMM", "AG", "OSC", "DMM"])

    def test_the_key_takes_rel_off_on_the_way_out_and_the_command_does_not(self):
        self.sim.feed(b":MODe DMM")
        self.sim.feed(b":DMM:REL ON")
        self.sim.feed(b":MODe OSC")
        self.sim.feed(b":MODe DMM")
        self.assertNotEqual(self.q(b":DMM:REL?"), "OFF")
        self.sim.feed(b":DECode KEY 5")                      # to the generator: REL is taken off first
        self.sim.feed(b":MODe DMM")
        self.assertEqual(self.q(b":DMM:REL?"), "OFF")

    def test_scope_keys_do_not_act_in_the_other_modes(self):
        self.sim.feed(b":MODe AG")
        self.sim.feed(b":DECode KEY 16")                     # Auto: no autoset outside scope mode
        self.assertEqual(self.sim.s["tb"], 18)
        self.sim.feed(b":DECode KEY 18")                     # Run/Stop: the generator's output
        self.assertEqual((self.q(b":CHANnel?"), self.q(b":RUNNing?")), ("ON", "RUN"))
        self.sim.feed(b":DECode KEY 18")
        self.assertEqual(self.q(b":CHANnel?"), "OFF")


class Meter(Case):
    def setUp(self):
        super().setUp()
        self.sim.feed(b":MODe DMM")
        self.input = {}                                      # function number -> what is on the input
        self.sim.dmm_input = lambda func, t: self.input.get(func, 0.0)

    def state(self):
        return (self.q(b":DMM:CONFigure?"), self.q(b":DMM:CONFigure:VOLTage?"), self.q(b":DMM:CONFigure:CURRent?"))

    def test_as_it_starts(self):
        sim = SimScope()
        sim.feed(b":MODe DMM")
        self.assertEqual(ask(sim, b":DMM:MEAS?"), b"1.2345e+00\n")
        self.assertEqual(ask(sim, b":DMM:CONFigure:VOLTage?"), b"DC\n")
        self.assertEqual(ask(sim, b":DMM:RANGe?"), b"2V\n")
        self.assertEqual(ask(sim, b":DMM:AUTo?"), b"2V\n")               # the same handler: the range, not the mode
        self.assertEqual((ask(sim, b":DMM:REL?"), ask(sim, b":DMM:HOLD?")), (b"OFF\n", b"OFF\n"))

    def test_the_three_function_queries(self):
        """Each answers for its own group and says `error` for the rest (scpi.md 3.9)."""
        for command, expected in ((b":DMM:CONFigure:VOLTage DC", ("error", "DC", "error")),
                                  (b":DMM:CONFigure:VOLTage AC", ("error", "AC", "error")),
                                  (b":DMM:CONFigure:CURRent DC", ("error", "error", "DC")),
                                  (b":DMM:CONFigure:CURRent AC", ("error", "error", "AC")),
                                  (b":DMM:CONFigure RESistance", ("RESistance", "error", "error")),
                                  (b":DMM:CONFigure CONTinuity", ("CONTinuity", "error", "error")),
                                  (b":DMM:CONFigure DIODe", ("DIODe", "error", "error")),
                                  (b":DMM CAP", ("CAPacitance", "error", "error"))):
            self.sim.feed(command)
            self.assertEqual(self.state(), expected, command)

    def test_the_range_follows_the_input_and_the_reply_has_the_digits_of_the_display(self):
        for volts, label, reply in ((1.23456, "2V", "1.2346e+00"), (12.3456, "20V", "1.2346e+01"), (150.0, "200V", "1.5000e+02"),
                                    (999.94, "1000V", "9.9990e+02"), (-4.0, "20V", "-4.0000e+00"), (0.05, "2V", "5.0000e-02")):
            self.input[2] = volts
            self.assertEqual((self.q(b":DMM:RANGe?"), self.q(b":DMM:MEAS?")), (label, reply), volts)
        self.sim.feed(b":DMM:CONFigure:VOLTage AC")
        self.input[1] = 230.0
        self.assertEqual((self.q(b":DMM:RANGe?"), self.q(b":DMM:MEAS?")), ("750V", "2.3000e+02"))

    def test_range_labels_of_the_other_functions(self):
        self.sim.feed(b":DMM:CONFigure RESistance")
        for ohms, label, reply in ((47.11, b"200" + OHM, "4.7110e+01"), (9980.0, b"20k" + OHM, "9.9800e+03"),
                                   (1.5e6, b"2M" + OHM, "1.5000e+06"), (47e6, b"100M" + OHM, "4.7000e+07")):
            self.input[5] = ohms
            self.assertEqual(ask(self.sim, b":DMM:RANGe?"), label + b"\n")          # the ohm sign as two UTF-8 bytes
            self.assertEqual(self.q(b":DMM:MEAS?"), reply)
        for command, value, reply in ((b":DMM:CONFigure DIODe", 0.612, "6.1200e-01"), (b":DMM:CONFigure CONTinuity", 0.5, "5.0000e-01")):
            self.sim.feed(command)
            self.input[3] = self.input[8] = value
            self.assertEqual(ask(self.sim, b":DMM:RANGe?"), b" \n")                 # one blank: these have no range label
            self.assertEqual(self.q(b":DMM:MEAS?"), reply)
        self.sim.feed(b":DMM:CONFigure CAPacitance")
        for farads, label, reply in ((4.7e-9, "20nF", "4.7000e-09"), (4.7e-8, "200nF", "4.7000e-08"), (2.2e-4, "2mF", "2.2000e-04")):
            self.input[4] = farads
            self.assertEqual((self.q(b":DMM:RANGe?"), self.q(b":DMM:MEAS?")), (label, reply))
        self.sim.feed(b":DMM:CONFigure:CURRent DC")
        self.input[7] = 1.2345
        self.assertEqual((self.q(b":DMM:RANGe?"), self.q(b":DMM:MEAS?")), ("10A", "1.2340e+00"))    # 1 mA per count

    def test_overload_reads_exactly_as_zero_does(self):
        """`:DMM:MEAS?` is atof of the screen text: `OL` gives 0 (dmm_and_generator.md 1.7)."""
        self.input[2] = 0.0
        self.assertEqual(self.q(b":DMM:MEAS?"), "0.0000e+00")
        for func_command, func, value in ((b":DMM:CONFigure:VOLTage DC", 2, 1000.5), (b":DMM:CONFigure:VOLTage AC", 1, 751.0),
                                          (b":DMM:CONFigure:CURRent DC", 7, 11.5), (b":DMM:CONFigure RESistance", 5, 120e6),
                                          (b":DMM:CONFigure RESistance", 5, math.inf), (b":DMM:CONFigure CONTinuity", 8, math.inf),
                                          (b":DMM:CONFigure DIODe", 3, math.inf)):
            self.sim.feed(func_command)
            self.input[func] = value
            self.assertEqual(self.q(b":DMM:MEAS?"), "0.0000e+00", (func_command, value))
            self.assertEqual(self.sim.meter.screen_text(), "OL")
        self.assertEqual(ask(self.sim, b":DMM:RANGe?"), b" \n")
        self.sim.feed(b":DMM:CONFigure RESistance")
        self.assertEqual(ask(self.sim, b":DMM:RANGe?"), b"100M" + OHM + b"\n")      # an open circuit: the highest range

    def test_manual_range_auto_and_what_overloads_there(self):
        self.input[2] = 12.0
        self.sim.feed(b":DMM:RANGe ON")                      # RANGE from auto: the lowest range
        self.assertEqual((self.q(b":DMM:RANGe?"), self.q(b":DMM:MEAS?")), ("2V", "0.0000e+00"))     # 12 V does not fit: OL
        self.assertEqual(self.sim.meter.screen_text(), "OL")
        self.sim.feed(b":DMM:RANGe ON")
        self.assertEqual((self.q(b":DMM:RANGe?"), self.q(b":DMM:MEAS?")), ("20V", "1.2000e+01"))
        self.input[2] = 0.5                                  # a manual range stays
        self.assertEqual((self.q(b":DMM:RANGe?"), self.q(b":DMM:MEAS?")), ("20V", "5.0000e-01"))
        labels = []
        for _ in range(4):
            self.sim.feed(b":DMM:RANGe ON")
            labels.append(self.q(b":DMM:RANGe?"))
        self.assertEqual(labels, ["200V", "1000V", "2V", "20V"])                    # round and round
        self.sim.feed(b":DMM:AUTo OFF")                      # rejected: there is no such thing
        self.assertEqual(self.q(b":DMM:RANGe?"), "20V")
        self.sim.feed(b":DMM:AUTo ON")
        self.assertEqual((self.q(b":DMM:RANGe?"), self.q(b":DMM:MEAS?")), ("2V", "5.0000e-01"))
        self.sim.feed(b":DMM:CONFigure RESistance")          # a new function starts in auto
        self.input[5] = 100.0
        self.assertEqual(ask(self.sim, b":DMM:RANGe?"), b"200" + OHM + b"\n")

    def test_the_millivolt_and_milliamp_inputs(self):
        self.input[2] = 0.05
        self.sim.feed(b":DMM:RANGe MV")
        self.assertEqual((self.q(b":DMM:RANGe?"), self.q(b":DMM:MEAS?")), ("200mV", "5.0000e-02"))
        self.input[2] = 0.123456                             # 0.01 mV per count
        self.assertEqual(self.q(b":DMM:MEAS?"), "1.2346e-01")
        self.input[2] = 0.25                                 # over the one range it has
        self.assertEqual(self.q(b":DMM:MEAS?"), "0.0000e+00")
        self.sim.feed(b":DMM:RANGe ON")                      # no range to step to
        self.assertEqual(self.q(b":DMM:RANGe?"), "200mV")
        self.sim.feed(b":DMM:CONFigure:VOLTage AC")          # DC to AC stays on the mV input
        self.assertEqual(self.q(b":DMM:RANGe?"), "200mV")
        self.sim.feed(b":DMM:RANGe V")
        self.assertEqual(self.q(b":DMM:RANGe?"), "2V")
        self.sim.feed(b":DMM:CONFigure:CURRent DC")          # from another function: the 10 A input
        self.input[7] = 0.0123
        self.assertEqual((self.q(b":DMM:RANGe?"), self.q(b":DMM:MEAS?")), ("10A", "1.2000e-02"))
        self.sim.feed(b":DMM:RANGe MA")
        self.assertEqual((self.q(b":DMM:RANGe?"), self.q(b":DMM:MEAS?")), ("200mA", "1.2300e-02"))
        self.sim.feed(b":DMM:RANGe A")
        self.assertEqual(self.q(b":DMM:RANGe?"), "10A")
        self.sim.feed(b":DMM:RANGe MV")                      # the wrong group: nothing
        self.assertEqual(self.q(b":DMM:RANGe?"), "10A")

    def test_v_in_a_current_function_switches_to_milliamps(self):
        """The setter's `case 2` falls into `case 3` (dmm_and_generator.md 1.7): the reason the app
        sends V and MV in a voltage function only."""
        self.sim.feed(b":DMM:CONFigure:CURRent DC")
        self.assertEqual(self.q(b":DMM:RANGe?"), "10A")
        self.sim.feed(b":DMM:RANGe V")
        self.assertEqual(self.q(b":DMM:RANGe?"), "200mA")
        self.assertEqual(self.q(b":DMM:CONFigure:CURRent?"), "DC")

    def test_the_named_ranges_the_table_does_not_send(self):
        self.input[2] = 1.0
        for name, label in ((b"20V", "20V"), (b"1000V", "1000V"), (b"2V", "2V"), (b"200mV", "200mV"), (b"200V", "200V")):
            self.sim.feed(b":DMM:RANGe " + name)
            self.assertEqual(self.q(b":DMM:RANGe?"), label)
        self.sim.feed(b":DMM:RANGe 200mA")
        self.assertEqual((self.q(b":DMM:CONFigure:CURRent?"), self.q(b":DMM:RANGe?")), ("DC", "200mA"))

    def test_rel_gives_the_reference_text_and_readings_relative_to_it(self):
        self.input[2] = 12.345
        self.sim.feed(b":DMM:REL ON")
        self.assertEqual((self.q(b":DMM:REL?"), self.q(b":DMM:MEAS?")), ("12.345 V", "0.0000e+00"))
        self.input[2] = 12.845
        self.assertEqual(self.q(b":DMM:MEAS?"), "5.0000e-01")
        self.input[2] = 11.0
        self.assertEqual(self.q(b":DMM:MEAS?"), "-1.3450e+00")
        self.sim.feed(b":DMM:REL ON")                        # on already: no second key press
        self.assertEqual(self.q(b":DMM:REL?"), "12.345 V")
        self.sim.feed(b":DMM:REL OFF")
        self.assertEqual((self.q(b":DMM:REL?"), self.q(b":DMM:MEAS?")), ("OFF", "1.1000e+01"))
        self.sim.feed(b":DMM:CONFigure RESistance")
        self.input[5] = 9980.0
        self.sim.feed(b":DMM:REL ON")
        self.assertEqual(ask(self.sim, b":DMM:REL?"), b"09.980 k" + OHM + b"\n")    # the screen's own digits and unit
        self.sim.feed(b":DMM:CONFigure:VOLTage DC")          # another function: REL is off
        self.assertEqual(self.q(b":DMM:REL?"), "OFF")

    def test_scpi_hold_freezes_the_display_only_and_the_key_holds_the_chip(self):
        self.input[2] = 1.0
        self.sim.feed(b":DMM:HOLD ON")
        self.assertEqual(self.q(b":DMM:HOLD?"), "ON")
        self.input[2] = 1.5
        self.assertEqual(self.q(b":DMM:MEAS?"), "1.5000e+00")                       # nothing is sent to the chip
        self.sim.feed(b":DMM:HOLD OFF")
        self.sim.feed(b":DECode KEY 18")                     # Run/Stop in multimeter mode: HOLD on the chip
        self.assertEqual(self.q(b":DMM:HOLD?"), "ON")
        self.input[2] = 0.7
        self.assertEqual(self.q(b":DMM:MEAS?"), "1.5000e+00")
        self.sim.feed(b":DECode KEY 18")
        self.assertEqual((self.q(b":DMM:HOLD?"), self.q(b":DMM:MEAS?")), ("OFF", "7.0000e-01"))

    def test_the_meters_keys_in_multimeter_mode(self):
        self.input[2] = 1.0
        self.sim.feed(b":DECode KEY 15")                     # Measure: RANGE
        self.sim.feed(b":DECode KEY 15")
        self.assertEqual(self.q(b":DMM:RANGe?"), "20V")
        self.sim.feed(b":DECode KEY 16")                     # Auto: AUTO, and no autoset of the scope
        self.assertEqual(self.q(b":DMM:RANGe?"), "2V")
        self.sim.feed(b":DECode KEY 17")                     # Trigger: REL
        self.assertEqual(self.q(b":DMM:REL?"), "1.0000 V")

    def test_readings_change_with_time_frame_by_frame(self):
        self.sim.dmm_input = lambda func, t: 1.0 + t
        self.sim.dmm_frame = 1000.0                          # one frame for the whole test
        first = self.q(b":DMM:MEAS?")
        self.assertEqual([self.q(b":DMM:MEAS?") for _ in range(3)], [first] * 3)
        self.sim.dmm_frame = 0.0                             # a new reading with every question
        import time
        time.sleep(0.02)
        self.assertGreater(float(self.q(b":DMM:MEAS?")), float(first))

    def test_rst_goes_back_to_scope_mode_and_dc_volts(self):
        self.sim.feed(b":DMM:CONFigure RESistance")
        self.sim.feed(b"*RST")
        self.assertEqual(self.q(b":MODe?"), "OSC")
        self.sim.feed(b":MODe DMM")
        self.assertEqual(self.q(b":DMM:CONFigure:VOLTage?"), "DC")


class Generator(Case):
    def gen(self):
        return {name: self.q(f":FUNCtion:{name}?".encode()) for name in
                ("FREQuency", "PERiod", "AMPLitude", "OFFSet", "HIGHt", "LOW", "SYMMetry", "DTYCycle", "WIDTh", "RISing", "FALing",
                 "LOAD")}

    def test_untouched_it_answers_as_the_real_scope_did(self):
        """All 15 replies of 2026-12-01, text for text."""
        real = helpers.real_queries("generator_queries.txt")
        self.assertEqual(len(real), 15)
        for command, reply in real.items():
            self.assertEqual(self.q(command.encode("ascii")), reply, command)

    def test_frequency_limits_per_waveform(self):
        """dmm_and_generator.md 2.9: 0.1 Hz up to 25 MHz sine, 5 MHz square / pulse / arbitrary, 1 MHz ramp."""
        for wave, top in ((b"SINe", 25e6), (b"SQUare", 5e6), (b"RAMP", 1e6), (b"PULSe", 5e6), (b"SINC", 5e6), (b"STairUp", 5e6)):
            sim = SimScope()
            sim.feed(b":FUNCtion " + wave)
            sim.feed(b":FUNCtion:FREQuency %.6e" % top)
            self.assertEqual(float(ask(sim, b":FUNCtion:FREQuency?")), top, wave)
            sim.feed(b":FUNCtion:FREQuency %.6e" % (top * 1.001))       # over the top: the old value stays
            self.assertEqual(float(ask(sim, b":FUNCtion:FREQuency?")), top, wave)
            sim.feed(b":FUNCtion:FREQuency 1.000000e-01")
            self.assertEqual(ask(sim, b":FUNCtion:FREQuency?"), b"1.000000e-01\n", wave)
            sim.feed(b":FUNCtion:FREQuency 9.000000e-02")
            self.assertEqual(ask(sim, b":FUNCtion:FREQuency?"), b"1.000000e-01\n", wave)
            self.assertEqual(ask(sim, b":FUNCtion:PERiod?"), b"1.000000e+01\n", wave)       # the period follows

    def test_a_new_waveform_clamps_the_frequency_and_switches_the_output_on(self):
        self.sim.feed(b":CHANnel OFF")
        self.sim.feed(b":FUNCtion SINe")
        self.assertEqual(self.q(b":CHANnel?"), "ON")
        self.sim.feed(b":CHANnel OFF")
        self.sim.feed(b":FUNCtion:FREQuency 2.000000e+07")
        self.sim.feed(b":FUNCtion RAMP")
        self.assertEqual((self.q(b":FUNCtion?"), self.q(b":FUNCtion:FREQuency?"), self.q(b":CHANnel?")),
                         ("RAMP", "1.000000e+06", "ON"))
        self.assertEqual(self.q(b":FUNCtion:PERiod?"), "1.000000e-06")

    def test_period_is_the_other_face_of_frequency(self):
        self.sim.feed(b":FUNCtion:PERiod 2.000000e-03")
        self.assertEqual(self.q(b":FUNCtion:FREQuency?"), "5.000000e+02")
        self.sim.feed(b":FUNCtion:PERiod 1.000000e-09")      # 1 GHz: refused
        self.assertEqual(self.q(b":FUNCtion:PERiod?"), "2.000000e-03")
        self.sim.feed(b":FUNCtion:PERiod 2ms")               # the unit two characters from the end
        self.assertEqual(self.q(b":FUNCtion:PERiod?"), "2.000000e-03")

    def test_amplitude_and_offset_share_the_five_volts_into_high_z(self):
        s = self.sim
        s.feed(b":FUNCtion:AMPLitude 1.000000e+00")
        self.assertEqual((self.q(b":FUNCtion:AMPLitude?"), self.q(b":FUNCtion:HIGHt?"), self.q(b":FUNCtion:LOW?")),
                         ("1.000000e+00", "5.000000e-01", "-5.000000e-01"))
        s.feed(b":FUNCtion:OFFSet 2.000000e+00")             # 1 + 2 x 2 = 5 V: just fits
        self.assertEqual((self.q(b":FUNCtion:OFFSet?"), self.q(b":FUNCtion:HIGHt?"), self.q(b":FUNCtion:LOW?")),
                         ("2.000000e+00", "2.500000e+00", "1.500000e+00"))
        s.feed(b":FUNCtion:OFFSet 2.010000e+00")             # does not: the old value stays
        self.assertEqual(self.q(b":FUNCtion:OFFSet?"), "2.000000e+00")
        s.feed(b":FUNCtion:AMPLitude 1.020000e+00")
        self.assertEqual(self.q(b":FUNCtion:AMPLitude?"), "1.000000e+00")
        s.feed(b":FUNCtion:OFFSet 0.000000e+00")
        s.feed(b":FUNCtion:AMPLitude 5.000000e+00")
        self.assertEqual(self.q(b":FUNCtion:AMPLitude?"), "5.000000e+00")
        s.feed(b":FUNCtion:AMPLitude 5.010000e+00")
        self.assertEqual(self.q(b":FUNCtion:AMPLitude?"), "5.000000e+00")
        s.feed(b":FUNCtion:AMPLitude 2.000000e-02")          # the least into High Z: 20 mV
        self.assertEqual(self.q(b":FUNCtion:AMPLitude?"), "2.000000e-02")
        s.feed(b":FUNCtion:AMPLitude 1.000000e-02")
        self.assertEqual(self.q(b":FUNCtion:AMPLitude?"), "2.000000e-02")
        s.feed(b":FUNCtion:AMPLitude 1.234000e+00")          # 10 mV steps
        self.assertEqual(self.q(b":FUNCtion:AMPLitude?"), "1.230000e+00")

    def test_high_and_low_move_amplitude_and_offset(self):
        s = self.sim
        s.feed(b":FUNCtion:HIGHt 1.500000e+00")
        self.assertEqual((self.q(b":FUNCtion:AMPLitude?"), self.q(b":FUNCtion:OFFSet?")), ("2.000000e+00", "5.000000e-01"))
        s.feed(b":FUNCtion:LOW 5.000000e-01")
        self.assertEqual((self.q(b":FUNCtion:AMPLitude?"), self.q(b":FUNCtion:OFFSet?")), ("1.000000e+00", "1.000000e+00"))
        s.feed(b":FUNCtion:LOW 1.500000e+00")                # low at high: no amplitude left
        self.assertEqual(self.q(b":FUNCtion:LOW?"), "5.000000e-01")
        s.feed(b":FUNCtion:HIGHt 2.600000e+00")              # a peak past 2.5 V
        self.assertEqual(self.q(b":FUNCtion:HIGHt?"), "1.500000e+00")

    def test_the_load_rescales_what_is_shown(self):
        s = self.sim
        s.feed(b":FUNCtion:AMPLitude 2.000000e+00")
        s.feed(b":FUNCtion:OFFSet 5.000000e-01")
        s.feed(b":FUNCtion:LOAD 50")                         # half of it reaches 50 ohm
        self.assertEqual((self.q(b":FUNCtion:LOAD?"), self.q(b":FUNCtion:AMPLitude?"), self.q(b":FUNCtion:OFFSet?"),
                          self.q(b":FUNCtion:HIGHt?"), self.q(b":FUNCtion:LOW?")),
                         ("DEF", "1.000000e+00", "2.500000e-01", "7.500000e-01", "-2.500000e-01"))
        s.feed(b":FUNCtion:AMPLitude 2.500000e+00")          # into 50 ohm no more than 2.5 V in all
        self.assertEqual(self.q(b":FUNCtion:AMPLitude?"), "1.000000e+00")
        s.feed(b":FUNCtion:OFFSet 0.000000e+00")
        s.feed(b":FUNCtion:AMPLitude 2.500000e+00")
        self.assertEqual(self.q(b":FUNCtion:AMPLitude?"), "2.500000e+00")
        s.feed(b":FUNCtion:AMPLitude 1.000000e-02")          # and as little as 10 mV
        self.assertEqual(self.q(b":FUNCtion:AMPLitude?"), "1.000000e-02")
        s.feed(b":FUNCtion:AMPLitude 1.000000e+00")
        s.feed(b":FUNCtion:LOAD 150")
        self.assertEqual((self.q(b":FUNCtion:LOAD?"), self.q(b":FUNCtion:AMPLitude?")), ("150", "1.500000e+00"))
        s.feed(b":FUNCtion:LOAD INF")
        self.assertEqual((self.q(b":FUNCtion:LOAD?"), self.q(b":FUNCtion:AMPLitude?")), ("INF", "2.000000e+00"))
        for bad in (b"0", b"10001", b"-5", b"abc"):
            s.feed(b":FUNCtion:LOAD " + bad)
            self.assertEqual(self.q(b":FUNCtion:LOAD?"), "INF", bad)
        s.feed(b":FUNCtion:LOAD DEF")                        # 50 ohm, and the setter stops before the rescaling
        self.assertEqual((self.q(b":FUNCtion:LOAD?"), self.q(b":FUNCtion:AMPLitude?")), ("DEF", "2.000000e+00"))

    def test_pulse_width_duty_and_edges(self):
        s = self.sim
        s.feed(b":FUNCtion PULSe")
        self.assertEqual((self.q(b":FUNCtion:DTYCycle?"), self.q(b":FUNCtion:WIDTh?")), ("99.900", "9.990000e-04"))   # 500 % clamped
        s.feed(b":FUNCtion:DTYCycle 25.0")
        self.assertEqual((self.q(b":FUNCtion:DTYCycle?"), self.q(b":FUNCtion:WIDTh?")), ("25.000", "2.500000e-04"))
        s.feed(b":FUNCtion:WIDTh 1.000000e-04")
        self.assertEqual(self.q(b":FUNCtion:DTYCycle?"), "10.000")
        s.feed(b":FUNCtion:WIDTh 1.000000e-03")              # the whole period: refused
        self.assertEqual(self.q(b":FUNCtion:WIDTh?"), "1.000000e-04")
        s.feed(b":FUNCtion:WIDTh 3.000000e-08")              # under 40 ns
        self.assertEqual(self.q(b":FUNCtion:WIDTh?"), "1.000000e-04")
        for bad in (b"0.0", b"100.0", b"150.0"):
            s.feed(b":FUNCtion:DTYCycle " + bad)
            self.assertEqual(self.q(b":FUNCtion:DTYCycle?"), "10.000", bad)
        s.feed(b":FUNCtion:FALing 5.000000e-05")             # up to 0.625 x the width
        self.assertEqual(self.q(b":FUNCtion:FALing?"), "5.000000e-05")
        s.feed(b":FUNCtion:FALing 7.000000e-05")
        self.assertEqual(self.q(b":FUNCtion:FALing?"), "5.000000e-05")
        s.feed(b":FUNCtion:FALing 5.000000e-08")             # under period / 10240 = 97.7 ns
        self.assertEqual(self.q(b":FUNCtion:FALing?"), "5.000000e-05")
        s.feed(b":FUNCtion:FREQuency 2.000000e+06")          # from 1 MHz on the duty is 50 %
        self.assertEqual((self.q(b":FUNCtion:DTYCycle?"), self.q(b":FUNCtion:WIDTh?")), ("50.000", "2.500000e-07"))
        s.feed(b":FUNCtion:DTYCycle 25.0")
        self.assertEqual(self.q(b":FUNCtion:DTYCycle?"), "50.000")
        self.assertLessEqual(float(self.q(b":FUNCtion:FALing?")), 0.625 * 2.5e-7 + 1e-12)

    def test_symmetry(self):
        for value, reply in ((b"0.0", "0.0"), (b"100.0", "100.0"), (b"37.5", "37.5"), (b"100.1", "37.5"), (b"-1.0", "37.5")):
            self.sim.feed(b":FUNCtion:SYMMetry " + value)
            self.assertEqual(self.q(b":FUNCtion:SYMMetry?"), reply, value)

    def test_a_bus_test_frame_ends_when_a_setting_is_taken(self):
        """Every accepted change programs the generator anew (dmm_and_generator.md 2.2, 2.3)."""
        self.sim.feed(b":DECode GEN DMX")
        self.assertEqual(self.sim.dec["gen"], "DMX")
        self.sim.feed(b":FUNCtion:FREQuency 1.000000e+09")   # refused: nothing is programmed
        self.assertEqual(self.sim.dec["gen"], "DMX")
        self.sim.feed(b":CHANnel ON")                        # the output switch is no programming either
        self.assertEqual(self.sim.dec["gen"], "DMX")
        self.sim.feed(b":FUNCtion:FREQuency 2.000000e+03")
        self.assertEqual(self.sim.dec["gen"], "OFF")


class RangeSetterInTheTable(helpers.LinkCase):
    """:DMM:RANGe as a setter: its five keywords, nothing else, and only in multimeter mode."""

    def test_accepted_forms(self):
        for word in ("ON", "MV", "V", "MA", "A"):
            self.assertEqual(build_set(":DMM:RANGe", word).data, b":DMM:RANGe " + word.encode())
            self.assertEqual(gate.check(b":DMM:RANGe " + word.encode()), (":DMM:RANGe", "set", word))
        self.assertEqual(build_query(":DMM:RANGe").data, b":DMM:RANGe?")
        self.assertEqual(table.sample_arguments(TABLE[":DMM:RANGe"]), ["ON", "MV", "V", "MA", "A"])

    def test_refused_forms(self):
        for bad in ("on", "On", "mv", "v", "ma", "a", "OFF", "AUTO", "2V", "20V", "200V", "1000V", "750V", "200mV", "200mA", "10A",
                    "2A", "ON ", " ON", "ON 1", "ONN", "M", "", None, 1, True, "V;", "MV\n"):
            with self.assertRaises(BadArgument, msg=repr(bad)):
                build_set(":DMM:RANGe", bad)
        for data in (b":DMM:RANGe on", b":DMM:RANGe 2V", b":DMM:RANGe 200mV", b":DMM:RANGe 10A", b":DMM:RANGe OFF",
                     b":DMM:RANGe ON 1", b":DMM:RANG ON", b":DMM:RANGE ON", b":DMM:RANGe  ON"):
            with self.assertRaises(GateError, msg=repr(data)):
                gate.check(data)

    def test_it_needs_multimeter_mode_and_no_confirmation(self):
        self.assertEqual(build_set(":DMM:RANGe", "ON").requires, (("mode", "DMM"),))
        self.assertFalse(build_set(":DMM:RANGe", "ON").caution)
        link, sim = self.make()
        with self.assertRaises(PreconditionFailed):
            link.set(":DMM:RANGe", "ON").result(helpers.WAIT)
        self.assertNotIn(b":DMM:RANGe ON", sim.received)
        link.set(":MODe", "DMM", confirmed=True).result(helpers.WAIT)
        self.assertEqual(link.set(":DMM:RANGe", "ON").result(helpers.WAIT), "2V")          # sent once, read back
        self.assertEqual(link.set(":DMM:RANGe", "ON").result(helpers.WAIT), "20V")
        self.assertEqual(link.set(":DMM:AUTo", "ON").result(helpers.WAIT), "2V")
        self.assertEqual(link.set(":DMM:RANGe", "MV").result(helpers.WAIT), "200mV")
        self.assertEqual(sim.received[-2:], [b":DMM:RANGe MV", b":DMM:RANGe?"])
        self.assertEqual(sim.crashes, [])

    def test_the_ohm_sign_of_a_range_reply_arrives_as_two_replacement_characters(self):
        """The link reads its lines as ASCII: the two bytes of the ohm sign come out as U+FFFD each."""
        link, sim = self.make()
        link.set(":MODe", "DMM", confirmed=True).result(helpers.WAIT)
        link.set(":DMM:CONFigure", "RESistance").result(helpers.WAIT)
        self.assertEqual(link.query(":DMM:RANGe").result(helpers.WAIT), "20k��")


if __name__ == "__main__":
    unittest.main()
