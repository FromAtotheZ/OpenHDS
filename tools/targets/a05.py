"""Target a05: OWON's program "A05" = HDS2202S V2.5.1 (= V4.7.1 = V8.8.2 of the other models: the same application).

Every fact about THIS stock image that the build (tools/build_patch.py) and the SCPI rework
(experiments/ram/scpi_table: scpi_emu.py, ram_scpi.py, static_scan.py) rely on: where the image is and how it is
known, the flash and RAM regions the patch may use, every patch site with the stock bytes that must be there, the
stock routines known by their checksum, the layout of the string pool, the SCPI tree. Nothing here is about our
patch (flags, placement preferences, fill bytes: those are in tools/build_patch.py).

A second stock image is a second file like this one (tools/targets/__init__.py load() says which names it lacks).
Three kinds of value:
  addresses              sites, routines, tables, regions: found again in the other image
  what must be there     expected bytes, CRC-32 and SHA-256 values, counts: recomputed from the other image
  (derived by the build  branch encodings, the moved strings and their new places, the SCPI table itself: not here)
"""
NAME = "a05"
PROGRAM = "A05"
VERSION = "V2.5.1"                                   # as the build's messages name the stock application
MODEL = "HDS2202S"                                   # the build's full package is <MODEL>_decode.upp
# The stock inputs, from the project root. tools/setup_stock.py makes extracted/ from OWON's Scope.upp
# (tools/upp_tool.py unpack; sram_init.bin: tools/keil_rwdata.py). The package is repacked from the stock header
# and FPGA section with our application in place of the stock one.
STOCK_UPP = "Scope.upp"
STOCK_APP = "extracted/mcu_app.bin"
STOCK_DATA = "extracted/sram_init.bin"
STOCK_HEADER = "extracted/header.bin"
STOCK_FPGA = "extracted/fpga_bitstream.bin"

BASE = 0x0800C800
# The application slot. The bootloader erases 0x0800C800..0x0807CFFF (225 pages of 2 KB) for every
# install and programs as many bytes as the package's application section holds, 10 KB at a time,
# word by word (analysis/device/bootloader.md 3.3, upgrade_os_section); the parameter page follows at
# 0x0807D000. The firmware's own flash CRC (About) covers the whole slot, 0x70800 bytes, whatever the
# image's length. The stock image ends at 0x0807C7BC.
SLOT_END = 0x0807D000
STOCK_LEN = 458684
# The image and its initialised data (extracted/sram_init.bin: what the start-up code unpacks to
# 0x20000000) that every address in this file, in fw/fw_api.h and in the memory study was read from.
STOCK_SHA256 = "23f322cc4e8a143450fb2d9317530d2cc31cbee430ed073ee417b1fd859151c8"
DATA_SHA256 = "123d92eb83218fd00d0a5022613d4f0df89962ca216d430530bd29ae35e73c22"
DATA_LEN = 0x834

# ---- the regions, as fw/link.ld described them when it held the MEMORY block itself (the build now writes
# that block from REGIONS, RAM and RAM2 below: <build folder>/memory.ld and text_sections.ld) ----
#    Patch layout inside the V2.5.1 application slot (0x0800C800..0x0807CFFF).
#
#    FLASH: twenty-one regions of the stock image that the English-only build does not need (how each was
#           shown to be unused: analysis/NOTES.md and analysis/memory_reclaim.md section 6):
#             FLASH   the 18x18 CJK font (0x0804A496-0x0804D7A2); only reference: the glyph base literal
#                     at 0x080344CC, 3-byte UTF-8 only
#             FLASH2  the 12x12 CJK glyph table (0x0804E402-0x08050B61, 420 glyphs x 24 bytes), read
#                     only for 3-byte UTF-8 text in fonts other than 3
#             FLASH3  the font-3 table of 2-byte UTF-8 glyphs (0x08062762-0x08063FA9, 113 x 55 bytes)
#                     minus glyphs 0-1 (Omega and the fallback)
#             FLASH4  the generator's Bessel J and Bessel Y tables (2 x 10000 u16); tools/build_patch.py
#                     points the four literals that reach them at the AmpALT table instead
#           and from step 5 on:
#             FLASH5 .. FLASH8  the string pool 0x08076E10-0x0807C4EF: the strings of the seven other
#                     languages. tools/build_patch.py writes the English table into all eight string
#                     tables and moves the 154 English strings that only those tables point at into
#                     three small pieces of the pool (0x08077774, 0x0807C14C, 0x0807B9D8: not link
#                     regions). FLASH5 is the pool's largest free piece; FLASH6 and FLASH7 are what
#                     follows the first 4 bytes of the two CJK code-point lists (0x0807A8F8, 0x0807B390:
#                     those 4 bytes are written as zeros, the end mark the stock search FUN_0802FE04
#                     stops at); FLASH8 is the rest of the piece that holds the last moved strings
#             FLASH11 .. FLASH21  (2026-12-04) the glyphs of font 5 (60 x 60, 96 x 481 B at 0x08055E62) that no
#                     text can draw: the font draws only the stock multimeter's unit, one of 14 constant strings
#                     (analysis/glyphs_deepdive.md, checked against the unit table 0x08047690); kept as stock
#                     bytes: space A E F H M V k m n p u z (tools/check_package.py STOCK_KEPT). Drawn after all,
#                     a freed glyph is random dots in its place (set_pixel keeps it in the framebuffer).
#             FLASH10 the end of the slot behind the stock image (0x0807C7BC-0x0807CFFF). The package's
#                     application is therefore 0x70800 bytes, the whole slot, which is what the
#                     bootloader erases and what the firmware's own flash CRC covers. Filled last.
#             FLASH9  (2026-12-04) the last 200 bytes of 0x08063FE4-0x08064C73, the 14-px table of 2-byte
#                     UTF-8 glyphs minus glyphs 0-1 (FLASH9 of step 5a, then empty). Its first 3,016 bytes
#                     are the stock SCPI command tree as a prebuilt table (step 5b: tools/build_patch.py puts
#                     it there as its last step, experiments/ram/scpi_table), not a link region; FLASH9 is
#                     what is behind it, 0x08064BAC-0x08064C73.
#
#           Which code goes where is not written here. tools/build_patch.py compiles every C file with
#           one section per function, gives each input section (.text.<function>, .rodata, strings) a
#           region - the object's home region if it still fits there (the arrangement of the builds
#           before step 5: HOME in build_patch.py), else the region with the least room that still
#           takes it - and writes the lists the INCLUDE lines below read (fw/build/place_<region>.ld).
#           New code and constants need no placement: they go where there is room. A section that fits
#           nowhere, or that no list names, stops the build.
#
#    RAM:   two regions with different rules.
#           RAM   above the firmware's initial stack pointer 0x2000FDE8 up to the end of the 64 KB
#                 SRAM; the firmware never references it. NOT zeroed at a start and kept over a warm
#                 restart: code initialises it on first use (the state block S of decode_ui.c with its
#                 magic word, which must stay its first object). Full: 536 of 536 bytes.
#           RAM2  (step 5b) 0x20000D6C-0x20001933, 3,016 bytes: where the stock firmware built its SCPI
#                 command tree. The tree is a table in flash now and the stock builder is no longer
#                 called, so nothing of the stock firmware uses this block; it lies in the stock .bss,
#                 which the stock start-up code zeroes before main. So: ordinary zero-initialised
#                 static memory, new at every start (also after `:DECode REBOOT`): a variable here
#                 needs no set-up and no magic word, and nothing here survives a restart.
#                 A variable goes here by the word RAM2 in its definition (fw/ram2.h: `static RAM2
#                 uint32_t n;`; an initialiser other than zero is a compile error) - never by itself:
#                 the pattern of .bss below does not take what RAM2 marks, and RAM2 takes nothing else.
#                 The 8 bytes behind the region (0x20001934, the tree's last link record) are fw_api.h's
#                 FW_SCPI_SPARE, by address, as in step 5a.
#                 What may live here. The block lies behind the stock SCPI parser's buffers (the USART
#                 line buffer ends at 0x20000D6B). A stock overrun there damaged the command tree in
#                 the stock firmware: commands dead until the next start, the scope itself fine. With
#                 variables of ours here it would damage those instead. Keep the worst case what it
#                 was: nothing that the hooks of the start-up, the display or the keys read before a
#                 USB command has been used, and nothing that is saved (the settings, a file) and read
#                 back at the next start. tools/build_patch.py prints every function that uses RAM2.
#           The meter screen (meter.c) keeps its block elsewhere, by address and not through this
#           script: in the USB drive's sector buffer 0x2000E8D4 (fw_api.h FW_MSC_BUF), which is free
#           only while the scope is the command device.
# ---- where patch code and constants may live: (region name, its output section, from, to) ----
REGIONS = [
    ("FLASH", ".text", 0x0804A498, 0x0804D7A0),      # the 18x18 CJK font
    ("FLASH2", ".text2", 0x0804E404, 0x08050B60),    # unused 12x12 CJK glyphs
    ("FLASH3", ".text3", 0x080627D0, 0x08063FA8),    # unused 2-byte UTF-8 glyphs 2..112 of font 3
    ("FLASH4", ".text4", 0x08064EF4, 0x0806EB34),    # generator Bessel J / Y tables
    ("FLASH5", ".text5", 0x08077888, 0x0807A8F8),    # string pool: strings of the other languages
    ("FLASH6", ".text6", 0x0807A8FC, 0x0807B390),    # ... and the CJK code-point list of font 3 behind its first 4 bytes
    ("FLASH7", ".text7", 0x0807B394, 0x0807B9D4),    # ... and the other CJK code-point list
    ("FLASH8", ".text8", 0x0807BCC8, 0x0807C068),    # ... and what the moved English strings leave of their last piece
    ("FLASH9", ".text9", 0x08064BAC, 0x08064C74),    # the 14-px 2-byte glyphs behind the SCPI table (SCPI_TABLE: 2026-12-04)
    ("FLASH10", ".text10", 0x0807C7BC, SLOT_END),    # the end of the slot, behind the stock image
    # (2026-12-04) the glyphs of font 5 (60 px) that no text can draw: it draws only the stock multimeter's unit,
    # one of 14 constant strings (analysis/glyphs_deepdive.md); kept: space A E F H M V k m n p u z
    ("FLASH11", ".text11", 0x08056044, 0x08059C60),  # font 5 glyphs '!'..'@'
    ("FLASH12", ".text12", 0x08059E44, 0x0805A3E4),  # font 5 glyphs 'B'..'D'
    ("FLASH13", ".text13", 0x0805A7AC, 0x0805A988),  # font 5 glyphs 'G'
    ("FLASH14", ".text14", 0x0805AB6C, 0x0805B2EC),  # font 5 glyphs 'I'..'L'
    ("FLASH15", ".text15", 0x0805B4D0, 0x0805C3D8),  # font 5 glyphs 'N'..'U'
    ("FLASH16", ".text16", 0x0805C5BC, 0x0805EB4C),  # font 5 glyphs 'W'..'j'
    ("FLASH17", ".text17", 0x0805ED30, 0x0805EF0C),  # font 5 glyphs 'l'
    ("FLASH18", ".text18", 0x0805F2D4, 0x0805F4B0),  # font 5 glyphs 'o'
    ("FLASH19", ".text19", 0x0805F694, 0x0805FE14),  # font 5 glyphs 'q'..'t'
    ("FLASH20", ".text20", 0x0805FFF8, 0x0806077C),  # font 5 glyphs 'v'..'y'
    ("FLASH21", ".text21", 0x08060960, 0x080612C0),  # font 5 glyphs '{'..0x7F
]
TAIL = "FLASH10"                                      # filled last (new with step 5: nothing the scope needs to start)
RAM = ("RAM", ".bss", 0x2000FDE8, 0x20010000)        # above the stock stack: not zeroed, kept over a warm restart
# Where the stock firmware built its SCPI tree (step 8): zeroed by the stock start-up code at every
# start, then used by nothing of the stock firmware. From the tree's first byte to the end of what
# the builder wrote; the 8 bytes behind it (the link array's last record, 0x20001934) are fw_api.h's
# FW_SCPI_SPARE, as in step 5a.
RAM2 = ("RAM2", ".bss2", 0x20000D6C, 0x20001934)
SCPI_SPARE = (0x20001934, 0x2000193C)

# the 2-byte glyph table is reached only through these literals (its base 0x08062762 and the next
# table 0x08063FA9); if they moved, the firmware is not the one the layout was worked out on
# every literal that reaches the Bessel tables (table upload FUN_0800F15C, preview FUN_080312F8); they are
# pointed at the AmpALT table (32 KB, stays), so the two menu entries play / show that data instead
BESSEL_LITERALS = [(0x0800F574, 0x08064EF4), (0x08031B28, 0x08064EF4),
                   (0x0800F578, 0x08069D14), (0x08031B30, 0x08069D14)]
AMPALT_TABLE = 0x0806EB34
GLYPH_LITERALS = [(0x080344C4, 0x08062762), (0x080348EC, 0x08062762), (0x08034FE4, 0x08062762),
                  (0x080344C8, 0x08063FA9), (0x080348F4, 0x08063FA9), (0x08034C70, 0x08063FA9),
                  (0x08034FE8, 0x08063FA9)]
# ---- strings (analysis/memory_reclaim.md 6.1) ----------------------------------------------------
STR_TABLES, LANG_WORDS, ENGLISH = 0x08048A70, 188, 1
POOL_LO, POOL_HI = 0x08076E10, 0x0807C4F0            # the string pool
# What the pool has free once no string table points at another language: every piece of 200 bytes
# or more that no pointer of the image (outside the string tables) and no pointer of its initialised
# data reaches, if the English strings that only the tables point at are taken out. The build finds
# them again from the stock image and stops if they are not these.
POOL_FREE = [(0x08077773, 0x08077884), (0x08077886, 0x0807A8F8), (0x0807ABCF, 0x0807B390),
             (0x0807B87D, 0x0807B9D4), (0x0807B9D7, 0x0807C068), (0x0807C14B, 0x0807C414)]
ENGLISH_MOVED = (154, 1736)                          # strings, bytes
# The moved strings go here (three of the pieces, from their first address that is a multiple of 4:
# the padding behind the last string that stays is left alone), the longest first, each into the
# first area with room. They fill the three areas to the byte.
STRING_AREAS = [(0x08077774, 0x08077884), (0x0807C14C, 0x0807C414), (0x0807B9D8, 0x0807BCC8)]
# The code-point lists of the 3-byte characters: (address, bytes with the end mark, the word of the
# initialised data that points at it). FUN_0802FE04 (literals 0x0802FE8C / 90 / 94) searches them
# entry by entry, 3 bytes each, until an entry is zero, and nowhere is their length known otherwise:
# 4 zero bytes at the start end the search at once ("not found", which the text routines turn into
# glyph 0), and the rest of each list is a code region. Both pointers stay as they are.
CJK_LISTS = [(0x0807A8F8, 727, 0x20000534), (0x0807B390, 1261, 0x20000530)]
# ... and the two lists that stay: the 2-byte characters (entry 0 is the Omega) and its one-entry twin
KEPT_LISTS = [(0x0807C068, 227, 0x20000528), (0x0807B9D4, 3, 0x2000052C)]
LIST_LITERALS = [(0x0802FE8C, 0x20000534), (0x0802FE90, 0x20000530), (0x0802FE94, 0x20000528)]
# ---- the 14-px table of 2-byte UTF-8 glyphs (analysis/memory_reclaim.md 6.2): 113 entries of 29 bytes
# at 0x08063FA9, reached through the four literals above only, by the position of the character in
# the 2-byte list times the font's glyph size (29 bytes for fonts 0 and 1, which the table is made
# for). Entry 0 is the Omega, entry 1 its twin; entries 2..112 belong to characters that no string of
# the English build has. From the first multiple of 4 inside entry 2 on they hold the SCPI command
# tree (step 8); the 200 bytes behind it stay as they are, spare.
GLYPH14 = (0x08063FA9, 113, 29)
SCPI_TABLE = (0x08063FE4, 0x08064BAC)                # 3,016 bytes
SCPI_TABLE_SPARE = 0x08064C74                        # (the glyph table ends at 0x08064C76; the USB descriptors follow at 0x08064C78)
# the stock sites step 8 changes: the builder's call in the start-up wrapper FUN_0801E3D0 (before,
# after), and the two literals through which the dispatcher FUN_08019F80 and the child lookup
# FUN_08012F1C reach the tree (before: the tree's RAM address, after: the table's)
SCPI_NOP = (0x0801E3D2, bytes.fromhex("fff7f1f9"), bytes.fromhex("00bf00bf"))     # bl 0x0801D7B8 -> nop; nop
SCPI_LITERALS = [0x08019FFC, 0x08012F7C]

BL_SITE = 0x08018638
MAIN_SITE, SETTLE_FN = 0x0803D52A, 0x08016048
KEY_SITE, KEY_FN = 0x08020476, 0x0803E4C4            # key_task: bl scope_key_handler
DMM_KEY_SITE, DMM_KEY_FN = 0x0802047E, 0x08035B7C    # key_task: bl FUN_08035B7C (the multimeter's key handler)
# set_pixel(y, x, colour, buffer), the only stock routine that writes pixels. The whole function as it
# must be: push {r4,r5,lr}; mov r4,r0 (the 4 bytes the patch replaces), then the body, which sp_entry
# runs too. The body is not in this project's sources: the build cuts it out of the stock image into
# fw/build/stock_set_pixel.bin (known by its SHA-256) and fw/strip_pixel.S includes that file.
PIXEL_SITE = 0x08033774
PIXEL_OLD = bytes.fromhex("30b50446")
PIXEL_BODY_LEN = 56
PIXEL_BODY_SHA256 = "3f5d235b7dd307ed04b83277ded63cb84232b5af8de7007a203bd8f98bc98636"
# the display task's call of the scope renderer (r0 = framebuffer) and what render_hook relies on:
# from that call on the task reads neither r5 (before it is set again) nor r6, and its frame is
# push {r4,r5,r6,lr}. The bytes of the task from 0x080185F6 to its end, with the two hooked calls masked.
RENDER_SITE, RENDER_FN = 0x08018604, 0x0803EB9C
# ... and its call of the multimeter renderer (mode 2, r0 = framebuffer): dmm_hook (strip_pixel.S), which
# relies on the same two things of the task. The site is inside TASK_TAIL, whose bytes are checked as the stock ones.
DMM_SITE, DMM_FN = 0x08018628, 0x0803DEA8
TASK_TAIL = (0x080185F6, 0x08018640, 0x4EA427AA)     # (from, to, crc32 with the bl at 0x08018604 and 0x08018638 zeroed)
STRIP_SITES = [
    (0x0802EB4C, bytes.fromhex("d22b0020")),      # get_buffer's literal: the framebuffer is 0x20002BD2
    (0x0801858C, bytes.fromhex("70b5")),          # display task: push {r4,r5,r6,lr}
    (0x0803EB9C, bytes.fromhex("10b50446")),      # scope-mode renderer entry
    (0x080394CC, bytes.fromhex("4af6aa20")),      # watchdog kick: movw r0,#0xAAAA
]
# The wave file's export: FUN_080242C4 calls FUN_08023CD4(r0 unused, r1 = channel) once.
CSV_SITE, CSV_FN = 0x0802433E, 0x08023CD4
# Flash CRC FUN_0802FEA4: CRC-32 of the application (0x70800 bytes) and of the FPGA's configuration
# flash (0x177000 bytes), read piece by piece through the framebuffer. (address, old, new):
CRC_BYTES = [
    (0x0802FEBA, 0x84, 0x44),     # add.w r0,r4,r4,lsl #2 -> lsl #1: piece i starts at i * 0x1800 (3 * i << 11; was 5 * i << 11)
    (0x0802FEC6, 0x20, 0xC0),     # add.w r1,r5,#0x2800 -> #0x1800: end of the piece of application flash
    (0x0802FED2, 0x20, 0xC0),     # mov.w r1,#0x2800 -> #0x1800: length given to the CRC
    (0x0802FEDE, 0x2D, 0x4B),     # cmp r4,#45 -> #75: pieces of application flash
    (0x0802FEE8, 0x84, 0x44),     # add.w r0,r4,r4,lsl #2 -> lsl #1
    (0x0802FEF2, 0x20, 0xC0),     # mov.w r2,#0x2800 -> #0x1800: length of the SPI read
    (0x0802FF00, 0x20, 0xC0),     # mov.w r1,#0x2800 -> #0x1800: length given to the CRC
    (0x0802FF0C, 0x96, 0xFA),     # cmp r4,#150 -> #250: pieces of configuration flash
]
# the routine from its entry to the last changed instruction, as it must be before the change
CRC_FN = (0x0802FEA4, 0x0802FF0E, 0xDEC8A56F)        # (from, to, crc32 of the stock bytes)
# USB packet splitter FUN_0801D644: `cmp r0,#0x23; bne next` (0x0801D696) is followed by the start of a
# download into the framebuffer. bne -> b: the code behind it is never reached.
HASH_SITE, HASH_OLD, HASH_NEW = 0x0801D696, bytes.fromhex("232817d1"), bytes.fromhex("232817e0")
# Factory defaults, FUN_080388BC: it runs on the first start after every firmware install (the
# bootloader marks the install, analysis/device/bootloader.md) and sets the auto shut-off to 30 min.
# Its stores   movs r1,#3; ldr r0,=settings; strb r1,[r0,#353]      (backlight time: Unlimited)
#              movs r1,#1; strb r1,[r0,#354]; strb r1,[r0,#356]     (menu time; shut-off: 30 min)
# become       ...         strb r1,[r0,#356]; movs r1,#1; strb r1,[r0,#354]
# so the shut-off byte gets the 3 = Unlimited that r1 still holds. Same length, nothing else moves.
AUTO_OFF_SITE = 0x080388E8
AUTO_OFF_BEFORE = bytes.fromhex("0321" "1548" "80f86111")      # the three instructions in front of it
AUTO_OFF_OLD = bytes.fromhex("0121" "80f86211" "80f86411")
AUTO_OFF_NEW = bytes.fromhex("80f86411" "0121" "80f86211")
# Start-up FUN_0803F250: the factory reset after an install (fw/keepset.c has the whole story).
#   0x0803F282  ldr r0,=0x200000C8; ldr r0,[r0]; movw r1,#0x359; cmp r0,r1; beq reset      the key chord
#   0x0803F28E  bl FUN_08040138; cbz r0, reset                                             1:/system/table.bin loads?
#   0x0803F294  ldr r0,=0x200019E8; ldr r0,[r0,#4]                                         <- these 4 bytes: bl keepset
#   0x0803F298  cbnz r0, reset                                                             "upgraded" != 0 (now: what keepset returns)
#   0x0803F29A  the normal start, 10 calls; b 0x0803F2FC
#   0x0803F2C4  reset: upgraded = 0; bl FUN_0804075C; bl FUN_080388BC; ...
# The stock routines it relies on, each from its entry to the next routine, as they must be (crc32):
KEEP_SITE = 0x0803F294
KEEP_OLD = bytes.fromhex("51484068")
KEEP_STOCK = [(0x0803F250, 0x0803F3E4, 0xA1CB6155, "start-up FUN_0803F250"),
              (0x08040138, 0x08040190, 0x868A6B01, "settings load FUN_08040138"),
              (0x08040190, 0x080401A8, 0x7AB9142D, "parameter page to RAM FUN_08040190"),
              (0x0804075C, 0x08040780, 0x05C47766, "parameter page save FUN_0804075C"),
              (0x0801C860, 0x0801C8E8, 0xF2650797, "SPI1 set-up FUN_0801C860"),
              (0x080388BC, 0x08038940, 0x9954B9CF, "factory reset FUN_080388BC")]

# (address, expected original word, new symbol)
TABLE_PATCHES = [
    (0x080489FC, 0x0801CC61, "save_menu_enter"),    # enter  [page 0][menu 4]
    (0x0804806C, 0x0801CBC1, "save_menu_label"),    # labels [page 0][menu 4]
    (0x08048978, 0x0801C96B, "save_menu_key"),      # keys   [page 0][menu 4]
    (0x08048A04, 0x00000000, "decode_menu_enter"),  # enter  [page 0][menu 6]
    (0x08048074, 0x00000000, "decode_menu_label"),  # labels [page 0][menu 6]
    (0x08048980, 0x00000000, "decode_menu_key"),    # keys   [page 0][menu 6]
]
# SCPI tree builder (FUN_0801D7B8): each node is `movs r3,#0; ldr r2,=setter; adr r1,name; mov r0,r3;
# bl add_node`. Patched to `movs r0,#0; ...; mov r3,r2` (parent 0, query = setter), setter literal ->
# our handler, inline name string -> new name.
# (old name, movs addr, mov addr, literal addr, original setter, new handler, name addr, new name)
SCPI_PATCHES = [
    (b"SECurity", 0x0801DF60, 0x0801DF66, 0x0801E1A8, 0x0801C639, "scpi_decode", 0x0801E1AC, b"DECode"),
    (b"VIDEO",    0x0801E01C, 0x0801E022, 0x0801E28C, 0x08040BD5, "scpi_snap",   0x0801E290, b"SNAP"),
    (b"VOLFULL",  0x0801E028, 0x0801E02E, 0x0801E298, 0x08040C99, "scpi_memory", 0x0801E29C, b"MEMory"),
    (b"SERial",   0x0801DF22, 0x0801DF28, 0x0801E160, 0x0801C6A9, "scpi_noop",   0x0801E164, b"SERial"),
]
# FPGA write helpers: (address, original first 4 bytes, replacement target)
HELPER_PATCHES = [
    (0x0801561A, bytes.fromhex("10b54204"), "trace_w16"),   # push {r4,lr}; lsls r2,r0,#17
    (0x08015626, bytes.fromhex("10b54204"), "trace_w32"),   # push {r4,lr}; lsls r2,r0,#17
    (0x08015644, bytes.fromhex("30b54104"), "trace_w48"),   # push {r4,r5,lr}; lsls r1,r0,#17
    (0x0801566C, bytes.fromhex("42044ff0"), "trace_w16"),   # lsls r2,r0,#17; mov.w r3,#0x60000000
]

# ---- further facts of the stock image that the build's functions rely on --------------------------
DATA_BASE = 0x20000000                               # where the start-up code unpacks the initialised data (STOCK_DATA)
# The entries of the English string table that do not point into the pool: (string number, address), the four
# About lines, which the firmware composes in RAM. The build stops if they are not these.
ABOUT_LINES = [(161, 0x200029E6), (162, 0x20002A18), (163, 0x20002A4A), (164, 0x20002A7C)]
STR_LANGS = 8                                        # string tables at STR_TABLES, LANG_WORDS words each; ENGLISH is one of them
FLUSH_FN = 0x0803CC5C                                # what the display task's bl at BL_SITE calls (overlay_flush calls it too: fw_api.h)
FAR_REGION = "FLASH4"                                # the region of the sections named .text4* (FAR in decode_ui.c): far from the rest, the biggest
SCPI_TABLE_REGION = "FLASH9"                         # the code region behind the SCPI table: exactly SCPI_TABLE[1]..SCPI_TABLE_SPARE
SCPI_MAX_NODES = 126                                 # the builder's clear loop: for (i = 0; i < 126; i++); records of the node array and of the table


# ---- the SCPI tree: what experiments/ram/scpi_table/scpi_emu.py relies on (its emulation of the start-up, the
# builder and the dispatch) -------------------------------------------------------------------------
class SCPI_EMU:
    MAIN = 0x0803D498
    MAIN_CALLS_WRAPPER = 0x0803D4AE         # bl FUN_0801E3D0
    MAIN_AFTER_WRAPPER = 0x0803D4B2
    WRAPPER = 0x0801E3D0                    # push {r4,lr}; bl builder; pop {r4,pc}
    WRAPPER_BL = 0x0801E3D2
    WRAPPER_RET = 0x0801E3D6
    BUILDER = 0x0801D7B8                    # builds the tree
    ADD_NODE = 0x08028474                   # add_node(parent, name, setter, query) -> node index
    CMD_LOOP = 0x0801C4AC                   # main-loop task: runs every ready command slot
    QUEUE = 0x08015438                      # queue_command(text, source)
    DISPATCH = 0x08019F80                   # tree walk + handler call
    LOOKUP = 0x08012F1C                     # find a child by name
    CALL_QUERY = 0x08019FC6                 # blx r0   (query handler)
    CALL_SET = 0x08019FE2                   # blx r1   (setter)
    LIT_DISPATCH = 0x08019FFC               # literal: node array base, dispatcher
    LIT_LOOKUP = 0x08012F7C                 # literal: node array base, child lookup
    LIT_BUILDER = 0x0801DBB0                # literal: node array base, builder's clear loop
    LIT_ADD_NODES = 0x08028560              # literal: node array base, add_node
    LIT_ADD_NNODES = 0x08028564             # literal: address of the node counter
    LIT_ADD_NLINKS = 0x08028568             # literal: address of the link counter
    LIT_ADD_LINKS = 0x0802856C              # literal: link array base, add_node
    NODE_SIZE, LINK_SIZE = 16, 8
    PARSER_STATE = 0x20000834               # command slots, parser state, reply buffer, error FIFO
    REPLY_BUF = 0x20000B18
    ARG_BUF = REPLY_BUF - 0x37
    # handlers reached without the tree; a dispatch run stops at their entry too
    OTHER_HANDLERS = {
        0x0801E424: "INTernal",             # hidden :INTernal:* handler
        0x0801D6FC: "star",                 # *IDN / *RST / *ODN dispatcher (FUN_0801D6FC -> FUN_0801D708)
        0x0801E6A4: "send_reply",           # reply transmit (USB / USART)
        0x080391BC: "after_set",            # menu redraw request after an accepted setter
    }
    # (address, expected bytes): the instructions the harness and the patch rely on
    # (None: the bl from MAIN_CALLS_WRAPPER to WRAPPER, which scpi_emu encodes itself)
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
    # functions the rework relies on, byte-exact: (start, end, first 16 hex digits of the sha256 of the stock bytes)
    FUNCTIONS = {
        "dispatcher FUN_08019F80": (0x08019F80, 0x08019FFC,
                                    "0b6492ccc19c58a9"),
        "child lookup FUN_08012F1C": (0x08012F1C, 0x08012F74,
                                      "fe8edb864774e081"),
        "add_node FUN_08028474": (0x08028474, 0x08028560,
                                  "7f834d947bd81f3b"),
        "command loop FUN_0801C4AC": (0x0801C4AC, 0x0801C51A,
                                      "e020474c9fb76cb0"),
    }
    ADD_NODE_FN = "add_node FUN_08028474"           # the key of add_node in FUNCTIONS
    BUILDER_END = 0x0801E354                        # builder code + its literal pools (names) end here
    MAIN_END = SCPI_EMU.MAIN + 0xB8                 # main, as far as the table must stay clear of it
    # every ldr that loads the node array base, per function: (instruction address, literal address)
    LITERAL_LOADS = [(0x08019F86, SCPI_EMU.LIT_DISPATCH), (0x08019FBE, SCPI_EMU.LIT_DISPATCH),
                     (0x08019FD6, SCPI_EMU.LIT_DISPATCH), (0x08012F5A, SCPI_EMU.LIT_LOOKUP)]
    DISPATCH_CALLER = 0x0801D5DC                    # the one bl of the dispatcher, and of the child lookup
    LOOKUP_CALLER = 0x08019F9C
    # static_scan.py's report (not the build): the end of the stock code (above it: tables, fonts, strings), the
    # four code regions of the patch that was installed when the scan was written, and the two tree functions
    # with their literal pools
    CODE_END = 0x08047600
    PATCH_CODE = [(0x0804A498, 0x0804D7A0), (0x0804E404, 0x08050B60), (0x080627D0, 0x08063FA8), (0x08064EF4, 0x0806EB34)]
    DISPATCH_SPAN = (0x08019F80, 0x0801A008)
    LOOKUP_SPAN = (0x08012F1C, 0x08012F80)


# ---- numbers the patch's sources take from the stock image (fw/fw_port.h; tools/build_patch.py writes them into
# <build folder>/fw_target.h). The sources (fw/*.c, fw/*.h) name every stock address, string number, popup id and
# label region as THIS image has it; another target's table says what each becomes there (FW_ROUTINES, FW_RAM,
# FW_FLASH, FW_EXTRA and the shifts below; a08.py). For a05 every one is the number the sources hold.
STRINGS = 188                    # strings per language = LANG_WORDS; also the "no string, use the text" value of fw_draw_label (0xBC)
STRING_SHIFT = None              # (first a05 string number that moved, by how much): none
POPUP_SHIFT = ()                 # ((first a05 popup id, by how much), ...): none
REGION_SHIFT = None              # (first a05 label region that moved, by how much): none
SETTINGS_SETUP_N = 0x1EC         # bytes of the settings block a setup file holds (its checksum the last four)
SETTINGS_N = 0x868               # the whole settings structure with its checksum (comments only: nothing in fw/ uses it)
FACTORY_BLOCK_N = 0x674          # the factory block (comments only)
PROBE_V_RATIOS = 5               # 1X 10X 100X 1000X 10000X
PROBE_A_RATIOS = 3               # 1.0 0.1 0.01 V/A
CSV_DECIMALS = 2                 # the stock wave file's export (FUN_08023CD4): "%d,%.2f" a sample, "%.2f" the sample interval
# The key task and a remote key (`:PRACTISE:KEYSET n`, FW_KEY_REMOTE): taken in place of the matrix scan and cleared at
# once, before the handler; the arrow pacing routine FUN_0803A5CC does not know of it.
KEY_REMOTE_LATE = False
KEY_REMOTE_STEPS = None
