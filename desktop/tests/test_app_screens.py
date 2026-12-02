"""The second half's screens in the window, on the simulated scope: the Remote page and the firmware
update dialog as the user meets them (the Device dialog is in test_app_device). What is on show,
what a click does, and what the app refuses."""
import os
import shutil
import tempfile
import unittest
from unittest import mock

import app_helpers as ah
from PySide6 import QtCore, QtGui

from scopeapp import app as appmod, drive, package, simbench
from scopeapp.bench import Bench
from scopeapp.simdrive import SimDrives
from scopeapp.updater import Timing

OLD, NEW = 28853997, 28861502
SPEED = 100.0


def sent(sim):
    return [p.decode("ascii") for p in sim.received]


def sets(sim):
    return [c for c in sent(sim) if not c.endswith("?")]


class ScreenCase(unittest.TestCase):
    def bench(self, sim=None, **link):
        appmod.make_app()
        self.tmp = tempfile.mkdtemp(prefix="scopeapp_screens_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        sim = sim if sim is not None else simbench.BenchSim(realistic=False)
        options = dict(ah.FAST, log_path=os.path.join(self.tmp, "link.log"))
        options.update(link)
        client = appmod.make_client(sim, **options)            # as the app makes it: with presence and a drive side
        bench = Bench(client, sessions_dir=os.path.join(self.tmp, "sessions"), auto_look=False)
        bench.asked, self.answer = [], False
        bench.confirm = lambda title, text: (bench.asked.append(title), self.answer)[1]
        bench.beep = lambda: None
        bench.default_package = os.path.join(self.tmp, "nothing-here.upp")
        bench.update_log_dir = os.path.join(self.tmp, "logs")
        self.addCleanup(self.dispose, bench)
        bench.window.show()
        client.open()
        ah.pump(lambda: bench.online and bench._frame is not None, "the first live frame")
        return bench, sim

    @staticmethod
    def dispose(bench):
        if bench.updater is not None:
            bench.updater.close()
        bench.shutdown()
        bench.view.settings._timer.stop()
        bench.window.close()
        bench.window.deleteLater()
        ah.qapp().sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        ah.qapp().processEvents()


class RemotePage(ScreenCase):
    def open(self, bench):
        bench.window.nav.buttons["remote"].click()
        return bench.window.remote, bench.remote

    def test_opening_the_page_fetches_the_first_picture(self):
        bench, sim = self.bench()
        view, remote = self.open(bench)
        ah.pump(lambda: remote.picture is not None and not remote.reading)
        has_picture, old, tag, message = view.screen_view.state()
        self.assertEqual((has_picture, old, tag), (True, False, ""))
        self.assertTrue(view.headline.text().startswith("The scope's screen at "))
        self.assertIn("not a live view", view.detail.text())
        self.assertTrue(view.refresh.isEnabled() and view.save.isEnabled())
        self.assertEqual(sent(sim).count(":SNAP?"), 1)
        bench.window.nav.buttons["bench"].click()
        bench.window.nav.buttons["remote"].click()             # coming back does not fetch another by itself
        ah.pump_for(0.1)
        self.assertEqual(sent(sim).count(":SNAP?"), 1)
        self.assertEqual(sets(sim), [])

    def test_a_new_picture_on_its_way(self):
        sim = simbench.BenchSim(realistic=True, speed=20)      # a picture takes 5.5 / 20 s
        bench, sim = self.bench(sim, time_scale=1.0)
        view, remote = self.open(bench)
        self.assertTrue(remote.reading)
        self.assertFalse(bench.live.running)                   # the live view is held ...
        self.assertEqual(bench.window.nav.status.texts()[3], "plot paused")
        self.assertEqual(view.headline.text(), "Reading the new screen")
        self.assertEqual(view.detail.text(), "The first picture is on its way.")
        self.assertFalse(view.refresh.isEnabled())
        self.assertFalse(view.bar.isHidden())
        self.assertIn("link busy: reading the screen", view.status.texts()[0])
        self.assertEqual(view.status.texts()[3], "the live plot is paused while a picture is read")
        ah.pump(lambda: remote.picture is not None and not remote.reading)
        ah.pump(lambda: bench.live.running, "the live view to come back")    # ... and comes back by itself
        first = remote.picture_time
        view.key_buttons[2].click()                            # F2, twice
        view.key_buttons[2].click()
        ah.pump(lambda: remote.reading and remote.keys_since_picture == 2, "the picture after the keys")
        ah.pump_for(0.06)
        self.assertEqual(view.headline.text(), "Reading the new screen")
        self.assertEqual(view.detail.text(), f"The picture below is from {first:%H:%M:%S}. 2 keys were sent after it was taken.")
        self.assertRegex(view.figures.text(), r"^\d+ % · \d\.\d of about \d\.\d s$")
        self.assertEqual(view.screen_view.state()[1:3], (True, f"old · {first:%H:%M:%S}"))
        self.assertEqual(view.sent.texts(), [("F2", "sent · not in the picture yet")] * 2)
        ah.pump(lambda: not remote.reading and remote.keys_since_picture == 0)
        self.assertTrue(all(text.startswith("sent · shown at ") for _, text in view.sent.texts()))
        self.assertEqual(sim.keys, [2, 2])
        self.assertEqual(sets(sim), [":DECode KEY 2", ":DECode KEY 2"])

    def test_the_keys_are_laid_out_as_on_the_mockup(self):
        bench, sim = self.bench()
        view, remote = self.open(bench)
        names = {number: button.text() or button.toolTip().split(":")[0] for number, button in view.key_buttons.items()}
        self.assertEqual(sorted(names), [1, 2, 3, 4, 5, 6, 7, 8, 10, 11, 12, 13, 14, 15, 16, 17, 18])    # no 9: System
        self.assertEqual([names[n] for n in (1, 2, 3, 4)], ["F1", "F2", "F3", "F4"])
        self.assertNotIn("System", names.values())
        soft = [view.key_buttons[n] for n in (1, 2, 3, 4)]
        screen = view.screen_view
        ah.pump_for(0.05)

        def left(w):
            return w.mapTo(view, QtCore.QPoint(0, 0)).x()

        def top(w):
            return w.mapTo(view, QtCore.QPoint(0, 0)).y()
        self.assertTrue(all(top(b) > top(screen) + screen.height() - 2 for b in soft))            # under the screen
        self.assertEqual([left(b) for b in soft], sorted(left(b) for b in soft))
        self.assertLess(abs(left(soft[0]) - left(screen)), 3)                                      # from edge to edge of it
        self.assertLess(abs(left(soft[3]) + soft[3].width() - left(screen) - screen.width()), 3)
        block = [view.key_buttons[n] for n in (5, 6, 7, 17, 15, 10, 8, 16)]                        # Mode CH Hori Trigger /
        self.assertTrue(all(left(b) > left(screen) + screen.width() for b in block))               # Measure Save Back Auto
        self.assertEqual(len({top(b) for b in block[:4]}), 1)
        self.assertEqual(len({top(b) for b in block[4:]}), 1)
        self.assertLess(top(block[0]), top(block[4]))
        self.assertEqual([left(b) for b in block[:4]], [left(b) for b in block[4:]])
        run = view.key_buttons[18]
        self.assertGreater(top(run), top(block[4]))
        self.assertGreater(run.width(), 2 * block[0].width())                                      # across the block
        up, down, lft, right = (view.key_buttons[n] for n in (11, 12, 13, 14))
        self.assertLess(top(up), top(down))
        self.assertEqual(left(up), left(down))
        self.assertTrue(left(lft) < left(down) < left(right) and top(lft) == top(down) == top(right))
        self.assertIn("asks first", view.key_buttons[5].toolTip())
        self.assertIn("asks first", view.key_buttons[16].toolTip())
        self.assertNotIn("asks first", view.key_buttons[18].toolTip())

    def test_mode_and_auto_ask_through_the_apps_question(self):
        bench, sim = self.bench()
        view, remote = self.open(bench)
        ah.pump(lambda: remote.picture is not None and not remote.reading)
        view.key_buttons[5].click()
        view.key_buttons[16].click()
        ah.pump_for(0.05)
        self.assertEqual((bench.asked, sim.keys), (["Mode", "Auto"], []))
        self.assertEqual(view.sent.texts()[0], ("Auto", "not sent · you chose Cancel"))
        self.answer = True
        view.key_buttons[16].click()
        ah.pump(lambda: sim.keys == [16])

    def test_keyboard_keys_while_the_page_has_the_focus(self):
        bench, sim = self.bench()
        view, remote = self.open(bench)
        ah.pump(lambda: remote.picture is not None and not remote.reading)
        for key in (QtCore.Qt.Key_F1, QtCore.Qt.Key_F4, QtCore.Qt.Key_Escape, QtCore.Qt.Key_Space):
            ah.qapp().sendEvent(view, QtGui.QKeyEvent(QtCore.QEvent.KeyPress, key, QtCore.Qt.NoModifier))
        ah.pump(lambda: len(sim.keys) == 4)
        self.assertEqual(sim.keys, [1, 4, 8, 18])
        self.assertTrue(sim.s["stopped"])                      # Space was Run / Stop
        ah.qapp().sendEvent(view, QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_F9, QtCore.Qt.NoModifier))
        ah.pump_for(0.05)
        self.assertEqual(len(sim.keys), 4)

    def test_nothing_goes_out_while_the_capture_loop_runs(self):
        bench, sim = self.bench()
        bench.view.toolbar.mode.button("loop").click()
        ah.pump(lambda: bench.history.taken >= 1)
        view, remote = self.open(bench)
        ah.pump_for(0.05)
        self.assertFalse(view.refresh.isEnabled() or view.key_buttons[1].isEnabled())
        self.assertIn("capture loop is running", view.unavailable.text())
        self.assertIn("capture loop is running", view.detail.text())
        self.assertFalse(remote.press(18))
        self.assertEqual((sim.keys, sent(sim).count(":SNAP?")), ([], 0))
        bench.window.nav.buttons["bench"].click()
        bench.view.toolbar.run.click()
        ah.pump(lambda: not bench.loop.running and bench.client.outstanding == 0)
        view, remote = self.open(bench)                        # now the page works, and fetches its picture
        ah.pump(lambda: remote.picture is not None)
        self.assertTrue(view.key_buttons[1].isEnabled())

    def test_without_the_patch_the_page_says_what_is_missing(self):
        bench, sim = self.bench(simbench.BenchSim(realistic=False, firmware="stock"))
        view, remote = self.open(bench)
        ah.pump_for(0.05)
        self.assertEqual(view.headline.text(), "No picture yet")
        self.assertIn("patched firmware", view.detail.text())
        self.assertIn("patched firmware", view.unavailable.text())
        self.assertFalse(view.refresh.isEnabled() or view.key_buttons[18].isEnabled() or view.save.isEnabled())
        self.assertEqual(sent(sim).count(":SNAP?"), 0)

    def test_save_scope_screen(self):
        bench, sim = self.bench()
        view, remote = self.open(bench)
        ah.pump(lambda: remote.picture is not None and not remote.reading)
        path = os.path.join(self.tmp, "screen")
        bench.ask_save = lambda title, name, pattern: path
        view.save.click()
        saved = QtGui.QImage(path + ".png")
        self.assertEqual((saved.width(), saved.height()), (320, 240))
        self.assertIn("Saved as", view.status.texts()[3])


class UpdateDialogs(ScreenCase):
    def update_bench(self, speed=SPEED, **sim_options):
        sim = simbench.BenchSim(realistic=True, speed=speed, build=OLD, **sim_options)
        bench, sim = self.bench(sim)
        bench.update_timing = Timing(speed=speed)
        bench._drives = SimDrives(sim, folder=os.path.join(self.tmp, "drive"))
        bench.default_package = os.path.join(self.tmp, "Scope.upp")
        with open(bench.default_package, "wb") as f:
            f.write(package.pack(package.app_with_build(NEW)))
        opened = []
        bench.device.open_file = opened.append
        self.opened = opened
        return bench, sim

    def open(self, bench):
        bench.window.nav.buttons["device"].click()
        bench.device.dialog.update_button.click()
        return bench.update_dialog, bench.updater

    def test_before_installing(self):
        bench, sim = self.update_bench()
        dialog, up = self.open(bench)
        self.assertTrue(dialog.isVisible())
        self.assertEqual((dialog.width(), dialog.height()), (640, 600))
        self.assertEqual((dialog.state, dialog.title.text()), ("before", "Firmware update"))
        self.assertEqual(dialog.scope_card.texts(), ("On the scope now", str(OLD), "30 Nov 2026"))
        self.assertEqual(dialog.package_card.texts(), ("Package", str(NEW), "1 Dec 2026 · newer"))
        self.assertIn("Scope.upp · 4 kB · ", dialog.file.text())
        self.assertEqual(dialog.confirm.text(), f"I have read this and want to install build {NEW}")
        self.assertIn("no way back", dialog.warn_text.text())
        self.assertFalse(dialog.confirm.isChecked() or dialog.install.isEnabled())     # not without the tick
        dialog.confirm.click()
        self.assertTrue(dialog.install.isEnabled())
        self.assertIn("The rest of the app is locked meanwhile.", dialog.foot_text.text())
        self.assertEqual([m.state for m, _, _ in dialog.steps.values()], ["todo"] * 5)
        dialog.cancel.click()
        self.assertFalse(dialog.isVisible())
        ah.pump_for(0.05)
        self.assertEqual((sim.updates_armed, sets(sim)), (0, []))          # looking at the dialog sends nothing

    def test_choosing_another_file_takes_the_tick_away(self):
        bench, sim = self.update_bench()
        dialog, up = self.open(bench)
        dialog.confirm.click()
        other = os.path.join(self.tmp, "other.upp")
        with open(other, "wb") as f:
            f.write(package.pack(package.app_with_build(NEW + 9)))
        bench.ask_open = lambda title, folder, pattern: other
        dialog.choose.click()
        self.assertEqual(dialog.package_card.texts()[1], str(NEW + 9))
        self.assertFalse(dialog.confirm.isChecked() or dialog.install.isEnabled())
        broken = os.path.join(self.tmp, "broken.upp")
        with open(broken, "wb") as f:
            f.write(b"not a package at all, but long enough to be looked at" * 10)
        bench.ask_open = lambda title, folder, pattern: broken
        dialog.choose.click()
        self.assertIn("broken.upp: the file CRC is wrong", dialog.file.text())
        self.assertIn("the file CRC is wrong", dialog.problem.text())
        self.assertFalse(dialog.confirm.isEnabled() or dialog.install.isEnabled())

    def test_refused_while_the_hunt_or_the_capture_loop_runs(self):
        bench, sim = self.update_bench()
        bench.view.toolbar.hunt.button.click()                 # the hunt is armed
        dialog, up = self.open(bench)
        dialog.confirm.click()
        self.assertIn("The hunt is running. Stop it first", dialog.problem.text())
        self.assertFalse(dialog.install.isEnabled())
        bench.install_clicked()                                # even past the button
        ah.pump_for(0.05)
        self.assertEqual((sim.updates_armed, up.phase), (0, "idle"))
        dialog.close()
        bench.device.dialog.close()
        bench.view.toolbar.hunt.button.click()
        bench.view.toolbar.mode.button("loop").click()
        ah.pump(lambda: bench.history.taken >= 1)
        dialog, up = self.open(bench)
        dialog.confirm.click()
        self.assertIn("The capture loop is running. Stop it first", dialog.problem.text())
        self.assertFalse(dialog.install.isEnabled())
        bench.install_clicked()
        ah.pump_for(0.05)
        self.assertEqual(sim.updates_armed, 0)
        dialog.close()
        bench.device.dialog.close()
        bench.view.toolbar.run.click()
        ah.pump(lambda: not bench.loop.running and bench.client.outstanding == 0)

    def test_where_the_platform_cannot_do_it_the_dialog_says_so(self):
        bench, sim = self.update_bench()
        bench._drives = drive.WindowsDrives()
        with mock.patch.object(drive, "PLATFORM", "posix"):
            dialog, up = self.open(bench)
            dialog.confirm.click()
            self.assertIn("needs Windows", dialog.problem.text())
            self.assertFalse(dialog.install.isEnabled())
            bench.install_clicked()
        self.assertEqual(sim.updates_armed, 0)

    def test_installing_and_installed(self):
        bench, sim = self.update_bench()
        bench._drives.slow = 0.15                              # the read-back takes a moment: the copy step can be seen
        dialog, up = self.open(bench)
        dialog.confirm.click()
        dialog.install.click()
        self.assertEqual((dialog.state, dialog.title.text()), ("running", "Firmware update: installing"))
        self.assertFalse(dialog.closable or dialog.close_button.isEnabled() or dialog.cancel.isEnabled())
        dialog.close()                                         # cannot be closed in the middle
        self.assertTrue(dialog.isVisible())
        self.assertFalse(dialog.info.isHidden())
        ah.pump(lambda: up._stage == "copying", "the copy step")
        ah.pump_for(0.05)
        marks = {key: m.state for key, (m, _, _) in dialog.steps.items()}
        self.assertEqual(marks, {"check": "done", "arm": "done", "copy": "doing", "restart": "todo", "confirm": "todo"})
        self.assertFalse(dialog.copy_bar.isHidden())
        self.assertRegex(dialog.steps["copy"][2].text(), r"^\d+\.\d of about 9 s$")
        self.assertRegex(dialog.times.text(), r"^\d+\.\d s so far · about \d+ s to go$")
        self.assertFalse(bench.live.running)
        self.assertEqual(bench.connection.held, "firmware update")
        ah.pump(lambda: up.phase == "done", "the update to end")
        self.assertEqual((dialog.state, dialog.title.text()), ("done", "Firmware update: installed"))
        self.assertEqual(dialog.headline.text(), f"Installed. The scope runs build {NEW}.")
        self.assertIn(f"It ran {OLD} · 30 Nov 2026 before", dialog.detail.text())
        self.assertEqual(dialog.scope_card.texts(), ("On the scope now", str(NEW), "1 Dec 2026"))
        self.assertEqual(dialog.package_card.texts(), ("Package", str(NEW), "1 Dec 2026 · installed"))
        self.assertEqual([m.state for m, _, _ in dialog.steps.values()], ["done"] * 5)
        self.assertRegex(dialog.times.text(), r"^\d+\.\d s in all · the install reset the scope's settings$")
        self.assertTrue(dialog.closable and not dialog.close_done.isHidden() and dialog.install.isHidden())
        self.assertEqual(sets(sim), [":DECode UPDATE 45"])
        self.assertEqual(sim.build, NEW)
        ah.pump(lambda: bench.live.running, "the live view to come back")
        self.assertEqual(bench.device.dialog.fact_texts()["Patch build"], f"{NEW} · 1 Dec 2026")    # the Device dialog follows
        dialog.log_button.click()
        self.assertEqual(self.opened, [up.log_path])
        dialog.close_done.click()
        self.assertFalse(dialog.isVisible())
        self.assertEqual(bench.connection.held, "")
        self.assertEqual(sim.crashes, [])

    def test_not_confirmed_and_look_again(self):
        bench, sim = self.update_bench()
        sim.update_seconds = 10 ** 7                           # the scope does not come back
        dialog, up = self.open(bench)
        dialog.confirm.click()
        dialog.install.click()
        ah.pump(lambda: up.outcome is not None, "the outcome")
        ah.pump_for(0.05)
        self.assertEqual((dialog.state, dialog.title.text()), ("failed", "Firmware update: not confirmed"))
        self.assertEqual(dialog.headline.text(), "Not confirmed. The scope has not come back.")
        self.assertEqual(dialog.scope_card.texts(), ("Last read from the scope", str(OLD), "30 Nov 2026 · before the update"))
        marks = [m.state for m, _, _ in dialog.steps.values()]
        self.assertEqual(marks, ["done", "done", "done", "failed", "todo"])
        self.assertRegex(dialog.steps["restart"][2].text(), r"^no USB device after \d+ s$")
        self.assertEqual(dialog.steps["confirm"][2].text(), "not reached")
        self.assertFalse(dialog.advice_box.isHidden())
        self.assertTrue(dialog.advice.text().startswith("1. Wait. The app keeps looking every 2 s"))
        self.assertIn("3. If it starts but misbehaves, hold Back while switching on.", dialog.advice.text())
        self.assertRegex(dialog.foot_text.text(), r"^still looking · last try \d+ s ago$")
        self.assertFalse(dialog.look.isHidden())
        self.assertTrue(dialog.closable)
        sim.restart()                                          # switched off and on by the user
        dialog.look.click()
        ah.pump(lambda: not up.looking, "the last step")
        self.assertEqual((dialog.state, dialog.headline.text()), ("done", f"Installed. The scope runs build {NEW}."))
        self.assertTrue(dialog.look.isHidden())

    def test_every_update_is_agreed_to_anew(self):
        bench, sim = self.update_bench()
        dialog, up = self.open(bench)
        dialog.confirm.click()
        self.assertTrue(dialog.install.isEnabled())
        dialog.cancel.click()
        bench.device.dialog.update_button.click()              # opened again: the tick is gone
        self.assertTrue(dialog.isVisible())
        self.assertIsNot(bench.updater, up)
        self.assertFalse(dialog.confirm.isChecked() or dialog.install.isEnabled())
        self.assertEqual(sim.updates_armed, 0)

    def test_closing_the_failed_dialog_hands_the_looking_back_to_the_app(self):
        bench, sim = self.update_bench()
        sim.update_seconds = 10 ** 7
        dialog, up = self.open(bench)
        dialog.confirm.click()
        dialog.install.click()
        ah.pump(lambda: up.outcome is not None, "the outcome")
        dialog.cancel.click()                                  # it says Close in this state
        self.assertFalse(dialog.isVisible())
        self.assertEqual((up.looking, bench.connection.held), (False, ""))
        self.assertFalse(bench.online)


if __name__ == "__main__":
    unittest.main()
