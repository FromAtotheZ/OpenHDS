"""A section of the settings panel: a title line that folds its rows away and then shows a summary."""
from PySide6 import QtCore, QtGui, QtWidgets

from .. import theme
from .basic import IconLabel, hbox, label, vbox


class Section(QtWidgets.QWidget):
    toggled = QtCore.Signal(bool)               # the user opened or closed it

    def __init__(self, title, colour=None, first=False, extra=None, parent=None):
        super().__init__(parent)
        self._open = True
        self.user_set = False                   # the user has opened or closed it by hand
        outer = vbox(self, 4, (0, 0 if first else 6, 0, 0))
        self._first = first
        head = hbox(None, 8)
        self.header = QtWidgets.QPushButton()
        self.header.setProperty("kind", "flat")
        self.header.setFixedHeight(26)
        self.header.setCursor(QtCore.Qt.PointingHandCursor)
        self.header.setAccessibleName(title)
        inner = hbox(self.header, 7)
        self.chevron = IconLabel("down", 12, theme.MUTED)
        inner.addWidget(self.chevron)
        if colour:
            square = QtWidgets.QFrame()
            square.setFixedSize(10, 10)
            square.setStyleSheet(f"background: {colour}; border-radius: 2px;")
            inner.addWidget(square)
        self.title = QtWidgets.QLabel(title.upper())
        self.title.setFont(theme.heading_font())
        inner.addWidget(self.title)
        self.summary = label("", 12, theme.MUTED, mono=True)
        self.summary.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        self.summary.setMinimumWidth(0)
        self.summary.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        inner.addWidget(self.summary, 1)
        head.addWidget(self.header, 1)
        if extra is not None:
            head.addWidget(extra)
        outer.addLayout(head)
        self.body = QtWidgets.QWidget()
        self.rows = vbox(self.body, 4)
        outer.addWidget(self.body)
        self.header.clicked.connect(self._clicked)
        self._summary_text = ""
        self.set_open(True)

    def paintEvent(self, event):
        if not self._first:
            p = QtGui.QPainter(self)
            p.setPen(QtGui.QColor(theme.LINE))
            p.drawLine(0, 0, self.width(), 0)

    def _clicked(self):
        self.user_set = True
        self.set_open(not self._open)
        self.toggled.emit(self._open)

    def set_open(self, on):
        self._open = bool(on)
        self.body.setVisible(self._open)
        self.chevron.set_icon("down" if self._open else "right", theme.MUTED)
        self.summary.setText("" if self._open else self._summary_text)

    @property
    def is_open(self):
        return self._open

    def set_summary(self, text):
        self._summary_text = text
        if not self._open:
            metrics = QtGui.QFontMetrics(self.summary.font())
            self.summary.setText(metrics.elidedText(text, QtCore.Qt.ElideRight, max(40, self.summary.width())))
            self.summary.setToolTip(text)

    def add_row(self, name, control):
        """A row `name  [control]` with the name column of the mockups (76 px)."""
        row = QtWidgets.QWidget()
        layout = hbox(row, 8)
        row.setMinimumHeight(30)
        caption = label(name, 13, theme.MUTED)
        caption.setFixedWidth(76)
        layout.addWidget(caption)
        if isinstance(control, QtWidgets.QLayout):
            layout.addLayout(control, 1)
        else:
            layout.addWidget(control, 1)
        self.rows.addWidget(row)
        return row

    def add_note(self):
        """A small line under a row (`sent, waiting for the read-back`); hidden while empty."""
        note = Note()
        self.rows.addWidget(note)
        return note

    def add(self, widget):
        self.rows.addWidget(widget)
        return widget


class Note(QtWidgets.QWidget):
    """The line under a control: what happened to the last change of that setting."""

    def __init__(self, indent=84, parent=None):
        super().__init__(parent)
        layout = hbox(self, 4, (indent, 0, 0, 1))
        self.icon = IconLabel(None, 11)
        self.text = label("", 11.5, theme.MUTED)
        self.text.setWordWrap(True)
        layout.addWidget(self.icon, 0, QtCore.Qt.AlignTop)
        layout.addWidget(self.text, 1)
        self.hide()

    def set(self, text, state=None):
        """state: None plain grey, "ok" green with a tick, "bad" red."""
        if not text:
            self.hide()
            return
        colour = {"ok": theme.GREEN, "bad": theme.RED}.get(state, theme.MUTED)
        self.icon.setVisible(state == "ok")
        if state == "ok":
            self.icon.set_icon("ok", colour)
        self.text.setText(text)
        self.text.setStyleSheet(f"color: {colour};")
        self.show()

    def shown_text(self):
        return self.text.text() if self.isVisibleTo(self.parentWidget()) or not self.isHidden() else ""
