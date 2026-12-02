"""RAM map from scan.pkl: every RAM address a register can hold as a constant or that is accessed
   with a constant address; who reads / writes it; where it escapes (call argument, stored, indexed)."""
import pickle, struct, collections, sys
P = r"C:\Users\you\Downloads\OWON_HDS2202S_V2\extracted\mcu_app.bin"
BASE = 0x0800C800
d = open(P, "rb").read()
sc = pickle.load(open("scan.pkl", "rb"))
cm = pickle.load(open("codemap.pkl", "rb"))
result, rec = sc["result"], sc["rec"]
def is_ram(v): return isinstance(v, int) and 0x20000000 <= v < 0x20010000
info = collections.defaultdict(lambda: dict(const=0, r=collections.Counter(), w=collections.Counter(), idx=0, arith=0,
                                            call=collections.Counter(), pstore=0, funcs=set(), wfuncs=set(), sites=[]))
for f, (body, events, max_sp) in result.items():
    for a, evs in events.items():
        for e in evs:
            if e[0] == "const" and is_ram(e[1]):
                info[e[1]]["const"] += 1; info[e[1]]["funcs"].add(f)
            elif e[0] == "acc" and is_ram(e[1]):
                i = info[e[1]]
                i[e[3]][e[2]] += 1; i["funcs"].add(f)
                if e[3] == "w": i["wfuncs"].add(f)
                if e[4] == "i": i["idx"] += 1
                i["sites"].append(a)
            elif e[0] == "arith" and is_ram(e[1]):
                info[e[1]]["arith"] += 1; info[e[1]]["funcs"].add(f)
            elif e[0] == "pstore":
                v = e[1] if isinstance(e[1], int) else (e[1][1] if isinstance(e[1], tuple) and e[1][0] == 'idx' else None)
                if is_ram(v): info[v]["pstore"] += 1; info[v]["funcs"].add(f)
            elif e[0] in ("call", "tail"):
                tgt = e[1]
                for k, v in enumerate(e[2]):
                    vv = v if isinstance(v, int) else (v[1] if isinstance(v, tuple) and v[0] == 'idx' else None)
                    if is_ram(vv):
                        info[vv]["call"][(tgt if isinstance(tgt, int) else -1, k)] += 1
                        info[vv]["funcs"].add(f)
# RAM pointers in data: literal pool words never loaded by a decoded instruction, rodata tables, .data image
cov = bytearray(len(d))
for a, L in cm["insn"].items():
    for k in range(L): cov[a - BASE + k] = 1
dataptr = collections.defaultdict(list)
for off in range(0, len(d) - 3, 4):
    if cov[off]: continue
    v = struct.unpack_from("<I", d, off)[0]
    if is_ram(v): dataptr[v].append(BASE + off)
ram = open(r"C:\Users\you\Downloads\OWON_HDS2202S_V2\extracted\sram_init.bin", "rb").read()
for off in range(0, len(ram) - 3, 4):
    v = struct.unpack_from("<I", ram, off)[0]
    if is_ram(v): dataptr[v].append(0x20000000 + off)
loaded = set(info)
only_data = {v: s for v, s in dataptr.items() if v not in loaded}
pickle.dump(dict(info={k: dict(v) for k, v in info.items()}, dataptr=dict(dataptr)), open("rammap.pkl", "wb"))
addrs = sorted(set(info) | set(only_data))
out = open("rammap.txt", "w")
for n, a in enumerate(addrs):
    i = info.get(a)
    nxt = addrs[n + 1] if n + 1 < len(addrs) else 0x20010000
    if i:
        rs = ",".join(f"{s}x{c}" for s, c in sorted(i["r"].items()))
        ws = ",".join(f"{s}x{c}" for s, c in sorted(i["w"].items()))
        calls = " ".join(f"{t:08x}/r{k}" if t >= 0 else f"ind/r{k}" for (t, k), c in sorted(i["call"].items())[:6])
        fl = " ".join(f"{x:08x}" for x in sorted(i["funcs"])[:5])
        out.write(f"{a:08X} gap {nxt - a:6d}  ld {i['const']:3d} R[{rs}] W[{ws}] idx {i['idx']} ar {i['arith']} ps {i['pstore']} call[{calls}] nf {len(i['funcs'])} f[{fl}]"
                  + (f" dataptr@{dataptr[a][0]:08x}" if a in dataptr else "") + "\n")
    else:
        out.write(f"{a:08X} gap {nxt - a:6d}  DATA-POINTER ONLY at {' '.join(f'{x:08x}' for x in only_data[a][:6])}\n")
out.close()
print("distinct RAM addresses", len(addrs), "only in data", len(only_data))
tot = sum(sum(i["r"].values()) + sum(i["w"].values()) for i in info.values())
print("constant-address accesses", tot)
# big gaps
print("gaps >= 64 bytes:")
for n, a in enumerate(addrs):
    nxt = addrs[n + 1] if n + 1 < len(addrs) else 0x20010000
    if nxt - a >= 64: print(f"  {a:08X} .. {nxt:08X}  {nxt - a}")
