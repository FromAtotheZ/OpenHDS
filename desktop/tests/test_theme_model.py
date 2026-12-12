"""The model of the Themes page (scopeapp.scopethemes, scopeapp.themescreens; no Qt): the built-in themes
against the firmware and the files of themes/, the editor's words and screens against
tools/theme_editor.html, the colour arithmetic, the file format, the warnings, and every command word
the page builds against the table and the gate."""
import json
import os
import re
import sys
import tempfile
import unittest

import helpers
from scopelink import gate, parsers
from scopelink.table import build_set
from scopeapp import scopethemes as st, themescreens

THEMES_DIR = os.path.join(helpers.PROJECT, "themes")
EDITOR = os.path.join(helpers.PROJECT, "tools", "theme_editor.html")
THEME_C = os.path.join(helpers.PROJECT, "fw", "theme.c")
STOCK_565 = (0x3A0C, 0x10A3, 0xFF20, 0x6E3E, 0x07E0, 0xCE9B, 0xF8E0, 0x4A69, 0x2187, 0x7431, 0xFBE4, 0x17DE, 0xB9F7)


def editor_html():
    if not os.path.isfile(EDITOR):
        raise unittest.SkipTest("tools/theme_editor.html not found")
    with open(EDITOR, encoding="utf-8") as f:
        return f.read()


class Colours(unittest.TestCase):
    def test_rgb565_and_back(self):
        for colour, value in (("#FFFFFF", 0xFFFF), ("#384060", 0x3A0C), ("#F8E400", 0xFF20), ("#000000", 0),
                              ("#F8FCF8", 0xFFFF), ("#FF0000", 0xF800), ("#00FF00", 0x07E0), ("#0000FF", 0x001F),
                              ("#070307", 0), ("#080408", 0x0821)):
            self.assertEqual(st.rgb565(colour), value, colour)
        self.assertEqual(st.expand565(0xFFFF), "#FFFFFF")              # the firmware's file: top bits repeated
        self.assertEqual(st.expand565(0x0821), "#080408")
        self.assertEqual(st.shown565(0xFFFF), (0xF8, 0xFC, 0xF8))     # the screen: zeros below
        for value in range(0, 65536, 97):
            self.assertEqual(st.rgb565(st.expand565(value)), value)    # 565 -> file -> 565 is exact
        for bad in ("#12345", "123456", "#GG0000", None, 5):
            with self.assertRaises(ValueError):
                st.rgb565(bad)

    def test_typed_colours(self):
        self.assertEqual(st.read_colour("f8e400"), "#F8E400")
        self.assertEqual(st.read_colour(" #abc "), "#AABBCC")
        for bad in ("", "#12", "#1234567", "red", None):
            self.assertIsNone(st.read_colour(bad), bad)


class BuiltIn(unittest.TestCase):
    def test_eight_in_the_order_of_the_scope(self):
        self.assertEqual([t.name for t in st.BUILTIN], ["Stock", "Matrix", "Synthwave", "Vaporwave", "Game Boy", "Amber",
                                                        "Ice", "High contrast"])
        self.assertEqual(st.BUILTIN[0].values, STOCK_565)

    def test_they_are_the_files_of_themes(self):
        if not os.path.isdir(THEMES_DIR):
            self.skipTest("themes/ not found")
        for theme, name in zip(st.BUILTIN, st.BUILTIN_FILES):
            from_file = st.load_file(os.path.join(THEMES_DIR, name))
            self.assertEqual(from_file.colours, theme.colours, name)

    def test_they_are_the_palettes_of_the_firmware(self):
        if not os.path.isfile(THEME_C):
            self.skipTest("fw/theme.c not found")
        with open(THEME_C, encoding="utf-8") as f:
            src = f.read()
        table = re.search(r"PALETTE\[THEME_BUILTIN\]\[13\] = \{(.*?)\n\};", src, re.S).group(1)
        rows = [tuple(int(v, 16) for v in re.findall(r"0x([0-9A-Fa-f]{4})", row)) for row in re.findall(r"\{([^{}]*)\}", table)]
        self.assertEqual(rows, [t.values for t in st.BUILTIN])
        names = re.search(r"name\[THEME_BUILTIN\] = \{([^}]*)\}", src).group(1)
        self.assertEqual(re.findall(r'"([^"]*)"', names), [t.name for t in st.BUILTIN])

    def test_names_of_theme_numbers(self):
        self.assertEqual(st.theme_number_name(5), "Amber")
        self.assertEqual(st.theme_number_name(9), "Own 2")
        lines = ["# themes cur=9"] + [f"# own {s} used=0" for s in range(1, 9)] + ["# end"]
        lines[2] = "# own 2 used=1 c=" + ",".join("%04X" % v for v in STOCK_565) + " name=Night 2"
        themes = parsers.parse_theme_list("\n".join(lines))
        self.assertEqual(st.theme_number_name(9, themes), "Night 2")
        self.assertEqual(st.theme_number_name(10, themes), "Own 3 (empty: Stock colours)")
        self.assertEqual(st.from_slot(themes.slot(2)).values, STOCK_565)

    def test_presets_are_the_other_files(self):
        if not os.path.isdir(THEMES_DIR):
            self.skipTest("themes/ not found")
        presets = st.load_presets(THEMES_DIR)
        names = [t.name for t, _ in presets]
        self.assertEqual(names, sorted(names, key=str.lower))
        self.assertNotIn("Matrix", names)
        self.assertNotIn("Amber terminal", names)                      # the built-in Amber
        self.assertIn("Lava", names)
        self.assertEqual(len(presets), len([n for n in os.listdir(THEMES_DIR) if n.endswith(".json")]) - 8)
        self.assertEqual(st.load_presets(os.path.join(THEMES_DIR, "no such folder")), [])


class TheEditorPage(unittest.TestCase):
    """The page's words and screens are the editor's (tools/theme_editor.html): the two stay equal."""

    def test_what_each_entry_paints(self):
        html = editor_html()
        found = {}
        for n, title, rest in re.findall(r"\n\s*(\d+): \[\"([^\"]+)\", (UNMAPPED|\"[^\"]*\")\]", html):
            found[int(n)] = (title, st.UNMAPPED if rest == "UNMAPPED" else rest[1:-1])
        self.assertEqual(found, st.INFO)
        self.assertIn('const UNMAPPED = "' + st.UNMAPPED + '";', html)

    def test_the_screens(self):
        html = editor_html()
        block = re.search(r'<script type="application/json" id="screens">(.*?)</script>', html, re.S).group(1)
        self.assertEqual(json.loads(block), themescreens.RAW)

    def test_the_maps(self):
        for key in themescreens.KEYS:
            m = themescreens.index_map(key)
            self.assertEqual(len(m), 320 * 240)
            self.assertLessEqual(max(m), 15)
        scope = themescreens.index_map("scope")
        self.assertEqual(scope[100 * 320 + 10], 10)                     # the plot frame (compose.py plot_pixel)
        self.assertEqual(scope[24 * 320 + 35], 1)                       # a grid dot: the fixed white
        self.assertEqual(themescreens.used("test"), frozenset(range(1, 16)))
        side = themescreens.index_map("side")
        self.assertEqual(side[:22 * 320], scope[:22 * 320])             # the list is laid over the scope screen below y 22
        self.assertNotEqual(side, scope)
        with self.assertRaises(ValueError):
            themescreens.decode_runs("a10", 9)
        with self.assertRaises(ValueError):
            themescreens.decode_runs("a5q", 6)

    def test_the_readability_checks(self):
        html = editor_html()
        for line in ('pair(1, 3, 4.5, 3, "White text on colour 3"', 'pair(1, 4, 4.5, 4, "White text on colour 4"',
                     'pair(2, 5, 4.5, 5, "Black text on colour 5"', 'pair(2, 6, 4.5, 6, "Black text on colour 6"',
                     'pair(2, 7, 4.5, 7, "Black text on colour 7"', 'pair(5, 2, 3, 5, "Colour 5 on black"',
                     'pair(6, 2, 3, 6, "Colour 6 on black"', "min: 10, ok: apart >= 10"):
            self.assertIn(line, html)


class Files(unittest.TestCase):
    def test_round_trip_in_the_editor_s_layout(self):
        theme = st.BUILTIN[1].with_name("Night 2")
        text = st.file_text(theme)
        self.assertTrue(text.startswith('{\n  "format": "hds2202s-theme",\n  "version": 1,\n  "name": "Night 2",\n'
                                        '  "author": "",\n  "colours": {\n    "3": "#0B3B17",\n'), text)
        self.assertTrue(text.endswith('    "15": "#9AFF9A"\n  }\n}\n'))
        self.assertEqual(st.parse_file_text(text), theme)
        folder = tempfile.TemporaryDirectory(prefix="themes_")
        self.addCleanup(folder.cleanup)
        path = os.path.join(folder.name, st.file_name(theme.name))
        self.assertTrue(path.endswith("night-2.json"))
        st.save_file(path, theme)
        self.assertEqual(st.load_file(path), theme)

    def test_a_file_the_scope_reads_right(self):
        """The scope reads at most 511 bytes of a theme file (fw/decode_ui.c theme_read: more is cut off, and the
        theme then fails without a word), takes no \\u escapes (fw/theme.c js_str: `\\x` is x, so "Caf\\u00e9" shows
        "Cafu00e9") and shows 15 printable ASCII characters of a name. So a file written here names the theme as the
        page keeps a name (clean_name), is UTF-8 without escapes, and cuts an author that would not fit."""
        def scope_name(raw):                    # what js_str and theme_parse make of "name" in the first 511 bytes
            raw = raw[:511]
            at = raw.index(b'"', raw.index(b":", raw.index(b'"name"') + 6)) + 1
            out = ""
            while raw[at] != 0x22:
                at += raw[at] == 0x5C
                out += chr(raw[at]) if 0x20 <= raw[at] <= 0x7E else "?"
                at += 1
            return out[:15]
        for name, author in (("Café", ""), ("Night", "Zoë Ångström"), ("123456789012345", "é" * 25),
                             ("123456789012345", "😀" * 60), ("x" * 60, '"' * 60), ('Bob\'s "best"', "\\" * 60)):
            theme = st.Theme(name, st.STOCK.colours, author)
            raw = st.file_text(theme).encode("utf-8")
            self.assertLessEqual(len(raw), st.SCOPE_FILE_MAX, f"{name!r} {author[:5]!r}")
            self.assertEqual(st.SCOPE_FILE_MAX, 511)
            self.assertNotIn(b"\\u", raw)
            back = st.parse_file_text(raw.decode("utf-8"))
            self.assertEqual((back.name, back.colours), (st.clean_name(name).strip(), theme.colours))
            self.assertEqual(scope_name(raw), back.name)
            self.assertTrue(author.startswith(back.author), f"{back.author!r}")
        whole = st.Theme("Night", st.STOCK.colours, "Zoë Ångström")
        self.assertEqual(st.parse_file_text(st.file_text(whole)).author, "Zoë Ångström")     # what fits is kept as it is

    def test_the_file_the_scope_writes_is_one(self):
        from scopelink.sim import theme_json
        theme = st.parse_file_text(theme_json({"c": list(STOCK_565), "name": "On the scope"}))
        self.assertEqual((theme.name, theme.values), ("On the scope", STOCK_565))

    def test_the_same_checks_as_theme_apply(self):
        tools = os.path.join(helpers.PROJECT, "tools")
        if not os.path.isfile(os.path.join(tools, "theme_apply.py")):
            self.skipTest("tools/theme_apply.py not found")
        sys.path.insert(0, tools)
        self.addCleanup(sys.path.remove, tools)
        import theme_apply
        good = st.file_text(st.STOCK)
        data = json.loads(good)
        variants = [good, "﻿" + good, good.replace('"author": ""', '"author": "Me"'), "{}", "[]", "not json",
                    good.replace('"version": 1', '"version": 2'), good.replace('"version": 1', '"version": "1"'),
                    good.replace('"format": "hds2202s-theme"', '"format": "other"'), good.replace('"Stock"', '""'),
                    good.replace('"Stock"', '"' + "x" * 61 + '"'), good.replace('"#384060"', '"#38406"'),
                    good.replace('"#384060"', '"384060"'), good.replace('"3": "#384060",', ""),
                    good.replace('"3": "#384060"', '"2": "#384060"'), good.replace('"name"', '"title"'),
                    good.replace('"author": "",', '"author": "", "extra": 1,'),
                    json.dumps({**data, "colours": {**data["colours"], "16": "#000000"}}),
                    good.replace('"author": ""', '"author": 5'), good.replace('"#384060"', '"#38406g"'),
                    '{"format": "hds2202s-theme", "format": "hds2202s-theme"}']
        for text in variants:
            try:
                expected = theme_apply.parse_theme(text)
            except theme_apply.ThemeError:
                with self.assertRaises(st.ThemeFileError, msg=text[:80]):
                    st.parse_file_text(text)
                continue
            theme = st.parse_file_text(text)
            self.assertEqual((theme.name, theme.author, theme.colours),
                             (expected["name"], expected["author"], tuple(expected["colours"][n] for n in st.ENTRIES)))

    def test_every_preset_file_loads(self):
        if not os.path.isdir(THEMES_DIR):
            self.skipTest("themes/ not found")
        for name in os.listdir(THEMES_DIR):                       # the theme files; README and pictures beside them
            if name.endswith(".json"):
                st.load_file(os.path.join(THEMES_DIR, name))

    def test_what_is_no_file(self):
        with self.assertRaisesRegex(st.ThemeFileError, "cannot read"):
            st.load_file(os.path.join(THEMES_DIR, "no-such-theme.json"))


class Names(unittest.TestCase):
    def test_what_can_go_to_the_scope(self):
        for name in ("Night", "Night shift 2.0", "a+b-c.d", "123456789012345", "X"):
            self.assertEqual(st.name_problem(name), "", name)
        for name, words in (("", "name first"), ("1234567890123456", "15 characters"), (" Night", "start or the end"),
                            ("Night ", "start or the end"), ("two  blanks", "One blank"), ("Bob's", "\"'\""),
                            ("a_b", "'_'"), ("café", "use letters"), ("a#b", "'#'"), ("a;b", "';'")):
            self.assertIn(words, st.name_problem(name), name)
        self.assertEqual(st.clean_name("Café \t night shift 2.0 and more"), "Caf  night shif")


class Readability(unittest.TestCase):
    def test_the_built_in_themes(self):
        for theme in st.BUILTIN:
            checks = st.readability(theme)
            self.assertEqual(len(checks), 8, theme.name)
        stock = {c.title: c for c in st.readability(st.STOCK)}
        self.assertTrue(stock["Colour 5 on black"].ok)
        self.assertGreater(stock["Colour 5 on black"].value, 10)

    def test_what_fails(self):
        theme = st.STOCK.with_colour(5, "#000000").with_colour(6, "#101010")
        bad = [c for c in st.readability(theme) if not c.ok]
        self.assertEqual(sorted(c.title for c in bad), ["Black text on colour 5", "Black text on colour 6",
                                                         "Colour 5 beside colour 6", "Colour 5 on black", "Colour 6 on black"])
        flags = st.warnings_by_entry(bad)
        self.assertEqual(sorted(flags), [5, 6])
        self.assertTrue(any("Almost as light as colour 6" in text for text in flags[5]), flags[5])
        on_black = next(c for c in bad if c.title == "Colour 5 on black")
        self.assertEqual((on_black.measured, on_black.wanted), ("1.0:1", "3:1"))

    def test_rounded_down(self):
        check = st.Check("contrast", 1, 3, 4.4999, 4.5, "t", "p", (3,))
        self.assertFalse(check.ok)
        self.assertEqual(check.measured, "4.4:1")


class Words(unittest.TestCase):
    def test_a_whole_theme_is_a_name_and_five_puts(self):
        words = st.theme_words(8, st.BUILTIN[6].with_name("Night shift 2.0"))
        self.assertEqual(len(words), 6)
        self.assertEqual(words[0], "THEme N 8 Night shift 2.0")
        self.assertEqual([w.split()[3] for w in words[1:]], ["3", "6", "9", "12", "15"])
        self.assertEqual(words[1], "THEme P 8 3 " + "".join("%04X" % v for v in st.BUILTIN[6].values[:3]))

    def test_runs_of_neighbours(self):
        self.assertEqual(st.put_words(2, {5: 0xF800}), ["THEme P 2 5 F800"])
        self.assertEqual(st.put_words(2, {9: 1, 5: 2, 6: 3, 7: 4, 8: 5, 15: 6}),
                         ["THEme P 2 5 000200030004", "THEme P 2 8 00050001", "THEme P 2 15 0006"])
        self.assertEqual(st.put_words(1, {}), [])

    def test_every_word_the_page_builds_passes_the_table_and_the_gate(self):
        longest = st.BUILTIN[0].with_name("W" * 15)
        words = [st.use_word(n) for n in range(16)]
        for slot in range(1, 9):
            words += st.theme_words(slot, longest) + [st.save_word(slot), st.delete_word(slot)]
            words += st.put_words(slot, {e: 0xFFFF for e in st.ENTRIES if e % 2})
        for word in words:
            command = build_set(st.PATH, word)
            self.assertLessEqual(len(command.data), gate.MAX_LEN, word)
            self.assertEqual(gate.check(command.data), (st.PATH, "set", word))
            if word.split()[1] in ("P", "N", "SAVE", "DEL"):
                self.assertIsNone(command.merge_key, word)           # each one counts, in its place
        self.assertTrue(build_set(st.PATH, st.delete_word(3)).caution)

    def test_the_build(self):
        from scopelink.link import Firmware, Identity
        def ident(build, patch=True):
            return Identity("OWON,HDS2202S,x,V2.5.1", "HDS2202S_LS", Firmware.PATCHED, build, patch, False, False)
        self.assertTrue(st.has_themes(ident(29184522)))
        self.assertTrue(st.has_themes(ident(29185394)))
        self.assertFalse(st.has_themes(ident(29184521)))
        self.assertFalse(st.has_themes(ident(29185394, patch=False)))     # safe mode or a refused build
        self.assertFalse(st.has_themes(ident(None)))
        self.assertFalse(st.has_themes(None))


if __name__ == "__main__":
    unittest.main()
