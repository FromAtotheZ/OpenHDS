"""The dialog "Device and link": the facts about the scope, the buttons that concern the link, and
below them one of the pages a switch chooses: the command log with its typed line (laid out as on
the mockup; the page it opens on), Scope menus, the rows of the scope's list menus as the scope
shows them (read-only), SCPI bridge, the switch of the local bridge for programs on this PC, or
Backup, the flash backup with its warning, progress bar and Cancel. It shows what scopeapp.device
hands it (`show_state`, `set_log`, `show_menus`, `show_bridge`, `show_backup`) and reports clicks.
"""
from PySide6 import QtCore, QtWidgets

from .. import theme
from ..widgets.basic import Check, button, frame, hbox, heading, label, spin_box, vbox
from ..widgets.controls import Segmented
from ..flashbackup import WARNING
from ..widgets.dialog import Bar, DialogShell
from ..widgets.table import Cell, Column, FlatTable

SIZE = (760, 640)
STATE_COLOUR = {"plain": theme.TEXT, "ok": theme.GREEN, "bad": theme.RED, "note": theme.MUTED}
FACT_COLOUR = {"plain": theme.TEXT, "ok": theme.GREEN, "bad": theme.RED}


class DeviceDialog(DialogShell):
    connectAsked = QtCore.Signal()
    restartAsked = QtCore.Signal()
    updateAsked = QtCore.Signal()
    sendAsked = QtCore.Signal(str)
    speedAsked = QtCore.Signal()
    logFileAsked = QtCore.Signal()
    hidePollingChanged = QtCore.Signal(bool)
    menusAsked = QtCore.Signal()
    bridgeAsked = QtCore.Signal(bool, int)          # on or off, and the port to listen on
    backupAsked = QtCore.Signal()
    backupCancelAsked = QtCore.Signal()
    pageShown = QtCore.Signal(str)

    def __init__(self, parent=None):
        super().__init__("Device and link", SIZE, parent)
        self.body.addLayout(self._scope())
        self.body.addLayout(self._pages(), 1)
        self.speed_line = QtWidgets.QLabel()
        self.speed_line.setTextFormat(QtCore.Qt.RichText)
        self.speed_line.setFont(theme.mono_font(12.5))
        self.speed_line.setWordWrap(True)
        self.body.addWidget(self.speed_line)
        self.foot.addStretch(1)
        self.close_text = button("Close")
        self.close_text.clicked.connect(self.close)
        self.foot.addWidget(self.close_text)

    # ---- building ----

    def _scope(self):
        column = vbox(None, 8)
        self.scope_heading = heading("Connected scope")
        column.addWidget(self.scope_heading)
        grid = QtWidgets.QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(0)
        self.facts = []
        for k in range(6):
            row = frame("factrow")
            line = hbox(row, 12, (0, 4, 0, 4))
            name = label("", 14, theme.MUTED)
            value = label("", 13, theme.TEXT, mono=True)
            value.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
            line.addWidget(name)
            line.addWidget(value, 1)
            grid.addWidget(row, k // 2, k % 2)
            self.facts.append((name, value))
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        column.addLayout(grid)
        row = hbox(None, 8)
        self.connect_button = button("Disconnect", tip="Let go of the USB link, or take it again")
        self.restart = button("Restart scope", tip="Restart the scope through its bootloader (asks first)")
        self.update_button = button("Update firmware", icon="arrow", tip="Install a firmware package on the scope")
        self.note = label("Disconnect frees the USB link for the command-line tools. Only one program can hold it.",
                          12.5, theme.MUTED)
        self.note.setWordWrap(True)
        for w in (self.connect_button, self.restart, self.update_button):
            row.addWidget(w)
        row.addWidget(self.note, 1)
        column.addLayout(row)
        self.message = label("", 12.5, theme.TEXT)
        self.message.setWordWrap(True)
        self.message.hide()
        column.addWidget(self.message)
        self.connect_button.clicked.connect(self.connectAsked)
        self.restart.clicked.connect(self.restartAsked)
        self.update_button.clicked.connect(self.updateAsked)
        return column

    def _pages(self):
        """The switch and the pages under it: Command log (the one it opens on), Scope menus, SCPI bridge, Backup."""
        column = vbox(None, 10)
        self.view = Segmented([("log", "Command log"), ("menus", "Scope menus"), ("bridge", "SCPI bridge"),
                               ("backup", "Backup")], height=30, px=13, tip="What the lower part of the dialog shows")
        self.view.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Fixed)
        column.addWidget(self.view)
        self.pages = QtWidgets.QStackedWidget()
        self.log_page = QtWidgets.QWidget()
        self.log_page.setLayout(self._log())
        self.menus_page = QtWidgets.QWidget()
        self.menus_page.setLayout(self._menus())
        self.bridge_page = QtWidgets.QWidget()
        self.bridge_page.setLayout(self._bridge())
        self.backup_page = QtWidgets.QWidget()
        self.backup_page.setLayout(self._backup())
        self._page_of = {"log": self.log_page, "menus": self.menus_page, "bridge": self.bridge_page,
                         "backup": self.backup_page}
        for page in self._page_of.values():
            self.pages.addWidget(page)
        column.addWidget(self.pages, 1)
        self.view.chosen.connect(self.show_page)
        self.show_page("log")
        return column

    def show_page(self, name):
        self.pages.setCurrentWidget(self._page_of[name])
        self.view.set_value(name)
        self.pageShown.emit(name)

    def _menus(self):
        column = vbox(None, 6)
        top = hbox(None, 14)
        top.addWidget(heading("Scope menus"))
        top.addStretch(1)
        self.menus_read = button("Read menus", "small", tip="Ask the scope for the rows of each of its list menus; "
                                                            "nothing on the scope changes")
        top.addWidget(self.menus_read)
        column.addLayout(top)
        self.menus_summary = label("", 12.5, theme.MUTED)
        self.menus_summary.setWordWrap(True)
        column.addWidget(self.menus_summary)
        self.menus_table = FlatTable([Column("Row"), Column("Value", 300)], row_height=24, px=12.5)
        self.menus_table.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.menus_table.viewport().setCursor(QtCore.Qt.ArrowCursor)
        column.addWidget(self.menus_table, 1)
        self.menus_note = label("", 12.5, theme.MUTED)
        self.menus_note.setWordWrap(True)
        column.addWidget(self.menus_note)
        self.menus_read.clicked.connect(self.menusAsked)
        return column

    def _bridge(self):
        column = vbox(None, 10)
        column.addWidget(heading("Local SCPI bridge"))
        row = hbox(None, 10)
        self.bridge_on = Check("Listen on 127.0.0.1, port")
        self.bridge_on.setAccessibleName("Switch the local SCPI bridge on or off")
        self.bridge_port = spin_box(1, 65535, 5025, tip="The TCP port the bridge listens on (chosen while it is off)")
        self.bridge_port.setFixedWidth(96)
        row.addWidget(self.bridge_on)
        row.addWidget(self.bridge_port)
        row.addStretch(1)
        column.addLayout(row)
        self.bridge_status = label("", 13, theme.TEXT, mono=True)
        self.bridge_status.setWordWrap(True)
        column.addWidget(self.bridge_status)
        about = label(
            "For pyvisa, LabVIEW and your own scripts on this PC: they connect to 127.0.0.1 (no other computer can) and "
            "send SCPI lines ended by LF; the app sends each one to the scope through the same list and checks as a "
            "typed command, one at a time between its own, and sends back the reply of a query. Off unless switched on "
            "here or started with --bridge.<br><br>"
            "Never sent: anything not on the list or on the do-not-send list, and what the app asks you about first "
            "(*RST, Autoset, the mode, a waveform - it switches the generator's output on -, the output on, Restart, "
            "Update). Such a line gets <span style=\"font-family: monospace;\">ERR refused: ...</span> and shows in the "
            "command log. While a capture loop, a Bode sweep, an update or a link-speed measurement runs, a line gets "
            "<span style=\"font-family: monospace;\">ERR busy: ...</span> instead. One client at a time.", 12.5, theme.MUTED)
        about.setTextFormat(QtCore.Qt.RichText)
        about.setWordWrap(True)
        column.addWidget(about)
        column.addStretch(1)
        self.bridge_on.clicked.connect(lambda on: self.bridgeAsked.emit(bool(on), self.bridge_port.value()))
        return column

    def _backup(self):
        column = vbox(None, 10)
        column.addWidget(heading("Flash backup"))
        about = label("The scope's internal flash - OWON's bootloader and program, the settings and this scope's factory "
                      "calibration - copied to this PC over USB, as tools/usb_backup.py does. Take one before you "
                      "install a firmware: with it, and a debug probe, the scope can be put back exactly as it was.",
                      12.5, theme.MUTED)
        about.setWordWrap(True)
        column.addWidget(about)
        self.backup_warning = label(WARNING, 13, theme.TEXT, weight=600)
        self.backup_warning.setWordWrap(True)
        column.addWidget(self.backup_warning)
        row = hbox(None, 10)
        self.backup_button = button("Back up the scope's flash…", tip="Choose a folder, then read the flash twice and "
                                                                     "write the backup there; nothing on the scope changes")
        self.backup_cancel = button("Cancel", "small", tip="Stop the reading; nothing is written")
        row.addWidget(self.backup_button)
        row.addWidget(self.backup_cancel)
        row.addStretch(1)
        column.addLayout(row)
        self.backup_bar = Bar()
        column.addWidget(self.backup_bar)
        self.backup_status = label("", 13, theme.TEXT)
        self.backup_status.setWordWrap(True)
        self.backup_status.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        column.addWidget(self.backup_status)
        column.addStretch(1)
        self.backup_button.clicked.connect(self.backupAsked)
        self.backup_cancel.clicked.connect(self.backupCancelAsked)
        return column

    def _log(self):
        column = vbox(None, 6)
        top = hbox(None, 14)
        top.addWidget(heading("Command log"))
        self.hide_polling = Check("Hide the polling of traces and status")
        self.hide_polling.setChecked(True)
        top.addWidget(self.hide_polling)
        top.addStretch(1)
        self.speed = button("Measure link speed", "small", tip="Time the link with questions only; no setting is touched")
        self.open_log = button("Open log file", "small", tip="Open the file every command and reply is written to")
        top.addWidget(self.speed)
        top.addWidget(self.open_log)
        column.addLayout(top)
        self.table = FlatTable([Column("Time", 110), Column("Sent", 210), Column("Reply"), Column("Took", 76, right=True)],
                               row_height=24, px=12.5)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.table.viewport().setCursor(QtCore.Qt.ArrowCursor)
        column.addWidget(self.table, 1)
        row = hbox(None, 8)
        self.command = QtWidgets.QLineEdit()
        self.command.setProperty("kind", "command")
        self.command.setPlaceholderText(":CH1:SCALe?")
        self.command.setAccessibleName("Command to send")
        self.send = button("Send", tip="Send the typed command if it is on the list")
        self.send.setStyleSheet("QPushButton { min-height: 30px; max-height: 30px; }")
        row.addWidget(self.command, 1)
        row.addWidget(self.send)
        column.addLayout(row)
        column.addWidget(label("Only commands on the fixed safe list are sent. A refused command shows in the log and "
                               "never reaches the scope.", 12.5, theme.MUTED))
        self.hide_polling.toggled.connect(self.hidePollingChanged)
        self.speed.clicked.connect(self.speedAsked)
        self.open_log.clicked.connect(self.logFileAsked)
        self.send.clicked.connect(lambda: self.sendAsked.emit(self.command.text()))
        self.command.returnPressed.connect(lambda: self.sendAsked.emit(self.command.text()))
        return column

    # ---- showing ----

    def show_state(self, facts, connected, connecting, restartable, measuring, speed, message="", last_known=False):
        self.scope_heading.setText("LAST CONNECTED SCOPE" if last_known else "CONNECTED SCOPE")
        for (name, value), (fact, text, state) in zip(self.facts, facts):
            name.setText(fact)
            value.setText(text)
            value.setStyleSheet(f"color: {FACT_COLOUR.get(state, theme.TEXT)};")
        self.connect_button.setText("Disconnect" if connected or connecting else "Connect")
        self.restart.setEnabled(restartable)
        self.update_button.setEnabled(connected)
        self.send.setEnabled(connected)
        self.speed.setEnabled(connected and not measuring)
        self.speed.setText("Measuring…" if measuring else "Measure link speed")
        self.message.setText(message)
        self.message.setVisible(bool(message))
        head, *figures = speed

        def whole(text):                                        # a figure is never broken across two lines
            return text.replace(" ", "&nbsp;")
        parts = [f'<span style="font-family: \'{theme.ui_family()}\'; font-weight: 600; color: {theme.TEXT};">'
                 f'{whole(head)}</span>']
        parts += [f'<span style="color: {theme.MUTED};">{whole(figure)}</span>' for figure in figures]
        self.speed_line.setText("&nbsp;&nbsp; ".join(parts))
        self._speed_text = " · ".join(speed)

    def speed_text(self):
        """The link-speed line as plain text."""
        return self._speed_text

    def fact_texts(self):
        return {name.text(): value.text() for name, value in self.facts}

    def show_menus(self, lists, note, summary, can_read, reading=False):
        """lists: scopelink MenuRows in the scope's order. Each list under its title; a greyed row dim, as the scope
        draws it."""
        rows = []
        for found in lists:
            rows.append([Cell(found.title + (" · the channel selected on the scope" if found.ch else ""), theme.MUTED,
                              ui=True)])
            for row in found.rows:
                colour = theme.DISABLED if row.grey else theme.TEXT
                rows.append([Cell(row.label, colour), Cell(row.value, colour)])
        if rows != self.menus_table.model_.rows:
            self.menus_table.set_rows(rows)
        self.menus_read.setEnabled(can_read)
        self.menus_read.setText("Reading…" if reading else "Read menus")
        self.menus_note.setText(note)
        self.menus_summary.setText(summary)
        self.menus_summary.setVisible(bool(summary))

    def show_bridge(self, running, port, status):
        """The switch as the bridge is (not as last clicked), the port it uses, one line of how it is doing."""
        self.bridge_on.blockSignals(True)
        self.bridge_on.setChecked(running)
        self.bridge_on.blockSignals(False)
        if running and self.bridge_port.value() != port:
            self.bridge_port.setValue(port)
        self.bridge_port.setEnabled(not running)
        self.bridge_status.setText(status)

    def show_backup(self, can_start, running, fraction, status):
        """The Backup page: the button while a backup can start, Cancel while one runs, the bar, one text of how it is
        doing (why not, what the last one came to, with the warning again after it was written)."""
        self.backup_button.setEnabled(can_start and not running)
        self.backup_button.setText("Reading…" if running else "Back up the scope's flash…")
        self.backup_cancel.setEnabled(running)
        self.backup_bar.set_fraction(fraction)
        self.backup_status.setText(status)

    def set_log(self, exchanges):
        bar = self.table.verticalScrollBar()
        at_end = bar.value() >= bar.maximum() - 2
        rows = []
        for e in exchanges:
            colour = STATE_COLOUR[e.state]
            rows.append([Cell(e.time, theme.MUTED), Cell(e.sent),
                         Cell(e.reply, colour, icon=e.state if e.state in ("ok", "bad") else None),
                         Cell(e.took, theme.MUTED, right=True)])
        self.table.set_rows(rows)
        if at_end:
            self.table.scrollToBottom()
