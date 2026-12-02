import pickle, sys, struct
sys.argv = ["stack.py", "extra.pkl"]
import stack as S
fp = pickle.load(open("fptrs.pkl","rb"))
EX = dict(S.EXTRA)
usb_sites = [s for f in S.indirect for s, spc, k in S.indirect[f] if f >= 0x080431e0]
for s in usb_sites: EX[s] = []
for s in list(EX): EX[s] = [t for t in EX[s] if t not in (0x0803b7ac, 0x0802021c)]
S.EXTRA = EX
def run(label, cut):
    saved = {f: list(v) for f, v in S.edges.items()}
    for f in S.edges: S.edges[f] = [(s, t, spc) for s, t, spc in S.edges[f] if t not in cut]
    S.memo.clear()
    print("==", label)
    seen = set()
    for site, t, spc in sorted(S.edges[0x0803D498]):
        if t in seen: continue
        seen.add(t)
        dd, c = S.depth(t)
        if dd >= 560: print(f"  main+{spc} -> {t:08x} depth {dd}: " + " > ".join(f"{x:07x}(+{s})" for _, x, s in c[:16]))
    dd, c = S.depth(0x0803D498); print("  main total", dd)
    for n, r in (("SysTick", 0x0801ffba), ("USBD_LP", 0x08021dec), ("USART0", 0x08021c84), ("USART1", 0x08021d08), ("usb data-out cb 80301e4", 0x080301e4), ("msc cb 803dd10", 0x0803dd10)):
        dd, c = S.depth(r); print(f"  {n} {dd}: " + " > ".join(f"{x:07x}(+{s})" for _, x, s in c[:12]))
    for f in saved: S.edges[f] = saved[f]
run("all modes, factory SCPI handlers excluded", set())
run("scope mode only (generator / DMM display and key handlers cut)", {0x0802caf4, 0x0803dea8, 0x0802a5d8, 0x08035b7c})
print("main own frame", S.own[0x0803D498])
