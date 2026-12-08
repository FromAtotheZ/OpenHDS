"""What compact mode shows, picked per page (the user 2026-12-07: "add so that you can pick what shows in compact mode,
so that if you want in multimeter mode you can just have the voltage"). A Show menu on the compact bar ticks the page's
parts; at least one stays; the window fits what is left; the choice is kept per page, also over a restart (the app's
settings file, scopeapp/prefs.py)."""
import os
import shutil
import tempfile

import app_helpers as ah
from test_app_screens import ScreenCase

from scopeapp import prefs
from scopeapp.views import shell


class CompactParts(ScreenCase):
    def setUp(self):
        super().setUp()
        folder = tempfile.mkdtemp(prefix="scopeapp_prefs_")
        self.addCleanup(shutil.rmtree, folder, True)
        keep = prefs.PATH
        prefs.PATH = os.path.join(folder, "settings.json")
        self.addCleanup(setattr, prefs, "PATH", keep)
        bench, sim = self.bench()
        self.win = bench.window

    def shown(self, widget):
        return widget.isVisibleTo(self.win)

    def menu(self, button=None):
        button = button or self.win.compact_show
        return {a.text(): a for a in button.menu().actions()}

    def settle(self):
        ah.pump_for(0.1)

    def test_the_multimeter_can_be_just_its_reading(self):
        m = self.win.meter
        self.win.show_page("meter")
        self.win.set_compact(True)
        self.settle()
        acts = self.menu()
        self.assertTrue(self.shown(self.win.compact_show))
        self.assertEqual(list(acts), ["Reading", "Min / Max / Avg", "Trend"])
        self.assertTrue(all(a.isChecked() and a.isEnabled() for a in acts.values()))
        self.assertEqual((self.win.width(), self.win.height()), shell.COMPACT_SIZE)      # everything: as before
        acts["Trend"].trigger()
        acts["Min / Max / Avg"].trigger()
        self.settle()
        self.assertTrue(self.shown(m.big))
        self.assertFalse(self.shown(m.trend_card))
        self.assertFalse(self.shown(m.tiles["min"]))
        self.assertFalse(acts["Reading"].isEnabled(), "the last part could be taken away")
        self.assertLess(self.win.height(), 330)                    # the window fits the reading
        self.assertLess(self.win.width(), shell.COMPACT_SIZE[0])
        self.assertEqual(prefs.load()["compact"]["meter"], ["reading"])
        self.win.set_compact(False)                                 # the full window has everything
        self.settle()
        self.assertTrue(self.shown(m.trend_card) and self.shown(m.tiles["min"]) and self.shown(m.aside))
        self.assertGreaterEqual(self.win.width(), 720)
        self.win.set_compact(True)                                  # kept
        self.settle()
        self.assertFalse(self.shown(m.trend_card))
        self.assertTrue(self.shown(m.big))

    def test_kept_over_a_restart(self):
        prefs.save({"compact": {"meter": ["trend"]}})
        bench, sim = self.bench()                                   # a new window reads the file
        win = bench.window
        win.show_page("meter")
        win.set_compact(True)
        self.settle()
        self.assertTrue(win.meter.trend_card.isVisibleTo(win))
        self.assertFalse(win.meter.big.isVisibleTo(win))
        acts = {a.text(): a.isChecked() for a in win.compact_show.menu().actions()}
        self.assertEqual(acts, {"Reading": False, "Min / Max / Avg": False, "Trend": True})

    def test_a_file_that_cannot_be_read_shows_everything(self):
        with open(prefs.PATH, "w", encoding="utf-8") as f:
            f.write("{not json")
        self.win.show_page("meter")
        self.win.set_compact(True)
        self.settle()
        self.assertTrue(self.shown(self.win.meter.big) and self.shown(self.win.meter.trend_card))

    def test_generator_bode_and_remote(self):
        for page, parts, hidden, kept in (("generator", ["Output", "Preview"], "Preview", "output_card"),
                                          ("bode", ["Gain", "Phase"], "Phase", None)):
            self.win.show_page(page)
            self.win.set_compact(True)
            self.settle()
            acts = self.menu()
            self.assertEqual(list(acts), parts, page)
            acts[hidden].trigger()
            self.settle()
            view = getattr(self.win, page)
            if page == "generator":
                self.assertFalse(self.shown(view.preview_card))
                self.assertTrue(self.shown(view.output_card))
            else:
                self.assertFalse(self.shown(view.plot.phase))
                self.assertTrue(self.shown(view.plot.gain))
            self.win.set_compact(False)
            self.settle()
        self.win.show_page("remote")                                # only the scope's screen: nothing to pick
        self.win.set_compact(True)
        self.settle()
        self.assertFalse(self.shown(self.win.compact_show))
        self.win.set_compact(False)

    def test_the_oscilloscope_compact_view_has_its_own_show_menu(self):
        self.win.show_page("bench")
        self.win.set_compact(True)
        self.settle()
        c = self.win.compact
        acts = self.menu(c.parts_button)
        self.assertEqual(list(acts), ["Controls", "Picture", "Packet line"])
        acts["Picture"].trigger()
        self.settle()
        self.assertFalse(self.shown(c.plot))
        self.assertTrue(self.shown(c.run) and self.shown(c.back))
        acts["Controls"].trigger()
        self.settle()
        self.assertFalse(self.shown(c.run))
        self.assertTrue(self.shown(c.back) and self.shown(c.parts_button), "the way back and the menu must stay")
        self.assertFalse(acts["Packet line"].isEnabled())
        self.assertEqual(prefs.load()["compact"]["bench"], ["packet"])
        self.win.set_compact(False)
        self.settle()
        self.win.set_compact(True)
        self.settle()
        self.assertFalse(self.shown(c.plot))
