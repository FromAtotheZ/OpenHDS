"""The Device dialog's logic: the typed-command gate, the command log as rows, the facts about the
scope, the link-speed measurement, and the dialog's actions on the simulated scope."""
import datetime
import os
import shutil
import tempfile
import unittest

import app_helpers as ah
from PySide6 import QtCore

from scopelink import TABLE
from scopeapp import app as appmod, builds, simbench, typed
from scopeapp.bench import Bench
from scopeapp.commandlog import CommandLog
from scopeapp.device import facts


def sent(sim):
    return [p.decode("ascii") for p in sim.received]


class TypedCommands(unittest.TestCase):
    def test_a_query_of_the_list(self):
        t = typed.parse(":CH1:SCALe?")
        self.assertEqual((t.kind, t.path, t.value, t.refusal, t.caution), ("query", ":CH1:SCALe", None, None, False))
        self.assertEqual(t.command, ":CH1:SCALe?")
        self.assertEqual(typed.parse("  *IDN?  ").command, "*IDN?")

    def test_a_set_of_the_list_in_the_form_the_table_sends(self):
        t = typed.parse(":CH1:SCALe 200mV")
        self.assertEqual((t.kind, t.path, t.value, t.refusal), ("set", ":CH1:SCALe", "200mV", None))
        self.assertEqual(t.command, ":CH1:SCALe 0.2V")                 # what goes out: the table's own spelling
        self.assertEqual(typed.parse(":TRIGger:EDGe fall").command, ":TRIGger:EDGe FALL")
        self.assertEqual(typed.parse(":HORizontal:SCALe 2ms").command, ":HORizontal:SCALe 2.0ms")

    def test_what_is_not_on_the_list_is_refused(self):
        for text in (":CH1:SCALe??", ":SECurity?", ":VIDEO 1", ":ch1:scale?", ":CH1?", "hello", ":INTernal:SOFTWARERESET 1",
                     ":DOWNload:STARt?", ":Selfcorrec 1", "end", "*ODN?", ":PRACTISE ON", ":AUT 1", ":MEMory? W 0 100"):
            t = typed.parse(text)
            self.assertIsNotNone(t.refusal, text)
            self.assertEqual(t.refusal, "not on the list", text)
            self.assertIsNone(t.command, text)

    def test_the_wrong_direction_is_refused(self):
        self.assertEqual(typed.parse(":AUToseton?").refusal, ":AUToseton has no query")
        self.assertEqual(typed.parse(":MODel X").refusal, ":MODel cannot be set")
        self.assertEqual(typed.parse(":TRIGger:STATus 1").refusal, ":TRIGger:STATus cannot be set")
        self.assertEqual(typed.parse(":CH1:SCALe").refusal, ":CH1:SCALe needs a value, or a ? to ask")

    def test_a_bad_value_is_refused(self):
        for text in (":CH1:COUPling sideways", ":CH1:SCALe 1#", ":CH1:SCALe 1;:SECurity 1", ":HORizontal:SCALe 20",
                     ":DECode KEY 9", ":DECode KEY 09", ":DECode UPD", ":DECode GENERATE", ":DECode KEY  5", ":MEMory W"):
            t = typed.parse(text)
            self.assertIsNotNone(t.refusal, text)
            self.assertIsNone(t.command, text)
        self.assertIn("System key", typed.parse(":DECode KEY 9").refusal)

    def test_restart_and_update_are_not_for_the_command_line(self):
        for text in (":DECode REBOOT", ":DECode UPDATE", ":DECode UPDATE 45"):
            t = typed.parse(text)
            self.assertIn("button", t.refusal, text)
            self.assertIsNone(t.command)

    def test_caution_commands_are_marked(self):
        for text in ("*RST", ":AUToseton 1", ":AUToseton", ":MODe DMM", ":DECode KEY 5", ":DECode GEN DMX", ":CHANnel ON",
                     ":FUNCtion SINe"):
            t = typed.parse(text)
            self.assertIsNone(t.refusal, text)
            self.assertTrue(t.caution, text)
        self.assertFalse(typed.parse(":CHANnel OFF").caution)
        self.assertEqual(typed.parse(":AUToseton").command, ":AUToseton 1")

    def test_nothing_and_nonsense(self):
        self.assertEqual(typed.parse("").refusal, "nothing typed")
        self.assertEqual(typed.parse("   ").refusal, "nothing typed")
        self.assertIsNotNone(typed.parse(":CH1:SCALe 1V\n:SECurity 1").refusal)
        self.assertIsNotNone(typed.parse("x" * 400).refusal)
        self.assertIsNotNone(typed.parse(":CH1:SCALé?").refusal)

    def test_every_typed_form_that_passes_is_a_table_command(self):
        """Whatever parse() lets through is exactly what the table builds: there is no second way."""
        from scopelink import table as command_table
        for path, entry in TABLE.items():
            if entry.can_query:
                self.assertEqual(typed.parse(path + "?").command, str(command_table.build_query(path)))
            if entry.can_set:
                for value in command_table.sample_arguments(entry)[:6]:
                    text = path if value is None else f"{path} {value}"
                    t = typed.parse(text)
                    command = command_table.build_set(path, value)
                    if command.final:
                        self.assertIsNotNone(t.refusal, text)
                    else:
                        self.assertEqual(t.command, str(command), text)


class LogRows(unittest.TestCase):
    def setUp(self):
        ah.qapp()
        self.log = CommandLog()
        self.t = 1000.0

    def add(self, mark, text, dt=0.036):
        self.log.append(self.t, mark, text)
        self.t += dt

    def rows(self, **kw):
        return [(e.sent, e.reply, e.took, e.state) for e in self.log.exchanges(**kw)]

    def test_a_question_and_its_answer_are_one_row(self):
        self.add(">", ":CH1:SCALe?")
        self.add("<", "1e+00")
        self.assertEqual(self.rows(), [(":CH1:SCALe?", "1e+00", "36 ms", "plain")])

    def test_a_set_and_its_read_back_are_one_row(self):
        self.add(">", ":CH2:SCALe 1V", 0.06)
        self.add(">", ":CH2:SCALe?", 0.04)
        self.add("<", "1e+00")
        self.assertEqual(self.rows(), [(":CH2:SCALe 1V", "read back 1e+00", "100 ms", "ok")])

    def test_a_set_with_no_read_back(self):
        self.add(">", ":MEMory BOTH")
        self.add(">", ":TRIGger:STATus?")
        self.add("<", "STOP")
        self.assertEqual(self.rows(), [(":MEMory BOTH", "sent", "", "plain"), (":TRIGger:STATus?", "STOP", "36 ms", "plain")])

    def test_a_key_is_a_row_that_says_sent(self):
        self.add(">", ":DECode KEY 2", 0.05)
        self.add(">", ":DECode?", 0.03)
        self.add("<", "# proto=DMX status=none | # end")
        self.assertEqual(self.rows(), [(":DECode KEY 2", "sent", "80 ms", "ok")])

    def test_frames_show_their_size_and_long_times_in_seconds(self):
        self.add(">", ":SNAP?", 5.5)
        self.add("<", "[153600 bytes] ff ff ff ff")
        self.add(">", ":MEMory?", 0.055)
        self.add("<", "[16000 bytes] 01 02")
        self.assertEqual(self.rows(), [(":SNAP?", "153600 bytes", "5.5 s", "plain"), (":MEMory?", "16000 bytes", "55 ms", "plain")])

    def test_trouble_dropped_bytes_and_state_changes(self):
        self.add(">", ":CH1:SCALe?", 1.0)
        self.add("!!", "timeout after 1 s: :CH1:SCALe?: nothing more arrived", 0.1)
        self.add("~", "dropped 2 stray bytes from the IN pipe: b'7\\n'")
        self.add("--", "lost: no answer to a command")
        rows = self.rows()
        self.assertEqual(rows[0], (":CH1:SCALe?", "timeout after 1 s: :CH1:SCALe?: nothing more arrived", "1.0 s", "bad"))
        self.assertEqual(rows[1][1:], ("dropped 2 stray bytes from the IN pipe: b'7\\n'", "", "note"))
        self.assertEqual(rows[2], ("", "lost: no answer to a command", "", "note"))

    def test_a_refused_typed_command_is_a_red_row_that_was_never_sent(self):
        self.log.refuse(":CH1:SCALe??", "not on the list")
        self.assertEqual(self.rows(), [(":CH1:SCALe?? (typed)", "refused: not on the list", "not sent", "bad")])
        self.assertEqual(self.log.commands(), [])                      # it is no command that went out
        self.assertEqual(self.log.sent, 0)

    def test_hide_the_polling_of_traces_and_status(self):
        for _ in range(3):
            for path in (":DATa:WAVe:SCReen:HEAD?", ":DATa:WAVe:SCReen:CH1?", ":DATa:WAVe:SCReen:CH2?"):
                self.add(">", path)
                self.add("<", "[600 bytes] 00")
        self.add(">", ":TRIGger:STATus?")
        self.add("<", "TRIG")
        self.add(">", ":CH1:COUPling AC")
        self.add(">", ":CH1:COUPling?")
        self.add("<", "AC")
        self.assertEqual(len(self.rows()), 11)
        self.assertEqual([r[0] for r in self.rows(hide_polling=True)], [":CH1:COUPling AC"])

    def test_the_newest_rows_and_the_time(self):
        for k in range(30):
            self.add(">", f":CH1:OFFSet {k}.00")
            self.add(">", ":CH1:OFFSet?")
            self.add("<", f"{k}.00")
        newest = self.log.exchanges(limit=5)
        self.assertEqual([e.sent for e in newest], [f":CH1:OFFSet {k}.00" for k in range(25, 30)])
        self.assertRegex(newest[0].time, r"^\d\d:\d\d:\d\d\.\d\d\d$")

    def test_an_unanswered_question_is_shown_as_waiting(self):
        self.add(">", ":SNAP?")
        self.assertEqual(self.rows(), [(":SNAP?", "waiting for the reply", "", "plain")])


class BuildNumbers(unittest.TestCase):
    def test_the_build_number_is_seconds_since_2026(self):
        self.assertEqual(builds.when(28853997), datetime.datetime(2026, 11, 30, 22, 59, 57, tzinfo=datetime.timezone.utc))
        self.assertEqual(builds.day(28853997), "30 Nov 2026")
        self.assertEqual(builds.day(28861502), "1 Dec 2026")
        self.assertEqual(builds.text(28853997), "28853997 · 30 Nov 2026")

    def test_what_is_no_build_number_gets_no_date(self):
        self.assertEqual(builds.text(None), "none reported")
        self.assertEqual(builds.day(None), "")
        self.assertEqual(builds.day(0), "")
        self.assertEqual(builds.text(5), "5")
        self.assertEqual(builds.day(10 ** 12), "")

    def test_comparing(self):
        self.assertEqual(builds.compare(28861502, 28853997), "newer")
        self.assertEqual(builds.compare(28853997, 28861502), "older")
        self.assertEqual(builds.compare(28853997, 28853997), "same build")
        self.assertEqual(builds.compare(None, 28853997), "")
        self.assertEqual(builds.compare(28853997, None), "")


class Facts(ah.AppCase):
    def named(self, client):
        return {name: (value, state) for name, value, state in facts(client)}

    def test_a_patched_scope(self):
        client, sim = self.make_client(simbench.BenchSim(realistic=False, build=28853997))
        f = self.named(client)
        self.assertEqual(list(f), ["Model", "Stock firmware", "Patch", "Patch build", "Safe mode", "Link"])
        self.assertEqual(f["Model"], ("HDS2202S (HDS2202S_LS)", "plain"))
        self.assertEqual(f["Stock firmware"], ("V2.5.1", "plain"))
        self.assertEqual(f["Patch"], ("active", "ok"))
        self.assertEqual(f["Patch build"], ("28853997 · 30 Nov 2026", "plain"))
        self.assertEqual(f["Safe mode"], ("off", "plain"))
        self.assertEqual(f["Link"], ("simulated scope", "plain"))

    def test_safe_mode_and_stock(self):
        client, sim = self.make_client(simbench.BenchSim(realistic=False, firmware="safe"))
        f = self.named(client)
        self.assertEqual((f["Patch"], f["Safe mode"]), (("switched off", "bad"), ("on, until the scope restarts", "bad")))
        client, sim = self.make_client(simbench.BenchSim(realistic=False, firmware="stock"))
        f = self.named(client)
        self.assertEqual((f["Patch"], f["Patch build"][0], f["Safe mode"][0]), (("not installed", "plain"), "–", "–"))

    def test_no_scope(self):
        client, sim = self.make_client()
        client.close()
        f = self.named(client)
        self.assertEqual(f["Model"][0], "HDS2202S (HDS2202S_LS)")      # the last one seen, said to be the last
        self.assertEqual(f["Link"], ("not connected", "bad"))

    def test_other_models_by_the_name_on_the_case_and_the_internal_one(self):
        for model, shown, stock in (("HDS2102_LS", "HDS2102 (HDS2102_LS)", "V4.7.1"),
                                    ("HDS272SE_1", "HDS307S (HDS272SE_1)", "V8.8.2")):
            client, sim = self.make_client(simbench.BenchSim(realistic=False, model=model))
            f = self.named(client)
            self.assertEqual((f["Model"], f["Stock firmware"]), ((shown, "plain"), (stock, "plain")))


class Dialog(ah.AppCase):
    def bench(self, sim=None):
        appmod.make_app()
        client, sim = self.make_client(sim, connect=False)
        folder = tempfile.mkdtemp(prefix="scopeapp_sessions_")
        self.addCleanup(shutil.rmtree, folder, True)
        bench = Bench(client, sessions_dir=folder, auto_look=False)
        bench.asked = []
        self.answer = False
        bench.confirm = lambda title, text: (bench.asked.append(title), self.answer)[1]
        self.opened = []
        bench.device.open_file = self.opened.append
        self.addCleanup(self.dispose, bench)
        bench.window.show()
        client.open()
        ah.pump(lambda: bench.online and bench._frame is not None)
        return bench, sim

    @staticmethod
    def dispose(bench):
        bench.shutdown()
        bench.view.settings._timer.stop()
        bench.window.close()
        bench.window.deleteLater()
        ah.qapp().sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        ah.qapp().processEvents()

    def open_dialog(self, bench):
        bench.window.nav.buttons["device"].click()
        dialog = bench.device.dialog
        self.assertTrue(dialog.isVisible())
        return dialog

    def test_the_nav_button_opens_the_dialog_over_the_bench(self):
        bench, sim = self.bench()
        dialog = self.open_dialog(bench)
        self.assertEqual(bench.window.page, "bench")
        self.assertFalse(bench.window.nav.buttons["device"].isChecked())
        self.assertEqual(dialog.title.text(), "Device and link")
        self.assertEqual((dialog.width(), dialog.height()), (760, 640))
        self.assertEqual(dialog.fact_texts()["Patch"], "active")
        self.assertEqual(dialog.connect_button.text(), "Disconnect")
        dialog.close()
        self.assertFalse(dialog.isVisible())
        self.assertEqual([c for c in sent(sim) if not c.endswith("?")], [])

    def test_the_log_shows_what_was_sent_and_hides_the_polling(self):
        bench, sim = self.bench()
        dialog = self.open_dialog(bench)
        bench.view.settings.segments[":CH1:COUPling"].button("AC").click()
        ah.pump(lambda: not bench.state.pending and bench.client.outstanding == 0)
        ah.pump(lambda: any(r[1] == ":CH1:COUPling AC" for r in dialog.table.rows_text()), "the row in the dialog")
        rows = dialog.table.rows_text()
        self.assertTrue(dialog.hide_polling.isChecked())
        self.assertFalse([r for r in rows if "SCReen" in r[1]])
        row = next(r for r in rows if r[1] == ":CH1:COUPling AC")
        self.assertEqual(row[2], "read back AC")
        self.assertRegex(row[3], r"^\d+ ms$")
        dialog.hide_polling.click()
        ah.pump(lambda: any("SCReen:HEAD?" in r[1] for r in dialog.table.rows_text()), "the polling rows")

    def test_a_typed_query_is_sent_and_a_typed_refusal_is_not(self):
        bench, sim = self.bench()
        dialog = self.open_dialog(bench)
        dialog.command.setText(":CH1:SCALe?")
        dialog.send.click()
        ah.pump(lambda: any(r[1] == ":CH1:SCALe?" and r[2] == "1e+00" for r in dialog.table.rows_text()), "the answer")
        self.assertEqual(dialog.command.text(), "")
        count = len(sim.received)
        dialog.command.setText(":CH1:SCALe??")
        dialog.send.click()
        ah.pump(lambda: any("(typed)" in r[1] for r in dialog.table.rows_text()), "the refusal")
        row = next(r for r in dialog.table.rows_text() if "(typed)" in r[1])
        self.assertEqual(row[1:], [":CH1:SCALe?? (typed)", "refused: not on the list", "not sent"])
        ah.pump_for(0.1)
        self.assertEqual(len([c for c in sent(sim)[count:] if "SCALe" in c]), 0)       # it never reached the scope
        self.assertEqual(dialog.command.text(), ":CH1:SCALe??")        # left there to be corrected
        self.assertEqual(sim.crashes, [])

    def test_a_typed_caution_command_asks_first(self):
        bench, sim = self.bench()
        dialog = self.open_dialog(bench)
        dialog.command.setText(":AUToseton 1")
        dialog.send.click()
        ah.pump_for(0.1)
        self.assertEqual(bench.asked, ["Send this command?"])
        self.assertNotIn(":AUToseton 1", sent(sim))
        self.assertTrue(any("you chose Cancel" in r[2] for r in dialog.table.rows_text()))
        self.answer = True
        dialog.command.setText(":AUToseton 1")
        dialog.command.returnPressed.emit()                            # Enter sends too
        ah.pump(lambda: ":AUToseton 1" in sent(sim))

    def test_typed_restart_is_refused_and_the_button_asks(self):
        bench, sim = self.bench()
        dialog = self.open_dialog(bench)
        dialog.command.setText(":DECode REBOOT")
        dialog.send.click()
        ah.pump_for(0.1)
        self.assertEqual((sim.reboots, bench.asked), (0, []))
        dialog.restart.click()
        ah.pump_for(0.1)
        self.assertEqual((sim.reboots, bench.asked), (0, ["Restart the scope?"]))
        self.answer = True
        dialog.restart.click()
        ah.pump(lambda: sim.reboots == 1)
        ah.pump(lambda: bench.client.state == "restarting")
        self.assertEqual(dialog.fact_texts()["Link"], "not connected")
        self.assertEqual(sent(sim)[-1], ":DECode REBOOT")

    def test_restart_is_refused_while_the_capture_loop_runs(self):
        bench, sim = self.bench()
        dialog = self.open_dialog(bench)
        bench.view.toolbar.mode.button("loop").click()
        ah.pump(lambda: bench.history.taken >= 1)
        self.answer = True
        dialog.restart.click()
        ah.pump_for(0.1)
        self.assertEqual(sim.reboots, 0)
        self.assertIn("capture loop", dialog.message.text())
        bench.view.toolbar.run.click()
        ah.pump(lambda: not bench.loop.running)

    def test_disconnect_and_connect_from_the_dialog(self):
        bench, sim = self.bench()
        dialog = self.open_dialog(bench)
        dialog.connect_button.click()
        ah.pump(lambda: bench.client.state == "closed")
        self.assertEqual(dialog.connect_button.text(), "Connect")
        self.assertFalse(dialog.restart.isEnabled() or dialog.send.isEnabled() or dialog.speed.isEnabled())
        self.assertEqual(dialog.fact_texts()["Link"], "not connected")
        dialog.connect_button.click()
        ah.pump(lambda: bench.online)
        self.assertEqual(dialog.connect_button.text(), "Disconnect")
        self.assertTrue(dialog.restart.isEnabled() and dialog.send.isEnabled())

    def test_measure_link_speed_only_asks(self):
        bench, sim = self.bench()
        dialog = self.open_dialog(bench)
        self.assertIn("not measured yet", dialog.speed_text())
        dialog.speed.click()
        self.assertFalse(dialog.speed.isEnabled())                     # while it runs
        ah.pump(lambda: bench.device.speed.result is not None, "the measurement")
        result = bench.device.speed.result
        self.assertGreater(result.updates_per_second, 1)
        self.assertGreater(result.query_ms, 0)
        text = dialog.speed_text()
        self.assertRegex(text, r"Link speed, measured \d\d:\d\d:\d\d")
        self.assertRegex(text, r"live plot \d+ updates/s")
        self.assertRegex(text, r"one question and answer \d+ ms")
        self.assertIn("screen picture not timed yet", text)
        self.assertEqual([c for c in sent(sim) if not c.endswith("?")], [])
        self.assertTrue(dialog.speed.isEnabled())
        ah.pump(lambda: bench.live.running)                            # and the live view is back

    def test_the_times_of_this_session_are_remembered(self):
        bench, sim = self.bench()
        dialog = self.open_dialog(bench)
        bench.view.settings.segments[":CH1:COUPling"].button("AC").click()
        ah.pump(lambda: not bench.state.pending)
        bench.remote.refresh()
        ah.pump(lambda: bench.remote.picture is not None)
        bench.view.toolbar.single.click()
        ah.pump(lambda: bench.history.taken == 1 and not bench.loop.running)
        dialog.speed.click()
        ah.pump(lambda: bench.device.speed.result is not None)
        text = dialog.speed_text()
        self.assertRegex(text, r"setting and read-back \d+ ms")
        self.assertRegex(text, r"capture \d+ ms")
        self.assertRegex(text, r"screen picture \d+(\.\d)? (ms|s)")

    def test_open_log_file(self):
        bench, sim = self.bench()
        dialog = self.open_dialog(bench)
        dialog.open_log.click()
        self.assertEqual(self.opened, [bench.client.log_path])
        self.assertTrue(os.path.isfile(bench.client.log_path))
        with open(bench.client.log_path, encoding="utf-8") as f:
            self.assertIn("*IDN?", f.read())


if __name__ == "__main__":
    unittest.main()
