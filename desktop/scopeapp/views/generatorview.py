"""The Generator panel: waveform, the parameters that waveform has, the load, the output switch, a
picture of what is set, and the firmware's bus test signals as a group of their own.

The view shows what the controller (scopeapp.generator.Generator) holds and reports clicks and
typed values. A field shows the scope's read-back whenever the user is not typing into it; while a
value is on its way the field is greyed, with "sent, waiting for the read-back" under it. Beside
every field stand the limits it has right now.
"""
import time

from PySide6 import QtCore, QtWidgets

from .. import genparams as gp, instmode, theme
from ..generator import BUS_SIGNALS
from ..widgets.basic import Dot, button, frame, hbox, heading, label, restyle, vbox
from ..widgets.controls import Dropdown, Segmented
from .chrome import StatusLine
from .modebar import ModeBar
from .wavepreview import WavePreview

WAITING = "sent, waiting for the read-back"
COMPACT_PARTS = (("output", "Output"), ("preview", "Preview"))   # what compact mode can keep
NOTE_SECONDS = 8.0
NAME_WIDTH, FIELD_WIDTH = 92, 148
HINTS = {"freq": "e.g. 1k, 2.5 MHz, 500 mHz", "time": "e.g. 1 ms, 250 us, 40 ns", "volt": "e.g. 1, 250 mV, -0.5",
         "percent": "e.g. 50, 12.5 %"}


def _ink(state):
    """The style of a note line: green for a read-back, red for a refusal, grey for a plain remark."""
    return f"color: {theme.GREEN if state == 'ok' else theme.RED if state == 'bad' else theme.MUTED};"


class Field(QtWidgets.QLineEdit):
    """A value field: Enter sends what was typed, Esc and leaving it bring the scope's value back."""
    entered = QtCore.Signal(str)

    def __init__(self, tip="", parent=None):
        super().__init__(parent)
        self.setFixedWidth(FIELD_WIDTH)
        self.setProperty("kind", "command")
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self._shown = ""
        self.returnPressed.connect(self._enter)

    def _enter(self):
        text = self.text()
        self.clearFocus()
        self.entered.emit(text)

    def show_value(self, text, waiting=False):
        """The scope's value (or the one on its way). Left alone while the user is typing."""
        self._shown = text
        self.setStyleSheet(f"QLineEdit {{ font-style: {'italic' if waiting else 'normal'}; "
                           f"color: {theme.MUTED if waiting else theme.TEXT}; "
                           f"border-style: {'dashed' if waiting else 'solid'}; }}")
        if not self.hasFocus() and self.text() != text:
            self.setText(text)

    def keyPressEvent(self, event):
        if event.key() == QtCore.Qt.Key_Escape:
            self.setText(self._shown)
            self.clearFocus()
            return
        super().keyPressEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.setText(self._shown)                               # what was not sent is not left standing


class Row(QtWidgets.QWidget):
    """`Name  [ field ]  limits` with a line for what became of the last change under it."""
    entered = QtCore.Signal(str)

    def __init__(self, name, tip, hint="", parent=None):
        super().__init__(parent)
        outer = vbox(self, 1)
        line = hbox(None, 10)
        self.name = label(name, 13, theme.MUTED)
        self.name.setFixedWidth(NAME_WIDTH)
        self.field = Field(tip)
        self.field.setPlaceholderText(hint)
        self.field.entered.connect(self.entered)
        self.limits = label("", 12, theme.MUTED, mono=True)
        self.limits.setMinimumWidth(0)
        self.limits.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        line.addWidget(self.name)
        line.addWidget(self.field)
        line.addWidget(self.limits, 1)
        outer.addLayout(line)
        self.note = label("", 11.5, theme.MUTED)
        self.note.setWordWrap(True)
        self.note.setContentsMargins(NAME_WIDTH + 10, 0, 0, 2)
        self.note.hide()
        outer.addWidget(self.note)

    def set_state(self, text, limits="", waiting=False, note="", note_state=None, enabled=True, read_only=False):
        self.field.show_value(text, waiting)
        self.field.setReadOnly(read_only)
        self.field.setEnabled(enabled and not waiting)
        self.limits.setText(limits)
        self.limits.setToolTip(limits)
        self.note.setText(note)
        self.note.setStyleSheet(_ink(note_state))
        self.note.setVisible(bool(note))

    def texts(self):
        return self.field.text(), self.limits.text(), self.note.text() if not self.note.isHidden() else ""


class GeneratorView(QtWidgets.QWidget):
    waveAsked = QtCore.Signal(str)
    paramEntered = QtCore.Signal(str, str)          # key, what was typed
    loadAsked = QtCore.Signal(object)               # genparams.HIGH_Z or 50.0
    loadEntered = QtCore.Signal(str)
    outputAsked = QtCore.Signal(bool)
    busAsked = QtCore.Signal(str)
    refreshAsked = QtCore.Signal()
    switchAsked = QtCore.Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        outer = vbox(self, 0)
        self.mode = ModeBar()
        self.mode.switchAsked.connect(self.switchAsked)
        outer.addWidget(self.mode)
        body = QtWidgets.QWidget()
        row = hbox(body, 12, (12, 10, 12, 10))
        left = vbox(None, 8)
        self.wave_card = self._wave_card()
        left.addWidget(self.wave_card)
        self.params_card = self._params_card()
        left.addWidget(self.params_card, 1)
        row.addLayout(left, 1)
        side = QtWidgets.QWidget()
        side.setFixedWidth(452)
        right = vbox(side, 8)
        self.output_card = self._output_card()
        right.addWidget(self.output_card)
        self.preview_card = self._preview_card()
        right.addWidget(self.preview_card, 1)
        self.bus_card = self._bus_card()
        right.addWidget(self.bus_card)
        row.addWidget(side)
        outer.addWidget(body, 1)
        self.status = StatusLine()
        outer.addWidget(self.status)
        self._output_on = None

    # ---- building ----

    def set_compact(self, on, parts=None):
        """Compact mode of the window: the settings, test signals and the mode strip go; of COMPACT_PARTS (the output
        switch, the preview of what is set) those in `parts` stay (all when None)."""
        for part in (self.wave_card, self.params_card, self.bus_card, self.mode):
            part.setVisible(not on)
        keep = set(parts) if on and parts else {key for key, _ in COMPACT_PARTS}
        self.output_card.setVisible("output" in keep)
        self.preview_card.setVisible("preview" in keep)

    def _wave_card(self):
        card = frame("panel")
        layout = vbox(card, 6, (14, 10, 14, 10))
        head = hbox(None, 8)
        head.addWidget(heading("Waveform"))
        head.addStretch(1)
        self.read = label("", 12, theme.MUTED, mono=True)
        head.addWidget(self.read)
        self.refresh = button("Read again", "tiny", "refresh", icon_size=12, tip="Ask the scope for all generator settings again")
        self.refresh.clicked.connect(self.refreshAsked)
        head.addWidget(self.refresh)
        layout.addLayout(head)
        row = hbox(None, 8)
        self.waves = Segmented([(w.word, w.name) for w in gp.STANDARD], height=34, px=14, pad=14, tip="Waveform")
        self.waves.chosen.connect(lambda word: self.waveAsked.emit(str(word)))
        row.addWidget(self.waves, 3)
        self.arbitrary = Dropdown([(w.word, w.name) for w in gp.ARBITRARY], tip="An arbitrary waveform of the scope's own")
        self.arbitrary.setMinimumWidth(150)
        self.arbitrary.setFixedHeight(34)
        self.arbitrary.chosen.connect(lambda word: self.waveAsked.emit(str(word)))
        row.addWidget(self.arbitrary, 1)
        layout.addLayout(row)
        self.wave_note = label("", 11.5, theme.MUTED)
        self.wave_note.setWordWrap(True)
        layout.addWidget(self.wave_note)
        return card

    def _params_card(self):
        card = frame("panel")
        layout = vbox(card, 3, (14, 10, 14, 10))
        layout.addWidget(heading("Parameters"))
        self.rows = {}
        for param in gp.PARAMS:
            row = Row(param.name, f"{param.name}: type a value and press Enter" if param.settable else param.why_not,
                      HINTS[param.kind])
            row.entered.connect(lambda text, key=param.key: self.paramEntered.emit(key, text))
            layout.addWidget(row)
            self.rows[param.key] = row
            if param.key in ("period", "low"):
                gap = frame("divider")
                gap.setFixedHeight(1)
                layout.addSpacing(3)
                layout.addWidget(gap)
                layout.addSpacing(3)
        self.wave_rows_note = label("", 12, theme.MUTED)
        self.wave_rows_note.setWordWrap(True)
        layout.addWidget(self.wave_rows_note)
        gap = frame("divider")
        gap.setFixedHeight(1)
        layout.addSpacing(3)
        layout.addWidget(gap)
        layout.addSpacing(3)
        line = hbox(None, 10)
        name = label("Load", 13, theme.MUTED)
        name.setFixedWidth(NAME_WIDTH)
        line.addWidget(name)
        self.load = Segmented([(gp.HIGH_Z, "High Z"), (50.0, f"50 {gp.OHM}")], tip="The load the amplitude is worked out for")
        self.load.setFixedWidth(FIELD_WIDTH)
        self.load.chosen.connect(self.loadAsked)
        line.addWidget(self.load)
        self.load_field = Field("Another load in ohms, 1 to 10 000: type it and press Enter")
        self.load_field.setFixedWidth(96)
        self.load_field.setPlaceholderText("other, Ω")
        self.load_field.entered.connect(self.loadEntered)
        line.addWidget(self.load_field)
        self.load_text = label("", 12, theme.MUTED, mono=True)
        self.load_text.setMinimumWidth(0)
        self.load_text.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        line.addWidget(self.load_text, 1)
        layout.addLayout(line)
        self.load_note = label("", 11.5, theme.MUTED)
        self.load_note.setWordWrap(True)
        self.load_note.setContentsMargins(NAME_WIDTH + 10, 0, 0, 0)
        layout.addWidget(self.load_note)
        layout.addStretch(1)
        return card

    def _output_card(self):
        card = frame("panel")
        layout = vbox(card, 6, (14, 10, 14, 10))
        layout.addWidget(heading("Output"))
        row = hbox(None, 12)
        self.lamp = Dot(16)
        row.addWidget(self.lamp)
        self.output_text = label("OUTPUT –", 24, theme.MUTED, 600, mono=True)
        row.addWidget(self.output_text, 1)
        self.output = button("Switch on …", "primary", tip="Asks first, then switches the generator output on")
        self.output.setMinimumWidth(128)
        self.output.clicked.connect(lambda: self.outputAsked.emit(not self._output_on))
        row.addWidget(self.output)
        layout.addLayout(row)
        self.output_note = label("", 11.5, theme.MUTED)
        self.output_note.setWordWrap(True)
        layout.addWidget(self.output_note)
        return card

    def _preview_card(self):
        card = frame("panel")
        layout = vbox(card, 6, (14, 10, 14, 10))
        layout.addWidget(heading("What is set"))
        self.preview = WavePreview()
        layout.addWidget(self.preview, 1)
        self.preview_note = label("", 11.5, theme.MUTED)
        self.preview_note.setWordWrap(True)
        self.preview_note.hide()
        layout.addWidget(self.preview_note)
        return card

    def _bus_card(self):
        card = frame("panel")
        layout = vbox(card, 5, (14, 10, 14, 10))
        layout.addWidget(heading("Bus test signals"))
        intro = label("Test frames of the patched firmware. One of them takes the place of the waveform above until Normal "
                      "waveform is chosen; amplitude, offset and the output switch stay as they are.", 12, theme.MUTED)
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.bus_buttons = {}
        for word, name, text in BUS_SIGNALS:
            row = hbox(None, 10)
            btn = button(name, "small", tip=f"{text} (asks first)")
            btn.setFixedWidth(150)
            btn.clicked.connect(lambda checked=False, w=word: self.busAsked.emit(w))
            what = label(text, 11.5, theme.MUTED)
            what.setWordWrap(True)
            row.addWidget(btn, 0, QtCore.Qt.AlignTop)
            row.addWidget(what, 1)
            layout.addLayout(row)
            self.bus_buttons[word] = btn
        self.bus_text = label("", 12, theme.TEXT)
        self.bus_text.setWordWrap(True)
        layout.addWidget(self.bus_text)
        self.bus_note = label("", 11.5, theme.MUTED)
        self.bus_note.setWordWrap(True)
        layout.addWidget(self.bus_note)
        return card

    # ---- showing ----

    def mode_texts(self, gen, mode):
        """(fits, text, target) for the mode strip of this panel."""
        if not gen.client.connected:
            return None, "No scope connected. These are the last known settings.", None
        blocked = gen.why_not()
        if blocked:
            return None, blocked, None
        if mode.mode is None:
            return None, "Asking the scope which mode it is in.", None
        if mode.mode == instmode.AG:
            return True, "The scope is in generator mode: its screen shows the generator menu.", None
        return False, (f"The scope is in {instmode.name(mode.mode)}. The generator can be read and set from here all the "
                       f"same: its commands act in every mode, and a running output keeps running. Generator mode only "
                       f"puts the scope's own generator menu on its screen."), instmode.AG

    def _note_of(self, gen, control, now):
        """(text, state) of the line under a control."""
        if control in gen.pending:
            return WAITING, None
        entry = gen.notes.get(control)
        if entry is not None and (not entry.ok or now - entry.when < NOTE_SECONDS):
            return entry.text, "ok" if entry.ok else "bad"
        return "", None

    def show_state(self, gen, mode, link_text="", note=""):
        fits, text, target = self.mode_texts(gen, mode)
        self.mode.set_state(mode.mode if gen.client.connected else None, fits, text, target, pending=mode.pending,
                            note=mode.shown_note(), note_ok=mode.note_ok, can_switch=not gen.why_not())
        now = time.perf_counter()
        usable = not gen.why_not()
        values, pending = gen.values, gen.pending
        wave = values.get("wave")
        # waveform
        asked = pending.get("wave")
        standard = {w.word for w in gp.STANDARD}
        self.waves.set_value(wave.word if wave is not None and wave.word in standard else None,
                             asked.word if asked is not None and asked.word in standard else None)
        self.waves.setEnabled(usable and "wave" not in pending)
        if asked is not None and asked.kind == "arb":
            self.arbitrary.set_value(asked.word, waiting=True)
        elif wave is not None and wave.kind == "arb":
            self.arbitrary.set_value(wave.word)
        else:
            self.arbitrary.set_value(None)
            self.arbitrary.setText("Arbitrary")
        self.arbitrary.setEnabled(usable and "wave" not in pending)
        text, state = self._note_of(gen, "wave", now)
        self.wave_note.setText(text or "Choosing a waveform makes the scope switch its output on. The app asks first, and "
                                       "switches the output off again right away when it was off.")
        self.wave_note.setStyleSheet(_ink(state))
        self.read.setText("reading …" if gen.reading else gen.problem[:60] if gen.problem else
                          f"read at {time.strftime('%H:%M:%S', time.localtime(gen.read_at))}" if gen.read_at else "not read yet")
        self.read.setStyleSheet(f"color: {theme.RED if gen.problem and not gen.reading else theme.MUTED};")
        self.refresh.setEnabled(usable and not gen.reading)
        # parameters
        shown = {p.key for p in gp.params_of(wave)}
        for param in gp.PARAMS:
            row = self.rows[param.key]
            row.setVisible(param.key in shown)
            if param.key not in shown:
                continue
            key = param.key
            waiting = key in pending
            value_text = gp.show(key, pending[key]) if waiting else gen.text(key)
            limits = gen.limits_text(key) if param.settable else "shown only: set it in the scope's own menu"
            note_text, note_state = self._note_of(gen, key, now)
            strange = gp.strange(key, values.get(key), values)
            if not note_text and strange:
                note_text, note_state = strange, None
            row.set_state(value_text, limits, waiting, note_text, note_state, enabled=usable, read_only=not param.settable)
        self.wave_rows_note.setText("A square is always 50 %: this scope has no duty cycle for it."
                                    if wave is not None and wave.kind == "square" else "")
        self.wave_rows_note.setVisible(bool(self.wave_rows_note.text()))
        # load
        load = values.get("load")
        asked_load = pending.get("load")
        self.load.set_value(load if load in (gp.HIGH_Z, 50.0) else None, asked_load if asked_load in (gp.HIGH_Z, 50.0) else None)
        self.load.setEnabled(usable and "load" not in pending)
        other = load is not None and load not in (gp.HIGH_Z, 50.0)
        self.load_field.show_value(f"{load:g}" if other else "", "load" in pending)
        self.load_field.setEnabled(usable and "load" not in pending)
        self.load_text.setText(f"High Z, or 1 to 10 000 {gp.OHM}")
        text, state = self._note_of(gen, "load", now)
        self.load_note.setText(text or "The scope works amplitude and offset out for this load, with 50 Ω inside the generator.")
        self.load_note.setStyleSheet(_ink(state))
        # output
        out = values.get("out")
        self._output_on = bool(out)
        waiting = "out" in pending
        if waiting:
            self.output_text.setText("SWITCHING " + ("ON …" if pending["out"] else "OFF …"))
            colour = theme.MUTED
        else:
            self.output_text.setText("OUTPUT –" if out is None else "OUTPUT ON" if out else "OUTPUT OFF")
            colour = theme.MUTED if out is None else theme.GREEN if out else theme.TEXT
        self.output_text.setStyleSheet(f"color: {colour};")
        self.lamp.set(theme.GREEN if out and not waiting else None, theme.GREEN if out else theme.BORDER, 2.0)
        self.output.setText("Switch off" if out else "Switch on …")
        self.output.setProperty("kind", None if out else "primary")
        restyle(self.output)
        self.output.setToolTip("Switches the generator output off" if out else "Asks first, then switches the generator output on")
        self.output.setEnabled(usable and not waiting and out is not None)
        text, state = self._note_of(gen, "out", now)
        self.output_note.setText(text or "The output stays as it is when the scope changes mode. It starts off when the "
                                         "scope is switched on.")
        self.output_note.setStyleSheet(_ink(state))
        # the picture
        self.preview.set_state(values, out, "" if wave is None or gp.unit_shape(wave, values) is not None else
                               f"No picture of {wave.name}: its table is not known here.")
        playing = gen.bus is not None and gen.bus.word != "OFF" and not gen.bus.doubt
        self.preview_note.setText("A test frame was asked for after this was set: the output plays the frame, not this "
                                  "waveform, until Normal waveform is chosen." if playing else "")
        self.preview_note.setVisible(playing)
        # bus test signals
        why = gen.why_no_bus()
        for word, btn in self.bus_buttons.items():
            btn.setEnabled(not why and "bus" not in pending)
        self.bus_text.setText(why if why and usable else gen.bus_text())
        text, state = self._note_of(gen, "bus", now)
        self.bus_note.setText(text)
        self.bus_note.setStyleSheet(_ink(state))
        self.bus_note.setVisible(bool(text))
        last = "a setting is waiting for its read-back" if pending else ""
        self.status.set_texts(link_text, last, note)

    # ---- for tests ----

    def output_texts(self):
        return self.output_text.text(), self.output.text(), self.output_note.text()
