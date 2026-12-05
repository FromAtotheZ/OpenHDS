/* Strip mode (phase 2): in scope mode the picture is drawn in STRIPS strips of 60 rows into the
 * first 9600 bytes of the stock framebuffer and sent strip by strip; the 28800 bytes behind them
 * are memory of the patch (fa_claim).
 *
 * Where: render_hook (strip_pixel.S) stands in place of the display task's call of the stock scope
 * renderer and asks strip_poll / strip_step with which buffer pointer the renderer is to run
 * (strip.h: the pointer is the row window). The flush hook (decode_ui.c overlay_flush) sends
 * nothing while strip_owns().
 *
 * When a frame is drawn. The stock renderer draws most of the screen on every pass whether
 * anything changed or not (the plot region and four others have their redraw flags set on every
 * pass), so its flags do not tell. Instead every display pass runs the stock renderer once, as the
 * stock firmware does, with the pointer that draws nothing (STRIP_TAG_DRY): the stock state moves
 * on exactly as in the stock firmware, and every pixel the pass would have drawn goes into a hash
 * (strip.h), together with our own overlays.
 *   - The hash equals that of the pass before: the pass drew what the pass before drew, so the
 *     picture a stock firmware would show has not changed. Nothing more happens (no frame).
 *   - Else the first strip is drawn with a full redraw; the hash of that pass is the hash of the
 *     whole picture. If it is the hash of the picture on screen, the pass only drew the same things
 *     in another order (after every frame, and when a redraw flag was set for nothing): no frame.
 *   - Else the frame is sent: this strip and the others, each a full redraw, all inside one push.
 * So a frame is drawn exactly when the picture has changed, whatever changed it; the price is the
 * renderer pass per display pass that the stock firmware runs as well, without its pixel writes
 * and without the push. STRIP_GAP_MS keeps two frames apart when things change all the time, and
 * every STRIP_BEAT_MS the whole picture is hashed again even if no pass differed.
 *
 * State. Two bytes of RAM (not zeroed at power-on: only read while the state block of decode_ui.c
 * is ours, cleared when it is set up and at a restart); everything else is in the head of the
 * freed area, which is ours while ST_OWN is set and its magic and generation are right.
 *
 * Who else writes behind the strip buffer. Stock routines use the framebuffer as scratch memory
 * (experiments/ram/strips/phase2/README.md, section 5: which, and how far). The three that went
 * beyond 9600 bytes no longer do: the wave file's export is replaced while strips are on
 * (wave_csv.c), the flash CRC works in pieces of 0x1800 bytes, and a '#' in a USB packet no longer
 * starts the factory's block download (tools/build_patch.py, 5e). What is left is the backstop for
 * a writer nobody knows of: all the known ones write from the buffer's first byte upward, so one
 * that goes beyond 9600 bytes overwrites the head first: magic gone = the area was lost; it is set
 * up again with the next generation and the screen is drawn again. Nothing of ours runs while such
 * a routine holds the buffer (they do not call the display task while they do).
 *
 * The report (`:DECode?`): " st=<1 = strips draw>/<generation>/<frames sent>/<ms of the last
 * frame>/<display passes>", the last three counted in the head since it was set up.
 */
#include <stddef.h>
#include <stdint.h>
#include "fw_api.h"
#include "strip.h"
#include "strips.h"

#define STRIPS         (240 / STRIP_ROWS_B)       /* 4 strips of 60 rows */
#define STRIP_MIN_UP_MS 10000u                    /* nothing of this in the first 10 s after the start */
#define STRIP_GAP_MS   250u                       /* a frame at the earliest this long after the one before */
#define STRIP_BEAT_MS  5000u                      /* the whole picture is hashed at least this often */
#define STRIP_MAX_MS   3000u                      /* a frame that takes longer is cut short (watchdog: 12 s) */
#define STRIP_KEY_MS   150u                       /* no frame is started this soon after a key went down, up or came over USB */
#define STRIP_KEY_MAX_MS 1000u                    /* ... but one is, this long after the first pass that waited, however many keys keep coming */
#define KQ             8u                         /* keys that can wait for the key task */
#define FA_MAGIC       0x57A1F00Du

enum { ST_OWN = 1 };
enum { F_VALID = 1, F_TORN = 2 };                 /* shown is the hash of what the screen shows; the frame mixes two states */

typedef struct {                                  /* the head of the freed area, at STRIP_A_HASH */
    uint32_t hash;                                /* the running hash of the pass (sp_entry, strip_mix) */
    uint32_t magic;
    uint32_t prev;                                /* hash of the last pass that drew nothing new */
    uint32_t dry;                                 /* hash of this display pass's first pass */
    uint32_t shown;                               /* hash of the picture on screen */
    uint32_t frame;                               /* hash of the picture being sent */
    uint32_t t_frame, t_pass, t_shown;            /* FW_MS: the frame began, the pass began, the last frame or whole-picture hash */
    uint16_t n_step;                              /* n_frames when the last arrow step was taken (strip_stepped) */
    uint8_t  flags;
    uint8_t  gen;
    uint16_t n_frames, n_pass;                    /* for the report: frames sent and display passes since the head was set up */
    uint16_t ms_last;                             /* ... and how long the last frame took */
    uint32_t t_key;                               /* FW_MS of the last key edge seen (kb_poll) or key that came over USB */
    uint8_t  kq[KQ];                              /* keys waiting for the key task's one slot (FW_KEY_REMOTE), oldest first */
    uint8_t  kq_n;
    uint8_t  kb;                                  /* the key the matrix showed at the last look; bit 7: pressed after this pass's key task ran;
                                                   * bit 6: an arrow from the queue is in the key task's slot */
    uint16_t t_wait;                              /* a frame waits for the keys since this FW_MS (low 16 bits, bit 0 set); 0 = none waits */
} head_t;

#define HEAD_BYTES 64u
#define HEAD ((head_t *)(void *)&STRIP_HASH)      /* the hash word is its first word */
#define FA_BASE ((uint8_t *)HEAD + HEAD_BYTES)
#ifdef __arm__
_Static_assert((uintptr_t)FW_FB == STRIP_A_FB && (uintptr_t)fw_render_scope == STRIP_A_RENDER &&
               STRIP_A_HASH == STRIP_A_FB + STRIP_BUF + 2, "strip.h addresses");
#endif
_Static_assert(offsetof(head_t, hash) == 0 && sizeof(head_t) <= HEAD_BYTES &&
               FA_BYTES == 38400 - STRIP_BUF - 2 - HEAD_BYTES, "the head of the freed area");

static uint8_t strip_st;                                /* ST_* */
static uint8_t fa_gen_;                           /* the generation the area has, or will have when it is ours next */

/* Strips draw the screen now: scope mode, the block set up and the main loop alive (so never in
 * safe mode and never in the first seconds), and strips switched on. */
static int strip_active(void)
{
    return FW_MODE == 0 && FW_MS >= STRIP_MIN_UP_MS && ui_ready() && FW_SET_MENUS == 2;
}

static int strip_head_ok(void)
{
    return (strip_st & ST_OWN) && HEAD->magic == FA_MAGIC && HEAD->gen == fa_gen_;
}

/* The buffer is the stock firmware's again: whatever was in the area is lost, and the stock
 * renderer has to draw everything. */
static void strip_leave(void)
{
    strip_st = 0;
    fa_gen_++;
    FW_REDRAW_ALL = 1;
}

void strip_reset(void)
{
    strip_st = 0;
    fa_gen_++;
}

unsigned strip_figure(const uint16_t *t, unsigned i)
{
    if (i >= 4) {                                 /* " st=": strips draw the screen / generation / frames / last frame ms / passes */
        const head_t *h = HEAD;
        if (i == 5)
            return fa_gen_;
        if (!strip_on() || !strip_head_ok())
            return 0;
        return i == 4 ? 1u : i == 6 ? h->n_frames : i == 7 ? h->ms_last : h->n_pass;
    }
    if (t[3] != (uint16_t)(t[0] + 3u * t[1] + 5u * t[2] + 0x5A5Au))
        return 0;
    return i < 2 ? t[i] : i == 2 ? t[2] & 255u : t[2] >> 8;
}

void strip_command(int n)
{
    if (!ui_magic())
        return;
    if ((n == 0 || n == 1) && FW_SET_MENUS != 1)  /* (Menus = Stock stays what it is: with it nothing of ours draws) */
        FW_SET_MENUS = n ? 2 : 0;
}

int strip_on(void)
{
    return ui_magic() && (strip_st & ST_OWN);
}

/* ---- keys while strips draw -----------------------------------------------------------------
 * The stock key task runs once per main-loop pass. It takes a key that came over USB from one
 * byte (FW_KEY_REMOTE: a second command before its next pass overwrites the first), and it only
 * knows a key of the panel that is down at the moment it looks (the SysTick scan stores what the
 * matrix shows now, FW_KEY_RAW; the latching is the key task's). A pass that sends a frame takes
 * about a quarter of a second: two commands in it lost one key, and a tap inside it was never seen.
 * So, while strips draw:
 * - a key over USB that finds the slot taken waits in a queue (strip_key), and decode_task hands
 *   the next one over on every pass in which the slot is free (strip_key_next);
 * - the matrix is looked at where our code runs during a frame - when it starts and after every
 *   strip - and at the end of every pass. A key that went down after this pass's key task ran and
 *   is up again before the pass ends was never seen by the key task: it goes into the same queue;
 * - no frame is started while keys keep coming (STRIP_KEY_MS after the last edge or command, or a
 *   key waiting), so the passes stay short and the key task sees the keys itself; STRIP_KEY_MAX_MS
 *   after the first pass that waited the frame is drawn anyway.
 * - an arrow that the key task knows and that is let go inside a frame gets the scan's release
 *   bookkeeping at once (and so does an arrow from the queue once the key task has taken it): the
 *   next press of the same arrow is a new press with its own step, not the old one still held.
 * What can still be lost: a tap that starts and ends between two looks, i.e. inside one renderer
 * pass of a frame (about 60 ms on the scope); the ninth key of a burst; and a key other than an
 * arrow pressed twice inside one frame counts once. */
static unsigned key_now(void)                     /* 1..20: that key is down; 0: none; 31: something else (two keys) */
{
    uint32_t raw = FW_KEY_RAW;
    for (unsigned k = 0; k <= 20; k++)
        if (FW_KEY_CODE(k) == raw)
            return k;
    return 31;
}

static void key_released(void)                    /* what the stock scan does when it finds an arrow let go (FUN_0803A5CC(1)) */
{
    FW_KEY_HOLD_MS = 0;
    FW_KEY_SLOT = 100;
    FW_KEY_FIRST = 0;
}

static void kb_poll(head_t *h, int pass_end)
{
    unsigned k = key_now(), old = h->kb & 31u, fresh = h->kb & 0x80u;
    if (k != old) {
        h->t_key = FW_MS;
        if (fresh && !k && old <= 18 && h->kq_n < KQ)
            h->kq[h->kq_n++] = (uint8_t)old;      /* down and up again inside this pass */
        /* An arrow the key task knows is up: its press is over now, not when the scan next looks.
         * Pressed again before that, it would count as still held and make no step. */
        if (!fresh && old >= 11 && old <= 14 && FW_KEY_LATCH == old)
            key_released();
        /* a key the key task has seen is its own: the scan holds it (an arrow's code stays in the
         * latch after its release, but then its pacing is clear) */
        fresh = k && !(FW_KEY_LATCH == k && (k < 11 || k > 14 || FW_KEY_FIRST)) ? 0x80u : 0;
    }
    if (pass_end)
        fresh = 0;                                /* still down: the key task sees it at the top of the next pass */
    h->kb = (uint8_t)((h->kb & 0x40u) | k | fresh);
}

/* A soft key is drawn pressed (the stock scan sets and clears the mark). A frame that started now would
 * show the pressed key and be followed by a second one for the released key: 0.25 s each. The frame
 * waits for the release instead, as it waits for keys that are coming (at most STRIP_KEY_MAX_MS: a key
 * that is held gets its picture). */
static int soft_key_shown_down(void)
{
    return FW_KEY_HILITE(0) | FW_KEY_HILITE(1) | FW_KEY_HILITE(2) | FW_KEY_HILITE(3);
}

int strip_key(int n)
{
    head_t *h = HEAD;
    if (!strip_on() || !strip_head_ok())
        return 0;
    h->t_key = FW_MS;
    if (!FW_KEY_REMOTE && !h->kq_n)
        return 0;                                 /* the slot is free and nothing waits: straight in */
    if (h->kq_n < KQ)
        h->kq[h->kq_n++] = (uint8_t)n;
    return 1;
}

int strip_key_next(void)
{
    head_t *h = HEAD;
    unsigned k;
    if (!strip_on() || !strip_head_ok())
        return 0;
    kb_poll(h, 1);
    if (FW_KEY_REMOTE)
        return 0;
    if (h->kb & 0x40u) {                          /* the key task has taken the arrow from the queue: that press is over */
        h->kb &= (uint8_t)~0x40u;
        key_released();
    }
    if (!h->kq_n)
        return 0;
    k = h->kq[0];
    h->kq_n--;
    for (unsigned i = 0; i < h->kq_n; i++)
        h->kq[i] = h->kq[i + 1];
    h->t_key = FW_MS;
    if (k >= 11 && k <= 14)
        h->kb |= 0x40u;
    return (int)k;
}

/* A held arrow and the screen (the user 2026-12-05: "when in strip it can skip several menu entries, 3-4 even"): a frame
 * takes 0.25 .. 0.37 s, the pacing steps every 0.1 s, and rows went by between two frames. arrow_step (scope_lists.c)
 * notes each step here and asks whether the last one is on the screen yet: a frame has been sent since (n_frames
 * moved), or there is nothing new to send (the last display pass drew what the screen shows). */
void strip_stepped(void)
{
    if (ui_magic() && strip_head_ok())
        HEAD->n_step = HEAD->n_frames;
}

int strip_unseen(void)
{
    head_t *h = HEAD;
    return ui_magic() && strip_head_ok() && h->n_step == h->n_frames && h->dry != h->prev;
}

int strip_owns(void)
{
    if (!ui_magic() || !(strip_st & ST_OWN))
        return 0;
    if (!strip_active())                                /* another mode has just drawn its picture: flushed from its next frame on */
        strip_leave();
    return 1;
}

uint8_t *strip_poll(uint8_t *fb)
{
    head_t *h = HEAD;
    if (fb != FW_FB || !ui_magic())
        return fb;
    if (!strip_active()) {
        if (strip_st)
            strip_leave();
        return fb;
    }
    if (!strip_head_ok()) {                             /* the area becomes ours, or a stock routine has written over it */
        strip_st |= ST_OWN;
        fa_gen_++;
        for (unsigned i = 0; i < sizeof *h; i++)
            ((uint8_t *)h)[i] = 0;
        h->magic = FA_MAGIC;
        h->gen = fa_gen_;
    }
    ui_take();
    h->hash = 0;
    h->n_pass++;
    return FW_FB + STRIP_TAG_DRY;
}

static uint8_t *strip_pass(head_t *h, uint8_t *ptr)     /* the next pass: a full redraw with this strip's pointer */
{
    h->hash = 0;
    h->t_pass = FW_MS;
    FW_REDRAW_ALL = 1;
    return ptr;
}

uint8_t *strip_step(uint8_t *ptr)
{
    head_t *h = HEAD;
    unsigned tag = (unsigned)((uintptr_t)ptr - (uintptr_t)FW_FB), words, ms;
    uint32_t now = FW_MS, p;
    int first, small;
    if (!tag)
        return 0;                                 /* the stock pass: nothing of ours */
    ui_draw(ptr);                                 /* our overlays: into the hash, and into the strip if ptr is one */
    p = h->hash;
    if (tag == STRIP_TAG_DRY) {
        int beat = now - h->t_shown >= STRIP_BEAT_MS;
        h->dry = p;
        if ((h->flags & F_VALID) && p == h->prev && !beat) {
            h->t_wait = 0;
            return 0;                             /* the pass drew what the pass before drew */
        }
        if ((h->flags & F_VALID) && !beat && now - h->t_shown < STRIP_GAP_MS)
            return 0;                             /* too soon after the last frame: on a later pass */
        if ((h->flags & F_VALID) && !beat &&
            (now - h->t_key < STRIP_KEY_MS || h->kq_n || FW_KEY_REMOTE || soft_key_shown_down())) {
            if (!h->t_wait)
                h->t_wait = (uint16_t)(now | 1u);
            if ((uint16_t)((now | 1u) - h->t_wait) < STRIP_KEY_MAX_MS)
                return 0;                         /* keys are coming: they first, the frame when they pause */
        }
        h->t_wait = 0;
        kb_poll(h, 0);
        h->t_frame = now;
        return strip_pass(h, FW_FB + STRIP_TAG_B);
    }
    small = tag < STRIP_TAG_B;
    first = tag == STRIP_TAG_A || tag == STRIP_TAG_B;
    words = (small ? STRIP_ROWS_A : STRIP_ROWS_B) * (STRIP_ROW_BYTES / 2);
    if (first) {
        if ((h->flags & F_VALID) && p == h->shown) {     /* drawn differently, but the picture that is on screen */
            h->prev = h->dry;
            h->t_shown = now;
            return 0;
        }
        h->frame = p;
        h->flags = 0;
        fw_fpga_write(2, 1);
    } else if (p != h->frame) {
        h->flags |= F_TORN;                       /* the state moved between two strips: the next pass draws again */
    }
    for (unsigned i = 0; i < words; i++)
        FB_PORT = ((const uint16_t *)(const void *)FW_FB)[i];
    fw_wdt_kick();
    kb_poll(h, 0);
    now = FW_MS;
    ms = now - h->t_frame;
    if (tag != (small ? STRIP_TAG_B - 2u : STRIP_TAG_B + 2u * (STRIPS - 1)) && ms <= STRIP_MAX_MS && strip_head_ok())
        return strip_pass(h, ptr + 2);
    fw_fpga_write(2, 0);
    h->shown = h->frame;
    h->prev = h->dry;
    h->t_shown = now;
    if (h->n_frames == h->n_step && FW_KEY_FIRST && FW_KEY_SLOT <= 5)
        FW_KEY_HOLD_MS = 1;                       /* a held arrow's first step is on the screen now: its first repeat counts from here */
    h->n_frames++;
    h->ms_last = ms > 0xFFFF ? 0xFFFF : (uint16_t)ms;
    if (!(h->flags & F_TORN) && ms <= STRIP_MAX_MS)
        h->flags = F_VALID;
    return 0;
}

uint8_t *fa_claim(uint8_t *gen)
{
    if (!ui_magic() || !strip_head_ok())
        return 0;
    *gen = fa_gen_;
    return FA_BASE;
}

int fa_check(uint8_t gen)
{
    return ui_magic() && strip_head_ok() && gen == fa_gen_;
}

void fa_lose(void)
{
    if (ui_magic() && strip_head_ok())
        HEAD->gen = ++fa_gen_;                    /* (the head stays: strips go on, the users start again) */
    else
        fa_gen_++;
}
