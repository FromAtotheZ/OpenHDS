"""The Bench controller's part for files: saving and reopening a session, and the exports. A part of
scopeapp.bench.Bench (a mix-in, like benchscreens): these are methods of the Bench.

None of this sends anything to the scope. Opening a session stops a running capture loop first.
The exports themselves are text made by scopeapp.export (and scopeapp.report for the session
report); here they are asked for and written.
"""
import csv
import dataclasses
import datetime
import os

from PySide6 import QtCore, QtWidgets

from . import export, report, session
from .sessionlog import SessionLog
from .stats import SessionStats

SIMULATED = ("Recorded from the simulated scope: real captures of RDM traffic and made-up records with faults. Where the "
             "simulator made up the second wire, the figures for B, for A − B and for the common mode are not measurements.")


class BenchFiles:
    # ---- files ----

    def export_clicked(self):
        menu = QtWidgets.QMenu(self.view.toolbar.export)
        menu.addAction("Save session…", self.save_session_dialog).setEnabled(bool(self.history.kept))
        menu.addAction("Open session…", self.open_session_dialog)
        menu.addSeparator()
        for text, action, enabled in self.export_actions():
            if text is None:
                menu.addSeparator()
            else:
                menu.addAction(text, action).setEnabled(enabled)
        button = self.view.toolbar.export
        menu.exec(button.mapToGlobal(QtCore.QPoint(0, button.height() + 2)))

    def export_actions(self):
        """What the Export menu offers: (text, what it does, whether it can be done now); None: a line."""
        capture = self.history.current is not None
        return [("Save session…", self.save_session_dialog, bool(self.history.kept)),
                ("Open session…", self.open_session_dialog, True), (None, None, False),
                ("Waveform of this capture as CSV…", self.export_capture, capture),
                ("Packets of this capture as CSV…", self.export_packets, capture),
                ("Session log as CSV…", self.export_log, bool(self.log.entries)),
                ("Statistics as CSV…", self.export_stats, bool(self.stats.captures)),
                ("RDM transactions as CSV…", self.rdm.export, bool(self.rdm.book.total)), (None, None, False),
                ("Session report as HTML…", self.export_report, bool(self.history.kept or self.stats.captures))]

    def save_session(self, path=None):
        """Write the session file (to its own path, or to the sessions folder under its name)."""
        path = path or self.session_path or session.path_for(self.session_name, self.sessions_dir)
        self.session_path = session.save(path, self.session_data())
        self.view.results.sessions.set_sessions(session.saved_sessions(self.sessions_dir))
        self.say(f"Session saved: {self.session_path}")
        self.refresh_chrome()
        return self.session_path

    def session_data(self):
        """The session as it is now, ready to be written (session.Session)."""
        return session.Session(self.session_name, self.session_started, list(self.history.captures), self.history.taken,
                               self.log.to_json(), self.stats.to_json(),
                               dataclasses.asdict(self.decoder),
                               self.hunt.settings.to_json(), rdm=self.rdm.book.to_json(),
                               recorder=self.recording.recorder.to_json())

    def save_session_dialog(self):
        path = self.ask_save("Save session", self.session_path or session.path_for(self.session_name, self.sessions_dir),
                             f"Sessions (*{session.SUFFIX})")
        if path:
            if not path.endswith(session.SUFFIX):
                path += session.SUFFIX
            name = os.path.basename(path)[:-len(session.SUFFIX)]
            self.session_name = name or self.session_name
            self.save_session(path)

    def open_session_dialog(self):
        path = self.ask_open("Open a saved session", self.sessions_dir, f"Sessions (*{session.SUFFIX})")
        if path:
            self.open_session(path)

    def open_session(self, path):
        """Show a saved session. Needs no scope and sends nothing; a running loop is stopped first."""
        try:
            data = session.load(path)
        except session.SessionError as e:
            self.say(str(e))
            return False
        if self.loop.running:
            self.loop.stop()
        self.session_name, self.session_started, self.session_path = data.name, data.started, data.path
        self.log = SessionLog.from_json(data.log)
        self.stats = SessionStats.from_json(data.stats)
        self.decoder.protocol = "dmx"                       # a file from before the other protocols does not say
        for f in dataclasses.fields(self.decoder):
            if f.name in data.decoder:
                setattr(self.decoder, f.name, type(f.default)(data.decoder[f.name]))
        if data.hunt:
            fresh = type(self.hunt.settings).from_json(data.hunt)
            self.hunt.settings.__dict__.update(fresh.__dict__)
        self._analyses.clear()
        self.selected = None
        self._chosen_entry = self._chosen_stat = None
        self.rdm.load(data.rdm)
        self.recording.load(data.recorder, data.saved)
        self.history.load(data.captures, data.taken)
        self._set_mode("loop")
        self._tab_before = None
        self.view.results.show_sessions_in_log(False)
        self.view.results.set_tab("packets")
        self.view.settings.refresh_decoder()
        self.view.settings.refresh_hunt()
        self._dirty.update(("log", "stats", "history"))
        self.show_current()
        self.refresh_tables()
        self.refresh_chrome()
        return True

    def export_capture(self, path=None):
        """User: the waveform of the capture on show as CSV (time, CH1 and CH2 in volts)."""
        capture = self.history.current
        path = path or self.ask_save("Export capture", f"capture_{capture.number}.csv", "CSV (*.csv)")
        if not path:
            return
        export.write(path, export.waveform_csv(capture))
        self.say(f"Capture {capture.number} written to {path}")

    def export_packets(self, path=None):
        capture = self.history.current
        path = path or self.ask_save("Export packets", f"capture_{capture.number}_packets.csv", "CSV (*.csv)")
        if not path:
            return
        export.write(path, export.packets_csv(capture, self.analysis(capture)))
        self.say(f"Packets of capture {capture.number} written to {path}")

    def session_report(self, generated=None):
        """The export.Report of the session as it is now."""
        if self.client.simulated and self.online:
            source, notes = "simulated scope", [SIMULATED]
        elif self.online:
            source, notes = f"OWON {getattr(self.client.identity, 'display_name', '') or 'scope'} on USB", []
        else:
            source = f"session file {os.path.basename(self.session_path)}" if self.session_path else "no scope connected"
            notes = []
        return report.build(self.session_name, generated or datetime.datetime.now(), source, self.session_started,
                            self.history.captures, self.history.taken, self.stats, self.log, self.rdm.book,
                            self.recording.recorder, self.analysis, notes)

    def export_report(self, path=None, generated=None):
        """User: the session as one HTML file - summary, limits with pass / fail, devices, the worst
        captures as pictures. It needs nothing but a browser to open."""
        safe = "".join(ch if ch.isalnum() or ch in " -_." else "_" for ch in self.session_name).strip() or "session"
        path = path or self.ask_save("Export session report", f"{safe} report.html", "HTML (*.html)")
        if not path:
            return
        export.write(path, export.report_html(self.session_report(generated)))
        self.say(f"Session report written to {path}")

    def export_log(self, path=None):
        path = path or self.ask_save("Export session log", "session_log.csv", "CSV (*.csv)")
        if path:
            self.log.export_csv(path, self.log.filtered(*self.view.results.log.filter()))
            self.say(f"Session log written to {path}")

    def export_stats(self, path=None):
        path = path or self.ask_save("Export statistics", "statistics.csv", "CSV (*.csv)")
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8") as f:
            out = csv.writer(f)
            out.writerow(["sender", "uid", "measure", "min", "mean", "max", "count", "limit", "result"])
            for key, sender in self.stats.senders.items():
                for r in self.stats.timing_rows(key):
                    out.writerow([sender.title, sender.uid or "", r.name, r.min, r.mean, r.max, r.n, r.limit, r.check])
            for card in self.stats.level_cards():
                out.writerow([card.name, card.source, "levels", "", card.levels, "", "", "", card.note])
        self.say(f"Statistics written to {path}")
