"""The connection policy: connect at the start and when a scope appears; after a manual Disconnect
stay disconnected until Connect is pressed. First the rule on its own (no Qt, a clock of its own),
then the Bench keeping it on the simulated scope."""
import tempfile
import unittest

import app_helpers as ah

from scopeapp import app as appmod, simbench
from scopeapp.bench import Bench
from scopeapp.connection import AUTO, MANUAL, ConnectionPolicy


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class Policy(unittest.TestCase):
    def policy(self, **kw):
        self.clock = Clock()
        return ConnectionPolicy(clock=self.clock, **kw)

    def test_it_starts_wanting_a_connection(self):
        p = self.policy()
        self.assertEqual(p.mode, AUTO)
        self.assertFalse(p.due())                          # the start-up connect is the caller's; nothing is scheduled yet

    def test_a_lost_link_is_looked_for_every_two_seconds(self):
        p = self.policy()
        p.link_changed("connecting")
        p.link_changed("lost")
        self.assertAlmostEqual(p.seconds_left, 2.0)
        self.clock.now += 1.9
        self.assertFalse(p.due())
        self.clock.now += 0.2
        self.assertTrue(p.due())
        self.assertFalse(p.due())                          # one look per turn
        self.assertIsNone(p.seconds_left)
        p.link_changed("connecting")
        p.link_changed("lost")                             # still not there: again in two seconds
        self.assertAlmostEqual(p.seconds_left, 2.0)

    def test_connected_ends_the_looking(self):
        p = self.policy()
        p.link_changed("lost")
        p.link_changed("connecting")
        p.link_changed("connected")
        self.clock.now += 10
        self.assertFalse(p.due())
        self.assertIsNone(p.seconds_left)

    def test_a_restarting_scope_is_looked_for_too(self):
        p = self.policy()
        p.link_changed("restarting")
        self.clock.now += 2.1
        self.assertTrue(p.due())

    def test_after_disconnect_it_stays_disconnected(self):
        p = self.policy()
        p.link_changed("connected")
        p.user_disconnected()
        p.link_changed("closed")
        self.assertEqual(p.mode, MANUAL)
        self.clock.now += 60
        self.assertFalse(p.due())
        self.assertIsNone(p.seconds_left)
        p.link_changed("lost")                             # whatever the old link still reports changes nothing
        self.clock.now += 60
        self.assertFalse(p.due())

    def test_connect_brings_the_looking_back(self):
        p = self.policy()
        p.user_disconnected()
        p.user_connects()
        self.assertEqual(p.mode, AUTO)
        p.link_changed("connecting")
        p.link_changed("lost")                             # nothing there yet
        self.clock.now += 2.1
        self.assertTrue(p.due())

    def test_a_device_it_does_not_know_is_not_asked_again_by_itself(self):
        """FOREIGN means: nothing more is sent to it. Looking again would send the identity queries
        again, so that waits for the user."""
        p = self.policy()
        p.link_changed("foreign")
        self.clock.now += 60
        self.assertFalse(p.due())
        self.assertEqual(p.mode, AUTO)

    def test_where_looking_is_not_possible_nothing_is_scheduled(self):
        p = self.policy(can_look=False)                    # the real scope is off limits in this run
        p.link_changed("lost")
        self.clock.now += 60
        self.assertFalse(p.due())
        p = self.policy(auto=False)                        # tests switch the timer off
        p.link_changed("lost")
        self.clock.now += 60
        self.assertFalse(p.due())

    def test_an_activity_that_does_its_own_looking_holds_the_policy(self):
        p = self.policy()
        p.hold("firmware update")
        p.link_changed("restarting")
        self.clock.now += 60
        self.assertFalse(p.due())
        self.assertEqual(p.held, "firmware update")
        p.release()
        p.link_changed("lost")
        self.clock.now += 2.1
        self.assertTrue(p.due())

    def test_a_scope_that_has_just_appeared_gets_one_period_before_it_is_asked(self):
        p = self.policy()
        p.link_changed("lost")
        self.clock.now += 2.1
        self.assertTrue(p.due())
        self.assertFalse(p.seen(False))                    # not on the bus: look again later
        self.assertAlmostEqual(p.seconds_left, 2.0)
        self.clock.now += 2.1
        self.assertTrue(p.due())
        self.assertFalse(p.seen(True))                     # there now: it may still be starting up
        self.assertAlmostEqual(p.seconds_left, 2.0)
        self.clock.now += 2.1
        self.assertTrue(p.due())
        self.assertTrue(p.seen(True))                      # still there a period later: connect
        self.assertIsNone(p.seconds_left)
        p.link_changed("connecting")
        p.link_changed("lost")                             # it did not answer: the count starts again
        self.clock.now += 2.1
        self.assertTrue(p.due())
        self.assertFalse(p.seen(True))

    def test_a_scope_that_comes_and_goes_is_not_connected(self):
        p = self.policy()
        p.link_changed("lost")
        for present in (True, False, True):
            self.clock.now += 2.1
            self.assertTrue(p.due())
            self.assertFalse(p.seen(present))

    def test_where_the_bus_cannot_be_listed_a_look_is_a_try(self):
        p = self.policy()
        p.link_changed("lost")
        self.clock.now += 2.1
        self.assertTrue(p.due())
        self.assertTrue(p.seen(None))
        self.assertIsNone(p.seconds_left)

    def test_what_it_says(self):
        p = self.policy()
        p.link_changed("lost")
        self.assertEqual(p.words("lost").title, "No scope connected")
        self.assertIn("connects by itself", p.words("lost").text)
        self.assertEqual(p.words("lost").button, "Look again now")
        self.assertEqual(p.words("lost").short, "looking on USB")
        p.user_disconnected()
        w = p.words("closed")
        self.assertEqual((w.title, w.button, w.short), ("Disconnected", "Connect", "disconnected by you"))
        self.assertIn("until you press Connect", w.text)
        self.assertIn("command-line tools", w.text)
        p.user_connects()
        self.assertEqual(p.words("foreign").title, "Not a scope this app knows")
        self.assertIn("not as a known model of the HDS200 / HDS300 family", p.words("foreign").text)
        self.assertIn("Looking for a scope of the HDS200 / HDS300 family on USB", p.words("lost").text)
        self.assertEqual(p.words("restarting").title, "The scope is restarting")
        self.assertIn("SCOPEAPP_FORBID_REAL", self.policy(can_look=False).words("lost", forbidden="SCOPEAPP_FORBID_REAL").text)


class BenchKeepsIt(ah.AppCase):
    def bench(self, sim=None, auto_look=True):
        appmod.make_app()
        client, sim = self.make_client(sim, connect=False)
        bench = Bench(client, sessions_dir=tempfile.gettempdir(), auto_look=auto_look)
        bench.confirm = lambda *a: True
        self.addCleanup(self.dispose, bench)
        bench.window.show()
        return bench, sim

    @staticmethod
    def dispose(bench):
        from PySide6 import QtCore
        bench.shutdown()
        bench.view.settings._timer.stop()
        bench.window.close()
        bench.window.deleteLater()
        ah.qapp().sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        ah.qapp().processEvents()

    def test_it_connects_when_a_scope_appears(self):
        sim = simbench.BenchSim(realistic=False)
        sim.disappear()
        bench, sim = self.bench(sim)
        bench.client.open()                                # the connect at the start: nothing there
        ah.pump(lambda: bench.client.state == "lost")
        self.assertEqual(bench.view.notice.title.text(), "No scope connected")
        self.assertEqual(bench.view.notice.look.text(), "Look again now")
        self.assertIn("connects by itself", bench.view.notice.text.text())
        sim.restart()                                      # plugged in
        ah.pump(lambda: bench.online, "the automatic look", seconds=6)

    def test_a_look_lists_the_bus_first_and_connects_a_period_after_the_scope_showed_up(self):
        """With the client the app makes (it can tell whether the scope is on the bus)."""
        sim = simbench.BenchSim(realistic=False)
        sim.disappear()
        appmod.make_app()
        log = ah.temp_log()
        self.addCleanup(ah.remove, log)
        client = appmod.make_client(sim, **dict(ah.FAST, log_path=log))
        bench = Bench(client, sessions_dir=tempfile.gettempdir(), auto_look=True)
        bench.connection.period = 0.3
        self.addCleanup(self.dispose, bench)
        client.open()
        ah.pump(lambda: client.state == "lost")
        ah.pump_for(0.8)                                   # two looks and more: the scope is not there
        self.assertEqual(sim.received, [])                 # nothing was opened, nothing was sent
        self.assertEqual(client.state, "lost")
        sim.restart()                                      # switched on
        ah.pump(lambda: bench.connection._seen, "the look that finds it")
        self.assertEqual((sim.received, client.state), ([], "lost"))    # seen, not yet asked
        ah.pump(lambda: bench.online, "the connect one period later")
        self.assertEqual([p for p in sim.received if not p.endswith(b"?")], [])

    def test_disconnect_stays_disconnected_until_connect(self):
        bench, sim = self.bench()
        bench.client.open()
        ah.pump(lambda: bench.online and bench._frame is not None)
        bench.disconnect_clicked()
        ah.pump(lambda: bench.client.state == "closed")
        count = len(sim.received)
        ah.pump_for(2.6)                                   # longer than the two seconds between looks
        self.assertEqual(bench.client.state, "closed")
        self.assertEqual(len(sim.received), count)         # nothing was sent, nobody looked
        v = bench.view
        self.assertFalse(v.notice.isHidden())
        self.assertEqual((v.notice.title.text(), v.notice.look.text()), ("Disconnected", "Connect"))
        self.assertIn("until you press Connect", v.notice.text.text())
        self.assertEqual(bench.window.nav.status.texts()[3], "disconnected by you")
        self.assertIn("disconnected by you", v.status.texts()[0])
        v.notice.look.click()                              # Connect
        ah.pump(lambda: bench.online and bench._frame is not None)
        self.assertTrue(v.notice.isHidden())
        self.assertEqual([p for p in sim.received if not p.endswith(b"?")], [])

    def test_disconnect_while_the_loop_runs_puts_the_scope_back_first(self):
        bench, sim = self.bench(auto_look=False)
        bench.client.open()
        ah.pump(lambda: bench.online and bench._frame is not None)
        bench.view.toolbar.mode.button("loop").click()
        ah.pump(lambda: bench.history.taken >= 2)
        bench.disconnect_clicked()
        ah.pump(lambda: bench.client.state == "closed")
        self.assertFalse(bench.loop.running)
        self.assertEqual((sim.s["sweep"], sim.s["stopped"], sim.dec["mem_both"]), ("AUTo", False, False))
        self.assertEqual(bench.loop.left_changed, [])

    def test_a_scope_that_drops_out_is_looked_for_but_not_after_disconnect(self):
        bench, sim = self.bench()
        bench.client.open()
        ah.pump(lambda: bench.online)
        sim.disappear()
        ah.pump(lambda: bench.client.state == "lost")
        self.assertIn("next look in", bench.view.status.texts()[0])
        bench.disconnect_clicked()                         # the user gives up on it
        ah.pump_for(0.3)
        self.assertNotIn("next look in", bench.view.status.texts()[0])
        sim.restart()
        ah.pump_for(2.6)
        self.assertFalse(bench.online)
        bench.connect_clicked()
        ah.pump(lambda: bench.online)


if __name__ == "__main__":
    unittest.main()
