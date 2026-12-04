"""The Generator panel's controller: what the scope says its generator is set to, and the user's
changes to it, one command each with its read-back.

Reading. `refresh()` asks the fourteen questions that describe the generator (waveform, eleven
parameters, load, output); `watch(True)` keeps asking for waveform and output every second and for
everything every fifth, so a key pressed on the scope shows up here. Questions only. The generator
answers and acts in every mode of the scope (scpi.md 3.7), so none of this waits for generator mode.

Setting. Every method below is a user's action and sends one command:

  request / request_text   a parameter. The value is checked against the limits of this model first
                           (genparams.check) and not sent when it is outside: the scope would only
                           beep and keep the old value. What the scope reads back is the value shown,
                           and the note says so when it differs from what was asked. Then everything
                           is read again, because one parameter moves others (period with
                           frequency, high and low with amplitude, width with duty).
  set_load                 High Z or ohms; the scope rescales amplitude and offset with it.
  set_output               the output. ON asks first.
  set_wave                 the waveform. The scope switches its output ON with every waveform it is
                           given over USB (scpi.md 6.10). The question says so; and when the output
                           was off, the same click sends `:CHANnel OFF` right after the waveform, so
                           the output is on for a moment only - also said before, and noted after.
                           When the output state was not known, nothing is sent after it.
  bus_signal               one of the firmware's test frames (`:DECode GEN DMX|RDM|INV|OFF`). The
                           scope has no reply that says what its generator plays, so `bus` is what
                           this app sent and when, nothing more.

Nothing here changes the scope's mode.
"""
import datetime
import time
from dataclasses import dataclass

from PySide6 import QtCore

from scopelink import models
from scopelink.errors import ScopeLinkError

from . import genparams as gp

BUS_PATH = ":DECode"
BUS_SIGNALS = (
    ("DMX", "DMX frame", "A DMX512 frame every 8.2 ms: break, mark, start code 0 and 180 slots, slot k holding the value k."),
    ("RDM", "RDM discovery", "An RDM discovery request (DISC_UNIQUE_BRANCH over the whole address range) every 8.2 ms, "
                             "idle high as on a bus."),
    ("INV", "DMX frame, inverted", "The same DMX frame with its two levels swapped, as a line probed the wrong way round "
                                   "looks: for trying the polarity detection."),
    ("OFF", "Normal waveform", "Ends the test frame: the scope loads the waveform that is set above again."),
)
BUS_NAMES = {word: name for word, name, _ in BUS_SIGNALS}


@dataclass
class Note:
    text: str
    ok: bool
    when: float


@dataclass
class Bus:
    """The last test frame this app asked for."""
    word: str
    when: datetime.datetime
    confirmed: bool = False         # the command went out and the scope answered after it
    doubt: str = ""                 # why it may no longer be playing


class Generator(QtCore.QObject):
    changed = QtCore.Signal()
    said = QtCore.Signal(str)

    def __init__(self, client, confirm, blocked=None, parent=None, period=1.0):
        super().__init__(parent)
        self.client, self.confirm = client, confirm
        self._blocked = blocked or (lambda: "")
        self.values = {}                # wave, load, out and the parameter keys, each as the scope last said
        self.pending = {}               # control -> what was asked for, until the read-back is in
        self.notes = {}                 # control -> Note
        self.reading = False            # a full read is on its way
        self.read_at = None             # when the last full read was complete (time.time())
        self.problem = ""
        self.bus = None
        self._generation = 0
        self._ticks = 0
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(int(period * 1000))
        self._timer.timeout.connect(self._tick)
        client.stateChanged.connect(self._link_changed)

    # ---- reading ----

    def absent(self):
        """Why this scope has no generator to show, or "": the model the scope said it is has none
        (scopelink.models). Also while it is not connected: the last scope seen had none."""
        ident = getattr(self.client, "identity", None)
        if models.has_generator(ident):
            return ""
        return f"The {ident.display_name} has no signal generator."

    def why_not(self):
        """Why the generator cannot be read or set now, or ""."""
        if not self.client.connected:
            return "No scope connected."
        return self.absent() or self._blocked()

    def watch(self, on):
        if on and not self._timer.isActive():
            self._ticks = 0
            self._timer.start()
            self.refresh()
        elif not on:
            self._timer.stop()

    def _tick(self):
        self._ticks += 1
        if self.why_not() or self.pending:
            return
        if self._ticks % 5 == 0:
            self.refresh()
        elif not self.reading:
            self._read((gp.WAVE, gp.OUTPUT))

    def _link_changed(self, state, reason):
        if state != "connected":
            self._generation += 1
            self.reading = False
            self.pending.clear()
        elif self._timer.isActive():
            self.refresh()
        self.changed.emit()

    def refresh(self):
        """Ask the scope for everything about its generator. False when it cannot be asked now."""
        if self.why_not():
            return False
        self._generation += 1
        self.reading = True
        self._read(gp.EVERYTHING, full=True)
        self.changed.emit()
        return True

    def _read(self, paths, full=False):
        generation, left = self._generation, [len(paths)]

        def answer(path, value, error):
            if generation != self._generation:
                return
            if error is None:
                try:
                    self._take(path, value)
                    self.problem = ""
                except gp.ReplyError as e:
                    self.problem = str(e)
            else:
                self.problem = str(error)
            left[0] -= 1
            if left[0] == 0:
                if full:
                    self.reading = False
                    self.read_at = time.time()
                self.changed.emit()
        try:
            for path in paths:
                self.client.query(path, lambda value, error, seconds, path=path: answer(path, value, error))
        except ScopeLinkError as e:
            self.problem, self.reading = str(e), False
            self.changed.emit()

    def _take(self, path, reply):
        key = {gp.WAVE: "wave", gp.LOAD: "load", gp.OUTPUT: "out"}.get(path) or next(p.key for p in gp.PARAMS if p.path == path)
        value = gp.parse_reply(path, reply)
        self.values[key] = value
        return key, value

    def value(self, key):
        return self.values.get(key)

    def text(self, key):
        """A value as the panel prints it."""
        value = self.values.get(key)
        if key == "wave":
            return value.name if value is not None else "–"
        if key == "load":
            return gp.show_load(value)
        if key == "out":
            return "–" if value is None else "ON" if value else "OFF"
        return gp.show(key, value)

    def limits_text(self, key):
        try:
            return gp.limits(key, self.values).text
        except (gp.NotKnown, KeyError):
            return ""

    # ---- the user's changes ----

    def _note(self, control, text, ok=False):
        self.notes[control] = Note(text, ok, time.perf_counter())
        self.changed.emit()

    def _send(self, control, path, value, asked, shown_asked, then=None, confirmed=False):
        """One set: the control waits until the read-back is in; then(key, value) may follow it up."""
        def answered(reply, error, seconds):
            self.pending.pop(control, None)
            if error is not None:
                return self._note(control, str(error))
            try:
                key, got = self._take(path, reply)
            except gp.ReplyError as e:
                return self._note(control, str(e))
            text = f"read back {self.text(key)} in {seconds * 1000:.0f} ms"
            if self.text(key) != shown_asked:
                text += f": the scope kept its own value (asked for {shown_asked})"
            self.notes[control] = Note(text, self.text(key) == shown_asked, time.perf_counter())
            if self.bus is not None and self.bus.word != "OFF" and not self.bus.doubt and path != gp.OUTPUT:
                self.bus.doubt = "a setting was sent after it, and the scope loads its own waveform again when it takes one"
            if then is not None:
                then(key, got)
            else:
                self.refresh()
            self.changed.emit()
        try:
            self.client.set(path, value, answered, confirmed=confirmed)
        except ScopeLinkError as e:
            self._note(control, f"not sent: {e}")
            return False
        self.pending[control] = asked
        self.notes.pop(control, None)
        self.changed.emit()
        return True

    def request(self, key, value):
        """User: set a parameter (a number in Hz, s, V or percent). False when nothing was sent."""
        why = self.why_not()
        if why:
            self._note(key, f"not sent: {why}")
            return False
        try:
            value = gp.tidy(key, float(value))
            refusal = gp.check(key, value, self.values)
        except gp.NotKnown as e:
            self._note(key, f"not sent: {e}. Refresh reads it.")
            return False
        if refusal:
            self._note(key, f"not sent: {refusal}")
            return False
        return self._send(key, gp.BY_KEY[key].path, value, value, gp.show(key, value))

    def request_text(self, key, text):
        """User: a parameter as typed (`2.5 kHz`, `250m`)."""
        try:
            value = gp.parse_input(gp.BY_KEY[key].kind, text)
        except gp.InputError as e:
            self._note(key, f"not sent: {e}")
            return False
        return self.request(key, value)

    def set_load(self, value):
        """User: the load the amplitude is worked out for: genparams.HIGH_Z or ohms."""
        why = self.why_not() or gp.check_load(value)
        if why:
            self._note("load", f"not sent: {why}")
            return False
        return self._send("load", gp.LOAD, gp.load_argument(value), value, gp.show_load(value))

    def set_load_text(self, text):
        try:
            value = gp.parse_input("ohm", text)
        except gp.InputError as e:
            self._note("load", f"not sent: {e}")
            return False
        return self.set_load(value)

    def output_question(self):
        v = self.values
        what = f"{self.text('wave')} at {self.text('freq')}, {self.text('amp')} around {self.text('offset')}" \
            if v.get("wave") is not None else "a signal the app has not read yet"
        return (f"Switch the generator output on? The Gen Out socket then drives whatever is connected to it: {what} "
                f"(worked out for {self.text('load')}).")

    def set_output(self, on):
        """User: the output on (asks first) or off."""
        why = self.why_not()
        if why:
            self._note("out", f"not sent: {why}")
            return False
        if on and not self.confirm("Switch the output on?", self.output_question()):
            return False
        return self._send("out", gp.OUTPUT, "ON" if on else "OFF", bool(on), "ON" if on else "OFF",
                          then=lambda key, got: None, confirmed=bool(on))

    def wave_question(self, wave):
        out = self.values.get("out")
        text = (f"Choose {wave.name}? The scope switches its generator output ON with every waveform it is given over "
                f"USB. ")
        if out is False:
            text += ("The output is off now: the app sends OFF again right after the waveform, so the output is on for "
                     "a moment (about a quarter of a second). Disconnect what must not see that.")
        elif out is True:
            text += "The output is on already and stays on."
        else:
            text += "Whether the output is on now is not known, so it will be on afterwards."
        return text

    def set_wave(self, word):
        """User: another waveform. Asks first, with what it does to the output."""
        wave = gp.BY_WORD[word]
        why = self.why_not()
        if why:
            self._note("wave", f"not sent: {why}")
            return False
        was_off = self.values.get("out") is False
        if not self.confirm(f"Choose {wave.name}?", self.wave_question(wave)):
            return False

        def after(key, got):
            self.values["out"] = None                           # the scope has switched it on; asked below
            if was_off:
                self._send("out", gp.OUTPUT, "OFF", False, "OFF", then=lambda k, g: self._wave_done(True))
            else:
                self.refresh()
        return self._send("wave", gp.WAVE, word, wave, wave.name, then=after, confirmed=True)

    def _wave_done(self, restored):
        note = self.notes.get("wave")
        if restored and note is not None and self.values.get("out") is False:
            note.text += "; the output was on for a moment and is off again"
        self.refresh()

    # ---- the firmware's test frames ----

    def why_no_bus(self):
        why = self.why_not()
        if why:
            return why
        ident = self.client.identity
        if not self.client.patch:
            if ident is not None and ident.safe:
                return "The scope is in safe mode: the patch is off until it restarts, and its test frames with it."
            return "The test frames come with the patched firmware (:DECode GEN); this scope runs the stock one."
        return ""

    def bus_signal(self, word):
        """User: play a test frame, or the normal waveform again (`OFF`). Asks first."""
        why = self.why_no_bus()
        if why:
            self._note("bus", f"not sent: {why}")
            return False
        name, what = BUS_NAMES[word], next(text for w, _, text in BUS_SIGNALS if w == word)
        question = (f"{what} It takes the place of the waveform set above until you choose Normal waveform. Amplitude, "
                    f"offset and output on / off stay as they are. Play it?") if word != "OFF" else \
            "Load the waveform that is set above again? Amplitude, offset and output on / off stay as they are."
        if not self.confirm(f"{name}?", question):
            return False
        bus = Bus(word, datetime.datetime.now())

        def answered(reply, error, seconds):
            self.pending.pop("bus", None)
            if error is not None:
                self._note("bus", str(error))
                return
            bus.confirmed = True
            self.bus = bus
            self._note("bus", f"sent in {seconds * 1000:.0f} ms; the scope has no reply that says what it plays", True)
        try:
            self.client.set(BUS_PATH, f"GEN {word}", answered, confirmed=True)
        except ScopeLinkError as e:
            self._note("bus", f"not sent: {e}")
            return False
        self.pending["bus"] = word
        self.notes.pop("bus", None)
        self.changed.emit()
        return True

    def bus_text(self):
        """What is known about the test frames, in a sentence."""
        if self.bus is None:
            return "No test frame was sent from this app in this run. What the scope plays right now it does not report."
        when = self.bus.when.strftime("%H:%M:%S")
        if self.bus.word == "OFF":
            return f"Normal waveform asked for at {when}."
        text = f"{BUS_NAMES[self.bus.word]} asked for at {when}."
        if self.bus.doubt:
            text += f" Since then {self.bus.doubt}."
        return text
