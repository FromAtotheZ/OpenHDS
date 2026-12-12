"""The link: one worker thread owns the transport; everything else talks to it through a queue.

Rules it keeps (analysis/desktop_app.md section 5, items 5 to 10):
  - one command in flight, at least `min_gap` (10 ms) after the previous command or reply;
  - the IN pipe is drained before every query, so a stray reply cannot answer the wrong question;
  - a framed reply must announce a length the table expects, else it is drained and dropped;
  - every command has its own timeout; after a timeout: drain, one *IDN? probe, and if that fails
    the link is LOST - all traffic stops, queued requests fail, nothing is retried (close() fails them
    too; a request the caller cancel()ed while it was queued stays cancelled, in both cases);
  - the :DECode? report is read up to its last line, `# end`; a report without one (builds before
    28859066) ends when the scope has been silent for `text_gap`. The multimeter's line (`:DECode? M`,
    builds from 28899978 on) is read the same way, and tells the link the mode as a :MODe? reply does;
  - a setter is sent once, followed (where a query exists) by a read-back, and resolves to it;
  - queued sets to the same setting collapse to the latest value;
  - on connect the identity gate decides what the device is; anything that is not a known model of
    the HDS200 / HDS300 family (scopelink.models: *IDN? and :MODel? must both name it) with a known
    firmware gets nothing at all after the identity queries (state FOREIGN). A patched build from
    29350435 on is then asked once what it has (`:DECode? C`, Identity.caps); an older one is not;
  - what is not for the model the scope is never goes out (models.refusal: a timebase it does not
    have, the generator of a model without one): NotOnThisModel, nothing is sent;
  - preconditions of the table are checked against what the scope last reported (header, trigger
    status, read-backs; asked again when older than `state_max_age`): V/div only on a channel that is
    on, memory depth only while running, :MEMory? only when stopped, :DMM commands only in DMM mode;
  - read_flash() reads the scope's internal flash (`:MEMory? F`, the backup) twice in pieces and compares, only
    where the firmware has it (flash_refusal); nothing else can send that query;
  - every command and reply goes to the log file with a time stamp.

Measured on the scope (2026-12-01): a reply starts about 26 ms after its command (one main-loop
pass), so a query costs 35-48 ms with the drain and the gap. The 50 ms between a setter and its
read-back is about two passes; less than one pass could let the read-back overtake the setter.

Callbacks (listeners, poll callbacks, Future callbacks) run on the worker thread: hand the data
over to your own thread (in Qt: emit a signal) and return quickly.
"""
import collections
import datetime
import enum
import os
import struct
import threading
import time
from concurrent.futures import Future, InvalidStateError
from dataclasses import dataclass
from typing import Optional

from . import models
from .errors import (Cancelled, ConfirmationRequired, FlashError, ForeignDevice, FrameError, LinkClosed, LinkLost,
                     NotAvailable, NotOnThisModel, PreconditionFailed, ReplyTimeout, ScopeLinkError, TransportError)
from .parsers import CAPS_BUILD, Caps, ParseError, parse_caps, parse_decode_report, parse_dmm_line, parse_head
from .table import (FACT_QUERY, FLASH_BUILD, FLASH_CAPS_BUILD, FLASH_PIECE, FLASH_SIZE, PATCH, PATCH_OR_SAFE, QUERY,
                    SET, Reply, build_flash_read, build_query, build_set)
from .transport import UsbTransport

READ_SLICE = 0.05                        # seconds per read while waiting for a reply
TEXT_LIMIT = 5.0                         # a multi-line reply is never read for longer than this
LATE_QUIET = 1.0                         # after a read-back asked more than once: quiet this long, so a late
LATE_LIMIT = 6.0                         # answer to an earlier question is dropped (the held-back ones come at once, right after)
DMM_OFF_MODES = {0: "OSC", 1: "AG"}      # `# dmm off mode=<n>` (fw/meter.c meter_reply) in the words of :MODe?
TEXT_END = (b"\n# end\n", b"\n# end\r\n")   # the last line of a :DECode? report: a whole line, behind another


class LinkState(enum.Enum):
    NEW = "new"                  # made, connect() not called yet
    CONNECTING = "connecting"    # the identity gate is running
    CONNECTED = "connected"      # a known model of the family; see Identity for which, and its firmware
    FOREIGN = "foreign"          # not a known model with a known firmware: nothing more is sent to it
    RESTARTING = "restarting"    # :DECode UPDATE / REBOOT was sent; traffic has stopped
    LOST = "lost"                # the scope stopped answering or left the bus; traffic has stopped
    CLOSED = "closed"


_ENDED = (LinkState.LOST, LinkState.RESTARTING, LinkState.FOREIGN)      # no traffic any more


class Firmware(enum.Enum):
    PATCHED = "patched"          # :DECode? answered `# proto=...`
    SAFE_MODE = "safe mode"      # :DECode? answered `# safe mode...`: the patch is off until power-off
    STOCK = "stock"              # :DECode? got no answer
    UNKNOWN = "unknown"          # not a known model, or an answer nobody expected


@dataclass(frozen=True)
class Identity:
    idn: str                     # the *IDN? reply
    model: str                   # the :MODel? reply ("" when it was not asked)
    firmware: Firmware
    build: Optional[int]         # build= of the :DECode? report
    patch: bool                  # the patch commands may be used (patched, and the build was accepted)
    safe: bool                   # safe mode of an accepted build: :DECode UPDATE / REBOOT and :SNAP? only
    foreign: bool                # not a known model, or a firmware nobody knows: nothing more is sent
    spec: Optional[models.Model] = None     # the model the gate recognised; None when it recognised none
    caps: Optional[Caps] = None  # what the build says it has (`:DECode? C`, asked at connect from CAPS_BUILD on);
    #                              None: not asked (an older build, safe mode, stock) or no such answer came

    @property
    def model_name(self):
        """The internal model name (`HDS2102S_LS`), "" when the model is not known."""
        return self.spec.name if self.spec is not None else ""

    @property
    def display_name(self):
        """The name on the case (`HDS2102S`), "" when the model is not known."""
        return self.spec.display if self.spec is not None else ""


@dataclass(frozen=True)
class Event:
    state: LinkState
    identity: Optional[Identity]
    reason: str


class Poll:
    """Handle of a repeated query; cancel() stops it."""

    def __init__(self, link, command, interval, callback):
        self._link, self.command, self.interval, self.callback = link, command, max(0.0, interval), callback
        self.due = 0.0

    def cancel(self):
        with self._link._cond:
            if self in self._link._polls:
                self._link._polls.remove(self)


class _Job:
    __slots__ = ("command", "future")

    def __init__(self, command):
        self.command, self.future = command, Future()


def _failed(error):
    future = Future()
    future.set_exception(error)
    return future


def _fail_queued(jobs, error):
    """Fail jobs taken off the queue with error() each, but for those the caller cancelled while they waited:
    set_running_or_notify_cancel() tells them apart and, for the others, ends the caller's chance to cancel."""
    for job in jobs:
        if job.future.set_running_or_notify_cancel():
            job.future.set_exception(error())


def flash_refusal(identity):
    """Why the flash of the scope with this Identity cannot be read over USB (`:MEMory? F`), or "" when it can: the
    patch in use (not safe mode, not the stock firmware, an accepted build), and `flash` among the names its
    `:DECode? C` gave (from FLASH_CAPS_BUILD on), or - where it gave none - a build from FLASH_BUILD on."""
    if identity is None:
        return "no scope connected"
    if identity.safe or identity.firmware is Firmware.SAFE_MODE:
        return "the scope is in safe mode (Back held at power-on), where it does not read its flash out"
    if identity.firmware is Firmware.STOCK:
        return "the scope runs OWON's own firmware, not OpenHDS: only OpenHDS reads its flash out"
    if not identity.patch:
        return f"the scope's firmware (build {identity.build}) is not one the app accepted"
    if identity.caps is not None:
        if "flash" in identity.caps.has:
            return ""
        return (f"build {identity.build} does not say it can read its flash out (`:MEMory? F`; builds name it from "
                f"{FLASH_CAPS_BUILD} on)")
    if identity.build is None or identity.build < FLASH_BUILD:
        return f"build {identity.build} has no flash read (`:MEMory? F` came with build {FLASH_BUILD})"
    return ""


def _flash_read(command):
    """Is this the flash read, `:MEMory? F <start> <count>`?"""
    return command.kind == QUERY and command.entry.path == ":MEMory" and (command.arg or "").startswith("F ")


def default_log_path():
    """desktop/logs/scopelink-YYYYMMDD.log"""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, "logs", f"scopelink-{datetime.date.today():%Y%m%d}.log")


class Link:
    """See the package docstring for how to use it.

    transport      a UsbTransport or SimTransport; the link closes it
    listener       called with an Event at every state change (more with subscribe())
    observer       the public way to watch the traffic: called as observer(mark, text) with every line the
                   link writes to its log, as it is written. mark: `>` a command sent, `<` its reply, `~`
                   bytes dropped, `!!` a timeout or other trouble, `--` a state change. The call comes on
                   the thread that wrote the line (nearly always the worker): hand the line to your own
                   thread and return. An observer that raises is ignored
    log_path       the command log (appended to); default desktop/logs/scopelink-<date>.log, which
                   default_log_path() of this module names
    accept_build   build id (or None) -> bool: is this patch build one the caller knows? The default
                   takes any firmware that reports a build=
    min_gap        seconds between commands (10 ms is the least the scope is known to take)
    time_scale     multiplies every timeout and settle time of the table; below 1 only for the simulator
    text_gap       seconds of silence that end a :DECode? report which has no `# end` line (older builds)
    set_settle     least time between a setter and its read-back (one main-loop pass is about 26 ms)
    drain_quiet    how long the IN pipe must stay empty for the drain before a query
    state_max_age  seconds for which a reported state (channel on, stopped, mode) counts for a precondition
                   before the link asks again; a key pressed on the scope goes unnoticed for that long
    """

    def __init__(self, transport, *, listener=None, observer=None, log_path=None, accept_build=None, min_gap=0.010,
                 time_scale=1.0, text_gap=0.3, set_settle=0.05, drain_quiet=0.005, state_max_age=1.0):
        if isinstance(transport, UsbTransport) and (min_gap < 0.010 or time_scale < 1.0 or set_settle < 0.03):
            raise ValueError("on the real scope: min_gap >= 10 ms, time_scale >= 1 and set_settle >= 30 ms")
        self._transport = transport
        self._accept_build = accept_build or (lambda build: build is not None)
        self._min_gap, self._scale, self._text_gap = min_gap, time_scale, text_gap
        self._set_settle, self._drain_quiet, self._state_max_age = set_settle, drain_quiet, state_max_age
        self._facts = {}                         # fact (table.FACT_QUERY) -> (value, when the scope said so)
        self._cond = threading.Condition()
        self._queue = collections.deque()
        self._pending = {}                       # merge key -> queued set job
        self._polls = []
        self._paused = False
        self._listeners = [listener] if listener else []
        self._observer = observer
        self._state = LinkState.NEW
        self._identity = None
        self._ready = None
        self._thread = None
        self._closed = False
        self._closing = threading.Event()
        self._transport_closed = False
        self._last_io = 0.0
        self._log_lock = threading.Lock()
        log_path = log_path or default_log_path()
        os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
        self._log_file = open(log_path, "a", encoding="utf-8", buffering=1)

    # ---- the public side (any thread) ----

    @property
    def state(self):
        return self._state

    @property
    def identity(self):
        return self._identity

    @property
    def ready(self):
        """The Future connect() returned (None before connect())."""
        return self._ready

    @property
    def polling_paused(self):
        return self._paused

    def subscribe(self, listener):
        """Add a state listener; returns a function that removes it again."""
        with self._cond:
            self._listeners.append(listener)

        def unsubscribe():
            with self._cond:
                if listener in self._listeners:
                    self._listeners.remove(listener)
        return unsubscribe

    def connect(self):
        """Start the worker and run the identity gate. Returns a Future of the Identity."""
        with self._cond:
            if self._ready is not None:
                return self._ready
            self._ready = Future()
            if self._closed:
                self._ready.set_exception(LinkClosed("the link was closed"))
                return self._ready
            self._state = LinkState.CONNECTING
            self._thread = threading.Thread(target=self._worker, name="scopelink", daemon=True)
        self._emit(LinkState.CONNECTING, "")
        self._thread.start()
        return self._ready

    def query(self, path, arg=None):
        """Ask for a value. The Future gives the reply: text for a line or report, bytes for a frame.
        arg: the text of the one query that carries one (`query(":DECode", "M")` sends `:DECode? M`)."""
        return self._submit(build_query(path, arg))

    def set(self, path, value=None, *, confirmed=False):
        """Change a setting or trigger an action. The Future gives the read-back (None where the
        node has no query). Caution commands need confirmed=True, after the user has agreed."""
        command = build_set(path, value)
        if command.caution and not confirmed:
            raise ConfirmationRequired(f"{command} needs a confirmation from the user (confirmed=True)")
        return self._submit(command)

    def poll(self, path, interval, callback, arg=None):
        """Query `path` every `interval` seconds while the link is idle; callback(path, value, error).
        arg: as for query()."""
        poll = Poll(self, build_query(path, arg), interval, callback)
        with self._cond:
            self._polls.append(poll)
            self._cond.notify_all()
        return poll

    def read_flash(self, progress=None, cancel=None):
        """The scope's whole internal flash (FLASH_SIZE bytes: OWON's bootloader, the program, the settings, the factory
        calibration), read twice with `:MEMory? F` in pieces of FLASH_PIECE and compared. Only reads, in any mode.
        Returns a Future of the bytes.

        It fails, and asks nothing more, with NotAvailable where the firmware has no flash read (flash_refusal; then
        nothing at all is sent), FlashError when a piece comes back short (the length 0: refused), the two reads
        differ or the flash reads blank (all 0xFF or all 0x00), Cancelled when `cancel` (a threading.Event) was set,
        and with the link's own errors (LinkLost, FrameError, ReplyTimeout, ...). cancel() of the Future stops it as
        well. Either way the piece on its way is let finish and no other one is asked.
        progress(done, total): after each piece, on the worker thread; total is twice the pieces of the flash."""
        with self._cond:
            error = self._refusal()
            ident = self._identity
        if error is None and ident is None:
            error = LinkLost("not connected yet")
        if error is None and flash_refusal(ident):
            error = NotAvailable(f"the flash is not read: {flash_refusal(ident)}")
        if error is not None:
            return _failed(error)
        outer = Future()
        pieces = FLASH_SIZE // FLASH_PIECE
        total = 2 * pieces
        reads = (bytearray(), bytearray())

        def finish(value=None, error=None):
            try:
                if error is None:
                    outer.set_result(value)
                else:
                    outer.set_exception(error)
            except InvalidStateError:                                # it was cancelled meanwhile
                pass

        def ask(k):
            if outer.done():                                         # cancel() of the Future
                return
            if cancel is not None and cancel.is_set():
                self._log("--", f"flash read cancelled after {k} of {total} pieces")
                return finish(error=Cancelled(f"cancelled after {k} of {total} pieces"))
            start = (k % pieces) * FLASH_PIECE
            self._submit(build_flash_read(start, FLASH_PIECE)).add_done_callback(lambda f: got(k, start, f))

        def got(k, start, future):
            error = future.exception()
            if error is not None:
                return finish(error=error)
            piece = future.result()
            if len(piece) != FLASH_PIECE:
                return finish(error=FlashError(
                    f"at byte {start}: {len(piece)} bytes instead of {FLASH_PIECE}. This build does not know `:MEMory? F` "
                    f"(it came with build {FLASH_BUILD}), or it is in safe mode"))
            reads[k // pieces].extend(piece)
            if progress is not None:
                try:
                    progress(k + 1, total)
                except Exception as e:                               # a GUI bug must not stop the read
                    self._log("!!", f"flash read progress callback failed: {e!r}")
            if k + 1 < total:
                return ask(k + 1)
            first, second = bytes(reads[0]), bytes(reads[1])
            if first != second:
                at = next(i for i in range(FLASH_SIZE) if first[i] != second[i])
                return finish(error=FlashError(f"the two reads differ (first at byte {at:#x}): nothing to keep, try "
                                               "again"))
            if first.count(0xFF) == FLASH_SIZE or first.count(0) == FLASH_SIZE:
                return finish(error=FlashError("the flash reads blank: nothing to keep"))
            finish(first)
        ask(0)
        return outer

    def pause_polling(self):
        with self._cond:
            self._paused = True

    def resume_polling(self):
        with self._cond:
            self._paused = False
            self._cond.notify_all()

    def close(self):
        """Stop the worker, fail what is queued and release the device."""
        with self._cond:
            if self._closed:
                return
            self._closed = True
            self._state = LinkState.CLOSED
            jobs = self._take_queue()
            self._cond.notify_all()
        self._closing.set()
        _fail_queued(jobs, lambda: LinkClosed("the link was closed"))
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(15.0)
        self._close_transport()
        self._emit(LinkState.CLOSED, "closed by the caller")
        with self._log_lock:
            self._log_file.close()

    # ---- queue ----

    def _refusal(self):
        if self._closed:
            return LinkClosed("the link was closed")
        if self._state is LinkState.LOST:
            return LinkLost("the scope is not answering; connect again")
        if self._state is LinkState.RESTARTING:
            return LinkLost("the scope is restarting; connect again when it is back")
        if self._state is LinkState.FOREIGN:
            return ForeignDevice("the device is not a known model of the HDS200 / HDS300 family; nothing is sent to it")
        return None

    def _submit(self, command):
        with self._cond:
            error = self._refusal()
            if error:
                return _failed(error)
            ident = self._identity                       # known: refuse at once what is not for this model
            why = models.refusal(ident.spec, command) if ident is not None and not ident.foreign else ""
            if why:
                return _failed(NotOnThisModel(why))
            key = command.merge_key
            job = self._pending.get(key) if key is not None else None
            if job is not None:                  # still queued: the newer value takes its place
                job.command = command
                return job.future
            job = _Job(command)
            self._queue.append(job)
            if key is not None:
                self._pending[key] = job
            self._cond.notify_all()
            return job.future

    def _take_queue(self):
        jobs = list(self._queue)
        self._queue.clear()
        self._pending.clear()
        return jobs

    def _next(self):
        """The next job, or a poll that is due, or None when the worker should end."""
        with self._cond:
            while True:
                if self._closed or self._state in _ENDED:
                    return None
                if self._queue:
                    job = self._queue.popleft()
                    key = job.command.merge_key
                    if key is not None and self._pending.get(key) is job:
                        del self._pending[key]
                    return job
                wait = None
                if self._polls and not self._paused:
                    now = time.perf_counter()
                    poll = min(self._polls, key=lambda p: p.due)
                    if poll.due <= now:
                        poll.due = now + poll.interval
                        return poll
                    wait = poll.due - now
                self._cond.wait(wait)

    # ---- the worker thread ----

    def _worker(self):
        try:
            if self._identify():
                while True:
                    item = self._next()
                    if item is None:
                        break
                    if isinstance(item, _Job) and not item.future.set_running_or_notify_cancel():
                        continue                                     # the caller cancelled it while it was queued
                    try:
                        value, error = self._attempt(item.command)
                    except BaseException as e:                       # a bug below: the caller must not wait for ever
                        if isinstance(item, _Job):
                            item.future.set_exception(LinkLost(f"internal error: {e!r}"))
                        raise
                    if isinstance(item, Poll):
                        try:
                            item.callback(item.command.entry.path, value, error)
                        except Exception as e:                       # a GUI bug must not stop the link
                            self._log("!!", f"poll callback failed: {e!r}")
                    elif error is not None:
                        item.future.set_exception(error)
                    else:
                        item.future.set_result(value)
        except BaseException as e:                                   # a bug here: stop, never go on blind
            self._log("!!", f"worker failed: {e!r}")
            self._stop_traffic(LinkState.LOST, f"internal error: {e!r}")
            if self._ready is not None and not self._ready.done():
                self._ready.set_exception(LinkLost(f"internal error: {e!r}"))
        finally:
            self._close_transport()

    def _attempt(self, command):
        """Run one command with all the error handling. Returns (value, error)."""
        try:
            self._permit(command)
            self._require(command)
            return self._perform(command), None
        except ReplyTimeout as e:
            return None, (e if self._recover() else LinkLost(f"{e}; the scope does not answer *IDN? either"))
        except FrameError as e:
            try:                                                     # drop whatever else belongs to that frame
                self._drain(max(self._drain_quiet, 0.1 * self._scale), command.entry.timeout * self._scale)
            except TransportError as gone:
                self._stop_traffic(LinkState.LOST, str(gone))
                return None, LinkLost(str(gone))
            return None, e
        except TransportError as e:
            self._stop_traffic(LinkState.LOST, str(e))
            return None, LinkLost(str(e))
        except ScopeLinkError as e:                                  # NotAvailable, PreconditionFailed, GateError, ...
            return None, e

    def _permit(self, command):
        ident = self._identity
        why = models.refusal(ident.spec, command)                    # the model's own limits first
        if why:
            raise NotOnThisModel(why)
        need = command.needs
        if (need == PATCH and not ident.patch) or (need == PATCH_OR_SAFE and not (ident.patch or ident.safe)):
            raise NotAvailable(f"{command} needs the patched firmware with an accepted build; this is "
                               f"{ident.firmware.value}, build {ident.build}")
        if _flash_read(command) and flash_refusal(ident):
            raise NotAvailable(f"{command} not sent: {flash_refusal(ident)}")

    def _require(self, command):
        """The table's preconditions, judged by what the scope last said; asked again when that is old."""
        for fact, wanted in command.requires:
            known = self._facts.get(fact)
            if known is None or time.perf_counter() - known[1] > self._state_max_age:
                self._exchange(build_query(FACT_QUERY[fact]))        # a plain query; _learn() keeps the answer
                known = self._facts.get(fact)
            if known is None:
                raise PreconditionFailed(f"{command} not sent: the scope did not say whether {fact} is {wanted}")
            value = known[0]
            if (value != "STOP") if wanted == "not STOP" else (value == wanted):
                continue
            if fact in ("CH1", "CH2"):
                why = f"{fact} is {value}; V/div can only be set on a channel that is on"
            elif wanted == "STOP":
                why = f"the scope is not stopped (status {value}); there are samples only for a stopped capture"
            elif wanted == "not STOP":
                why = "the scope is stopped; this can only be changed while it runs"
            else:
                why = f"the scope is in mode {value}; this needs :MODe {wanted}"
            raise PreconditionFailed(f"{command} not sent: {why}")

    def _learn(self, path, value, arg=None):
        """Keep what a reply says about the facts the preconditions need."""
        if path == ":DECode":
            if arg != "M":                                           # (the report says nothing about them)
                return
            try:                                                     # the multimeter's line names the mode by being one
                line = parse_dmm_line(value)
            except ParseError:
                return
            mode = "DMM" if line.on else DMM_OFF_MODES.get(line.mode)
            if mode is None:
                return
            said = {"mode": mode}
        elif path == ":DATa:WAVe:SCReen:HEAD":
            try:
                head = parse_head(value)
            except ParseError as e:
                self._log("~", f"header not understood: {e}")
                return
            said = {"CH1": "ON" if head.channels[0].display else "OFF",
                    "CH2": "ON" if head.channels[1].display else "OFF", "run": head.run_status}
        elif path in (":CH1:DISPlay", ":CH2:DISPlay"):
            said = {path[1:4]: value.strip()}
        elif path in (":TRIGger:STATus", ":RUNNing"):
            said = {"run": value.strip()}
        elif path == ":MODe":
            said = {"mode": value.strip()}
        else:
            return
        now = time.perf_counter()
        for fact, text in said.items():
            self._facts[fact] = (text, now)

    def _perform(self, command):
        if command.kind == QUERY:
            return self._exchange(command)
        entry = command.entry
        self._exchange(command)
        if not entry.requires:                                       # it may have changed what we knew
            self._facts.clear()                                      # (its own read-back teaches again)
        if command.final:                                            # the scope leaves the bus: ask nothing more
            self._stop_traffic(LinkState.RESTARTING, f"{command} was sent; the scope restarts")
            return None
        self._sleep(max(entry.settle, self._set_settle) * self._scale)
        if entry.stray_reply:
            self._drain(self._drain_quiet)
        if not (entry.readback and entry.can_query):
            return None
        readback = build_query(entry.path)
        deadline, asked = time.perf_counter() + entry.readback_wait * self._scale, 0
        while True:                                                  # (a scope deaf after the set: ask again, readback_wait)
            asked += 1
            try:
                value = self._exchange(readback)
            except ReplyTimeout:
                if time.perf_counter() < deadline:
                    continue
                more = f" ({asked} times in {entry.readback_wait:g} s)" if asked > 1 else ""
                raise ReplyTimeout(f"{command} was sent once; no answer to the read-back {readback}{more}",
                                   sent=True) from None
            if asked > 1:                                            # an earlier question may be answered late: not
                self._drain(max(self._drain_quiet, LATE_QUIET * self._scale), LATE_LIMIT * self._scale)   # a reply
            return value

    def _recover(self):
        """After a timeout: drain, then one *IDN? probe. False = the link is lost."""
        try:
            self._drain(max(self._drain_quiet, 0.1 * self._scale), 5.0 * self._scale)
            self._exchange(build_query("*IDN"))
            self._log("--", "the probe was answered; the link stays up")
            return True
        except (ReplyTimeout, FrameError):
            reason = "no answer to a command, and none to the *IDN? probe after it"
        except TransportError as e:
            reason = str(e)
        self._stop_traffic(LinkState.LOST, reason)
        return False

    def _stop_traffic(self, state, reason, error=LinkLost):
        with self._cond:
            if self._closed or self._state in _ENDED:
                return
            self._state = state
            jobs = self._take_queue()
            self._cond.notify_all()
        _fail_queued(jobs, lambda: error(reason))
        self._close_transport()
        self._emit(state, reason)

    def _close_transport(self):
        with self._cond:
            if self._transport_closed:
                return
            self._transport_closed = True
        try:
            self._transport.close()
        except Exception as e:
            self._log("!!", f"closing the transport failed: {e!r}")

    # ---- identity gate ----

    def _identify(self):
        try:
            ident = self._identity_gate()
        except (ReplyTimeout, FrameError):
            error = LinkLost("no answer to *IDN?: scope off, not in PC-connection mode, or not this device")
        except TransportError as e:
            error = LinkLost(str(e))
        except (LinkLost, LinkClosed) as e:
            error = e
        else:
            with self._cond:
                if self._closed:
                    self._ready.set_exception(LinkClosed("the link was closed"))
                    return False
                self._identity = ident
                if not ident.foreign:
                    self._state = LinkState.CONNECTED
            what = (f"{ident.idn}; {ident.model or 'model not asked'}; {ident.firmware.value} firmware, "
                    f"build {ident.build}, patch commands {'on' if ident.patch else 'off'}")
            if ident.foreign:                                        # its command tree is unknown: stop here
                self._stop_traffic(LinkState.FOREIGN, f"not a known model of the HDS200 / HDS300 family, nothing more "
                                                      f"is sent to it: {what}", ForeignDevice)
                self._ready.set_result(ident)
                return False
            self._emit(self._state, what)
            self._ready.set_result(ident)
            return True
        self._stop_traffic(LinkState.LOST, str(error))
        self._ready.set_exception(error)
        return False

    def _identity_gate(self):
        idn_query = build_query("*IDN")
        try:
            idn = self._exchange(idn_query)
        except ReplyTimeout:                                         # the same rule as everywhere: one probe
            self._drain(max(self._drain_quiet, 0.1 * self._scale), 5.0 * self._scale)
            idn = self._exchange(idn_query)
        fields = [f.strip() for f in idn.split(",")]
        if len(fields) < 2 or fields[1] not in models.BY_DISPLAY:    # not a name on the case of a known model
            return Identity(idn, "", Firmware.UNKNOWN, None, False, False, True)
        model = self._ask_or_probe(build_query(":MODel"))
        spec = models.identify(fields[1], model)                     # both must name the same known model
        if spec is None:
            return Identity(idn, model or "", Firmware.UNKNOWN, None, False, False, True)
        report = self._ask_or_probe(build_query(":DECode"))          # an unknown node is harmless on stock firmware
        if report is None:
            return Identity(idn, model, Firmware.STOCK, None, False, False, False, spec)
        try:
            parsed = parse_decode_report(report)
        except ParseError:
            return Identity(idn, model, Firmware.UNKNOWN, None, False, False, True)
        accepted = bool(self._accept_build(parsed.build))
        if parsed.safe_mode:
            return Identity(idn, model, Firmware.SAFE_MODE, parsed.build, False, accepted, False, spec)
        caps = None                                                  # what the build has, by its own words: asked once,
        if accepted and parsed.build is not None and parsed.build >= CAPS_BUILD:     # and only where it can answer
            reply = self._ask_or_probe(build_query(":DECode", "C"))
            try:
                caps = parse_caps(reply) if reply is not None else None
            except ParseError:
                caps = None
        return Identity(idn, model, Firmware.PATCHED, parsed.build, accepted, False, False, spec, caps)

    def _ask_or_probe(self, command):
        """The reply, or None when there was none but the scope still answers *IDN?."""
        try:
            return self._exchange(command)
        except ReplyTimeout as e:
            if not self._recover():
                raise LinkLost(f"{e}; the scope does not answer *IDN? either") from None
            return None

    # ---- one command on the wire ----

    def _exchange(self, command):
        entry = command.entry
        if command.kind == QUERY:
            self._drain(self._drain_quiet)
        while True:                                                  # the gap, measured with a fine clock
            wait = self._min_gap - (time.perf_counter() - self._last_io)
            if wait <= 0:
                break
            self._sleep(wait)
        self._log(">", str(command))
        self._transport.write(command)                               # the gate is inside
        self._last_io = time.perf_counter()
        if command.kind == SET:
            return None
        timeout = entry.timeout * self._scale
        try:
            if entry.reply is Reply.LINE:
                value = self._read_line(timeout)
            elif entry.reply is Reply.FRAMED:
                value = self._read_frame(entry, timeout)
            else:
                value = self._read_text(timeout)
        except ReplyTimeout as e:
            self._log("!!", f"timeout after {timeout:g} s: {command}: {e}")
            raise ReplyTimeout(f"no complete reply to {command} within {timeout:g} s ({e})") from None
        except FrameError as e:
            self._log("!!", f"{command}: {e}")
            raise
        finally:
            self._last_io = time.perf_counter()
        if isinstance(value, bytes):
            self._log("<", f"[{len(value)} bytes] {value[:16].hex(' ')}")
        else:
            self._log("<", value.replace("\n", " | ")[:300])
        self._learn(entry.path, value, command.arg)
        return value

    def _sleep(self, seconds):
        if seconds <= 0:
            return
        if seconds <= 0.05:
            time.sleep(seconds)                                      # precise; lock waits are coarse on Windows
        elif self._closing.wait(seconds):
            raise LinkClosed("the link was closed")

    def _drain(self, quiet, limit=1.0):
        dropped = self._transport.drain(quiet, limit)
        if dropped:
            self._log("~", f"dropped {len(dropped)} stray bytes from the IN pipe: {dropped[:24]!r}")
            self._last_io = time.perf_counter()
        return dropped

    def _read(self, deadline, size=8192):
        """One read of at most READ_SLICE. Past the deadline it still looks once at what has already
        arrived, so a stalled PC thread does not turn a reply that is waiting into a timeout."""
        if self._closing.is_set():
            raise LinkClosed("the link was closed")
        left = deadline - time.perf_counter()
        chunk = self._transport.read(max(0.0, min(left, READ_SLICE)), size)
        if not chunk and left <= 0:
            raise ReplyTimeout("nothing more arrived")
        return chunk

    def _read_line(self, timeout):
        deadline = time.perf_counter() + timeout
        data = bytearray()
        while b"\n" not in data:
            data += self._read(deadline)
        line, _, extra = bytes(data).partition(b"\n")
        if extra:
            self._log("~", f"dropped {len(extra)} bytes after the reply line: {extra[:24]!r}")
        return line.decode("ascii", "replace").rstrip("\r")

    def _read_frame(self, entry, timeout):
        deadline = time.perf_counter() + timeout
        data = bytearray()
        while len(data) < 4:
            data += self._read(deadline)
        length = struct.unpack_from("<I", data)[0]
        if not (length in entry.lengths if entry.lengths else 0 < length <= entry.max_len):
            expected = "/".join(map(str, entry.lengths)) if entry.lengths else f"1..{entry.max_len}"
            raise FrameError(f"frame announces {length} bytes, expected {expected}")
        while len(data) < 4 + length:
            data += self._read(deadline, 4 + length - len(data))     # exact size: the read ends when it is full
        if len(data) > 4 + length:
            raise FrameError(f"{len(data) - 4 - length} bytes more than the {length} announced")
        return bytes(data[4:])

    def _read_text(self, timeout):
        """A reply of several lines with no length: everything up to and with the line `# end`. A
        report without that line (older builds) is everything until the scope is quiet for text_gap."""
        deadline = time.perf_counter() + timeout
        data = bytearray()
        while not data:
            data += self._read(deadline)
        end = time.perf_counter() + TEXT_LIMIT
        searched = 0
        while True:
            found = [k + len(mark) for mark in TEXT_END for k in (data.find(mark, searched),) if k >= 0]
            if found:
                cut = min(found)
                if len(data) > cut:
                    self._log("~", f"dropped {len(data) - cut} bytes after the end of the report: "
                                   f"{bytes(data[cut:cut + 24])!r}")
                    del data[cut:]
                break
            searched = max(0, len(data) - 8)                         # the end line may be arriving in pieces
            if time.perf_counter() >= end:
                break
            if self._closing.is_set():
                raise LinkClosed("the link was closed")
            chunk = self._transport.read(self._text_gap)
            if not chunk:
                break
            data += chunk
        return data.decode("ascii", "replace").replace("\r\n", "\n").rstrip()

    # ---- log and events ----

    def _log(self, mark, text):
        stamp = datetime.datetime.now().isoformat(timespec="milliseconds")
        with self._log_lock:
            if not self._log_file.closed:
                self._log_file.write(f"{stamp} {mark} {text}\n")
        if self._observer is not None:                               # outside the lock
            try:
                self._observer(mark, text)
            except Exception:                                        # a GUI bug must not stop the link
                pass

    def _emit(self, state, reason):
        self._log("--", f"{state.value}{': ' + reason if reason else ''}")
        event = Event(state, self._identity, reason)
        with self._cond:
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener(event)
            except Exception as e:
                self._log("!!", f"listener failed: {e!r}")
