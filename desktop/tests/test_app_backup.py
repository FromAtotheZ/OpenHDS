"""The flash backup of the Device dialog (Backup page): the scope's internal flash read twice over USB by the link
(`:MEMory? F`, Link.read_flash) and written as tools/usb_backup.py writes it - usb_<date>_<time>/ with flash.bin,
flash.bin.sha256 and README.txt - and nothing written on cancel or failure. Not while the app is busy, not on a build
without the flash read, not in safe mode. Every flash here is the simulator's made-up pattern."""
import datetime
import glob
import importlib.util
import os
import shutil
import tempfile
import threading
import unittest
from unittest import mock

import app_helpers as ah
import helpers

from scopeapp import commandlog, flashbackup, simbench
from scopeapp.flashbackup import WARNING, FlashBackup
from scopelink import table
from scopelink.errors import Cancelled
from test_app_gui import BenchCase

SIZE = table.FLASH_SIZE
OLDER = 29300615                    # a release from before the flash read (build-29300615)
TOOL = os.path.join(helpers.PROJECT, "tools", "usb_backup.py")
NOW = datetime.datetime(2026, 12, 6, 15, 30, 45)
SENTENCE = ("It holds OWON's code and your scope's calibration and serial number: keep it on your PC, do not share it "
            "and do not attach it to an issue. Writing it back needs a debug probe (docs/RECOVERY.md part 5).")


def made_up(size=SIZE):
    """A flash image for the file tests: a pattern, no bytes of any scope."""
    return bytes((i * 7 + (i >> 9)) & 0xFF for i in range(size))


def temp_dir(case):
    folder = tempfile.mkdtemp(prefix="scopeapp_backup_")
    case.addCleanup(shutil.rmtree, folder, True)
    return folder


def files_in(folder):
    return sorted(os.path.relpath(p, folder).replace(os.sep, "/")
                  for p in glob.glob(os.path.join(folder, "**", "*"), recursive=True))


def flash_sent(sim, start=0):
    return [p for p in sim.received[start:] if p.startswith(b":MEMory? F")]


def load_tool():
    spec = importlib.util.spec_from_file_location("usb_backup_tool", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Files(unittest.TestCase):
    def test_the_three_files(self):
        out = temp_dir(self)
        data = made_up()
        folder = flashbackup.write_backup(data, out, build=29359584, now=NOW)
        self.assertEqual(folder, os.path.join(out, "usb_20261206_153045"))
        self.assertEqual(files_in(out), ["usb_20261206_153045", "usb_20261206_153045/README.txt",
                                         "usb_20261206_153045/flash.bin", "usb_20261206_153045/flash.bin.sha256"])
        with open(os.path.join(folder, "flash.bin"), "rb") as f:
            self.assertEqual(f.read(), data)
        sha = flashbackup.sha256(data)
        with open(os.path.join(folder, "flash.bin.sha256"), "rb") as f:
            self.assertEqual(f.read(), f"{sha}  flash.bin\n".encode("ascii"))
        with open(os.path.join(folder, "README.txt"), "rb") as f:
            readme = f.read().decode("utf-8")
        self.assertNotIn("\r", readme)
        self.assertIn("2026-12-06 15:30", readme)
        self.assertIn("(OpenHDS build 29359584)", readme)
        self.assertIn(f"SHA-256 {sha}.", readme)
        self.assertIn("Do not share it and do not attach it to an issue.", readme)
        self.assertIn("docs/RECOVERY.md, part 5", readme)

    @unittest.skipUnless(os.path.isfile(TOOL), "tools/usb_backup.py is not beside the app")
    def test_byte_for_byte_what_the_command_line_tool_writes(self):
        tool = load_tool()
        self.assertEqual(flashbackup.README, tool.README)
        data = made_up()
        ours, theirs = temp_dir(self), temp_dir(self)
        with mock.patch.object(tool, "datetime") as clock:
            clock.datetime.now.return_value = NOW
            their_folder = tool.write_backup(data, theirs, 29359584)
        our_folder = flashbackup.write_backup(data, ours, build=29359584, now=NOW)
        self.assertEqual(os.path.basename(our_folder), os.path.basename(their_folder))
        self.assertEqual(files_in(ours), files_in(theirs))
        for name in ("flash.bin", "flash.bin.sha256", "README.txt"):
            with open(os.path.join(our_folder, name), "rb") as a, open(os.path.join(their_folder, name), "rb") as b:
                self.assertEqual(a.read(), b.read(), name)
        self.assertEqual(flashbackup.sha256(data), tool.sha256(data))

    def test_a_folder_of_that_name_is_never_written_into(self):
        out = temp_dir(self)
        os.makedirs(os.path.join(out, "usb_20261206_153045"))
        with self.assertRaises(FileExistsError):
            flashbackup.write_backup(made_up(), out, now=NOW)
        self.assertEqual(files_in(out), ["usb_20261206_153045"])

    def test_a_write_that_fails_half_way_leaves_nothing(self):
        out = temp_dir(self)
        real_put = flashbackup._put
        calls = []

        def put(path, data):
            calls.append(path)
            if len(calls) == 2:
                raise OSError(28, "No space left on device")
            real_put(path, data)
        with mock.patch.object(flashbackup, "_put", put):
            with self.assertRaises(OSError):
                flashbackup.write_backup(made_up(), out, now=NOW)
        self.assertEqual(len(calls), 2)
        self.assertEqual(files_in(out), [])

    def test_the_default_folder(self):
        from PySide6 import QtCore
        ah.qapp()
        documents = QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.DocumentsLocation)
        self.assertEqual(flashbackup.default_folder(), os.path.join(os.path.normpath(documents), "OpenHDS backups"))

    def test_the_warning_word_for_word(self):
        self.assertEqual(WARNING, SENTENCE)


class Client(ah.AppCase):
    def test_the_flash_comes_back_in_the_gui_thread_with_its_progress(self):
        client, sim = self.make_client(simbench.BenchSim(realistic=False, build=table.FLASH_CAPS_BUILD))
        got, steps, replied = [], [], []
        client.replied.connect(lambda *a: replied.append(a[:2]))
        main = threading.current_thread()

        def done(value, error, seconds):
            got.append((value, error, threading.current_thread() is main))

        def progress(n, total):
            steps.append((n, total, threading.current_thread() is main))
        client.read_flash(done, progress)
        ah.pump(lambda: got, "the flash")
        value, error, in_main = got[0]
        self.assertIsNone(error)
        self.assertEqual(value, sim.flash)
        self.assertTrue(in_main)
        self.assertEqual([s[:2] for s in steps], [(n, 32) for n in range(1, 33)])
        self.assertTrue(all(s[2] for s in steps))
        self.assertEqual(replied, [])                    # (not a reply of a command: the status line stays out of it)
        self.assertEqual(client.outstanding, 0)

    def test_cancel(self):
        """read_flash gives the event that cancels it; the link lets the piece on its way finish and asks no other."""
        client, sim = self.make_client(simbench.BenchSim(realistic=False, build=table.FLASH_CAPS_BUILD))
        got = []
        cancel = client.read_flash(lambda value, error, seconds: got.append(error))
        cancel.set()
        ah.pump(lambda: got, "the end of the read")
        self.assertIsInstance(got[0], Cancelled)
        self.assertLess(len(flash_sent(sim)), 32)


class Controller(ah.AppCase):
    def make(self, build=table.FLASH_CAPS_BUILD, sim=None, **kw):
        sim = sim or simbench.BenchSim(realistic=False, build=build, **kw)
        client, sim = self.make_client(sim)
        self.holds = []
        backup = FlashBackup(client, hold=lambda: self.holds.append("hold"), release=lambda: self.holds.append("release"))
        return backup, client, sim

    def run_backup(self, backup, out):
        self.assertTrue(backup.start(out))
        ah.pump(lambda: not backup.running, "the backup to end")

    def log_rows(self, client):
        return [(e.sent, e.reply, e.state) for e in client.log.exchanges() if e.sent.startswith("Flash backup")]

    def test_reads_twice_and_writes_the_three_files(self):
        backup, client, sim = self.make()
        out = temp_dir(self)
        self.assertEqual(backup.why_not(), "")
        start = len(sim.received)
        self.run_backup(backup, out)
        folders = glob.glob(os.path.join(out, "usb_*"))
        self.assertEqual(len(folders), 1)
        folder = folders[0]
        with open(os.path.join(folder, "flash.bin"), "rb") as f:
            self.assertEqual(f.read(), sim.flash)
        self.assertEqual(sorted(os.listdir(folder)), ["README.txt", "flash.bin", "flash.bin.sha256"])
        with open(os.path.join(folder, "README.txt"), encoding="utf-8") as f:
            self.assertIn(f"(OpenHDS build {table.FLASH_CAPS_BUILD})", f.read())
        self.assertEqual(sim.received[start:], flash_sent(sim, start))          # nothing but the flash read
        self.assertEqual(len(flash_sent(sim, start)), 32)
        self.assertEqual(client.sets, [])
        self.assertEqual((backup.done, backup.total), (32, 32))
        self.assertEqual(backup.folder, folder)
        self.assertEqual(backup.sha, flashbackup.sha256(sim.flash))
        self.assertIn(folder, backup.status())
        self.assertIn(SENTENCE, backup.status())                                # said again after
        self.assertEqual(self.holds, ["hold", "release"])
        rows = self.log_rows(client)
        self.assertEqual([r[2] for r in rows], ["note", "ok"])
        self.assertIn("reading", rows[0][1])
        self.assertIn(folder, rows[1][1])

    def test_the_progress(self):
        backup, client, sim = self.make()
        seen = []
        backup.changed.connect(lambda: seen.append((backup.running, backup.done)))
        self.run_backup(backup, temp_dir(self))
        self.assertIn((True, 1), seen)
        self.assertIn((True, 32), seen)
        self.assertEqual(seen[-1], (False, 32))
        self.assertEqual(backup.fraction(), 1.0)

    def test_cancel_writes_nothing(self):
        backup, client, sim = self.make()
        out = temp_dir(self)
        self.assertTrue(backup.start(out))
        backup.cancel()
        ah.pump(lambda: not backup.running, "the backup to end")
        self.assertEqual(files_in(out), [])
        self.assertIn("Cancelled", backup.status())
        self.assertIn("nothing", backup.status())
        self.assertIsNone(backup.folder)
        self.assertLess(len(flash_sent(sim)), 32)
        self.assertEqual(self.holds, ["hold", "release"])
        self.assertEqual(self.log_rows(client)[-1][2], "note")

    def test_a_failed_read_writes_nothing(self):
        backup, client, sim = self.make()
        sim.flash = b"\xff" * SIZE                                               # blank
        out = temp_dir(self)
        self.run_backup(backup, out)
        self.assertEqual(files_in(out), [])
        self.assertIn("blank", backup.status())
        self.assertIn("Nothing was written", backup.status())
        self.assertEqual(self.log_rows(client)[-1][2], "bad")

    def test_a_folder_it_cannot_write_to_keeps_nothing(self):
        backup, client, sim = self.make()
        out = temp_dir(self)
        not_a_folder = os.path.join(out, "a file")
        with open(not_a_folder, "w") as f:
            f.write("x")
        self.run_backup(backup, not_a_folder)
        self.assertEqual(files_in(out), ["a file"])
        self.assertIn("could not be written", backup.status())
        self.assertIsNone(backup.folder)

    def test_one_at_a_time(self):
        backup, client, sim = self.make()
        out = temp_dir(self)
        self.assertTrue(backup.start(out))
        self.assertFalse(backup.start(out))
        ah.pump(lambda: not backup.running, "the backup to end")
        self.assertEqual(len(flash_sent(sim)), 32)
        self.assertEqual(len(glob.glob(os.path.join(out, "usb_*"))), 1)

    def assert_refused(self, backup, client, sim, *words):
        why = backup.why_not()
        for word in words:
            self.assertIn(word, why)
        out = temp_dir(self)
        start = len(sim.received) if sim is not None else 0
        self.assertFalse(backup.start(out))
        ah.pump_for(0.05)
        self.assertEqual(files_in(out), [])
        if sim is not None:
            self.assertEqual(flash_sent(sim, start), [])
        self.assertEqual(backup.status(), why)
        self.assertEqual(self.log_rows(client)[-1][1:], (f"not started: {why}", "bad"))
        self.assertEqual(self.holds, [])

    def test_an_older_build(self):
        backup, client, sim = self.make(build=OLDER)
        self.assert_refused(backup, client, sim, str(table.FLASH_BUILD), "Update")

    def test_a_build_that_does_not_say_it(self):
        """29354375..29359583 have the read but their `:DECode? C` does not name it: what the scope says counts."""
        backup, client, sim = self.make(build=table.FLASH_BUILD + 10)
        self.assert_refused(backup, client, sim, "does not say", str(table.FLASH_CAPS_BUILD))

    def test_safe_mode(self):
        backup, client, sim = self.make(firmware="safe")
        self.assert_refused(backup, client, sim, "safe mode", "off and on")

    def test_stock_firmware(self):
        backup, client, sim = self.make(firmware="stock", build=None)
        self.assert_refused(backup, client, sim, "OpenHDS")

    def test_no_scope(self):
        client, _ = self.make_client(connect=False)
        self.holds = []
        backup = FlashBackup(client, hold=lambda: self.holds.append("hold"))
        self.assert_refused(backup, client, None, "No scope")

    def test_busy(self):
        backup, client, sim = self.make()
        backup.blocked = lambda: "the capture loop is running"
        self.assert_refused(backup, client, sim, "Not now", "the capture loop is running")


class LogRows(unittest.TestCase):
    def test_an_action_of_the_app_is_a_row_of_its_own(self):
        ah.qapp()
        log = commandlog.CommandLog()
        log.append(1000.0, ">", ":MEMory? F 0 32768")
        log.action("Flash backup", "written to C:\\x", "ok")
        log.action("Flash backup", "failed: blank; nothing written", "bad")
        log.action("Flash backup", "reading the flash", "note")
        rows = [(e.sent, e.reply, e.took, e.state) for e in log.exchanges()]
        self.assertEqual(rows[0], (":MEMory? F 0 32768", "waiting for the reply", "", "plain"))
        self.assertEqual(rows[1:], [("Flash backup", "written to C:\\x", "", "ok"),
                                    ("Flash backup", "failed: blank; nothing written", "", "bad"),
                                    ("Flash backup", "reading the flash", "", "note")])


class Page(BenchCase):
    def make_page(self, build=table.FLASH_CAPS_BUILD, **kw):
        bench, sim = self.make_bench(simbench.BenchSim(realistic=False, build=build, **kw))
        self.out = temp_dir(self)
        self.asked_folders = []
        bench.ask_folder = lambda title, folder: (self.asked_folders.append(folder), self.out)[1]
        bench.device.show()
        d = bench.device.dialog
        d.view.chosen.emit("backup")
        return bench, sim, d

    def test_the_page(self):
        bench, sim, d = self.make_page()
        self.assertIs(d.pages.currentWidget(), d.backup_page)
        self.assertEqual(d.backup_button.text(), "Back up the scope's flash…")
        self.assertTrue(d.backup_button.isEnabled())
        self.assertFalse(d.backup_cancel.isEnabled())
        self.assertIn(SENTENCE, d.backup_warning.text())                       # said before
        self.assertEqual(d.backup_bar.fraction, 0.0)

    def test_back_up_from_the_page(self):
        bench, sim, d = self.make_page()
        start = len(sim.received)
        d.backup_button.click()
        self.assertEqual(self.asked_folders, [flashbackup.default_folder()])
        self.assertTrue(bench.device.backup.running)
        self.assertFalse(d.backup_button.isEnabled())
        self.assertTrue(d.backup_cancel.isEnabled())
        self.assertIn("flash backup", bench._bridge_blocked())                 # the bridge waits meanwhile
        self.assertIn("backup", bench._update_blocked())                       # and so does an update
        ah.pump(lambda: not bench.device.backup.running, "the backup")
        folders = glob.glob(os.path.join(self.out, "usb_*"))
        self.assertEqual(len(folders), 1)
        with open(os.path.join(folders[0], "flash.bin"), "rb") as f:
            self.assertEqual(f.read(), sim.flash)
        self.assertEqual(d.backup_bar.fraction, 1.0)
        self.assertIn(folders[0], d.backup_status.text())
        self.assertIn(SENTENCE, d.backup_status.text())                        # said after
        self.assertTrue(d.backup_button.isEnabled())
        self.assertFalse(d.backup_cancel.isEnabled())
        self.assertEqual([p for p in sim.received[start:] if not p.endswith(b"?") and b"? " not in p], [])   # no set
        self.assertEqual(bench._bridge_blocked(), "")
        bench.device._refresh_log(force=True)
        rows = [r for r in d.table.rows_text() if r[1] == "Flash backup"]
        self.assertEqual(len(rows), 2)                                         # started, written
        self.assertIn(folders[0], rows[-1][2])

    def test_cancel_from_the_page(self):
        bench, sim, d = self.make_page()
        d.backup_button.click()
        d.backup_cancel.click()
        ah.pump(lambda: not bench.device.backup.running, "the backup to end")
        self.assertEqual(files_in(self.out), [])
        self.assertIn("Cancelled", d.backup_status.text())

    def test_no_folder_chosen_nothing_is_read(self):
        bench, sim, d = self.make_page()
        bench.ask_folder = lambda title, folder: ""
        start = len(sim.received)
        d.backup_button.click()
        ah.pump_for(0.05)
        self.assertFalse(bench.device.backup.running)
        self.assertEqual(flash_sent(sim, start), [])

    def test_not_while_the_capture_loop_runs(self):
        bench, sim, d = self.make_page()
        bench.view.toolbar.mode.button("loop").click()
        ah.pump(lambda: bench.history.taken >= 1, "a capture")
        start = len(sim.received)
        self.assertFalse(bench.device.back_up())
        self.assertEqual(self.asked_folders, [])
        self.assertEqual(flash_sent(sim, start), [])
        self.assertIn("capture loop", d.backup_status.text())
        bench.device.refresh()
        self.assertFalse(d.backup_button.isEnabled())
        self.stop_loop(bench)
        bench.device.refresh()
        self.assertTrue(d.backup_button.isEnabled())

    def test_an_older_build_says_why_and_the_button_is_off(self):
        bench, sim, d = self.make_page(build=OLDER)
        self.assertFalse(d.backup_button.isEnabled())
        self.assertIn(str(table.FLASH_BUILD), d.backup_status.text())
        self.assertIn(SENTENCE, d.backup_warning.text())

    def test_the_scope_of_sim_can_be_backed_up(self):
        """`--sim` plays the firmware of the latest release, which has the flash read and says so."""
        bench, sim, d = self.make_page(build=simbench.CURRENT_BUILD)
        self.assertTrue(d.backup_button.isEnabled())


if __name__ == "__main__":
    unittest.main()
