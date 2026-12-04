"""The scope's drive and bootloader in the simulator, so that the firmware update can be tried and
tested with no scope and no real drive.

The drive is a folder (a temp folder unless one is given) that "is" drive Q: for as long as the
simulated scope is in drive mode: from `mount_seconds` after `:DECode UPDATE` until the scope
restarts. It has the `system` directory the real one has and answers the questions the update asks
a drive (letters, kind, space, read-back digest, release). Nothing here touches a real drive
letter or volume.

The bootloader's part runs when the simulated scope comes back from an update restart: if there
is a Scope.upp in the folder it is removed (the real one deletes the package after every attempt)
and, if it is an intact package for this scope, "installed" - the simulated scope then reports
the package's build number. As the real bootloader it takes only a package whose model name is the
scope's internal one and whose major version is the one the scope runs (field 4 of its *IDN?). A
damaged or foreign package is rejected: the scope comes back unchanged.

Knobs for tests: `mounts` (False: Windows gives the drive no letter), `accepts` (False: the
bootloader rejects every package), `bad_reads` (that many read-backs return something else),
`free` (bytes free), `slow` (seconds each read-back takes).
"""
import hashlib
import os
import tempfile
import time

from scopelink import models

from . import package
from .drive import DRIVE_REMOVABLE

LETTER = "Q"


class SimDrives:
    name = "simulated drive (a folder)"

    def __init__(self, sim, folder=None, mount_seconds=4.0, total=8 << 20):
        self.sim = sim
        self.folder = folder or tempfile.mkdtemp(prefix="scopeapp_simdrive_")
        os.makedirs(os.path.join(self.folder, "system"), exist_ok=True)
        self.mount_seconds, self.total = mount_seconds, total
        self.mounts, self.accepts = True, True
        self.bad_reads, self.slow = 0, 0.0
        self.free = None                        # None: the total minus what is in the folder
        self.released = []                      # letters let go of after a copy
        self.installed = None                   # the bytes of the package the bootloader last installed
        self.rejected = 0                       # packages the bootloader found and refused
        sim.on_restart = self._bootloader

    @staticmethod
    def supported():
        return True

    @staticmethod
    def why_not():
        return ""

    def prepare(self):
        pass

    # ---- the drive ----

    @property
    def mounted(self):
        """Is the folder "drive Q:" right now?"""
        if not (self.mounts and self.sim.drive_mode and self.sim.times):
            return False
        return time.perf_counter() >= self.sim.times[-1] + self.mount_seconds / self.sim.speed

    def letters(self):
        return {"C", "D"} | ({LETTER} if self.mounted else set())

    def root(self, letter):
        return self.folder + os.sep

    def kind(self, root):
        return DRIVE_REMOVABLE

    def space(self, root):
        if not self.mounted:
            raise OSError(21, "The device is not ready")
        if self.free is not None:
            return self.total, self.free
        used = sum(os.path.getsize(os.path.join(folder, name)) for folder, _, names in os.walk(self.folder)
                   for name in names)
        return self.total, max(0, self.total - used)

    def digest(self, path, progress=None):
        """What reading the file back gives. A folder has no cache to get round."""
        if self.slow:
            time.sleep(self.slow)
        with open(path, "rb") as f:
            data = f.read()
        if progress:
            progress(len(data), len(data))
        if self.bad_reads:
            self.bad_reads -= 1
            return "0" * 64
        return hashlib.sha256(data).hexdigest()

    def release(self, letter):
        self.released.append(letter)
        return True, f"{letter}: let go of (simulated)"

    def files(self):
        return sorted(os.listdir(self.folder))

    # ---- the bootloader ----

    def _bootloader(self, scope, updating):
        if not updating:
            return
        path = os.path.join(self.folder, package.NAME_ON_DRIVE)
        if not os.path.isfile(path):
            return
        with open(path, "rb") as f:
            data = f.read()
        os.remove(path)                         # it deletes the package after every attempt
        try:
            found = package.parse(data)
        except package.PackageError:
            found = None
        fields = scope.idn.split(",")                   # the real one: the same model name and the same major version
        runs = models.major(fields[3].strip()) if len(fields) > 3 else None
        if (found is None or not self.accepts or found.model != scope.model or runs is None
                or models.major(found.version) != runs):
            self.rejected += 1
            return
        self.installed = data
        scope.build = found.build               # None: a firmware that reports no build number
