"""The command table: only safe (path, direction) pairs, checked against scpi.md section 1.7."""
import os
import re
import unittest

import helpers
from scopelink import table
from scopelink.errors import BadArgument, NotAllowed, UnknownCommand
from scopelink.table import TABLE, Reply, build_query, build_set

# ---- scpi.md section 1.7, transcribed (the test below compares this with the file itself) ----
NO_SETTER = [
    ":CH1", ":CH2", ":HORizontal", ":ACQuire", ":DATa", ":DATa:WAVe", ":DATa:WAVe:SCReen…", ":TRIGger",
    ":TRIGger:STATus", ":TRIGger:SINGle",
    ":MEASurement", ":MEASurement:CH1", ":MEASurement:CH2", ":MEASurement:CHx:<item>",
    ":MODel", ":SHUTdown", ":DISPlay", ":DMM:MEAS", ":PRACTISE:KEY", ":PRACTISE:CRC", ":PRACTISE:TXT", ":DOWNload",
    ":DOWNload:STARt",
]
NO_QUERY_NAMED = [
    ":SERial", ":AUToseton", ":Selfcorrec", ":SECurity", ":AUTocalibration", ":VIDEO", ":VOLFULL",
    ":PRACTISE:KEYSET", ":PRACTISE:ADCTest", ":DOWNload:TXT",
]
# "all the branches above": the no-setter nodes for which section 3 shows no query handler either
BRANCHES = [
    ":CH1", ":CH2", ":HORizontal", ":ACQuire", ":DATa", ":DATa:WAVe", ":TRIGger", ":TRIGger:SINGle",
    ":MEASurement", ":MEASurement:CH1", ":MEASurement:CH2", ":SHUTdown", ":DISPlay", ":DOWNload",
]


def _matches(pattern, path):
    """One list item of section 1.7 against a table path."""
    if pattern.endswith("…"):                                  # "all of :DATa:WAVe:SCReen…"
        return path == pattern[:-1] or path.startswith(pattern[:-1] + ":")
    if pattern == ":MEASurement:CHx:<item>":                    # "every :MEASurement:CHx:<item>"
        return re.fullmatch(r":MEASurement:CH[12]:[A-Za-z]+", path) is not None
    return path == pattern


def _listed(patterns, path):
    return any(_matches(p, path) for p in patterns)


class ScpiMdLists(unittest.TestCase):
    def test_transcription_matches_the_file(self):
        if not os.path.exists(helpers.SCPI_MD):
            self.skipTest("analysis/device/scpi.md not found; the transcribed lists are still checked")
        with open(helpers.SCPI_MD, encoding="utf-8") as f:
            text = f.read()
        setter = text.split("Nodes with **no setter**", 1)[1].split("Nodes with **no query**", 1)[0]
        query = text.split("Nodes with **no query**", 1)[1].split("\n---", 1)[0]
        self.assertEqual(sorted(re.findall(r"`(:[^`]+)`", setter)), sorted(NO_SETTER))    # node names start with ':'
        self.assertIn("all the branches above", query)
        self.assertEqual(sorted(re.findall(r"`(:[^`]+)`", query)), sorted(NO_QUERY_NAMED))

    def test_no_set_allowed_on_a_node_without_setter(self):
        for path, e in TABLE.items():
            if _listed(NO_SETTER, path):
                self.assertFalse(e.can_set, path)
                with self.assertRaises(NotAllowed):
                    build_set(path, "1")

    def test_no_query_allowed_on_a_node_without_query(self):
        for path, e in TABLE.items():
            if _listed(NO_QUERY_NAMED + BRANCHES, path):
                self.assertFalse(e.can_query, path)
                with self.assertRaises(NotAllowed):
                    build_query(path)

    def test_no_branch_node_is_in_the_table(self):
        for b in BRANCHES:
            self.assertNotIn(b, TABLE)

    def test_the_lists_are_not_vacuous(self):
        """The table really holds query-only and set-only nodes, so the two tests above bite."""
        for path in (":TRIGger:STATus", ":MODel", ":DMM:MEAS", ":DATa:WAVe:SCReen:CH1", ":DATa:WAVe:SCReen:HEAD",
                     ":MEASurement:CH1:FREQuency", ":MEASurement:CH2:NWIDth"):
            self.assertTrue(TABLE[path].can_query and not TABLE[path].can_set, path)
        for path in (":AUToseton", ":PRACTISE:KEYSET"):
            self.assertTrue(TABLE[path].can_set and not TABLE[path].can_query, path)

    def test_nothing_from_the_do_not_send_list(self):
        for path in TABLE:
            root = path.split(":")[1] if path.startswith(":") else path
            self.assertNotIn(root, ("DOWNload", "Selfcorrec", "SECurity", "AUTocalibration", "VIDEO", "VOLFULL",
                                    "SERial", "INTernal"), path)
        for path in (":PRACTISE", ":PRACTISE:DMMCAL", ":PRACTISE:ADCTest", ":PRACTISE:CRC", ":PRACTISE:TXT",
                     ":PRACTISE:BEEP", "end", "*ODN"):
            self.assertNotIn(path, TABLE)


class Coverage(unittest.TestCase):
    def test_first_version_commands_are_present(self):
        both = [":CH1:DISPlay", ":CH1:COUPling", ":CH1:SCALe", ":CH1:OFFSet", ":CH1:PROBe", ":CH2:DISPlay", ":CH2:SCALe",
                ":HORizontal:SCALe", ":HORizontal:OFFSet", ":TRIGger:SOURce", ":TRIGger:EDGe", ":TRIGger:EDGe:LEVel",
                ":TRIGger:SWEep", ":ACQuire:MODe", ":ACQuire:DEPMem", ":RUNNing", ":DECode", ":MEMory"]
        for path in both:
            self.assertTrue(TABLE[path].can_set and TABLE[path].can_query, path)
        for path in ("*IDN", ":MODel", ":TRIGger:STATus", ":SNAP", ":DATa:WAVe:SCReen:HEAD",
                     ":DATa:WAVe:SCReen:CH1", ":DATa:WAVe:SCReen:CH2"):
            self.assertTrue(TABLE[path].can_query and not TABLE[path].can_set, path)

    def test_all_twelve_measurements_on_both_channels(self):
        items = ("FREQuency PERiod VAMP MIN MAX PKPK AVERage RMS RTime FTime PWIDth NWIDth").split()
        for ch in (1, 2):
            for item in items:
                self.assertIn(f":MEASurement:CH{ch}:{item}", TABLE)

    def test_reply_kinds_and_lengths(self):
        self.assertEqual(TABLE[":DATa:WAVe:SCReen:CH1"].reply, Reply.FRAMED)
        self.assertEqual(TABLE[":DATa:WAVe:SCReen:CH1"].lengths, (300, 600))
        self.assertEqual(TABLE[":DATa:WAVe:SCReen:HEAD"].max_len, 650)
        self.assertEqual(TABLE[":SNAP"].lengths, (153600,))
        self.assertEqual(TABLE[":SNAP"].timeout, 10.0)
        self.assertEqual(TABLE[":MEMory"].lengths, (0, 4000, 8000, 16000))       # 16000: both channels at 8K
        self.assertEqual(TABLE[":DECode"].reply, Reply.TEXT)
        self.assertEqual(TABLE[":CH1:SCALe"].reply, Reply.LINE)
        self.assertEqual(TABLE[":CH1:SCALe"].timeout, 1.0)
        for path, e in TABLE.items():
            self.assertGreater(e.timeout, 0, path)
            if e.reply is Reply.FRAMED:
                self.assertTrue(e.lengths or e.max_len, path)
            if not e.can_query:
                self.assertIs(e.reply, Reply.NONE, path)

    def test_patch_commands_need_the_patch(self):
        self.assertEqual(TABLE[":MEMory"].needs, table.PATCH)
        self.assertEqual(build_set(":DECode", "RUN").needs, table.PATCH)
        self.assertEqual(build_set(":DECode", "UPDATE").needs, table.PATCH_OR_SAFE)
        self.assertEqual(build_set(":DECode", "REBOOT").needs, table.PATCH_OR_SAFE)
        self.assertEqual(build_query(":SNAP").needs, table.PATCH_OR_SAFE)
        self.assertEqual(build_query(":CH1:SCALe").needs, table.ANY)


class WireForm(unittest.TestCase):
    def test_query_and_set_bytes(self):
        self.assertEqual(build_query(":CH1:SCALe").data, b":CH1:SCALe?")
        self.assertEqual(build_query("*IDN").data, b"*IDN?")
        self.assertEqual(build_query(":DATa:WAVe:SCReen:HEAD").data, b":DATa:WAVe:SCReen:HEAD?")
        self.assertEqual(build_set(":CH1:COUPling", "DC").data, b":CH1:COUPling DC")
        self.assertEqual(build_set("*RST").data, b"*RST")

    def test_setters_without_a_real_argument_get_the_dummy(self):
        self.assertEqual(build_set(":AUToseton").data, b":AUToseton 1")
        with self.assertRaises(BadArgument):
            build_set(":CH1:COUPling")                      # no default there

    def test_path_must_be_the_exact_canonical_spelling(self):
        for bad in (":ch1:scale", ":CH1:SCALE", ":CH1:SCAL", "CH1:SCALe", ":CH1:SCALe?", ":CH1:SCALe ", ":CH3:SCALe",
                    ":MEAS", ":MEASurement", "", ":", "*idn", "*IDN?", None, 5, b":CH1:SCALe"):
            with self.assertRaises(UnknownCommand, msg=repr(bad)):
                build_query(bad)
            with self.assertRaises(UnknownCommand, msg=repr(bad)):
                build_set(bad, "1")

    def test_direction(self):
        with self.assertRaises(NotAllowed):
            build_query(":AUToseton")
        with self.assertRaises(NotAllowed):
            build_set(":MODel", "X")
        with self.assertRaises(NotAllowed):
            build_set("*IDN")
        with self.assertRaises(NotAllowed):
            build_query("*RST")

    def test_every_possible_command_fits_the_firmware_limits(self):
        """3..35 characters, 0x20..0x7A, no '#', ';' - for every keyword and both ends of every range."""
        n = 0
        for path, e in TABLE.items():
            cmds = [build_query(path, text) for text in table.query_arguments(e)]
            if e.can_set:
                cmds += [build_set(path, a) for a in table.sample_arguments(e)]
            for c in cmds:
                n += 1
                self.assertTrue(3 <= len(c.data) <= 35, c.data)
                self.assertTrue(all(0x20 <= b <= 0x7A for b in c.data), c.data)
                self.assertFalse(set(b"#;") & set(c.data), c.data)
        self.assertGreater(n, 300)


class Keywords(unittest.TestCase):
    def test_case_is_fixed_to_what_the_firmware_needs(self):
        self.assertEqual(build_set(":SHUTdown:TIMe", "unlimited").arg, "UNLIMITED")
        self.assertEqual(build_set(":DISPlay:BACKlighttime", "Unlimited").arg, "UNLIMITED")
        self.assertEqual(build_set(":CH1:PROBe:UNIT", "v").arg, "V")
        self.assertEqual(build_set(":TRIGger:SWEep", "single").arg, "SINGle")
        self.assertEqual(build_set(":ACQuire:MODe", "SAMPLE").arg, "SAMPle")
        self.assertEqual(build_set(":CH1:PROBe", "10x").arg, "10X")
        self.assertEqual(build_set(":DISPlay:BRIGhtness", 50).arg, "50")

    def test_only_the_full_word(self):
        for path, bad in ((":TRIGger:SWEep", "SING"), (":TRIGger:SWEep", "AUTO "), (":CH1:COUPling", "D"),
                          (":CH1:COUPling", ""), (":CH1:COUPling", None), (":CH1:COUPling", "DC;"),
                          (":CH1:DISPlay", True), (":CH1:DISPlay", 1), (":DISPlay:BRIGhtness", 55),
                          (":DISPlay:BRIGhtness", 0), (":CH1:PROBe", "5X"), (":CH1:PROBe:UNIT", "A"),
                          (":SHUTdown:TIMe", "15"), (":ACQuire:DEPMem", "16K"), (":AUToseton", "2")):
            with self.assertRaises(BadArgument, msg=f"{path} {bad!r}"):
                build_set(path, bad)

    def test_keypad_has_no_arrows(self):
        for key in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 15, 16, 17, 18):
            self.assertEqual(build_set(":PRACTISE:KEYSET", key).data, b":PRACTISE:KEYSET %d" % key)
        for key in (0, 11, 12, 13, 14, 19, -1, "F1"):
            with self.assertRaises(BadArgument):
                build_set(":PRACTISE:KEYSET", key)


class Numbers(unittest.TestCase):
    def test_volts_per_division(self):
        self.assertEqual(build_set(":CH1:SCALe", "1V").data, b":CH1:SCALe 1V")
        self.assertEqual(build_set(":CH1:SCALe", "200mV").data, b":CH1:SCALe 0.2V")
        self.assertEqual(build_set(":CH1:SCALe", 0.05).data, b":CH1:SCALe 0.05V")
        self.assertEqual(build_set(":CH1:SCALe", "2e-01").data, b":CH1:SCALe 0.2V")      # a read-back fed back in
        self.assertEqual(build_set(":CH1:SCALe", "1.00 V").data, b":CH1:SCALe 1V")       # header text fed back in
        self.assertEqual(build_set(":CH1:SCALe", "2kV").data, b":CH1:SCALe 2000V")
        for bad in (0.005, "5mV", 0, -1, 1e6, "200MV", "1G", "abc", "", None, float("nan"), float("inf"), True, "1V;"):
            with self.assertRaises(BadArgument, msg=repr(bad)):
                build_set(":CH1:SCALe", bad)

    def test_the_argument_never_carries_a_stray_si_letter(self):
        """The firmware scales by the first of p n u m k M G it finds; plain volts leave it nothing to find."""
        for v in (0.01, 0.02, 0.5, 1, 10, 100, 1e5, 0.123456):
            arg = build_set(":CH1:SCALe", v).arg
            self.assertRegex(arg, r"^\d+(\.\d+)?V$")
        for v in (-1e6, -0.8, 0, 0.0001, 1.25, 1e6):
            self.assertRegex(build_set(":TRIGger:EDGe:LEVel", v).arg, r"^-?\d+(\.\d+)?V$")

    def test_offsets_are_divisions(self):
        self.assertEqual(build_set(":CH1:OFFSet", 1).data, b":CH1:OFFSet 1.00")
        self.assertEqual(build_set(":CH2:OFFSet", "-2.5").data, b":CH2:OFFSet -2.50")
        self.assertEqual(build_set(":HORizontal:OFFSet", 10).data, b":HORizontal:OFFSet 10.00")
        for bad in (1e9, "x", None, float("nan"), "1e", "0x10", "1_0", " 1"):
            with self.assertRaises(BadArgument, msg=repr(bad)):
                build_set(":CH1:OFFSet", bad)

    def test_trigger_level(self):
        self.assertEqual(build_set(":TRIGger:EDGe:LEVel", "800mV").data, b":TRIGger:EDGe:LEVel 0.8V")
        self.assertEqual(build_set(":TRIGger:EDGe:LEVel", "-1.20 V").data, b":TRIGger:EDGe:LEVel -1.2V")
        self.assertEqual(build_set(":TRIGger:EDGe:LEVel", 2.76).data, b":TRIGger:EDGe:LEVel 2.76V")

    def test_generator_numbers_use_the_exponent_form(self):
        """Any 'e' makes the firmware read a plain number in base units (scpi.md 3.7)."""
        self.assertEqual(build_set(":FUNCtion:FREQuency", 1000).data, b":FUNCtion:FREQuency 1.000000e+03")
        self.assertEqual(build_set(":FUNCtion:OFFSet", -0.5).data, b":FUNCtion:OFFSet -5.000000e-01")
        self.assertEqual(build_set(":FUNCtion:DTYCycle", 25).data, b":FUNCtion:DTYCycle 25.0")
        self.assertEqual(build_set(":FUNCtion:LOAD", "INF").data, b":FUNCtion:LOAD INF")
        self.assertEqual(build_set(":FUNCtion:LOAD", 50).data, b":FUNCtion:LOAD 50")
        for path, bad in ((":FUNCtion:FREQuency", 0), (":FUNCtion:FREQuency", -5), (":FUNCtion:DTYCycle", 101),
                          (":FUNCtion:LOAD", "DEF"), (":FUNCtion:LOAD", 0), (":FUNCtion:LOAD", 10001),
                          (":FUNCtion:LOAD", 1.5)):
            with self.assertRaises(BadArgument, msg=f"{path} {bad!r}"):
                build_set(path, bad)
        self.assertFalse(TABLE[":FUNCtion:RISing"].can_set)      # its limit check is uncertain (scpi.md 3.7)


class Timebase(unittest.TestCase):
    LIST = ("1.0ns 2.0ns 5.0ns 10ns 20ns 50ns 100ns 200ns 500ns 1.0us 2.0us 5.0us 10us 20us 50us 100us 200us 500us "
            "1.0ms 2.0ms 5.0ms 10ms 20ms 50ms 100ms 200ms 500ms 1.0s 2.0s 5.0s 10s 20s 50s 100s 200s 500s 1000s").split()

    def test_the_37_entries(self):
        self.assertEqual(len(self.LIST), 37)
        self.assertEqual(list(table.TIMEBASES), self.LIST)
        for tb in self.LIST:
            self.assertEqual(build_set(":HORizontal:SCALe", tb).arg, tb)

    def test_lower_case_and_decimal_are_fixed(self):
        self.assertEqual(build_set(":HORizontal:SCALe", "20US").arg, "20us")
        self.assertEqual(build_set(":HORizontal:SCALe", "2ms").arg, "2.0ms")
        self.assertEqual(build_set(":HORizontal:SCALe", "2MS").arg, "2.0ms")
        self.assertEqual(build_set(":HORizontal:SCALe", 0.002).arg, "2.0ms")
        self.assertEqual(build_set(":HORizontal:SCALe", "2e-05").arg, "20us")            # a read-back fed back in
        self.assertEqual(build_set(":HORizontal:SCALe", 1000).arg, "1000s")

    def test_nothing_off_the_list(self):
        for bad in ("0.5ms", "3ms", "20", "2000s", "0.5ns", "", None, "ms", 0.003, 0, -1, "20 us", "20us ", True):
            with self.assertRaises(BadArgument, msg=repr(bad)):
                build_set(":HORizontal:SCALe", bad)


class DecodeWords(unittest.TestCase):
    """The patch acts on the first letter of the argument: only the documented words may pass."""
    GOOD = ["RUN", "HUNT", "STOP", "CH1", "CH2", "DIFF", "LEARN", "UPDATE", "UPDATE 10", "UPDATE 45",
            "UPDATE 240", "REBOOT", "LOG ON", "LOG OFF", "FILTER Any", "FILTER RDM", "FILTER Resp", "FILTER NACK",
            "FILTER Error", "FILTER PID", "FILTER UID", "FILTER DMX", "FILTER Disc", "PROTO DMX", "PROTO UART",
            "PROTO LIN", "PROTO I2C", "PROTO SPI", "PROTO CAN", "PROTO WS2812", "PROTO IR", "PROTO Meas",
            "PROTO Math", "PROTO FFT", "PROTO Mask", "OPT 0", "OPT 3", "GEN DMX", "GEN RDM", "GEN INV", "GEN OFF",
            "BAUD AUTO", "BAUD 9600", "BAUD 250000", "BAUD 1000000", "FORMAT 8N1", "FORMAT 7O1", "FORMAT 8N2I",
            "THEme 0", "THEme 1", "THEme 2", "THEme 3", "THEme 4", "THEme 5", "THEme 9", "THEme 10", "THEme 15",
            "THEme P 1 3 0000", "THEme N 8 Night", "THEme SAVE 2", "THEme DEL 3", "COLour 3 0000", "COLour 5 F800", "COLour 9 07E0",
            "COLour 10 1234", "COLour 15 B9F7", "COLour 16 FFFF", "KEY 1", "KEY 2", "KEY 3", "KEY 4", "KEY 5", "KEY 6",
            "KEY 7", "KEY 8", "KEY 10", "KEY 11", "KEY 12", "KEY 13", "KEY 14", "KEY 15", "KEY 16", "KEY 17", "KEY 18"]
    BAD = ["", " ", "run", "Run", "RUNN", "R", "RU", "RE", "REB", "REBOOT ", " REBOOT", "REBOOT NOW", "RESET", "RESTART",
           "U", "UP", "UPD", "UPDATE ", "UPDATE  45", "UPDATE 9", "UPDATE 241", "UPDATE 045", "UPDATE 4.5",
           "UPDATE -45", "UPDATE x", "UPDATE 45 1", "update", "Update", "UPGRADE", "UNDO", "UART",
           "G", "GEN", "GEN ", "GEN ON", "GEN dmx", "GENERATE", "GO", "H", "HALT", "HUNTING", "S", "START", "SINGLE",
           "C", "CH", "CH3", "CH1 ", "CH12", "D", "DMX", "DIFFERENTIAL", "T", "TRIG", "L", "LOG", "LOG  ON", "LOG on",
           "LOG 1", "LEARNING", "LIN", "F", "FILTER", "FILTER nack", "FILTER NAK", "FILTER NACKS", "FORMAT",
           "FORMAT 8n1", "FORMAT 9N1", "FFT", "P", "PROTO", "PROTO uart", "PROTO RS485", "PID", "O", "OPT", "OPT 4",
           "OPT -1", "OPT 01", "OFF", "ON", "B", "BAUD", "BAUD 1200", "BAUD auto", "BAUD 9600 ", "1", "0", "?",
           "RUN;REBOOT", "RUN\nUPDATE", "RUN#", None, 1, True, b"RUN", ["RUN"],
           "GEN INVERT", "GEN inv", "GEN I", "INV",
           "THEme", "THEme ", "THEme 16", "THEme 99", "THEme -1", "THEme 01", "THEme 010", "THEme  2", "THEme 2 ", "THEme 2 3",
           "THEme x", "THEme 2.0", "THEME 2", "THE 2", "theme 2", "Theme 2", "THEmes 2", "THE", "TH 2",
           "COLour", "COLour 3", "COLour 3 ", "COLour 2 F800", "COLour 0 F800", "COLour 17 F800", "COLour 03 F800",
           "COLour 3 f800", "COLour 3 F80", "COLour 3 F8000", "COLour 3 G800", "COLour 3 0xF8", "COLour 3  F800",
           "COLour  3 F800", "COLour 3 F800 ", "COLour 3 F800 1", "COLour F800", "COLour 3 -800", "COLour 3.0 F800",
           "COLOUR 3 F800", "COL 3 F800", "COLor 3 F800", "colour 3 F800", "Colour 3 F800", "COLours 3 F800", "CO 3 F800",
           "KEY", "KEY ", "KEY 0", "KEY 9", "KEY 19", "KEY 20", "KEY 99", "KEY 100", "KEY 09", "KEY 009", "KEY 01",
           "KEY 018", "KEY 1 ", "KEY  1", "KEY -1", "KEY +1", "KEY 1.0", "KEY F1", "KEY 1 2", "KEY 9 1", "KEY 1x",
           "key 1", "Key 1", "KEYS 1", "KEYSET 1", "KE 1", "K 1", "KEY AUTO", "KEY SYSTEM"]

    def test_documented_words(self):
        for word in self.GOOD:
            self.assertEqual(build_set(":DECode", word).data, b":DECode " + word.encode())

    def test_near_misses(self):
        for word in self.BAD:
            with self.assertRaises(BadArgument, msg=repr(word)):
                build_set(":DECode", word)

    def test_memory_source(self):
        """CH1 / CH2 / DIFF: the decode source, which :MEMory? then sends; BOTH: CH1, CH2 pairs."""
        for word in ("CH1", "CH2", "DIFF", "BOTH"):
            self.assertEqual(build_set(":MEMory", word).data, b":MEMory " + word.encode())
        for word in ("ch1", "CH3", "C", "D", "DIF", "both", "Both", "BOT", "B", "BOTH ", " BOTH", "BOTH 1", "BOTHER",
                     "W", "W 0 100", "CH1 ", "", None, 1):
            with self.assertRaises(BadArgument, msg=repr(word)):
                build_set(":MEMory", word)

    def test_the_system_key_cannot_be_pressed(self):
        """KEY 9 is the System key. Its menu holds `Default setting`, the factory reset, and a long
        press of it arms a firmware update: the firmware refuses it (remote_key), and so does the
        table - in every spelling the firmware would read as 9."""
        for word in ("KEY 9", "KEY 09", "KEY 009"):
            with self.assertRaisesRegex(BadArgument, "System.*factory reset", msg=word):
                build_set(":DECode", word)
        self.assertNotIn("KEY 9", table.sample_arguments(TABLE[":DECode"]))
        keys = sorted(int(a[4:]) for a in table.sample_arguments(TABLE[":DECode"]) if a.startswith("KEY "))
        self.assertEqual(keys, [1, 2, 3, 4, 5, 6, 7, 8, 10, 11, 12, 13, 14, 15, 16, 17, 18])

    def test_palette_entries(self):
        """COLour <n> <hhhh>: n = 3..15 the framebuffer colours, 16 the last palette register; the
        value exactly four hex digits, in upper case so that there is one spelling per colour."""
        for n in range(3, 17):
            self.assertEqual(build_set(":DECode", f"COLour {n} 0A5F").data, f":DECode COLour {n} 0A5F".encode())
        samples = [a for a in table.sample_arguments(TABLE[":DECode"]) if a.startswith("COLour ")]
        self.assertEqual({a.split()[1] for a in samples}, {str(n) for n in range(3, 17)})
        self.assertLessEqual({"0000", "FFFF"}, {a.split()[2] for a in samples})

    def test_the_added_words_are_what_the_firmware_source_takes(self):
        """fw/decode_ui.c is the document for these words: its rules, read from the file."""
        source = os.path.join(helpers.PROJECT, "fw", "decode_ui.c")
        header = os.path.join(helpers.PROJECT, "fw", "theme.h")
        if not (os.path.exists(source) and os.path.exists(header)):
            self.skipTest("fw/decode_ui.c or fw/theme.h not found")
        with open(source, encoding="utf-8", errors="replace") as f:
            text = " ".join(f.read().split())
        with open(header, encoding="utf-8", errors="replace") as f:
            header_text = " ".join(f.read().split())
        for line in ("#define THEME_BUILTIN 8", "#define THEME_OWN 8", "#define THEME_COUNT (THEME_BUILTIN + THEME_OWN)"):
            self.assertIn(line, header_text)                                        # THEme 0..15
        self.assertIn("n = arg_num(&w, 2); if (n >= 0 && n < THEME_COUNT && !*w) set_theme((unsigned)n); return;", text)
        # the own slots (THEme P / N / SAVE / DEL, `:DECode? T`): tests/test_theme_commands.py FirmwareSource
        self.assertIn("int n = arg_num(&w, 3); if (*w || n < 1 || n > 18 || n == 9) return;", text)          # KEY
        self.assertIn("if (n < 3 || n > 16 || *w != ' ') return;", text)           # COLour <3..16>
        self.assertIn("for (int i = 0; i < 4; i++) { /* exactly four hex digits, then the end */", text)
        self.assertIn("gen_signal(c == 'd' ? GEN_DMX : c == 'r' ? GEN_RDM : c == 'i' ? GEN_INV : GEN_OFF);", text)
        self.assertIn("if (c == 'b') { /* BOTH: for :MEMory? only, S.ch stays */ S.mem_both = 1;", text)
        # STOP is still STOP; SENsor (three letters) comes first (the multimeter's sensors, no word of the app's yet)
        self.assertIn("if (word3(arg, \"sen\")) { sen_command(word2(arg)); break; } stop_or_clear(); break;", text)
        for line in (":DECode COLour <n> <hhhh>", ":DECode THEme <n>", ":DECode KEY <n>", ":DECode GEN DMX|RDM|INV|OFF",
                     ":DECode RUN|HUNT|STOP", ":MEMory BOTH", ":MEMory? W <start> <count>"):
            self.assertIn(" * " + line + " ", text)
        self.assertIn('reply_str("# end\\n");', text)


class ReadBacks(unittest.TestCase):
    """What the scope answers can be handed straight back to the setter of the same node."""

    def test_every_saved_real_reply_of_a_settable_node(self):
        expected = {":CH1:SCALe": "1V", ":CH1:OFFSet": "2.00", ":CH1:COUPling": "DC", ":CH1:PROBe": "10X",
                    ":HORizontal:SCALe": "1.0ms", ":HORizontal:OFFSet": "0.00", ":ACQuire:DEPMem": "4K",
                    ":ACQuire:MODe": "SAMPle"}
        seen = {}
        for command, reply in helpers.real_queries().items():
            path = command.rstrip("?")
            self.assertIn(path, TABLE, command)                       # every saved query is a table query
            self.assertTrue(TABLE[path].can_query, command)
            if TABLE[path].can_set:
                seen[path] = build_set(path, reply.strip()).arg
        self.assertEqual(seen, expected)

    def test_the_generator_replies_saved_from_the_scope(self):
        """Fifteen replies of the untouched generator. All but one go straight back into their setter.
        The one is the duty cycle, `500.000`: the firmware prints the stored value / 10, a setter
        stores percent x 10 (scpi.md 3.7), and the factory default stores 5000 (dmm_and_generator.md
        2.9). That is no duty cycle to send back, so the setter still refuses it, and check_real.py
        lists it as a reply this app does not set."""
        import check_real
        expected = {":FUNCtion": "SINe", ":FUNCtion:FREQuency": "1.000000e+03", ":FUNCtion:PERiod": "1.000000e-03",
                    ":FUNCtion:AMPLitude": "0.000000e+00", ":FUNCtion:OFFSet": "0.000000e+00",
                    ":FUNCtion:HIGHt": "5.000000e-01", ":FUNCtion:LOW": "-5.000000e-01", ":FUNCtion:SYMMetry": "0.0",
                    ":FUNCtion:WIDTh": "5.000000e-04", ":FUNCtion:FALing": "1.953120e-06", ":FUNCtion:LOAD": "INF",
                    ":FUNCtion:BUZZer": "ON", ":CHANnel": "OFF"}
        seen, refused = {}, {}
        for command, reply in helpers.real_queries("generator_queries.txt").items():
            path = command.rstrip("?")
            self.assertTrue(TABLE[path].can_query, command)
            if not TABLE[path].can_set:
                continue
            try:
                seen[path] = build_set(path, reply).arg
            except BadArgument:
                refused[path] = reply
        self.assertEqual(seen, expected)
        self.assertEqual(refused, {":FUNCtion:DTYCycle": "500.000"})
        self.assertEqual(check_real.OTHER_WORDS[":FUNCtion:DTYCycle"], ("500.000",))
        self.assertEqual(build_set(":FUNCtion:DTYCycle", "25.000").arg, "25.0")       # a duty cycle that was set
        for bad in ("500.000", 500, "100.1", "50%"):
            with self.assertRaises(BadArgument, msg=repr(bad)):
                build_set(":FUNCtion:DTYCycle", bad)

    def test_header_texts(self):
        self.assertEqual(build_set(":TRIGger:EDGe:LEVel", "0.00pV").arg, "0V")        # the real header's level
        self.assertEqual(build_set(":TRIGger:EDGe:LEVel", "-1.20 V").arg, "-1.2V")
        self.assertEqual(build_set(":TRIGger:EDGe:LEVel", "250uV").arg, "0.00025V")
        self.assertEqual(build_set(":CH1:SCALe", "1.00 V").arg, "1V")                # the real header's scale
        self.assertEqual(build_set(":CH1:SCALe", "20.0mV").arg, "0.02V")
        self.assertEqual(build_set(":CH1:SCALe", "1.00kV").arg, "1000V")
        self.assertEqual(build_set(":HORizontal:SCALe", "1.0ms").arg, "1.0ms")
        for bad in ("0.00pV", "200MV", "1GV", "5uV", "1.00KV"):                      # out of range, or not a text it prints
            with self.assertRaises(BadArgument, msg=bad):
                build_set(":CH1:SCALe", bad)

    def test_replies_with_a_unit(self):
        """:SHUTdown:TIMe? says `30min`, brightness `50%`, the times `30s`; the real scope said `Unlimited`."""
        self.assertEqual(build_set(":SHUTdown:TIMe", "Unlimited").arg, "UNLIMITED")
        self.assertEqual(build_set(":SHUTdown:TIMe", "30min").arg, "30")
        self.assertEqual(build_set(":DISPlay:BRIGhtness", "50%").arg, "50")
        self.assertEqual(build_set(":DISPlay:BACKlighttime", "120s").arg, "120")
        self.assertEqual(build_set(":DISPlay:BACKlighttime", "Unlimited").arg, "UNLIMITED")
        self.assertEqual(build_set(":DISPlay:MENutime", "5s").arg, "5")
        for path, bad in ((":SHUTdown:TIMe", "30s"), (":SHUTdown:TIMe", "30 min"), (":SHUTdown:TIMe", "min"),
                          (":DISPlay:BRIGhtness", "55%"), (":DISPlay:BRIGhtness", "50%%"), (":DISPlay:MENutime", "5min"),
                          (":CH1:COUPling", "DCs"), (":SHUTdown:TIMe", "UNLIMITEDmin")):
            with self.assertRaises(BadArgument, msg=f"{path} {bad!r}"):
                build_set(path, bad)


class Preconditions(unittest.TestCase):
    """What must be true on the scope before a command goes out (the link checks it)."""

    def test_which_commands_have_one(self):
        self.assertEqual(build_set(":CH1:SCALe", 1).requires, (("CH1", "ON"),))
        self.assertEqual(build_set(":CH2:SCALe", 1).requires, (("CH2", "ON"),))
        self.assertEqual(build_query(":CH1:SCALe").requires, ())
        self.assertEqual(build_set(":ACQuire:DEPMem", "8K").requires, (("run", "not STOP"),))
        self.assertEqual(build_query(":ACQuire:DEPMem").requires, ())
        self.assertEqual(build_query(":MEMory").requires, (("run", "STOP"),))
        self.assertEqual(build_set(":MEMory", "CH1").requires, ())
        for path, e in TABLE.items():
            if path.startswith(":DMM:"):
                if e.can_query:
                    self.assertEqual(build_query(path).requires, (("mode", "DMM"),), path)
                if e.can_set:
                    self.assertEqual(build_set(path, table.sample_arguments(e)[0]).requires, (("mode", "DMM"),), path)
        self.assertEqual(build_set(":CH1:OFFSet", 1).requires, ())
        self.assertEqual(build_query(":MODe").requires, ())

    def test_every_fact_has_a_plain_query_that_tells_it(self):
        self.assertEqual(table.FACT_QUERY, {"CH1": ":CH1:DISPlay", "CH2": ":CH2:DISPlay", "run": ":TRIGger:STATus",
                                            "mode": ":MODe"})
        for path in table.FACT_QUERY.values():
            self.assertTrue(TABLE[path].can_query)
            self.assertEqual(build_query(path).requires, ())           # asking for a fact needs no fact
        for e in TABLE.values():
            for kinds, fact, wanted in e.requires:
                self.assertIn(fact, table.FACT_QUERY)
                self.assertIn(kinds, ("set", "query", "both"))


class Caution(unittest.TestCase):
    def test_commands_the_gui_must_confirm(self):
        yes = [("*RST", None), (":MODe", "DMM"), (":MODe", "OSC"), (":FUNCtion", "SINe"), (":CHANnel", "ON"),
               (":AUToseton", None), (":DECode", "UPDATE"), (":DECode", "UPDATE 60"), (":DECode", "REBOOT"),
               (":DECode", "GEN DMX"), (":DECode", "GEN OFF"), (":PRACTISE:KEYSET", 9), (":PRACTISE:KEYSET", 5),
               (":PRACTISE:KEYSET", 16), (":DECode", "GEN INV"),
               (":DECode", "KEY 5"), (":DECode", "KEY 16")]          # Mode and Auto, as with :PRACTISE:KEYSET
        no = [(":CHANnel", "OFF"), (":DECode", "RUN"), (":DECode", "HUNT"), (":DECode", "STOP"), (":CH1:SCALe", 1),
              (":RUNNing", "STOP"), (":PRACTISE:KEYSET", 18), (":TRIGger:SWEep", "SINGle"), (":MEMory", "CH1"),
              (":MEMory", "BOTH"), (":DECode", "THEme 2"), (":DECode", "COLour 5 F800"), (":DECode", "KEY 18"),
              (":DECode", "KEY 11"), (":DECode", "KEY 1"), (":DECode", "KEY 15")]
        for path, arg in yes:
            self.assertTrue(build_set(path, arg).caution, (path, arg))
        for path, arg in no:
            self.assertFalse(build_set(path, arg).caution, (path, arg))
        for path, e in TABLE.items():
            if e.can_query:
                self.assertFalse(build_query(path).caution, path)

    def test_what_may_be_merged_while_queued(self):
        """Settings collapse to the latest value; key presses and decoder actions are separate events."""
        self.assertEqual(build_set(":CH1:OFFSet", 1).merge_key, build_set(":CH1:OFFSet", 2).merge_key)
        self.assertNotEqual(build_set(":CH1:OFFSet", 1).merge_key, build_set(":CH2:OFFSet", 1).merge_key)
        self.assertEqual(build_set(":DECode", "PROTO UART").merge_key, build_set(":DECode", "PROTO LIN").merge_key)
        self.assertNotEqual(build_set(":DECode", "PROTO UART").merge_key, build_set(":DECode", "FILTER NACK").merge_key)
        for path, arg in ((":PRACTISE:KEYSET", 18), (":DECode", "RUN"), (":DECode", "HUNT"), (":DECode", "STOP"),
                          (":DECode", "LEARN"), (":DECode", "REBOOT"), (":DECode", "KEY 11"), (":DECode", "KEY 18"),
                          (":MEMory", "CH2"), (":MEMory", "BOTH")):
            self.assertIsNone(build_set(path, arg).merge_key, (path, arg))
        self.assertIsNone(build_query(":CH1:OFFSet").merge_key)
        # a theme or a generator signal is one setting; a palette entry is one setting per index
        self.assertEqual(build_set(":DECode", "THEme 1").merge_key, build_set(":DECode", "THEme 4").merge_key)
        self.assertEqual(build_set(":DECode", "GEN INV").merge_key, build_set(":DECode", "GEN OFF").merge_key)
        self.assertEqual(build_set(":DECode", "COLour 5 F800").merge_key, build_set(":DECode", "COLour 5 0000").merge_key)
        self.assertNotEqual(build_set(":DECode", "COLour 5 F800").merge_key,
                            build_set(":DECode", "COLour 6 F800").merge_key)
        self.assertNotEqual(build_set(":DECode", "COLour 5 F800").merge_key, build_set(":DECode", "THEme 1").merge_key)
        self.assertIsNotNone(build_set(":DECode", "COLour 5 F800").merge_key)
        self.assertEqual(build_set(":DECode", "UPDATE 30").merge_key, build_set(":DECode", "UPDATE 60").merge_key)

    def test_commands_that_end_the_session(self):
        self.assertTrue(build_set(":DECode", "UPDATE 30").final)
        self.assertTrue(build_set(":DECode", "REBOOT").final)
        self.assertFalse(build_set(":DECode", "RUN").final)
        self.assertFalse(build_set(":RUNNing", "STOP").final)


if __name__ == "__main__":
    unittest.main()
