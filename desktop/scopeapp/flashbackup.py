"""The Backup page of the Device dialog: a copy of the scope's internal flash on this PC, read over USB.

The flash (512 KB) holds OWON's bootloader and program, the settings and this scope's factory calibration and serial
number. "Back up the scope's flash…" reads it through the link (scopelink's Link.read_flash: `:MEMory? F` in 16
pieces of 32 KB, the whole flash twice; both reads must be the same and not blank) and only then writes what the
command-line tool tools/usb_backup.py writes, in the same form: a new folder usb_<date>_<time> in the folder the user
chose (Documents/OpenHDS backups unless told otherwise) with flash.bin, flash.bin.sha256 and README.txt. Nothing is
written when the read is cancelled or fails, and a write that fails half-way takes away what it wrote. Writing the
file back needs a debug probe (docs/RECOVERY.md part 5); the app never writes the flash.

It only reads: the flash read is the one command it sends, and nothing else in the app can send that one (the table
builds it for the link's read_flash alone; the typed line and the SCPI bridge cannot). Not while the app is in the
middle of something that takes many commands (`blocked`: the SCPI bridge's busy rule), not on a build without the
flash read (features: `flash`), not in safe mode. The live view is held while it reads (`hold` / `release`), so the
bridge and the update wait too. Every start, refusal and outcome goes to the command log as a row of its own, beside
the commands themselves.
"""
import datetime
import hashlib
import os
import shutil

from PySide6 import QtCore

from scopelink import Firmware
from scopelink.errors import Cancelled
from scopelink.table import FLASH_BUILD, FLASH_CAPS_BUILD, FLASH_PIECE, FLASH_SIZE

from . import builds

WHAT = "Flash backup"               # its rows in the command log
FOLDER_NAME = "OpenHDS backups"     # in Documents: where the folder question starts
PIECES = 2 * FLASH_SIZE // FLASH_PIECE
WARNING = ("It holds OWON's code and your scope's calibration and serial number: keep it on your PC, do not share it "
           "and do not attach it to an issue. Writing it back needs a debug probe (docs/RECOVERY.md part 5).")
# tools/usb_backup.py README, word for word: the two ways write the same file
README = """A backup of the scope's internal flash (0x08000000, 512 KB), read over USB with `:MEMory? F` on {when}
(OpenHDS build {build}). SHA-256 {sha}.

It holds OWON's bootloader and program, the settings and this scope's factory calibration and serial number.
Keep it on your PC. Do not share it and do not attach it to an issue.
Writing it back needs a debug probe: docs/RECOVERY.md, part 5.
"""
HOW = ("Reads the scope's whole internal flash twice over USB (512 KB each, about 5 seconds), checks that both reads "
       "are the same, and writes flash.bin, flash.bin.sha256 and README.txt into a new folder usb_<date>_<time> in the "
       "folder you choose. It only reads: nothing on the scope changes.")
NO_SCOPE = "No scope connected."
SAFE = ("The scope is in safe mode, where OpenHDS does not read the flash out. Switch the scope off and on (without "
        "Back held), then try again.")
NO_PATCH = ("The scope runs no OpenHDS firmware that the app accepts: only OpenHDS reads the flash out over USB. A "
            "debug probe can (docs/RECOVERY.md part 4).")
TOO_OLD = (f"This firmware build cannot read its flash out: that came with build {builds.text(FLASH_BUILD)}. Install a "
           "newer build from the Update dialog.")
SAYS_NO = (f"This firmware build does not say it can read its flash out (`:MEMory? F`; builds say so from "
           f"{builds.text(FLASH_CAPS_BUILD)} on). Install a newer build from the Update dialog.")


def default_folder():
    """Documents/OpenHDS backups, where the folder question starts (made when the first backup is written)."""
    documents = QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.DocumentsLocation)
    return os.path.join(os.path.normpath(documents or os.path.expanduser("~")), FOLDER_NAME)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def _put(path, data):
    """One file, made new (never an old one overwritten)."""
    with open(path, "xb") as f:
        f.write(data)


def write_backup(data, out_dir, build="?", now=None):
    """The three files of tools/usb_backup.py in a new folder out_dir/usb_<date>_<time>; returns that folder. Raises
    OSError (FileExistsError when the folder is there already); a write that fails half-way takes the folder away."""
    now = now or datetime.datetime.now()
    folder = os.path.join(out_dir, now.strftime("usb_%Y%m%d_%H%M%S"))
    os.makedirs(folder, exist_ok=False)
    digest = sha256(data)
    files = (("flash.bin", bytes(data)),
             ("flash.bin.sha256", f"{digest}  flash.bin\n".encode("ascii")),
             ("README.txt", README.format(when=now.strftime("%Y-%m-%d %H:%M"), build=build, sha=digest).encode("utf-8")))
    try:
        for name, content in files:
            _put(os.path.join(folder, name), content)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return folder


class FlashBackup(QtCore.QObject):
    """One backup at a time: start(folder), cancel(); `changed` after every step. blocked() -> why the app is busy,
    or ""; hold() / release() keep the live view quiet while it reads."""
    changed = QtCore.Signal()

    def __init__(self, client, blocked=None, hold=None, release=None, parent=None):
        super().__init__(parent)
        self.client = client
        self.blocked = blocked or (lambda: "")
        self.hold = hold or (lambda: None)
        self.release = release or (lambda: None)
        self.running = False
        self.done, self.total = 0, PIECES       # pieces read, of the two reads
        self.folder = None                      # the folder the last backup was written to
        self.sha = None                         # ... and the SHA-256 of its flash.bin
        self.outcome = ""                       # what the last backup came to: written (with the warning), failed,
        #                                         cancelled
        self._out = None
        self._build = None
        self._cancel = None

    def why_not(self):
        """Why no backup can start now, in one sentence, or ""."""
        c = self.client
        if not c.connected or c.identity is None:
            return NO_SCOPE
        ident = c.identity
        if ident.safe or ident.firmware is Firmware.SAFE_MODE:
            return SAFE
        if not c.patch:
            return NO_PATCH
        found = c.features
        if not found.has("flash"):
            return SAYS_NO if found.source == "caps" else TOO_OLD
        busy = self.blocked()
        return f"Not now: {busy}." if busy else ""

    def refuse(self, why):
        """A backup that does not start: in the command log (the page says why_not() anyway)."""
        self.client.log.action(WHAT, f"not started: {why}", "bad")
        self.changed.emit()

    def start(self, out_dir):
        """Read the flash and, when both reads agree, write the backup into out_dir. False when it did not start."""
        if self.running:
            return False
        why = self.why_not()
        if why:
            self.refuse(why)
            return False
        self.running, self.done, self.folder, self.sha, self.outcome = True, 0, None, None, ""
        self._out, self._build = out_dir, self.client.identity.build
        self.hold()
        self.client.log.action(WHAT, f"started: reading the flash twice, {PIECES} pieces of {FLASH_PIECE // 1024} KB, for "
                                     f"{out_dir}", "note")
        self._cancel = self.client.read_flash(self._finished, self._progressed)
        self.changed.emit()
        return True

    def cancel(self):
        """Stop after the piece on its way; nothing is written."""
        if self.running and self._cancel is not None:
            self._cancel.set()

    def fraction(self):
        return self.done / self.total if self.total else 0.0

    def _progressed(self, done, total):
        self.done, self.total = done, total
        self.changed.emit()

    def _finished(self, data, error, seconds):
        self.running, self._cancel = False, None
        self.release()
        if isinstance(error, Cancelled):
            self.outcome = "Cancelled: nothing was written."
            self.client.log.action(WHAT, "cancelled; nothing written", "note")
        elif error is not None:
            why = str(error) or type(error).__name__
            self.outcome = f"The backup failed: {why}. Nothing was written."
            self.client.log.action(WHAT, f"failed: {why}; nothing written", "bad")
        else:
            try:
                folder = write_backup(data, self._out, build=self._build if self._build is not None else "?")
            except OSError as e:
                why = e.strerror or str(e)
                self.outcome = (f"The flash was read, but the backup could not be written to {self._out}: {why}. "
                                "Nothing was kept.")
                self.client.log.action(WHAT, f"not written to {self._out}: {why}", "bad")
            else:
                self.folder, self.sha = folder, sha256(data)
                self.outcome = f"Written to {folder} (flash.bin, SHA-256 {self.sha}, read in {seconds:.1f} s). {WARNING}"
                self.client.log.action(WHAT, f"written to {folder}; SHA-256 {self.sha}", "ok")
        self.changed.emit()

    def status(self):
        """What the page says: the reading on its way; else why none can start now and what the last one came to; else
        what it does."""
        if self.running:
            return f"Reading the flash: piece {self.done} of {self.total}…"
        return " ".join(text for text in (self.why_not(), self.outcome) if text) or HOW
