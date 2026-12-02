"""Recursive-descent Thumb-2 code finder for the stock app image. Output: codemap.pkl
   (instruction start addresses with lengths, literal data marks, function entries)."""
import struct, sys, pickle
P = r"C:\Users\you\Downloads\OWON_HDS2202S_V2\extracted\mcu_app.bin"
BASE = 0x0800C800
d = open(P, "rb").read()
END = BASE + len(d)
def hw(a): return struct.unpack_from("<H", d, a - BASE)[0]
def w32(a): return struct.unpack_from("<I", d, a - BASE)[0]
def sx(v, bits): return v - (1 << bits) if v & (1 << (bits - 1)) else v

insn = {}        # addr -> length
succ = {}        # addr -> (fallthrough or None, [branch targets])
datamark = {}    # addr -> size (literal pool words etc.)
funcs = set()
calls = {}       # caller insn addr -> target
tables = {}      # tbb/tbh addr -> (table addr, n, size)
adr_targets = {}
bad = []

def decode_flow(a, itleft):
    h = hw(a)
    targets, calltg, fall = [], [], True
    if h >= 0xE800:               # 32-bit
        h2 = hw(a + 2)
        L = 4
        if (h & 0xF800) == 0xF000 and (h2 & 0x8000):
            s = (h >> 10) & 1; j1 = (h2 >> 13) & 1; j2 = (h2 >> 11) & 1
            if (h2 & 0x1000):   # BL (D000) / B.W (9000)
                i1 = (~(j1 ^ s)) & 1; i2 = (~(j2 ^ s)) & 1
                off = sx((s << 24) | (i1 << 23) | (i2 << 22) | ((h & 0x3FF) << 12) | ((h2 & 0x7FF) << 1), 25)
                t = a + 4 + off
                if h2 & 0x4000: calltg.append(t)
                else:
                    targets.append(t); fall = False
            elif (h2 & 0x5000) == 0x0000:
                cond = (h >> 6) & 0xF
                if cond < 0xE:
                    off = sx((s << 20) | (j2 << 19) | (j1 << 18) | ((h & 0x3F) << 12) | ((h2 & 0x7FF) << 1), 21)
                    targets.append(a + 4 + off)
        elif (h & 0xFFF0) == 0xE8D0 and (h2 & 0xFFE0) == 0xF000:      # TBB/TBH
            rn = h & 0xF; half = (h2 >> 4) & 1
            fall = False
            if rn == 15:
                tb = a + 4; i = 0; mint = END; sz = 2 if half else 1
                tg = []
                while tb + i * sz < mint:
                    e = hw(tb + i * sz) if half else d[tb + i - BASE]
                    t = a + 4 + 2 * e
                    i += 1
                    if e == 0: continue                # the pad byte of an odd-length tbb table
                    tg.append(t); mint = min(mint, t)
                    if i > 600: break
                tables[a] = (tb, i, sz)
                datamark[tb] = i * sz
                targets += tg
            else:
                bad.append((a, "tbb non-pc"))
        elif h == 0xE8BD and (h2 & 0x8000): fall = False             # pop.w {..pc}
        elif (h & 0xFFD0) == 0xE890 and (h2 & 0x8000): fall = False   # ldmia with pc
        elif h == 0xF85D and h2 == 0xFB04: fall = False               # ldr pc,[sp],#4
        elif (h & 0xFF7F) == 0xF85F and (h2 >> 12) == 15:
            fall = False; bad.append((a, "ldr pc literal"))
        elif (h & 0xFFF0) in (0xF8D0, 0xF850) and (h2 >> 12) == 15 and (h & 0xF) != 15:
            fall = False; bad.append((a, "ldr pc,[rn]"))
        # literal loads
        if (h & 0xFF7F) in (0xF85F, 0xF83F, 0xF81F, 0xF91F, 0xF93F):
            u = (h >> 7) & 1; imm = h2 & 0xFFF
            t = ((a + 4) & ~3) + (imm if u else -imm)
            datamark[t] = max(datamark.get(t, 0), {0xF85F: 4, 0xF83F: 2, 0xF81F: 1, 0xF91F: 1, 0xF93F: 2}[h & 0xFF7F])
        elif (h & 0xFE5F) == 0xE85F and (h & 0x0120) != 0:           # LDRD literal
            u = (h >> 7) & 1; imm = (h2 & 0xFF) * 4
            t = ((a + 4) & ~3) + (imm if u else -imm)
            datamark[t] = max(datamark.get(t, 0), 8)
        elif (h & 0xFF3F) == 0xED1F and ((h2 >> 8) & 0xE) == 0xA:    # VLDR literal
            u = (h >> 7) & 1; imm = (h2 & 0xFF) * 4
            t = ((a + 4) & ~3) + (imm if u else -imm)
            datamark[t] = max(datamark.get(t, 0), 8 if (h2 >> 8) & 1 else 4)
        elif (h & 0xFBFF) in (0xF20F, 0xF2AF) and not (h2 & 0x8000):  # ADR.W
            imm = ((h >> 10) & 1) << 11 | ((h2 >> 12) & 7) << 8 | (h2 & 0xFF)
            t = ((a + 4) & ~3) + (imm if (h & 0xFBFF) == 0xF20F else -imm)
            adr_targets[a] = t
        return L, targets, fall, calltg, max(0, itleft - 1)
    L = 2
    newit = max(0, itleft - 1)
    if (h & 0xF000) == 0xD000:
        cond = (h >> 8) & 0xF
        if cond < 0xE: targets.append(a + 4 + sx(h & 0xFF, 8) * 2)
        elif cond == 0xE: fall = False                # UDF
    elif (h & 0xF800) == 0xE000:
        targets.append(a + 4 + sx(h & 0x7FF, 11) * 2); fall = False
    elif (h & 0xFF87) == 0x4700: fall = False        # bx
    elif (h & 0xF500) == 0xB100:
        targets.append(a + 4 + ((((h >> 9) & 1) << 5 | ((h >> 3) & 0x1F)) << 1))
    elif (h & 0xFF00) == 0xBD00: fall = False        # pop {pc}
    elif (h & 0xFF87) == 0x4687: fall = False; bad.append((a, "mov pc"))
    elif (h & 0xFF87) == 0x4487: fall = False; bad.append((a, "add pc"))
    elif (h & 0xFF00) == 0xBF00 and (h & 0xF):
        m = h & 0xF
        n = 4 - ((m & -m).bit_length() - 1)
        newit = n
    elif (h & 0xF800) == 0x4800:
        t = ((a + 4) & ~3) + (h & 0xFF) * 4
        datamark[t] = max(datamark.get(t, 0), 4)
    elif (h & 0xF800) == 0xA000:
        adr_targets[a] = ((a + 4) & ~3) + (h & 0xFF) * 4
    return L, targets, fall, calltg, newit

def descend(start):
    work = [(start, 0)]
    while work:
        a, it = work.pop()
        while True:
            if a in insn: break
            if not (BASE <= a < END - 1) or a & 1:
                bad.append((a, "out of range")); break
            L, tg, fall, ctg, newit = decode_flow(a, it)
            insn[a] = L
            cond_ctx = it > 0          # inside IT block: flow-ending insns are conditional
            succ[a] = ((a + L) if (fall or cond_ctx) else None, list(tg))
            for t in ctg:
                calls[a] = t
                if t not in funcs:
                    funcs.add(t); work.append((t, 0))
            for t in tg:
                work.append((t, 0))
            if not fall and not cond_ctx: break
            a += L; it = newit

vec = struct.unpack_from("<76I", d, 0)
roots = sorted({v & ~1 for v in vec[1:] if v} | {0x0800DCCE, 0x08026DA4})
for r in roots:
    funcs.add(r); descend(r)
print("after vectors: insns", len(insn), "funcs", len(funcs))
CODE_LO = BASE + 0x130
CODE_HI = 0x08047700
ram = open(r"C:\Users\you\Downloads\OWON_HDS2202S_V2\extracted\sram_init.bin", "rb").read()
ptr_src = {}
def is_cp(v): return (v & 1) and CODE_LO <= v < CODE_HI
def scan_pointers():
    new = []
    # (a) literal pool words referenced by decoded ldr-literal instructions
    for t, sz in list(datamark.items()):
        if sz == 4 and BASE <= t < END - 3:
            v = w32(t)
            if is_cp(v) and (v & ~1) not in insn: new.append((v & ~1, t))
    # (b) rodata pointer tables: odd code pointer whose aligned neighbour is a code pointer or 0
    lo = (max(insn) + 4) & ~3
    for a in range(max(lo, 0x08047540), END - 3, 4):
        if 0x0804A496 <= a < 0x08050B64: continue      # CJK glyph bitmaps (false hits 0x800fc7e, 0x800fefe = data)
        v = w32(a)
        if is_cp(v) and (v & ~1) not in insn:
            nb = [w32(x) for x in (a - 4, a + 4) if BASE <= x < END - 3]
            if any(is_cp(x) or x == 0 for x in nb): new.append((v & ~1, a))
    # (c) initialised RAM
    for off in range(0, len(ram) - 3, 4):
        v = struct.unpack_from("<I", ram, off)[0]
        if is_cp(v) and (v & ~1) not in insn: new.append((v & ~1, 0x20000000 + off))
    return new
for it in range(30):
    new = scan_pointers()
    if not new: break
    for t, src in new:
        if t not in insn:
            ptr_src.setdefault(t, src)
            funcs.add(t); descend(t)
    print("iter", it, "new ptr targets", len(new), "insns", len(insn), "funcs", len(funcs))
print("bad:", [(hex(a), m) for a, m in bad][:40])
hi = max(insn)
print("highest insn", hex(hi))
pickle.dump(dict(succ=succ, insn=insn, datamark=datamark, funcs=funcs, calls=calls, tables=tables, adr=adr_targets, ptr_src=ptr_src), open("codemap.pkl", "wb"))
gh = set()
for line in open(r"C:\Users\you\Downloads\OWON_HDS2202S_V2\analysis\functions.tsv"):
    p = line.split("\t")
    if p[0] != "address": gh.add(int(p[0], 16))
print("ghidra funcs", len(gh), "mine", len(funcs), "ghidra-not-insn", len([g for g in gh if g not in insn]), "mine-not-ghidra", len(funcs - gh))
print("ghidra funcs not decoded:", [hex(g) for g in sorted(gh) if g not in insn][:80])
print("my funcs not in ghidra:", [hex(g) for g in sorted(funcs - gh)][:80])
