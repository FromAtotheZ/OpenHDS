"""The Scope menus view of the Device dialog: every list menu of the scope as it shows it (`:DECode? R <list>`),
read on demand, greyed rows dim - and nothing sent but those questions."""
import unittest

import app_helpers as ah

from scopeapp import simbench, theme
from scopeapp.scopemenus import ScopeMenus
from scopelink.parsers import CAPS_BUILD
from test_app_gui import BenchCase

LISTS = ("TRIGGER", "CH", "HORIZONTAL", "MEASURE", "ITEMS", "MULTIMETER", "SAVE", "REFERENCES", "SYSTEM", "ABOUT", "DECODE",
         "METER")


class Controller(ah.AppCase):
    def make(self, build=CAPS_BUILD, **kw):
        client, sim = self.make_client(simbench.BenchSim(realistic=False, build=build, **kw))
        return ScopeMenus(client), client, sim

    def read(self, m):
        self.assertTrue(m.read())
        ah.pump(lambda: not m.reading, "the menus to be read")

    def test_every_list_one_question_each_and_nothing_else(self):
        m, client, sim = self.make()
        self.assertEqual(m.why_not(), "")
        start = len(sim.received)
        self.read(m)
        self.assertEqual(tuple(m.lists), LISTS)
        self.assertEqual(m.problems, {})
        self.assertEqual(sim.received[start:], [f":DECode? R {name}".encode("ascii") for name in LISTS])
        self.assertEqual(client.sets, [])
        self.assertEqual(m.lists["TRIGGER"].value("Sweep"), "Auto")
        self.assertIsNotNone(m.read_at)
        self.assertIn("12 lists", m.status())

    def test_read_again_shows_what_the_scope_shows_now(self):
        m, client, sim = self.make()
        self.read(m)
        sim.s["sweep"] = "NORMal"                                              # changed on the scope itself
        self.assertEqual(m.lists["TRIGGER"].value("Sweep"), "Auto")            # nothing is asked by itself
        self.read(m)
        self.assertEqual(m.lists["TRIGGER"].value("Sweep"), "Normal")

    def test_one_reading_at_a_time(self):
        m, client, sim = self.make()
        self.assertTrue(m.read())
        self.assertFalse(m.read())                                             # still on its way: not asked twice
        ah.pump(lambda: not m.reading, "the menus to be read")
        self.assertEqual(len([p for p in sim.received if p.startswith(b":DECode? R")]), 12)

    def test_an_older_build_is_not_asked(self):
        m, client, sim = self.make(build=29185394)
        why = m.why_not()
        self.assertIn(str(CAPS_BUILD), why)
        start = len(sim.received)
        self.assertFalse(m.read())
        ah.pump_for(0.05)
        self.assertEqual(sim.received[start:], [])
        self.assertEqual(m.status(), why)

    def test_a_build_that_says_it_has_none_is_not_asked(self):
        sim = simbench.BenchSim(realistic=False, build=CAPS_BUILD + 5)
        sim.caps_has = tuple(name for name in sim.caps_has if name != "rows")
        client, sim = self.make_client(sim)
        m = ScopeMenus(client)
        self.assertIn("says", m.why_not())
        start = len(sim.received)
        self.assertFalse(m.read())
        self.assertEqual(sim.received[start:], [])

    def test_stock_firmware_and_no_scope(self):
        client, sim = self.make_client(simbench.BenchSim(realistic=False, firmware="stock"))
        m = ScopeMenus(client)
        self.assertIn("OpenHDS", m.why_not())
        self.assertFalse(m.read())
        client2, _ = self.make_client(connect=False)
        self.assertIn("No scope", ScopeMenus(client2).why_not())

    def test_blocked(self):
        m, client, sim = self.make()
        m.blocked = lambda: "A firmware update is running."
        self.assertFalse(m.read())
        self.assertEqual(m.status(), "A firmware update is running.")

    def test_what_the_build_says_it_has(self):
        m, client, sim = self.make()
        self.assertIn("says it has", m.summary())
        self.assertIn("rows", m.summary())
        m2, client2, sim2 = self.make(build=29185394)
        self.assertIn("build number", m2.summary())
        self.assertIn("themes", m2.summary())


class DevicePage(BenchCase):
    def test_the_page_shows_every_list_with_greyed_rows_dim(self):
        bench, sim = self.make_bench(simbench.BenchSim(realistic=False, build=CAPS_BUILD))
        sim.s["stopped"] = True                                                # Force trigger and Memory depth grey
        bench.device.show()
        d = bench.device.dialog
        d.view.chosen.emit("menus")
        self.assertIs(d.pages.currentWidget(), d.menus_page)
        self.assertTrue(d.menus_read.isEnabled())
        self.assertIn("rows", d.menus_summary.text())
        bench.hold_live("test")                                                # the live view quiet: only the page asks
        ah.pump(lambda: bench.client.outstanding == 0, "the link to be idle")
        start = len(sim.received)
        asked = []
        query, set_ = bench.client.query, bench.client.set
        bench.client.query = lambda path, callback=None, arg=None: (asked.append((path, arg)), query(path, callback, arg))[1]
        bench.client.set = lambda *a, **k: self.fail(f"the menus page sent a set: {a}")
        try:
            d.menus_read.click()
            ah.pump(lambda: not bench.device.menus.reading and bench.device.menus.lists, "the menus")
        finally:
            bench.client.query, bench.client.set = query, set_
        self.assertEqual(asked, [(":DECode", "R " + name) for name in LISTS])
        self.assertTrue(all(p.startswith(b":DECode? R ") for p in sim.received[start:]), sim.received[start:])
        rows = d.menus_table.rows_text()
        model = d.menus_table.model_
        self.assertEqual(rows[0], ["TRIGGER"])                                 # each list under its title
        titles = [r[0] for r in rows if len(r) == 1]
        self.assertEqual(len(titles), 12)
        self.assertIn("CH1 · the channel selected on the scope", titles)
        k = rows.index(["Force trigger", ">"])
        self.assertEqual(model.rows[k][0].colour, theme.DISABLED)              # greyed: dim
        self.assertEqual(model.rows[k][1].colour, theme.DISABLED)
        k = rows.index(["Sweep", "Auto"])
        self.assertEqual(model.rows[k][1].colour, theme.TEXT)
        self.assertIn("12 lists", d.menus_note.text())

    def test_an_older_build_says_why_and_the_button_is_off(self):
        bench, sim = self.make_bench(simbench.BenchSim(realistic=False, build=29185394))
        bench.device.show()
        d = bench.device.dialog
        d.view.chosen.emit("menus")
        self.assertFalse(d.menus_read.isEnabled())
        self.assertIn(str(CAPS_BUILD), d.menus_note.text())
        self.assertEqual(d.menus_table.rows_text(), [])

    def test_the_command_log_is_the_page_it_opens_on(self):
        bench, sim = self.make_bench(simbench.BenchSim(realistic=False, build=CAPS_BUILD))
        bench.device.show()
        d = bench.device.dialog
        self.assertIs(d.pages.currentWidget(), d.log_page)
        self.assertEqual(d.view.value, "log")
        self.assertTrue(d.command.isVisible())                                 # the typed line is where it was


class TheAppBelievesTheScope(BenchCase):
    """A build that says (`:DECode? C`) it has no packet log and no own themes: the pages believe it, though its
    build number would say yes, and say so in those words - not "install a newer build"."""

    def test_the_scope_log_and_the_themes(self):
        sim = simbench.BenchSim(realistic=False, build=CAPS_BUILD + 9)
        sim.caps_has = tuple(name for name in sim.caps_has if name not in ("plog", "themes"))
        bench, sim = self.make_bench(sim)
        self.assertEqual(bench.client.features.source, "caps")
        self.assertFalse(bench.scopelog.supported)
        self.assertIn("says", bench.scopelog._why_not())
        self.assertNotIn("newer", bench.scopelog._why_not())
        self.assertFalse(bench.themes.supported)
        self.assertIn("says", bench.themes.why_not())
        self.assertNotIn("newer", bench.themes.why_not())
        self.assertFalse([p for p in sim.received if p in (b":DECode? L", b":DECode? T")])
        old = self.make_bench(simbench.BenchSim(realistic=False, build=29185394))[0]          # as before for an older
        self.assertTrue(old.scopelog.supported)                                               # build: by its number
        self.assertTrue(old.themes.supported)


if __name__ == "__main__":
    unittest.main()
