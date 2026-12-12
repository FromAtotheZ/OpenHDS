"""The Themes page on the simulated scope: what it reads and when, what each button sends (in order,
within the 35 characters), what it refuses, and what is on show. Nothing here can reach a real scope
(app_helpers)."""
import json
import os
import tempfile

import app_helpers as ah

from scopeapp import scopethemes as st, simbench, themes as themes_mod
from scopelink import gate
from test_app_gui import BenchCase

NEW, OLD = 29185394, 28915367


def sent(sim):
    return [p.decode("ascii") for p in sim.received]


def theme_sets(sim):
    return [c for c in sent(sim) if c.startswith(":DECode THEme")]


def own_file(theme):
    return st.file_text(theme)


class ThemesCase(BenchCase):
    def make(self, build=NEW, yes=True, files=None, current=0, **kw):
        sim = simbench.BenchSim(realistic=False, build=build, **kw)
        for slot, theme in (files or {}).items():
            sim.theme_files[slot] = own_file(theme)
        sim.theme_load()
        sim.dec["theme"] = current
        bench, sim = self.make_bench(sim)
        self.answer = yes
        bench.confirm = lambda title, text: (bench.asked.append(title), self.answer)[1]
        return bench, sim

    def to_page(self, bench, read=True):
        bench.window.nav.display["themes"].click()
        if read and bench.themes.supported:
            self.settle(bench)
            self.assertIsNotNone(bench.themes.themes)
        return bench.themes, bench.window.themes

    def settle(self, bench):
        t = bench.themes
        ah.pump(lambda: not (t.busy or t.reading or t.in_flight) and bench.client.outstanding == 0, "the themes to settle")


class Navigation(ThemesCase):
    def test_a_page_of_its_own_and_looking_sends_nothing(self):
        bench, sim = self.make()
        w = bench.window
        self.assertEqual(sorted(w.nav.display), ["themes"])
        self.assertEqual(w.nav.display["themes"].text(), "Themes")
        t, v = self.to_page(bench)
        self.assertEqual(w.page, "themes")
        self.assertIs(w.pages.currentWidget(), v)
        self.assertTrue(w.nav.display["themes"].isChecked())
        self.assertEqual(sent(sim).count(":DECode? T"), 1)          # read once when it comes on show
        w.nav.buttons["bench"].click()
        bench.window.nav.display["themes"].click()
        ah.pump_for(0.1)
        self.assertEqual(sent(sim).count(":DECode? T"), 1)          # not again on the same link
        self.assertEqual(theme_sets(sim), [])
        self.assertEqual(bench.client.sets, [])
        texts = v.texts()
        self.assertEqual(texts["slots"], ["empty"] * 8)
        self.assertEqual(texts["scope"], "on the scope: Stock (theme 0)")
        self.assertTrue(v.save_scope.isEnabled() and v.preview_button.isEnabled())

    def test_the_simulator_of_the_app_has_them(self):
        self.assertGreaterEqual(simbench.CURRENT_BUILD, st.THEME_BUILD)

    def test_compact_mode_keeps_the_preview_and_the_scope_side(self):
        bench, sim = self.make()
        t, v = self.to_page(bench)
        w = bench.window
        w.set_compact(True)
        self.assertIs(w.pages.currentWidget(), v)
        self.assertFalse(v.left.isVisibleTo(w) or v.middle.isVisibleTo(w) or w.nav.isVisibleTo(w))
        self.assertTrue(v.preview.isVisibleTo(w) and v.save_scope.isVisibleTo(w))
        w.set_compact(False)
        self.assertTrue(v.left.isVisibleTo(w) and v.middle.isVisibleTo(w) and w.nav.isVisibleTo(w))


class OlderFirmware(ThemesCase):
    def check_nothing_goes(self, bench, sim, words):
        t, v = self.to_page(bench, read=False)
        ah.pump_for(0.2)
        self.assertNotIn(":DECode? T", sent(sim))
        self.assertIn(words, v.texts()["why"])
        for button in (v.save_scope, v.preview_button, v.refresh, v.use, v.delete):
            self.assertFalse(button.isEnabled())
        self.assertFalse(t.refresh())
        self.assertFalse(t.use(3))
        self.assertFalse(t.start_preview(1))
        self.assertFalse(t.save_to_scope(1))
        self.assertEqual(theme_sets(sim), [])
        t.edit_builtin(1)                                           # the editor and files work without the scope
        self.assertEqual(t.edited, st.BUILTIN[1])

    def test_a_build_from_before_the_own_slots(self):
        bench, sim = self.make(build=OLD)
        self.check_nothing_goes(bench, sim, "they came with build 29184522")

    def test_the_stock_firmware(self):
        bench, sim = self.make(firmware="stock")
        self.check_nothing_goes(bench, sim, "they come with the patched firmware")

    def test_safe_mode(self):
        bench, sim = self.make(firmware="safe")
        self.check_nothing_goes(bench, sim, "safe mode")


class SaveAndDelete(ThemesCase):
    def test_save_to_scope_sends_a_name_five_colours_and_save_and_reads_it_back(self):
        bench, sim = self.make()
        t, v = self.to_page(bench)
        t.edit_builtin(1)
        t.set_name("Night shift 2.0")
        t.choose_slot(4)
        v.save_scope.click()
        self.settle(bench)
        words = theme_sets(sim)
        self.assertEqual(words, [":DECode " + w for w in st.theme_words(4, t.edited)] + [":DECode THEme SAVE 4"])
        self.assertEqual(len(words), 7)
        for word in words:
            self.assertLessEqual(len(word), gate.MAX_LEN, word)
        decode = [c for c in sent(sim) if c.startswith(":DEC")]       # (the bench's live trace may read the screen meanwhile)
        self.assertEqual(decode[-1], ":DECode? T")                  # the read-back closes it
        self.assertEqual(t.result[1], "ok", t.result)
        self.assertIn("Saved in own slot 4 as “Night shift 2.0”", t.result[0])
        on_drive = st.parse_file_text(sim.theme_files[4])
        self.assertEqual((on_drive.name, on_drive.values), ("Night shift 2.0", st.BUILTIN[1].values))
        self.assertEqual(v.texts()["slots"][3], "Night shift 2.0")
        self.assertEqual(bench.asked, [])                            # an empty slot: no question
        self.assertFalse(t.changed_from_base)
        sim.restart()                                                # off and on: the file is read again
        sim.theme_slots[3] = None
        sim.theme_load()
        t.refresh()
        self.settle(bench)
        self.assertEqual(t.themes.slot(4).name, "Night shift 2.0")

    def test_save_over_another_theme_asks_first(self):
        bench, sim = self.make(files={2: st.BUILTIN[3].with_name("Keep me")})
        t, v = self.to_page(bench)
        t.edit_builtin(5)
        t.choose_slot(2)
        self.answer = False
        self.assertFalse(t.save_to_scope())
        self.assertEqual((bench.asked, theme_sets(sim)), (["Replace an own theme"], []))
        self.assertIn("Cancel", t.result[0])
        self.answer = True
        self.assertTrue(t.save_to_scope())
        self.settle(bench)
        self.assertEqual(st.parse_file_text(sim.theme_files[2]).name, "Amber")
        bench.asked.clear()
        t.save_to_scope()                                            # the same theme again: nothing to ask
        self.settle(bench)
        self.assertEqual(bench.asked, [])

    def test_a_save_that_does_not_come_back_is_not_confirmed(self):
        bench, sim = self.make()
        t, v = self.to_page(bench)
        t.edit_builtin(2)
        original = sim._theme_command
        sim._theme_command = lambda w: None if w.startswith("N ") else original(w)     # a scope that loses the name
        t.save_to_scope(1)
        self.settle(bench)
        self.assertEqual(t.result[1], "bad")
        self.assertIn("Not confirmed: the slot is named “Own 1”", t.result[0])

    def test_names_the_scope_cannot_take(self):
        bench, sim = self.make()
        t, v = self.to_page(bench)
        v.name.setText("Bob's theme")
        v.name.textEdited.emit("Bob's theme")
        self.assertEqual(t.edited.name, "Bob's theme")
        bench._show_themes()
        self.assertFalse(v.save_scope.isEnabled())
        self.assertIn("does not carry", v.name_note.text())
        self.assertFalse(t.save_to_scope(1))
        self.assertEqual(theme_sets(sim), [])
        folder = tempfile.TemporaryDirectory(prefix="themes_")
        self.addCleanup(folder.cleanup)
        path = os.path.join(folder.name, "bob.json")
        self.assertTrue(t.save_file(path))                           # a file on the PC takes it
        self.assertEqual(st.load_file(path).name, "Bob's theme")
        t.set_name("A name far longer than fifteen")
        self.assertEqual(t.edited.name, "A name far long")

    def test_a_file_saved_here_fits_what_the_scope_reads(self):
        """A theme file from elsewhere with a long author outside ASCII: saved here, it stays within the 511 bytes the
        scope reads of a theme file, and the page says the author was cut."""
        bench, sim = self.make()
        t, v = self.to_page(bench)
        folder = tempfile.TemporaryDirectory(prefix="themes_")
        self.addCleanup(folder.cleanup)
        source, path = os.path.join(folder.name, "from-elsewhere.json"), os.path.join(folder.name, "saved.json")
        with open(source, "w", encoding="utf-8") as f:
            json.dump({"format": st.FORMAT, "version": 1, "name": "Café", "author": "東京の計測ラボ " * 7,
                       "colours": {str(n): st.STOCK.colour(n) for n in st.ENTRIES}}, f)
        self.assertTrue(t.open_file(source))
        self.assertTrue(t.save_file(path))
        with open(path, "rb") as f:
            raw = f.read()
        self.assertLessEqual(len(raw), 511)
        self.assertEqual(st.load_file(path).colours, st.STOCK.colours)
        self.assertEqual(t.result[1], "ok")
        self.assertIn("author", t.result[0])
        self.assertIn("511 bytes", t.result[0])

    def test_delete_asks_first_and_empties_slot_and_file(self):
        bench, sim = self.make(files={6: st.BUILTIN[4].with_name("Old one")}, current=13)
        t, v = self.to_page(bench)
        v._select("slot", 6)
        bench._show_themes()
        self.assertTrue(v.delete.isEnabled())
        self.answer = False
        v.delete.click()
        self.assertEqual((bench.asked, theme_sets(sim)), (["Delete an own theme"], []))
        self.answer = True
        v.delete.click()
        self.settle(bench)
        self.assertEqual(theme_sets(sim), [":DECode THEme DEL 6"])
        self.assertEqual((sim.theme_files[6], t.themes.slot(6).used), ("", False))
        self.assertIn("The scope shows Stock colours while the empty slot is chosen", t.result[0])


class UseAndPreview(ThemesCase):
    def test_use_a_built_in_theme_and_an_own_one(self):
        bench, sim = self.make(files={1: st.BUILTIN[6].with_name("Arctic")})
        t, v = self.to_page(bench)
        v._select("builtin", 5)
        v.use.click()
        self.settle(bench)
        self.assertEqual((sim.dec["theme"], t.current, t.result[1]), (5, 5, "ok"))
        v._select("slot", 1)
        v.use.click()
        self.settle(bench)
        self.assertEqual((sim.dec["theme"], theme_sets(sim)), (8, [":DECode THEme 5", ":DECode THEme 8"]))
        self.assertEqual(v.texts()["scope"], "on the scope: Arctic (theme 8)")
        v._select("slot", 2)                                         # an empty slot: nothing to use or delete
        bench._show_themes()
        self.assertFalse(v.use.isEnabled() or v.delete.isEnabled() or v.edit.isEnabled())

    def test_preview_follows_every_change_and_stop_puts_everything_back(self):
        keep = st.BUILTIN[3].with_name("Keep me")
        bench, sim = self.make(files={2: keep}, current=3)
        t, v = self.to_page(bench)
        file_before = sim.theme_files[2]
        t.edit_builtin(1)
        t.set_name("Trial")
        t.choose_slot(2)
        v.preview_button.click()
        self.settle(bench)
        self.assertEqual(t.preview, 2)
        self.assertEqual(theme_sets(sim), [":DECode " + w for w in st.theme_words(2, t.edited)] + [":DECode THEme 9"])
        self.assertEqual((sim.dec["theme"], sim.theme_slots[1]["name"]), (9, "Trial"))
        self.assertEqual(v.preview_button.text(), "Stop preview (slot 2)")
        before = len(theme_sets(sim))
        for k in range(20):                                          # a colour dialog being dragged
            t.set_colour(5, "#%02X0000" % (8 * k + 40))
        t.set_colour(9, "#00FF00")
        self.settle(bench)
        new = theme_sets(sim)[before:]
        self.assertLess(len(new), 20)                                # what came while one was on its way went together
        self.assertTrue(all(w.startswith(":DECode THEme P 2 ") for w in new), new)
        self.assertEqual(sim.theme_slots[1]["c"][5 - 3], st.rgb565("#C00000"))       # the last of the twenty
        self.assertEqual(sim.theme_slots[1]["c"][9 - 3], 0x07E0)
        v.name.setText("Trial 2")
        v.name.textEdited.emit("Trial 2")
        self.assertEqual(sim.theme_slots[1]["name"], "Trial")       # not at every key ...
        v.name.editingFinished.emit()
        self.settle(bench)
        self.assertEqual(sim.theme_slots[1]["name"], "Trial 2")     # ... when the field is left
        self.assertEqual(sim.theme_files[2], file_before)            # the file is not touched
        v.preview_button.click()                                     # Stop preview
        self.settle(bench)
        self.assertIsNone(t.preview)
        slot = sim.theme_slots[1]
        self.assertEqual((slot["name"], tuple(slot["c"]), sim.dec["theme"]), ("Keep me", keep.values, 3))
        self.assertEqual(t.result[1], "ok", t.result)
        self.assertIn("the scope shows Vaporwave again", t.result[0])
        for word in theme_sets(sim):
            self.assertLessEqual(len(word), gate.MAX_LEN, word)

    def test_preview_in_an_empty_slot_says_what_stays(self):
        bench, sim = self.make(current=1)
        t, v = self.to_page(bench)
        t.start_preview(5)
        self.settle(bench)
        t.stop_preview()
        self.settle(bench)
        self.assertEqual(sim.dec["theme"], 1)
        self.assertIn("Own slot 5 keeps the previewed colours in the scope's memory until it restarts", t.result[0])
        self.assertEqual(sim.theme_files, {})

    def test_save_during_a_preview_keeps_what_was_saved(self):
        bench, sim = self.make(files={3: st.BUILTIN[2].with_name("Old")}, current=0)
        t, v = self.to_page(bench)
        t.edit_builtin(6)
        t.set_name("New")
        t.start_preview(3)
        self.settle(bench)
        t.save_to_scope(3)
        self.settle(bench)
        self.assertEqual(t.result[1], "ok", t.result)
        t.stop_preview()
        self.settle(bench)
        self.assertEqual((sim.theme_slots[2]["name"], sim.dec["theme"]), ("New", 0))    # not put back: it was saved

    def test_use_during_a_preview_ends_it(self):
        bench, sim = self.make(files={1: st.BUILTIN[2].with_name("Mine")})
        t, v = self.to_page(bench)
        t.edit_builtin(7)
        t.start_preview(1)
        self.settle(bench)
        t.use(4)
        self.settle(bench)
        self.assertIsNone(t.preview)
        self.assertEqual((sim.dec["theme"], sim.theme_slots[0]["name"]), (4, "Mine"))

    def test_a_lost_link_ends_the_preview(self):
        bench, sim = self.make()
        t, v = self.to_page(bench)
        t.start_preview(1)
        self.settle(bench)
        sim.disappear()
        ah.pump(lambda: not bench.online, "the link to go")
        self.assertIsNone(t.preview)
        self.assertIsNone(t.themes)
        self.assertEqual(v.texts()["why"], themes_mod.NO_SCOPE)


class Editor(ThemesCase):
    def test_the_preview_is_drawn_with_the_theme(self):
        bench, sim = self.make()
        t, v = self.to_page(bench)
        t.set_colour(10, "#FF0000")                                 # the plot frame
        image = v.preview.image
        self.assertEqual(image.pixelColor(10, 100).getRgb()[:3], (0xF8, 0, 0))     # as the scope shows it
        self.assertEqual(image.pixelColor(35, 24).getRgb()[:3], st.WHITE)          # a grid dot: the fixed white
        t.choose_screen("test")
        self.assertEqual(v.screens.value, "test")
        self.assertFalse(v.colour_rows[9].tag.isVisible())          # the colour test shows every colour
        t.choose_screen("scope")
        self.assertFalse(v.colour_rows[9].tag.isHidden())          # entry 9 is not on the scope screen

    def test_typed_colours_and_the_colour_dialog(self):
        bench, sim = self.make()
        t, v = self.to_page(bench)
        row = v.colour_rows[7]
        row.hex.setText("12ab34")
        row.hex.editingFinished.emit()
        self.assertEqual(t.edited.colour(7), "#12AB34")
        row.hex.setText("nonsense")
        row.hex.editingFinished.emit()
        self.assertEqual(t.edited.colour(7), "#12AB34")
        self.assertEqual(row.hex.text(), "#12AB34")                 # the field shows the colour again
        calls = []

        def ask_colour(title, initial, live, cancelled):
            calls.append((title, initial))
            live("#00FF00")
            live("#0000FF")
            cancelled()
        bench.ask_colour = ask_colour
        row.swatch.click()
        self.assertEqual(calls, [("Colour 7: Run state", "#12AB34")])
        self.assertEqual(t.edited.colour(7), "#12AB34")             # Cancel puts it back
        bench.ask_colour = lambda title, initial, live, cancelled: live("#0000FF")
        row.swatch.click()
        self.assertEqual(t.edited.colour(7), "#0000FF")
        self.assertTrue(t.changed_from_base)
        v.revert.click()
        self.assertEqual(t.edited, st.STOCK)
        self.assertEqual(theme_sets(sim), [])                       # no preview: nothing went to the scope

    def test_the_warnings_stand_beside_their_colours(self):
        bench, sim = self.make()
        t, v = self.to_page(bench)
        self.assertEqual(v.texts()["verdict"], "No readability warnings")
        t.set_colour(5, "#000000")
        texts = v.colour_rows[5].texts()
        self.assertIn("This colour is hard to see on black (1.0:1, aim for 3:1).", texts[2])
        self.assertIn("readability warning", v.texts()["verdict"])
        self.assertTrue(v.save_scope.isEnabled())                    # warnings only

    def test_loading_from_every_place(self):
        bench, sim = self.make(files={7: st.BUILTIN[4].with_name("From the scope")})
        t, v = self.to_page(bench)
        v._select("slot", 7)
        v.edit.click()
        self.assertEqual((t.edited.name, t.edited.values, t.slot), ("From the scope", st.BUILTIN[4].values, 7))
        self.assertIn("Own slot 7", t.source)
        if t.presets:
            v._select("preset", 0)
            v.edit.click()
            self.assertEqual(t.edited.colours, t.presets[0][0].colours)
            self.assertFalse(v.use.isEnabled())
        v._select("builtin", 3)
        v.edit.click()
        self.assertEqual(t.edited, st.BUILTIN[3])
        self.assertEqual(theme_sets(sim), [])

    def test_files_on_the_pc(self):
        bench, sim = self.make()
        t, v = self.to_page(bench)
        folder = tempfile.TemporaryDirectory(prefix="themes_")
        self.addCleanup(folder.cleanup)
        long_name = os.path.join(folder.name, "long.json")
        with open(long_name, "w", encoding="utf-8") as f:
            json.dump({"format": "hds2202s-theme", "version": 1, "name": "A theme with a long name", "author": "me",
                       "colours": {str(n): "#123456" for n in st.ENTRIES}}, f)
        bench.ask_open = lambda title, folder_, pattern: long_name
        v.open.click()
        self.assertEqual(t.edited.name, "A theme with a ")
        self.assertIn("cut to 15 characters", t.result[0])
        saved = os.path.join(folder.name, "out")
        bench.ask_save = lambda title, path, pattern: saved
        v.save_file.click()
        self.assertEqual(st.load_file(saved + ".json").colours, ("#123456",) * 13)
        bad = os.path.join(folder.name, "bad.json")
        with open(bad, "w", encoding="utf-8") as f:
            f.write('{"format": "hds2202s-theme", "version": 2}')
        bench.ask_open = lambda title, folder_, pattern: bad
        v.open.click()
        self.assertEqual(t.result[1], "bad")
        self.assertIn("version", t.result[0])
        self.assertEqual(t.edited.name, "A theme with a ")          # the editor keeps what it had


if __name__ == "__main__":
    import unittest
    unittest.main()
