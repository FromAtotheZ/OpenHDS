"""One line of small readouts, painted: coloured chips (`1`, `2`, `A−B`) with their values, plain
texts, and a gap that pushes the rest to the right - the line above the plot."""
from PySide6 import QtCore, QtGui, QtWidgets

from .. import theme


class InfoStrip(QtWidgets.QWidget):
    """items: ("chip", tag, text, colour), ("text", text, colour) or ("gap",)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items = []
        self._font = theme.mono_font(12.5)
        self._bold = theme.mono_font(12.5, 600)
        self.setFixedHeight(20)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)

    def set_items(self, items):
        items = list(items)
        if items != self._items:
            self._items = items
            self.update()

    def texts(self):
        """What the strip says, for tests: chips as `tag text`."""
        return [f"{i[1]} {i[2]}" if i[0] == "chip" else i[1] for i in self._items if i[0] != "gap"]

    def _width(self, item):
        fm, fb = QtGui.QFontMetrics(self._font), QtGui.QFontMetrics(self._bold)
        if item[0] == "chip":
            return max(9, fb.horizontalAdvance(item[1])) + 8 + 6 + fm.horizontalAdvance(item[2])
        return fm.horizontalAdvance(item[1])

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        gap = 14
        fixed = sum(self._width(i) for i in self._items if i[0] != "gap")
        n = len([i for i in self._items if i[0] != "gap"])
        spare = max(0, self.width() - fixed - gap * max(0, n - 1))
        gaps = len([i for i in self._items if i[0] == "gap"])
        x, h = 0, self.height()
        fb = QtGui.QFontMetrics(self._bold)
        for item in self._items:
            if item[0] == "gap":
                x += spare // max(1, gaps) - gap
                continue
            if item[0] == "chip":
                _, tag, text, colour = item
                w = max(9, fb.horizontalAdvance(tag)) + 8
                box = QtCore.QRectF(x, (h - 16) / 2, w, 16)
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(QtGui.QColor(colour))
                p.drawRoundedRect(box, 3, 3)
                p.setPen(QtGui.QColor(theme.BG))
                p.setFont(self._bold)
                p.drawText(box, QtCore.Qt.AlignCenter, tag)
                p.setPen(QtGui.QColor(colour))
                p.setFont(self._font)
                p.drawText(QtCore.QRectF(x + w + 6, 0, self.width(), h), QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft, text)
            else:
                _, text, colour = item
                p.setPen(QtGui.QColor(colour))
                p.setFont(self._font)
                p.drawText(QtCore.QRectF(x, 0, self.width(), h), QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft, text)
            x += self._width(item) + gap
