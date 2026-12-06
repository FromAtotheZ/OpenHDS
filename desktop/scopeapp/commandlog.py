"""Every command and reply of the link as a Qt table model, and as the rows of the Device dialog.

The lines are the link's own log lines (the ones it writes to desktop/logs), handed over through
scopelink's `observer`: `>` a command sent, `<` its reply, `~` bytes dropped, `!!` a timeout or
other trouble, `--` a state change. Two more kinds are added by the app itself and never come from
the link: `xx`, a command typed by hand, or a line of the local SCPI bridge, that was not sent
(`refuse`, `declined`), and `==`, the app's own word on one of its actions that takes many
commands (`action`: the flash backup started, written, cancelled, failed or not started, and why).

`exchanges()` folds the lines into what a person reads: one row per command with its reply and
how long it took; a set together with its read-back; a row for each refusal, problem, state
change and action. The Bench uses `last_exchange` for its status line.

The model keeps the newest `limit` lines.
"""
import datetime
import re
import time
from dataclasses import dataclass

from PySide6 import QtCore

SENT, REPLY, DROPPED, TROUBLE, STATE, NOT_SENT, ACTION = ">", "<", "~", "!!", "--", "xx", "=="
WHAT = {SENT: "sent", REPLY: "reply", DROPPED: "dropped", TROUBLE: "problem", STATE: "link", NOT_SENT: "not sent",
        ACTION: "app"}
ACTION_STATES = ("ok", "bad", "note")
_ACTION_SEP = " · "                 # an action's line: `<what> · <state> · <text>`
COLUMNS = ("Time", "What", "Text")
POLLING = (":DATa:WAVe:SCReen:HEAD?", ":DATa:WAVe:SCReen:CH1?", ":DATa:WAVe:SCReen:CH2?", ":TRIGger:STATus?",
           # what the Multimeter and the Generator page ask again and again while they are on show
           ":MODe?", ":DMM:MEAS?", ":DMM:RANGe?", ":DMM:REL?", ":DMM:HOLD?", ":DMM:CONFigure?", ":DMM:CONFigure:VOLTage?",
           ":DMM:CONFigure:CURRent?", ":DECode? M", ":FUNCtion?", ":CHANnel?", ":FUNCtion:LOAD?") + tuple(
    f":FUNCtion:{name}?" for name in ("FREQuency", "PERiod", "AMPLitude", "OFFSet", "HIGHt", "LOW", "SYMMetry", "DTYCycle",
                                      "WIDTh", "RISing", "FALing"))
TYPED = " (typed) · "
BRIDGE = " (bridge) · "             # a line of the local SCPI bridge (scopeapp.bridge) that was not sent
_FRAME = re.compile(r"\[(\d+) bytes\]")


@dataclass(frozen=True)
class Exchange:
    """One row of the command log as the Device dialog shows it."""
    stamp: float            # time.time() of its first line
    sent: str               # the command, or "" for a row that is no command
    reply: str
    took: str               # `36 ms`, `5.5 s`, `not sent`, or ""
    state: str              # plain; ok: a set that was read back; bad: refused, timed out; note: the link's own remarks
    polling: bool = False   # part of the steady asking for traces and status

    @property
    def time(self):
        return clock(self.stamp)


def clock(stamp):
    return datetime.datetime.fromtimestamp(stamp).strftime("%H:%M:%S.%f")[:-3]


def duration(seconds):
    return f"{seconds * 1000:.0f} ms" if seconds < 0.9995 else f"{seconds:.1f} s"


def is_query(command):
    """Is this command text a question? `:CH1:SCALe?`, and the one that carries a text: `:DECode? M`."""
    return command.partition(" ")[0].endswith("?")


class CommandLog(QtCore.QAbstractTableModel):
    def __init__(self, parent=None, limit=5000):
        super().__init__(parent)
        self.limit = limit
        self._lines = []                # (epoch seconds, mark, text)
        self.sent = 0                   # commands sent since the start
        self.troubles = 0
        self.last_sent = None           # (epoch seconds, text)
        self.last_reply = None
        self.version = 0                # goes up with every line: a view need not rebuild for nothing

    # ---- filling (GUI thread) ----

    @QtCore.Slot(float, str, str)
    def append(self, stamp, mark, text):
        if len(self._lines) >= self.limit:
            drop = max(1, self.limit // 10)
            self.beginRemoveRows(QtCore.QModelIndex(), 0, drop - 1)
            del self._lines[:drop]
            self.endRemoveRows()
        row = len(self._lines)
        self.beginInsertRows(QtCore.QModelIndex(), row, row)
        self._lines.append((stamp, mark, text))
        self.endInsertRows()
        self.version += 1
        if mark == SENT:
            self.sent += 1
            self.last_sent = (stamp, text)
        elif mark == REPLY:
            self.last_reply = (stamp, text)
        elif mark == TROUBLE:
            self.troubles += 1

    def clear(self):
        self.beginResetModel()
        self._lines = []
        self.endResetModel()
        self.version += 1

    def refuse(self, typed, why, via=TYPED):
        """A typed command that is not sent: it shows in the log and never reaches the scope. via: TYPED (the
        Device dialog's line) or BRIDGE (a line of the local SCPI bridge)."""
        self.append(time.time(), NOT_SENT, f"{typed}{via}refused: {why}")

    def declined(self, typed):
        """A typed command the user did not confirm."""
        self.append(time.time(), NOT_SENT, f"{typed}{TYPED}not sent: you chose Cancel")

    def action(self, what, text, state="note"):
        """The app's own word on one of its actions (`Flash backup`): a row of its own, `what` where a command stands
        and `text` as its reply. state: ok (green), bad (red: it failed or did not start), note."""
        if state not in ACTION_STATES:
            raise ValueError(f"state {state!r} is not one of {', '.join(ACTION_STATES)}")
        self.append(time.time(), ACTION, _ACTION_SEP.join((what, state, text)))

    # ---- reading ----

    def lines(self):
        """The kept lines, oldest first: (epoch seconds, mark, text)."""
        return list(self._lines)

    def commands(self):
        """The texts of the commands sent, oldest first."""
        return [text for _, mark, text in self._lines if mark == SENT]

    def last_exchange(self):
        """(command text, milliseconds to its reply or None) of the latest command."""
        if self.last_sent is None:
            return None
        took = None
        if self.last_reply is not None and self.last_reply[0] >= self.last_sent[0]:
            took = (self.last_reply[0] - self.last_sent[0]) * 1000
        return self.last_sent[1], took

    def exchanges(self, hide_polling=False, limit=None):
        """The log as rows, oldest first: see Exchange. limit: only the newest that many."""
        out = []
        pending = None                  # [stamp, command, is a set, its read-back was asked]

        def close(reply, state, took=""):
            nonlocal pending
            out.append(Exchange(pending[0], pending[1], reply, took, state, pending[1] in POLLING))
            pending = None

        def unanswered():
            if pending is not None:
                if pending[2] and not pending[3]:
                    close("sent", "plain")                  # a set that has no read-back
                else:
                    close("waiting for the reply", "plain")

        for stamp, mark, text in self._lines:
            if mark == SENT:
                if pending is not None and pending[2] and not pending[3] and text == pending[1].partition(" ")[0] + "?":
                    pending[3] = True                       # the read-back of the set before it
                    continue
                unanswered()
                pending = [stamp, text, not is_query(text), False]
            elif mark == REPLY and pending is not None:
                took = duration(stamp - pending[0])
                frame = _FRAME.match(text)
                if frame:
                    close(f"{frame.group(1)} bytes", "plain", took)
                elif pending[2]:
                    close("sent" if pending[1].startswith(":DECode ") else f"read back {text}", "ok", took)
                else:
                    close(text, "plain", took)
            elif mark == TROUBLE and pending is not None and (not pending[2] or pending[3]):
                close(text, "bad", duration(stamp - pending[0]))
            elif mark == NOT_SENT:
                unanswered()
                via = max((TYPED, BRIDGE), key=text.rfind)          # (the marker the app put there is the last one)
                typed, _, reply = text.rpartition(via)
                out.append(Exchange(stamp, f"{typed} ({via.strip(' ·()')})", reply, "not sent", "bad"))
            elif mark == ACTION:
                unanswered()
                what, state, reply = text.split(_ACTION_SEP, 2)
                out.append(Exchange(stamp, what, reply, "", state))
            else:                                           # dropped bytes, a state change, trouble on its own
                unanswered()
                out.append(Exchange(stamp, "", text, "", "bad" if mark == TROUBLE else "note"))
        unanswered()
        if hide_polling:
            out = [e for e in out if not e.polling]
        return out[-limit:] if limit else out

    # ---- the model ----

    def rowCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self._lines)

    def columnCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=QtCore.Qt.DisplayRole):
        if role == QtCore.Qt.DisplayRole and orientation == QtCore.Qt.Horizontal:
            return COLUMNS[section]
        return None

    def data(self, index, role=QtCore.Qt.DisplayRole):
        if not index.isValid() or role != QtCore.Qt.DisplayRole:
            return None
        stamp, mark, text = self._lines[index.row()]
        if index.column() == 0:
            return datetime.datetime.fromtimestamp(stamp).strftime("%H:%M:%S.%f")[:-3]
        return WHAT.get(mark, mark) if index.column() == 1 else text
