#!/usr/bin/env python3
"""First step after a fresh checkout: bring in OWON's own update file, which this project does not contain.

    python tools/setup_stock.py path/to/Scope.upp

It checks that the file is OWON's update for the HDS2202S_LS, version V2.5.1 (by SHA-256: the exact file the
patch was worked out on), keeps a copy as Scope.upp in the project folder, unpacks it into extracted/ and
works out extracted/sram_init.bin (the firmware's initial RAM contents). The build (tools/build_patch.py),
the emulator (tools/emu) and the patch maker (tools/fwpatch.py make) read those files.

Nothing of this is ever committed: .gitignore lists Scope.upp and extracted/. Standard library only.
"""
import hashlib
import os
import shutil
import subprocess
import sys

TOOLS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)
import upp_tool  # noqa: E402

UPP_SIZE = 1201321
UPP_SHA256 = "b9e43a92cac33164d4affb9817406eafe28b4de599d1bfce6d4484150a42d0d7"
APP_SHA256 = "23f322cc4e8a143450fb2d9317530d2cc31cbee430ed073ee417b1fd859151c8"
DATA_SHA256 = "123d92eb83218fd00d0a5022613d4f0df89962ca216d430530bd29ae35e73c22"


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def main(argv):
    if len(argv) != 1:
        print(__doc__)
        return 2
    src = argv[0]
    if not os.path.isfile(src):
        print(f"Not done. There is no file {src}.")
        return 1
    if os.path.getsize(src) != UPP_SIZE or sha(src) != UPP_SHA256:
        print("Not done. This is not OWON's Scope.upp for the HDS2202S_LS, V2.5.1 "
              f"({UPP_SIZE:,} bytes, SHA-256 {UPP_SHA256}).\n"
              f"The file given has {os.path.getsize(src):,} bytes, SHA-256 {sha(src)}.")
        return 1
    keep = os.path.join(ROOT, "Scope.upp")
    if os.path.abspath(src) != os.path.abspath(keep):
        shutil.copyfile(src, keep)
    out = os.path.join(ROOT, "extracted")
    upp_tool.unpack(keep, out)
    app, data = os.path.join(out, "mcu_app.bin"), os.path.join(out, "sram_init.bin")
    r = subprocess.run([sys.executable, os.path.join(TOOLS, "keil_rwdata.py"), app, data], capture_output=True, text=True)
    if r.returncode:
        print("Not done. tools/keil_rwdata.py failed:\n" + r.stdout + r.stderr)
        return 1
    if sha(app) != APP_SHA256 or sha(data) != DATA_SHA256:
        print("Not done. The unpacked files are not the ones the patch was worked out on.")
        return 1
    print(f"\nready: Scope.upp and extracted/ are in {ROOT}\nnext:  python tools/build_patch.py")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
