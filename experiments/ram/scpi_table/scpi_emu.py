"""Unicorn harness for the HDS2202S application image (firmware V2.5.1): start-up, SCPI tree builder,
SCPI command dispatch. Nothing here talks to the scope; everything runs on the PC.

    load_image(path)         stock .bin or a .upp package -> bytearray (application image, base 0x0800C800)
    Machine(image)           flash + RAM + stub peripherals; run code, hook memory
    start_up(m, ...)         reset vector -> SystemInit -> C library init -> main -> ... -> builder returned
    read_tree(...)           walk a finished tree (in emulated RAM or in a flash table): nodes, links, pointers
    build_tree(image)        start_up + the image's own builder -> machine, tree
The dispatch runs (command queue + command loop, stopped at the handler entry) are in test_equivalence.py.

The firmware's addresses (MAIN, BUILDER, DISPATCH ... CODE_SITES) are those of one stock image: they come from
its table, tools/targets/<target>.py (BASE, SLOT_END, STOCK_APP and the group SCPI_EMU; a05 = V2.5.1 unless
select() names another). `check_code()` compares the few instructions the harness relies on with the image, so a
different firmware is refused instead of being emulated wrongly.
"""
import importlib.util
import os
import struct
import sys

import capstone
from unicorn import (Uc, UcError, UC_ARCH_ARM, UC_MODE_THUMB, UC_MODE_MCLASS, UC_PROT_READ, UC_PROT_WRITE,
                     UC_PROT_EXEC, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_HOOK_CODE,
                     UC_HOOK_MEM_UNMAPPED, UC_HOOK_MEM_PROT, UC_MEM_WRITE)
from unicorn import arm_const as A

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
if os.path.join(ROOT, "tools") not in sys.path:
    sys.path.append(os.path.join(ROOT, "tools"))        # (behind everything else: only `targets` is taken from there)
_bytecode = sys.dont_write_bytecode
sys.dont_write_bytecode = True                          # read only: no bytecode is written into tools/
import targets                                          # noqa: E402
sys.dont_write_bytecode = _bytecode

# files of the a05 scope this project is developed on (tests only; not part of a target's table)
PATCHED_UPP = os.path.join(ROOT, "fw", "build", "step1d", "Scope.upp")
BOOTLOADER = os.path.join(ROOT, "backups", "mcu_20261030_024731", "bootloader_0x08000000.bin")
DEVICE_FLASH = os.path.join(ROOT, "backups", "mcu_after_v2.5.1", "flash.bin")     # whole flash, read over SWD

FLASH_LO, FLASH_SIZE = 0x08000000, 0x80000     # the 512 KB / 64 KB board of a05 and a08; select() sets the target's
RAM_LO, RAM_SIZE = 0x20000000, 0x10000          # (tools/targets board(): 1 MB / 96 KB for OWON's V6.1.0, c06)
TRAP = 0x00100000                       # return address for emulated calls (own page, never firmware)
TRAP_IRQ = 0x00100800                   # return address of an injected tick handler

# ---- the firmware: from the target's table ---------------------------------------------------
# select() sets, as names of this module:
#   BASE, SLOT_END    application load address, end of the application slot (runtime data follows)
#   STOCK_BIN         the stock application image
#   the group SCPI_EMU of the table: MAIN, MAIN_CALLS_WRAPPER, MAIN_AFTER_WRAPPER, WRAPPER, WRAPPER_BL,
#   WRAPPER_RET, BUILDER, ADD_NODE, CMD_LOOP, QUEUE, DISPATCH, LOOKUP, CALL_QUERY, CALL_SET, LIT_DISPATCH,
#   LIT_LOOKUP, LIT_BUILDER, LIT_ADD_NODES, LIT_ADD_NNODES, LIT_ADD_NLINKS, LIT_ADD_LINKS, NODE_SIZE, LINK_SIZE,
#   PARSER_STATE, REPLY_BUF, ARG_BUF, OTHER_HANDLERS, CODE_SITES (each explained in tools/targets/a05.py)
TARGET = None


def select(name=targets.DEFAULT):
    """Use the addresses of target `name` (tools/targets). The functions here read them when they are called."""
    global TARGET, BASE, SLOT_END, STOCK_BIN, FLASH_SIZE, RAM_SIZE
    t = targets.load(name)
    BASE, SLOT_END = t.BASE, t.SLOT_END
    board = targets.board(t)                    # the flash and the RAM the image runs in (a05, a08: 512 KB, 64 KB)
    FLASH_SIZE, RAM_SIZE = board.FLASH_SIZE, board.RAM_SIZE
    STOCK_BIN = os.path.join(ROOT, *t.STOCK_APP.split("/"))
    # a node record: NODE_SIZE bytes with a pointer to the name at 0, or (NAME_INLINE: the old generation) the name itself
    # there; the query handler, the setter and the first child link at these offsets
    globals().update({"NAME_INLINE": False, "OFF_QUERY": 4, "OFF_SETTER": 8, "OFF_CHILD": 12})
    # a command slot (its size, the offset of its ready word) and the parser's status word behind PARSER_STATE
    globals().update({"SLOT_SIZE": 44, "SLOT_READY": 40, "OFF_STATUS": 0x3E4})
    globals().update({n: getattr(t.SCPI_EMU, n) for n in vars(t.SCPI_EMU) if n.isupper()})
    TARGET = t
    return t


select()


def _load_upp_tool():
    """tools/upp_tool.py, imported read-only (no bytecode is written into tools/)."""
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("upp_tool", os.path.join(ROOT, "tools", "upp_tool.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_image(path):
    """Application image as a bytearray. A .upp package is decoded with tools/upp_tool.py."""
    raw = open(path, "rb").read()
    if not path.lower().endswith(".upp"):
        return bytearray(raw)
    upp = _load_upp_tool()
    plain = upp.decode(raw)
    import zlib
    if zlib.crc32(plain[4:]) != struct.unpack_from("<I", plain, 0)[0]:
        raise ValueError(f"{path}: package CRC mismatch")
    typ, off, size, crc = struct.unpack_from("<IIII", plain, upp.ENTRY_OFFSETS[1])
    seg = plain[off:off + size]
    if typ != 1 or zlib.crc32(seg) != crc:
        raise ValueError(f"{path}: application section missing or damaged")
    return bytearray(seg)


def bl_encode(src, dst):
    off = dst - (src + 4)
    s = (off >> 24) & 1
    i1, i2 = (off >> 23) & 1, (off >> 22) & 1
    j1, j2 = (~(i1 ^ s)) & 1, (~(i2 ^ s)) & 1
    return struct.pack("<HH", 0xF000 | (s << 10) | ((off >> 12) & 0x3FF),
                       0xD000 | (j1 << 13) | (j2 << 11) | ((off >> 1) & 0x7FF))


def check_code(image, base=None, allow_stopped_builder=False):
    """Raise ValueError unless the image has the code of the selected target that the harness relies on."""
    base = BASE if base is None else base
    for addr, expect, what in CODE_SITES:
        if expect is None:
            expect = bl_encode(MAIN_CALLS_WRAPPER, WRAPPER)
        got = bytes(image[addr - base:addr - base + len(expect)])
        if got != expect:
            raise ValueError(f"{addr:#010x} ({what}): expected {expect.hex()}, found {got.hex()}")
    got = bytes(image[WRAPPER_BL - base:WRAPPER_BL - base + 4])
    ok = [bl_encode(WRAPPER_BL, BUILDER)] + ([bytes.fromhex("00bf00bf")] if allow_stopped_builder else [])
    if got not in ok:
        raise ValueError(f"{WRAPPER_BL:#010x} (wrapper: bl builder): found {got.hex()}")


_md = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB | capstone.CS_MODE_MCLASS)


def disasm(image, addr, length, base=None):
    """List of text lines for `length` bytes of code at `addr`."""
    base = BASE if base is None else base
    out = []
    code = bytes(image[addr - base:addr - base + length])
    pos = 0
    while pos < len(code):
        ins = next(_md.disasm(code[pos:pos + 4], addr + pos, 1), None)
        if ins is None:
            out.append(f"{addr + pos:08x}:  {code[pos:pos + 2].hex():<9} <data>")
            pos += 2
            continue
        out.append(f"{ins.address:08x}:  {ins.bytes.hex():<9} {ins.mnemonic} {ins.op_str}".rstrip())
        pos += ins.size
    return out


def device_runtime_data(upgraded=None):
    """The scope's own runtime data 0x0807D000..0x0807FFFF (system block, factory block with model string and
    calibration), from the SWD backup taken after the V2.5.1 install. upgraded=1 sets the word at +4 as the
    bootloader does after an install; the application then takes its first-start-after-install path."""
    if FLASH_SIZE != 0x80000:
        raise ValueError(f"target {TARGET.NAME}: DEVICE_FLASH is a unit of the 512 KB board; none of this board was read out")
    data = bytearray(open(DEVICE_FLASH, "rb").read()[SLOT_END - FLASH_LO:FLASH_SIZE])
    if upgraded is not None:
        struct.pack_into("<I", data, 4, upgraded)
    return bytes(data)


class Machine:
    """Application flash (read / execute only), runtime-data flash (writable: the firmware programs it), RAM,
    and a stub for everything else the start-up code touches."""

    def __init__(self, image, base=None, bootloader=True, runtime=None):
        base = BASE if base is None else base
        self.image, self.base = bytes(image), base
        uc = self.uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        uc.mem_map(FLASH_LO, SLOT_END - FLASH_LO, UC_PROT_READ | UC_PROT_EXEC)
        uc.mem_map(SLOT_END, FLASH_LO + FLASH_SIZE - SLOT_END, UC_PROT_READ | UC_PROT_WRITE)
        uc.mem_write(FLASH_LO, b"\xff" * FLASH_SIZE)
        if bootloader and os.path.exists(BOOTLOADER) and FLASH_SIZE == 0x80000:   # (the a05 unit's: the 512 KB board's)
            uc.mem_write(FLASH_LO, open(BOOTLOADER, "rb").read()[:base - FLASH_LO])
        uc.mem_write(base, self.image)
        if runtime is not None:
            uc.mem_write(SLOT_END, bytes(runtime))
        self.flash_writes = 0                                   # programming / erasing of the runtime data
        uc.hook_add(UC_HOOK_MEM_WRITE, self._flash_write, begin=SLOT_END, end=FLASH_LO + FLASH_SIZE - 1)
        uc.mem_map(RAM_LO, RAM_SIZE, UC_PROT_READ | UC_PROT_WRITE)
        uc.mem_map(TRAP, 0x1000, UC_PROT_READ | UC_PROT_EXEC)
        uc.mem_write(TRAP, b"\xfe\xe7" * 0x800)                 # b .
        # stub peripherals: plain memory, so a read returns the last value written (0 at first)
        for lo, size in ((0x40000000, 0x100000), (0x60000000, 0x2000000), (0xA0000000, 0x1000),
                         (0xE0000000, 0x100000), (0x1FFFF000, 0x1000)):
            uc.mem_map(lo, size, UC_PROT_READ | UC_PROT_WRITE)
        self.periph_reads = self.periph_writes = 0
        self.periph_log = None                                  # set to a list to record accesses
        uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self._periph, begin=0x40000000, end=0xEFFFFFFF)
        self.faults = []
        self.tick_phase, self.ticks, self.in_tick = 0, 0, False
        uc.hook_add(UC_HOOK_MEM_UNMAPPED | UC_HOOK_MEM_PROT, self._fault)

    # -- hooks ------------------------------------------------------------------------------
    def _flash_write(self, uc, access, addr, size, value, _):
        self.flash_writes += 1

    def _periph(self, uc, access, addr, size, value, _):
        if access == UC_MEM_WRITE:
            self.periph_writes += 1
        else:
            self.periph_reads += 1
        if self.periph_log is not None:
            self.periph_log.append((self.pc, "w" if access == UC_MEM_WRITE else "r", addr, size, value))

    def _fault(self, uc, access, addr, size, value, _):
        self.faults.append((self.pc, access, addr, size, value))
        return False

    def watch(self, lo, hi, log, reads=True, writes=True):
        """Append (pc, 'r'|'w', address, size, value) to `log` for every access to [lo, hi)."""
        def cb(uc, access, addr, size, value, _):
            w = access == UC_MEM_WRITE
            if not w:
                value = int.from_bytes(uc.mem_read(addr, size), "little")
            log.append((self.pc, "w" if w else "r", addr, size, value & ((1 << (8 * size)) - 1)))
        kinds = (UC_HOOK_MEM_READ if reads else 0) | (UC_HOOK_MEM_WRITE if writes else 0)
        return self.uc.hook_add(kinds, cb, begin=lo, end=hi - 1)

    # -- registers / memory -----------------------------------------------------------------
    @property
    def pc(self):
        return self.uc.reg_read(A.UC_ARM_REG_PC)

    def reg(self, n):
        return self.uc.reg_read(A.UC_ARM_REG_R0 + n) if n < 13 else self.uc.reg_read(
            (A.UC_ARM_REG_SP, A.UC_ARM_REG_LR, A.UC_ARM_REG_PC)[n - 13])

    def set_reg(self, n, value):
        self.uc.reg_write(A.UC_ARM_REG_R0 + n if n < 13 else
                          (A.UC_ARM_REG_SP, A.UC_ARM_REG_LR, A.UC_ARM_REG_PC)[n - 13], value & 0xFFFFFFFF)

    def regs(self):
        return [self.reg(n) for n in range(16)]

    def apsr(self):
        return self.uc.reg_read(A.UC_ARM_REG_APSR) & 0xF8000000

    def rd(self, addr, size):
        return bytes(self.uc.mem_read(addr, size))

    def rd32(self, addr):
        return struct.unpack("<I", self.uc.mem_read(addr, 4))[0]

    def wr(self, addr, data):
        self.uc.mem_write(addr, bytes(data))

    def ram(self):
        return self.rd(RAM_LO, RAM_SIZE)

    def cstr(self, addr, limit=64):
        raw = self.rd(addr, limit)
        return raw.split(b"\0", 1)[0].decode("latin-1")

    # -- running ----------------------------------------------------------------------------
    def run(self, start, stops, max_insns=50_000_000):
        """Run from `start` until PC is one of `stops` (checked at instruction boundaries).
        Returns the stop address; raises RuntimeError on a fault or when the budget runs out."""
        stops = set(stops)
        hit = []

        def code(uc, addr, size, _):
            if addr in stops:
                hit.append(addr)
                uc.emu_stop()
        hooks = [self.uc.hook_add(UC_HOOK_CODE, code, begin=s, end=s) for s in stops]
        try:
            self.uc.emu_start(start | 1, 0xFFFFFFFE, count=max_insns)
        except UcError as e:
            raise RuntimeError(f"emulation fault at pc={self.pc:#010x}: {e}; {self.faults[-1:]}") from None
        finally:
            for h in hooks:
                self.uc.hook_del(h)
        if not hit:
            raise RuntimeError(f"instruction budget used up at pc={self.pc:#010x}")
        return hit[0]

    def run_ticks(self, start, stops, max_insns=50_000_000, period=2000):
        """Like run(), with the 1 ms tick: every `period` instructions the SysTick handler (vector 15) is
        entered as an exception would enter it (r0-r3, r12, lr, pc, xPSR saved and restored), once the
        firmware has switched SysTick on. The phase is kept in self.tick_phase so that two machines can
        be given the same interrupt timing. Returns the stop address."""
        uc = self.uc
        stops = set(stops) | {TRAP_IRQ}
        hit = []

        def code(uc_, addr, size, _):
            if addr in stops:
                hit.append(addr)
                uc_.emu_stop()
        hooks = [uc.hook_add(UC_HOOK_CODE, code, begin=s, end=s) for s in stops]
        handler = struct.unpack_from("<I", self.image, 15 * 4)[0]
        pc, left = start, max_insns
        try:
            while True:
                n = max(1, min(period - self.tick_phase, left))
                del hit[:]
                try:
                    uc.emu_start(pc | 1, 0xFFFFFFFE, count=n)
                except UcError as e:
                    raise RuntimeError(f"emulation fault at pc={self.pc:#010x}: {e}; {self.faults[-1:]}") from None
                pc = self.pc
                if hit and hit[0] == TRAP_IRQ:                   # the handler returned: leave the "exception"
                    sp = self.reg(13)
                    frame = struct.unpack("<8I", self.rd(sp, 32))
                    for r, v in zip((0, 1, 2, 3, 12, 14), frame):
                        self.set_reg(r, v)
                    uc.reg_write(A.UC_ARM_REG_XPSR, frame[7])
                    self.set_reg(13, sp + 32)
                    pc = frame[6]
                    self.in_tick = False
                    if pc in stops:
                        return pc
                    continue
                if hit:
                    return hit[0]
                left -= n
                self.tick_phase += n
                if left <= 0:
                    raise RuntimeError(f"instruction budget used up at pc={pc:#010x}")
                if self.tick_phase >= period:
                    xpsr = uc.reg_read(A.UC_ARM_REG_XPSR)
                    if self.in_tick or xpsr & 0x0600FC00 or self.rd32(0xE000E010) & 3 != 3:
                        if not (xpsr & 0x0600FC00):              # (inside an IT block: try again one step later)
                            self.tick_phase = 0
                        continue
                    self.tick_phase = 0
                    self.ticks += 1
                    sp = self.reg(13) - 32
                    self.wr(sp, struct.pack("<8I", self.reg(0), self.reg(1), self.reg(2), self.reg(3),
                                            self.reg(12), self.reg(14), pc, xpsr))
                    self.set_reg(13, sp)
                    self.set_reg(14, TRAP_IRQ | 1)
                    self.in_tick = True
                    pc = handler & ~1
        finally:
            for h in hooks:
                uc.hook_del(h)

    def call(self, func, args=(), stops=(), max_insns=50_000_000):
        """Call `func` with AAPCS arguments; returns the stop address (TRAP = the function returned)."""
        for n, a in enumerate(args):
            self.set_reg(n, a)
        self.set_reg(14, TRAP | 1)
        return self.run(func, set(stops) | {TRAP}, max_insns)


def start_up(m, stop=None, through_main=True):
    """Emulate the application's start-up from its reset vector.

    reset vector -> SystemInit (clock set-up; the stub peripherals answer its waits) -> C library init
    (unpacks .data, zeroes .bss) -> main. With through_main the run continues through main's first
    three init calls and stops at `stop` (default: the instruction after the builder call inside the
    wrapper). Without it the run stops at main's first instruction.
    """
    stop = WRAPPER_RET if stop is None else stop
    sp, reset = struct.unpack_from("<II", m.image, 0)
    m.set_reg(13, sp)
    m.set_reg(14, 0xFFFFFFFF)
    hooks = hardware_answers(m)
    try:
        at = m.run(reset & ~1, {MAIN})
        if through_main:
            at = m.run(MAIN, {stop})
    finally:
        for h in hooks:
            m.uc.hook_del(h)
    return at


def hardware_answers(m):
    """Just enough hardware for the start-up code's waits to end. The values are not a model of the
    scope; they only have to be the same for the two images that are compared."""
    uc = m.uc
    r32 = lambda a: struct.unpack("<I", uc.mem_read(a, 4))[0]
    w32 = lambda a, v: uc.mem_write(a, struct.pack("<I", v & 0xFFFFFFFF))
    rcu, pmu = 0x40021000, 0x40007000

    def rcu_read(uc_, access, addr, size, value, _):
        if addr == rcu:                                         # RCU_CTL: every xxSTB bit follows its xxEN bit
            w32(rcu, r32(rcu) | (r32(rcu) & 0x15010001) << 1)
        elif addr == rcu + 4:                                   # RCU_CFG0: SCSS (bits 3:2) follows SCS (bits 1:0)
            w32(rcu + 4, (r32(rcu + 4) & ~0xC) | ((r32(rcu + 4) & 3) << 2))

    def pmu_read(uc_, access, addr, size, value, _):             # PMU_CS: HDRF / HDSRF follow HDEN / HDS in PMU_CTL
        w32(pmu + 4, (r32(pmu + 4) & ~0x30000) | (r32(pmu) & 0x30000))

    def spi_read(uc_, access, addr, size, value, _):
        w32(addr & ~0xF | 8, 0x0003)                             # SPI_STAT: receive buffer full, transmit buffer empty
        w32(addr & ~0xF | 12, 0)                                 # SPI_DATA: the bus answers 0 (flash idle, all zero)
    hooks = [uc.hook_add(UC_HOOK_MEM_READ, rcu_read, begin=rcu, end=rcu + 7),
             uc.hook_add(UC_HOOK_MEM_READ, pmu_read, begin=pmu + 4, end=pmu + 7)]
    for spi in (0x40013000, 0x40003800, 0x40003C00):
        hooks.append(uc.hook_add(UC_HOOK_MEM_READ, spi_read, begin=spi + 8, end=spi + 15))

    def adc_ctl1(uc_, access, addr, size, value, _):             # ADC_CTL1: RSTCLB / CLB clear themselves
        w32(addr & ~3, r32(addr & ~3) & ~0xC)

    def adc_stat(uc_, access, addr, size, value, _):             # ADC_STAT: conversions are always finished
        w32(addr & ~3, r32(addr & ~3) | 0x1E)
    for adc in (0x40012400, 0x40012800, 0x40013C00):
        hooks.append(uc.hook_add(UC_HOOK_MEM_READ, adc_ctl1, begin=adc + 8, end=adc + 11))
        hooks.append(uc.hook_add(UC_HOOK_MEM_READ, adc_stat, begin=adc, end=adc + 3))

    fmc = 0x40022000

    def fmc_ctl(uc_, access, addr, size, value, _):              # FMC_CTL: START with PER erases the 2 KB page at FMC_ADDR
        if value & 0x42 == 0x42:
            page = r32(fmc + 0x14) & ~0x7FF
            if SLOT_END <= page < FLASH_LO + FLASH_SIZE:
                uc.mem_write(page, b"\xff" * 0x800)
                m.flash_writes += 1
    hooks.append(uc.hook_add(UC_HOOK_MEM_WRITE, fmc_ctl, begin=fmc + 0x10, end=fmc + 0x13))

    def fpga_read(uc_, access, addr, size, value, _):            # FPGA register bus: every register reads 1 ("ready")
        uc.mem_write(addr & ~1, b"\x01\x00")
    hooks.append(uc.hook_add(UC_HOOK_MEM_READ, fpga_read, begin=0x60000000, end=0x61FFFFFF))
    return hooks


# ---- the tree -------------------------------------------------------------------------------
def tree_bases(image, base=None):
    """Node array base, link array base and the two counters, read from add_node's literal pool."""
    base = BASE if base is None else base
    w = lambda a: struct.unpack_from("<I", image, a - base)[0]
    return {"nodes": w(LIT_ADD_NODES), "links": w(LIT_ADD_LINKS),
            "n_nodes_var": w(LIT_ADD_NNODES), "n_links_var": w(LIT_ADD_NLINKS)}


def read_tree(mem_rd32, nodes_base, cstr, max_nodes=None):
    """Walk the tree from the root (node 0). Returns dict:
    nodes  {index: {name, name_addr, query, setter, child_head, parent, children[], path, addr}}
    links  {address: {node, next}}   (link record: u8 node index, 3 pad bytes, u32 next)
    """
    max_nodes = TARGET.SCPI_MAX_NODES if max_nodes is None else max_nodes
    nodes, links = {}, {}
    nodes[0] = {"index": 0, "addr": nodes_base, "name": "", "name_addr": 0, "query": 0, "setter": 0,
                "child_head": mem_rd32(nodes_base + OFF_CHILD), "parent": None, "children": [], "path": ""}
    todo = [0]
    while todo:
        p = todo.pop(0)
        link = nodes[p]["child_head"]
        seen = 0
        while link:
            idx = mem_rd32(link) & 0xFF
            nxt = mem_rd32(link + 4)
            if link in links or idx in nodes or idx >= max_nodes:
                raise ValueError(f"tree is not a tree: link {link:#x} -> node {idx}")
            links[link] = {"node": idx, "next": nxt, "pad": mem_rd32(link) >> 8}
            a = nodes_base + NODE_SIZE * idx
            name_addr = a if NAME_INLINE else mem_rd32(a)
            nodes[idx] = {"index": idx, "addr": a, "name_addr": name_addr, "name": cstr(name_addr),
                          "query": mem_rd32(a + OFF_QUERY), "setter": mem_rd32(a + OFF_SETTER),
                          "child_head": mem_rd32(a + OFF_CHILD), "parent": p, "children": [],
                          "path": nodes[p]["path"] + ":" + cstr(name_addr), "link": link}
            nodes[p]["children"].append(idx)
            todo.append(idx)
            link = nxt
            seen += 1
            if seen > max_nodes:
                raise ValueError("child list does not end")
    return {"nodes": nodes, "links": links}


def build_tree(image, base=None, via="start_up"):
    """Emulate the image's own builder and return (machine, bases, tree, info).

    via="start_up": reset vector .. main .. builder call (the whole path the device takes).
    via="direct":   reset vector .. C library init, then call the builder function itself.
    """
    base = BASE if base is None else base
    check_code(image, base)
    m = Machine(image, base)
    b = tree_bases(image, base)
    info = {}
    writes = []
    h = m.watch(RAM_LO, RAM_LO + RAM_SIZE, writes, reads=False)
    if via == "start_up":
        start_up(m, stop=WRAPPER_BL)
        mark = len(writes)
        m.run(WRAPPER_BL, {WRAPPER_RET})
    else:
        start_up(m, through_main=False)
        mark = len(writes)
        m.call(BUILDER)
    m.uc.hook_del(h)
    info["builder_writes"] = writes[mark:]
    info["n_nodes"] = m.rd32(b["n_nodes_var"])
    info["n_links"] = m.rd32(b["n_links_var"])
    tree = read_tree(m.rd32, b["nodes"], m.cstr)
    return m, b, tree, info
