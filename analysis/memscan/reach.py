import pickle, struct, sys, io, contextlib, collections
sys.argv = ["stack.py", "extra.pkl"]
with contextlib.redirect_stdout(io.StringIO()):
    import stack as S
P = r"C:\Users\you\Downloads\OWON_HDS2202S_V2\extracted\mcu_app.bin"
BASE = 0x0800C800
d = open(P, "rb").read()
END = BASE + len(d)
cm = pickle.load(open("codemap.pkl","rb")); sc = pickle.load(open("scan.pkl","rb")); fp = pickle.load(open("fptrs.pkl","rb"))
rm = pickle.load(open("rammap.pkl","rb")); info = rm["info"]
funcs = cm["funcs"]; result = sc["result"]
def w32(a): return struct.unpack_from("<I", d, a-BASE)[0]
# graph
G = collections.defaultdict(set)
for f in S.edges:
    for site, t, spc in S.edges[f]: G[f].add(t)
for f in S.indirect:
    for site, spc, known in S.indirect[f]:
        for t in S.EXTRA.get(site, []): G[f].add(t)
        if known: G[f].add(known)
for f,(body,events,msp) in result.items():
    for a,evs in events.items():
        for e in evs:
            if e[0] == "const" and (e[1] & 1) and (e[1] & ~1) in funcs and 0x0800C930 <= e[1] < 0x08047700: G[f].add(e[1] & ~1)
vec = struct.unpack_from("<76I", d, 0)
ROOTS = {v & ~1 for v in vec[1:] if v} | {0x0800DCCE, 0x08026DA4, 0x0803D498} | set(fp["rp"].values())
fsize = {f: sum(cm["insn"][a] for a in result[f][0]) for f in result}
def reach(cut=frozenset()):
    seen, work = set(), [r for r in ROOTS if r not in cut]
    while work:
        f = work.pop()
        if f in seen or f in cut: continue
        seen.add(f)
        work += [t for t in G.get(f, ()) if t not in seen and t not in cut]
    return seen
A = reach()
print("functions", len(result), "reachable from the vectors / main / .data callbacks:", len(A), "code bytes", sum(fsize[f] for f in A if f in fsize))
un = sorted(f for f in result if f not in A)
print("NOT reachable (only via tables that no resolved call site uses):", len(un), "bytes", sum(fsize[f] for f in un))
print("  ", " ".join(f"{f:07x}({fsize[f]})" for f in un))
def ram_only(funcset):
    out = []
    for a, i in info.items():
        if i["funcs"] and i["funcs"] <= funcset: out.append(a)
    return sorted(out)
def excl(name, cut):
    cut = frozenset(cut)
    B = reach(cut)
    ex = sorted(A - B)
    nb = sum(fsize.get(f, 0) for f in ex)
    ro = ram_only(set(ex))
    print(f"== {name}: cut {len(cut)} entry functions -> {len(ex)} functions only reachable through them, {nb} bytes of code; RAM addresses used only by them: {len(ro)}")
    return ex, ro
wc, wr = excl("Wave Calc", {0x080447F4, 0x08044868, 0x08044930, 0x08044714, 0x08044694, 0x0803BF30, 0x0803BF3C, 0x0803BF5C, 0x0803BAE8})
print("  funcs:", " ".join(f"{f:07x}({fsize.get(f,0)})" for f in wc)); print("  ram:", " ".join(f"{a:08X}" for a in wr))
sx, sr = excl("replaced SCPI setters (SECurity, VIDEO, VOLFULL, SERial)", {0x0801C638, 0x08040BD4, 0x08040C98, 0x0801C6A8})
print("  funcs:", " ".join(f"{f:07x}({fsize.get(f,0)})" for f in sx)); print("  ram:", " ".join(f"{a:08X}" for a in sr))
fx, fr = excl("factory SCPI: PRACTISE:TXT?, DOWNload:TXT", {0x0803B7AC, 0x0802021C})
print("  funcs:", " ".join(f"{f:07x}({fsize.get(f,0)})" for f in fx)); print("  ram:", " ".join(f"{a:08X}" for a in fr))
gen_scpi = {h for h in fp["scpi"] if 0x0802b000 <= h < 0x0802c480}
gx, gr = excl("generator mode (display 802caf4, keys 802a5d8, init 8045ee4, generator SCPI handlers)", {0x0802caf4, 0x0802a5d8, 0x08045ee4} | gen_scpi)
print("  first funcs:", " ".join(f"{f:07x}({fsize.get(f,0)})" for f in gx[:40])); 
def spans(ro):
    runs = []
    for a in ro:
        if runs and a - runs[-1][1] <= 16: runs[-1][1] = a
        else: runs.append([a, a])
    return [(hex(a), hex(b), b - a) for a, b in runs if b - a >= 16]
print("  ram spans:", spans(gr))
dx, dr = excl("DMM mode (display 803dea8, keys 8035b7c, task 801509c)", {0x0803dea8, 0x08035b7c, 0x0801509c})
print("  ram spans:", spans(dr))
mx, mr = excl("USB mass storage class (803dd10 / 803f640)", {0x0803dd10, 0x0803f640, 0x0803dd98, 0x0803dd64, 0x0803ddd8})
print("  funcs:", " ".join(f"{f:07x}({fsize.get(f,0)})" for f in mx)); print("  ram spans:", spans(mr))
pickle.dump(dict(A=A, fsize=fsize, G={k: sorted(v) for k, v in G.items()}), open("reach.pkl", "wb"))
