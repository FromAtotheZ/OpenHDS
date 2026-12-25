"""Firmware images and the stock-program addresses the emulator relies on. PC only.

    load_image(path)   application image out of a `Scope.upp` package or a raw `.bin`
    Image              the bytes plus what the emulator needs to know about them
    Target             the addresses of one stock program; `image.target` is the image's own table
    Board              the memory map of one board generation; `target.BOARD` is the program's
    TARGETS            A05 (V2.5.1 = V4.7.1 = V8.8.2), A08 (HDS2102S_LS V4.10.0), C06 (HDS2202SE_LSc V6.1.0),
                       C11 (HDS242S_1 V11.0.0)

The module-level names are the addresses of the stock firmware V2.5.1 (HDS2202S_LS, program "A05"),
linked at 0x0800C800, as documented in analysis/NOTES.md, analysis/device/*.md and fw/fw_api.h. Our
patch only changes the sites listed in tools/check_package.py, so the same addresses hold for every
patched build. They stay what they are; code that must follow the image (Machine) reads the same
names from `image.target`, which `Image.check()` chooses: it tells A05, A08 and C06 apart, stock or patched
(tools/build_patch.py --target a08), by the main loop's first call and the SysTick vector, and refuses
anything else.
The A08 values were found by searching each A05 routine in the A08 image with calls and literal
words masked and reading the literals of the matched routine (see `A08` below for the two guesses).
The C06 values (2026-12-14) were found from A08's by the instruction pairing of
analysis/firmware_compare/scripts/v6_lib.py and read in the disassembly: analysis/firmware_compare/c06_tools_port.md.
C06 runs on the other board generation (1 MB flash, 96 KB RAM, program at 0x0800D000: `NEW_BOARD`), whose
parameter page and factory block are made up here (`made_up_flash`): no such unit has been read out.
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


class Board:
    """The memory map one board generation gives its program: the MCU's flash and RAM, where the bootloader puts the
    program (BASE .. SLOT_END), the pages the program itself programs (DATA_PAGES to the end of the flash: the
    parameter page PARAM_PAGE and the factory block FACTORY), the flash's page sizes, and where the emulator takes the
    rest of the flash from (FLASH_BACKUP, a read-out of a unit; None: made up by `made_up_flash`)."""

    def __init__(self, name, **values):
        self.name = name
        self.__dict__.update(values)

    @property
    def SLOT_LEN(self):
        return self.SLOT_END - self.BASE

    def page_size(self, addr):
        """The flash page that holds addr: 2 KB, or BANK1_PAGE above BANK1 (the GD32F30x's second bank on a 1 MB part)."""
        return self.BANK1_PAGE if self.BANK1 is not None and addr >= self.BANK1 else 0x800

    def __repr__(self):
        return f"<Board {self.name}>"


# The board of A05 and A08 (HDS2202S, HDS2102S ...): these are the module's names above, unchanged.
OLD_BOARD = Board(
    "512 KB flash / 64 KB RAM, program at 0x0800C800",
    FLASH_SIZE=FLASH_SIZE, RAM_SIZE=RAM_SIZE, BASE=BASE, SLOT_END=BASE + SLOT_LEN, DATA_PAGES=DATA_PAGES,
    PARAM_PAGE=DATA_PAGES, FACTORY=DATA_PAGES + 0x800, BANK1=None, BANK1_PAGE=None,
    FLASH_BACKUP=FLASH_BACKUP, DEVICE_INFO=DEVICE_INFO, OPTION_BYTES=OPTION_BYTES)
# The board of OWON's V6.1.0 for the HDS2202SE_LSc and of V11.0.0 (HDS242S_1): 1 MB flash, 96 KB RAM
# (analysis/firmware_compare/v6_hds200_v6.1.0.md, v11_hds242s_full_dump.md). Program at 0x0800D000, the bootloader's
# slot to 0x080ED000 (V11's bootloader; the HDS320S's has not been seen), parameter page 0x080FC000, factory block
# 0x080FD000 (both named by V6's own code: 0x080452AC, 0x0801DF60). Above 0x08080000 the flash is the GD32F30x's
# bank 1 with 4 KB pages: V6's range erase 0x0803CFEC steps 0x1000, its page erase 0x0803D098 uses the bank-1
# registers (FMC +0x50 / +0x54) above 0x0807FFFF when the flash-size word 0x1FFFF7E0 says more than 512 KB.
# No unit of this board has been read out for this project (the V11 dump is a user's and is not used here), so
# its parameter page, factory block, device-information words and option bytes are made up (`made_up_flash`).
NEW_BOARD = Board(
    "1 MB flash / 96 KB RAM, program at 0x0800D000",
    FLASH_SIZE=0x100000, RAM_SIZE=0x18000, BASE=0x0800D000, SLOT_END=0x080ED000, DATA_PAGES=0x080FC000,
    PARAM_PAGE=0x080FC000, FACTORY=0x080FD000, BANK1=0x08080000, BANK1_PAGE=0x1000,
    FLASH_BACKUP=None, DEVICE_INFO=None, OPTION_BYTES=None)


class Target:
    """The addresses of one stock program. Same names as this module's A05 constants; BOARD is its memory map."""

    def __init__(self, name, version, **values):
        self.name, self.version = name, version
        self.BOARD = OLD_BOARD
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
                   (0x08064EF4, 0x0806EB34)),
    FACTORY_LEN=0x674, VERSION_TEXT="V2.5.1", MODEL_NAMES=("HDS2202S_LS", "HDS2202S"),
    BOOT_VECTORS=(0x2000FA68, 0x08000145))
# HDS2102S_LS V4.9.0 (external/a07_extracted/mcu_app.bin, from a verified MCU dump; between A05 and A08).
# 512 KB / 64 KB board (OLD_BOARD); every address paired from A05 and verified against the V4.9.0 image.
# PATCH_STATE: S at RAM2 0x20000D6C's first 8-byte boundary (0x20000D70; build_patch.py TARGET_OPTIONS a07).
A07 = Target(
    "A07", "HDS2102S_LS V4.9.0",
    APP_LEN=458836,
    MAIN=0x0803D414, MAIN_LOOP=0x0803D45A, MAIN_LOOP_CODE=bytes.fromhex("fbf7e1ff"),     # `bl 0x08039420` (watchdog kick)
    SYSTICK=0x0801FEE2,
    DELAY_MS=0x08030424, DELAY_COUNTER=0x20000080, FW_MS=0x200003A8,
    FB=0x20002C32,
    FLUSH=0x0803CBD8, FLUSH_SHA256="995208e7b79bc45b5628764b0fdd0d3c10e4cc935901745926ff7cdce4b8cd4e",
    FPGA_WRITE=0x080154D6, FLUSH_REG_BYTE=0x08047F59,
    STACK_LO=0x2000FA48, STACK_TOP=0x2000FE48,
    SETTINGS=0x20001CC0, USB_MODE_OFF=0x165,
    DISK_READ=0x08041AB8, DISK_WRITE=0x08041B08, DISK_ERASE4K=0x08041CE0,
    DISK_JEDEC=0x08041C90, DISK_WAIT=0x08041D58, DISK_WREN=0x08041D8C,
    CFG_FLASH_READ=0x08041A14,
    USB_CLASS_DATA=0x08030138, USB_EP_SEND=0x0804386C, USB_RX_BUF=0x2000E8E1, USB_DEV=0x20000014,
    USB_TX_BUSY=0x20000620, USB_RX_COUNT_OFF=0x5C + 0x14,
    SCPI_QUEUE=0x20000834, SCPI_SLOTS=10, SCPI_SLOT_SIZE=44, SCPI_READY_OFF=0x28,
    USB_HOST_CHECK=0x08040180,
    KEY_RAW=0x200000C8, KEY_LATCH=0x2000050E, KEY_REMOTE=0x20000504, MENU_TIMER=0x20000398, STOPPED=0x20000158,
    PATCH_SITE_TASK=0x0803D4A6, PATCH_SITE_TASK_STOCK=bytes.fromhex("d8f72dfd"),         # `bl 0x08015F04`
    DECODE_NODE_NAME=0x0801E09C, PATCH_STATE=0x20000D70,     # RAM2 0x20000D6C, S at its first 8-byte boundary
    SYMBOLS=False,
    PATCH_REGIONS=((0x0804A528, 0x0804D830), (0x0804E494, 0x08050BF0), (0x08062860, 0x08064038), (0x08064F84, 0x0806EBC4)),
    FACTORY_LEN=0x674, VERSION_TEXT="V4.9.0", MODEL_NAMES=("HDS2102S_LS", "HDS2102S"),
    BOOT_VECTORS=(0x2000FA68, 0x08000145))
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
# OWON's V6.1.0 for the HDS2202SE_LSc (owon_firmwares/Scope_HDS200_V6.1.0/Scope.upp: an app-only package, slot 4 holds
# this 643,712-byte program), linked at 0x0800D000 for the 1 MB / 96 KB board (NEW_BOARD). Each value: A08's paired
# by analysis/firmware_compare/scripts/c06_emu_addrs.py (v6_lib.Pairing('A08', 'V6'); output c06_emu/addr_pairing.txt)
# and read in the disassembly against A08's routine (how, per value: analysis/firmware_compare/c06_tools_port.md 2).
# By rule, not read: STACK_LO (the stack taken as 0x400 below the initial SP: the highest object the code names, a
# 16-byte sprintf buffer at 0x20017BB8, ends there). PATCH_STATE: the start of RAM2 (tools/targets/c06.py 0x20000E3C, where
# stock V6 has its SCPI node array), where the build for this program (tools/build_patch.py --target c06, 2026-12-14:
# analysis/firmware_compare/c06_port.md) puts its state block S: no object of that RAM2 needs an 8-byte boundary.
C06 = Target(
    "C06", "HDS2202SE_LSc V6.1.0 (1 MB / 96 KB board)",
    BOARD=NEW_BOARD,
    APP_LEN=643712,
    MAIN=0x08041978, MAIN_LOOP=0x080419C2, MAIN_LOOP_CODE=bytes.fromhex("fbf7edfe"),     # `bl 0x0803D7A0`
    SYSTICK=0x080222EA,
    DELAY_MS=0x080331D0, DELAY_COUNTER=0x20000068, FW_MS=0x200003A8,
    FB=0x20002D34,
    FLUSH=0x08041040, FLUSH_SHA256="90e7400080a1a13e1c0b3300e799ec521fb8630a842cb089d0c04db4309828f7",
    FPGA_WRITE=0x08016F7A, FLUSH_REG_BYTE=0x0804E069,
    STACK_LO=0x20017BC8, STACK_TOP=0x20017FC8,
    SETTINGS=0x20001D60, USB_MODE_OFF=0x169,
    DISK_READ=0x0804685C, DISK_WRITE=0x080468AC, DISK_ERASE4K=0x08046A84,
    DISK_JEDEC=0x08046A34, DISK_WAIT=0x08046AFC, DISK_WREN=0x08046B30,
    CFG_FLASH_READ=0x080467B8,
    USB_CLASS_DATA=0x08032EE0, USB_EP_SEND=0x08048724, USB_RX_BUF=0x2000E9E5, USB_DEV=0x20000014,
    USB_TX_BUSY=0x20000628, USB_RX_COUNT_OFF=0x5C + 0x14,
    SCPI_QUEUE=0x20000904, SCPI_SLOTS=10, SCPI_SLOT_SIZE=44, SCPI_READY_OFF=0x28,
    USB_HOST_CHECK=0x08044C80,
    KEY_RAW=0x200000B8, KEY_LATCH=0x20000512, KEY_REMOTE=0x20000508, MENU_TIMER=0x20000398, STOPPED=0x20000140,
    PATCH_SITE_TASK=0x08041A0E, PATCH_SITE_TASK_STOCK=bytes.fromhex("d5f7cbff"),         # `bl 0x080179A8`
    DECODE_NODE_NAME=0x080203A0, PATCH_STATE=0x20000E3C,     # RAM2 0x20000E3C: S is its first object (the c06 build)
    SYMBOLS=False,
    # tools/targets/c06.py REGIONS (where a build for this program puts code, for the fault report)
    PATCH_REGIONS=((0x08050668, 0x08053970), (0x080545D4, 0x08056D30), (0x08068AA8, 0x0806A280), (0x0806B1CC, 0x08074E0C),
                   (0x080A51F8, 0x080A8320), (0x080A8324, 0x080A8F28), (0x080A9804, 0x080A9E94), (0x080A9410, 0x080A95D8),
                   (0x0806AEF4, 0x0806AF4C), (0x080AA280, 0x080ED000)),
    # what made_up_flash() writes for this program (its factory block is 0x698 bytes: four `#0x698` in the image)
    FACTORY_LEN=0x698, VERSION_TEXT="V6.1.0", MODEL_NAMES=("HDS2202SE_LSc", "HDS320S"),
    # ASSUMED: the bootloader's vector words (SP, reset) at 0x08000000 as V11's bootloader has them (the C11 values: no
    # bootloader of this board's HDS320S has been read). The patch's restart (fw/reboot.c) jumps through them, and the
    # emulator ends the run where it lands, as for C11 (the rest of the bootloader's area stays erased here)
    BOOT_VECTORS=(0x2000FA68, 0x08000145))
# OWON's V11.0.0 for the HDS242S_1 (2026-12-14): the program of one owner's full MCU dump, cut out by
# analysis/firmware_compare/scripts/c11_extract.py into external/c11_extracted/mcu_app.bin (642,528 bytes, linked at
# 0x0800D000 for the 1 MB / 96 KB board: NEW_BOARD; tools/targets/c11.py). Each value: A08's paired by
# analysis/firmware_compare/scripts/c11_emu_addrs.py (c11_lib.P() = Pairing('A08', 'V11'); output
# analysis/firmware_compare/c11_emu/addr_pairing.txt), the hooked routines compared with A08's with every operand
# (c11_lib.same_code), and read in the disassembly (analysis/firmware_compare/c11_port.md 2). By rule, not read: STACK_LO
# (0x400 below the initial SP, as A05 / A08 / C06: the highest object the code names, the Wave Calc text 0x20017BE8, ends
# 16 bytes below it), PATCH_STATE (S at RAM2 0x20000E44's first 8-byte boundary: tools/build_patch.py TARGET_OPTIONS c11).
# The factory block is made up (made_up_flash): nothing of the dump's own block (serial, calibration) is used.
C11 = Target(
    "C11", "HDS242S_1 V11.0.0 (1 MB / 96 KB board)",
    BOARD=NEW_BOARD,
    APP_LEN=642528,
    MAIN=0x08041B60, MAIN_LOOP=0x08041BAA, MAIN_LOOP_CODE=bytes.fromhex("fbf795ff"),     # `bl 0x0803DAD8` (watchdog kick)
    SYSTICK=0x0802289E,
    DELAY_MS=0x08033744, DELAY_COUNTER=0x20000080, FW_MS=0x200003B8,
    FB=0x20002D62,
    FLUSH=0x08041228, FLUSH_SHA256="a4a39b85691669edfc3239ecb6baff4bba1d8f3bbe75efaff96efcd4a5ab8b09",
    FPGA_WRITE=0x08016F1E, FLUSH_REG_BYTE=0x0804DC75,
    STACK_LO=0x20017BF8, STACK_TOP=0x20017FF8,
    SETTINGS=0x20001DB8, USB_MODE_OFF=0x169,
    DISK_READ=0x080467DC, DISK_WRITE=0x0804682C, DISK_ERASE4K=0x08046A04,
    DISK_JEDEC=0x080469B4, DISK_WAIT=0x08046A7C, DISK_WREN=0x08046AB0,
    CFG_FLASH_READ=0x08046738,
    USB_CLASS_DATA=0x08033454, USB_EP_SEND=0x0804868C, USB_RX_BUF=0x2000EA11, USB_DEV=0x20000014,
    USB_TX_BUSY=0x20000634, USB_RX_COUNT_OFF=0x5C + 0x14,
    SCPI_QUEUE=0x2000090C, SCPI_SLOTS=10, SCPI_SLOT_SIZE=44, SCPI_READY_OFF=0x28,
    USB_HOST_CHECK=0x08044D50,
    KEY_RAW=0x200000C8, KEY_LATCH=0x2000051E, KEY_REMOTE=0x20000514, MENU_TIMER=0x200003A8, STOPPED=0x20000150,
    PATCH_SITE_TASK=0x08041BF6, PATCH_SITE_TASK_STOCK=bytes.fromhex("d5f7a9fe"),         # `bl 0x0801794C`
    DECODE_NODE_NAME=0x08020A4C, PATCH_STATE=0x20000E48,     # RAM2 0x20000E44, S at its first 8-byte boundary
    SYMBOLS=False,
    # tools/targets/c11.py REGIONS (where a build for this program puts code, for the fault report)
    PATCH_REGIONS=((0x08050364, 0x0805366C), (0x080542D0, 0x08056A2C), (0x080687A4, 0x08069F7C), (0x0806AEC8, 0x08074B08),
                   (0x080A4D44, 0x080A7E7C), (0x080A7E80, 0x080A8A84), (0x080A9360, 0x080A99F0), (0x080A8F7C, 0x080A9134),
                   (0x0806ABF0, 0x0806AC48), (0x080A9DE0, 0x080ED000), (0x0805C018, 0x0805FC34), (0x0805FE18, 0x080603B8),
                   (0x08060780, 0x0806095C), (0x08060B40, 0x080612C0), (0x080614A4, 0x080623AC), (0x08062590, 0x08064B20),
                   (0x08064D04, 0x08064EE0), (0x080652A8, 0x08065484), (0x08065668, 0x08065DE8), (0x08065FCC, 0x08066750),
                   (0x08066934, 0x08067294)),
    # what made_up_flash() writes for this program: its factory block is 0x678 bytes (four `mov.w #0x678`), the display
    # model "HDS242S" is inferred (the unit is sold as an HDS242S), and +0x85 / +0x86 = 1 show the stock FFT and Wave Calc
    # keys (settings +0x28D / +0x28E: 0x08018708, 0x08018808), as on the dumped unit (c11_fft.md 3)
    FACTORY_LEN=0x678, VERSION_TEXT="V11.0.0", MODEL_NAMES=("HDS242S_1", "HDS242S"), FACTORY_FLAGS=(0x85, 0x86),
    # the bootloader's vector words (SP, reset) at 0x08000000, as the dump's bootloader has them (OWON's code, not the
    # unit's data): the patch's restart (fw/reboot.c) jumps through them, and the emulator ends the run where it lands
    # (the bootloader itself is not emulated; the rest of its area stays erased here)
    BOOT_VECTORS=(0x2000FA68, 0x08000145))
# OWON's V7.1.1 for the HDS272S_1 (the old program generation: V3.0.1's program; from an owner's flash dump, external/o07_extracted):
# analysis/firmware_compare/scripts/o07_emu_addrs.py pairs A05's values. The factory block is made up: nothing of the dump's
# own (serial, calibration) is used. No remote key and no KEYSET there (KEY_REMOTE None); the FPGA register table is in RAM,
# filled at the start (FLUSH_REG_BYTE None).
O07 = Target(
    "O07", "HDS272S_1 V7.1.1 (old generation, 512 KB / 64 KB board)",
    BOARD=Board(OLD_BOARD.name, **{**{k: v for k, v in OLD_BOARD.__dict__.items() if k != "name"},
                                  "FLASH_BACKUP": None, "DEVICE_INFO": None, "OPTION_BYTES": None}),
    APP_LEN=432540,
    MAIN=0x08038A7C, MAIN_LOOP=0x08038AC2, MAIN_LOOP_CODE=bytes.fromhex("fcf707fb"),     # `bl 0x080350D4`
    SYSTICK=0x0801E4E6,
    DELAY_MS=0x0802CCA8, DELAY_COUNTER=0x20000080, FW_MS=0x200003D4,
    FB=0x20002DA2,
    FLUSH=0x080381C0, FLUSH_SHA256="3e491fc1f3e1c53c6ec625d921880c34fc9a7c4e9fdfb5c6ab7ba3a6810670f4",
    FPGA_WRITE=0x08014B1A, FLUSH_REG_BYTE=None,
    STACK_LO=0x2000FB48, STACK_TOP=0x2000FF48,
    SETTINGS=0x20001DA8, USB_MODE_OFF=0x131,
    DISK_READ=0x0803C650, DISK_WRITE=0x0803C6A0, DISK_ERASE4K=0x0803C878,
    DISK_JEDEC=0x0803C828, DISK_WAIT=0x0803C8F0, DISK_WREN=0x0803C924,
    CFG_FLASH_READ=0x0803C5AC,
    USB_CLASS_DATA=0x0802C9E0, USB_EP_SEND=0x0803DDD8, USB_RX_BUF=0x2000E9E4, USB_DEV=0x20000014,
    USB_TX_BUSY=0x20000660, USB_RX_COUNT_OFF=0x5C + 0x14,
    SCPI_QUEUE=0x20000880, SCPI_SLOTS=10, SCPI_SLOT_SIZE=48, SCPI_READY_OFF=0x2C,
    USB_HOST_CHECK=0x0803B320,
    KEY_RAW=0x200000C4, KEY_LATCH=0x2000055E, KEY_REMOTE=None, MENU_TIMER=0x200003C4, STOPPED=0x20000150,
    PATCH_SITE_TASK=0x08038B0E, PATCH_SITE_TASK_STOCK=bytes.fromhex("dcf7f9ff"),         # `bl 0x08015B04`
    DECODE_NODE_NAME=0x801ce9c, PATCH_STATE=0x20000E10,
    SYMBOLS=False, PATCH_REGIONS=(),
    FACTORY_LEN=0x72C, VERSION_TEXT="V7.1.1", MODEL_NAMES=("HDS272S_1", "HDS272S"), BOOT_VECTORS=(0x2000FA68, 0x08000145))
def _older():
    """The older programs of that generation (OWON's V1.5.1 .. V6.1.0 downloads): tools/targets/<name>.py EMU has what differs from O07."""
    import importlib.util
    out, folder = [], os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "targets")
    for f in sorted(os.listdir(folder)):
        if f.startswith("o") and f.endswith(".py") and f != "o07.py":
            spec = importlib.util.spec_from_file_location(f"_emu_target_{f[:-3]}", os.path.join(folder, f))
            m = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(m)
            out.append(Target(m.PROGRAM, f"{m.MODEL} {m.VERSION} (old generation, 512 KB / 64 KB board)",
                              **{**{k: v for k, v in O07.__dict__.items() if k not in ("name", "version")}, **m.EMU}))
    return tuple(out)


TARGETS = (A05, A07, A08, C06, C11, O07) + _older()

KEY_NAMES = {1: "F1", 2: "F2", 3: "F3", 4: "F4", 5: "Mode", 6: "CH", 7: "Hori", 8: "Back", 9: "System",
             10: "Save", 11: "Up", 12: "Down", 13: "Left", 14: "Right", 15: "Measure", 16: "Auto",
             17: "Trigger", 18: "Run/Stop", 19: "Left+Right", 20: "Up+Down"}

UPP_KEY = bytes.fromhex("949490a191899192")      # tools/upp_tool.py: encoded[i] = plain[i] + KEY[i % 8]


def read_file(path):
    with open(path, "rb") as f:
        return f.read()


def factory_text(text):
    """A text field of the factory block: up to 19 ASCII characters, zero-filled to 20 bytes."""
    raw = text.encode("ascii")
    assert len(raw) < 20, text
    return raw + bytes(20 - len(raw))


def made_up_flash(board, target):
    """The flash of a board no unit of which has been read out for this project (NEW_BOARD), as the program finds it
    after an install: erased, but for the parameter page and the factory block. Returns (the flash's bytes from
    FLASH_LO, {address: bytes} of the device-information words and the option bytes).

    Parameter page (the program reads and writes its first 12 bytes, V6 0x08044A0C / 0x080452AC; the bootloader the
    16th to 4th, analysis/device/bootloader.md 1.2): checksum word erased (the factory init writes it), word 1
    ("upgraded") 0 and word 2 (install request) 0 as on the HDS2202S after its first start, word 3 (serial hook)
    erased. With the emulated drive empty the start-up takes the factory-init path whatever word 1 says.

    Factory block (target.FACTORY_LEN bytes; the program copies it to RAM at the factory init, V6 0x0801DF18): what
    the program reads of it by A05's layout (analysis/device/storage_and_calibration.md 5.3), checked for V6 at the
    *IDN? routine (0x0801F8DC: version +0x14, serial +0x28, display model +0x50, vendor +0x64, alternate texts
    +0x79 / +0x133) and the start-up (0x08043B0C..: the display-init bytes +0x7C, +0x7D, +0x83, +0x84, the eight
    language bytes +0xC8). Values: the magic "HDS200 ", target.VERSION_TEXT, the serial "00000000", the model names
    target.MODEL_NAMES, "OWON", the flag bytes an HDS2202S has (+0x7B LS ADC alignment 1, +0x7C display init A 1,
    +0x7E generator flatness model 1, +0x8C 1), every language on, default language 1 (English), front-end "V2".
    Every calibration field is 0: the emulated front end does not use them, and nothing of a real unit's calibration
    is in here. target.FACTORY_FLAGS (if it has them): more flag bytes set to 1 (C11: +0x85 / +0x86, the stock FFT and
    Wave Calc keys). Machine(model=, version=, serial=) writes over the texts as it does on the old board.

    Device information (0x1FFFF7E0): the flash and RAM sizes in KB (the flash driver reads the first: bank 1 above
    512 KB), the rest erased. Option bytes (0x1FFFF800): A5 5A, no read protection, as the HDS2202S has them."""
    flash = bytearray(b"\xff" * board.FLASH_SIZE)
    page = board.PARAM_PAGE - FLASH_LO
    flash[page:page + 16] = struct.pack("<4I", 0xFFFFFFFF, 0, 0, 0xFFFFFFFF)
    blk = bytearray(target.FACTORY_LEN)
    for off, text in ((0x00, "HDS200 "), (0x14, target.VERSION_TEXT), (0x28, "00000000"), (0x3C, target.MODEL_NAMES[0]),
                      (0x50, target.MODEL_NAMES[1]), (0x64, "OWON"), (0x119, "V2")):
        blk[off:off + 20] = factory_text(text)
    for off in (0x7B, 0x7C, 0x7E, 0x8C, 0x118) + tuple(getattr(target, "FACTORY_FLAGS", ())):
        blk[off] = 1
    blk[0xC8:0xD0] = b"\x01" * 8
    at = board.FACTORY - FLASH_LO
    flash[at:at + len(blk)] = blk
    if getattr(target, "BOOT_VECTORS", None):        # (C11: the bootloader's SP and reset vector, so a restart lands in it)
        flash[0:8] = struct.pack("<II", *target.BOOT_VECTORS)
    info = {0x1FFFF7E0: struct.pack("<HH", board.FLASH_SIZE >> 10, board.RAM_SIZE >> 10) + b"\xff" * 28,
            0x1FFFF800: bytes.fromhex("a55a") + b"\xff" * 14}
    return flash, info


class ImageError(Exception):
    pass


class Image:
    def __init__(self, data, source=""):
        self.data = bytes(data)
        self.source = source
        self.sha256 = hashlib.sha256(self.data).hexdigest()
        self.crc32 = zlib.crc32(self.data)
        self.target = A05               # the stock program underneath; check() sets it
        self.base = BASE                # where it is linked: its target's BOARD.BASE (check() sets it)
        self.package_version = None     # the version text of the `.upp` it came from (load_image)

    def word(self, addr):
        return struct.unpack_from("<I", self.data, addr - self.base)[0]

    def bytes_at(self, addr, n):
        return self.data[addr - self.base:addr - self.base + n]

    def vector(self, n):
        """Handler address of exception number n (15 = SysTick, 16 + irq = an interrupt), bit 0 cleared."""
        return self.word(self.base + 4 * n) & ~1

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
                (t.FLUSH_REG_BYTE is None or self.bytes_at(t.FLUSH_REG_BYTE, 1) == b"\x02"))

    def build_id(self):
        """The patch's build number (the digits after the first ` build=` that has some: the report's, or since
        step 47 the capability line's `# caps build=<N> model=...`), or None."""
        m = re.search(rb" build=(\d{1,12})(?!\d)", self.data)
        return m.group(1).decode("ascii") if m else None

    def check(self):
        """Raise ImageError unless this is a program the emulator knows: firmware V2.5.1 (A05) or V4.10.0
        (A08) on the 512 KB board, or V6.1.0 (C06) on the 1 MB board, stock or patched. Sets `target` to that
        program's address table and `base` to where its board's bootloader puts it."""
        n = len(self.data)
        for t in TARGETS:                       # (A05 and A08 first, as before there was a second board)
            b = t.BOARD
            if not t.APP_LEN <= n <= b.SLOT_LEN or n % 4:
                continue
            sp, reset = struct.unpack_from("<II", self.data, 0)
            if not RAM_LO < sp <= RAM_LO + b.RAM_SIZE or not b.BASE < reset < b.BASE + t.APP_LEN:
                continue
            self.base = b.BASE
            # the main loop: bl kick; bl power; bl key_task; bl dmm_task; movs r0,#1; bl display_task
            if self.bytes_at(t.MAIN_LOOP, 4) == t.MAIN_LOOP_CODE and self.vector(15) == t.SYSTICK:
                self.target = t
                return
        self.base = BASE
        # nothing matched: the reasons as the 512 KB board's check gave them, then the other board's
        if not (APP_LEN <= n <= SLOT_LEN or min(C06.APP_LEN, C11.APP_LEN) <= n <= NEW_BOARD.SLOT_LEN) or n % 4:
            raise ImageError(f"{self.source}: {n} bytes, V2.5.1 has {APP_LEN} (patched: up to {SLOT_LEN}), "
                             f"V6.1.0 {C06.APP_LEN}, V11.0.0 {C11.APP_LEN} (patched: up to {NEW_BOARD.SLOT_LEN})")
        sp, reset = struct.unpack_from("<II", self.data, 0)
        if not any(RAM_LO < sp <= RAM_LO + t.BOARD.RAM_SIZE and t.BOARD.BASE < reset < t.BOARD.BASE + t.APP_LEN
                   for t in TARGETS):
            raise ImageError(f"{self.source}: no vector table (sp {sp:#x}, reset {reset:#x})")
        raise ImageError(f"{self.source}: not firmware V2.5.1 (main loop / SysTick handler not where expected), "
                         f"nor stock V4.10.0, V6.1.0 or V11.0.0")


def decode_upp(data):
    return bytes((b - UPP_KEY[i % 8]) & 0xFF for i, b in enumerate(data))


def load_image(path):
    """The application image of a `.upp` package (checked: file CRC, slot CRC) or a raw image file."""
    raw = read_file(path)
    if len(raw) in (SLOT_LEN, NEW_BOARD.SLOT_LEN, *(t.APP_LEN for t in TARGETS)):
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
