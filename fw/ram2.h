/* The patch's second RAM region (fw/link.ld RAM2, step 5b): 3,016 bytes at 0x20000D6C, where the stock
 * firmware built its SCPI command tree. The tree is a table in flash now (tools/build_patch.py,
 * step 8) and the stock builder is no longer called.
 *
 *     #include "ram2.h"
 *     static RAM2 uint32_t count;            (also arrays and structures; file scope or `static` in a function)
 *
 * The stock start-up code zeroes the block before main, at every start: such a variable is 0 then,
 * needs no set-up and no magic word, and keeps nothing over a restart (the first region, where the
 * state block S of decode_ui.c lives, is the opposite: not zeroed, kept over a warm restart).
 * An initialiser other than 0 does not compile ("only zero initializers are allowed in section").
 * What may live there, and why: link.ld. tools/build_patch.py prints every function that uses it. */
#ifndef RAM2_H
#define RAM2_H

#ifdef __arm__
#define RAM2 __attribute__((section(".bss.ram2")))
#else
#define RAM2                                      /* host tests: an ordinary static */
#endif

#endif
