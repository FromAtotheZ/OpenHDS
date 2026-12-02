"""Decode and measure captures off the GUI thread.

One capture takes about 50 ms to decode and measure. The capture loop delivers several a second,
so that work runs here, in a thread of its own, and the window stays free to draw and to take
clicks meanwhile.

    analyser = Analyser()
    analyser.analysed.connect(lambda capture, analysis: ...)     # in the GUI thread, in the order submitted
    analyser.submit(capture, decoder_settings)
    analyser.pending                                             # submitted and not yet delivered
    analyser.shutdown()                                          # when the app ends

The settings are copied when a capture is submitted, so changing them afterwards does not reach
into work that is under way; `analysed` hands back the `tag` given to submit() (the Bench uses it
to tell which decoder settings a result belongs to). A capture is only read here, never changed.
"""
import dataclasses

from PySide6 import QtCore

from .analysis import analyse


class _Worker(QtCore.QObject):
    done = QtCore.Signal(int, object, object, object)        # ticket, capture, Analysis or the exception, tag

    @QtCore.Slot(int, object, object, object)
    def run(self, ticket, capture, settings, tag):
        try:
            result = analyse(capture, settings)
        except Exception as e:                               # a bug in the decode must not end the thread
            result = e
        self.done.emit(ticket, capture, result, tag)


class Analyser(QtCore.QObject):
    analysed = QtCore.Signal(object, object, object)         # capture, analysis.Analysis, tag
    failed = QtCore.Signal(object, str)                      # capture, why
    _work = QtCore.Signal(int, object, object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pending = 0
        self._ticket = 0
        self._dropped_before = 0                             # tickets below this are not delivered any more
        self._thread = QtCore.QThread()
        self._thread.setObjectName("analyser")
        self._worker = _Worker()
        self._worker.moveToThread(self._thread)
        self._work.connect(self._worker.run)
        self._worker.done.connect(self._done)
        self._thread.start()

    def submit(self, capture, settings=None, tag=None):
        """Queue a capture; the result arrives as `analysed` (or `failed`)."""
        self._ticket += 1
        self.pending += 1
        self._work.emit(self._ticket, capture, None if settings is None else dataclasses.replace(settings), tag)

    def forget(self):
        """Drop what is queued or under way: its results are not delivered."""
        self._dropped_before = self._ticket + 1
        self.pending = 0

    @QtCore.Slot(int, object, object, object)
    def _done(self, ticket, capture, result, tag):
        if ticket < self._dropped_before:
            return
        self.pending = max(0, self.pending - 1)
        if isinstance(result, Exception):
            self.failed.emit(capture, f"{type(result).__name__}: {result}")
        else:
            self.analysed.emit(capture, result, tag)

    def shutdown(self):
        """Stop the thread (after the capture it is working on); nothing is delivered afterwards."""
        self.forget()
        if self._thread.isRunning():
            self._thread.quit()
            self._thread.wait(10000)
