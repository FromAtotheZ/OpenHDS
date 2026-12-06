"""The Bench controller's part for the other screens: the Remote page (the scope's own screen and
keys) and the firmware update dialog - who may use the link, what each shows, and the handlers of
their buttons. It is a part of scopeapp.bench.Bench (a mix-in: these are methods of the Bench, kept
here so that the Bench itself stays about the Bench screen).

Rules kept here as there: nothing is sent to the scope but from the handler of a user's action -
a key of the Remote page through Remote, an update through the Updater after Install with the
confirmation ticked.
"""
import datetime
import os
import time


def alive(method):
    """A view update that is skipped once the window is closing (late replies may still come in)."""
    def guarded(self, *args, **kwargs):
        if not self._closed:
            return method(self, *args, **kwargs)
    guarded.__name__, guarded.__doc__ = method.__name__, method.__doc__
    return guarded


class OtherScreens:
    # ---- Remote ----

    def _remote_blocked(self):
        """Why the Remote screen may not use the link right now, or ""."""
        if self.loop.running:
            return "The capture loop is running: stop it to use the scope's screen and keys from here."
        if self.updater is not None and self.updater.phase == "running":
            return "A firmware update is running."
        return ""

    def _page_shown(self, name):
        self._panel_shown(name)                     # the Multimeter and the Generator page (benchpanels)
        self._themes_shown(name)                    # the Themes page (benchthemes)
        if name == "remote":
            r = self.remote
            if r.picture is None and not r.reading and not r.why_no_picture():
                r.refresh()                         # the first picture: the page is about nothing else
            self._show_remote()
        self.refresh_chrome()

    def _remote_said(self, text):
        self._remote_note = (text, time.perf_counter() + 8.0)
        self._show_remote()

    @alive
    def _show_remote(self):
        if self.window.page != "remote":
            return
        r = self.remote
        wire = "SIM" if self.client.simulated else "USB"
        if not self.online:
            link_text = f"{wire} · no device"
        elif r.reading:
            link_text = f"{wire} · link busy: reading the screen, {r.progress()[0] * 100:.0f} %"
        elif self.loop.running:
            link_text = f"{wire} · link: the capture loop has it"
        else:
            link_text = f"{wire} · link: {'live trace' if self.live.running else 'idle'}"
        text, until = self._remote_note
        if not (text and time.perf_counter() < until):
            text = "the live plot is paused while a picture is read" if r.reading else ""
        self.window.remote.show_state(r, link_text, text)

    def save_screen(self):
        """User: save the picture of the scope's screen as a PNG file."""
        if self.remote.picture is None:
            return
        stamp = self.remote.picture_time or datetime.datetime.now()
        path = self.ask_save("Save scope screen", f"scope_screen_{stamp:%Y%m%d_%H%M%S}.png", "PNG (*.png)")
        if path:
            path = path if path.lower().endswith(".png") else path + ".png"
            self._remote_said(f"Saved as {path}" if self.remote.save(path) else f"Could not write {path}")

    # ---- the local SCPI bridge ----

    def _bridge_blocked(self):
        """Why a line of the SCPI bridge waits now, or "": the app is in the middle of something that more than one
        command makes up, and another command in between could spoil it. (The link sends one command at a time
        anyway; a hold of the meter page only quiets the live view.)"""
        if self.loop.running:
            return "the capture loop is running"
        if self.updater is not None and self.updater.phase == "running":
            return "a firmware update is running"
        if self.bode.running:
            return "a Bode sweep is running"
        holds = sorted(self._live_holds - {"multimeter"})
        if holds:
            return "the link is in use for: " + ", ".join(holds)
        if self.sensors.waiting:
            return "sensor settings are on their way to the scope"
        if self.themes.busy:
            return "the Themes page is sending to the scope"
        if self.instrument.pending is not None:
            return "a change of the scope's mode is on its way"
        return ""

    # ---- the Scope menus page of the Device dialog ----

    def _menus_blocked(self):
        """Why the scope's menus are not read now, or "" (reading them changes nothing, but an update has the link)."""
        if self.updater is not None and self.updater.phase == "running":
            return "A firmware update is running."
        return ""

    # ---- the firmware update ----

    def _update_blocked(self):
        """What is in the way of a firmware update, or ""."""
        if self.loop.running:
            return ("The capture loop is running. Stop it first: an update restarts the scope, and the loop has to "
                    "put the scope's settings back before that.")
        if self.hunt.running:
            return "The hunt is running. Stop it first: an update restarts the scope in the middle of the hunt."
        if self.device.backup.running:
            return "The flash backup is running. Let it finish first, or cancel it on the Device dialog's Backup page."
        return ""

    def update_clicked(self):
        """User: Update firmware. Opens the update dialog; nothing is sent before Install."""
        from .updater import Updater
        from .views.updatedialog import UpdateDialog
        if self.updater is not None and self.updater.phase == "running":
            return self.update_dialog.show()
        if self._drives is None:
            if self.client.make_drives is not None:
                self._drives = self.client.make_drives()
            else:
                from .drive import WindowsDrives
                self._drives = WindowsDrives()
        if self.updater is not None:
            self.updater.close()
            self.updater.deleteLater()
        self.updater = Updater(self.client, self._drives, connection=self.connection, timing=self.update_timing,
                               log_dir=self.update_log_dir, parent=self)
        if self.update_dialog is None:
            d = self.update_dialog = UpdateDialog(self.window)
            d.chooseAsked.connect(self.choose_package)
            d.installAsked.connect(self.install_clicked)
            d.lookAsked.connect(lambda: self.updater.look_now())
            d.logAsked.connect(lambda: self.device.open_file(self.updater.log_path))
            d.finished.connect(lambda result: self._update_closed())
        self.updater.changed.connect(self._show_update)
        self.updater.finished.connect(self._update_finished)
        if os.path.isfile(self.default_package):
            self.updater.choose(self.default_package)
        self.update_dialog.confirm.setChecked(False)        # every update is agreed to anew
        self._show_update()
        self.update_dialog.show()
        self.update_dialog.raise_()

    @alive
    def _show_update(self):
        if self.update_dialog is not None and self.updater is not None:
            idle = self.updater.phase == "idle"
            self.update_dialog.show_state(self.updater, self.updater.why_not(self._update_blocked()) if idle else "")

    def choose_package(self):
        current = self.updater.package.path if self.updater.package else self.default_package
        path = self.ask_open("Choose a firmware package", os.path.dirname(current), "Firmware packages (*.upp);;All files (*)")
        if path:
            self.updater.choose(path)

    def install_clicked(self):
        """User: Install, with the confirmation ticked. From here the update runs by itself."""
        u, blocked = self.updater, self._update_blocked()
        if u is None or u.why_not(blocked) or not self.update_dialog.confirm.isChecked():
            return self._show_update()
        self.hold_live("update")
        if not u.start(blocked):
            self.release_live("update")
        self._show_update()

    def _update_finished(self):
        if not self.updater.looking:
            self.release_live("update")
        self.device.refresh()
        self._show_update()

    def _update_closed(self):
        """The update dialog was closed: the app looks for the scope itself again."""
        if self.updater is not None:
            self.updater.close()
        self.release_live("update")
        self.connection.link_changed(self.client.state)
        self.device.refresh()
        self.refresh_chrome()
