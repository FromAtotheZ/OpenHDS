"""How fast the link is: measured on demand by asking, and remembered from what went by.

    LinkTimes   listens to the client and keeps how long the last of each kind took: a setting
                with its read-back, a capture (:MEMory?), a screen picture (:SNAP?). It sends nothing.
    LinkSpeed   "Measure link speed": a few status questions one after the other (one question and
                its answer), then a few rounds of what the live view asks (header and both screen
                traces) for the updates per second. Questions only: no setting is touched.

The live view is held while the measurement runs (`hold` / `release`), so the two do not share
the link and the figures are those of the link alone.
"""
import datetime
import time
from dataclasses import dataclass

from PySide6 import QtCore

from scopelink.errors import ScopeLinkError

STATUS = ":TRIGger:STATus"
ROUND = (":DATa:WAVe:SCReen:HEAD", ":DATa:WAVe:SCReen:CH1", ":DATa:WAVe:SCReen:CH2")


def span(seconds):
    return f"{seconds * 1000:.0f} ms" if seconds < 0.9995 else f"{seconds:.1f} s"


@dataclass(frozen=True)
class SpeedResult:
    when: datetime.datetime
    query_ms: float                 # one question and its answer, the mean
    updates_per_second: float       # rounds of header + CH1 + CH2


class LinkTimes(QtCore.QObject):
    """The last time taken by a setting, a capture and a screen picture in this session."""

    def __init__(self, client, parent=None):
        super().__init__(parent)
        self.setting = self.capture = self.picture = None       # seconds
        client.replied.connect(self._replied)

    def _replied(self, kind, path, value, error, seconds):
        if error is not None:
            return
        if kind == "query" and path == ":MEMory":
            self.capture = seconds
        elif kind == "query" and path == ":SNAP":
            self.picture = seconds
        elif kind == "set" and value is not None and path not in (":DECode", ":MEMory"):
            self.setting = seconds


class LinkSpeed(QtCore.QObject):
    finished = QtCore.Signal()

    def __init__(self, client, hold=None, release=None, parent=None, queries=10, rounds=8):
        super().__init__(parent)
        self.client = client
        self._hold, self._release = hold or (lambda: None), release or (lambda: None)
        self.queries, self.rounds = queries, rounds
        self.running = False
        self.result = None
        self.problem = ""
        self._run = 0

    def start(self):
        """Measure now. False when it cannot (no scope, already running)."""
        if self.running or not self.client.connected:
            return False
        self._run += 1
        self.running, self.problem = True, ""
        self._times, self._rounds_done = [], 0
        self._hold()
        self._ask(STATUS, self._status)
        return True

    def _ask(self, path, then):
        run = self._run

        def answered(value, error, seconds):
            if run != self._run or not self.running:
                return
            if error is not None:
                self._end(str(error))
            else:
                then(seconds)
        try:
            self.client.query(path, answered)
        except ScopeLinkError as e:
            self._end(str(e))

    def _status(self, seconds):
        self._times.append(seconds)
        if len(self._times) < self.queries:
            self._ask(STATUS, self._status)
        else:
            self._rounds_started = time.perf_counter()
            self._step = 0
            self._ask(ROUND[0], self._round)

    def _round(self, seconds):
        self._step += 1
        if self._step < len(ROUND):
            return self._ask(ROUND[self._step], self._round)
        self._rounds_done += 1
        if self._rounds_done < self.rounds:
            self._step = 0
            return self._ask(ROUND[0], self._round)
        took = time.perf_counter() - self._rounds_started
        self.result = SpeedResult(datetime.datetime.now(), 1000 * sum(self._times) / len(self._times),
                                  self.rounds / took if took > 0 else 0.0)
        self._end("")

    def _end(self, problem):
        self.running, self.problem = False, problem
        self._release()
        self.finished.emit()


def line(result, times, problem=""):
    """The parts of the line under the command log: [heading, figure, figure, ...]."""
    if problem:
        return ["Link speed", f"not measured: {problem}"]
    if result is None:
        head = ["Link speed", "not measured yet"]
    else:
        head = [f"Link speed, measured {result.when:%H:%M:%S}", f"live plot {result.updates_per_second:.0f} updates/s",
                f"one question and answer {result.query_ms:.0f} ms"]
    for name, seconds in (("setting and read-back", times.setting), ("capture", times.capture),
                          ("screen picture", times.picture)):
        head.append(f"{name} {span(seconds)}" if seconds is not None else f"{name} not timed yet")
    return head
