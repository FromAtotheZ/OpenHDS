"""The trend chart of the Multimeter panel: the columns of a metertrend.Trend over the time of day.

Each column is drawn as a bar from its lowest to its highest reading, with the mean as a line
through them; a column without a reading is a gap in both. Where readings were no numbers
(overload, a zero that may be one, hold) a red tick stands at the bottom edge. The wheel zooms the time axis and a
drag moves it; the value axis fits itself to what is in view. While nobody has zoomed, the chart
follows the readings and shows all of them (`following`); `show_all` goes back to that. A dashed
line follows the mouse and `cursorMoved` reports its time, for the read-out above the chart.
"""
import datetime
import time

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from .. import theme

pg.setConfigOptions(antialias=False, useOpenGL=False)


class ClockAxis(pg.DateAxisItem):
    """The time of day under the chart, written the same way at every zoom: 14:03, 14:03:05, 14:03:05.25."""

    def tickStrings(self, values, scale, spacing):
        out = []
        for value in values:
            try:
                when = datetime.datetime.fromtimestamp(value)
            except (OverflowError, OSError, ValueError):
                out.append("")
                continue
            if spacing >= 86400:
                out.append(when.strftime("%d %b"))
            elif spacing >= 60:
                out.append(when.strftime("%H:%M"))
            elif spacing >= 1:
                out.append(when.strftime("%H:%M:%S"))
            else:
                out.append(when.strftime("%H:%M:%S") + (".%03d" % (when.microsecond // 1000)).rstrip("0").rstrip("."))
        return out


class TrendPlot(pg.PlotWidget):
    cursorMoved = QtCore.Signal(float)          # the time under the mouse (the PC's clock)

    def __init__(self, parent=None):
        self.time_axis = ClockAxis(orientation="bottom")
        super().__init__(parent=parent, background=theme.PLOT, axisItems={"bottom": self.time_axis})
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.setMinimumHeight(140)
        item = self.getPlotItem()
        item.setMenuEnabled(False)
        item.hideButtons()
        item.showGrid(x=True, y=True, alpha=0.18)
        for name in ("left", "bottom"):
            axis = item.getAxis(name)
            axis.setPen(pg.mkPen(theme.TICK))
            axis.setTextPen(pg.mkPen(theme.MUTED))
            axis.setStyle(tickFont=theme.mono_font(11), tickLength=-5)
        item.getAxis("left").setWidth(64)
        self.time_axis.setHeight(24)                # fixed: it must not shrink to nothing while the chart is empty
        item.getAxis("left").enableAutoSIPrefix(True)
        self.box = item.getViewBox()
        self.box.setMouseEnabled(x=True, y=False)
        self.box.setDefaultPadding(0.0)
        self.box.disableAutoRange()
        band = QtGui.QColor(theme.CH2)
        band.setAlpha(110)
        self.bars = pg.BarGraphItem(x=[], y0=[], height=[], width=1.0, brush=band, pen=None)     # lowest to highest, per column
        self.mean = pg.PlotCurveItem(pen=pg.mkPen(theme.TEXT, width=1.5), connect="finite")
        self.marks = pg.ScatterPlotItem(size=5, symbol="s", pen=None, brush=pg.mkBrush(theme.RED))
        for curve in (self.bars, self.mean, self.marks):
            item.addItem(curve, ignoreBounds=True)
        pen = QtGui.QPen(QtGui.QColor(theme.MUTED), 1, QtCore.Qt.DashLine)
        pen.setCosmetic(True)
        self.cursor = pg.InfiniteLine(angle=90, movable=False, pen=pen)
        self.cursor.hide()
        item.addItem(self.cursor, ignoreBounds=True)
        self.empty = pg.TextItem("", color=theme.MUTED, anchor=(0.5, 0.5))
        self.empty.setFont(theme.ui_font(13))
        item.addItem(self.empty, ignoreBounds=True)
        self.following = True
        self._fitting = False
        self._columns = None                # (t, lo, hi, mean, n, marks) of the trend on show
        self._dt = 1.0
        self._mark_times = np.empty(0)
        self.box.sigRangeChangedManually.connect(self._zoomed_by_hand)
        self.box.sigXRangeChanged.connect(lambda *a: self._fit_values())
        self.scene().sigMouseMoved.connect(self._mouse_moved)

    # ---- data ----

    def set_trend(self, trend, unit="", message="The trend starts with the first counted reading."):
        """Draw a metertrend.Trend (None: nothing). unit: V, A, Ω or F for the value axis."""
        self.getPlotItem().getAxis("left").setLabel(units=unit) if unit else None
        if trend is None or trend.used == 0:
            self._columns = None
            self.bars.setOpts(x=[], y0=[], height=[], width=1.0)
            self.mean.setData(np.empty(0), np.empty(0))
            self.marks.setData([], [])
            self._mark_times = np.empty(0)
            self.empty.setText(message)
            now = time.time()
            self.box.setLimits(xMin=None, xMax=None, minXRange=None)
            self.box.setRange(xRange=(now - 60, now), yRange=(0, 1), padding=0)      # a minute of clock for the axis to show
            self.empty.setPos(now - 30, 0.5)
            self.empty.show()
            self.cursor.hide()
            return
        self.empty.hide()
        t, lo, hi, mean, n, marks = trend.columns()
        self._columns, self._dt = (t, lo, hi, mean, n, marks), trend.dt
        centre = t + trend.dt / 2
        filled = n > 0
        self.bars.setOpts(x=centre[filled], y0=lo[filled], height=hi[filled] - lo[filled], width=trend.dt)
        self.mean.setData(centre, mean)
        self._mark_times = centre[marks > 0]
        start, end = float(t[0]), float(t[-1] + trend.dt)
        self.box.setLimits(xMin=start - trend.dt, xMax=end + trend.dt, minXRange=trend.dt * 4)
        if self.following:
            self.box.setXRange(start, end, padding=0)
        self._fit_values()

    def _fit_values(self):
        """The value axis takes in what the time axis shows."""
        if self._columns is None or self._fitting:
            return
        t, lo, hi, mean, n, marks = self._columns
        (x0, x1), (y0, y1) = self.box.viewRange()
        seen = (t + self._dt >= x0) & (t <= x1) & (n > 0)
        if seen.any():
            low, high = float(np.nanmin(lo[seen])), float(np.nanmax(hi[seen]))
            pad = (high - low) * 0.12 or max(abs(high) * 0.01, 1e-9)
            low, high = low - pad, high + pad
        else:
            low, high = y0, y1
        self._fitting = True                        # (setting the value range reports a range change of its own)
        try:
            if abs(low - y0) + abs(high - y1) > 1e-12 * max(abs(low), abs(high), 1e-300):
                self.box.setYRange(low, high, padding=0)
            self.marks.setData(self._mark_times, np.full(len(self._mark_times), low + (high - low) * 0.03))
        finally:
            self._fitting = False

    # ---- the view ----

    def _zoomed_by_hand(self, *args):
        self.following = False

    def show_all(self):
        """Back to following the readings with everything in view."""
        self.following = True
        if self._columns is not None:
            t = self._columns[0]
            self.box.setXRange(float(t[0]), float(t[-1] + self._dt), padding=0)

    def set_view(self, t0, t1):
        """Show this stretch of time (as a zoom by hand would)."""
        self.following = False
        self.box.setXRange(t0, t1, padding=0)

    def view(self):
        (t0, t1), _ = self.box.viewRange()
        return t0, t1

    # ---- the cursor ----

    def set_cursor(self, t):
        """Put the dashed line at this time (None: away)."""
        if t is None:
            self.cursor.hide()
        else:
            self.cursor.setValue(t)
            self.cursor.show()

    def _mouse_moved(self, position):
        if self._columns is None or not self.box.sceneBoundingRect().contains(position):
            return
        t = self.box.mapSceneToView(position).x()
        self.set_cursor(t)
        self.cursorMoved.emit(float(t))
