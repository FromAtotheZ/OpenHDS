"""The capture loop: arm a single shot, wait for it, read the record of both channels, again.

It runs only between a user's Start (or Single) and Stop, and it is the one part of the app that
changes scope settings without a click for each: so it writes down what it changes, shows it
(`changes`), and puts it back when it stops.

    start      read the header (sweep mode, running or stopped) and the :DECode? report (the
               decoder's memory source) - what has to be put back later
               :MEMory BOTH                    one read then returns CH1, CH2 pairs
    each shot  :TRIGger:SWEep SINGle           arms; the scope stops when it has triggered
               header, again and again         until it says STOP (this is also the capture's header)
               :MEMory?                        the record; its time stamp is taken here
    stop       :MEMory <source as before>
               :TRIGger:SWEep <mode as before>
               :RUNNing RUN or STOP            only if the scope is not already as it was

`start(single=True)` takes one shot: the scope is then left stopped in Single sweep, because that
is what the Single button asks for; only the memory source is put back.

On a firmware where :MEMory BOTH is not taken (the reply is one channel long) each channel is read
on its own, and the capture is marked `read="single"`: on build 28859066 such a record starts 312
samples late and its last 312 samples are not valid (capture.py).

A setting the user changes while the loop runs (`change`: the window length) has to reach a scope
that is running, because a stopped scope only zooms inside its record and takes no slower timebase.
So the loop makes room for it between two shots:

    pause      :TRIGger:SWEep <mode as before>     the scope runs freely (Auto, where it was Single)
               the settings, one by one            through ScopeState.request: sent once, read back, shown
    go on      :TRIGger:SWEep SINGle               the next shot, with the new settings

If the link is lost while the loop holds something changed, nothing can be put back and nothing is
tried later on its own: `left_changed` says what the scope was left with.
"""
import datetime
import time

import numpy as np
from PySide6 import QtCore

from scopelink import parsers
from scopelink.errors import ForeignDevice, LinkClosed, LinkLost, PreconditionFailed, ScopeLinkError

from .capture import Capture

HEAD = ":DATa:WAVe:SCReen:HEAD"
SOURCES = {"CH1": "CH1", "CH2": "CH2", "CH1-CH2": "DIFF"}          # src= of the report -> the :MEMory word
SOURCE_NAMES = {"CH1": "CH1", "CH2": "CH2", "DIFF": "CH1 − CH2"}
SWEEP_NAMES = {"AUTo": "Auto", "NORMal": "Normal", "SINGle": "Single"}
IDLE, PREPARING, ARMING, WAITING, READING, RESTORING = "idle", "preparing", "arming", "waiting", "reading", "restoring"
CHANGING = "changing"                           # paused between two shots for a setting the user asked for
_GONE = (LinkLost, LinkClosed, ForeignDevice)


class CaptureLoop(QtCore.QObject):
    captured = QtCore.Signal(object)            # a Capture
    phaseChanged = QtCore.Signal(str)
    headRead = QtCore.Signal(object)            # every header read (the scope's state while the loop runs)
    changesChanged = QtCore.Signal()
    rateChanged = QtCore.Signal(float)          # captures per second
    problem = QtCore.Signal(str)
    finished = QtCore.Signal(str)               # "" when it ended as asked, else why it ended

    def __init__(self, client, state=None, parent=None, wait_gap=0.0):
        super().__init__(parent)
        self.client, self.state = client, state
        self.wait_gap = wait_gap                # pause between two looks at the header while waiting
        self.phase = IDLE
        self.single = False
        self.next_number = 1                    # the number the next capture gets
        self.taken = 0                          # captures of this run
        self.rate = 0.0
        self.left_changed = []                  # what the scope was left with when the link was lost
        self.last_read = None                   # (samples per channel, seconds) of the last :MEMory?
        self._held = {}                         # what is changed now: "memory" / "sweep" -> the value before
        self._before = {}
        self._stop_asked = False
        self._why = ""
        self._pairs = True
        self._run = 0                           # replies of an earlier run are told apart by this
        self._times = []
        self._last_capture = None
        self._wanted = []                       # settings the user asked for while the loop runs: (path, value)
        self._timer = QtCore.QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._look)

    # ---- the public side ----

    @property
    def running(self):
        return self.phase != IDLE

    @property
    def changes(self):
        """What the loop holds changed on the scope right now, as sentences for the UI."""
        out = []
        if "sweep" in self._held:
            out.append(f"sweep Single (was {SWEEP_NAMES.get(self._held['sweep'], self._held['sweep'])})")
        if "memory" in self._held:
            out.append(f"memory read both channels (was {SOURCE_NAMES.get(self._held['memory'], self._held['memory'])})")
        if "free" in self._held:
            out.append("sweep Auto while a setting is changed (was Single)")
        if self.running and not self.single and self._before.get("running"):
            out.append("single shots (was running)")
        return out

    def start(self, single=False):
        """Start looping, or take one shot. Call from a user action only."""
        if self.running:
            return False
        if not self.client.connected:
            self.finished.emit("no scope connected")
            return False
        if not self.client.patch:
            self.finished.emit("this firmware has no :MEMory? command: capturing needs the patched firmware")
            return False
        self._run += 1
        self.single, self._stop_asked, self._pairs = single, False, True
        self.taken, self._times, self._last_capture = 0, [], time.perf_counter()
        self._wanted = []
        self.left_changed = []
        self._why = ""
        self._set_phase(PREPARING)
        self._ask(HEAD, self._prepared_head)
        return True

    def stop(self):
        """Stop after the step in flight and put the scope back as it was."""
        if not self.running:
            return
        self._stop_asked = True
        if self.phase == WAITING and self._timer.isActive():
            self._timer.stop()
            self._restore()

    def change(self, requests):
        """User: change these settings ([(path, value), ...]) while the loop runs. They are sent
        between two shots, with the scope running (see the module text). False when the loop is not
        in a run of shots: then the caller asks the scope itself."""
        if not self.running or self.single or self._stop_asked or self.phase in (PREPARING, RESTORING):
            return False
        self._wanted += list(requests)
        if self.phase == WAITING and self._timer.isActive():        # between two looks at an armed scope: now
            self._timer.stop()
            self._pause()
        return True

    @property
    def changing(self):
        """Settings asked for through `change` that have not been answered yet."""
        return bool(self._wanted) or self.phase == CHANGING

    # ---- plumbing ----

    def _set_phase(self, phase):
        if phase != self.phase:
            self.phase = phase
            self.phaseChanged.emit(phase)

    def _guard(self, then):
        run = self._run

        def callback(value, error, seconds):
            if run != self._run or self.phase == IDLE:
                return
            if isinstance(error, _GONE):
                self._lost(error)
            else:
                then(value, error, seconds)
        return callback

    def _ask(self, path, then):
        try:
            self.client.query(path, self._guard(then))
        except ScopeLinkError as e:
            self._abort(str(e))

    def _send(self, path, value, then):
        try:
            self.client.set(path, value, self._guard(then))
        except ScopeLinkError as e:
            self._abort(str(e))

    def _lost(self, error):
        self.left_changed = self.changes
        self._held.clear()
        self._end(f"the link was lost: {error}")

    def _abort(self, why):
        """Something went wrong while the link is still up: stop, and put back what was changed."""
        self.problem.emit(why)
        if self.phase == RESTORING:                         # could not even put things back: give up
            return self._end(self._why or why)
        self._why = why
        self._restore()

    def _end(self, why=""):
        self._timer.stop()
        self._wanted = []
        self._run += 1
        self._set_phase(IDLE)
        self.changesChanged.emit()
        if self.rate:
            self.rate = 0.0
            self.rateChanged.emit(0.0)
        self.finished.emit(why)

    # ---- start: what has to be put back later ----

    def _prepared_head(self, value, error, seconds):
        if error is not None:
            return self._abort(str(error))
        try:
            head = parsers.parse_head(value)
        except ScopeLinkError as e:
            return self._abort(str(e))
        self.headRead.emit(head)
        self._before = {"sweep": head.trigger.sweep, "running": head.run_status != "STOP"}
        self._ask(":DECode", self._prepared_report)

    def _prepared_report(self, value, error, seconds):
        if error is not None:
            return self._abort(str(error))
        try:
            source = SOURCES.get(parsers.parse_decode_report(value).source)
        except ScopeLinkError:
            source = None
        self._before["memory"] = source or "CH1"            # a report without src=: CH1 is the firmware's default
        self._send(":MEMory", "BOTH", self._memory_set)

    def _memory_set(self, value, error, seconds):
        if error is not None:
            return self._abort(str(error))
        self._held["memory"] = self._before["memory"]
        self.changesChanged.emit()
        self._arm()

    # ---- one shot ----

    def _arm(self):
        if self._stop_asked:
            return self._restore()
        if self._wanted:
            return self._pause()
        self._set_phase(ARMING)
        self._send(":TRIGger:SWEep", "SINGle", self._armed)

    def _armed(self, value, error, seconds):
        if error is not None:
            return self._abort(str(error))
        if self.state is not None:
            self.state.learn(":TRIGger:SWEep", value)
        freed = self._held.pop("free", None) is not None
        if self._before["sweep"] != "SINGle" and "sweep" not in self._held:
            self._held["sweep"] = self._before["sweep"]
            freed = True
        if freed:
            self.changesChanged.emit()
        self._set_phase(WAITING)
        self._look()

    # ---- a setting between two shots ----

    def _pause(self):
        self._set_phase(CHANGING)
        self._send(":TRIGger:SWEep", self._before["sweep"] if self._before["sweep"] != "SINGle" else "AUTo", self._paused)

    def _paused(self, value, error, seconds):
        if error is not None:
            return self._abort(str(error))
        if self.state is not None:
            self.state.learn(":TRIGger:SWEep", value)
        if self._before["sweep"] != "SINGle":
            self._held.pop("sweep", None)                   # as it was, until the next shot
        else:
            self._held["free"] = "SINGle"
        self.changesChanged.emit()
        self._change_next()

    def _change_next(self, value=None, error=None, seconds=None):
        """Send the next setting that was asked for; after the last one, the next shot. A setting the
        scope refuses is the user's to read (its read-back says so): the loop goes on."""
        if not self._wanted:
            return self._arm()
        path, value = self._wanted.pop(0)
        if self.state is None:
            return self._send(path, value, self._change_next)
        if not self.state.request(path, value, then=self._guard(self._change_next)):
            self._change_next()

    def _look(self):
        if self.phase != WAITING:
            return
        if self._stop_asked:
            return self._restore()
        self._ask(HEAD, self._looked)

    def _looked(self, value, error, seconds):
        if error is not None:
            return self._abort(str(error))
        try:
            head = parsers.parse_head(value)
        except ScopeLinkError as e:
            return self._abort(str(e))
        self.headRead.emit(head)
        if head.run_status == "STOP":
            self._head = head
            self._set_phase(READING)
            self._parts = []
            self._read_started = time.perf_counter()
            if self._pairs:
                self._ask(":MEMory", self._record)
            else:
                self._send(":MEMory", "CH1", self._single_selected)
        elif self._stop_asked:
            self._restore()
        elif self._wanted:
            self._pause()
        else:
            self._timer.start(int(self.wait_gap * 1000))

    def _record(self, value, error, seconds):
        if isinstance(error, PreconditionFailed):           # somebody pressed Run on the scope meanwhile
            return self._arm()
        if error is not None:
            return self._abort(str(error))
        depth = self._head.depth
        raw = np.frombuffer(bytes(value), dtype=np.int8)
        if len(raw) == 2 * depth:
            self.last_read = (depth, seconds)
            return self._deliver(raw[0::2].copy(), raw[1::2].copy(), "pair")
        if len(raw) == depth:                               # this firmware does not know :MEMory BOTH
            self._pairs = False
            return self._send(":MEMory", "CH1", self._single_selected)
        self._abort("the scope gave no samples: it is not stopped, or its own hunt is running" if len(raw) == 0 else
                    f"the scope sent {len(raw)} samples for a depth of {depth}")

    def _single_selected(self, value, error, seconds):
        if error is not None:
            return self._abort(str(error))
        self._ask(":MEMory", self._single_read)

    def _single_read(self, value, error, seconds):
        if isinstance(error, PreconditionFailed):
            return self._arm()
        if error is not None:
            return self._abort(str(error))
        raw = np.frombuffer(bytes(value), dtype=np.int8)
        if len(raw) != self._head.depth:
            return self._abort(f"the scope sent {len(raw)} samples for a depth of {self._head.depth}")
        self._parts.append(raw.copy())
        if len(self._parts) == 1:
            return self._send(":MEMory", "CH2", self._single_selected)
        self.last_read = (self._head.depth, time.perf_counter() - self._read_started)
        self._deliver(self._parts[0], self._parts[1], "single")

    def _deliver(self, ch1, ch2, read):
        now = time.perf_counter()
        capture = Capture.from_head(self.next_number, datetime.datetime.now(), self._head, ch1, ch2, read)
        capture.extra["cycle"] = now - self._last_capture
        self._last_capture = now
        self.next_number += 1
        self.taken += 1
        self._times = [t for t in self._times if now - t < 3.0] + [now]
        if len(self._times) >= 2:
            self.rate = (len(self._times) - 1) / (self._times[-1] - self._times[0])
            self.rateChanged.emit(self.rate)
        self.captured.emit(capture)
        if self.phase == IDLE:                              # a listener stopped the link
            return
        if self.single or self._stop_asked:
            self._restore()
        else:
            self._arm()

    # ---- stop: put back what was changed ----

    def _restore(self):
        self._set_phase(RESTORING)
        self._timer.stop()
        self._restore_step()

    def _restore_step(self, value=None, error=None, seconds=None):
        if error is not None:
            self.problem.emit(f"putting a setting back failed: {error}")
        if "free" in self._held:                            # stopped in the middle of a change of settings
            self._held.pop("free")
            return self._send(":TRIGger:SWEep", "SINGle", self._sweep_back)
        if "memory" in self._held:
            source = self._held.pop("memory")
            return self._send(":MEMory", source, self._restore_step)
        if "sweep" in self._held and not self.single:
            sweep = self._held.pop("sweep")
            return self._send(":TRIGger:SWEep", sweep, self._sweep_back)
        self._held.pop("sweep", None)                       # Single was asked for: it stays
        if self.single:
            self.changesChanged.emit()
            return self._end(self._why)
        self._ask(":TRIGger:STATus", self._status_back)

    def _sweep_back(self, value, error, seconds):
        if error is None and self.state is not None:
            self.state.learn(":TRIGger:SWEep", value)
        self._restore_step(None, error, None)

    def _status_back(self, value, error, seconds):
        if error is not None:
            self.problem.emit(f"the run state could not be checked: {error}")
            return self._end(self._why)
        stopped = value.strip() == "STOP"
        if self._before.get("running") and stopped:
            if self._before.get("sweep") == "SINGle":       # it was armed and waiting: arm it again
                return self._send(":TRIGger:SWEep", "SINGle", self._run_back)
            return self._send(":RUNNing", "RUN", self._run_back)
        if not self._before.get("running") and not stopped:
            return self._send(":RUNNing", "STOP", self._run_back)
        self._end(self._why)

    def _run_back(self, value, error, seconds):
        if error is not None:
            self.problem.emit(f"the run state could not be put back: {error}")
        self._end(self._why)
