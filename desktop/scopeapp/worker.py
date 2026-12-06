"""The thread that owns the Link, and its GUI-thread side.

    ScopeWorker   lives in its own QThread. It makes the link (so looking for the USB device never
                  blocks the window), hands requests to it and closes it. scopelink does the USB
                  traffic on the link's own thread, one command at a time.
    ScopeClient   lives in the GUI thread. `query` and `set` return at once with a request number;
                  the result comes back later as a call of the callback you gave (in the GUI
                  thread) and as the signal `replied`. `read_flash` hands the link's flash read
                  (the backup) over the same way, with its progress. Nothing here waits.

A request that can never be sent (unknown path, bad value, a caution command without
confirmed=True) raises at the call, as scopelink does, before anything is queued. What depends on
the scope comes to the callback as an error object: callback(value, error, seconds).

The client knows no command strings: a request is a path of scopelink's table and a value. Every
set that is sent is also kept in `sets` (path, value), so a test can show that the app sent none
on its own.

Two things about the link that others need without touching it: `log_path`, the file the link in
use writes its commands and replies to, and `presence`, which says whether the scope is on the bus
at all, as a scope or as the drive of a firmware update (links.SimPresence / UsbPresence).
"""
import threading
import time

from PySide6 import QtCore

from scopelink import table as command_table
from scopelink.errors import Cancelled, ConfirmationRequired, LinkClosed, ScopeLinkError

from . import features, links
from .commandlog import CommandLog

IDLE = "idle"                       # no link yet; the other states are scopelink's LinkState values
ENDED = ("lost", "foreign", "restarting", "closed", IDLE)


class _Request:
    __slots__ = ("id", "kind", "path", "value", "confirmed")

    def __init__(self, id_, kind, path=None, value=None, confirmed=False):
        self.id, self.kind, self.path, self.value, self.confirmed = id_, kind, path, value, confirmed


class ScopeWorker(QtCore.QObject):
    """Worker-thread side. Signals are emitted from this thread or from the link's thread."""
    linkEvent = QtCore.Signal(int, str, object, str)          # generation, state, Identity or None, reason
    finished = QtCore.Signal(int, object, object, float)      # request id, value, error or None, seconds
    progressed = QtCore.Signal(int, int, int)                 # request id, pieces done, pieces in all (read_flash)
    logLine = QtCore.Signal(float, str, str)                  # time.time(), mark, text
    opened = QtCore.Signal(str)                               # the log file of the link just made

    def __init__(self, opener):
        super().__init__()
        self._opener = opener
        self._link = None
        self._generation = 0

    def _tap(self, mark, text):
        self.logLine.emit(time.time(), mark, text)

    @QtCore.Slot(object)
    def handle(self, request):
        if request.kind == "open":
            self._open(request.id)
        elif request.kind == "close":
            self._close()
        else:
            self._send(request)

    def _open(self, generation):
        self._close()
        self._generation = generation

        def listener(event, generation=generation):
            self.linkEvent.emit(generation, event.state.value, event.identity, event.reason)
        try:
            link = self._opener(self._tap)
            link.subscribe(listener)
            self._link = link
            self.opened.emit(links.log_path_of(link))
            link.connect()
        except Exception as e:                    # no scope on USB, the real scope forbidden, ...
            self._link = None
            self.linkEvent.emit(generation, "lost", None, str(e))

    @QtCore.Slot()
    def close_now(self):
        """Close the link; the client calls this and waits for it when the app ends."""
        self._close()

    def _close(self):
        link, self._link = self._link, None
        if link is not None:
            try:
                link.close()
            except Exception as e:
                self.logLine.emit(time.time(), "!!", f"closing the link failed: {e!r}")

    def _send(self, request):
        link = self._link
        if link is None:
            self.finished.emit(request.id, None, LinkClosed("no scope connected"), 0.0)
            return
        started = time.perf_counter()
        try:
            if request.kind == "query":
                future = link.query(request.path, request.value)        # (a query's value is its text, if it has one)
            elif request.kind == "flash":                               # (its value is the event that cancels it)
                def progress(done, total, id_=request.id):
                    self.progressed.emit(id_, done, total)
                future = link.read_flash(progress=progress, cancel=request.value)
            else:
                future = link.set(request.path, request.value, confirmed=request.confirmed)
        except ScopeLinkError as e:
            self.finished.emit(request.id, None, e, 0.0)
            return

        def done(f, request=request):
            error = Cancelled("cancelled") if f.cancelled() else f.exception()
            self.finished.emit(request.id, None if error else f.result(), error, time.perf_counter() - started)
        future.add_done_callback(done)


class ScopeClient(QtCore.QObject):
    """GUI-thread side: the one object the rest of the app talks to the scope through."""
    stateChanged = QtCore.Signal(str, str)                    # state, reason
    replied = QtCore.Signal(str, str, object, object, float)  # kind, path, value, error, seconds
    _post = QtCore.Signal(object)

    def __init__(self, opener, simulated=False, parent=None, presence=None, make_drives=None):
        super().__init__(parent)
        self.simulated = simulated
        self.presence = presence                # links.SimPresence / UsbPresence, or None where nobody asks
        self.make_drives = make_drives          # () -> the drive side of a firmware update for this scope, or None
        self.log_path = ""                      # the log file of the link in use (known once a link was made)
        self.state = IDLE
        self.reason = ""
        self.identity = None
        self.log = CommandLog(self)
        self.sets = []                          # every set handed to the link: (path, value)
        self._callbacks = {}
        self._progress = {}                     # request id -> progress(done, total) of a flash read
        self._kinds = {}
        self._next_id = 0
        self._generation = 0
        self._thread = QtCore.QThread()
        self._thread.setObjectName("scope-worker")
        self._worker = ScopeWorker(opener)
        self._worker.moveToThread(self._thread)
        self._post.connect(self._worker.handle)
        self._worker.linkEvent.connect(self._on_link_event)
        self._worker.finished.connect(self._on_finished)
        self._worker.progressed.connect(self._on_progress)
        self._worker.logLine.connect(self.log.append)
        self._worker.opened.connect(self._on_opened)
        self._thread.start()

    # ---- the link ----

    @property
    def connected(self):
        return self.state == "connected"

    @property
    def patch(self):
        """May the patch commands (:MEMory, :DECode) be used?"""
        return self.connected and self.identity is not None and self.identity.patch

    @property
    def features(self):
        """What the connected firmware has, asked by name: `client.features.has("plog")` (scopeapp.features: the
        scope's own `:DECode? C` where it sent it, else its build number). Nothing while not connected."""
        return features.of(self.identity) if self.connected else features.NONE

    def open(self):
        """Look for the scope and connect. The outcome arrives as stateChanged."""
        self._generation += 1
        self._set_state("connecting", "")
        self._post.emit(_Request(self._generation, "open"))

    def close(self):
        """Release the scope (for the command-line tools)."""
        self._generation += 1                   # what the old link still reports is no longer of interest
        self._post.emit(_Request(0, "close"))
        self._set_state("closed", "closed by the user")

    def shutdown(self):
        """Close the link and stop the worker thread; call once, when the app ends."""
        if self._thread.isRunning():
            self._generation += 1
            QtCore.QMetaObject.invokeMethod(self._worker, "close_now", QtCore.Qt.BlockingQueuedConnection)
            self._thread.quit()
            self._thread.wait(20000)

    @QtCore.Slot(str)
    def _on_opened(self, log_path):
        self.log_path = log_path or self.log_path

    def _set_state(self, state, reason):
        self.state, self.reason = state, reason
        self.stateChanged.emit(state, reason)

    @QtCore.Slot(int, str, object, str)
    def _on_link_event(self, generation, state, identity, reason):
        if generation != self._generation:
            return                              # from a link that has been replaced
        if identity is not None:
            self.identity = identity
        self._set_state(state, reason)

    # ---- requests ----

    def query(self, path, callback=None, arg=None):
        """Ask for a value. callback(value, error, seconds) is called in the GUI thread. arg: the
        text of the one query that carries one (`query(":DECode", cb, arg="M")` asks `:DECode? M`)."""
        command_table.build_query(path, arg)                        # raises for what cannot be asked
        return self._request("query", path, arg, False, callback)

    def set(self, path, value=None, callback=None, confirmed=False):
        """Change a setting or start an action; the callback gets the read-back (None where the
        node has no query). A caution command needs confirmed=True, after the user has agreed."""
        command = command_table.build_set(path, value)              # raises for a bad path or value
        if command.caution and not confirmed:
            raise ConfirmationRequired(f"{command} needs a confirmation from the user (confirmed=True)")
        self.sets.append((path, value))
        return self._request("set", path, value, confirmed, callback)

    def read_flash(self, callback=None, progress=None):
        """The scope's whole internal flash, read twice and compared by the link (scopelink Link.read_flash: only
        `:MEMory? F`, only where the firmware has it): callback(data, error, seconds) in the GUI thread, and
        progress(done, total) there after each piece. Returns a threading.Event: set it to cancel (the piece on its
        way is let finish; the callback then gets scopelink's Cancelled). Not a reply of a command: no `replied`."""
        cancel = threading.Event()
        request_id = self._request("flash", None, cancel, False, callback)
        if progress is not None:
            self._progress[request_id] = progress
        return cancel

    def _request(self, kind, path, value, confirmed, callback):
        self._next_id += 1
        self._callbacks[self._next_id] = callback
        self._kinds[self._next_id] = (kind, path)
        self._post.emit(_Request(self._next_id, kind, path, value, confirmed))
        return self._next_id

    @property
    def outstanding(self):
        """Requests that have not been answered yet."""
        return len(self._kinds)

    @QtCore.Slot(int, int, int)
    def _on_progress(self, request_id, done, total):
        progress = self._progress.get(request_id)
        if progress is not None:
            progress(done, total)

    @QtCore.Slot(int, object, object, float)
    def _on_finished(self, request_id, value, error, seconds):
        kind, path = self._kinds.pop(request_id, (None, None))
        callback = self._callbacks.pop(request_id, None)
        self._progress.pop(request_id, None)
        if kind is None:
            return
        if kind != "flash":                     # (512 KB of flash is no command's reply)
            self.replied.emit(kind, path, value, error, seconds)
        if callback is not None:
            callback(value, error, seconds)
