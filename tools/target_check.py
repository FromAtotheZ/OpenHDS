#!/usr/bin/env python3
"""Checks of a build of the patch against its target's table (tools/targets/<target>.py). PC only: reads the
sources, the build folder and the stock image; nothing is sent anywhere.

    python tools/target_check.py --target a08 [--build fw/build_a08]

tools/build_patch.py runs sources() before it compiles and objects() / image() after it has written the image, for
every target but the default one; a failed check stops the build. Run by hand it prints what it looked at.

Why. The sources name the stock firmware as a05 has it (fw/fw_port.h) and the build translates: FWA(0x...) is the
address in the target's image. A stock address that reached the compiler some other way - a plain literal, a
number worked out from one - would still be a05's, and on another image that fails without a sound (the address is
a live byte of something else). Three nets:

  sources()  every literal of fw/*.c, *.h, *.S that looks like a stock address (0x08......, 0x20......; comments
             taken out, text in quotes included) stands inside FWA( / FWA_TEXT( / FW_FN( / KS_FN(, or is the MCU's
             flash base. For every target, a05 too.
  objects()  the compiled objects: every word of a literal pool (a `.word` of a .text section that no relocation
             fills) and every movw / movt pair with a value in the stock image's flash or RAM is a value of the
             target's table: an address the header gave (bit 0 set for a routine), such an address plus a small
             offset (an array element, a field; EXTENTS for the three large objects), or the base GCC splits
             such an address into (low byte 0, a table address less than 4 KB above it). Anything else is named
             and fails, and so does any address the table lists as a05's and gives another value for here
             (unless it reads as such a base: sources() is the net for those).
  image()    the patched image against the stock one: every hooked call site decodes as a call of the patch's
             routine, every table word and SCPI handler points at the patch's symbol, every `bl` / `b` out of the
             patch's code that leaves the patch lands on the entry of a routine of the table (the patch calls stock
             code through pointers, so there is none), and every stock routine the header names begins where the
             stock image has an instruction that a `bl` or a literal of the stock code itself goes to.
"""
import argparse
import glob
import os
import re
import struct
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
WS = os.path.normpath(os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True

STOCK_LITERAL = re.compile(r"\b0x(?:08|20)[0-9A-Fa-f]{6}\b")
WRAPPERS = ("FWA(", "FWA_TEXT(", "FW_FN(", "KS_FN(")
FLASH_BASE = 0x08000000                 # the MCU's flash (the bootloader's vector table): hardware, not the program
RAM_LO, RAM_HI = 0x20000000, 0x20010000
MAX_OFFSET = 0x400                      # a literal may be a table address plus this much (arrays, record fields)
# ... and the large stock objects the patch works inside: a05 address -> bytes (fw_api.h: the framebuffer and one past
# its end, the USB drive's sector buffer, the FIL with its sector buffer)
EXTENTS = {0x20002BD2: 38400 + 1, 0x2000E8D4: 4096, 0x2000D80C: 4132}


class CheckError(Exception):
    pass


def strip_comments(text, asm=False):
    """The text with comments blanked (the same length and line numbers); text in quotes stays."""
    out, i, n = [], 0, len(text)
    while i < n:
        if text.startswith("/*", i):
            j = text.find("*/", i)
            j = n if j < 0 else j + 2
        elif text.startswith("//", i) or (asm and text[i] == "@"):
            j = text.find("\n", i)
            j = n if j < 0 else j
        elif text[i] == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            out.append(text[i:j + 1])
            i = j + 1
            continue
        else:
            out.append(text[i])
            i += 1
            continue
        out.append("".join(c if c == "\n" else " " for c in text[i:j]))
        i = j
    return "".join(out)


def sources(fw=os.path.join(WS, "fw")):
    """[(file, line, literal)] of stock address literals that are not written through fw_port.h. Empty = passed."""
    bad = []
    for path in sorted(glob.glob(os.path.join(fw, "*.[chS]"))):
        text = strip_comments(open(path, encoding="utf-8").read(), asm=path.endswith(".S"))
        for m in STOCK_LITERAL.finditer(text):
            before = re.sub(r"\s+", "", text[max(0, m.start() - 24):m.start()])
            if before.endswith(WRAPPERS) or int(m.group(0), 16) == FLASH_BASE:
                continue
            bad.append((os.path.basename(path), text.count("\n", 0, m.start()) + 1, m.group(0)))
    return bad


def run(*args):
    p = subprocess.run(args, capture_output=True, text=True)
    if p.returncode:
        raise CheckError(f"{' '.join(args)}\n{p.stdout}{p.stderr}")
    return p.stdout


def header_values(build):
    """What fw_target.h gave the compiler: {value: name} of every FWA_ address and of the other addresses in it."""
    out = {}
    for line in open(os.path.join(build, "fw_target.h"), encoding="utf-8"):
        m = re.match(r"#define (FWA_0x[0-9A-Fa-f]{8}) (0x[0-9A-Fa-f]{8})\s*$", line)
        if m:
            out[int(m.group(2), 16)] = m.group(1)
        else:
            for v in STOCK_LITERAL.findall(line.split(None, 2)[2] if line.startswith("#define") and len(line.split(None, 2)) > 2 else ""):
                out[int(v, 16)] = line.split()[1]
    return out


def explain(v, known, own, stale=()):
    """Why a value in the stock ranges is all right, or None. stale: a05 addresses that are something else here."""
    if v in known or (v & ~1) in known:
        return "table"
    if any(lo <= v < hi for lo, hi in own):
        return "patch"
    if v == FLASH_BASE:
        return "flash base"
    # GCC loads an address as a base with its low bits clear and puts the rest into the instruction's offset
    if v & 0xFF == 0 and any(0 < k - v < 0x1000 for k in known):
        return "table, split by GCC"
    if v in stale or (v & ~1) in stale:
        return None                           # an address of the default image that the table moves
    for k, name in known.items():
        if 0 < v - k <= MAX_OFFSET or (name.startswith("FWA_") and 0 < v - k < EXTENTS.get(int(name[4:], 16), 0)):
            return "table + offset"
    return None


def objects(build, tool, T):
    """([(object, section/function, value, why)], [bad ...]): literal pool words and movw/movt values in the stock ranges."""
    known = header_values(build)
    own = [(lo, hi) for _, _, lo, hi in T.REGIONS] + [(T.RAM[2], T.RAM[3]), (T.RAM2[2], T.RAM2[3])]
    stock = lambda v: T.BASE <= v < T.SLOT_END or FLASH_BASE <= v < T.BASE or RAM_LO <= v < RAM_HI
    seen, bad = [], []

    moved = {}
    for table in ("FW_ROUTINES", "FW_RAM", "FW_FLASH", "FW_EXTRA"):
        moved.update({a: b for a, b in getattr(T, table, {}).items() if a != b})
    stale = set(moved) - set(known) - {k | 1 for k in known}

    def note(name, where, v):
        why = explain(v, known, own, stale)
        (seen if why else bad).append((name, where, v, why))

    for obj in sorted(glob.glob(os.path.join(build, "*.o"))):
        name = os.path.basename(obj)
        section = func = pending = None
        movw = {}
        for line in run(tool("objdump"), "-dr", "--no-show-raw-insn", obj).splitlines() + [""]:
            if "R_ARM_" in line:                  # the word above is a symbol's address: the linker's, not a literal
                pending = None
                continue
            if pending is not None:
                note(name, func or section, pending)
                pending = None
            m = re.match(r"Disassembly of section (\S+):", line)
            if m:
                section, movw = m.group(1), {}
                continue
            m = re.match(r"[0-9a-f]+ <(\S+)>:", line)
            if m:
                func, movw = m.group(1), {}
                continue
            m = re.match(r"\s*[0-9a-f]+:\s+(\S+)\s*(.*)", line)
            if not m or section is None or not section.startswith(".text"):
                continue
            op, args = m.group(1), m.group(2).split("@")[0].split(";")[0].strip()
            if op == ".word":
                v = int(args.split()[0], 16)
                if stock(v):
                    pending = v
            elif op in ("movw", "movt"):
                mm = re.match(r"(\w+), #(\d+)", args)
                if mm:
                    reg, imm = mm.group(1), int(mm.group(2))
                    if op == "movw":
                        movw[reg] = imm
                    elif reg in movw:
                        v = imm << 16 | movw.pop(reg)
                        if stock(v):
                            note(name, func or section, v)
            elif op.startswith("b") or op in ("pop", "bx"):
                movw = {}
    return seen, bad


def thumb_bl(word4, at):
    """Target of a Thumb-2 BL / B.W at address `at`, or None."""
    hi, lo = struct.unpack("<HH", word4)
    if hi & 0xF800 != 0xF000 or lo & 0x8000 != 0x8000:
        return None
    if lo & 0x5000 not in (0x5000, 0x1000):                 # bl (1x1), b.w (1x0 with bit 12 set)
        return None
    s = (hi >> 10) & 1
    j1, j2 = (lo >> 13) & 1, (lo >> 11) & 1
    i1, i2 = (~(j1 ^ s)) & 1, (~(j2 ^ s)) & 1
    off = (s << 24) | (i1 << 23) | (i2 << 22) | ((hi & 0x3FF) << 12) | ((lo & 0x7FF) << 1)
    if s:
        off -= 1 << 25
    return at + 4 + off


def stock_entries(orig, T):
    """Addresses in the stock image that its own code enters: `bl` targets and literal words with bit 0 set."""
    out = set()
    for off in range(0, len(orig) - 3, 2):
        t = thumb_bl(orig[off:off + 4], T.BASE + off)
        if t is not None and T.BASE <= t < T.BASE + len(orig):
            out.add(t)
    for off in range(0, len(orig) - 3, 4):
        v = struct.unpack_from("<I", orig, off)[0]
        if v & 1 and T.BASE <= v < T.BASE + len(orig):
            out.add(v & ~1)
    return out


def image(build, tool, T):
    """Lines of what was checked; raises CheckError with every failure."""
    elf = os.path.join(build, "patch.elf")
    img = open(os.path.join(build, "mcu_app_patched.bin"), "rb").read()
    orig = open(os.path.join(WS, *T.STOCK_APP.split("/")), "rb").read()
    syms, funcs = {}, set()
    for line in run(tool("nm"), elf).splitlines():
        addr, kind, name = line.split()
        syms[name] = int(addr, 16)
        if kind in "Tt":
            funcs.add(int(addr, 16) & ~1)
    sizes = {}
    for line in run(tool("objdump"), "-h", elf).splitlines():
        m = re.match(r"\s*\d+\s+(\S+)\s+([0-9a-f]{8})\s+([0-9a-f]{8})", line)
        if m:
            sizes[m.group(1)] = (int(m.group(3), 16), int(m.group(2), 16))
    code = [(sizes[sec][0], sizes[sec][0] + sizes[sec][1]) for _, sec, _, _ in T.REGIONS if sec in sizes and sizes[sec][1]]
    in_patch = lambda a: any(lo <= a < hi for lo, hi in code)
    word = lambda b, a: struct.unpack_from("<I", b, a - T.BASE)[0]
    bad, ok = [], []

    def call_site(what, at, sym, link=True):
        t = thumb_bl(img[at - T.BASE:at - T.BASE + 4], at)
        is_bl = struct.unpack_from("<H", img, at + 2 - T.BASE)[0] & 0x5000 == 0x5000
        if t != syms[sym] & ~1 or is_bl != link or not in_patch(t) or t not in funcs:
            bad.append(f"{what} at {at:#x}: not a {'bl' if link else 'b.w'} to {sym} ({syms[sym]:#x}): target {t and hex(t)}")
        else:
            ok.append(f"{what:44} {at:#010x}  {'bl ' if link else 'b.w'} {sym} {t:#010x}")

    for what, at, sym in [("display task: flush", T.BL_SITE, "overlay_flush"), ("main loop: settle", T.MAIN_SITE, "decode_task"),
                          ("key task: scope keys", T.KEY_SITE, "key_hook"), ("key task: multimeter keys", T.DMM_KEY_SITE, "dmm_key_hook"),
                          ("display task: scope renderer", T.RENDER_SITE, "render_hook"),
                          ("display task: multimeter renderer", T.DMM_SITE, "dmm_hook"), ("wave file: export", T.CSV_SITE, "csv_hook"),
                          ("start-up: the upgraded word", T.KEEP_SITE, "keepset")]:
        call_site(what, at, sym)
    call_site("set_pixel entry", T.PIXEL_SITE, "sp_entry", link=False)
    for at, old, sym in T.TABLE_PATCHES:
        if word(orig, at) != old or word(img, at) != syms[sym] | 1 or not in_patch(syms[sym]):
            bad.append(f"menu table word {at:#x}: {word(img, at):#x}, wanted {sym} ({syms[sym] | 1:#x}) over {old:#x}")
        else:
            ok.append(f"{'menu table word':44} {at:#010x}  -> {sym} {syms[sym] | 1:#010x}")
    for old, movs, mov, lit, setter, sym, name_at, new in T.SCPI_PATCHES:
        got = img[name_at - T.BASE:name_at - T.BASE + len(old) + 1]
        if word(img, lit) != syms[sym] | 1 or word(orig, lit) != setter or got != new.ljust(len(old) + 1, b"\0") or \
                img[movs - T.BASE:movs - T.BASE + 2] != b"\x00\x20" or img[mov - T.BASE:mov - T.BASE + 2] != b"\x13\x46":
            bad.append(f"SCPI node {new!r}: not as planned")
        else:
            ok.append(f"{'SCPI node ' + new.decode():44} {lit:#010x}  -> {sym} {syms[sym] | 1:#010x}")
    # every bl / b.w inside the patch's code: into the patch, or onto a routine of the table
    known = header_values(build)
    routines = {v & ~1 for v, name in known.items() if T.BASE <= v < T.BASE + len(orig)}
    out_calls = 0
    text = run(tool("objdump"), "-d", "--no-show-raw-insn", elf)
    for line in text.splitlines():
        m = re.match(r"\s*([0-9a-f]+):\s+(bl|b\.w|b|blx|b[a-z]{2}(?:\.[nw])?|cbz|cbnz)\s+(?:\w+, )?(?:0x)?([0-9a-f]+)\b", line)
        if not m:
            continue
        at, t = int(m.group(1), 16), int(m.group(3), 16)
        if not in_patch(at) or in_patch(t):
            continue
        out_calls += 1
        if t not in routines:
            bad.append(f"patch code at {at:#x}: {m.group(2)} to {t:#x}, which is neither the patch's nor a routine of the table")
    ok.append(f"branches inside the patch's code that leave it: {out_calls}")
    # every routine the sources name through the table begins where the stock code itself enters
    entries = stock_entries(orig, T)
    names = {int(name[4:], 16): v for v, name in known.items() if name.startswith("FWA_")}
    n = 0
    for a05, v in sorted(names.items()):
        if a05 in getattr(T, "FW_ROUTINES", {}) or (a05 & 1 and T.BASE <= v < T.BASE + len(orig)):
            n += 1
            if (v & ~1) not in entries:
                bad.append(f"routine {a05:#x} -> {v:#x}: no `bl` and no code pointer of the stock image goes there")
    ok.append(f"stock routines named through the table that the stock code itself enters: {n}")
    if bad:
        raise CheckError("\n".join(bad))
    return ok


def main():
    import build_patch
    import targets
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--target", default=targets.DEFAULT)
    ap.add_argument("--build", help="the build folder (default fw/build_<target>)")
    args = ap.parse_args()
    T = build_patch.select(args.target)
    build = os.path.abspath(args.build) if args.build else os.path.join(WS, "fw", f"build_{args.target}")
    bad = sources()
    print(f"sources: {len(bad)} stock address literals outside fw_port.h's forms" + "".join(f"\n  {f}:{n}: {v}" for f, n, v in bad))
    seen, bad2 = objects(build, build_patch.tool, T)
    kinds = {}
    for _, _, _, why in seen:
        kinds[why] = kinds.get(why, 0) + 1
    print(f"objects: {len(seen)} literal words / movw-movt values in the stock ranges: " +
          ", ".join(f"{n} {k}" for k, n in sorted(kinds.items())) + f"; {len(bad2)} unexplained")
    for name, where, v, _ in bad2:
        print(f"  {name} {where}: {v:#010x}")
    try:
        for line in image(build, build_patch.tool, T):
            print("image:  ", line)
    except CheckError as e:
        print(f"image: FAILED\n{e}")
        sys.exit(1)
    sys.exit(1 if bad or bad2 else 0)


if __name__ == "__main__":
    main()
