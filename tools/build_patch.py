#!/usr/bin/env python3
"""Build the RS485/UART decode patch for HDS2202S firmware V2.5.1 (HDS2202S_LS).

  python tools/build_patch.py [--trace]  -> fw/build/HDS2202S_decode.upp (+ patched mcu_app.bin)
  python tools/build_patch.py --target NAME --out DIR --build-id N [--trace]

  --target NAME   the stock image to build for: a table of tools/targets (default a05 = V2.5.1). Everything this
                  script knows about a stock image - addresses, expected bytes, checksums, the flash and RAM
                  regions, the stock input files - is in that table; the addresses in the text below are a05's.
                  The sources name the stock firmware as a05 has it (fw/fw_port.h: FWA(0x...), FW_POP, FW_SID ...);
                  the build writes <build folder>/fw_target.h from the table, which gives each its value in the
                  target's image (a05: the number itself). An address the table lacks stops the compile; an address
                  written past those forms stops the build (tools/target_check.py sources()); for every target but
                  a05 the objects and the patched image are checked against the table as well (objects(), image()).
                  a08 = OWON's HDS2102S_LS V4.10.0: analysis/firmware_compare/a08_port.md (never on a scope yet).
  --out DIR       the build folder (default: fw/build for a05, fw/build_<target> for another target)
  --build-id N    the build id compiled into the patch (default: the seconds since 2026-01-01 00:00 UTC, now);
                  the same sources with the same id give the same package, byte for byte

Steps: compile fw/*.c with arm-none-eabi-gcc (one section per function), give every input section a
flash region (place), link, check every patch site still holds the expected original bytes, apply
the patches, verify that nothing outside the planned ranges changed, disassemble the patched call
site, and repack the .upp with tools/upp_tool.py.

Patches (addresses in analysis/NOTES.md):
  1. code in nine regions of the stock image that an English-only build does not need (fw/link.ld):
     CJK fonts, 2-byte UTF-8 glyphs, the generator's Bessel tables, and from step 5 on the strings
     of the seven other languages (the string pool) and the end of the application slot behind the
     stock image. The image is therefore the whole slot, 0x70800 bytes.
  2. the 8 string tables -> the English table, with the 154 English strings that only those tables
     point at moved into three small pieces of the string pool (the rest of the pool is code
     regions); 4 zero bytes at the start of the two CJK code-point lists, whose bodies are code
     regions too (analysis/memory_reclaim.md 6.1)
  3. menu tables: Save menu page 1 enter/label/key -> wrappers; menu 6 enter/label/key -> new
  4. display task: `bl flush` at 0x08018638 -> `bl overlay_flush`
  5. main loop: `bl FUN_08016048` at 0x0803D52A -> `bl decode_task` (packet hunt)
  5b. key task: `bl scope_key_handler` at 0x08020476 -> `bl key_hook` (the keys of the list menus:
      the Decode settings list, and the stock Trigger / Channel / Hori menus as lists, fw/scope_lists.c);
      `bl FUN_08035B7C` at 0x0802047E -> `bl dmm_key_hook` (the System lists in multimeter mode)
  5c. set_pixel (FUN_08033774): its first two instructions -> `b.w sp_entry` (fw/strip_pixel.S: a row
      window for strip drawing; every call the stock firmware makes runs a copy of the stock code)
  5d. display task: `bl scope_renderer` at 0x08018604 -> `bl render_hook` (fw/strip_pixel.S, fw/strips.c:
      with strips off the stock renderer is called with the same pointer at the same stack depth)
  5e. the stock routines that use the framebuffer as scratch memory beyond its first 9600 bytes, which
      with strips on are not a buffer any more (experiments/ram/strips/phase2/README.md, section 5):
      - wave file: `bl FUN_08023CD4` at 0x0802433E -> `bl csv_hook` (fw/wave_csv.c: the stock routine
        with strips off, a writer that needs 5.7 KB with strips on)
      - flash CRC FUN_0802FEA4 (About's checksum; runs with the factory defaults): 8 bytes, pieces of
        0x1800 bytes in place of 0x2800 (75 and 250 pieces in place of 45 and 150): the same CRC
      - USB packet splitter FUN_0801D644: 1 byte, a '#' in a packet no longer starts the factory's
        block download into the framebuffer (it is a character of the command like any other)
  6. SCPI: dangerous setter-only root nodes repurposed (both setter and query -> our handler):
     :SECurity -> :DECode, :VIDEO -> :SNAP, :VOLFULL -> :MEMory, :SERial -> no-op
  6c. start-up FUN_0803F250 (step 7): the two instructions at 0x0803F294 that fetch the "upgraded"
      word for the routine's third test -> `bl keepset` (fw/keepset.c). Only reached when the reset
      chord is not held and the settings file has loaded; keepset returns what the stock test then
      looks at: 0 after an install with valid settings (it clears the mark and stores the firmware's
      checksum as the stock reset would), so that the stock normal start follows and the settings
      and the drive survive the install. Everything else is the stock reset, untouched.
  7. --trace only (debug build for FPGA mapping): FPGA write helpers -> `b.w trace_*`
     (fw/trace.c, same bus writes + shadow table in the file buffer: no file saves while tracing)
  8. last (step 5b): the SCPI command tree as a prebuilt table in flash (experiments/ram/scpi_table,
     ram_scpi.apply): the table in place of entries 2..106 of the 14-px table of 2-byte UTF-8 glyphs
     (analysis/memory_reclaim.md 6.2), the two literals through which the dispatcher and the child
     lookup reach the tree -> the table, and the one call of the stock builder in the start-up path
     -> two nops. The 3,016 bytes of RAM the builder wrote (in the stock .bss, zeroed by the stock
     start-up code before main) are then the patch's second RAM region (fw/link.ld RAM2).
     fw/build/mcu_app_pre_scpi.bin is the image without this step (for tools/scpi_proof.py).
"""
import argparse
import glob
import hashlib
import os
import re
import shutil
import struct
import subprocess
import sys
import time
import zlib

WS = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
FW, BUILD = os.path.join(WS, "fw"), os.path.join(WS, "fw", "build")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import targets                                       # noqa: E402  (tools/targets: one table per stock image)

# ---- the stock image the patch is built for --------------------------------------------------------
# Every fact about it - the slot, the regions that patch code and constants may live in (REGIONS, RAM, RAM2),
# every patch site with the bytes that must be there, the checksums of the stock routines the patch relies on,
# the string pool's layout, the SCPI tree's place, the stock input files - is in tools/targets/<target>.py,
# each with the comment that explains it (a05.py: the image this patch was worked out on, and the default).
# select() puts the names of the chosen table into this module, so that the functions below, and the tools
# that import this file (build_patch.REGIONS, build_patch.KEY_SITE ...), read them here; main() selects
# the table that --target names.
TARGET = None


def select(name=targets.DEFAULT):
    """Make target `name` the one this module builds for: its table's names become this module's."""
    global TARGET
    t = targets.load(name)
    regions = [r[0] for r in t.REGIONS]
    for what, region in [("the first region, .data's load region and every new file's home", "FLASH"), ("TAIL", t.TAIL),
                         ("FAR_REGION", t.FAR_REGION), ("SCPI_TABLE_REGION", t.SCPI_TABLE_REGION)] +             [(f"HOME of {stem}.c (tools/build_patch.py)", r) for stem, r in HOME.items()]:
        if region not in regions:
            raise targets.TargetError(f"target {name!r}: REGIONS has no {region} ({what})")
    globals().update({n: getattr(t, n) for n in dir(t) if n.isupper()})
    TARGET = t
    return t


SCPI_DIR = os.path.join(WS, "experiments", "ram", "scpi_table")
TAIL_FILL = 0xDE                                     # what is not code in the region TAIL (the end of the slot): `udf`, and not the 0xFF of erased flash
# The home region of an object's code and constants (the arrangement of the builds before step 5);
# anything else, and so every new file, starts in FLASH. Sections named .text4* (FAR in decode_ui.c)
# start in FAR_REGION (FLASH4). What does not fit its home region goes to the region with the least
# room that still takes it, the end of the slot last.
HOME = {"packets": "FLASH2", "proto": "FLASH2", "decoder": "FLASH3", "menu": "FLASH3",
        "analyze": "FLASH4", "theme": "FLASH4", "scope_lists": "FLASH4", "strips": "FLASH4",
        "strip_pixel": "FLASH4", "wave_csv": "FLASH4", "meter": "FLASH4"}
MARGIN = 32                                          # bytes kept free per region: the linker may pad differently once it has merged strings
# Factory default of the auto shut-off (AUTO_OFF_SITE in the target table has the stock code): Unlimited.
# A development default (the scope must not switch off during long sessions); False keeps 30 min.
AUTO_OFF_UNLIMITED = True
select()

# analyze.c, wave_csv.c and sensor.c use the FPU (the firmware enables and uses it); softfp keeps the integer calling
# convention, so it links with the soft-float objects
FPU_FLAGS = ["-mfpu=fpv4-sp-d16", "-mfloat-abi=softfp", "-fsingle-precision-constant",
             "-Wdouble-promotion", "-fdata-sections"]
# -ffunction-sections: one input section per function, so that place() can put each where there is room
CFLAGS = ["-mcpu=cortex-m4", "-mthumb", "-mfloat-abi=soft", "-Os", "-ffreestanding",
          "-fno-builtin", "-fno-tree-loop-distribute-patterns", "-fno-common", "-ffunction-sections",
          "-Wall", "-Wextra", "-Werror", "-nostdlib"]


def tool(name):
    """arm-none-eabi-<name>: in the folder ARM_GCC_BIN names, on the PATH, or under ~/re-tools (an unpacked xPack)"""
    exe = f"arm-none-eabi-{name}"
    found = ([os.path.join(os.environ["ARM_GCC_BIN"], exe)] if os.environ.get("ARM_GCC_BIN") else []) \
        or [x for x in [shutil.which(exe)] if x] \
        or glob.glob(os.path.join(os.path.expanduser("~"), "re-tools", "xpack-arm-none-eabi-gcc-*", "bin", exe + "*"))
    if not found:
        sys.exit(f"{exe} not found: put the Arm GNU toolchain on the PATH, or set ARM_GCC_BIN to its bin folder")
    return found[0]


def run(*args):
    p = subprocess.run(args, capture_output=True, text=True)
    if p.returncode:
        sys.exit(f"{' '.join(args)}\n{p.stdout}{p.stderr}")
    return p.stdout


def bl(src, dst, link=True):
    """Thumb-2 BL (T1) or, with link=False, B.W (T4) from src to dst."""
    off = dst - (src + 4)
    assert -(1 << 24) <= off < (1 << 24) and off % 2 == 0, "branch out of range"
    s = (off >> 24) & 1
    i1, i2 = (off >> 23) & 1, (off >> 22) & 1
    j1, j2 = (~(i1 ^ s)) & 1, (~(i2 ^ s)) & 1
    hi = 0xF000 | (s << 10) | ((off >> 12) & 0x3FF)
    lo = (0xD000 if link else 0x9000) | (j1 << 13) | (j2 << 11) | ((off >> 1) & 0x7FF)
    return struct.pack("<HH", hi, lo)


# ---- the stock facts the sources name: <build folder>/fw_target.h ---------------------------------
# Choices of the patch per target (not facts of the stock image: those are in the table), as macros of fw_target.h.
#   FW_PLOG_MAX     entries of the packet log (decode_ui.c)
#   FW_STATE_RAM2   the state block S lies at the start of RAM2 in place of RAM (decode_ui.c, link.ld)
# a08: the RAM above the stock stack is 304 bytes, S has 520. So S goes to RAM2, which the stock start-up code
# zeroes (nothing of S outlives a restart there), and the packet log gives up 36 of its 128 entries (432 bytes)
# to make room for it: RAM2 has 3,128 bytes, the rest of the patch uses 3,008 on a05.
TARGET_OPTIONS = {
    "a08": {"FW_STATE_RAM2": "1", "FW_PLOG_MAX": "92u"},
}
DEFAULT_OPTIONS = {"FW_PLOG_MAX": "128u"}
STOCK_ADDRESS = r"0x(?:08|20)[0-9A-Fa-f]{6}"       # how the sources write an address of the stock image (flash, RAM)


def source_addresses():
    """Every stock address the sources name: {spelling: [file, ...]} of each FWA(0x...), FWA_TEXT(0x...), FW_FN(0x..., and
    KS_FN(0x..., in fw/*.c, *.h and *.S (fw/fw_port.h: the only ways an address may be written)."""
    out = {}
    for path in sorted(glob.glob(os.path.join(FW, "*.[chS]"))):
        text = open(path, encoding="utf-8").read()
        for m in re.finditer(r"\b(?:FWA|FWA_TEXT|FW_FN|KS_FN)\(\s*(" + STOCK_ADDRESS + r")\b", text):
            out.setdefault(m.group(1), []).append(os.path.basename(path))
    return out


def target_address(a):
    """The address in the selected target's image of a05 address a (None: the table does not have it)."""
    if TARGET.NAME == targets.DEFAULT:
        return a
    for table in ("FW_ROUTINES", "FW_RAM", "FW_FLASH", "FW_EXTRA"):
        v = getattr(TARGET, table, {}).get(a)
        if v is not None:
            return v
    return None


def shift_macro(arg, steps):
    """`(arg)` or `((arg) + ((arg) >= a ? da : (arg) >= b ? db : 0))` for steps [(first number, by how much), ...]."""
    if not steps:
        return f"({arg})"
    text = "0"
    for first, by in sorted(steps):
        text = f"({arg}) >= {first:#x} ? {by} : {text}"
    return f"(({arg}) + ({text}))"


def write_target_header(folder):
    """fw_target.h (fw/fw_port.h includes it; the compiler gets the folder with -I): every stock fact the sources name,
    as the selected target's table has it. For the default target each address is the sources' own spelling and each
    number the one the sources held before there was a second target. Returns {a05 address: this target's}."""
    default = TARGET.NAME == targets.DEFAULT
    used = source_addresses()
    missing = sorted(s for s in used if target_address(int(s, 16)) is None)
    if missing:
        sys.exit(f"tools/targets/{TARGET.NAME}.py has no address for " +
                 ", ".join(f"{s} ({', '.join(sorted(set(used[s])))})" for s in missing))
    if STRINGS != LANG_WORDS:
        sys.exit(f"tools/targets/{TARGET.NAME}.py: STRINGS and LANG_WORDS differ")
    opts = dict(DEFAULT_OPTIONS, **TARGET_OPTIONS.get(TARGET.NAME, {}))
    lines = [f"/* written by tools/build_patch.py from tools/targets/{TARGET.NAME}.py: what fw/fw_port.h describes */",
             f"#define FW_TARGET_{TARGET.NAME.upper()} 1",
             f"#define FW_SID(n) {shift_macro('n', [STRING_SHIFT] if STRING_SHIFT else [])}",
             f"#define FW_POP(id) {shift_macro('id', list(POPUP_SHIFT))}",
             f"#define FW_REGION(r) {shift_macro('r', [REGION_SHIFT] if REGION_SHIFT else [])}",
             f"#define FW_STR_FIRST {ENGLISH * LANG_WORDS}",
             f"#define FW_STR_NONE 0x{STRINGS:02X}",
             f"#define FW_SETUP_N 0x{SETTINGS_SETUP_N:X}u",
             f"#define FW_PROBE_V_RATIOS {PROBE_V_RATIOS}",
             f"#define FW_PROBE_A_RATIOS {PROBE_A_RATIOS}",
             f"#define FW_CSV_DECIMALS \"{CSV_DECIMALS}\""]
    if KEY_REMOTE_LATE:
        lines.append("#define FW_KEY_REMOTE_LATE 1")
    if KEY_REMOTE_STEPS is not None:
        lines.append(f"#define FW_KEY_REMOTE_STEPS (*(volatile int8_t *)0x{KEY_REMOTE_STEPS:08X})")
    lines += [f"#define {name} {value}" for name, value in sorted(opts.items())]
    table = {}
    for s in sorted(used, key=lambda s: (int(s, 16), s)):
        table[int(s, 16)] = target_address(int(s, 16))
        lines.append(f"#define FWA_{s} " + (s if default else f"0x{table[int(s, 16)]:08X}"))
    with open(os.path.join(folder, "fw_target.h"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    return table


# ---- placement: which input section goes to which region ------------------------------------------

def input_sections(obj):
    """[(name, size, address, alignment, flags)] of an object file or of the linked patch, from `objdump -h`."""
    out = []
    lines = run(tool("objdump"), "-h", obj).splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"\s*\d+\s+(\S+)\s+([0-9a-f]{8})\s+([0-9a-f]{8})\s+[0-9a-f]{8}\s+[0-9a-f]{8}\s+2\*\*(\d+)\s*$", line)
        if m:
            out.append((m.group(1), int(m.group(2), 16), int(m.group(3), 16), 1 << int(m.group(4)),
                        lines[i + 1].replace(",", " ").split()))
    return out


def write_link_parts(folder):
    """The two pieces of fw/link.ld that depend on the stock image, written into `folder` from the target's table
    (the link is given the folder with -L): memory.ld, the MEMORY block (REGIONS, RAM, RAM2), and text_sections.ld,
    one output section per flash region, each made of the list place() writes for it (place_<region>.ld)."""
    rows = [(name, "rx", lo, hi) for name, _, lo, hi in REGIONS] + [(RAM[0], "rw", RAM[2], RAM[3]), (RAM2[0], "rw", RAM2[2], RAM2[3])]
    with open(os.path.join(folder, "memory.ld"), "w", encoding="utf-8", newline="\n") as f:
        f.write(f"/* written by tools/build_patch.py from tools/targets/{TARGET.NAME}.py (REGIONS, RAM, RAM2) */\nMEMORY\n{{\n"
                + "".join(f"    {name + ' (' + mode + ')':12} : ORIGIN = 0x{lo:08X}, LENGTH = 0x{hi:08X} - 0x{lo:08X}\n"
                          for name, mode, lo, hi in rows) + "}\n")
    with open(os.path.join(folder, "text_sections.ld"), "w", encoding="utf-8", newline="\n") as f:
        f.write(f"/* written by tools/build_patch.py from tools/targets/{TARGET.NAME}.py (REGIONS) */\n"
                + "".join(f"{section:7} : {{ INCLUDE place_{name}.ld  . = ALIGN(4); }} > {name}\n" for name, section, _, _ in REGIONS))


def memory_regions(folder=None):
    """The MEMORY block the link will read (memory.ld of write_link_parts, in the build folder): {name: (from, to)}."""
    path = os.path.join(folder or BUILD, "memory.ld")
    text = open(path, encoding="utf-8").read()
    out = {}
    for name, origin, end, start in re.findall(
            r"^\s*(\w+)\s*\(\w+\)\s*:\s*ORIGIN\s*=\s*(0x[0-9A-Fa-f]+),\s*LENGTH\s*=\s*(0x[0-9A-Fa-f]+)\s*-\s*(0x[0-9A-Fa-f]+)\s*$",
            text, re.M):
        if origin.lower() != start.lower():
            sys.exit(f"{path}: region {name}: LENGTH is not written as end - ORIGIN")
        out[name] = (int(origin, 16), int(end, 16))
    return out


def place(objs):
    """Give every read-only input section (code, constants, strings) of the objects a region and write
    <build folder>/place_<region>.ld, which the link script includes (write_link_parts): one line per section,
    in the order they were placed. Returns {region: estimated bytes}."""
    size = {name: hi - lo for name, _, lo, hi in REGIONS}
    used = {name: 0 for name in size}
    lines = {name: [] for name in size}
    for obj in objs:
        stem = os.path.basename(obj)[:-2]
        for name, n, _, align, flags in input_sections(obj):
            if "ALLOC" not in flags or "READONLY" not in flags:
                continue                          # .data (must be empty: checked after the link), .bss, notes
            if not name.startswith((".text", ".rodata")):
                sys.exit(f"{stem}.o: section {name}: do not know where it belongs")
            home = FAR_REGION if name.startswith(".text4") else HOME.get(stem, "FLASH")

            def end(region):
                return (used[region] + align - 1) // align * align + n

            if end(home) + MARGIN <= size[home]:
                region = home
            else:                                 # the region with the least room that still takes it; the end of the slot last
                fits = [r for r in size if end(r) + MARGIN <= size[r]]
                if not fits:
                    sys.exit(f"{stem}.o: section {name} ({n} bytes) fits no flash region: free "
                             + ", ".join(f"{r} {size[r] - used[r]}" for r in size))
                region = min(fits, key=lambda r: (r == TAIL, size[r] - used[r]))
            used[region] = end(region)
            lines[region].append(f"*{stem}.o({name})")
    for region, text in lines.items():
        with open(os.path.join(BUILD, f"place_{region}.ld"), "w", encoding="utf-8") as f:
            f.write(f"/* written by tools/build_patch.py: the input sections of {region} */\n" + "\n".join(text) + "\n")
    return used


def ram2_users(objs):
    """Every "object: section" with a relocation against a variable of the second RAM region."""
    out = set()
    for obj in objs:
        stem = os.path.basename(obj)[:-2]
        ram2_syms = set()
        for line in run(tool("objdump"), "-t", obj).splitlines():
            f = line.split()
            if len(f) >= 4 and any(x.startswith(".bss.ram2") for x in f[2:-2]):
                ram2_syms.add(f[-1])
        section = None
        for line in run(tool("objdump"), "-r", obj).splitlines():
            m = re.match(r"RELOCATION RECORDS FOR \[(.+)\]:", line)
            if m:
                section = m.group(1)
                continue
            f = line.split()
            if len(f) >= 3 and re.fullmatch(r"[0-9a-f]{8}", f[0]):
                target = re.split(r"[+-]0x", f[2])[0]
                if target.startswith(".bss.ram2") or target in ram2_syms:
                    out.add(f"{stem}: {section}")
    return out


# ---- the string pool: what is free, and the English strings that move ------------------------------

def pool_plan(orig, data):
    """From the stock image and its initialised data: {old address: new address} of the English strings
    that only the string tables point at. Stops unless the pool is laid out as POOL_FREE says."""
    def word(a):
        return struct.unpack_from("<I", orig, a - BASE)[0]

    def zlen(a):                                  # bytes of the string at a, with its end
        return orig.index(b"\0", a - BASE) - (a - BASE) + 1

    tables = range(STR_TABLES, STR_TABLES + STR_LANGS * LANG_WORDS * 4)
    english = [word(STR_TABLES + (ENGLISH * LANG_WORDS + i) * 4) for i in range(LANG_WORDS)]
    # every pointer into the pool from outside the string tables: aligned words of the image (code
    # literals, the pointer tables of units, options, wave names ...) and of the initialised data
    other = {}
    for off in range(0, len(orig) - 3, 4):
        v = struct.unpack_from("<I", orig, off)[0]
        if POOL_LO <= v < POOL_HI and BASE + off not in tables:
            other.setdefault(v, []).append(BASE + off)
    for off in range(0, len(data) - 3, 4):
        v = struct.unpack_from("<I", data, off)[0]
        if POOL_LO <= v < POOL_HI:
            other.setdefault(v, []).append(DATA_BASE + off)
    for addr, n, ptr in CJK_LISTS + KEPT_LISTS:
        if other.get(addr) != [ptr] or zlen(addr) != n:
            sys.exit(f"code-point list {addr:#x}: not {n} bytes reached only from {ptr:#x} - wrong firmware?")
    for lit, value in LIST_LITERALS:              # ... which only FUN_0802FE04 reads
        if word(lit) != value or [BASE + o for o in range(0, len(orig) - 3, 4)
                                  if struct.unpack_from("<I", orig, o)[0] == value] != [lit]:
            sys.exit(f"{lit:#x}: not the only literal {value:#x} - wrong firmware?")
    kept = bytearray(POOL_HI - POOL_LO)           # 1 = a byte of a string that something else points at
    for p in other:
        for k in range(p, min(p + zlen(p), POOL_HI)):
            kept[k - POOL_LO] = 1
    free, i = [], 0
    while i < len(kept):
        if not kept[i]:
            j = i
            while j < len(kept) and not kept[j]:
                j += 1
            if j - i >= 200:
                free.append((POOL_LO + i, POOL_LO + j))
            i = j
        else:
            i += 1
    if free != POOL_FREE:
        sys.exit("string pool: the free pieces are " + ", ".join(f"{a:#x}-{b:#x}" for a, b in free) + " - wrong firmware?")
    move = sorted({p for p in english if POOL_LO <= p < POOL_HI and p not in other})
    if (len(move), sum(zlen(p) for p in move)) != ENGLISH_MOVED:
        sys.exit(f"string pool: {len(move)} English strings of {sum(zlen(p) for p in move)} bytes to move - wrong firmware?")
    if [(i, p) for i, p in enumerate(english) if not POOL_LO <= p < POOL_HI] != \
            ABOUT_LINES:
        sys.exit("English string table: entries outside the pool are not the four About lines - wrong firmware?")
    for lo, hi in STRING_AREAS:                   # each area lies in a free piece, behind the padding of what stays
        if not any(a <= lo and hi <= b and lo - a < 4 and lo % 4 == 0 for a, b in POOL_FREE):
            sys.exit(f"string area {lo:#x}-{hi:#x} is not the start of a free piece of the pool")
    # every code region inside the pool: in a free piece or in the body of a CJK list (behind its
    # 4 bytes), from a multiple of 4 on, and clear of the areas of the moved strings
    room = POOL_FREE + [(addr + 4, addr + n) for addr, n, _ in CJK_LISTS]
    for name, _, lo, hi in REGIONS:
        if lo < POOL_HI and POOL_LO < hi:
            at = lo
            while at < hi:                        # (a list's body and the free piece behind it join up)
                nxt = [b for a, b in room if a <= at < b]
                if not nxt:
                    sys.exit(f"region {name}: {at:#x} is not free in the string pool")
                at = nxt[0]
            if lo % 4 or any(a < hi and lo < b for a, b in STRING_AREAS):
                sys.exit(f"region {name}: not aligned, or over the moved strings")
    at = [lo for lo, _ in STRING_AREAS]
    new = {}
    for p in sorted(move, key=lambda p: (-zlen(p), p)):
        for k, (_, hi) in enumerate(STRING_AREAS):
            if at[k] + zlen(p) <= hi:
                new[p] = at[k]
                at[k] += zlen(p)
                break
        else:
            sys.exit("the moved English strings do not fit their areas")
    if at != [hi for _, hi in STRING_AREAS]:
        sys.exit("the moved English strings do not fill their areas: a code region starts where they end")
    return new


def fill_missing_handlers(img, lo, no_set, no_query):
    """Step 8b: every node record of the SCPI table at `lo` (SCPI_MAX_NODES = 126 records of 16 bytes: name, query, setter, first child
    link; experiments/ram/scpi_table) that has a name gets a query and a setter: a missing one points at our stand-in.
    Refuses unless the records read as that layout. Returns (queries, setters) filled."""
    in_app = lambda v: BASE <= v < SLOT_END
    filled = [0, 0]
    named = 0
    for i in range(SCPI_MAX_NODES):
        at = lo + 16 * i - BASE
        name, query, setter, child = struct.unpack_from("<4I", img, at)
        if not name:
            if query or setter:
                sys.exit(f"SCPI table record {i}: handlers without a name - not the layout planned")
            continue
        named += 1
        if not in_app(name) or any(h and (not in_app(h) or not h & 1) for h in (query, setter)):
            sys.exit(f"SCPI table record {i}: {name:#x} {query:#x} {setter:#x} - not the layout planned")
        for k, (h, new) in enumerate(((query, no_query), (setter, no_set))):
            if not h:
                struct.pack_into("<I", img, at + 4 + 4 * k, new)
                filled[k] += 1
    left = [i for i in range(SCPI_MAX_NODES) for k in (4, 8)
            if struct.unpack_from("<I", img, lo + 16 * i - BASE)[0] and not struct.unpack_from("<I", img, lo + 16 * i + k - BASE)[0]]
    if named < 100 or left:
        sys.exit(f"SCPI table: {named} nodes, records still without a handler: {left}")
    print(f"SCPI table: {named} nodes; {filled[0]} missing queries and {filled[1]} missing setters -> the stand-ins "
          f"(scpi_no_query {no_query:#x}, scpi_no_set {no_set:#x})")
    return filled


def scpi_rework(img, regions):
    """Step 8: the SCPI tree as a table in flash, with the rework module of experiments/ram/scpi_table
    (read only: no bytecode is written there). Returns the ranges it wrote."""
    sys.dont_write_bytecode = True
    sys.path.insert(0, SCPI_DIR)
    import ram_scpi
    ram_scpi.select(TARGET.NAME)
    lo, hi = SCPI_TABLE
    before = bytes(img)
    try:                                          # (the patch's own code names the freed RAM: its regions are not searched)
        rep = ram_scpi.apply(img, BASE, lo, ignore_refs=regions)
    except ram_scpi.ReworkError as e:
        sys.exit(f"SCPI tree to flash: refused: {e}")
    wrote = sorted((c["addr"], c["end"]) for c in rep["changes"])
    nop, old, new = SCPI_NOP
    freed, spare = rep["freed_ram"][0], rep["also_unused"][0]
    if (wrote != sorted([(lo, hi), (nop, nop + 4)] + [(a, a + 4) for a in SCPI_LITERALS]) or rep["warnings"] or
            before[nop - BASE:nop - BASE + 4] != old or bytes(img[nop - BASE:nop - BASE + 4]) != new or
            any(struct.unpack_from("<I", before, a - BASE)[0] != RAM2[2] or
                struct.unpack_from("<I", img, a - BASE)[0] != lo for a in SCPI_LITERALS) or
            (freed["lo"], freed["hi"]) != (RAM2[2], RAM2[3]) or (spare["lo"], spare["hi"]) != SCPI_SPARE):
        sys.exit("SCPI tree to flash: not the change that was planned:\n" + ram_scpi.format_report(rep))
    t = rep["tree"]
    print(f"SCPI tree: {t['nodes']} nodes as a table of {hi - lo} bytes at {lo:#x}, {rep['table']['pointers_moved']} "
          f"pointers moved; literals {', '.join(f'{a:#x}' for a in SCPI_LITERALS)} -> the table; "
          f"{nop:#x}: bl builder -> nop; nop; RAM {RAM2[2]:#x}..{RAM2[3] - 1:#x} is free")
    return wrote


def main():
    global BUILD
    ap = argparse.ArgumentParser(description="Build the patched firmware package for one stock image (tools/targets).")
    ap.add_argument("--target", default=targets.DEFAULT, metavar="NAME",
                    help=f"the stock image to build for: {', '.join(targets.names())} (default {targets.DEFAULT})")
    ap.add_argument("--out", metavar="DIR", help=f"build folder (default fw/build for {targets.DEFAULT}, fw/build_<target> otherwise)")
    ap.add_argument("--build-id", type=int, metavar="N", help="the build id (default: seconds since 2026-01-01 00:00 UTC, now)")
    ap.add_argument("--trace", action="store_true", help="debug build with the FPGA write tracer (fw/trace.c)")
    args = ap.parse_args()
    trace = args.trace
    try:
        select(args.target)
    except targets.TargetError as e:
        sys.exit(f"build_patch.py: {e}")
    if args.out:
        BUILD = os.path.abspath(args.out)
    elif args.target != targets.DEFAULT:
        BUILD = os.path.join(FW, f"build_{args.target}")
    stock = lambda rel: os.path.join(WS, *rel.split("/"))
    os.makedirs(BUILD, exist_ok=True)
    elf = os.path.join(BUILD, "patch.elf")
    sources = [os.path.join(FW, "decode_ui.c"), os.path.join(FW, "decoder.c"), os.path.join(FW, "packets.c"),
               os.path.join(FW, "proto.c"), os.path.join(FW, "analyze.c"), os.path.join(FW, "menu.c"),
               os.path.join(FW, "reboot.c"), os.path.join(FW, "theme.c"), os.path.join(FW, "scope_lists.c"),
               os.path.join(FW, "strips.c"), os.path.join(FW, "strip_pixel.S"), os.path.join(FW, "wave_csv.c"),
               os.path.join(FW, "meter.c"), os.path.join(FW, "sensor.c"), os.path.join(FW, "keypad.c"),
               os.path.join(FW, "keepset.c")]             # (last: the placement of everything before it stays what it was)
    # the report's build= field: tells tools/usb_update.py which build answers
    build_id = args.build_id if args.build_id is not None else int(time.time()) - 1767225600      # seconds since 2026-01-01 00:00 UTC
    print(f"build id {build_id}" + ("" if args.target == targets.DEFAULT else f", target {args.target}"))
    if trace:
        sources.append(os.path.join(FW, "trace.c"))
    write_link_parts(BUILD)
    import target_check                           # (tools/target_check.py: what it checks and why)
    raw = target_check.sources(FW)
    if raw:                                       # every target: an address written past fw_port.h is a05's on every image
        sys.exit("stock addresses in the sources that are not written as FWA(...) / FW_FN(...) (fw/fw_port.h): " +
                 ", ".join(f"{f}:{n} {v}" for f, n, v in raw))
    write_target_header(BUILD)                    # (the stock facts the sources name, for this target)
    mem = memory_regions()                        # (read back: what the linker will be given is what the table says)
    for name, _, lo, hi in REGIONS + [RAM, RAM2]:
        if mem.get(name) != (lo, hi):
            sys.exit(f"memory.ld and tools/targets/{TARGET.NAME}.py disagree about region {name}")
    if len(mem) != len(REGIONS) + 2:
        sys.exit(f"memory.ld has a region that tools/targets/{TARGET.NAME}.py does not know")
    with open(stock(STOCK_APP), "rb") as f:
        f.seek(PIXEL_SITE + 4 - BASE)
        pixel_body = f.read(PIXEL_BODY_LEN)
    if hashlib.sha256(pixel_body).hexdigest() != PIXEL_BODY_SHA256:
        sys.exit(f"set_pixel not as expected in {STOCK_APP} - wrong firmware?")
    with open(os.path.join(BUILD, "stock_set_pixel.bin"), "wb") as f:
        f.write(pixel_body)
    objs = []                                     # separate objects: place() gives every section of each a region
    for src in sources:
        objs.append(os.path.join(BUILD, os.path.basename(src)[:-2] + ".o"))
        flags = CFLAGS + FPU_FLAGS if src.endswith(("analyze.c", "wave_csv.c", "sensor.c")) else CFLAGS
        run(tool("gcc"), *flags, f"-DBUILD_ID={build_id}", "-I", BUILD, "-c", src, "-o", objs[-1])
    place(objs)
    users = ram2_users(objs)
    run(tool("gcc"), *CFLAGS, "-T", os.path.join(FW, "link.ld"), "-L", BUILD, "-Wl,--no-warn-rwx-segments",
        "-Wl,-Map=" + os.path.join(BUILD, "patch.map"), "-o", elf, *objs, "-lgcc")
    # what the link made: the regions' sections and the two RAM sections, each at the start of its
    # region and inside it, and nothing else (a section that no list names would be one of its own)
    sizes = {name: (n, addr) for name, n, addr, _, flags in input_sections(elf) if "ALLOC" in flags and n}
    if sizes.get(".data"):
        sys.exit(".data is not empty - nothing would initialise it on the scope")
    for name, section, lo, hi in REGIONS + [RAM, RAM2]:
        n, addr = sizes.pop(section, (0, lo))
        if addr < lo or addr > lo + 7 or addr + n > hi:   # (a start up to 7 bytes in: the alignment of 64-bit fields, as in RAM2)
            sys.exit(f"{section}: {n} bytes at {addr:#x} do not fit {name} ({hi - lo} bytes at {lo:#x})")
        sizes[name] = (n, addr)
    if set(sizes) != {name for name, _, _, _ in REGIONS + [RAM, RAM2]}:
        sys.exit(f"the link made sections that have no region: {sorted(set(sizes) - {r[0] for r in REGIONS + [RAM, RAM2]})}")
    bss, bss2 = sizes["RAM"][0], sizes["RAM2"][0]
    if bool(bss2) != bool(users):
        sys.exit(f"RAM2 holds {bss2} bytes, but the objects name it from {sorted(users)}")
    syms = {}
    for line in run(tool("nm"), elf).splitlines():
        addr, kind, name = line.split()
        syms[name] = int(addr, 16)
    undefined = [l for l in run(tool("nm"), "-u", elf).splitlines() if l.strip()]
    if undefined:
        sys.exit(f"undefined symbols: {undefined}")
    state_region = RAM2 if "FW_STATE_RAM2" in TARGET_OPTIONS.get(TARGET.NAME, {}) else RAM
    if syms.get("S") != state_region[2]:          # (tools/emu and tools/device_decode_test.py read the block there)
        sys.exit(f"the state block S of decode_ui.c is not the first object of {state_region[0]}")
    blobs, free = {}, []
    for name, section, lo, hi in REGIONS:
        path = os.path.join(BUILD, f"patch_{name}.bin")
        run(tool("objcopy"), "-O", "binary", "-j", section, elf, path)
        blobs[name] = open(path, "rb").read()
        if len(blobs[name]) != sizes[name][0]:
            sys.exit(f"{section}: {len(blobs[name])} bytes extracted, the link made {sizes[name][0]}")
        free.append(hi - lo - len(blobs[name]))
        print(f"  {name:6} {lo:#010x}..{hi:#010x}  {len(blobs[name]):5} of {hi - lo:5} bytes, free {free[-1]:5}")
    print(f"code {' / '.join(str(len(b)) for b in blobs.values())} bytes (free {' / '.join(map(str, free))} = {sum(free)}), "
          f"RAM {bss} of {RAM[3] - RAM[2]} bytes, RAM2 {bss2} of {RAM2[3] - RAM2[2]} bytes"
          + (f" (used by {', '.join(sorted(users))})" if users else ""))

    orig = open(stock(STOCK_APP), "rb").read()
    data = open(stock(STOCK_DATA), "rb").read()
    if len(orig) != STOCK_LEN or hashlib.sha256(orig).hexdigest() != STOCK_SHA256:
        sys.exit(f"{STOCK_APP} is not the {VERSION} application this patch was worked out on")
    if len(data) != DATA_LEN or hashlib.sha256(data).hexdigest() != DATA_SHA256:
        sys.exit(f"{STOCK_DATA} is not the initialised data of the {VERSION} application")
    blank = orig + b"\xff" * (SLOT_END - BASE - len(orig))     # the slot as the stock image leaves it
    img = bytearray(blank)
    planned = []

    def word(a):
        return struct.unpack_from("<I", img, a - BASE)[0]

    def put(a, data):
        img[a - BASE:a - BASE + len(data)] = data
        planned.append((a, a + len(data)))

    # 1. code
    for addr, expect in GLYPH_LITERALS:
        if word(addr) != expect:
            sys.exit(f"{addr:#x}: expected glyph table literal {expect:#x} - wrong firmware?")
    moved = pool_plan(orig, data)                 # (before any code is written: the regions' right to the pool)
    for name, _, lo, hi in REGIONS:
        if name == TAIL:                          # the whole end of the slot is written: code, then the fill
            put(lo, blobs[name] + bytes([TAIL_FILL]) * (hi - lo - len(blobs[name])))
        elif blobs[name]:
            put(lo, blobs[name])
    for addr, expect in BESSEL_LITERALS:
        if word(addr) != expect:
            sys.exit(f"{addr:#x}: expected Bessel table literal {expect:#x} - wrong firmware?")
        put(addr, struct.pack("<I", AMPALT_TABLE))
    # 2. the strings: the English ones that only the tables point at move, every table is the English one
    for old, new in moved.items():
        n = orig.index(b"\0", old - BASE) - (old - BASE) + 1
        put(new, orig[old - BASE:old - BASE + n])
    eng = b"".join(struct.pack("<I", moved.get(p, p)) for p in
                   struct.unpack_from(f"<{LANG_WORDS}I", orig, STR_TABLES + ENGLISH * LANG_WORDS * 4 - BASE))
    for lang in range(STR_LANGS):
        put(STR_TABLES + lang * LANG_WORDS * 4, eng)
    for addr, _, _ in CJK_LISTS:                  # the code-point lists of the 3-byte characters end at once
        put(addr, bytes(4))
    # 3. menu tables
    for addr, expect, sym in TABLE_PATCHES:
        if word(addr) != expect:
            sys.exit(f"{addr:#x}: expected {expect:#x}, found {word(addr):#x} - wrong firmware?")
        put(addr, struct.pack("<I", syms[sym] | 1))
    # 4. display task flush call
    if bytes(img[BL_SITE - BASE:BL_SITE - BASE + 4]) != bl(BL_SITE, FLUSH_FN):
        sys.exit("display task flush call not found - wrong firmware?")
    put(BL_SITE, bl(BL_SITE, syms["overlay_flush"]))
    # 5. main loop: FUN_08016048(2) -> decode_task(2), which calls it first
    if bytes(img[MAIN_SITE - BASE:MAIN_SITE - BASE + 4]) != bl(MAIN_SITE, SETTLE_FN):
        sys.exit("main-loop call to FUN_08016048 not found - wrong firmware?")
    put(MAIN_SITE, bl(MAIN_SITE, syms["decode_task"]))
    # 5b. key task: scope_key_handler(key) -> key_hook(key), which calls it for every key it does not use
    if bytes(img[KEY_SITE - BASE:KEY_SITE - BASE + 4]) != bl(KEY_SITE, KEY_FN):
        sys.exit("key handler call not found - wrong firmware?")
    put(KEY_SITE, bl(KEY_SITE, syms["key_hook"]))
    # ... and in multimeter mode FUN_08035B7C(key) -> dmm_key_hook(key), which calls it for every key it does not use
    if bytes(img[DMM_KEY_SITE - BASE:DMM_KEY_SITE - BASE + 4]) != bl(DMM_KEY_SITE, DMM_KEY_FN):
        sys.exit("multimeter key handler call not found - wrong firmware?")
    put(DMM_KEY_SITE, bl(DMM_KEY_SITE, syms["dmm_key_hook"]))
    # 5c. set_pixel: entry -> sp_entry, which runs the two replaced instructions and, for every pointer
    # that is not a strip tag, the stock code that follows them, which it has as a copy: the same 56 bytes
    at = PIXEL_SITE - BASE
    if bytes(img[at:at + 4]) != PIXEL_OLD or bytes(img[at + 4:at + 4 + PIXEL_BODY_LEN]) != pixel_body:
        sys.exit("set_pixel not as expected - wrong firmware?")
    for addr, expect in STRIP_SITES:
        if bytes(img[addr - BASE:addr - BASE + len(expect)]) != expect:
            sys.exit(f"{addr:#x}: expected {expect.hex()} - wrong firmware?")
    at = syms["sp_stock"] - BASE
    if bytes(img[at:at + PIXEL_BODY_LEN]) != pixel_body:
        sys.exit("fw/strip_pixel.S: what follows sp_stock is not the stock set_pixel body")
    put(PIXEL_SITE, bl(PIXEL_SITE, syms["sp_entry"], link=False))
    # 5d. display task: the scope renderer's call -> render_hook
    lo, hi, crc = TASK_TAIL
    tail = bytearray(orig[lo - BASE:hi - BASE])
    for site in (RENDER_SITE, BL_SITE):
        tail[site - lo:site - lo + 4] = bytes(4)
    if bytes(orig[RENDER_SITE - BASE:RENDER_SITE - BASE + 4]) != bl(RENDER_SITE, RENDER_FN) or zlib.crc32(bytes(tail)) != crc:
        sys.exit(f"display task not as expected (crc {zlib.crc32(bytes(tail)):#010x}) - wrong firmware?")
    put(RENDER_SITE, bl(RENDER_SITE, syms["render_hook"]))
    # 5d2. display task: the multimeter renderer's call -> dmm_hook (meter.c meter_render decides whether it runs)
    if not lo <= DMM_SITE < hi or bytes(orig[DMM_SITE - BASE:DMM_SITE - BASE + 4]) != bl(DMM_SITE, DMM_FN):
        sys.exit("display task: the multimeter renderer's call not found - wrong firmware?")
    if syms["dmm_hook"] & 1 or syms.get("meter_render") is None:
        sys.exit("dmm_hook / meter_render missing")
    put(DMM_SITE, bl(DMM_SITE, syms["dmm_hook"]))
    # 5e. the framebuffer's scratch users: the wave file's export, the flash CRC, the '#' download
    if bytes(img[CSV_SITE - BASE:CSV_SITE - BASE + 4]) != bl(CSV_SITE, CSV_FN):
        sys.exit("wave export call not found - wrong firmware?")
    put(CSV_SITE, bl(CSV_SITE, syms["csv_hook"]))
    lo, hi, crc = CRC_FN
    if zlib.crc32(bytes(orig[lo - BASE:hi - BASE])) != crc:
        sys.exit(f"flash CRC routine not as expected (crc {zlib.crc32(bytes(orig[lo - BASE:hi - BASE])):#010x}) - wrong firmware?")
    for addr, old, new in CRC_BYTES:
        if img[addr - BASE] != old:
            sys.exit(f"{addr:#x}: expected {old:#04x} - wrong firmware?")
        put(addr, bytes([new]))
    if bytes(img[HASH_SITE - BASE:HASH_SITE - BASE + 4]) != HASH_OLD:
        sys.exit("USB packet splitter not as expected - wrong firmware?")
    put(HASH_SITE + 3, HASH_NEW[3:])
    # 6. SCPI nodes
    for old, movs, mov, lit, setter, sym, name_at, new in SCPI_PATCHES:
        if (bytes(img[movs - BASE:movs - BASE + 2]) != b"\x00\x23" or
                bytes(img[mov - BASE:mov - BASE + 2]) != b"\x18\x46" or word(lit) != setter or
                bytes(img[name_at - BASE:name_at - BASE + len(old) + 1]) != old + b"\0"):
            sys.exit(f"SCPI node {old!r}: original code not as expected - wrong firmware?")
        put(movs, b"\x00\x20")                    # movs r0,#0  (parent = root)
        put(mov, b"\x13\x46")                     # mov  r3,r2  (query = setter = our handler)
        put(lit, struct.pack("<I", syms[sym] | 1))
        put(name_at, new.ljust(len(old) + 1, b"\0"))
    # 6b. factory default of the auto shut-off: Unlimited
    if AUTO_OFF_UNLIMITED:
        at = AUTO_OFF_SITE - BASE
        if (bytes(img[at - len(AUTO_OFF_BEFORE):at]) != AUTO_OFF_BEFORE or
                bytes(img[at:at + len(AUTO_OFF_OLD)]) != AUTO_OFF_OLD):
            sys.exit("factory-defaults code not as expected - wrong firmware?")
        put(AUTO_OFF_SITE, AUTO_OFF_NEW)
    # 6c. start-up: the read of the "upgraded" word -> keepset, which decides (fw/keepset.c)
    for lo, hi, crc, what in KEEP_STOCK:
        if zlib.crc32(bytes(orig[lo - BASE:hi - BASE])) != crc:
            sys.exit(f"{what} not as expected (crc {zlib.crc32(bytes(orig[lo - BASE:hi - BASE])):#010x}) - wrong firmware?")
    if bytes(img[KEEP_SITE - BASE:KEEP_SITE - BASE + 4]) != KEEP_OLD:
        sys.exit("start-up: the read of the upgraded word not found - wrong firmware?")
    put(KEEP_SITE, bl(KEEP_SITE, syms["keepset"]))
    # 7. FPGA write helpers -> tracer (debug builds only)
    for addr, expect, sym in HELPER_PATCHES if trace else []:
        if bytes(img[addr - BASE:addr - BASE + 4]) != expect:
            sys.exit(f"{addr:#x}: helper entry not as expected - wrong firmware?")
        put(addr, bl(addr, syms[sym], link=False))

    # 8. the SCPI tree as a table in flash: last, so that the table is the tree of this very image.
    # Its place: inside entries 2..112 of the 14-px glyph table (which the glyph literals alone
    # reach), no code region, and still the stock bytes.
    # The rest of those entries, up to SCPI_TABLE_SPARE, is the code region SCPI_TABLE_REGION (exactly that, nothing more).
    base14, entries, stride = GLYPH14
    lo, hi = SCPI_TABLE
    if (not base14 + 2 * stride <= lo < hi <= SCPI_TABLE_SPARE <= base14 + entries * stride or lo % 4 or
            any(a < hi and lo < b for _, _, a, b in REGIONS) or
            {r: (a, b) for r, _, a, b in REGIONS}.get(SCPI_TABLE_REGION) != (hi, SCPI_TABLE_SPARE) or
            img[lo - BASE:hi - BASE] != orig[lo - BASE:hi - BASE]):
        sys.exit("the place of the SCPI table is not free")
    open(os.path.join(BUILD, "mcu_app_pre_scpi.bin"), "wb").write(img)
    planned += scpi_rework(img, [(a, b) for _, _, a, b in REGIONS])
    # 8b. the handlers the stock tree lacks -> our stand-ins (fw/decode_ui.c scpi_no_set / scpi_no_query): the stock
    # dispatcher calls a missing handler at address 0 and the scope switches off (analysis/device/scpi.md 1.7). Only the
    # table changes (inside the range step 8 wrote); the dispatcher stays the stock one.
    fill_missing_handlers(img, lo, syms["scpi_no_set"] | 1, syms["scpi_no_query"] | 1)

    # verify: only planned bytes changed, and every string table entry reads as the stock English one
    changed = [i + BASE for i in range(len(img)) if img[i] != blank[i]]
    stray = [a for a in changed if not any(lo <= a < hi for lo, hi in planned)]
    if stray:
        sys.exit(f"bytes changed outside planned ranges: {[hex(a) for a in stray[:10]]}")
    for i in range(STR_LANGS * LANG_WORDS):
        new = word(STR_TABLES + 4 * i)
        old = struct.unpack_from("<I", orig, STR_TABLES + (ENGLISH * LANG_WORDS + i % LANG_WORDS) * 4 - BASE)[0]
        if (new != old or POOL_LO <= new < POOL_HI) and (
                not POOL_LO <= new < POOL_HI or
                img[new - BASE:img.index(b"\0", new - BASE) + 1] != orig[old - BASE:orig.index(b"\0", old - BASE) + 1]):
            sys.exit(f"string table entry {i}: does not read as the English string {i % LANG_WORDS}")
    print(f"{len(changed)} bytes changed, all inside the {len(planned)} planned ranges; "
          f"{len(moved)} English strings moved, {STR_LANGS * LANG_WORDS} table entries read as the stock English strings")
    for lo, hi in planned:
        if hi - lo >= 64:
            n = sum(1 for a in range(lo, hi) if img[a - BASE] != blank[a - BASE])
            print(f"  {lo:#010x}-{hi:#010x}  {hi - lo:5} bytes written, {n:5} changed")

    out_app = os.path.join(BUILD, "mcu_app_patched.bin")
    open(out_app, "wb").write(img)
    if TARGET.NAME != targets.DEFAULT:            # another image than the one the sources were written on: nothing of a05's may be left
        seen, unexplained = target_check.objects(BUILD, tool, TARGET)
        if unexplained:
            sys.exit(f"target {TARGET.NAME}: values in the stock image's flash / RAM that tools/targets/{TARGET.NAME}.py does not "
                     "account for (tools/target_check.py):\n" + "\n".join(f"  {o} {w}: {v:#010x}" for o, w, v, _ in unexplained))
        try:
            checked = target_check.image(BUILD, tool, TARGET)
        except target_check.CheckError as e:
            sys.exit(f"target {TARGET.NAME}: the patched image is not what was planned (tools/target_check.py):\n{e}")
        print(f"target {TARGET.NAME}: {len(seen)} literal words / movw-movt values of the objects lie in the stock image's flash or RAM, "
              f"each a value of the table (or the patch's own); {len(checked) - 2} patched sites decode as planned; {checked[-2]}; {checked[-1]}")

    # disassemble the patched sites as a sanity check
    def dis(lo, hi):
        text = run(tool("objdump"), "-D", "-b", "binary", "-marm", "-Mforce-thumb", f"--adjust-vma={BASE:#x}",
                   f"--start-address={lo:#x}", f"--stop-address={hi:#x}", out_app)
        return "\n".join(l for l in text.splitlines() if re.match(r"\s*[0-9a-f]{7,8}:\s", l))

    print("patched call site:\n" + dis(BL_SITE - 4, BL_SITE + 6))
    print("patched main loop:\n" + dis(MAIN_SITE - 2, MAIN_SITE + 4))
    print("patched key task:\n" + dis(KEY_SITE - 2, KEY_SITE + 4))
    print("factory defaults (auto shut-off " + ("Unlimited" if AUTO_OFF_UNLIMITED else "30 min, stock") + "):\n" +
          dis(AUTO_OFF_SITE - 8, AUTO_OFF_SITE + 18))
    wrapper = SCPI_NOP[0] - 2                     # push {r4,lr}; bl builder; pop {r4,pc}
    print(f"start-up wrapper of the SCPI tree builder (FUN_{wrapper:08X}):\n" + dis(wrapper, wrapper + 8))
    print(f"start-up FUN_{KEEP_STOCK[0][0]:08X}, the third test (keepset at {syms['keepset']:#x}):\n" +
          dis(KEEP_SITE - 6, KEEP_SITE + 10))
    print("FPGA write tracer:", "INCLUDED (debug build)" if trace else "not included")

    stage = os.path.join(BUILD, "upp")
    os.makedirs(stage, exist_ok=True)
    shutil.copy(stock(STOCK_HEADER), os.path.join(stage, "header.bin"))
    shutil.copy(stock(STOCK_FPGA), os.path.join(stage, "fpga_bitstream.bin"))
    shutil.copy(out_app, os.path.join(stage, "mcu_app.bin"))
    sys.path.insert(0, os.path.join(WS, "tools"))
    import upp_tool
    upp = os.path.join(BUILD, f"{MODEL}_decode.upp")
    upp_tool.pack(stage, upp)
    # the package for USB updates: app section only, so the bootloader leaves the FPGA's
    # configuration flash alone (it processes only slots whose type is 1)
    os.makedirs(os.path.join(BUILD, "usb"), exist_ok=True)
    upp_tool.pack(stage, os.path.join(BUILD, "usb", "Scope.upp"), app_only=True)
    print(f"app {len(img)} bytes, crc32 {zlib.crc32(img):#010x} (original {zlib.crc32(orig):#010x})")


if __name__ == "__main__":
    main()
