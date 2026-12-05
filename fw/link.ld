/* Patch layout inside the V2.5.1 application slot (0x0800C800..0x0807CFFF).
 *
 * FLASH: twenty-one regions of the stock image that the English-only build does not need (how each was
 *        shown to be unused: analysis/NOTES.md and analysis/memory_reclaim.md section 6):
 *          FLASH   the 18x18 CJK font (0x0804A496-0x0804D7A2); only reference: the glyph base literal
 *                  at 0x080344CC, 3-byte UTF-8 only
 *          FLASH2  the 12x12 CJK glyph table (0x0804E402-0x08050B61, 420 glyphs x 24 bytes), read
 *                  only for 3-byte UTF-8 text in fonts other than 3
 *          FLASH3  the font-3 table of 2-byte UTF-8 glyphs (0x08062762-0x08063FA9, 113 x 55 bytes)
 *                  minus glyphs 0-1 (Omega and the fallback)
 *          FLASH4  the generator's Bessel J and Bessel Y tables (2 x 10000 u16); tools/build_patch.py
 *                  points the four literals that reach them at the AmpALT table instead
 *        and from step 5 on:
 *          FLASH5 .. FLASH8  the string pool 0x08076E10-0x0807C4EF: the strings of the seven other
 *                  languages. tools/build_patch.py writes the English table into all eight string
 *                  tables and moves the 154 English strings that only those tables point at into
 *                  three small pieces of the pool (0x08077774, 0x0807C14C, 0x0807B9D8: not link
 *                  regions). FLASH5 is the pool's largest free piece; FLASH6 and FLASH7 are what
 *                  follows the first 4 bytes of the two CJK code-point lists (0x0807A8F8, 0x0807B390:
 *                  those 4 bytes are written as zeros, the end mark the stock search FUN_0802FE04
 *                  stops at); FLASH8 is the rest of the piece that holds the last moved strings
 *          FLASH11 .. FLASH21  (2026-12-04) the glyphs of font 5 (60 x 60, 96 x 481 B at 0x08055E62) that no
 *                  text can draw: the font draws only the stock multimeter's unit, one of 14 constant strings
 *                  (analysis/glyphs_deepdive.md, checked against the unit table 0x08047690); kept as stock
 *                  bytes: space A E F H M V k m n p u z (tools/check_package.py STOCK_KEPT). Drawn after all,
 *                  a freed glyph is random dots in its place (set_pixel keeps it in the framebuffer).
 *          FLASH10 the end of the slot behind the stock image (0x0807C7BC-0x0807CFFF). The package's
 *                  application is therefore 0x70800 bytes, the whole slot, which is what the
 *                  bootloader erases and what the firmware's own flash CRC covers. Filled last.
 *          FLASH9  (2026-12-04) the last 200 bytes of 0x08063FE4-0x08064C73, the 14-px table of 2-byte
 *                  UTF-8 glyphs minus glyphs 0-1 (FLASH9 of step 5a, then empty). Its first 3,016 bytes
 *                  are the stock SCPI command tree as a prebuilt table (step 5b: tools/build_patch.py puts
 *                  it there as its last step, experiments/ram/scpi_table), not a link region; FLASH9 is
 *                  what is behind it, 0x08064BAC-0x08064C73.
 *
 *        Which code goes where is not written here. tools/build_patch.py compiles every C file with
 *        one section per function, gives each input section (.text.<function>, .rodata, strings) a
 *        region - the object's home region if it still fits there (the arrangement of the builds
 *        before step 5: HOME in build_patch.py), else the region with the least room that still
 *        takes it - and writes the lists the INCLUDE lines below read (fw/build/place_<region>.ld).
 *        New code and constants need no placement: they go where there is room. A section that fits
 *        nowhere, or that no list names, stops the build.
 *
 * RAM:   two regions with different rules.
 *        RAM   above the firmware's initial stack pointer 0x2000FDE8 up to the end of the 64 KB
 *              SRAM; the firmware never references it. NOT zeroed at a start and kept over a warm
 *              restart: code initialises it on first use (the state block S of decode_ui.c with its
 *              magic word, which must stay its first object). Full: 536 of 536 bytes.
 *        RAM2  (step 5b) 0x20000D6C-0x20001933, 3,016 bytes: where the stock firmware built its SCPI
 *              command tree. The tree is a table in flash now and the stock builder is no longer
 *              called, so nothing of the stock firmware uses this block; it lies in the stock .bss,
 *              which the stock start-up code zeroes before main. So: ordinary zero-initialised
 *              static memory, new at every start (also after `:DECode REBOOT`): a variable here
 *              needs no set-up and no magic word, and nothing here survives a restart.
 *              A variable goes here by the word RAM2 in its definition (fw/ram2.h: `static RAM2
 *              uint32_t n;`; an initialiser other than zero is a compile error) - never by itself:
 *              the pattern of .bss below does not take what RAM2 marks, and RAM2 takes nothing else.
 *              The 8 bytes behind the region (0x20001934, the tree's last link record) are fw_api.h's
 *              FW_SCPI_SPARE, by address, as in step 5a.
 *              What may live here. The block lies behind the stock SCPI parser's buffers (the USART
 *              line buffer ends at 0x20000D6B). A stock overrun there damaged the command tree in
 *              the stock firmware: commands dead until the next start, the scope itself fine. With
 *              variables of ours here it would damage those instead. Keep the worst case what it
 *              was: nothing that the hooks of the start-up, the display or the keys read before a
 *              USB command has been used, and nothing that is saved (the settings, a file) and read
 *              back at the next start. tools/build_patch.py prints every function that uses RAM2.
 *        The meter screen (meter.c) keeps its block elsewhere, by address and not through this
 *        script: in the USB drive's sector buffer 0x2000E8D4 (fw_api.h FW_MSC_BUF), which is free
 *        only while the scope is the command device. */
MEMORY
{
    FLASH (rx)   : ORIGIN = 0x0804A498, LENGTH = 0x0804D7A0 - 0x0804A498
    FLASH2 (rx)  : ORIGIN = 0x0804E404, LENGTH = 0x08050B60 - 0x0804E404
    FLASH3 (rx)  : ORIGIN = 0x080627D0, LENGTH = 0x08063FA8 - 0x080627D0
    FLASH4 (rx)  : ORIGIN = 0x08064EF4, LENGTH = 0x0806EB34 - 0x08064EF4
    FLASH5 (rx)  : ORIGIN = 0x08077888, LENGTH = 0x0807A8F8 - 0x08077888
    FLASH6 (rx)  : ORIGIN = 0x0807A8FC, LENGTH = 0x0807B390 - 0x0807A8FC
    FLASH7 (rx)  : ORIGIN = 0x0807B394, LENGTH = 0x0807B9D4 - 0x0807B394
    FLASH8 (rx)  : ORIGIN = 0x0807BCC8, LENGTH = 0x0807C068 - 0x0807BCC8
    FLASH9 (rx)  : ORIGIN = 0x08064BAC, LENGTH = 0x08064C74 - 0x08064BAC
    FLASH10 (rx) : ORIGIN = 0x0807C7BC, LENGTH = 0x0807D000 - 0x0807C7BC
    FLASH11 (rx) : ORIGIN = 0x08056044, LENGTH = 0x08059C60 - 0x08056044
    FLASH12 (rx) : ORIGIN = 0x08059E44, LENGTH = 0x0805A3E4 - 0x08059E44
    FLASH13 (rx) : ORIGIN = 0x0805A7AC, LENGTH = 0x0805A988 - 0x0805A7AC
    FLASH14 (rx) : ORIGIN = 0x0805AB6C, LENGTH = 0x0805B2EC - 0x0805AB6C
    FLASH15 (rx) : ORIGIN = 0x0805B4D0, LENGTH = 0x0805C3D8 - 0x0805B4D0
    FLASH16 (rx) : ORIGIN = 0x0805C5BC, LENGTH = 0x0805EB4C - 0x0805C5BC
    FLASH17 (rx) : ORIGIN = 0x0805ED30, LENGTH = 0x0805EF0C - 0x0805ED30
    FLASH18 (rx) : ORIGIN = 0x0805F2D4, LENGTH = 0x0805F4B0 - 0x0805F2D4
    FLASH19 (rx) : ORIGIN = 0x0805F694, LENGTH = 0x0805FE14 - 0x0805F694
    FLASH20 (rx) : ORIGIN = 0x0805FFF8, LENGTH = 0x0806077C - 0x0805FFF8
    FLASH21 (rx) : ORIGIN = 0x08060960, LENGTH = 0x080612C0 - 0x08060960
    RAM  (rw)    : ORIGIN = 0x2000FDE8, LENGTH = 0x20010000 - 0x2000FDE8
    RAM2 (rw)    : ORIGIN = 0x20000D6C, LENGTH = 0x20001934 - 0x20000D6C
}

SECTIONS
{
    .text   : { INCLUDE place_FLASH.ld    . = ALIGN(4); } > FLASH
    .text2  : { INCLUDE place_FLASH2.ld   . = ALIGN(4); } > FLASH2
    .text3  : { INCLUDE place_FLASH3.ld   . = ALIGN(4); } > FLASH3
    .text4  : { INCLUDE place_FLASH4.ld   . = ALIGN(4); } > FLASH4
    .text5  : { INCLUDE place_FLASH5.ld   . = ALIGN(4); } > FLASH5
    .text6  : { INCLUDE place_FLASH6.ld   . = ALIGN(4); } > FLASH6
    .text7  : { INCLUDE place_FLASH7.ld   . = ALIGN(4); } > FLASH7
    .text8  : { INCLUDE place_FLASH8.ld   . = ALIGN(4); } > FLASH8
    .text9  : { INCLUDE place_FLASH9.ld   . = ALIGN(4); } > FLASH9
    .text10 : { INCLUDE place_FLASH10.ld  . = ALIGN(4); } > FLASH10
    .text11 : { INCLUDE place_FLASH11.ld  . = ALIGN(4); } > FLASH11
    .text12 : { INCLUDE place_FLASH12.ld  . = ALIGN(4); } > FLASH12
    .text13 : { INCLUDE place_FLASH13.ld  . = ALIGN(4); } > FLASH13
    .text14 : { INCLUDE place_FLASH14.ld  . = ALIGN(4); } > FLASH14
    .text15 : { INCLUDE place_FLASH15.ld  . = ALIGN(4); } > FLASH15
    .text16 : { INCLUDE place_FLASH16.ld  . = ALIGN(4); } > FLASH16
    .text17 : { INCLUDE place_FLASH17.ld  . = ALIGN(4); } > FLASH17
    .text18 : { INCLUDE place_FLASH18.ld  . = ALIGN(4); } > FLASH18
    .text19 : { INCLUDE place_FLASH19.ld  . = ALIGN(4); } > FLASH19
    .text20 : { INCLUDE place_FLASH20.ld  . = ALIGN(4); } > FLASH20
    .text21 : { INCLUDE place_FLASH21.ld  . = ALIGN(4); } > FLASH21

    .data : { *(.data*) } > RAM AT > FLASH    /* must stay empty: nothing copies it */

    /* first: what RAM2 marks is not for the pattern of .bss */
    .bss2 (NOLOAD) : {
        *(.bss.ram2 .bss.ram2.*)
    } > RAM2

    .bss (NOLOAD) : {
        *(.bss .bss.*)
        *(COMMON)
    } > RAM

    /DISCARD/ : { *(.ARM.exidx*) *(.ARM.attributes) *(.comment) *(.note.GNU-stack) }
}
