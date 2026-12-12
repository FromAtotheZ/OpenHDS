"""The patch's second RAM region (fw/link.ld RAM2, fw/ram2.h): does the linker script do what it says?

    python tools/test_ram2.py        -> "all passed"; exit status 1 otherwise

No variable of the patch lives in RAM2 yet, so the build itself does not exercise the region. This
compiles small probes with the build's compiler and flags and links them with fw/link.ld as it is
(the placement lists that the script includes are made here, in a temporary folder):
  1. a variable marked RAM2 lands at the start of RAM2 (0x20000D6C), in a section without contents
     (nothing to load: the stock start-up code zeroes it); an unmarked one lands in the first
     region (0x2000FDE8) as ever;
  2. an initialiser other than zero on a RAM2 variable does not compile;
  3. more than the region holds (3,016 bytes) is a link error that names RAM2 - nothing spills
     into the other region or behind the block;
  4. tools/build_patch.py's list of the functions that use RAM2 names the probe's function.
Nothing here touches fw/build or the scope.
"""
import os
import subprocess
import sys
import tempfile

import build_patch as bp

PROBE = """
#include <stdint.h>
#include "ram2.h"
static RAM2 uint32_t zeroed;
static RAM2 uint8_t table[100];
static uint32_t kept;
uint32_t probe(void) { table[3]++; return ++zeroed + ++kept + table[3]; }
uint32_t other(void) { return kept; }
"""
ok = True


def check(name, cond, detail=""):
    global ok
    ok &= bool(cond)
    print(f"{'ok  ' if cond else 'FAIL'}  {name}{'  ' + detail if detail else ''}")


def cc(folder, name, text):
    src, obj = os.path.join(folder, name + ".c"), os.path.join(folder, name + ".o")
    open(src, "w").write(text)
    p = subprocess.run([bp.tool("gcc"), *bp.CFLAGS, "-I", bp.FW, "-c", src, "-o", obj], capture_output=True, text=True)
    return obj, p


def link(folder, obj, sections):
    bp.write_link_parts(folder)                     # memory.ld, text_sections.ld: what fw/link.ld includes
    for name, _, _, _ in bp.REGIONS:
        with open(os.path.join(folder, f"place_{name}.ld"), "w") as f:
            f.write("\n".join(sections) + "\n" if name == "FLASH" else "/* nothing */\n")
    elf = os.path.join(folder, "probe.elf")
    p = subprocess.run([bp.tool("gcc"), *bp.CFLAGS, "-T", os.path.join(bp.FW, "link.ld"), "-L", folder,
                        "-Wl,--no-warn-rwx-segments", "-o", elf, obj], capture_output=True, text=True)
    return elf, p


def main():
    lo, hi = bp.RAM2[2], bp.RAM2[3]
    with tempfile.TemporaryDirectory(prefix="test_ram2_") as folder:
        obj, p = cc(folder, "probe", PROBE)
        check("the probe compiles", p.returncode == 0, p.stderr.strip()[:200])
        elf, p = link(folder, obj, ["*probe.o(.text.probe)", "*probe.o(.text.other)"])
        check("it links with fw/link.ld", p.returncode == 0, p.stderr.strip()[:300])
        syms = {}
        for line in bp.run(bp.tool("nm"), elf).splitlines():
            addr, _, name = line.split()
            syms[name] = int(addr, 16)
        check("the RAM2 variables are in RAM2, from its first byte on", sorted((syms["zeroed"], syms["table"]))[0] == lo and
              all(lo <= syms[n] < hi for n in ("zeroed", "table")), f"zeroed {syms['zeroed']:#x}, table {syms['table']:#x}")
        check("the unmarked variable is in the first region", syms["kept"] == bp.RAM[2], f"kept {syms['kept']:#x}")
        secs = {name: (n, addr, flags) for name, n, addr, _, flags in bp.input_sections(elf)}
        n, addr, flags = secs[".bss2"]
        check("RAM2's section holds the 104 bytes and has no contents to load", (n, addr) == (104, lo) and "ALLOC" in flags and
              "CONTENTS" not in flags and "LOAD" not in flags, f"{n} bytes at {addr:#x}: {' '.join(flags)}")
        check("the first region's section holds the unmarked variable only", secs[".bss"][:2] == (4, bp.RAM[2]), str(secs[".bss"][:2]))
        check("build_patch.py's list of RAM2's users names the function that uses it, and not the other",
              bp.ram2_users([obj]) == {"probe: .text.probe"}, str(sorted(bp.ram2_users([obj]))))

        _, p = cc(folder, "init", '#include <stdint.h>\n#include "ram2.h"\nstatic RAM2 uint32_t five = 5;\nuint32_t f(void) { return five++; }\n')
        check("an initialiser other than zero on a RAM2 variable does not compile", p.returncode != 0 and "only zero initializers" in p.stderr,
              p.stderr.strip().splitlines()[1][:100] if p.stderr.strip().count("\n") else p.stderr.strip()[:100])

        obj, p = cc(folder, "big", f'#include <stdint.h>\n#include "ram2.h"\nstatic RAM2 uint8_t big[{hi - lo + 1}];\n'
                                   'uint32_t probe(void) { return big[7]++; }\n')
        _, p = link(folder, obj, ["*big.o(.text.probe)"])
        check(f"{hi - lo + 1} bytes in RAM2 are a link error that names the region", p.returncode != 0 and "RAM2" in p.stderr and "overflowed" in p.stderr,
              next((line.split("ld.exe: ")[-1] for line in p.stderr.splitlines() if "overflowed" in line), p.stderr.strip()[:120]))
        obj, p = cc(folder, "full", f'#include <stdint.h>\n#include "ram2.h"\nstatic RAM2 uint8_t full[{hi - lo}];\n'
                                    'uint32_t probe(void) { return full[7]++; }\n')
        elf, p = link(folder, obj, ["*full.o(.text.probe)"])
        check(f"{hi - lo} bytes fill it exactly", p.returncode == 0 and bp.input_sections(elf) and
              {name: n for name, n, _, _, _ in bp.input_sections(elf)}.get(".bss2") == hi - lo)
    print("all passed" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
