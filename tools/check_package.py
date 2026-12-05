"""Check the built application image and the USB update package before they go near the scope.

    python tools/check_package.py [fw/build/usb/Scope.upp]

Image (fw/build/mcu_app_patched.bin against extracted/mcu_app.bin): the whole application slot
(0x70800 bytes; the stock image is its first 458,684), same vector table, a stack pointer word the
bootloader accepts, and every changed byte either inside one of the patch's code regions, string
tables and string areas or at one of the known patch sites (SITES). Then what step 5 moved, read
back from the image itself, without the build script's bookkeeping:
  - strings: every entry of the eight string tables reads as the stock English string of its number,
    and every other pointer into the string pool (the image's pointer tables and literals, the
    initialised data) finds the text it found in the stock image; the two CJK code-point lists
    start with their end mark; the Omega's glyphs and the 2-byte list are the stock bytes;
  - the SCPI command tree (step 5b): the builder's call in the start-up path is two nops and the
    rest of that path is the stock code, the two literals point at the table, and the table is a
    tree (every name a string of the image, every handler a Thumb address inside it, every link
    inside the table, no pointer into RAM, the four nodes of ours in place); the dispatcher, the
    child lookup and the command loop, which alone read it, are the stock code.
Package: file CRC, version, model, an empty FPGA slot (the bootloader then leaves the FPGA
configuration flash alone), and an application slot that is exactly the image.
Exits non-zero if any check fails.
"""
import os
import struct
import sys
import zlib

import upp_tool

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = upp_tool.MCU_LOAD_ADDR
STOCK_LEN = 458684
APP_LEN = 0x70800                                 # the application slot 0x0800C800..0x0807CFFF: what the bootloader erases
VECTORS = 0x130                                   # 16 system + 60 interrupt vectors
STR_TABLES, LANG_WORDS, ENGLISH = 0x08048A70, 188, 1
POOL = (0x08076E10, 0x0807C4F0)                   # the string pool
CODE_REGIONS = [(0x0804A498, 0x0804D7A0), (0x0804E404, 0x08050B60),     # fw/link.ld FLASH .. FLASH4
                (0x080627D0, 0x08063FA8), (0x08064EF4, 0x0806EB34),
                (0x08077888, 0x0807A8F8), (0x0807A8FC, 0x0807B390),     # FLASH5 .. FLASH8: the string pool
                (0x0807B394, 0x0807B9D4), (0x0807BCC8, 0x0807C068),
                (0x08064BAC, 0x08064C74),                                # FLASH9: behind the SCPI table
                (0x0807C7BC, BASE + APP_LEN)] + [                        # FLASH10: the end of the slot
                (0x08056044, 0x08059C60), (0x08059E44, 0x0805A3E4), (0x0805A7AC, 0x0805A988), (0x0805AB6C, 0x0805B2EC), (0x0805B4D0, 0x0805C3D8), (0x0805C5BC, 0x0805EB4C), (0x0805ED30, 0x0805EF0C), (0x0805F2D4, 0x0805F4B0), (0x0805F694, 0x0805FE14), (0x0805FFF8, 0x0806077C), (0x08060960, 0x080612C0)]   # FLASH11 .. FLASH21: font 5 glyphs no text draws
STRING_AREAS = [(0x08077774, 0x08077884), (0x0807C14C, 0x0807C414), (0x0807B9D8, 0x0807BCC8)]     # the moved English strings
SCPI_TABLE = (0x08063FE4, 0x08064BAC)             # the SCPI command tree (in the 14-px 2-byte glyphs 2..106; FLASH9 of step 5a)
REGIONS = CODE_REGIONS + STRING_AREAS + [SCPI_TABLE,
                                         (STR_TABLES, STR_TABLES + 8 * LANG_WORDS * 4)]      # string tables: all English
# Every other byte the patch may change: its sites in the stock code and tables (start, length).
# tools/build_patch.py writes them; a new site must be added here by hand, on purpose.
SITES = [(0x0800F574, 8), (0x08031B28, 4), (0x08031B30, 4),           # Bessel table literals
         (0x08018638, 4), (0x0803D52A, 4), (0x08020476, 4),           # bl overlay_flush / decode_task / key_hook
         (0x0802047E, 4),                                             # key task, multimeter handler: bl dmm_key_hook
         (0x08033774, 4), (0x08018604, 4),                            # set_pixel entry: b.w sp_entry; bl render_hook
         (0x08018628, 4),                                             # display task, multimeter renderer: bl dmm_hook
         (0x0801DF22, 8), (0x0801DF60, 8), (0x0801E01C, 8), (0x0801E028, 8),   # SCPI node names
         (0x0801E160, 8), (0x0801E1A8, 12), (0x0801E28C, 24),         # SCPI handler table entries
         (0x0804806C, 4), (0x08048074, 4), (0x08048978, 4), (0x08048980, 4),   # menu label / key tables
         (0x080489FC, 4), (0x08048A04, 4),                            # menu enter table
         (0x080388E8, 10),                                            # factory default: auto shut-off Unlimited
         (0x0802433E, 4),                                             # wave file: bl csv_hook (fw/wave_csv.c)
         (0x0802FEBA, 1), (0x0802FEC6, 1), (0x0802FED2, 1), (0x0802FEDE, 1),   # flash CRC: pieces of 0x1800 bytes
         (0x0802FEE8, 1), (0x0802FEF2, 1), (0x0802FF00, 1), (0x0802FF0C, 1),
         (0x0801D699, 1),                                             # USB packets: '#' starts no download
         (0x0807A8F8, 4), (0x0807B390, 4),                            # the CJK code-point lists end at once (4 zero bytes)
         (0x0801E3D2, 4), (0x08019FFC, 4), (0x08012F7C, 4),           # SCPI tree in flash: bl builder -> nops; the two literals
         (0x0803F294, 4)]                                             # start-up: the read of the "upgraded" word -> bl keepset
# ---- what step 5 must have left as it is, or changed in exactly this way ----
CJK_LISTS = [(0x0807A8F8, 0x20000534), (0x0807B390, 0x20000530)]      # (list, the word of the initialised data that points at it)
STOCK_KEPT = [(0x0804A1F0, 0x0804A496, "the Omega's glyphs of fonts 0, 1, 3, 4, 5"),
              (0x08055E62, 0x08056044, "font 5: glyphs that are drawn (and the unaligned ends of freed ones)"),
              (0x08059C60, 0x08059E44, "font 5: glyphs that are drawn (and the unaligned ends of freed ones)"),
              (0x0805A3E4, 0x0805A7AC, "font 5: glyphs that are drawn (and the unaligned ends of freed ones)"),
              (0x0805A988, 0x0805AB6C, "font 5: glyphs that are drawn (and the unaligned ends of freed ones)"),
              (0x0805B2EC, 0x0805B4D0, "font 5: glyphs that are drawn (and the unaligned ends of freed ones)"),
              (0x0805C3D8, 0x0805C5BC, "font 5: glyphs that are drawn (and the unaligned ends of freed ones)"),
              (0x0805EB4C, 0x0805ED30, "font 5: glyphs that are drawn (and the unaligned ends of freed ones)"),
              (0x0805EF0C, 0x0805F2D4, "font 5: glyphs that are drawn (and the unaligned ends of freed ones)"),
              (0x0805F4B0, 0x0805F694, "font 5: glyphs that are drawn (and the unaligned ends of freed ones)"),
              (0x0805FE14, 0x0805FFF8, "font 5: glyphs that are drawn (and the unaligned ends of freed ones)"),
              (0x0806077C, 0x08060960, "font 5: glyphs that are drawn (and the unaligned ends of freed ones)"),
              (0x080612C0, 0x080612C2, "font 5: glyphs that are drawn (and the unaligned ends of freed ones)"),
              (0x08063FA9, 0x08063FE3, "entries 0 and 1 of the 14-px table of 2-byte glyphs (Omega and its twin)"),
              (0x08062762, 0x080627D0, "entries 0 and 1 of the font-3 table of 2-byte glyphs"),
              (0x0807C068, 0x0807C14C, "the list of the 2-byte characters (entry 0: Omega)"),
              (0x0807B9D4, 0x0807B9D8, "the one-entry list (Omega)"),
              (0x0807C4F0, 0x0807C7BC, "the start-up tables and the packed initialised data")]
# ---- the SCPI tree in flash (step 5b): what must be exactly so ----
SCPI_WRAPPER = (0x0801E3D0, bytes.fromhex("10b500bf00bf10bd"))        # start-up wrapper FUN_0801E3D0: push {r4,lr}; nop; nop; pop {r4,pc}
SCPI_LITERALS = [0x08019FFC, 0x08012F7C]                              # dispatcher FUN_08019F80, child lookup FUN_08012F1C
SCPI_RAM = (0x20000D6C, 0x2000193C)                                   # where the stock firmware built the tree (fw/link.ld RAM2, and 8 bytes)
SCPI_NODES, SCPI_MAX = 124, 126
OUR_NODES = {"DECode", "SNAP", "MEMory", "SERial"}                    # setter = query = a handler of ours
# stock code that must be the stock code: main from its entry to the first instruction of its loop (the
# start-up path around the wrapper's call), and the three routines that reach the tree
SCPI_STOCK = [(0x0803D498, 0x0803D4DE, "main up to its loop"), (0x08019F80, 0x08019FFC, "dispatcher FUN_08019F80"),
              (0x08012F1C, 0x08012F7C, "child lookup FUN_08012F1C"), (0x0801C4AC, 0x0801C51A, "command loop FUN_0801C4AC")]
# ---- keep the settings across an install (step 7): the one call in the start-up routine FUN_0803F250 ----
KEEP_SITE = 0x0803F294                                                # was: ldr r0,=0x200019E8; ldr r0,[r0,#4]
KEEP_ROUTINE = (0x0803F250, 0x0803F3E4)                               # the routine with its literals: stock but for those 4 bytes
KEEP_STOCK = [(0x08040138, 0x08040190, "settings load FUN_08040138"), (0x08040190, 0x080401A8, "parameter page to RAM FUN_08040190"),
              (0x0804075C, 0x08040780, "parameter page save FUN_0804075C"), (0x0801C860, 0x0801C8E8, "SPI1 set-up FUN_0801C860")]
ok = True


def check(name, cond, detail=""):
    global ok
    ok &= bool(cond)
    print(f"{'ok  ' if cond else 'FAIL'}  {name}{'  ' + detail if detail else ''}")


def text(img, addr):
    """The string at addr, with its end (b'' if addr is not inside the image)."""
    if not BASE <= addr < BASE + len(img):
        return b""
    return img[addr - BASE:img.index(b"\0", addr - BASE) + 1]


def strings(image, stock, data):
    """Every string the firmware reaches, read from the new image and from the stock image."""
    def word(img, a):
        return struct.unpack_from("<I", img, a - BASE)[0]

    lo, hi = POOL
    bad, moved = [], 0
    for i in range(8 * LANG_WORDS):
        new = word(image, STR_TABLES + 4 * i)
        old = word(stock, STR_TABLES + (ENGLISH * LANG_WORDS + i % LANG_WORDS) * 4)
        if lo <= old < hi:
            moved += new != old
            if not (lo <= new < hi and text(image, new) == text(stock, old) and len(text(stock, old)) > 0):
                bad.append(f"table {i // LANG_WORDS} entry {i % LANG_WORDS}")
        elif new != old:                          # (the four About lines: pointers into RAM)
            bad.append(f"table {i // LANG_WORDS} entry {i % LANG_WORDS} ({new:#x} for {old:#x})")
    check(f"string tables: {8 * LANG_WORDS} entries read as the stock English strings", not bad,
          f"{moved} point at a moved string" + ("; wrong: " + ", ".join(bad[:6]) if bad else ""))
    # every other pointer into the pool: aligned words of the stock image outside the string tables,
    # which the new image must still have, and the words of the initialised data
    tables = range(STR_TABLES, STR_TABLES + 8 * LANG_WORDS * 4)
    refs = [(BASE + off, v) for off in range(0, STOCK_LEN - 3, 4)
            for v in struct.unpack_from("<I", stock, off) if lo <= v < hi and BASE + off not in tables]
    gone = [f"{a:#x}" for a, v in refs if word(image, a) != v and not any(x <= a < y for x, y in CODE_REGIONS)]
    used = [(a, v) for a, v in refs if not any(x <= a < y for x, y in CODE_REGIONS)]
    wrong = [f"{a:#x} -> {v:#x}" for a, v in used if text(image, v) != text(stock, v)]
    check(f"the image's other pointers into the string pool: {len(used)} find their stock text", not gone and not wrong,
          f"{len(refs) - len(used)} more words with such a value lie in what is code regions now"
          + ("; changed: " + ", ".join(gone[:4]) if gone else "") + ("; wrong text: " + ", ".join(wrong[:4]) if wrong else ""))
    drefs = [(0x20000000 + off, v) for off in range(0, len(data) - 3, 4)
             for v in struct.unpack_from("<I", data, off) if lo <= v < hi]
    lists = dict((p, a) for a, p in CJK_LISTS)
    wrong = [f"{a:#x} -> {v:#x}" for a, v in drefs if a not in lists and text(image, v) != text(stock, v)]
    check(f"the initialised data's pointers into the string pool: {len(drefs) - len(lists)} find their stock text",
          not wrong and all(lists.get(a, v) == v for a, v in drefs) and len([a for a, _ in drefs if a in lists]) == len(lists),
          ", ".join(wrong[:4]))
    check("the two CJK code-point lists start with their end mark (4 zero bytes)",
          all(image[a - BASE:a - BASE + 4] == bytes(4) and stock[a - BASE:a - BASE + 3] != bytes(3) for a, _ in CJK_LISTS))
    for a, b, what in STOCK_KEPT:
        check(f"stock bytes: {what}", image[a - BASE:b - BASE] == stock[a - BASE:b - BASE], f"{a:08X}..{b - 1:08X}")


def scpi_tree(image, stock):
    """The SCPI tree as the dispatcher will read it: from the literal, through the table."""
    def word(a):
        return struct.unpack_from("<I", image, a - BASE)[0]

    lo, hi = SCPI_TABLE
    end = BASE + len(image)
    at, want = SCPI_WRAPPER
    check("SCPI tree: the start-up wrapper is `push; nop; nop; pop`", image[at - BASE:at - BASE + 8] == want, image[at - BASE:at - BASE + 8].hex())
    check("SCPI tree: dispatcher and child lookup read the table", all(word(a) == lo for a in SCPI_LITERALS),
          " ".join(f"{a:08X}={word(a):08X}" for a in SCPI_LITERALS))
    nodes, links = lo, lo + 16 * SCPI_MAX         # 126 node records of 16 bytes, then the link records of 8
    problems, seen, names, ours = [], set(), {}, set()

    def children(node, depth):
        link, n = word(nodes + 16 * node + 12), 0
        while link:
            if not (links < link < hi and (link - links) % 8 == 0) or link in seen or n > SCPI_MAX or depth > 6:
                problems.append(f"node {node}: link {link:#x}")
                return
            seen.add(link)
            n += 1
            child, pad = image[link - BASE], image[link - BASE + 1:link - BASE + 4]
            name, query, setter = (word(nodes + 16 * child + k) for k in (0, 4, 8))
            raw = text(image, name)[:-1]
            if not (1 < child < SCPI_MAX and pad == bytes(3) and child not in names and 0 < len(raw) < 32 and
                    all(0x30 <= c <= 0x7A for c in raw)):
                problems.append(f"node {child}: index or name {raw!r}")
                return
            names[child] = raw.decode()
            for h in (query, setter):
                if h and not (h & 1 and BASE + VECTORS <= h - 1 < end and not lo <= h < hi):
                    problems.append(f"node {child} ({names[child]}): handler {h:#x}")
            if depth == 0 and names[child] in OUR_NODES and query == setter and any(a <= query < b for a, b in CODE_REGIONS):
                ours.add(names[child])
            children(child, depth + 1)
            link = word(link + 4)

    children(0, 0)
    ram = [f"{a:#x}" for a in range(lo, hi, 4) if 0x20000000 <= word(a) < 0x20010000]
    check(f"SCPI tree: the table is a tree of {SCPI_NODES} nodes", not problems and len(names) == SCPI_NODES and not ram,
          f"{len(names)} nodes, {len(seen)} links" + ("; " + "; ".join(problems[:4]) if problems else "") +
          (f"; RAM pointers at {', '.join(ram[:4])}" if ram else ""))
    check("SCPI tree: :DECode, :SNAP, :MEMory and :SERial are root nodes with a handler of ours", ours == OUR_NODES, " ".join(sorted(ours)))
    for a, b, what in SCPI_STOCK:
        check(f"SCPI tree: stock code: {what}", image[a - BASE:b - BASE] == stock[a - BASE:b - BASE], f"{a:08X}..{b - 1:08X}")
    # the stock image has no other literal that names the tree's RAM than the two of the readers (now
    # the table's address) and those of the builder and add_node, which are dead code now
    named = [a for a in range(BASE, BASE + STOCK_LEN - 3, 4) if SCPI_RAM[0] <= word(a) < SCPI_RAM[1] and
             not any(x <= a < y for x, y in CODE_REGIONS) and a in (0x0801DBB0, 0x08028560, 0x0802856C)]
    check("SCPI tree: the dead builder and add_node still name the RAM (so the table can be rebuilt and checked)", len(named) == 3)


def bl_target(image, addr):
    """Where the Thumb-2 BL at addr goes, or None if there is none."""
    hi, lo = struct.unpack_from("<HH", image, addr - BASE)
    if (hi & 0xF800) != 0xF000 or (lo & 0xD000) != 0xD000:
        return None
    s, j1, j2 = (hi >> 10) & 1, (lo >> 13) & 1, (lo >> 11) & 1
    off = (s << 24) | ((1 - (j1 ^ s)) << 23) | ((1 - (j2 ^ s)) << 22) | ((hi & 0x3FF) << 12) | ((lo & 0x7FF) << 1)
    return addr + 4 + off - ((1 << 25) if s else 0)


def keep_settings(image, stock):
    """The start-up routine's third test asks keepset; nothing else of the routine and of what it relies on has changed."""
    to = bl_target(image, KEEP_SITE)
    check("start-up: the read of the upgraded word is a call into a code region of the patch",
          to is not None and any(lo <= to < hi for lo, hi in CODE_REGIONS), f"{KEEP_SITE:08X}: bl {to or 0:08X}")
    lo, hi = KEEP_ROUTINE
    a, b = bytearray(image[lo - BASE:hi - BASE]), bytearray(stock[lo - BASE:hi - BASE])
    a[KEEP_SITE - lo:KEEP_SITE - lo + 4] = b[KEEP_SITE - lo:KEEP_SITE - lo + 4] = bytes(4)
    check("start-up: the rest of FUN_0803F250 is the stock code (the chord's and the file's test, the test of the result, "
          "both branches)", a == b and image[KEEP_SITE + 4 - BASE:KEEP_SITE + 6 - BASE] == bytes.fromhex("a0b9"), f"{lo:08X}..{hi - 1:08X}")
    for lo, hi, what in KEEP_STOCK:
        check(f"start-up: stock code: {what}", image[lo - BASE:hi - BASE] == stock[lo - BASE:hi - BASE], f"{lo:08X}..{hi - 1:08X}")


def main():
    upp = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "fw", "build", "usb", "Scope.upp")
    stock = open(os.path.join(ROOT, "extracted", "mcu_app.bin"), "rb").read()
    data = open(os.path.join(ROOT, "extracted", "sram_init.bin"), "rb").read()
    image = open(os.path.join(ROOT, "fw", "build", "mcu_app_patched.bin"), "rb").read()

    check("image length: the whole application slot", len(image) == APP_LEN and len(stock) == STOCK_LEN, f"{len(image)} (stock {len(stock)})")
    check("vector table unchanged", image[:VECTORS] == stock[:VECTORS])
    sp = struct.unpack_from("<I", image, 0)[0]
    check("stack pointer word accepted by the bootloader", sp & 0x2FFE0000 == 0x20000000, f"{sp:08X}")
    runs, inside = [], 0
    blank = stock + b"\xff" * (len(image) - len(stock))       # behind the stock image the slot is erased flash
    for i in range(len(image)):
        if image[i] == blank[i]:
            continue
        a = BASE + i
        if any(lo <= a < hi for lo, hi in REGIONS):
            inside += 1
        elif runs and a - runs[-1][1] <= 4:       # join neighbours into one run
            runs[-1][1] = a + 1
        else:
            runs.append([a, a + 1])
    print(f"      {inside} changed bytes inside the code regions, string tables and string areas; {len(runs)} runs outside:")
    for lo, hi in runs:
        print(f"        {lo:08X}..{hi - 1:08X} ({hi - lo} B)")
    # every changed byte of a run at a known site (a run may join two neighbouring sites: key_hook and
    # dmm_key_hook are 8 bytes apart; the unchanged bytes between them are not changes)
    stray = [(lo, hi) for lo, hi in runs
             if any(image[a - BASE] != blank[a - BASE] and not any(s <= a < s + n for s, n in SITES) for a in range(lo, hi))]
    check("every change outside the regions is at a known patch site", not stray,
          " ".join(f"{lo:08X}..{hi - 1:08X}" for lo, hi in stray))
    all_regions = sorted(REGIONS)
    check("the regions do not overlap each other or a patch site",
          all(a[1] <= b[0] for a, b in zip(all_regions, all_regions[1:])) and
          not any(lo < s + n and s < hi for lo, hi in REGIONS for s, n in SITES))
    if len(image) == APP_LEN and len(stock) == STOCK_LEN:
        strings(image, stock, data)
        scpi_tree(image, stock)
        keep_settings(image, stock)

    plain = upp_tool.decode(open(upp, "rb").read())
    check("package file CRC", zlib.crc32(plain[4:]) == struct.unpack_from("<I", plain, 0)[0])
    check("package magic", upp_tool.cstr(plain[0x14:0x20]) == "UpgradePack", upp_tool.cstr(plain[0x14:0x20]))
    check("package version", upp_tool.cstr(plain[0x04:0x14]) == "V2.5.1", upp_tool.cstr(plain[0x04:0x14]))
    check("package model", upp_tool.cstr(plain[0xA0:upp_tool.HEADER_SIZE]) == "HDS2202S_LS",
          upp_tool.cstr(plain[0xA0:upp_tool.HEADER_SIZE]))
    check("FPGA slot empty", plain[0x20:0x60] == bytes(0x40))
    typ, off, size, crc = struct.unpack_from("<IIII", plain, 0x60)
    seg = plain[off:off + size]
    check("application slot type 1", typ == 1, str(typ))
    check("application slot CRC", zlib.crc32(seg) == crc, f"{crc:08x}")
    check("application slot is the built image", seg == image, f"{size} bytes at {off:#x}")
    check("application fits the slot the bootloader erases, in whole words", size <= APP_LEN and size % 4 == 0, f"{size} of {APP_LEN}")
    check("nothing after the application", off + size == len(plain), str(len(plain)))
    print(f"app crc32 {zlib.crc32(image):#010x}; package {os.path.getsize(upp)} bytes")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
