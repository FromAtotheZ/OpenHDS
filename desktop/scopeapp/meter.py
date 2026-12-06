"""The Multimeter panel's controller: reads the meter while it may, keeps the numbers, and sends a
setting only when the user asks for one.

Reading. While the panel is in use (`set_active`), the scope is connected and says it is in
multimeter mode, one question is on the link at a time: `:DMM:MEAS?`, then one of the four that
tell what the reading is a reading of (the function, REL, the range, HOLD), and round again, a new
round every `period` (0.1 s: the scope's own multimeter task works at that pace, so asking faster
would only get the same reading twice). A user's command queues between two questions like
anything else. In any other mode nothing of the multimeter is asked: the link would refuse it.

What a reading counts for. The scope does not say with a reading what function it was taken in,
so a reading is only put into the statistics, the trend, the charge counter and the log once all
four state questions asked *after* it have come back unchanged. If one of them shows a change -
somebody pressed a key on the scope - the readings still waiting are dropped: they could belong to
either side of the change. Function, input (V / mV, A / mA) and REL make another quantity of the
reading, so the numbers start again there; a new range does not.

  - HOLD: the reading on show is frozen, and statistics, trend, charge and log stand still.
  - `0.0000e+00` is what the scope sends for an overload as well as for zero (meterread). Such a
    reading is shown as `0 or OL` and left out of every number, unless the user has said that zeros
    are readings of zero (`zero_counts`: they can see the scope's screen, the app cannot).
  - Auto or manual range is not in any reply. `ranging` is what the app itself last asked for, if
    nothing has changed the function since; else it is None and the panel says "not reported".

Setting. `set_function`, `step_range`, `auto_range`, `set_input`, `set_hold`, `set_rel` are the
user's actions. Each sends one command through the client, marks its control as waiting
(`pending`) and takes the scope's read-back as the new state, whatever was asked for; `notes` says
what came back. `set_input` first asks the scope which function it is in and sends only when that
fits: `:DMM:RANGe V` in a current function would switch the 10 A input to mA (a firmware slip).
Nothing here changes the mode: that is instmode.ModeWatch.switch, a user's action as well.

The combined reply. A scope whose patch is of build 28899978 or later (`combined`; meterread.
has_combined) is asked one question per round instead: `:DECode? M`, which answers with the
function, the range, auto / manual, HOLD, REL and the reading in one line. Everything above holds
with these differences:

  - a reading comes with what it is a reading of, so it counts at once, without waiting for
    confirmations; the settling time after a new function is kept;
  - `seq` in the line numbers the readings of the meter chip (about 7 a second). The same number
    again is the same reading again: it is shown, and it enters the statistics, the trend, the
    charge counter and the log only once;
  - an overload arrives as `OL`, so a reading of 0 is a zero: nothing is "0 or OL", and
    `zero_counts` has nothing to decide;
  - `ranging` is what the scope reports (`auto=`), not what was last asked for from here;
  - `scope` holds the scope's own n / MIN / AVG / MAX (the patch's meter screen), which see every
    reading of the chip where this panel sees the ones it asked for;
  - the read-back of a control is the next combined reply after its command (the control waits
    for it), and `set_input` asks its question with the combined query;
  - the line says that REL is on, not to what: the reference is asked for with one `:DMM:REL?`
    when REL comes on (the user's own REL command brings it as its read-back);
  - the line names the mode too (`# dmm off mode=<n>` in the others), so the mode watch is told
    (`ModeWatch.heard`) and need not ask `:MODe?` meanwhile.

A scope that answers `:DECode? M` with anything else than a multimeter line is read with the stock
questions until it connects again, and the panel says so once. With an older build, the stock
firmware or safe mode nothing of this is used.

The app's own holds (`app_hold`, scopeapp.meterhold: Delayed, Stable, Auto) hold the reading on show
here and nothing else: the scope is not told, and the statistics, the trend, the charge counter and
the log go on with every reading. `on_show()` is the reading the panel shows: the held one, or the
newest. Every new reading (one that is shown, not the same `seq` again) goes to the hold; with
`hold_beep` the PC beeps when it takes one.
"""
import collections
import datetime
import time
from dataclasses import dataclass

from PySide6 import QtCore

from scopelink import parsers
from scopelink.errors import ForeignDevice, LinkClosed, LinkLost, ScopeLinkError

from . import instmode, meterhold, meterlog, meterread as mr, meterstats, metertrend

PERIOD = 0.1                    # seconds from one reading to the next, at the fastest
SETTLE = 1.0                    # seconds after a change of function in which readings are shown but not counted
STALE = 1.5                     # a reading older than this is shown as old
LOG_LAG = 1.0                   # the log closes a row this long after its interval: readings wait for their confirmation
STOCK_LOG_LAG = 3.0             # ... with the stock questions, where a reading counts after four more rounds (about
#                                 2 s on the real scope): else its interval would be closed empty, as `no data`
STATE_KINDS = ("function", "rel", "range", "hold")
CURRENT_QUESTION = ("Current is measured through the meter: the red lead goes to the current socket (10 A) and the "
                    "meter in series with the load. With the leads still across a voltage source that is a short "
                    "circuit. On its own keys the scope asks for a second press here; over USB it does not. Are the "
                    "leads in place for a current measurement?")


@dataclass
class Note:
    text: str
    ok: bool
    when: float


@dataclass
class Shown:
    """The reading on show."""
    reading: object             # meterread.Reading
    time: float                 # the PC's clock (time.time())
    function: object
    label: str
    counted: str = ""           # "" while it waits to be confirmed, then: counted / left out: why


class Meter(QtCore.QObject):
    changed = QtCore.Signal()               # the state on show changed (function, range, a control, the log, ...)
    reading = QtCore.Signal()               # a new reading is on show
    said = QtCore.Signal(str)

    def __init__(self, client, mode, confirm, blocked=None, hold=None, release=None, parent=None, period=PERIOD,
                 log_dir=None, settle=SETTLE, clock=time.time, beep=None):
        super().__init__(parent)
        self.client, self.mode, self.confirm = client, mode, confirm
        self._blocked = blocked or (lambda: "")
        self._hold_link, self._release_link = hold or (lambda: None), release or (lambda: None)
        self.period, self.settle, self.clock = period, settle, clock
        self._beep = beep or (lambda: None)
        self.log_dir = log_dir or meterlog.DEFAULT_DIR
        self.wanted = False                 # the panel is on show
        self.polling = False                # questions are going out
        self.function = None                # meterread.Function, None: not known
        self.label = ""                     # the range label as the scope gave it
        self.label_known = False
        self.rel = None                     # meterread.Reference while REL is on
        self.rel_known = False
        self.hold = None                    # True / False; None: not known
        self.ranging = None                 # "auto" / "manual": what the app last asked for; None: not reported.
        #                                     With the combined reply: what the scope reports
        self.combined = False               # the combined reply (`:DECode? M`) is what the panel reads
        self.input = None                   # combined: the input the scope names with the function; None: not said
        self.scope = None                   # combined: the scope's own numbers of the last reply (meterread.ScopeNumbers)
        self.shown = None                   # Shown: the reading on show (frozen while HOLD is on)
        self.zero_counts = False            # the user says: a reading of exactly 0 is zero, not an overload
        self.app_hold = meterhold.AppHold()  # the app's own hold of the reading on show (Delayed, Stable, Auto)
        self.hold_beep = False              # the PC beeps when the app's hold takes a reading
        self.stats = meterstats.Stats()
        self.trend = metertrend.Trend()
        self.charge = meterstats.Charge()
        self.since = None                   # when the numbers last started again (the PC's clock)
        self.since_why = ""
        self.log = meterlog.MeterLog()
        self.log_interval = "1s"            # the log's choices for the next start: a row per ...
        self.log_band = meterlog.BAND_DEFAULT   # ... the band of on change (percent) ...
        self.log_duration = "none"          # ... and when it ends by itself (meterlog.DURATIONS)
        self.replay = None                  # a log file opened for looking at (meterlog.Replay)
        self.replay_file = None
        self.pending = {}                   # control -> what was asked for, until the read-back is in
        self.notes = {}                     # control -> Note
        self.rate = 0.0                     # readings per second
        self.problem = ""                   # why the last question failed
        self._seq = 0                       # every question gets the next number
        self._waiting = collections.deque()  # (seq, Shown) readings not yet confirmed
        self._confirmed = dict.fromkeys(STATE_KINDS, 0)      # kind -> number of the last question that found no change
        self._settle_until = 0.0
        self._turn = 0
        self._probe = 0                     # which function query is tried next while the function is not known
        self._was_known = False             # the function was known and is being looked for again
        self._cycle = 0                     # stale answers of an earlier start are told apart by this
        self._times = collections.deque(maxlen=64)
        self._round_started = 0.0
        self._no_combined = False           # this scope gave no multimeter line for :DECode? M: stock questions until it reconnects
        self._last_seq = None               # combined: the number of the chip's reading that was last taken in
        self._awaited = {}                  # combined: control -> (sent at, later, the set's own read-back): read back by the next reply
        self._reference_asked = False       # combined: the REL reference has been asked for since REL came on
        self._timer = QtCore.QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._round)
        self._house = QtCore.QTimer(self)   # the log's rows and its autosave do not wait for a reading
        self._house.setInterval(250)
        self._house.timeout.connect(self._housekeeping)
        mode.changed.connect(self._mode_changed)
        # (a lambda on purpose: the connection then keeps this object alive as long as the client lives. With a bound
        # method here, tests/test_app_meter.py died of an access violation inside Qt's event handling, in a later
        # test, in 3 runs of 35; with the lambda in none of 46. Probably a Meter collected while Qt still had events.)
        client.stateChanged.connect(lambda state, reason: self._link_changed(state))

    # ---- may the meter be read now? ----

    def why_idle(self):
        """Why no reading is being taken, or ""."""
        if not self.client.connected:
            return "No scope connected."
        blocked = self._blocked()
        if blocked:
            return blocked
        if self.mode.mode is None:
            return "Asking the scope which mode it is in."
        if self.mode.mode != instmode.DMM:
            return f"The scope is in {instmode.name(self.mode.mode)}."
        return ""

    def why_not_set(self):
        """Why no multimeter setting can be sent now, or ""."""
        return self.why_idle() or ("" if self.active else "The multimeter panel is not in use.")

    @property
    def active(self):
        """Somebody wants readings: the panel is on show, or the log runs."""
        return self.wanted or self.log.running

    def set_active(self, on):
        """The panel is on show, or leaves: readings start and stop with it (a running log keeps them going)."""
        self.wanted = bool(on)
        self._sync()

    def _link_changed(self, state):
        if state == "connected":
            self._no_combined = False               # another connection may be another firmware
        self._mode_changed()

    def _mode_changed(self):
        self._sync()
        self.changed.emit()

    def input_name(self):
        """The input in use: V / mV, A / mA (the combined reply may also say µA); "" where the
        function has one input only, and while it is not known."""
        if self.combined and self.input is not None:
            return self.input
        return mr.input_of(self.function, self.label)

    def _sync(self):
        """Start or stop the questions to match what is wanted and what is possible."""
        if not self.polling and self.client.connected:     # which way this scope is read: decided between two runs
            self.combined = mr.has_combined(self.client.identity) and not self._no_combined
        want = self.active and not self.why_idle()
        if want and not self.polling:
            self.polling = True
            self._cycle += 1
            self._unconfirm()
            self._hold_link()
            self._house.start()
            self._round()
        elif not want and self.polling:
            self._stop_polling()

    def _stop_polling(self):
        self.polling = False
        self._cycle += 1
        self._timer.stop()
        self._waiting.clear()
        now = time.perf_counter()
        for control in self._awaited:                       # (a set whose read-back was to come with the next reply)
            self.pending.pop(control, None)
            self.notes[control] = Note("sent; the readings stopped before the read-back came", False, now)
        self._awaited.clear()
        self.charge.gap("not reading")
        self.rate = 0.0
        self._times.clear()
        if not self.log.running:
            self._house.stop()
        self._release_link()
        self.changed.emit()

    def _unconfirm(self):
        """Readings begin (again): what the scope said before is only the last known state now. Each
        part of it has to be said again before a reading counts; where the new answer differs, the
        numbers start again as for any change, and where it is the same they go on."""
        self.ranging = None
        self.pending.clear()
        self._awaited.clear()
        self._waiting.clear()
        self._confirmed = dict.fromkeys(STATE_KINDS, 0)
        self._turn = self._probe = 0
        self._last_seq = None

    # ---- the round of questions ----

    def _ask(self, path, answer, text=None):
        """One question; answer(seq, value) is called with its reply unless the round is no longer ours."""
        self._seq += 1
        seq, cycle = self._seq, self._cycle

        def done(value, error, seconds):
            if cycle != self._cycle or not self.polling:
                return
            if error is not None:
                self._failed(error)
            else:
                answer(seq, value)
        try:
            self.client.query(path, done, arg=text)
        except ScopeLinkError as e:
            self._failed(e)

    def _failed(self, error):
        self._cycle += 1                            # what is still coming of this round is dropped
        self._waiting.clear()
        self.charge.gap("a question was not answered")
        if isinstance(error, (LinkLost, LinkClosed, ForeignDevice)):
            self._sync()
            return
        self.problem = str(error)
        self.changed.emit()
        if self.polling:
            self._timer.start(500)                  # the mode may have changed: the next round finds out

    def _round(self):
        if not self.polling:
            return
        if self.why_idle():
            return self._sync()
        self._round_started = time.perf_counter()
        if self.combined:
            self._ask(mr.COMBINED, self._got_combined, mr.COMBINED_TEXT)
        else:
            self._ask(mr.MEAS, self._got_reading)

    def _got_reading(self, seq, value):
        now = self.clock()
        try:
            reading = mr.parse_reading(value)
        except mr.ReadError as e:
            self.problem = str(e)
            return self._next_state_question()
        self.problem = ""
        self._times.append(time.perf_counter())
        if len(self._times) >= 2:
            self.rate = (len(self._times) - 1) / max(1e-9, self._times[-1] - self._times[0])
        if not self.hold:
            shown = Shown(reading, now, self.function, self.label)
            self.shown = shown
            if self.function is not None and time.perf_counter() >= self._settle_until:
                self._waiting.append((seq, shown))
            else:
                shown.counted = "not counted: the meter is settling" if self.function is not None else ""
            self._feed_hold(shown)
            self.reading.emit()
        self._next_state_question()

    def _function_query(self):
        if self.function is not None:
            return mr.QUERY_OF_GROUP[self.function.group]
        return (mr.VOLT, mr.CURR, mr.CONF)[self._probe % 3]

    def _next_state_question(self):
        if self.function is None:                   # first of all: what is being measured
            kind = "function"
        else:
            kind = STATE_KINDS[self._turn % len(STATE_KINDS)]
            self._turn += 1
        path = {"function": self._function_query(), "rel": mr.REL, "range": mr.RANGE, "hold": mr.HOLD}[kind]
        self._ask(path, lambda seq, value: self._got_state(kind, path, seq, value))

    def _got_state(self, kind, path, seq, value):
        try:
            changed = self._take_state(kind, path, value)
        except mr.ReadError as e:
            self.problem = str(e)
            changed = None
        if changed is False:
            self._confirmed[kind] = seq
            self._commit()
        elif changed:
            self.changed.emit()
        took = time.perf_counter() - self._round_started
        self._timer.start(max(0, int((self.period - took) * 1000)))

    # ---- the combined reply: one line instead of the round of questions ----

    def _got_combined(self, seq, value):
        now = self.clock()
        try:
            line = parsers.parse_dmm_line(value)
        except parsers.ParseError:
            return self._not_combined()
        if not line.on:                                     # not a multimeter (any more): nothing to read here
            self.charge.gap("not reading")
            self.mode.heard(instmode.FROM_NUMBER.get(line.mode))        # (this may stop the readings at once)
            if self.polling:
                self.mode.refresh()
                self._timer.start(500)
            return
        self.mode.heard(instmode.DMM)
        if not self.polling:
            return
        said = mr.from_line(line)
        changed = self._take_combined(said)
        changed = self._read_backs(said) or changed
        self.problem = "" if said.seq is not None else "the reply has no seq=: its readings are shown, not counted"
        new = said.seq is not None and said.seq != self._last_seq
        self._last_seq = said.seq
        if new:
            self._times.append(time.perf_counter())
            if len(self._times) >= 2:
                self.rate = (len(self._times) - 1) / max(1e-9, self._times[-1] - self._times[0])
        if self.hold and self.shown is not None:
            pass                                            # the reading on show stands
        elif new or self.shown is None or said.seq is None:
            shown = self.shown = Shown(said.reading, now, self.function, self.label)
            if not new or self.hold or self.function is None:
                pass                                        # shown only
            elif time.perf_counter() < self._settle_until:
                shown.counted = "not counted: the meter is settling"
            else:
                self._count(shown)
                changed = True
            if new or said.seq is None:
                self._feed_hold(shown)
            self.reading.emit()
        else:
            self.shown.time = now                           # the same reading again: it is still what the scope shows
        if changed:
            self.changed.emit()
        took = time.perf_counter() - self._round_started
        self._timer.start(max(0, int((self.period - took) * 1000)))

    def _not_combined(self):
        """`:DECode? M` was answered with something that is no multimeter line (the decode report: a
        build from before the query, whatever its number says). The stock questions take over."""
        self._no_combined = True
        self.combined = False
        self._unconfirm()
        self.said.emit("The scope did not answer :DECode? M with its multimeter line. The multimeter is read with the "
                       "stock questions instead: slower, and an overload reads as 0.")
        self.changed.emit()
        self._timer.start(0)

    def _take_combined(self, said):
        """Take in what a combined reply says the scope is doing. True: something on show changed."""
        changed = False
        if said.function is not self.function:
            known = self.function is not None or self._was_known
            self._was_known = said.function is None and known
            self._new_quantity(said.function, "the function changed" if known else "")
            changed = True
        if said.input != self.input:
            if self.input is not None:
                self._restart("the input changed")          # V <-> mV, A <-> mA: another input, another quantity
            self.input, changed = said.input, True
        if not self.label_known or said.label != self.label:
            self.label, self.label_known, changed = said.label, True, True      # (a new range alone leaves the numbers)
        ranging = {True: "auto", False: "manual"}.get(said.auto)
        if ranging != self.ranging:
            self.ranging, changed = ranging, True
        if said.rel is not None:
            if not self.rel_known or said.rel != (self.rel is not None):
                was_known, self.rel_known = self.rel_known, True
                self.rel = mr.UNKNOWN_REFERENCE if said.rel else None
                self._reference_asked = False
                if was_known:                               # (heard for the first time, it changes nothing that was counted)
                    self._restart("REL was switched " + ("on" if said.rel else "off"))
                changed = True
            if self.rel is mr.UNKNOWN_REFERENCE and not self._reference_asked and "rel" not in self._awaited:
                self._ask_reference()
        if said.hold is not None and said.hold != self.hold:
            first, self.hold = self.hold is None, said.hold
            if not first or said.hold:
                self.charge.gap("HOLD")
            changed = True
        if said.scope != self.scope:
            self.scope, changed = said.scope, True
        return changed

    def _ask_reference(self):
        """REL is on, and the combined reply does not say to what: one stock question tells."""
        self._reference_asked = True
        cycle = self._cycle

        def answered(value, error, seconds):
            if cycle == self._cycle and error is None and self._take_reference(value):
                self.changed.emit()
        try:
            self.client.query(mr.REL, answered)
        except ScopeLinkError:
            pass

    def _take_reference(self, reply):
        """A :DMM:REL? reply as the reference of a REL that is on. False when it is none."""
        try:
            rel = mr.parse_rel(reply)
        except mr.ReadError:
            return False
        if rel is None or self.rel is not mr.UNKNOWN_REFERENCE:
            return False
        self.rel = rel
        return True

    def _read_backs(self, said):
        """The controls whose command has gone through: this reply is their read-back."""
        if not self._awaited:
            return False
        now = time.perf_counter()
        for control, (started, later, reply) in list(self._awaited.items()):
            del self._awaited[control]
            self.pending.pop(control, None)
            try:
                self.notes[control] = Note(f"read back {later(said, reply)} in {now - started:.1f} s", True, now)
            except mr.ReadError as e:
                self.notes[control] = Note(str(e), False, now)
        return True

    # ---- what the scope says it is doing ----

    def _take_state(self, kind, path, value):
        """Take a state reply in. True: it shows a change, False: it confirms what was known."""
        if kind == "function":
            found = mr.function_from(path, value)
            if found is None:                       # `error`: this query's group does not have it
                if self.function is not None and mr.QUERY_OF_GROUP[self.function.group] == path:
                    self._new_quantity(None, "the function changed")
                    self._was_known = True
                self._probe += 1                    # (asked of another group, `error` says nothing new)
                return True
            if found is not self.function:
                changed = self.function is not None or self._was_known
                self._was_known = False
                self._new_quantity(found, "the function changed" if changed else "")
                return True
            return False
        if kind == "range":
            label = mr.clean_range(value)
            if label == self.label and self.label_known:
                return False
            before = mr.input_of(self.function, self.label) if self.label_known else None
            self.label, self.label_known = label, True
            if before is not None and before != mr.input_of(self.function, label):
                self.ranging = None
                self._restart("the input changed")  # V <-> mV, A <-> mA: another input, another quantity
            return True                             # (a new range alone leaves the numbers as they are)
        if kind == "rel":
            rel = mr.parse_rel(value)
            same = self.rel_known and (rel is None) == (self.rel is None) and \
                (rel is None or abs(rel.value - self.rel.value) < 1e-12)
            if same:
                return False
            was_known, self.rel, self.rel_known = self.rel_known, rel, True
            if was_known:                           # (heard for the first time, it changes nothing that was counted)
                self._restart("REL was switched " + ("on" if rel is not None else "off"))
            return True
        hold = mr.parse_hold(value)
        if hold == self.hold:
            return False
        first, self.hold = self.hold is None, hold
        if not first or hold:
            self._waiting.clear()                   # taken around the change: neither side's
            self.charge.gap("HOLD")
        return True

    def _new_quantity(self, function, why):
        self.function = function
        self.label, self.label_known, self.rel, self.rel_known, self.ranging = "", False, None, False, None
        self.input, self._reference_asked = None, False
        self._turn = 0
        self._settle_until = time.perf_counter() + self.settle
        self._restart(why)

    def _restart(self, why):
        """The numbers start again: what comes now is another quantity."""
        self.app_hold.new_quantity()
        self._waiting.clear()
        self._confirmed = dict.fromkeys(STATE_KINDS, 0)
        self.stats.reset()
        self.trend.reset()
        self.charge.reset()
        self.since, self.since_why = self.clock(), why

    def reset_numbers(self):
        """User: Reset. MIN / AVG / MAX, the trend and the charge counter start again; the log goes on."""
        self._restart("reset by you")
        self.changed.emit()

    def _commit(self):
        """Count the readings that every state question has confirmed since they were taken."""
        through = min(self._confirmed.values())
        took = False
        while self._waiting and self._waiting[0][0] < through:
            seq, shown = self._waiting.popleft()
            self._count(shown)
            took = True
        if took:
            self.changed.emit()

    def _count(self, shown):
        reading, t, function = shown.reading, shown.time, shown.function
        value = reading.value if reading.is_value else 0.0 if (reading.kind == mr.ZERO_OR_OL and self.zero_counts) else None
        counts_charge = function.key == "dca"
        if value is not None:
            self.stats.add(value)
            self.trend.add(t, value)
            if counts_charge:
                self.charge.add(t, value)
            shown.counted = "counted"
        else:
            flag, why, pause = {mr.OVERLOAD: ("OL", "overload", "overload"),
                                mr.NO_NUMBER: ("no number", "not a number", "a reading that is no number")}.get(
                reading.kind, ("0/OL", "0 or overload", "a reading of 0, which may be an overload"))
            self.stats.leave_out(flag)
            self.trend.mark(t)
            self.charge.gap(pause)
            shown.counted = "left out: " + why
        if self.log.running and t >= self.log.started:      # (a reading from before the log began is not its)
            label = shown.label or self.label
            self.log.set_charge(self.charge.amp_hours if counts_charge else None)
            self.log.take(t, function, label, value, "" if value is not None else flag,
                          digit=mr.digit(reading, function, label))

    def _housekeeping(self):
        now = self.clock()
        self.charge.idle(now)
        if self.log.running:
            self.log.set_held(bool(self.hold) and self.polling)     # an empty interval is `held`, not `no data`
            self.log.tick(now - (LOG_LAG if self.combined else STOCK_LOG_LAG))
            if not self.log.running:                # it gave up (the disk), or its set duration is over
                self.said.emit(self.log.error or f"The log ended: {self.log.ended}.")
                self._sync()
                self.changed.emit()

    def stale(self):
        """Is the reading on show older than it should be while readings are being taken?"""
        return self.shown is not None and not self.hold and self.clock() - self.shown.time > STALE

    # ---- the app's own hold ----

    def on_show(self):
        """The reading the panel shows: the one the app holds, or the newest (Shown or None)."""
        return self.app_hold.item if self.app_hold.held else self.shown

    def _feed_hold(self, shown):
        digit = mr.digit(shown.reading, shown.function, shown.label)
        event = self.app_hold.feed(shown.time, shown.reading, shown, digit)
        if event == "held" and self.hold_beep:
            self._beep()
        if event:
            self.changed.emit()

    def set_app_hold(self, mode, delay=None):
        """User: the app's hold (meterhold.OFF, DELAYED, STABLE, AUTO). Nothing is sent."""
        self.app_hold.set_mode(mode, self.clock(), delay)
        self.changed.emit()

    def set_app_delay(self, seconds):
        """User: the seconds of Delayed (1 to 60); a hold that is Delayed counts down afresh."""
        if self.app_hold.mode == meterhold.DELAYED:
            self.app_hold.set_mode(meterhold.DELAYED, self.clock(), seconds)
        else:
            self.app_hold.delay = int(min(meterhold.DELAY_MAX, max(meterhold.DELAY_MIN, round(seconds))))
        self.changed.emit()

    def release_app_hold(self):
        """User: let go of the reading the app holds; it looks for the next one."""
        self.app_hold.release(self.clock())
        self.changed.emit()

    def set_hold_beep(self, on):
        if bool(on) != self.hold_beep:
            self.hold_beep = bool(on)
            self.changed.emit()

    # ---- the user's settings ----

    def _send(self, control, path, value, asked, then, later=None):
        """One set for a control: marked as waiting until `then(reply)` has taken the read-back in.
        With the combined reply the read-back is the next such reply: the control goes on waiting
        for it, and `later(said, reply)` says what it showed (said: meterread.Combined)."""
        why = self.why_not_set()
        if why:
            self.notes[control] = Note(f"not sent: {why}", False, time.perf_counter())
            self.changed.emit()
            return False
        started = time.perf_counter()

        def answered(reply, error, seconds):
            if error is None and later is not None and self.combined and self.polling:
                self._awaited[control] = (started, later, reply)
                return
            self.pending.pop(control, None)
            now = time.perf_counter()
            if error is not None:
                self.notes[control] = Note(str(error), False, now)
            else:
                try:
                    text = then(reply)
                    self.notes[control] = Note(f"read back {text} in {seconds:.1f} s", True, now)
                except mr.ReadError as e:
                    self.notes[control] = Note(str(e), False, now)
            self.changed.emit()
        try:
            self.client.set(path, value, answered)
        except ScopeLinkError as e:
            self.notes[control] = Note(f"not sent: {e}", False, time.perf_counter())
            self.changed.emit()
            return False
        self.pending[control] = asked
        self.notes.pop(control, None)
        self.changed.emit()
        return True

    def set_function(self, key):
        """User: measure this (dcv, acv, dca, aca, res, cont, diode, cap). A current function asks first."""
        function = mr.BY_KEY[key]
        if function.group == "current" and (self.function is None or self.function.group != "current"):
            if self.why_not_set():
                return self._send("function", function.path, function.word, function, None)
            if not self.confirm("Measure current?", CURRENT_QUESTION):
                return False

        def read_back(reply):
            found = mr.function_from(function.path, reply)
            if found is not self.function:
                self._new_quantity(found, "the function changed" if self.function is not None else "")
            if found is None:
                raise mr.ReadError(f"asked for {function.name}; the scope says it is in another function")
            return found.name + ("" if found is function else f" (asked for {function.name})")

        def later(said, reply):
            if said.function is None:
                raise mr.ReadError(f"asked for {function.name}; the scope says it is in a function this app does not "
                                   f"know ({said.function_text or 'not named'})")
            return said.function.name + ("" if said.function is function else f" (asked for {function.name})")
        return self._send("function", function.path, function.word, function, read_back, later)

    def _range_back(self, ranging):
        def read_back(reply):
            self._take_state("range", mr.RANGE, reply)
            self.ranging = ranging
            return mr.range_text(self.label)
        return read_back

    @staticmethod
    def _range_later(said, reply):
        return mr.range_text(said.label) + {True: ", automatic", False: ", manual"}.get(said.auto, "")

    def step_range(self):
        """User: the next manual range (the scope's Measure key in multimeter mode)."""
        if not self.why_not_set() and not mr.can_step_range(self.function, self.label):
            self.notes["range"] = Note("This function has no range to step through by hand.", False, time.perf_counter())
            self.changed.emit()
            return False
        return self._send("range", mr.RANGE, "ON", "next", self._range_back("manual"), self._range_later)

    def auto_range(self):
        """User: back to automatic ranging."""
        return self._send("range", mr.AUTO, "ON", "auto", self._range_back("auto"), self._range_later)

    def set_input(self, name):
        """User: the mV or the V input, the mA or the 10 A input. The scope is asked which function
        it is in first, and the command goes out only when it fits."""
        group = {"mV": "voltage", "V": "voltage", "mA": "current", "A": "current"}[name]
        word = name.upper()
        why = self.why_not_set()
        if why or self.function is None or self.function.group != group:
            self.notes["input"] = Note(f"not sent: {why or f'{name} is an input of the {group} functions only'}", False,
                                       time.perf_counter())
            self.changed.emit()
            return False
        if name in ("mA", "A") and not self.confirm(f"Change to the {name} input?",
                                                   "The current then flows through the other socket and shunt of the "
                                                   "meter. Move the red lead first; the mA input is for small currents "
                                                   "only. Change the input?"):
            return False
        cycle = self._cycle
        combined = self.combined

        def checked(value, error, seconds):
            self.pending.pop("input", None)
            try:
                if error is not None:
                    found = None
                elif combined:
                    line = parsers.parse_dmm_line(value)
                    found = mr.from_line(line).function if line.on else None
                else:
                    found = mr.function_from(mr.QUERY_OF_GROUP[group], value)
            except (mr.ReadError, parsers.ParseError):
                found = None
            if cycle != self._cycle or found is None or found.group != group:
                self.notes["input"] = Note(f"not sent: the scope is not in a {group} function any more", False,
                                           time.perf_counter())
                return self.changed.emit()

            def read_back(reply):
                self._take_state("range", mr.RANGE, reply)
                return mr.range_text(self.label)

            def later(said, reply):
                return (f"the {said.input} input, " if said.input else "") + mr.range_text(said.label)
            self._send("input", mr.RANGE, word, name, read_back, later)
        try:
            if combined:
                self.client.query(mr.COMBINED, checked, arg=mr.COMBINED_TEXT)
            else:
                self.client.query(mr.QUERY_OF_GROUP[group], checked)
        except ScopeLinkError as e:
            self.notes["input"] = Note(f"not sent: {e}", False, time.perf_counter())
            self.changed.emit()
            return False
        self.pending["input"] = name
        self.notes.pop("input", None)
        self.changed.emit()
        return True

    def set_hold(self, on):
        """User: HOLD on or off (the scope freezes its display; the panel its reading and numbers)."""
        def read_back(reply):
            self._take_state("hold", mr.HOLD, reply)
            return "ON" if self.hold else "OFF"

        def later(said, reply):
            if said.hold is None:
                raise mr.ReadError("the scope's reply does not say whether HOLD is on")
            return "ON" if said.hold else "OFF"
        return self._send("hold", mr.HOLD, "ON" if on else "OFF", bool(on), read_back, later)

    def set_rel(self, on):
        """User: REL on (readings relative to the one on show now) or off."""
        def read_back(reply):
            self._take_state("rel", mr.REL, reply)
            return f"reference {self.rel.text}" if self.rel is not None else "OFF"

        def later(said, reply):
            if said.rel is None:
                raise mr.ReadError("the scope's reply does not say whether REL is on")
            if not said.rel:
                return "OFF"
            if not self._take_reference(reply) and self.rel is mr.UNKNOWN_REFERENCE and not self._reference_asked:
                self._ask_reference()                       # (the command's own read-back was no reference)
            return f"reference {self.rel.text}" if self.rel is not None and self.rel.text else "ON"
        return self._send("rel", mr.REL, "ON" if on else "OFF", bool(on), read_back, later)

    def set_zero_counts(self, on):
        """User: readings of exactly 0 are zero (True), or may be an overload and stay out (False)."""
        if bool(on) != self.zero_counts:
            self.zero_counts = bool(on)
            self.changed.emit()

    # ---- the log ----

    def start_log(self, path=None, interval=None, band=None, duration=None):
        """User: start writing readings to a new CSV file. False when it could not be started.
        interval, band, duration: the log's choices (meterlog), else the panel's (log_interval,
        log_band, log_duration); duration a key of meterlog.DURATIONS or seconds."""
        if self.log.running:
            return False
        why = self.why_idle()
        if why:
            self.said.emit(f"The log was not started. {why}")
            return False
        now = self.clock()
        path = path or meterlog.default_path(datetime.datetime.fromtimestamp(now), self.log_dir)
        duration = self.log_duration if duration is None else duration
        seconds = meterlog.DURATION_SECONDS[duration] if isinstance(duration, str) else float(duration)
        if not self.log.start(path, interval or self.log_interval, now, self.zero_counts or self.combined,
                              band=band or self.log_band, duration=seconds):
            self.said.emit(self.log.error)
            self.changed.emit()
            return False
        self.log_interval, self.log_band = self.log.interval, self.log.band
        self._house.start()
        self.changed.emit()
        return True

    def stop_log(self):
        """User: stop the log; the file is finished and closed. Readings go on only while the panel is on show."""
        if not self.log.running:
            return
        self.log.stop(self.clock())
        self._sync()
        self.changed.emit()

    def open_log(self, path):
        """User: look at a log file. False, with a word why, when it is none."""
        try:
            opened = meterlog.load(path)
            self.replay, self.replay_file = meterlog.replay(opened), opened
        except (OSError, ValueError) as e:
            self.said.emit(f"That file could not be opened as a multimeter log: {e}")
            return False
        self.changed.emit()
        return True

    def close_log(self):
        self.replay = self.replay_file = None
        self.changed.emit()

    def shutdown(self):
        """The app ends: finish the log file and stop asking."""
        self.wanted = False
        if self.log.running:
            self.log.stop(self.clock())
        self._sync()
        self._timer.stop()
        self._house.stop()
