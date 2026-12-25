"""Target a07: OWON HDS2102S_LS V4.9.0 (dump-extracted; 458,836 B, +152 B over a05).

Same 512 KB / 64 KB board, bootloader, strings (188 x 8), fonts/tables (+0x90), probe tables (5 V / 3 A),
settings layout (0x868 / 0x1EC / 0x674), popups, and label regions as a05. Adopts 4-decimal CSV,
late remote-key clearing with KEY_REMOTE_STEPS at 0x20000494 (+4 on 0x20000494..0x20000743), and
130 SCPI tree slots (+0x60 on .bss >= 0x20001934 -> SP 0x2000FE48, 440 B above stack -> FW_STATE_RAM2).
"""
from . import a05 as _a5, a08 as _a8

# Piecewise flash shift a05 -> a07 (verified against V4.9.0 image) and RAM shift
_f_segs = ((0x0800F044, 0x0), (0x08010C4E, -0x3C), (0x08012EE0, -0x12C), (0x0801E328, -0x144),
           (0x08023038, -0xD8), (0x08024BA0, -0xCC), (0x0802ED40, -0xC8), (0x0803A66C, -0xAC),
           (0x0803BA42, -0x94), (0x0803F61C, -0x84), (0x08040BD0, -0x58), (0x0804157A, 0x80),
           (0x0807D000, 0x90))


def _f(a):
    if a < 0x0800C800 or a >= 0x0807D000:
        return a
    for hi, d in _f_segs:
        if (a & ~1) < hi:
            return a + d
    return a


def _r(a):
    if a < 0x20000494:
        return a
    if a < 0x20000744:
        return a + 4
    return a if a < 0x20001934 else a + 0x60


NAME, PROGRAM, VERSION, MODEL = "a07", "A07", "V4.9.0", "HDS2102S"
# Stock inputs extracted locally from a private read-only MCU flash backup via
# `python tools/extract_dump.py path/to/flash.bin` (see docs/TOOLS.md and docs/RECOVERY.md).
# OWON publishes no V4.9.0 .upp file; never commit or share the backup or external/a07_extracted/.
STOCK_UPP = STOCK_FPGA = None
STOCK_APP = "external/a07_extracted/mcu_app.bin"
STOCK_DATA = "external/a07_extracted/sram_init.bin"
STOCK_HEADER = "external/a07_extracted/header.bin"

BASE, SLOT_END, STOCK_LEN, DATA_LEN = _a5.BASE, _a5.SLOT_END, 458836, _a5.DATA_LEN
STOCK_SHA256 = "2a5ffb41070c1101f9f920c6d8bebdacfac286d7527ec50fdc2cf1b1291c6866"
DATA_SHA256 = "6feff605bc08b18840ae86ac61feb0fd3be6ce4885f25bc3ed8cd6008084340b"

# Regions: all a05 regions +0x90 except FLASH9 (behind 3,112 B SCPI table) and FLASH10 (tail behind STOCK_LEN)
REGIONS = [(n, s, 0x08064C9C, 0x08064D04) if n == "FLASH9" else
           (n, s, 0x0807C854, SLOT_END) if n == "FLASH10" else
           (n, s, lo + 0x90, hi + 0x90) for n, s, lo, hi in _a5.REGIONS]
TAIL, FAR_REGION, SCPI_TABLE_REGION = _a5.TAIL, _a5.FAR_REGION, _a5.SCPI_TABLE_REGION
RAM = ("RAM", ".bss", 0x2000FE48, 0x20010000)
RAM2 = ("RAM2", ".bss2", 0x20000D6C, 0x20001994)     # 130 node + 130 link records (1..128 used): 3,112 B
SCPI_SPARE = (0x20001994, 0x2000199C)

BESSEL_LITERALS = [(_f(a), v + 0x90) for a, v in _a5.BESSEL_LITERALS]
AMPALT_TABLE = _a5.AMPALT_TABLE + 0x90
GLYPH_LITERALS = [(_f(a), v + 0x90) for a, v in _a5.GLYPH_LITERALS]

STR_TABLES, LANG_WORDS, ENGLISH, STR_LANGS = _a5.STR_TABLES + 0x90, _a5.LANG_WORDS, _a5.ENGLISH, _a5.STR_LANGS
POOL_LO, POOL_HI = _a5.POOL_LO + 0x90, _a5.POOL_HI + 0x90
POOL_FREE = [(lo + 0x90, hi + 0x90) for lo, hi in _a5.POOL_FREE]
ENGLISH_MOVED = _a5.ENGLISH_MOVED
STRING_AREAS = [(lo + 0x90, hi + 0x90) for lo, hi in _a5.STRING_AREAS]
CJK_LISTS = [(a + 0x90, n, _r(p)) for a, n, p in _a5.CJK_LISTS]
KEPT_LISTS = [(a + 0x90, n, _r(p)) for a, n, p in _a5.KEPT_LISTS]
LIST_LITERALS = [(_f(a), _r(v)) for a, v in _a5.LIST_LITERALS]

GLYPH14 = (_a5.GLYPH14[0] + 0x90, _a5.GLYPH14[1], _a5.GLYPH14[2])
SCPI_TABLE = (0x08064074, 0x08064C9C)
SCPI_TABLE_SPARE = _a5.SCPI_TABLE_SPARE + 0x90
SCPI_NOP = (_f(_a5.SCPI_NOP[0]), bytes.fromhex("fff7bbf9"), _a5.SCPI_NOP[2])
SCPI_LITERALS = [_f(a) for a in _a5.SCPI_LITERALS]

BL_SITE, FLUSH_FN = _f(_a5.BL_SITE), _f(_a5.FLUSH_FN)
MAIN_SITE, SETTLE_FN = _f(_a5.MAIN_SITE), _f(_a5.SETTLE_FN)
KEY_SITE, KEY_FN = 0x08020396, _f(_a5.KEY_FN)
DMM_KEY_SITE, DMM_KEY_FN = 0x0802039E, _f(_a5.DMM_KEY_FN)
PIXEL_SITE, PIXEL_OLD, PIXEL_BODY_LEN, PIXEL_BODY_SHA256 = _f(_a5.PIXEL_SITE), _a5.PIXEL_OLD, _a5.PIXEL_BODY_LEN, _a5.PIXEL_BODY_SHA256
RENDER_SITE, RENDER_FN = _f(_a5.RENDER_SITE), _f(_a5.RENDER_FN)
DMM_SITE, DMM_FN = _f(_a5.DMM_SITE), _f(_a5.DMM_FN)
TASK_TAIL = (_f(_a5.TASK_TAIL[0]), _f(_a5.TASK_TAIL[1]), 0xAB4EBF40)
STRIP_SITES = [(0x0802EA84, bytes.fromhex("322c0020"))] + [(_f(a), b) for a, b in _a5.STRIP_SITES[1:]]
CSV_SITE, CSV_FN = _f(_a5.CSV_SITE), _f(_a5.CSV_FN)
CRC_BYTES = [(_f(a), o, n) for a, o, n in _a5.CRC_BYTES]
CRC_FN = (_f(_a5.CRC_FN[0]), _f(_a5.CRC_FN[1]), 0x98D8432B)
HASH_SITE, HASH_OLD, HASH_NEW = _f(_a5.HASH_SITE), _a5.HASH_OLD, _a5.HASH_NEW
AUTO_OFF_SITE, AUTO_OFF_BEFORE, AUTO_OFF_OLD, AUTO_OFF_NEW = _f(_a5.AUTO_OFF_SITE), _a5.AUTO_OFF_BEFORE, _a5.AUTO_OFF_OLD, _a5.AUTO_OFF_NEW
KEEP_SITE, KEEP_OLD = _f(_a5.KEEP_SITE), _a5.KEEP_OLD
KEEP_STOCK = [(_f(lo), _f(hi), crc, f"{what.split(' FUN_')[0]} FUN_{_f(lo):08X}") for (lo, hi, _, what), crc in
              zip(_a5.KEEP_STOCK, (0xF1558C71, 0x104625B0, 0x9619EB71, 0xF51339A7, 0x83727994, 0x1F908BCD))]
TABLE_PATCHES = [(a + 0x90, _f(w) if w else 0, s) for a, w, s in _a5.TABLE_PATCHES]
SCPI_PATCHES = [
    (b"SECurity", 0x0801DE1C, 0x0801DE22, 0x0801E098, 0x0801C4F5, "scpi_decode", 0x0801E09C, b"DECode"),
    (b"VIDEO",    0x0801DED8, 0x0801DEDE, 0x0801E17C, 0x08040C55, "scpi_snap",   0x0801E180, b"SNAP"),
    (b"VOLFULL",  0x0801DEE4, 0x0801DEEA, 0x0801E188, 0x08040D19, "scpi_memory", 0x0801E18C, b"MEMory"),
    (b"SERial",   0x0801DDDE, 0x0801DDE4, 0x0801E050, 0x0801C565, "scpi_noop",   0x0801E054, b"SERial"),
]
HELPER_PATCHES = [(_f(a), b, s) for a, b, s in _a5.HELPER_PATCHES]

DATA_BASE, SCPI_MAX_NODES = _a5.DATA_BASE, 130
ABOUT_LINES = [(i, _r(a)) for i, a in _a5.ABOUT_LINES]


class SCPI_EMU:
    _e = _a5.SCPI_EMU
    MAIN, MAIN_CALLS_WRAPPER, MAIN_AFTER_WRAPPER = _f(_e.MAIN), _f(_e.MAIN_CALLS_WRAPPER), _f(_e.MAIN_AFTER_WRAPPER)
    WRAPPER, WRAPPER_BL, WRAPPER_RET = _f(_e.WRAPPER), _f(_e.WRAPPER_BL), _f(_e.WRAPPER_RET)
    BUILDER, ADD_NODE, CMD_LOOP, QUEUE = _f(_e.BUILDER), _f(_e.ADD_NODE), _f(_e.CMD_LOOP), _f(_e.QUEUE)
    DISPATCH, LOOKUP, CALL_QUERY, CALL_SET = _f(_e.DISPATCH), _f(_e.LOOKUP), _f(_e.CALL_QUERY), _f(_e.CALL_SET)
    LIT_DISPATCH, LIT_LOOKUP, LIT_BUILDER = _f(_e.LIT_DISPATCH), _f(_e.LIT_LOOKUP), _f(_e.LIT_BUILDER)
    LIT_ADD_NODES, LIT_ADD_NNODES, LIT_ADD_NLINKS, LIT_ADD_LINKS = (
        _f(_e.LIT_ADD_NODES), _f(_e.LIT_ADD_NNODES), _f(_e.LIT_ADD_NLINKS), _f(_e.LIT_ADD_LINKS))
    NODE_SIZE, LINK_SIZE, PARSER_STATE, REPLY_BUF, ARG_BUF = _e.NODE_SIZE, _e.LINK_SIZE, _e.PARSER_STATE, _e.REPLY_BUF, _e.ARG_BUF
    OTHER_HANDLERS = {_f(a): n for a, n in _e.OTHER_HANDLERS.items()}
    CODE_SITES = [(_f(a), b, m) for a, b, m in _e.CODE_SITES]


class SCPI_REWORK:
    _w = _a5.SCPI_REWORK
    FUNCTIONS = {
        "dispatcher FUN_08019E3C": (0x08019E3C, 0x08019EB8, "365ef01db177536b"),
        "child lookup FUN_08012DD8": (0x08012DD8, 0x08012E30, "ba7a25ee41b00f08"),
        "add_node FUN_080283AC": (0x080283AC, 0x08028498, "97f48ac9f87e20ed"),
        "command loop FUN_0801C368": (0x0801C368, 0x0801C3D6, "937b8827835a5e47"),
    }
    ADD_NODE_FN, BUILDER_END, MAIN_END = "add_node FUN_080283AC", 0x0801E27C, SCPI_EMU.MAIN + 0xB8
    LITERAL_LOADS = [(_f(i), _f(l)) for i, l in _w.LITERAL_LOADS]
    DISPATCH_CALLER, LOOKUP_CALLER = _f(_w.DISPATCH_CALLER), _f(_w.LOOKUP_CALLER)
    CODE_END = _w.CODE_END + 0x90
    PATCH_CODE = [(lo + 0x90, hi + 0x90) for lo, hi in _w.PATCH_CODE]
    DISPATCH_SPAN = (_f(_w.DISPATCH_SPAN[0]), _f(_w.DISPATCH_SPAN[1]))
    LOOKUP_SPAN = (_f(_w.LOOKUP_SPAN[0]), _f(_w.LOOKUP_SPAN[1]))


FW_ROUTINES = {k: _f(k) for k in _a8.FW_ROUTINES}
FW_RAM = {k: _r(k) for k in _a8.FW_RAM}
FW_FLASH = {k: _f(k) for k in _a8.FW_FLASH}
FW_EXTRA = {k: _r(k) for k in _a8.FW_EXTRA}

STRINGS, STRING_SHIFT, POPUP_SHIFT, REGION_SHIFT = _a5.STRINGS, _a5.STRING_SHIFT, _a5.POPUP_SHIFT, _a5.REGION_SHIFT
SETTINGS_SETUP_N, SETTINGS_N, FACTORY_BLOCK_N = _a5.SETTINGS_SETUP_N, _a5.SETTINGS_N, _a5.FACTORY_BLOCK_N
PROBE_V_RATIOS, PROBE_A_RATIOS = _a5.PROBE_V_RATIOS, _a5.PROBE_A_RATIOS
CSV_DECIMALS, KEY_REMOTE_LATE, KEY_REMOTE_STEPS = 4, True, 0x20000494
