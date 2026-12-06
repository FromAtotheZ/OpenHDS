"""The settings panel at the right of the Bench.

Scope settings (channels, horizontal, trigger): every control shows the value the scope reported
(ScopeState) and a click calls `state.request` or `state.step` - the one way a setting is written.
While a set is on its way the control shows the value asked for in grey italics inside a dashed
frame, with "sent, waiting for the read-back" under it; then the read-back takes its place.

The window length (8, 16, 32 ms) is the scope's timebase under another name: its three cards show
what the scope is at (`set_window`, told by the Bench) and a click only reports the choice
(`windowChosen`); the Bench sends it the same way, and the card waits for the read-back like every
other control.

Decoder and Hunt are settings of this program, not of the scope: changing them sends nothing.
The Decoder section's Mode is the protocol a capture is read as; the rows under it are the ones
that protocol has (scopeapp.protocols.uses): the signal or which channel is the clock, the bit
rate, the frame format, the SPI mode and word size, the bit order, the polarity. For DMX / RDM the
bit rate and the format are fixed.
"""
import dataclasses
import time

from PySide6 import QtCore, QtWidgets

from .. import decoding, protocols, theme, units, window
from ..scopestate import PROBES, show
from ..widgets.basic import Check, Toggle, hbox, label, vbox
from ..widgets.controls import Dropdown, Segmented, Stepper
from ..widgets.options import OptionCard
from ..widgets.section import Note, Section

WAITING = "sent, waiting for the read-back"
NOTE_SECONDS = 6.0                  # how long "read back ... in 36 ms" stays under a control


class SettingsPanel(QtWidgets.QFrame):
    decoderChanged = QtCore.Signal()
    protocolShown = QtCore.Signal(str)          # the decoder's protocol (a key of protocols.NAMES), when it is another
    huntChanged = QtCore.Signal()
    windowChosen = QtCore.Signal(str)           # the key of a scopeapp.window.Window

    def __init__(self, state, decoder, hunt_settings, parent=None):
        super().__init__(parent)
        self.setObjectName("aside")
        self.setFixedWidth(304)
        self.state, self.decoder, self.hunt = state, decoder, hunt_settings
        outer = vbox(self, 0, (1, 0, 0, 0))
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        outer.addWidget(scroll)
        host = QtWidgets.QWidget()
        host.setStyleSheet("background: transparent;")
        scroll.setWidget(host)
        scroll.viewport().setStyleSheet("background: transparent;")
        self.layout_ = vbox(host, 8, (12, 10, 12, 10))
        self.notice = label("Not connected. These are the last known settings.", 12, theme.MUTED)
        self.notice.setWordWrap(True)
        self.notice.hide()
        self.layout_.addWidget(self.notice)
        self.body = QtWidgets.QWidget()
        self.sections_layout = vbox(self.body, 6)
        self.layout_.addWidget(self.body)
        self.layout_.addStretch(1)
        self._fade = QtWidgets.QGraphicsOpacityEffect(self.body)
        self._fade.setOpacity(1.0)
        self._fade.setEnabled(False)
        self.body.setGraphicsEffect(self._fade)
        self.steppers, self.segments, self.notes, self.toggles, self.drops = {}, {}, {}, {}, {}
        self.sections = {}
        self._window()
        self._channel(1, "CH1 · A", theme.CH1)
        self._channel(2, "CH2 · B", theme.CH2)
        self._horizontal()
        self._trigger()
        self._decoder()
        self._hunt()
        self.loop_note_text = ""
        state.settingChanged.connect(self._setting_changed)
        state.changed.connect(self.refresh)
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._expire_notes)
        self._timer.start()
        self.refresh()
        self.refresh_decoder()
        self.refresh_hunt()

    # ---- building ----

    def _section(self, key, title, colour=None, first=False, extra=None):
        section = Section(title, colour, first, extra)
        self.sections[key] = section
        self.sections_layout.addWidget(section)
        return section

    def _stepper(self, section, name, path, colour=theme.TEXT, tip=""):
        stepper = Stepper(colour, tip)
        stepper.stepped.connect(lambda direction, p=path: self.state.step(p, direction))
        section.add_row(name, stepper)
        self.steppers[path] = stepper
        self.notes[path] = section.add_note()
        return stepper

    def _segmented(self, section, name, path, options, tip=""):
        seg = Segmented(options, tip=tip)
        seg.chosen.connect(lambda value, p=path: self.state.request(p, value))
        if name is not None:
            section.add_row(name, seg)
            self.notes[path] = section.add_note()
        self.segments[path] = seg
        return seg

    def _window(self):
        """The window length: three cards, each with what it costs."""
        section = self._section("window", "Window", first=True)
        self.window_cards = {}
        for choice in window.WINDOWS:
            card = OptionCard(choice.title, choice.note, f"Window: {choice.title}", choice.detail)
            card.clicked.connect(lambda checked=False, key=choice.key: self.windowChosen.emit(key))
            section.add(card)
            self.window_cards[choice.key] = card
        self.window_note = section.add(Note(indent=2))
        self._window_state = (None, None)

    def set_window(self, current, asked=None):
        """current: window.Current of what the scope is at (None: not known); asked: the key of the
        window that was asked for and has not been read back yet."""
        self._window_state = (current, asked)
        at = current.window.key if current is not None and current.window is not None else None
        for key, card in self.window_cards.items():
            card.set_state(key == at, key == asked)
        self.sections["window"].set_summary(current.text if current is not None else "–")
        entry = self.state.notes.get(window.TIMEBASE)
        if asked is not None:
            self.window_note.set(WAITING)
        elif current is not None and current.window is None:
            self.window_note.set(f"The scope is at {current.text}: none of the three.")
        elif entry is not None:
            self.window_note.set(entry.text, "ok" if entry.ok else "bad")
        else:
            self.window_note.set("")

    def _channel(self, n, title, colour, first=False):
        ch = f":CH{n}"
        toggle = Toggle(f"Channel {n} shown")
        toggle.asked.connect(lambda on, p=f"{ch}:DISPlay": self.state.request(p, "ON" if on else "OFF"))
        self.toggles[f"{ch}:DISPlay"] = toggle
        section = self._section(f"ch{n}", title, colour, first, toggle)
        self._stepper(section, "Volts / div", f"{ch}:SCALe", colour, f"Channel {n} volts per division")
        self._stepper(section, "Position", f"{ch}:OFFSet", theme.TEXT, f"Channel {n} position")
        row = hbox(None, 6)
        coupling = self._segmented(section, None, f"{ch}:COUPling", [("DC", "DC"), ("AC", "AC")], f"Channel {n} coupling")
        probe = Dropdown([(p, p) for p in PROBES], f"Channel {n} probe")
        probe.chosen.connect(lambda value, p=f"{ch}:PROBe": self.state.request(p, value))
        self.drops[f"{ch}:PROBe"] = probe
        row.addWidget(coupling, 1)
        row.addWidget(probe, 1)
        section.add_row("Input", row)
        self.notes[f"{ch}:COUPling"] = section.add_note()
        self.notes[f"{ch}:PROBe"] = section.add_note()
        self.notes[f"{ch}:DISPlay"] = section.add_note()

    def _horizontal(self):
        section = self._section("horizontal", "Horizontal")
        self._stepper(section, "Time / div", ":HORizontal:SCALe", theme.TEXT, "Time per division")
        self._stepper(section, "Position", ":HORizontal:OFFSet", theme.TEXT, "Horizontal position")
        self._segmented(section, "Memory", ":ACQuire:DEPMem", [("4K", "4 k"), ("8K", "8 k")], "Memory depth")

    def _trigger(self):
        section = self._section("trigger", "Trigger", theme.TRIGGER)
        self._segmented(section, "Source", ":TRIGger:SOURce", [("CH1", "CH1"), ("CH2", "CH2")], "Trigger source")
        self._segmented(section, "Edge", ":TRIGger:EDGe", [("RISe", "Rising"), ("FALL", "Falling")], "Trigger edge")
        self._stepper(section, "Level", ":TRIGger:EDGe:LEVel", theme.TRIGGER, "Trigger level")
        self._segmented(section, "Sweep", ":TRIGger:SWEep", [("AUTo", "Auto"), ("NORMal", "Normal"), ("SINGle", "Single")],
                        "Trigger sweep")

    def _decoder(self):
        section = self._section("decoder", "Decoder")
        self.decoder_rows = {}                  # the rows a protocol may or may not have, by the setting they hold
        self._protocol_shown = None
        self.mode = Dropdown(list(protocols.PROTOCOLS), "Decoder mode")
        self.mode.chosen.connect(lambda value: self._decoder_set("protocol", value))
        section.add_row("Mode", self.mode)
        self.signal = Dropdown([(s, decoding.SIGNAL_NAMES[s]) for s in decoding.SIGNALS], "Decoder signal")
        self.signal.chosen.connect(lambda value: self._decoder_set("signal", value))
        self.decoder_rows["signal"] = section.add_row("Signal", self.signal)
        self.clock = Dropdown(list(protocols.CLOCKS), "Which channel is the clock and which the data")
        self.clock.chosen.connect(lambda value: self._decoder_set("clock", value))
        self.decoder_rows["clock"] = section.add_row("Wires", self.clock)
        self.decoder_note = section.add_note()
        self.baud = Dropdown([("250000", "250000")], "Baud rate")
        self.baud.chosen.connect(lambda value: self._decoder_set("baud", value))
        self.decoder_rows["baud"] = section.add_row("Baud", self.baud)
        self.format = Dropdown([("8N2", "8N2")], "Frame format")
        self.format.chosen.connect(lambda value: self._decoder_set("format", value))
        self.decoder_rows["format"] = section.add_row("Format", self.format)
        self.spi_mode = Dropdown(list(protocols.SPI_MODES), "SPI mode: the level the clock rests at (low, high) and the "
                                 "edge that takes a bit (rising, falling)")
        self.spi_mode.chosen.connect(lambda value: self._decoder_set("spi_mode", value))
        self.decoder_rows["spi_mode"] = section.add_row("SPI mode", self.spi_mode)
        self.spi_bits = Dropdown(list(protocols.SPI_BITS), "SPI word size")
        self.spi_bits.chosen.connect(lambda value: self._decoder_set("spi_bits", value))
        self.decoder_rows["spi_bits"] = section.add_row("Word", self.spi_bits)
        self.order = Segmented(list(protocols.ORDERS), px=12.5, tip="Bit order: the data bit sent first")
        self.order.chosen.connect(lambda value: self._decoder_set("order", value))
        self.decoder_rows["order"] = section.add_row("Bit order", self.order)
        self.sample_point = Dropdown(list(protocols.SAMPLE_POINTS), "Sample point: where in the bit it is read")
        self.sample_point.chosen.connect(lambda value: self._decoder_set("sample_point", value))
        self.decoder_rows["sample_point"] = section.add_row("Sample point", self.sample_point)
        self.polarity = Segmented([("auto", "Auto"), ("normal", "Normal"), ("inverted", "Inverted")], px=12.5, tip="Polarity")
        self.polarity.chosen.connect(lambda value: self._decoder_set("polarity", value))
        self.decoder_rows["polarity"] = section.add_row("Polarity", self.polarity)
        self.mode.setToolTip("Decoder mode: what a capture is read as. It is decoded on this PC; nothing is sent to the scope")
        self.baud.setToolTip("Baud rate: bits per second. DMX512 / RDM is always 250000; Auto measures it from the capture")
        self.format.setToolTip("Frame format: data bits, parity, stop bits. DMX512 / RDM is always 8N2")

    def _hunt(self):
        section = self._section("hunt", "Hunt")
        section.add(label("Keep a capture when it has", 12, theme.MUTED))
        self.hunt_checks, self.hunt_fields = {}, {}

        def check(key, text, field=None, tip="", width=64, row=None):
            """A condition: a box, and for most a field with its value. Two short ones share a row."""
            box = Check(text)
            box.toggled.connect(lambda on, k=key: self._hunt_set(k, on))
            self.hunt_checks[key] = box
            if field is None:
                section.add(box)
                return None
            if row is None:
                row = QtWidgets.QWidget()
                hbox(row, 6)
                section.add(row)
            else:
                row.layout().takeAt(row.layout().count() - 1)          # the stretch at its end
                row.layout().addSpacing(6)
            row.layout().addWidget(box)
            edit = QtWidgets.QLineEdit()
            edit.setFixedWidth(width)
            edit.setAccessibleName(tip)
            edit.setToolTip(tip)
            edit.textEdited.connect(lambda text, f=field: self._hunt_set(f, text))
            self.hunt_fields[field] = edit
            row.layout().addWidget(edit)
            row.layout().addStretch(1)
            return row

        check("nack", "a NACK")
        check("any_error", "any error: checksum, framing, timing")
        shared = check("pid_on", "parameter id", "pid", "Parameter id, hex", 52)
        check("start_code_on", "start", "start_code", "Start code, hex", 36, row=shared)
        for field in ("pid", "start_code"):
            self.hunt_fields[field].setStyleSheet("QLineEdit { padding: 0 5px; }")
        self.hunt_checks["start_code_on"].setToolTip("a packet with this start code (hex)")
        check("short_break_on", "a break shorter than", "short_break", "Shortest break")
        check("uid_on", "device", "uid", "Device id, as shown: 7FF1:00000101", 118)
        section.add(label("Then", 12, theme.MUTED))
        row = QtWidgets.QWidget()
        layout = hbox(row, 16)
        for key in ("stop", "save", "beep"):
            box = Check(key)
            box.toggled.connect(lambda on, k=key: self._hunt_set(k, on))
            self.hunt_checks[key] = box
            layout.addWidget(box)
        layout.addStretch(1)
        section.add(row)
        self.coverage_note = label("The loop sees only part of the bus time.", 11.5, theme.MUTED)
        self.coverage_note.setWordWrap(True)
        section.add(self.coverage_note)

    # ---- the scope's settings ----

    def refresh(self):
        state = self.state
        for path, stepper in self.steppers.items():
            text, waiting = state.shown(path)
            stepper.set_text(text, waiting)
        for path, seg in self.segments.items():
            pending = state.pending.get(path)
            seg.set_value(state.value(path), pending.value if pending else None)
        for path, toggle in self.toggles.items():
            toggle.set_on(state.value(path) == "ON", path in state.pending)
        for path, drop in self.drops.items():
            pending = state.pending.get(path)
            drop.set_value(pending.value if pending else state.value(path), pending is not None)
        for n in (1, 2):
            on = state.channel_on(n)
            self.steppers[f":CH{n}:SCALe"].setEnabled(on)
            summary = " · ".join([state.text(f":CH{n}:SCALe"), state.text(f":CH{n}:COUPling"), state.text(f":CH{n}:PROBe")])
            self.sections[f"ch{n}"].set_summary(summary if on else "off")
        head = state.head
        if head is not None:
            self.sections["horizontal"].set_summary(
                f"{units.seconds(head.timebase)} · {units.depth(head.depth)} · {units.sample_rate(head.sample_rate)}")
            if self.loop_note_text:                         # folded away, it still says that the loop holds the sweep
                arrow = {"RISe": "↑", "FALL": "↓"}.get(head.trigger.edge, "")
                self.sections["trigger"].set_summary(
                    f"{head.trigger.channel} {arrow} {state.text(':TRIGger:EDGe:LEVel')} · sweep held")
            else:
                self.sections["trigger"].set_summary(
                    f"{head.trigger.channel} · {show(':TRIGger:EDGe', head.trigger.edge)} · {state.text(':TRIGger:EDGe:LEVel')}")
        for path in self.notes:
            self._note(path)
        self.set_window(*self._window_state)

    def _setting_changed(self, path):
        self.refresh()

    def _note(self, path):
        note = self.notes.get(path)
        if note is None:
            return
        state = self.state
        if path in state.pending:
            note.set(WAITING)
            return
        if path == ":TRIGger:SWEep" and self.loop_note_text:
            note.set(self.loop_note_text)
            return
        entry = state.notes.get(path)
        if entry is None:
            note.set("")
        elif entry.ok:
            note.set(entry.text, "ok")
        else:
            note.set(entry.text, "bad")

    def _expire_notes(self):
        now = time.perf_counter()
        for path, entry in list(self.state.notes.items()):
            if entry.ok and now - entry.when > NOTE_SECONDS:
                del self.state.notes[path]
                self._note(path)
                if path == window.TIMEBASE:
                    self.set_window(*self._window_state)

    def set_loop_note(self, text):
        """What the capture loop holds the sweep at, shown under the Sweep control while it runs."""
        changed = bool(text) != bool(self.loop_note_text)
        self.loop_note_text = text
        self._note(":TRIGger:SWEep")
        if changed:
            self.refresh()

    def set_offline(self, offline):
        self.notice.setVisible(offline)
        self.body.setEnabled(not offline)
        self._fade.setEnabled(offline)
        self._fade.setOpacity(0.42 if offline else 1.0)

    def set_mode_defaults(self, mode):
        """Open the sections the mockups show open for the live view and for the capture loop;
        a section the user has opened or closed by hand is left alone."""
        wanted = {"live": ("ch1", "ch2", "horizontal", "trigger"), "loop": ("window", "hunt"),
                  "offline": ("ch1", "ch2", "horizontal", "trigger")}[mode]
        for key, section in self.sections.items():
            if not section.user_set:
                section.set_open(key in wanted)
        self.refresh()
        self.refresh_decoder()
        self.refresh_hunt()

    # ---- decoder and hunt (this program's own settings) ----

    def _decoder_set(self, key, value):
        if key in ("baud", "format") and self.decoder.protocol == "dmx":
            return                              # fixed for DMX / RDM: the one entry of the list stands for it
        if key == "format":
            key = protocols.format_key(self.decoder.protocol)       # Modbus keeps a format of its own
        elif key == "order":
            key = protocols.order_key(self.decoder.protocol)        # UART and SPI each keep their own
        setattr(self.decoder, key, value)
        self.refresh_decoder()
        self.decoderChanged.emit()

    def set_decoder(self, settings):
        """Take over a whole set of decoder settings (a decoding.DecoderSettings), as if chosen here."""
        for f in dataclasses.fields(settings):
            setattr(self.decoder, f.name, getattr(settings, f.name))
        self.refresh_decoder()
        self.decoderChanged.emit()

    @staticmethod
    def _offer(drop, options, value):
        """Give a list its entries and show the one that is set."""
        drop.set_options(options)
        drop.setText("")                        # so that the same value under a new list is written out again
        drop.set_value(value)

    def refresh_decoder(self, note="", note_bad=False):
        d = self.decoder
        has = protocols.uses(d.protocol)
        dmx = d.protocol == "dmx"
        self.mode.set_value(d.protocol)
        for key, row in self.decoder_rows.items():
            row.setVisible(key in has or (dmx and key in ("baud", "format")))
        if dmx:
            self._offer(self.baud, [("250000", "250000")], "250000")
            self._offer(self.format, [("8N2", "8N2")], "8N2")
        else:
            self._offer(self.baud, [(b, protocols.baud_text(b)) for b in protocols.BAUDS], d.baud)
            self._offer(self.format, list(protocols.formats(d.protocol)), protocols.format_of(d))
        self.signal.set_value(d.signal)
        self.clock.set_value(d.clock)
        self.spi_mode.set_value(d.spi_mode)
        self.spi_bits.set_value(d.spi_bits)
        self.order.set_value(getattr(d, protocols.order_key(d.protocol)))
        self.sample_point.set_value(d.sample_point)
        self.polarity.set_value(d.polarity)
        self.decoder_note.set(note, "bad" if note_bad else None)
        self.sections["decoder"].set_summary(protocols.summary(d))
        if d.protocol != self._protocol_shown:
            self._protocol_shown = d.protocol
            self.protocolShown.emit(d.protocol)

    def _hunt_set(self, key, value):
        if key == "any_error":
            self.hunt.set_any_error(value)
        else:
            setattr(self.hunt, key, value)
        self.sections["hunt"].set_summary(self.hunt.summary())
        self.huntChanged.emit()

    def refresh_hunt(self, coverage=None):
        for key, box in self.hunt_checks.items():
            box.blockSignals(True)
            box.setChecked(bool(self.hunt.any_error if key == "any_error" else getattr(self.hunt, key)))
            box.blockSignals(False)
        for key, edit in self.hunt_fields.items():
            if not edit.hasFocus():
                edit.setText(getattr(self.hunt, key))
        self.sections["hunt"].set_summary(self.hunt.summary())
        if coverage is not None:
            self.coverage_note.setText(f"The loop sees about {coverage * 100:.0f} % of bus time.")
