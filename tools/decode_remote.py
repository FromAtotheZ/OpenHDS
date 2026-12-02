#!/usr/bin/env python3
"""Drive the on-scope decoder over plain USB (no debug cable), using the patched firmware's
SCPI commands (fw/decode_ui.c, "SCPI commands on repurposed nodes").

  decode_remote.py status                       :DECode? (status line + one line per packet)
  decode_remote.py hunt [--filter NACK] [--timeout 120]
                                                start a hunt, wait until it stops, print the result
  decode_remote.py run | stop                   decode the stopped capture / stop a hunt or log
  decode_remote.py log on|off                   logger (hunts forever into 1:/DECODE.TXT)
  decode_remote.py filter <Any|RDM|Resp|NACK|Error|PID|UID|DMX|Disc>
  decode_remote.py mem out.bin                  :MEMory? raw signed 8-bit samples of the decode channel
  decode_remote.py snap out.png                 :SNAP? screenshot (320x240)
"""
import argparse
import os
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from scope_usb import Scope  # noqa: E402


def status(s):
    """The :DECode? reply. From step 6 on a packet's line comes in pieces of at most 240 characters, and
    a piece that starts with '+' continues the line before it: joined here."""
    return s.query_text(":DECode?").decode("ascii", "replace").replace("\r", "").replace("\n+", "").strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("arg", nargs="?")
    ap.add_argument("--filter")
    ap.add_argument("--timeout", type=float, default=120)
    a = ap.parse_args()
    s = Scope()
    if a.cmd == "status":
        print(status(s))
    elif a.cmd in ("run", "stop"):
        s.send(f":DECode {a.cmd.upper()}")
        time.sleep(1.0)
        print(status(s))
    elif a.cmd == "log":
        s.send(f":DECode LOG {a.arg.upper()}")
    elif a.cmd == "filter":
        s.send(f":DECode FILTER {a.arg}")
    elif a.cmd == "hunt":
        if a.filter:
            s.send(f":DECode FILTER {a.filter}")
            time.sleep(0.3)
        s.send(":DECode HUNT")
        t0 = time.monotonic()
        while time.monotonic() - t0 < a.timeout:
            time.sleep(2)
            r = status(s)
            if "hunt=off" in r.splitlines()[0]:
                print(f"after {time.monotonic() - t0:.0f} s:\n{r}")
                return
        s.send(":DECode STOP")
        sys.exit(f"no match within {a.timeout:.0f} s: {status(s).splitlines()[0]}")
    elif a.cmd == "mem":
        data = s.framed(":MEMory?")
        if not data:
            sys.exit("no data: stop the scope (Single) first, and no hunt running")
        open(a.arg, "wb").write(data)
        print(f"{len(data)} samples -> {a.arg}")
    elif a.cmd == "snap":
        from PIL import Image
        px = s.framed(":SNAP?")
        v = struct.unpack(f"<{len(px) // 2}H", px)
        img = Image.new("RGB", (320, 240))
        img.putdata([(((p >> 11) & 31) << 3, ((p >> 5) & 63) << 2, (p & 31) << 3) for p in v])
        img.save(a.arg)
        print(f"screenshot -> {a.arg}")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
