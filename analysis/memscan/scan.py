"""Constant-propagation scan of the stock image: every RAM / flash constant a register can hold,
   every memory access through it, call-site arguments, call graph, stack frames.
   Input: stock.dis (objdump of stock.elf), codemap.pkl.  Output: scan.pkl + text summaries."""
import pickle, re, struct, sys, collections
P = r"C:\Users\you\Downloads\OWON_HDS2202S_V2\extracted\mcu_app.bin"
BASE = 0x0800C800
d = open(P, "rb").read()
END = BASE + len(d)
cm = pickle.load(open("codemap.pkl", "rb"))
insn_len, succ, funcs = cm["insn"], cm["succ"], cm["funcs"]
def w32(a): return struct.unpack_from("<I", d, a - BASE)[0]

# ---- parse the listing
rec = {}     # addr -> (mnem, ops string)
line_re = re.compile(r"^\s*([0-9a-f]+):\t([0-9a-f ]+?)\s*\t(\S+)(?:\t(.*))?$")
for line in open("stock.dis"):
    m = line_re.match(line)
    if not m: continue
    a = int(m.group(1), 16)
    if a not in insn_len: continue
    mn = m.group(3)
    ops = (m.group(4) or "")
    ops = ops.split("@")[0].strip()
    ops = re.sub(r"\s*<[^>]*>", "", ops)
    rec[a] = (mn, ops)
missing = [a for a in insn_len if a not in rec]
print("instructions parsed", len(rec), "missing", len(missing), [hex(x) for x in missing[:10]])

REG = {f"r{i}": i for i in range(13)}
REG.update({"sl": 10, "fp": 11, "ip": 12, "sp": 13, "lr": 14, "pc": 15, "r13": 13, "r14": 14, "r15": 15})
CONDS = ("eq", "ne", "cs", "cc", "mi", "pl", "vs", "vc", "hi", "ls", "ge", "lt", "gt", "le", "hs", "lo", "al")
BASES = ["ldrsb", "ldrsh", "ldrexb", "ldrexh", "ldrex", "ldrb", "ldrh", "ldrd", "ldr", "strexb", "strexh", "strex",
         "strb", "strh", "strd", "str", "movw", "movt", "movs", "mov", "mvns", "mvn", "addw", "adds", "add",
         "adcs", "adc", "subw", "subs", "sub", "sbcs", "sbc", "rsbs", "rsb", "adr", "push", "pop", "blx", "bl", "bx",
         "cbz", "cbnz", "vldr", "vstr", "ldmia", "ldmdb", "stmia", "stmdb", "tbb", "tbh", "vpush", "vpop",
         "cmp", "cmn", "tst", "teq", "nop", "svc", "bkpt", "vcmpe", "vcmp", "vmrs", "vmsr", "msr", "mrs", "cpsid", "cpsie",
         "umull", "smull", "umlal", "smlal", "vmov", "itttt", "ittte", "ittet", "ittee", "itett", "itete", "iteet", "iteee",
         "ittt", "itte", "itet", "itee", "itt", "ite", "it", "b",
         "ands", "and", "orrs", "orr", "orns", "orn", "eors", "eor", "bics", "bic", "lsls", "lsl", "lsrs", "lsr", "asrs", "asr",
         "rors", "ror", "muls", "mul", "mls", "mla", "sdiv", "udiv", "uxtb", "uxth", "sxtb", "sxth", "uxtab", "uxtah",
         "sxtab", "sxtah", "ubfx", "sbfx", "bfi", "bfc", "clz", "rbit", "rev16", "revsh", "rev", "negs", "neg", "ssat", "usat",
         "smulbb", "smlabb", "udf", "wfi", "cpy", "rrx", "vadd", "vsub", "vmul", "vdiv", "vneg", "vabs", "vsqrt", "vcvt",
         "vcvtr", "vmla", "vmls", "vnmul", "vfma", "vfms", "vstmia", "vldmia", "vstmdb", "vldmdb", "stm", "ldm", "sev", "wfe", "yield", "isb", "dsb", "dmb"]
def split_mn(mn):
    mn = mn.replace(".w", "").replace(".n", "")
    for b in BASES:
        if mn == b: return b, ""
        if mn.startswith(b) and mn[len(b):] in CONDS: return b, mn[len(b):]
        if mn.startswith(b) and mn[len(b):].startswith(".") : return b, ""     # vadd.f32 etc.
    for b in BASES:
        if mn.startswith(b):
            rest = mn[len(b):]
            if rest[:2] in CONDS: return b, rest[:2]
    return mn, "?"
unknown_mn = collections.Counter()
def imm(s):
    s = s.strip()
    if s.startswith("#"): s = s[1:]
    return int(s, 0)
mem_re = re.compile(r"\[([^\]]*)\](!?)(?:,\s*(.*))?$")
def parse_mem(s):
    """-> (rn, off or None, rm or None, shift, writeback: None|'pre'|'post', postimm)"""
    m = mem_re.search(s)
    if not m: return None
    inner = [x.strip() for x in m.group(1).split(",")]
    rn = REG.get(inner[0])
    off, rm, sh = 0, None, 0
    if len(inner) >= 2:
        if inner[1].startswith("#"): off = imm(inner[1])
        else:
            neg = inner[1].startswith("-")
            rm = REG.get(inner[1].lstrip("-")); off = None
            if len(inner) >= 3 and inner[2].startswith("lsl"): sh = imm(inner[2][3:])
    wb = None; post = 0
    if m.group(2) == "!": wb = "pre"
    if m.group(3):
        wb = "post"
        post = imm(m.group(3)) if m.group(3).strip().startswith("#") else None
    return rn, off, rm, sh, wb, post
def reglist(s):
    out = []
    m = re.search(r"\{([^}]*)\}", s)
    if not m: return out
    for part in m.group(1).split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-")
            if a in REG and b in REG: out += list(range(REG[a], REG[b] + 1))
            else: out.append(part)            # d8-d15 etc.
        else:
            out.append(REG.get(part, part))
    return out

def is_ram(v): return isinstance(v, int) and 0x20000000 <= v < 0x20010000
def is_flash(v): return isinstance(v, int) and BASE <= v < 0x08080000
def interesting(v): return is_ram(v) or is_flash(v)

SIZE = {"ldr": 4, "str": 4, "ldrb": 1, "strb": 1, "ldrsb": 1, "ldrh": 2, "strh": 2, "ldrsh": 2, "ldrd": 8, "strd": 8,
        "ldrex": 4, "strex": 4, "ldrexb": 1, "strexb": 1, "ldrexh": 2, "strexh": 2}
NODEST = {"cmp", "cmn", "tst", "teq", "nop", "svc", "bkpt", "vcmp", "vcmpe", "vmrs", "vmsr", "msr", "cpsid", "cpsie", "b", "bx",
          "cbz", "cbnz", "tbb", "tbh", "push", "vpush", "vpop", "vstr", "udf", "wfi", "str", "strb", "strh", "strd",
          "stmia", "stmdb", "stm", "vstmia", "vstmdb", "vldmia", "vldmdb", "sev", "wfe", "yield", "isb", "dsb", "dmb",
          "vadd", "vsub", "vmul", "vdiv", "vneg", "vabs", "vsqrt", "vcvt", "vcvtr", "vmla", "vmls", "vnmul", "vfma", "vfms", "vldr"}

accesses = []      # (addr, size, 'r'/'w', site, kind)   kind: 'd' direct, 'i' indexed (addr = base, element unknown)
consts = collections.defaultdict(set)   # value -> set(site) where a register received this constant (literal, movw/movt, add)
calls = []         # (site, target or None, (r0, r1, r2, r3), tail)
ptr_stores = []    # (site, value stored, description)
arith = []         # (site, base value, what) : pointer + unknown register
func_of = {}
frames = {}        # func -> dict(max_sp, calls=[(site, target, sp_at_call)])

def body_of(f):
    seen, work = set(), [f]
    while work:
        a = work.pop()
        if a in seen or a not in rec: continue
        seen.add(a)
        ft, tg = succ[a]
        if ft is not None: work.append(ft)
        for t in tg:
            if t in funcs and t != f: continue     # tail call / branch into another function
            work.append(t)
    return seen

def val_add(v, k):
    if isinstance(v, int): return (v + k) & 0xFFFFFFFF
    if isinstance(v, tuple): return v if v[0] == 'idx' else None
    return None

def analyse(f):
    body = body_of(f)
    for a in body: func_of.setdefault(a, f)
    state_in = {f: (tuple([None] * 15), 0, 0)}      # regs, sp offset (bytes pushed), it-count
    work = [f]
    out_events = {}
    max_sp = 0
    call_list = {}
    visits = collections.Counter()
    while work:
        a = work.pop()
        regs, sp, it = state_in[a]
        regs = list(regs)
        visits[a] += 1
        if visits[a] > 60: continue
        mn_raw, ops = rec[a]
        mn, cond = split_mn(mn_raw)
        if cond == "?": unknown_mn[mn_raw] += 1
        ev = []
        conditional = it > 0 or (cond not in ("", "al") and mn not in ("b",))
        newit = max(0, it - 1)
        if mn.startswith("it") and mn in BASES and len(mn) <= 5 and set(mn[1:]) <= {"t", "e"} and mn[0] == "i":
            newit = len(mn) - 1
        parts = [p.strip() for p in re.split(r",\s*(?![^\[]*\])(?![^{]*\})", ops)] if ops else []
        def setreg(r, v):
            if r is None or not isinstance(r, int) or r > 12: return
            if conditional:
                regs[r] = v if regs[r] == v else None
            else:
                regs[r] = v
            if interesting(v): ev.append(("const", v))
        rd = REG.get(parts[0]) if parts else None
        handled = False
        if mn in SIZE or mn in ("vldr", "vstr"):
            mem = parse_mem(ops)
            store = mn.startswith("str") or mn == "vstr"
            if mn in ("vldr", "vstr"): size = 8 if parts[0].startswith("d") else 4
            else: size = SIZE[mn]
            if mem:
                rn, off, rm, sh, wb, post = mem
                if rn == 15 and not store:                 # literal
                    la = None
                    mm = re.search(r"\(([0-9a-f]+)", rec_comment.get(a, ""))
                    if mm: la = int(mm.group(1), 16)
                    if la is not None and mn == "ldr":
                        setreg(rd, w32(la))
                    else:
                        if mn == "ldrd":
                            setreg(rd, None); setreg(REG.get(parts[1]), None)
                        elif mn != "vldr": setreg(rd, None)
                    handled = True
                elif rn is not None:
                    bv = regs[rn] if rn <= 12 else None
                    if rn == 13: bv = None
                    if rm is not None:
                        iv = regs[rm] if rm <= 12 else None
                        if isinstance(bv, int) and isinstance(iv, int):
                            ev.append(("acc", (bv + (iv << sh)) & 0xFFFFFFFF, size, "w" if store else "r", "d"))
                        elif interesting(bv) or (isinstance(bv, tuple) and bv[0] == 'idx'):
                            ev.append(("acc", bv if isinstance(bv, int) else bv[1], size, "w" if store else "r", "i"))
                        elif interesting(iv) and sh == 0:
                            ev.append(("acc", iv, size, "w" if store else "r", "i"))
                        elif (isinstance(iv, tuple) and iv[0] == 'idx'):
                            ev.append(("acc", iv[1], size, "w" if store else "r", "i"))
                    else:
                        eff = off if wb != "post" else 0
                        if isinstance(bv, int):
                            if interesting(bv) or interesting((bv + eff) & 0xFFFFFFFF):
                                ev.append(("acc", (bv + eff) & 0xFFFFFFFF, size, "w" if store else "r", "d"))
                        elif (isinstance(bv, tuple) and bv[0] == 'idx'):
                            ev.append(("acc", bv[1], size, "w" if store else "r", "i"))
                    if store:
                        # pointer value stored somewhere?
                        srcs = [REG.get(parts[0])] + ([REG.get(parts[1])] if mn == "strd" else [])
                        for s in srcs:
                            if s is not None and s <= 12 and (interesting(regs[s]) or (isinstance(regs[s], tuple) and regs[s][0] == 'idx')):
                                tgt = None
                                if rn == 13: tgt = ("sp", off)
                                elif isinstance(bv, int) and rm is None: tgt = (bv + (off or 0)) & 0xFFFFFFFF
                                ev.append(("pstore", regs[s], tgt))
                    else:
                        if mn == "ldrd":
                            setreg(rd, None); setreg(REG.get(parts[1]), None)
                        elif mn != "vldr":
                            lv = None
                            if mn == "ldr":
                                if rm is not None:
                                    b_ = bv if isinstance(bv, int) else (bv[1] if (isinstance(bv, tuple) and bv[0] == 'idx') and bv[0] == "idx" else None)
                                    if b_ is None:
                                        iv_ = regs[rm] if rm <= 12 else None
                                        b_ = iv_ if isinstance(iv_, int) and interesting(iv_) else None
                                    if b_ is not None and interesting(b_): lv = ("tbl", b_)
                                elif isinstance(bv, int) and interesting((bv + eff) & 0xFFFFFFFF):
                                    lv = ("mem", (bv + eff) & 0xFFFFFFFF)
                                elif (isinstance(bv, tuple) and bv[0] == 'idx') and bv[0] == "idx":
                                    lv = ("tbl", bv[1])
                            if rd is not None and rd <= 12:
                                regs[rd] = lv if not conditional else None
                    if wb and rn is not None and rn <= 12:
                        k = off if wb == "pre" else post
                        regs[rn] = val_add(regs[rn], k) if isinstance(k, int) else None
                    handled = True
        if not handled:
            if mn in ("mov", "movs", "cpy", "movw") and len(parts) == 2:
                if parts[1].startswith("#"): setreg(rd, imm(parts[1]) & 0xFFFFFFFF)
                else:
                    rs = REG.get(parts[1])
                    setreg(rd, regs[rs] if rs is not None and rs <= 12 else None)
            elif mn == "movt":
                old = regs[rd] if rd is not None and rd <= 12 else None
                setreg(rd, ((old & 0xFFFF) | (imm(parts[1]) << 16)) if isinstance(old, int) else None)
            elif mn in ("mvn", "mvns") and len(parts) == 2 and parts[1].startswith("#"):
                setreg(rd, ~imm(parts[1]) & 0xFFFFFFFF)
            elif mn == "adr":
                v = None
                try: v = int(parts[1], 16)
                except ValueError: pass
                setreg(rd, v)
            elif mn in ("add", "adds", "addw", "sub", "subs", "subw"):
                sign = -1 if mn.startswith("sub") else 1
                if len(parts) == 2: srcs = [parts[0], parts[1]]
                else: srcs = parts[1:]
                r1 = REG.get(srcs[0])
                if r1 == 13 or rd == 13:
                    # sp arithmetic
                    if rd == 13 and r1 == 13 and len(srcs) >= 2 and srcs[1].startswith("#"):
                        sp += -sign * imm(srcs[1])
                    elif rd == 13:
                        ev.append(("spunk",))
                    else:
                        setreg(rd, None)
                elif r1 == 15:
                    setreg(rd, None)
                else:
                    v1 = regs[r1] if r1 is not None and r1 <= 12 else None
                    if srcs[1].startswith("#"):
                        k = imm(srcs[1])
                        setreg(rd, val_add(v1, sign * k))
                    else:
                        r2 = REG.get(srcs[1])
                        v2 = regs[r2] if r2 is not None and r2 <= 12 else None
                        shifted = len(srcs) > 2
                        sh = 0
                        if shifted and srcs[2].startswith("lsl"): sh = imm(srcs[2][3:])
                        if isinstance(v1, int) and isinstance(v2, int) and (not shifted or srcs[2].startswith("lsl")):
                            setreg(rd, (v1 + sign * (v2 << sh)) & 0xFFFFFFFF)
                        elif interesting(v1) or (isinstance(v1, tuple) and v1[0] == 'idx'):
                            b = v1 if isinstance(v1, int) else v1[1]
                            ev.append(("arith", b))
                            setreg(rd, ("idx", b))
                        elif (interesting(v2) or (isinstance(v2, tuple) and v2[0] == 'idx')) and sign == 1 and not shifted:
                            b = v2 if isinstance(v2, int) else v2[1]
                            ev.append(("arith", b))
                            setreg(rd, ("idx", b))
                        else:
                            setreg(rd, None)
            elif mn in ("push", "stmdb") and (mn == "push" or parts[0].startswith("sp")):
                rl = reglist(ops)
                for r in rl:
                    if isinstance(r, int) and r <= 12 and (interesting(regs[r])):
                        ev.append(("pstore", regs[r], ("push", 0)))
                sp += 4 * len(rl)
            elif mn in ("pop", "ldmia") and (mn == "pop" or parts[0].startswith("sp")):
                rl = reglist(ops)
                for r in rl: setreg(r, None)
                sp -= 4 * len(rl)
            elif mn == "vpush":
                rl = reglist(ops); n = 0
                for r in rl:
                    if isinstance(r, str) and "-" in r:
                        x, y = r.split("-"); n += (int(y[1:]) - int(x[1:]) + 1) * (8 if x[0] == "d" else 4)
                    else: n += 8 if str(r)[0] == "d" else 4
                sp += n
            elif mn == "vpop":
                rl = reglist(ops); n = 0
                for r in rl:
                    if isinstance(r, str) and "-" in r:
                        x, y = r.split("-"); n += (int(y[1:]) - int(x[1:]) + 1) * (8 if x[0] == "d" else 4)
                    else: n += 8 if str(r)[0] == "d" else 4
                sp -= n
            elif mn in ("ldmia", "ldmdb", "ldm"):
                rn = REG.get(parts[0].rstrip("!"))
                bv = regs[rn] if rn is not None and rn <= 12 else None
                rl = reglist(ops)
                if interesting(bv): ev.append(("acc", bv, 4 * len(rl), "r", "d"))
                elif (isinstance(bv, tuple) and bv[0] == 'idx'): ev.append(("acc", bv[1], 4 * len(rl), "r", "i"))
                for r in rl: setreg(r, None)
                if parts[0].endswith("!") and rn is not None and rn <= 12: regs[rn] = val_add(regs[rn], 4 * len(rl))
            elif mn in ("stmia", "stmdb", "stm"):
                rn = REG.get(parts[0].rstrip("!"))
                bv = regs[rn] if rn is not None and rn <= 12 else None
                rl = reglist(ops)
                if interesting(bv): ev.append(("acc", bv, 4 * len(rl), "w", "d"))
                elif (isinstance(bv, tuple) and bv[0] == 'idx'): ev.append(("acc", bv[1], 4 * len(rl), "w", "i"))
                for r in rl:
                    if isinstance(r, int) and r <= 12 and interesting(regs[r]): ev.append(("pstore", regs[r], None))
                if parts[0].endswith("!") and rn is not None and rn <= 12: regs[rn] = val_add(regs[rn], 4 * len(rl))
            elif mn in ("bl", "blx"):
                tgt = None
                if mn == "bl" or (parts and parts[0] not in REG):
                    try: tgt = int(parts[0], 16)
                    except ValueError: tgt = None
                else:
                    r = REG.get(parts[0])
                    v = regs[r] if r is not None and r <= 12 else None
                    tgt = ("ind", v & ~1 if isinstance(v, int) else v)
                ev.append(("call", tgt, tuple(regs[0:4]), sp))
                if not conditional:
                    for r in (0, 1, 2, 3, 12): regs[r] = None
                else:
                    for r in (0, 1, 2, 3, 12): regs[r] = None
            elif mn in ("umull", "smull", "umlal", "smlal"):
                setreg(rd, None); setreg(REG.get(parts[1]), None)
            elif mn == "vmov":
                if rd is not None:
                    setreg(rd, None)
                    r2 = REG.get(parts[1]) if len(parts) > 1 else None
                    if r2 is not None and len(parts) == 3: setreg(r2, None)
            elif mn == "mrs":
                setreg(rd, None)
            elif mn in NODEST:
                # passing a pointer in a compare is not a use; nothing to do
                if mn in ("vldmia", "vldmdb", "vstmia", "vstmdb"):
                    rn = REG.get(parts[0].rstrip("!"))
                    bv = regs[rn] if rn is not None and rn <= 12 else None
                    if interesting(bv): ev.append(("acc", bv, 8, "w" if "st" in mn else "r", "d"))
            else:
                # generic data processing: first operand is the destination
                if rd is not None:
                    # and/orr/bic/shift of a pointer: keep as 'derived' if an input was interesting
                    srcv = None
                    for p_ in parts[1:] if len(parts) > 2 else parts[:1]:
                        r = REG.get(p_)
                        if r is not None and r <= 12 and (interesting(regs[r]) or (isinstance(regs[r], tuple) and regs[r][0] == 'idx')):
                            srcv = regs[r] if isinstance(regs[r], int) else regs[r][1]
                    if srcv is not None and mn in ("orr", "orrs", "and", "ands", "bic", "bics", "eor", "eors", "uxtab", "uxtah", "sxtab", "sxtah", "mla", "adc", "adcs"):
                        ev.append(("arith", srcv))
                        setreg(rd, ("idx", srcv))
                    else:
                        setreg(rd, None)
        if sp > max_sp: max_sp = sp
        out_events[a] = ev
        # tail calls / branches out
        ft, tg = succ[a]
        nxt = []
        if ft is not None: nxt.append(ft)
        for t in tg:
            if t in funcs and t != f:
                out_events[a] = ev + [("tail", t, tuple(regs[0:4]), sp)]
            else: nxt.append(t)
        st = (tuple(regs), sp, newit)
        for n in nxt:
            if n not in rec: continue
            if n not in state_in:
                state_in[n] = st; work.append(n)
            else:
                o = state_in[n]
                merged = tuple(x if x == y else None for x, y in zip(o[0], st[0]))
                msp = max(o[1], st[1])
                mit = o[2] if o[2] == st[2] else 0
                ns = (merged, msp, mit)
                if ns != o:
                    state_in[n] = ns; work.append(n)
    return body, out_events, max_sp

# comments (literal addresses) need the raw line: re-read
rec_comment = {}
for line in open("stock.dis"):
    m = line_re.match(line)
    if not m: continue
    a = int(m.group(1), 16)
    if a in insn_len and "@" in line:
        rec_comment[a] = line.split("@", 1)[1]

result = {}
for f in sorted(funcs):
    if f not in rec: continue
    body, events, max_sp = analyse(f)
    result[f] = (body, events, max_sp)
print("unknown mnemonics:", unknown_mn.most_common(40))
pickle.dump(dict(result=result, rec=rec, func_of=func_of), open("scan.pkl", "wb"))
nacc = sum(1 for f in result for a, evs in result[f][1].items() for e in evs if e[0] == "acc")
print("functions", len(result), "access events", nacc)
