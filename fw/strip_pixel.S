/* Strip rendering, the two pieces that have to be assembly (see strip.h). Device only.
 *
 * 1. set_pixel with a row window. The stock set_pixel, FUN_08033774(y, x, colour, buffer):
 *     08033774  push {r4, r5, lr}
 *     08033776  mov  r4, r0
 *     08033778  ...                    index = (y * 320 + x) >> 1; if index < 38400, one nibble of
 *                                      buffer[index] becomes the colour (even x: the high nibble)
 * tools/build_patch.py replaces the first two instructions (4 bytes) by `b.w sp_entry`.
 * sp_entry runs those two instructions itself and then
 *   - buffer even (the framebuffer 0x20002BD2 and every other pointer the stock firmware uses), or
 *     odd but not a strip tag: the stock code from 08033778 on. It is not in this file:
 *     the build cuts the 56 bytes out of the stock image and they are included below. No RAM is read, r0-r3
 *     and r12 are as they came: the stock call, plus the branch here and two instructions.
 *   - buffer == the framebuffer + tag (1, 3 .. 25): the call goes into the hash word; then the
 *     strip's byte range [lo, hi) comes from the table below (flash). A pixel inside it is written
 *     at framebuffer[index - lo], with the stock code's own nibble arithmetic; a pixel outside is
 *     dropped. index < hi <= 38400 and index >= lo, so the write is always inside the first
 *     hi - lo <= 9600 bytes of the framebuffer.
 *
 * 2. render_hook, in place of the display task's call of the scope renderer (FUN_0801858C,
 * 0x08018604: `bl FUN_0803EB9C`, r0 = framebuffer). strip_poll (strips.c) says with which pointer
 * the renderer is to run, strip_step what comes after that pass: another pass, or nothing. With
 * strips off that is one pass with the buffer itself: what the stock firmware does.
 * It is assembly so that the stock renderer always runs at exactly the stack depth the display task
 * calls it with (the stock stack is 1 KB, the renderer needs up to 768 bytes, interrupts come on
 * top). Its two values live in r5 and r6: the display task has saved both, sets r5 again before it
 * reads it and never reads r6 (tools/build_patch.py checks the task's bytes), so nothing of ours
 * is on the stack while the renderer runs.
 */
#include "strip.h"

    .syntax unified
    .cpu cortex-m4
    .thumb

    .section .text.sp_entry, "ax", %progbits
    .balign 4
    .global sp_entry
    .type sp_entry, %function
    .thumb_func
sp_entry:
    push    {r4, r5, lr}                @ the two instructions the patch replaced
    mov     r4, r0
    lsls    r5, r3, #31                 @ an odd pointer may be a strip
    bne     5f
    .global sp_stock
sp_stock:                               @ the stock code, 08033778 .. 080337AF: 56 bytes that the build
    .incbin "stock_set_pixel.bin"       @ cuts out of the stock image (tools/build_patch.py)
    .global sp_strip
sp_strip:
5:  ldr     r5, .Lfb
    subs    r5, r3, r5                  @ 1, 3 .. 25: a strip (25: none of the rows)
    cmp     r5, #STRIP_TAGS
    bhi     sp_stock                    @ some other buffer: stock behaviour
    add.w   r0, r4, r4, lsl #2          @ as the stock code: y * 5,
    add.w   r0, r1, r0, lsl #6          @ pixel number y * 320 + x (wraps the same way)
    ldr     r3, .Lhash                  @ hash = (hash + (pixel number << 8 ^ colour)) * K
    ldr     r4, [r3]
    eor.w   r1, r2, r0, lsl #8
    add     r4, r1
    ldr     r1, .Lk
    mul     r4, r4, r1
    str     r4, [r3]
    cmp     r5, #STRIP_TAG_DRY          @ the pass that draws nothing (most passes are that one)
    beq     7f
    adr     r3, sp_windows
    add.w   r3, r3, r5, lsl #1          @ this tag's {lo, hi} is at r3 - 2
    lsrs    r4, r0, #1                  @ byte index
    ldrh    r1, [r3]
    cmp     r4, r1
    bhs     7f                          @ at or past the strip's end (or outside the picture)
    ldrh    r1, [r3, #-2]
    subs    r4, r4, r1
    blo     7f                          @ before the strip
    ldr     r3, .Lfb                    @ the strip is drawn at the start of the buffer
    lsls    r0, r0, #31                 @ odd pixel number?
    ldrb    r5, [r3, r4]
    bne     6f
    bfi     r5, r2, #4, #28             @ even: the high nibble (the stock instruction)
    strb    r5, [r3, r4]
    pop     {r4, r5, pc}
6:  and.w   r5, r5, #0xF0               @ odd: the low nibble (the stock instructions)
    orrs    r5, r2
    strb    r5, [r3, r4]
7:  pop     {r4, r5, pc}

    .balign 4
.Lfb:   .word STRIP_A_FB
.Lhash: .word STRIP_A_HASH
.Lk:    .word STRIP_HASH_K
    .global sp_windows
sp_windows:                             @ byte range of the picture per strip: tags 1, 3 .. 25
    .irp k, 0, 1, 2, 3, 4, 5, 6, 7
    .short \k * STRIP_ROWS_A * STRIP_ROW_BYTES, (\k + 1) * STRIP_ROWS_A * STRIP_ROW_BYTES
    .endr
    .irp k, 0, 1, 2, 3
    .short \k * STRIP_ROWS_B * STRIP_ROW_BYTES, (\k + 1) * STRIP_ROWS_B * STRIP_ROW_BYTES
    .endr
    .short 0, 0
    .size sp_entry, . - sp_entry

    .section .text.render_hook, "ax", %progbits
    .balign 4
    .global render_hook
    .type render_hook, %function
    .thumb_func
render_hook:                            @ r0 = framebuffer, as the scope renderer is called
    mov     r6, lr
    bl      strip_poll                  @ the pointer for the first pass (the buffer itself: the stock pass)
1:  mov     r5, r0
    ldr     r3, .Lrender
    blx     r3                          @ the stock scope renderer, at the display task's own stack depth
    mov     r0, r5
    bl      strip_step                  @ our overlays and the strip's rows; the next pass's pointer, or 0
    cmp     r0, #0
    bne     1b
    bx      r6

    .balign 4
.Lrender: .word STRIP_A_RENDER
    .size render_hook, . - render_hook

/* 3. dmm_hook, in place of the display task's call of the multimeter renderer (FUN_0801858C,
 * 0x08018628: `bl FUN_0803DEA8`, r0 = framebuffer). meter_render (meter.c) says whether the stock
 * renderer is to draw this pass (it returns the buffer) or not (0: the meter screen is on the
 * display and draws what has changed itself). The stock renderer is entered by a jump, with lr as
 * the display task set it: it runs at the stack depth the task calls it with and returns into the
 * task. r6 as in render_hook: the task has saved it and never reads it. */
    .section .text.dmm_hook, "ax", %progbits
    .balign 4
    .global dmm_hook
    .type dmm_hook, %function
    .thumb_func
dmm_hook:                               @ r0 = framebuffer, as the multimeter renderer is called
    mov     r6, lr
    bl      meter_render
    mov     lr, r6
    cbz     r0, 1f
    ldr     r3, .Ldmm
    bx      r3                          @ the stock renderer; it returns into the display task
1:  bx      lr

    .balign 4
.Ldmm:  .word STRIP_A_DMM
    .size dmm_hook, . - dmm_hook
