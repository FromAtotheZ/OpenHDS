"""Wrap the stock image in an ELF with $t/$d mapping symbols from codemap.pkl, then objdump -d it
   to stock.dis (exact Thumb decode of every reachable instruction; data shown as .word/.byte)."""
import glob, os, pickle, struct, subprocess, sys
P = r"C:\Users\you\Downloads\OWON_HDS2202S_V2\extracted\mcu_app.bin"
BASE = 0x0800C800
d = open(P, "rb").read()
cm = pickle.load(open("codemap.pkl", "rb"))
insn = cm["insn"]
cov = bytearray(len(d))
for a, L in insn.items():
    for k in range(L): cov[a - BASE + k] = 1
syms = []
prev = None
for off in range(0, len(d)):
    c = cov[off]
    if c != prev:
        syms.append((BASE + off, "$t" if c else "$d"))
        prev = c
print("mapping symbols", len(syms), "code bytes", sum(cov))
strtab = b"\0$t\0$d\0"
symtab = struct.pack("<IIIBBH", 0, 0, 0, 0, 0, 0)
for a, n in syms:
    symtab += struct.pack("<IIIBBH", 1 if n == "$t" else 4, a, 0, 0, 0, 1)
shstr = b"\0.text\0.symtab\0.strtab\0.shstrtab\0"
ehsize, shentsize = 52, 40
off_text = ehsize
off_sym = off_text + len(d)
off_str = off_sym + len(symtab)
off_shstr = off_str + len(strtab)
off_sh = (off_shstr + len(shstr) + 3) & ~3
eh = b"\x7fELF" + bytes([1, 1, 1, 0]) + bytes(8)
eh += struct.pack("<HHIIIIIHHHHHH", 2, 40, 1, BASE, 0, off_sh, 0x05000200, ehsize, 0, 0, shentsize, 5, 4)
def sh(name, typ, flags, addr, off, size, link=0, info=0, align=1, entsize=0):
    return struct.pack("<10I", name, typ, flags, addr, off, size, link, info, align, entsize)
shs = sh(0, 0, 0, 0, 0, 0, align=0)
shs += sh(1, 1, 6, BASE, off_text, len(d), align=4)
shs += sh(7, 2, 0, 0, off_sym, len(symtab), link=3, info=len(syms) + 1, align=4, entsize=16)
shs += sh(15, 3, 0, 0, off_str, len(strtab))
shs += sh(23, 3, 0, 0, off_shstr, len(shstr))
blob = eh + d + symtab + strtab + shstr
blob += bytes(off_sh - len(blob)) + shs
open("stock.elf", "wb").write(blob)
OBJDUMP = glob.glob(os.path.join(os.path.expanduser("~"), "re-tools", "xpack-arm-none-eabi-gcc-*", "bin", "arm-none-eabi-objdump.exe"))[0]
out = subprocess.run([OBJDUMP, "-d", "-z", "stock.elf"], capture_output=True, text=True)
open("stock.dis", "w").write(out.stdout)
print(out.stderr[:500])
print("lines", out.stdout.count("\n"))
