"""The Sensors part of the Multimeter page: the scope's sensor and its settings, and the limit alarm, as the scope
has them (`:DECode? S`), with the fields to change them. Nothing is sent until "Send to the scope": then one command
per setting that differs (scopeapp.sensors). The same values can be typed on the scope's own keypad (docs/USING.md
"Typing a value on the scope"); the page reads them back.

4-20 mA shows the rows of the scope's list: Range low, Range high, Unit, Low current, High current. The range is not a
setting of its own: the scope keeps it in Scale's m and b (the value is m x % + b), so the range shown is worked out
from them and a changed range is sent as m and b (scopelink.sensors.loop_range / with_loop_range).

Scope screen: Show on screen, the meter's reading as one line at the bottom of the plot while the scope is in
oscilloscope mode (the MULTIMETER list's first row on the scope). Shown only for a scope whose answer has `scope=`
(builds from scopelink.sensors.SCOPE_BUILD on); for an older one the setting is neither shown nor sent.

A Scale unit can be letters, digits and `. + -` from here (the command gate); `%` or `m/s` go into METER.TXT on the
scope's drive. The rows shown follow the chosen sensor; the limits follow the chosen alarm."""
from PySide6 import QtCore, QtWidgets

from scopelink import sensors as sm

from .. import theme
from ..widgets.basic import button, hbox, label, vbox
from ..widgets.controls import Dropdown, Segmented
from ..widgets.section import Section

ROWS = {"off": (), "tc": ("type", "cj", "tunit"), "clamp": ("mva",), "scale": ("m", "b", "sunit"), "rtd": ("rtd", "tunit"),
        "db": ("ref",), "loop": ("rlo", "rhi", "sunit", "ma0", "ma100")}
# the order of the rows: Scale's m, b, Unit and 4-20 mA's Range low, Range high, Unit, Low current, High current
ORDER = ("type", "cj", "tunit", "rtd", "ref", "mva", "rlo", "rhi", "m", "b", "sunit", "ma0", "ma100")
LABELS = {"type": "Type", "cj": "Cold junction", "tunit": "Unit", "mva": "Factor", "rtd": "Type", "ref": "Reference",
          "rlo": "Range low", "rhi": "Range high", "ma0": "Low current", "ma100": "High current", "m": "m", "b": "b",
          "sunit": "Unit"}
TEXTS = ("mva", "rlo", "rhi", "ma0", "ma100", "m", "b", "sunit")      # the rows typed into a line
HINTS = {"mva": "mV per A, 0.1 to 10000", "ma0": "mA at Range low, 0 to 50", "ma100": "mA at Range high, 0 to 50",
         "rlo": "e.g. 0 (0-10 bar)", "rhi": "e.g. 10 (0-10 bar)", "m": "e.g. 6250", "b": "e.g. -25",
         "sunit": "up to 4: letters, digits, . + -", "hi": "in the unit shown", "lo": "in the unit shown"}
UNIT_HINT_LOOP = "none: the reading in %"


def _edit(hint):
    e = QtWidgets.QLineEdit()
    e.setPlaceholderText(hint)
    e.setMinimumWidth(0)
    return e


class SensorBox(QtWidgets.QWidget):
    sendAsked = QtCore.Signal(dict)
    readAsked = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = vbox(self, 6)
        self._filling = False
        self.edited = False                      # the fields hold something the scope does not have yet
        self.section = Section("Sensor")
        self.kind = Dropdown(list(zip(sm.KINDS, sm.KIND_NAMES)), tip="What is connected to the meter")
        self.kind.chosen.connect(self._kind_chosen)
        self.section.add_row("Sensor", self.kind)
        self.fields, self.rows = {}, {}
        self.fields["type"] = Dropdown([(t, t) for t in sm.TC_TYPES], tip="The thermocouple's type")
        spin = QtWidgets.QSpinBox()
        spin.setRange(0, 50)
        spin.setSuffix(" °C")
        spin.setToolTip("The temperature of the meter's sockets")
        self.fields["cj"] = spin
        self.fields["tunit"] = Segmented([("C", "°C"), ("F", "°F"), ("K", "K")], tip="The temperature's unit")
        self.fields["rtd"] = Segmented([("100", "PT100"), ("1000", "PT1000")], tip="The RTD's type")
        self.fields["ref"] = Dropdown(list(zip(sm.REFS, sm.REF_NAMES)), tip="dBm against a load, or dBV")
        for name in TEXTS:
            self.fields[name] = _edit(HINTS[name])
        for name in ORDER:
            self.rows[name] = self.section.add_row(LABELS[name], self.fields[name])
        layout.addWidget(self.section)

        self.alarm_section = Section("Limit alarm")
        self.alarm = Dropdown(list(zip(sm.ALARMS, sm.ALARM_NAMES)), tip="Beep and turn red beyond a limit")
        self.alarm.chosen.connect(self._alarm_chosen)
        self.alarm_section.add_row("Alarm", self.alarm)
        for name, title in (("hi", "High"), ("lo", "Low")):
            self.fields[name] = _edit(HINTS[name])
            self.rows[name] = self.alarm_section.add_row(title, self.fields[name])
        layout.addWidget(self.alarm_section)

        self.screen_section = Section("Scope screen")
        self.fields["scope"] = Segmented(list(zip(sm.SCOPES, ("Off", "On"))),
                                         tip="The meter's reading as one line at the bottom of the plot in oscilloscope mode")
        self.screen_section.add_row("Show", self.fields["scope"])
        self.screen_section.setVisible(False)          # until the scope's answer says it has the setting
        self._has_scope = False
        layout.addWidget(self.screen_section)

        for name, w in self.fields.items():
            if isinstance(w, QtWidgets.QLineEdit):
                w.textEdited.connect(self._touched)
            elif isinstance(w, QtWidgets.QSpinBox):
                w.valueChanged.connect(self._touched)
            else:                                # a Dropdown or Segmented shows what is chosen once told to
                w.chosen.connect(lambda value, w=w: (w.set_value(value), self._touched()))
        row = hbox(None, 6)
        self.send = button("Send to the scope", "primary", tip="One command per setting that differs from the scope's")
        self.read = button("Read again", "small", tip="Show the scope's settings (drops what is not sent)")
        self.send.clicked.connect(lambda: self.sendAsked.emit(self.wanted()))
        self.read.clicked.connect(self._read)
        row.addWidget(self.send)
        row.addWidget(self.read)
        row.addStretch(1)
        layout.addLayout(row)
        self.scope_text = label("", 12, theme.MUTED, mono=True)
        self.scope_text.setWordWrap(True)
        layout.addWidget(self.scope_text)
        self.note = label("", 11.5, theme.MUTED)
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self._show_rows()

    # ---- the fields ----

    def _touched(self, *_):
        if not self._filling:
            self.edited = True

    def _kind_chosen(self, value):
        self.kind.set_value(value)
        self._touched()
        self._show_rows()

    def _alarm_chosen(self, value):
        self.alarm.set_value(value)
        self._touched()
        self._show_rows()

    def _read(self):
        self.edited = False
        self.readAsked.emit()

    def _show_rows(self):
        kind, alarm = self.kind.value or "off", self.alarm.value or "off"
        for name, row in self.rows.items():
            if name == "hi":
                row.setVisible(alarm in ("above", "outside"))
            elif name == "lo":
                row.setVisible(alarm in ("below", "outside"))
            else:
                row.setVisible(name in ROWS.get(kind, ()))
        self.fields["sunit"].setPlaceholderText(UNIT_HINT_LOOP if kind == "loop" else HINTS["sunit"])

    def wanted(self):
        """The settings as the fields have them (scopelink.sensors.SETTINGS), and the 4-20 mA range's ends as
        `range_lo` / `range_hi` (sent as m and b: scopelink.sensors.with_loop_range)."""
        f = self.fields
        out = {"kind": self.kind.value or "off", "alarm": self.alarm.value or "off", "cj": f["cj"].value()}
        for name in ("type", "tunit", "rtd", "ref"):
            if f[name].value is not None:
                out[name] = f[name].value
        for name in ("mva", "ma0", "ma100", "m", "b", "sunit", "hi", "lo"):
            out[name] = f[name].text().strip()
        out["range_lo"], out["range_hi"] = f["rlo"].text().strip(), f["rhi"].text().strip()
        if self._has_scope and f["scope"].value is not None:
            out["scope"] = f["scope"].value
        return out

    def fill(self, state):
        """The fields from the scope's settings (a parse_report dict)."""
        self._filling = True
        try:
            self.kind.set_value(state.get("kind", "off"))
            self.alarm.set_value(state.get("alarm", "off"))
            f = self.fields
            f["cj"].setValue(int(state.get("cj", 25)))
            for name in ("type", "tunit", "rtd", "ref"):
                if name in state:
                    f[name].set_value(state[name])
            for name in ("mva", "ma0", "ma100", "m", "b", "sunit", "hi", "lo"):
                if name in state:
                    f[name].setText(str(state[name]))
            self._has_scope = "scope" in state
            if self._has_scope:
                f["scope"].set_value(state["scope"])
            self.screen_section.setVisible(self._has_scope)
            lo, hi = sm.loop_range(state.get("m"), state.get("b"))     # the range the scope's m and b make
            f["rlo"].setText(lo)
            f["rhi"].setText(hi)
        finally:
            self._filling = False
        self.edited = False
        self._show_rows()

    # ---- showing ----

    def show_sensors(self, controller):
        """What the controller knows: the fields (unless they hold edits not sent), the scope's line, the note."""
        why = controller.why_not()
        state = controller.state
        for w in (self.send, self.read, self.section, self.alarm_section, self.screen_section):
            w.setEnabled(not why)
        if state is not None and not self.edited:
            self.fill(state)
        self.scope_text.setText(self.scope_line(state) if not why else f"not available: {why}")
        text, fine = controller.note
        self.note.setText(text)
        self.note.setStyleSheet(f"color: {theme.MUTED if fine else theme.RED};")
        self.send.setText("Sending …" if controller.waiting else "Send to the scope")

    @staticmethod
    def scope_line(state):
        if state is None:
            return "on the scope: not read yet"
        kind = state.get("kind", "off")
        name = sm.KIND_NAMES[sm.KINDS.index(kind)] if kind in sm.KINDS else kind
        parts = [f"on the scope: {name}"]
        if kind != "off":
            if state.get("val"):
                parts.append(f"{state['val']} {state.get('vunit') or ''}".rstrip())
            elif not state.get("fits"):
                need = sm.FUNCTIONS[sm.KINDS.index(kind)] if kind in sm.KINDS else ""
                parts.append(f"the meter is not in {need}" if need and need != "any" else "no value")
        trip = state.get("trip")
        if state.get("alarm", "off") != "off":
            parts.append({1: "ALARM: above the high limit", 2: "ALARM: below the low limit"}.get(trip, "alarm: inside"))
        if state.get("file") not in (None, "ok"):
            parts.append(f"METER.TXT: {state['file']}")
        return " · ".join(parts)
