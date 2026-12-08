"""The Remote screen: the scope's own screen as a picture at twice its size, and its keys, laid out
as on the mockup - soft keys under the labels they act on, the key block and the arrows beside
the picture, the list of keys that were sent.

The view shows what the controller (scopeapp.remote.Remote) holds and reports clicks; `show_state`
is the one way in.
"""
from PySide6 import QtCore, QtGui, QtWidgets

from .. import keys, theme
from ..widgets.basic import Check, IconLabel, button, frame, hbox, heading, label, vbox
from ..widgets.dialog import Bar
from .chrome import StatusLine

SCALE = 2                                           # the picture is shown at exactly twice its size
SHOWN_KEYS = 6
ARROWS = {"Up": ("up", 0, 1), "Left": ("left", 1, 0), "Down": ("down", 1, 1), "Right": ("right", 1, 2)}
SHORTCUTS = {QtCore.Qt.Key_F1: 1, QtCore.Qt.Key_F2: 2, QtCore.Qt.Key_F3: 3, QtCore.Qt.Key_F4: 4,
             QtCore.Qt.Key_Escape: 8, QtCore.Qt.Key_Space: 18}


def count_keys(n):
    return "1 key was" if n == 1 else f"{n} keys were"


class ScreenView(QtWidgets.QWidget):
    """The scope's screen. While a new picture is on its way the old one is dimmed, framed with
    dashes and tagged with its time."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(320 * SCALE + 2, 240 * SCALE + 2)
        self._image, self._old, self._tag, self._message = None, False, "", ""

    def set_picture(self, image, old=False, tag="", message=""):
        self._image, self._old, self._tag, self._message = image, old, tag, message
        self.update()

    def state(self):
        return self._image is not None, self._old, self._tag, self._message

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        inner = self.rect().adjusted(1, 1, -1, -1)
        p.fillRect(self.rect(), QtGui.QColor("#000000"))
        if self._image is not None:
            p.setOpacity(0.55 if self._old else 1.0)
            p.drawImage(inner, self._image)                 # nearest neighbour: every pixel becomes four
            p.setOpacity(1.0)
        else:
            p.setPen(QtGui.QColor(theme.MUTED))
            p.setFont(theme.ui_font(13))
            p.drawText(inner.adjusted(40, 0, -40, 0), QtCore.Qt.AlignCenter | QtCore.Qt.TextWordWrap, self._message)
        pen = QtGui.QPen(QtGui.QColor(theme.BORDER if self._old else theme.LINE), 1,
                         QtCore.Qt.DashLine if self._old else QtCore.Qt.SolidLine)
        p.setPen(pen)
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        if self._tag and self._image is not None:
            p.setFont(theme.mono_font(12))
            width = QtGui.QFontMetrics(p.font()).horizontalAdvance(self._tag) + 16
            box = QtCore.QRect(9, self.height() - 44 - 20, width, 20)
            p.fillRect(box, QtGui.QColor(theme.PANEL))
            p.setPen(QtGui.QColor(theme.BORDER))
            p.drawRect(box.adjusted(0, 0, -1, -1))
            p.setPen(QtGui.QColor(theme.TEXT))
            p.drawText(box, QtCore.Qt.AlignCenter, self._tag)


class _SentList(QtWidgets.QWidget):
    """The last keys: time, key, what became of it."""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = vbox(self, 0)
        self.rows = []
        for _ in range(SHOWN_KEYS):
            row = frame("factrow")
            line = hbox(row, 10, (0, 1, 0, 1))
            cells = (label("", 12.5, theme.MUTED, mono=True), label("", 12.5, theme.TEXT, mono=True),
                     label("", 12.5, theme.MUTED, mono=True))
            cells[1].setFixedWidth(74)
            cells[2].setMinimumWidth(0)
            cells[2].setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
            line.addWidget(cells[0])
            line.addWidget(cells[1])
            line.addWidget(cells[2], 1)
            layout.addWidget(row)
            self.rows.append((row, cells))
        self.empty = label("No key sent yet.", 12.5, theme.MUTED)
        layout.addWidget(self.empty)

    def set_keys(self, records):
        shown = list(records)[:SHOWN_KEYS]
        self.empty.setVisible(not shown)
        for k, (row, cells) in enumerate(self.rows):
            row.setVisible(k < len(shown))
            if k < len(shown):
                r = shown[k]
                colour = theme.RED if r.state == "failed" else theme.TEXT if r.state in ("waiting", "fresh") else theme.MUTED
                cells[0].setText(r.time.strftime("%H:%M:%S.%f")[:-5])
                cells[1].setText(r.name)
                cells[2].setText(r.text)
                cells[2].setToolTip(r.text)
                cells[2].setStyleSheet(f"color: {colour};")

    def texts(self):
        return [(cells[1].text(), cells[2].text()) for row, cells in self.rows if not row.isHidden()]


class RemoteView(QtWidgets.QWidget):
    refreshAsked = QtCore.Signal()
    autoRefreshChanged = QtCore.Signal(bool)
    saveAsked = QtCore.Signal()
    keyAsked = QtCore.Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        outer = vbox(self, 0)
        outer.addWidget(self._toolbar())
        body = QtWidgets.QWidget()
        row = hbox(body, 24, (16, 16, 16, 16))
        row.addLayout(self._left())
        row.addLayout(self._right(), 100)           # up to its 400 px; what is left over stays empty
        row.addStretch(1)
        outer.addWidget(body, 1)
        self.status = StatusLine()
        outer.addWidget(self.status)

    def set_compact(self, on, parts=None):
        """Compact mode of the window: the scope's screen with its F keys; the key panel goes (nothing to pick)."""
        self.keys_holder.setVisible(not on)

    # ---- building ----

    def _toolbar(self):
        bar = frame("toolbar")
        layout = hbox(bar, 8, (12, 8, 12, 8))
        self.refresh = button("Refresh now", icon="refresh", tip="Read the scope's screen again")
        self.auto = Check("Refresh after each key")
        self.auto.setChecked(True)
        box = frame("group")
        box.setFixedHeight(36)
        inner = hbox(box, 0, (12, 0, 12, 0))
        inner.addWidget(self.auto)
        self.save = button("Save scope screen", icon="picture", tip="Save the picture on show as a PNG file")
        self.pace = label("", 12.5, theme.MUTED, mono=True)
        for w in (self.refresh, box, self.save):
            layout.addWidget(w)
        layout.addStretch(1)
        layout.addWidget(self.pace)
        self.refresh.clicked.connect(self.refreshAsked)
        self.save.clicked.connect(self.saveAsked)
        self.auto.toggled.connect(self.autoRefreshChanged)
        return bar

    def _left(self):
        column = vbox(None, 8)
        self.box = frame("statusbox")
        self.box.setFixedWidth(320 * SCALE + 2)
        inner = vbox(self.box, 6, (12, 8, 12, 8))
        top = hbox(None, 12)
        self.headline = label("", 14, theme.TEXT, 600)
        self.bar = Bar()
        self.figures = label("", 12.5, theme.TEXT, mono=True)
        top.addWidget(self.headline)
        top.addWidget(self.bar, 1)
        top.addWidget(self.figures)
        inner.addLayout(top)
        self.detail = label("", 12.5, theme.MUTED)
        self.detail.setWordWrap(True)
        inner.addWidget(self.detail)
        column.addWidget(self.box)
        self.screen_view = ScreenView()
        column.addWidget(self.screen_view)
        soft = hbox(None, 8)
        self.key_buttons = {}
        for key in keys.group("soft"):
            soft.addWidget(self._key(key, "softkey"), 1)
        column.addLayout(soft)
        note = label("F1 to F4 sit under the labels they act on. A key pressed while a picture is being read goes out "
                     "when the picture is in; the next picture follows 0.3 s after the last key. The picture is shown "
                     "at exactly twice its size.", 12.5, theme.MUTED)
        note.setWordWrap(True)
        note.setFixedWidth(320 * SCALE + 2)
        column.addWidget(note)
        column.addStretch(1)
        return column

    def _right(self):
        column = vbox(None, 12)
        holder = self.keys_holder = QtWidgets.QWidget()
        holder.setMaximumWidth(400)
        holder.setMinimumWidth(260)
        inner = vbox(holder, 8)
        inner.addWidget(heading("Keys"))
        grid = QtWidgets.QGridLayout()
        grid.setSpacing(8)
        grid.setContentsMargins(0, 0, 0, 0)
        for k, key in enumerate(keys.group("menu")):
            grid.addWidget(self._key(key), k // 4, k % 4)
        inner.addLayout(grid)
        inner.addWidget(self._key(keys.BY_NAME["Run / Stop"]))
        self.rules = self._note("Mode and Auto ask before they are sent. " + keys.NOT_OFFERED, "lock")
        inner.addLayout(self.rules)
        inner.addSpacing(4)
        arrows = hbox(None, 12)
        pad = QtWidgets.QGridLayout()
        pad.setSpacing(6)
        pad.setContentsMargins(0, 0, 0, 0)
        for key in keys.group("arrow"):
            icon, r, c = ARROWS[key.name]
            btn = self._key(key, "arrowkey", icon)
            pad.addWidget(btn, r, c)
        arrows.addLayout(pad)
        arrow_note = label("One press is one step of whatever the menu on the scope's screen has in focus.", 12, theme.MUTED)
        arrow_note.setWordWrap(True)
        arrows.addWidget(arrow_note, 1)
        inner.addLayout(arrows)
        inner.addSpacing(4)
        inner.addWidget(heading("Sent keys"))
        self.sent = _SentList()
        inner.addWidget(self.sent)
        self.unavailable = label("", 12.5, theme.TEXT)
        self.unavailable.setWordWrap(True)
        inner.addWidget(self.unavailable)
        hint = label("On the keyboard, while this view has the focus: F1 to F4, Esc for Back, Space for Run / Stop.",
                     12, theme.MUTED)
        hint.setWordWrap(True)
        inner.addWidget(hint)
        inner.addStretch(1)
        column.addWidget(holder)
        return column

    def _note(self, text, icon):
        row = hbox(None, 6)
        mark = IconLabel(icon, 13, theme.MUTED)
        row.addWidget(mark, 0, QtCore.Qt.AlignTop)
        words = label(text, 12, theme.MUTED)
        words.setWordWrap(True)
        row.addWidget(words, 1)
        return row

    def _key(self, key, kind="key", icon=None):
        tip = f"{key.name}: {key.what}" + (" (asks first)" if keys.asks_first(key.number) else "")
        btn = button("" if icon else key.name, kind, tip=tip)
        if icon:
            btn.setIcon(theme.qicon(icon, 14))
            btn.setIconSize(QtCore.QSize(14, 14))
        btn.setFocusPolicy(QtCore.Qt.NoFocus)                # the view keeps the focus, for its keyboard keys
        btn.clicked.connect(lambda checked=False, n=key.number: self.keyAsked.emit(n))
        self.key_buttons[key.number] = btn
        return btn

    # ---- showing ----

    def show_state(self, remote, link_text="", note=""):
        """Lay out what the controller holds. link_text: the left of the status line; note: a
        sentence from the app for the right of it."""
        no_picture, no_keys = remote.why_no_picture(), remote.why_no_keys()
        stamp = f"{remote.picture_time:%H:%M:%S}" if remote.picture_time else ""
        since = remote.keys_since_picture
        if remote.reading:
            fraction, elapsed, expected = remote.progress()
            self.headline.setText("Reading the new screen")
            self.bar.set_fraction(fraction)
            self.figures.setText(f"{fraction * 100:.0f} % · {elapsed:.1f} of about {expected:.1f} s")
            if remote.picture is None:
                detail = "The first picture is on its way."
            else:
                detail = f"The picture below is from {stamp}."
                if since:
                    detail += f" {count_keys(since).capitalize()} sent after it was taken."
        else:
            if remote.picture is None:
                self.headline.setText("No picture yet")
                detail = remote.problem or no_picture or "Refresh now reads the scope's screen."
            else:
                self.headline.setText(f"The scope's screen at {stamp}")
                detail = remote.problem or (f"{count_keys(since).capitalize()} sent after it was taken: it does not "
                                            f"show them." if since else
                                            "A picture, not a live view: it shows the scope as it was then.")
            self.figures.setText("")
        self.bar.setVisible(remote.reading)
        self.detail.setText(detail)
        self.screen_view.set_picture(remote.picture, old=remote.reading and remote.picture is not None,
                                tag=f"old · {stamp}" if remote.reading and stamp else "",
                                message=no_picture or "No picture yet.")
        self.refresh.setEnabled(not remote.reading and not no_picture)
        self.save.setEnabled(remote.picture is not None)
        if self.auto.isChecked() != remote.auto_refresh:
            self.auto.blockSignals(True)
            self.auto.setChecked(remote.auto_refresh)
            self.auto.blockSignals(False)
        for btn in self.key_buttons.values():
            btn.setEnabled(not no_keys)
        self.unavailable.setText(no_keys)
        self.unavailable.setVisible(bool(no_keys))
        self.sent.set_keys(remote.sent)
        expected = remote.last_seconds or remote.progress()[2]
        self.pace.setText(f"one picture takes about {expected:.1f} s")
        self.status.set_texts(link_text, remote.last_key, note)

    def keyPressEvent(self, event):
        number = SHORTCUTS.get(event.key())
        if number is not None and not event.isAutoRepeat() and self.key_buttons[number].isEnabled():
            self.keyAsked.emit(number)
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        self.setFocus()
        super().mousePressEvent(event)
