"""Stack depth of the stock firmware from scan.pkl: own frame per function, call edges with the
   stack already pushed at the call, deepest chain from main and from every interrupt handler."""
import pickle, struct, sys, collections
P = r"C:\Users\you\Downloads\OWON_HDS2202S_V2\extracted\mcu_app.bin"
BASE = 0x0800C800
d = open(P, "rb").read()
sc = pickle.load(open("scan.pkl", "rb"))
cm = pickle.load(open("codemap.pkl", "rb"))
result, rec = sc["result"], sc["rec"]
funcs = cm["funcs"]
def w32(a): return struct.unpack_from("<I", d, a - BASE)[0]
own = {}
edges = collections.defaultdict(list)       # f -> [(site, target, sp_at_call)]
indirect = collections.defaultdict(list)    # f -> [(site, sp, known target or None)]
spunk = []
for f, (body, events, max_sp) in result.items():
    own[f] = max_sp
    for a, evs in events.items():
        for e in evs:
            if e[0] == "call":
                t = e[1]
                if isinstance(t, int): edges[f].append((a, t, e[3]))
                else: indirect[f].append((a, e[3], t[1] if t and isinstance(t[1], int) else None))
            elif e[0] == "tail":
                edges[f].append((a, e[1], e[3] if False else 0))   # tail call: frame already popped (checked below)
            elif e[0] == "spunk": spunk.append((f, a))
# tail calls: use the sp at the branch (should be 0 after the epilogue; keep what the scan saw)
for f, (body, events, max_sp) in result.items():
    for a, evs in events.items():
        for e in evs:
            if e[0] == "tail" and e[3] != 0:
                edges[f] = [(s, t, (e[3] if s == a else spc)) for s, t, spc in edges[f]]
EXTRA = {}   # indirect call targets added by hand: func -> [targets]
if len(sys.argv) > 1:
    EXTRA = pickle.load(open(sys.argv[1], "rb"))
memo, onpath = {}, set()
recursion = set()
def depth(f):
    if f in memo: return memo[f]
    if f in onpath:
        recursion.add(f); return (0, [])
    onpath.add(f)
    best, chain = own.get(f, 0), []
    for site, t, spc in edges.get(f, []):
        dd, c = depth(t)
        if spc + dd > best: best, chain = spc + dd, [(site, t, spc)] + c
    for site, spc, known in indirect.get(f, []):
        tg = EXTRA.get(site, [])
        if known: tg = tg + [known]
        for t in tg:
            dd, c = depth(t)
            if spc + dd > best: best, chain = spc + dd, [(site, t, spc)] + c
    onpath.discard(f)
    memo[f] = (best, chain)
    return memo[f]
if __name__ == "__main__":
    print("functions with sp arithmetic not followed:", [(hex(f), hex(a)) for f, a in spunk][:20])
    n_ind = sum(len(v) for v in indirect.values())
    print("indirect call sites", n_ind)
    for f in sorted(indirect):
        for site, spc, known in indirect[f]:
            pass
    vec = struct.unpack_from("<76I", d, 0)
    roots = {"reset": vec[1] & ~1, "main": 0x0803D498}
    names = {2: "NMI", 3: "HardFault", 4: "MemManage", 5: "BusFault", 6: "UsageFault", 11: "SVC", 12: "DebugMon", 14: "PendSV",
             15: "SysTick", 36: "USBD_LP", 53: "USART0", 54: "USART1"}
    for i, n in names.items(): roots[n] = vec[i] & ~1
    for n, r in roots.items():
        dd, c = depth(r)
        print(f"{n:10s} {r:08x} depth {dd:5d}  chain: " + " > ".join(f"{t:08x}(+{spc})" for site, t, spc in c[:20]))
    print("recursion at:", [hex(x) for x in sorted(recursion)])
    big = sorted(own.items(), key=lambda kv: -kv[1])[:25]
    print("largest own frames:", [(hex(f), s) for f, s in big])
    pickle.dump(dict(own=own, edges=dict(edges), indirect=dict(indirect)), open("stack.pkl", "wb"))
