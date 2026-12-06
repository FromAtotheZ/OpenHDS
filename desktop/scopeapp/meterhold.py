"""The holds the Multimeter page keeps itself: the reading on show is held by the app, while the
scope goes on measuring. No Qt, and nothing is sent: the scope's own HOLD (`:DMM:HOLD`) is another
thing, and the scope is never told about these.

    Delayed   holds the first reading that comes `delay` seconds (1 to 60, 6 to begin with) after it
              was chosen or let go: time to put the probes on and take the hands away
    Stable    holds once the readings have stayed within 5 digits of each other for 1 second, with
              3 readings at least; anything that is no number (OL, 0 or OL) starts the second again
    Auto      holds like Stable, and lets go by itself when the reading moves by more than 20 digits
              from the one held, or when the probe is taken off: a reading within 50 digits of zero,
              or one that is no number. Such readings are never held; the next stable reading is

A digit is the last place of the reading as the scope's screen has it (meterread.digit), so the same
rule fits every range. Delayed and Stable stay held until the user lets go (`release`); then they
look again (Delayed counts down again). `feed` takes every new reading and says when the hold took
or let go; what is held is whatever the caller hands in as `item` (the controller's reading on show).
"""
import collections

OFF, DELAYED, STABLE, AUTO = "off", "delayed", "stable", "auto"
MODES = ((OFF, "Off"), (DELAYED, "Delayed"), (STABLE, "Stable"), (AUTO, "Auto"))
NAMES = dict(MODES)
DELAY_MIN, DELAY_DEFAULT, DELAY_MAX = 1, 6, 60      # seconds
STABLE_DIGITS = 5                   # the readings of a stable stretch lie within this many digits of each other ...
STABLE_SECONDS = 1.0                # ... for this long ...
STABLE_READINGS = 3                 # ... and are this many at least
MOVE_DIGITS = 20                    # Auto lets go when the reading moves further than this from the one held
ZERO_DIGITS = 50                    # Auto: a reading this close to zero is the probe taken off
_SLACK = 1e-9                       # (relative: a comparison of two digit counts is not spoiled by the float)


class AppHold:
    def __init__(self):
        self.mode = OFF
        self.delay = DELAY_DEFAULT
        self.state = "off"              # off / armed (looking for a reading to hold) / held
        self.item = None                # what is held (None while nothing is)
        self.value = None               # its value when it is a number
        self.held_at = None             # when it was taken
        self.due = None                 # Delayed: the first reading from this time on is held
        self.why = ""                   # why it last let go
        self.holds = 0                  # how often it has held since the app started
        self._run = collections.deque()     # (time, value) of the stretch that may become stable

    @property
    def held(self):
        return self.state == "held"

    def set_mode(self, mode, now, delay=None):
        """User: another hold (or the same with another delay): it starts looking afresh."""
        if mode not in NAMES:
            raise ValueError(f"no such hold: {mode!r}")
        if delay is not None:
            self.delay = int(min(DELAY_MAX, max(DELAY_MIN, round(delay))))
        self.mode = mode
        self.why = ""
        self._arm(now)

    def release(self, now):
        """User: let go of the held reading and look for the next one."""
        if self.mode == OFF:
            return
        self._arm(now)
        self.why = "let go by you"

    def new_quantity(self):
        """The meter measures something else now: a stretch of the old quantity is no stretch."""
        self._run.clear()

    def left(self, now):
        """Delayed: seconds until the next reading is held (0 when it is due); None otherwise."""
        if self.mode != DELAYED or self.state != "armed":
            return None
        return max(0.0, self.due - now)

    def _arm(self, now):
        self.state = "off" if self.mode == OFF else "armed"
        self.item = self.value = self.held_at = None
        self.due = now + self.delay if self.mode == DELAYED else None
        self._run.clear()

    def _take(self, now, reading, item):
        self.state, self.item, self.held_at = "held", item, now
        self.value = reading.value if reading.is_value else None
        self.holds += 1
        self._run.clear()
        return "held"

    # ---- the readings ----

    def feed(self, now, reading, item, digit):
        """A new reading (meterread.Reading) at `now`, `item` being what would be held, `digit` the
        size of its last place (None: not known). Returns "held", "released" or None."""
        if self.mode == OFF:
            return None
        if self.state == "held":
            if self.mode != AUTO:
                return None                                 # Delayed and Stable stay until the user lets go
            if self._probe_off(reading, digit):
                self._arm(now)
                self.why = "the probe was taken off (a reading near zero or no number)"
                return "released"
            if (digit is not None and self.value is not None
                    and abs(reading.value - self.value) > MOVE_DIGITS * digit * (1 + _SLACK)):
                self._arm(now)
                self.why = f"the reading moved by more than {MOVE_DIGITS} digits"
                self._stretch(now, reading.value, digit)        # (the first reading of the next stretch)
                return "released"
            return None
        if self.mode == DELAYED:
            return self._take(now, reading, item) if now >= self.due else None
        if not reading.is_value or digit is None or (self.mode == AUTO and self._probe_off(reading, digit)):
            self._run.clear()
            return None
        if self._stretch(now, reading.value, digit):
            return self._take(now, reading, item)
        return None

    @staticmethod
    def _probe_off(reading, digit):
        if not reading.is_value:
            return True
        return digit is not None and abs(reading.value) <= ZERO_DIGITS * digit * (1 + _SLACK)

    def _stretch(self, now, value, digit):
        """Add a reading to the stretch, dropping its oldest readings while the spread is too wide.
        True: the stretch is stable now."""
        run = self._run
        run.append((now, value))
        band = STABLE_DIGITS * digit * (1 + _SLACK)
        while len(run) > 1 and max(v for _, v in run) - min(v for _, v in run) > band:
            run.popleft()
        return len(run) >= STABLE_READINGS and run[-1][0] - run[0][0] >= STABLE_SECONDS - 1e-6

    # ---- words ----

    def rule(self):
        """What the chosen hold does, in a sentence."""
        if self.mode == DELAYED:
            return f"Holds the first reading {self.delay} s after it was chosen or let go."
        stable = (f"Holds when the readings have stayed within {STABLE_DIGITS} digits for {STABLE_SECONDS:g} s "
                  f"({STABLE_READINGS} readings at least)")
        if self.mode == STABLE:
            return stable + ", until you let go."
        if self.mode == AUTO:
            return (stable + f"; lets go by itself when the reading moves by more than {MOVE_DIGITS} digits, or when "
                    f"the probe is taken off (a reading within {ZERO_DIGITS} digits of zero, or OL).")
        return "The app holds nothing; the reading on show is the newest."
