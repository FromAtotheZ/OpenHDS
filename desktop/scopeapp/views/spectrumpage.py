"""The Spectrum page of the results panel: the spectrum of the capture on show (or, coarse, of the
live screen trace). Along the top the four choices - channel, window, captures averaged, scale - and
the read-out of the point under the mouse; the plot under them; at the right the strongest peaks and
the distortion figures, with the reason where a figure is not given.

The plot carries nothing but the curve, the axes and the numbered peak markers: every word is beside
it. The page keeps no setting of its own: it reports a choice (`settingChosen`) and shows what
spectrumbench tells it (`set_settings`, `show`, `show_empty`).
"""
import math

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from .. import spectrum, theme, units
from ..widgets.basic import frame, hbox, heading, label, vbox
from ..widgets.controls import Dropdown, Segmented
from ..widgets.table import Cell, Column, FlatTable

pg.setConfigOptions(antialias=False, useOpenGL=False)

SOURCE_COLOURS = {"ch1": theme.CH1, "ch2": theme.CH2, "diff": theme.MATH}
PEAKS = 5                           # rows of the peak table
DB_SPAN = 140                       # dB the value axis shows at most under dBV
HEADROOM = 10                       # dB over the highest bin at least: room for its marker and number


def signed(value, places=1):
    """`+3.6`, `−20.0`: the UI's minus sign."""
    return f"{value:+.{places}f}".replace("-", units.MINUS)


def level_text(power, scale):
    """A level as the table and the read-out print it: `+3.6 dBV`, or `1.70 V rms`, `12.3 mV rms`, `45.1 µV rms`."""
    if scale == "dbv":
        return f"{signed(float(spectrum.dbv(power)))} dBV"
    v = math.sqrt(max(power, 0.0))
    if v == 0 or v >= 0.9995e-3:
        return f"{units.volts(v)} rms"
    micro = v * 1e6
    return f"{micro:.0f} µV rms" if micro >= 99.95 else f"{micro:.1f} µV rms" if micro >= 9.995 else f"{micro:.2f} µV rms"


class SpectrumPlot(pg.PlotWidget):
    pointed = QtCore.Signal(int)                # the bin under the mouse

    def __init__(self, parent=None):
        super().__init__(parent=parent, background=theme.PLOT)
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.setMinimumHeight(120)
        item = self.getPlotItem()
        item.setMenuEnabled(False)
        item.hideButtons()
        item.showGrid(x=True, y=True, alpha=0.18)
        for name in ("left", "bottom"):
            axis = item.getAxis(name)
            axis.setPen(pg.mkPen(theme.TICK))
            axis.setTextPen(pg.mkPen(theme.MUTED))
            axis.setStyle(tickFont=theme.mono_font(11), tickLength=-5)
            axis.label.setFont(theme.mono_font(11))
        item.getAxis("left").setWidth(58)
        item.getAxis("bottom").setHeight(36)
        item.setLabel("bottom", units="Hz", color=theme.MUTED)
        self.box = item.getViewBox()
        self.box.setMouseEnabled(x=True, y=False)
        self.box.setDefaultPadding(0.0)
        self.box.disableAutoRange()
        self.curve = pg.PlotCurveItem(pen=pg.mkPen(theme.CH1, width=1.3))
        self.markers = pg.ScatterPlotItem(size=9, symbol="t", pen=None, brush=pg.mkBrush(theme.TEXT))
        for part in (self.curve, self.markers):
            item.addItem(part, ignoreBounds=True)
        pen = QtGui.QPen(QtGui.QColor(theme.MUTED), 1, QtCore.Qt.DashLine)
        pen.setCosmetic(True)
        self.cursor = pg.InfiniteLine(angle=90, movable=False, pen=pen)
        self.cursor.hide()
        item.addItem(self.cursor, ignoreBounds=True)
        self.numbers = []                       # a small number over each peak marker
        self._freq = None
        self._band = None
        self._scale = None
        self.scene().sigMouseMoved.connect(self._mouse_moved)
        self.scene().sigMouseClicked.connect(self._clicked)
        self.set_scale("dbv")

    # ---- data ----

    def set_scale(self, scale):
        if scale != self._scale:
            self._scale = scale
            self.getPlotItem().setLabel("left", units="dBV" if scale == "dbv" else "V", color=theme.MUTED)
            self.getPlotItem().getAxis("left").enableAutoSIPrefix(scale != "dbv")

    def set_spectrum(self, freq, values, colour, scale, marks):
        """Draw a spectrum. marks: (frequency, value) of each peak, strongest first."""
        self.set_scale(scale)
        self._freq = np.asarray(freq)
        self.curve.setData(self._freq, np.asarray(values))
        self.curve.setPen(pg.mkPen(colour, width=1.3))
        self.markers.setData([m[0] for m in marks], [m[1] for m in marks])
        while len(self.numbers) < len(marks):
            number = pg.TextItem("", color=theme.MUTED, anchor=(0.5, 1.25))
            number.setFont(theme.mono_font(10))
            self.getPlotItem().addItem(number, ignoreBounds=True)
            self.numbers.append(number)
        for k, number in enumerate(self.numbers):
            number.setVisible(k < len(marks))
            if k < len(marks):
                number.setText(str(k + 1))
                number.setPos(*marks[k])
        band = float(self._freq[-1]) if len(self._freq) else 1.0
        if band != self._band:                  # a new band shows all of it; the same band keeps the zoom
            self._band = band
            self.box.setLimits(xMin=0.0, xMax=band, minXRange=band / 2000)
            self.show_band()
        self._fit(np.asarray(values), scale)

    def _fit(self, values, scale):
        """The value axis: from the floor to above the highest bin, in steps of 10 dB, so that it
        stands still while the captures come; volts from 0 to the highest bin and a fifth more. The
        room over the highest bin is for its marker and number."""
        if len(values) < 2:
            return
        if scale == "dbv":
            high = 10 * math.ceil((float(values[1:].max()) + HEADROOM) / 10)
            low = max(10 * math.floor((float(np.median(values[1:])) - 10) / 10), high - DB_SPAN)
        else:
            low, high = 0.0, max(float(values.max()) * 1.2, 1e-12)
        (_, _), (y0, y1) = self.box.viewRange()
        if abs(y0 - low) + abs(y1 - high) > 1e-9 * max(abs(high), 1e-12):
            self.box.setYRange(low, high, padding=0)

    def show_band(self):
        """The whole band, 0 Hz to half the sample rate."""
        if self._band:
            self.box.setXRange(0.0, self._band, padding=0)

    def blank(self):
        """Nothing drawn. (Not `clear`: PlotWidget hands that name to its PlotItem, whose clear takes every
        item off the plot for good.)"""
        self._freq = None
        self.curve.setData([], [])
        self.markers.setData([], [])
        for number in self.numbers:
            number.hide()
        self.cursor.hide()

    # ---- the mouse ----

    def bin_at(self, frequency):
        """The bin nearest a frequency (None with nothing drawn)."""
        if self._freq is None or len(self._freq) < 2:
            return None
        step = float(self._freq[1] - self._freq[0])
        return int(np.clip(round(frequency / step), 0, len(self._freq) - 1))

    def point(self, k):
        """Put the dashed line at bin k (None: away)."""
        if k is None or self._freq is None:
            self.cursor.hide()
            return
        self.cursor.setValue(float(self._freq[k]))
        self.cursor.show()

    def _mouse_moved(self, position):
        if self._freq is None or not self.box.sceneBoundingRect().contains(position):
            return
        k = self.bin_at(self.box.mapSceneToView(position).x())
        if k is not None:
            self.point(k)
            self.pointed.emit(k)

    def _clicked(self, event):
        if event.double() and self._freq is not None:
            self.show_band()


class SpectrumPage(QtWidgets.QWidget):
    settingChosen = QtCore.Signal(str, object)          # source, window, average or scale, and its value

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = vbox(self, 6, (10, 8, 10, 8))
        bar = hbox(None, 6)
        self.source = Segmented(spectrum.SOURCES, height=26, px=12.5, pad=8, tip="Channel")
        self.window = Dropdown(spectrum.WINDOWS, tip="Window")
        self.window.setFixedWidth(112)
        self.average = Segmented([(n, str(n)) for n in spectrum.AVERAGES], height=26, px=12.5, pad=8,
                                 tip="Captures averaged")
        self.average.setToolTip("Power average over this many captures: the one on show and those before it")
        self.scale = Segmented(spectrum.SCALES, height=26, px=12.5, pad=8, tip="Scale")
        for k, (name, control) in enumerate((("Channel", self.source), ("Window", self.window),
                                             ("Average", self.average), ("Scale", self.scale))):
            if k:
                bar.addSpacing(10)
            bar.addWidget(label(name, 12, theme.MUTED))
            bar.addWidget(control)
        bar.addStretch(1)
        self.readout = label("", 12, theme.TEXT, mono=True)
        self.readout.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        bar.addWidget(self.readout)
        layout.addLayout(bar)
        body = hbox(None, 14)
        left = vbox(None, 4)
        self.note = label("", 11.5, theme.MUTED)
        self.note.setMinimumWidth(0)
        self.note.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        left.addWidget(self.note)
        holder = QtWidgets.QFrame()
        holder.setObjectName("plotframe")
        holder.setStyleSheet(f"QFrame#plotframe {{ border: 1px solid {theme.LINE}; background: {theme.PLOT}; }}")
        inner = vbox(holder, 0, (1, 1, 1, 1))
        self.plot = SpectrumPlot()
        inner.addWidget(self.plot)
        left.addWidget(holder, 1)
        body.addLayout(left, 1)
        line = frame("divider")
        line.setFixedWidth(1)
        body.addWidget(line)
        side = QtWidgets.QWidget()
        side.setFixedWidth(286)
        right = vbox(side, 4)
        right.addWidget(heading("Peaks"))
        self.table = FlatTable([Column("#", 26, True), Column("Frequency", 112, True), Column("Level", None, True)],
                               row_height=20)
        rows = self.table.verticalHeader().defaultSectionSize()      # the style keeps a row to its font: 23 px
        self.table.setFixedHeight(self.table.horizontalHeader().height() + PEAKS * rows + 2)    # five peaks, always
        right.addWidget(self.table)
        right.addSpacing(2)
        right.addWidget(heading("Distortion"))
        grid = QtWidgets.QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(2)
        self.figures = {}
        places = {"thd": (0, 0, 3), "sinad": (1, 0, 1), "enob": (1, 2, 1)}        # row, column, columns of the value
        for key, name, tip in (
                ("thd", "THD", "Total harmonic distortion: H2 to H9 against the fundamental, from the energy of "
                               "each harmonic's lobe less the noise under it"),
                ("sinad", "SINAD", "The fundamental against everything else in the band but DC"),
                ("enob", "ENOB", "Effective bits from SINAD: (SINAD − 1.76 dB) / 6.02 dB, for this signal as it "
                                 "fills the screen")):
            row, column, span = places[key]
            name_label = label(name, 12, theme.MUTED)
            name_label.setToolTip(tip)
            value = label("–", 12.5, theme.TEXT, mono=True)
            grid.addWidget(name_label, row, column)
            grid.addWidget(value, row, column + 1, 1, span)
            self.figures[key] = value
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        right.addLayout(grid)
        self.why = label("", 11.5, theme.MUTED)
        self.why.setWordWrap(True)
        right.addWidget(self.why)
        right.addStretch(1)
        body.addWidget(side)
        layout.addLayout(body, 1)
        self._result, self._scale = None, "dbv"
        self._pointing = None                   # the bin the read-out is of
        self.source.chosen.connect(lambda value: self.settingChosen.emit("source", value))
        self.window.chosen.connect(lambda value: self.settingChosen.emit("window", value))
        self.average.chosen.connect(lambda value: self.settingChosen.emit("average", value))
        self.scale.chosen.connect(lambda value: self.settingChosen.emit("scale", value))
        self.plot.pointed.connect(self._pointed)
        self.table.rowChosen.connect(self._peak_chosen)
        self.show_empty("")

    def set_settings(self, settings):
        """Show the choices in force (a spectrum.Settings)."""
        self.source.set_value(settings.source)
        self.window.set_value(settings.window)
        self.average.set_value(settings.average)
        self.scale.set_value(settings.scale)

    def show(self, result, scale, colour, note=""):
        """A spectrum.Analysis on the plot and in the side lists. note: the line over the plot."""
        self._result, self._scale = result, scale
        s = result.spectrum
        values = s.values(scale)
        self.plot.set_spectrum(s.freq, values, colour, scale, [(float(s.freq[p.bin]), float(values[p.bin]))
                                                               for p in result.peaks])
        self.table.set_rows([[Cell(str(k + 1), theme.MUTED, right=True), Cell(units.hertz(p.frequency, 5), right=True),
                              Cell(level_text(p.power, scale), right=True)] for k, p in enumerate(result.peaks)],
                            list(range(len(result.peaks))))
        d = result.distortion
        if d.thd is not None:
            self.figures["thd"].setText(f"{signed(d.thd_db)} dB · {d.thd_percent:.1f} %" if d.thd_percent < 99.95
                                        else f"{signed(d.thd_db)} dB · {d.thd_percent:.0f} %")
            self.figures["thd"].setToolTip(f"H2 to H{d.highest}" + ("" if d.highest == spectrum.HARMONICS else
                                                                     ": the higher ones lie past the band"))
        else:
            self.figures["thd"].setText("–")
            self.figures["thd"].setToolTip("")
        self.figures["sinad"].setText("–" if d.sinad is None else f"{d.sinad:.1f} dB")
        self.figures["enob"].setText("–" if d.enob is None else f"{d.enob:.1f} bits")
        why = d.why_sinad or d.why
        if not why and d.thd is not None and d.highest != spectrum.HARMONICS:
            why = f"THD counts H2 to H{d.highest}: the higher harmonics lie past the band."
        self.why.setText(why)
        self.why.setVisible(bool(why))
        self.note.setText(note)
        self.note.setToolTip(note)
        if self._pointing is not None and self._pointing < len(s.freq):     # the mouse stays: its read-out follows
            self._pointed(self._pointing)
        else:
            self._pointing = None
            self.readout.setText("")
            self.plot.point(None)

    def show_empty(self, message):
        """Nothing to draw: the reason over the empty plot."""
        self._result = None
        self.plot.blank()
        self.table.set_rows([])
        for value in self.figures.values():
            value.setText("–")
            value.setToolTip("")
        self.why.setText("")
        self.why.hide()
        self.note.setText(message)
        self.note.setToolTip(message)
        self.readout.setText("")
        self._pointing = None

    # ---- pointing ----

    def _pointed(self, k):
        if self._result is None:
            return
        s = self._result.spectrum
        self._pointing = k
        self.readout.setText(f"{units.hertz(float(s.freq[k]), 5)} · {level_text(float(s.power[k]), self._scale)}")

    def _peak_chosen(self, index):
        """A row of the peak table: the line and the read-out at its peak."""
        if self._result is None or index >= len(self._result.peaks):
            return
        peak = self._result.peaks[index]
        self._pointing = None
        self.plot.point(peak.bin)
        self.readout.setText(f"peak {index + 1} · {units.hertz(peak.frequency, 5)} · {level_text(peak.power, self._scale)}")

    def texts(self):
        """What the page says, for tests: note, thd, sinad, enob, why, readout."""
        return {"note": self.note.text(), "thd": self.figures["thd"].text(), "sinad": self.figures["sinad"].text(),
                "enob": self.figures["enob"].text(), "why": self.why.text() if not self.why.isHidden() else "",
                "readout": self.readout.text()}
