"""The Themes page: make and edit colour themes for the scope's own screen, see them on real scope
screens, and send them to the scope.

    left     the themes to start from: the scope's eight own slots (read with `:DECode? T`), its eight
             built-in themes, the preset files of themes/; a click selects one, and the buttons under
             the list act on it: Edit (into the middle), Use on scope, Delete (an own slot)
    middle   the theme being edited: its name (15 characters, as the scope keeps it) and the thirteen
             colours, each with what it paints, its value as the scope takes it, and the editor's
             readability warnings beside the colours they are about
    right    previews of four real scope screens drawn with the theme, and the scope side: the own
             slot to act on, Preview on scope, Save to scope

The view shows what the controller (scopeapp.themes.Themes) holds and reports clicks; `show_state` is
the one way in. Colours are drawn as the scope shows them, after the rounding to RGB565.
"""
from PySide6 import QtCore, QtGui, QtWidgets

from .. import scopethemes as st, theme, themescreens
from ..themes import BUSY
from ..widgets.basic import button, frame, hbox, heading, label, vbox
from ..widgets.controls import Dropdown, Segmented
from .chrome import StatusLine

LEFT_WIDTH = 262
MIDDLE_WIDTH = 392
WARN = theme.TRIGGER                       # a readability warning: not an error, nothing is refused for it


def _css(rgb):
    return "#%02X%02X%02X" % tuple(rgb)


def _scroll(name):
    """A scroll area that shows the panel behind it (styled by name: a bare rule would reach every
    widget inside). Returns (scroll area, the widget to fill)."""
    scroll = QtWidgets.QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
    host = QtWidgets.QWidget()
    host.setObjectName(f"{name}host")
    host.setStyleSheet(f"#{name}host {{ background: transparent; }}")
    scroll.setWidget(host)
    scroll.viewport().setObjectName(f"{name}view")
    scroll.viewport().setStyleSheet(f"#{name}view {{ background: transparent; }}")
    return scroll, host


class Elided(QtWidgets.QLabel):
    """One line of text cut with an ellipsis to the width it gets; the whole text is the tooltip."""

    def __init__(self, text="", px=11.5, colour=theme.MUTED, parent=None):
        super().__init__(parent)
        self.setFont(theme.ui_font(px))
        self.setStyleSheet(f"color: {colour};")
        self.setMinimumWidth(0)
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        self._full = ""
        self.set_full(text)

    def set_full(self, text):
        self._full = text
        self.setToolTip(text)
        self._fit()

    def full(self):
        return self._full

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        self.setText(QtGui.QFontMetrics(self.font()).elidedText(self._full, QtCore.Qt.ElideRight, max(20, self.width())))


class ThemeRow(QtWidgets.QAbstractButton):
    """A row of the left column: number, name, the thirteen colours; checked = selected."""

    def __init__(self, kind, index, number, parent=None):
        super().__init__(parent)
        self.kind, self.index, self.number = kind, index, number
        self.setCheckable(True)
        self.setFixedHeight(28)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setFocusPolicy(QtCore.Qt.TabFocus)
        self.name, self.colours, self.current, self.empty = "", None, False, False
        self.setAttribute(QtCore.Qt.WA_Hover)

    def set_row(self, name, colours, current=False, empty=False):
        state = (name, colours, current, empty)
        if state != (self.name, self.colours, self.current, self.empty):
            self.name, self.colours, self.current, self.empty = state
            self.setAccessibleName(f"{self.number} {name}" + (", on the scope now" if current else ""))
            self.setToolTip(f"{name}: on the scope now" if current else name)
            self.update()

    def sizeHint(self):
        return QtCore.QSize(LEFT_WIDTH - 24, 28)

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        r = self.rect()
        if self.isChecked():
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(theme.ROW))
            p.drawRoundedRect(QtCore.QRectF(r), 5, 5)
        elif self.underMouse():
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(theme.BUTTON))
            p.drawRoundedRect(QtCore.QRectF(r), 5, 5)
        p.setFont(theme.mono_font(12))
        p.setPen(QtGui.QColor(theme.MUTED))
        p.drawText(QtCore.QRect(6, 0, 22, r.height()), QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft, self.number)
        strip_w = 13 * 8 - 1
        x0 = 30
        if self.current:
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(theme.GREEN))
            p.drawEllipse(QtCore.QRectF(x0, r.height() / 2 - 3.5, 7, 7))
            x0 += 12
        font = theme.ui_font(13, 600 if self.isChecked() else 400, italic=self.empty)
        p.setFont(font)
        p.setPen(QtGui.QColor(theme.MUTED if self.empty else theme.TEXT))
        room = r.width() - x0 - strip_w - 14
        p.drawText(QtCore.QRect(x0, 0, room, r.height()), QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft,
                   QtGui.QFontMetrics(font).elidedText(self.name, QtCore.Qt.ElideRight, room))
        sx, sy = r.width() - strip_w - 8, (r.height() - 14) // 2
        if self.colours is None:
            p.setPen(QtGui.QPen(QtGui.QColor(theme.BORDER_SOFT), 1, QtCore.Qt.DashLine))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawRect(QtCore.QRectF(sx + 0.5, sy + 0.5, strip_w - 1, 13))
        else:
            for k, rgb in enumerate(self.colours):
                p.fillRect(QtCore.QRect(sx + k * 8, sy, 7, 14), QtGui.QColor(*rgb))


class ColourRow(QtWidgets.QWidget):
    """One palette entry: the swatch (opens the colour dialog), its number and title, the colour as
    #RRGGBB to type into, the value the scope takes, what it paints, and its warnings."""
    colourAsked = QtCore.Signal(int)
    hexEntered = QtCore.Signal(int, str)

    def __init__(self, entry, parent=None):
        super().__init__(parent)
        self.entry = entry
        title, what = st.INFO[entry]
        outer = vbox(self, 1, (0, 3, 0, 3))
        line = hbox(None, 8)
        self.swatch = QtWidgets.QPushButton()
        self.swatch.setProperty("kind", "flat")
        self.swatch.setFixedSize(30, 26)
        self.swatch.setCursor(QtCore.Qt.PointingHandCursor)
        self.swatch.setToolTip(f"Colour {entry}, {title}: choose a colour")
        self.swatch.setAccessibleName(self.swatch.toolTip())
        self.swatch.clicked.connect(lambda: self.colourAsked.emit(self.entry))
        line.addWidget(self.swatch)
        number = label(str(entry), 12, theme.MUTED, 600, mono=True)
        number.setFixedWidth(20)
        number.setAlignment(QtCore.Qt.AlignCenter)
        line.addWidget(number)
        self.title = Elided(title, 13, theme.TEXT)
        self.title.setFont(theme.ui_font(13, 600))
        line.addWidget(self.title, 1)
        self.hex = QtWidgets.QLineEdit()
        self.hex.setFixedWidth(80)
        self.hex.setMaxLength(7)
        self.hex.setToolTip(f"Colour {entry}, {title}: # and six hex digits, then Enter")
        self.hex.setAccessibleName(self.hex.toolTip())
        self.hex.editingFinished.connect(lambda: self.hexEntered.emit(self.entry, self.hex.text()))
        line.addWidget(self.hex)
        self.v565 = label("", 12, theme.MUTED, mono=True)
        self.v565.setFixedWidth(40)
        self.v565.setToolTip("The value the scope takes (RGB565)")
        line.addWidget(self.v565)
        outer.addLayout(line)
        second = hbox(None, 8, (38, 0, 0, 0))
        self.what = Elided(what)
        second.addWidget(self.what, 1)
        self.tag = label("not on this screen", 11, theme.DISABLED)
        self.tag.setToolTip("The preview screen on show does not use this colour")
        second.addWidget(self.tag)
        outer.addLayout(second)
        self.flag = label("", 11.5, WARN)
        self.flag.setWordWrap(True)
        self.flag.setContentsMargins(38, 0, 0, 0)
        self.flag.hide()
        outer.addWidget(self.flag)
        self._state = None

    def set_row(self, colour, flags=(), on_screen=True, enabled=True):
        value = st.rgb565(colour)
        if not self.hex.hasFocus() and self.hex.text() != colour:
            self.hex.setText(colour)                      # also after a text that was no colour
        state = (colour, tuple(flags), on_screen, enabled)
        if state == self._state:
            return
        self._state = state
        ink = _css(st.shown565(value))
        self.swatch.setStyleSheet(f"QPushButton {{ background: {ink}; border: 1px solid {theme.BORDER}; border-radius: 5px; }}"
                                  f"QPushButton:hover {{ border-color: {theme.SELECT}; }}")
        self.swatch.setEnabled(enabled)
        self.hex.setEnabled(enabled)
        self.v565.setText("%04X" % value)
        self.tag.setVisible(not on_screen)
        self.flag.setText("\n".join("! " + f for f in flags))
        self.flag.setVisible(bool(flags))

    def texts(self):
        return self.hex.text(), self.v565.text(), self.flag.text() if not self.flag.isHidden() else ""


class ScreenPreview(QtWidgets.QWidget):
    """A scope screen drawn with a palette: as large as the room allows, at a whole multiple of its
    size where that fits (square, sharp pixels), else scaled to fit without smoothing."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(322, 242)
        policy = QtWidgets.QSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self._image = None
        self._key = None

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return (width - 2) * themescreens.H // themescreens.W + 2

    def sizeHint(self):
        return QtCore.QSize(2 * themescreens.W + 2, 2 * themescreens.H + 2)

    def set_screen(self, key, palette):
        """key: a themescreens key; palette: 16 (r, g, b), entries 0..15."""
        data = themescreens.index_map(key)
        image = QtGui.QImage(data, themescreens.W, themescreens.H, themescreens.W, QtGui.QImage.Format_Indexed8)
        image.setColorTable([QtGui.qRgb(*rgb) for rgb in palette])
        self._image, self._key = image.copy(), key            # (the copy owns its pixels)
        self.update()

    @property
    def image(self):
        return self._image

    def target(self):
        """Where the picture goes: (rect, scale)."""
        room = self.rect().adjusted(1, 1, -1, -1)
        fit = min(room.width() / themescreens.W, room.height() / themescreens.H)
        scale = int(fit) if fit >= 2 else fit
        w, h = int(themescreens.W * scale), int(themescreens.H * scale)
        return QtCore.QRect(room.x() + (room.width() - w) // 2, room.y() + (room.height() - h) // 2, w, h), scale

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.fillRect(self.rect(), QtGui.QColor(theme.PLOT))
        if self._image is None:
            return
        rect, _ = self.target()
        p.drawImage(rect, self._image)                        # no smoothing: every scope pixel stays one colour
        p.setPen(QtGui.QColor(theme.LINE))
        p.drawRect(rect.adjusted(-1, -1, 0, 0))


class ThemesView(QtWidgets.QWidget):
    refreshAsked = QtCore.Signal()
    openAsked = QtCore.Signal()
    saveFileAsked = QtCore.Signal()
    revertAsked = QtCore.Signal()
    editAsked = QtCore.Signal(str, int)             # "builtin" / "preset" / "slot", index (theme number, list place, slot)
    useAsked = QtCore.Signal(int)                   # a theme number 0..15
    deleteAsked = QtCore.Signal(int)                # an own slot 1..8
    colourAsked = QtCore.Signal(int)                # an entry 3..15: open the colour dialog
    hexEntered = QtCore.Signal(int, str)
    nameEdited = QtCore.Signal(str)
    nameDone = QtCore.Signal()
    screenChosen = QtCore.Signal(str)
    slotChosen = QtCore.Signal(int)
    previewAsked = QtCore.Signal(bool)              # start (True) or stop the preview on the scope
    saveScopeAsked = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        outer = vbox(self, 0)
        outer.addWidget(self._toolbar())
        body = QtWidgets.QWidget()
        row = hbox(body, 12, (12, 10, 12, 10))
        self.left = self._left()
        row.addWidget(self.left)
        self.middle = self._middle()
        row.addWidget(self.middle)
        row.addLayout(self._right(), 1)
        outer.addWidget(body, 1)
        self.status = StatusLine()
        outer.addWidget(self.status)
        self.selected = ("builtin", 0)
        self.rows[("builtin", 0)].setChecked(True)

    def set_compact(self, on, parts=None):
        """Compact mode of the window: the preview and the scope side; the lists and the colours go (nothing to pick)."""
        self.left.setVisible(not on)
        self.middle.setVisible(not on)

    # ---- building ----

    def _toolbar(self):
        bar = frame("toolbar")
        layout = hbox(bar, 8, (12, 8, 12, 8))
        self.open = button("Open theme file", icon="folder", tip="Open a theme file (.json) from the PC into the editor")
        self.save_file = button("Save as", icon="export", tip="Save the theme being edited as a theme file on the PC")
        self.open.clicked.connect(self.openAsked)
        self.save_file.clicked.connect(self.saveFileAsked)
        layout.addWidget(self.open)
        layout.addWidget(self.save_file)
        layout.addStretch(1)
        self.scope_line = label("", 12.5, theme.MUTED, mono=True)
        layout.addWidget(self.scope_line)
        self.refresh = button("Read again", icon="refresh", tip="Read the scope's chosen theme and its own slots (:DECode? T)")
        self.refresh.clicked.connect(self.refreshAsked)
        layout.addWidget(self.refresh)
        return bar

    def _left(self):
        holder = QtWidgets.QWidget()
        holder.setFixedWidth(LEFT_WIDTH)
        column = vbox(holder, 6)
        scroll, inner = _scroll("themelists")
        lists = vbox(inner, 2, (0, 0, 8, 0))
        self.rows = {}
        self.group = QtWidgets.QButtonGroup(self)
        self.group.setExclusive(True)
        lists.addWidget(heading("On the scope"))
        self.slots_note = label("", 11.5, theme.MUTED)
        self.slots_note.setWordWrap(True)
        lists.addWidget(self.slots_note)
        for slot in range(1, st.OWN_SLOTS + 1):
            lists.addWidget(self._row("slot", slot, str(slot)))
        lists.addSpacing(8)
        lists.addWidget(heading("Built in"))
        for n, t in enumerate(st.BUILTIN):
            lists.addWidget(self._row("builtin", n, str(n)))
        lists.addSpacing(8)
        lists.addWidget(heading("More presets"))
        self.presets_note = label("", 11.5, theme.MUTED)
        self.presets_note.setWordWrap(True)
        lists.addWidget(self.presets_note)
        self.preset_box = vbox(None, 2)
        lists.addLayout(self.preset_box)
        lists.addStretch(1)
        column.addWidget(scroll, 1)
        box = frame("panel")
        actions = vbox(box, 6, (10, 8, 10, 8))
        self.selected_text = Elided("", 12, theme.TEXT)
        actions.addWidget(self.selected_text)
        line = hbox(None, 6)
        self.edit = button("Edit", "small", tip="Load the selected theme into the editor (the editor's colours are replaced)")
        self.use = button("Use on scope", "small", tip="Make the scope show the selected theme (:DECode THEme n)")
        self.delete = button("Delete", "small", tip="Delete the selected own theme from the scope and its file (asks first)")
        for b in (self.edit, self.use, self.delete):
            line.addWidget(b)
        line.addStretch(1)
        actions.addLayout(line)
        self.edit.clicked.connect(lambda: self.editAsked.emit(*self.selected))
        self.use.clicked.connect(self._use_clicked)
        self.delete.clicked.connect(lambda: self.deleteAsked.emit(self.selected[1]))
        column.addWidget(box)
        return holder

    def _row(self, kind, index, number):
        row = ThemeRow(kind, index, number)
        row.clicked.connect(lambda checked=False, k=kind, i=index: self._select(k, i))
        self.group.addButton(row)
        self.rows[(kind, index)] = row
        return row

    def _middle(self):
        card = frame("panel")
        card.setFixedWidth(MIDDLE_WIDTH)
        layout = vbox(card, 4, (14, 10, 14, 10))
        head = hbox(None, 8)
        head.addWidget(heading("Theme being edited"))
        head.addStretch(1)
        self.verdict = label("", 12, theme.GREEN)
        head.addWidget(self.verdict)
        layout.addLayout(head)
        name_line = hbox(None, 8)
        name_line.addWidget(label("Name", 13, theme.MUTED))
        self.name = QtWidgets.QLineEdit()
        self.name.setMaxLength(st.NAME_MAX)
        self.name.setProperty("kind", "command")
        self.name.setToolTip(f"The theme's name: up to {st.NAME_MAX} characters, as the scope keeps it in its Theme row")
        self.name.setAccessibleName(self.name.toolTip())
        self.name.textEdited.connect(self.nameEdited)
        self.name.editingFinished.connect(self.nameDone)
        name_line.addWidget(self.name, 1)
        self.name_count = label("", 11.5, theme.MUTED, mono=True)
        name_line.addWidget(self.name_count)
        layout.addLayout(name_line)
        self.name_note = label("", 11.5, WARN)
        self.name_note.setWordWrap(True)
        self.name_note.hide()
        layout.addWidget(self.name_note)
        source_line = hbox(None, 8)
        self.source = Elided("", 11.5, theme.MUTED)
        source_line.addWidget(self.source, 1)
        self.revert = button("Back to it", "tiny", tip="Undo every change since this theme was loaded")
        self.revert.clicked.connect(self.revertAsked)
        source_line.addWidget(self.revert)
        layout.addLayout(source_line)
        gap = frame("divider")
        gap.setFixedHeight(1)
        layout.addWidget(gap)
        scroll, inner = _scroll("themecolours")
        rows = vbox(inner, 0, (0, 0, 10, 0))
        self.colour_rows = {}
        for entry in st.ENTRIES:
            row = ColourRow(entry)
            row.colourAsked.connect(self.colourAsked)
            row.hexEntered.connect(self.hexEntered)
            rows.addWidget(row)
            self.colour_rows[entry] = row
        fixed = label("Fixed by the scope: 0 transparent (the plot shows through), 1 white (plain text, the grid in "
                      "this preview), 2 black (the plot and list backgrounds).", 11.5, theme.MUTED)
        fixed.setWordWrap(True)
        fixed.setContentsMargins(0, 6, 0, 0)
        rows.addWidget(fixed)
        rows.addStretch(1)
        layout.addWidget(scroll, 1)
        return card

    def _right(self):
        column = vbox(None, 10)
        card = frame("panel")
        layout = vbox(card, 6, (14, 10, 14, 10))
        head = hbox(None, 8)
        head.addWidget(heading("Preview"))
        head.addStretch(1)
        self.screens = Segmented([(k, themescreens.LABELS[k][0]) for k in themescreens.KEYS], height=28, px=13, pad=10,
                                 tip="Screen to preview")
        self.screens.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Fixed)
        self.screens.chosen.connect(lambda key: self.screenChosen.emit(str(key)))
        head.addWidget(self.screens)
        layout.addLayout(head)
        self.preview = ScreenPreview()
        layout.addWidget(self.preview, 1)
        self.preview_note = Elided("", 11.5, theme.MUTED)
        layout.addWidget(self.preview_note)
        column.addWidget(card)
        scope = frame("panel")
        side = vbox(scope, 6, (14, 10, 14, 10))
        side.addWidget(heading("Send to the scope"))
        line = hbox(None, 8)
        line.addWidget(label("Own slot", 13, theme.MUTED))
        self.slot = Dropdown([(s, f"{s}") for s in range(1, st.OWN_SLOTS + 1)],
                             tip="The own slot that Preview on scope and Save to scope use")
        self.slot.setFixedWidth(190)
        self.slot.setFixedHeight(30)
        self.slot.chosen.connect(lambda s: self.slotChosen.emit(int(s)))
        line.addWidget(self.slot)
        self.preview_button = button("Preview on scope", tip="Show this theme on the scope in the chosen own slot "
                                     "(its RAM only), and send every change at once", checkable=True)
        self.preview_button.clicked.connect(lambda checked: self.previewAsked.emit(checked))
        line.addWidget(self.preview_button)
        self.save_scope = button("Save to scope", "primary", tip="Put this theme into the chosen own slot and save it "
                                 "on the scope, where it stays through power-off")
        self.save_scope.clicked.connect(self.saveScopeAsked)
        line.addWidget(self.save_scope)
        line.addStretch(1)
        side.addLayout(line)
        self.scope_why = label("", 12.5, theme.TEXT)
        self.scope_why.setWordWrap(True)
        side.addWidget(self.scope_why)
        self.result = label("", 12, theme.MUTED)
        self.result.setWordWrap(True)
        side.addWidget(self.result)
        column.addWidget(scope)
        column.addStretch(1)
        return column

    # ---- the left column's selection ----

    def _select(self, kind, index):
        self.selected = (kind, index)
        self.rows[(kind, index)].setChecked(True)
        if self._ctrl is not None:
            self._show_selection(self._ctrl)

    def _use_clicked(self):
        kind, index = self.selected
        self.useAsked.emit(index if kind == "builtin" else index + st.BUILTIN_COUNT - 1)

    _ctrl = None

    def _show_selection(self, c):
        kind, index = self.selected
        able = c.supported and not c.busy
        if kind == "slot":
            own = c.themes.slot(index) if c.themes is not None else None
            used = own is not None and own.used
            what = (f"Own slot {index}: “{own.name}”" if used else f"Own slot {index}: empty" if own is not None
                    else f"Own slot {index}: not read")
            self.edit.setEnabled(used)
            self.use.setEnabled(able and used)
            self.delete.setEnabled(able and used)
            self.delete.setVisible(True)
        elif kind == "builtin":
            what = f"Built in: {st.BUILTIN[index].name} (theme {index})"
            self.edit.setEnabled(True)
            self.use.setEnabled(able)
            self.delete.setEnabled(False)
            self.delete.setVisible(False)
        else:
            theme_, path = c.presets[index]
            what = f"Preset: {theme_.name}"
            self.edit.setEnabled(True)
            self.use.setEnabled(False)
            self.use.setToolTip("A preset file is not on the scope: Edit it, then Save to scope")
            self.delete.setEnabled(False)
            self.delete.setVisible(False)
        if kind != "preset":
            self.use.setToolTip("Make the scope show the selected theme (:DECode THEme n)")
        self.selected_text.set_full(what)

    # ---- showing ----

    def _preset_rows(self, c):
        have = [k for k in self.rows if k[0] == "preset"]
        if len(have) == len(c.presets):
            return
        for key in have:
            row = self.rows.pop(key)
            self.group.removeButton(row)
            row.deleteLater()
        for i, (t, path) in enumerate(c.presets):
            self.preset_box.addWidget(self._row("preset", i, ""))
        if self.selected[0] == "preset" and self.selected not in self.rows:
            self._select("builtin", 0)

    def show_state(self, c, link_text="", note=""):
        """Lay out what the controller holds. link_text: the left of the status line; note: a sentence
        from the app for the right of it."""
        self._ctrl = c
        why = c.why_not()
        able = not why and not c.busy
        current = c.current
        palette_of = lambda colours: [st.shown565(st.rgb565(x)) for x in colours]  # noqa: E731
        # left: the scope's slots, the built-in themes, the presets
        for slot in range(1, st.OWN_SLOTS + 1):
            own = c.themes.slot(slot) if c.themes is not None else None
            row = self.rows[("slot", slot)]
            number = slot + st.BUILTIN_COUNT - 1
            if own is None:
                row.set_row("not read", None, empty=True)
            elif own.used:
                row.set_row(own.name, [st.shown565(v) for v in own.colours], current == number)
            else:
                row.set_row("empty", None, current == number, empty=True)
        for n, t in enumerate(st.BUILTIN):
            self.rows[("builtin", n)].set_row(t.name, palette_of(t.colours), current == n)
        self._preset_rows(c)
        for i, (t, path) in enumerate(c.presets):
            self.rows[("preset", i)].set_row(t.name, palette_of(t.colours))
        if c.reading:
            slots_text = "Reading the scope's themes …"
        elif why:
            slots_text = why
        elif c.themes is None:
            slots_text = "Not read yet: Read again."
        else:
            slots_text = f"Read at {c.read_at:%H:%M:%S}. The green dot marks the theme on show."
        self.slots_note.setText(slots_text)
        self.presets_note.setText("" if c.presets else f"No theme files in {c.presets_dir}.")
        self.presets_note.setVisible(not c.presets)
        self._show_selection(c)
        # middle: the theme being edited
        edited = c.edited
        if self.name.text() != edited.name and not self.name.hasFocus():
            self.name.setText(edited.name)
        self.name_count.setText(f"{len(edited.name)}/{st.NAME_MAX}")
        problem = st.name_problem(edited.name)
        self.name_note.setText(problem + (" Files on the PC take it; the scope does not." if problem and edited.name else ""))
        self.name_note.setVisible(bool(problem))
        self.source.set_full(("Changed from " if c.changed_from_base else "From ") + c.source)
        self.revert.setEnabled(c.changed_from_base)
        checks = c.checks()
        flags = st.warnings_by_entry(checks)
        used = themescreens.used(c.screen)
        editing = c.busy not in ("save",)
        for entry, row in self.colour_rows.items():
            row.set_row(edited.colour(entry), flags.get(entry, ()), entry in used, editing)
        failing = [k for k in checks if not k.ok]
        self.verdict.setText("No readability warnings" if not failing else
                             f"{len(failing)} readability warning{'s' if len(failing) > 1 else ''}")
        self.verdict.setStyleSheet(f"color: {theme.GREEN if not failing else WARN};")
        self.verdict.setToolTip("\n".join(f"{k.title}: {k.measured}, aim for {k.wanted}" for k in failing) or
                                "Warnings only: a theme can be saved and sent whatever they say.")
        # right: the preview and the scope side
        self.screens.set_value(c.screen)
        self.preview.set_screen(c.screen, c.screen_palette())
        self.preview_note.set_full(themescreens.LABELS[c.screen][1] + ". Drawn from the scope's own screen, pixel for "
                                   "pixel, in the colours the scope shows (after the rounding to RGB565).")
        options = [(s, self._slot_text(c, s)) for s in range(1, st.OWN_SLOTS + 1)]
        if options != getattr(self, "_slot_options", None):
            self._slot_options = options
            self.slot.set_options(options)
            self.slot.set_value(None)                     # (the label follows the new texts)
        self.slot.set_value(c.slot)
        self.slot.setEnabled(able and c.preview is None)
        on = c.preview is not None
        if self.preview_button.isChecked() != on:
            self.preview_button.setChecked(on)
        self.preview_button.setText(f"Stop preview (slot {c.preview})" if on else "Preview on scope")
        self.preview_button.setEnabled(able and c.themes is not None)
        name_ok = not problem
        self.save_scope.setEnabled(able and c.themes is not None and name_ok)
        self.refresh.setEnabled(not why and not c.reading and not c.busy)
        if why:
            scope_text = why
        elif c.busy:
            scope_text = f"Busy: {BUSY[c.busy]} …"
        elif c.themes is None:
            scope_text = "Reading the scope's themes …" if c.reading else "Read again first: the scope's slots are not known."
        elif not name_ok:
            scope_text = f"Save to scope needs a name the scope can take. {problem}"
        else:
            scope_text = (f"Preview on scope puts this theme into own slot {c.slot} in the scope's memory and shows it; "
                          f"Save to scope keeps it there, also through power-off.")
        self.scope_why.setText(scope_text)
        text, state = c.result
        self.result.setText(text)
        self.result.setStyleSheet(f"color: {theme.GREEN if state == 'ok' else theme.RED if state == 'bad' else theme.MUTED};")
        self.result.setVisible(bool(text))
        if why:
            scope_line = "scope: " + ("not connected" if why.startswith("No scope") else "no own themes")
        elif current is not None:
            scope_line = f"on the scope: {st.theme_number_name(current, c.themes)} (theme {current})"
        else:
            scope_line = "on the scope: not read"
        self.scope_line.setText(scope_line)
        self.status.set_texts(link_text, f"editing “{edited.name}”" + (" · changed" if c.changed_from_base else ""), note)

    @staticmethod
    def _slot_text(c, slot):
        own = c.themes.slot(slot) if c.themes is not None else None
        if own is None:
            return f"{slot}"
        return f"{slot} · {own.name}" if own.used else f"{slot} · empty"

    def texts(self):
        """What is on show, for tests: the scope line, the slot rows, the result, the reason."""
        return dict(scope=self.scope_line.text(), slots=[self.rows[("slot", s)].name for s in range(1, st.OWN_SLOTS + 1)],
                    result=self.result.text() if not self.result.isHidden() else "", why=self.scope_why.text(),
                    name=self.name.text(), verdict=self.verdict.text())
