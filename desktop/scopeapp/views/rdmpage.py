"""The RDM page of the results panel: the transactions of the session, and the devices seen answering.

    Transactions   one row per request (or reply without its request): when, in which capture,
                   what came of it, the request, who was asked, the transaction number, the
                   response and its delay. Under the table the chosen one in full, controller
                   included. A click on a row asks for its capture (`transactionChosen`).
    Devices        the passive device list: every responder UID that was seen answering, its
                   manufacturer id, when it was last seen, its good, bad and missing replies, the
                   response delay (minimum, last, maximum) against the limits, and its levels. A
                   click asks for the capture of its newest reply; a click on a minimum or a
                   maximum for the capture that holds it (`captureAsked`).

Filled from a scopeapp.transactions.Book; the page lays out and reports clicks, nothing more.
"""
from PySide6 import QtCore, QtWidgets

from .. import limits, theme, units
from ..widgets.basic import Chip, SearchField, button, hbox, label, vbox
from ..widgets.controls import Segmented
from ..widgets.table import Cell, Column, FlatTable
from .cells import check_cell

SHOWN = 500                         # rows on show at most: the newest that pass the filter
RULE = ("Only a reply that is all there, with a right checksum and no flagged byte, puts a device on this list. Bad: a "
        "wrong checksum, transaction number or parameter, or a delay outside " + limits.RESPONSE_DELAY.text + ".")


class RdmPage(QtWidgets.QWidget):
    transactionChosen = QtCore.Signal(object)       # a transactions.Transaction
    captureAsked = QtCore.Signal(int)               # a capture number to open
    filterChanged = QtCore.Signal()
    resetAsked = QtCore.Signal()
    exportAsked = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = vbox(self, 6, (10, 8, 10, 8))
        bar = hbox(None, 6)
        self.view = Segmented([("transactions", "Transactions"), ("devices", "Devices")], height=26, px=12.5, pad=10,
                              tip="What the page lists")
        self.view.setFixedWidth(204)
        self.view.chosen.connect(self.show_view)
        bar.addWidget(self.view)
        self.search = SearchField("Search: uid, parameter, text")
        self.search.setFixedWidth(210)
        bar.addWidget(self.search)
        self.chips = {}
        for key, text in (("all", "All"), ("nack", "NACK"), ("no_reply", "No reply"), ("faults", "Faults")):
            chip = Chip(text)
            chip.clicked.connect(lambda checked=False, k=key: self._toggle(k))
            bar.addWidget(chip)
            self.chips[key] = chip
        bar.addStretch(1)
        self.reset = button("Reset", "tiny")
        self.export = button("Export CSV", "tiny")
        bar.addWidget(self.reset)
        bar.addWidget(self.export)
        layout.addLayout(bar)
        self.headline = label("", 12, theme.MUTED)
        layout.addWidget(self.headline)
        self.notice = label("", 12, theme.TEXT)                        # the decoder reads another protocol: nothing new comes here
        self.notice.setWordWrap(True)
        self.notice.hide()
        layout.addWidget(self.notice)
        self.stack = QtWidgets.QStackedWidget()
        self.table = FlatTable([Column("Time", 76), Column("Capture", 66), Column("Check", 172), Column("Request"),
                                Column("Responder", 128), Column("TN", 34), Column("Response", 160),
                                Column("Delay", 68, True)])
        self.devices = FlatTable([Column("Responder", 118), Column("Mfr", 44), Column("Last seen", 82),
                                  Column("Good", 50, True), Column("Bad", 44, True), Column("None", 50, True),
                                  Column("Delay min", 80, True), Column("last", 68, True), Column("max", 68, True),
                                  Column("Result", 104), Column("Levels A−B · CM (V)")])
        self.stack.addWidget(self.table)
        self.stack.addWidget(self.devices)
        layout.addWidget(self.stack, 1)
        self.detail = label("", 12, theme.MUTED, mono=True)            # the chosen transaction in full
        self.detail.setMinimumWidth(0)
        self.detail.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        layout.addWidget(self.detail)
        self.rule = label(RULE + " None: requests to it with no reply in a full window.", 11.5, theme.MUTED)
        self.rule.setWordWrap(True)                                    # what the device list goes by
        layout.addWidget(self.rule)
        self.on = {"nack": False, "no_reply": False, "faults": False}
        self._shown = []
        self._chosen = None
        self.which = "transactions"
        self.search.textChanged.connect(lambda _: self.filterChanged.emit())
        self.table.rowChosen.connect(self._row)
        self.devices.rowChosen.connect(self._device_row)
        self.devices.cellChosen.connect(self._device_cell)
        self._cell_taken = False
        self.reset.clicked.connect(self.resetAsked)
        self.export.clicked.connect(self.exportAsked)
        self.show_view("transactions")
        self._sync()

    # ---- the two lists, and the filter of the first ----

    def show_view(self, which):
        self.which = which
        self.view.set_value(which)
        self.stack.setCurrentWidget(self.table if which == "transactions" else self.devices)
        for widget in (self.search, self.detail, *self.chips.values()):
            widget.setVisible(which == "transactions")
        self.rule.setVisible(which == "devices")
        self._describe()

    def _toggle(self, key):
        if key == "all":
            self.on = {k: False for k in self.on}
        else:
            self.on[key] = not self.on[key]
        self._sync()
        self.filterChanged.emit()

    def _sync(self):
        self.chips["all"].setChecked(not any(self.on.values()))
        for key in self.on:
            self.chips[key].setChecked(self.on[key])

    def filter(self):
        """(text, nack, no_reply, faults) as Book.filtered takes them."""
        return self.search.text(), self.on["nack"], self.on["no_reply"], self.on["faults"]

    # ---- filling ----

    def set_notice(self, text):
        """A line over the lists (the decoder is set to another protocol), or "" for none."""
        self.notice.setText(text)
        self.notice.setVisible(bool(text))

    def set_book(self, book, chosen=None):
        """book: a transactions.Book; chosen: the Transaction to keep marked."""
        self._chosen = chosen if chosen is not None else self._chosen
        self.headline.setText(book.headline())
        self.chips["all"].set_count(book.total)
        self.chips["nack"].set_count(book.counts["nack"])
        self.chips["no_reply"].set_count(book.counts["no_reply"])
        self.chips["faults"].set_count(book.faults)
        self._shown = book.filtered(*self.filter())[-SHOWN:]
        cells = []
        for t in self._shown:
            cells.append([Cell(units.clock(t.time)), Cell(units.thousands(t.capture), theme.MUTED), check_cell(t.state, t.check),
                          Cell(f"{t.command} {t.parameter}".strip(), theme.RDM), Cell(t.responder),
                          Cell("" if t.tn is None else f"{t.tn:02X}", theme.MUTED), Cell(t.response or t.detail),
                          Cell(units.micros(t.delay_us) if t.delay_us is not None else "", right=True)])
        keep = next((k for k, t in enumerate(self._shown) if t is self._chosen), None)
        self.table.set_rows(cells, list(range(len(cells))), keep=keep)
        if keep is None and cells and self.table.verticalScrollBar().value() >= self.table.verticalScrollBar().maximum() - 30:
            self.table.scrollToBottom()
        rows, payloads = [], []
        for d in book.devices.values():
            delay = d.delay
            rows.append([Cell(d.uid), Cell(d.manufacturer, theme.MUTED),
                         Cell(units.clock(d.last_seen) if d.last_seen else "–", theme.MUTED),
                         Cell(units.thousands(d.good), right=True),
                         Cell(units.thousands(d.bad), theme.RED if d.bad else theme.TEXT, right=True),
                         Cell(units.thousands(d.missed), theme.RED if d.missed else theme.TEXT, right=True),
                         Cell(units.micros(delay.lo), theme.RED if delay.early else theme.TEXT, right=True, link=True),
                         Cell(units.micros(delay.last), right=True),
                         Cell(units.micros(delay.hi), theme.RED if delay.late else theme.TEXT, right=True, link=True),
                         check_cell("ok" if delay.ok else "bad", delay.verdict) if delay.n else Cell("no delay seen", theme.MUTED),
                         Cell(d.levels_short)])
            payloads.append((d.uid, d.last_capture, delay.lo_capture, delay.hi_capture))
        self.devices.set_rows(rows, payloads)
        self._describe()

    def _describe(self):
        t = self._chosen if self._chosen in self._shown else None
        if t is None:
            self.detail.setText("Choose a transaction to open its capture." if self._shown else "")
            return
        parts = [t.route, f"{t.command} {t.parameter}".strip()] + ([f"TN {t.tn:02X}"] if t.tn is not None else [])
        parts += [text for text in (t.response, t.detail) if text]
        if t.delay_us is not None:
            parts.append(f"after {units.micros(t.delay_us)}")
        self.detail.setText(" · ".join(parts))
        self.detail.setToolTip(self.detail.text())

    # ---- clicks ----

    def _row(self, k):
        self._chosen = self._shown[k]
        self.table.select(k)
        self._describe()
        self.transactionChosen.emit(self._chosen)

    def _device_cell(self, payload, column):
        """A minimum or a maximum: the capture that holds it (the table reports the row right after)."""
        number = payload[2] if column == 6 else payload[3]
        self._cell_taken = number is not None
        if number is not None:
            self.captureAsked.emit(number)

    def _device_row(self, payload):
        if self._cell_taken:
            self._cell_taken = False
        elif payload[1] is not None:
            self.captureAsked.emit(payload[1])

    def shown(self):
        """The transactions on show (for tests)."""
        return list(self._shown)
