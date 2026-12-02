"""The Recorder page of the results panel: the long-run recorder's switch, its three settings, what
it keeps, and how the run is going - counters, captures per minute as a chart and as a table, the
memory held against its bound, and when the session file was last written.

It shows a scopeapp.recorder.Recorder as it is told (`set_recorder`) and reports clicks and edits
(`startAsked`, `stopAsked`, `settingEdited`). Start and Stop are the user's; nothing here acts.
"""
from PySide6 import QtCore, QtGui, QtWidgets

from .. import theme, units
from ..widgets.basic import CounterBox, Dot, button, frame, hbox, heading, label, set_button_icon, vbox
from ..widgets.table import Cell, Column, FlatTable

SETTINGS = (("every", "Ordinary capture every", "Interval between ordinary captures that are kept: 60 s, 5 min, 1 h"),
            ("memory", "Memory for captures", "Bound for the samples of kept captures: 100 MB, 1 GB"),
            ("autosave", "Save the session every", "Interval between writes of the session file: 5 min"))
CHART_MINUTES = 60


class MinuteChart(QtWidgets.QWidget):
    """Captures per minute, the newest minute at the right: a bar as high as the captures seen, its
    lower part the ones kept, and a red foot where a capture had an error."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(54)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
        self._minutes = []
        self._font = theme.mono_font(10)

    def set_minutes(self, minutes):
        self._minutes = list(minutes)[-CHART_MINUTES:]
        self.update()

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
        p.setFont(self._font)
        p.setPen(QtGui.QColor(theme.MUTED))
        if not self._minutes:
            p.drawText(self.rect(), QtCore.Qt.AlignCenter, "captures per minute appear here while a recording runs")
            return
        top = max(m.seen for m in self._minutes) or 1
        p.drawText(QtCore.QRectF(6, 2, w - 12, 12), QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                   f"captures per minute · most {units.thousands(top)} · light: kept · red: with an error")
        base, room = h - 4, h - 22
        step = (w - 12) / CHART_MINUTES
        bar = max(2, int(step) - 2)
        first = CHART_MINUTES - len(self._minutes)
        for k, minute in enumerate(self._minutes):
            x = int(6 + (first + k) * step)
            seen = max(1, round(room * minute.seen / top)) if minute.seen else 0
            kept = min(seen, max(2, round(room * minute.kept / top))) if minute.kept else 0
            p.fillRect(x, base - seen, bar, seen, QtGui.QColor(theme.TICK))
            p.fillRect(x, base - kept, bar, kept, QtGui.QColor(theme.SELECT))
            if minute.errors:
                p.fillRect(x, base - 3, bar, 3, QtGui.QColor(theme.RED))


class RecorderPage(QtWidgets.QWidget):
    startAsked = QtCore.Signal()
    stopAsked = QtCore.Signal()
    settingEdited = QtCore.Signal(str, str)         # every / memory / autosave, the text as typed

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = hbox(self, 14, (10, 8, 10, 8))
        side = QtWidgets.QWidget()
        side.setFixedWidth(296)
        left = vbox(side, 6)
        left.addWidget(heading("Long-run recorder"))
        head = hbox(None, 8)
        self.dot = Dot(8)
        self.status = label("off", 12.5, theme.MUTED, mono=True)
        head.addWidget(self.dot)
        head.addWidget(self.status, 1)
        left.addLayout(head)
        self.switch = button("Start recording", "primary", "run", tip="Start a recording: the capture loop runs and keeps only what matters")
        left.addWidget(self.switch)
        self.fields = {}
        for key, text, tip in SETTINGS:
            row = hbox(None, 8)
            row.addWidget(label(text, 13, theme.MUTED), 1)
            edit = QtWidgets.QLineEdit()
            edit.setFixedWidth(84)
            edit.setAccessibleName(tip)
            edit.setToolTip(tip)
            edit.textEdited.connect(lambda value, k=key: self.settingEdited.emit(k, value))
            row.addWidget(edit)
            left.addLayout(row)
            self.fields[key] = edit
        self.problems = label("", 11.5, theme.RED)
        self.problems.setWordWrap(True)
        left.addWidget(self.problems)
        self.rule = label("", 11.5, theme.MUTED)
        self.rule.setWordWrap(True)
        left.addWidget(self.rule)
        self.saved = label("", 11.5, theme.MUTED, mono=True)
        self.saved.setWordWrap(True)
        left.addWidget(self.saved)
        left.addStretch(1)
        layout.addWidget(side)
        line = frame("divider")
        line.setFixedWidth(1)
        layout.addWidget(line)
        right = vbox(None, 6)
        self.counters = {}
        for names in ((("elapsed", "Elapsed"), ("seen", "Captures seen"), ("kept", "Kept")),
                      (("errors", "With an error"), ("coverage", "Bus time seen"), ("memory", "Memory held"))):
            counters = hbox(None, 8)
            for key, name in names:
                box = CounterBox(name)
                counters.addWidget(box, 1)
                self.counters[key] = box
            right.addLayout(counters)
        self.chart = MinuteChart()
        right.addWidget(self.chart, 1)
        self.table = FlatTable([Column("Minute", 86), Column("Seen", 70, True), Column("Kept", 70, True),
                                Column("Errors", 70, True), Column("Hits", 70, True), Column("Bus time seen", 120, True),
                                Column("")], row_height=22)
        self.table.setFixedHeight(22 * 4 + 2)
        right.addWidget(self.table)
        layout.addLayout(right, 1)
        self._running = False
        self.switch.clicked.connect(lambda: (self.stopAsked if self._running else self.startAsked).emit())

    def set_recorder(self, recorder, now, held_bytes=0, held=0, rule="", can_start=True, saved=""):
        """recorder: a recorder.Recorder; now: the time; held_bytes / held: the samples and the number
        of captures the history holds; rule: what is kept, in words; saved: the line about the file."""
        self._running = recorder.running
        text, lit = recorder.status(now)
        self.status.setText(text)
        self.status.setStyleSheet(f"color: {theme.TEXT if lit else theme.MUTED};")
        self.dot.set(theme.GREEN if lit else None, theme.GREEN if lit else theme.BORDER)
        self.switch.setText("Stop recording" if recorder.running else "Start recording")
        set_button_icon(self.switch, "stop" if recorder.running else "run")
        self.switch.setEnabled(recorder.running or can_start)
        for key, edit in self.fields.items():
            if not edit.hasFocus() and edit.text() != getattr(recorder.settings, key):
                edit.setText(getattr(recorder.settings, key))
        problems = recorder.settings.problems()
        self.problems.setText(". ".join(problems))
        self.problems.setVisible(bool(problems))
        self.rule.setText(rule)
        self.saved.setText(saved)
        self.saved.setStyleSheet(f"color: {theme.RED if recorder.autosave_error else theme.MUTED};")
        on = recorder.started is not None
        coverage = recorder.coverage(now)
        bound = recorder.settings.memory_bytes
        self.counters["elapsed"].set(units.elapsed(recorder.elapsed(now)) if on else "–")
        self.counters["seen"].set(units.thousands(recorder.seen) if on else "–")
        self.counters["kept"].set(units.thousands(recorder.kept) if on else "–",
                                  extra=f"{recorder.hits} hits · {recorder.samples} samples" if on else "")
        self.counters["errors"].set(units.thousands(recorder.errors) if on else "–",
                                    theme.RED if recorder.errors else theme.TEXT)
        self.counters["coverage"].set(f"{coverage * 100:.1f} %" if coverage is not None else "–")
        self.counters["memory"].set(units.megabytes(held_bytes), theme.RED if recorder.full else theme.TEXT,
                                    extra=f"of {units.megabytes(bound)} · {units.thousands(held)} held")
        self.chart.set_minutes(recorder.minutes)
        cells = [[Cell(units.clock(m.start)[:5]), Cell(units.thousands(m.seen), right=True),
                  Cell(units.thousands(m.kept), right=True),
                  Cell(units.thousands(m.errors), theme.RED if m.errors else theme.MUTED, right=True),
                  Cell(units.thousands(m.hits), theme.TEXT if m.hits else theme.MUTED, right=True),
                  Cell(f"{m.coverage * 100:.1f} %", theme.MUTED, right=True), Cell("")]
                 for m in reversed(recorder.minutes)]
        self.table.set_rows(cells[:240])

    def texts(self):
        """(status, counters by name) for tests."""
        return self.status.text(), {key: box.value.text() for key, box in self.counters.items()}
