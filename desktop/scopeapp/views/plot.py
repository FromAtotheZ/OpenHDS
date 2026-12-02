"""The waveform plot and the three strips that share its time axis.

    ScopePlot       the traces on a 12 x 8 division screen (pyqtgraph): CH1, CH2 and A - B in
                    divisions, the trigger level and position, zoom and pan in time only. A
                    drag with the left button moves the window with the mouse; one that goes on
                    past an end of the record asks for the capture before or after it
    OverviewStrip  the whole capture with one box per packet and the window the plot shows
    ByteLane        the decoded bytes and fields under the waveform, at their sample positions
    TimeAxis        five time labels under it

All of them work in seconds from the start of the record (or from the left edge of the live screen).
"""
import math

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from .. import theme, units

pg.setConfigOptions(antialias=False, useOpenGL=False)

BOX_STYLES = {                      # border, fill, text
    "byte": (theme.BYTE_BORDER, theme.BYTE_BG, theme.TEXT),
    "mark": (theme.MARK_BORDER, theme.MARK_BG, theme.TEXT),
    "rdm": (theme.RDM_BORDER, theme.RDM_BG, theme.RDM_INK),
    "bad": (theme.RED, theme.RED_BG, theme.RED_INK),
    "ghost": (theme.BYTE_BORDER, None, theme.MUTED),
    "doubt": (theme.MARK_BORDER, None, theme.MUTED),        # a reading that is not sure: dashed, grey italics
}


def _tag(painter, text, colour, x=None, y=None, side="left", font=None):
    """A small filled tag at an edge of the plot, as the mockups have for 1, 2, A−B and T."""
    painter.setFont(font)
    width = max(10, QtGui.QFontMetrics(font).horizontalAdvance(text)) + 8
    if side == "left":
        rect = QtCore.QRectF(0, y - 7.5, width, 15)
    elif side == "right":
        rect = QtCore.QRectF(x - width, y - 7.5, width, 15)
    else:
        rect = QtCore.QRectF(x - width / 2, 0, width, 15)
    path = QtGui.QPainterPath()
    path.addRoundedRect(rect, 3, 3)
    painter.fillPath(path, QtGui.QColor(colour))
    painter.setPen(QtGui.QColor(theme.BG))
    painter.drawText(rect, QtCore.Qt.AlignCenter, text)


EDGE_PULL = 0.25                    # a drag steps to the next capture this share of the plot's width past the edge
KEY_PAN = 0.1                       # an arrow key moves the window by this share of itself


class _TimeBox(pg.ViewBox):
    """The plot's view box. A drag with the left button is the plot's own (ScopePlot._dragged);
    the other buttons and the wheel stay pyqtgraph's."""
    dragged = None

    def mouseDragEvent(self, ev, axis=None):
        if ev.button() == QtCore.Qt.LeftButton and self.dragged is not None:
            ev.accept()
            self.dragged(ev)
        else:
            super().mouseDragEvent(ev, axis=axis)


class ScopePlot(pg.PlotWidget):
    viewChanged = QtCore.Signal(float, float)           # the time range on show
    clicked = QtCore.Signal(float)                      # a click (not a drag) at this time
    dragStarted = QtCore.Signal()                       # the left button took hold of the picture
    edgePulled = QtCore.Signal(int)                     # a drag went on past the start (-1) or the end (+1)
    stepAsked = QtCore.Signal(int)                      # Page Up (-1) / Page Down (+1): the capture before / after

    def __init__(self, parent=None):
        super().__init__(parent=parent, background=theme.PLOT, viewBox=_TimeBox())
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.setMinimumHeight(160)
        item = self.getPlotItem()
        for axis in ("left", "bottom", "top", "right"):
            item.hideAxis(axis)
        item.setMenuEnabled(False)
        item.hideButtons()
        item.setContentsMargins(0, 0, 0, 0)
        item.layout.setContentsMargins(0, 0, 0, 0)
        self.box = item.getViewBox()
        self.box.setMouseEnabled(x=True, y=False)
        self.box.setDefaultPadding(0.0)
        self.box.disableAutoRange()
        self.box.setYRange(-4, 4, padding=0)
        self.box.dragged = self._dragged
        self.total = 1.0
        self._pannable = False
        self._drag = None               # during a drag: [mouse x, start of the window, its length] where it took hold
        self._pulled = False            # past the edge by EDGE_PULL, and said so
        self._landing = None            # while edgePulled is out: (mouse x, length of the window)
        self._tags = []               # (text, colour, side, value): value is divisions (left / right) or seconds (top)
        self._tag_font = theme.mono_font(10, 600)
        self.level = pg.InfiniteLine(angle=0, movable=False)
        pen = QtGui.QPen(QtGui.QColor(248, 124, 32, 140), 1, QtCore.Qt.CustomDashLine)
        pen.setDashPattern([4, 5])
        pen.setCosmetic(True)
        self.level.setPen(pen)
        self.level.hide()
        item.addItem(self.level, ignoreBounds=True)
        self.curves = {}
        for name, colour in (("ch1", theme.CH1), ("ch2", theme.CH2), ("math", theme.MATH)):
            curve = pg.PlotCurveItem(pen=pg.mkPen(colour, width=1.6), connect="all")
            curve.hide()
            item.addItem(curve, ignoreBounds=True)
            self.curves[name] = curve
        self.set_total(1.0)
        self.box.sigXRangeChanged.connect(self._range_changed)
        self.scene().sigMouseClicked.connect(self._clicked)

    # ---- data ----

    def set_total(self, seconds, keep_view=False):
        """The length of what is shown. A new length shows all of it; the same length keeps the zoom."""
        seconds = max(float(seconds), 1e-9)
        changed = not math.isclose(seconds, self.total, rel_tol=1e-9)
        self.total = seconds
        self.box.setLimits(xMin=0.0, xMax=seconds, minXRange=seconds / 2000, maxXRange=seconds)
        if changed or not keep_view:
            self.box.setXRange(0.0, seconds, padding=0)

    def set_trace(self, name, t=None, y=None):
        """Draw a trace: times in seconds, values in divisions. None hides it."""
        curve = self.curves[name]
        if t is None or y is None or len(t) == 0:
            curve.hide()
            return
        curve.setData(np.asarray(t, dtype=float), np.asarray(y, dtype=float))
        curve.show()

    def set_envelope(self, name, t, top, bottom):
        """Draw a (max, min) trace as the scope does: every column from its lowest to its highest
        value, entered where the column before was left. On a rising signal that is bottom first, on
        a falling one top first; always going top -> bottom drew a clean ramp as a sawtooth."""
        t = np.asarray(t, dtype=float)
        top, bottom = np.asarray(top, dtype=float), np.asarray(bottom, dtype=float)
        middle = (top + bottom) / 2
        rising = np.gradient(middle) >= 0 if len(t) > 1 else np.ones(len(t), dtype=bool)
        x = np.repeat(t, 2)
        y = np.empty(len(x))
        y[0::2] = np.where(rising, bottom, top)
        y[1::2] = np.where(rising, top, bottom)
        self.set_trace(name, x, y)

    def set_trigger_level(self, divisions):
        if divisions is None:
            self.level.hide()
        else:
            self.level.setValue(divisions)
            self.level.show()

    def set_tags(self, tags):
        """tags: (text, colour, side, value) with side left / right (value in divisions) or top (seconds)."""
        self._tags = list(tags)
        self.viewport().update()

    def blank(self):
        """Take every trace and mark off the screen. (Not "clear": PlotWidget hands that name to its
        plot item, where it removes the curve items themselves.)"""
        for name in self.curves:
            self.set_trace(name)
        self.set_trigger_level(None)
        self.set_tags([])

    # ---- the view ----

    def view(self):
        (t0, t1), _ = self.box.viewRange()
        return t0, t1

    def set_view(self, t0, t1):
        t0, t1 = max(0.0, t0), min(self.total, t1)
        if t1 > t0:
            self.box.setXRange(t0, t1, padding=0)

    def show_all(self):
        self.box.setXRange(0.0, self.total, padding=0)

    def _range_changed(self, *args):
        self.viewChanged.emit(*self.view())
        self.viewport().update()

    def _clicked(self, event):
        if event.button() == QtCore.Qt.LeftButton and not event.double():
            self.clicked.emit(self.box.mapSceneToView(event.scenePos()).x())
        elif event.double():
            self.show_all()

    def wheelEvent(self, event):
        super().wheelEvent(event)
        self.box.setYRange(-4, 4, padding=0)

    # ---- moving it by hand ----

    def set_pannable(self, on):
        """Is there a picture to take hold of? The cursor says so: an open hand."""
        on = bool(on)
        if on != self._pannable:
            self._pannable = on
            self._show_cursor()

    def _show_cursor(self):
        if self._drag is not None:
            self.viewport().setCursor(QtCore.Qt.ClosedHandCursor)
        elif self._pannable:
            self.viewport().setCursor(QtCore.Qt.OpenHandCursor)
        else:
            self.viewport().unsetCursor()

    def _window_at(self, start, length):
        """Show `length` seconds from `start`, kept inside the record. Returns the start it got."""
        length = min(length, self.total)
        start = min(max(start, 0.0), self.total - length)
        self.box.setXRange(start, start + length, padding=0)
        return start

    def _dragged(self, ev):
        """A step of a drag with the left button: the window goes with the mouse, so that what was
        under the cursor stays there; up and down does nothing. At an end of the record the window
        stops, and once the mouse is EDGE_PULL of the plot's width further out, edgePulled goes
        out - one time, until the mouse comes back inside that or somebody lands another capture."""
        x = ev.scenePos().x()
        t0, t1 = self.view()
        length = t1 - t0
        if ev.isStart():
            self._drag = [ev.buttonDownScenePos().x(), t0, length]
            self._pulled = False
            self._show_cursor()
            self.dragStarted.emit()
        if self._drag is None:
            return
        pixels = self.box.width()
        if pixels > 0 and length > 0:
            if not math.isclose(length, self._drag[2], rel_tol=1e-9):     # zoomed meanwhile: take hold anew
                self._drag = [x, t0, length]
            per_pixel = length / pixels
            wanted = self._drag[1] - (x - self._drag[0]) * per_pixel
            over = (wanted - self._window_at(wanted, length)) / per_pixel   # pixels past the start (-) or the end (+)
            if abs(over) < EDGE_PULL * pixels:
                self._pulled = False
            elif not self._pulled:
                self._pulled = True
                self._landing = (x, length)
                try:
                    self.edgePulled.emit(-1 if over < 0 else 1)
                finally:
                    self._landing = None
        if ev.isFinish():
            self._drag = None
            self._show_cursor()

    def land(self, direction):
        """The answer to edgePulled: the capture before (-1) or after (+1) is on show now. The
        window, as long as it was, goes to the edge that adjoins the capture it came from - the end
        of the one before, the start of the one after - and the drag goes on from there."""
        if self._landing is not None:
            x, length = self._landing
        else:
            x, length = None, self.view()[1] - self.view()[0]
        length = min(length, self.total)
        start = self._window_at(self.total - length if direction < 0 else 0.0, length)
        if self._drag is not None and x is not None:
            self._drag = [x, start, self.view()[1] - self.view()[0]]
            self._pulled = False

    def pan(self, share):
        """Move the window by this share of its length (negative: towards the start)."""
        t0, t1 = self.view()
        self._window_at(t0 + share * (t1 - t0), t1 - t0)

    def keyPressEvent(self, event):
        key = event.key()
        if event.modifiers() & ~QtCore.Qt.KeypadModifier:
            super().keyPressEvent(event)
        elif key in (QtCore.Qt.Key_Left, QtCore.Qt.Key_Right):
            self.pan(-KEY_PAN if key == QtCore.Qt.Key_Left else KEY_PAN)
        elif key in (QtCore.Qt.Key_PageUp, QtCore.Qt.Key_PageDown):
            self.stepAsked.emit(-1 if key == QtCore.Qt.Key_PageUp else 1)
        else:
            super().keyPressEvent(event)

    # ---- the fixed parts of the picture ----

    def drawBackground(self, painter, rect):
        super().drawBackground(painter, rect)
        painter.save()
        painter.resetTransform()
        w, h = self.viewport().width(), self.viewport().height()
        painter.setPen(QtGui.QPen(QtGui.QColor(theme.GRID), 1))
        for k in range(1, 12):
            if k != 6:
                x = round(w * k / 12)
                painter.drawLine(x, 0, x, h)
        for k in range(1, 8):
            if k != 4:
                y = round(h * k / 8)
                painter.drawLine(0, y, w, y)
        painter.setPen(QtGui.QPen(QtGui.QColor(theme.GRID_CENTRE), 1))
        painter.drawLine(round(w / 2), 0, round(w / 2), h)
        painter.drawLine(0, round(h / 2), w, round(h / 2))
        painter.restore()

    def drawForeground(self, painter, rect):
        super().drawForeground(painter, rect)
        if not self._tags:
            return
        painter.save()
        painter.resetTransform()
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        w, h = self.viewport().width(), self.viewport().height()
        t0, t1 = self.view()
        for text, colour, side, value in self._tags:
            if side == "top":
                if t1 > t0 and t0 <= value <= t1:
                    _tag(painter, text, colour, x=(value - t0) / (t1 - t0) * w, side="top", font=self._tag_font)
            else:
                y = min(h - 8, max(8, (4 - value) / 8 * h))
                _tag(painter, text, colour, x=w, y=y, side=side, font=self._tag_font)
        painter.restore()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resetCachedContent()


class TimeAxis(QtWidgets.QWidget):
    """Five labels along the plot: `0.370 ms  0.520  0.670  0.820  0.970 ms`."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(16)
        self._range = (0.0, 1.0)
        self._total = 1.0
        self._font = theme.mono_font(11)
        self._on = True

    def set_range(self, t0, t1, total=None):
        self._range = (t0, t1)
        if total is not None:
            self._total = total
        self.update()

    def set_on(self, on):
        self._on = on
        self.update()

    def labels(self):
        t0, t1 = self._range
        factor, unit = next(((f, u) for f, u in ((1.0, "s"), (1e-3, "ms"), (1e-6, "µs")) if self._total >= f * 0.999),
                            (1e-9, "ns"))
        step = (t1 - t0) / 4 / factor
        digits = 1 if step >= 1 else 2 if step >= 0.2 else 3
        out = []
        for k in range(5):
            value = (t0 + (t1 - t0) * k / 4) / factor
            text = "0" if abs(value) < 10 ** -(digits + 1) else f"{value:.{digits}f}"
            out.append(f"{text} {unit}" if k in (0, 4) else text)
        return out

    def paintEvent(self, event):
        if not self._on:
            return
        p = QtGui.QPainter(self)
        p.setFont(self._font)
        p.setPen(QtGui.QColor(theme.MUTED))
        w = self.width()
        for k, text in enumerate(self.labels()):
            rect = QtCore.QRectF(w * k / 4 - 60, 2, 120, 14)
            align = QtCore.Qt.AlignHCenter
            if k == 0:
                rect, align = QtCore.QRectF(0, 2, 120, 14), QtCore.Qt.AlignLeft
            elif k == 4:
                rect, align = QtCore.QRectF(w - 120, 2, 120, 14), QtCore.Qt.AlignRight
            p.drawText(rect, align | QtCore.Qt.AlignVCenter, text)


def _draw_box(p, rect, text, style, font, clip, left=False):
    border, fill, ink = BOX_STYLES[style]
    if fill:
        p.fillRect(rect, QtGui.QColor(fill))
    if style == "doubt":                    # the app's sign for "not confirmed", as on a setting waiting for its read-back
        p.setPen(QtGui.QPen(QtGui.QColor(border), 1, QtCore.Qt.DashLine))
        font = QtGui.QFont(font)
        font.setItalic(True)
        p.setFont(font)
    else:
        p.setPen(QtGui.QColor(border))
        p.setFont(font)
    p.drawRect(rect.adjusted(0, 0, -1, -1))
    seen = rect.intersected(clip).adjusted(3, 0, -3, 0)
    if text and seen.width() >= 8:
        metrics = QtGui.QFontMetrics(font)
        if metrics.horizontalAdvance(text) > seen.width():
            if seen.width() < 54:
                return
            text = metrics.elidedText(text, QtCore.Qt.ElideRight, int(seen.width()))
            left = True
        p.setPen(QtGui.QColor(ink))
        p.drawText(seen, (QtCore.Qt.AlignLeft if left else QtCore.Qt.AlignHCenter) | QtCore.Qt.AlignVCenter, text)


class ByteLane(QtWidgets.QWidget):
    """Two rows of boxes on the plot's time axis: the bytes (or, zoomed out, the packets) above,
    what they mean below."""
    packetPicked = QtCore.Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(52)
        self._lane = None
        self._rate = 1.0
        self._range = (0.0, 1.0)
        self._font = theme.mono_font(11)
        self.setCursor(QtCore.Qt.PointingHandCursor)

    def set_lane(self, lane, sample_rate):
        self._lane, self._rate = lane, float(sample_rate or 1.0)
        self.update()

    def set_range(self, t0, t1):
        self._range = (t0, t1)
        self.update()

    def _x(self, sample):
        t0, t1 = self._range
        return (sample / self._rate - t0) / (t1 - t0) * (self.width() - 2) + 1

    def detailed(self):
        """Are single bytes wide enough to draw (else the rows show packets and timing)?"""
        t0, t1 = self._range
        slot = getattr(self._lane, "slot", None) or 11 / 250_000          # one slot in seconds (rows.Lane.slot: another protocol's)
        return (self.width() - 2) * slot / max(t1 - t0, 1e-12) >= 16

    def rows(self):
        """(upper boxes, lower boxes) for the current zoom."""
        if self._lane is None:
            return [], []
        if self.detailed():
            return self._lane.bytes, self._lane.fields + self._lane.timing
        return self._lane.packets, self._lane.timing

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QtGui.QColor(theme.PLOT))
        p.setPen(QtGui.QColor(theme.LINE))
        p.drawLine(0, 0, 0, h - 1)
        p.drawLine(w - 1, 0, w - 1, h - 1)
        p.drawLine(0, h - 1, w - 1, h - 1)
        clip = QtCore.QRectF(1, 0, w - 2, h)
        p.setClipRect(clip)
        p.setFont(self._font)
        upper, lower = self.rows()
        for boxes, top in ((upper, 3), (lower, 27)):
            for box in boxes:
                x0, x1 = self._x(box.start), self._x(box.end)
                if x1 < 0 or x0 > w or x1 - x0 < 1.5:
                    continue
                rect = QtCore.QRectF(round(x0), top, max(2, round(x1) - round(x0)), 22)
                _draw_box(p, rect, box.text, box.style, self._font, clip)

    def mousePressEvent(self, event):
        if self._lane is None:
            return
        x = event.position().x()
        for box in self._lane.packets:
            if self._x(box.start) <= x <= self._x(box.end):
                self.packetPicked.emit(box.packet)
                return


class OverviewStrip(QtWidgets.QWidget):
    """The whole capture: a label, one box per packet, and the window the plot shows."""
    packetPicked = QtCore.Signal(int)
    windowMoved = QtCore.Signal(float)                  # the user asks for the window centred on this time

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(21)
        self._label = ""
        self._boxes = []
        self._samples = 1
        self._rate = 1.0
        self._range = (0.0, 1.0)
        self._font = theme.mono_font(11)
        self._small = theme.mono_font(10)
        self._label_width = 0

    def set_capture(self, label, boxes, samples, sample_rate):
        self._label, self._boxes, self._samples, self._rate = label, list(boxes), max(1, samples), float(sample_rate or 1)
        self._label_width = QtGui.QFontMetrics(self._font).horizontalAdvance(label) + 17 if label else 0
        self.update()

    def set_range(self, t0, t1):
        self._range = (t0, t1)
        self.update()

    def label(self):
        return self._label

    def _strip(self):
        return QtCore.QRectF(self._label_width, 0, self.width() - self._label_width - 1, self.height())

    def _x(self, seconds):
        strip = self._strip()
        return strip.left() + seconds * self._rate / self._samples * strip.width()

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        w, h = self.width(), self.height()
        outline = QtGui.QPainterPath()
        outline.addRoundedRect(QtCore.QRectF(0.5, 0.5, w - 1, h + 6), 4, 4)
        p.fillPath(outline, QtGui.QColor(theme.PLOT))
        p.setPen(QtGui.QColor(theme.LINE))
        p.drawPath(outline)
        p.setRenderHint(QtGui.QPainter.Antialiasing, False)
        if self._label:
            p.setFont(self._font)
            p.setPen(QtGui.QColor(theme.MUTED))
            p.drawText(QtCore.QRectF(8, 0, self._label_width, h), QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft, self._label)
            p.setPen(QtGui.QColor(theme.LINE))
            p.drawLine(self._label_width - 1, 1, self._label_width - 1, h)
        strip = self._strip()
        p.setClipRect(strip.adjusted(0, 1, 0, 0))
        p.setFont(self._small)
        for box in self._boxes:
            x0, x1 = self._x(box.start / self._rate), self._x(box.end / self._rate)
            rect = QtCore.QRectF(round(x0), 2, max(3, round(x1) - round(x0)), h - 4)
            _draw_box(p, rect, box.text, box.style, self._small, strip, left=True)
        t0, t1 = self._range
        window = QtCore.QRectF(self._x(t0), 0, max(2.0, self._x(t1) - self._x(t0)), h)
        if window.width() < strip.width() - 1:
            p.fillRect(window, QtGui.QColor(232, 237, 242, 41))
            p.setPen(QtGui.QColor(theme.TEXT))
            p.drawRect(window.adjusted(0, 0, -1, -1))

    def _time_at(self, x):
        strip = self._strip()
        return (x - strip.left()) / max(1.0, strip.width()) * self._samples / self._rate

    def mousePressEvent(self, event):
        x = event.position().x()
        if x < self._label_width:
            return
        seconds = self._time_at(x)
        t0, t1 = self._range
        if not t0 <= seconds <= t1:
            for box in self._boxes:
                if box.start <= seconds * self._rate <= box.end:
                    self.packetPicked.emit(box.packet)
                    return
        self.windowMoved.emit(seconds)

    def mouseMoveEvent(self, event):
        if event.buttons() & QtCore.Qt.LeftButton and event.position().x() >= self._label_width:
            self.windowMoved.emit(self._time_at(event.position().x()))
