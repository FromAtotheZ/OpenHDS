#!/usr/bin/env python3
"""Build the RS485/UART decode patch for HDS2202S firmware V2.5.1 (HDS2202S_LS).

  python tools/build_patch.py [--trace]  -> fw/build/HDS2202S_decode.upp (+ patched mcu_app.bin)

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

# ---- where patch code and constants may live: (region of fw/link.ld, its output section, from, to) ----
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
TAIL_FILL = 0xDE                                     # what is not code there: `udf`, and not the 0xFF of erased flash
RAM = ("RAM", ".bss", 0x2000FDE8, 0x20010000)        # above the stock stack: not zeroed, kept over a warm restart
# Where the stock firmware built its SCPI tree (step 8): zeroed by the stock start-up code at every
# start, then used by nothing of the stock firmware. From the tree's first byte to the end of what
# the builder wrote; the 8 bytes behind it (the link array's last record, 0x20001934) are fw_api.h's
# FW_SCPI_SPARE, as in step 5a.
RAM2 = ("RAM2", ".bss2", 0x20000D6C, 0x20001934)
SCPI_SPARE = (0x20001934, 0x2000193C)
# The home region of an object's code and constants (the arrangement of the builds before step 5);
# anything else, and so every new file, starts in FLASH. Sections named .text4* (FAR in decode_ui.c)
# start in FLASH4. What does not fit its home region goes to the region with the least room that
# still takes it, the end of the slot last.
HOME = {"packets": "FLASH2", "proto": "FLASH2", "decoder": "FLASH3", "menu": "FLASH3",
        "analyze": "FLASH4", "theme": "FLASH4", "scope_lists": "FLASH4", "strips": "FLASH4",
        "strip_pixel": "FLASH4", "wave_csv": "FLASH4", "meter": "FLASH4"}
MARGIN = 32                                          # bytes kept free per region: the linker may pad differently once it has merged strings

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
SCPI_DIR = os.path.join(WS, "experiments", "ram", "scpi_table")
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
# A development default (the scope must not switch off during long sessions); False keeps 30 min.
AUTO_OFF_UNLIMITED = True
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


def memory_regions():
    """The MEMORY block of fw/link.ld: {name: (from, to)}. This file and the script must agree."""
    text = open(os.path.join(FW, "link.ld"), encoding="utf-8").read()
    out = {}
    for name, origin, end, start in re.findall(
            r"^\s*(\w+)\s*\(\w+\)\s*:\s*ORIGIN\s*=\s*(0x[0-9A-Fa-f]+),\s*LENGTH\s*=\s*(0x[0-9A-Fa-f]+)\s*-\s*(0x[0-9A-Fa-f]+)\s*$",
            text, re.M):
        if origin.lower() != start.lower():
            sys.exit(f"fw/link.ld: region {name}: LENGTH is not written as end - ORIGIN")
        out[name] = (int(origin, 16), int(end, 16))
    return out


def place(objs):
    """Give every read-only input section (code, constants, strings) of the objects a region and write
    fw/build/place_<region>.ld, which fw/link.ld includes: one line per section, in the order they
    were placed. Returns {region: estimated bytes}."""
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
            home = "FLASH4" if name.startswith(".text4") else HOME.get(stem, "FLASH")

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

    tables = range(STR_TABLES, STR_TABLES + 8 * LANG_WORDS * 4)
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
            other.setdefault(v, []).append(0x20000000 + off)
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
            [(161, 0x200029E6), (162, 0x20002A18), (163, 0x20002A4A), (164, 0x20002A7C)]:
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
        sys.exit("the moved English strings do not fill their areas: fw/link.ld FLASH8 starts where they end")
    return new


def fill_missing_handlers(img, lo, no_set, no_query):
    """Step 8b: every node record of the SCPI table at `lo` (126 records of 16 bytes: name, query, setter, first child
    link; experiments/ram/scpi_table) that has a name gets a query and a setter: a missing one points at our stand-in.
    Refuses unless the records read as that layout. Returns (queries, setters) filled."""
    in_app = lambda v: BASE <= v < 0x0807D000
    filled = [0, 0]
    named = 0
    for i in range(126):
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
    left = [i for i in range(126) for k in (4, 8)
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
    trace = "--trace" in sys.argv[1:]
    os.makedirs(BUILD, exist_ok=True)
    elf = os.path.join(BUILD, "patch.elf")
    sources = [os.path.join(FW, "decode_ui.c"), os.path.join(FW, "decoder.c"), os.path.join(FW, "packets.c"),
               os.path.join(FW, "proto.c"), os.path.join(FW, "analyze.c"), os.path.join(FW, "menu.c"),
               os.path.join(FW, "reboot.c"), os.path.join(FW, "theme.c"), os.path.join(FW, "scope_lists.c"),
               os.path.join(FW, "strips.c"), os.path.join(FW, "strip_pixel.S"), os.path.join(FW, "wave_csv.c"),
               os.path.join(FW, "meter.c"), os.path.join(FW, "sensor.c"), os.path.join(FW, "keypad.c"),
               os.path.join(FW, "keepset.c")]             # (last: the placement of everything before it stays what it was)
    # the report's build= field: tells tools/usb_update.py which build answers
    build_id = int(time.time()) - 1767225600      # seconds since 2026-01-01 00:00 UTC
    print(f"build id {build_id}")
    if trace:
        sources.append(os.path.join(FW, "trace.c"))
    mem = memory_regions()
    for name, _, lo, hi in REGIONS + [RAM, RAM2]:
        if mem.get(name) != (lo, hi):
            sys.exit(f"fw/link.ld and tools/build_patch.py disagree about region {name}")
    if len(mem) != len(REGIONS) + 2:
        sys.exit("fw/link.ld has a region that tools/build_patch.py does not know")
    with open(os.path.join(WS, "extracted", "mcu_app.bin"), "rb") as f:
        f.seek(PIXEL_SITE + 4 - BASE)
        pixel_body = f.read(PIXEL_BODY_LEN)
    if hashlib.sha256(pixel_body).hexdigest() != PIXEL_BODY_SHA256:
        sys.exit("set_pixel not as expected in extracted/mcu_app.bin - wrong firmware?")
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
    if syms.get("S") != RAM[2]:                   # (tools/emu and tools/device_decode_test.py read the block there)
        sys.exit("the state block S of decode_ui.c is not the first object of RAM")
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

    orig = open(os.path.join(WS, "extracted", "mcu_app.bin"), "rb").read()
    data = open(os.path.join(WS, "extracted", "sram_init.bin"), "rb").read()
    if len(orig) != STOCK_LEN or hashlib.sha256(orig).hexdigest() != STOCK_SHA256:
        sys.exit("extracted/mcu_app.bin is not the V2.5.1 application this patch was worked out on")
    if len(data) != DATA_LEN or hashlib.sha256(data).hexdigest() != DATA_SHA256:
        sys.exit("extracted/sram_init.bin is not the initialised data of the V2.5.1 application")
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
    for lang in range(8):
        put(STR_TABLES + lang * LANG_WORDS * 4, eng)
    for addr, _, _ in CJK_LISTS:                  # the code-point lists of the 3-byte characters end at once
        put(addr, bytes(4))
    # 3. menu tables
    for addr, expect, sym in TABLE_PATCHES:
        if word(addr) != expect:
            sys.exit(f"{addr:#x}: expected {expect:#x}, found {word(addr):#x} - wrong firmware?")
        put(addr, struct.pack("<I", syms[sym] | 1))
    # 4. display task flush call
    if bytes(img[BL_SITE - BASE:BL_SITE - BASE + 4]) != bl(BL_SITE, 0x0803CC5C):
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
    # The rest of those entries, up to SCPI_TABLE_SPARE, is code region FLASH9 (exactly that, nothing more).
    base14, entries, stride = GLYPH14
    lo, hi = SCPI_TABLE
    if (not base14 + 2 * stride <= lo < hi <= SCPI_TABLE_SPARE <= base14 + entries * stride or lo % 4 or
            any(a < hi and lo < b for _, _, a, b in REGIONS) or
            {r: (a, b) for r, _, a, b in REGIONS}.get("FLASH9") != (hi, SCPI_TABLE_SPARE) or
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
    for i in range(8 * LANG_WORDS):
        new = word(STR_TABLES + 4 * i)
        old = struct.unpack_from("<I", orig, STR_TABLES + (ENGLISH * LANG_WORDS + i % LANG_WORDS) * 4 - BASE)[0]
        if (new != old or POOL_LO <= new < POOL_HI) and (
                not POOL_LO <= new < POOL_HI or
                img[new - BASE:img.index(b"\0", new - BASE) + 1] != orig[old - BASE:orig.index(b"\0", old - BASE) + 1]):
            sys.exit(f"string table entry {i}: does not read as the English string {i % LANG_WORDS}")
    print(f"{len(changed)} bytes changed, all inside the {len(planned)} planned ranges; "
          f"{len(moved)} English strings moved, {8 * LANG_WORDS} table entries read as the stock English strings")
    for lo, hi in planned:
        if hi - lo >= 64:
            n = sum(1 for a in range(lo, hi) if img[a - BASE] != blank[a - BASE])
            print(f"  {lo:#010x}-{hi:#010x}  {hi - lo:5} bytes written, {n:5} changed")

    out_app = os.path.join(BUILD, "mcu_app_patched.bin")
    open(out_app, "wb").write(img)

    # disassemble the patched call site as a sanity check
    dis = run(tool("objdump"), "-D", "-b", "binary", "-marm", "-Mforce-thumb",
              f"--adjust-vma={BASE:#x}", f"--start-address={BL_SITE - 4:#x}",
              f"--stop-address={BL_SITE + 6:#x}", out_app)
    print("patched call site:\n" + "\n".join(l for l in dis.splitlines() if l.strip().startswith("80186")))
    dis = run(tool("objdump"), "-D", "-b", "binary", "-marm", "-Mforce-thumb",
              f"--adjust-vma={BASE:#x}", f"--start-address={MAIN_SITE - 2:#x}",
              f"--stop-address={MAIN_SITE + 4:#x}", out_app)
    print("patched main loop:\n" + "\n".join(l for l in dis.splitlines() if l.strip().startswith("803d5")))
    dis = run(tool("objdump"), "-D", "-b", "binary", "-marm", "-Mforce-thumb",
              f"--adjust-vma={BASE:#x}", f"--start-address={KEY_SITE - 2:#x}",
              f"--stop-address={KEY_SITE + 4:#x}", out_app)
    print("patched key task:\n" + "\n".join(l for l in dis.splitlines() if l.strip().startswith("80204")))
    dis = run(tool("objdump"), "-D", "-b", "binary", "-marm", "-Mforce-thumb",
              f"--adjust-vma={BASE:#x}", f"--start-address={AUTO_OFF_SITE - 8:#x}",
              f"--stop-address={AUTO_OFF_SITE + 18:#x}", out_app)
    print("factory defaults (auto shut-off " + ("Unlimited" if AUTO_OFF_UNLIMITED else "30 min, stock") + "):\n" +
          "\n".join(l for l in dis.splitlines() if l.strip().startswith("80388")))
    dis = run(tool("objdump"), "-D", "-b", "binary", "-marm", "-Mforce-thumb",
              f"--adjust-vma={BASE:#x}", "--start-address=0x801e3d0", "--stop-address=0x801e3d8", out_app)
    print("start-up wrapper of the SCPI tree builder (FUN_0801E3D0):\n" +
          "\n".join(l for l in dis.splitlines() if l.strip().startswith("801e3")))
    dis = run(tool("objdump"), "-D", "-b", "binary", "-marm", "-Mforce-thumb",
              f"--adjust-vma={BASE:#x}", f"--start-address={KEEP_SITE - 6:#x}", f"--stop-address={KEEP_SITE + 10:#x}", out_app)
    print(f"start-up FUN_0803F250, the third test (keepset at {syms['keepset']:#x}):\n" +
          "\n".join(l for l in dis.splitlines() if l.strip().startswith("803f2")))
    print("FPGA write tracer:", "INCLUDED (debug build)" if trace else "not included")

    stage = os.path.join(BUILD, "upp")
    os.makedirs(stage, exist_ok=True)
    for n in ("header.bin", "fpga_bitstream.bin"):
        shutil.copy(os.path.join(WS, "extracted", n), stage)
    shutil.copy(out_app, os.path.join(stage, "mcu_app.bin"))
    sys.path.insert(0, os.path.join(WS, "tools"))
    import upp_tool
    upp = os.path.join(BUILD, "HDS2202S_decode.upp")
    upp_tool.pack(stage, upp)
    # the package for USB updates: app section only, so the bootloader leaves the FPGA's
    # configuration flash alone (it processes only slots whose type is 1)
    os.makedirs(os.path.join(BUILD, "usb"), exist_ok=True)
    upp_tool.pack(stage, os.path.join(BUILD, "usb", "Scope.upp"), app_only=True)
    print(f"app {len(img)} bytes, crc32 {zlib.crc32(img):#010x} (original {zlib.crc32(orig):#010x})")


if __name__ == "__main__":
    main()
