"""Emulation tests for the SCPI-tree rework: original image (tree in RAM) against reworked image (tree in
flash), for the stock firmware and for the patched firmware that is installed on the scope.

    python test_equivalence.py [--table 0x0806DF6C] [--quick] [stock|patched ...]

Per image:
  start-up   both images from the reset vector through main's whole init into the main loop (stub
             hardware, 1 ms tick injected, the scope's own runtime data in flash), compared instruction block
             by instruction block and write by write; every access to the freed RAM is logged. Twice: with
             the "upgraded" word of the system block set as after an install, and with the data unchanged.
             (The emulated settings drive is empty, so both starts take the firmware's defaults path, in
             which it checksums itself; see ChecksumWatch.) Then a few commands are queued and the running
             main loop dispatches them.
  dispatch   every command string of commands.py through the firmware's own queue and command loop, stopped
             at the handler entry (handlers are never executed): same stop, same handler, same registers,
             same RAM, same sequence of blocks and writes; no write to the tree in the original, no access at
             all to the freed RAM in the reworked image.
Results go to results/. Exit status 1 if anything differs.
"""
import hashlib
import os
import struct
import sys
import time
from array import array

sys.dont_write_bytecode = True
from unicorn import UC_HOOK_BLOCK, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE
from unicorn import arm_const as A

import commands
import ram_scpi as R
import scpi_emu as E

HERE = os.path.dirname(os.path.abspath(__file__))
LOOP_TOP, LOOP_END = 0x0803D4DE, 0x0803D53A       # main's super-loop: first call, closing branch
STACK_LO, STACK_HI = 0x2000F9E8, 0x2000FDE8       # the 1 KB stack
SCRATCH = E.RAM_LO + E.RAM_SIZE - 0x100           # command text for the queue call (above the stack top)
CHECKSUM_FN = 0x0802FEA4                          # the firmware's checksum over its own flash
LOOP_PASSES = 10
END_TO_END = [":CH1:DISPlay?", ":RUNNing?", ":TRIGger:SINGle:EDGe:LEVel?", ":MEASurement:CH2:NWIDth?",
              ":HORizontal:SCALe 1.0ms", ":DMM:CONFigure:VOLTage?", ":NOSUCH?", ":MEAS?", "*IDN?"]


class Recorder:
    """Running digests of what a machine does: executed blocks, RAM writes, peripheral writes."""

    def __init__(self, m, canon=lambda v: v, quiet=None):
        self.m, self.canon, self.quiet = m, canon, quiet
        self.blocks, self.writes, self.pwrites = array("I"), array("I"), array("I")
        self.n = [0, 0, 0]
        self.h = [hashlib.sha256() for _ in range(3)]
        uc = m.uc
        self.hooks = [uc.hook_add(UC_HOOK_BLOCK, self._block),
                      uc.hook_add(UC_HOOK_MEM_WRITE, self._write, begin=E.RAM_LO, end=E.RAM_LO + E.RAM_SIZE - 1),
                      uc.hook_add(UC_HOOK_MEM_WRITE, self._pwrite, begin=0x40000000, end=0xEFFFFFFF)]

    def _block(self, uc, addr, size, _):
        self.blocks.append(addr)
        if len(self.blocks) >= 1 << 18:
            self._flush(0, self.blocks)

    def _write(self, uc, access, addr, size, value, _):
        if self.quiet and self.quiet.inside:
            return
        v = value & 0xFFFFFFFF
        self.writes.extend((uc.reg_read(A.UC_ARM_REG_PC), addr, size, self.canon(v) if size == 4 else v))
        if len(self.writes) >= 1 << 18:
            self._flush(1, self.writes)

    def _pwrite(self, uc, access, addr, size, value, _):
        if self.quiet and self.quiet.inside:
            return
        v = value & 0xFFFFFFFF
        self.pwrites.extend((uc.reg_read(A.UC_ARM_REG_PC), addr, size, self.canon(v) if size == 4 else v))
        if len(self.pwrites) >= 1 << 18:
            self._flush(2, self.pwrites)

    def _flush(self, i, arr):
        self.h[i].update(arr.tobytes())
        self.n[i] += len(arr) // (1 if i == 0 else 4)
        del arr[:]

    def digest(self):
        """(blocks, RAM writes, peripheral writes) as (count, hash) each, up to now."""
        for i, arr in enumerate((self.blocks, self.writes, self.pwrites)):
            self._flush(i, arr)
        return tuple((n, h.hexdigest()[:16]) for n, h in zip(self.n, self.h))

    def close(self):
        for h in self.hooks:
            self.m.uc.hook_del(h)


class ChecksumWatch:
    """The firmware checksums its own flash (FUN_0802FEA4: application slot + FPGA flash; About page, and
    stored in the system block on the first start after an install). Two different images must give two
    different values. This marks the time a machine spends inside that routine and keeps the result, so the
    comparison can leave out exactly that: the routine's own writes, and the value wherever it is stored."""

    def __init__(self, m):
        self.inside, self.value = False, None
        self.hooks = [m.uc.hook_add(UC_HOOK_BLOCK, self._enter, begin=CHECKSUM_FN, end=CHECKSUM_FN)]
        for site in R.find_callers(m.image, E.BASE, [CHECKSUM_FN])[CHECKSUM_FN]:
            self.hooks.append(m.uc.hook_add(UC_HOOK_BLOCK, self._leave, begin=site + 4, end=site + 4))

    def _enter(self, uc, addr, size, _):
        self.inside = True

    def _leave(self, uc, addr, size, _):
        if self.inside:
            self.inside, self.value = False, uc.reg_read(A.UC_ARM_REG_R0)


def run_lockstep(mo, mr, start, stops, budget):
    """Both machines to the same stop with the tick; returns the stop address (must be the same)."""
    a = mo.run_ticks(start, stops, budget)
    b = mr.run_ticks(start, stops, budget)
    if a != b:
        raise AssertionError(f"machines stopped at different places: {a:#x} / {b:#x}")
    return a


def compare_start_up(orig, new, rep, out, quick=False, runtime=None):
    """Returns (ok, machines at the main-loop top after the passes, facts dict)."""
    lo, hi = rep["freed_ram"][0]["lo"], rep["also_unused"][0]["hi"]
    cnt_lo, cnt_hi = rep["also_unused"][1]["lo"], rep["also_unused"][1]["hi"]
    tab_lo, tab_hi, delta = rep["table"]["addr"], rep["table"]["end"], rep["table"]["delta"]
    ok = True
    facts = {}

    def say(text):
        out.append(text)
        print(text, flush=True)

    def check(cond, text):
        nonlocal ok
        ok &= bool(cond)
        say(("ok    " if cond else "FAIL  ") + text)

    mo, mr = E.Machine(orig, runtime=runtime), E.Machine(new, runtime=runtime)
    co, cr = ChecksumWatch(mo), ChecksumWatch(mr)

    def canon(v):                                  # what a value of the reworked machine is in the original
        if tab_lo <= v < tab_hi:
            return v - delta
        return co.value if v == cr.value and cr.value is not None else v
    ro, rr = Recorder(mo, quiet=co), Recorder(mr, canon, cr)
    acc = {id(mo): [], id(mr): []}                 # accesses to the tree block and the counters
    temp = []                                      # (machine, hook) to remove at the end
    for m in (mo, mr):
        temp.append((m, m.watch(lo, hi, acc[id(m)])))
        temp.append((m, m.watch(cnt_lo, cnt_hi, acc[id(m)])))
    tab_reads, tab_sum = [], []                    # reads of the flash table: by code / by the checksum routine

    def table_read(uc, access, addr, size, value, _):
        (tab_sum if cr.inside else tab_reads).append((mr.pc, "r", addr, size, 0))
    temp.append((mr, mr.uc.hook_add(UC_HOOK_MEM_READ, table_read, begin=tab_lo, end=tab_hi - 1)))
    # A: reset vector .. the wrapper's first instruction
    for m in (mo, mr):
        E.start_up(m, stop=E.WRAPPER)
    da, db = ro.digest(), rr.digest()
    check(da == db, f"reset .. wrapper entry: identical ({da[0][0]} blocks, {da[1][0]} RAM writes, "
          f"{da[2][0]} peripheral writes)")
    for name, m in (("original", mo), ("reworked", mr)):
        a = acc[id(m)]
        zero = [x for x in a if lo <= x[2] < hi]
        pcs = sorted({x[0] for x in zero})
        check(all(k == "w" and v == 0 for _, k, _, _, v in zero) and len(pcs) <= 4,
              f"{name}: before the wrapper the block {lo:#x}..{hi:#x} is only written, with 0: {len(zero)} writes "
              f"from pc {', '.join(hex(p) for p in pcs)} (C library .bss clear); "
              f"counters: {[(hex(x[2]), x[1], x[4]) for x in a if cnt_lo <= x[2] < cnt_hi]}")
        facts[name + "_zero_writes"] = len(zero)
        del a[:]
    hw = E.hardware_answers(mo), E.hardware_answers(mr)
    # B: through the wrapper
    for m in (mo, mr):
        m.run(E.WRAPPER, {E.WRAPPER_RET})
    bo, br = acc[id(mo)][:], acc[id(mr)][:]
    check(not br and not tab_reads, f"reworked: wrapper (push; nop; nop) touches neither the block nor the table "
          f"({len(br)} accesses)")
    say(f"      original: builder makes {sum(1 for x in bo if x[1] == 'w')} writes / "
        f"{sum(1 for x in bo if x[1] == 'r')} reads in block and counters")
    regs_o, regs_r = mo.regs(), mr.regs()
    xo, xr = mo.uc.reg_read(A.UC_ARM_REG_XPSR), mr.uc.reg_read(A.UC_ARM_REG_XPSR)
    names = [f"r{i}" for i in range(13)] + ["sp", "lr", "pc"]
    differ = [names[i] for i in range(16) if regs_o[i] != regs_r[i]] + (["xpsr"] if xo != xr else [])
    check(set(differ) <= {"r0", "r1", "r2", "r3", "r12", "lr", "xpsr"},
          f"at the wrapper's pop only caller-saved registers differ: {', '.join(differ) or 'none'}")
    ram_o, ram_r = mo.ram(), mr.ram()
    diff = {E.RAM_LO + i for i in range(E.RAM_SIZE) if ram_o[i] != ram_r[i]}
    sp = regs_o[13]
    elsewhere = sorted(a for a in diff if not (lo <= a < hi or cnt_lo <= a < cnt_hi or STACK_LO <= a < sp))
    dead_stack = {a for a in diff if STACK_LO <= a < sp}
    check(not elsewhere, f"RAM differs only in the block ({sum(1 for a in diff if lo <= a < hi)} bytes), the "
          f"counters ({sum(1 for a in diff if cnt_lo <= a < cnt_hi)}) and dead stack below sp "
          f"({len(dead_stack)} bytes, {min(dead_stack, default=0):#x}..{max(dead_stack, default=0) + 1:#x})")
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
    for a in (acc[id(mo)], acc[id(mr)]):
        del a[:]
    # from here on everything both machines do is compared (the builder's own blocks and writes are behind us)
    ro.close(), rr.close()
    ro, rr = Recorder(mo, quiet=co), Recorder(mr, canon, cr)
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
    facts["converge_steps"] = steps
    do, dr = ro.digest(), rr.digest()
    check(do == dr, f"those {steps} instructions write the same in both: {do[1][0]} RAM writes, "
          f"{do[2][0]} peripheral writes")
    # D: the rest of main's init, then the main loop
    t = time.perf_counter()
    pc = mo.pc
    marks = [(0x0803D4B6, "FUN_0803F250 returned"), (0x0803D4D8, "init calls done"), (LOOP_TOP, "main loop reached")]
    if quick:
        marks = marks[:0]
    for mark, what in marks:
        pc = run_lockstep(mo, mr, pc, {mark}, 2_000_000_000)
        do, dr = ro.digest(), rr.digest()
        check(do == dr, f"{what} (pc {mark:#010x}): identical since the registers agreed: {do[0][0]} blocks, "
              f"{do[1][0]} RAM writes, {do[2][0]} peripheral writes, {mo.ticks} ticks [{time.perf_counter() - t:.0f} s]")
    if not quick:
        for _ in range(LOOP_PASSES):
            run_lockstep(mo, mr, LOOP_TOP, {LOOP_END}, 200_000_000)
            run_lockstep(mo, mr, LOOP_END, {LOOP_TOP}, 100)
        do, dr = ro.digest(), rr.digest()
        check(do == dr, f"{LOOP_PASSES} passes of the main loop: identical: {do[0][0]} blocks, {do[1][0]} RAM writes, "
              f"{do[2][0]} peripheral writes, {mo.ticks} ticks")
        facts["blocks"], facts["ram_writes"], facts["periph_writes"] = do[0][0], do[1][0], do[2][0]
    for name, m in (("original", mo), ("reworked", mr)):
        a = acc[id(m)]
        check(not a, f"{name}: accesses to block and counters after the wrapper, through init and main loop: {len(a)}"
              + (f" e.g. pc {a[0][0]:#x} {a[0][1]} {a[0][2]:#x}" if a else ""))
        check(not stale[id(m)], f"{name}: reads of dead stack bytes that differed: {len(stale[id(m)])}")
    check(not tab_reads, f"reworked: reads of the flash table during start-up and idle main loop: {len(tab_reads)}"
          + (f" (plus {len(tab_sum)} by the checksum routine, which reads the whole application slot)"
             if tab_sum else ""))
    if co.value is not None and cr.value is not None:
        check(co.value != cr.value, f"the firmware checksummed itself (FUN_{CHECKSUM_FN:08X}): original "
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
    diff2 = sorted(E.RAM_LO + i for i in range(E.RAM_SIZE) if ram_o[i] != ram_r[i]
                   and not (lo <= E.RAM_LO + i < hi or cnt_lo <= E.RAM_LO + i < cnt_hi))
    sums = sorted({a & ~3 for a in diff2})         # the stored checksum is allowed to differ, nothing else
    explained = all(struct.unpack_from("<I", ram_o, a - E.RAM_LO)[0] == co.value and
                    struct.unpack_from("<I", ram_r, a - E.RAM_LO)[0] == cr.value for a in sums)
    check(explained, f"RAM outside block and counters is identical at this point"
          + (f", except the stored checksum at {', '.join(hex(a) for a in sums)}" if sums else
             f" ({len(diff2)} bytes differ)"))
    facts["checksum_words"] = sums if explained else []
    flash_o, flash_r = mo.rd(E.SLOT_END, 0x3000), mr.rd(E.SLOT_END, 0x3000)
    fdiff = [E.SLOT_END + i for i in range(0, 0x3000, 4) if flash_o[i:i + 4] != flash_r[i:i + 4]]
    check(all(struct.unpack_from("<I", flash_o, a - E.SLOT_END)[0] == co.value for a in fdiff),
          "runtime-data flash is identical in both" + (f", except the stored checksum at "
                                                        f"{', '.join(hex(a) for a in fdiff)}" if fdiff else ""))
    blk = mr.rd(lo, hi - lo)
    check(blk == bytes(hi - lo), f"reworked: the freed block {lo:#x}..{hi:#x} still holds the zeros of the .bss clear")
    # E: commands through the running main loop itself (queued as the USB interrupt would queue them)
    if not quick:
        names16 = [f"r{i}" for i in range(13)] + ["sp", "lr", "pc"]
        snap = [(m.uc.context_save(), m.ram(), m.tick_phase, m.ticks) for m in (mo, mr)]
        for text in END_TO_END:
            res = []
            for m, (ctx, ram, phase, ticks) in zip((mo, mr), snap):
                m.uc.context_restore(ctx)
                m.wr(E.RAM_LO, ram)
                m.tick_phase, m.ticks = phase, ticks
                m.wr(SCRATCH, text.encode() + b"\0")
                m.call(E.QUEUE, (SCRATCH, 1))
                m.wr(SCRATCH, bytes(len(text) + 1))
                m.uc.context_restore(ctx)
                at = m.run_ticks(LOOP_TOP, {E.CALL_QUERY, E.CALL_SET, LOOP_END} | set(E.OTHER_HANDLERS), 50_000_000)
                res.append((at, [canon(v) for v in m.regs()], m.regs()))
            do, dr = ro.digest(), rr.digest()
            at = res[0][0]
            what = {E.CALL_QUERY: f"query handler {res[0][2][0]:#x}", E.CALL_SET: f"setter {res[0][2][1]:#x}",
                    LOOP_END: "no handler (end of the loop pass)"}.get(at, E.OTHER_HANDLERS.get(at))
            moved = [names16[i] for i in range(16) if res[0][2][i] != res[1][2][i]]
            check(res[0][:2] == res[1][:2] and do == dr,
                  f"main loop with {text!r} queued: both reach {what}; same blocks and writes; registers that "
                  f"differ by the tree's move: {', '.join(moved) or 'none'}")
        a = acc[id(mr)]
        check(not a, f"reworked: accesses to the freed block and the counters in those runs: {len(a)}")
        check(len(tab_reads) > 0 and not any(k == "w" for _, k, _, _, _ in acc[id(mo)]),
              f"reworked reads the flash table {len(tab_reads)} times; the original reads the tree "
              f"{len(acc[id(mo)])} times and writes it 0 times")
        for m, (ctx, ram, phase, ticks) in zip((mo, mr), snap):
            m.uc.context_restore(ctx)
            m.wr(E.RAM_LO, ram)
    ro.close(), rr.close()
    for m, hooks in zip((mo, mr), hw):
        for h in hooks:
            m.uc.hook_del(h)
    for m, h in temp:
        m.uc.hook_del(h)
    return ok, mo, mr, facts


class Runner:
    """One machine prepared for dispatch runs: snapshot, per-run logs."""

    def __init__(self, m, block, counters, table=None, canon=lambda v: v, extra=()):
        self.m, self.canon = m, canon
        self.extra = []
        self.ctx = m.uc.context_save()
        self.ram0 = m.ram()
        self.sp0 = struct.unpack_from("<I", m.image, 0)[0]
        self.blocks, self.writes, self.tree, self.tab, self.stale = [], [], [], [], []
        self.fresh = set()
        uc = m.uc
        uc.hook_add(UC_HOOK_BLOCK, lambda u, a, s, _: self.blocks.append(a))
        uc.hook_add(UC_HOOK_MEM_WRITE, self._write, begin=E.RAM_LO, end=E.RAM_LO + E.RAM_SIZE - 1)
        uc.hook_add(UC_HOOK_MEM_READ, self._stack_read, begin=STACK_LO, end=STACK_HI - 1)
        m.watch(block[0], block[1], self.tree)
        m.watch(counters[0], counters[1], self.tree)
        if table:
            m.watch(table[0], table[1], self.tab, writes=False)
        for a in extra:
            m.watch(a, a + 4, self.extra)

    def _write(self, uc, access, addr, size, value, _):
        v = value & 0xFFFFFFFF
        self.writes.append((uc.reg_read(A.UC_ARM_REG_PC), addr, size, self.canon(v) if size == 4 else v))
        if STACK_LO <= addr < STACK_HI:
            self.fresh.update(range(addr, addr + size))

    def _stack_read(self, uc, access, addr, size, value, _):
        if not all(a in self.fresh for a in range(addr, addr + size)):
            self.stale.append((uc.reg_read(A.UC_ARM_REG_PC), addr))

    def run(self, raw, source=1):
        m = self.m
        m.uc.context_restore(self.ctx)
        m.wr(E.RAM_LO, self.ram0)
        m.periph_reads = m.periph_writes = 0
        m.wr(SCRATCH, raw + b"\0")
        for lst in (self.blocks, self.writes, self.tree, self.tab, self.stale, self.extra):
            del lst[:]
        self.fresh.clear()
        for n in range(13):
            m.set_reg(n, 0xC0DE0000 + n)
        m.uc.reg_write(A.UC_ARM_REG_XPSR, 0x01000000)
        m.set_reg(13, self.sp0)
        at = m.call(E.QUEUE, (SCRATCH, source), max_insns=200_000)
        assert at == E.TRAP
        m.wr(SCRATCH, bytes(len(raw) + 1))
        self.fresh.clear()
        queued = sum(m.rd32(E.PARSER_STATE + E.SLOT_SIZE * s + E.SLOT_READY) == 1 for s in range(10))
        for n in range(13):
            m.set_reg(n, 0xC0DE0100 + n)
        m.uc.reg_write(A.UC_ARM_REG_XPSR, 0x01000000)
        m.set_reg(13, self.sp0)
        at = m.call(E.CMD_LOOP, (), {E.CALL_QUERY, E.CALL_SET} | set(E.OTHER_HANDLERS), max_insns=2_000_000)
        if at == E.CALL_QUERY:
            stop, handler = "query", m.reg(0)
        elif at == E.CALL_SET:
            stop, handler = "set", m.reg(1)
        elif at == E.TRAP:
            stop, handler = "return", 0
        else:
            stop, handler = E.OTHER_HANDLERS[at], at | 1
        return {"stop": stop, "handler": handler, "queued": queued, "regs": m.regs(),
                "xpsr": m.uc.reg_read(A.UC_ARM_REG_XPSR), "ram": m.ram(),
                "status": struct.unpack("<H", m.rd(E.PARSER_STATE + E.OFF_STATUS, 2))[0],
                "arg": m.cstr(E.ARG_BUF, 56), "periph": m.periph_reads + m.periph_writes,
                "blocks": list(self.blocks), "writes": list(self.writes), "tree": list(self.tree),
                "tab": list(self.tab), "stale": list(self.stale), "extra": len(self.extra)}


def compare_dispatch(mo, mr, tree, rep, cmds, out, extra=()):
    lo, hi = rep["freed_ram"][0]["lo"], rep["also_unused"][0]["hi"]
    cnt = (rep["also_unused"][1]["lo"], rep["also_unused"][1]["hi"])
    tab_lo, tab_hi, delta = rep["table"]["addr"], rep["table"]["end"], rep["table"]["delta"]
    canon = lambda v: v - delta if tab_lo <= v < tab_hi else v
    ro = Runner(mo, (lo, hi), cnt, extra=extra)
    rr = Runner(mr, (lo, hi), cnt, (tab_lo, tab_hi), canon, extra)
    nodes = tree["nodes"]
    c = {"commands": 0, "mismatch": 0, "orig_tree_writes": 0, "orig_tree_reads": 0, "orig_counter_accesses": 0,
         "new_block_accesses": 0, "new_table_reads": 0, "peripheral_accesses": 0, "stale_stack_reads": 0,
         "oracle_checked": 0, "oracle_wrong": 0, "handlers_reached": set(), "null_calls": 0,
         "reg_relocated": {}, "not_queued": 0, "checksum_word_accesses": 0}
    stops = {}
    bad = []
    t = time.perf_counter()
    for raw, kind, expect in cmds:
        for source in ((1, 0) if c["commands"] % 7 == 0 else (1,)):
            a, b = ro.run(raw, source), rr.run(raw, source)
            c["commands"] += 1
            why = []
            if (a["stop"], a["handler"], a["queued"], a["status"]) != (b["stop"], b["handler"], b["queued"], b["status"]):
                why.append(f"stop {a['stop']} {a['handler']:#x} / {b['stop']} {b['handler']:#x}")
            for i, (x, y) in enumerate(zip(a["regs"], b["regs"])):
                if x != y:
                    if canon(y) == x:
                        c["reg_relocated"][i] = c["reg_relocated"].get(i, 0) + 1
                    else:
                        why.append(f"r{i} {x:#x} / {y:#x}")
            if a["xpsr"] != b["xpsr"]:
                why.append("flags")
            if a["blocks"] != b["blocks"]:
                why.append("path (executed blocks)")
            if a["writes"] != b["writes"]:
                why.append("RAM writes")
            ra, rb = bytearray(a["ram"]), bytearray(b["ram"])
            for r in (ra, rb):
                r[lo - E.RAM_LO:hi - E.RAM_LO] = bytes(hi - lo)
                r[cnt[0] - E.RAM_LO:cnt[1] - E.RAM_LO] = bytes(cnt[1] - cnt[0])
                for x in extra:
                    r[x - E.RAM_LO:x - E.RAM_LO + 4] = bytes(4)
            if ra != rb:                                   # a pushed tree pointer is the only allowed difference
                for off in range(STACK_LO - E.RAM_LO, STACK_HI - E.RAM_LO, 4):
                    v = struct.unpack_from("<I", rb, off)[0]
                    struct.pack_into("<I", rb, off, canon(v))
                if ra != rb:
                    why.append("RAM contents")
            # the reworked image reads the table where the original reads the tree, same values
            ta = [(pc, k, addr, size, v) for pc, k, addr, size, v in a["tree"]]
            tb = [(pc, "r", addr - delta, size, canon(v) if size == 4 else v) for pc, k, addr, size, v in b["tab"]]
            if any(k == "w" for _, k, _, _, _ in ta):
                c["orig_tree_writes"] += sum(k == "w" for _, k, _, _, _ in ta)
                why.append("original writes the tree")
            if any(cnt[0] <= x[2] < cnt[1] for x in ta):
                c["orig_counter_accesses"] += 1
                why.append("original touches the counters")
            if ta != tb:
                why.append("tree reads differ from table reads")
            c["orig_tree_reads"] += len(ta)
            c["new_table_reads"] += len(tb)
            if b["tree"]:
                c["new_block_accesses"] += len(b["tree"])
                why.append(f"reworked image touches the freed RAM at pc {b['tree'][0][0]:#x}")
            if a["extra"] or b["extra"]:
                c["checksum_word_accesses"] += a["extra"] + b["extra"]
                why.append("the stored checksum is accessed")
            if a["periph"] or b["periph"]:
                c["peripheral_accesses"] += a["periph"] + b["periph"]
                why.append("peripheral access")
            if a["stale"] or b["stale"]:
                c["stale_stack_reads"] += len(a["stale"]) + len(b["stale"])
                why.append(f"read of stack not written in this run, pc {(a['stale'] or b['stale'])[0][0]:#x}")
            if expect is not None:
                c["oracle_checked"] += 1
                mode, idx = expect
                want = nodes[idx]["query" if mode == "query" else "setter"]
                if (a["stop"], a["handler"]) != (mode, want):
                    c["oracle_wrong"] += 1
                    why.append(f"expected {mode} handler {want:#x} of node {idx} ({nodes[idx]['path']})")
            key = a["stop"] if a["stop"] != "return" else (
                f"return, status {a['status']}" if a["queued"] else "not queued (length / first character)")
            if a["stop"] in ("query", "set"):
                if a["handler"]:
                    c["handlers_reached"].add((a["stop"], a["handler"]))
                else:
                    key += " -> NULL handler (the device would fault)"
                    c["null_calls"] += 1
            stops[key] = stops.get(key, 0) + 1
            if why:
                c["mismatch"] += 1
                bad.append((raw, source, why))
    names = [f"r{i}" for i in range(13)] + ["sp", "lr", "pc"]
    out.append(f"dispatch: {c['commands']} command runs per image ({len(cmds)} strings; every 7th also from the "
               f"USART source) in {time.perf_counter() - t:.0f} s")
    for k in sorted(stops, key=lambda k: -stops[k]):
        out.append(f"   {stops[k]:6}  {k}")
    all_handlers = {("query", n["query"]) for i, n in nodes.items() if i and n["query"]} | \
                   {("set", n["setter"]) for i, n in nodes.items() if i and n["setter"]}
    out.append(f"   handler entries reached: {len(c['handlers_reached'])} of {len(all_handlers)} in the tree"
               f" (missing: {sorted(hex(h) for _, h in all_handlers - c['handlers_reached'])})")
    out.append(f"   oracle (tree walk in Python): {c['oracle_checked']} runs checked, {c['oracle_wrong']} wrong")
    out.append(f"   registers that differ only by the tree's move: "
               f"{', '.join(f'{names[i]} in {n} runs' for i, n in sorted(c['reg_relocated'].items())) or 'none'}")
    out.append(f"   original: {c['orig_tree_reads']} reads of the tree, {c['orig_tree_writes']} writes, "
               f"{c['orig_counter_accesses']} runs touching the counters")
    out.append(f"   reworked: {c['new_table_reads']} reads of the flash table, {c['new_block_accesses']} accesses to the "
               f"freed RAM")
    out.append(f"   peripheral accesses: {c['peripheral_accesses']}; reads of stale stack: {c['stale_stack_reads']}"
               + (f"; accesses to the stored checksum ({', '.join(hex(a) for a in extra)}, the one RAM word that "
                  f"differs between the two base states): {c['checksum_word_accesses']}" if extra else ""))
    import static_scan
    verdicts = {}
    for h in sorted({n["query"] for i, n in nodes.items() if i and n["query"]}):
        verdicts.setdefault(static_scan.first_use(mo.image, E.BASE, h & ~1, 1), []).append(h)
    out.append("   r1 at the entry of the query handlers (it holds the node address, which moved): "
               + "; ".join(f"{v}: {len(hs)}" for v, hs in sorted(verdicts.items()))
               + "".join(f"\n      [{v}: {', '.join(hex(h & ~1) for h in hs)}]" for v, hs in sorted(verdicts.items())
                         if v not in ("written before any read", "never read")))
    live = {r: static_scan.first_use(mo.image, E.BASE, E.MAIN_AFTER_WRAPPER, r) for r in (0, 1, 2, 3, 12, "flags")}
    out.append("   static, at main's instruction after the wrapper call (what the skipped builder left differs): "
               + "; ".join(f"{'r' + str(r) if r != 'flags' else r}: {v}" for r, v in live.items()))
    c["after_wrapper"] = live
    c["r1"] = {v: len(hs) for v, hs in verdicts.items()}
    out.append(f"   MISMATCHES: {c['mismatch']}")
    for raw, source, why in bad[:40]:
        out.append(f"      {raw!r} (source {source}): {'; '.join(why)}")
    return c["mismatch"] == 0 and c["oracle_wrong"] == 0, c


def test_image(name, path, table_addr, quick):
    out = [f"==== {name}: {os.path.relpath(path, E.ROOT)} ===="]
    print(out[0], flush=True)
    orig = E.load_image(path)
    new = bytearray(orig)
    rep = R.apply(new, E.BASE, table_addr)
    out.append(R.format_report(rep))
    ok = True
    # A. the bootloader has set the "upgraded" word of the system block, as after an install
    if not quick:
        title = "-- start-up A: the scope's runtime data, 'upgraded' word set to 1 as the bootloader leaves it --"
        out += ["", title]
        print(title, flush=True)
        ok1, _, _, _ = compare_start_up(orig, new, rep, out, quick, E.device_runtime_data(upgraded=1))
        ok &= ok1
    # B. the runtime data unchanged; the dispatch runs use the state this start ends in
    title = "-- start-up B: the scope's runtime data as read over SWD after the V2.5.1 install ('upgraded' word 0) --"
    out += ["", title]
    print(title, flush=True)
    ok1, mo, mr, facts = compare_start_up(orig, new, rep, out, quick, E.device_runtime_data())
    ok &= ok1
    b = E.tree_bases(orig)
    tree = E.read_tree(mo.rd32, b["nodes"], mo.cstr)       # the tree as the original holds it in RAM now
    cmds = commands.command_set(tree)
    if quick:
        cmds = cmds[::25]
    out += ["", "-- dispatch (from the main-loop state that start-up B ends in) --"]
    mark = len(out) - 1
    ok2, counts = compare_dispatch(mo, mr, tree, rep, cmds, out, facts.get("checksum_words", ()))
    print(chr(10).join(out[mark:]), flush=True)
    return ok and ok2, out, counts, facts


def main():
    args = sys.argv[1:]
    quick = "--quick" in args
    table = int(args[args.index("--table") + 1], 16) if "--table" in args else 0x0806DF6C
    which = [a for a in args if a in ("stock", "patched")] or ["stock", "patched"]
    os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
    all_ok = True
    for name in which:
        ok, out, counts, facts = test_image(name, E.STOCK_BIN if name == "stock" else E.PATCHED_UPP, table, quick)
        all_ok &= ok
        out.append(f"\nRESULT {name}: {'PASS' if ok else 'FAIL'}")
        print(out[-1], flush=True)
        if not quick:
            with open(os.path.join(HERE, "results", f"equivalence_{name}.txt"), "w", encoding="utf-8") as f:
                f.write("\n".join(out) + "\n")
    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
