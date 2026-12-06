"""The app's link side against the simulator: the worker and its queue, the settings read-back
rule, the live poller and the capture loop. Nothing here can reach the real scope (app_helpers)."""
import glob
import os
import time
import unittest

import app_helpers as ah
import numpy as np

import scopelink
from scopelink import models, parsers
from scopelink.table import TIMEBASES
from scopelink.errors import BadArgument, ConfirmationRequired, LinkClosed, PreconditionFailed, UnknownCommand
from scopeapp import links, safety, simbench
from scopeapp.captureloop import CaptureLoop
from scopeapp.live import LivePoller
from scopeapp.scopestate import ScopeState, show, step_scale, step_timebase
from scopeapp.worker import ScopeClient

HEAD = ":DATa:WAVe:SCReen:HEAD"


def sent(sim):
    """The commands the simulated scope received, as text."""
    return [p.decode("ascii") for p in sim.received]


def sets(sim):
    return [c for c in sent(sim) if not c.endswith("?")]


class Answers:
    """Collects callback results."""

    def __init__(self):
        self.got = []

    def __call__(self, value, error, seconds):
        self.got.append((value, error, seconds))

    @property
    def done(self):
        return bool(self.got)

    @property
    def value(self):
        return self.got[-1][0]

    @property
    def error(self):
        return self.got[-1][1]


class RealScopeIsOffLimits(unittest.TestCase):
    def test_the_switch_is_set_for_every_test(self):
        self.assertEqual(os.environ.get(safety.ENV), "1")
        self.assertTrue(safety.real_forbidden())

    def test_open_usb_raises_before_usb_is_touched(self):
        import scopelink.transport as transport
        made = []
        original = transport.UsbTransport

        class Trap(original):
            def __init__(self, *a, **kw):
                made.append(1)
                raise AssertionError("the USB transport was created")
        transport.UsbTransport = Trap
        try:
            with self.assertRaises(safety.RealScopeForbidden):
                links.open_usb()
        finally:
            transport.UsbTransport = original
        self.assertEqual(made, [])

    def test_a_client_on_usb_ends_offline_and_says_why(self):
        ah.qapp()
        client = ScopeClient(lambda tap: links.open_usb(tap=tap))
        self.addCleanup(client.shutdown)
        client.open()
        ah.pump(lambda: client.state == "lost", "the refusal")
        self.assertIn("SCOPEAPP_FORBID_REAL", client.reason)

    def test_without_the_switch_the_check_passes(self):
        old = os.environ.pop(safety.ENV)
        try:
            safety.check_real_allowed()
            os.environ[safety.ENV] = "0"
            safety.check_real_allowed()
        finally:
            os.environ[safety.ENV] = old
        with self.assertRaises(safety.RealScopeForbidden):
            safety.check_real_allowed()

    def test_only_links_py_names_the_usb_transport(self):
        """No other module of the app can open USB: none of them mentions the transport or connect_usb."""
        folder = os.path.dirname(os.path.abspath(links.__file__))
        offenders = []
        for path in glob.glob(os.path.join(folder, "**", "*.py"), recursive=True):
            if os.path.basename(path) == "links.py":
                continue
            with open(path, encoding="utf-8") as f:
                text = f.read()
            if "UsbTransport" in text or "connect_usb" in text or "import usb" in text:
                offenders.append(os.path.relpath(path, folder))
        self.assertEqual(offenders, [])

    def test_no_module_goes_around_the_command_table(self):
        """Commands are table paths: outside links.py nothing touches a transport, the gate or a Command."""
        folder = os.path.dirname(os.path.abspath(links.__file__))
        offenders = []
        for path in glob.glob(os.path.join(folder, "**", "*.py"), recursive=True):
            if os.path.basename(path) == "links.py":
                continue
            with open(path, encoding="utf-8") as f:
                text = f.read()
            if any(word in text for word in ("scopelink.transport", "scopelink.gate", "import gate", "Transport(",
                                             "Command(", ".write(b", "._exchange(")):
                offenders.append(os.path.relpath(path, folder))
        self.assertEqual(offenders, [])


class Client(ah.AppCase):
    def test_connects_and_knows_what_it_talks_to(self):
        client, sim = self.make_client()
        self.assertTrue(client.connected and client.patch and client.simulated)
        self.assertEqual(client.identity.firmware, scopelink.Firmware.PATCHED)
        self.assertEqual(sent(sim), ["*IDN?", ":MODel?", ":DECode?"])

    def test_query_and_set_come_back_as_callbacks_in_the_gui_thread(self):
        from PySide6 import QtCore
        client, sim = self.make_client()
        threads = []
        a, b = Answers(), Answers()
        client.query(":CH1:SCALe", lambda *r: (threads.append(QtCore.QThread.currentThread()), a(*r)))
        client.set(":CH1:COUPling", "AC", b)
        ah.pump(lambda: a.done and b.done)
        self.assertEqual((a.value, a.error), ("1e+00", None))
        self.assertEqual((b.value, b.error), ("AC", None))                 # the read-back
        self.assertIs(threads[0], QtCore.QCoreApplication.instance().thread())
        self.assertEqual(client.sets, [(":CH1:COUPling", "AC")])
        self.assertEqual(sets(sim), [":CH1:COUPling AC"])
        self.assertEqual(client.outstanding, 0)

    def test_requests_that_can_never_be_sent_raise_at_the_call(self):
        client, sim = self.make_client()
        before = len(sim.received)
        with self.assertRaises(UnknownCommand):
            client.query(":SECurity")
        with self.assertRaises(BadArgument):
            client.set(":CH1:COUPling", "sideways")
        with self.assertRaises(ConfirmationRequired):
            client.set(":AUToseton")
        ah.pump_for(0.05)
        self.assertEqual((len(sim.received), client.sets, client.outstanding), (before, [], 0))

    def test_what_the_scope_refuses_arrives_as_an_error(self):
        client, sim = self.make_client()
        sim.s["ch"][1]["display"] = "OFF"
        a = Answers()
        client.set(":CH2:SCALe", 2.0, a)
        ah.pump(lambda: a.done)
        self.assertIsInstance(a.error, PreconditionFailed)
        self.assertNotIn(":CH2:SCALe 2V", sent(sim))

    def test_the_call_returns_before_the_scope_answers(self):
        sim = simbench.BenchSim(realistic=True)                # 26 ms per reply, as measured on the scope
        client, sim = self.make_client(sim, time_scale=1.0, min_gap=0.010, set_settle=0.05)
        a = Answers()
        t0 = time.perf_counter()
        client.query(HEAD, a)
        took = time.perf_counter() - t0
        self.assertFalse(a.done)
        self.assertLess(took, 0.015)
        ah.pump(lambda: a.done)
        self.assertGreater(a.got[0][2], 0.02)
        self.assertEqual(parsers.parse_head(a.value).timebase, 5e-4)

    def test_every_command_and_reply_is_in_the_log_model(self):
        client, sim = self.make_client()
        a = Answers()
        client.set(":TRIGger:EDGe", "RISe", a)
        ah.pump(lambda: a.done)
        ah.pump(lambda: client.log.rowCount() >= 10)
        self.assertEqual(client.log.commands(), ["*IDN?", ":MODel?", ":DECode?", ":TRIGger:EDGe RISe", ":TRIGger:EDGe?"])
        marks = [mark for _, mark, _ in client.log.lines()]
        self.assertEqual(marks.count(">"), 5)
        self.assertEqual(marks.count("<"), 4)                  # a set has no reply of its own; its read-back has
        self.assertEqual(client.log.lines()[-1][1:], ("<", "RISe"))
        self.assertEqual(client.log.last_exchange()[0], ":TRIGger:EDGe?")
        model = client.log
        self.assertEqual(model.columnCount(), 3)
        last = model.rowCount() - 1
        self.assertEqual((model.data(model.index(last, 1)), model.data(model.index(last, 2))), ("reply", "RISe"))

    def test_the_log_model_keeps_the_newest_lines(self):
        from scopeapp.commandlog import CommandLog
        ah.qapp()
        log = CommandLog(limit=50)
        for k in range(120):
            log.append(1000.0 + k, ">", f"cmd {k}")
        self.assertLessEqual(log.rowCount(), 50)
        self.assertEqual(log.commands()[-1], "cmd 119")
        self.assertEqual(log.sent, 120)

    def test_no_scope(self):
        sim = simbench.BenchSim(realistic=False)
        sim.disappear()
        client, sim = self.make_client(sim, connect=False)
        client.open()
        ah.pump(lambda: client.state == "lost")
        self.assertIn("left the bus", client.reason)
        a = Answers()
        client.query(HEAD, a)
        ah.pump(lambda: a.done)
        self.assertIsNotNone(a.error)
        sim._gone = False                                      # the scope is plugged in again
        client.open()
        ah.pump(lambda: client.state in ("connected", "lost"))
        self.assertEqual(client.state, "connected")

    def test_close_releases_the_scope(self):
        client, sim = self.make_client()
        client.close()
        self.assertEqual(client.state, "closed")
        a = Answers()
        client.query(HEAD, a)
        ah.pump(lambda: a.done)
        self.assertIsInstance(a.error, LinkClosed)

    def test_connecting_and_watching_sets_nothing(self):
        """The app never changes a setting on its own: connect, read the state, poll the live view."""
        client, sim = self.make_client()
        state = ScopeState(client)
        live = LivePoller(client)
        live.frame.connect(lambda f: state.update_head(f.head))
        frames = []
        live.frame.connect(frames.append)
        live.start()
        ah.pump(lambda: len(frames) >= 5)
        live.stop()
        ah.pump(lambda: client.outstanding == 0)
        self.assertEqual(client.sets, [])
        self.assertEqual(state.requests, [])
        self.assertEqual(sets(sim), [])
        self.assertTrue(all(c.endswith("?") for c in sent(sim)))
        self.assertEqual(sim.crashes, [])


class Settings(ah.AppCase):
    def ready(self, sim=None):
        client, sim = self.make_client(sim)
        state = ScopeState(client)
        a = Answers()
        client.query(HEAD, a)
        ah.pump(lambda: a.done)
        state.update_head(parsers.parse_head(a.value))
        return client, sim, state

    def test_the_header_fills_every_setting(self):
        client, sim, state = self.ready()
        self.assertEqual(state.value(":CH1:SCALe"), 1.0)
        self.assertEqual(state.value(":CH2:OFFSet"), simbench.B_ZERO / 25)
        self.assertEqual((state.text(":CH1:SCALe"), state.text(":HORizontal:SCALe"), state.text(":ACQuire:DEPMem"),
                          state.text(":TRIGger:EDGe"), state.text(":TRIGger:SWEep"), state.text(":TRIGger:EDGe:LEVel"),
                          state.text(":CH1:OFFSet")),
                         ("1.00 V", "500 µs", "8 k", "Falling", "Auto", "800 mV", "+0.88 div"))
        self.assertTrue(state.running)
        self.assertEqual(state.run_status, "TRIG")

    def test_a_set_is_pending_until_the_read_back_and_the_read_back_wins(self):
        client, sim, state = self.ready()
        changes = []
        state.settingChanged.connect(changes.append)
        self.assertTrue(state.request(":CH1:SCALe", 3.0))              # the scope has no 3 V step: it takes 5 V
        self.assertEqual(state.shown(":CH1:SCALe"), ("3.00 V", True))  # the control shows what is on its way
        self.assertEqual(state.text(":CH1:SCALe"), "1.00 V")           # every other place still shows the scope's value
        ah.pump(lambda: not state.is_pending(":CH1:SCALe"))
        self.assertEqual(state.shown(":CH1:SCALe"), ("5.00 V", False))
        self.assertEqual(state.value(":CH1:SCALe"), 5.0)
        note = state.notes[":CH1:SCALe"]
        self.assertTrue(note.ok)
        self.assertRegex(note.text, r"^read back 5\.00 V in \d+ ms \(asked for 3\.00 V\)$")
        self.assertIn(":CH1:SCALe", changes)
        self.assertEqual(sets(sim), [":CH1:SCALe 3V"])                 # sent once, as asked
        self.assertEqual(state.requests, [(":CH1:SCALe", 3.0)])

    def test_a_refused_set_keeps_the_old_value_and_says_why(self):
        client, sim, state = self.ready()
        sim.s["ch"][1]["display"] = "OFF"                               # switched off on the scope itself ...
        a = Answers()
        client.query(HEAD, a)
        ah.pump(lambda: a.done)
        state.update_head(parsers.parse_head(a.value))                  # ... and the next header says so
        state.request(":CH2:SCALe", 2.0)
        ah.pump(lambda: not state.is_pending(":CH2:SCALe"))
        self.assertEqual(state.value(":CH2:SCALe"), 1.0)
        note = state.notes[":CH2:SCALe"]
        self.assertFalse(note.ok)
        self.assertIn("V/div can only be set on a channel that is on", note.text)
        self.assertFalse(state.request(":CH1:COUPling", "sideways"))    # cannot even be queued
        self.assertIn("not sent", state.notes[":CH1:COUPling"].text)
        self.assertFalse(state.is_pending(":CH1:COUPling"))

    def test_steps_work_out_the_next_value(self):
        client, sim, state = self.ready()
        self.assertEqual(step_scale(1.0, "10X", +1), 2.0)
        self.assertEqual(step_scale(1.0, "10X", -1), 0.5)
        self.assertIsNone(step_scale(100.0, "10X", +1))
        self.assertEqual(step_timebase(5e-4, +1), "1.0ms")
        self.assertEqual(step_timebase(5e-4, -1), "200us")
        self.assertIsNone(step_timebase(1e-9, -1))
        self.assertEqual(show(":HORizontal:SCALe", 5e-4), "500 µs")
        for path, direction, expected in ((":CH1:SCALe", +1, 2.0), (":HORizontal:SCALe", -1, 2e-4),
                                          (":TRIGger:EDGe:LEVel", +1, 1.2), (":CH2:OFFSet", -1, -2.52)):
            self.assertTrue(state.step(path, direction), path)
            ah.pump(lambda: not state.is_pending(path))
            self.assertAlmostEqual(state.value(path), expected, places=6, msg=path)
        self.assertEqual(sets(sim), [":CH1:SCALe 2V", ":HORizontal:SCALe 200us", ":TRIGger:EDGe:LEVel 1.2V",
                                     ":CH2:OFFSet -2.52"])

    def test_steps_stop_at_the_fastest_timebase_of_the_model(self):
        for model in ("HDS2102S_LS", "HDS272_1"):
            spec = models.MODELS[model]
            sim = simbench.BenchSim(realistic=False, model=model)
            sim.s["tb"] = TIMEBASES.index(spec.timebases[0])           # the scope is at its fastest
            client, sim, state = self.ready(sim)
            self.assertFalse(state.step(":HORizontal:SCALe", -1), model)  # nothing faster on this model: nothing sent
            self.assertTrue(state.step(":HORizontal:SCALe", +1))
            ah.pump(lambda: not state.is_pending(":HORizontal:SCALe"))
            self.assertEqual(sets(sim), [f":HORizontal:SCALe {spec.timebases[1]}"], model)
        self.assertIsNone(step_timebase(2e-9, -1, models.MODELS["HDS2102S_LS"].timebases))
        self.assertEqual(step_timebase(2e-9, -1), "1.0ns")
        self.assertEqual(step_timebase(5e-9, +1, models.MODELS["HDS242_1"].timebases), "10ns")

    def test_quick_steps_add_up(self):
        """Two clicks before the first read-back: the second step starts from the value on its way."""
        client, sim, state = self.ready()
        state.step(":HORizontal:SCALe", +1)
        state.step(":HORizontal:SCALe", +1)
        ah.pump(lambda: not state.is_pending(":HORizontal:SCALe") and client.outstanding == 0)
        self.assertEqual(state.value(":HORizontal:SCALe"), 2e-3)

    def test_a_key_pressed_on_the_scope_shows_up(self):
        client, sim, state = self.ready()
        sim.s["ch"][0]["coupling"] = "AC"                               # somebody used the scope's own keys
        a = Answers()
        client.query(HEAD, a)
        ah.pump(lambda: a.done)
        state.update_head(parsers.parse_head(a.value))
        self.assertEqual(state.value(":CH1:COUPling"), "AC")
        self.assertEqual(client.sets, [])


class Live(ah.AppCase):
    def test_frames_carry_header_and_both_traces(self):
        client, sim = self.make_client()
        live = LivePoller(client)
        frames, rates = [], []
        live.frame.connect(frames.append)
        live.rateChanged.connect(rates.append)
        live.start()
        ah.pump(lambda: len(frames) >= 4)
        frame = frames[-1]
        self.assertEqual((frame.head.timebase, frame.head.sample_rate, frame.head.depth), (5e-4, 1e6, 8000))
        self.assertEqual((len(frame.ch1.t), len(frame.ch2.t)), (300, 300))
        self.assertAlmostEqual(frame.ch1.t[-1] - frame.ch1.t[0], 12 * 5e-4, delta=5e-5)      # 12 divisions
        self.assertGreater(float(frame.ch1.v_max.max()), 2.5)                                  # volts at the tip
        self.assertGreater(live.rate, 0)
        live.stop()
        n = len(frames)
        ah.pump_for(0.1)
        self.assertEqual(len(frames), n)

    def test_a_channel_that_is_off_is_not_asked(self):
        client, sim = self.make_client()
        sim.s["ch"][1]["display"] = "OFF"
        live = LivePoller(client)
        frames = []
        live.frame.connect(frames.append)
        live.start()
        ah.pump(lambda: len(frames) >= 3)
        live.stop()
        ah.pump(lambda: client.outstanding == 0)
        self.assertIsNone(frames[-1].ch2)
        self.assertLessEqual(sent(sim).count(":DATa:WAVe:SCReen:CH2?"), 1)       # only before the first header

    def test_no_trace_is_asked_while_the_scope_is_a_multimeter(self):
        """The real scope leaves a trace query unanswered in multimeter mode (a time-out every 2.5 s, and the user's
        garbled pictures after them, 2026-12-06): the poller asks the mode first and asks it again until it is the
        oscilloscope."""
        client, sim = self.make_client()
        sim.s["mode"] = "DMM"
        live = LivePoller(client)
        frames, problems = [], []
        live.frame.connect(frames.append)
        live.problem.connect(problems.append)
        live.start()
        ah.pump_for(1.0)
        self.assertEqual([c for c in sent(sim) if "SCReen" in c], [])
        self.assertEqual((frames, problems), ([], []))           # (the Bench's hint says why: the mode watch's)
        self.assertIn(":MODe?", sent(sim))
        sim.s["mode"] = "OSC"
        ah.pump(lambda: len(frames) >= 1, "a frame back in oscilloscope mode", seconds=5)
        live.stop()

    def test_the_mode_is_asked_again_now_and_then(self):
        client, sim = self.make_client()
        live = LivePoller(client)
        frames = []
        live.frame.connect(frames.append)
        live.start()
        ah.pump_for(3.6)
        live.stop()
        self.assertGreaterEqual(sent(sim).count(":MODe?"), 2)
        self.assertGreater(len(frames), 5)

    def test_it_slows_down_while_the_scope_is_stopped(self):
        client, sim = self.make_client()
        sim.s["stopped"] = True
        live = LivePoller(client, stopped_period=0.2)
        frames = []
        live.frame.connect(frames.append)
        live.start()
        ah.pump_for(0.5)
        live.stop()
        self.assertLessEqual(len(frames), 4)
        self.assertGreaterEqual(len(frames), 2)


class Loop(ah.AppCase):
    def running(self, sim=None, **kw):
        client, sim = self.make_client(sim)
        state = ScopeState(client)
        loop = CaptureLoop(client, state, **kw)
        loop.headRead.connect(state.update_head)
        self.captures, self.ended, self.problems = [], [], []
        loop.captured.connect(self.captures.append)
        loop.finished.connect(self.ended.append)
        loop.problem.connect(self.problems.append)
        return client, sim, state, loop

    def test_captures_both_channels_and_puts_everything_back(self):
        client, sim, state, loop = self.running()
        self.assertEqual((sim.s["sweep"], sim.s["stopped"], sim.dec["src"], sim.dec["mem_both"]), ("AUTo", False, 0, False))
        held = []
        loop.changesChanged.connect(lambda: held.append(list(loop.changes)))
        self.assertTrue(loop.start())
        ah.pump(lambda: len(self.captures) >= 3)
        self.assertEqual(loop.changes, ["sweep Single (was Auto)", "memory read both channels (was CH1)",
                                        "single shots (was running)"])
        self.assertEqual(state.value(":TRIGger:SWEep"), "SINGle")       # the UI shows what the scope says meanwhile
        loop.stop()
        ah.pump(lambda: self.ended)
        self.assertEqual(self.ended, [""])
        self.assertEqual(self.problems, [])
        # the scope is as it was
        self.assertEqual((sim.s["sweep"], sim.s["stopped"], sim.dec["src"], sim.dec["mem_both"]), ("AUTo", False, 0, False))
        self.assertEqual(state.value(":TRIGger:SWEep"), "AUTo")
        self.assertEqual(loop.changes, [])
        self.assertIn("memory read both channels (was CH1)", held[0])
        self.assertEqual(held[-1], [])
        # the captures
        first = self.captures[0]
        name, a, b = sim.records[sim.plan(1)]
        self.assertEqual((first.number, first.read, first.depth, first.sample_rate, first.timebase),
                         (1, "pair", 8000, 1e6, 5e-4))
        self.assertTrue(np.array_equal(first.ch1, a) and np.array_equal(first.ch2, b))
        self.assertEqual((first.channels[0].scale, first.channels[0].offset, first.channels[1].offset),
                         (1.0, simbench.A_ZERO, simbench.B_ZERO))
        self.assertEqual((first.trigger_channel, first.trigger_edge, first.trigger_level), ("CH1", "FALL", 0.8))
        self.assertEqual([c.number for c in self.captures], list(range(1, len(self.captures) + 1)))
        self.assertTrue(all(c2.time >= c1.time for c1, c2 in zip(self.captures, self.captures[1:])))
        self.assertGreater(first.extra["cycle"], 0)
        # what was written, in order: nothing but the documented steps
        n = len(self.captures)
        self.assertEqual(sets(sim), [":MEMory BOTH"] + [":TRIGger:SWEep SINGle"] * loop_arms(sim) +
                         [":MEMory CH1", ":TRIGger:SWEep AUTo"])
        self.assertGreaterEqual(loop_arms(sim), n)
        self.assertEqual(sim.crashes, [])
        self.assertEqual(loop.last_read[0], 8000)

    def test_a_scope_that_was_stopped_is_stopped_again(self):
        client, sim, state, loop = self.running()
        sim._stop()
        loop.start()
        ah.pump(lambda: len(self.captures) >= 2)
        self.assertNotIn("single shots (was running)", loop.changes)
        loop.stop()
        ah.pump(lambda: self.ended)
        self.assertEqual((sim.s["sweep"], sim.s["stopped"], sim.dec["mem_both"]), ("AUTo", True, False))
        self.assertEqual(sets(sim)[-3:], [":MEMory CH1", ":TRIGger:SWEep AUTo", ":RUNNing STOP"])

    def test_the_decoder_source_is_put_back_as_it_was(self):
        for src, word in ((1, "CH2"), (2, "DIFF")):
            client, sim, state, loop = self.running()
            sim.dec["src"] = src
            loop.start()
            ah.pump(lambda: len(self.captures) >= 1)
            self.assertIn(f"memory read both channels (was {'CH2' if src == 1 else 'CH1 − CH2'})", loop.changes)
            loop.stop()
            ah.pump(lambda: self.ended)
            self.assertEqual((sim.dec["src"], sim.dec["mem_both"]), (src, False))
            self.assertIn(f":MEMory {word}", sets(sim))

    def test_single_takes_one_shot_and_leaves_the_scope_stopped(self):
        client, sim, state, loop = self.running()
        loop.start(single=True)
        ah.pump(lambda: self.ended)
        self.assertEqual((len(self.captures), self.ended), (1, [""]))
        self.assertEqual((sim.s["sweep"], sim.s["stopped"], sim.dec["mem_both"], sim.dec["src"]), ("SINGle", True, False, 0))
        self.assertEqual(sets(sim), [":MEMory BOTH", ":TRIGger:SWEep SINGle", ":MEMory CH1"])
        self.assertEqual(loop.changes, [])
        self.assertEqual(state.value(":TRIGger:SWEep"), "SINGle")

    def test_numbering_goes_on_across_runs(self):
        client, sim, state, loop = self.running()
        loop.start(single=True)
        ah.pump(lambda: self.ended)
        loop.start(single=True)
        ah.pump(lambda: len(self.ended) == 2)
        self.assertEqual([c.number for c in self.captures], [1, 2])

    def test_no_trigger_waits_and_stop_still_restores(self):
        client, sim, state, loop = self.running()
        sim.triggers = False
        phases = []
        loop.phaseChanged.connect(phases.append)
        loop.start()
        ah.pump(lambda: loop.phase == "waiting")
        ah.pump_for(0.15)
        self.assertEqual((self.captures, loop.phase), ([], "waiting"))
        self.assertEqual(state.run_status, "READy")
        loop.stop()
        ah.pump(lambda: self.ended)
        self.assertEqual((sim.s["sweep"], sim.s["stopped"], sim.dec["mem_both"]), ("AUTo", False, False))
        self.assertEqual(phases[:3], ["preparing", "arming", "waiting"])
        self.assertEqual(phases[-2:], ["restoring", "idle"])

    def test_firmware_without_memory_both_reads_each_channel(self):
        class OldBuild(simbench.BenchSim):
            def _memory_set(self, arg):
                if arg[:1].lower() != "b":                    # a build from before :MEMory BOTH ignores the word
                    return super()._memory_set(arg)
                return 0
        client, sim, state, loop = self.running(OldBuild(realistic=False))
        sim.dec["src"] = 1
        loop.start()
        ah.pump(lambda: len(self.captures) >= 2)
        loop.stop()
        ah.pump(lambda: self.ended)
        first = self.captures[0]
        name, a, b = sim.records[sim.plan(1)]
        self.assertEqual((first.read, first.valid), ("single", 8000 - 312))
        self.assertTrue(np.array_equal(first.ch1, a) and np.array_equal(first.ch2, b))
        self.assertEqual(sim.dec["src"], 1)                    # CH2, as before
        self.assertEqual(sets(sim)[-2:], [":MEMory CH2", ":TRIGger:SWEep AUTo"])
        self.assertEqual(self.problems, [])

    def test_stock_firmware_cannot_capture_and_nothing_is_sent(self):
        client, sim, state, loop = self.running(simbench.BenchSim(realistic=False, firmware="stock"))
        before = len(sim.received)
        self.assertFalse(loop.start())
        self.assertIn("patched firmware", self.ended[0])
        ah.pump_for(0.05)
        self.assertEqual(len(sim.received), before)

    def test_a_lost_link_ends_the_loop_and_nothing_is_retried(self):
        client, sim, state, loop = self.running()
        loop.start()
        ah.pump(lambda: len(self.captures) >= 1)
        sim.disappear()
        ah.pump(lambda: self.ended)
        self.assertIn("the link was lost", self.ended[0])
        self.assertIn("sweep Single (was Auto)", loop.left_changed)
        self.assertEqual(loop.phase, "idle")
        count = len(sim.received)
        ah.pump_for(0.1)
        self.assertEqual(len(sim.received), count)             # no retry, no restore on its own
        self.assertEqual(client.state, "lost")

    def test_stopping_from_inside_a_capture_handler(self):
        """The hunt's stop action calls stop() while the capture is being delivered."""
        client, sim, state, loop = self.running()
        loop.captured.connect(lambda c: loop.stop())
        loop.start()
        ah.pump(lambda: self.ended)
        self.assertEqual(len(self.captures), 1)
        self.assertEqual((sim.s["sweep"], sim.dec["mem_both"]), ("AUTo", False))

    def test_the_plan_brings_fault_records_round(self):
        sim = simbench.BenchSim(realistic=False, fault_every=3)
        client, sim, state, loop = self.running(sim)
        loop.start()
        ah.pump(lambda: len(self.captures) >= 6)
        loop.stop()
        ah.pump(lambda: self.ended)
        names = [sim.records[sim.plan(k)][0] for k in range(1, 7)]
        self.assertEqual([n.startswith("sim ") and n != "sim ok transaction" for n in names],
                         [False, False, True, False, False, True])


def loop_arms(sim):
    return sets(sim).count(":TRIGger:SWEep SINGle")


if __name__ == "__main__":
    unittest.main()
