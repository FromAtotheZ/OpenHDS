"""Step 5b: the SCPI tree in flash - the rework's own equivalence tests, run on the image that ships.

    python tools/scpi_proof.py [--quick] [--step DIR] [--target a05|a08] [--out FILE] [--simulate-stock-write]
                                                                  (unicorn and capstone: ~/re-tools/pyenv)

Takes the build's two images from fw/build/step5b/ (--target a08: fw/build_a08/; or the folder --step names; read
only, nothing is written there):
  mcu_app_pre_scpi.bin   the image as built without step 8: the stock builder makes the tree in RAM
  mcu_app_patched.bin    the image that ships: table in flash, two literals, the builder's call -> nops
  Scope.upp              the package (or usb/Scope.upp)
and shows, with the harness and the tests of experiments/ram/scpi_table (used as they are, read only; nothing is
written there):
  0. the first is the image of step 5a (fw/build/step5a, on the scope) but for the digits of the
     build number, the second differs from the first in the four ranges of step 8 and nowhere else,
     and ram_scpi.apply on the first gives the second byte for byte (so the tests below, which
     compare "original" and "reworked", compare these two files - the original with the five words
     of 1 moved, and the step 8b fill given to its tree);
     builds from step 44 on add step 8b (tools/build_patch.py fill_missing_handlers, the guard): every
     empty query / setter of a named record of the table points at a stand-in of ours (scpi_no_query,
     scpi_no_set: refuse, send nothing) instead of address 0, where the stock dispatcher faults. Then
     the stand-ins are read off the second image (one query, one setter, code in the patch's regions),
     ram_scpi.apply plus that fill must give the second image byte for byte, the stand-ins are run
     (the setter returns 2, the query NULL, neither writes RAM nor touches a peripheral), and the
     original's tree gets the same fill as soon as its builder has made it (1), so that the commands of
     1 and 2 compare the table with the tree it was made from. Without the fill each command that reaches an empty
     handler (the original would fault) is a mismatch, and the proof failed so on every build from
     step 44 to 2026-12-12;
  1. start-up: from the reset vector through main's initialisation and 10 passes of the main loop,
     twice (with the system block as the bootloader leaves it after an install, and as it is
     otherwise), the original and the reworked image side by side. The original builds its tree
     somewhere else than its image says: the patch's own variables live where the tree was (RAM2,
     tools/targets/a05.py), so in mcu_app_pre_scpi.bin as built the two share that RAM, and from the
     first build whose hooks keep state there (about 2026-12-05) the patch read tree bytes as its
     variables and wrote into the tree: the passes differed and a command then walked a damaged
     tree (a fault reading address 0, at 0x0801ff22). So the original runs with the five literal
     words that name the tree's RAM (the builder's, add_node's two, the dispatcher's, the child
     lookup's; ram_scpi.apply shows that no other stock code reaches that RAM) moved to RAM the
     emulator adds behind the chip's 64 KB (REL); the proof checks that its builder then builds the
     same tree there and touches nothing of RAM2. Shown: executed blocks, RAM writes (the patch's
     in RAM2 too) and peripheral writes equal but for the builder's run; registers equal again
     after the wrapper; RAM afterwards equal, RAM2 included, but for the stored checksum; the
     original's tree not touched after its builder, the table not read but by the checksum routine;
     and in both images RAM2 untouched by stock code after the C library's zero fill: only the
     patch's code reads or writes it (an access counts as the patch's when its pc lies in the
     patch's code regions; a stock routine that the patch called with a pointer into RAM2 would
     count as stock: none does in these runs). Then 9 commands are queued into the running main
     loop: the same handler, the same blocks and writes, no stock access to RAM2
     (test_equivalence's Recorder, ChecksumWatch and run_lockstep);
  2. dispatch: every command string of commands.command_set through the firmware's own queue and
     command loop up to the call of the handler, original against reworked: the same handler, the
     same registers, RAM and writes; the reworked image reads the table where the original read
     the tree and never touches RAM2 (test_equivalence.compare_dispatch). For these runs the
     original's tree is put back where its image has it (RAM2, the literals as built, its pointers
     moved back): a dispatch run stops at the handler's entry, so no code of the patch runs in it.
--quick: start-up B only as far as the registers agree again after the wrapper (no init, no main-loop
pass: neither the patch's RAM2 nor stock code in the main loop is looked at), no start-up A, every
25th command. A partial proof, which its last line names as such.
--simulate-stock-write: a self-test of 1. In the main-loop passes one stock store instruction (the first
one with a [register, #offset] address that the reworked image executes in its first pass) is made to
write into RAM2's first byte once, in both images alike (its base register moved for that one store).
The proof must then end in FAIL at the two RAM2 lines and nowhere else.
--target a08: the build for OWON's V4.10.0 (tools/targets/a08.py), with A08's main loop, checksum routine and
stack (PROGRAM below) and the HDS2202S's runtime data, which both images get alike.
The package must hold the second image. Every run ends in a RESULT line (an exception - a refused
rework, an emulation fault - is printed and is a FAIL). Exit status 1 if anything fails.
"""
import argparse
import hashlib
import os
import struct
import sys
import time
import traceback

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import build_patch as bp                            # noqa: E402
sys.path.insert(0, bp.SCPI_DIR)
import scpi_emu as E                                # noqa: E402
import ram_scpi as R                                # noqa: E402
import commands                                     # noqa: E402
import test_equivalence as T                        # noqa: E402
import capstone                                     # noqa: E402
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE, UC_PROT_READ, UC_PROT_WRITE   # noqa: E402
from unicorn import arm_const as A                  # noqa: E402

STEP = os.path.join(ROOT, "fw", "build", "step5b")
STEP5A = os.path.join(ROOT, "fw", "build", "step5a", "mcu_app_patched.bin")
QUERY, SETTER = 4, 8                                # offsets of the two handlers in a node record (select() takes the target's)
REL, REL_MAP = 0x20010000, 0x1000                   # emulator only: where the original builds its tree (behind the 64 KB)
TREE_LITERALS = ("LIT_DISPATCH", "LIT_LOOKUP", "LIT_BUILDER", "LIT_ADD_NODES", "LIT_ADD_LINKS")
# What the start-up comparison needs of each stock program beyond its table's SCPI_EMU group (tools/targets): main's
# super-loop (its first call, its closing branch), the stock stack, the firmware's checksum over its own flash, and two
# marks in main's init. a05: test_equivalence's own values. a08: the same places in A08's main (its instructions are
# a05's, 0x1F0 higher), the checksum routine from a08.py FW_FLASH, the stack as tools/emu/firmware.py takes it (1 KB
# below the initial stack pointer 0x2000FED0: a guess carried over from a05).
PROGRAM = {
    "a05": {"loop": (0x0803D4DE, 0x0803D53A), "stack": (0x2000F9E8, 0x2000FDE8), "checksum": 0x0802FEA4,
            "marks": [(0x0803D4B6, "FUN_0803F250 returned"), (0x0803D4D8, "init calls done")]},
    "a07": {"loop": (0x0803D45A, 0x0803D4B6), "stack": (0x2000FA48, 0x2000FE48), "checksum": 0x0802FDF8,
            "marks": [(0x0803D432, "FUN_0803F1CC returned"), (0x0803D454, "init calls done")]},
    "a08": {"loop": (0x0803D6CE, 0x0803D72A), "stack": (0x2000FAD0, 0x2000FED0), "checksum": 0x080300FC,
            "marks": [(0x0803D6A6, "FUN_0803F4C0 returned"), (0x0803D6C8, "init calls done")]},
    "o07": {"loop": (0x08038AC2, 0x08038B1E), "stack": (0x2000FB48, 0x2000FF48), "checksum": 0x0802C6C8,
            "marks": [(0x08038A9A, "FUN_0803A564 returned"), (0x08038ABC, "init calls done")]},
}
MARKS = PROGRAM["a05"]["marks"]


def select(name):
    """Use stock program `name`: tools/build_patch.py's table, the harness's (scpi_emu, ram_scpi), and the few
    module values of test_equivalence that are a05's."""
    global MARKS, QUERY, SETTER
    bp.select(name)
    R.select(name)
    QUERY, SETTER = E.OFF_QUERY, E.OFF_SETTER
    P = PROGRAM.get(name) or bp.TARGET.PROOF      # (the older programs: in their table)
    T.LOOP_TOP, T.LOOP_END = P["loop"]
    T.STACK_LO, T.STACK_HI = P["stack"]
    T.CHECKSUM_FN = P["checksum"]
    if P["stack"][1] > T.SCRATCH:                 # the test commands lie above the stack (o07's reaches past 0x2000FF00)
        T.SCRATCH = P["stack"][1] + 0x38
    MARKS = P["marks"]


class Log:
    def __init__(self, out):
        self.out, self.ok = out, True

    def say(self, text):
        self.out.append(text)
        print(text, flush=True)

    def check(self, cond, text):
        self.ok &= bool(cond)
        self.say(("ok    " if cond else "FAIL  ") + text)
        return bool(cond)


def fill_empty(rd32, wr32, records, stand):
    """Step 8b on a node array at `records` (flash table or RAM tree): each named record's empty handler (offset in
    `stand`) gets that stand-in. Returns {offset: how many}."""
    n = dict.fromkeys(stand, 0)
    for i in range(bp.SCPI_MAX_NODES):
        at = records + E.NODE_SIZE * i
        if rd32(at):
            for k, h in stand.items():
                if not rd32(at + k):
                    wr32(at + k, h)
                    n[k] += 1
    return n


def stand_ins(applied, shipped, lo):
    """The stand-ins of step 8b as the shipped table has them: {QUERY: addr, SETTER: addr} for the handlers that are
    empty after ram_scpi.apply but not in the shipped image ({} for a build without step 8b), and how many handler
    words differ otherwise (another value where apply gave one, an unnamed record, two different stand-ins)."""
    w = lambda img, a: struct.unpack_from("<I", img, a - bp.BASE)[0]
    stand, odd = {}, 0
    for i in range(bp.SCPI_MAX_NODES):
        at = lo + E.NODE_SIZE * i
        for k in (QUERY, SETTER):
            a, s = w(applied, at + k), w(shipped, at + k)
            if a != s and not (a == 0 and w(applied, at) and stand.setdefault(k, s) == s):
                odd += 1
    return stand, odd


def run_stand_in(image, func, args):
    """Call a stand-in in a fresh machine: (it returned, r0, RAM writes outside the top 256 bytes of the stack,
    peripheral accesses)."""
    m = E.Machine(image)
    sp = struct.unpack_from("<I", image, 0)[0]
    m.set_reg(13, sp)
    writes = []
    m.watch(E.RAM_LO, sp - 256, writes, reads=False)
    at = m.call(func, args, max_insns=10_000)
    return at == E.TRAP, m.reg(0), len(writes), m.periph_reads + m.periph_writes


def relocated(pre, lo, hi):
    """The original with its tree's RAM moved to REL: the five literal words that name it (all inside [lo, hi))."""
    img = bytearray(pre)
    for name in TREE_LITERALS:
        at = getattr(E, name) - E.BASE
        v = struct.unpack_from("<I", img, at)[0]
        if not lo <= v < hi:
            raise ValueError(f"{name} {getattr(E, name):#x} holds {v:#x}, not an address of the tree's RAM")
        struct.pack_into("<I", img, at, v - lo + REL)
    return img


def same_tree(a, b, delta):
    """Two trees (E.read_tree) with the same nodes, names, handlers and child lists; b's internal pointers delta from a's."""
    if set(a["nodes"]) != set(b["nodes"]):
        return False
    for i, x in a["nodes"].items():
        y = b["nodes"][i]
        if (x["name_addr"] + (delta if E.NAME_INLINE and i else 0), x["name"], x["query"], x["setter"], x["parent"], x["children"]) != \
                (y["name_addr"], y["name"], y["query"], y["setter"], y["parent"], y["children"]):
            return False
        if (x["child_head"] + delta if x["child_head"] else 0) != y["child_head"]:
            return False
    return True


def image_tree(img, addr):
    """The tree of a table in an image (E.read_tree on the bytes)."""
    rd32 = lambda a: struct.unpack_from("<I", img, a - E.BASE)[0]
    cstr = lambda a: bytes(img[a - E.BASE:a - E.BASE + 64]).split(b"\0", 1)[0].decode("latin-1")
    return E.read_tree(rd32, addr, cstr)


_cs = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB | capstone.CS_MODE_MCLASS)
_cs.detail = True
_REG = {f"r{i}": getattr(A, f"UC_ARM_REG_R{i}") for i in range(13)}
_REG.update(sb=A.UC_ARM_REG_R9, sl=A.UC_ARM_REG_R10, fp=A.UC_ARM_REG_R11, ip=A.UC_ARM_REG_R12)


def plain_store(image, pc):
    """(size, base register, offset) of `str / strb / strh rT, [rN, #imm]` at pc (no index, no write-back, not
    conditional, rN not rT, not sp / pc), else None."""
    off = pc - E.BASE
    ins = next(_cs.disasm(bytes(image[off:off + 4]), pc, 1), None)
    if ins is None or ins.mnemonic.split(".")[0] not in ("str", "strb", "strh") or len(ins.operands) != 2 or \
            ins.writeback or ins.cc not in (capstone.arm.ARM_CC_AL, capstone.arm.ARM_CC_INVALID):
        return None
    rt, mem = ins.operands
    base = ins.reg_name(mem.mem.base)
    if mem.type != capstone.arm.ARM_OP_MEM or mem.mem.index or base not in _REG or ins.reg_name(rt.reg) == base:
        return None
    return ins.size, _REG[base], mem.mem.disp


class StockWrite:
    """--simulate-stock-write: the next time `pc` runs, its base register is moved so that the store lands on `target`;
    it is put back by the instruction after it. Once."""

    def __init__(self, m, pc, size, reg, disp, target):
        self.m, self.reg, self.addr, self.saved, self.done = m, reg, target - disp, None, False
        self.hooks = [m.uc.hook_add(UC_HOOK_CODE, self._before, begin=pc, end=pc),
                      m.uc.hook_add(UC_HOOK_CODE, self._after, begin=pc + size, end=pc + size)]
        m.uc.ctl_flush_tb()                          # (blocks translated before the hooks would not call them)

    def _before(self, uc, addr, size, _):
        if not self.done and self.saved is None:
            self.saved = uc.reg_read(self.reg)
            uc.reg_write(self.reg, self.addr)

    def _after(self, uc, addr, size, _):
        if self.saved is not None and not self.done:
            uc.reg_write(self.reg, self.saved)
            self.done = True

    def close(self):
        for h in self.hooks:
            self.m.uc.hook_del(h)


def start_up(orig, new, rep, applied, log, quick, runtime, simulate=False, stand=None, filled=None):
    """Start-up and main loop, the original (its tree at REL) against the reworked image. stand / filled: step 8b's
    stand-ins and how many the table got (prove). Returns (mo, mr, facts)."""
    say, check = log.say, log.check
    lo, hi = rep["freed_ram"][0]["lo"], rep["also_unused"][0]["hi"]      # RAM2 and the spare bytes behind it
    cnt_lo, cnt_hi = rep["also_unused"][1]["lo"], rep["also_unused"][1]["hi"]
    tab_lo, tab_hi = rep["table"]["addr"], rep["table"]["end"]
    rel_hi = REL + (hi - lo)
    code = [(a, b) for _, _, a, b in bp.REGIONS]
    patch = lambda pc: any(a <= pc < b for a, b in code)
    facts = {}
    mo, mr = E.Machine(orig, runtime=runtime), E.Machine(new, runtime=runtime)
    for m in (mo, mr):
        m.uc.mem_map(REL, REL_MAP, UC_PROT_READ | UC_PROT_WRITE)
    co, cr = T.ChecksumWatch(mo), T.ChecksumWatch(mr)

    def canon(v):                                  # what a value of the reworked machine is in the original
        if tab_lo <= v < tab_hi:
            return v - tab_lo + REL
        return co.value if v == cr.value and cr.value is not None else v
    ro, rr = T.Recorder(mo, quiet=co), T.Recorder(mr, canon, cr)
    tree = []                                      # the original's accesses to its tree (at REL)
    cnt = {id(mo): [], id(mr): []}                 # ... to the builder's counters
    r2 = {id(mo): [], id(mr): []}                  # ... to RAM2 and the spare bytes behind it
    temp = [(mo, mo.watch(REL, rel_hi, tree))]
    for m in (mo, mr):
        temp.append((m, m.watch(cnt_lo, cnt_hi, cnt[id(m)])))
        temp.append((m, m.watch(lo, hi, r2[id(m)])))
    tab_reads, tab_sum = [], []                    # reads of the flash table: by code / by the checksum routine

    def table_read(uc, access, addr, size, value, _):
        (tab_sum if cr.inside else tab_reads).append((mr.pc, "r", addr, size, 0))
    temp.append((mr, mr.uc.hook_add(UC_HOOK_MEM_READ, table_read, begin=tab_lo, end=tab_hi - 1)))

    def stock_r2(m):
        return [x for x in r2[id(m)] if not patch(x[0])]
    # A: reset vector .. the wrapper's first instruction
    for m in (mo, mr):
        E.start_up(m, stop=E.WRAPPER)
    da, db = ro.digest(), rr.digest()
    check(da == db, f"reset .. wrapper entry: identical ({da[0][0]} blocks, {da[1][0]} RAM writes, "
          f"{da[2][0]} peripheral writes)")
    for name, m in (("original", mo), ("reworked", mr)):
        a = r2[id(m)]
        pcs = sorted({x[0] for x in a})
        check(a and all(k == "w" and v == 0 for _, k, _, _, v in a) and len(pcs) <= 4 and not any(map(patch, pcs)),
              f"{name}: before the wrapper RAM2 and the bytes behind it ({lo:#x}..{hi:#x}) are only written, with 0: "
              f"{len(a)} writes from pc {', '.join(hex(p) for p in pcs)} (C library .bss clear); "
              f"counters: {[(hex(x[2]), x[1], x[4]) for x in cnt[id(m)]]}")
        facts[name + "_zero_writes"] = len(a)
        del a[:], cnt[id(m)][:]
    check(not tree, f"original: its tree's place {REL:#x}..{rel_hi:#x} is not touched before the wrapper ({len(tree)} accesses)")
    del tree[:]
    hw = E.hardware_answers(mo), E.hardware_answers(mr)
    # B: through the wrapper
    for m in (mo, mr):
        m.run(E.WRAPPER, {E.WRAPPER_RET})
    check(not r2[id(mr)] and not cnt[id(mr)] and not tab_reads,
          f"reworked: wrapper (push; nop; nop) touches neither RAM2, the counters nor the table "
          f"({len(r2[id(mr)]) + len(cnt[id(mr)]) + len(tab_reads)} accesses)")
    check(not r2[id(mo)], f"original: its builder, the five tree literals moved to {REL:#x}, touches nothing of RAM2 "
          f"({len(r2[id(mo)])} accesses)")
    both = tree + cnt[id(mo)]
    say(f"      original: builder makes {sum(1 for x in both if x[1] == 'w')} writes / "
        f"{sum(1 for x in both if x[1] == 'r')} reads in its tree and the counters")
    built = E.read_tree(mo.rd32, REL, mo.cstr)
    check(same_tree(image_tree(applied, tab_lo), built, REL - tab_lo),
          f"original: the tree its builder made at {REL:#x} is the table's: {len(built['nodes']) - 1} nodes, names, "
          f"handlers, child lists (the internal pointers {REL - tab_lo:+#x} from the table's)")
    if stand:                                      # the tree the table was made from: with step 8b, as in the dispatch runs
        n = fill_empty(mo.rd32, lambda a, v: mo.wr(a, struct.pack("<I", v)), E.tree_bases(orig)["nodes"], stand)
        check(n == filled, f"step 8b on the original's tree at {REL:#x} (no code reads it before a command comes): " + ", ".join(
            f"{c} empty {'query' if k == QUERY else 'setter'} handlers -> the stand-in" for k, c in sorted(n.items()))
            + ", as in the table")
    regs_o, regs_r = mo.regs(), mr.regs()
    xo, xr = mo.uc.reg_read(A.UC_ARM_REG_XPSR), mr.uc.reg_read(A.UC_ARM_REG_XPSR)
    names = [f"r{i}" for i in range(13)] + ["sp", "lr", "pc"]
    differ = [names[i] for i in range(16) if regs_o[i] != regs_r[i]] + (["xpsr"] if xo != xr else [])
    check(set(differ) <= {"r0", "r1", "r2", "r3", "r12", "lr", "xpsr"},
          f"at the wrapper's pop only caller-saved registers differ: {', '.join(differ) or 'none'}")
    ram_o, ram_r = mo.ram(), mr.ram()
    diff = {E.RAM_LO + i for i in range(E.RAM_SIZE) if ram_o[i] != ram_r[i]}
    sp = regs_o[13]
    elsewhere = sorted(a for a in diff if not (cnt_lo <= a < cnt_hi or T.STACK_LO <= a < sp))
    dead_stack = {a for a in diff if T.STACK_LO <= a < sp}
    check(not elsewhere, f"RAM differs only in the counters ({sum(1 for a in diff if cnt_lo <= a < cnt_hi)} bytes) and "
          f"dead stack below sp ({len(dead_stack)} bytes, {min(dead_stack, default=0):#x}..{max(dead_stack, default=0) + 1:#x});"
          f" RAM2 is the same in both" + (f"; also at {', '.join(hex(a) for a in elsewhere[:6])}" if elsewhere else ""))
    # the differing dead stack bytes must be written before they are read
    stale = {id(mo): [], id(mr): []}
    live = {id(mo): set(dead_stack), id(mr): set(dead_stack)}
    if dead_stack:
        def mk(m):
            def cb(uc, access, addr, size, value, _):
                s = live[id(m)]
                for a in range(addr, addr + size):
                    if a in s:
                        if access == UC_MEM_WRITE:
                            s.discard(a)
                        else:
                            stale[id(m)].append((m.pc, a))
            return cb
        for m in (mo, mr):
            temp.append((m, m.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, mk(m), begin=min(dead_stack),
                                          end=max(dead_stack))))
    del tree[:]
    for m in (mo, mr):
        del r2[id(m)][:], cnt[id(m)][:]
    # from here on everything both machines do is compared (the builder's own blocks and writes are behind us)
    ro.close(), rr.close()
    ro, rr = T.Recorder(mo, quiet=co), T.Recorder(mr, canon, cr)
    # C: single steps until the registers agree again
    steps = 0
    while steps < 5000:
        ro_, rr_ = mo.regs(), mr.regs()
        if ro_ == rr_ and mo.uc.reg_read(A.UC_ARM_REG_XPSR) == mr.uc.reg_read(A.UC_ARM_REG_XPSR):
            break
        if ro_[15] != rr_[15]:
            break
        for m in (mo, mr):
            m.uc.emu_start(m.pc | 1, 0xFFFFFFFE, count=1)
        steps += 1
    same = mo.regs() == mr.regs() and mo.uc.reg_read(A.UC_ARM_REG_XPSR) == mr.uc.reg_read(A.UC_ARM_REG_XPSR)
    check(same, f"registers and flags agree again {steps} instructions after the wrapper's pop, at pc {mo.pc:#010x}")
    do, dr = ro.digest(), rr.digest()
    check(do == dr, f"those {steps} instructions write the same in both: {do[1][0]} RAM writes, "
          f"{do[2][0]} peripheral writes")
    # D: the rest of main's init, then the main loop
    t = time.perf_counter()
    pc = mo.pc
    for mark, what in ([] if quick else MARKS + [(T.LOOP_TOP, "main loop reached")]):
        pc = T.run_lockstep(mo, mr, pc, {mark}, 2_000_000_000)
        do, dr = ro.digest(), rr.digest()
        check(do == dr, f"{what} (pc {mark:#010x}): identical since the registers agreed: {do[0][0]} blocks, "
              f"{do[1][0]} RAM writes, {do[2][0]} peripheral writes, {mo.ticks} ticks [{time.perf_counter() - t:.0f} s]")
    sim = []
    if not quick:
        for n in range(T.LOOP_PASSES):
            if simulate and n == 0:                 # find the store: the reworked image's first pass, recorded only
                seen = []

                def first_store(uc, access, addr, size, value, _):
                    p = mr.pc
                    if not seen and not patch(p) and not lo <= addr < hi and plain_store(mr.image, p):
                        seen.append(p)
                h = mr.uc.hook_add(UC_HOOK_MEM_WRITE, first_store, begin=E.RAM_LO, end=E.RAM_LO + E.RAM_SIZE - 1)
            if simulate and n == 4:
                size, reg, disp = plain_store(mr.image, seen[0])
                sim = [StockWrite(m, seen[0], size, reg, disp, lo) for m in (mo, mr)]
                say(f"      --simulate-stock-write: in pass 5 the stock store at {seen[0]:#010x} writes at {lo:#x} "
                    f"(RAM2's first byte) once, in both images")
            T.run_lockstep(mo, mr, T.LOOP_TOP, {T.LOOP_END}, 200_000_000)
            T.run_lockstep(mo, mr, T.LOOP_END, {T.LOOP_TOP}, 100)
            if simulate and n == 0:
                mr.uc.hook_del(h)
                if not seen:
                    raise RuntimeError("--simulate-stock-write: no stock store with a [register, #offset] address in the first pass")
        do, dr = ro.digest(), rr.digest()
        check(do == dr, f"{T.LOOP_PASSES} passes of the main loop: identical: {do[0][0]} blocks, {do[1][0]} RAM writes "
              f"(the patch's in RAM2 among them), {do[2][0]} peripheral writes, {mo.ticks} ticks")
        facts["blocks"], facts["ram_writes"], facts["periph_writes"] = do[0][0], do[1][0], do[2][0]
    for s in sim:
        s.close()
    span = "the registers agreeing" if quick else "init and the main loop"
    check(not tree, f"original: accesses to its tree after the builder, through {span}: {len(tree)}"
          + (f" e.g. pc {tree[0][0]:#x} {tree[0][1]} {tree[0][2]:#x}" if tree else ""))
    for name, m in (("original", mo), ("reworked", mr)):
        c, s = cnt[id(m)], stock_r2(m)
        check(not c, f"{name}: accesses to the builder's counters after the wrapper: {len(c)}")
        check(not s, f"{name}: RAM2 after the wrapper, through {span}: {len(r2[id(m)]) - len(s)} accesses by the patch's code, "
              f"{len(s)} by stock code" + (f" (e.g. pc {s[0][0]:#x} {s[0][1]} {s[0][2]:#x})" if s else ""))
        check(not stale[id(m)], f"{name}: reads of dead stack bytes that differed: {len(stale[id(m)])}")
    canon_r2 = [(p, k, a, n, canon(v) if n == 4 else v) for p, k, a, n, v in r2[id(mr)]]
    check(r2[id(mo)] == canon_r2, f"the patch's accesses to RAM2 are the same in both images, pc, address and value "
          f"({len(r2[id(mo)])} / {len(r2[id(mr)])})")
    check(not tab_reads, f"reworked: reads of the flash table during {'start-up' if quick else 'start-up and idle main loop'}: "
          f"{len(tab_reads)}" + (f" (plus {len(tab_sum)} by the checksum routine, which reads the whole application slot)"
                                 if tab_sum else ""))
    if co.value is not None and cr.value is not None:
        check(co.value != cr.value, f"the firmware checksummed itself (FUN_{T.CHECKSUM_FN:08X}): original "
              f"{co.value:#010x}, reworked {cr.value:#010x} - different, as for any changed image; the routine's own "
              f"writes and this value are the only things left out of the comparisons above")
        say("      (the emulated settings drive is empty, so this start goes through the firmware's defaults path, "
            "which is where it checksums itself; a start that finds its settings file was not emulated)")
    elif co.value is not None or cr.value is not None:
        check(False, f"only one of the two images checksummed itself ({co.value} / {cr.value})")
    else:
        say("      the firmware did not checksum itself in this start")
    facts["checksum"] = (co.value, cr.value)
    say(f"      runtime-data flash 0x0807D000..: {mo.flash_writes} program / erase operations by the original, "
        f"{mr.flash_writes} by the reworked image")
    ram_o, ram_r = mo.ram(), mr.ram()
    diff2 = sorted(E.RAM_LO + i for i in range(E.RAM_SIZE) if ram_o[i] != ram_r[i] and not cnt_lo <= E.RAM_LO + i < cnt_hi)
    sums = sorted({a & ~3 for a in diff2})         # the stored checksum is allowed to differ, nothing else
    explained = all(struct.unpack_from("<I", ram_o, a - E.RAM_LO)[0] == co.value and
                    struct.unpack_from("<I", ram_r, a - E.RAM_LO)[0] == cr.value for a in sums)
    check(explained, f"RAM outside the counters (RAM2 included) is identical at this point"
          + (f", except the stored checksum at {', '.join(hex(a) for a in sums)}" if sums and explained else
             "" if not diff2 else f" ({len(diff2)} bytes differ: {', '.join(hex(a) for a in diff2[:8])})"))
    facts["checksum_words"] = sums if explained else []
    say(f"      RAM2 holds {sum(1 for b in ram_r[lo - E.RAM_LO:hi - E.RAM_LO] if b)} bytes that are not 0 in both images "
        f"(the patch's variables){'' if not quick else ': none yet, nothing of the patch has run'}")
    flash_o, flash_r = mo.rd(E.SLOT_END, 0x3000), mr.rd(E.SLOT_END, 0x3000)
    fdiff = [E.SLOT_END + i for i in range(0, 0x3000, 4) if flash_o[i:i + 4] != flash_r[i:i + 4]]
    check(all(struct.unpack_from("<I", flash_o, a - E.SLOT_END)[0] == co.value for a in fdiff),
          "runtime-data flash is identical in both" + (f", except the stored checksum at "
                                                        f"{', '.join(hex(a) for a in fdiff)}" if fdiff else ""))
    # E: commands through the running main loop itself (queued as the USB interrupt would queue them)
    if not quick:
        names16 = [f"r{i}" for i in range(13)] + ["sp", "lr", "pc"]
        snap = [(m.uc.context_save(), m.ram(), m.tick_phase, m.ticks) for m in (mo, mr)]
        for m in (mo, mr):
            del r2[id(m)][:], cnt[id(m)][:]
        del tree[:], tab_reads[:]
        for text in T.END_TO_END:
            res = []
            for m, (ctx, ram, phase, ticks) in zip((mo, mr), snap):
                m.uc.context_restore(ctx)
                m.wr(E.RAM_LO, ram)
                m.tick_phase, m.ticks = phase, ticks
                keep = m.rd(T.SCRATCH, len(text) + 1)
                m.wr(T.SCRATCH, text.encode() + b"\0")
                m.call(E.QUEUE, (T.SCRATCH, 1))
                m.wr(T.SCRATCH, keep)              # (what lay there - the patch's RAM - as it was)
                m.uc.context_restore(ctx)
                at = m.run_ticks(T.LOOP_TOP, {E.CALL_QUERY, E.CALL_SET, T.LOOP_END} | set(E.OTHER_HANDLERS), 50_000_000)
                res.append((at, [canon(v) for v in m.regs()], m.regs()))
            do, dr = ro.digest(), rr.digest()
            at = res[0][0]
            what = {E.CALL_QUERY: f"query handler {res[0][2][0]:#x}", E.CALL_SET: f"setter {res[0][2][1]:#x}",
                    T.LOOP_END: "no handler (end of the loop pass)"}.get(at, E.OTHER_HANDLERS.get(at))
            moved = [names16[i] for i in range(16) if res[0][2][i] != res[1][2][i]]
            check(res[0][:2] == res[1][:2] and do == dr,
                  f"main loop with {text!r} queued: both reach {what}; same blocks and writes; registers that "
                  f"differ by the tree's move: {', '.join(moved) or 'none'}")
        for name, m in (("original", mo), ("reworked", mr)):
            s = stock_r2(m)
            check(not s and not cnt[id(m)], f"{name}: in those runs stock code touches RAM2 {len(s)} times "
                  f"(the patch's code {len(r2[id(m)]) - len(s)}), the counters {len(cnt[id(m)])} times")
        check(len(tab_reads) > 0 and tree and not any(k == "w" for _, k, _, _, _ in tree),
              f"reworked reads the flash table {len(tab_reads)} times; the original reads its tree "
              f"{len(tree)} times and writes it {sum(1 for x in tree if x[1] == 'w')} times")
        for m, (ctx, ram, phase, ticks) in zip((mo, mr), snap):
            m.uc.context_restore(ctx)
            m.wr(E.RAM_LO, ram)
            m.tick_phase, m.ticks = phase, ticks
    ro.close(), rr.close()
    for m, hooks in zip((mo, mr), hw):
        for h in hooks:
            m.uc.hook_del(h)
    for m, h in temp:
        m.uc.hook_del(h)
    return mo, mr, facts


def tree_home(mo, pre, lo, hi):
    """The original's tree back where its image has it (RAM2), its pointers moved back, the five literals as built."""
    data = bytearray(mo.rd(REL, hi - lo))
    for off in range(0, len(data) - 3, 4):
        v = struct.unpack_from("<I", data, off)[0]
        if REL <= v < REL + (hi - lo):
            struct.pack_into("<I", data, off, v - REL + lo)
    mo.wr(lo, data)
    for name in TREE_LITERALS:
        at = getattr(E, name)
        mo.wr(at, pre[at - E.BASE:at - E.BASE + 4])
    mo.image = bytes(pre)


def prove(args, log, out):
    say, check = log.say, log.check
    step = os.path.abspath(args.step) if args.step else (STEP if args.target == "a05" else os.path.join(ROOT, "fw", f"build_{args.target}"))
    name = os.path.relpath(step, ROOT).replace("\\", "/")
    quick = args.quick
    pre = open(os.path.join(step, "mcu_app_pre_scpi.bin"), "rb").read()
    new = open(os.path.join(step, "mcu_app_patched.bin"), "rb").read()
    upp = next((p for p in (os.path.join(step, "Scope.upp"), os.path.join(step, "usb", "Scope.upp")) if os.path.exists(p)),
               os.path.join(step, "Scope.upp"))
    packed = E.load_image(upp)
    say(f"original  {name}/mcu_app_pre_scpi.bin  {len(pre)} bytes, sha256 {hashlib.sha256(pre).hexdigest()[:16]}")
    say(f"reworked  {name}/mcu_app_patched.bin   {len(new)} bytes, sha256 {hashlib.sha256(new).hexdigest()[:16]}")
    check(bytes(packed) == new, f"the package {os.path.relpath(upp, ROOT).replace(chr(92), '/')} holds the reworked image")
    # 0. what the two images are
    if name == "fw/build/step5b":
        a = open(STEP5A, "rb").read()
        d = [i for i in range(len(a)) if a[i] != pre[i]] if len(a) == len(pre) else None
        check(d is not None and 0 < len(d) <= 24 and all(0x30 <= a[i] <= 0x39 and 0x30 <= pre[i] <= 0x39 for i in d),
              f"the original is the image of step 5a (fw/build/step5a/mcu_app_patched.bin) but for {len(d or [])} bytes, all digits of the build number")
    else:
        say("      (the original is this build without its last step, as tools/build_patch.py wrote it; not an image that was on the scope)")
    lo, hi = bp.SCPI_TABLE
    nop = bp.SCPI_NOP[0]
    planned = [(lo, hi), (nop, nop + 4)] + [(x, x + 4) for x in bp.SCPI_LITERALS]
    d = [bp.BASE + i for i in range(len(pre)) if pre[i] != new[i]]
    check(len(pre) == len(new) and d and all(any(x <= i < y for x, y in planned) for i in d),
          f"the reworked image differs from the original in {len(d)} bytes, all in the table {lo:#x}..{hi - 1:#x}, the two literals and the call at {nop:#x}")
    again = bytearray(pre)
    rep = R.apply(again, E.BASE, lo, ignore_refs=[(x, y) for _, _, x, y in bp.REGIONS])
    applied = bytes(again)                          # (the table as ram_scpi.apply makes it, before step 8b)
    # step 8b (the guard, builds from step 44 on): the stand-ins in the empty handlers of the table
    stand, odd = stand_ins(again, new, lo)
    names = {QUERY: "query", SETTER: "setter"}
    if stand:
        check(not odd and all(h & 1 and any(x <= h < y for _, _, x, y in bp.REGIONS) for h in stand.values()),
              "step 8b: where the table has no handler after ram_scpi.apply, the reworked image has one stand-in per kind, "
              "code of the patch: " + ", ".join(f"{names[k]} {h:#x}" for k, h in sorted(stand.items()))
              + (f" ({odd} other handler words differ)" if odd else ""))
        filled = fill_empty(lambda a: struct.unpack_from("<I", again, a - bp.BASE)[0],
                            lambda a, v: struct.pack_into("<I", again, a - bp.BASE, v), lo, stand)
        check(bytes(again) == new, "ram_scpi.apply on the original, then step 8b (" + ", ".join(
            f"{n} empty {names[k]} handlers -> the stand-in" for k, n in sorted(filled.items())) + "), gives the reworked image byte for byte")
        for k, fargs, want in ((SETTER, (E.ARG_BUF,), 2), (QUERY, (), 0)):
            if k in stand:
                ret, r0, w, p = run_stand_in(new, stand[k], fargs)
                check(ret and r0 == want and not w and not p,
                      f"the {names[k]} stand-in {stand[k]:#x} returns {r0:#x} (want {want:#x}: "
                      f"{'refused, status 2' if k == SETTER else 'no reply'}), {w} RAM writes, {p} peripheral accesses")
    else:
        filled = {}
        check(bytes(again) == new and not odd,
              "ram_scpi.apply on the original gives the reworked image byte for byte (no step 8b stand-ins in this build)")
    say(R.format_report(rep))
    ram_lo, ram_hi = rep["freed_ram"][0]["lo"], rep["also_unused"][0]["hi"]
    orig, new = relocated(pre, ram_lo, ram_hi), bytearray(new)
    say(f"\n      the original below builds its tree at {REL:#x} (emulator RAM behind the chip's 64 KB), not at "
        f"{ram_lo:#x}: the five literal words {', '.join(f'{getattr(E, n):#x}' for n in TREE_LITERALS)} moved by "
        f"{REL - ram_lo:+#x} (RAM2 is the patch's; tools/targets/a05.py RAM2)")
    # 1. start-up, twice
    if not quick:
        say("\n-- start-up A: the scope's runtime data, 'upgraded' word set to 1 as the bootloader leaves it --")
        start_up(orig, new, rep, applied, log, quick, E.device_runtime_data(upgraded=1), args.simulate_stock_write, stand, filled)
    say("\n-- start-up B: the scope's runtime data as read over SWD after the V2.5.1 install ('upgraded' word 0) --"
        + ("" if args.target == "a05" else f" (the HDS2202S's, given to both images of {args.target})"))
    mo, mr, facts = start_up(orig, new, rep, applied, log, quick, E.device_runtime_data(), args.simulate_stock_write, stand,
                             filled)
    # 2. dispatch, from the state start-up B ends in, the original's tree where its image has it
    tree_home(mo, pre, ram_lo, ram_hi)
    b = E.tree_bases(pre)
    tree = E.read_tree(mo.rd32, b["nodes"], mo.cstr)
    check(b["nodes"] == ram_lo and same_tree(image_tree(new, lo), tree, ram_lo - lo),
          f"for the dispatch runs the original's tree is back at {ram_lo:#x}, as its image has it: the shipped table's tree"
          + (" (step 8b's stand-ins included, given at start-up B)" if stand else ""))
    cmds = commands.command_set(tree)
    if quick:
        cmds = cmds[::25]
    say("\n-- dispatch (from the main-loop state that start-up B ends in) --")
    mark = len(out)
    ok2, counts = T.compare_dispatch(mo, mr, tree, rep, cmds, out, facts.get("checksum_words", ()))
    print("\n".join(out[mark:]), flush=True)
    log.ok &= ok2


def main():
    global STEP
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--quick", action="store_true", help="a partial proof: start-up B up to the wrapper's end, every 25th command")
    ap.add_argument("--step", metavar="DIR", help="a build folder with mcu_app_pre_scpi.bin, mcu_app_patched.bin, Scope.upp")
    ap.add_argument("--out", metavar="FILE", help="also write everything printed to FILE")
    ap.add_argument("--simulate-stock-write", action="store_true", help="self-test: one stock store into RAM2 (must FAIL)")
    ap.add_argument("--target", default="a05", choices=sorted(set(PROGRAM) | {n for n in bp.targets.names() if n.startswith("o")}), help="the stock program the build is for (default a05)")
    args = ap.parse_args()
    select(args.target)
    out = []
    log = Log(out)
    t0 = time.time()
    try:
        prove(args, log, out)
    except Exception as e:
        log.check(False, f"the proof stopped on {type(e).__name__}: {e}")
        log.say(traceback.format_exc().rstrip())
    log.say(f"\nRESULT: {'PASS' if log.ok else 'FAIL'}  ({time.time() - t0:.0f} s"
            + (", --quick: a partial proof - start-up B only as far as the registers agree after the wrapper (no init, no "
               "main-loop pass: RAM2 in the main loop is not checked), no start-up A, every 25th command; run it without "
               "--quick before an install" if args.quick else "")
            + (", --simulate-stock-write: a self-test, FAIL expected at the RAM2 lines" if args.simulate_stock_write else "")
            + ")")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write("\n".join(out) + "\n")
    return 0 if log.ok else 1


if __name__ == "__main__":
    sys.exit(main())
