"""The stock firmware images the patch can be built for: one table module per image (a05.py is the model).

    import targets
    T = targets.load("a05")        # the module: T.BASE, T.REGIONS, T.KEY_SITE, T.SCPI_EMU.BUILDER ...
    targets.names()                # ["a05", ...]

tools/build_patch.py --target NAME builds for one of them; experiments/ram/scpi_table (scpi_emu, ram_scpi,
static_scan) take their addresses from the same table. A table holds facts about the stock image only.

    targets.board(T)               # the board the image runs on: T's board facts, today's values where T has none
"""
import importlib
import os
import re
import types

DEFAULT = "a05"
HERE = os.path.dirname(os.path.abspath(__file__))
FLASH_LO, RAM_LO = 0x08000000, 0x20000000


class TargetError(ValueError):
    pass


# ---- the board: the memory map of the MCU the stock image runs on, and the bootloader's layout ------------------------
# a05 and a08 (and every program of the HDS2202S's generation) run on a 512 KB / 64 KB GD32F303 with the application at
# 0x0800C800 and the parameter page and factory block at the end of the 512 KB; their tables do not name these facts
# (the values below are theirs). A table of the other generation (1 MB / 96 KB, application at 0x0800D000: OWON's V6.1.0
# for the HDS2202SE_LSc, V11.0.0 of the HDS242S; analysis/firmware_compare/c06_tools_port.md) names them at its top:
#   APP_BASE       where the bootloader puts the application (= BASE, which every table has)
#   FLASH_SIZE     the MCU's flash (bytes, from 0x08000000)
#   RAM_SIZE       the MCU's SRAM (bytes, from 0x20000000)
#   SLOT_END       the end of the application slot the bootloader erases (every table has it)
#   PARAM_PAGE     the parameter page (checksum, "upgraded" word, install request)
#   FACTORY_BLOCK  the factory block in flash (model, serial, calibration)
#   APP_LEN        the length of the package's application = the whole slot, SLOT_END - APP_BASE (the build writes the
#                  whole slot; a table that means the stock program's length by it has STOCK_LEN for that)
#   STACK_TOP      the stock image's initial stack pointer (vector 0); RAM above it is the patch's RAM (RAM)
#   RAM_FREE       bytes of RAM above the stock stack (STACK_TOP .. the RAM's end): what the region RAM may use
OLD_BOARD = {"FLASH_SIZE": 0x80000, "RAM_SIZE": 0x10000, "PARAM_PAGE": 0x0807D000, "FACTORY_BLOCK": 0x0807D800}
BOARD_FACTS = ("APP_BASE", "FLASH_SIZE", "RAM_SIZE", "SLOT_END", "PARAM_PAGE", "FACTORY_BLOCK", "APP_LEN", "STACK_TOP",
               "RAM_FREE")


def board(T):
    """The board facts of target table T (a module from load(), or anything with its names) as a namespace with the
    names of BOARD_FACTS plus FLASH_END, RAM_END and SLOT_LEN: the table's own where it has them, else the 512 KB / 64 KB board's
    (OLD_BOARD; APP_BASE = BASE, APP_LEN = SLOT_END - BASE, STACK_TOP = the start of the region RAM, RAM_FREE = the
    bytes from there to the RAM's end). TargetError if the facts do not fit together."""
    b = types.SimpleNamespace(**{n: getattr(T, n, OLD_BOARD.get(n)) for n in BOARD_FACTS})
    name = getattr(T, "NAME", "?")
    if b.APP_BASE is None:
        b.APP_BASE = T.BASE
    if b.APP_LEN is None:
        b.APP_LEN = T.SLOT_END - T.BASE
    if b.STACK_TOP is None:
        b.STACK_TOP = T.RAM[2]
    b.FLASH_END, b.RAM_END = FLASH_LO + b.FLASH_SIZE, RAM_LO + b.RAM_SIZE
    if b.RAM_FREE is None:
        b.RAM_FREE = b.RAM_END - b.STACK_TOP
    b.SLOT_LEN = T.SLOT_END - T.BASE                    # what the build's image and the package's application are long
    problems = []
    if b.APP_BASE != T.BASE:
        problems.append(f"APP_BASE {b.APP_BASE:#x} is not BASE {T.BASE:#x}")
    if not FLASH_LO < b.APP_BASE < b.SLOT_END <= b.PARAM_PAGE < b.FACTORY_BLOCK < b.FLASH_END:
        problems.append(f"flash layout APP_BASE {b.APP_BASE:#x} < SLOT_END {b.SLOT_END:#x} <= PARAM_PAGE {b.PARAM_PAGE:#x} "
                        f"< FACTORY_BLOCK {b.FACTORY_BLOCK:#x} < the flash's end {b.FLASH_END:#x} does not hold")
    if b.APP_LEN not in (b.SLOT_END - b.APP_BASE, getattr(T, "STOCK_LEN", None)):
        problems.append(f"APP_LEN {b.APP_LEN:#x} is neither the slot ({b.SLOT_END - b.APP_BASE:#x}) nor STOCK_LEN")
    if not RAM_LO < b.STACK_TOP <= b.RAM_END:
        problems.append(f"STACK_TOP {b.STACK_TOP:#x} is not in the RAM (to {b.RAM_END:#x})")
    elif b.RAM_FREE != b.RAM_END - b.STACK_TOP:
        problems.append(f"RAM_FREE {b.RAM_FREE} is not the RAM above STACK_TOP ({b.RAM_END - b.STACK_TOP} bytes)")
    for _, _, lo, hi in getattr(T, "REGIONS", ()):
        if not b.APP_BASE <= lo <= hi <= b.SLOT_END:
            problems.append(f"flash region {lo:#x}..{hi:#x} is not inside the slot")
    for r in (getattr(T, "RAM", None), getattr(T, "RAM2", None)):
        if r is not None and not RAM_LO <= r[2] <= r[3] <= b.RAM_END:
            problems.append(f"RAM region {r[0]} {r[2]:#x}..{r[3]:#x} is not inside the RAM (to {b.RAM_END:#x})")
    if problems:
        raise TargetError(f"target {name!r}: " + "; ".join(problems))
    return b


def node_layout(T):
    """A record of the SCPI node array of T's stock program: (bytes, name inline?, offset of the query handler, of the
    setter, of the first child link). The programs from V2.3.0 on have 16 bytes with a pointer to the name; the old
    generation (o07) has 24 with the name itself in front."""
    e = T.SCPI_EMU
    return (e.NODE_SIZE, getattr(e, "NAME_INLINE", False), getattr(e, "OFF_QUERY", 4), getattr(e, "OFF_SETTER", 8),
            getattr(e, "OFF_CHILD", 12))


def names():
    return sorted(f[:-3] for f in os.listdir(HERE) if re.fullmatch(r"[a-z][a-z0-9]*\.py", f))


def _facts(obj):
    return {n for n in vars(obj) if n.isupper()}


def load(name):
    """The table module of target `name`. TargetError (one line) if there is none, or if it lacks a name that the
    model table a05 has (also inside the SCPI_EMU and SCPI_REWORK groups)."""
    if name not in names():
        raise TargetError(f"no target {name!r}: tools/targets has {', '.join(names())}")
    mod = importlib.import_module(f"{__name__}.{name}")
    model = importlib.import_module(f"{__name__}.{DEFAULT}")
    missing = sorted(_facts(model) - _facts(mod))
    for group in ("SCPI_EMU", "SCPI_REWORK"):
        if hasattr(mod, group):
            missing += sorted(f"{group}.{n}" for n in _facts(getattr(model, group)) - _facts(getattr(mod, group)))
    if missing:
        raise TargetError(f"target {name!r} (tools/targets/{name}.py) lacks: {', '.join(missing)}")
    if mod.NAME != name:
        raise TargetError(f"tools/targets/{name}.py says NAME = {mod.NAME!r}")
    return mod
