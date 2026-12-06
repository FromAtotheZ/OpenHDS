"""`:DECode? R <list>`, the rows of the scope's list menus as it shows them (fw/decode_ui.c rows_report, step 47;
builds from 29350435 on): the parser, the simulator's lists (TRIGGER, CH, HORIZONTAL, DECODE and METER follow its
settings; the others are fixed), and the link-level helper that reads one list or all of them."""
import copy
import unittest

from helpers import LinkCase

from scopelink import menus, table
from scopelink.parsers import CAPS_BUILD, MenuRow, MenuRows, ParseError, parse_list_names, parse_rows
from scopelink.sim import SimScope, _si3

FIRMWARE = ("# rows list=TRIGGER n=7 title=TRIGGER\n0|Level|0.00pV\n1|Set level to 50 %|>\n2|Source|CH1\n3|Slope|Rising\n"
            "4|Sweep|Auto\n5|Coupling|DC\n6|Force trigger|>|grey\n# end")
LISTS = ("TRIGGER", "CH", "HORIZONTAL", "MEASURE", "ITEMS", "MULTIMETER", "SAVE", "REFERENCES", "SYSTEM", "ABOUT", "DECODE",
         "METER")


class TheParser(unittest.TestCase):
    def test_the_firmware_example(self):
        r = parse_rows(FIRMWARE)
        self.assertIsInstance(r, MenuRows)
        self.assertEqual((r.name, r.ch, r.title), ("TRIGGER", None, "TRIGGER"))
        self.assertEqual(len(r.rows), 7)
        self.assertEqual(r.rows[0], MenuRow(0, "Level", "0.00pV", False))
        self.assertEqual(r.rows[1], MenuRow(1, "Set level to 50 %", ">", False))
        self.assertEqual(r.rows[6], MenuRow(6, "Force trigger", ">", True))
        self.assertEqual(r.value("Sweep"), "Auto")
        self.assertIsNone(r.value("Nothing"))

    def test_a_channel_list_a_title_with_blanks_and_indented_rows(self):
        text = ("# rows list=ITEMS n=3 ch=2 title=ITEMS CH2\n0|Frequency|on\n1|  Type|K\n2|Period|off|grey\n# end\n")
        r = parse_rows(text)
        self.assertEqual((r.name, r.ch, r.title), ("ITEMS", 2, "ITEMS CH2"))
        self.assertEqual(r.rows[1].label, "  Type")                          # the two blanks are kept
        self.assertEqual([row.grey for row in r.rows], [False, False, True])
        self.assertEqual(parse_rows(text.replace("\n", "\r\n").encode("ascii")), r)
        r = parse_rows("# rows list=METER n=1 title=METER\n0|Range|\n# end")
        self.assertEqual(r.rows[0].value, "")                                 # an empty value

    def test_what_is_no_rows_reply(self):
        for text in ("# lists TRIGGER CH HORIZONTAL\n# end",                  # an unknown list, or none named
                     "# proto=DMX status=ok build=29344263\n# end",            # an older build's report
                     "# safe mode: patch off until power-off build=29350435\n# end", "",
                     "# rows list=TRIGGER n=2 title=TRIGGER\n0|Level|1V\n1|Source|CH1",                 # no `# end`
                     "# rows list=TRIGGER n=3 title=TRIGGER\n0|Level|1V\n1|Source|CH1\n# end",          # n is 3
                     "# rows list=TRIGGER n=2 title=TRIGGER\n0|Level|1V\n2|Source|CH1\n# end",          # row 2 for 1
                     "# rows list=TRIGGER n=1 title=TRIGGER\n0|Level\n# end",                           # no value
                     "# rows list=TRIGGER n=1 title=TRIGGER\n0|Level|1V|dim\n# end",                    # not grey
                     "# rows list=TRIGGER n=1 title=TRIGGER\n0|Level|1V|grey|x\n# end",
                     "# rows list=TRIGGER title=TRIGGER\n# end", "# rows list=CH n=0 ch=3 title=CH3\n# end"):
            with self.assertRaises(ParseError, msg=text):
                parse_rows(text)
        for bad in (None, 7):
            with self.assertRaises(ParseError):
                parse_rows(bad)

    def test_the_names_of_the_lists(self):
        self.assertEqual(parse_list_names("# lists " + " ".join(LISTS) + "\n# end"), LISTS)
        self.assertIsNone(parse_list_names(FIRMWARE))
        self.assertIsNone(parse_list_names("# proto=DMX build=1\n# end"))


class TheSimulator(unittest.TestCase):
    def setUp(self):
        self.sim = SimScope(build=CAPS_BUILD)

    def send(self, *commands):
        for command in commands:
            self.sim.feed(command.encode("ascii"))
            self.sim.take()
        self.assertEqual(self.sim.statuses, [], commands)

    def text(self, arg):
        self.sim.feed(f":DECode? {arg}".encode("ascii"))
        return self.sim.take().decode("ascii")

    def rows(self, name):
        r = parse_rows(self.text("R " + name))
        self.assertEqual(r.name, name)
        return r

    def values(self, name):
        return {row.label: (row.value, row.grey) for row in self.rows(name).rows}

    def test_the_names_without_a_list_or_with_one_not_offered(self):
        for arg in ("R", "R T", "R XY", "R SERVICE", "R 12", "R  ", "r"):
            self.assertEqual(parse_list_names(self.text(arg)), LISTS, arg)

    def test_every_list_answers_whole(self):
        for name in LISTS:
            r = self.rows(name)
            self.assertGreater(len(r.rows), 0, name)
            self.assertTrue(r.title, name)
            self.assertEqual(r.ch is not None, name in ("CH", "ITEMS"), name)
            self.assertTrue(all(len(row.label) + len(row.value) < 60 for row in r.rows), name)
        self.assertEqual((self.sim.crashes, self.sim.rejected, self.sim.statuses), ([], [], []))

    def test_the_first_three_letters_count_and_ch_two(self):
        for arg, name in (("R tri", "TRIGGER"), ("R TRIGGERS", "TRIGGER"), ("R ch", "CH"), ("R CHANNEL", "CH"),
                          ("R HOR", "HORIZONTAL"), ("R MEA", "MEASURE"), ("R MUL", "MULTIMETER"), ("R MET", "METER"),
                          ("R  dec", "DECODE"), ("RITE", "ITEMS")):
            self.assertEqual(parse_rows(self.text(arg)).name, name, arg)
        self.assertEqual(parse_list_names(self.text("Rows ITEMS")), LISTS)     # the word right behind the R counts

    def test_reading_changes_nothing(self):
        before = copy.deepcopy((self.sim.s, self.sim.dec, self.sim.sensor, self.sim.meter.d))
        for name in LISTS:
            self.rows(name)
        self.assertEqual(copy.deepcopy((self.sim.s, self.sim.dec, self.sim.sensor, self.sim.meter.d)), before)

    def test_an_older_build_answers_with_its_report(self):
        sim = SimScope(build=CAPS_BUILD - 1)
        sim.feed(b":DECode? R TRIGGER")
        self.assertTrue(sim.take().decode("ascii").startswith("# proto="))

    # ---- the lists that follow the simulated scope ----

    def test_trigger(self):
        v = self.values("TRIGGER")
        self.assertEqual(list(v), ["Level", "Set level to 50 %", "Source", "Slope", "Sweep", "Coupling", "Force trigger"])
        self.assertEqual((v["Source"], v["Slope"], v["Sweep"], v["Coupling"], v["Force trigger"]),
                         (("CH1", False), ("Rising", False), ("Auto", False), ("DC", False), (">", False)))
        self.send(":TRIGger:SOURce CH2", ":TRIGger:EDGe FALL", ":TRIGger:SWEep NORMal", ":TRIGger:COUPling AC",
                  ":TRIGger:EDGe:LEVel 0.5V", ":RUNNing STOP")
        v = self.values("TRIGGER")
        self.assertEqual((v["Source"], v["Slope"], v["Sweep"], v["Coupling"]),
                         (("CH2", False), ("Falling", False), ("Normal", False), ("AC", False)))
        self.assertEqual(v["Level"], (_si3(self.sim._level_volts(), "V"), False))
        self.assertNotEqual(v["Level"][0], "0.00pV")
        self.assertEqual(v["Force trigger"], (">", True))                     # the stock routine acts only while running

    def test_channel(self):
        r = self.rows("CH")
        self.assertEqual((r.ch, r.title), (1, "CH1"))
        v = {row.label: (row.value, row.grey) for row in r.rows}
        self.assertEqual(list(v), ["V/div", "Position", "Position to 0", "Coupling", "Probe unit", "Probe ratio", "User ratio",
                                   "User digit", "Bandwidth limit", "Channel"])
        self.assertEqual((v["Coupling"], v["Probe ratio"], v["Channel"], v["Bandwidth limit"], v["Position"]),
                         (("DC", False), ("10X", False), ("on", False), ("Full", False), ("0.00 div", False)))
        self.assertEqual(v["User ratio"], ("-", True))
        self.send(":CH1:COUPling AC", ":CH1:PROBe 1X", ":CH1:BANDwidth ON", ":CH1:OFFSet -1.00", ":CH1:DISPlay OFF")
        v = self.values("CH")
        self.assertEqual((v["Coupling"], v["Probe ratio"], v["Bandwidth limit"], v["Channel"]),
                         (("AC", False), ("1X", False), ("20MHz", False), ("off", False)))
        self.assertEqual(v["Position"], ("-1.00 div", True))                   # a channel that is off: greyed
        self.assertTrue(v["V/div"][1])
        self.sim.sel_ch = 1                                                    # the scope's CH key chose channel 2
        r = self.rows("CH")
        self.assertEqual((r.ch, r.title, r.value("Coupling"), r.value("Channel")), (2, "CH2", "DC", "on"))
        self.assertEqual(self.rows("ITEMS").ch, 1)                             # Items follow the measurements' source
        self.sim.items_ch = 1
        r = self.rows("ITEMS")
        self.assertEqual((r.ch, r.title), (2, "ITEMS CH2"))

    def test_horizontal(self):
        v = self.values("HORIZONTAL")
        self.assertEqual(list(v), ["Timebase", "Position", "Position to centre", "Acquire", "Memory depth", "XY mode",
                                   "Refresh rate", "Counter"])
        self.assertEqual((v["Acquire"], v["Memory depth"], v["XY mode"], v["Refresh rate"], v["Counter"]),
                         (("Sample", False), ("4K", False), ("off", False), ("High", False), ("off", False)))
        self.send(":HORizontal:SCALe 2.0ms", ":ACQuire:MODe PEAK", ":ACQuire:DEPMem 8K", ":HORizontal:REFResh LOW",
                  ":RUNNing STOP")
        v = self.values("HORIZONTAL")
        self.assertEqual((v["Timebase"], v["Acquire"], v["Refresh rate"]), (("2.0ms", False), ("Peak detect", False),
                                                                            ("Low", False)))
        self.assertEqual(v["Memory depth"], ("8K", True))                     # the stock refuses a change while stopped

    def test_decode(self):
        v = self.values("DECODE")
        self.assertEqual(list(v)[:9], ["Mode", "Source", "Baud", "Format", "Stop on", "View", "Result text", "Log to file",
                                       "Serial out"])
        self.assertEqual((v["Mode"], v["Source"], v["Baud"], v["Format"], v["Stop on"], v["Log to file"]),
                         (("DMX", False), ("CH1", False), ("Auto", False), ("8N1", False), ("Any", False), ("off", False)))
        self.send(":DECode PROTO UART", ":DECode BAUD 9600", ":DECode CH2", ":DECode FORMAT 8E1I", ":DECode FILTER NACK",
                  ":DECode LOG ON")
        v = self.values("DECODE")
        self.assertEqual((v["Mode"], v["Source"], v["Baud"], v["Format"], v["Stop on"], v["Log to file"]),
                         (("UART", False), ("CH2", False), ("9600", False), ("8E1 inv", False), ("NACK", False), ("on", False)))
        self.send(":DECode PROTO FFT", ":DECode OPT 2")
        r = self.rows("DECODE")
        self.assertEqual(r.rows[3].label, "Option")                           # an analysis mode: the Format row's option
        self.assertEqual((r.value("Option"), r.value("Baud")), ("Blackman", "-"))

    def test_meter(self):
        v = self.values("METER")
        self.assertEqual(list(v)[:3], ["Reset statistics", "Sensor", "Limit alarm"])
        self.assertEqual((v["Sensor"], v["Limit alarm"]), (("Off", False), ("Off", False)))
        self.assertFalse([label for label in v if label.startswith("  ")])    # no sensor, no alarm: no rows under them
        self.send(":DECode SENsor TC", ":DECode SENsor TYPE J", ":DECode SENsor ALARM ABOVE", ":DECode SENsor HI 130")
        r = self.rows("METER")
        labels = [row.label for row in r.rows]
        self.assertEqual(r.value("Sensor"), "Thermocouple")
        self.assertEqual(r.value("Limit alarm"), "Above")
        self.assertIn("  Type", labels)                                       # indented: two blanks
        self.assertEqual(r.rows[labels.index("  Type")].value, "J")
        self.assertIn("  High", labels)
        self.assertTrue(r.rows[labels.index("  High")].value.startswith("130"))
        self.assertNotIn("  Low", labels)                                     # Above has no low limit
        self.assertLess(labels.index("  Type"), labels.index("Limit alarm"))  # each one's rows under it


class TheLinkHelper(LinkCase):
    def test_one_list(self):
        link, sim = self.make(SimScope(build=CAPS_BUILD))
        start = len(sim.received)
        r = menus.read_rows(link, "TRIGGER")
        self.assertEqual((r.name, r.title, r.value("Source")), ("TRIGGER", "TRIGGER", "CH1"))
        self.assertEqual(sim.received[start:], [b":DECode? R TRIGGER"])

    def test_all_lists_one_query_each_and_nothing_else(self):
        link, sim = self.make(SimScope(build=CAPS_BUILD))
        start = len(sim.received)
        found = menus.read_all_rows(link)
        self.assertEqual(tuple(found), LISTS)
        self.assertEqual(tuple(found), menus.LISTS)
        self.assertEqual(menus.LISTS, table.ROW_LISTS)
        self.assertEqual(sim.received[start:], [f":DECode? R {name}".encode("ascii") for name in LISTS])
        self.assertEqual(found["CH"].ch, 1)

    def test_a_name_not_on_the_list_is_not_sent(self):
        link, sim = self.make(SimScope(build=CAPS_BUILD))
        start = len(sim.received)
        for name in ("SERVICE", "trigger", "TRI", "", "CH1"):
            with self.assertRaises(Exception, msg=name):
                menus.read_rows(link, name)
        self.assertEqual(sim.received[start:], [])

    def test_an_older_build_gives_a_parse_error(self):
        link, sim = self.make(SimScope(build=CAPS_BUILD - 1))
        with self.assertRaises(ParseError):
            menus.read_rows(link, "TRIGGER")


if __name__ == "__main__":
    unittest.main()
