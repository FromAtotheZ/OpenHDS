"""Which of its three instruments the scope is right now - oscilloscope, multimeter, generator -
and the one way the app changes that.

The mode is a setting like any other, so the rule of ScopeState holds here too: the app asks
(`:MODe?`), shows what the scope answered, and sends `:MODe <mode>` only from `switch`, which is
called from a user's click and asks the user first. Nothing else in the app changes the mode; a
panel that needs another mode says so and offers the switch.

Why `:MODe` and not the Mode key (`:DECode KEY 5`): the command names the mode it goes to and is
answered by a read-back (scpi.md 3.8, handler 0x0801C520). The key goes round - scope, multimeter,
generator, scope - so from the scope to the generator it would pass through the multimeter, and
with the System menu open it does not switch at all (dmm_and_generator.md section 0). One
difference is told to the user where it matters: the key takes the multimeter's REL off before it
leaves, the command does not.

`watch(True)` asks for the mode about every 0.7 s while a panel that depends on it is on show; the
answers of everybody else's `:MODe` commands (the typed line of the Device dialog) are taken in too,
and so is what the multimeter's combined reply says about the mode (`heard`): while the Multimeter
page reads that reply, the watch has heard the mode within its period and asks nothing itself.
Apart from that the mode is asked for once when a scope connects, so that the app knows from the
start when the scope was left as a multimeter or a generator.
"""
import time

from PySide6 import QtCore

from scopelink import models
from scopelink.errors import ScopeLinkError

PATH = ":MODe"
OSC, DMM, AG = "OSC", "DMM", "AG"
NAMES = {OSC: "oscilloscope", DMM: "multimeter", AG: "generator"}
FROM_NUMBER = {0: OSC, 1: AG, 2: DMM}       # the firmware's own number of a mode (`# dmm off mode=<n>`, fw/meter.c)
TITLES = {OSC: "Oscilloscope", DMM: "Multimeter", AG: "Generator"}
WHAT_HAPPENS = {
    DMM: "The scope leaves what it is doing and shows its multimeter; the meter board is switched on and starts in DC "
         "volts. The generator output stays as it is.",
    AG: "The scope leaves what it is doing and shows its generator menu. The generator output stays as it is: on if it "
        "was on.",
    OSC: "The scope goes back to its oscilloscope screen. The generator output stays as it is.",
}


def name(mode):
    """`multimeter mode`; `a mode the app does not know` for anything else the scope might say."""
    return f"{NAMES[mode]} mode" if mode in NAMES else "a mode the app does not know"


def question(current, target, rel_on=False):
    """What the user is asked before the mode is switched."""
    text = f"Switch the scope from {name(current)} to {name(target)}? " if current in NAMES else \
        f"Switch the scope to {name(target)}? "
    text += WHAT_HAPPENS[target]
    if current == DMM and rel_on:
        text += (" REL is on: the scope's own Mode key would switch it off first, this command does not, so the "
                 "multimeter may still be in REL when you come back.")
    return text


class ModeWatch(QtCore.QObject):
    changed = QtCore.Signal()

    def __init__(self, client, confirm, blocked=None, parent=None, period=0.7):
        super().__init__(parent)
        self.client, self.confirm = client, confirm
        self._blocked = blocked or (lambda: "")
        self.mode = None                # what the scope last said: OSC, DMM, AG; None: not known
        self.when = None                # time.perf_counter() of that answer
        self.pending = None             # the mode a switch is on its way to
        self.note = ""                  # what became of the last switch
        self.note_ok = True
        self.note_when = 0.0
        self.switches = []              # every mode the app asked for, in order: each one a user's click
        self._asking = False
        self._heard_at = None           # when the mode last came in another reply than :MODe?'s (`heard`)
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(int(period * 1000))
        self._timer.timeout.connect(self._watch_tick)
        client.replied.connect(self._replied)
        client.stateChanged.connect(self._link_changed)

    # ---- watching: questions only ----

    def watch(self, on):
        """Ask for the mode again and again while somebody needs to know it."""
        if on and not self._timer.isActive():
            self._timer.start()
            self.refresh()
        elif not on:
            self._timer.stop()

    @property
    def watching(self):
        return self._timer.isActive()

    def refresh(self):
        """Ask now (unless an answer is on its way)."""
        if self._asking or not self.client.connected:
            return
        try:
            self.client.query(PATH, self._answered)
        except ScopeLinkError:
            return
        self._asking = True

    def _watch_tick(self):
        """The watch's own question, left out while somebody else keeps hearing the mode from the
        scope (`heard`): in multimeter mode every question costs the scope a fifth of a second."""
        if self._heard_at is None or time.perf_counter() - self._heard_at >= self._timer.interval() / 1000.0:
            self.refresh()

    def _answered(self, value, error, seconds):
        self._asking = False

    def _replied(self, kind, path, value, error, seconds):
        """Every answer to :MODe that comes through the client, whoever asked."""
        if path != PATH or error is not None or not isinstance(value, str):
            return
        self._take(value.strip())

    def heard(self, mode):
        """The scope has just named its mode in another reply than :MODe?'s: the multimeter's line
        (`:DECode? M`) is one in multimeter mode only, and says `off mode=<n>` in the others
        (FROM_NUMBER). While that keeps coming, the watch does not ask by itself."""
        if mode in NAMES:
            self._heard_at = time.perf_counter()
            self._take(mode)

    def _take(self, mode):
        self.when = time.perf_counter()
        if mode != self.mode:
            self.mode = mode
            self.changed.emit()

    def _link_changed(self, state, reason):
        if state != "connected" and (self.mode is not None or self.pending is not None):
            self.mode, self.when, self.pending = None, None, None
            self._asking = False
            self.changed.emit()
        elif state == "connected":
            self._asking = False
            self.refresh()

    def _say(self, text, ok):
        self.note, self.note_ok, self.note_when = text, ok, time.perf_counter()

    def shown_note(self, seconds=8.0):
        """The note for the panel: a refusal stays, a plain read-back goes after a few seconds."""
        if self.note and (not self.note_ok or time.perf_counter() - self.note_when < seconds):
            return self.note
        return ""

    # ---- the switch: a user's action ----

    def why_not(self, target):
        """Why the mode cannot be switched to `target` now, or ""."""
        if not self.client.connected:
            return "No scope connected."
        if self.pending is not None:
            return f"The switch to {name(self.pending)} is on its way."
        if self.mode == target:
            return f"The scope is in {name(target)} already."
        if target == AG and not models.has_generator(self.client.identity):
            return f"The {self.client.identity.display_name} has no signal generator, so it has no generator mode."
        return self._blocked()

    def switch(self, target, rel_on=False):
        """User: switch the scope to this mode. Asks first; False when nothing was sent."""
        why = self.why_not(target)
        if why:
            self._say(why, False)
            self.changed.emit()
            return False
        if not self.confirm(f"Switch to {name(target)}?", question(self.mode, target, rel_on)):
            return False
        try:
            self.client.set(PATH, target, lambda value, error, seconds: self._switched(target, value, error, seconds),
                            confirmed=True)
        except ScopeLinkError as e:
            self._say(f"Not sent: {e}", False)
            self.changed.emit()
            return False
        self.switches.append(target)
        self.pending, self.note = target, ""
        self.changed.emit()
        return True

    def _switched(self, target, value, error, seconds):
        self.pending = None
        if error is not None:
            self._say(f"The switch to {name(target)} failed: {error}", False)
        elif (value or "").strip() != target:
            self._say(f"Asked for {name(target)}; the scope says it is in {name((value or '').strip())}.", False)
        else:
            self._say(f"read back {target} in {seconds:.1f} s", True)
        self.changed.emit()
