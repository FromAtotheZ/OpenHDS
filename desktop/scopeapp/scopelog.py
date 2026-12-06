"""The scope's own packet log on the Bench (the Scope log tab of the results panel).

The patched firmware keeps the packets it decodes in a ring of 128 entries, PC or no PC (fw/packets.c
pkt_log; builds from 28915367 on). `:DECode? L` reads it: one question, one reply of at most 4.4 KB,
the newest entries that fit. `:DECode LOG CLEAR` empties it.

What goes to the scope from here, and when:
  :DECode? L           when the tab is opened and on Read. It changes nothing on the scope.
  :DECode LOG CLEAR    on Clear, the user's click; then the log is read again.
Neither is sent to a firmware from before the log: such a build answers the query with its decode
report, and reads `LOG CLEAR` as `LOG OFF`, which would switch its file log off.
"""
import csv

from PySide6 import QtCore

from scopelink.errors import ScopeLinkError
from scopelink.parsers import ParseError, parse_packet_log

from . import builds

PATH, TEXT, CLEAR = ":DECode", "L", "LOG CLEAR"
LOG_BUILD = 28915367                # the first build of the patch that keeps the log
NO_SCOPE = "No scope connected."
SAYS_NONE = "The scope's OpenHDS build says it keeps no packet log (`:DECode? C`)."
TOO_OLD = (f"This firmware keeps no packet log: it came with build {builds.text(LOG_BUILD)}. "
           "Install a newer build from the Update dialog.")


def has_log(identity):
    """Does the connected firmware keep a packet log? The patch in use (not stock, not safe mode)
    saying it has `plog` (`:DECode? C`), or - a build that does not say - of build 28915367 or later.
    identity: scopelink's Identity, or None."""
    from . import features                      # (features reads LOG_BUILD from here)
    return features.has(identity, "plog")


class ScopeLog(QtCore.QObject):
    def __init__(self, bench):
        super().__init__(bench)
        self.bench = bench
        self.page = bench.view.results.scopelog
        self.log = None                 # scopelink's PacketLog as last read
        self.error = ""                 # why the last question got no log
        self.busy = False               # a question or the clear is on its way
        self.page.readAsked.connect(self.read)
        self.page.clearAsked.connect(self.clear)
        self.page.saveAsked.connect(self.save)
        self.refresh()

    # ---- what the scope can do ----

    @property
    def supported(self):
        client = self.bench.client
        return client.connected and has_log(client.identity)

    def _why_not(self):
        client = self.bench.client
        if not client.connected:
            return NO_SCOPE
        if self.supported:
            return ""
        return SAYS_NONE if getattr(client.identity, "caps", None) is not None else TOO_OLD

    # ---- the user's actions ----

    def read(self):
        """User: Read from scope (and the tab being opened)."""
        if self.busy:
            return
        why = self._why_not()
        if why:
            self.error = why
            return self.refresh()
        try:
            self.bench.client.query(PATH, self._answered, arg=TEXT)
        except ScopeLinkError as e:
            self.error = str(e)
            return self.refresh()
        self.busy = True
        self.refresh()

    def clear(self):
        """User: Clear on scope."""
        if self.busy:
            return
        why = self._why_not()
        if why:
            self.error = why
            return self.refresh()
        try:
            self.bench.client.set(PATH, CLEAR, self._cleared)
        except ScopeLinkError as e:
            self.error = str(e)
            return self.refresh()
        self.busy = True
        self.refresh()

    def save(self, path=None):
        """User: Save as CSV. The packets as last read, oldest first."""
        if self.log is None or not self.log.rows:
            return self.bench.say("Nothing to save yet: Read from scope first.")
        path = path or self.bench.ask_save("Save the scope's packet log", "scope_packet_log.csv", "CSV (*.csv)")
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8") as f:
            out = csv.writer(f)
            out.writerow(["number", "seconds", "result", "count", "packet"])
            for r in self.log.rows:
                out.writerow([r.number, f"{r.seconds:.3f}", r.result, "" if r.count is None else r.count, r.text])
        self.bench.say(f"{len(self.log.rows)} packets written to {path}")

    # ---- replies ----

    def _answered(self, value, error, seconds):
        self.busy = False
        if getattr(self.bench, "_closed", False):
            return
        if error is not None:
            self.error = f"The scope did not answer: {error}"
        else:
            try:
                self.log, self.error = parse_packet_log(value), ""
            except ParseError as e:
                self.error = f"Not a packet log: {e}"
        self.refresh()

    def _cleared(self, value, error, seconds):
        self.busy = False
        if getattr(self.bench, "_closed", False):
            return
        if error is not None:
            self.error = f"The scope did not take the clear: {error}"
            return self.refresh()
        self.read()

    # ---- the page ----

    def note(self):
        if self.error:
            return self.error
        why = self._why_not()
        if why:
            return why
        if self.log is None:
            return "The scope logs every packet it decodes, also with no PC connected."
        if self.log.sent < self.log.packets:
            return (f"The newest {self.log.sent} are on show: the scope keeps {self.log.kept} "
                    f"and one reply holds what fits in 4000 characters.")
        return ""

    def refresh(self):
        able = self.supported and not self.busy
        self.page.set_log(self.log, self.note(), can_read=able, can_clear=able)
