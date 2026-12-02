import pickle, struct, collections
P = r"C:\Users\you\Downloads\OWON_HDS2202S_V2\extracted\mcu_app.bin"
BASE = 0x0800C800
d = open(P, "rb").read(); END = BASE + len(d)
ram = open(r"C:\Users\you\Downloads\OWON_HDS2202S_V2\extracted\sram_init.bin","rb").read()
sc = pickle.load(open("scan.pkl","rb")); cm = pickle.load(open("codemap.pkl","rb")); result = sc["result"]
ro = pickle.load(open("romap.pkl","rb"))
def w32(a): return struct.unpack_from("<I", d, a-BASE)[0]
# 1. font argument at text-draw call sites
for tgt, argi, nm in ((0x080340c4, 3, "draw_text r3=font"), (0x08034c78, None, "FUN_08034C78"), (0x08034b54, 1, "text_width r1=font"), (0x0802e3b4, None, "bigdigit 802e3b4"), (0x0802e574, None, "802e574"), (0x0801bb10, None, "draw_label")):
    c = collections.Counter(); fs = collections.defaultdict(set)
    for f,(body,events,msp) in result.items():
        for a,evs in events.items():
            for e in evs:
                if e[0] in ("call","tail") and e[1] == tgt:
                    key = tuple(v if isinstance(v, int) and v < 64 else "?" for v in e[2])
                    c[key[argi] if argi is not None else key] += 1
                    fs[key[argi] if argi is not None else "all"].add(f)
    print(nm, "sites", sum(c.values()), dict(c) if argi is not None else c.most_common(8))
    if argi is not None:
        for k, v in fs.items(): print("    font", k, "callers", " ".join(f"{x:07x}" for x in sorted(v))[:400])
# font table in .data 0x2000049C.. (8 pointers) and its users
print("font ptr table:", [hex(struct.unpack_from('<I', ram, 0x49C + 4*i)[0]) for i in range(8)])
# 2. gaps
def show(lo, hi):
    blk = d[lo-BASE:hi-BASE]
    refs = sorted(a for a in ro if lo <= a < hi)
    print(f"gap {lo:08X}..{hi:08X} {hi-lo} B: zero bytes {blk.count(0)}, 0xFF {blk.count(255)}, referenced addresses inside {len(refs)}: {[hex(a) for a in refs[:12]]}")
show(0x0804A1F0, 0x0804A496); show(0x08064C78, 0x08064EF4); show(0x08076E04, 0x08076E10); show(0x0807C4F0, END)
print("image end", hex(END), "slot end 0x0807D000, free after image", 0x0807D000 - END)
# wave table region strong refs
for a in sorted(ro):
    if 0x0806EB34 <= a < 0x08076E10 and any(k != "rodata" for k, w in ro[a]): print("  wave-region ref", hex(a), ro[a][:3])
# any code constant in the wave region computed by arithmetic? list consts in range from scan
vals = collections.Counter()
for f,(body,events,msp) in result.items():
    for a,evs in events.items():
        for e in evs:
            if e[0] == "const" and 0x08064EF4 <= e[1] < 0x08076E10: vals[(e[1], f)] += 1
print("  consts in 0x08064EF4..0x08076E10:", [(hex(v), hex(f), n) for (v, f), n in sorted(vals.items())])
# 4. string table base sites
for v in (0x08048A70,):
    words = [BASE+o for o in range(0, len(d)-3, 2) if struct.unpack_from("<I", d, o)[0] == v]
    print("words == 0x08048A70 at", [hex(x) for x in words])
vals = collections.defaultdict(set)
for f,(body,events,msp) in result.items():
    for a,evs in events.items():
        for e in evs:
            if e[0] in ("const", "acc") and 0x08048A70 <= e[1] < 0x0804A1F0: vals[e[1]].add(f)
print("constants inside the string tables:", {hex(k): [hex(x) for x in sorted(v)] for k, v in sorted(vals.items())})
# language byte 0x20001C68 writers / readers
rm = pickle.load(open("rammap.pkl","rb")); i = rm["info"].get(0x20001C68)
print("0x20001C68 language: R", dict(i["r"]), "W", dict(i["w"]), "funcs", [hex(x) for x in sorted(i["funcs"])], "wfuncs", [hex(x) for x in sorted(i["wfuncs"])])
