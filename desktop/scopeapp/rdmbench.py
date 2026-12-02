"""The RDM page's controller: feeds the session's transactions.Book from the captures the Bench takes
in, fills the page, and opens the capture behind a row.

Passive throughout: it reads what was captured. Nothing here sends anything to the scope.
"""
import csv

from PySide6 import QtCore

from . import units
from .transactions import Book


class RdmBench(QtCore.QObject):
    def __init__(self, bench):
        super().__init__(bench)
        self.bench = bench
        self.book = Book()
        self.chosen = None
        self.page = bench.view.results.rdm
        self.page.transactionChosen.connect(self.transaction_chosen)
        self.page.captureAsked.connect(self.capture_asked)
        self.page.filterChanged.connect(self.refresh)
        self.page.resetAsked.connect(self.reset)
        self.page.exportAsked.connect(lambda: self.export())

    def take(self, capture, result):
        """One new capture with its analysis (from Bench.take)."""
        if result.transactions:
            self.book.add(capture, result.transactions, result.measured)

    def refresh(self):
        self.page.set_book(self.book, self.chosen)
        self.bench.view.results.set_counts(rdm=self.book.total or None)

    def load(self, data):
        """A session was opened: its book (empty for a file from before there was one)."""
        self.book, self.chosen = Book.from_json(data), None
        self.refresh()

    def reset(self):
        self.book.reset()
        self.chosen = None
        self.refresh()

    # ---- opening what a row stands for ----

    def transaction_chosen(self, t):
        """A transaction: its capture on the plot, from the request's break to the end of the reply."""
        self.chosen = t
        if self.bench.open_capture(t.capture, packet=t.request or t.reply):
            rate = self.bench.history.current.sample_rate
            start, end = t.span
            pad = max(4, int(0.05 * (end - start)))
            self.bench.view.plot.set_view((start - pad) / rate, (end + pad) / rate)

    def capture_asked(self, number):
        """A device row, or a minimum or maximum of its delay: the capture that holds it."""
        self.bench.open_capture(number)

    # ---- file ----

    def export(self, path=None):
        """User: the transactions on show as a CSV file."""
        path = path or self.bench.ask_save("Export RDM transactions", "rdm_transactions.csv", "CSV (*.csv)")
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8") as f:
            out = csv.writer(f)
            out.writerow(["time", "capture", "check", "command", "parameter", "pid", "controller", "responder",
                          "transaction", "response", "detail", "delay_us"])
            for t in self.book.filtered(*self.page.filter()):
                out.writerow([t.time.isoformat(timespec="milliseconds"), t.capture, t.check, t.command,
                              t.parameter, "" if t.pid is None else f"{t.pid:04X}", t.controller, t.responder,
                              "" if t.tn is None else f"{t.tn:02X}", t.response, t.detail,
                              "" if t.delay_us is None else f"{t.delay_us:g}"])
        self.bench.say(f"{units.thousands(len(self.book.filtered(*self.page.filter())))} transactions written to {path}")
