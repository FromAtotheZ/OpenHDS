"""The strip at the top of the Multimeter and the Generator panel: which mode the scope is in right
now, what that means for the panel, and the buttons that ask for a switch: to the panel's own mode
when the scope is in another, and back to the oscilloscope whenever it is not one. It shows what
it is told and reports the click; switching is instmode.ModeWatch's, and that asks first.
"""
from PySide6 import QtCore, QtWidgets

from .. import instmode, theme
from ..widgets.basic import button, hbox, label, restyle, vbox

BADGE = {   # mode -> (text, style of the badge)
    True: f"background: {theme.GREEN}; color: {theme.GREEN_INK}; border: 1px solid {theme.GREEN};",
    False: f"background: {theme.SELECT}; color: {theme.BG}; border: 1px solid {theme.SELECT};",
    None: f"background: transparent; color: {theme.MUTED}; border: 1px dashed {theme.BORDER};",
}


class ModeBar(QtWidgets.QFrame):
    switchAsked = QtCore.Signal(str)                # the mode the button offers

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("toolbar")
        self.setMinimumHeight(53)
        layout = hbox(self, 12, (12, 8, 12, 8))
        self.badge = QtWidgets.QLabel()
        self.badge.setFixedHeight(30)
        self.badge.setMinimumWidth(132)
        self.badge.setAlignment(QtCore.Qt.AlignCenter)
        self.badge.setFont(theme.mono_font(13, 600, 0.06))
        layout.addWidget(self.badge)
        words = vbox(None, 2)                           # the text, and the note under it: both wrap in the strip's room
        self.text = label("", 13, theme.TEXT)            # (a note beside the text, on one line, once squeezed the text
        self.text.setWordWrap(True)                      #  into a column a word wide: the user's screenshots 2026-12-07)
        self.text.setMinimumWidth(0)
        words.addWidget(self.text)
        self.note = label("", 12, theme.MUTED, mono=True)
        self.note.setWordWrap(True)
        self.note.setMinimumWidth(0)
        words.addWidget(self.note)
        layout.addLayout(words, 1)
        self.switch = button("", tip="Asks first, then switches the scope's mode")
        layout.addWidget(self.switch)
        self.back = button(f"Switch to {instmode.name(instmode.OSC)}", tip="Asks first, then switches the scope back to "
                                                                          "its oscilloscope")
        layout.addWidget(self.back)
        self._target = None
        self.switch.clicked.connect(lambda: self._target and self.switchAsked.emit(self._target))
        self.back.clicked.connect(lambda: self.switchAsked.emit(instmode.OSC))
        self.set_state(None, None, "", None)

    def set_state(self, mode, fits, text, target, pending=None, note="", note_ok=True, can_switch=True):
        """mode: OSC / DMM / AG or None (not known); fits: True the panel's own mode (green), False
        another one, None not known; text: what that means here; target: the mode the button
        offers, or None for no button; pending: a switch on its way."""
        self.badge.setText(instmode.TITLES.get(mode, "NOT KNOWN" if mode is None else str(mode)).upper())
        self.badge.setStyleSheet(f"border-radius: 5px; padding: 0 10px; {BADGE[fits if mode is not None else None]}")
        self.text.setText(text)
        self._target = target
        self.switch.setVisible(target is not None)
        if target is not None:
            waiting = pending == target
            self.switch.setText(f"Switching to {instmode.name(target)} …" if waiting else f"Switch to {instmode.name(target)}")
            self.switch.setEnabled(can_switch and pending is None)
            self.switch.setProperty("kind", None if waiting else "primary")
            restyle(self.switch)
        self.back.setVisible(mode in (instmode.DMM, instmode.AG))       # the way back, from wherever the scope is
        self.back.setText(f"Switching to {instmode.name(instmode.OSC)} …" if pending == instmode.OSC else
                          f"Switch to {instmode.name(instmode.OSC)}")
        self.back.setEnabled(can_switch and pending is None)
        self.note.setText(note)
        self.note.setStyleSheet(f"color: {theme.MUTED if note_ok else theme.RED};")
        self.note.setVisible(bool(note))

    def texts(self):
        """(badge, text, button text or "", note) for tests."""
        return (self.badge.text(), self.text.text(), self.switch.text() if not self.switch.isHidden() else "",
                self.note.text() if not self.note.isHidden() else "")
