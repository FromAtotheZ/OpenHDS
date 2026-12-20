"""Save > File type Image > Save file from the Save list: the file is written, under its own name, and the picture is the
screen without the list.

    python tools/emu/tests/image_save.py [--package fw/build/usb/Scope.upp]

Two faults of the Save list's image save, found on the scope on 2026-12-14 (analysis/ui_menu_ledger.md, step 60):
- OWON's wrapper appends 16 bytes of its own stack that nothing has set to "1:/image<n>.bmp". Reached from the Save list
  those were not empty: the writer got a name with two more characters and no image1.bmp came of it.
- With Screen memory = Strips a frame is held back for a moment after a key, so the frame "without the list" that the
  save draws first had not gone to the screen when the writer read the screen back: the picture showed the Save list.

Each case (Strips on and off) opens the Save list, saves an image, and checks: the path the stock writer (FUN_080410A0)
is given; that the picture on the FPGA at that moment is the one from before the list was opened; that image1.bmp reads
back over USB (`:MEMory? D`) with the length of a 320 x 240 picture. Exit code 1 when a case fails.
"""
import argparse
import os
import struct
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, ROOT)
from unicorn import UC_HOOK_CODE  # noqa: E402
from unicorn.arm_const import UC_ARM_REG_R0  # noqa: E402

from tools.emu import Machine  # noqa: E402

WRITER = {"O07": 0x0803C1E8}                             # FUN_080410A0 in a05's program


def writer(m):
    """FUN_080410A0 in m's program (the older old-generation ones: through V7.1.1's, tools/targets/<name>.py FW_ROUTINES has it)"""
    if m.t.name in WRITER or m.t.name == "A05":
        return WRITER.get(m.t.name, 0x080410A0)
    import importlib
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    t = importlib.import_module("targets").load(m.t.name.lower())
    return t.FW_ROUTINES.get(0x080410A0) or t.FW_FLASH.get(0x080410A0) or 0x080410A0
BMP_BYTES = 230454


def case(package, strips):
    m = Machine(package)
    seen = {}

    def hook(uc, addr, size, _):                          # (added before any pass runs: a later hook misses cached code)
        if "path" not in seen:
            seen["path"] = bytes(uc.mem_read(uc.reg_read(UC_ARM_REG_R0), 40)).split(b"\0")[0]
            seen["frame"] = bytes(m.fpga.frame) if m.fpga.frame is not None else None
    m.uc.hook_add(UC_HOOK_CODE, hook, begin=writer(m), end=writer(m))
    m.scpi(f":DECode X {1 if strips else 0}")
    m.wait_ms(1500)
    plain = bytes(m.fpga.frame) if m.fpga.frame is not None else None
    m.key(10, settle_ms=400)                              # the Save list
    with_list = bytes(m.fpga.frame) if m.fpga.frame is not None else None
    m.key(12, settle_ms=200)                              # File type
    m.key(14, settle_ms=300)                              # ... Image
    for _ in range(3):
        m.key(12, settle_ms=200)                          # File name, Wave source, Save file
    m.key(14, settle_ms=300)
    m.wait_ms(8000)
    problems = []
    if seen.get("path") != b"1:/image1.bmp":
        problems.append(f"the writer was given {seen.get('path')!r}, not b'1:/image1.bmp'")
    if plain is None or with_list is None or plain == with_list:
        problems.append("the test could not tell the screen with the list from the one without")
    elif seen.get("frame") != plain:
        what = "the Save list was still on it" if seen.get("frame") is not None and seen["frame"] != plain else "no picture"
        diff = sum(a != b for a, b in zip(seen.get("frame") or b"", plain))
        problems.append(f"the picture on the screen when the writer started was not the screen without the list ({what}; {diff} bytes differ)")
    r = m.scpi(":MEMory? D 0 image1.bmp", raw=True, settle_ms=400)
    size = 0
    for k in range(9):
        r = m.scpi(f":MEMory? D {k} image1.bmp", raw=True, settle_ms=300)
        n = struct.unpack_from("<I", r)[0]
        size += n
        if n < 32768:
            break
    if size != BMP_BYTES:
        problems.append(f"image1.bmp has {size} bytes over USB, not {BMP_BYTES}")
    if "build=" not in m.scpi(":DECode?"):
        problems.append("the scope does not answer after the save")
    print(f"{'ok    ' if not problems else 'FAILED'} strips {'on ' if strips else 'off'}: path {seen.get('path')!r}, {size} bytes, build {m.image.build_id()}"
          + "".join("\n         " + p for p in problems))
    return not problems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--package", default=os.path.join(ROOT, "fw", "build", "usb", "Scope.upp"))
    a = ap.parse_args()
    bad = sum(not case(a.package, strips) for strips in (True, False))
    print("all as expected" if not bad else f"{bad} cases FAILED")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
