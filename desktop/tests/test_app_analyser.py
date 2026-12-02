"""Decode and measurement off the GUI thread: the Analyser on its own, and the Bench using it for
the captures of the loop."""
import shutil
import tempfile
import threading
import time
import unittest

import app_helpers as ah
from PySide6 import QtCore

from scopeapp import analyser as analyser_module, app as appmod, simbench
from scopeapp.analyser import Analyser
from scopeapp.analysis import analyse
from scopeapp.bench import Bench
from scopeapp.decoding import DecoderSettings


class OnItsOwn(unittest.TestCase):
    def setUp(self):
        ah.qapp()
        self.analyser = Analyser()
        self.addCleanup(self.analyser.shutdown)
        self.got, self.failed = [], []
        self.analyser.analysed.connect(lambda capture, result, tag: self.got.append((capture, result, tag)))
        self.analyser.failed.connect(lambda capture, why: self.failed.append((capture, why)))

    def test_the_result_is_that_of_analyse_and_comes_back_in_the_gui_thread(self):
        capture = ah.sim_capture("sim ok transaction")
        threads = []
        self.analyser.analysed.connect(lambda *a: threads.append(QtCore.QThread.currentThread()))
        self.analyser.submit(capture, DecoderSettings(), tag="first")
        self.assertEqual((self.got, self.analyser.pending), ([], 1))          # submit returns at once
        ah.pump(lambda: self.got)
        got, result, tag = self.got[0]
        expected = analyse(capture, DecoderSettings())
        self.assertIs(got, capture)
        self.assertEqual(tag, "first")
        self.assertEqual([r.text for r in result.rows], [r.text for r in expected.rows])
        self.assertEqual(len(result.rows), 3)
        self.assertEqual(result.measured.packets[1].response_delay_us, 412.0)
        self.assertIs(threads[0], QtCore.QCoreApplication.instance().thread())
        self.assertEqual(self.analyser.pending, 0)

    def test_the_work_runs_in_another_thread(self):
        seen = []
        original = analyser_module.analyse

        def watched(capture, settings):
            seen.append(threading.current_thread())
            return original(capture, settings)
        analyser_module.analyse = watched
        self.addCleanup(setattr, analyser_module, "analyse", original)
        self.analyser.submit(ah.sim_capture("sim NACK"), DecoderSettings())
        ah.pump(lambda: self.got)
        self.assertIsNot(seen[0], threading.main_thread())

    def test_results_come_in_the_order_submitted(self):
        names = ["sim ok transaction", "sim NACK", "sim framing error", "sim no reply", "sim late reply"]
        captures = [ah.sim_capture(name, number=k + 1) for k, name in enumerate(names)]
        for capture in captures:
            self.analyser.submit(capture, DecoderSettings())
        self.assertEqual(self.analyser.pending, 5)
        ah.pump(lambda: len(self.got) == 5)
        self.assertEqual([c.number for c, _, _ in self.got], [1, 2, 3, 4, 5])

    def test_the_gui_thread_is_not_held_up(self):
        """While twelve captures are decoded (more than half a second of work) the event loop keeps
        turning: a timer of 5 ms fires all along, never more than a fraction of one decode late."""
        ticks = []
        timer = QtCore.QTimer()
        timer.setInterval(5)
        timer.timeout.connect(lambda: ticks.append(time.perf_counter()))
        timer.start()
        capture = ah.sim_capture("sim ok transaction")
        t0 = time.perf_counter()
        for _ in range(12):
            self.analyser.submit(capture, DecoderSettings())
        ah.pump(lambda: len(self.got) == 12)
        took = time.perf_counter() - t0
        timer.stop()
        gaps = [b - a for a, b in zip([t0] + ticks, ticks)]
        self.assertGreater(len(ticks), took / 0.05)                           # it kept firing
        self.assertLess(max(gaps), 0.2, f"the event loop stood still for {max(gaps) * 1000:.0f} ms")

    def test_later_changes_to_the_settings_do_not_reach_into_the_work(self):
        settings = DecoderSettings(signal="A", polarity="auto")
        self.analyser.submit(ah.sim_capture("sim ok transaction"), settings)
        settings.signal, settings.polarity = "B", "normal"                    # the user changes the decoder meanwhile
        ah.pump(lambda: self.got)
        self.assertEqual(self.got[0][1].decoded.asked, "A")

    def test_forget_drops_what_is_under_way(self):
        for k in range(3):
            self.analyser.submit(ah.sim_capture("sim ok transaction", number=k + 1), DecoderSettings())
        self.analyser.forget()
        self.analyser.submit(ah.sim_capture("sim NACK", number=9), DecoderSettings())
        ah.pump(lambda: self.got)
        ah.pump_for(0.3)
        self.assertEqual([c.number for c, _, _ in self.got], [9])
        self.assertEqual(self.analyser.pending, 0)

    def test_a_failure_is_reported_and_the_thread_lives_on(self):
        self.analyser.submit("not a capture", DecoderSettings())
        self.analyser.submit(ah.sim_capture("sim NACK"), DecoderSettings())
        ah.pump(lambda: self.got and self.failed)
        self.assertEqual(self.failed[0][0], "not a capture")
        self.assertIn("Error", self.failed[0][1])


class InTheBench(ah.AppCase):
    def bench(self, sim=None):
        appmod.make_app()
        client, sim = self.make_client(sim, connect=False)
        folder = tempfile.mkdtemp(prefix="scopeapp_sessions_")
        self.addCleanup(shutil.rmtree, folder, True)
        bench = Bench(client, sessions_dir=folder, auto_look=False)
        bench.beep = lambda: None
        bench.confirm = lambda *a: False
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

    def test_the_loops_captures_are_decoded_by_the_worker_not_in_the_gui_thread(self):
        import scopeapp.bench as bench_module
        where = []
        in_worker, in_gui = analyser_module.analyse, bench_module.analyse
        analyser_module.analyse = lambda c, s: (where.append("worker"), in_worker(c, s))[1]
        bench_module.analyse = lambda c, s: (where.append("gui"), in_gui(c, s))[1]
        self.addCleanup(setattr, analyser_module, "analyse", in_worker)
        self.addCleanup(setattr, bench_module, "analyse", in_gui)
        bench, sim = self.bench()
        bench.view.toolbar.mode.button("loop").click()
        ah.pump(lambda: bench.history.taken >= 6)
        bench.view.toolbar.run.click()
        ah.pump(lambda: not bench.loop.running and bench.analyser.pending == 0)
        self.assertEqual(set(where), {"worker"})
        self.assertGreaterEqual(where.count("worker"), 6)
        # and what is on show is the newest capture with its packets
        self.assertEqual(bench.view.plot.mode, "capture")
        self.assertEqual(bench.history.current.number, bench.history.taken)
        self.assertTrue(bench.view.results.packets.table.rows_text())

    def test_every_capture_of_the_loop_reaches_history_log_and_statistics_in_order(self):
        bench, sim = self.bench(simbench.BenchSim(realistic=False, fault_every=3))
        bench.view.toolbar.log.button.click()
        bench.view.toolbar.mode.button("loop").click()
        ah.pump(lambda: bench.history.taken >= 9)
        bench.view.toolbar.run.click()
        ah.pump(lambda: not bench.loop.running and bench.analyser.pending == 0)
        numbers = [c.number for c in bench.history.captures]
        self.assertEqual(numbers, list(range(1, len(numbers) + 1)))
        self.assertEqual(bench.stats.captures, len(numbers))
        self.assertEqual(sorted({e.capture for e in bench.log.entries if e.capture}), numbers)
        self.assertEqual(bench.loop.taken, len(numbers))                      # nothing the loop took was lost

    def test_a_capture_looked_at_later_is_decoded_on_demand(self):
        bench, sim = self.bench()
        bench.view.toolbar.single.click()
        ah.pump(lambda: bench.history.taken == 1 and not bench.loop.running)
        bench._analyses.clear()                                               # as after many captures
        result = bench.analysis(bench.history.current)
        self.assertTrue(result.rows)

    def test_changing_the_decoder_while_a_capture_is_under_way(self):
        bench, sim = self.bench()
        sim.fixed_record = 0
        bench.view.toolbar.single.click()
        ah.pump(lambda: bench.analyser.pending == 1 or bench.history.taken == 1)
        bench.view.settings.signal.chosen.emit("B")                           # the user picks another signal now
        ah.pump(lambda: bench.history.taken == 1 and not bench.loop.running and bench.analyser.pending == 0)
        self.assertEqual(bench.analysis(bench.history.current).decoded.asked, "B")   # what is on show follows the setting
        self.assertEqual(len(bench.view.results.packets.table.rows_text()), 3)


if __name__ == "__main__":
    unittest.main()
