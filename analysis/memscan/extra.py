"""Targets of the 111 indirect call sites (blx reg), resolved from what the register was loaded from.
   Output extra.pkl: call site -> list of possible targets."""
import pickle, struct
P = r"C:\Users\you\Downloads\OWON_HDS2202S_V2\extracted\mcu_app.bin"
BASE = 0x0800C800
d = open(P, "rb").read()
def w32(a): return struct.unpack_from("<I", d, a - BASE)[0]
sc = pickle.load(open("scan.pkl", "rb")); fp = pickle.load(open("fptrs.pkl", "rb")); cm = pickle.load(open("codemap.pkl", "rb"))
funcs = cm["funcs"]
def tbl(lo, n): return [w32(lo + 4 * i) & ~1 for i in range(n) if w32(lo + 4 * i) & 1 and (w32(lo + 4 * i) & ~1) in funcs]
EX = {}
lib = [0x0800d4f4, 0x0800d51c, 0x0800d53a, 0x0800d8d4, 0x08027682, 0x08027698]   # printf output callbacks
usb = sorted(set(fp["rp"].values()))                                             # USB library / class callbacks in .data
for f, (body, events, msp) in sc["result"].items():
    for a, evs in events.items():
        for e in evs:
            if e[0] == "call" and not isinstance(e[1], int):
                v = e[1][1]
                if isinstance(v, tuple) and v[0] == "mem" and v[1] < 0x20000000:      # pointer read from a flash word
                    t = w32(v[1]); EX[a] = [t & ~1] if t & 1 else []
                elif isinstance(v, tuple) and v[0] == "tbl" and v[1] == 0x0804805c: EX[a] = tbl(0x0804805c, 33)   # label drawers
                elif isinstance(v, tuple) and v[1] == 0x20000d6c: EX[a] = sorted(fp["scpi"])                      # SCPI dispatcher
                elif a == 0x0802e828: EX[a] = tbl(0x080489ec, 33)                                                 # menu enter
                elif a == 0x0802ea0a: EX[a] = tbl(0x08048968, 33)                                                 # menu soft keys
                elif f in (0x0800cc7c, 0x0800d500, 0x08026f54, 0x08027630, 0x08027654): EX[a] = lib
                elif f >= 0x080431e0: EX[a] = usb
                elif isinstance(v, int): pass
                else: print("unresolved", hex(f), hex(a), v)
pickle.dump(EX, open("extra.pkl", "wb"))
print("indirect call sites resolved", len(EX))
