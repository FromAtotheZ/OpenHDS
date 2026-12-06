"""The Spectrum page's controller: the spectrum of what the Bench has on show.

In the capture loop (and with a session open) that is the capture on show, power averaged with the
captures before it in the history when the page asks for more than one (back to the first taken at
another sample rate or length). In the live view it is the scope's screen trace, 300 points: coarse,
and said so; its average is over the last frames that came while the page was open.

Work is done only while the page is on show (`refresh` returns at once otherwise), and a capture's
spectrum is worked out once per channel and window (`_cache`). Passive throughout: nothing here
sends anything to the scope.
"""
import collections

from PySide6 import QtCore

from . import spectrum, units
from .views.spectrumpage import SOURCE_COLOURS

CACHE = 256                         # spectra of captures kept (a run of 64 under two windows, and room)


class SpectrumBench(QtCore.QObject):
    def __init__(self, bench):
        super().__init__(bench)
        self.bench = bench
        self.page = bench.view.results.spectrum
        self.settings = spectrum.Settings()
        self.result = None                  # the spectrum.Analysis on show
        self.number = None                  # the number of the capture it is of (None: live, or nothing)
        self.asked = 1                      # the average it was asked for
        self._cache = collections.OrderedDict()
        self._live = spectrum.Averager()
        self._frame = None                  # the last live frame taken in
        self._live_why = ""
        self.page.set_settings(self.settings)
        self.page.settingChosen.connect(self.choose)

    # ---- the user's choices ----

    def choose(self, key, value):
        """User: a channel, window, average or scale."""
        if not self.settings.choose(key, value):
            return
        if key in ("source", "window"):     # the live frames held are of the other kind
            self._live.clear()
            self._frame = None
        self.page.set_settings(self.settings)
        self.refresh()

    # ---- what is on show ----

    @property
    def on_show(self):
        return self.bench.view.results.tab == "spectrum"

    def refresh(self):
        """Work out and draw the spectrum of what is on show (nothing while the page is not)."""
        if not self.on_show:
            return
        b = self.bench
        capture = b.history.current if b.mode == "loop" else None
        if capture is not None:
            self._show_capture(capture)
        elif b.mode == "live" and b.online and b._frame is not None:
            self._show_live(b._frame)
        elif not b.online:
            self._show_nothing("No scope connected. The spectrum is of the capture on show, or of the live trace "
                               "while the scope is connected.")
        elif b.mode == "loop":
            self._show_nothing("No capture yet: the spectrum is of the capture on show. Run takes single shots.")
        else:
            self._show_nothing("Waiting for the live trace.")
        b.view.results.set_caption(self.caption())

    def _spectrum_of(self, capture):
        """(Spectrum or None, why) of a capture under the settings, worked out once."""
        key = (id(capture), self.settings.source, self.settings.window)
        found = self._cache.get(key)
        if found is not None and found[0] is capture:
            self._cache.move_to_end(key)
            return found[1], found[2]
        rec, why = spectrum.from_capture(capture, self.settings.source)
        s = None
        if rec is not None:
            try:
                s = spectrum.compute(rec, self.settings.window)
            except ValueError as e:
                why = f"{e}."
        self._cache[key] = (capture, s, why)
        while len(self._cache) > CACHE:
            self._cache.popitem(last=False)
        return s, why

    def _show_capture(self, capture):
        own, why = self._spectrum_of(capture)
        if own is None:
            return self._show_nothing(why)
        spectra = [own]
        for other in reversed(spectrum.together(self.bench.history.captures, capture, self.settings.average)[:-1]):
            s, _ = self._spectrum_of(other)
            if s is None:                   # the channel was not in it: the run ends here
                break
            spectra.append(s)
        self.number = capture.number
        self._show(spectrum.average(spectra), "capture")

    def _show_live(self, frame):
        if frame is not self._frame:
            self._frame = frame
            rec, self._live_why = spectrum.from_frame(frame, self.settings.source)
            if rec is None:
                self._live.clear()
            else:
                try:
                    self._live.add(spectrum.compute(rec, self.settings.window))
                except ValueError as e:
                    self._live.clear()
                    self._live_why = f"{e}."
        s = self._live.mean(self.settings.average)
        self.number = None
        if s is None:
            return self._show_nothing(self._live_why or "Waiting for the live trace.")
        self._show(s, "frame")

    def _show(self, s, what):
        self.result, self.asked = spectrum.analyse(s, 5), self.settings.average
        self.page.show(self.result, self.settings.scale, SOURCE_COLOURS[self.settings.source], self._note(s, what))

    def _show_nothing(self, message):
        self.result, self.number = None, None
        self.page.show_empty(message)

    def _note(self, s, what):
        """The line over the plot: the points and their rate, the window, how many were averaged, the DC
        that was taken out."""
        name = spectrum.window(s.window).name
        rate = units.sample_rate(s.sample_rate)
        points = (f"Coarse: {units.thousands(s.n)} screen points at {rate}" if s.coarse else
                  f"{units.thousands(s.n)} points at {rate}")
        plural = "captures" if what == "capture" else "frames"
        if self.asked == 1:
            averaged = f"one {what}"
        elif s.count == self.asked:
            averaged = f"{s.count} {plural} averaged"
        else:
            averaged = f"{s.count} of {self.asked} {plural} averaged"
        parts = [points, f"{name}, ENBW {s.enbw:.2f} bins", averaged, f"DC {units.volts(s.dc, signed=True)}"]
        if s.clipped:
            parts.append("clipped at the ADC's limits")
        return " · ".join(parts)

    def caption(self):
        """The line at the right of the tab bar: what the spectrum is of and its resolution (short: the
        tab bar leaves it little room; the points and their rate are over the plot)."""
        if self.result is None:
            return ""
        s = self.result.spectrum
        resolution = f"{units.hertz(s.bin_width, 4)} a bin"
        if s.coarse:
            return f"live, coarse · {resolution}"
        return f"capture {units.thousands(self.number)} · {resolution}"
