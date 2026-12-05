/* Strip mode: the scope screen drawn in strips through the first 9600 bytes of the framebuffer, and
 * the 28800 bytes behind them as memory of the patch. See strips.c. */
#ifndef STRIPS_H
#define STRIPS_H

#include <stdint.h>

/* The two calls of render_hook (strip_pixel.S), which stands where the display task called the stock
 * scope renderer. strip_poll: the buffer pointer for the first renderer pass of this display pass
 * (the buffer itself = the stock pass). strip_step: after a pass with `ptr`: the pointer of the next
 * pass, or 0 when the display pass is over. */
uint8_t *strip_poll(uint8_t *fb);
uint8_t *strip_step(uint8_t *ptr);
/* The flush hook asks: 1 = the buffer is not a picture (strips have sent what there was to send):
 * nothing to draw into it, nothing to flush. */
int      strip_owns(void);
/* `:DECode X n`: 0 = strips off, 1 = on (kept by the firmware's settings: FW_SET_MENUS == 2). (6 / 7 were
 * the timing runs, taken out 2026-12-04 to make room: the report's sf= / sp= stay 0/0.) */
void     strip_command(int n);
/* strip_t = {last frame, largest frame, last pass | largest << 8, check}: figure i of " sf=a/b sp=c/d".
 * Figures 4..8 are " st=a/b/c/d/e": 1 while strips draw the screen / the generation of the freed
 * area / frames sent / ms the last frame took / display passes (the last three 16 bits wide, counted
 * since the area became ours or was lost to a stock routine; 0 while strips do not draw). */
unsigned strip_figure(const uint16_t *strip_t, unsigned i);
/* Keys while strips draw (strips.c, "keys while strips draw"). strip_key: a key that came over USB
 * (1..18); 1 = it waits in the queue, 0 = hand it to the key task now (strips do not draw, or its
 * slot is free). strip_key_next: decode_task, once per main-loop pass: the key to hand over now,
 * or 0; it also looks at the key matrix (the end of the pass). */
int      strip_key(int n);
int      strip_key_next(void);
/* a held arrow's steps (scope_lists.c arrow_step): strip_stepped notes one; strip_unseen = 1 while strips draw and
 * the last one is not on the screen yet (no frame sent since, and something new to send) */
void     strip_stepped(void);
int      strip_unseen(void);
/* 1 = strips draw the screen right now: the framebuffer behind its first 9600 bytes is not the
 * stock firmware's (wave_csv.c asks before a wave file is written) */
int      strip_on(void);
/* a new state block, a restart: nothing is on, nothing is owned */
void     strip_reset(void);

/* ---- the freed area: FA_BYTES bytes behind the strip buffer -----------------------------------
 * Ours only while strips draw the screen (scope mode, strips on, set up). Whatever is kept there
 * is lost when strips stop (another mode, strips off, a restart) and when a stock routine has used
 * the framebuffer as scratch memory beyond its first 9600 bytes (strips.c: how that is seen). A
 * user keeps the generation it got from fa_claim next to its own pointer and asks fa_check before
 * every use. */
#define FA_BYTES 28734u
/* The area, FA_BYTES long and word aligned, with its generation in *gen; 0 = not ours right now.
 * The area is not cleared: it holds the last user's bytes, or anything. */
uint8_t *fa_claim(uint8_t *gen);
/* 1 = what was written under generation `gen` is still there */
int      fa_check(uint8_t gen);
/* Everything in the area is lost from here on (called before our own code runs a stock routine
 * that uses the framebuffer as scratch memory; the area can be claimed again at once). */
void     fa_lose(void);

/* Provided by decode_ui.c: the state block is ours and the main loop is alive (decode_task has
 * passed within the last 2 s of this session's clock) / is ours at all; everything of ours that
 * lies over the stock picture, drawn with `fb`; a stock popup taken over as the bottom line before
 * anything is drawn; where the timing figures are kept. */
int       ui_ready(void);
int       ui_magic(void);
void      ui_draw(uint8_t *fb);
void      ui_take(void);
uint16_t *ui_strip_t(void);

#endif
