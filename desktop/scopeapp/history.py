"""The history buffer: the last N captures of a session, with pin and label.

A pinned capture is never dropped; of the others only the newest `limit` are kept. `current` is
the capture on show: it follows the newest one until the user steps back or takes hold of it
(`following` False), and then stays where it was put.

No Qt: `listeners` are called with no arguments after every change.
"""


class History:
    def __init__(self, limit=2000):
        self.limit = limit
        self.captures = []          # oldest first
        self.taken = 0              # captures added in all (kept or not)
        self.current = None
        self.following = True
        self.listeners = []

    def _changed(self):
        for listener in list(self.listeners):
            listener()

    # ---- filling ----

    def add(self, capture):
        self.captures.append(capture)
        self.taken = max(self.taken + 1, capture.number)
        loose = [c for c in self.captures if not c.pinned]
        if len(loose) > self.limit:
            drop = set(id(c) for c in loose[:len(loose) - self.limit])
            if self.current is not None and id(self.current) in drop and not self.following:
                drop.discard(id(self.current))             # never pull the capture on show from under the user
            self.captures = [c for c in self.captures if id(c) not in drop]
        if self.following or self.current is None:
            self.current = capture
        self._changed()

    def passed(self, capture):
        """A capture that was taken and is not kept (the long-run recorder dropped its samples): it
        counts, and nothing else changes."""
        self.taken = max(self.taken + 1, capture.number)

    def load(self, captures, taken=None):
        """Replace everything (a session was opened)."""
        self.captures = sorted(captures, key=lambda c: c.number)
        self.taken = taken if taken is not None else (self.captures[-1].number if self.captures else 0)
        self.current = self.captures[-1] if self.captures else None
        self.following = True
        self._changed()

    def clear(self):
        self.load([], 0)

    def drop(self, captures):
        """Let go of these captures (the long-run recorder making room). If the one on show is among
        them, the newest takes its place."""
        gone = {id(c) for c in captures}
        if not gone:
            return
        self.captures = [c for c in self.captures if id(c) not in gone]
        if self.current is not None and id(self.current) in gone:
            self.current, self.following = self.latest, True
        self._changed()

    # ---- looking ----

    @property
    def kept(self):
        return len(self.captures)

    @property
    def pinned(self):
        return sum(1 for c in self.captures if c.pinned)

    @property
    def nbytes(self):
        return sum(c.nbytes for c in self.captures)

    @property
    def latest(self):
        return self.captures[-1] if self.captures else None

    def by_number(self, number):
        for capture in self.captures:
            if capture.number == number:
                return capture
        return None

    def index_of(self, capture):
        for k, c in enumerate(self.captures):
            if c is capture:
                return k
        return -1

    # ---- moving ----

    def show(self, capture):
        """Put a capture on show; showing the newest one resumes following."""
        if capture is None or self.index_of(capture) < 0:
            return False
        self.current = capture
        self.following = capture is self.latest
        self._changed()
        return True

    def hold(self):
        """Stay on the capture on show while newer ones come in, as after a step back. False when
        nothing is on show or it is held already."""
        if self.current is None or not self.following:
            return False
        self.following = False
        self._changed()
        return True

    def older(self):
        k = self.index_of(self.current)
        return self.show(self.captures[k - 1]) if k > 0 else False

    def newer(self):
        k = self.index_of(self.current)
        return self.show(self.captures[k + 1]) if 0 <= k < len(self.captures) - 1 else False

    def can_older(self):
        return self.index_of(self.current) > 0

    def can_newer(self):
        return 0 <= self.index_of(self.current) < len(self.captures) - 1

    # ---- marking ----

    def pin(self, capture, on=True, label=None):
        if capture is None:
            return
        capture.pinned = bool(on)
        if label is not None:
            capture.label = label
        self._changed()

    def label(self, capture, text):
        if capture is None:
            return
        capture.label = text.strip()
        self._changed()
