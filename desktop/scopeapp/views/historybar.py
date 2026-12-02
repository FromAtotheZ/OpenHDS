"""The history bar under the plot: how many captures are kept, a strip with one tick per capture
along the session's time (errors in red, pins with their labels, a line at the capture on show),
and the buttons to step, pin and label.
"""
from dataclasses import dataclass

from PySide6 import QtCore, QtGui, QtWidgets

from .. import theme, units
from ..widgets.basic import button, frame, hbox, label, vbox


@dataclass
class Mark:
    """One capture as the strip needs it."""
    number: int
    time: object                # datetime
    pinned: bool = False
    label: str = ""
    error: bool = False


class HistoryStrip(QtWidgets.QWidget):
    captureChosen = QtCore.Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(34)
        self.setMinimumWidth(60)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self._marks = []
        self._current = None
        self._following = True
        self._font = theme.mono_font(10)

    def set_marks(self, marks, current, following):
        self._marks, self._current, self._following = list(marks), current, following
        self.update()

    def _positions(self):
        """x of every mark: along the time between the first and the last one."""
        w = self.width()
        if not self._marks:
            return []
        first, last = self._marks[0].time, self._marks[-1].time
        span = (last - first).total_seconds()
        if span <= 0:
            n = len(self._marks)
            return [w * (k + 1) / (n + 1) for k in range(n)]
        return [2 + (m.time - first).total_seconds() / span * (w - 5) for m in self._marks]

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        w, h = self.width(), self.height()
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        outline = QtGui.QPainterPath()
        outline.addRoundedRect(QtCore.QRectF(0.5, 0.5, w - 1, h - 1), 4, 4)
        p.fillPath(outline, QtGui.QColor(theme.PLOT))
        p.setPen(QtGui.QColor(theme.LINE))
        p.drawPath(outline)
        p.setRenderHint(QtGui.QPainter.Antialiasing, False)
        if not self._marks:
            return
        xs = self._positions()
        p.setPen(QtGui.QColor(theme.TICK))
        last = -10
        for x, mark in zip(xs, self._marks):
            if not mark.error and x - last >= 3:
                p.drawLine(int(x), h - 9, int(x), h - 2)
                last = x
        p.setPen(QtGui.QPen(QtGui.QColor(theme.RED), 2))
        for x, mark in zip(xs, self._marks):
            if mark.error:
                p.drawLine(int(x), h - 13, int(x), h - 2)
        p.setFont(self._font)
        p.setPen(QtGui.QColor(theme.MUTED))
        p.drawText(QtCore.QRectF(4, 2, 120, 13), QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, units.clock(self._marks[0].time))
        p.drawText(QtCore.QRectF(w - 146, 2, 140, 13), QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter,
                   ("latest " if self._following else "") + units.clock(self._marks[-1].time))
        metrics = QtGui.QFontMetrics(self._font)
        taken = [(0, 70), (w - 110, w)]                     # the two time labels
        for x, mark in zip(xs, self._marks):
            if not mark.pinned:
                continue
            text = mark.label or "pinned"
            if len(text) > 22:
                text = text[:21] + "…"
            width = metrics.horizontalAdvance(text) + 24
            left = min(max(2, x - width / 2), w - width - 2)
            if any(left < b and left + width > a for a, b in taken):
                continue
            taken.append((left, left + width))
            box = QtCore.QRectF(int(left) + 0.5, 2.5, width, 14)
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            p.setPen(QtGui.QColor(theme.RED if mark.error else theme.BORDER))
            p.setBrush(QtGui.QColor(theme.BUTTON))
            p.drawRoundedRect(box, 3, 3)
            p.setRenderHint(QtGui.QPainter.Antialiasing, False)
            p.drawPixmap(int(left) + 5, 4, theme.icon("pin", 10))
            p.setPen(QtGui.QColor(theme.TEXT))
            p.drawText(box.adjusted(18, 0, -4, 0), QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft, text)
        for x, mark in zip(xs, self._marks):
            if mark.number == self._current:
                p.fillRect(QtCore.QRectF(min(int(x) - 1, w - 3), 0, 2, h), QtGui.QColor(theme.TEXT))

    def mousePressEvent(self, event):
        xs = self._positions()
        if xs:
            x = event.position().x()
            k = min(range(len(xs)), key=lambda i: abs(xs[i] - x))
            self.captureChosen.emit(self._marks[k].number)


class HistoryBar(QtWidgets.QFrame):
    olderClicked = QtCore.Signal()
    newerClicked = QtCore.Signal()
    pinClicked = QtCore.Signal()
    labelClicked = QtCore.Signal()
    captureChosen = QtCore.Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("panel")
        self.setMinimumHeight(48)
        layout = hbox(self, 10, (8, 6, 8, 6))
        texts = vbox(None, 1)
        top = hbox(None, 6)
        title = QtWidgets.QLabel("HISTORY")
        title.setFont(theme.heading_font())
        self.counts = label("", 12, theme.MUTED)
        top.addWidget(title)
        top.addWidget(self.counts)
        top.addStretch(1)
        self.coverage = label("", 12, theme.TEXT, mono=True)
        texts.addLayout(top)
        texts.addWidget(self.coverage)
        layout.addLayout(texts)
        self.strip = HistoryStrip()
        layout.addWidget(self.strip, 1)
        self.older = button("", "icon", "left", 13, tip="Older capture")
        self.newer = button("", "icon", "right", 13, tip="Newer capture")
        self.pin = button("Pin", "small", "pin", 13, tip="Keep this capture for good")
        self.label_button = button("Label", "small", "label", 13, tip="Name this capture")
        row = hbox(None, 6)
        for w in (self.older, self.newer, self.pin, self.label_button):
            row.addWidget(w)
        layout.addLayout(row)
        self.older.clicked.connect(self.olderClicked)
        self.newer.clicked.connect(self.newerClicked)
        self.pin.clicked.connect(self.pinClicked)
        self.label_button.clicked.connect(self.labelClicked)
        self.strip.captureChosen.connect(self.captureChosen)
        self.set_history([], None, True, "no session open", "nothing captured")

    def set_history(self, marks, current, following, counts, coverage, can_older=False, can_newer=False, pinned=False):
        self.strip.set_marks(marks, current, following)
        self.counts.setText(counts)
        self.coverage.setText(coverage)
        self.older.setEnabled(can_older)
        self.newer.setEnabled(can_newer)
        self.pin.setEnabled(current is not None)
        self.pin.setText("Unpin" if pinned else "Pin")
        self.label_button.setEnabled(current is not None)

    def texts(self):
        return self.counts.text(), self.coverage.text()
