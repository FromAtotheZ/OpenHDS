"""The plot with what belongs to it: the readout line above, the overview of the capture, the
waveform, the decoded bytes under it and the time labels - and what each of them shows for a live
frame, a capture, or nothing at all.
"""
import numpy as np
from PySide6 import QtCore, QtWidgets

from .. import theme, units
from ..capture import COUNTS_PER_DIV
from ..widgets.basic import vbox
from ..widgets.strip import InfoStrip
from .plot import ByteLane, OverviewStrip, ScopePlot, TimeAxis

MATH_ZERO = -3.3                     # where the A - B trace has its zero line, divisions
STEPS_125 = (0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1.0, 2.0, 5.0, 10.0, 20.0, 50.0, 100.0, 200.0, 500.0, 1000.0)
EDGES = {"RISe": "↑", "FALL": "↓"}


def math_scale(difference_volts):
    """Volts per division for the A - B trace: the smallest 1-2-5 step that keeps it within 1.6 divisions."""
    if difference_volts is None or len(difference_volts) == 0:
        return 1.0
    lo, hi = np.percentile(difference_volts, [1, 99])
    for step in STEPS_125:
        if (hi - lo) / step <= 1.6:
            return step
    return STEPS_125[-1]


class PlotBlock(QtWidgets.QWidget):
    packetPicked = QtCore.Signal(int)
    panStarted = QtCore.Signal()                # a drag took hold of the waveform
    edgePulled = QtCore.Signal(int)             # ... and went on past the start (-1) or the end (+1) of the record
    stepAsked = QtCore.Signal(int)              # Page Up (-1) / Page Down (+1) on the waveform

    def __init__(self, with_lane=True, compact=False, parent=None):
        super().__init__(parent)
        self.compact = compact                  # the compact window: the plot alone, no strips around it
        layout = vbox(self, 8)
        self.info = InfoStrip()
        layout.addWidget(self.info)
        column = vbox(None, 0)
        self.overview = OverviewStrip()
        column.addWidget(self.overview)
        self.frame = QtWidgets.QFrame()
        radius = "border-radius: 4px;" if compact else ""
        self.frame.setStyleSheet(f"QFrame#plotframe {{ border: 1px solid {theme.LINE}; background: {theme.PLOT}; {radius} }}")
        self.frame.setObjectName("plotframe")
        inner = vbox(self.frame, 0, (1, 1, 1, 1))
        self.plot = ScopePlot()
        inner.addWidget(self.plot)
        column.addWidget(self.frame, 1)
        self.lane = ByteLane()
        column.addWidget(self.lane)
        self.axis = TimeAxis()
        column.addWidget(self.axis)
        layout.addLayout(column, 1)
        self.with_lane = with_lane
        self.mode = "empty"
        self._capture = None
        self._decoded = None
        self._sample_rate = 1.0
        self._position = ""
        self._math_scale = None
        self.plot.viewChanged.connect(self._view_changed)
        self.plot.clicked.connect(self._plot_clicked)
        self.plot.dragStarted.connect(self.panStarted)
        self.plot.edgePulled.connect(self.edgePulled)
        self.plot.stepAsked.connect(self.stepAsked)
        self.lane.packetPicked.connect(self.packetPicked)
        self.overview.packetPicked.connect(self.packetPicked)
        self.overview.windowMoved.connect(self._centre_on)
        self.show_empty()

    # ---- what to show ----

    def _strips(self, capture_mode):
        self.overview.setVisible(capture_mode and not self.compact)
        self.lane.setVisible(capture_mode and self.with_lane and not self.compact)
        self.info.setVisible(not self.compact)
        self.axis.setVisible(not self.compact)

    def show_empty(self, message=None):
        """No traces: the bare screen (no scope, or nothing captured yet)."""
        self.mode = "empty"
        self._capture = self._decoded = None
        self._strips(False)
        self.plot.set_pannable(False)
        self.plot.blank()
        self.plot.set_total(1.0)
        self.axis.set_on(False)
        self.info.set_items([("text", message, theme.MUTED)] if message else [])

    def show_live(self, frame):
        """A live frame: the scope's own screen trace."""
        self.mode = "live"
        self._capture = self._decoded = None
        self._strips(False)
        self.plot.set_pannable(True)
        head = frame.head
        total = 12 * head.timebase
        self.plot.set_total(total, keep_view=True)
        self.axis.set_on(True)
        tags, volts = [], {}
        for name, wave, info, tag, colour in (("ch1", frame.ch1, head.channels[0], "1", theme.CH1),
                                              ("ch2", frame.ch2, head.channels[1], "2", theme.CH2)):
            if wave is None or not info.display:
                self.plot.set_trace(name)
                continue
            t = wave.t - wave.t[0]
            zero = info.offset / COUNTS_PER_DIV
            if wave.envelope:
                self.plot.set_envelope(name, t, wave.v_max / info.scale + zero, wave.v_min / info.scale + zero)
                volts[name] = (t, wave.v_max, wave.v_min)
            else:
                self.plot.set_trace(name, t, wave.v / info.scale + zero)
                volts[name] = (t, wave.v, wave.v)
            tags.append((tag, colour, "left", zero))
        scale = None
        if len(volts) == 2:
            t, top, bottom = volts["ch1"][0], volts["ch1"][1] - volts["ch2"][2], volts["ch1"][2] - volts["ch2"][1]
            scale = math_scale(np.concatenate([top, bottom]))
            self.plot.set_envelope("math", t, top / scale + MATH_ZERO, bottom / scale + MATH_ZERO)
            tags.append(("A−B", theme.MATH, "left", MATH_ZERO))
        else:
            self.plot.set_trace("math")
        trigger = head.trigger
        source = head.channels[0 if trigger.channel == "CH1" else 1]
        if trigger.level is not None and source.display:
            level = trigger.level / source.scale + source.offset / COUNTS_PER_DIV
            self.plot.set_trigger_level(level)
            tags.append(("T", theme.TRIGGER, "right", level))
        else:
            self.plot.set_trigger_level(None)
        wave = frame.ch1 or frame.ch2
        if wave is not None:
            tags.append(("T", theme.TRIGGER, "top", -wave.t[0]))
        self.plot.set_tags(tags)
        points = head.datalen
        self.info.set_items(self._channel_items(head.channels, scale) + [
            ("text", f"{units.seconds(head.timebase)}/div", theme.TEXT), ("gap",),
            ("text", self._trigger_text(trigger.edge, trigger.channel, trigger.level), theme.TRIGGER),
            ("text", f"screen trace · {points} points", theme.MUTED)])
        self._view_changed(*self.plot.view())

    def show_capture(self, capture, decoded=None, lane=None, position=""):
        """A capture: the record of both channels, with its decode if there is one.
        position: `capture 9 150 of 27 305`, or empty for the newest one."""
        new = self._capture is None or self.mode != "capture"
        self.mode = "capture"
        self._capture, self._decoded = capture, decoded
        self._sample_rate = capture.sample_rate
        self._strips(True)
        self.plot.set_pannable(True)
        self.axis.set_on(True)
        self.plot.set_total(capture.duration, keep_view=not new)
        n = capture.valid
        t = np.arange(n) / capture.sample_rate
        tags = []
        for name, channel, tag, colour in (("ch1", 1, "1", theme.CH1), ("ch2", 2, "2", theme.CH2)):
            codes = capture.codes(channel)
            setup = capture.channels[channel - 1]
            if codes is None or not setup.on:
                self.plot.set_trace(name)
                continue
            self.plot.set_trace(name, t, codes[:n].astype(float) / COUNTS_PER_DIV)
            tags.append((tag, colour, "left", setup.offset / COUNTS_PER_DIV))
        scale = None
        if capture.has_a and capture.has_b and capture.has_signal(2):
            difference = capture.volts(1) - capture.volts(2)
            scale = math_scale(difference)
            self.plot.set_trace("math", t, difference / scale + MATH_ZERO)
            tags.append(("A−B", theme.MATH, "left", MATH_ZERO))
        else:
            self.plot.set_trace("math")
        source = capture.channels[0 if capture.trigger_channel == "CH1" else 1]
        if capture.trigger_level is not None and source.on:
            level = capture.trigger_level / source.scale + source.offset / COUNTS_PER_DIV
            self.plot.set_trigger_level(level)
            tags.append(("T", theme.TRIGGER, "right", level))
        else:
            self.plot.set_trigger_level(None)
        tags.append(("T", theme.TRIGGER, "top", capture.trigger_index / capture.sample_rate))
        self.plot.set_tags(tags)
        self.lane.set_lane(lane, capture.sample_rate)
        self.overview.set_capture(f"Capture {units.thousands(capture.number)} · "
                                  f"{units.seconds(capture.depth / capture.sample_rate)}"
                                  if not position else
                                  f"Capture {units.thousands(capture.number)} · {units.clock(capture.time, True)}",
                                  lane.packets if lane else [], n, capture.sample_rate)
        self._position = position
        self._math_scale = scale
        self._view_changed(*self.plot.view())

    # ---- the readout line ----

    def _channel_items(self, channels, scale):
        items = []
        for tag, name, colour, info in (("1", "A", theme.CH1, channels[0]), ("2", "B", theme.CH2, channels[1])):
            on = info.display if hasattr(info, "display") else info.on
            if on:
                items.append(("chip", tag, f"{name} {units.volts(info.scale)}", colour))
        if scale is not None:
            items.append(("chip", "A−B", units.volts(scale), theme.MATH))
        return items

    @staticmethod
    def _trigger_text(edge, channel, level):
        return f"T {EDGES.get(edge, '')} {channel} {units.volts(level) if level is not None else '–'}"

    def _view_changed(self, t0, t1):
        self.axis.set_range(t0, t1, self.plot.total)
        self.lane.set_range(t0, t1)
        self.overview.set_range(t0, t1)
        capture = self._capture
        if self.mode == "capture" and capture is not None:
            tail = (self._position if self._position else
                    f"{units.sample_rate(capture.sample_rate)} · {capture.depth} points")
            reduced = self._decoded is not None and 0 < self._decoded.samples_per_bit < 4
            if reduced and not self._position:  # a longer window: say what the bytes were read from
                n = self._decoded.samples_per_bit
                tail = f"{units.sample_rate(capture.sample_rate)} · {n} sample{'' if n == 1 else 's'} per bit"
            self.info.set_items(self._channel_items(capture.channels, self._math_scale) + [
                ("text", f"view {units.seconds((t1 - t0) / 12)}/div", theme.TEXT),
                ("text", f"scope {units.seconds(capture.timebase)}/div", theme.MUTED), ("gap",),
                ("text", self._trigger_text(capture.trigger_edge, capture.trigger_channel, capture.trigger_level),
                 theme.TRIGGER),
                ("text", tail, theme.MUTED)])

    # ---- moving about ----

    def view(self):
        return self.plot.view()

    def set_view(self, t0, t1):
        self.plot.set_view(t0, t1)

    def land(self, direction):
        """After edgePulled: the capture before (-1) or after (+1) is on show; the window goes to
        the edge that adjoins the one it came from, and the drag goes on."""
        self.plot.land(direction)

    def show_packet(self, start, end, margin=0.06):
        """Bring the samples start..end into view with a little room around them."""
        if self._capture is None:
            return
        t0, t1 = start / self._sample_rate, end / self._sample_rate
        pad = max((t1 - t0) * margin, 2e-5)
        self.plot.set_view(t0 - pad, t1 + pad)

    def _centre_on(self, seconds):
        t0, t1 = self.plot.view()
        half = (t1 - t0) / 2
        centre = min(max(seconds, half), self.plot.total - half)
        self.plot.set_view(centre - half, centre + half)

    def _plot_clicked(self, seconds):
        if self._decoded is None:
            return
        sample = seconds * self._sample_rate
        for packet in self._decoded.packets:
            if packet.start <= sample <= packet.end:
                self.packetPicked.emit(packet.index)
                return
