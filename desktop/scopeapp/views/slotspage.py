"""The DMX page of the results panel: the slots of one frame of the capture on show.

Left, the slot table: slot, value (decimal, hex, percent) and what the decoder said about the byte.
Right, the sentences of scopeapp.slots about which slots were inside the window, and a map of all
512 slots: a cell as bright as its value, dashed where the slot is flagged, an empty outline where
the slot was not inside the window. A click on a row or on a cell asks for that slot on the waveform.
"""
from PySide6 import QtCore, QtGui, QtWidgets

from .. import theme
from ..widgets.basic import frame, hbox, heading, label, vbox
from ..widgets.table import Cell, Column, FlatTable

COLUMNS, ROWS = 32, 16              # the map: 512 slots
CELL_W, CELL_H = 9, 8


class SlotMap(QtWidgets.QWidget):
    slotPicked = QtCore.Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(COLUMNS * CELL_W + 1, ROWS * CELL_H + 1)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self._rows = []
        self._chosen = None

    def set_rows(self, rows, chosen=None):
        self._rows, self._chosen = list(rows), chosen
        self.update()

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        dark, light = QtGui.QColor(theme.BYTE_BG), QtGui.QColor(theme.SELECT)
        by_slot = {r.slot: r for r in self._rows}
        for k in range(COLUMNS * ROWS):
            rect = QtCore.QRect(k % COLUMNS * CELL_W, k // COLUMNS * CELL_H, CELL_W, CELL_H)
            row = by_slot.get(k + 1)
            if row is None:                         # not inside the window
                p.setPen(QtGui.QColor(theme.LINE))
                p.setBrush(QtCore.Qt.NoBrush)
            elif row.flagged:                       # read, and not to be trusted
                p.setPen(QtGui.QPen(QtGui.QColor(theme.MUTED), 1, QtCore.Qt.DotLine))
                p.setBrush(QtCore.Qt.NoBrush)
            else:
                share = row.value / 255.0
                p.setPen(QtGui.QColor(theme.BYTE_BORDER))
                p.setBrush(QtGui.QColor(*(round(a + (b - a) * share) for a, b in
                                          zip(dark.getRgb()[:3], light.getRgb()[:3]))))
            p.drawRect(rect.adjusted(0, 0, -1, -1) if row is None else rect)
        if self._chosen in by_slot:
            k = self._chosen - 1
            p.setPen(QtGui.QPen(QtGui.QColor(theme.TEXT), 2))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawRect(QtCore.QRect(k % COLUMNS * CELL_W, k // COLUMNS * CELL_H, CELL_W, CELL_H))

    def mousePressEvent(self, event):
        x, y = int(event.position().x()) // CELL_W, int(event.position().y()) // CELL_H
        if 0 <= x < COLUMNS and 0 <= y < ROWS:
            self.slotPicked.emit(y * COLUMNS + x + 1)


class SlotsPage(QtWidgets.QWidget):
    slotChosen = QtCore.Signal(int, int, int)       # the packet of the frame, first and last sample of the slot

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = hbox(self, 12, (10, 8, 10, 8))
        left = vbox(None, 6)
        self.table = FlatTable([Column("Slot", 56, True), Column("Value", 60, True), Column("Hex", 48, True),
                                Column("Level", 62, True), Column("Reading")])
        left.addWidget(self.table, 1)
        self.empty = label("", 12.5, theme.MUTED)
        self.empty.setWordWrap(True)
        left.addWidget(self.empty)
        layout.addLayout(left, 1)
        line = frame("divider")
        line.setFixedWidth(1)
        layout.addWidget(line)
        side = QtWidgets.QWidget()
        side.setFixedWidth(SlotMap().width() + 2)
        right = vbox(side, 5)
        self.title = heading("")
        right.addWidget(self.title)
        self.text = label("", 12, theme.TEXT)
        self.text.setWordWrap(True)
        self.text.setAlignment(QtCore.Qt.AlignTop | QtCore.Qt.AlignLeft)
        right.addWidget(self.text)
        right.addStretch(1)
        self.map = SlotMap()
        right.addWidget(self.map)
        self.legend = label("slots 1 to 512, 32 in a row · bright: high value · dotted: flagged · empty: not in the window",
                            11, theme.MUTED)
        self.legend.setWordWrap(True)
        right.addWidget(self.legend)
        layout.addWidget(side)
        self._view = None
        self._chosen = None
        self.table.rowChosen.connect(self._picked)
        self.map.slotPicked.connect(self._picked)
        self.set_view(None)

    def set_view(self, view, when=""):
        """view: a slots.SlotView of the capture on show, or None; when: `capture 31`."""
        self._view = view
        frame_ = view.chosen if view is not None else None
        if frame_ is None or self._chosen is None or self._chosen > frame_.slots:
            self._chosen = None
        rows = frame_.rows if frame_ is not None else []
        cells = [[Cell(str(r.slot), theme.MUTED, right=True), Cell(str(r.value), theme.MUTED if r.flagged else theme.TEXT, right=True),
                  Cell(f"{r.value:02X}", theme.MUTED, right=True), Cell(f"{r.value * 100 / 255:.0f} %", theme.MUTED, right=True),
                  Cell(f"flagged: {r.flag}", theme.MUTED, icon="part") if r.flagged else Cell("ok", theme.GREEN, icon="ok")]
                 for r in rows]
        self.table.set_rows(cells, [r.slot for r in rows], keep=self._chosen)
        self.map.set_rows(rows, self._chosen)
        lines = view.lines if view is not None else []
        if frame_ is not None:
            self.title.setText((f"DMX frame · packet {frame_.packet}" + (f" · {when}" if when else "")).upper())
            self.text.setText("\n".join(lines))
            self.empty.hide()
        else:
            self.title.setText("NO DMX FRAME")
            self.text.setText("")
            self.empty.setText(" ".join(lines) if lines else "Slots come from captures: start the capture loop, or take a Single.")
            self.empty.show()
        self.map.setVisible(frame_ is not None)
        self.legend.setVisible(frame_ is not None)

    def _picked(self, slot):
        frame_ = self._view.chosen if self._view is not None else None
        if frame_ is None or not 1 <= slot <= frame_.slots:
            return
        self._chosen = slot
        row = frame_.rows[slot - 1]
        self.table.select(slot)
        self.map.set_rows(frame_.rows, slot)
        self.slotChosen.emit(frame_.packet, row.start, row.end)

    def lines(self):
        """What the page says about the frame (for tests)."""
        return self.text.text().split("\n") if self.text.text() else []
