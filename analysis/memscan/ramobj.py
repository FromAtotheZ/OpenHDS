"""Condensed RAM object list: clusters of scalars, and every base that is indexed / passed / followed by a gap."""
import pickle, sys
rm = pickle.load(open("rammap.pkl", "rb"))
info, dataptr = rm["info"], rm["dataptr"]
def fontsrc(srcs): return all(0x0804A496 <= s < 0x08064EF4 or 0x08076E10 <= s for s in srcs)
addrs = sorted(set(info) | {a for a, s in dataptr.items() if not fontsrc(s)})
lo = int(sys.argv[1], 16) if len(sys.argv) > 1 else 0x20000000
hi = int(sys.argv[2], 16) if len(sys.argv) > 2 else 0x20010000
minor = []
def flush():
    global minor
    if minor:
        a0, a1, n = minor[0][0], minor[-1][0] + minor[-1][1], len(minor)
        fs = set()
        for m in minor: fs |= m[2]
        print(f"  {a0:08X}..{a1:08X} {a1 - a0:5d} B  {n} scalars, {len(fs)} funcs")
    minor = []
for n, a in enumerate(addrs):
    if not (lo <= a < hi): continue
    nxt = addrs[n + 1] if n + 1 < len(addrs) else 0x20010000
    i = info.get(a)
    gap = nxt - a
    if i is None:
        flush(); print(f"{a:08X} +{gap:<6d} pointer in data only: {[hex(x) for x in dataptr[a][:4]]}")
        continue
    sizes = set(i["r"]) | set(i["w"])
    big = gap > 16 or i["idx"] or i["arith"] or i["call"] or i["pstore"]
    if not big:
        minor.append((a, max(sizes) if sizes else gap, i["funcs"])); continue
    flush()
    rs = ",".join(f"{s}x{c}" for s, c in sorted(i["r"].items()))
    ws = ",".join(f"{s}x{c}" for s, c in sorted(i["w"].items()))
    calls = " ".join(f"{t:07x}/r{k}" if t >= 0 else f"ind/r{k}" for (t, k), c in sorted(i["call"].items())[:8])
    fl = " ".join(f"{x:07x}" for x in sorted(i["funcs"])[:6])
    print(f"{a:08X} +{gap:<6d} ld{i['const']} R[{rs}] W[{ws}] idx{i['idx']} ar{i['arith']} ps{i['pstore']} nf{len(i['funcs'])} call[{calls}] f[{fl}]")
flush()
