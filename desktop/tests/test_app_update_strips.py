"""The firmware update and strips. Builds from 28892151 on can draw the scope screen in strips (the
`st=` field of the `:DECode?` report, `:DECode X 1` / `X 0`). An update while strips draw is
untested, so tools/usb_update.py switches them off first and arms nothing unless the report then
says st=0. The app's update does the same, in its first step, and says afterwards that the switch
was changed."""
import os
import unittest

import app_helpers as ah

from scopelink import SimScope, gate, table
from scopelink.errors import BadArgument
from scopelink.sim import STRIPS_BUILD
from scopelink.table import build_set

from scopeapp import links, simbench
from scopeapp.connection import ConnectionPolicy
from scopeapp.simdrive import SimDrives
from scopeapp.updater import Timing, Updater, strips_of
from test_app_update import SPEED, TempCase, put

WITH, NEWER, WITHOUT = 28918724, 28921840, 28861502


def ask(sim, data):
    sim.feed(data)
    return sim.take().decode("ascii")


class TheSwitch(unittest.TestCase):
    def test_the_two_words_are_in_the_table_and_no_other_number(self):
        for word in ("X 0", "X 1"):
            self.assertEqual(build_set(":DECode", word).data, (":DECode " + word).encode("ascii"))
            self.assertEqual(gate.check((":DECode " + word).encode("ascii")), (":DECode", table.SET, word))
        for word in ("X 2", "X 6", "X 7", "X", "X 01", "x 0"):      # 6 / 7 are timing runs of the bench, not for an app
            with self.assertRaises(BadArgument, msg=word):
                build_set(":DECode", word)

    def test_the_simulator_reports_and_switches_from_its_build_on(self):
        self.assertEqual(STRIPS_BUILD, 28892151)
        sim = SimScope(build=WITH)
        self.assertIn(" st=0/", ask(sim, b":DECode?"))
        sim.feed(b":DECode X 1")
        report = ask(sim, b":DECode?")
        self.assertRegex(report, r" st=1/\d+/\d+/\d+/\d+ build=%d\n" % WITH)
        self.assertIs(strips_of(report), True)
        sim.feed(b":DECode X 0")
        self.assertIs(strips_of(ask(sim, b":DECode?")), False)
        old = SimScope(build=WITHOUT)
        old.feed(b":DECode X 1")
        self.assertNotIn(" st=", ask(old, b":DECode?"))
        self.assertIsNone(strips_of(ask(old, b":DECode?")))
        safe = SimScope(firmware="safe", build=WITH)
        self.assertIsNone(strips_of(ask(safe, b":DECode?")))
        self.assertEqual(sim.crashes + old.crashes + safe.crashes, [])

    def test_strips_of(self):
        self.assertIs(strips_of("# proto=DMX status=none theme=4 sf=0/0 sp=0/0 st=1/2/65/238/34857 build=28916050\n# end\n"), True)
        self.assertIs(strips_of("# proto=DMX st=0 st=short theme=4 st=0/4/0/0/0 build=28918724\n# end\n"), False)
        self.assertIsNone(strips_of("# proto=DMX status=none list=short build=28861502\n# end\n"))
        self.assertIsNone(strips_of("# safe mode: patch off until power-off build=28918724\n# end\n"))
        self.assertIsNone(strips_of(""))


class StripsBeforeAnUpdate(ah.AppCase, TempCase):
    def setUp(self):
        TempCase.setUp(self)

    def world(self, build=WITH, strips=True, **timing):
        sim = simbench.BenchSim(realistic=True, speed=SPEED, build=build)
        if strips is not None:
            sim.dec["strips"] = strips
        client, sim = self.make_client(sim)
        folder = os.path.join(self.tmp, "drive")
        drives = SimDrives(sim, folder=folder, mount_seconds=4.0)
        put(os.path.join(folder, "system", "keep.bin"), b"not ours")
        self.policy = ConnectionPolicy(auto=False)
        up = Updater(client, drives, presence=links.SimPresence(sim), connection=self.policy,
                     timing=Timing(speed=SPEED, **timing), log_dir=os.path.join(self.tmp, "logs"))
        self.path = self.package_file(NEWER)
        self.addCleanup(up.close)
        return up, client, sim

    def run_update(self, up):
        self.assertTrue(up.choose(self.path), up.package_problem)
        self.assertTrue(up.start())
        ah.pump(lambda: up.phase == "done", "the update to end")
        return up.outcome

    @staticmethod
    def sent(sim):
        return [p.decode("ascii") for p in sim.received]

    def log(self, up):
        with open(up.log_path, encoding="utf-8") as f:
            return f.read()

    def test_strips_are_switched_off_before_the_update_is_armed(self):
        up, client, sim = self.world(strips=True)
        before = len(sim.received)
        o = self.run_update(up)
        sent = self.sent(sim)[before:]
        self.assertEqual(sent[:4], [":DECode?", ":DECode X 0", ":DECode?", ":DECode UPDATE 45"])
        self.assertEqual((o.confirmed, o.headline), (True, f"Installed. The scope runs build {NEWER}."))
        self.assertIn("Screen memory", o.detail)
        self.assertIn("System", o.detail)
        self.assertNotIn(":DECode X 1", sent)                           # never switched on again from here
        text = self.log(up)
        self.assertIn("strips are on: switching them off for the update (:DECode X 0)", text)
        self.assertIn("strips: off", text)
        self.assertLess(text.index("strips: off"), text.index("sent :DECode UPDATE 45"))
        self.assertEqual([s.state for s in up.steps], ["done"] * 5)
        self.assertEqual(sim.crashes, [])

    def test_strips_that_do_not_draw_get_the_same_command_and_no_reminder(self):
        up, client, sim = self.world(strips=False)
        before = len(sim.received)
        o = self.run_update(up)
        self.assertEqual(self.sent(sim)[before:][:4], [":DECode?", ":DECode X 0", ":DECode?", ":DECode UPDATE 45"])
        self.assertTrue(o.confirmed)
        self.assertNotIn("Screen memory", o.detail)
        self.assertIn("strips: not drawing", self.log(up))

    def test_strips_that_stay_on_stop_the_update_before_anything_is_armed(self):
        up, client, sim = self.world(strips=True)
        sim.strips_stuck = True
        before = len(sim.received)
        o = self.run_update(up)
        sent = self.sent(sim)[before:]
        self.assertEqual(sent, [":DECode?", ":DECode X 0"] + [":DECode?"] * 5)
        self.assertEqual((o.confirmed, o.headline), (False, "Not started. The update was not armed."))
        self.assertIn("strips are still on", o.detail.lower())
        self.assertEqual(sim.updates_armed, 0)
        self.assertEqual(up.steps[0].state, "failed")
        self.assertEqual([s.state for s in up.steps[1:]], ["todo"] * 4)
        self.assertEqual(self.policy.held, "")                          # the looking is handed back

    def test_a_build_from_before_strips_is_updated_as_ever(self):
        up, client, sim = self.world(build=WITHOUT, strips=None)
        before = len(sim.received)
        o = self.run_update(up)
        self.assertEqual(self.sent(sim)[before:][:2], [":DECode?", ":DECode UPDATE 45"])
        self.assertTrue(o.confirmed)
        self.assertNotIn("Screen memory", o.detail)

    def test_an_install_leaves_strips_off_on_the_simulated_scope(self):
        up, client, sim = self.world(strips=True)
        self.run_update(up)
        self.assertFalse(sim.dec["strips"])


if __name__ == "__main__":
    unittest.main()
