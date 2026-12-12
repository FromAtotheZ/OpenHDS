"""Firmware images and the stock-program addresses the emulator relies on. PC only.

    load_image(path)   application image out of a `Scope.upp` package or a raw `.bin`
    Image              the bytes plus what the emulator needs to know about them
    Target             the addresses of one stock program; `image.target` is the image's own table
    TARGETS            A05 (V2.5.1 = V4.7.1 = V8.8.2) and A08 (HDS2102S_LS V4.10.0)

The module-level names are the addresses of the stock firmware V2.5.1 (HDS2202S_LS, program "A05"),
linked at 0x0800C800, as documented in analysis/NOTES.md, analysis/device/*.md and fw/fw_api.h. Our
patch only changes the sites listed in tools/check_package.py, so the same addresses hold for every
patched build. They stay what they are; code that must follow the image (Machine) reads the same
names from `image.target`, which `Image.check()` chooses: it tells A05 and A08 apart, stock or patched
(tools/build_patch.py --target a08), by the main loop's first call and the SysTick vector, and refuses
anything else.
The A08 values were found by searching each A05 routine in the A08 image with calls and literal
words masked and reading the literals of the matched routine (see `A08` below for the two guesses).
"""
import hashlib
import os
import re
import struct
import zlib

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
STOCK_IMAGE = os.path.join(ROOT, "extracted", "mcu_app.bin")
# This unit's internal flash, read out after the V2.5.1 install: the pages at 0x0807D000 hold the
# parameter block and the factory block (model string "HDS2202S_LS", serial number, calibration).
FLASH_BACKUP = os.path.join(ROOT, "backups", "mcu_after_v2.5.1", "flash.bin")
DEVICE_INFO = os.path.join(ROOT, "backups", "mcu_after_v2.5.1", "device_info.bin")      # 0x1FFFF7E0
OPTION_BYTES = os.path.join(ROOT, "backups", "mcu_after_v2.5.1", "option_bytes.bin")    # 0x1FFFF800

# ---- memory map ------------------------------------------------------------------------------
FLASH_LO, FLASH_SIZE = 0x08000000, 0x80000
BASE = 0x0800C800                       # the application; the bootloader below it is not emulated
DATA_PAGES = 0x0807D000                 # parameter block, factory block: the firmware programs these
RAM_LO, RAM_SIZE = 0x20000000, 0x10000
PERIPH_LO, PERIPH_SIZE = 0x40000000, 0x100000
FPGA_LO, FPGA_SIZE = 0x60000000, 0x4000000      # register n at FPGA_LO + (n << 17)
EXMC_LO, EXMC_SIZE = 0xA0000000, 0x1000
SCS_LO, SCS_SIZE = 0xE0000000, 0x100000
INFO_LO, INFO_SIZE = 0x1FFFF000, 0x1000
EMU_LO, EMU_SIZE = 0x30000000, 0x1000   # a page of the emulator's own (trap, tick loop)

# ---- stock firmware V2.5.1 -----------------------------------------------------------------------
APP_LEN = 458684                               # the stock application
SLOT_LEN = 0x70800                             # its flash slot: a patched application may fill it (step 5a on)
MAIN = 0x0803D498
MAIN_LOOP = 0x0803D4DE                  # first instruction of the main loop (`bl` watchdog kick)
DELAY_MS = 0x080304D0                   # delay(ms): spins until the tick has counted DELAY_COUNTER down
DELAY_COUNTER = 0x20000080
FW_MS = 0x200003A8                      # free-running 1 ms tick, counted by the SysTick handler
FB, FB_SIZE = 0x20002BD2, 38400         # 4 bpp UI layer, 320 x 240, high nibble = even x
FLUSH = 0x0803CC5C                      # flush(buffer): FPGA reg 2 = 1, 19200 halfwords to reg 1, reg 2 = 0
FLUSH_LEN = 56                          # the routine and its two literals, known by their SHA-256
FLUSH_SHA256 = "c8a611302d80928c63cdbcff29f03d94a3905b0c8b19edcbb44a7e1264bf4404"
FPGA_WRITE = 0x0801561A                 # fpga_write(reg, value), called by flush() for register 2
FPGA_WRITE_CODE = bytes.fromhex("10b542044ff0c043995210bd")
STACK_LO, STACK_TOP = 0x2000F9E8, 0x2000FDE8    # the stock stack: 1024 bytes below the initial stack pointer
SETTINGS = 0x20001C60                   # settings structure; byte 0 = device mode (0 scope, 1 generator?, 2 DMM)
# SPI0 flash driver (the 8 MB drive "1:"), analysis/device/storage_and_calibration.md 1.1
DISK_READ, DISK_WRITE, DISK_ERASE4K = 0x08041A28, 0x08041A78, 0x08041C50
DISK_JEDEC, DISK_WAIT, DISK_WREN = 0x08041C00, 0x08041CC8, 0x08041CFC
CFG_FLASH_READ = 0x08041984             # SPI1 (FPGA configuration flash) read(buf, addr, len16)
# USB (analysis/device/scpi.md 1.1, fw/fw_api.h)
USB_CLASS_DATA = 0x080301E4             # class data callback (dev, dir, ep): 0, 1 = a packet has arrived on EP1 OUT
USB_EP_SEND = 0x080437DC                # usbd_ep_send(dev, ep, buf, len)
USB_RX_BUF = 0x2000E881                 # where the class driver receives an OUT packet
USB_DEV = 0x20000014                    # pointer to the device structure
USB_TX_BUSY = 0x2000061C                # 2 while an IN packet is on its way
USB_RX_COUNT_OFF = 0x5C + 0x14          # device structure: bytes received on EP1 OUT (FUN_08044082)
SCPI_QUEUE, SCPI_SLOTS, SCPI_SLOT_SIZE, SCPI_READY_OFF = 0x20000834, 10, 44, 0x28
# The battery task (FUN_080401D8, called twice per pass: by the power-key task and by the battery icon)
# is also where the firmware decides whether a USB host is there: every USB interrupt stores a random
# number, and the task takes the host for gone when it finds the same number twice and it has run
# down to 0. On the scope a start-of-frame interrupt comes every millisecond, so the number is new at
# every call.
USB_HOST_CHECK = 0x080401D8
# keys (analysis/device/mcu_peripherals.md 5)
KEY_RAW = 0x200000C8                    # the matrix as the SysTick scan last read it, 0x3FF = nothing down
KEY_LATCH = 0x2000050A                  # the key the scan sees down
KEY_REMOTE = 0x20000500                 # a key left by :PRACTISE:KEYSET / :DECode KEY
MENU_TIMER = 0x20000398
STOPPED = 0x20000158                    # copy of FPGA register 0x3E
# our patch
PATCH_SITE_TASK = 0x0803D52A            # main's `bl FUN_08016048`, replaced by `bl decode_task`
PATCH_SITE_TASK_STOCK = bytes.fromhex("d8f78dfd")
DECODE_NODE_NAME = 0x0801E1AC           # SCPI node name: "SECurity" in stock, "DECode" with the patch
PATCH_STATE = 0x2000FDE8                # the patch's state block S (above the stock stack); word 0 = magic
PATCH_MAGIC_PREFIX = 0xDEC0DE00         # 0xDEC0DE09 in the builds of 2026-12; the low byte counts layouts



class Target:
    """The addresses of one stock program. Same names as this module's A05 constants."""

    def __init__(self, name, version, **values):
        self.name, self.version = name, version
        self.__dict__.update(values)

    def __repr__(self):
        return f"<Target {self.name} ({self.version})>"


_TARGET_FIELDS = (
    "APP_LEN", "MAIN", "MAIN_LOOP", "DELAY_MS", "DELAY_COUNTER", "FW_MS", "FB", "FLUSH", "FLUSH_SHA256",
    "FPGA_WRITE", "STACK_LO", "STACK_TOP", "SETTINGS", "DISK_READ", "DISK_WRITE", "DISK_ERASE4K", "DISK_JEDEC",
    "DISK_WAIT", "DISK_WREN", "CFG_FLASH_READ", "USB_CLASS_DATA", "USB_EP_SEND", "USB_RX_BUF", "USB_DEV",
    "USB_TX_BUSY", "USB_RX_COUNT_OFF", "SCPI_QUEUE", "SCPI_SLOTS", "SCPI_SLOT_SIZE", "SCPI_READY_OFF",
    "USB_HOST_CHECK", "KEY_RAW", "KEY_LATCH", "KEY_REMOTE", "MENU_TIMER", "STOPPED", "PATCH_SITE_TASK",
    "PATCH_SITE_TASK_STOCK", "DECODE_NODE_NAME", "PATCH_STATE")
A05 = Target(
    "A05", "V2.5.1 = V4.7.1 = V8.8.2", **{k: globals()[k] for k in _TARGET_FIELDS},
    MAIN_LOOP_CODE=bytes.fromhex("fbf7f5ff"),   # `bl 0x080394CC` (watchdog kick) at MAIN_LOOP
    SYSTICK=0x0801FFBA,                         # the SysTick handler (vector 15)
    FLUSH_REG_BYTE=0x08047EC9,                  # flush() takes its register number (2) from this constant
    USB_MODE_OFF=0x165,                         # settings byte: 1 = USB is the command device, 0 = drive
    SYMBOLS=True,                               # analysis/functions.tsv names this program's functions
    # where our patch puts its code (fw/link.ld), for the fault report
    PATCH_REGIONS=((0x0804A498, 0x0804D7A0), (0x0804E404, 0x08050B60), (0x080627D0, 0x08063FA8),
                   (0x08064EF4, 0x0806EB34)))
# HDS2102S_LS V4.10.0 (external/all_versions_unpacked/app_A08.bin, from owon_firmwares/Scope.upp). How each
# value was verified is in analysis/emu_a08/README.md. Guesses: STACK_LO (the stack taken as 1024 bytes
# again). PATCH_STATE: where a build of the patch for A08 keeps its state block (the start of RAM2, in the stock
# .bss: in the stock program that is the SCPI tree, whose first word is never the patch's magic).
A08 = Target(
    "A08", "HDS2102S_LS V4.10.0",
    APP_LEN=459656,
    MAIN=0x0803D688, MAIN_LOOP=0x0803D6CE, MAIN_LOOP_CODE=bytes.fromhex("fcf73df9"),     # `bl 0x0803994C`
    SYSTICK=0x08020302,
    DELAY_MS=0x08030728, DELAY_COUNTER=0x20000080, FW_MS=0x200003B8,
    FB=0x20002CA2,
    FLUSH=0x0803CE4C, FLUSH_SHA256="9ccec09fc51d17bce2bdf87d85466693f6c7aa05eccaa91e5c01f2c789f59ca7",
    FPGA_WRITE=0x080156BE, FLUSH_REG_BYTE=0x0804807D,
    STACK_LO=0x2000FAD0, STACK_TOP=0x2000FED0,
    SETTINGS=0x20001D18, USB_MODE_OFF=0x161,
    DISK_READ=0x08041E6C, DISK_WRITE=0x08041EBC, DISK_ERASE4K=0x08042094,
    DISK_JEDEC=0x08042044, DISK_WAIT=0x0804210C, DISK_WREN=0x08042140,
    CFG_FLASH_READ=0x08041DC8,
    USB_CLASS_DATA=0x0803043C, USB_EP_SEND=0x08043C80, USB_RX_BUF=0x2000E951, USB_DEV=0x20000014,
    USB_TX_BUSY=0x20000634, USB_RX_COUNT_OFF=0x5C + 0x14,
    SCPI_QUEUE=0x20000868, SCPI_SLOTS=10, SCPI_SLOT_SIZE=44, SCPI_READY_OFF=0x28,
    USB_HOST_CHECK=0x080404A0,
    KEY_RAW=0x200000C8, KEY_LATCH=0x2000051E, KEY_REMOTE=0x20000514, MENU_TIMER=0x200003A8, STOPPED=0x20000150,
    PATCH_SITE_TASK=0x0803D71A, PATCH_SITE_TASK_STOCK=bytes.fromhex("d8f7e7fc"),         # `bl 0x080160EC`
    DECODE_NODE_NAME=0x0801E4B0, PATCH_STATE=0x20000DA0,      # (S at the start of RAM2: build_patch.py TARGET_OPTIONS a08)
    SYMBOLS=False,
    # where a patch built for this program (tools/build_patch.py --target a08) puts its code: tools/targets/a08.py REGIONS
    PATCH_REGIONS=((0x0804A694, 0x0804D99C), (0x0804E600, 0x08050D5C), (0x08062AD4, 0x080642AC),
                   (0x080651F8, 0x0806EE38)))
TARGETS = (A05, A08)

KEY_NAMES = {1: "F1", 2: "F2", 3: "F3", 4: "F4", 5: "Mode", 6: "CH", 7: "Hori", 8: "Back", 9: "System",
             10: "Save", 11: "Up", 12: "Down", 13: "Left", 14: "Right", 15: "Measure", 16: "Auto",
             17: "Trigger", 18: "Run/Stop", 19: "Left+Right", 20: "Up+Down"}

UPP_KEY = bytes.fromhex("949490a191899192")      # tools/upp_tool.py: encoded[i] = plain[i] + KEY[i % 8]


def read_file(path):
    with open(path, "rb") as f:
        return f.read()


class ImageError(Exception):
    pass


class Image:
    def __init__(self, data, source=""):
        self.data = bytes(data)
        self.source = source
        self.sha256 = hashlib.sha256(self.data).hexdigest()
        self.crc32 = zlib.crc32(self.data)
        self.target = A05               # the stock program underneath; check() sets it
        self.package_version = None     # the version text of the `.upp` it came from (load_image)

    def word(self, addr):
        return struct.unpack_from("<I", self.data, addr - BASE)[0]

    def bytes_at(self, addr, n):
        return self.data[addr - BASE:addr - BASE + n]

    def vector(self, n):
        """Handler address of exception number n (15 = SysTick, 16 + irq = an interrupt), bit 0 cleared."""
        return self.word(BASE + 4 * n) & ~1

    @property
    def patched(self):
        """True if main's per-pass call has been redirected (every build of our patch does that)."""
        return self.bytes_at(self.target.PATCH_SITE_TASK, 4) != self.target.PATCH_SITE_TASK_STOCK

    @property
    def has_decode_node(self):
        """True if the SCPI tree has our `:DECode` node (so `:DECode KEY n` exists)."""
        return self.bytes_at(self.target.DECODE_NODE_NAME, 7) == b"DECode\0"

    @property
    def stock_flush(self):
        """True if flush() and the fpga_write() it calls are the stock routines byte for byte (then the
        effect of a flush may be applied at once instead of emulating its 19200 bus writes)."""
        t = self.target
        return (hashlib.sha256(self.bytes_at(t.FLUSH, FLUSH_LEN)).hexdigest() == t.FLUSH_SHA256 and
                self.bytes_at(t.FPGA_WRITE, len(FPGA_WRITE_CODE)) == FPGA_WRITE_CODE and
                self.bytes_at(t.FLUSH_REG_BYTE, 1) == b"\x02")

    def build_id(self):
        """The patch's build number (the digits after the first ` build=` that has some: the report's, or since
        step 47 the capability line's `# caps build=<N> model=...`), or None."""
        m = re.search(rb" build=(\d{1,12})(?!\d)", self.data)
        return m.group(1).decode("ascii") if m else None

    def check(self):
        """Raise ImageError unless this is a program the emulator knows: firmware V2.5.1 (A05) or V4.10.0
        (A08), stock or patched. Sets `target` to that program's address table."""
        if not APP_LEN <= len(self.data) <= SLOT_LEN or len(self.data) % 4:
            raise ImageError(f"{self.source}: {len(self.data)} bytes, V2.5.1 has {APP_LEN} (patched: up to {SLOT_LEN})")
        sp, reset = struct.unpack_from("<II", self.data, 0)
        if not RAM_LO < sp <= RAM_LO + RAM_SIZE or not BASE < reset < BASE + APP_LEN:
            raise ImageError(f"{self.source}: no vector table (sp {sp:#x}, reset {reset:#x})")
        # the main loop: bl kick; bl power; bl key_task; bl dmm_task; movs r0,#1; bl display_task
        for t in TARGETS:
            if (len(self.data) >= t.APP_LEN and self.bytes_at(t.MAIN_LOOP, 4) == t.MAIN_LOOP_CODE and
                    self.vector(15) == t.SYSTICK):
                self.target = t
                return
        raise ImageError(f"{self.source}: not firmware V2.5.1 (main loop / SysTick handler not where expected), "
                         f"nor stock V4.10.0")


def decode_upp(data):
    return bytes((b - UPP_KEY[i % 8]) & 0xFF for i, b in enumerate(data))


def load_image(path):
    """The application image of a `.upp` package (checked: file CRC, slot CRC) or a raw image file."""
    raw = read_file(path)
    if len(raw) in (SLOT_LEN, *(t.APP_LEN for t in TARGETS)):
        img = Image(raw, path)
    else:
        plain = decode_upp(raw)
        if len(plain) < 0xC8 or zlib.crc32(plain[4:]) != struct.unpack_from("<I", plain, 0)[0] or \
                plain[0x14:0x1F] != b"UpgradePack":
            raise ImageError(f"{path}: neither a {APP_LEN}-byte application image nor an UpgradePack")
        typ, off, size, crc = struct.unpack_from("<IIII", plain, 0x60)      # slot 1: MCU application
        seg = plain[off:off + size]
        if typ != 1 or zlib.crc32(seg) != crc:
            raise ImageError(f"{path}: the application slot is empty or fails its CRC")
        img = Image(seg, path)
        # header +4: the text the bootloader copies into the factory block (+0x14) when it installs the package
        img.package_version = plain[4:20].split(b"\0", 1)[0].decode("ascii", "replace") or None
    img.check()
    return img
