"""The only place the app makes a scopelink.Link, and the only place it looks at USB.

Two ways in: `open_sim` (a simulated scope) and `open_usb` (the scope on USB). `open_usb` asks
`safety` first, so with SCOPEAPP_FORBID_REAL set it raises before pyusb is even imported. Nothing
else in the package names a transport.

`tap(mark, text)` gets every line the link writes to its log file (command sent, reply, dropped
bytes, timeout, state change), on the link's own thread: scopelink's `observer` option.

Presence: is the scope on the bus, and as what? `control()`: as the scope (USB 5345:1234);
`drive()`: as the small drive it turns into for a firmware update (USB 28E9:0285). UsbPresence
only lists the bus - it opens nothing and sends nothing - and it too asks `safety` first.
"""
import datetime
import os
import weakref

from scopelink import Link, SimTransport
from scopelink.link import default_log_path

from . import safety

LOG_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "logs")
CONTROL_ID = (0x5345, 0x1234)                # the scope as a scope (tools/scope_usb.py)
DRIVE_ID = (0x28E9, 0x0285)                  # the scope as a mass-storage drive (tools/usb_update.py)
_log_paths = weakref.WeakKeyDictionary()     # link -> the file it logs to


def sim_log_path():
    """desktop/logs/scopeapp-sim-YYYYMMDD.log: simulator traffic stays out of the real scope's log."""
    return os.path.join(LOG_DIR, f"scopeapp-sim-{datetime.date.today():%Y%m%d}.log")


def usb_log_path():
    """desktop/logs/scopelink-YYYYMMDD.log: where scopelink logs the real scope's traffic."""
    return default_log_path()


def _made(link, log_path):
    _log_paths[link] = os.path.abspath(log_path)
    return link


def log_path_of(link):
    """The file a link made here writes every command and reply to ("" for any other link)."""
    return _log_paths.get(link, "")


def open_sim(scope, tap=None, **options):
    """A Link (not yet connected) to the simulated scope `scope`."""
    options.setdefault("log_path", sim_log_path())
    return _made(Link(SimTransport(scope), observer=tap, **options), options["log_path"])


def open_usb(tap=None, **options):
    """A Link (not yet connected) to the scope on USB. Raises RealScopeForbidden when the real scope
    is off limits, and scopelink's TransportError when no scope is found."""
    safety.check_real_allowed()
    from scopelink.transport import UsbTransport          # imported here, after the check, on purpose
    options.setdefault("log_path", usb_log_path())
    return _made(Link(UsbTransport(), observer=tap, **options), options["log_path"])


class SimPresence:
    """Where a simulated scope is on the bus."""
    names = ("simulated scope", "simulated drive")

    def __init__(self, scope):
        self.scope = scope

    def control(self):
        return not self.scope.gone

    def drive(self):
        return bool(self.scope.drive_mode)


class UsbPresence:
    """Where the real scope is on the bus. Enumeration only: nothing is opened, nothing is sent."""
    names = ("USB %04x:%04x" % CONTROL_ID, "USB %04x:%04x" % DRIVE_ID)

    def control(self):
        return _on_usb(CONTROL_ID)

    def drive(self):
        return _on_usb(DRIVE_ID)


def _on_usb(ids):
    safety.check_real_allowed()
    import libusb_package                                 # after the check, as in open_usb
    import usb.core
    return usb.core.find(idVendor=ids[0], idProduct=ids[1], backend=libusb_package.get_libusb1_backend()) is not None
