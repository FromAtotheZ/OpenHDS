#!/usr/bin/env python3
"""Screenshots of the app in the states of the mockups, for review against analysis/mockups/app.

    desktop\\.venv\\Scripts\\python desktop\\tools\\shoot.py [--out DIR] [--seconds N]

It starts the app on the simulated scope (never the real one: SCOPEAPP_FORBID_REAL is set before
anything else, and Qt runs without a screen), drives it through its own buttons into each state
and saves one PNG per mockup board into desktop/shots/:

    Bench-Live.png      live view, readings, a setting waiting for its read-back
    Main.png            capture loop, hunt and log running, packets
    Compact.png         the same window with the panels hidden
    Bench-Log.png       session log, errors only, one error opened
    Bench-Stats.png     statistics against the limits, the latest reply opened
    Bench-Offline.png   no scope connected, saved sessions
    Remote.png          the scope's own screen and keys, a new picture on its way
    Device.png          dialog: device and link, command log, a typed command that was refused
    Update.png          dialog: firmware update, before installing
    Update-Running.png  ... installing (the copy step)
    Update-Done.png     ... installed, the new build confirmed
    Update-Failed.png   ... not confirmed: the scope has not come back

--only first | second takes one half of the boards (the second half is Remote, Device and Update).
--only new takes the pictures of what came after the mockups, and leaves the twelve above alone:

    New-Window-Waiting.png   live view, the 16 ms window asked for and not yet read back
    New-Window-16ms.png      capture loop at 16 ms: a real bus capture at 2 samples per bit, its
                             flagged bytes on the waveform and in the packet table
    New-DMX-Frame.png        capture loop at 32 ms: the slot table of a whole 512-slot frame
    New-RDM-Transactions.png the RDM tab: request and reply paired over a session, a late reply opened
    New-RDM-Devices.png      ... its device list: delay per responder, good and bad replies, levels
    New-Recorder.png         the long-run recorder, a little over a minute into a recording (an
                             ordinary capture every 10 s, the file written every 20 s)
    New-Report.png           the session report (HTML) of that session as a browser shows it. This
                             one needs Edge or Chrome on the PC: the file is opened by it without a
                             window, offline, and photographed; with neither installed it is left out

--only panels takes the pictures of the scope's two other instruments, on a simulated scope with the
patch build of now (simbench.CURRENT_BUILD), whose multimeter answers in one line (`:DECode? M`):

    Meter-OtherMode.png      the Multimeter page while the scope is an oscilloscope: nothing is read, the
                             switch is offered
    Meter-Live.png           multimeter mode, DC volts: the reading, MIN / AVG / MAX with the scope's own
                             numbers under them, AUTO as the scope reports it, the trend with the cursor
                             read-out, the next range asked for and not yet read back
    Meter-Log.png            DC current with the log running: rows per second, the charge counter, and a
                             stretch over 11 A, which is `OL` and left out of the numbers
    Meter-OpenedLog.png      that log file opened again after it was stopped
    Gen-Sine.png             the Generator page in another mode: a sine, a frequency just read back
    Gen-Square.png           generator mode, a square with the output on, an amplitude on its way
    Gen-BusSignals.png       a pulse with its own parameters, and the DMX test frame asked for

The simulator answers at the pace measured on the real scope and plays its demo set: the eight real
RDM captures (A wire real, B wire made up as its mirror) and made-up records with one fault each,
here one fault in every eight captures so that the log and the statistics have something to show.
The scope's own screen in Remote.png is the simulator's drawing, not the real scope's menus. The
firmware update runs against the simulated scope and a temp folder as its drive, five times
faster than the real thing (the times on show are scaled back).
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time

os.environ["SCOPEAPP_FORBID_REAL"] = "1"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.abspath(__file__))
DESKTOP = os.path.dirname(HERE)
sys.path.insert(0, DESKTOP)

from scopeapp import app as appmod, package, simbench  # noqa: E402
from scopeapp.bench import Bench  # noqa: E402
from scopeapp.simdrive import SimDrives  # noqa: E402
from scopeapp.updater import Timing  # noqa: E402

OLD_BUILD, NEW_BUILD = 28853997, 28861502                  # the builds of the mockups
UPDATE_SPEED = 5.0
BROWSERS = (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe")


class Shooter:
    def __init__(self, out, seconds):
        self.out, self.seconds = out, seconds
        os.makedirs(out, exist_ok=True)
        self.app = appmod.make_app()
        self.record_seconds = 68.0                             # how long the recording of New-Recorder.png runs
        self.work = tempfile.mkdtemp(prefix="scopeapp_shoot_")
        self.sessions = os.path.join(self.work, "sessions")
        self.saved = []

    def pump(self, seconds=0.0, until=None, limit=60.0):
        end = time.perf_counter() + (limit if until else seconds)
        while time.perf_counter() < end:
            self.app.processEvents()
            if until and until():
                return True
            time.sleep(0.003)
        return until is None

    @staticmethod
    def latest_two(bench, word, packets):
        """Do the two newest captures both show this (the simulator has settled on the record asked for)?"""
        newest = bench.history.captures[-2:]
        return len(newest) == 2 and all(len(bench.analysis(c).rows) == packets and word in bench.analysis(c).rows[0].text
                                        for c in newest)

    def save(self, widget, name):
        self.pump(0.05)
        path = os.path.join(self.out, name + ".png")
        widget.grab().save(path)
        self.saved.append(path)
        print(f"  {name}.png  {widget.width()} x {widget.height()}")

    def bench_on(self, sim, log="link.log"):
        client = appmod.make_client(sim, log_path=os.path.join(self.work, log))
        bench = Bench(client, sessions_dir=self.sessions)
        bench.update_log_dir = os.path.join(self.work, "logs")
        bench.beep = lambda: None                              # no sound from a screenshot run
        bench.confirm = lambda *a: False
        bench.window.show()
        client.open()
        return bench

    def run(self):
        sim = simbench.BenchSim(realistic=True, fault_every=8)
        bench = self.bench_on(sim)
        w, v = bench.window, bench.view
        self.pump(until=lambda: bench.online and bench._frame is not None)
        self.pump(2.5)                                         # some frames for the averaged readings

        # --- live: one setting just read back, one still on its way ---
        v.settings.steppers[":TRIGger:EDGe:LEVel"].up.click()
        self.pump(until=lambda: not bench.state.pending)
        self.pump(0.4)
        v.settings.steppers[":CH2:SCALe"].up.click()           # 1 V -> 2 V: grabbed before the read-back is in
        self.pump(0.03)
        assert bench.state.is_pending(":CH2:SCALe"), "the read-back came too soon to show the waiting state"
        self.save(w, "Bench-Live")
        self.pump(until=lambda: not bench.state.pending)
        v.settings.steppers[":CH2:SCALe"].down.click()         # and back, as a user would
        v.settings.steppers[":TRIGger:EDGe:LEVel"].down.click()
        self.pump(until=lambda: not bench.state.pending and bench.client.outstanding == 0)
        self.pump(0.5)

        # --- capture loop with hunt and log ---
        v.toolbar.hunt.button.click()
        v.toolbar.log.button.click()
        v.toolbar.mode.button("loop").click()                  # the scope is running: the loop starts
        self.pump(until=lambda: bench.history.kept >= 26)
        sim.fixed_record = 0                                   # the healthy made-up transaction, as in the mockup
        self.pump(until=lambda: self.latest_two(bench, "DEVICE_INFO", 3))
        self.pump(0.6)
        bench.packet_chosen(1, zoom=False)
        v.plot.set_view(0.37e-3, 0.97e-3)
        self.pump(0.3)
        self.save(w, "Main")

        # --- compact: the same state, panels hidden; here with a real capture on show ---
        v.plot.plot.show_all()
        sim.fixed_record = 1                                   # bus_rdm_1M_1: a real request and its reply
        self.pump(until=lambda: self.latest_two(bench, "manufacturer AFFF", 2))
        self.pump(0.5)
        w.nav.compact.click()
        self.pump(0.5)
        self.save(w, "Compact")
        w.compact.back.click()
        self.pump(0.2)
        sim.fixed_record = None

        # --- let the session grow, then stop ---
        target = bench.history.taken + int(self.seconds * 3.5)
        seen = lambda check: any(e.check == check for e in bench.log.entries)          # noqa: E731
        self.pump(until=lambda: bench.history.taken >= target and seen("checksum bad") and seen("reply late"),
                  limit=self.seconds * 3 + 90)
        v.toolbar.run.click()                                  # Stop: the loop puts the scope back
        self.pump(until=lambda: not bench.loop.running)
        v.toolbar.hunt.button.click()
        v.toolbar.log.button.click()
        v.toolbar.mode.button("live").click()
        self.pump(1.0)
        v.toolbar.run.click()                                  # Stop in the live view: the scope itself stops
        self.pump(until=lambda: bench.state.run_status == "STOP")
        v.toolbar.mode.button("loop").click()                  # back to the captures; nothing starts on a stopped scope
        self.pump(0.5)

        # --- session log: errors only, one error opened ---
        v.results.tabs["log"].click()
        v.results.log.chips["errors"].click()
        v.results.log.chips["events"].click()
        self.pump(0.5)
        entries = v.results.log.entries()
        pick = next((e for e in entries if e.check == "checksum bad"), entries[0] if entries else None)
        if pick is not None:
            bench.log_entry_chosen(pick)
            result = bench.analysis(bench.history.current)
            if pick.packet and pick.check == "checksum bad":
                start = result.decoded.packets[pick.packet - 1].start / 1e6
                v.plot.set_view(start - 0.55e-3, start + 0.65e-3)
            bench.refresh_log()
        self.pump(0.4)
        self.save(w, "Bench-Log")

        # --- statistics: the latest reply opened ---
        v.results.tabs["stats"].click()
        self.pump(0.4)
        late = next((r for key in bench.stats.senders for r in bench.stats.timing_rows(key)
                     if r.key == "delay" and r.max_bad), None)
        if late is not None:
            bench.stat_chosen(late.max_capture, "delay")
            result = bench.analysis(bench.history.current)
            reply = next(m for m in result.measured.packets if m.response_delay_us)
            start = result.decoded.packets[reply.index - 1].start / 1e6
            v.plot.set_view(start - 2.75e-3, start + 0.25e-3)
        self.pump(0.4)
        self.save(w, "Bench-Stats")

        # --- save the session (twice, so the list has more than one line), then: no scope ---
        bench.save_session()
        first = bench.session_name
        bench.session_name = "bench, first captures"
        bench.session_path = ""
        bench.save_session()
        bench.session_name = first
        self.pump(0.2)
        bench.shutdown()
        w.close()

        gone = simbench.BenchSim(realistic=True)                # a scope that is there, read once, then unplugged
        offline = self.bench_on(gone)
        self.pump(until=lambda: offline.online and offline._frame is not None)
        self.pump(0.5)
        gone.disappear()
        self.pump(until=lambda: offline.client.state == "lost")
        self.pump(0.6)
        self.save(offline.window, "Bench-Offline")
        offline.shutdown()
        offline.window.close()
        assert sim.crashes == [] and gone.crashes == [], "the simulator saw a command the real scope would not survive"

    # ---- the second half: Remote, Device, the firmware update ----

    def remote_and_device(self):
        sim = simbench.BenchSim(realistic=True, build=OLD_BUILD)
        bench = self.bench_on(sim, "link2.log")
        w, v = bench.window, bench.view
        remote, rv = bench.remote, w.remote
        self.pump(until=lambda: bench.online and bench._frame is not None)
        self.pump(1.0)
        # some traffic for the command log: two captures, a setting and back
        v.toolbar.mode.button("loop").click()
        self.pump(until=lambda: bench.history.taken >= 2)
        v.toolbar.run.click()
        self.pump(until=lambda: not bench.loop.running and bench.client.outstanding == 0)
        v.toolbar.mode.button("live").click()
        v.settings.steppers[":CH2:SCALe"].up.click()
        self.pump(until=lambda: not bench.state.pending)
        v.settings.steppers[":CH2:SCALe"].down.click()
        self.pump(until=lambda: not bench.state.pending and bench.client.outstanding == 0)

        # --- Remote: the first picture, a key that asks (declined), a key shown, two keys not shown yet ---
        w.nav.buttons["remote"].click()
        self.pump(until=lambda: remote.picture is not None and not remote.reading, limit=30)
        rv.key_buttons[5].click()                              # Mode asks first; the answer here is Cancel
        rv.key_buttons[4].click()                              # F4: sent, and the picture follows
        self.pump(until=lambda: remote.keys_since_picture == 0 and not remote.reading and len(remote.sent) == 2, limit=30)
        self.pump(1.0)
        rv.key_buttons[2].click()                              # F2 twice ...
        self.pump(0.25)
        rv.key_buttons[2].click()
        self.pump(until=lambda: remote.reading and remote.keys_since_picture == 2, limit=10)
        self.pump(3.4)                                         # ... and the new picture is 62 % in
        assert remote.reading, "the picture arrived before the screenshot"
        self.save(w, "Remote")
        self.pump(until=lambda: not remote.reading and remote.keys_since_picture == 0, limit=30)

        # --- Device: the facts, the log, a typed command that is refused, the link speed ---
        w.nav.buttons["bench"].click()
        self.pump(until=lambda: bench.live.running)
        w.nav.buttons["device"].click()
        dialog = bench.device.dialog
        dialog.speed.click()
        self.pump(until=lambda: bench.device.speed.result is not None, limit=30)
        dialog.command.setText(":CH1:SCALe??")
        dialog.send.click()
        self.pump(0.4)
        dialog.command.setText(":CH1:SCALe?")
        dialog.table.scrollToBottom()
        self.pump(0.3)
        self.save(dialog, "Device")
        dialog.close()
        bench.shutdown()
        w.close()
        assert sim.crashes == [], "the simulator saw a command the real scope would not survive"

    def update(self, name_running, name_end, comes_back):
        """One run of the firmware update on a simulated scope and a folder for a drive."""
        sim = simbench.BenchSim(realistic=True, speed=UPDATE_SPEED, build=OLD_BUILD)
        bench = self.bench_on(sim, f"link-{name_end}.log")
        bench.update_timing = Timing(speed=UPDATE_SPEED)
        bench._drives = SimDrives(sim, folder=os.path.join(self.work, f"drive-{name_end}"))
        bench._drives.slow = 1.3                               # the read-back takes a while, as on the real drive
        folder = os.path.join(self.work, name_end, "fw", "build", "usb")
        os.makedirs(folder, exist_ok=True)
        bench.default_package = os.path.join(folder, "Scope.upp")
        with open(bench.default_package, "wb") as f:
            f.write(package.pack(package.app_with_build(NEW_BUILD, size=458684)))
        if not comes_back:
            sim.update_seconds = 10 ** 7
        self.pump(until=lambda: bench.online and bench._frame is not None)
        bench.update_clicked()
        dialog, up = bench.update_dialog, bench.updater
        dialog.confirm.click()
        self.pump(0.3)
        if name_running:
            self.save(dialog, "Update")
        assert dialog.install.isEnabled(), up.why_not()
        dialog.install.click()
        self.pump(until=lambda: up._stage == "copying", limit=60)
        self.pump(0.9)
        if name_running:
            self.save(dialog, name_running)
        self.pump(until=lambda: up.outcome is not None, limit=240)
        self.pump(0.8)
        self.save(dialog, name_end)
        up.close()
        dialog.close()
        bench.shutdown()
        bench.window.close()
        assert sim.crashes == [], "the simulator saw a command the real scope would not survive"

    # ---- what came after the mockups ----

    def new_views(self):
        sim = simbench.BenchSim(realistic=True)
        bench = self.bench_on(sim, "link-new.log")
        w, v = bench.window, bench.view
        s = v.settings
        self.pump(until=lambda: bench.online and bench._frame is not None)
        self.pump(1.5)

        # --- the window length: asked for, the read-back still on its way ---
        s.sections["window"]._clicked()                        # the user opens the section in the live view
        self.pump(0.3)
        s.window_cards["16ms"].click()
        self.pump(0.03)
        assert bench.windows.asked == "16ms", "the read-back came too soon to show the waiting state"
        self.save(w, "New-Window-Waiting")
        self.pump(until=lambda: bench.windows.asked is None and not bench.state.pending)

        # --- 16 ms in the capture loop: a real bus capture, its flagged bytes ---
        sim.fixed_record = sim.index_of("bus_rdm_1M_5")
        v.toolbar.mode.button("loop").click()
        self.pump(until=lambda: bench.history.kept >= 4)
        v.toolbar.run.click()
        self.pump(until=lambda: not bench.loop.running and bench.client.outstanding == 0)
        result = bench.analysis(bench.history.current)
        doubt = next((b for b in result.lane.bytes if b.style == "doubt"), None)
        pick = next((r.n for r in result.rows if r.is_doubt and r.family == "rdm"), 1)
        bench.packet_chosen(pick, zoom=False)
        if doubt is not None:
            at = doubt.start / bench.history.current.sample_rate
            v.plot.set_view(at - 0.35e-3, at + 0.45e-3)
        self.pump(0.4)
        self.save(w, "New-Window-16ms")

        # --- 32 ms: a whole 512-slot frame and its slot table ---
        v.plot.plot.show_all()
        sim.fixed_record = sim.index_of("sim long 512 slots")
        s.window_cards["32ms"].click()
        self.pump(until=lambda: bench.windows.asked is None and not bench.state.pending)
        v.toolbar.run.click()                                  # the loop again, now at 32 ms
        self.pump(until=lambda: bench.history.latest.sample_rate == 250_000 and bench.history.kept >= 7)
        v.toolbar.run.click()
        self.pump(until=lambda: not bench.loop.running and bench.client.outstanding == 0)
        v.results.tabs["slots"].click()
        self.pump(0.3)
        v.results.slots.table.rowChosen.emit(300)
        v.plot.plot.show_all()
        self.pump(0.4)
        self.save(w, "New-DMX-Frame")
        bench.shutdown()
        w.close()
        assert sim.crashes == [], "the simulator saw a command the real scope would not survive"
        self.new_session_views()

    def new_session_views(self):
        """A session at 8 ms with a fault in every third capture: the RDM tab."""
        sim = simbench.BenchSim(realistic=True, fault_every=3)
        bench = self.bench_on(sim, "link-new2.log")
        w, v = bench.window, bench.view
        self.pump(until=lambda: bench.online and bench._frame is not None)
        v.toolbar.mode.button("loop").click()
        late = lambda: [t for t in bench.rdm.book.transactions if t.outcome == "late"]         # noqa: E731
        self.pump(until=lambda: bench.history.taken >= 40 and late(), limit=120)
        v.toolbar.run.click()
        self.pump(until=lambda: not bench.loop.running and bench.client.outstanding == 0)
        v.results.tabs["rdm"].click()
        self.pump(0.3)
        page = v.results.rdm
        page.table.rowChosen.emit(page.shown().index(late()[0]))
        self.pump(0.4)
        self.save(w, "New-RDM-Transactions")
        page.view.button("devices").click()
        self.pump(0.4)
        self.save(w, "New-RDM-Devices")

        # --- the long-run recorder: a new recording on top of that session ---
        recording = bench.recording
        v.results.tabs["recorder"].click()
        settings = recording.recorder.settings
        settings.every, settings.autosave = "10 s", "20 s"
        sim.fault_every = 12                                   # a quieter bus for the long run
        recording.page.switch.click()                          # Start recording: the loop starts with it
        self.pump(self.record_seconds)
        self.pump(until=lambda: recording.recorder.autosaves >= 1 and not recording.writing, limit=60)
        self.save(w, "New-Recorder")
        recording.page.switch.click()                          # Stop recording: the loop stops, the file is written
        self.pump(until=lambda: not bench.loop.running and not recording.recorder.running and not recording.writing)
        self.report_picture(bench)
        bench.shutdown()
        w.close()
        assert sim.crashes == [], "the simulator saw a command the real scope would not survive"

    def report_picture(self, bench):
        """The session report as a browser shows it: written by the app, opened by Edge or Chrome
        without a window and with its networking switched off, and photographed."""
        page = os.path.join(self.work, "report.html")
        bench.export_report(page)
        browser = next((path for path in BROWSERS if os.path.isfile(path)), None)
        if browser is None:
            print("  New-Report.png  left out: no Edge or Chrome on this PC to open the report with")
            return
        out = os.path.join(self.out, "New-Report.png")
        subprocess.run([browser, "--headless=new", "--disable-gpu", "--no-first-run", "--disable-extensions", "--disable-sync",
                        "--disable-background-networking", "--disable-component-update", "--no-pings",
                        f"--user-data-dir={os.path.join(self.work, 'browser')}", "--hide-scrollbars",
                        "--window-size=1040,1900", f"--screenshot={out}", "file:///" + page.replace(os.sep, "/")],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120, check=False)
        if os.path.isfile(out):
            self.saved.append(out)
            print("  New-Report.png  1040 x 1900")

    # ---- the scope's two other instruments ----

    def panels(self):
        sim = simbench.BenchSim(realistic=True, build=simbench.CURRENT_BUILD)
        bench = self.bench_on(sim, "link-panels.log")
        bench.confirm = lambda *a: True                        # here the user answers Yes to every question
        bench.meter.log_dir = os.path.join(self.work, "meterlogs")
        w, meter, gen = bench.window, bench.meter, bench.generator
        mv, gv = w.meter, w.generator
        self.pump(until=lambda: bench.online and bench._frame is not None)
        self.pump(1.0)

        # --- the Multimeter page while the scope is an oscilloscope ---
        w.nav.instruments["meter"].click()
        self.pump(until=lambda: bench.instrument.mode == "OSC")
        self.pump(0.6)
        self.save(w, "Meter-OtherMode")

        # --- multimeter mode, DC volts: some forty seconds of trend ---
        mv.mode.switch.click()                                 # the user's click (and Yes)
        self.pump(until=lambda: meter.stats.count > 5, limit=30)
        self.pump(until=lambda: time.perf_counter() - sim._t0 > 44, limit=60)
        mv.set_cursor(meter.trend.start + meter.trend.span * 0.62)
        mv.next.click()                                        # the next manual range: grabbed before the read-back
        self.pump(0.05)
        assert "range" in meter.pending, "the read-back came too soon to show the waiting state"
        self.save(w, "Meter-Live")
        self.pump(until=lambda: not meter.pending)
        mv.auto.click()                                        # and back to automatic ranging, as a user would
        self.pump(until=lambda: not meter.pending and meter.ranging == "auto")

        # --- DC current, the log running through a stretch of overload ---
        mv.function_rows[0].button("dca").click()              # asks about the leads (Yes)
        self.pump(until=lambda: meter.function is not None and meter.function.key == "dca" and meter.stats.count > 3,
                  limit=30)
        mv.log_switch.click()
        self.pump(until=lambda: time.perf_counter() - sim._t0 > 72.8, limit=90)      # 70 s to 74 s: more than 11 A,
        mv.set_cursor(meter.trend.start + meter.trend.span * 0.5)                    # which is OL on the scope
        self.pump(0.2)
        self.save(w, "Meter-Log")
        self.pump(until=lambda: time.perf_counter() - sim._t0 > 80, limit=30)
        path = meter.log.path
        mv.log_switch.click()                                  # Stop the log
        self.pump(0.5)
        meter.open_log(path)                                   # (Open a log ... and the file chosen)
        self.pump(0.5)
        mv.set_cursor(meter.replay.trend.start + meter.replay.trend.span * 0.3)
        self.pump(0.3)
        self.save(w, "Meter-OpenedLog")
        mv.close_log.click()

        # --- the Generator page, the scope still a multimeter ---
        w.nav.instruments["generator"].click()
        self.pump(until=lambda: gen.read_at is not None and not gen.reading)
        gv.rows["freq"].entered.emit("2.5k")                   # typed into the field, Enter
        self.pump(until=lambda: not gen.pending and not gen.reading and bench.client.outstanding == 0)
        self.pump(0.3)
        self.save(w, "Gen-Sine")

        # --- generator mode: a square, the output on, an amplitude on its way ---
        gv.mode.switch.click()
        self.pump(until=lambda: bench.instrument.mode == "AG" and bench.instrument.pending is None, limit=30)
        gv.waves.button("SQUare").click()
        self.pump(until=lambda: not gen.pending and not gen.reading and gen.value("out") is False, limit=30)
        gv.rows["offset"].entered.emit("1 V")                  # a square from 0 V up: the offset first, ...
        self.pump(until=lambda: not gen.pending and not gen.reading and gen.value("offset") == 1.0)
        gv.output.click()                                      # Switch on ... (Yes)
        self.pump(until=lambda: gen.value("out") is True and not gen.pending)
        self.pump(9.0)                                         # the notes of the earlier changes have gone
        gv.rows["amp"].entered.emit("2")                       # ... then the amplitude: grabbed before the read-back
        self.pump(0.04)
        assert "amp" in gen.pending, "the read-back came too soon to show the waiting state"
        self.save(w, "Gen-Square")
        self.pump(until=lambda: not gen.pending and not gen.reading)

        # --- a pulse, and the firmware's DMX test frame ---
        gv.waves.button("PULSe").click()
        self.pump(until=lambda: not gen.pending and not gen.reading and gen.text("wave") == "Pulse", limit=30)
        gv.rows["duty"].entered.emit("20")
        self.pump(until=lambda: not gen.pending and not gen.reading)
        gv.bus_buttons["DMX"].click()
        self.pump(until=lambda: gen.bus is not None and "bus" not in gen.pending, limit=30)
        self.pump(0.3)
        self.save(w, "Gen-BusSignals")
        gv.bus_buttons["OFF"].click()                          # the scope gets its own waveform back
        self.pump(until=lambda: "bus" not in gen.pending)
        gv.output.click()                                      # and its output off
        self.pump(until=lambda: gen.value("out") is False and not gen.pending)
        bench.shutdown()
        w.close()
        assert sim.crashes == [], "the simulator saw a command the real scope would not survive"

    def second_half(self):
        self.remote_and_device()
        self.update("Update-Running", "Update-Done", comes_back=True)
        self.update(None, "Update-Failed", comes_back=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Screenshots of the app's mockup states (simulator only).")
    parser.add_argument("--out", default=os.path.join(DESKTOP, "shots"), help="folder for the PNGs (default desktop/shots)")
    parser.add_argument("--seconds", type=float, default=22.0, help="how long the capture loop runs for the log (default 22)")
    parser.add_argument("--only", choices=("first", "second", "new", "panels"),
                        help="only the Bench boards, only Remote, Device and Update, only the New- pictures, or only "
                             "the Multimeter and Generator pages")
    args = parser.parse_args(argv)
    print(f"shooting into {args.out} (simulated scope; the real one is off limits)")
    shooter = Shooter(args.out, args.seconds)
    try:
        if args.only == "new":
            shooter.new_views()
        elif args.only == "panels":
            shooter.panels()
        else:
            if args.only != "second":
                shooter.run()
            if args.only != "first":
                shooter.second_half()
    finally:
        shutil.rmtree(shooter.work, ignore_errors=True)
    print(f"{len(shooter.saved)} pictures")
    return 0


if __name__ == "__main__":
    sys.exit(main())
