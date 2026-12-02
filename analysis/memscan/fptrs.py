"""Address-taken functions: code pointers in literal pools, read-only tables and the .data image.
   Output fptrs.pkl (used by extra.py, stack*.py, reach.py)."""
import pickle, struct, collections
P = r"C:\Users\you\Downloads\OWON_HDS2202S_V2\extracted\mcu_app.bin"
BASE = 0x0800C800
d = open(P, "rb").read()
cm = pickle.load(open("codemap.pkl", "rb"))
insn, funcs, dm = cm["insn"], cm["funcs"], cm["datamark"]
ram = open(r"C:\Users\you\Downloads\OWON_HDS2202S_V2\extracted\sram_init.bin", "rb").read()
def w32(a): return struct.unpack_from("<I", d, a - BASE)[0]
def is_cp(v): return (v & 1) and 0x0800C930 <= v < 0x08047700 and (v & ~1) in funcs
pool = collections.defaultdict(list)
for t, sz in dm.items():
    if sz == 4 and BASE <= t < BASE + len(d) - 3:
        v = w32(t)
        if is_cp(v): pool[v & ~1].append(t)
scpi = {f for f, srcs in pool.items() if all(0x0801D7B8 <= s < 0x0801E360 for s in srcs)}   # SCPI tree builder's pool
ro = collections.defaultdict(list)
for a in range(0x08047540, BASE + len(d) - 3, 4):
    if 0x0804A496 <= a < 0x08050B64: continue
    v = w32(a)
    if is_cp(v): ro[v & ~1].append(a)
rp = {}
for off in range(0, len(ram) - 3, 4):
    v = struct.unpack_from("<I", ram, off)[0]
    if is_cp(v): rp[0x20000000 + off] = v & ~1
print("literal-pool code pointers", len(pool), "of which SCPI handlers", len(scpi), "; table pointers", len(ro), "; .data pointers", len(rp))
pickle.dump(dict(pool=dict(pool), scpi=scpi, ro=dict(ro), rp=rp), open("fptrs.pkl", "wb"))
