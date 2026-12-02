"""A small picture of the waveform the generator is set to: two periods, drawn from the values the
scope read back (genparams.shape), with the zero line, the high and the low level marked. It is a
drawing of the settings, not a measurement of the output.
"""
import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from .. import genparams as gp, theme


class WavePreview(QtWidgets.QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(220, 120)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
        self._shape = None              # (t, volts)
        self._message = ""
        self._span = ""
        self._off = False
        self._font = theme.mono_font(11)

    def set_state(self, values, output_on=None, message=""):
        """values: the generator's read-backs (Generator.values); output_on: False draws it dimmed."""
        shape = gp.shape(values) if values else None
        self._shape, self._off = shape, output_on is False
        self._message = message or ("" if shape is not None else "No picture: the waveform is not read yet.")
        if shape is not None:
            self._span = f"2 periods · {gp.show('period', values.get('period') * 2)}"
        self.update()

    def has_shape(self):
        return self._shape is not None

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        w, h = self.width(), self.height()
        outline = QtGui.QPainterPath()
        outline.addRoundedRect(QtCore.QRectF(0.5, 0.5, w - 1, h - 1), 5, 5)
        p.fillPath(outline, QtGui.QColor(theme.PLOT))
        p.setPen(QtGui.QColor(theme.LINE))
        p.drawPath(outline)
        p.setFont(self._font)
        if self._shape is None:
            p.setPen(QtGui.QColor(theme.MUTED))
            p.drawText(self.rect().adjusted(12, 0, -12, 0), QtCore.Qt.AlignCenter | QtCore.Qt.TextWordWrap, self._message)
            return
        t, y = self._shape
        left, right, top, bottom = 58.0, w - 10.0, 18.0, h - 22.0
        low, high = float(np.min(y)), float(np.max(y))
        lo, hi = min(low, 0.0), max(high, 0.0)
        if hi - lo < 1e-9:
            lo, hi = lo - 0.5, hi + 0.5
        pad = (hi - lo) * 0.12
        lo, hi = lo - pad, hi + pad

        def ypix(v):
            return bottom - (v - lo) / (hi - lo) * (bottom - top)
        # the levels: zero, high, low
        for value, text, colour in ((0.0, "0 V", theme.GRID_CENTRE), (high, gp.show("high", high), theme.TICK),
                                    (low, gp.show("low", low), theme.TICK)):
            yy = ypix(value)
            pen = QtGui.QPen(QtGui.QColor(colour), 1, QtCore.Qt.SolidLine if value == 0.0 else QtCore.Qt.DashLine)
            p.setPen(pen)
            p.drawLine(QtCore.QPointF(left, yy), QtCore.QPointF(right, yy))
            if value == 0.0 and (abs(high) < 1e-9 or abs(low) < 1e-9):
                continue                                        # the level's own label stands there
            p.setPen(QtGui.QColor(theme.MUTED))
            p.drawText(QtCore.QRectF(2, yy - 8, left - 8, 16), QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter, text)
        p.setPen(QtGui.QPen(QtGui.QColor(theme.GRID), 1))
        middle = (left + right) / 2
        p.drawLine(QtCore.QPointF(middle, top), QtCore.QPointF(middle, bottom))
        # the waveform
        xs = left + (t - t[0]) / (t[-1] - t[0] or 1.0) * (right - left)
        colour = QtGui.QColor(theme.DISABLED if self._off else theme.CH1)
        p.setPen(QtGui.QPen(colour, 1.6))
        p.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(float(x), float(ypix(v))) for x, v in zip(xs, y)]))
        p.setPen(QtGui.QColor(theme.MUTED))
        p.drawText(QtCore.QRectF(left, h - 19, right - left, 16), QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, self._span)
        note = "as set · the output is off" if self._off else "as set, not measured"
        p.drawText(QtCore.QRectF(left, h - 19, right - left, 16), QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter, note)
