"""The Scope menus view of the Device dialog: every list menu of the scope as the scope shows it, read on demand.

Reading sends `:DECode? R <list>` once for each of the twelve lists (scopelink.menus.LISTS) through the client and
its gate, and nothing else, ever: no setting, no key. The scope changes nothing when it answers. Nothing is asked by
itself either: the view shows what the last Read found, with the time it was read.

Only a scope whose firmware has `rows` is asked (scopeapp.features: its own `:DECode? C`, builds from 29350435 on);
for any other the view says why it stays empty. Not while a firmware update runs (`blocked`).
"""
import datetime

from PySide6 import QtCore

from scopelink import menus
from scopelink.errors import ScopeLinkError
from scopelink.parsers import CAPS_BUILD, ParseError, parse_rows

from . import builds, units

NO_SCOPE = "No scope connected."
NO_PATCH = "The scope runs no OpenHDS firmware, or it is in safe mode: only OpenHDS builds tell their menus."
TOO_OLD = (f"This firmware does not tell its menus: that came with build {builds.text(CAPS_BUILD)}. Install a newer "
           "build from the Update dialog.")
SAYS_NO = "The scope's OpenHDS build says it cannot tell its menus."
HOW = ("Read menus asks the scope for each of its {n} list menus (`:DECode? R`) and shows them as the scope does; "
       "nothing on the scope changes.")


class ScopeMenus(QtCore.QObject):
    changed = QtCore.Signal()

    def __init__(self, client, blocked=None, parent=None):
        super().__init__(parent)
        self.client = client
        self.blocked = blocked or (lambda: "")
        self.lists = {}             # name -> scopelink MenuRows, as last read, in the scope's order
        self.problems = {}          # name -> why that list did not come
        self.waiting = 0            # questions on their way
        self.read_at = None         # when the last reading was complete (the PC's clock)

    @property
    def reading(self):
        return self.waiting > 0

    def why_not(self):
        """Why nothing can be asked now, or ""."""
        c = self.client
        if not c.connected:
            return NO_SCOPE
        if not c.patch:
            return NO_PATCH
        found = c.features
        if not found.has("rows"):
            return SAYS_NO if found.source == "caps" else TOO_OLD
        return self.blocked() or ""

    def read(self):
        """Ask every list once. False when nothing was asked (why_not() says why, or a reading is on its way)."""
        if self.reading:
            return False
        if self.why_not():
            self.changed.emit()
            return False
        self.problems = {}
        fresh = {}

        def done(reply, error, seconds, name):
            self.waiting -= 1
            if error is not None:
                self.problems[name] = str(error) or type(error).__name__
            else:
                try:
                    fresh[name] = parse_rows(reply)
                except ParseError as e:
                    self.problems[name] = str(e)
            if not self.waiting:
                self._finish(fresh)
            self.changed.emit()
        for name in menus.LISTS:
            try:
                self.client.query(menus.PATH, lambda r, e, s, name=name: done(r, e, s, name), arg=menus.query_text(name))
            except ScopeLinkError as e:                      # (cannot happen for the table's own names)
                self.problems[name] = str(e)
                continue
            self.waiting += 1
        if not self.waiting:
            self._finish(fresh)
        self.changed.emit()
        return True

    def _finish(self, fresh):
        self.lists = {name: fresh[name] for name in menus.LISTS if name in fresh}
        self.read_at = datetime.datetime.now()

    # ---- what the view shows ----

    def status(self):
        """One line about the reading: on its way, why not, or when and how many."""
        if self.reading:
            return "Reading the scope's menus…"
        why = self.why_not()
        if why:
            return why
        if self.read_at is None:
            return HOW.format(n=len(menus.LISTS))
        text = (f"Read at {units.clock(self.read_at)}: {len(self.lists)} lists, as the scope showed them then. "
                "Greyed rows do not apply now.")
        if self.problems:
            text += " Not read: " + "; ".join(f"{name} ({why})" for name, why in self.problems.items())
        return text

    def summary(self):
        """What the connected build has, and where that comes from: its own words, or its build number."""
        c = self.client
        found = c.features
        if not found.source:
            return ""
        build = getattr(c.identity, "build", None)
        names = ", ".join(sorted(found.names)) or "none of the features this app knows"
        if found.source == "caps":
            text = f"Build {build} says it has: {names}."
        else:
            text = f"Build {build} does not say what it has; by its build number: {names}."
        if found.modes:
            text += " Modes: " + ", ".join(found.modes) + "."
        return text
