"""The Themes page's controller: the theme being edited, the scope's own theme slots, and what goes to
the scope (analysis/theme_design.md, "The desktop app").

The theme being edited (`edited`) is a scopethemes.Theme: thirteen colours and a name of up to 15
characters. It comes from a built-in theme, a preset file of themes/, an own slot of the scope or a
theme file on the PC, and goes to a file (Save as) or to the scope.

What goes to the scope from here, and when. Every one of them only after a click, through the
client, so through scopelink's table and gate; the four slot words are never merged in the link's
queue, so they go out in this order:

  :DECode? T            when the page comes on show (once per connection), on Read again, and after
                        each of the actions below: the chosen theme and the eight own slots
  THEme <n>             Use: choose theme n (0..7 built in, 8..15 the own slots 1..8)
  N, P x5, THEme <s+7>  Preview on scope: the edited theme into own slot s in the scope's RAM, and that
                        slot chosen, so the real screen shows it. While the preview runs every change of
                        a colour goes out as a P of its own (neighbouring entries together; changes made
                        while one is on its way go out together after it) and a new name when its field
                        is left. The file of the slot is not touched
  N, P x5, THEme <n>    Stop preview: the slot's colours and name as they were, where it held a theme, and
                        the theme that was chosen before. An empty slot keeps the previewed colours in RAM
                        until the scope restarts (to empty it would write its file); the page says so
  N, P x5, SAVE         Save to scope, then `:DECode? T`: the slot read back must hold what was sent,
                        else the page says "not confirmed". Asks first where the slot holds another theme
  DEL                   Delete, after the question: the slot and its file are emptied

Nothing is sent to a firmware without the own slots (scopethemes.has_themes): the stock firmware, safe
mode, and builds before 29184522, which know THEme 0..4 only and answer `:DECode? T` with their report
(one from before THEme reads every T word as TEST). Nothing is sent while `blocked()` names another
activity that needs the link (a firmware update).
"""
import datetime
import os

from PySide6 import QtCore

from scopelink.errors import ScopeLinkError
from scopelink.parsers import ParseError, parse_theme_list

from . import builds, scopethemes as st, themescreens

NO_SCOPE = "No scope connected."
TOO_OLD = (f"This firmware has no own themes: they came with build {builds.text(st.THEME_BUILD)}. Install a newer "
           f"build from the Update dialog. Theme files on the PC still open and save.")
SAYS_NONE = ("The scope's OpenHDS build says it has no own themes (`:DECode? C`). Theme files on the PC still open "
             "and save.")
SAFE = "The scope is in safe mode: the patch is off until it restarts, and the themes with it."
NO_PATCH = (f"This firmware has no own themes: they come with the patched firmware, build {st.THEME_BUILD} or later. "
            f"Theme files on the PC still open and save.")
BUSY = {"read": "reading the scope's themes", "use": "choosing the theme", "preview": "starting the preview",
        "stop": "ending the preview", "save": "saving to the scope", "delete": "deleting"}


class Themes(QtCore.QObject):
    changed = QtCore.Signal()               # something on show changed
    said = QtCore.Signal(str)               # a sentence for the user

    def __init__(self, client, confirm, blocked=None, presets_dir=st.PRESETS_DIR, parent=None):
        super().__init__(parent)
        self.client, self.confirm = client, confirm
        self._blocked = blocked or (lambda: "")
        self.presets = st.load_presets(presets_dir)           # [(Theme, path)] of themes/ beside the program
        self.presets_dir = presets_dir
        self.edited = st.STOCK                                  # the theme being edited
        self.base = st.STOCK                                    # what was loaded last: "changed" is against it
        self.source = "Built in: Stock (theme 0)"
        self.file_path = ""                                     # the theme file last opened or saved
        self.screen = "scope"                                   # the preview screen on show
        self.slot = 1                                           # the own slot the scope buttons act on
        self.themes = None                                      # parsers.ThemeList as last read; None: not read
        self.read_at = None
        self.reading = False
        self.busy = ""                                          # a key of BUSY while an action is on its way
        self.preview = None                                     # the own slot the preview runs in
        self._before = None                                     # (theme number, OwnTheme) from before the preview
        self._on_scope = {}                                     # preview: entry -> RGB565 sent to the slot
        self._name_on_scope = None
        self._name_due = False                                  # preview: the name goes out at the next chance
        self._flight = 0                                        # preview: colour words on their way
        self._errors = []
        self.result = ("", "")                                  # (text, "ok" / "bad" / "") of the last action
        self.watching = False                                   # the page is on show
        self._read_this_link = False
        client.stateChanged.connect(self._link_changed)

    # ---- what can be done ----

    def why_not(self):
        """Why nothing can go to the scope now, or ""."""
        c = self.client
        if not c.connected or c.identity is None:
            return NO_SCOPE
        ident = c.identity
        if ident.safe:
            return SAFE
        if not ident.patch:
            return NO_PATCH
        if not st.has_themes(ident):
            return SAYS_NONE if getattr(ident, "caps", None) is not None else TOO_OLD
        return self._blocked()

    def why_busy(self):
        return f"Wait: {BUSY[self.busy]}." if self.busy else ""

    @property
    def supported(self):
        return not self.why_not()

    @property
    def current(self):
        """The theme number the scope has chosen, as last read; None when not known."""
        return self.themes.current if self.themes is not None else None

    @property
    def changed_from_base(self):
        return self.edited != self.base

    def checks(self):
        return st.readability(self.edited)

    def screen_palette(self):
        return st.screen_palette(self.edited)

    # ---- the theme being edited ----

    def edit(self, theme, source):
        """Load a theme into the editor. A name the scope would cut is cut here, and said."""
        name = st.clean_name(theme.name)
        self.edited = self.base = st.Theme(name, theme.colours, theme.author)
        self.source = source
        self.result = ((f"The name was cut to {st.NAME_MAX} characters, “{name}”: the scope keeps no more.", "")
                       if name != theme.name else ("", ""))
        self._name_due = True
        self._pump()
        self.changed.emit()

    def edit_builtin(self, number):
        theme = st.BUILTIN[number]
        self.edit(theme, f"Built in: {theme.name} (theme {number})")

    def edit_preset(self, index):
        theme, path = self.presets[index]
        self.edit(theme, f"Preset: {os.path.basename(path)}")

    def edit_slot(self, slot):
        own = self.themes.slot(slot) if self.themes is not None else None
        if own is None or not own.used:
            return False
        self.slot = slot
        self.edit(st.from_slot(own), f"Own slot {slot} on the scope")
        return True

    def set_colour(self, entry, colour):
        """A colour of the editor (from the colour dialog or the hex field). In a preview it goes out at once."""
        colour = st.read_colour(colour)
        if colour is None or entry not in st.ENTRIES or colour == self.edited.colour(entry):
            return False
        self.edited = self.edited.with_colour(entry, colour)
        self._pump()
        self.changed.emit()
        return True

    def set_name(self, text):
        name = st.clean_name(text)
        if name != self.edited.name:
            self.edited = self.edited.with_name(name)
            self.changed.emit()

    def name_done(self):
        """The name field was left (or Enter): in a preview the name goes out now."""
        self._name_due = True
        self._pump()

    def revert(self):
        """Back to what was loaded last."""
        self.edited = self.base
        self._name_due = True
        self._pump()
        self.changed.emit()

    def choose_screen(self, key):
        if key in themescreens.KEYS:
            self.screen = key
            self.changed.emit()

    def choose_slot(self, slot):
        if 1 <= slot <= st.OWN_SLOTS:
            self.slot = slot
            self.changed.emit()

    # ---- files on the PC ----

    def open_file(self, path):
        try:
            theme = st.load_file(path)
        except st.ThemeFileError as e:
            self.result = (f"{os.path.basename(path)} is not a theme this page reads: {e}.", "bad")
            self.changed.emit()
            return False
        self.file_path = path
        self.edit(theme, f"File: {os.path.basename(path)}")
        return True

    def save_file(self, path):
        if not self.edited.name:
            self.result = ("Give the theme a name first.", "bad")
            self.changed.emit()
            return False
        try:
            written = st.save_file(path, self.edited)
        except OSError as e:
            self.result = (f"Could not write {path}: {e.strerror or e}.", "bad")
            self.changed.emit()
            return False
        self.file_path = path
        cut = written.author != self.edited.author.strip()
        self.result = (f"Saved as {path}." + (f" Its author was cut to {len(written.author)} characters: the scope reads "
                                              f"{st.SCOPE_FILE_MAX} bytes of a theme file, no more." if cut else ""), "ok")
        self.changed.emit()
        return True

    # ---- the link ----

    def _link_changed(self, state, reason):
        if state == "connected":
            self._read_this_link = False
            if self.watching:
                self.refresh()
        else:
            self.themes, self.reading, self.busy = None, False, ""
            self.preview, self._before, self._flight = None, None, 0
        self.changed.emit()

    def shown(self, on):
        """The page came on show (on) or went: on show the scope's themes are read once per connection."""
        self.watching = on
        if on and not self._read_this_link and not self.reading and self.supported:
            self.refresh()
        self.changed.emit()

    def refresh(self):
        """User (Read again), or the page coming on show: `:DECode? T`."""
        why = self.why_not() or (self.why_busy() if self.busy else "")
        if why or self.reading:
            if why:
                self.said.emit(why)
            return False
        if not self._ask_list(self._listed):
            return False
        self.reading = True
        self.changed.emit()
        return True

    def _ask_list(self, callback):
        try:
            self.client.query(st.PATH, callback, arg=st.QUERY_TEXT)
        except ScopeLinkError as e:
            self.result = (f"Not asked: {e}", "bad")
            return False
        return True

    def _take_list(self, value, error):
        """The reply to `:DECode? T` -> the ThemeList (also kept), or None with the problem as result."""
        if error is not None:
            self.result = (f"The scope did not answer :DECode? T: {error}", "bad")
            return None
        try:
            themes = parse_theme_list(value)
        except ParseError as e:
            self.result = (f"Not a theme list: {e}", "bad")
            return None
        self.themes, self.read_at, self._read_this_link = themes, datetime.datetime.now(), True
        return themes

    def _listed(self, value, error, seconds):
        self.reading = False
        self._take_list(value, error)
        self.changed.emit()

    # ---- actions: words in order, then the list read back ----

    def _check(self, need_list=False):
        why = self.why_not() or self.why_busy()
        if not why and need_list and self.themes is None:
            why = "Read the scope's themes first (Read again)."
        if why:
            self.result = (why, "bad")
            self.said.emit(why)
            self.changed.emit()
        return not why

    def _run(self, busy, words, done):
        """Send the words in order ((word, confirmed) pairs), then `:DECode? T`; done(themes or None, errors)."""
        self.busy, self._errors = busy, []
        try:
            for word, confirmed in words:
                self.client.set(st.PATH, word, self._step_done, confirmed=confirmed)
        except ScopeLinkError as e:                               # a word the table refuses: a bug here, said
            self._errors.append(e)
        if not self._ask_list(lambda value, error, seconds: self._finished(value, error, done)):
            self.busy = ""
            done(None, self._errors)
        self.changed.emit()

    def _step_done(self, value, error, seconds):
        if error is not None:
            self._errors.append(error)

    def _finished(self, value, error, done):
        self.busy = ""
        themes = self._take_list(value, error)
        done(themes, self._errors)
        self._pump()
        self.changed.emit()

    @staticmethod
    def _error_text(errors):
        return f" ({errors[0]})" if errors else ""

    def use(self, number):
        """User: Use theme `number` on the scope. In a preview the preview ends first (its slot put back)."""
        if not self._check() or not 0 <= number < st.BUILTIN_COUNT + st.OWN_SLOTS:
            return False
        words = self._restore_words() + [(st.use_word(number), False)]
        self.preview, self._before = None, None
        name = st.theme_number_name(number, self.themes)

        def done(themes, errors):
            if themes is not None and themes.current == number and not errors:
                self.result = (f"The scope shows {name} (theme {number}).", "ok")
            else:
                self.result = (f"Not confirmed: the scope did not report theme {number}{self._error_text(errors)}.", "bad")
        self._run("use", words, done)
        return True

    def start_preview(self, slot=None):
        """User: Preview on scope in own slot `slot`: the theme into the slot's RAM, the slot chosen."""
        slot = slot or self.slot
        if self.preview is not None or not self._check(need_list=True):
            return False
        self.slot = slot
        self._before = (self.themes.current, self.themes.slot(slot))
        self.preview = slot
        theme = self.edited
        words = ([st.name_word(slot, theme.name)] if not st.name_problem(theme.name) else []) + \
            st.all_put_words(slot, theme) + [st.use_word(slot + st.BUILTIN_COUNT - 1)]
        self._on_scope = dict(zip(st.ENTRIES, theme.values))
        self._name_on_scope = theme.name if not st.name_problem(theme.name) else None
        self._name_due = False

        def done(themes, errors):
            if errors:
                self.result = (f"The preview did not start as it should{self._error_text(errors)}.", "bad")
            else:
                held = self._before[1]
                self.result = (f"Preview in own slot {slot}: the scope shows this theme, and every change goes out at "
                               f"once. Its file is not touched; Stop preview puts back "
                               f"{'“' + held.name + '”' if held.used else 'the theme chosen before'}.", "ok")
        self._run("preview", [(w, False) for w in words], done)
        return True

    def _restore_words(self):
        """What puts a previewed slot back: its name and colours where it held a theme (RAM only)."""
        if self.preview is None or self._before is None:
            return []
        own = self._before[1]
        if not own.used:
            return []
        theme = st.from_slot(own)
        words = st.all_put_words(self.preview, theme)
        if not st.name_problem(own.name):
            words = [st.name_word(self.preview, own.name)] + words
        return [(w, False) for w in words]

    def stop_preview(self):
        """User: Stop preview. The slot as it was (where it held a theme) and the theme chosen before."""
        if self.preview is None:
            return False
        if self.busy:
            self.said.emit(self.why_busy())
            return False
        if self.why_not():
            self.preview, self._before = None, None
            self.changed.emit()
            return False
        slot, (number, own) = self.preview, self._before
        words = self._restore_words() + [(st.use_word(number), False)]
        self.preview, self._before = None, None

        def done(themes, errors):
            name = st.theme_number_name(number, themes)
            kept = "" if own.used else (f" Own slot {slot} keeps the previewed colours in the scope's memory until it "
                                        f"restarts; nothing was written to its file.")
            ok = themes is not None and themes.current == number and not errors
            self.result = ((f"Preview ended: the scope shows {name} again.{kept}", "ok") if ok else
                           (f"Preview ended, not confirmed: the scope did not report theme {number}"
                            f"{self._error_text(errors)}.{kept}", "bad"))
        self._run("stop", words, done)
        return True

    def save_to_scope(self, slot=None):
        """User: Save to scope in own slot `slot`: name, colours, SAVE, then the slot read back."""
        slot = slot or self.slot
        problem = st.name_problem(self.edited.name)
        if problem:
            self.result = (problem, "bad")
            self.changed.emit()
            return False
        if not self._check(need_list=True):
            return False
        held = self.themes.slot(slot)
        theme = self.edited
        if held.used and not theme.same_on_scope(st.from_slot(held)) and not self.confirm(
                "Replace an own theme",
                f"Own slot {slot} on the scope holds “{held.name}”. Save to scope puts “{theme.name}” in its place and "
                f"writes the file THEME{slot}.TXT on the scope anew. Go on?"):
            self.result = ("Not saved: you chose Cancel.", "")
            self.changed.emit()
            return False
        self.slot = slot
        words = st.theme_words(slot, theme) + [st.save_word(slot)]

        def done(themes, errors):
            own = themes.slot(slot) if themes is not None else None
            if own is not None and own.used and own.colours == theme.values and own.name == theme.name and not errors:
                self.result = (f"Saved in own slot {slot} as “{theme.name}”: the scope read it back the same. It writes "
                               f"THEME{slot}.TXT within a moment and keeps it through power-off.", "ok")
                if self.preview == slot:                          # Stop preview now keeps what was saved
                    self._before = (self._before[0], own)
                    self._on_scope = dict(zip(st.ENTRIES, theme.values))
                    self._name_on_scope = theme.name
                if self.edited == theme:                          # what is edited is now what the slot holds
                    self.base, self.source = theme, f"Own slot {slot} on the scope, saved"
            else:
                what = "the slot was not read back" if own is None else \
                    "the slot is empty" if not own.used else f"the slot holds “{own.name}” with other colours" \
                    if own.colours != theme.values else f"the slot is named “{own.name}”"
                self.result = (f"Not confirmed: {what}{self._error_text(errors)}. Try Save to scope again.", "bad")
        self._run("save", [(w, False) for w in words], done)
        return True

    def delete(self, slot):
        """User: Delete own slot `slot` from the scope (asks first): the slot and its file are emptied."""
        if not self._check(need_list=True):
            return False
        own = self.themes.slot(slot)
        name = f"“{own.name}” (own slot {slot})" if own.used else f"own slot {slot}"
        if not self.confirm("Delete an own theme",
                            f"Delete {name} from the scope? Its file THEME{slot}.TXT on the scope is emptied, and this "
                            f"cannot be undone from here. To keep a copy, choose Edit and then Save as first."):
            self.result = ("Not deleted: you chose Cancel.", "")
            self.changed.emit()
            return False
        if self.preview == slot:
            self.preview, self._before = None, None

        def done(themes, errors):
            gone = themes is not None and not themes.slot(slot).used and not errors
            shown = themes is not None and themes.current == slot + st.BUILTIN_COUNT - 1
            self.result = ((f"Own slot {slot} is empty, and so is its file." +
                            (" The scope shows Stock colours while the empty slot is chosen." if shown else ""), "ok")
                           if gone else (f"Not confirmed: the slot was not reported empty{self._error_text(errors)}.", "bad"))
        self._run("delete", [(st.delete_word(slot), True)], done)
        return True

    # ---- the preview's changes ----

    def _pump(self):
        """In a preview: send what the slot on the scope does not hold yet, one batch at a time."""
        if self.preview is None or self.busy or self._flight or self.why_not():
            return
        values = dict(zip(st.ENTRIES, self.edited.values))
        diff = {e: v for e, v in values.items() if self._on_scope.get(e) != v}
        words = st.put_words(self.preview, diff)
        name = self.edited.name
        if self._name_due and name != self._name_on_scope and not st.name_problem(name):
            words.insert(0, st.name_word(self.preview, name))
            self._name_on_scope = name
        self._name_due = False
        if not words:
            return
        self._on_scope.update(diff)
        self._flight = len(words)
        try:
            for word in words:
                self.client.set(st.PATH, word, self._pumped)
        except ScopeLinkError as e:
            self._flight = 0
            self.result = (f"Not sent: {e}", "bad")

    def _pumped(self, value, error, seconds):
        self._flight = max(0, self._flight - 1)
        if error is not None:
            self.result = (f"A change did not reach the scope: {error}", "bad")
            self.changed.emit()
        if not self._flight:
            self._pump()

    @property
    def in_flight(self):
        return self._flight
