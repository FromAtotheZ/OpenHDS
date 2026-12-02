"""Interprocedural taint of a buffer pointer: which stock functions receive it (register or stack
   argument), which read / write memory through it, where it is stored.
   usage: taint.py fb | buf1 | buf2 | fil     (source = get_buffer(n) result, or a literal address)"""
import pickle, re, sys, io, contextlib, collections
with contextlib.redirect_stdout(io.StringIO()):
    import scan as SC
rec, succ, funcs = SC.rec, SC.succ, SC.funcs
REG, split_mn, parse_mem, reglist, body_of, w32 = SC.REG, SC.split_mn, SC.parse_mem, SC.reglist, SC.body_of, SC.w32
EX = pickle.load(open("extra.pkl", "rb"))
what = sys.argv[1] if len(sys.argv) > 1 else "fb"
GETBUF = 0x0802eb2c
SRC_ARG = {"fb": 0, "buf1": 1, "buf2": 2}.get(what)
SRC_LIT = {"fil": 0x2000D80C, "fatfs": 0x2000C7DC, "msc": 0x2000E8D4}.get(what)
T, TD = "T", "TD"
def tagged(v): return v in (T, TD)
def merge(a, b):
    if a == b: return a
    if tagged(a) or tagged(b): return TD
    return None
access = collections.defaultdict(lambda: collections.Counter())   # func -> Counter((rw, size, 'direct'/'derived'))
recv = collections.defaultdict(set)      # func -> set of param names it receives the pointer in
passes = collections.defaultdict(set)    # func -> set of callees it passes the pointer to
globals_t = {}                           # RAM address -> tag (pointer stored in a global)
gstore = collections.defaultdict(set)
ret_t = set()                            # functions returning the pointer
contexts = {}                            # (func, frozenset(params)) -> done
work = []
def want(f, params):
    key = (f, frozenset(params))
    if key not in contexts and f in rec:
        contexts[key] = False; work.append(key)

def run(f, params):
    regs0 = [None] * 13
    slots0 = {}
    for p in params:
        if p[0] == "r": regs0[int(p[1:])] = T
        else: slots0[int(p[1:]) * 4] = T
    if params: recv[f] |= set(params)
    state = {f: (tuple(regs0), tuple(sorted(slots0.items())), 0)}
    wl = [f]; visits = collections.Counter()
    while wl:
        a = wl.pop()
        regs, slots, sp = state[a]
        regs = list(regs); slots = dict(slots)
        visits[a] += 1
        if visits[a] > 40: continue
        mn_raw, ops = rec[a]
        mn, cond = split_mn(mn_raw)
        parts = [p.strip() for p in re.split(r",\s*(?![^\[]*\])(?![^{]*\})", ops)] if ops else []
        rd = REG.get(parts[0]) if parts else None
        def R(r): return regs[r] if r is not None and r <= 12 else None
        def setr(r, v):
            if r is not None and r <= 12: regs[r] = v
        if mn in SC.SIZE or mn in ("vldr", "vstr"):
            mem = parse_mem(ops)
            store = mn.startswith("str") or mn == "vstr"
            size = (8 if parts[0].startswith("d") else 4) if mn in ("vldr", "vstr") else SC.SIZE[mn]
            if mem:
                rn, off, rm, sh, wb, post = mem
                if rn == 15:
                    v = None
                    mm = re.search(r"\(([0-9a-f]+)", SC.rec_comment.get(a, ""))
                    if mm and mn == "ldr":
                        v = w32(int(mm.group(1), 16))
                        if SRC_LIT is not None and v == SRC_LIT: v = T
                    setr(rd, v)
                elif rn == 13:
                    slot = (off or 0) - sp
                    if store:
                        if rm is None:
                            v = R(REG.get(parts[0]))
                            if tagged(v): slots[slot] = v
                            else: slots.pop(slot, None)
                    else:
                        setr(rd, slots.get(slot) if rm is None and mn == "ldr" else None)
                        if mn == "ldrd": setr(REG.get(parts[1]), None)
                else:
                    bv = R(rn); iv = R(rm) if rm is not None else None
                    if tagged(bv) or tagged(iv):
                        kind = "direct" if (bv == T and rm is None) else "derived"
                        access[f][("w" if store else "r", size)] += 1
                    if store:
                        v = R(REG.get(parts[0]))
                        if tagged(v) and isinstance(bv, int) and rm is None and 0x20000000 <= bv + (off or 0) < 0x20010000:
                            globals_t[bv + (off or 0)] = v; gstore[bv + (off or 0)].add(f)
                        elif tagged(v) and not tagged(bv):
                            gstore["via pointer"].add(f)
                    else:
                        v = None
                        if isinstance(bv, int) and rm is None and mn == "ldr" and (bv + (off or 0)) in globals_t: v = T
                        if mn != "vldr": setr(rd, v)
                        if mn == "ldrd": setr(REG.get(parts[1]), None)
                    if wb and rn is not None and rn <= 12 and not tagged(regs[rn]): regs[rn] = None
        elif mn in ("mov", "movs", "cpy", "movw") and len(parts) == 2:
            if parts[1].startswith("#"): setr(rd, SC.imm(parts[1]) & 0xFFFFFFFF)
            else: setr(rd, R(REG.get(parts[1])))
        elif mn == "movt":
            old = R(rd); setr(rd, ((old & 0xFFFF) | (SC.imm(parts[1]) << 16)) if isinstance(old, int) else None)
            if SRC_LIT is not None and R(rd) == SRC_LIT: setr(rd, T)
        elif mn in ("add", "adds", "addw", "sub", "subs", "subw"):
            srcs = [parts[0], parts[1]] if len(parts) == 2 else parts[1:]
            r1 = REG.get(srcs[0])
            if rd == 13:
                if r1 == 13 and srcs[1].startswith("#"): sp += (SC.imm(srcs[1]) if mn.startswith("sub") else -SC.imm(srcs[1]))
            elif r1 == 13:
                setr(rd, None)
            else:
                v1 = R(r1); v2 = R(REG.get(srcs[1])) if not srcs[1].startswith("#") else None
                if tagged(v1) or tagged(v2): setr(rd, TD)
                elif isinstance(v1, int) and srcs[1].startswith("#"):
                    setr(rd, (v1 + (SC.imm(srcs[1]) if mn.startswith("add") else -SC.imm(srcs[1]))) & 0xFFFFFFFF)
                else: setr(rd, None)
        elif mn in ("push",) or (mn == "stmdb" and parts[0].startswith("sp")):
            rl = [r for r in reglist(ops) if isinstance(r, int)]
            sp += 4 * len(rl)
            for i, r in enumerate(sorted(rl)):
                v = R(r)
                if tagged(v): slots[-sp + 4 * i] = v
                else: slots.pop(-sp + 4 * i, None)
        elif mn in ("pop",) or (mn == "ldmia" and parts[0].startswith("sp")):
            rl = [r for r in reglist(ops) if isinstance(r, int)]
            for i, r in enumerate(sorted(rl)):
                setr(r, slots.get(-sp + 4 * i))
            sp -= 4 * len(rl)
        elif mn in ("vpush", "vpop"):
            n = 0
            for r in reglist(ops):
                if isinstance(r, str) and "-" in r:
                    x, y = r.split("-"); n += (int(y[1:]) - int(x[1:]) + 1) * (8 if x[0] == "d" else 4)
                else: n += 8 if str(r)[0] == "d" else 4
            sp += n if mn == "vpush" else -n
        elif mn in ("bl", "blx"):
            tg = []
            if mn == "bl" or (parts and parts[0] not in REG):
                try: tg = [int(parts[0], 16)]
                except ValueError: tg = []
            else: tg = EX.get(a, [])
            params = set()
            for k in range(4):
                if tagged(regs[k]): params.add(f"r{k}")
            for slot, v in slots.items():
                k = (slot + sp) // 4
                if tagged(v) and 0 <= k < 12 and (slot + sp) % 4 == 0 and slot < 0: params.add(f"s{k}")
            isget = GETBUF in tg
            arg0 = regs[0]
            if params:
                for t in tg:
                    if t == GETBUF: continue
                    passes[f].add(t)
                    want(t, {p for p in params if p[0] == "r" or True})
            for r in (0, 1, 2, 3, 12): regs[r] = None
            if isget and SRC_ARG is not None and arg0 == SRC_ARG: regs[0] = T
            if any(t in ret_t for t in tg): regs[0] = T
        elif mn in ("bx",) and parts and parts[0] == "lr":
            if tagged(regs[0]) and f != GETBUF: pass
        elif mn in SC.NODEST or mn in ("b", "cbz", "cbnz"):
            pass
        else:
            if rd is not None and rd <= 12:
                src_t = any(tagged(R(REG.get(p_))) for p_ in parts[1:])
                regs[rd] = TD if (src_t and mn in ("orr", "orrs", "and", "ands", "bic", "uxtab", "mla", "adc")) else None
                if mn in ("umull", "smull", "umlal", "smlal") and len(parts) > 1: setr(REG.get(parts[1]), None)
        ft, tgs = succ[a]
        nxt = [] if ft is None else [ft]
        for t in tgs:
            if t in funcs and t != f:
                params = {f"r{k}" for k in range(4) if tagged(regs[k])}
                if params: passes[f].add(t); want(t, params)
            else: nxt.append(t)
        st = (tuple(regs), tuple(sorted(slots.items())), sp)
        for n in nxt:
            if n not in rec: continue
            if n not in state: state[n] = st; wl.append(n)
            else:
                o = state[n]
                mr = tuple(merge(x, y) for x, y in zip(o[0], st[0]))
                os_, ns_ = dict(o[1]), dict(st[1])
                ms = {k: merge(os_.get(k), ns_.get(k)) for k in set(os_) | set(ns_)}
                ms = tuple(sorted((k, v) for k, v in ms.items() if tagged(v)))
                new = (mr, ms, max(o[2], st[2]))
                if new != o: state[n] = new; wl.append(n)

# seeds: every function (for the get_buffer / literal source); then parameter contexts
for f in sorted(funcs):
    if f in rec: want(f, set())
rounds = 0
while work:
    key = work.pop()
    g0 = len(globals_t)
    run(*key)
    if len(globals_t) != g0:            # a new global holds the pointer: redo everything once
        for k in list(contexts): work.append(k)
    rounds += 1
    if rounds > 40000: print("gave up"); break
print(f"== taint '{what}': contexts {len(contexts)}, functions receiving the pointer {len(recv)}, accessing through it {len(access)}")
print("stored in globals:", {(hex(k) if isinstance(k, int) else k): [hex(x) for x in sorted(v)] for k, v in gstore.items()})
for f in sorted(set(recv) | set(access) | set(passes)):
    acc = access.get(f)
    a_s = " ".join(f"{rw}{sz}x{n}" for (rw, sz), n in sorted(acc.items())) if acc else "-"
    print(f"{f:08x} recv[{','.join(sorted(recv.get(f, [])))}] access[{a_s}] passes_to[{' '.join(f'{x:07x}' for x in sorted(passes.get(f, [])))[:200]}]")
pickle.dump(dict(access={k: dict(v) for k, v in access.items()}, recv=dict(recv), passes=dict(passes)), open(f"taint_{what}.pkl", "wb"))
