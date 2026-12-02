"""The dialogs of the mockups: a frame of the app's own - a header with the title and a close
button, a body, a footer for the buttons - and the thin progress bar they use.

    DialogShell   the frame. `body` and `foot` are layouts to fill; `set_title`, `set_closable`
    Bar           a progress bar: `set_fraction(0..1)`

The window has no frame from the system (the header is drawn here, as on the mockups), so the
header also moves it. Closing goes through `closeAsked` when a dialog wants a say; otherwise the
button and Esc close it.
"""
from PySide6 import QtCore, QtGui, QtWidgets

from .. import theme
from .basic import button, frame, hbox, label, vbox


class Bar(QtWidgets.QWidget):
    """A thin progress bar: a rounded outline, filled from the left."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(8)
        self.setMinimumWidth(40)
        self._fraction = 0.0

    def set_fraction(self, fraction):
        fraction = max(0.0, min(1.0, float(fraction)))
        if fraction != self._fraction:
            self._fraction = fraction
            self.update()

    @property
    def fraction(self):
        return self._fraction

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        rect = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QtGui.QPainterPath()
        path.addRoundedRect(rect, 4, 4)
        p.fillPath(path, QtGui.QColor(theme.INPUT))
        p.setClipPath(path)
        p.fillRect(QtCore.QRectF(rect.left(), rect.top(), rect.width() * self._fraction, rect.height()),
                   QtGui.QColor(theme.SELECT))
        p.setClipping(False)
        p.setPen(QtGui.QPen(QtGui.QColor(theme.BORDER), 1))
        p.drawPath(path)


class DialogShell(QtWidgets.QDialog):
    closeAsked = QtCore.Signal()

    def __init__(self, title, size, parent=None):
        super().__init__(parent)
        self.setWindowFlags(QtCore.Qt.Dialog | QtCore.Qt.FramelessWindowHint)
        self.setWindowTitle(title)
        self.setModal(True)
        self.resize(*size)
        self.setMinimumSize(*size)
        outer = vbox(self, 0)
        self.panel = frame("dialog")
        outer.addWidget(self.panel)
        column = vbox(self.panel, 0, (1, 1, 1, 1))
        self.head = frame("dialoghead")
        self.head.setFixedHeight(44)
        row = hbox(self.head, 10, (16, 0, 6, 0))
        self.title = label(title, 15, theme.TEXT, 600)
        row.addWidget(self.title, 1)
        self.close_button = button("", "closex", tip="Close")
        self.close_button.setIcon(theme.qicon("close", 15, theme.MUTED, theme.BORDER_SOFT))
        self.close_button.setIconSize(QtCore.QSize(15, 15))
        self.close_button.clicked.connect(self._ask_close)
        row.addWidget(self.close_button)
        column.addWidget(self.head)
        middle = QtWidgets.QWidget()
        self.body = vbox(middle, 14, (16, 16, 16, 16))
        column.addWidget(middle, 1)
        self.footer = frame("dialogfoot")
        self.foot = hbox(self.footer, 8, (16, 12, 16, 12))
        column.addWidget(self.footer)
        self._closable = True
        self._drag = None
        self.head.installEventFilter(self)

    def set_title(self, text):
        self.title.setText(text)
        self.setWindowTitle(text)

    def set_closable(self, on):
        """While something runs that must not be left alone, the dialog cannot be closed."""
        self._closable = on
        self.close_button.setEnabled(on)

    @property
    def closable(self):
        return self._closable

    def _ask_close(self):
        self.reject()

    def reject(self):                                   # the close button, Esc, close(): all end here
        if self._closable:
            self.closeAsked.emit()
            super().reject()

    def closeEvent(self, event):
        if self._closable:
            super().closeEvent(event)                   # which calls reject()
        else:
            event.ignore()

    def eventFilter(self, watched, event):
        """The header moves the window."""
        if watched is self.head:
            kind = event.type()
            if kind == QtCore.QEvent.MouseButtonPress and event.button() == QtCore.Qt.LeftButton:
                self._drag = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            elif kind == QtCore.QEvent.MouseMove and self._drag is not None:
                self.move(event.globalPosition().toPoint() - self._drag)
            elif kind == QtCore.QEvent.MouseButtonRelease:
                self._drag = None
        return super().eventFilter(watched, event)
