"""The Bench controller: ties the link side (client, live poller, capture loop) and the data side
(history, decode, hunt, session log, statistics, session file) to the views. It also owns the
controllers of the other screens (Remote, Device, the firmware update, Themes) and settles who may use the
link when: the live view runs unless somebody holds it (`hold_live`), Remote and the update stay
off while the capture loop runs, the local SCPI bridge (off unless switched on) waits while anything
that takes more than one command runs, and the connection policy decides when the scope is looked for.

Rules it keeps:
  - it writes to the scope only from the handlers of user actions (the `*_clicked` / `*_chosen`
    methods): through ScopeState.request for a setting, through the capture loop for a run of
    captures, through Remote for a key, through Device for a typed command or a restart, through
    the Updater for an update, through Themes for the colours of the scope's own screen; and what a
    program on this PC sends through the SCPI bridge, once the user switched it on. Connecting,
    watching, browsing and opening sessions only ask or send nothing;
  - what the capture loop holds changed is on show while it runs (status line, under Sweep), and
    what a lost link left changed is said and logged, never repaired behind the user's back;
  - a window length is a setting like any other (WindowChoice: ScopeState.request, or the loop
    between two shots), and a recording is a run of the loop that the user started (RecorderBench);
  - everything on show is what the scope reported (ScopeState) or what was captured.
"""
import collections
import datetime
import os
import time

import numpy as np
from PySide6 import QtCore, QtWidgets

from scopelink import table as command_table
from scopelink.errors import ScopeLinkError

from . import instmode, measure, readings, rows, safety, session, theme, units, window
from .analyser import Analyser
from .analysis import analyse
from .benchfiles import BenchFiles
from .benchpanels import InstrumentPanels
from .benchscreens import OtherScreens, alive
from .benchthemes import ThemePage
from .bridge import HOST as bridge_host, Bridge
from .captureloop import READING, WAITING, CaptureLoop
from .connection import MANUAL, ConnectionPolicy
from .device import Device
from .decoding import DecoderSettings
from .history import History
from .hunt import Hunt
from .live import LivePoller
from .rdmbench import RdmBench
from .recorderbench import RecorderBench
from .scopelog import ScopeLog
from .remote import Remote
from .scopestate import STATUS_WORDS, ScopeState
from .sessionlog import SessionLog
from .spectrumbench import SpectrumBench
from .stats import SessionStats
from .views.historybar import Mark
from .views.shell import MainWindow
from .windowchoice import WindowChoice

QUIET = (":DATa:WAVe:SCReen:HEAD", ":DATa:WAVe:SCReen:CH1", ":DATa:WAVe:SCReen:CH2", ":TRIGger:STATus", "*IDN", ":MODel")
LIVE_HINT = ("Live shows the scope's own screen trace, too coarse to decode. Bytes, history and limit checks come "
             "from {depth}-sample captures:")


class Bench(OtherScreens, InstrumentPanels, ThemePage, BenchFiles, QtCore.QObject):
    def __init__(self, client, window=None, sessions_dir=None, history_limit=2000, auto_look=True, parent=None):
        super().__init__(parent)
        self.client = client
        self.state = ScopeState(client, self)
        self.decoder = DecoderSettings()
        self.hunt = Hunt()
        self.log = SessionLog()
        self.stats = SessionStats()
        self.history = History(history_limit)
        self.live = LivePoller(client, self)
        self.loop = CaptureLoop(client, self.state, self)
        self.windows = WindowChoice(self.state, self.loop, self)
        self.analyser = Analyser(self)
        self.connection = ConnectionPolicy(can_look=client.simulated or not safety.real_forbidden(), auto=auto_look)
        self.window = window or MainWindow(self.state, self.decoder, self.hunt.settings)
        self.view = self.window.bench
        self.compact = self.window.compact
        self.sessions_dir = sessions_dir or session.DEFAULT_DIR
        self.mode = "live"
        self.selected = None                    # index of the packet on show in the current capture
        self.session_name = session.default_name()
        self.session_started = datetime.datetime.now()
        self.session_path = ""
        self.stopped_since = None
        self.last_seen = None
        self.notice = ""                        # a passing message for the hint line
        self._notice_until = 0.0
        self._frame = None
        self._levels = collections.deque(maxlen=20)
        self._analyses = collections.OrderedDict()
        self._last_exchange = ""
        self._chosen_entry = None
        self._chosen_stat = None
        self._dirty = set()
        self._last_capture_at = 0.0
        self._decoder_tag = 0                   # goes up when the decoder settings change
        self._drop_after = None                 # the hunt stopped the loop at this capture: later ones are not kept
        self._live_holds = set()                # who wants the live view quiet right now (a screen picture, ...)
        self._disconnect_after_loop = False
        self._closed = False
        self._tab_before = None                 # the tab that gave way to the list of saved sessions
        self._showing = None                    # what show_current last laid out: live, loop or offline
        # what needs a person: replaced in tests and by the screenshot script
        self.confirm = self._confirm
        self.ask_text = self._ask_text
        self.ask_open = self._ask_open
        self.ask_save = self._ask_save
        self.ask_folder = self._ask_folder
        self.beep = QtWidgets.QApplication.beep
        # the other screens: Remote (a page), Device and the firmware update (dialogs)
        self.remote = Remote(client, confirm=lambda title, text: self.confirm(title, text),
                             hold=lambda: self.hold_live("remote"), release=lambda: self.release_live("remote"),
                             blocked=self._remote_blocked, parent=self)
        self.bridge = Bridge(client, blocked=self._bridge_blocked, parent=self)     # the local SCPI bridge, off
        self.bridge.changed.connect(self.refresh_chrome)
        self.device = Device(self)
        self.rdm = RdmBench(self)
        self.recording = RecorderBench(self)
        self.scopelog = ScopeLog(self)
        self.spectrum = SpectrumBench(self)
        self.updater = None
        self.update_dialog = None
        self.update_timing = None               # an updater.Timing other than the real one (tests, screenshots)
        self.update_log_dir = None              # where an update writes its log; None: desktop/logs
        self.default_package = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                                            "fw", "build", "usb", "Scope.upp")
        self._drives = None
        self._remote_note = ("", 0.0)
        self._panels_setup()                    # the Multimeter and the Generator page (benchpanels)
        self._themes_setup()                    # the Themes page (benchthemes)
        self._connect()
        self._tick = QtCore.QTimer(self)
        self._tick.setInterval(200)
        self._tick.timeout.connect(self._on_tick)
        self._tick.start()
        self.view.settings.set_mode_defaults("live")
        self.view.results.sessions.set_sessions(session.saved_sessions(self.sessions_dir))
        self._link_changed(client.state, client.reason)

    def _connect(self):
        v, c = self.view, self.client
        c.stateChanged.connect(self._link_changed)
        c.replied.connect(self._replied)
        self.live.frame.connect(self._live_frame)
        self.live.problem.connect(self.say)
        self.loop.captured.connect(self._captured)
        self.analyser.analysed.connect(self._analysed)
        self.analyser.failed.connect(lambda capture, why: self.say(f"Capture {capture.number} could not be decoded: {why}"))
        self.loop.headRead.connect(self._loop_head)
        self.loop.finished.connect(self._loop_finished)
        self.loop.changesChanged.connect(self._loop_changes)
        self.loop.problem.connect(self.say)
        self.loop.phaseChanged.connect(lambda _: self.refresh_chrome())
        self.history.listeners.append(self._history_changed)
        self.state.changed.connect(self._state_changed)
        self.state.settingChanged.connect(lambda _: self.refresh_chrome())
        t = v.toolbar
        t.runClicked.connect(self.run_clicked)
        t.singleClicked.connect(self.single_clicked)
        t.modeChosen.connect(self.mode_chosen)
        t.huntClicked.connect(self.hunt_clicked)
        t.logClicked.connect(self.log_clicked)
        t.autosetClicked.connect(self.autoset_clicked)
        t.exportClicked.connect(self.export_clicked)
        v.hint.linkClicked.connect(self._hint_link_clicked)
        v.history.olderClicked.connect(self.history.older)
        v.history.newerClicked.connect(self.history.newer)
        v.history.pinClicked.connect(self.pin_clicked)
        v.history.labelClicked.connect(self.label_clicked)
        v.history.captureChosen.connect(self.capture_chosen)
        v.plot.packetPicked.connect(lambda index: self.packet_chosen(index, zoom=False))
        for block in (v.plot, self.compact.plot):
            block.panStarted.connect(self.plot_taken)
            block.edgePulled.connect(lambda direction, block=block: self.plot_step(direction, block))
            block.stepAsked.connect(self.plot_step)
        r = v.results
        r.tabChosen.connect(self.tab_chosen)
        r.packets.packetChosen.connect(lambda index: self.packet_chosen(index, zoom=True))
        r.log.entryChosen.connect(self.log_entry_chosen)
        r.log.filterChanged.connect(self.refresh_log)
        r.log.exportAsked.connect(self.export_log)
        r.stats.captureAsked.connect(self.stat_chosen)
        r.stats.resetAsked.connect(self.reset_stats)
        r.stats.exportAsked.connect(self.export_stats)
        r.sessions.openAsked.connect(self.open_session)
        v.settings.decoderChanged.connect(self._decoder_changed)
        v.settings.windowChosen.connect(self.window_chosen)
        self.windows.changed.connect(self._show_window)
        self.windows.said.connect(self.say)
        r.slots.slotChosen.connect(self.slot_chosen)
        v.notice.lookAsked.connect(self.look_now)
        v.notice.openAsked.connect(self.open_session_dialog)
        self.compact.runClicked.connect(self.run_clicked)
        self.compact.plot.packetPicked.connect(lambda index: self.packet_chosen(index, zoom=False))
        self.window.closing.connect(self.shutdown)
        self.window.pageShown.connect(self._page_shown)
        self.window.deviceAsked.connect(self.device.show)
        rv = self.window.remote
        rv.refreshAsked.connect(self.remote.refresh)
        rv.keyAsked.connect(self.remote.press)
        rv.autoRefreshChanged.connect(lambda on: setattr(self.remote, "auto_refresh", on))
        rv.saveAsked.connect(self.save_screen)
        self.remote.changed.connect(self._show_remote)
        self.remote.said.connect(self._remote_said)

    # ---- the link ----

    @property
    def online(self):
        return self.client.connected

    @alive
    def _link_changed(self, state, reason):
        self.connection.link_changed(state)
        if state == "connected":
            self.last_seen = datetime.datetime.now()
            self._start_live()
            if self.mode == "live":
                self.view.settings.set_mode_defaults("live")
        else:
            self.live.stop()
            self.state.forget()
            self.windows.forget()
            self._frame = None
            self._levels.clear()
            if self.last_seen is not None and state == "lost":
                self.log.add_event("link lost", "SIM" if self.client.simulated else "USB", reason[:80])
                self._dirty.add("log")
        self.view.toolbar.set_scope(self.online)
        self.view.settings.set_offline(not self.online)
        if not self.online and self.history.kept and self.mode == "live":
            self._set_mode("loop")
        self.show_current()
        self.refresh_chrome()

    @property
    def _next_look(self):
        return self.connection.next_look

    def _scope_present(self):
        """Is the scope on the bus? True, False, or None where that cannot be told without opening it."""
        presence = self.client.presence
        if presence is None:
            return None
        try:
            return bool(presence.control())
        except Exception:                           # the bus could not be listed
            return None

    def look_now(self):
        """User: look for the scope again now (the button of the offline card; Connect after a Disconnect)."""
        self.connect_clicked()

    def connect_clicked(self):
        """User: connect. From here on the app also looks for the scope by itself again."""
        self.connection.user_connects()
        if self.client.state not in ("connected", "connecting"):
            self.client.open()
        self.refresh_chrome()

    def disconnect_clicked(self):
        """User: let go of the scope (for the command-line tools) and stay away until Connect. A
        running capture loop is stopped first, so that what it changed is put back."""
        self.connection.user_disconnected()
        if self.loop.running:
            self._disconnect_after_loop = True
            self.loop.stop()
        else:
            self.client.close()
        self.refresh_chrome()

    # ---- the live view: on whenever the scope is there and nobody needs the link to itself ----

    def _start_live(self):
        if self.online and not self._live_holds and not self.loop.running:
            self.live.start()

    def hold_live(self, who):
        """Keep the live view quiet (who: a name) until release_live(who): a screen picture takes
        the link for seconds."""
        self._live_holds.add(who)
        self.live.stop()
        self.refresh_chrome()

    def release_live(self, who):
        self._live_holds.discard(who)
        self._start_live()
        self.refresh_chrome()

    def _replied(self, kind, path, value, error, seconds):
        if path in QUIET:
            return
        command = f"{path}?" if kind == "query" else f"{path} {'' if value is None else value}".rstrip()
        if error is not None:
            self._last_exchange = f"last {command} · {type(error).__name__}"
        elif path == ":MEMory" and kind == "query":
            depth = self.state.head.depth if self.state.head is not None else len(value)
            both = "2 × " if len(value) == 2 * depth else ""
            self._last_exchange = f"last :MEMory? · {both}{depth} samples · {seconds * 1000:.0f} ms"
        elif self.loop.running:
            return                                  # the loop's own steps: the memory read is the line to show
        elif kind == "set" and value is not None:
            self._last_exchange = f"last {command} · read back {str(value).strip()} · {seconds * 1000:.0f} ms"
        else:
            self._last_exchange = f"last {command} · {seconds * 1000:.0f} ms"

    # ---- live ----

    @alive
    def _live_frame(self, frame):
        self._frame = frame
        self.state.update_head(frame.head)
        if self.mode != "live":
            return
        va = frame.ch1.v if frame.ch1 is not None else None
        vb = frame.ch2.v if frame.ch2 is not None else None
        if frame.ch1 is not None and frame.ch1.envelope:
            va = np.concatenate([frame.ch1.v_max, frame.ch1.v_min])
        if frame.ch2 is not None and frame.ch2.envelope:
            vb = np.concatenate([frame.ch2.v_max, frame.ch2.v_min])
        if va is not None or vb is not None:
            self._levels.append(measure.levels_of_trace(va, vb))
        self.show_current()

    @alive
    def _state_changed(self):
        status = self.state.run_status
        if status == "STOP":
            if self.stopped_since is None:
                self.stopped_since = datetime.datetime.now()
        else:
            self.stopped_since = None
        self._show_window()
        self.refresh_chrome()

    @alive
    def _show_window(self):
        self.view.settings.set_window(self.windows.current(), self.windows.asked)

    # ---- user actions that reach the scope ----

    def window_chosen(self, key):
        """User: one of the three window lengths. Its timebase (and 8 k of memory, where the scope is
        at 4 k) is asked for like any other setting, and the read-back is what is shown; while the
        capture loop runs, the loop sends it between two shots."""
        if self.online and self.windows.choose(key):
            self.refresh_chrome()

    def run_clicked(self):
        """Run / Stop: in the live view the scope's own run state, in the capture loop the loop."""
        if not self.online:
            return
        if self.mode == "loop":
            if self.loop.running:
                self.loop.stop()
            else:
                self._start_loop()
        elif self.state.running:
            self.state.request(":RUNNing", "STOP")
        elif self.state.value(":TRIGger:SWEep") == "SINGle":
            self.state.request(":TRIGger:SWEep", "SINGle")          # RUN does not re-arm a finished single shot
        else:
            self.state.request(":RUNNing", "RUN")
        self.refresh_chrome()

    def single_clicked(self):
        """Single: one capture into the history; the scope stays stopped in Single sweep."""
        if not self.online or self.loop.running:
            return
        self._set_mode("loop")
        self._start_loop(single=True)

    def mode_chosen(self, mode, start=False):
        """Live or Capture loop. Going to the loop starts it when the scope is running (or when
        asked to outright); going to live stops it."""
        if mode == self.mode and not start:
            return
        if mode == "live":
            if self.loop.running:
                self.loop.stop()
            self._set_mode("live")
        else:
            was_running = self.state.running
            self._set_mode("loop")
            if self.online and not self.loop.running and (start or was_running):
                self._start_loop()
        self.show_current()
        self.refresh_chrome()

    def _set_mode(self, mode):
        self.mode = mode
        self.view.toolbar.mode.set_value(mode)
        self.view.settings.set_mode_defaults(mode if self.online else "offline")
        if mode == "loop" and self.view.results.tab == "readings":
            self.tab_chosen("packets")
        elif mode == "live" and self.view.results.tab in ("packets", "slots"):
            self.tab_chosen("readings")

    def _start_loop(self, single=False):
        if self.bode.running:                   # (benchpanels) a Bode sweep has the channels and the trigger
            self.say("A Bode sweep is running: the capture loop can start when it has ended.")
            return
        self.live.stop()
        self.loop.next_number = self.history.taken + 1
        self.history.following = True
        self._last_capture_at = time.perf_counter()
        self._drop_after = None
        self.loop.start(single)

    def autoset_clicked(self):
        if self.online and self.confirm("Autoset", "Autoset lets the scope choose volts per division and timebase "
                                                   "for both channels and turns both channels on. Go on?"):
            self.state.request(":AUToseton", None, confirmed=True)

    # ---- the capture loop ----

    def _loop_head(self, head):
        self.state.update_head(head)

    @alive
    def _loop_changes(self):
        changes = self.loop.changes
        self.view.status.set_held("left on the scope: " + " · ".join(self.loop.left_changed)
                                  if self.loop.left_changed and not changes else "")
        held = next((c for c in changes if c.startswith("sweep")), "")
        self.view.settings.set_loop_note(f"held by the loop (was {held[held.find('was ') + 4:-1]})" if held else "")
        self._show_hint()

    @alive
    def _loop_finished(self, why):
        if why:
            self.say(why)
            if self.loop.left_changed:
                self.log.add_event("loop cut off", "", "the scope was left with: " + ", ".join(self.loop.left_changed))
                self._dirty.add("log")
        self._loop_changes()
        if self._disconnect_after_loop:             # Disconnect was pressed while the loop ran
            self._disconnect_after_loop = False
            self.client.close()
        self._start_live()
        self.refresh_tables()
        self.refresh_chrome()

    def _remember(self, capture, result):
        self._analyses[capture.number] = (capture, result)
        self._analyses.move_to_end(capture.number)
        while len(self._analyses) > 64:
            self._analyses.popitem(last=False)

    def analysis(self, capture):
        """The decode and measurements of a capture. The captures of the loop arrive with theirs
        (worked out by the analyser's thread); one that is looked at later, when its result is no
        longer among the 64 kept, is worked out here on the spot."""
        found = self._analyses.get(capture.number)
        if found is None or found[0] is not capture:
            self._remember(capture, analyse(capture, self.decoder))
        else:
            self._analyses.move_to_end(capture.number)
        return self._analyses[capture.number][1]

    @alive
    def _captured(self, capture):
        """A capture from the loop: off to the analyser; it comes back in _analysed."""
        self._last_capture_at = time.perf_counter()
        self.analyser.submit(capture, self.decoder, self._decoder_tag)

    @alive
    def _analysed(self, capture, result, tag):
        if self._drop_after is not None and capture.number > self._drop_after:
            return                                  # taken while the hunt's stop was on its way to the loop
        if tag == self._decoder_tag:                # else the decoder was changed meanwhile: worked out again on show
            self._remember(capture, result)
        capture.extra["errors"] = result.errors
        self.take(capture, result, capture.extra.get("cycle"))

    def take(self, capture, result, cycle_seconds=None):
        """One new capture with its analysis: history, hunt, log, statistics. While a recording
        runs the recorder says whether its samples are kept; it is counted either way."""
        kept = self.recording.keep(capture, result)
        if kept:
            self.history.add(capture)
        else:
            self.history.passed(capture)
        reasons = self.hunt.check(result.decoded, result.measured)
        if reasons:
            settings = self.hunt.settings
            if settings.save and self.recording.recorder.running:
                capture.label = capture.label or reasons[0]         # kept by the recorder; a pin would never be let go
            elif settings.save:
                self.history.pin(capture, True, capture.label or reasons[0])
            if settings.beep:
                self.beep()
            if settings.stop and self.loop.running:
                self.loop.stop()
                self._drop_after = capture.number
                self.say(f"The hunt stopped the loop at capture {units.thousands(capture.number)}: {', '.join(reasons)}.")
        self.log.add_capture(capture, result.rows, listed=kept)
        self.stats.add(capture, result.measured, cycle_seconds)
        self.rdm.take(capture, result)
        self._dirty.update(("log", "stats", "history", "rdm"))

    # ---- history ----

    @alive
    def _history_changed(self):
        if self.loop.running:
            self._dirty.add("history")              # many a second: the strip follows on the timer
        else:
            self.refresh_history()
        if self.mode == "loop":
            self.show_current()

    def capture_chosen(self, number):
        capture = self.history.by_number(number)
        if capture is not None:
            if self.mode != "loop":
                self._set_mode("loop")
            self.history.show(capture)

    def plot_taken(self):
        """User: a drag took hold of the waveform. While the loop runs and the newest capture is
        followed, the one in hand is held, as a step back in the history holds it: the loop goes
        on and the plot stays. The newest capture (the right end of the history strip, a step up
        to it, or a pull forward past its end) follows again."""
        if self.mode == "loop" and self.loop.running and self.history.hold():
            self._say_held()
            self.refresh_history()

    def _say_held(self):
        self.say(f"Holding capture {units.thousands(self.history.current.number)} while the loop goes on. Drag on "
                 "past the end of the newest capture, or pick it in the history, to follow the loop again.")

    def plot_step(self, direction, landing=None):
        """User: the capture before (-1) or after (+1) the one on show, as the arrows of the history
        bar: Page Up / Page Down on the waveform, or a drag that went on past the edge of the
        record - then `landing` is the plot it happened on, which goes on at the edge that adjoins.
        At the ends of the history nothing happens, but that a pull forward at the newest capture
        lets go of a capture held while the loop runs. The live trace has no captures around it."""
        h = self.history
        if self.mode != "loop" or h.current is None:
            return
        if h.older() if direction < 0 else h.newer():
            if landing is not None:
                landing.land(direction)
            if self.notice.startswith("Holding capture"):       # said when this drag began: now about another one
                if h.following:
                    self.say("Following the newest capture again.")
                else:
                    self._say_held()
        elif direction > 0 and self.loop.running and not h.following and h.current is h.latest:
            h.show(h.current)
            self.say("Following the newest capture again.")
        else:
            return
        self.refresh_history()

    def _gone(self, number):
        """Why a capture that a row stands for cannot be opened any more."""
        if self.history.limit >= 10 ** 8 or self.recording.recorder.started is not None:
            return (f"Capture {units.thousands(number)} is no longer kept: the recorder counted it and dropped its "
                    "samples, or let it go to stay within its memory.")
        return (f"Capture {units.thousands(number)} is no longer kept: only pinned captures and the newest "
                f"{units.thousands(self.history.limit)} are.")

    def open_capture(self, number, packet=None):
        """Put a kept capture on show (and mark one of its packets), for a row of a table that stands
        for it. False, with a word to the user, when it is no longer kept."""
        capture = self.history.by_number(number)
        if capture is None:
            self.say(self._gone(number))
            return False
        if self.mode != "loop":
            self._set_mode("loop")
        self.selected = packet
        self.history.show(capture)
        if packet:
            self.packet_chosen(packet, zoom=False)
        return True

    def pin_clicked(self):
        capture = self.history.current
        if capture is not None:
            self.history.pin(capture, not capture.pinned)

    def label_clicked(self):
        capture = self.history.current
        if capture is None:
            return
        text = self.ask_text("Label", f"A name for capture {units.thousands(capture.number)}:", capture.label)
        if text is not None:
            self.history.label(capture, text)
            if text.strip() and not capture.pinned:
                self.history.pin(capture, True)

    # ---- packets ----

    def packet_chosen(self, index, zoom=True):
        """A packet was picked in the table (zoom to it) or on the waveform (mark it in the table)."""
        capture = self.history.current
        if capture is None or self.mode != "loop":
            return
        result = self.analysis(capture)
        if not 1 <= index <= len(result.rows):
            return
        self.selected = index
        row = result.rows[index - 1]
        self.view.results.packets.select(index)
        self.view.results.packets.set_detail(rows.detail(result.decoded, result.measured, index))
        if zoom:
            self.view.plot.show_packet(row.start, row.end)

    def slot_chosen(self, packet, start, end):
        """A slot of the DMX page: show it on the waveform, with a few slots around it."""
        if self.history.current is not None and self.mode == "loop":
            self.selected = packet
            self.view.results.packets.select(packet)
            self.view.plot.show_packet(start - 2 * (end - start), end + 2 * (end - start), margin=0.0)

    def log_entry_chosen(self, entry):
        """A line of the session log: open its capture and go to its packet."""
        self._chosen_entry = entry
        if entry.capture is None:
            return
        capture = self.history.by_number(entry.capture)
        if capture is None:
            self.say(self._gone(entry.capture))
            return
        if self.mode != "loop":
            self._set_mode("loop")
        self.selected = entry.packet
        self.history.show(capture)
        if entry.packet:
            self.packet_chosen(entry.packet, zoom=True)

    def stat_chosen(self, number, measure_key):
        """A minimum or maximum of the statistics: open the capture that holds it."""
        self._chosen_stat = next(((key, measure_key) for key in self.stats.senders
                                  for r in self.stats.timing_rows(key)
                                  if r.key == measure_key and number in (r.min_capture, r.max_capture)), None)
        capture = self.history.by_number(number)
        if capture is None:
            self.say(f"Capture {units.thousands(number)} is no longer kept.")
            self.refresh_stats()
            return
        if self.mode != "loop":
            self._set_mode("loop")
        self.history.show(capture)
        result = self.analysis(capture)
        pick = None
        for m in result.measured.packets:
            if measure_key == "delay" and m.response_delay_us is not None:
                pick = pick or m
                if [q for q in m.problems if q.code == "delay"]:
                    pick = m
            elif measure_key in ("break", "mab", "break_to_break") and [q for q in m.problems if q.code == measure_key]:
                pick = m
        if pick is not None:
            self.selected = pick.index
            packets = result.decoded.packets
            reply = packets[pick.index - 1]
            self.view.results.packets.select(pick.index)
            self.view.results.packets.set_detail(rows.detail(result.decoded, result.measured, pick.index))
            if measure_key == "delay" and pick.request and reply.bytes and packets[pick.request - 1].bytes:
                request = packets[pick.request - 1]             # show the gap: the request's end to the reply's start
                self.view.plot.show_packet(request.bytes[max(0, len(request.bytes) - 4)].start,
                                           reply.bytes[min(2, len(reply.bytes) - 1)].end)
            else:
                self.view.plot.show_packet(reply.start, reply.end)
        self.refresh_stats()

    def _decoder_changed(self):
        self._decoder_tag += 1
        self._analyses.clear()
        self.show_current()

    # ---- hunt, log, statistics ----

    def hunt_clicked(self):
        if self.hunt.running:
            self.hunt.stop()
        else:
            self.hunt.start()
        self.refresh_chrome()

    def log_clicked(self):
        if self.log.running:
            self.log.stop()
        else:
            self.log.start()
        self._dirty.add("log")
        self.refresh_chrome()

    def reset_stats(self):
        self.stats.reset()
        self._chosen_stat = None
        self.refresh_stats()
        self._dirty.add("history")

    def tab_chosen(self, name):
        self.view.results.set_tab(name)
        self._dirty.update(("log", "stats", "rdm"))
        if name == "recorder":
            self.recording.refresh()
        if name == "scopelog":
            self.scopelog.read()
        if name == "spectrum":
            self.spectrum.refresh()
        self._caption()
        self.refresh_tables()
        self.refresh_chrome()

    # ---- what is on show ----

    @alive
    def say(self, text):
        """A passing message in the hint line."""
        self.notice, self._notice_until = text, time.perf_counter() + 10.0
        self._show_hint()

    def _hint_link_clicked(self):
        """User: the hint line's button - what the hint on show offers (2026-12-07: the Oscilloscope page has the
        switch back to oscilloscope mode too, as the Multimeter and the Generator page have)."""
        if getattr(self, "_hint_link", "loop") == "mode":
            self.mode_switch_clicked(instmode.OSC)
            self._show_hint()
        else:
            self.mode_chosen("loop", start=True)

    def _show_hint(self):
        hint = self.view.hint
        if self.notice and time.perf_counter() < self._notice_until:
            hint.set(self.notice)
            hint.show()
        elif self.loop.running and self.loop.changes:
            hint.set("While the loop runs it holds the scope at: " + ", ".join(self.loop.changes) +
                     ". Put back when it stops.")
            hint.show()
        elif self._mode_hint():                     # the scope is a multimeter or a generator right now: the way back
            pending = self.instrument.pending is not None
            hint.set(self._mode_hint(), f"Switching to {instmode.name(instmode.OSC)} …" if pending else
                     f"Switch to {instmode.name(instmode.OSC)}", enabled=not pending)
            self._hint_link = "mode"
            hint.show()
        elif self.mode == "live" and self.online:
            depth = self.state.head.depth if self.state.head is not None else 8000
            hint.set(LIVE_HINT.format(depth=depth), "start the capture loop")
            self._hint_link = "loop"
            hint.show()
        else:
            capture = self.history.current
            if self.mode == "loop" and capture is not None and capture.read == "single":
                hint.set("This firmware read each channel on its own: such a record starts 312 samples late, and its "
                         "last 312 samples are left out here.")
                hint.show()
            else:
                hint.hide()

    @alive
    def show_current(self):
        """Put the live frame or the current capture on the plot and in the result pages."""
        v = self.view
        if self.mode == "live" and self.online and self._frame is not None and self._showing == "live" \
                and not v.notice.isVisible():
            for plot in (v.plot, self.compact.plot):
                plot.show_live(self._frame)
            v.results.readings.set_readings(readings.live(self._levels))
            self.spectrum.refresh()
            return
        self._showing = self.mode if self.online or self.mode == "loop" else "offline"
        capture = self.history.current if self.mode == "loop" else None
        offline = not self.online
        v.show_notice(offline and capture is None)
        v.results.show_sessions_in_log(offline and not self.history.kept)
        if offline and not self.history.kept and v.results.tab != "log":
            self._tab_before = v.results.tab
            v.results.set_tab("log")
        elif not offline and self._tab_before is not None:
            v.results.set_tab("packets" if self.mode == "loop" else "readings")
            self._tab_before = None
        if capture is not None:
            result = self.analysis(capture)
            position = ""
            if capture is not self.history.latest or not self.loop.running:
                position = f"capture {units.thousands(capture.number)} of {units.thousands(self.history.taken)}"
            for plot in (v.plot, self.compact.plot):
                plot.show_capture(capture, result.decoded, result.lane, position if plot is v.plot else "")
            if self.selected is None or self.selected > len(result.rows):
                self.selected = 1 if result.rows else None
            caution = window.caution(result.decoded.samples_per_bit)
            v.results.packets.set_rows(result.rows, self.selected, result.message, caution)
            v.results.packets.set_detail(rows.detail(result.decoded, result.measured, self.selected)
                                         if self.selected else None)
            v.results.slots.set_view(result.slots, f"capture {units.thousands(capture.number)}")
            self._counts()
            v.results.readings.set_readings(readings.of_capture(result))
            v.settings.refresh_decoder(result.decoded.error or result.decoded.note or caution, bool(result.decoded.error))
            self.compact.set_summary(rows.summary_line(result.decoded, result.measured),
                                     f"capture {units.thousands(capture.number)} · {self.stats.coverage_text()}")
        else:
            v.results.packets.set_rows([], None, "Packets come from captures: start the capture loop, or take a Single."
                                       if self.online else "")
            v.results.packets.set_detail(None)
            v.results.slots.set_view(None)
            self._counts()
            v.settings.refresh_decoder()
            if self.mode == "live" and self._frame is not None and self.online:
                for plot in (v.plot, self.compact.plot):
                    plot.show_live(self._frame)
                v.results.readings.set_readings(readings.live(self._levels))
                self.compact.set_summary(None, "live trace")
            else:
                message = ("Nothing to show live. Saved sessions open without the scope." if offline else
                           "No capture yet. Run takes single shots and reads the scope's memory for both channels."
                           if self.mode == "loop" else "Waiting for the first picture.")
                for plot in (v.plot, self.compact.plot):
                    plot.show_empty(message)
                v.results.readings.set_readings([])
                self.compact.set_summary(None, "no scope" if offline else "")
        self.spectrum.refresh()
        self._show_hint()
        self._caption()

    def _caption(self):
        r = self.view.results
        capture = self.history.current if self.mode == "loop" else None
        if r.tab == "readings":
            r.set_caption(f"from capture {units.thousands(capture.number)} · levels of its packets" if capture else
                          "from the live trace · average of the last 20" if self.online else "")
        elif r.tab in ("packets", "slots"):
            r.set_caption(f"capture {units.thousands(capture.number)} · {units.clock(capture.time, True)}" if capture else "")
        elif r.tab == "log":
            if r.sessions_in_log:
                r.set_caption("saved sessions on this PC")
            elif self.log.started is None:
                r.set_caption("the log is off · Start records every packet")
            else:
                end = self.log.ended or datetime.datetime.now()
                r.set_caption(f"{units.clock(self.log.started)} to {units.clock(end)} · "
                              f"log {'running' if self.log.running else 'ended'}")
        elif r.tab == "rdm":
            r.set_caption("passive: what was captured, not all traffic")
        elif r.tab == "recorder":
            r.set_caption("keeps what matters · counts everything")
        elif r.tab == "scopelog":
            r.set_caption("kept by the scope, PC or no PC")
        elif r.tab == "spectrum":
            r.set_caption(self.spectrum.caption())
        else:
            r.set_caption("what was captured, not all traffic")

    def _counts(self):
        """The numbers on the Packets and Session log tabs."""
        r = self.view.results
        capture = self.history.current if self.mode == "loop" else None
        result = self.analysis(capture) if capture is not None else None
        frame = result.slots.chosen if result is not None else None
        r.set_counts(packets=len(result.rows) if result is not None else None,
                     slots=frame.slots if frame is not None else None, rdm=self.rdm.book.total or None,
                     log=None if r.sessions_in_log else len(self.log.entries) or None)

    # ---- tables that fill up while the loop runs: refreshed on a timer, not per capture ----

    @alive
    def refresh_log(self):
        log_page = self.view.results.log
        log_page.set_log(self.log, self.log.filtered(*log_page.filter()), self._chosen_entry)
        self._counts()

    @alive
    def refresh_stats(self):
        self.view.results.stats.set_stats(self.stats, self._chosen_stat)

    @alive
    def refresh_history(self):
        h = self.history
        marks = [Mark(c.number, c.time, c.pinned, f"{c.label} {c.time:%H:%M}" if c.label else "",
                      bool(c.extra.get("errors"))) for c in h.captures]
        current = h.current
        if h.kept:
            counts = f"{units.thousands(h.kept)} kept · {h.pinned} pinned"
            coverage = f"{self.stats.coverage_text()} seen" if self.stats.coverage is not None else "opened from a file"
        else:
            counts, coverage = ("no session open" if not self.session_path else "empty session"), "nothing captured"
        self.view.history.set_history(marks, current.number if current and self.mode == "loop" else None, h.following,
                                      counts, coverage, self.mode == "loop" and h.can_older(),
                                      self.mode == "loop" and h.can_newer(), bool(current and current.pinned))
        if self.stats.coverage is not None:
            self.view.settings.refresh_hunt(self.stats.coverage)

    @alive
    def refresh_tables(self):
        tab = self.view.results.tab
        if "log" in self._dirty and tab == "log":
            self.refresh_log()
            self._dirty.discard("log")
        if "stats" in self._dirty and tab == "stats":
            self.refresh_stats()
            self._dirty.discard("stats")
        if "history" in self._dirty:
            self.refresh_history()
            self._dirty.discard("history")
        if "rdm" in self._dirty and tab == "rdm":
            self.rdm.refresh()
            self._dirty.discard("rdm")
        self._counts()

    # ---- the state on show: status card, toolbar, status line ----

    def status(self):
        """(link text, link ok, badge, badge kind, trigger text, trigger colour, detail) for the status card."""
        c = self.client
        panel = self._panel_status()            # the scope as multimeter or generator, while that is being watched
        if panel is not None:
            return panel
        if not self.online:
            if c.state == "connecting":
                return "Connecting", None, "OFFLINE", "off", "No signal", theme.MUTED, "asking who is there"
            words = self.connection.words(c.state, safety.ENV)
            return "No scope", False, "OFFLINE", "off", "No signal", theme.MUTED, words.short
        link = "Simulator" if c.simulated else "Connected"
        if self.loop.running:
            waiting = self.loop.phase == WAITING and time.perf_counter() - self._last_capture_at > 0.6
            return (link, True, "LOOP", "go", "Waiting" if waiting else "Trig'd", theme.MUTED if waiting else theme.GREEN,
                    f"{self.loop.rate:.1f} captures/s" if self.loop.rate else "no trigger yet" if waiting else "starting")
        status = self.state.run_status
        if status is None:
            return link, True, "…", "off", "", theme.MUTED, "reading the scope"
        if status == "STOP":
            since = f"since {units.clock(self.stopped_since)}" if self.stopped_since else ""
            return link, True, "STOP", "stop", "Stopped", theme.MUTED, since
        word = STATUS_WORDS.get(status, status)
        return (link, True, "RUN", "go", word, theme.GREEN if status == "TRIG" else theme.MUTED,
                "plot paused" if self._live_holds else f"{self.live.rate:.0f} updates/s" if self.live.rate else "")

    def wire_text(self):
        """`SIM` or `USB`, and the model on the case while one is connected: `USB · HDS2102S`."""
        wire = "SIM" if self.client.simulated else "USB"
        name = getattr(self.client.identity, "display_name", "") if self.online else ""
        return f"{wire} · {name}" if name else wire

    @alive
    def refresh_chrome(self):
        v = self.view
        link, ok, badge, kind, trigger, colour, detail = self.status()
        self.window.nav.status.set_status(link, ok, badge, kind, trigger, colour, detail)
        running = self.loop.running if self.mode == "loop" else (self.online and self.state.running)
        self.compact.set_status(ok, badge, kind, trigger, colour, running)
        v.toolbar.set_running(running)
        v.toolbar.single.setEnabled(self.online and not self.loop.running)
        v.toolbar.hunt.set_status(*self.hunt.status(), self.hunt.running)
        v.toolbar.log.set_status(*self.log.status(), self.log.running)
        wire = self.wire_text()
        if not self.online:
            left = self.connection.seconds_left
            if self.connection.mode == MANUAL:
                link_text = f"{wire} · disconnected by you · Connect looks for the scope again"
            elif left is not None:
                link_text = f"{wire} · no device · next look in {left:.0f} s"
            else:
                link_text = f"{wire} · no device" if self.client.state != "connecting" else f"{wire} · connecting"
        elif self.loop.running:
            what = {READING: f"reading capture {units.thousands(self.loop.next_number)}",
                    WAITING: "waiting for the trigger"}.get(self.loop.phase, self.loop.phase)
            link_text = f"{wire} · link: {what}"
        else:
            link_text = f"{wire} · link: {'live trace' if self.live.running and self.mode == 'live' else 'idle'}"
        if self.bridge.running:
            link_text += f" · SCPI bridge {bridge_host}:{self.bridge.port}"
        last = self._last_exchange
        if self.state.pending and self.state.requests:
            path, value = self.state.requests[-1]
            try:
                sent = str(command_table.build_set(path, value))        # the text as the table writes it, for show
            except ScopeLinkError:
                sent = path
            last = f"last {sent} · waiting for the read-back"
        if self.history.kept or self.session_path:
            session_text = (f"session {self.session_name} · {units.thousands(self.history.kept)} captures"
                            f"{' kept' if self.history.taken > self.history.kept else ''} · {units.megabytes(self.history.nbytes)}")
            if self.recording.status_text():
                session_text += " · " + self.recording.status_text()
        else:
            session_text = "no session open"
        v.status.set_texts(link_text, last, session_text)
        self._notice_texts()
        title = "Oscilloscope" + (" - simulator" if self.client.simulated else "")
        if self.window.windowTitle() != title:
            self.window.setWindowTitle(title)

    def _notice_texts(self):
        c = self.client
        words = self.connection.words(c.state, safety.ENV)
        seen = f"last seen {units.clock(self.last_seen)}" if self.last_seen else "not seen in this run"
        if self.connection.mode == MANUAL:
            what = "the link is free for other programs"
        else:
            what = "simulated scope not on the bus" if c.simulated else "USB 5345:1234 not present"
        self.view.notice.set_texts(words.title, words.text, f"{seen} · {what}", words.button)

    @alive
    def _on_tick(self):
        if self.connection.due() and not self.online and self.client.state != "connecting":
            if self.connection.seen(self._scope_present()):
                self.client.open()
        self.refresh_tables()
        self.recording.tick()
        self._panels_tick()
        self.refresh_chrome()
        if self.notice and time.perf_counter() >= self._notice_until:
            self.notice = ""
            self._show_hint()
        if self.view.results.tab == "log" and self.log.running:
            self._caption()

    # ---- dialogs (replaced where no person is there to answer) ----

    def _confirm(self, title, text):
        return QtWidgets.QMessageBox.question(self.window, title, text) == QtWidgets.QMessageBox.Yes

    def _ask_text(self, title, text, value=""):
        answer, ok = QtWidgets.QInputDialog.getText(self.window, title, text, text=value)
        return answer if ok else None

    def _ask_open(self, title, folder, pattern):
        return QtWidgets.QFileDialog.getOpenFileName(self.window, title, folder, pattern)[0]

    def _ask_save(self, title, path, pattern):
        return QtWidgets.QFileDialog.getSaveFileName(self.window, title, path, pattern)[0]

    def _ask_folder(self, title, folder):
        """A folder the user chooses, or "". The question starts in `folder`; if that is not there yet (the flash
        backup's Documents/OpenHDS backups before the first backup) it is made for the question and taken away again
        when it is still empty afterwards."""
        made = False
        if not os.path.isdir(folder) and os.path.isdir(os.path.dirname(folder)):
            try:
                os.mkdir(folder)
                made = True
            except OSError:
                pass
        try:
            parent = QtWidgets.QApplication.activeModalWidget() or self.window
            return QtWidgets.QFileDialog.getExistingDirectory(parent, title, folder)
        finally:
            if made:
                try:
                    os.rmdir(folder)                    # only when nothing went into it
                except OSError:
                    pass

    def shutdown(self):
        """The window is closing: stop asking, close the link. Settings on the scope are left as the
        user last saw them; a running loop is asked to put its changes back first."""
        if self._closed:
            return
        self.bridge.stop()
        self._tick.stop()
        self._panels_shutdown()
        self._themes_shutdown()
        self.live.stop()
        self.device.close()
        if self.update_dialog is not None and self.update_dialog.closable:
            self.update_dialog.close()
        self.recording.closing()
        if self.loop.running:
            self.loop.stop()
            end = time.perf_counter() + 3.0
            while self.loop.running and time.perf_counter() < end:
                QtWidgets.QApplication.processEvents()
                time.sleep(0.005)
        self.recording.close()
        self._closed = True
        self.analyser.shutdown()
        self.client.shutdown()
