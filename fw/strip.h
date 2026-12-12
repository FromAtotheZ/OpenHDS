/* Strip rendering: the picture is drawn and sent a few rows at a time into the first 9600 bytes of
 * the stock framebuffer, so that the 28800 bytes behind them are free (phase 2; strips.c has the
 * mode, strip_pixel.S the two pieces of assembly, experiments/ram/strips/phase2/README.md the design).
 *
 * The row window has no state. It travels in the buffer pointer every drawing routine is handed:
 *   FW_FB                the stock pointer: the whole picture, drawn by the stock code as it is
 *   FW_FB + tag          a strip: rows [y0, y1) only, and row y0 is drawn at the START of the
 *                        buffer (a pixel's byte index minus the strip's first index)
 *     tag = 2 n + 1: n = 0..7 the eight 30-row strips, n = 8..11 the four 60-row strips,
 *     n = 12 (STRIP_TAG_DRY) no rows at all: nothing is drawn
 * The stock firmware writes pixels in one function only, set_pixel (FUN_08033774). Its entry is
 * patched to branch to sp_entry (strip_pixel.S), which treats every pointer that is not a tag
 * exactly as the stock code does (the framebuffer is at an even address, so one bit test sends
 * every stock call on its way): nothing in RAM, stale or random, can change how the stock firmware
 * draws. Every call with a tag also goes into a running hash (STRIP_HASH), drawn or not: the hash
 * of a pass tells whether it drew what the pass before drew, without a second buffer to compare.
 * The patch's own direct writers (menu_fill, panel) clip with strip_view() and hash with strip_mix().
 */
#ifndef STRIP_H
#define STRIP_H

#include "fw_port.h"

#define STRIP_ROWS_A   30                 /* 8 strips of 4800 bytes (experiment X 6) */
#define STRIP_ROWS_B   60                 /* 4 strips of 9600 bytes: the strips of the mode, and X 7 */
#define STRIP_TAG_A    1                  /* tag of the first 30-row strip; the next is 2 further */
#define STRIP_TAG_B    17                 /* tag of the first 60-row strip */
#define STRIP_TAG_DRY  25                 /* no rows: a pass that only feeds the hash */
#define STRIP_TAGS     25                 /* highest tag */
#define STRIP_ROW_BYTES 160
#define STRIP_BUF      (STRIP_ROWS_B * STRIP_ROW_BYTES)   /* what is left of the framebuffer: 9600 bytes */
#define STRIP_HASH_K   0x9E3779B1         /* hash = (hash + value) * K; value = pixel number << 8 ^ colour */

/* Firmware addresses for strip_pixel.S, which cannot include fw_api.h (strips.c checks that they
 * are the same): the framebuffer, fw_render_scope, and the hash word, the first aligned word behind
 * the strip buffer (the head of the freed area, strips.c). */
#define STRIP_A_FB      FWA(0x20002BD2)
#define STRIP_A_RENDER  FWA(0x0803EB9D)
#define STRIP_A_HASH    FWA(0x20005154)
#define STRIP_A_DMM     FWA(0x0803DEA9)         /* the stock multimeter renderer FUN_0803DEA8 (dmm_hook) */

#ifndef __ASSEMBLER__
#include <stdint.h>

#ifndef STRIP_HASH
#define STRIP_HASH (*(volatile uint32_t *)STRIP_A_HASH)
#endif

/* The rows a buffer pointer stands for: *y0 <= y < *y1, and where they are: row y is at
 * (return value) + (y - *y0) * 160. Any pointer that is not a tag is the whole picture at itself. */
static inline uint8_t *strip_view(uint8_t *fb, int *y0, int *y1)
{
    uintptr_t tag = (uintptr_t)fb - (uintptr_t)FW_FB;
    *y0 = 0;
    *y1 = 240;
    if (!(tag & 1) || tag > STRIP_TAGS)
        return fb;
    if (tag < STRIP_TAG_B) {
        *y0 = (int)(tag - STRIP_TAG_A) / 2 * STRIP_ROWS_A;
        *y1 = *y0 + STRIP_ROWS_A;
    } else if (tag < STRIP_TAG_DRY) {
        *y0 = (int)(tag - STRIP_TAG_B) / 2 * STRIP_ROWS_B;
        *y1 = *y0 + STRIP_ROWS_B;
    } else {
        *y1 = 0;
    }
    return FW_FB;
}

/* A direct writer's call goes into the hash as set_pixel's calls do (only with a tag: the stock
 * pointer has no hash, and nothing of ours may write behind a buffer that is still the stock's). */
static inline void strip_mix(const uint8_t *fb, uint32_t a, uint32_t b)
{
    uintptr_t tag = (uintptr_t)fb - (uintptr_t)FW_FB;
    if ((tag & 1) && tag <= STRIP_TAGS)
        STRIP_HASH = ((STRIP_HASH + a) * STRIP_HASH_K + b) * STRIP_HASH_K;
}
#endif

#endif
