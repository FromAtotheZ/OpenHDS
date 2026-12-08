"""The Bode page: gain and phase of a circuit against frequency, measured with the scope's generator
on its input (Gen Out and CH1) and CH2 on its output.

Gain (dB) over phase (degrees) on one log frequency axis, the figures in a line above them (the
-3 dB corners f1 and f2, a notch or a centre f0, the margins of a loop), the points in a table
under them; at the right the sweep's settings, the generator as the scope reports it, and what the
sweep holds changed while it runs. Points where CH2 was too weak for a phase are drawn hollow on the
gain plot and have no phase. The view shows what it is told (scopeapp.bodesweep.BodeSweep, the
Generator controller, the mode watch) and reports what is typed and clicked.
"""
import math

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from .. import bode, genparams as gp, instmode, theme, units
from ..widgets.basic import button, frame, hbox, heading, label, set_button_icon, spin_box, vbox
from ..widgets.section import Section
from ..widgets.table import Cell, Column, FlatTable
from .chrome import StatusLine
from .modebar import ModeBar

pg.setConfigOptions(antialias=False, useOpenGL=False)

COLUMNS = [Column("Frequency", 108, True), Column("Gain", 92, True), Column("Phase", 84, True), Column("CH1 Vpp", 92, True),
           Column("CH2 Vpp", 92, True), Column("n", 36, True), Column("Note")]
GAIN_COLOUR, PHASE_COLOUR, MARK_COLOUR = theme.CH2, theme.CH1, theme.TRIGGER
X_PAD = 0.03                                            # room either side of the sweep's span, of its width in decades
Y_PAD = 0.08                                            # room above and below the values
COMPACT_PARTS = (("gain", "Gain"), ("phase", "Phase"))             # what compact mode can keep
GAIN_MIN_SPAN, PHASE_MIN_SPAN = 6.0, 30.0               # dB, degrees: the least height of the value axes
FIELDS = (("start", "Start", "freq", "e.g. 10, 1k, 2.5 MHz"), ("stop", "Stop", "freq", "e.g. 100k"),
          ("amplitude", "Amplitude", "volt", "Vpp, e.g. 1, 500 mV"))


def _plot(unit):
    plot = pg.PlotWidget(background=theme.PLOT)
    plot.setFrameShape(QtWidgets.QFrame.NoFrame)
    plot.setMinimumHeight(110)
    item = plot.getPlotItem()
    item.setMenuEnabled(False)
    item.hideButtons()
    item.showGrid(x=True, y=True, alpha=0.18)
    for name in ("left", "bottom"):
        axis = item.getAxis(name)
        axis.setPen(pg.mkPen(theme.TICK))
        axis.setTextPen(pg.mkPen(theme.MUTED))
        axis.setStyle(tickFont=theme.mono_font(11), tickLength=-5)
    item.getAxis("left").setWidth(58)
    item.getAxis("bottom").enableAutoSIPrefix(False)        # (log ticks: 100, 1000, 10⁴ ... Hz)
    item.setLabel("left", unit, color=theme.MUTED)
    item.setLogMode(x=True, y=False)
    item.getViewBox().setMouseEnabled(x=True, y=False)
    return plot


class BodePlot(QtWidgets.QWidget):
    """Gain over phase, the frequency axes linked; a dashed line at each figure's frequency."""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = vbox(self, 2)
        self.gain = _plot("dB")
        self.phase = _plot("°")
        self.phase.setXLink(self.gain)
        self.gain.getPlotItem().getAxis("bottom").setStyle(showValues=False)
        self.phase.getPlotItem().setLabel("bottom", "Hz", color=theme.MUTED)
        layout.addWidget(self.gain, 3)
        layout.addWidget(self.phase, 2)
        symbol = dict(symbol="o", symbolSize=6)
        self.gain_curve = self.gain.plot([], [], pen=pg.mkPen(GAIN_COLOUR, width=1.6), symbolBrush=GAIN_COLOUR,
                                         symbolPen=None, **symbol)
        self.weak_marks = self.gain.plot([], [], pen=None, symbolBrush=None, symbolPen=pg.mkPen(theme.MUTED, width=1.2),
                                         **symbol)
        self.phase_curve = self.phase.plot([], [], pen=pg.mkPen(PHASE_COLOUR, width=1.6), symbolBrush=PHASE_COLOUR,
                                           symbolPen=None, connect="finite", **symbol)
        pen = QtGui.QPen(QtGui.QColor(MARK_COLOUR), 1, QtCore.Qt.DashLine)
        pen.setCosmetic(True)
        self.marks = {}
        for name in ("f1", "f2", "f0"):
            for plot in (self.gain, self.phase):
                line = pg.InfiniteLine(angle=90, movable=False, pen=pen)
                line.hide()
                plot.addItem(line, ignoreBounds=True)
                self.marks.setdefault(name, []).append(line)
        self._span, self._shown, self._y = None, 0, {}          # what the ranges were set for (set_points)
        self.labels = {}
        for name in ("f1", "f2", "f0"):
            text = pg.TextItem(name, color=MARK_COLOUR, anchor=(0.5, 0.0))
            text.setFont(theme.mono_font(10))
            text.hide()
            self.gain.addItem(text, ignoreBounds=True)
            self.labels[name] = text

    def set_points(self, points, analysis, span=None):
        """Draw a sweep's points (bode.Point) and mark its figures (bode.Analysis). `span` = (first, last) frequency
        the sweep plans: the frequency axis shows all of it from the first point on, so the points fill it in from the
        left instead of the axis widening with every point (2026-12-07). The gain and phase axes only grow while
        points come in, and get a least height (a flat curve is not blown up). A refresh with nothing new changes no
        range, so a zoom stays; a new sweep (a span or fewer points than before) starts the ranges anew."""
        drawn = [p for p in points if p.gain is not None]
        f = np.array([p.freq for p in drawn], dtype=float)
        g = np.array([p.gain for p in drawn], dtype=float)
        ph = np.array([np.nan if p.phase is None else p.phase for p in drawn], dtype=float)
        self.gain_curve.setData(f, g)
        weak = [p for p in drawn if p.weak]
        self.weak_marks.setData([p.freq for p in weak], [p.gain for p in weak])
        self.phase_curve.setData(f, ph)
        top = float(np.nanmax(g)) if len(g) else 0.0
        for name, value in (("f1", analysis.f1), ("f2", analysis.f2), ("f0", analysis.notch or analysis.centre)):
            for line in self.marks[name]:
                line.setVisible(value is not None)
                if value is not None:
                    line.setValue(math.log10(value))
            self.labels[name].setVisible(value is not None)
            if value is not None:
                self.labels[name].setPos(math.log10(value), top)
        if not len(f):
            return
        lo, hi = span if span else (float(f.min()), float(f.max()))
        if (lo, hi) != self._span or len(points) < self._shown:      # a new sweep: its whole span, the value ranges anew
            self._span, self._y = (lo, hi), {}
            a, b = math.log10(lo), math.log10(hi)
            pad = max(b - a, 0.2) * X_PAD
            self.gain.setXRange(a - pad, b + pad, padding=0)          # (the phase plot's axis is linked to it)
        self._shown = len(points)
        self._grow(self.gain, "gain", g, GAIN_MIN_SPAN)
        self._grow(self.phase, "phase", ph[np.isfinite(ph)], PHASE_MIN_SPAN)

    def _grow(self, plot, name, values, least):
        """The value axis: as it was, widened to what came in (never narrower), at least `least` tall."""
        if not len(values):
            return
        lo, hi = float(np.min(values)), float(np.max(values))
        before = self._y.get(name)
        if before:
            lo, hi = min(lo, before[0]), max(hi, before[1])
        if hi - lo < least:
            mid = (hi + lo) / 2
            lo, hi = mid - least / 2, mid + least / 2
        if (lo, hi) != before:
            self._y[name] = (lo, hi)
            plot.setYRange(lo, hi, padding=Y_PAD)


class BodePage(QtWidgets.QWidget):
    settingEntered = QtCore.Signal(str, str)        # start / stop / amplitude / points / repeats, what was typed
    runAsked = QtCore.Signal()                      # Start, or Stop while it runs
    exportAsked = QtCore.Signal()
    sineAsked = QtCore.Signal()                     # the Generator controller's own way to Sine (it asks)
    switchAsked = QtCore.Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        outer = vbox(self, 0)
        self.mode = ModeBar()
        self.mode.switchAsked.connect(self.switchAsked)
        outer.addWidget(self.mode)
        middle = hbox(None, 0)
        main = QtWidgets.QWidget()
        column = vbox(main, 8, (12, 10, 12, 10))
        card = frame("panel")
        inner = vbox(card, 4, (12, 8, 12, 8))
        head = hbox(None, 10)
        head.addWidget(heading("Bode plot"))
        self.progress = label("", 12, theme.MUTED, mono=True)
        head.addWidget(self.progress, 1)
        inner.addLayout(head)
        self.figures = label("", 13, theme.TEXT, mono=True)
        self.figures.setWordWrap(True)
        inner.addWidget(self.figures)
        self.plot = BodePlot()
        inner.addWidget(self.plot, 1)
        column.addWidget(card, 1)
        self.table_card = frame("panel")
        table_layout = vbox(self.table_card, 4, (12, 8, 12, 8))
        table_layout.addWidget(heading("Points"))
        self.table = FlatTable(COLUMNS, row_height=22)
        table_layout.addWidget(self.table, 1)
        self.table_card.setFixedHeight(200)
        column.addWidget(self.table_card)
        middle.addWidget(main, 1)
        self.aside = self._aside()
        middle.addWidget(self.aside)
        outer.addLayout(middle, 1)
        self.status = StatusLine()
        outer.addWidget(self.status)

    def _aside(self):
        aside = frame("aside")
        aside.setFixedWidth(304)
        layout = vbox(aside, 6, (12, 10, 12, 10))
        section = Section("Sweep", first=True)
        self.fields = {}
        for key, name, kind, hint in FIELDS:
            edit = QtWidgets.QLineEdit()
            edit.setProperty("kind", "command")
            edit.setPlaceholderText(hint)
            edit.setToolTip(hint)
            edit.editingFinished.connect(lambda key=key, edit=edit: self.settingEntered.emit(key, edit.text()))
            self.fields[key] = edit
            section.add_row(name, edit)
        for key, name, top, tip in (("points", "Points", bode.POINTS_MAX, "Frequencies of the sweep, log spaced"),
                                    ("repeats", "Repeats", bode.REPEATS_MAX,
                                     "Captures per frequency, averaged as complex numbers")):
            spin = spin_box(2 if key == "points" else 1, top, 31 if key == "points" else 1, tip=tip)
            spin.valueChanged.connect(lambda v, key=key: self.settingEntered.emit(key, str(v)))
            self.fields[key] = spin
            section.add_row(name, spin)
        self.settings_note = label("", 11.5, theme.RED)
        self.settings_note.setWordWrap(True)
        section.add(self.settings_note)
        self.run = button("Start the sweep", "primary", "run", tip="Asks first: the sweep switches the generator output on")
        self.run.clicked.connect(self.runAsked)
        section.add(self.run)
        self.export = button("Export CSV …", tip="The points and the figures as a CSV file")
        self.export.clicked.connect(self.exportAsked)
        section.add(self.export)
        layout.addWidget(section)

        section = Section("Generator")
        self.generator_text = label("", 12, theme.TEXT, mono=True)
        self.generator_text.setWordWrap(True)
        section.add(self.generator_text)
        self.sine = button("Choose Sine …", tip="Through the Generator page's own way: it asks first, and switches the "
                                                "output off again when it was off")
        self.sine.clicked.connect(self.sineAsked)
        section.add(self.sine)
        layout.addWidget(section)

        section = Section("On the scope")
        self.changes = label("", 11.5, theme.MUTED)
        self.changes.setWordWrap(True)
        section.add(self.changes)
        self.wiring = label("Gen Out to the circuit's input and to CH1, the circuit's output to CH2. Probes x1 give "
                            "the finest V/div.", 11.5, theme.MUTED)
        self.wiring.setWordWrap(True)
        section.add(self.wiring)
        layout.addWidget(section)
        layout.addStretch(1)
        return aside

    def set_compact(self, on, parts=None):
        """Compact mode of the window: the plot only (no settings, table or mode strip); of its gain and phase
        (COMPACT_PARTS) those in `parts` (both when None)."""
        for part in (self.aside, self.table_card, self.mode):
            part.setVisible(not on)
        keep = set(parts) if on and parts else {key for key, _ in COMPACT_PARTS}
        self.plot.gain.setVisible("gain" in keep)
        self.plot.phase.setVisible("phase" in keep)

    # ---- showing ----

    def show_state(self, sweep, generator, mode, link_text="", note=""):
        client = sweep.client
        connected = client.connected
        if not connected:
            fits, text = None, "No scope connected. What is on show is the last sweep."
        elif mode.mode is None:
            fits, text = None, "Asking the scope which mode it is in."
        elif mode.mode == instmode.OSC:
            fits, text = True, "The scope is in oscilloscope mode: the sweep can capture both channels."
        else:
            fits, text = False, (f"The scope is in {instmode.name(mode.mode)} mode. The sweep needs oscilloscope mode, "
                                 f"to capture CH1 and CH2.")
        self.mode.set_state(mode.mode if connected else None, fits, text, None, pending=mode.pending,
                            note=mode.shown_note(), note_ok=mode.note_ok, can_switch=not sweep.running)
        s = sweep.settings
        for key, text_ in (("start", units.hertz(s.start, 4)), ("stop", units.hertz(s.stop, 4)),
                           ("amplitude", gp.show("amp", s.amplitude))):
            field = self.fields[key]
            if not field.hasFocus() and field.text() != text_:
                field.setText(text_)
        for key in ("points", "repeats"):
            spin = self.fields[key]
            if spin.value() != getattr(s, key):
                spin.blockSignals(True)
                spin.setValue(getattr(s, key))
                spin.blockSignals(False)
        for field in self.fields.values():
            field.setEnabled(not sweep.running)
        self.settings_note.setText(s.problem())
        self.settings_note.setVisible(bool(s.problem()))
        self.run.setText("Stop the sweep" if sweep.running else "Start the sweep")
        set_button_icon(self.run, "stop" if sweep.running else "run")
        why = sweep.why_not() if not sweep.running else ""
        self.run.setEnabled(sweep.running or not why)
        self.run.setToolTip(why or ("Stop after the point in flight; the scope is put back" if sweep.running else
                                    "Asks first: the sweep switches the generator output on"))
        self.export.setEnabled(bool(sweep.points) and not sweep.running)
        # the generator, as the Generator controller last read it
        wave, out = generator.value("wave"), generator.value("out")
        if generator.absent():
            self.generator_text.setText(generator.absent())
        elif sweep.running and sweep.held:
            at = units.hertz(sweep.frequencies[min(len(sweep.points), len(sweep.frequencies) - 1)])
            self.generator_text.setText(f"in use by the sweep: Sine · {gp.show('amp', s.amplitude)} · now {at} · "
                                        f"output {'ON' if sweep.output_on else 'OFF'}")
        elif wave is None:
            self.generator_text.setText("not read yet")
        else:
            self.generator_text.setText(f"{wave.name} · {generator.text('amp')} around {generator.text('offset')} · "
                                        f"{generator.text('load')} · output {generator.text('out')}")
        self.sine.setVisible(wave is not None and wave.kind != "sine")
        self.sine.setEnabled(not sweep.running and not generator.why_not())
        # what the sweep holds changed
        changes = sweep.changes
        if changes:
            self.changes.setText("Changed until the sweep ends: " + "; ".join(changes) + ".")
        elif sweep.left_changed:
            self.changes.setText("Left changed when the link was lost: " + "; ".join(sweep.left_changed) + ".")
        else:
            self.changes.setText("Nothing is changed now. A sweep sets the generator (frequency, amplitude, output on), "
                                 "the timebase, V/div, the trigger and the memory read-out, and puts them back after.")
        # progress, figures, plot, table
        n = len(sweep.frequencies)
        if sweep.running:
            k = min(len(sweep.points) + 1, n)
            at = units.hertz(sweep.frequencies[k - 1]) if n else ""
            self.progress.setText(f"{sweep.phase} · point {k} of {n} · {at}" if sweep.phase == "sweeping" else sweep.phase)
        elif sweep.points:
            self.progress.setText(f"{len(sweep.points)} points · {units.hertz(sweep.points[0].freq)} to "
                                  f"{units.hertz(sweep.points[-1].freq)}" + (f" · {sweep.why}" if sweep.why else ""))
        else:
            self.progress.setText(sweep.why or "no sweep yet")
        words = sweep.analysis.words()
        weak = sum(1 for p in sweep.points if p.weak)
        if weak:
            words.append(f"{weak} point{'s' if weak > 1 else ''} with CH2 too weak for a phase (hollow)")
        self.figures.setText(" · ".join(words) if words else "" if sweep.running or not sweep.points else
                             "no −3 dB corner, notch or margin in this sweep")
        self.plot.set_points(sweep.points, sweep.analysis,
                             span=(sweep.frequencies[0], sweep.frequencies[-1]) if sweep.frequencies else None)
        rows = []
        for p in sweep.points:
            gain = f"{p.gain:+.2f} dB".replace("-", units.MINUS) if p.gain is not None else "–"
            phase = f"{p.phase:+.1f}°".replace("-", units.MINUS) if p.phase is not None else "–"
            note_ = "CH2 too weak for a phase" if p.weak else p.note
            rows.append([Cell(units.hertz(p.freq, 4), right=True), Cell(gain, right=True), Cell(phase, right=True),
                         Cell(units.volts(p.v1) if p.v1 is not None else "–", theme.MUTED, right=True),
                         Cell(units.volts(p.v2) if p.v2 is not None else "–", theme.MUTED, right=True),
                         Cell(str(p.repeats), theme.MUTED, right=True),
                         Cell(note_, theme.RED if p.note and not p.weak else theme.MUTED)])
        self.table.set_rows(rows)
        problems = "; ".join(sweep.problems)
        self.status.set_texts(link_text, problems, note)
