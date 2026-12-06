"""The firmware update dialog in its four states, as on the mockups: before installing, installing,
installed, not confirmed. It shows what scopeapp.updater.Updater holds (`show_state`) and reports
clicks; it decides nothing.
"""
import time

from PySide6 import QtCore, QtGui, QtWidgets

from .. import builds, theme, updater as up
from ..widgets.basic import Check, IconLabel, button, frame, hbox, heading, label, vbox
from ..widgets.dialog import Bar, DialogShell

SIZE = (640, 600)
TITLES = {"before": "Firmware update", "running": "Firmware update: installing", "done": "Firmware update: installed",
          "failed": "Firmware update: not confirmed"}
LOCKED = ("Leave the USB cable in and the scope switched on. Oscilloscope, Remote and the other controls are locked until "
          "this ends, and the scope shows as a drive, not as a scope, until it restarts.")


def size_text(n):
    return f"{n / 1000:.0f} kB" if n < 10 ** 6 else f"{n / 10 ** 6:.1f} MB"


def short_path(path, room=38):
    """The end of a long path, which is the part that tells packages apart."""
    return path if len(path) <= room else "…" + path[-(room - 1):]


class StepMark(QtWidgets.QWidget):
    """The round mark in front of a step: to do, doing, done, failed."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(20, 20)
        self.state = "todo"

    def set_state(self, state):
        if state != self.state:
            self.state = state
            self.update()

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        colour = {"todo": theme.BORDER, "doing": theme.TEXT, "done": theme.GREEN, "failed": theme.RED}[self.state]
        pen = QtGui.QPen(QtGui.QColor(colour), 1, QtCore.Qt.DashLine if self.state == "todo" else QtCore.Qt.SolidLine)
        p.setPen(pen)
        p.drawEllipse(QtCore.QRectF(0.5, 0.5, 19, 19))
        icon = {"doing": "busy", "done": "ok", "failed": "bad"}.get(self.state)
        if icon:
            p.drawPixmap(4, 4, theme.icon(icon, 12, colour))


class _Card(QtWidgets.QFrame):
    """`On the scope now / 28853997 / 30 Nov 2026`."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("box")
        layout = vbox(self, 0, (12, 8, 12, 8))
        self.caption = label("", 12, theme.MUTED)
        self.number = label("–", 17, theme.TEXT, mono=True)
        self.sub = label("", 12, theme.MUTED, mono=True)
        for w in (self.caption, self.number, self.sub):
            layout.addWidget(w)

    def set(self, caption, number, sub):
        self.caption.setText(caption)
        self.number.setText(number)
        self.sub.setText(sub)

    def texts(self):
        return self.caption.text(), self.number.text(), self.sub.text()


class UpdateDialog(DialogShell):
    chooseAsked = QtCore.Signal()
    installAsked = QtCore.Signal()
    lookAsked = QtCore.Signal()
    logAsked = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(TITLES["before"], SIZE, parent)
        self.state = "before"
        self._can_start = False
        self._build_result()
        self._build_cards()
        self._build_file()
        self._build_steps()
        self._build_boxes()
        self.body.addStretch(1)
        self._build_foot()

    # ---- building ----

    def _build_result(self):
        self.result_box = frame("donebox")
        row = hbox(self.result_box, 12, (14, 12, 14, 12))
        self.result_icon = IconLabel(None, 30)
        row.addWidget(self.result_icon, 0, QtCore.Qt.AlignTop)
        column = vbox(None, 2)
        self.headline = label("", 18, theme.TEXT, 600)
        self.headline.setWordWrap(True)
        self.detail = label("", 13, theme.TEXT)
        self.detail.setWordWrap(True)
        column.addWidget(self.headline)
        column.addWidget(self.detail)
        row.addLayout(column, 1)
        self.body.addWidget(self.result_box)

    def _build_cards(self):
        row = hbox(None, 10)
        self.scope_card, self.package_card = _Card(), _Card()
        row.addWidget(self.scope_card, 1)
        row.addWidget(IconLabel("arrow", 18, theme.MUTED))
        row.addWidget(self.package_card, 1)
        self.body.addLayout(row)

    def _build_file(self):
        self.file_row = QtWidgets.QWidget()
        row = hbox(self.file_row, 8)
        box = frame("filebox")
        box.setFixedHeight(32)
        inner = hbox(box, 0, (10, 0, 10, 0))
        self.file = label("", 13, theme.TEXT, mono=True)
        self.file.setMinimumWidth(0)
        self.file.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        inner.addWidget(self.file, 1)
        self.choose = button("Choose file", icon="folder", tip="Choose the package file to install")
        self.choose.setStyleSheet("QPushButton { min-height: 30px; max-height: 30px; }")
        row.addWidget(box, 1)
        row.addWidget(self.choose)
        self.body.addWidget(self.file_row)
        self.choose.clicked.connect(self.chooseAsked)

    def _build_steps(self):
        column = vbox(None, 7)
        self.steps = {}
        for key, title in up.TITLES.items():
            row = hbox(None, 10)
            mark = StepMark()
            name = label(title, 14, theme.MUTED)
            note = label("", 12.5, theme.MUTED, mono=True)
            row.addWidget(mark)
            row.addWidget(name, 1)
            row.addWidget(note)
            column.addLayout(row)
            self.steps[key] = (mark, name, note)
            if key == up.COPY:
                self.copy_bar = Bar()
                holder = hbox(None, 0, (30, 0, 0, 0))
                holder.addWidget(self.copy_bar)
                column.addLayout(holder)
        self.body.addLayout(column)

    def _build_boxes(self):
        self.warn = frame("warnbox")
        row = hbox(self.warn, 10, (12, 10, 12, 10))
        row.addWidget(IconLabel("warn", 15, theme.RED), 0, QtCore.Qt.AlignTop)
        self.warn_text = label(up.WARNING, 13, theme.RED_INK)
        self.warn_text.setWordWrap(True)
        row.addWidget(self.warn_text, 1)
        self.body.addWidget(self.warn)
        self.info = frame("statusbox")
        row = hbox(self.info, 10, (12, 10, 12, 10))
        row.addWidget(IconLabel("lock", 15, theme.TEXT), 0, QtCore.Qt.AlignTop)
        info_text = label(LOCKED, 13, theme.TEXT)
        info_text.setWordWrap(True)
        row.addWidget(info_text, 1)
        self.body.addWidget(self.info)
        self.confirm = Check("")
        self.body.addWidget(self.confirm)
        self.problem = label("", 13, theme.TEXT)
        self.problem.setWordWrap(True)
        self.body.addWidget(self.problem)
        self.times = label("", 12.5, theme.MUTED, mono=True)
        self.body.addWidget(self.times)
        self.advice_box = QtWidgets.QWidget()
        column = vbox(self.advice_box, 4)
        column.addWidget(heading("What to try, in this order"))
        self.advice = label("", 13, theme.TEXT)
        self.advice.setWordWrap(True)
        self.advice.setTextFormat(QtCore.Qt.PlainText)
        column.addWidget(self.advice)
        self.body.addWidget(self.advice_box)
        self.confirm.toggled.connect(lambda on: self._enable_install())

    def _build_foot(self):
        self.foot_text = label("", 12.5, theme.MUTED)
        self.foot_text.setWordWrap(True)
        self.foot.addWidget(self.foot_text, 1)
        self.log_button = button("Open the log", tip="Open the log of this update")
        self.cancel = button("Cancel")
        self.install = button("Install", "primary")
        self.close_done = button("Close", "primary")
        self.look = button("Look again now", "primary", "refresh")
        for w in (self.log_button, self.cancel, self.install, self.close_done, self.look):
            self.foot.addWidget(w)
        self.cancel.clicked.connect(self.close)
        self.close_done.clicked.connect(self.close)
        self.install.clicked.connect(self.installAsked)
        self.look.clicked.connect(self.lookAsked)
        self.log_button.clicked.connect(self.logAsked)

    # ---- showing ----

    def _enable_install(self):
        self.install.setEnabled(self.state == "before" and self._can_start and self.confirm.isChecked())

    def show_state(self, updater, why_not=""):
        """Lay out the Updater's state. why_not: why Install is not possible now ("" when it is)."""
        outcome = updater.outcome
        if updater.phase == "idle":
            state = "before"
        elif updater.phase == "running":
            state = "running"
        else:
            state = "done" if outcome is not None and outcome.confirmed else "failed"
        self.state = state
        self.set_title(TITLES[state])
        self.set_closable(state != "running")
        package = updater.package
        timing = updater.timing
        # the two cards
        running = updater.old.build if updater.old is not None else updater.running_build
        if state == "done":
            self.scope_card.set("On the scope now", str(outcome.build) if outcome.build is not None else "no patch build",
                                builds.day(outcome.build))
        elif state == "failed":
            known = outcome.build if outcome is not None else running
            before = updater.new is None
            self.scope_card.set("Last read from the scope" if before else "On the scope now",
                                str(known) if known is not None else "–",
                                " · ".join(x for x in (builds.day(known), "before the update" if before else "") if x))
        else:
            self.scope_card.set("On the scope now", str(running) if running is not None else "no patch build",
                                builds.day(running))
        if package is None:
            self.package_card.set("Package", "–", "none chosen")
        else:
            word = "installed" if state == "done" else updater.comparison()
            self.package_card.set("Package", str(package.build) if package.build is not None else "no patch build",
                                  " · ".join(x for x in (builds.day(package.build), word) if x))
        # the file
        self.file_row.setVisible(state == "before")
        if package is not None:
            m = package.modified
            self.file.setText(f"{short_path(package.path)} · {size_text(package.size)} · {m.day} "
                              f"{builds.MONTHS[m.month - 1]} {m:%H:%M}" + (" · with FPGA image" if package.has_fpga else ""))
            self.file.setToolTip(package.path)
        else:
            self.file.setText(updater.package_problem or "No package chosen")
            self.file.setToolTip(self.file.text())
        # the steps
        expected = {up.CHECK: f"expected {timing.expected[up.CHECK]:.1f} s", up.ARM: f"about {timing.expected[up.ARM]:.0f} s",
                    up.COPY: f"about {timing.expected[up.COPY]:.0f} s",
                    up.RESTART: f"{timing.delay} s after it was asked, then about {timing.expected[up.RESTART]:.0f} s",
                    up.CONFIRM: ""}
        for step in updater.steps:
            mark, name, note = self.steps[step.key]
            mark.set_state(step.state)
            bold = step.state in ("doing", "failed")
            name.setFont(theme.ui_font(14, 600 if bold else 400))
            name.setStyleSheet(f"color: {theme.MUTED if step.state == 'todo' else theme.TEXT};")
            text = step.note
            if step.state == "todo" and not text:
                text = expected[step.key]
            elif step.state == "doing" and step.key == up.COPY and step.started is not None:
                text = f"{(time.perf_counter() - step.started) * timing.speed:.1f} of about {timing.expected[up.COPY]:.0f} s"
            note.setText(text)
            note.setStyleSheet(f"color: {theme.RED if step.state == 'failed' else theme.MUTED};")
        copy = updater.step(up.COPY)
        self.copy_bar.setVisible(copy.state == "doing")
        self.copy_bar.set_fraction(copy.fraction or 0.0)
        # the boxes
        self.result_box.setVisible(state in ("done", "failed"))
        if outcome is not None:
            good = outcome.confirmed
            self.result_box.setObjectName("donebox" if good else "failbox")
            self.result_box.setStyleSheet("")                       # the object name changed: style it again
            self.result_box.style().unpolish(self.result_box)
            self.result_box.style().polish(self.result_box)
            self.result_icon.setPixmap(self._ring("ok" if good else "bad", theme.GREEN if good else theme.RED))
            self.headline.setText(outcome.headline)
            self.detail.setText(outcome.detail)
        self.warn.setVisible(state == "before")
        self.info.setVisible(state == "running")
        self.confirm.setVisible(state == "before")
        if package is not None:
            build = f"build {package.build}" if package.build is not None else "this package"
            text = f"I have read this and want to install {build}"
            if self.confirm.text() != text:
                self.confirm.setText(text)
                self.confirm.setChecked(False)                  # another package: agree again
                self.confirm.updateGeometry()
        self.confirm.setEnabled(package is not None)
        self._can_start = not why_not
        self.problem.setText(why_not)
        self.problem.setVisible(state == "before" and bool(why_not))
        advice = outcome.advice if outcome is not None else ()
        self.advice_box.setVisible(state == "failed" and bool(advice))
        self.advice.setText("\n".join(f"{k + 1}. {line}" for k, line in enumerate(advice)))
        # times and the foot
        total = timing.delay + timing.expected[up.RESTART] + timing.settle
        if state == "running":
            left = updater.remaining()
            self.times.setText(f"{updater.elapsed():.1f} s so far" + (f" · about {left:.0f} s to go" if left is not None else ""))
        elif state == "done":
            self.times.setText(f"{updater.elapsed():.1f} s in all · the install reset the scope's settings")
        elif state == "failed" and updater.started is not None:
            self.times.setText(f"{updater.elapsed():.1f} s so far" if updater.looking else f"{updater.elapsed():.1f} s in all")
        self.times.setVisible(state != "before")
        if state == "before":
            self.foot_text.setText(f"About {total:.0f} s in all: the scope restarts {timing.delay} s after it is asked, "
                                   f"whatever the copy takes. The rest of the app is locked meanwhile.")
        elif state == "failed" and updater.looking and updater.last_look is not None:
            ago = (time.perf_counter() - updater.last_look) * timing.speed
            self.foot_text.setText(f"still looking · last try {ago:.0f} s ago")
        else:
            self.foot_text.setText("")
        self.cancel.setVisible(state != "done")
        self.cancel.setText("Cancel" if state == "before" else "Close")
        self.cancel.setEnabled(state != "running")
        self.install.setVisible(state == "before")
        self.close_done.setVisible(state == "done")
        self.look.setVisible(state == "failed" and updater.looking)
        self.log_button.setVisible(state in ("done", "failed") and bool(updater.log_path))
        self._enable_install()

    @staticmethod
    def _ring(icon, colour):
        """The big round mark of the result box."""
        ratio = 2
        pixmap = QtGui.QPixmap(30 * ratio, 30 * ratio)
        pixmap.fill(QtCore.Qt.transparent)
        p = QtGui.QPainter(pixmap)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.scale(ratio, ratio)
        p.setPen(QtGui.QPen(QtGui.QColor(colour), 2))
        p.drawEllipse(QtCore.QRectF(1, 1, 28, 28))
        p.drawPixmap(7, 7, theme.icon(icon, 16, colour))
        p.end()
        pixmap.setDevicePixelRatio(ratio)
        return pixmap
