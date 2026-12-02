"""The Scope log page of the results panel: the packet log the scope itself keeps.

The patched firmware logs every packet it decodes (a Run on the scope, a hunt, a logging run) into a
ring of 128 entries, whether a PC is connected or not. Left: what the log holds and the three
actions (read it again, empty it on the scope, write it to a file). Right: the packets, the newest
on top, with the scope's own verdict on each.
"""
from PySide6 import QtCore, QtWidgets

from .. import theme, units
from ..widgets.basic import button, frame, hbox, heading, label, vbox
from ..widgets.table import Cell, Column, FlatTable

RESULT_COLOURS = {"ok": theme.GREEN, "framing": theme.RED, "checksum": theme.RED, "cut": theme.MUTED,
                  "unsure": theme.MUTED}


def result_text(row):
    """`framing ×61`, `unsure ×3`, `ok`: the scope's verdict on a packet, with its count."""
    return row.result if row.count is None else f"{row.result} ×{row.count}"


class ScopeLogPage(QtWidgets.QWidget):
    readAsked = QtCore.Signal()
    clearAsked = QtCore.Signal()
    saveAsked = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = hbox(self, 14, (10, 8, 10, 8))
        side = QtWidgets.QWidget()
        side.setFixedWidth(296)
        left = vbox(side, 6)
        left.addWidget(heading("Packet log on the scope"))
        self.status = label("not read yet", 12.5, theme.MUTED, mono=True)
        left.addWidget(self.status)
        self.note = label("", 11.5, theme.MUTED)
        self.note.setWordWrap(True)
        left.addWidget(self.note)
        self.read = button("Read from scope", "primary", "refresh", tip="Ask the scope for its packet log")
        self.save = button("Save as CSV", None, "export", tip="Write the packets on show to a CSV file")
        self.clear = button("Clear on scope", None, "close", tip="Empty the packet log on the scope; its count starts at 1 again")
        for b in (self.read, self.save, self.clear):
            left.addWidget(b)
        left.addStretch(1)
        layout.addWidget(side)
        line = frame("divider")
        line.setFixedWidth(1)
        layout.addWidget(line)
        self.table = FlatTable([Column("#", 64, True), Column("Time", 96, True), Column("Result", 120), Column("Packet")],
                               row_height=22)
        layout.addWidget(self.table, 1)
        self.read.clicked.connect(self.readAsked)
        self.save.clicked.connect(self.saveAsked)
        self.clear.clicked.connect(self.clearAsked)
        self.set_log(None)

    def set_log(self, log, note="", can_read=False, can_clear=False):
        """log: scopelink's PacketLog or None (nothing read yet); note: a sentence under the counts."""
        rows = list(reversed(log.rows)) if log is not None else []
        if log is None:
            self.status.setText("not read yet")
        else:
            self.status.setText(f"{units.thousands(log.packets)} packets, {units.thousands(log.bad)} bad")
        self.status.setStyleSheet(f"color: {theme.RED if log is not None and log.bad else theme.TEXT if log is not None else theme.MUTED};")
        self.note.setText(note)
        self.note.setVisible(bool(note))
        self.read.setEnabled(can_read)
        self.clear.setEnabled(can_clear)
        self.save.setEnabled(bool(rows))
        self.table.set_rows([[Cell(str(r.number), theme.MUTED, right=True),
                              Cell(f"{r.seconds:.3f} s", theme.MUTED, right=True),
                              Cell(result_text(r), RESULT_COLOURS.get(r.result, theme.TEXT),
                                   icon="bad" if r.bad else "ok" if r.result == "ok" else "part"),
                              Cell(r.text, theme.RED if r.bad else theme.TEXT)] for r in rows], rows)

    def texts(self):
        """(status, note, rows as lists of cell texts) for tests."""
        model = self.table.model_
        return self.status.text(), self.note.text(), [[c.text for c in row] for row in model.rows]
