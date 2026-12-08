"""Compact mode follows the page. Reported by the owner 2026-12-01: "when i click compact it goes to oscilloscope
regardless of what mode im in": there was only the Bench's compact view. On the Multimeter, Generator and Remote
pages compact mode now keeps the page and hides everything but its main display."""
import unittest

import app_helpers as ah  # noqa: F401
from test_app_screens import ScreenCase

from scopeapp.views import shell


class CompactFollowsThePage(ScreenCase):
    def setUp(self):
        super().setUp()
        bench, sim = self.bench()
        self.win = bench.window

    def shown(self, widget):
        return widget.isVisibleTo(self.win)

    def test_from_the_bench_it_is_the_bench_compact_view(self):
        self.win.show_page("bench")
        self.win.set_compact(True)
        self.assertIs(self.win.root.currentWidget(), self.win.compact)
        self.win.set_compact(False)
        self.assertEqual(self.win.root.currentIndex(), 0)

    def test_from_the_multimeter_it_stays_the_multimeter(self):
        self.win.show_page("meter")
        self.win.set_compact(True)
        self.assertEqual(self.win.root.currentIndex(), 0, "the Bench's compact view took over")
        self.assertIs(self.win.pages.currentWidget(), self.win.meter)
        self.assertTrue(self.shown(self.win.meter.reading_card))
        self.assertFalse(self.shown(self.win.nav), "the navigation rail still shows")
        self.assertFalse(self.shown(self.win.meter.aside), "the controls column still shows")
        self.assertFalse(self.shown(self.win.meter.log_card))
        self.assertTrue(self.shown(self.win.compact_bar), "no way back to the full window")
        self.assertEqual((self.win.width(), self.win.height()), shell.COMPACT_SIZE)
        self.win.set_compact(False)
        self.assertTrue(self.shown(self.win.nav))
        self.assertTrue(self.shown(self.win.meter.aside))
        self.assertTrue(self.shown(self.win.meter.log_card))
        self.assertFalse(self.shown(self.win.compact_bar))
        self.assertIs(self.win.pages.currentWidget(), self.win.meter)

    def test_from_the_generator_it_stays_the_generator(self):
        self.win.show_page("generator")
        self.win.set_compact(True)
        self.assertEqual(self.win.root.currentIndex(), 0)
        self.assertIs(self.win.pages.currentWidget(), self.win.generator)
        self.assertTrue(self.shown(self.win.generator.output_card))
        self.assertTrue(self.shown(self.win.generator.preview_card))
        self.assertFalse(self.shown(self.win.generator.params_card))
        self.assertFalse(self.shown(self.win.generator.bus_card))
        self.win.set_compact(False)
        self.assertTrue(self.shown(self.win.generator.params_card))
        self.assertTrue(self.shown(self.win.generator.bus_card))

    def test_from_the_remote_page_it_stays_the_scope_screen(self):
        self.win.show_page("remote")
        self.win.set_compact(True)
        self.assertEqual(self.win.root.currentIndex(), 0)
        self.assertIs(self.win.pages.currentWidget(), self.win.remote)
        self.assertTrue(self.shown(self.win.remote.screen_view))
        self.assertFalse(self.shown(self.win.remote.keys_holder))
        self.win.set_compact(False)
        self.assertTrue(self.shown(self.win.remote.keys_holder))

    def test_no_mode_strip_in_compact_mode(self):
        """(the user 2026-12-07: "remove that banner when in compact view") The strip that says the scope's mode and
        offers the switches takes a third of the compact window: it goes with compact mode and comes back after it."""
        for page in ("meter", "generator", "bode"):
            self.win.show_page(page)
            view = getattr(self.win, page)
            self.assertTrue(self.shown(view.mode), page)
            self.win.set_compact(True)
            self.assertFalse(self.shown(view.mode), f"{page}: the mode strip still shows")
            self.win.set_compact(False)
            self.assertTrue(self.shown(view.mode), f"{page}: the mode strip did not come back")

    def test_the_back_button_of_the_bar_leaves_compact_mode(self):
        self.win.show_page("meter")
        self.win.set_compact(True)
        self.win.compact_back.click()
        self.assertFalse(self.win.is_compact)
        self.assertTrue(self.shown(self.win.nav))


if __name__ == "__main__":
    unittest.main()
