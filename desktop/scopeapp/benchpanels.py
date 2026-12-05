"""The Bench controller's part for the scope's two other instruments: the Multimeter and the
Generator page. Like benchscreens it is a mix-in of scopeapp.bench.Bench: it makes the three
controllers (instmode.ModeWatch, meter.Meter, generator.Generator), connects the pages' buttons to
them, and settles who uses the link when.

  - The mode is asked for only while one of the two pages is on show (or a multimeter log runs).
  - The multimeter is read only while its page is on show or its log runs, and only in multimeter
    mode; the live view rests meanwhile (`hold_live`), since the scope shows no trace then.
  - Nothing of the mode or the multimeter is touched while the capture loop or a firmware update
    runs: both need the scope as it is.

Every command that changes something goes out from a handler of a user's click here, through the
controllers; the mode is switched only by `instrument.switch`, which asks first.
"""
import os
import time

from PySide6 import QtCore

from . import instmode, theme
from .benchscreens import alive
from .generator import Generator
from .instmode import ModeWatch
from .meter import Meter
from .sensors import POLL, Sensors

PANELS = ("meter", "generator")


class InstrumentPanels:
    def _panels_setup(self):
        ask = lambda title, text: self.confirm(title, text)                    # noqa: E731  (bench.confirm may be replaced)
        self.instrument = ModeWatch(self.client, ask, blocked=self._mode_blocked, parent=self)
        self.meter = Meter(self.client, self.instrument, ask, blocked=self._mode_blocked,
                           hold=lambda: self.hold_live("multimeter"), release=lambda: self.release_live("multimeter"),
                           parent=self)
        self.generator = Generator(self.client, ask, blocked=self._generator_blocked, parent=self)
        self.sensors = Sensors(self.client, blocked=self._mode_blocked, parent=self)
        self._sensor_poll = QtCore.QTimer(self)     # the sensor's line while the Multimeter page is on show
        self._sensor_poll.setInterval(int(POLL * 1000))
        self._sensor_poll.timeout.connect(self.sensors.refresh)
        self._panel_note = ("", 0.0)
        mv, gv = self.window.meter, self.window.generator
        m, g = self.meter, self.generator
        mv.switchAsked.connect(self.mode_switch_clicked)
        gv.switchAsked.connect(self.mode_switch_clicked)
        mv.functionAsked.connect(m.set_function)
        mv.inputAsked.connect(m.set_input)
        mv.rangeStepAsked.connect(m.step_range)
        mv.autoAsked.connect(m.auto_range)
        mv.holdAsked.connect(m.set_hold)
        mv.relAsked.connect(m.set_rel)
        mv.zeroCountsAsked.connect(m.set_zero_counts)
        mv.resetAsked.connect(m.reset_numbers)
        mv.intervalChosen.connect(self.meter_interval_chosen)
        mv.logStartAsked.connect(lambda: m.start_log())
        mv.logStopAsked.connect(m.stop_log)
        mv.openAsked.connect(self.meter_open_clicked)
        mv.closeLogAsked.connect(m.close_log)
        mv.sensor_box.sendAsked.connect(self.sensors.send)
        mv.sensor_box.readAsked.connect(self.sensors.refresh)
        self.sensors.changed.connect(self._show_sensors)
        gv.waveAsked.connect(g.set_wave)
        gv.paramEntered.connect(g.request_text)
        gv.loadAsked.connect(g.set_load)
        gv.loadEntered.connect(g.set_load_text)
        gv.outputAsked.connect(g.set_output)
        gv.busAsked.connect(g.bus_signal)
        gv.refreshAsked.connect(g.refresh)
        m.changed.connect(self._show_meter)
        m.reading.connect(self._show_meter_reading)
        m.said.connect(self._panel_said)
        g.changed.connect(self._show_generator)
        g.said.connect(self._panel_said)
        self.instrument.changed.connect(self._show_panel)
        self.client.stateChanged.connect(lambda state, reason: self._show_model())
        self._show_model()

    def _show_model(self):
        """What the model of the scope settles about the pages: a model without a signal generator
        has its Generator page greyed in the rail, with the reason (the page itself says it too)."""
        absent = self.generator.absent()
        button = self.window.nav.instruments["generator"]
        button.setEnabled(not absent)
        button.setToolTip(absent or "The scope's signal generator")

    # ---- who may use the link ----

    def _mode_blocked(self):
        """Why the mode and the multimeter are left alone right now, or ""."""
        if self.loop.running:
            return "The capture loop is running. Stop it first: it needs the oscilloscope, and puts its settings back when it stops."
        return self._generator_blocked()

    def _generator_blocked(self):
        if self.updater is not None and self.updater.phase == "running":
            return "A firmware update is running."
        return ""

    def _panel_shown(self, name):
        """A page came on show (any page): the two instrument pages read while they are looked at."""
        self.meter.set_active(name == "meter")
        if name == "meter":
            self.sensors.refresh()
            self._sensor_poll.start()
        else:
            self._sensor_poll.stop()
        self.generator.watch(name == "generator")
        self.instrument.watch(name in PANELS or self.meter.log.running)
        if name not in PANELS:
            self.instrument.refresh()               # one question: is the scope an oscilloscope for this page?
        self._show_panel()

    def _mode_hint(self):
        """A line for the Bench while the scope is known to be another instrument, or ""."""
        mode = self.instrument.mode
        if not self.online or mode not in (instmode.DMM, instmode.AG):
            return ""
        return (f"The scope is in {instmode.name(mode)}: what it sends here is no oscilloscope picture. The Multimeter "
                f"and the Generator page have the switch back to oscilloscope mode.")

    # ---- the user's actions that are not one call of a controller ----

    def mode_switch_clicked(self, target):
        """User: the switch button of a page's mode strip."""
        self.instrument.switch(target, rel_on=self.meter.rel is not None)

    def meter_interval_chosen(self, key):
        if not self.meter.log.running:
            self.meter.log_interval = key
            self._show_meter()

    def meter_open_clicked(self):
        path = self.ask_open("Open a multimeter log", self.meter.log_dir if os.path.isdir(self.meter.log_dir) else "",
                             "Multimeter logs (*.csv);;All files (*)")
        if path:
            self.meter.open_log(path)

    # ---- what is on show ----

    def _panel_said(self, text):
        self._panel_note = (text, time.perf_counter() + 10.0)
        self._show_panel()

    def _panel_texts(self):
        wire = self.wire_text()
        if not self.online:
            link = f"{wire} · no device"
        elif self.loop.running:
            link = f"{wire} · link: the capture loop has it"
        elif self.meter.polling:
            link = f"{wire} · link: multimeter readings" + (" · log running" if self.meter.log.running else "")
        else:
            link = f"{wire} · link: {'live trace' if self.live.running else 'idle'}"
        text, until = self._panel_note
        return link, text if time.perf_counter() < until else ""

    @alive
    def _show_panel(self):
        if self.window.page == "meter":
            self._show_meter()
        elif self.window.page == "generator":
            self._show_generator()
        elif self.window.page == "bench":
            self._show_hint()                       # the Bench's line about the scope being another instrument

    @alive
    def _show_meter(self):
        if self.window.page == "meter":
            self.window.meter.show_state(self.meter, self.instrument, *self._panel_texts())
            self._show_sensors()

    @alive
    def _show_sensors(self):
        if self.window.page == "meter":
            self.window.meter.sensor_box.show_sensors(self.sensors)

    @alive
    def _show_meter_reading(self):
        if self.window.page == "meter":
            self.window.meter.show_reading(self.meter)

    @alive
    def _show_generator(self):
        if self.window.page == "generator":
            self.window.generator.show_state(self.generator, self.instrument, *self._panel_texts())

    def _panels_tick(self):
        """From the Bench's timer: times that run (the log's, a note's) and whether a reading is old.
        On the other pages: while the scope was last seen as another instrument, ask now and then
        whether it still is (in oscilloscope mode nothing is asked)."""
        self._show_panel()
        watch = self.instrument
        if (self.online and not watch.watching and watch.mode in (instmode.DMM, instmode.AG)
                and time.perf_counter() - (watch.when or 0) > 3.0):
            watch.refresh()

    def _panel_status(self):
        """What the status card says while the scope is known to be another instrument, or None."""
        mode = self.instrument.mode
        if not self.online or not self.instrument.watching or mode not in (instmode.DMM, instmode.AG):
            return None
        link = "Simulator" if self.client.simulated else "Connected"
        if mode == instmode.DMM:
            m = self.meter
            name = m.function.name if m.function is not None else "Multimeter"
            return (link, True, "DMM", "go" if m.polling else "off", name, theme.GREEN if m.polling else theme.MUTED,
                    f"{m.rate:.0f} readings/s" if m.polling and m.rate else "not being read")
        out = self.generator.value("out")
        return (link, True, "GEN", "go" if out else "stop" if out is False else "off",
                "Output on" if out else "Output off" if out is False else "Generator",
                theme.GREEN if out else theme.MUTED, self.generator.text("wave") if self.generator.value("wave") else "")

    def _panels_shutdown(self):
        self.instrument.watch(False)
        self.generator.watch(False)
        self.meter.set_active(False)
        self.meter.shutdown()
