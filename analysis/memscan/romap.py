import struct, collections, pickle
P = r"C:\Users\you\Downloads\OWON_HDS2202S_V2\extracted\mcu_app.bin"
BASE = 0x0800C800
d = open(P, "rb").read()
END = BASE + len(d)
ram = open(r"C:\Users\you\Downloads\OWON_HDS2202S_V2\extracted\sram_init.bin","rb").read()
sc = pickle.load(open("scan.pkl","rb")); cm = pickle.load(open("codemap.pkl","rb"))
func_of = sc["func_of"]
RO = 0x0804753C
refs = collections.defaultdict(set)     # flash data address -> set of (kind, where)
for f,(body,events,msp) in sc["result"].items():
    for a,evs in events.items():
        for e in evs:
            if e[0] in ("const", "acc", "arith") and isinstance(e[1], int) and RO <= e[1] < END: refs[e[1]].add(("code", f))
            if e[0] in ("call", "tail"):
                for v in e[2]:
                    if isinstance(v, int) and RO <= v < END: refs[v].add(("code", f))
# literal pool words not seen as const (e.g. loaded but untracked)
for t, sz in cm["datamark"].items():
    if sz == 4 and BASE <= t < END - 3:
        v = struct.unpack_from("<I", d, t - BASE)[0]
        if RO <= v < END: refs[v].add(("pool", func_of.get(t, t)))
# pointers inside rodata (aligned), excluding glyph bitmaps and wave tables (bulk data)
def bulk(a): return 0x0804A1F0 <= a < 0x08050B64 or 0x08050B64 <= a < 0x08076E10 and False
for a in range(RO & ~3, END - 3, 4):
    v = struct.unpack_from("<I", d, a - BASE)[0]
    if RO <= v < END and not (0x0804A1F0 <= a < 0x08047540):
        refs[v].add(("rodata", a))
for off in range(0, len(ram) - 3, 4):
    v = struct.unpack_from("<I", ram, off)[0]
    if RO <= v < END: refs[v].add(("data", 0x20000000 + off))
pickle.dump({k: sorted(v) for k, v in refs.items()}, open("romap.pkl", "wb"))
addrs = sorted(refs)
print("referenced rodata addresses", len(addrs))
# keep only refs from code / data / pool (strong) to print big objects
strong = sorted(a for a in addrs if any(k in ("code", "pool", "data") for k, w in refs[a]))
print("strong refs", len(strong))
for n, a in enumerate(strong):
    nxt = strong[n + 1] if n + 1 < len(strong) else END
    if nxt - a >= 600 and a < 0x08076E10:
        who = sorted({(k, w) for k, w in refs[a] if k != "rodata"})[:6]
        print(f"{a:08X} .. {nxt:08X} {nxt - a:6d}  refs {[(k, hex(w)) for k, w in who]}")
