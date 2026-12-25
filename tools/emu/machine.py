"""The emulated scope: a Cortex-M4 (Unicorn) running the application image from its reset vector, with
the hardware stubs of hardware.py. PC only: nothing here talks to the real scope.

    m = Machine("fw/build/step2b/Scope.upp")    boot (or load the booted state from the cache)
    m.key(17)                                   a panel key, through the firmware's own key scan
    m.inject_key(17)                            a remote key (`:DECode KEY n` / `:PRACTISE:KEYSET n`)
    m.scpi(":DECode THEme 1")                   a command line through the USB class driver; returns the reply
    m.wait_ms(500)                              let the main loop run for that much firmware time
    pic = m.screenshot()                        the UI layer the firmware last pushed to the FPGA
    pic.indices, pic.rgb, pic.save("shot.png")

Time. Firmware time is the 1 ms tick at 0x200003A8, counted by the firmware's SysTick handler. The
emulator does not count CPU cycles. It runs that handler
  - `pass_ms` times after every pass of the main loop (default 30; a real pass takes 25-45 ms),
  - n times when the firmware calls delay(n) (the stock busy wait on the tick),
so firmware time moves as fast as the host can run the main loop, and every countdown the handler
keeps (menu time, popups, key pacing, the key matrix scan every 20 ms) sees every millisecond. Inside
a pass the tick stands still unless delay() is called. Code that waits for the tick in a loop of its
own gets ticks too, but only after a pause of host time (see Machine._run).
"""
import collections
import os
import pickle
import struct
import sys
import threading
import time
import weakref
import zlib

from unicorn import (Uc, UcError, UC_ARCH_ARM, UC_MODE_THUMB, UC_MODE_MCLASS, UC_PROT_READ, UC_PROT_WRITE,
                     UC_PROT_EXEC, UC_HOOK_CODE, UC_HOOK_BLOCK, UC_HOOK_MEM_UNMAPPED, UC_HOOK_MEM_PROT,
                     UC_MEM_WRITE_UNMAPPED, UC_MEM_FETCH_UNMAPPED, UC_MEM_WRITE_PROT, UC_MEM_FETCH_PROT)
from unicorn import arm_const as A

from . import firmware as F
from . import hardware as H
from .picture import Picture

CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".cache")
CACHE_FORMAT = 3
BOOT_MS = 12000                         # the patch sets itself up 10 s after the start (decode_task)
TRAP = F.EMU_LO                         # `b .`: where emulated calls and interrupt handlers return to
TICK_LOOP = F.EMU_LO + 0x10             # blx r5; subs r4, #1; bne; b .
TICK_DONE = F.EMU_LO + 0x16
SLOW_INSNS = 4000                       # instructions per millisecond while a busy wait is being fed ticks
GUARD_SECONDS = 15.0                    # host time one stretch of emulation may take before that starts

_REGS = ([A.UC_ARM_REG_R0 + n for n in range(13)] +
         [A.UC_ARM_REG_SP, A.UC_ARM_REG_LR, A.UC_ARM_REG_PC, A.UC_ARM_REG_XPSR, A.UC_ARM_REG_CONTROL,
          A.UC_ARM_REG_PRIMASK, A.UC_ARM_REG_BASEPRI, A.UC_ARM_REG_FAULTMASK, A.UC_ARM_REG_FPSCR] +
         [A.UC_ARM_REG_D0 + n for n in range(16)])


class FirmwareFault(Exception):
    """The firmware did something a real scope would not survive (or would restart from).
    kind: 'fault' (bad jump / access / instruction: a HardFault on the scope), 'handler' (reached an
    exception handler), 'watchdog' (not reloaded in time: also how a loop that never ends shows),
    'reset' (asked for a system reset), 'bootloader' (jumped into it), 'power-off' (released the
    power latch). `report` is the text for the user: what, where, registers, the calls on the stack."""

    def __init__(self, kind, text, pc=0, report=""):
        super().__init__(f"{text} (pc={pc:#010x})")
        self.kind, self.text, self.pc, self.report = kind, text, pc, report

    def __str__(self):
        return self.report or super().__str__()


_guarded = weakref.WeakSet()
_guard_thread = None


def _guard(machine):
    """Host-time guard: one background thread stops any machine whose current stretch of emulation
    has run past its deadline (Unicorn's own timeout would start a thread for every stretch)."""
    global _guard_thread
    _guarded.add(machine)
    if _guard_thread is None or not _guard_thread.is_alive():
        def watch():
            while True:
                time.sleep(0.25)
                now = time.time()
                for m in list(_guarded):
                    if m._deadline and now > m._deadline:
                        m._deadline = 0
                        m._timed_out = True
                        m.uc.emu_stop()
        _guard_thread = threading.Thread(target=watch, daemon=True, name="emu-guard")
        _guard_thread.start()


def _model_hash():
    """A hash of the emulator's sources: a cached boot is only as good as the model that made it."""
    h = zlib.crc32(b"")
    here = os.path.dirname(os.path.abspath(__file__))
    for name in ("firmware.py", "hardware.py", "machine.py"):
        h = zlib.crc32(F.read_file(os.path.join(here, name)).replace(b"\r\n", b"\n"), h)
    return h


class Machine:
    def __init__(self, package, *, boot=True, boot_ms=BOOT_MS, cache=True, pass_ms=30, fast_flush=True,
                 trace=False, log=None, guard_seconds=GUARD_SECONDS, model=None, version=None,
                 serial=None):
        """package: a Scope.upp, a raw application image, or a firmware.Image.
        boot=False leaves the machine at the reset vector (call boot() yourself).
        cache=False always boots from reset. fast_flush=False emulates every bus write of a picture
        push (slower; the result is the same as long as flush() is the stock routine).
        trace=True records every call (slow), for the report of a fault.
        guard_seconds: host time after which code that neither ends its pass nor calls delay() is
        taken for a wait on the tick and given ticks (see _run).
        model: (internal model, display model), e.g. ("HDS2202SE_LS", "HDS3202S"): written into the
        factory block in place of this unit's ("HDS2202S_LS", "HDS2202S"). The stock firmware decides every
        model variant from the internal one (analysis/device/storage_and_calibration.md, factory block +03C);
        the block has no checksum. Only the program's choices follow: the emulated hardware stays this unit's.
        version: the firmware version text of the factory block (+0x14; `*IDN?` and About show it). The
        bootloader writes it there from the package header when it installs an update, so the block of
        the flash backup says "V2.5.1" whatever program runs; version="V4.10.0" is what a scope with
        OWON's V4.10.0 package installed holds (`image.package_version` for an image loaded from a .upp).
        serial: a serial number text for the factory block (+0x28) in place of this unit's, for pictures
        and replies that are shown to others (`*IDN?`, the About box)."""
        self.image = package if isinstance(package, F.Image) else F.load_image(package)
        T = self.t = self.image.target  # the addresses of the stock program this image is (firmware.Target)
        B = self.board = T.BOARD        # its memory map (firmware.Board): the 512 KB board, or the 1 MB one of C06
        self.log = log if log is not None else sys.stderr
        self.pass_ms = pass_ms
        self.trace = trace
        self.guard_seconds = guard_seconds * (25 if trace else 1)
        self._bad_access = None
        self.ms = 0                     # ticks given so far (= FW_MS, which starts at 0)
        self.passes = 0                 # main-loop passes completed
        self.usb_in = bytearray()       # everything the firmware has sent on EP1 IN
        self.usb_connected = True       # a host that sends start-of-frame packets
        self.notes = []                 # things worth telling the user (slow stretches, missing inputs)
        self.calls = collections.deque(maxlen=64)      # trace=True: (target, return address, sp)
        self.disk = bytearray(b"\xff" * 0x800000)       # the 8 MB SPI flash behind drive "1:", erased
        self._disk_copy = None          # snapshot of the disk while it has not changed
        self.cfg_flash = b""            # the FPGA configuration flash on SPI1 (reads 0xFF beyond its end)
        self._hit = None
        self._skip = None
        self._event = None
        self._deadline = 0
        self._timed_out = False
        self._slow = 0                  # > 0 while ticks are fed by instruction count (_run)
        self.booted = False
        self.from_cache = False
        self.boot_seconds = 0.0

        uc = self.uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        uc.mem_map(F.FLASH_LO, B.DATA_PAGES - F.FLASH_LO, UC_PROT_READ | UC_PROT_EXEC)
        uc.mem_map(B.DATA_PAGES, F.FLASH_LO + B.FLASH_SIZE - B.DATA_PAGES, UC_PROT_READ | UC_PROT_WRITE)
        flash = bytearray(b"\xff" * B.FLASH_SIZE)
        made_up_info = {}
        if B.FLASH_BACKUP is None:      # a board no unit of which has been read out: data pages made up (firmware.py)
            flash, made_up_info = F.made_up_flash(B, T)
        elif os.path.exists(B.FLASH_BACKUP):
            flash[:] = F.read_file(B.FLASH_BACKUP)[:B.FLASH_SIZE]
        elif getattr(T, "FACTORY_LEN", None):
            flash, made_up_info = F.made_up_flash(B, T)
        else:
            self.note(f"no flash backup at {B.FLASH_BACKUP}: the factory block (model, calibration) is erased")
        flash[B.BASE - F.FLASH_LO:B.BASE - F.FLASH_LO + len(self.image.data)] = self.image.data
        if model:
            info = B.FACTORY - F.FLASH_LO                         # the factory block, 0x0807D800 (1 MB board: 0x080FD000)
            for off, text in ((0x3C, model[0]), (0x50, model[1])):
                raw = text.encode("ascii")
                assert len(raw) < 20, text
                flash[info + off:info + off + 20] = raw + bytes(20 - len(raw))
        for off, text in ((0x14, version), (0x28, serial)):
            if text:
                raw = text.encode("ascii")
                assert len(raw) < 20, text
                at = B.FACTORY - F.FLASH_LO + off
                flash[at:at + 20] = raw + bytes(20 - len(raw))
        uc.mem_write(F.FLASH_LO, bytes(flash))
        # what the booted state depends on besides the image: everything in flash that is not the image
        self._inputs_crc = zlib.crc32(bytes(flash[:B.BASE - F.FLASH_LO]) + bytes(flash[B.DATA_PAGES - F.FLASH_LO:]))
        uc.mem_map(F.RAM_LO, B.RAM_SIZE, UC_PROT_READ | UC_PROT_WRITE)
        uc.mem_map(F.EXMC_LO, F.EXMC_SIZE, UC_PROT_READ | UC_PROT_WRITE)
        uc.mem_map(F.INFO_LO, F.INFO_SIZE, UC_PROT_READ | UC_PROT_WRITE)
        uc.mem_write(F.INFO_LO, b"\xff" * F.INFO_SIZE)
        for path, addr in ((B.DEVICE_INFO, 0x1FFFF7E0), (B.OPTION_BYTES, 0x1FFFF800)):
            if path is None or (not os.path.exists(path) and addr in made_up_info):
                data = made_up_info[addr]
            elif os.path.exists(path):
                data = F.read_file(path)[:0x20]
            else:
                continue
            uc.mem_write(addr, data)
            self._inputs_crc = zlib.crc32(data, self._inputs_crc)
        uc.mem_map(F.EMU_LO, F.EMU_SIZE, UC_PROT_READ | UC_PROT_EXEC)
        uc.mem_write(TRAP, b"\xfe\xe7")
        uc.mem_write(TICK_LOOP, bytes.fromhex("a847013cfcd1fee7"))

        self.fpga = H.Fpga(self.log)
        self.fpga.compose = lambda: Picture(self.fpga.frame or bytes(F.FB_SIZE), self.fpga.palette).rgb565()
        self.periph = H.Peripherals(self)
        self.scs = H.SystemControl(self.periph)
        self.gpio, self.dmm = self.periph.gpio, self.periph.dmm
        fpga_w, fpga_r = self.fpga.write, self.fpga.read
        uc.mmio_map(F.FPGA_LO, F.FPGA_SIZE, lambda u, off, size, _: fpga_r(off >> 17), None,
                    lambda u, off, size, value, _: fpga_w(off >> 17, value & 0xFFFF), None)
        uc.mmio_map(F.PERIPH_LO, F.PERIPH_SIZE, lambda u, off, size, _: self.periph.read(off, size), None,
                    lambda u, off, size, value, _: self._periph_write(off, size, value), None)
        uc.mmio_map(F.SCS_LO, F.SCS_SIZE, lambda u, off, size, _: self.scs.read(off, size), None,
                    lambda u, off, size, value, _: self._scs_write(off, size, value), None)

        self.systick = self.image.vector(15)
        self.usart1_irq = self.image.vector(16 + 38)
        self.usb_irq = self.image.vector(16 + 20)
        self._handlers = {self.image.vector(n): name for n, name in
                          ((2, "NMI"), (3, "HardFault"), (4, "MemManage"), (5, "BusFault"), (6, "UsageFault"),
                           (11, "SVCall"), (12, "DebugMon"), (14, "PendSV")) if self.image.vector(n)}
        for addr in (T.MAIN_LOOP, TRAP, TICK_DONE, T.DELAY_MS, T.USB_HOST_CHECK, *self._handlers):
            uc.hook_add(UC_HOOK_CODE, self._on_stop, begin=addr, end=addr)
        uc.hook_add(UC_HOOK_CODE, self._on_stop, begin=F.FLASH_LO, end=B.BASE - 1)     # the bootloader
        uc.hook_add(UC_HOOK_MEM_UNMAPPED | UC_HOOK_MEM_PROT, self._on_bad_access)
        for addr, fn in ((T.DISK_READ, self._disk_read), (T.DISK_WRITE, self._disk_write),
                         (T.DISK_ERASE4K, self._disk_erase), (T.DISK_JEDEC, self._disk_jedec),
                         (T.DISK_WAIT, self._return), (T.DISK_WREN, self._return),
                         (T.CFG_FLASH_READ, self._cfg_read), (T.USB_EP_SEND, self._usb_send)):
            uc.hook_add(UC_HOOK_CODE, fn, begin=addr, end=addr)
        self.fast_flush = bool(fast_flush and self.image.stock_flush)
        if self.fast_flush:
            uc.hook_add(UC_HOOK_CODE, self._flush, begin=T.FLUSH, end=T.FLUSH)
        if trace:
            self._prev_end = 0
            uc.hook_add(UC_HOOK_BLOCK, self._on_block)
        self._symbols = None
        self.reset()
        self._fresh = True              # as constructed: only this machine's first boot() may use the cache
        if boot:
            self.boot(boot_ms, cache)
        self._fresh = False

    # ---- small things -----------------------------------------------------------------------------
    def note(self, text):
        self.notes.append(text)
        print("emu:", text, file=self.log)

    @property
    def pc(self):
        return self.uc.reg_read(A.UC_ARM_REG_PC)

    def reg(self, n):
        return self.uc.reg_read(A.UC_ARM_REG_R0 + n if n < 13 else
                                (A.UC_ARM_REG_SP, A.UC_ARM_REG_LR, A.UC_ARM_REG_PC)[n - 13])

    def set_reg(self, n, value):
        self.uc.reg_write(A.UC_ARM_REG_R0 + n if n < 13 else
                          (A.UC_ARM_REG_SP, A.UC_ARM_REG_LR, A.UC_ARM_REG_PC)[n - 13], value & 0xFFFFFFFF)

    def rd(self, addr, size):
        return bytes(self.uc.mem_read(addr, size))

    def rd8(self, addr):
        return self.uc.mem_read(addr, 1)[0]

    def rd16(self, addr):
        return struct.unpack("<H", self.uc.mem_read(addr, 2))[0]

    def rd32(self, addr):
        return struct.unpack("<I", self.uc.mem_read(addr, 4))[0]

    def wr(self, addr, data):
        self.uc.mem_write(addr, bytes(data))

    def wr32(self, addr, value):
        self.uc.mem_write(addr, struct.pack("<I", value & 0xFFFFFFFF))

    def cstr(self, addr, limit=64):
        return self.rd(addr, limit).split(b"\0", 1)[0].decode("latin-1")

    @property
    def fw_ms(self):
        return self.rd32(self.t.FW_MS)

    @property
    def mode(self):
        """The firmware's device mode byte: 0 oscilloscope, 1 generator, 2 multimeter."""
        return self.rd8(self.t.SETTINGS)

    @property
    def patch_ready(self):
        """True once our patch has set its state block up (its magic word is in place)."""
        at = self.t.PATCH_STATE
        return at is not None and self.rd32(at) & 0xFFFFFF00 == F.PATCH_MAGIC_PREFIX

    # ---- hooks --------------------------------------------------------------------------------------
    def _on_stop(self, uc, addr, size, _):
        if self._skip == addr:
            self._skip = None
            return
        self._hit = addr
        uc.emu_stop()

    def _on_bad_access(self, uc, access, addr, size, value, _):
        what = ("write" if access in (UC_MEM_WRITE_UNMAPPED, UC_MEM_WRITE_PROT) else
                "instruction fetch" if access in (UC_MEM_FETCH_UNMAPPED, UC_MEM_FETCH_PROT) else "read")
        B = self.board
        where = ("the application's flash" if B.BASE <= addr < B.DATA_PAGES else
                 "RAM (not executable)" if F.RAM_LO <= addr < F.RAM_LO + B.RAM_SIZE else "nothing")
        self._bad_access = f"{what} of {size} byte{'s' if size != 1 else ''} at {addr:#010x} ({where} is there)"
        return False

    def _return(self, uc, addr=0, size=0, _=None, r0=None):
        if r0 is not None:
            uc.reg_write(A.UC_ARM_REG_R0, r0 & 0xFFFFFFFF)
        uc.reg_write(A.UC_ARM_REG_PC, uc.reg_read(A.UC_ARM_REG_LR) | 1)

    def _disk_read(self, uc, addr, size, _):        # read(buf, addr, len16)
        buf, at, n = (uc.reg_read(A.UC_ARM_REG_R0 + k) for k in range(3))
        at, n = at & 0x7FFFFF, n & 0xFFFF
        uc.mem_write(buf, bytes(self.disk[at:at + n]))
        self._return(uc)

    def _disk_write(self, uc, addr, size, _):       # write(buf, addr, len): bits can only be cleared
        buf, at, n = (uc.reg_read(A.UC_ARM_REG_R0 + k) for k in range(3))
        at, n = at & 0x7FFFFF, n & 0xFFFF
        data = uc.mem_read(buf, n)
        self.disk[at:at + n] = bytes(a & b for a, b in zip(self.disk[at:at + n], data))
        self._disk_copy = None
        self._return(uc)

    def _disk_erase(self, uc, addr, size, _):       # erase4k(addr)
        at = uc.reg_read(A.UC_ARM_REG_R0) & 0x7FF000
        self.disk[at:at + 0x1000] = b"\xff" * 0x1000
        self._disk_copy = None
        self._return(uc)

    def _disk_jedec(self, uc, addr, size, _):
        self._return(uc, r0=0xC84017)               # GD25Q64

    def _cfg_read(self, uc, addr, size, _):         # SPI1 read(buf, addr, len16): the FPGA configuration flash
        buf, at, n = (uc.reg_read(A.UC_ARM_REG_R0 + k) for k in range(3))
        n &= 0xFFFF
        uc.mem_write(buf, (self.cfg_flash[at:at + n] + b"\xff" * n)[:n])
        self._return(uc)

    def _usb_send(self, uc, addr, size, _):         # usbd_ep_send(dev, ep, buf, len): the host takes it at once
        ep, buf, n = (uc.reg_read(A.UC_ARM_REG_R1 + k) for k in range(3))
        if ep & 0x7F == 1:
            self.usb_in += uc.mem_read(buf, min(n, 64))
            uc.mem_write(self.t.USB_TX_BUSY, b"\0")      # what the class driver's "sent" callback does

    def _flush(self, uc, addr, size, _):            # the stock flush(buffer), all at once
        f = self.fpga
        f.write(2, 1)
        f._push = None
        f.writes += 19200
        f.push(uc.mem_read(uc.reg_read(A.UC_ARM_REG_R0), F.FB_SIZE))
        f.write(2, 0)
        self._return(uc)

    def _on_block(self, uc, addr, size, _):         # trace=True: a block that starts right after a `bl` was a call
        lr = uc.reg_read(A.UC_ARM_REG_LR) & ~1
        if lr == self._prev_end and self.board.BASE <= addr < F.FLASH_LO + self.board.FLASH_SIZE:
            self.calls.append((addr, lr, uc.reg_read(A.UC_ARM_REG_SP)))
        self._prev_end = addr + size

    def _periph_write(self, off, size, value):
        self.periph.write(off, size, value)
        if self.gpio.power_off and self._event is None:
            self._event = ("power-off", "the firmware released the power latch (PA1 low): the scope switches off")
            self.uc.emu_stop()

    def _scs_write(self, off, size, value):
        self.scs.write(off, size, value)
        if self.periph.reset_request and self._event is None:
            self._event = ("reset", "the firmware asked for a system reset (SYSRESETREQ); on this scope that drops "
                                    "the power latch")
            self.uc.emu_stop()

    def erase_flash_page(self, addr):
        """FMC page erase, asked for through FMC_CTL0 (or FMC_CTL1, bank 1 of a 1 MB part): 2 KB pages, 4 KB in bank 1."""
        B = self.board
        size = B.page_size(addr)
        page = addr & ~(size - 1)
        if B.DATA_PAGES <= page < F.FLASH_LO + B.FLASH_SIZE:
            self.uc.mem_write(page, b"\xff" * size)
        elif self._event is None:
            self._event = ("fault", f"the firmware erases flash page {page:#010x}, outside its data pages")
            self.uc.emu_stop()

    # ---- running ------------------------------------------------------------------------------------
    def _fault(self, kind, text):
        pc = self.pc
        raise FirmwareFault(kind, text, pc, self._report(kind, text))

    def _emu(self, count=0):
        """One stretch of emulation from the current PC. Returns the stop address, or None if the
        stretch ended without one (count instructions done, or the host-time guard stopped it)."""
        self._hit = None
        self._timed_out = False
        self._bad_access = None
        if not self._slow:
            self._deadline = time.time() + self.guard_seconds
            _guard(self)
        try:
            # (while ticks are being fed by instruction count, every stretch counts: Unicorn rebuilds
            # all translated code whenever counting is switched on or off)
            self.uc.emu_start(self.pc | 1, 0xFFFFFFFE, count=count or (1 << 40 if self._slow else 0))
        except UcError as e:
            self._deadline = 0
            self._fault("fault", f"CPU fault, a HardFault on the scope: {self._bad_access or e}")
        self._deadline = 0
        if self._event is not None:
            (kind, text), self._event = self._event, None
            self._fault(kind, text)
        if self._hit is None and not count and not self._timed_out:
            self._fault("fault", "emulation stopped for no reason the emulator knows")
        return self._hit

    def _run(self):
        """Run until the main loop's first instruction, the trap or the end of the tick loop.

        The tick normally comes from delay() and from the end of a pass. Code that waits for the tick
        in a loop of its own would wait for ever: when a stretch has run for guard_seconds of host
        time without reaching either, it is fed one tick every SLOW_INSNS instructions until it gets
        there (said once on the log). A loop that never ends is ended by the watchdog's deadline."""
        slow = False
        try:
            while True:
                at = self._emu(SLOW_INSNS if slow else 0)
                if at is None:                      # nothing reached
                    if not slow:
                        slow = True
                        self._slow += 1
                        self.uc.ctl_flush_tb()      # code translated so far does not count instructions
                        self.note(f"no pass end and no delay() for {self.guard_seconds:.0f} s of host time at "
                                  f"pc={self.pc:#010x} ({self.symbol(self.pc)}): taken for a wait on the tick, one "
                                  f"tick every {SLOW_INSNS} instructions from here to the end of the pass")
                        self.guard_seconds = min(self.guard_seconds, 2.0)      # and sooner next time
                    self.advance(1)
                elif at == self.t.DELAY_MS:              # delay(ms): give it its ticks and return
                    n, lr = self.reg(0), self.reg(14)
                    self.advance(min(n, 600000))
                    self.wr32(self.t.DELAY_COUNTER, 0)
                    self.set_reg(15, lr & ~1)
                elif at == self.t.USB_HOST_CHECK:        # the firmware is about to look for the USB host:
                    self._usb_sof()                 # a start-of-frame interrupt has come since it last did
                    self._skip = at
                elif at in self._handlers:
                    self._fault("handler", f"the firmware reached its {self._handlers[at]} handler")
                elif F.FLASH_LO <= at < self.board.BASE:
                    self._fault("bootloader", "the firmware jumped into the bootloader (a restart); the bootloader "
                                              "is not emulated")
                else:
                    return at
        finally:
            if slow:
                self._slow -= 1
                self.uc.ctl_flush_tb()

    def _call_frame(self):
        ctx = self.uc.context_save()
        self.set_reg(13, (self.reg(13) - 0x68) & ~7)        # room of an exception frame with FPU state
        return ctx

    def _ticks(self, n):
        """n runs of the SysTick handler on the current stack, as n interrupts would."""
        ctx = self._call_frame()
        self.set_reg(4, n)
        self.set_reg(5, self.systick | 1)
        self.set_reg(15, TICK_LOOP)
        if self._run() != TICK_DONE:
            self._fault("fault", "the SysTick handler did not return")
        self.uc.context_restore(ctx)
        self.ms += n

    def irq(self, handler, args=()):
        """Run an interrupt handler (or any function) on the current stack and come back. Returns r0."""
        ctx = self._call_frame()
        for n, a in enumerate(args):
            self.set_reg(n, a)
        self.set_reg(14, TRAP | 1)
        self.set_reg(15, handler & ~1)
        if self._run() != TRAP:
            self._fault("fault", f"the handler {handler:#x} did not return")
        r0 = self.reg(0)
        self.uc.context_restore(ctx)
        return r0

    def advance(self, n):
        """n milliseconds of firmware time: the SysTick handler n times, the multimeter chip's bytes in
        between, the watchdog's deadline."""
        while n > 0:
            step = n
            if self.dmm.started:
                step = max(1, min(n, self.dmm.next_ms - self.ms))
            self._ticks(step)
            n -= step
            if self.dmm.started:
                frame = self.dmm.poll(self.ms, self.fpga.w[0xAA] & 1)
                if frame:
                    self.periph.rx[H.USART1] += frame
            self._serve_usart1()
            if self.ms - self.periph.kick_ms > H.WATCHDOG_MS:
                self._fault("watchdog", f"watchdog: not reloaded for {self.ms - self.periph.kick_ms} ms of firmware "
                                        f"time (the scope resets after about {H.WATCHDOG_MS} ms)")

    def _serve_usart1(self):
        """Hand the bytes that wait on USART1 to its interrupt handler (if the receive interrupt is on)."""
        rx = self.periph.rx[H.USART1]
        if rx and not self.periph.reg.get(H.USART1 + 0x0C, 0) & 0x20:      # RBNEIE off: the bytes are lost
            del rx[:]
        while rx:
            n = len(rx)
            self.irq(self.usart1_irq)
            if len(rx) == n:                        # the handler did not take the byte
                del rx[:]

    def reset(self):
        """Put the CPU at the reset vector. RAM is left as it is (a warm restart keeps it; the start-up
        code clears the firmware's own variables, the tick counter among them)."""
        sp, entry = struct.unpack_from("<II", self.image.data, 0)
        self.set_reg(13, sp)
        self.set_reg(14, 0xFFFFFFFF)
        self.set_reg(15, entry & ~1)
        self.ms = self.passes = self.periph.kick_ms = 0
        self.dmm.started = False
        self.booted = False

    def run_pass(self, n=1):
        """n passes of the main loop, each followed by `pass_ms` of firmware time."""
        if not self.booted:
            raise RuntimeError("the machine has not been booted")
        for _ in range(n):
            self._skip = self.t.MAIN_LOOP
            self.set_reg(15, self.t.MAIN_LOOP)
            if self._run() != self.t.MAIN_LOOP:
                self._fault("fault", "the main loop was left")
            self.passes += 1
            self.advance(self.pass_ms)

    def _usb_sof(self):
        """The USB interrupt for a start of frame (1 kHz on the scope while a host is connected; here it
        is run where the firmware looks at what it leaves, see firmware.USB_HOST_CHECK)."""
        if self.usb_connected and self.periph.reg.get(H.RCU + 0x1C, 0) & 1 << 23:      # USBD clock on
            self.periph.usb_sof = True
            self.irq(self.usb_irq)
            self.periph.usb_sof = False

    def wait_ms(self, ms):
        """Run the main loop until `ms` of firmware time have passed (at least one pass)."""
        end = self.ms + ms
        self.run_pass()
        while self.ms < end:
            self.run_pass()

    # ---- boot and cache ----------------------------------------------------------------------------
    def cache_path(self, boot_ms):
        return os.path.join(CACHE_DIR, f"boot_{self.image.sha256[:16]}_{self._inputs_crc:08x}_{boot_ms}ms"
                                       f"_p{self.pass_ms}_{_model_hash():08x}.pkl")

    def boot(self, boot_ms=BOOT_MS, cache=True):
        """Reset vector -> main's init -> the main loop until firmware time is `boot_ms`. With cache, the
        state reached is kept in tools/emu/.cache (per image, boot time and emulator version) and
        loaded next time instead.

        Only the boot of a machine as the constructor made it (erased drive, RAM as mapped, no key held,
        nothing run) uses the cache. A machine made with boot=False and booted later may have been given
        a drive with files, held keys or RAM noise first, which the cache's name does not cover: it boots
        from reset and neither reads nor writes the cache (2026-12-12: so that nothing one script gave
        its machine can reach another run's machines through a cached state)."""
        t0 = time.time()
        fresh, self._fresh = self._fresh, False
        cache = cache and fresh
        path = self.cache_path(boot_ms)
        if cache and os.path.exists(path):
            try:
                st = pickle.loads(zlib.decompress(F.read_file(path)))
                if st.get("format") == CACHE_FORMAT and st.get("sha256") == self.image.sha256:
                    self.restore(st["state"])
                    self.booted = self.from_cache = True
                    for kind, reg in sorted(self.fpga.unknown):     # said when it was booted: say it again
                        print(f"emu: FPGA register {reg:#04x} {'read' if kind == 'r' else 'written'} during "
                              f"start-up - not in the model", file=self.log)
                    self.boot_seconds = time.time() - t0
                    return self
            except Exception as e:                  # a damaged file: boot again
                print(f"emu: cache file {path} not usable ({e}); booting", file=self.log)
        self.reset()
        self._skip = None
        if self._run() != self.t.MAIN_LOOP:
            self._fault("fault", "start-up did not reach the main loop")
        self.booted = True
        while self.ms < boot_ms:
            self.run_pass()
        self.boot_seconds = time.time() - t0
        if cache:
            os.makedirs(CACHE_DIR, exist_ok=True)
            blob = zlib.compress(pickle.dumps({"format": CACHE_FORMAT, "sha256": self.image.sha256,
                                               "state": self.snapshot()}), 6)
            tmp = f"{path}.{os.getpid()}.tmp"
            with open(tmp, "wb") as f:
                f.write(blob)
            os.replace(tmp, path)
            keep = f"_{_model_hash():08x}.pkl"       # states made by an older version of the model are of no use
            for name in os.listdir(CACHE_DIR):
                if name.startswith("boot_") and name.endswith(".pkl") and not name.endswith(keep):
                    try:
                        os.remove(os.path.join(CACHE_DIR, name))
                    except OSError:
                        pass
        return self

    def snapshot(self):
        """Everything that makes up the machine's state, as a picklable dict (see restore)."""
        if self._disk_copy is None:
            self._disk_copy = zlib.compress(bytes(self.disk), 1)
        B = self.board
        return {"regs": [self.uc.reg_read(r) for r in _REGS],
                "ram": self.rd(F.RAM_LO, B.RAM_SIZE),
                "data_pages": self.rd(B.DATA_PAGES, F.FLASH_LO + B.FLASH_SIZE - B.DATA_PAGES),
                "exmc": self.rd(F.EXMC_LO, F.EXMC_SIZE),
                "fpga": self.fpga.get_state(), "periph": self.periph.get_state(), "scs": dict(self.scs.reg),
                "disk": self._disk_copy, "ms": self.ms, "passes": self.passes, "usb_in": bytes(self.usb_in),
                "booted": self.booted}

    def restore(self, st):
        for r, v in zip(_REGS, st["regs"]):
            self.uc.reg_write(r, v)
        self.wr(F.RAM_LO, st["ram"])
        self.wr(self.board.DATA_PAGES, st["data_pages"])
        self.wr(F.EXMC_LO, st["exmc"])
        self.fpga.set_state(st["fpga"])
        self.periph.set_state(st["periph"])
        self.scs.reg = dict(st["scs"])
        if st["disk"] is not self._disk_copy:
            self.disk[:] = zlib.decompress(st["disk"])
            self._disk_copy = st["disk"]
        self.ms, self.passes, self.booted = st["ms"], st["passes"], st["booted"]
        self.usb_in = bytearray(st["usb_in"])
        self._hit = self._skip = self._event = None
        self.calls.clear()

    # ---- what a user of the scope can do -------------------------------------------------------------
    def key(self, n, hold_ms=60, settle_ms=120):
        """A panel key: held down for hold_ms (the firmware's SysTick scan reads the matrix every 20 ms and
        the key task latches it), released, then settle_ms more. 1-4 F1-F4, 5 Mode, 6 CH, 7 Hori, 8 Back,
        9 System, 10 Save, 11 up, 12 down, 13 left, 14 right, 15 Measure, 16 Auto, 17 Trigger,
        18 Run/Stop, 19 = 13 + 14 together, 20 = 11 + 12 together. Most keys act on release; an arrow
        steps while it is down (once below 600 ms)."""
        if n not in F.KEY_NAMES:
            raise ValueError(f"no key {n}")
        self.gpio.keys.add(n)
        self.wait_ms(hold_ms)
        self.gpio.keys.discard(n)
        self.wait_ms(settle_ms)

    def inject_key(self, n, via="auto", settle_ms=120):
        """A remote key, as the desktop tools send it: via='decode' = `:DECode KEY n` (our patch: an arrow
        is one step), via='keyset' = `:PRACTISE:KEYSET n` (stock), 'auto' = 'decode' if the image has
        the `:DECode` node. The key task takes it on its next pass, in place of the scan."""
        if via == "auto":
            via = "decode" if self.image.has_decode_node else "keyset"
        self.scpi(f":DECode KEY {n}" if via == "decode" else f":PRACTISE:KEYSET {n}", settle_ms=settle_ms)

    def usb_out(self, data):
        """One packet on EP1 OUT, as the class driver gets it from the USB interrupt (data callback
        0x080301E4: calibration pre-filter, command splitter, command queue)."""
        data = bytes(data)
        if not 0 < len(data) <= 64:
            raise ValueError("a USB packet carries 1..64 bytes")
        T = self.t
        dev = self.rd32(T.USB_DEV)
        if not F.RAM_LO <= dev < F.RAM_LO + self.board.RAM_SIZE or self.rd8(T.SETTINGS + T.USB_MODE_OFF) != 1:
            raise RuntimeError("USB is not the command device (drive mode, or not started yet)")
        self.wr(T.USB_RX_BUF, data)
        self.uc.mem_write(dev + T.USB_RX_COUNT_OFF, struct.pack("<H", len(data)))
        self.irq(T.USB_CLASS_DATA, (dev, 0, 1))

    def scpi_pending(self):
        """Number of command-queue slots that still wait for the main loop."""
        T = self.t
        q = self.rd(T.SCPI_QUEUE, T.SCPI_SLOTS * T.SCPI_SLOT_SIZE)
        return sum(1 for k in range(T.SCPI_SLOTS) if q[k * T.SCPI_SLOT_SIZE + T.SCPI_READY_OFF])

    def scpi(self, text, settle_ms=120, raw=False):
        """Send a command line (raw ASCII in one packet, no terminator, like tools/scope_usb.py), let the
        main loop run it, and return what came back on EP1 IN (text; raw=True: bytes). As on the
        scope: no reply to a command it does not know, and a command of more than 35 characters is
        dropped by the firmware's queue."""
        del self.usb_in[:]
        self.usb_out(text.encode("latin-1") if isinstance(text, str) else text)
        self.run_pass()
        for _ in range(20):
            if not self.scpi_pending():
                break
            self.run_pass()
        if settle_ms:
            self.wait_ms(settle_ms)
        reply = bytes(self.usb_in)
        return reply if raw else reply.decode("latin-1")

    def screenshot(self, source="fpga"):
        """The 320 x 240 UI layer: source='fpga' = the last complete picture the firmware pushed (what the
        screen shows), 'ram' = the firmware's buffer as it is now (it is also used as scratch memory)."""
        fb = self.fpga.frame if source == "fpga" and self.fpga.frame is not None else self.rd(self.t.FB, F.FB_SIZE)
        f = self.fpga
        info = {"image": os.path.basename(os.path.dirname(self.image.source)) + "/" + os.path.basename(self.image.source)
                if self.image.source else "", "build": self.image.build_id(), "fw_ms": self.ms, "passes": self.passes,
                "running": f.running, "backlight": f.w[0xAD], "source": source if f.frame is not None else "ram"}
        return Picture(fb, f.palette, info)

    def paint_stack(self):
        """Fill the unused part of the stock stack (below the current stack pointer) with a pattern, so
        that stack_used() can tell afterwards how deep the stack went."""
        sp = self.reg(13)
        if self.t.STACK_LO < sp - 16 <= self.t.STACK_TOP:
            self.wr(self.t.STACK_LO, bytes([0xA5]) * (sp - 16 - self.t.STACK_LO))

    def stack_used(self):
        """Deepest use of the stock stack since paint_stack(), in bytes of its 1024 (1024 = it reached
        the end, or went beyond). It counts the main program and the interrupts the emulator delivers
        (the tick inside delay() and between passes, USB, USART1) - an interrupt at the deepest point
        of some other code is not in it."""
        stack = self.rd(self.t.STACK_LO, self.t.STACK_TOP - self.t.STACK_LO)
        free = next((i for i, b in enumerate(stack) if b != 0xA5), len(stack))
        return len(stack) - free

    # ---- fault report -------------------------------------------------------------------------------
    def symbol(self, addr):
        """'name+0x12' from analysis/functions.tsv (stock code), or the patch region for our code."""
        if self._symbols is None:
            table = []
            path = os.path.join(F.ROOT, "analysis", "functions.tsv")
            if os.path.exists(path) and self.t.SYMBOLS:      # the names are A05's: none for another program
                for line in F.read_file(path).decode("utf-8", "replace").splitlines()[1:]:
                    parts = line.split("\t")
                    try:
                        table.append((int(parts[0], 16), parts[1], int(parts[2])))
                    except (ValueError, IndexError):
                        pass
            self._symbols = sorted(table)
        addr &= ~1
        for k, (lo, hi) in enumerate(self.t.PATCH_REGIONS):
            if lo <= addr < hi and self.image.patched:
                return f"patch code region {k + 1} +{addr - lo:#x}"
        lo, hi = 0, len(self._symbols)
        while lo < hi:
            mid = (lo + hi) // 2
            if self._symbols[mid][0] <= addr:
                lo = mid + 1
            else:
                hi = mid
        if lo and addr < self._symbols[lo - 1][0] + max(self._symbols[lo - 1][2], 2):
            start, name, _ = self._symbols[lo - 1]
            return f"{name}+{addr - start:#x}" if addr != start else name
        return "?"

    def _is_return_address(self, value):
        """An odd address in the application whose preceding instruction is a bl / blx."""
        base = self.board.BASE
        if not value & 1 or not base + 4 <= value < base + len(self.image.data):
            return False
        a = (value & ~1) - base
        d = self.image.data
        hi, lo = struct.unpack_from("<HH", d, a - 4)
        if hi & 0xF800 == 0xF000 and lo & 0xD000 == 0xD000:       # bl
            return True
        return struct.unpack_from("<H", d, a - 2)[0] & 0xFF87 == 0x4780    # blx reg

    def backtrace(self, limit=16):
        """Return addresses found on the stack, innermost first (a scan, so stale ones can appear)."""
        sp, top = self.reg(13), struct.unpack_from("<I", self.image.data, 0)[0]
        out = []
        if F.RAM_LO <= sp < top:
            stack = self.rd(sp, min(top - sp, 0x800) & ~3)
            for k in range(0, len(stack), 4):
                v = struct.unpack_from("<I", stack, k)[0]
                if self._is_return_address(v):
                    out.append((sp + k, v & ~1))
                    if len(out) == limit:
                        break
        return out

    def _report(self, kind, text):
        lines = [f"FIRMWARE FAULT ({kind}): {text}",
                 f"  image   {self.image.source or '?'}  build {self.image.build_id() or 'stock'}  crc32 {self.image.crc32:#010x}",
                 f"  time    {self.ms} ms of firmware time, {self.passes} main-loop passes"
                 + ("" if self.booted else " (during start-up)"),
                 f"  pc      {self.pc:#010x}  {self.symbol(self.pc)}",
                 f"  lr      {self.reg(14):#010x}  {self.symbol(self.reg(14))}",
                 "  " + "  ".join(f"r{n}={self.reg(n):08x}" for n in range(0, 7)),
                 "  " + "  ".join(f"r{n}={self.reg(n):08x}" for n in range(7, 13)) + f"  sp={self.reg(13):08x}"]
        bt = self.backtrace()
        if bt:
            lines.append("  return addresses on the stack (innermost first; a scan, stale entries are possible):")
            lines += [f"    [{at:#010x}] {ra:#010x}  {self.symbol(ra)}" for at, ra in bt]
        if self.calls:
            lines.append(f"  last {min(len(self.calls), 24)} calls (oldest first):")
            lines += [f"    {ret - 4:#010x} {self.symbol(ret - 4)}  ->  {to:#010x} {self.symbol(to)}   sp={sp:08x}"
                      for to, ret, sp in list(self.calls)[-24:]]
        elif not self.trace:
            lines.append("  (run again with trace=True / --trace for the calls that led here)")
        return "\n".join(lines)
