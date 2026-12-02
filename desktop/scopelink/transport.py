"""Transports: where packets leave the PC. One small interface, and the gate sits inside it.

    write(command)        a table Command; its bytes pass gate.check() and go out as one packet
    read(timeout, size)   bytes that arrived (b"" after `timeout` seconds of nothing)
    drain()               read and drop whatever is waiting in the IN pipe; returns it
    close()

write() is the only way out, and it refuses everything that is not a Command whose bytes pass the
gate, so no caller can put a raw string on the wire. A transport is used by one thread (the link's
worker).

UsbTransport follows tools/scope_usb.py: pyusb with the libusb_package backend on the WinUSB driver,
device 5345:1234, bulk OUT 0x01 / IN 0x81, raw ASCII with no terminator. pyusb is imported only
when a UsbTransport is created. The tests use a stand-in for pyusb. On the scope (2026-12-01) it has
opened the device and carried the identity gate, line queries, the header and the screen frames.
"""
import time

from . import gate
from .errors import GateError, TransportError
from .table import Command

VID, PID = 0x5345, 0x1234


class Transport:
    def write(self, command):
        if type(command) is not Command:
            raise GateError(f"only a Command built from the table can be written, not {type(command).__name__}")
        gate.check(command.data)
        self._send(command.data)

    def _send(self, data):                     # one OUT packet; only write() calls this
        raise NotImplementedError

    def read(self, timeout, size=8192):
        raise NotImplementedError

    def drain(self, quiet=0.005, limit=1.0):
        """Drop pending IN data: read until nothing comes for `quiet` seconds, at most `limit` seconds."""
        dropped = bytearray()
        end = time.perf_counter() + limit
        while True:
            chunk = self.read(quiet, 16384)
            if not chunk:
                break
            dropped += chunk
            if time.perf_counter() >= end:
                break
        return bytes(dropped)

    def close(self):
        pass


class UsbTransport(Transport):
    """The scope on USB. Opening it claims the device: WinUSB serves one program at a time."""

    def __init__(self, usb_core=None, usb_util=None, backend=None):
        if usb_core is None:                   # the real thing; tests pass stand-ins instead
            import libusb_package
            import usb.core as usb_core
            import usb.util as usb_util
            backend = libusb_package.get_libusb1_backend()
        self._core, self._util = usb_core, usb_util
        self._timeout_error = getattr(usb_core, "USBTimeoutError", None)
        self._dev = usb_core.find(idVendor=VID, idProduct=PID, backend=backend)
        if self._dev is None:
            raise TransportError("scope not found - plugged in, in PC-connection (HID) mode, and on the WinUSB driver?")
        try:
            self._dev.set_configuration()
        except usb_core.USBError:
            pass                               # WinUSB already has the (only) configuration selected
        interface = self._dev.get_active_configuration()[(0, 0)]

        def endpoint(direction):
            return usb_util.find_descriptor(
                interface, custom_match=lambda e: usb_util.endpoint_direction(e.bEndpointAddress) == direction)
        self._out, self._in = endpoint(usb_util.ENDPOINT_OUT), endpoint(usb_util.ENDPOINT_IN)
        if self._out is None or self._in is None:
            raise TransportError("the device has no bulk IN / OUT endpoint pair")
        self._packet = int(getattr(self._in, "wMaxPacketSize", 64) or 64)

    def _device(self):
        if self._dev is None:
            raise TransportError("the USB transport is closed")

    def _send(self, data):
        self._device()
        try:
            self._out.write(data)
        except self._core.USBError as e:
            raise TransportError(f"USB write failed: {e}") from e

    def _is_timeout(self, error):
        if self._timeout_error is not None and isinstance(error, self._timeout_error):
            return True
        return getattr(error, "errno", None) in (60, 110, 10060) or "timed out" in str(error).lower()

    def read(self, timeout, size=8192):
        self._device()
        size = -(-max(1, size) // self._packet) * self._packet      # whole packets: a short buffer can overflow
        milliseconds = max(1, int(round(timeout * 1000)))            # 0 would mean "wait for ever" to libusb
        try:
            return bytes(self._in.read(size, milliseconds))
        except self._core.USBError as e:
            if self._is_timeout(e):
                return b""
            raise TransportError(f"USB read failed: {e}") from e

    def close(self):
        if self._dev is not None:
            dev, self._dev = self._dev, None
            self._util.dispose_resources(dev)   # releases the interface, so the CLI tools can open the scope
