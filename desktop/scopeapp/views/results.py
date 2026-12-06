"""The results panel under the plot: Readings, Spectrum, Packets, DMX, Session log, Statistics - and,
with no scope and no session, the list of saved sessions. The pages are filled with ready-made rows
(scopeapp.rows, stats, sessionlog); they only lay them out. The pages with a file of their own:
spectrumpage (the spectrum of the capture on show), slotspage (DMX), rdmpage (RDM: transactions and
devices), recorderpage (the long-run recorder), scopelogpage (the packet log the scope itself keeps).
"""
from PySide6 import QtCore, QtWidgets

from .. import theme, units
from ..readings import Reading
from ..widgets.basic import Chip, CounterBox, IconLabel, SearchField, button, frame, hbox, heading, label, vbox
from ..widgets.table import Cell, Column, FlatTable
from .cells import check_cell
from .rdmpage import RdmPage
from .recorderpage import RecorderPage
from .scopelogpage import ScopeLogPage
from .slotspage import SlotsPage
from .spectrumpage import SpectrumPage

TABS = (("readings", "Readings"), ("spectrum", "Spectrum"), ("packets", "Packets"), ("slots", "DMX"), ("rdm", "RDM"),
        ("log", "Session log"), ("stats", "Statistics"), ("recorder", "Recorder"), ("scopelog", "Scope log"))
HEIGHTS = {"readings": 198, "spectrum": 366, "packets": 238, "slots": 366, "rdm": 366, "log": 366, "stats": 366,
           "recorder": 366, "sessions": 238, "scopelog": 366}
HEX_COLOURS = {"header": theme.RDM, "plain": theme.MUTED, "bright": theme.TEXT, "ok": theme.GREEN, "bad": theme.RED,
               "doubt": theme.MUTED}


# ---- Readings ----

class _ReadingCard(QtWidgets.QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("box")
        layout = vbox(self, 0, (10, 6, 10, 6))
        self.name = label("", 12, theme.MUTED)
        self.value = label("–", 17, theme.TEXT, mono=True)
        note = hbox(None, 5)
        self.icon = IconLabel(None, 11)
        self.note = label("", 11, theme.MUTED, mono=True)
        note.addWidget(self.icon)
        note.addWidget(self.note, 1)
        for w in (self.name, self.value):
            layout.addWidget(w)
        layout.addLayout(note)

    def set(self, reading):
        self.name.setText(reading.name)
        self.value.setText(reading.value)
        self.value.setStyleSheet(f"color: {reading.colour};")
        colour = {"ok": theme.GREEN, "bad": theme.RED}.get(reading.state, theme.MUTED)
        self.note.setText(reading.note)
        self.note.setStyleSheet(f"color: {colour};")
        self.icon.setVisible(reading.state in ("ok", "bad"))
        if reading.state in ("ok", "bad"):
            self.icon.set_icon(reading.state, colour)


class ReadingsPage(QtWidgets.QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        grid = QtWidgets.QGridLayout(self)
        grid.setContentsMargins(10, 8, 10, 8)
        grid.setSpacing(8)
        self.cards = [_ReadingCard() for _ in range(8)]
        for k, card in enumerate(self.cards):
            grid.addWidget(card, k // 4, k % 4)
        self._readings = []

    def set_readings(self, readings):
        self._readings = list(readings)
        for card, reading in zip(self.cards, list(readings) + [Reading("", "")] * 8):
            card.set(reading)
            card.setVisible(bool(reading.name))

    def readings(self):
        return self._readings


# ---- Packets ----

class PacketsPage(QtWidgets.QWidget):
    packetChosen = QtCore.Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = hbox(self, 12, (10, 8, 10, 8))
        left = vbox(None, 6)
        bar = hbox(None, 6)
        self.search = SearchField("Filter: uid, parameter, text")
        self.search.setFixedWidth(220)
        bar.addWidget(self.search)
        self.chips = {}
        for key, text in (("all", "All"), ("rdm", "RDM"), ("dmx", "DMX"), ("errors", "Errors"), ("flagged", "Uncertain")):
            chip = Chip(text)
            chip.clicked.connect(lambda checked=False, k=key: self._choose(k))
            bar.addWidget(chip)
            self.chips[key] = chip
        self.chips["flagged"].setToolTip("Packets with bytes the 2 or 1 sample-per-bit decoder marked, or left in doubt")
        bar.addStretch(1)
        left.addLayout(bar)
        self.caution = label("", 11.5, theme.MUTED)        # what a capture read at a reduced rate says about itself
        self.caution.setWordWrap(True)
        self.caution.hide()
        left.addWidget(self.caution)
        self.table = FlatTable([Column("#", 30), Column("Time", 84), Column("Check", 156), Column("Kind", 84),
                                Column("Content")])
        left.addWidget(self.table, 1)
        self.empty = label("", 12.5, theme.MUTED)
        self.empty.setWordWrap(True)
        left.addWidget(self.empty)
        layout.addLayout(left, 1)
        line = frame("divider")
        line.setFixedWidth(1)
        layout.addWidget(line)
        side = QtWidgets.QWidget()
        side.setFixedWidth(318)
        right = vbox(side, 6)
        head = hbox(None, 10)
        self.title = heading("")
        self.checksum_icon = IconLabel(None, 12)
        self.checksum = label("", 12, theme.GREEN, mono=True)
        head.addWidget(self.title)
        head.addWidget(self.checksum_icon)
        head.addWidget(self.checksum)
        head.addStretch(1)
        right.addLayout(head)
        self.fields = QtWidgets.QLabel()
        self.fields.setTextFormat(QtCore.Qt.RichText)
        self.fields.setAlignment(QtCore.Qt.AlignTop | QtCore.Qt.AlignLeft)
        right.addWidget(self.fields)
        self.hex = QtWidgets.QLabel()
        self.hex.setTextFormat(QtCore.Qt.RichText)
        self.hex.setWordWrap(True)
        self.hex.setAlignment(QtCore.Qt.AlignTop | QtCore.Qt.AlignLeft)
        self.hex.setFont(theme.mono_font(11.5))
        right.addWidget(self.hex)
        right.addStretch(1)
        layout.addWidget(side)
        self._rows, self._filter, self._selected, self._detail = [], "all", None, None
        self.search.textChanged.connect(lambda _: self._fill())
        self.table.rowChosen.connect(lambda index: self.packetChosen.emit(int(index)))
        self._choose("all")
        self.set_detail(None)

    def _choose(self, key):
        self._filter = key
        for k, chip in self.chips.items():
            chip.setChecked(k == key)
        self._fill()

    def shown(self):
        """The rows that pass the filter text and chip."""
        pick = {"all": lambda r: True, "rdm": lambda r: r.family == "rdm", "dmx": lambda r: r.family == "dmx",
                "errors": lambda r: r.is_error, "flagged": lambda r: r.is_doubt}[self._filter]
        return [r for r in self._rows if pick(r) and r.matches(self.search.text())]

    def set_rows(self, rows, selected=None, message="", caution=""):
        """rows: rows.PacketRow of the capture on show; message: why there are none; caution: what
        a capture read at 2 or 1 samples per bit has to say (window.caution)."""
        self._rows, self._selected = list(rows), selected
        counts = {"all": len(rows), "rdm": sum(r.family == "rdm" for r in rows),
                  "dmx": sum(r.family == "dmx" for r in rows), "errors": sum(r.is_error for r in rows),
                  "flagged": sum(r.is_doubt for r in rows)}
        for key, chip in self.chips.items():
            chip.set_count(counts[key])
        self.chips["flagged"].setVisible(bool(caution))
        self.search.setFixedWidth(150 if caution else 220)         # room for the fifth chip
        if not caution and self._filter == "flagged":
            self._filter = "all"
            for k, chip in self.chips.items():
                chip.setChecked(k == "all")
        self.caution.setText(caution)
        self.caution.setVisible(bool(caution))
        self.empty.setText(message)
        self.empty.setVisible(bool(message) and not rows)
        self._fill()

    def _fill(self):
        cells = [[Cell(str(r.n), theme.MUTED), Cell(r.time), check_cell(r.state, r.check),
                  Cell(r.kind, theme.FAMILY_COLOURS[r.family]), Cell(r.text)] for r in self.shown()]
        self.table.set_rows(cells, [r.n for r in self.shown()], keep=self._selected)

    def select(self, index):
        self._selected = index
        self.table.select(index)

    def set_detail(self, detail):
        """detail: rows.Detail of the chosen packet, or None."""
        self._detail = detail
        if detail is None:
            self.title.setText("NO PACKET CHOSEN")
            self.checksum.setText("")
            self.checksum_icon.hide()
            self.fields.setText(f'<span style="color:{theme.MUTED}; font-size:12px">Choose a packet in the table or on the '
                                f'waveform to see its fields.</span>')
            self.hex.setText("")
            return
        self.title.setText(detail.title.upper())
        colour = theme.STATE_COLOURS[detail.checksum_state]
        self.checksum.setText(detail.checksum)
        self.checksum.setStyleSheet(f"color: {colour};")
        self.checksum_icon.setVisible(bool(detail.checksum))
        if detail.checksum:
            self.checksum_icon.set_icon(detail.checksum_state, colour)
        mono, ui = theme.mono_family(), theme.ui_family()
        lines = "".join(
            f'<tr><td width="88" style="color:{theme.MUTED}; font-family:\'{ui}\'; padding-bottom:2px">{name}</td>'
            f'<td style="font-family:\'{mono}\'; color:{theme.TEXT}; white-space:nowrap">{value}</td></tr>'
            for name, value in detail.fields)
        self.fields.setText(f'<table cellspacing="0" cellpadding="0" style="font-size:12px">{lines}</table>')
        self.hex.setText(" ".join(f'<span style="color:{HEX_COLOURS[role]};{" font-style:italic" if role == "doubt" else ""}">'
                                  f'{text}</span>' for text, role in detail.hex))

    def detail(self):
        return self._detail


# ---- Session log ----

_Counter = CounterBox


class LogPage(QtWidgets.QWidget):
    entryChosen = QtCore.Signal(object)         # a sessionlog.LogEntry
    filterChanged = QtCore.Signal()
    exportAsked = QtCore.Signal()
    SHOWN = 500                                 # rows on show at most: the newest that pass the filter

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = vbox(self, 6, (10, 8, 10, 8))
        counters = hbox(None, 8)
        self.counters = {}
        for key, name, stretch in (("elapsed", "Elapsed", 10), ("captures", "Captures", 10), ("packets", "Packets", 10),
                                   ("errors", "Errors", 10), ("nack", "NACK", 10), ("coverage", "Bus time seen", 17)):
            box = _Counter(name)
            counters.addWidget(box, stretch)
            self.counters[key] = box
        layout.addLayout(counters)
        bar = hbox(None, 6)
        self.search = SearchField("Search: uid, parameter, text")
        self.search.setFixedWidth(250)
        bar.addWidget(self.search)
        self.chips = {}
        for key, text in (("all", "All"), ("errors", "Errors"), ("nack", "NACK"), ("events", "Events")):
            chip = Chip(text)
            chip.clicked.connect(lambda checked=False, k=key: self._toggle(k))
            bar.addWidget(chip)
            self.chips[key] = chip
        bar.addStretch(1)
        self.export = button("Export CSV", "tiny")
        self.export.clicked.connect(self.exportAsked)
        bar.addWidget(self.export)
        layout.addLayout(bar)
        self.table = FlatTable([Column("Time", 104), Column("Capture", 68), Column("Check", 128), Column("Kind", 84),
                                Column("Route", 128), Column("Content"), Column("Measured", 162)])
        layout.addWidget(self.table, 1)
        self.on = {"errors": False, "nack": False, "events": False}
        self._entries = []
        self.search.textChanged.connect(lambda _: self.filterChanged.emit())
        self.table.rowChosen.connect(lambda k: self.entryChosen.emit(self._entries[k]))
        self._sync()

    def _toggle(self, key):
        if key == "all":
            self.on = {k: False for k in self.on}
        else:
            self.on[key] = not self.on[key]
        self._sync()
        self.filterChanged.emit()

    def set_filter(self, errors=False, nack=False, events=False):
        self.on = {"errors": errors, "nack": nack, "events": events}
        self._sync()
        self.filterChanged.emit()

    def _sync(self):
        self.chips["all"].setChecked(not any(self.on.values()))
        for key in self.on:
            self.chips[key].setChecked(self.on[key])

    def filter(self):
        """(text, errors, nack, events) as SessionLog.filtered takes them."""
        return self.search.text(), self.on["errors"], self.on["nack"], self.on["events"]

    def set_log(self, log, entries, chosen=None):
        """log: the SessionLog (for the counters); entries: what passes the filter."""
        seen, total = log.coverage_text()
        self.counters["elapsed"].set(units.elapsed(log.elapsed()))
        self.counters["captures"].set(units.thousands(log.captures))
        self.counters["packets"].set(units.thousands(log.packets))
        self.counters["errors"].set(units.thousands(log.errors), theme.RED if log.errors else theme.TEXT)
        self.counters["nack"].set(units.thousands(log.nacks))
        self.counters["coverage"].set(seen, extra=total)
        self.chips["all"].set_count(len(log.entries))
        self.chips["errors"].set_count(log.errors)
        self.chips["nack"].set_count(log.nacks)
        self.chips["events"].set_count(log.events)
        self._entries = entries[-self.SHOWN:]
        cells = []
        for e in self._entries:
            colour = theme.TEXT if e.is_event else theme.STATE_COLOURS[e.state]
            cells.append([Cell(units.clock(e.time, True)), Cell("" if e.capture is None else units.thousands(e.capture), theme.MUTED),
                          Cell(e.check, colour, icon=e.state), Cell(e.kind, theme.FAMILY_COLOURS.get(e.family, theme.TEXT)),
                          Cell(e.route), Cell(e.content), Cell(e.measured, theme.MUTED)])
        keep = next((k for k, e in enumerate(self._entries) if e is chosen), None)
        self.table.set_rows(cells, list(range(len(cells))), keep=keep)
        if keep is None and cells and self.table.verticalScrollBar().value() >= self.table.verticalScrollBar().maximum() - 30:
            self.table.scrollToBottom()

    def entries(self):
        return self._entries


# ---- Statistics ----

class _LevelCard(QtWidgets.QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("box")
        layout = vbox(self, 0, (10, 4, 10, 4))
        row = hbox(None, 8)
        self.name = label("", 13, theme.TEXT, 600)
        self.source = label("", 11.5, theme.MUTED, mono=True)
        row.addWidget(self.name)
        row.addWidget(self.source, 1)
        layout.addLayout(row)
        self.levels = label("", 12.5, theme.TEXT, mono=True)
        layout.addWidget(self.levels)
        note = hbox(None, 5)
        self.icon = IconLabel(None, 11)
        self.note = label("", 11.5, theme.GREEN, mono=True)
        note.addWidget(self.icon)
        note.addWidget(self.note, 1)
        layout.addLayout(note)

    def set(self, card):
        self.name.setText(card.name)
        self.source.setText(card.source)
        self.levels.setText(card.levels)
        colour = theme.MUTED if card.ok is None else theme.GREEN if card.ok else theme.RED
        self.note.setText(card.note)
        self.note.setStyleSheet(f"color: {colour};")
        self.icon.setVisible(card.ok is not None)
        if card.ok is not None:
            self.icon.set_icon("ok" if card.ok else "bad", colour)


class StatsPage(QtWidgets.QWidget):
    captureAsked = QtCore.Signal(int, str)      # a capture number to open, and the measure it is the extreme of
    resetAsked = QtCore.Signal()
    exportAsked = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = vbox(self, 6, (10, 8, 10, 8))
        top = hbox(None, 10)
        self.first = label("", 12.5, theme.TEXT)
        self.second = label("", 12.5, theme.MUTED)
        self.second.setMinimumWidth(0)
        self.second.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        self.reset = button("Reset", "tiny")
        self.export = button("Export CSV", "tiny")
        top.addWidget(self.first)
        top.addWidget(self.second, 1)
        top.addWidget(self.reset)
        top.addWidget(self.export)
        layout.addLayout(top)
        self.notice = label("", 12, theme.TEXT)             # the decoder reads another protocol: nothing new is counted here
        self.notice.setWordWrap(True)
        self.notice.hide()
        layout.addWidget(self.notice)
        body = hbox(None, 14)
        left = vbox(None, 4)
        head = hbox(None, 10)
        head.addWidget(heading("Timing against the DMX and RDM limits"))
        head.addWidget(label("select a minimum or maximum to open its capture", 12, theme.MUTED), 1)
        left.addLayout(head)
        self.table = FlatTable([Column("Measure"), Column("Min", 70, True), Column("Mean", 70, True), Column("Max", 70, True),
                                Column("Limit", 130), Column("Result", 116)])
        left.addWidget(self.table, 1)
        body.addLayout(left, 1)
        line = frame("divider")
        line.setFixedWidth(1)
        body.addWidget(line)
        side = QtWidgets.QWidget()
        side.setFixedWidth(272)
        right = vbox(side, 5)
        right.addWidget(heading("Levels per sender"))
        right.addWidget(label("A on CH1, B on CH2 · CM is the common mode", 12, theme.MUTED))
        self.cards = [_LevelCard() for _ in range(4)]
        for card in self.cards:
            right.addWidget(card)
        self.more = label("", 11.5, theme.MUTED)
        right.addWidget(self.more)
        right.addStretch(1)
        body.addWidget(side)
        layout.addLayout(body, 1)
        self.reset.clicked.connect(self.resetAsked)
        self.export.clicked.connect(self.exportAsked)
        self.table.cellChosen.connect(self._cell)
        self._payloads = {}
        self._chosen = None

    def set_notice(self, text):
        """A line over the tables (the decoder is set to another protocol), or "" for none."""
        self.notice.setText(text)
        self.notice.setVisible(bool(text))

    def set_stats(self, stats, chosen=None):
        """stats: a stats.SessionStats. chosen: (sender key, measure) of the row to mark."""
        first, second = stats.headline()
        self.first.setText(first)
        self.second.setText(second)
        cells, payloads = [], []
        for key, sender in stats.senders.items():
            timing = stats.timing_rows(key)
            if not timing:
                continue
            title = f"{sender.title}  {sender.uid or ''}  · {sender.summary}"
            cells.append([Cell(title, theme.MUTED, ui=True)])
            payloads.append(None)
            for r in timing:
                cells.append([Cell("    " + r.name, ui=True),
                              Cell(r.min, theme.RED if r.min_bad else theme.TEXT, right=True, link=True),
                              Cell(r.mean, right=True),
                              Cell(r.max, theme.RED if r.max_bad else theme.TEXT, right=True, link=True),
                              Cell(r.limit, theme.MUTED), check_cell("ok" if r.ok else "bad", r.check)])
                payloads.append((key, r.key, r.min_capture, r.max_capture))
        if stats.uncertain_text():                  # what the low-rate decoders left in doubt: said, never counted
            cells.append([Cell(stats.uncertain_text(), theme.MUTED, ui=True)])
            payloads.append(None)
        keep = next((p for p in payloads if p is not None and chosen is not None and p[:2] == tuple(chosen)), None)
        self.table.set_rows(cells, payloads, keep=keep)
        cards = stats.level_cards()
        extra = max(0, len(cards) - len(self.cards))
        if extra:                               # the idle bus stays on show; the senders seen last give way
            cards = cards[:len(self.cards) - 1] + cards[-1:] if cards[-1].name == "Idle bus" else cards[:len(self.cards)]
        for widget, card in zip(self.cards, cards + [None] * 4):
            widget.setVisible(card is not None)
            if card is not None:
                widget.set(card)
        self.more.setText(f"and {extra} more sender{'s' if extra != 1 else ''}" if extra > 0 else "")
        self.more.setVisible(extra > 0)

    def _cell(self, payload, column):
        key, measure, low, high = payload
        number = low if column == 1 else high
        if number is not None:
            self.captureAsked.emit(number, measure)


# ---- saved sessions (no scope, no session) ----

class SessionsPage(QtWidgets.QWidget):
    openAsked = QtCore.Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = vbox(self, 6, (10, 8, 10, 8))
        self.table = FlatTable([Column("Saved session"), Column("Started", 150), Column("Length", 80, True),
                                Column("Captures kept", 120, True), Column("Errors", 70, True),
                                Column("Bus time seen", 120, True), Column("", 76)], row_height=30)
        layout.addWidget(self.table, 1)
        self.empty = label("No saved sessions in this folder yet. A session is saved from Export.", 12.5, theme.MUTED)
        layout.addWidget(self.empty)
        self._listings = []

    def set_sessions(self, listings):
        """listings: session.Listing, newest first."""
        self._listings = list(listings)
        cells = []
        for s in self._listings:
            cells.append([Cell(s.name, ui=True), Cell(s.started.strftime("%d %b %Y %H:%M").lstrip("0"), theme.MUTED),
                          Cell(f"{int(s.seconds) // 3600}:{int(s.seconds) % 3600 // 60:02d}:{int(s.seconds) % 60:02d}", right=True),
                          Cell(units.thousands(s.kept), right=True),
                          Cell(str(s.errors), theme.RED if s.errors else theme.TEXT, right=True),
                          Cell("–" if s.coverage is None else f"{s.coverage * 100:.1f} %", right=True), Cell("")])
        self.table.set_rows(cells, [s.path for s in self._listings])
        for row, s in enumerate(self._listings):
            open_button = button("Open", "tiny")
            open_button.clicked.connect(lambda checked=False, path=s.path: self.openAsked.emit(path))
            holder = QtWidgets.QWidget()
            inner = hbox(holder, 0, (8, 3, 8, 3))
            inner.addWidget(open_button)
            self.table.setIndexWidget(self.table.model_.index(row, 6), holder)
        self.empty.setVisible(not self._listings)

    def listings(self):
        return self._listings


# ---- the panel ----

class _Caption(QtWidgets.QLabel):
    """The line at the right of the tab bar. It takes the room the tabs leave; a text that does not
    fit is shortened with an ellipsis. text() is the whole text, shown() what is painted."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFont(theme.mono_font(12))
        self.setStyleSheet(f"color: {theme.MUTED};")
        self.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        self._whole = ""

    def setText(self, text):
        self._whole = text
        self._fit()

    def text(self):
        return self._whole

    def shown(self):
        return super().text()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        fitted = self.fontMetrics().elidedText(self._whole, QtCore.Qt.ElideRight, max(0, self.width()))
        if fitted != super().text():
            super().setText(fitted)
        self.setToolTip(self._whole if fitted != self._whole else "")


class ResultsPanel(QtWidgets.QFrame):
    tabChosen = QtCore.Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("panel")
        layout = vbox(self, 0, (1, 1, 1, 1))
        bar = frame("tabbar")
        bar.setFixedHeight(32)
        tabs = hbox(bar, 0, (4, 0, 8, 0))
        self.tabs = {}
        self._titles = dict(TABS)
        for name, text in TABS:
            tab = button(text, "tab", checkable=True)
            tab.clicked.connect(lambda checked=False, n=name: self.tabChosen.emit(n))
            tabs.addWidget(tab)
            self.tabs[name] = tab
        self.caption = _Caption()
        tabs.addWidget(self.caption, 1)
        layout.addWidget(bar)
        self.stack = QtWidgets.QStackedWidget()
        self.readings, self.packets, self.log, self.stats = ReadingsPage(), PacketsPage(), LogPage(), StatsPage()
        self.sessions, self.slots, self.rdm, self.recorder = SessionsPage(), SlotsPage(), RdmPage(), RecorderPage()
        self.scopelog, self.spectrum = ScopeLogPage(), SpectrumPage()
        self.pages = {"readings": self.readings, "spectrum": self.spectrum, "packets": self.packets, "slots": self.slots,
                      "rdm": self.rdm, "log": self.log, "stats": self.stats, "recorder": self.recorder,
                      "sessions": self.sessions, "scopelog": self.scopelog}
        for page in self.pages.values():
            self.stack.addWidget(page)
        layout.addWidget(self.stack, 1)
        self.tab = None
        self.sessions_in_log = False            # the Session log tab shows the saved sessions instead
        self.set_tab("readings")

    def set_tab(self, name):
        self.tab = name
        for key, tab in self.tabs.items():
            tab.setChecked(key == name)
        page = "sessions" if name == "log" and self.sessions_in_log else name
        self.stack.setCurrentWidget(self.pages[page])
        self.setFixedHeight(HEIGHTS[page])

    def show_sessions_in_log(self, on):
        if on != self.sessions_in_log:
            self.sessions_in_log = on
            self.set_tab(self.tab)

    def set_protocol(self, name):
        """name: the protocol the decoder is set to when it is not DMX / RDM (`I2C`), else "". The
        RDM and the Statistics page are for DMX and RDM alone: under another protocol they say that
        nothing of it comes to them, so that what they still list is not taken for it."""
        self.rdm.set_notice(f"The decoder is set to {name}: no RDM transaction is looked for in its captures. What is "
                            "listed here is from before." if name else "")
        self.stats.set_notice(f"The decoder is set to {name}: its packets are not measured against the DMX and RDM limits "
                              "and not counted here. What is listed is from before." if name else "")

    def set_counts(self, **counts):
        """The numbers on the tabs: set_counts(packets=3, log=58); None takes a number away."""
        for name, count in counts.items():
            text = self._titles[name]
            self.tabs[name].setText(text if count is None else f"{text}  {units.thousands(count)}")

    def set_note(self, name, text):
        """A word on a tab instead of a count: `Recorder  1:02:11` while a recording runs."""
        title = self._titles[name] + (f"  {text}" if text else "")
        if self.tabs[name].text() != title:
            self.tabs[name].setText(title)

    def set_caption(self, text):
        self.caption.setText(text)

