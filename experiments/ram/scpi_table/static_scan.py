"""Static search of an application image for code that can reach a RAM range (here: the SCPI tree).

How an address inside the range can come to exist in a register, and what this scan does about it:

  literal pool      every word of the image (any even offset) that some pc-relative ldr reads and whose
                    value is a RAM address at or below the range: found by decoding, not by guessing
                    where code is. Words nobody loads are listed separately ("lookalikes").
  movw / movt       every movt #0x2000.. in the image is listed (the stock image has none).
  base + offset     from every such load the value is followed through the code (walk below): immediate
                    offsets, add / sub, register copies, post / pre-increment. Every memory access whose
                    address is then known is checked against the range.
  not resolved      whatever the walk cannot follow is reported, not dropped: an unknown index register
                    (arrays), a pointer passed to a function, stored to memory, returned, or combined with
                    an unknown value. These are the places where the proof is incomplete.
  not visible here  pointers that only exist at run time (read from RAM, from a peripheral, from a stack
                    frame), sp-relative accesses, DMA. The dynamic tests cover what they can of those.

    python static_scan.py [image.bin | package.upp]      -> report for the tree's RAM block
"""
import struct
import sys

import capstone
from capstone import arm_const as C

RAM_LO, RAM_HI = 0x20000000, 0x20010000
# code regions of the installed patch (fw/link.ld); everything else above 0x08047600 is tables, fonts, strings
PATCH_CODE = [(0x0804A498, 0x0804D7A0), (0x0804E404, 0x08050B60), (0x080627D0, 0x08063FA8), (0x08064EF4, 0x0806EB34)]
INVERSE = {C.ARM_CC_EQ: C.ARM_CC_NE, C.ARM_CC_HS: C.ARM_CC_LO, C.ARM_CC_MI: C.ARM_CC_PL,
           C.ARM_CC_VS: C.ARM_CC_VC, C.ARM_CC_HI: C.ARM_CC_LS, C.ARM_CC_GE: C.ARM_CC_LT,
           C.ARM_CC_GT: C.ARM_CC_LE}
INVERSE.update({v: k for k, v in INVERSE.items()})
REGS = {C.ARM_REG_R0 + i: i for i in range(13)}
REGS.update({C.ARM_REG_SP: 13, C.ARM_REG_LR: 14, C.ARM_REG_PC: 15})
SIZES = {"b": 1, "h": 2, "d": 8}


def literal_loads(image, base):
    """{literal address: [pc-relative ldr instructions that read it]}; every even offset is tried."""
    out = {}
    n = len(image) // 2
    ops = struct.unpack_from(f"<{n}H", image, 0)
    for i, op in enumerate(ops):
        a = base + 2 * i
        if (op & 0xF800) == 0x4800:
            out.setdefault(((a + 4) & ~3) + (op & 0xFF) * 4, []).append(a)
        elif op in (0xF8DF, 0xF85F) and i + 1 < n:
            imm = ops[i + 1] & 0xFFF
            out.setdefault(((a + 4) & ~3) + (imm if op == 0xF8DF else -imm), []).append(a)
    return out


def movt_ram(image, base):
    """Addresses of `movt rd, #imm16` with imm16 in 0x2000..0x2001 (upper half of a RAM address)."""
    out = []
    n = len(image) // 2
    ops = struct.unpack_from(f"<{n}H", image, 0)
    for i in range(n - 1):
        h1, h2 = ops[i], ops[i + 1]
        if (h1 & 0xFBF0) == 0xF2C0 and not h2 & 0x8000:
            imm = ((h1 & 0xF) << 12) | (((h1 >> 10) & 1) << 11) | (((h2 >> 12) & 7) << 8) | (h2 & 0xFF)
            if imm in (0x2000, 0x2001):
                out.append(base + 2 * i)
    return out


class Walker:
    """Follows constants through straight code, branches and IT blocks.

    A walk starts at an instruction that loads a constant K. Registers whose value derives from K are
    "tainted"; the walk follows every path until no tainted register is left, the function returns, or
    the step budget is used up (reported). Plain immediates met on the way are tracked too, so that an
    index register that was just loaded with a number is resolved.
    """

    def __init__(self, image, base, lo, hi):
        self.image, self.base, self.lo, self.hi = bytes(image), base, lo, hi
        self.md = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB | capstone.CS_MODE_MCLASS)
        self.md.detail = True
        self.cache = {}

    # -- decoding ---------------------------------------------------------------------------
    def decode(self, addr):
        """(instruction, condition) at addr; IT blocks are decoded as a whole so conditions are right."""
        hit = self.cache.get(addr)
        if hit is not None or addr in self.cache:
            return hit
        off = addr - self.base
        if off < 0 or off + 2 > len(self.image):
            self.cache[addr] = None
            return None
        op = struct.unpack_from("<H", self.image, off)[0]
        count = 1
        if (op & 0xFF00) == 0xBF00 and op & 0xF:                 # IT: 1..4 conditional instructions follow
            mask = op & 0xF
            count = 5 - (mask & -mask).bit_length() + 1
        got = list(self.md.disasm(self.image[off:off + 4 * count + 4], addr, count))
        if len(got) < count:                                     # undecodable: forget any IT state
            self.md = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB | capstone.CS_MODE_MCLASS)
            self.md.detail = True
            self.cache[addr] = None
            return None
        for ins in got:
            self.cache[ins.address] = ins
        return got[0]

    def word(self, addr):
        off = addr - self.base
        if 0 <= off <= len(self.image) - 4:
            return struct.unpack_from("<I", self.image, off)[0]
        return None

    # -- one walk ---------------------------------------------------------------------------
    def walk(self, start, budget=4000):
        """Returns list of findings (kind, pc, detail...):
        ("access", pc, 'r'|'w', address, size)      resolved access of a tainted pointer (any address)
        ("unresolved", pc, why, value)              tainted value used in a way that is not followed
        """
        found = []
        seen = set()
        visits = {}
        todo = [(start, (), ())]                                # (pc, state items, flag facts)
        steps = 0
        first = True
        while todo:
            pc, st_items, facts_items = todo.pop()
            visits[pc] = visits.get(pc, 0) + 1
            if visits[pc] > 6:                                   # a loop that counts: forget plain numbers
                st_items = tuple(i for i in st_items if i[1][1])
                facts_items = ()
            key = (pc, st_items, facts_items)
            if key in seen:
                continue
            seen.add(key)
            state, facts = dict(st_items), dict(facts_items)
            if not first and not any(t for _, t in state.values()):
                continue                                         # nothing tainted left on this path
            if visits[pc] > 40:                                  # the pointer itself changes in a loop
                for v, t in state.values():
                    if t:
                        found.append(("unresolved", pc, "pointer stepped in a loop", v))
                continue
            steps += 1
            if steps > budget:
                found.append(("unresolved", pc, "walk budget used up", 0))
                break
            ins = self.decode(pc)
            if ins is None:
                found.append(("unresolved", pc, "undecodable instruction while a pointer is live", 0))
                continue
            nxt = pc + ins.size
            mn = ins.mnemonic
            if mn.startswith("it") and len(mn) <= 5 and ins.id == C.ARM_INS_IT:
                todo.append((nxt, st_items, facts_items))
                continue
            cc = ins.cc
            is_branch = ins.id in (C.ARM_INS_B, C.ARM_INS_BX, C.ARM_INS_BL, C.ARM_INS_BLX, C.ARM_INS_CBZ,
                                   C.ARM_INS_CBNZ, C.ARM_INS_TBB, C.ARM_INS_TBH)
            # conditional instruction: decide with what is known about the flags, else take both ways
            outcomes = [True]
            if cc not in (C.ARM_CC_AL, C.ARM_CC_INVALID):
                if cc in facts:
                    outcomes = [facts[cc]]
                elif INVERSE.get(cc) in facts:
                    outcomes = [not facts[INVERSE[cc]]]
                else:
                    outcomes = [True, False]
            for taken in outcomes:
                s, f = dict(state), dict(facts)
                if cc not in (C.ARM_CC_AL, C.ARM_CC_INVALID):
                    f[cc] = taken
                if not taken:
                    todo.append((nxt, tuple(sorted(s.items())), tuple(sorted(f.items()))))
                    continue
                targets = self.step(ins, s, f, found, first)
                for t in targets:
                    todo.append((t, tuple(sorted(s.items())), tuple(sorted(f.items()))))
            first = False
        return found

    def step(self, ins, s, f, found, first):
        """Apply one executed instruction to state s / flag facts f. Returns the next addresses."""
        pc, nxt, mn = ins.address, ins.address + ins.size, ins.mnemonic
        ops = ins.operands
        root = mn.split(".")[0]
        tainted = lambda r: r in s and s[r][1]
        note = lambda why, r: found.append(("unresolved", pc, why, s[r][0]))
        # ---- control flow ----
        if ins.id in (C.ARM_INS_BL, C.ARM_INS_BLX):
            for r in range(4):
                if tainted(r):
                    tgt = ops[0].imm if ops and ops[0].type == C.ARM_OP_IMM else 0
                    found.append(("unresolved", pc, f"passed in r{r} to call {tgt:#010x}" if tgt else
                                  f"passed in r{r} to an indirect call", s[r][0]))
            for r in (0, 1, 2, 3, 12, 14):
                s.pop(r, None)
            f.clear()
            return [nxt]
        if ins.id == C.ARM_INS_B:
            return [ops[0].imm]                                  # conditional case: caller handles "not taken"
        if ins.id in (C.ARM_INS_CBZ, C.ARM_INS_CBNZ):
            return [nxt, ops[1].imm]
        if ins.id in (C.ARM_INS_TBB, C.ARM_INS_TBH) or (ins.id == C.ARM_INS_BX and REGS.get(ops[0].reg) != 14) \
                or (root == "mov" and ops and ops[0].type == C.ARM_OP_REG and REGS.get(ops[0].reg) == 15):
            for r in list(s):
                if tainted(r):
                    note("live at an indirect jump", r)
            return []
        returns = ins.id == C.ARM_INS_BX or (root in ("pop", "ldm", "ldmdb") and any(
            o.type == C.ARM_OP_REG and REGS.get(o.reg) == 15 for o in ops))
        if returns:
            if tainted(0):
                note("returned in r0", 0)
            return []
        regs_read, regs_write = ins.regs_access()
        rd_set = {REGS[r] for r in regs_read if r in REGS}
        wr_set = {REGS[r] for r in regs_write if r in REGS}
        handled_reads = set()
        new = {}                                                 # register -> (value, tainted) set by this instruction
        # ---- memory operands ----
        is_store = root.startswith(("str", "stm", "push", "vstr", "vstm", "vpush"))
        size = SIZES.get(root[3:4] if root[:3] in ("ldr", "str") else "", 4)
        if root[:5] in ("ldrsb", "ldrsh"):
            size = SIZES[root[4]]
        if root in ("ldrex", "strex"):
            size = 4
        for i, o in enumerate(ops):
            if o.type != C.ARM_OP_MEM:
                continue
            b = REGS.get(o.mem.base)
            x = REGS.get(o.mem.index) if o.mem.index else None
            if b == 15:                                          # literal
                if root == "ldr" and x is None:
                    v = self.word(((pc + 4) & ~3) + o.mem.disp)
                    d = REGS.get(ops[0].reg)
                    if v is not None and d is not None and d < 13:
                        new[d] = (v, first)                      # the walk's own load is the tainted one
                continue
            if b is None or b not in s:
                if x is not None and tainted(x):
                    note("used as index of an unknown base", x)
                    handled_reads.add(x)
                continue
            bv, bt = s[b]
            handled_reads.add(b)
            if x is not None:
                if x in s:
                    addr = (bv + (s[x][0] << o.mem.lshift if o.shift.type else s[x][0])) & 0xFFFFFFFF
                    handled_reads.add(x)
                    if bt or s[x][1]:
                        found.append(("access", pc, "w" if is_store else "r", addr, size))
                elif bt:
                    note("indexed access, index register unknown", b)
                continue
            addr = (bv + o.mem.disp) & 0xFFFFFFFF
            post = ins.writeback and i + 1 < len(ops) and ops[i + 1].type == C.ARM_OP_IMM
            if post:
                addr = bv
            if bt:
                found.append(("access", pc, "w" if is_store else "r", addr, size))
            if ins.writeback:
                new[b] = ((bv + (ops[i + 1].imm if post else o.mem.disp)) & 0xFFFFFFFF, bt)
        if root in ("ldm", "stm", "ldmia", "stmia", "ldmdb", "stmdb") and ops and ops[0].type == C.ARM_OP_REG:
            b = REGS.get(ops[0].reg)
            if b in s and b != 13:
                n = 4 * (len(ops) - 1)
                lo_addr = s[b][0] - n if root.endswith("db") else s[b][0]
                handled_reads.add(b)
                if s[b][1]:
                    found.append(("access", pc, "w" if is_store else "r", lo_addr & 0xFFFFFFFF, n))
                if ins.writeback:
                    new[b] = ((s[b][0] + (-n if root.endswith("db") else n)) & 0xFFFFFFFF, s[b][1])
        # ---- values ----
        def val(o):
            if o.type == C.ARM_OP_IMM:
                return (o.imm & 0xFFFFFFFF, False)
            if o.type == C.ARM_OP_REG and REGS.get(o.reg) in s and not o.shift.type:
                return s[REGS[o.reg]]
            if o.type == C.ARM_OP_REG and REGS.get(o.reg) in s and o.shift.type == C.ARM_SFT_LSL:
                v, t = s[REGS[o.reg]]
                return ((v << o.shift.value) & 0xFFFFFFFF, t)
            return None
        dst = REGS.get(ops[0].reg) if ops and ops[0].type == C.ARM_OP_REG else None
        base_mn = root.rstrip("s") if root not in ("lsls", "subs", "adds", "movs", "bics") else root[:-1]
        if ins.cc not in (C.ARM_CC_AL, C.ARM_CC_INVALID):        # conditional suffix: movhi, addls ...
            for name in ("movw", "movt", "mov", "add", "sub", "lsl", "adr", "uxtb", "uxth"):
                if root.startswith(name):
                    base_mn = name
                    break
        if dst is not None and dst < 13 and not any(o.type == C.ARM_OP_MEM for o in ops):
            srcs = [val(o) for o in ops[1:]]
            res = None
            if base_mn in ("mov", "movw") and len(ops) == 2 and srcs[0] is not None:
                res = srcs[0]
            elif base_mn == "movt" and dst in s and ops[1].type == C.ARM_OP_IMM:
                res = ((s[dst][0] & 0xFFFF) | (ops[1].imm << 16), s[dst][1])
            elif base_mn == "adr" and ops[1].type == C.ARM_OP_IMM:
                res = ((((pc + 4) & ~3) + ops[1].imm) & 0xFFFFFFFF, False)
            elif base_mn in ("add", "addw", "sub", "subw"):
                a, b2 = (srcs[0], srcs[1]) if len(ops) == 3 else (s.get(dst), srcs[0] if srcs else None)
                if a is not None and b2 is not None:
                    sign = -1 if base_mn.startswith("sub") else 1
                    res = ((a[0] + sign * b2[0]) & 0xFFFFFFFF, a[1] or b2[1])
            elif base_mn == "lsl" and len(ops) == 3 and srcs[0] is not None and ops[2].type == C.ARM_OP_IMM:
                res = ((srcs[0][0] << ops[2].imm) & 0xFFFFFFFF, srcs[0][1])
            elif base_mn in ("uxtb", "uxth") and srcs and srcs[0] is not None and not srcs[0][1]:
                res = (srcs[0][0] & (0xFF if base_mn == "uxtb" else 0xFFFF), False)
            if res is not None:
                new[dst] = res
                handled_reads |= rd_set
        if root in ("cmp", "cmn", "tst", "teq"):
            handled_reads |= rd_set                              # comparing a pointer does not move it
        # ---- tainted values this instruction reads without being followed ----
        for r in sorted(rd_set - handled_reads):
            if tainted(r) and r < 13:
                if is_store or root in ("push",):
                    note("stored to memory", r)
                else:
                    note(f"used by `{mn} {ins.op_str}`", r)
        for r in wr_set:
            s.pop(r, None)
        for r, v in new.items():
            if r < 13:
                s[r] = v
        if ins.update_flags or root in ("cmp", "cmn", "tst", "teq"):
            f.clear()
        return [nxt]


MAX_DEPTH = 6


def first_use(image, base, entry, reg, _w=None):
    """What does the code at `entry` do with register `reg` (0..12, or "flags") before anything else
    touches it? Every path is followed, calls included (six levels deep).
      "read before written"      some path reads it first
      "written before any read"  every path overwrites it, itself or in a function it calls
      "never read"               no path reads it, and some path returns without touching it
      "unknown"                  an indirect jump or call, or the search limits, came first
    The verdict is prefixed when, before that, the value is copied to the stack by a push at a function's
    entry that also pushes r0 (how armcc and gcc reserve room for locals: `push {r0-r3,r4,lr}`,
    `push {r0,r1,r4,r5,r6,lr}`). Whether that stack slot is read later is not followed; code that did so
    would read a local it never initialised, or an argument its caller never passed."""
    result, frame = _first_use(image, base, entry, reg, 0, _w or Walker(image, base, 0, 0))
    return ("copied to the stack by a frame-reserving push, then " if frame else "") + result


def _first_use(image, base, entry, reg, depth, w):
    memo = w.__dict__.setdefault("first_use_memo", {})
    if (entry, reg) in memo:
        return memo[(entry, reg)]
    seen = set()
    todo, verdict = [entry], set()
    while todo:
        pc = todo.pop()
        if pc in seen:
            continue
        seen.add(pc)
        ins = w.decode(pc)
        if ins is None or len(seen) > 3000:
            verdict.add("unknown")
            continue
        nxt = pc + ins.size
        rd, wr = ins.regs_access()
        rd = {REGS[r] for r in rd if r in REGS}
        wr = {REGS[r] for r in wr if r in REGS}
        ops = ins.operands
        root = ins.mnemonic.split(".")[0]
        conditional = ins.cc not in (C.ARM_CC_AL, C.ARM_CC_INVALID)
        if reg == "flags":
            reads = conditional or root in ("adc", "adcs", "sbc", "sbcs", "rrx", "rrxs", "mrs")
            writes = bool(ins.update_flags) or root in ("cmp", "cmn", "tst", "teq", "msr")
        else:
            reads, writes = reg in rd, reg in wr
        if pc == entry and root == "push" and reg in (1, 2, 3) and {0, reg} <= rd:
            verdict.add("frame")                                 # see first_use()
            todo.append(nxt)
            continue
        if reads:
            verdict.add("read before written")
            w.__dict__.setdefault("first_use_reads", []).append((entry, pc, depth))
            continue
        if ins.id == C.ARM_INS_BL and ops and ops[0].type == C.ARM_OP_IMM:
            sub, sub_frame = _first_use(image, base, ops[0].imm, reg, depth + 1, w) if depth < MAX_DEPTH                 else ("unknown", False)
            if sub_frame:
                verdict.add("frame")
            if sub == "never read":
                todo.append(nxt)                                 # the callee left it alone: go on after the call
            else:
                verdict.add(sub)
            continue
        indirect = ins.id == C.ARM_INS_BX and REGS.get(ops[0].reg) != 14
        if ins.id == C.ARM_INS_BLX or ins.id in (C.ARM_INS_TBB, C.ARM_INS_TBH) or indirect:
            verdict.add("unknown")
            continue
        if ins.id == C.ARM_INS_BX or (root in ("pop", "ldm") and 15 in wr):
            verdict.add("never read")
            if conditional:
                todo.append(nxt)
            continue
        if ins.id == C.ARM_INS_B:
            todo.append(ops[0].imm)
            if conditional:
                todo.append(nxt)
            continue
        if ins.id in (C.ARM_INS_CBZ, C.ARM_INS_CBNZ):
            todo += [nxt, ops[1].imm]
            continue
        if writes and not conditional:
            verdict.add("written before any read")
            continue
        todo.append(nxt)
    result = "unknown"
    for v in ("read before written", "unknown", "never read", "written before any read"):
        if v in verdict:
            result = v
            break
    if len(seen) <= 3000:
        memo[(entry, reg)] = (result, "frame" in verdict)
    return result, "frame" in verdict


def scan(image, base, lo, hi, reach=0x1000, skip=()):
    """Walk from every pc-relative load of a RAM address below hi + reach. Returns dict with
    literals {addr: (value, [loaders])}, hits, unresolved, lookalikes, movt, counts."""
    w = Walker(image, base, lo, hi)
    loads = literal_loads(image, base)
    literals, lookalikes = {}, []
    for first in (0, 2):
        n = (len(image) - first) // 4
        for i, v in enumerate(struct.unpack_from(f"<{n}I", image, first)):
            if RAM_LO <= v < min(hi + reach, RAM_HI):
                a = base + first + 4 * i
                if any(s0 <= a < e0 for s0, e0 in skip):
                    continue
                if a in loads:
                    literals[a] = (v, loads[a])
                elif lo <= v < hi:
                    lookalikes.append(a)
    hits, unresolved, walks, accesses = [], [], 0, 0
    below, above = (0, 0), (RAM_HI, 0)                           # nearest resolved accesses outside the block
    for lit in sorted(literals):
        k, loaders = literals[lit]
        for ld in loaders:
            if any(s0 <= ld < e0 for s0, e0 in skip):
                continue
            walks += 1
            for fnd in w.walk(ld):
                if fnd[0] == "access":
                    _, pc, kind, addr, size = fnd
                    accesses += 1
                    if addr < hi and addr + size > lo:
                        hits.append((pc, kind, addr, size, k, ld))
                    elif below[0] < addr + size <= lo:
                        below = (addr + size, pc)
                    elif hi <= addr < above[0]:
                        above = (addr, pc)
                else:
                    _, pc, why, value = fnd
                    unresolved.append((pc, why, value, k, ld))
    return {"literals": literals, "lookalikes": sorted(lookalikes), "hits": sorted(set(hits)),
            "unresolved": sorted(set(unresolved)), "movt": movt_ram(image, base),
            "walks": walks, "accesses": accesses, "below": below, "above": above}


def main():
    sys.dont_write_bytecode = True
    import scpi_emu as E
    import ram_scpi as R
    path = sys.argv[1] if len(sys.argv) > 1 else E.STOCK_BIN
    image = E.load_image(path)
    built = R.emulate_builder(image, E.BASE)
    lo, hi = built["ram_lo"], built["ram_hi"]
    print(f"image {path}\ntree RAM block {lo:#010x}..{hi:#010x} ({hi - lo} bytes)")
    r = scan(image, E.BASE, lo, hi)
    in_range = {a: v for a, v in r["literals"].items() if lo <= v[0] < hi}
    print(f"\nliterals with a value inside the block that an ldr reads: {len(in_range)}")
    for a, (v, loaders) in sorted(in_range.items()):
        print(f"  {a:#010x}: {v:#010x}  loaded at {', '.join(hex(x) for x in loaders)}")
    print(f"words with such a value that no instruction loads (lookalikes): {len(r['lookalikes'])}")
    stock = E.load_image(E.STOCK_BIN)
    for a in r["lookalikes"]:
        off = a - E.BASE
        v = struct.unpack_from("<I", image, off)[0]
        ctx = bytes(image[off - 4:off + 8])
        # code: stock code, or a patch region where this image differs from stock around the word
        code = a < 0x08047600 or (any(lo2 <= a < hi2 for lo2, hi2 in PATCH_CODE)
                                  and image[off - 64:off + 64] != stock[off - 64:off + 64])
        if code:                                   # usually: the tail of one instruction, then `movs r0,#0` (00 20)
            first = E.disasm(image, a - 2, 4)
            pair = first[:1] + E.disasm(image, a + 2, 2) if len(first) == 1 else E.disasm(image, a, 4)
            kind = "; ".join(x.split(None, 2)[2] for x in pair)
        else:
            kind = "table / bitmap data"
        print(f"  {a:#010x}: {v:#010x}  bytes {ctx[:4].hex()} [{ctx[4:8].hex()}] {ctx[8:].hex()}  {kind}")
    print(f"movt #0x2000/#0x2001 instructions: {len(r['movt'])} {[hex(a) for a in r['movt'][:10]]}")
    print(f"\nRAM literals below {hi + 0x1000:#x} that are loaded: {len(r['literals'])}; walks: {r['walks']}; "
          f"resolved accesses: {r['accesses']}")
    funcs = {"builder": (E.BUILDER, R.BUILDER_END), "add_node": (E.ADD_NODE, E.LIT_ADD_LINKS + 4),
             "dispatcher": (0x08019F80, 0x0801A008), "child lookup": (0x08012F1C, 0x08012F80)}
    where = lambda pc: next((n for n, (a, b) in funcs.items() if a <= pc < b), "OTHER")
    print(f"\nresolved accesses inside the block: {len(r['hits'])}")
    for pc, kind, addr, size, k, ld in r["hits"]:
        print(f"  {pc:#010x} {'WRITE' if kind == 'w' else 'read '} {addr:#010x} ({size} B)  base literal "
              f"{k:#010x} loaded at {ld:#010x}  [{where(pc)}]")
    print(f"nearest resolved access below the block ends at {r['below'][0]:#010x} (pc {r['below'][1]:#010x}); "
          f"nearest above starts at {r['above'][0]:#010x} (pc {r['above'][1]:#010x})")
    near = [u for u in r["unresolved"] if u[2] < hi]
    print(f"\nnot resolved (pointer value below the end of the block at that point): {len(near)}")
    by = {}
    for pc, why, value, k, ld in near:
        by.setdefault((why.split(" 0x")[0] if why.startswith("passed") else why.split("`")[0], where(pc)), []
                      ).append((pc, value, why))
    for (why, fn), items in sorted(by.items(), key=lambda kv: -len(kv[1])):
        vals = sorted({v for _, v, _ in items})
        print(f"  {len(items):5}  {why:<46} [{fn}]  pointer values {vals[0]:#010x}..{vals[-1]:#010x}")
    other = sorted((u for u in near if where(u[0]) == "OTHER" and u[2] >= E.PARSER_STATE), key=lambda u: (-u[2], u[0]))
    print()
    print(f"the same, outside the four tree functions, pointer at or above {E.PARSER_STATE:#x} "
          f"(the objects just below the block): {len(other)}")
    for pc, why, value, k, ld in other:
        print(f"  {pc:#010x}  pointer {value:#010x}  {why}")
    return r


if __name__ == "__main__":
    main()
