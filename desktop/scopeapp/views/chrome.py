"""The parts of the window around the Bench: the navigation rail with the scope's state, the
toolbar, and the status line at the bottom. They show what they are told and report clicks; they
know nothing about the scope.
"""
from PySide6 import QtCore, QtWidgets

from .. import theme
from ..widgets.basic import Dot, IconLabel, button, hbox, label, restyle, set_button_icon, vbox
from ..widgets.controls import Segmented

BADGES = {      # kind -> style of the big state word
    "go": f"background: {theme.GREEN}; color: {theme.GREEN_INK}; border: 1px solid {theme.GREEN};",
    "stop": f"background: {theme.SELECT}; color: {theme.BG}; border: 1px solid {theme.SELECT};",
    "off": f"background: transparent; color: {theme.MUTED}; border: 1px dashed {theme.BORDER};",
}


class StatusCard(QtWidgets.QFrame):
    """Always on show: is there a scope, what is it doing, did it trigger, how fast are we."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        layout = vbox(self, 6, (8, 8, 8, 8))
        row = hbox(None, 6)
        self.dot = Dot(9)
        self.link = label("", 12, theme.TEXT, 500)
        row.addWidget(self.dot)
        row.addWidget(self.link, 1)
        layout.addLayout(row)
        self.badge = QtWidgets.QLabel()
        self.badge.setFixedHeight(30)
        self.badge.setAlignment(QtCore.Qt.AlignCenter)
        self.badge.setFont(theme.mono_font(15, 600, 0.06))
        layout.addWidget(self.badge)
        self.trigger = label("", 14, theme.GREEN, 600, mono=True)
        layout.addWidget(self.trigger)
        self.detail = label("", 11.5, theme.MUTED)
        layout.addWidget(self.detail)
        self.set_status("No scope", None, "OFFLINE", "off", "No signal", theme.MUTED, "")

    def set_status(self, link, link_ok, badge, kind, trigger, trigger_colour, detail):
        """link_ok: True a green lamp, False a red ring, None a grey ring (still looking)."""
        self.link.setText(link)
        if link_ok:
            self.dot.set(theme.GREEN)
        else:
            self.dot.set(None, theme.RED if link_ok is False else theme.MUTED, 2.0)
        self.badge.setText(badge)
        self.badge.setStyleSheet(f"border-radius: 5px; {BADGES[kind]}")
        self.trigger.setText(trigger)
        self.trigger.setStyleSheet(f"color: {trigger_colour};")
        self.detail.setText(detail)

    def texts(self):
        return self.link.text(), self.badge.text(), self.trigger.text(), self.detail.text()


class NavRail(QtWidgets.QFrame):
    pageChosen = QtCore.Signal(str)
    compactAsked = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("rail")
        self.setFixedWidth(120)
        layout = vbox(self, 4, (8, 10, 9, 10))
        self.status = StatusCard()
        layout.addWidget(self.status)
        layout.addSpacing(4)
        self.buttons = {}
        for name, text, icon in (("bench", "Oscilloscope", None), ("remote", "Remote", None)):
            layout.addWidget(self._nav(name, text, icon))
        self.instruments = {}                   # the pages of the scope's two other instruments
        for name, text in (("meter", "Multimeter"), ("generator", "Generator")):
            layout.addWidget(self._nav(name, text, None, self.instruments))
        self.analysis = {}                      # measurements made with the scope's instruments: the Bode plot
        layout.addWidget(self._nav("bode", "Bode plot", None, self.analysis))
        self.display = {}                       # the scope's own screen: its colour themes
        layout.addWidget(self._nav("themes", "Themes", None, self.display))
        layout.addStretch(1)
        layout.addWidget(self._nav("device", "Device", "device"))
        self.compact = button("Compact", "nav", tip="Compact window: hide the panels")
        self.compact.setIcon(theme.qicon("compact", 14, theme.MUTED))
        self.compact.clicked.connect(self.compactAsked)
        layout.addWidget(self.compact)
        self.set_page("bench")

    def _nav(self, name, text, icon, group=None):
        btn = button(text, "nav", checkable=True)
        if icon:
            btn.setIcon(theme.qicon(icon, 14, theme.MUTED))
        btn.clicked.connect(lambda checked=False, n=name: self.pageChosen.emit(n))
        (self.buttons if group is None else group)[name] = btn
        return btn

    def set_page(self, name):
        for key, btn in (list(self.buttons.items()) + list(self.instruments.items()) + list(self.analysis.items())
                         + list(self.display.items())):
            btn.setChecked(key == name)


class Activity(QtWidgets.QFrame):
    """A toolbar group for something that runs: `Hunt  o  412 checked · 1 hit  [Stop]`."""
    clicked = QtCore.Signal()

    def __init__(self, name, icon, parent=None):
        super().__init__(parent)
        self.setObjectName("group")
        self.setFixedHeight(36)
        self.name = name
        layout = hbox(self, 8, (10, 0, 4, 0))
        self.icon = IconLabel(icon, 14)
        self._icon_name = icon
        self.title = label(name, 14, theme.TEXT, 600)
        self.dot = Dot(8)
        self.text = label("off", 12.5, theme.MUTED, mono=True)
        self.button = button("Start", "small", tip=f"Start {name.lower()}")
        self.button.clicked.connect(self.clicked)
        for w in (self.icon, self.title, self.dot, self.text, self.button):
            layout.addWidget(w)
        self.set_status("off", False, False)

    def set_status(self, text, lit, running):
        self.text.setText(text)
        self.text.setStyleSheet(f"color: {theme.TEXT if lit else theme.MUTED};")
        self.dot.set(theme.GREEN if lit else None, theme.GREEN if lit else theme.BORDER)
        self.button.setText("Stop" if running else "Start")
        self.button.setToolTip(f"{'Stop' if running else 'Start'} {self.name.lower()}")
        self.button.setAccessibleName(self.button.toolTip())

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.EnabledChange:
            off = not self.isEnabled()
            self.setProperty("off", "true" if off else "false")
            restyle(self)
            self.icon.set_icon(self._icon_name, theme.DISABLED if off else theme.TEXT)
            self.title.setStyleSheet(f"color: {theme.DISABLED if off else theme.TEXT};")
            if off:
                self.text.setStyleSheet(f"color: {theme.DISABLED};")
                self.dot.set(None, theme.BORDER_SOFT)


class Toolbar(QtWidgets.QFrame):
    runClicked = QtCore.Signal()
    singleClicked = QtCore.Signal()
    modeChosen = QtCore.Signal(str)             # live or loop
    huntClicked = QtCore.Signal()
    logClicked = QtCore.Signal()
    autosetClicked = QtCore.Signal()
    exportClicked = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("toolbar")
        layout = hbox(self, 8, (12, 8, 12, 8))
        self.run = button("Run", "primary", "run")
        self.run.setMinimumWidth(84)
        self.single = button("Single", tip="Take one capture and stop")
        self.mode = Segmented([("live", "Live"), ("loop", "Capture loop")], height=36, px=14, pad=12,
                              tip="What the plot shows")
        self.mode.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Fixed)
        self.hunt = Activity("Hunt", "hunt")
        self.log = Activity("Log", "log")
        self.autoset = button("Autoset", tip="Let the scope find V/div and timebase (asks first)")
        self.export = button("Export", icon="export")
        for w in (self.run, self.single, self.mode, self.hunt, self.log):
            layout.addWidget(w)
        layout.addStretch(1)
        layout.addWidget(self.autoset)
        layout.addWidget(self.export)
        self.run.clicked.connect(self.runClicked)
        self.single.clicked.connect(self.singleClicked)
        self.mode.chosen.connect(lambda value: self.modeChosen.emit(str(value)))
        self.hunt.clicked.connect(self.huntClicked)
        self.log.clicked.connect(self.logClicked)
        self.autoset.clicked.connect(self.autosetClicked)
        self.export.clicked.connect(self.exportClicked)
        self.set_running(False)
        self.mode.set_value("live")

    def set_running(self, running):
        self.run.setText("Stop" if running else "Run")
        set_button_icon(self.run, "stop" if running else "run")

    def set_scope(self, there):
        """Without a scope only Export stays (saved sessions still open)."""
        for w in (self.run, self.single, self.mode, self.hunt, self.log, self.autoset):
            w.setEnabled(there)


class StatusLine(QtWidgets.QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("statusbar")
        self.setMinimumHeight(28)
        layout = hbox(self, 18, (12, 4, 12, 4))
        self.link = label("", 12, theme.MUTED, mono=True)
        self.last = label("", 12, theme.MUTED, mono=True)
        self.held = label("", 12, theme.TEXT, mono=True)
        self.session = label("", 12, theme.MUTED, mono=True)
        for w in (self.link, self.last, self.held):
            layout.addWidget(w)
        layout.addStretch(1)
        layout.addWidget(self.session)
        self.held.hide()
        self.last.setMinimumWidth(0)

    def set_texts(self, link=None, last=None, session=None):
        for widget, text in ((self.link, link), (self.last, last), (self.session, session)):
            if text is not None and widget.text() != text:
                widget.setText(text)

    def set_held(self, text):
        """What a running activity has changed on the scope (empty: nothing)."""
        self.held.setText(text)
        self.held.setVisible(bool(text))

    def texts(self):
        return self.link.text(), self.last.text(), self.held.text() if not self.held.isHidden() else "", self.session.text()
