"""The Remote screen's controller: the scope's own screen as a picture, and its keys.

The picture comes from `:SNAP?` and takes about 5.5 s, during which the link carries nothing
else. So:
  - the live view is held (`hold`) from before the question until the picture is in (`release`);
  - while a picture is being read the one on show is the old one, and says so (`reading`,
    `picture_time`, `keys_since_picture`);
  - a key pressed meanwhile is queued by the link and goes out when the picture is in; it is then
    not in that picture, and with `auto_refresh` a new one follows `key_delay` after the last key.

Keys go out as `:DECode KEY <n>` through the client (so through scopelink's table and gate). The
rules of `keys` are kept here: System is never sent, Mode and Auto ask first (`confirm`). Nothing
is sent while `blocked()` names another activity that needs the scope as it is (the capture loop).

`sent` is the list of keys of this session, newest first, each with what became of it.
"""
import datetime
import time
from dataclasses import dataclass

from PySide6 import QtCore

from scopelink.errors import ScopeLinkError

from . import keys, screenshot

SNAP = ":SNAP"
EXPECTED_SECONDS = 5.5          # one picture, measured on the scope 2026-12-01
KEY_DELAY = 0.3                 # the picture follows this long after the last key
KEPT = 50
QUESTIONS = {
    5: "Mode switches the scope to its next function: oscilloscope, multimeter, generator. What the scope is "
       "doing now ends. Send the key?",
    16: "Auto lets the scope choose volts per division and timebase and turns both channels on. Your settings "
        "for those are overwritten. Send the key?",
}


@dataclass
class SentKey:
    seq: int
    time: datetime.datetime
    name: str
    text: str
    state: str          # waiting: handed to the link; fresh: sent, not in a picture yet; shown; not sent; failed


class Remote(QtCore.QObject):
    changed = QtCore.Signal()               # something on show changed
    said = QtCore.Signal(str)               # a sentence for the user

    def __init__(self, client, confirm, hold=None, release=None, blocked=None, parent=None, key_delay=KEY_DELAY):
        super().__init__(parent)
        self.client, self.confirm = client, confirm
        self._hold, self._release = hold or (lambda: None), release or (lambda: None)
        self._blocked = blocked or (lambda: "")
        self.auto_refresh = True
        self.picture = None                 # QImage, 320 x 240
        self.picture_time = None
        self.reading = False
        self.problem = ""                   # why the last picture did not arrive
        self.last_seconds = None            # how long the last picture took
        self.last_key = ""                  # "last key F2 · sent in 36 ms"
        self.sent = []
        self._seq = 0
        self._read_covers = 0               # keys up to this number went out before the picture being read
        self._read_started = 0.0
        self._again = False
        self._key_timer = QtCore.QTimer(self)
        self._key_timer.setSingleShot(True)
        self._key_timer.setInterval(int(key_delay * 1000))
        self._key_timer.timeout.connect(self._picture_for_keys)
        self._tick = QtCore.QTimer(self)
        self._tick.setInterval(100)
        self._tick.timeout.connect(self.changed)
        client.stateChanged.connect(lambda state, reason: self.changed.emit())

    # ---- what can be done right now ----

    def why_no_picture(self):
        """Why no picture can be asked for now, or ""."""
        c = self.client
        if not c.connected:
            return "No scope connected."
        ident = c.identity
        if not (ident.patch or ident.safe):
            return "This firmware has no screen picture command: :SNAP? comes with the patched firmware."
        return self._blocked()

    def why_no_keys(self):
        """Why no key can be sent now, or ""."""
        c = self.client
        if not c.connected:
            return "No scope connected."
        if not c.patch:
            if c.identity.safe:
                return "The scope is in safe mode: the patch is off until it restarts, and the key command with it."
            return "This firmware has no key command: :DECode KEY comes with the patched firmware."
        return self._blocked()

    @property
    def keys_since_picture(self):
        """Keys that went out, or will, after the picture on show was taken."""
        return sum(1 for r in self.sent if r.state in ("waiting", "fresh"))

    def progress(self):
        """(fraction, seconds so far, seconds expected) of the picture being read. The link hands a
        picture over whole, so this goes by the clock."""
        expected = self.last_seconds or EXPECTED_SECONDS
        elapsed = time.perf_counter() - self._read_started if self.reading else 0.0
        return min(0.99, elapsed / expected), elapsed, expected

    # ---- the picture ----

    def refresh(self):
        """User (or a key just sent): a new picture. False when none can be asked for."""
        why = self.why_no_picture()
        if why:
            self.said.emit(why)
            return False
        if self.reading:
            self._again = True              # the one on its way was asked for before this
            return True
        return self._start_read()

    def _start_read(self):
        self._again = False
        self._read_covers = self._seq
        self._read_started = time.perf_counter()
        self._hold()
        try:
            self.client.query(SNAP, self._picture_in)
        except ScopeLinkError as e:
            self._release()
            self.problem = str(e)
            self.changed.emit()
            return False
        self.reading, self.problem = True, ""
        self._tick.start()
        self.changed.emit()
        return True

    def _picture_in(self, value, error, seconds):
        self.reading = False
        self._tick.stop()
        self._release()
        if error is None:
            try:
                self.picture = screenshot.to_image(value)
            except screenshot.NotAScreen as e:
                error = e
        if error is not None:
            self.problem = f"The picture did not arrive: {error}"
            self._again = False
        else:
            self.picture_time, self.last_seconds = datetime.datetime.now(), seconds
            shown = f"sent · shown at {self.picture_time:%H:%M:%S}"
            for record in self.sent:
                if record.seq <= self._read_covers and record.state in ("waiting", "fresh"):
                    record.state, record.text = "shown", shown
            if self._again and not self.why_no_picture():
                self._start_read()
        self.changed.emit()

    def _picture_for_keys(self):
        """Some time after the last key: a picture that shows what the keys did."""
        waiting = [r.seq for r in self.sent if r.state in ("waiting", "fresh")]
        if not waiting or self.why_no_picture():
            return
        if not self.reading:
            self._start_read()
        elif self._read_covers < max(waiting):
            self._again = True

    def save(self, path):
        """Write the picture on show as a PNG file."""
        return self.picture is not None and bool(self.picture.save(path, "PNG"))

    # ---- keys ----

    def _record(self, name, text, state):
        self._seq += 1
        record = SentKey(self._seq, datetime.datetime.now(), name, text, state)
        self.sent.insert(0, record)
        del self.sent[KEPT:]
        self.changed.emit()
        return record

    def press(self, number):
        """User: press key `number` on the scope. False when it was not sent."""
        key = keys.BY_NUMBER.get(number)
        if key is None or keys.refusal(number):
            self._record(key.name if key else f"key {number}", "not sent · this key is not offered", "not sent")
            return False
        why = self.why_no_keys()
        if why:
            self._record(key.name, f"not sent · {why}", "not sent")
            return False
        asks = keys.asks_first(number)
        if asks and not self.confirm(key.name, QUESTIONS.get(number, f"{key.what}. Send the key?")):
            self._record(key.name, "not sent · you chose Cancel", "not sent")
            return False
        record = self._record(key.name, "waiting: goes out when the picture is in" if self.reading else "on its way",
                              "waiting")
        try:
            self.client.set(keys.PATH, keys.value(number),
                            lambda value, error, seconds: self._key_sent(record, error, seconds), confirmed=asks)
        except ScopeLinkError as e:
            record.state, record.text = "failed", f"not sent · {e}"
            self.changed.emit()
            return False
        return True

    def _key_sent(self, record, error, seconds):
        if error is not None:
            record.state, record.text = "failed", f"failed · {error}"
            self.last_key = f"last key {record.name} · {type(error).__name__}"
        else:
            if record.state == "waiting":                   # not already in a picture
                record.state, record.text = "fresh", "sent · not in the picture yet"
            self.last_key = f"last key {record.name} · sent in {seconds * 1000:.0f} ms"
            if self.auto_refresh:
                self._key_timer.start()                     # again after every key: the picture follows the last one
        self.changed.emit()
