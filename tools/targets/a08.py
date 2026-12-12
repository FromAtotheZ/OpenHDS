"""Target a08: OWON's program "A08" = HDS2102S_LS V4.10.0 (owon_firmwares/Scope.upp; the next program step after a05).

The same names as a05.py (the model table; read its comments for what each fact is and why the build needs it),
with the values of THIS stock image. How each value was found and checked is in analysis/firmware_compare/a08_table.md
(scripts: analysis/firmware_compare/scripts/a08_*.py; a08_check_table.py reads this file against the image).
PC work only: a build for this target exists (tools/build_patch.py --target a08; analysis/firmware_compare/a08_port.md
says what was changed for it and what the emulator showed), and nothing of it has been on a scope.

What a comment here says about a value:
  (no remark)   read from the A08 image at the place the A05 fact maps to (instruction pairing of the two listings,
                literal words, identical content), and a08_check_table.py finds the bytes / checksum given here
  DERIVED       not a fact read from the image alone: made by a rule from such facts (the rule is named)
  UNVERIFIED    None: not established

What the sources take from this table (fw/fw_port.h; tools/build_patch.py write_target_header puts it into
<build>/fw_target.h): every address they name (FW_ROUTINES / FW_RAM / FW_FLASH / FW_EXTRA), the string count and
the shifts of string, popup and region numbers, the setup block's size, the probe ratio tables' lengths, the wave
file's decimals, and how the key task treats a remote key. What a table cannot give - RAM above the stack is 304
bytes here against the 520 of the patch's state block - is a choice of the patch (build_patch.py TARGET_OPTIONS).
"""
NAME = "a08"
PROGRAM = "A08"
VERSION = "V4.10.0"                                  # as the build's messages name the stock application
MODEL = "HDS2102S"                                   # the package this program comes in is OWON's HDS2102S_LS file
# The stock inputs, from the project root: analysis/firmware_compare/scripts/a08_extract.py unpacks
# owon_firmwares/Scope.upp (1,202,293 bytes, SHA-256 dd6171cc...6d09) into external/a08_extracted/ as
# tools/setup_stock.py does for a05 (tools/keil_rwdata.py's unpacker with this image's region table, 0x0807C8B0).
# OWON's files: never published.
STOCK_UPP = "owon_firmwares/Scope.upp"
STOCK_APP = "external/a08_extracted/mcu_app.bin"
STOCK_DATA = "external/a08_extracted/sram_init.bin"
STOCK_HEADER = "external/a08_extracted/header.bin"
STOCK_FPGA = "external/a08_extracted/fpga_bitstream.bin"

BASE = 0x0800C800
# The application slot is the bootloader's, not the program's: as a05. The stock image ends at 0x0807CB88
# (972 bytes more than a05's).
SLOT_END = 0x0807D000
STOCK_LEN = 459656
STOCK_SHA256 = "237926e6086853ecac8b58359537d8e403868320c01687146970953346dd550c"
DATA_SHA256 = "9eea77db9227964d022d7bbeaa87aef5161fba0c8201973f813ce3a3c4951702"
DATA_LEN = 0x868                                     # a05: 0x834. The .bss starts at 0x20000868 and ends at the stack top 0x2000FED0

# ---- where patch code and constants may live: (region name, its output section, from, to) ----
# The font, glyph and wave-table regions hold the same bytes as in a05, 0x1FC (the two CJK fonts) or 0x304 (the rest)
# higher. That they are unused is a05's analysis carried over, with these checks on A08: the literals that reach the
# glyph and Bessel tables are the same ones and the only words with those values (GLYPH_LITERALS, BESSEL_LITERALS),
# the text routines pair instruction for instruction, the 2-byte character list is the same 227 bytes, and the
# multimeter's unit table (a05 0x08047690, here 0x0804783C) is the same 256 bytes (font 5 draws only those units).
REGIONS = [
    ("FLASH", ".text", 0x0804A694, 0x0804D99C),      # the 18x18 CJK font
    ("FLASH2", ".text2", 0x0804E600, 0x08050D5C),    # unused 12x12 CJK glyphs
    ("FLASH3", ".text3", 0x08062AD4, 0x080642AC),    # unused 2-byte UTF-8 glyphs 2..112 of font 3
    ("FLASH4", ".text4", 0x080651F8, 0x0806EE38),    # generator Bessel J / Y tables
    # The string pool is laid out differently here (POOL_FREE below). DERIVED, a05's rules applied to A08's free pieces:
    ("FLASH5", ".text5", 0x08077B94, 0x0807AC7C),    # string pool: its largest free piece, from the first multiple of 4
    ("FLASH6", ".text6", 0x0807AC80, 0x0807B884),    # ... the first CJK code-point list behind its first 4 bytes, and the free piece behind it
    ("FLASH7", ".text7", 0x0807C144, 0x0807C7D4),    # ... the other CJK code-point list (1,294 bytes here, at the end of the pool) and the free piece behind it
    ("FLASH8", ".text8", 0x0807BD4C, 0x0807BF18),    # ... and what the moved English strings leave of their last piece
    ("FLASH9", ".text9", 0x08064F20, 0x08064F78),    # the 14-px 2-byte glyphs behind the SCPI table: 88 bytes (a05: 200)
    ("FLASH10", ".text10", 0x0807CB88, SLOT_END),    # the end of the slot, behind the stock image: 1,144 bytes (a05: 2,116)
    ("FLASH11", ".text11", 0x08056348, 0x08059F64),  # font 5 glyphs '!'..'@'
    ("FLASH12", ".text12", 0x0805A148, 0x0805A6E8),  # font 5 glyphs 'B'..'D'
    ("FLASH13", ".text13", 0x0805AAB0, 0x0805AC8C),  # font 5 glyphs 'G'
    ("FLASH14", ".text14", 0x0805AE70, 0x0805B5F0),  # font 5 glyphs 'I'..'L'
    ("FLASH15", ".text15", 0x0805B7D4, 0x0805C6DC),  # font 5 glyphs 'N'..'U'
    ("FLASH16", ".text16", 0x0805C8C0, 0x0805EE50),  # font 5 glyphs 'W'..'j'
    ("FLASH17", ".text17", 0x0805F034, 0x0805F210),  # font 5 glyphs 'l'
    ("FLASH18", ".text18", 0x0805F5D8, 0x0805F7B4),  # font 5 glyphs 'o'
    ("FLASH19", ".text19", 0x0805F998, 0x08060118),  # font 5 glyphs 'q'..'t'
    ("FLASH20", ".text20", 0x080602FC, 0x08060A80),  # font 5 glyphs 'v'..'y'
    ("FLASH21", ".text21", 0x08060C64, 0x080615C4),  # font 5 glyphs '{'..0x7F
]
TAIL = "FLASH10"
# Above the stock stack (initial stack pointer 0x2000FED0 = vector 0 = the end of the .bss): 304 bytes, a05 has 536.
# No word of the code names an address in it and the emulated run never touched it.
RAM = ("RAM", ".bss", 0x2000FED0, 0x20010000)
# Where the stock firmware builds its SCPI tree: node array 0x20000DA0 (131 records of 16), link array 0x200015D0
# (131 records of 8; records 1..128 used). From the tree's first byte to the end of the last link the builder writes:
# 3,128 bytes (a05: 3,016). The 16 bytes behind it are the two link records no node uses (a05: one, 8 bytes);
# the next address the stock code uses is 0x200019E8.
RAM2 = ("RAM2", ".bss2", 0x20000DA0, 0x200019D8)
SCPI_SPARE = (0x200019D8, 0x200019E8)

# every literal that reaches the Bessel tables (the same two routines as in a05), and the only words with these values
BESSEL_LITERALS = [(0x0800F538, 0x080651F8), (0x08031E2C, 0x080651F8),
                   (0x0800F53C, 0x0806A018), (0x08031E34, 0x0806A018)]
AMPALT_TABLE = 0x0806EE38
GLYPH_LITERALS = [(0x080347C8, 0x08062A66), (0x08034BF0, 0x08062A66), (0x080352E8, 0x08062A66),
                  (0x080347CC, 0x080642AD), (0x08034BF8, 0x080642AD), (0x08034F74, 0x080642AD),
                  (0x080352EC, 0x080642AD)]
# ---- strings ---------------------------------------------------------------------------------------
# 190 strings per language (a05: 188): numbers 0..181 are a05's, 182 and 183 are new ("Build-in file,cannot be
# deleted.", "Connect to PC via USB cable and then replace"), a05's 182..187 are 184..189.
STR_TABLES, LANG_WORDS, ENGLISH = 0x08048C2C, 190, 1
POOL_LO, POOL_HI = 0x08077110, 0x0807C8B0            # the string pool (to the Keil region table)
# found from the image and its initialised data by pool_plan()'s own search (a08_pool.py; a08_check_table.py runs
# tools/build_patch.py pool_plan() itself on this table)
POOL_FREE = [(0x08077A7F, 0x08077B90), (0x08077B92, 0x0807AC7C), (0x0807AF53, 0x0807B884),
             (0x0807B887, 0x0807BF18), (0x0807BFFB, 0x0807C140), (0x0807C64E, 0x0807C7D4)]
ENGLISH_MOVED = (156, 1814)                          # strings, bytes
# DERIVED (a layout, by a05's rule: small pieces from their first multiple of 4; the strings, longest first, each
# into the first area with room, fill them to the byte): the 273-byte piece, the 325-byte piece, and the first
# 1,218 bytes of the 1,681-byte piece (FLASH8 is the rest of it).
STRING_AREAS = [(0x08077A80, 0x08077B90), (0x0807BFFC, 0x0807C140), (0x0807B888, 0x0807BD4A)]
# The code-point lists of the 3-byte characters: (address, bytes with the end mark, the word of the initialised data
# that points at it). The first is a05's list byte for byte; the second has 11 more code points and lies at the end
# of the pool.
CJK_LISTS = [(0x0807AC7C, 727, 0x2000054C), (0x0807C140, 1294, 0x20000548)]
# ... and the two lists that stay: the 2-byte characters (the same 227 bytes as in a05) and its one-entry twin
KEPT_LISTS = [(0x0807BF18, 227, 0x20000540), (0x0807B884, 3, 0x20000544)]
LIST_LITERALS = [(0x080300E4, 0x2000054C), (0x080300E8, 0x20000548), (0x080300EC, 0x20000540)]
# ---- the 14-px table of 2-byte UTF-8 glyphs: the same 3,277 bytes as in a05, 0x304 higher ----
GLYPH14 = (0x080642AD, 113, 29)
# DERIVED: from the first multiple of 4 inside entry 2, as a05; as long as RAM2 (3,128 bytes). 88 bytes stay behind it.
SCPI_TABLE = (0x080642E8, 0x08064F20)
SCPI_TABLE_SPARE = 0x08064F78                        # (the glyph table ends at 0x08064F7A; the USB descriptors follow at 0x08064F7C)
# the builder's call in the start-up wrapper (before, after), and the two literals through which the dispatcher
# and the child lookup reach the tree
SCPI_NOP = (0x0801E71A, bytes.fromhex("fff7b5f9"), bytes.fromhex("00bf00bf"))     # bl 0x0801DA88 -> nop; nop
SCPI_LITERALS = [0x08019F20, 0x08012F70]

BL_SITE = 0x08018700
MAIN_SITE, SETTLE_FN = 0x0803D71A, 0x080160EC
KEY_SITE, KEY_FN = 0x080205E6, 0x0803E6CC            # key_task: bl scope_key_handler
DMM_KEY_SITE, DMM_KEY_FN = 0x080205EE, 0x08035F18    # key_task: bl the multimeter's key handler
# set_pixel: the same 60 bytes as in a05 (so the same body, the same SHA-256). In the emulated run it and the three
# scratch users a05 has (the .bss clear, the flash CRC, the settings load) were the only code that wrote the framebuffer.
PIXEL_SITE = 0x08033A78
PIXEL_OLD = bytes.fromhex("30b50446")
PIXEL_BODY_LEN = 56
PIXEL_BODY_SHA256 = "3f5d235b7dd307ed04b83277ded63cb84232b5af8de7007a203bd8f98bc98636"
# the display task's call of the scope renderer and of the multimeter renderer; the task's tail is a05's instruction
# for instruction (only the call targets differ: a new CRC)
RENDER_SITE, RENDER_FN = 0x080186CC, 0x0803EDFC
DMM_SITE, DMM_FN = 0x080186F0, 0x0803E0A0
TASK_TAIL = (0x080186BE, 0x08018708, 0xF9AD89A4)     # (from, to, crc32 with the bl at RENDER_SITE and BL_SITE zeroed)
STRIP_SITES = [
    (0x0802ECF8, bytes.fromhex("a22c0020")),      # get_buffer's literal: the framebuffer is 0x20002CA2
    (0x08018654, bytes.fromhex("70b5")),          # display task: push {r4,r5,r6,lr}
    (0x0803EDFC, bytes.fromhex("10b50446")),      # scope-mode renderer entry (the renderer itself has new code: a08_table.md)
    (0x0803994C, bytes.fromhex("4af6aa20")),      # watchdog kick: movw r0,#0xAAAA
]
# The wave file's export: the caller's one call of the export routine (the call's 4 bytes are a05's)
CSV_SITE, CSV_FN = 0x080244C2, 0x08023E58
# Flash CRC routine: a05's instructions, 0x258 higher. (address, old, new); the new values are a05's: they follow
# from the slot's and the configuration flash's sizes, which are the board's
CRC_BYTES = [
    (0x08030112, 0x84, 0x44),     # add.w r0,r4,r4,lsl #2 -> lsl #1
    (0x0803011E, 0x20, 0xC0),     # add.w r1,r5,#0x2800 -> #0x1800
    (0x0803012A, 0x20, 0xC0),     # mov.w r1,#0x2800 -> #0x1800
    (0x08030136, 0x2D, 0x4B),     # cmp r4,#45 -> #75
    (0x08030140, 0x84, 0x44),     # add.w r0,r4,r4,lsl #2 -> lsl #1
    (0x0803014A, 0x20, 0xC0),     # mov.w r2,#0x2800 -> #0x1800
    (0x08030158, 0x20, 0xC0),     # mov.w r1,#0x2800 -> #0x1800
    (0x08030164, 0x96, 0xFA),     # cmp r4,#150 -> #250
]
CRC_FN = (0x080300FC, 0x08030166, 0xA0B80D3A)        # (from, to, crc32 of the stock bytes)
# USB packet splitter: `cmp r0,#0x23; bne next` (the same 4 bytes as in a05)
HASH_SITE, HASH_OLD, HASH_NEW = 0x0801D966, bytes.fromhex("232817d1"), bytes.fromhex("232817e0")
# Factory defaults (the routine at 0x08038CEC): a05's instructions with the settings offsets 4 lower:
#   movs r1,#3; ldr r0,=settings; strb r1,[r0,#0x15D]      (backlight time: Unlimited)
#   movs r1,#1; strb r1,[r0,#0x15E]; strb r1,[r0,#0x160]   (menu time; shut-off: 30 min)
AUTO_OFF_SITE = 0x08038D18
AUTO_OFF_BEFORE = bytes.fromhex("0321" "1548" "80f85d11")      # the three instructions in front of it
AUTO_OFF_OLD = bytes.fromhex("0121" "80f85e11" "80f86011")
AUTO_OFF_NEW = bytes.fromhex("80f86011" "0121" "80f85e11")     # DERIVED: a05's reordering with A08's two store instructions
# Start-up (0x0803F4C0): the chord test, the settings load, the read of the "upgraded" word and the branch to the
# reset are a05's instructions in a05's order:
#   0x0803F4E6  ldr r0,=0x200000C8; ldr r0,[r0]; movw r1,#0x359; cmp r0,r1; beq reset
#   0x0803F4F2  bl 0x08040400; cbz r0, reset
#   0x0803F4F8  ldr r0,=0x20001AA0; ldr r0,[r0,#4]          <- these 4 bytes
#   0x0803F4FC  cbnz r0, reset
#   0x0803F4FE  the normal start, 10 calls (a05's ten, the 8th now 5th); b 0x0803F560
#   0x0803F528  reset: upgraded = 0; bl 0x08040A24; bl 0x08038CEC; ...
# What differs around it (a08_table.md): the FPGA write a05 has in front of the chord test is gone, and both paths
# now run into new code at 0x0803F560 (a factory-block byte, a new routine 0x0801C8DC, FPGA register writes, a
# 500 ms delay). The routines, each from its entry to the next routine (crc32 of the A08 bytes; the settings load
# takes 0x864 bytes where a05 takes 0x868, the factory reset has the offsets above):
KEEP_SITE = 0x0803F4F8
KEEP_OLD = bytes.fromhex("5f484068")
KEEP_STOCK = [(0x0803F4C0, 0x0803F680, 0x698031D9, "start-up FUN_0803F4C0"),
              (0x08040400, 0x08040458, 0xE17F442C, "settings load FUN_08040400"),
              (0x08040458, 0x08040470, 0x0EB0AA18, "parameter page to RAM FUN_08040458"),
              (0x08040A24, 0x08040A48, 0xC4F130FB, "parameter page save FUN_08040A24"),
              (0x0801C7D4, 0x0801C85C, 0x8A5BE53D, "SPI1 set-up FUN_0801C7D4"),
              (0x08038CEC, 0x08038D70, 0x269529AA, "factory reset FUN_08038CEC")]

# (address, expected original word, new symbol). The three tables have a05's 33 words each (every other word holds
# the mapped routine but one enter handler, [13], which is another routine here); menu 6 of page 0 is empty.
TABLE_PATCHES = [
    (0x08048BB8, 0x0801CF31, "save_menu_enter"),    # enter  [page 0][menu 4]
    (0x08048220, 0x0801CE91, "save_menu_label"),    # labels [page 0][menu 4]
    (0x08048B34, 0x0801CC39, "save_menu_key"),      # keys   [page 0][menu 4]
    (0x08048BC0, 0x00000000, "decode_menu_enter"),  # enter  [page 0][menu 6]
    (0x08048228, 0x00000000, "decode_menu_label"),  # labels [page 0][menu 6]
    (0x08048B3C, 0x00000000, "decode_menu_key"),    # keys   [page 0][menu 6]
]
# SCPI tree builder (0x0801DA88): the four nodes are still setter-only root nodes, each name occurs once.
# (old name, movs addr, mov addr, literal addr, original setter, new handler, name addr, new name)
SCPI_PATCHES = [
    (b"SECurity", 0x0801E230, 0x0801E236, 0x0801E4AC, 0x0801C5AD, "scpi_decode", 0x0801E4B0, b"DECode"),
    (b"VIDEO",    0x0801E2EC, 0x0801E2F2, 0x0801E590, 0x08040FE1, "scpi_snap",   0x0801E594, b"SNAP"),
    (b"VOLFULL",  0x0801E2F8, 0x0801E2FE, 0x0801E59C, 0x080410A5, "scpi_memory", 0x0801E5A0, b"MEMory"),
    (b"SERial",   0x0801E1F2, 0x0801E1F8, 0x0801E464, 0x0801C61D, "scpi_noop",   0x0801E468, b"SERial"),
]
# FPGA write helpers: (address, original first 4 bytes, replacement target); the helpers are a05's bytes
HELPER_PATCHES = [
    (0x080156BE, bytes.fromhex("10b54204"), "trace_w16"),   # push {r4,lr}; lsls r2,r0,#17
    (0x080156CA, bytes.fromhex("10b54204"), "trace_w32"),   # push {r4,lr}; lsls r2,r0,#17
    (0x080156E8, bytes.fromhex("30b54104"), "trace_w48"),   # push {r4,r5,lr}; lsls r1,r0,#17
    (0x08015710, bytes.fromhex("42044ff0"), "trace_w16"),   # lsls r2,r0,#17; mov.w r3,#0x60000000
]

# ---- further facts of the stock image that the build's functions rely on --------------------------
DATA_BASE = 0x20000000
ABOUT_LINES = [(161, 0x20002AB6), (162, 0x20002AE8), (163, 0x20002B1A), (164, 0x20002B4C)]
STR_LANGS = 8
FLUSH_FN = 0x0803CE4C                                # what the display task's bl at BL_SITE calls
FAR_REGION = "FLASH4"
SCPI_TABLE_REGION = "FLASH9"                         # exactly SCPI_TABLE[1]..SCPI_TABLE_SPARE
SCPI_MAX_NODES = 131                                 # the builder's clear loop: `cmp r4,#0x83` (a05: 126); add_node refuses from 0x81 on


# ---- the SCPI tree: what experiments/ram/scpi_table/scpi_emu.py relies on --------------------------
# 129 nodes with the root (a05: 125); gone :DOWNload (3 nodes) and :PRACTISE:ADCTest, new :OWON (5 nodes),
# :PRACTISE:COMPensate, :PRACTISE:INTerference, :Test (port_scpi_tree.py's emulation, not repeated here).
class SCPI_EMU:
    MAIN = 0x0803D688
    MAIN_CALLS_WRAPPER = 0x0803D69E         # bl 0x0801E718
    MAIN_AFTER_WRAPPER = 0x0803D6A2
    WRAPPER = 0x0801E718                    # push {r4,lr}; bl builder; pop {r4,pc}
    WRAPPER_BL = 0x0801E71A
    WRAPPER_RET = 0x0801E71E
    BUILDER = 0x0801DA88                    # builds the tree
    ADD_NODE = 0x0802860C                   # add_node(parent, name, setter, query) -> node index
    CMD_LOOP = 0x0801C420                   # main-loop task: runs every ready command slot
    QUEUE = 0x08015470                      # queue_command(text, source)
    DISPATCH = 0x08019EA4                   # tree walk + handler call
    LOOKUP = 0x08012F10                     # find a child by name
    CALL_QUERY = 0x08019EEA                 # blx r0   (query handler)
    CALL_SET = 0x08019F06                   # blx r1   (setter)
    LIT_DISPATCH = 0x08019F20               # literal: node array base, dispatcher
    LIT_LOOKUP = 0x08012F70                 # literal: node array base, child lookup
    LIT_BUILDER = 0x0801DE80                # literal: node array base, builder's clear loop
    LIT_ADD_NODES = 0x080286F8              # literal: node array base, add_node
    LIT_ADD_NNODES = 0x080286FC             # literal: address of the node counter (0x2000009C, as a05)
    LIT_ADD_NLINKS = 0x08028700             # literal: address of the link counter (0x200000A0, as a05)
    LIT_ADD_LINKS = 0x08028704              # literal: link array base (0x200015D0), add_node
    NODE_SIZE, LINK_SIZE = 16, 8
    PARSER_STATE = 0x20000868               # command slots, parser state, reply buffer, error FIFO (the first object of the .bss)
    REPLY_BUF = 0x20000B4C
    ARG_BUF = REPLY_BUF - 0x37
    # handlers reached without the tree; a dispatch run stops at their entry too
    OTHER_HANDLERS = {
        0x0801E76C: "INTernal",             # hidden :INTernal:* handler
        0x0801D9CC: "star",                 # *IDN / *RST / *ODN dispatcher
        0x0801E9EC: "send_reply",           # reply transmit (USB / USART)
        0x08039608: "after_set",            # menu redraw request after an accepted setter
    }
    # (address, expected bytes): the instructions the harness and the patch rely on
    CODE_SITES = [
        (WRAPPER, bytes.fromhex("10b5"), "wrapper: push {r4,lr}"),
        (WRAPPER_RET, bytes.fromhex("10bd"), "wrapper: pop {r4,pc}"),
        (BUILDER, bytes.fromhex("2de9f047"), "builder: push {r4-r10,lr}"),
        (ADD_NODE, bytes.fromhex("2de9f041"), "add_node: push {r4-r8,lr}"),
        (DISPATCH, bytes.fromhex("70b50024"), "dispatcher entry"),
        (CALL_QUERY - 2, bytes.fromhex("48688047"), "dispatcher: ldr r0,[r1,#4]; blx r0"),
        (CALL_SET - 6, bytes.fromhex("81680948373888 47".replace(" ", "")), "dispatcher: ldr r1,[r0,#8]; ...; blx r1"),
        (LOOKUP, bytes.fromhex("70b50546"), "child lookup entry"),
        (CMD_LOOP, bytes.fromhex("10b50024"), "command loop entry"),
        (MAIN_CALLS_WRAPPER, None, "main: bl wrapper"),
    ]


# ---- ... and what the rework itself relies on (ram_scpi.py; static_scan.py's own report) ----------
class SCPI_REWORK:
    # functions the rework relies on, byte-exact: (start, end, first 16 hex digits of the sha256 of the stock bytes).
    # Each is a05's instruction for instruction; add_node differs in one number (`cmp r4,#0x81` for `#0x7C`).
    FUNCTIONS = {
        "dispatcher FUN_08019EA4": (0x08019EA4, 0x08019F20,
                                    "c7cc1ead644e127f"),
        "child lookup FUN_08012F10": (0x08012F10, 0x08012F68,
                                      "617589af67500218"),
        "add_node FUN_0802860C": (0x0802860C, 0x080286F8,
                                  "bd44c924354d53c1"),
        "command loop FUN_0801C420": (0x0801C420, 0x0801C48E,
                                      "44631fa5c364da0c"),
    }
    ADD_NODE_FN = "add_node FUN_0802860C"           # the key of add_node in FUNCTIONS
    BUILDER_END = 0x0801E69C                        # builder code + its literal pools (names) end here
    MAIN_END = SCPI_EMU.MAIN + 0xB8                 # main, as far as the table must stay clear of it (main is a05's code)
    # every ldr that loads the node array base, per function: (instruction address, literal address)
    LITERAL_LOADS = [(0x08019EAA, SCPI_EMU.LIT_DISPATCH), (0x08019EE2, SCPI_EMU.LIT_DISPATCH),
                     (0x08019EFA, SCPI_EMU.LIT_DISPATCH), (0x08012F4E, SCPI_EMU.LIT_LOOKUP)]
    DISPATCH_CALLER = 0x0801D8AC                    # the one bl of the dispatcher, and of the child lookup
    LOOKUP_CALLER = 0x08019EC0
    # static_scan.py's report (not the build). CODE_END: DERIVED, a05's 0x08047600 lies in the constant tables that
    # moved by 0x1AC as one block (the word there points at the same string, "end"). PATCH_CODE: DERIVED, the A08
    # places of a05's four regions (no patch has been installed on this program).
    CODE_END = 0x080477AC
    PATCH_CODE = [(0x0804A694, 0x0804D99C), (0x0804E600, 0x08050D5C), (0x08062AD4, 0x080642AC), (0x080651F8, 0x0806EE38)]
    DISPATCH_SPAN = (0x08019EA4, 0x08019F2C)
    LOOKUP_SPAN = (0x08012F10, 0x08012F74)


# ---- for the patch's sources (tools/build_patch.py write_target_header, tools/target_check.py) ----------------------
# Every stock address fw/*.h and fw/*.c name, a05 -> a08, as verified in analysis/firmware_compare/a08_table.md
# (per entry there: static = paired code references that agree, dynamic = the emulated run, hand = read).
# A routine that keeps its address has it on both sides. None would mean UNVERIFIED; there is none.
FW_ROUTINES = {
    0x0800D01C: 0x0800D01C, 0x0800D100: 0x0800D100, 0x0800D20A: 0x0800D20A, 0x0800D36A: 0x0800D36A,
    0x0800D3F0: 0x0800D3F0, 0x0800EA4C: 0x0800EA4C, 0x0800EB0C: 0x0800EB0C, 0x0800FF30: 0x0800FEF4,
    0x0800FFD8: 0x0800FF9C, 0x08010628: 0x080105EC, 0x0801067C: 0x0801066C, 0x080106B0: 0x080106A0,
    0x080126F0: 0x080126CC, 0x080128A0: 0x0801287C, 0x08012B38: 0x08012B14, 0x08013DF0: 0x08013DE0,
    0x08013E64: 0x08013E54, 0x08013FA8: 0x08013F98, 0x0801425C: 0x0801424C, 0x0801506C: 0x0801505C,
    0x0801509C: 0x0801508C, 0x080155EA: 0x0801568E, 0x0801561A: 0x080156BE, 0x08015626: 0x080156CA,
    0x08015C14: 0x08015CB8, 0x08015C94: 0x08015D38, 0x08016048: 0x080160EC, 0x080167C0: 0x08016864,
    0x08016D8C: 0x08016E30, 0x0801858C: 0x08018654, 0x08019EA4: 0x08019DC8, 0x0801AFE4: 0x0801AF08,
    0x0801BB10: 0x0801BA80, 0x0801C048: 0x0801BFB8, 0x0801C800: 0x0801C774, 0x0801C96A: 0x0801CC38,
    0x0801CBC0: 0x0801CE90, 0x0801CC60: 0x0801CF30, 0x0801E6A4: 0x0801E9EC, 0x0801E6EC: 0x0801EA34,
    0x08020610: 0x08020788, 0x08021468: 0x080215E0, 0x080214B0: 0x08021628, 0x08021E70: 0x08021FE8,
    0x08021F08: 0x08022080, 0x0802392C: 0x08023AB0, 0x08023B18: 0x08023C9C, 0x08023CD4: 0x08023E58,
    0x080242C4: 0x08024448, 0x080247B4: 0x0802494C, 0x08024A94: 0x08024C2C, 0x08027C68: 0x08027E00,
    0x0802EB2C: 0x0802ECD8, 0x0802ECEC: 0x0802EEB8, 0x0802ED74: 0x0802EF5C, 0x0802ED9C: 0x0802EF84,
    0x0802F1F8: 0x0802F3D4, 0x0802F6D4: 0x0802F8B0, 0x0802FCEC: 0x0802FF44, 0x0802FCFC: 0x0802FF54,
    0x08030420: 0x08030678, 0x080304D0: 0x08030728, 0x080329F0: 0x08032CF4, 0x08033B40: 0x08033E44,
    0x08033B60: 0x08033E64, 0x080340C4: 0x080343C8, 0x08034B54: 0x08034E58, 0x08035B7C: 0x08035F18,
    0x08037594: 0x080379C4, 0x08037800: 0x08037C30, 0x08037820: 0x08037C50, 0x080381FC: 0x0803862C,
    0x08038542: 0x08038972, 0x08038698: 0x08038AC8, 0x080391BC: 0x08039608, 0x080391D8: 0x08039624,
    0x080391F8: 0x0803964C, 0x08039238: 0x0803968C, 0x080392BC: 0x08039710, 0x080392EC: 0x08039744,
    0x08039350: 0x080397A8, 0x080394CC: 0x0803994C, 0x08039674: 0x08039AF4, 0x08039B34: 0x08039FBC,
    0x0803A39C: 0x0803A824, 0x0803B218: 0x0803B6BC, 0x0803B264: 0x0803B708, 0x0803B318: 0x0803B7BC,
    0x0803B474: 0x0803B918, 0x0803C3B0: 0x0803C5A0, 0x0803CC5C: 0x0803CE4C, 0x0803DABC: 0x0803DCC0,
    0x0803E3F4: 0x0803E5EC, 0x0803E4B0: 0x0803E6B0, 0x0803E4C4: 0x0803E6CC, 0x0803EB9C: 0x0803EDFC,
    0x0803FE94: 0x0804015C, 0x0804046C: 0x08040734, 0x0804048C: 0x08040754, 0x0804049C: 0x08040764,
    0x080404D4: 0x0804079C, 0x080407A8: 0x08040A70, 0x080409C4: 0x08040C8C, 0x080412D0: 0x080416DC,
    0x080412F4: 0x0804170C, 0x08041318: 0x08041730, 0x080421DC: 0x08042644, 0x080424BC: 0x0804294C,
    0x08042C5C: 0x08043100, 0x08042E9C: 0x08043340, 0x08042EB0: 0x08043354, 0x0804312C: 0x080435D0,
    0x08043146: 0x080435EA, 0x080437DC: 0x08043C80, 0x08044A8C: 0x08044B70, 0x08047194: 0x08047314,
    0x080473F8: 0x08047588, 0x08047480: 0x08047618,
}
FW_RAM = {
    0x20000014: 0x20000014, 0x20000084: 0x20000084, 0x2000008C: 0x2000008C, 0x200000C8: 0x200000C8,
    0x20000120: 0x20000118, 0x20000130: 0x20000128, 0x20000140: 0x20000138, 0x2000015C: 0x20000154,
    0x20000160: 0x20000158, 0x200001CA: 0x200001D2, 0x200001D0: 0x200001D8, 0x200001D8: 0x200001E0,
    0x2000024C: 0x20000254, 0x20000250: 0x20000258, 0x200002F4: 0x20000304, 0x200002F5: 0x20000305,
    0x200002F6: 0x20000306, 0x200002F7: 0x20000307, 0x200002F8: 0x20000308, 0x20000398: 0x200003A8,
    0x200003A0: 0x200003B0, 0x200003A8: 0x200003B8, 0x200003C1: 0x200003D1, 0x200003C8: 0x200003D8,
    0x200003C9: 0x200003D9, 0x20000494: 0x200004A8, 0x20000498: 0x200004AC, 0x200004C8: 0x200004DC,
    0x200004F2: 0x20000506, 0x200004F8: 0x2000050C, 0x20000500: 0x20000514, 0x20000501: 0x20000515,
    0x2000050A: 0x2000051E, 0x2000051F: 0x20000533, 0x20000540: 0x20000558, 0x20000541: 0x20000559,
    0x2000061C: 0x20000634, 0x20000858: 0x2000088C, 0x20000AE1: 0x20000B15, 0x20000B14: 0x20000B48,
    0x20000C31: 0x20000C65, 0x20001934: 0x200019D8, 0x20001944: 0x200019F0, 0x20001964: 0x20001A10,
    0x20001965: 0x20001A11, 0x20001970: 0x20001A1C, 0x20001980: 0x20001A2C, 0x200019E8: 0x20001AA0,
    0x200019EC: 0x20001AA4, 0x20001B48: 0x20001C00, 0x20001BE0: 0x20001C98, 0x20001BE8: 0x20001CA0,
    0x20001C60: 0x20001D18, 0x20001C70: 0x20001D28, 0x20001C74: 0x20001D2C, 0x20001C78: 0x20001D30,
    0x20001C7C: 0x20001D34, 0x20001C80: 0x20001D38, 0x20001C88: 0x20001D40, 0x20001C98: 0x20001D50,
    0x20001C99: 0x20001D51, 0x20001CD0: 0x20001D88, 0x20001CD1: 0x20001D89, 0x20001CD2: 0x20001D8A,
    0x20001CD3: 0x20001D8B, 0x20001D08: 0x20001DC0, 0x20001D09: 0x20001DC1, 0x20001D10: 0x20001DC8,
    0x20001D20: 0x20001DD8, 0x20001D30: 0x20001DE8, 0x20001D34: 0x20001DEC, 0x20001D38: 0x20001DF0,
    0x20001D50: 0x20001E08, 0x20001D51: 0x20001E09, 0x20001D54: 0x20001E0C, 0x20001D58: 0x20001E10,
    0x20001DBC: 0x20001E70, 0x20001DC0: 0x20001E74, 0x20001DC1: 0x20001E75, 0x20001DC2: 0x20001E76,
    0x20001DC4: 0x20001E78, 0x20001DC5: 0x20001E79, 0x20001DC8: 0x20001E7C, 0x20001DC9: 0x20001E7D,
    0x20001E4C: 0x20001EFC, 0x20001E4D: 0x20001EFD, 0x20001E4E: 0x20001EFE, 0x20001E4F: 0x20001EFF,
    0x20001E50: 0x20001F00, 0x20001E78: 0x20001F28, 0x20001E8C: 0x20001F3C, 0x20001EA0: 0x20001F50,
    0x20001EC8: 0x20001F78, 0x20001EC9: 0x20001F79, 0x20001ECA: 0x20001F7A, 0x20001F97: 0x20002047,
    0x20002510: 0x200025C8, 0x20002520: 0x200025D8, 0x20002540: 0x200025F8, 0x20002618: 0x200026D0,
    0x20002678: 0x20002730, 0x20002684: 0x2000273C, 0x2000272E: 0x200027E6, 0x20002782: 0x20002846,
    0x2000278E: 0x20002852, 0x2000279A: 0x2000285E, 0x200027A4: 0x20002868, 0x200027A6: 0x2000286A,
    0x200027A7: 0x2000286B, 0x20002910: 0x200029E0, 0x20002914: 0x200029E4, 0x20002924: 0x200029F4,
    0x20002ABE: 0x20002B8E, 0x20002AC8: 0x20002B98, 0x20002BD2: 0x20002CA2, 0x20005154: 0x20005224,
    0x2000C76C: 0x2000C83C, 0x2000D80C: 0x2000D8DC, 0x2000D830: 0x2000D900, 0x2000E854: 0x2000E924,
    0x2000E8D4: 0x2000E9A4, 0x2000F9CC: 0x2000FA9C,
}
FW_FLASH = {
    0x08000000: 0x08000000, 0x0801C860: 0x0801C7D4, 0x0802FEA4: 0x080300FC, 0x0803B695: 0x0803BB39,
    0x0803DEA9: 0x0803E0A1, 0x0803EB9D: 0x0803EDFD, 0x0804075C: 0x08040A24, 0x08047568: 0x08047714,
    0x08047B48: 0x08047CF4, 0x08047B50: 0x08047CFC, 0x08047EA0: 0x0804804C, 0x08047EFF: 0x080480B3,
    0x08048268: 0x08048424, 0x080483F8: 0x080485B4, 0x08048A70: 0x08048C2C, 0x08052122: 0x08052426,
    0x0807D800: 0x0807D800,
}
# Numbers in the sources that are not addresses (a08_table.md "Numbers that are not addresses"):
STRINGS = 190                    # per language; fw_api.h STR_RAW ("no string, use the text") is this count: 0xBE (a05 188 = 0xBC)
STRING_SHIFT = (182, 2)          # an a05 string number n >= 182 is n + 2 here; below 182 it is the same string
# popup numbers (the first argument of fw_popup, the popup id byte): a05 id -> a08 id
#   0x00..0x19 the same; 0x1A..0x1E are 0x1D..0x21; 0x1F..0x27 are 0x24..0x2C (value popups 0x20..0x24 -> 0x25..0x29).
#   New here: 0x1A, 0x1B, 0x1C (no text in the drawing routine's table), 0x22 (string 182), 0x23 (string 183).
#   a05's 0x1F -> 0x24 is by the routine's bounds only (`cmp r0,#0x1F` / `#0x24`): no stock call raises either.
POPUP_SHIFT = ((0x1A, 3), (0x1F, 5))
# label regions (r3 of fw_draw_label; the 12-byte records at a05 0x20002610 / a08 0x200026C8): regions 0..23 the
# same, a05 region r >= 24 is r + 1 (fw_api.h REGION_TITLE 0x1F -> 0x20, REGION_KEY(k) 0x21 + k -> 0x22 + k)
REGION_SHIFT = (24, 1)
# the settings structure (a05 0x20001C60, here 0x20001D18): fields below +0x158 keep their offsets; a05's four bytes
# +0x158..+0x15B are gone from it; +0x15C..+0x169 are 4 lower; from +0x170 on everything is 8 lower. A setup file's
# block (fw_api.h FW_SETTINGS_N) is 0x1E4 bytes (a05 0x1EC), its checksum at +0x1E0; the factory block's copy is at
# +0x1E8 and has 0x678 bytes (a05 0x674: one more word at its end, settings +0x85C); the whole structure has 0x864
# bytes with its checksum at +0x860 (a05 0x868 / +0x864).
SETTINGS_SETUP_N = 0x1E4
SETTINGS_N = 0x864
FACTORY_BLOCK_N = 0x678
# probe ratio tables (the indices in the channel records): voltage 1X, 10X, 20X, 100X, 1000X, 10000X (a05 has no
# 20X: its indices 2..4 are 3..5 here); current 1.0, 0.1, 0.05, 0.01 V/A (a05 has no 0.05: its index 2 is 3 here)
PROBE_V_RATIOS = 6
PROBE_A_RATIOS = 4

# Three more addresses fw/fw_api.h names that the verified table (a08_table.md) does not list. Found for the build
# of the patch (analysis/firmware_compare/a08_port.md): each is a literal word that occurs in A05 exactly at the
# places given, and the A08 value occurs exactly at the same places of the paired routines (same count, each
# place moved by its routine's shift: the drive routines +0xA4, the SCPI tree builder +0x2D0). The two version
# texts also follow from the factory block's copy (0x20001E50 -> 0x20001F00, +0x14 and +0x133).
FW_EXTRA = {
    0x2000C7DC: 0x2000C8AC,      # FW_FATFS, the one FATFS object: literals A05 0x08015558, 0x080155C8 / A08 0x080155FC, 0x0801566C
    0x20001E64: 0x20001F14,      # FW_ABOUT_VER, factory block + 0x14: literal A05 0x0801D7B0 / A08 0x0801DA80
    0x20001F83: 0x20002033,      # FW_ABOUT_VER (second text), factory block + 0x133: literal A05 0x0801D79C / A08 0x0801DA6C
}

# More numbers of this image that the patch's own code repeats (found for the port: analysis/firmware_compare/a08_port.md;
# scripts/a08_replica_check.py compares every A05 routine the sources mention with its A08 counterpart).
# The wave file's export (0x08023E58): a05's instructions, with "%d,%.4f" and "%.4f" where a05 has "%.2f" (the two
# format strings in its literal pool, 0x08024437 and 0x080242A3). fw/wave_csv.c writes the file itself while strips draw.
CSV_DECIMALS = 4
# The key task (0x08020534) runs the scan first and lets a remote key take its result's place, clears the remote byte
# after the handler (0x08020604), and returns from a waiting confirmation without clearing it (read: a08_table.md 8).
KEY_REMOTE_LATE = True
# `:PRACTISE:KEYSET n,m` stores m here (handler 0x0803F894: `strb` at 0x0803F8AE), and the arrow pacing routine
# 0x0803AA54 (a05 FUN_0803A5CC) returns this byte, signed, in place of its own step count while the remote key byte is
# not 0 (0x0803AA62..0x0803AA6E). The only two literals with this value in the image are those two routines'
# (0x0803AB10, 0x0803F8E0). a05 has no such byte.
KEY_REMOTE_STEPS = 0x200004A4
