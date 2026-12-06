"""The window and the Bench controller on the simulated scope: what is on show and what a click
does. Qt runs without a screen; nothing here can reach the real scope (app_helpers)."""
from not_published import not_published
import os
import shutil
import tempfile
import unittest

import app_helpers as ah
from PySide6 import QtWidgets
from PySide6 import QtCore

from scopeapp import app as appmod, safety, session, simbench
from scopeapp.bench import Bench
from scopeapp.views import shell


def sets(sim):
    return [p.decode("ascii") for p in sim.received if not p.endswith(b"?")]


class BenchCase(ah.AppCase):
    def make_bench(self, sim=None, connect=True, link=None, **kw):
        appmod.make_app()
        client, sim = self.make_client(sim, connect=False, **(link or {}))
        folder = tempfile.mkdtemp(prefix="scopeapp_sessions_")
        self.addCleanup(shutil.rmtree, folder, True)
        bench = Bench(client, sessions_dir=folder, auto_look=False, **kw)
        bench.beeps = []
        bench.beep = lambda: bench.beeps.append(1)
        bench.asked = []
        bench.confirm = lambda title, text: (bench.asked.append(title), False)[1]
        self.addCleanup(self.dispose, bench)
        bench.window.show()
        if connect:
            client.open()
            # the first live frame; with the scope in another mode the live view's answer to :MODe? instead (no trace there)
            ah.pump(lambda: bench.online and (bench._frame is not None or bench.live._mode not in (None, "OSC")), "the first live frame")
        return bench, sim

    @staticmethod
    def dispose(bench):
        """End a bench for good: close the link and take its window down, so the next test starts clean."""
        bench.shutdown()
        bench.view.settings._timer.stop()
        bench.window.close()
        bench.window.deleteLater()
        ah.qapp().sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        ah.qapp().processEvents()

    def loop_to(self, bench, captures):
        ah.pump(lambda: bench.history.taken >= captures, f"{captures} captures")

    def stop_loop(self, bench):
        if bench.loop.running:
            bench.view.toolbar.run.click()
        ah.pump(lambda: not bench.loop.running and bench.client.outstanding == 0, "the loop to stop")


class Shell(BenchCase):
    def test_bench_first_and_the_other_screens_in_their_places(self):
        """(Was: the placeholders of the first half. Remote is now a page, Device a dialog over the page.)"""
        bench, sim = self.make_bench()
        w = bench.window
        self.assertEqual((w.width(), w.height()), shell.FULL_SIZE)
        self.assertEqual(w.page, "bench")
        self.assertIs(w.pages.currentWidget(), w.bench)
        self.assertEqual(sorted(w.nav.buttons), ["bench", "device", "remote"])
        self.assertEqual(w.nav.buttons["bench"].text(), "Oscilloscope")      # the user: "rename the bench page to oscilloscope"
        self.assertEqual([b.text() for b in w.nav.findChildren(QtWidgets.QAbstractButton) if "Bench" in b.text()], [])
        from scopeapp.views import updatedialog
        self.assertIn("Oscilloscope, Remote", updatedialog.LOCKED)                # the update dialog names the page so too
        w.nav.buttons["remote"].click()
        self.assertIs(w.pages.currentWidget(), w.remote)
        self.assertTrue(w.nav.buttons["remote"].isChecked())
        ah.pump(lambda: bench.remote.picture is not None and not bench.remote.reading, "the first picture")
        w.nav.buttons["device"].click()
        self.assertIs(w.pages.currentWidget(), w.remote)          # the dialog opens over the page that is on show
        self.assertTrue(bench.device.dialog.isVisible())
        self.assertFalse(w.nav.buttons["device"].isChecked())
        bench.device.dialog.close()
        w.nav.buttons["bench"].click()
        self.assertIs(w.pages.currentWidget(), w.bench)
        ah.pump(lambda: bench.live.running, "the live view to come back")
        self.assertEqual(sets(sim), [])                           # looking around sends nothing

    def test_connection_state_is_always_on_show(self):
        bench, sim = self.make_bench()
        ah.pump(lambda: "updates/s" in bench.window.nav.status.texts()[3], "the update rate")
        link, badge, trigger, detail = bench.window.nav.status.texts()
        self.assertEqual((link, badge, trigger), ("Simulator", "RUN", "Trig'd"))
        self.assertTrue(bench.view.status.texts()[0].startswith("SIM · HDS2202S · link: live trace"))
        self.assertEqual(bench.window.windowTitle(), "Oscilloscope - simulator")   # the user: "rename the window title to oscilloscope too"

    def test_compact_mode_and_back(self):
        bench, sim = self.make_bench()
        w = bench.window
        w.nav.compact.click()
        self.assertTrue(w.is_compact)
        self.assertIs(w.root.currentWidget(), w.compact)
        self.assertEqual((w.width(), w.height()), shell.COMPACT_SIZE)
        self.assertEqual(w.compact.steppers[":HORizontal:SCALe"][0].text(), "500 µs")
        self.assertEqual(w.compact.steppers[":CH1:SCALe"][0].text(), "1 1.00 V")
        self.assertEqual(w.compact.steppers[":TRIGger:EDGe:LEVel"][0].text(), "T 800 mV")
        self.assertEqual(w.compact.plot.mode, "live")
        w.compact.steppers[":HORizontal:SCALe"][0].up.click()          # a setting from the compact bar
        ah.pump(lambda: bench.state.value(":HORizontal:SCALe") == 1e-3)
        self.assertEqual(sets(sim), [":HORizontal:SCALe 1.0ms"])
        w.compact.back.click()
        self.assertFalse(w.is_compact)
        self.assertEqual((w.width(), w.height()), shell.FULL_SIZE)

    def test_compact_shows_the_newest_packet(self):
        bench, sim = self.make_bench()
        sim.fixed_record = 0
        bench.view.toolbar.mode.button("loop").click()
        self.loop_to(bench, 2)
        self.stop_loop(bench)
        check, kind, text, where = bench.compact.texts()
        self.assertEqual((check, kind, text), ("ok", "RDM reply", "← 7FF1:00000101 ACK DEVICE_INFO · after 412 µs"))
        self.assertTrue(where.startswith("capture "))
        self.assertEqual(bench.compact.plot.mode, "capture")


class Offline(BenchCase):
    def test_no_scope(self):
        sim = simbench.BenchSim(realistic=False)
        sim.disappear()
        bench, sim = self.make_bench(sim, connect=False)
        bench.client.open()
        ah.pump(lambda: bench.client.state == "lost")
        v = bench.view
        self.assertEqual(bench.window.nav.status.texts()[:3], ("No scope", "OFFLINE", "No signal"))
        self.assertFalse(v.notice.isHidden())
        self.assertEqual(v.notice.title.text(), "No scope connected")
        self.assertFalse(v.toolbar.run.isEnabled() or v.toolbar.single.isEnabled() or v.toolbar.autoset.isEnabled())
        self.assertTrue(v.toolbar.export.isEnabled())
        self.assertFalse(v.settings.body.isEnabled())
        self.assertFalse(v.settings.notice.isHidden())
        self.assertEqual(v.results.tab, "log")
        self.assertIs(v.results.stack.currentWidget(), v.results.sessions)
        self.assertEqual(v.plot.mode, "empty")
        self.assertEqual(v.history.texts(), ("no session open", "nothing captured"))
        # the scope is plugged in: Look again now finds it
        sim._gone = False
        v.notice.look.click()
        ah.pump(lambda: bench.online and bench._frame is not None)
        self.assertTrue(v.notice.isHidden())
        self.assertTrue(v.toolbar.run.isEnabled())
        self.assertEqual(v.results.tab, "readings")
        self.assertEqual(sets(sim), [])

    def test_looking_again_every_two_seconds(self):
        sim = simbench.BenchSim(realistic=False)
        sim.disappear()
        appmod.make_app()
        client, sim = self.make_client(sim, connect=False)
        bench = Bench(client, sessions_dir=tempfile.gettempdir(), auto_look=True)
        self.addCleanup(self.dispose, bench)
        client.open()
        ah.pump(lambda: client.state == "lost")
        self.assertIn("next look in", bench.view.status.texts()[0])
        self.assertEqual(bench.window.nav.status.texts()[3], "looking on USB")
        sim._gone = False
        ah.pump(lambda: bench.online, "the automatic look", seconds=6)

    def test_the_real_scope_is_not_looked_for_when_forbidden(self):
        appmod.make_app()
        client = appmod.make_client(None)                         # the USB client; the switch makes it refuse
        self.addCleanup(client.shutdown)
        bench = Bench(client, sessions_dir=tempfile.gettempdir(), auto_look=True)
        self.addCleanup(self.dispose, bench)
        client.open()
        ah.pump(lambda: client.state == "lost")
        ah.pump_for(0.3)
        self.assertIsNone(bench._next_look)                       # and it does not keep trying
        self.assertIn(safety.ENV, bench.view.notice.text.text())
        self.assertTrue(bench.view.notice.look.isHidden())

    def test_a_lost_link_is_said_and_logged(self):
        bench, sim = self.make_bench()
        bench.view.toolbar.mode.button("loop").click()
        self.loop_to(bench, 2)
        sim.disappear()
        ah.pump(lambda: bench.client.state == "lost" and not bench.loop.running)
        self.assertEqual(bench.window.nav.status.texts()[1], "OFFLINE")
        self.assertIn("left on the scope: sweep Single (was Auto)", bench.view.status.texts()[2])
        checks = [e.check for e in bench.log.entries if e.is_event]
        self.assertEqual(sorted(checks), ["link lost", "loop cut off"])
        self.assertEqual(bench.view.plot.mode, "capture")         # what was captured stays on show
        count = len(sim.received)
        ah.pump_for(0.2)
        self.assertEqual(len(sim.received), count)


class LiveView(BenchCase):
    def test_traces_axes_and_readings(self):
        bench, sim = self.make_bench()
        v = bench.view
        self.assertEqual(v.plot.mode, "live")
        self.assertEqual(v.plot.info.texts(), ["1 A 1.00 V", "2 B 1.00 V", "A−B 5.00 V", "500 µs/div", "T ↓ CH1 800 mV",
                                               "screen trace · 600 points"])
        self.assertAlmostEqual(v.plot.plot.total, 6e-3)                        # 12 divisions of 500 us
        self.assertEqual(v.plot.axis.labels(), ["0 ms", "1.5", "3.0", "4.5", "6.0 ms"])
        self.assertTrue(all(v.plot.plot.curves[name].isVisible() for name in ("ch1", "ch2", "math")))
        tags = {(text, side): value for text, colour, side, value in v.plot.plot._tags}
        self.assertAlmostEqual(tags[("1", "left")], simbench.A_ZERO / 25)      # the zero line of each trace
        self.assertAlmostEqual(tags[("2", "left")], simbench.B_ZERO / 25)
        self.assertAlmostEqual(tags[("T", "right")], 0.8 + simbench.A_ZERO / 25)   # 0.8 V at 1 V/div above A's zero
        self.assertAlmostEqual(tags[("T", "top")], 3e-3)                       # the trigger in the middle
        ah.pump(lambda: len(bench._levels) >= 3)
        names = [r.name for r in v.results.readings.readings()]
        self.assertEqual(names, ["A high (CH1)", "A low (CH1)", "B high (CH2)", "B low (CH2)", "A − B, mark",
                                 "A − B, space", "A − B, bus idle", "Common mode (A + B) / 2"])
        mark = v.results.readings.readings()[4]
        self.assertEqual((mark.note, mark.state), ("needs 1.5 V or more", "ok"))
        self.assertFalse(v.hint.isHidden())
        self.assertIn("8000-sample captures", v.hint.text.text())
        self.assertEqual(v.results.caption.text(), "from the live trace · average of the last 20")

    def test_a_setting_waits_for_its_read_back(self):
        sim = simbench.BenchSim(realistic=True)                   # the scope's pace, so the wait can be seen
        bench, sim = self.make_bench(sim, link=dict(time_scale=1.0, min_gap=0.010, set_settle=0.05))
        v = bench.view
        stepper = v.settings.steppers[":CH2:SCALe"]
        note = v.settings.notes[":CH2:SCALe"]
        self.assertEqual((stepper.text(), stepper.waiting), ("1.00 V", False))
        stepper.up.click()
        ah.pump_for(0.02)
        self.assertEqual((stepper.text(), stepper.waiting), ("2.00 V", True))      # asked for, not yet confirmed
        self.assertEqual(note.text.text(), "sent, waiting for the read-back")
        self.assertIn("2 B 1.00 V", v.plot.info.texts())                           # the readout still shows the scope's value
        self.assertIn("waiting for the read-back", v.status.texts()[1])
        ah.pump(lambda: not bench.state.pending)
        self.assertEqual((stepper.text(), stepper.waiting), ("2.00 V", False))
        self.assertRegex(note.text.text(), r"^read back 2\.00 V in \d+ ms$")
        ah.pump(lambda: "2 B 2.00 V" in v.plot.info.texts())
        self.assertEqual(sets(sim), [":CH2:SCALe 2V"])

    def test_every_control_asks_and_shows_the_answer(self):
        bench, sim = self.make_bench()
        s = bench.view.settings
        s.segments[":TRIGger:EDGe"].button("RISe").click()
        s.segments[":CH1:COUPling"].button("AC").click()
        s.segments[":ACQuire:DEPMem"].button("4K").click()
        s.drops[":CH2:PROBe"].chosen.emit("1X")
        s.toggles[":CH2:DISPlay"].click()
        ah.pump(lambda: not bench.state.pending and bench.client.outstanding == 0)
        self.assertEqual(sets(sim), [":TRIGger:EDGe RISe", ":CH1:COUPling AC", ":ACQuire:DEPMem 4K", ":CH2:PROBe 1X",
                                     ":CH2:DISPlay OFF"])
        ah.pump(lambda: s.segments[":TRIGger:EDGe"].value == "RISe" and not s.toggles[":CH2:DISPlay"].on)
        self.assertEqual((s.segments[":CH1:COUPling"].value, s.segments[":ACQuire:DEPMem"].value,
                          s.drops[":CH2:PROBe"].value), ("AC", "4K", "1X"))
        self.assertFalse(s.steppers[":CH2:SCALe"].isEnabled())            # no V/div on a channel that is off
        self.assertEqual(sim.crashes, [])

    def test_run_stop_in_the_live_view_is_the_scopes_run_state(self):
        bench, sim = self.make_bench()
        t = bench.view.toolbar
        self.assertEqual(t.run.text(), "Stop")
        t.run.click()
        ah.pump(lambda: bench.state.run_status == "STOP")
        self.assertEqual((t.run.text(), bench.window.nav.status.texts()[1:3]), ("Run", ("STOP", "Stopped")))
        self.assertTrue(bench.window.nav.status.texts()[3].startswith("since "))
        t.run.click()
        ah.pump(lambda: bench.state.running)
        self.assertEqual(sets(sim), [":RUNNing STOP", ":RUNNing RUN"])

    def test_autoset_asks_first(self):
        bench, sim = self.make_bench()
        bench.view.toolbar.autoset.click()
        ah.pump_for(0.05)
        self.assertEqual((bench.asked, sets(sim)), (["Autoset"], []))
        bench.confirm = lambda title, text: True
        bench.view.toolbar.autoset.click()
        ah.pump(lambda: ":AUToseton 1" in sets(sim))


class CaptureLoop(BenchCase):
    def test_loop_history_packets_and_what_it_holds(self):
        bench, sim = self.make_bench()
        sim.fixed_record = 0                                      # the made-up healthy transaction
        v = bench.view
        v.toolbar.mode.button("loop").click()                     # the scope is running: the loop starts
        self.loop_to(bench, 4)
        self.assertEqual(bench.window.nav.status.texts()[:2], ("Simulator", "LOOP"))
        self.assertEqual(v.toolbar.run.text(), "Stop")
        self.assertFalse(v.toolbar.single.isEnabled())
        self.assertIn("sweep Single (was Auto)", v.hint.text.text())
        self.assertIn("memory read both channels (was CH1)", v.hint.text.text())
        self.assertEqual(v.settings.notes[":TRIGger:SWEep"].text.text(), "held by the loop (was Auto)")
        self.assertEqual(v.settings.segments[":TRIGger:SWEep"].value, "SINGle")     # what the scope says, not what it was
        self.stop_loop(bench)
        self.assertEqual((sim.s["sweep"], sim.s["stopped"], sim.dec["mem_both"]), ("AUTo", False, False))
        ah.pump(lambda: v.settings.segments[":TRIGger:SWEep"].value == "AUTo")
        self.assertEqual(v.settings.notes[":TRIGger:SWEep"].text.text() if not v.settings.notes[":TRIGger:SWEep"].isHidden()
                         else "", "")
        self.assertEqual(v.toolbar.run.text(), "Run")
        # the newest capture is on show, decoded
        self.assertEqual(v.plot.mode, "capture")
        self.assertEqual(v.results.tab, "packets")
        self.assertEqual([row[1:] for row in v.results.packets.table.rows_text()],
                         [["0.400 ms", "ok", "RDM GET", "→ 7FF1:00000101 DEVICE_INFO"],
                          ["2.156 ms", "ok", "RDM reply", "← 7FF1:00000101 ACK, 19 bytes"],
                          ["5.100 ms", "cut off", "DMX", "start 00 · 59 slots seen"]])
        self.assertEqual(v.results.packets.detail().title, "Packet 1 · RDM GET")
        self.assertTrue(v.plot.overview.label().startswith(f"Capture {bench.history.current.number} · "))
        self.assertIn("scope 500 µs/div", v.plot.info.texts())
        self.assertIn("T ↓ CH1 800 mV", v.plot.info.texts())
        self.assertEqual(v.plot.axis.labels()[0], "0 ms")
        kept, coverage = v.history.texts()
        self.assertEqual(kept, f"{bench.history.kept} kept · 0 pinned")
        self.assertIn("% of bus time seen", coverage)
        self.assertTrue(v.status.texts()[3].startswith(f"session {bench.session_name} · {bench.history.kept} captures"))
        self.assertEqual(sim.crashes, [])

    def test_click_through_between_table_and_waveform(self):
        bench, sim = self.make_bench()
        sim.fixed_record = 0
        bench.view.toolbar.mode.button("loop").click()
        self.loop_to(bench, 2)
        self.stop_loop(bench)
        v = bench.view
        result = bench.analysis(bench.history.current)
        reply = result.decoded.packets[1]
        v.results.packets.packetChosen.emit(2)                                # a row of the table
        t0, t1 = v.plot.view()
        self.assertLess(t0, reply.start / 1e6)
        self.assertGreater(t1, reply.end / 1e6)
        self.assertLess(t1 - t0, 1.2 * (reply.end - reply.start) / 1e6 + 1e-4)   # the packet fills the plot
        self.assertEqual(v.results.packets.detail().title, "Packet 2 · RDM reply")
        self.assertTrue(v.plot.lane.detailed() or (t1 - t0) > 1.5e-3)
        v.plot.plot.clicked.emit(result.decoded.packets[2].start / 1e6 + 1e-4)  # a click on the waveform
        self.assertEqual(bench.selected, 3)
        self.assertEqual(v.results.packets.table.selected(), 3)
        self.assertEqual(v.results.packets.detail().title, "Packet 3 · DMX")
        self.assertEqual(v.plot.view(), (t0, t1))                             # picking on the waveform does not move it
        v.plot.overview.packetPicked.emit(1)
        self.assertEqual(bench.selected, 1)

    def test_packet_filter(self):
        bench, sim = self.make_bench()
        sim.fixed_record = 0
        bench.view.toolbar.mode.button("loop").click()
        self.loop_to(bench, 1)
        self.stop_loop(bench)
        page = bench.view.results.packets
        page.chips["dmx"].click()
        self.assertEqual([r[3] for r in page.table.rows_text()], ["DMX"])
        page.chips["rdm"].click()
        page.search.setText("ack")
        self.assertEqual([r[3] for r in page.table.rows_text()], ["RDM reply"])
        page.search.setText("")
        page.chips["errors"].click()
        self.assertEqual(page.table.rows_text(), [])
        self.assertTrue(page.chips["errors"].text().endswith("0") and page.chips["all"].text().endswith("3"))

    def test_browse_pin_and_label(self):
        bench, sim = self.make_bench()
        v = bench.view
        v.toolbar.mode.button("loop").click()
        self.loop_to(bench, 5)
        self.stop_loop(bench)
        newest = bench.history.current.number
        v.history.older.click()
        v.history.older.click()
        self.assertEqual(bench.history.current.number, newest - 2)
        self.assertIn(f"capture {newest - 2} of {bench.history.taken}", v.plot.info.texts())
        bench.ask_text = lambda title, text, value="": "odd one"
        v.history.label_button.click()                             # a label also pins
        self.assertEqual((bench.history.current.label, bench.history.current.pinned), ("odd one", True))
        self.assertEqual(v.history.pin.text(), "Unpin")
        self.assertEqual(v.history.texts()[0], f"{bench.history.kept} kept · 1 pinned")
        v.history.newer.click()
        self.assertEqual(v.history.pin.text(), "Pin")
        v.history.strip.captureChosen.emit(1)
        self.assertEqual(bench.history.current.number, 1)
        self.assertFalse(v.history.older.isEnabled())

    def test_single_takes_one_capture(self):
        bench, sim = self.make_bench()
        bench.view.toolbar.single.click()
        ah.pump(lambda: bench.history.taken == 1 and not bench.loop.running)
        self.assertEqual((bench.mode, bench.history.kept), ("loop", 1))
        self.assertEqual((sim.s["sweep"], sim.s["stopped"], sim.dec["mem_both"]), ("SINGle", True, False))
        ah.pump(lambda: bench.window.nav.status.texts()[1] == "STOP")

    def test_decoder_settings_change_the_decode_not_the_scope(self):
        bench, sim = self.make_bench()
        sim.fixed_record = 0
        bench.view.toolbar.mode.button("loop").click()
        self.loop_to(bench, 1)
        self.stop_loop(bench)
        before = sets(sim)
        s = bench.view.settings
        s.polarity.button("inverted").click()                      # the wrong way round: nothing that makes sense
        self.assertNotIn("RDM GET", [r[3] for r in bench.view.results.packets.table.rows_text()])
        s.polarity.button("auto").click()
        s.signal.chosen.emit("B")
        self.assertEqual(len(bench.view.results.packets.table.rows_text()), 3)
        self.assertTrue(bench.analysis(bench.history.current).decoded.inverted)
        self.assertEqual(sets(sim), before)


class HuntAndLog(BenchCase):
    def test_a_hit_is_pinned_labelled_and_can_stop_the_loop(self):
        bench, sim = self.make_bench()
        nack = [name for name, a, b in sim.records].index("sim NACK")
        v = bench.view
        self.assertEqual(v.settings.sections["hunt"]._summary_text, "NACK, any error · save, beep")
        v.settings.hunt_checks["stop"].click()
        self.assertTrue(bench.hunt.settings.stop)
        v.toolbar.hunt.button.click()
        self.assertTrue(bench.hunt.running)
        v.toolbar.mode.button("loop").click()
        self.loop_to(bench, 3)
        self.assertEqual(bench.history.pinned, 0)
        sim.fixed_record = nack
        ah.pump(lambda: not bench.loop.running, "the hunt to stop the loop")
        hit = bench.history.latest
        self.assertEqual((hit.pinned, hit.label), (True, "NACK"))
        self.assertEqual(bench.beeps, [1])
        self.assertEqual(bench.hunt.status()[0], f"{bench.hunt.checked} checked · 1 hit")
        self.assertIn("The hunt stopped the loop", v.hint.text.text())
        ah.pump(lambda: bench.client.outstanding == 0)
        self.assertEqual((sim.s["sweep"], sim.dec["mem_both"]), ("AUTo", False))          # and the scope is put back

    def test_conditions_from_the_panel(self):
        bench, sim = self.make_bench()
        s = bench.view.settings
        s.hunt_checks["nack"].click()
        s.hunt_checks["any_error"].click()
        s.hunt_checks["pid_on"].click()
        s.hunt_fields["pid"].setText("0201")
        s.hunt_fields["pid"].textEdited.emit("0201")
        h = bench.hunt.settings
        self.assertEqual((h.nack, h.checksum, h.framing, h.timing, h.pid_on, h.pid), (False, False, False, False, True, "0201"))
        self.assertEqual(s.sections["hunt"]._summary_text, "PID 0201 · save, beep")

    def test_session_log_errors_only_and_opening_an_error(self):
        sim = simbench.BenchSim(realistic=False, fault_every=3)
        bench, sim = self.make_bench(sim)
        v = bench.view
        v.toolbar.log.button.click()
        v.toolbar.mode.button("loop").click()
        self.loop_to(bench, 19)                                   # six faults: one of each kind
        self.stop_loop(bench)
        v.toolbar.log.button.click()
        self.assertFalse(bench.log.running)
        v.results.tabs["log"].click()
        page = v.results.log
        self.assertEqual(len(page.entries()), min(page.SHOWN, len(bench.log.entries)))
        page.chips["errors"].click()
        checks = [e.check for e in page.entries()]
        self.assertEqual(checks[:5], ["checksum bad", "break 84 µs", "framing error", "reply late", "no reply"])
        self.assertTrue(all(e.is_error for e in page.entries()))
        self.assertEqual(page.table.rows_text()[0][2:], ["checksum bad", "RDM reply", "← 7FF1:00000101",
                                                         "bytes 1-2: 4C 81, not CC 01", "A−B +1.44 V there"])
        self.assertTrue(page.chips["errors"].text().endswith(str(bench.log.errors)))
        self.assertEqual(page.counters["errors"].value.text(), str(bench.log.errors))
        page.chips["nack"].click()                                # errors and NACKs together
        self.assertIn("ok", [e.check for e in page.entries()])
        page.chips["all"].click()
        page.search.setText("sensor_value")
        self.assertTrue(page.entries() and all("SENSOR_VALUE" in e.content for e in page.entries()))
        page.search.setText("")
        page.chips["errors"].click()
        # open the first error: its capture comes on show, at its packet
        entry = page.entries()[0]
        page.entryChosen.emit(entry)
        self.assertEqual(bench.history.current.number, entry.capture)
        self.assertEqual(bench.selected, entry.packet)
        self.assertEqual(v.results.packets.detail().checksum, "checksum bad")
        result = bench.analysis(bench.history.current)
        self.assertEqual(result.lane.packets[entry.packet - 1].style, "bad")
        t0, t1 = v.plot.view()
        self.assertLess(t1 - t0, 3e-3)
        self.assertEqual(v.toolbar.log.text.text(), bench.log.status()[0])
        self.assertTrue(v.toolbar.log.text.text().startswith("ended "))

    def test_statistics_and_opening_an_extreme(self):
        sim = simbench.BenchSim(realistic=False, fault_every=3)
        bench, sim = self.make_bench(sim)
        v = bench.view
        v.toolbar.mode.button("loop").click()
        self.loop_to(bench, 19)
        self.stop_loop(bench)
        v.results.tabs["stats"].click()
        rows = v.results.stats.table.rows_text()
        self.assertTrue(rows[0][0].startswith("Controller  7FF2:00000045"))
        names = [r[0].strip() for r in rows if len(r) > 1]
        self.assertEqual(names[:3], ["Break", "Mark after break", "Bit rate"])
        self.assertIn("Response delay", names)
        late = next(r for r in rows if len(r) > 1 and r[0].strip() == "Response delay" and "too late" in r[5])
        self.assertEqual((late[3], late[4], late[5]), ("2.31 ms", "176 µs – 2.0 ms", "1 too late"))
        self.assertIn("% of bus time.", v.results.stats.first.text())
        self.assertIn("is caught about 1 time in", v.results.stats.second.text())
        row = next(r for key in bench.stats.senders for r in bench.stats.timing_rows(key) if r.key == "delay" and r.max_bad)
        v.results.stats.captureAsked.emit(row.max_capture, "delay")
        self.assertEqual(bench.history.current.number, row.max_capture)
        self.assertEqual(v.results.packets.detail().title, "Packet 2 · RDM reply")
        cards = [c for c in v.results.stats.cards if not c.isHidden()]
        self.assertEqual(cards[0].name.text(), "Controller")
        self.assertEqual(cards[-1].name.text(), "Idle bus")
        v.results.stats.reset.click()
        self.assertEqual(bench.stats.captures, 0)
        self.assertEqual(v.results.stats.first.text(), "No captures yet.")


class Sessions(BenchCase):
    def test_save_and_reopen_without_a_scope(self):
        sim = simbench.BenchSim(realistic=False, fault_every=3)
        bench, sim = self.make_bench(sim)
        v = bench.view
        v.toolbar.log.button.click()
        v.toolbar.mode.button("loop").click()
        self.loop_to(bench, 7)
        self.stop_loop(bench)
        v.toolbar.log.button.click()
        bench.history.pin(bench.history.by_number(3), True, "bad reply")
        path = bench.save_session()
        self.assertTrue(os.path.isfile(path) and path.endswith(session.SUFFIX))
        rows_before = bench.analysis(bench.history.by_number(3)).rows
        kept, errors, stats_before = bench.history.kept, bench.log.errors, bench.stats.headline()
        folder = bench.sessions_dir

        gone = simbench.BenchSim(realistic=False)
        gone.disappear()
        other, gone = self.make_bench(gone, connect=False)
        other.sessions_dir = folder
        other.view.results.sessions.set_sessions(session.saved_sessions(folder))
        other.client.open()
        ah.pump(lambda: other.client.state == "lost")
        listing = other.view.results.sessions.listings()
        self.assertEqual([(x.name, x.kept, x.errors) for x in listing], [(bench.session_name, kept, errors)])
        other.view.results.sessions.openAsked.emit(listing[0].path)
        ov = other.view
        self.assertEqual((other.history.kept, other.history.pinned, other.mode), (kept, 1, "loop"))
        self.assertEqual(other.history.by_number(3).label, "bad reply")
        self.assertTrue(ov.notice.isHidden())
        self.assertEqual(ov.plot.mode, "capture")
        self.assertEqual(other.stats.headline(), stats_before)
        self.assertEqual(other.log.errors, errors)
        other.capture_chosen(3)
        self.assertEqual([(r.check, r.kind, r.text) for r in other.analysis(other.history.current).rows],
                         [(r.check, r.kind, r.text) for r in rows_before])
        self.assertTrue(ov.status.texts()[3].startswith(f"session {bench.session_name} · {kept} captures"))
        self.assertIs(ov.results.stack.currentWidget(), ov.results.packets)
        ov.results.tabs["log"].click()                            # the saved log, not the list of sessions
        self.assertIs(ov.results.stack.currentWidget(), ov.results.log)
        self.assertEqual(gone.received, [b"*IDN?"][:len(gone.received)])

    def test_a_file_that_is_no_session_is_refused_politely(self):
        bench, sim = self.make_bench()
        path = os.path.join(bench.sessions_dir, "notes" + session.SUFFIX)
        with open(path, "w") as f:
            f.write("not a session")
        self.assertFalse(bench.open_session(path))
        self.assertIn("cannot be read", bench.view.hint.text.text())
        self.assertEqual(bench.mode, "live")

    @not_published
    def test_exports(self):
        bench, sim = self.make_bench()
        sim.fixed_record = 0
        bench.view.toolbar.log.button.click()
        bench.view.toolbar.mode.button("loop").click()
        self.loop_to(bench, 2)
        self.stop_loop(bench)
        folder = bench.sessions_dir
        os.makedirs(folder, exist_ok=True)
        paths = {name: os.path.join(folder, name + ".csv") for name in ("capture", "packets", "log", "stats")}
        bench.export_capture(paths["capture"])
        bench.export_packets(paths["packets"])
        bench.export_log(paths["log"])
        bench.export_stats(paths["stats"])
        with open(paths["capture"], encoding="utf-8") as f:
            lines = f.read().splitlines()
        self.assertEqual(lines[0], "time_s,ch1_V,ch2_V")
        self.assertEqual(len(lines), 1 + bench.history.current.valid)
        with open(paths["packets"], encoding="utf-8") as f:
            packets = [line for line in f.read().splitlines() if not line.startswith("# ")]     # the metadata lines
        self.assertEqual(len(packets), 4)
        self.assertIn("RDM GET", packets[1])
        self.assertTrue(packets[1].endswith("04 D2"))
        with open(paths["log"], encoding="utf-8") as f:
            self.assertEqual(len(f.read().splitlines()), 1 + len(bench.log.entries))
        with open(paths["stats"], encoding="utf-8") as f:
            self.assertIn("Controller,7FF2:00000045,Break", f.read())


if __name__ == "__main__":
    unittest.main()
