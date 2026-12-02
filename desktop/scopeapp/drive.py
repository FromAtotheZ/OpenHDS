"""The scope as a drive: finding it, copying the package onto it, proving the copy, letting go.

This is the drive half of tools/usb_update.py (the proven hands-off update), copied here so that
the app stands on its own, with its checks kept as they are:

  - the scope's drive is the drive letter that was not there before the scope was asked, and it
    must be removable, smaller than 64 MB and have a `system` directory in its root;
  - the package is written to <drive>/Scope.upp and synced, then read back past the Windows cache
    (FILE_FLAG_NO_BUFFERING: a normal read of a file just written is answered from the cache and
    would prove nothing) and compared by SHA-256; one mismatch is retried once, a second ends it;
  - before writing, the package must fit (an old Scope.upp on the drive counts as room);
  - no other file on the drive is touched;
  - afterwards the volume is flushed, locked and dismounted through its handle, so that Windows
    has nothing pending on it when the scope restarts. Best effort: the first step that is refused
    ends it and is reported; it never fails the update, because the copy is already proven.

Everything that asks Windows is in WindowsDrives; a stand-in with the same methods (the simulator's
drive, a test's temp folder) takes its place where there is no scope. WindowsDrives works on
Windows only (drive letters, Win32 volume calls): `supported()` says so.
"""
import ctypes
import hashlib
import mmap
import os
import shutil

from .package import NAME_ON_DRIVE

PLATFORM = os.name                             # "nt" where the real drive side works
DRIVE_REMOVABLE = 2                            # GetDriveTypeW
MAX_DRIVE_BYTES = 64 << 20                     # the scope's drive is 8 MB
CHUNK = 1 << 16
UNRELEASED = "no harm, the copy was already verified by the uncached read-back"

# Win32: CreateFileW access / share / disposition / flag, volume control codes
GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
SHARE_READ, SHARE_WRITE, SHARE_DELETE = 1, 2, 4
OPEN_EXISTING = 3
FILE_FLAG_NO_BUFFERING = 0x20000000
FSCTL_LOCK_VOLUME, FSCTL_DISMOUNT_VOLUME = 0x00090018, 0x00090020
INVALID_HANDLE = ctypes.c_void_p(-1).value


class DriveError(Exception):
    """An expected failure of the drive side; the text is for the user."""


# ---- pure helpers ----

def drive_problem(root, total_bytes, kind=DRIVE_REMOVABLE):
    """Why the volume at `root` cannot be the scope's drive, or None if it qualifies."""
    if kind != DRIVE_REMOVABLE:
        return "not a removable drive"
    if total_bytes >= MAX_DRIVE_BYTES:
        return f"{total_bytes / 2**20:.0f} MB, the scope's drive is below {MAX_DRIVE_BYTES >> 20} MB"
    if not os.path.isdir(os.path.join(root, "system")):
        return "no 'system' directory in its root"
    return None


def find_drive(drives, before):
    """One look for the scope's drive among the letters that were not there `before`:
    (letter, None), or (None, why not)."""
    why = "no new drive letter"
    for letter in sorted(drives.letters() - set(before)):
        root = drives.root(letter)
        try:
            problem = drive_problem(root, drives.space(root)[0], drives.kind(root))
        except OSError as e:
            problem = e.strerror or str(e)
        if problem is None:
            return letter, None
        why = f"{letter}: {problem}"
    return None, why


def write_synced(data, dst, progress=None):
    """Write the file and have it on the device before returning."""
    with open(dst, "wb") as f:
        for k in range(0, len(data), CHUNK):
            f.write(data[k:k + CHUNK])
            if progress:
                progress(min(len(data), k + CHUNK), len(data))
        f.flush()
        os.fsync(f.fileno())


def copy_verified(drives, data, dst, attempts=2, say=None, progress=None):
    """Write data to dst (synced to the device), read dst back and compare SHA-256; a mismatch is
    retried once. Returns the hex digest. progress(fraction 0..1): writing is the first half,
    reading back the second."""
    want = hashlib.sha256(data).hexdigest()
    for left in reversed(range(attempts)):
        write_synced(data, dst, (lambda done, total: progress(0.5 * done / total)) if progress else None)
        if drives.digest(dst, (lambda done, total: progress(0.5 + 0.5 * done / max(total, 1))) if progress else None) == want:
            return want
        if say:
            say(f"{dst} reads back different from the package" + (": copying again" if left else ""))
    raise DriveError(f"{dst} still reads back wrong after {attempts} copies")


def install_package(drives, src, root, say=None, progress=None):
    """src -> <root>Scope.upp, verified. Fails before writing if it cannot fit."""
    dst = os.path.join(root, NAME_ON_DRIVE)
    with open(src, "rb") as f:
        data = f.read()
    # overwriting an old Scope.upp gives its clusters back first
    free = drives.space(root)[1] + (os.path.getsize(dst) if os.path.isfile(dst) else 0)
    if len(data) > free:
        raise DriveError(f"{src} ({len(data)} bytes) does not fit on {root} ({free} bytes free)")
    return copy_verified(drives, data, dst, say=say, progress=progress)


# ---- Windows ----

def kernel32():
    """kernel32 with the prototypes of the calls made on raw handles here."""
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    k32.ReadFile.argtypes = (wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, wintypes.LPDWORD,
                             wintypes.LPVOID)
    k32.FlushFileBuffers.argtypes = (wintypes.HANDLE,)
    k32.DeviceIoControl.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                    wintypes.LPVOID, wintypes.DWORD, wintypes.LPDWORD, wintypes.LPVOID)
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    return k32


def sha256_on_disk(path, progress=None):
    """SHA-256 of a file as the drive returns it. Read with FILE_FLAG_NO_BUFFERING: a normal read
    of a file that was just written is answered from the Windows cache and would prove nothing."""
    from ctypes import wintypes
    k32 = kernel32()
    handle = k32.CreateFileW(path, GENERIC_READ, SHARE_READ | SHARE_WRITE | SHARE_DELETE, None,
                             OPEN_EXISTING, FILE_FLAG_NO_BUFFERING, None)
    if handle in (None, INVALID_HANDLE):
        raise ctypes.WinError(ctypes.get_last_error())
    total = os.path.getsize(path)
    digest = hashlib.sha256()
    read = 0
    with mmap.mmap(-1, CHUNK) as page:         # unbuffered reads take whole sectors into sector-aligned memory
        buf = (ctypes.c_char * CHUNK).from_buffer(page)
        got = wintypes.DWORD()
        try:
            while True:
                if not k32.ReadFile(handle, buf, CHUNK, ctypes.byref(got), None):
                    raise ctypes.WinError(ctypes.get_last_error())
                if not got.value:
                    break
                digest.update(page[:got.value])
                read += got.value
                if progress:
                    progress(read, total)
        finally:
            k32.CloseHandle(handle)
            del buf                            # the mmap cannot close while this points into it
    return digest.hexdigest()


def release_volume(letter, k32=None):
    """Flush, lock and dismount the scope's volume, so that Windows has nothing cached or pending
    on it when the scope restarts. Done on the volume handle: the drive letter stays assigned and
    nothing is ejected. Best effort: the first step that is refused (not elevated, volume in use)
    ends it. Returns (released, what happened in words). k32: a stand-in for kernel32() in tests."""
    from ctypes import wintypes
    k32 = k32 or kernel32()
    done = wintypes.DWORD()

    def control(code):
        return k32.DeviceIoControl(handle, code, None, 0, None, 0, ctypes.byref(done), None)

    handle = k32.CreateFileW(f"\\\\.\\{letter}:", GENERIC_READ | GENERIC_WRITE, SHARE_READ | SHARE_WRITE, None,
                             OPEN_EXISTING, 0, None)
    if handle in (None, INVALID_HANDLE):
        failed, error = "open", ctypes.get_last_error()
    else:
        # no dismount without the lock: that would cut off whoever else has the volume open
        steps = (("flush", lambda: k32.FlushFileBuffers(handle)),
                 ("lock", lambda: control(FSCTL_LOCK_VOLUME)),
                 ("dismount", lambda: control(FSCTL_DISMOUNT_VOLUME)))
        failed = next((name for name, step in steps if not step()), None)
        error = ctypes.get_last_error()
        k32.CloseHandle(handle)                # gives the lock back too
    if failed:
        return False, (f"{letter}: {failed} of the volume refused (error {error}: {ctypes.FormatError(error).strip()}); "
                       f"{UNRELEASED}")
    return True, f"{letter}: flushed and dismounted"


class WindowsDrives:
    """The drive letters of this PC. Windows only."""
    name = "this PC's drive letters"

    @staticmethod
    def supported():
        return PLATFORM == "nt"

    @staticmethod
    def why_not():
        return ("Installing from this app needs Windows: it finds the scope by its drive letter and reads the copy "
                "back past the Windows file cache. On this system use the scope's own update procedure.")

    def prepare(self):
        """A new drive letter can exist before its volume is ready: no "insert a disk" box then."""
        ctypes.windll.kernel32.SetErrorMode(1)             # SEM_FAILCRITICALERRORS

    def letters(self):
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        return {chr(ord("A") + i) for i in range(26) if mask >> i & 1}

    def root(self, letter):
        return letter + ":\\"

    def kind(self, root):
        return ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root))

    def space(self, root):
        """(total, free) bytes; OSError while a new letter's volume is not mounted yet."""
        usage = shutil.disk_usage(root)
        return usage.total, usage.free

    def digest(self, path, progress=None):
        return sha256_on_disk(path, progress)

    def release(self, letter):
        return release_volume(letter)
