"""The Sensors panel's controller: the multimeter's sensor and limit alarm on the scope (fw/sensor.c, docs/USING.md
"Sensors" and "The limit alarm").

Reading: `refresh()` asks `:DECode? S` once and keeps the answer (`state`, scopelink.sensors.parse_report): the
settings, the value the scope shows with its unit, whether the alarm is tripped, and the settings file's state.
The page asks while it is on show (bench: every POLL seconds), so a change made on the scope shows here too.

Changing: `send(wanted)` sends one `:DECode SENsor ...` for each setting that differs from the last answer
(scopelink.sensors.commands: the settings first, the sensor last), each through the client and its gate, then reads
the answer again. A setting the user gives that is no value of the firmware's is not sent at all (the note says
which). The 4-20 mA range (Range low / high) goes out as Scale's m and b, worked out as the scope's keypad does
(m = (high - low) / 100, b = low). The scope writes the changes to its file METER.TXT on its next pass.

Only for a patched scope that has `sensors` (scopeapp.features: by its own `:DECode? C`, or for a build that does not
say, from scopelink.sensors.SENSOR_BUILD on; an older build reads `:DECode SEN...` as STOP), and never while the
capture loop or a firmware update has the link (`blocked`, as the multimeter's controller).
"""
from PySide6 import QtCore

from scopelink import sensors
from scopelink.errors import ScopeLinkError

from . import features

POLL = 2.0                         # seconds between two questions while the page is on show


class Sensors(QtCore.QObject):
    changed = QtCore.Signal()

    def __init__(self, client, blocked=None, parent=None):
        super().__init__(parent)
        self.client = client
        self.blocked = blocked or (lambda: "")
        self.state = None          # the last answer of :DECode? S (a dict), or None
        self.note = ("", True)     # what the last action came to: (text, fine)
        self.waiting = 0           # commands sent and not answered yet
        self.asking = False        # a :DECode? S on its way

    def why_not(self):
        """Why nothing can be asked or sent now, or ""."""
        if not self.client.connected:
            return "the scope is not connected"
        ident = self.client.identity
        if ident is None or not self.client.patch:
            return "the scope runs no OpenHDS firmware (or it is in safe mode)"
        if not features.has(ident, "sensors"):
            if getattr(ident, "caps", None) is not None:         # the build says so itself
                return f"the scope's OpenHDS build {ident.build} says it has no sensors"
            return (f"the sensors need OpenHDS build {sensors.SENSOR_BUILD} or later; the scope runs "
                    f"{ident.build if ident.build is not None else 'one without a build number'}")
        return self.blocked() or ""

    def refresh(self):
        """Ask `:DECode? S` once (not while a question or a change is on its way)."""
        if self.asking or self.waiting or self.why_not():
            return False

        def done(reply, error, seconds):
            self.asking = False
            if error is not None:
                self.note = (f"could not read the sensor settings: {error}", False)
            else:
                parsed = sensors.parse_report(reply)
                if parsed is None:
                    self.note = ("the scope's answer to :DECode? S was no sensor line", False)
                else:
                    self.state = parsed
            self.changed.emit()
        try:
            self.client.query(":DECode", done, arg="S")
        except ScopeLinkError as e:
            self.note = (f"not asked: {e}", False)
            self.changed.emit()
            return False
        self.asking = True
        return True

    def send(self, wanted):
        """Make the scope's settings `wanted` (a dict of scopelink.sensors.SETTINGS; the ones left out stay; for
        4-20 mA also `range_lo` / `range_hi`, sent as Scale's m and b: scopelink.sensors.with_loop_range).
        Returns the words sent."""
        why = self.why_not()
        if why:
            self.note = (f"not sent: {why}", False)
            self.changed.emit()
            return []
        try:
            words = sensors.commands(self.state, sensors.with_loop_range(self.state, wanted))
        except ValueError as e:
            self.note = (f"not sent: {e}", False)
            self.changed.emit()
            return []
        if not words:
            self.note = ("the scope has these settings already", True)
            self.changed.emit()
            return []
        errors = []

        def answered(word):
            def done(reply, error, seconds):
                self.waiting -= 1
                if error is not None:
                    errors.append(f"{word}: {error}")
                if not self.waiting:
                    self.note = ("; ".join(errors), False) if errors else \
                        (f"sent {len(words)} setting{'s' if len(words) != 1 else ''}; the scope writes METER.TXT", True)
                    self.refresh()
                self.changed.emit()
            return done
        sent = []
        for word in words:
            try:
                self.client.set(":DECode", word, answered(word))
            except ScopeLinkError as e:
                errors.append(f"{word}: not sent: {e}")
                continue
            self.waiting += 1
            sent.append(word)
        if not sent:
            self.note = ("; ".join(errors), False)
        self.changed.emit()
        return sent
