import struct, collections, pickle
P = r"C:\Users\you\Downloads\OWON_HDS2202S_V2\extracted\mcu_app.bin"
BASE = 0x0800C800
d = open(P, "rb").read()
ram = open(r"C:\Users\you\Downloads\OWON_HDS2202S_V2\extracted\sram_init.bin","rb").read()
sc = pickle.load(open("scan.pkl","rb"))
def w32(a): return struct.unpack_from("<I", d, a-BASE)[0]
T, N = 0x08048A70, 188
LO, HI = 0x08076E10, 0x0807C4F0
langs = [[w32(T + (l*N + i)*4) for i in range(N)] for l in range(8)]
eng = {p for p in langs[1] if LO <= p < HI}
non = {p for l in (0,2,3,4,5,6,7) for p in langs[l] if LO <= p < HI} - eng
other = collections.defaultdict(list)
for off in range(0, len(d) - 3, 4):
    a = BASE + off
    if T <= a < T + 8*N*4: continue
    v = w32(a)
    if LO <= v < HI: other[v].append(a)
for off in range(0, len(ram) - 3, 4):
    v = struct.unpack_from("<I", ram, off)[0]
    if LO <= v < HI: other[v].append(0x20000000 + off)
codec = collections.defaultdict(list)
for f,(body,events,msp) in sc["result"].items():
    for a,evs in events.items():
        for e in evs:
            if e[0] == "const" and LO <= e[1] < HI: codec[e[1]].append(a)
            if e[0] == "acc" and LO <= e[1] < HI: codec[e[1]].append(a)
def slen(p):
    e = d.index(b"\0", p-BASE); return e - (p-BASE) + 1
def cover(ptrs):
    c = bytearray(HI - LO)
    for p in ptrs:
        for k in range(min(slen(p), HI - p)): c[p - LO + k] = 1
    return c
c_eng, c_non, c_oth = cover(eng), cover(non), cover(set(other) | set(codec))
print("pool range", hex(LO), hex(HI), HI - LO)
print("bytes: English-table strings", sum(c_eng), "; other-table / code referenced strings", sum(c_oth), "; both", sum(1 for i in range(HI-LO) if c_eng[i] and c_oth[i]))
keep = bytearray(a | b for a, b in zip(c_eng, c_oth))
print("bytes that must stay (English or otherwise referenced):", sum(keep))
nonly = sum(1 for i in range(HI-LO) if c_non[i] and not keep[i])
unk = sum(1 for i in range(HI-LO) if not c_non[i] and not keep[i])
zero = sum(1 for i in range(HI-LO) if not c_non[i] and not keep[i] and d[LO-BASE+i] == 0)
print("non-English-only string bytes:", nonly, "; unreferenced by anything:", unk, "(of which zero padding", zero, ")")
# non-zero unreferenced bytes: where
runs = []; i = 0
while i < HI - LO:
    if not c_non[i] and not keep[i] and d[LO-BASE+i] != 0:
        j = i
        while j < HI - LO and not c_non[j] and not keep[j]: j += 1
        runs.append((LO+i, j-i)); i = j
    else: i += 1
print("non-zero unreferenced runs:", [(hex(a), n, d[a-BASE:a-BASE+16]) for a, n in runs][:12], len(runs))
# free runs with English strings left in place (free = not keep), merged with padding
free = []; i = 0
while i < HI - LO:
    if not keep[i]:
        j = i
        while j < HI - LO and not keep[j]: j += 1
        free.append((LO+i, j-i)); i = j
    else: i += 1
tot = sum(n for a, n in free)
print("free with English left in place:", tot, "bytes in", len(free), "runs;  >=64:", sum(n for a,n in free if n>=64), " >=256:", sum(n for a,n in free if n>=256), " >=1024:", sum(n for a,n in free if n>=1024))
print("largest:", [(hex(a), hex(a+n), n) for a, n in sorted(free, key=lambda x: -x[1])[:14]])
# what must stay, by position: extent of 'other' strings
oth_ptrs = sorted(set(other) | set(codec))
print("other-referenced strings:", len(oth_ptrs), "lowest", hex(oth_ptrs[0]), "highest", hex(oth_ptrs[-1]))
segs = []
for p in oth_ptrs:
    if segs and p - segs[-1][1] <= 64: segs[-1][1] = p + slen(p)
    else: segs.append([p, p + slen(p)])
print("other-referenced clusters:", [(hex(a), hex(b), b-a) for a, b in segs])
srcs = collections.Counter()
for p in oth_ptrs:
    for s in other.get(p, []): srcs[s & ~0xFF] += 1
print("where the other pointers live:", [(hex(k), v) for k, v in sorted(srcs.items())])
print("English strings above 0x8077000:", len([p for p in eng if p >= 0x8077000]), "last", hex(max(eng)))
pickle.dump(dict(keep=bytes(keep), free=free), open("strs2.pkl","wb"))
