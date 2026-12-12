/* Patch layout inside the stock application slot.
 *
 * Where the patch's code, constants and variables live depends on the stock image it is built for, so
 * the two pieces of this script that name addresses are written by tools/build_patch.py into the build
 * folder (the link gets that folder with -L) from the target's table, tools/targets/<target>.py:
 *
 *   memory.ld         the MEMORY block: the flash regions FLASH, FLASH2 ... (REGIONS: parts of the stock
 *                     image that the English-only build does not need, and the end of the slot behind
 *                     the image) and the two RAM regions RAM and RAM2
 *   text_sections.ld  one output section per flash region (.text, .text2 ...), each made of the list of
 *                     input sections the build gave that region (place_<region>.ld)
 *
 * What each region is, how it was shown to be unused, and the rules of the two RAM regions (RAM: not
 * zeroed, kept over a warm restart, the state block S first; RAM2: the stock .bss where the SCPI tree
 * was built, zeroed at every start, only for what RAM2 of fw/ram2.h marks) are written next to the
 * addresses: tools/targets/a05.py for the image this patch was worked out on.
 *
 * Which code goes where is not written here either. tools/build_patch.py compiles every C file with
 * one section per function, gives each input section (.text.<function>, .rodata, strings) a region -
 * the object's home region if it still fits there (HOME in build_patch.py), else the region with the
 * least room that still takes it - and writes the lists. New code and constants need no placement:
 * they go where there is room. A section that fits nowhere, or that no list names, stops the build. */
INCLUDE memory.ld

SECTIONS
{
    INCLUDE text_sections.ld

    .data : { *(.data*) } > RAM AT > FLASH    /* must stay empty: nothing copies it */

    /* first: what RAM2 marks is not for the pattern of .bss */
    .bss2 (NOLOAD) : {
        *(.bss.ram2.0state)                       /* the state block S, where a target keeps it here (decode_ui.c FW_STATE_RAM2) */
        *(.bss.ram2 .bss.ram2.*)
    } > RAM2

    .bss (NOLOAD) : {
        *(.bss .bss.*)
        *(COMMON)
    } > RAM

    /DISCARD/ : { *(.ARM.exidx*) *(.ARM.attributes) *(.comment) *(.note.GNU-stack) }
}
