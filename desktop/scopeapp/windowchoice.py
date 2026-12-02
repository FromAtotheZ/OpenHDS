"""The window length on the Bench: what the scope is set to, and a choice of the user on its way.

`choose(key)` is the handler of the user's click on one of the three windows (scopeapp.window). It
sends what that window needs - the timebase, and 8 k of memory where the scope is at 4 k - through
ScopeState.request, the one way a setting is written, so each is read back and the read-back is
what is shown. While the capture loop runs the settings go to the loop instead, which sends them
between two shots through the same ScopeState.request (a stopped scope takes no slower timebase).

Until the read-back is in, `asked` names the window asked for. `current()` is what the scope is at:
its header's sample rate and depth once the header shows the timebase last read back, and until
then (a fraction of a second) the rate that timebase and depth give. Nothing is sent from here on
its own, and nothing is repeated: if the scope keeps another timebase, `said` explains why.
"""
from PySide6 import QtCore

from . import units, window

REFUSED = ("The scope kept {now} per division. It takes a slower timebase only while it runs: press Run, or start the "
           "capture loop, then choose the window again.")


class WindowChoice(QtCore.QObject):
    changed = QtCore.Signal()                   # asked, or what the scope is at, changed
    said = QtCore.Signal(str)                   # something the user should read

    def __init__(self, state, loop, parent=None):
        super().__init__(parent)
        self.state, self.loop = state, loop
        self.asked = None                       # key of the window asked for and not yet answered
        self._waiting = 0
        state.settingChanged.connect(self._setting_changed)

    def _setting_changed(self, path):
        if path in (window.TIMEBASE, window.MEMORY):
            self.changed.emit()

    def current(self):
        """window.Current of the scope's settings as last reported, or None when nothing is known."""
        timebase, memory = self.state.value(window.TIMEBASE), self.state.value(window.MEMORY)
        head = self.state.head
        if timebase is None or memory is None:
            return window.current(head)
        depth = window.DEPTH if memory == window.DEPTH_WORD else 4000
        if head is not None and head.depth == depth and abs(head.timebase - timebase) < 1e-9 * max(timebase, 1e-12):
            return window.current(head)
        return window.describe(min(1e9, depth / (16 * timebase)), depth, timebase)

    def choose(self, key):
        """User: record this window from now on. False when nothing was sent (it is already set and
        nothing is on its way, or there is no window of that name)."""
        chosen = window.BY_KEY.get(key)
        now = self.current()
        if chosen is None or self.asked is not None or (now is not None and now.window is chosen):
            return False
        requests = window.requests(chosen, self.state)
        self.asked, self._waiting = key, len(requests)
        if self.loop is not None and self.loop.change(requests):
            self._watch_loop()
        else:
            for path, value in requests:
                if not self.state.request(path, value, then=lambda *answer: self._answered()):
                    self._answered()
        self.changed.emit()
        return True

    def _watch_loop(self):
        """The loop sends the settings between two shots: wait until it has (or has ended)."""
        if self.asked is None:
            return
        if self.loop.changing and self.loop.running:
            QtCore.QTimer.singleShot(20, self._watch_loop)
        else:
            self._waiting = 1
            self._answered()

    def _answered(self):
        self._waiting -= 1
        if self._waiting > 0 or self.asked is None:
            return
        chosen, self.asked = window.BY_KEY[self.asked], None
        timebase = self.state.value(window.TIMEBASE)
        if timebase is not None and abs(timebase - chosen.timebase) > 1e-9:
            self.said.emit(REFUSED.format(now=units.seconds(timebase)) if timebase < chosen.timebase else
                           f"The scope answered {units.seconds(timebase)} per division, not {units.seconds(chosen.timebase)}.")
        self.changed.emit()

    def forget(self):
        """The link is gone: nothing is on its way any more."""
        if self.asked is not None:
            self.asked, self._waiting = None, 0
            self.changed.emit()
