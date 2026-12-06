"""The Device dialog's controller: what is known about the connected scope, and the actions that
concern the link itself - disconnect and connect, restart, the typed command line, the link-speed
measurement, the log file, and the way into the firmware update.

Each action is a user's click. The ones that reach the scope:
  - Restart scope sends `:DECode REBOOT` after the user has agreed, and not while a capture loop
    runs (its changes to the scope's settings could not be put back);
  - the typed line sends what `typed.parse` lets through, asking first where the command table
    marks a command as cautious. A refusal is written to the command log and nothing is sent;
  - Measure link speed asks questions only (linkspeed.LinkSpeed);
  - Read menus (the Scope menus page) asks `:DECode? R <list>` for each list menu and nothing else
    (scopemenus.ScopeMenus);
  - the switch of the SCPI bridge page starts or stops the local bridge (bridge.Bridge, the Bench's):
    what programs on this PC send through it then goes the way of a typed command, see there;
  - "Back up the scope's flash…" (the Backup page) asks for a folder, then reads the flash twice with
    `:MEMory? F` and nothing else, and writes the backup there (flashbackup.FlashBackup); not while the
    app is busy (the bridge's busy rule), not on a build without the flash read, not in safe mode.
"""
import os

from PySide6 import QtCore, QtGui

from scopelink import Firmware
from scopelink.errors import NotAvailable, PreconditionFailed, ScopeLinkError

from . import builds, flashbackup, typed
from .linkspeed import LinkSpeed, LinkTimes, line as speed_line
from .scopemenus import ScopeMenus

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
        self.menus = ScopeMenus(self.client, blocked=bench._menus_blocked, parent=self)
        self.backup = flashbackup.FlashBackup(self.client, blocked=bench._bridge_blocked,
                                              hold=lambda: bench.hold_live("flash backup"),
                                              release=lambda: bench.release_live("flash backup"), parent=self)
        self.dialog = None
        self.message = ""
        self.hide_polling = True
        self.open_file = lambda path: QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(path))
        self._log_version = None
        self.speed.finished.connect(self.refresh)
        self.menus.changed.connect(self._show_menus)
        self.backup.changed.connect(self._show_backup)
        bench.bridge.changed.connect(self._show_bridge)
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
            d.menusAsked.connect(self.menus.read)
            d.bridgeAsked.connect(self.set_bridge)
            d.backupAsked.connect(self.back_up)
            d.backupCancelAsked.connect(self.backup.cancel)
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
        self._show_menus()
        self._show_bridge()
        self._show_backup()
        self._refresh_log(force=True)

    def _show_menus(self):
        d = self.dialog
        if d is None:
            return
        m = self.menus
        d.show_menus(list(m.lists.values()), m.status(), m.summary(), can_read=not m.reading and not m.why_not(),
                     reading=m.reading)

    def _show_bridge(self):
        d, b = self.dialog, self.bench.bridge
        if d is not None:
            d.show_bridge(b.running, b.port, b.status())

    def _show_backup(self):
        d, b = self.dialog, self.backup
        if d is not None:
            d.show_backup(not b.why_not(), b.running, b.fraction(), b.status())

    def set_bridge(self, on, port):
        """The bridge's switch: on at this port, or off."""
        if on:
            self.bench.bridge.start(port)
        else:
            self.bench.bridge.stop()
        self._show_bridge()

    def _refresh_log(self, force=False):
        d = self.dialog
        if d is not None and d.pages.currentWidget() is d.backup_page:
            self._show_backup()                         # (whether the app is busy now: no signal says when that ends)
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

    def back_up(self):
        """Back up the scope's flash…: not while it cannot (said on the page and in the command log); else the folder
        question - Documents/OpenHDS backups to start with -, then the reading. True when it started."""
        b = self.backup
        if b.running:
            return False
        why = b.why_not()
        if why:
            b.refuse(why)
            return False
        folder = self.bench.ask_folder("Choose the folder for the flash backup (a usb_<date>_<time> folder is made in it)",
                                       flashbackup.default_folder())
        if not folder:
            return False
        return b.start(folder)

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
