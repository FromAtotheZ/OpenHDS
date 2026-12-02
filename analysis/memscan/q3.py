import pickle, struct, collections
r = pickle.load(open("reach.pkl","rb")); G = r["G"]; fsize = r["fsize"]
rm = pickle.load(open("rammap.pkl","rb")); info = rm["info"]; fp = pickle.load(open("fptrs.pkl","rb"))
P = r"C:\Users\you\Downloads\OWON_HDS2202S_V2\extracted\mcu_app.bin"
d = open(P, "rb").read(); BASE = 0x0800C800
ram = open(r"C:\Users\you\Downloads\OWON_HDS2202S_V2\extracted\sram_init.bin","rb").read()
callers = collections.defaultdict(set)
for f, ts in G.items():
    for t in ts: callers[t].add(f)
def reach(roots):
    seen, work = set(), list(roots)
    while work:
        f = work.pop()
        if f in seen: continue
        seen.add(f); work += [t for t in G.get(f, ()) if t not in seen]
    return seen
for f in (0x0803f640, 0x0803dd10, 0x080381fc, 0x08015500, 0x08015594, 0x0802eb2c, 0x0801d7b8, 0x08020784, 0x0803d3a8):
    print(f"callers of {f:08x}: {[hex(x) for x in sorted(callers[f])][:14]}")
print(".data words 0x200005F0..0x2000060C:", [hex(struct.unpack_from('<I', ram, o)[0]) for o in range(0x5F0, 0x610, 4)])
for a in sorted(info):
    if 0x200005E0 <= a < 0x20000610 or 0x200006D8 <= a < 0x200006F4:
        i = info[a]; print(f"  {a:08X} ld{i['const']} funcs {[hex(x) for x in sorted(i['funcs'])]} ps{i['pstore']}")
vec = struct.unpack_from("<76I", d, 0)
isr_roots = {vec[15] & ~1, vec[36] & ~1, vec[53] & ~1, vec[54] & ~1} | set(fp["rp"].values())
I = reach(isr_roots)
print("functions reachable from interrupt handlers and USB callbacks:", len(I))
owners = {"FATFS 2000C7DC": 0x2000C7DC, "FIL 2000D80C": 0x2000D80C, "MSC 2000E8D4": 0x2000E8D4, "fb/get_buffer": None}
for nm, a in owners.items():
    fs = info[a]["funcs"] if a else {0x0802eb2c}
    print(nm, "referencing functions in ISR-reachable set:", [hex(x) for x in sorted(fs & I)], "of", [hex(x) for x in sorted(fs)])
fat_api = {0x080381fc: "f_open", 0x08037820: "f_lseek", 0x08038698: "f_write", 0x08038542: "f_sync", 0x08037800: "f_close", 0x08038372: "f_read", 0x080381a0: "f_mount", 0x080310d0: "disk_read", 0x0803116c: "disk_write"}
print("FatFs API reachable from ISR set:", [n for f, n in fat_api.items() if f in I])
print("get_buffer in ISR set:", 0x0802eb2c in I, "callers in I:", [hex(x) for x in sorted(callers[0x0802eb2c] & I)])
# MSC: do MSC functions call FatFs/disk functions or SPI flash directly
M = reach({0x0803f640})
print("FUN_0803F640 subtree:", [hex(x) for x in sorted(M)])
print("2000E8C4 :", {k: (dict(v) if hasattr(v, 'items') else v) for k, v in info[0x2000E8C4].items() if k in ('r','w','idx','funcs')})
