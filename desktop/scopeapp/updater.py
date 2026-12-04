"""The firmware update, step by step: the sequence of tools/usb_update.py (the proven hands-off
update) driven from the app, with its checks kept.

  1 check     read the package again (CRC, sections, model, stock version; unchanged since it was
              chosen) and ask the scope for its `:DECode?` report: the build it runs now.
  2 arm       `:DECode UPDATE <delay>`: the scope turns into a small drive and restarts by itself
              `delay` seconds later. Wait for the drive: the new drive letter that is removable,
              below 64 MB and has a `system` directory (drive.find_drive), for `drive_timeout`.
  3 copy      the package -> <drive>/Scope.upp, synced, read back past the cache, compared by
              SHA-256, one retry (drive.install_package); not started when less than `margin`
              seconds are left before the restart (a restart in mid-write could damage the FAT).
              Then the volume is flushed, locked and dismounted, best effort.
  4 restart   the scope restarts when its delay is over, its bootloader installs the package, and
              the scope comes back as a scope. The app looks every `look_every` seconds (the bus is
              listed, nothing is sent), gives a scope that has appeared `settle` seconds, connects.
  5 confirm   read `:DECode?` again and compare the build number with the one before and with the
              package's.

What can go wrong, and what then: a package that fails step 1 sends nothing. From step 2 on the
scope restarts by itself whatever the PC does; when no drive shows up, or the copy cannot start in
time, or the copy fails, nothing (or nothing intact) is on the drive and the bootloader - which
checks the package CRC before it erases anything - leaves the firmware as it was. So steps 4 and 5
always run: the outcome says which build the scope reports afterwards. When the scope has not come
back `unconfirmed_after` seconds after its restart, the outcome is "not confirmed" and the looking
goes on until the scope is found or the dialog is closed.

The Updater holds the connection policy meanwhile (it does the looking) and never runs while a
capture loop or a hunt is running: `why_not(blocked)` is the gate, and the dialog asks for an
explicit confirmation before `start()`.

Durations are in `Timing`; `speed` divides them all (the simulator's own `speed`), so the tests
run the whole sequence in a second or two against a simulated scope and a folder for a drive.
"""
import collections
import datetime
import os
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Optional

from PySide6 import QtCore

from scopelink import Firmware, parsers
from scopelink.errors import ScopeLinkError

from . import builds, drive, links, package

FRESH_UP_MS = 60000                            # an uptime below this means it has just restarted
STRIPS_READS = 5                               # status reads for st=0 after `:DECode X 0`, as tools/usb_update.py
STRIPS_WAIT = 0.5                              # seconds before each: st= follows on the firmware's next display pass
STRIPS_REMINDER = ("Screen memory was switched from Strips to Full for the update: switch it back on the scope under "
                   "System > Screen memory.")
CHECK, ARM, COPY, RESTART, CONFIRM = "check", "arm", "copy", "restart", "confirm"
TITLES = collections.OrderedDict((
    (CHECK, "Check the package: CRC, model, version"),
    (ARM, "Ask the scope to become a drive"),
    (COPY, "Copy Scope.upp and read it back"),
    (RESTART, "Scope restarts and installs"),
    (CONFIRM, "Reconnect and compare the build number"),
))
ADVICE = ("Wait. The app keeps looking every 2 s and finishes the last step by itself.",
          "Unplug the USB cable, plug it in again, then switch the scope off and on.",
          "If it starts but misbehaves, hold Back while switching on. Safe mode keeps the patch off, and the update "
          "can be run again from there.")
WARNING = ("There is no way back to the old firmware without the debug probe. Installing also formats the internal "
           "drive of the scope and resets its settings.")

Status = collections.namedtuple("Status", "build up_ms safe_mode")


@dataclass
class Timing:
    delay: int = 45                 # seconds from the command to the scope's restart (10..240), as sent
    drive_timeout: float = 30.0     # wait for the drive
    drive_poll: float = 0.5
    margin: float = 5.0             # the copy must be done this long before the restart
    look_every: float = 2.0
    settle: float = 2.0             # let the firmware finish starting before it is asked
    unconfirmed_after: float = 60.0     # no scope this long after its restart: say so, keep looking
    answer_tries: int = 5           # connects that get no answer before giving up
    tick: float = 0.1
    speed: float = 1.0              # divides every duration: the simulator's speed
    expected: dict = field(default_factory=lambda: {CHECK: 0.2, ARM: 4.0, COPY: 9.0, RESTART: 7.0})

    def s(self, seconds):
        return seconds / self.speed


@dataclass
class Step:
    key: str
    title: str
    state: str = "todo"             # todo, doing, done, failed
    note: str = ""
    started: Optional[float] = None
    seconds: Optional[float] = None
    fraction: Optional[float] = None    # progress of the copy


@dataclass
class Outcome:
    confirmed: bool
    headline: str
    detail: str
    advice: tuple = ()
    still_looking: bool = False
    build: Optional[int] = None     # what the scope reports now, where it was read


def status_of(report_text):
    """build=, up= and safe mode of a `:DECode?` report."""
    report = parsers.parse_decode_report(report_text)
    return Status(report.build, report.up_ms, report.safe_mode)


def strips_of(report_text):
    """The first figure of st=<on>/<generation>/<frames>/<ms>/<passes> in a `:DECode?` report: False
    for 0 (strips do not draw the screen), True for anything else, None without the field (a build
    from before strips, safe mode, no report). As parse_strips of tools/usb_update.py."""
    lines = report_text.strip().splitlines() if isinstance(report_text, str) else []
    m = re.search(r"(?:^|\s)st=(\d+)/", lines[0]) if lines else None
    return None if m is None else int(m.group(1)) != 0


def verdict(old, new, same_ok=False, elapsed_ms=None):
    """(ok, message) from the status before and after the restart, as tools/usb_update.py judges it.
    elapsed_ms: time since the command went out; a scope that has been up for longer has not restarted."""
    fresh = (new.up_ms is not None and new.up_ms < FRESH_UP_MS
             and (elapsed_ms is None or new.up_ms < elapsed_ms))
    if new.build != old.build:
        return True, "the build changed: the package was installed"
    if same_ok and fresh:
        return True, "same build, freshly restarted"
    if new.build is None:
        return False, "no build= before or after the restart: cannot tell whether the package was installed"
    return False, (f"the scope came back with the same build ({new.build}): the package was probably "
                   "rejected or not found")


def judge(old, new, package_build, copied, elapsed_ms=None, why_not_copied=""):
    """The Outcome of an update whose scope came back: old / new Status, the package's build number,
    whether the copy was made and proven."""
    changed, message = verdict(old, new, elapsed_ms=elapsed_ms)
    was = builds.text(old.build)
    if not copied and not changed:
        return Outcome(False, f"Not installed. The scope runs build {builds.text(new.build)} as before.",
                       f"{why_not_copied} Nothing intact was on its drive when it restarted, so its bootloader had "
                       f"nothing to install.", build=new.build)
    odd = "" if copied else f" {why_not_copied} The scope installed what was on its drive all the same."
    if changed and (package_build is None or new.build == package_build):
        if new.build is None:
            return Outcome(True, "Installed. The scope no longer reports a patch build.",
                           f"It ran {was} before. The package holds no patched firmware, and the scope now answers "
                           f"as one without: that is the change the package makes.{odd}", build=None)
        return Outcome(True, f"Installed. The scope runs build {new.build}.",
                       f"It ran {was} before. The build number was read back from the scope after the restart, so "
                       f"this is confirmed.{odd}", build=new.build)
    if changed:
        return Outcome(False, f"Not confirmed. The scope runs build {builds.text(new.build)}.",
                       f"That is neither the build it ran before ({was}) nor the package's ({package_build}).",
                       build=new.build)
    if package_build is not None and package_build == old.build and verdict(old, new, True, elapsed_ms)[0]:
        return Outcome(False, f"Not confirmed. The scope restarted and runs build {new.build} as before.",
                       "The package holds the same build, so the number cannot show whether it was installed again.",
                       build=new.build)
    return Outcome(False, f"Not installed. The scope runs build {builds.text(new.build)} as before.",
                   message[0].upper() + message[1:] + ". The package was copied and read back correctly; the "
                   "bootloader checks it before it erases anything, so the old firmware is intact.", build=new.build)


class Updater(QtCore.QObject):
    changed = QtCore.Signal()                   # something on show changed
    finished = QtCore.Signal()                  # there is an outcome (the looking may still go on)
    _copyProgress = QtCore.Signal(float)
    _copyDone = QtCore.Signal(object, object, float)     # digest or None, problem or None, seconds

    def __init__(self, client, drives, presence=None, connection=None, timing=None, log_dir=None, parent=None):
        super().__init__(parent)
        self.client, self.drives = client, drives
        self.presence = presence if presence is not None else client.presence
        self.connection = connection
        self.timing = timing or Timing()
        self.log_dir = log_dir or links.LOG_DIR
        self.package = None
        self.package_problem = ""
        self.phase = "idle"                     # idle, running, done
        self.outcome = None
        self.old = self.new = None              # Status before and after
        self.steps = [Step(key, title) for key, title in TITLES.items()]
        self.lines = []                         # (datetime, text): the update's own log
        self.log_path = ""
        self.looking = False
        self.last_look = None
        self.started = self.ended = None
        self._sent_at = self._restart_at = None
        self._before, self._letter = set(), None
        self._copied, self._why_not_copied = False, ""
        self._stage = ""
        self._tries = 0
        self._strips_on, self._strips_sent, self._strips_tries = False, False, 0    # strips before the update (start)
        self._appeared = None
        self._next_look = 0.0
        self._file = None
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(max(5, int(self.timing.s(self.timing.tick) * 1000)))
        self._timer.timeout.connect(self._tick)
        self._copyProgress.connect(self._copy_progress)
        self._copyDone.connect(self._copy_done)
        client.stateChanged.connect(self._link_changed)

    # ---- before: the package and the gate ----

    def choose(self, path):
        """Take a package file. False (and `package_problem`) when it is no intact package."""
        self.package, self.package_problem = None, ""
        try:
            self.package = package.read(path)
        except package.PackageError as e:
            self.package_problem = f"{os.path.basename(path)}: {e}"
        self.changed.emit()
        return self.package is not None

    @property
    def running_build(self):
        ident = self.client.identity
        return ident.build if ident is not None else None

    def comparison(self):
        """The package against what the scope runs: newer, older, same build, or what it is instead."""
        if self.package is None:
            return ""
        if self.package.build is None:
            return "no patch build in it"
        return builds.compare(self.package.build, self.running_build)

    def why_not(self, blocked=""):
        """Why the update cannot start now, or "". blocked: what the app says is in the way (a
        running capture loop or hunt)."""
        if self.phase == "running":
            return "An update is running."
        if not self.drives.supported():
            return self.drives.why_not()
        if blocked:
            return blocked
        c = self.client
        if not c.connected:
            if self.presence is not None and self._present("drive"):
                return ("The scope is in drive mode: an update is armed. Wait for it to restart, or switch it off "
                        "and on.")
            return "No scope connected."
        ident = c.identity
        if not (ident.patch or ident.safe):
            return ("This firmware cannot be asked to update itself: `:DECode UPDATE` comes with the patched firmware. "
                    "Use the scope's own update procedure.")
        if self.presence is None:
            return "This run cannot see whether the scope is on the bus, so it could not follow the restart."
        if self.package is None:
            return self.package_problem or "No package chosen."
        wrong = package.mismatch(self.package, ident)
        if wrong:
            return f"This package is not for this scope: {wrong}."
        return ""

    # ---- the log ----

    def say(self, text):
        now = datetime.datetime.now()
        self.lines.append((now, text))
        if self._file is not None:
            self._file.write(f"{now.isoformat(timespec='milliseconds')} {text}\n")
            self._file.flush()

    def _open_log(self):
        try:
            os.makedirs(self.log_dir, exist_ok=True)
            self.log_path = os.path.join(self.log_dir, f"update-{datetime.datetime.now():%Y%m%d-%H%M%S}.log")
            self._file = open(self.log_path, "a", encoding="utf-8")
        except OSError:
            self._file, self.log_path = None, ""

    def _close_log(self):
        if self._file is not None:
            self._file.close()
            self._file = None

    # ---- steps ----

    def step(self, key):
        return next(s for s in self.steps if s.key == key)

    def _begin(self, key, note=""):
        s = self.step(key)
        s.state, s.note, s.started = "doing", note, time.perf_counter()
        self._stage = key
        self.changed.emit()

    def _end(self, key, note=None, failed=False):
        s = self.step(key)
        s.seconds = time.perf_counter() - (s.started or time.perf_counter())
        s.state = "failed" if failed else "done"
        s.note = note if note is not None else f"{s.seconds * self.timing.speed:.1f} s"
        self.say(f"{'FAILED' if failed else 'done'}: {s.title} - {s.note}")
        self.changed.emit()

    def elapsed(self):
        """Seconds since the update started (of the scope's time: the simulator's speed is taken out)."""
        if self.started is None:
            return 0.0
        return ((self.ended or time.perf_counter()) - self.started) * self.timing.speed

    def remaining(self):
        """Seconds still to go, roughly, or None when that cannot be said."""
        if self.phase != "running" or self._restart_at is None:
            return None
        to_restart = max(0.0, self._restart_at - time.perf_counter()) * self.timing.speed
        return to_restart + self.timing.expected[RESTART] + self.timing.settle

    def seconds_to_restart(self):
        if self._restart_at is None:
            return None
        return max(0.0, self._restart_at - time.perf_counter()) * self.timing.speed

    # ---- the sequence ----

    def start(self, blocked=""):
        """Run the update. Call only after the user has confirmed it. False when it cannot start."""
        if self.why_not(blocked):
            return False
        self.phase, self.outcome, self.new = "running", None, None
        self.steps = [Step(key, title) for key, title in TITLES.items()]
        self.lines, self._copied, self._why_not_copied, self._letter = [], False, "", None
        self._sent_at = self._restart_at = self._appeared = None
        self._tries, self.looking, self.last_look = 0, False, None
        self._strips_on, self._strips_sent, self._strips_tries = False, False, 0
        self.started, self.ended = time.perf_counter(), None
        self._open_log()
        if self.connection is not None:
            self.connection.hold("firmware update")
        self.say(f"firmware update: {self.package.path} ({self.package.size} bytes, sha256 {self.package.sha256[:16]}.., "
                 f"build {builds.text(self.package.build)}) onto build {builds.text(self.running_build)}")
        self._begin(CHECK)
        try:
            again = package.read(self.package.path)
        except package.PackageError as e:
            return self._stop_before(f"the package can no longer be read: {e}")
        if again.sha256 != self.package.sha256:
            return self._stop_before("the package file changed since it was chosen: choose it again")
        try:
            self.client.query(":DECode", self._status_read)
        except ScopeLinkError as e:
            return self._stop_before(f"the scope could not be asked for its build: {e}")
        self._timer.start()
        return True

    def _stop_before(self, why):
        """A failure before anything was armed: nothing was sent that changes the scope, or only
        the command that switches strips off."""
        self._end(self._stage, why, failed=True)
        headline = "Not started. The update was not armed." if self._strips_sent else "Not started. Nothing was sent to the scope."
        self._finish(Outcome(False, headline, why[0].upper() + why[1:] + ".", build=self.running_build))
        return False

    def _status_read(self, value, error, seconds):
        if self.phase != "running":
            return
        if error is not None:
            return self._stop_before(f"no usable answer to :DECode? ({error})")
        try:
            self.old = status_of(value)
        except ScopeLinkError as e:
            return self._stop_before(f"the :DECode? report was not understood ({e})")
        self.say(f"running build: {builds.text(self.old.build)}" + (" (safe mode)" if self.old.safe_mode else ""))
        # Strips (builds from 28892151 on): an update while strips draw the screen is untested, so
        # they are switched off first and the report must then say st=0; else nothing is armed.
        # st=0 gets the command too: strips that are switched on but do not draw right now (another
        # mode, the first seconds after a start) could start while the update is armed.
        strips = strips_of(value)
        if strips is None:
            return self._arm()
        self._strips_on, self._strips_tries = strips, 0
        self.say("strips are on: switching them off for the update (:DECode X 0)" if strips else
                 "strips: not drawing (st=0); :DECode X 0 sent so that they cannot start during the update")
        try:
            self.client.set(":DECode", "X 0", self._strips_set)
        except ScopeLinkError as e:
            return self._stop_before(f"strips could not be switched off: {e}")
        self._strips_sent = True

    def _strips_set(self, value, error, seconds):
        if self.phase != "running":
            return
        if error is not None:
            return self._stop_before(f"the scope did not take :DECode X 0 ({error})")
        self._strips_read(value, None, seconds)     # the link has read the report back after the set: the first look

    def _strips_ask(self):
        def ask():
            if self.phase != "running":
                return
            try:
                self.client.query(":DECode", self._strips_read)
            except ScopeLinkError as e:
                self._stop_before(f"the scope could not be asked whether strips are off: {e}")
        QtCore.QTimer.singleShot(max(1, int(self.timing.s(STRIPS_WAIT) * 1000)), ask)

    def _strips_read(self, value, error, seconds):
        if self.phase != "running":
            return
        if error is None and strips_of(value) is False:
            if self._strips_on:
                self.say("strips: off")
            return self._arm()
        self._strips_tries += 1
        if self._strips_tries < STRIPS_READS:
            return self._strips_ask()
        self._stop_before(f"strips are still on: no st=0 in {STRIPS_READS} status reads after :DECode X 0. An update "
                          "with strips on is untested, so nothing was armed")

    def _arm(self):
        self._end(CHECK)
        self.drives.prepare()
        self._before = set(self.drives.letters())
        self._begin(ARM)
        try:
            self.client.set(":DECode", f"UPDATE {self.timing.delay}", self._armed, confirmed=True)
        except ScopeLinkError as e:
            self._stop_before(f"the update command could not be sent: {e}")

    def _armed(self, value, error, seconds):
        if self.phase != "running":
            return
        if error is not None:
            return self._stop_before(f"the scope did not take the update command ({error})")
        self._sent_at = time.perf_counter()
        self._restart_at = self._sent_at + self.timing.s(self.timing.delay)
        self.say(f"sent :DECode UPDATE {self.timing.delay}; waiting for the scope's drive")
        self._stage = "drive"
        self.changed.emit()

    def _tick(self):
        if self.phase == "running" or self.looking:
            getattr(self, f"_tick_{self._stage}", lambda: None)()
            self.changed.emit()

    def _tick_drive(self):
        t = self.timing
        letter, why = drive.find_drive(self.drives, self._before)
        if letter is None:
            if time.perf_counter() - self._sent_at < t.s(t.drive_timeout):
                return
            names = getattr(self.presence, "names", ("the scope", "the drive"))
            if self._present("drive"):
                hint = (f"the scope is in drive mode ({names[1]}) but Windows gave it no usable drive letter; assign "
                        "one in Disk Management and run the update again")
            elif self._present("control"):
                hint = "the scope is still there as a scope: this firmware did not take :DECode UPDATE"
            else:
                hint = "the scope is not on USB"
            self._why_not_copied = f"No scope drive appeared within {t.drive_timeout:.0f} s ({why}); {hint}."
            self._end(ARM, f"no drive after {t.drive_timeout:.0f} s", failed=True)
            self.say(self._why_not_copied + " Nothing was copied: once the delay is over the scope restarts by itself "
                     "and comes back unchanged.")
            return self._wait_for_restart()
        self._letter = letter
        left = (self._restart_at - time.perf_counter()) * t.speed
        self._end(ARM, f"drive {letter}: after {(time.perf_counter() - self._sent_at) * t.speed:.1f} s")
        self.say(f"{letter}: is the scope's drive, {left:.0f} s before it restarts")
        if left < t.margin:                     # a restart in mid-write could damage the FAT
            self._why_not_copied = (f"The drive appeared only {left:.0f} s before the restart: too late to start the "
                                    f"copy.")
            self._begin(COPY)
            self._end(COPY, "too late to start: nothing copied", failed=True)
            return self._wait_for_restart()
        self._begin(COPY)
        self._stage = "copying"
        threading.Thread(target=self._copy_job, args=(self.package.path, self.drives.root(letter), letter),
                         name="update-copy", daemon=True).start()

    def _copy_job(self, src, root, letter):
        """In its own thread: the copy blocks for seconds."""
        started = time.perf_counter()
        notes = []
        try:
            digest = drive.install_package(self.drives, src, root, say=notes.append,
                                           progress=self._copyProgress.emit)
            problem = None
        except (OSError, drive.DriveError) as e:
            digest, problem = None, f"copy to {root} failed: {e}"
        if digest is not None:
            try:
                released, text = self.drives.release(letter)
            except Exception as e:              # an optional step: it must never fail the update
                text = f"{letter}: release failed ({e!r}); {drive.UNRELEASED}"
            notes.append(text)
        self._copyDone.emit(digest, (problem, notes), time.perf_counter() - started)

    def _copy_progress(self, fraction):
        if self._stage == "copying":
            self.step(COPY).fraction = fraction
            self.changed.emit()

    def _copy_done(self, digest, report, seconds):
        problem, notes = report
        for note in notes:
            self.say(note)
        if self.phase != "running":
            return
        t = self.timing
        left = (self._restart_at - time.perf_counter()) * t.speed
        if digest is None:
            self._why_not_copied = problem[0].upper() + problem[1:] + "."
            self._end(COPY, "the copy failed", failed=True)
            self.say(problem + ". The scope restarts by itself after the delay; its bootloader rejects a package "
                     "with a wrong CRC.")
        else:
            self._copied = True
            self.step(COPY).fraction = 1.0
            self._end(COPY, f"{seconds * t.speed:.1f} s · verified")
            self.say(f"{self.package.path} -> {self.drives.root(self._letter)}{package.NAME_ON_DRIVE}, "
                     f"{self.package.size} bytes, verified (sha256 {digest[:16]}..); {left:.0f} s before the restart")
            if left < t.margin:
                self.say(f"WARNING: under {t.margin:.0f} s were left: the restart may have raced the copy.")
        self._wait_for_restart()

    def _wait_for_restart(self):
        self._begin(RESTART)
        self._stage = "return"
        self.looking = True
        self._next_look = self._restart_at
        self._appeared = None
        self.say("waiting for the scope to restart" + (", install the package" if self._copied else "")
                 + " and come back")

    def _present(self, what):
        try:
            return bool(getattr(self.presence, what)())
        except Exception:                       # the bus could not be listed: as good as not there
            return False

    def _tick_return(self):
        """Step 4: until the restart nothing; then look for the scope, let it settle, connect."""
        t = self.timing
        now = time.perf_counter()
        step = self.step(RESTART)
        if now < self._restart_at:
            step.note = f"restarts in {(self._restart_at - now) * t.speed:.0f} s"
            return
        if self.client.state in ("connecting", "connected"):
            return
        if self._appeared is not None:
            if now - self._appeared >= t.s(t.settle):
                self._appeared = None
                self._tries += 1
                self.say(f"the scope is back on USB after {(now - self._restart_at) * t.speed:.0f} s; connecting")
                self.client.open()
            return
        if now >= self._next_look:
            self._next_look = now + t.s(t.look_every)
            self.last_look = now
            if self._present("control"):
                self._appeared = now
                step.note = "back on USB, starting up"
                return
            waited = (now - self._restart_at) * t.speed
            step.note = f"no USB device after {waited:.0f} s"
            if self.outcome is None and waited >= t.unconfirmed_after:
                self._not_back(waited)

    def look_now(self):
        """User: look for the scope again now."""
        if self.looking and self._stage == "return":
            self._next_look = 0.0
            self._tick()

    def _not_back(self, waited):
        step = self.step(RESTART)
        step.state, step.note = "failed", f"no USB device after {waited:.0f} s"
        self.step(CONFIRM).note = "not reached"
        stuck = self._present("drive")
        what = ("The package was copied and read back correctly, the scope restarted" if self._copied else
                "The package was not copied, the scope restarted")
        detail = f"{what}, and no USB device has appeared for {waited:.0f} s. The app cannot tell which build is on it."
        advice = ADVICE
        if stuck:
            detail = (f"{what.split(',')[0]}, and the scope is still in drive mode {waited:.0f} s after it should have "
                      f"restarted.")
            advice = ("Switch the scope off and on: its bootloader then installs the package from its drive.",) + ADVICE[2:]
        self.say("NOT CONFIRMED: " + detail)
        self.phase, self.ended = "done", time.perf_counter()
        self.outcome = Outcome(False, "Not confirmed. The scope has not come back.", detail, advice, True,
                               build=self.old.build if self.old else None)
        self.finished.emit()

    def _link_changed(self, state, reason):
        if self._stage != "return" or not self.looking:
            return
        t = self.timing
        if state == "connected":
            ident = self.client.identity
            step = self.step(RESTART)
            step.state = "done"
            step.seconds = time.perf_counter() - self._restart_at
            step.note = f"{step.seconds * t.speed:.1f} s"
            self.say(f"done: {step.title} - back {step.note} after the restart")
            self._begin(CONFIRM)
            self._stage = "confirm"
            if ident.firmware in (Firmware.PATCHED, Firmware.SAFE_MODE) and (ident.patch or ident.safe):
                try:
                    self.client.query(":DECode", self._new_status)
                    return
                except ScopeLinkError as e:
                    self.say(f"the report could not be asked for ({e})")
            self._judge(Status(ident.build, None, ident.firmware is Firmware.SAFE_MODE))
        elif state == "foreign":
            self._fail_return("A device answered that is not a scope this app knows (a known model of the HDS200 / HDS300 "
                              "family). Nothing more is sent to it.")
        elif state == "lost":
            if self._tries >= t.answer_tries:
                self._fail_return(f"The scope is back on USB but does not answer ({reason}).")
            else:
                self._next_look = time.perf_counter() + t.s(t.look_every)
        self.changed.emit()

    def _new_status(self, value, error, seconds):
        if self._stage != "confirm":
            return
        if error is None:
            try:
                return self._judge(status_of(value))
            except ScopeLinkError as e:
                error = e
        ident = self.client.identity
        self.say(f"no usable :DECode? report after the restart ({error}); going by the identity")
        self._judge(Status(ident.build if ident else None, None, False))

    def _judge(self, new):
        self.new = new
        elapsed_ms = (time.perf_counter() - self._sent_at) * 1000 * self.timing.speed
        outcome = judge(self.old, new, self.package.build, self._copied, elapsed_ms, self._why_not_copied)
        self._end(CONFIRM, f"build {builds.text(new.build)}", failed=not outcome.confirmed)
        self.say(f"build before: {builds.text(self.old.build)}; build after: {builds.text(new.build)}"
                 + (f" (up {new.up_ms} ms)" if new.up_ms is not None else ""))
        self._finish(outcome)

    def _fail_return(self, why):
        self._end(RESTART, "no answer", failed=True)
        self.step(CONFIRM).note = "not reached"
        self._finish(Outcome(False, "Not confirmed. The scope does not answer.", why, ADVICE[1:],
                             build=self.old.build if self.old else None))

    def _finish(self, outcome):
        if self._strips_on and self._strips_sent and STRIPS_REMINDER not in outcome.detail:
            outcome.detail = (outcome.detail + " " + STRIPS_REMINDER).strip()
        self.say(("CONFIRMED: " if outcome.confirmed else "NOT CONFIRMED: ") + outcome.headline + " " + outcome.detail)
        self.phase, self.outcome, self.looking, self._stage = "done", outcome, False, ""
        self.ended = time.perf_counter()
        self._timer.stop()
        self._close_log()
        if self.connection is not None:
            self.connection.release()
        self.changed.emit()
        self.finished.emit()

    def close(self):
        """The dialog is closed: stop looking and hand the looking back to the connection policy."""
        if self.phase == "running" and not self.looking:
            return False                        # the sequence must not be left in the middle
        self.looking, self._stage = False, ""
        self._timer.stop()
        self._close_log()
        if self.phase == "running":
            self.phase = "done"
        if self.connection is not None:
            self.connection.release()
        return True
