import pickle, struct, collections
P = r"C:\Users\you\Downloads\OWON_HDS2202S_V2\extracted\mcu_app.bin"
BASE = 0x0800C800
d = open(P, "rb").read()
cm = pickle.load(open("codemap.pkl","rb")); sc = pickle.load(open("scan.pkl","rb"))
rm = pickle.load(open("rammap.pkl","rb")); info = rm["info"]
dm = cm["datamark"]
def w32(a): return struct.unpack_from("<I", d, a-BASE)[0]
def poolwords(v): return sorted(t for t, sz in dm.items() if sz == 4 and BASE <= t < BASE+len(d)-3 and w32(t) == v)
def allwords(v):
    p = struct.pack("<I", v); out = []; i = -1
    while True:
        i = d.find(p, i+1)
        if i < 0: break
        out.append(BASE+i)
    return out
for name, v in (("fb", 0x20002BD2), ("buf1", 0x2000C1D2), ("buf2", 0x2000C42E), ("FATFS", 0x2000C7DC), ("FIL", 0x2000D80C), ("MSC buf", 0x2000E8D4),
                ("SCPI tree", 0x20000D6C), ("SCPI tree2", 0x2000154C), ("tb doubles", 0x20001A18), ("tb text", 0x20001B48), ("settings", 0x20001C60),
                ("scpi ctx", 0x20000834), ("0x200009EC", 0x200009EC), ("0x20000B18", 0x20000B18), ("uart rx", 0x20000C32), ("0x20002548", 0x20002548), ("0x20002928", 0x20002928), ("0x20002B0A", 0x20002B0A)):
    i = info.get(v, {})
    print(f"{name:11s} {v:08X}: pool words {[hex(x) for x in poolwords(v)]} any-aligned-occurrence {len(allwords(v))}; funcs {[hex(x) for x in sorted(i.get('funcs', []))][:10]} wfuncs {[hex(x) for x in sorted(i.get('wfuncs', []))]}")
# writes into the SCPI tree address range, any base
print("-- accesses with constant address inside SCPI tree 0x20000D6C..0x2000193C")
for a in sorted(info):
    if 0x20000D6C <= a < 0x2000193C:
        i = info[a]; print(f"  {a:08X} R{dict(i['r'])} W{dict(i['w'])} idx{i['idx']} funcs {[hex(x) for x in sorted(i['funcs'])]} wfuncs {[hex(x) for x in sorted(i['wfuncs'])]}")
# .data: objects never written
print("-- .data (0x20000000..0x20000834): addresses with any write")
written = sorted(a for a in info if a < 0x20000834 and info[a]["w"])
ro = sorted(a for a in info if a < 0x20000834 and not info[a]["w"])
print("written addrs", len(written), "read-only addrs", len(ro))
alla = sorted(a for a in info if a < 0x20000838)
runs = []
for n, a in enumerate(alla[:-1]):
    nxt = alla[n+1]
    i = info[a]
    if not i["w"] and not i["pstore"] and nxt - a >= 12:
        runs.append((a, nxt - a, sorted(i["funcs"]), dict(i["call"])))
tot = 0
for a, n, fs, calls in runs:
    tot += n
    print(f"  {a:08X} {n:4d} B never written by constant address; funcs {[hex(x) for x in fs][:5]} passed to {[(hex(t) if t>=0 else 'ind', k) for (t,k) in list(calls)[:5]]}")
print("total", tot)
