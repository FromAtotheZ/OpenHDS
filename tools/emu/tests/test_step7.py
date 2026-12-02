"""Keep the settings across a firmware install (fw/keepset.c; steps 7 and 8). The image under test is the
build that ships, fw/build/step8/Scope.upp; its reference is the same image with the stock four bytes
back in place of the call of keepset (fw/build/step8/ref_without_keepset.bin; see NEW / REF below).
Step 7's own image was proven against step 5b (fw/build/step5b/Scope.upp, build 28902767).

    python -m unittest discover -s tools/emu/tests

One call in the stock start-up routine FUN_0803F250 changed: where it fetched the "upgraded" word of
the parameter page for its third test it now calls keepset(). The emulator's drive starts empty, so
its ordinary boot never gets that far (the settings file does not load: the stock reset). The
starts that matter are made here: a drive with a saved 1:/system/table.bin and a marker file (made
by the reference build's own power-off save and its own wave-file save), the parameter page as the
bootloader leaves it after an install, a power cycle with noise in all of the RAM. Which stock
routines a start enters, and in which order, is recorded with code hooks.

  Keep        an install's first start with valid settings: they stay (the four spare bytes of ours
              too), the drive is untouched, the mark is cleared, the stored checksum is the one the
              stock reset stores, the screen and the FPGA traffic are those of an ordinary start of
              step 5b with the same drive; the start after it is an ordinary one. With Screen memory =
              Strips saved: strips start by themselves after 10 s. A kept start that is cut off at
              SPI1 or at the checksum (the two calls that run earlier than in the stock firmware)
              has taken the mark out of the page before: the next start is an ordinary one.
              A manual update (the settings saved with the scope as the drive): a kept start comes
              back as the command device, the one setting that is not kept
  StockReset  the mark with no settings file, with one that fails its checksum, with a short one, with
              an empty one; the key chord (F1 + Run/Stop) with and without the mark; a word in the
              page that is not the bootloader's mark: the stock factory reset, keepset not entered
              (or, for the odd word, entered and answered with it), everything equal to step 5b.
              The mark set by the firmware itself (its save of the factory block to flash, the stock
              routine called here): keepset finds the firmware's checksum stored already - no
              install - and leaves it to the stock reset, equal to step 5b
  NoFlag      no install since the last start: keepset is entered and returns; nothing else differs
              from step 5b (FPGA traffic of the start, RAM, picture, drive, parameter page)
  SafeMode    Back held on an install's first start: the settings are kept, the start is safe mode
  FuzzSmoke   a short run of fuzz7.py (the long runs are made from the command line)
"""
import os
import random
import re
import struct
import sys
import unittest
import zlib

import emu_support as S
import fuzz5
import fuzz5b
import test_step5 as T5
from tools.emu import Machine
from tools.emu import firmware as F
from unicorn import UC_HOOK_CODE

# The image under test and its reference. Default: the build that ships (step 8) and the same image
# without the call, written by
#     python tools/emu/tests/fuzz7.py --new <Scope.upp> --make-ref <reference.bin>
# Another build: STEP7_NEW = its package, STEP7_MAP = its patch.map (default: beside the package),
# STEP7_REF = its reference. Step 7's own image, which has no control-mode line (the one test of
# that fails there, as it must): STEP7_NEW=fw/build/step7/Scope.upp STEP7_REF=fw/build/step5b/Scope.upp.
NEW = os.environ.get("STEP7_NEW") or os.path.join(S.ROOT, "fw", "build", "step8", "Scope.upp")
REF = os.environ.get("STEP7_REF") or os.path.join(S.ROOT, "fw", "build", "step8", "ref_without_keepset.bin")
MAP = os.environ.get("STEP7_MAP") or os.path.join(os.path.dirname(NEW), "patch.map")
REF_NAME = "step 5b" if os.path.normcase(os.path.abspath(REF)) == os.path.normcase(os.path.abspath(fuzz5b.NEW)) else "the same build without the call"
SITE, SITE_STOCK = 0x0803F294, bytes.fromhex("51484068")           # the call of keepset; the stock read of the word
PARAM, SETTINGS, SETTINGS_N = 0x0807D000, 0x20001C60, 0x868
CRC_WORD, UPGRADED_WORD, KEY_RAW = 0x200019E8, 0x200019EC, 0x200000C8
INFO_VERSION = 0x0807D800 + 0x14                    # the factory block in flash: the installed version's name
SPARE = slice(0x1EC, 0x1F0)                         # theme, menu style, menus / strips, meter options (fw_api.h FW_SET_*)
MENUS, MODE, S_BLOCK, MAGIC_SAFE = 0x20001E4E, T5.MODE, T5.S_BLOCK, T5.MAGIC_SAFE
POWER_OFF_SAVE = 0x08047480                         # the firmware saves its settings to 1:/system/table.bin (called at power-off)
UPDATE_ARM = 0x08037594                             # what System held 3.5 s does: the scope becomes the drive, the update is armed
USB_MODE = SETTINGS + 0x165                         # the settings' USB byte: 1 = the command device, else the drive
LOAD_BUFFER = 0x2000D830                            # where FUN_08040138 reads the settings file before it copies it (seen in the emulator)
FACTORY_SAVE = 0x08040730                           # the firmware saves the factory block to flash and sets the "upgraded" word itself
CHORD_TEST = 0x0803F282                             # FUN_0803F250: here it reads the key matrix word for the chord 0x359
CFG_FLASH_LEN = T5.CFG_FLASH_LEN
ROUTINES = {0x08040138: "load", 0x080388BC: "RESET", 0x08015594: "format", 0x0801C860: "spi1", 0x0802FEA4: "crc",
            0x0804075C: "save", 0x0803CC18: "menus"}       # (menus: the first call of the normal start, also made by the defaults)
KEEP = ["load", "keepset", "save", "spi1", "crc", "save", "menus"]      # (the mark leaves the page before SPI1 and the checksum)
ORDINARY_NEW, ORDINARY_REF = ["load", "keepset", "menus"], ["load", "menus"]


def keepset_address():
    for line in open(MAP, encoding="utf-8", errors="replace"):
        m = re.match(r"\s+0x([0-9a-f]{8,16})\s+keepset\s*$", line)
        if m:
            return int(m.group(1), 16)
    raise AssertionError("keepset is not in the map")


def keepset_size():
    for line in open(MAP, encoding="utf-8", errors="replace"):
        m = re.match(r"\s+\.text\.keepset\s+0x[0-9a-f]{8,16}\s+0x([0-9a-f]+)\s", line)
        if m:
            return int(m.group(1), 16)
    raise AssertionError("keepset's section is not in the map")


def without_the_call(package):
    """The application image of a package with the stock read of the word put back in place of the call
    of keepset: the same build without the change, as a reference for a build that has no other."""
    data = bytearray(S.image(package).data)
    at = SITE - F.BASE
    h, l = struct.unpack_from("<HH", data, at)
    assert (h & 0xF800) == 0xF000 and (l & 0xD000) == 0xD000, f"{package}: no call at {SITE:#x}"
    data[at:at + 4] = SITE_STOCK
    return bytes(data)


def power_on(m, hold=(), hold_ms=4000, until=14000, seed=7):
    """Switch off and on: noise in all of the RAM, then the start from the reset vector, with these keys
    of the panel held for the first hold_ms."""
    m.wr(F.RAM_LO, random.Random(seed).randbytes(F.RAM_SIZE))
    m.reset()
    hold = tuple(hold)
    for k in hold:
        m.gpio.keys.add(k)
    m._skip = None
    if m._run() != F.MAIN_LOOP:
        raise RuntimeError("start-up did not reach the main loop")
    m.booted = True
    while m.ms < until:
        if hold and m.ms >= hold_ms:
            for k in hold:
                m.gpio.keys.discard(k)
            hold = ()
        m.run_pass()
    for k in hold:
        m.gpio.keys.discard(k)


def installed(m):
    """The parameter page as the bootloader leaves it after an install: its own CRC of the application
    slot, upgraded = 1, no update pending, and behind those 16 bytes what its save drags along (it
    writes 2 KB of its RAM; analysis/device/bootloader.md 2)."""
    slot = bytes(m.rd(F.BASE, S.SLOT_LEN))
    m.wr(PARAM, struct.pack("<4I", zlib.crc32(slot), 1, 0, 0xFFFFFFFF) + bytes((7 * i + 1) & 0xFF for i in range(0x7F0)))


class Start:
    """One start of an image from the reset vector with a given drive and parameter page."""

    def __init__(self, image, disk=None, flag=None, hold=(), chord=False, until=14000, word=None, version=None, own=False, page=None,
                 watch=None):
        m = self.m = Machine(S.image(image), boot=False, cache=False, log=open(os.devnull, "w"))
        if disk is not None:
            m.disk[:] = disk
        if flag:
            installed(m)
        if own:                                                     # the firmware's own mark: its page save, the checksum it stored still right
            m.wr(PARAM, struct.pack("<3I", model_crc(m), 1, 0) + b"\xff" * (0x800 - 12))
        if page is not None:                                        # the page as another start left it
            m.wr(PARAM, page)
        self.seen = {}                                              # watch: what the page and the drive are when these routines are entered
        for addr, name in (watch or {}).items():
            m.uc.hook_add(UC_HOOK_CODE, lambda uc, a, s, n: self.seen.setdefault(n, (bytes(m.rd(PARAM, 0x800)), bytes(m.disk))), name,
                          begin=addr, end=addr)
        if word is not None:
            m.wr(PARAM + 4, struct.pack("<I", word))
        if version is not None:                                     # the factory block's version name in flash (the bootloader writes it)
            assert bytes(m.rd(INFO_VERSION, 7)) == b"V2.5.1\0"
            m.wr(INFO_VERSION, version)
        self.param_before = bytes(m.rd(PARAM, 0x800))
        self.disk_before = bytes(m.disk)
        self.seq = []
        names = dict(ROUTINES)
        if image == NEW:
            names[keepset_address()] = "keepset"
        for addr, name in names.items():
            m.uc.hook_add(UC_HOOK_CODE, lambda uc, a, s, n: self.seq.append(n), name, begin=addr, end=addr)
        if chord:
            # The stock chord test reads the key matrix word that the 1 ms tick's scan stores. The emulator
            # gives no tick before that point of the start, so the word is still 0 there: it is given
            # what the scan stores with F1 and Run/Stop down (0x359), and the two keys are held.
            m.uc.hook_add(UC_HOOK_CODE, lambda uc, a, s, _: uc.mem_write(KEY_RAW, struct.pack("<I", 0x359)), begin=CHORD_TEST, end=CHORD_TEST)
            hold = (1, 18)
        m.fpga.watch = []
        power_on(m, hold=hold, until=until)
        self.start_seq = list(self.seq)
        self.fpga_writes = m.fpga.watch
        m.fpga.watch = None

    def again(self, until=14000, hold=()):
        del self.seq[:]
        self.m.fpga.watch = []
        power_on(self.m, hold=hold, until=until)
        self.fpga_writes = self.m.fpga.watch
        self.m.fpga.watch = None
        return list(self.seq)

    def settings(self):
        return bytes(self.m.rd(SETTINGS, SETTINGS_N))

    def param(self):
        return struct.unpack("<3I", self.m.rd(PARAM, 12))


def model_crc(m):
    """What the firmware's checksum routine gives for this machine's flash (the emulated configuration flash reads 0xFF)."""
    return zlib.crc32(b"\xff" * CFG_FLASH_LEN, zlib.crc32(bytes(m.rd(F.BASE, S.SLOT_LEN))))


_drives = {}


def drive(kind="plain"):
    """(the drive's 8 MB, the settings as saved): made by the reference build - settings changed by
    commands and, for our four spare bytes, in RAM; a stopped capture saved as 1:/wave1.csv (the
    marker file); the firmware's own power-off save. kind 'strips': Screen memory = Strips as well."""
    if kind not in _drives:
        S.need(REF)
        m = Machine(S.image(REF), log=open(os.devnull, "w"))
        for cmd in (":HORizontal:SCALe 200us", ":CH1:SCALe 2V", ":CH2:DISPlay OFF", ":DECode THEme 2", ":ACQuire:DEPMem 8K",
                    ":TRIGger:SINGle:EDGe:LEVel 1V"):
            m.scpi(cmd)
        m.wr(SETTINGS + 0x1ED, bytes([1]))                          # menu style: full width
        m.wr(SETTINGS + 0x1EF, bytes([0x14]))                       # meter options: log interval 10 s, trend span, thermocouple bits
        if kind == "strips":
            m.scpi(":DECode X 1")
            m.wait_ms(800)
        m.key(18)                                                   # Run/Stop, then the Save list's row "Save file" (a wave file)
        m.key(10)
        for _ in range(4):
            m.key(12, settle_ms=60)
        m.key(14, settle_ms=300)
        m.wait_ms(2500)
        m.key(18)
        m.wait_ms(300)
        m.irq(POWER_OFF_SAVE)
        disk, saved = bytes(m.disk), bytes(m.rd(SETTINGS, SETTINGS_N))
        assert b"TABLE   BIN" in disk and b"WAVE1   CSV" in disk and saved + struct.pack("<I", m.rd32(SETTINGS + SETTINGS_N)) in disk
        assert saved[SPARE] == bytes([2, 1, 2 if kind == "strips" else 0, 0x14]), saved[SPARE].hex()
        _drives[kind] = (disk, saved)
    return _drives[kind]


def damaged(disk, saved, how):
    """The drive with a settings file that must not load."""
    d = bytearray(disk)
    at = d.index(saved)
    entry = d.index(b"TABLE   BIN")
    assert struct.unpack_from("<I", d, entry + 28)[0] == SETTINGS_N + 4
    if how == "checksum":                                           # one byte of the settings differs from what the checksum was taken of
        d[at + 0x40] ^= 0x10
    elif how == "short":                                            # the file ends after 100 bytes
        struct.pack_into("<I", d, entry + 28, 100)
    elif how == "empty":
        struct.pack_into("<I", d, entry + 28, 0)
    elif how == "sum word":                                         # the stored checksum itself is wrong
        d[at + SETTINGS_N] ^= 0xFF
    return bytes(d)


def same_state(test, a, b, what, ram_expected=(), disk=True):
    """Two starts ended alike: the picture, every FPGA register write of the start in order, the RAM below
    the stock stack and the patch's block, the drive."""
    T5.same_picture(test, a.m, b.m, what)
    test.assertEqual((a.m.ms, a.m.passes), (b.m.ms, b.m.passes), what)
    test.assertEqual(len(a.fpga_writes), len(b.fpga_writes), what)
    test.assertEqual(a.fpga_writes, b.fpga_writes, what)
    test.assertEqual(a.m.fpga.w, b.m.fpga.w, what)
    expected = [(CRC_WORD, CRC_WORD + 4, "the firmware's checksum of its own flash")] + list(ram_expected)
    diff = fuzz5.ram_diff(a.m, b.m, F.RAM_LO, fuzz5.STACK_LO, expected) + fuzz5.ram_diff(a.m, b.m, *fuzz5.PATCH_BLOCK)
    test.assertEqual([f"{lo:#x}..{hi - 1:#x}" for lo, hi in fuzz5.ranges(diff)], [], what)
    if disk:
        test.assertEqual(bytes(a.m.disk), bytes(b.m.disk), what)


def keys_alike(test, a, b, keys, what):
    for k in keys:
        for s in (a, b):
            s.m.key(k, settle_ms=250 if k in (5, 16) else 120)
        T5.same_picture(test, a.m, b.m, f"{what}, key {k}")


class Keep(unittest.TestCase):
    def test_an_install_with_valid_settings_keeps_them(self):
        S.need(NEW, REF)
        disk, saved = drive()
        k = Start(NEW, disk, flag=True)                             # the first start after an install of the new build
        o = Start(REF, disk)                                        # an ordinary start of step 5b with the same drive
        r = Start(NEW, None, flag=True)                             # the stock reset on the new build (no settings file): for its checksum
        self.assertEqual(k.start_seq, KEEP)
        self.assertEqual(o.start_seq, ORDINARY_REF)
        self.assertIn("RESET", r.start_seq)
        self.assertNotIn("keepset", r.start_seq)
        # the settings: what was saved, all 0x868 bytes, our spare bytes among them
        self.assertEqual(k.settings(), saved)
        self.assertEqual(k.settings()[SPARE], bytes([2, 1, 0, 0x14]))
        self.assertEqual(k.settings(), o.settings())
        self.assertEqual((k.m.scpi(":HORizontal:SCALe?"), k.m.scpi(":CH1:SCALe?"), k.m.scpi(":CH2:DISPlay?"), k.m.scpi(":ACQuire:DEPMem?")),
                         ("2e-04\n", "2e+00\n", "OFF\n", "8K\n"))
        self.assertIn(" theme=2 ", k.m.scpi(":DECode?"))
        for s in (o, r):
            for cmd in (":HORizontal:SCALe?", ":CH1:SCALe?", ":CH2:DISPlay?", ":ACQuire:DEPMem?", ":DECode?"):
                s.m.scpi(cmd)
        self.assertEqual(r.m.scpi(":HORizontal:SCALe?"), "1e-03\n")                   # (the reset: back to the defaults)
        k.m.scpi(":HORizontal:SCALe?")
        o.m.scpi(":HORizontal:SCALe?")
        # the drive: not a byte of it written; the marker file and the settings file are there
        self.assertEqual(bytes(k.m.disk), disk)
        self.assertNotEqual(bytes(r.m.disk), r.disk_before)
        # the parameter page: the mark gone, the checksum the stock reset stores, nothing else in the page
        want = model_crc(k.m)
        self.assertEqual(r.param(), (want, 0, 0))
        self.assertEqual(k.param(), (want, 0, 0))
        self.assertEqual(bytes(k.m.rd(PARAM, 0x800)), bytes(r.m.rd(PARAM, 0x800)))
        self.assertEqual(bytes(k.m.rd(PARAM + 12, 0x800 - 12)), b"\xff" * (0x800 - 12))
        self.assertEqual((k.m.rd32(CRC_WORD), k.m.rd32(UPGRADED_WORD)), (want, 0))
        self.assertEqual(struct.unpack_from("<3I", k.param_before), (zlib.crc32(bytes(k.m.rd(F.BASE, S.SLOT_LEN))), 1, 0))
        # the start itself: the picture, the FPGA traffic and the RAM of the ordinary start of step 5b
        same_state(self, k, o, f"an install's first start with settings against an ordinary start of {REF_NAME}")
        keys_alike(self, k, o, [17, 12, 14, 8, 9, 12, 12, 8, 5, 12, 8, 5, 5], "after the kept start")
        # the next start is an ordinary one: keepset returns at once, the page is not written again
        page = bytes(k.m.rd(PARAM, 0x800))
        self.assertEqual(k.again(), ORDINARY_NEW)
        self.assertEqual(o.again(), ORDINARY_REF)
        self.assertEqual(bytes(k.m.rd(PARAM, 0x800)), page)
        self.assertEqual(k.settings()[SPARE], bytes([2, 1, 0, 0x14]))
        self.assertEqual(k.m.scpi(":HORizontal:SCALe?"), "2e-04\n")
        o.m.scpi(":HORizontal:SCALe?")
        same_state(self, k, o, "the start after it")
        print(f"\n  keep: routines entered {' > '.join(k.start_seq)}; all {SETTINGS_N} settings bytes as saved; the drive's 8 MB unchanged; "
              f"parameter page {want:08x} / 0 / 0, the reset's; {len(k.fpga_writes)} FPGA writes of the start as an ordinary start's", file=sys.stderr)

    def test_a_start_that_dies_in_the_checksum_is_followed_by_an_ordinary_one(self):
        """SPI1 and the checksum run earlier in a kept start than the stock firmware runs them (it does at
        the end of its reset), and the emulator's configuration flash is a stand-in. Should they never
        come back on the scope: the mark is out of the page before they are called. The page and the
        drive as they are when each of the two is entered, taken to a scope that is switched on
        again, give an ordinary start with the settings."""
        S.need(NEW, REF)
        disk, saved = drive()
        k = Start(NEW, disk, flag=True, watch={0x0801C860: "spi1", 0x0802FEA4: "crc"})
        self.assertEqual(k.start_seq, KEEP)
        boot_crc = zlib.crc32(bytes(k.m.rd(F.BASE, S.SLOT_LEN)))
        for name in ("spi1", "crc"):
            page, drive_then = k.seen[name]
            self.assertEqual(struct.unpack_from("<3I", page), (boot_crc, 0, 0), name)     # the bootloader's CRC still; the mark gone
            self.assertEqual(page[12:], b"\xff" * (0x800 - 12), name)
            self.assertEqual(drive_then, disk, name)
        n, x = Start(NEW, drive_then, page=page), Start(REF, drive_then, page=page)
        self.assertEqual((n.start_seq, x.start_seq), (ORDINARY_NEW, ORDINARY_REF))
        self.assertEqual(n.settings(), saved)
        self.assertEqual(bytes(n.m.rd(PARAM, 0x800)), page)
        self.assertEqual(n.m.scpi(":HORizontal:SCALe?"), "2e-04\n")
        x.m.scpi(":HORizontal:SCALe?")
        same_state(self, n, x, "the start after one that died in the checksum")
        print(f"\n  a kept start cut off at SPI1 or at the checksum: the page is {boot_crc:08x} / 0 / 0 by then; the next start: "
              f"{' > '.join(n.start_seq)}, the settings kept", file=sys.stderr)

    def test_a_manual_update_comes_back_as_the_command_device(self):
        """A manual update: System held 3.5 s (the stock routine FUN_08037594: the scope becomes the drive
        and the update is armed), the package copied, the power key - which saves the settings with the
        USB byte 0 - and on again: the bootloader installs. A kept start writes 1 to the byte before
        the normal start applies it (the owner's ruling, step 8): the scope is the command device,
        everything else is as saved, and the start equals one whose settings were saved with the 1.
        Without an install the mode stays as saved (the drive), as always."""
        S.need(NEW, REF)
        disk, saved = drive()
        a = Start(NEW, disk)
        self.assertEqual((a.start_seq, a.m.rd8(USB_MODE)), (ORDINARY_NEW, 1))
        a.m.irq(UPDATE_ARM)
        self.assertEqual((a.m.rd8(USB_MODE), a.param()[1:]), (0, (0, 1)))
        a.m.irq(POWER_OFF_SAVE)
        armed = bytes(a.m.disk)
        as_drive = saved[:0x165] + b"\0" + saved[0x166:]
        self.assertIn(as_drive, armed)                              # the settings file now: the saved settings with the USB byte 0
        k = Start(NEW, armed, flag=True)                            # the bootloader has installed; the first start
        o = Start(REF, disk)                                        # an ordinary start with settings saved as the command device
        r = Start(REF, armed, flag=True)                            # the stock code after the same update: its reset
        p = Start(NEW, armed)                                       # no install: a power cycle of a scope that is the drive
        self.assertEqual((k.start_seq, o.start_seq, p.start_seq), (KEEP, ORDINARY_REF, ORDINARY_NEW))
        self.assertIn("RESET", r.start_seq)
        self.assertEqual((k.m.rd8(USB_MODE), r.m.rd8(USB_MODE), p.m.rd8(USB_MODE)), (1, 1, 0))
        self.assertEqual(k.settings(), saved)                       # all 0x868 bytes as saved before the update was armed
        self.assertEqual(p.settings(), as_drive)
        self.assertEqual(k.m.scpi(":HORizontal:SCALe?"), "2e-04\n")  # (a command is answered: the command device)
        o.m.scpi(":HORizontal:SCALe?")
        self.assertEqual(r.m.scpi(":HORizontal:SCALe?"), "1e-03\n")
        with self.assertRaises(Exception):                          # the drive takes no commands
            p.m.scpi(":HORizontal:SCALe?")
        self.assertEqual(bytes(k.m.disk), armed)
        # (the two drives differ in the settings file's USB byte and checksum, and so does the buffer the file was read into)
        same_state(self, k, o, "a kept start after a manual update against a start with the USB byte saved as 1", disk=False,
                   ram_expected=[(LOAD_BUFFER + 0x165, LOAD_BUFFER + 0x166, "the settings file as read: its USB byte"),
                                 (LOAD_BUFFER + SETTINGS_N, LOAD_BUFFER + SETTINGS_N + 4, "the settings file as read: its checksum")])
        self.assertEqual(bytes(k.m.rd(LOAD_BUFFER, SETTINGS_N)), as_drive)
        keys_alike(self, k, o, [17, 12, 8, 9, 12, 8, 5, 5, 5], "after a manual update")
        print(f"\n  a manual update (the settings saved with the scope as the drive): {' > '.join(k.start_seq)}; USB byte 1, a command "
              f"answered, the other 2151 settings bytes as saved; equal to a start saved as the command device. No install: the byte "
              f"stays 0", file=sys.stderr)

    def test_strips_saved_as_on_start_by_themselves(self):
        S.need(NEW, REF)
        disk, saved = drive("strips")
        k = Start(NEW, disk, flag=True, until=9000)
        o = Start(REF, disk, until=9000)
        self.assertEqual(k.start_seq, KEEP)
        self.assertEqual(k.m.rd8(MENUS), 2)
        self.assertFalse(fuzz5.owns(k.m))                           # not in the first 10 s
        same_state(self, k, o, "strips saved, 9 s after an install's first start")
        for s in (k, o):
            s.m.wait_ms(6000)
        self.assertTrue(fuzz5.owns(k.m) and fuzz5.owns(o.m))
        self.assertIn(" st=1/", k.m.scpi(":DECode?"))
        o.m.scpi(":DECode?")
        T5.same_picture(self, k.m, o.m, "strips drawing after an install's first start")
        keys_alike(self, k, o, [17, 12, 14, 8, 9, 8, 5, 5, 5, 6], "strips after the kept start")
        self.assertTrue(fuzz5.owns(k.m) and fuzz5.owns(o.m))
        self.assertEqual(bytes(k.m.disk), disk)


class StockReset(unittest.TestCase):
    def test_every_other_reason_for_the_reset_is_left_to_the_stock_code(self):
        S.need(NEW, REF)
        disk, saved = drive()
        cases = [("the mark, an empty drive", dict(disk=None, flag=True)),
                 ("the mark, a settings file that fails its checksum", dict(disk=damaged(disk, saved, "checksum"), flag=True)),
                 ("the mark, a settings file with a wrong checksum word", dict(disk=damaged(disk, saved, "sum word"), flag=True)),
                 ("the mark, a settings file of 100 bytes", dict(disk=damaged(disk, saved, "short"), flag=True)),
                 ("no mark, a settings file that fails its checksum", dict(disk=damaged(disk, saved, "checksum"))),
                 ("the mark, valid settings, the chord F1 + Run/Stop", dict(disk=disk, flag=True, chord=True)),
                 ("no mark, valid settings, the chord", dict(disk=disk, chord=True)),
                 # ... and three in which the stock tests pass and keepset is asked: it hands the word back
                 ("the mark, a settings file of no bytes (the stock load takes it for valid)", dict(disk=damaged(disk, saved, "empty"), flag=True, asked=True)),
                 ("the mark, valid settings, but flash says another firmware version", dict(disk=disk, flag=True, version=b"V2.5.2\0", asked=True)),
                 ("valid settings, the word is 2", dict(disk=disk, word=2, asked=True)),
                 ("valid settings, an erased page (the word is FFFFFFFF)", dict(disk=disk, word=0xFFFFFFFF, asked=True)),
                 # ... and one in which keepset takes the checksum first and finds it stored already: no install
                 ("the mark with this firmware's checksum stored (no install: the firmware's own mark), valid settings",
                  dict(disk=disk, own=True, asked="checksum"))]
        lines = []
        for name, kw in cases:
            asked = kw.pop("asked", False)
            n, x = Start(NEW, **kw), Start(REF, **kw)
            self.assertIn("RESET", n.start_seq, name)
            self.assertIn("format", n.start_seq, name)
            if asked == "checksum":                                 # keepset takes the mark out, the checksum, and hands the word back
                self.assertEqual(n.start_seq[:7], ["load", "keepset", "save", "spi1", "crc", "save", "RESET"], name)
                self.assertEqual(n.start_seq[:1] + n.start_seq[5:], x.start_seq, name)
                self.assertEqual(struct.unpack_from("<3I", n.param_before), (model_crc(n.m), 1, 0), name)
            elif asked:                                             # keepset is asked and hands the word back: the stock test resets
                self.assertEqual([s for s in n.start_seq if s != "keepset"], x.start_seq, name)
                self.assertEqual(n.start_seq[:3], ["load", "keepset", "save"], name)
            else:                                                   # the stock code has jumped to its reset before the call
                self.assertNotIn("keepset", n.start_seq, name)
                self.assertEqual(n.start_seq, x.start_seq, name)
                self.assertEqual("load" in n.start_seq, "chord" not in kw, name)
            same_state(self, n, x, name)
            self.assertEqual((n.param()[1:], x.param()[1:]), ((0, 0), (0, 0)), name)
            self.assertEqual(n.param()[0], model_crc(n.m), name)
            self.assertEqual(bytes(n.m.rd(PARAM + 4, 0x7FC)), bytes(x.m.rd(PARAM + 4, 0x7FC)), name)
            self.assertNotIn(b"WAVE1   CSV", bytes(n.m.disk), name)                  # formatted: the marker file is gone
            self.assertEqual(n.m.scpi(":HORizontal:SCALe?"), "1e-03\n", name)
            x.m.scpi(":HORizontal:SCALe?")
            keys_alike(self, n, x, [17, 12, 8, 5, 5, 5], name)
            lines.append(f"    {name}: {' > '.join(n.start_seq[:11])}")
        print(f"\n  the stock reset, {len(cases)} cases, each equal to {REF_NAME} in picture, FPGA traffic, RAM, drive and parameter page:\n"
              + "\n".join(lines), file=sys.stderr)

    def test_the_firmwares_own_mark_is_left_to_the_stock_reset(self):
        """The firmware sets the word itself when it saves the factory block to flash (FUN_08040730, nine
        callers: factory calibration, import and export of the block), to have its reset read the block
        back from flash. Here that stock routine sets it, on a scope that runs the new build since an
        install (so the stored checksum is the firmware's): the next start is the stock reset."""
        S.need(NEW, REF)
        disk, saved = drive()
        n = Start(NEW, disk, flag=True)                             # the new build after its install (settings kept)
        x = Start(REF, disk, own=True, word=0)                      # step 5b, an ordinary start; its own checksum in the page too
        self.assertEqual((n.start_seq, x.start_seq), (KEEP, ORDINARY_REF))
        self.assertEqual((n.param(), x.param()), ((model_crc(n.m), 0, 0), (model_crc(x.m), 0, 0)))
        for s in (n, x):
            s.m.wr(SETTINGS + 0x1F0 + 0x200, bytes([0x5A]))         # a byte of the factory block, behind the names, as a calibration would change it
            s.m.irq(FACTORY_SAVE)
            self.assertEqual(s.param()[1:], (1, 0))
            self.assertEqual(s.m.rd8(0x0807D800 + 0x200), 0x5A)     # in flash now
            self.assertEqual(bytes(s.m.rd(0x0807D800, 0x78)), saved[0x1F0:0x1F0 + 0x78])
            s.m.irq(POWER_OFF_SAVE)
        self.assertEqual(n.param(), (model_crc(n.m), 1, 0))         # (the stored checksum is not touched by that routine)
        seq_n, seq_x = n.again(), x.again()
        self.assertEqual(seq_x[:3], ["load", "save", "RESET"])
        self.assertEqual(seq_n[:7], ["load", "keepset", "save", "spi1", "crc", "save", "RESET"])
        self.assertEqual(seq_n[:1] + seq_n[5:], seq_x)
        self.assertIn("format", seq_n)
        same_state(self, n, x, "the start after the firmware's own save of the factory block")
        self.assertEqual((n.param(), x.param()), ((model_crc(n.m), 0, 0), (model_crc(x.m), 0, 0)))
        self.assertEqual(n.m.rd8(SETTINGS + 0x1F0 + 0x200), 0x5A)   # the block read back from flash, as the stock reset does
        self.assertEqual(n.m.scpi(":HORizontal:SCALe?"), "1e-03\n")
        x.m.scpi(":HORizontal:SCALe?")
        self.assertNotIn(b"WAVE1   CSV", bytes(n.m.disk))
        keys_alike(self, n, x, [17, 12, 8, 5, 5, 5], "after the firmware's own mark")
        print(f"\n  the firmware's own mark (FUN_08040730, then a power cycle): {' > '.join(seq_n[:11])}; equal to {REF_NAME}", file=sys.stderr)


class NoFlag(unittest.TestCase):
    def test_a_start_without_an_install_is_what_it_was(self):
        S.need(NEW, REF)
        disk, saved = drive()
        n, x = Start(NEW, disk), Start(REF, disk)
        self.assertEqual(n.start_seq, ORDINARY_NEW)
        self.assertEqual(x.start_seq, ORDINARY_REF)
        same_state(self, n, x, "a start without an install")
        self.assertEqual(bytes(n.m.rd(PARAM, 0x800)), n.param_before)                 # the page is not touched
        self.assertEqual(bytes(n.m.disk), disk)
        self.assertEqual(n.settings(), saved)
        self.assertEqual(n.m.rd32(CRC_WORD), x.m.rd32(CRC_WORD))                      # (the page's old word, on both)
        keys_alike(self, n, x, [17, 12, 14, 8, 6, 7, 15, 10, 8, 9, 12, 8, 5, 12, 8, 5, 1, 5, 16], "after a start without an install")
        # a hole of the stock load, left as it is where no install is involved: a settings file of no
        # bytes "loads" (0x86C zero bytes with the checksum 0), and the start goes on with empty settings
        e, y = Start(NEW, damaged(disk, saved, "empty")), Start(REF, damaged(disk, saved, "empty"))
        self.assertEqual((e.start_seq, y.start_seq), (ORDINARY_NEW, ORDINARY_REF))
        self.assertEqual(e.settings(), y.settings())
        same_state(self, e, y, "no install, an empty settings file")
        print(f"\n  no install: {' > '.join(n.start_seq)} ({REF_NAME}: {' > '.join(x.start_seq)}); {len(n.fpga_writes)} FPGA writes of the start, "
              f"the RAM, the picture, the drive and the parameter page as {REF_NAME}", file=sys.stderr)


class SafeMode(unittest.TestCase):
    def test_back_held_on_an_installs_first_start(self):
        """Safe mode is found in the main loop, long after keepset has run: the settings are kept as on any
        such start, and the start is safe mode like an ordinary start of step 5b with Back held - stock
        menus, stock drawing, and Screen memory = Strips taken back for good."""
        S.need(NEW, REF)
        disk, saved = drive("strips")
        k = Start(NEW, disk, flag=True, hold=(8,))
        o = Start(REF, disk, hold=(8,))
        self.assertEqual(k.start_seq, KEEP)
        self.assertEqual((k.m.rd32(S_BLOCK), o.m.rd32(S_BLOCK)), (MAGIC_SAFE, MAGIC_SAFE))
        self.assertEqual((k.m.rd8(MENUS), o.m.rd8(MENUS)), (0, 0))                    # the switch was 2 in the file
        self.assertEqual(k.param(), (model_crc(k.m), 0, 0))
        self.assertEqual(k.settings()[:0x1EE], saved[:0x1EE])
        self.assertEqual(bytes(k.m.disk), disk)
        reply = k.m.scpi(":DECode?")
        self.assertTrue(reply.startswith("# safe mode"), reply)
        o.m.scpi(":DECode?")
        self.assertEqual(k.m.scpi(":HORizontal:SCALe?"), "2e-04\n")
        o.m.scpi(":HORizontal:SCALe?")
        same_state(self, k, o, f"safe mode on an install's first start against safe mode on an ordinary start of {REF_NAME}",
                   ram_expected=[(0x2000067C, 0x20000680, "pointer to the safe-mode line, a constant of the build")])
        keys_alike(self, k, o, [17, 1, 8, 9, 8, 5, 1, 5, 5, 6, 16], "safe mode after the kept start")
        for s in (k, o):
            s.m.wait_ms(8000)
        self.assertFalse(fuzz5.owns(k.m) or fuzz5.owns(o.m))
        self.assertEqual(k.m.rd32(S_BLOCK), MAGIC_SAFE)


class FuzzSmoke(unittest.TestCase):
    def test_a_short_fuzz_run_each_way(self):
        import fuzz7
        S.need(NEW, REF)
        for strips in (False, True):
            lines = []
            c = fuzz7.run(NEW, REF, seed=79, steps=15, strips=strips, say=lines.append)
            self.assertEqual(c["bad"], 0, "\n".join(lines))
            self.assertEqual(c["ram_ranges"], {}, lines)
            self.assertGreater(c["pictures"], 100)


if __name__ == "__main__":
    unittest.main()
