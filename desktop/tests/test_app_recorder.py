"""The long-run recorder: which captures are kept and which only counted, the memory bound, counts
per minute, the share of bus time observed, and the autosave - then the same on the Bench with the
simulated scope: a recording, a file written while it runs, and that file opened again.
"""
import datetime
import os
import unittest

import app_helpers as ah
import numpy as np

from scopeapp import recorder as rec, session, simbench
from scopeapp.capture import Capture
from scopeapp.history import History
from scopeapp.recorder import Recorder, RecorderSettings
from scopeapp.sessionlog import SessionLog
from test_app_gui import BenchCase

T0 = datetime.datetime(2026, 12, 1, 22, 0, 0)


def at(seconds):
    return T0 + datetime.timedelta(seconds=seconds)


def capture(number, kept="", pinned=False, samples=8000):
    out = Capture.from_codes(np.zeros(samples, dtype=np.int8), np.zeros(samples, dtype=np.int8), number=number,
                             time=at(number))
    out.pinned = pinned
    if kept:
        out.extra["kept"] = kept
    return out


class Settings(unittest.TestCase):
    def test_texts_as_typed(self):
        self.assertEqual([rec.parse_duration(t) for t in ("60 s", "5 min", "2 h", "90", "0.5 min", "1.5h", "10sec", "soon", "")],
                         [60.0, 300.0, 7200.0, 90.0, 30.0, 5400.0, 10.0, None, None])
        self.assertEqual([rec.parse_size(t) for t in ("100 MB", "1 GB", "500", "64000 kB", "2.5gb", "lots")],
                         [100e6, 1e9, 500e6, 64e6, 2.5e9, None])
        s = RecorderSettings()
        self.assertEqual((s.every_seconds, s.memory_bytes, s.autosave_seconds, s.problems()), (60.0, 100e6, 300.0, []))
        s = RecorderSettings("often", "0.1 MB", "0")
        self.assertEqual((s.every_seconds, s.memory_bytes, s.autosave_seconds), (60.0, 1e6, 300.0))
        self.assertEqual(s.problems(), ["`often` is no interval: 60 s is used", "the memory bound is at least 1 MB",
                                        "`0` is no interval: 5 min is used"])
        self.assertEqual(RecorderSettings.from_json(RecorderSettings("10 s", "8 MB", "30 s").to_json()),
                         RecorderSettings("10 s", "8 MB", "30 s"))


class KeepOrDrop(unittest.TestCase):
    def recorder(self, every="60 s"):
        r = Recorder(RecorderSettings(every=every))
        r.start(T0)
        return r

    def take(self, r, seconds, errors=0, reasons=()):
        why = r.decide(at(seconds), errors, reasons)
        r.count(at(seconds), why, errors, bool(reasons), duration=0.008)
        return why

    def test_hits_and_errors_are_kept_and_one_ordinary_capture_per_interval(self):
        r = self.recorder()
        self.assertEqual(self.take(r, 0.2), "sample")              # the first ordinary one at once
        self.assertEqual([self.take(r, s) for s in (0.4, 10, 59.9)], ["", "", ""])
        self.assertEqual(self.take(r, 20, reasons=["NACK", "PID 0201"]), "hit: NACK")
        self.assertEqual(self.take(r, 21, errors=2), "error")
        self.assertEqual(self.take(r, 22, errors=1, reasons=["bad reply"]), "hit: bad reply")
        self.assertEqual(self.take(r, 60.1), "")                   # 59.9 s after the last ordinary one that was kept
        self.assertEqual(self.take(r, 60.3), "sample")
        self.assertEqual(self.take(r, 61), "")
        self.assertEqual((r.seen, r.kept, r.dropped, r.samples, r.errors, r.hits), (10, 5, 5, 2, 2, 2))

    def test_a_hit_does_not_use_up_the_interval(self):
        r = self.recorder("10 s")
        self.take(r, 0)
        self.take(r, 9, reasons=["NACK"])
        self.assertEqual(self.take(r, 10.5), "sample")

    def test_nothing_is_decided_while_no_recording_runs(self):
        r = Recorder()
        self.assertEqual(r.decide(T0, 1, ["NACK"]), "")
        r.count(T0, "error", 1)
        self.assertEqual((r.seen, r.status(T0)), (0, ("off", False)))

    def test_counts_per_minute_and_the_share_of_bus_time(self):
        r = self.recorder()
        for second in range(0, 150):                               # 5 captures a second for 2.5 minutes
            for tenth in range(5):
                self.take(r, second + tenth / 5, errors=1 if (second, tenth) in ((70, 0), (71, 0), (130, 3)) else 0)
        self.assertEqual([(m.start, m.seen, m.kept, m.errors, m.hits) for m in r.minutes],
                         [(at(0), 300, 1, 0, 0), (at(60), 300, 3, 2, 0), (at(120), 150, 2, 1, 0)])
        self.assertAlmostEqual(r.minutes[0].coverage, 300 * 0.008 / 60)
        self.assertAlmostEqual(r.coverage(at(150)), 750 * 0.008 / 150)
        self.assertEqual(r.status(at(150)), ("recording 2:30 · 6 kept", True))
        r.stop(at(150))
        self.assertEqual(r.status(at(9999)), ("ended after 2:30 · 6 kept", False))
        self.assertAlmostEqual(r.coverage(at(9999)), 0.04)
        self.assertEqual((r.seen, r.kept, r.dropped), (750, 6, 744))

    def test_only_a_day_of_minutes_is_held(self):
        r = self.recorder()
        for minute in range(rec.MINUTES_KEPT + 30):
            self.take(r, minute * 60 + 1)
        self.assertEqual((len(r.minutes), r.minutes[0].start, r.seen), (rec.MINUTES_KEPT, at(30 * 60), rec.MINUTES_KEPT + 30))

    def test_the_rule_in_words(self):
        r = Recorder(RecorderSettings(every="2 min"))
        self.assertEqual(r.rule("NACK, any error · save, beep"),
                         "Kept: every capture that matches the hunt conditions (NACK, any error) or carries an error, and one "
                         "ordinary capture every 120 s. The rest is counted, and its samples are dropped.")


class MemoryBound(unittest.TestCase):
    def test_ordinary_samples_go_first_then_the_oldest_hits_never_a_pin(self):
        r = Recorder(RecorderSettings(memory="1 MB"))               # 62 captures of 16 kB
        held = [capture(1, "hit: NACK"), capture(2, "sample", pinned=True), capture(3, "sample"), capture(4, "error"),
                capture(5, "sample"), capture(6)] + [capture(k, "error") for k in range(7, 63)]
        self.assertEqual(sum(c.nbytes for c in held), 992_000)
        keep, let_go = r.plan(held, capture(100, "sample"))
        self.assertEqual((keep, [c.number for c in let_go]), (True, [3]))          # one ordinary sample makes the room
        keep, let_go = r.plan(held, capture(100, "hit: NACK", samples=40_000))
        self.assertEqual((keep, [c.number for c in let_go]), (True, [3, 5, 6, 1, 4]))   # samples, then hits by age; not the pin
        keep, let_go = r.plan(held, capture(100, "sample"), protect=[held[2]])
        self.assertEqual([c.number for c in let_go], [5])           # the capture on show stays
        self.assertEqual((r.let_go, r.refused, r.full), (7, 0, False))

    def test_pinned_captures_alone_can_fill_it_and_then_new_ones_are_not_kept(self):
        r = Recorder(RecorderSettings(memory="1 MB"))
        held = [capture(k, "hit: NACK", pinned=True) for k in range(1, 63)]
        keep, let_go = r.plan(held, capture(100, "error"))
        self.assertEqual((keep, let_go, r.full, r.refused), (False, [], True, 1))
        held[0].pinned = False
        self.assertEqual(r.plan(held, capture(100, "error")), (True, [held[0]]))
        self.assertFalse(r.full)

    def test_history_lets_go_of_what_it_is_told_to(self):
        history = History(limit=10)
        held = [capture(k) for k in range(1, 6)]
        for c in held:
            history.add(c)
        history.show(held[1])
        calls = []
        history.listeners.append(lambda: calls.append(1))
        history.drop([held[0], held[1], held[3]])
        self.assertEqual(([c.number for c in history.captures], history.taken), ([3, 5], 5))
        self.assertIs(history.current, held[4])                    # the one on show went: the newest takes its place
        self.assertEqual(len(calls), 1)
        history.drop([])
        self.assertEqual(len(calls), 1)


class Autosave(unittest.TestCase):
    def test_due_once_per_interval(self):
        r = Recorder(RecorderSettings(autosave="5 min"))
        self.assertFalse(r.autosave_due(T0))
        r.start(T0)
        self.assertEqual([r.autosave_due(at(s)) for s in (0, 299, 300, 400)], [False, False, True, True])
        r.autosaved(at(301), "a.scopesession.npz")
        self.assertEqual((r.autosaves, r.autosave_path, r.autosave_due(at(600)), r.autosave_due(at(601))),
                         (1, "a.scopesession.npz", False, True))
        r.autosaved(at(601), error="disk full")                    # a failed write: said, and tried again an interval on
        self.assertEqual((r.autosaves, r.autosave_error, r.autosave_due(at(700)), r.autosave_due(at(901))),
                         (1, "disk full", False, True))
        r.stop(at(902))
        self.assertFalse(r.autosave_due(at(5000)))

    def test_round_trip_and_a_file_from_a_recording_that_never_stopped(self):
        r = Recorder(RecorderSettings("10 s", "8 MB", "30 s"))
        r.start(T0)
        for second in range(0, 130, 2):
            why = r.decide(at(second), 1 if second == 64 else 0)
            r.count(at(second), why, 1 if second == 64 else 0, duration=0.008)
        running = r.to_json()
        r.stop(at(130), "stopped by the user")
        again = Recorder.from_json(r.to_json())
        self.assertEqual(again.to_json(), r.to_json())
        self.assertEqual((again.settings, again.seen, again.kept, again.errors, len(again.minutes), again.ended, again.why_ended),
                         (r.settings, 65, 14, 1, 3, at(130), "stopped by the user"))
        self.assertEqual(again.status(at(99999)), ("ended after 2:10 · 14 kept", False))
        crashed = Recorder.from_json(running, saved=at(125))
        self.assertEqual((crashed.running, crashed.ended, crashed.seen), (False, at(125), 65))
        self.assertIn("written while the recording ran", crashed.why_ended)
        self.assertEqual(Recorder.from_json({}).status(T0), ("off", False))
        self.assertEqual(Recorder.from_json({"settings": {"every": "2 s"}}).settings.every, "2 s")


class BoundedLog(unittest.TestCase):
    class Row:
        n, state, check, kind, family, route, content, measured, is_nack = 1, "ok", "ok", "DMX", "dmx", "", "", "", False

        def __init__(self, error=False):
            self.is_error = error

    def test_entries_of_dropped_captures_are_counted_not_listed(self):
        log = SessionLog()
        log.start(T0)
        log.add_capture(capture(1), [self.Row(), self.Row(True)])
        log.add_capture(capture(2), [self.Row(), self.Row(True)], listed=False)
        self.assertEqual((log.captures, log.packets, log.errors, [e.capture for e in log.entries]), (2, 4, 2, [1, 1]))

    def test_a_limit_drops_the_oldest_entries_and_says_how_many(self):
        log = SessionLog()
        log.limit = 5
        log.start(T0)
        for number in range(1, 5):
            log.add_capture(capture(number), [self.Row(), self.Row()])
        self.assertEqual(([e.capture for e in log.entries], log.packets, log.trimmed), ([2, 3, 3, 4, 4], 8, 3))
        again = SessionLog.from_json(log.to_json())
        self.assertEqual((len(again.entries), again.packets, again.trimmed), (5, 8, 3))


class OnTheBench(BenchCase):
    """A recording on the simulated scope: a fault in every third capture, the rest ordinary."""

    def recording(self, every="1 h", memory="100 MB", autosave="5 min", **kw):
        sim = simbench.BenchSim(realistic=False, fault_every=3)
        bench, sim = self.make_bench(sim, **kw)
        r = bench.recording
        r.recorder.settings.every, r.recorder.settings.memory, r.recorder.settings.autosave = every, memory, autosave
        bench.view.results.tabs["recorder"].click()
        return bench, sim, r

    def end(self, bench):
        bench.recording.page.switch.click()
        ah.pump(lambda: not bench.loop.running and bench.client.outstanding == 0 and not bench.recording.recorder.running
                and not bench.recording.writing, "the recording to end")

    def test_only_what_matters_is_kept_and_everything_is_counted(self):
        bench, sim, r = self.recording()
        page, v = r.page, bench.view
        self.assertEqual((page.switch.text(), page.texts()[0]), ("Start recording", "off"))
        self.assertEqual(page.rule.text(), "Kept: every capture that matches the hunt conditions (NACK, any error) or carries "
                                           "an error, and one ordinary capture every 3600 s. The rest is counted, and its "
                                           "samples are dropped.")
        v.toolbar.log.button.click()
        v.toolbar.hunt.button.click()
        page.switch.click()                                        # Start recording: the loop starts with it
        self.assertTrue(r.recorder.running)
        self.loop_to(bench, 19)
        self.assertEqual((bench.mode, bench.loop.running, page.switch.text()), ("loop", True, "Stop recording"))
        self.assertTrue(page.texts()[0].startswith("recording 0:0"))
        self.assertTrue(v.results.tabs["recorder"].text().startswith("Recorder  0:0"))
        self.assertIn("recording · not saved yet", v.status.texts()[3])
        self.assertIn("sweep Single (was Auto)", v.hint.text.text())          # what the loop holds is on show as always
        self.end(bench)
        rec_, history = r.recorder, bench.history
        taken = history.taken
        self.assertGreaterEqual(taken, 19)
        kept = [(c.number, c.extra.get("kept", "").split(":")[0]) for c in history.captures]
        faults = [n for n in range(1, taken + 1) if n % 3 == 0]
        self.assertEqual(kept, sorted([(1, "sample")] + [(n, "hit") for n in faults]))    # the first, and every fault
        self.assertEqual((rec_.seen, rec_.kept, rec_.dropped, rec_.samples), (taken, 1 + len(faults), taken - 1 - len(faults), 1))
        self.assertEqual((rec_.errors, rec_.hits), (len([n for n in faults if n % 18 != 3]), len(faults)))
        # counted all the same: statistics, log counters, RDM book
        self.assertEqual((bench.stats.captures, bench.log.captures), (taken, taken))
        self.assertEqual({e.capture for e in bench.log.entries if e.capture}, {n for n, why in kept})     # listed: kept ones
        self.assertGreater(bench.log.packets, len([e for e in bench.log.entries if not e.is_event]))
        self.assertEqual([e.check for e in bench.log.entries if e.is_event], ["recording started", "recording ended"])
        self.assertGreater(bench.rdm.book.total, len(history.captures))
        # a hit is labelled, not pinned (a pin is never let go)
        self.assertEqual(history.pinned, 0)
        self.assertEqual(history.by_number(3).label, "NACK")
        # the scope is as it was, the page says how it went
        self.assertEqual((sim.s["sweep"], sim.s["stopped"], sim.dec["mem_both"]), ("AUTo", False, False))
        status, counters = page.texts()
        self.assertTrue(status.startswith("ended after 0:0") and status.endswith(f"{rec_.kept} kept"))
        self.assertEqual((counters["seen"], counters["kept"], counters["errors"]), (str(taken), str(rec_.kept), str(rec_.errors)))
        self.assertRegex(counters["coverage"], r"^\d+\.\d %$")
        self.assertEqual(page.counters["kept"].extra.text(), f"{rec_.hits} hits · 1 samples")
        self.assertEqual(page.table.rows_text()[0][1:5], [str(taken), str(rec_.kept), str(rec_.errors), str(rec_.hits)])
        self.assertEqual(v.results.tabs["recorder"].text(), "Recorder")
        self.assertEqual(history.limit, 2000)                      # back to keeping by count
        self.assertEqual(sim.crashes, [])

    def test_one_ordinary_capture_per_interval(self):
        bench, sim, r = self.recording(every="2 s")
        clock = [datetime.datetime(2026, 12, 1, 22, 0, 0)]
        r.now = lambda: clock[0]
        sim.fault_every = 0                                        # ordinary captures only
        r.page.switch.click()
        self.loop_to(bench, 3)
        self.assertEqual([c.number for c in bench.history.captures], [1])
        clock[0] += datetime.timedelta(seconds=2.5)
        first = bench.history.taken
        self.loop_to(bench, first + 3)
        self.assertEqual(len(bench.history.captures), 2)
        self.assertEqual(bench.history.captures[1].extra["kept"], "sample")
        self.end(bench)

    def test_the_memory_bound_holds(self):
        bench, sim, r = self.recording(every="0 s", memory="1 MB")      # every capture kept: 62 of them fit
        r.page.switch.click()
        self.loop_to(bench, 80)
        self.assertLessEqual(bench.history.nbytes, 1_000_000)
        self.assertEqual(bench.history.kept, 62)
        self.assertGreater(r.recorder.let_go, 0)
        self.assertGreater(bench.history.captures[0].number, 1)    # the oldest went
        ah.pump(lambda: r.page.counters["memory"].value.text() == "1.0 MB", "the page to show the memory held")
        self.assertEqual(r.page.counters["memory"].extra.text(), "of 1.0 MB · 62 held")
        self.end(bench)
        self.assertLessEqual(bench.history.nbytes, 1_000_000)
        self.assertGreaterEqual(bench.history.limit, 2000)

    def test_the_file_is_written_while_it_runs_and_opens_after_a_crash(self):
        bench, sim, r = self.recording(autosave="0.3 s")
        bench.view.toolbar.log.button.click()
        r.page.switch.click()
        ah.pump(lambda: r.recorder.autosaves >= 2 and bench.history.taken >= 12, "two autosaves")
        path = r.recorder.autosave_path
        self.assertTrue(os.path.isfile(path) and path == bench.session_path)
        self.assertFalse(os.path.exists(path + ".part") and not r.writing)
        self.assertRegex(r.page.saved.text(), r"^saved \d\d:\d\d:\d\d · next in 0:00\n" + os.path.basename(path).replace(".", r"\.") + "$")
        self.assertIn("recording · saved ", bench.view.status.texts()[3])
        # the app dies here: what the file holds is what another run opens, with no scope
        data = session.load(path)
        self.assertIsNone(data.recorder["ended"])
        gone = simbench.BenchSim(realistic=False)
        gone.disappear()
        other, gone = self.make_bench(gone, connect=False)
        self.assertTrue(other.open_session(path))
        self.assertEqual([c.number for c in other.history.captures], [c.number for c in data.captures])
        self.assertGreaterEqual(other.history.kept, 2)
        self.assertEqual((other.stats.captures, other.log.captures), (data.stats["captures"], data.log["captures"]))
        self.assertGreaterEqual(other.stats.captures, 4)
        self.assertEqual(other.stats.headline()[0].split(" in ")[0], f"{other.stats.captures} captures")
        self.assertEqual(len(other.log.entries), len(data.log["entries"]))
        self.assertEqual(other.rdm.book.total, data.rdm["total"])
        back = other.recording.recorder
        self.assertEqual((back.running, back.seen, back.kept), (False, data.recorder["seen"], data.recorder["kept"]))
        self.assertIn("written while the recording ran", back.why_ended)
        other.view.results.tabs["recorder"].click()
        self.assertTrue(other.recording.page.texts()[0].startswith("ended after "))
        self.assertIn("written while the recording ran", other.recording.page.saved.text())
        self.assertEqual(other.analysis(other.history.captures[0]).rows[0].kind, "RDM GET")      # the samples are there
        self.end(bench)

    def test_a_pulled_cable_ends_the_recording_and_what_was_captured_is_in_the_file(self):
        bench, sim, r = self.recording()
        r.page.switch.click()
        self.loop_to(bench, 7)
        sim.disappear()
        ah.pump(lambda: not r.recorder.running and r.recorder.autosaves >= 1 and not r.writing, "the last save")
        self.assertIn("the link was lost", r.recorder.why_ended)
        data = session.load(r.recorder.autosave_path)
        self.assertEqual([c.number for c in data.captures], [c.number for c in bench.history.captures])
        self.assertEqual((data.recorder["seen"], data.recorder["why_ended"]), (r.recorder.seen, r.recorder.why_ended))
        self.assertEqual(data.stats["captures"], bench.stats.captures)
        self.assertIn("recording ended", [e["check"] for e in data.log["entries"]])

    def test_stop_in_the_toolbar_ends_it_too_and_a_proper_end_reopens_as_ended(self):
        bench, sim, r = self.recording()
        r.page.switch.click()
        self.loop_to(bench, 5)
        bench.view.toolbar.run.click()                             # Stop: the loop, and the recording with it
        ah.pump(lambda: not bench.loop.running and not r.recorder.running and r.recorder.autosaves >= 1 and not r.writing)
        self.assertEqual(r.recorder.why_ended, "the capture loop was stopped")
        self.assertEqual(r.page.saved.text().split(chr(10))[1], os.path.basename(bench.session_path))
        before = r.recorder.to_json()
        gone = simbench.BenchSim(realistic=False)
        gone.disappear()
        other, gone = self.make_bench(gone, connect=False)
        self.assertTrue(other.open_session(r.recorder.autosave_path))
        self.assertEqual(other.recording.recorder.to_json(), before)
        other.view.results.tabs["recorder"].click()
        self.assertEqual(other.recording.page.table.rows_text(), r.page.table.rows_text())
        self.assertFalse(other.recording.page.switch.isEnabled())  # no scope: nothing to record

    def test_closing_the_app_ends_the_recording_and_writes_it(self):
        bench, sim, r = self.recording()
        r.page.switch.click()
        self.loop_to(bench, 5)
        bench.shutdown()
        self.assertEqual((r.recorder.running, r.recorder.why_ended), (False, "the app was closed"))
        data = session.load(session.path_for(bench.session_name, bench.sessions_dir))
        self.assertEqual([c.number for c in data.captures], [c.number for c in bench.history.captures])
        self.assertEqual((data.recorder["why_ended"], data.recorder["seen"]), ("the app was closed", r.recorder.seen))
        self.assertEqual((sim.s["sweep"], sim.dec["mem_both"]), ("AUTo", False))      # and the scope was put back

    def test_settings_typed_on_the_page(self):
        bench, sim, r = self.recording()
        page = r.page
        self.assertEqual({k: e.text() for k, e in page.fields.items()}, {"every": "1 h", "memory": "100 MB", "autosave": "5 min"})
        page.settingEdited.emit("every", "30 s")
        page.settingEdited.emit("memory", "plenty")
        self.assertEqual((r.recorder.settings.every_seconds, r.recorder.settings.memory_bytes), (30.0, 100e6))
        self.assertEqual(page.problems.text(), "`plenty` is no size: 100 MB is used")
        self.assertFalse(page.problems.isHidden())
        self.assertIn("one ordinary capture every 30 s", page.rule.text())
        self.assertEqual(sim.received.count(b":TRIGger:SWEep SINGle"), 0)      # typing sends nothing


if __name__ == "__main__":
    unittest.main()
