"""What the simulated scope shows on its own screen: the picture `:SNAP?` returns in the simulator.

Not the real scope's user interface, and it says so in the picture. It draws just enough for the
Remote screen to be tried: the run state, the timebase and volts per division, both traces, and
the keys that were pressed through `:DECode KEY`, so that a key visibly changes the next picture.
In multimeter mode it shows the meter's reading instead of the traces, in generator mode the
waveform, the frequency and whether the output is on.
Without a Qt application (the simulator used from a script) it returns None and the simulator
falls back to its colour bars.
"""
import numpy as np

from . import keys, screenshot, theme

BLACK, BAR = "#000000", "#0d1319"


def render(scope):
    """The simulated screen as :SNAP? bytes, or None when it cannot be drawn."""
    try:
        from PySide6 import QtCore, QtGui
        if QtGui.QGuiApplication.instance() is None:
            return None
        return _draw(scope, QtCore, QtGui)
    except Exception:                               # a picture is not worth a crash of the simulator
        return None


def _draw(scope, QtCore, QtGui):
    w, h = screenshot.WIDTH, screenshot.HEIGHT
    image = QtGui.QImage(w, h, QtGui.QImage.Format_RGB888)
    image.fill(QtGui.QColor(BLACK))
    p = QtGui.QPainter(image)
    font = QtGui.QFont(theme.mono_family())
    font.setPixelSize(10)
    p.setFont(font)
    s = scope.s
    stopped = s["stopped"]
    # the status bar: run state, timebase, volts per division
    p.fillRect(0, 0, w, 20, QtGui.QColor(BAR))
    p.fillRect(3, 3, 30, 14, QtGui.QColor(theme.RED if stopped else theme.GREEN))
    p.setPen(QtGui.QColor(BLACK))
    p.drawText(QtCore.QRect(3, 3, 30, 14), QtCore.Qt.AlignCenter, "STOP" if stopped else "RUN")
    from scopelink.sim import TIMEBASES
    p.setPen(QtGui.QColor(theme.TEXT))
    p.drawText(40, 14, TIMEBASES[s["tb"]])
    p.drawText(110, 14, f"sweep {s['sweep']}")
    for n, colour, x in ((0, theme.CH1, 196), (1, theme.CH2, 258)):
        if s["ch"][n]["display"] == "ON":
            p.setPen(QtGui.QColor(colour))
            p.drawText(x, 14, f"{n + 1} {s['ch'][n]['probe']}")
    mode = s.get("mode", "OSC")
    if mode != "OSC":                               # the scope as multimeter or generator: no traces, a few words
        p.fillRect(0, 20, w, 202, QtGui.QColor(BLACK))
        big = QtGui.QFont(theme.mono_family())
        big.setPixelSize(34)
        p.setFont(big)
        p.setPen(QtGui.QColor(theme.TEXT))
        gen = s["gen"]
        text = scope.meter.screen_text() if mode == "DMM" else f"{gen['wave']}  {gen['freq']:g} Hz"
        p.drawText(QtCore.QRect(0, 60, w, 80), QtCore.Qt.AlignCenter, text.replace("Ω", "Ohm"))
        p.setFont(font)
        p.setPen(QtGui.QColor(theme.MUTED))
        p.drawText(14, 36, "simulated multimeter screen" if mode == "DMM" else
                   f"simulated generator screen · output {gen['out']}")
    # the grid and both traces of the record on show
    p.setPen(QtGui.QColor("#1f2933"))
    for k in range(1, 12 if mode == "OSC" else 0):
        p.drawLine(10 + k * 25, 22, 10 + k * 25, 221)
    for k in range(1, 8 if mode == "OSC" else 0):
        p.drawLine(10, 22 + k * 25, 310, 22 + k * 25)
    if scope.loaded and mode == "OSC":
        record = scope.loaded[scope.live_record() % len(scope.loaded)]
        for n, codes, colour in ((0, record.ch1, theme.CH1), (1, record.ch2, theme.CH2)):
            if codes is None or s["ch"][n]["display"] != "ON":
                continue
            a = np.asarray(codes, dtype=float)
            picked = a[np.linspace(0, len(a) - 1, 300).astype(int)]
            ys = np.clip(122 - picked * 100 / 128, 23, 220)
            p.setPen(QtGui.QColor(colour))
            p.drawPolyline([QtCore.QPointF(10 + k, float(y)) for k, y in enumerate(ys)])
    # what this picture is, and the keys that reached the simulator
    if mode == "OSC":
        p.setPen(QtGui.QColor(theme.MUTED))
        p.drawText(14, 36, "simulated scope screen")
    pressed = list(scope.keys)
    if pressed:
        names = [keys.BY_NUMBER[k].name if k in keys.BY_NUMBER else str(k) for k in pressed[-4:]]
        p.setPen(QtGui.QColor(theme.TEXT))
        p.drawText(14, 50, f"{len(pressed)} keys · last: " + ", ".join(names))
    p.fillRect(0, 222, w, 18, QtGui.QColor(BAR))
    last = pressed[-1] if pressed else None
    for k in range(4):
        box = QtCore.QRect(k * 80, 222, 80, 18)
        if last == k + 1:
            p.fillRect(box.adjusted(2, 2, -2, -2), QtGui.QColor("#1e2a36"))
        p.setPen(QtGui.QColor(theme.TEXT))
        p.drawText(box, QtCore.Qt.AlignCenter, f"F{k + 1}")
    p.end()
    raw = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(h, image.bytesPerLine())
    return screenshot.from_rgb(raw[:, :3 * w].reshape(h, w, 3))   # scan lines may be padded: 3 * w of each
