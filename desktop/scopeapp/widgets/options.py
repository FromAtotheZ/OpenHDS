"""A choice among a few options that each need a sentence: one card per option, with a title and a
note under it.

Like the other setting controls, a card keeps no value of its own. It shows what it is told -
`set_state(current, waiting)`: the option the scope is at, or the one asked for and not yet read
back, drawn as every waiting setting is (dashed frame, grey italics) - and reports a click.
"""
from PySide6 import QtCore, QtGui, QtWidgets

from .. import theme

PAD, DOT, GAP = 9, 12, 8            # inner margin, the round mark, the space between mark and text
WRAP = int(QtCore.Qt.TextWordWrap) | int(QtCore.Qt.AlignLeft) | int(QtCore.Qt.AlignTop)


class OptionCard(QtWidgets.QAbstractButton):
    def __init__(self, title, note, tip="", detail="", parent=None):
        super().__init__(parent)
        self.title, self.note = title, note
        self.current = False
        self.waiting = False
        self._title_font = theme.ui_font(13)
        self._note_font = theme.ui_font(11.5)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setFocusPolicy(QtCore.Qt.TabFocus)
        self.setAccessibleName(tip or title)
        self.setAccessibleDescription(note)
        self.setToolTip(detail or note)
        policy = QtWidgets.QSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def set_state(self, current, waiting=False):
        if (current, waiting) != (self.current, self.waiting):
            self.current, self.waiting = bool(current), bool(waiting)
            self.update()

    # ---- size: the note wraps, so the height follows the width ----

    def _text_width(self, width):
        return max(40, width - 2 * PAD)

    def _bold(self):
        font = QtGui.QFont(self._title_font)
        font.setWeight(QtGui.QFont.Weight(600))
        return font

    def _title_height(self, width):
        """The title wraps where it has to (measured in its bold form, so a card keeps its height when chosen)."""
        room = self._text_width(width) - DOT - GAP
        return max(18, QtGui.QFontMetrics(self._bold()).boundingRect(QtCore.QRect(0, 0, room, 10_000), WRAP, self.title).height())

    def _note_height(self, width):
        metrics = QtGui.QFontMetrics(self._note_font)
        return metrics.boundingRect(QtCore.QRect(0, 0, self._text_width(width), 10_000), WRAP, self.note).height()

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return PAD - 2 + self._title_height(width) + 2 + self._note_height(width) + PAD - 1

    def sizeHint(self):
        return QtCore.QSize(278, self.heightForWidth(278))

    def minimumSizeHint(self):
        return QtCore.QSize(120, self.heightForWidth(max(120, self.width())))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setFixedHeight(self.heightForWidth(self.width()))

    # ---- the look ----

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        on = self.isEnabled()
        rect = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if self.current:
            border, fill = QtGui.QPen(QtGui.QColor(theme.SELECT if on else theme.BORDER_SOFT), 1), theme.BUTTON
        elif self.waiting:
            border, fill = QtGui.QPen(QtGui.QColor(theme.BORDER), 1, QtCore.Qt.DashLine), theme.BG
        else:
            border, fill = QtGui.QPen(QtGui.QColor(theme.LINE if not self.underMouse() or not on else theme.BORDER), 1), theme.BG
        p.setPen(border)
        p.setBrush(QtGui.QColor(fill))
        p.drawRoundedRect(rect, 6, 6)
        # the round mark
        title_height = self._title_height(self.width())
        mark = QtCore.QRectF(PAD + 0.5, PAD + 1.5, DOT - 1, DOT - 1)
        ring = theme.SELECT if self.current and on else theme.BORDER if on else theme.BORDER_SOFT
        p.setPen(QtGui.QPen(QtGui.QColor(ring), 1.4, QtCore.Qt.DashLine if self.waiting and not self.current
                            else QtCore.Qt.SolidLine))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawEllipse(mark)
        if self.current:
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(theme.SELECT if on else theme.DISABLED))
            p.drawEllipse(mark.adjusted(3, 3, -3, -3))
        # the title beside the mark, the note under both
        left = PAD + DOT + GAP
        width = self._text_width(self.width())
        font = QtGui.QFont(self._title_font)
        font.setWeight(QtGui.QFont.Weight(600 if self.current else 400))
        font.setItalic(self.waiting and not self.current)
        p.setFont(font)
        ink = theme.DISABLED if not on else theme.MUTED if self.waiting and not self.current else theme.TEXT
        p.setPen(QtGui.QColor(ink))
        p.drawText(QtCore.QRectF(left, PAD - 2, width - DOT - GAP, title_height), WRAP, self.title)
        p.setFont(self._note_font)
        p.setPen(QtGui.QColor(theme.MUTED if on else theme.DISABLED))
        p.drawText(QtCore.QRectF(PAD, PAD + title_height, width, self.height()), WRAP, self.note)

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)
