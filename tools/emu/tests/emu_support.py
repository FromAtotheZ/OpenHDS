"""Shared by the emulator's tests: paths, one booted machine per image, the device's settings, and the
comparison with a screenshot taken from the real scope. PC only.

    python -m unittest discover -s tools/emu/tests          (from the repository root)
"""
import os
import sys
import unittest

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import struct                                                                     # noqa: E402
import zlib                                                                       # noqa: E402

from tools.emu import Machine, Picture, compare_region, load_device_screenshot     # noqa: E402,F401
from tools.emu import firmware as F                                               # noqa: E402

STOCK = os.path.join(ROOT, "extracted", "mcu_app.bin")
PACKAGES = {"stock": STOCK,
            "step1d": os.path.join(ROOT, "fw", "build", "step1d", "Scope.upp"),
            "step2a": os.path.join(ROOT, "fw", "build", "step2a", "Scope.upp"),     # build 28869644
            "step2b": os.path.join(ROOT, "fw", "build", "step2b", "Scope.upp"),     # build 28873518, on the scope
            "step4": os.path.join(ROOT, "fw", "build", "step4", "Scope.upp"),       # build 28892151, on the scope
            "step5a": os.path.join(ROOT, "fw", "build", "step5a", "Scope.upp")}     # the whole slot, 0x70800 bytes (see image())
SLOT_LEN = 0x70800                      # the application slot 0x0800C800..0x0807CFFF
SHOTS = {"step2a": os.path.join(ROOT, "analysis", "step2a_dev"), "step2b": os.path.join(ROOT, "analysis", "step2b_dev")}

# The scope's settings when the screenshots in analysis/step2a_dev and step2b_dev were taken, as far
# as the screenshots themselves show them: theme Matrix; both probes 10X; CH1 2 V/div at -2.88 div;
# CH2 2 V/div at -2.00 div and off; 200 us/div; 8K memory; trigger CH1 rising 3.60 V, Auto.
# The channel commands leave CH2 as the selected channel, as it was on the scope (the CH key opened
# the list of CH2 in step2a_dev/04).
DEVICE_SETUP = [":DECode THEme 1", ":CH1:PROBe 10X", ":CH2:PROBe 10X", ":CH1:SCALe 2V", ":CH2:SCALe 2V",
                ":CH1:OFFSet -2.88", ":CH2:OFFSet -2.00", ":CH2:DISPlay OFF", ":HORizontal:SCALe 200us",
                ":ACQuire:DEPMem 8K", ":TRIGger:SINGle:EDGe:LEVel 3.6V"]
PANEL = (140, 22, 313, 186)             # the list panel in the Side layout: x 140..313, y 22..186
# what the FPGA draws on the device where the UI layer is transparent (theme Matrix): black, the frame
# and the grid dots, the CH1 trace
FPGA_COLOURS = {(0, 0, 0), (72, 76, 72), (152, 152, 152), (56, 252, 16)}
# ... and a reference trace: RGB565 0xB9F7, the value the stock palette loader writes to register 0xCD
# (no theme of ours changes that register)
REFERENCE_COLOUR = (184, 60, 184)

_machines = {}


def need(*paths):
    for p in paths:
        if not os.path.exists(p):
            raise unittest.SkipTest(f"input missing: {p}")


def image(path):
    """What Machine() is given for this package or image file. firmware.load_image takes an application
    of the stock length only (458,684 bytes). From step 5 on a build's application is the whole slot,
    0x70800 bytes (the patch uses the end of the slot, fw/link.ld FLASH9): such a package is decoded
    here and handed over as a firmware.Image, which Machine() takes as it is and writes into the
    emulated flash at 0x0800C800 whatever its length. Checked as load_image and Image.check do it
    (file CRC, slot CRC, vector table, main loop, SysTick handler), but for the length."""
    raw = F.read_file(path)
    if len(raw) == F.APP_LEN:
        return F.load_image(path)
    plain = F.decode_upp(raw)
    if len(plain) >= 0xC8 and zlib.crc32(plain[4:]) == struct.unpack_from("<I", plain, 0)[0] and plain[0x14:0x1F] == b"UpgradePack":
        typ, off, size, crc = struct.unpack_from("<IIII", plain, 0x60)
        seg = plain[off:off + size]
        if typ != 1 or zlib.crc32(seg) != crc:
            raise F.ImageError(f"{path}: the application slot is empty or fails its CRC")
    else:
        seg = raw                                               # an application image of another length
    if len(seg) == F.APP_LEN:
        return F.load_image(path)
    img = F.Image(seg, path)
    sp, reset = struct.unpack_from("<II", seg, 0)
    if not (F.APP_LEN < len(seg) <= SLOT_LEN and len(seg) % 4 == 0 and F.RAM_LO < sp <= F.RAM_LO + F.RAM_SIZE and
            F.BASE < reset < F.BASE + F.APP_LEN and img.bytes_at(F.MAIN_LOOP, 4) == bytes.fromhex("fbf7f5ff") and
            img.vector(15) == 0x0801FFBA):
        raise F.ImageError(f"{path}: not firmware V2.5.1 in an image of the stock length or of up to {SLOT_LEN} bytes")
    return img


def machine(name, device=False):
    """(machine, snapshot): one booted Machine per image for the whole test run; device=True: with the
    scope's settings applied and 1.5 s gone by (the trigger level line is shown for 1 s after a change).
    Restore the snapshot before use."""
    key = (name, device)
    if key not in _machines:
        need(PACKAGES[name])
        m = Machine(image(PACKAGES[name]))
        if device:
            for cmd in DEVICE_SETUP:
                m.scpi(cmd)
            m.wait_ms(1500)
        _machines[key] = (m, m.snapshot())
    m, snap = _machines[key]
    m.restore(snap)
    return m, snap


def steps(m, seq):
    """Numbers = remote keys as the screenshots' scripts sent them (`:DECode KEY n`); 'w<ms>' = wait;
    'k<n>' = a panel key; any other text = a command."""
    for s in seq:
        if isinstance(s, int):
            m.inject_key(s)
        elif s[0] == "w":
            m.wait_ms(int(s[1:]))
        elif s[0] == "k":
            m.key(int(s[1:]))
        else:
            m.scpi(s)


class Comparison:
    """An emulated picture against a device screenshot (320 x 240 RGB of the composed screen)."""

    def __init__(self, pic, path):
        self.pic, self.path = pic, path
        dev = self.device = load_device_screenshot(path)
        self.panel = compare_region(pic, dev, *PANEL)                       # every pixel of the panel region
        every = compare_region(pic, dev, 0, 0, 319, 239)
        self.opaque = [d for d in every if d[4] != 0]                       # UI pixels that differ, whole screen
        self.n_opaque = sum(1 for i in pic.indices if i)
        self.transparent = set(dev[y][x] for y in range(240) for x in range(320) if not pic.indices[y * 320 + x])

    @staticmethod
    def box(diffs):
        if not diffs:
            return "-"
        xs, ys = [d[0] for d in diffs], [d[1] for d in diffs]
        return f"x {min(xs)}..{max(xs)}, y {min(ys)}..{max(ys)}"

    def line(self, name, is_list=True):
        n = (PANEL[2] - PANEL[0] + 1) * (PANEL[3] - PANEL[1] + 1)
        panel = (f"{len(self.panel):5d} of {n} pixels differ" if is_list else
                 f"no list there ({len(self.panel)} pixels of the FPGA's grid and trace)")
        return (f"{name:34s} panel region: {panel} | UI pixels, whole screen: {len(self.opaque)} of "
                f"{self.n_opaque} differ" + (f" ({self.box(self.opaque)})" if self.opaque else ""))
