#!/usr/bin/env python3
"""Print the scope's menu state over SWD (non-halting): mode, current menu, visible flag,
sub-page and page of the current menu. Optionally press keys first:
  menu_state.py [key ...]      keys are :PRACTISE:KEYSET codes (0x.. allowed)

Arrow keys (11-14): an injected key never "releases", so the firmware's hold counter keeps running and
later injected arrows act as a long hold (0 or 5 steps). Before each arrow this tool does over SWD
what a physical release does (FUN_0803A5CC(1)): 0x20000084 = 0, 0x20000494 = 100, 0x20000498 = 0.
Verified 2026-10-30: one step per press (11/12 = selected channel position up/down, 13/14 = V/div up/down).
"""
import os
import re
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(__file__))
JLINK = r"C:\Program Files\SEGGER\JLink_V794i\JLink.exe"


def release_keys():
    cmds = ["connect", "w4 20000084, 00000000", "w4 20000494, 00000064", "w4 20000498, 00000000", "exit"]
    with tempfile.NamedTemporaryFile("w", suffix=".jlink", delete=False) as f:
        f.write("\n".join(cmds) + "\n")
    subprocess.run([JLINK, "-NoGui", "1", "-device", "CORTEX-M4", "-if", "SWD", "-speed", "4000",
                    "-CommandFile", f.name], capture_output=True)
    os.unlink(f.name)


def read():
    cmds = ["connect", "mem8 20001C60, 1", "mem8 2000C76C, 1", "mem8 2000279A, 1", "mem8 2000C76D, B",
            "mem32 2000C79C, B", "exit"]
    with tempfile.NamedTemporaryFile("w", suffix=".jlink", delete=False) as f:
        f.write("\n".join(cmds) + "\n")
    out = subprocess.run([JLINK, "-NoGui", "1", "-ExitOnError", "1", "-device", "CORTEX-M4", "-if", "SWD",
                          "-speed", "4000", "-CommandFile", f.name], capture_output=True, text=True,
                         errors="replace").stdout
    os.unlink(f.name)
    v = {}
    for m in re.finditer(r"^([0-9A-F]{8}) = ((?:[0-9A-F]+ )+)", out, re.M):
        v[int(m.group(1), 16)] = [int(x, 16) for x in m.group(2).split()]
    words = []
    for a in sorted(k for k in v if 0x2000C79C <= k < 0x2000C79C + 44):
        words += v[a]
    menu = v[0x2000C76C][0]
    return {"mode": v[0x20001C60][0], "menu": menu, "visible": v[0x2000279A][0],
            "sub": v[0x2000C76D][menu] if menu < 11 else None, "page": words[menu] if menu < 11 else None}


if __name__ == "__main__":
    if len(sys.argv) > 1:
        from scope_usb import Scope
        s = Scope()
        for k in sys.argv[1:]:
            if 11 <= int(k, 0) <= 14:
                release_keys()
            s.send(f":PRACTISE:KEYSET {int(k, 0)}")
            time.sleep(0.7)
            print(k, read())
    else:
        print(read())
