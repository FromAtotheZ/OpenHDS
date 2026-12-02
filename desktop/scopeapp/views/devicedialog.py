"""The dialog "Device and link": the facts about the scope, the buttons that concern the link, and
the command log with its typed line - laid out as on the mockup. It shows what scopeapp.device
hands it (`show_state`, `set_log`) and reports clicks.
"""
from PySide6 import QtCore, QtWidgets

from .. import theme
from ..widgets.basic import Check, button, frame, hbox, heading, label, vbox
from ..widgets.dialog import DialogShell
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

    def __init__(self, parent=None):
        super().__init__("Device and link", SIZE, parent)
        self.body.addLayout(self._scope())
        self.body.addLayout(self._log(), 1)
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
