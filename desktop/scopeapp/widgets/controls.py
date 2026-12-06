"""The setting controls of the mockups: the segmented choice, the - value + stepper, the drop-down.

None of them keeps a value of its own. They show what they are told (`set_value` / `set_text`:
the value the scope reported, or the value on its way, drawn as waiting) and report what the user
asked for (`chosen` / `stepped`). So a control can never show a setting the scope did not confirm.
"""
from PySide6 import QtCore, QtGui, QtWidgets

from .. import theme
from .basic import hbox, restyle


class Segmented(QtWidgets.QFrame):
    """Two or three buttons in one frame; one of them is the current value."""
    chosen = QtCore.Signal(object)

    def __init__(self, options, height=30, px=13, pad=8, tip="", parent=None):
        super().__init__(parent)
        self.setObjectName("group")
        self.setFixedHeight(height)
        self.setAccessibleName(tip)
        self._value = None
        self._waiting = None
        self._px, self._pad = px, pad
        self._buttons = {}
        self._order = [value for value, _ in options]
        layout = hbox(self, 0, (1, 1, 1, 1))
        bold = QtGui.QFontMetrics(theme.ui_font(px, 600))
        for value, text in options:
            btn = QtWidgets.QPushButton(text)
            btn.setCursor(QtCore.Qt.PointingHandCursor)
            btn.setFocusPolicy(QtCore.Qt.TabFocus)
            btn.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
            btn.setMinimumWidth(bold.horizontalAdvance(text) + 2 * pad)
            btn.clicked.connect(lambda checked=False, v=value: self.chosen.emit(v))
            layout.addWidget(btn, 1)
            self._buttons[value] = btn
        self._paint()

    def _paint(self):
        """Each button carries its whole look for its state (current, asked for, neither)."""
        last = len(self._order) - 1
        enabled = self.isEnabled()
        for k, value in enumerate(self._order):
            current = value == self._value
            asked = self._waiting is not None and value == self._waiting and not current
            if current:
                ground, ink, weight = (theme.SELECT, theme.BG, 600) if enabled else (theme.ROW, theme.MUTED, 600)
            else:
                ground, weight = "transparent", 400
                ink = theme.DISABLED if not enabled else theme.TEXT if asked else theme.MUTED
            radius = "border-top-left-radius: 5px; border-bottom-left-radius: 5px;" if k == 0 else ""
            radius += "border-top-right-radius: 5px; border-bottom-right-radius: 5px;" if k == last else ""
            edge = f"border-left: 1px solid {theme.BORDER if enabled else theme.BORDER_SOFT};" if k else ""
            self._buttons[value].setStyleSheet(
                f"QPushButton {{ border: 0; border-radius: 0; {radius} {edge} background: {ground}; color: {ink}; "
                f"font-size: {self._px}px; font-weight: {weight}; font-style: {'italic' if asked else 'normal'}; "
                f"padding: 0 {self._pad}px; min-height: 0; }}")

    def set_value(self, value, waiting=None):
        """Show the value as the current one; waiting (optional) is a value that has been asked for."""
        if (value, waiting) == (self._value, self._waiting):
            return
        self._value, self._waiting = value, waiting
        self._paint()
        self.setProperty("waiting", "true" if waiting is not None and waiting != value else "false")
        restyle(self)

    @property
    def value(self):
        return self._value

    def button(self, value):
        return self._buttons[value]

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.EnabledChange:
            self.setProperty("off", "false" if self.isEnabled() else "true")
            restyle(self)
            self._paint()


class Stepper(QtWidgets.QFrame):
    """[-] value [+]. The value is text the owner sets; the buttons report a step of -1 or +1."""
    stepped = QtCore.Signal(int)

    def __init__(self, colour=theme.TEXT, tip="", height=30, button=30, min_value=0, parent=None):
        super().__init__(parent)
        self.setObjectName("group")
        self.setFixedHeight(height)
        self.setAccessibleName(tip)
        self._colour = colour
        self._state = None
        layout = hbox(self, 0, (1, 1, 1, 1))
        self.down = self._button("minus", f"{tip} down", button)
        self.up = self._button("plus", f"{tip} up", button)
        self.value = QtWidgets.QLabel("–")
        self.value.setAlignment(QtCore.Qt.AlignCenter)
        self.value.setMinimumWidth(min_value)
        self.value.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
        layout.addWidget(self.down)
        layout.addWidget(self.value, 1)
        layout.addWidget(self.up)
        self.down.clicked.connect(lambda: self.stepped.emit(-1))
        self.up.clicked.connect(lambda: self.stepped.emit(+1))
        self.set_text("–")

    def _button(self, name, tip, width):
        btn = QtWidgets.QPushButton()
        btn.setProperty("kind", "flat")
        btn.setFixedWidth(width)
        btn.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Expanding)
        btn.setIcon(theme.qicon(name, 13))
        btn.setIconSize(QtCore.QSize(13, 13))
        btn.setToolTip(tip)
        btn.setAccessibleName(tip)
        btn.setCursor(QtCore.Qt.PointingHandCursor)
        btn.setAutoRepeat(False)
        btn.setFocusPolicy(QtCore.Qt.TabFocus)
        return btn

    def set_text(self, text, waiting=False):
        state = (text, waiting, self.isEnabled())
        if state == self._state:
            return
        self._state = state
        self.value.setText(text)
        colour = theme.MUTED if waiting else self._colour
        self.value.setFont(theme.mono_font(13, italic=waiting))
        self.value.setStyleSheet(f"color: {colour}; border-left: 1px solid {theme.BORDER_SOFT}; "
                                 f"border-right: 1px solid {theme.BORDER_SOFT}; padding: 0 2px;")
        self.setProperty("waiting", "true" if waiting else "false")
        restyle(self)

    def text(self):
        return self.value.text()

    @property
    def waiting(self):
        return bool(self._state and self._state[1])


class Dropdown(QtWidgets.QPushButton):
    """A button that opens a list; shows the current value's text."""
    chosen = QtCore.Signal(object)

    def __init__(self, options, tip="", parent=None):
        super().__init__(parent)
        self.setProperty("kind", "menu")
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self._options = []
        self._value = None
        self._waiting = False
        self.set_options(options)
        self.clicked.connect(self._open)

    def set_options(self, options):
        """options: (value, text) or (value, text, enabled), or (value, text, enabled, list): an entry
        in a list of its own (a submenu by that name, in the order the lists first come)."""
        self._options = [(o[0], o[1], o[2] if len(o) > 2 else True) for o in options]
        self._groups = {o[0]: o[3] for o in options if len(o) > 3 and o[3]}

    def set_value(self, value, waiting=False):
        if (value, waiting) == (self._value, self._waiting) and self.text():
            return
        self._value, self._waiting = value, waiting
        text = next((t for v, t, _ in self._options if v == value), "–" if value is None else str(value))
        self.setText(text)
        self.setStyleSheet(f"QPushButton {{ font-style: {'italic' if waiting else 'normal'}; "
                           f"color: {theme.MUTED if waiting else theme.TEXT}; "
                           f"border-style: {'dashed' if waiting else 'solid'}; }}")
        self.update()

    @property
    def value(self):
        return self._value

    def _open(self):
        menu = QtWidgets.QMenu(self)
        menu.setMinimumWidth(self.width())
        lists = {}
        for value, text, enabled in self._options:
            group = self._groups.get(value)
            if group and group not in lists:
                lists[group] = menu.addMenu(group)
            action = (lists[group] if group else menu).addAction(text)
            action.setEnabled(enabled)
            action.setCheckable(True)
            action.setChecked(value == self._value)
            action.triggered.connect(lambda checked=False, v=value: self.chosen.emit(v))
        menu.exec(self.mapToGlobal(QtCore.QPoint(0, self.height() + 2)))

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QtGui.QPainter(self)
        colour = theme.DISABLED if not self.isEnabled() else theme.MUTED
        p.drawPixmap(self.width() - 20, (self.height() - 11) // 2, theme.icon("down", 11, colour))
