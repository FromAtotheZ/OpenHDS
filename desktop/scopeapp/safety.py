"""The switch that keeps the app away from the real scope.

With the environment variable SCOPEAPP_FORBID_REAL set (to anything but an empty string or 0),
every attempt to open the USB transport raises RealScopeForbidden before any USB call is made.
Tests, the screenshot script and every development run set it; `links.open_usb` is the only place
that opens USB and it asks here first.
"""
import os

ENV = "SCOPEAPP_FORBID_REAL"


class RealScopeForbidden(RuntimeError):
    """The real scope may not be opened in this process (SCOPEAPP_FORBID_REAL is set)."""


def real_forbidden():
    return os.environ.get(ENV, "").strip() not in ("", "0")


def check_real_allowed():
    """Raise RealScopeForbidden when the real scope is off limits. Call before touching USB."""
    if real_forbidden():
        raise RealScopeForbidden(f"{ENV} is set: this run may only use the simulator (start with --sim)")
