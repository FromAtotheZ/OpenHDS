"""The Bench screen: toolbar, plot, history, results, settings, status line - laid out as in the
mockups. It only arranges the parts; scopeapp.bench fills them and reacts to them.
"""
from PySide6 import QtCore, QtWidgets

from .. import protocols, theme
from ..widgets.basic import Dot, button, frame, hbox, label, vbox
from .chrome import StatusLine, Toolbar
from .historybar import HistoryBar
from .plotblock import PlotBlock
from .results import ResultsPanel
from .settings import SettingsPanel


class OfflineNotice(QtWidgets.QFrame):
    """The card over the empty plot when no scope answers."""
    lookAsked = QtCore.Signal()
    openAsked = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("notice")
        self.setFixedWidth(420)
        layout = vbox(self, 10, (18, 16, 18, 16))
        head = hbox(None, 10)
        dot = Dot(11)
        dot.set(None, theme.RED, 2.0)
        self.title = label("No scope connected", 17, theme.TEXT, 600)
        head.addWidget(dot)
        head.addWidget(self.title, 1)
        layout.addLayout(head)
        self.text = label("", 13, theme.MUTED)
        self.text.setWordWrap(True)
        layout.addWidget(self.text)
        row = hbox(None, 8)
        self.look = button("Look again now", "primary", "refresh")
        self.open = button("Open a saved session")
        row.addWidget(self.look)
        row.addWidget(self.open)
        row.addStretch(1)
        layout.addLayout(row)
        self.detail = label("", 12, theme.MUTED, mono=True)
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)
        self.look.clicked.connect(self.lookAsked)
        self.open.clicked.connect(self.openAsked)

    def set_texts(self, title, text, detail, button="Look again now"):
        """button: what the first button says (Look again now, or Connect after a Disconnect); "" hides it."""
        self.title.setText(title)
        self.text.setText(text)
        self.detail.setText(detail)
        if button and self.look.text() != button:
            self.look.setText(button)
        self.look.setVisible(bool(button))


class Hint(QtWidgets.QFrame):
    """The dashed line under the live plot that says what live cannot do, with the way out."""
    linkClicked = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("hint")
        self.setMinimumHeight(30)
        layout = hbox(self, 8, (10, 4, 10, 4))
        self.text = label("", 12.5, theme.MUTED)
        self.text.setMinimumWidth(0)
        self.text.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        self.link = button("", "link")
        layout.addWidget(self.text, 1)
        layout.addWidget(self.link)
        self.link.clicked.connect(self.linkClicked)

    def set(self, text, link="", enabled=True):
        self.text.setText(text)
        self.text.setToolTip(text)
        self.link.setText(link)
        self.link.setVisible(bool(link))
        self.link.setEnabled(enabled)


class BenchView(QtWidgets.QWidget):
    def __init__(self, state, decoder, hunt_settings, parent=None):
        super().__init__(parent)
        outer = vbox(self, 0)
        self.toolbar = Toolbar()
        outer.addWidget(self.toolbar)
        middle = hbox(None, 0)
        main = QtWidgets.QWidget()
        column = vbox(main, 8, (12, 10, 12, 10))
        self.plot = PlotBlock()
        column.addWidget(self.plot, 1)
        self.hint = Hint()
        column.addWidget(self.hint)
        self.history = HistoryBar()
        column.addWidget(self.history)
        self.results = ResultsPanel()
        column.addWidget(self.results)
        middle.addWidget(main, 1)
        self.settings = SettingsPanel(state, decoder, hunt_settings)
        self.settings.protocolShown.connect(self._protocol_shown)
        self._protocol_shown(decoder.protocol)
        middle.addWidget(self.settings)
        outer.addLayout(middle, 1)
        self.status = StatusLine()
        outer.addWidget(self.status)
        self.notice = OfflineNotice(self.plot.frame)
        self.notice.hide()
        self.plot.frame.installEventFilter(self)

    def _protocol_shown(self, protocol):
        """The decoder's protocol: the pages that are for DMX and RDM alone say so under another one."""
        self.results.set_protocol("" if protocol == "dmx" else protocols.NAMES[protocol])

    def eventFilter(self, watched, event):
        if watched is self.plot.frame and event.type() in (QtCore.QEvent.Resize, QtCore.QEvent.Show):
            self._place_notice()
        return super().eventFilter(watched, event)

    def _place_notice(self):
        host = self.plot.frame
        self.notice.setFixedWidth(min(420, max(200, int(host.width() * 0.86))))
        self.notice.adjustSize()
        self.notice.move((host.width() - self.notice.width()) // 2, (host.height() - self.notice.height()) // 2)

    def show_notice(self, on):
        self.notice.setVisible(on)
        if on:
            self._place_notice()
            self.notice.raise_()
