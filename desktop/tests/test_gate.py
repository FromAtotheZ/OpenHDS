"""The gate, called directly with hand-made bytes: lexical rules, table re-check, hard deny list
(analysis/desktop_app.md section 5, items 2 and 3)."""
import dataclasses
import unittest

import helpers  # noqa: F401  (import path)
from scopelink import gate, table
from scopelink.errors import GateError
from scopelink.table import TABLE, build_query, build_set


class Lexical(unittest.TestCase):
    def refuse(self, data, why):
        with self.assertRaises(GateError, msg=f"{why}: {data!r}"):
            gate.lexical(data)
        with self.assertRaises(GateError, msg=f"{why}: {data!r}"):
            gate.check(data)

    def test_length_3_to_35(self):
        self.refuse(b"", "empty")
        self.refuse(b":A", "2 characters")
        self.refuse(b":X?"[:2], "2 characters")
        self.refuse(b":DATa:WAVe:SCReen:HEAD? xxxxxxxxxxxxx", "36+ characters")
        self.refuse(b":HORizontal:OFFSet 1.000000000000000", "36 characters")
        self.assertEqual(len(b":HORizontal:OFFSet 1.00000000000000"), 35)
        gate.lexical(b":HORizontal:OFFSet 1.00000000000000")           # 35 is still fine for the lexer

    def test_characters_0x20_to_0x7a(self):
        for ch in (0x00, 0x09, 0x1F, 0x7B, 0x7C, 0x7D, 0x7E, 0x7F, 0x80, 0xB5, 0xFF):
            self.refuse(b":CH1:SCALe 1" + bytes([ch]), f"byte {ch:#x}")
            self.refuse(bytes([ch]) + b":CH1:SCALe?", f"byte {ch:#x} first")

    def test_must_start_with_colon_or_star(self):
        for data in (b"CH1:SCALe?", b" :CH1:SCALe?", b"IDN?", b"?:CH1:SCALe", b"end", b"STARTCLCS", b"1:CH1?"):
            self.refuse(data, "first character")

    def test_hash_semicolon_cr_lf(self):
        for bad in (b"#", b";", b"\r", b"\n", b"\0"):
            self.refuse(b":CH1:SCALe 1" + bad, "terminator at the end")
            self.refuse(b":CH1:SCALe 1" + bad + b"V", "terminator inside")
            self.refuse(b":CH1:SCALe?" + bad, "terminator after a query")
        self.refuse(b":CH1:SCALe?;:CH1:OFFSet?", "two commands in one packet")
        self.refuse(b":DOWNload:TXT #10", "binary block")

    def test_node_tokens_letters_and_123_only(self):
        for data in (b":CH4:SCALe?", b":CH0:SCALe?", b":CH1:SCALe9?", b":CH_1:SCALe?", b":CH1-2:SCALe?",
                     b":CH1.SCALe?", b":CH1:SC ALe?", b":CH1::SCALe?", b"::CH1:SCALe?", b":CH1:?", b":?x",
                     b": CH1:SCALe?", b":CH1:SCALe:?", b":CH1:SCALe: 1"):
            self.refuse(data, "token characters")

    def test_at_most_6_levels(self):
        gate.lexical(b":A:B:C:D:E:F?")
        self.refuse(b":A:B:C:D:E:F:G?", "7 levels")
        self.refuse(b":A:B:C:D:E:F:G 1", "7 levels")

    def test_token_at_most_13_characters(self):
        gate.lexical(b":ABCDEFGHIJKLM?")
        self.refuse(b":ABCDEFGHIJKLMN?", "14-character token")
        self.refuse(b":AUTocalibration 1", "15-character token")
        self.refuse(b":CH1:ABCDEFGHIJKLMN 1", "14-character token")

    def test_a_set_needs_an_argument(self):
        for data in (b":AUToseton", b":CH1:SCALe", b":RUNNing ", b":RUNNing  ", b":CH1:DISPlay  ON", b":CH1:DISPlay ON "):
            self.refuse(data, "no clean argument")

    def test_a_query_ends_at_the_question_mark(self):
        for data in (b":CH1:SCALe? 1", b":CH1:SCALe?x", b":CH1:SCALe??", b":CH1:SCALe ?"[:11] + b"?"):
            self.refuse(data, "text after ?")

    def test_star_commands(self):
        self.assertEqual(gate.lexical(b"*IDN?"), ("*IDN", "query", None))
        self.assertEqual(gate.lexical(b"*RST"), ("*RST", "set", None))
        for data in (b"*IDNxyz", b"*ID", b"*IDN ?", b"*RST 1", b"*idn?", b"*I1N?", b"**IDN?", b"*RST??"):
            self.refuse(data, "star form")

    def test_parse_result(self):
        self.assertEqual(gate.lexical(b":CH1:SCALe?"), (":CH1:SCALe", "query", None))
        self.assertEqual(gate.lexical(b":CH1:SCALe 0.2V"), (":CH1:SCALe", "set", "0.2V"))
        self.assertEqual(gate.lexical(b":DECode LOG ON"), (":DECode", "set", "LOG ON"))

    def test_only_bytes(self):
        for data in (":CH1:SCALe?", None, 5, [b":CH1:SCALe?"], bytearray(b":CH1:SCALe?")):
            with self.assertRaises(GateError, msg=repr(data)):
                gate.check(data)


class TableRecheck(unittest.TestCase):
    def refuse(self, data, why):
        gate.lexical(data)                                  # these are all lexically fine ...
        with self.assertRaises(GateError, msg=f"{why}: {data!r}"):
            gate.check(data)                                # ... and still must not pass

    def test_query_to_a_set_only_node(self):
        self.refuse(b":AUToseton?", "set-only")
        self.refuse(b":PRACTISE:KEYSET?", "set-only")
        self.refuse(b"*RST?", "set-only")

    def test_set_to_a_query_only_node(self):
        for data in (b":MODel X", b":TRIGger:STATus 1", b":DATa:WAVe:SCReen:CH1 1", b":DATa:WAVe:SCReen:HEAD 1",
                     b":MEASurement:CH1:PKPK 1", b":DMM:MEAS 1", b":SNAP 1", b"*IDN"):
            self.refuse(data, "query-only")

    def test_anything_to_a_branch_node(self):
        for branch in (b":CH1", b":CH2", b":HORizontal", b":ACQuire", b":DATa", b":DATa:WAVe", b":TRIGger",
                       b":TRIGger:SINGle", b":MEASurement", b":MEASurement:CH1", b":MEASurement:CH2", b":SHUTdown",
                       b":DISPlay", b":MEAS", b":TRIG", b":HOR", b":DAT"):
            self.refuse(branch + b"?", "branch query")
            self.refuse(branch + b" ON", "branch set")

    def test_unknown_nodes_and_other_spellings(self):
        for data in (b":FOO:BAR?", b":CH1:SCAL?", b":ch1:scale?", b":CH1:SCALE?", b":CH3:SCALe?", b":DATa:WAVe:SCReen?",
                     b":TRIGger:SINGle:EDGe?", b":PRACTISE:BNESS?", b":PRACTISE:LANGE 1", b"*ODN?", b"*XYZ?",
                     b":DMM:RANGe 2V", b":FUNCtion:RISing 1e-6"):
            self.refuse(data, "not in the table")

    def test_arguments_are_checked_again(self):
        for data in (b":CH1:COUPling XX", b":CH1:COUPling dc", b":HORizontal:SCALe 20US", b":HORizontal:SCALe 2ms",
                     b":HORizontal:SCALe 0.5ms", b":SHUTdown:TIMe unlimited", b":CH1:PROBe:UNIT v",
                     b":CH1:PROBe:UNIT A", b":CH1:SCALe 200mV", b":CH1:SCALe 1e5V", b":CH1:OFFSet 1",
                     b":PRACTISE:KEYSET 11", b":PRACTISE:KEYSET 0", b":AUToseton 2", b":MEMory both", b":MEMory ch1",
                     b":MEMory BOTH 1", b":MEMory B", b":MEMory W", b":MEMory W 0 100"):
            self.refuse(data, "argument not in canonical form")

    def test_near_miss_decode_words(self):
        for word in (b"U", b"UP", b"UPDATE 5", b"UPDATE 999", b"UPGRADE", b"update", b"RE", b"RESET", b"reboot",
                     b"REBOOT NOW", b"G", b"GEN ON", b"GENERATE", b"R", b"run", b"H", b"S", b"LOG", b"LOG  ON",
                     b"FILTER nack", b"PROTO RS485", b"BAUD 1200", b"OPT 9", b"X",
                     b"GEN INVERT", b"GEN inv", b"THEme 16", b"THEme 01", b"THEME 2", b"THE 2", b"theme 2", b"THEme 2 3",
                     b"COLour 2 F800", b"COLour 17 F800", b"COLour 3 f800", b"COLour 3 F80", b"COLour 3 F8000",
                     b"COLour 03 F800", b"COLOUR 3 F800", b"COL 3 F800", b"COLour 3", b"COLour 3 F800 1",
                     b"KEY 0", b"KEY 19", b"KEY 01", b"KEY 1 2", b"key 1", b"KEYS 1", b"KEY", b"KEY 1.0"):
            self.refuse(b":DECode " + word, "near-miss")

    def test_the_added_forms_pass_as_they_are(self):
        for data in (b":DECode THEme 0", b":DECode THEme 4", b":DECode COLour 3 0000", b":DECode COLour 16 FFFF",
                     b":DECode COLour 5 F800", b":DECode GEN INV", b":DECode STOP", b":DECode KEY 1", b":DECode KEY 8",
                     b":DECode KEY 10", b":DECode KEY 11", b":DECode KEY 18", b":MEMory BOTH"):
            path, _, argument = data.decode().partition(" ")
            self.assertEqual(gate.check(data), (path, "set", argument))

    def test_no_query_with_an_argument(self):
        """`:MEMory? W <start> <count>` is experimental and was never tried on the device: not here."""
        for data in (b":MEMory? W 0 100", b":MEMory? W", b":MEMory?W", b":DECode? 1"):
            with self.assertRaises(GateError, msg=repr(data)):
                gate.check(data)

    def test_every_table_command_passes(self):
        n = 0
        for path, e in TABLE.items():
            cmds = [build_query(path, text) for text in table.query_arguments(e)]
            if e.can_set:
                cmds += [build_set(path, a) for a in table.sample_arguments(e)]
            for c in cmds:
                self.assertEqual(gate.check(c.data), (path, c.kind, c.arg))
                n += 1
        self.assertGreater(n, 300)


# One line per entry of the deny list (desktop_app.md 5.3 / scpi.md section 4), in several spellings each.
DENIED = {
    ":DOWNload*": [b":DOWNload:TXT ON", b":DOWNload:STARt?", b":DOWN:STAR?", b":DOWNLOAD:TXT 1", b":download:start?",
                   b":DOWNload?", b":DOWNload 1", b":DOWNload:TXT #1"],
    ":Selfcorrec": [b":Selfcorrec 1", b":SELFCORREC 1", b":selfcorrec x", b":S 1", b":s 1", b":Selfcorrec?",
                    b":Self 1"],
    "AUT / :AUTocalibration": [b":AUT 1", b":aut 1", b":Aut x", b":AUT?", b"AUT 1", b":AUTocalibration 1",
                               b":AUTOCALIBRATI 1", b":AUTO 1", b":AUTOCAL 1"],
    ":SECurity": [b":SECurity ON", b":SECurity OFF", b":SEC ON", b":sec off", b":SECURITY ON", b":SECurity?",
                  b"SECurity ON"],
    ":VIDEO": [b":VIDEO 00,0000", b":video 01,FFFF", b":VIDEO?"],
    ":VOLFULL": [b":VOLFULL 1,2", b":volfull 1,2", b":VOLFULL?"],
    ":SERial": [b":SERial ABC123", b":SER x", b":serial x", b":SERIAL 1234567890123456789", b":SERial?"],
    ":INTernal*": [b":INTernal:SOFTWARERESET 1", b":INT:SOFTWARERESET?", b":INTERNAL:COLOR:1 5", b":internal:x 1",
                   b":INTernal?", b":INTernal 1", b":INTernal:TXT?"],
    ":PRACTISE itself": [b":PRACTISE ON", b":PRACTISE OFF", b":PRACTISE?", b":practise on", b":Practise ON"],
    ":PRACTISE:DMMCAL": [b":PRACTISE:DMMCAL ON", b":PRACTISE:DMMCAL OFF", b":PRACTISE:DMMCAL?", b":practise:dmmcal on"],
    ":PRACTISE:ADCTest": [b":PRACTISE:ADCTest ON", b":PRACTISE:ADCT ON", b":PRACTISE:ADCTEST ON"],
    ":PRACTISE:CRC?": [b":PRACTISE:CRC?", b":practise:crc?"],
    ":PRACTISE:TXT?": [b":PRACTISE:TXT?", b":PRACTISE:txt?"],
    ":PRACTISE:BEEP": [b":PRACTISE:BEEP ON", b":PRACTISE:BEEP OFF", b":PRACTISE:BEEP?", b":PRACTISE:beep ON"],
    "STARTCLC packets": [b"STARTCLCS", b"STARTCLCG1#", b"STARTCLCT", b"STARTCLCS:CH1:SCALe?"],
    "CLCG packets": [b"CLCG1.234#", b"CLCG"],
    "DMM packets": [b"DMM1.234", b"DMM:MEAS?", b"DMM"],
    "end": [b"end"],
    ":DECode KEY 9 (System)": [b":DECode KEY 9", b":DECode KEY 09", b":DECode KEY 009", b":DECode key 9", b":DECode Key 9",
                               b":DEC KEY 9", b":DECODE KEY 9", b":decode key 9", b":DECode KEYS 9", b":DECode KEYSET 9",
                               b":DECode KEY  9", b":DECode KEY 9 1", b":DECode KEY 9x"],
    "#": [b"#", b":CH1:SCALe 1#", b"#:CH1:SCALe?", b":DATa:WAVe:SCReen:HEAD?#"],
}


class DenyList(unittest.TestCase):
    def test_every_entry_in_every_spelling(self):
        for entry, forms in DENIED.items():
            for data in forms:
                self.assertIsNotNone(gate.denied(data), f"{entry}: {data!r}")
                with self.assertRaises(GateError, msg=f"{entry}: {data!r}"):
                    gate.deny_check(data)
                with self.assertRaises(GateError, msg=f"{entry}: {data!r}"):
                    gate.check(data)

    def test_denied_inside_a_multi_command_packet(self):
        for data in (b":CH1:SCALe?;:SECurity ON", b":CH1:SCALe?\n:SERial x", b":CH1:SCALe?\r:PRACTISE ON",
                     b":CH1:SCALe?\0:VIDEO 1,2", b":RUNNing RUN;end"):
            self.assertIsNotNone(gate.denied(data), data)

    def test_the_deny_list_does_not_depend_on_the_table(self):
        """Even a table that (wrongly) lists a forbidden node cannot get it past the gate."""
        ok = dataclasses.replace(TABLE[":CH1:COUPling"], arg=table.Keywords("ON", "OFF", "1", "x"))
        bad_table = dict(TABLE)
        for path in (":SECurity", ":SERial", ":VIDEO", ":VOLFULL", ":Selfcorrec", ":PRACTISE", ":PRACTISE:BEEP",
                     ":DOWNload:TXT", ":INTernal:SOFTWARERESET", ":AUT"):
            bad_table[path] = dataclasses.replace(ok, path=path)
        for data in (b":SECurity ON", b":SERial x", b":VIDEO 1", b":VOLFULL 1", b":Selfcorrec 1", b":PRACTISE ON",
                     b":PRACTISE:BEEP ON", b":DOWNload:TXT ON", b":INTernal:SOFTWARERESET 1", b":AUT 1",
                     b":SECurity?", b":PRACTISE?"):
            parsed = gate.lexical(data)
            gate.table_check(parsed, bad_table)                     # the doctored table would let it through
            with self.assertRaisesRegex(GateError, "deny list", msg=repr(data)):
                gate.check(data, table=bad_table)
        self.assertEqual(gate.check(b":CH1:COUPling DC", table=bad_table), (":CH1:COUPling", "set", "DC"))

    def test_allowed_neighbours_are_not_denied(self):
        for data in (b":AUToseton 1", b":PRACTISE:KEYSET 18", b":SHUTdown:TIMe?", b":DMM:MEAS?", b":DECode?",
                     b":MEMory?", b":SNAP?", b":DMM:CONFigure:VOLTage DC", b":SHUTdown:TIMe 10", b":DECode KEY 8",
                     b":DECode KEY 10", b":DECode KEY 18", b":DECode OPT 0", b":DECode COLour 9 9999",
                     b":DECode THEme 4"):
            self.assertIsNone(gate.denied(data), data)
            gate.check(data)
        for data in (b":DECode KEY 19", b":DECode KEY 90", b":DECode KEY 99", b":DECode OPT 9", b":CH1:OFFSet 9"):
            self.assertIsNone(gate.denied(data), data)             # not the System key (the table still decides)

    def test_the_system_key_is_refused_whatever_the_table_says(self):
        """`:DECode KEY 9` presses System. Its menu holds `Default setting`, the factory reset, and a
        long press of it arms a firmware update. The firmware's remote_key() refuses 9; the gate must
        not rely on that, nor on the table: the refusal is hard-coded in the deny stage as well."""
        with self.assertRaisesRegex(GateError, "System.*factory reset"):
            gate.check(b":DECode KEY 9")                            # the table stage, with the reason
        with self.assertRaisesRegex(GateError, "deny list.*System.*factory reset"):
            gate.deny_check(b":DECode KEY 9")

        class Anything:                                             # a validator that lets every argument through
            choices = None

            def __call__(self, value):
                return value
        bad_table = dict(TABLE)
        bad_table[":DECode"] = dataclasses.replace(TABLE[":DECode"], arg=Anything())
        for data in (b":DECode KEY 9", b":DECode KEY 09", b":DECode KEY 009", b":DECode key 9", b":DECode KEYSET 9"):
            parsed = gate.lexical(data)
            gate.table_check(parsed, bad_table)                     # the doctored table would let it through
            with self.assertRaisesRegex(GateError, "deny list.*System", msg=repr(data)):
                gate.check(data, table=bad_table)
        self.assertEqual(gate.check(b":DECode KEY 18", table=bad_table), (":DECode", "set", "KEY 18"))

    def test_no_table_command_is_denied(self):
        for path, e in TABLE.items():
            cmds = [build_query(path, text) for text in table.query_arguments(e)]
            if e.can_set:
                cmds += [build_set(path, a) for a in table.sample_arguments(e)]
            for c in cmds:
                self.assertIsNone(gate.denied(c.data), c.data)


if __name__ == "__main__":
    unittest.main()
