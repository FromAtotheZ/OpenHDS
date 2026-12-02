import struct, collections, pickle
P = r"C:\Users\you\Downloads\OWON_HDS2202S_V2\extracted\mcu_app.bin"
BASE = 0x0800C800
d = open(P, "rb").read()
ram = open(r"C:\Users\you\Downloads\OWON_HDS2202S_V2\extracted\sram_init.bin","rb").read()
def w32(a): return struct.unpack_from("<I", d, a-BASE)[0]
T, N = 0x08048A70, 188
LO, HI = 0x08076E10, 0x0807C4F0
langs = [[w32(T + (l*N + i)*4) for i in range(N)] for l in range(8)]
eng = {p for p in langs[1] if LO <= p < HI}
other = collections.defaultdict(list)
for off in range(0, len(d) - 3, 4):
    a = BASE + off
    if T <= a < T + 8*N*4: continue
    v = w32(a)
    if LO <= v < HI: other[v].append(a)
for off in range(0, len(ram) - 3, 4):
    v = struct.unpack_from("<I", ram, off)[0]
    if LO <= v < HI: other[v].append(0x20000000 + off)
def slen(p):
    e = d.index(b"\0", p-BASE); return e - (p-BASE) + 1
c = bytearray(HI - LO)
for p in other:
    for k in range(min(slen(p), HI - p)): c[p - LO + k] = 1
free = []; i = 0
while i < HI - LO:
    if not c[i]:
        j = i
        while j < HI - LO and not c[j]: j += 1
        free.append((LO+i, j-i)); i = j
    else: i += 1
print("if the English-table strings are relocated: free", sum(n for a,n in free), "in", len(free), "runs; >=256:", [(hex(a), hex(a+n), n) for a,n in free if n >= 256])
eng_only = [p for p in eng if p not in other]
print("English strings to relocate:", len(eng_only), "bytes", sum(slen(p) for p in eng_only), "; English strings also referenced elsewhere (stay):", len(eng) - len(eng_only))
for a in (0x20000528, 0x2000052C, 0x20000530, 0x20000534, 0x20000538):
    v = struct.unpack_from("<I", ram, a - 0x20000000)[0]
    n = slen(v) if LO <= v < HI else 0
    print(f"  .data {a:08X} -> {v:08X} string length {n} sample {d[v-BASE:v-BASE+12].hex() if n else ''}")
ramrefs = sorted((a, v) for v, srcs in other.items() for a in srcs if a >= 0x20000000)
print("pointers from .data into the pool:", [(hex(a), hex(v), slen(v)) for a, v in ramrefs])
