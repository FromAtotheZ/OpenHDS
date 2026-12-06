"""Small building blocks: labels, buttons, the check box, the switch, the filter chip, the search field."""
from PySide6 import QtCore, QtGui, QtWidgets

from .. import theme


def label(text="", px=14, colour=theme.TEXT, weight=400, mono=False, italic=False, parent=None):
    out = QtWidgets.QLabel(text, parent)
    out.setFont(theme.mono_font(px, weight, italic=italic) if mono else theme.ui_font(px, weight, italic=italic))
    out.setStyleSheet(f"color: {colour};")
    return out


def heading(text, parent=None):
    """An upper-case section title."""
    out = QtWidgets.QLabel(text.upper(), parent)
    out.setFont(theme.heading_font())
    out.setStyleSheet(f"color: {theme.TEXT};")
    return out


def set_colour(widget, colour):
    widget.setStyleSheet(f"color: {colour};")


def spin_box(lo, hi, value, suffix="", tip=""):
    """A whole number in a field that looks like the app's other fields (the style sheet of the
    application has no rule for spin boxes, so it carries its own)."""
    out = QtWidgets.QSpinBox()
    out.setRange(lo, hi)
    out.setValue(value)
    out.setSuffix(suffix)
    out.setToolTip(tip)
    out.setAccessibleName(tip)
    out.setFont(theme.mono_font(12.5))
    out.setStyleSheet(f"QSpinBox {{ border: 1px solid {theme.BORDER}; border-radius: 6px; background: {theme.INPUT}; "
                      f"color: {theme.TEXT}; padding: 0 4px 0 8px; min-height: 28px; "
                      f"selection-background-color: {theme.SELECT}; selection-color: {theme.BG}; }} "
                      f"QSpinBox:focus {{ border-color: {theme.SELECT}; }} "
                      f"QSpinBox:disabled {{ color: {theme.DISABLED}; border-color: {theme.BORDER_SOFT}; }}")
    return out


def button(text="", kind=None, icon=None, icon_size=14, tip=None, checkable=False):
    out = QtWidgets.QPushButton(text)
    if kind:
        out.setProperty("kind", kind)
    if icon:
        colour = theme.BG if kind == "primary" else theme.TEXT
        out.setIcon(theme.qicon(icon, icon_size, colour))
        out.setIconSize(QtCore.QSize(icon_size, icon_size))
    if tip:
        out.setToolTip(tip)
        out.setAccessibleName(tip)
    out.setCheckable(checkable)
    out.setCursor(QtCore.Qt.PointingHandCursor)
    out.setFocusPolicy(QtCore.Qt.TabFocus)
    return out


def set_button_icon(btn, name, size=14):
    colour = theme.BG if btn.property("kind") == "primary" else theme.TEXT
    btn.setIcon(theme.qicon(name, size, colour))


def restyle(widget):
    """Apply the style sheet again after a dynamic property changed."""
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def hbox(parent=None, spacing=8, margins=(0, 0, 0, 0)):
    layout = QtWidgets.QHBoxLayout(parent)
    layout.setSpacing(spacing)
    layout.setContentsMargins(*margins)
    return layout


def vbox(parent=None, spacing=8, margins=(0, 0, 0, 0)):
    layout = QtWidgets.QVBoxLayout(parent)
    layout.setSpacing(spacing)
    layout.setContentsMargins(*margins)
    return layout


def frame(name, parent=None):
    """A QFrame styled by its object name (see theme.stylesheet)."""
    out = QtWidgets.QFrame(parent)
    out.setObjectName(name)
    return out


class IconLabel(QtWidgets.QLabel):
    def __init__(self, name=None, size=14, colour=theme.TEXT, parent=None):
        super().__init__(parent)
        self._size = size
        self.setFixedSize(size, size)
        if name:
            self.set_icon(name, colour)

    def set_icon(self, name, colour=theme.TEXT):
        if name is None:
            self.clear()
        else:
            self.setPixmap(theme.icon(name, self._size, colour))


class Dot(QtWidgets.QWidget):
    """A small round lamp: filled, or a ring."""

    def __init__(self, size=9, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._fill, self._ring, self._width = theme.GREEN, theme.GREEN, 1.0

    def set(self, fill=None, ring=None, width=1.0):
        self._fill, self._ring, self._width = fill, ring or fill, width
        self.update()

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        inset = self._width / 2
        rect = QtCore.QRectF(self.rect()).adjusted(inset, inset, -inset, -inset)
        p.setPen(QtGui.QPen(QtGui.QColor(self._ring), self._width) if self._ring else QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(self._fill) if self._fill else QtCore.Qt.NoBrush)
        p.drawEllipse(rect)


class Check(QtWidgets.QAbstractButton):
    """A check box as the mockups draw it: a 15 px box, light when checked."""

    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setText(text)
        self.setFont(theme.ui_font(13))
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Fixed)

    def sizeHint(self):
        width = QtGui.QFontMetrics(self.font()).horizontalAdvance(self.text())
        return QtCore.QSize(15 + (8 + width if self.text() else 0), 24)

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        box = QtCore.QRectF(0.5, (self.height() - 15) / 2 + 0.5, 14, 14)
        on = self.isChecked()
        dim = not self.isEnabled()
        p.setPen(QtGui.QPen(QtGui.QColor(theme.SELECT if on else theme.BORDER), 1))
        p.setBrush(QtGui.QColor(theme.SELECT) if on else QtGui.QColor(theme.INPUT))
        p.drawRoundedRect(box, 2.5, 2.5)
        if on:
            p.setPen(QtGui.QPen(QtGui.QColor(theme.BG), 1.8, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
            x, y = box.x(), box.y()
            p.drawPolyline([QtCore.QPointF(x + 3.2, y + 7.4), QtCore.QPointF(x + 6, y + 10.2), QtCore.QPointF(x + 11, y + 4.2)])
        p.setPen(QtGui.QColor(theme.DISABLED if dim else theme.TEXT))
        p.setFont(self.font())
        p.drawText(QtCore.QRect(23, 0, self.width() - 23, self.height()), QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft,
                   self.text())


class Toggle(QtWidgets.QAbstractButton):
    """The channel switch. It shows what the scope says (`set_on`); a click only asks (`asked`)."""
    asked = QtCore.Signal(bool)                 # the state the user wants

    def __init__(self, tip="", parent=None):
        super().__init__(parent)
        self.setFixedSize(34, 18)
        self._on = False
        self._waiting = False
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self.clicked.connect(lambda: self.asked.emit(not self._on))

    def set_on(self, on, waiting=False):
        if (on, waiting) != (self._on, self._waiting):
            self._on, self._waiting = bool(on), waiting
            self.update()

    @property
    def on(self):
        return self._on

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        rect = QtCore.QRectF(0.5, 0.5, 33, 17)
        pen = QtGui.QPen(QtGui.QColor(theme.BORDER), 1, QtCore.Qt.DashLine if self._waiting else QtCore.Qt.SolidLine)
        p.setPen(pen)
        p.setBrush(QtGui.QColor(theme.SELECT if self._on else theme.BUTTON))
        p.drawRoundedRect(rect, 8.5, 8.5)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(theme.BG if self._on else theme.MUTED))
        p.drawEllipse(QtCore.QRectF(19 if self._on else 3, 3, 12, 12))


class Chip(QtWidgets.QPushButton):
    """A filter pill with a count: `Errors 7`."""

    def __init__(self, text, parent=None):
        super().__init__(parent)
        self._text = text
        self.setProperty("kind", "chip")
        self.setCheckable(True)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.set_count(None)

    def set_count(self, count):
        from .. import units
        self.setText(self._text if count is None else f"{self._text}  {units.thousands(count)}")


class CounterBox(QtWidgets.QFrame):
    """A small box with a name, a figure and a word beside it: `Errors  7`, `Bus time seen  3.2 %  2.4 s of 75 s`."""

    def __init__(self, name, parent=None):
        super().__init__(parent)
        self.setObjectName("box")
        layout = vbox(self, 0, (10, 4, 10, 4))
        layout.addWidget(label(name, 11.5, theme.MUTED))
        row = hbox(None, 8)
        self.value = label("–", 15, theme.TEXT, mono=True)
        self.extra = label("", 11.5, theme.MUTED, mono=True)
        self.extra.setMinimumWidth(0)
        row.addWidget(self.value)
        row.addWidget(self.extra, 1)
        layout.addLayout(row)

    def set(self, value, colour=theme.TEXT, extra=""):
        self.value.setText(value)
        self.value.setStyleSheet(f"color: {colour};")
        self.extra.setText(extra)


class SearchField(QtWidgets.QLineEdit):
    def __init__(self, placeholder, parent=None):
        super().__init__(parent)
        self.setPlaceholderText(placeholder)
        self.setAccessibleName(placeholder)
        self.setClearButtonEnabled(False)
        action = QtGui.QAction(self)
        action.setIcon(theme.qicon("search", 14, theme.MUTED))
        self.addAction(action, QtWidgets.QLineEdit.LeadingPosition)
        palette = self.palette()
        palette.setColor(QtGui.QPalette.PlaceholderText, QtGui.QColor(theme.MUTED))
        self.setPalette(palette)
