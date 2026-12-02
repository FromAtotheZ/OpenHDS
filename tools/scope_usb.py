#!/usr/bin/env python3
"""Talk to the HDS2202S over USB (WinUSB driver via Zadig, VID 5345 / PID 1234).

Protocol (matches the firmware's SCPI handlers and seritools/owowon): commands are raw ASCII
written to the bulk OUT endpoint with no terminator, at least 10 ms apart; replies arrive on
bulk IN. Waveform replies (:DATa:WAVe:SCReen:CHx?) and the JSON header
(:DATa:WAVe:SCReen:HEAD?) start with a 4-byte little-endian length.

Run with the venv that has pyusb + libusb-package:
    %USERPROFILE%\\re-tools\\pyenv\\Scripts\\python.exe scope_usb.py info
    ... scope_usb.py query ":CHAN?"
    ... scope_usb.py send ":CH1:COUPling DC" ":CH1:SCALe 1V" ":CH1:SCALe?"
    ... scope_usb.py capture [out.json]      header + CH1/CH2 screen samples (signed 8-bit)
"""
import json
import struct
import sys
import time

import libusb_package
import usb.core
import usb.util

VID, PID = 0x5345, 0x1234


class Scope:
    def __init__(self):
        self.dev = usb.core.find(idVendor=VID, idProduct=PID, backend=libusb_package.get_libusb1_backend())
        if self.dev is None:
            sys.exit("scope not found - plugged in, and WinUSB driver installed with Zadig?")
        try:
            self.dev.set_configuration()
        except usb.core.USBError:
            pass  # WinUSB already has the (only) configuration selected
        intf = self.dev.get_active_configuration()[(0, 0)]
        is_dir = lambda d: lambda e: usb.util.endpoint_direction(e.bEndpointAddress) == d
        self.ep_out = usb.util.find_descriptor(intf, custom_match=is_dir(usb.util.ENDPOINT_OUT))
        self.ep_in = usb.util.find_descriptor(intf, custom_match=is_dir(usb.util.ENDPOINT_IN))
        self.last = 0.0

    def send(self, cmd):
        wait = 0.01 - (time.monotonic() - self.last)
        if wait > 0:
            time.sleep(wait)
        self.ep_out.write(cmd.encode("ascii"))
        self.last = time.monotonic()

    def recv(self, size=8192, timeout=3000):
        return bytes(self.ep_in.read(size, timeout))

    def query(self, cmd):
        self.send(cmd)
        return self.recv()

    def query_text(self, cmd, gap_ms=300):
        """Query whose text reply may span several 64-byte packets: read until the scope goes quiet."""
        self.send(cmd)
        data = self.recv()
        while True:
            try:
                data += self.recv(timeout=gap_ms)
            except usb.core.USBError:
                return data

    def framed(self, cmd):
        """Query whose reply is <u32 length><payload>; returns the payload."""
        data = self.query(cmd)
        n = struct.unpack_from("<I", data)[0]
        while len(data) - 4 < n:
            data += self.recv()
        return data[4:4 + n]

    def capture(self):
        head = json.loads(self.framed(":DATa:WAVe:SCReen:HEAD?").decode("ascii", "replace"))
        chans = {}
        for i, ch in enumerate(head.get("CHANNEL", []), 1):
            if str(ch.get("DISPLAY", "")).upper() == "ON":
                raw = self.framed(f":DATa:WAVe:SCReen:CH{i}?")
                chans[f"CH{i}"] = [b - 256 if b > 127 else b for b in raw]
        return head, chans


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "info"
    s = Scope()
    if cmd == "info":
        d = s.dev
        print(f"VID:PID {d.idVendor:04x}:{d.idProduct:04x}  bcdDevice {d.bcdDevice:#06x}")
        for label, idx in (("manufacturer", d.iManufacturer), ("product", d.iProduct), ("serial", d.iSerialNumber)):
            try:
                print(f"{label}: {usb.util.get_string(d, idx) if idx else '-'}")
            except (usb.core.USBError, ValueError) as e:
                print(f"{label}: <{e}>")
        print(f"bulk OUT {s.ep_out.bEndpointAddress:#04x} ({s.ep_out.wMaxPacketSize} B), "
              f"bulk IN {s.ep_in.bEndpointAddress:#04x} ({s.ep_in.wMaxPacketSize} B)")
        print("*IDN? ->", s.query("*IDN?").decode("ascii", "replace").strip())
    elif cmd == "query":
        print(s.query(sys.argv[2]).decode("ascii", "replace"))
    elif cmd == "send":
        # settings don't reply; queries (ending in '?') do. The device needs a moment after
        # scale/timebase changes, so pace commands generously.
        for c in sys.argv[2:]:
            if c.endswith("?"):
                print(f"{c} -> {s.query(c).decode('ascii', 'replace').strip()}")
            else:
                s.send(c)
                print(f"{c} (sent)")
            time.sleep(0.15)
    elif cmd == "capture":
        head, chans = s.capture()
        print(json.dumps(head, indent=1))
        for name, v in chans.items():
            print(f"{name}: {len(v)} samples, min {min(v)}, max {max(v)}")
        if len(sys.argv) > 2:
            with open(sys.argv[2], "w") as f:
                json.dump({"head": head, "channels": chans, "time": time.time()}, f)
            print("saved", sys.argv[2])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
