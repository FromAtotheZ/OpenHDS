"""The Bench controller's part for the Themes page: like benchscreens and benchpanels a mix-in of
scopeapp.bench.Bench. It makes the controller (themes.Themes), connects the page's buttons to it,
and holds the dialogs the page needs from a person: the theme file to open or save, and the colour
dialog (`ask_colour`, replaced in tests and by the screenshot script).

Who may use the link: the page's words are small and change nothing the capture loop or a
measurement depends on, so they may go out between the loop's steps; nothing goes while a firmware
update runs. Every word goes out from a handler of a user's click, through the controller.
"""
import os
import time

from PySide6 import QtGui, QtWidgets

from . import scopethemes as st
from .benchscreens import alive
from .themes import Themes


class ThemePage:
    def _themes_setup(self):
        self.themes = Themes(self.client, confirm=lambda title, text: self.confirm(title, text),
                             blocked=self._themes_blocked, parent=self)
        self.ask_colour = self._ask_colour
        self._themes_note = ("", 0.0)
        self._colour_dialog = None
        v, t = self.window.themes, self.themes
        v.refreshAsked.connect(t.refresh)
        v.openAsked.connect(self.theme_open_clicked)
        v.saveFileAsked.connect(self.theme_save_clicked)
        v.revertAsked.connect(t.revert)
        v.editAsked.connect(self.theme_edit_clicked)
        v.useAsked.connect(t.use)
        v.deleteAsked.connect(t.delete)
        v.colourAsked.connect(self.theme_colour_clicked)
        v.hexEntered.connect(self.theme_hex_entered)
        v.nameEdited.connect(t.set_name)
        v.nameDone.connect(t.name_done)
        v.screenChosen.connect(t.choose_screen)
        v.slotChosen.connect(t.choose_slot)
        v.previewAsked.connect(lambda on: t.start_preview() if on else t.stop_preview())
        v.saveScopeAsked.connect(lambda: t.save_to_scope())
        t.changed.connect(self._show_themes)
        t.said.connect(self._themes_said)

    def _themes_blocked(self):
        if self.updater is not None and self.updater.phase == "running":
            return "A firmware update is running."
        return ""

    def _themes_shown(self, name):
        self.themes.shown(name == "themes")

    # ---- the user's actions that are not one call of the controller ----

    def theme_edit_clicked(self, kind, index):
        t = self.themes
        if kind == "builtin":
            t.edit_builtin(index)
        elif kind == "preset":
            t.edit_preset(index)
        else:
            t.edit_slot(index)

    def theme_open_clicked(self):
        t = self.themes
        folder = os.path.dirname(t.file_path) if t.file_path else t.presets_dir if os.path.isdir(t.presets_dir) else ""
        path = self.ask_open("Open a theme file", folder, "Theme files (*.json);;All files (*)")
        if path:
            t.open_file(path)

    def theme_save_clicked(self):
        t = self.themes
        folder = os.path.dirname(t.file_path) if t.file_path else ""
        path = self.ask_save("Save the theme as a file", os.path.join(folder, st.file_name(t.edited.name or "theme")),
                             "Theme files (*.json)")
        if path:
            t.save_file(path if path.lower().endswith(".json") else path + ".json")

    def theme_hex_entered(self, entry, text):
        t = self.themes
        colour = st.read_colour(text)
        if colour is None:
            if text.strip().upper() != t.edited.colour(entry):
                self._themes_said("That is not a colour. Write # and six hex digits, like #F8E400.")
            self._show_themes()                         # the field shows the colour again
            return
        t.set_colour(entry, colour)

    def theme_colour_clicked(self, entry):
        """User: a swatch. The colour dialog; every colour it passes through is taken at once (so a
        preview on the scope follows it), and Cancel puts the colour back as it was."""
        t = self.themes
        before = t.edited.colour(entry)
        title, _ = st.INFO[entry]
        self.ask_colour(f"Colour {entry}: {title}", before, lambda colour: t.set_colour(entry, colour),
                        lambda: t.set_colour(entry, before))

    def _ask_colour(self, title, initial, live, cancelled):
        """The colour dialog, not modal: live(colour) for every colour shown, cancelled() on Cancel."""
        if self._colour_dialog is not None:
            self._colour_dialog.close()
        dialog = QtWidgets.QColorDialog(QtGui.QColor(initial), self.window)
        dialog.setWindowTitle(title)
        dialog.setOption(QtWidgets.QColorDialog.DontUseNativeDialog, True)     # the native one reports no live colour
        dialog.currentColorChanged.connect(lambda colour: live(colour.name().upper()))
        dialog.colorSelected.connect(lambda colour: live(colour.name().upper()))
        dialog.rejected.connect(cancelled)
        self._colour_dialog = dialog
        dialog.show()
        return dialog

    # ---- what is on show ----

    def _themes_said(self, text):
        self._themes_note = (text, time.perf_counter() + 10.0)
        self._show_themes()

    @alive
    def _show_themes(self):
        if self.window.page != "themes":
            return
        wire = "SIM" if self.client.simulated else "USB"
        t = self.themes
        if not self.online:
            link = f"{wire} · no device"
        elif t.busy or t.reading or t.in_flight:
            link = f"{wire} · link: themes"
        elif self.loop.running:
            link = f"{wire} · link: the capture loop has it"
        else:
            link = f"{wire} · link: {'live trace' if self.live.running else 'idle'}"
        text, until = self._themes_note
        self.window.themes.show_state(t, link, text if time.perf_counter() < until else "")

    def _themes_shutdown(self):
        if self._colour_dialog is not None:
            self._colour_dialog.close()
