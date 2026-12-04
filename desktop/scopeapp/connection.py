"""When the app looks for the scope by itself, and what it says about that.

The rule:
  - AUTO (the state the app starts in): it connects at the start, and whenever the link is lost or
    the scope restarts it looks again every `period` seconds, so a scope that appears is connected
    without a click;
  - MANUAL: the user pressed Disconnect. The USB link is free for the command-line tools (only one
    program can hold it) and the app stays disconnected until Connect is pressed.

Two things stop the looking without changing the mode: a device that answered but is no scope this
app knows (FOREIGN means nothing more is sent to it; another look would send the identity queries
again, so that waits for the user), and an activity that does its own looking (`hold`: the firmware
update).

A look is first of all a look at the bus (`seen`): where the app can tell whether the scope is
there without opening it, it connects only when the scope has been there for one whole period. A
scope that has just been switched on, or has just restarted, is thus not asked anything in its
first two seconds - the same pause tools/usb_update.py gives it.

No Qt, no link: the Bench tells the policy what happens (`link_changed`, `user_disconnected`,
`user_connects`) and asks it on its timer whether a look is `due()`. `words()` is what the offline
screen shows for the state it is in.
"""
import time
from dataclasses import dataclass

AUTO, MANUAL = "auto", "manual"
LOOK_SECONDS = 2.0


@dataclass(frozen=True)
class Words:
    title: str          # the heading of the offline card
    text: str           # what is going on and what the user can do
    button: str         # the card's button; "" where a look cannot help
    short: str          # the same in two words, for the status card


class ConnectionPolicy:
    def __init__(self, can_look=True, auto=True, period=LOOK_SECONDS, clock=time.perf_counter):
        self.can_look = can_look            # False: this run may not open the scope at all
        self.auto = auto                    # False: no looking on a timer (tests)
        self.period = period
        self.mode = AUTO
        self.held = ""                      # who does the looking instead, in words; "" nobody
        self.next_look = None               # clock time of the next look
        self._clock = clock
        self._seen = False                  # the scope was on the bus at the look before this one

    # ---- what happens ----

    def link_changed(self, state):
        """The link's new state: a link that is lost or restarting is looked for again."""
        if state in ("lost", "restarting") and self._looking_allowed():
            self.next_look = self._clock() + self.period
        else:
            self.next_look = None

    def user_disconnected(self):
        self.mode, self.next_look = MANUAL, None

    def user_connects(self):
        self.mode = AUTO

    def seen(self, present):
        """A look that was due found the scope on the bus (True), not there (False), or could not
        tell (None). Returns True when it is time to connect: at once where nothing can be told,
        else at the second look in a row that finds the scope. Otherwise the next look is scheduled."""
        if present is None:
            self._seen = False
            return True
        connect = bool(present) and self._seen
        self._seen = bool(present) and not connect
        if not connect and self._looking_allowed():
            self.next_look = self._clock() + self.period
        return connect

    def hold(self, who):
        """An activity looks for the scope itself from now on (until release())."""
        self.held, self.next_look = who, None

    def release(self):
        self.held = ""

    # ---- what to do ----

    def _looking_allowed(self):
        return self.mode == AUTO and self.auto and self.can_look and not self.held

    def due(self):
        """Is it time for a look? True once per scheduled look."""
        if self.next_look is None or not self._looking_allowed() or self._clock() < self.next_look:
            return False
        self.next_look = None
        return True

    @property
    def seconds_left(self):
        """Seconds to the next look, or None when none is scheduled."""
        return None if self.next_look is None else max(0.0, self.next_look - self._clock())

    # ---- what to say ----

    def words(self, state, forbidden=None):
        """What the offline screen says in this mode and link state. forbidden: the name of the
        switch that keeps this run away from the real scope, where that is why nobody looks."""
        if self.mode == MANUAL:
            return Words("Disconnected",
                         "You disconnected the scope, so the USB link is free for the command-line tools. The app "
                         "stays disconnected until you press Connect.", "Connect", "disconnected by you")
        if not self.can_look:
            return Words("No scope connected",
                         f"This run may not open the real scope ({forbidden or 'a safety switch'} is set). Start with "
                         "--sim for the simulated scope, or open a saved session.", "", "not looking")
        if self.held:
            return Words("No scope connected", f"The {self.held} is looking for the scope.", "", self.held)
        every = f"every {self.period:.0f} seconds"
        looking = "looking on USB" if self.next_look is not None else "not looking"
        if state == "foreign":
            return Words("Not a scope this app knows",
                         "The device answered, but not as a known model of the HDS200 / HDS300 family with a known "
                         "firmware. Nothing more is sent to "
                         "it, and the app does not ask it again by itself.", "Look again now", "not a known scope")
        if state == "restarting":
            return Words("The scope is restarting",
                         f"The app looks for it {every} and connects by itself when it is back.", "Look again now",
                         "restarting")
        return Words("No scope connected",
                     f"Looking for a scope of the HDS200 / HDS300 family on USB {every}; the app connects by itself when "
                     f"one appears. Only one "
                     "program can hold the link, so close the command-line tools if one of them is running.",
                     "Look again now", looking)
