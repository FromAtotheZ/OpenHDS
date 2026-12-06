"""The Bode page's controller: sweeps the scope's generator over a log grid of frequencies and
measures CH1 (the circuit's input, on Gen Out) against CH2 (its output) at each, then puts the scope
back as it was. The arithmetic is scopeapp.bode; this drives the scope through the app's client and
its gate (scopelink), as tools/bode.py drives it from the command line.

It runs only between a user's Start and the end of the sweep (or Stop), and it is the one part of
the app that switches the generator output on as part of a run: so it asks first, says what it
holds changed (`changes`), and puts it back at the end.

    read       :MODe? (oscilloscope mode, or nothing happens), the generator (waveform, frequency,
               amplitude, offset, load, output), both channels (on, probe, V/div), the timebase, the
               trigger (source, sweep, level, run state) and the :DECode? report (memory source)
    check      the generator must play Sine. A waveform is never sent from here: on this scope
               `:FUNCtion <name>` switches the output ON (the Generator page has the safe way, and
               says what it does). The amplitude must fit the load and the offset (genparams)
    ask        "Switch the generator output on?": nothing has been sent before the answer
    prepare    each setting that differs, the old value written down first: the amplitude, CH1 and
               CH2 on, the trigger on CH1 at the generator's offset (the middle of the sine),
               :MEMory BOTH, and the output ON last
    each point :FUNCtion:FREQuency f (its read-back is the frequency played); the timebase that puts
               PERIODS periods on the screen (the scope is let run first, :TRIGger:SWEep AUTo: a
               stopped scope only zooms inside its record); a wait of settle_periods periods (the
               circuit settles); V/div per channel; :TRIGger:SWEep SINGle; the header until STOP;
               :MEMory? - both channels in one read. A trace that runs off or is small gets
               another V/div and the shot is taken again (TRIES shots at most); then `repeats`
               shots are averaged (bode.average)
    restore    in this order: the output OFF (it drives a circuit: first), the sweep to Auto (the
               scope runs: the old timebase may be slower), frequency, amplitude, timebase, V/div,
               channels off again, trigger source and level, the memory source, the sweep mode, and
               the run state as it was (`:RUNNing RUN` / `STOP` after asking :TRIGger:STATus?)

The channel positions, couplings and probes are not touched: the V/div is chosen with the trace's
zero line where the user has it. If the link is lost in the middle, nothing can be put back:
`left_changed` says what was left changed, and nothing is tried later by itself.
"""
import csv
import datetime
import math
import os
import re
import time

import numpy as np

from PySide6 import QtCore

from scopelink import models, parsers
from scopelink.errors import ForeignDevice, LinkClosed, LinkLost, ScopeLinkError

from . import bode, genparams as gp, instmode, units
from .capture import Capture

HEAD = ":DATa:WAVe:SCReen:HEAD"
PERIODS = 8                         # periods on the screen's 12 divisions at least
STEPS = (0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1.0, 2.0, 5.0, 10.0)        # V/div of the ADC; times the probe at the tip
PROBE = {"1X": 1, "10X": 10, "100X": 100, "1000X": 1000, "10000X": 10000}
TRIES = 4                           # shots of one frequency to find V/div that fit
FIT_DIVS = 3.5                      # the first V/div: the sine's peaks this many divisions from the zero line
LOOK_TIMEOUT = 2.0                  # seconds a single shot may take, plus 20 divisions of the timebase
SWEEPS = {"AUTo": "Auto", "NORMal": "Normal", "SINGle": "Single", "DIFF": "CH1 − CH2"}
IDLE, READING, ASKING, PREPARING, SWEEPING, RESTORING = "idle", "reading", "asking", "preparing", "sweeping", "restoring"
SOURCES = {"CH1": "CH1", "CH2": "CH2", "CH1-CH2": "DIFF"}              # src= of the report -> the :MEMory word
_GONE = (LinkLost, LinkClosed, ForeignDevice)
READ = (instmode.PATH, gp.WAVE, ":FUNCtion:FREQuency", ":FUNCtion:AMPLitude", ":FUNCtion:OFFSet", gp.LOAD, gp.OUTPUT,
        ":CH1:DISPlay", ":CH2:DISPlay", ":CH1:PROBe", ":CH2:PROBe", ":CH1:SCALe", ":CH2:SCALe", ":HORizontal:SCALe",
        ":TRIGger:SOURce", ":TRIGger:SWEep", ":TRIGger:EDGe:LEVel", ":TRIGger:STATus", ":DECode")
# what is put back, in this order (the output first; V/div while the channels are still on)
RESTORE_ORDER = (gp.OUTPUT, ":FUNCtion:FREQuency", ":FUNCtion:AMPLitude", ":HORizontal:SCALe", ":CH1:SCALe",
                 ":CH2:SCALe", ":CH1:DISPlay", ":CH2:DISPlay", ":TRIGger:SOURce", ":TRIGger:EDGe:LEVel", ":MEMory",
                 ":TRIGger:SWEep")
NAMES = {gp.OUTPUT: "generator output", ":FUNCtion:FREQuency": "generator frequency",
         ":FUNCtion:AMPLitude": "generator amplitude", ":HORizontal:SCALe": "timebase", ":CH1:SCALe": "CH1 V/div",
         ":CH2:SCALe": "CH2 V/div", ":CH1:DISPlay": "CH1", ":CH2:DISPlay": "CH2", ":TRIGger:SOURce": "trigger source",
         ":TRIGger:EDGe:LEVel": "trigger level", ":MEMory": "memory read-out", ":TRIGger:SWEep": "sweep"}


_VOLTS = re.compile(r"\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*([pnumkMG]?)V?\s*")
_SI = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "": 1.0, "k": 1e3, "M": 1e6, "G": 1e9}


def _volts(text):
    """`800mV`, `0.00pV`, `1e+00` in volts; None for anything else."""
    m = _VOLTS.fullmatch(text or "")
    return float(m.group(1)) * _SI[m.group(2)] if m else None


def _seconds(text):
    """A timebase as the table spells it (`2.0ms`) in seconds."""
    number, unit = float(text.rstrip("nums")), text.lstrip("0123456789.")
    return number * {"ns": 1e-9, "us": 1e-6, "ms": 1e-3, "s": 1.0}[unit]


class BodeSweep(QtCore.QObject):
    changed = QtCore.Signal()
    said = QtCore.Signal(str)

    def __init__(self, client, confirm, blocked=None, hold=None, release=None, parent=None, settle_periods=3.0,
                 settle_min=0.05, look_gap=0.0):
        super().__init__(parent)
        self.client, self.confirm = client, confirm
        self._blocked = blocked or (lambda: "")
        self._hold, self._release = hold or (lambda: None), release or (lambda: None)
        self.settle_periods, self.settle_min, self.look_gap = settle_periods, settle_min, look_gap
        self.settings = bode.Settings()
        self.phase = IDLE
        self.points = []                # bode.Point of the sweep, in its order
        self.analysis = bode.Analysis()
        self.why = ""                   # how the last sweep ended ("" when it ran to the end)
        self.problems = []              # what went wrong on the way (a setting not put back, ...)
        self.left_changed = []          # what the scope was left with when the link was lost
        self.before = {}                # what the scope said before the sweep: path -> reply
        self.held = {}                  # what is changed now: path -> the value to put back
        self.started = self.ended = None
        self.frequencies = []
        self._run = 0
        self._stop_asked = False
        self._k = 0                     # the point being measured
        self._shots = []
        self._tries = 0
        self._played = None             # the frequency the generator read back for this point
        self._tb = None                 # the timebase set (text)
        self._vdiv = [None, None]       # index into the channel's steps: wanted ...
        self._vdiv_sent = [None, None]  # ... and set on the scope
        self._shooting = False          # single shots have been armed: the run state is to be put back
        self._steps = [STEPS, STEPS]    # V/div at the tip per channel (with its probe)
        self._head = None
        self._pairs = True
        self._parts = []
        self._look_until = 0.0
        self._timer = QtCore.QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._timed)
        self._timed_step = None
        self._restore_queue = []
        client.stateChanged.connect(lambda state, reason: self._link_changed(state))

    # ---- the public side ----

    @property
    def running(self):
        return self.phase != IDLE

    @property
    def output_on(self):
        """Is the generator output on while the sweep has the scope (switched on by it, or on before)?"""
        return self.running and (gp.OUTPUT in self.held or self._text(gp.OUTPUT) == "ON")

    @property
    def changes(self):
        """What the sweep holds changed on the scope right now, as words for the page."""
        out = []
        for path in RESTORE_ORDER:
            if path in self.held:
                was = self.held[path]
                if path == gp.OUTPUT:
                    out.append(f"generator output ON (was {was})")
                elif path in (":CH1:DISPlay", ":CH2:DISPlay"):
                    out.append(f"{NAMES[path]} on (was off)")
                else:
                    out.append(f"{NAMES[path]} (was {self._shown(path, was)})")
        return out

    @staticmethod
    def _shown(path, value):
        """A value as read before the sweep, in the page's words."""
        text = value.strip() if isinstance(value, str) else str(value)
        try:
            if path == ":FUNCtion:FREQuency":
                return units.hertz(float(text))
            if path == ":FUNCtion:AMPLitude":
                return gp.show("amp", float(text))
            if path == ":HORizontal:SCALe":
                return f"{units.seconds(float(text))}/div"
            if path in (":CH1:SCALe", ":CH2:SCALe", ":TRIGger:EDGe:LEVel"):
                volts = _volts(text)
                return units.volts(volts) + ("/div" if "SCAL" in path else "") if volts is not None else text
        except ValueError:
            pass
        return SWEEPS.get(text, text)

    def why_not(self, settings=None):
        """Why a sweep cannot start now, or ""."""
        if self.running:
            return "A sweep is running."
        if not self.client.connected:
            return "No scope connected."
        ident = self.client.identity
        if not models.has_generator(ident):
            return f"The {getattr(ident, 'display_name', '') or 'scope'} has no signal generator."
        if not self.client.patch:
            return ("The sweep reads both channels' records with :MEMory?, which only the patched firmware has "
                    "(not the stock firmware, nor safe mode).")
        return self._blocked() or (settings or self.settings).problem()

    def start(self, settings=None):
        """User: sweep. False when it cannot start (the reason is said); the question about the
        output comes once the scope has been read."""
        settings = settings or self.settings
        why = self.why_not(settings)
        if why:
            self.why = why
            self.said.emit(why)
            self.changed.emit()
            return False
        self.settings = settings
        self._run += 1
        self.points, self.analysis, self.problems, self.left_changed = [], bode.Analysis(), [], []
        self.before, self.held, self.why = {}, {}, ""
        self._stop_asked = self._shooting = False
        self._tb, self._vdiv, self._vdiv_sent, self._pairs = None, [None, None], [None, None], True
        self.started, self.ended = datetime.datetime.now(), None
        self.frequencies = [float(f) for f in bode.grid(settings.start, settings.stop, settings.points)]
        self._set_phase(READING)
        self._hold()
        left = [len(READ)]
        run = self._run

        def answer(path, value, error):
            if run != self._run:
                return
            if isinstance(error, _GONE):
                return self._lost(error)
            self.before[path] = None if error is not None else value
            left[0] -= 1
            if left[0] == 0:
                self._read_done()
        try:
            for path in READ:
                self.client.query(path, lambda value, error, seconds, path=path: answer(path, value, error))
        except ScopeLinkError as e:
            self._end(f"The scope could not be read: {e}")
        return True

    def stop(self):
        """User: stop after the step in flight and put the scope back."""
        if not self.running or self._stop_asked:
            return
        self._stop_asked = True
        if self.phase == SWEEPING and self._timer.isActive():
            self._timer.stop()
            self._restore()

    def shutdown(self):
        """The app ends: a running sweep is stopped and given a moment to put things back."""
        if self.running:
            self.stop()
            end = time.perf_counter() + 5.0
            app = QtCore.QCoreApplication.instance()
            while self.running and time.perf_counter() < end and app is not None:
                app.processEvents()
                time.sleep(0.005)
        self._timer.stop()

    # ---- plumbing ----

    def _set_phase(self, phase):
        self.phase = phase
        self.changed.emit()

    def _guard(self, then):
        run = self._run

        def callback(value, error, seconds):
            if run != self._run or self.phase == IDLE:
                return
            if isinstance(error, _GONE):
                return self._lost(error)
            then(value, error)
        return callback

    def _ask(self, path, then, failed=None):
        try:
            self.client.query(path, self._guard(then))
        except ScopeLinkError as e:
            (failed or self._abort)(str(e))

    def _send(self, path, value, then, confirmed=False, failed=None):
        """One set; failed(why) when it cannot even be sent (else the sweep is aborted)."""
        try:
            self.client.set(path, value, self._guard(then), confirmed=confirmed)
        except ScopeLinkError as e:
            (failed or self._abort)(f"{path} {value} was not sent: {e}")

    def _change(self, path, value, then, confirmed=False):
        """A setting the sweep changes: what it was is written down before it is sent."""
        if path not in self.held:
            self.held[path] = self.before.get(path)
        self._send(path, value, then, confirmed)

    def _wait(self, seconds, step):
        self._timed_step = step
        self._timer.start(max(0, int(seconds * 1000)))

    def _timed(self):
        step, self._timed_step = self._timed_step, None
        if step is not None and self.running:
            step()

    def _link_changed(self, state):
        if state != "connected" and self.running:
            self._lost(LinkLost(f"the link is {state}"))

    def _lost(self, error):
        self.left_changed = self.changes
        self.held.clear()
        self._end(f"The link was lost: {error}. What the sweep had changed could not be put back.")

    def _abort(self, why):
        """Something went wrong while the link is still up: put back what was changed."""
        self.problems.append(why)
        if self.phase == RESTORING:
            return
        self.why = why
        self._restore()

    def _end(self, why=""):
        self._timer.stop()
        self._run += 1
        self.why = why or self.why
        self.ended = datetime.datetime.now()
        if self.why:
            self.said.emit(self.why)
        self.phase = IDLE
        self._release()
        self.changed.emit()

    # ---- read, check, ask ----

    def _text(self, path):
        value = self.before.get(path)
        return value.strip() if isinstance(value, str) else None

    def _read_done(self):
        missing = [path for path in READ if path != ":DECode" and self._text(path) is None]
        if missing:
            return self._end(f"The scope did not answer {', '.join(p + '?' for p in missing)}: what the sweep would "
                             f"change could not be written down. Nothing was changed.")
        mode = self._text(instmode.PATH)
        if mode != instmode.OSC:
            return self._end(f"The scope is in {instmode.name(mode)} mode: the sweep needs oscilloscope mode (the "
                             f"switch is at the top of the page). Nothing was changed.")
        try:
            wave = gp.parse_reply(gp.WAVE, self.before.get(gp.WAVE))
            state = {key: gp.parse_reply(path, self.before.get(path))
                     for key, path in (("amp", ":FUNCtion:AMPLitude"), ("offset", ":FUNCtion:OFFSet"), ("load", gp.LOAD),
                                       ("out", gp.OUTPUT))}
        except (gp.ReplyError, ScopeLinkError, ValueError, TypeError) as e:
            return self._end(f"The scope's settings could not be read ({e}). Nothing was changed.")
        if wave.kind != "sine":
            return self._end(f"The generator plays {wave.name}. The sweep needs Sine, and does not choose it itself: "
                             f"on this scope a waveform sent over USB switches the output on. Choose Sine on the "
                             f"Generator page (it asks, and switches the output off again), then start the sweep. "
                             f"Nothing was changed.")
        amp = gp.tidy("amp", self.settings.amplitude)
        refusal = gp.check("amp", amp, {**state, "wave": wave})
        if refusal:
            return self._end(f"Amplitude: {refusal} Nothing was changed.")
        for n, ch in enumerate(("CH1", "CH2")):
            factor = PROBE.get(self._text(f":{ch}:PROBe") or "", 1)
            self._steps[n] = tuple(s * factor for s in STEPS)
            now = _volts(self._text(f":{ch}:SCALe"))                    # V/div as it is: not sent again
            self._vdiv_sent[n] = next((k for k, v in enumerate(self._steps[n])
                                       if now is not None and abs(v - now) <= 1e-6 * v), None)
        self._amp, self._offset, self._load = amp, state["offset"], state["load"]
        if self._stop_asked:
            return self._end("Stopped before anything was changed.")
        self._set_phase(ASKING)
        question = self.question(amp, state["out"])
        answer = self.confirm("Switch the generator output on?", question)
        if not self.running:
            return                                          # (the link went while the question was open)
        if not answer:
            return self._end("The sweep was not started: the output stays as it was. Nothing was changed.")
        if self._stop_asked:
            return self._end("Stopped before anything was changed.")
        self._prepare()

    def question(self, amp, out):
        s = self.settings
        what = (f"a sine of {gp.show('amp', amp)} around {gp.show('offset', self._offset)} from {units.hertz(s.start)} "
                f"to {units.hertz(s.stop)} ({s.points} points), worked out for {gp.show_load(self._load)}")
        lead = ("The generator output is on already and stays on during the sweep" if out else
                "The sweep switches the generator output on")
        return (f"{lead}: Gen Out then drives whatever is connected to it with {what}. It also sets the timebase, "
                f"V/div of CH1 and CH2 (both on), the trigger (CH1, Single) and the memory read-out, and puts all of it "
                f"back afterwards, the output first. Go on?")

    # ---- prepare ----

    def _prepare(self):
        self._set_phase(PREPARING)
        steps = []
        if abs(float(self.before[":FUNCtion:AMPLitude"]) - self._amp) > 1e-9:
            steps.append((":FUNCtion:AMPLitude", self._amp))
        for ch in ("CH1", "CH2"):
            if self._text(f":{ch}:DISPlay") != "ON":
                steps.append((f":{ch}:DISPlay", "ON"))
        if self._text(":TRIGger:SOURce") != "CH1":
            steps.append((":TRIGger:SOURce", "CH1"))
        level = _volts(self._text(":TRIGger:EDGe:LEVel"))
        if self._text(":TRIGger:SOURce") != "CH1" or level is None or abs(level - self._offset) > 1e-6:
            steps.append((":TRIGger:EDGe:LEVel", self._offset))         # the middle of the sine on CH1
        try:
            source = SOURCES.get(parsers.parse_decode_report(self.before.get(":DECode")).source) or "CH1"
        except (ScopeLinkError, AttributeError, TypeError):
            source = "CH1"
        self.before[":MEMory"] = source
        steps.append((":MEMory", "BOTH"))
        if self._text(gp.OUTPUT) != "ON":
            steps.append((gp.OUTPUT, "ON"))                             # last: nothing drives the circuit before
        self._queue = steps
        self._prepare_next()

    def _prepare_next(self, value=None, error=None):
        if error is not None:
            return self._abort(f"Preparing the sweep: {error}")
        if self._stop_asked:
            return self._restore()
        if not self._queue:
            self._k = 0
            self._set_phase(SWEEPING)
            return self._point()
        path, value = self._queue.pop(0)
        self._change(path, value, self._prepare_next, confirmed=path == gp.OUTPUT)
        self.changed.emit()

    # ---- one point ----

    def _point(self):
        if self._stop_asked:
            return self._restore()
        if self._k >= len(self.frequencies):
            self.why = ""
            return self._restore()
        self._shots, self._tries = [], 0
        self._change(":FUNCtion:FREQuency", self.frequencies[self._k], self._frequency_set)

    def _frequency_set(self, value, error):
        if error is not None:
            return self._abort(f"The frequency {units.hertz(self.frequencies[self._k])} was not taken: {error}")
        try:
            self._played = float(value)
        except (TypeError, ValueError):
            self._played = self.frequencies[self._k]
        tb = self._timebase(self._played)
        if tb != self._tb:
            self._tb = tb
            return self._change(":TRIGger:SWEep", "AUTo",
                                lambda v, e: self._change(":HORizontal:SCALe", tb, self._timebase_set))
        self._settle()

    def _timebase(self, freq):
        timebases = getattr(getattr(self.client.identity, "spec", None), "timebases", None) or models.TIMEBASES_1NS
        return next((t for t in timebases if 12 * _seconds(t) >= PERIODS / freq), timebases[-1])

    def _timebase_set(self, value, error):
        if error is not None:
            return self._abort(f"The timebase {self._tb} was not taken: {error}")
        self._settle()

    def _settle(self):
        self._wait(max(self.settle_min, self.settle_periods / self._played if self._played else 0.0), self._vdivs)

    def _first_vdiv(self, n):
        """V/div for the first shot of a channel: from the generator's amplitude and offset (CH2
        keeps what the points before it found: the gain changes little from one to the next)."""
        steps = self._steps[n]
        reach = abs(self._offset) + self._amp / 2
        return next((k for k, s in enumerate(steps) if reach <= FIT_DIVS * s), len(steps) - 1)

    def _vdivs(self, index=0):
        """Send V/div to the channels whose V/div on the scope is not the one wanted, then arm."""
        if self._stop_asked:
            return self._restore()
        for n in range(index, 2):
            if self._vdiv[n] is None:
                self._vdiv[n] = self._first_vdiv(n)
            if self._vdiv_sent[n] != self._vdiv[n]:
                path = f":CH{n + 1}:SCALe"
                return self._change(path, self._steps[n][self._vdiv[n]], lambda v, e, n=n: self._vdiv_set(n, v, e))
        self._arm()

    def _vdiv_set(self, n, value, error):
        if error is not None:
            return self._abort(f"CH{n + 1} V/div was not taken: {error}")
        self._vdiv_sent[n] = self._vdiv[n]
        self._vdivs(n + 1)

    def _arm(self):
        self._shooting = True
        self._change(":TRIGger:SWEep", "SINGle", self._armed)

    def _armed(self, value, error):
        if error is not None:
            return self._abort(f"The single shot could not be armed: {error}")
        self._look_until = time.perf_counter() + LOOK_TIMEOUT + 20 * _seconds(self._tb)
        self._look()

    def _look(self):
        if self._stop_asked:
            return self._restore()
        self._ask(HEAD, self._looked)

    def _looked(self, value, error):
        if error is not None:
            return self._abort(f"The scope's header could not be read: {error}")
        try:
            head = parsers.parse_head(value)
        except ScopeLinkError as e:
            return self._abort(f"The scope's header was not understood: {e}")
        if head.run_status == "STOP":
            self._head = head
            if self._pairs:
                return self._ask(":MEMory", self._record)
            self._parts = []
            return self._send(":MEMory", "CH1", self._single_selected)
        if time.perf_counter() > self._look_until:
            return self._point_done(note="no trigger: CH1 did not cross the trigger level (is Gen Out on CH1?)")
        self._wait(self.look_gap, self._look)

    def _record(self, value, error):
        if error is not None:
            return self._abort(f"The record could not be read: {error}")
        raw = np.frombuffer(bytes(value), dtype=np.int8)
        depth = self._head.depth
        if len(raw) == 2 * depth:
            return self._shot(raw[0::2].copy(), raw[1::2].copy(), "pair")
        if len(raw) == depth:                               # this firmware does not know :MEMory BOTH
            self._pairs = False
            self._parts = []
            return self._send(":MEMory", "CH1", self._single_selected)
        self._abort(f"The scope sent {len(raw)} samples for a depth of {depth}.")

    def _single_selected(self, value, error):
        if error is not None:
            return self._abort(f"The record could not be read: {error}")
        self._ask(":MEMory", self._single_read)

    def _single_read(self, value, error):
        if error is not None:
            return self._abort(f"The record could not be read: {error}")
        self._parts.append(np.frombuffer(bytes(value), dtype=np.int8).copy())
        if len(self._parts) == 1:
            return self._send(":MEMory", "CH2", self._single_selected)
        self._shot(self._parts[0], self._parts[1], "single")

    def _shot(self, ch1, ch2, read):
        capture = Capture.from_head(self._k + 1, datetime.datetime.now(), self._head, ch1, ch2, read)
        self._tries += 1
        moved = False
        if self._tries < TRIES:
            for n, codes in enumerate((ch1, ch2)):
                zero = capture.channels[n].offset
                better = bode.next_vdiv(codes[:capture.valid], zero, self._steps[n], self._vdiv[n])
                if better != self._vdiv[n]:
                    self._vdiv[n] = better
                    moved = True
        if moved:
            return self._vdivs()                            # (again, with V/div that fit)
        shot = bode.measure(capture, self._played)
        self._shots.append(shot)
        if len(self._shots) < self.settings.repeats:
            return self._arm()
        note = "clipped" if any(any(s.clipped) for s in self._shots) else ""
        self._point_done(note)

    def _point_done(self, note=""):
        point = bode.average(self._played, self._shots, note)
        self.points.append(point)
        self.analysis = bode.analyse(self.points)
        self._k += 1
        self.changed.emit()
        self._point()

    # ---- put back ----

    def _restore(self):
        if self.phase == RESTORING:
            return
        self._set_phase(RESTORING)
        self._timer.stop()
        if self._stop_asked and not self.why:
            self.why = f"The sweep was stopped after {len(self.points)} of {len(self.frequencies)} points."
        queue = []
        if gp.OUTPUT in self.held:
            queue.append((gp.OUTPUT, self.held[gp.OUTPUT]))
        if ":TRIGger:SWEep" in self.held:
            queue.append((":TRIGger:SWEep", "AUTo"))        # the scope runs: a slower timebase is taken again
        for path in RESTORE_ORDER[1:]:
            if path in self.held and path != gp.OUTPUT:
                queue.append((path, self.held[path]))
        self._restore_queue = [(p, v.strip() if isinstance(v, str) else v) for p, v in queue if v is not None]
        self._restore_next()

    def _restore_next(self, value=None, error=None, last=None):
        if error is not None and last is not None:
            self.problems.append(f"{NAMES.get(last, last)} could not be put back: {error}")
        if last is not None and not self._restore_queue_has(last):
            self.held.pop(last, None)
        if not self._restore_queue:
            if not self._shooting:
                return self._finish()
            return self._ask(":TRIGger:STATus", self._status_back,
                             failed=lambda why: self._finish(ScopeLinkError(why)))
        path, value = self._restore_queue.pop(0)
        self._send(path, value, lambda v, e, path=path: self._restore_next(v, e, path),
                   failed=lambda why, path=path: self._restore_next(None, why, path))      # (and on with the rest)
        self.changed.emit()

    def _restore_queue_has(self, path):
        return any(p == path for p, _ in self._restore_queue)

    def _status_back(self, value, error):
        was_stopped = (self._text(":TRIGger:STATus") or "") == "STOP"
        sweep = self._text(":TRIGger:SWEep")
        if error is not None:
            self.problems.append(f"the run state could not be checked: {error}")
            return self._finish()
        stopped = value.strip() == "STOP"
        if was_stopped and not stopped:
            return self._send(":RUNNing", "STOP", lambda v, e: self._finish(e))
        if not was_stopped and stopped and sweep != "SINGle":
            return self._send(":RUNNing", "RUN", lambda v, e: self._finish(e))
        self._finish()

    def _finish(self, error=None):
        if error is not None:
            self.problems.append(f"the run state could not be put back: {error}")
        self.held.clear()
        if self.problems and not self.why:
            self.why = "The sweep ended; " + "; ".join(self.problems) + "."
        self._end(self.why)

    # ---- a file ----

    def export(self, path):
        """Write the points and the figures to a CSV file. Raises OSError."""
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        s, a = self.settings, self.analysis
        with open(path, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f, lineterminator="\n")
            w.writerow(("# Scope bench Bode sweep", 1))
            w.writerow(("# started", self.started.isoformat(timespec="seconds") if self.started else ""))
            for key, value in (("start_hz", s.start), ("stop_hz", s.stop), ("points", s.points),
                               ("amplitude_vpp", s.amplitude), ("repeats", s.repeats)):
                w.writerow((f"# {key}", f"{value:g}"))
            w.writerow(("freq_hz", "gain_db", "phase_deg", "ch1_vpp", "ch2_vpp", "repeats", "weak", "note"))
            for p in self.points:
                w.writerow((f"{p.freq:.6g}", _g(p.gain), _g(p.phase), _g(p.v1), _g(p.v2), p.repeats,
                            "weak" if p.weak else "", p.note))
            for key, value in (("reference_db", a.reference), ("f1_hz", a.f1), ("f2_hz", a.f2), ("notch_hz", a.notch),
                               ("notch_db", a.notch_depth), ("centre_hz", a.centre), ("crossover_hz", a.crossover),
                               ("phase_margin_deg", a.phase_margin), ("phase_crossover_hz", a.phase_crossover),
                               ("gain_margin_db", a.gain_margin)):
                if value is not None:
                    w.writerow((f"# {key}", _g(value)))


def _g(value):
    return "" if value is None or not math.isfinite(value) else f"{value:.6g}"

