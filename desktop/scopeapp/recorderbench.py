"""The long-run recorder on the Bench: starts and ends a recording, decides for every capture the
loop brings in whether its samples stay (scopeapp.recorder), keeps the memory within its bound, and
writes the session file at the interval that was set.

A recording is a run of the capture loop. Start recording is the user's click: it starts the loop
if it is not running (which holds the scope in single sweep, shown as always) and from then on
only hits, errors and one ordinary capture per interval are kept. It ends when the user stops it
(the loop stops with it) and when the loop ends for any other reason - Stop, the hunt, a lost link:
once the loop has ended and its last captures have been decoded and judged. Either way the session
file is written once more at the end, so a pulled cable loses nothing that was captured, and a
crash loses at most one autosave interval.

While it runs: the history keeps by memory, not by count; the session log lists the packets of
kept captures only and holds 20 000 entries; a hunt hit is labelled but not pinned (a pin is never
let go, and hours of pins would break the bound). After it, the history keeps as many captures as
the recording left, so nothing of it is dropped the moment the plain loop runs again.

The file is written in a thread of its own (compressing thousands of captures takes seconds, and
the loop should not wait): to a `.part` beside it, then moved over the old one.

Nothing here sends anything to the scope; the loop it starts and stops is the Bench's own.
"""
import datetime
import os
import threading

from PySide6 import QtCore

from . import hunt, recorder as rec, session, units


class RecorderBench(QtCore.QObject):
    _written = QtCore.Signal(str, str)              # path, error ("" when it went well): from the writer thread

    def __init__(self, bench):
        super().__init__(bench)
        self.bench = bench
        self.recorder = rec.Recorder()
        self.now = datetime.datetime.now            # replaced in tests
        self.page = bench.view.results.recorder
        self._limits = None                         # (history.limit, log.limit) from before the recording
        self._writer = None
        self._again = False                         # a write was asked for while one was under way
        self._ending = ""                           # why the recording is about to end (the loop's last captures first)
        self._written.connect(self._saved)
        self.page.startAsked.connect(self.start)
        self.page.stopAsked.connect(self.stop)
        self.page.settingEdited.connect(self._edited)
        bench.loop.finished.connect(self._loop_finished)
        self.refresh()

    # ---- the user's actions ----

    def start(self):
        """User: Start recording."""
        b, r = self.bench, self.recorder
        if r.running:
            return
        if not b.online:
            return b.say("No scope connected: a recording is a run of the capture loop.")
        self._limits = (b.history.limit, b.log.limit)
        b.history.limit = 10 ** 9                   # the memory bound takes over from the count
        b.log.limit = rec.LOG_LIMIT
        self._ending = ""
        r.start(self.now())
        b.log.add_event("recording started", "", r.rule(b.hunt.settings.summary()))
        if not b.loop.running:
            b.mode_chosen("loop", start=True)
        self.refresh()
        b.refresh_chrome()

    def stop(self):
        """User: Stop recording. The capture loop stops with it."""
        if self.recorder.running:
            self._ending = "stopped by the user"
            if self.bench.loop.running:
                self.bench.loop.stop()
            else:
                self._end_when_done()

    def _edited(self, key, text):
        setattr(self.recorder.settings, key, text)
        self.refresh()

    # ---- from the Bench ----

    def keep(self, capture, result):
        """Are the samples of this capture kept? Always, while no recording runs. Called once for
        every capture, before it goes into the history; makes room for it there if need be."""
        r = self.recorder
        if not r.running:
            return True
        b, now = self.bench, self.now()
        reasons = hunt.match(b.hunt.settings, result.decoded, result.measured)
        why = r.decide(now, result.errors, reasons)
        if why:
            shown = [b.history.current] if b.history.current is not None and not b.history.following else []
            room, let_go = r.plan(b.history.captures, capture, protect=shown)
            if room:
                capture.extra["kept"] = why
                b.history.drop(let_go)
            else:
                why = ""
        r.count(now, why, result.errors, bool(reasons), capture.duration)
        return bool(why)

    def _loop_finished(self, why):
        if self.recorder.running:
            self._ending = why or self._ending or "the capture loop was stopped"
            self._end_when_done()

    def _end_when_done(self):
        """End the recording once the loop's last captures have been through `keep`."""
        if self._ending and self.recorder.running and not self.bench.loop.running and not self.bench.analyser.pending:
            self._finish(self._ending)

    def _finish(self, why):
        b = self.bench
        self._ending = ""
        self.recorder.stop(self.now(), why)
        if self._limits is not None:
            b.history.limit = max(self._limits[0], len([c for c in b.history.captures if not c.pinned]))
            b.log.limit = self._limits[1]
            self._limits = None
        b.log.add_event("recording ended", "", why)
        b._dirty.add("log")
        self.autosave()
        self.refresh()

    def tick(self):
        """Called a few times a second by the Bench: is the file due, and the page up to date?"""
        self._end_when_done()
        if self.recorder.autosave_due(self.now()):
            self.autosave()
        if self.recorder.running or self.bench.view.results.tab == "recorder":
            self.refresh()

    def load(self, data, saved=None):
        """A session was opened: its recorder as the file has it. A recording that runs ends first."""
        self._ending = ""
        if self.recorder.running:
            self.recorder.stop(self.now(), "another session was opened")
            if self._limits is not None:
                self.bench.history.limit, self.bench.log.limit = self._limits
                self._limits = None
        self.recorder = rec.Recorder.from_json(data, saved)
        self.refresh()

    # ---- the session file ----

    def autosave(self):
        """Write the session file now, off the GUI thread. One write at a time: a second one asked
        for meanwhile follows when the first is done."""
        if self._writer is not None:
            self._again = True
            return
        b = self.bench
        data = b.session_data()
        path = b.session_path or session.path_for(b.session_name, b.sessions_dir)
        self.recorder.last_autosave = self.now()    # not due again while this one is being written

        def work():
            try:
                session.save(path, data)
                error = ""
            except Exception as e:                  # a full disk, a folder that went away
                error = f"{type(e).__name__}: {e}"
            self._written.emit(path, error)
        self._writer = threading.Thread(target=work, name="autosave", daemon=True)
        self._writer.start()

    @QtCore.Slot(str, str)
    def _saved(self, path, error):
        self._writer = None
        b = self.bench
        self.recorder.autosaved(self.now(), path, error)
        if b._closed:                               # the window is gone: the file is written, nothing is left to show
            return
        if error:
            b.say(f"The session file could not be written: {error}")
            b.log.add_event("autosave failed", "", error)
        else:
            b.session_path = path
            b.view.results.sessions.set_sessions(session.saved_sessions(b.sessions_dir))
        if self._again:
            self._again = False
            self.autosave()
        self.refresh()
        b.refresh_chrome()

    @property
    def writing(self):
        return self._writer is not None

    def closing(self):
        """The app is about to end (before the loop is stopped): that is why a recording ends now."""
        if self.recorder.running:
            self._ending = "the app was closed"

    def close(self):
        """The app ends: a recording that still runs ends here and is written, and a write that is
        under way is waited for."""
        if self.recorder.running:
            self._finish(self._ending or "the app was closed")
        writer = self._writer
        if writer is not None:
            writer.join(60.0)

    # ---- what is on show ----

    def saved_text(self):
        r, now = self.recorder, self.now()
        if r.autosave_error:
            return f"not saved: {r.autosave_error}"
        name = os.path.basename(r.autosave_path)
        if r.running:
            left = max(0.0, r.settings.autosave_seconds - (now - r.last_autosave).total_seconds())
            last = f"saved {units.clock(r.last_autosave)}" if r.autosaves else "not saved yet"
            return f"{last} · next in {units.elapsed(left)}" + (f"\n{name}" if name else "")
        if r.autosaves and r.last_autosave is not None:
            return f"saved {units.clock(r.last_autosave)}\n{name}"
        return r.why_ended if r.ended is not None else "The session file is written while a recording runs."

    def status_text(self):
        """For the status line at the bottom: `recording · saved 14:03:05`, or ""."""
        r = self.recorder
        if not r.running:
            return ""
        return "recording · " + (f"saved {units.clock(r.last_autosave)}" if r.autosaves else "not saved yet")

    def refresh(self):
        b, r = self.bench, self.recorder
        self.page.set_recorder(r, self.now(), b.history.nbytes, b.history.kept, r.rule(b.hunt.settings.summary()),
                               can_start=b.online, saved=self.saved_text())
        b.view.results.set_note("recorder", units.elapsed(r.elapsed(self.now())) if r.running else "")
