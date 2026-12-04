"""The Device dialog's controller: what is known about the connected scope, and the actions that
concern the link itself - disconnect and connect, restart, the typed command line, the link-speed
measurement, the log file, and the way into the firmware update.

Each action is a user's click. The ones that reach the scope:
  - Restart scope sends `:DECode REBOOT` after the user has agreed, and not while a capture loop
    runs (its changes to the scope's settings could not be put back);
  - the typed line sends what `typed.parse` lets through, asking first where the command table
    marks a command as cautious. A refusal is written to the command log and nothing is sent;
  - Measure link speed asks questions only (linkspeed.LinkSpeed).
"""
import os

from PySide6 import QtCore, QtGui

from scopelink import Firmware
from scopelink.errors import NotAvailable, PreconditionFailed, ScopeLinkError

from . import builds, typed
from .linkspeed import LinkSpeed, LinkTimes, line as speed_line

SHOWN = 300                     # rows of the command log on show


def facts(client):
    """[(name, value, state)] about the scope the client talks to, or last talked to. state: plain,
    ok (green) or bad (red)."""
    ident = client.identity
    link = ("simulated scope" if client.simulated else "USB 5345:1234 · WinUSB", "plain") if client.connected \
        else ("not connected", "bad")
    if ident is None:
        return [(name, "–", "plain") for name in ("Model", "Stock firmware", "Patch", "Patch build", "Safe mode")] + \
            [("Link", *link)]
    fields = [f.strip() for f in ident.idn.split(",")]
    stock = fields[3] if len(fields) > 3 else "–"
    if ident.firmware is Firmware.PATCHED:
        patch = ("active", "ok") if ident.patch else ("there, but this build is not accepted", "bad")
        safe = ("off", "plain")
    elif ident.firmware is Firmware.SAFE_MODE:
        patch, safe = ("switched off", "bad"), ("on, until the scope restarts", "bad")
    elif ident.firmware is Firmware.STOCK:
        patch, safe = ("not installed", "plain"), ("–", "plain")
    else:
        patch, safe = ("unknown firmware", "bad"), ("–", "plain")
    build = builds.text(ident.build) if ident.firmware in (Firmware.PATCHED, Firmware.SAFE_MODE) else "–"
    model = (f"{ident.display_name} ({ident.model_name})" if getattr(ident, "spec", None) is not None else
             ident.model or (fields[1] if len(fields) > 1 else "–"))          # the name on the case, the internal one
    return [("Model", model, "plain"), ("Stock firmware", stock, "plain"),
            ("Patch", *patch), ("Patch build", build, "plain"), ("Safe mode", *safe), ("Link", *link)]


class Device(QtCore.QObject):
    def __init__(self, bench):
        super().__init__(bench)
        self.bench, self.client = bench, bench.client
        self.times = LinkTimes(self.client, self)
        self.speed = LinkSpeed(self.client, hold=lambda: bench.hold_live("link speed"),
                               release=lambda: bench.release_live("link speed"), parent=self)
        self.dialog = None
        self.message = ""
        self.hide_polling = True
        self.open_file = lambda path: QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(path))
        self._log_version = None
        self.speed.finished.connect(self.refresh)
        self.client.stateChanged.connect(lambda state, reason: self.refresh())
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._refresh_log)

    # ---- the dialog ----

    def show(self):
        """Open the dialog over the window (made at the first call)."""
        if self.dialog is None:
            from .views.devicedialog import DeviceDialog
            d = self.dialog = DeviceDialog(self.bench.window)
            d.connectAsked.connect(self.toggle_connection)
            d.restartAsked.connect(self.restart)
            d.updateAsked.connect(self.update)
            d.sendAsked.connect(self.send)
            d.speedAsked.connect(self.measure)
            d.logFileAsked.connect(self.open_log)
            d.hidePollingChanged.connect(self._hide_polling)
            d.finished.connect(lambda result: self._timer.stop())
        self.message = ""
        self.refresh()
        self._timer.start()
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.command.setFocus()

    def close(self):
        self._timer.stop()
        if self.dialog is not None:
            self.dialog.close()

    def _hide_polling(self, on):
        self.hide_polling = on
        self._refresh_log(force=True)

    def refresh(self):
        d = self.dialog
        if d is None:
            return
        c = self.client
        restartable = c.connected and (c.identity.patch or c.identity.safe)
        d.show_state(facts(c), connected=c.connected, connecting=c.state == "connecting", restartable=restartable,
                     measuring=self.speed.running, speed=speed_line(self.speed.result, self.times, self.speed.problem),
                     message=self.message, last_known=not c.connected and c.identity is not None)
        self._refresh_log(force=True)

    def _refresh_log(self, force=False):
        d = self.dialog
        if d is None or (not force and self._log_version == self.client.log.version):
            return
        self._log_version = self.client.log.version
        d.set_log(self.client.log.exchanges(self.hide_polling, SHOWN))

    def say(self, text):
        self.message = text
        self.refresh()

    # ---- actions ----

    def toggle_connection(self):
        """Disconnect, or Connect: see connection.ConnectionPolicy."""
        self.message = ""
        if self.client.state in ("connected", "connecting"):
            self.bench.disconnect_clicked()
        else:
            self.bench.connect_clicked()
        self.refresh()

    def restart(self):
        """Restart scope: asks first; `:DECode REBOOT`."""
        c = self.client
        if not c.connected:
            return self.say("No scope connected.")
        if self.bench.loop.running:
            return self.say("The capture loop is running. Stop it first: it has to put the scope's settings back "
                            "before the scope restarts.")
        if not self.bench.confirm("Restart the scope?", "The scope switches off its screen, restarts and is back after "
                                                        "a few seconds; the app connects again by itself. Restart now?"):
            return
        try:
            c.set(":DECode", "REBOOT", confirmed=True)
        except ScopeLinkError as e:
            return self.say(f"Not sent: {e}")
        self.say("Restart sent. The app looks for the scope every 2 seconds.")

    def update(self):
        """Update firmware: the update dialog takes over from here."""
        self.message = ""
        self.bench.update_clicked()

    def send(self, text):
        """The typed line. True when the command went to the link."""
        t = typed.parse(text)
        log = self.client.log
        if t.refusal:
            log.refuse(t.text or "(nothing)", t.refusal)
            self._refresh_log()
            return False
        if not self.client.connected:
            log.refuse(t.text, "no scope connected")
            self._refresh_log()
            return False
        if t.caution and not self.bench.confirm("Send this command?", f"{t.command} changes what the scope is doing, "
                                                                     f"not just a setting. Send it?"):
            log.declined(t.text)
            self._refresh_log()
            return False

        def answered(value, error, seconds):
            if isinstance(error, (PreconditionFailed, NotAvailable)):       # the link did not send it
                log.refuse(t.text, str(error))
        try:
            if t.kind == "query":
                self.client.query(t.path, answered, arg=t.value)
            else:
                self.client.set(t.path, t.value, answered, confirmed=t.caution)
        except ScopeLinkError as e:
            log.refuse(t.text, str(e))
            self._refresh_log()
            return False
        if self.dialog is not None:
            self.dialog.command.clear()
        return True

    def measure(self):
        if self.bench.loop.running:
            return self.say("The capture loop is running: stop it first, or the figures are those of the two together.")
        self.message = ""
        if not self.speed.start():
            self.say("No scope connected.")
        self.refresh()

    def open_log(self):
        path = self.client.log_path
        if path and os.path.isfile(path):
            self.open_file(path)
        else:
            self.say("There is no log file yet: nothing was sent in this run.")
