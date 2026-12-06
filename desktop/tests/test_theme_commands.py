"""Colour themes on the command layer (builds from 29184522 on): the THEme words of the table, the
35-character limit, `:DECode? T` and its parser, the simulator's own slots and drive, and the link.

The rules are fw/decode_ui.c theme_command / theme_report and fw/theme.c, as the brief of the Themes
page states them: 16 theme numbers, own slots 1..8 with 13 colours and a name of 15 characters, PUT
of 1 to 4 colours (the table builds at most 3: 35 characters), SAVE and DEL of a slot, and the reply
`# themes cur=<n>`, one `# own <s> ...` line per slot, `# end`."""
import json
import unittest

import helpers
from helpers import WAIT
from scopelink import SimScope, gate, parsers, table
from scopelink.errors import BadArgument, ConfirmationRequired, GateError, NotAllowed
from scopelink.parsers import ParseError
from scopelink.sim import THEME_BUILD, THEME_STOCK, theme_json, theme_parse
from scopelink.table import TABLE, build_query, build_set

NEW, OLD = 29185394, 28915367                       # the build on the user's scope; one from before the own slots
STOCK_C = ",".join("%04X" % v for v in THEME_STOCK)


def ask(sim, data):
    sim.feed(data)
    return sim.take().decode("ascii")


class Words(unittest.TestCase):
    GOOD = ["THEme 0", "THEme 4", "THEme 5", "THEme 7", "THEme 8", "THEme 9", "THEme 10", "THEme 15",
            "THEme P 1 3 0000", "THEme P 8 3 FFFF0000F800", "THEme P 8 13 07E0001FFFFF", "THEme P 8 15 ABCD",
            "THEme P 5 14 12345678", "THEme P 2 9 0A5F", "THEme N 1 A", "THEme N 8 Night shift 2.0",
            "THEme N 3 a+b-c.d", "THEme N 4 123456789012345", "THEme N 2 x y z", "THEme SAVE 1", "THEme SAVE 8",
            "THEme DEL 1", "THEme DEL 8"]
    BAD = ["THEme 16", "THEme 99", "THEme 01", "THEme 015", "THEme -1", "THEme 1 1", "THEme  1",
           "THEme P", "THEme P 1", "THEme P 1 3", "THEme P 0 3 0000", "THEme P 9 3 0000", "THEme P 1 2 0000",
           "THEme P 1 16 0000", "THEme P 1 03 0000", "THEme P 1 3 000", "THEme P 1 3 00000", "THEme P 1 3 f800",
           "THEme P 1 3 G800", "THEme P 1 3 0000 1111", "THEme P 1 3 0000111122223333",     # 4: no room in 35
           "THEme P 1 14 000011112222", "THEme P 1 15 00001111", "THEme P 1 13 0000111122223333",
           "THEme P  1 3 0000", "THEme P 1  3 0000", "THEme P 1 3  0000", "THEme P 1 3 0000 ", "THEme PUT 1 3 0000",
           "THEme p 1 3 0000", "THEme PU 1 3 0000",
           "THEme N", "THEme N 1", "THEme N 1 ", "THEme N 0 A", "THEme N 9 A", "THEme N 1 1234567890123456",
           "THEme N 1 two  blanks", "THEme N 1  lead", "THEme N 1 trail ", "THEme N 1 Bob's", "THEme N 1 a_b",
           "THEme N 1 a;b", "THEme N 1 a#b", "THEme N 1 a?b", "THEme N 1 a:b", "THEme N 1 café", "THEme N 1 {x}",
           "THEme NAME 1 A", "THEme n 1 A",
           "THEme SAVE", "THEme SAVE 0", "THEme SAVE 9", "THEme SAVE 1 1", "THEme SAVE 01", "THEme S 1", "THEme save 1",
           "THEme DEL", "THEme DEL 0", "THEme DEL 9", "THEme DELETE 1", "THEme D 1", "THEme DEL 1 ",
           "THEME P 1 3 0000", "THE N 1 A", "theme SAVE 1"]

    def test_the_words_of_the_firmware_in_one_spelling(self):
        for word in self.GOOD:
            self.assertEqual(build_set(":DECode", word).data, b":DECode " + word.encode(), word)
        for word in self.BAD:
            with self.assertRaises(BadArgument, msg=repr(word)):
                build_set(":DECode", word)

    def test_every_word_fits_the_35_characters_and_passes_the_gate(self):
        longest = ["THEme P 8 13 FFFFFFFFFFFF", "THEme P 8 3 FFFFFFFFFFFF", "THEme N 8 " + "M" * 15, "THEme DEL 8",
                   "THEme SAVE 8", "THEme 15"]
        for word in self.GOOD + longest:
            data = build_set(":DECode", word).data
            self.assertLessEqual(len(data), gate.MAX_LEN, word)
            self.assertEqual(gate.check(data), (":DECode", "set", word))
        self.assertEqual(len(b":DECode THEme P 8 13 FFFFFFFFFFFF"), 33)
        self.assertEqual(len(b":DECode THEme N 8 MMMMMMMMMMMMMMM"), 33)
        for data in (b":DECode THEme P 8 13 FFFFFFFFFFFFFFFF", b":DECode THEme PUT 8 13 FFFFFFFFFFFF0",
                     b":DECode THEme NAME 8 MMMMMMMMMMMMMMM"):
            with self.assertRaisesRegex(GateError, "characters", msg=data):
                gate.check(data)

    def test_the_gate_refuses_names_it_would_not_send(self):
        for data in (b":DECode THEme N 1 Bob's", b":DECode THEme N 1 a;b", b":DECode THEme N 1 a#b",
                     b":DECode THEme N 1 a_b", b":DECode THEme N 1 {x}", b":DECode THEme N 1 a  b"):
            with self.assertRaises(GateError, msg=data):
                gate.check(data)

    def test_samples_cover_every_word(self):
        samples = table.sample_arguments(TABLE[":DECode"])
        self.assertEqual(sorted(int(a.split()[1]) for a in samples if a.split()[:1] == ["THEme"] and a.split()[1].isdigit()),
                         list(range(16)))
        for word in ("P", "N", "SAVE", "DEL"):
            self.assertTrue([a for a in samples if a.startswith(f"THEme {word} ")], word)
        for a in samples:
            build_set(":DECode", a)

    def test_slot_words_are_never_merged_and_a_choice_still_is(self):
        def key(word):
            return build_set(":DECode", word).merge_key
        self.assertEqual(key("THEme 3"), key("THEme 12"))
        for word in ("THEme P 1 3 0000", "THEme P 1 3 000011112222", "THEme N 1 A", "THEme SAVE 1", "THEme DEL 1"):
            self.assertIsNone(key(word), word)
        self.assertIsNotNone(key("COLour 5 F800"))
        self.assertIsNone(key("KEY 1"))

    def test_only_delete_asks_first(self):
        for s in range(1, 9):
            self.assertTrue(build_set(":DECode", f"THEme DEL {s}").caution)
            self.assertFalse(build_set(":DECode", f"THEme SAVE {s}").caution)
        for word in ("THEme 9", "THEme P 2 5 F800", "THEme N 2 Night"):
            self.assertFalse(build_set(":DECode", word).caution, word)
        for word in ("THEme SAVE 1", "THEme DEL 1", "THEme P 1 3 0000"):
            self.assertFalse(build_set(":DECode", word).final, word)

    def test_the_query(self):
        command = build_query(":DECode", "T")
        self.assertEqual((command.data, command.kind, command.arg), (b":DECode? T", table.QUERY, "T"))
        self.assertFalse(command.caution or command.final)
        self.assertIsNone(command.merge_key)
        self.assertEqual(command.needs, table.PATCH_OR_SAFE)
        self.assertEqual(TABLE[":DECode"].query_args[:6], ("M", "L", "T", "S", "C", "R"))   # C, R: tests/test_caps.py
        self.assertEqual(gate.check(b":DECode? T"), (":DECode", table.QUERY, "T"))
        for text in ("t", "THEme", "T 1", "TT", " T", "T "):
            with self.assertRaises((NotAllowed, BadArgument, GateError), msg=text):
                build_query(":DECode", text)
        for data in (b":DECode? t", b":DECode? THEme", b":DECode? T 1", b":DECode?T"):
            with self.assertRaises(GateError, msg=data):
                gate.check(data)


def reply(cur=0, used=None):
    """A `:DECode? T` reply as fw/decode_ui.c theme_report builds it; used: {slot: (colours text, name)}."""
    used = used or {}
    lines = [f"# themes cur={cur}"]
    for s in range(1, 9):
        lines.append(f"# own {s} used=1 c={used[s][0]} name={used[s][1]}" if s in used else f"# own {s} used=0")
    return "\n".join(lines + ["# end"]) + "\n"


class Parser(unittest.TestCase):
    def test_empty_slots(self):
        r = parsers.parse_theme_list(reply())
        self.assertEqual(r.current, 0)
        self.assertEqual([(o.slot, o.used, o.colours, o.name) for o in r.slots], [(s, False, (), "") for s in range(1, 9)])

    def test_used_slots_and_names_with_blanks(self):
        r = parsers.parse_theme_list(reply(9, {2: (STOCK_C, "Night shift 2.0"), 8: ("0000," * 12 + "FFFF", "Own 8")}))
        self.assertEqual(r.current, 9)
        self.assertEqual((r.slot(2).used, r.slot(2).name, r.slot(2).colours), (True, "Night shift 2.0", THEME_STOCK))
        self.assertEqual((r.slot(8).colours[-1], r.slot(8).name), (0xFFFF, "Own 8"))
        self.assertFalse(r.slot(1).used)

    def test_what_the_scope_keeps_of_a_hand_made_file(self):
        """A file copied onto the drive may carry any printable name; the firmware keeps 15 characters."""
        r = parsers.parse_theme_list(reply(3, {1: (STOCK_C, "Bob's (#1) ?!")}))
        self.assertEqual(r.slot(1).name, "Bob's (#1) ?!")

    def test_bytes_and_crlf(self):
        text = reply(15, {8: (STOCK_C, "x")}).replace("\n", "\r\n").encode("ascii")
        r = parsers.parse_theme_list(text)
        self.assertEqual((r.current, r.slot(8).name), (15, "x"))

    def test_what_is_no_theme_list(self):
        good = reply(1, {3: (STOCK_C, "A")})
        for text in ("", None, 5, "# proto=DMX status=none theme=0 build=28915367\n# end\n",    # an older build
                     "# safe mode: patch off until power-off build=29185394\n# end\n", "# dmm off mode=0\n# end\n",
                     good.replace("# end\n", ""),                                       # cut short
                     good.replace("# own 8 used=0\n", ""),                              # a slot missing
                     good.replace("# own 2 used=0\n# own 3", "# own 3 used=0\n# own 2"),  # out of order
                     good.replace("cur=1", "cur=16"), good.replace("cur=1", "cur=x"),
                     good.replace(STOCK_C, STOCK_C[:-5]),                               # 12 colours
                     good.replace(STOCK_C, STOCK_C.replace("3A0C", "3A0")),
                     good.replace("used=1 c=", "used=2 c="), good.replace("# own 5 used=0", "# own 5 used=1"),
                     good + "# own 9 used=0\n"):
            with self.assertRaises(ParseError, msg=repr(text)):
                parsers.parse_theme_list(text)


class Simulator(unittest.TestCase):
    def setUp(self):
        self.sim = SimScope(build=NEW)

    def tearDown(self):
        self.assertEqual(self.sim.crashes, [])
        self.assertEqual(self.sim.rejected, [])

    def themes(self, sim=None):
        return parsers.parse_theme_list(ask(sim or self.sim, b":DECode? T"))

    def feed(self, *words):
        for word in words:
            self.sim.feed(b":DECode " + word.encode())

    def test_the_build_that_first_has_them(self):
        self.assertEqual(THEME_BUILD, 29184522)
        self.assertEqual(ask(self.sim, b":DECode? T"), reply())

    def test_choose_any_of_the_sixteen(self):
        for n in (5, 15, 8, 0, 12):
            self.feed(f"THEme {n}")
            self.assertEqual((self.themes().current, parsers.parse_decode_report(ask(self.sim, b":DECode?")).theme), (n, n))
        for ignored in ("THEme 16", "THEme 99", "THEme 1 1", "THEme x", "THEme"):
            self.feed(ignored)
            self.assertEqual(self.themes().current, 12, ignored)

    def test_put_starts_an_empty_slot_as_stock_and_changes_the_colours(self):
        self.feed("THEme P 2 5 F800")
        slot = self.themes().slot(2)
        expected = list(THEME_STOCK)
        expected[2] = 0xF800
        self.assertEqual((slot.used, slot.name, list(slot.colours)), (True, "Own 2", expected))
        self.feed("THEme P 2 13 00010002FFFF", "THEme P 2 3 1234")
        expected[10:13], expected[0] = [1, 2, 0xFFFF], 0x1234
        self.assertEqual(list(self.themes().slot(2).colours), expected)

    def test_the_firmware_takes_more_than_the_table_builds(self):
        """PUT and NAME in full, lower-case hex, four colours, several blanks: the firmware reads them all
        (with the short path `:DEC`, the one way four colours fit the 35 characters)."""
        for word in (b"THEme PUT 4 3 aaaa000100020003", b"THEme put 4 13 000B000C000D", b"THEme NAME 4  Long name here!!"):
            self.assertLessEqual(len(b":DEC " + word), 35)
            self.sim.feed(b":DEC " + word)
        slot = self.themes().slot(4)
        self.assertEqual(slot.colours[:4], (0xAAAA, 1, 2, 3))
        self.assertEqual(slot.colours[10:13], (0xB, 0xC, 0xD))
        self.assertEqual(slot.name, "Long name here!")
        self.sim.feed(b":DECode THEme P 4 3 0001000200030004")         # 36 characters: the scope's queue drops it
        self.assertEqual(self.themes().slot(4).colours[0], 0xAAAA)
        self.sim.rejected.clear()

    def test_malformed_changes_nothing(self):
        before = ask(self.sim, b":DECode? T")
        for word in ("THEme P 1 3 F80", "THEme P 1 3 F8000", "THEme P 1 3 G800", "THEme P 1 2 F800", "THEme P 1 16 F800",
                     "THEme P 1 14 000011112222", "THEme P 9 3 F800", "THEme P 0 3 F800", "THEme P 1 3", "THEme P 1",
                     "THEme P13 F800", "THEme P 1 3F800", "THEme P 1 3 00001111222233334444", "THEme N 1", "THEme N 1 ",
                     "THEme N 9 x", "THEme N1 x", "THEme SAVE 1 1", "THEme SAVE", "THEme DEL 9", "THEme X 1", "THEme Q"):
            self.feed(word)
            self.assertEqual(ask(self.sim, b":DECode? T"), before, word)
        self.assertEqual(self.sim.theme_files, {})

    def test_save_writes_the_file_and_a_restart_reads_it_back(self):
        self.feed("THEme N 3 Night 2", "THEme P 3 3 0821F8000000", "THEme SAVE 3", "THEme 10")
        self.assertEqual(set(self.sim.theme_files), {3})
        data = json.loads(self.sim.theme_files[3])
        self.assertEqual((data["format"], data["version"], data["name"], data["author"]), ("hds2202s-theme", 1, "Night 2", ""))
        self.assertEqual((data["colours"]["3"], data["colours"]["4"], data["colours"]["5"]), ("#080408", "#FF0000", "#000000"))
        self.feed("THEme N 3 Changed", "THEme P 3 3 FFFF")       # in RAM only: gone after the restart
        self.sim.restart()
        r = self.themes()
        self.assertEqual((r.current, r.slot(3).name, r.slot(3).colours[:3]), (10, "Night 2", (0x0821, 0xF800, 0)))
        self.assertEqual([s.slot for s in r.slots if s.used], [3])

    def test_save_of_an_empty_slot_writes_nothing(self):
        self.feed("THEme SAVE 5")
        self.assertEqual(self.sim.theme_files, {})

    def test_delete_empties_the_slot_and_its_file(self):
        self.feed("THEme N 6 Gone", "THEme SAVE 6", "THEme 13", "THEme DEL 6")
        r = self.themes()
        self.assertEqual((r.slot(6).used, self.sim.theme_files[6], r.current), (False, "", 13))
        self.sim.restart()
        self.assertFalse(self.themes().slot(6).used)

    def test_the_file_is_the_editor_s_format_and_what_it_holds_comes_back(self):
        with open(helpers.os.path.join(helpers.PROJECT, "themes", "matrix.json"), encoding="utf-8") as f:
            text = f.read()
        self.sim.theme_files[1] = text
        self.sim.theme_files[2] = "not a theme"
        self.sim.theme_files[4] = text.replace('"name": "Matrix"', '"name": ""')
        self.sim.restart()
        r = self.themes()
        self.assertEqual((r.slot(1).name, r.slot(2).used, r.slot(4).name), ("Matrix", False, "Own 4"))
        self.assertEqual(theme_parse(theme_json({"c": list(r.slot(1).colours), "name": "Matrix"}))["c"],
                         list(r.slot(1).colours))                  # 565 -> file -> 565 is exact
        self.assertEqual(theme_json({"c": list(r.slot(1).colours), "name": 'a"b\\c'}).count('"a\\"b\\\\c"'), 1)

    def test_an_older_build_knows_five_themes_and_no_slots(self):
        sim = SimScope(build=OLD)
        for word in (b"THEme 4", b"THEme 7", b"THEme 12", b"THEme N 1 x", b"THEme P 1 3 F800", b"THEme SAVE 1"):
            sim.feed(b":DECode " + word)
        self.assertEqual(parsers.parse_decode_report(ask(sim, b":DECode?")).theme, 4)
        text = ask(sim, b":DECode? T")
        self.assertTrue(text.startswith("# proto="), text)          # its report, as for any other text
        self.assertEqual((sim.theme_slots, sim.theme_files, sim.crashes), ([None] * 8, {}, []))

    def test_safe_mode_answers_with_its_line(self):
        sim = SimScope(firmware="safe", build=NEW)
        self.assertTrue(ask(sim, b":DECode? T").startswith("# safe mode"))
        sim.feed(b":DECode THEme N 1 x")
        self.assertEqual(sim.theme_slots, [None] * 8)


class FirmwareSource(unittest.TestCase):
    """fw/decode_ui.c and fw/theme.h are the document for these words: their rules, read from the files."""

    def test_the_rules_the_table_and_the_simulator_follow(self):
        source = helpers.os.path.join(helpers.PROJECT, "fw", "decode_ui.c")
        header = helpers.os.path.join(helpers.PROJECT, "fw", "theme.h")
        if not (helpers.os.path.exists(source) and helpers.os.path.exists(header)):
            self.skipTest("fw/decode_ui.c or fw/theme.h not found")
        with open(source, encoding="utf-8", errors="replace") as f:
            text = " ".join(f.read().split())
        with open(header, encoding="utf-8", errors="replace") as f:
            head = " ".join(f.read().split())
        for line in ("#define THEME_BUILTIN 8", "#define THEME_OWN 8", "#define THEME_COUNT (THEME_BUILTIN + THEME_OWN)",
                     "char name[16];"):
            self.assertIn(line, head)
        for line in ("if (c != 'p' && c != 'n' && c != 's' && c != 'd') return;",          # the first letter only
                     "n = arg_num(&w, 1); if (n < 1 || n > THEME_OWN) return;",           # slot 1..8
                     "for (; w[0] && k < 4; k++, w += 4) {",                              # up to 4 colours
                     "if (!k || *w || e + k - 1u > 15u) return;",                         # inside e..15
                     "for (; w[k] && k < sizeof name - 1; k++) name[k] = w[k] >= 0x20 && w[k] <= 0x7E ? w[k] : '?';",
                     "else if ((FW_SCPI_ARG[0] | 0x20) == 't') theme_report();",
                     'reply_str("# themes cur=");', 'reply_str(" used=0");', 'reply_str(" used=1 c=");',
                     'reply_str(" name=");', 'reply_str("\\n# end\\n");'):
            self.assertIn(line, text)


class OverTheLink(helpers.LinkCase):
    def test_a_whole_theme_in_order_then_the_list(self):
        link, sim = self.make(SimScope(build=NEW), connect=False)
        words = ["THEme N 8 Night shift 2.0", "THEme P 8 3 000100020003", "THEme P 8 6 000400050006",
                 "THEme P 8 9 000700080009", "THEme P 8 12 000A000B000C", "THEme P 8 15 000D", "THEme SAVE 8",
                 "THEme P 8 3 FFFF", "THEme 15"]
        futures = [link.set(":DECode", w) for w in words]              # all queued before the link runs
        link.connect()
        for f in futures:
            f.result(WAIT)
        sets = [p.decode() for p in sim.received if p.startswith(b":DECode ") and not p.endswith(b"?")]
        self.assertEqual(sets, [":DECode " + w for w in words])          # nothing merged, nothing reordered
        r = parsers.parse_theme_list(link.query(":DECode", "T").result(WAIT))
        self.assertEqual((r.current, r.slot(8).name, r.slot(8).colours), (15, "Night shift 2.0", (0xFFFF, *range(2, 14))))
        self.assertEqual(json.loads(sim.theme_files[8])["colours"]["3"], "#000008")     # saved before the last P
        self.assertEqual(sim.crashes, [])

    def test_delete_needs_the_confirmation(self):
        link, sim = self.make(SimScope(build=NEW))
        with self.assertRaises(ConfirmationRequired):
            link.set(":DECode", "THEme DEL 1")
        link.set(":DECode", "THEme DEL 1", confirmed=True).result(WAIT)
        self.assertEqual(sim.theme_files, {1: ""})


if __name__ == "__main__":
    unittest.main()
