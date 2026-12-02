"""The Scope log tab of the Bench: the packet log the scope itself keeps (`:DECode? L`, builds from
28915367 on), read when the tab is opened and on Read, emptied on Clear, written out as CSV."""
import csv
import os
import unittest

import app_helpers as ah  # noqa: F401
from test_app_screens import ScreenCase, sets

from scopeapp import scopelog, simbench
from scopeapp.views import results

NEW, OLD = 28915367, 28911036


class ScopeLogTab(ScreenCase):
    def start(self, build=NEW):
        bench, sim = self.bench(simbench.BenchSim(realistic=False, build=build))
        self.b, self.sim, self.page = bench, sim, bench.view.results.scopelog
        return bench, sim

    def open_tab(self):
        self.b.tab_chosen("scopelog")
        ah.pump(lambda: not self.b.scopelog.busy, "the packet log's reply")

    def test_the_tab_is_there(self):
        self.start()
        self.assertIn(("scopelog", "Scope log"), results.TABS)
        self.b.tab_chosen("scopelog")
        self.assertIs(self.b.view.results.stack.currentWidget(), self.page)

    def test_opening_the_tab_reads_the_log(self):
        self.start()
        self.sim._plog_add()                                   # a decode on the scope: two packets
        self.open_tab()
        status, note, rows = self.page.texts()
        self.assertEqual(status, "2 packets, 0 bad")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0][0], "2")                      # the newest on top
        self.assertEqual(rows[0][2], "ok")
        self.assertTrue(rows[0][3].startswith("DMX 513 slots"))
        self.assertEqual(self.b.scopelog.log.packets, 2)

    def test_read_again_shows_what_came_since(self):
        self.start()
        self.open_tab()
        self.assertEqual(self.page.texts()[0], "0 packets, 0 bad")
        self.sim._plog_add()
        self.page.read.click()
        ah.pump(lambda: not self.b.scopelog.busy, "the packet log's reply")
        self.assertEqual(len(self.page.texts()[2]), 2)

    def test_more_logged_than_the_scope_keeps(self):
        self.start()
        for _ in range(70):
            self.sim._plog_add()
        self.open_tab()
        status, note, rows = self.page.texts()
        self.assertEqual(status, "140 packets, 0 bad")
        self.assertIn("newest", note)
        self.assertEqual(rows[0][0], "140")
        self.assertLess(len(rows), 140)

    def test_clear_empties_the_scopes_log(self):
        self.start()
        self.sim._plog_add()
        self.open_tab()
        self.page.clear.click()
        ah.pump(lambda: not self.b.scopelog.busy and self.page.texts()[0] == "0 packets, 0 bad", "the cleared log")
        self.assertIn(":DECode LOG CLEAR", sets(self.sim))
        self.assertEqual(self.sim.plog_total, 0)

    def test_an_older_build_is_told_so_and_never_gets_the_clear(self):
        """Before build 28915367 the firmware read `LOG CLEAR` as `LOG OFF`: it must not be sent there."""
        self.start(OLD)
        self.open_tab()
        status, note, rows = self.page.texts()
        self.assertEqual(rows, [])
        self.assertIn("28915367", note)
        self.assertFalse(self.page.clear.isEnabled())
        self.b.scopelog.clear()
        ah.pump_for(0.05)
        self.assertNotIn(":DECode LOG CLEAR", sets(self.sim))
        self.assertNotIn(":DECode? L", [p.decode("ascii") for p in self.sim.received])

    def test_save_writes_a_csv(self):
        self.start()
        self.sim._plog_add()
        self.open_tab()
        path = os.path.join(self.tmp, "log.csv")
        self.b.scopelog.save(path)
        with open(path, newline="", encoding="utf-8") as f:
            rows = list(csv.reader(f))
        self.assertEqual(rows[0], ["number", "seconds", "result", "count", "packet"])
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[1][0], "1")                      # oldest first in the file
        self.assertEqual(rows[2][2], "ok")
        self.assertTrue(rows[2][4].startswith("DMX 513 slots"))

    def test_save_with_nothing_read_says_so(self):
        self.start()
        self.b.scopelog.save(os.path.join(self.tmp, "none.csv"))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "none.csv")))
        self.assertIn("Read", self.b.notice)

    def test_the_build_gate(self):
        class Identity:
            def __init__(self, patch, build):
                self.patch, self.build = patch, build
        self.assertTrue(scopelog.has_log(Identity(True, NEW)))
        self.assertTrue(scopelog.has_log(Identity(True, NEW + 5000)))
        for identity in (None, Identity(True, OLD), Identity(False, NEW), Identity(True, None), Identity(True, True)):
            self.assertFalse(scopelog.has_log(identity))


class TheCaptionBesideTheTabs(ScreenCase):
    """With one more tab the line at the right of the tab bar has less room: it is shortened with an
    ellipsis, never cut in the middle of a letter, and the tabs keep their width."""

    def test_the_scope_log_has_a_caption_of_its_own(self):
        bench, sim = self.bench(simbench.BenchSim(realistic=False, build=NEW))
        bench.tab_chosen("scopelog")
        self.assertEqual(bench.view.results.caption.text(), "kept by the scope, PC or no PC")

    def test_a_caption_that_does_not_fit_is_shortened(self):
        bench, sim = self.bench(simbench.BenchSim(realistic=False, build=NEW))
        r = bench.view.results
        bench.window.resize(1360, 860)                          # the size the window opens with
        ah.pump_for(0.05)
        long = "from the live trace, average of the last 20 pictures, and quite a few words more than fit here" * 2
        r.set_caption(long)
        ah.pump_for(0.05)
        self.assertEqual(r.caption.text(), long)                # what it says
        shown = r.caption.shown()                               # what is painted
        self.assertTrue(shown.endswith("…"), shown)
        self.assertLess(len(shown), len(long))
        self.assertLessEqual(r.caption.fontMetrics().horizontalAdvance(shown), r.caption.width())
        for tab in r.tabs.values():                             # no tab was squeezed for it
            self.assertGreaterEqual(tab.width(), tab.sizeHint().width())
        r.set_caption("short")
        ah.pump_for(0.05)
        self.assertEqual(r.caption.shown(), "short")


if __name__ == "__main__":
    unittest.main()
