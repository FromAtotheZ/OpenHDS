"""What the scope last said, and the one rule for changing a setting.

ScopeState holds the latest header and one value per setting path, each exactly as the scope
reported it (in the header, or in the read-back of a set). The views show these values and
nothing else.

The rule: `request(path, value)` is the only way a setting is written from the UI, and it is
called from a user action only (a click, a key). It sends the set once, marks the setting as
`pending` (shown as "sent, waiting for the read-back"), and when the scope's read-back arrives
that read-back becomes the value - whatever was asked for. A refused or failed set leaves the old
value and a note that says why. Nothing in this module sends a set by itself.

Activities that hold a setting for a while (the capture loop: Single sweep) report what the scope
answered through `learn`, so the UI shows the truth while they run.
"""
import time
from dataclasses import dataclass

from PySide6 import QtCore

from scopelink import parsers
from scopelink.errors import ScopeLinkError
from scopelink.table import TIMEBASES

from . import units

CH = (":CH1", ":CH2")
VOLT_STEPS = (0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1.0, 2.0, 5.0, 10.0)        # at the scope's input, 1X
PROBES = ("1X", "10X", "100X", "1000X", "10000X")
TIMEBASE_SECONDS = tuple(parsers.parse_quantity(text) for text in TIMEBASES)
NUMERIC = {f"{ch}:{name}" for ch in CH for name in ("SCALe", "OFFSet")} | {
    ":HORizontal:SCALe", ":HORizontal:OFFSet", ":TRIGger:EDGe:LEVel"}
WORDS = {"RISe": "Rising", "FALL": "Falling", "AUTo": "Auto", "NORMal": "Normal", "SINGle": "Single",
         "4K": "4 k", "8K": "8 k", "SAMPle": "Sample", "PEAK": "Peak"}
STATUS_WORDS = {"TRIG": "Trig'd", "AUTo": "Auto", "READy": "Ready", "SCAN": "Scan", "STOP": "Stopped"}


@dataclass
class Pending:
    value: object               # what was asked for, as a number or word
    since: float                # time.perf_counter()


@dataclass
class Note:
    text: str
    ok: bool
    when: float


def show(path, value):
    """A setting's value as the UI prints it."""
    if value is None:
        return "–"
    if path.endswith(":SCALe") and path.startswith(":CH"):
        return units.volts(value)
    if path == ":TRIGger:EDGe:LEVel":
        return units.volts(value) if abs(value) >= 0.9995 or value == 0 else f"{value * 1000:.0f} mV"
    if path == ":HORizontal:SCALe":
        return units.seconds(value)
    if path.endswith(":OFFSet"):
        return units.divisions(value)
    return WORDS.get(value, str(value))


def normalise(path, text):
    """A reply text as the value kept for the path: a float for the numeric settings, else the word."""
    if text is None:
        return None
    text = text.strip() if isinstance(text, str) else text
    if path in NUMERIC:
        if isinstance(text, (int, float)):
            return float(text)
        try:
            return float(text)
        except ValueError:
            return parsers.parse_quantity(text)
    return text


def probe_factor(probe):
    try:
        return 10 ** PROBES.index(probe)
    except ValueError:
        return 10


def step_scale(current, probe, direction):
    """The next volts per division up (+1) or down (-1) for a probe setting; None at the end."""
    steps = [s * probe_factor(probe) for s in VOLT_STEPS]
    k = min(range(len(steps)), key=lambda i: abs(steps[i] - current))
    k += direction
    return steps[k] if 0 <= k < len(steps) else None


def step_timebase(current, direction, timebases=TIMEBASES):
    """The next time per division slower (+1) or faster (-1), as the table's text; None at the end.
    timebases: those of the scope's model (scopelink.models), fastest first; default the table's."""
    seconds = [TIMEBASE_SECONDS[TIMEBASES.index(text)] for text in timebases]
    k = min(range(len(seconds)), key=lambda i: abs(seconds[i] - current))
    k += direction
    return timebases[k] if 0 <= k < len(timebases) else None


class ScopeState(QtCore.QObject):
    changed = QtCore.Signal()                   # the header or any value changed
    settingChanged = QtCore.Signal(str)         # one path: its value, pending state or note

    def __init__(self, client, parent=None):
        super().__init__(parent)
        self.client = client
        self.head = None
        self.head_time = None
        self.values = {}
        self.pending = {}
        self.notes = {}
        self.requests = []                      # (path, value) of every user request, in order

    # ---- from the scope ----

    def update_head(self, head):
        """Take a parsed header: every setting it names gets the header's value."""
        self.head, self.head_time = head, time.perf_counter()
        new = {":HORizontal:SCALe": head.timebase, ":HORizontal:OFFSet": head.hoffset / parsers.COUNTS_PER_DIV,
               ":ACQuire:DEPMem": "8K" if head.depth >= 8000 else "4K", ":ACQuire:MODe": head.acq_mode,
               ":TRIGger:SOURce": head.trigger.channel, ":TRIGger:EDGe": head.trigger.edge,
               ":TRIGger:COUPling": head.trigger.coupling, ":TRIGger:SWEep": head.trigger.sweep}
        if head.trigger.level is not None:
            new[":TRIGger:EDGe:LEVel"] = head.trigger.level
        for ch, info in zip(CH, head.channels):
            new.update({f"{ch}:DISPlay": "ON" if info.display else "OFF", f"{ch}:COUPling": info.coupling,
                        f"{ch}:PROBe": info.probe, f"{ch}:SCALe": info.scale,
                        f"{ch}:OFFSet": info.offset / parsers.COUNTS_PER_DIV})
        touched = [path for path, value in new.items() if self.values.get(path) != value]
        self.values.update(new)
        for path in touched:
            self.settingChanged.emit(path)
        self.changed.emit()

    def learn(self, path, reply):
        """Take the scope's answer to a query or set of one setting."""
        if reply is None:
            return
        try:
            value = normalise(path, reply)
        except ScopeLinkError:
            return
        if self.values.get(path) != value:
            self.values[path] = value
            self.settingChanged.emit(path)
            self.changed.emit()

    def forget(self):
        """The link is gone: nothing is pending any more. The last values stay (shown as last known)."""
        if self.pending:
            paths = list(self.pending)
            self.pending.clear()
            for path in paths:
                self.settingChanged.emit(path)

    # ---- reading ----

    def value(self, path):
        return self.values.get(path)

    def text(self, path):
        return show(path, self.values.get(path))

    def is_pending(self, path):
        return path in self.pending

    def shown(self, path):
        """(text, pending): what a control shows - while a set is on its way, the value asked for."""
        if path in self.pending:
            return show(path, self.pending[path].value), True
        return self.text(path), False

    @property
    def run_status(self):
        return self.head.run_status if self.head is not None else None

    @property
    def running(self):
        return self.head is not None and self.head.run_status != "STOP"

    def channel_on(self, n):
        return self.values.get(f"{CH[n - 1]}:DISPlay") == "ON"

    # ---- the one way to change a setting ----

    def request(self, path, value, confirmed=False, then=None):
        """Send a set because the user asked for it. Returns False when it could not even be queued
        (the note of the path says why). then(reply, error, seconds), if given, is called after the
        answer has been taken in (for what has to wait for it: the next of two settings, the capture
        loop going on)."""
        def answered(reply, error, seconds):
            self._answered(path, reply, error, seconds)
            if then is not None:
                then(reply, error, seconds)
        try:
            self.client.set(path, value, answered, confirmed=confirmed)
        except ScopeLinkError as e:
            self.notes[path] = Note(f"not sent: {e}", False, time.perf_counter())
            self.settingChanged.emit(path)
            return False
        self.requests.append((path, value))
        self.pending[path] = Pending(self._asked(path, value), time.perf_counter())
        self.notes.pop(path, None)
        self.settingChanged.emit(path)
        return True

    @staticmethod
    def _asked(path, value):
        try:
            return normalise(path, value)
        except ScopeLinkError:
            return value

    def _answered(self, path, reply, error, seconds):
        asked = self.pending.pop(path, None)
        now = time.perf_counter()
        if error is not None:
            self.notes[path] = Note(str(error), False, now)
        elif reply is not None:
            self.learn(path, reply)
            text = f"read back {self.text(path)} in {seconds * 1000:.0f} ms"
            if asked is not None and show(path, asked.value) != self.text(path):
                text += f" (asked for {show(path, asked.value)})"       # the scope rounds, clamps or refuses
            self.notes[path] = Note(text, True, now)
        self.settingChanged.emit(path)
        self.changed.emit()

    # ---- steps for the +/- controls (they only work out the next value; request() sends it) ----

    def _base(self, path):
        """The value a step starts from: the one on its way if there is one, else what the scope said."""
        return self.pending[path].value if path in self.pending else self.values.get(path)

    def step(self, path, direction):
        """Ask for the next value up or down. Returns False when there is none or nothing is known."""
        base = self._base(path)
        if base is None:
            return False
        if path in (":CH1:SCALe", ":CH2:SCALe"):
            target = step_scale(base, self.values.get(path[:4] + ":PROBe", "10X"), direction)
        elif path == ":HORizontal:SCALe":
            spec = getattr(getattr(self.client, "identity", None), "spec", None)     # the scope's model
            target = step_timebase(base, direction, spec.timebases if spec is not None else TIMEBASES)
        elif path.endswith(":OFFSet"):
            target = round(base + 0.2 * direction, 2)
        elif path == ":TRIGger:EDGe:LEVel":
            source = self.values.get(":TRIGger:SOURce", "CH1")
            scale = self.values.get(f":{source}:SCALe") or 1.0
            target = round(base + scale / 5 * direction, 6)
        else:
            return False
        return target is not None and self.request(path, target)
