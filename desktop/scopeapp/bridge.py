"""The local SCPI bridge: programs on this PC (pyvisa's raw socket, LabVIEW, your own scripts) send SCPI lines to
the app, and the app sends them to the scope - through the same gate as everything else it sends.

Off by default; on from the Device dialog's SCPI bridge page or with `--bridge [port]`. It listens on 127.0.0.1
only (HOST: there is no way to give it another address), port 5025 unless told otherwise, and serves one client at
a time; a second one is told `ERR busy: ...` and let go.

A client sends lines that end in LF (CR LF is taken too); each line is one command. For each line, in turn:

  1. `judge()`: printable ASCII, at most MAX_LINE characters; then the Device dialog's typed-line gate
     (scopeapp.typed.parse: the command table's allow-list in the table's own spelling, the table's validators; the
     restarts are left to their buttons), with its refusals word for word - so nothing of the do-not-send list, in
     no case and no abbreviation, nothing with `#` or `;`; and nothing the app would only send after asking the
     user (the table's caution commands: *RST, Autoset, the mode, a waveform `:FUNCtion <name>` in any spelling - it
     switches the generator's output on -, the output on, Mode / Auto / System keys, a theme's deletion ...), as no
     user is asked here. A refused line gets `ERR refused: <why>` and is never sent; it shows in the command log as
     `(bridge)`. Like every module of the app but links.py, this one names no gate and no transport.
  2. Not while the app is in the middle of something that more than one command makes up (`blocked`, from the
     Bench: the capture loop, a firmware update, a Bode sweep, the link-speed measurement, a screen picture, a
     setting of the Sensors or Themes page on its way): `ERR busy: <why>`, nothing sent. The commands themselves
     go one at a time through the link's queue, as the app's own do (scopelink.link: one command in flight).
  3. Through the app's ScopeClient, as the app's own requests: the link checks the model, the firmware and the
     preconditions, and scopelink's gate (with its hard do-not-send list) checks the bytes inside the transport.

What comes back: for a query its reply and LF (a `:DECode?` report is several lines and ends with `# end`); a
binary reply (a screen frame, `:MEMory?`, `:SNAP?`) as an IEEE 488.2 definite-length block, `#<n><length><bytes>`
and LF; for a set nothing (its read-back is not sent); for a problem one line `ERR <what>: <why>`: `refused`
(the gate), `busy` (see 2), `not sent` (no scope, or the link would not send it: a precondition, the model, the
firmware), `failed` (sent, but no proper answer, or the link went down).

`BridgeServer` is the socket side (threads, no Qt); `Bridge` is the app's side (the GUI thread: the client, the
command log, the Device page).
"""
import os
import socket
import threading
import time
from dataclasses import dataclass
from typing import Optional

from PySide6 import QtCore

from scopelink.errors import NotAvailable, PreconditionFailed, ScopeLinkError

from . import typed
from .commandlog import BRIDGE

HOST = "127.0.0.1"                  # the only address it ever listens on
DEFAULT_PORT = 5025                 # the usual SCPI raw-socket port
MAX_LINE = 256                      # characters of one line (the scope itself takes at most 35)
LINE_WAIT = 60.0                    # seconds one line may take, link queue included (a screen picture takes 5.5)
POLL = 0.05                         # seconds between looks at a stop while a line is on its way
BUSY_CLIENT = b"ERR busy: one client at a time, and another one is connected\n"


@dataclass(frozen=True)
class Verdict:
    """judge()'s answer on one line."""
    line: str                       # the line as received, for the log
    kind: Optional[str] = None      # "query" or "set"
    path: Optional[str] = None
    value: Optional[str] = None     # for ScopeClient.query (the text behind `? `) / .set (the value as sent)
    command: Optional[str] = None   # the text the table puts on the wire
    refusal: Optional[str] = None   # why it is not sent; None: it may go to the link


def one_line(text):
    """Text for a reply line: no line breaks, no control characters."""
    return " ".join(str(text).split())


def shown(raw):
    """A received line as the log shows it: ASCII, control characters as `?`, at most 80 characters."""
    text = bytes(raw).decode("ascii", "replace")
    text = "".join(c if " " <= c <= "~" else "?" for c in text).strip()
    return text if len(text) <= 80 else text[:77] + "..."


def _waveform(text):
    """Is this `:FUNCtion <something>` in any case and any abbreviation the firmware takes (FUNC .. FUNCTION)?"""
    head, _, argument = text.strip().partition(" ")
    node = head.lstrip(":").upper()
    return bool(argument.strip()) and not node.endswith("?") and node.startswith("FUNC") and "FUNCTION".startswith(node)


def judge(raw):
    """The verdict on one received line (bytes, without its LF). Nothing here talks to the scope."""
    if not isinstance(raw, (bytes, bytearray)):
        return Verdict(repr(raw), refusal="not a line of bytes")
    raw = bytes(raw).rstrip(b"\r")
    line = shown(raw)
    if len(raw) > MAX_LINE:
        return Verdict(line, refusal=f"a line of more than {MAX_LINE} characters")
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        return Verdict(line, refusal="only ASCII is taken")
    if any(not " " <= c <= "~" for c in text):
        return Verdict(line, refusal="a control character in the line (one command per line, ended by LF)")
    if _waveform(text):
        return Verdict(line, refusal="`:FUNCtion <waveform>` switches the generator's output on; the bridge never sends "
                                     "it, in any spelling (choose the waveform on the Generator page)")
    t = typed.parse(text)
    if t.refusal:
        return Verdict(line, refusal=t.refusal)
    if t.caution:
        return Verdict(line, refusal=f"{t.command} changes what the scope is doing and needs the user's agreement in "
                                     "the app; the bridge never sends it")
    return Verdict(line, t.kind, t.path, t.value, t.command)


def error_line(what, why):
    return f"ERR {what}: {one_line(why)}\n".encode("ascii", "replace")


def reply_bytes(kind, value, error):
    """What the client gets for a command the link has finished with (see the module's docstring)."""
    if error is not None:
        if isinstance(error, (PreconditionFailed, NotAvailable)):          # the link did not send it
            return error_line("not sent", error)
        return error_line("failed", f"{type(error).__name__}: {error}")
    if kind != "query":
        return b""
    if isinstance(value, (bytes, bytearray)):
        length = str(len(value))
        return b"#" + str(len(length)).encode("ascii") + length.encode("ascii") + bytes(value) + b"\n"
    text = "" if value is None else str(value)
    return text.encode("ascii", "replace") + b"\n"


class BridgeServer:
    """The socket side: listens on HOST only, serves one client at a time, one line after the other.

    handle(line) -> reply bytes is called on the client's thread for each line that is not empty (without its LF);
    a line that grows past MAX_LINE is handed over cut there (judge refuses it) and the rest of it is dropped.
    `changed()` is called (on a thread of the server) when a client comes or goes."""

    def __init__(self, handle, port=DEFAULT_PORT, changed=None):
        self.handle = handle
        self.port = port
        self.changed = changed or (lambda: None)
        self.address = None             # (HOST, port) while it listens
        self.peer = None                # the client's (address, port), while one is connected
        self.sessions = 0               # clients served since the start
        self._listener = None
        self._accepting = None
        self._session = None
        self._conn = None
        self._stop = threading.Event()
        self._lock = threading.Lock()

    @property
    def stopping(self):
        return self._stop.is_set()

    def start(self):
        """Listen. Raises OSError when the port cannot be had (in use, not allowed)."""
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if os.name != "nt":                         # (POSIX: a port in TIME_WAIT can be listened on again)
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind((HOST, self.port))
            listener.listen(4)
        except OSError:
            listener.close()
            raise
        listener.settimeout(0.2)
        self._listener = listener
        self.address = listener.getsockname()[:2]
        self.port = self.address[1]
        self._accepting = threading.Thread(target=self._accept_loop, name="scpi-bridge", daemon=True)
        self._accepting.start()

    def _accept_loop(self):
        while not self._stop.is_set():
            try:
                conn, peer = self._listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            if self._stop.is_set() or peer[0] != HOST:       # (bound to the loopback address: nobody else can come)
                conn.close()
                continue
            with self._lock:
                busy = self._session is not None and self._session.is_alive()
            if busy:
                try:
                    conn.sendall(BUSY_CLIENT)
                except OSError:
                    pass
                conn.close()
                continue
            with self._lock:
                self._conn, self.peer = conn, peer[:2]
                self.sessions += 1
                self._session = threading.Thread(target=self._serve, args=(conn,), name="scpi-bridge-client",
                                                 daemon=True)
                self._session.start()
            self.changed()

    def _serve(self, conn):
        conn.settimeout(0.2)
        buffer, dropping = b"", False
        try:
            while not self._stop.is_set():
                try:
                    chunk = conn.recv(4096)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not chunk:
                    break
                buffer += chunk
                while b"\n" in buffer and not self._stop.is_set():
                    line, buffer = buffer.split(b"\n", 1)
                    if dropping:                            # the end of a line that was too long
                        dropping = False
                        continue
                    if line.strip(b" \r") and not self._answer(conn, line):
                        return
                if len(buffer) > MAX_LINE and not dropping:
                    if not self._answer(conn, buffer[:MAX_LINE + 1]):
                        return
                    buffer, dropping = b"", True
                elif dropping:
                    buffer = b""
        finally:
            try:
                conn.close()
            except OSError:
                pass
            with self._lock:
                if self._conn is conn:
                    self._conn, self.peer = None, None
            self.changed()

    def _answer(self, conn, line):
        """Hand the line over and send what comes back; False when the client is gone."""
        reply = self.handle(line)
        if reply and not self._stop.is_set():
            try:
                conn.sendall(reply)
            except OSError:
                return False
        return True

    def stop(self):
        """Stop listening and let the client go. Returns when the threads have ended (a line on its way is given up)."""
        self._stop.set()
        if self._listener is not None:
            try:
                self._listener.close()
            except OSError:
                pass
        with self._lock:
            conn, session = self._conn, self._session
        if conn is not None:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        for thread in (self._accepting, session):
            if thread is not None and thread is not threading.current_thread():
                thread.join(2.0)
        self.address = None


class _Job:
    """One line on its way from the client's thread to the GUI thread and back."""

    def __init__(self, verdict):
        self.verdict = verdict
        self.reply = None
        self.done = threading.Event()

    def finish(self, reply):
        self.reply = reply
        self.done.set()


class Bridge(QtCore.QObject):
    """The app's side of the bridge, in the GUI thread. blocked() -> why the app is in the middle of something, or ""."""
    changed = QtCore.Signal()
    _asked = QtCore.Signal(object)              # a _Job, from the client's thread
    _poked = QtCore.Signal()                    # a client came or went (from a server thread)
    _refused = QtCore.Signal(str, str)          # (line, why) for the command log

    def __init__(self, client, blocked=None, parent=None):
        super().__init__(parent)
        self.client = client
        self.blocked = blocked or (lambda: "")
        self.server = None
        self.port = DEFAULT_PORT                # the port it listens on, or will
        self.error = ""                         # why the last start failed
        self.lines = 0                          # lines received since the start
        self.refused = 0                        # ... of them refused by the gate
        self._asked.connect(self._run)
        self._poked.connect(self.changed)
        self._refused.connect(self._log_refusal)

    @property
    def running(self):
        return self.server is not None

    @property
    def peer(self):
        """The connected client's (address, port), or None."""
        return self.server.peer if self.server is not None else None

    def start(self, port=DEFAULT_PORT):
        """Listen on 127.0.0.1:port (0: any free port). False, with `error` saying why, when it cannot."""
        if isinstance(port, bool) or not isinstance(port, int) or not 0 <= port <= 65535:
            self.error = f"{port!r} is not a port number (1 to 65535)"
            self.changed.emit()
            return False
        if self.server is not None:
            if port in (0, self.port):
                return True
            self.stop()
        server = BridgeServer(self._handle, port, changed=self._poked.emit)
        try:
            server.start()
        except OSError as e:
            self.error = f"cannot listen on {HOST}:{port}: {e.strerror or e}"
            self.changed.emit()
            return False
        self.server, self.port, self.error = server, server.port, ""
        self.lines = self.refused = 0
        self.changed.emit()
        return True

    def stop(self):
        server, self.server = self.server, None
        if server is not None:
            server.stop()
            self.changed.emit()

    def status(self):
        """One line for the Device page."""
        if self.server is None:
            return f"Off. {self.error}" if self.error else "Off."
        peer = self.peer
        who = f"client {peer[0]}:{peer[1]} connected" if peer else "no client connected"
        return f"Listening on {HOST}:{self.port} · {who} · {self.lines} lines, {self.refused} refused"

    # ---- a line (the client's thread) ----

    def _handle(self, raw):
        server = self.server
        self.lines += 1
        verdict = judge(raw)
        if verdict.refusal:
            self.refused += 1
            self._refused.emit(verdict.line, verdict.refusal)
            return error_line("refused", verdict.refusal)
        job = _Job(verdict)
        self._asked.emit(job)
        end = time.perf_counter() + LINE_WAIT
        while not job.done.wait(POLL):
            if server is None or server.stopping:
                return b""
            if time.perf_counter() > end:
                return error_line("failed", f"no answer within {LINE_WAIT:g} s")
        return job.reply

    # ---- the GUI thread ----

    @QtCore.Slot(object)
    def _run(self, job):
        v = job.verdict
        if self.server is None:
            return job.finish(b"")
        if not self.client.connected:
            return job.finish(error_line("not sent", "no scope connected"))
        why = self.blocked()
        if why:
            self.client.log.refuse(v.line, f"busy: {why}", via=BRIDGE)
            return job.finish(error_line("busy", why))

        def done(value, error, seconds):
            job.finish(reply_bytes(v.kind, value, error))
        try:
            if v.kind == "query":
                self.client.query(v.path, done, arg=v.value)
            else:
                self.client.set(v.path, v.value, done)          # never confirmed: a caution command was refused above
        except ScopeLinkError as e:
            self.client.log.refuse(v.line, str(e), via=BRIDGE)
            job.finish(error_line("refused", e))

    @QtCore.Slot(str, str)
    def _log_refusal(self, line, why):
        self.client.log.refuse(line, why, via=BRIDGE)
