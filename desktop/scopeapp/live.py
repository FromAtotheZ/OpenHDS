"""The live view poller: header, then the screen trace of each channel that is on, again and again.

It only asks (three queries per update); the pace is whatever the link allows - about 7 updates a
second on the real scope - capped at `fastest` and slowed to `stopped_period` while the scope is
stopped, when the picture cannot change. Each complete update is emitted as a LiveFrame.

The traces exist only while the scope is an oscilloscope: in multimeter or generator mode the real scope leaves a
trace query unanswered (a time-out every 2.5 s, and the screen read-back disturbed after them: the user, 2026-12-06).
So the poller asks `:MODe?` when it starts, after any failure and every MODE_EVERY seconds, and asks for no trace
while the answer is not OSC: it asks the mode again every MODE_WAIT seconds (the Bench's hint, from the mode watch,
says why there is no trace).
"""
import time
from dataclasses import dataclass
from typing import Optional

from PySide6 import QtCore

from scopelink import parsers
from scopelink.errors import ForeignDevice, LinkClosed, LinkLost, ScopeLinkError

HEAD = ":DATa:WAVe:SCReen:HEAD"
SCREEN = (":DATa:WAVe:SCReen:CH1", ":DATa:WAVe:SCReen:CH2")
MODE = ":MODe"
MODE_EVERY = 3.0                    # seconds between two looks at the mode while the traces come
MODE_WAIT = 2.0                     # ... and while the scope is not an oscilloscope


@dataclass
class LiveFrame:
    head: object                    # scopelink.parsers.Head
    ch1: Optional[object]           # scopelink.parsers.Waveform, None when the channel is off
    ch2: Optional[object]
    seconds: float                  # how long the three queries took


class LivePoller(QtCore.QObject):
    frame = QtCore.Signal(object)           # LiveFrame
    problem = QtCore.Signal(str)
    rateChanged = QtCore.Signal(float)      # updates per second

    def __init__(self, client, parent=None, fastest=0.05, stopped_period=0.5):
        super().__init__(parent)
        self.client = client
        self.fastest, self.stopped_period = fastest, stopped_period
        self.running = False
        self.rate = 0.0
        self._cycle = 0                     # stale replies of an earlier start are told apart by this
        self._times = []
        self._last_on = (True, True)
        self._mode = None                   # what :MODe? last said ("OSC", "DMM", "AG"); None: to be asked
        self._mode_at = 0.0
        self._timer = QtCore.QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._ask)

    def start(self):
        if self.running or not self.client.connected:
            return
        self.running = True
        self._times = []
        self._mode = None
        self._ask()

    def stop(self):
        self.running = False
        self._cycle += 1
        self._timer.stop()
        if self.rate:
            self.rate = 0.0
            self.rateChanged.emit(0.0)

    def _ask(self):
        if not self.running:
            return
        if self._mode != "OSC" or time.perf_counter() - self._mode_at > MODE_EVERY:
            self._ask_mode()
            return
        self._cycle += 1
        cycle, started = self._cycle, time.perf_counter()
        got = {}
        wanted = [HEAD] + [path for path, on in zip(SCREEN, self._last_on) if on]

        def answer(path, value, error):
            if cycle != self._cycle or not self.running:
                return
            if error is not None:
                self._failed(error)
                return
            got[path] = value
            if len(got) == len(wanted):
                self._complete(got, time.perf_counter() - started)

        try:
            for path in wanted:
                self.client.query(path, lambda value, error, seconds, path=path: answer(path, value, error))
        except ScopeLinkError as e:
            self._failed(e)

    def _ask_mode(self):
        self._cycle += 1
        cycle = self._cycle

        def answer(value, error, seconds):
            if cycle != self._cycle or not self.running:
                return
            if error is not None:
                self._failed(error)
                return
            mode = str(value).strip().upper()
            self._mode, self._mode_at = mode, time.perf_counter()
            if mode == "OSC":
                self._ask()
                return
            self._timer.start(int(MODE_WAIT * 1000))

        try:
            self.client.query(MODE, answer)
        except ScopeLinkError as e:
            self._failed(e)

    def _failed(self, error):
        self._cycle += 1                    # drop what is still coming of this update
        self._mode = None                   # (a trace that does not come: the mode may have changed)
        if isinstance(error, (LinkLost, LinkClosed, ForeignDevice)):
            self.stop()
            return
        self.problem.emit(str(error))
        self._timer.start(500)

    def _complete(self, got, seconds):
        try:
            head = parsers.parse_head(got[HEAD])
            waves = [parsers.parse_waveform(got[path], head, n + 1) if path in got else None
                     for n, path in enumerate(SCREEN)]
        except ScopeLinkError as e:
            self.problem.emit(str(e))
            self._timer.start(500)
            return
        self._last_on = tuple(c.display for c in head.channels)
        now = time.perf_counter()
        self._times = [t for t in self._times if now - t < 2.0] + [now]
        if len(self._times) >= 2:
            rate = (len(self._times) - 1) / (self._times[-1] - self._times[0])
            if abs(rate - self.rate) > 0.05:
                self.rate = rate
                self.rateChanged.emit(rate)
        self.frame.emit(LiveFrame(head, waves[0], waves[1], seconds))
        period = self.stopped_period if head.run_status == "STOP" else self.fastest
        self._timer.start(max(0, int((period - seconds) * 1000)))
