"""`:DECode? C`, what a build has (fw/decode_ui.c caps_report, step 47; builds from 29350435 on): the parser, the
table and the gate, the simulator, the question at connect, and the app's `features` that asks for a name instead of
a build number - by the scope's own words where it sent them, by the build number where it did not."""
import os
import unittest

import helpers
from helpers import LinkCase

from scopelink import gate, parsers, table
from scopelink.errors import BadArgument
from scopelink.link import Firmware, Identity
from scopelink.parsers import CAPS_BUILD, Caps, ParseError, parse_caps
from scopelink.sim import SimScope

os.environ["SCOPEAPP_FORBID_REAL"] = "1"

# the reply as fw/decode_ui.c caps_report writes it (one line), then `# end`
FIRMWARE = ("# caps build=29350435 model=HDS2202S_LS modes=DMX,UART,LIN,I2C,SPI,CAN,WS2812,IR,Meas,Math,FFT,Mask,Pulse "
            "fft=Hann,Rect,Blackman queries=C,L,M,R,S,T has=strips,lane,plog,themes,sensors,scope,meter,hv,keypad,guard,"
            "glitch,dmxtimes,lowrate,rows\n# end")
OLD_REPORT = ("# proto=DMX status=ok spb=4.00 events=362 lost=0 weak=0 list=short packets=0 hunt=off tries=0 logged=0 "
              "rate=1000000 up=253724 src=CH1 pol=norm warn=0 theme=4 model=HDS2202S_LS build=29344263\n# end")
ALL_HAS = ("strips", "lane", "plog", "themes", "sensors", "scope", "meter", "hv", "keypad", "guard", "glitch", "dmxtimes",
           "lowrate", "rows")


def ident(build=CAPS_BUILD, caps=None, patch=True, firmware=Firmware.PATCHED):
    return Identity("OWON,HDS2202S,SIM00001,V2.5.1", "HDS2202S_LS", firmware, build, patch, False, False, None, caps)


def caps_with(*names, build=CAPS_BUILD):
    return parse_caps(f"# caps build={build} model=HDS2202S_LS modes=DMX fft=Hann queries=C,R has={','.join(names)}\n# end")


class TheParser(unittest.TestCase):
    def test_the_firmware_line(self):
        c = parse_caps(FIRMWARE)
        self.assertIsInstance(c, Caps)
        self.assertEqual((c.build, c.model), (29350435, "HDS2202S_LS"))
        self.assertEqual(c.modes, ("DMX", "UART", "LIN", "I2C", "SPI", "CAN", "WS2812", "IR", "Meas", "Math", "FFT", "Mask",
                                   "Pulse"))                                   # in the order of PROTO
        self.assertEqual(c.fft, ("Hann", "Rect", "Blackman"))                  # in the order of OPT
        self.assertEqual(c.queries, ("C", "L", "M", "R", "S", "T"))
        self.assertEqual(c.has, frozenset(ALL_HAS))
        self.assertIsInstance(c.has, frozenset)
        self.assertTrue(c.ended)
        with self.assertRaises(Exception):                                     # frozen
            c.build = 1

    def test_the_report_of_an_older_build_is_none(self):
        """An older build answers the letter it does not know with its report: no capabilities, the build tells."""
        self.assertIsNone(parse_caps(OLD_REPORT))
        self.assertIsNone(parse_caps(OLD_REPORT.encode("ascii")))
        self.assertIsNone(parse_caps("# safe mode: patch off until power-off build=29350435\n# end"))
        self.assertIsNone(parse_caps(""))
        self.assertIsNone(parse_caps("# capsule"))

    def test_names_it_does_not_know_are_kept_and_missing_words_are_empty(self):
        c = parse_caps("# caps build=29999999 has=rows,teleport\n# end")
        self.assertEqual(c.has, frozenset({"rows", "teleport"}))
        self.assertEqual((c.model, c.modes, c.fft, c.queries), ("", (), (), ()))
        c = parse_caps("# caps model=X")
        self.assertIsNone(c.build)
        self.assertFalse(c.ended)
        self.assertEqual(c.has, frozenset())

    def test_not_text_is_a_parse_error(self):
        for bad in (None, 5, ["# caps"]):
            with self.assertRaises(ParseError):
                parse_caps(bad)

    def test_the_build(self):
        self.assertEqual(CAPS_BUILD, 29350435)


class TableAndGate(unittest.TestCase):
    def test_c_and_r_are_on_the_decode_query_as_m_l_t_s_are(self):
        args = table.TABLE[":DECode"].query_args
        self.assertEqual(args[:6], ("M", "L", "T", "S", "C", "R"))
        self.assertEqual(args[6:], tuple("R " + name for name in table.ROW_LISTS))
        self.assertEqual(table.ROW_LISTS, ("TRIGGER", "CH", "HORIZONTAL", "MEASURE", "ITEMS", "MULTIMETER", "SAVE",
                                           "REFERENCES", "SYSTEM", "ABOUT", "DECODE", "METER"))
        command = table.build_query(":DECode", "C")
        self.assertEqual(command.data, b":DECode? C")
        self.assertEqual(gate.check(command.data), (":DECode", "query", "C"))
        for text in ("R", "R TRIGGER", "R CH", "R REFERENCES", "R METER"):
            command = table.build_query(":DECode", text)
            self.assertEqual(command.data, f":DECode? {text}".encode())
            self.assertEqual(gate.check(command.data), (":DECode", "query", text))
            self.assertLessEqual(len(command.data), gate.MAX_LEN)

    def test_other_spellings_stay_refused(self):
        for text in ("c", "CAPS", "r", "R trigger", "R TRI", "R TRIGGER X", "R  TRIGGER", "R TRIGGER ", "RR TRIGGER",
                     "R 1", "R SERVICE", "R CH1", "C R"):
            with self.assertRaises(BadArgument, msg=text):
                table.build_query(":DECode", text)
            with self.assertRaises(gate.GateError, msg=text):
                gate.check(f":DECode? {text}".encode())

    def test_the_lexical_stage_takes_a_letter_and_one_word_behind_it_and_no_more(self):
        self.assertEqual(gate.lexical(b":DECode? R TRIGGER"), (":DECode", "query", "R TRIGGER"))
        for data in (b":DECode? RR TRIGGER", b":DECode? R TRIGGER METER", b":DECode? R  TRIGGER", b":DECode? R 9",
                     b":DECode? R TRIG1", b":DECode? R TRIGGER ", b":DECode? KEY 9", b":DECode? R KEY 9",
                     b":DECode? R #", b":DECode? R ;"):
            with self.assertRaises(gate.GateError, msg=repr(data)):
                gate.lexical(data)


class TheSimulator(unittest.TestCase):
    def ask(self, sim, text):
        sim.feed(f":DECode? {text}".encode())
        return sim.take().decode("ascii")

    def test_a_build_with_it_answers(self):
        sim = SimScope(build=CAPS_BUILD)
        c = parse_caps(self.ask(sim, "C"))
        self.assertEqual((c.build, c.model), (CAPS_BUILD, "HDS2202S_LS"))
        self.assertEqual(c.modes[-1], "Pulse")
        self.assertEqual(c.fft, ("Hann", "Rect", "Blackman"))
        self.assertEqual(c.queries, ("C", "L", "M", "R", "S", "T"))
        self.assertEqual(c.has, frozenset(ALL_HAS))
        self.assertEqual(sim.crashes, [])
        self.assertEqual(parse_caps(self.ask(sim, "c")), c)                    # the first letter, either case

    def test_its_words_follow_what_the_simulated_build_has(self):
        sim = SimScope(build=CAPS_BUILD + 1000, model="HDS2102S_LS")
        sim.caps_has = tuple(name for name in sim.caps_has if name != "plog")  # a later build without the packet log
        c = parse_caps(self.ask(sim, "C"))
        self.assertEqual((c.build, c.model), (CAPS_BUILD + 1000, "HDS2102S_LS"))
        self.assertNotIn("plog", c.has)
        self.assertIn("rows", c.has)

    def test_the_modbus_mode_from_its_build_on(self):
        """Build 29355032 brought a ninth protocol, Modbus (RTU), between IR and Meas; 29350435..29354666 have caps
        and no Modbus."""
        from scopelink.sim import MODBUS_BUILD
        self.assertEqual(MODBUS_BUILD, 29355032)
        c = parse_caps(self.ask(SimScope(build=MODBUS_BUILD), "C"))
        self.assertEqual(c.modes, ("DMX", "UART", "LIN", "I2C", "SPI", "CAN", "WS2812", "IR", "Modbus", "Meas", "Math", "FFT",
                                   "Mask", "Pulse"))
        self.assertNotIn("Modbus", parse_caps(self.ask(SimScope(build=29354666), "C")).modes)
        sim = SimScope(build=MODBUS_BUILD)
        for word in ("PROTO MODBUS", "PROTO Modbus", "PROTO mod"):
            sim.feed(b":DECode PROTO DMX")
            sim.feed(f":DECode {word}".encode())
            self.assertEqual(sim.dec["proto"], "Modbus", word)
        sim.feed(b":RUNNing STOP")
        sim.feed(b":DECode RUN")
        sim.take()
        sim.feed(b":DECode?")
        report = parsers.parse_decode_report(sim.take().decode("ascii"))
        self.assertEqual(report.proto, "Modbus")
        self.assertIn("Modbus 1 Read Holding Registers CRC OK : 01 03 00 6B 00 03 74 17", report.lines)
        old = SimScope(build=29354666)
        old.feed(b":DECode PROTO UART")
        old.feed(b":DECode PROTO MODBUS")
        self.assertEqual(old.dec["proto"], "UART")                              # an older build stays in its mode
        self.assertEqual(sim.crashes + old.crashes, [])

    def test_modbus_is_a_word_of_the_table(self):
        command = table.build_set(":DECode", "PROTO Modbus")
        self.assertEqual(gate.check(command.data), (":DECode", "set", "PROTO Modbus"))
        words = table.DecodeArg.SECOND["PROTO"]
        self.assertEqual(words.index("Modbus"), words.index("IR") + 1)          # in the scope's order

    def test_the_flash_read_is_for_the_app_s_own_backup_only(self):
        """`:MEMory? F <start> <count>` (29354375, read only): the gate takes it in the one form build_flash_read makes
        (tests/test_flash.py), but build_query - the typed line's, the bridge's and Link.query's way - never makes it."""
        self.assertEqual(gate.check(table.build_flash_read(0, 100).data), (":MEMory", "query", "F 0 100"))
        for data in (b":MEMory? F", b":MEMory? F 0", b":MEMory? W 0 100"):
            with self.assertRaises(gate.GateError, msg=repr(data)):
                gate.check(data)
        for text in ("F", "F 0 100"):
            with self.assertRaises(BadArgument):
                table.build_query(":MEMory", text)

    def test_an_older_build_answers_with_its_report(self):
        sim = SimScope(build=CAPS_BUILD - 1)
        reply = self.ask(sim, "C")
        self.assertTrue(reply.startswith("# proto="), reply)
        self.assertIsNone(parse_caps(reply))
        self.assertTrue(self.ask(sim, "R TRIGGER").startswith("# proto="))

    def test_safe_mode_and_stock(self):
        safe = SimScope(firmware="safe", build=CAPS_BUILD)
        self.assertTrue(self.ask(safe, "C").startswith("# safe mode"))
        stock = SimScope(firmware="stock", build=None)
        self.assertEqual(self.ask(stock, "C"), "")


class AtConnect(LinkCase):
    def asked(self, sim):
        return [p for p in sim.received if p == b":DECode? C"]

    def test_a_build_with_it_is_asked_once(self):
        link, sim = self.make(SimScope(build=CAPS_BUILD))
        ident_ = link.identity
        self.assertIsNotNone(ident_.caps)
        self.assertEqual(ident_.caps.build, CAPS_BUILD)
        self.assertIn("rows", ident_.caps.has)
        self.assertEqual(self.asked(sim), [b":DECode? C"])
        self.assertEqual(sim.received[:4], [b"*IDN?", b":MODel?", b":DECode?", b":DECode? C"])

    def test_an_older_build_is_not_asked_and_its_traffic_is_as_before(self):
        for build in (CAPS_BUILD - 1, 29185394, 28771234, None):
            link, sim = self.make(SimScope(build=build))
            self.assertIsNone(link.identity.caps, build)
            self.assertEqual(self.asked(sim), [], build)
            self.assertEqual(sim.received, [b"*IDN?", b":MODel?", b":DECode?"], build)
            link.close()

    def test_safe_mode_stock_and_a_refused_build_are_not_asked(self):
        for sim, options in ((SimScope(firmware="safe", build=CAPS_BUILD), {}), (SimScope(firmware="stock", build=None), {}),
                             (SimScope(build=CAPS_BUILD), {"accept_build": lambda build: False})):
            link, sim = self.make(sim, **options)
            self.assertIsNone(link.identity.caps)
            self.assertEqual(self.asked(sim), [])
            link.close()

    def test_no_answer_to_it_leaves_the_build_to_tell(self):
        sim = SimScope(build=CAPS_BUILD)
        original = sim._decode_query

        def silent_for_c():
            if sim._query_text[:1].lower() == "c":
                return None                                                    # a build that says nothing to C
            return original()
        sim._decode_query = silent_for_c
        sim._root = sim._tree()
        link, sim = self.make(sim)
        self.assertEqual(link.state.value, "connected")
        self.assertIsNone(link.identity.caps)
        self.assertEqual(link.identity.build, CAPS_BUILD)


class Features(unittest.TestCase):
    """scopeapp.features: has(identity, name), by the scope's words, else by the build that brought it."""

    def setUp(self):
        from scopeapp import features
        self.f = features

    def test_the_names_and_the_builds_that_brought_them(self):
        from scopeapp import meterread, scopelog, scopethemes
        from scopelink import sensors
        from scopelink.sim import STRIPS_BUILD
        self.assertEqual(self.f.SINCE, {"strips": STRIPS_BUILD, "meter": meterread.COMBINED_BUILD, "plog": scopelog.LOG_BUILD,
                                        "themes": scopethemes.THEME_BUILD, "sensors": sensors.SENSOR_BUILD,
                                        "scope": sensors.SCOPE_BUILD, "rows": CAPS_BUILD, "flash": table.FLASH_BUILD})

    def test_by_the_scopes_own_words(self):
        caps = caps_with("plog", "rows")
        f = self.f.of(ident(caps=caps))
        self.assertEqual(f.source, "caps")
        self.assertEqual(f.names, frozenset({"plog", "rows"}))
        self.assertTrue(f.has("plog"))
        self.assertFalse(f.has("themes"))                                      # the build number would say yes: the words win
        self.assertTrue(self.f.has(ident(caps=caps), "rows"))
        self.assertTrue(self.f.has(ident(caps=caps_with("teleport")), "teleport"))      # a name of a later build

    def test_by_the_build_where_the_scope_said_nothing(self):
        f = self.f.of(ident(build=29185394))
        self.assertEqual(f.source, "build")
        self.assertEqual(f.names, frozenset({"strips", "meter", "plog", "themes"}))
        self.assertFalse(f.has("sensors"))
        self.assertFalse(f.has("rows"))
        self.assertFalse(f.has("hv"))                                          # no build known for it: not claimed
        self.assertTrue(self.f.of(ident(build=CAPS_BUILD)).has("rows"))        # a build with it whose answer did not come
        self.assertEqual(self.f.of(ident(build=28892151)).names, frozenset({"strips"}))
        self.assertEqual(self.f.of(ident(build=28892150)).names, frozenset())

    def test_the_modes_from_the_scopes_words_else_from_the_build(self):
        caps = parse_caps(FIRMWARE.replace("IR,Meas", "IR,Modbus,Meas"))
        self.assertEqual(self.f.of(ident(caps=caps)).modes[7:10], ("IR", "Modbus", "Meas"))
        self.assertEqual(self.f.of(ident(caps=caps_with("rows"))).modes, ("DMX",))           # as the scope says
        base = ("DMX", "UART", "LIN", "I2C", "SPI", "CAN", "WS2812", "IR", "Meas", "Math", "FFT", "Mask")
        self.assertEqual(self.f.of(ident(build=28921839)).modes, base)
        self.assertEqual(self.f.of(ident(build=29185394)).modes, base + ("Pulse",))
        self.assertEqual(self.f.of(ident(build=29355032)).modes, base[:8] + ("Modbus",) + base[8:] + ("Pulse",))
        self.assertEqual(self.f.of(None).modes, ())

    def test_nothing_without_the_patch_in_use(self):
        for identity in (None, ident(patch=False), ident(caps=caps_with("rows"), patch=False), ident(build=None),
                         ident(build=True), ident(build="29350435"), ident(Firmware.STOCK, patch=False)):
            f = self.f.of(identity)
            self.assertEqual(f.names, frozenset(), identity)
            self.assertFalse(self.f.has(identity, "rows"))
        self.assertEqual(self.f.of(None).source, "")

    def test_a_plain_object_with_patch_and_build_is_enough(self):
        class Old:
            patch, build = True, 28915367
        self.assertTrue(self.f.has(Old(), "plog"))
        self.assertFalse(self.f.has(Old(), "themes"))


class TheClient(unittest.TestCase):
    """ScopeClient.features: what the app asks, `client.features.has("plog")`."""

    def make(self, build):
        import app_helpers as ah
        from scopeapp import simbench

        class Case(ah.AppCase):
            def runTest(self):
                pass
        case = Case()
        self.addCleanup(case.doCleanups)
        return case.make_client(simbench.BenchSim(realistic=False, build=build))

    def test_from_the_scopes_words(self):
        client, sim = self.make(CAPS_BUILD)
        self.assertEqual(client.features.source, "caps")
        self.assertTrue(client.features.has("rows"))
        self.assertTrue(client.features.has("hv"))                             # named by the scope, no build known here

    def test_from_the_build_number(self):
        client, sim = self.make(29185394)
        self.assertEqual(client.features.source, "build")
        self.assertTrue(client.features.has("themes"))
        self.assertFalse(client.features.has("rows"))
        client.close()
        import app_helpers as ah
        ah.pump(lambda: client.state == "closed", "closed")
        self.assertFalse(client.features.has("themes"))                        # nothing while not connected


class TheGatesThatWereBuildNumbers(unittest.TestCase):
    """Each gate of the app that compared a build number now asks for a name: with the scope's words where it sent
    them, and as before where it did not."""

    def test_the_multimeter_line(self):
        from scopeapp import meterread as mr
        self.assertTrue(mr.has_combined(ident(build=mr.COMBINED_BUILD)))               # as before
        self.assertFalse(mr.has_combined(ident(build=mr.COMBINED_BUILD - 1)))
        self.assertTrue(mr.has_combined(ident(caps=caps_with("meter"))))
        self.assertFalse(mr.has_combined(ident(caps=caps_with("plog", "rows"))))       # the scope says it has none

    def test_the_packet_log(self):
        from scopeapp import scopelog
        self.assertTrue(scopelog.has_log(ident(build=scopelog.LOG_BUILD)))
        self.assertFalse(scopelog.has_log(ident(build=scopelog.LOG_BUILD - 1)))
        self.assertTrue(scopelog.has_log(ident(caps=caps_with("plog"))))
        self.assertFalse(scopelog.has_log(ident(caps=caps_with("meter"))))

    def test_the_themes(self):
        from scopeapp import scopethemes as st
        self.assertTrue(st.has_themes(ident(build=st.THEME_BUILD)))
        self.assertFalse(st.has_themes(ident(build=st.THEME_BUILD - 1)))
        self.assertTrue(st.has_themes(ident(caps=caps_with("themes"))))
        self.assertFalse(st.has_themes(ident(caps=caps_with("rows"))))

    def test_the_sensors(self):
        import app_helpers as ah  # noqa: F401  (Qt without a screen)
        from scopeapp.sensors import Sensors
        from scopelink import sensors as sm

        class Client:
            connected = True
            patch = True

            def __init__(self, identity):
                self.identity = identity
        for identity, fine in ((ident(build=sm.SENSOR_BUILD), True), (ident(build=sm.SENSOR_BUILD - 1), False),
                               (ident(caps=caps_with("sensors")), True), (ident(caps=caps_with("meter", "rows")), False)):
            why = Sensors(Client(identity)).why_not()
            self.assertEqual(why == "", fine, (identity.build, identity.caps, why))
        why = Sensors(Client(ident(build=sm.SENSOR_BUILD - 1))).why_not()
        self.assertIn(str(sm.SENSOR_BUILD), why)                                # the words of before for an older build
        why = Sensors(Client(ident(caps=caps_with("meter")))).why_not()
        self.assertIn("sensors", why)


if __name__ == "__main__":
    unittest.main()
