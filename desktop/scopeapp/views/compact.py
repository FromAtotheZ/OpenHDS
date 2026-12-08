"""Compact mode: the same window with the panels hidden - the scope's state, Run / Stop, the four
settings one reaches for most, the plot, and one line about the newest packet.
"""
from PySide6 import QtCore, QtWidgets

from .. import theme
from ..widgets.basic import Dot, IconLabel, button, frame, hbox, label, set_button_icon, vbox
from ..widgets.controls import Stepper
from .plotblock import PlotBlock

STEPPERS = (  # path, prefix, colour, tip
    (":HORizontal:SCALe", "", theme.TEXT, "Time per division"),
    (":CH1:SCALe", "1 ", theme.CH1, "Channel 1 volts per division"),
    (":CH2:SCALe", "2 ", theme.CH2, "Channel 2 volts per division"),
    (":TRIGger:EDGe:LEVel", "T ", theme.TRIGGER, "Trigger level"),
)
COMPACT_PARTS = (("controls", "Controls"), ("picture", "Picture"), ("packet", "Packet line"))   # what it can keep (Show)


class CompactView(QtWidgets.QWidget):
    runClicked = QtCore.Signal()
    backAsked = QtCore.Signal()

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        outer = vbox(self, 0)
        bar = frame("toolbar")
        top = hbox(bar, 6, (8, 8, 8, 8))
        pill = self.pill = QtWidgets.QFrame()
        pill.setFixedHeight(32)
        pill.setStyleSheet(f"QFrame {{ background: {theme.RAIL}; border: 1px solid {theme.LINE}; border-radius: 6px; }} "
                           f"QLabel {{ border: 0; }}")
        inner = hbox(pill, 6, (6, 0, 8, 0))
        self.dot = Dot(9)
        self.badge = QtWidgets.QLabel()
        self.badge.setFont(theme.mono_font(12.5, 600))
        self.badge.setFixedHeight(20)
        self.trigger = label("", 12.5, theme.GREEN, 600, mono=True)
        for w in (self.dot, self.badge, self.trigger):
            inner.addWidget(w)
        top.addWidget(pill)
        self.run = button("Run", "primary", "run")
        self.run.setStyleSheet("QPushButton { min-height: 30px; max-height: 30px; padding: 0 12px; }")
        self.run.clicked.connect(self.runClicked)
        top.addWidget(self.run)
        self.steppers = {}
        for path, prefix, colour, tip in STEPPERS:
            stepper = Stepper(colour, tip, height=32, button=24, min_value=58)
            stepper.stepped.connect(lambda direction, p=path: self.state.step(p, direction))
            top.addWidget(stepper)
            self.steppers[path] = (stepper, prefix)
        top.addStretch(1)
        self.parts_button = button("Show", "tiny", tip="What compact mode shows")      # (its menu: the window fills it in)
        self.parts_button.setStyleSheet("QPushButton { min-height: 30px; max-height: 30px; padding: 0 10px; }")
        self.parts_button.setMenu(QtWidgets.QMenu(self.parts_button))
        top.addWidget(self.parts_button)
        self.back = button("", icon="expand", tip="Back to the full window")
        self.back.setStyleSheet("QPushButton { min-height: 30px; max-height: 30px; padding: 0 8px; }")
        self.back.clicked.connect(self.backAsked)
        top.addWidget(self.back)
        outer.addWidget(bar)
        holder = self.holder = QtWidgets.QWidget()
        inside = vbox(holder, 0, (8, 8, 8, 8))
        self.plot = PlotBlock(with_lane=False, compact=True)
        inside.addWidget(self.plot)
        outer.addWidget(holder, 1)
        foot = self.foot = frame("statusbar")
        foot.setMinimumHeight(30)
        line = hbox(foot, 12, (10, 4, 10, 4))
        self.state_icon = IconLabel(None, 12)
        self.check = label("", 12, theme.GREEN, mono=True)
        self.kind = label("", 12, theme.RDM, mono=True)
        self.text = label("", 12, theme.TEXT, mono=True)
        self.text.setMinimumWidth(0)
        self.text.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        self.where = label("", 12, theme.MUTED, mono=True)
        first = hbox(None, 5)
        first.addWidget(self.state_icon)
        first.addWidget(self.check)
        line.addLayout(first)
        line.addWidget(self.kind)
        line.addWidget(self.text, 1)
        line.addWidget(self.where)
        outer.addWidget(foot)
        state.changed.connect(self.refresh)
        self.refresh()

    def set_parts(self, parts=None):
        """Which of COMPACT_PARTS show (all when None). Show and the way back stay whatever is chosen."""
        keep = set(parts) if parts else {key for key, _ in COMPACT_PARTS}
        for widget in (self.pill, self.run, *(stepper for stepper, _ in self.steppers.values())):
            widget.setVisible("controls" in keep)
        self.holder.setVisible("picture" in keep)
        self.foot.setVisible("packet" in keep)

    def refresh(self):
        for path, (stepper, prefix) in self.steppers.items():
            text, waiting = self.state.shown(path)
            stepper.set_text(prefix + text, waiting)

    def set_status(self, link_ok, badge, kind, trigger, trigger_colour, running):
        from .chrome import BADGES
        if link_ok:
            self.dot.set(theme.GREEN)
        else:
            self.dot.set(None, theme.RED if link_ok is False else theme.MUTED, 2.0)
        self.badge.setText(badge)
        self.badge.setStyleSheet(f"padding: 0 6px; border-radius: 4px; {BADGES[kind]}")
        self.trigger.setText(trigger)
        self.trigger.setStyleSheet(f"color: {trigger_colour}; border: 0;")
        self.run.setText("Stop" if running else "Run")
        set_button_icon(self.run, "stop" if running else "run")
        self.run.setEnabled(bool(link_ok))
        for stepper, _ in self.steppers.values():
            stepper.setEnabled(bool(link_ok))

    def set_summary(self, summary, where):
        """summary: rows.summary_line(...) or None; where: `capture 412 · 6.1 % of bus time`."""
        self.where.setText(where)
        if summary is None:
            self.state_icon.hide()
            self.check.setText("")
            self.kind.setText("")
            self.text.setText("")
            return
        state, kind, family, text, check = summary
        colour = theme.STATE_COLOURS[state]
        self.state_icon.show()
        self.state_icon.set_icon(state, colour)
        self.check.setText(check)
        self.check.setStyleSheet(f"color: {colour};")
        self.kind.setText(kind)
        self.kind.setStyleSheet(f"color: {theme.FAMILY_COLOURS[family]};")
        self.text.setText(text)

    def texts(self):
        return self.check.text(), self.kind.text(), self.text.text(), self.where.text()
