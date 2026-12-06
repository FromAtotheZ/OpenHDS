"""The holds the Multimeter page keeps itself (Delayed, Stable, Auto) on the simulated scope: the
reading on show is held while the scope goes on measuring and the numbers, the trend and the log go
on; nothing is sent; the page says which hold is in use and what it holds. And the page's side of
the log: on change with its band, a set duration, the status column."""
import app_helpers as ah

from scopeapp import meterhold as mh, meterlog
from test_app_meter import MeterCase, sets
from test_app_meter_combined import PanelCase, sets as page_sets


class HoldInTheApp(MeterCase):
    def clocked(self, **kw):
        """A meter on a clock the test moves: one tenth of a second per reading taken."""
        self.now = 1_800_000_000.0
        meter, client, sim = self.make(clock=lambda: self.now, **kw)
        meter.reading.connect(lambda: setattr(self, "now", self.now + 0.1))
        self.counted(meter, 3)
        return meter, client, sim

    def test_stable_holds_the_reading_on_show_while_the_numbers_go_on(self):
        beeps = []
        meter, client, sim = self.clocked(beep=lambda: beeps.append(1))
        meter.set_hold_beep(True)
        meter.set_app_hold(mh.STABLE)
        self.assertEqual(meter.app_hold.state, "armed")
        ah.pump(lambda: meter.app_hold.held, "the stable hold")
        held = meter.app_hold.item
        self.assertEqual(held.reading.value, 1.2345)
        self.assertIs(meter.on_show(), held)
        self.assertEqual(beeps, [1])
        self.input[2] = 1.9
        ah.pump(lambda: meter.stats.maximum == 1.9, "readings after the hold")      # the numbers go on
        self.assertIs(meter.on_show(), held)                    # the held reading stays on show
        self.assertEqual(meter.shown.reading.value, 1.9)        # (the newest is still known)
        self.assertEqual(sets(sim), [])                         # the scope is not told
        meter.release_app_hold()
        self.assertIsNone(meter.app_hold.item)
        self.assertIs(meter.on_show(), meter.shown)
        ah.pump(lambda: meter.app_hold.held, "the next stable reading")
        self.assertEqual(meter.app_hold.item.reading.value, 1.9)
        self.assertEqual(beeps, [1, 1])

    def test_no_beep_unless_asked_for(self):
        beeps = []
        meter, client, sim = self.clocked(beep=lambda: beeps.append(1))
        meter.set_app_hold(mh.STABLE)
        ah.pump(lambda: meter.app_hold.held, "the stable hold")
        self.assertEqual(beeps, [])

    def test_auto_lets_go_when_the_probe_comes_off_and_holds_the_next_one(self):
        meter, client, sim = self.clocked()
        meter.set_app_hold(mh.AUTO)
        ah.pump(lambda: meter.app_hold.held, "the auto hold")
        self.input[2] = 0.0002                                  # the probe off: within 50 digits of zero
        ah.pump(lambda: not meter.app_hold.held, "let go")
        self.assertIn("probe", meter.app_hold.why)
        ah.pump_for(0.2)
        self.assertFalse(meter.app_hold.held)                   # a zero is never held
        self.input[2] = 1.5
        ah.pump(lambda: meter.app_hold.held and meter.app_hold.value == 1.5, "the next reading held")
        self.input[2] = 1.6                                     # 1000 digits away: let go again
        ah.pump(lambda: not meter.app_hold.held, "let go")
        self.assertIn("more than 20 digits", meter.app_hold.why)
        self.assertEqual(sets(sim), [])

    def test_delayed_holds_the_first_reading_after_its_seconds(self):
        meter, client, sim = self.clocked()
        meter.set_app_hold(mh.DELAYED, 2)
        due = meter.app_hold.due
        self.assertAlmostEqual(due, self.now + 2, delta=0.11)
        ah.pump(lambda: meter.app_hold.held, "the delayed hold")
        self.assertGreaterEqual(meter.app_hold.item.time, due)
        self.assertLess(meter.app_hold.item.time, due + 0.25)
        meter.set_app_delay(30)                                 # another delay: it counts down afresh
        self.assertEqual((meter.app_hold.state, meter.app_hold.delay), ("armed", 30))
        meter.set_app_hold(mh.OFF)
        self.assertEqual(meter.app_hold.state, "off")
        self.assertIs(meter.on_show(), meter.shown)

    def test_a_held_reading_stays_when_the_scopes_own_hold_comes_on(self):
        meter, client, sim = self.clocked()
        meter.set_app_hold(mh.STABLE)
        ah.pump(lambda: meter.app_hold.held, "the stable hold")
        held = meter.app_hold.item
        meter.set_hold(True)
        self.settled(meter, client)
        self.assertIs(meter.on_show(), held)
        self.assertEqual(sets(sim), [":DMM:HOLD ON"])


class ThePage(PanelCase):
    def test_the_hold_in_use_is_on_show(self):
        bench, sim, mv = self.make()
        ah.pump(lambda: bench.meter.stats.count >= 3, "readings")
        self.assertTrue(mv.chips["app"].isHidden())
        self.assertTrue(mv.release.isHidden())
        mv.app_hold.button(mh.STABLE).click()
        self.assertEqual(bench.meter.app_hold.mode, mh.STABLE)
        bench._show_meter()
        self.assertEqual(mv.chips["app"].text(), "APP HOLD: STABLE")
        self.assertFalse(mv.chips["app"].lit)
        self.assertIn("within 5 digits", mv.app_rule.text())
        mv.beep.click()
        self.assertTrue(bench.meter.hold_beep)
        ah.pump(lambda: bench.meter.app_hold.held, "the stable hold")
        bench._show_meter()
        self.assertEqual(mv.chips["app"].text(), "HELD · STABLE")
        self.assertTrue(mv.chips["app"].lit)
        function, number, unit, kind, sub = mv.texts()
        self.assertEqual((number, unit), ("12.345", "V"))
        self.assertIn("Held by the app", sub)
        self.assertIn("go on", sub)
        self.assertTrue(mv.big.held)
        self.assertEqual(bench.beeps, [1])
        self.assertTrue(mv.release.isEnabled())
        mv.release.click()
        self.assertFalse(bench.meter.app_hold.held)
        bench._show_meter()
        self.assertEqual(mv.chips["app"].text(), "APP HOLD: STABLE")
        self.assertFalse(mv.big.held)
        self.assertEqual(page_sets(sim), [])

    def test_delayed_counts_down_on_the_chip(self):
        bench, sim, mv = self.make()
        ah.pump(lambda: bench.meter.stats.count >= 3, "readings")
        self.assertTrue(mv.delay_row.isHidden())
        mv.app_hold.button(mh.DELAYED).click()
        bench._show_meter()
        self.assertFalse(mv.delay_row.isHidden())
        self.assertEqual(mv.delay.value(), 6)
        self.assertRegex(mv.chips["app"].text(), r"^APP HOLD: [56] s$")
        mv.delay.setValue(1)
        self.assertEqual(bench.meter.app_hold.delay, 1)
        ah.pump(lambda: bench.meter.app_hold.held, "the delayed hold")
        bench._show_meter()
        self.assertEqual(mv.chips["app"].text(), "HELD · DELAYED")
        mv.app_hold.button(mh.OFF).click()
        bench._show_meter()
        self.assertTrue(mv.chips["app"].isHidden())


class LogOnThePage(PanelCase):
    def test_on_change_its_band_a_set_duration_and_the_status(self):
        bench, sim, mv = self.make()
        ah.pump(lambda: bench.meter.stats.count >= 3, "readings")
        self.assertTrue(mv.band_row.isHidden())
        self.assertEqual(mv.duration.value, "none")
        mv.interval.button(meterlog.EVENT).click()
        self.assertEqual(bench.meter.log_interval, meterlog.EVENT)
        self.assertFalse(mv.band_row.isHidden())
        self.assertEqual(mv.band.value, meterlog.BAND_DEFAULT)
        mv.band.button(5.0).click()
        self.assertEqual(bench.meter.log_band, 5.0)
        mv.duration.chosen.emit("1h")
        self.assertEqual((bench.meter.log_duration, mv.duration.value), ("1h", "1h"))
        mv.log_switch.click()
        ah.pump(lambda: bench.meter.log.running and bench.meter.log.rows >= 1, "the log's first row")
        bench._show_meter()
        status = mv.log_status.text()
        self.assertIn("on change ±5 %", status)
        self.assertRegex(status, r"ends in (59:5\d|1:00:00) ")
        self.assertFalse(mv.band.isEnabled())
        self.assertFalse(mv.duration.isEnabled())
        self.assertEqual(mv.table.rows_text()[-1][10], "ok")    # the status column
        mv.log_switch.click()
        self.assertFalse(bench.meter.log.running)
        got = meterlog.load(bench.meter.log.path)
        self.assertEqual((got.interval, got.band, got.duration), ("on change", "5 %", 3600.0))
        self.assertEqual(page_sets(sim), [])
