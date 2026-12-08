"""The Multimeter panel: the reading large, the numbers kept over it, the trend, the log, and at the
right the controls - function, input and range, HOLD, REL, the log.

The view shows what the controller (scopeapp.meter.Meter) holds and reports clicks. `show_state`
lays everything out; `show_reading` only renews the reading, which changes ten times a second. No
control keeps a value of its own: each shows what the scope reported, or - in grey italics, inside
a dashed frame - what was asked for and has not been read back yet.

With the combined reply of a newer firmware (`meter.combined`) the page has less to hedge: the
reading is the scope's own text, `OL` is an overload and 0 a zero, so the "Numbers" section with its
tick box is not there; the AUTO / MANUAL chip is what the scope reports; and under the tiles stands
what the scope's own meter screen has counted ("on the scope: ...").

The app's own hold (meter.app_hold: Delayed, Stable, Auto; section "Hold in the app") has a chip of
its own beside the scope's HOLD: "APP HOLD: STABLE" (or the seconds left of Delayed) while it looks,
lit "HELD · STABLE" while it holds; the held reading is drawn in another colour, and the line under
it says when it was taken and that the numbers go on.
"""
import datetime
import math
import os
import time

from PySide6 import QtCore, QtGui, QtWidgets

from .. import instmode, meterhold as mh, meterlog, meterread as mr, meterstats, theme, units
from ..widgets.basic import Check, Dot, Toggle, button, frame, hbox, heading, label, set_button_icon, spin_box, vbox
from ..widgets.controls import Dropdown, Segmented
from ..widgets.section import Note, Section
from ..widgets.table import Cell, Column, FlatTable
from .chrome import StatusLine
from .modebar import ModeBar
from .sensorsview import SensorBox
from .trendplot import TrendPlot

WAITING = "sent, waiting for the read-back"
NOTE_SECONDS = 8.0
ZERO_OR_OL = ("The scope sends 0 for an overload as well as for a reading of zero: only its own screen tells them "
              "apart. Such readings stay out of the numbers.")
ZERO_COUNTED = "The scope sends 0 for an overload as well; you have said that here a 0 is a reading of zero."
OVERLOAD = "OL on the scope's screen: over the range, or open leads. It is no number and stays out of the numbers."
NO_NUMBER = "What the scope shows is no number. It stays out of the numbers."
COMPACT_PARTS = (("reading", "Reading"), ("stats", "Min / Max / Avg"), ("trend", "Trend"))   # what compact mode can keep
CARD_HEIGHT, CARD_HEIGHT_SCOPE = 214, 252       # the reading card, without and with the line of the scope's own numbers
HELD_COLOUR = theme.CH2                         # a reading the app holds
FUNCTION_ROWS = ((("dcv", "DC V"), ("acv", "AC V"), ("dca", "DC A"), ("aca", "AC A")),
                 (("res", "Ω"), ("cont", "Cont"), ("diode", "Diode"), ("cap", "Cap")))
LOG_COLUMNS = [Column("Time", 80), Column("t", 66, True), Column("Function", 74), Column("Range", 60), Column("n", 44, True),
               Column("Min", 92, True), Column("Max", 92, True), Column("Avg", 100, True), Column("Charge", 92, True),
               Column("Flags", 90), Column("Status")]
INTERVAL_NAMES = {"every reading": "Every", "on change": "Change"}     # the log's choices, short for the buttons


def reading_texts(reading, function, label, zero_counts=False):
    """(number, unit, kind) as the big reading shows a meterread.Reading. An overload is never a number."""
    unit = function.unit if function is not None else ""
    if reading is None:
        return "–", unit, "none"
    if reading.kind == mr.OVERLOAD:
        return "OL", "", "overload"
    if reading.kind == mr.NO_NUMBER:                        # (the combined reply: nothing, or a text that is none)
        return (reading.text, reading.unit, "text") if reading.text else ("–", unit, "none")
    if reading.text:                                        # the combined reply: the scope's own digits and unit
        return reading.text, reading.unit, "value"
    if reading.kind == mr.ZERO_OR_OL:
        if zero_counts:
            number, unit = mr.show(0.0, function, label)
            return number, unit, "zero"
        open_first = function is not None and function.open_is_ol
        return ("OL or 0" if open_first else "0 or OL"), "", "doubt"
    number, unit = mr.show(reading.value, function, label)
    return number, unit, "value"


def scope_text(numbers, function, label):
    """`on the scope: n 32 · min ... · avg ... · max ...`: what the scope's own meter screen has
    counted, from the combined reply (meterread.ScopeNumbers); "" when there is nothing to say."""
    if numbers is None:
        return ""
    parts = []
    if numbers.count is not None:
        parts.append(f"n {units.thousands(numbers.count)}")
    if numbers.count and None not in (numbers.minimum, numbers.average, numbers.maximum):
        parts += [f"min {mr.text(numbers.minimum, function, label)}", f"avg {mr.text(numbers.average, function, label, extra=1)}",
                  f"max {mr.text(numbers.maximum, function, label)}"]
    elif numbers.screen == "stock":
        parts = ["its stock meter screen keeps no numbers"]
    if numbers.charge:
        parts.append(f"charge {numbers.charge}")
    if numbers.log == "on":
        parts.append("its log on" + (f", {units.thousands(numbers.rows)} rows" if numbers.rows is not None else ""))
    elif numbers.log == "err":
        parts.append("its log: file error")
    return "on the scope: " + " · ".join(parts) if parts else ""


class BigReading(QtWidgets.QWidget):
    """The reading: digits as large as the card allows, the unit beside them."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(96)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
        self._state = ("–", "", "none", False, False)

    def set(self, number, unit, kind, dim=False, held=False):
        """held: the app holds this reading (drawn in the colour of a held reading)."""
        state = (number, unit, kind, dim, held)
        if state != self._state:
            self._state = state
            self.update()

    def texts(self):
        return self._state[0], self._state[1], self._state[2]

    @property
    def held(self):
        return self._state[4]

    def paintEvent(self, event):
        number, unit, kind, dim, held = self._state
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.TextAntialiasing)
        if kind == "none":
            p.setFont(theme.ui_font(22))
            p.setPen(QtGui.QColor(theme.DISABLED))
            p.drawText(self.rect().adjusted(4, 0, -4, 0), QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft, "no reading")
            return
        colour = (theme.MUTED if dim or kind == "none" else theme.RED if kind == "overload" else HELD_COLOUR if held
                  else theme.TEXT)
        size = min(self.height() * 0.86, 104.0)
        unit_font = theme.ui_font(max(18, size * 0.36), 500)
        unit_width = QtGui.QFontMetrics(unit_font).horizontalAdvance(unit) + 14 if unit else 0
        while size > 24:
            font = theme.mono_font(size, 500, -0.02)
            if QtGui.QFontMetrics(font).horizontalAdvance(number) + unit_width <= self.width() - 8:
                break
            size -= 4
        metrics = QtGui.QFontMetrics(font)
        width = metrics.horizontalAdvance(number)
        left = max(4, self.width() - 4 - unit_width - width) if kind in ("value", "zero") else 4
        base = (self.height() + metrics.ascent() - metrics.descent()) // 2
        p.setFont(font)
        p.setPen(QtGui.QColor(colour))
        p.drawText(left, base, number)
        if unit:
            p.setFont(unit_font)
            p.setPen(QtGui.QColor(theme.MUTED))
            p.drawText(left + width + 14, base, unit)


class Chip(QtWidgets.QLabel):
    """A small state word: lit, dim, or waiting (asked for and not yet read back)."""

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.setFont(theme.mono_font(12, 600, 0.04))
        self.setAlignment(QtCore.Qt.AlignCenter)
        self.setFixedHeight(22)
        self._state = None
        self.set(text, False)

    def set(self, text, lit, waiting=False, tip=""):
        state = (text, lit, waiting)
        self.setToolTip(tip)
        if state == self._state:
            return
        self._state = state
        self.setText(text)
        if lit:
            style = f"background: {theme.SELECT}; color: {theme.BG}; border: 1px solid {theme.SELECT};"
        else:
            style = (f"background: transparent; color: {theme.MUTED}; "
                     f"border: 1px {'dashed' if waiting else 'solid'} {theme.BORDER if waiting else theme.BORDER_SOFT};")
        self.setStyleSheet(f"border-radius: 4px; padding: 0 8px; {style}")

    @property
    def lit(self):
        return bool(self._state and self._state[1])


class StatTile(QtWidgets.QFrame):
    def __init__(self, name, parent=None):
        super().__init__(parent)
        self.setObjectName("box")
        layout = vbox(self, 1, (10, 6, 10, 6))
        self.name = label(name, 11.5, theme.MUTED, 600)
        self.value = label("–", 19, theme.TEXT, mono=True)
        self.extra = label("", 11.5, theme.MUTED, mono=True)
        self.extra.setMinimumWidth(0)
        for w in (self.name, self.value, self.extra):
            layout.addWidget(w)

    def set(self, value, extra="", colour=theme.TEXT):
        self.value.setText(value)
        self.value.setStyleSheet(f"color: {colour};")
        self.extra.setText(extra)


class MeterView(QtWidgets.QWidget):
    functionAsked = QtCore.Signal(str)
    inputAsked = QtCore.Signal(str)
    rangeStepAsked = QtCore.Signal()
    autoAsked = QtCore.Signal()
    holdAsked = QtCore.Signal(bool)
    relAsked = QtCore.Signal(bool)
    zeroCountsAsked = QtCore.Signal(bool)
    resetAsked = QtCore.Signal()
    intervalChosen = QtCore.Signal(str)
    bandChosen = QtCore.Signal(float)               # percent, for a log on change
    durationChosen = QtCore.Signal(str)             # a key of meterlog.DURATIONS
    appHoldAsked = QtCore.Signal(str)               # meterhold.OFF / DELAYED / STABLE / AUTO
    appDelayChosen = QtCore.Signal(int)
    holdBeepAsked = QtCore.Signal(bool)
    appReleaseAsked = QtCore.Signal()
    logStartAsked = QtCore.Signal()
    logStopAsked = QtCore.Signal()
    openAsked = QtCore.Signal()
    closeLogAsked = QtCore.Signal()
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
        column.addWidget(self._reading_card())
        self.trend_card = self._trend_card()
        column.addWidget(self.trend_card, 1)
        self.log_card = self._log_card()
        column.addWidget(self.log_card)
        middle.addWidget(main, 1)
        self.aside = self._aside()
        middle.addWidget(self.aside)
        outer.addLayout(middle, 1)
        self.status = StatusLine()
        outer.addWidget(self.status)
        self._cursor_time = None
        self._trend_drawn = 0.0
        self._trend_source = None
        self._trend_state = None            # what the chart was last drawn from: it is not drawn again for nothing
        self._table_state = None
        self._meter = None

    # ---- building ----

    def set_compact(self, on, parts=None):
        """Compact mode of the window: the controls, the log table and the mode strip go (2026-12-07: the strip took a
        third of the compact window); of COMPACT_PARTS those in `parts` stay (all when None)."""
        for part in (self.aside, self.log_card, self.mode):
            part.setVisible(not on)
        keep = set(parts) if on and parts else {key for key, _ in COMPACT_PARTS}
        reading, stats = "reading" in keep, "stats" in keep
        self.reading_part.setVisible(reading)
        self.stats_part.setVisible(stats)
        self.reading_divider.setVisible(reading and stats)
        self.reading_card.setVisible(reading or stats)
        self.trend_card.setVisible("trend" in keep)

    def _reading_card(self):
        card = self.reading_card = frame("panel")
        card.setFixedHeight(CARD_HEIGHT)
        row = hbox(card, 14, (14, 10, 12, 10))
        self.reading_part = QtWidgets.QWidget()          # (compact mode can keep the reading alone, or the numbers alone)
        left = vbox(self.reading_part, 4)
        head = hbox(None, 8)
        self.function = label("MULTIMETER", 13, theme.TEXT, 600)
        self.function.setFont(theme.ui_font(13, 600, 0.05))
        head.addWidget(self.function)
        head.addStretch(1)
        self.chips = {name: Chip() for name in ("range", "ranging", "hold", "rel", "app")}
        self.chips["app"].hide()
        for chip in self.chips.values():
            head.addWidget(chip)
        left.addLayout(head)
        self.big = BigReading()
        left.addWidget(self.big, 1)
        self.sub = label("", 12.5, theme.MUTED)
        self.sub.setWordWrap(True)
        self.sub.setMinimumHeight(34)
        self.sub.setAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignTop)
        left.addWidget(self.sub)
        row.addWidget(self.reading_part, 1)
        line = self.reading_divider = frame("divider")
        line.setFixedWidth(1)
        row.addWidget(line)
        right = self.stats_part = QtWidgets.QWidget()
        right.setFixedWidth(356)
        side = vbox(right, 6)
        top = hbox(None, 8)
        self.numbers_title = heading("Since the start")
        self.numbers_title.setStyleSheet(f"color: {theme.MUTED};")
        top.addWidget(self.numbers_title, 1)
        self.reset = button("Reset", "tiny", tip="Start MIN / AVG / MAX, the trend and the charge counter again")
        self.reset.clicked.connect(self.resetAsked)
        top.addWidget(self.reset)
        side.addLayout(top)
        grid = QtWidgets.QGridLayout()
        grid.setSpacing(6)
        grid.setContentsMargins(0, 0, 0, 0)
        self.tiles = {}
        for k, (key, name) in enumerate((("min", "MIN"), ("max", "MAX"), ("avg", "AVG"), ("count", "READINGS"))):
            tile = StatTile(name)
            grid.addWidget(tile, k // 2, k % 2)
            self.tiles[key] = tile
        side.addLayout(grid)
        self.scope_line = label("", 11.5, theme.MUTED, mono=True)      # the scope's own numbers (the combined reply)
        self.scope_line.setWordWrap(True)
        self.scope_line.hide()
        side.addWidget(self.scope_line)
        self.charge = label("", 12.5, theme.TEXT, mono=True)
        self.charge.setWordWrap(True)
        side.addWidget(self.charge)
        side.addStretch(1)
        row.addWidget(right)
        return card

    def _trend_card(self):
        card = frame("panel")
        layout = vbox(card, 4, (12, 8, 12, 8))
        head = hbox(None, 10)
        head.addWidget(heading("Trend"))
        self.trend_span = label("", 12, theme.MUTED, mono=True)
        head.addWidget(self.trend_span)
        self.readout = label("", 12, theme.TEXT, mono=True)
        self.readout.setMinimumWidth(0)
        self.readout.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        self.readout.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        head.addWidget(self.readout, 1)
        self.all = button("Show all", "tiny", tip="Follow the readings again, with all of them in view")
        head.addWidget(self.all)
        layout.addLayout(head)
        self.banner = frame("statusbox")
        banner = hbox(self.banner, 10, (10, 5, 6, 5))
        self.banner_text = label("", 12.5, theme.TEXT)
        self.banner_text.setMinimumWidth(0)
        self.banner_text.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        banner.addWidget(self.banner_text, 1)
        self.close_log = button("Back to the live readings", "tiny")
        self.close_log.clicked.connect(self.closeLogAsked)
        banner.addWidget(self.close_log)
        self.banner.hide()
        layout.addWidget(self.banner)
        self.trend = TrendPlot()
        layout.addWidget(self.trend, 1)
        self.trend.cursorMoved.connect(self.set_cursor)
        self.all.clicked.connect(self.show_all)
        return card

    def _log_card(self):
        card = frame("panel")
        card.setFixedHeight(176)
        layout = vbox(card, 4, (12, 8, 12, 8))
        head = hbox(None, 8)
        head.addWidget(heading("Log"))
        self.log_dot = Dot(8)
        head.addWidget(self.log_dot)
        self.log_status = label("off", 12.5, theme.MUTED, mono=True)
        self.log_status.setMinimumWidth(0)
        self.log_status.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        head.addWidget(self.log_status, 1)
        layout.addLayout(head)
        self.table = FlatTable(LOG_COLUMNS, row_height=22)
        layout.addWidget(self.table, 1)
        self.table_empty = label("", 12.5, theme.MUTED)
        self.table_empty.setWordWrap(True)
        self.table_empty.setAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignTop)
        layout.addWidget(self.table_empty, 1)
        return card

    def _aside(self):
        aside = frame("aside")
        aside.setFixedWidth(304)
        outer = vbox(aside, 0, (1, 0, 0, 0))
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        outer.addWidget(scroll)
        host = QtWidgets.QWidget()
        host.setObjectName("asidehost")
        host.setStyleSheet("#asidehost { background: transparent; }")
        scroll.setWidget(host)
        scroll.viewport().setObjectName("asideview")            # by name: a bare rule would reach every button inside
        scroll.viewport().setStyleSheet("#asideview { background: transparent; }")
        layout = vbox(host, 6, (12, 10, 12, 10))
        self.controls = QtWidgets.QWidget()
        controls = vbox(self.controls, 6)
        self.notes = {}

        section = Section("Function", first=True)
        self.function_rows = []
        for options in FUNCTION_ROWS:
            seg = Segmented(list(options), tip="What the multimeter measures")
            seg.chosen.connect(lambda key: self.functionAsked.emit(str(key)))
            section.add(seg)
            self.function_rows.append(seg)
        self.notes["function"] = section.add(Note(indent=2))
        controls.addWidget(section)

        section = Section("Input and range")
        self.inputs = {"voltage": Segmented([("V", "V"), ("mV", "mV")], tip="The V or the mV input"),
                       "current": Segmented([("A", "10 A"), ("mA", "mA")], tip="The 10 A or the mA input")}
        self.input_rows = {}
        for group, seg in self.inputs.items():
            seg.chosen.connect(lambda name: self.inputAsked.emit(str(name)))
            self.input_rows[group] = section.add_row("Input", seg)
        self.notes["input"] = section.add_note()
        row = hbox(None, 6)
        self.range_text = label("–", 13, theme.TEXT, mono=True)
        row.addWidget(self.range_text, 1)
        self.auto = button("Auto", "small", tip="Automatic ranging (the scope's Auto key)")
        self.next = button("Next", "small", tip="The next manual range (the scope's Measure key)")
        self.auto.clicked.connect(self.autoAsked)
        self.next.clicked.connect(self.rangeStepAsked)
        row.addWidget(self.auto)
        row.addWidget(self.next)
        section.add_row("Range", row)
        self.ranging_note = section.add(Note(indent=84))
        self.notes["range"] = section.add_note()
        controls.addWidget(section)

        section = Section("Hold and relative")
        self.toggles, self.toggle_texts = {}, {}
        for key, name, tip, signal in (("hold", "Hold", "Freeze the reading", self.holdAsked),
                                       ("rel", "Relative", "Readings relative to the one on show now", self.relAsked)):
            row = hbox(None, 8)
            toggle = Toggle(tip)
            toggle.asked.connect(signal)
            text = label("", 12.5, theme.MUTED, mono=True)
            text.setMinimumWidth(0)
            row.addWidget(toggle)
            row.addWidget(text, 1)
            section.add_row(name, row)
            self.notes[key] = section.add_note()
            self.toggles[key], self.toggle_texts[key] = toggle, text
        controls.addWidget(section)

        section = Section("Hold in the app")
        self.app_hold = Segmented(list(mh.MODES), tip="The app holds the reading on show by itself; the scope is not "
                                                      "told and goes on measuring")
        self.app_hold.chosen.connect(lambda mode: self.appHoldAsked.emit(str(mode)))
        section.add(self.app_hold)
        self.delay = spin_box(mh.DELAY_MIN, mh.DELAY_MAX, mh.DELAY_DEFAULT, " s",
                              "Delayed holds the first reading this many seconds after it was chosen or let go")
        self.delay.valueChanged.connect(lambda v: self.appDelayChosen.emit(int(v)))
        self.delay_row = section.add_row("After", self.delay)
        self.beep = Check("Beep when it holds")
        self.beep.toggled.connect(self.holdBeepAsked)
        section.add(self.beep)
        self.app_rule = label("", 11.5, theme.MUTED)
        self.app_rule.setWordWrap(True)
        section.add(self.app_rule)
        self.release = button("Release", "small", tip="Let go of the held reading; the hold looks for the next one")
        self.release.clicked.connect(self.appReleaseAsked)
        section.add(self.release)
        controls.addWidget(section)

        section = self.numbers_section = Section("Numbers")
        self.zero = Check("A reading of exactly 0 is zero")
        self.zero.toggled.connect(self.zeroCountsAsked)
        section.add(self.zero)
        self.zero_note = label(ZERO_OR_OL, 11.5, theme.MUTED)
        self.zero_note.setWordWrap(True)
        section.add(self.zero_note)
        controls.addWidget(section)
        layout.addWidget(self.controls)
        self.sensor_box = SensorBox()               # the scope's sensor and limit alarm (scopeapp.sensors)
        layout.addWidget(self.sensor_box)

        section = Section("Log to a file")
        self.interval = Segmented([(key, INTERVAL_NAMES.get(title, title)) for key, title, _ in meterlog.INTERVALS],
                                  px=12, pad=4, tip="One row per reading, one row per interval with count, min, max and average, or a "
                                      "row when the reading changes by more than the band")
        self.interval.chosen.connect(lambda key: self.intervalChosen.emit(str(key)))
        section.add_row("A row per", self.interval)
        self.band = Segmented([(band, meterlog.band_text(band)) for band in meterlog.BANDS], px=12, pad=4,
                              tip=f"On change: a row when the reading leaves this band around the last one written "
                                  f"(never narrower than {meterlog.EVENT_FLOOR} digits)")
        self.band.chosen.connect(lambda band: self.bandChosen.emit(float(band)))
        self.band_row = section.add_row("Band ±", self.band)
        self.duration = Dropdown([(key, title) for key, title, _ in meterlog.DURATIONS],
                                 tip="The log ends by itself after this long")
        self.duration.chosen.connect(lambda key: self.durationChosen.emit(str(key)))
        section.add_row("Stop after", self.duration)
        self.log_switch = button("Start the log", "primary", "run", tip="Write the readings to a new CSV file")
        self.log_switch.clicked.connect(lambda: (self.logStopAsked if self._logging else self.logStartAsked).emit())
        section.add(self.log_switch)
        self.log_file = label("", 11.5, theme.MUTED, mono=True)
        self.log_file.setMinimumWidth(0)
        self.log_file.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        section.add(self.log_file)
        self.open = button("Open a log …", tip="Look at the trend and the numbers of a log file again")
        self.open.clicked.connect(self.openAsked)
        section.add(self.open)
        layout.addWidget(section)
        layout.addStretch(1)
        self._logging = False
        return aside

    # ---- showing ----

    def mode_texts(self, meter, mode):
        """(fits, text, target) for the mode strip of this panel."""
        client = meter.client
        if not client.connected:
            return None, "No scope connected. The numbers, the trend and the log below are what was taken before.", None
        if mode.mode is None:
            return None, "Asking the scope which mode it is in.", None
        blocked = meter._blocked()
        if mode.mode == instmode.DMM:
            if blocked:
                return True, blocked, None
            pace = f"about {meter.rate:.0f} readings a second" if meter.rate else "starting"
            return True, f"The scope is in multimeter mode: this panel reads it, {pace}.", None
        text = (f"The scope is in {instmode.name(mode.mode)}. Its multimeter answers only in multimeter mode, so nothing "
                f"is read or set from this panel now; the numbers, the trend and the log below are what was taken before.")
        return False, (blocked + " " + text if blocked else text), instmode.DMM

    def show_state(self, meter, mode, link_text="", note=""):
        """Lay out what the controller holds."""
        self._meter = meter
        fits, text, target = self.mode_texts(meter, mode)
        self.mode.set_state(mode.mode if meter.client.connected else None, fits, text, target, pending=mode.pending,
                            note=mode.shown_note(), note_ok=mode.note_ok, can_switch=not meter._blocked())
        now = time.perf_counter()
        usable = not meter.why_not_set()
        f, pending = meter.function, meter.pending
        combined = meter.combined
        source = "as the scope reports it" if combined else "as asked for from here"
        # the reading's head line and chips
        self.function.setText((f.name if f is not None else "Multimeter").upper())
        self.chips["range"].set(mr.range_text(meter.label) if meter.label_known and meter.label else "range –", False)
        if meter.ranging == "auto":
            self.chips["ranging"].set("AUTO", True, tip=f"Automatic ranging, {source}")
        elif meter.ranging == "manual":
            self.chips["ranging"].set("MANUAL", True, tip=f"A manual range, {source}")
        elif combined:
            self.chips["ranging"].set("AUTO?", False, tip="The scope's reply has not said whether its range is automatic "
                                                           "or manual.")
        else:
            self.chips["ranging"].set("AUTO?", False, tip="The scope does not report whether its range is automatic or "
                                                           "manual. Auto or Next at the right says it from here.")
        self.chips["ranging"].setVisible(f is not None and mr.can_step_range(f, meter.label))
        self.chips["hold"].set("HOLD", bool(meter.hold), "hold" in pending)
        self.chips["rel"].set("REL", meter.rel is not None, "rel" in pending)
        self.show_reading(meter)
        # the numbers
        replay = meter.replay
        stats, charge = (replay.stats, None) if replay is not None else (meter.stats, meter.charge)
        sf, sl = (replay.function, replay.label) if replay is not None else (f, meter.label)
        if replay is not None:
            self.numbers_title.setText("OF THE OPENED LOG")
        elif meter.since is not None:
            when = datetime.datetime.fromtimestamp(meter.since)
            self.numbers_title.setText(f"SINCE {units.clock(when)}" + (f" · {meter.since_why}".upper() if meter.since_why else ""))
        else:
            self.numbers_title.setText("NO READING COUNTED YET")
        self.tiles["min"].set(mr.text(stats.minimum, sf, sl) if stats.count else "–")
        self.tiles["max"].set(mr.text(stats.maximum, sf, sl) if stats.count else "–")
        self.tiles["avg"].set(mr.text(stats.mean, sf, sl, extra=1) if stats.count else "–")
        left_out = " · ".join(f"{units.thousands(n)} × {why}" for why, n in stats.left_out.items())
        self.tiles["count"].set(units.thousands(stats.count), f"left out: {left_out}" if left_out else "",
                                theme.TEXT if stats.count else theme.MUTED)
        self.reset.setEnabled(replay is None)
        own = scope_text(meter.scope, f, meter.label) if combined and replay is None else ""
        self.scope_line.setText(own)
        self.scope_line.setToolTip("What the scope's own meter screen has counted: it sees every reading of its meter chip, "
                                   "this page the ones it asked for." if own else "")
        self.scope_line.setVisible(bool(own))
        self.reading_card.setFixedHeight(CARD_HEIGHT_SCOPE if own else CARD_HEIGHT)
        if replay is not None and replay.charge is not None:
            self.charge.setText(f"charge {meterstats.charge_text(replay.charge)} at the end of the log")
        elif replay is None and f is not None and f.key == "dca":
            text = f"charge {meterstats.charge_text(charge.amp_hours)} · counted over {units.elapsed(charge.measured)}"
            if charge.paused:
                text += f" · standing still: {charge.paused}"
            elif charge.pauses:
                text += f" · stood still {charge.pauses} time{'' if charge.pauses == 1 else 's'}"
            self.charge.setText(text)
        else:
            self.charge.setText("")
        self.charge.setVisible(bool(self.charge.text()))
        # the controls
        asked = pending.get("function")
        for seg in self.function_rows:
            keys = [key for key, _ in FUNCTION_ROWS[self.function_rows.index(seg)]]
            seg.set_value(f.key if f is not None and f.key in keys else None,
                          asked.key if asked is not None and asked.key in keys else None)
            seg.setEnabled(usable)
        self._note("function", meter, now)
        group = f.group if f is not None else "other"
        for name, row in self.input_rows.items():
            row.setVisible(name == group)
            if name == group:
                self.inputs[name].set_value(meter.input_name() or None, pending.get("input"))
                self.inputs[name].setEnabled(usable and meter.label_known)
        self._note("input", meter, now, hidden=group == "other")
        self.range_text.setText(mr.range_text(meter.label) if meter.label_known else "–")
        steps = mr.can_step_range(f, meter.label)
        self.auto.setEnabled(usable and steps and "range" not in pending)
        self.next.setEnabled(usable and steps and "range" not in pending)
        if f is not None and meter.label_known and not steps:
            self.ranging_note.set("ranges by itself" if f.key == "cap" else "this input has one range"
                                  if f.group != "other" else "no range to choose")
        elif meter.ranging:
            self.ranging_note.set(f"{meter.ranging}, {source}")
        elif combined:
            self.ranging_note.set("auto or manual: not in the scope's reply" if steps else "")
        else:
            self.ranging_note.set("auto or manual: the scope does not report it" if steps else "")
        self._note("range", meter, now)
        relative = "off" if meter.rel is None else f"to {meter.rel.text}" if meter.rel.text else "on"
        for key, on, text in (("hold", bool(meter.hold), "the scope's display is frozen" if meter.hold else "off"),
                              ("rel", meter.rel is not None, relative)):
            self.toggles[key].set_on(pending.get(key, on) if key in pending else on, key in pending)
            self.toggles[key].setEnabled(usable and key not in pending)
            self.toggle_texts[key].setText(text if (meter.hold is not None if key == "hold" else meter.rel_known) else "–")
            self._note(key, meter, now)
        self._show_app_controls(meter)
        if self.zero.isChecked() != meter.zero_counts:
            self.zero.blockSignals(True)
            self.zero.setChecked(meter.zero_counts)
            self.zero.blockSignals(False)
        self.zero_note.setText(ZERO_COUNTED if meter.zero_counts else ZERO_OR_OL)
        self.numbers_section.setVisible(not combined)           # a real OL in the reply: nothing to decide about a 0
        self._show_log(meter)
        self._show_trend(meter)
        self.status.set_texts(link_text, self._last_text(meter), note)

    def _show_app_controls(self, meter):
        hold = meter.app_hold
        self.app_hold.set_value(hold.mode)
        self.delay_row.setVisible(hold.mode == mh.DELAYED)
        if self.delay.value() != hold.delay:
            self.delay.blockSignals(True)
            self.delay.setValue(hold.delay)
            self.delay.blockSignals(False)
        if self.beep.isChecked() != meter.hold_beep:
            self.beep.blockSignals(True)
            self.beep.setChecked(meter.hold_beep)
            self.beep.blockSignals(False)
        rule = hold.rule()
        if hold.mode != mh.OFF and hold.why and not hold.held:
            rule += f" Last let go: {hold.why}."
        self.app_rule.setText(rule)
        self.release.setVisible(hold.mode != mh.OFF)
        self.release.setEnabled(hold.held)

    def _show_app_chip(self, meter):
        hold, chip = meter.app_hold, self.chips["app"]
        chip.setVisible(hold.mode != mh.OFF)
        if hold.mode == mh.OFF:
            return
        name = mh.NAMES[hold.mode].upper()
        if hold.held:
            when = units.clock(datetime.datetime.fromtimestamp(hold.held_at)) if hold.held_at else ""
            chip.set(f"HELD · {name}", True, tip=f"The app holds this reading ({mh.NAMES[hold.mode]}, taken {when}); "
                                                f"the scope goes on measuring")
        else:
            left = hold.left(meter.clock())
            text = f"APP HOLD: {math.ceil(left - 1e-9):.0f} s" if left is not None else f"APP HOLD: {name}"
            chip.set(text, False, tip=hold.rule())

    def _note(self, key, meter, now, hidden=False):
        note = self.notes[key]
        entry = meter.notes.get(key)
        if hidden:
            note.set("")
        elif key in meter.pending:
            note.set(WAITING)
        elif entry is not None and (not entry.ok or now - entry.when < NOTE_SECONDS):
            note.set(entry.text, "ok" if entry.ok else "bad")
        else:
            note.set("")

    def _last_text(self, meter):
        if meter.problem:
            return f"last reply not understood: {meter.problem}"
        if meter.pending:
            return "a setting is waiting for its read-back"
        return f"{meter.rate:.1f} readings/s" if meter.polling and meter.rate else ""

    def show_reading(self, meter):
        """The reading alone (called for every new one)."""
        held = meter.app_hold.held
        shown = meter.on_show()
        idle = meter.why_idle()
        function = shown.function if shown is not None and shown.function is not None else meter.function
        label_ = (shown.label if shown is not None and shown.label else meter.label) if meter.label_known or held else ""
        number, unit, kind = reading_texts(shown.reading if shown is not None else None, function, label_, meter.zero_counts)
        stale = meter.stale() and not held
        self.big.set(number, unit, kind, dim=(bool(idle) or stale) and not held, held=held)
        self._show_app_chip(meter)
        if held:
            when = units.clock(datetime.datetime.fromtimestamp(shown.time)) if shown is not None else ""
            self.sub.setText(f"Held by the app ({mh.NAMES[meter.app_hold.mode]}) at {when}. The scope goes on measuring, "
                             f"and the numbers, the trend and the log go on with every reading. Release lets go."
                             + (f" {idle}" if idle else ""))
        elif idle:
            when = f" The reading is from {units.clock(datetime.datetime.fromtimestamp(shown.time))}." if shown is not None else ""
            self.sub.setText(idle + when)
        elif meter.hold:
            self.sub.setText("HOLD: this is the reading that was on show when the scope reported it. Numbers, trend and "
                             "log stand still.")
        elif stale:
            self.sub.setText(f"No new reading for {meter.clock() - shown.time:.0f} s: the link is busy with something else.")
        elif kind == "doubt":
            self.sub.setText(ZERO_OR_OL)
        elif kind == "zero":
            self.sub.setText(ZERO_COUNTED)
        elif kind == "overload" and meter.combined:
            self.sub.setText(OVERLOAD)
        elif kind == "text":
            self.sub.setText(NO_NUMBER)
        elif shown is not None and shown.counted.startswith("not counted"):
            self.sub.setText("Settling after the change of function: shown, not counted yet.")
        elif meter.rel is not None:
            self.sub.setText(f"Relative to {meter.rel.text}." if meter.rel.text else
                             "Relative: REL is on. The reference is on the scope's screen.")
        else:
            self.sub.setText("")
        self.sub.setStyleSheet(f"color: {theme.RED if stale and not idle else theme.MUTED};")
        self._show_trend(meter)

    # ---- the trend ----

    def _show_trend(self, meter, force=False):
        now = time.perf_counter()
        replay = meter.replay
        source = replay if replay is not None else meter
        if not force and now - self._trend_drawn < 0.25 and source is self._trend_source:
            return
        if source is not self._trend_source:                    # another trend: all of it in view
            self.trend.following = True
            self._cursor_time = None
            self.trend.set_cursor(None)
        self._trend_drawn, self._trend_source = now, source
        function = replay.function if replay is not None else meter.function
        trend = source.trend
        unit = function.unit if function is not None else ""
        message = ("This log holds no reading." if replay is not None else
                   "The trend starts with the first counted reading." if not meter.why_idle() else
                   "No trend yet: readings are taken in multimeter mode.")
        state = (id(trend), trend.used, trend.joins, int(trend.n[:trend.used].sum()), int(trend.marks[:trend.used].sum()),
                 unit, message, self.trend.following)
        if state != self._trend_state:
            self._trend_state = state
            self.trend.set_trend(trend, unit, message)
        self.banner.setVisible(replay is not None)
        if replay is not None:
            log = meter.replay_file
            end = log.started + datetime.timedelta(seconds=log.seconds)
            text = (f"Log file {os.path.basename(log.path)} · {log.started:%Y-%m-%d} {units.clock(log.started)} to "
                    f"{units.clock(end)} · a row per {log.interval} · {units.thousands(len(replay.rows))} rows")
            if replay.earlier:
                text += f" · {units.thousands(replay.earlier)} earlier rows of another function are not shown"
            if log.stopped is None:
                text += " · not closed properly: it ends where it was last saved"
            self.banner_text.setText(text)
            self.banner_text.setToolTip(text)
        if trend.used:
            self.trend_span.setText(f"{units.elapsed(trend.span)} in {units.thousands(trend.used)} columns of "
                                    f"{units.seconds(trend.dt)}" + ("" if self.trend.following else " · zoomed"))
        else:
            self.trend_span.setText("")
        self.all.setEnabled(not self.trend.following)
        self._show_readout(source, function)

    def show_all(self):
        self.trend.show_all()
        self._trend_state = None
        if self._meter is not None:
            self._show_trend(self._meter, force=True)

    def set_cursor(self, t):
        """The time the cursor line stands at (the mouse over the chart)."""
        self._cursor_time = t
        self.trend.set_cursor(t)
        if self._meter is not None:
            source = self._meter.replay if self._meter.replay is not None else self._meter
            self._show_readout(source, source.function)

    def _show_readout(self, source, function):
        if self._cursor_time is None:
            self.readout.setText("move the mouse over the chart for a read-out")
            self.readout.setStyleSheet(f"color: {theme.MUTED};")
            return
        at = source.trend.at(self._cursor_time)
        self.readout.setStyleSheet(f"color: {theme.TEXT};")
        if at is None:
            self.readout.setText("outside the trend")
            return
        t0, t1 = datetime.datetime.fromtimestamp(at["t0"]), datetime.datetime.fromtimestamp(at["t1"])
        span = units.clock(t0, True) if at["t1"] - at["t0"] < 1 else f"{units.clock(t0)} to {units.clock(t1)}"
        label_ = source.label
        if at["n"]:
            text = (f"{span} · min {mr.text(at['lo'], function, label_)} · max {mr.text(at['hi'], function, label_)} · "
                    f"avg {mr.text(at['mean'], function, label_, extra=1)} · {at['n']} reading{'' if at['n'] == 1 else 's'}")
        else:
            text = f"{span} · no reading"
        if at["marks"]:
            text += f" · {at['marks']} not a number"
        self.readout.setText(text)
        self.readout.setToolTip(text)

    # ---- the log ----

    def _show_log(self, meter):
        log, replay = meter.log, meter.replay
        self._logging = log.running
        now = meter.clock()
        if log.running:
            saved = f"saved {max(0, now - log.saved_at):.0f} s ago" if log.saved_at else "not saved yet"
            per = (f"on change ±{meterlog.band_text(log.band)}" if log.interval == meterlog.EVENT else
                   f"a row per {meterlog.TITLES[log.interval]}")
            left = log.left(now)
            ends = f" · ends in {units.elapsed(left)}" if left is not None else ""
            self.log_status.setText(f"logging {units.elapsed(log.elapsed(now))} · {units.thousands(log.rows)} rows · "
                                    f"{per}{ends} · {saved}")
            lit = True
        elif log.error:
            self.log_status.setText(log.error)
            lit = False
        elif log.stopped is not None:
            self.log_status.setText(f"ended after {units.elapsed(log.elapsed(now))} · {units.thousands(log.rows)} rows · saved"
                                    + (f" · {log.ended}" if log.ended else ""))
            lit = False
        else:
            self.log_status.setText("off")
            lit = False
        self.log_status.setStyleSheet(f"color: {theme.RED if log.error and not log.running else theme.TEXT if lit else theme.MUTED};")
        self.log_dot.set(theme.GREEN if lit else None, theme.GREEN if lit else theme.BORDER)
        self.log_switch.setText("Stop the log" if log.running else "Start the log")
        set_button_icon(self.log_switch, "stop" if log.running else "run")
        self.log_switch.setEnabled(log.running or not meter.why_idle())
        interval = log.interval if log.running else meter.log_interval
        self.interval.set_value(interval)
        self.interval.setEnabled(not log.running)
        self.band.set_value(log.band if log.running else meter.log_band)
        self.band.setEnabled(not log.running)
        self.band_row.setVisible(interval == meterlog.EVENT)
        duration = next((key for key, _, s in meterlog.DURATIONS if s == log.duration), "none") if log.running \
            else meter.log_duration
        self.duration.set_value(duration)
        self.duration.setEnabled(not log.running)
        where = log.path if log.path else f"new files go to {meter.log_dir}"
        metrics = QtGui.QFontMetrics(self.log_file.font())
        self.log_file.setText(metrics.elidedText(where, QtCore.Qt.ElideLeft, max(60, self.log_file.width() - 4)))
        self.log_file.setToolTip(where)
        self.open.setEnabled(not log.running)
        state = (id(replay), len(replay.rows)) if replay is not None else (None, log.path, log.rows)
        if state == self._table_state:
            return                                              # the same rows as last time
        self._table_state = state
        rows = list(replay.rows[-meterlog.RECENT:]) if replay is not None else list(log.recent)
        functions = {f.short: f for f in mr.FUNCTIONS}
        cells = []
        for row in reversed(rows):
            f = functions.get(row.function)
            label_ = row.label
            value = lambda v, extra=0: mr.text(v, f, label_, extra=extra) if v is not None else "–"       # noqa: E731
            cells.append([Cell(units.clock(row.time)), Cell(f"{row.t_s:.1f} s", theme.MUTED, right=True), Cell(row.function),
                          Cell(mr.range_text(label_) if label_.strip() else "–", theme.MUTED), Cell(str(row.n), right=True),
                          Cell(value(row.lo), right=True), Cell(value(row.hi), right=True), Cell(value(row.mean, 1), right=True),
                          Cell(meterstats.charge_text(row.charge) if row.charge is not None else "", right=True),
                          Cell(row.flags, theme.MUTED),
                          Cell(row.status, theme.RED if row.status == meterlog.OVERLOAD else theme.MUTED)])
        self.table.set_rows(cells)
        self.table.setVisible(bool(cells))
        self.table_empty.setVisible(not cells)
        self.table_empty.setText("The rows of the log appear here as they are written. Without a log the numbers and the "
                                 "trend above are kept only while the app runs." if replay is None else "This log holds no rows.")

    # ---- for tests ----

    def texts(self):
        """(function, big number, unit, kind, sub line) of the reading."""
        number, unit, kind = self.big.texts()
        return self.function.text(), number, unit, kind, self.sub.text()

    def numbers(self):
        return {key: (tile.value.text(), tile.extra.text()) for key, tile in self.tiles.items()}
