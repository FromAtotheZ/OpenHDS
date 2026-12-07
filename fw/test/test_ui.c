/* Host test of the whole on-scope module: fw/decode_ui.c + fw/analyze.c compiled against a fake
 * firmware (FPGA sample FIFOs served from arrays, drawing / SCPI / file calls recorded).
 *
 *   gcc -O2 -Wall -Wno-unused-function -I.. -o test_ui test_ui.c ../decoder.c ../packets.c ../proto.c -lm
 *   test_ui                      (run from fw/test: it reads data/meas_ch1.bin and data/fft_ch1.bin)
 *
 * Checks: nothing is drawn or written while the state block is not initialised (cold boot, or a
 * block left by an older build); real captures from the user's bus still decode to the same packets;
 * a DMX pair with common-mode interference decodes as CH1 - CH2 but not on one wire; a swapped pair
 * is decoded through the automatic polarity retry; the AC / clip / channel-off warnings; the SCPI
 * source, update and report paths; every menu page and key runs.
 * The fake sample FIFOs behave as measured on the scope: only a readout that pops both registers in
 * turn returns the true record (see f_read_reg). The files in data/ were taken on the scope with the
 * old one-register readout, so each holds a record from its sample 312 on and ends with 312 samples
 * that are not part of that capture; here they are simply used as records.
 * :MEMory? against a fake USB endpoint and host (packets filled while the one before is on the bus,
 * never armed over one in flight, a host that stops reading or is slow, no tick), :MEMory BOTH, the
 * "# end" line of the report, :DECode KEY against a model of the stock key task, scan and arrow
 * pacing, :DECode COLour.
 * :MEMory? W (a window of a longer fake capture memory), the generator's DMX frame both ways up
 * and the polarity the decoder then finds, themes and the menu style in two bytes of the stock
 * settings, where the result text is drawn, STOP, and the wording for a line without a packet.
 * Section 24: the stock Trigger / Channel / Hori menus as lists (fw/scope_lists.c) against a model
 * of the stock menu keys, the Menu Time countdown and every stock routine the rows call (each
 * logs its call and refuses what the stock routine refuses); the "Menus" row; safe mode, a block
 * that is not set up, the other modes and the factory states leave every key to the firmware.
 * Section 25: the Measure and Save menus as lists (step 2b). Section 26: the System menu as a list,
 * About, and the Service list with its guard, against a model of the whole stock key task (remote
 * key or scan, the confirmation gate, the soft-key highlight, the key matrix) and of the stock
 * System menu with its three confirmations. Section 27: the one-line stock popups as a line on the
 * bottom edge, against a model of the stock popup routine and its countdown.
 * Section 28: the multimeter screen of fw/meter.c (step 3): the arithmetic, MIN / AVG / MAX / n with
 * overload, hold, range, function and prefix changes, the charge counter, the rows of the session
 * log, the trend, the block in the USB drive's sector buffer (header, loss in drive mode, garbage),
 * the picture (the stock screen covered, every text inside the screen and clear of the others, in
 * the real font widths), the keys read from the key scan's state, and that Meter screen = Stock,
 * safe mode, a block that is not set up and the other modes leave everything as it was.
 * Section 29: strip mode (fw/strips.c, step 4) against a model of the patched set_pixel, of the
 * stock scope renderer and of the picture port: the frame in four strips equal to the stock
 * picture, no frame while nothing changes, the freed area and its generation, `:DECode X`, the
 * report's st= figures, a theme change (a frame, its registers first), the System list's row
 * "Screen memory", and that safe mode clears the switch.
 * Section 30: the multimeter in one line for the PC (`:DECode? M`, step 5): the command form (the text
 * behind "? " in the argument buffer; `:DECode?` and `:MEMory? W` as before), every field in every
 * function, overload, hold, the frozen reading, the reading counter and the frame word, the stock
 * screen, drive mode, safe mode, a block of garbage, and that the line is ASCII.
 * Section 31: the long event list (step 6, stage A): the two stores behind one interface (a whole
 * DMX frame and the longest RDM message, synthetic), equal results for every capture that fits the
 * short list, strips off (the short list, the freed area untouched), strips on (the area's first
 * 8192 bytes, sample positions), paging through every slot, the hunt and the log, the area lost in
 * every way it can be ("decode again"), the report's lines and its bound, a host that does not read.
 * Section 32: DMX at 500 kSa/s and 250 kSa/s on the scope's path (step 6, stage B): the low-rate decoders
 * on the record in the freed area give the reference's events (data/lowrate_expected.txt; the decoders
 * themselves: test_lowrate.c), uncertain bytes are marked and counted and are no errors, strips off says
 * so, and what the streaming decoder read before it still reads.
 */
#include <math.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* ---- fake firmware (replaces fw_api.h) -------------------------------------------------- */
#define FW_API_H
static uint32_t f_scpi_spare;                            /* 0x20001934: a word of the stock .bss that the stock firmware never uses */
#define FW_SCPI_SPARE     (f_scpi_spare)
#define FA_WRITE          0x02
#define FA_OPEN_ALWAYS    0x10
#define FA_CREATE_ALWAYS  0x08
#define REGION_TITLE      0x1F
#define REGION_KEY(k)     (0x21 + (k))
#define STR_RAW           0xBC
#define STR_SAVE          6

static int8_t sig[2][8000];                              /* the stored acquisition, raw codes */
static int fifo_pos[2];
static uint32_t fifo_n = 8000;                           /* samples of the readout window */
static int32_t fifo_start;                               /* ... and its first sample, relative to the record */
static unsigned n_windows;                               /* fw_fpga_window calls, and the last one's arguments */
static uint32_t win_start_arg, win_count_arg;
static char f_scpi_arg[40];                              /* 0x20000AE1: a set's argument, or the text after "? " */
/* The FPGA's capture memory: the record (sig) and, outside it, other data that differs from place to
 * place and between the channels, so that a window read can be checked sample for sample. */
/* Section 31: a record longer than the scope's 8000 samples, so that a whole 513-byte DMX frame at
 * 4 samples a bit goes through the real decode path: while deep_n is set, CH1 is deep[0..deep_n). */
static int8_t deep[64000];
static unsigned deep_n;
static int8_t mem_at(int c, int32_t p)
{
    if (deep_n)
        return c == 0 && p >= 0 && (uint32_t)p < deep_n ? deep[p] : 0;
    return p >= 0 && p < 8000 ? sig[c][p] : (int8_t)(p * 7 + c * 31 + 5);
}
#define SINGLE_SKEW 312                                  /* what a one-register readout is off by */
static unsigned n_skewed;                                /* samples handed out from the skewed record */
static unsigned n_fpga_writes, n_draws, n_flush, n_settle, n_update, n_sweeps, n_acq_apply;
#define MAXD 96                                          /* draw calls kept per frame (the checks of sections 1..27 look at the first 48) */
static char drawn[MAXD][64];                             /* text of the last frame's draw calls */
static int drawn_x[MAXD], drawn_y[MAXD];                 /* ... and where */
/* Two spare bytes of the stock settings structure (0x20001E4C / 0x20001E4D): the stock firmware
 * saves and loads them with the whole structure (1:/system/table.bin) and never looks at them. */
static uint8_t f_set_theme, f_set_style;
#define FW_SET_THEME       (f_set_theme)
#define FW_SET_STYLE       (f_set_style)
static unsigned delay_total;                             /* ms asked of fw_delay_ms */
static void f_delay(int ms) { delay_total += (unsigned)ms; }
static int f_race, f_raced;                              /* the fake FPGA's race after the mode write (f_write_reg, f_read_reg) */
static unsigned delay_at_mode;
static char reply[16384];
static unsigned reply_n;
static unsigned n_reply_calls;                           /* packets handed to the stock reply routine */
static int reply_host_dead;                              /* the host takes no packet: each one costs the stock send's 92 ms and is lost */
static uint8_t fifo_reg[2] = {0x4B, 0x4C};
static uint32_t depth_table[2] = {4000, 8000};
static uint8_t f_depth_idx = 1, f_rate_idx = 13, f_mode, f_menu_dirty, f_usb_hid = 1, f_scpi_query;
static uint8_t f_menu_cur = 6, f_menu_visible = 1;      /* the firmware's current menu and its visible flag */
static char labels[6][24];                               /* last text per label region 0x1F..0x24 */
static uint8_t key_redraw[4], key_enabled[4];
static uint32_t f_ms = 100000;
static int f_stopped = 1;
static uint8_t ch_on[2] = {1, 1}, ch_coupling[2];
static int16_t ch_pos[2];
static uint32_t ch_vdiv[2][2] = {{0, 0x3FF00000u}, {0, 0x3FF00000u}};   /* 1.0 V/div */
static uint32_t win_start = 1000;
static float win_spc = 20.0f;
static int32_t win_c0 = 0, win_c1 = 299;
static uint32_t gen_table_ok;
static uint32_t fil[1033];                               /* FIL header + 4 KB buffer */
static char dmm_value[10] = "1.234", dmm_unit[8] = " V";
static uint8_t dmm_func = 2, dmm_hold;
/* What else the meter screen (fw/meter.c) reads of the multimeter: the index of the range label, auto /
 * manual, REL and its reference text, the V / mV and A / mA selections, the word the parser sets for
 * every frame it takes (0x20001970; no stock code reads it), the 16 big digit glyphs; the last spare
 * settings byte (0x20001E4F; the tests of sections 1..27 run with 1 = Stock, as they were written);
 * and the USB mass-storage sector buffer 0x2000E8D4 (4096 bytes, at 4 mod 8) between canaries. */
static uint8_t dmm_range = 2, dmm_auto = 1, dmm_rel, dmm_vsel = 1, dmm_asel = 2, f_set_meter = 1;
static uint32_t dmm_frame;
static char dmm_rel_text[12];
static uint8_t dmm_digits[16 * 350];
static uint64_t msc_mem[8 + 513 + 8];
#define FW_MSC_BUF         ((uint8_t *)(msc_mem + 8) + 4)
#define FW_MSC_BUF_N       4096u

static unsigned n_requests;                              /* readout requests (FPGA 0x3A = 1) */
static int readout_mode, reg_4d;                         /* last values written to FPGA 0x39 and 0x4D */
static int reg_26 = -1;                                  /* ... and to 0x26, the roll flag (-1: never written) */
static unsigned n_mode_writes, n_26_writes;              /* writes of 0x39 and of 0x26 */
static int f_reg_3c = 3, f_reg_3e = 1, f_reg_3f = 1234, f_reg_49 = 1;   /* what the fake reads back from 0x3C, 0x3E, 0x3F, 0x49 */
static unsigned n_pal;                                   /* writes to the palette registers 0xC0..0xCD */
static int pal_reg, pal_val;                             /* ... the last one */
static uint8_t pal_log_reg[64];                          /* ... and all of them since counters_reset() */
static uint16_t pal_log_val[64];
static uint16_t gen_table[8192];                         /* the generator's waveform table (FPGA 0x84, from address 0) */
static unsigned gen_n, n_gen_program;                    /* samples written; times the stock table was asked back */
static uint32_t gen_step_w[3], gen_mode_w;                /* the last DDS step words (0x80..0x82), 1 + the last 0x8B */

/* Fake time for the USB tests: a FIFO read and a look at the USB busy flag take a while, and a
 * packet handed to the USB core is on the bus for host_flight_ns before the host has it. The 1 ms
 * tick FW_MS follows only while tick_runs is set (the rest of this file sets f_ms by hand). */
#define READ_NS   250u
#define POLL_NS   500u
#define FLIGHT_NS 60000u
static uint64_t now_ns;
static uint32_t ns_in_ms;
static int tick_runs;
static void host_poll(void);
static void spend(unsigned ns);
static int usb_armed;                                    /* a packet waits for the host */
static unsigned reads_in_flight;                         /* register reads made while one did */

/* strip mode: the picture push (FPGA register 2 = 1 ... 0), the halfwords sent to the picture port,
 * and a text routine that paints (a box per character) through the fake set_pixel */
static unsigned n_port, n_push_open, n_push_close, port_at_open, port_at_close, pal_at_open;
static int text_paints;
static void model_set_pixel(int y, int x, unsigned colour, uint8_t *buf);

static int buzz_state;                                   /* FPGA 0xAB, the buzzer: what was last written; the "on" writes */
static unsigned n_buzz_on, n_buzz_writes;
static void f_write_reg(int reg, int v)
{
    n_fpga_writes++;
    if (reg == 0xAB) {
        n_buzz_writes++;
        n_buzz_on += v == 1 && buzz_state != 1;
        buzz_state = v;
    }
    if (reg == 2 && v == 1) {
        n_push_open++;
        port_at_open = n_port;
        pal_at_open = n_pal;
    }
    if (reg == 2 && v == 0) {
        n_push_close++;
        port_at_close = n_port;
    }
    if (reg == 0x39) {
        readout_mode = v;
        n_mode_writes++;
        delay_at_mode = delay_total;                     /* (the race of step 16: f_race) */
    }
    if (reg == 0x26) {
        reg_26 = v;
        n_26_writes++;
    }
    if (reg == 0x4D)
        reg_4d = v;
    if (reg == 0x3A && v) {
        fifo_pos[0] = fifo_pos[1] = -2;                  /* two throwaway reads, then the record */
        n_requests++;
        f_raced = f_race && delay_total == delay_at_mode;   /* the mode was written and nothing waited: out of step */
    }
    if (reg >= 0xC0 && reg <= 0xCD) {
        if (n_pal < 64) {
            pal_log_reg[n_pal] = (uint8_t)reg;
            pal_log_val[n_pal] = (uint16_t)v;
        }
        n_pal++;
        pal_reg = reg;
        pal_val = v;
    }
    if (reg == 0x83)
        gen_n = 0;
    if (reg == 0x84 && gen_n < 8192)
        gen_table[gen_n++] = (uint16_t)v;
    if (reg >= 0x80 && reg <= 0x82)                      /* the DDS step, three 16-bit words (step 53) */
        gen_step_w[reg - 0x80] = (uint32_t)v;
    if (reg == 0x8B)
        gen_mode_w = (uint32_t)v + 1u;
}
/* The race of step 16 (seen on the scope on 2026-12-01: one stopped capture read hundreds of times
 * came back in about one read of fifty as a single-register read gives it - from sample 312 on, then
 * 312 samples that are no part of it; a wait after the write that enters readout mode ended that).
 * With f_race set the fake FPGA does it whenever a sample request follows that write with no
 * fw_delay_ms between. */
static int f_read_reg(int reg)
{
    if (reg == 0xA4)
        return 1;                                        /* screen readback block ready */
    if (reg == 0x3C || reg == 0x3E || reg == 0x3F || reg == 0x49)   /* status registers: a look pops no sample (step 20) */
        return reg == 0x3C ? f_reg_3c : reg == 0x3E ? f_reg_3e : reg == 0x3F ? f_reg_3f : f_reg_49;
    reads_in_flight += (unsigned)usb_armed;
    spend(READ_NS);
    /* The sample FIFOs as measured on the scope (analysis/NOTES.md, "Generator loopback"): a
     * readout that pops the CH1 and the CH2 register in turn, CH1 first, gets the true record of
     * both. One that pops a single register gets that channel's record from sample 312 on, and
     * then 312 samples that are no part of it (here: the start of the record, inverted). */
    int c = reg == 0x4C, i = fifo_pos[c]++, other = fifo_pos[!c];
    if (i < 0 || (uint32_t)i >= fifo_n)
        return 0;
    if (other == (c ? i + 1 : i) && !f_raced)            /* in step with the other register */
        return (uint8_t)mem_at(c, fifo_start + i);
    n_skewed++;
    uint32_t j = (uint32_t)i + SINGLE_SKEW;
    return j < fifo_n ? (uint8_t)mem_at(c, fifo_start + (int32_t)j) : (uint8_t)~mem_at(c, fifo_start + (int32_t)(j - fifo_n));
}
static void f_nop(void) {}
static void f_gen_program(void) { n_gen_program++; }
static void f_nop_i(int a) { (void)a; }
static void f_settle(int a) { (void)a; n_settle++; }
static void f_window(uint32_t a, uint32_t b)             /* stock FUN_080424BC(start, length): 32 bits each, no clamping */
{
    fifo_start = (int32_t)a;
    fifo_n = b;
    n_windows++;
    win_start_arg = a;
    win_count_arg = b;
}
static void f_write32(int r, uint32_t v) { (void)r; (void)v; n_fpga_writes++; }
static int f_is_stopped(void) { return f_stopped; }
static int f_acq(int a) { (void)a; n_acq_apply++; return 1; }
static int drawn_col[MAXD], drawn_font[MAXD];            /* ... and in which colour index and font */
static void f_draw_text(int x, int y, const char *s, int font, int col, int bg, void *fb)
{
    for (unsigned c = 0; text_paints && s[c]; c++)       /* strip mode's tests: the text as pixels through set_pixel */
        for (int yy = y; yy < y + 12; yy++)
            for (int xx = x + 7 * (int)c; xx < x + 7 * (int)c + 6; xx++)
                model_set_pixel(yy, xx, (unsigned)col, fb);
    (void)bg; (void)fb;
    if (n_draws < MAXD) {
        drawn_font[n_draws] = font;
        snprintf(drawn[n_draws], sizeof drawn[0], "%s", s);
        drawn_x[n_draws] = x;
        drawn_y[n_draws] = y;
        drawn_col[n_draws] = col;
    }
    n_draws++;
}
static void f_draw_label(void *fb, const char *s, int id, int region, int a, int b, int c, int d, int e, int f)
{
    (void)fb; (void)id; (void)a; (void)b; (void)c; (void)d; (void)e; (void)f;
    if (s && strlen(s) > 19)
        printf("FAIL label too long for its 20-byte buffer: '%s'\n", s);
    if (s && region >= 0x1F && region <= 0x24)
        snprintf(labels[region - 0x1F], sizeof labels[0], "%s", s);
}
static uint8_t fbmem[64 + 38400 + 64];
static uint8_t shown_fb[38400];                          /* the display: the last picture that was sent from the framebuffer */
static void f_flush(void *fb)
{
    n_flush++;
    if ((uint8_t *)fb == fbmem + 64)
        memcpy(shown_fb, fb, sizeof shown_fb);
}
/* Advance widths of the stock fonts 0, 1, 3, 4 (characters 0x20..0x7E), read from
 * the V2.5.1 image (font pointers 0x2000049C, width / height tables 0x080488E8 / 0x080488F8): what
 * FUN_08034B54 adds up. Rows for the fonts no text of ours uses are 0. */
static const uint8_t font_w[8][95] = {
    {4, 2, 4, 6, 6, 10, 7, 2, 4, 4, 4, 6, 3, 4, 3, 4, 6, 4, 6, 6, 6, 6, 6, 6, 6, 6, 4, 2, 6, 6, 6, 6, 11, 8, 7, 7, 7, 6, 6, 8, 7, 2, 5, 7, 6, 8, 7, 8, 6, 8, 7, 7, 6, 7, 8, 12, 7, 8, 7, 3, 4, 3, 6, 7, 3, 6, 6, 6, 6, 6, 4, 6, 6, 2, 3, 5, 2, 8, 6, 6, 6, 6, 4, 6, 4, 6, 6, 10, 6, 6, 6, 4, 2, 5, 6},
    {4, 3, 4, 8, 7, 11, 9, 3, 5, 4, 6, 7, 3, 4, 3, 4, 7, 5, 7, 7, 7, 7, 7, 7, 7, 7, 3, 3, 7, 7, 7, 7, 13, 8, 8, 9, 9, 8, 7, 9, 9, 3, 6, 9, 8, 9, 9, 9, 8, 9, 9, 8, 8, 9, 8, 12, 8, 8, 8, 4, 4, 3, 6, 8, 4, 7, 7, 6, 7, 7, 5, 7, 7, 3, 3, 7, 3, 11, 7, 7, 7, 7, 5, 7, 4, 7, 6, 10, 6, 6, 6, 4, 3, 5, 8},
    {0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0},
    {6, 4, 6, 10, 9, 14, 11, 3, 5, 5, 6, 9, 4, 5, 4, 5, 9, 7, 9, 9, 9, 9, 9, 9, 9, 9, 3, 3, 9, 9, 9, 9, 17, 11, 11, 12, 12, 11, 10, 12, 11, 3, 8, 11, 9, 13, 11, 12, 11, 12, 11, 11, 10, 11, 11, 16, 12, 10, 10, 5, 5, 4, 8, 10, 4, 9, 9, 8, 9, 9, 5, 9, 8, 3, 3, 9, 3, 13, 8, 9, 9, 9, 6, 8, 5, 8, 8, 12, 8, 8, 8, 6, 3, 6, 9},
    {8, 6, 8, 14, 13, 21, 16, 4, 8, 8, 10, 14, 5, 8, 5, 8, 13, 10, 13, 13, 13, 13, 13, 13, 13, 13, 5, 5, 13, 13, 13, 13, 24, 16, 16, 17, 17, 16, 15, 18, 16, 5, 11, 17, 13, 18, 16, 19, 16, 19, 17, 16, 15, 16, 16, 24, 16, 17, 15, 6, 8, 7, 12, 14, 6, 13, 14, 12, 13, 13, 8, 13, 13, 5, 5, 13, 5, 19, 13, 13, 14, 13, 9, 12, 8, 13, 12, 18, 12, 12, 12, 8, 5, 8, 14},
    {0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0},
    {0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0},
    {0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0},
};
/* FUN_08034B54. Sections 1..27 were written against 7 pixels a character; with real_widths set it adds
 * up what the stock routine adds up: the advance of each ASCII glyph, and for a 2-byte character (the
 * Omega of the unit strings) 8, or nothing in font 3. */
static int real_widths;
static unsigned f_text_width(const char *s, int font)
{
    unsigned w = 0;
    if (!real_widths)
        return 7u * (unsigned)strlen(s);
    for (; *s; s++) {
        unsigned c = (uint8_t)*s;
        if (c >= 0xC1) {
            w += font == 3 ? 0u : 8u;
            if (s[1])
                s++;
        } else if (c >= 0x20 && c < 0x7F) {
            w += font_w[font & 7][c - 0x20];
        }
    }
    return w;
}
static void f_putc(int c) { (void)c; }
/* The log file: what was written (all of it, as text), how often it was opened, closed and synced and
 * under which name; f_open_fail makes an open fail with that FatFs error. */
static char log_text[32768], log_name[24];
static unsigned log_len, n_log_open, n_log_close, n_log_sync;
static int f_open_fail;
/* 1:/THEME1.TXT .. THEME8.TXT: their text (NULL = no such file), what was written into them, how often
 * they were read, opened for writing and closed; the slot of the theme file that is open for writing */
static const char *theme_file[8];
static char theme_file_w[8][1024];
static unsigned n_theme_reads, n_theme_opens, theme_read_max;
static int theme_open = -1;
/* 1:/METER.TXT, the sensors' settings: its text (NULL = no such file), what was written, how often it was read and
 * opened for writing; whether it is open for writing */
static const char *meter_file;
static char meter_file_w[1024];
static unsigned n_meter_reads, n_meter_writes;
static int meter_open;
static int theme_file_slot(const char *name)              /* 0..7 for "1:/THEMEn.TXT", else -1 */
{
    return !strncmp(name, "1:/THEME", 8) && name[8] >= '1' && name[8] <= '8' && !strcmp(name + 9, ".TXT") ? name[8] - '1' : -1;
}
static int f_open(void *f, const char *name, int mode)
{
    (void)f;
    if (!strcmp(name, "1:/METER.TXT")) {
        if (!(mode & FA_CREATE_ALWAYS) || !(mode & FA_WRITE))
            printf("FAIL the settings file opened with mode %02X\n", mode);
        meter_open = 1;
        n_meter_writes++;
        meter_file_w[0] = 0;
        meter_file = meter_file_w;
        fil[0] = 0x2000C7DC; ((uint8_t *)fil)[6] = FA_WRITE; fil[4] = 9; fil[7] = 9;
        return 0;
    }
    if (theme_file_slot(name) >= 0) {
        if (!(mode & FA_CREATE_ALWAYS) || !(mode & FA_WRITE))
            printf("FAIL a theme file opened with mode %02X\n", mode);
        theme_open = theme_file_slot(name);
        n_theme_opens++;
        theme_file_w[theme_open][0] = 0;                 /* (created anew: empty) */
        theme_file[theme_open] = theme_file_w[theme_open];
        fil[0] = 0x2000C7DC; ((uint8_t *)fil)[6] = FA_WRITE; fil[4] = 9; fil[7] = 9;
        return 0;
    }
    n_log_open++;
    snprintf(log_name, sizeof log_name, "%s", name);
    if (f_open_fail)
        return f_open_fail;
    fil[0] = 0x2000C7DC; ((uint8_t *)fil)[6] = FA_WRITE; fil[4] = 2; fil[7] = 3;
    return 0;
}
static int f_lseek(void *f, uint32_t o) { (void)f; (void)o; return 0; }
static int f_wr(void *f, const void *b, unsigned n, unsigned *bw)
{
    (void)f;
    if (meter_open) {
        size_t have = strlen(meter_file_w);
        if (have + n < sizeof meter_file_w) {
            memcpy(meter_file_w + have, b, n);
            meter_file_w[have + n] = 0;
        }
        *bw = n;
        return 0;
    }
    if (theme_open >= 0) {
        size_t have = strlen(theme_file_w[theme_open]);
        if (have + n < sizeof theme_file_w[0]) {
            memcpy(theme_file_w[theme_open] + have, b, n);
            theme_file_w[theme_open][have + n] = 0;
        }
        *bw = n;
        return 0;
    }
    if (log_len + n < sizeof log_text) {
        memcpy(log_text + log_len, b, n);
        log_len += n;
        log_text[log_len] = 0;
    }
    *bw = n;
    fil[3] += n;
    return 0;
}
static int f_sync(void *f) { (void)f; n_log_sync++; return 0; }
static int f_close(void *f)
{
    (void)f;
    if (meter_open)
        meter_open = 0;
    else if (theme_open >= 0)
        theme_open = -1;
    else
        n_log_close++;
    fil[0] = 0;
    return 0;
}
static void f_reply(const void *b, unsigned n)
{
    n_reply_calls++;
    if (reply_host_dead) {                               /* the stock send gives up after about 92 ms (10^6 spins); the 1 ms tick runs meanwhile */
        f_ms += 92;
        return;
    }
    if (reply_n + n < sizeof reply) {
        memcpy(reply + reply_n, b, n);
        reply_n += n;
        reply[reply_n] = 0;
    }
}

/* ---- fake USB IN endpoint and host -------------------------------------------------------
 * The stock firmware sends one packet of at most 64 bytes at a time (analysis/usb_speed.md 1.1).
 * "Arm" = FUN_080437DC: it copies the data to packet memory and makes the packet valid before it
 * returns. Once the host has taken the packet the USB interrupt clears the busy flag 0x2000061C,
 * which the sender set to 2 before arming. Here the host takes an armed packet host_flight_ns
 * after the arm, as long as it still wants packets (host_quota). */
static uint8_t  usb_pm[64];                              /* packet memory */
static unsigned usb_pm_n;
static uint64_t usb_t_arm;
static uint8_t  usb_busy;                                /* the busy flag: 2 = armed, 0 = taken */
static int      host_quota = -1;                         /* packets the host still takes; -1 = all */
static unsigned host_flight_ns = FLIGHT_NS;
static uint8_t  host_rx[70000];                          /* what the host received */
static unsigned host_n, host_pkts, host_len[1100];        /* ... bytes, packets, each packet's length */
static unsigned usb_arms, usb_overruns, usb_bad_args;    /* arms; arms over a packet in flight; wrong arguments */
static unsigned usb_polls;                               /* looks at the busy flag */
static unsigned usb_timeouts;                            /* stock send only: packets it gave up on */
static int      usb_dev_obj;
static void    *usb_dev = &usb_dev_obj;                  /* the device pointer at 0x20000014 */

static void host_poll(void)
{
    if (!usb_armed || !host_quota || now_ns - usb_t_arm < host_flight_ns)
        return;
    if (host_n + usb_pm_n <= sizeof host_rx)
        memcpy(host_rx + host_n, usb_pm, usb_pm_n);
    host_n += usb_pm_n;
    if (host_pkts < 1100)
        host_len[host_pkts] = usb_pm_n;
    host_pkts++;
    usb_armed = 0;
    usb_busy = 0;                                        /* the USB interrupt (class handler 0x080301F6) */
    if (host_quota > 0)
        host_quota--;
}
static void spend(unsigned ns)
{
    now_ns += ns;
    ns_in_ms += ns;
    for (; ns_in_ms >= 1000000u; ns_in_ms -= 1000000u)
        f_ms += (uint32_t)tick_runs;
    host_poll();
}
static uint8_t *usb_tap;                                 /* where f_usb_ep_send copies what it is given (0 = nowhere) */
static unsigned usb_tap_n, usb_tap_max;
static void f_usb_ep_send(void *dev, int ep, const void *b, unsigned n)  /* arm: stock FUN_080437DC */
{
    usb_arms++;
    if (dev != usb_dev || ep != 0x81 || !n || n > 64 || usb_busy != 2)
        usb_bad_args++;
    if (usb_armed)
        usb_overruns++;                                  /* packet memory rewritten under a packet in flight */
    usb_pm_n = n > 64 ? 64 : n;
    memcpy(usb_pm, b, usb_pm_n);                         /* copied before it returns (0x0804382A) */
    if (usb_tap && usb_tap_n + usb_pm_n <= usb_tap_max) { /* (a test that wants what was sent) */
        memcpy(usb_tap + usb_tap_n, b, usb_pm_n);
        usb_tap_n += usb_pm_n;
    }
    usb_armed = 1;
    usb_t_arm = now_ns;
}
static uint8_t *usb_busy_cell(void)                      /* every access to the busy flag */
{
    usb_polls++;
    spend(POLL_NS);
    return &usb_busy;
}
/* The stock blocking send FUN_08030420 / FUN_080302AC: 64-byte pieces, each armed and then waited
 * for (10^6 spins, about 92 ms); a piece the host does not take stays armed, and the next one is
 * written over it. */
static void f_usb_send(const void *b, unsigned n)
{
    const uint8_t *p = b;
    while (n) {
        unsigned m = n < 64 ? n : 64;
        usb_busy = 2;
        f_usb_ep_send(usb_dev, 0x81, p, m);
        if (host_quota && host_flight_ns < 92000000u) {
            spend(host_flight_ns);
        } else {
            spend(92000000u);
            usb_timeouts++;
        }
        p += m;
        n -= m;
    }
}
/* ---- the stock menu system as the list menus of step 2a see it (analysis/stock_menus.md) ----
 * State the stock firmware keeps, the routines the lists call (each logs its call and does to the
 * fake RAM what the stock routine does, refusals and popups included), and a model of the menu part
 * of scope_key_handler 0x0803E4C4 (stock_key_model below, used while stock_menus is set). */
static uint8_t  f_set_menus;                             /* 0x20001E4E: 1 = Stock, else List (a spare settings byte) */
static uint32_t f_menu_timer = 10000;                    /* 0x20000398: Menu Time countdown in ms; the key task reloads it on every key */
static uint8_t  f_factory_keys, f_factory_menu;          /* 0x20002782 (the handler sends every key elsewhere), 0x200004F8 */
static uint8_t  f_focus = 0xEE;                          /* 0x20000501: what the arrows adjust */
static uint8_t  f_sel_ch;                                /* 0x200001CA: the selected channel */
static uint8_t  f_popup, f_popup_on;                     /* 0x2000051F / 0x2000272E: the popup and whether it shows */
static uint32_t f_popup_ms;                              /* 0x2000008C: its countdown; while it runs the popup routine draws the popup */
static uint8_t  f_popup_expired;                         /* 0x20000524: the popup routine has switched the popup off */
static unsigned n_show, n_hide, n_popup_clear;           /* FUN_08010628 calls that switched the layout; FUN_0802FCFC calls */
static unsigned n_soft_dispatch, n_soft_wake, n_factory; /* soft keys that ran a stock menu handler / woke the stock bar; keys taken by the factory mode */
static int      stock_menus;                             /* 1 = f_scope_key runs stock_key_model */
static unsigned n_bar_frames;                            /* display passes that would have drawn the stock bar of menu 0 / 1 / 3 */
static uint8_t  f_trig[4];                               /* 0x20001CD0..3: source, coupling, slope, sweep */
static int32_t  f_level[2][2];                           /* 0x20001CD4: level counts [source][coupling], +-100 */
static uint8_t  ch_bw[2], ch_unit[2], ch_probe_v[2], ch_captured[2] = {1, 1}, ch_vidx[2] = {10, 10};
static int8_t   ch_probe_a[2];
static uint8_t  f_xy, f_probe_edit = 2;                  /* 0x20001D30; 0x20000541: 2 = no user-ratio edit, else its channel */
static int8_t   f_probe_digit;                           /* 0x20000540 */
static char     probe_user[2][15];                       /* 0x2000E854: "1.00000V/A" */
static int32_t  user_val[2] = {100000, 100000};          /* the A-probe ratio R+0x14 in units of 0.00001 V/A */
static uint8_t  f_acq_mode_v, f_refresh_v, f_tb_idx = 19, f_roll;
static uint32_t f_counter;
static int32_t  f_hpos;
static const char *tb_text[37];
static char     calls[512];                              /* the log: "name(args) name(args) " */

static void logc(const char *fmt, ...)
{
    va_list ap;
    size_t n = strlen(calls);
    va_start(ap, fmt);
    vsnprintf(calls + n, sizeof calls - n, fmt, ap);
    va_end(ap);
    n = strlen(calls);
    snprintf(calls + n, sizeof calls - n, " ");
}
static void f_popup_put(int id, int brief)               /* FUN_0801AFE4: 3 s, 1 s for a value popup, or until a key */
{
    f_popup_ms = id >= 0x20 && id <= 0x24 ? 1000 : brief ? 3000 : 10000000;
    f_popup = (uint8_t)id;
    f_popup_on = 1;
}
static void f_popup_set(int id) { f_popup_put(id, 1); }
static void f_popup_clear(void) { f_popup_on = 0; f_popup_ms = 0; n_popup_clear++; }       /* FUN_0802FCFC */
static void f_menu_showhide(int v)                       /* FUN_08010628: acts only on a change, then switches the layout too */
{
    if ((f_menu_visible == 0 && v == 1) || (f_menu_visible == 1 && v == 0)) {
        f_menu_visible = (uint8_t)v;
        if (v)
            n_show++;
        else
            n_hide++;
    }
}
static void f_menu_toggle(int n) { f_menu_showhide(f_menu_cur == n ? f_menu_visible == 0 : 1); }   /* FUN_0801067C */
static void f_trig_apply(void) { logc("trig_apply()"); }                                   /* FUN_08042C5C */
static void f_trig_thresh(int src) { logc("trig_thresh(%d)", src); }                       /* FUN_08021468 */
static void f_trig_redraw(int a) { logc("trig_redraw(%d)", a); }                           /* FUN_08039238 */
static void f_trig_level_step(int n)                     /* FUN_080214B0: clamped, value popup unless at the limit, hides the stock menu */
{
    int32_t *lv = &f_level[f_trig[0] & 1][f_trig[1] & 1];
    logc("trig_level(%d)", n);
    *lv = *lv + n > 100 ? 100 : *lv + n < -100 ? -100 : *lv + n;
    if (*lv + n <= 100 && *lv + n >= -100)
        f_popup_set(0x24);
    f_menu_showhide(0);
}
static const char *f_trig_level_text(void)               /* FUN_0803B474: a static buffer */
{
    static char b[24];
    snprintf(b, sizeof b, "%dmV", 40 * (int)f_level[f_trig[0] & 1][f_trig[1] & 1]);
    return b;
}
static void f_trig_centre(void) { logc("trig_centre()"); f_level[f_trig[0] & 1][f_trig[1] & 1] = 7; }   /* FUN_08042EB0 */
static int f_trig_force(int a) { logc("trig_force(%d)", a); return 0; }                    /* FUN_08015C94 */
static int f_ch_onoff(int ch, int on)                    /* FUN_08012B38 */
{
    logc("ch_onoff(%d,%d)", ch, on);
    if (f_xy) {
        f_popup_set(0x14);
        return 0;
    }
    if (f_stopped == 1 && !ch_captured[ch & 1]) {
        f_popup_set(0x10);
        return 0;
    }
    ch_on[ch & 1] = (uint8_t)on;
    if (!on && ch_on[!(ch & 1)])                         /* off while the other one is on: the selection moves */
        f_sel_ch = !f_sel_ch;
    return 1;
}
static void f_ch_coupling(int ch, int v) { logc("coupling(%d,%d)", ch, v); ch_coupling[ch & 1] = (uint8_t)v; }   /* FUN_0802ED74 */
static void f_ch_bw(int ch, int v) { logc("bw(%d,%d)", ch, v); ch_bw[ch & 1] = (uint8_t)v; }                     /* FUN_0802ECEC */
static void user_text(int ch)                            /* FUN_0802E220(value, ch, 6) */
{
    char t[40];
    snprintf(t, sizeof t, "%d.%05dV/A", (int)(user_val[ch] / 100000), (int)(user_val[ch] % 100000));
    memcpy(probe_user[ch], t, sizeof probe_user[0] - 1);
    probe_user[ch][sizeof probe_user[0] - 1] = 0;
}
static void f_ch_probe_ratio(int ch, int idx)            /* FUN_0802ED9C: the ratio index of the current unit, and the factor from it */
{
    static const int32_t fac[] = {100000, 10000, 1000, 100, 10};
    logc("probe_ratio(%d,%d)", ch, idx);
    ch &= 1;
    if (ch_unit[ch])
        ch_probe_a[ch] = (int8_t)idx;
    else
        ch_probe_v[ch] = (uint8_t)idx;
    user_val[ch] = fac[idx % 5];
}
static void f_ch_probe_key(int ch, int k)                /* FUN_0802F1F8: the stock probe page's keys */
{
    logc("probe_key(%d,%d)", ch, k);
    ch &= 1;
    f_probe_edit = 2;                                    /* it ends a running edit first: FUN_0802E214 = FUN_0802E2D8(2), */
    f_probe_digit = 0;                                   /* which also rewinds the digit (0x0802E2DC) */
    if (k == 0) {
        static const int32_t fac[] = {100000, 10000, 1000, 100, 10};
        ch_unit[ch] = !ch_unit[ch];
        user_val[ch] = fac[(ch_unit[ch] ? ch_probe_a[ch] : ch_probe_v[ch]) % 5];
    } else if (k == 2) {                                 /* text from the value, edit on, first digit */
        user_text(ch);
        f_probe_edit = (uint8_t)ch;
        f_probe_digit = 0;
    }
}
static int f_ch_user_digit(int ch, int n)                /* FUN_080106B0: only while that channel's edit is on */
{
    static const int32_t weight[] = {100000, 10000, 1000, 100, 10, 1};
    logc("user_digit(%d,%d)", ch, n);
    ch &= 1;
    if (f_probe_edit != ch)
        return 0;
    user_val[ch] += n * weight[f_probe_digit < 0 ? 0 : f_probe_digit > 5 ? 5 : f_probe_digit];
    if (user_val[ch] < 1)
        user_val[ch] = 1;
    user_text(ch);
    return 1;
}
static void f_ch_vdiv_step(int ch, int d, int one)       /* FUN_0802392C: index 4..13 */
{
    int v = ch_vidx[ch & 1] + d;
    logc("vdiv(%d,%d,%d)", ch, d, one);
    ch_vidx[ch & 1] = (uint8_t)(v < 4 ? 4 : v > 13 ? 13 : v);
}
static void f_ch_vdiv_done(int ch) { logc("vdiv_done(%d)", ch); }                          /* FUN_0803E3F4 */
static const char *f_ch_vdiv_text(int ch)                /* FUN_08039B34 */
{
    static const char *const t[] = {"?", "?", "?", "?", "10.0mV", "20.0mV", "50.0mV", "100mV", "200mV", "500mV", "1.00V", "2.00V", "5.00V", "10.0V"};
    return t[ch_vidx[ch & 1] < 14 ? ch_vidx[ch & 1] : 0];
}
static void f_ch_pos_step(int ch, int n)                 /* FUN_080126F0 */
{
    logc("pos(%d,%d)", ch, n);
    ch &= 1;
    if (!ch_on[ch]) {
        f_popup_set(0x15 + ch);
        return;
    }
    int v = ch_pos[ch] + n;
    ch_pos[ch] = (int16_t)(v > 100 ? 100 : v < -100 ? -100 : v);
}
static void f_ch_pos_set(int ch, int counts)             /* FUN_080128A0 */
{
    logc("pos_set(%d,%d)", ch, counts);
    ch &= 1;
    if (!ch_on[ch]) {
        f_popup_set(0x15 + ch);
        return;
    }
    ch_pos[ch] = (int16_t)counts;
    f_popup_set(0x20);
}
/* Section 35: with lane_model set the two routines also move the window of a stopped capture as the
 * stock code does it (seen in the emulator on a record taken at 500 us/div, 1 MSa/s, 8K: time base
 * 8..22 = 0.02 .. 800 samples a column, zoomed about the middle of the screen; a count of the
 * position = a column). */
static int lane_model;
static void f_tb_step(int d)                             /* FUN_08020610: past the end = "Limit Reached" */
{
    int v = f_tb_idx + d;
    logc("timebase(%d)", d);
    if (lane_model) {
        static const float spc[] = {0.02f, 0.04f, 0.08f, 0.2f, 0.4f, 0.8f, 2, 4, 8, 20, 40, 80, 200, 400, 800};
        if (v < 8 || v > 22) {
            f_popup_set(0);
            return;
        }
        win_start = (uint32_t)(int32_t)((float)(int32_t)win_start + 150.0f * win_spc - 150.0f * spc[v - 8]);
        win_spc = spc[v - 8];
        f_tb_idx = (uint8_t)v;
        return;
    }
    if (v < 0 || v > 36)
        f_popup_set(0);
    f_tb_idx = (uint8_t)(v < 0 ? 0 : v > 36 ? 36 : v);
}
static void f_hpos_step(int n, int one)                  /* FUN_080167C0: nothing in roll mode while running */
{
    logc("hpos(%d,%d)", n, one);
    if (lane_model)
        win_start = (uint32_t)(int32_t)((float)(int32_t)win_start + (float)n * win_spc);
    if (!(f_roll == 1 && !f_stopped && one == 1))
        f_hpos += n;
}
static const char *f_hpos_text(void)                     /* FUN_0803A39C */
{
    static char b[24];
    snprintf(b, sizeof b, "T:%d.00us", (int)f_hpos * 4);
    return b;
}
static void f_acq_mode(int v) { logc("acq_mode(%d)", v); f_acq_mode_v = (uint8_t)v; }      /* FUN_0800EB0C */
static int f_acq_depth(int v)                            /* FUN_0800EA4C: refused while stopped */
{
    logc("depth(%d)", v);
    if (f_stopped == 1) {
        f_popup_set(0x10);
        return 0;
    }
    f_depth_idx = (uint8_t)v;
    return 1;
}
static void f_xy_mode(int v)                             /* FUN_080247B4: XY on switches both channels on */
{
    logc("xy(%d)", v);
    if (v)
        ch_on[0] = ch_on[1] = 1;
    f_xy = (uint8_t)v;
}
static void f_refresh(int v) { logc("refresh(%d)", v); f_refresh_v = (uint8_t)v; }         /* FUN_0801E6EC */
static void f_redraw_status(void) { logc("status()"); }                                    /* FUN_080391D8 */
/* `:TRIGger:SWEep` setter FUN_0801C800: keyword in its short or long form, forces RUN. (The older
 * tests rely on the capture being there at once, so only the menu model lets the scope run.) */
static int f_set_sweep(const char *s)
{
    n_sweeps++;
    logc("sweep(%s)", s);
    f_trig[3] = !strcmp(s, "AUT") || !strcmp(s, "AUTO") ? 0 : !strcmp(s, "NORM") || !strcmp(s, "NORMAL") ? 1 :
                !strcmp(s, "SING") || !strcmp(s, "SINGLE") ? 2 : f_trig[3];
    f_stopped = !stock_menus;
    return 0;
}
/* ---- the stock Measure / Cursor menu (2) and Save menu (4) as the lists of step 2b see them
 * (analysis/stock_menus.md sections 4 and 6): the stock variables, and every stock routine the
 * rows and the actions call, each logging its call and doing what the stock routine does. */
static void display_pass(void);
void decode_menu_enter(int arg);
static int32_t  f_meas_panel_v;                          /* 0x20001D54: the measurement panel */
static int32_t  f_meas_items[2][12];                     /* 0x20001D58: the items of each channel */
static uint8_t  f_meas_src;                              /* 0x20000250: the channel whose items the stock Add / Del page edits */
static uint8_t  f_meas_cursor_page;                      /* 0x2000C77E == 1: the last key of the stock Measure page was Cursor */
static uint8_t  f_cur_type = 3, f_cur_mode = 2, f_cur_ch, f_cur_sel;   /* 0x20001D51, 0x2000024C, 0x20001D50, 0x20002540 */
static int32_t  f_cur_row[2] = {50, 150}, f_cur_col[2] = {100, 200};   /* 0x20001D40 / 44 (1..199), 0x20001D48 / 4C (0..300) */
static double   f_cur_volt[3];                           /* 0x20002510, 0x20002518, 0x20002530: A, B, |A - B| */
static int64_t  f_cur_time[3];                           /* 0x20002520, 0x20002528, 0x20002538 */
static uint8_t  f_setup_slot, f_ref_src, f_file_type, f_image_name, f_wave_src;   /* 0x200002F4, 0x20002910, 0x200002F5, F7, F8 */
static int8_t   f_ref_slot, f_wave_name;                 /* 0x20002924, 0x200002F6 */
static uint8_t  f_ref_shown[4];                          /* 0x20001DBC */
static uint32_t f_ref_valid[4];                          /* 0x20002914 */
static uint8_t  f_settings[0x1EC + 4];                   /* 0x20001C60: the 0x1EC bytes a setup is, then the spare bytes that are ours */
static uint8_t  f_setup_file[4][0x1EC], f_setup_there[4];/* 1:/system/S<n>.bin */
static int      f_read_error, f_write_error;             /* the drive fails */
static uint8_t  f_scratch[2 + 0x1EC + 2];                /* get_buffer(0) = 0x20002BD2: not word aligned */
static unsigned n_popup_frames;                          /* display passes that had a stock popup together with one of our lists */

static void f_popup_raise(int id, int brief) { logc("popup(%02X,%d)", id, brief); f_popup_put(id, brief); }   /* FUN_0801AFE4 */
static void f_meas_panel(int on)                         /* FUN_0800FFD8: refused in XY mode */
{
    logc("panel(%d)", on);
    if (f_xy)
        f_popup_set(0x1D);
    else
        f_meas_panel_v = on;
}
static void f_meas_item(int item)                        /* FUN_0800FF30: the item of channel 0x20000250; at most 10 on in all */
{
    int n = 0;
    logc("item(%d)", item);
    if (item < 0 || item > 11 || f_meas_src > 1) {
        printf("FAIL the stock item routine was called for item %d of channel %u\n", item, f_meas_src);
        return;
    }
    int32_t *it = &f_meas_items[f_meas_src][item];
    if (*it) {
        *it = 0;
        return;
    }
    for (int c = 0; c < 2; c++)
        for (int i = 0; i < 12; i++)
            n += f_meas_items[c][i] == 1;
    if (n < 10)
        *it = 1;
    else
        f_popup_set(0);
}
static void cur_values(void)                             /* what the two stock routines leave in the value variables */
{
    for (int i = 0; i < 2; i++) {
        f_cur_volt[i] = (100 - f_cur_row[i]) * 0.04;
        f_cur_time[i] = (150 - f_cur_col[i]) * 1000LL;
    }
    f_cur_volt[2] = fabs(f_cur_volt[0] - f_cur_volt[1]);
    f_cur_time[2] = llabs(f_cur_time[0] - f_cur_time[1]);
}
static void f_cursor_rows(int n)                         /* FUN_08013FA8: the horizontal lines (voltage) of the selected cursor */
{
    logc("rows(%d)", n);
    for (int i = 0; i < 2; i++)
        if (f_cur_sel == i || f_cur_sel > 1) {
            int v = f_cur_row[i] + n;
            f_cur_row[i] = v > 199 ? 199 : v < 1 ? 1 : v;
        }
    cur_values();
}
static void f_cursor_cols(int n)                         /* FUN_08013E64: the vertical lines (time) */
{
    logc("cols(%d)", n);
    for (int i = 0; i < 2; i++)
        if (f_cur_sel == i || f_cur_sel > 1) {
            int v = f_cur_col[i] + n;
            f_cur_col[i] = v > 300 ? 300 : v < 0 ? 0 : v;
        }
    cur_values();
}
static const char *f_cursor_volt_text(const void *value, int ch)   /* FUN_0803B694: the value travels in d0 on the scope */
{
    static char b[24];
    double v;
    memcpy(&v, value, sizeof v);
    snprintf(b, sizeof b, "%.2f%c", v, ch_unit[ch & 1] ? 'A' : 'V');
    return b;
}
static const char *f_cursor_time_text(int64_t t)         /* FUN_0803B318 */
{
    static char b[24];
    snprintf(b, sizeof b, "%.3fus", (double)t / 1000.0);
    return b;
}
static void f_redraw_focus(void) { logc("focus()"); }                                      /* FUN_08039350 */
static uint32_t f_crc16(const void *p, unsigned n)       /* FUN_08015C14, as the stock code computes it: not cut to 16 bits */
{
    const int8_t *b = p;
    uint32_t c = 0;
    for (unsigned i = 0; i < n; i++) {
        c ^= (uint32_t)(int32_t)b[i] << 8;
        for (int k = 0; k < 8; k++)
            c = c & 0x8000 ? c << 1 ^ 0x1021 : c << 1;
    }
    return c;
}
static void *f_get_buffer(int k) { return k == 0 ? f_scratch + 2 : (void *)0; }           /* get_buffer 0x0802EB2C */
static int f_file_read(const char *name, void *buf, unsigned n)   /* FUN_0801C048: a FatFs result, 4 = no such file */
{
    int slot = name[11] - '1';
    if (!strcmp(name, "1:/METER.TXT")) {
        size_t len;
        n_meter_reads++;
        if (!meter_file)
            return 4;
        len = strlen(meter_file);
        memcpy(buf, meter_file, len < n ? len : n);
        return 0;
    }
    if (theme_file_slot(name) >= 0) {                    /* a theme file: as much of it as asked for */
        const char *t = theme_file[theme_file_slot(name)];
        size_t len;
        n_theme_reads++;
        if (n > theme_read_max)
            theme_read_max = n;
        if (!t)
            return 4;
        len = strlen(t);
        memcpy(buf, t, len < n ? len : n);
        return 0;
    }
    logc("read(%s,%u)", name, n);
    if (strncmp(name, "1:/system/S", 11) || strcmp(name + 12, ".bin") || slot < 0 || slot > 3 || n != 0x1EC)
        return 6;
    if (!f_setup_there[slot])
        return 4;
    if (f_read_error)
        return 1;
    memcpy(buf, f_setup_file[slot], n);
    return 0;
}
static void f_setup_save(void)                           /* FUN_080409C4 */
{
    uint32_t crc = f_crc16(f_settings, 0x1E8);
    logc("setup_save()");
    memcpy(f_settings + 0x1E8, &crc, 4);
    if (f_write_error || f_setup_slot > 3) {
        f_popup_set(0x0B);
        return;
    }
    memcpy(f_setup_file[f_setup_slot], f_settings, 0x1EC);
    f_setup_there[f_setup_slot] = 1;
    f_popup_set(0x26);
}
static void f_recall_chan(void) { logc("apply_ch()"); }                                    /* FUN_0802F6D4 */
static void f_recall_hori(void) { logc("apply_hori()"); }                                  /* FUN_08027C68 */
static void f_recall_trig(void) { logc("apply_trig()"); }                                  /* FUN_08042E9C */
static void f_recall_meas(void) { logc("apply_meas()"); }                                  /* FUN_0803DABC */
static void f_ref_save(void)                             /* FUN_080407A8 */
{
    logc("ref_save()");
    if (f_ref_src > 1 || f_ref_slot < 0 || f_ref_slot > 3) {
        printf("FAIL the stock reference save ran with source %u, slot %d\n", f_ref_src, f_ref_slot);
        return;
    }
    if (!ch_on[f_ref_src]) {
        f_popup_set(0x15 + f_ref_src);
        return;
    }
    f_ref_shown[f_ref_slot] = 1;
    f_ref_valid[f_ref_slot] = 1;
    f_popup_set(f_write_error ? 0x0B : 0x27);
}
static void f_ref_mask(void) { logc("ref_mask()"); }                                       /* FUN_08033B60 */
static void f_ref_redraw(void) { logc("ref_redraw()"); }                                   /* FUN_080392BC */
static void f_ref_info(int slot) { logc("ref_info(%d)", slot); }                           /* FUN_080391F8 */
static void f_wave_save(int name, int src)               /* FUN_080242C4: draws its two popups itself */
{
    logc("wave_save(%d,%d)", name, src);
    if (name < 0 || name > 3 || src < 0 || src > 1 || f_wave_name != name)
        printf("FAIL the stock wave save ran with name %d (byte %d), source %d\n", name, f_wave_name, src);
    f_popup_put(8, 0);
    display_pass();
    f_popup_set(0x25);
    display_pass();
}
static void f_image_save(int n) { logc("image_save(%d)", n); }                             /* FUN_0803C3B0 */
static char     display_line[64];                        /* the first text of the last frame a routine of ours asked for, */
static unsigned display_shown;                           /* and whether that frame was flushed */
static void f_display(int flush)                         /* FUN_0801858C */
{
    unsigned flushed = n_flush;
    logc("display(%d)", flush);
    display_pass();
    snprintf(display_line, sizeof display_line, "%s", n_draws ? drawn[0] : "");
    display_shown = n_flush != flushed;
}
static void f_menu_show(int n)                           /* FUN_0801067C; only the menu model keeps the state */
{
    if (!stock_menus)
        return;
    logc("menu_show(%d)", n);
    f_menu_toggle(n);
}
static void f_menu_open(int n)                           /* menu_open 0x080412D0: current menu, its enter routine */
{
    if (!stock_menus)
        return;
    logc("menu_open(%d)", n);
    f_menu_cur = (uint8_t)n;
    if (n == 6)
        decode_menu_enter(0);
}
#define fw_popup            f_popup_raise
#define fw_meas_panel       f_meas_panel
#define fw_meas_item        f_meas_item
#define fw_cursor_rows      f_cursor_rows
#define fw_cursor_cols      f_cursor_cols
#define fw_cursor_volt_text f_cursor_volt_text
#define fw_cursor_time_text f_cursor_time_text
#define fw_redraw_focus     f_redraw_focus
#define fw_crc16            f_crc16
#define fw_get_buffer       f_get_buffer
#define fw_file_read        f_file_read
#define fw_setup_save       f_setup_save
#define fw_recall_chan      f_recall_chan
#define fw_recall_hori      f_recall_hori
#define fw_recall_trig      f_recall_trig
#define fw_recall_meas      f_recall_meas
#define fw_ref_save         f_ref_save
#define fw_ref_redraw       f_ref_redraw
#define fw_ref_info         f_ref_info
#define fw_wave_save        f_wave_save
#define fw_image_save       f_image_save
#define fw_display          f_display
#define FW_POPUP_ON         (f_popup_on)
#define FW_POPUP_ID         (f_popup)
#define FW_FOCUS            (f_focus)
#define FW_MEAS_PANEL       (f_meas_panel_v)
#define FW_MEAS_ITEM(ch, i) (f_meas_items[(ch) & 1][(i) % 12])
#define FW_MEAS_SRC         (f_meas_src)
#define FW_CUR_TYPE         (f_cur_type)
#define FW_CUR_MODE         (f_cur_mode)
#define FW_CUR_CH           (f_cur_ch)
#define FW_CUR_SEL          (f_cur_sel)
#define FW_CUR_VOLT(i)      ((const void *)&f_cur_volt[(i) % 3])
#define FW_CUR_TIME(i)      (f_cur_time[(i) % 3])
#define FW_SETUP_SLOT       (f_setup_slot)
#define FW_SETTINGS         (f_settings)
#define FW_SETTINGS_N       0x1ECu
#define FW_REF_SRC          (f_ref_src)
#define FW_REF_SLOT         (f_ref_slot)
#define FW_FILE_TYPE        (f_file_type)
#define FW_WAVE_NAME        (f_wave_name)
#define FW_IMAGE_NAME       (f_image_name)
#define FW_WAVE_SRC         (f_wave_src)

/* ---- the stock System menu (5), the confirmation of its guarded actions, the key matrix and the
 * popup countdown as step 2c sees them (analysis/stock_menus.md 1.3, 1.6 and 7) ---- */
static uint8_t  f_bright = 5, f_backlight = 3, f_menutime = 1, f_shutdown = 3;   /* 0x20001DC0 / C1 / C2 / C4 */
static const uint32_t menu_ms[5] = {5000, 10000, 20000, 30000, 60000};           /* 0x080483F8 */
static uint8_t  f_confirm;                               /* 0x200004F2: bit 0 a confirmation waits, bits 4..7 its soft key */
static uint8_t  f_hilite[4];                             /* 0x200027A7 + 12 k: soft key k is drawn pressed (the scan sets it) */
static uint32_t f_key_raw = 0x3FF;                       /* 0x200000C8: the key matrix as the SysTick scan last saw it */
static const uint16_t key_code[21] = {0x3FF, 0x37B, 0x3BB, 0x3DB, 0x3EB, 0x377, 0x3B7, 0x3D7, 0x3E7, 0x2FF, 0x1FF,   /* 0x200004C8 */
                                      0x3BE, 0x3BD, 0x37E, 0x3DE, 0x3EE, 0x3ED, 0x37D, 0x3DD, 0x35E, 0x3BC};
static uint8_t  f_menu_sub[11];                          /* 0x2000C76D: sub-page of each menu */
static uint32_t f_menu_page[11];                         /* 0x2000C79C: page of each menu */
static uint8_t  f_saved_page;                            /* 0x20000508 */
static uint8_t  f_menu_last5;                            /* 0x2000C787: the last soft key of the System menu's first sub-page */
static char     f_about_model[40] = "HDS2202S", f_about_sn[40] = "2202S2231234", f_about_ver[20] = "V2.5.1";
static char     f_about_ver2[20] = "V9.9.9", f_about_sum2[20] = "sum-text";
static uint8_t  f_about_flags[3];                        /* 0x20001EC8 the checksum as text, EC9 the second version, ECA no model */
static uint32_t f_about_sum = 0x0A2B3C4D;                /* 0x200019E8 */
static void f_brightness(unsigned pct) { logc("bright(%u)", pct); }                        /* FUN_080329F0 */
static void f_backlight_load(void)                       /* FUN_0804046C: indexes its table with the byte */
{
    logc("backlight_load(%u)", f_backlight);
    if (f_backlight > 3)
        printf("FAIL the stock backlight reload ran with index %u\n", f_backlight);
}
static void f_menutime_load(void);
static void f_shutdown_load(void)                        /* FUN_080404D4 */
{
    logc("shutdown_load(%u)", f_shutdown);
    if (f_shutdown > 3)
        printf("FAIL the stock shutdown reload ran with index %u\n", f_shutdown);
}
static void f_usb_apply(void) { logc("usb_apply()"); }   /* FUN_08021E70 */
static void f_menu_subpage(int sub);
static void f_menu_page_set(int page);
static const char *f_str(int id)                         /* the English string table (0x08048D60) */
{
    switch (id) {
    case 0x18: return "XY Mode";
    case 0x89: return "Limit Reached";
    case 0x95: return "Saving waveform...";
    case 0x96: return "Image saved";
    case 0x97: case 0x99: case 0x9A: return "Sucess";
    case 0x9B: return "Save failed";
    case 0x9C: return "Recall failed";
    case 0x9D: return "Recall successful";
    case 0x9E: return "No saved waveform";
    case 0x9F: return "No saved setting";
    case 0xA0: return "Operation is restricted in stop state";
    case 0xA5: return "Channel 1 is off";
    case 0xA6: return "Channel 2 is off";
    case 0xA9: return "Vertical Scale";
    case 0xAA: return "Vertical Position";
    case 0xAB: return "Horizontal Time Base";
    case 0xAC: return "Horizontal Position";
    case 0xAE: return "Trigger level";
    case 0xA7: return "Shutdown...";
    case 0xA8: return "Multimeter is initializing...";
    case 0xAF: return "Please make sure to connect correctly";
    case 0xB0: return "Press <F2> to execute";
    case 0xB1: return "otherwise press the Return key";
    case 0xB2: return "Low Battery";
    case 0xB3: return "Restart the machine";
    case 0xB4: return "to start the upgrade";
    case 0xB5: return "XY mode is on, measurement is disabled";
    }
    printf("FAIL stock string %02X was asked for\n", id);
    return "?";
}
#define FW_STR(id)          (f_str(id))
#define FW_SET_BRIGHT       (f_bright)
#define FW_SET_BACKLIGHT    (f_backlight)
#define FW_SET_MENUTIME     (f_menutime)
#define FW_SET_SHUTDOWN     (f_shutdown)
#define fw_brightness       f_brightness
#define fw_backlight_load   f_backlight_load
#define fw_menutime_load    f_menutime_load
#define fw_shutdown_load    f_shutdown_load
#define fw_usb_apply        f_usb_apply
#define FW_MENU_RELOAD      (menu_ms[f_menutime < 5 ? f_menutime : 0])
#define FW_ABOUT_MODEL      (f_about_flags[2] ? "" : (const char *)f_about_model)
#define FW_ABOUT_SN         ((const char *)f_about_sn)
#define FW_ABOUT_VER        ((const char *)(f_about_flags[1] ? f_about_ver2 : f_about_ver))
#define FW_ABOUT_SUM_TEXT   (f_about_flags[0] ? (const char *)f_about_sum2 : (const char *)0)
#define FW_ABOUT_SUM        (f_about_sum)
#define FW_CONFIRM          (f_confirm)
#define fw_menu_subpage     f_menu_subpage
#define fw_menu_page        f_menu_page_set
#define FW_KEY_RAW          (f_key_raw)
#define FW_KEY_CODE(k)      (key_code[(k) % 21])
#define FW_KEY_HILITE(k)    (f_hilite[(k) & 3])
#define FW_POPUP_MS         (f_popup_ms)

static void f_update(void) { n_update++; }
static unsigned n_reboot;                                /* jumps to the bootloader (returns here, not on the scope) */
void patch_reboot(void) { n_reboot++; }
static uint8_t  f_key_latch;                             /* the key the stock scan sees down */
static uint32_t f_key_hold, f_key_slot = 100, f_key_first;   /* its arrow pacing (FUN_0803A5CC) */
static uint8_t  f_key_remote;                            /* 0x20000500: a key left for the key task by :PRACTISE:KEYSET */
#define FW_KEY_LATCH       (f_key_latch)
#define FW_KEY_HOLD_MS     (f_key_hold)
#define FW_KEY_SLOT        (f_key_slot)
#define FW_KEY_FIRST       (f_key_first)
#define FW_KEY_REMOTE      (f_key_remote)
/* The stock arrow pacing FUN_0803A5CC(release): how many steps this arrow event makes. 1 at once
 * for a new press, then nothing until the key has been down 0.6 s, then 1 / 3 / 5 per 100 ms where
 * the target allows repeats (DAT_20000490). The scan calls it with 1 when it sees the release. */
static int stock_arrows;                                 /* 1 = the fake stock handlers below pace arrows with it */
static int repeat_ok = 1;
static int arrow_events, arrow_steps, last_arrow_step;   /* arrows the stock handlers got, steps they made */
static int stock_pacing(int release)
{
    uint32_t slot = f_key_hold / 100;
    if (release) {
        f_key_hold = 0;
        f_key_slot = 100;
        f_key_first = 0;
        return 0;
    }
    if (f_key_slot == slot)
        return 0;
    f_key_slot = slot;
    if (slot < 5 && !f_key_first) {
        f_key_hold = 1;
        f_key_first = 1;
        return 1;
    }
    return !repeat_ok ? 0 : slot > 12 ? 5 : slot > 8 ? 3 : slot > 5 ? 1 : 0;
}
static void stock_arrow(int k)
{
    if (stock_arrows && k >= 11 && k <= 14) {
        arrow_events++;
        last_arrow_step = stock_pacing(0);
        arrow_steps += last_arrow_step;
    }
}
static unsigned n_keys;                                  /* keys that reached the stock handler */
static int arrow_model;                                  /* 1 = the menu model's arrows adjust the trace and raise the stock popups */
static int last_key;
/* The menu part of scope_key_handler 0x0803E4C4 (decompile, analysis/stock_menus.md 1.3): what each
 * key does to the current menu, its visible flag, the arrow focus, the selected channel and the
 * popup. Mode and Auto run the display task from inside the handler. */
static void display_pass(void);
/* The stock System menu, sub-page 0 (menu5_sub0_key 0x080224DC, menu5_sub0_enter 0x08022B2C): page
 * 1/2 Display | System | Default setting | 1/2, page 2/2 USB | Default | Auto Calibration | 2/2. The
 * three guarded keys raise their popup and ask for the same key again (0x200004F2); the second press
 * runs the routine, logged here as defaults() / factory() / calibrate(). */
static int      sys_model;                               /* 1 = the soft keys check their enable flags, as the stock handler does */
static unsigned n_sys_bar_frames;                        /* display passes that drew the stock System bar in scope mode */
static void f_menu_subpage(int sub)                      /* FUN_080412F4: of the current menu; the page to go back to := its page */
{
    logc("subpage(%d)", sub);
    f_menu_sub[f_menu_cur % 11] = (uint8_t)sub;
    f_saved_page = (uint8_t)f_menu_page[f_menu_cur % 11];
}
static void f_menu_page_set(int page) { logc("page(%d)", page); f_menu_page[f_menu_cur % 11] = (uint32_t)page; }   /* FUN_08041318 */
static void f_menutime_load(void)                        /* FUN_0804049C */
{
    logc("menutime_load(%u)", f_menutime);
    if (f_menutime > 4)
        printf("FAIL the stock menu time reload ran with index %u\n", f_menutime);
    f_menu_timer = menu_ms[f_menutime % 5];
}
static void menu5_enter(void)                            /* F3 is off on page 2/2 in multimeter mode only */
{
    key_enabled[0] = key_enabled[1] = key_enabled[3] = 1;
    key_enabled[2] = f_menu_page[5] == 0 || f_mode != 2;
}
static void menu5_key(int k)
{
    if (f_menu_sub[5]) {                                 /* the Display / System sub-pages: not modelled */
        logc("sub1(%d)", k);
        return;
    }
    if (f_menu_page[5] == 0) {
        if (k <= 1) {
            f_menu_sub[5] = 1;
        } else if (k == 2) {
            f_popup_put(4, 0);
            if (!(f_confirm & 1)) {
                f_confirm = 0x21;
            } else {
                logc("defaults()");
                f_popup_put(5, 1);
                display_pass();
                f_confirm = 0;
            }
        } else {
            f_menu_page[5] = 1;
        }
    } else if (k == 0) {
        f_usb_hid = f_usb_hid == 0;
        logc("usb_apply()");
    } else if (k == 1) {
        f_popup_put(6, 0);
        if (!(f_confirm & 1)) {
            f_confirm = 0x11;
        } else {
            logc("factory()");
            f_popup_put(7, 1);
            f_confirm = 0;
        }
    } else if (k == 2) {
        if (f_mode == 0) {
            f_popup_put(1, 0);
            if (!(f_confirm & 1)) {
                f_confirm = 0x21;
            } else {
                f_popup_put(2, 0);
                display_pass();
                logc("calibrate()");
                f_popup_put(3, 1);
                f_confirm = 0;
            }
        }
    } else {
        f_menu_page[5] = 0;
    }
}
static void stock_key_model(int k)
{
    if (f_factory_keys == 1) {                           /* 0x20002782: every key goes to FUN_08019618 */
        n_factory++;
        return;
    }
    switch (k) {
    case 1: case 2: case 3: case 4:
        f_popup_clear();
        if (f_menu_visible == 1) {
            if (f_menu_cur == 5 && sys_model) {          /* the stock handler: only a key that is enabled; then FUN_0802E830(5) */
                if (key_enabled[k - 1] == 1) {
                    n_soft_dispatch++;
                    f_menu_last5 = (uint8_t)(k - 1);
                    menu5_key(k - 1);
                    menu5_enter();
                    memset(f_hilite, 0, sizeof f_hilite);
                }
                break;
            }
            n_soft_dispatch++;
        } else if (f_menu_cur != 7) {                    /* the press only wakes the bar */
            f_menu_showhide(1);
            n_soft_wake++;
        }
        break;
    case 5:                                              /* Mode: scope -> multimeter, its menu shown */
        f_popup_clear();
        f_mode = 2;
        f_menu_cur = 7;
        f_menu_showhide(1);
        display_pass();
        break;
    case 6:                                              /* CH: again = the other channel */
        f_popup_clear();
        if (f_menu_cur == 1 && f_menu_visible == 1) {
            f_sel_ch = !f_sel_ch;
        } else {
            f_menu_cur = 1;
            f_focus = 1;
        }
        f_popup_set(ch_on[f_sel_ch & 1] ? 0x17 : 0x15 + f_sel_ch);
        f_menu_showhide(1);
        break;
    case 7:                                              /* Hori: again = hide */
        f_popup_clear();
        f_menu_toggle(3);
        f_popup_set(ch_on[f_sel_ch & 1] ? 0x18 : 0x15 + f_sel_ch);
        f_menu_cur = 3;
        f_focus = 3;
        break;
    case 8:                                              /* Back on sub-page 0: hide */
        f_popup_clear();
        f_menu_showhide(0);
        break;
    case 9:                                              /* System: menu_open(5) runs its enter routine */
        f_popup_clear();
        f_menu_toggle(5);
        f_menu_cur = 5;
        if (sys_model)
            menu5_enter();
        break;
    case 10:
        f_popup_clear();
        f_menu_toggle(4);
        f_menu_cur = 4;
        break;
    case 15:                                             /* Measure: the arrows go to the cursors if its Cursor page was the last one */
        f_popup_clear();
        f_menu_toggle(2);
        f_menu_cur = 2;
        if (f_meas_cursor_page)
            f_focus = 2;
        break;
    case 16:                                             /* Auto: hide, draw, autoset */
        f_popup_clear();
        f_menu_showhide(0);
        display_pass();
        break;
    case 17:                                             /* Trigger: again = hide */
        f_popup_clear();
        f_menu_toggle(0);
        f_menu_cur = 0;
        f_popup_set(ch_on[f_sel_ch & 1] ? 0x19 : 0x15 + f_sel_ch);
        f_focus = 0;
        break;
    case 18:
        f_popup_clear();
        f_stopped = !f_stopped;
        break;
    case 11: case 12: case 13: case 14:
        /* The stock arrow handlers (FUN_08030AA8 / 0803069C / 080308BC / 080309B0), by what the
         * arrows adjust (0x20000501): a step changes the quantity and raises its value popup, or the
         * routine says why it cannot. Only with arrow_model set, and paced by stock_arrow above. */
        if (arrow_model && last_arrow_step) {
            int n = last_arrow_step, sign = k == 11 || k == 13 ? 1 : -1, ch = f_sel_ch & 1;
            uint8_t tb = f_tb_idx;
            if (f_focus == 0 && k <= 12) {
                f_trig_level_step(sign * n);
            } else if (f_focus == 0) {
                f_popup_clear();
            } else if (f_focus == 1 && k <= 12) {
                f_ch_pos_step(ch, sign * n);
                if (ch_on[ch])
                    f_popup_set(0x20);
            } else if (f_focus == 1 && ch_on[ch]) {
                f_ch_vdiv_step(ch, sign, 1);
                f_ch_vdiv_done(ch);
                f_popup_set(0x21);
            } else if (f_focus == 1) {
                f_popup_set(0x15 + ch);
            } else if (f_focus == 3 && k <= 12) {
                f_tb_step(sign);
                if (f_tb_idx != tb)
                    f_popup_set(0x23);
            } else if (f_focus == 3) {
                f_popup_clear();
                f_hpos_step(sign * n, 1);
                f_popup_set(0x22);
            }
        }
        break;
    case 19:                                             /* left + right with the Hori menu current: position 0 */
        if (f_menu_cur == 3)
            f_hpos_step(-f_hpos, 1);
        break;
    case 20:                                             /* up + down with the Channel menu current: position 0, its value popup */
        if (f_menu_cur == 1)
            f_ch_pos_set(f_sel_ch, 0);
        break;
    }
}
static void f_scope_key(int k)
{
    n_keys++;
    last_key = k;
    stock_arrow(k);
    if (stock_menus)
        stock_key_model(k);
}
static unsigned n_gen_keys, n_dmm_keys;                  /* keys for the generator / multimeter handlers */
/* The multimeter's key handler FUN_08035B7C, as far as the meter screen and the System lists can see
 * it: every key but F2 takes the popup off; Run/Stop toggles the display hold (and sends HOLD to the
 * chip); F2 outside the current functions asks for a second press (popup 0x1A, confirmation by F2).
 * System shows the bar (FUN_08010628(1)), toggles it with FUN_0801067C(5) and makes menu 5 current
 * (menu 8 with the factory menu unlocked); Back on a first sub-page makes the multimeter's menu 7
 * current again (menu_open(7)), else one sub-page up; F1..F4 with menu 5 current: its key handler, only
 * with the bar showing and the key enabled. The arrows, CH and Save do nothing. */
static void f_dmm_key(int k)
{
    n_dmm_keys++;
    last_key = k;
    if (k != 2)
        f_popup_clear();
    if (k == 18)
        dmm_hold = !dmm_hold;
    if (k == 9) {
        f_menu_showhide(1);
        if (f_factory_menu == 1) {
            f_menu_cur = 8;
        } else {
            f_menu_toggle(5);
            f_menu_cur = 5;
            menu5_enter();
        }
        return;
    }
    if (k == 8) {
        if (!f_menu_sub[f_menu_cur % 11])
            f_menu_cur = 7;
        else
            f_menu_sub[f_menu_cur % 11]--;
        return;
    }
    if (k >= 1 && k <= 4 && f_menu_cur == 5) {
        if (f_menu_visible == 1 && key_enabled[k - 1] == 1) {
            n_soft_dispatch++;
            menu5_key(k - 1);
            menu5_enter();
        }
        return;
    }
    if (k == 2 && dmm_func != 6 && dmm_func != 7) {
        if (!(f_confirm & 1)) {
            f_popup = 0x1A;
            f_popup_on = 1;
            f_popup_ms = 10000000;
            f_confirm = 0x11;
        } else {
            f_confirm = 0;
            f_popup_clear();
            dmm_func = 7;
        }
    }
}
static void f_gen_key(int k) { n_gen_keys++; last_key = k; stock_arrow(k); }
static unsigned n_redraws;                               /* requests to redraw the plot */
static void f_redraw(void) { n_redraws++; }
static unsigned n_save_label, n_save_key;                /* calls into the stock Save-menu routines */
static void f_save_label(void *fb, int k) { (void)fb; (void)k; n_save_label++; }
static void f_save_key(int k) { (void)k; n_save_key++; }

#define fw_menu_open       f_menu_open
#define fw_menu_show       f_menu_show
#define fw_menu_redraw     f_nop
#define fw_menu_showhide   f_menu_showhide
#define fw_popup_clear     f_popup_clear
#define fw_redraw_status   f_redraw_status
#define fw_trig_apply      f_trig_apply
#define fw_trig_thresh     f_trig_thresh
#define fw_trig_redraw     f_trig_redraw
#define fw_trig_level_step f_trig_level_step
#define fw_trig_level_text f_trig_level_text
#define fw_trig_centre     f_trig_centre
#define fw_trig_force      f_trig_force
#define fw_ch_onoff        f_ch_onoff
#define fw_ch_coupling     f_ch_coupling
#define fw_ch_bw           f_ch_bw
#define fw_ch_probe_key    f_ch_probe_key
#define fw_ch_probe_ratio  f_ch_probe_ratio
#define fw_ch_user_digit   f_ch_user_digit
#define fw_ch_vdiv_step    f_ch_vdiv_step
#define fw_ch_vdiv_done    f_ch_vdiv_done
#define fw_ch_vdiv_text    f_ch_vdiv_text
#define fw_ch_pos_step     f_ch_pos_step
#define fw_ch_pos_set      f_ch_pos_set
#define fw_tb_step         f_tb_step
#define fw_hpos_step       f_hpos_step
#define fw_hpos_text       f_hpos_text
#define fw_acq_mode        f_acq_mode
#define fw_acq_depth       f_acq_depth
#define fw_xy_mode         f_xy_mode
#define fw_refresh         f_refresh
#define FW_SET_MENUS       (f_set_menus)
#define FW_MENU_TIMER      (f_menu_timer)
#define FW_FACTORY_KEYS    (f_factory_keys)
#define FW_FACTORY_MENU    (f_factory_menu)
#define FW_SEL_CH          (f_sel_ch)
#define FW_TRIG_SRC        (f_trig[0])
#define FW_TRIG_COUPLING   (f_trig[1])
#define FW_TRIG_SLOPE      (f_trig[2])
#define FW_TRIG_SWEEP      (f_trig[3])
#define FW_CH_BW(ch)       (ch_bw[(ch) & 1])
#define FW_CH_UNIT(ch)     (ch_unit[(ch) & 1])
#define FW_CH_PROBE_V(ch)  (ch_probe_v[(ch) & 1])
#define FW_CH_PROBE_A(ch)  (ch_probe_a[(ch) & 1])
#define FW_CH_CAPTURED(ch) (ch_captured[(ch) & 1])
#define FW_PROBE_EDIT      (f_probe_edit)
#define FW_PROBE_DIGIT     (f_probe_digit)
#define FW_PROBE_USER(ch)  ((const char *)probe_user[(ch) & 1])
#define FW_ACQ_MODE        (f_acq_mode_v)
#define FW_XY              (f_xy)
#define FW_REFRESH         (f_refresh_v)
#define FW_COUNTER         (f_counter)
#define FW_TB_IDX          (f_tb_idx)
#define FW_TB_TEXT(i)      (tb_text[i])
#define FW_HPOS            (f_hpos)
#define FW_ROLL            (f_roll)
#define fw_draw_label      f_draw_label
#define fw_draw_text       f_draw_text
#define fw_text_width      f_text_width
#define FW_MENU_CUR        (f_menu_cur)
#define FW_MENU_VISIBLE    (f_menu_visible)
#define fw_fpga_write      f_write_reg
#define fw_fpga_read       f_read_reg
#define fw_fpga_wait       f_nop_i
#define fw_fpga_window     f_window
#define fw_fpga_write32    f_write32
#define fw_is_stopped      f_is_stopped
#define fw_acq_apply       f_acq
#define fw_update_arm      f_update
static unsigned n_settings_save, update_at_save, log_at_save;   /* FUN_08047480: table.bin, as the power key saves it */
static void f_settings_save(void);                       /* (below the sources: it looks at S) */
#define fw_settings_save   f_settings_save
#define fw_scope_key       f_scope_key
#define fw_redraw_wave     f_redraw
#define fw_flush           f_flush
#define fw_settle_tick     f_settle
#define fw_uart0_putc      f_putc
#define fw_f_open          f_open
#define fw_f_lseek         f_lseek
#define fw_f_write         f_wr
#define fw_f_sync          f_sync
#define fw_f_close         f_close
#define fw_scpi_reply      f_reply
#define fw_usb_send        f_usb_send
#define fw_usb_ep_send     f_usb_ep_send
#define FW_USB_DEV         (usb_dev)
#define FW_USB_TX_BUSY     (*usb_busy_cell())
#define fw_delay_ms        f_delay
#define fw_set_sweep       f_set_sweep
#define fw_save_key        f_save_key
#define fw_save_enter      f_nop_i
#define fw_save_label      f_save_label
#define fw_ref_mask_update f_ref_mask
#define fw_gen_program     f_gen_program
/* the factory block's internal model (0x20001E8C) and the stock test of it for a generator (FUN_08016D8C:
 * an 'S' after the fourth character and before the '_') */
static char f_model[20] = "HDS2202S_LS";
#define FW_MODEL           ((const char *)f_model)
static uint8_t f_flash[0x80000];                         /* the MCU's internal flash (step 49: :MEMory? F) */
#define FW_FLASH           (f_flash)
#define FW_FLASH_SIZE      0x80000u
static int f_has_generator(void)
{
    for (int i = 0; i < 20 && f_model[i] && f_model[i] != '_'; i++)
        if (f_model[i] == 'S' && i > 3)
            return 1;
    return 0;
}
#define fw_has_generator   f_has_generator
#define FW_SCPI_QUERY      (f_scpi_query)
#define FW_SCPI_ARG        (f_scpi_arg)
static uint8_t f_roll_tb = 24;                           /* 0x20000120: the time base index from which the stock firmware rolls */
#define FW_ROLL_TB         (f_roll_tb)
#define FW_SCPI_SRC_USB    1
#define FW_MODE            (f_mode)
#define FW_DEPTH_IDX       (f_depth_idx)
#define FW_DEPTH_TABLE     (depth_table)
#define FW_FIFO_REG        (fifo_reg)
#define FW_MENU_DIRTY      (f_menu_dirty)
#define FW_KEY_REDRAW(k)   (key_redraw[(k) & 3])
#define FW_KEY_ENABLED(k)  (key_enabled[(k) & 3])
#define FW_FIL             ((void *)fil)
#define FW_FIL_U32(off)    (fil[(off) / 4])
#define FW_FIL_FLAG        (((uint8_t *)fil)[6])
#define FW_FIL_BUF         ((uint8_t *)fil + 36)
#define FW_FATFS           0x2000C7DCu
#define FW_USB_HID         (f_usb_hid)
#define FW_RATE_IDX        (f_rate_idx)
#define FW_MS              (f_ms)
#define FW_CH_ON(ch)       (ch_on[(ch) & 1])
#define FW_CH_POS(ch)      (ch_pos[(ch) & 1])
#define FW_CH_COUPLING(ch) (ch_coupling[(ch) & 1])
#define FW_CH_VDIV_W(ch)   (ch_vdiv[(ch) & 1])
#define FW_WIN_START       (win_start)
#define FW_WIN_SPC         (win_spc)
#define FW_WIN_C0          (win_c0)
#define FW_WIN_C1          (win_c1)
#define FW_REF_SHOWN(i)    (f_ref_shown[(i) & 3])
#define FW_REF_VALID(i)    (f_ref_valid[(i) & 3])
#define FW_GEN_TABLE_OK    (gen_table_ok)
#define FW_DMM_VALUE       (dmm_value)
#define FW_DMM_UNIT        (dmm_unit)
#define FW_DMM_FUNC        (dmm_func)
#define FW_DMM_HOLD        (dmm_hold)
#define FW_DMM_RANGE       (dmm_range)
#define FW_DMM_AUTO        (dmm_auto)
#define FW_DMM_REL         (dmm_rel)
#define FW_DMM_REL_TEXT    (dmm_rel_text)
#define FW_DMM_VSEL        (dmm_vsel)
#define FW_DMM_ASEL        (dmm_asel)
#define FW_DMM_FRAME       (dmm_frame)
/* FUN_0804048C (the reload of the chip's 5-minute timer) and the two signs of the header: FUN_08047194
 * draws the USB sign (white, x 282..288) while a host is there, FUN_08044A8C the battery (its box on the
 * header's slate, x 296..315, y 9..18); each only while its redraw flag is 1, and clears the flag. */
static unsigned n_dmm_alive, n_icon_usb, n_icon_bat;
static uint8_t  f_icon_usb_draw, f_icon_bat_draw, f_usb_sign = 1, f_bat_bars = 2;
static void icon_px(uint8_t *fb, int x, int y, unsigned c)
{
    uint8_t *b = fb + y * 160 + x / 2;
    *b = x & 1 ? (uint8_t)((*b & 0xF0) | c) : (uint8_t)((*b & 0x0F) | c << 4);
}
/* The multimeter from scope mode (step 38): the receive interrupt, the board's power and the 5-minute timer; the stock
 * start and step; the chip's commands, logged ("c0 b0 " = configuration 0, then the byte 0) and acted on as the chip
 * does at once (the real chip says so in its next frame: the step after the stock wait). The stock step takes a frame
 * the test has put up (ms_pend) as the parser does, and only in multimeter mode (n_step_bad counts calls in another). */
static uint32_t f_usart_ctl0, f_dmm_timer;
static uint8_t f_dmm_power;
static unsigned n_dmm_start, n_dmm_step, n_step_bad, n_usart_on, n_usart_off, n_dmm_click;
static char dmm_cmds[256];
static char ms_pend_v[10], ms_pend_u[8];
static int ms_pend;
static void f_dmm_alive(void) { n_dmm_alive++; f_dmm_timer = 300000; }
static void f_dmm_cmd(int n)
{
    size_t l = strlen(dmm_cmds);
    if (l < sizeof dmm_cmds - 8)
        snprintf(dmm_cmds + l, sizeof dmm_cmds - l, "%c%d ", n < 8 ? 'c' : 'b', n < 8 ? n : n - 8);
    switch (n) {
    case 0: case 1: dmm_func = 2; dmm_vsel = (uint8_t)(n == 0); dmm_rel = 0; break;
    case 2: case 3: dmm_func = 7; dmm_asel = (uint8_t)(n == 2 ? 2 : 1); dmm_rel = 0; break;
    case 5: dmm_func = 5; dmm_rel = 0; break;
    case 6: dmm_func = 4; dmm_rel = 0; break;
    case 8:                                              /* SELECT */
        dmm_func = dmm_func == 2 ? 1 : dmm_func == 1 ? 2 : dmm_func == 7 ? 6 : dmm_func == 6 ? 7 : dmm_func == 5 ? 8 : dmm_func == 8 ? 3 : dmm_func == 3 ? 5 : dmm_func;
        dmm_rel = 0;
        break;
    case 10: dmm_rel ^= 1; break;                        /* REL */
    case 11: dmm_auto = 0; dmm_range = (uint8_t)((dmm_range + 1) % 5); break;   /* RANGE */
    case 14: dmm_auto = 1; break;                        /* AUTO */
    }
}
static void f_dmm_step(void)
{
    n_dmm_step++;
    n_step_bad += f_mode != 2;
    if (ms_pend) {
        ms_pend = 0;
        snprintf(dmm_value, sizeof dmm_value, "%s", ms_pend_v);
        snprintf(dmm_unit, sizeof dmm_unit, "%s", ms_pend_u);
        dmm_frame = 1;
    }
}
static void f_dmm_start(int on)
{
    n_dmm_start++;
    if (on == 1) {
        f_dmm_power |= 1;
        delay_total += 500;
        strcat(dmm_cmds, "start ");
        f_dmm_cmd(0);
    }
}
static void f_dmm_click(void) { n_dmm_click++; }
static void f_usart_on(uint32_t u, uint32_t i) { n_usart_on++; if (u == 0x40004400u && i == 0x305u) f_usart_ctl0 |= 0x20u; }
static void f_usart_off(uint32_t u, uint32_t i) { n_usart_off++; if (u == 0x40004400u && i == 0x305u) f_usart_ctl0 &= ~0x20u; }
#define fw_dmm_cmd         f_dmm_cmd
#define fw_dmm_step        f_dmm_step
#define fw_dmm_start       f_dmm_start
#define fw_dmm_click       f_dmm_click
#define fw_usart_int_on    f_usart_on
#define fw_usart_int_off   f_usart_off
#define FW_USART1          0x40004400u
#define FW_USART_RBNE      0x305u
#define FW_USART1_CTL0     (f_usart_ctl0)
#define FW_DMM_POWER       (f_dmm_power)
#define FW_DMM_TIMER       (f_dmm_timer)
static void f_icon_usb(void *fb)
{
    n_icon_usb++;
    if (f_icon_usb_draw == 1 && f_usb_sign)
        for (int y = 8; y <= 19; y++)
            icon_px(fb, 282 + (y * 5) % 7, y, 1);
    f_icon_usb_draw = 0;
}
static void f_icon_bat(void *fb)
{
    n_icon_bat++;
    if (f_icon_bat_draw == 1)
        for (int y = 9; y <= 18; y++)
            for (int x = 296; x <= 315; x++)
                icon_px(fb, x, y, x == 296 || x == 315 || y == 9 || y == 18 ? 1u : x < 298 + 5 * f_bat_bars && y > 10 && y < 17 ? 7u : 3u);
    f_icon_bat_draw = 0;
}
#define fw_dmm_alive       f_dmm_alive
#define fw_icon_usb        f_icon_usb
#define fw_icon_bat        f_icon_bat
#define FW_ICON_USB_DRAW   (f_icon_usb_draw)
#define FW_ICON_BAT_DRAW   (f_icon_bat_draw)
#define FW_DMM_DIGITS      (dmm_digits)
#define FW_SET_METER       (f_set_meter)
#define fw_dmm_key         f_dmm_key


/* ---- strip mode (fw/strip.h, fw/strips.c): the framebuffer, the freed area's head, the stock scope
 * renderer and the picture port. The fake set_pixel is the patched one as fw/strip_pixel.S
 * implements it; the fake renderer paints through it: every pixel with a full redraw asked for, else
 * the plot rows, which the stock renderer draws on every pass, and the top rows after an "event". */
static uint8_t fbmem[64 + 38400 + 64];                   /* the framebuffer between canaries */
#define FW_FB              (fbmem + 64)
static union { uint32_t w[16]; uint8_t b[64 + 28734]; } f_fa;   /* behind the strip buffer: the head, then the area */
#define STRIP_HASH         (f_fa.w[0])
static uint8_t f_redraw_all;                             /* 0x20002618 */
#define FW_REDRAW_ALL      (f_redraw_all)
static void model_set_pixel(int y, int x, unsigned colour, uint8_t *buf)
{
    uint32_t pix = (uint32_t)y * 320u + (uint32_t)x, idx = pix >> 1, lo = 0, hi = 38400;
    uintptr_t tag = (uintptr_t)buf - (uintptr_t)FW_FB;
    if ((tag & 1) && tag <= 25) {
        STRIP_HASH = (STRIP_HASH + (pix << 8 ^ colour)) * 0x9E3779B1u;
        if (tag <= 15) {                                 /* 1, 3 .. 15: the 30-row strips */
            lo = (uint32_t)(tag - 1) / 2 * 4800;
            hi = lo + 4800;
        } else if (tag <= 23) {                          /* 17 .. 23: the 60-row strips */
            lo = (uint32_t)(tag - 17) / 2 * 9600;
            hi = lo + 9600;
        } else {
            hi = 0;                                      /* 25: nothing is drawn */
        }
        buf = FW_FB;
    }
    if (idx >= hi || idx < lo)
        return;
    buf += idx - lo;
    *buf = pix & 1 ? (uint8_t)((*buf & 0xF0) | colour) : (uint8_t)((*buf & 0x0F) | colour << 4);
}
static unsigned n_render, n_render_full;                 /* renderer passes; those that were full redraws */
static uint8_t *render_arg[16];                          /* the pointer each pass got */
static unsigned render_ms, render_scene;                 /* ms a pass takes; what the picture shows */
static int render_ticks;                                 /* 1: the 1 ms tick counts the arrow pacing while a pass renders (40.26) */
static int render_event;                                 /* a redraw flag of a region that is not drawn on every pass */
static uint32_t render_keys[8];
static void f_render(void *fb)
{
    int full = f_redraw_all == 1;
    if (n_render < 8 && render_keys[n_render])
        f_key_raw = render_keys[n_render];
    if (n_render < 16)
        render_arg[n_render] = fb;
    n_render++;
    n_render_full += (unsigned)full;
    for (int y = 0; y < 240; y++)
        if (full || (y >= 20 && y < 200) || (render_event && y < 20))
            for (int x = 0; x < 320; x++)
                model_set_pixel(y, x, ((unsigned)x * 7 + (unsigned)y * 13 + render_scene) % 16, fb);
    f_redraw_all = 0;                                    /* the stock renderer clears the requests */
    render_event = 0;
    f_ms += render_ms;
    if (render_ticks && f_key_hold)
        f_key_hold += render_ms;
}
#define fw_render_scope    f_render
static unsigned n_wdt;
static void f_wdt(void) { n_wdt++; }
#define fw_wdt_kick        f_wdt
static uint16_t port_words[19200];                       /* halfwords written to the picture port */
static uint16_t *f_port(void)
{
    static uint16_t sink;
    n_port++;
    return n_port <= 19200 ? &port_words[n_port - 1] : &sink;
}
#define FB_PORT            (*f_port())

/* The high-voltage warning in the settings' defaults (fw/sensor.h SEN_HV_DEF: on): off for sections 1 .. 43, whose METER
 * lists have no warning rows; section 44 turns it on and checks the firmware's own default */
static uint8_t hv_at_start;
#define SEN_HV_AT_START hv_at_start
#include "../menu.c"
#define memset patch_memset                              /* decode_ui.c brings its own */
#define memcpy patch_memcpy                              /* ... and memcpy */
#include "../decode_ui.c"
#include "../scope_lists.c"
#include "../strips.c"

static void strip_display(void)                          /* the display task in scope mode, with render_hook (fw/strip_pixel.S) */
{
    uint8_t *p = strip_poll(FW_FB);
    do {
        f_render(p);
        p = strip_step(p);
    } while (p);
    overlay_flush(FW_FB);
}
#include "../meter.c"
#include "../keypad.c"
#include "../analyze.c"
#include "../theme.c"
#include "../sensor.c"
#undef memset
#undef memcpy

static int failures;
/* a recording that is not in the folder: said, not counted (the recordings of a real bus are not published) */
#define SKIP(...) do { printf("skipped: "); printf(__VA_ARGS__); printf("\n"); } while (0)
#define CHECK(cond, ...) do { if (!(cond)) { failures++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

static void counters_reset(void)
{
    n_fpga_writes = n_draws = n_flush = n_settle = n_update = n_sweeps = n_acq_apply = n_redraws = 0;
    n_requests = n_pal = 0;
    reply_n = 0;
    reply[0] = 0;
    memset(drawn, 0, sizeof drawn);
    delay_total = 0;
}

/* How the stock firmware delivers keys. A soft key runs the menu's key handler and then its
 * enter routine (scope_key_handler 0x0803E5C2 -> FUN_0802E830(5) -> table 0x080489EC). A held
 * arrow arrives on every main-loop pass (key scan 0x0803A76C) until the scan sees the release,
 * which resets the pacing state (FUN_0803A5CC(1)); the latch keeps the arrow's code. */
static void soft_key(int k)
{
    decode_menu_key(k);
    decode_menu_enter(0);
}

static void arrow_down(int key, unsigned passes, unsigned ms_per_pass)
{
    f_key_latch = (uint8_t)key;
    for (unsigned i = 0; i < passes; i++) {
        key_hook(key);
        decode_task(2);
        f_ms += ms_per_pass;
        if (f_key_hold)                                  /* the 1 ms tick counts it while non-zero */
            f_key_hold += ms_per_pass;
    }
}

static void arrow_up(void)
{
    f_key_hold = 0;
    f_key_slot = 100;
    f_key_first = 0;
}

static void press(int key)                               /* one short press of an arrow key */
{
    arrow_down(key, 3, 10);
    arrow_up();
}

/* One pass of the stock main loop (main 0x0803D498): the key task, then - after the display and
 * the SCPI step, which the tests do themselves - decode_task. The key task (0x080203BC) takes a
 * remote key instead of running the scan (0x080203C4); the scan FUN_0803A67C returns an arrow on
 * every pass while it is down and any other key once, on release; with no key down and an arrow
 * still latched it calls the pacing's release (0x0803A73E). Scope mode goes through the patched
 * call site (key_hook), the generator and the multimeter have their own stock handlers. */
static int phys_key;                                     /* the front-panel key that is down, 0 = none */
static void pass(void)
{
    int key = 0;
    if (f_key_remote) {
        key = f_key_remote;
        f_key_remote = 0;
    } else if (phys_key) {
        f_key_latch = (uint8_t)phys_key;
        key = phys_key >= 11 && phys_key <= 14 ? phys_key : 0;
    } else if (f_key_latch >= 11 && f_key_latch <= 14) {
        stock_pacing(1);
    } else {
        key = f_key_latch;
        f_key_latch = 0;
    }
    if (key && f_mode == 0)
        key_hook(key);
    else if (key && f_mode == 1)
        f_gen_key(key);
    else if (key)
        n_dmm_keys++;
    decode_task(2);
    f_ms += 30;
    if (f_key_hold)
        f_key_hold += 30;
}

/* `:MEMory?` to a host that takes `quota` packets (-1 = all of them), with `text` after "? " (""
 * for the plain query). A new command's OUT packet sets the IN endpoint to NAK (class handler
 * 0x08030218): a packet still armed from an earlier timeout is dropped, the busy flag keeps its
 * value. The stock dispatcher calls a query handler with its own address in r0 (0x08019FC4) and
 * leaves the text in the argument buffer, which the lexer empties for every command (0x0801E40A):
 * so the handler is given a pointer here that it must not use. */
static uint32_t mem_us, mem_ms;                          /* how long the handler took */
static void mem_query_arg(const char *text, int quota)
{
    uint64_t t0 = now_ns;
    uint32_t ms0 = f_ms;
    usb_armed = 0;
    host_n = host_pkts = usb_arms = usb_overruns = usb_bad_args = usb_polls = usb_timeouts = reads_in_flight = 0;
    memset(host_rx, 0xEE, sizeof host_rx);
    host_quota = quota;
    snprintf(f_scpi_arg, sizeof f_scpi_arg, "%s", text);
    f_scpi_query = 1;
    scpi_memory("W 3 3");
    f_scpi_query = 0;
    f_scpi_arg[0] = 0;
    host_quota = -1;
    mem_us = (uint32_t)((now_ns - t0) / 1000);
    mem_ms = f_ms - ms0;
}

static void mem_query(int quota)
{
    mem_query_arg("", quota);
}

static int pairs_are(int32_t start, uint32_t count)      /* the host received exactly this window, CH1 CH2 CH1 ... */
{
    if (host_n != 4 + 2 * count)
        return 0;
    for (uint32_t k = 0; k < count; k++)
        if (host_rx[4 + 2 * k] != (uint8_t)mem_at(0, start + (int32_t)k) || host_rx[5 + 2 * k] != (uint8_t)mem_at(1, start + (int32_t)k))
            return 0;
    return 1;
}

static uint32_t rx_len(void)                             /* the length field the host received */
{
    return host_rx[0] | (uint32_t)host_rx[1] << 8 | (uint32_t)host_rx[2] << 16 | (uint32_t)host_rx[3] << 24;
}

static int data_packets_full(void)                       /* every packet after the length is 64 bytes, the last may be shorter */
{
    for (unsigned k = 1; k + 1 < host_pkts && k < 1100; k++)
        if (host_len[k] != 64)
            return 0;
    return host_pkts >= 2 && host_len[0] == 4;
}

static unsigned count_str(const char *hay, const char *needle)
{
    unsigned n = 0;
    for (const char *p = hay; (p = strstr(p, needle)) != 0; p++)
        n++;
    return n;
}

/* The generator's table as CH1 records it at 1 MSa/s (one table sample per microsecond, the table
 * repeats every 8.192 ms): measured on the scope, table code 0 is the LOW output level. The capture
 * starts 100 samples before the table does. */
static int rnd(int span);
static void capture_table(const uint16_t *t)
{
    for (unsigned k = 0; k < 8000; k++)
        sig[0][k] = (int8_t)((t[(k + 8192 - 100) % 8192] ? 26 : -24) + rnd(1));
}

static unsigned table_run(const uint16_t *t, unsigned from, unsigned n, unsigned code)   /* 1 = n samples of `code` from `from` */
{
    for (unsigned k = from; k < from + n; k++)
        if (k >= 8192 || t[k] != code)
            return 0;
    return 1;
}

static unsigned count_ev(unsigned type)
{
    unsigned n = 0;
    for (unsigned k = 0; k < S.dec.nev; k++)
        n += dec_type(&S.dec, k) == type;
    return n;
}

/* The slots after the first BREAK count 0, 1, 2 ... (the generator's DMX frame): how many do */
static unsigned counting_slots(void)
{
    unsigned k = 0, n = 0;
    while (k < S.dec.nev && dec_type(&S.dec, k) != EV_BREAK)
        k++;
    for (k++; k < S.dec.nev; k++)
        if (dec_type(&S.dec, k) == EV_BYTE && S.dec.val[k] == (n & 0xFF))
            n++;
        else if (dec_type(&S.dec, k) != EV_MAB)
            break;
    return n;
}

static int pal_is(const uint16_t *want)                  /* the last 13 palette writes: 0xC0..0xCC with these values */
{
    if (n_pal < 13 || n_pal > 64)
        return 0;
    for (unsigned k = 0; k < 13; k++)
        if (pal_log_reg[n_pal - 13 + k] != 0xC0 + k || pal_log_val[n_pal - 13 + k] != want[k])
            return 0;
    return 1;
}

static int fb_pixel(const uint8_t *fb, int x, int y);

static int y_of(const char *prefix)                      /* where the text of the last frame that starts so was drawn */
{
    for (unsigned k = 0; k < 48 && k < n_draws; k++)
        if (!strncmp(drawn[k], prefix, strlen(prefix)))
            return drawn_y[k];
    return -1;
}

/* One frame of the display task. Returns the number of text lines drawn (texts at the same y are
 * one line); ys[] = their y, from the top of the screen down; *p0 / *p1 = first and last screen row
 * with the black backing at x 100 (-1 if none), *solid = those rows are one block. */
static unsigned frame(int *ys, int *p0, int *p1, int *solid)
{
    uint8_t *fb = fbmem + 64;
    unsigned n = 0, rows = 0;
    memset(fb, 0xEE, 38400);
    counters_reset();
    overlay_flush(fb);
    for (int y = 0; y < 240; y++)
        for (unsigned k = 0; k < n_draws && k < 48; k++)
            if (drawn_y[k] == y) {
                ys[n++] = y;
                break;
            }
    *p0 = *p1 = -1;
    for (int y = 0; y < 240; y++)
        if (fb_pixel(fb, 100, y) == 2) {
            if (*p0 < 0)
                *p0 = y;
            *p1 = y;
            rows++;
        }
    *solid = *p0 < 0 || rows == (unsigned)(*p1 - *p0 + 1);
    return n;
}

static void enter_safe(void)                             /* switched on with Back held */
{
    memset(&S, 0xA5, sizeof S);
    f_ms = 1500;
    f_key_latch = 8;
    decode_task(2);
    f_key_latch = 0;
    f_ms = 60000;
}

static const char *report(void)
{
    reply_n = 0;
    reply[0] = 0;
    f_scpi_query = 1;
    scpi_decode("");
    f_scpi_query = 0;
    return reply;
}

static void set(const char *arg)
{
    f_scpi_query = 0;
    scpi_decode(arg);
}

static int load(const char *path, int ch)
{
    FILE *fp = fopen(path, "rb");
    if (!fp)
        return 0;
    size_t n = fread(sig[ch], 1, 8000, fp);
    fclose(fp);
    return n == 8000;
}

static uint32_t rnd_state = 1;
static int rnd(int span)                                 /* -span..span */
{
    rnd_state = rnd_state * 1664525u + 1013904223u;
    return (int)((rnd_state >> 10) % (2u * (unsigned)span + 1u)) - span;
}

/* A DMX pair at 1 MSa/s (4 samples a bit): Data+ on CH1, Data- on CH2, in codes about each
 * channel's zero line. Idle: released line with a small bias; frame: driven +-`drive`.
 * Common-mode: `cm` codes of 1 kHz square wave plus single-sample spikes on both lines. */
static uint8_t tx[40];
static unsigned tx_n;
static void make_pair(int drive, int cm, int swap)
{
    static uint8_t level[8000];                          /* 1 = mark */
    static uint8_t driven[8000];
    unsigned i = 0;
    memset(level, 1, sizeof level);
    memset(driven, 0, sizeof driven);
#define RUN(lv, cnt) do { uint8_t lv_ = (uint8_t)(lv); for (unsigned q_ = 0; q_ < (cnt) && i < 8000; q_++, i++) { level[i] = lv_; driven[i] = 1; } } while (0)
    i = 3000;
    RUN(1, 60);                                          /* driver on, mark before break */
    RUN(0, 176);                                         /* BREAK */
    RUN(1, 12);                                          /* MAB */
    tx_n = 25;
    for (unsigned b = 0; b < tx_n; b++) {
        tx[b] = b ? (uint8_t)(b * 37 + 5) : 0;           /* start code 0, then slots */
        RUN(0, 4);
        for (int k = 0; k < 8; k++)
            RUN((tx[b] >> k) & 1, 4);
        RUN(1, 8);
    }
    RUN(1, 40);
#undef RUN
    for (unsigned k = 0; k < 8000; k++) {
        int d = driven[k] ? (level[k] ? drive : -drive) : 3;          /* per line: +-drive, bias +3 */
        int common = 20 + ((k / 500) & 1 ? cm : -cm) + (k % 193 == 7 ? 25 : 0) + (k % 311 == 9 ? -25 : 0);
        int a = common + d + rnd(1), b = common - d + rnd(1);
        if (swap) {
            int t = a;
            a = b;
            b = t;
        }
        a += ch_pos[0];
        b += ch_pos[1];
        sig[0][k] = (int8_t)(a > 127 ? 127 : a < -128 ? -128 : a);
        sig[1][k] = (int8_t)(b > 127 ? 127 : b < -128 ? -128 : b);
    }
}

static unsigned good_bytes(void)
{
    unsigned g = 0, pos = 0;
    for (unsigned k = 0; k < S.dec.nev; k++)
        if (dec_type(&S.dec, k) == EV_BYTE) {
            g += pos < tx_n && S.dec.val[k] == tx[pos];
            pos++;
        } else if (dec_type(&S.dec, k) == EV_BYTE_ERR) {
            pos++;
        }
    return g;
}

static int any_drawn(const char *prefix)                 /* a text of the last frame starts with it */
{
    for (unsigned k = 0; k < 48 && k < n_draws; k++)
        if (!strncmp(drawn[k], prefix, strlen(prefix)))
            return 1;
    return 0;
}

static int drawn_is(const char *text)                    /* a text of the last frame is exactly this */
{
    for (unsigned k = 0; k < 48 && k < n_draws; k++)
        if (!strcmp(drawn[k], text))
            return 1;
    return 0;
}

static int fb_pixel(const uint8_t *fb, int x, int y)
{
    uint8_t b = fb[y * 160 + x / 2];
    return x & 1 ? b & 15 : b >> 4;
}

/* fbmem (above): the framebuffer between canaries */
static int canaries_ok(void)
{
    for (int i = 0; i < 64; i++)
        if (fbmem[i] != 0x5A || fbmem[64 + 38400 + i] != 0x5A)
            return 0;
    return 1;
}

static const char *row_value(unsigned row)               /* a row's value as text ("<on>" / "<off>") */
{
    static char v[MENU_VALUE_MAX + 8];
    int kind = DECODE_MENU.value(row, v);
    return kind == MV_TEXT ? v : kind == MV_ON ? "<on>" : "<off>";
}

/* ---- section 24: the stock menus as lists ---- */
static const char *lv(const menu_def_t *d, unsigned row) /* a row's value: text, "<on>", "<off>"; "~" in front = greyed */
{
    static char v[MENU_VALUE_MAX + 16];
    char t[MENU_VALUE_MAX + 8];
    memset(t, 0x7E, sizeof t);
    int kind = d->value(row, t);
    if (t[MENU_VALUE_MAX] != 0x7E)
        printf("FAIL row %u of %s wrote past its value buffer\n", row, d->title);
    snprintf(v, sizeof v, "%s%s", kind & MV_GREY ? "~" : "",
             (kind & MV_KIND) == MV_TEXT ? t : (kind & MV_KIND) == MV_ON ? "<on>" : "<off>");
    return v;
}

static const char *title_drawn(void)                     /* the title of the list in the last frame ("" = no list) */
{
    for (unsigned k = 0; k < 48 && k < n_draws; k++)
        if (drawn_y[k] == 24 && drawn_col[k] == 5)
            return drawn[k];
    return "";
}

/* The display task FUN_0801858C: when the Menu Time countdown is over it hides the stock bar
 * (FUN_0803DB58), then it draws - the stock soft-key bar if the menu is visible - and flushes
 * through our hook. */
static const char *note_drawn(void)                      /* the notice over the title line in the last frame ("" = none) */
{
    for (unsigned k = 0; k < 48 && k < n_draws; k++)
        if (drawn_y[k] == 24 && drawn_col[k] == 2)
            return drawn[k];
    return "";
}

static int list_drawn(void)                              /* the last frame has one of the lists of scope_lists.c */
{
    static const char *const t[] = {"TRIGGER", "CH1", "CH2", "HORIZONTAL", "MEASURE", "ITEMS CH1", "ITEMS CH2", "SAVE", "REFERENCES",
                                    "SYSTEM", "ABOUT", "SERVICE"};
    for (unsigned k = 0; k < sizeof t / sizeof t[0]; k++)
        if (!strcmp(title_drawn(), t[k]))
            return 1;
    return 0;
}

static uint8_t  model_fb[38400];
static unsigned n_frames, n_list_frames;                 /* display passes; those in which one of the lists was drawn */
static unsigned n_centre_drawn, n_centre_shown;          /* passes in which the stock popup routine drew its popup; those of them that were flushed */
static unsigned n_frames_shown;                          /* display passes that were flushed to the screen */
static int fast_model;                                   /* section 33: multimeter frames go the way the display task makes them now */
static void fast_display(void);
static void display_pass(void)
{
    int centre = 0;
    unsigned flushed = n_flush;
    if (fast_model && f_mode == 2) {
        fast_display();
        n_frames++;
        n_frames_shown += n_flush != flushed;
        return;
    }
    if (f_menu_timer == 0)
        f_menu_showhide(0);
    if (f_mode == 0 && f_menu_visible == 1 && f_menu_cur <= 4)   /* the stock bar of a menu that has a list */
        n_bar_frames++;
    n_sys_bar_frames += f_mode == 0 && f_menu_visible == 1 && f_menu_cur == 5;
    if (f_mode == 0) {
        /* The stock popup routine FUN_0801B044, on every pass of the scope display: while the
         * countdown runs the popup is switched on (again) and drawn, in the middle of the plot; with
         * the countdown at 0 it is switched off, once. */
        if (f_popup_ms) {
            f_popup_on = 1;
            f_popup_expired = 0;
        }
        centre = f_popup_on == 1;
        if (!f_popup_ms && !f_popup_expired) {
            f_popup_expired = 1;
            f_popup_on = 0;
        }
    }
    n_draws = 0;
    memset(drawn, 0, sizeof drawn);
    overlay_flush(model_fb);
    n_frames++;
    n_frames_shown += n_flush != flushed;
    n_centre_drawn += (unsigned)centre;
    n_centre_shown += centre && n_flush != flushed;
    n_list_frames += list_drawn();
    n_popup_frames += list_drawn() && centre;
}

/* One pass of the main loop 0x0803D498 with the menu model: the key task (it reloads the Menu Time
 * countdown on every key, 0x08020404, then calls the handler of the mode), the display task,
 * decode_task; then `ms` go by. */
static uint32_t menu_time_ms = 10000;
static void menu_pass(int key, unsigned ms)
{
    if (key) {
        f_menu_timer = menu_time_ms;
        if (f_mode == 0)
            key_hook(key);
        else if (f_mode == 1)
            f_gen_key(key);
        else
            n_dmm_keys++;
    }
    display_pass();
    decode_task(2);
    f_ms += ms;
    f_menu_timer = f_menu_timer > ms ? f_menu_timer - ms : 0;
    f_popup_ms = f_popup_ms > ms ? f_popup_ms - ms : 0;
}

/* One pass of the stock main loop with everything step 2c looks at. The key task (0x080203BC): a
 * remote key in place of the scan; else the scan FUN_0803A67C on what the SysTick scan of the matrix
 * last stored (a soft key that is down, enabled and on a visible bar is drawn pressed - and while a
 * confirmation waits only the confirming one; an arrow is delivered on every pass, any other key on
 * its release). Every key reloads the Menu Time countdown. While a confirmation waits Back cancels
 * it and every key but the confirming one is dropped (0x08020422). Then the display task, which
 * leaves no soft key enabled while the bar is hidden (FUN_080246D0), decode_task, and `ms` go by. */
static unsigned n_dropped;                               /* keys the key task dropped while a confirmation waited */
static int hold_split;                                   /* half of a pass's ms go by between the display task and decode_task */
static void sys_pass(unsigned ms)
{
    int key = 0;
    sys_model = 1;
    if (f_key_remote) {
        key = f_key_remote;
        f_key_remote = 0;
    } else {
        f_key_raw = key_code[phys_key % 21];
        if (phys_key) {
            int k = phys_key - 1;
            if (phys_key <= 4 && key_enabled[k] == 1 && f_menu_visible == 1 && (!(f_confirm & 1) || k == f_confirm >> 4)) {
                memset(f_hilite, 0, sizeof f_hilite);    /* FUN_0802E830(k) */
                f_hilite[k] = 1;
            }
            f_key_latch = (uint8_t)phys_key;
            key = phys_key >= 11 && phys_key <= 14 ? phys_key : 0;
        } else if (f_key_latch >= 11 && f_key_latch <= 14) {
            stock_pacing(1);
        } else {
            key = f_key_latch;
            f_key_latch = 0;
        }
    }
    if (key) {
        f_menu_timer = FW_MENU_RELOAD;
        if ((f_confirm & 1) && key == 8) {
            f_confirm = 0;
            f_popup_clear();
        } else if ((f_confirm & 1) && key - 1 != f_confirm >> 4) {
            memset(f_hilite, 0, sizeof f_hilite);
            n_dropped++;
        } else if (f_mode == 0) {
            key_hook(key);
        } else if (f_mode == 1) {
            f_gen_key(key);
        } else {
            dmm_key_hook(key);                           /* (in place of FUN_08035B7C, 0x0802047E) */
        }
    }
    if (f_menu_visible == 0)
        memset(key_enabled, 0, sizeof key_enabled);
    display_pass();
    if (hold_split && f_key_hold)                        /* (section 36: SysTick runs during the display pass too) */
        f_key_hold += ms / 2;
    decode_task(2);
    f_ms += ms;
    f_menu_timer = f_menu_timer > ms ? f_menu_timer - ms : 0;
    f_popup_ms = f_popup_ms > ms ? f_popup_ms - ms : 0;
    if (f_key_hold)
        f_key_hold += hold_split ? ms - ms / 2 : ms;
    sys_model = 0;
}

static void wait_ms(unsigned ms)                         /* passes of 30 ms with no key */
{
    for (unsigned t = 0; t < ms; t += 30)
        sys_pass(30);
}

static void tap(int key)                                 /* a key of the scope: down for 120 ms, up, and two passes more */
{
    phys_key = key;
    wait_ms(120);
    phys_key = 0;
    wait_ms(60);
}

/* One pass of the main loop while strips draw (40.26): the key task as sys_pass models it, the strips display task
 * (render_ms per renderer pass, so a frame takes as long as on the scope), decode_task; the tick counts the arrow
 * pacing as the time goes by (in each renderer pass, then the rest of the pass). */
static void strip_sys_pass(void)
{
    uint32_t t0 = f_ms;
    int key = 0;
    if (f_key_remote) {
        key = f_key_remote;
        f_key_remote = 0;
    } else {
        f_key_raw = key_code[phys_key % 21];
        if (phys_key) {
            f_key_latch = (uint8_t)phys_key;
            key = phys_key >= 11 && phys_key <= 14 ? phys_key : 0;
        } else if (f_key_latch >= 11 && f_key_latch <= 14) {
            stock_pacing(1);
        } else {
            key = f_key_latch;
            f_key_latch = 0;
        }
    }
    if (key) {
        f_menu_timer = FW_MENU_RELOAD;
        key_hook(key);
    }
    render_ticks = 1;
    strip_display();
    render_ticks = 0;
    decode_task(2);
    f_ms += 20;
    f_menu_timer = f_menu_timer > f_ms - t0 ? f_menu_timer - (f_ms - t0) : 0;
    if (f_key_hold)
        f_key_hold += 20;
}

static void keyset(int key)                              /* `:PRACTISE:KEYSET n` (0x0803F5F8): the key for the key task's next pass */
{
    f_key_remote = (uint8_t)key;
    sys_pass(30);
    sys_pass(30);
}

static void deckey(int key)                              /* `:DECode KEY n` */
{
    char t[12];
    snprintf(t, sizeof t, "KEY %d", key);
    f_scpi_query = 0;
    scpi_decode(t);
    sys_pass(30);
    sys_pass(30);
}

static void msg_off(void)                                /* no popup anywhere: not the stock firmware's, not the one on the bottom line */
{
    f_popup_on = 0;
    f_popup_ms = 0;
    sm_reset();
}

static int msg_is(int id)                                /* this message is up, as a stock popup or on the bottom line */
{
    return (f_popup_on && f_popup == id) || (P.mode && P.id == id);
}

static void menus_reset(void)                            /* scope mode, nothing showing, both channels on, running */
{
    stock_menus = 1;
    f_mode = 0;
    f_set_menus = 0;
    f_factory_keys = f_factory_menu = 0;
    f_menu_cur = 4;
    f_menu_visible = 0;
    f_menu_timer = menu_time_ms = 10000;
    f_focus = 0xEE;
    f_sel_ch = 0;
    msg_off();
    f_confirm = 0;
    memset(f_hilite, 0, sizeof f_hilite);
    memset(f_menu_sub, 0, sizeof f_menu_sub);
    memset(f_menu_page, 0, sizeof f_menu_page);
    f_key_raw = 0x3FF;
    f_key_remote = 0;
    phys_key = 0;
    ch_on[0] = ch_on[1] = 1;
    ch_captured[0] = ch_captured[1] = 1;
    f_stopped = 0;
    f_xy = f_roll = 0;
    f_key_latch = 0;
    f_key_hold = 0;
    f_key_slot = 100;
    f_key_first = 0;
    S.menu.flags = 0;
    S.status = ST_NONE;
    S.menu.sel = S.menu.top = 0;
    n_show = n_hide = n_popup_clear = n_soft_dispatch = n_soft_wake = n_factory = n_bar_frames = n_frames = n_list_frames = 0;
    n_keys = n_redraws = n_popup_frames = 0;
    n_sys_bar_frames = n_centre_drawn = n_centre_shown = n_frames_shown = n_dropped = 0;
    calls[0] = 0;
}

static void svc_open(unsigned row)                       /* the Service list on this row, by keys of the scope */
{
    for (int k = 0; k < 3 && sm_shown(&S.menu) != SM_SYSTEM; k++)
        tap(9);
    while (S.menu.sel)
        tap(11);
    for (int k = 0; k < 9; k++)
        tap(12);
    tap(14);
    for (unsigned k = 0; k < row; k++)
        tap(12);
}

static void svc_go(unsigned row)                         /* ... and the two presses of the right arrow that ask for its action */
{
    svc_open(row);
    tap(14);
    wait_ms(420);
    n_keys = n_soft_dispatch = 0;                        /* (from here on: what the second press does) */
    calls[0] = 0;
    tap(14);
}

static int fits_side(const menu_def_t *d, unsigned row)  /* label and value side by side in the side panel (7 px a character) */
{
    const char *v = lv(d, row);
    v += *v == '~';
    return *v == '<' || 7 * (strlen(d->label(row)) + strlen(v)) + 8 <= 162;
}

/* The Measure list without its first row "Multimeter" (step 38, section 41): section 25's rows of the stock menu, as
 * they were numbered before it came */
static const char *meas_stock_label(unsigned r) { return sm_def(SM_MEASURE)->label(r + 1); }
static int meas_stock_value(unsigned r, char *o) { return sm_def(SM_MEASURE)->value(r + 1, o); }
static void meas_stock_change(unsigned r, int d) { sm_def(SM_MEASURE)->change(r + 1, d); }
static const menu_def_t MEAS_STOCK = {"MEASURE", M_ROWS - 1, meas_stock_label, meas_stock_value, meas_stock_change};
#define MSR(r) ((r) + 1)                                 /* a stock row of section 25 as the list has it */

/* ---- section 28: the multimeter screen (fw/meter.c) ---- */
#define OHM "\xCE\xA9"
#define STOCK_PX 14                                      /* what the stock renderer leaves in a frame: a colour the meter screen never uses */
static uint8_t meter_fbmem[64 + 38400 + 64];

/* Multimeter mode as the Mode key leaves it (menu 7 current, its bar showing), DC V in the 20 V
 * range, Meter screen = New with its options at their defaults, nothing logged, and the sector
 * buffer full of what a drive transfer might have left there. */
static void meter_reset(void)
{
    menus_reset();
    stock_menus = 0;
    f_mode = 2;
    f_menu_cur = 7;
    f_menu_visible = 1;
    f_set_meter = 0;
    f_usb_hid = 1;
    f_menutime = 1;
    dmm_func = 2;
    dmm_vsel = 1;
    dmm_asel = 2;
    dmm_range = 2;
    dmm_auto = 1;
    dmm_rel = dmm_hold = 0;
    dmm_frame = 0;
    strcpy(dmm_value, "0.000");
    strcpy(dmm_unit, " V");
    dmm_rel_text[0] = 0;
    memset(msc_mem, 0x5A, sizeof msc_mem);
    memset(&MM, 0, sizeof MM);                           /* (the meter block is in RAM2, which the start-up code zeroes) */
    memset(&sen, 0, sizeof sen);                         /* (so are the sensor's settings: fw/sensor.c) */
    sen_gen = sen_dirty = sen_loaded = sen_file = 0;
    memset(fil, 0, sizeof fil);
    S.logging = S.log_open = S.log_err = 0;
    S.logged = 0;
    S.hunt = HUNT_OFF;
    S.warn = 0;
    log_len = n_log_open = n_log_close = n_log_sync = 0;
    log_text[0] = 0;
    f_open_fail = 0;
    real_widths = 1;
    f_ms += 5000;
    S.seen_ms = S.log_sync = f_ms;
}

static void rd(const char *v, const char *u)             /* the parser took a frame of the chip: reading, unit, the frame word */
{
    snprintf(dmm_value, sizeof dmm_value, "%s", v);
    snprintf(dmm_unit, sizeof dmm_unit, "%s", u);
    dmm_frame = 1;
}

/* ... and one pass of the main loop after it (key task, display task, decode_task), then ms go by */
static void feed(const char *v, const char *u, unsigned ms)
{
    rd(v, u);
    sys_pass(ms);
}

static void settle(const char *v, const char *u)         /* the readings that are left out after a new function */
{
    for (unsigned k = 0; k < MM_SETTLE; k++)
        feed(v, u, 300);
}

static const char *text_at(int x, int y)                 /* the text the last frame has at this place ("" = none) */
{
    for (unsigned k = 0; k < MAXD && k < n_draws; k++)
        if (drawn_x[k] == x && drawn_y[k] == y)
            return drawn[k];
    return "";
}

static const char *stat(unsigned k)                      /* MIN, AVG, MAX, n as the last frame shows them */
{
    return text_at(MM_ST_X0 + MM_ST_DX * (int)k, MM_ST_YV);
}

static int text_anywhere(const char *text)               /* (drawn_is looks at the first 48 only) */
{
    for (unsigned k = 0; k < MAXD && k < n_draws; k++)
        if (!strcmp(drawn[k], text))
            return 1;
    return 0;
}

static int text_starting(const char *prefix)
{
    for (unsigned k = 0; k < MAXD && k < n_draws; k++)
        if (!strncmp(drawn[k], prefix, strlen(prefix)))
            return 1;
    return 0;
}

static const char *rec_text(void)                        /* the header's recording time, or what stands in its place ("" = none) */
{
    for (unsigned k = 0; k < MAXD && k < n_draws; k++)
        if (drawn_y[k] < MM_HDR_H && drawn_col[k] == MM_C_ALERT)
            return drawn[k];
    return "";
}

static const char *side_line(unsigned k)                    /* the two small lines beside the reading, under DC / AC */
{
    return text_at(MM_UNIT_X, MM_SIDE_Y + 12 + 12 * (int)k);
}

static int meter_listed(void)                            /* the METER list is in the last frame */
{
    for (unsigned k = 0; k < MAXD && k < n_draws; k++)
        if (drawn_y[k] == 24 && drawn_col[k] == 5 && !strcmp(drawn[k], "METER"))
            return 1;
    return 0;
}

/* A frame as the display task makes it in multimeter mode: the stock renderer has drawn all of its
 * screen (here: STOCK_PX everywhere, and where its USB and battery icons are a white and green
 * pattern on its slate header), then overlay_flush. Returns the framebuffer. */
static uint8_t *meter_frame(void)
{
    uint8_t *fb = meter_fbmem + 64;
    memset(meter_fbmem, 0x5A, sizeof meter_fbmem);
    memset(fb, STOCK_PX << 4 | STOCK_PX, 38400);
    for (int y = MM_ICON_Y0; y <= MM_ICON_Y1; y++)
        for (int x = MM_ICON_X0; x <= MM_ICON_X1; x++) {
            unsigned c = (x + y) % 5 == 0 ? 1u : (x * 3 + y) % 7 == 0 ? 7u : 3u;
            uint8_t *b = fb + y * 160 + x / 2;
            *b = x & 1 ? (uint8_t)((*b & 0xF0) | c) : (uint8_t)((*b & 0x0F) | c << 4);
        }
    n_draws = 0;
    memset(drawn, 0, sizeof drawn);
    overlay_flush(fb);
    return fb;
}

static int fb_canaries_ok(const uint8_t *mem)
{
    for (int i = 0; i < 64; i++)
        if (mem[i] != 0x5A || mem[64 + 38400 + i] != 0x5A)
            return 0;
    return 1;
}

static unsigned stock_left(const uint8_t *fb, int icons) /* pixels the stock renderer's picture still shows: outside (0) / inside (1) the icon rectangle */
{
    unsigned n = 0;
    for (int y = 0; y < 240; y++)
        for (int x = 0; x < 320; x++) {
            int in = x >= MM_ICON_X0 && x <= MM_ICON_X1 && y >= MM_ICON_Y0 && y <= MM_ICON_Y1;
            if (in == icons && fb_pixel(fb, x, y) == STOCK_PX)
                n++;
        }
    return n;
}

/* The ink of a text of the last frame: the advance widths of the stock font, and the rows its glyphs
 * can reach (measured on the stock fonts: 0: 3..12, 1: 3..13, 3: 2..17, 4: 3..25 of the cell). A
 * 2-byte character is the Omega, whose glyph is drawn 9 (font 1) or 17 (font 4) pixels wide. */
struct box { int x0, y0, x1, y1; };
static struct box text_box(unsigned k)
{
    static const int8_t top[8] = {3, 3, 0, 2, 3, 0, 0, 0}, bot[8] = {12, 13, 11, 17, 25, 59, 51, 15};
    int f = drawn_font[k] & 7, w = 0;
    for (const char *s = drawn[k]; *s; s++) {
        unsigned c = (uint8_t)*s;
        if (c >= 0xC1) {
            w += f == 4 ? 17 : 9;
            if (s[1])
                s++;
        } else if (c >= 0x20 && c < 0x7F) {
            w += font_w[f][c - 0x20];
        }
    }
    struct box b = {drawn_x[k], drawn_y[k] + top[f], drawn_x[k] + w - 1, drawn_y[k] + bot[f]};
    return b;
}

static int boxes_meet(struct box a, struct box b)
{
    return a.x0 <= b.x1 && b.x0 <= a.x1 && a.y0 <= b.y1 && b.y0 <= a.y1;
}

/* The texts of the last frame: 0 = fine; else the first fault is printed. Every text is inside the
 * screen, no two share a pixel, and none reaches into the reading, the bar or the plot of the trend. */
static int digits_left(void)                             /* where the ink of the big digits begins in the last meter frame */
{
    const uint8_t *fb = meter_fbmem + 64;
    for (int x = MM_RD_X0; x < MM_RD_XR; x++)
        for (int y = MM_RD_Y; y < MM_RD_Y + 70; y++) {
            int c = fb_pixel(fb, x, y);
            if (c == MM_C_TEXT || c == MM_C_WARN)
                return x;
        }
    return MM_RD_X0;                                     /* (none: the whole width counts) */
}

static int layout_faults(const char *what)
{
    /* (a sensor's lines stand left of the digits: what counts as the reading is where its ink begins) */
    const struct box keep_out[3] = {
        {digits_left(), MM_RD_Y + 3, MM_RD_XR - 1, MM_RD_Y + 67},         /* the ink of the big digits */
        {MM_BAR_X, MM_BAR_Y, MM_BAR_X + MM_BAR_W - 1, MM_BAR_Y + MM_BAR_H - 1},
        {MM_TR_X0, MM_TR_Y0, MM_TR_X1, MM_TR_Y1}};
    unsigned n = n_draws < MAXD ? n_draws : MAXD;
    if (n_draws > MAXD) {
        printf("FAIL %s: %u texts in a frame, the recorder keeps %u\n", what, n_draws, MAXD);
        return 1;
    }
    for (unsigned a = 0; a < n; a++) {
        struct box A = text_box(a);
        if (!drawn[a][0])
            continue;
        if (A.x0 < 0 || A.x1 > 319 || A.y0 < 0 || A.y1 > 239) {
            printf("FAIL %s: '%s' at %d, %d reaches %d..%d, %d..%d\n", what, drawn[a], drawn_x[a], drawn_y[a], A.x0, A.x1, A.y0, A.y1);
            return 1;
        }
        for (unsigned r = 0; r < (f_popup_on ? 2u : 3u); r++)    /* (a stock message of ours stands where the trend is) */
            if (boxes_meet(A, keep_out[r])) {
                printf("FAIL %s: '%s' at %d, %d (%d..%d, %d..%d) is in %s\n", what, drawn[a], drawn_x[a], drawn_y[a], A.x0, A.x1, A.y0, A.y1,
                       r == 0 ? "the reading" : r == 1 ? "the bar" : "the trend plot");
                return 1;
            }
        for (unsigned b = a + 1; b < n; b++)
            if (drawn[b][0] && boxes_meet(A, text_box(b))) {
                printf("FAIL %s: '%s' at %d, %d and '%s' at %d, %d overlap\n", what, drawn[a], drawn_x[a], drawn_y[a], drawn[b], drawn_x[b], drawn_y[b]);
                return 1;
            }
    }
    return 0;
}

static struct box colour_box(const uint8_t *fb, int colour, struct box in, unsigned *count)   /* where this colour is inside a rectangle */
{
    struct box b = {999, 999, -1, -1};
    *count = 0;
    for (int y = in.y0; y <= in.y1; y++)
        for (int x = in.x0; x <= in.x1; x++)
            if (fb_pixel(fb, x, y) == colour) {
                b.x0 = x < b.x0 ? x : b.x0;
                b.y0 = y < b.y0 ? y : b.y0;
                b.x1 = x > b.x1 ? x : b.x1;
                b.y1 = y > b.y1 ? y : b.y1;
                ++*count;
            }
    return b;
}

static unsigned msc_untouched_top(void)                  /* bytes at the stack end of the sector buffer that still hold the fill */
{
    const uint8_t *b = FW_MSC_BUF;
    unsigned n = 0;
    while (n < FW_MSC_BUF_N && b[FW_MSC_BUF_N - 1 - n] == 0x5A)
        n++;
    return n;
}

static int msc_canaries_ok(void)
{
    for (unsigned k = 0; k < 8; k++)
        if (msc_mem[k] != 0x5A5A5A5A5A5A5A5Aull || msc_mem[8 + 513 + k] != 0x5A5A5A5A5A5A5A5Aull)
            return 0;
    return ((const uint8_t *)(msc_mem + 8))[0] == 0x5A && ((const uint8_t *)(msc_mem + 8))[3] == 0x5A &&
           ((const uint8_t *)(msc_mem + 8))[4 + FW_MSC_BUF_N] == 0x5A;
}

static uint32_t r32_state = 12345;
static uint32_t r32(void)
{
    r32_state = r32_state * 1664525u + 1013904223u;
    return r32_state ^ r32_state >> 15;
}

static const char *last_row(void)                        /* the last complete line of the log file */
{
    static char row[128];
    unsigned e = log_len, s;
    while (e && (log_text[e - 1] == '\n' || log_text[e - 1] == '\r'))
        e--;
    for (s = e; s && log_text[s - 1] != '\n'; s--)
        ;
    snprintf(row, sizeof row, "%.*s", (int)(e - s), log_text + s);
    return row;
}

static void meter_menu_to(unsigned row)                  /* the METER list open on this row, by `:DECode KEY` (40 keys at most) */
{
    if (!(MM.menu.flags & MENU_OPEN))
        deckey(12);
    for (int k = 0; k < 40 && MM.menu.sel > row; k++)
        deckey(11);
    for (int k = 0; k < 40 && MM.menu.sel < row; k++)
        deckey(12);
}

/* ---- section 30: `:DECode? M`, the multimeter in one line ---- */
/* The query as the stock dispatcher delivers it: the query flag, the text behind "? " in the
 * argument buffer, and a pointer the handler must not use. */
static const char *mq_arg(const char *text)
{
    reply_n = 0;
    reply[0] = 0;
    snprintf(f_scpi_arg, sizeof f_scpi_arg, "%s", text);
    f_scpi_query = 1;
    scpi_decode("X 1");                                  /* (if the handler read this as its argument, strips would go on) */
    f_scpi_query = 0;
    f_scpi_arg[0] = 0;
    return reply;
}

static const char *mq(void)
{
    return mq_arg("M");
}

static const char *mq_get(const char *key)               /* the value of " key=" in the last reply; "\001" if it is not there */
{
    static char v[8][48];
    static unsigned turn;
    char pat[24];
    char *out = v[turn++ & 7];
    const char *at;
    snprintf(pat, sizeof pat, " %s=", key);
    at = strstr(reply, pat);
    if (!at)
        return "\001";
    at += strlen(pat);
    snprintf(out, 48, "%.*s", (int)strcspn(at, " \n"), at);
    return out;
}

static int mq_is(const char *key, const char *want)
{
    return !strcmp(mq_get(key), want);
}

/* One line "# dmm ..." of printable ASCII with no double blank, then "# end", and nothing else. */
static int mq_well_formed(void)
{
    const char *nl = strchr(reply, '\n');
    if (strncmp(reply, "# dmm ", 6) || !nl || strcmp(nl, "\n# end\n") || reply_n != strlen(reply) || nl - reply > 240)
        return 0;
    for (const char *c = reply; c < nl; c++)
        if (*c < 0x20 || *c > 0x7E || (c[0] == ' ' && c[1] == ' ') || (c[0] == ' ' && c[1] == '\n'))
            return 0;
    return 1;
}

static void section31(void);
static void section33(void);
static void section32(void);
static void section34(void);
static void section35(void);
static void section36(void);
static void section37(void);
static void section38(void);
static void section39(void);
static void section40(void);
static void section41(void);
static void section42(void);
static void section43(void);
static void section44(void);
static void section46(void);
static void section47(void);
static void section48(void);
static void section49(void);
static void section50(void);
static void section51(void);
static void section52(void);
static void section53(void);
static void section54(void);
static void section55(void);
static int report_of(const char *path, int strips);

/* test_ui                              every test
 * test_ui report file.bin [strips]     no test: decode the capture (8000 signed bytes, CH1, DMX) as the
 *                                      scope does, with strips off or on, and print the :DECode? reply
 *                                      (tools/emu_stage6.py compares it with the emulated firmware's) */
int main(int argc, char **argv)
{
    uint8_t *fb = fbmem + 64;
    memset(fbmem, 0x5A, sizeof fbmem);
    if (argc > 2 && !strcmp(argv[1], "report"))
        return report_of(argv[2], argc > 3);

    /* 1. not initialised (cold boot: random RAM; or the block of an older build). Inside the
     * safe-mode window nothing of ours happens; after it decode_task sets a fresh block up. */
    f_ms = 5000;
    memset(&S, 0xA5, sizeof S);
    counters_reset();
    decode_task(2);
    overlay_flush(fb);
    CHECK(n_settle == 1 && n_flush == 1 && !n_draws && !n_fpga_writes && !n_sweeps, "cold boot touched something");
    static const uint32_t old_magic[] = {0xDEC0DE06u, 0xDEC0DE08u};   /* blocks of earlier builds (08: the last one) */
    for (unsigned i = 0; i < 2; i++) {
        S.magic = old_magic[i];
        S.status = ST_OK;
        S.hunt = HUNT_ARM;
        S.logging = 1;
        counters_reset();
        n_keys = 0;
        decode_task(2);
        overlay_flush(fb);
        key_hook(12);
        CHECK(n_settle == 1 && n_flush == 1 && !n_draws && !n_fpga_writes && !n_sweeps && n_keys == 1 && S.magic == old_magic[i],
              "the block of build %08X was trusted", (unsigned)old_magic[i]);
        f_ms = 100000;                                   /* after the window: replaced by a fresh block, not used */
        counters_reset();
        decode_task(2);
        overlay_flush(fb);
        CHECK(S.magic == MAGIC && S.status == ST_NONE && S.hunt == HUNT_OFF && !S.logging && !n_draws && !n_sweeps,
              "the block of build %08X after the window: magic %08X, status %u, hunt %u", (unsigned)old_magic[i], (unsigned)S.magic, S.status, S.hunt);
        memset(&S, 0xA5, sizeof S);
        f_ms = 5000;
    }
    f_ms = 100000;

    /* 2. real captures (user's bus, single wire on CH1, 1 MSa/s): the same packets as before */
    decode_menu_enter(0);
    CHECK(S.magic == MAGIC && S.ch == SRC_CH1 && S.proto == P_DMX && !S.hunt, "init");
    ch_pos[0] = -25;
    ch_pos[1] = -50;
    memset(sig[1], -50, sizeof sig[1]);
    if (load("data/meas_ch1.bin", 0)) {
        run_decode();
        const char *r = report();
        printf("%s", r);
        CHECK(S.status == ST_OK && pkt_count(&S.dec) == 2 && S.spb_q8 == 0x400, "meas_ch1: status %u packets %u spb %x", S.status, pkt_count(&S.dec), S.spb_q8);
        CHECK(strstr(r, "RDM GET 7FF2:00000045>7FF1:00000101 tn=4A") && strstr(r, "cs=OK brk=180us mab=21us"), "meas_ch1: packet text changed");
        CHECK(!S.dec.invert && !(S.warn & (W_AC | W_OFF)), "meas_ch1: polarity / warnings %u", S.warn);
        CHECK(n_acq_apply, "display window not restored");
    } else {
        SKIP("data/meas_ch1.bin missing");
    }
    if (load("data/fft_ch1.bin", 0)) {
        run_decode();
        const char *r = report();
        CHECK(S.status == ST_OK && pkt_count(&S.dec) == 1 && strstr(r, "tn=F1") && strstr(r, "cs=OK brk=180us mab=20us"), "fft_ch1: %s", r);
    } else {
        SKIP("data/fft_ch1.bin missing");
    }

    /* 3. a pair with common-mode interference: one wire fails, CH1 - CH2 decodes */
    make_pair(26, 22, 0);
    set("CH1");
    run_decode();
    unsigned single = S.status == ST_OK ? good_bytes() : 0;
    set("DIFF");
    CHECK(S.ch == SRC_DIFF, "DIFF not selected");
    run_decode();
    printf("pair, interference +-22 codes on both wires: one wire %u of %u bytes, CH1-CH2 %u of %u (thr %d, spb %.2f)\n",
           single, tx_n, good_bytes(), tx_n, S.thresh, S.spb_q8 / 256.0);
    CHECK(S.status == ST_OK && S.thresh == 0 && good_bytes() == tx_n && byte_score() == (int)tx_n, "pair decode: %u good, score %d", good_bytes(), byte_score());
    CHECK(single < tx_n, "the single-wire case was expected to fail (test signal too easy)");
    pkt_t pk;
    CHECK(pkt_get(&S.dec, 0, &pk) && pk.brk && pk.n == tx_n && pk.brk_bits == 44 && pk.mab_us >= 11 && pk.mab_us <= 13,
          "pair packet: n %u brk %u mab %u", pk.n, pk.brk_bits, pk.mab_us);
    CHECK(strstr(report(), "src=CH1-CH2 pol=norm warn=0"), "report: %s", reply);
    /* CH2 at 2 V/div: its codes are halved, the ratio brings them back */
    make_pair(26, 22, 0);
    for (unsigned k = 0; k < 8000; k++)
        sig[1][k] = (int8_t)((sig[1][k] - ch_pos[1]) / 2 + ch_pos[1]);
    ch_vdiv[1][1] = 0x40000000u;
    run_decode();
    CHECK(S.status == ST_OK && good_bytes() == tx_n, "pair with CH2 at 2 V/div: %u good", good_bytes());
    ch_vdiv[1][1] = 0x3FF00000u;

    /* 4. swapped pair: the polarity retry finds it */
    make_pair(26, 22, 1);
    run_decode();
    CHECK(S.status == ST_OK && good_bytes() == tx_n && S.dec.invert == 1, "swapped pair: %u good, invert %u", good_bytes(), S.dec.invert);
    CHECK(strstr(report(), "pol=inv"), "report: %s", reply);
    make_pair(26, 22, 0);
    run_decode();
    CHECK(S.dec.invert == 0 && good_bytes() == tx_n, "polarity did not return to normal");
    /* quiet line: no events, no retry, nothing decoded */
    for (unsigned k = 0; k < 8000; k++) {
        sig[0][k] = (int8_t)(ch_pos[0] + 23 + rnd(1));
        sig[1][k] = (int8_t)(ch_pos[1] + 17 + rnd(1));
    }
    run_decode();
    CHECK(S.status == ST_NO_LEVELS || !S.dec.nev, "quiet pair produced events: status %u nev %u", S.status, S.dec.nev);

    /* 5. warnings and the overlay line */
    make_pair(26, 22, 0);
    ch_coupling[1] = 1;
    run_decode();
    CHECK(S.warn == W_AC, "AC warning: %u", S.warn);
    counters_reset();
    overlay_flush(fb);
    int seen = 0;
    for (unsigned k = 0; k < 16; k++)
        seen |= strstr(drawn[k], "AC coupled") != 0;
    CHECK(seen && n_flush == 1, "AC warning not drawn (%u draws)", n_draws);
    ch_coupling[1] = 0;
    ch_on[1] = 0;
    run_decode();
    CHECK(S.warn & W_OFF, "channel-off warning: %u", S.warn);
    ch_on[1] = 1;
    for (unsigned k = 2000; k < 2400; k++)
        sig[0][k] = 127;
    run_decode();
    CHECK(S.warn == W_CLIP, "clip warning: %u", S.warn);
    set("CH1");
    make_pair(26, 0, 0);
    ch_coupling[1] = 1;                                  /* CH2 is not read for a CH1 decode */
    run_decode();
    CHECK(S.warn == 0 && good_bytes() == tx_n, "CH1 decode of a clean pair: warn %u good %u", S.warn, good_bytes());
    ch_coupling[1] = 0;

    /* 6. analysis modes on the pair: Meas reads CH1 - CH2, no second channel */
    set("DIFF");
    set("PROTO MEAS");
    CHECK(S.proto == M_MEAS && S.ch == SRC_DIFF, "mode / source after PROTO: %u %u", S.proto, S.ch);
    run_decode();
    char line[PKT_LINE];
    CHECK(ana_line(ANA, M_MEAS, 0, S.ch, 0, line) && !strncmp(line, "CH1-CH2 ", 8), "Meas line: %s", line);
    CHECK(!ana_line(ANA, M_MEAS, 0, S.ch, 2, line), "Meas on the pair shows a second channel");
    printf("  | %s\n", line);
    set("PROTO DMX");

    /* 6b. Pulse, the software pulse trigger (step 12; the judging itself is in test_analyze.c): the
     * mode by command, Learn by command and by the Learn key and only on a stopped capture, a hunt
     * that goes on over good captures and stops on one with a glitch, the limits kept from one run
     * to the next, and R4 left to the stock firmware. */
    {
        uint8_t cur = f_menu_cur, vis = f_menu_visible;
        int stopped = f_stopped;
        set("CH1");
        set("PROTO PULSE");
        CHECK(S.proto == M_PULSE && !strcmp(mode_name(S.proto), "Pulse") && !decode_r4_owner(), "PROTO PULSE: mode %u, R4 owner %s",
              S.proto, decode_r4_owner() ? decode_r4_owner() : "none");
        for (int i = 0; i < 8000; i++)                   /* 300 samples high, 700 low */
            sig[0][i] = i % 1000 < 300 ? 50 : -50;
        ch_pos[0] = 0;
        f_stopped = 1;
        run_decode();
        CHECK(S.status == ST_OK && ana_line(ANA, M_PULSE, 0, S.ch, 0, line) && strstr(line, "Learn"), "Pulse before Learn: %s", line);
        f_stopped = 0;
        set("LEARN");                                    /* a running scope has no capture to learn from */
        f_stopped = 1;
        run_decode();
        CHECK(ana_line(ANA, M_PULSE, 0, S.ch, 0, line) && strstr(line, "Learn"), "LEARN on a running scope learnt: %s", line);
        set("LEARN");
        CHECK(S.status == ST_OK && ana_line(ANA, M_PULSE, 0, S.ch, 0, line) && !strncmp(line, "Pulse  +W ", 10) && strstr(line, "-W "),
              "after LEARN: %s", line);
        printf("  | %s\n", line);
        set("OPT 1");
        CHECK(S.aopt == 1 && !strcmp(ana_opt(S.proto, S.aopt), "Short"), "OPT 1 in Pulse: %u %s", S.aopt, ana_opt(S.proto, S.aopt));
        set("OPT 0");
        set("HUNT");                                     /* good captures go by (two passes each: arm, take) */
        for (int k = 0; k < 8; k++)
            decode_task(2);
        CHECK(S.hunt != HUNT_OFF && S.tries >= 3, "the hunt over good captures: hunt %u tries %u", S.hunt, S.tries);
        CHECK(ana_line(ANA, M_PULSE, 0, S.ch, 0, line) && !strncmp(line, "Pulse  +W ", 10), "the limits after the hunt began: %s", line);
        for (int i = 2600; i < 2620; i++)                /* a glitch of 20 samples in a low stretch */
            sig[0][i] = 50;
        for (int k = 0; k < 4; k++)
            decode_task(2);
        CHECK(S.hunt == HUNT_OFF && S.status == ST_OK, "the hunt on the glitch: hunt %u status %u", S.hunt, S.status);
        CHECK(ana_line(ANA, M_PULSE, S.aopt, S.ch, 2, line) && !strncmp(line, "short +W ", 9), "the find: %s", line);
        printf("  | %s\n", line);
        set("OPT 2");                                    /* Long: this capture has nothing too long */
        run_decode();
        CHECK(!ana_line(ANA, M_PULSE, S.aopt, S.ch, 2, line), "Long found: %s", line);
        set("OPT 0");
        set("PROTO MEAS");                               /* another analysis mode and back: the limits are still there */
        set("PROTO PULSE");
        run_decode();
        CHECK(ana_line(ANA, M_PULSE, S.aopt, S.ch, 2, line) && !strncmp(line, "short +W ", 9), "back in Pulse: %s", line);
        set("PROTO DMX");                                /* the block is the decoder's event array: a decode with */
        run_decode();                                    /* enough events writes over the limits (this one has none) */
        memset(ANA, 0xA5, ANA_STATE_SIZE);
        set("PROTO PULSE");
        run_decode();
        CHECK(ana_line(ANA, M_PULSE, 0, S.ch, 0, line) && strstr(line, "Learn"), "Pulse after a decode: %s", line);
        f_menu_cur = 6;                                  /* the Learn key of the Decode bar */
        f_menu_visible = 1;
        for (int i = 2600; i < 2620; i++)
            sig[0][i] = -50;
        soft_key(2);
        CHECK(S.status == ST_OK && ana_line(ANA, M_PULSE, 0, S.ch, 0, line) && !strncmp(line, "Pulse  +W ", 10), "the Learn key: %s", line);
        run_decode();
        CHECK(!ana_line(ANA, M_PULSE, 0, S.ch, 2, line) && ana_line(ANA, M_PULSE, 0, S.ch, 1, line) && !strcmp(line, "pass 1  hit 0"),
              "the capture it was learnt on: %s", line);
        /* 6c. The record's last samples are not part of the capture (step 13). Measured on the scope
         * on 2026-12-01 with a sine at every time base, 4K and 8K: a seam 3 to 22 samples before the
         * end, and behind it samples from somewhere else. A decode or an analysis therefore stops
         * REC_TAIL samples before the end: junk there is no pulse, and no byte. */
        CHECK(REC_TAIL >= 24 && REC_TAIL <= 64, "REC_TAIL %d", (int)REC_TAIL);
        for (int i = 8000 - 22; i < 8000; i++)           /* as on the scope: 22 samples of something else */
            sig[0][i] = i & 1 ? 50 : -50;
        run_decode();
        CHECK(!ana_line(ANA, M_PULSE, 0, S.ch, 2, line) && ana_line(ANA, M_PULSE, 0, S.ch, 1, line) && !strcmp(line, "pass 2  hit 0"),
              "junk in the record's last 22 samples: %s", line);
        for (int i = 8000 - REC_TAIL - 12; i < 8000 - REC_TAIL - 6; i++)   /* a glitch right before the tail is still one */
            sig[0][i] = 50;
        run_decode();
        CHECK(ana_line(ANA, M_PULSE, 0, S.ch, 2, line) && !strncmp(line, "short +W ", 9), "a glitch before the tail: %s", line);
        set("PROTO MEAS");                               /* Meas: the junk's 11 edges do not count as periods */
        for (int i = 0; i < 8000 - 22; i++)
            sig[0][i] = i % 1000 < 300 ? 50 : -50;
        run_decode();
        CHECK(ana_line(ANA, M_MEAS, 0, S.ch, 0, line) && strstr(line, "duty 30.0%"), "Meas with junk in the tail: %s", line);
        /* 6d. A readout lets the FPGA settle once it is in readout mode (steps 14 to 17). One stopped
         * capture read 300 times over USB on the scope came back wrong 11 to 14 times: 5 or 6 times
         * shifted by one sample, the others as a single-register read gives the record (from sample
         * 312 on, the last 312 samples no part of it) - in a hunt that end was a false find, in a
         * decode a wrong last byte and positions 312 samples off. With READ_SETTLE_MS after the
         * write that enters readout mode the second kind was gone (0 of 1,100 reads). `:DECode X 301`
         * leaves the wait out for the bench (as before), `X 300` puts it back. The fake FPGA can do
         * the same: with f_race set, a readout whose mode write is followed by no delay comes out as
         * a single-register read. */
        {
            char good[PKT_LINE], other[PKT_LINE];
            unsigned before, requests;
            for (int i = 0; i < 8000; i++)
                sig[0][i] = i % 1000 < 300 ? 50 : -50;
            set("PROTO MEAS");
            f_stopped = 1;
            f_race = 0;
            run_decode();
            CHECK(ana_line(ANA, M_MEAS, 0, S.ch, 0, good) && strstr(good, "duty 30.0%"), "Meas on the fake that never races: %s", good);
            f_race = 1;                                  /* the FPGA needs its time after the mode is written */
            before = delay_total;
            requests = n_requests;
            run_decode();
            CHECK(ana_line(ANA, M_MEAS, 0, S.ch, 0, other) && !strcmp(good, other), "with the settle, on a fake that races: %s", other);
            CHECK(n_requests > requests && delay_total - before == READ_SETTLE_MS * (n_requests - requests),
                  "the settle: %u ms for %u readouts", delay_total - before, n_requests - requests);
            /* (X 301 / X 300, the bench's switch without the settle, were taken out 2026-12-04: 40.15) */
            set("X 302");                                /* no such setting: nothing changes, and it is no strip command */
            run_decode();
            CHECK(ana_line(ANA, M_MEAS, 0, S.ch, 0, other) && !strcmp(good, other) && f_set_menus != 2, "X 302: %s, Menus %u", other, f_set_menus);
            f_race = 0;
        }
        for (int i = 0; i < 8000; i++)
            sig[0][i] = 0;
        set("PROTO DMX");
        f_menu_cur = cur;
        f_menu_visible = vis;
        f_stopped = stopped;
    }

    /* 7. update request: armed from the main loop, once, and the log file is closed first */
    counters_reset();
    set("LOG ON");
    set("UPDATE");
    CHECK(S.hunt == HUNT_UPDATE && !n_update, "UPDATE must wait for the main loop");
    decode_task(2);
    CHECK(n_update == 1 && S.hunt == HUNT_REBOOT && !S.logging, "update not armed: %u calls, hunt %u", n_update, S.hunt);
    decode_task(2);
    CHECK(n_update == 1, "update armed twice");
    S.hunt = HUNT_OFF;

    /* 8. the Decode bar and its list */
    f_menu_cur = 6;
    f_menu_visible = 1;
    f_stopped = 1;
    decode_menu_enter(0);
    CHECK(!list_open(), "the list is open right after entering Decode");
    soft_key(3);
    CHECK(list_open() && S.menu.sel == 0 && S.menu.top == 0, "Settings did not open the list");
    S.menu.sel = 4;
    soft_key(3);
    CHECK(!list_open(), "Settings did not close the list");
    soft_key(3);
    CHECK(list_open() && S.menu.sel == 0, "reopening must start at the first row (sel %u)", S.menu.sel);
    decode_task(2);
    CHECK(list_open(), "the list closed although its bar is showing");
    f_menu_visible = 0;                                  /* Menu Time ran out */
    counters_reset();
    decode_task(2);
    CHECK(!list_open() && n_redraws == 1, "hidden bar: list open %d, redraws %u", list_open(), n_redraws);
    decode_task(2);
    CHECK(n_redraws == 1, "the closed list keeps asking for redraws");
    f_menu_visible = 1;
    soft_key(3);
    f_menu_cur = 1;                                      /* another menu key */
    decode_task(2);
    CHECK(!list_open(), "other menu: the list stayed open");
    f_menu_cur = 6;
    soft_key(3);
    f_mode = 2;                                          /* multimeter */
    decode_task(2);
    CHECK(!list_open(), "other mode: the list stayed open");
    f_mode = 0;
    for (int k = 0; k < 4; k++)
        decode_menu_label(fb, k);
    {
        uint8_t view = S.view;
        S.view = VIEW_LANE;                              /* the lane: the key goes to the next packet, and says so */
        decode_menu_label(fb, 1);
        CHECK(!strcmp(labels[3], "Next"), "bar label of key 2 in the lane view: %s", labels[3]);
        S.view = view;
        decode_menu_label(fb, 1);
    }
    CHECK(!strcmp(labels[0], "Decode") && !strcmp(labels[2], "Run") && !strcmp(labels[3], "Details") &&
          !strcmp(labels[4], "Learn") && !strcmp(labels[5], "Settings"), "bar labels: %s | %s | %s | %s | %s",
          labels[0], labels[2], labels[3], labels[4], labels[5]);

    static const char *const want_label[] = {"Mode", "Source", "Baud", "Format", "Stop on", "View", "Result text",
                                             "Log to file", "Serial out", "Menu style", "Theme", "Menus"};
    set_mode(P_DMX);
    CHECK(DECODE_MENU.nrows == 13, "rows: %u", DECODE_MENU.nrows);
    for (unsigned r = 0; r < 12 && r < DECODE_MENU.nrows; r++)
        CHECK(!strcmp(DECODE_MENU.label(r), want_label[r]), "row %u label '%s'", r, DECODE_MENU.label(r));
    set_mode(M_MATH);
    CHECK(!strcmp(DECODE_MENU.label(3), "Option"), "row 3 in an analysis mode: %s", DECODE_MENU.label(3));
    set_mode(P_UART);
    CHECK(!strcmp(DECODE_MENU.label(3), "Format"), "row 3 for UART: %s", DECODE_MENU.label(3));

    /* every row: forward then back leaves every setting as it was */
    static const int modes[] = {P_DMX, P_UART, M_MATH, M_MASK};
    for (unsigned mi = 0; mi < 4; mi++)
        for (unsigned r = 0; r < DECODE_MENU.nrows; r++) {
            set_mode(modes[mi]);
            S.logging = S.uart = 0;
            unsigned before[] = {S.proto, S.ch, S.baud, S.fmt, S.aopt, S.filter, S.view, S.place, S.logging, S.uart, S.menu.flags,
                                 f_set_theme, f_set_style, f_set_menus};
            DECODE_MENU.change(r, 1);
            DECODE_MENU.change(r, -1);
            unsigned after[] = {S.proto, S.ch, S.baud, S.fmt, S.aopt, S.filter, S.view, S.place, S.logging, S.uart, S.menu.flags,
                                f_set_theme, f_set_style, f_set_menus};
            CHECK(!memcmp(before, after, sizeof before), "mode %d row %u: +1 then -1 changed a setting", modes[mi], r);
        }

    /* what each row changes, and how it reads */
    set_mode(P_DMX);
    S.ch = SRC_CH1;
    S.baud = 0;
    S.fmt = 0;
    S.filter = F_ANY;
    S.view = VIEW_AUTO;
    S.place = PLACE_BOTTOM;
    CHECK(!strcmp(row_value(0), "DMX"), "Mode reads %s", row_value(0));
    DECODE_MENU.change(0, -1);
    CHECK(S.proto == M_END - 1 && !strcmp(row_value(0), "Pulse"), "Mode back from DMX: %u %s", S.proto, row_value(0));
    DECODE_MENU.change(0, 1);
    CHECK(S.proto == P_DMX, "Mode forward from Pulse: %u", S.proto);
    CHECK(!strcmp(row_value(1), "CH1"), "Source reads %s", row_value(1));
    DECODE_MENU.change(1, 1);
    CHECK(S.ch == SRC_CH2, "Source +1: %u", S.ch);
    DECODE_MENU.change(1, 1);
    CHECK(S.ch == SRC_DIFF && !strcmp(row_value(1), "CH1-CH2"), "Source +2: %u %s", S.ch, row_value(1));
    DECODE_MENU.change(1, 1);
    CHECK(S.ch == SRC_CH1, "Source wraps: %u", S.ch);
    CHECK(!strcmp(row_value(2), "Auto"), "Baud reads %s", row_value(2));
    DECODE_MENU.change(2, 1);
    CHECK(S.baud == 1 && !strcmp(row_value(2), "9600"), "Baud +1: %u %s", S.baud, row_value(2));
    DECODE_MENU.change(2, -1);
    DECODE_MENU.change(2, -1);
    CHECK(!strcmp(row_value(2), "1000000"), "Baud wraps back: %s", row_value(2));
    S.baud = 0;
    S.fmt = 7;
    CHECK(!strcmp(row_value(3), "8N2 inv"), "Format reads %s", row_value(3));
    S.fmt = 0;
    DECODE_MENU.change(3, 1);
    CHECK(S.fmt == 1, "Format +1: %u", S.fmt);
    S.fmt = 0;
    CHECK(!strcmp(row_value(4), "Any"), "Stop on reads %s", row_value(4));
    S.filter = F_PID;
    S.f_pid = 0x0060;
    CHECK(!strcmp(row_value(4), "PID 0060"), "Stop on PID reads %s", row_value(4));
    S.filter = F_ANY;
    DECODE_MENU.change(4, 1);
    CHECK(S.filter == F_RDM, "Stop on +1: %u", S.filter);
    S.filter = F_ANY;
    CHECK(!strcmp(row_value(5), "Auto"), "View reads %s", row_value(5));
    DECODE_MENU.change(5, 1);
    CHECK(S.view == VIEW_HEX && !strcmp(row_value(5), "Hex"), "View +1: %u %s", S.view, row_value(5));
    S.view = VIEW_AUTO;
    CHECK(!strcmp(row_value(6), "Bottom"), "Result text reads %s", row_value(6));
    DECODE_MENU.change(6, -1);
    CHECK(S.place == PLACE_OFF && !strcmp(row_value(6), "Off"), "Result text -1: %u %s", S.place, row_value(6));
    S.place = PLACE_BOTTOM;
    CHECK(!strcmp(row_value(7), "<off>"), "Log reads %s", row_value(7));
    DECODE_MENU.change(7, 1);
    CHECK(S.logging == 1 && !strcmp(row_value(7), "<on>"), "Log +1: %u %s", S.logging, row_value(7));
    DECODE_MENU.change(7, 1);
    CHECK(S.logging == 0, "Log toggles back");
    CHECK(!strcmp(row_value(8), "<off>"), "Serial reads %s", row_value(8));
    DECODE_MENU.change(8, -1);
    CHECK(S.uart == 1 && !strcmp(row_value(8), "<on>"), "Serial -1: %u", S.uart);
    S.uart = 0;
    S.menu.flags = MENU_OPEN;
    CHECK(!strcmp(row_value(9), "Side"), "Menu style reads %s", row_value(9));
    DECODE_MENU.change(9, 1);
    CHECK(f_set_style == 1 && S.menu.flags == MENU_OPEN && !strcmp(row_value(9), "Full"), "Menu style +1: byte %u, flags %02X", f_set_style, S.menu.flags);
    DECODE_MENU.change(9, -1);
    CHECK(f_set_style == 0 && S.menu.flags == MENU_OPEN, "Menu style back: byte %u", f_set_style);
    set_mode(M_MATH);
    CHECK(!strcmp(row_value(2), "-") && !strcmp(row_value(3), "1-2"), "analysis rows read %s / %s", row_value(2), row_value(3));
    DECODE_MENU.change(3, 1);
    CHECK(S.aopt == 1 && !strcmp(row_value(3), "1+2"), "Option +1: %u", S.aopt);

    /* the widest value of every row fits beside its label in the side layout (7 px per character) */
    menu_state_t side = {MENU_OPEN, 0, 0};
    for (int m = 0; m < M_END; m++) {
        set_mode(m);
        CHECK(7 * (strlen(DECODE_MENU.label(0)) + strlen(row_value(0))) + 8 <= (size_t)menu_inner_width(&side), "Mode %s too wide", row_value(0));
        for (unsigned r = 1; r < DECODE_MENU.nrows; r++)
            for (int step = 0; step < 16; step++) {
                if (r == 4 && S.filter == F_PID)
                    S.f_pid = 0xFFFF;
                const char *v = row_value(r);
                CHECK(v[0] == '<' || 7 * (strlen(DECODE_MENU.label(r)) + strlen(v)) + 8 <= (size_t)menu_inner_width(&side),
                      "mode %d row %u value '%s' does not fit", m, r, v);
                DECODE_MENU.change(r, 1);
            }
    }
    S.logging = S.uart = 0;
    log_toggled();
    S.menu.flags = 0;
    f_set_theme = f_set_style = f_set_menus = 0;
    S.baud = S.fmt = S.aopt = 0;                         /* the loop above stepped through everything */
    L.open = 0;                                          /* ... the row that opens the packet log too (section 34) */
    S.menu.sel = S.menu.top = 0;
    S.filter = F_ANY;
    S.view = VIEW_AUTO;
    S.place = PLACE_BOTTOM;

    /* a hunt goes on while rows change, except for Mode */
    set_mode(P_DMX);
    S.ch = SRC_CH1;
    S.filter = F_ANY;
    f_stopped = 0;
    hunt_start();
    S.menu.flags = MENU_OPEN;
    DECODE_MENU.change(4, 1);
    CHECK(S.hunt != HUNT_OFF, "changing Stop on ended the hunt");
    DECODE_MENU.change(4, -1);
    DECODE_MENU.change(0, 1);
    CHECK(S.hunt == HUNT_OFF, "changing Mode must end the hunt");
    set_mode(P_DMX);
    S.menu.flags = 0;
    f_stopped = 1;

    /* drawing: the open list replaces the result text; a hidden menu shows the results again */
    if (load("data/meas_ch1.bin", 0)) {
        ch_pos[0] = -25;
        run_decode();
        counters_reset();
        overlay_flush(fb);
        CHECK(any_drawn("1/2 RDM") && !any_drawn("DECODE"), "list closed: results expected");
        S.menu.flags = MENU_OPEN;
        counters_reset();
        overlay_flush(fb);
        CHECK(!any_drawn("1/2 RDM") && any_drawn("DECODE") && any_drawn("Source") && n_flush == 1, "list open: the list expected");
        S.menu.flags = MENU_OPEN;
        f_set_style = 1;                                 /* the layout is the remembered one; the state has no bit for it */
        S.menu.sel = 9;
        S.menu.top = 2;
        memset(fb, 0xEE, 38400);
        counters_reset();
        overlay_flush(fb);
        CHECK(any_drawn("Menu style") && canaries_ok() && fb_pixel(fb, 8, 100) == 8 && S.menu.flags == MENU_OPEN, "full layout: flags %02X", S.menu.flags);
        f_set_style = 0;
        f_menu_visible = 0;                              /* hidden by the menu timer */
        counters_reset();
        overlay_flush(fb);
        CHECK(any_drawn("1/2 RDM") && !any_drawn("DECODE"), "hidden menu: results expected");
        f_menu_visible = 1;
        f_menu_cur = 1;                                  /* another menu is showing */
        counters_reset();
        overlay_flush(fb);
        CHECK(!any_drawn("DECODE"), "the list was drawn under another menu");
        f_menu_cur = 6;
        S.menu.flags = 0;
        /* the bar's keys */
        S.pkt = 0;
        decode_menu_key(1);                              /* Details: the result as a list (step 22) */
        CHECK(list_open() && S.pkt == 0, "Details: the list is %s, packet %u", list_open() ? "open" : "closed", S.pkt);
        counters_reset();
        overlay_flush(fb);
        CHECK(any_drawn("PACKET 1/2") && !any_drawn("DECODE") && !any_drawn("1/2 RDM"), "Details: its title is '%s'", title_drawn());
        {
            /* an RDM message: a row per field; a field of few bytes has them beside its name, a device
             * id is in the name already, parameter data of more than five bytes ends in ".." */
            unsigned to = 0, from = 0, tn = 0, sum = 0, wide = 0;
            char v[MENU_VALUE_MAX];
            for (unsigned r = 0; r < res_rows(); r++) {
                const char *name = res_label(r);
                res_value(r, v);
                if (getenv("SHOW_DETAILS"))
                    printf("    row %2u  %-20s %s\n", r, name, v);
                to += !strncmp(name, "to ", 3) && strlen(name) == 16 && !*v;
                from += !strncmp(name, "from ", 5) && strlen(name) == 18 && !*v;
                tn += !strcmp(name, "tn") && strlen(v) == 2;
                sum += !strcmp(name, "sum") && strlen(v) == 5 && v[2] == ' ';
                wide += strlen(name) + strlen(v) > 24;
            }
            CHECK(res_rows() >= 10 && to == 1 && from == 1 && tn == 1 && sum == 1 && !wide,
                  "Details of an RDM message: %u rows; to %u, from %u, tn %u, sum %u; %u rows too wide for the side panel", res_rows(), to, from, tn, sum, wide);
        }
        press(KEY_RIGHT);                                /* the next packet, the previous one, round the end */
        CHECK(S.pkt == 1 && list_open(), "Details, right: packet %u", S.pkt);
        press(KEY_RIGHT);
        CHECK(S.pkt == 0, "Details, right at the last packet: packet %u", S.pkt);
        press(KEY_LEFT);
        CHECK(S.pkt == 1, "Details, left at the first packet: packet %u", S.pkt);
        decode_menu_key(1);                              /* the key again closes it; so does Back */
        CHECK(!list_open(), "Details again: the list stayed open");
        decode_menu_key(1);
        key_hook(KEY_BACK);
        CHECK(!list_open() && S.status == ST_OK, "Back in Details: the list is %s, status %u", list_open() ? "open" : "closed", S.status);
        decode_menu_key(3);                              /* not over the settings list */
        decode_menu_key(1);
        counters_reset();
        overlay_flush(fb);
        CHECK(list_open() && any_drawn("DECODE") && !any_drawn("PACKET"), "Details over the settings list: '%s'", title_drawn());
        decode_menu_key(3);
        {
            uint8_t status = S.status;                   /* and not without a result */
            S.status = ST_NONE;
            decode_menu_key(1);
            CHECK(!list_open(), "Details without a result: a list opened");
            S.status = status;
        }
        S.pkt = 0;
        S.filter = F_ANY;
        decode_menu_key(2);
        CHECK(S.filter == F_PID && S.f_pid == 0xAFFF, "Learn: filter %u pid %04X", S.filter, S.f_pid);
        S.filter = F_ANY;
        S.dec.nev = 0;
        S.status = ST_NONE;
        decode_menu_key(0);
        CHECK(S.status == ST_OK && pkt_count(&S.dec) == 2, "Run on a stopped capture: status %u", S.status);
    } else {
        SKIP("data/meas_ch1.bin missing");
    }

    /* 9. key_hook: which keys the list takes */
    {
        uint8_t keep[sizeof S];
        memcpy(keep, &S, sizeof S);
        memset(&S, 0xA5, sizeof S);                      /* not initialised: every key is the firmware's */
        for (int k = 0; k <= 20; k++) {
            n_keys = 0;
            key_hook(k);
            CHECK(n_keys == 1 && last_key == k, "cold: key %d did not reach the stock handler", k);
        }
        int same = 1;
        for (unsigned b = 0; b < sizeof S; b++)
            same &= ((uint8_t *)&S)[b] == 0xA5;
        CHECK(same, "cold: key_hook changed the state block");
        memcpy(&S, keep, sizeof S);
    }
    f_ms = 900000;
    f_menu_cur = 6;
    f_menu_visible = 1;
    decode_menu_enter(0);
    {
        uint8_t status = S.status;                       /* list closed and nothing of ours on screen: unchanged */
        S.status = ST_NONE;                              /* (with a result showing, Back takes it off: section 23) */
        for (int k = 0; k <= 20; k++) {
            n_keys = 0;
            key_hook(k);
            CHECK(n_keys == 1 && last_key == k && !list_open(), "list closed: key %d", k);
        }
        S.status = status;
    }
    soft_key(3);                                         /* list open */
    n_keys = 0;
    press(12);
    CHECK(n_keys == 0 && S.menu.sel == 1, "down: stock calls %u, sel %u", n_keys, S.menu.sel);
    press(11);
    CHECK(n_keys == 0 && S.menu.sel == 0, "up: stock calls %u, sel %u", n_keys, S.menu.sel);
    S.ch = SRC_CH1;
    press(12);
    press(14);                                           /* 14 is the right arrow, 13 the left one (seen on the device) */
    CHECK(n_keys == 0 && S.ch == SRC_CH2, "right arrow on Source: next value expected, got %u", S.ch);
    press(13);
    CHECK(n_keys == 0 && S.ch == SRC_CH1, "left arrow on Source: previous value expected, got %u", S.ch);
    S.menu.sel = 0;                                      /* held: one step, the next after 0.6 s */
    arrow_down(12, 50, 10);
    CHECK(n_keys == 0 && S.menu.sel == 1, "held 0.5 s: stock calls %u, sel %u", n_keys, S.menu.sel);
    arrow_down(12, 30, 10);
    CHECK(n_keys == 0 && S.menu.sel >= 2 && S.menu.sel <= 4, "held 0.8 s: sel %u", S.menu.sel);
    arrow_up();
    S.menu.sel = 0;                                      /* :PRACTISE:KEYSET: the scan holds no arrow, */
    f_key_latch = 0;                                     /* every event is one step */
    key_hook(12);
    key_hook(12);
    CHECK(n_keys == 0 && S.menu.sel == 2, "injected arrows: sel %u", S.menu.sel);
    f_key_first = 1;                                     /* left behind by a stock arrow handler */
    key_hook(11);
    CHECK(S.menu.sel == 1, "injected arrow with a stale first-step flag: sel %u", S.menu.sel);
    f_key_first = 0;
    key_hook(11);
    key_hook(1);
    CHECK(n_keys == 1 && last_key == 1, "a soft key must still reach the firmware");
    key_hook(18);
    CHECK(n_keys == 2 && last_key == 18 && list_open(), "Run/Stop must still reach the firmware");
    key_hook(8);
    CHECK(n_keys == 2 && !list_open(), "first Back closes the list only");
    {
        uint8_t status = S.status;                       /* nothing of ours on screen (else: section 23) */
        S.status = ST_NONE;
        key_hook(8);
        CHECK(n_keys == 3 && last_key == 8, "second Back is the firmware's");
        S.status = status;
    }
    decode_menu_key(3);                                  /* hidden menu, other menu, other mode: not ours */
    f_menu_visible = 0;
    n_keys = 0;
    key_hook(12);
    CHECK(n_keys == 1 && S.menu.sel == 0, "hidden menu: the arrow was taken");
    f_menu_visible = 1;
    f_menu_cur = 1;
    key_hook(12);
    CHECK(n_keys == 2 && S.menu.sel == 0, "other menu: the arrow was taken");
    f_menu_cur = 6;
    f_mode = 2;
    key_hook(12);
    CHECK(n_keys == 3 && S.menu.sel == 0, "multimeter mode: the arrow was taken");
    f_mode = 0;
    S.seen_ms = f_ms + 5000;                             /* a warm restart closes the list */
    decode_task(2);
    CHECK(!list_open(), "the list stayed open across a restart");

    /* 10. safe mode: Back held while switching on keeps the patch off until power-off */
    memset(&S, 0xA5, sizeof S);
    f_ms = 1500;
    f_key_latch = 8;                                     /* the scan sees Back down (any mode) */
    counters_reset();
    decode_task(2);
    CHECK(S.magic == MAGIC_SAFE && n_settle == 1, "Back held at the start: magic %08X", (unsigned)S.magic);
    memset(&S, 0xA5, sizeof S);
    f_ms = 10000;
    decode_task(2);
    CHECK(S.magic != MAGIC_SAFE, "Back held 10 s after the start must not start safe mode");
    memset(&S, 0xA5, sizeof S);
    f_ms = 1500;
    f_key_latch = 9;
    decode_task(2);
    f_key_latch = 0;
    decode_task(2);
    n_keys = 0;
    key_hook(8);                                         /* a Back press, delivered on release, is only a key */
    CHECK(S.magic == 0xA5A5A5A5u && n_keys == 1 && last_key == 8, "another key or a released Back started safe mode");
    memset(&S, 0, sizeof S);                             /* an early :DECode? from the PC must not block it */
    decode_menu_enter(0);
    f_key_latch = 8;
    decode_task(2);
    CHECK(S.magic == MAGIC_SAFE, "Back held with an initialised block: magic %08X", (unsigned)S.magic);
    f_key_latch = 0;
    f_ms = 60000;
    CHECK(S.magic == MAGIC_SAFE, "safe mode not entered");
    counters_reset();
    n_save_label = n_save_key = 0;
    labels[0][0] = labels[5][0] = 0;
    decode_menu_enter(0);
    decode_menu_label(fb, 0);
    decode_menu_key(0);
    decode_menu_key(3);
    CHECK(!labels[0][0] && !n_fpga_writes && !n_sweeps, "safe mode: the Decode menu did something");
    key_enabled[3] = 0;
    save_menu_enter(0);
    CHECK(key_enabled[3] == 0, "safe mode: Save key 4 was enabled");
    save_menu_label(fb, 3);
    CHECK(n_save_label == 1 && !labels[5][0], "safe mode: Save key 4 label is not the stock one");
    save_menu_key(3);
    CHECK(n_save_key == 1, "safe mode: Save key 4 did not go to the stock handler");
    counters_reset();
    decode_task(2);
    overlay_flush(fb);
    CHECK(S.magic == MAGIC_SAFE && !n_draws && !n_fpga_writes && !n_sweeps && n_flush == 1 && n_settle == 1, "safe mode: hooks not inert");
    CHECK(strstr(report(), "# safe mode"), "safe mode report: %s", reply);
    set("HUNT");
    set("PROTO MEAS");
    set("LOG ON");
    set("DIFF");
    f_scpi_query = 1;
    scpi_memory("");
    f_scpi_query = 0;
    scpi_memory("CH2");
    CHECK(S.magic == MAGIC_SAFE && !n_fpga_writes && !n_sweeps, "safe mode: an SCPI command did something");
    set("UART");                                         /* near misses of UPDATE / REBOOT */
    set("U");
    set("RESET");
    decode_task(2);
    CHECK(S.magic == MAGIC_SAFE && !n_update && !n_reboot, "safe mode: a near miss was taken (magic %08X)", (unsigned)S.magic);
    set("UPDATE");
    CHECK(S.magic == MAGIC_SAFE_UPDATE && !n_update, "safe mode UPDATE must wait for the main loop");
    n_save_key = 0;
    save_menu_key(3);
    CHECK(n_save_key == 1, "pending safe-mode update: Save key 4 is not the stock one");
    decode_task(2);
    CHECK(n_update == 1 && S.magic == MAGIC_SAFE_REBOOT, "safe mode UPDATE: %u calls, magic %08X", n_update, (unsigned)S.magic);
    save_menu_key(3);
    CHECK(n_save_key == 2, "safe mode, waiting for the restart: Save key 4 is not the stock one");
    decode_task(2);
    CHECK(n_update == 1, "safe mode UPDATE armed twice");
    f_ms = 100;                                          /* a warm restart does not end safe mode */
    decode_task(2);
    key_hook(1);
    CHECK(safe_mode(), "safe mode ended by a restart");
    memset(&S, 0, sizeof S);                             /* power-off: back to normal for the rest */
    f_ms = 900000;
    decode_menu_enter(0);
    CHECK(S.magic == MAGIC, "could not leave safe mode after a power cycle");

    /* 11. screenshot wait, colour test, uptime */
    delay_total = 0;
    f_scpi_query = 1;
    scpi_snap("");
    f_scpi_query = 0;
    CHECK(delay_total == 100 + 40 * 50, "screenshot waits %u ms in total", delay_total);
    set_mode(P_DMX);
    S.ch = SRC_CH1;
    /* (TEST, the colour swatches, was taken out 2026-12-04: 40.15) */
    f_ms = 123456;
    CHECK(strstr(report(), " up=123456"), "uptime missing: %s", reply);
    f_ms = 900000;

    /* 12. hands-off update and restart */
    decode_menu_enter(0);
    set_mode(P_DMX);
    f_ms = 500000;
    counters_reset();
    n_reboot = 0;
    set("LOG ON");
    set("UPDATE");
    CHECK(S.hunt == HUNT_UPDATE && !n_update && !n_reboot, "UPDATE must wait for the main loop");
    decode_task(2);
    CHECK(n_update == 1 && !n_reboot && S.hunt == HUNT_REBOOT && !S.logging, "UPDATE: armed %u, restarts %u, hunt %u", n_update, n_reboot, S.hunt);
    set("HUNT");
    CHECK(S.hunt == HUNT_REBOOT, "a hunt started while waiting for the restart");
    set("UPDATE 240");
    decode_task(2);
    CHECK(n_update == 1 && S.hunt == HUNT_REBOOT, "a second UPDATE armed again: %u", n_update);
    f_ms += 44000;
    decode_task(2);
    CHECK(!n_reboot, "restarted before the 45 s default");
    f_ms += 1000;
    decode_task(2);
    CHECK(n_reboot == 1 && n_update == 1 && S.hunt == HUNT_OFF, "no restart at 45 s: %u (hunt %u)", n_reboot, S.hunt);
    CHECK(S.magic != MAGIC && !safe_mode(), "the state block outlives the restart: %08X", (unsigned)S.magic);
    decode_task(2);
    CHECK(n_reboot == 1, "restarted twice");
    n_reboot = 0;                                        /* a chosen delay */
    set("UPDATE 20");
    decode_task(2);
    f_ms += 19000;
    decode_task(2);
    CHECK(!n_reboot, "UPDATE 20: restarted early");
    f_ms += 1000;
    decode_task(2);
    CHECK(n_reboot == 1, "UPDATE 20: no restart at 20 s");
    n_reboot = 0;                                        /* clamped to 10 .. 240 s */
    set("UPDATE 3");
    decode_task(2);
    f_ms += 9000;
    decode_task(2);
    CHECK(!n_reboot, "UPDATE 3: restarted before 10 s");
    f_ms += 1000;
    decode_task(2);
    CHECK(n_reboot == 1, "UPDATE 3: no restart at 10 s");
    n_reboot = 0;
    set("UPDATE 999");
    decode_task(2);
    f_ms += 239000;
    decode_task(2);
    CHECK(!n_reboot, "UPDATE 999: restarted before 240 s");
    f_ms += 1000;
    decode_task(2);
    CHECK(n_reboot == 1, "UPDATE 999: no restart at 240 s");
    n_reboot = 0;                                        /* STOP calls the restart off */
    set("UPDATE 10");
    decode_task(2);
    set("STOP");
    f_ms += 20000;
    decode_task(2);
    CHECK(!n_reboot && S.hunt == HUNT_OFF, "STOP did not cancel the restart");
    n_update = 0;                                        /* only the words themselves: `:DECode UART` */
    set("UART");                                         /* (for PROTO UART) must not arm an update */
    set("U");
    set("UP");
    decode_task(2);
    CHECK(S.hunt == HUNT_OFF && !n_update && !n_reboot, "a near miss of UPDATE was taken: hunt %u", S.hunt);
    f_stopped = 0;
    set("RESET");
    set("RE");
    decode_task(2);
    CHECK(S.hunt == HUNT_OFF && !n_reboot, "a near miss of REBOOT was taken: hunt %u", S.hunt);
    n_update = 0;                                        /* REBOOT: no arming, no wait */
    set("LOG ON");
    set("REBOOT");
    CHECK(!n_reboot && S.hunt == HUNT_REBOOT && !S.logging, "REBOOT must wait for the main loop");
    decode_task(2);
    CHECK(n_reboot == 1 && n_update == 0 && S.hunt == HUNT_OFF, "REBOOT: restarts %u, armed %u", n_reboot, n_update);
    n_reboot = 0;                                        /* RUN is still RUN */
    f_stopped = 1;
    set("PROTO MEAS");
    S.status = ST_NONE;
    if (load("data/meas_ch1.bin", 0)) {
        set("RUN");
        decode_task(2);
        CHECK(!n_reboot && S.hunt == HUNT_OFF && S.status == ST_OK, "RUN: restarts %u, status %u", n_reboot, S.status);
    }
    CHECK(strstr(report(), " build="), "build id missing: %s", reply);
    /* step 24: the model, as the factory block names it (what `:MODel?` answers): printable characters only, at
     * most 19, so that a damaged block cannot break the line */
    CHECK(strstr(report(), " model=HDS2202S_LS "), "the report does not name the model: %.300s", reply);
    strcpy(f_model, "HDS2102SE_LS");
    CHECK(strstr(report(), " model=HDS2102SE_LS "), "the report names another model: %.300s", reply);
    memset(f_model, 'A', sizeof f_model);               /* no NUL at all */
    f_model[3] = '\n';
    f_model[4] = ' ';
    CHECK(strstr(report(), " model=AAA?" "?AAAAAAAAAAAAAA "), "a damaged model name: %.300s", reply);
    memset(f_model, 0, sizeof f_model);
    CHECK(strstr(report(), " model=? "), "an empty model name: %.300s", reply);
    strcpy(f_model, "HDS2202S_LS");
    /* the same from safe mode; a restart ends safe mode */
    enter_safe();
    n_reboot = n_update = 0;
    set("UPDATE 10");
    decode_task(2);
    CHECK(n_update == 1 && !n_reboot && S.magic == MAGIC_SAFE_REBOOT, "safe UPDATE: armed %u, magic %08X", n_update, (unsigned)S.magic);
    CHECK(strstr(report(), "# safe mode") && strstr(reply, " build="), "safe mode report while waiting: %s", reply);
    f_ms += 9000;
    decode_task(2);
    CHECK(!n_reboot, "safe UPDATE 10: restarted early");
    f_ms += 1000;
    decode_task(2);
    CHECK(n_reboot == 1 && !safe_mode() && S.magic != MAGIC, "safe UPDATE 10: restarts %u, magic %08X", n_reboot, (unsigned)S.magic);
    decode_task(2);
    CHECK(n_reboot == 1, "safe mode: restarted twice");
    enter_safe();
    n_reboot = n_update = 0;
    set("RUN");                                          /* not REBOOT */
    decode_task(2);
    CHECK(!n_reboot && S.magic == MAGIC_SAFE, "safe mode: RUN restarted the scope");
    set("REBOOT");
    CHECK(!n_reboot, "safe REBOOT must wait for the main loop");
    decode_task(2);
    CHECK(n_reboot == 1 && n_update == 0 && !safe_mode(), "safe REBOOT: restarts %u, armed %u", n_reboot, n_update);
    memset(&S, 0, sizeof S);
    f_ms = 900000;
    decode_menu_enter(0);

    /* every mode and source: decode, report, overlay in each place, bar labels, the list in both layouts */
    for (int m = 0; m < M_END; m++)
        for (unsigned src = 0; src < SRC_COUNT; src++) {
            set_mode(m);
            S.ch = (uint8_t)src;
            make_pair(26, 5, 0);
            run_decode();
            emit_uart();
            report();
            for (unsigned pl = 0; pl < PLACE_COUNT; pl++) {
                S.place = (uint8_t)pl;
                overlay_flush(fb);
            }
            S.place = PLACE_BOTTOM;
            for (int k = 0; k < 4; k++)
                decode_menu_label(fb, k);
            for (unsigned sel = 0; sel < DECODE_MENU.nrows; sel++)
                for (int full = 0; full < 2; full++) {
                    S.menu = (menu_state_t){MENU_OPEN, (uint8_t)sel, (uint8_t)(sel > 7 ? sel - 7 : 0)};
                    f_set_style = (uint8_t)full;
                    overlay_flush(fb);
                }
            S.menu.flags = 0;
            f_set_style = 0;
        }
    CHECK(canaries_ok(), "something wrote outside the framebuffer");
    set_mode(P_DMX);
    S.ch = SRC_CH1;
    for (int rep = 0; rep < 3; rep++)
        for (int k = 0; k < 4; k++) {
            f_stopped = 1;
            decode_menu_key(k);
            for (int tick = 0; tick < 4; tick++) {       /* let a started hunt run a few passes */
                f_ms += 50;
                decode_task(2);
                overlay_flush(fb);
            }
            if (S.hunt)
                hunt_stop();
            for (int kk = 0; kk < 4; kk++)
                decode_menu_label(fb, kk);
        }
    CHECK(S.magic == MAGIC, "state block damaged");

    /* 13. :MEMory? - the next packet is filled while the previous one is on the bus */
    memset(&S, 0, sizeof S);
    f_ms = 900000;
    f_mode = 0;
    f_stopped = 1;
    f_depth_idx = 1;
    decode_menu_enter(0);
    for (unsigned k = 0; k < 8000; k++) {
        sig[0][k] = (int8_t)((int)(k % 201) - 100);
        sig[1][k] = (int8_t)((int)(k * 3 % 199) - 99);
    }
    tick_runs = 1;
    counters_reset();
    mem_query(-1);
    CHECK(host_n == 8004 && rx_len() == 8000 && host_pkts == 126 && data_packets_full(),
          "8K: %u bytes in %u packets, length field %u", host_n, host_pkts, (unsigned)rx_len());
    CHECK(!memcmp(host_rx + 4, sig[0], 8000), "8K: the samples are not those of CH1");
    CHECK(!usb_overruns && !usb_bad_args, "8K: %u packets armed over one in flight, %u bad arm calls", usb_overruns, usb_bad_args);
    CHECK(reads_in_flight >= 7900, "8K: filling and sending do not overlap (%u of 8000 reads with a packet on the bus)", reads_in_flight);
    CHECK(mem_us < host_pkts * FLIGHT_NS / 1000 + 300, "8K took %u us, the %u packets alone are %u us on the bus",
          (unsigned)mem_us, host_pkts, host_pkts * FLIGHT_NS / 1000);
    CHECK(!usb_armed && usb_busy == 0, "8K: returned with the last packet still on the bus");
    CHECK(readout_mode == 0 && reg_4d == 1 && n_requests == 1 && n_acq_apply == 1,
          "8K: readout mode %d, 0x4D %d, %u requests, window restored %u times", readout_mode, reg_4d, n_requests, n_acq_apply);
    f_depth_idx = 0;                                     /* 4K: 62 full packets and one of 32 bytes */
    mem_query(-1);
    CHECK(host_n == 4004 && rx_len() == 4000 && host_pkts == 64 && data_packets_full() && host_len[63] == 32 &&
          !memcmp(host_rx + 4, sig[0], 4000) && !usb_overruns && !usb_armed,
          "4K: %u bytes in %u packets, last %u, overruns %u", host_n, host_pkts, host_len[63], usb_overruns);
    f_depth_idx = 1;
    f_stopped = 0;                                       /* running: the length 0 and nothing else */
    counters_reset();
    mem_query(-1);
    CHECK(host_n == 4 && rx_len() == 0 && !n_fpga_writes && !usb_armed, "running: %u bytes, length %u, %u FPGA writes",
          host_n, (unsigned)rx_len(), n_fpga_writes);
    f_stopped = 1;
    S.hunt = HUNT_WAIT;                                  /* a hunt owns the acquisition */
    mem_query(-1);
    CHECK(host_n == 4 && rx_len() == 0, "hunting: %u bytes", host_n);
    S.hunt = HUNT_OFF;
    /* the host stops reading after the length and 10 packets: one wait, then nothing more is sent */
    counters_reset();
    mem_query(11);
    CHECK(host_n == 4 + 640 && !memcmp(host_rx + 4, sig[0], 640), "stopped host: it got %u bytes", host_n);
    CHECK(usb_arms == 12, "stopped host: %u packets were armed after the one it did not take", usb_arms - 12);
    CHECK(mem_ms >= 99 && mem_ms <= 110, "stopped host: the handler took %u ms (one wait of 100 ms expected)", (unsigned)mem_ms);
    CHECK(!usb_overruns, "stopped host: %u packets armed over the one in flight", usb_overruns);
    CHECK(readout_mode == 0 && reg_4d == 1 && n_acq_apply == 1 && n_redraws == 1,
          "stopped host: readout mode %d, 0x4D %d, window restored %u times, %u redraws", readout_mode, reg_4d, n_acq_apply, n_redraws);
    CHECK(S.magic == MAGIC && S.hunt == HUNT_OFF && S.ch == SRC_CH1, "stopped host: the state changed");
    mem_query(-1);                                       /* the next query is complete, and does not wait for the dropped packet */
    CHECK(host_n == 8004 && !memcmp(host_rx + 4, sig[0], 8000) && !usb_overruns && mem_ms <= 10,
          "after a stopped host: %u bytes, %u overruns, %u ms", host_n, usb_overruns, (unsigned)mem_ms);
    counters_reset();                                    /* nobody reads at all: the capture is not even read out */
    mem_query(0);
    CHECK(host_n == 0 && usb_arms == 1 && mem_ms >= 99 && mem_ms <= 105 && !n_fpga_writes,
          "no reader: %u packets armed, %u ms, %u FPGA writes", usb_arms, (unsigned)mem_ms, n_fpga_writes);
    tick_runs = 0;                                       /* the same without the 1 ms tick: still bounded */
    mem_query(0);
    CHECK(usb_arms == 1 && usb_polls > 1000000 && usb_polls <= 4000100, "no reader, no tick: %u packets armed, %u looks at the flag",
          usb_arms, usb_polls);
    tick_runs = 1;
    host_flight_ns = 90000000;                           /* a host that takes a packet every 90 ms: given up */
    counters_reset();                                    /* after 2 s (the watchdog allows 12.8 s) */
    mem_query(-1);
    CHECK(mem_ms >= 1900 && mem_ms <= 2200 && host_n < 8004 && !usb_overruns && readout_mode == 0 && n_acq_apply == 1,
          "slow host: %u ms, %u bytes, readout mode %d", (unsigned)mem_ms, host_n, readout_mode);
    host_flight_ns = FLIGHT_NS;
    mem_query(-1);
    CHECK(host_n == 8004 && !memcmp(host_rx + 4, sig[0], 8000), "after a slow host: %u bytes", host_n);

    /* 14. :MEMory BOTH: both channels of the capture in one transfer, CH1 first */
    set("DIFF");                                         /* the decoder's source stays what it is */
    scpi_memory("BOTH");
    counters_reset();
    mem_query(-1);
    CHECK(host_n == 16004 && rx_len() == 16000 && host_pkts == 251 && data_packets_full(),
          "BOTH 8K: %u bytes in %u packets, length field %u", host_n, host_pkts, (unsigned)rx_len());
    {
        int same = 1;
        for (unsigned k = 0; k < 8000; k++)
            same &= host_rx[4 + 2 * k] == (uint8_t)sig[0][k] && host_rx[5 + 2 * k] == (uint8_t)sig[1][k];
        CHECK(same, "BOTH: not CH1, CH2, CH1, CH2 ...");
    }
    CHECK(n_requests == 1, "BOTH: %u readout requests (both channels must come from one)", n_requests);
    CHECK(!usb_overruns && !usb_bad_args && reads_in_flight >= 15800 && !usb_armed && readout_mode == 0 && n_acq_apply == 1,
          "BOTH: overruns %u, reads in flight %u, readout mode %d", usb_overruns, reads_in_flight, readout_mode);
    CHECK(S.ch == SRC_DIFF && strstr(report(), "src=CH1-CH2"), "BOTH changed the decoder's source: %u", S.ch);
    {   /* a single-channel read is that channel's half of the pair read, sample for sample */
        static uint8_t both[16000];
        memcpy(both, host_rx + 4, sizeof both);
        for (int c = 0; c < 2; c++) {
            unsigned diff = 0, first = 0;
            scpi_memory(c ? "CH2" : "CH1");
            mem_query(-1);
            for (unsigned k = 0; k < 8000; k++)
                if (host_rx[4 + k] != both[2 * k + (unsigned)c] && !diff++)
                    first = k;
            CHECK(host_n == 8004 && !diff, ":MEMory CH%d differs from its half of :MEMory BOTH in %u samples, first at %u", c + 1, diff, first);
        }
        set("DIFF");
        scpi_memory("BOTH");
    }
    f_depth_idx = 0;
    mem_query(-1);
    CHECK(host_n == 8004 && rx_len() == 8000 && host_rx[4 + 7998] == (uint8_t)sig[0][3999] && host_rx[4 + 7999] == (uint8_t)sig[1][3999],
          "BOTH 4K: %u bytes, length field %u", host_n, (unsigned)rx_len());
    f_depth_idx = 1;
    f_stopped = 0;
    mem_query(-1);
    CHECK(host_n == 4 && rx_len() == 0, "BOTH while running: %u bytes", host_n);
    f_stopped = 1;
    counters_reset();
    mem_query(6);                                        /* the host stops here too */
    CHECK(host_n == 4 + 320 && usb_arms == 7 && mem_ms >= 99 && mem_ms <= 115 && readout_mode == 0 && n_acq_apply == 1,
          "BOTH, stopped host: %u bytes, %u arms, %u ms, readout mode %d", host_n, usb_arms, (unsigned)mem_ms, readout_mode);
    set("CH1");                                          /* :DECode CH1 is the decoder's source only */
    mem_query(-1);
    CHECK(S.ch == SRC_CH1 && rx_len() == 16000, ":DECode CH1 after :MEMory BOTH: source %u, length %u", S.ch, (unsigned)rx_len());
    scpi_memory("CH2");                                  /* the single sources still work, and end BOTH */
    mem_query(-1);
    CHECK(S.ch == SRC_CH2 && host_n == 8004 && rx_len() == 8000 && !memcmp(host_rx + 4, sig[1], 8000), ":MEMory CH2: source %u, %u bytes", S.ch, host_n);
    scpi_memory("CH1");
    mem_query(-1);
    CHECK(S.ch == SRC_CH1 && host_n == 8004 && !memcmp(host_rx + 4, sig[0], 8000), ":MEMory CH1: source %u, %u bytes", S.ch, host_n);
    scpi_memory("DIFF");
    mem_query(-1);
    {
        int same = host_n == 8004;
        for (unsigned k = 0; k < 8000; k++)
            same &= host_rx[4 + k] == (uint8_t)diff_sample(sig[0][k], sig[1][k], ch_pos[0], ch_pos[1], ana_vratio_q8());
        CHECK(S.ch == SRC_DIFF && same && !usb_overruns, ":MEMory DIFF: source %u, %u bytes", S.ch, host_n);
    }
    scpi_memory("BOTH");
    CHECK(S.ch == SRC_DIFF, ":MEMory BOTH changed the source to %u", S.ch);
    scpi_memory("CH1");
    CHECK(sizeof S == 520, "the state block is %u bytes", (unsigned)sizeof S);
    tick_runs = 0;

    /* 15. :DECode? ends with the line "# end" */
    {
        static const char END[] = "\n# end\n";
        const char *r = report();
        CHECK(!strncmp(r, "# proto=", 8) && reply_n > 7 && !strcmp(r + reply_n - 7, END) && count_str(r, "# end") == 1 && count_str(r, "\n") == 2,
              "idle report: %s", r);
        if (load("data/meas_ch1.bin", 0)) {
            ch_pos[0] = -25;
            run_decode();
            r = report();
            CHECK(pkt_count(&S.dec) == 2 && count_str(r, "\n") == 4 && !strcmp(r + reply_n - 7, END) && count_str(r, "# end") == 1,
                  "report with packets: %s", r);
            set("PROTO MEAS");
            run_decode();
            r = report();
            CHECK(count_str(r, "\n") >= 3 && !strcmp(r + reply_n - 7, END) && count_str(r, "# end") == 1, "analysis report: %s", r);
            set("PROTO DMX");
        } else {
            SKIP("data/meas_ch1.bin missing");
        }
        enter_safe();
        r = report();
        CHECK(!strncmp(r, "# safe mode", 11) && strstr(r, " build=") && count_str(r, "\n") == 2 && !strcmp(r + reply_n - 7, END),
              "safe mode report: %s", r);
        mem_query(-1);                                   /* (safe mode: the length 0 through the stock send) */
        CHECK(host_n == 4 && rx_len() == 0, "safe mode :MEMory?: %u bytes", host_n);
        scpi_memory("BOTH");
        CHECK(S.magic == MAGIC_SAFE, "safe mode: :MEMory BOTH changed the block");
        memset(&S, 0, sizeof S);
        f_ms = 900000;
        decode_menu_enter(0);
    }

    /* 16. :DECode KEY <n>: one press and release of a key */
    stock_arrows = 1;
    f_menu_cur = 6;
    f_menu_visible = 1;
    f_key_latch = 0;                                     /* the last physical key was not an arrow */
    arrow_up();
    f_key_remote = 12;                                   /* the stock fault first: a :PRACTISE:KEYSET arrow ... */
    pass();
    CHECK(arrow_events == 1 && last_arrow_step == 1 && f_key_first == 1, "model: a KEYSET arrow is one step");
    for (int i = 0; i < 40; i++)
        pass();
    CHECK(f_key_first == 1 && f_key_hold > 1000, "model: nothing releases a KEYSET arrow");
    f_key_remote = 12;                                   /* ... makes the next one part of a held key */
    pass();
    CHECK(arrow_events == 2 && last_arrow_step != 1, "model: the second KEYSET arrow made %d steps", last_arrow_step);
    arrow_events = arrow_steps = 0;                      /* from that state: KEY 12 is one step */
    n_keys = 0;
    set("KEY 12");
    CHECK(f_key_remote == 12, "KEY 12 left %u for the key task", f_key_remote);
    pass();
    CHECK(n_keys == 1 && last_key == 12 && arrow_events == 1 && arrow_steps == 1 && !f_key_remote,
          "KEY 12: %u keys, %d arrow events, %d steps", n_keys, arrow_events, arrow_steps);
    pass();                                              /* and it is released on the next pass */
    CHECK(!f_key_first && !f_key_hold && f_key_slot == 100 && n_keys == 1, "KEY 12 was not released: first %u, hold %u",
          (unsigned)f_key_first, (unsigned)f_key_hold);
    for (int i = 0; i < 40; i++)
        pass();
    phys_key = 13;                                       /* so a later press of a real arrow starts as a new press */
    pass();
    CHECK(arrow_events == 2 && last_arrow_step == 1, "a physical arrow after KEY 12 made %d steps", last_arrow_step);
    phys_key = 0;
    pass();
    arrow_events = arrow_steps = 0;                      /* one key per pass, no idle pass in between */
    for (int i = 0; i < 4; i++) {
        set("KEY 11");
        pass();
    }
    CHECK(arrow_events == 4 && arrow_steps == 4, "four KEY 11 in a row: %d events, %d steps", arrow_events, arrow_steps);
    pass();
    repeat_ok = 0;                                       /* a target without repeats (V/div): the same */
    arrow_events = arrow_steps = 0;
    for (int i = 0; i < 3; i++) {
        set("KEY 13");
        pass();
        pass();
    }
    CHECK(arrow_events == 3 && arrow_steps == 3, "three KEY 13 without repeats: %d steps", arrow_steps);
    repeat_ok = 1;
    n_keys = 0;                                          /* the other keys: delivered once */
    static const int plain[] = {1, 2, 3, 4, 5, 6, 7, 8, 10, 15, 16, 17, 18};
    for (unsigned i = 0; i < sizeof plain / sizeof plain[0]; i++) {
        char cmd[12];
        unsigned before = n_keys;
        snprintf(cmd, sizeof cmd, i & 1 ? "key %d" : "KEY %d", plain[i]);
        f_key_latch = 0;
        set(cmd);
        pass();
        pass();
        CHECK(n_keys == before + 1 && last_key == plain[i] && !f_key_latch && !f_key_remote, "%s: %u deliveries, last %d",
              cmd, n_keys - before, last_key);
    }
    static const char *const refused[] = {"KEY 9", "KEY 0", "KEY 19", "KEY 100", "KEY 1000", "KEY", "KEY ", "KEY x", "KEY 1x", "KEY -1",
                                          "KEY 1 2", "KEY 12 ", "K 12", "KE 12", "K", "KEX 12", "KEY 9 "};
    arrow_up();
    f_key_latch = 0;
    for (unsigned i = 0; i < sizeof refused / sizeof refused[0]; i++) {
        set(refused[i]);
        CHECK(!f_key_remote && !f_key_latch && f_key_slot == 100, "'%s' was taken as key %u", refused[i], f_key_remote);
        f_key_remote = 0;
    }
    n_keys = 0;
    pass();
    CHECK(!n_keys, "a refused key reached the key task");
    phys_key = 5;                                        /* a key held on the panel keeps its own release */
    pass();
    set("KEY 12");
    CHECK(f_key_latch == 5, "KEY 12 replaced the latched key 5 by %u", f_key_latch);
    pass();
    phys_key = 0;
    pass();
    pass();
    CHECK(n_keys == 2 && last_key == 5, "a physical key held across KEY 12 was lost: %u keys, last %d", n_keys, last_key);
    arrow_events = arrow_steps = 0;
    set("KEY 12");
    pass();
    pass();
    CHECK(arrow_events == 1 && arrow_steps == 1 && !f_key_first, "KEY 12 after that: %d steps, first %u", arrow_steps, (unsigned)f_key_first);
    soft_key(3);                                         /* the list open: the arrows are the list's */
    n_keys = 0;
    S.ch = SRC_CH1;
    f_key_latch = 0;
    set("KEY 12");
    pass();
    CHECK(list_open() && S.menu.sel == 1 && n_keys == 0, "list, KEY 12: sel %u, %u keys to the firmware", S.menu.sel, n_keys);
    set("KEY 14");
    pass();
    CHECK(S.ch == SRC_CH2 && n_keys == 0, "list, KEY 14 on Source: %u", S.ch);
    set("KEY 13");
    pass();
    CHECK(S.ch == SRC_CH1 && n_keys == 0, "list, KEY 13 on Source: %u", S.ch);
    for (int i = 0; i < 3; i++) {                        /* the same arrow on consecutive passes */
        set("KEY 12");
        pass();
    }
    CHECK(S.menu.sel == 4, "list, three KEY 12 in a row: sel %u", S.menu.sel);
    pass();
    phys_key = 12;                                       /* after a real press of the same arrow, too */
    pass();
    phys_key = 0;
    pass();
    CHECK(S.menu.sel == 5 && f_key_latch == 12, "list, physical down: sel %u", S.menu.sel);
    set("KEY 12");
    pass();
    set("KEY 12");
    pass();
    set("KEY 11");
    pass();
    CHECK(S.menu.sel == 6 && n_keys == 0, "list, KEY 12 12 11 after a physical 12: sel %u", S.menu.sel);
    pass();
    CHECK(!f_key_first, "list: the arrow pacing was left as a held key");
    set("KEY 8");                                        /* Back closes the list */
    pass();
    CHECK(!list_open() && n_keys == 0, "list, KEY 8: open %d, %u keys to the firmware", list_open(), n_keys);
    f_mode = 1;                                          /* generator mode: the stock handler paces it the same way */
    arrow_events = arrow_steps = 0;
    n_gen_keys = 0;
    f_key_latch = 0;
    for (int i = 0; i < 2; i++) {
        set("KEY 12");
        pass();
    }
    pass();
    CHECK(n_gen_keys == 2 && arrow_steps == 2 && !f_key_first, "generator mode: %u keys, %d steps, first %u", n_gen_keys, arrow_steps,
          (unsigned)f_key_first);
    f_mode = 0;
    reply_n = 0;                                         /* the query form is still the report */
    f_scpi_query = 1;
    scpi_decode("KEY 12");
    f_scpi_query = 0;
    CHECK(!f_key_remote && !strncmp(reply, "# proto=", 8), "a query with KEY in its argument pressed a key");
    enter_safe();                                        /* not in safe mode */
    f_key_latch = 0;
    set("KEY 12");
    set("KEY 18");
    CHECK(!f_key_remote && !f_key_latch && S.magic == MAGIC_SAFE, "safe mode: KEY left key %u", f_key_remote);
    memset(&S, 0, sizeof S);
    f_ms = 900000;
    decode_menu_enter(0);
    stock_arrows = 0;
    arrow_up();
    f_key_latch = 0;

    /* 17. :DECode COLour <n> <hhhh>: one palette register, nothing kept */
    {
        uint8_t keep[sizeof S];
        set("DIFF");
        memcpy(keep, &S, sizeof S);
        counters_reset();
        set("COL 5 F800");
        CHECK(n_fpga_writes == 1 && n_pal == 1 && pal_reg == 0xC2 && pal_val == 0xF800, "COL 5 F800: %u writes, last 0x%02X = %04X",
              n_fpga_writes, pal_reg, pal_val);
        set("COLour 3 0000");
        CHECK(n_pal == 2 && pal_reg == 0xC0 && pal_val == 0, "COLour 3 0000: 0x%02X = %04X", pal_reg, pal_val);
        set("colour 15 07e0");
        CHECK(n_pal == 3 && pal_reg == 0xCC && pal_val == 0x07E0, "colour 15 07e0: 0x%02X = %04X", pal_reg, pal_val);
        set("COLOUR 10 aBcD");
        CHECK(n_pal == 4 && pal_reg == 0xC7 && pal_val == 0xABCD, "COLOUR 10 aBcD: 0x%02X = %04X", pal_reg, pal_val);
        set("COL 9  FFFF");
        CHECK(n_pal == 5 && pal_reg == 0xC6 && pal_val == 0xFFFF && n_fpga_writes == 5, "COL 9  FFFF: 0x%02X = %04X", pal_reg, pal_val);
        CHECK(!memcmp(keep, &S, sizeof S), "COLour changed the state block");
        set("COL 16 9CD3");                              /* 16 = register 0xCD, which no framebuffer index shows */
        CHECK(n_pal == 6 && pal_reg == 0xCD && pal_val == 0x9CD3 && n_fpga_writes == 6, "COL 16 9CD3: 0x%02X = %04X", pal_reg, pal_val);
        static const char *const bad[] = {"COL 2 F800", "COL 17 F800", "COL 0 F800", "COL 1 F800", "COL 99 F800", "COL 100 F800",
                                          "COL 5", "COL 5 ", "COL", "COL ", "COLOUR", "COL 5 F80", "COL 5 F8000", "COL 5 F80G",
                                          "COL 5 0x1F", "COL 5 F800 1", "COL 5 F800 ", "COL 5 F800x", "COL x F800", "COL 5F800",
                                          "COL -5 F800", "COL 5 -800", "COL 5,F800", "COL F800 5", "COL 5 F8 00"};
        counters_reset();
        for (unsigned i = 0; i < sizeof bad / sizeof bad[0]; i++) {
            set(bad[i]);
            CHECK(!n_fpga_writes && !memcmp(keep, &S, sizeof S), "'%s': %u FPGA writes (0x%02X = %04X), source %u", bad[i],
                  n_fpga_writes, pal_reg, pal_val, S.ch);
            n_fpga_writes = 0;
            memcpy(&S, keep, sizeof S);
        }
        set("CH2");                                      /* the one-letter CH1 / CH2 still work */
        CHECK(S.ch == SRC_CH2 && !n_fpga_writes, ":DECode CH2 after COLour: source %u", S.ch);
        set("CH1");
        CHECK(S.ch == SRC_CH1, ":DECode CH1: source %u", S.ch);
        set("ch2");
        CHECK(S.ch == SRC_CH2, ":DECode ch2: source %u", S.ch);
        set("CH1");
        enter_safe();                                    /* not in safe mode */
        counters_reset();
        set("COL 5 F800");
        CHECK(!n_fpga_writes && S.magic == MAGIC_SAFE, "safe mode: COLour wrote %u registers", n_fpga_writes);
        memset(&S, 0, sizeof S);
        f_ms = 900000;
        decode_menu_enter(0);
    }
    CHECK(S.magic == MAGIC, "state block damaged");

    /* 18. :MEMory? W <start> <count>: any window of the FPGA's capture memory, as CH1 / CH2 pairs */
    {
        static uint8_t plain[8004];
        uint8_t keep[sizeof S];
        f_stopped = 1;
        f_mode = 0;
        f_depth_idx = 1;
        tick_runs = 1;
        scpi_memory("CH1");
        mem_query(-1);                                   /* the plain query, to compare with afterwards */
        CHECK(host_n == 8004 && win_start_arg == 0 && win_count_arg == 8000, "plain query: %u bytes, window (%d, %u)", host_n,
              (int)win_start_arg, (unsigned)win_count_arg);
        memcpy(plain, host_rx, sizeof plain);
        memcpy(keep, &S, sizeof S);
        counters_reset();
        n_windows = 0;
        mem_query_arg("W -100 300", -1);
        CHECK(rx_len() == 600 && host_len[0] == 4 && pairs_are(-100, 300), "W -100 300: %u bytes, length field %u", host_n, (unsigned)rx_len());
        CHECK(n_windows == 1 && win_start_arg == 0xFFFFFF9Cu && win_count_arg == 300 && n_requests == 1,
              "W -100 300: %u window calls, start %08X, count %u", n_windows, (unsigned)win_start_arg, (unsigned)win_count_arg);
        CHECK(readout_mode == 0 && reg_4d == 1 && n_acq_apply == 1 && !usb_overruns && !usb_bad_args && !usb_armed,
              "W -100 300: readout mode %d, window restored %u times, overruns %u", readout_mode, n_acq_apply, usb_overruns);
        CHECK(!memcmp(keep, &S, sizeof S), "W changed the state block");
        mem_query_arg("W -12000 20000", -1);             /* the planned device test */
        CHECK(rx_len() == 40000 && pairs_are(-12000, 20000) && win_start_arg == (uint32_t)-12000 && win_count_arg == 20000 && !usb_overruns,
              "W -12000 20000: %u bytes, start %d", host_n, (int)win_start_arg);
        mem_query_arg("W 0 32768", -1);                  /* the limits */
        CHECK(rx_len() == 65536 && pairs_are(0, 32768) && host_pkts == 1025 && !usb_overruns && mem_ms < 200,
              "W 0 32768: %u bytes in %u packets, %u ms", host_n, host_pkts, (unsigned)mem_ms);
        mem_query_arg("W -32768 1", -1);
        CHECK(rx_len() == 2 && pairs_are(-32768, 1) && win_start_arg == 0xFFFF8000u, "W -32768 1: %u bytes, start %08X", host_n, (unsigned)win_start_arg);
        mem_query_arg("W 32767 2", -1);
        CHECK(rx_len() == 4 && pairs_are(32767, 2), "W 32767 2: %u bytes", host_n);
        mem_query_arg("w 5 2", -1);
        CHECK(pairs_are(5, 2), "w 5 2: %u bytes", host_n);
        mem_query_arg("W  7   3", -1);
        CHECK(pairs_are(7, 3), "W with more spaces: %u bytes", host_n);
        scpi_memory("BOTH");                             /* it does not depend on the BOTH switch, nor change it */
        mem_query_arg("W 10 4", -1);
        CHECK(pairs_are(10, 4), "W 10 4 with BOTH on: %u bytes", host_n);
        mem_query(-1);
        CHECK(rx_len() == 16000, "BOTH after W: length %u", (unsigned)rx_len());
        scpi_memory("CH1");
        static const char *const bad[] = {"W", "W ", "W 0", "W 0 ", "W 0 0", "W 0 32769", "W 0 99999", "W -32769 10", "W 32768 10",
                                          "W x 10", "W 0 x", "W 0 10 5", "W 0 10x", "W --5 10", "W 5 -10", "W +5 10", "W0 10",
                                          "W - 10", "W 0 10 ", "W 123456 10", "W 0 123456", "W -0x10 5", "W 0,10", "WINDOW"};
        for (unsigned i = 0; i < sizeof bad / sizeof bad[0]; i++) {
            counters_reset();
            mem_query_arg(bad[i], -1);
            CHECK(host_n == 4 && rx_len() == 0 && !n_fpga_writes && !usb_armed, "'%s': %u bytes, length %u, %u FPGA writes", bad[i],
                  host_n, (unsigned)rx_len(), n_fpga_writes);
        }
        /* 18b. The bench instrument of step 20: the capture memory read while the scope RUNS, to find out
         * whether samples can be had as a stream. The stock screen query reads its decimated window
         * through the same engine while running and without readout mode (read_samples 0x080400B0),
         * and in roll mode the record scrolls on. `:DECode X 400 + d`, in RAM2 (none after a start):
         * bit 0 = `:MEMory?` and `:MEMory? W` answer while running too; bit 1 = the readout does not
         * enter readout mode (no 0x39, no wait for 0x4E, 0x4D alone at its end); bit 2 = the display
         * window is not put back after the read. `:DECode X 411` / `X 410` write the FPGA's roll flag
         * (0x26) 1 / 0. The report's first line gains " fp=<0x3C>/<0x3E>/<0x3F>/<0x49>": trigger status,
         * acquisition stopped, samples so far in roll, a ready flag - read when the report is asked for. */
        f_stopped = 0;                                   /* running */
        counters_reset();
        mem_query_arg("W 0 100", -1);
        CHECK(host_n == 4 && rx_len() == 0 && !n_fpga_writes, "running, no instrument: %u bytes, %u FPGA writes", host_n, n_fpga_writes);
        set("X 401");
        counters_reset();
        n_windows = n_mode_writes = 0;
        mem_query_arg("W 0 100", -1);
        CHECK(rx_len() == 200 && pairs_are(0, 100) && n_windows == 1 && n_mode_writes == 2 && readout_mode == 0 && reg_4d == 1,
              "X 401, running: %u bytes, %u mode writes", (unsigned)rx_len(), n_mode_writes);
        CHECK(n_acq_apply == 0, "X 401, running: the stopped screen's window was applied %u times to a running scope", n_acq_apply);
        mem_query(-1);                                   /* the plain query answers too */
        CHECK(rx_len() == 8000, "X 401, running, plain query: length %u", (unsigned)rx_len());
        set("X 403");                                    /* ... and without readout mode */
        counters_reset();
        n_windows = n_mode_writes = 0;
        reg_4d = 0;
        unsigned before = delay_total;
        mem_query_arg("W 50 100", -1);
        CHECK(rx_len() == 200 && pairs_are(50, 100) && n_windows == 1 && n_mode_writes == 0 && reg_4d == 1 && n_requests == 1 && delay_total == before,
              "X 403: %u bytes, %u mode writes, 0x4D %d, %u requests, %u ms of settle", (unsigned)rx_len(), n_mode_writes, reg_4d, n_requests, delay_total - before);
        f_stopped = 1;                                   /* stopped: bit 2 leaves the display window as the read left it */
        set("X 400");
        counters_reset();
        mem_query_arg("W 0 100", -1);
        CHECK(n_acq_apply == 1, "X 400, stopped: window restored %u times", n_acq_apply);
        set("X 404");
        counters_reset();
        mem_query_arg("W 0 100", -1);
        CHECK(rx_len() == 200 && n_acq_apply == 0 && n_redraws == 0, "X 404, stopped: window restored %u times, %u redraws", n_acq_apply, n_redraws);
        set("X 400");
        f_stopped = 0;
        counters_reset();
        mem_query_arg("W 0 100", -1);
        CHECK(host_n == 4 && rx_len() == 0, "X 400, running: %u bytes", host_n);
        f_stopped = 1;
        n_26_writes = 0;                                 /* the roll flag */
        set("X 411");
        CHECK(n_26_writes == 1 && reg_26 == 1, "X 411: %u writes of 0x26, value %d", n_26_writes, reg_26);
        set("X 410");
        CHECK(n_26_writes == 2 && reg_26 == 0, "X 410: %u writes of 0x26, value %d", n_26_writes, reg_26);
        set("X 412");                                    /* no such setting */
        set("X 408");
        CHECK(n_26_writes == 2, "X 412 / X 408 wrote the roll flag");
        mem_query_arg("W 0 100", -1);
        CHECK(rx_len() == 200 && n_mode_writes, "X 408 changed the instrument");
        f_reg_3c = 3;
        f_reg_3e = 0;
        f_reg_3f = 2718;
        f_reg_49 = 1;
        {
            char want[48];
            snprintf(want, sizeof want, " fp=3/0/2718/1/24/%u glitch=0 build=", f_tb_idx);
            CHECK(strstr(report(), want), "the report's fp=: %.40s (wanted%s)", strstr(report(), " fp=") ? strstr(report(), " fp=") : "none", want);
        }
        /* 18c. Step 21: the time base from which the stock firmware rolls. Roll is its only free-running
         * mode: with the instrument above, reads of the record while it rolls continued each other bit
         * for bit on the scope (2.5 kSa/s at 100 ms/div, analysis/stream_dev). The stock firmware
         * compares the time base index with one byte of its RAM (0x20000120, set once at start-up to
         * the index of 100 ms/div) and rolls from there on. `:DECode X 500 + k` puts that byte k time
         * base steps lower (k = 0 .. 12; X 500 = as the firmware set it); the report's fp= shows it
         * and the time base index behind its four registers. */
        f_roll_tb = 24;
        set("X 503");
        CHECK(f_roll_tb == 21, "X 503: the roll threshold is %u", f_roll_tb);
        set("X 506");                                    /* counted from the firmware's own value, not from the last one */
        CHECK(f_roll_tb == 18, "X 506: the roll threshold is %u", f_roll_tb);
        set("X 512");
        CHECK(f_roll_tb == 12, "X 512: the roll threshold is %u", f_roll_tb);
        set("X 513");                                    /* no such setting */
        set("X 599");
        CHECK(f_roll_tb == 12, "X 513 / X 599 changed the roll threshold: %u", f_roll_tb);
        set("X 500");
        CHECK(f_roll_tb == 24, "X 500: the roll threshold is %u", f_roll_tb);
        CHECK(n_26_writes == 2 && f_set_menus != 2, "X 50k wrote the roll flag or the strips");
        set("X 400");                                    /* the strips are not touched by any of it */
        CHECK(f_set_menus != 2, "X 400: Menus %u", f_set_menus);
        CHECK(f_roll_tb == 24, "the instrument's other settings moved the roll threshold: %u", f_roll_tb);
        mem_query_arg("X", -1);                          /* any other text after "? " is ignored, as it always was */
        CHECK(host_n == 8004 && !memcmp(host_rx, plain, sizeof plain), "'X' after the query mark: %u bytes", host_n);
        f_stopped = 0;                                   /* the same conditions as the plain query */
        counters_reset();
        mem_query_arg("W 0 10", -1);
        CHECK(host_n == 4 && rx_len() == 0 && !n_fpga_writes, "W while running: %u bytes, %u FPGA writes", host_n, n_fpga_writes);
        f_stopped = 1;
        S.hunt = HUNT_WAIT;
        mem_query_arg("W 0 10", -1);
        CHECK(host_n == 4 && rx_len() == 0, "W during a hunt: %u bytes", host_n);
        S.hunt = HUNT_OFF;
        f_mode = 2;
        mem_query_arg("W 0 10", -1);
        CHECK(host_n == 4 && rx_len() == 0, "W in multimeter mode: %u bytes", host_n);
        f_mode = 0;
        mem_query(-1);                                   /* and the plain query is what it was */
        CHECK(host_n == 8004 && !memcmp(host_rx, plain, sizeof plain) && win_start_arg == 0 && win_count_arg == 8000 && !memcmp(keep, &S, sizeof S),
              "plain query after W: %u bytes, window (%d, %u)", host_n, (int)win_start_arg, (unsigned)win_count_arg);
        counters_reset();                                /* the host stops: one wait, the readout still closed */
        mem_query_arg("W -50 2000", 6);
        CHECK(host_n == 4 + 320 && usb_arms == 7 && mem_ms >= 99 && mem_ms <= 115 && readout_mode == 0 && reg_4d == 1 && n_acq_apply == 1,
              "W, stopped host: %u bytes, %u arms, %u ms, readout mode %d", host_n, usb_arms, (unsigned)mem_ms, readout_mode);
        host_flight_ns = 90000000;                       /* a slow host: 2 s up to 16000 bytes, then len / 8 ms, at most 4 s */
        mem_query_arg("W 0 8000", -1);
        CHECK(mem_ms >= 1900 && mem_ms <= 2200, "slow host, W 0 8000: given up after %u ms", (unsigned)mem_ms);
        mem_query_arg("W 0 12000", -1);
        CHECK(mem_ms >= 2900 && mem_ms <= 3250, "slow host, W 0 12000: given up after %u ms", (unsigned)mem_ms);
        counters_reset();
        mem_query_arg("W 0 32768", -1);
        CHECK(mem_ms >= 3900 && mem_ms <= 4250 && readout_mode == 0 && n_acq_apply == 1, "slow host, W 0 32768: given up after %u ms", (unsigned)mem_ms);
        host_flight_ns = FLIGHT_NS;
        enter_safe();                                    /* safe mode: the length 0 */
        counters_reset();
        mem_query_arg("W 0 10", -1);
        CHECK(host_n == 4 && rx_len() == 0 && !n_fpga_writes, "safe mode, W: %u bytes", host_n);
        memset(&S, 0, sizeof S);
        f_ms = 900000;
        decode_menu_enter(0);
        tick_runs = 0;
    }
    /* 19. generator frames: table code 0 is the LOW level, DMX idles HIGH; GEN INV is the frame upside down */
    {
        static uint16_t dmx[8192], inv[8192];
        const uint16_t LO = 0, HI = 0x3FFF;
        set("PROTO DMX");
        set("CH1");
        set("BAUD AUTO");
        /* step 24: a model without a generator (HDS2202, HDS2102, HDS242, HDS272) gets no table and no stock
         * call: the generator's registers are left alone */
        strcpy(f_model, "HDS2202_LS");
        gen_n = 0;
        n_gen_program = 0;
        set("GEN DMX");
        set("GEN OFF");
        CHECK(gen_n == 0 && n_gen_program == 0, "GEN on a model without a generator: %u table samples, %u stock calls", gen_n, n_gen_program);
        strcpy(f_model, "HDS2202SE_LS");                 /* the HDS3202S has one */
        set("GEN DMX");
        CHECK(gen_n == 8192, "GEN DMX on an HDS3202S wrote %u table samples", gen_n);
        strcpy(f_model, "HDS2202S_LS");
        gen_n = 0;
        set("GEN DMX");
        memcpy(dmx, gen_table, sizeof dmx);
        CHECK(gen_n == 8192, "GEN DMX wrote %u table samples", gen_n);
        CHECK(table_run(dmx, 0, 176, LO) && table_run(dmx, 176, 12, HI), "GEN DMX: the break is not 176 us low, then 12 us high");
        CHECK(table_run(dmx, 188, 36, LO) && table_run(dmx, 224, 8, HI), "GEN DMX: start code 0 is not a low start bit, 8 low bits, 2 high stop bits");
        CHECK(table_run(dmx, 232, 4, LO) && table_run(dmx, 236, 4, HI) && table_run(dmx, 240, 28, LO) && table_run(dmx, 268, 8, HI),
              "GEN DMX: slot 1 = 0x01 is not start, one high bit, seven low bits, stop");
        CHECK(table_run(dmx, 188 + 181 * 44, 8192 - 188 - 181 * 44, HI), "GEN DMX: the line does not idle high after slot 180");
        gen_n = 0;
        set("GEN INV");
        memcpy(inv, gen_table, sizeof inv);
        {
            unsigned same = 0;
            for (unsigned k = 0; k < 8192; k++)
                same += inv[k] == dmx[k] || (inv[k] != LO && inv[k] != HI);
            CHECK(gen_n == 8192 && !same, "GEN INV: %u of 8192 samples are not the other level", same);
        }
        gen_n = 0;
        set("GEN RDM");
        CHECK(gen_n == 8192 && table_run(gen_table, 0, 176, LO) && table_run(gen_table, 176, 12, HI) && table_run(gen_table, 188, 4, LO) &&
              table_run(gen_table, 192, 8, LO) && table_run(gen_table, 200, 8, HI) && table_run(gen_table, 8000, 192, HI),
              "GEN RDM: not a low break, a high MAB, 0xCC and a high idle line");
        n_gen_program = 0;
        set("GEN OFF");
        CHECK(n_gen_program == 1 && !gen_table_ok, "GEN OFF did not ask for the stock table (%u)", n_gen_program);
        n_gen_program = 0;
        set("GEN");                                      /* (no word: off, as before) */
        CHECK(n_gen_program == 1, "GEN without a word: %u", n_gen_program);

        /* 20. polarity: a UART-type decode with errors is tried the other way round, the better one stays */
        capture_table(dmx);                              /* the frame the right way up: 175 whole slots after the break */
        run_decode();
        CHECK(S.status == ST_OK && S.dec.invert == 0 && !count_ev(EV_BYTE_ERR) && counting_slots() >= 174,
              "normal frame: status %u, invert %u, %u errors, %u slots in order", S.status, S.dec.invert, count_ev(EV_BYTE_ERR), counting_slots());
        CHECK(strstr(report(), "pol=norm") && strstr(reply, "brk=176us mab=12us"), "normal frame: %s", reply);
        capture_table(inv);                              /* upside down: found by itself */
        run_decode();
        CHECK(S.status == ST_OK && S.dec.invert == 1 && !count_ev(EV_BYTE_ERR) && counting_slots() >= 174,
              "inverted frame: status %u, invert %u, %u errors, %u slots in order", S.status, S.dec.invert, count_ev(EV_BYTE_ERR), counting_slots());
        CHECK(strstr(report(), "pol=inv") && strstr(reply, "brk=176us mab=12us"), "inverted frame: %s", reply);
        capture_table(dmx);
        run_decode();
        CHECK(S.dec.invert == 0 && counting_slots() >= 174, "back to the normal frame: invert %u, %u slots", S.dec.invert, counting_slots());
        set("PROTO UART");                               /* the same for UART with the format set inverted: the */
        set("BAUD 250000");                              /* normal frame is then the second try */
        set("FORMAT 8N2I");
        run_decode();
        CHECK(S.status == ST_OK && S.dec.invert == 0 && !count_ev(EV_BYTE_ERR), "UART 8N2I on the normal frame: invert %u, %u errors",
              S.dec.invert, count_ev(EV_BYTE_ERR));
        capture_table(inv);
        run_decode();
        CHECK(S.dec.invert == 1 && !count_ev(EV_BYTE_ERR), "UART 8N2I on the inverted frame: invert %u, %u errors", S.dec.invert, count_ev(EV_BYTE_ERR));
        set("FORMAT 8N1");
        set("BAUD AUTO");
        set("PROTO DMX");
        if (load("data/gen_dmx_1M_inverted.bin", 0)) {   /* the scope's own capture of the upside-down frame */
            run_decode();
            printf("gen_dmx_1M_inverted.bin: status %u invert %u, %u bytes, %u errors, %u slots in order\n", S.status, S.dec.invert,
                   count_ev(EV_BYTE), count_ev(EV_BYTE_ERR), counting_slots());
            /* taken with the old one-register readout: the frame breaks off 312 samples before the
             * end of the file, 107 slots after its break; the few errors are at the two ends and there.
             * The other polarity gave 94 bytes and 80 errors, on the scope as here. */
            /* (step 13: the last REC_TAIL samples are not read; one byte of the 171 lay there) */
            CHECK(S.status == ST_OK && S.dec.invert == 1 && counting_slots() >= 107 && count_ev(EV_BYTE_ERR) <= 4 && count_ev(EV_BYTE) >= 170,
                  "device capture of the inverted frame: invert %u, %u errors, %u slots in order", S.dec.invert, count_ev(EV_BYTE_ERR), counting_slots());
        } else {
            SKIP("data/gen_dmx_1M_inverted.bin missing");
        }
        if (load("data/meas_ch1.bin", 0)) {              /* the bus captures keep their results */
            ch_pos[0] = -25;
            run_decode();
            const char *r = report();
            CHECK(S.status == ST_OK && pkt_count(&S.dec) == 2 && S.spb_q8 == 0x400 && !S.dec.invert &&
                  strstr(r, "RDM GET 7FF2:00000045>7FF1:00000101 tn=4A") && strstr(r, "cs=OK brk=180us mab=21us"), "meas_ch1 after the polarity rule: %s", r);
        }
        if (load("data/fft_ch1.bin", 0)) {
            run_decode();
            const char *r = report();
            CHECK(S.status == ST_OK && pkt_count(&S.dec) == 1 && !S.dec.invert && strstr(r, "tn=F1") && strstr(r, "cs=OK brk=180us mab=20us"),
                  "fft_ch1 after the polarity rule: %s", r);
        }
    }
    /* 21. themes and the remembered menu style: two bytes of the stock settings, no state of ours */
    {
        static const uint16_t STOCK[13] = {0x3A0C, 0x10A3, 0xFF20, 0x6E3E, 0x07E0, 0xCE9B, 0xF8E0, 0x4A69, 0x2187, 0x7431, 0xFBE4, 0x17DE, 0xB9F7};
        static const uint16_t MATRIX[13] = {0x09C2, 0x00C1, 0x3FE2, 0xB7F9, 0x07E8, 0x2DE9, 0xFA69, 0x12E4, 0x0121, 0x1C67, 0xCFED, 0x7FF6, 0x9FF3};
        static const uint16_t SYNTH[13] = {0x38AC, 0x1045, 0xFA77, 0x2F1F, 0x6FF6, 0xD5DF, 0xFAAE, 0x59D1, 0x1867, 0x9BF9, 0xFF09, 0x5F9F, 0xFC5C};
        static const uint16_t VAPOR[13] = {0x396C, 0x18A6, 0xFCF9, 0x9F9F, 0xBFF6, 0xE6BF, 0xFBD2, 0x5A71, 0x20E8, 0xA49A, 0xFF11, 0xA7FE, 0xD53F};
        static const uint16_t GAMEBOY[13] = {0x3306, 0x09C1, 0x9DE1, 0xE7D9, 0x8D61, 0x8D61, 0xD2C6, 0x3306, 0x09C1, 0x5C45, 0xCEF3, 0x9DE1, 0xCEF3};
        static const uint16_t AMBER[13] = {0x3900, 0x1060, 0xFD80, 0xFF36, 0xFE27, 0xDCC5, 0xFAA6, 0x6A22, 0x20A0, 0xABA5, 0xFBC3, 0xFED1, 0xED0D};
        static const uint16_t ICE[13] = {0x0988, 0x00C4, 0xEFDF, 0x2D5F, 0x7F9C, 0x9EBD, 0xFA47, 0x2ACE, 0x0926, 0x5CD7, 0xFB47, 0xB79F, 0xBD3F};
        static const uint16_t CONTRAST[13] = {0x09F5, 0x0000, 0xFF60, 0x06DF, 0x07EB, 0xFFFF, 0xF965, 0x6B6D, 0x18E3, 0xA514, 0xFCC0, 0x07FC, 0xFAFE};
        static const uint16_t *const want[8] = {STOCK, MATRIX, SYNTH, VAPOR, GAMEBOY, AMBER, ICE, CONTRAST};
        static const char *const names[8] = {"Stock", "Matrix", "Synthwave", "Vaporwave", "Game Boy", "Amber", "Ice", "High contrast"};
        static const uint8_t garbage[] = {0, 0x40, 0x65, 0x80, 0xA5, 0xFF};   /* (bit 6 or 7: not ours; 1..7 and bit 5 are themes since the own slots) */
        int ys[48], p0, p1, solid;
        f_menu_cur = 6;
        f_menu_visible = 1;
        uint32_t ms_keep = f_ms;
        f_ms = 5000;                                     /* just switched on: our block is not set up yet */
        for (unsigned i = 0; i < sizeof garbage; i++) {  /* cold boot, anything in the two bytes: nothing happens */
            int same = 1;
            memset(&S, 0xA5, sizeof S);
            f_set_theme = f_set_style = garbage[i];
            counters_reset();
            decode_task(2);
            decode_task(2);
            overlay_flush(fb);
            for (unsigned b = 0; b < sizeof S; b++)
                same &= ((uint8_t *)&S)[b] == 0xA5;
            CHECK(!n_fpga_writes && !n_draws && same && f_set_theme == garbage[i] && f_set_style == garbage[i],
                  "cold boot, bytes %02X: %u FPGA writes, %u draws", garbage[i], n_fpga_writes, n_draws);
        }
        for (unsigned t = 1; t <= 7; t++)                /* a theme byte: the thirteen registers, every pass, in */
            for (int mode = 0; mode < 3; mode++) {       /* every mode, even before our own block exists */
                int same = 1;
                memset(&S, 0xA5, sizeof S);
                f_set_theme = (uint8_t)t;
                f_set_style = 0;
                f_mode = (uint8_t)mode;
                counters_reset();
                decode_task(2);
                CHECK(n_fpga_writes == 13 && n_pal == 13 && pal_is(want[t]), "theme %u, mode %d: %u FPGA writes, %u to the palette", t, mode,
                      n_fpga_writes, n_pal);
                decode_task(2);
                for (unsigned b = 0; b < sizeof S; b++)
                    same &= ((uint8_t *)&S)[b] == 0xA5;
                CHECK(n_fpga_writes == 26 && pal_is(want[t]) && same && f_set_theme == t, "theme %u, mode %d, second pass: %u FPGA writes", t, mode, n_fpga_writes);
            }
        f_mode = 0;
        f_ms = ms_keep;
        enter_safe();                                    /* never in safe mode */
        f_set_theme = 2;
        f_set_style = 1;
        counters_reset();
        decode_task(2);
        decode_task(2);
        overlay_flush(fb);
        set("THE 3");
        CHECK(!n_fpga_writes && f_set_theme == 2 && S.magic == MAGIC_SAFE, "safe mode: %u FPGA writes, theme %u", n_fpga_writes, f_set_theme);
        set("UPDATE 10");                                /* nor while a safe-mode update or restart is on its way */
        decode_task(2);
        decode_task(2);
        CHECK(!n_fpga_writes && S.magic == MAGIC_SAFE_REBOOT, "safe mode, restart pending: %u FPGA writes", n_fpga_writes);
        memset(&S, 0, sizeof S);
        f_ms = 900000;
        f_set_theme = f_set_style = 0;
        decode_menu_enter(0);
        counters_reset();                                /* the stock palette is the firmware's own business */
        decode_task(2);
        CHECK(!n_fpga_writes, "theme 0 wrote %u registers", n_fpga_writes);

        CHECK(DECODE_MENU.nrows == 13 && !strcmp(DECODE_MENU.label(10), "Theme") && !strcmp(row_value(10), "Stock"),
              "the Theme row: %u rows, '%s' = '%s'", DECODE_MENU.nrows, DECODE_MENU.label(10), row_value(10));
        for (unsigned t = 1; t <= 7; t++) {              /* right: the next theme */
            DECODE_MENU.change(10, 1);
            CHECK(f_set_theme == t && !strcmp(row_value(10), names[t]), "Theme +1: byte %u, reads %s", f_set_theme, row_value(10));
            counters_reset();
            decode_task(2);
            CHECK(n_fpga_writes == 13 && pal_is(want[t]), "theme %u from the row: %u writes", t, n_fpga_writes);
        }
        counters_reset();
        DECODE_MENU.change(10, 1);                       /* High contrast -> Stock (no own themes): the stock values, once */
        CHECK(f_set_theme == 0 && n_fpga_writes == 13 && pal_is(STOCK) && !strcmp(row_value(10), "Stock"),
              "back to Stock: byte %u, %u writes", f_set_theme, n_fpga_writes);
        decode_task(2);
        decode_task(2);
        CHECK(n_fpga_writes == 13, "the stock palette was written %u times", n_fpga_writes / 13);
        DECODE_MENU.change(10, -1);                      /* left from Stock: the last theme */
        CHECK(f_set_theme == 7, "Theme -1 from Stock: %u", f_set_theme);
        DECODE_MENU.change(10, -1);
        CHECK(f_set_theme == 6 && !strcmp(row_value(10), "Ice"), "Theme -1: %u", f_set_theme);
        f_set_theme = 0xEE;                              /* a byte that is no theme reads as Stock and steps from there */
        CHECK(!strcmp(row_value(10), "Stock"), "theme byte EE reads %s", row_value(10));
        DECODE_MENU.change(10, 1);
        CHECK(f_set_theme == 1, "Theme +1 from a byte that is no theme: %u", f_set_theme);
        f_set_theme = 0;
        soft_key(3);                                     /* with the arrow keys in the list */
        S.menu.sel = 10;
        S.menu.top = 3;
        press(14);
        press(14);
        CHECK(f_set_theme == 2, "right arrow twice on Theme: %u", f_set_theme);
        press(13);
        CHECK(f_set_theme == 1, "left arrow on Theme: %u", f_set_theme);
        frame(ys, &p0, &p1, &solid);
        CHECK(any_drawn("Theme") && any_drawn("Matrix") && drawn_is("11/13"), "the Theme row is not drawn");
        soft_key(3);
        f_set_theme = 0;

        set("THE 2");                                    /* :DECode THEme <0..15> */
        CHECK(f_set_theme == 2, "THE 2: %u", f_set_theme);
        CHECK(strstr(report(), " theme=2 "), "report: %s", reply);
        set("THEme 4");
        CHECK(f_set_theme == 4, "THEme 4: %u", f_set_theme);
        counters_reset();
        set("theme 0");
        CHECK(f_set_theme == 0 && n_fpga_writes == 13 && pal_is(STOCK), "theme 0: byte %u, %u writes", f_set_theme, n_fpga_writes);
        CHECK(strstr(report(), " theme=0 "), "report: %s", reply);
        f_set_theme = 0x77;
        CHECK(strstr(report(), " theme=0 "), "report with a byte that is no theme: %s", reply);
        f_set_theme = 3;
        static const char *const bad[] = {"THE 16", "THE", "THE ", "THE x", "THE 1 2", "THE -1", "THE 99", "THEME", "THE 1x", "THE 1 "};
        counters_reset();
        for (unsigned i = 0; i < sizeof bad / sizeof bad[0]; i++) {
            set(bad[i]);
            CHECK(f_set_theme == 3 && !n_fpga_writes && !S.warn, "'%s': theme %u, %u writes, warn %02X", bad[i], f_set_theme,
                  n_fpga_writes, S.warn);
        }
        set("TEST");                                     /* (the colour test is gone: TEST and T do nothing) */
        set("T");
        CHECK(!S.warn && f_set_theme == 3 && !n_fpga_writes, "TEST / T after THEme: warn %02X, theme %u", S.warn, f_set_theme);
        f_set_theme = 0;

        /* Menu style is remembered in the same way */
        CHECK(!strcmp(row_value(9), "Side"), "Menu style reads %s", row_value(9));
        DECODE_MENU.change(9, 1);
        CHECK(f_set_style == 1 && !strcmp(row_value(9), "Full"), "Menu style +1: byte %u, reads %s", f_set_style, row_value(9));
        memset(&S, 0, sizeof S);                         /* our block is lost (restart, new build) */
        decode_menu_enter(0);
        CHECK(!strcmp(row_value(9), "Full"), "Menu style after the state block was cleared: %s", row_value(9));
        soft_key(3);
        frame(ys, &p0, &p1, &solid);
        CHECK(fb_pixel(fb, 8, 100) == 8 && fb_pixel(fb, 20, 100) != 0xE && any_drawn("DECODE"), "the list is not drawn full width after that");
        DECODE_MENU.change(9, -1);
        CHECK(f_set_style == 0 && !strcmp(row_value(9), "Side"), "Menu style -1: byte %u", f_set_style);
        static const uint8_t odd[] = {2, 0x80, 0xFF};    /* a byte that is neither: side */
        for (unsigned i = 0; i < sizeof odd; i++) {
            f_set_style = odd[i];
            frame(ys, &p0, &p1, &solid);
            CHECK(!strcmp(row_value(9), "Side") && fb_pixel(fb, 140, 100) == 8 && fb_pixel(fb, 20, 100) == 0xE, "style byte %02X: %s", odd[i], row_value(9));
        }
        DECODE_MENU.change(9, 1);
        CHECK(f_set_style == 1, "Menu style +1 from a byte that is neither: %u", f_set_style);
        f_set_style = 0;
        soft_key(3);
    }

    /* 22. result and status text: placed by its height, STOP takes it off, and what it says */
    {
        int ys[48], p0, p1, solid;
        unsigned n;
        set_mode(P_DMX);
        S.ch = SRC_CH1;
        S.view = VIEW_AUTO;
        S.place = PLACE_BOTTOM;
        S.baud = S.fmt = 0;
        S.menu.flags = 0;
        f_stopped = 1;
        ch_pos[0] = -25;
        for (unsigned k = 0; k < 8000; k++)              /* a flat line: one line, at the edge of the plot */
            sig[0][k] = (int8_t)(ch_pos[0] + 23 + rnd(1));
        set("RUN");
        n = frame(ys, &p0, &p1, &solid);
        CHECK(S.status == ST_NO_LEVELS && n == 1 && drawn_is("No signal levels found") && ys[0] == 174 && p0 == 173 && p1 == 186 && solid,
              "flat line, Bottom: status %u, %u lines, '%s' at y %d, backing %d..%d", S.status, n, drawn[0], ys[0], p0, p1);
        CHECK(strstr(report(), "status=no-levels"), "report: %s", reply);
        S.place = PLACE_TOP;
        n = frame(ys, &p0, &p1, &solid);
        CHECK(n == 1 && ys[0] == 20 && p0 == 19 && p1 == 32 && solid, "flat line, Top: %u lines at y %d, backing %d..%d", n, ys[0], p0, p1);
        S.place = PLACE_BOTTOM;
        set("STOP");                                     /* no hunt running: STOP takes the line off */
        n = frame(ys, &p0, &p1, &solid);
        CHECK(S.status == ST_NONE && !n && p0 < 0 && strstr(report(), "status=none"), "STOP left status %u, %u lines on screen", S.status, n);

        /* a line that is alive but holds no packet: a steady level with ripple and a few sharp spikes */
        for (unsigned k = 0; k < 8000; k++)
            sig[0][k] = (int8_t)(k % 1009 == 500 || k % 1009 == 501 ? 2 : k % 2003 == 77 ? 21 : 14 + (int)(k * 7 % 11) - 5);
        set("RUN");
        n = frame(ys, &p0, &p1, &solid);
        CHECK(S.status == ST_NO_PACKET && !S.dec.nev && n == 1 && drawn_is("No packet in this capture") && ys[0] == 174,
              "idle line with spikes: status %u, '%s' at y %d", S.status, drawn[0], ys[0]);
        CHECK(strstr(report(), "status=no-packet"), "report: %s", reply);
        if (load("data/meas_ch1.bin", 0)) {              /* the user's bus between two bursts (the first 1500 samples, repeated) */
            for (unsigned k = 1500; k < 8000; k++)
                sig[0][k] = sig[0][k % 1500];
            set("RUN");
            frame(ys, &p0, &p1, &solid);
            CHECK(S.status == ST_NO_PACKET && drawn_is("No packet in this capture"), "the bus between bursts: status %u, '%s'", S.status, drawn[0]);
        }
        /* if it is there: the user's bus on 2026-12-01, 8 ms without a packet, spikes on a drifting
         * idle level (a file outside fw/test, so its absence is not a failure) */
        if (load("../../experiments/low_rate/device/bus_A_1M_4.bin", 0)) {
            set("RUN");
            frame(ys, &p0, &p1, &solid);
            printf("bus_A_1M_4.bin: status %u, span %u bins, '%s'\n", S.status, th_span(&S.u.th), drawn[0]);
            CHECK(S.status == ST_NO_PACKET && drawn_is("No packet in this capture"), "bus_A_1M_4.bin: status %u, '%s'", S.status, drawn[0]);
        }
        f_stopped = 0;                                   /* a hunt goes on over such captures, as over flat ones */
        set("HUNT");
        decode_task(2);
        decode_task(2);
        CHECK(S.hunt == HUNT_ARM && S.status == ST_HUNTING, "hunt over an empty capture: hunt %u, status %u", S.hunt, S.status);
        set("STOP");                                     /* STOP during a hunt: as before */
        CHECK(S.hunt == HUNT_OFF && S.status == ST_NONE, "STOP during a hunt: hunt %u, status %u", S.hunt, S.status);
        f_stopped = 1;

        if (load("data/meas_ch1.bin", 0)) {
            S.view = VIEW_HEX;                           /* four lines: the header and three rows of events */
            depth_table[1] = 8000 + REC_TAIL;            /* the file as a whole record (its 37th event, which the second */
            set("RUN");                                  /* page below needs, lies in what step 13 no longer reads) */
            depth_table[1] = 8000;
            n = frame(ys, &p0, &p1, &solid);
            CHECK(S.dec.nev == 37 && n == 1 && ys[0] == 174 && p0 == 173 && p1 == 186 && solid && any_drawn("spb "),
                  "hex view, Bottom: %u events, %u lines, the first at %d, backing %d..%d", S.dec.nev, n, ys[0], p0, p1);
            S.place = PLACE_TOP;
            n = frame(ys, &p0, &p1, &solid);
            CHECK(n == 1 && ys[0] == 20 && p0 == 19 && p1 == 32 && solid, "hex view, Top: %u lines, the first at %d, backing %d..%d", n, ys[0], p0, p1);
            S.place = PLACE_BOTTOM;
            S.page = 1;                                  /* (a page number left by an older build changes nothing) */
            n = frame(ys, &p0, &p1, &solid);
            CHECK(n == 1 && ys[0] == 174 && p0 == 173 && p1 == 186 && solid, "hex view, an old page number: %u lines, the first at %d, backing %d..%d",
                  n, ys[0], p0, p1);
            S.page = 0;
            S.view = VIEW_AUTO;                          /* a packet: the lines it has, the last one at the edge */
            set("RUN");
            n = frame(ys, &p0, &p1, &solid);
            {
                unsigned have = 0, even = 1;
                char l[PKT_LINE];
                for (unsigned i = 0; i < 4; i++)
                    have += pkt_line(&S.dec, S.pkt, S.sub, S.view, i, l) != 0;
                for (unsigned i = 1; i < n; i++)
                    even &= ys[i] == ys[i - 1] + 14;
                CHECK(have >= 2 && n == 1 && even && ys[0] == 174 && p0 == 173 && p1 == 186 && solid && any_drawn("1/2 RDM"),
                      "packet view, Bottom: %u lines (the packet has %u), the first at %d, backing %d..%d", n, have, ys[0], p0, p1);
                S.place = PLACE_TOP;
                n = frame(ys, &p0, &p1, &solid);
                CHECK(n == 1 && ys[0] == 20 && p0 == 19 && p1 == 32 && solid, "packet view, Top: %u lines from %d, backing %d..%d",
                      n, ys[0], p0, p1);
                S.place = PLACE_BOTTOM;
                S.logging = 1;                           /* a logging hunt adds its status line below the block */
                S.hunt = HUNT_WAIT;
                n = frame(ys, &p0, &p1, &solid);
                CHECK(n == 2 && ys[n - 1] == 174 && y_of("Log ") == 174 && p0 == ys[0] - 1 && p1 == 186 && ys[0] == 160 && solid,
                      "packet view while logging: %u lines, first at %d, last at %d, the log line at %d", n, ys[0], ys[n - 1], y_of("Log "));
                set("STOP");                             /* STOP ends the hunt and leaves the result; once more takes it off */
                CHECK(S.hunt == HUNT_OFF && S.status == ST_OK, "STOP during a logging hunt: hunt %u, status %u", S.hunt, S.status);
                S.logging = 0;
                log_toggled();
                n = frame(ys, &p0, &p1, &solid);
                CHECK(n == 1, "the result after the hunt was stopped: %u lines", n);
                set("STOP");
                n = frame(ys, &p0, &p1, &solid);
                CHECK(S.status == ST_NONE && !n && p0 < 0, "second STOP: status %u, %u lines", S.status, n);
            }
            ch_coupling[0] = 1;                          /* the warning line stays at the other edge */
            set("RUN");
            n = frame(ys, &p0, &p1, &solid);
            CHECK((S.warn & W_AC) && n == 2 && y_of("Channel is AC coupled") == 20 && ys[n - 1] == 174 && y_of("1/2 RDM") == 174,
                  "warning with Bottom: the warning at %d, the block from %d to %d", y_of("Channel is AC coupled"), ys[1], ys[n - 1]);
            S.place = PLACE_TOP;
            n = frame(ys, &p0, &p1, &solid);
            CHECK(n == 2 && y_of("Channel is AC coupled") == 174 && y_of("1/2 RDM") == 20,
                  "warning with Top: the warning at %d, the block from %d to %d", y_of("Channel is AC coupled"), ys[0], ys[n - 2]);
            S.place = PLACE_BOTTOM;
            ch_coupling[0] = 0;
            set("PROTO MEAS");                           /* analysis lines: the same rule */
            set("RUN");
            n = frame(ys, &p0, &p1, &solid);
            CHECK(S.status == ST_OK && n >= 1 && n <= 4 && ys[n - 1] == 174 && ys[0] == 174 - 14 * ((int)n - 1) && p0 == ys[0] - 1 && p1 == 186 && solid,
                  "Meas: %u lines, first at %d, last at %d, backing %d..%d", n, ys[0], ys[n - 1], p0, p1);
            set("STOP");
            CHECK(S.status == ST_NONE, "STOP on an analysis result: status %u", S.status);
            set("PROTO DMX");
        } else {
            SKIP("data/meas_ch1.bin missing");
        }
        f_stopped = 0;                                   /* the Stop soft key: a hunt that shows nothing but its status */
        decode_menu_key(0);
        CHECK(S.hunt != HUNT_OFF && S.status == ST_HUNTING, "Run while running did not start a hunt");
        n = frame(ys, &p0, &p1, &solid);
        CHECK(n == 1 && any_drawn("Hunting (") && ys[0] == 174, "hunt status: %u lines at %d", n, ys[0]);
        decode_menu_key(0);
        n = frame(ys, &p0, &p1, &solid);
        CHECK(S.hunt == HUNT_OFF && S.status == ST_NONE && !n, "the Stop key: hunt %u, status %u, %u lines", S.hunt, S.status, n);
        f_stopped = 1;
    }

    /* 23. the Back key takes a result or status line off the screen: one press, with or without
     * the menu bar. Only when there is one to take off, and never during a hunt. */
    {
        int ys[48], p0, p1, solid;
        unsigned n;
        set_mode(P_DMX);
        S.ch = SRC_CH1;
        S.view = VIEW_AUTO;
        S.place = PLACE_BOTTOM;
        S.menu.flags = 0;
        f_stopped = 1;
        for (unsigned k = 0; k < 8000; k++)
            sig[0][k] = (int8_t)(ch_pos[0] + 23 + rnd(1));
        set("RUN");
        n = frame(ys, &p0, &p1, &solid);
        CHECK(S.status == ST_NO_LEVELS && n == 1, "a status line to take off: status %u, %u lines", S.status, n);
        f_menu_visible = 0;                              /* the bar has timed out: the line is still there */
        n_keys = n_redraws = 0;
        key_hook(8);
        CHECK(S.status == ST_NONE && n_keys == 0 && n_redraws == 1, "Back with a status line: status %u, %u stock calls, %u redraws",
              S.status, n_keys, n_redraws);
        n = frame(ys, &p0, &p1, &solid);                 /* (frame() clears the counters) */
        CHECK(!n && p0 < 0, "after Back: %u lines on screen, backing from %d", n, p0);
        key_hook(8);
        CHECK(n_keys == 1 && last_key == 8, "Back with nothing on screen is the firmware's: %u calls", n_keys);
        f_menu_visible = 1;
        set("RUN");
        n_keys = 0;
        key_hook(1);                                     /* no other key takes it off */
        key_hook(18);
        key_hook(12);
        CHECK(S.status == ST_NO_LEVELS && n_keys == 3, "other keys: status %u, %u stock calls", S.status, n_keys);
        S.place = PLACE_OFF;                             /* Result text = Off: nothing is shown, nothing to take off */
        n_keys = 0;
        key_hook(8);
        CHECK(S.status == ST_NO_LEVELS && n_keys == 1, "Back with Result text Off: status %u, %u stock calls", S.status, n_keys);
        S.place = PLACE_BOTTOM;
        decode_menu_key(3);                              /* the list is open: Back closes the list, then takes the line off */
        n_keys = 0;
        key_hook(8);
        CHECK(!list_open() && S.status == ST_NO_LEVELS && n_keys == 0, "Back with the list open: list %d, status %u", list_open(), S.status);
        key_hook(8);
        CHECK(S.status == ST_NONE && n_keys == 0, "Back after the list closed: status %u, %u stock calls", S.status, n_keys);
        key_hook(8);
        CHECK(n_keys == 1, "the third Back is the firmware's: %u calls", n_keys);
        f_stopped = 0;                                   /* a hunt is ended with its Stop key, not with Back */
        decode_menu_key(0);
        n_keys = 0;
        key_hook(8);
        CHECK(S.hunt != HUNT_OFF && S.status == ST_HUNTING && n_keys == 1, "Back during a hunt: hunt %u, status %u, %u stock calls",
              S.hunt, S.status, n_keys);
        decode_menu_key(0);
        f_stopped = 1;
    }

    /* 24. the stock menus Trigger, Channel and Hori / Acquire as lists (step 2a) */
#define CALLS(want, ...) do { CHECK(!strcmp(calls, want), __VA_ARGS__); calls[0] = 0; } while (0)
    {
        const menu_def_t *t = sm_def(SM_TRIGGER), *h = sm_def(SM_HORI), *c;
        uint8_t keep_depth = f_depth_idx;
        int16_t keep_pos[2] = {ch_pos[0], ch_pos[1]};
        for (unsigned k = 0; k < 37; k++)
            tb_text[k] = k == 19 ? "1.0ms" : k == 36 ? "1000s" : k == 0 ? "1.0ns" : "100us";
        memset(&S, 0, sizeof S);
        decode_menu_enter(0);
        CHECK(S.magic == MAGIC, "state block not set up");

        /* 24a. each key opens its list; the stock key press has happened (focus, current menu,
         * popup rules), the stock bar is not showing when the key handler returns, and no frame
         * ever has it */
        menus_reset();
        menu_pass(17, 30);
        CHECK(sm_shown(&S.menu) == SM_TRIGGER && n_keys == 1 && last_key == 17 && !list_open(), "Trigger: list %d, %u stock calls, last %d",
              sm_shown(&S.menu), n_keys, last_key);
        CHECK(f_menu_cur == 0 && f_menu_visible == 0 && f_focus == 0 && !n_bar_frames, "Trigger: menu %u visible %u focus %u, %u frames with the stock bar",
              f_menu_cur, f_menu_visible, f_focus, n_bar_frames);
        CHECK(!strcmp(title_drawn(), "TRIGGER") && drawn_is("1/7") && any_drawn("Force trigger"), "Trigger list not drawn: title '%s'", title_drawn());
        CHECK(S.menu.sel == 0 && S.menu.top == 0 && !f_popup_on, "Trigger: sel %u, the arrow legend %s", S.menu.sel, f_popup_on ? "was left over the list" : "is gone");
        CHECK(n_show == 1 && n_hide == 1 && n_redraws >= 1, "first open: %u show, %u hide, %u redraws", n_show, n_hide, n_redraws);
        S.menu.sel = 3;
        n_show = n_hide = 0;
        menu_pass(17, 30);                               /* the same key again closes it, as it hides the stock bar */
        CHECK(!sm_shown(&S.menu) && !(S.menu.flags & (MENU_OPEN | SM_BITS)) && f_menu_visible == 0 && n_keys == 2 && !title_drawn()[0],
              "Trigger again: list %d, flags %02X, visible %u", sm_shown(&S.menu), S.menu.flags, f_menu_visible);
        CHECK(msg_is(0x19) && n_show == 0 && !n_bar_frames, "Trigger again: popup %u/%02X, %u show", f_popup_on, f_popup, n_show);
        menu_pass(17, 30);                               /* and again: open, from the first row */
        CHECK(sm_shown(&S.menu) == SM_TRIGGER && S.menu.sel == 0 && f_menu_visible == 0, "Trigger a third time: list %d, sel %u", sm_shown(&S.menu), S.menu.sel);
        S.menu.sel = 5;
        n_show = n_hide = 0;
        menu_pass(6, 30);                                /* another menu key of ours: that list, without the layout ever switching */
        CHECK(sm_shown(&S.menu) == SM_CHANNEL && f_menu_cur == 1 && f_focus == 1 && f_menu_visible == 0 && f_sel_ch == 0 && S.menu.sel == 0,
              "CH from the Trigger list: list %d, menu %u, focus %u, channel %u, sel %u", sm_shown(&S.menu), f_menu_cur, f_focus, f_sel_ch, S.menu.sel);
        CHECK(!strcmp(title_drawn(), "CH1") && drawn_is("1/10") && n_show == 0 && n_hide == 1 && !f_popup_on, "CH: title '%s', %u show %u hide",
              title_drawn(), n_show, n_hide);
        S.menu.sel = 3;
        menu_pass(6, 30);                                /* CH again: the other channel, as stock; the list stays where it is */
        CHECK(sm_shown(&S.menu) == SM_CHANNEL && f_sel_ch == 1 && S.menu.sel == 3 && !strcmp(title_drawn(), "CH2") && f_menu_visible == 0,
              "CH again: list %d, channel %u, sel %u, title '%s'", sm_shown(&S.menu), f_sel_ch, S.menu.sel, title_drawn());
        ch_on[0] = 0;
        menu_pass(6, 30);                                /* back to CH1, which is off: the stock popup is not left under the list (step 2b: */
        CHECK(f_sel_ch == 0 && !strcmp(title_drawn(), "CH1") && !f_popup_on && note_drawn()[0],  /* the list says so itself, section 25) */
              "CH a third time: channel %u, popup %u/%02X, notice '%s'", f_sel_ch, f_popup_on, f_popup, note_drawn());
        ch_on[0] = 1;
        menu_pass(7, 30);
        CHECK(sm_shown(&S.menu) == SM_HORI && f_menu_cur == 3 && f_focus == 3 && f_menu_visible == 0 && S.menu.sel == 0 &&
              !strcmp(title_drawn(), "HORIZONTAL") && drawn_is("1/8"), "Hori: list %d, menu %u, focus %u, title '%s'", sm_shown(&S.menu), f_menu_cur,
              f_focus, title_drawn());
        menu_pass(7, 30);
        CHECK(!sm_shown(&S.menu) && !(S.menu.flags & (MENU_OPEN | SM_BITS)) && f_menu_visible == 0 && !title_drawn()[0], "Hori again: list %d", sm_shown(&S.menu));
        menu_pass(6, 30);                                /* CH with its list closed: opens it, no swap */
        CHECK(sm_shown(&S.menu) == SM_CHANNEL && f_sel_ch == 0, "CH with the list closed: list %d, channel %u", sm_shown(&S.menu), f_sel_ch);
        CHECK(!n_bar_frames && n_list_frames >= 6, "in all: %u frames with the stock bar, %u with a list", n_bar_frames, n_list_frames);
        menu_pass(8, 30);

        /* 24b. the rows: every label, and the values in representative states */
        static const char *const t_lab[] = {"Level", "Set level to 50 %", "Source", "Slope", "Sweep", "Coupling", "Force trigger"};
        static const char *const c_lab[] = {"V/div", "Position", "Position to 0", "Coupling", "Probe unit", "Probe ratio", "User ratio",
                                            "User digit", "Bandwidth limit", "Channel"};
        static const char *const h_lab[] = {"Timebase", "Position", "Position to centre", "Acquire", "Memory depth", "XY mode",
                                            "Refresh rate", "Counter"};
        CHECK(t->nrows == 7 && !strcmp(t->title, "TRIGGER") && h->nrows == 8 && !strcmp(h->title, "HORIZONTAL"), "list sizes %u %u", t->nrows, h->nrows);
        for (unsigned r = 0; r < 7 && r < t->nrows; r++)
            CHECK(!strcmp(t->label(r), t_lab[r]), "Trigger row %u is '%s'", r, t->label(r));
        for (unsigned r = 0; r < 8 && r < h->nrows; r++)
            CHECK(!strcmp(h->label(r), h_lab[r]), "Horizontal row %u is '%s'", r, h->label(r));
        f_sel_ch = 1;
        c = sm_def(SM_CHANNEL);
        CHECK(c->nrows == 10 && !strcmp(c->title, "CH2"), "Channel list for CH2: %u rows, title %s", c->nrows, c->title);
        f_sel_ch = 0;
        c = sm_def(SM_CHANNEL);
        CHECK(c->nrows == 10 && !strcmp(c->title, "CH1"), "Channel list for CH1: %u rows, title %s", c->nrows, c->title);
        for (unsigned r = 0; r < 10 && r < c->nrows; r++)
            CHECK(!strcmp(c->label(r), c_lab[r]), "Channel row %u is '%s'", r, c->label(r));
        CHECK(!t->label(7)[0] && !c->label(10)[0] && !h->label(8)[0] && !lv(t, 7)[0] && !lv(c, 10)[0] && !lv(h, 99)[0], "a row past the end has text");

        memset(f_trig, 0, sizeof f_trig);                /* Trigger */
        memset(f_level, 0, sizeof f_level);
        f_level[0][0] = 30;
        f_level[1][1] = -5;
        f_stopped = 0;
        CHECK(!strcmp(lv(t, 0), "1200mV") && !strcmp(lv(t, 1), ">") && !strcmp(lv(t, 2), "CH1") && !strcmp(lv(t, 3), "Rising") &&
              !strcmp(lv(t, 4), "Auto") && !strcmp(lv(t, 5), "DC"), "Trigger values: %s", lv(t, 0));
        CHECK(!strcmp(lv(t, 6), ">"), "Force while running reads '%s'", lv(t, 6));
        f_trig[0] = f_trig[1] = f_trig[2] = 1;
        f_trig[3] = 2;
        CHECK(!strcmp(lv(t, 0), "-200mV"), "Level for CH2 / AC reads %s", lv(t, 0));
        CHECK(!strcmp(lv(t, 2), "CH2"), "Source reads %s", lv(t, 2));
        CHECK(!strcmp(lv(t, 3), "Falling"), "Slope reads %s", lv(t, 3));
        CHECK(!strcmp(lv(t, 4), "Single"), "Sweep reads %s", lv(t, 4));
        CHECK(!strcmp(lv(t, 5), "AC"), "Coupling reads %s", lv(t, 5));
        f_trig[3] = 1;
        CHECK(!strcmp(lv(t, 4), "Normal"), "Sweep 1 reads %s", lv(t, 4));
        f_trig[3] = 4;                                   /* a byte that is no sweep: no read past the names */
        CHECK(!strcmp(lv(t, 4), "Auto"), "Sweep 4 reads %s", lv(t, 4));
        f_stopped = 1;                                   /* Force does nothing while stopped: greyed */
        CHECK(!strcmp(lv(t, 6), "~>") && !strcmp(lv(t, 0), "-200mV") && !strcmp(lv(t, 1), ">"), "stopped: Force '%s', Level '%s'", lv(t, 6), lv(t, 0));
        f_stopped = 0;
        memset(f_trig, 0, sizeof f_trig);

        ch_vidx[0] = 10;                                 /* Channel: CH1 is the selected one */
        ch_vidx[1] = 4;
        ch_pos[0] = 31;
        ch_pos[1] = -100;
        ch_coupling[0] = ch_coupling[1] = 0;
        ch_unit[0] = ch_unit[1] = ch_bw[0] = ch_bw[1] = 0;
        ch_probe_v[0] = 1;
        ch_probe_v[1] = 4;
        ch_probe_a[0] = ch_probe_a[1] = 0;
        CHECK(!strcmp(lv(c, 0), "1.00V") && !strcmp(lv(c, 1), "1.24 div") && !strcmp(lv(c, 2), ">") && !strcmp(lv(c, 3), "DC") &&
              !strcmp(lv(c, 4), "V") && !strcmp(lv(c, 5), "10X") && !strcmp(lv(c, 8), "Full") && !strcmp(lv(c, 9), "<on>"),
              "CH1 values: %s | %s", lv(c, 0), lv(c, 1));
        CHECK(!strcmp(lv(c, 6), "~-"), "User ratio with a voltage probe reads '%s'", lv(c, 6));
        CHECK(!strcmp(lv(c, 7), "~-"), "User digit with a voltage probe reads '%s'", lv(c, 7));
        ch_pos[0] = 0;
        CHECK(!strcmp(lv(c, 1), "0.00 div"), "Position 0 reads %s", lv(c, 1));
        ch_pos[0] = -7;
        CHECK(!strcmp(lv(c, 1), "-0.28 div"), "Position -7 reads %s", lv(c, 1));
        ch_pos[0] = 100;
        CHECK(!strcmp(lv(c, 1), "4.00 div"), "Position 100 reads %s", lv(c, 1));
        ch_coupling[0] = 1;
        CHECK(!strcmp(lv(c, 3), "AC"), "Coupling 1 reads %s", lv(c, 3));
        ch_coupling[0] = 2;
        CHECK(!strcmp(lv(c, 3), "GND"), "Coupling 2 reads %s", lv(c, 3));
        ch_coupling[0] = 3;
        CHECK(!strcmp(lv(c, 3), "DC"), "Coupling 3 (no such value) reads %s", lv(c, 3));
        ch_coupling[0] = 0;
        static const char *const vr[] = {"1X", "10X", "100X", "1000X", "10000X"}, *const ar[] = {"1.0V/A", "0.1V/A", "0.01V/A"};
        for (unsigned k = 0; k < 5; k++) {
            ch_probe_v[0] = (uint8_t)k;
            CHECK(!strcmp(lv(c, 5), vr[k]), "voltage ratio %u reads %s", k, lv(c, 5));
        }
        ch_probe_v[0] = 9;
        CHECK(!strcmp(lv(c, 5), "1X"), "voltage ratio 9 (no such value) reads %s", lv(c, 5));
        ch_probe_v[0] = 1;
        ch_bw[0] = 1;
        CHECK(!strcmp(lv(c, 8), "20MHz"), "Bandwidth limit on reads %s", lv(c, 8));
        ch_bw[0] = 0;
        ch_unit[0] = 1;                                  /* a current probe */
        snprintf(probe_user[0], sizeof probe_user[0], "2.50000V/A");
        f_probe_digit = 0;
        CHECK(!strcmp(lv(c, 4), "A") && !strcmp(lv(c, 6), "2.50000V/A") && !strcmp(lv(c, 7), "1"), "current probe: %s | %s", lv(c, 4), lv(c, 6));
        for (unsigned k = 0; k < 3; k++) {
            ch_probe_a[0] = (int8_t)k;
            CHECK(!strcmp(lv(c, 5), ar[k]), "current ratio %u reads %s", k, lv(c, 5));
        }
        ch_probe_a[0] = -1;
        CHECK(!strcmp(lv(c, 5), "1.0V/A"), "current ratio -1 (no such value) reads %s", lv(c, 5));
        ch_probe_a[0] = 0;
        f_probe_digit = 5;
        CHECK(!strcmp(lv(c, 7), "6"), "User digit 5 reads %s", lv(c, 7));
        f_probe_digit = 9;                               /* out of range: shown as the last digit, and no read past the text */
        CHECK(!strcmp(lv(c, 7), "6"), "User digit 9 reads %s", lv(c, 7));
        f_probe_digit = 0;
        memset(probe_user, 'X', sizeof probe_user);      /* a text without its end: no read past its 15 bytes */
        CHECK(strlen(lv(c, 6)) == 14, "User ratio text not bounded to the stock buffer: %u characters", (unsigned)strlen(lv(c, 6)));
        memset(probe_user, 0, sizeof probe_user);
        snprintf(probe_user[0], sizeof probe_user[0], "1.00000V/A");
        ch_unit[0] = 0;
        ch_on[0] = 0;                                    /* channel off: scale and position do not apply */
        CHECK(!strcmp(lv(c, 0), "~1.00V") && !strcmp(lv(c, 1), "~4.00 div") && !strcmp(lv(c, 2), "~>") && !strcmp(lv(c, 9), "<off>") &&
              !strcmp(lv(c, 3), "DC") && !strcmp(lv(c, 5), "10X") && !strcmp(lv(c, 8), "Full"), "CH1 off: %s | %s | %s | %s", lv(c, 0), lv(c, 1), lv(c, 2), lv(c, 9));
        ch_on[0] = 1;
        f_xy = 1;                                        /* XY mode: the channels cannot be switched */
        CHECK(!strcmp(lv(c, 9), "~<on>"), "Channel in XY mode reads %s", lv(c, 9));
        f_xy = 0;
        f_stopped = 1;                                   /* stopped: only a channel that was captured can be switched */
        CHECK(!strcmp(lv(c, 9), "<on>"), "Channel while stopped, captured, reads %s", lv(c, 9));
        ch_captured[0] = 0;
        CHECK(!strcmp(lv(c, 9), "~<on>"), "Channel while stopped, not captured, reads %s", lv(c, 9));
        f_stopped = 0;
        CHECK(!strcmp(lv(c, 9), "<on>"), "Channel while running reads %s", lv(c, 9));
        ch_captured[0] = 1;
        f_sel_ch = 1;                                    /* CH2 selected: its record */
        c = sm_def(SM_CHANNEL);
        CHECK(!strcmp(lv(c, 0), "10.0mV") && !strcmp(lv(c, 1), "-4.00 div") && !strcmp(lv(c, 5), "10000X"), "CH2 values: %s | %s | %s",
              lv(c, 0), lv(c, 1), lv(c, 5));
        f_sel_ch = 0;
        c = sm_def(SM_CHANNEL);

        f_tb_idx = 19;                                   /* Horizontal */
        f_hpos = 5;
        f_acq_mode_v = f_refresh_v = 0;
        f_counter = 0;
        f_depth_idx = 1;
        CHECK(!strcmp(lv(h, 0), "1.0ms") && !strcmp(lv(h, 1), "20.00us") && !strcmp(lv(h, 2), ">") && !strcmp(lv(h, 3), "Sample") &&
              !strcmp(lv(h, 4), "8K") && !strcmp(lv(h, 5), "<off>") && !strcmp(lv(h, 6), "High") && !strcmp(lv(h, 7), "<off>"),
              "Horizontal values: %s | %s | %s", lv(h, 0), lv(h, 1), lv(h, 4));
        f_tb_idx = 36;
        f_hpos = -3;
        f_acq_mode_v = f_refresh_v = f_xy = 1;
        f_counter = 1;
        f_depth_idx = 0;
        CHECK(!strcmp(lv(h, 0), "1000s") && !strcmp(lv(h, 1), "-12.00us") && !strcmp(lv(h, 3), "Peak detect") && !strcmp(lv(h, 4), "4K") &&
              !strcmp(lv(h, 5), "<on>") && !strcmp(lv(h, 6), "Low") && !strcmp(lv(h, 7), "<on>"), "Horizontal values 2: %s | %s | %s", lv(h, 0), lv(h, 1), lv(h, 3));
        f_tb_idx = 37;                                   /* no such time base: no read past the table */
        CHECK(!strcmp(lv(h, 0), "-"), "time base 37 reads %s", lv(h, 0));
        f_tb_idx = 19;
        f_xy = 0;
        f_stopped = 1;                                   /* the depth cannot change while stopped */
        CHECK(!strcmp(lv(h, 4), "~4K") && !strcmp(lv(h, 1), "-12.00us"), "stopped: depth '%s'", lv(h, 4));
        f_roll = 1;                                      /* roll mode holds the position, but only while running */
        CHECK(!strcmp(lv(h, 1), "-12.00us") && !strcmp(lv(h, 2), ">"), "roll, stopped: position '%s'", lv(h, 1));
        f_stopped = 0;
        CHECK(!strcmp(lv(h, 1), "~-12.00us") && !strcmp(lv(h, 2), "~>") && !strcmp(lv(h, 4), "4K"), "roll, running: position '%s' centre '%s'", lv(h, 1), lv(h, 2));
        f_roll = 0;
        f_acq_mode_v = f_refresh_v = 0;
        f_counter = 0;
        f_depth_idx = 1;

        /* every row fits beside its label in the side layout, in these states and with the widest values */
        f_level[0][0] = -100;
        ch_coupling[0] = 2;
        ch_probe_v[0] = 4;
        ch_bw[0] = 1;
        f_trig[2] = 1;
        f_trig[3] = 1;
        f_acq_mode_v = 1;
        f_hpos = -2500;
        for (unsigned r = 0; r < 10; r++) {
            CHECK(r >= t->nrows || fits_side(t, r), "Trigger row %u does not fit: '%s' '%s'", r, t->label(r), lv(t, r));
            CHECK(r >= c->nrows || fits_side(c, r), "Channel row %u does not fit: '%s' '%s'", r, c->label(r), lv(c, r));
            CHECK(r >= h->nrows || fits_side(h, r), "Horizontal row %u does not fit: '%s' '%s'", r, h->label(r), lv(h, r));
        }
        ch_unit[0] = 1;
        ch_probe_a[0] = 2;
        snprintf(probe_user[0], sizeof probe_user[0], "99999.9V/A");
        CHECK(fits_side(c, 5) && fits_side(c, 6) && fits_side(c, 7), "current-probe rows do not fit");
        snprintf(probe_user[0], sizeof probe_user[0], "1.00000V/A");
        ch_unit[0] = 0;
        ch_probe_a[0] = 0;
        f_level[0][0] = 0;
        ch_coupling[0] = 0;
        ch_probe_v[0] = 1;
        ch_bw[0] = 0;
        memset(f_trig, 0, sizeof f_trig);
        f_acq_mode_v = 0;
        f_hpos = 0;

        /* 24c. what each row's change does: the stock routine, its arguments, the stock limits.
         * Right (+1) / left (-1) do what the stock arrow pair of that quantity does: right = the
         * stock up or right arrow (codes 11 / 14), left = the stock down or left arrow (12 / 13). */
        menus_reset();
        f_level[0][0] = 10;                              /* Trigger */
        f_popup_set(0x15);
        t->change(0, 1);
        CHECK(f_level[0][0] == 11 && !f_popup_on, "Level right: %d, popup %u", (int)f_level[0][0], f_popup_on);
        CALLS("trig_level(1) ", "Level right called '%s'", calls);
        t->change(0, -1);
        t->change(0, -1);
        CHECK(f_level[0][0] == 9 && !f_popup_on, "Level left twice: %d", (int)f_level[0][0]);
        CALLS("trig_level(-1) trig_level(-1) ", "Level left called '%s'", calls);
        f_level[0][0] = 100;                             /* the stock routine holds its own limit */
        t->change(0, 1);
        CHECK(f_level[0][0] == 100, "Level at the limit: %d", (int)f_level[0][0]);
        f_level[0][0] = 10;
        calls[0] = 0;
        t->change(1, -1);
        CALLS("", "50 %% on the left arrow called '%s'", calls);
        t->change(1, 1);
        CHECK(f_level[0][0] == 7, "50 %%: level %d", (int)f_level[0][0]);
        CALLS("trig_centre() ", "50 %% called '%s'", calls);
        t->change(2, 1);
        CHECK(f_trig[0] == 1, "Source right: %u", f_trig[0]);
        CALLS("trig_apply() trig_redraw(1) ", "Source called '%s'", calls);
        t->change(2, -1);
        CHECK(f_trig[0] == 0, "Source left: %u", f_trig[0]);
        CALLS("trig_apply() trig_redraw(1) ", "Source back called '%s'", calls);
        f_trig[0] = 1;
        t->change(3, 1);
        CHECK(f_trig[2] == 1, "Slope right: %u", f_trig[2]);
        CALLS("trig_thresh(1) trig_apply() ", "Slope called '%s' (the threshold pair of the source, then the trigger word)", calls);
        t->change(3, 1);
        CHECK(f_trig[2] == 0, "Slope again: %u", f_trig[2]);
        calls[0] = 0;
        t->change(4, 1);
        CHECK(f_trig[3] == 1, "Sweep right: %u", f_trig[3]);
        CALLS("sweep(NORM) ", "Sweep Auto -> Normal called '%s'", calls);
        t->change(4, 1);
        CALLS("sweep(SING) ", "Sweep Normal -> Single called '%s'", calls);
        t->change(4, 1);
        CHECK(f_trig[3] == 0, "Sweep wraps: %u", f_trig[3]);
        CALLS("sweep(AUT) ", "Sweep Single -> Auto called '%s'", calls);
        t->change(4, -1);
        CHECK(f_trig[3] == 2, "Sweep left from Auto: %u", f_trig[3]);
        CALLS("sweep(SING) ", "Sweep Auto -> Single called '%s'", calls);
        f_trig[3] = 7;                                   /* a byte that is no sweep: the step is still one of the three */
        t->change(4, 1);
        CHECK(f_trig[3] <= 2, "Sweep from a bad byte: %u", f_trig[3]);
        f_trig[3] = 0;
        calls[0] = 0;
        t->change(5, 1);
        CHECK(f_trig[1] == 1, "Coupling right: %u", f_trig[1]);
        CALLS("trig_thresh(1) trig_apply() ", "Coupling called '%s'", calls);
        t->change(5, -1);
        CHECK(f_trig[1] == 0, "Coupling left: %u", f_trig[1]);
        calls[0] = 0;
        f_trig[0] = 0;
        f_stopped = 0;
        t->change(6, -1);
        CALLS("", "Force on the left arrow called '%s'", calls);
        t->change(6, 1);
        CALLS("trig_force(0) ", "Force called '%s'", calls);
        f_stopped = 1;
        t->change(6, 1);
        CALLS("", "Force while stopped (greyed) called '%s'", calls);
        f_stopped = 0;
        t->change(7, 1);
        t->change(200, -1);
        CALLS("", "a row past the end called '%s'", calls);

        ch_vidx[0] = 10;                                 /* Channel, CH1 selected */
        ch_pos[0] = 0;
        c->change(0, 1);
        CHECK(ch_vidx[0] == 9, "V/div right: index %u", ch_vidx[0]);
        CALLS("vdiv(0,-1,1) vdiv_done(0) ", "V/div right called '%s' (the stock right arrow, code 14)", calls);
        c->change(0, -1);
        CHECK(ch_vidx[0] == 10, "V/div left: index %u", ch_vidx[0]);
        CALLS("vdiv(0,1,1) vdiv_done(0) ", "V/div left called '%s'", calls);
        c->change(1, 1);
        CHECK(ch_pos[0] == 1 && !f_popup_on, "Position right: %d", ch_pos[0]);
        CALLS("pos(0,1) ", "Position right called '%s'", calls);
        c->change(1, -1);
        c->change(1, -1);
        CHECK(ch_pos[0] == -1, "Position left twice: %d", ch_pos[0]);
        CALLS("pos(0,-1) pos(0,-1) ", "Position left called '%s'", calls);
        ch_pos[0] = 44;
        c->change(2, -1);
        CALLS("", "Position to 0 on the left arrow called '%s'", calls);
        c->change(2, 1);
        CHECK(ch_pos[0] == 0 && !f_popup_on, "Position to 0: %d, popup %u", ch_pos[0], f_popup_on);
        CALLS("pos_set(0,0) ", "Position to 0 called '%s'", calls);
        c->change(3, 1);
        CALLS("coupling(0,1) ", "Coupling DC -> AC called '%s'", calls);
        c->change(3, 1);
        CALLS("coupling(0,2) ", "Coupling AC -> GND called '%s'", calls);
        c->change(3, 1);
        CALLS("coupling(0,0) ", "Coupling GND -> DC called '%s'", calls);
        c->change(3, -1);
        CHECK(ch_coupling[0] == 2, "Coupling left from DC: %u", ch_coupling[0]);
        ch_coupling[0] = 0;
        calls[0] = 0;
        ch_probe_v[0] = 0;                               /* voltage probe ratio: 1X .. 10000X, both ways round */
        c->change(5, 1);
        CHECK(ch_probe_v[0] == 1, "ratio right: %u", ch_probe_v[0]);
        CALLS("probe_ratio(0,1) ", "ratio right called '%s'", calls);
        ch_probe_v[0] = 4;
        c->change(5, 1);
        CALLS("probe_ratio(0,0) ", "ratio right from 10000X called '%s'", calls);
        c->change(5, -1);
        CHECK(ch_probe_v[0] == 4, "ratio left from 1X: %u", ch_probe_v[0]);
        ch_probe_v[0] = 1;
        calls[0] = 0;
        f_probe_digit = 3;                               /* the user ratio belongs to a current probe */
        c->change(6, 1);
        c->change(7, 1);
        CHECK(f_probe_digit == 3 && f_probe_edit == 2, "voltage probe: User rows changed something (digit %d)", f_probe_digit);
        CALLS("", "voltage probe: User rows called '%s'", calls);
        c->change(4, 1);                                 /* unit V -> A: the stock probe-page key, then the user text is made from the new factor */
        CHECK(ch_unit[0] == 1 && f_probe_edit == 2 && f_probe_digit == 3 && !strcmp(probe_user[0], "1.00000V/A"),
              "unit to A: unit %u, edit %u, digit %d, text '%s'", ch_unit[0], f_probe_edit, f_probe_digit, probe_user[0]);
        CALLS("probe_key(0,0) probe_key(0,2) ", "unit to A called '%s'", calls);
        c->change(5, 1);                                 /* current ratio 1.0 -> 0.1 V/A */
        CHECK(ch_probe_a[0] == 1 && !strcmp(probe_user[0], "0.10000V/A") && f_probe_edit == 2 && f_probe_digit == 3,
              "current ratio right: %d, text '%s', edit %u", ch_probe_a[0], probe_user[0], f_probe_edit);
        CALLS("probe_ratio(0,1) probe_key(0,2) ", "current ratio called '%s'", calls);
        c->change(5, -1);
        c->change(5, -1);
        CHECK(ch_probe_a[0] == 2 && !strcmp(probe_user[0], "0.01000V/A"), "current ratio left twice: %d '%s'", ch_probe_a[0], probe_user[0]);
        c->change(5, 1);
        CHECK(ch_probe_a[0] == 0 && !strcmp(probe_user[0], "1.00000V/A"), "current ratio wraps: %d '%s'", ch_probe_a[0], probe_user[0]);
        calls[0] = 0;
        c->change(7, 1);                                 /* the digit the User ratio row changes: 1 .. 6 */
        CHECK(f_probe_digit == 4, "User digit right: %d", f_probe_digit);
        c->change(7, 1);
        c->change(7, 1);
        CHECK(f_probe_digit == 5, "User digit stops at the last: %d", f_probe_digit);
        for (int k = 0; k < 7; k++)
            c->change(7, -1);
        CHECK(f_probe_digit == 0, "User digit stops at the first: %d", f_probe_digit);
        CALLS("", "User digit called '%s'", calls);
        f_probe_digit = 2;
        c->change(6, 1);                                 /* the stock editor does the arithmetic: edit on, digit kept, one step, edit off */
        CHECK(!strcmp(probe_user[0], "1.01000V/A") && f_probe_edit == 2 && f_probe_digit == 2, "User ratio right: '%s', edit %u, digit %d",
              probe_user[0], f_probe_edit, f_probe_digit);
        CALLS("probe_key(0,2) user_digit(0,1) ", "User ratio right called '%s'", calls);
        c->change(6, -1);
        c->change(6, -1);
        CHECK(!strcmp(probe_user[0], "0.99000V/A") && f_probe_edit == 2, "User ratio left twice: '%s'", probe_user[0]);
        f_probe_digit = 77;                              /* a digit byte out of range is not handed to the stock editor */
        c->change(6, 1);
        CHECK(f_probe_digit >= 0 && f_probe_digit <= 5 && f_probe_edit == 2, "User ratio with a bad digit byte: %d", f_probe_digit);
        f_probe_digit = 0;
        calls[0] = 0;
        c->change(4, -1);                                /* back to V */
        CHECK(ch_unit[0] == 0 && f_probe_edit == 2, "unit back to V: %u", ch_unit[0]);
        CALLS("probe_key(0,0) ", "unit to V called '%s'", calls);
        c->change(8, 1);
        CHECK(ch_bw[0] == 1, "Bandwidth limit right: %u", ch_bw[0]);
        CALLS("bw(0,1) ", "Bandwidth called '%s'", calls);
        c->change(8, -1);
        CALLS("bw(0,0) ", "Bandwidth back called '%s'", calls);
        ch_on[0] = 0;                                    /* off: the greyed rows do nothing, no popup either */
        msg_off();
        c->change(0, 1);
        c->change(0, -1);
        c->change(1, 1);
        c->change(2, 1);
        CHECK(!f_popup_on && ch_vidx[0] == 10 && ch_pos[0] == 0, "CH1 off: a greyed row changed something");
        CALLS("", "CH1 off: greyed rows called '%s'", calls);
        c->change(9, 1);                                 /* the switch itself works: on again */
        CHECK(ch_on[0] == 1, "Channel on: %u", ch_on[0]);
        CALLS("ch_onoff(0,1) ", "Channel on called '%s'", calls);
        f_xy = 1;
        c->change(9, 1);
        CHECK(ch_on[0] == 1 && !f_popup_on, "Channel in XY mode: %u", ch_on[0]);
        CALLS("", "Channel in XY mode (greyed) called '%s'", calls);
        f_xy = 0;
        f_stopped = 1;
        ch_captured[0] = 0;
        c->change(9, -1);
        CHECK(ch_on[0] == 1 && !f_popup_on, "Channel while stopped without a capture: %u", ch_on[0]);
        CALLS("", "Channel while stopped without a capture (greyed) called '%s'", calls);
        ch_captured[0] = 1;
        f_stopped = 0;
        c->change(9, 1);                                 /* off while CH2 is on: stock moves the selection, the list follows */
        CHECK(ch_on[0] == 0 && f_sel_ch == 1 && !strcmp(sm_def(SM_CHANNEL)->title, "CH2"), "CH1 off: on %u, selected %u", ch_on[0], f_sel_ch);
        CALLS("ch_onoff(0,0) ", "Channel off called '%s'", calls);
        c = sm_def(SM_CHANNEL);                          /* now CH2's list: its rows act on channel 1 */
        c->change(3, 1);
        c->change(1, 1);
        c->change(0, -1);
        CALLS("coupling(1,1) pos(1,1) vdiv(1,1,1) vdiv_done(1) ", "CH2 rows called '%s'", calls);
        ch_coupling[1] = 0;
        ch_on[0] = 1;
        f_sel_ch = 0;
        c = sm_def(SM_CHANNEL);
        c->change(10, 1);
        CALLS("", "a Channel row past the end called '%s'", calls);

        f_tb_idx = 19;                                   /* Horizontal */
        h->change(0, 1);
        CHECK(f_tb_idx == 20, "Timebase right: %u", f_tb_idx);
        CALLS("timebase(1) ", "Timebase right called '%s' (the stock up arrow, code 11)", calls);
        h->change(0, -1);
        CALLS("timebase(-1) ", "Timebase left called '%s'", calls);
        f_hpos = 0;
        h->change(1, 1);
        CHECK(f_hpos == -1, "Position right: %d", (int)f_hpos);
        CALLS("hpos(-1,1) ", "Position right called '%s' (the stock right arrow, code 14)", calls);
        h->change(1, -1);
        h->change(1, -1);
        CHECK(f_hpos == 1, "Position left twice: %d", (int)f_hpos);
        CALLS("hpos(1,1) hpos(1,1) ", "Position left called '%s'", calls);
        f_hpos = 37;
        h->change(2, -1);
        CALLS("", "Position to centre on the left arrow called '%s'", calls);
        h->change(2, 1);
        CHECK(f_hpos == 0, "Position to centre: %d", (int)f_hpos);
        CALLS("hpos(-37,1) ", "Position to centre called '%s'", calls);
        f_hpos = -12;
        h->change(2, 1);
        CALLS("hpos(12,1) ", "Position to centre from the other side called '%s'", calls);
        f_roll = 1;                                      /* roll mode while running: both greyed */
        f_hpos = 50;
        h->change(1, 1);
        h->change(2, 1);
        CHECK(f_hpos == 50, "roll mode: position %d", (int)f_hpos);
        CALLS("", "roll mode: greyed rows called '%s'", calls);
        f_roll = 0;
        f_hpos = 0;
        h->change(3, 1);
        CHECK(f_acq_mode_v == 1, "Acquire right: %u", f_acq_mode_v);
        CALLS("acq_mode(1) ", "Acquire called '%s'", calls);
        h->change(3, -1);
        CALLS("acq_mode(0) ", "Acquire back called '%s'", calls);
        f_depth_idx = 1;
        h->change(4, 1);
        CHECK(f_depth_idx == 0, "Memory depth right: %u", f_depth_idx);
        CALLS("depth(0) ", "Memory depth called '%s'", calls);
        h->change(4, -1);
        CHECK(f_depth_idx == 1, "Memory depth left: %u", f_depth_idx);
        CALLS("depth(1) ", "Memory depth back called '%s'", calls);
        f_stopped = 1;                                   /* stopped: greyed, the depth byte and the hardware stay as they are */
        msg_off();
        h->change(4, 1);
        CHECK(f_depth_idx == 1 && !f_popup_on, "Memory depth while stopped: %u", f_depth_idx);
        CALLS("", "Memory depth while stopped (greyed) called '%s'", calls);
        f_stopped = 0;
        h->change(5, 1);
        CHECK(f_xy == 1, "XY right: %u", f_xy);
        CALLS("xy(1) ", "XY called '%s'", calls);
        h->change(5, 1);
        CALLS("xy(0) ", "XY back called '%s'", calls);
        h->change(6, -1);
        CHECK(f_refresh_v == 1, "Refresh left: %u", f_refresh_v);
        CALLS("refresh(1) ", "Refresh called '%s'", calls);
        h->change(6, -1);
        CALLS("refresh(0) ", "Refresh back called '%s'", calls);
        h->change(7, 1);
        CHECK(f_counter == 1, "Counter right: %u", (unsigned)f_counter);
        CALLS("status() ", "Counter called '%s'", calls);
        f_counter = 0x100;                               /* any non-zero value is on */
        h->change(7, 1);
        CHECK(f_counter == 0, "Counter off: %u", (unsigned)f_counter);
        calls[0] = 0;
        h->change(8, 1);
        CALLS("", "a Horizontal row past the end called '%s'", calls);

        /* 24d. the keys while a list is open */
        menus_reset();
        menu_pass(17, 30);
        n_keys = 0;
        f_key_latch = 0;                                 /* injected arrows: one step each */
        menu_pass(12, 30);
        menu_pass(12, 30);
        CHECK(S.menu.sel == 2 && n_keys == 0 && sm_shown(&S.menu) == SM_TRIGGER, "down twice: sel %u, %u stock calls", S.menu.sel, n_keys);
        menu_pass(14, 30);                               /* right on Source */
        CHECK(f_trig[0] == 1 && n_keys == 0, "right on Source: %u", f_trig[0]);
        menu_pass(13, 30);
        CHECK(f_trig[0] == 0 && n_keys == 0, "left on Source: %u", f_trig[0]);
        menu_pass(11, 30);
        CHECK(S.menu.sel == 1 && n_keys == 0, "up: sel %u", S.menu.sel);
        calls[0] = 0;
        for (int k = 1; k <= 4; k++)                     /* F1..F4: no function, and the stock bar stays asleep */
            menu_pass(k, 30);
        CHECK(n_keys == 0 && !n_soft_wake && !n_soft_dispatch && f_menu_visible == 0 && sm_shown(&S.menu) == SM_TRIGGER && S.menu.sel == 1 && !n_bar_frames,
              "soft keys: %u stock calls, %u wakes, visible %u, list %d", n_keys, n_soft_wake, f_menu_visible, sm_shown(&S.menu));
        CALLS("", "soft keys called '%s'", calls);
        menu_pass(18, 30);                               /* Run/Stop: stock, the list stays */
        CHECK(n_keys == 1 && last_key == 18 && f_stopped == 1 && sm_shown(&S.menu) == SM_TRIGGER, "Run/Stop: %u stock calls, stopped %d, list %d",
              n_keys, f_stopped, sm_shown(&S.menu));
        menu_pass(18, 30);
        menu_pass(19, 30);                               /* the two chords: stock, the list stays */
        menu_pass(20, 30);
        CHECK(n_keys == 4 && last_key == 20 && sm_shown(&S.menu) == SM_TRIGGER, "chords: %u stock calls, list %d", n_keys, sm_shown(&S.menu));
        n_keys = n_redraws = 0;
        menu_pass(8, 30);                                /* Back closes the list and is not handed on */
        CHECK(!sm_shown(&S.menu) && !(S.menu.flags & (MENU_OPEN | SM_BITS)) && n_keys == 0 && n_redraws >= 1 && !title_drawn()[0],
              "Back: list %d, flags %02X, %u stock calls", sm_shown(&S.menu), S.menu.flags, n_keys);
        menu_pass(8, 30);
        CHECK(n_keys == 1 && last_key == 8, "the second Back is the firmware's: %u calls", n_keys);
        for (int k = 11; k <= 14; k++) {                 /* closed: the arrows adjust directly, as stock */
            n_keys = 0;
            menu_pass(k, 30);
            CHECK(n_keys == 1 && last_key == k && !sm_shown(&S.menu), "list closed: arrow %d did not reach the stock handler", k);
        }
        CALLS("", "list closed: an arrow called '%s'", calls);
        n_keys = 0;                                      /* closed, its menu still the current one, the bar hidden: F1..F4 must not wake the stock bar */
        for (int k = 1; k <= 4; k++)
            menu_pass(k, 30);
        CHECK(n_keys == 0 && !n_soft_wake && f_menu_visible == 0 && !n_bar_frames, "list closed: soft keys woke the stock bar (%u calls, %u wakes)", n_keys, n_soft_wake);
        f_menu_cur = 6;                                  /* ... but the bar of a menu that has no list (Decode) wakes as before */
        menu_pass(1, 30);
        CHECK(n_keys == 1 && n_soft_wake == 1 && f_menu_visible == 1, "Decode menu hidden: F1 must wake it (%u calls)", n_keys);
        menu_pass(2, 30);                                /* and its keys work */
        CHECK(n_keys == 2 && n_soft_dispatch == 1, "Decode menu showing: F2 did not reach it");
        menu_pass(8, 30);

        static const int closers[] = {5, 16};            /* Mode, Auto: stock, and the list goes (Save, Measure: section 25; System: 26) */
        for (unsigned i = 0; i < 2; i++) {
            menus_reset();
            menu_pass(7, 30);
            CHECK(sm_shown(&S.menu) == SM_HORI, "Hori list not open before key %d", closers[i]);
            n_keys = n_frames = n_list_frames = n_show = 0;
            menu_pass(closers[i], 30);
            CHECK(n_keys == 1 && last_key == closers[i] && !(S.menu.flags & (MENU_OPEN | SM_BITS)) && !n_list_frames,
                  "key %d: %u stock calls, flags %02X, %u frames with the list after it", closers[i], n_keys, S.menu.flags, n_list_frames);
            if (closers[i] == 5)
                CHECK(f_mode == 2 && n_frames == 2, "Mode: mode %u, %u frames", f_mode, n_frames);
            else
                CHECK(f_menu_visible == 0 && n_frames == 2, "Auto: visible %u, %u frames", f_menu_visible, n_frames);
            f_mode = 0;
        }

        /* a held arrow (the scan delivers it on every pass): up / down and the continuous
         * quantities repeat after 0.6 s, level and positions with the stock acceleration 1 / 3 / 5;
         * a choice, a switch, an action and V/div (stock: no repeat) step once per press */
        menus_reset();
        menu_pass(17, 30);
        f_level[0][0] = -100;
        calls[0] = 0;
        arrow_down(14, 50, 10);                          /* Level, right held 0.5 s */
        CHECK(f_level[0][0] == -99, "Level held 0.5 s: %d", (int)f_level[0][0]);
        arrow_down(14, 150, 10);                         /* ... 2 s */
        CHECK(f_level[0][0] > -99 + 20 && strstr(calls, "trig_level(3) ") && strstr(calls, "trig_level(5) ") && !strstr(calls, "trig_level(2)"),
              "Level held 2 s: %d, calls '%s'", (int)f_level[0][0], calls);
        arrow_up();
        calls[0] = 0;
        press(13);                                       /* a new press is one step again */
        CALLS("trig_level(-1) ", "Level, a short press after the hold called '%s'", calls);
        S.menu.sel = 2;                                  /* Source: one change however long the key is down */
        f_trig[0] = 0;
        arrow_down(14, 200, 10);
        arrow_up();
        CHECK(f_trig[0] == 1, "Source held 2 s: %u", f_trig[0]);
        CALLS("trig_apply() trig_redraw(1) ", "Source held 2 s called '%s'", calls);
        f_trig[0] = 0;
        S.menu.sel = 6;                                  /* Force: once */
        arrow_down(14, 200, 10);
        arrow_up();
        CALLS("trig_force(0) ", "Force held 2 s called '%s'", calls);
        S.menu.sel = 0;                                  /* down held: moves on through the rows */
        arrow_down(12, 100, 10);
        arrow_up();
        CHECK(S.menu.sel >= 3 && S.menu.sel <= 6, "down held 1 s: sel %u", S.menu.sel);
        menu_pass(6, 30);
        ch_vidx[0] = 10;
        ch_pos[0] = 0;
        calls[0] = 0;
        S.menu.sel = 0;                                  /* V/div: once (relays) */
        arrow_down(13, 200, 10);
        arrow_up();
        CHECK(ch_vidx[0] == 11, "V/div held 2 s: index %u", ch_vidx[0]);
        CALLS("vdiv(0,1,1) vdiv_done(0) ", "V/div held 2 s called '%s'", calls);
        S.menu.sel = 1;                                  /* Position: repeats, accelerating */
        arrow_down(14, 200, 10);
        arrow_up();
        CHECK(ch_pos[0] > 20 && strstr(calls, "pos(0,5) "), "Position held 2 s: %d, calls '%s'", ch_pos[0], calls);
        ch_pos[0] = 0;
        menu_pass(7, 30);
        f_tb_idx = 10;
        calls[0] = 0;
        arrow_down(14, 100, 10);                         /* Timebase: repeats one step at a time, as the stock arrow */
        arrow_up();
        CHECK(f_tb_idx >= 13 && f_tb_idx <= 15 && !strstr(calls, "timebase(3)"), "Timebase held 1 s: index %u, calls '%s'", f_tb_idx, calls);
        f_tb_idx = 19;
        S.menu.sel = 5;                                  /* XY: once */
        calls[0] = 0;
        arrow_down(14, 200, 10);
        arrow_up();
        CALLS("xy(1) ", "XY held 2 s called '%s'", calls);
        f_xy = 0;
        menu_pass(8, 30);

        /* the physical keys through the key task model (scan, latch, release): the same */
        menus_reset();
        phys_key = 17;
        pass();
        phys_key = 0;
        pass();
        CHECK(sm_shown(&S.menu) == SM_TRIGGER && f_menu_visible == 0, "physical Trigger key: list %d", sm_shown(&S.menu));
        phys_key = 12;
        pass();
        phys_key = 0;
        pass();
        CHECK(S.menu.sel == 1, "physical down: sel %u", S.menu.sel);
        set("KEY 12");                                   /* and the remote key of the desktop app */
        pass();
        set("KEY 14");
        pass();
        pass();
        CHECK(S.menu.sel == 2 && f_trig[0] == 1 && !f_key_first, "KEY 12, KEY 14: sel %u, source %u", S.menu.sel, f_trig[0]);
        f_trig[0] = 0;
        set("KEY 17");
        pass();
        CHECK(!sm_shown(&S.menu), "KEY 17 with the Trigger list open did not close it");
        set("KEY 6");
        pass();
        pass();
        CHECK(sm_shown(&S.menu) == SM_CHANNEL && f_menu_visible == 0, "KEY 6: list %d", sm_shown(&S.menu));
        f_key_latch = 0;

        /* 24e. Menu Time: the list goes when the stock countdown is over, as the stock bar does */
        menus_reset();
        menu_time_ms = 5000;
        menu_pass(7, 30);
        for (int k = 0; k < 100; k++)                    /* 3 s without a key */
            menu_pass(0, 30);
        CHECK(sm_shown(&S.menu) == SM_HORI && !strcmp(title_drawn(), "HORIZONTAL"), "3 s of 5: the list is gone");
        menu_pass(12, 30);                               /* a key starts the time again */
        for (int k = 0; k < 150; k++)
            menu_pass(0, 30);
        CHECK(sm_shown(&S.menu) == SM_HORI && S.menu.sel == 1, "4.5 s after a key: the list is gone");
        n_redraws = 0;
        for (int k = 0; k < 30; k++)
            menu_pass(0, 30);
        CHECK(!sm_shown(&S.menu) && !(S.menu.flags & (MENU_OPEN | SM_BITS)) && !title_drawn()[0] && n_redraws == 1 && f_menu_visible == 0 && !n_bar_frames,
              "Menu Time over: list %d, flags %02X, %u redraws", sm_shown(&S.menu), S.menu.flags, n_redraws);
        n_keys = 0;
        calls[0] = 0;
        menu_pass(11, 30);                               /* and the arrows adjust directly again */
        CHECK(n_keys == 1 && last_key == 11, "after Menu Time: the arrow was not the firmware's");
        CALLS("", "after Menu Time: the arrow called '%s'", calls);
        menu_pass(7, 30);
        f_menu_timer = 0;                                /* the frame in which the time runs out already has no list */
        n_list_frames = 0;
        display_pass();
        CHECK(!n_list_frames, "the list was drawn after its time");
        decode_task(2);
        CHECK(!(S.menu.flags & MENU_OPEN), "the list stayed open after its time");
        menu_time_ms = 10000;

        /* the list also goes when the stock menu system moves on by itself */
        menus_reset();
        menu_pass(17, 30);
        f_menu_cur = 2;                                  /* another menu became the current one */
        n_list_frames = 0;
        menu_pass(0, 30);
        CHECK(!n_list_frames && !(S.menu.flags & (MENU_OPEN | SM_BITS)), "another current menu: the list stayed");
        menus_reset();
        menu_pass(17, 30);
        f_menu_visible = 1;                              /* the stock bar came up (an SCPI command, a stock path of its own) */
        n_list_frames = 0;
        n_keys = 0;
        key_hook(12);                                    /* ... then the keys are the stock menu's at once */
        CHECK(n_keys == 1 && S.menu.sel == 0, "stock bar showing: the arrow was taken by the list");
        key_hook(2);
        CHECK(n_keys == 2 && n_soft_dispatch == 1, "stock bar showing: the soft key was swallowed");
        menu_pass(0, 30);
        CHECK(!n_list_frames && !(S.menu.flags & (MENU_OPEN | SM_BITS)), "stock bar showing: the list stayed");

        /* the Decode menu and the lists hand over to each other */
        menus_reset();
        f_menu_cur = 6;
        f_menu_visible = 1;
        decode_menu_enter(0);
        soft_key(3);
        S.menu.sel = 9;
        S.menu.top = 2;
        CHECK(list_open() && !sm_shown(&S.menu), "Decode list not open");
        menu_pass(17, 30);                               /* Trigger while the Decode list is open */
        CHECK(sm_shown(&S.menu) == SM_TRIGGER && !list_open() && S.menu.sel == 0 && S.menu.top == 0 && f_menu_visible == 0 && !n_bar_frames &&
              !strcmp(title_drawn(), "TRIGGER"), "Trigger from the Decode list: list %d, sel %u, visible %u", sm_shown(&S.menu), S.menu.sel, f_menu_visible);
        S.menu.sel = 4;
        f_menu_cur = 6;                                  /* Save -> F4 Decode (the list would have closed on Save; here: a stale one) */
        f_menu_visible = 1;
        decode_menu_enter(0);
        soft_key(3);                                     /* Settings opens the Decode list at once, from its first row */
        CHECK(list_open() && S.menu.sel == 0 && !(S.menu.flags & SM_BITS), "Settings after a stock list: flags %02X, sel %u", S.menu.flags, S.menu.sel);
        counters_reset();
        overlay_flush(fb);
        CHECK(any_drawn("DECODE") && any_drawn("Mode"), "the Decode list is not drawn after a stock list");
        soft_key(3);
        CHECK(!list_open() && !(S.menu.flags & MENU_OPEN), "Settings did not close the Decode list");

        /* drawing: both layouts, inside the framebuffer, greyed rows dim, the result text not under it */
        menus_reset();
        menu_pass(6, 30);
        ch_on[0] = 0;
        S.status = ST_NO_LEVELS;                         /* a status line that would be on screen */
        for (int full = 0; full < 2; full++) {
            f_set_style = (uint8_t)full;
            memset(fb, 0xEE, 38400);
            counters_reset();
            overlay_flush(fb);
            int grey = 0, white = 0;
            for (unsigned k = 0; k < n_draws && k < 48; k++) {
                grey |= !strcmp(drawn[k], "V/div") && drawn_col[k] == 10;     /* the selected row, greyed: dim as well (an outline, no fill) */
                grey |= (!strcmp(drawn[k], "Position") && drawn_col[k] == 10) << 1;
                white |= !strcmp(drawn[k], "Coupling") && drawn_col[k] == 1;
            }
            CHECK(canaries_ok() && n_flush == 1 && fb_pixel(fb, full ? 8 : 140, 100) == 8 && fb_pixel(fb, full ? 7 : 139, 100) == 0xE,
                  "layout %d: panel edge %d, flags %02X", full, fb_pixel(fb, full ? 8 : 140, 100), S.menu.flags);
            CHECK(!strcmp(title_drawn(), "CH1") && grey == 3 && white && !any_drawn("No signal"), "layout %d: title '%s', greyed %d, plain %d", full,
                  title_drawn(), grey, white);
            CHECK(sm_shown(&S.menu) == SM_CHANNEL, "layout %d: the list id was lost (flags %02X)", full, S.menu.flags);
        }
        f_set_style = 0;
        ch_on[0] = 1;
        S.status = ST_NONE;
        menu_pass(8, 30);

        /* 24f. the escape hatch: the row "Menus" of the Decode list, a spare byte of the stock settings.
         * 1 = Stock, anything else = List (0 after an install: the lists are on) */
        CHECK(DECODE_MENU.nrows == 13 && !strcmp(DECODE_MENU.label(11), "Menus"), "the Menus row: %u rows, row 11 '%s'", DECODE_MENU.nrows, DECODE_MENU.label(11));
        f_set_menus = 0;
        CHECK(!strcmp(row_value(11), "List"), "Menus byte 0 reads %s", row_value(11));
        DECODE_MENU.change(11, 1);
        CHECK(f_set_menus == 1 && !strcmp(row_value(11), "Stock"), "Menus +1: byte %u, reads %s", f_set_menus, row_value(11));
        DECODE_MENU.change(11, 1);
        CHECK(f_set_menus == 0 && !strcmp(row_value(11), "List"), "Menus +1 again: byte %u", f_set_menus);
        DECODE_MENU.change(11, -1);
        CHECK(f_set_menus == 1, "Menus -1: byte %u", f_set_menus);
        f_set_menus = 0xA5;                              /* a byte that is neither: List, and the next step is Stock */
        CHECK(!strcmp(row_value(11), "List"), "Menus byte A5 reads %s", row_value(11));
        DECODE_MENU.change(11, 1);
        CHECK(f_set_menus == 1, "Menus +1 from a byte that is neither: %u", f_set_menus);
        CHECK(7 * (strlen("Menus") + strlen("Stock")) + 8 <= 162, "Menus row too wide");

        /* Menus = Stock: the three keys, the soft keys and the arrows are the stock firmware's, with
         * nothing of ours in between: the stock bar shows and is drawn */
        {
            uint8_t before[sizeof S];
            menus_reset();
            f_set_menus = 1;
            memcpy(before, &S, sizeof S);
            calls[0] = 0;
            menu_pass(17, 30);
            CHECK(f_menu_visible == 1 && f_menu_cur == 0 && f_focus == 0 && n_keys == 1 && n_show == 1 && n_hide == 0 && n_bar_frames == 1 &&
                  f_popup_on && f_popup == 0x19, "Stock, Trigger: visible %u, menu %u, %u calls, %u hide, popup %u", f_menu_visible, f_menu_cur, n_keys, n_hide, f_popup_on);
            menu_pass(3, 30);
            CHECK(n_keys == 2 && n_soft_dispatch == 1, "Stock: F3 did not reach the stock Trigger menu");
            menu_pass(6, 30);
            menu_pass(6, 30);
            CHECK(f_menu_visible == 1 && f_menu_cur == 1 && f_sel_ch == 1 && n_hide == 0, "Stock, CH twice: menu %u, channel %u", f_menu_cur, f_sel_ch);
            menu_pass(7, 30);
            menu_pass(7, 30);
            CHECK(f_menu_visible == 0 && f_menu_cur == 3 && n_hide == 1 && n_keys == 6, "Stock, Hori twice: visible %u, %u hide", f_menu_visible, n_hide);
            menu_pass(1, 30);
            CHECK(f_menu_visible == 1 && n_soft_wake == 1 && n_keys == 7, "Stock: F1 did not wake the stock Hori menu");
            for (int k = 8; k <= 20; k++) {
                unsigned was = n_keys;
                if (k == 9)                              /* (System opens the System list whatever Menus says: section 26f) */
                    continue;
                menu_pass(k, 30);
                CHECK(n_keys == was + 1 && last_key == k, "Stock: key %d did not reach the stock handler", k);
                f_mode = 0;
            }
            CHECK(!memcmp(before, &S, offsetof(__typeof__(S), seen_ms)) && !(S.menu.flags & (MENU_OPEN | SM_BITS)) && !n_list_frames,
                  "Stock: the state block changed, or a list was drawn (%u frames)", n_list_frames);
            CALLS("", "Stock: a list routine was called: '%s'", calls);
            menus_reset();                               /* switched to Stock while a list is open (the row is in the Decode list, so: by a recalled byte) */
            menu_pass(17, 30);
            f_set_menus = 1;
            n_keys = n_list_frames = 0;
            key_hook(12);
            CHECK(n_keys == 1, "Stock with a list still open: the arrow was taken");
            menu_pass(0, 30);
            CHECK(!n_list_frames && !(S.menu.flags & (MENU_OPEN | SM_BITS)), "Stock with a list still open: it stayed");
            f_set_menus = 0;
        }

        /* 24g. safe mode, a state block that is not set up, and one of another build: every key is
         * the stock firmware's, the stock bar shows, the block is not touched, nothing is drawn */
        for (int kind = 0; kind < 3; kind++) {
            uint8_t before[sizeof S];
            uint32_t ms_keep = f_ms;
            menus_reset();
            if (kind)
                f_ms = 5000;                             /* not set up: only inside the safe-mode window */
            if (kind == 0) {
                enter_safe();
            } else {
                memset(&S, 0xA5, sizeof S);
                if (kind == 2)
                    S.magic = 0xDEC0DE08u;
                S.menu.flags = (uint8_t)(MENU_OPEN | SM_TRIGGER << SM_SHIFT);   /* whatever the block says */
                S.menu.sel = 2;
            }
            memcpy(before, &S, sizeof S);
            f_menu_cur = 0;                              /* even with everything else as if the Trigger list were open */
            f_menu_visible = 0;
            calls[0] = 0;
            n_keys = 0;
            for (int k = 0; k <= 20; k++) {
                unsigned was = n_keys;
                f_menu_timer = 10000;
                key_hook(k);
                CHECK(n_keys == was + 1 && last_key == k, "kind %d: key %d did not reach the stock handler", kind, k);
                if (k == 4)
                    CHECK(n_soft_wake == 1 && f_menu_visible == 1, "kind %d: the soft keys did not wake the stock bar", kind);
                if (k == 6 || k == 7 || k == 17)
                    CHECK(f_menu_visible == 1 && f_menu_cur == (k == 6 ? 1 : k == 7 ? 3 : 0) && f_popup_on, "kind %d: key %d, stock menu %u visible %u",
                          kind, k, f_menu_cur, f_menu_visible);
                f_mode = 0;
            }
            CHECK(n_hide == 2, "kind %d: %u hides (Back and Auto only)", kind, n_hide);
            f_menu_cur = 0;
            f_menu_visible = 0;
            f_menu_timer = 10000;
            n_list_frames = 0;
            display_pass();
            CHECK(!n_list_frames && !n_draws, "kind %d: something was drawn (%u texts)", kind, n_draws);
            decode_task(2);
            CHECK(!memcmp(before, &S, sizeof S), "kind %d: the state block changed", kind);
            CALLS("", "kind %d: a list routine was called: '%s'", kind, calls);
            f_ms = ms_keep;
        }
        memset(&S, 0, sizeof S);                         /* power-off, and set up again */
        f_ms = 900000;
        decode_menu_enter(0);

        /* 24h. the multimeter and the generator: their keys never reach key_hook (key task), and a
         * list left open is neither drawn nor kept */
        for (int mode = 1; mode <= 2; mode++) {
            menus_reset();
            menu_pass(17, 30);
            CHECK(sm_shown(&S.menu) == SM_TRIGGER, "list not open before mode %d", mode);
            f_mode = (uint8_t)mode;
            CHECK(!sm_shown(&S.menu), "mode %d: the list counts as showing", mode);
            n_keys = n_list_frames = n_gen_keys = n_dmm_keys = 0;
            calls[0] = 0;
            display_pass();
            CHECK(!n_list_frames && !n_draws, "mode %d: the list was drawn (%u texts)", mode, n_draws);
            decode_task(2);
            CHECK(!(S.menu.flags & (MENU_OPEN | SM_BITS)), "mode %d: the list stayed open", mode);
            static const int some[] = {17, 6, 7, 1, 11, 14, 8};
            for (unsigned i = 0; i < 7; i++)
                menu_pass(some[i], 30);
            CHECK(n_keys == 0 && n_gen_keys + n_dmm_keys == 7 && !(S.menu.flags & MENU_OPEN) && !n_list_frames && f_menu_visible == 0,
                  "mode %d: %u keys through key_hook, %u to the mode's own handler", mode, n_keys, n_gen_keys + n_dmm_keys);
            CALLS("", "mode %d: a list routine was called: '%s'", mode, calls);
            f_mode = 0;
        }

        /* 24i. the factory key mode (the stock handler sends every key elsewhere) and the unlocked
         * factory menu (arrows calibrate): everything is the stock firmware's */
        menus_reset();
        f_factory_keys = 1;
        menu_pass(17, 30);
        CHECK(n_factory == 1 && !(S.menu.flags & MENU_OPEN) && f_menu_visible == 0 && n_hide == 0, "factory key mode: %u keys to it, flags %02X", n_factory, S.menu.flags);
        f_factory_keys = 0;
        menu_pass(17, 30);
        CHECK(sm_shown(&S.menu) == SM_TRIGGER, "list not open");
        f_factory_keys = 1;                              /* entered while a list is open */
        n_keys = 0;
        key_hook(12);
        key_hook(3);
        CHECK(n_keys == 2 && n_factory == 3, "factory key mode with a list open: %u keys to the stock handler", n_keys);
        f_factory_keys = 0;
        menus_reset();
        f_factory_menu = 1;
        menu_pass(6, 30);
        CHECK(f_menu_visible == 1 && f_menu_cur == 1 && !(S.menu.flags & MENU_OPEN) && n_hide == 0 && n_bar_frames == 1, "factory menu unlocked: visible %u", f_menu_visible);
        menu_pass(8, 30);
        f_factory_menu = 0;

        stock_menus = 0;                                 /* leave everything as the sections above expect it */
        menus_reset();
        stock_menus = 0;
        f_stopped = 1;
        f_menu_cur = 6;
        f_menu_visible = 1;
        f_depth_idx = keep_depth;
        ch_pos[0] = keep_pos[0];
        ch_pos[1] = keep_pos[1];
    }
    /* 25. the Measure / Cursor and Save menus as lists (step 2b): the two keys, every row, the
     * sub-lists and Back, the actions that are left for the main loop, the notice in the title line
     * in place of the stock popups, a greyed row that says why */
    {
        const menu_def_t *m = &MEAS_STOCK, *sv = sm_def(SM_SAVE), *rf = sm_def(SM_REFS), *it;   /* (the stock rows: 1.., below Multimeter) */
        uint8_t keep_depth = f_depth_idx;
        int16_t keep_pos[2] = {ch_pos[0], ch_pos[1]};
        memset(&S, 0, sizeof S);
        f_ms = 900000;
        decode_menu_enter(0);
        f_set_style = 0;
        ch_unit[0] = ch_unit[1] = 0;
        f_tb_idx = 19;
        f_meas_panel_v = 0;
        memset(f_meas_items, 0, sizeof f_meas_items);
        f_meas_src = 0;
        f_cur_type = 3;
        f_cur_mode = 2;
        f_cur_ch = f_cur_sel = 0;

        /* 25a. the two keys open their lists: the stock key press has happened whole, the stock bar
         * is hidden again before a frame is drawn */
        menus_reset();
        menu_pass(15, 30);
        CHECK(sm_shown(&S.menu) == SM_MEASURE && n_keys == 1 && last_key == 15 && !list_open(), "Measure: list %d, %u stock calls, last %d",
              sm_shown(&S.menu), n_keys, last_key);
        CHECK(f_menu_cur == 2 && f_menu_visible == 0 && f_focus == 0xEE && !n_bar_frames && n_show == 1 && n_hide == 1,
              "Measure: menu %u visible %u focus %02X, %u frames with the stock bar, %u show %u hide", f_menu_cur, f_menu_visible, f_focus, n_bar_frames, n_show, n_hide);
        CHECK(!strcmp(title_drawn(), "MEASURE") && drawn_is("1/9") && any_drawn("Cursor A") && !note_drawn()[0] && S.menu.sel == 0 && !f_popup_on,
              "Measure list not drawn: title '%s', notice '%s'", title_drawn(), note_drawn());
        S.menu.sel = 3;
        menu_pass(15, 30);                               /* the same key again closes it */
        CHECK(!sm_shown(&S.menu) && !(S.menu.flags & (MENU_OPEN | SM_BITS)) && f_menu_visible == 0 && n_keys == 2 && !title_drawn()[0],
              "Measure again: list %d, flags %02X, visible %u", sm_shown(&S.menu), S.menu.flags, f_menu_visible);
        f_meas_cursor_page = 1;                          /* the stock handler's own rule: the arrows go to the cursors if its Cursor page was last */
        menu_pass(15, 30);
        CHECK(sm_shown(&S.menu) == SM_MEASURE && S.menu.sel == 0 && f_focus == 2, "Measure a third time: list %d, sel %u, focus %u", sm_shown(&S.menu), S.menu.sel, f_focus);
        f_meas_cursor_page = 0;
        S.menu.sel = 5;
        n_show = n_hide = 0;
        menu_pass(10, 30);                               /* Save from the Measure list: that list, the layout never switches */
        CHECK(sm_shown(&S.menu) == SM_SAVE && f_menu_cur == 4 && f_menu_visible == 0 && S.menu.sel == 0 && n_show == 0 && n_hide == 1 &&
              !strcmp(title_drawn(), "SAVE") && drawn_is("1/9") && any_drawn("Decode menu"), "Save from the Measure list: list %d, menu %u, sel %u, title '%s'",
              sm_shown(&S.menu), f_menu_cur, S.menu.sel, title_drawn());
        menu_pass(10, 30);
        CHECK(!sm_shown(&S.menu) && !(S.menu.flags & (MENU_OPEN | SM_BITS)) && f_menu_visible == 0 && !title_drawn()[0], "Save again: list %d", sm_shown(&S.menu));
        menu_pass(10, 30);
        CHECK(sm_shown(&S.menu) == SM_SAVE && S.menu.sel == 0, "Save a third time: list %d", sm_shown(&S.menu));
        menu_pass(17, 30);                               /* to a list of step 2a and back */
        CHECK(sm_shown(&S.menu) == SM_TRIGGER && f_menu_cur == 0, "Trigger from the Save list: list %d", sm_shown(&S.menu));
        menu_pass(15, 30);
        CHECK(sm_shown(&S.menu) == SM_MEASURE && f_menu_cur == 2 && S.menu.sel == 0, "Measure from the Trigger list: list %d", sm_shown(&S.menu));
        n_keys = 0;
        menu_pass(8, 30);                                /* Back closes the list and is not handed on */
        CHECK(!sm_shown(&S.menu) && !(S.menu.flags & (MENU_OPEN | SM_BITS)) && n_keys == 0 && !title_drawn()[0], "Back in the Measure list: list %d, %u stock calls",
              sm_shown(&S.menu), n_keys);
        CHECK(!n_bar_frames && !n_popup_frames && n_list_frames >= 6, "in all: %u frames with the stock bar, %u with a popup under a list, %u with a list",
              n_bar_frames, n_popup_frames, n_list_frames);

        /* 25b. Measure: every label, the values in representative states */
        static const char *const m_lab[] = {"Measurements", "Items CH1", "Items CH2", "Cursor", "Active cursor", "Cursor A", "Cursor B", "Both (delta)"};
        CHECK(m->nrows == 8 && !strcmp(m->title, "MEASURE"), "Measure list: %u rows, title %s", m->nrows, m->title);
        for (unsigned r = 0; r < 8 && r < m->nrows; r++)
            CHECK(!strcmp(m->label(r), m_lab[r]), "Measure row %u is '%s'", r, m->label(r));
        CHECK(!m->label(8)[0] && !lv(m, 8)[0] && !lv(m, 99)[0], "a Measure row past the end has text");
        CHECK(!strcmp(lv(m, 0), "<off>") && !strcmp(lv(m, 1), "0 >") && !strcmp(lv(m, 2), "0 >") && !strcmp(lv(m, 3), "None"), "Measure values: %s | %s | %s | %s",
              lv(m, 0), lv(m, 1), lv(m, 2), lv(m, 3));
        CHECK(!strcmp(lv(m, 4), "~A"), "Active cursor without a cursor reads '%s'", lv(m, 4));
        CHECK(!strcmp(lv(m, 5), "~-"), "Cursor A without a cursor reads '%s'", lv(m, 5));
        CHECK(!strcmp(lv(m, 6), "~-") && !strcmp(lv(m, 7), "~-"), "Cursor B / both without a cursor read '%s' '%s'", lv(m, 6), lv(m, 7));
        f_meas_panel_v = 1;
        CHECK(!strcmp(lv(m, 0), "<on>"), "panel on reads %s", lv(m, 0));
        f_meas_panel_v = 2;                              /* stock shows ON for 1 only */
        CHECK(!strcmp(lv(m, 0), "<off>"), "panel 2 reads %s", lv(m, 0));
        f_meas_panel_v = 1;
        f_xy = 1;                                        /* XY mode: stock refuses the panel and the cursor page */
        CHECK(!strcmp(lv(m, 0), "~<off>") && !strcmp(lv(m, 3), "~None") && !strcmp(lv(m, 4), "~A") && !strcmp(lv(m, 5), "~-"), "XY mode: %s | %s | %s | %s",
              lv(m, 0), lv(m, 3), lv(m, 4), lv(m, 5));
        CHECK(!strcmp(lv(m, 1), "0 >") && !strcmp(lv(m, 2), "0 >"), "XY mode: the item lists read %s %s", lv(m, 1), lv(m, 2));
        f_cur_type = 0;                                  /* ... also with a cursor set */
        f_cur_mode = 0;
        CHECK(!strcmp(lv(m, 3), "~CH1 voltage") && !strcmp(lv(m, 5), "~-") && !strcmp(lv(m, 7), "~-"), "XY mode with a cursor: %s | %s | %s", lv(m, 3), lv(m, 5),
              lv(m, 7));
        f_cur_type = 3;
        f_cur_mode = 2;
        f_xy = 0;
        f_meas_panel_v = 0;
        f_meas_items[0][0] = f_meas_items[0][5] = f_meas_items[1][11] = 1;
        CHECK(!strcmp(lv(m, 1), "2 >") && !strcmp(lv(m, 2), "1 >"), "item counts read %s %s", lv(m, 1), lv(m, 2));
        for (int i = 0; i < 12; i++)
            f_meas_items[0][i] = 1;
        CHECK(!strcmp(lv(m, 1), "12 >"), "12 items read %s", lv(m, 1));
        f_meas_items[0][3] = f_meas_items[0][7] = 0;
        CHECK(!strcmp(lv(m, 1), "10 >"), "10 items read %s", lv(m, 1));
        f_meas_items[0][11] = 0;
        CHECK(!strcmp(lv(m, 1), "9 >"), "9 items read %s", lv(m, 1));
        memset(f_meas_items, 0, sizeof f_meas_items);
        f_cur_type = 0;                                  /* CH1 voltage: the values as the stock text routine makes them, for that channel */
        f_cur_mode = 0;
        f_cur_ch = 0;
        f_cur_volt[0] = 1.2;
        f_cur_volt[1] = -0.4;
        f_cur_volt[2] = 1.6;
        f_cur_time[0] = 1500;
        f_cur_time[1] = -250;
        f_cur_time[2] = 1750;
        CHECK(!strcmp(lv(m, 3), "CH1 voltage") && !strcmp(lv(m, 4), "A") && !strcmp(lv(m, 5), "1.20V") && !strcmp(lv(m, 6), "-0.40V") &&
              !strcmp(lv(m, 7), "1.60V"), "CH1 voltage cursors: %s | %s | %s | %s | %s", lv(m, 3), lv(m, 4), lv(m, 5), lv(m, 6), lv(m, 7));
        f_cur_type = 1;
        f_cur_ch = 1;
        ch_unit[1] = 1;                                  /* a current probe on CH2: the channel of the cursor is handed on */
        CHECK(!strcmp(lv(m, 3), "CH2 voltage") && !strcmp(lv(m, 5), "1.20A") && !strcmp(lv(m, 7), "1.60A"), "CH2 voltage cursors: %s | %s | %s", lv(m, 3),
              lv(m, 5), lv(m, 7));
        ch_unit[1] = 0;
        f_cur_type = 2;
        f_cur_mode = 1;
        CHECK(!strcmp(lv(m, 3), "Time") && !strcmp(lv(m, 5), "1.500us") && !strcmp(lv(m, 6), "-0.250us") && !strcmp(lv(m, 7), "1.750us"),
              "time cursors: %s | %s | %s | %s", lv(m, 3), lv(m, 5), lv(m, 6), lv(m, 7));
        f_cur_sel = 1;
        CHECK(!strcmp(lv(m, 4), "B"), "Active cursor 1 reads %s", lv(m, 4));
        f_cur_sel = 2;
        CHECK(!strcmp(lv(m, 4), "A+B"), "Active cursor 2 reads %s", lv(m, 4));
        f_cur_sel = 9;                                   /* a byte that is no selection: no read past the names */
        CHECK(!strcmp(lv(m, 4), "A"), "Active cursor 9 reads %s", lv(m, 4));
        f_cur_sel = 0;
        f_cur_type = 7;                                  /* a byte that is no type: None */
        CHECK(!strcmp(lv(m, 3), "None") && !strcmp(lv(m, 5), "~-"), "cursor type 7 reads %s, A %s", lv(m, 3), lv(m, 5));
        f_cur_type = 0;                                  /* type and mode that do not fit: nothing to show */
        f_cur_mode = 2;
        CHECK(!strcmp(lv(m, 5), "~-") && !strcmp(lv(m, 4), "~A"), "type 0 with mode 2: A %s", lv(m, 5));
        f_cur_mode = 5;                                  /* a byte that is no mode */
        CHECK(!strcmp(lv(m, 5), "~-") && !strcmp(lv(m, 4), "~A"), "type 0 with mode 5: A %s", lv(m, 5));
        f_cur_mode = 0;
        f_meas_panel_v = 1;
        for (unsigned r = 0; r < 8; r++)
            CHECK(fits_side(m, r), "Measure row %u does not fit: '%s' '%s'", r, m->label(r), lv(m, r));
        f_cur_type = 2;
        f_cur_mode = 1;
        f_cur_sel = 2;
        f_cur_time[1] = -123456;
        CHECK(fits_side(m, 3) && fits_side(m, 4) && fits_side(m, 6), "Measure rows do not fit with time cursors");
        f_meas_panel_v = 0;
        f_cur_sel = 0;

        /* 25c. Measure: what each change does. Left / right on a cursor row = the stock arrow pair
         * of that cursor: right = the stock up arrow (11) for the voltage lines, the stock right
         * arrow (14) for the time lines */
        menus_reset();
        f_cur_type = 3;
        f_cur_mode = 2;
        f_focus = 1;
        m->change(0, 1);
        CHECK(f_meas_panel_v == 1, "panel right: %d", (int)f_meas_panel_v);
        CALLS("panel(1) status() ", "panel on called '%s'", calls);
        m->change(0, -1);
        CHECK(f_meas_panel_v == 0, "panel left: %d", (int)f_meas_panel_v);
        CALLS("panel(0) status() ", "panel off called '%s'", calls);
        f_meas_panel_v = 5;                              /* anything but 1 is off for the stock key: the next press switches on */
        m->change(0, 1);
        CALLS("panel(1) status() ", "panel from 5 called '%s'", calls);
        f_xy = 1;
        m->change(0, 1);
        m->change(3, 1);
        m->change(4, 1);
        m->change(5, 1);
        CHECK(f_meas_panel_v == 1 && f_cur_type == 3 && !f_popup_on && f_focus == 1, "XY mode: a greyed Measure row changed something");
        CALLS("", "XY mode: greyed Measure rows called '%s'", calls);
        f_xy = 0;
        f_meas_panel_v = 0;
        m->change(1, 1);                                 /* the two rows that open a sub-list change nothing themselves */
        m->change(2, -1);
        CALLS("", "the Items rows called '%s'", calls);
        m->change(3, 1);                                 /* None -> CH1 voltage: the three bytes, the stock recompute, the arrows to the cursors */
        CHECK(f_cur_type == 0 && f_cur_mode == 0 && f_cur_ch == 0 && f_focus == 2, "Cursor right from None: type %u mode %u ch %u focus %u", f_cur_type, f_cur_mode,
              f_cur_ch, f_focus);
        CALLS("rows(0) status() focus() ", "Cursor -> CH1 voltage called '%s'", calls);
        m->change(3, 1);
        CHECK(f_cur_type == 1 && f_cur_mode == 0 && f_cur_ch == 1, "Cursor right: type %u mode %u ch %u", f_cur_type, f_cur_mode, f_cur_ch);
        CALLS("rows(0) status() focus() ", "Cursor -> CH2 voltage called '%s'", calls);
        m->change(3, 1);
        CHECK(f_cur_type == 2 && f_cur_mode == 1 && f_cur_ch == 1, "Cursor right: type %u mode %u", f_cur_type, f_cur_mode);
        CALLS("status() focus() ", "Cursor -> Time called '%s'", calls);
        f_focus = 3;
        m->change(3, 1);
        CHECK(f_cur_type == 3 && f_cur_mode == 2 && f_focus == 3, "Cursor right from Time: type %u mode %u focus %u", f_cur_type, f_cur_mode, f_focus);
        CALLS("status() ", "Cursor -> None called '%s'", calls);
        m->change(3, -1);
        CHECK(f_cur_type == 2 && f_cur_mode == 1, "Cursor left from None: type %u", f_cur_type);
        m->change(3, -1);
        m->change(3, -1);
        CHECK(f_cur_type == 0 && f_cur_mode == 0 && f_cur_ch == 0, "Cursor left twice more: type %u ch %u", f_cur_type, f_cur_ch);
        m->change(3, -1);
        CHECK(f_cur_type == 3, "Cursor left from CH1 voltage: type %u", f_cur_type);
        ch_on[1] = 0;                                    /* a channel that is off has no voltage cursor (stock refuses it): not offered */
        m->change(3, 1);
        m->change(3, 1);
        CHECK(f_cur_type == 2 && !f_popup_on, "Cursor with CH2 off: None -> CH1 voltage -> %u", f_cur_type);
        m->change(3, -1);
        CHECK(f_cur_type == 0, "Cursor with CH2 off, left from Time: %u", f_cur_type);
        ch_on[0] = 0;
        m->change(3, 1);
        CHECK(f_cur_type == 2, "Cursor with both channels off, right from CH1 voltage: %u", f_cur_type);
        m->change(3, 1);
        m->change(3, 1);
        CHECK(f_cur_type == 2 && f_cur_mode == 1, "Cursor with both channels off: Time -> None -> %u", f_cur_type);
        m->change(3, -1);
        m->change(3, -1);
        CHECK(f_cur_type == 2, "Cursor with both channels off, left twice from Time: %u", f_cur_type);
        ch_on[0] = ch_on[1] = 1;
        f_cur_type = 7;                                  /* a byte that is no type counts as None */
        m->change(3, 1);
        CHECK(f_cur_type == 0, "Cursor right from a bad byte: %u", f_cur_type);
        f_cur_type = 5;
        m->change(3, 1);
        CHECK(f_cur_type == 0, "Cursor right from another bad byte: %u", f_cur_type);
        f_cur_type = 4;
        m->change(3, -1);
        CHECK(f_cur_type == 2, "Cursor left from a bad byte: %u", f_cur_type);
        f_cur_type = 0;
        f_cur_mode = 0;
        calls[0] = 0;

        f_cur_sel = 0;                                   /* Active cursor: the byte the stock A / B / AB keys write */
        f_focus = 1;
        m->change(4, 1);
        CHECK(f_cur_sel == 1 && f_focus == 2, "Active cursor right: %u, focus %u", f_cur_sel, f_focus);
        CALLS("status() focus() ", "Active cursor called '%s'", calls);
        m->change(4, 1);
        m->change(4, 1);
        CHECK(f_cur_sel == 0, "Active cursor wraps: %u", f_cur_sel);
        m->change(4, -1);
        CHECK(f_cur_sel == 2, "Active cursor left from A: %u", f_cur_sel);
        f_cur_sel = 200;
        m->change(4, 1);
        CHECK(f_cur_sel == 1, "Active cursor from a bad byte: %u", f_cur_sel);
        calls[0] = 0;
        f_cur_row[0] = 50;                               /* CH1 voltage: the rows 5 / 6 / 7 move A / B / both, and make that one the active cursor */
        f_cur_row[1] = 150;
        f_cur_sel = 2;
        f_focus = 1;
        m->change(5, 1);
        CHECK(f_cur_sel == 0 && f_cur_row[0] == 49 && f_cur_row[1] == 150 && f_focus == 2, "Cursor A right: sel %u rows %d %d focus %u", f_cur_sel, (int)f_cur_row[0],
              (int)f_cur_row[1], f_focus);
        CALLS("rows(-1) status() focus() ", "Cursor A right called '%s' (the stock up arrow, code 11)", calls);
        m->change(6, -3);
        CHECK(f_cur_sel == 1 && f_cur_row[0] == 49 && f_cur_row[1] == 153, "Cursor B left by 3: sel %u rows %d %d", f_cur_sel, (int)f_cur_row[0], (int)f_cur_row[1]);
        CALLS("rows(3) status() focus() ", "Cursor B left called '%s'", calls);
        m->change(7, 5);
        CHECK(f_cur_sel == 2 && f_cur_row[0] == 44 && f_cur_row[1] == 148, "both right by 5: sel %u rows %d %d", f_cur_sel, (int)f_cur_row[0], (int)f_cur_row[1]);
        CALLS("rows(-5) status() focus() ", "both right called '%s'", calls);
        CHECK(!strcmp(lv(m, 5), "2.24V") && !strcmp(lv(m, 6), "-1.92V") && !strcmp(lv(m, 7), "4.16V") && !strcmp(lv(m, 4), "A+B"), "after the moves: %s | %s | %s | %s",
              lv(m, 5), lv(m, 6), lv(m, 7), lv(m, 4));
        f_cur_row[0] = 1;                                /* the stock routine holds its own limits */
        m->change(5, 5);
        CHECK(f_cur_row[0] == 1, "Cursor A at the top: %d", (int)f_cur_row[0]);
        calls[0] = 0;
        f_cur_type = 2;                                  /* Time: the same rows move the vertical lines */
        f_cur_mode = 1;
        f_cur_col[0] = 100;
        f_cur_col[1] = 200;
        m->change(5, 1);
        CHECK(f_cur_sel == 0 && f_cur_col[0] == 101 && f_cur_col[1] == 200, "time Cursor A right: sel %u cols %d %d", f_cur_sel, (int)f_cur_col[0], (int)f_cur_col[1]);
        CALLS("cols(1) status() focus() ", "time Cursor A right called '%s' (the stock right arrow, code 14)", calls);
        m->change(6, -1);
        CHECK(f_cur_sel == 1 && f_cur_col[1] == 199, "time Cursor B left: sel %u col %d", f_cur_sel, (int)f_cur_col[1]);
        CALLS("cols(-1) status() focus() ", "time Cursor B left called '%s'", calls);
        m->change(7, -3);
        CHECK(f_cur_sel == 2 && f_cur_col[0] == 98 && f_cur_col[1] == 196, "time both left by 3: cols %d %d", (int)f_cur_col[0], (int)f_cur_col[1]);
        calls[0] = 0;
        f_cur_type = 3;                                  /* None: nothing moves, the active cursor stays */
        f_cur_mode = 2;
        f_cur_sel = 1;
        f_focus = 1;
        m->change(4, 1);
        m->change(5, 1);
        m->change(6, 1);
        m->change(7, -1);
        CHECK(f_cur_sel == 1 && f_cur_col[0] == 98 && f_cur_row[0] == 1 && f_focus == 1, "no cursor: a greyed row changed something");
        CALLS("", "no cursor: greyed rows called '%s'", calls);
        m->change(8, 1);
        m->change(200, -1);
        CALLS("", "a Measure row past the end called '%s'", calls);
        f_cur_sel = 0;

        /* 25d. the item lists: "Items CH1 >" / "Items CH2 >" open a second list, Back returns to
         * the row it came from; the stock rule of at most 10 items in all is kept and shown */
        menus_reset();
        menu_pass(15, 30);
        menu_pass(12, 30);                               /* (Multimeter, Measurements, then Items CH1) */
        menu_pass(12, 30);
        n_keys = 0;
        f_meas_src = 1;
        menu_pass(13, 30);                               /* left on "Items CH1": nothing */
        CHECK(sm_shown(&S.menu) == SM_MEASURE && f_meas_src == 1, "left on Items CH1: list %d", sm_shown(&S.menu));
        menu_pass(14, 30);                               /* right: the list of CH1, the stock "Source" byte says which */
        CHECK(sm_shown(&S.menu) == SM_ITEMS && f_meas_src == 0 && S.menu.sel == 0 && S.menu.top == 0 && n_keys == 0 && f_menu_visible == 0 &&
              !strcmp(title_drawn(), "ITEMS CH1") && drawn_is("1/12") && any_drawn("Frequency"), "Items CH1: list %d, source %u, sel %u, title '%s'",
              sm_shown(&S.menu), f_meas_src, S.menu.sel, title_drawn());
        CALLS("", "opening the item list called '%s'", calls);
        it = sm_def(SM_ITEMS);
        static const char *const i_lab[] = {"Frequency", "Period", "Amplitude", "Minimum", "Maximum", "Peak-peak", "Mean", "RMS", "Rise time", "Fall time",
                                            "+ Pulse width", "- Pulse width"};
        CHECK(it->nrows == 12 && !strcmp(it->title, "ITEMS CH1"), "item list: %u rows, title %s", it->nrows, it->title);
        for (unsigned r = 0; r < 12 && r < it->nrows; r++) {
            CHECK(!strcmp(it->label(r), i_lab[r]), "item row %u is '%s'", r, it->label(r));
            CHECK(!strcmp(lv(it, r), "<off>"), "item row %u reads %s", r, lv(it, r));
        }
        CHECK(!it->label(12)[0] && !lv(it, 12)[0], "an item row past the end has text");
        menu_pass(14, 30);                               /* Frequency on: the stock toggle for the channel of the list */
        CHECK(f_meas_items[0][0] == 1 && !strcmp(lv(it, 0), "<on>") && n_keys == 0, "Frequency on: %d", (int)f_meas_items[0][0]);
        CALLS("item(0) status() ", "Frequency on called '%s'", calls);
        menu_pass(13, 30);                               /* a switch toggles on either arrow */
        CHECK(f_meas_items[0][0] == 0, "Frequency off: %d", (int)f_meas_items[0][0]);
        CALLS("item(0) status() ", "Frequency off called '%s'", calls);
        for (int k = 0; k < 11; k++)
            menu_pass(12, 30);
        menu_pass(14, 30);                               /* the last row: item 11 */
        CHECK(S.menu.sel == 11 && S.menu.top == 4 && f_meas_items[0][11] == 1 && drawn_is("12/12"), "- Pulse width: sel %u top %u item %d", S.menu.sel, S.menu.top,
              (int)f_meas_items[0][11]);
        CALLS("item(11) status() ", "item 11 called '%s'", calls);
        menu_pass(8, 30);                                /* Back: the Measure list again, on the row it came from; not handed to the stock firmware */
        CHECK(sm_shown(&S.menu) == SM_MEASURE && S.menu.sel == MSR(1) && S.menu.top == 0 && n_keys == 0 && !strcmp(title_drawn(), "MEASURE") && drawn_is("3/9") &&
              !strcmp(lv(m, 1), "1 >"), "Back from the item list: list %d, sel %u, title '%s'", sm_shown(&S.menu), S.menu.sel, title_drawn());
        menu_pass(12, 30);
        menu_pass(14, 30);                               /* Items CH2 */
        it = sm_def(SM_ITEMS);
        CHECK(sm_shown(&S.menu) == SM_ITEMS && f_meas_src == 1 && !strcmp(title_drawn(), "ITEMS CH2") && !strcmp(it->title, "ITEMS CH2") && !strcmp(lv(it, 11), "<off>"),
              "Items CH2: list %d, source %u, title '%s'", sm_shown(&S.menu), f_meas_src, title_drawn());
        menu_pass(12, 30);
        menu_pass(14, 30);
        CHECK(f_meas_items[1][1] == 1 && f_meas_items[0][1] == 0, "Period of CH2: %d (CH1 %d)", (int)f_meas_items[1][1], (int)f_meas_items[0][1]);
        CALLS("item(1) status() ", "Period of CH2 called '%s'", calls);
        menu_pass(8, 30);
        CHECK(sm_shown(&S.menu) == SM_MEASURE && S.menu.sel == MSR(2) && !strcmp(lv(m, 2), "1 >"), "Back from Items CH2: list %d, sel %u", sm_shown(&S.menu), S.menu.sel);
        menu_pass(8, 30);                                /* and the second Back closes the Measure list */
        CHECK(!sm_shown(&S.menu) && !(S.menu.flags & (MENU_OPEN | SM_BITS)) && n_keys == 0, "second Back: list %d", sm_shown(&S.menu));
        memset(f_meas_items, 0, sizeof f_meas_items);    /* the limit: 10 on in all (stock: "Limit Reached") */
        for (int i = 0; i < 6; i++)
            f_meas_items[0][i] = 1;
        for (int i = 0; i < 4; i++)
            f_meas_items[1][i + 8] = 1;
        f_meas_src = 0;
        it = sm_def(SM_ITEMS);
        CHECK(!strcmp(lv(it, 0), "<on>") && !strcmp(lv(it, 5), "<on>") && !strcmp(lv(it, 6), "~<off>") && !strcmp(lv(it, 11), "~<off>"),
              "10 items on, CH1: %s %s %s %s", lv(it, 0), lv(it, 5), lv(it, 6), lv(it, 11));
        f_meas_src = 1;
        CHECK(!strcmp(lv(it, 0), "~<off>") && !strcmp(lv(it, 8), "<on>"), "10 items on, CH2: %s %s", lv(it, 0), lv(it, 8));
        calls[0] = 0;
        it->change(0, 1);                                /* greyed: the stock routine is not asked */
        CHECK(f_meas_items[1][0] == 0 && !f_popup_on, "an 11th item: %d", (int)f_meas_items[1][0]);
        CALLS("", "an 11th item called '%s'", calls);
        menu_pass(15, 30);
        menu_pass(12, 30);
        menu_pass(12, 30);
        menu_pass(12, 30);
        menu_pass(14, 30);
        CHECK(sm_shown(&S.menu) == SM_ITEMS && f_meas_src == 1 && !note_drawn()[0], "Items CH2 at the limit: list %d", sm_shown(&S.menu));
        menu_pass(14, 30);                               /* right on a greyed row: nothing changes, the list says why */
        CHECK(f_meas_items[1][0] == 0 && !f_popup_on && !strcmp(note_drawn(), "Limit: 10 items in all") && sm_shown(&S.menu) == SM_ITEMS,
              "the 11th item from the list: %d, notice '%s'", (int)f_meas_items[1][0], note_drawn());
        CALLS("", "the 11th item from the list called '%s'", calls);
        menu_pass(0, 30);                                /* the notice stays until the next key */
        CHECK(!strcmp(note_drawn(), "Limit: 10 items in all"), "the notice went by itself: '%s'", note_drawn());
        menu_pass(12, 30);
        CHECK(!note_drawn()[0] && S.menu.sel == 1 && !strcmp(title_drawn(), "ITEMS CH2"), "after the next key: notice '%s', sel %u", note_drawn(), S.menu.sel);
        for (int k = 0; k < 7; k++)
            menu_pass(12, 30);
        menu_pass(14, 30);                               /* Rise time of CH2 off: room again */
        CHECK(S.menu.sel == 8 && f_meas_items[1][8] == 0 && !strcmp(lv(it, 0), "<off>") && !note_drawn()[0], "one item off: sel %u, row 0 reads %s", S.menu.sel, lv(it, 0));
        CALLS("item(8) status() ", "one item off called '%s'", calls);
        f_meas_items[1][8] = 3;                          /* a value that is neither 0 nor 1: on for the stock toggle, so shown as on, */
        f_meas_items[0][6] = 1;                          /* but not counted by the stock limit, so not counted here either */
        CHECK(!strcmp(lv(it, 7), "~<off>") && !strcmp(lv(it, 8), "<on>") && !strcmp(lv(m, 2), "4 >"), "odd item value: rows read %s %s, count %s", lv(it, 7),
              lv(it, 8), lv(m, 2));
        f_meas_items[0][6] = 0;
        CHECK(!strcmp(lv(it, 7), "<off>"), "nine counted items: row 7 reads %s", lv(it, 7));
        menu_pass(15, 30);                               /* Measure in a sub-list: the same key closes everything */
        CHECK(!sm_shown(&S.menu) && !(S.menu.flags & (MENU_OPEN | SM_BITS)) && f_menu_visible == 0, "Measure in the item list: list %d", sm_shown(&S.menu));
        CHECK(!n_bar_frames && !n_popup_frames, "item lists: %u frames with the stock bar, %u with a popup under a list", n_bar_frames, n_popup_frames);
        memset(f_meas_items, 0, sizeof f_meas_items);
        f_meas_src = 0;

        /* 25e. Save: labels, values, the choices */
        static const char *const s_lab[] = {"Decode menu", "File type", "File name", "Wave source", "Save file", "References", "Setup slot", "Save setup",
                                            "Recall setup"};
        f_file_type = f_image_name = f_wave_src = f_setup_slot = 0;
        f_wave_name = 0;
        CHECK(sv->nrows == 9 && !strcmp(sv->title, "SAVE"), "Save list: %u rows, title %s", sv->nrows, sv->title);
        for (unsigned r = 0; r < 9 && r < sv->nrows; r++)
            CHECK(!strcmp(sv->label(r), s_lab[r]), "Save row %u is '%s'", r, sv->label(r));
        CHECK(!sv->label(9)[0] && !lv(sv, 9)[0], "a Save row past the end has text");
        CHECK(!strcmp(lv(sv, 0), ">") && !strcmp(lv(sv, 1), "Wave") && !strcmp(lv(sv, 2), "wave1.csv") && !strcmp(lv(sv, 3), "CH1") && !strcmp(lv(sv, 4), ">") &&
              !strcmp(lv(sv, 5), ">") && !strcmp(lv(sv, 6), "S1") && !strcmp(lv(sv, 7), ">") && !strcmp(lv(sv, 8), ">"), "Save values: %s | %s | %s | %s | %s",
              lv(sv, 1), lv(sv, 2), lv(sv, 3), lv(sv, 6), lv(sv, 8));
        f_wave_name = 2;
        f_wave_src = 1;
        f_setup_slot = 3;
        f_image_name = 3;
        CHECK(!strcmp(lv(sv, 2), "wave3.csv") && !strcmp(lv(sv, 3), "CH2") && !strcmp(lv(sv, 6), "S4"), "Save values 2: %s | %s | %s", lv(sv, 2), lv(sv, 3), lv(sv, 6));
        f_file_type = 1;                                 /* Image: its own name, no source */
        CHECK(!strcmp(lv(sv, 1), "Image") && !strcmp(lv(sv, 2), "image4.bmp") && !strcmp(lv(sv, 3), "~-") && !strcmp(lv(sv, 4), ">"), "Image values: %s | %s | %s",
              lv(sv, 1), lv(sv, 2), lv(sv, 3));
        for (unsigned r = 0; r < 9; r++)
            CHECK(fits_side(sv, r), "Save row %u does not fit: '%s' '%s'", r, sv->label(r), lv(sv, r));
        f_image_name = 9;                                /* bytes that are no choice: the first one, no read past the names */
        f_wave_name = -1;
        f_setup_slot = 7;
        CHECK(!strcmp(lv(sv, 2), "image1.bmp") && !strcmp(lv(sv, 6), "S1"), "bad bytes: %s | %s", lv(sv, 2), lv(sv, 6));
        f_image_name = 4;                                /* (the first value past the four choices) */
        f_setup_slot = 4;
        CHECK(!strcmp(lv(sv, 2), "image1.bmp") && !strcmp(lv(sv, 6), "S1"), "bytes of 4: %s | %s", lv(sv, 2), lv(sv, 6));
        f_file_type = 0;
        CHECK(!strcmp(lv(sv, 2), "wave1.csv"), "wave name -1 reads %s", lv(sv, 2));
        f_file_type = 2;                                 /* stock: Image is 1, everything else Wave */
        CHECK(!strcmp(lv(sv, 1), "Wave") && !strcmp(lv(sv, 3), "CH2"), "file type 2 reads %s", lv(sv, 1));
        f_file_type = 0;
        f_wave_name = 0;
        f_image_name = 0;
        f_setup_slot = 0;
        menus_reset();
        sv->change(1, 1);
        CHECK(f_file_type == 1, "File type right: %u", f_file_type);
        sv->change(1, 1);
        CHECK(f_file_type == 0, "File type again: %u", f_file_type);
        sv->change(1, -1);
        CHECK(f_file_type == 1, "File type left: %u", f_file_type);
        sv->change(2, 1);                                /* the name of the type that is set, 1..4 both ways round */
        CHECK(f_image_name == 1 && f_wave_name == 0, "image name right: %u (wave %d)", f_image_name, f_wave_name);
        sv->change(2, -1);
        sv->change(2, -1);
        CHECK(f_image_name == 3, "image name left twice: %u", f_image_name);
        sv->change(2, 1);
        CHECK(f_image_name == 0, "image name wraps: %u", f_image_name);
        f_wave_src = 0;
        sv->change(3, 1);                                /* no source for an image */
        CHECK(f_wave_src == 0, "Wave source for an image: %u", f_wave_src);
        f_file_type = 0;
        sv->change(2, -1);
        CHECK(f_wave_name == 3 && f_image_name == 0, "wave name left: %d (image %u)", f_wave_name, f_image_name);
        sv->change(2, 1);
        sv->change(2, 1);
        CHECK(f_wave_name == 1, "wave name right twice: %d", f_wave_name);
        f_wave_name = 100;
        sv->change(2, 1);
        CHECK(f_wave_name == 1, "wave name from a bad byte: %d", f_wave_name);
        f_wave_name = 0;
        sv->change(3, 1);
        CHECK(f_wave_src == 1, "Wave source right: %u", f_wave_src);
        sv->change(3, -1);
        CHECK(f_wave_src == 0, "Wave source left: %u", f_wave_src);
        sv->change(6, 1);
        CHECK(f_setup_slot == 1, "Setup slot right: %u", f_setup_slot);
        sv->change(6, -1);
        sv->change(6, -1);
        CHECK(f_setup_slot == 3, "Setup slot left twice: %u", f_setup_slot);
        sv->change(6, 1);
        CHECK(f_setup_slot == 0, "Setup slot wraps: %u", f_setup_slot);
        sv->change(0, 1);                                /* the action rows do nothing through the plain change routine, */
        sv->change(4, 1);                                /* and nothing at all on the left arrow */
        sv->change(5, 1);
        sv->change(7, 1);
        sv->change(8, 1);
        sv->change(9, 1);
        CALLS("", "Save choices called '%s'", calls);
        CHECK(!(S.menu.sel & SM_ACT), "an action was left by the change routine");

        /* "Decode menu": our Decode bar, as soft key 4 of the stock Save menu opens it */
        menus_reset();
        menu_pass(10, 30);
        n_keys = 0;
        menu_pass(13, 30);
        CHECK(sm_shown(&S.menu) == SM_SAVE, "left on Decode menu: list %d", sm_shown(&S.menu));
        CALLS("", "left on Decode menu called '%s'", calls);
        menu_pass(14, 30);
        CHECK(!sm_shown(&S.menu) && !(S.menu.flags & (MENU_OPEN | SM_BITS)) && f_menu_cur == 6 && f_menu_visible == 1 && bar_shown() && n_keys == 0 &&
              !(S.menu.sel & SM_ACT) && !title_drawn()[0], "Decode menu: list %d, menu %u, visible %u", sm_shown(&S.menu), f_menu_cur, f_menu_visible);
        CALLS("menu_show(6) menu_open(6) ", "Decode menu called '%s'", calls);
        soft_key(3);                                     /* its Settings list opens as before */
        CHECK(list_open() && S.menu.sel == 0, "Settings after the Save list: flags %02X", S.menu.flags);
        menu_pass(10, 30);                               /* and Save from there is the Save list again */
        CHECK(sm_shown(&S.menu) == SM_SAVE && !list_open() && f_menu_cur == 4 && f_menu_visible == 0 && !strcmp(title_drawn(), "SAVE") && !n_bar_frames,
              "Save from the Decode list: list %d, menu %u, visible %u", sm_shown(&S.menu), f_menu_cur, f_menu_visible);
        menu_pass(8, 30);

        /* 25f. the actions of the Save list close the list and are left for the main loop (decode_task
         * on the same pass), where the stock routine runs with the stock popups on the plain screen */
        menus_reset();
        f_file_type = 0;
        f_wave_name = 2;
        f_wave_src = 1;
        menu_pass(10, 30);
        for (int k = 0; k < 4; k++)
            menu_pass(12, 30);
        n_keys = n_frames = n_list_frames = 0;
        f_menu_timer = 10000;
        key_hook(14);                                    /* Save file, a wave */
        CHECK(!(S.menu.flags & (MENU_OPEN | SM_BITS)) && S.menu.sel == (SM_ACT | 1) && n_keys == 0 && !f_popup_on, "Save file: flags %02X, sel %02X, %u stock calls",
              S.menu.flags, S.menu.sel, n_keys);
        CALLS("", "Save file ran in the key task: '%s'", calls);
        display_pass();
        CHECK(!n_list_frames && !title_drawn()[0], "Save file: the list is still drawn");
        decode_task(2);
        CHECK(S.menu.sel == 0 && msg_is(0x25) && n_frames == 4 && !n_list_frames && !n_popup_frames,
              "wave save: sel %02X, popup %u/%02X, %u frames, %u with the list", S.menu.sel, f_popup_on, f_popup, n_frames, n_list_frames);
        CALLS("display(1) wave_save(2,1) ", "wave save called '%s'", calls);     /* (a frame of ours first: "Saving waveform..." on the bottom line) */
        decode_task(2);
        display_pass();
        CALLS("", "wave save ran twice: '%s'", calls);
        CHECK(msg_is(0x25) && f_menu_visible == 0 && f_menu_cur == 4, "after the wave save: popup %u/%02X (it stays for its 3 s)", f_popup_on, f_popup);
        msg_off();
        f_wave_name = 9;                                 /* a name byte out of range is put right before the stock routine reads it */
        menu_pass(10, 30);
        S.menu.sel = 4;
        menu_pass(14, 30);
        CHECK(f_wave_name == 0, "wave save with a bad name byte: %d", f_wave_name);
        CALLS("display(1) wave_save(0,1) ", "wave save with a bad name byte called '%s'", calls);
        msg_off();
        f_file_type = 1;                                 /* an image: the stock sequence - a frame without the menu, the picture, "Image saved" */
        f_image_name = 1;
        menu_pass(10, 30);
        S.menu.sel = 4;
        n_frames = n_list_frames = 0;
        menu_pass(14, 30);
        CHECK(msg_is(10) && n_frames == 3 && !n_list_frames && !sm_shown(&S.menu) && S.menu.sel == 0, "image save: popup %u/%02X, %u frames, %u with the list",
              f_popup_on, f_popup, n_frames, n_list_frames);
        CALLS("display(1) image_save(2) popup(0A,1) display(1) ", "image save called '%s'", calls);
        msg_off();
        f_image_name = 77;
        menu_pass(10, 30);
        S.menu.sel = 4;
        menu_pass(14, 30);
        CALLS("display(1) image_save(1) popup(0A,1) display(1) ", "image save with a bad name byte called '%s'", calls);
        msg_off();
        f_image_name = 0;
        f_file_type = 0;
        f_wave_name = 0;

        memset(f_settings, 0x11, sizeof f_settings);     /* Save setup: the stock routine, its popup */
        f_settings[0] = 0;
        memset(f_setup_there, 0, sizeof f_setup_there);
        f_setup_slot = 1;
        menu_pass(10, 30);
        S.menu.sel = 7;
        key_hook(14);
        CHECK(S.menu.sel == (SM_ACT | 2) && !(S.menu.flags & (MENU_OPEN | SM_BITS)), "Save setup: sel %02X", S.menu.sel);
        CALLS("", "Save setup ran in the key task: '%s'", calls);
        decode_task(2);
        CHECK(f_setup_there[1] && !f_setup_there[0] && msg_is(0x26) && S.menu.sel == 0, "Save setup: file %u, popup %u/%02X", f_setup_there[1], f_popup_on, f_popup);
        CALLS("setup_save() ", "Save setup called '%s'", calls);
        msg_off();
        f_setup_slot = 200;                              /* a slot byte out of range is put right first */
        menu_pass(10, 30);
        S.menu.sel = 7;
        menu_pass(14, 30);
        CHECK(f_setup_slot == 0 && f_setup_there[0], "Save setup with a bad slot byte: slot %u", f_setup_slot);
        calls[0] = 0;
        msg_off();

        /* Recall setup: read and checked here, applied with the stock routines in the stock order.
         * A file that is missing or damaged changes nothing (the stock routine would go on to reset
         * every setting to its default: that path does not exist here) */
        uint8_t now[sizeof f_settings];
        f_setup_slot = 1;
        memset(f_settings, 0x77, sizeof f_settings);
        memcpy(now, f_settings, sizeof now);
        menu_pass(10, 30);
        S.menu.sel = 8;
        key_hook(14);
        CHECK(S.menu.sel == (SM_ACT | 3) && !(S.menu.flags & (MENU_OPEN | SM_BITS)) && !memcmp(now, f_settings, sizeof now), "Recall setup: sel %02X", S.menu.sel);
        CALLS("", "Recall ran in the key task: '%s'", calls);
        n_redraws = 0;
        decode_task(2);
        CHECK(!memcmp(f_settings, f_setup_file[1], 0x1EC) && f_settings[5] == 0x11 && f_settings[0] == 0 && f_settings[0x1EC] == 0x77 && f_settings[0x1EF] == 0x77,
              "Recall: the settings are not the file's (byte 5 = %02X), or bytes after the block changed (%02X)", f_settings[5], f_settings[0x1EC]);
        CHECK(msg_is(0x0D) && f_menu_visible == 0 && S.menu.sel == 0 && n_redraws >= 1, "Recall: popup %u/%02X, visible %u", f_popup_on, f_popup, f_menu_visible);
        CALLS("read(1:/system/S2.bin,492) apply_ch() apply_hori() apply_trig() apply_meas() popup(0D,1) ", "Recall called '%s'", calls);
        msg_off();
        memset(f_settings, 0x77, sizeof f_settings);
        f_read_error = 1;                                /* the drive fails now: what the buffer still holds from before is not a setup */
        menu_pass(10, 30);
        S.menu.sel = 8;
        menu_pass(14, 30);
        CHECK(!memcmp(now, f_settings, sizeof now) && msg_is(0x0C), "Recall with a read error after a good one: popup %u/%02X, settings %s", f_popup_on,
              f_popup, memcmp(now, f_settings, sizeof now) ? "changed" : "kept");
        CALLS("read(1:/system/S2.bin,492) popup(0C,1) ", "Recall with a read error after a good one called '%s'", calls);
        f_read_error = 0;
        msg_off();
        f_setup_slot = 2;                                /* no such file: "No saved setting" */
        menu_pass(10, 30);
        S.menu.sel = 8;
        menu_pass(14, 30);
        CHECK(!memcmp(now, f_settings, sizeof now) && msg_is(0x0F), "Recall without a file: popup %u/%02X", f_popup_on, f_popup);
        CALLS("read(1:/system/S3.bin,492) popup(0F,1) ", "Recall without a file called '%s'", calls);
        msg_off();
        f_setup_slot = 1;                                /* a damaged file: "Recall failed", and nothing else */
        f_setup_file[1][100] ^= 0x40;
        menu_pass(10, 30);
        S.menu.sel = 8;
        menu_pass(14, 30);
        CHECK(!memcmp(now, f_settings, sizeof now) && msg_is(0x0C), "Recall of a damaged file: popup %u/%02X, settings %s", f_popup_on, f_popup,
              memcmp(now, f_settings, sizeof now) ? "changed" : "kept");
        CALLS("read(1:/system/S2.bin,492) popup(0C,1) ", "Recall of a damaged file called '%s'", calls);
        f_setup_file[1][100] ^= 0x40;
        msg_off();
        f_setup_file[1][0x1E9] ^= 1;                     /* ... also when only its checksum word is */
        menu_pass(10, 30);
        S.menu.sel = 8;
        menu_pass(14, 30);
        CHECK(!memcmp(now, f_settings, sizeof now) && msg_is(0x0C), "Recall with a damaged checksum: popup %02X", f_popup);
        f_setup_file[1][0x1E9] ^= 1;
        msg_off();
        f_read_error = 1;                                /* the drive fails */
        menu_pass(10, 30);
        S.menu.sel = 8;
        menu_pass(14, 30);
        CHECK(!memcmp(now, f_settings, sizeof now) && msg_is(0x0C), "Recall with a read error: popup %u/%02X", f_popup_on, f_popup);
        CALLS("read(1:/system/S2.bin,492) popup(0C,1) read(1:/system/S2.bin,492) popup(0C,1) ", "failed recalls called '%s'", calls);
        f_read_error = 0;
        msg_off();
        f_setup_slot = 0;

        /* an action that is left is dropped, not run, when the lists are off by the time the main
         * loop gets to it, after a restart, and in a block that is not ours */
        menu_pass(10, 30);
        S.menu.sel = 8;
        key_hook(14);
        f_set_menus = 1;
        decode_task(2);
        CHECK(S.menu.sel == 0, "an action with the lists off: sel %02X", S.menu.sel);
        f_set_menus = 0;
        decode_task(2);
        CALLS("", "an action ran with Menus = Stock: '%s'", calls);
        menu_pass(10, 30);
        S.menu.sel = 8;
        key_hook(14);
        f_mode = 2;
        decode_task(2);
        f_mode = 0;
        decode_task(2);
        CALLS("", "an action ran in multimeter mode: '%s'", calls);
        menu_pass(10, 30);
        S.menu.sel = 7;
        key_hook(14);
        f_ms -= 5000;                                    /* the tick went backwards: the application restarted */
        decode_task(2);
        decode_task(2);
        CHECK(S.menu.sel == 0, "an action over a restart: sel %02X", S.menu.sel);
        CALLS("", "an action ran after a restart: '%s'", calls);
        f_ms += 5000;
        decode_task(2);
        S.menu.sel = (uint8_t)(SM_ACT | 99);             /* a code that is no action */
        S.menu.top = SM_HELD;
        decode_task(2);
        CHECK(S.menu.sel == 0, "an unknown action: sel %02X", S.menu.sel);
        CALLS("", "an unknown action called '%s'", calls);
        menu_pass(10, 30);                               /* a list that is open has no action, whatever its two row bytes say, */
        S.menu.sel = (uint8_t)(SM_ACT | 3);
        S.menu.top = SM_HELD;
        decode_task(2);
        CALLS("", "an action ran with the list open: '%s'", calls);
        menu_pass(8, 30);                                /* nor has one that was closed by anything but an action row: every other */
        CHECK(!(S.menu.flags & MENU_OPEN) && S.menu.sel == 0 && S.menu.top == 0, "Back with bad row bytes: flags %02X, sel %02X, top %02X", S.menu.flags,
              S.menu.sel, S.menu.top);                   /* way of closing leaves the two bytes 0 */
        CALLS("", "an action ran after Back: '%s'", calls);
        static const int enders[] = {10, 5, 0};          /* the list's own key, another key that ends it, Menu Time */
        for (unsigned i = 0; i < 3; i++) {
            menus_reset();
            menu_pass(10, 30);
            S.menu.sel = (uint8_t)(SM_ACT | 3);
            S.menu.top = SM_HELD;
            if (enders[i])
                menu_pass(enders[i], 30);
            else
                f_menu_timer = 0;
            menu_pass(0, 30);
            CHECK(!(S.menu.flags & MENU_OPEN) && S.menu.sel == 0 && S.menu.top == 0, "ended by %d with bad row bytes: flags %02X, sel %02X, top %02X", enders[i],
                  S.menu.flags, S.menu.sel, S.menu.top);
            CALLS("", "an action ran after the list was ended by %d: '%s'", enders[i], calls);
            f_mode = 0;
        }
        menus_reset();
        S.menu.sel = (uint8_t)(SM_ACT | 3);              /* (the row number alone is not enough: the arrow that left it marks it too) */
        S.menu.top = 0;
        decode_task(2);
        CHECK(S.menu.sel == 0, "a row number without the mark: sel %02X", S.menu.sel);
        CALLS("", "an action ran from the row number alone: '%s'", calls);
        for (int kind = 0; kind < 3; kind++) {
            uint32_t ms_keep = f_ms;
            if (kind == 0) {
                enter_safe();
            } else {
                f_ms = 5000;
                memset(&S, 0xA5, sizeof S);
                if (kind == 2)
                    S.magic = 0xDEC0DE08u;
            }
            S.menu.flags = 0;
            S.menu.sel = (uint8_t)(SM_ACT | 3);
            S.menu.top = SM_HELD;
            decode_task(2);
            f_ms = 60000;                                /* after the window a block that is not ours is replaced, not used */
            decode_task(2);
            decode_task(2);
            CALLS("", "kind %d: an action ran from a block that is not ours: '%s'", kind, calls);
            f_ms = ms_keep;
        }
        memset(&S, 0, sizeof S);
        f_ms = 900000;
        decode_menu_enter(0);
        memset(f_settings, 0, sizeof f_settings);

        /* a held right arrow: one action, and the arrow that closed the list is not handed to the
         * stock firmware while it stays down (it would start adjusting the trace after 0.6 s) */
        menus_reset();
        stock_arrows = 1;
        f_menu_timer = 1000000;
        phys_key = 10;
        pass();
        phys_key = 0;
        pass();
        CHECK(sm_shown(&S.menu) == SM_SAVE, "physical Save key: list %d", sm_shown(&S.menu));
        n_keys = arrow_events = arrow_steps = 0;
        phys_key = 14;                                   /* on "Decode menu" */
        for (int k = 0; k < 70; k++)
            pass();
        CHECK(bar_shown() && n_keys == 0 && arrow_events == 0, "right held 2 s on Decode menu: %u keys reached the stock handler", n_keys);
        CALLS("menu_show(6) menu_open(6) ", "right held on Decode menu called '%s'", calls);
        phys_key = 0;
        pass();
        phys_key = 14;                                   /* a new press is the stock firmware's again */
        pass();
        pass();
        phys_key = 0;
        pass();
        CHECK(n_keys == 2 && last_key == 14 && arrow_steps == 1, "a new right press after it: %u keys, %d steps", n_keys, arrow_steps);
        f_file_type = 0;
        f_wave_src = 0;
        phys_key = 10;
        pass();
        phys_key = 0;
        pass();
        S.menu.sel = 4;
        n_keys = arrow_events = arrow_steps = 0;
        phys_key = 14;                                   /* on "Save file" */
        for (int k = 0; k < 70; k++)
            pass();
        phys_key = 0;
        pass();
        CHECK(n_keys == 0 && arrow_events == 0, "right held 2 s on Save file: %u keys reached the stock handler", n_keys);
        CALLS("display(1) wave_save(0,0) ", "right held on Save file called '%s'", calls);
        phys_key = 12;                                   /* another key first: the next right arrow is a new one whatever the pacing says */
        pass();
        phys_key = 0;
        pass();
        phys_key = 14;
        for (int k = 0; k < 40; k++)
            pass();
        phys_key = 0;
        pass();
        CHECK(n_keys >= 41 && arrow_steps > 3, "arrows after the action: %u keys, %d steps", n_keys, arrow_steps);
        set("KEY 10");                                   /* the remote key of the desktop app: one event, nothing held back afterwards */
        pass();
        pass();
        CHECK(sm_shown(&S.menu) == SM_SAVE, "KEY 10: list %d", sm_shown(&S.menu));
        set("KEY 14");
        pass();
        pass();
        CHECK(bar_shown(), "KEY 14 on Decode menu did not open the Decode bar");
        n_keys = 0;
        set("KEY 14");
        pass();
        pass();
        CHECK(n_keys == 1 && last_key == 14, "KEY 14 after it: %u keys reached the stock handler", n_keys);
        stock_arrows = 0;
        f_key_latch = 0;
        msg_off();
        calls[0] = 0;
        menus_reset();                                   /* the same, key by key: only that very press is kept back */
        f_file_type = 1;
        menu_pass(10, 30);
        S.menu.sel = 4;
        f_key_latch = 14;                                /* the right arrow goes down on "Save file" */
        key_hook(14);
        CHECK(S.menu.top == SM_HELD && S.menu.sel == (SM_ACT | 1) && f_key_first == 1, "Save file, key down: top %02X sel %02X", S.menu.top, S.menu.sel);
        n_keys = 0;
        key_hook(14);                                    /* still down */
        CHECK(n_keys == 0 && S.menu.top == SM_HELD, "the held arrow reached the stock handler (%u), top %02X", n_keys, S.menu.top);
        arrow_up();                                      /* let go, and pressed again before the main loop came by */
        key_hook(14);
        CHECK(n_keys == 1 && last_key == 14 && S.menu.top == 0, "a new press of the arrow: %u stock calls, top %02X", n_keys, S.menu.top);
        S.menu.top = SM_HELD;                            /* any other key ends it too: a right arrow held after that one is the stock firmware's */
        key_hook(12);
        f_key_first = 1;
        key_hook(14);
        CHECK(n_keys == 3 && last_key == 14 && S.menu.top == 0, "the arrow after another key: %u stock calls, top %02X", n_keys, S.menu.top);
        S.menu.top = SM_HELD;                            /* and the main loop drops the mark once the key is up */
        f_key_first = 1;
        S.menu.sel = 0;
        decode_task(2);
        CHECK(S.menu.top == SM_HELD, "the mark went while the key was down: top %02X", S.menu.top);
        arrow_up();
        decode_task(2);
        CHECK(S.menu.top == 0, "the mark stayed after the key was let go: top %02X", S.menu.top);
        f_key_latch = 0;
        f_file_type = 0;
        msg_off();
        calls[0] = 0;

        /* 25g. the reference list */
        static const char *const r_lab[] = {"Source", "Slot", "Save reference", "Show R1", "Show R2", "Show R3", "Show R4"};
        menus_reset();
        memset(f_ref_shown, 0, sizeof f_ref_shown);
        memset(f_ref_valid, 0, sizeof f_ref_valid);
        f_ref_src = 0;
        f_ref_slot = 0;
        menu_pass(10, 30);
        for (int k = 0; k < 5; k++)
            menu_pass(12, 30);
        n_keys = 0;
        menu_pass(14, 30);
        CHECK(sm_shown(&S.menu) == SM_REFS && S.menu.sel == 0 && n_keys == 0 && f_menu_visible == 0 && !strcmp(title_drawn(), "REFERENCES") && drawn_is("1/7"),
              "References: list %d, sel %u, title '%s'", sm_shown(&S.menu), S.menu.sel, title_drawn());
        CALLS("", "opening the reference list called '%s'", calls);
        CHECK(rf->nrows == 7 && !strcmp(rf->title, "REFERENCES"), "reference list: %u rows, title %s", rf->nrows, rf->title);
        for (unsigned r = 0; r < 7 && r < rf->nrows; r++)
            CHECK(!strcmp(rf->label(r), r_lab[r]), "reference row %u is '%s'", r, rf->label(r));
        CHECK(!rf->label(7)[0] && !lv(rf, 7)[0], "a reference row past the end has text");
        CHECK(!strcmp(lv(rf, 0), "CH1") && !strcmp(lv(rf, 1), "R1") && !strcmp(lv(rf, 2), ">") && !strcmp(lv(rf, 3), "~empty") && !strcmp(lv(rf, 6), "~empty"),
              "reference values: %s | %s | %s | %s", lv(rf, 0), lv(rf, 1), lv(rf, 2), lv(rf, 3));
        f_ref_src = 1;
        f_ref_slot = 3;
        f_ref_valid[0] = f_ref_valid[1] = f_ref_valid[3] = 1;
        f_ref_shown[0] = f_ref_shown[2] = f_ref_shown[3] = 1;
        CHECK(!strcmp(lv(rf, 0), "CH2") && !strcmp(lv(rf, 1), "R4") && !strcmp(lv(rf, 3), "<on>") && !strcmp(lv(rf, 4), "<off>") && !strcmp(lv(rf, 5), "~empty") &&
              !strcmp(lv(rf, 6), "<on>"), "reference values 2: %s | %s | %s | %s | %s | %s", lv(rf, 0), lv(rf, 1), lv(rf, 3), lv(rf, 4), lv(rf, 5), lv(rf, 6));
        f_ref_slot = -3;                                 /* bytes that are no choice */
        f_ref_valid[1] = 7;                              /* (stock: loaded is 1) */
        CHECK(!strcmp(lv(rf, 1), "R1") && !strcmp(lv(rf, 4), "~empty"), "bad reference bytes: %s | %s", lv(rf, 1), lv(rf, 4));
        f_ref_slot = 4;
        CHECK(!strcmp(lv(rf, 1), "R1"), "reference slot 4 reads %s", lv(rf, 1));
        f_ref_valid[1] = 1;
        f_ref_slot = 0;
        for (unsigned r = 0; r < 7; r++)
            CHECK(fits_side(rf, r), "reference row %u does not fit: '%s' '%s'", r, rf->label(r), lv(rf, r));
        rf->change(0, 1);
        CHECK(f_ref_src == 0, "Source right: %u", f_ref_src);
        rf->change(0, -1);
        CHECK(f_ref_src == 1, "Source left: %u", f_ref_src);
        CALLS("", "Source called '%s'", calls);
        rf->change(1, 1);                                /* the slot, and the stock firmware's line about it */
        CHECK(f_ref_slot == 1, "Slot right: %d", f_ref_slot);
        CALLS("ref_info(1) ", "Slot called '%s'", calls);
        rf->change(1, -1);
        rf->change(1, -1);
        CHECK(f_ref_slot == 3, "Slot left twice: %d", f_ref_slot);
        CALLS("ref_info(0) ref_info(3) ", "Slot left called '%s'", calls);
        rf->change(1, 1);
        CHECK(f_ref_slot == 0, "Slot wraps: %d", f_ref_slot);
        calls[0] = 0;
        f_ref_slot = 2;
        rf->change(4, 1);                                /* Show R2: its byte, the stock mask, the redraws; the selected slot stays */
        CHECK(f_ref_shown[1] == 1 && f_ref_slot == 2, "Show R2: %u, slot %d", f_ref_shown[1], f_ref_slot);
        CALLS("ref_mask() ref_redraw() ref_info(2) ", "Show R2 called '%s'", calls);
        rf->change(4, -1);
        CHECK(f_ref_shown[1] == 0, "Show R2 again: %u", f_ref_shown[1]);
        CALLS("ref_mask() ref_redraw() ref_info(2) ", "Hide R2 called '%s'", calls);
        rf->change(3, 1);
        CHECK(f_ref_shown[0] == 0, "Show R1 (was on): %u", f_ref_shown[0]);
        rf->change(6, 1);
        CHECK(f_ref_shown[3] == 0, "Show R4 (was on): %u", f_ref_shown[3]);
        calls[0] = 0;
        rf->change(5, 1);                                /* an empty slot has nothing to show */
        CHECK(f_ref_shown[2] == 1, "Show R3, empty: %u", f_ref_shown[2]);
        rf->change(2, 1);                                /* the action row does nothing through the plain change routine */
        rf->change(7, 1);
        CALLS("", "greyed and action rows of the reference list called '%s'", calls);
        CHECK(!(S.menu.sel & SM_ACT), "an action was left by the reference list's change routine");

        f_ref_src = 0;                                   /* Save reference: left for the main loop like the other actions */
        f_ref_slot = 2;
        f_ref_shown[2] = 0;
        S.menu.sel = 2;
        key_hook(14);
        CHECK(S.menu.sel == (SM_ACT | 4) && !(S.menu.flags & (MENU_OPEN | SM_BITS)), "Save reference: sel %02X", S.menu.sel);
        CALLS("", "Save reference ran in the key task: '%s'", calls);
        decode_task(2);
        CHECK(f_ref_valid[2] == 1 && f_ref_shown[2] == 1 && msg_is(0x27) && S.menu.sel == 0, "Save reference: loaded %u shown %u popup %u/%02X",
              (unsigned)f_ref_valid[2], f_ref_shown[2], f_popup_on, f_popup);
        CALLS("ref_save() ref_redraw() ", "Save reference called '%s'", calls);
        msg_off();
        menu_pass(10, 30);                               /* a source that is off: greyed, and the list says why */
        S.menu.sel = 5;
        menu_pass(14, 30);
        ch_on[0] = 0;
        CHECK(!strcmp(lv(rf, 2), "~>"), "Save reference with the source off reads %s", lv(rf, 2));
        S.menu.sel = 2;
        menu_pass(14, 30);
        CHECK(sm_shown(&S.menu) == SM_REFS && !(S.menu.sel & SM_ACT) && !f_popup_on && !strcmp(note_drawn(), "CH1 is off"), "Save reference, source off: list %d, notice '%s'",
              sm_shown(&S.menu), note_drawn());
        CALLS("", "Save reference with the source off called '%s'", calls);
        ch_on[0] = 1;
        f_ref_src = 1;
        ch_on[1] = 0;
        menu_pass(14, 30);
        CHECK(!strcmp(note_drawn(), "CH2 is off"), "Save reference, CH2 off: notice '%s'", note_drawn());
        ch_on[1] = 1;
        f_ref_src = 0;
        n_keys = 0;
        menu_pass(8, 30);                                /* Back: the Save list again, on "References" */
        CHECK(sm_shown(&S.menu) == SM_SAVE && S.menu.sel == 5 && S.menu.top == 0 && n_keys == 0 && !strcmp(title_drawn(), "SAVE") && drawn_is("6/9") && !note_drawn()[0],
              "Back from the reference list: list %d, sel %u, title '%s'", sm_shown(&S.menu), S.menu.sel, title_drawn());
        menu_pass(8, 30);

        /* R4 and our analysis modes. Math, FFT and Mask draw their trace into reference slot R4
         * (analyze.c). While one of them is the Decode mode, R4 is theirs: its row says so and
         * cannot be switched, and no reference is saved into it. When they draw, the stock
         * firmware's R4 counts as not loaded (its file stays), so it never shows our trace as R4. */
        CHECK(!decode_r4_owner(), "R4 has an owner in mode %u", S.proto);
        f_ref_valid[3] = 1;
        f_ref_shown[3] = 1;
        f_ref_slot = 3;
        CHECK(!strcmp(lv(rf, 6), "<on>") && !strcmp(lv(rf, 2), ">"), "R4 without an analysis: %s | %s", lv(rf, 6), lv(rf, 2));
        set("PROTO MEAS");                               /* Meas draws nothing into R4 */
        CHECK(!decode_r4_owner() && !strcmp(lv(rf, 6), "<on>"), "R4 in Meas mode: owner %s, row %s", decode_r4_owner() ? decode_r4_owner() : "none", lv(rf, 6));
        set("PROTO PULSE");                              /* ... and neither does Pulse (step 12) */
        CHECK(!decode_r4_owner() && !strcmp(lv(rf, 6), "<on>"), "R4 in Pulse mode: owner %s, row %s", decode_r4_owner() ? decode_r4_owner() : "none", lv(rf, 6));
        static const char *const owner[] = {"MATH", "FFT", "MASK"};
        for (unsigned k = 0; k < 3; k++) {
            char want[16];
            set(k == 0 ? "PROTO MATH" : k == 1 ? "PROTO FFT" : "PROTO MASK");
            CHECK(decode_r4_owner() && !strcmp(decode_r4_owner(), mode_name(S.proto)), "R4's owner in mode %u", S.proto);
            snprintf(want, sizeof want, "~%s", mode_name(S.proto));
            CHECK(!strcmp(lv(rf, 6), want) && !strcmp(lv(rf, 2), "~>") && fits_side(rf, 6), "R4 in %s: %s | %s", owner[k], lv(rf, 6), lv(rf, 2));
            calls[0] = 0;
            rf->change(6, 1);
            CHECK(f_ref_shown[3] == 1, "Show R4 in %s: %u", owner[k], f_ref_shown[3]);
            CALLS("", "Show R4 in an analysis mode called '%s'", calls);
        }
        f_ref_slot = 0;                                  /* the other slots are the stock firmware's as always */
        CHECK(!strcmp(lv(rf, 2), ">") && !strcmp(lv(rf, 3), "<off>"), "R1 in an analysis mode: %s | %s", lv(rf, 2), lv(rf, 3));
        f_ref_slot = 3;
        menus_reset();
        menu_pass(10, 30);
        S.menu.sel = 5;
        menu_pass(14, 30);
        S.menu.sel = 2;
        menu_pass(14, 30);                               /* Save reference into R4: refused, with the reason */
        CHECK(sm_shown(&S.menu) == SM_REFS && !(S.menu.sel & SM_ACT) && !strcmp(note_drawn(), "R4 is used by Decode"), "Save into R4 in an analysis mode: notice '%s'",
              note_drawn());
        S.menu.sel = 6;
        menu_pass(13, 30);
        CHECK(f_ref_shown[3] == 1 && !strcmp(note_drawn(), "R4 is used by Decode"), "Show R4 in an analysis mode: %u, notice '%s'", f_ref_shown[3], note_drawn());
        CALLS("", "R4 in an analysis mode called '%s'", calls);
        S.menu.flags &= (uint8_t)~(MENU_OPEN | SM_BITS);  /* an action for R4 that is found waiting all the same is not run */
        S.menu.sel = (uint8_t)(SM_ACT | 4);
        S.menu.top = SM_HELD;
        decode_task(2);
        CHECK(S.menu.sel == 0, "a waiting Save into R4: sel %02X", S.menu.sel);
        CALLS("", "a waiting Save into R4 in an analysis mode called '%s'", calls);
        memset(sig[0], 20, sizeof sig[0]);               /* a Math run draws R4: the stock R4 is no longer what the slot holds */
        memset(sig[1], 5, sizeof sig[1]);
        f_ref_valid[0] = 1;
        set("PROTO MATH");
        f_stopped = 1;
        run_decode();
        CHECK(S.status == ST_OK && f_ref_valid[3] == 0 && f_ref_valid[0] == 1 && f_ref_shown[3] == 1, "after a Math run: status %u, R4 loaded %u, R1 loaded %u",
              S.status, (unsigned)f_ref_valid[3], (unsigned)f_ref_valid[0]);
        f_stopped = 0;
        set("PROTO DMX");                                /* back in a decoder: R4 is the stock firmware's again, and empty until it is saved anew */
        CHECK(!decode_r4_owner() && !strcmp(lv(rf, 6), "~empty") && !strcmp(lv(rf, 2), ">"), "R4 after the analysis: %s | %s", lv(rf, 6), lv(rf, 2));
        S.status = ST_NONE;
        memset(f_ref_shown, 0, sizeof f_ref_shown);
        memset(f_ref_valid, 0, sizeof f_ref_valid);
        f_ref_slot = 0;
        calls[0] = 0;

        /* 25h. no stock popup beside or under a list. The channel-off popup of the CH key becomes
         * the list's notice, and the list opens on the row that switches the channel on */
        menus_reset();
        ch_on[0] = 0;
        menu_pass(6, 30);
        CHECK(sm_shown(&S.menu) == SM_CHANNEL && !f_popup_on && !strcmp(note_drawn(), "CH1 off - CH key: CH2") && S.menu.sel == 9 && S.menu.top == 2 &&
              any_drawn("Channel") && !any_drawn("V/div"), "Channel list on a channel that is off: popup %u, notice '%s', sel %u top %u", f_popup_on, note_drawn(),
              S.menu.sel, S.menu.top);
        menu_pass(0, 30);
        CHECK(!strcmp(note_drawn(), "CH1 off - CH key: CH2"), "the notice went by itself: '%s'", note_drawn());
        menu_pass(14, 30);                               /* right: the channel is on */
        CHECK(ch_on[0] == 1 && !note_drawn()[0] && sm_shown(&S.menu) == SM_CHANNEL && S.menu.sel == 9, "Channel on from there: %u, notice '%s'", ch_on[0], note_drawn());
        CALLS("ch_onoff(0,1) ", "Channel on called '%s'", calls);
        ch_on[1] = 0;
        S.menu.sel = 3;
        S.menu.top = 0;
        menu_pass(6, 30);                                /* CH again: the other channel, which is off */
        CHECK(f_sel_ch == 1 && !f_popup_on && !strcmp(note_drawn(), "CH2 off - CH key: CH1") && S.menu.sel == 9 && S.menu.top == 2 && !strcmp(title_drawn(), "CH2"),
              "CH again onto a channel that is off: popup %u, notice '%s', sel %u", f_popup_on, note_drawn(), S.menu.sel);
        menu_pass(11, 30);                               /* any key of the list takes the notice off */
        CHECK(!note_drawn()[0] && S.menu.sel == 8, "after up: notice '%s', sel %u", note_drawn(), S.menu.sel);
        S.menu.sel = 0;
        S.menu.top = 0;
        menu_pass(14, 30);                               /* a row that needs the channel: nothing changes, the reason again */
        CHECK(!strcmp(note_drawn(), "CH2 off - CH key: CH1") && !f_popup_on, "V/div of a channel that is off: notice '%s'", note_drawn());
        CALLS("", "V/div of a channel that is off called '%s'", calls);
        menu_pass(6, 30);                                /* CH again: CH1, which is on - no notice, the selection stays */
        CHECK(f_sel_ch == 0 && !note_drawn()[0] && !f_popup_on && S.menu.sel == 0, "CH again onto a channel that is on: notice '%s', sel %u", note_drawn(), S.menu.sel);
        ch_on[0] = 0;
        menu_pass(17, 30);                               /* the Trigger, Hori, Measure and Save keys: stock raises "channel is off" in place of the */
        CHECK(sm_shown(&S.menu) == SM_TRIGGER && !f_popup_on && !note_drawn()[0] && S.menu.sel == 0, "Trigger with the channel off: popup %u, notice '%s'", f_popup_on, note_drawn());
        menu_pass(7, 30);                                /* arrow legend there: neither belongs to a list */
        CHECK(sm_shown(&S.menu) == SM_HORI && !f_popup_on && !note_drawn()[0], "Hori with the channel off: popup %u, notice '%s'", f_popup_on, note_drawn());
        ch_on[0] = ch_on[1] = 1;
        menu_pass(8, 30);
        CHECK(!n_popup_frames, "channel off: %u frames with a popup under a list", n_popup_frames);

        /* a greyed row says why when left / right is pressed on it, and still calls nothing */
        menus_reset();
        f_stopped = 1;
        menu_pass(17, 30);
        S.menu.sel = 6;
        menu_pass(14, 30);
        CHECK(!strcmp(note_drawn(), "Not while stopped") && !f_popup_on, "Force trigger while stopped: notice '%s'", note_drawn());
        menu_pass(13, 30);
        CHECK(!strcmp(note_drawn(), "Not while stopped"), "Force trigger while stopped, left: notice '%s'", note_drawn());
        menu_pass(7, 30);
        S.menu.sel = 4;
        menu_pass(13, 30);
        CHECK(!strcmp(note_drawn(), "Not while stopped") && f_depth_idx == keep_depth, "Memory depth while stopped: notice '%s'", note_drawn());
        f_stopped = 0;
        menu_pass(12, 30);
        CHECK(!note_drawn()[0], "the notice stayed after down: '%s'", note_drawn());
        f_roll = 1;                                      /* a greyed row without a reason of its own: nothing, no notice */
        f_hpos = 0;
        S.menu.sel = 1;
        menu_pass(14, 30);
        CHECK(!note_drawn()[0] && f_hpos == 0, "Position in roll mode: notice '%s'", note_drawn());
        f_roll = 0;
        f_xy = 1;
        menu_pass(6, 30);
        S.menu.sel = 9;
        S.menu.top = 2;
        menu_pass(14, 30);
        CHECK(!strcmp(note_drawn(), "Not in XY mode") && ch_on[0] == 1, "Channel switch in XY mode: notice '%s'", note_drawn());
        menu_pass(15, 30);
        S.menu.sel = MSR(0);
        menu_pass(14, 30);
        CHECK(!strcmp(note_drawn(), "Not in XY mode") && f_meas_panel_v == 0, "panel in XY mode: notice '%s'", note_drawn());
        S.menu.sel = MSR(3);
        menu_pass(14, 30);
        CHECK(!strcmp(note_drawn(), "Not in XY mode"), "Cursor in XY mode: notice '%s'", note_drawn());
        f_xy = 0;
        S.menu.sel = MSR(5);
        menu_pass(14, 30);                               /* a cursor row without a cursor: greyed, nothing to explain */
        CHECK(!note_drawn()[0], "Cursor A without a cursor: notice '%s'", note_drawn());
        CALLS("", "greyed rows called '%s'", calls);
        CHECK(!n_popup_frames && !f_popup_on, "greyed rows: %u frames with a popup under a list", n_popup_frames);
        arrow_down(14, 200, 10);                         /* a held arrow on a greyed row: nothing either */
        arrow_up();
        CALLS("", "a held arrow on a greyed row called '%s'", calls);
        menu_pass(8, 30);

        /* a popup that a stock routine raises itself is taken off at once and becomes the notice;
         * the value popups and arrow legends are only taken off */
        menus_reset();
        menu_pass(7, 30);
        f_tb_idx = 36;
        menu_pass(14, 30);                               /* Timebase at its end: "Limit Reached" */
        CHECK(!f_popup_on && !strcmp(note_drawn(), "Limit reached") && f_tb_idx == 36 && sm_shown(&S.menu) == SM_HORI, "Timebase at the end: popup %u, notice '%s'",
              f_popup_on, note_drawn());
        CALLS("timebase(1) ", "Timebase at the end called '%s'", calls);
        menu_pass(13, 30);
        CHECK(!note_drawn()[0] && f_tb_idx == 35, "Timebase back: notice '%s', index %u", note_drawn(), f_tb_idx);
        f_tb_idx = 19;
        calls[0] = 0;
        menu_pass(6, 30);
        ch_pos[0] = 33;
        n_keys = 0;
        key_hook(20);                                    /* up + down with a list open: the stock chord runs, its value popup does not stay */
        CHECK(n_keys == 1 && last_key == 20 && ch_pos[0] == 0 && !f_popup_on && sm_shown(&S.menu) == SM_CHANNEL && !SM_NOTE(&S.menu),
              "up + down in the Channel list: %u stock calls, position %d, popup %u, notice %u", n_keys, ch_pos[0], f_popup_on, SM_NOTE(&S.menu));
        CALLS("pos_set(0,0) ", "up + down called '%s'", calls);
        menu_pass(7, 30);
        f_hpos = 12;
        key_hook(19);
        CHECK(f_hpos == 0 && !f_popup_on && sm_shown(&S.menu) == SM_HORI, "left + right in the Horizontal list: position %d", (int)f_hpos);
        calls[0] = 0;
        CHECK(!n_popup_frames, "stock routines: %u frames with a popup under a list", n_popup_frames);

        /* a popup from elsewhere in the stock firmware while a list is open (the screenshot of a
         * held Save key, a command): gone by the end of that main-loop pass */
        menu_pass(10, 30);
        f_popup_set(10);                                 /* FUN_08040780: "Image saved", and a frame at once */
        display_pass();
        CHECK(n_popup_frames == 1, "model: the screenshot's own frame has the popup");
        decode_task(2);
        display_pass();
        CHECK(!f_popup_on && !strcmp(note_drawn(), "Image saved") && sm_shown(&S.menu) == SM_SAVE && n_popup_frames == 1, "popup from elsewhere: popup %u, notice '%s'",
              f_popup_on, note_drawn());
        menu_pass(12, 30);
        f_popup_set(0x0D);                               /* one that has no notice: taken off all the same */
        decode_task(2);
        display_pass();
        CHECK(!f_popup_on && !note_drawn()[0], "a popup without a notice: popup %u, notice '%s'", f_popup_on, note_drawn());
        static const uint8_t pop[] = {0, 0x10, 0x14, 0x15, 0x16, 0x1D, 0x17, 0x18, 0x19, 0x20, 0x21, 0x22, 0x23, 0x24, 0x26};
        static const char *const pop_note[] = {"Limit reached", "Not while stopped", "Not in XY mode", "CH1 is off", "CH2 is off", "Not in XY mode", "", "", "", "",
                                               "", "", "", "", ""};
        for (unsigned k = 0; k < sizeof pop; k++) {
            f_popup_set(pop[k]);
            decode_task(2);
            display_pass();
            CHECK(!f_popup_on && !strcmp(note_drawn(), pop_note[k]), "popup %02X with a list open: popup %u, notice '%s'", pop[k], f_popup_on, note_drawn());
            menu_pass(11, 30);
            menu_pass(12, 30);
        }
        menu_pass(8, 30);
        f_popup_set(0x19);                               /* with no list on screen it goes to the bottom line (section 27) */
        decode_task(2);
        CHECK(!f_popup_on && msg_is(0x19), "a popup without a list: stock %u", f_popup_on);
        msg_off();
        for (unsigned n = 1; n < 8; n++)                 /* every notice fits the title line of the side layout (7 px a character, 162 px) */
            for (unsigned id = 1; id <= SM_REFS; id++)   /* (MULTIMETER has five: meter.c) */
                CHECK((id == SM_METER && n > 5) || (strlen(note_text(id, n, 0)) >= 8 && 7 * strlen(note_text(id, n, 0)) <= 162), "notice %u of list %u: '%s'", n, id, note_text(id, n, 0));

        /* 25i. the keys: F1..F4 do nothing in the two lists and do not wake the stock bars of
         * Measure and Save afterwards; the other keys close or switch as in the lists of step 2a */
        for (int key = 10; key <= 15; key += 5) {
            int id = key == 10 ? SM_SAVE : SM_MEASURE;
            menus_reset();
            menu_pass(key, 30);
            n_keys = 0;
            for (int k = 1; k <= 4; k++)
                menu_pass(k, 30);
            CHECK(n_keys == 0 && !n_soft_wake && !n_soft_dispatch && f_menu_visible == 0 && sm_shown(&S.menu) == id && S.menu.sel == 0 && !n_bar_frames,
                  "key %d list, soft keys: %u stock calls, %u wakes, list %d", key, n_keys, n_soft_wake, sm_shown(&S.menu));
            menu_pass(18, 30);                           /* Run/Stop: stock, the list stays */
            CHECK(n_keys == 1 && last_key == 18 && sm_shown(&S.menu) == id, "key %d list, Run/Stop: %u stock calls, list %d", key, n_keys, sm_shown(&S.menu));
            menu_pass(18, 30);
            menu_pass(8, 30);
            n_keys = 0;
            for (int k = 1; k <= 4; k++)                 /* closed, the menu still current, its bar hidden */
                menu_pass(k, 30);
            CHECK(n_keys == 0 && !n_soft_wake && f_menu_visible == 0 && !n_bar_frames, "key %d list closed: soft keys woke the stock bar (%u calls, %u wakes)", key,
                  n_keys, n_soft_wake);
            menu_pass(8, 30);
            CHECK(n_keys == 1 && last_key == 8, "key %d list closed: Back is the firmware's (%u calls)", key, n_keys);
            for (int k = 11; k <= 14; k++) {             /* and the arrows adjust directly, as stock */
                n_keys = 0;
                menu_pass(k, 30);
                CHECK(n_keys == 1 && last_key == k, "key %d list closed: arrow %d did not reach the stock handler", key, k);
            }
            static const int closers[] = {5, 16};        /* Mode, Auto: stock, and the list goes */
            for (unsigned i = 0; i < 2; i++) {
                menus_reset();
                menu_pass(key, 30);
                n_keys = n_list_frames = 0;
                menu_pass(closers[i], 30);
                CHECK(n_keys == 1 && last_key == closers[i] && !(S.menu.flags & (MENU_OPEN | SM_BITS)) && !n_list_frames, "key %d list, key %d: %u stock calls, flags %02X",
                      key, closers[i], n_keys, S.menu.flags);
                f_mode = 0;
            }
            menus_reset();                               /* Menu Time */
            menu_time_ms = 5000;
            menu_pass(key, 30);
            if (key == 15) {
                menu_pass(12, 30);
                menu_pass(12, 30);
                menu_pass(14, 30);                       /* ... also for a sub-list */
            }
            for (int k = 0; k < 150; k++)
                menu_pass(0, 30);
            CHECK(sm_shown(&S.menu) == (key == 15 ? SM_ITEMS : SM_SAVE), "key %d list, 4.5 s of 5: the list is gone", key);
            for (int k = 0; k < 30; k++)
                menu_pass(0, 30);
            CHECK(!sm_shown(&S.menu) && !(S.menu.flags & (MENU_OPEN | SM_BITS)) && !title_drawn()[0] && f_menu_visible == 0 && !n_bar_frames,
                  "key %d list, Menu Time over: list %d, flags %02X", key, sm_shown(&S.menu), S.menu.flags);
            menu_time_ms = 10000;
        }
        CALLS("", "the keys of the two lists called '%s'", calls);

        /* a held arrow: the cursors repeat with the stock acceleration, everything else steps once */
        menus_reset();
        f_cur_type = 0;
        f_cur_mode = 0;
        f_cur_ch = 0;
        f_cur_sel = 0;
        f_cur_row[0] = 190;
        f_cur_row[1] = 150;
        menu_pass(15, 30);
        S.menu.sel = MSR(5);
        arrow_down(14, 50, 10);                          /* Cursor A, right held 0.5 s */
        CHECK(f_cur_row[0] == 189, "Cursor A held 0.5 s: %d", (int)f_cur_row[0]);
        arrow_down(14, 150, 10);                         /* ... 2 s */
        arrow_up();
        CHECK(f_cur_row[0] < 189 - 20 && strstr(calls, "rows(-3) ") && strstr(calls, "rows(-5) ") && !strstr(calls, "rows(-2)"), "Cursor A held 2 s: %d, calls '%s'",
              (int)f_cur_row[0], calls);
        calls[0] = 0;
        f_cur_row[0] = 190;
        f_cur_row[1] = 150;
        S.menu.sel = MSR(7);                                  /* both cursors: the same */
        arrow_down(14, 200, 10);
        arrow_up();
        CHECK(f_cur_row[0] < 170 && f_cur_row[1] < 130 && strstr(calls, "rows(-5) "), "both cursors held 2 s: %d %d, calls '%s'", (int)f_cur_row[0],
              (int)f_cur_row[1], calls);
        S.menu.sel = MSR(6);                                  /* cursor B too */
        f_cur_row[1] = 150;
        arrow_down(13, 200, 10);
        arrow_up();
        CHECK(f_cur_row[1] > 170, "Cursor B held 2 s: %d", (int)f_cur_row[1]);
        calls[0] = 0;
        S.menu.sel = MSR(3);                                  /* the type: once */
        arrow_down(14, 200, 10);
        arrow_up();
        CHECK(f_cur_type == 1, "Cursor type held 2 s: %u", f_cur_type);
        S.menu.sel = MSR(4);                                  /* the active cursor: once */
        f_cur_sel = 0;
        arrow_down(14, 200, 10);
        arrow_up();
        CHECK(f_cur_sel == 1, "Active cursor held 2 s: %u", f_cur_sel);
        S.menu.sel = MSR(0);                                 /* the panel: once */
        calls[0] = 0;
        arrow_down(13, 200, 10);
        arrow_up();
        CALLS("panel(1) status() ", "panel held 2 s called '%s'", calls);
        S.menu.sel = MSR(1);                                 /* a sub-list: opened once, and its first row is not toggled by the same press */
        arrow_down(14, 200, 10);
        arrow_up();
        CHECK(sm_shown(&S.menu) == SM_ITEMS && f_meas_items[0][0] == 0, "Items CH1 held 2 s: list %d, item %d", sm_shown(&S.menu), (int)f_meas_items[0][0]);
        CALLS("", "Items CH1 held 2 s called '%s'", calls);
        arrow_down(14, 200, 10);                         /* an item: once */
        arrow_up();
        CALLS("item(0) status() ", "an item held 2 s called '%s'", calls);
        f_meas_items[0][0] = 0;
        f_meas_panel_v = 0;
        f_cur_type = 3;
        f_cur_mode = 2;
        f_cur_sel = 0;
        menu_pass(15, 30);
        f_key_latch = 0;

        /* 25j. Menus = Stock: the two keys are the stock firmware's, its bars show and take their keys */
        {
            uint8_t before[sizeof S];
            menus_reset();
            f_set_menus = 1;
            memcpy(before, &S, sizeof S);
            menu_pass(15, 30);
            CHECK(f_menu_visible == 1 && f_menu_cur == 2 && n_keys == 1 && n_show == 1 && n_hide == 0 && n_bar_frames == 1, "Stock, Measure: visible %u, menu %u, %u hide",
                  f_menu_visible, f_menu_cur, n_hide);
            menu_pass(1, 30);
            CHECK(n_keys == 2 && n_soft_dispatch == 1, "Stock: F1 did not reach the stock Measure menu");
            menu_pass(10, 30);
            CHECK(f_menu_visible == 1 && f_menu_cur == 4 && n_hide == 0 && n_keys == 3, "Stock, Save: visible %u, menu %u", f_menu_visible, f_menu_cur);
            menu_pass(4, 30);                            /* (soft key 4 of its first page is still "Decode", through the wrapped handlers) */
            CHECK(n_keys == 4 && n_soft_dispatch == 2, "Stock: F4 did not reach the stock Save menu");
            menu_pass(10, 30);
            CHECK(f_menu_visible == 0 && n_hide == 1, "Stock, Save again: visible %u", f_menu_visible);
            menu_pass(3, 30);
            CHECK(f_menu_visible == 1 && n_soft_wake == 1, "Stock: F3 did not wake the stock Save menu");
            CHECK(!memcmp(before, &S, offsetof(__typeof__(S), seen_ms)) && !(S.menu.flags & (MENU_OPEN | SM_BITS)) && !n_list_frames,
                  "Stock: the state block changed, or a list was drawn (%u frames)", n_list_frames);
            CALLS("", "Stock: a list routine was called: '%s'", calls);
            f_set_menus = 0;
        }
        /* safe mode, a block that is not set up, one of another build: the same, and nothing drawn */
        for (int kind = 0; kind < 3; kind++) {
            uint8_t before[sizeof S];
            uint32_t ms_keep = f_ms;
            menus_reset();
            if (kind)
                f_ms = 5000;
            if (kind == 0) {
                enter_safe();
            } else {
                memset(&S, 0xA5, sizeof S);
                if (kind == 2)
                    S.magic = 0xDEC0DE08u;
                S.menu.flags = (uint8_t)(MENU_OPEN | SM_SAVE << SM_SHIFT | 3 << 5);   /* whatever the block says */
                S.menu.sel = 4;
            }
            memcpy(before, &S, sizeof S);
            for (int key = 10; key <= 15; key += 5) {
                f_menu_cur = (uint8_t)(key == 10 ? 4 : 2);
                f_menu_visible = 0;
                f_menu_timer = 10000;
                n_keys = n_soft_wake = 0;
                key_hook(key);
                CHECK(n_keys == 1 && f_menu_visible == 1, "kind %d: key %d, %u stock calls, visible %u", kind, key, n_keys, f_menu_visible);
                key_hook(key);
                CHECK(n_keys == 2 && f_menu_visible == 0, "kind %d: key %d again, visible %u", kind, key, f_menu_visible);
                key_hook(2);
                CHECK(n_keys == 3 && n_soft_wake == 1 && f_menu_visible == 1, "kind %d: F2 did not wake the stock bar of menu %u", kind, f_menu_cur);
                key_hook(14);
                key_hook(8);
                CHECK(n_keys == 5, "kind %d: arrow and Back, %u stock calls", kind, n_keys);
                f_menu_visible = 0;
                n_list_frames = 0;
                display_pass();
                CHECK(!n_list_frames && !n_draws, "kind %d: something was drawn (%u texts)", kind, n_draws);
                f_popup_set(0x10);                       /* and a stock popup is the stock firmware's */
                decode_task(2);
                CHECK(f_popup_on, "kind %d: a stock popup was taken off", kind);
                msg_off();
            }
            CHECK(!memcmp(before, &S, sizeof S), "kind %d: the state block changed", kind);
            CALLS("", "kind %d: a list routine was called: '%s'", kind, calls);
            f_ms = ms_keep;
        }
        memset(&S, 0, sizeof S);
        f_ms = 900000;
        decode_menu_enter(0);
        /* the multimeter and the generator; the factory states */
        for (int mode = 1; mode <= 2; mode++) {
            menus_reset();
            menu_pass(10, 30);
            CHECK(sm_shown(&S.menu) == SM_SAVE, "Save list not open before mode %d", mode);
            f_mode = (uint8_t)mode;
            CHECK(!sm_shown(&S.menu), "mode %d: the Save list counts as showing", mode);
            n_list_frames = 0;
            display_pass();
            CHECK(!n_list_frames && !n_draws, "mode %d: the list was drawn (%u texts)", mode, n_draws);
            decode_task(2);
            CHECK(!(S.menu.flags & (MENU_OPEN | SM_BITS)), "mode %d: the list stayed open", mode);
            f_mode = 0;
        }
        menus_reset();
        f_factory_keys = 1;
        menu_pass(15, 30);
        menu_pass(10, 30);
        CHECK(n_factory == 2 && !(S.menu.flags & MENU_OPEN) && n_hide == 0, "factory key mode: %u keys to it, flags %02X", n_factory, S.menu.flags);
        f_factory_keys = 0;
        f_factory_menu = 1;
        menu_pass(15, 30);
        CHECK(f_menu_visible == 1 && f_menu_cur == 2 && !(S.menu.flags & MENU_OPEN) && n_hide == 0, "factory menu unlocked, Measure: visible %u", f_menu_visible);
        menu_pass(10, 30);
        CHECK(f_menu_visible == 1 && f_menu_cur == 4 && !(S.menu.flags & MENU_OPEN), "factory menu unlocked, Save: visible %u", f_menu_visible);
        menu_pass(8, 30);
        f_factory_menu = 0;
        CALLS("", "factory states: a list routine was called: '%s'", calls);

        /* 25k. drawing: both layouts, inside the framebuffer; the notice banner; a greyed row that
         * is selected is dim and has no fill */
        menus_reset();
        menu_pass(15, 30);
        f_xy = 1;
        S.menu.sel = MSR(0);                             /* (the second row: Multimeter is the first) */
        menu_pass(14, 30);                               /* the panel row in XY mode: greyed, selected, with its notice */
        for (int full = 0; full < 2; full++) {
            int x0 = full ? 8 : 140, dim = 0;
            f_set_style = (uint8_t)full;
            memset(fb, 0xEE, 38400);
            counters_reset();
            overlay_flush(fb);
            for (unsigned k = 0; k < n_draws && k < 48; k++)
                dim |= !strcmp(drawn[k], "Measurements") && drawn_col[k] == 10;
            CHECK(canaries_ok() && n_flush == 1 && fb_pixel(fb, x0, 100) == 8 && fb_pixel(fb, x0 - 1, 100) == 0xE, "Measure, layout %d: panel edge %d", full,
                  fb_pixel(fb, x0, 100));
            CHECK(!strcmp(note_drawn(), "Not in XY mode") && fb_pixel(fb, x0 + 1, 30) == 5 && fb_pixel(fb, 312, 30) == 5, "Measure, layout %d: notice '%s', banner %d", full,
                  note_drawn(), fb_pixel(fb, x0 + 1, 30));
            CHECK(dim && fb_pixel(fb, x0 + 4, 67) == 2 && fb_pixel(fb, x0 + 2, 67) == 8 && fb_pixel(fb, x0 + 4, 85) == 2, "Measure, layout %d: the greyed selected row: dim %d, fill %d, outline %d",
                  full, dim, fb_pixel(fb, x0 + 4, 67), fb_pixel(fb, x0 + 2, 67));
        }
        f_xy = 0;
        menu_pass(10, 30);
        S.menu.sel = 8;
        S.menu.top = 1;
        for (int full = 0; full < 2; full++) {
            int x0 = full ? 8 : 140;
            f_set_style = (uint8_t)full;
            memset(fb, 0xEE, 38400);
            counters_reset();
            overlay_flush(fb);
            CHECK(canaries_ok() && n_flush == 1 && fb_pixel(fb, x0, 100) == 8 && fb_pixel(fb, x0 - 1, 100) == 0xE && !strcmp(title_drawn(), "SAVE") && drawn_is("9/9") &&
                  any_drawn("Recall setup") && !any_drawn("Decode menu") && !note_drawn()[0], "Save, layout %d: title '%s'", full, title_drawn());
            CHECK(fb_pixel(fb, x0 + 4, 40 + 18 * 7 + 9) == 3, "Save, layout %d: the selected row has no fill", full);
        }
        f_set_style = 0;
        menu_pass(8, 30);
        CHECK(!n_popup_frames, "drawing: %u frames with a popup under a list", n_popup_frames);

        stock_menus = 0;                                 /* leave everything as the sections around expect it */
        menus_reset();
        stock_menus = 0;
        f_stopped = 1;
        f_menu_cur = 6;
        f_menu_visible = 1;
        f_depth_idx = keep_depth;
        ch_pos[0] = keep_pos[0];
        ch_pos[1] = keep_pos[1];
    }
    /* 26. the System key: the stock System menu as a list, with its four dangerous actions in a
     * sub-list behind a guard (step 2c). The keys come through sys_pass, the model of the whole stock
     * key task: tap() is a key of the scope, keyset() and deckey() are the two ways a key is
     * injected over USB. */
#define QUIET(...) CHECK(!f_confirm && !n_keys && !n_update && !(S.menu.sel & SM_ACT) && !calls[0], __VA_ARGS__)
    {
        const menu_def_t *y = sm_def(SM_SYSTEM), *ab = sm_def(SM_ABOUT), *sv = sm_def(SM_SERVICE);
        uint8_t keep_set[3] = {f_set_theme, f_set_style, f_set_menus};
        memset(&S, 0, sizeof S);
        f_ms = 2000000;
        decode_menu_enter(0);
        menus_reset();
        f_set_theme = f_set_style = f_set_menus = 0;
        f_usb_hid = 1;
        f_bright = 5;
        f_backlight = 3;
        f_menutime = 1;
        f_shutdown = 3;
        f_stopped = 0;

        /* 26a. the key opens the list in place of the stock bar; the stock press has happened */
        tap(9);
        CHECK(sm_shown(&S.menu) == SM_SYSTEM && n_keys == 1 && last_key == 9 && f_menu_cur == 5 && f_menu_visible == 0 && !n_sys_bar_frames && f_focus == 0xEE,
              "System: list %d, %u stock calls, menu %u visible %u, %u frames with the stock bar, focus %02X", sm_shown(&S.menu), n_keys, f_menu_cur,
              f_menu_visible, n_sys_bar_frames, f_focus);
        CHECK(!strcmp(title_drawn(), "SYSTEM") && drawn_is("1/13") && any_drawn("Brightness") && any_drawn("Menus") && !any_drawn("Service") && !list_open(),
              "System list not drawn: title '%s'", title_drawn());
        tap(9);                                          /* again: closed, as the stock key hides its bar */
        CHECK(!sm_shown(&S.menu) && !(S.menu.flags & (MENU_OPEN | SM_BITS)) && f_menu_visible == 0 && n_keys == 2 && !title_drawn()[0] && !n_sys_bar_frames,
              "System again: list %d, flags %02X", sm_shown(&S.menu), S.menu.flags);
        keyset(9);                                       /* an injected key opens it too: the list itself does no harm */
        CHECK(sm_shown(&S.menu) == SM_SYSTEM && S.menu.sel == 0, "System by KEYSET: list %d", sm_shown(&S.menu));
        tap(17);                                         /* another menu key: that list */
        CHECK(sm_shown(&S.menu) == SM_TRIGGER && f_menu_cur == 0 && !n_sys_bar_frames && !n_bar_frames, "Trigger from the System list: list %d", sm_shown(&S.menu));
        tap(9);
        CHECK(sm_shown(&S.menu) == SM_SYSTEM && f_menu_cur == 5 && f_menu_visible == 0 && f_focus == 0 && !n_sys_bar_frames,
              "System from the Trigger list: list %d, focus %u", sm_shown(&S.menu), f_focus);
        n_keys = 0;
        for (int k = 1; k <= 4; k++)                     /* F1..F4: nothing, with the list open ... */
            tap(k);
        CHECK(n_keys == 0 && !n_soft_wake && !n_soft_dispatch && sm_shown(&S.menu) == SM_SYSTEM, "soft keys in the System list: %u stock calls, %u wakes", n_keys, n_soft_wake);
        tap(8);                                          /* Back closes it and is not handed on */
        CHECK(!sm_shown(&S.menu) && n_keys == 0 && !(S.menu.flags & (MENU_OPEN | SM_BITS)), "Back: list %d, %u stock calls", sm_shown(&S.menu), n_keys);
        for (int k = 1; k <= 4; k++)                     /* ... and afterwards: the stock System bar is not woken */
            tap(k);
        CHECK(n_keys == 0 && !n_soft_wake && f_menu_visible == 0 && !n_sys_bar_frames, "soft keys after the System list: %u stock calls, %u wakes", n_keys, n_soft_wake);
        static const int closers[] = {5, 16};            /* Mode, Auto: the list goes, the key is the stock firmware's */
        for (unsigned i = 0; i < 2; i++) {
            menus_reset();
            tap(9);
            n_keys = n_list_frames = 0;
            tap(closers[i]);
            CHECK(n_keys == 1 && last_key == closers[i] && !(S.menu.flags & (MENU_OPEN | SM_BITS)), "System list, key %d: %u stock calls, flags %02X", closers[i], n_keys,
                  S.menu.flags);
            f_mode = 0;
        }
        menus_reset();                                   /* Menu Time ends it, also in a sub-list */
        tap(9);
        wait_ms(9000);
        CHECK(sm_shown(&S.menu) == SM_SYSTEM, "9 s of 10: the System list is gone");
        wait_ms(1200);
        CHECK(!sm_shown(&S.menu) && !(S.menu.flags & (MENU_OPEN | SM_BITS)) && !title_drawn()[0] && !n_sys_bar_frames, "Menu Time over: list %d", sm_shown(&S.menu));
        svc_open(0);
        CHECK(sm_shown(&S.menu) == SM_SERVICE, "Service list not open: %d", sm_shown(&S.menu));
        wait_ms(10200);
        CHECK(!sm_shown(&S.menu) && !(S.menu.flags & (MENU_OPEN | SM_BITS)) && S.menu.sel == 0 && S.menu.top == 0, "Menu Time over in the Service list: list %d",
              sm_shown(&S.menu));
        CALLS("", "the keys of the System list called '%s'", calls);

        /* 26b. the rows: every label, the values in every state, and that they fit the side panel */
        static const char *const y_lab[] = {"Brightness", "Backlight", "Menu time", "Shutdown time", "USB", "Menu style", "Theme", "Menus", "About", "Service",
                                            "Meter screen"};
        static const char *const y_def[] = {"60%", "Unlimited", "10s", "Unlimited", "HID: commands", "Side", "Stock", "List", ">", ">", "Stock"};
        CHECK(y->nrows == 13 && !strcmp(y->title, "SYSTEM") && ab->nrows == 7 && !strcmp(ab->title, "ABOUT") && sv->nrows == 4 && !strcmp(sv->title, "SERVICE"),
              "list sizes %u %u %u", y->nrows, ab->nrows, sv->nrows);
        for (unsigned r = 0; r < 11 && r < y->nrows; r++)    /* (these sections run with Meter screen = Stock: section 28 has the row) */
            CHECK(!strcmp(y->label(r), y_lab[r]) && !strcmp(lv(y, r), y_def[r]) && fits_side(y, r), "System row %u is '%s' = '%s'", r, y->label(r), lv(y, r));
        CHECK(!y->label(13)[0] && !lv(y, 13)[0], "a row past the end of the System list: '%s' '%s'", y->label(13), lv(y, 13));   /* (row 11, "Screen memory": section 29) */
        static const char *const pct[] = {"10%", "20%", "30%", "40%", "50%", "60%", "70%", "80%", "90%", "100%"};
        static const char *const bl[] = {"30s", "60s", "120s", "Unlimited"}, *const mt[] = {"5s", "10s", "20s", "30s", "60s"};
        static const char *const sd[] = {"10 min", "30 min", "60 min", "Unlimited"};
        for (unsigned v = 0; v < 10; v++) {
            f_bright = (uint8_t)v;
            f_backlight = f_shutdown = (uint8_t)(v % 4);
            f_menutime = (uint8_t)(v % 5);
            CHECK(!strcmp(lv(y, 0), pct[v]) && !strcmp(lv(y, 1), bl[v % 4]) && !strcmp(lv(y, 2), mt[v % 5]) && !strcmp(lv(y, 3), sd[v % 4]),
                  "values at %u: '%s' ...", v, lv(y, 0));
            for (unsigned r = 0; r < 4; r++)
                CHECK(fits_side(y, r), "System row %u does not fit with '%s'", r, lv(y, r));
        }
        f_bright = f_backlight = f_menutime = f_shutdown = 200;      /* bytes that are no setting: the row reads a choice all the same */
        CHECK(!strcmp(lv(y, 0), "100%") && !strcmp(lv(y, 1), "30s") && !strcmp(lv(y, 2), "5s") && !strcmp(lv(y, 3), "10 min"), "bad bytes read '%s' '%s' '%s' '%s'",
              lv(y, 0), lv(y, 1), lv(y, 2), lv(y, 3));
        f_usb_hid = 0;                                   /* the drive: the row says what that costs */
        CHECK(!strcmp(lv(y, 4), "MSC: no commands") && fits_side(y, 4), "USB as a drive reads '%s'", lv(y, 4));
        f_usb_hid = 7;
        CHECK(!strcmp(lv(y, 4), "MSC: no commands"), "USB byte 7 reads '%s' (stock: anything but 1 is the drive)", lv(y, 4));
        f_usb_hid = 1;
        f_set_style = 1;
        f_set_menus = 1;
        CHECK(!strcmp(lv(y, 5), "Full") && !strcmp(lv(y, 7), "Stock"), "style / menus read '%s' / '%s'", lv(y, 5), lv(y, 7));
        f_set_style = f_set_menus = 0;
        for (unsigned t = 0; t < THEME_COUNT; t++) {     /* (8..15: own slots, bit 5 of the byte; empty here, "Own n") */
            f_set_theme = 0;
            theme_set(t);
            CHECK(!strcmp(lv(y, 6), theme_name(t)) && fits_side(y, 6), "theme %u reads '%s'", t, lv(y, 6));
        }
        f_set_theme = 0x80;
        CHECK(!strcmp(lv(y, 6), "Stock"), "a theme byte that is none reads '%s'", lv(y, 6));
        f_set_theme = 0;

        /* 26c. the changes: the byte, then the stock routine, within the stock limits */
        f_bright = 5;
        f_backlight = 3;
        f_menutime = 1;
        f_shutdown = 3;
        calls[0] = 0;
        y->change(0, 1);
        CHECK(f_bright == 6, "Brightness right: %u", f_bright);
        y->change(0, -1);
        y->change(0, -1);
        CHECK(f_bright == 4, "Brightness left twice: %u", f_bright);
        CALLS("bright(70) bright(60) bright(50) ", "Brightness called '%s'", calls);
        f_bright = 9;                                    /* it stops at both ends (the stock key wraps from 100 % to 10 %) */
        y->change(0, 1);
        CHECK(f_bright == 9, "Brightness past 100 %%: %u", f_bright);
        f_bright = 0;
        y->change(0, -1);
        CHECK(f_bright == 0, "Brightness below 10 %%: %u", f_bright);
        CALLS("", "Brightness at its ends called '%s'", calls);
        f_bright = 77;
        y->change(0, -1);
        CHECK(f_bright == 8, "Brightness from a bad byte: %u", f_bright);
        CALLS("bright(90) ", "Brightness from a bad byte called '%s'", calls);
        f_bright = 5;
        y->change(1, 1);                                 /* the three times: all choices, both ways round */
        CHECK(f_backlight == 0, "Backlight time right from Unlimited: %u", f_backlight);
        y->change(1, -1);
        y->change(1, -1);
        CHECK(f_backlight == 2, "Backlight time left twice: %u", f_backlight);
        CALLS("backlight_load(0) backlight_load(3) backlight_load(2) ", "Backlight time called '%s'", calls);
        f_backlight = 9;
        y->change(1, 1);
        CHECK(f_backlight == 1, "Backlight time from a bad byte: %u", f_backlight);
        f_backlight = 3;
        calls[0] = 0;
        y->change(2, 1);
        CHECK(f_menutime == 2 && f_menu_timer == 20000, "Menu time right: %u, countdown %u", f_menutime, (unsigned)f_menu_timer);
        f_menutime = 4;
        y->change(2, 1);
        CHECK(f_menutime == 0 && f_menu_timer == 5000, "Menu time wraps: %u", f_menutime);
        y->change(2, -1);
        CHECK(f_menutime == 4, "Menu time left from 5 s: %u", f_menutime);
        CALLS("menutime_load(2) menutime_load(0) menutime_load(4) ", "Menu time called '%s'", calls);
        f_menutime = 200;
        y->change(2, -1);
        CHECK(f_menutime == 4, "Menu time from a bad byte: %u", f_menutime);
        f_menutime = 1;
        calls[0] = 0;
        y->change(3, 1);
        CHECK(f_shutdown == 0, "Shutdown time right from Unlimited: %u", f_shutdown);
        y->change(3, -1);
        CHECK(f_shutdown == 3, "Shutdown time left: %u", f_shutdown);
        CALLS("shutdown_load(0) shutdown_load(3) ", "Shutdown time called '%s'", calls);
        f_shutdown = 0x55;
        y->change(3, 1);
        CHECK(f_shutdown == 1, "Shutdown time from a bad byte: %u", f_shutdown);
        f_shutdown = 3;
        calls[0] = 0;
        y->change(5, 1);                                 /* our own three: the bytes the Decode list has too */
        CHECK(f_set_style == 1 && !strcmp(row_value(9), "Full"), "Menu style right: %u, the Decode list reads %s", f_set_style, row_value(9));
        y->change(5, -1);
        CHECK(f_set_style == 0, "Menu style left: %u", f_set_style);
        n_pal = 0;
        y->change(6, 1);
        CHECK(f_set_theme == 1 && !n_pal, "Theme right: %u, %u palette writes", f_set_theme, n_pal);
        y->change(6, -1);
        CHECK(f_set_theme == 0 && n_pal == 13, "Theme back to Stock: %u, %u palette writes (the stock colours, once)", f_set_theme, n_pal);
        y->change(6, -1);
        CHECK(f_set_theme == THEME_BUILTIN - 1, "Theme left from Stock (no own themes): %u", f_set_theme);
        y->change(6, 1);
        CHECK(f_set_theme == 0, "Theme wraps: %u", f_set_theme);
        y->change(8, 1);                                 /* the two rows that lead on do nothing through the plain change routine */
        y->change(9, 1);
        y->change(8, -1);
        y->change(9, -1);
        CALLS("", "our own rows called '%s'", calls);
        CHECK(sm_shown(&S.menu) == 0, "a list opened by the change routine");
        menus_reset();                                   /* Menus = Stock from here: the System list stays, with its way back on screen */
        tap(9);
        for (int k = 0; k < 7; k++)
            tap(12);
        tap(14);
        CHECK(f_set_menus == 1 && sm_shown(&S.menu) == SM_SYSTEM && !strcmp(title_drawn(), "SYSTEM") && !n_sys_bar_frames, "Menus -> Stock: byte %u, list %d", f_set_menus,
              sm_shown(&S.menu));
        tap(14);
        CHECK(f_set_menus == 0 && sm_shown(&S.menu) == SM_SYSTEM, "Menus -> List again: byte %u, list %d", f_set_menus, sm_shown(&S.menu));
        f_set_menus = 0;
        menus_reset();

        /* USB: the drive takes the command link away, so only a key of the scope may choose it; an
         * injected key gets the notice. Back to the command device goes either way. */
        tap(9);
        for (int k = 0; k < 4; k++)
            tap(12);
        n_keys = 0;
        keyset(14);
        CHECK(f_usb_hid == 1 && !strcmp(note_drawn(), "Front-panel keys only") && sm_shown(&S.menu) == SM_SYSTEM, "USB by KEYSET: byte %u, notice '%s'", f_usb_hid, note_drawn());
        deckey(13);
        CHECK(f_usb_hid == 1 && !strcmp(note_drawn(), "Front-panel keys only"), "USB by :DECode KEY: byte %u, notice '%s'", f_usb_hid, note_drawn());
        f_key_latch = 14;                                /* (the scan's latch still holds the arrow of an earlier press) */
        keyset(14);
        CHECK(f_usb_hid == 1, "USB by KEYSET with the arrow latched: byte %u", f_usb_hid);
        CALLS("", "an injected key on USB called '%s'", calls);
        tap(12);
        tap(11);
        CHECK(!note_drawn()[0], "the notice stayed: '%s'", note_drawn());
        tap(14);
        CHECK(f_usb_hid == 0 && !note_drawn()[0] && any_drawn("MSC: no commands"), "USB by the right arrow: byte %u, notice '%s'", f_usb_hid, note_drawn());
        CALLS("usb_apply() ", "USB right called '%s'", calls);
        keyset(14);                                      /* (over the serial link, say) */
        CHECK(f_usb_hid == 1, "USB back to HID by KEYSET: byte %u", f_usb_hid);
        CALLS("usb_apply() ", "USB back called '%s'", calls);
        tap(13);
        CHECK(f_usb_hid == 0, "USB by the left arrow: byte %u", f_usb_hid);
        f_usb_hid = 1;
        calls[0] = 0;
        CHECK(n_keys == 0, "the USB row: %u keys reached the stock handler", n_keys);
        phys_key = 14;                                   /* a held arrow: once */
        f_usb_hid = 1;
        wait_ms(3000);
        phys_key = 0;
        wait_ms(60);
        CHECK(f_usb_hid == 0, "USB with the arrow held 3 s: byte %u", f_usb_hid);
        CALLS("usb_apply() ", "USB held called '%s'", calls);
        f_usb_hid = 1;
        phys_key = 14;                                   /* Brightness too: a press is one step however long */
        S.menu.sel = 0;
        wait_ms(3000);
        phys_key = 0;
        wait_ms(60);
        CHECK(f_bright == 6, "Brightness with the arrow held 3 s: %u", f_bright);
        f_bright = 5;
        calls[0] = 0;

        /* 26d. About: the stock four lines, our build, the language, the time since switching on */
        for (int k = 0; k < 8; k++)
            tap(12);
        keyset(13);                                      /* (left does not open it) */
        CHECK(sm_shown(&S.menu) == SM_SYSTEM, "left on About: list %d", sm_shown(&S.menu));
        keyset(14);
        CHECK(sm_shown(&S.menu) == SM_ABOUT && !strcmp(title_drawn(), "ABOUT") && drawn_is("1/7") && S.menu.sel == 0 && S.menu.top == 0 && !n_sys_bar_frames,
              "About: list %d, title '%s'", sm_shown(&S.menu), title_drawn());
        static const char *const ab_lab[] = {"Model", "SN", "Ver", "Checksum", "Build", "Language", "Turned on"};
        uint32_t ms_now = f_ms;
        f_ms = 27u * 3600000u + 5u * 60000u + 59999u;
        static const char *const ab_val[] = {"HDS2202S", "2202S2231234", "V2.5.1", "0a2b3c4d", STR(BUILD_ID), "English", "27h:05m"};
        for (unsigned r = 0; r < 7 && r < ab->nrows; r++)
            CHECK(!strcmp(ab->label(r), ab_lab[r]) && !strcmp(lv(ab, r), ab_val[r]) && fits_side(ab, r), "About row %u is '%s' = '%s'", r, ab->label(r), lv(ab, r));
        CHECK(strstr(report(), " build=" STR(BUILD_ID) "\n"), "the build in the report is not the one in About");
        f_ms = 123u * 3600000u + 4u * 60000u;
        CHECK(!strcmp(lv(ab, 6), "123h:04m"), "Turned on after 123 h: '%s'", lv(ab, 6));
        f_ms = 59999;
        CHECK(!strcmp(lv(ab, 6), "00h:00m"), "Turned on in the first minute: '%s'", lv(ab, 6));
        f_about_sum = 0xFEDCBA98u;
        CHECK(!strcmp(lv(ab, 3), "fedcba98"), "Checksum: '%s'", lv(ab, 3));
        f_about_sum = 7;
        CHECK(!strcmp(lv(ab, 3), "00000007"), "Checksum 7: '%s'", lv(ab, 3));
        memset(f_about_flags, 1, 3);                     /* the three factory flags, as the stock About reads them */
        CHECK(!lv(ab, 0)[0] && !strcmp(lv(ab, 2), "V9.9.9") && !strcmp(lv(ab, 3), "sum-text"), "About with the factory flags: '%s' '%s' '%s'", lv(ab, 0), lv(ab, 2), lv(ab, 3));
        memset(f_about_flags, 0, 3);
        memset(f_about_sn, 'N', sizeof f_about_sn);      /* a string without its end: cut, inside the buffer */
        memset(f_about_model, 'M', sizeof f_about_model);
        CHECK(strlen(lv(ab, 1)) == MENU_VALUE_MAX - 1 && strlen(lv(ab, 0)) == MENU_VALUE_MAX - 1, "an endless SN is %u characters", (unsigned)strlen(lv(ab, 1)));
        snprintf(f_about_sn, sizeof f_about_sn, "2202S2231234");
        snprintf(f_about_model, sizeof f_about_model, "HDS2202S");
        f_about_sum = 0x0A2B3C4D;
        f_ms = ms_now;
        for (unsigned r = 0; r < 7; r++) {               /* nothing to change: left and right do nothing */
            S.menu.sel = (uint8_t)r;
            keyset(14);
            tap(13);
        }
        CHECK(sm_shown(&S.menu) == SM_ABOUT && n_keys == 0 && !note_drawn()[0], "arrows in About: list %d, %u stock calls", sm_shown(&S.menu), n_keys);
        CALLS("", "About called '%s'", calls);
        tap(8);                                          /* Back: the System list again, on the row it came from */
        CHECK(sm_shown(&S.menu) == SM_SYSTEM && S.menu.sel == 8 && S.menu.top == 1 && drawn_is("9/13") && any_drawn("About") && !any_drawn("Service"),
              "Back from About: list %d, sel %u, top %u", sm_shown(&S.menu), S.menu.sel, S.menu.top);
        tap(14);
        tap(9);                                          /* the list's own key closes everything */
        CHECK(!sm_shown(&S.menu) && !(S.menu.flags & (MENU_OPEN | SM_BITS)) && f_menu_visible == 0, "System in About: list %d", sm_shown(&S.menu));

        /* 26e. Service: the four dangerous actions. The list always has the full width, whatever the
         * Menu style, so that each row can say what is lost. */
        svc_open(0);
        static const char *const sv_lab[] = {"Default setting: resets all settings", "Factory reset: drive, calibration lost",
                                             "Auto calibration: replaces calibration", "Upgrade: USB off, installs at restart"};
        static const char *const again[] = {"Press right again to reset all settings", "Press right again to erase everything",
                                            "Press right again to calibrate", "Press right again to arm the upgrade"};
        CHECK(sm_shown(&S.menu) == SM_SERVICE && !strcmp(title_drawn(), "SERVICE") && drawn_is("1/4") && S.menu.sel == 0 && !note_drawn()[0] && !n_sys_bar_frames,
              "Service: list %d, title '%s'", sm_shown(&S.menu), title_drawn());
        CHECK(f_set_style == 0 && fb_pixel(model_fb, 8, 100) == 8 && fb_pixel(model_fb, 140, 100) != 8, "the Service list is not full width: %d", fb_pixel(model_fb, 8, 100));
        for (unsigned r = 0; r < 4 && r < sv->nrows; r++) {
            CHECK(!strcmp(sv->label(r), sv_lab[r]) && !strcmp(lv(sv, r), ">") && 7 * (strlen(sv_lab[r]) + 1) + 8 <= 294 && any_drawn(sv_lab[r]),
                  "Service row %u is '%s' = '%s'", r, sv->label(r), lv(sv, r));
            CHECK(7 * strlen(again[r]) <= 294, "'%s' is too long for the title line", again[r]);
        }
        CHECK(row_repeats(SM_SERVICE, 0) + row_repeats(SM_SERVICE, 3) + row_repeats(SM_SYSTEM, 0) + row_repeats(SM_SYSTEM, 4) == 0, "a row of the System lists repeats");
        n_keys = 0;
        sv->change(0, 1);                                /* the plain change routine does nothing at all */
        sv->change(1, 1);
        sv->change(2, -1);
        sv->change(3, 1);
        QUIET("the change routine of the Service list did something: '%s'", calls);
        /* never by an injected key, on any row, through either way in, whatever came before */
        for (unsigned r = 0; r < 4; r++) {
            S.menu.sel = (uint8_t)r;
            set_note(&S.menu, 0);
            n_keys = n_update = 0;
            for (int rep = 0; rep < 3; rep++) {          /* `:PRACTISE:KEYSET 14`, also twice with the timing of the two steps */
                keyset(14);
                CHECK(!strcmp(note_drawn(), "Front-panel keys only") && sm_shown(&S.menu) == SM_SERVICE, "row %u, KEYSET: notice '%s'", r, note_drawn());
                wait_ms(420);
            }
            QUIET("row %u: KEYSET did something: confirm %02X, %u stock calls, '%s'", r, f_confirm, n_keys, calls);
            for (int rep = 0; rep < 3; rep++) {          /* `:DECode KEY 14`: it latches the arrow as the scan would */
                f_key_latch = 0;
                deckey(14);
                CHECK(!strcmp(note_drawn(), "Front-panel keys only") && sm_shown(&S.menu) == SM_SERVICE, "row %u, :DECode KEY: notice '%s'", r, note_drawn());
                wait_ms(420);
            }
            QUIET("row %u: :DECode KEY did something: confirm %02X, %u stock calls, '%s'", r, f_confirm, n_keys, calls);
            f_key_latch = 14;                            /* the latch still holds the arrow of an earlier press: KEYSET then looks */
            f_key_first = 0;                             /* like the first step of the key the scan holds (arrow_step) */
            keyset(14);
            wait_ms(420);
            f_key_latch = 14;
            keyset(14);
            CHECK(!strcmp(note_drawn(), "Front-panel keys only"), "row %u, KEYSET over a latched arrow: notice '%s'", r, note_drawn());
            QUIET("row %u: KEYSET over a latched arrow did something: confirm %02X, '%s'", r, f_confirm, calls);
            f_key_latch = 0;
            f_key_raw = key_code[14];                    /* the matrix shows the arrow, the scan has not latched it: not yet a key of the scope */
            f_key_remote = 14;
            sys_model = 1;
            key_hook(14);
            sys_model = 0;
            f_key_remote = 0;
            f_key_raw = 0x3FF;
            CHECK(SM_NOTE(&S.menu) == 3, "row %u, the matrix alone: notice %u", r, SM_NOTE(&S.menu));
            set_note(&S.menu, 0);
            f_key_latch = 14;                            /* the arrow latched from before, another key down on the scope */
            f_key_first = 0;
            f_key_raw = key_code[12];
            f_key_remote = 14;
            sys_model = 1;
            key_hook(14);
            sys_model = 0;
            f_key_remote = 0;
            f_key_raw = 0x3FF;
            f_key_latch = 0;
            arrow_up();
            CHECK(SM_NOTE(&S.menu) == 3, "row %u, another key in the matrix: notice %u", r, SM_NOTE(&S.menu));
            QUIET("row %u: an arrow that only the matrix shows did something: confirm %02X, '%s'", r, f_confirm, calls);
            wait_ms(420);                                /* the notice of an injected key is no first press: the scope's own key */
            CHECK(SM_NOTE(&S.menu) == 3, "row %u: the notice turned into %u", r, SM_NOTE(&S.menu));       /* after it arms, no more */
            tap(14);
            CHECK(SM_NOTE(&S.menu) == 1 && sm_shown(&S.menu) == SM_SERVICE, "row %u, one press after an injected one: notice %u, list %d", r, SM_NOTE(&S.menu),
                  sm_shown(&S.menu));
            QUIET("row %u: one press after an injected one did something: confirm %02X, '%s'", r, f_confirm, calls);
            wait_ms(4500);
            tap(14);                                     /* armed by the scope's own key, then the second step injected: no */
            wait_ms(420);
            CHECK(SM_NOTE(&S.menu) == 2 && !strcmp(note_drawn(), again[r]), "row %u: not armed (%u, '%s')", r, SM_NOTE(&S.menu), note_drawn());
            keyset(14);
            CHECK(!strcmp(note_drawn(), "Front-panel keys only"), "row %u, armed, KEYSET: notice '%s'", r, note_drawn());
            tap(14);
            wait_ms(420);
            deckey(14);
            CHECK(!strcmp(note_drawn(), "Front-panel keys only"), "row %u, armed, :DECode KEY: notice '%s'", r, note_drawn());
            wait_ms(420);
            keyset(14);                                  /* and the notice is no armed row */
            deckey(14);
            QUIET("row %u: an injected second step did something: confirm %02X, %u stock calls, '%s'", r, f_confirm, n_keys, calls);
            CHECK(sm_shown(&S.menu) == SM_SERVICE && S.menu.sel == r, "row %u: the list is gone", r);
        }
        /* a stock message that turns up while the list is open is taken off and is no notice here:
         * above all it does not arm a row (in the other lists "Operation is restricted in stop
         * state" is notice 2) */
        static const uint8_t strays[] = {0x10, 0, 0x14, 0x15, 0x16, 0x1D, 10, 0x25};
        for (unsigned i = 0; i < sizeof strays; i++) {
            S.menu.sel = 1;
            set_note(&S.menu, 0);
            f_popup_set(strays[i]);
            decode_task(2);
            sys_pass(30);
            CHECK(!SM_NOTE(&S.menu) && !f_popup_on && !note_drawn()[0] && sm_shown(&S.menu) == SM_SERVICE, "popup %02X in the Service list: notice %u, stock popup %u",
                  strays[i], SM_NOTE(&S.menu), f_popup_on);
            tap(14);                                     /* one press after it: armed, nothing more */
            CHECK(SM_NOTE(&S.menu) == 1 && sm_shown(&S.menu) == SM_SERVICE, "one press after popup %02X: notice %u, list %d", strays[i], SM_NOTE(&S.menu), sm_shown(&S.menu));
            f_popup_set(strays[i]);                      /* nor does it take an arming back or forward */
            decode_task(2);
            CHECK(SM_NOTE(&S.menu) == 1, "popup %02X on an armed row: notice %u", strays[i], SM_NOTE(&S.menu));
            QUIET("popup %02X in the Service list did something: confirm %02X, '%s'", strays[i], f_confirm, calls);
            wait_ms(4500);
        }
        /* not in one step: the first press arms the row, for a while, and that is all it does */
        S.menu.sel = 0;
        set_note(&S.menu, 0);
        tap(14);
        CHECK(!strcmp(note_drawn(), again[0]) && sm_shown(&S.menu) == SM_SERVICE && fb_pixel(model_fb, 9, 30) == 5, "one press: notice '%s'", note_drawn());
        QUIET("one press did something: confirm %02X, %u stock calls, '%s'", f_confirm, n_keys, calls);
        wait_ms(3600);
        CHECK(!strcmp(note_drawn(), again[0]), "armed for 3.6 s: notice '%s'", note_drawn());
        n_redraws = 0;
        wait_ms(600);
        CHECK(!note_drawn()[0] && !SM_NOTE(&S.menu) && n_redraws >= 1, "after 4 s the row is still armed: '%s'", note_drawn());
        tap(14);                                         /* too late: this is a first press again */
        CHECK(!strcmp(note_drawn(), again[0]), "a press after the time: notice '%s'", note_drawn());
        QUIET("a press after the time did something: confirm %02X, '%s'", f_confirm, calls);
        wait_ms(4500);
        phys_key = 14;                                   /* held for 5 s: one step */
        wait_ms(5000);
        CHECK(!strcmp(note_drawn(), again[0]) && sm_shown(&S.menu) == SM_SERVICE, "held 5 s: notice '%s'", note_drawn());
        phys_key = 0;
        wait_ms(60);
        QUIET("a held arrow did something: confirm %02X, '%s'", f_confirm, calls);
        wait_ms(4500);
        for (int k = 0; k < 6; k++)                      /* pressed again at once, six times (a bouncing contact): no second step */
            tap(14);
        CHECK(!strcmp(note_drawn(), again[0]) && sm_shown(&S.menu) == SM_SERVICE, "six quick presses: notice '%s', list %d", note_drawn(), sm_shown(&S.menu));
        QUIET("quick presses did something: confirm %02X, '%s'", f_confirm, calls);
        wait_ms(4500);
        tap(14);                                         /* let go for a quarter of a second: still too soon */
        wait_ms(180);
        tap(14);
        CHECK(SM_NOTE(&S.menu) == 1 && sm_shown(&S.menu) == SM_SERVICE, "a second press after 0.24 s: notice %u, list %d", SM_NOTE(&S.menu), sm_shown(&S.menu));
        QUIET("a second press after 0.24 s did something: confirm %02X, '%s'", f_confirm, calls);
        wait_ms(4500);
        /* any other key takes the arming back */
        static const int disarm[] = {12, 11, 13, 18, 1, 4};
        for (unsigned i = 0; i < sizeof disarm / sizeof disarm[0]; i++) {
            S.menu.sel = 1;
            tap(14);
            wait_ms(420);
            CHECK(SM_NOTE(&S.menu) == 2, "before key %d: not armed", disarm[i]);
            n_keys = 0;
            tap(disarm[i]);
            CHECK(!SM_NOTE(&S.menu) && !note_drawn()[0] && sm_shown(&S.menu) == SM_SERVICE, "key %d on an armed row: notice %u, list %d", disarm[i], SM_NOTE(&S.menu),
                  sm_shown(&S.menu));
            S.menu.sel = 1;
            n_keys = 0;
            tap(14);                                     /* ... so that the next press is a first one */
            CHECK(!strcmp(note_drawn(), again[1]), "after key %d: notice '%s'", disarm[i], note_drawn());
            QUIET("key %d, then right: confirm %02X, '%s'", disarm[i], f_confirm, calls);
            wait_ms(4500);
        }
        f_stopped = 0;
        S.menu.sel = 2;
        tap(14);
        wait_ms(420);
        tap(8);                                          /* Back on an armed row: the System list, on "Service"; nothing else */
        CHECK(sm_shown(&S.menu) == SM_SYSTEM && S.menu.sel == 9 && S.menu.top == 2 && !note_drawn()[0] && drawn_is("10/13"), "Back from an armed row: list %d, sel %u, top %u",
              sm_shown(&S.menu), S.menu.sel, S.menu.top);
        QUIET("Back from an armed row did something: confirm %02X, '%s'", f_confirm, calls);
        tap(14);
        CHECK(sm_shown(&S.menu) == SM_SERVICE && S.menu.sel == 0 && !note_drawn()[0], "Service again: list %d, notice '%s'", sm_shown(&S.menu), note_drawn());
        tap(14);
        wait_ms(420);
        tap(9);                                          /* the System key on an armed row: everything closes */
        CHECK(!sm_shown(&S.menu) && !(S.menu.flags & (MENU_OPEN | SM_BITS)) && S.menu.sel == 0, "System on an armed row: list %d", sm_shown(&S.menu));
        CHECK(!f_confirm && !n_update && !calls[0] && !n_sys_bar_frames, "System on an armed row did something: '%s'", calls);

        /* the two steps, each a press of the scope's own right arrow: now the list closes and the
         * STOCK confirmation starts, through the stock keys - the System key shows the stock bar on
         * the page the action is on, the action's soft key is pressed once. Nothing has run yet. */
        svc_go(0);
        CHECK(!sm_shown(&S.menu) && !(S.menu.flags & (MENU_OPEN | SM_BITS)) && S.menu.sel == 0, "after the second press: list %d, sel %02X", sm_shown(&S.menu), S.menu.sel);
        CHECK(f_confirm == 0x21 && f_popup_on && f_popup == 4 && f_popup_ms > 9000000 && !P.mode, "Default setting: confirm %02X, popup %u/%02X, countdown %u", f_confirm,
              f_popup_on, f_popup, (unsigned)f_popup_ms);
        CHECK(f_menu_cur == 5 && f_menu_visible == 1 && f_menu_sub[5] == 0 && f_menu_page[5] == 0 && f_menu_last5 == 2 && f_saved_page == 0 && n_sys_bar_frames > 0,
              "Default setting: menu %u visible %u sub %u page %u", f_menu_cur, f_menu_visible, f_menu_sub[5], (unsigned)f_menu_page[5]);
        CALLS("page(0) subpage(0) page(0) ", "the way into the stock confirmation called '%s'", calls);
        CHECK(n_keys == 2 && last_key == 3 && n_soft_dispatch == 1 && !n_update, "the stock keys: %u calls, last %d, %u dispatched", n_keys, last_key, n_soft_dispatch);
        CHECK(n_centre_shown > 0, "the stock confirmation popup is not on screen as the stock firmware draws it");
        wait_ms(900);
        CHECK(f_confirm == 0x21 && f_popup_on && f_menu_visible == 1 && !calls[0], "the confirmation did not wait: confirm %02X", f_confirm);
        /* cancel: Back, as stock; the stock bar then goes again and its first page is back */
        tap(8);
        CHECK(!f_confirm && !f_popup_on && f_menu_visible == 0 && f_menu_page[5] == 0 && !sm_shown(&S.menu), "Back at the confirmation: confirm %02X, popup %u, visible %u",
              f_confirm, f_popup_on, f_menu_visible);
        CALLS("page(0) ", "Back at the confirmation called '%s'", calls);
        tap(3);                                          /* and F3 afterwards is nothing: no stock System bar wakes */
        CHECK(!f_confirm && f_menu_visible == 0 && !n_soft_wake, "F3 after the cancel: confirm %02X, visible %u", f_confirm, f_menu_visible);
        CALLS("", "F3 after the cancel called '%s'", calls);
        svc_go(0);                                       /* an injected Back cancels too */
        calls[0] = 0;
        keyset(8);
        CHECK(!f_confirm && !f_popup_on && f_menu_visible == 0, "KEYSET 8 at the confirmation: confirm %02X", f_confirm);
        calls[0] = 0;
        /* the confirming soft key must be a key of the scope too */
        svc_go(0);
        calls[0] = 0;
        n_keys = n_dropped = 0;
        keyset(3);
        CHECK(f_confirm == 0x21 && f_popup_on && f_popup == 4 && n_keys == 0, "KEYSET 3 at the confirmation: confirm %02X, popup %u, %u stock calls", f_confirm, f_popup_on, n_keys);
        deckey(3);
        deckey(3);
        keyset(3);
        CHECK(f_confirm == 0x21 && f_popup_on && n_keys == 0, ":DECode KEY 3 at the confirmation: confirm %02X, %u stock calls", f_confirm, n_keys);
        keyset(2);                                       /* (any other key is dropped by the stock key task itself) */
        tap(1);
        tap(14);
        tap(9);
        CHECK(f_confirm == 0x21 && n_keys == 0 && n_dropped >= 4 && f_menu_visible == 1, "other keys at the confirmation: %u stock calls, %u dropped", n_keys, n_dropped);
        CALLS("", "injected and other keys at the confirmation called '%s'", calls);
        tap(3);                                          /* the scope's own F3: the stock handler runs the stock routine */
        CHECK(strstr(calls, "defaults() ") == calls && !f_confirm && n_keys == 1 && last_key == 3, "F3 at the confirmation: '%s', confirm %02X, %u stock calls", calls,
              f_confirm, n_keys);
        CHECK(f_menu_visible == 0 && f_popup_on && f_popup == 5 && !P.mode, "after Default setting: visible %u, popup %u/%02X", f_menu_visible, f_popup_on, f_popup);
        msg_off();
        calls[0] = 0;
        /* a confirmation whose stock bar has gone (Menu Time) is cancelled as Back cancels it: the
         * stock firmware would leave it waiting, unseen, for the next F3 */
        svc_go(0);
        calls[0] = 0;
        wait_ms(9000);
        CHECK(f_confirm == 0x21 && f_menu_visible == 1, "9 s into the confirmation: confirm %02X", f_confirm);
        wait_ms(1500);
        CHECK(!f_confirm && !f_popup_on && f_menu_visible == 0, "Menu Time at the confirmation: confirm %02X, popup %u, visible %u", f_confirm, f_popup_on, f_menu_visible);
        n_keys = 0;
        tap(3);
        tap(3);
        CHECK(!f_confirm && n_keys == 0 && f_menu_visible == 0 && !strstr(calls, "defaults"), "F3 after Menu Time: '%s'", calls);
        calls[0] = 0;

        /* Factory reset: page 2/2, soft key F2 */
        svc_go(1);
        CHECK(f_confirm == 0x11 && f_popup_on && f_popup == 6 && !P.mode && f_menu_visible == 1 && f_menu_cur == 5 && f_menu_sub[5] == 0 && f_menu_page[5] == 1 &&
              f_menu_last5 == 1, "Factory reset: confirm %02X, popup %u/%02X, page %u", f_confirm, f_popup_on, f_popup, (unsigned)f_menu_page[5]);
        CALLS("page(0) subpage(0) page(1) ", "the way into the factory confirmation called '%s'", calls);
        CHECK(n_keys == 2 && last_key == 2 && n_soft_dispatch == 1, "the stock keys: %u calls, last %d", n_keys, last_key);
        n_keys = 0;
        keyset(2);
        deckey(2);
        tap(3);                                          /* (the wrong soft key) */
        CHECK(f_confirm == 0x11 && n_keys == 0 && !calls[0], "injected F2 / F3 at the factory confirmation: confirm %02X, '%s'", f_confirm, calls);
        tap(8);
        CHECK(!f_confirm && !f_popup_on && f_menu_visible == 0 && f_menu_page[5] == 0, "Back at the factory confirmation: confirm %02X, page %u", f_confirm,
              (unsigned)f_menu_page[5]);
        CHECK(!strstr(calls, "factory"), "Back at the factory confirmation ran it: '%s'", calls);
        svc_go(1);
        calls[0] = 0;
        tap(2);
        CHECK(strstr(calls, "factory() ") == calls && !f_confirm && f_menu_visible == 0 && f_popup_on && f_popup == 7 && !P.mode && f_menu_page[5] == 0,
              "F2 at the factory confirmation: '%s', confirm %02X", calls, f_confirm);
        msg_off();
        calls[0] = 0;
        /* Auto calibration: page 2/2, soft key F3; "Disconnect all inputs" is the stock popup */
        svc_go(2);
        CHECK(f_confirm == 0x21 && f_popup_on && f_popup == 1 && !P.mode && f_menu_visible == 1 && f_menu_page[5] == 1 && f_menu_last5 == 2,
              "Auto calibration: confirm %02X, popup %u/%02X, page %u", f_confirm, f_popup_on, f_popup, (unsigned)f_menu_page[5]);
        CALLS("page(0) subpage(0) page(1) ", "the way into the calibration confirmation called '%s'", calls);
        CHECK(n_keys == 2 && last_key == 3, "the stock keys: %u calls, last %d", n_keys, last_key);
        keyset(3);
        tap(2);
        CHECK(f_confirm == 0x21 && !calls[0], "injected F3 / the scope's F2 at the calibration confirmation: '%s'", calls);
        tap(8);
        CHECK(!f_confirm && !strstr(calls, "calibrate") && f_menu_visible == 0, "Back at the calibration confirmation: '%s'", calls);
        svc_go(2);
        calls[0] = 0;
        n_centre_shown = 0;
        tap(3);
        CHECK(strstr(calls, "calibrate() ") == calls && !f_confirm && f_menu_visible == 0 && f_popup_on && f_popup == 3 && !P.mode && n_centre_shown > 0,
              "F3 at the calibration confirmation: '%s', popup %u/%02X", calls, f_popup_on, f_popup);
        msg_off();
        calls[0] = 0;
        /* Upgrade: the stock firmware asks no confirmation for it (neither the menu key nor the
         * 3.5 s hold of System does); here the two steps are the confirmation. Then what the hold
         * does, from the main loop, and the stock message. */
        svc_open(3);
        n_keys = n_update = 0;
        tap(14);
        CHECK(!strcmp(note_drawn(), again[3]) && !n_update, "Upgrade, one press: notice '%s', %u arms", note_drawn(), n_update);
        wait_ms(420);
        phys_key = 14;
        sys_pass(30);
        CHECK(n_update == 1 && !sm_shown(&S.menu) && !f_confirm && n_keys == 0 && f_menu_visible == 0 && S.menu.sel == 0, "Upgrade: %u arms, confirm %02X, %u stock calls",
              n_update, f_confirm, n_keys);
        CALLS("popup(1C,1) ", "Upgrade called '%s'", calls);
        n_sys_bar_frames = 0;
        sys_pass(30);
        CHECK(drawn_is("Restart the machine to start the upgrade") && y_of("Restart") == 174 && !f_popup_on && !n_sys_bar_frames, "Upgrade: its message is not on the bottom line");
        wait_ms(3000);                                   /* the arrow still held: one arming, and the stock firmware does not get the arrow */
        phys_key = 0;
        wait_ms(60);
        CHECK(n_update == 1 && n_keys == 0, "Upgrade with the arrow held: %u arms, %u stock calls", n_update, n_keys);
        msg_off();
        f_usb_hid = 1;
        n_update = 0;

        /* an action that is found waiting is dropped unless the System menu is the current one, its
         * bar hidden and no confirmation waiting; and an action of the Save list with Menus = Stock
         * (kind 3: the Service actions run then, section 26f - the System list stays) */
        for (int kind = 0; kind < 4; kind++)
            for (unsigned act = kind == 3 ? 1u : 5u; act <= (kind == 3 ? 4u : 8u); act++) {
                menus_reset();
                f_menu_cur = 5;
                if (kind == 0)
                    f_menu_cur = 4;
                else if (kind == 1)
                    f_menu_visible = 1;
                else if (kind == 2)
                    f_confirm = 0x21;
                else
                    f_set_menus = 1;
                S.menu.sel = (uint8_t)(SM_ACT | act);
                S.menu.top = SM_HELD;
                n_update = 0;
                sys_model = 1;
                decode_task(2);
                decode_task(2);
                sys_model = 0;
                CHECK(n_keys == 0 && !n_update && S.menu.sel == 0 && (kind == 2 || !f_confirm) && !f_popup_on, "kind %d: action %u ran: %u stock calls, %u arms, confirm %02X", kind,
                      act, n_keys, n_update, f_confirm);
                CHECK(!strstr(calls, "subpage") && !strstr(calls, "popup") && (kind < 3 || !calls[0]), "kind %d: action %u called '%s'", kind, act, calls);
                f_confirm = 0;
                f_set_menus = 0;
            }
        n_update = 0;
        menus_reset();

        /* 26f. Menus = Stock: Trigger, CH, Hori, Measure and Save are the stock firmware's, but the
         * System key still opens the System list - its Menus row is the way back (the user,
         * 2026-12-04: "if you change the menu from list to something else you can never go back").
         * The Service list works there as with Menus = List. */
        {
            menus_reset();
            f_set_menus = 1;
            tap(9);
            CHECK(sm_shown(&S.menu) == SM_SYSTEM && f_menu_visible == 0 && f_menu_cur == 5 && !n_sys_bar_frames && n_list_frames,
                  "Menus = Stock, System: list %d, visible %u, %u stock bar frames", sm_shown(&S.menu), f_menu_visible, n_sys_bar_frames);
            tap(17);                                     /* Trigger: the stock bar, no list */
            CHECK(!sm_shown(&S.menu) && !(S.menu.flags & MENU_OPEN) && f_menu_cur == 0 && f_menu_visible == 1 && n_bar_frames,
                  "Menus = Stock, Trigger: list %d, menu %u, visible %u", sm_shown(&S.menu), f_menu_cur, f_menu_visible);
            tap(1);                                      /* its soft keys are the stock firmware's */
            CHECK(n_soft_dispatch == 1, "Menus = Stock, F1 on the Trigger bar: %u stock soft keys", n_soft_dispatch);
            tap(9);
            CHECK(sm_shown(&S.menu) == SM_SYSTEM && f_menu_visible == 0, "Menus = Stock, System from the Trigger bar: list %d, visible %u", sm_shown(&S.menu),
                  f_menu_visible);
            svc_go(0);                                   /* Default setting: the stock confirmation, as with the lists on */
            CHECK(f_confirm == 0x21 && f_popup_on && f_popup == 4 && f_menu_visible == 1, "Menus = Stock, Service Default setting: confirm %02X, popup %u/%02X",
                  f_confirm, f_popup_on, f_popup);
            keyset(3);                                   /* the confirming soft key over USB: not taken (a key of the scope only) */
            CHECK(f_confirm == 0x21 && !strstr(calls, "defaults"), "Menus = Stock: KEYSET 3 confirmed the Default setting: '%s'", calls);
            keyset(8);
            wait_ms(90);
            CHECK(!f_confirm && f_menu_visible == 0, "Menus = Stock, Back at the confirmation: confirm %02X, visible %u", f_confirm, f_menu_visible);
            for (int k = 0; k < 3 && sm_shown(&S.menu) != SM_SYSTEM; k++)
                tap(9);
            tap(8);                                      /* the list closed: menu 5 current, its bar hidden */
            n_soft_wake = 0;
            tap(1);
            CHECK(!sm_shown(&S.menu) && f_menu_cur == 5 && f_menu_visible == 0 && !n_soft_wake, "Menus = Stock: F1 woke the hidden stock System bar (visible %u)",
                  f_menu_visible);
            f_factory_keys = 1;                          /* list bytes left over in the factory key mode: no list */
            f_menu_cur = 5;
            f_menu_visible = 0;
            f_menu_timer = 5000;
            S.menu.flags = (uint8_t)(MENU_OPEN | SM_SYSTEM << SM_SHIFT);
            CHECK(!sm_shown(&S.menu), "a System list in the factory key mode");
            f_factory_keys = 0;
            S.menu.flags = 0;
            for (int k = 0; k < 3 && sm_shown(&S.menu) != SM_SYSTEM; k++)
                tap(9);
            for (int k = 0; k < 16 && S.menu.sel > SY_MENUS; k++)
                tap(11);
            for (int k = 0; k < 16 && S.menu.sel < SY_MENUS; k++)
                tap(12);
            tap(14);                                     /* the way back */
            CHECK(f_set_menus == 0 && sm_shown(&S.menu) == SM_SYSTEM, "the Menus row: byte %u, list %d", f_set_menus, sm_shown(&S.menu));
            tap(8);
            f_set_menus = 0;
        }
        /* 26g. safe mode, a block that is not set up, one of another build: the same */
        for (int kind = 0; kind < 3; kind++) {
            uint8_t before[sizeof S];
            uint32_t ms_keep = f_ms;
            menus_reset();
            if (kind)
                f_ms = 3000;
            if (kind == 0) {
                enter_safe();
            } else {
                memset(&S, 0xA5, sizeof S);
                if (kind == 2)
                    S.magic = 0xDEC0DE08u;
                S.menu.flags = (uint8_t)(MENU_OPEN | SM_SERVICE << SM_SHIFT | 2 << 5);   /* whatever the block says: an armed Service row */
                S.menu.sel = 1;
            }
            memcpy(before, &S, sizeof S);
            f_menu_cur = 4;
            f_menu_visible = 0;
            tap(9);
            CHECK(n_keys == 1 && f_menu_visible == 1 && f_menu_cur == 5 && n_sys_bar_frames > 0, "kind %d: System, %u stock calls, visible %u", kind, n_keys, f_menu_visible);
            phys_key = 14;
            wait_ms(90);
            phys_key = 0;
            wait_ms(60);
            CHECK(!f_confirm && !n_update && !calls[0], "kind %d: a right arrow did something: '%s'", kind, calls);
            tap(3);
            CHECK(f_confirm == 0x21 && f_popup_on && f_popup == 4, "kind %d: F3, confirm %02X", kind, f_confirm);
            keyset(3);
            CHECK(strstr(calls, "defaults() ") == calls && !f_confirm && f_menu_visible == 1, "kind %d: KEYSET 3 at the confirmation: '%s'", kind, calls);
            calls[0] = 0;
            tap(3);
            wait_ms(4000);                               /* (inside the safe-mode window of 10 s for the two blocks that are not ours) */
            CHECK(f_confirm == 0x21 && f_menu_visible == 1 && f_popup_on && !n_list_frames, "kind %d: the stock confirmation was touched: confirm %02X, visible %u", kind,
                  f_confirm, f_menu_visible);
            keyset(8);
            CHECK(!memcmp(before, &S, sizeof S), "kind %d: the state block changed", kind);
            CALLS("", "kind %d: a list routine was called: '%s'", kind, calls);
            f_ms = ms_keep;
        }
        memset(&S, 0, sizeof S);
        f_ms = 2100000;
        decode_menu_enter(0);
        /* 26h. the generator keeps the stock System menu; the factory states too (the multimeter has its own System
         * list over either meter screen since 2026-12-04: sections 36 and 40.14) */
        for (int mode = 1; mode <= 1; mode++) {
            menus_reset();
            tap(9);
            CHECK(sm_shown(&S.menu) == SM_SYSTEM, "System list not open before mode %d", mode);
            f_mode = (uint8_t)mode;
            n_gen_keys = n_dmm_keys = n_keys = 0;
            n_list_frames = 0;
            sys_pass(30);
            CHECK(!n_list_frames && !(S.menu.flags & (MENU_OPEN | SM_BITS)), "mode %d: the list stayed (%u frames)", mode, n_list_frames);
            tap(9);
            tap(14);
            CHECK(n_keys == 0 && n_gen_keys + n_dmm_keys >= 2 && !sm_shown(&S.menu) && !n_list_frames, "mode %d: %u scope keys, %u for the mode's handler", mode, n_keys,
                  n_gen_keys + n_dmm_keys);
            f_confirm = 0x11;                            /* a confirmation of that mode's menus is not ours to cancel */
            f_menu_visible = 0;
            wait_ms(90);
            CHECK(f_confirm == 0x11, "mode %d: a confirmation was cancelled", mode);
            f_confirm = 0;
            f_mode = 0;
        }
        menus_reset();
        f_factory_menu = 1;                              /* the factory menu unlocked: the System key opens it (menu 8), not our list */
        tap(9);
        CHECK(!sm_shown(&S.menu) && f_menu_visible == 1 && n_keys == 1, "factory menu unlocked, System: list %d, visible %u", sm_shown(&S.menu), f_menu_visible);
        wait_ms(90);
        CHECK(f_menu_visible == 1, "factory menu unlocked: the stock bar was hidden");
        f_factory_menu = 0;
        menus_reset();
        f_factory_keys = 1;
        tap(9);
        CHECK(n_factory == 1 && !sm_shown(&S.menu), "factory key mode: %u keys to it", n_factory);
        f_factory_keys = 0;
        CALLS("", "other modes: a list routine was called: '%s'", calls);

        /* 26i. drawing: both layouts for System and About, inside the framebuffer; the notice */
        menus_reset();
        tap(9);
        for (int k = 0; k < 4; k++)
            tap(12);
        keyset(14);                                      /* the USB row with its notice */
        for (int full = 0; full < 2; full++) {
            int x0 = full ? 8 : 140;
            f_set_style = (uint8_t)full;
            memset(fb, 0xEE, 38400);
            counters_reset();
            overlay_flush(fb);
            CHECK(canaries_ok() && n_flush == 1 && fb_pixel(fb, x0, 100) == 8 && fb_pixel(fb, x0 - 1, 100) == 0xE && any_drawn("Shutdown time"), "System, layout %d: panel edge %d",
                  full, fb_pixel(fb, x0, 100));
            CHECK(!strcmp(note_drawn(), "Front-panel keys only") && fb_pixel(fb, x0 + 1, 30) == 5 && 7 * strlen(note_drawn()) <= 162, "System, layout %d: notice '%s'", full,
                  note_drawn());
        }
        tap(8);
        svc_open(3);
        tap(14);
        for (int full = 0; full < 2; full++) {           /* Service: full width in both */
            f_set_style = (uint8_t)full;
            memset(fb, 0xEE, 38400);
            counters_reset();
            overlay_flush(fb);
            CHECK(canaries_ok() && n_flush == 1 && fb_pixel(fb, 8, 100) == 8 && fb_pixel(fb, 7, 100) == 0xE && fb_pixel(fb, 9, 30) == 5 && !strcmp(note_drawn(), again[3]),
                  "Service, style %d: panel edge %d, notice '%s'", full, fb_pixel(fb, 8, 100), note_drawn());
        }
        f_set_style = 0;
        tap(9);
        CHECK(!n_popup_frames && !f_confirm && !n_update, "drawing: something happened (%u arms)", n_update);
        menus_reset();
        f_set_theme = keep_set[0];
        f_set_style = keep_set[1];
        f_set_menus = keep_set[2];
    }

    /* 27. the stock popups (step 2c): a one-line message goes on the bottom line of the plot, where
     * our own status line is, for as long as the stock popup would have stayed, and the stock popup
     * is not shown; confirmations and what belongs to them stay the stock firmware's. */
    {
        int ys[48], p0, p1, solid;
        unsigned n;
        memset(&S, 0, sizeof S);
        f_ms = 3000000;
        decode_menu_enter(0);
        menus_reset();
        stock_arrows = arrow_model = 1;
        S.place = PLACE_BOTTOM;
        f_trig[0] = f_trig[1] = 0;
        f_level[0][0] = 0;
        ch_pos[0] = ch_pos[1] = 0;
        ch_vidx[0] = ch_vidx[1] = 10;
        f_hpos = 0;
        f_tb_idx = 19;
        f_stopped = 0;

        /* 27a. the arrows with no list open: the value popup of a step is on the bottom line in the
         * frame of that very pass, and the stock renderer never gets to draw it */
        f_focus = 1;
        f_menu_cur = 1;
        phys_key = 11;
        sys_pass(30);
        CHECK(ch_pos[0] == 1 && n_keys == 1 && !f_popup_on && !f_popup_ms && P.mode == 1 && P.id == 0x20, "up: position %d, stock popup %u (%u ms), ours %u/%02X", ch_pos[0],
              f_popup_on, (unsigned)f_popup_ms, P.mode, P.id);
        CHECK(drawn_is("Vertical Position 0.04 div") && y_of("Vertical Position") == 174 && n_draws == 1 && drawn_col[0] == 1 && drawn_x[0] == 8 && !n_centre_drawn &&
              n_frames_shown == 1, "up: '%s' at %d, %u frames with the stock popup", drawn[0], y_of("Vertical Position"), n_centre_drawn);
        n = frame(ys, &p0, &p1, &solid);                 /* the backing of our own status line: rows 173..186 */
        CHECK(n == 1 && ys[0] == 174 && p0 == 173 && p1 == 186 && solid && fb_pixel(fb, 4, 180) == 2 && fb_pixel(fb, 315, 180) == 2 && fb_pixel(fb, 3, 180) == 0xE &&
              fb_pixel(fb, 316, 180) == 0xE && canaries_ok(), "the message line: %u lines, backing %d..%d", n, p0, p1);
        phys_key = 0;
        wait_ms(870);                                    /* a value popup stays 1 s */
        CHECK(P.mode == 1 && any_drawn("Vertical Position"), "0.9 s after the step the message is gone");
        n_redraws = 0;
        wait_ms(180);
        CHECK(!P.mode && !n_draws && n_redraws >= 1 && !f_popup_on, "1.1 s after the step: mode %u, %u texts, %u redraws", P.mode, n_draws, n_redraws);
        static const struct { uint8_t focus, key, id; const char *text; } arrows[] = {
            {1, 11, 0x20, "Vertical Position 0.08 div"}, {1, 12, 0x20, "Vertical Position 0.04 div"}, {1, 13, 0x21, "Vertical Scale 2.00V"},
            {1, 14, 0x21, "Vertical Scale 1.00V"}, {3, 11, 0x23, "Horizontal Time Base 100us"}, {3, 12, 0x23, "Horizontal Time Base 1.0ms"},
            {3, 13, 0x22, "Horizontal Position 4.00us"}, {3, 14, 0x22, "Horizontal Position 0.00us"}, {0, 11, 0x24, "Trigger level 40mV"},
            {0, 12, 0x24, "Trigger level 0mV"}};
        for (unsigned i = 0; i < sizeof arrows / sizeof arrows[0]; i++) {
            f_focus = arrows[i].focus;
            tap(arrows[i].key);
            CHECK(P.mode == 1 && P.id == arrows[i].id && !f_popup_on && drawn_is(arrows[i].text) && y_of(arrows[i].text) == 174 && n_draws == 1,
                  "focus %u, arrow %u: message %02X '%s'", arrows[i].focus, arrows[i].key, P.id, drawn[0]);
        }
        f_focus = 3;                                     /* what a stock routine says in place of the value: the same line */
        f_tb_idx = 36;
        tap(11);
        CHECK(P.id == 0 && drawn_is("Limit Reached") && f_tb_idx == 36, "time base at its end: %02X '%s'", P.id, drawn[0]);
        wait_ms(2700);                                   /* a message stays 3 s */
        CHECK(P.mode == 1 && drawn_is("Limit Reached"), "2.9 s: the message is gone");
        wait_ms(240);
        CHECK(!P.mode && !n_draws, "3.1 s: the message is still there");
        f_tb_idx = 19;
        f_focus = 1;
        ch_on[0] = 0;
        tap(11);
        CHECK(P.id == 0x15 && drawn_is("Channel 1 is off"), "position of a channel that is off: %02X '%s'", P.id, drawn[0]);
        f_sel_ch = 1;
        ch_on[1] = 0;
        tap(13);
        CHECK(P.id == 0x16 && drawn_is("Channel 2 is off"), "V/div of a channel that is off: %02X '%s'", P.id, drawn[0]);
        ch_on[0] = ch_on[1] = 1;
        ch_pos[1] = 50;                                  /* the value is that of the selected channel (CH2 here) */
        tap(11);
        CHECK(ch_pos[1] == 51 && drawn_is("Vertical Position 2.04 div"), "position of CH2: %d, '%s'", ch_pos[1], drawn[0]);
        ch_vidx[1] = 12;
        tap(14);
        CHECK(drawn_is("Vertical Scale 2.00V"), "V/div of CH2: '%s'", drawn[0]);
        f_sel_ch = 0;
        ch_vidx[1] = 10;
        ch_pos[0] = ch_pos[1] = 0;
        msg_off();
        phys_key = 11;                                   /* a held arrow: the line stays and follows the value */
        for (int k = 0; k < 70; k++) {
            sys_pass(30);
            CHECK(any_drawn("Vertical Position ") && n_draws == 1 && !f_popup_on, "held arrow, pass %d: '%s'", k, drawn[0]);
        }
        phys_key = 0;
        sys_pass(30);
        char want[40];
        snprintf(want, sizeof want, "Vertical Position %d.%02d div", ch_pos[0] * 4 / 100, ch_pos[0] * 4 % 100);
        CHECK(ch_pos[0] > 20 && drawn_is(want), "held arrow: position %d, line '%s'", ch_pos[0], drawn[0]);
        f_menu_cur = 1;                                  /* up + down together: position 0, its value popup */
        tap(20);
        CHECK(ch_pos[0] == 0 && P.id == 0x20 && drawn_is("Vertical Position 0.00 div"), "the chord: position %d, '%s'", ch_pos[0], drawn[0]);
        CHECK(!n_centre_drawn && !n_centre_shown && n_frames_shown == n_frames, "arrows: %u frames with the stock popup drawn, %u of %u frames shown", n_centre_drawn,
              n_frames_shown, n_frames);
        msg_off();
        calls[0] = 0;

        /* 27b. a popup from elsewhere. Raised by a command (the SCPI step comes after the display
         * task, decode_task after that): no frame has it. */
        n_frames = n_frames_shown = 0;
        f_popup_set(0x10);
        decode_task(2);
        CHECK(!f_popup_on && !f_popup_ms && P.mode == 1 && P.id == 0x10, "a popup raised by a command: stock %u, ours %u/%02X", f_popup_on, P.mode, P.id);
        sys_pass(30);
        CHECK(drawn_is("Operation is restricted in stop state") && y_of("Operation") == 174 && !n_centre_drawn && n_frames_shown == 1, "a command's popup: '%s'", drawn[0]);
        wait_ms(2850);
        CHECK(P.mode == 1, "2.9 s: gone");
        wait_ms(240);
        CHECK(!P.mode && !n_draws, "3.1 s: still there");
        /* Raised before the display task of the same pass (the screenshot of a held Save key raises
         * "Image saved" from the key scan): the frame the stock renderer has drawn it into is not
         * shown, the stock popup is taken off, the next frame has the line. */
        n_frames = n_frames_shown = n_redraws = 0;
        f_popup_set(10);
        display_pass();
        CHECK(n_centre_drawn == 1 && !n_centre_shown && n_frames_shown == 0 && !f_popup_on && !f_popup_ms && P.mode == 1 && P.id == 10 && n_redraws >= 1,
              "a popup drawn before we saw it: %u shown, stock %u, ours %u/%02X", n_centre_shown, f_popup_on, P.mode, P.id);
        display_pass();
        CHECK(n_centre_drawn == 1 && n_frames_shown == 1 && drawn_is("Image saved") && y_of("Image saved") == 174, "the frame after it: %u shown, '%s'", n_frames_shown, drawn[0]);
        /* never more than three frames in a row are held back, whatever keeps raising popups */
        unsigned run = 0, worst = 0;
        n_frames = n_frames_shown = n_centre_shown = 0;
        for (int k = 0; k < 40; k++) {
            unsigned shown = n_frames_shown;
            f_popup_set(k & 1 ? 0x10 : 0);
            display_pass();
            run = n_frames_shown == shown ? run + 1 : 0;
            worst = run > worst ? run : worst;
        }
        CHECK(worst == 3 && n_frames_shown == 10 && n_centre_shown == 10, "a popup raised on every pass: %u frames in a row not shown, %u of 40 shown", worst, n_frames_shown);
        msg_off();
        display_pass();

        /* 27c. how long. A message that waits for a key stays until one: any key but an arrow ends
         * a message, as the stock handlers of those keys start by taking the popup off. */
        f_popup_put(0x0C, 0);
        decode_task(2);
        wait_ms(20000);
        CHECK(P.mode == 2 && P.id == 0x0C && drawn_is("Recall failed"), "a message that waits for a key, after 20 s: mode %u", P.mode);
        f_focus = 0;
        tap(13);                                         /* (with the trigger as the arrows' target left / right do nothing) */
        CHECK(P.mode == 2 && drawn_is("Recall failed"), "an arrow that changes nothing ended the message");
        tap(18);
        CHECK(!P.mode && !n_draws, "Run/Stop: the message is still there");
        f_stopped = 0;
        static const int enders[] = {1, 2, 3, 4, 8, 18, 16};
        for (unsigned i = 0; i < sizeof enders / sizeof enders[0]; i++) {
            f_menu_cur = 1;
            f_menu_visible = 0;
            f_popup_set(0x25);
            decode_task(2);
            sys_pass(30);
            CHECK(P.mode == 1 && drawn_is("Sucess"), "before key %d: no message", enders[i]);
            tap(enders[i]);
            CHECK(!P.mode && !any_drawn("Sucess") && !f_popup_on, "key %d: the message is still there", enders[i]);
        }
        f_stopped = 0;
        msg_off();

        /* 27d. every message that goes on the line, and its text; nothing else is touched */
        static const struct { uint8_t id; const char *text; } msgs[] = {
            {0, "Limit Reached"}, {8, "Saving waveform..."}, {10, "Image saved"}, {0x0B, "Save failed"}, {0x0C, "Recall failed"}, {0x0D, "Recall successful"},
            {0x0E, "No saved waveform"}, {0x0F, "No saved setting"}, {0x10, "Operation is restricted in stop state"}, {0x14, "XY Mode"}, {0x15, "Channel 1 is off"},
            {0x16, "Channel 2 is off"}, {0x17, "<> V/div   ^v Position"}, {0x18, "<> Position   ^v Timebase"}, {0x19, "^v Trigger level"},
            {0x1C, "Restart the machine to start the upgrade"}, {0x1D, "XY mode is on, measurement is disabled"}, {0x25, "Sucess"}, {0x26, "Sucess"}, {0x27, "Sucess"}};
        for (unsigned i = 0; i < sizeof msgs / sizeof msgs[0]; i++) {
            msg_off();
            f_popup_set(msgs[i].id);
            decode_task(2);
            display_pass();
            CHECK(!f_popup_on && P.mode == 1 && P.id == msgs[i].id && n_draws == 1 && drawn_is(msgs[i].text) && drawn_y[0] == 174 && 7 * strlen(msgs[i].text) <= 304,
                  "popup %02X: stock %u, ours %u, '%s'", msgs[i].id, f_popup_on, P.mode, drawn[0]);
        }
        static const char long_tb[] = "0123456789012345678901234567890123456789012345678901234567890123456789";
        const char *keep_tb = tb_text[19];               /* a value that is longer than the line: cut, inside the buffer */
        tb_text[19] = long_tb;
        msg_off();
        f_popup_set(0x23);
        decode_task(2);
        display_pass();
        CHECK(n_draws == 1 && strlen(drawn[0]) == 47 && !strncmp(drawn[0], "Horizontal Time Base 0123456789", 31), "a long value: %u characters", (unsigned)strlen(drawn[0]));
        tb_text[19] = keep_tb;
        static const uint8_t stays[] = {1, 2, 3, 4, 5, 6, 7, 9, 0x11, 0x12, 0x13, 0x1A, 0x1B, 0x1E, 0x1F, 0x28, 0x30, 0xFF};
        for (unsigned i = 0; i < sizeof stays; i++) {    /* confirmations, what the guarded actions report, About, and what we do not know */
            msg_off();
            f_popup_put(stays[i], i & 1);
            uint32_t ms = f_popup_ms;
            decode_task(2);
            n_centre_shown = 0;
            display_pass();
            f_menu_cur = 1;
            key_hook(19);                                /* (a key that the stock handler does nothing with here) */
            decode_task(2);
            display_pass();
            CHECK(f_popup_on && f_popup == stays[i] && f_popup_ms == ms && !P.mode && n_centre_shown == 2 && !n_draws, "popup %02X was touched: stock %u, %u ms, ours %u",
                  stays[i], f_popup_on, (unsigned)f_popup_ms, P.mode);
        }
        msg_off();
        display_pass();
        n_keys = 0;
        calls[0] = 0;

        /* 27e. never over our own text: the line stands on whatever the result block has on the
         * bottom edge, and the block stays where it is */
        S.place = PLACE_BOTTOM;
        S.status = ST_NO_LEVELS;
        n = frame(ys, &p0, &p1, &solid);
        CHECK(n == 1 && ys[0] == 174, "the status line alone: %u lines, first at %d", n, ys[0]);
        f_popup_set(0x25);
        decode_task(2);
        n = frame(ys, &p0, &p1, &solid);
        CHECK(n == 2 && ys[0] == 160 && ys[1] == 174 && y_of("Sucess") == 160 && y_of("No signal") == 174 && p0 == 159 && p1 == 186 && solid,
              "a message over the status line: %u lines at %d %d, backing %d..%d", n, ys[0], ys[1], p0, p1);
        S.status = ST_HUNTING;
        S.hunt = HUNT_WAIT;
        n = frame(ys, &p0, &p1, &solid);
        CHECK(n == 2 && y_of("Sucess") == 160 && y_of("Hunting") == 174, "a message over the hunt line: %u lines, %d", n, y_of("Sucess"));
        S.hunt = HUNT_OFF;
        if (load("data/meas_ch1.bin", 0)) {              /* a result of several lines */
            int16_t keep = ch_pos[0];
            ch_pos[0] = -25;
            f_stopped = 1;
            set_mode(P_DMX);
            S.ch = SRC_CH1;
            S.view = VIEW_AUTO;
            run_decode();
            S.warn = 0;
            P.mode = 0;
            unsigned lines = frame(ys, &p0, &p1, &solid);
            int top = ys[0];
            P.mode = 2;
            P.id = 0x25;
            n = frame(ys, &p0, &p1, &solid);
            CHECK(S.status == ST_OK && lines == 1 && n == lines + 1 && ys[0] == top - 14 && ys[1] == top && y_of("Sucess") == top - 14 && ys[n - 1] == 174 &&
                  p0 == top - 15 && p1 == 186 && solid, "a message over a result of %u lines: %u lines, first at %d, block at %d", lines, n, ys[0], top);
            for (unsigned k = 1; k < n; k++)
                CHECK(ys[k] == ys[k - 1] + 14, "line %u at %d after %d", k, ys[k], ys[k - 1]);
            S.view = VIEW_HEX;                           /* the hex view: its header, the message above it */
            n = frame(ys, &p0, &p1, &solid);
            CHECK(p0 == 174 - 14 - 1 && p1 == 186 && solid && n_draws == 2, "a message over the hex view: backing %d..%d, %u texts", p0, p1, n_draws);
            S.view = VIEW_AUTO;
            S.place = PLACE_TOP;                         /* the block at the top: the bottom line is free */
            n = frame(ys, &p0, &p1, &solid);
            CHECK(n == lines + 1 && ys[0] == 20 && ys[n - 1] == 174 && y_of("Sucess") == 174 && ys[n - 2] < 160, "block at the top: %u lines, message at %d", n, y_of("Sucess"));
            S.warn = W_AC;                               /* ... unless its warning is there */
            n = frame(ys, &p0, &p1, &solid);
            CHECK(n == lines + 2 && y_of("Channel is AC") == 174 && y_of("Sucess") == 160, "block at the top with a warning: message at %d, warning at %d", y_of("Sucess"),
                  y_of("Channel is AC"));
            S.place = PLACE_BOTTOM;                      /* at the bottom the warning is at the top edge */
            n = frame(ys, &p0, &p1, &solid);
            CHECK(n == lines + 2 && y_of("Channel is AC") == 20 && y_of("Sucess") == top - 14, "block at the bottom with a warning: message at %d", y_of("Sucess"));
            S.warn = 0;
            S.place = PLACE_OFF;                         /* no result text at all */
            n = frame(ys, &p0, &p1, &solid);
            CHECK(n == 1 && ys[0] == 174 && drawn_is("Sucess"), "Result text Off: %u lines, message at %d", n, ys[0]);
            S.place = PLACE_BOTTOM;
            f_mode = 2;                                  /* another mode: nothing */
            n = frame(ys, &p0, &p1, &solid);
            CHECK(!any_drawn("Sucess"), "the message line was drawn in multimeter mode");
            f_mode = 0;
            ch_pos[0] = keep;
            f_stopped = 0;
        } else {
            SKIP("data/meas_ch1.bin missing");
        }
        S.status = ST_NONE;
        S.dec.nev = 0;
        msg_off();

        /* 27f. lists. One that opens takes the line away (its own notice does the talking, step
         * 2b); closed by its own key, the arrow legend of that key is the line. The Decode list
         * leaves the stock popups as they were. */
        menus_reset();
        f_popup_set(0x25);
        decode_task(2);
        sys_pass(30);
        CHECK(drawn_is("Sucess"), "no message before the list");
        tap(17);
        CHECK(sm_shown(&S.menu) == SM_TRIGGER && !P.mode && !f_popup_on && !any_drawn("Sucess") && !strcmp(title_drawn(), "TRIGGER"), "a list over a message: ours %u", P.mode);
        f_tb_idx = 36;
        tap(7);
        tap(14);                                         /* (the rule of step 2b: a message becomes the list's notice) */
        CHECK(!strcmp(note_drawn(), "Limit reached") && !P.mode && !f_popup_on, "the notice of a list: '%s', ours %u", note_drawn(), P.mode);
        f_tb_idx = 19;
        calls[0] = 0;
        tap(17);
        n_centre_drawn = 0;
        tap(17);                                         /* the Trigger key closes its list: "None / Trigger level" */
        CHECK(!sm_shown(&S.menu) && !f_popup_on && P.mode == 1 && P.id == 0x19 && drawn_is("^v Trigger level") && y_of("^v") == 174 && !n_centre_drawn,
              "the legend after the list: stock %u, ours %u/%02X, %u frames with the stock popup", f_popup_on, P.mode, P.id, n_centre_drawn);
        msg_off();
        f_menu_cur = 6;
        f_menu_visible = 1;
        S.menu.flags = MENU_OPEN;
        f_popup_set(0x10);
        decode_task(2);
        n_centre_shown = 0;
        display_pass();
        key_hook(20);
        CHECK(list_open() && f_popup_on && f_popup_ms == 3000 && !P.mode && n_centre_shown == 1 && any_drawn("DECODE"), "the Decode list: stock %u, ours %u", f_popup_on, P.mode);
        S.menu.flags = 0;
        f_menu_visible = 0;
        decode_task(2);
        CHECK(!f_popup_on && P.mode == 1 && P.id == 0x10, "after the Decode list: stock %u, ours %u", f_popup_on, P.mode);
        msg_off();

        /* 27g. the actions of the Save list: their messages on the line, and no frame with a stock
         * popup. "Saving waveform..." is there while the stock routine writes the file. */
        menus_reset();
        f_file_type = 0;
        f_wave_name = 2;
        f_wave_src = 1;
        tap(10);
        for (int k = 0; k < 4; k++)
            tap(12);
        n_frames = n_frames_shown = n_centre_drawn = n_centre_shown = 0;
        display_line[0] = 0;
        display_shown = 0;
        phys_key = 14;
        sys_pass(30);
        CALLS("display(1) wave_save(2,1) ", "wave save called '%s'", calls);
        CHECK(!strcmp(display_line, "Saving waveform...") && display_shown == 1, "the frame before the wave save: '%s', shown %u", display_line, display_shown);
        CHECK(n_frames == 4 && n_frames_shown == 2 && n_centre_drawn == 2 && !n_centre_shown && !f_popup_on && P.mode == 1 && P.id == 0x25,
              "wave save: %u frames, %u shown, %u with the stock popup, %u of those shown; ours %u/%02X", n_frames, n_frames_shown, n_centre_drawn, n_centre_shown, P.mode, P.id);
        phys_key = 0;
        sys_pass(30);
        CHECK(drawn_is("Sucess") && y_of("Sucess") == 174 && n_frames_shown == 3 && !n_centre_shown, "after the wave save: '%s'", drawn[0]);
        msg_off();
        f_file_type = 1;
        f_image_name = 1;
        tap(10);
        for (int k = 0; k < 4; k++)
            tap(12);
        n_frames = n_frames_shown = n_centre_drawn = 0;
        phys_key = 14;
        sys_pass(30);
        CALLS("display(1) image_save(2) popup(0A,1) display(1) ", "image save called '%s'", calls);
        CHECK(!strcmp(display_line, "Image saved") && display_shown == 1 && n_frames == 3 && n_frames_shown == 3 && !n_centre_drawn && !f_popup_on && P.id == 10,
              "image save: its last frame '%s', %u of %u frames shown, %u with the stock popup", display_line, n_frames_shown, n_frames, n_centre_drawn);
        phys_key = 0;
        sys_pass(30);
        msg_off();
        f_file_type = 0;
        f_image_name = 0;
        f_wave_name = 0;
        f_wave_src = 0;
        tap(10);
        for (int k = 0; k < 7; k++)
            tap(12);
        n_centre_drawn = 0;
        tap(14);                                         /* Save setup */
        CHECK(!f_popup_on && P.mode == 1 && P.id == 0x26 && drawn_is("Sucess") && !n_centre_drawn, "Save setup: stock %u, ours %u/%02X", f_popup_on, P.mode, P.id);
        tap(10);
        for (int k = 0; k < 8; k++)
            tap(12);
        tap(14);                                         /* Recall setup */
        CHECK(!f_popup_on && P.id == 0x0D && drawn_is("Recall successful") && !n_centre_drawn, "Recall setup: stock %u, ours %02X", f_popup_on, P.id);
        msg_off();
        calls[0] = 0;

        /* 27h. off with Menus = Stock, in safe mode, with a block that is not ours, in the other
         * modes and the factory states: the stock popup is the stock firmware's */
        for (int kind = 0; kind < 6; kind++) {
            uint8_t before[sizeof S];
            uint32_t ms_keep = f_ms;
            menus_reset();
            f_focus = 1;
            f_menu_cur = 1;
            if (kind == 0) {
                f_set_menus = 1;
            } else if (kind == 1) {
                enter_safe();
            } else if (kind <= 3) {
                f_ms = 3000;
                memset(&S, 0xA5, sizeof S);
                if (kind == 3)
                    S.magic = 0xDEC0DE08u;
            } else if (kind == 4) {
                f_factory_menu = 1;
            } else {
                f_factory_keys = 1;
            }
            memcpy(before, &S, sizeof S);
            P.mode = 0;
            f_popup_set(0x25);
            decode_task(2);
            for (int k = 0; k < 3; k++)
                sys_pass(30);
            CHECK(f_popup_on && f_popup == 0x25 && f_popup_ms == 3000 - 90 && !P.mode && n_centre_shown == 3 && n_frames_shown == 3 && !n_draws,
                  "kind %d: the stock popup was touched: stock %u, %u ms, ours %u, %u frames shown with it", kind, f_popup_on, (unsigned)f_popup_ms, P.mode, n_centre_shown);
            tap(11);                                     /* and an arrow's value popup */
            CHECK(kind == 5 || (f_popup_on && f_popup == 0x20 && !P.mode && !n_draws), "kind %d: the value popup: stock %u/%02X, ours %u", kind, f_popup_on, f_popup, P.mode);
            CHECK(!memcmp(before, &S, kind == 0 || kind >= 4 ? offsetof(__typeof__(S), seen_ms) : sizeof S), "kind %d: the state block changed", kind);
            f_set_menus = 0;
            f_factory_menu = f_factory_keys = 0;
            f_ms = ms_keep;
            if (kind >= 1 && kind <= 3) {
                memset(&S, 0, sizeof S);
                decode_menu_enter(0);
            }
            msg_off();
            ch_pos[0] = 0;
        }
        for (int mode = 1; mode <= 2; mode++) {
            menus_reset();
            f_popup_set(0x25);
            decode_task(2);
            sys_pass(30);                                /* a message of ours that is up ... */
            CHECK(P.mode == 1, "mode %d: no message before the mode key", mode);
            f_mode = (uint8_t)mode;
            f_popup_set(0x1B);
            sys_pass(30);                                /* ... goes with the mode; that mode's popups are not looked at */
            CHECK(!P.mode && f_popup_on && f_popup == 0x1B && !n_draws, "mode %d: ours %u, stock %u/%02X", mode, P.mode, f_popup_on, f_popup);
            f_popup_set(0x25);
            sys_pass(30);
            CHECK(!P.mode && f_popup_on && f_popup == 0x25 && !n_draws && n_frames_shown == n_frames, "mode %d: a popup was taken: ours %u, stock %u", mode, P.mode, f_popup_on);
            f_mode = 0;
            msg_off();
        }

        /* 27i. what the line is kept in (4 bytes outside the state block) is not trusted further
         * than this: a time this build cannot have set, an id that is no message, a mode that is
         * none are dropped; a new state block and a restart start without a message */
        menus_reset();
        P.mode = 1;
        P.id = 0x25;
        P.until = (uint16_t)((f_ms >> 4) + 400);
        decode_task(2);
        CHECK(!P.mode, "a message with 6 s to go was kept");
        P.mode = 1;
        P.until = (uint16_t)((f_ms >> 4) - 2);
        decode_task(2);
        CHECK(!P.mode, "a message whose time is over was kept");
        P.mode = 2;
        P.id = 9;
        decode_task(2);
        display_pass();
        CHECK(!P.mode && !n_draws, "a message with id 9 was kept or drawn (%u texts)", n_draws);
        P.mode = 3;
        P.id = 0x25;
        display_pass();
        CHECK(!n_draws, "a message with mode 3 was drawn");
        decode_task(2);
        display_pass();
        CHECK(!P.mode && !n_draws, "a message with mode 3 was kept or drawn");
        P.mode = 2;
        P.id = 0xFF;
        display_pass();
        CHECK(!n_draws && canaries_ok(), "a message with id FF was drawn");
        P.mode = 0;
        f_popup_put(0x0C, 0);
        decode_task(2);
        CHECK(P.mode == 2, "no message that waits for a key before the restart");
        f_ms -= 5000;                                    /* the tick went backwards: restarted */
        decode_task(2);
        CHECK(!P.mode, "a message over a restart: mode %u", P.mode);
        f_ms += 5000;
        decode_task(2);
        {
            uint32_t ms_keep = f_ms;
            memset(&S, 0xA5, sizeof S);
            P.mode = 2;
            P.id = 0x25;
            P.skips = 3;
            f_ms = 5000;
            decode_task(2);
            display_pass();
            CHECK(P.mode == 2 && !n_draws && S.magic != MAGIC, "inside the window the bytes were touched or used");
            f_ms = 60000;
            decode_task(2);
            CHECK(S.magic == MAGIC && !P.mode && !P.skips, "a new state block: message mode %u, skips %u", P.mode, P.skips);
            f_ms = ms_keep;
            memset(&S, 0, sizeof S);
            decode_menu_enter(0);
        }
        _Static_assert(sizeof P == 4, "the message line's state is 4 bytes");

        stock_arrows = arrow_model = 0;                  /* leave everything as the sections around expect it */
        menus_reset();
        stock_menus = 0;
        f_stopped = 1;
        f_menu_cur = 6;
        f_menu_visible = 1;
        f_tb_idx = 19;
        ch_pos[0] = ch_pos[1] = 0;
    }

    /* set-up by itself: once the safe-mode window is over, without a key or a command, so that the
     * list menus work from the first key after switching on */
    {
        memset(&S, 0xA5, sizeof S);
        f_key_latch = 0;
        f_mode = 0;
        f_ms = 9999;
        decode_task(2);
        CHECK(S.magic == 0xA5A5A5A5u, "set up inside the safe-mode window: magic %08X", (unsigned)S.magic);
        f_ms = 10000;
        decode_task(2);
        CHECK(S.magic == MAGIC && S.status == ST_NONE && S.hunt == HUNT_OFF && !(S.menu.flags & MENU_OPEN),
              "after the window: magic %08X, status %u, hunt %u, flags %02X", (unsigned)S.magic, S.status, S.hunt, S.menu.flags);
        memset(&S, 0, sizeof S);                         /* safe mode stays safe mode */
        S.magic = MAGIC_SAFE;
        f_ms = 20000;
        decode_task(2);
        CHECK(S.magic == MAGIC_SAFE, "safe mode ended by itself: magic %08X", (unsigned)S.magic);
        memset(&S, 0, sizeof S);                         /* a block that is set up is left as it is */
        decode_menu_enter(0);
        S.place = PLACE_TOP;
        f_ms = 30000;
        decode_task(2);
        CHECK(S.magic == MAGIC && S.place == PLACE_TOP, "a set-up block was set up again: place %u", S.place);
    }
    /* ---- 28. the multimeter screen: statistics, charge, trend, session log, keys (fw/meter.c) ---- */
    {
        uint8_t *mfb;
        memset(dmm_digits, 0xFF, sizeof dmm_digits);     /* every big glyph a full 40 x 70 block: the most a reading can cover */
        memset(&S, 0, sizeof S);
        decode_menu_enter(0);

        /* 28.1 arithmetic without the library: 64-bit by 32-bit division, rounding, decimal text */
        {
            unsigned bad = 0;
            for (int i = 0; i < 200000; i++) {
                uint64_t n = ((uint64_t)r32() << 32 | r32()) >> (r32() % 64u);
                uint32_t d = r32() >> (r32() % 32u);
                d += !d;
                bad += mm_udiv(n, d) != n / d;
            }
            CHECK(!bad && mm_udiv(0xFFFFFFFFFFFFFFFFull, 1) == 0xFFFFFFFFFFFFFFFFull && mm_udiv(0xFFFFFFFFFFFFFFFFull, 0xFFFFFFFFu) == 0x100000001ull &&
                  mm_udiv(5, 7) == 0, "mm_udiv: %u wrong quotients", bad);
            CHECK(mm_div(7, 2) == 4 && mm_div(-7, 2) == -4 && mm_div(5, 10) == 1 && mm_div(4, 10) == 0 && mm_div(-5, 10) == -1 &&
                  mm_div(-4, 10) == 0 && mm_div(1234567890123456789ll, 1000000000u) == 1234567890ll &&
                  mm_div(-1234567890500000000ll, 1000000000u) == -1234567891ll, "mm_div rounds to the nearest, halves away from 0");
            char t[32];
            static const struct { int64_t v; unsigned dec; const char *want; } d[] = {
                {0, 0, "0"}, {0, 3, "0.000"}, {5, 3, "0.005"}, {-5, 3, "-0.005"}, {12345, 3, "12.345"}, {-1999900, 2, "-19999.00"},
                {123, 0, "123"}, {1000, 4, "0.1000"}, {9223372036854775807ll, 0, "9223372036854775807"}, {-42, 1, "-4.2"}};
            for (unsigned k = 0; k < sizeof d / sizeof d[0]; k++) {
                char *e = mm_put_dec(t, d[k].v, d[k].dec);
                CHECK(!strcmp(t, d[k].want) && e == t + strlen(t), "mm_put_dec(%lld, %u) = '%s', want '%s'", (long long)d[k].v, d[k].dec, t, d[k].want);
            }
        }

        /* 28.2 a reading as the firmware prints it -> one integer scale per quantity (nV, nA, mOhm, 0.1 pF) */
        {
            static const struct { const char *v, *u; int kind; int64_t want; int pfx; unsigned dec, base; } p[] = {
                {"1.2345", " V", MM_OK, 1234500000ll, 0, 4, MM_V},
                {"199.99", " mV", MM_OK, 199990000ll, -3, 2, MM_V},
                {"-0.003", " V", MM_OK, -3000000ll, 0, 3, MM_V},
                {"1000.0", " V", MM_OK, 1000000000000ll, 0, 1, MM_V},
                {"-199.9", " mV", MM_OK, -199900000ll, -3, 1, MM_V},
                {"012.34", " V", MM_OK, 12340000000ll, 0, 2, MM_V},
                {"0.5512", " V", MM_OK, 551200000ll, 0, 4, MM_V},
                {"150.25", " uV", MM_OK, 150250ll, -6, 2, MM_V},
                {"1.234", " k" OHM, MM_OK, 1234000ll, 3, 3, MM_OHM},
                {"199.99", " " OHM, MM_OK, 199990ll, 0, 2, MM_OHM},
                {"10.00", " M" OHM, MM_OK, 10000000000ll, 6, 2, MM_OHM},
                {"110.00", " M" OHM, MM_OK, 110000000000ll, 6, 2, MM_OHM},
                {"22.34", " nF", MM_OK, 223400ll, -9, 2, MM_F},
                {"0.0123", " nF", MM_OK, 123ll, -9, 4, MM_F},
                {"1.500", " uF", MM_OK, 15000000ll, -6, 3, MM_F},
                {"2.000", " mF", MM_OK, 20000000000ll, -3, 3, MM_F},
                {"100.00", " mA", MM_OK, 100000000ll, -3, 2, MM_A},
                {"-9.999", " A", MM_OK, -9999000000ll, 0, 3, MM_A},
                {"050.0", " uA", MM_OK, 50000ll, -6, 1, MM_A},
                {"OL", "", MM_OL, 0, 0, 0, 0},
                {" OL", " V", MM_OL, 0, 0, 0, 0},
                {"", " V", MM_NONE, 0, 0, 0, 0},
                {"-", " V", MM_NONE, 0, 0, 0, 0},
                {"1.2.3", " V", MM_NONE, 0, 0, 0, 0},
                {"12a4", " V", MM_NONE, 0, 0, 0, 0},
                {"1.234", "", MM_NONE, 0, 0, 0, 0},
                {"1.234", " Hz", MM_NONE, 0, 0, 0, 0},
                {"1.234", " m", MM_NONE, 0, 0, 0, 0}};
            for (unsigned k = 0; k < sizeof p / sizeof p[0]; k++) {
                struct mm_rd r;
                char v[10], u[8];
                memset(&r, 0xEE, sizeof r);
                memset(v, 0, sizeof v);
                memset(u, 0, sizeof u);
                strcpy(v, p[k].v);
                strcpy(u, p[k].u);
                int kind = mm_parse(v, u, &r);
                CHECK(kind == p[k].kind && (kind != MM_OK || (r.v == p[k].want && r.pfx == p[k].pfx && r.dec == p[k].dec && r.base == p[k].base)),
                      "mm_parse('%s', '%s'): kind %d, value %lld (want %d, %lld), prefix %d, decimals %u, base %u", p[k].v, p[k].u, kind,
                      (long long)r.v, p[k].kind, (long long)p[k].want, r.pfx, r.dec, r.base);
            }
            /* buffers with no terminator are read to their end and no further (10 and 8 bytes) */
            struct mm_rd r;
            char pad[32];
            memset(pad, '7', sizeof pad);
            CHECK(mm_parse(pad, " V", &r) == MM_NONE, "a text of ten digits and no end was taken for a reading");
            memcpy(pad, "1.5", 3);
            memset(pad + 3, 0, 7);
            memset(pad + 16, ' ', 8);
            CHECK(mm_parse(pad, pad + 16, &r) == MM_NONE, "a unit of eight blanks was taken for a unit");
        }

        /* 28.3 a value in the unit of the reading: rounded, at most seven digits */
        {
            char t[32];
            static const struct { int64_t v; unsigned base; int pfx; unsigned dec; const char *want; } f[] = {
                {12301000000ll, MM_V, 0, 3, "12.301"},              /* V, 3 decimals */
                {199900000ll, MM_V, 0, 4, "0.1999"},                /* 199.9 mV shown in V */
                {200100000ll, MM_V, -3, 1, "200.1"},                /* 0.2001 V shown in mV */
                {-5000000ll, MM_V, 0, 3, "-0.005"},
                {12344333333ll, MM_V, 0, 3, "12.344"},
                {12344500000ll, MM_V, 0, 3, "12.345"},
                {999900ll, MM_OHM, 3, 4, "0.9999"},                 /* 999.9 Ohm in kOhm */
                {999900ll, MM_OHM, 6, 3, "0.001"},                  /* ... in MOhm */
                {1234000000ll, MM_OHM, 0, 2, "1234000"},            /* 1.234 MOhm in Ohm: no room for the decimals */
                {110000000000ll, MM_OHM, 0, 2, "110000k"},          /* 110 MOhm in Ohm: thousands */
                {110000000000ll, MM_OHM, 3, 4, "110000.0"},
                {9500000ll, MM_F, -6, 3, "0.950"},                  /* 950 nF in uF */
                {10200000ll, MM_F, -9, 1, "1020.0"},                /* 1.02 uF in nF */
                {0, MM_A, -3, 2, "0.00"}};
            for (unsigned k = 0; k < sizeof f / sizeof f[0]; k++) {
                memset(t, 0x7E, sizeof t);
                mm_put_val(t, f[k].v, f[k].base, f[k].pfx, f[k].dec);
                CHECK(!strcmp(t, f[k].want) && t[12] == 0x7E, "mm_put_val(%lld, base %u, prefix %d, %u decimals) = '%s', want '%s'", (long long)f[k].v,
                      f[k].base, f[k].pfx, f[k].dec, t, f[k].want);
            }
        }

        /* 28.4 the block is set up on first use; MIN / AVG / MAX / n over valid readings; overload stays out */
        meter_reset();
        sys_pass(30);
        CHECK(mm_ok() && MM.magic == MM_MAGIC && MM.guard == MM_GUARD && MM.n == 0 && MM.func == 2 && !(MM.menu.flags & MENU_OPEN) && msc_canaries_ok(),
              "first pass: block %s, n %u, func %u", mm_ok() ? "set up" : "not set up", (unsigned)MM.n, MM.func);
        CHECK(sizeof(struct mm_block) + 4 <= 2560 && msc_untouched_top() >= FW_MSC_BUF_N - 2560 && ((uintptr_t)&MM & 7) == 0,
              "the block: %u bytes, %u bytes untouched at the stack end, at %p", (unsigned)sizeof(struct mm_block), msc_untouched_top(), (void *)&MM);
        settle("12.000", " V");
        CHECK(MM.n == 0 && dmm_frame == 0, "the first %u readings of a function are left out: n %u, frame word %u", MM_SETTLE, (unsigned)MM.n, (unsigned)dmm_frame);
        feed("12.301", " V", 300);
        feed("12.388", " V", 300);
        feed("12.344", " V", 300);
        sys_pass(300);                                   /* a pass with no new frame: the same reading is not counted again */
        sys_pass(300);
        CHECK(MM.n == 3 && MM.min == 12301000000ll && MM.max == 12388000000ll && MM.sum == 37033000000ll, "three readings: n %u, min %lld, max %lld, sum %lld",
              (unsigned)MM.n, (long long)MM.min, (long long)MM.max, (long long)MM.sum);
        CHECK(!strcmp(stat(0), "12.301") && !strcmp(stat(1), "12.344") && !strcmp(stat(2), "12.388") && !strcmp(stat(3), "3"),
              "on screen: MIN '%s' AVG '%s' MAX '%s' n '%s'", stat(0), stat(1), stat(2), stat(3));
        CHECK(text_anywhere("MIN") && text_anywhere("AVG") && text_anywhere("MAX") && text_anywhere("n") && text_anywhere("DC V") && text_anywhere("AUTO") &&
              text_anywhere("20V") && !text_anywhere("HOLD") && !rec_text()[0], "labels and header of the frame");
        feed("OL", "", 300);
        sys_pass(300);
        CHECK(MM.n == 3 && MM.max == 12388000000ll && (MM.flags & MM_F_OL) && !strcmp(MM.val, "OL") && !strcmp(stat(2), "12.388") && !strcmp(stat(3), "3"),
              "overload: n %u, shown '%s', MAX '%s'", (unsigned)MM.n, MM.val, stat(2));
        feed("-0.005", " V", 300);
        feed("-12.500", " V", 300);
        sys_pass(300);
        CHECK(MM.n == 5 && MM.min == -12500000000ll && MM.max == 12388000000ll && !(MM.flags & MM_F_OL) && !strcmp(stat(0), "-12.500") &&
              !strcmp(stat(1), "4.906") && !strcmp(stat(3), "5"), "negative readings: n %u, MIN '%s', AVG '%s'", (unsigned)MM.n, stat(0), stat(1));
        feed("12.34", "", 300);                          /* a text that is no reading (no unit): not counted, nothing changed */
        feed("", " V", 300);
        CHECK(MM.n == 5 && MM.min == -12500000000ll, "a text that is no reading was counted: n %u", (unsigned)MM.n);

        /* 28.5 unit prefixes: MIN / MAX / AVG compare across them and are printed in the unit of the reading */
        meter_reset();
        dmm_range = 0;
        settle("199.9", " mV");
        feed("199.9", " mV", 300);
        dmm_range = 1;                                   /* the chip changes range: nothing starts again */
        feed("0.2001", " V", 300);
        sys_pass(300);
        CHECK(MM.n == 2 && MM.min == 199900000ll && MM.max == 200100000ll && !strcmp(stat(0), "0.1999") && !strcmp(stat(1), "0.2000") &&
              !strcmp(stat(2), "0.2001"), "mV then V: n %u, '%s' '%s' '%s'", (unsigned)MM.n, stat(0), stat(1), stat(2));
        dmm_range = 0;
        feed("199.8", " mV", 300);
        sys_pass(300);
        CHECK(MM.n == 3 && !strcmp(stat(0), "199.8") && !strcmp(stat(1), "199.9") && !strcmp(stat(2), "200.1") && text_anywhere("200mV"),
              "back in mV: '%s' '%s' '%s'", stat(0), stat(1), stat(2));
        meter_reset();
        dmm_func = 5;
        dmm_range = 0;
        settle("999.9", " " OHM);
        feed("999.9", " " OHM, 300);
        dmm_range = 1;
        feed("1.0002", " k" OHM, 300);
        sys_pass(300);
        CHECK(MM.n == 2 && !strcmp(stat(0), "0.9999") && !strcmp(stat(2), "1.0002") && !strcmp(stat(1), "1.0001") && text_anywhere("OHM"),
              "Ohm then kOhm: '%s' '%s' '%s'", stat(0), stat(1), stat(2));
        {
            unsigned hdr = 0, unit = 0, scale = 0;       /* the Omega: after the range in the header, after the k of the unit, after the full scale */
            for (unsigned k = 0; k < n_draws && k < MAXD; k++)
                if (!strcmp(drawn[k], OHM)) {
                    hdr += drawn_y[k] == 4 && drawn_font[k] == 1;
                    unit += drawn_y[k] == MM_UNIT_Y && drawn_font[k] == 4;
                    scale += drawn_y[k] == MM_SC_Y && drawn_font[k] == 1;
                }
            CHECK(hdr == 1 && unit == 1 && scale == 1 && text_anywhere("2k") && !strcmp(text_at(MM_UNIT_X, MM_UNIT_Y), "k"), "the Omega: header %u, unit %u, scale %u", hdr,
                  unit, scale);
        }
        dmm_range = 4;
        feed("1.234", " M" OHM, 300);
        sys_pass(300);
        CHECK(MM.n == 3 && MM.min == 999900ll && MM.max == 1234000000ll && !strcmp(stat(0), "0.001") && !strcmp(stat(2), "1.234"),
              "MOhm: min %lld, '%s' .. '%s'", (long long)MM.min, stat(0), stat(2));
        dmm_range = 0;
        feed("150.00", " " OHM, 300);
        sys_pass(300);
        CHECK(!strcmp(stat(0), "150.00") && !strcmp(stat(2), "1234000") && layout_faults("Ohm with a MOhm maximum") == 0, "back in Ohm: '%s' .. '%s'", stat(0), stat(2));
        meter_reset();
        dmm_func = 4;
        dmm_range = 2;
        settle("950.0", " nF");
        feed("950.0", " nF", 300);
        dmm_range = 3;
        feed("1.020", " uF", 300);
        sys_pass(300);
        CHECK(MM.n == 2 && MM.min == 9500000ll && MM.max == 10200000ll && !strcmp(stat(0), "0.950") && !strcmp(stat(1), "0.985") && !strcmp(stat(2), "1.020") &&
              text_anywhere("CAP"), "nF then uF: '%s' '%s' '%s'", stat(0), stat(1), stat(2));

        /* 28.6 what starts the numbers again: another function, V <-> mV, A <-> mA, REL; not a range, not auto / manual */
        meter_reset();
        settle("1.000", " V");
        feed("1.000", " V", 300);
        feed("2.000", " V", 300);
        dmm_range = 3;
        dmm_auto = 0;
        feed("003.00", " V", 300);
        CHECK(MM.n == 3 && MM.max == 3000000000ll, "another range, manual: n %u", (unsigned)MM.n);
        dmm_func = 1;                                    /* DC V -> AC V */
        feed("0.500", " V", 300);
        CHECK(MM.n == 0 && MM.func == 1, "another function: n %u", (unsigned)MM.n);
        feed("0.600", " V", 300);
        feed("0.700", " V", 300);
        sys_pass(300);
        CHECK(MM.n == 1 && MM.min == 700000000ll && !strcmp(stat(3), "1") && text_anywhere("AC V") && text_anywhere("MAN"), "after the new function has settled: n %u",
              (unsigned)MM.n);
        dmm_vsel = 0;                                    /* the mV function */
        feed("100.00", " mV", 300);
        settle("100.00", " mV");
        sys_pass(300);
        CHECK(MM.n == 1 && MM.min == 100000000ll && text_anywhere("AC mV") && text_anywhere("200mV") && !text_anywhere("200V"),
              "V -> mV (its one range, whatever the range index says): n %u, min %lld", (unsigned)MM.n, (long long)MM.min);
        dmm_rel = 1;
        strcpy(dmm_rel_text, "100.00 mV");
        feed("000.02", " mV", 300);
        settle("000.02", " mV");
        sys_pass(300);
        CHECK(MM.n == 1 && MM.max == 20000ll && text_anywhere("REL") && !strcmp(side_line(0), "100.00") && !strcmp(side_line(1), "mV"), "REL on: n %u, max %lld, reference '%s' '%s'",
              (unsigned)MM.n, (long long)MM.max, side_line(0), side_line(1));
        dmm_rel = 0;
        feed("100.02", " mV", 300);
        CHECK(MM.n == 0, "REL off: n %u", (unsigned)MM.n);
        dmm_func = 7;
        dmm_asel = 2;
        feed("1.000", " A", 300);
        settle("1.000", " A");
        CHECK(MM.n == 1 && MM.func == 7, "DC A: n %u", (unsigned)MM.n);
        dmm_asel = 1;
        feed("100.00", " mA", 300);
        CHECK(MM.n == 0, "A -> mA: n %u", (unsigned)MM.n);

        /* 28.7 hold: the reading on screen stands still, and so do the statistics (as on a meter whose
         * MIN / MAX recording pauses with HOLD; the chip is given HOLD too, so its frames repeat) */
        meter_reset();
        settle("5.000", " V");
        feed("5.000", " V", 300);
        feed("5.100", " V", 300);
        tap(18);                                         /* Run/Stop: the stock handler sets hold */
        CHECK(dmm_hold == 1 && MM.n == 2, "Run/Stop: hold %u, n %u", dmm_hold, (unsigned)MM.n);
        feed("9.999", " V", 300);
        feed("9.998", " V", 300);
        sys_pass(300);
        CHECK(MM.n == 2 && MM.max == 5100000000ll && !strcmp(MM.val, "5.100") && text_anywhere("HOLD") && !strcmp(stat(2), "5.100") && dmm_frame == 0,
              "during hold: n %u, shown '%s', MAX '%s'", (unsigned)MM.n, MM.val, stat(2));
        tap(18);
        feed("5.200", " V", 300);
        sys_pass(300);
        CHECK(dmm_hold == 0 && MM.n == 3 && MM.max == 5200000000ll && !strcmp(MM.val, "5.200") && !text_anywhere("HOLD"), "after hold: n %u, shown '%s'", (unsigned)MM.n, MM.val);

        /* 28.8 the keys the stock multimeter handler leaves alone. An arrow opens the METER list; up / down
         * move, right / left change, Back closes; Reset statistics is its first row. */
        CHECK(!meter_listed() && !(MM.menu.flags & MENU_OPEN), "a list before any key");
        tap(8);                                          /* Back with no list: nothing */
        sys_pass(30);
        CHECK(!meter_listed() && !(MM.menu.flags & MENU_OPEN) && !S.logging, "Back opened a list");
        deckey(8);
        CHECK(!meter_listed() && !(MM.menu.flags & MENU_OPEN) && !S.logging, "`:DECode KEY 8` opened a list");
        tap(12);
        CHECK((MM.menu.flags & MENU_OPEN) && MM.menu.sel == 0 && meter_listed() && MM.n == 3 && n_dmm_keys, "down arrow: list %s, row %u, n %u",
              MM.menu.flags & MENU_OPEN ? "open" : "closed", MM.menu.sel, (unsigned)MM.n);
        CHECK(MM_MENU.nrows == MR_ROWS && !strcmp(MM_MENU.label(MR_RESET), "Reset statistics") && !strcmp(lv(&MM_MENU, MR_RESET), ">") &&
              !strcmp(lv(&MM_MENU, MR_LOG), "<off>") && !strcmp(lv(&MM_MENU, MR_IV), "1 s") && !strcmp(lv(&MM_MENU, MR_SPAN), "10 min") &&
              !strcmp(lv(&MM_MENU, MR_SENSOR), "Off") && !strcmp(lv(&MM_MENU, MR_SCREEN), "New"), "the rows: %s | %s | %s | %s | %s | %s", lv(&MM_MENU, 0),
              lv(&MM_MENU, 1), lv(&MM_MENU, 2), lv(&MM_MENU, 3), lv(&MM_MENU, 4), lv(&MM_MENU, 5));
        for (unsigned r = 0; r < MR_ROWS; r++)           /* label and value side by side in the side panel, in the real font */
            CHECK(lv(&MM_MENU, r)[0] == '<' || f_text_width(MM_MENU.label(r), 0) + f_text_width(lv(&MM_MENU, r), 0) + 8 <= 162, "row %u '%s' '%s' is too wide", r,
                  MM_MENU.label(r), lv(&MM_MENU, r));
        tap(12);
        tap(12);
        CHECK(MM.menu.sel == 2, "two more: row %u", MM.menu.sel);
        tap(11);
        tap(11);
        tap(11);
        CHECK(MM.menu.sel == 0 && MM.n == 3, "up: row %u", MM.menu.sel);
        tap(14);                                         /* right on Reset statistics */
        CHECK(MM.n == 0 && (MM.menu.flags & MENU_OPEN), "Reset statistics: n %u", (unsigned)MM.n);
        feed("5.300", " V", 300);                        /* (a reset is no new function: the next reading counts) */
        CHECK(MM.n == 1 && MM.min == 5300000000ll, "after the reset: n %u", (unsigned)MM.n);
        tap(13);                                         /* left does not reset */
        CHECK(MM.n == 1, "left on Reset statistics: n %u", (unsigned)MM.n);
        tap(8);
        sys_pass(30);
        CHECK(!(MM.menu.flags & MENU_OPEN) && !meter_listed() && MM.n == 1, "Back: list %s", MM.menu.flags & MENU_OPEN ? "open" : "closed");
        /* the arrow that opens the list does nothing else, however long it is held */
        phys_key = 14;
        wait_ms(3000);
        CHECK((MM.menu.flags & MENU_OPEN) && MM.menu.sel == 0 && MM.n == 1, "right held from a closed list: n %u, row %u", (unsigned)MM.n, MM.menu.sel);
        phys_key = 0;
        wait_ms(90);
        tap(8);
        phys_key = 12;
        wait_ms(3000);
        CHECK((MM.menu.flags & MENU_OPEN) && MM.menu.sel == 0, "down held from a closed list: row %u", MM.menu.sel);
        phys_key = 0;
        wait_ms(90);
        phys_key = 12;                                   /* down held: the selection runs on; right held: one change */
        wait_ms(1500);
        phys_key = 0;
        wait_ms(90);
        CHECK(MM.menu.sel >= 5, "down held: row %u", MM.menu.sel);
        while (MM.menu.sel < MR_ROWS - 1)
            tap(12);
        tap(12);                                         /* the last row is the end; the window of eight rows has followed */
        tap(12);
        CHECK(MM.menu.sel == MR_ROWS - 1 && MM.menu.top == MR_ROWS - MENU_VISIBLE_ROWS && (MM.menu.flags & MENU_OPEN) && meter_listed() && text_anywhere("Save key") &&
              !text_anywhere("Reset statistics"), "down at the last row: row %u, first %u", MM.menu.sel, MM.menu.top);
        tap(11);
        CHECK(MM.menu.sel == MR_ROWS - 2 && MM.menu.top == MR_ROWS - MENU_VISIBLE_ROWS, "up from there: row %u, first %u", MM.menu.sel, MM.menu.top);
        for (int k = 0; k < 7; k++)                      /* past the top of the window: it follows, a row at a time, and the list stays */
            tap(11);
        CHECK(MM.menu.sel == MR_ROWS - 9 && MM.menu.top == MR_ROWS - 9 && (MM.menu.flags & MENU_OPEN) && meter_listed() && text_anywhere("Log interval") &&
              !text_anywhere("Save key"), "seven rows up: row %u, first %u, list %s", MM.menu.sel, MM.menu.top, MM.menu.flags & MENU_OPEN ? "open" : "closed");
        while (MM.menu.sel)
            tap(11);
        tap(11);
        sys_pass(30);
        CHECK(MM.menu.sel == 0 && MM.menu.top == 0 && text_anywhere("Reset statistics") && !text_anywhere("Save key"), "up to the first row: first %u", MM.menu.top);
        while (MM.menu.sel < 6)
            tap(12);
        while (MM.menu.sel > MR_SPAN)
            tap(11);
        phys_key = 14;
        wait_ms(2000);
        phys_key = 0;
        wait_ms(90);
        CHECK(!strcmp(lv(&MM_MENU, MR_SPAN), "1 h") && MM.menu.sel == MR_SPAN, "right held 2 s on Trend span: %s", lv(&MM_MENU, MR_SPAN));
        phys_key = 13;
        wait_ms(2100);
        phys_key = 0;
        wait_ms(90);
        CHECK(!strcmp(lv(&MM_MENU, MR_SPAN), "10 min") && f_set_meter == 0, "left held 2.1 s: %s", lv(&MM_MENU, MR_SPAN));
        tap(11);
        tap(14);
        CHECK(!strcmp(lv(&MM_MENU, MR_IV), "10 s") && f_set_meter != 1 && MM.menu.sel == MR_IV, "right on Log interval: %s", lv(&MM_MENU, MR_IV));
        tap(13);
        CHECK(!strcmp(lv(&MM_MENU, MR_IV), "1 s"), "left: %s", lv(&MM_MENU, MR_IV));
        /* the list stays past the Menu Time (the user 2026-12-05: it closed while sensors were picked): Back closes it */
        wait_ms(10500);
        CHECK(MM.menu.flags & MENU_OPEN, "the list closed by itself");
        tap(8);
        CHECK(!(MM.menu.flags & MENU_OPEN) && !meter_listed(), "Back did not close the list");
        /* the same keys over USB: one step each, and no key of the panel is needed */
        deckey(12);
        CHECK((MM.menu.flags & MENU_OPEN) && MM.menu.sel == 0, "`:DECode KEY 12`: list %s", MM.menu.flags & MENU_OPEN ? "open" : "closed");
        deckey(12);
        deckey(12);
        deckey(12);
        deckey(12);
        deckey(12);                                      /* (Log interval is the sixth row since Sensor, Limit alarm (2026-12-04) and Voltage
                                                          * warning (2026-12-06) came) */
        CHECK(MM.menu.sel == MR_IV, "five more: row %u", MM.menu.sel);
        deckey(14);
        CHECK(!strcmp(lv(&MM_MENU, MR_IV), "10 s"), "`:DECode KEY 14` on Log interval: %s", lv(&MM_MENU, MR_IV));
        deckey(14);
        deckey(14);
        CHECK(!strcmp(lv(&MM_MENU, MR_IV), "1 s"), "... round: %s", lv(&MM_MENU, MR_IV));
        {
            static const int other[] = {1, 3, 4, 6, 7, 15, 16, 17};     /* (2 asks for its confirmation, 5 and 18 are the stock handler's to act on) */
            for (unsigned k = 0; k < sizeof other / sizeof other[0]; k++)
                deckey(other[k]);
            CHECK(!strcmp(lv(&MM_MENU, MR_IV), "1 s") && MM.menu.sel == MR_IV && (MM.menu.flags & MENU_OPEN) && !S.logging && MM.n == 1,
                  "a key that is not ours, over USB, with the list open: interval %s, row %u", lv(&MM_MENU, MR_IV), MM.menu.sel);
        }
        deckey(8);
        CHECK(!(MM.menu.flags & MENU_OPEN), "`:DECode KEY 8`: the list stayed");
        /* a stock confirmation (F2 for the current input) is the stock firmware's: no key of ours meanwhile */
        tap(2);
        CHECK(f_confirm == 0x11 && f_popup_on == 1 && f_popup == 0x1A, "F2: confirmation %02X, popup %u/%02X", f_confirm, f_popup_on, f_popup);
        sys_pass(30);
        CHECK(text_anywhere("Please make sure to connect correctly") && text_anywhere("Press <F2> to execute") && text_anywhere("otherwise press the Return key") &&
              text_anywhere("DC V"), "the confirmation is not on the meter screen");
        deckey(12);
        CHECK(!(MM.menu.flags & MENU_OPEN) && f_confirm == 0x11, "an arrow during the confirmation opened the list");
        f_confirm = 0;
        f_popup_clear();

        /* 28.9 the list's own rows */
        meter_reset();
        sys_pass(30);
        meter_menu_to(MR_SPAN);
        deckey(14);
        CHECK(!strcmp(lv(&MM_MENU, MR_SPAN), "1 h"), "Trend span right: %s", lv(&MM_MENU, MR_SPAN));
        deckey(14);
        CHECK(!strcmp(lv(&MM_MENU, MR_SPAN), "8 h"), "... %s", lv(&MM_MENU, MR_SPAN));
        deckey(14);
        CHECK(!strcmp(lv(&MM_MENU, MR_SPAN), "1 min"), "... %s", lv(&MM_MENU, MR_SPAN));
        deckey(14);
        CHECK(!strcmp(lv(&MM_MENU, MR_SPAN), "4 min"), "... %s", lv(&MM_MENU, MR_SPAN));
        deckey(13);
        deckey(13);
        deckey(14);
        deckey(14);
        deckey(14);
        CHECK(!strcmp(lv(&MM_MENU, MR_SPAN), "10 min") && f_set_meter == 0, "... and back: %s, byte %02X", lv(&MM_MENU, MR_SPAN), f_set_meter);
        /* (the "Thermocouple K" switch became the Sensor row: section 40.8) */
        meter_menu_to(MR_LOG);
        deckey(14);
        CHECK(S.logging == 1 && !strcmp(lv(&MM_MENU, MR_LOG), "<on>"), "Log to file: %u", S.logging);
        deckey(14);
        CHECK(S.logging == 0, "... off: %u", S.logging);
        for (unsigned r = MR_K_RANGE; r < MR_ROWS; r++) {    /* the rows that only say which key does what */
            uint8_t keep = f_set_meter;
            meter_menu_to(r);
            deckey(14);
            deckey(13);
            CHECK(f_set_meter == keep && !S.logging && (MM.menu.flags & MENU_OPEN) && lv(&MM_MENU, r)[0] && MM_MENU.label(r)[0], "row %u changed something", r);
        }
        CHECK(!strcmp(lv(&MM_MENU, MR_K_RANGE), "Measure key") && !strcmp(lv(&MM_MENU, MR_K_AUTO), "Auto key") && !strcmp(lv(&MM_MENU, MR_K_REL), "Trigger key") &&
              !strcmp(lv(&MM_MENU, MR_K_HOLD), "Run/Stop key") && !strcmp(lv(&MM_MENU, MR_K_LOG), "Save key"), "the key legend");
        meter_menu_to(MR_SCREEN);
        {
            uint32_t n = MM.n;                           /* by a key of the panel, with a frame of the chip in the same pass: that frame is not ours any more */
            rd("7.777", " V");
            tap(14);
            CHECK(f_set_meter == 1 && !meter_on() && dmm_frame == 2 && MM.n == n && !(MM.menu.flags & MENU_OPEN), "Meter screen right, on the panel: byte %02X, frame word %u, n %u -> %u",
                  f_set_meter, (unsigned)dmm_frame, (unsigned)n, (unsigned)MM.n);
            f_set_meter = 0;
            sys_pass(30);
            meter_menu_to(MR_SCREEN);
        }
        deckey(14);                                      /* Meter screen -> Stock: the list goes with the screen */
        CHECK(f_set_meter == 1 && !meter_on(), "Meter screen right: byte %02X", f_set_meter);
        sys_pass(30);
        CHECK(!meter_listed() && !n_draws, "Stock: %u texts drawn", n_draws);
        deckey(14);
        deckey(12);
        CHECK(f_set_meter == 1 && !n_draws, "Stock: a key of ours did something");

        /* 28.10 the Save key starts and stops the log; held for the stock screenshot (3.5 s) it does not */
        meter_reset();
        sys_pass(30);
        tap(10);
        CHECK(S.logging == 1, "Save: logging %u", S.logging);
        tap(10);
        CHECK(S.logging == 0, "Save again: logging %u", S.logging);
        phys_key = 10;
        wait_ms(3600);
        phys_key = 0;
        wait_ms(90);
        CHECK(S.logging == 0, "Save held 3.6 s: logging %u", S.logging);
        deckey(10);
        CHECK(S.logging == 1, "`:DECode KEY 10`: logging %u", S.logging);
        deckey(10);
        tap(6);                                          /* CH, Hori: not ours */
        tap(7);
        CHECK(S.logging == 0 && !(MM.menu.flags & MENU_OPEN), "CH / Hori did something");
        phys_key = 10;                                   /* Save down, and an arrow before it is let go: the latch goes from one key to the other */
        sys_pass(30);
        sys_pass(30);
        phys_key = 12;
        sys_pass(30);
        sys_pass(30);
        phys_key = 0;
        wait_ms(90);
        CHECK(S.logging == 0 && (MM.menu.flags & MENU_OPEN), "Save, then an arrow without letting go: logging %u", S.logging);
        tap(8);

        /* 28.11 the charge counter: DC current only, trapezoids between readings that are valid and at most
         * 2 s apart */
        meter_reset();
        dmm_func = 7;
        dmm_asel = 2;
        dmm_range = 2;
        settle("1.000", " A");
        feed("1.000", " A", 300);                        /* the first reading: nothing to join it to */
        CHECK(MM.charge == 0 && MM.n == 1, "first reading: charge %lld", (long long)MM.charge);
        for (int k = 0; k < 12000; k++)                  /* one hour at 1 A */
            feed("1.000", " A", 300);
        sys_pass(300);
        CHECK(MM.charge == 3600000000000000ll && !strcmp(side_line(0), "1.000") && !strcmp(side_line(1), "Ah") && text_anywhere("DC A") && text_anywhere("10A"),
              "1 A for an hour: %lld nA ms, shown '%s' '%s'", (long long)MM.charge, side_line(0), side_line(1));
        {
            int64_t c = MM.charge;
            feed("1.000", " A", 2001);                   /* (0.6 s after the last one; the next comes 2.001 s later) */
            CHECK(MM.charge == c + 600ll * 1000000000ll, "0.6 s apart: %lld", (long long)(MM.charge - c));
            c = MM.charge;
            feed("1.000", " A", 2000);                   /* no reading for more than 2 s: nothing is made up for the gap */
            CHECK(MM.charge == c, "a gap of 2.001 s was counted: %lld", (long long)(MM.charge - c));
            feed("1.000", " A", 300);                    /* exactly 2.000 s after the last: joined */
            CHECK(MM.charge == c + 2000ll * 1000000000ll, "readings 2.000 s apart: %lld", (long long)(MM.charge - c));
            c = MM.charge;
            feed("OL", "", 300);                         /* overload: the counter waits, and does not bridge it */
            feed("1.000", " A", 300);
            CHECK(MM.charge == c, "across an overload: %lld", (long long)(MM.charge - c));
            feed("3.000", " A", 300);                    /* a trapezoid: (1 + 3) / 2 A for 0.3 s */
            CHECK(MM.charge == c + 600ll * 1000000000ll, "1 A then 3 A: %lld", (long long)(MM.charge - c));
            c = MM.charge;
            tap(18);                                     /* hold */
            feed("3.000", " A", 300);
            feed("3.000", " A", 300);
            tap(18);
            feed("3.000", " A", 300);
            CHECK(MM.charge == c, "across hold: %lld", (long long)(MM.charge - c));
            feed("3.000", " A", 30);
            c = MM.charge;
            tap(18);                                     /* a hold so short that no frame came during it: not bridged either */
            tap(18);
            feed("3.000", " A", 300);
            CHECK(MM.charge == c && dmm_hold == 0, "across a short hold: %lld", (long long)(MM.charge - c));
            feed("-2.000", " A", 300);                   /* signed: (3 - 2) / 2 A for 0.3 s, then -2 A */
            feed("-2.000", " A", 300);
            CHECK(MM.charge == c + 150ll * 1000000000ll - 600ll * 1000000000ll, "negative current: %lld", (long long)(MM.charge - c));
        }
        {
            unsigned filled = 0;
            for (unsigned k = 0; k < MM_COLS; k++)
                filled += MT.col[k].lo <= MT.col[k].hi;
            CHECK(filled >= 200, "an hour of readings: %u trend columns", filled);
            deckey(12);                                  /* Reset statistics clears the charge and the trend too */
            deckey(14);
            deckey(8);
            filled = 0;
            for (unsigned k = 0; k < MM_COLS; k++)
                filled += MT.col[k].lo <= MT.col[k].hi;
            CHECK(MM.charge == 0 && MM.n == 0 && filled == 0, "reset: charge %lld, %u trend columns", (long long)MM.charge, filled);
        }
        dmm_asel = 1;                                    /* the mA function: 100 mA for 36 s = 1 mAh */
        dmm_range = 0;
        feed("100.00", " mA", 300);
        settle("100.00", " mA");
        for (int k = 0; k < 120; k++)
            feed("100.00", " mA", 300);
        sys_pass(300);
        CHECK(MM.charge == 3600000000000ll && !strcmp(side_line(0), "1.000") && !strcmp(side_line(1), "mAh") && text_anywhere("DC mA") && text_anywhere("200mA"),
              "100 mA for 36 s: %lld, shown '%s' '%s'", (long long)MM.charge, side_line(0), side_line(1));
        dmm_func = 6;                                    /* AC current: no charge */
        feed("100.00", " mA", 300);
        settle("100.00", " mA");
        for (int k = 0; k < 20; k++)
            feed("100.00", " mA", 300);
        sys_pass(300);
        CHECK(MM.charge == 0 && MM.n == 21 && !side_line(0)[0] && !side_line(1)[0] && !text_anywhere("mAh") && text_anywhere("AC mA"), "AC current: charge %lld, n %u, shown '%s'",
              (long long)MM.charge, (unsigned)MM.n, side_line(0));
        {
            char t[24];
            static const struct { int64_t c; const char *want; } q[] = {
                {0, "0.000mAh"}, {3600000000000ll, "1.000mAh"}, {-3600000000000ll, "-1.000mAh"}, {44442000000000ll, "12.345mAh"},
                {359996400000000000ll / 1000, "99.999mAh"}, {360000000000000ll, "100.00mAh"}, {3599964000000000ll, "999.99mAh"},
                {3600000000000000ll, "1.000Ah"}, {-45000000000000000ll, "-12.500Ah"}, {1800000000ll, "0.001mAh"}, {1799000000ll, "0.000mAh"}};
            for (unsigned k = 0; k < sizeof q / sizeof q[0]; k++) {
                char *u = mm_put_charge(t, q[k].c);
                CHECK(!strcmp(t, q[k].want) && (!strcmp(u, "mAh") || !strcmp(u, "Ah")) && u > t && u[-1] >= '0' && u[-1] <= '9',
                      "mm_put_charge(%lld) = '%s', want '%s'", (long long)q[k].c, t, q[k].want);
            }
        }

        /* 28.12 the session log: a head line, then one row per interval with count, min, max and average */
        meter_reset();
        settle("12.000", " V");
        S.logging = 1;                                   /* Log to file on (the row of either list, or the Save key) */
        sys_pass(250);                                   /* the recording starts on this pass */
        CHECK(!strcmp(log_name, "1:/DMM.TXT") && n_log_open == 1 && !strcmp(log_text, "# DMM log, one row per 1 s\r\nt_s,function,n,min,max,avg,unit,flags\r\n"),
              "head of the log: file '%s', '%s'", log_name, log_text);
        feed("12.344", " V", 250);
        feed("12.388", " V", 250);
        feed("12.301", " V", 250);
        CHECK(count_str(log_text, "\r\n") == 2, "a row before its interval was over");
        feed("12.344", " V", 250);
        CHECK(count_str(log_text, "\r\n") == 3 && !strcmp(last_row(), "1,DCV,4,12.301000,12.388000,12.344250,V,"), "first row: '%s'", last_row());
        feed("OL", "", 250);
        feed("12.400", " V", 250);
        feed("12.400", " V", 250);
        feed("12.401", " V", 250);
        CHECK(!strcmp(last_row(), "2,DCV,3,12.400000,12.401000,12.400333,V,OL"), "second row: '%s'", last_row());
        for (int k = 0; k < 4; k++)
            feed("OL", "", 250);
        CHECK(!strcmp(last_row(), "3,DCV,0,,,,V,OL") && S.logged == 3, "a row with no reading: '%s', %u rows", last_row(), S.logged);
        sys_pass(30);
        CHECK(!strcmp(rec_text(), "00:00:03"), "the header's recording time: '%s'", rec_text());
        mfb = meter_frame();                             /* ... with its red square in front */
        {
            unsigned red;
            struct box hdr = {0, 0, MM_HDR_XR, MM_HDR_H - 1};
            struct box b = colour_box(mfb, MM_C_ALERT, hdr, &red);
            CHECK(red == 64 && b.x1 - b.x0 == 7 && b.y1 - b.y0 == 7 && b.x1 < MM_HDR_XR - (int)f_text_width("00:00:03", 1), "the recording mark: %u pixels at %d..%d", red,
                  b.x0, b.x1);
        }
        tap(18);                                         /* hold: the rows say so */
        for (int k = 0; k < 4; k++)
            feed("12.000", " V", 250);
        CHECK(strstr(last_row(), ",DCV,0,,,,V,hold") != 0 || strstr(last_row(), "V,hold") != 0, "a row during hold: '%s'", last_row());
        tap(18);
        for (int k = 0; k < 8; k++)
            feed("-0.250", " V", 250);
        CHECK(strstr(last_row(), ",DCV,4,-0.250000,-0.250000,-0.250000,V,") != 0, "negative row: '%s'", last_row());
        {
            unsigned dcv = count_str(log_text, ",DCV,"), closes = n_log_close;
            dmm_func = 5;                                /* another function: what was collected is written at once, under its own name */
            dmm_range = 1;
            feed("-0.250", " V", 250);
            CHECK(count_str(log_text, ",DCV,") == dcv + 1 && strstr(log_text, ",DCV,1,-0.250000,-0.250000,-0.250000,V,\r\n") != 0,
                  "the row of the old function: %u rows more, '%s'", count_str(log_text, ",DCV,") - dcv, last_row());
            feed("1.5000", " k" OHM, 250);
            CHECK(count_str(log_text, ",DCV,") == dcv + 1, "a second row of the old function");
            settle("1.5000", " k" OHM);
            for (int k = 0; k < 9; k++)
                feed("1.5000", " k" OHM, 250);
            CHECK(strstr(last_row(), ",R,") != 0 && strstr(last_row(), ",1500.000,1500.000,1500.000,Ohm,") != 0, "resistance row: '%s'", last_row());
            dmm_func = 4;
            dmm_range = 2;
            feed("22.34", " nF", 250);
            settle("22.34", " nF");
            for (int k = 0; k < 9; k++)
                feed("22.34", " nF", 250);
            CHECK(strstr(last_row(), ",C,") != 0 && strstr(last_row(), ",22.3400,22.3400,22.3400,nF,") != 0, "capacitance row: '%s'", last_row());
            dmm_func = 7;
            dmm_range = 0;
            dmm_asel = 1;
            feed("100.00", " mA", 250);
            settle("100.00", " mA");
            for (int k = 0; k < 9; k++)
                feed("100.00", " mA", 250);
            CHECK(strstr(last_row(), ",DCA,") != 0 && strstr(last_row(), ",0.100000,0.100000,0.100000,A,") != 0, "current row: '%s'", last_row());
            CHECK(n_log_close == closes && n_log_open == 1, "the file was reopened %u times, closed %u times", n_log_open - 1, n_log_close - closes);
            S.logging = 0;                               /* Log off closes the file */
            log_toggled();
            sys_pass(30);
            CHECK(n_log_close == closes + 1 && !rec_text()[0] && !(MM.flags & MM_F_REC), "Log off: %u closes", n_log_close - closes);
        }
        /* every line of the file is a comment, the column line, or a row of eight fields */
        {
            unsigned bad = 0, rows = 0;
            char line[160];
            for (const char *p = log_text; *p;) {
                const char *e = strstr(p, "\r\n");
                if (!e) {
                    bad++;
                    break;
                }
                snprintf(line, sizeof line, "%.*s", (int)(e - p), p);
                if (line[0] != '#' && strcmp(line, "t_s,function,n,min,max,avg,unit,flags")) {
                    rows++;
                    bad += count_str(line, ",") != 7 || strlen(line) >= sizeof MM.line - 2 || line[0] < '0' || line[0] > '9';
                }
                p = e + 2;
            }
            CHECK(!bad && rows >= 10, "the log file: %u bad lines, %u rows", bad, rows);
        }
        /* the interval */
        meter_reset();
        sys_pass(30);
        meter_menu_to(MR_IV);
        deckey(14);
        deckey(8);
        settle("1.000", " V");
        S.logging = 1;
        sys_pass(500);
        CHECK(strstr(log_text, "# DMM log, one row per 10 s\r\n") == log_text, "head for 10 s: '%s'", log_text);
        for (int k = 0; k < 19; k++)
            feed(k & 1 ? "1.002" : "1.000", " V", 500);
        CHECK(count_str(log_text, "\r\n") == 2, "10 s: a row after 9.5 s");
        feed("1.002", " V", 500);
        CHECK(count_str(log_text, "\r\n") == 3 && !strcmp(last_row(), "10,DCV,20,1.000000,1.002000,1.001000,V,"), "10 s row: '%s'", last_row());
        for (int k = 0; k < 20; k++)
            feed("1.000", " V", 500);
        CHECK(!strcmp(last_row(), "20,DCV,20,1.000000,1.000000,1.000000,V,"), "second 10 s row: '%s'", last_row());
        sys_pass(30);
        CHECK(!strcmp(rec_text(), "00:00:20"), "recording time after 20 s: '%s'", rec_text());
        meter_menu_to(MR_IV);                            /* another interval while the recording runs: a head line says so, the time goes on */
        deckey(13);
        deckey(8);
        CHECK(!strcmp(lv(&MM_MENU, MR_IV), "1 s"), "interval back to %s", lv(&MM_MENU, MR_IV));
        for (int k = 0; k < 6; k++)
            feed("1.000", " V", 500);
        {
            static const char head1[] = "# DMM log, one row per 1 s\r\nt_s,function,n,min,max,avg,unit,flags\r\n";
            const char *head = strstr(log_text, head1);
            CHECK(head && head > log_text && count_str(log_text, "# DMM log") == 2 && atoi(last_row()) >= 22 && atoi(last_row()) <= 25 &&
                  strstr(last_row(), ",DCV,2,1.000000,1.000000,1.000000,V,") != 0 && atoi(head + sizeof head1 - 1) == 21,
                  "after the change to 1 s: '%s'", last_row());
        }
        S.logging = 0;
        log_toggled();
        meter_reset();
        sys_pass(30);
        meter_menu_to(MR_IV);
        deckey(14);
        deckey(14);
        deckey(8);
        CHECK(!strcmp(lv(&MM_MENU, MR_IV), "1 min"), "interval: %s", lv(&MM_MENU, MR_IV));
        settle("1.000", " V");
        S.logging = 1;
        sys_pass(1000);
        for (int k = 0; k < 59; k++)
            feed("1.000", " V", 1000);
        CHECK(count_str(log_text, "\r\n") == 2 && strstr(log_text, "one row per 60 s") != 0, "1 min: a row after 59 s");
        feed("3.000", " V", 1000);
        CHECK(!strcmp(last_row(), "60,DCV,60,1.000000,3.000000,1.033333,V,"), "1 min row: '%s'", last_row());
        /* a main loop that stood still for several intervals: one row for what was collected, then on the grid again */
        {
            unsigned rows = count_str(log_text, "\r\n");
            sys_pass(200000);
            feed("1.000", " V", 1000);
            CHECK(count_str(log_text, "\r\n") == rows + 1 && !strcmp(last_row(), "240,DCV,1,1.000000,1.000000,1.000000,V,"), "after a pause of 200 s: %u rows, '%s'",
                  count_str(log_text, "\r\n") - rows, last_row());
            feed("1.000", " V", 1000);
            feed("1.000", " V", 1000);
            CHECK(count_str(log_text, "\r\n") == rows + 1, "... and %u more in the two passes after it", count_str(log_text, "\r\n") - rows - 1);
            for (int k = 0; k < 129; k++)
                feed("1.000", " V", 1000);
            const char *row = last_row();
            unsigned t = (unsigned)atoi(row);
            CHECK(t % 60 == 0 && t >= 300 && strstr(row, ",DCV,60,") != 0, "after the pause: '%s'", row);
        }
        /* recording time past an hour */
        MM.rec_t0 = f_ms - (3600u * 27u + 60u * 5u + 9u) * 1000u;
        sys_pass(30);
        sys_pass(30);
        CHECK(!strcmp(rec_text(), "27:05:09"), "recording time of 27 h: '%s'", rec_text());
        MM.rec_t0 = f_ms - (3600u * 123u + 60u * 45u + 59u) * 1000u;
        sys_pass(30);
        CHECK(!strcmp(rec_text(), "123h45m"), "recording time of 123 h: '%s'", rec_text());
        /* a file that cannot be opened: no rows, and the header says so; the statistics go on */
        meter_reset();
        settle("1.000", " V");
        f_open_fail = 5;
        S.logging = 1;
        for (int k = 0; k < 8; k++)
            feed("1.000", " V", 500);
        sys_pass(30);
        CHECK(log_len == 0 && S.log_err == 5 && !strcmp(rec_text(), "file error") && MM.n == 8, "open fails: %u bytes, error %u, n %u, header '%s'", log_len,
              S.log_err, (unsigned)MM.n, rec_text());
        f_open_fail = 0;                                 /* the drive is back: the next row opens the file, with its head line first */
        for (int k = 0; k < 3; k++)
            feed("1.000", " V", 500);
        sys_pass(30);
        CHECK(strstr(log_text, "# DMM log, one row per 1 s\r\nt_s,function,n,min,max,avg,unit,flags\r\n") == log_text && count_str(log_text, ",DCV,") >= 1 &&
              S.log_err == 0 && rec_text()[0] == '0', "after the error: '%s', header '%s'", log_text, rec_text());
        f_open_fail = 0;
        S.logging = 0;
        log_toggled();
        /* leaving the multimeter closes the file; coming back opens it again with a new head line */
        meter_reset();
        settle("1.000", " V");
        S.logging = 1;
        for (int k = 0; k < 5; k++)
            feed("1.000", " V", 500);
        {
            unsigned closes = n_log_close, opens = n_log_open;
            f_mode = 0;
            f_menu_cur = 4;
            f_menu_visible = 0;
            sys_pass(500);
            CHECK(n_log_close == closes + 1 && S.log_open == 0, "scope mode: %u closes", n_log_close - closes);
            f_mode = 2;
            f_menu_cur = 7;
            f_menu_visible = 1;
            for (int k = 0; k < 5; k++)
                feed("1.000", " V", 500);
            CHECK(n_log_open == opens + 1 && count_str(log_text, "# DMM log") == 2 && count_str(log_text, "t_s,function") == 2, "back: %u opens, %u head lines",
                  n_log_open - opens, count_str(log_text, "# DMM log"));
        }
        S.logging = 0;
        log_toggled();

        /* 28.13 the trend: one column per 2.5 s (span 10 min), each with the lowest and highest reading */
        meter_reset();
        settle("1.000", " V");
        {
            uint32_t t0 = MT.t_t0;
            unsigned h0 = MT.t_head;
            feed("1.000", " V", 500);
            feed("1.500", " V", 500);
            feed("0.800", " V", 500);
            CHECK(MT.t_head == h0 && MT.col[h0].lo == 800000 && MT.col[h0].hi == 1500000, "first column: head %u, %d..%d", MT.t_head, (int)MT.col[h0].lo,
                  (int)MT.col[h0].hi);
            while (f_ms - t0 < 2500)
                sys_pass(100);
            feed("2.000", " V", 100);
            CHECK(MT.t_head == (h0 + 1) % MM_COLS && MT.col[MT.t_head].lo == 2000000 && MT.col[MT.t_head].hi == 2000000 && MT.col[h0].hi == 1500000,
                  "second column: head %u, %d..%d", MT.t_head, (int)MT.col[MT.t_head].lo, (int)MT.col[MT.t_head].hi);
            sys_pass(5200);                              /* two columns with no reading */
            feed("1.200", " V", 100);
            CHECK(MT.t_head == (h0 + 3) % MM_COLS && MT.col[(h0 + 2) % MM_COLS].lo > MT.col[(h0 + 2) % MM_COLS].hi && MT.col[MT.t_head].lo == 1200000,
                  "after a pause of two columns: head %u", MT.t_head);
        }
        /* drawn: the newest column at the right edge of the plot, the range of the plot beside it, no text in it */
        mfb = meter_frame();
        {
            unsigned cnt, c1, c2;
            struct box plot = {MM_TR_X0 + 1, MM_TR_Y0 + 1, MM_TR_X1 - 1, MM_TR_Y1 - 1};
            struct box b = colour_box(mfb, MM_C_TEXT, plot, &cnt);
            struct box newest = {MM_TR_X1 - 1, plot.y0, MM_TR_X1 - 1, plot.y1}, empty = {MM_TR_X1 - 2, plot.y0, MM_TR_X1 - 3 + 1, plot.y1};
            colour_box(mfb, MM_C_TEXT, newest, &c1);
            colour_box(mfb, MM_C_TEXT, empty, &c2);
            CHECK(cnt > 0 && b.x1 == MM_TR_X1 - 1 && b.x0 == MM_TR_X1 - 4 && c1 >= 1 && c2 == 0 && b.y0 == plot.y0 && b.y1 == plot.y1,
                  "trend columns: %u pixels in %d..%d, %d..%d; newest %u, the empty one %u", cnt, b.x0, b.x1, b.y0, b.y1, c1, c2);
            CHECK(text_anywhere("2.000V") && text_anywhere("0.800V") && text_anywhere("10 min") && layout_faults("trend") == 0, "the plot's range and span beside it");
        }
        /* a steady reading is a line in the middle of the plot, which is eight steps of its last digit high */
        meter_reset();
        settle("1.000", " V");
        for (int k = 0; k < 10; k++)
            feed("1.000", " V", 2500);
        mfb = meter_frame();
        {
            unsigned cnt;
            struct box plot = {MM_TR_X0 + 1, MM_TR_Y0 + 1, MM_TR_X1 - 1, MM_TR_Y1 - 1};
            struct box b = colour_box(mfb, MM_C_TEXT, plot, &cnt);
            CHECK(cnt == 10 && b.y0 == b.y1 && b.y0 == plot.y1 - (plot.y1 - plot.y0) / 2 && b.x1 == plot.x1 && b.x0 == plot.x1 - 9 &&
                  !strcmp(text_at(MM_ST_X0, MM_TR_Y0 - 2), "1.004V") && !strcmp(text_at(MM_ST_X0, MM_TR_Y1 - 13), "0.996V"),
                  "a steady reading: %u pixels in rows %d..%d, range '%s' .. '%s'", cnt, b.y0, b.y1, text_at(MM_ST_X0, MM_TR_Y1 - 13), text_at(MM_ST_X0, MM_TR_Y0 - 2));
        }
        /* another span starts the trend again; so does a pause as long as the span */
        feed("1.200", " V", 100);
        meter_menu_to(MR_SPAN);
        deckey(13);
        deckey(8);
        {
            unsigned filled = 0;
            for (unsigned k = 0; k < MM_COLS; k++)
                filled += MT.col[k].lo <= MT.col[k].hi;
            CHECK(!strcmp(lv(&MM_MENU, MR_SPAN), "4 min") && filled == 0, "span 4 min: %u columns kept", filled);
            for (int k = 0; k < 30; k++)
                feed("1.000", " V", 100);
            filled = 0;
            for (unsigned k = 0; k < MM_COLS; k++)
                filled += MT.col[k].lo <= MT.col[k].hi;
            CHECK(filled >= 3 && filled <= 4, "1 s columns: %u filled after 3 s", filled);
            sys_pass(240000);
            sys_pass(30);
            filled = 0;
            for (unsigned k = 0; k < MM_COLS; k++)
                filled += MT.col[k].lo <= MT.col[k].hi;
            CHECK(filled == 0 && MM.n == 41, "after 4 min without a pass: %u columns, n %u", filled, (unsigned)MM.n);
            for (int k = 0; k < 35; k++)
                feed("1.000", " V", 100);
            CHECK(MT.t_head >= 3 && MT.t_head <= 4, "3.5 s later: column %u", MT.t_head);
            sys_pass(1000u * (MM_COLS * 5 + 7));         /* five spans and seven columns */
            sys_pass(30);
            CHECK(MT.t_head == 0 && MT.t_t0 == f_ms - 30, "after five spans without a pass: column %u", MT.t_head);
        }
        /* a full trend: every column of the plot has its pixel, none outside */
        meter_reset();
        settle("1.000", " V");
        for (int k = 0; k < 300; k++)
            feed(k % 7 ? "1.000" : "1.010", " V", 2500);
        mfb = meter_frame();
        {
            unsigned cnt, cols = 0;
            struct box plot = {MM_TR_X0 + 1, MM_TR_Y0 + 1, MM_TR_X1 - 1, MM_TR_Y1 - 1}, all = {0, MM_TR_Y0 - 1, 319, MM_TR_Y1 + 1};
            struct box b = colour_box(mfb, MM_C_TEXT, all, &cnt);
            for (int x = plot.x0; x <= plot.x1; x++) {
                unsigned c;
                struct box col = {x, plot.y0, x, plot.y1};
                colour_box(mfb, MM_C_TEXT, col, &c);
                cols += c > 0;
            }
            CHECK(cols == MM_COLS && MM_TR_X1 - MM_TR_X0 - 1 == MM_COLS && b.x0 == plot.x0 && b.x1 == plot.x1 && b.y0 >= plot.y0 && b.y1 <= plot.y1,
                  "full trend: %u columns drawn, pixels in %d..%d, %d..%d", cols, b.x0, b.x1, b.y0, b.y1);
            sys_pass(7600);                              /* three columns without a reading, then one with */
            feed("1.000", " V", 100);
            mfb = meter_frame();
            struct box skipped = {MM_TR_X1 - 4, plot.y0, MM_TR_X1 - 2, plot.y1}, newest = {MM_TR_X1 - 1, plot.y0, MM_TR_X1 - 1, plot.y1},
                       before = {MM_TR_X1 - 5, plot.y0, MM_TR_X1 - 5, plot.y1};
            unsigned c0, c1, c2;
            colour_box(mfb, MM_C_TEXT, skipped, &c0);
            colour_box(mfb, MM_C_TEXT, newest, &c1);
            colour_box(mfb, MM_C_TEXT, before, &c2);
            CHECK(c0 == 0 && c1 >= 1 && c2 >= 1, "columns of a ring that has gone round: %u pixels in three without a reading, %u and %u beside them", c0, c1, c2);
        }

        /* a reading on the move is a line: a column is joined to the one after it in time, but nothing is
         * drawn across a column that has no reading */
        meter_reset();
        settle("1.000", " V");
        {
            static const char *const v[6] = {"1.000", "2.000", "1.000", "1.900", "", "1.000"};
            int top[6], bot[6], n[6];
            for (unsigned k = 0; k < 6; k++) {
                if (v[k][0])
                    feed(v[k], " V", 2500);
                else
                    sys_pass(2500);
            }
            mfb = meter_frame();
            for (int k = 0; k < 6; k++) {                /* k = 0: the newest column */
                int x = MM_TR_X1 - 1 - k;
                top[k] = bot[k] = -1;
                n[k] = 0;
                for (int y = MM_TR_Y0 + 1; y < MM_TR_Y1; y++)
                    if (fb_pixel(mfb, x, y) == MM_C_TEXT) {
                        top[k] = top[k] < 0 ? y : top[k];
                        bot[k] = y;
                        n[k]++;
                    }
            }
            CHECK(n[0] == 1 && bot[0] == MM_TR_Y1 - 1 && n[1] == 0 && n[2] == 1 && top[2] > MM_TR_Y0 + 1 && top[2] < MM_TR_Y0 + 12,
                  "around a column without a reading: %d pixels at %d, %d, %d pixels at %d", n[0], bot[0], n[1], n[2], top[2]);
            CHECK(top[3] == bot[2] + 1 && bot[3] == MM_TR_Y1 - 1 && top[4] == MM_TR_Y0 + 1 && bot[4] == top[3] - 1 && top[5] == bot[4] + 1 &&
                  bot[5] == MM_TR_Y1 - 1 && n[3] == bot[3] - top[3] + 1 && n[4] == bot[4] - top[4] + 1,
                  "joined columns: %d..%d, %d..%d, %d..%d", top[3], bot[3], top[4], bot[4], top[5], bot[5]);
        }

        /* 28.14 the storage: a header that is checked on every use, and nothing of ours in the buffer
         * while the scope is a USB drive */
        meter_reset();
        settle("1.000", " V");
        feed("1.000", " V", 300);
        feed("2.000", " V", 300);
        CHECK(MM.n == 2 && mm_ok(), "two readings: n %u", (unsigned)MM.n);
        MM.magic ^= 0x100;                               /* the head word is gone */
        feed("3.000", " V", 300);
        CHECK(mm_ok() && MM.n == 0 && MM.max == 0, "a broken head word: n %u", (unsigned)MM.n);
        settle("3.000", " V");
        feed("3.000", " V", 300);
        MM.guard = 0;                                    /* the end word is gone (a stack that overflowed into the buffer) */
        mfb = meter_frame();                             /* found by the display task first */
        CHECK(mm_ok() && MM.n == 0 && stock_left(mfb, 0) == 0 && !strcmp(stat(3), "0"), "a broken end word: n %u", (unsigned)MM.n);
        feed("3.000", " V", 300);
        CHECK(mm_ok() && msc_canaries_ok(), "the block after both");
        {
            static uint8_t keep[4096];
            uint32_t state = 77;
            for (unsigned k = 0; k < FW_MSC_BUF_N; k++) {    /* a sector in transit */
                state = state * 1103515245u + 12345u;
                FW_MSC_BUF[k] = (uint8_t)(state >> 16);
            }
            memcpy(keep, FW_MSC_BUF, sizeof keep);
            f_usb_hid = 0;                               /* the scope is the drive now */
            for (int k = 0; k < 5; k++)
                feed("4.000", " V", 300);
            tap(12);
            tap(14);
            tap(10);
            tap(10);
            deckey(12);
            deckey(14);
            mfb = meter_frame();
            CHECK(!memcmp(keep, FW_MSC_BUF, sizeof keep) && dmm_frame == 0 && meter_on() && stock_left(mfb, 0) == 0 && n_draws && msc_canaries_ok(),
                  "USB drive (the meter screen goes on, the drive's buffer is the PC's): the sector buffer was %s, frame word %u, %u texts",
                  memcmp(keep, FW_MSC_BUF, sizeof keep) ? "written" : "left alone", (unsigned)dmm_frame, n_draws);
            S.logging = 0;
            log_toggled();
            {
                unsigned n = (unsigned)MM.n;
                f_usb_hid = 1;                           /* back: what the drive left is not our trend; the numbers carry on */
                feed("4.000", " V", 300);
                CHECK(mm_ok() && mt_ok() && MM.n == n + 1 && !(MM.flags & MM_F_REC), "after the drive: n %u -> %u, trend %d", n, (unsigned)MM.n, mt_ok());
                feed("4.000", " V", 300);
                CHECK(MM.n == n + 2 && msc_canaries_ok(), "and they count on: n %u", (unsigned)MM.n);
            }
        }
        /* a block whose two words are right and whose contents are not (a stack overflow into its middle):
         * nothing is read or written outside it, and every field is back in range, whatever it held. In
         * two rounds of three the time of the last pass is right, so that the block is not simply started
         * again as after a restart; in one of three the trend's own time and span are right too, so that
         * the next reading goes into the column the block names (the function is the block's too: a new
         * function would start the trend again); in one of four the list is "open" on whatever row the
         * garbage says, in another its flags have stray bits on a row that exists; and in one of four no
         * valid reading comes to put a unit right. */
        for (unsigned round = 0; round < 96; round++) {
            meter_reset();
            sys_pass(30);
            uint8_t *raw = (uint8_t *)&MM;
            for (unsigned k = 4; k < offsetof(struct mm_block, guard); k++)
                raw[k] = round < 12 ? (uint8_t)(round % 4 == 0 ? 0xFF : round % 4 == 1 ? 0x80 : round % 4 == 2 ? 0x7F : 0x01) : (uint8_t)r32();
            if (round % 3)
                MM.tick_ms = f_ms;
            if (round % 3 == 2) {
                MT.t_t0 = f_ms;
                MT.span = (uint8_t)mm_span();
            }
            if (round % 4 == 1)
                MM.menu.flags = MENU_OPEN;
            if (round % 4 == 2) {
                MM.menu.flags = 0xFF;
                MM.key_ms = f_ms;                        /* (a key just now: the Menu Time does not close it) */
                MM.menu.sel = 3;
                MM.menu.top = 0;
            }
            dmm_func = (uint8_t)(round % 10);
            if (round % 3 == 2) {
                MM.func = dmm_func;
                MM.sub = (uint8_t)mm_sub(dmm_func);
            }
            S.logging = round & 1;
            for (int k = 0; k < 6; k++) {
                if (round % 4 == 3)
                    feed("OL", "", 400);
                else
                    feed(k & 1 ? "1.234" : "-199.99", k & 2 ? " mV" : " k" OHM, 400);
                if (k == 0 && (!mm_ok() || MM.menu.sel >= MR_ROWS || MM.menu.top > MM.menu.sel || MT.t_head >= MM_COLS || MM.base >= MM_BASES || MM.dec > 6 || MM.pfx < -12 ||
                               MM.pfx > 6 || MM.skip > MM_SETTLE || (MM.menu.flags & ~MENU_OPEN) || MM.val[9] || MM.unit[7])) {
                    CHECK(0, "a block of garbage, round %u, after one pass: row %u of %u, top %u, head %u, base %u, decimals %u, prefix %d, skip %u, flags %02X", round,
                          MM.menu.sel, MR_ROWS, MM.menu.top, MT.t_head, MM.base, MM.dec, MM.pfx, MM.skip, MM.menu.flags);
                    round = 1000;
                    break;
                }
            }
            if (round >= 1000)
                break;
            mfb = meter_frame();
            {
                unsigned off = 0;
                for (unsigned i = 0; i < n_draws && i < MAXD; i++) {
                    struct box t = text_box(i);
                    off += drawn[i][0] && (t.x0 < 0 || t.x1 > 319 || t.y0 < 0 || t.y1 > 239);
                    off += drawn_y[i] == MM_ST_YV && drawn_font[i] == 3 && t.x1 - t.x0 + 1 > MM_ST_DX - 3;
                }
                if (off || stock_left(mfb, 0) || !fb_canaries_ok(meter_fbmem)) {
                    CHECK(0, "a block of garbage, round %u, drawn: %u texts off the screen, %u stock pixels", round, off, stock_left(mfb, 0));
                    break;
                }
            }
            tap(12);
            tap(14);
            deckey(11);
            deckey(13);
            mfb = meter_frame();
            unsigned out = 0;
            for (unsigned i = 0; i < n_draws && i < MAXD; i++) {
                struct box t = text_box(i);
                out += drawn[i][0] && (t.x0 < 0 || t.x1 > 319 || t.y0 < 0 || t.y1 > 239);
                out += drawn_y[i] == MM_ST_YV && drawn_font[i] == 3 && t.x1 - t.x0 + 1 > MM_ST_DX - 3;       /* (a number wider than its cell) */
            }
            if (!mm_ok() || !msc_canaries_ok() || msc_untouched_top() != FW_MSC_BUF_N - 4 - sizeof(struct mm_trend) || !fb_canaries_ok(meter_fbmem) || stock_left(mfb, 0) ||
                MM.menu.sel >= MR_ROWS || MT.t_head >= MM_COLS || MM.base >= MM_BASES || out || n_draws > MAXD || strlen(log_text) != log_len) {
                CHECK(0, "a block of garbage, round %u: block %d, canaries %d, top %u, frame %d, stock pixels %u, row %u, head %u, base %u, %u texts off the screen", round,
                      mm_ok(), msc_canaries_ok(), msc_untouched_top(), fb_canaries_ok(meter_fbmem), stock_left(mfb, 0), MM.menu.sel, MT.t_head, MM.base, out);
                break;
            }
            S.logging = 0;
            log_toggled();
        }
        dmm_func = 2;
        /* the sum cannot run over: with huge readings it is halved together with its count, the average stays */
        meter_reset();
        dmm_func = 5;
        dmm_range = 6;
        settle("100.00", " M" OHM);
        feed("100.00", " M" OHM, 300);
        MM.sum = 9223372036854775807ll - 50000000000ll;
        MM.n_sum = 92233720;
        MM.n = 92233720;
        feed("100.00", " M" OHM, 300);
        sys_pass(300);
        CHECK(MM.sum > 0 && MM.n == 92233721u && MM.n_sum < 50000000u && !strcmp(stat(1), "100.00") && !strcmp(stat(3), "9999999"), "sum near its end: sum %lld, n %u / %u, AVG '%s', n '%s'",
              (long long)MM.sum, (unsigned)MM.n, (unsigned)MM.n_sum, stat(1), stat(3));
        MM.max = -9223372036854775800ll;                 /* numbers too long for their cells are left out: nothing is drawn over the next cell */
        MM.min = -9223372036854775807ll;
        sys_pass(30);
        CHECK(!stat(0)[0] && !stat(2)[0] && !strcmp(stat(1), "100.00") && !strcmp(stat(3), "9999999") && layout_faults("numbers too long") == 0,
              "numbers too long for their cells: MIN '%s' MAX '%s' AVG '%s'", stat(0), stat(2), stat(1));
        dmm_func = 7;                                    /* ... and a charge too long for its place beside the unit: nothing off the screen */
        dmm_asel = 2;
        dmm_range = 2;
        feed("1.000", " A", 300);
        settle("1.000", " A");
        MM.charge = -9000000000000000000ll;
        sys_pass(30);
        {
            char t[24];
            mm_put_charge(t, MM.charge);
            CHECK(!strcmp(t, "-2500.000Ah") && !side_line(0)[0] && !strcmp(side_line(1), "Ah") && layout_faults("a charge too long") == 0,
                  "a charge of %s: drawn as '%s' '%s'", t, side_line(0), side_line(1));
        }
        dmm_func = 2;

        /* 28.15 the picture: the stock screen is covered pixel for pixel (its USB and battery icons stay, on
         * our header's colour); every text inside the screen, none over another, none in the reading, the
         * bar or the plot */
        {
            static const struct { uint8_t func, vsel, asel, range, automatic, rel, hold, log; const char *v, *u, *rel_text; const char *what; } st[] = {
                {2, 1, 2, 2, 1, 0, 0, 0, "12.345", " V", "", "DC V 20 V"},
                {2, 1, 2, 4, 0, 0, 0, 0, "-1000.0", " V", "", "DC V -1000 V manual"},
                {1, 1, 2, 4, 1, 0, 0, 0, "750.0", " V", "", "AC V 750 V"},
                {2, 0, 2, 0, 0, 1, 1, 1, "-199.99", " mV", "-199.99 mV", "DC mV, REL, hold, recording"},
                {2, 1, 2, 0, 1, 0, 0, 0, "-199.9", " mV", "", "DC V in its 200 mV range"},
                {5, 1, 2, 0, 1, 0, 0, 0, "199.99", " " OHM, "", "200 Ohm"},
                {5, 1, 2, 3, 1, 0, 0, 0, "199.99", " k" OHM, "", "200 kOhm"},
                {5, 1, 2, 6, 1, 1, 0, 1, "100.00", " M" OHM, "100.00 M" OHM, "100 MOhm, REL, recording"},
                {5, 1, 2, 6, 1, 0, 0, 0, "OL", "", "", "overload"},
                {4, 1, 2, 1, 1, 0, 0, 0, "19.9999", " nF", "", "20 nF"},
                {4, 1, 2, 6, 1, 0, 1, 0, "2.000", " mF", "", "2 mF, hold"},
                {4, 1, 2, 4, 1, 0, 0, 0, "19.999", " uF", "", "20 uF"},
                {7, 1, 2, 2, 1, 1, 1, 1, "-10.000", " A", "-10.000 A", "DC A with charge, REL, hold, recording"},
                {7, 1, 1, 0, 0, 0, 0, 1, "-199.99", " mA", "", "DC mA with charge, recording"},
                {6, 1, 2, 2, 1, 0, 0, 0, "10.000", " A", "", "AC A"},
                {3, 1, 2, 0, 1, 0, 0, 0, "0.5512", " V", "", "diode"},
                {8, 1, 2, 0, 1, 0, 0, 0, "001.23", " " OHM, "", "continuity"},
                {0, 1, 2, 9, 1, 0, 0, 0, "88888", " ?", "", "no function the parser knows"}};
            for (unsigned k = 0; k < sizeof st / sizeof st[0]; k++)
                for (int tc = 0; tc < 2; tc++) {
                    meter_reset();
                    sen_defaults(&sen);                  /* (a thermocouple: its lines where it applies, its note where it does not) */
                    sen.kind = tc ? SEN_TC : SEN_OFF;
                    sen_loaded = 1;
                    dmm_func = st[k].func;
                    dmm_vsel = st[k].vsel;
                    dmm_asel = st[k].asel;
                    dmm_range = st[k].range;
                    dmm_auto = st[k].automatic;
                    dmm_rel = st[k].rel;
                    strcpy(dmm_rel_text, st[k].rel_text);
                    settle(st[k].v, st[k].u);
                    S.logging = st[k].log;
                    for (int i = 0; i < 4; i++)
                        feed(st[k].v, st[k].u, 400);
                    if (st[k].func == 7)
                        MM.charge = -3599964000000000ll * (st[k].asel == 2 ? 100 : 1);     /* the widest charge text */
                    if (st[k].log)
                        MM.rec_t0 = f_ms - 100u * 3600u * 1000u;                           /* the widest recording time */
                    dmm_hold = st[k].hold;
                    sys_pass(30);
                    mfb = meter_frame();
                    unsigned ink;
                    struct box reading = {MM_RD_X0, MM_RD_Y, MM_RD_XR - 1, MM_RD_Y + 69}, body = {0, MM_HDR_H + 1, 319, MM_KEY_Y - 1};
                    struct box b = colour_box(mfb, strcmp(st[k].v, "OL") ? MM_C_TEXT : MM_C_WARN, body, &ink);
                    if (!strcmp(st[k].v, "OL")) {
                        unsigned white;
                        colour_box(mfb, MM_C_TEXT, reading, &white);
                        CHECK(ink == 2 * 40 * 70 && white == 0 && b.x1 == MM_RD_XR - 1 && b.x0 == MM_RD_XR - 80 && b.y0 == MM_RD_Y && b.y1 == MM_RD_Y + 69,
                              "%s: %u pixels in the warning colour at %d..%d, %u white", st[k].what, ink, b.x0, b.x1, white);
                    }
                    if (st[k].func >= 1 && st[k].func <= 8 && strcmp(st[k].v, "OL") && !(tc && st[k].func == 2 && !st[k].vsel)) {
                        /* (with block glyphs the digits are the only white area above the statistics; a thermocouple in
                         * DC mV makes its -199.99 mV an OL, outside the table) */
                        struct box top = {0, MM_HDR_H + 1, 319, MM_ST_YL};
                        b = colour_box(mfb, MM_C_TEXT, top, &ink);
                        CHECK(ink >= 3 * 40 * 70 && b.x0 >= reading.x0 && b.x1 <= reading.x1 && b.y0 >= reading.y0 && b.y1 <= reading.y1,
                              "%s: the digits cover %d..%d, %d..%d (%u pixels)", st[k].what, b.x0, b.x1, b.y0, b.y1, ink);
                    }
                    CHECK(stock_left(mfb, 0) == 0 && fb_canaries_ok(meter_fbmem) && n_flush, "%s: %u pixels of the stock screen show", st[k].what, stock_left(mfb, 0));
                    CHECK(layout_faults(st[k].what) == 0, "%s (thermocouple %d): layout", st[k].what, tc);
                    CHECK(text_anywhere("MIN") && text_anywhere("Voltage") && text_anywhere("Current") && n_draws >= 20, "%s: %u texts", st[k].what, n_draws);
                    /* the icons: what the stock renderer drew there, its slate background in our header's colour */
                    unsigned wrong = 0;
                    for (int y = MM_ICON_Y0; y <= MM_ICON_Y1; y++)
                        for (int x = MM_ICON_X0; x <= MM_ICON_X1; x++) {
                            int want = (x + y) % 5 == 0 ? 1 : (x * 3 + y) % 7 == 0 ? 7 : MM_C_PANEL;
                            wrong += fb_pixel(mfb, x, y) != want;
                        }
                    CHECK(!wrong, "%s: %u pixels of the icon rectangle are not the stock icons on our header", st[k].what, wrong);
                    /* with the list open, in both layouts: still nothing of the stock screen, every text inside it */
                    for (int full = 0; full < 2; full++) {
                        f_set_style = (uint8_t)full;
                        deckey(12);
                        mfb = meter_frame();
                        unsigned out = 0;
                        for (unsigned i = 0; i < n_draws && i < MAXD; i++) {
                            struct box t = text_box(i);
                            out += drawn[i][0] && (t.x0 < 0 || t.x1 > 319 || t.y0 < 0 || t.y1 > 239);
                        }
                        CHECK(meter_listed() && stock_left(mfb, 0) == 0 && !out && n_draws <= MAXD && fb_canaries_ok(meter_fbmem), "%s, list open (%s): %u stock pixels, %u texts outside, %u texts",
                              st[k].what, full ? "full" : "side", stock_left(mfb, 0), out, n_draws);
                        deckey(8);
                    }
                    f_set_style = 0;
                    S.logging = 0;
                    log_toggled();
                    dmm_hold = 0;
                }
            dmm_func = 2;
        }
        /* the header of a busy state, text by text */
        meter_reset();
        dmm_func = 7;
        dmm_asel = 2;
        dmm_range = 2;
        dmm_rel = 1;
        strcpy(dmm_rel_text, "0.100 A");
        settle("1.000", " A");
        S.logging = 1;
        for (int i = 0; i < 4; i++)
            feed("1.000", " A", 500);
        dmm_hold = 1;
        sys_pass(30);
        CHECK(text_anywhere("DC A") && text_anywhere("AUTO") && text_anywhere("10A") && text_anywhere("HOLD") && !strncmp(rec_text(), "00:00:0", 7) && text_anywhere("REL") &&
              !strcmp(text_at(MM_UNIT_X, MM_UNIT_Y), "A") && !strcmp(text_at(MM_UNIT_X, MM_SIDE_Y), "DC") && !strcmp(side_line(0), "0.417") && !strcmp(side_line(1), "mAh"),
              "DC A with everything on: recording '%s', unit '%s', charge '%s' '%s'", rec_text(), text_at(MM_UNIT_X, MM_UNIT_Y), side_line(0), side_line(1));
        dmm_hold = 0;
        S.logging = 0;
        log_toggled();
        /* the bar follows the range: full scale and its labels from the range label, the fill from the reading */
        {
            static const struct { uint8_t func, vsel, asel, range; const char *v, *u; int fill; const char *l1, *l2, *last; } bar[] = {
                {2, 1, 2, 2, "10.000", " V", MM_BAR_W / 2, "5", "10", "20V"},
                {2, 1, 2, 2, "-5.000", " V", MM_BAR_W / 4, "5", "15", "20V"},
                {2, 1, 2, 1, "2.0000", " V", MM_BAR_W, "0.5", "1.5", "2V"},
                {2, 1, 2, 0, "050.0", " mV", MM_BAR_W / 4, "50", "150", "200mV"},
                {2, 1, 2, 4, "0250.0", " V", MM_BAR_W / 4, "250", "750", "1000V"},
                {1, 1, 2, 4, "250.0", " V", MM_BAR_W / 3, "250", "500", "750V"},
                {2, 0, 2, 0, "100.00", " mV", MM_BAR_W / 2, "50", "100", "200mV"},
                {7, 1, 2, 2, "2.500", " A", MM_BAR_W / 4, "2.5", "7.5", "10A"},
                {7, 1, 1, 0, "150.00", " mA", MM_BAR_W * 3 / 4, "50", "100", "200mA"},
                {5, 1, 2, 1, "1.0000", " k" OHM, MM_BAR_W / 2, "0.5", "1", "2k"},
                {5, 1, 2, 6, "25.00", " M" OHM, MM_BAR_W / 4, "25", "75", "100M"},
                {4, 1, 2, 3, "1.000", " uF", MM_BAR_W / 2, "0.5", "1.5", "2uF"},
                {4, 1, 2, 2, "50.0", " nF", MM_BAR_W / 4, "50", "150", "200nF"},
                {3, 1, 2, 0, "0.5000", " V", MM_BAR_W / 4, "0.5", "1.5", "2V"},
                {8, 1, 2, 0, "100.0", " " OHM, MM_BAR_W / 2, "50", "150", "200"},
                {2, 1, 2, 2, "25.000", " V", MM_BAR_W, "5", "15", "20V"}};
            for (unsigned k = 0; k < sizeof bar / sizeof bar[0]; k++) {
                meter_reset();
                dmm_func = bar[k].func;
                dmm_vsel = bar[k].vsel;
                dmm_asel = bar[k].asel;
                dmm_range = bar[k].range;
                settle(bar[k].v, bar[k].u);
                feed(bar[k].v, bar[k].u, 300);
                mfb = meter_frame();
                unsigned fill = 0, track = 0;
                for (int x = MM_BAR_X; x < MM_BAR_X + MM_BAR_W; x++) {
                    fill += fb_pixel(mfb, x, MM_BAR_Y + 3) == MM_C_GOOD;
                    track += fb_pixel(mfb, x, MM_BAR_Y + 3) == MM_C_TRACK;
                }
                CHECK((int)fill == bar[k].fill && fill + track == MM_BAR_W && fb_pixel(mfb, MM_BAR_X, MM_BAR_Y + 3) == (fill ? MM_C_GOOD : MM_C_TRACK) &&
                      fb_pixel(mfb, MM_BAR_X + MM_BAR_W, MM_BAR_Y + 3) == MM_C_BG && fb_pixel(mfb, 319, MM_BAR_Y + 3) == MM_C_BG && fb_pixel(mfb, MM_BAR_X - 1, MM_BAR_Y + 3) == MM_C_BG,
                      "bar %u (%s%s): %u of %u filled, want %d", k, bar[k].v, bar[k].u, fill, (unsigned)MM_BAR_W, bar[k].fill);
                CHECK(!strcmp(text_at(MM_BAR_X, MM_SC_Y), "0") && text_anywhere(bar[k].l1) && text_anywhere(bar[k].l2) && text_anywhere(bar[k].last),
                      "bar %u: scale labels '%s' '%s' '%s'", k, bar[k].l1, bar[k].l2, bar[k].last);
            }
            meter_reset();                               /* overload: the whole bar, in the alert colour */
            settle("1.000", " V");
            feed("OL", "", 300);
            mfb = meter_frame();
            unsigned alert = 0;
            for (int x = MM_BAR_X; x < MM_BAR_X + MM_BAR_W; x++)
                alert += fb_pixel(mfb, x, MM_BAR_Y + 3) == MM_C_ALERT;
            CHECK(alert == MM_BAR_W, "overload: %u of the bar in the alert colour", alert);
        }
        /* the soft keys: the stock functions, the current choice marked; F3 has nothing to choose outside V and A */
        meter_reset();
        settle("1.000", " V");
        feed("1.000", " V", 300);
        sys_pass(30);
        CHECK(text_anywhere("Voltage") && text_anywhere("Current") && text_anywhere("Input") && text_anywhere("Ohm") && text_anywhere("Cont") && text_anywhere("Diode") &&
              text_anywhere("Cap") && text_anywhere("mV") && text_anywhere("AC"), "the soft keys of DC V");
        {
            int marked = 0, dim = 0;
            for (unsigned k = 0; k < n_draws && k < MAXD; k++) {
                if (drawn_y[k] < MM_KEY_Y - 2)
                    continue;
                marked += drawn_col[k] == MM_C_BG;       /* a marked choice: dark text on a filled box */
                dim += drawn_col[k] == MM_C_DIM;
            }
            CHECK(marked == 2 && dim >= 5, "DC V: %d choices marked (DC of Voltage, V of Input), %d dim", marked, dim);
            dmm_func = 5;
            feed("1.000", " k" OHM, 300);
            sys_pass(30);
            marked = 0;
            for (unsigned k = 0; k < n_draws && k < MAXD; k++)
                marked += drawn_y[k] >= MM_KEY_Y - 2 && drawn_col[k] == MM_C_BG;
            CHECK(marked == 1 && !text_anywhere("mV") && !text_anywhere("mA"), "resistance: %d choices marked", marked);
            dmm_func = 2;
        }

        /* 28.16 another menu than the multimeter's (the stock System menu), a stock popup that has no banner
         * of ours, the factory state: the stock screen, untouched; the statistics go on */
        meter_reset();
        settle("1.000", " V");
        feed("1.000", " V", 300);
        f_menu_cur = 5;
        mfb = meter_frame();
        CHECK(stock_left(mfb, 0) + stock_left(mfb, 1) + 0 >= 320 * 240 - (MM_ICON_X1 - MM_ICON_X0 + 1) * (MM_ICON_Y1 - MM_ICON_Y0 + 1) && !n_draws && n_flush,
              "the System menu in multimeter mode: %u texts of ours", n_draws);
        feed("2.000", " V", 300);
        CHECK(MM.n == 2, "... the statistics stopped: n %u", (unsigned)MM.n);
        {
            unsigned n = MM.n;                           /* ... and no key is ours there: the arrows, Back, Save, on the panel or over USB */
            tap(12);
            tap(14);
            deckey(12);
            deckey(14);
            tap(10);
            deckey(10);
            CHECK(!(MM.menu.flags & MENU_OPEN) && MM.n == n && !S.logging, "keys under the stock System menu: list %s, n %u -> %u, logging %u",
                  MM.menu.flags & MENU_OPEN ? "open" : "closed", n, (unsigned)MM.n, S.logging);
            f_menu_cur = 7;                              /* the list was open when the System key came: closed, not waiting behind it */
            deckey(12);
            CHECK(MM.menu.flags & MENU_OPEN, "the list did not open again");
            f_menu_cur = 5;
            sys_pass(30);
            f_menu_cur = 7;
            sys_pass(30);
            CHECK(!(MM.menu.flags & MENU_OPEN), "the list was still open after the System menu");
            deckey(12);                                  /* the same when the multimeter is left with the list open (the Mode key) */
            f_mode = 0;
            f_menu_cur = 4;
            f_menu_visible = 0;
            for (int k = 0; k < 50; k++)
                sys_pass(30);
            f_mode = 2;
            f_menu_cur = 7;
            f_menu_visible = 1;
            f_key_latch = 0;
            CHECK(MM.menu.flags & MENU_OPEN, "(the block still says the list is open)");
            sys_pass(30);                                /* the first frame back is drawn before meter_tick has run: no list in it either */
            CHECK(!meter_listed() && text_anywhere("MIN"), "the list of before in the first frame back");
            sys_pass(30);
            CHECK(!(MM.menu.flags & MENU_OPEN) && !S.logging && MM.n == n && !meter_listed(), "back from scope mode: list %s, logging %u",
                  MM.menu.flags & MENU_OPEN ? "open" : "closed", S.logging);
            feed("2.500", " V", 300);                    /* (the numbers were kept) */
            CHECK(MM.n == n + 1, "a reading after coming back: n %u", (unsigned)MM.n);
            f_ms -= 60000;                               /* the tick went backwards: a restart that left the RAM as it was */
            S.seen_ms = f_ms;
            feed("2.500", " V", 300);
            CHECK(mm_ok() && MM.n == 0 && MM.tick_ms <= f_ms, "after a restart: n %u", (unsigned)MM.n);
            settle("2.500", " V");
            feed("2.500", " V", 300);
            feed("2.000", " V", 300);
        }
        f_menu_cur = 7;
        f_popup = 0x11;                                  /* About */
        f_popup_on = 1;
        mfb = meter_frame();
        CHECK(!n_draws && stock_left(mfb, 0) > 70000, "a popup that is not ours to show: %u texts", n_draws);
        f_popup = 0x1B;                                  /* Low Battery: on our screen */
        mfb = meter_frame();
        CHECK(text_anywhere("Low Battery") && stock_left(mfb, 0) == 0 && layout_faults("Low Battery") == 0, "Low Battery on the meter screen");
        f_popup = 0x1A;
        mfb = meter_frame();
        CHECK(text_anywhere("Press <F2> to execute") && stock_left(mfb, 0) == 0 && layout_faults("the F2 confirmation") == 0, "the F2 confirmation on the meter screen");
        f_popup_on = 0;
        f_factory_menu = 1;
        f_menu_cur = 8;
        {
            static uint8_t keep[4096];
            memcpy(keep, FW_MSC_BUF, sizeof keep);
            feed("3.000", " V", 300);
            tap(12);
            mfb = meter_frame();
            CHECK(!n_draws && !memcmp(keep, FW_MSC_BUF, sizeof keep) && dmm_frame == 1 && !meter_on(), "the factory menu: %u texts, frame word %u", n_draws,
                  (unsigned)dmm_frame);
        }
        f_factory_menu = 0;
        f_menu_cur = 7;

        /* 28.17 Meter screen = Stock, safe mode, a state block that is not set up, the other modes: everything
         * as it was before step 3 - the old logger and its line included */
        for (int why = 0; why < 5; why++) {
            static uint8_t keep[sizeof msc_mem];
            meter_reset();
            settle("1.000", " V");
            if (why == 0)
                f_set_meter = 1;
            else if (why == 1)
                S.magic = MAGIC_SAFE;
            else if (why == 2)
                memset(&S, 0xA5, sizeof S);
            else if (why == 3)
                f_mode = 0;
            else
                f_mode = 1;
            if (why >= 3) {
                f_menu_cur = 4;
                f_menu_visible = 0;
            }
            f_ms = why == 2 ? 5000 : f_ms;               /* (inside the safe-mode window: the block stays as it is) */
            memset(msc_mem, 0x33, sizeof msc_mem);
            memcpy(keep, msc_mem, sizeof keep);
            for (int k = 0; k < 4; k++) {
                rd("7.000", " V");
                phys_key = k == 1 ? 12 : k == 2 ? 14 : 0;
                sys_pass(30);
            }
            phys_key = 0;
            sys_pass(30);
            mfb = meter_frame();
            /* (the frame word: counted for `:DECode? M` with the stock screen, which marks it 2 - section 30; left alone in the other cases) */
            CHECK(!memcmp(keep, msc_mem, sizeof keep) && dmm_frame == (why == 0 ? 2u : 1u) && !n_draws && n_flush && stock_left(mfb, 0) + stock_left(mfb, 1) >= 320 * 240 - 38 * 14 &&
                  log_len == 0 && (why == 2 || !n_log_open), "case %d (%s): buffer %s, frame word %u, %u texts, %u log bytes", why,
                  why == 0 ? "Meter screen = Stock" : why == 1 ? "safe mode" : why == 2 ? "block not set up" : why == 3 ? "scope mode" : "generator mode",
                  memcmp(keep, msc_mem, sizeof keep) ? "written" : "left alone", (unsigned)dmm_frame, n_draws, log_len);
            if (why == 1 || why == 2) {
                f_ms = 200000;
                memset(&S, 0, sizeof S);
                decode_menu_enter(0);
            }
            f_mode = 2;
        }
        /* Stock with Log to file on: the logger of before, one line per second, and its line under the stock header */
        meter_reset();
        f_set_meter = 1;
        S.logging = 1;
        log_toggled();
        strcpy(dmm_value, "1.2345");
        strcpy(dmm_unit, " V");
        for (int k = 0; k < 4; k++)
            sys_pass(1000);
        mfb = meter_frame();
        CHECK(count_str(log_text, " DCV 1.2345 V\r\n") >= 3 && count_str(log_text, "t=") == count_str(log_text, "\r\n") && !strstr(log_text, "#") &&
              text_starting("Log ") && y_of("Log ") == 44 && n_draws == 1 && S.logged >= 3, "Stock, Log on: %u lines, %u texts, '%s'", count_str(log_text, "\r\n"),
              n_draws, drawn[0]);
        f_usb_hid = 0;
        mfb = meter_frame();
        CHECK(text_anywhere("Log 0 readings  USB drive on!") || strstr(drawn[0], "USB drive on!") != 0, "Stock, USB drive: '%s'", drawn[0]);
        f_usb_hid = 1;
        S.logging = 0;
        log_toggled();
        /* any byte but 1 is New; its option bits are taken modulo what there is */
        for (unsigned v = 0; v < 256; v++) {
            meter_reset();
            f_set_meter = (uint8_t)v;
            sys_pass(30);
            mfb = meter_frame();
            if ((v == 1) != (n_draws == 0) || (v != 1 && (!mm_ok() || stock_left(mfb, 0) || !lv(&MM_MENU, MR_IV)[0] || !lv(&MM_MENU, MR_SPAN)[0]))) {
                CHECK(0, "settings byte %02X: %u texts, interval '%s', span '%s'", v, n_draws, lv(&MM_MENU, MR_IV), lv(&MM_MENU, MR_SPAN));
                break;
            }
        }

        /* 28.18 the row "Meter screen" of the System list (scope mode) */
        meter_reset();
        f_mode = 0;
        f_menu_cur = 4;
        f_menu_visible = 0;
        real_widths = 0;
        {
            const menu_def_t *sys = sm_def(SM_SYSTEM);
            CHECK(sys->nrows == 13 && !strcmp(sys->label(10), "Meter screen") && !strcmp(lv(sys, 10), "New"), "System row 11: '%s' = %s", sys->label(10), lv(sys, 10));
            sys->change(10, 1);
            CHECK(f_set_meter == 1 && !strcmp(lv(sys, 10), "Stock"), "right: byte %02X, %s", f_set_meter, lv(sys, 10));
            sys->change(10, 1);
            CHECK(f_set_meter == 0 && !strcmp(lv(sys, 10), "New"), "right again: byte %02X", f_set_meter);
            sys->change(10, -1);
            CHECK(f_set_meter == 1, "left: byte %02X", f_set_meter);
            f_set_meter = 0x34;                          /* New with options: Stock, and New again is the plain New */
            CHECK(!strcmp(lv(sys, 10), "New"), "a byte with options reads %s", lv(sys, 10));
            sys->change(10, 1);
            sys->change(10, 1);
            CHECK(f_set_meter == 0, "... and back: %02X", f_set_meter);
            CHECK(fits_side(sys, 10), "the row does not fit the side panel");
        }

        /* 28.19 (the thermocouple line beside the reading) became the Sensor of section 40 */

        /* 28.20 the reading itself: the firmware's text with its leading zeros blanked, right-aligned; and
         * the readings of every pass in between cost no library call */
        {
            static const struct { const char *in, *want; } z[] = {{"012.34", "12.34"}, {"0.0003", "0.0003"}, {"000.03", "0.03"}, {"-012.34", "-12.34"},
                                                                  {"1000.0", "1000.0"}, {"00000", "0"}, {"OL", "OL"}, {" 0.123", "0.123"}, {"", ""}, {"-", "-"}};
            for (unsigned k = 0; k < sizeof z / sizeof z[0]; k++) {
                char in[10], out[16];
                memset(in, 0, sizeof in);
                strcpy(in, z[k].in);
                memset(out, 0x7E, sizeof out);
                mm_blank_zeros(out, in);
                CHECK(!strcmp(out, z[k].want) && out[11] == 0x7E, "leading zeros of '%s': '%s', want '%s'", z[k].in, out, z[k].want);
            }
            memset(dmm_digits, 0, sizeof dmm_digits);    /* glyphs with one pixel each, at their top left corner */
            for (unsigned g = 0; g < 16; g++)
                dmm_digits[350 * g] = 0x80;
            meter_reset();
            settle("-012.34", " V");
            feed("-012.34", " V", 300);
            mfb = meter_frame();
            unsigned dots = 0;
            int xs[8], n = 0;
            for (int x = 0; x < 320; x++)
                if (fb_pixel(mfb, x, MM_RD_Y) == MM_C_TEXT && n < 8)
                    xs[n++] = x;
            for (int y = MM_RD_Y + 1; y < MM_RD_Y + 70; y++)
                for (int x = 0; x < MM_RD_XR; x++)
                    dots += fb_pixel(mfb, x, y) == MM_C_TEXT;
            CHECK(n == 6 && dots == 0 && xs[5] == MM_RD_XR - 40 && xs[4] == xs[5] - 40 && xs[3] == xs[4] - 22 && xs[2] == xs[3] - 34 && xs[1] == xs[2] - 40 &&
                  xs[0] == xs[1] - 40 && xs[0] >= MM_RD_X0, "'-12.34': %d glyphs, the last at %d, the first at %d", n, n ? xs[n - 1] : -1, n ? xs[0] : -1);
            memset(dmm_digits, 0xFF, sizeof dmm_digits);
            meter_reset();                               /* a text longer than any reading (it cannot come from the stock formatter): all of it, small */
            settle("1.000", " V");
            feed("-12345.67", " V", 300);
            mfb = meter_frame();
            unsigned big;
            struct box area = {0, MM_RD_Y, 319, MM_RD_Y + 69};
            colour_box(mfb, MM_C_TEXT, area, &big);
            CHECK(!strcmp(text_at(MM_RD_X0, MM_RD_Y + 22), "-12345.67") && big == 0 && stock_left(mfb, 0) == 0, "a text of nine characters: '%s', %u glyph pixels",
                  text_at(MM_RD_X0, MM_RD_Y + 22), big);
        }
        /* a key that was down when the multimeter was left is not looked at when it is entered again */
        meter_reset();
        sys_pass(30);
        phys_key = 10;
        sys_pass(30);
        sys_pass(30);
        CHECK(MM.latch == 10, "Save down: latch %u", MM.latch);
        f_mode = 0;                                      /* (as if the mode had changed under it) */
        f_menu_cur = 4;
        f_menu_visible = 0;
        phys_key = 0;
        for (int k = 0; k < 40; k++)
            sys_pass(30);
        f_mode = 2;
        f_menu_cur = 7;
        f_menu_visible = 1;
        sys_pass(30);
        sys_pass(30);
        CHECK(!S.logging && MM.latch == 0, "the Save key of before the absence switched the log: logging %u, latch %u", S.logging, MM.latch);

        /* leave everything as the sections around expect it */
        meter_reset();
        real_widths = 0;
        f_set_meter = 1;
        f_mode = 0;
        f_menu_cur = 6;
        f_menu_visible = 1;
        f_stopped = 1;
        f_menutime = 1;
        memset(&S, 0, sizeof S);
        decode_menu_enter(0);
    }


    /* 29. strip mode (fw/strips.c): the scope screen in four strips of 60 rows, drawn when its hash
     * says it changed; `:DECode X`; the freed area. strip_display = the display task with render_hook. */
    {
        static uint8_t ref[38400];
        uint8_t gen = 0xEE, gen2 = 0xEE, *area;
        unsigned outside = 0;
#define STRIP_RESET() do { n_render = n_render_full = n_port = n_push_open = n_push_close = n_wdt = 0; \
                           port_at_open = port_at_close = 99999; n_flush = 0; } while (0)
#define REFERENCE() do { f_redraw_all = 1; f_render(fb); ui_draw(fb); memcpy(ref, fb, 38400); } while (0)
#define PASS() do { strip_display(); decode_task(2); f_ms += 30; } while (0)
        set_mode(P_DMX);
        S.status = ST_NONE;
        S.menu.flags = 0;
        S.warn = 0;
        f_mode = 0;
        f_set_menus = 0;
        f_menu_cur = 6;
        f_menu_visible = 1;
        f_popup_ms = 0;
        f_popup_on = 0;
        sm_reset();
        render_ms = 0;
        text_paints = 1;
        f_ms = 100000;
        decode_task(2);
        CHECK(!strip_st, "strips were on before any command: %u", strip_st);

        /* off: one stock pass with the buffer, the stock flush; nothing behind the buffer is ours */
        STRIP_RESET();
        PASS();
        CHECK(n_render == 1 && render_arg[0] == fb && n_flush == 1 && !n_port && !strip_st && !fa_claim(&gen),
              "off: %u passes, flush %u, port %u, state %u", n_render, n_flush, n_port, strip_st);
        /* X 1: on, kept in the settings byte; the first pass draws the frame */
        set("X 1");
        CHECK(f_set_menus == 2, "X 1: settings byte %u", f_set_menus);
        REFERENCE();
        memset(fbmem, 0x5A, sizeof fbmem);
        memset(fb, 0xC3, 38400);
        STRIP_RESET();
        PASS();
        for (unsigned i = 9600; i < 38400; i++)
            outside += fb[i] != 0xC3;
        CHECK(n_render == 5 && render_arg[0] == fb + 25 && render_arg[1] == fb + 17 && render_arg[2] == fb + 19 &&
              render_arg[3] == fb + 21 && render_arg[4] == fb + 23 && n_render_full == 4, "first frame: %u passes, %u full", n_render, n_render_full);
        CHECK(n_port == 19200 && !memcmp(port_words, ref, 38400) && n_push_open == 1 && n_push_close == 1 && port_at_open == 0 &&
              port_at_close == 19200 && !n_flush && !outside && canaries_ok() && n_wdt == 4,
              "first frame: %u words, %u opens, %u stock flushes, %u bytes outside the strip buffer", n_port, n_push_open, n_flush, outside);
        /* nothing changes: the one pass the stock firmware runs too, drawing nothing; nothing sent */
        STRIP_RESET();
        for (int k = 0; k < 20; k++)
            PASS();
        CHECK(n_render == 20 && !n_render_full && !n_port && !n_flush && !n_push_open, "idle: %u passes, %u full, %u words", n_render, n_render_full, n_port);
        /* a redraw flag set for nothing: the first strip is drawn, its hash is the picture's: no frame */
        render_event = 1;
        STRIP_RESET();
        PASS();
        PASS();
        CHECK(n_render == 3 && n_render_full == 1 && !n_port && !n_push_open, "flag for nothing: %u passes, %u full, %u words", n_render, n_render_full, n_port);
        /* the stock picture changes; our overlay changes; the stock picture changes back */
        for (int k = 0; k < 3; k++) {
            if (k == 1) {                                /* our overlay changes: the Decode settings list opens */
                f_menu_cur = 6;                          /* (it was the colour test's swatches, which went 2026-12-04) */
                f_menu_visible = 1;
                S.menu.flags = MENU_OPEN;
                S.menu.sel = S.menu.top = 0;
            }
            else
                render_scene = k ? 0 : 5;
            REFERENCE();
            f_ms += 300;
            STRIP_RESET();
            PASS();
            CHECK(n_render == 5 && n_port == 19200 && !memcmp(port_words, ref, 38400) && n_push_open == 1 && n_push_close == 1,
                  "change %d: %u passes, %u words, picture %s", k, n_render, n_port, memcmp(port_words, ref, 38400) ? "wrong" : "right");
            STRIP_RESET();
            PASS();
            PASS();
            CHECK(n_render == 2 && !n_port, "after change %d: %u passes, %u words", k, n_render, n_port);
        }
        S.menu.flags = 0;
        f_ms += 300;
        PASS();
        /* two changes 60 ms apart: the second frame waits until 250 ms after the first */
        render_scene = 3;
        f_ms += 300;
        PASS();
        render_scene = 4;
        REFERENCE();
        STRIP_RESET();
        PASS();
        PASS();
        CHECK(n_render == 2 && !n_port, "a frame %u ms after the one before", 60u);
        f_ms += 250;
        PASS();
        CHECK(n_port == 19200 && !memcmp(port_words, ref, 38400), "the frame that waited: %u words", n_port);
        /* every 5 s the whole picture is hashed again: one full pass, no frame */
        f_ms += 4000;
        S.seen_ms = f_ms;                                /* (the main loop has been running all the time) */
        STRIP_RESET();
        PASS();
        CHECK(n_render == 1 && !n_render_full && !n_port && !n_flush, "before 5 s: %u passes", n_render);
        f_ms += 1000;
        S.seen_ms = f_ms;
        PASS();
        CHECK(n_render == 3 && n_render_full == 1 && !n_port, "at 5 s: %u passes, %u full, %u words", n_render, n_render_full, n_port);

        /* the freed area: ours while strips draw; lost when a stock routine writes over its head */
        area = fa_claim(&gen);
        CHECK(area == f_fa.b + 64 && fa_check(gen) && !fa_check((uint8_t)(gen + 1)), "claim: %p, generation %u", (void *)area, gen);
        fa_lose();
        CHECK(!fa_check(gen) && fa_claim(&gen2) == area && gen2 == (uint8_t)(gen + 1) && fa_check(gen2), "lose: generation %u -> %u", gen, gen2);
        memset(f_fa.b, 0x2C, 700);                       /* (the CSV export, the flash CRC: from the first byte upward) */
        CHECK(!fa_check(gen2) && !fa_claim(&gen), "after a stock routine wrote over the head the area still counts as ours");
        REFERENCE();
        STRIP_RESET();
        PASS();
        CHECK(n_port == 19200 && !memcmp(port_words, ref, 38400) && fa_claim(&gen) == area && gen == (uint8_t)(gen2 + 1),
              "after a scratch user: %u words, generation %u (was %u)", n_port, gen, gen2);

        /* (X 7 / X 6, the timing runs, were taken out 2026-12-04: 40.15) */
        /* X 0: off; the stock firmware draws everything again and flushes */
        set("X 0");
        f_redraw_all = 0;
        STRIP_RESET();
        PASS();
        CHECK(f_set_menus == 0 && !strip_st && n_render == 1 && render_arg[0] == fb && n_render_full == 1 && n_flush == 1 && !n_port && !fa_claim(&gen),
              "X 0: byte %u, state %u, %u passes (%u full), flush %u", f_set_menus, strip_st, n_render, n_render_full, n_flush);
        /* scope mode only; not with Menus = Stock; a change of mode ends it */
        f_set_menus = 1;
        set("X 1");
        CHECK(f_set_menus == 1, "X 1 with Menus = Stock: byte %u", f_set_menus);
        f_set_menus = 0;
        f_mode = 2;
        set("X 7");
        CHECK(!strip_st, "X 7 in the multimeter was taken");
        f_mode = 0;
        set("X 1");
        PASS();
        CHECK(strip_st == ST_OWN, "strips not on before the change of mode");
        f_mode = 2;
        f_redraw_all = 0;
        STRIP_RESET();
        overlay_flush(fb);                               /* (the display task calls the multimeter's renderer itself) */
        CHECK(!strip_st && !n_flush && f_redraw_all == 1 && !fa_claim(&gen), "mode changed: state %u, flush %u", strip_st, n_flush);
        overlay_flush(fb);
        CHECK(n_flush == 1, "the multimeter's next frame: flush %u", n_flush);
        f_mode = 0;
        decode_task(2);
        /* 29b. the report: " st=<strips draw>/<generation>/<frames>/<ms of the last frame>/<passes>" */
        {
            unsigned own = 9, g = 0, fr = 9, ms = 9, np = 9, g0 = 0;
            const char *st;
            set("X 0");
            PASS();
            st = strstr(report(), " st=");
            CHECK(st && sscanf(st, " st=%u/%u/%u/%u/%u", &own, &g0, &fr, &ms, &np) == 5 && !own && !fr && !ms && !np, "report with strips off: %s", st ? st : reply);
            set("X 1");
            render_ms = 7;
            f_ms += 300;
            PASS();
            st = strstr(report(), " st=");
            CHECK(st && sscanf(st, " st=%u/%u/%u/%u/%u", &own, &g, &fr, &ms, &np) == 5 && own == 1 && g == ((g0 + 1) & 255) && fr == 1 && ms == 28 && np == 1 &&
                  strstr(st, " build="), "report after the first frame: %s", st ? st : reply);
            for (int k = 0; k < 9; k++)
                PASS();
            st = strstr(report(), " st=");
            CHECK(st && sscanf(st, " st=%u/%u/%u/%u/%u", &own, &g, &fr, &ms, &np) == 5 && own == 1 && fr == 1 && np == 10 && g == ((g0 + 1) & 255) &&
                  fa_claim(&gen) && gen == g, "report after nine idle passes: %s (generation of the area %u)", st ? st : reply, gen);
            render_ms = 0;
        }

        /* 29c. a theme is colours in the FPGA, not pixels: a new theme is a new frame, and the theme's
         * registers are written before the frame's push is opened (strips on; the picture bytes are the same) */
        {
            unsigned t0 = f_set_theme;
            f_set_theme = 0;
            f_ms += 300;
            PASS();
            PASS();
            REFERENCE();
            f_set_theme = 2;                             /* (as the System list's row or `:DECode THEme 2` leaves it) */
            f_ms += 300;
            n_pal = 0;
            pal_at_open = 9999;
            STRIP_RESET();
            strip_display();                             /* the display task comes before decode_task in main's order */
            CHECK(n_port == 19200 && !memcmp(port_words, ref, 38400) && n_push_open == 1, "a new theme: %u words, %u pushes", n_port, n_push_open);
            CHECK(pal_at_open == 13 && n_pal == 13, "a new theme: %u palette writes before the push, %u in all", pal_at_open, n_pal);
            decode_task(2);
            f_ms += 30;
            n_pal = 0;
            STRIP_RESET();
            for (int k = 0; k < 5; k++) {
                f_ms += 300;
                PASS();
            }
            CHECK(!n_port && n_pal == 5 * 26, "the same theme: %u words; %u palette writes in 5 passes (13 before the pass that draws nothing, 13 by the main loop)", n_port, n_pal);
            f_set_theme = 0;                             /* back to Stock: the row writes the stock colours once; a frame again */
            theme_write(0);
            f_ms += 300;
            n_pal = 0;
            STRIP_RESET();
            PASS();
            CHECK(n_port == 19200 && !n_pal, "theme off: %u words, %u palette writes by strips", n_port, n_pal);
            f_set_theme = (uint8_t)t0;
            PASS();
        }

        /* 29d. the row "Screen memory" of the System list: Full <-> Strips = value 2 of the Menus byte;
         * greyed with Menus = Stock; choosing Strips says what it gives and costs */
        {
            const menu_def_t *sys = sm_def(SM_SYSTEM);
            char v[MENU_VALUE_MAX];
            int kind;
            set("X 0");
            PASS();
            f_set_menus = 0;
            CHECK(sys->nrows == 13 && !strcmp(sys->label(11), "Screen memory") && !strcmp(lv(sys, 11), "Full") && fits_side(sys, 11),
                  "System row 12: '%s' = %s", sys->label(11), lv(sys, 11));
            sys->change(11, 1);
            CHECK(f_set_menus == 2 && !strcmp(lv(sys, 11), "Strips") && !strcmp(lv(sys, 7), "List") && fits_side(sys, 11), "right: byte %u, %s, Menus %s", f_set_menus,
                  lv(sys, 11), lv(sys, 7));
            sys->change(11, 1);
            CHECK(f_set_menus == 0 && !strcmp(lv(sys, 11), "Full"), "right again: byte %u, %s", f_set_menus, lv(sys, 11));
            sys->change(11, -1);
            CHECK(f_set_menus == 2, "left: byte %u", f_set_menus);
            sys->change(7, 1);                           /* Menus -> Stock: strips go with it, and do not come back with List */
            CHECK(f_set_menus == 1, "Menus -> Stock from Strips: byte %u", f_set_menus);
            kind = sys->value(11, v);
            CHECK((kind & MV_GREY) && (kind & MV_KIND) == MV_TEXT && !strcmp(v, "Full"), "Menus = Stock: the row reads '%s', kind %02X", v, (unsigned)kind);
            sys->change(11, 1);
            sys->change(11, -1);
            CHECK(f_set_menus == 1, "the greyed row changed the byte: %u", f_set_menus);
            sys->change(7, 1);
            CHECK(f_set_menus == 0 && !(sys->value(11, v) & MV_GREY) && !strcmp(v, "Full"), "Menus -> List: byte %u, row '%s'", f_set_menus, v);
            f_set_menus = 0xA5;                          /* a byte that is neither: Full, and the row sets a clean value */
            CHECK(!strcmp(lv(sys, 11), "Full"), "byte A5 reads %s", lv(sys, 11));
            sys->change(11, 1);
            CHECK(f_set_menus == 2, "byte A5, right: %u", f_set_menus);
            f_set_menus = 0;

            /* by the keys of the scope: System, down to the last row, right, right */
            {
                uint8_t keep_cur = f_menu_cur, keep_vis = f_menu_visible;
                real_widths = 1;
                menus_reset();
                tap(9);
                for (int k = 0; k < 11; k++)
                    tap(12);
                CHECK(sm_shown(&S.menu) == SM_SYSTEM && S.menu.sel == 11 && drawn_is("12/13") && any_drawn("Screen memory") && any_drawn("Full"),
                      "the last row of the System list: list %d, sel %u", sm_shown(&S.menu), S.menu.sel);
                tap(14);
                CHECK(f_set_menus == 2 && any_drawn("Strips") && !strcmp(note_drawn(), "Frees 28 KB; redraws 0.2 s") &&
                      (int)f_text_width(note_drawn(), 0) <= menu_inner_width(&S.menu),
                      "Strips chosen: byte %u, notice '%s' (%u px of %d)", f_set_menus, note_drawn(), f_text_width(note_drawn(), 0), menu_inner_width(&S.menu));
                tap(14);
                CHECK(f_set_menus == 0 && any_drawn("Full") && !note_drawn()[0], "Full chosen: byte %u, notice '%s'", f_set_menus, note_drawn());
                tap(13);
                CHECK(f_set_menus == 2 && !strcmp(note_drawn(), "Frees 28 KB; redraws 0.2 s"), "Strips by the left arrow: byte %u, notice '%s'", f_set_menus, note_drawn());
                tap(12);                                 /* another key: the notice has been read */
                CHECK(!note_drawn()[0], "the notice stayed: '%s'", note_drawn());
                tap(8);
                real_widths = 0;
                f_set_menus = 0;
                f_menu_cur = keep_cur;
                f_menu_visible = keep_vis;
                PASS();
            }
        }

        /* 29e. safe mode (Back held while switching on) switches strips off for good: the byte the
         * firmware saves at power-off no longer says Strips; and it sets Menus = Stock back to List
         * (the way back the user asked for, 2026-12-04). Menus = List stays. */
        {
            static const uint8_t before[4] = {2, 1, 0, 0xA5}, after[4] = {0, 0, 0, 0xA5};
            for (unsigned k = 0; k < 4; k++) {
                f_set_menus = before[k];
                enter_safe();
                CHECK(S.magic == MAGIC_SAFE && f_set_menus == after[k], "safe mode with the Menus byte %02X: %02X afterwards", before[k], f_set_menus);
                STRIP_RESET();
                strip_st = ST_OWN;                       /* whatever the two bytes hold: the stock pass, the stock flush */
                strip_display();
                CHECK(n_render == 1 && render_arg[0] == fb && n_flush == 1 && !n_port && !n_push_open, "safe mode: %u passes, flush %u, %u words", n_render, n_flush, n_port);
            }
            f_set_menus = 2;                             /* Back pressed later than the first 10 s is an ordinary key */
            memset(&S, 0, sizeof S);
            f_ms = 60000;
            f_key_latch = 8;
            decode_task(2);
            f_key_latch = 0;
            CHECK(S.magic == MAGIC && f_set_menus == 2, "Back after the window: magic %08X, byte %u", (unsigned)S.magic, f_set_menus);
            f_set_menus = 0;
            strip_st = 0;
            memset(&S, 0, sizeof S);
            f_ms = 100000;
            decode_menu_enter(0);
            decode_task(2);
        }

        /* 29f. keys while strips draw (step 11). The key task has one slot for a key that came over USB
         * and only knows a panel key that is down when it looks; a pass with a frame is long. */
        {
            f_set_menus = 0;
            set("X 1");
            f_ms += 300;
            PASS();
            PASS();
            f_key_remote = 0;
            f_key_latch = 0;
            f_key_first = 0;
            f_key_raw = 0x3FF;
            /* three keys over USB before the key task has run: all three arrive, in order, one per pass */
            set("KEY 12");
            set("KEY 14");
            set("KEY 8");
            CHECK(f_key_remote == 12 && HEAD->kq_n == 2, "three keys at once: slot %u, %u waiting", f_key_remote, HEAD->kq_n);
            decode_task(2);
            CHECK(f_key_remote == 12 && HEAD->kq_n == 2, "the slot was not free: slot %u, %u waiting", f_key_remote, HEAD->kq_n);
            f_key_remote = 0;                            /* (the key task took it) */
            decode_task(2);
            CHECK(f_key_remote == 14 && HEAD->kq_n == 1, "second key: slot %u, %u waiting", f_key_remote, HEAD->kq_n);
            f_key_remote = 0;
            decode_task(2);
            CHECK(f_key_remote == 8 && HEAD->kq_n == 0, "third key: slot %u, %u waiting", f_key_remote, HEAD->kq_n);
            f_key_remote = 0;
            decode_task(2);
            CHECK(f_key_remote == 0, "a fourth key out of nothing: %u", f_key_remote);
            for (int k = 0; k < 12; k++)                 /* more than the queue holds: the first nine arrive (1 + 8) */
                set("KEY 1");
            CHECK(f_key_remote == 1 && HEAD->kq_n == 8, "twelve at once: slot %u, %u waiting", f_key_remote, HEAD->kq_n);
            for (int k = 0; k < 10; k++) {
                f_key_remote = 0;
                decode_task(2);
            }
            CHECK(f_key_remote == 0 && HEAD->kq_n == 0, "the queue did not empty: %u waiting", HEAD->kq_n);
            f_key_latch = 0;
            f_key_first = 0;

            /* no frame while keys keep coming; one 150 ms after the last; one after 1 s whatever comes */
            f_ms += 2000;
            S.seen_ms = f_ms;
            PASS();
            PASS();
            render_scene = 9;
            REFERENCE();
            STRIP_RESET();
            for (int k = 0; k < 4; k++) {                /* a key over USB every 60 ms: 4 passes, no frame */
                set("KEY 1");
                f_key_remote = 0;
                PASS();
                PASS();
            }
            CHECK(!n_port && !n_render_full, "frames while keys came: %u words", n_port);
            f_ms += 60;
            PASS();
            CHECK(!n_port, "a frame 120 ms after the last key: %u words", n_port);
            f_ms += 60;
            PASS();
            CHECK(n_port == 19200 && !memcmp(port_words, ref, 38400), "150 ms after the last key: %u words", n_port);
            PASS();
            render_scene = 10;
            REFERENCE();
            STRIP_RESET();
            for (int k = 0; k < 14; k++) {               /* keys every 60 ms for 840 ms more: no frame yet */
                set("KEY 1");
                f_key_remote = 0;
                PASS();
                PASS();
            }
            CHECK(!n_port, "a frame before the second was over: %u words", n_port);
            for (int k = 0; k < 8 && !n_port; k++) {     /* (250 ms after the frame before, then 1 s of waiting) */
                set("KEY 1");
                f_key_remote = 0;
                PASS();
                PASS();
            }
            CHECK(n_port == 19200 && !memcmp(port_words, ref, 38400), "keys without end: no frame after 1 s (%u words)", n_port);
            f_key_remote = 0;
            f_ms += 400;
            S.seen_ms = f_ms;
            PASS();
            PASS();

            /* a soft key that is drawn pressed (step 23): no frame while it is, so that a press costs one
             * frame - the one that shows what the key did - and not a second one for the pressed key.
             * A key that stays down gets its picture STRIP_KEY_MAX_MS after the first pass that waited. */
            render_scene = 60;
            REFERENCE();
            STRIP_RESET();
            f_hilite[1] = 1;
            for (int k = 0; k < 10; k++)                 /* 300 ms with the key shown down */
                PASS();
            CHECK(!n_port, "a frame while a soft key was drawn pressed: %u words", n_port);
            f_hilite[1] = 0;
            PASS();
            PASS();
            CHECK(n_port == 19200 && !memcmp(port_words, ref, 38400), "the soft key up again: %u words (one frame of the new picture expected)", n_port);
            f_ms += 400;
            S.seen_ms = f_ms;
            PASS();
            PASS();
            render_scene = 61;                           /* held: the picture comes after a second */
            REFERENCE();
            STRIP_RESET();
            f_hilite[1] = 1;
            {
                unsigned passes = 0;
                while (!n_port && passes < 60) {
                    PASS();
                    passes++;
                }
                CHECK(n_port == 19200 && passes >= 30 && passes <= 36, "a soft key held: %u words after %u passes of 30 ms (a frame after about 1 s expected)",
                      n_port, passes);
            }
            f_hilite[1] = 0;
            f_ms += 400;
            S.seen_ms = f_ms;
            PASS();
            PASS();

            /* a tap of a panel key inside a frame: down while strip 2 is drawn, up while strip 3 is.
             * The key task never sees it; it is handed over as a key of its own after the frame.
             * k: 0 the down arrow, 1 Back, 2 the Trigger key */
            for (int k = 0; k < 3; k++) {
                static const int key[3] = {12, 8, 17};
                memset(render_keys, 0, sizeof render_keys);
                render_keys[2] = key_code[key[k]];
                render_keys[3] = 0x3FF;
                render_scene = 20 + k;
                f_ms += 400;
                S.seen_ms = f_ms;
                f_key_latch = 0;
                f_key_first = 0;
                f_key_remote = 0;
                STRIP_RESET();
                PASS();
                CHECK(n_port == 19200 && f_key_remote == key[k] && HEAD->kq_n == 0, "tap of key %d inside a frame: slot %u, %u waiting, %u words", key[k], f_key_remote,
                      HEAD->kq_n, n_port);
                f_key_remote = 0;
                f_key_latch = 0;
                f_key_first = 0;
                memset(render_keys, 0, sizeof render_keys);
                PASS();
                PASS();
                CHECK(f_key_remote == 0, "the tap of key %d came twice", key[k]);
            }
            /* two taps inside one frame (down arrow in strip 1, right arrow in strip 3): both, in order */
            memset(render_keys, 0, sizeof render_keys);
            render_keys[1] = key_code[12];
            render_keys[2] = 0x3FF;
            render_keys[3] = key_code[14];
            render_keys[4] = 0x3FF;
            render_scene = 30;
            f_ms += 400;
            S.seen_ms = f_ms;
            f_key_remote = 0;
            f_key_latch = 0;
            STRIP_RESET();
            PASS();
            CHECK(f_key_remote == 12 && HEAD->kq_n == 1 && HEAD->kq[0] == 14, "two taps inside a frame: slot %u, %u waiting", f_key_remote, HEAD->kq_n);
            f_key_remote = 0;
            f_key_latch = 0;
            f_key_first = 0;
            memset(render_keys, 0, sizeof render_keys);
            PASS();
            CHECK(f_key_remote == 14 && HEAD->kq_n == 0, "the second tap: slot %u", f_key_remote);
            f_key_remote = 0;
            f_key_latch = 0;
            f_key_first = 0;
            PASS();
            /* not ours: a key the key task has seen (the scan holds it) that is let go inside the frame;
             * a key that goes down inside the frame and is still down at the end of the pass */
            for (int k = 0; k < 4; k++) {
                memset(render_keys, 0, sizeof render_keys);
                f_key_remote = 0;
                f_key_first = 0;
                if (k == 0) {                            /* an arrow the key task has stepped with */
                    f_key_raw = key_code[12];
                    f_key_latch = 12;
                    f_key_first = 1;
                    render_keys[2] = 0x3FF;
                } else if (k == 1) {                     /* another key the scan holds: its release is the scan's to deliver */
                    f_key_raw = key_code[8];
                    f_key_latch = 8;
                    render_keys[2] = 0x3FF;
                } else if (k == 2) {                     /* down inside the frame, still down */
                    f_key_raw = 0x3FF;
                    f_key_latch = 0;
                    render_keys[3] = key_code[12];
                } else {                                 /* two keys together inside the frame: no single key */
                    f_key_raw = 0x3FF;
                    f_key_latch = 0;
                    render_keys[2] = 0x2A5;
                    render_keys[3] = 0x3FF;
                }
                render_scene = 40 + k;
                f_ms += 1200;
                S.seen_ms = f_ms;
                STRIP_RESET();
                PASS();
                CHECK(n_port == 19200 && f_key_remote == 0 && HEAD->kq_n == 0, "case %d: a key that was not lost was handed over again: slot %u, %u waiting, %u words", k,
                      f_key_remote, HEAD->kq_n, n_port);
                f_key_raw = 0x3FF;
                f_key_latch = 0;
                f_key_first = 0;
                memset(render_keys, 0, sizeof render_keys);
                PASS();
                PASS();
                CHECK(f_key_remote == 0, "case %d: a key out of nothing afterwards: %u", k, f_key_remote);
            }
            /* an arrow from the queue: once the key task has taken it, that press is over (the scan's
             * release bookkeeping), so the same arrow pressed on the panel right after it steps again */
            f_key_remote = 0;
            set("KEY 12");
            set("KEY 12");
            f_key_remote = 0;
            decode_task(2);
            CHECK(f_key_remote == 12, "the waiting arrow: slot %u", f_key_remote);
            f_key_first = 1;                             /* (as the step leaves the pacing) */
            f_key_slot = 3;
            f_key_remote = 0;
            decode_task(2);
            CHECK(!f_key_first && f_key_slot == 100, "the arrow from the queue kept its pacing: first %u slot %u", (unsigned)f_key_first, (unsigned)f_key_slot);
            f_key_latch = 0;
            /* an arrow the key task knows, let go inside a frame: released at once */
            memset(render_keys, 0, sizeof render_keys);
            f_key_raw = key_code[12];
            f_key_latch = 12;
            f_key_first = 1;
            f_key_slot = 3;
            render_keys[2] = 0x3FF;
            render_keys[3] = key_code[12];               /* ... and pressed again: a new press, still down at the end */
            render_scene = 50;
            f_ms += 1200;
            S.seen_ms = f_ms;
            STRIP_RESET();
            PASS();
            CHECK(n_port == 19200 && !f_key_first && f_key_slot == 100 && f_key_remote == 0 && HEAD->kq_n == 0,
                  "let go and pressed again inside a frame: first %u slot %u, slot %u, %u waiting", (unsigned)f_key_first, (unsigned)f_key_slot, f_key_remote, HEAD->kq_n);
            f_key_raw = 0x3FF;
            f_key_latch = 0;
            f_key_first = 0;
            f_key_slot = 100;
            memset(render_keys, 0, sizeof render_keys);
            PASS();
            PASS();
            /* strips off: as before, the stock firmware's one slot (the later key replaces the earlier) */
            set("X 0");
            PASS();
            f_key_remote = 0;
            set("KEY 12");
            set("KEY 14");
            CHECK(f_key_remote == 14, "strips off, two keys at once: slot %u", f_key_remote);
            f_key_remote = 0;
            decode_task(2);
            CHECK(f_key_remote == 0, "strips off: a key from a queue: %u", f_key_remote);
            f_key_latch = 0;
            f_key_first = 0;
            f_key_raw = 0x3FF;
            render_scene = 0;
            f_ms += 400;
            S.seen_ms = f_ms;
            PASS();
        }

        /* bytes that are not a command: another block, safe mode, the first 10 s, a main loop that stands still */
        for (int k = 0; k < 5; k++) {
            uint32_t magic = S.magic, ms = f_ms, seen;
            strip_st = ST_OWN;                           /* (strips own the area; X 6 / X 7, whose bits were here too, are gone) */
            f_set_menus = 2;
            if (k == 0)
                S.magic = 0xDEC0DE08;
            if (k == 1)
                S.magic = MAGIC_SAFE;
            if (k == 2)
                f_ms = 9999;
            S.seen_ms = k == 3 ? f_ms + 50000 : k == 4 ? f_ms - 2000 : f_ms - 30;
            seen = S.seen_ms;
            STRIP_RESET();
            strip_display();
            CHECK(n_render == 1 && render_arg[0] == fb && n_flush == 1 && !n_port && !n_push_open && strip_st == (k < 2 ? ST_OWN : 0),
                  "stale state %d: %u passes, flush %u, port %u, state %u", k, n_render, n_flush, n_port, strip_st);
            (void)seen;
            S.magic = magic;
            f_ms = ms;
            S.seen_ms = f_ms;
            strip_st = 0;
        }
        f_set_menus = 0;
        text_paints = 0;
        f_redraw_all = 0;
        decode_task(2);
    }

    /* ---- 30. `:DECode? M`: the multimeter in one line (fw/meter.c meter_reply, meter_count) ---- */
    {
        static const char *const KEYS[] = {"fn", "range", "auto", "hold", "rel", "val", "unit", "ol", "seq", "scr", "n", "min", "avg", "max", "su", "q", "log", "rows"};
        uint32_t seq0;
        memset(&S, 0, sizeof S);
        decode_menu_enter(0);
        f_set_menus = 0;

        /* 30.1 the command form. `:DECode?` is the report it was; the text behind "? " chooses the meter
         * line by its first letter, either case; any other text is the report */
        meter_reset();
        sys_pass(30);
        CHECK(!strncmp(report(), "# proto=", 8) && strstr(reply, " build=") && !strstr(reply, "# dmm"), "`:DECode?` is not the report: %s", reply);
        CHECK(!strncmp(mq_arg(""), "# proto=", 8), "an empty argument is not the report: %s", reply);
        CHECK(!strncmp(mq_arg("M"), "# dmm ", 6) && mq_well_formed(), "`:DECode? M`: %s", reply);
        CHECK(!strncmp(mq_arg("m"), "# dmm ", 6) && !strncmp(mq_arg("METER"), "# dmm ", 6), "`:DECode? m` / `? METER`: %s", reply);
        CHECK(!strncmp(mq_arg("W 0 8"), "# proto=", 8) && !strncmp(mq_arg("X"), "# proto=", 8) && !strncmp(mq_arg(" M"), "# proto=", 8) &&
              !strncmp(mq_arg("1"), "# proto=", 8), "another text behind `:DECode? ` must give the report: %s", reply);
        CHECK(f_set_menus == 0 && !strip_st, "the query read the pointer it is called with as an argument (Menus byte %u)", f_set_menus);
        {
            const char *at = reply;                      /* every field once, in this order */
            mq();
            for (unsigned k = 0; k < sizeof KEYS / sizeof KEYS[0]; k++) {
                char pat[16];
                const char *f;
                snprintf(pat, sizeof pat, " %s=", KEYS[k]);
                f = strstr(reply, pat);
                CHECK(f && f >= at && !strstr(f + 1, pat) && f[strlen(pat)] != ' ' && f[strlen(pat)] != '\n', "field '%s' missing, empty, twice or out of order: %s", KEYS[k], reply);
                at = f ? f : at;
            }
        }
        /* ... and `:MEMory? W` after it is the window read it was; a plain `:MEMory?` sends the record */
        f_mode = 0;
        f_stopped = 1;
        f_depth_idx = 1;
        S.mem_both = 0;
        mq();
        mem_query_arg("W 0 16", -1);
        CHECK(host_n == 4 + 32 && host_rx[0] == 32 && !host_rx[1], "`:MEMory? W 0 16` after the meter query: %u bytes, length %u", host_n, host_rx[0]);
        mem_query(-1);
        CHECK(host_n == 4 + 8000 && host_rx[0] == (8000 & 255) && host_rx[1] == 8000 >> 8, "`:MEMory?` after the meter query: %u bytes", host_n);

        /* 30.2 outside multimeter mode: a short line that says so, nothing of the meter is touched */
        meter_reset();
        f_mode = 0;
        memset(msc_mem, 0x5A, sizeof msc_mem);
        seq0 = mm_seq;
        dmm_frame = 1;
        CHECK(!strcmp(mq(), "# dmm off mode=0\n# end\n"), "scope mode: '%s'", reply);
        f_mode = 1;
        CHECK(!strcmp(mq(), "# dmm off mode=1\n# end\n"), "generator mode: '%s'", reply);
        sys_pass(30);
        CHECK(msc_untouched_top() == FW_MSC_BUF_N && msc_canaries_ok() && mm_seq == seq0 && dmm_frame == 1,
              "outside the multimeter: sector buffer %u bytes untouched, counter %u -> %u, frame word %u",
              msc_untouched_top(), (unsigned)seq0, (unsigned)mm_seq, (unsigned)dmm_frame);

        /* 30.3 DC V: every field; the counter goes up by one for every frame of the chip and only then */
        meter_reset();
        sys_pass(30);
        settle("12.000", " V");
        seq0 = mm_seq;
        mq();
        CHECK(mq_well_formed() && mq_is("fn", "DCV") && mq_is("range", "20V") && mq_is("auto", "1") && mq_is("hold", "0") && mq_is("rel", "0") &&
              mq_is("val", "12.000") && mq_is("unit", "V") && mq_is("ol", "0") && mq_is("scr", "new") && mq_is("n", "0") && mq_is("min", "-") &&
              mq_is("avg", "-") && mq_is("max", "-") && mq_is("su", "-") && mq_is("q", "-") && mq_is("log", "off") && mq_is("rows", "0"),
              "DC V, nothing counted yet: %s", reply);
        feed("12.301", " V", 300);
        feed("12.388", " V", 300);
        feed("12.344", " V", 300);
        mq();
        CHECK(mm_seq == seq0 + 3 && atoi(mq_get("seq")) == (int)mm_seq, "three frames: counter %u -> %u, reply seq=%s", (unsigned)seq0, (unsigned)mm_seq, mq_get("seq"));
        sys_pass(300);                                   /* passes without a frame, and queries, do not count */
        sys_pass(300);
        mq();
        mq();
        CHECK(mm_seq == seq0 + 3 && atoi(mq_get("seq")) == (int)(seq0 + 3), "no frame: counter %u, reply seq=%s", (unsigned)mm_seq, mq_get("seq"));
        CHECK(mq_well_formed() && mq_is("val", "12.344") && mq_is("unit", "V") && mq_is("n", "3") && mq_is("min", "12.301000") && mq_is("avg", "12.344333") &&
              mq_is("max", "12.388000") && mq_is("su", "V") && mq_is("ol", "0"), "three readings: %s", reply);
        CHECK(!strcmp(stat(0), "12.301") && !strcmp(stat(2), "12.388") && !strcmp(stat(3), "3"), "the screen after the queries: MIN '%s' MAX '%s' n '%s'", stat(0), stat(2), stat(3));
        feed("012.34", " V", 300);                       /* as on the screen: leading zeros blanked */
        mq();
        CHECK(mq_is("val", "12.34") && mq_is("n", "4") && mq_is("min", "12.301000"), "leading zero: %s", reply);
        feed("-0.005", " V", 300);
        mq();
        CHECK(mq_is("val", "-0.005") && mq_is("min", "-0.005000") && mq_is("n", "5"), "negative reading: %s", reply);

        /* overload: the text, the mark, and the numbers stay; then a reading again */
        feed("OL", "", 300);
        mq();
        CHECK(mq_well_formed() && mq_is("val", "OL") && mq_is("ol", "1") && mq_is("unit", "-") && mq_is("n", "5") && mq_is("max", "12.388000"), "overload: %s", reply);
        feed(" OL", " V", 300);
        mq();
        CHECK(mq_is("val", "OL") && mq_is("ol", "1") && mq_is("unit", "V"), "overload with a unit: %s", reply);
        feed("0.000", " V", 300);
        mq();
        CHECK(mq_is("val", "0.000") && mq_is("ol", "0") && mq_is("n", "6"), "a zero reading is not an overload: %s", reply);

        /* manual range, relative, hold: the reading is the frozen one of the screen, frames go on counting */
        dmm_auto = 0;
        dmm_rel = 1;
        strcpy(dmm_rel_text, "1.000 V");
        settle("0.500", " V");
        feed("0.510", " V", 300);
        mq();
        CHECK(mq_is("auto", "0") && mq_is("rel", "1") && mq_is("hold", "0") && mq_is("val", "0.510") && mq_is("n", "1"), "manual, relative: %s", reply);
        dmm_hold = 1;
        seq0 = mm_seq;
        feed("9.999", " V", 300);
        feed("8.888", " mV", 300);
        mq();
        CHECK(mq_is("hold", "1") && mq_is("val", "0.510") && mq_is("unit", "V") && mq_is("n", "1") && mm_seq == seq0 + 2, "hold: %s (counter %u -> %u)", reply,
              (unsigned)seq0, (unsigned)mm_seq);
        dmm_hold = 0;
        dmm_auto = 1;
        dmm_rel = 0;

        /* 30.4 the other functions: names, range texts with "ohm" for the sign, units, the numbers' unit */
        {
            static const struct { uint8_t func, vsel, asel, range; const char *v, *u, *fn, *rng, *unit, *min, *su; } f[] = {
                {2, 0, 2, 0, "150.25", " mV", "DCmV", "200mV", "mV", "0.150250", "V"},
                {1, 1, 2, 4, "230.1", " V", "ACV", "750V", "V", "230.100000", "V"},
                {1, 0, 2, 0, "012.3", " mV", "ACmV", "200mV", "mV", "0.012300", "V"},
                {2, 1, 2, 4, "999.9", " V", "DCV", "1000V", "V", "999.900000", "V"},
                {5, 1, 2, 0, "199.99", " " OHM, "OHM", "200ohm", "ohm", "199.990", "ohm"},
                {5, 1, 2, 1, "1.234", " k" OHM, "OHM", "2kohm", "kohm", "1234.000", "ohm"},
                {5, 1, 2, 6, "10.00", " M" OHM, "OHM", "100Mohm", "Mohm", "10000000.000", "ohm"},
                {4, 1, 2, 2, "22.34", " nF", "CAP", "200nF", "nF", "22.3400", "nF"},
                {4, 1, 2, 4, "1.500", " uF", "CAP", "20uF", "uF", "1500.0000", "nF"},
                {7, 1, 2, 2, "1.250", " A", "DCA", "10A", "A", "1.250000", "A"},
                {7, 1, 1, 0, "100.00", " mA", "DCmA", "200mA", "mA", "0.100000", "A"},
                {7, 1, 0, 0, "050.0", " uA", "DCuA", "200mA", "uA", "0.000050", "A"},
                {6, 1, 2, 1, "0.500", " A", "ACA", "2A", "A", "0.500000", "A"},
                {6, 1, 1, 0, "20.00", " mA", "ACmA", "200mA", "mA", "0.020000", "A"},
                {3, 1, 2, 0, "0.5512", " V", "DIODE", "-", "V", "0.551200", "V"},
                {8, 1, 2, 0, "012.5", " " OHM, "CONT", "-", "ohm", "12.500", "ohm"}};
            for (unsigned k = 0; k < sizeof f / sizeof f[0]; k++) {
                meter_reset();
                dmm_func = f[k].func;
                dmm_vsel = f[k].vsel;
                dmm_asel = f[k].asel;
                dmm_range = f[k].range;
                sys_pass(30);
                settle(f[k].v, f[k].u);
                feed(f[k].v, f[k].u, 300);
                mq();
                CHECK(mq_well_formed() && mq_is("fn", f[k].fn) && mq_is("range", f[k].rng) && mq_is("unit", f[k].unit) && mq_is("n", "1") &&
                      mq_is("min", f[k].min) && mq_is("avg", f[k].min) && mq_is("max", f[k].min) && mq_is("su", f[k].su) && mq_is("ol", "0") &&
                      (f[k].func == 7 ? mq_is("q", "0.000mAh") : mq_is("q", "-")), "function %u (V sel %u, A sel %u, range %u): %s", f[k].func, f[k].vsel,
                      f[k].asel, f[k].range, reply);
            }
        }
        /* a range index the stock tables do not have, a function that is none */
        meter_reset();
        dmm_range = 9;
        sys_pass(30);
        mq();
        CHECK(mq_well_formed() && mq_is("range", "-") && mq_is("fn", "DCV"), "range index 9: %s", reply);
        dmm_func = 0;
        dmm_range = 2;
        sys_pass(30);
        mq();
        CHECK(mq_well_formed() && mq_is("fn", "DMM") && mq_is("range", "-"), "function 0: %s", reply);
        dmm_func = 2;

        /* 30.5 the charge while it is counted (DC current), as the screen has it */
        meter_reset();
        dmm_func = 7;
        dmm_asel = 2;
        dmm_range = 2;
        sys_pass(30);
        settle("1.000", " A");
        feed("1.000", " A", 1000);
        feed("1.000", " A", 1000);
        feed("1.000", " A", 1000);
        feed("1.000", " A", 600);
        mq();
        CHECK(mq_is("fn", "DCA") && mq_is("q", "0.833mAh") && mq_is("n", "4") && MM.charge == 3000000000000ll, "3 s of 1 A: %s (charge %lld)", reply, (long long)MM.charge);
        sys_pass(30);                                    /* (a frame is drawn before the pass takes its sample: one more) */
        CHECK(!strcmp(side_line(0), "0.833") && !strcmp(side_line(1), "mAh"), "the screen's charge is '%s%s', the reply's %s", side_line(0), side_line(1), mq_get("q"));

        /* 30.6 the log: off, on with the rows written, a file error */
        meter_reset();
        sys_pass(30);
        settle("1.000", " V");
        deckey(MM_KEY_SAVE);                             /* Save = Log to file on */
        for (int k = 0; k < 12; k++)
            feed("1.000", " V", 300);
        mq();
        CHECK(S.logging && S.logged >= 3 && mq_is("log", "on") && atoi(mq_get("rows")) == S.logged, "logging: %s (rows %u)", reply, S.logged);
        S.log_err = 7;
        mq();
        CHECK(mq_is("log", "err"), "file error: %s", reply);
        S.log_err = 0;
        deckey(MM_KEY_SAVE);
        sys_pass(30);
        mq();
        CHECK(!S.logging && mq_is("log", "off"), "log off: %s", reply);

        /* 30.7 the stock screen: the firmware's own text, no numbers of ours, the sector buffer untouched;
         * the counter still counts, and the frame word is marked (2), not cleared: the parser stores 1
         * again with the next frame, and the meter screen, if it is chosen then, finds a frame waiting
         * as it did when nothing touched the word */
        meter_reset();
        f_set_meter = 1;
        memset(msc_mem, 0x5A, sizeof msc_mem);
        seq0 = mm_seq;
        feed("012.34", " V", 300);
        CHECK(dmm_frame == 2 && mm_seq == seq0 + 1, "stock screen, a frame: frame word %u, counter %u -> %u", (unsigned)dmm_frame, (unsigned)seq0, (unsigned)mm_seq);
        sys_pass(300);
        sys_pass(300);
        CHECK(dmm_frame == 2 && mm_seq == seq0 + 1, "stock screen, no frame: frame word %u, counter %u", (unsigned)dmm_frame, (unsigned)mm_seq);
        feed(" 1.2345", " k" OHM, 300);
        mq();
        CHECK(mq_well_formed() && mm_seq == seq0 + 2 && mq_is("scr", "stock") && mq_is("val", "1.2345") && mq_is("unit", "kohm") && mq_is("ol", "0") &&
              mq_is("n", "0") && mq_is("min", "-") && mq_is("avg", "-") && mq_is("max", "-") && mq_is("su", "-") && mq_is("q", "-") && mq_is("fn", "DCV"),
              "stock screen: %s", reply);
        feed("OL", " M" OHM, 300);
        mq();
        CHECK(mq_is("val", "OL") && mq_is("ol", "1") && mq_is("unit", "Mohm"), "stock screen, overload: %s", reply);
        CHECK(msc_untouched_top() == FW_MSC_BUF_N && msc_canaries_ok(), "stock screen: the sector buffer was touched (%u bytes still as filled)", msc_untouched_top());
        rd("5.000", " V");                               /* a frame arrives, counted by the stock-screen pass ... */
        sys_pass(300);
        f_set_meter = 0;                                 /* ... then the meter screen is chosen: the frame is still its first sample */
        sys_pass(300);
        CHECK(mm_ok() && MM.skip == MM_SETTLE - 1 && dmm_frame == 0, "meter screen after the stock screen: skip %u (a frame was waiting: %u), frame word %u",
              MM.skip, MM_SETTLE - 1, (unsigned)dmm_frame);

        /* 30.8 the scope as a USB drive (a query over the serial port): the sector buffer is the drive's
         * and nothing of ours is written there; the meter screen goes on (since 2026-12-04), so the
         * frame is its sample and is counted. In the stock factory state nothing of ours runs. */
        meter_reset();
        f_usb_hid = 0;
        memset(msc_mem, 0x5A, sizeof msc_mem);
        seq0 = mm_seq;
        feed("3.300", " V", 300);
        mq();
        CHECK(mq_well_formed() && mq_is("scr", "new") && mq_is("val", "3.300") && mq_is("n", "0") && msc_untouched_top() == FW_MSC_BUF_N && msc_canaries_ok() &&
              dmm_frame == 0 && mm_seq == seq0 + 1, "drive mode: %s (%u bytes of the sector buffer as filled, frame word %u, counter %u -> %u)", reply,
              msc_untouched_top(), (unsigned)dmm_frame, (unsigned)seq0, (unsigned)mm_seq);
        f_usb_hid = 1;
        f_factory_menu = 1;
        dmm_frame = 0;
        feed("3.400", " V", 300);
        mq();
        CHECK(mq_is("scr", "stock") && mq_is("n", "0") && mq_is("val", "3.400") && dmm_frame == 1 && mm_seq == seq0 + 1, "factory menu (the drive counted one, it none): %s (frame word %u)", reply,
              (unsigned)dmm_frame);
        f_factory_menu = 0;

        /* 30.9 safe mode, and a block that is not ours: the line the report gives there, nothing else */
        meter_reset();
        sys_pass(30);
        {
            uint32_t magic = S.magic;
            S.magic = MAGIC_SAFE;
            seq0 = mm_seq;
            dmm_frame = 1;
            CHECK(!strncmp(mq(), "# safe mode", 11) && strstr(reply, "\n# end\n") && !strstr(reply, "dmm"), "safe mode: %s", reply);
            sys_pass(300);
            CHECK(mm_seq == seq0 && dmm_frame == 1 && S.magic == MAGIC_SAFE, "safe mode: counter %u -> %u, frame word %u", (unsigned)seq0, (unsigned)mm_seq, (unsigned)dmm_frame);
            S.magic = magic;
        }

        /* 30.10 whatever the block and the firmware's texts hold: one line of ASCII, every field there */
        for (int round = 0; round < 300; round++) {
            meter_reset();
            dmm_func = (uint8_t)(r32() % 11u);
            dmm_range = (uint8_t)r32();
            dmm_vsel = (uint8_t)(r32() % 3u);
            dmm_asel = (uint8_t)(r32() % 4u);
            dmm_auto = (uint8_t)(r32() % 3u);
            dmm_hold = (uint8_t)(r32() % 2u);
            dmm_rel = (uint8_t)(r32() % 3u);
            f_set_meter = round % 5 == 4;
            sys_pass(30);
            for (unsigned i = 0; i < sizeof MM; i++)
                ((uint8_t *)&MM)[i] = (uint8_t)r32();
            MM.magic = MM_MAGIC;
            MM.guard = MM_GUARD;
            for (unsigned i = 0; i < sizeof dmm_value; i++)      /* no terminator anywhere: 10 and 8 bytes are read, no more */
                dmm_value[i] = (char)(round & 1 ? r32() | 1 : "OL1.-9 0"[r32() % 8u]);
            for (unsigned i = 0; i < sizeof dmm_unit; i++)
                dmm_unit[i] = (char)(round & 2 ? r32() | 1 : " mVk\xCE\xA9" "A"[r32() % 7u]);
            mq();
            unsigned fields = 0;
            for (unsigned k = 0; k < sizeof KEYS / sizeof KEYS[0]; k++)
                fields += mq_get(KEYS[k])[0] > 1;
            CHECK(mq_well_formed() && fields == sizeof KEYS / sizeof KEYS[0] && msc_canaries_ok(), "garbage, round %d: %u fields, %u bytes: %s", round, fields,
                  reply_n, reply);
        }
        memset(dmm_value, 0, sizeof dmm_value);
        memset(dmm_unit, 0, sizeof dmm_unit);
        meter_reset();
        f_set_meter = 1;
        f_mode = 0;
        f_menu_cur = 0;
        decode_task(2);
    }
    /* grid brightness: bits 3..4 of the theme byte; palette register 0xCD (the plot's grid) is written on
     * every pass while it is not Normal. Row 13 "Grid" of the System list, `:DECode GRId <0..3>`. */
    {
        static const uint16_t want[4] = {0x9CD3, 0x4A69, 0x0000, 0xCE79};   /* stock grey / dim / off / bright */
        static const char *const names[4] = {"Normal", "Dim", "Off", "Bright"};
        const menu_def_t *sys = sm_def(SM_SYSTEM);
        memset(&S, 0, sizeof S);
        decode_menu_enter(0);
        f_mode = 0;
        f_ms = 900000;
        f_set_theme = 0;
        CHECK(sys->nrows == 13 && !strcmp(sys->label(12), "Grid") && !strcmp(lv(sys, 12), "Normal") && fits_side(sys, 12),
              "System row 13: '%s' = %s", sys->label(12), lv(sys, 12));
        counters_reset();
        decode_task(2);
        CHECK(n_pal == 0, "Grid Normal, stock theme: %u palette writes", n_pal);
        for (unsigned g = 1; g <= 3; g++) {
            sys->change(12, 1);
            CHECK(f_set_theme == g << 3 && !strcmp(lv(sys, 12), names[g]), "right: byte %02X, row '%s'", f_set_theme, lv(sys, 12));
            counters_reset();
            decode_task(2);
            CHECK(n_pal == 1 && pal_log_reg[0] == 0xCD && pal_log_val[0] == want[g], "Grid %s: %u palette writes, %02X = %04X", names[g], n_pal,
                  pal_log_reg[0], pal_log_val[0]);
        }
        counters_reset();
        sys->change(12, 1);                              /* round to Normal: the stock grey once, then nothing */
        CHECK(f_set_theme == 0 && n_pal == 1 && pal_log_reg[0] == 0xCD && pal_log_val[0] == 0x9CD3, "back to Normal: byte %02X, %u writes, %04X",
              f_set_theme, n_pal, pal_log_val[0]);
        counters_reset();
        decode_task(2);
        CHECK(n_pal == 0, "Normal again: %u palette writes", n_pal);
        sys->change(12, -1);                             /* left from Normal: Bright */
        CHECK(f_set_theme == 3 << 3, "left: byte %02X", f_set_theme);
        f_set_theme = 2 << 3 | 1;                        /* a theme and a grid level together */
        counters_reset();
        decode_task(2);
        CHECK(n_pal == 14 && pal_log_reg[12] == 0xCC && pal_log_reg[13] == 0xCD && pal_log_val[13] == 0x0000 && theme() == 1,
              "Matrix with the grid off: %u writes, last %02X = %04X, theme %u", n_pal, pal_log_reg[13], pal_log_val[13], theme());
        sys->change(6, 1);                               /* the Theme row keeps the grid bits ... */
        CHECK(f_set_theme == (2 << 3 | 2) && !strcmp(lv(sys, 6), "Synthwave") && !strcmp(lv(sys, 12), "Off"), "Theme right: byte %02X", f_set_theme);
        sys->change(12, 1);                              /* ... and the Grid row the theme */
        CHECK(f_set_theme == (3 << 3 | 2) && !strcmp(lv(sys, 6), "Synthwave"), "Grid right: byte %02X", f_set_theme);
        set("THE 4");                                    /* so does the command */
        CHECK(f_set_theme == (3 << 3 | 4), "THEme 4: byte %02X", f_set_theme);
        set("GRI 1");
        CHECK(f_set_theme == (1 << 3 | 4) && !strcmp(lv(sys, 12), "Dim"), "GRId 1: byte %02X", f_set_theme);
        set("GRI 4");                                    /* refused: unchanged */
        set("GRI");
        CHECK(f_set_theme == (1 << 3 | 4), "a refused GRId changed the byte: %02X", f_set_theme);
        set("GEN OFF");                                  /* GEN is still GEN */
        CHECK(f_set_theme == (1 << 3 | 4), "GEN changed the grid: %02X", f_set_theme);
        f_set_theme = 0xFF;                              /* any of bits 5..7: not ours, nothing is written */
        counters_reset();
        decode_task(2);
        CHECK(n_pal == 0 && theme() == 0 && !strcmp(lv(sys, 12), "Normal") && !strcmp(lv(sys, 6), "Stock"), "byte FF: %u writes, theme %u", n_pal, theme());
        f_set_theme = 1 << 3;                            /* safe mode: nothing */
        enter_safe();
        counters_reset();
        decode_task(2);
        CHECK(n_pal == 0, "safe mode with Grid Dim: %u palette writes", n_pal);
        f_set_theme = 0;
        memset(&S, 0, sizeof S);
        decode_menu_enter(0);
    }
    section31();
    section32();
    section33();
    section34();
    section35();
    section36();
    section37();
    section38();
    section39();
    section40();
    section41();
    section42();
    section43();
    section44();
    section46();
    section47();
    section48();
    section49();
    section50();
    section51();
    section52();
    section53();
    section54();
    section55();
    CHECK(!n_skewed, "%u samples were read from one FIFO register alone (the skewed record)", n_skewed);

    printf(failures ?"%d FAILURES\n" : "all passed\n", failures);
    return failures != 0;
}

/* ---- section 31: the long event list (step 6, stage A) -------------------------------------- */

/* A UART line as the scope samples it: bits of spb_q8 / 256 samples, sample k = the level at
 * k + 1/2; mark = +26, space = -24 (the generator's levels on CH1). */
typedef struct {
    int8_t  *out;
    unsigned max, n;
    uint32_t t_q8;                                       /* time of the next bit edge, in 1/256 sample */
    unsigned spb_q8;
} syn_t;

static void syn_run(syn_t *s, int mark, unsigned bits)
{
    s->t_q8 += bits * s->spb_q8;
    while (((uint32_t)s->n << 8) + 128 < s->t_q8 && s->n < s->max)
        s->out[s->n++] = (int8_t)(mark ? 26 : -24);
}

static void syn_byte(syn_t *s, unsigned v, unsigned stop_bits)
{
    syn_run(s, 0, 1);
    for (unsigned b = 0; b < 8; b++)
        syn_run(s, (v >> b) & 1, 1);
    syn_run(s, 1, stop_bits);
}

#define SYN_BRK 25u                                      /* bits of the BREAK: 100 us at 250 kbit/s */
#define SYN_MAB 3u                                       /* bits of the mark after it: 12 us */
/* `lead` bits of mark, a BREAK, the mark after it, the bytes with two stop bits, `tail` bits of
 * mark; `frames` times. Returns the samples written. */
static unsigned syn_dmx(int8_t *out, unsigned max, unsigned spb_q8, unsigned lead, const uint8_t *bytes, unsigned nb,
                        unsigned tail, unsigned frames)
{
    syn_t s = {out, max, 0, 0, spb_q8};
    for (unsigned f = 0; f < frames; f++) {
        syn_run(&s, 1, lead);
        syn_run(&s, 0, SYN_BRK);
        syn_run(&s, 1, SYN_MAB);
        for (unsigned k = 0; k < nb; k++)
            syn_byte(&s, bytes[k], 2);
        syn_run(&s, 1, tail);
    }
    return s.n;
}

static unsigned syn_uart(int8_t *out, unsigned max, unsigned spb_q8, unsigned lead, const uint8_t *bytes, unsigned nb, unsigned tail)
{
    syn_t s = {out, max, 0, 0, spb_q8};
    syn_run(&s, 1, lead);
    for (unsigned k = 0; k < nb; k++)
        syn_byte(&s, bytes[k], 1);
    syn_run(&s, 1, tail);
    return s.n;
}

/* Everything a reader can get out of an event list, as text: the events, and for every packet its
 * fields, every line of every page in every view, its summary line, the filters it passes and what
 * Learn takes from it. Positions are left out (the short list has none). */
static char *snap_p;
static void snap_put(int c) { *snap_p++ = (char)c; }
static void snapshot(const dec_t *d, char *out)
{
    static const uint8_t uid[6] = {0x7F, 0xF1, 0x00, 0x00, 0x01, 0x01};
    char line[PKT_LINE];
    pkt_t p;
    unsigned np = pkt_count(d);
    snap_p = out;
    snap_p += sprintf(snap_p, "events %u lost %u packets %u\n", ev_count(d), ev_lost(d), np);
    for (unsigned i = 0; i < ev_count(d); i++)
        snap_p += sprintf(snap_p, "%u:%02X ", ev_type(d, i), ev_val(d, i));
    for (unsigned k = 0; k < np; k++) {
        uint16_t pid = 0;
        uint8_t u[6] = {0};
        if (!pkt_get(d, k, &p)) {
            snap_p += sprintf(snap_p, "\nNO PACKET %u", k);
            continue;
        }
        snap_p += sprintf(snap_p, "\npacket %u: first %u n %u brk %u errs %u bits %u mab %u cs %d", k, p.first, p.n, p.brk, p.errs,
                          p.brk_bits, p.mab_us, pkt_rdm_cs(d, &p));
        for (int v = 0; v < VIEW_COUNT; v++) {
            unsigned pages = pkt_pages(d, &p, v);
            snap_p += sprintf(snap_p, "\n view %d kind %d pages %u", v, pkt_kind(d, &p, v), pages);
            for (unsigned pg = 0; pg < pages; pg++)
                for (unsigned l = 0; l < 4; l++)
                    if (pkt_line(d, k, pg, v, l, line))
                        snap_p += sprintf(snap_p, "\n  %u.%u %s", pg, l, line);
        }
        snap_p += sprintf(snap_p, "\n emit ");
        pkt_emit(d, k, snap_put);
        snap_p += sprintf(snap_p, "\n match");
        for (int f = 0; f < F_COUNT; f++)
            snap_p += sprintf(snap_p, " %d", pkt_match(d, k, f, 0x0060, uid));
        if (pkt_learn(d, k, &pid, u))
            snap_p += sprintf(snap_p, " learn %04X %02X%02X%02X%02X%02X%02X", pid, u[0], u[1], u[2], u[3], u[4], u[5]);
    }
    *snap_p = 0;
}

static char snap_a[400000], snap_b[400000];
static ev_t long_mem[2048 + 2];

static unsigned load_any(const char *name, int8_t *out, unsigned max)   /* from data/ or the low-rate captures; 0 = not there */
{
    static const char *const dirs[] = {"data/", "../../../../low_rate/device/", "../../experiments/low_rate/device/"};
    for (unsigned d = 0; d < 3; d++) {
        char path[200];
        snprintf(path, sizeof path, "%s%s", dirs[d], name);
        FILE *fp = fopen(path, "rb");
        if (fp) {
            unsigned n = (unsigned)fread(out, 1, max, fp);
            fclose(fp);
            return n;
        }
    }
    return 0;
}

/* The same samples decoded once into the short list and once into the long one (as the host tools
 * do it: threshold and auto-baud from the samples, no slicer); the two snapshots must be equal. */
static void both_stores(const char *name, const int8_t *s, unsigned n)
{
    static dec_t a, b;
    static th_t t;
    static ab_t ab;
    th_init(&t);
    for (unsigned i = 0; i < n; i++)
        th_feed(&t, s[i]);
    int16_t th = th_estimate(&t, (uint16_t)n);
    ab_init(&ab, th);
    for (unsigned i = 0; i < n; i++)
        ab_feed(&ab, s[i]);
    uint16_t spb = ab_estimate_q8(&ab);
    if (th == -32768 || !spb) {
        CHECK(0, "%s: no levels or no bit rate", name);
        return;
    }
    pkt_proto(P_DMX);
    dec_init(&a, th, spb, 8, 2);
    dec_init(&b, th, spb, 8, 2);
    dec_long(&b, long_mem, 2048, 0);
    for (unsigned i = 0; i < n; i++) {
        dec_feed(&a, s[i]);
        dec_feed(&b, s[i]);
    }
    unsigned late = 0;                                   /* the long list also marks the bytes before the first BREAK as not in */
    for (unsigned i = 0, brk = 0; i < ev_count(&b); i++) {   /* sync (EV_WEAK, section 44.5), which the short one cannot hold: */
        brk |= ev_type(&b, i) == EV_BREAK;               /* none after it, and compared without it */
        late += brk && ev_weak(&b, i);
        long_mem[i].type &= 3u;
    }
    CHECK(!late, "%s: %u bytes after the first BREAK marked not in sync", name, late);
    snapshot(&a, snap_a);
    snapshot(&b, snap_b);
    CHECK(ev_count(&a) && ev_count(&a) < DEC_MAX_EVENTS && !ev_lost(&a) && !strcmp(snap_a, snap_b),
          "%s: the two stores differ (%u / %u events, %u lost)", name, ev_count(&a), ev_count(&b), ev_lost(&a));
    for (unsigned i = 0; i < ev_count(&b); i++) {        /* positions: in the record, in order, a byte at least 9 bits after the one before */
        unsigned p = ev_pos(&b, i), q = i ? ev_pos(&b, i - 1) : 0;
        int bytes = i && ev_type(&b, i) == EV_BYTE && ev_type(&b, i - 1) == EV_BYTE;
        if (p >= n || p < q || (bytes && (p - q) * 256u < 9u * spb) || ev_pos(&a, i) != EV_NO_POS) {
            CHECK(0, "%s: event %u at sample %u (the one before at %u, %u samples, spb %.2f)", name, i, p, q, n, spb / 256.0);
            break;
        }
    }
}

static void both_proto(const char *name, int proto, uint32_t rate, uint16_t spb)
{
    static int8_t buf[20000];
    static dec_t d[2];
    static proto_t pr[2];
    unsigned n = load_any(name, buf, sizeof buf), two = proto_channels(proto) == 2, ns = two ? n / 2 : n, bad = 0;
    if (!n) {
        SKIP("%s missing", name);
        return;
    }
    pkt_proto(proto);
    for (unsigned k = 0; k < 2; k++) {
        dec_init(&d[k], 0, 0x100, 8, 1);
        if (k)
            dec_long(&d[k], long_mem, 2048, 0);
        proto_init(&pr[k], proto, rate, spb);
        for (unsigned i = 0; i < ns; i++) {
            unsigned before = ev_count(&d[k]);
            if (two)
                proto_feed2(&pr[k], proto, &d[k], buf[2 * i] > 0, buf[2 * i + 1] > 0);
            else
                proto_feed1(&pr[k], proto, &d[k], buf[i] > 0);
            for (unsigned e = before; k && e < ev_count(&d[k]); e++)
                bad += ev_pos(&d[k], e) != i;            /* the sample that completed the event */
        }
        proto_finish(&pr[k], proto, &d[k]);
    }
    snapshot(&d[0], snap_a);
    snapshot(&d[1], snap_b);
    CHECK(ev_count(&d[0]) >= 4 && !strcmp(snap_a, snap_b) && !bad, "%s: the two stores differ (%u / %u events), %u positions wrong", name,
          ev_count(&d[0]), ev_count(&d[1]), bad);
    pkt_proto(P_DMX);
}

/* The freed area behind the long list (and all of it with strips off) keeps this pattern */
#define AREA_LIST_BYTES (2048u * 4u)
static void area_fill(void)
{
    memset(f_fa.b + 64, 0x77, 28734);
}
static unsigned area_changed(unsigned from)              /* bytes of the area from `from` on that are not the pattern */
{
    unsigned n = 0;
    for (unsigned i = from; i < 28734; i++)
        n += f_fa.b[64 + i] != 0x77;
    return n;
}

static void strips_set(int on)                           /* strips on = the freed area is ours */
{
    f_mode = 0;
    f_menu_cur = 6;
    f_menu_visible = 1;
    set(on ? "X 1" : "X 0");
    f_ms += 300;
    PASS();
    PASS();
}

/* Row `row` of the Details list as it is now (step 22), "name|value" */
static const char *details(unsigned row)
{
    static char t[4][96];
    static unsigned k;
    char v[MENU_VALUE_MAX];
    char *o = t[k++ & 3];
    res_value(row, v);
    snprintf(o, 96, "%s|%s", res_label(row), v);
    return o;
}

static int details_is(unsigned row, const char *name, const char *value)
{
    char want[96];
    snprintf(want, sizeof want, "%s|%s", name, value);
    return !strcmp(details(row), want);
}

static unsigned sdraw(void)                              /* our part of a strip pass: the texts drawn */
{
    counters_reset();
    ui_draw(fbmem + 64);
    return n_draws;
}

static void show31(const char *title, int with_report)   /* SHOW31=1 test_ui: what section 31 has on screen and in the report */
{
    if (!getenv("SHOW31"))
        return;
    printf("---- %s\n", title);
    for (unsigned k = 0, y = 0; k < n_draws && k < MAXD; k++) {
        printf("%s%s", k && drawn_y[k] != (int)y ? "\n  | " : k ? " " : "  | ", drawn[k]);
        y = (unsigned)drawn_y[k];
    }
    printf("\n");
    if (with_report)
        printf("%s", report());
}

/* the report without what differs between two runs of the same decode (time, strips, the store) */
static char *untrig(char *s);                            /* below */
static unsigned unwrap(const char *in, char *out);        /* below */
static void report_core(char *out, unsigned max)
{
    static const char *const cut[] = {" list=", " up=", " sf=", " sp=", " st="};
    snprintf(out, max, "%s", report());
    for (unsigned c = 0; c < 5; c++) {
        char *p = strstr(out, cut[c]), *e;
        if (p) {
            for (e = p + 1; *e && *e != ' ' && *e != '\n'; e++)
                ;
            memmove(p, e, strlen(e) + 1);
        }
    }
    unwrap(out, out);                                    /* (a longer line wraps elsewhere: in place, it only takes out) */
    untrig(out);                                         /* (only the long list has positions) */
}

/* the reply as the host must read it: every line break that is followed by '+' taken out with the '+';
 * returns the longest line after the first */
static unsigned unwrap(const char *in, char *out)
{
    unsigned longest = 0, len = 0, line = 0;
    for (const char *p = in; *p; p++) {
        if (*p == '\n') {
            if (line && len > longest)
                longest = len;
            line++;
            len = 0;
            if (p[1] == '+') {
                p++;
                continue;
            }
        } else {
            len++;
        }
        *out++ = *p;
    }
    *out = 0;
    return longest;
}

/* the report without each packet's time from the trigger (section 54, "trig=<time> " in front of a packet line): for
 * comparing the packets' text with a store that has no positions (the short list) or a reply recorded before it */
static char *untrig(char *s)
{
    char *r = s, *w = s;
    int bol = 1;
    while (*r) {
        if (bol && !strncmp(r, "trig=", 5)) {
            while (*r && *r != ' ' && *r != '\n')
                r++;
            if (*r == ' ')
                r++;
            continue;
        }
        bol = *r == '\n';
        *w++ = *r++;
    }
    *w = 0;
    return s;
}

static int same_but_cut(const char *mine, size_t n, const char *theirs);   /* below, with report_of */
static void section31(void)
{
    static uint8_t dmx[513], rdm[257], b236[236], big[2100];
    static char line[PKT_LINE], want[8192], core_a[16384], core_b[16384];
    static dec_t ds, dl;
    uint8_t *fb = fbmem + 64;
    pkt_t p;
    unsigned n, sum = 0;
    int ys[48], p0, p1, solid;

    for (unsigned k = 0; k < 513; k++)
        dmx[k] = (uint8_t)k;                             /* start code 0, slot s = s mod 256 */
    for (unsigned k = 0; k < 236; k++)
        b236[k] = (uint8_t)k;
    for (unsigned k = 0; k < 2100; k++)
        big[k] = (uint8_t)((k * 37 + 11) | 0x80);
    memset(rdm, 0, sizeof rdm);                          /* a GET_RESP with 231 bytes of parameter data: 257 bytes, the longest RDM message */
    memcpy(rdm, "\xCC\x01\xFF\x7F\xF1\x00\x00\x01\x01\x7F\xF2\x00\x00\x00\x45\x4A", 16);
    rdm[20] = 0x21;
    rdm[22] = 0x60;
    rdm[23] = 231;
    for (unsigned k = 0; k < 231; k++)
        rdm[24 + k] = (uint8_t)(k * 7 + 3);
    for (unsigned k = 0; k < 255; k++)
        sum += rdm[k];
    rdm[255] = (uint8_t)(sum >> 8);
    rdm[256] = (uint8_t)sum;

    /* 31a. the two stores behind one interface, without the scope: a whole DMX frame (start code and
     * 512 slots) at 4 samples a bit. The short list keeps 232 events and counts the rest as lost;
     * the long list keeps all 515 with the sample each began at. */
    n = syn_dmx(deep, sizeof deep, 4 << 8, 40, dmx, 513, 20, 1);
    CHECK(n == (40 + 28 + 513 * 11 + 20) * 4, "the synthetic frame: %u samples", n);
    pkt_proto(P_DMX);
    dec_init(&ds, 1, 4 << 8, 8, 2);
    dec_init(&dl, 1, 4 << 8, 8, 2);
    memset(long_mem, 0xA5, sizeof long_mem);
    dec_long(&dl, long_mem, 2048, 7);
    for (unsigned i = 0; i < n; i++) {
        dec_feed(&ds, deep[i]);
        dec_feed(&dl, deep[i]);
    }
    CHECK(ev_count(&ds) == 232 && ev_lost(&ds) == 255 && ev_room(&ds) == 232 && ev_pos(&ds, 5) == EV_NO_POS && ds.nev == 232,
          "short list: %u events, %u lost, room %u", ev_count(&ds), ev_lost(&ds), ev_room(&ds));
    CHECK(ev_count(&dl) == 515 && !ev_lost(&dl) && ev_room(&dl) == 2048 && long_mem[2048].pos == 0xA5A5 && long_mem[515].val == 0xA5,
          "long list: %u events, %u lost, room %u", ev_count(&dl), ev_lost(&dl), ev_room(&dl));
    CHECK(ev_type(&dl, 0) == EV_BREAK && ev_val(&dl, 0) == 25 && ev_pos(&dl, 0) == 160 && ev_type(&dl, 1) == EV_MAB && ev_val(&dl, 1) == 12 &&
          ev_pos(&dl, 1) == 272, "BREAK %u bits at %u, mark %u at %u", ev_val(&dl, 0), ev_pos(&dl, 0), ev_val(&dl, 1), ev_pos(&dl, 1));
    {
        unsigned bad = 0, differ = 0;
        for (unsigned k = 0; k < 513; k++)
            bad += ev_type(&dl, 2 + k) != EV_BYTE || ev_val(&dl, 2 + k) != (k & 255) || ev_pos(&dl, 2 + k) != 272 + 44 * k;
        for (unsigned i = 0; i < 232; i++)
            differ += ev_type(&ds, i) != ev_type(&dl, i) || ev_val(&ds, i) != ev_val(&dl, i);
        CHECK(!bad && !differ, "%u of 513 bytes wrong in the long list; %u of the first 232 events differ between the lists", bad, differ);
    }
    CHECK(pkt_count(&dl) == 1 && pkt_get(&dl, 0, &p) && p.first == 2 && p.n == 513 && p.brk && !p.errs && p.brk_bits == 25 && p.mab_us == 12 &&
          !pkt_get(&dl, 1, &p), "the frame as a packet: first %u, %u bytes, break %u", p.first, p.n, p.brk_bits);
    pkt_get(&dl, 0, &p);
    CHECK(pkt_kind(&dl, &p, VIEW_AUTO) == PK_DMX && pkt_pages(&dl, &p, VIEW_AUTO) == 18 && pkt_pages(&dl, &p, VIEW_HEX) == 15,
          "pages: %u in the DMX view, %u raw", pkt_pages(&dl, &p, VIEW_AUTO), pkt_pages(&dl, &p, VIEW_HEX));
    CHECK(pkt_line(&dl, 0, 8, VIEW_AUTO, 0, line) && !strcmp(line, "1/1 DMX  slots 241-270 of 512  brk 100 mab 12"), "page 9, head: '%s'", line);
    CHECK(pkt_line(&dl, 0, 8, VIEW_AUTO, 1, line) && !strcmp(line, "241: 241 242 243 244 245 246 247 248 249 250"), "page 9, line 1: '%s'", line);
    CHECK(pkt_line(&dl, 0, 8, VIEW_AUTO, 3, line) && !strcmp(line, "261:   5   6   7   8   9  10  11  12  13  14"), "page 9, line 3: '%s'", line);
    CHECK(pkt_line(&dl, 0, 17, VIEW_AUTO, 0, line) && !strcmp(line, "1/1 DMX  slots 511-512 of 512  brk 100 mab 12"), "last page, head: '%s'", line);
    CHECK(pkt_line(&dl, 0, 17, VIEW_AUTO, 1, line) && !strcmp(line, "511: 255   0") && !pkt_line(&dl, 0, 17, VIEW_AUTO, 2, line),
          "last page, line 1: '%s'", line);
    CHECK(pkt_line(&dl, 0, 14, VIEW_HEX, 0, line) && !strcmp(line, "1/1 BREAK + 513 bytes  p15/15"), "raw, last page, head: '%s'", line);
    CHECK(pkt_line(&dl, 0, 14, VIEW_HEX, 1, line) && !strcmp(line, "F8 F9 FA FB FC FD FE FF 00 "), "raw, last page: '%s'", line);
    {
        char *w = want + sprintf(want, "DMX n=512 brk=100us mab=12us len=22684us:");
        for (unsigned s = 1; s <= 512; s++)
            w += sprintf(w, " %u", s & 255);
        snap_p = snap_a;
        pkt_emit(&dl, 0, snap_put);
        *snap_p = 0;
        CHECK(!strcmp(snap_a, want), "the frame's summary line: %u characters, %u expected", (unsigned)strlen(snap_a), (unsigned)strlen(want));
    }
    CHECK(pkt_match(&dl, 0, F_DMX, 0, rdm) && pkt_match(&dl, 0, F_ANY, 0, rdm) && !pkt_match(&dl, 0, F_RDM, 0, rdm), "filters on the long frame");
    /* ... which the short list cuts off, as before */
    CHECK(pkt_get(&ds, 0, &p) && p.n == 230 && pkt_pages(&ds, &p, VIEW_AUTO) == 8 && pkt_line(&ds, 0, 7, VIEW_AUTO, 0, line) &&
          !strcmp(line, "1/1 DMX  slots 211-229 of 229  brk 100 mab 12"), "the short list: %u bytes, '%s'", p.n, line);

    /* the longest RDM message: 257 bytes. Whole in the long list (checksum right, the parameter
     * data on pages of its own), cut in the short one */
    n = syn_dmx(deep, sizeof deep, 4 << 8, 40, rdm, 257, 20, 1);
    dec_init(&ds, 1, 4 << 8, 8, 2);
    dec_init(&dl, 1, 4 << 8, 8, 2);
    dec_long(&dl, long_mem, 2048, 7);
    for (unsigned i = 0; i < n; i++) {
        dec_feed(&ds, deep[i]);
        dec_feed(&dl, deep[i]);
    }
    CHECK(ev_count(&dl) == 259 && pkt_count(&dl) == 1 && pkt_get(&dl, 0, &p) && p.n == 257 && pkt_rdm_cs(&dl, &p) == 1 &&
          pkt_kind(&dl, &p, VIEW_AUTO) == PK_RDM && pkt_pages(&dl, &p, VIEW_AUTO) == 8 && pkt_pages(&dl, &p, VIEW_RDM) == 8,
          "RDM, 257 bytes: %u events, %u bytes, checksum %d, %u pages", ev_count(&dl), p.n, pkt_rdm_cs(&dl, &p), pkt_pages(&dl, &p, VIEW_AUTO));
    CHECK(pkt_line(&dl, 0, 0, VIEW_AUTO, 0, line) && !strcmp(line, "1/1 RDM GET_RESP ACK cs OK  brk 100 mab 12"), "RDM head: '%s'", line);
    CHECK(pkt_line(&dl, 0, 0, VIEW_AUTO, 1, line) && !strcmp(line, "7FF2:00000045 > 7FF1:00000101  tn 4A"), "RDM line 1: '%s'", line);
    CHECK(pkt_line(&dl, 0, 0, VIEW_AUTO, 2, line) && !strcmp(line, "PID 0060 DEVICE_INFO  msgs 0  sub 0"), "RDM line 2: '%s'", line);
    CHECK(pkt_line(&dl, 0, 0, VIEW_AUTO, 3, line) && !strcmp(line, "PD 231: 03 0A 11 18 1F 26 2D 34 3B 42 49 50 ..."), "RDM line 3: '%s'", line);
    CHECK(pkt_line(&dl, 0, 1, VIEW_AUTO, 0, line) && !strcmp(line, "1/1 RDM PD 13-48 of 231"), "RDM page 2, head: '%s'", line);
    CHECK(pkt_line(&dl, 0, 1, VIEW_AUTO, 1, line) && !strcmp(line, "57 5E 65 6C 73 7A 81 88 8F 96 9D A4 "), "RDM page 2, line 1: '%s'", line);
    CHECK(pkt_line(&dl, 0, 7, VIEW_AUTO, 0, line) && !strcmp(line, "1/1 RDM PD 229-231 of 231"), "RDM last page, head: '%s'", line);
    CHECK(pkt_line(&dl, 0, 7, VIEW_AUTO, 1, line) && !strcmp(line, "3F 46 4D ") && !pkt_line(&dl, 0, 7, VIEW_AUTO, 2, line), "RDM last page: '%s'", line);
    {
        char *w = want + sprintf(want, "RDM GET_RESP 7FF2:00000045>7FF1:00000101 tn=4A port/resp=0 sub=0 pid=0060(DEVICE_INFO) pd=");
        uint16_t pid = 0;
        uint8_t u[6] = {0};
        for (unsigned k = 0; k < 231; k++)
            w += sprintf(w, "%02X", rdm[24 + k]);
        sprintf(w, " cs=OK brk=100us mab=12us");
        snap_p = snap_a;
        pkt_emit(&dl, 0, snap_put);
        *snap_p = 0;
        CHECK(!strcmp(snap_a, want), "the message's summary line: '%s'", snap_a);
        CHECK(pkt_match(&dl, 0, F_RDM, 0, rdm) && pkt_match(&dl, 0, F_RESP, 0, rdm) && pkt_match(&dl, 0, F_PID, 0x60, rdm) &&
              pkt_match(&dl, 0, F_UID, 0, rdm + 3) && pkt_learn(&dl, 0, &pid, u) && pid == 0x60 && !memcmp(u, rdm + 9, 6), "filters and Learn on the long message");
    }
    CHECK(pkt_get(&ds, 0, &p) && p.n == 230 && pkt_rdm_cs(&ds, &p) == -1 && pkt_line(&ds, 0, 0, VIEW_AUTO, 0, line) &&
          !strcmp(line, "1/1 RDM GET_RESP ACK cs cut  brk 100 mab 12") && !pkt_match(&ds, 0, F_RDM, 0, rdm),
          "the short list: %u bytes, checksum %d, '%s'", p.n, pkt_rdm_cs(&ds, &p), line);
    /* a long list that is full counts what it drops and writes nothing behind its end */
    n = syn_dmx(deep, sizeof deep, 4 << 8, 40, dmx, 513, 20, 1);
    memset(long_mem, 0xA5, sizeof long_mem);
    dec_init(&dl, 1, 4 << 8, 8, 2);
    dec_long(&dl, long_mem, 100, 7);
    for (unsigned i = 0; i < n; i++)
        dec_feed(&dl, deep[i]);
    CHECK(ev_count(&dl) == 100 && ev_lost(&dl) == 415 && ev_room(&dl) == 100 && long_mem[100].pos == 0xA5A5 && long_mem[100].type == 0xA5 &&
          long_mem[99].val == 97, "a full long list: %u events, %u lost", ev_count(&dl), ev_lost(&dl));
    /* a slicer in front makes every edge late by the same number of samples: taken off the positions */
    {
        slice_t sl;
        dec_init(&dl, 1, 4 << 8, 8, 2);
        dec_long(&dl, long_mem, 2048, 7);
        dl.lag = 2;
        slice_init(&sl, 1, 3, 3);
        for (unsigned i = 0; i < n; i++)
            dec_feed(&dl, slice_feed(&sl, deep[i]) ? 127 : -128);
        CHECK(ev_count(&dl) == 515 && ev_pos(&dl, 0) == 160 && ev_pos(&dl, 1) == 272 && ev_pos(&dl, 2) == 272 && ev_pos(&dl, 514) == 272 + 44 * 512,
              "behind a slicer: %u events, the first at %u %u %u, the last at %u", ev_count(&dl), ev_pos(&dl, 0), ev_pos(&dl, 1), ev_pos(&dl, 2), ev_pos(&dl, 514));
    }

    /* 31b. records that fit the short list read the same from both: every capture of fw/test/data,
     * the generator and bus captures at 1 MSa/s of the low-rate experiment, and the other protocols */
    {
        static const char *const files[] = {
            "packet_1.bin", "packet_2.bin", "packet_3.bin", "packet_4.bin", "packet_5_below_zero.bin", "packet_6_noisy_idle.bin",
            "hunt_8k_1.bin", "hunt_8k_1b.bin", "hunt_8k_2.bin", "hunt_8k_3.bin", "hunt_8k_after_recovery.bin", "hunt_8k_r1.bin", "hunt_8k_r2.bin",
            "hunt_8k_r3.bin", "hunt_8k_s1.bin", "hunt_8k_s2.bin", "hunt_8k_s3.bin", "hunt_8k_s4.bin", "hunt_8k_s5.bin", "hunt_8k_t1.bin",
            "hunt_8k_t2.bin", "hunt_8k_t3.bin", "hunt_v4_1.bin", "meas_ch1.bin", "fft_ch1.bin", "usb_mem.bin", "synth_dmx.bin", "synth_dub.bin",
            "gen_dmx_inverted_1M_0.bin", "gen_dmx_inverted_1M_3.bin", "bus_rdm_1M_1.bin", "bus_rdm_1M_2.bin", "bus_rdm_1M_3.bin", "bus_rdm_1M_4.bin",
            "bus_rdm_1M_5.bin", "bus_rdm_1M_6.bin", "bus_rdm_1M_7.bin", "bus_rdm_1M_8.bin"};
        static int8_t buf[16384];
        unsigned done = 0;
        for (unsigned f = 0; f < sizeof files / sizeof files[0]; f++) {
            unsigned len = load_any(files[f], buf, sizeof buf);
            if (!len) {
                SKIP("%s missing", files[f]);  /* (the low-rate captures are outside fw/test: their absence is no failure) */
                continue;
            }
            both_stores(files[f], buf, len);
            done++;
        }
        both_proto("synth_i2c.bin", P_I2C, 1000000, 0);
        both_proto("synth_spi.bin", P_SPI, 1000000, 0);
        both_proto("synth_can.bin", P_CAN, 1000000, 8 << 8);
        both_proto("synth_ws2812.bin", P_WS2812, 50000000, 0);
        both_proto("synth_ir.bin", P_IR, 100000, 0);
        printf("long list: %u captures and 5 protocol files read the same from both stores\n", done);
    }

    /* 31c. on the scope, strips off: the list is the short one, as before. A DMX frame of 236 bytes at
     * 3 samples a bit fills the 8000-sample record: 238 events, of which 232 are kept. */
    memset(&S, 0, sizeof S);
    f_ms = 900000;
    f_set_menus = f_set_theme = f_set_style = 0;
    f_mode = 0;
    f_stopped = 1;
    f_depth_idx = 1;
    f_rate_idx = 13;
    f_usb_hid = 1;
    f_open_fail = 0;
    deep_n = 0;
    sm_reset();
    strip_reset();
    decode_menu_enter(0);
    strips_set(0);
    S.place = PLACE_BOTTOM;
    S.view = VIEW_AUTO;
    S.ch = SRC_CH1;
    memset(sig[1], 0, sizeof sig[1]);
    n = syn_dmx(sig[0], 8000, 3 << 8, 10, b236, 236, 400, 1);
    CHECK(n == 8000, "the 3-samples-a-bit frame: %u samples", n);
    area_fill();
    set("RUN");
    CHECK(S.status == ST_OK && S.spb_q8 == 0x300 && !S.dec.use_ll && S.dec.nev == 232 && ev_count(&S.dec) == 232 && ev_lost(&S.dec) == 6 &&
          !area_changed(0), "strips off: status %u, spb %x, %u events, %u lost, %u bytes of the area written", S.status, S.spb_q8, ev_count(&S.dec),
          ev_lost(&S.dec), area_changed(0));
    CHECK(strstr(report(), " events=232 lost=6 weak=0 list=short packets=1 "), "strips off, report: %s", reply);
    frame(ys, &p0, &p1, &solid);
    CHECK(drawn_is("1/1 DMX  229 slots  brk 100 mab 12"), "strips off, the frame: '%s'", drawn[0]);
    S.view = VIEW_HEX;
    frame(ys, &p0, &p1, &solid);
    sprintf(want, "spb 3.00 thr %d 232+ ev", S.thresh);
    CHECK(drawn_is(want) && n_draws == 1, "strips off, hex head: '%s' ('%s' expected), %u texts", drawn[0], want, n_draws);
    soft_key(1);                                         /* Details: every event of the short list, five a row */
    CHECK(list_open() && res_rows() == 47 && details_is(0, "0", "BK MB 00 01 02") && details_is(46, "230", "E4 E5"),
          "strips off, the events as a list: %u rows, the first '%s', the last '%s'", res_rows(), details(0), details(46));
    soft_key(1);
    CHECK(!list_open(), "strips off: Details again left the list open");
    S.view = VIEW_AUTO;
    report_core(core_a, sizeof core_a);
    snapshot(&S.dec, snap_a);
    /* a short result does not live in the area: it is still there after the multimeter */
    f_mode = 2;
    overlay_flush(fb);
    f_mode = 0;
    decode_task(2);
    frame(ys, &p0, &p1, &solid);
    CHECK(S.status == ST_OK && drawn_is("1/1 DMX  229 slots  brk 100 mab 12"), "a short result after the multimeter: status %u, '%s'", S.status, drawn[0]);

    /* 31d. strips on: the same record, all of it, in the first 8192 bytes of the freed area */
    strips_set(1);
    {
        uint8_t g = 0;
        CHECK(fa_claim(&g) == f_fa.b + 64, "strips are on, but the area is not ours");
        area_fill();
        set("RUN");
        CHECK(S.status == ST_OK && S.spb_q8 == 0x300 && S.dec.use_ll && ev_count(&S.dec) == 238 && !ev_lost(&S.dec) && ev_room(&S.dec) == 2048 &&
              (uint8_t *)S.dec.ll.ev == f_fa.b + 64 && S.dec.ll.tag == g && !area_changed(AREA_LIST_BYTES) && area_changed(0) > 400,
              "strips on: status %u, %u events, %u lost, %u bytes written behind the list", S.status, ev_count(&S.dec), ev_lost(&S.dec),
              area_changed(AREA_LIST_BYTES));
    }
    CHECK(strstr(report(), " events=238 lost=0 weak=0 list=long packets=1 "), "strips on, report: %s", reply);
    {
        unsigned bad = ev_type(&S.dec, 0) != EV_BREAK || ev_pos(&S.dec, 0) != 30 || ev_type(&S.dec, 1) != EV_MAB || ev_pos(&S.dec, 1) != 114;
        for (unsigned k = 0; k < 236; k++)
            bad += ev_type(&S.dec, 2 + k) != EV_BYTE || ev_val(&S.dec, 2 + k) != k || ev_pos(&S.dec, 2 + k) != 114 + 33 * k;
        CHECK(!bad, "strips on: %u events are not what was sent, or not where (BREAK at %u, first byte at %u)", bad, ev_pos(&S.dec, 0), ev_pos(&S.dec, 2));
    }
    sdraw();
    CHECK(drawn_is("1/1 DMX  235 slots  brk 100 mab 12") && n_draws == 1, "strips on, the frame: '%s', %u texts", drawn[0], n_draws);
    soft_key(1);                                         /* Details: the start code and the 235 slots, four a row */
    sdraw();
    CHECK(list_open() && any_drawn("PACKET 1/1") && res_rows() == 59 && details_is(0, "0", "0 1 2 3") && details_is(58, "232", "232 233 234 235"),
          "strips on, the frame as a list: '%s', %u rows, the first '%s', the last '%s'", drawn[0], res_rows(), details(0), details(58));
    soft_key(1);
    sdraw();
    CHECK(!list_open() && drawn_is("1/1 DMX  235 slots  brk 100 mab 12"), "strips on, Details again: '%s'", drawn[0]);
    S.view = VIEW_HEX;
    sdraw();
    sprintf(want, "spb 3.00 thr %d 238 ev @30", S.thresh);
    CHECK(drawn_is(want) && n_draws == 1, "strips on, hex head: '%s' ('%s' expected), %u texts", drawn[0], want, n_draws);
    soft_key(1);
    sdraw();
    show31("236 bytes at 3 samples a bit, strips on: the events as a list", 0);
    CHECK(list_open() && any_drawn("EVENTS 238") && res_rows() == 48 && details_is(0, "0", "BK MB 00 01 02") && details_is(47, "235", "E9 EA EB"),
          "strips on, the events as a list: '%s', %u rows, the first '%s', the last '%s'", drawn[0], res_rows(), details(0), details(47));
    soft_key(1);
    CHECK(!list_open() && S.page == 0, "strips on: Details again: page %u", S.page);
    S.view = VIEW_AUTO;
    /* the hunt and the log file read the long list: one row with all 235 slots */
    {
        char *w = want + sprintf(want, "DMX n=235 brk=100us mab=12us:");
        for (unsigned s = 1; s <= 235; s++)
            w += sprintf(w, " %u", s);
        sprintf(w, "\r\n");
        log_len = 0;
        log_text[0] = 0;
        set("FILTER DMX");
        set("LOG ON");
        f_stopped = 0;
        set("HUNT");
        decode_task(2);
        f_stopped = 1;
        decode_task(2);
        CHECK(S.logged == 1 && S.dec.use_ll && S.hunt == HUNT_ARM && strstr(log_text, " DMX n=235 ") && log_len > strlen(want) &&
              !strcmp(log_text + log_len - strlen(want), want), "the log row of a long frame: %u rows, %u characters", S.logged, log_len);
        set("STOP");
        set("LOG OFF");
        set("FILTER ANY");
        f_stopped = 0;                                   /* a hunt without the log stops at the frame and shows it */
        set("HUNT");
        decode_task(2);
        f_stopped = 1;
        decode_task(2);
        sdraw();
        CHECK(S.hunt == HUNT_OFF && S.status == ST_OK && drawn_is("1/1 DMX  235 slots  brk 100 mab 12"), "the hunt on a long frame: hunt %u, '%s'",
              S.hunt, drawn[0]);
    }

    /* 31e. the area is lost while a result is on screen: "decode again", never the bytes that are
     * there now. Each way it can go. */
    {
        static const char LOST[] = "Result no longer in memory: decode again";
        for (unsigned way = 0; way < 8; way++) {
            static const char *const name[] = {"fa_lose", "the multimeter and back", "a stock routine in the buffer", "strips off", "a warm restart",
                                               "a pointer that is not the area's", "a count beyond the list", "a size that is not the list's"};
            S.view = way & 1 ? VIEW_HEX : VIEW_AUTO;
            set("RUN");
            sdraw();
            CHECK(S.status == ST_OK && S.dec.use_ll && n_draws >= 1, "%s: no long result to begin with (status %u)", name[way], S.status);
            switch (way) {
            case 0:
                fa_lose();
                break;
            case 1:
                f_mode = 2;
                overlay_flush(fb);
                overlay_flush(fb);
                f_mode = 0;
                PASS();
                break;
            case 2:
                memset(f_fa.b, 0x2C, 700);
                break;
            case 3:
                set("X 0");
                PASS();
                break;
            case 4:
                S.seen_ms = f_ms + 5000;
                decode_task(2);
                break;
            case 5:
                S.dec.ll.ev = (ev_t *)(void *)(f_fa.b + 64 + 4);
                break;
            case 6:
                S.dec.ll.n = 2049;
                break;
            case 7:
                S.dec.ll.max = 4096;
                break;
            }
            if (way == 3) {
                n = frame(ys, &p0, &p1, &solid);         /* (strips are off: the stock flush) */
            } else {
                sdraw();
                n = n_draws;
            }
            if (!way)
                show31("the area lost under a result", 1);
            CHECK(S.status == ST_LOST && n == 1 && drawn_is(LOST) && !S.dec.use_ll && !ev_count(&S.dec), "%s: status %u, %u texts, '%s'", name[way],
                  S.status, n, drawn[0]);
            CHECK(strstr(report(), " status=lost ") && strstr(reply, " events=0 lost=0 weak=0 list=short packets=0 ") && count_str(reply, "\n") == 2,
                  "%s, report: %s", name[way], reply);
            soft_key(1);                                 /* Next and Learn find nothing */
            soft_key(2);
            CHECK(S.status == ST_LOST && !S.page && !S.pkt && !S.sub && S.filter == F_ANY, "%s: Next or Learn did something", name[way]);
            strips_set(1);
            if (way & 2) {                               /* Back takes the line off ... */
                key_hook(8);
                CHECK(S.status == ST_NONE, "%s: Back left status %u", name[way], S.status);
            }
            set("RUN");                                  /* ... and Run decodes again */
            CHECK(S.status == ST_OK && S.dec.use_ll && ev_count(&S.dec) == 238, "%s: decoding again: status %u, %u events", name[way], S.status, ev_count(&S.dec));
        }
        S.view = VIEW_AUTO;
        /* a hunt that logs keeps its last result on screen while it waits for the next capture: when that
         * is lost the hunt's own line is what is left */
        set("LOG ON");
        f_stopped = 0;
        set("HUNT");
        decode_task(2);
        f_stopped = 1;
        decode_task(2);
        f_stopped = 0;
        decode_task(2);
        CHECK(S.status == ST_OK && S.hunt == HUNT_WAIT && S.dec.use_ll, "a logging hunt between two captures: status %u, hunt %u", S.status, S.hunt);
        fa_lose();
        sdraw();
        CHECK(S.status == ST_HUNTING && n_draws == 1 && any_drawn("Log 1 pkt (Any) try 2") && !ev_count(&S.dec),
              "the area lost under a logging hunt: status %u, '%s'", S.status, drawn[0]);
        f_stopped = 1;
        decode_task(2);
        CHECK(S.status == ST_OK && S.dec.use_ll && S.logged == 2, "the hunt's next capture: status %u, %u rows", S.status, S.logged);
        set("STOP");
        set("LOG OFF");
        f_stopped = 1;
    }

    /* 31f. both stores, the same record, everything the scope shows of it: equal when it fits the short
     * list (the frame's first 60 bytes) */
    for (unsigned k = 114 + 33 * 60; k < 8000; k++)
        sig[0][k] = 26;
    for (unsigned k = 0; k < 2; k++) {
        static char hex[2][4096];
        char *h = hex[k];
        strips_set(k == 0);
        S.view = VIEW_AUTO;
        set("RUN");
        report_core(k ? core_b : core_a, sizeof core_a);
        snapshot(&S.dec, k ? snap_b : snap_a);
        S.view = VIEW_HEX;
        if (k)                                           /* the hex view: its head, and every event as the list has it */
            frame(ys, &p0, &p1, &solid);
        else
            sdraw();
        {
            char *at = strstr(drawn[0], " @");
            if (at)
                *at = 0;                                 /* (the long list's position mark) */
            h += sprintf(h, "%s|", drawn[0]);
        }
        for (unsigned r = 0; r < res_rows(); r++)
            h += sprintf(h, "%s|", details(r));
        CHECK(S.status == ST_OK && S.dec.use_ll == !k && ev_count(&S.dec) == 62, "the short record, %s: status %u, %u events", k ? "strips off" : "strips on",
              S.status, ev_count(&S.dec));
        if (k)
            CHECK(!strcmp(core_a, core_b) && !strcmp(snap_a, snap_b) && !strcmp(hex[0], hex[1]) && strlen(hex[0]) > 200,
                  "the two stores show the short record differently:\n%s\n%s", core_a, core_b);
    }
    S.view = VIEW_AUTO;
    /* the bus captures of the low-rate experiment have the scope's own :DECode? reply of that day
     * beside them (build 28859066): the packets it read then are what both stores give now. (Not the
     * eighth: its message runs to the end of the record, and there the file is not the record the
     * scope decoded - the scope read two bytes more, the file has one of them at its start.)
     * Since steps 47 and 48 (a start bit on the sample its stop bit was decided on is no longer missed; a noisy sample in
     * the slicer's band no longer delays a start) some of them read better than that day; for those: no more " err" than
     * the reply of that day, and where that reply had a message cut short ("cs=cut"), it whole ("cs=OK"). */
    {
        unsigned done = 0;
        for (unsigned f = 1; f <= 7; f++) {
            const int better = f == 1 || f == 3 || f == 5 || f == 6;
            static char txt[4096];
            char name[40], *a, *e;
            snprintf(name, sizeof name, "bus_rdm_1M_%u.bin", f);
            if (load_any(name, sig[0], 8000) != 8000)
                continue;
            snprintf(name, sizeof name, "bus_rdm_1M_%u.txt", f);
            txt[load_any(name, (int8_t *)txt, sizeof txt - 1)] = 0;
            for (char *r = txt, *w = txt; (*w = *r) != 0; r++)
                w += *r != '\r';
            a = strchr(txt, '\n');
            e = strstr(txt, "# end");
            if (!a || !e)
                continue;
            e[0] = 0;
            for (unsigned k = 0; k < 2; k++) {
                const char *mine, *end;
                strips_set((int)k);
                set("RUN");
                unwrap(report(), core_a);
                untrig(core_a);                          /* (the replies of that day have no times) */
                mine = strchr(core_a, '\n');
                end = strstr(core_a, "# end");
                if (better)
                    CHECK(S.dec.use_ll == k && mine && end && count_str(mine, " err") <= count_str(a, " err") &&
                              (f != 6 || (strstr(mine, " cs=OK ") && strstr(a, " cs=cut "))),
                          "%s, strips %s: not better than that day:\n%s", name, k ? "on" : "off", core_a);
                else
                    CHECK(S.dec.use_ll == k && mine && end && same_but_cut(mine, (size_t)(end - mine), a),
                          "%s, strips %s: not the packets the scope read:\n%s", name, k ? "on" : "off", core_a);
            }
            done++;
        }
        printf("long list: %u bus captures give the packets of the scope's own reply (four of them better), from both stores\n", done);
    }

    /* 31g. a whole DMX frame through the scope's own path (a record of 23,000 samples at 4 samples a
     * bit, which the scope does not have: at 1 MSa/s the frame takes 22.7 ms). Views, paging, report. */
    strips_set(1);
    deep_n = syn_dmx(deep, sizeof deep, 4 << 8, 40, dmx, 513, 20, 1);
    depth_table[1] = deep_n;
    set("RUN");
    CHECK(S.status == ST_OK && S.spb_q8 == 0x400 && S.dec.use_ll && ev_count(&S.dec) == 515 && pkt_count(&S.dec) == 1 && ev_pos(&S.dec, 0) == 160 &&
          ev_pos(&S.dec, 2) == 272 && ev_pos(&S.dec, 514) == 272 + 44 * 512 && ev_val(&S.dec, 514) == 0,
          "the whole frame: status %u, %u events, BREAK at %u, last slot at %u", S.status, ev_count(&S.dec), ev_pos(&S.dec, 0), ev_pos(&S.dec, 514));
    sdraw();
    CHECK(drawn_is("1/1 DMX  512 slots  brk 100 mab 12") && n_draws == 1, "the whole frame: '%s', %u texts", drawn[0], n_draws);
    soft_key(1);
    sdraw();
    show31("a whole DMX frame: the list", 1);
    CHECK(list_open() && res_rows() == 129 && details_is(60, "240", "240 241 242 243") && details_is(65, "260", "4 5 6 7") && details_is(128, "512", "0"),
          "the whole frame as a list: %u rows, '%s' '%s' '%s'", res_rows(), details(60), details(65), details(128));
    soft_key(1);
    CHECK(!list_open() && S.sub == 0 && S.pkt == 0, "the whole frame: Details again: packet %u part %u", S.pkt, S.sub);
    S.view = VIEW_HEX;
    sdraw();
    sprintf(want, "spb 4.00 thr %d 515 ev @160", S.thresh);
    CHECK(drawn_is(want) && n_draws == 1, "the whole frame, hex head: '%s' ('%s' expected), %u texts", drawn[0], want, n_draws);
    soft_key(1);
    CHECK(res_rows() == 103 && details_is(102, "510", "FC FD FE FF 00"), "the whole frame, the events as a list: %u rows, the last '%s'", res_rows(), details(102));
    soft_key(1);
    CHECK(!list_open() && S.page == 0, "the whole frame: Details again in the hex view: page %u", S.page);
    S.view = VIEW_AUTO;
    {
        /* the report: the packet's line as pkt_emit writes it, in lines of at most 240 characters; a
         * line that starts with '+' continues the one before */
        unsigned longest = unwrap(report(), core_a);
        int timed = !strncmp(strchr(core_a, '\n') + 1, "trig=", 5);     /* (the time from the trigger first, section 54) */
        untrig(core_a);
        char *w = want + sprintf(want, "DMX n=512 brk=100us mab=12us len=22684us:");
        for (unsigned s = 1; s <= 512; s++)
            w += sprintf(w, " %u", s & 255);
        sprintf(w, "\n# end\n");
        const char *nl = strchr(core_a, '\n');
        CHECK(strstr(reply, " events=515 lost=0 weak=0 list=long packets=1 ") && nl && timed && !strcmp(nl + 1, want) && longest <= 240 && longest >= 200 &&
              count_str(reply, "\n+") >= 8 && reply_n < 4400, "the whole frame's report: %u characters, longest line %u, %u continuation lines",
              reply_n, longest, count_str(reply, "\n+"));
    }
    /* four frames of 180 slots, as the generator sends them: four packets, Next goes through all pages of each */
    deep_n = syn_dmx(deep, sizeof deep, 4 << 8, 40, dmx, 181, 20, 4);
    depth_table[1] = deep_n;
    set("RUN");
    CHECK(S.status == ST_OK && ev_count(&S.dec) == 4 * 183 && pkt_count(&S.dec) == 4, "four frames: status %u, %u events, %u packets", S.status,
          ev_count(&S.dec), pkt_count(&S.dec));
    {
        unsigned steps = 0, longest;
        soft_key(1);                                     /* Details: right goes from packet to packet, and round */
        do {
            res_change(0, 1);
            steps++;
        } while ((S.pkt || S.sub) && steps < 100);
        CHECK(list_open() && steps == 4, "four frames: back at the first after %u steps to the right", steps);
        res_change(0, -1);
        CHECK(S.pkt == 3 && S.sub == 0 && res_rows() == 46 && details_is(45, "180", "180"), "four frames, one to the left: packet %u, %u rows, the last '%s'",
              S.pkt, res_rows(), details(45));
        soft_key(1);
        sdraw();
        CHECK(!list_open() && drawn_is("4/4 DMX  180 slots  brk 100 mab 12"), "four frames, the last one's line: '%s'", drawn[0]);
        longest = unwrap(report(), core_a);
        unsigned timed = count_str(core_a, "\ntrig=");
        untrig(core_a);
        CHECK(strstr(reply, " events=732 lost=0 weak=0 list=long packets=4 ") && timed == 4 &&
              count_str(core_a, "\nDMX n=180 brk=100us mab=12us len=8076us b2b=8316us: 1 2 3 ") == 3 &&
              count_str(core_a, "\nDMX n=180 brk=100us mab=12us: 1 2 3 ") == 1 &&
              count_str(core_a, " 178 179 180\n") == 4 && count_str(core_a, "\n") == 6 && longest <= 240 && reply_n < 4400 && !strstr(reply, "# cut"),
              "four frames, report: %u characters, longest line %u", reply_n, longest);
        /* a host that does not read: the stock send gives each packet up after 92 ms; the report stops at the first */
        uint32_t t0 = f_ms;
        reply_host_dead = 1;
        n_reply_calls = 0;
        report();
        reply_host_dead = 0;
        CHECK(n_reply_calls == 1 && f_ms - t0 == 92, "a host that does not read: %u packets tried, %u ms", n_reply_calls, (unsigned)(f_ms - t0));
        n_reply_calls = 0;
        report();
        CHECK(n_reply_calls > 40 && strstr(reply, "\n# end\n"), "the report after that: %u packets", n_reply_calls);
    }
    /* 31h. more than the long list holds, and more than the report sends: 2100 bytes of UART at
     * 3 samples a bit (63,000 samples) */
    set("PROTO UART");
    S.baud = S.fmt = 0;
    deep_n = syn_uart(deep, sizeof deep, 3 << 8, 40, big, 2100, 40);
    depth_table[1] = deep_n;
    set("RUN");
    CHECK(S.status == ST_OK && S.spb_q8 == 0x300 && S.dec.use_ll && ev_count(&S.dec) == 2048 && ev_lost(&S.dec) == 52 && pkt_count(&S.dec) == 1 &&
          ev_val(&S.dec, ev_count(&S.dec) - 1) == big[2047] && ev_pos(&S.dec, ev_count(&S.dec) - 1) == (40 + 2047 * 10) * 3 && !area_changed(AREA_LIST_BYTES),
          "a full long list: status %u, %u events, %u lost, %u bytes written behind it", S.status, ev_count(&S.dec), ev_lost(&S.dec), area_changed(AREA_LIST_BYTES));
    S.view = VIEW_HEX;
    sdraw();
    sprintf(want, "spb 3.00 thr %d 2048+ ev @120", S.thresh);
    CHECK(drawn_is(want) && n_draws == 1, "a full long list, hex head: '%s' ('%s' expected), %u texts", drawn[0], want, n_draws);
    soft_key(1);                                         /* 410 rows: two parts, left and right go between them */
    sdraw();
    CHECK(list_open() && res_parts() == 2 && res_rows() == 250 && any_drawn("EVENTS 2048 p1/2"), "a full long list, the first part: %u parts, %u rows, '%s'",
          res_parts(), res_rows(), drawn[0]);
    res_change(0, 1);
    sdraw();
    sprintf(want, "%02X %02X %02X", big[2045], big[2046], big[2047]);
    CHECK(S.page == 1 && res_rows() == 160 && any_drawn("EVENTS 2048 p2/2") && details_is(159, "2045", want),
          "a full long list, the second part: page %u, %u rows, '%s', the last '%s' ('%s' expected)", S.page, res_rows(), drawn[0], details(159), want);
    res_change(0, 1);
    CHECK(S.page == 0 && res_rows() == 250, "a full long list: right after the last part: page %u", S.page);
    res_change(0, -1);
    CHECK(S.page == 1, "a full long list: left before the first part: page %u", S.page);
    S.page = 0;
    soft_key(1);
    S.view = VIEW_AUTO;
    sdraw();
    show31("2100 bytes of UART: packet view", 1);
    CHECK(!list_open() && drawn_is("1/1 no BREAK, 2048 bytes"), "a full long list, packet view: '%s'", drawn[0]);
    {
        /* the report: 4000 characters of packet lines at most, then the line that says where it was cut */
        unsigned longest = unwrap(report(), core_a);
        const char *cut = strstr(reply, "\n# cut at packet 1 of 1\n# end\n"), *nl = strchr(reply, '\n');
        int timed = nl && !strncmp(nl + 1, "trig=", 5);
        untrig(core_a);
        CHECK(strstr(reply, " events=2048 lost=52 weak=0 list=long packets=1 ") && cut && nl && cut - nl - 1 <= 4000 && cut - nl - 1 >= 3990 && !cut[30] && reply_n < 4400 &&
              longest <= 240 && timed && !strncmp(strchr(core_a, '\n') + 1, "UART n=2048: 8B B0 D5 FA 9F ", 28), "a report that is cut: %u characters, longest line %u, %s", reply_n,
              longest, cut ? "cut line there" : "no cut line");
    }
    set("PROTO DMX");
    deep_n = 0;
    depth_table[1] = 8000;

    /* 31i. the analysis modes keep their state where the short list is: a long result before them, and
     * after them, does not meet it */
    n = syn_dmx(sig[0], 8000, 3 << 8, 10, b236, 236, 400, 1);
    set("RUN");
    CHECK(S.dec.use_ll && ev_count(&S.dec) == 238, "before Meas: %u events", ev_count(&S.dec));
    set("PROTO MEAS");
    CHECK(!S.dec.use_ll && !ev_count(&S.dec) && S.status == ST_NONE, "Meas chosen: the list is not empty (%u events)", ev_count(&S.dec));
    set("RUN");
    sdraw();
    CHECK(S.status == ST_OK && !S.dec.use_ll && n_draws >= 1 && strstr(report(), " events=0 lost=0 weak=0 list=short packets=0 "), "Meas: status %u, report %s",
          S.status, reply);
    set("PROTO DMX");
    set("RUN");
    CHECK(S.status == ST_OK && S.dec.use_ll && ev_count(&S.dec) == 238, "after Meas: status %u, %u events", S.status, ev_count(&S.dec));

    /* 31j. safe mode and a block that is not ours: nothing reads or writes the area */
    area_fill();
    enter_safe();
    set("RUN");
    counters_reset();
    overlay_flush(fb);
    CHECK(!n_draws && n_flush == 1 && !area_changed(0) && strstr(report(), "# safe mode"), "safe mode: %u texts, %u bytes of the area written", n_draws, area_changed(0));
    memset(&S, 0xA5, sizeof S);
    f_ms = 5000;
    counters_reset();
    decode_task(2);
    overlay_flush(fb);
    CHECK(!n_draws && n_flush == 1 && !area_changed(0), "a block that is not ours: %u texts, %u bytes of the area written", n_draws, area_changed(0));

    f_ms = 900000;
    f_set_menus = 0;
    memset(&S, 0, sizeof S);
    sm_reset();
    strip_reset();
    decode_menu_enter(0);
}

/* The packets of a report (from the line break before the first one, n characters) against the ones
 * an older build read from the same capture: the same text, or - since step 13, which reads
 * REC_TAIL samples less - the same but for the last packet when that one runs to the record's end
 * ("cs=cut"): its data bytes are then a beginning of the older reply's, at most two bytes shorter. */
static int same_but_cut(const char *mine, size_t n, const char *theirs)
{
    const char *pm, *pt, *em, *et;
    size_t lm, lt;
    if (n == strlen(theirs) && !strncmp(mine, theirs, n))
        return 1;
    pt = strstr(theirs, " pd=");
    while (pt && strstr(pt + 1, " pd="))
        pt = strstr(pt + 1, " pd=");                     /* the last packet's data */
    if (!pt || !strstr(pt, " cs=cut ") || (size_t)(pt - theirs) + 4 > n || strncmp(mine, theirs, (size_t)(pt - theirs) + 4))
        return 0;
    pm = mine + (pt - theirs) + 4;
    pt += 4;
    em = memchr(pm, ' ', n - (size_t)(pm - mine));
    et = strchr(pt, ' ');
    if (!em || !et)
        return 0;
    lm = (size_t)(em - pm);
    lt = (size_t)(et - pt);
    return lm <= lt && lt - lm <= 4 && !strncmp(pm, pt, lm) &&                       /* a beginning, at most two bytes shorter */
           strlen(et) == n - (size_t)(em - mine) && !strncmp(em, et, strlen(et));     /* and the rest of the line as it was */
}

static int report_of(const char *path, int strips)
{
    memset(&S, 0, sizeof S);
    f_ms = 900000;
    f_set_menus = 0;
    f_mode = 0;
    f_stopped = 1;
    f_depth_idx = 1;
    f_rate_idx = 13;
    sm_reset();
    strip_reset();
    decode_menu_enter(0);
    if (!load(path, 0)) {
        fprintf(stderr, "%s: not a capture of 8000 samples\n", path);
        return 2;
    }
    memset(sig[1], 0, sizeof sig[1]);
    strips_set(strips);
    set("RUN");
    printf("%s", report());
    return 0;
}

/* ---- section 32: DMX from 2 samples a bit and from 1, on the scope (step 6, stage B) ---------- */

/* The events in S.dec against the reference's for one case of data/lowrate_expected.txt (the line's
 * beginning up to the samples per bit): mismatches, or -1 if the case or its events are not there. */
static int against_reference(const char *head)
{
    FILE *fp = fopen("data/lowrate_expected.txt", "r");
    char line[400];
    int bad = -1;
    while (fp && fgets(line, sizeof line, fp))
        if (!strncmp(line, head, strlen(head)) && line[strlen(head)] == ' ') {
            int lo, hi, t0, cut_at;
            unsigned nev = 0;
            char zs[32];
            if (sscanf(line + strlen(head), "%d %d %31s %d %u %d", &lo, &hi, zs, &t0, &nev, &cut_at) != 6)
                break;
            /* (step 13) The reference decoded the whole array; the scope reads REC_TAIL samples less.
             * A reference event that cannot be whole in what is read is not expected - a byte that
             * begins less than 11 bits before its end, a break or a mark that is longer than what
             * is left of it; every other one is, one for one. */
            bad = ev_count(&S.dec) > nev;
            for (unsigned k = 0; k < nev; k++) {
                char kind;
                unsigned val, start, w;
                if (!fgets(line, sizeof line, fp) || sscanf(line, "%c %u %u %u", &kind, &val, &start, &w) != 4) {
                    bad = -1;
                    break;
                }
                if (k >= ev_count(&S.dec)) {
                    bad += start + (kind == 'K' || kind == 'M' ? val : 11u) * (S.spb_q8 >> 8) < record_len();
                    continue;
                }
                bad += ev_type(&S.dec, k) != (kind == 'B' ? EV_BYTE : kind == 'X' ? EV_BYTE_ERR : kind == 'K' ? EV_BREAK : EV_MAB) ||
                       ev_val(&S.dec, k) != val || ev_pos(&S.dec, k) != start || ev_weak(&S.dec, k) != w;
            }
            break;
        }
    if (fp)
        fclose(fp);
    return bad;
}

static void section32(void)
{
    static int8_t file[8000];
    static char text[16384];
    int ys[48], p0, p1, solid, bad;
    unsigned n, marks = 0;

    memset(&S, 0, sizeof S);
    f_ms = 900000;
    f_set_menus = f_set_theme = f_set_style = 0;
    f_mode = 0;
    f_stopped = 1;
    f_depth_idx = 1;
    f_usb_hid = 1;
    deep_n = 0;
    depth_table[0] = 4000;
    depth_table[1] = 8000;
    sm_reset();
    strip_reset();
    decode_menu_enter(0);
    S.place = PLACE_BOTTOM;
    memset(sig[1], 0, sizeof sig[1]);
    if (load_any("gen_dmx_inverted_500k_0.bin", sig[0], 8000) != 8000) {
        SKIP("the low-rate captures (experiments/low_rate/device) are not there");
        return;
    }
    /* 32a. 500 kSa/s (1.0 ms/div), strips on: lr_amp2 on the record in the area; the generator's line
     * rests low, which the polarity retry finds. The events are the reference's, one for one. */
    strips_set(1);
    f_rate_idx = 14;
    area_fill();
    set("RUN");
    bad = against_reference("case gen_dmx_inverted_500k_0.bin 1 0 0 1 2");
    unwrap(report(), text);
    untrig(text);
    CHECK(S.status == ST_OK && S.spb_q8 == 0x200 && S.dec.use_ll && S.dec.invert == 1 && !bad && !area_changed(AREA_LIST_BYTES + 16000) &&
          strstr(text, " status=ok spb=2.00 ") && strstr(text, " weak=0 list=long ") && strstr(text, " pol=inv ") &&
          strstr(text, "\nDMX n=180 brk=176us mab=12us: 1 2 3 4 5 6 7 8 9 10 "), "500 kSa/s: status %u, spb %x, %d events differ from the reference's\n%.300s",
          S.status, S.spb_q8, bad, text);
    sdraw();
    show31("the generator's frame at 500 kSa/s", 1);
    CHECK(any_drawn("1/") && n_draws == 1, "500 kSa/s: %u texts on screen", n_draws);
    S.view = VIEW_HEX;
    sdraw();
    CHECK(!strncmp(drawn[0], "spb 2.00 thr ", 13) && strstr(drawn[0], " ev") && !strchr(drawn[0], '?'), "500 kSa/s, hex head: '%s'", drawn[0]);
    S.view = VIEW_AUTO;
    /* 32b. 250 kSa/s (2.0 ms/div): lr_mid1; almost four frames in the record */
    if (load_any("gen_dmx_inverted_250k_0.bin", sig[0], 8000) == 8000) {
        f_rate_idx = 15;
        set("RUN");
        bad = against_reference("case gen_dmx_inverted_250k_0.bin 1 0 0 1 1");
        unwrap(report(), text);
        untrig(text);
        sdraw();
        show31("the generator's frames at 250 kSa/s", 1);
        CHECK(S.status == ST_OK && S.spb_q8 == 0x100 && S.dec.invert == 1 && !bad && strstr(text, " status=ok spb=1.00 ") && strstr(text, " weak=0 list=long ") &&
              count_str(text, "\nDMX n=180 brk=176us mab=12us len=8152us b2b=8192us: 1 2 3 4 5 6 7 8 9 10 ") == 3 && count_str(text, " 178 179 180\n") == 3,
              "250 kSa/s: status %u, spb %x, %d events differ, %u packets\n%.300s", S.status, S.spb_q8, bad, pkt_count(&S.dec), text);
    } else {
        SKIP("gen_dmx_inverted_250k_0.bin missing");
    }
    /* 32c. uncertain bytes: a bus capture with every 2nd sample (4000 samples at 500 kSa/s). The
     * reference flags three bytes; they carry a '?' in the hex view, the packet view and the report,
     * are counted, and are no errors. */
    if (load_any("bus_rdm_1M_5.bin", file, 8000) == 8000) {
        pkt_t p;
        unsigned errs = 0, weak = 0, k;
        for (k = 0; k < 4000; k++)
            sig[0][k] = file[2 * k];
        f_depth_idx = 0;
        f_rate_idx = 14;
        set("RUN");
        bad = against_reference("case bus_rdm_1M_5.bin 2 0 0 0 2");
        for (k = 0; pkt_get(&S.dec, k, &p); k++) {
            errs += p.errs;
            weak += p.weak;
        }
        unwrap(report(), text);
        sdraw();
        show31("a bus capture at 2 samples a bit", 1);
        CHECK(S.status == ST_OK && !S.dec.invert && !bad && weak == 3 && weak_count() == 3 && strstr(text, " weak=3 list=long "),
              "uncertain bytes: %d events differ from the reference's, %u flagged in packets\n%.400s", bad, weak, text);
        for (unsigned e = 0; e < ev_count(&S.dec); e++)  /* the packets count as errors what the decoder typed as framing errors, nothing more */
            errs -= ev_type(&S.dec, e) == EV_BYTE_ERR;
        CHECK(!errs, "uncertain bytes were counted as errors (%u)", errs);
        S.view = VIEW_HEX;
        sdraw();
        CHECK(strstr(drawn[0], " ev 3?"), "uncertain bytes, hex head: '%s'", drawn[0]);
        for (S.page = 0; S.page < res_parts(); S.page++)     /* every row of the list, part by part */
            for (unsigned r = 0; r < res_rows(); r++)
                for (const char *c = details(r); *c; c++)
                    marks += *c == '?';
        S.page = 0;
        CHECK(marks == 3, "uncertain bytes: %u '?' marks in the list of the events", marks);
        S.view = VIEW_AUTO;
        f_depth_idx = 1;
    } else {
        SKIP("bus_rdm_1M_5.bin missing");
    }
    /* 32d. strips off: no area to hold the record in: the status says so; the area is not touched */
    load_any("gen_dmx_inverted_500k_0.bin", sig[0], 8000);
    strips_set(0);
    area_fill();
    f_rate_idx = 14;
    set("RUN");
    n = frame(ys, &p0, &p1, &solid);
    CHECK(S.status == ST_NO_AREA && n == 1 && drawn_is("Slow timebase: needs Screen memory = Strips") && !ev_count(&S.dec) && !area_changed(0) &&
          strstr(report(), " status=no-area "), "500 kSa/s with strips off: status %u, '%s'", S.status, drawn[0]);
    /* 32e. what the streaming decoder could read before, it still reads: 1 MSa/s, and a slower line
     * at 500 kSa/s (the frame at 3 samples a bit of section 31) */
    if (load_any("gen_dmx_inverted_1M_0.bin", sig[0], 8000) == 8000) {
        f_rate_idx = 13;
        set("RUN");
        CHECK(S.status == ST_OK && S.spb_q8 == 0x400 && !S.dec.use_ll && strstr(report(), " spb=4.00 ") && strstr(reply, " weak=0 list=short "),
              "1 MSa/s: status %u, spb %x", S.status, S.spb_q8);
    }
    {
        static uint8_t b236[236];
        for (unsigned k = 0; k < 236; k++)
            b236[k] = (uint8_t)k;
        syn_dmx(sig[0], 8000, 3 << 8, 10, b236, 236, 400, 1);
        for (unsigned strips = 0; strips < 2; strips++) {
            strips_set((int)strips);
            f_rate_idx = 14;
            set("RUN");
            CHECK(S.status == ST_OK && S.spb_q8 == 0x300 && ev_count(&S.dec) == (strips ? 238u : 232u) && !weak_count(),
                  "a slower line at 500 kSa/s, strips %u: status %u, spb %x, %u events", strips, S.status, S.spb_q8, ev_count(&S.dec));
        }
    }
    f_rate_idx = 13;
    f_set_menus = 0;
    memset(&S, 0, sizeof S);
    sm_reset();
    strip_reset();
    decode_menu_enter(0);
}

/* ---- section 33: the meter screen is painted and sent only when it has changed ----------------- */

/* The display task in multimeter mode as it is now: dmm_hook (fw/strip_pixel.S) asks meter_render
 * whether the stock renderer is to draw. If so it does (here: STOCK_PX everywhere, the header's slate
 * with the two signs in the icon rectangle; and the stock popup routine, which switches the popup on
 * while its countdown runs and off when it is over). Then the flush hook. */
static unsigned n_stock_dmm;
static void fast_display(void)
{
    uint8_t *fb = FW_FB;
    if (f_menu_timer == 0)                               /* the display task: the Menu Time is over, the soft keys are hidden (FUN_0803DB58) */
        f_menu_showhide(0);
    if (meter_render(fb)) {
        n_stock_dmm++;
        f_menu_showhide(1);                              /* ... and the multimeter renderer shows them again (FUN_0803E05C) */
        if (f_popup_ms)
            f_popup_on = 1;
        else if (f_popup_on == 1 && !(f_confirm & 1))
            f_popup_on = 0;
        memset(fb, STOCK_PX << 4 | STOCK_PX, 38400);
        for (int y = MM_ICON_Y0; y <= MM_ICON_Y1; y++)
            for (int x = MM_ICON_X0; x <= MM_ICON_X1; x++)
                icon_px(fb, x, y, 3);
        f_icon_usb_draw = f_icon_bat_draw = 1;
        f_icon_usb(fb);
        f_icon_bat(fb);
    }
    n_draws = 0;
    memset(drawn, 0, sizeof drawn);
    overlay_flush(fb);
}

/* Pixels of the display that are not what a whole frame of before would show now: the stock
 * renderer's picture with the whole meter screen painted over it. (That frame is made here and
 * everything it changed is put back.) */
static unsigned fast_wrong(void)
{
    static uint8_t keep_fb[38400], keep_shown[38400];
    struct mm_block keep = MM;
    unsigned fl = n_flush, st = n_stock_dmm, al = n_dmm_alive, iu = n_icon_usb, ib = n_icon_bat, nd = n_draws, wrong = 0;
    uint8_t pop = f_popup_on;
    memcpy(keep_fb, FW_FB, 38400);
    memcpy(keep_shown, shown_fb, 38400);
    MM.flags &= (uint8_t)~MM_F_SHOWN;
    fast_display();
    for (int y = 0; y < 240; y++)
        for (int x = 0; x < 320; x++)
            wrong += fb_pixel(shown_fb, x, y) != fb_pixel(keep_shown, x, y) || fb_pixel(keep_shown, x, y) == STOCK_PX;
    MM = keep;
    memcpy(FW_FB, keep_fb, 38400);
    memcpy(shown_fb, keep_shown, 38400);
    n_flush = fl;
    n_stock_dmm = st;
    n_dmm_alive = al;
    n_icon_usb = iu;
    n_icon_bat = ib;
    n_draws = nd;
    f_popup_on = pop;
    return wrong;
}

static unsigned fr_flush, fr_stock, fr_alive;
static void fast_mark(void)
{
    fr_flush = n_flush;
    fr_stock = n_stock_dmm;
    fr_alive = n_dmm_alive;
}
#define SENT    (n_flush - fr_flush)
#define STOCKED (n_stock_dmm - fr_stock)

/* Something changes; within two passes the screen is painted and sent (once, or twice when the main
 * loop's part comes a pass after the firmware's), without the stock renderer, and the display then
 * shows what a whole frame would; and after that nothing is drawn and nothing is sent. */
#define CHANGED(what, stmt) do { \
        fast_mark(); \
        stmt; \
        sys_pass(30); \
        sys_pass(30); \
        CHECK(SENT >= 1 && SENT <= 2 && !STOCKED && n_dmm_alive - fr_alive == 2 && fast_wrong() == 0 && canaries_ok(), \
              "%s: %u frames sent, the stock renderer ran %u times, %u pixels of the display are not the screen's", what, SENT, STOCKED, fast_wrong()); \
        fast_mark(); \
        sys_pass(30); \
        sys_pass(30); \
        sys_pass(30); \
        CHECK(!SENT && !STOCKED && !n_draws && n_dmm_alive - fr_alive == 3 && fast_wrong() == 0, "%s, then nothing: %u frames sent, %u texts drawn, %u pixels", what, SENT, n_draws, \
              fast_wrong()); \
    } while (0)

static void section33(void)
{
    printf("section 33\n");
    meter_reset();
    f_set_meter = 32;                                    /* trend span 8 h: a column lasts 2 minutes, none ends in this section's quiet passes */
    f_set_theme = 0;
    f_set_style = 0;
    f_popup_on = 0;
    f_popup_ms = 0;
    f_confirm = 0;
    memset(f_hilite, 0, sizeof f_hilite);
    memset(fbmem, 0x5A, sizeof fbmem);
    memset(shown_fb, 0, sizeof shown_fb);
    fast_model = 1;
    n_stock_dmm = 0;

    /* 33.1 entering the mode: the first frame is the stock renderer's with the whole screen over it; the
     * next one is the screen's own (a whole paint once more); from then on nothing, while nothing changes */
    fast_mark();
    sys_pass(30);
    CHECK(STOCKED == 1 && SENT == 1 && (MM.flags & MM_F_SHOWN) && stock_left(shown_fb, 0) == 0 && n_dmm_alive == fr_alive, "the first frame: stock renderer %u, sent %u",
          STOCKED, SENT);
    sys_pass(30);
    CHECK(STOCKED == 1 && SENT == 2 && n_dmm_alive - fr_alive == 1 && fast_wrong() == 0, "the second frame: stock renderer %u, sent %u, %u pixels", STOCKED, SENT, fast_wrong());
    fast_mark();
    for (int k = 0; k < 20; k++)
        sys_pass(30);
    CHECK(!SENT && !STOCKED && !n_draws && n_dmm_alive - fr_alive == 20 && fast_wrong() == 0 && canaries_ok(),
          "nothing changes: %u frames sent, %u texts, timer reloaded %u times", SENT, n_draws, n_dmm_alive - fr_alive);
    {
        /* the stock signs, and with the battery sign the firmware's battery watch, which counts its calls: every
         * 200 ms (a pass of the stock firmware in this mode), however fast the passes are - here 3 s in passes of 5 ms */
        unsigned usb = n_icon_usb, bat = n_icon_bat;
        fast_mark();
        for (int k = 0; k < 600; k++)
            sys_pass(5);
        CHECK(n_icon_bat - bat == 15 && n_icon_usb - usb == 15 && SENT == 1 && !STOCKED && f_icon_usb_draw == 0 && f_icon_bat_draw == 0,    /* (one whole paint: 2 s) */
              "3 s of nothing: the battery routine was called %u times, the USB routine %u, %u frames sent", n_icon_bat - bat, n_icon_usb - usb, SENT);
    }

    /* 33.2 every input of the screen */
    CHANGED("the first reading", rd("1.234", " V"));     /* (the first two after a new function are not counted; their text shows) */
    CHANGED("the second", rd("1.235", " V"));
    CHANGED("a reading", rd("1.236", " V"));
    CHANGED("the same reading again", rd("1.236", " V"));    /* (n counts) */
    CHANGED("another text with no frame of the chip", strcpy(dmm_value, "1.237"));
    CHANGED("an overload", rd("OL", " V"));
    CHANGED("a reading after it", rd("2.000", " V"));
    CHANGED("the range", dmm_range = 3);
    CHANGED("manual range", dmm_auto = 0);
    CHANGED("hold on", dmm_hold = 1);
    fast_mark();
    rd("9.999", " V");                                   /* a frame of the chip during hold: nothing on the screen moves */
    sys_pass(30);
    sys_pass(30);
    sys_pass(30);
    CHECK(!SENT && !STOCKED && !n_draws, "a frame during hold: %u frames sent", SENT);
    CHANGED("hold off", dmm_hold = 0);
    CHANGED("REL on", (dmm_rel = 1, strcpy(dmm_rel_text, "1.000 V")));
    CHANGED("another REL reference", strcpy(dmm_rel_text, "1.500 V"));
    CHANGED("REL off", dmm_rel = 0);
    CHANGED("mV", dmm_vsel = 0);
    CHANGED("V", dmm_vsel = 1);
    CHANGED("another function", (dmm_func = 7, dmm_asel = 2, rd("0.500", " A")));
    CHANGED("a reading in DC A (the charge)", rd("0.600", " A"));
    CHANGED("mA", (dmm_asel = 0, rd("60.00", "mA")));
    CHANGED("Ohm", (dmm_func = 5, rd("1.000", "k" OHM)));
    CHANGED("back to DC V", (dmm_func = 2, rd("1.000", " V")));
    CHANGED("a soft key down", f_hilite[1] = 1);
    CHANGED("... and up", f_hilite[1] = 0);
    CHANGED("a theme", f_set_theme = 2);
    CHANGED("the sensor's settings", sen_command("CJ 24"));     /* (was the thermocouple option, which became the Sensor) */
    CHANGED("the alarm's limit", sen_command("HI 7"));    /* (no new quantity, but the list and the badge show it) */
    for (int k = 0; k < 3; k++) {                        /* the stock signs: within 200 ms, one frame */
        static const char *const what[3] = {"the USB sign gone", "the USB sign back", "the battery sign"};
        fast_mark();
        if (k < 2)
            f_usb_sign = (uint8_t)k;
        else
            f_bat_bars = 3;
        for (int i = 0; i < 8; i++)
            sys_pass(30);
        CHECK(SENT == 1 && !STOCKED && fast_wrong() == 0, "%s: %u frames sent, %u pixels", what[k], SENT, fast_wrong());
        fast_mark();
        for (int i = 0; i < 8; i++)
            sys_pass(30);
        CHECK(!SENT && !n_draws, "%s, then nothing: %u frames sent", what[k], SENT);
    }
    CHANGED("the list opened", f_key_remote = 0; scpi_decode("KEY 12"));
    CHECK(MM.menu.flags & MENU_OPEN, "the list is not open");
    CHANGED("the list: a row down", scpi_decode("KEY 12"));
    CHANGED("the list's style", f_set_style = 1);
    CHANGED("the list closed", scpi_decode("KEY 8"));
    CHECK(!(MM.menu.flags & MENU_OPEN), "the list is not closed");
    CHANGED("the log on", S.logging = 1);
    fast_mark();
    for (int k = 0; k < 100; k++)                        /* 3 s of recording, no reading: the time in the header, once a second */
        sys_pass(30);
    CHECK(SENT >= 3 && SENT <= 4 && !STOCKED && fast_wrong() == 0, "3 s of recording: %u frames sent", SENT);
    CHANGED("the log off", S.logging = 0);

    /* 33.3 nothing changes for 10 s: a whole paint every 2 s (whatever the number does not know of) */
    fast_mark();
    for (int k = 0; k < 334; k++)
        sys_pass(30);
    CHECK(SENT >= 4 && SENT <= 5 && !STOCKED && fast_wrong() == 0, "10 s of nothing: %u frames sent", SENT);

    /* ... and through all of it (the Menu Time ran out long ago: the display task hides the soft keys on every
     * pass) the soft keys are there for the key task: shown again on every pass, as the stock renderer does */
    {
        unsigned hide = n_hide, show = n_show;
        fast_mark();
        f_menu_timer = 0;
        for (int k = 0; k < 5; k++) {
            sys_pass(30);
            CHECK(f_menu_visible == 1, "the Menu Time is over: the soft keys are hidden after pass %d", k);
        }
        CHECK(n_hide - hide == 5 && n_show - show == 5 && !STOCKED && !SENT, "the Menu Time is over: hidden %u, shown %u, stock renderer %u, sent %u", n_hide - hide,
              n_show - show, STOCKED, SENT);
    }

    /* 33.4 a stock popup that the screen shows as a banner: while it is due or up the stock renderer runs
     * on every pass (its routine keeps the popup's state), the banner is drawn; when it is over the
     * screen is whole again, and its own */
    fast_mark();
    f_popup = 0x1B;
    f_popup_ms = 300;
    for (int k = 0; k < 10; k++)
        sys_pass(30);
    CHECK(STOCKED == 10 && SENT == 10 && f_popup_on == 1 && text_anywhere("Low Battery") && stock_left(shown_fb, 0) == 0, "a banner: stock renderer %u, sent %u, popup %u",
          STOCKED, SENT, f_popup_on);
    sys_pass(30);                                        /* the countdown is over: the stock routine switches the popup off in this pass */
    CHECK(STOCKED == 11 && f_popup_on == 0, "the popup's end: stock renderer %u, popup %u", STOCKED, f_popup_on);
    fast_mark();
    sys_pass(30);
    sys_pass(30);
    CHECK(!STOCKED && SENT == 1 && !text_anywhere("Low Battery") && fast_wrong() == 0, "after the banner: stock renderer %u, sent %u, %u pixels", STOCKED, SENT, fast_wrong());
    /* ... a popup that is the stock firmware's to show: its screen, on every pass; then ours, from the stock frame on */
    fast_mark();
    f_popup = 0x30;
    f_popup_ms = 90;
    for (int k = 0; k < 3; k++)
        sys_pass(30);
    CHECK(STOCKED == 3 && SENT == 3 && !n_draws && stock_left(shown_fb, 0) > 70000 && !(MM.flags & MM_F_SHOWN), "a stock popup: stock renderer %u, sent %u", STOCKED, SENT);
    sys_pass(30);
    sys_pass(30);
    sys_pass(30);
    CHECK(STOCKED == 4 && SENT == 5 && stock_left(shown_fb, 0) == 0 && fast_wrong() == 0, "after a stock popup: stock renderer %u, sent %u, %u pixels", STOCKED, SENT,
          fast_wrong());
    /* ... and while the F2 confirmation waits */
    fast_mark();
    f_confirm = 1 | 1 << 4;
    f_popup = 0x1A;
    f_popup_on = 1;
    for (int k = 0; k < 5; k++)
        sys_pass(30);
    CHECK(STOCKED == 5 && SENT == 5 && text_anywhere("Press <F2> to execute"), "a confirmation: stock renderer %u, sent %u", STOCKED, SENT);
    f_confirm = 0;
    f_popup_on = 0;
    fast_mark();
    sys_pass(30);
    sys_pass(30);
    sys_pass(30);
    CHECK(!STOCKED && SENT == 1 && fast_wrong() == 0, "after the confirmation: stock renderer %u, sent %u, %u pixels", STOCKED, SENT, fast_wrong());

    /* 33.5 away and back: one pass in another mode, another menu, the stock screen - the next frame of
     * the meter screen starts from the stock renderer's picture again */
    for (int why = 0; why < 3; why++) {
        static const char *const name[3] = {"another mode", "the stock System menu", "Meter screen = Stock"};
        uint8_t byte = f_set_meter;
        if (why == 0)
            f_mode = 0;
        else if (why == 1)
            f_menu_cur = 5;
        else
            f_set_meter = 1;
        sys_pass(30);
        if (why)
            CHECK(stock_left(shown_fb, 0) > 70000, "%s: the stock screen is not on the display", name[why]);
        memset(shown_fb, STOCK_PX << 4 | STOCK_PX, sizeof shown_fb);     /* (whatever that mode sent) */
        f_mode = 2;
        f_menu_cur = 7;
        f_set_meter = byte;
        fast_mark();
        sys_pass(30);
        CHECK(STOCKED == 1 && SENT == 1 && stock_left(shown_fb, 0) == 0 && fast_wrong() == 0, "back from %s: stock renderer %u, sent %u, %u pixels", name[why], STOCKED, SENT,
              fast_wrong());
        sys_pass(30);
        fast_mark();
        sys_pass(30);
        sys_pass(30);
        CHECK(!STOCKED && !SENT, "back from %s, then nothing: sent %u", name[why], SENT);
    }
    /* ... as a USB drive the meter screen goes on (the trend says it pauses: one frame), the drive's
     * buffer is not touched; back, the trend starts again (one frame) */
    {
        static uint8_t keep[sizeof msc_mem];
        f_usb_hid = 0;
        memcpy(keep, msc_mem, sizeof keep);
        fast_mark();
        for (int k = 0; k < 40; k++)
            sys_pass(30);
        CHECK(!memcmp(keep, msc_mem, sizeof keep) && !STOCKED && SENT >= 1 && SENT <= 2 && n_dmm_alive - fr_alive == 40, "as a USB drive: stock renderer %u, sent %u",
              STOCKED, SENT);
        f_usb_hid = 1;
        fast_mark();
        sys_pass(30);
        sys_pass(30);
        CHECK(!STOCKED && SENT >= 1 && SENT <= 2 && fast_wrong() == 0, "back from the drive: stock renderer %u, sent %u, %u pixels", STOCKED, SENT, fast_wrong());
        sys_pass(30);
    }

    /* 33.6 not set up, safe mode: the stock renderer on every pass, nothing of ours is read or written */
    {
        static uint8_t keep[sizeof msc_mem];
        uint32_t magic = S.magic;
        S.magic = 0;
        memcpy(keep, msc_mem, sizeof keep);
        fast_mark();
        fast_display();
        fast_display();
        CHECK(STOCKED == 2 && SENT == 2 && !n_draws && !memcmp(keep, msc_mem, sizeof keep) && n_dmm_alive == fr_alive, "no state block: stock renderer %u, sent %u", STOCKED, SENT);
        S.magic = magic;
        CHECK(meter_render(FW_FB + 1) == FW_FB + 1 && meter_render(model_fb) == model_fb && !memcmp(keep, msc_mem, sizeof keep), "another buffer: not the stock renderer's");
        sys_pass(30);
        sys_pass(30);
    }

    /* 33.7 a block whose flags and numbers are anything: a frame is painted, none is lost */
    for (unsigned round = 0; round < 16; round++) {
        sys_pass(30);
        sys_pass(30);
        MM.flags = (uint8_t)(round * 37u + 0xE0u);
        MM.sig = round & 1 ? MM.sig_new : r32();
        MM.sig_new = r32();
        MM.paint_ms = round & 2 ? f_ms : r32();
        MM.frame_ms = round & 4 ? f_ms : r32();
        MM.icon_ms = round & 8 ? f_ms : r32();
        fast_mark();
        rd("3.210", " V");
        sys_pass(30);
        sys_pass(30);
        sys_pass(30);
        if (!SENT || fast_wrong() || !canaries_ok())
            CHECK(0, "flags and numbers of garbage, round %u: sent %u, %u pixels", round, SENT, fast_wrong());
    }

    fast_model = 0;
    f_set_meter = 1;
    f_mode = 0;
    f_menu_cur = 0;
    f_set_theme = 0;
    f_set_style = 0;
    memset(&S, 0, sizeof S);
    decode_menu_enter(0);
}

/* ---- section 34: the packet log (step 9) ------------------------------------------------------- */

/* A packet in a long list, without a signal: an optional BREAK and mark, then the bytes; byte
 * `err_at` has a framing error, byte `weak_at` is flagged uncertain (-1: none). */
static dec_t log_d;
static void log_packet_of(const uint8_t *bytes, unsigned n, int brk, int err_at, int weak_at)
{
    dec_init(&log_d, 0, 4 << 8, 8, 2);
    dec_long(&log_d, long_mem, 2048, 0);
    if (brk) {
        dec_emit(&log_d, EV_BREAK, 25);
        dec_emit(&log_d, EV_MAB, 12);
    }
    for (unsigned k = 0; k < n; k++)
        dec_emit(&log_d, (uint8_t)((int)k == err_at ? EV_BYTE_ERR : (int)k == weak_at ? EV_BYTE | EV_WEAK : EV_BYTE), bytes[k]);
}

static int log_texts_are(const char *summary, const char *result, int bad)
{
    static char s[PLOG_TEXT], r[PLOG_RES];
    plog_t e;
    int b;
    if (!pkt_log(&log_d, 0, &e))
        return 0;
    plog_summary(&e, s);
    b = plog_result(&e, r, ' ');
    if (strcmp(s, summary) || strcmp(r, result) || b != bad)
        printf("     (the log says '%s' / '%s' / bad %d)\n", s, r, b);
    return !strcmp(s, summary) && !strcmp(r, result) && b == bad;
}

static const char *log_report(void)                      /* `:DECode? L` */
{
    reply_n = 0;
    reply[0] = 0;
    snprintf(f_scpi_arg, sizeof f_scpi_arg, "L");
    f_scpi_query = 1;
    scpi_decode("");
    f_scpi_query = 0;
    f_scpi_arg[0] = 0;
    return reply;
}

static void section34(void)
{
    static uint8_t bytes[513], rdm[64];
    uint8_t *fb = fbmem + 64;
    unsigned sum = 0, n;
    const char *r;

    /* 33a. what an entry keeps of a packet, and its two texts: each kind, each result */
    pkt_proto(P_DMX);
    memset(bytes, 0, sizeof bytes);
    log_packet_of(bytes, 513, 1, -1, -1);
    CHECK(log_texts_are("DMX 512 slots, start 00", "ok", 0), "a DMX frame");
    bytes[0] = 0x17;
    log_packet_of(bytes, 25, 1, -1, -1);
    CHECK(log_texts_are("SC 17, 24 slots", "ok", 0), "another start code");
    log_packet_of(bytes, 12, 0, -1, -1);
    CHECK(log_texts_are("raw 12 bytes", "ok", 0), "bytes without a BREAK");
    log_packet_of(bytes, 12, 0, 3, 5);
    CHECK(log_texts_are("raw 12 bytes", "framing 1", 1), "a framing error (before an uncertain byte)");
    bytes[0] = 0;
    log_packet_of(bytes, 40, 1, -1, 7);
    CHECK(log_texts_are("DMX 39 slots, start 00", "unsure 1", 0), "an uncertain byte");
    memset(rdm, 0, sizeof rdm);                          /* GET DEVICE_INFO, 26 bytes */
    memcpy(rdm, "\xCC\x01\x18\x7F\xF1\x00\x00\x01\x01\x7F\xF2\x00\x00\x00\x45\x4A\x01\x00\x00\x00\x20\x00\x60\x00", 24);
    for (unsigned k = 0; k < 24; k++)
        sum += rdm[k];
    rdm[24] = (uint8_t)(sum >> 8);
    rdm[25] = (uint8_t)sum;
    log_packet_of(rdm, 26, 1, -1, -1);
    CHECK(log_texts_are("RDM GET DEVICE_INFO", "ok", 0), "an RDM request");
    log_packet_of(rdm, 20, 1, -1, -1);
    CHECK(log_texts_are("RDM CC? PID 0000", "cut", 0), "an RDM message cut off");
    rdm[25] ^= 1;
    log_packet_of(rdm, 26, 1, -1, -1);
    CHECK(log_texts_are("RDM GET DEVICE_INFO", "checksum", 1), "a wrong checksum");
    log_packet_of(rdm, 26, 1, -1, 9);
    CHECK(log_texts_are("RDM GET DEVICE_INFO", "unsure 1", 0), "a wrong checksum over an uncertain byte");
    rdm[20] = 0x21;                                      /* the reply: NACK */
    rdm[16] = 2;
    rdm[21] = 0x80;                                      /* a manufacturer's parameter */
    log_packet_of(rdm, 26, 1, 4, -1);
    CHECK(log_texts_are("RDM NACK, 26 bytes", "framing 1", 1), "an RDM reply with a framing error");
    rdm[20] = 0x20;
    log_packet_of(rdm, 23, 1, -1, -1);
    CHECK(log_texts_are("RDM GET PID 8060", "cut", 0), "a parameter without a name");

    /* 33b. the ring on the scope: a manual Run appends what it decoded, with the running number and
     * the time since the log was cleared; it survives another mode; a restart is not modelled here
     * (the block is zeroed by the start-up code) */
    memset(&S, 0, sizeof S);
    memset(&L, 0, sizeof L);
    f_ms = 900000;
    f_set_menus = f_set_theme = f_set_style = 0;
    f_mode = 0;
    f_stopped = 1;
    f_depth_idx = 1;
    f_rate_idx = 13;
    f_menu_cur = 6;
    f_menu_visible = 1;
    sm_reset();
    strip_reset();
    decode_menu_enter(0);
    S.place = PLACE_BOTTOM;
    ch_pos[0] = -25;
    if (!load("data/meas_ch1.bin", 0)) {
        SKIP("data/meas_ch1.bin missing");
        return;
    }
    set("LOG CLEAR");
    CHECK(L.t0 == 900000 && !L.count && !L.total && !S.logging, "LOG CLEAR: t0 %u, logging %u", (unsigned)L.t0, S.logging);
    f_ms += 12345;
    set("RUN");                                          /* two packets: a GET, and a reply the record cuts off */
    r = log_report();
    CHECK(L.count == 2 && L.total == 2 && !L.bad && !strcmp(r, "# log packets=2 bad=0 kept=2 sent=2\n"
          "1 12.345 ok RDM GET PID AFFF\n2 12.345 cut RDM CC? PID 0000\n# end\n"), "after one Run: %u entries\n%s", L.count, r);
    f_ms += 1000;
    soft_key(0);                                         /* the Run key appends the same way */
    CHECK(L.count == 4 && L.total == 4 && strstr(log_report(), "\n3 13.345 ok RDM GET PID AFFF\n4 13.345 cut "), "after the Run key: %u entries\n%s", L.count, reply);
    f_mode = 2;                                          /* another mode and back: still there */
    overlay_flush(fb);
    decode_task(2);
    f_mode = 0;
    decode_task(2);
    CHECK(L.count == 4 && strstr(log_report(), "kept=4 sent=4"), "after the multimeter: %u entries", L.count);
    /* a hunt appends the packets that pass its filter, as the file log does: Resp finds none here, RDM the GET */
    set("FILTER RESP");
    f_stopped = 0;
    set("HUNT");
    decode_task(2);
    f_stopped = 1;
    decode_task(2);
    CHECK(L.count == 4 && S.hunt != HUNT_OFF, "a hunt for replies logged %u entries", L.count - 4u);
    set("STOP");
    set("FILTER RDM");
    f_stopped = 0;
    set("HUNT");
    decode_task(2);
    f_stopped = 1;
    decode_task(2);
    CHECK(L.count == 5 && L.total == 5 && S.hunt == HUNT_OFF && strstr(log_report(), "\n5 13.") && strstr(reply, " ok RDM GET PID AFFF\n# end\n"),
          "a hunt for RDM: %u entries\n%s", L.count, reply);
    set("FILTER ANY");
    /* the ring holds the newest 128; the running number goes on, and after 65535 comes 0 */
    for (unsigned k = 0; k < 70; k++)
        set("RUN");
    CHECK(L.count == 128 && L.total == 145 && !strncmp(log_report(), "# log packets=145 bad=0 kept=128 sent=128\n18 13.", 48) &&
          strstr(reply, "\n145 13.345 cut RDM CC? PID 0000\n# end\n") && reply_n < 4400, "a full ring: %u entries, %u logged, %u characters\n%.120s",
          L.count, L.total, reply_n, reply);
    L.total = 65534;
    set("RUN");
    CHECK(L.total == 0 && strstr(log_report(), "\n65535 13.345 ok RDM GET PID AFFF\n0 13.345 cut RDM CC? PID 0000\n# end\n"), "the number after 65535: %.60s", reply);

    /* 33c. the list: the Decode list's last row opens it, full width, at its newest entry */
    real_widths = 1;
    soft_key(3);
    for (unsigned k = 0; k < 12; k++)
        press(12);
    CHECK(S.menu.sel == 12 && !strcmp(DECODE_MENU.label(12), "Packet log") && !strcmp(row_value(12), ">") && !L.open, "the row: sel %u '%s'", S.menu.sel,
          DECODE_MENU.label(12));
    press(14);
    memset(fb, 0xEE, 38400);
    counters_reset();
    overlay_flush(fb);
    CHECK(L.open && S.menu.sel == 127 && S.menu.top == 120 && drawn_is("LOG 0 packets, 0 bad") && drawn_is("128/129") &&
          drawn_is("0 13.345 RDM CC? PID 0000") && drawn_is("cut") && drawn_is("65535 13.345 RDM GET PID AFFF") && drawn_is("ok") &&
          fb_pixel(fb, 8, 100) == 8 && canaries_ok() && !any_drawn("DECODE"), "the list: sel %u top %u, '%s' '%s'", S.menu.sel, S.menu.top, drawn[0], drawn[1]);
    {
        unsigned widest = 0;                             /* every row fits the full width, in the real font */
        char v[MENU_VALUE_MAX];
        menu_state_t full = {MENU_OPEN | MENU_FULL, 0, 0};
        for (unsigned row = 0; row < 128; row++) {
            unsigned w = f_text_width(plog_label(row), 0);
            plog_value(row, v);
            w += f_text_width(v, 0) + 8;
            widest = w > widest ? w : widest;
        }
        CHECK(widest <= (unsigned)menu_inner_width(&full), "a row is %u pixels wide, the list has %d", widest, menu_inner_width(&full));
    }
    arrow_down(11, 40, 30);                              /* a held arrow repeats */
    arrow_up();
    CHECK(S.menu.sel <= 124 && S.menu.sel >= 100 && S.menu.top == S.menu.sel, "up held for 1.2 s: sel %u top %u", S.menu.sel, S.menu.top);
    n = S.menu.sel;
    set("RUN");                                          /* not at its end: the list stays where it is */
    CHECK(S.menu.sel == n && L.total == 2, "new packets moved a list that was scrolled up: sel %u", S.menu.sel);
    for (unsigned k = 0; k < 130; k++)
        press(12);
    CHECK(S.menu.sel == 128 && !strcmp(plog_label(128), "Clear log"), "down to the end: sel %u", S.menu.sel);
    press(11);
    set("RUN");                                          /* at its end: it follows the newest */
    counters_reset();
    overlay_flush(fb);
    CHECK(S.menu.sel == 127 && L.total == 4 && !strncmp(plog_label(127), "4 1", 3) && strstr(plog_label(127), " RDM CC? PID 0000") && any_drawn("4 1") &&
          drawn_is("LOG 4 packets, 0 bad"), "new packets at the end: sel %u, '%s'", S.menu.sel, drawn[0]);
    key_hook(8);                                         /* Back: the Decode list again, on its row */
    counters_reset();
    overlay_flush(fb);
    CHECK(!L.open && list_open() && S.menu.sel == 12 && any_drawn("DECODE") && any_drawn("Packet log"), "Back: open %u, sel %u", L.open, S.menu.sel);
    press(14);
    press(12);
    press(14);                                           /* "Clear log", right arrow */
    counters_reset();
    overlay_flush(fb);
    CHECK(L.open && !L.count && !L.total && drawn_is("LOG 0 packets, 0 bad") && drawn_is("Clear log") && drawn_is("1/1"),
          "Clear log: %u entries, '%s'", L.count, drawn[0]);
    soft_key(3);                                         /* Settings closes everything; the next opening is the Decode list */
    soft_key(3);
    CHECK(!L.open && list_open() && S.menu.sel == 0, "Settings again: open %u sel %u", L.open, S.menu.sel);
    soft_key(3);
    real_widths = 0;

    /* 33d. the bad count; a reply that is longer than its bound sends the newest that fit; LOG ON / OFF as before */
    L.t0 = f_ms - 4000000;
    memset(sig[0], 26, sizeof sig[0]);
    {
        static uint8_t b20[20];
        for (unsigned k = 1; k < 20; k++)
            b20[k] = 0x55;
        syn_dmx(sig[0], 8000, 4 << 8, 20, b20, 20, 60, 6);   /* six short DMX frames ... */
        sig[0][20 * 4 + 28 * 4 + 44 * 3 + 38] = -24;         /* ... the first with a framing error (a stop bit low) */
        sig[0][20 * 4 + 28 * 4 + 44 * 3 + 39] = -24;
    }
    for (unsigned k = 0; k < 22; k++)
        set("RUN");
    r = log_report();
    {
        unsigned lines = count_str(r, "\n") - 2, longest = 0, len = 0;
        for (const char *p = strchr(r, '\n') + 1; *p; p++)
            if (*p == '\n') {
                longest = len > longest ? len : longest;
                len = 0;
            } else {
                len++;
            }
        CHECK(L.count == 128 && L.total == 132 && L.bad == 22 && lines < 128 && lines > 90 && reply_n < 4400 && reply_n > 3900 && longest <= 80 &&
              strstr(r, "# log packets=132 bad=22 kept=128 sent=") && strstr(r, " framing:1 DMX 19 slots, start 00\n") &&
              strstr(r, "\n132 4000.000 ok DMX 19 slots, start 00\n# end\n"), "a long log: %u lines, %u characters, longest %u, bad %u\n%.200s", lines, reply_n,
              longest, L.bad, r);
    }
    set("LOG ON");
    CHECK(S.logging == 1 && L.count == 128, "LOG ON: logging %u, %u entries", S.logging, L.count);
    set("LOG OFF");
    CHECK(S.logging == 0 && L.count == 128, "LOG OFF: logging %u, %u entries", S.logging, L.count);
    set("LOG CLEAR");
    CHECK(!L.count && !strcmp(log_report(), "# log packets=0 bad=0 kept=0 sent=0\n# end\n"), "LOG CLEAR: %s", reply);
    /* 33e. safe mode: the safe-mode line, and nothing is logged */
    enter_safe();
    set("RUN");
    set("LOG CLEAR");
    CHECK(!strncmp(log_report(), "# safe mode", 11) && !L.count, "safe mode: %s", reply);
    f_ms = 900000;
    memset(&S, 0, sizeof S);
    memset(&L, 0, sizeof L);
    sm_reset();
    strip_reset();
    decode_menu_enter(0);
}

/* ---- section 35: the lane under the waveform (step 10) ----------------------------------------- */

static int lane_text_x(const char *text, int y)           /* x of a text of the last frame on line y, -1 if it is not there */
{
    for (unsigned k = 0; k < n_draws && k < MAXD; k++)
        if (drawn_y[k] == y && !strcmp(drawn[k], text))
            return drawn_x[k];
    return -1;
}

static void section35(void)
{
    uint8_t *fb = fbmem + 64;
    int ys[48], p0, p1, solid, x, y0 = 174 - 2 * 14;
    unsigned n, sel, keys0;
    int32_t a, b;

    memset(&S, 0, sizeof S);
    memset(&L, 0, sizeof L);
    f_ms = 900000;
    f_set_menus = f_set_theme = f_set_style = 0;
    f_mode = 0;
    f_stopped = 1;
    f_depth_idx = 1;
    f_rate_idx = 13;
    f_menu_cur = 6;
    f_menu_visible = 1;
    f_popup_ms = 0;
    f_popup_on = 0;
    deep_n = 0;
    sm_reset();
    strip_reset();
    decode_menu_enter(0);
    S.place = PLACE_BOTTOM;
    real_widths = 1;
    lane_model = 1;
    f_tb_idx = 17;                                       /* the record as taken: 500 us/div, 20 samples a column from sample 1000 */
    win_start = 1000;
    win_spc = 20.0f;
    win_c0 = 0;
    win_c1 = 299;
    memset(sig[1], 0, sizeof sig[1]);
    if (load_any("bus_rdm_1M_1.bin", sig[0], 8000) != 8000) {
        SKIP("bus_rdm_1M_1.bin missing");
        lane_model = 0;
        real_widths = 0;
        return;
    }
    /* 35a. the short list has no positions: the lane says so, and the arrows stay the stock firmware's */
    strips_set(0);
    S.view = VIEW_LANE;
    set("RUN");
    n = frame(ys, &p0, &p1, &solid);
    keys0 = n_keys;
    key_hook(14);
    CHECK(S.status == ST_OK && !S.dec.use_ll && n == 1 && drawn_is("Lane: needs Screen memory = Strips (positions)") && p0 == y0 - 1 && p1 == 186 && solid &&
          n_keys == keys0 + 1 && !lane_on() && !strcmp(view_name(VIEW_LANE), "Lane"), "the short list: %u lines, '%s', backing %d..%d", n, drawn[0], p0, p1);
    /* 35b. the long list: a box per event at the columns of its samples. Two RDM messages; the first
     * BREAK begins at sample ev_pos(0): column (pos - 1000) / 20 */
    strips_set(1);
    set("RUN");
    CHECK(S.status == ST_OK && S.dec.use_ll && ev_count(&S.dec) == 77 && lane_on() && lane_sel() == 0, "the long list: status %u, %u events", S.status, ev_count(&S.dec));
    memset(fb, 0xEE, 38400);
    sdraw();
    lane_span(0, &a, &b);
    x = 11 + (int)(a - 1000) / 20;
    CHECK(ev_type(&S.dec, 0) == EV_BREAK && a == (int32_t)ev_pos(&S.dec, 0) && b - a == 45 * 4 && fb_pixel(fb, x + 1, y0 + 3) == 3 && fb_pixel(fb, x, y0 + 3) == 8 &&
          fb_pixel(fb, x - 2, y0 + 3) == 2 && fb_pixel(fb, x + 4, y0) == 8 && any_drawn("BREAK 45 bits") && any_drawn("1/2 RDM GET"),
          "the BREAK's box: samples %d..%d, x %d, pixels %d %d %d, '%s'", (int)a, (int)b, x, fb_pixel(fb, x + 1, y0 + 3), fb_pixel(fb, x, y0 + 3),
          fb_pixel(fb, x - 2, y0 + 3), drawn[0]);
    /* right: the next events; zoomed in four steps (0.8 samples a column) a byte is 55 columns wide and has its text */
    press(14);
    press(14);
    CHECK(lane_sel() == 2 && ev_type(&S.dec, 2) == EV_BYTE && ev_val(&S.dec, 2) == 0xCC, "right twice: event %u", lane_sel());
    for (unsigned k = 0; k < 4; k++)
        press(11);
    memset(fb, 0xEE, 38400);
    sdraw();
    lane_span(2, &a, &b);
    x = lane_text_x("CC", y0);
    CHECK(f_tb_idx == 13 && win_spc > 0.79f && win_spc < 0.81f && b - a == 44 && lane_col(a + 22) >= 148 && lane_col(a + 22) <= 152 &&
          x > 11 + lane_col(a) && x < 11 + lane_col(b) - 12 && fb_pixel(fb, 11 + lane_col(a) + 2, y0 + 3) == 3 && lane_text_x("01", y0) - x >= 50 &&
          lane_text_x("01", y0) - x <= 60 && lane_text_x("start", y0 + 14) == 11 + lane_col(a) + 2 && lane_text_x("sub", y0 + 14) > lane_text_x("start", y0 + 14) + 50 &&
          lane_text_x("sub", y0 + 14) < lane_text_x("01", y0) && any_drawn("byte 1 of 31") && lane_text_x("MB", y0) > 0 && lane_text_x("MB", y0) < x,
          "zoomed in: time base %u, %.2f samples a column, byte %d..%d in column %d..%d, its text at %d", f_tb_idx, (double)win_spc, (int)a, (int)b, lane_col(a),
          lane_col(b), x);
    /* right until the event leaves the middle: the window follows, the selected byte stays inside the plot */
    sel = lane_sel();
    for (unsigned k = 0; k < 8; k++) {
        press(14);
        lane_span(lane_sel(), &a, &b);
        CHECK(lane_sel() == sel + 1 + k && lane_col(a + 22) >= 20 && lane_col(a + 22) < 280, "right %u: event %u in column %d", k + 1, lane_sel(), lane_col(a + 22));
    }
    sdraw();
    CHECK(any_drawn("byte 9 of 31") && lane_text_x("to 7FF1:00000102", y0 + 14) >= 13, "the destination field: '%s'", drawn[0]);
    /* the stock limits: zoom in stops at 0.02 samples a column, zoom out at 800, with the stock message */
    for (unsigned k = 0; k < 12; k++)
        press(11);
    lane_span(lane_sel(), &a, &b);
    CHECK(f_tb_idx == 8 && win_spc < 0.021f && lane_col(a + 22) >= 100 && lane_col(a + 22) <= 200, "zoom in to the limit: time base %u, %.3f", f_tb_idx, (double)win_spc);
    for (unsigned k = 0; k < 20; k++)
        press(12);
    CHECK(f_tb_idx == 22 && win_spc > 799.0f && lane_sel() == sel + 8, "zoom out to the limit: time base %u, %.1f", f_tb_idx, (double)win_spc);
    for (unsigned k = 0; k < 5; k++)
        press(11);
    /* left to the first event and no further; Next goes to the next packet's first byte */
    for (unsigned k = 0; k < 20; k++)
        press(13);
    CHECK(lane_sel() == 0, "left to the start: event %u", lane_sel());
    soft_key(1);
    {
        pkt_t pk;
        pkt_get(&S.dec, 1, &pk);
        CHECK(lane_sel() == pk.first && pk.first > 30, "Next: event %u, the second packet begins at %u", lane_sel(), pk.first);
        lane_span(lane_sel(), &a, &b);
        CHECK(lane_col(a) >= 0 && lane_col(a) < 300, "Next: the window did not follow (column %d)", lane_col(a));
    }
    /* 35c. the lane yields: an open list is drawn in its place and takes the arrows; running, or
     * another view, the arrows are the stock firmware's; a stock message goes above the block */
    CHECK(draw_ours(fb) == y0 - 14, "the line for a stock message: %d", draw_ours(fb));
    soft_key(3);
    sdraw();
    sel = lane_sel();
    key_hook(12);
    CHECK(any_drawn("DECODE") && !any_drawn("byte ") && lane_sel() == sel && S.menu.sel == 1, "a list over the lane: sel %u, list row %u", lane_sel(), S.menu.sel);
    soft_key(3);
    keys0 = n_keys;
    f_stopped = 0;
    key_hook(14);
    f_stopped = 1;
    S.view = VIEW_AUTO;
    key_hook(14);
    S.view = VIEW_LANE;
    f_menu_visible = 0;
    key_hook(14);
    f_menu_visible = 1;
    CHECK(n_keys == keys0 + 3 && lane_sel() == sel, "arrows while running, in another view, without the bar: %u went to the stock handler", n_keys - keys0);
    /* 35d. a DMX frame: slot numbers under the boxes, uncertain bytes and errors keep their marks */
    if (load_any("gen_dmx_inverted_1M_0.bin", sig[0], 8000) == 8000) {
        f_tb_idx = 17;
        win_start = 1000;
        win_spc = 20.0f;
        set("RUN");
        for (unsigned k = 0; k < 60; k++)
            press(14);
        for (unsigned k = 0; k < 4; k++)
            press(11);
        sdraw();
        CHECK(S.status == ST_OK && S.dec.invert && lane_on() && any_drawn("byte ") && n_draws >= 8, "a DMX frame in the lane: status %u, %u texts", S.status, n_draws);
    }
    lane_model = 0;
    real_widths = 0;
    f_tb_idx = 17;
    win_start = 1000;
    win_spc = 20.0f;
    f_set_menus = 0;
    memset(&S, 0, sizeof S);
    sm_reset();
    strip_reset();
    decode_menu_enter(0);
}

/* ---- section 36: the System lists in multimeter mode -------------------------------------------- */

/* Multimeter mode with the meter screen on the display (Menus = List, Meter screen = New, USB the
 * command device) and the display task as section 33 models it: the stock renderer runs only when
 * meter_render lets it, and then shows the soft keys again (FUN_0803E05C). The keys go through the
 * key task's call of the multimeter handler, which dmm_key_hook stands in for. */
static void dmm_lists_reset(void)
{
    meter_reset();
    f_set_meter = 32;                                    /* (trend span 8 h: no column ends in these passes) */
    f_set_style = 0;
    f_set_theme = 0;
    f_popup_on = 0;
    f_popup_ms = 0;
    memset(fbmem, 0x5A, sizeof fbmem);
    memset(shown_fb, 0, sizeof shown_fb);
    fast_model = 1;
    settle("1.000", " V");
    for (int k = 0; k < 4; k++)
        sys_pass(30);
}

/* 36.14: a down arrow held for 34 passes of 30 ms: one step at the press, then one for each 100 ms slot
 * of the hold from slot 6 on (arrow_step: 0.6 s) - slots 6, 7, 8, 9 within its 0.99 s - as in scope mode */
#define HELD_STEPS 5

static void dmm_row(unsigned row)                        /* the open list on this row, by keys of the scope (at most 16 presses) */
{
    for (int k = 0; k < 16 && S.menu.sel > row; k++)
        tap(11);
    for (int k = 0; k < 16 && S.menu.sel < row; k++)
        tap(12);
}

static void section36(void)
{
    printf("section 36\n");
    dmm_lists_reset();

    /* 36.1 System: our System list over the meter screen. Menu 5 is current with its bar hidden; the
     * stock renderer does not run, so its bar is never drawn; the meter screen leaves its soft-key labels
     * out (F1..F4 do nothing while the list is open); and every pass sends a frame with the list */
    fast_mark();
    n_dmm_keys = 0;
    tap(9);
    CHECK(sm_shown(&S.menu) == SM_SYSTEM && f_menu_cur == 5 && f_menu_visible == 0 && n_dmm_keys == 1,
          "System in multimeter mode: list %d, menu %u, bar %u, %u keys to the stock handler", sm_shown(&S.menu), f_menu_cur, f_menu_visible, n_dmm_keys);
    CHECK(!STOCKED && !strcmp(title_drawn(), "SYSTEM") && any_drawn("Brightness") && stat(0)[0] && !text_anywhere("Voltage") && stock_left(shown_fb, 0) == 0 &&
          canaries_ok(), "the System list over the meter screen: stock renderer %u, title '%s', MIN '%s', soft keys %d", STOCKED, title_drawn(), stat(0),
          text_anywhere("Voltage"));
    for (int k = 0; k < 4; k++) {
        fast_mark();
        sys_pass(30);
        CHECK(!STOCKED && SENT == 1 && !strcmp(title_drawn(), "SYSTEM") && f_menu_visible == 0, "pass %d with the list: stock renderer %u, sent %u, title '%s', bar %u", k,
              STOCKED, SENT, title_drawn(), f_menu_visible);
    }

    /* 36.2 a row changes through its stock routine, as in scope mode */
    {
        uint8_t b = f_bright;
        calls[0] = 0;
        tap(14);
        CHECK(f_bright == b + 1 && strstr(calls, "bright(") && sm_shown(&S.menu) == SM_SYSTEM, "Brightness in multimeter mode: %u -> %u, calls '%s'", b, f_bright, calls);
        tap(13);
        CHECK(f_bright == b, "Brightness back: %u", f_bright);
    }

    /* 36.3 F1..F4 while the list is open: nothing - not the multimeter's functions, not the hidden System bar */
    {
        unsigned nk = n_dmm_keys;
        uint8_t fn = dmm_func;
        n_soft_dispatch = 0;
        for (int k = 1; k <= 4; k++)
            tap(k);
        CHECK(n_dmm_keys == nk && dmm_func == fn && !f_confirm && !n_soft_dispatch && sm_shown(&S.menu) == SM_SYSTEM, "F1..F4 with the list: %u to the stock handler, function %u, confirmation %02x",
              n_dmm_keys - nk, dmm_func, f_confirm);
    }

    /* 36.4 About and back: Back returns to the System list, on its row; the stock firmware does not see it */
    dmm_row(SY_ABOUT);
    tap(14);
    CHECK(sm_shown(&S.menu) == SM_ABOUT && !strcmp(title_drawn(), "ABOUT") && f_menu_cur == 5, "About in multimeter mode: list %d, title '%s'", sm_shown(&S.menu), title_drawn());
    {
        unsigned nk = n_dmm_keys;
        tap(8);
        CHECK(sm_shown(&S.menu) == SM_SYSTEM && S.menu.sel == SY_ABOUT && f_menu_cur == 5 && n_dmm_keys == nk, "Back in About: list %d, row %u, menu %u, %u to the stock handler",
              sm_shown(&S.menu), S.menu.sel, f_menu_cur, n_dmm_keys - nk);
    }

    /* 36.5 Service: every row greyed in multimeter mode, and saying why; two right presses on each do nothing */
    dmm_row(SY_SERVICE);
    tap(14);
    CHECK(sm_shown(&S.menu) == SM_SERVICE, "Service in multimeter mode: list %d", sm_shown(&S.menu));
    for (unsigned r = 0; r < V_ROWS; r++)
        CHECK(lv(sm_def(SM_SERVICE), r)[0] == '~', "Service row %u is not greyed in multimeter mode: '%s'", r, lv(sm_def(SM_SERVICE), r));
    for (unsigned r = 0; r < V_ROWS; r++) {
        dmm_row(r);
        n_update = 0;
        calls[0] = 0;
        tap(14);
        wait_ms(420);
        tap(14);
        CHECK(!n_update && !f_confirm && !strstr(calls, "defaults") && !strstr(calls, "factory") && !strstr(calls, "calibrate") && sm_shown(&S.menu) == SM_SERVICE &&
              !strcmp(note_drawn(), "Scope mode only"), "Service row %u in multimeter mode: update %u, confirmation %02x, calls '%s', notice '%s'", r, n_update, f_confirm, calls,
              note_drawn());
    }
    tap(8);
    CHECK(sm_shown(&S.menu) == SM_SYSTEM && S.menu.sel == SY_SERVICE, "Back in Service: list %d, row %u", sm_shown(&S.menu), S.menu.sel);

    /* 36.6 Back in the System list: the list goes and the multimeter's own menu is current again (the
     * stock Back does it); the soft-key labels are back, the arrows open the meter screen's own list */
    tap(8);
    CHECK(!sm_shown(&S.menu) && !(S.menu.flags & MENU_OPEN) && f_menu_cur == 7, "Back in the System list: list %d, flags %02x, menu %u", sm_shown(&S.menu), S.menu.flags,
          f_menu_cur);
    CHECK(fast_wrong() == 0, "the passes after Back: %u pixels of the display are not the meter screen (the list stayed)", fast_wrong());
    sys_pass(30);
    CHECK(!title_drawn()[0] || strcmp(title_drawn(), "SYSTEM"), "the System list is still drawn after Back");
    CHECK(!STOCKED && stock_left(shown_fb, 0) == 0, "from System to Back the stock renderer ran %u times", STOCKED);
    tap(12);
    CHECK((MM.menu.flags & MENU_OPEN) && !sm_shown(&S.menu), "the arrows after the System list: METER list %s", MM.menu.flags & MENU_OPEN ? "open" : "closed");
    tap(8);
    CHECK(!(MM.menu.flags & MENU_OPEN), "Back did not close the METER list");
    fast_mark();
    sys_pass(30);
    sys_pass(30);
    CHECK(text_anywhere("Voltage") || !n_draws, "the soft-key labels did not come back");
    CHECK(fast_wrong() == 0, "after the System list the display is not the meter screen: %u pixels", fast_wrong());

    /* 36.7 System again closes it, the same way */
    tap(9);
    CHECK(sm_shown(&S.menu) == SM_SYSTEM, "System did not open the list again");
    tap(9);
    CHECK(!sm_shown(&S.menu) && !(S.menu.flags & MENU_OPEN) && f_menu_cur == 7, "System again: list %d, menu %u", sm_shown(&S.menu), f_menu_cur);

    /* 36.8 the Menu Time: the list goes, the multimeter's menu is current again, and the stock System bar
     * never came up in between */
    tap(9);
    fast_mark();
    wait_ms(10000 + 300);
    CHECK(!sm_shown(&S.menu) && !(S.menu.flags & MENU_OPEN) && f_menu_cur == 7 && !STOCKED && stock_left(shown_fb, 0) == 0,
          "Menu Time over the System list: list %d, menu %u, stock renderer %u", sm_shown(&S.menu), f_menu_cur, STOCKED);

    /* 36.9 Run/Stop (HOLD) and Measure (RANGE) are the multimeter's, with the list staying; Mode takes it away */
    tap(9);
    {
        unsigned nk = n_dmm_keys;
        uint8_t hold = dmm_hold;
        tap(18);
        tap(15);
        CHECK(dmm_hold != hold && n_dmm_keys == nk + 2 && sm_shown(&S.menu) == SM_SYSTEM, "HOLD / RANGE with the list: hold %u, %u to the stock handler, list %d", dmm_hold,
              n_dmm_keys - nk, sm_shown(&S.menu));
        tap(18);
        phys_key = 5;                                    /* Mode: delivered on its release */
        sys_pass(30);
        phys_key = 0;
        f_menu_timer = FW_MENU_RELOAD;
        sys_pass(30);
        CHECK(!(S.menu.flags & MENU_OPEN) && n_dmm_keys == nk + 4, "Mode with the list: flags %02x, %u to the stock handler", S.menu.flags, n_dmm_keys - nk);
    }

    /* 36.10 where the multimeter keeps the stock System menu: Menus = Stock, Meter screen = Stock, the
     * scope as a USB drive, the factory menu unlocked; and in safe mode */
    for (int why = 1; why < 6; why++) {                  /* (0, Menus = Stock, and 2, a USB drive: since 2026-12-04 the System list stays, 36.17; */
        if (why == 1 || why == 2)                        /* 1, Meter screen = Stock: it stays there too, the way back to New - 40.14) */
            continue;
        static const char *const name[6] = {"Menus = Stock", "Meter screen = Stock", "a USB drive", "the factory menu", "safe mode", "the factory key mode"};
        dmm_lists_reset();
        if (why == 0)
            f_set_menus = 1;
        else if (why == 1)
            f_set_meter = 1;
        else if (why == 2)
            f_usb_hid = 0;
        else if (why == 3)
            f_factory_menu = 1;
        else if (why == 4)
            enter_safe();
        else
            f_factory_keys = 1;
        tap(9);
        CHECK(!sm_shown(&S.menu) && (why == 4 || !(S.menu.flags & MENU_OPEN)) && f_menu_cur == (why == 3 ? 8 : 5) && f_menu_visible == 1, "%s: list %d, flags %02x, menu %u, bar %u", name[why],
              sm_shown(&S.menu), S.menu.flags, f_menu_cur, f_menu_visible);
        f_set_menus = 0;
        f_set_meter = 32;
        f_usb_hid = 1;
        f_factory_menu = f_factory_keys = 0;
        if (why == 4) {
            memset(&S, 0, sizeof S);
            decode_menu_enter(0);
        }
    }

    /* 36.17 Menus = Stock in multimeter mode: the System key still opens the System list (its Menus row is the
     * way back); and as a USB drive, where the meter screen goes on */
    dmm_lists_reset();
    f_set_menus = 1;
    tap(9);
    CHECK(sm_shown(&S.menu) == SM_SYSTEM && f_menu_visible == 0 && !strcmp(title_drawn(), "SYSTEM"), "Menus = Stock, multimeter, System: list %d, bar %u",
          sm_shown(&S.menu), f_menu_visible);
    tap(8);
    f_set_menus = 0;
    f_usb_hid = 0;
    tap(9);
    CHECK(sm_shown(&S.menu) == SM_SYSTEM && !strcmp(title_drawn(), "SYSTEM"), "a USB drive, multimeter, System: list %d", sm_shown(&S.menu));
    tap(8);
    f_usb_hid = 1;

    /* 36.11 a row that turns the lists of the multimeter off from inside (Meter screen = Stock; Menus
     * no longer does, 36.17): the list goes, and the stock System menu is there */
    dmm_lists_reset();
    tap(9);
    dmm_row(SY_METER);
    tap(14);
    sys_pass(30);
    CHECK(f_set_meter == 1 && sm_shown(&S.menu) == SM_SYSTEM, "Meter screen = Stock from the list: the list stays over the stock screen (40.14): flags %02x, menu %u",
          S.menu.flags, f_menu_cur);
    tap(8);
    sys_pass(30);
    f_set_meter = 32;

    /* 36.12 over USB: `:PRACTISE:KEYSET 9` opens it, `:DECode KEY` arrows move in it (not in the meter
     * screen's list), the USB row is the panel's only, Back closes; `:DECode KEY 9` stays refused */
    dmm_lists_reset();
    keyset(9);
    CHECK(sm_shown(&S.menu) == SM_SYSTEM, "KEYSET 9 in multimeter mode: list %d", sm_shown(&S.menu));
    deckey(12);
    CHECK(S.menu.sel == 1 && !(MM.menu.flags & MENU_OPEN), "DECode KEY 12 with the list: row %u, METER list %s", S.menu.sel, MM.menu.flags & MENU_OPEN ? "open" : "closed");
    for (int k = 0; k < 16 && S.menu.sel < SY_USB; k++)
        deckey(12);
    deckey(14);
    CHECK(f_usb_hid == 1 && !strcmp(note_drawn(), "Front-panel keys only"), "the USB row over USB: hid %u, notice '%s'", f_usb_hid, note_drawn());
    keyset(8);
    CHECK(!sm_shown(&S.menu) && f_menu_cur == 7, "KEYSET 8: list %d, menu %u", sm_shown(&S.menu), f_menu_cur);
    deckey(9);
    CHECK(!sm_shown(&S.menu) && f_menu_cur == 7, "DECode KEY 9 opened something: list %d, menu %u", sm_shown(&S.menu), f_menu_cur);

    /* 36.13 a stock popup that is a banner of the meter screen (Low Battery) comes while the list is open:
     * it stays the stock firmware's (not taken off as under a list in scope mode), the list stays */
    dmm_lists_reset();
    tap(9);
    {
        unsigned cleared = n_popup_clear;
        f_popup_set(0x1B);
        for (int k = 0; k < 3; k++)
            sys_pass(30);
        CHECK(f_popup_on == 1 && f_popup == 0x1B && n_popup_clear == cleared && sm_shown(&S.menu) == SM_SYSTEM && !strcmp(title_drawn(), "SYSTEM"),
              "Low Battery under the System list: popup %u (%02x), %u taken off, list %d, title '%s'", f_popup_on, f_popup, n_popup_clear - cleared, sm_shown(&S.menu),
              title_drawn());
        f_popup_on = 0;
        f_popup_ms = 0;
        tap(8);
    }

    /* 36.14 a held arrow runs on in the list, as in scope mode (one step, then one per 100 ms from 0.6 s) */
    dmm_lists_reset();
    tap(9);
    hold_split = 1;
    phys_key = 12;
    for (int k = 0; k < 34; k++)                         /* about 1 s: the first step, then 0.6 s .. 1 s in steps of 100 ms */
        sys_pass(30);
    phys_key = 0;
    sys_pass(30);
    hold_split = 0;
    CHECK(S.menu.sel == HELD_STEPS && sm_shown(&S.menu) == SM_SYSTEM, "a held down arrow in the System list: row %u, not %d", S.menu.sel, HELD_STEPS);
    tap(8);

    /* 36.16 list bytes left over in the wrong place (no key of ours put them there): a System list with the
     * multimeter's own menu current, another list with the stock System menu up. They go; the stock Back is
     * not sent for them */
    for (int k = 0; k < 2; k++) {
        unsigned nk;
        dmm_lists_reset();
        if (k) {
            f_menu_cur = 5;
            f_menu_visible = 1;
        }
        S.menu.flags = (uint8_t)(MENU_OPEN | (k ? SM_TRIGGER : SM_SYSTEM) << SM_SHIFT);
        nk = n_dmm_keys;
        sys_pass(30);
        CHECK(!(S.menu.flags & MENU_OPEN) && n_dmm_keys == nk && f_menu_cur == (k ? 5 : 7), "left-over list %d: flags %02x, %u keys to the stock handler, menu %u", k, S.menu.flags,
              n_dmm_keys - nk, f_menu_cur);
    }

    /* 36.15 the full width: the list inside the framebuffer, the meter screen under it */
    dmm_lists_reset();
    f_set_style = 1;
    tap(9);
    sys_pass(30);
    CHECK(!strcmp(title_drawn(), "SYSTEM") && canaries_ok() && stat(0)[0], "the full-width System list in multimeter mode: title '%s'", title_drawn());
    tap(8);
    f_set_style = 0;

    fast_model = 0;
    f_set_meter = 1;
    memset(&S, 0, sizeof S);
    sm_reset();
    decode_menu_enter(0);
}

/* ---- section 37: themes - 8 built-in, 8 own slots (analysis/theme_plan.md) ---------------------- */

static void own_slot(unsigned s, const char *name, uint16_t base)   /* slot s (0..7) used, its colours base, base + 1, ... */
{
    for (unsigned k = 0; k < 13; k++)
        theme_slot[s].c[k] = (uint16_t)(base + k);
    snprintf(theme_slot[s].name, sizeof theme_slot[s].name, "%s", name);
    theme_slot[s].used = 1;
}

static int pal_from(uint16_t base)                       /* the last 13 palette writes are base, base + 1, ... */
{
    if (n_pal < 13)
        return 0;
    for (unsigned k = 0; k < 13; k++)
        if (pal_log_reg[n_pal - 13 + k] != 0xC0 + k || pal_log_val[n_pal - 13 + k] != (uint16_t)(base + k))
            return 0;
    return 1;
}

static unsigned theme_file_text(const char *name, char *buf, unsigned max)   /* themes/<name>.json of the project, as text */
{
    char path[64];
    FILE *f;
    unsigned n = 0;
    snprintf(path, sizeof path, "../../themes/%s.json", name);
    f = fopen(path, "rb");
    if (f) {
        n = (unsigned)fread(buf, 1, max - 1, f);
        fclose(f);
    }
    buf[n] = 0;
    return n;
}

/* The page's file with every colour as the scope gives it back: RGB565 -> #RRGGBB (r5 << 3 | r5 >> 2 ...) */
static void theme_expect(const char *text, unsigned n, char *out, unsigned max)
{
    unsigned o = 0;
    for (unsigned i = 0; i < n && o + 8 < max; ) {
        if (text[i] == '#' && i + 7 <= n) {
            unsigned r, g, b, v;
            sscanf(text + i + 1, "%2x%2x%2x", &r, &g, &b);
            v = (r >> 3) << 11 | (g >> 2) << 5 | (b >> 3);
            r = v >> 11, g = v >> 5 & 63, b = v & 31;
            o += (unsigned)snprintf(out + o, max - o, "#%02X%02X%02X", r << 3 | r >> 2, g << 2 | g >> 4, b << 3 | b >> 2);
            i += 7;
        } else {
            out[o++] = text[i++];
        }
    }
    out[o] = 0;
}

static void section37(void)
{
    static const uint16_t STOCK[13] = {0x3A0C, 0x10A3, 0xFF20, 0x6E3E, 0x07E0, 0xCE9B, 0xF8E0, 0x4A69, 0x2187, 0x7431, 0xFBE4, 0x17DE, 0xB9F7};
    static const uint16_t AMBER[13] = {0x3900, 0x1060, 0xFD80, 0xFF36, 0xFE27, 0xDCC5, 0xFAA6, 0x6A22, 0x20A0, 0xABA5, 0xFBC3, 0xFED1, 0xED0D};
    printf("section 37\n");
    memset(theme_slot, 0, sizeof theme_slot);

    /* 37.1 the theme byte: 0..7 built-in, bit 5 an own slot, bits 3..4 the grid, bits 6..7 not ours */
    for (unsigned b = 0; b < 8; b++) {
        f_set_theme = (uint8_t)b;
        CHECK(theme_cur() == b && theme_grid() == 0, "byte %02x: theme %u grid %u", b, theme_cur(), theme_grid());
        f_set_theme = (uint8_t)(0x20 | b);
        CHECK(theme_cur() == 8 + b, "byte %02x: theme %u, not own slot %u", 0x20 | b, theme_cur(), b + 1);
    }
    f_set_theme = 0x18 | 0x25;
    CHECK(theme_cur() == 13 && theme_grid() == 3, "byte 3D: theme %u grid %u", theme_cur(), theme_grid());
    {
        static const uint8_t notours[] = {0x40, 0x80, 0xC5, 0x65};
        for (unsigned i = 0; i < sizeof notours; i++) {
            f_set_theme = notours[i];
            CHECK(theme_cur() == 0 && theme_grid() == 0, "byte %02x is not ours: theme %u grid %u", notours[i], theme_cur(), theme_grid());
        }
    }

    /* 37.2 setting keeps the grid, and the grid keeps the theme */
    f_set_theme = 2 << 3;
    theme_set(13);
    CHECK(f_set_theme == (0x10 | 0x20 | 5), "theme_set(13), grid 2: byte %02x", f_set_theme);
    theme_set(3);
    CHECK(f_set_theme == (0x10 | 3), "theme_set(3), grid 2: byte %02x", f_set_theme);
    theme_set(9);
    theme_grid_set(1);
    CHECK(f_set_theme == (0x08 | 0x20 | 1) && theme_cur() == 9, "grid 1 on own slot 2: byte %02x", f_set_theme);
    theme_set(16);
    CHECK(theme_cur() == 0, "theme_set(16): %u", theme_cur());

    /* 37.3 writing: a built-in row; an own slot's colours; an empty own slot = the stock row */
    counters_reset();
    theme_write(5);
    CHECK(n_pal == 13 && pal_is(AMBER), "theme 5 (Amber): %u writes", n_pal);
    own_slot(1, "Mine", 0x1000);
    counters_reset();
    theme_write(9);
    CHECK(n_pal == 13 && pal_from(0x1000), "own slot 2: %u writes", n_pal);
    theme_slot[1].used = 0;
    counters_reset();
    theme_write(9);
    CHECK(n_pal == 13 && pal_is(STOCK), "empty own slot 2: %u writes, not the stock row", n_pal);
    counters_reset();
    theme_write(16);
    CHECK(n_pal == 0, "theme 16 wrote %u registers", n_pal);

    /* 37.4 names */
    CHECK(!strcmp(theme_name(5), "Amber") && !strcmp(theme_name(6), "Ice") && !strcmp(theme_name(7), "High contrast"),
          "names 5..7: %s / %s / %s", theme_name(5), theme_name(6), theme_name(7));
    own_slot(2, "Night shift", 0x2000);
    CHECK(!strcmp(theme_name(10), "Night shift") && !strcmp(theme_name(11), "Own 4") && !strcmp(theme_name(15), "Own 8"),
          "own names: %s / %s / %s", theme_name(10), theme_name(11), theme_name(15));

    /* 37.5 stepping: the built-in ones, then the own slots that are used */
    memset(theme_slot, 0, sizeof theme_slot);
    CHECK(theme_step(7, 1) == 0 && theme_step(0, -1) == 7 && theme_step(3, 1) == 4, "no own slots: 7+1 %u, 0-1 %u", theme_step(7, 1), theme_step(0, -1));
    own_slot(1, "Two", 0x2000);
    own_slot(4, "Five", 0x5000);
    CHECK(theme_step(7, 1) == 9 && theme_step(9, 1) == 12 && theme_step(12, 1) == 0 && theme_step(0, -1) == 12 && theme_step(9, -1) == 7,
          "slots 2 and 5: 7+1 %u, 9+1 %u, 12+1 %u, 0-1 %u, 9-1 %u", theme_step(7, 1), theme_step(9, 1), theme_step(12, 1), theme_step(0, -1), theme_step(9, -1));
    CHECK(theme_step(11, 1) == 12 && theme_step(11, -1) == 9, "from empty slot 4: +1 %u, -1 %u", theme_step(11, 1), theme_step(11, -1));
    CHECK(theme_step(16, 1) == 1, "from a number that is none: %u", theme_step(16, 1));

    /* 37.a the theme file (theme_parse / theme_json): every file of themes/ loads */
    {
        static const char *const files[15] = {"stock", "matrix", "synthwave", "vaporwave", "game-boy", "amber-terminal", "ice", "high-contrast",
                                              "cyberpunk", "ember", "graphite", "lava", "midnight", "royal", "signal"};
        static const char *const names[15] = {"Stock", "Matrix", "Synthwave", "Vaporwave", "Game Boy", "Amber terminal", "Ice", "High contrast",
                                               "Cyberpunk", "Ember", "Graphite", "Lava", "Midnight", "Royal", "Signal"};
        static char text[1024], json[1024], want[1024];
        for (unsigned f = 0; f < 15; f++) {
            struct theme_own t, back;
            unsigned n = theme_file_text(files[f], text, sizeof text), len;
            memset(&t, 0xAB, sizeof t);
            CHECK(n > 300 && theme_parse(text, n, &t) && t.used == 1 && !strcmp(t.name, names[f]), "themes/%s.json: parse, name '%s'", files[f], t.name);
            if (f < 8)
                CHECK(!memcmp(t.c, PALETTE[f], sizeof t.c), "themes/%s.json: not the built-in palette %u", files[f], f);
            len = theme_json(&t, json, sizeof json);
            memset(&back, 0xCD, sizeof back);
            CHECK(len > 300 && len < sizeof json && theme_parse(json, len, &back) && !memcmp(back.c, t.c, sizeof t.c) && !memcmp(back.name, t.name, sizeof t.name) && back.used == 1,
                  "themes/%s.json: json -> parse is not the same (%u)", files[f], len);
            theme_expect(text, n, want, sizeof want);
            CHECK(len == strlen(want) && !memcmp(json, want, len), "themes/%s.json: the written file is not the page's layout:\n%s\n---\n%s", files[f], json, want);
            CHECK(!theme_json(&t, json, len), "themes/%s.json: written into a buffer one byte short", files[f]);
        }

        /* 37.b what is not a theme: out untouched */
        {
            static const char *const from[] = {"hds2202s-theme", "\"9\": \"#FF4D4D\",", "#2FBF4F", "#2FBF4F", "\"version\": 1", "\"colours\": {"};
            static const char *const to[] = {"other-theme", "", "#2FBF4", "#GGBF4F", "\"version\": 2", "\"colourz\": {"};
            unsigned n = theme_file_text("matrix", text, sizeof text);
            for (unsigned k = 0; k < sizeof from / sizeof from[0]; k++) {
                struct theme_own t;
                static char bad[1024];
                const char *at = strstr(text, from[k]);
                unsigned m;
                if (!at) {
                    CHECK(0, "37.b: '%s' is not in matrix.json", from[k]);
                    continue;
                }
                m = (unsigned)snprintf(bad, sizeof bad, "%.*s%s%s", (int)(at - text), text, to[k], at + strlen(from[k]));
                memset(&t, 0xAB, sizeof t);
                CHECK(!theme_parse(bad, m, &t) && ((uint8_t *)&t)[0] == 0xAB && ((uint8_t *)&t)[sizeof t - 1] == 0xAB, "37.b: loaded with '%s' -> '%s'", from[k], to[k]);
            }
            struct theme_own t;
            memset(&t, 0xAB, sizeof t);
            CHECK(!theme_parse("", 0, &t) && !theme_parse("{}", 2, &t) && !theme_parse(text, n / 2, &t) && ((uint8_t *)&t)[0] == 0xAB, "37.b: empty / half a file loaded");
            {                                            /* a colour key the scope does not know (a later page's): left alone, the theme loads */
                static char more[1100];
                struct theme_own a, b;
                const char *at = strstr(text, "\"15\": \"#9AFF9A\"");
                unsigned m = at ? (unsigned)snprintf(more, sizeof more, "%.*s\"15\": \"#9AFF9A\",\n    \"16\": \"#FFFFFF\"%s", (int)(at - text), text, at + 15) : 0;
                CHECK(m && theme_parse(text, n, &a) && theme_parse(more, m, &b) && !memcmp(a.c, b.c, sizeof a.c), "37.b: an extra colour key \"16\" made it no theme");
            }
        }

        /* 37.c a file from a PC editor: a UTF-8 BOM and CRLF line ends */
        {
            static char crlf[1200];
            struct theme_own a, b;
            unsigned n = theme_file_text("ice", text, sizeof text), m = 3;
            memcpy(crlf, "\xEF\xBB\xBF", 3);
            for (unsigned i = 0; i < n; i++) {
                if (text[i] == '\n')
                    crlf[m++] = '\r';
                crlf[m++] = text[i];
            }
            CHECK(theme_parse(text, n, &a) && theme_parse(crlf, m, &b) && !memcmp(&a, &b, sizeof a), "37.c: BOM and CRLF");
        }

        /* 37.d names: cut at 15; quotes, backslashes and letters outside ASCII */
        {
            static const struct { const char *json, *stored; } nm[] = {
                {"0123456789abcdefghijklmnopqrstuvwxyz0123", "0123456789abcde"},
                {"a\\\"b\\\\c", "a\"b\\c"},
                {"\xC3\x86" "ble", "??ble"},
                {"", ""},
            };
            unsigned n = theme_file_text("lava", text, sizeof text);
            for (unsigned k = 0; k < sizeof nm / sizeof nm[0]; k++) {
                static char named[1024];
                const char *at = strstr(text, "\"Lava\"");
                struct theme_own t, back;
                unsigned m = (unsigned)snprintf(named, sizeof named, "%.*s\"%s\"%s", (int)(at - text), text, nm[k].json, at + 6), len;
                (void)n;
                CHECK(theme_parse(named, m, &t) && !strcmp(t.name, nm[k].stored), "37.d: name '%s' stored as '%s'", nm[k].json, t.name);
                len = theme_json(&t, json, sizeof json);
                CHECK(len && theme_parse(json, len, &back) && !strcmp(back.name, t.name), "37.d: name '%s' does not come back from its file", t.name);
            }
        }
    }

    memset(theme_slot, 0, sizeof theme_slot);
    f_set_theme = 0;
}

/* ---- section 38: the meter screen while the scope is a USB drive; the 1 min trend ------------- */

static void f_settings_save(void) { n_settings_save++; update_at_save = n_update; log_at_save = S.log_open; }

static unsigned trend_empty(unsigned last)               /* columns without a reading among the `last` before the newest */
{
    unsigned n = 0;
    for (unsigned age = 1; age <= last; age++) {
        const struct mm_col *c = &MT.col[(MT.t_head + MM_COLS - age) % MM_COLS];
        n += c->lo > c->hi;
    }
    return n;
}

static void section38(void)
{
    uint8_t *mfb;
    printf("section 38\n");

    /* 38.1 the scope becomes a USB drive with the meter screen on (the user, 2026-12-04): the screen stays,
     * the reading and the statistics go on, the trend pauses and says why, the METER list works; nothing
     * of ours touches the drive's sector buffer, and Log to file writes nothing while the PC has the drive */
    meter_reset();
    settle("1.000", " V");
    for (int k = 0; k < 5; k++)
        feed("1.000", " V", 300);
    {
        static uint8_t keep[4096];
        unsigned n0 = (unsigned)MM.n, opens = n_log_open;
        f_usb_hid = 0;
        memcpy(keep, FW_MSC_BUF, sizeof keep);
        for (int k = 0; k < 6; k++)
            feed("2.000", " V", 300);
        mfb = meter_frame();
        CHECK(meter_on() && MM.n == n0 + 6 && (unsigned)atoi(stat(3)) == n0 + 6 && !strncmp(stat(2), "2.000", 5) && stock_left(mfb, 0) == 0 &&
              text_anywhere("Trend paused: USB drive") && !memcmp(keep, FW_MSC_BUF, sizeof keep) && msc_canaries_ok(),
              "USB drive: meter %d, n %u -> %u (shows '%s'), MAX '%s', %u stock pixels, buffer %s", meter_on(), n0, (unsigned)MM.n, stat(3), stat(2),
              stock_left(mfb, 0), memcmp(keep, FW_MSC_BUF, sizeof keep) ? "written" : "left alone");
        tap(12);
        CHECK(MM.menu.flags & MENU_OPEN, "USB drive: the arrows did not open the METER list");
        tap(8);
        tap(10);                                         /* Log to file on: nothing is written while the PC has the drive */
        feed("2.000", " V", 1000);
        feed("2.000", " V", 1000);
        CHECK(n_log_open == opens && !memcmp(keep, FW_MSC_BUF, sizeof keep), "USB drive: the log opened a file %u times", n_log_open - opens);
        tap(10);
        S.logging = 0;

        /* 38.2 back to HID: the statistics carry on, the trend starts again in the sector buffer */
        n0 = (unsigned)MM.n;
        f_usb_hid = 1;
        for (int k = 0; k < 3; k++)
            feed("3.000", " V", 300);
        mfb = meter_frame();
        CHECK(MM.n == n0 + 3 && !strncmp(stat(2), "3.000", 5) && mt_ok() && trend_empty(MM_COLS - 1) >= MM_COLS - 8 && !text_anywhere("Trend paused: USB drive") &&
              msc_canaries_ok(), "back to HID: n %u -> %u, trend %d, %u empty columns", n0, (unsigned)MM.n, mt_ok(), trend_empty(MM_COLS - 1));
    }

    /* 38.3 the trend span: 1 min, 4 min, 10 min, 1 h, 8 h; the bytes stored by earlier builds keep their meaning */
    {
        static const uint8_t byte[5] = {0x00, 0x10, 0x30, 0x20, 0x80};
        static const char *const want[5] = {"10 min", "4 min", "1 h", "8 h", "1 min"};
        static const char *const right[6] = {"10 min", "1 h", "8 h", "1 min", "4 min", "10 min"};
        meter_reset();
        for (unsigned k = 0; k < 5; k++) {
            f_set_meter = byte[k];
            CHECK(!strcmp(lv(&MM_MENU, MR_SPAN), want[k]), "settings byte %02X: span '%s', not '%s'", byte[k], lv(&MM_MENU, MR_SPAN), want[k]);
        }
        f_set_meter = 0;
        for (unsigned k = 1; k < 6; k++) {
            MM_MENU.change(MR_SPAN, 1);
            CHECK(!strcmp(lv(&MM_MENU, MR_SPAN), right[k]), "span right %u: '%s', not '%s'", k, lv(&MM_MENU, MR_SPAN), right[k]);
        }
        MM_MENU.change(MR_SPAN, -1);
        MM_MENU.change(MR_SPAN, -1);
        CHECK(!strcmp(lv(&MM_MENU, MR_SPAN), "1 min") && (f_set_meter & 3) == 0, "span left twice from 10 min: '%s', byte %02X", lv(&MM_MENU, MR_SPAN), f_set_meter);
        f_set_meter = 0x80 | 0x10;                       /* the log interval and the thermocouple are their own bits */
        CHECK(!strcmp(lv(&MM_MENU, MR_SPAN), "1 min"), "byte 90: span '%s'", lv(&MM_MENU, MR_SPAN));
    }

    /* 38.4 the 1 min trend: columns of 250 ms, readings about every 300 ms - while readings come, no column
     * is left empty (it holds the one before); hold is still a gap */
    meter_reset();
    f_set_meter = 0x80;
    settle("1.000", " V");
    for (int k = 0; k < 70; k++)
        feed(k & 1 ? "1.100" : "1.000", " V", 300);
    CHECK(mt_ok() && trend_empty(60) == 0, "1 min trend while readings come: %u of the last 60 columns empty", trend_empty(60));
    {                                                    /* hold pauses the trend (the user, 2026-12-04): it stands still, and goes on without a gap */
        uint8_t head = MT.t_head;
        dmm_hold = 1;
        for (int k = 0; k < 8; k++)
            feed("1.000", " V", 300);
        CHECK(MT.t_head == head, "1 min trend, hold: the trend moved %u columns", (unsigned)((MT.t_head + MM_COLS - head) % MM_COLS));
        dmm_hold = 0;
        for (int k = 0; k < 8; k++)
            feed("1.000", " V", 300);
        CHECK(trend_empty(12) == 0, "1 min trend after hold: %u of the last 12 columns empty (a gap)", trend_empty(12));
    }
    f_set_meter = 1;

    /* 38.7 the trend's scale beside it says its unit, with the prefix of the reading (the user, 2026-12-04): V, mV,
     * mA, kOhm (the Omega drawn as in the range bar), nF; a label that would not fit with its unit has none */
    {
        static const struct { int func, vsel, asel; const char *a, *b, *unit, *want_top, *want_bot; int ohm; } c[] = {
            {2, 1, 2, "1.000", "1.200", " V", "1.200V", "1.000V", 0},
            {2, 0, 2, "100.00", "120.00", " mV", "120.00mV", "100.00mV", 0},
            {7, 1, 1, "12.000", "14.000", " mA", "14.000mA", "12.000mA", 0},
            {5, 1, 2, "1.200", "1.500", " k" OHM, "1.500k", "1.200k", 1},
            {4, 1, 2, "22.00", "25.00", " nF", "25.00nF", "22.00nF", 0},
        };
        for (unsigned k = 0; k < sizeof c / sizeof c[0]; k++) {
            int ohm_top = 0, ohm_bot = 0;
            meter_reset();
            dmm_func = (uint8_t)c[k].func;
            dmm_vsel = (uint8_t)c[k].vsel;
            dmm_asel = (uint8_t)c[k].asel;
            settle(c[k].a, c[k].unit);
            for (int i = 0; i < 6; i++)
                feed(i & 1 ? c[k].b : c[k].a, c[k].unit, 2500);
            mfb = meter_frame();
            for (unsigned i = 0; i < MAXD && i < n_draws; i++) {
                ohm_top += drawn_y[i] == MM_TR_Y0 - 2 && !strcmp(drawn[i], OHM);
                ohm_bot += drawn_y[i] == MM_TR_Y1 - 13 && !strcmp(drawn[i], OHM);
            }
            CHECK(!strcmp(text_at(MM_ST_X0, MM_TR_Y0 - 2), c[k].want_top) && !strcmp(text_at(MM_ST_X0, MM_TR_Y1 - 13), c[k].want_bot) &&
                  ohm_top == c[k].ohm && ohm_bot == c[k].ohm && layout_faults("trend labels") == 0,
                  "38.7 %s: the trend's scale '%s' .. '%s' (wanted '%s' .. '%s'), Omega %d %d", c[k].unit, text_at(MM_ST_X0, MM_TR_Y1 - 13),
                  text_at(MM_ST_X0, MM_TR_Y0 - 2), c[k].want_bot, c[k].want_top, ohm_bot, ohm_top);
        }
    }

    /* 38.6 a trend block whose words are right and whose newest column is not (a stack overflow into it):
     * started again, nothing written outside it */
    meter_reset();
    settle("1.000", " V");
    feed("1.000", " V", 300);
    MT.t_head = 250;
    feed("1.000", " V", 300);
    feed("1.000", " V", 300);
    CHECK(mt_ok() && MT.t_head < MM_COLS && msc_canaries_ok() && msc_untouched_top() == FW_MSC_BUF_N - 4 - sizeof(struct mm_trend),
          "a trend block with head 250: ok %d, head %u, canaries %d, top %u", mt_ok(), MT.t_head, msc_canaries_ok(), msc_untouched_top());

    /* 38.5 `:DECode UPDATE` saves the settings first, as the power key does (the user, 2026-12-04: changes made
     * after the last power-off were lost at an update): before the update is armed, with the log closed */
    memset(&S, 0, sizeof S);
    decode_menu_enter(0);
    S.logging = 1;
    log_toggled();
    decode_task(2);
    n_settings_save = n_update = 0;
    update_at_save = log_at_save = 99;
    set("UPDATE");
    decode_task(2);
    CHECK(n_settings_save == 1 && update_at_save == 0 && log_at_save == 0 && n_update == 1, "UPDATE: %u saves (arms before it %u, log open %u), %u arms",
          n_settings_save, update_at_save, log_at_save, n_update);
    memset(&S, 0, sizeof S);
    decode_menu_enter(0);
    n_update = 0;
}

/* ---- section 39: own themes on the scope - the files 1:/THEMEn.TXT and the USB commands -------- */

static char theme_text_of[3][1024];                      /* matrix.json, lava.json renamed, ice.json without a name */

static void themes_reset(void)                           /* a start: RAM2 zeroed, the scope the command device, no theme files */
{
    memset(theme_slot, 0, sizeof theme_slot);
    theme_loaded = theme_save = theme_del = 0;
    memset(theme_file, 0, sizeof theme_file);
    memset(theme_file_w, 0, sizeof theme_file_w);
    n_theme_reads = n_theme_opens = theme_read_max = 0;
    theme_open = -1;
    f_usb_hid = 1;
    f_set_theme = 0;
}

static int pal_from_slot(unsigned k)                     /* the last 13 palette writes are own slot k's colours */
{
    if (n_pal < 13)
        return 0;
    for (unsigned i = 0; i < 13; i++)
        if (pal_log_reg[n_pal - 13 + i] != 0xC0 + i || pal_log_val[n_pal - 13 + i] != theme_slot[k].c[i])
            return 0;
    return 1;
}

static unsigned slots_used(void)                         /* bit s: slot s + 1 holds a theme */
{
    unsigned b = 0;
    for (unsigned k = 0; k < 8; k++)
        b |= (unsigned)theme_slot[k].used << k;
    return b;
}

static void section39(void)
{
    static char big[2100];
    printf("section 39\n");
    memset(&S, 0, sizeof S);
    decode_menu_enter(0);
    f_mode = 0;
    {
        char t[1024], *at;
        unsigned n = theme_file_text("matrix", theme_text_of[0], sizeof theme_text_of[0]);
        (void)n;
        theme_file_text("lava", t, sizeof t);
        at = strstr(t, "\"Lava\"");
        snprintf(theme_text_of[1], sizeof theme_text_of[1], "%.*s\"Night shift\"%s", (int)(at - t), t, at + 6);
        theme_file_text("ice", t, sizeof t);
        at = strstr(t, "\"Ice\"");
        snprintf(theme_text_of[2], sizeof theme_text_of[2], "%.*s\"\"%s", (int)(at - t), t, at + 5);
    }

    /* 39.1 at the start the eight files are read, one per main-loop pass; what parses is a slot, with its name
     * ("Own n" without one); a damaged file and a missing one are empty slots; nothing read twice */
    themes_reset();
    theme_file[0] = theme_text_of[0];
    theme_file[2] = theme_text_of[1];
    theme_file[7] = theme_text_of[2];
    {
        static char cut[1024];
        snprintf(cut, sizeof cut, "%.200s", theme_text_of[0]);   /* half a file */
        theme_file[1] = cut;
        for (unsigned pass = 1; pass <= 8; pass++) {
            decode_task(2);
            if (n_theme_reads != pass) {
                CHECK(0, "39.1 pass %u: %u theme files read", pass, n_theme_reads);
                break;
            }
        }
        for (int k = 0; k < 5; k++)
            decode_task(2);
        CHECK(n_theme_reads == 8 && slots_used() == (1u | 4u | 128u) && !strcmp(theme_slot[0].name, "Matrix") && !strcmp(theme_slot[2].name, "Night shift") &&
              !strcmp(theme_slot[7].name, "Own 8") && theme_read_max < 600, "39.1: %u reads, slots %02X, names '%s' '%s' '%s', asked for %u bytes", n_theme_reads,
              slots_used(), theme_slot[0].name, theme_slot[2].name, theme_slot[7].name, theme_read_max);
        CHECK(!strcmp(theme_name(theme_step(7, 1)), "Matrix") && theme_step(8, 1) == 10 && theme_step(10, 1) == 15 && theme_step(15, 1) == 0,
              "39.1: the Theme row steps 7 -> %u, 8 -> %u, 10 -> %u, 15 -> %u", theme_step(7, 1), theme_step(8, 1), theme_step(10, 1), theme_step(15, 1));
    }

    /* 39.2 a file bigger than the buffer: no read past it, the slot empty */
    themes_reset();
    memset(big, ' ', sizeof big - 1);
    memcpy(big, theme_text_of[0], strlen(theme_text_of[0]));       /* a whole theme, and then 1,700 blanks: the read buffer has the theme */
    theme_file[4] = big;
    for (int k = 0; k < 9; k++)
        decode_task(2);
    CHECK(theme_slot[4].used && theme_read_max < 600, "39.2: a theme with 1,700 blanks behind it: slot %u, asked for %u bytes", theme_slot[4].used, theme_read_max);
    themes_reset();
    {
        static char longer[2100];
        char *at = strstr(theme_text_of[0], "\"author\": \"\"");
        int head = (int)(at - theme_text_of[0]);
        memset(longer, 0, sizeof longer);
        snprintf(longer, sizeof longer, "%.*s\"author\": \"%0900d\"%s", head, theme_text_of[0], 0, at + 12);
        theme_file[4] = longer;                          /* its colours lie behind what the buffer holds */
        for (int k = 0; k < 9; k++)
            decode_task(2);
        CHECK(!theme_slot[4].used && theme_read_max < 600, "39.2: a 1,300-byte theme: slot %u (its colours are past the buffer)", theme_slot[4].used);
    }

    /* 39.3 the commands that make a theme over USB: PUT (4 colours at most, no blanks between), NAME; the
     * chosen own theme shows at once (the registers on the next pass) */
    themes_reset();
    for (int k = 0; k < 9; k++)
        decode_task(2);
    set("THE PUT 5 3 0B3B031AFF206E3E");
    CHECK(theme_slot[4].used && theme_slot[4].c[0] == 0x0B3B && theme_slot[4].c[3] == 0x6E3E && theme_slot[4].c[4] == 0x07E0 && !strcmp(theme_slot[4].name, "Own 5"),
          "39.3 PUT: used %u, c3 %04X, c6 %04X, c7 %04X (the stock base), name '%s'", theme_slot[4].used, theme_slot[4].c[0], theme_slot[4].c[3], theme_slot[4].c[4],
          theme_slot[4].name);
    set("THE PUT 5 7 1111222233334444");
    set("THE PUT 5 11 5555666677778888");
    set("THE PUT 5 15 9999");
    set("THE NAME 5 My theme");
    CHECK(theme_slot[4].c[4] == 0x1111 && theme_slot[4].c[11] == 0x8888 && theme_slot[4].c[12] == 0x9999 && !strcmp(theme_slot[4].name, "My theme"),
          "39.3: c7 %04X c14 %04X c15 %04X name '%s'", theme_slot[4].c[4], theme_slot[4].c[11], theme_slot[4].c[12], theme_slot[4].name);
    set("THE NAME 5 0123456789abcdefXYZ");
    CHECK(!strcmp(theme_slot[4].name, "0123456789abcde"), "39.3: a long name: '%s'", theme_slot[4].name);
    set("THE NAME 5 My theme");
    set("THE 12");
    counters_reset();
    decode_task(2);
    CHECK(theme_cur() == 12 && f_set_theme == (0x20 | 4) && n_pal == 13 && pal_from_slot(4), "39.3: THE 12: theme %u, byte %02X, %u palette writes", theme_cur(), f_set_theme,
          n_pal);
    set("THE PUT 5 3 ABCD");                             /* live: the next pass shows it */
    counters_reset();
    decode_task(2);
    CHECK(n_pal == 13 && pal_log_val[n_pal - 13] == 0xABCD, "39.3: PUT on the chosen theme is not shown: %u writes", n_pal);

    /* 39.4 what is malformed changes nothing */
    {
        static const char *const bad[] = {"THE PUT 0 3 0B3B", "THE PUT 9 3 0B3B", "THE PUT 5 2 0B3B", "THE PUT 5 16 0B3B", "THE PUT 5 3 0B3",
                                          "THE PUT 5 3 0B3B0", "THE PUT 5 14 0B3B031AFF20", "THE PUT 5 3", "THE PUT 5 3 0B3B031AFF206E3E1234", "THE PUT 5 3 GB3B",
                                          "THE PUT 5 3 0B3B 031A", "THE NAME 5", "THE NAME 5 ", "THE NAME 9 x", "THE NAME 0 x", "THE SAVE 9", "THE SAVE 0", "THE SAVE",
                                          "THE DEL 0", "THE DEL 9", "THE DEL 5 x", "THE 16", "THE 99", "THE X 5"};
        struct theme_own keep[8];
        uint8_t byte = f_set_theme;
        memcpy(keep, theme_slot, sizeof keep);
        for (unsigned k = 0; k < sizeof bad / sizeof bad[0]; k++) {
            set(bad[k]);
            CHECK(!memcmp(keep, theme_slot, sizeof keep) && f_set_theme == byte && !theme_save && !theme_del, "39.4 '%s' changed something", bad[k]);
        }
        CHECK(strlen(":DEC THE PUT 8 12 0B3B031AFF206E3E") <= 35 && strlen(":DEC THE NAME 8 0123456789abcde") <= 35,
              "39.4: the longest commands are longer than the firmware takes");
    }

    /* 39.5 SAVE writes the slot as the page's file (the log is closed first); DEL writes an empty file and empties the slot */
    S.logging = 1;
    log_toggled();
    decode_task(2);
    CHECK(log_ready(LOG_DECODE) && S.log_open == LOG_DECODE, "39.5: the log file did not open");   /* (open, as after a logged packet: */
    log_done(0);                                                                                      /* the row's step ends with log_done) */
    {
        unsigned closes = n_log_close;
        char want[1024];
        set("THE SAVE 5");
        decode_task(2);
        theme_json(&theme_slot[4], want, sizeof want);
        CHECK(n_theme_opens == 1 && theme_file[4] && !strcmp(theme_file[4], want) && n_log_close > closes && !theme_save, "39.5 SAVE: %u opens, file %s, log closed %u",
              n_theme_opens, theme_file[4] && !strcmp(theme_file[4], want) ? "as theme_json" : "other", n_log_close - closes);
        S.logging = 0;
        log_toggled();
        theme_file[2] = theme_text_of[1];
        theme_slot[2].used = 1;
        set("THE DEL 3");
        CHECK(!theme_slot[2].used, "39.5 DEL: the slot is still used");
        decode_task(2);
        CHECK(n_theme_opens == 2 && theme_file[2] && !theme_file[2][0] && !theme_del, "39.5 DEL: %u opens, file '%.20s'", n_theme_opens, theme_file[2] ? theme_file[2] : "(none)");
    }

    /* 39.6 as a USB drive nothing is read or written (a SAVE waits); back, the files are read again - one deleted on
     * the PC meanwhile: an empty slot, and the chosen theme there shows the stock colours, its row "Own n" */
    {
        unsigned reads = n_theme_reads, opens = n_theme_opens;
        f_usb_hid = 0;
        set("THE SAVE 5");
        for (int k = 0; k < 10; k++)
            decode_task(2);
        CHECK(n_theme_reads == reads && n_theme_opens == opens && theme_save, "39.6: as a drive %u reads, %u writes", n_theme_reads - reads, n_theme_opens - opens);
        theme_file[4] = 0;                               /* deleted on the PC (the SAVE that waits writes it again) */
        theme_file[0] = 0;
        own_slot(0, "Gone", 0x1000);                     /* (slot 1 as read before the drive) */
        f_set_theme = 0x20 | 0;                          /* own slot 1 chosen */
        f_usb_hid = 1;
        for (int k = 0; k < 12; k++)
            decode_task(2);
        CHECK(n_theme_reads == reads + 8 && n_theme_opens == opens + 1 && !theme_slot[0].used && theme_slot[4].used && !strcmp(theme_name(8), "Own 1"),
              "39.6: back: %u reads, %u writes, slot 1 %u, slot 5 %u, name '%s'", n_theme_reads - reads, n_theme_opens - opens, theme_slot[0].used, theme_slot[4].used,
              theme_name(8));
        counters_reset();
        decode_task(2);
        CHECK(n_pal == 13 && pal_is(PALETTE[0]), "39.6: an empty chosen slot: %u writes, not the stock colours", n_pal);
    }

    /* 39.7 `:DEC? T`: the slots for the PC */
    themes_reset();
    own_slot(1, "Two", 0x2000);
    f_set_theme = 0x20 | 1;
    mq_arg("T");
    CHECK(!strcmp(reply, "# themes cur=9\n# own 1 used=0\n# own 2 used=1 c=2000,2001,2002,2003,2004,2005,2006,2007,2008,2009,200A,200B,200C name=Two\n"
                         "# own 3 used=0\n# own 4 used=0\n# own 5 used=0\n# own 6 used=0\n# own 7 used=0\n# own 8 used=0\n# end\n"),
          "39.7 :DEC? T:\n%s", reply);

    /* 39.9 a PUT before the files have been read: the slot is not undone by its file being read later; NAME
     * turns what is not ASCII into '?' */
    themes_reset();
    theme_file[0] = theme_text_of[0];
    set("THE PUT 1 3 1234");
    for (int k = 0; k < 9; k++)
        decode_task(2);
    CHECK(theme_slot[0].used && theme_slot[0].c[0] == 0x1234 && !strcmp(theme_slot[0].name, "Own 1"), "39.9: PUT before the read: used %u, c3 %04X, name '%s'",
          theme_slot[0].used, theme_slot[0].c[0], theme_slot[0].name);
    set("THE NAME 1 A\xC3\x86");
    CHECK(!strcmp(theme_slot[0].name, "A??"), "39.9: a name outside ASCII: '%s'", theme_slot[0].name);

    /* 39.10 the log is open when a file is read: it is closed first (the read uses the firmware's one FIL) */
    themes_reset();
    theme_file[0] = theme_text_of[0];
    for (int k = 0; k < 9; k++)
        decode_task(2);
    S.logging = 1;
    log_toggled();
    CHECK(log_ready(LOG_DECODE), "39.10: the log file did not open");
    log_done(0);
    {
        unsigned closes = n_log_close, reads = n_theme_reads;
        theme_loaded = 0;                                /* (as after the drive) */
        decode_task(2);
        CHECK(n_theme_reads == reads + 1 && n_log_close == closes + 1 && !S.log_open, "39.10: a read with the log open: %u reads, %u closes, log %u",
              n_theme_reads - reads, n_log_close - closes, S.log_open);
    }
    S.logging = 0;
    log_toggled();

    /* 39.8 safe mode: no file is touched, no theme command acts */
    themes_reset();
    theme_file[0] = theme_text_of[0];
    enter_safe();
    for (int k = 0; k < 10; k++)
        decode_task(2);
    set("THE PUT 1 3 0B3B");
    set("THE 8");
    CHECK(!n_theme_reads && !n_theme_opens && !slots_used() && f_set_theme == 0, "39.8 safe mode: %u reads, %u writes, slots %02X, byte %02X", n_theme_reads, n_theme_opens,
          slots_used(), f_set_theme);
    memset(&S, 0, sizeof S);
    decode_menu_enter(0);
    themes_reset();
}


/* ---- section 40: the multimeter's sensors (fw/sensor.c; analysis/meter_sensors_design.md, plan
 * analysis/meter_sensors_plan.md) ------------------------------------------------------------------- */

/* (40.4) a one-row list whose value has a degree ring */
static const char *t40_label(unsigned r)
{
    (void)r;
    return "Cold junction";
}
static int t40_value(unsigned r, char *out)
{
    (void)r;
    strcpy(out, "25 \1C");
    return MV_TEXT;
}
static void t40_change(unsigned r, int d)
{
    (void)r;
    (void)d;
}
static const menu_def_t T40_DEF = {"METER", 1, t40_label, t40_value, t40_change};

/* (40.5 ..) the big digits as text: each glyph g has one pixel, in its row g (big_glyphs), so the row of the ink
 * in each column says which glyph is there */
static uint8_t big_keep[sizeof dmm_digits];

static void big_glyphs(void)
{
    memcpy(big_keep, dmm_digits, sizeof dmm_digits);
    memset(dmm_digits, 0, sizeof dmm_digits);
    for (unsigned g = 0; g < 16; g++)
        dmm_digits[350 * g + 5 * g] = 0x80;
}

static const char *big_text(const uint8_t *fb, int *colour)
{
    static char t[16];
    static const char set[17] = "-./0123456789 LO";
    unsigned n = 0;
    for (int x = MM_RD_X0; x < MM_RD_XR && n < 15; x++)
        for (int g = 0; g < 16; g++) {
            int c = fb_pixel(fb, x, MM_RD_Y + g);
            if (c == MM_C_TEXT || c == MM_C_WARN || c == MM_C_ALERT) {
                t[n++] = set[g];
                if (colour)
                    *colour = c;
                break;
            }
        }
    t[n] = 0;
    return t;
}

static const char *tc_text_in(unsigned type, int32_t uv, int cj, unsigned tunit)   /* the temperature as the screen should show it, from sensor.c */
{
    static char t[4][16];
    static unsigned k;
    int32_t mc = 0;
    int q;
    k = (k + 1) % 4;
    if (!sen_tc_temp(type, uv, cj, &mc))
        return "OL";
    mc = sen_temp_out(mc, tunit);
    q = mc >= 0 ? (mc + 50) / 100 : -((50 - mc) / 100);  /* tenths, halves away from 0 */
    snprintf(t[k], sizeof t[k], "%s%d.%d", q < 0 ? "-" : "", abs(q) / 10, abs(q) % 10);
    return t[k];
}

static const char *tc_text(unsigned type, int32_t uv, int cj)
{
    return tc_text_in(type, uv, cj, TU_C);
}

static void sensor_to(const char *w)                     /* the sensor as a command sets it, from the defaults */
{
    sen_defaults(&sen);
    if (*w)
        sen_command(w);
    sen_dirty = 0;
    sen_loaded = 1;
}

static void section40(void)
{
    printf("section 40\n");
    uint8_t *mfb;

    /* 40.1a NIST ITS-90 table points [C, uV]: the temperature from the measured EMF over a cold junction at 25 C
     * (the meter measures E(t) - E(25 C)); within 0.2 C. Just inside each top: the cold junction's EMF comes from the
     * table and may be a uV or two high, so a reading at the very top can be outside */
    {
        static const struct { unsigned type; int c; int32_t uv; } p[] = {
            {TC_K, 25, 1000}, {TC_K, 100, 4096}, {TC_K, -100, -3554}, {TC_K, 500, 20644}, {TC_K, 1000, 41276},
            {TC_J, 25, 1277}, {TC_J, 100, 5269}, {TC_J, -100, -4633}, {TC_J, 500, 27393}, {TC_J, 1000, 57953},
            {TC_T, 25, 992},  {TC_T, 100, 4279}, {TC_T, -100, -3379}, {TC_T, 390, 20255},
            {TC_E, 25, 1495}, {TC_E, 100, 6319}, {TC_E, -100, -5237}, {TC_E, 500, 37005}, {TC_E, 990, 75621},
            {TC_N, 25, 659},  {TC_N, 100, 2774}, {TC_N, -100, -2407}, {TC_N, 500, 16748}, {TC_N, 1000, 36256},
        };
        static const int32_t e25[TC_TYPES] = {1000, 1277, 992, 1495, 659};   /* E(25 C) of K J T E N */
        for (unsigned i = 0; i < sizeof p / sizeof p[0]; i++) {
            int32_t mc = INT32_MIN;
            int ok = sen_tc_temp(p[i].type, p[i].uv - e25[p[i].type], 25, &mc);
            CHECK(ok && mc >= p[i].c * 1000 - 200 && mc <= p[i].c * 1000 + 200, "40.1a type %u at %d C (%d uV over 25 C): %d m C, ok %d", p[i].type,
                  p[i].c, (int)(p[i].uv - e25[p[i].type]), (int)mc, ok);
        }
    }

    /* 40.1b the cold junction: K, 4.136 mV with it at 25 C is 125.3 C (the mockup); at 0 C the table's own 100.96 C */
    {
        int32_t mc = 0;
        CHECK(sen_tc_temp(TC_K, 4136, 25, &mc) && mc >= 125100 && mc <= 125500, "40.1b K 4136 uV, cold junction 25 C: %d m C", (int)mc);
        CHECK(sen_tc_temp(TC_K, 4136, 0, &mc) && mc >= 100760 && mc <= 101160, "40.1b K 4136 uV, cold junction 0 C: %d m C", (int)mc);
        CHECK(sen_tc_temp(TC_K, 0, 37, &mc) && mc >= 36800 && mc <= 37200, "40.1b no voltage is the cold junction's temperature: %d m C", (int)mc);
    }

    /* 40.1c outside the table: no temperature (K -200 .. 1350 C, T up to 400 C) */
    {
        int32_t mc = 0;
        CHECK(!sen_tc_temp(TC_K, 60000, 25, &mc) && !sen_tc_temp(TC_K, -7000, 25, &mc) && !sen_tc_temp(TC_T, 25000, 25, &mc) &&
              !sen_tc_temp(TC_K, 54138 - 1000 + 1, 25, &mc) && !sen_tc_temp(5, 1000, 25, &mc), "40.1c a voltage outside the table, or no type, gave a temperature");
        CHECK(sen_tc_temp(TC_K, 54104 - 1000, 25, &mc) && mc >= 1348800 && mc <= 1349200, "40.1c K just under its top, 1349 C: %d m C", (int)mc);
    }

    /* 40.1d the units: K = C + 273.15, F = C x 9 / 5 + 32, to the nearest m degree */
    CHECK(sen_temp_out(100000, TU_C) == 100000 && sen_temp_out(100000, TU_F) == 212000 && sen_temp_out(100000, TU_K) == 373150 &&
          sen_temp_out(-12345, TU_F) == 9779 && sen_temp_out(-12345, TU_K) == 260805 && sen_temp_out(-40000, TU_F) == -40000 &&
          sen_temp_out(-200000, TU_F) == -328000 && sen_temp_out(1, TU_F) == 32002 && sen_temp_out(-1, TU_F) == 31998,
          "40.1d units: %d %d %d %d %d", (int)sen_temp_out(100000, TU_F), (int)sen_temp_out(100000, TU_K), (int)sen_temp_out(-12345, TU_F),
          (int)sen_temp_out(-12345, TU_K), (int)sen_temp_out(1, TU_F));

    /* 40.1e K never falls as the voltage rises (every 7 uV from -5 mV to 54 mV, cold junction 25 C) */
    {
        int32_t prev = INT32_MIN, mc;
        unsigned bad = 0, n = 0;
        for (int32_t uv = -5000; uv <= 54000; uv += 7)
            if (sen_tc_temp(TC_K, uv, 25, &mc)) {
                bad += mc < prev;
                prev = mc;
                n++;
            }
        CHECK(!bad && n > 8000, "40.1e K: %u steps down in %u temperatures", bad, n);
    }
    /* 40.2a the file of the defaults; and text -> parse gives the same settings back, for every value */
    {
        static char t[512];
        struct sen_set a, b;
        static const uint32_t uva[3] = {100, 66700, 10000000};
        static const uint8_t cj[2] = {0, 50};
        unsigned n, bad = 0, runs = 0;
        sen_defaults(&a);
        n = sen_text(&a, t, sizeof t);
        CHECK(n == strlen(t) && !strcmp(t, "# OpenHDS meter settings\r\nsensor=off\r\ntc=K\r\ncj=25\r\nunit=C\r\nmva=10.000\r\nrtd=100\r\nref=600\r\nma0=4.000\r\nma100=20.000\r\nm=1\r\nb=0\r\nsunit=\r\nalarm=off\r\nhi=0\r\nlo=0\r\nscope=off\r\nhv=off\r\nhvdc=60\r\nhvac=30\r\n"), "40.2a the defaults' file (%u): '%s'", n, t);   /* (hv: off in sections 1 .. 43) */
        for (unsigned k = 0; k < SEN_KINDS; k++)
            for (unsigned ty = 0; ty < TC_TYPES; ty++)
                for (unsigned u = 0; u < 3; u++)
                    for (unsigned c = 0; c < 2; c++)
                        for (unsigned f = 0; f < 3; f++, runs++) {
                            a.kind = (uint8_t)k;
                            a.tc = (uint8_t)ty;
                            a.tunit = (uint8_t)u;
                            a.cj = cj[c];
                            a.uva = uva[f];
                            n = sen_text(&a, t, sizeof t);
                            memset(&b, 0x55, sizeof b);
                            if (!sen_parse(t, n, &b) || b.kind != a.kind || b.tc != a.tc || b.tunit != a.tunit || b.cj != a.cj || b.uva != a.uva)
                                bad++;
                        }
        CHECK(!bad && runs == 630, "40.2a %u of %u settings did not come back from their file", bad, runs);
    }

    /* 40.2b a file edited by hand: upper case, blanks around '=', CR LF or LF, a comment, an unknown key, a bad value
     * (that one keeps its default and the parse says so); an empty file is the defaults */
    {
        static const char e[] = "# mine\nSENSOR = TC\nTC=j\r\ncj=99\nfoo=1\n  unit=f  \nmva= 66.7";
        struct sen_set b;
        int ok = sen_parse(e, sizeof e - 1, &b);
        CHECK(!ok && b.kind == SEN_TC && b.tc == TC_J && b.cj == 25 && b.tunit == TU_F && b.uva == 66700, "40.2b the hand edit: ok %d, %u %u %u %u %u", ok, b.kind, b.tc,
              b.cj, b.tunit, (unsigned)b.uva);
        ok = sen_parse("", 0, &b);
        CHECK(ok && b.kind == SEN_OFF && b.tc == TC_K && b.cj == 25 && b.tunit == TU_C && b.uva == 10000, "40.2b an empty file: ok %d", ok);
        ok = sen_parse("sensor=clamp\nmva=0.05\n", 22, &b);
        CHECK(!ok && b.kind == SEN_CLAMP && b.uva == 10000, "40.2b a factor below 0.1 mV/A: ok %d, %u", ok, (unsigned)b.uva);
        ok = sen_parse("sensor=clamp", 6, &b);              /* (only n bytes count: "sensor" is no setting, and a file with */
        CHECK(!ok && b.kind == SEN_OFF, "40.2b only the length given is read: kind %u", b.kind);   /* none is bad: 40.12d) */
    }

    /* 40.2c the factor as the list and the screen write it (mV/A, no trailing zeros), and the words for `:DEC? S` */
    {
        static const struct { uint32_t uva; const char *s; } f[] = {{10000, "10"}, {100, "0.1"}, {66700, "66.7"}, {1000000, "1000"}, {1500, "1.5"},
                                                                    {1234, "1.234"}, {10000000, "10000"}, {1000, "1"}};
        char t[160];
        struct sen_set keep = sen;
        for (unsigned i = 0; i < sizeof f / sizeof f[0]; i++) {
            *sen_factor_text(t, f[i].uva) = 0;
            CHECK(!strcmp(t, f[i].s), "40.2c the factor %u uV/A: '%s', wanted '%s'", (unsigned)f[i].uva, t, f[i].s);
        }
        sen_defaults(&sen);
        sen.kind = SEN_TC;
        *sen_words(t) = 0;
        CHECK(!strcmp(t, "kind=tc type=K cj=25 tunit=C mva=10.000 rtd=100 ref=600 ma0=4.000 ma100=20.000 m=1 b=0 sunit=- alarm=off hi=0 lo=0 scope=off hv=off hvdc=60 hvac=30"), "40.2c the words: '%s'", t);
        sen.kind = SEN_CLAMP;
        sen.uva = 66700;
        sen.tc = TC_N;
        sen.tunit = TU_K;
        sen.cj = 0;
        *sen_words(t) = 0;
        CHECK(!strcmp(t, "kind=clamp type=N cj=0 tunit=K mva=66.700 rtd=100 ref=600 ma0=4.000 ma100=20.000 m=1 b=0 sunit=- alarm=off hi=0 lo=0 scope=off hv=off hvdc=60 hvac=30"), "40.2c the words: '%s'", t);
        sen = keep;
    }

    /* 40.3a the USB commands (the text after `:DEC SEN `): each form sets its setting, the statistics start again
     * (sen_gen) and the file is written on the next pass (sen_dirty 2); a command that changes nothing is taken
     * and does nothing */
    {
        static const struct { uint8_t pre; const char *w; uint8_t kind, tc, cj, tunit; uint32_t uva; } c[] = {
            {SEN_TC, "OFF", SEN_OFF, TC_K, 25, TU_C, 10000},   {SEN_OFF, "TC", SEN_TC, TC_K, 25, TU_C, 10000},
            {SEN_OFF, "CLAMP", SEN_CLAMP, TC_K, 25, TU_C, 10000}, {SEN_OFF, "TYPE N", SEN_OFF, TC_N, 25, TU_C, 10000},
            {SEN_OFF, "CJ 0", SEN_OFF, TC_K, 0, TU_C, 10000},   {SEN_OFF, "CJ 50", SEN_OFF, TC_K, 50, TU_C, 10000},
            {SEN_OFF, "UNIT K", SEN_OFF, TC_K, 25, TU_K, 10000}, {SEN_OFF, "MVA 0.1", SEN_OFF, TC_K, 25, TU_C, 100},
            {SEN_OFF, "MVA 66.7", SEN_OFF, TC_K, 25, TU_C, 66700}, {SEN_OFF, "MVA 10000", SEN_OFF, TC_K, 25, TU_C, 10000000},
            {SEN_OFF, "unit f", SEN_OFF, TC_K, 25, TU_F, 10000}, {SEN_OFF, "clamp", SEN_CLAMP, TC_K, 25, TU_C, 10000},
            {SEN_OFF, "Type j", SEN_OFF, TC_J, 25, TU_C, 10000}, {SEN_OFF, "MVA 1.5", SEN_OFF, TC_K, 25, TU_C, 1500},
            {SEN_OFF, "CJ  7", SEN_OFF, TC_K, 7, TU_C, 10000},   {SEN_OFF, "MVA 00.125", SEN_OFF, TC_K, 25, TU_C, 125},
        };
        for (unsigned i = 0; i < sizeof c / sizeof c[0]; i++) {
            int r;
            sen_defaults(&sen);
            sen.kind = c[i].pre;
            sen_gen = 7;
            sen_dirty = 0;
            r = sen_command(c[i].w);
            CHECK(r == 1 && sen.kind == c[i].kind && sen.tc == c[i].tc && sen.cj == c[i].cj && sen.tunit == c[i].tunit && sen.uva == c[i].uva && sen_gen == 8 &&
                  sen_dirty == 2, "40.3a '%s': %d, %u %u %u %u %u, gen %u dirty %u", c[i].w, r, sen.kind, sen.tc, sen.cj, sen.tunit, (unsigned)sen.uva, sen_gen, sen_dirty);
        }
        sen_defaults(&sen);
        sen.kind = SEN_TC;
        sen_gen = 7;
        sen_dirty = 0;
        CHECK(sen_command("TC") == 1 && sen_command("CJ 25") == 1 && sen_gen == 7 && !sen_dirty, "40.3a a command that changes nothing: gen %u dirty %u", sen_gen, sen_dirty);
    }

    /* 40.3b near misses change nothing */
    {
        static const char *const w[] = {"CJ 51", "CJ -1", "CJ", "CJ 5x", "CJ 25 ", "CJ 100", "TYPE X", "TYPE KK", "TYPE", "TYPE ", "UNIT R", "UNIT CC", "MVA 0.09",
                                        "MVA 10000.001", "MVA 1.2345", "MVA", "MVA 1e3", "MVA .5", "MVA 5.", "MVA -1", "MVA 123456", "TC 1", "CLAMPS", "T", "",
                                        "OFFX", "OFF 1", " TC", "TCX", "CJ25", "UNITC", "SEN TC"};
        for (unsigned i = 0; i < sizeof w / sizeof w[0]; i++) {
            int r;
            sen_defaults(&sen);
            sen_gen = 7;
            sen_dirty = 0;
            r = sen_command(w[i]);
            CHECK(r == 0 && sen.kind == SEN_OFF && sen.tc == TC_K && sen.cj == 25 && sen.tunit == TU_C && sen.uva == 10000 && sen_gen == 7 && !sen_dirty,
                  "40.3b '%s' was taken: %d, %u %u %u %u %u, gen %u dirty %u", w[i], r, sen.kind, sen.tc, sen.cj, sen.tunit, (unsigned)sen.uva, sen_gen, sen_dirty);
        }
    }

    /* 40.3c the settings in RAM2 are zero after a start: the first use makes them the defaults (cold junction 25 C,
     * 10 mV/A), so a command before the file is read does not start from 0 C */
    memset(&sen, 0, sizeof sen);
    sen_gen = sen_dirty = sen_loaded = 0;
    CHECK(sen_command("TC") == 1 && sen.kind == SEN_TC && sen.cj == 25 && sen.uva == 10000 && sen_loaded, "40.3c a command at the start: %u %u %u, loaded %u", sen.kind, sen.cj,
          (unsigned)sen.uva, sen_loaded);
    sen_defaults(&sen);
    sen_gen = sen_dirty = sen_loaded = 0;
    /* 40.4 the degree ring: '\1' in a list value is a small ring in the text's colour, 4 x 4 pixels in font 0 with a
     * pixel's gap on each side; the value stays right-aligned (its "C" ends where a value always ends) */
    {
        uint8_t *fb = fbmem + 64;
        menu_state_t st = {MENU_OPEN, 0, 0};
        int xa = -1, xc = -1, ring = 0, other = 0, y = Y_ROWS + 2;
        unsigned keep = n_draws;
        memset(fb, 0, 38400);
        n_draws = 0;
        menu_draw(&st, &T40_DEF, fb);
        for (unsigned i = 0; i < n_draws && i < MAXD; i++) {
            if (!strcmp(drawn[i], "25 "))
                xa = drawn_x[i];
            if (!strcmp(drawn[i], "C") && drawn_y[i] == y)
                xc = drawn_x[i];
        }
        CHECK(xa >= 0 && xc >= 0 && xc + (int)f_text_width("C", 0) == X1 - PAD && xc - xa == (int)f_text_width("25 ", 0) + 6,
              "40.4 the value with a ring: '25 ' at %d, 'C' at %d", xa, xc);
        for (int yy = y; yy < y + 12 && xa >= 0 && xc >= 0; yy++)
            for (int xx = xa + (int)f_text_width("25 ", 0); xx < xc; xx++) {
                int c = fb_pixel(fb, xx, yy);
                ring += c == C_MARK;
                other += c != C_MARK && c != C_SEL;
            }
        CHECK(ring == 8 && !other && fb_pixel(fb, xc - 5, y + 3) == C_MARK && fb_pixel(fb, xc - 6, y + 3) != C_MARK && fb_pixel(fb, xc - 5, y + 2) != C_MARK,
              "40.4 the ring: %d pixels, %d others", ring, other);
        CHECK(text_w("\1C", 4) == 11 + f_text_width("C", 4) && text_w("25 \1C", 0) == f_text_width("25 ", 0) + 6 + f_text_width("C", 0) &&
              text_w("abc", 1) == f_text_width("abc", 1) && text_w("\1", 3) == 7, "40.4 the widths with rings: %u %u", text_w("\1C", 4), text_w("25 \1C", 0));
        n_draws = keep;
    }
    /* 40.5a thermocouple K, cold junction 25 C, in DC mV: the numbers are temperatures (the mockup's 125.3 C) */
    big_glyphs();
    {
        char out[40];
        meter_reset();
        sensor_to("TC");
        dmm_vsel = 0;
        dmm_range = 0;
        settle("4.136", " mV");
        for (int i = 0; i < 4; i++)
            feed("4.136", " mV", 300);
        mfb = meter_frame();
        meter_reply(MQ_SU, out);
        CHECK(!strcmp(big_text(mfb, 0), tc_text(TC_K, 4136, 25)) && !strcmp(stat(0), tc_text(TC_K, 4136, 25)) && !strcmp(stat(1), tc_text(TC_K, 4136, 25)) &&
              !strcmp(tc_text(TC_K, 4136, 25), "125.3") && MM.n == 4 && MM.base == MM_T && !strcmp(out, "su=C"),
              "40.5a TC K: big '%s', AVG '%s' (wanted '%s'), n %u, base %u, %s", big_text(mfb, 0), stat(1), tc_text(TC_K, 4136, 25), MM.n, MM.base, out);
        meter_reply(MQ_VAL, out);
        CHECK(!strcmp(out, "val=4.136"), "40.5a `:DEC? M` keeps the meter's own reading: %s", out);
    }

    /* 40.5b the clamp / shunt: A from 1 A up, else mA, four significant digits */
    {
        static const struct { uint8_t func, vsel; const char *cmd, *v, *u, *want; int8_t pfx; } c[] = {
            {1, 0, "CLAMP", "124.7", " mV", "12.47", 0},     {1, 0, "CLAMP", "0.5", " mV", "50.00", -3},
            {2, 0, "MVA 66.7", "100.0", " mV", "1.499", 0},  {2, 1, "MVA 100", "1.234", " V", "12.34", 0},
            {2, 0, "MVA 1000", "-5.00", " mV", "-5.000", -3}, {2, 1, "MVA 0.1", "1.234", " V", "12340", 0},
        };
        for (unsigned i = 0; i < sizeof c / sizeof c[0]; i++) {
            meter_reset();
            sensor_to("CLAMP");
            sen_command(c[i].cmd);
            dmm_func = c[i].func;
            dmm_vsel = c[i].vsel;
            settle(c[i].v, c[i].u);
            feed(c[i].v, c[i].u, 300);
            mfb = meter_frame();
            CHECK(!strcmp(big_text(mfb, 0), c[i].want) && !strcmp(stat(1), c[i].want) && MM.base == MM_A && MM.pfx == c[i].pfx && MM.n == 1,
                  "40.5b %s, %s%s: big '%s', AVG '%s', base %u pfx %d n %u", c[i].cmd, c[i].v, c[i].u, big_text(mfb, 0), stat(1), MM.base, MM.pfx, MM.n);
        }
    }

    /* 40.5c a change of the sensor's settings starts the numbers again (and the trend); a command that changes
     * nothing does not */
    {
        meter_reset();
        sensor_to("TC");
        dmm_vsel = 0;
        settle("4.136", " mV");
        for (int i = 0; i < 3; i++)
            feed("4.136", " mV", 300);
        CHECK(MM.n == 3, "40.5c three readings: n %u", MM.n);
        sen_command("CJ 25");
        feed("4.136", " mV", 300);
        CHECK(MM.n == 4, "40.5c the same cold junction again: n %u", MM.n);
        sen_command("CJ 20");
        feed("4.136", " mV", 300);
        CHECK(MM.n == 0 && (!mt_ok() || MT.col[MT.t_head].lo > MT.col[MT.t_head].hi), "40.5c another cold junction: n %u", MM.n);
        settle("4.136", " mV");
        feed("4.136", " mV", 300);
        mfb = meter_frame();
        CHECK(MM.n == 2 && !strcmp(stat(1), tc_text(TC_K, 4136, 20)), "40.5c ... at 20 C (the first reading after the change was one of the two left out): n %u, AVG '%s'",
              MM.n, stat(1));
        sen_command("TYPE J");                           /* (the sensor's settings matter only while it applies) */
        dmm_func = 5;
        settle("1.234", " k\xCE\xA9");
        feed("1.234", " k\xCE\xA9", 300);
        sen_command("TYPE K");
        feed("1.234", " k\xCE\xA9", 300);
        CHECK(MM.n == 2 && MM.base == MM_OHM, "40.5c a thermocouple setting does not restart the numbers in Ohm: n %u", MM.n);
        dmm_func = 2;
    }

    /* 40.5d an overload, and a voltage outside the thermocouple's table: "OL" in the warning colour, the bar in the
     * alert colour, nothing counted */
    {
        int col = 0;
        meter_reset();
        sensor_to("TC");
        dmm_vsel = 0;
        settle("4.136", " mV");
        feed("4.136", " mV", 300);
        feed("OL", "", 300);
        mfb = meter_frame();
        CHECK(!strcmp(big_text(mfb, &col), "OL") && col == MM_C_WARN && MM.n == 1 && fb_pixel(mfb, MM_BAR_X + 1, MM_BAR_Y + 1) == MM_C_ALERT,
              "40.5d an overload: '%s' colour %d, n %u", big_text(mfb, 0), col, MM.n);
        feed("60.000", " mV", 300);
        mfb = meter_frame();
        CHECK(!strcmp(big_text(mfb, &col), "OL") && col == MM_C_WARN && MM.n == 1 && fb_pixel(mfb, MM_BAR_X + 1, MM_BAR_Y + 1) == MM_C_ALERT,
              "40.5d outside the table: '%s' colour %d, n %u", big_text(mfb, 0), col, MM.n);
    }

    /* 40.6a the thermocouple on, the meter in Ohm: the reading and its numbers as without a sensor */
    {
        meter_reset();
        sensor_to("TC");
        dmm_func = 5;
        settle("1.234", " k\xCE\xA9");
        feed("1.234", " k\xCE\xA9", 300);
        mfb = meter_frame();
        CHECK(!strcmp(big_text(mfb, 0), "1.234") && !strcmp(stat(1), "1.234") && MM.base == MM_OHM && MM.n == 1, "40.6a Ohm with a thermocouple: '%s' '%s' base %u",
              big_text(mfb, 0), stat(1), MM.base);
        dmm_func = 2;
    }

    /* 40.6c hold: the temperature on screen stays, the numbers pause */
    {
        meter_reset();
        sensor_to("TC");
        dmm_vsel = 0;
        settle("4.136", " mV");
        for (int i = 0; i < 3; i++)
            feed("4.136", " mV", 300);
        dmm_hold = 1;
        feed("5.000", " mV", 300);
        feed("5.000", " mV", 300);
        mfb = meter_frame();
        CHECK(!strcmp(big_text(mfb, 0), tc_text(TC_K, 4136, 25)) && MM.n == 3, "40.6c hold: '%s', n %u", big_text(mfb, 0), MM.n);
        dmm_hold = 0;
    }
    /* 40.6b the thermocouple's screen (mockup 1): the meter's own reading and the cold junction small at the left
     * of the digits, the tag "TC K" in the header, the unit with its ring beside the digits, the bar's top and the
     * trend's scale in degrees */
    big_glyphs();
    {
        int col = -1, xt = -1, xc = -1, ring = 0;
        unsigned cnt;
        const char *lab;
        meter_reset();
        sensor_to("TC");
        dmm_vsel = 0;
        dmm_range = 0;
        settle("4.136", " mV");
        for (int i = 0; i < 3; i++)
            feed("4.136", " mV", 300);
        mfb = meter_frame();
        for (unsigned k = 0; k < n_draws && k < MAXD; k++) {
            if (!strcmp(drawn[k], "TC K") && drawn_y[k] < MM_HDR_H) {
                col = drawn_col[k];
                xt = drawn_x[k];
            }
            if (!strcmp(drawn[k], "C") && drawn_y[k] == MM_SC_Y)
                xc = drawn_x[k];
        }
        CHECK(!strcmp(big_text(mfb, 0), "125.3") && !strcmp(text_at(MM_RD_X0, MM_RD_Y + 8), "4.136 mV") && !strcmp(text_at(MM_RD_X0, MM_RD_Y + 23), "CJ 25 ") &&
              !strcmp(text_at(MM_RD_X0 + (int)f_text_width("CJ 25 ", 0) + 6, MM_RD_Y + 23), "C"), "40.6b the lines at the left: '%s' '%s'", text_at(MM_RD_X0, MM_RD_Y + 8),
              text_at(MM_RD_X0, MM_RD_Y + 23));
        CHECK(col == MM_C_WARN && xt > 0, "40.6b the header's tag: colour %d at %d", col, xt);
        colour_box(mfb, MM_C_SOFT, (struct box){MM_UNIT_X + 1, MM_UNIT_Y + 4, MM_UNIT_X + 8, MM_UNIT_Y + 11}, &cnt);
        ring = (int)cnt;
        CHECK(!strcmp(text_at(MM_UNIT_X + 11, MM_UNIT_Y), "C") && ring >= 20, "40.6b the unit: '%s', a ring of %d pixels", text_at(MM_UNIT_X + 11, MM_UNIT_Y), ring);
        CHECK(!text_at(MM_UNIT_X, MM_SIDE_Y)[0], "40.6b no DC / AC beside a temperature: '%s'", text_at(MM_UNIT_X, MM_SIDE_Y));
        CHECK(text_anywhere("1200") && xc + (int)f_text_width("C", 0) == MM_BAR_X + MM_BAR_W, "40.6b the bar's top: 'C' at %d", xc);
        lab = text_at(MM_ST_X0, MM_TR_Y0 - 2);
        CHECK(lab[0] && !strcmp(text_at(MM_ST_X0 + (int)f_text_width(lab, 0) + 6, MM_TR_Y0 - 2), "C") && strchr(lab, '.'), "40.6b the trend's top: '%s' and its unit", lab);
        CHECK(layout_faults("40.6b") == 0, "40.6b layout");
    }

    /* 40.6d below 0 C, in F: -12.5 C is 9.5 F; -40 is -40 in both; the bar fills by the magnitude */
    {
        meter_reset();
        sensor_to("UNIT F");
        sen.kind = SEN_TC;
        dmm_vsel = 0;
        settle("-1.489", " mV");
        feed("-1.489", " mV", 300);
        mfb = meter_frame();
        CHECK(!strcmp(big_text(mfb, 0), tc_text_in(TC_K, -1489, 25, TU_F)) && tc_text(TC_K, -1489, 25)[0] == '-' &&
              !strcmp(text_at(MM_UNIT_X + 11, MM_UNIT_Y), "F"), "40.6d -12.5 C in F: '%s', wanted '%s'", big_text(mfb, 0), tc_text_in(TC_K, -1489, 25, TU_F));
        feed("-2.527", " mV", 300);
        mfb = meter_frame();
        CHECK(!strcmp(big_text(mfb, 0), tc_text_in(TC_K, -2527, 25, TU_F)) && big_text(mfb, 0)[0] == '-' && fb_pixel(mfb, MM_BAR_X + 1, MM_BAR_Y + 1) == MM_C_GOOD,
              "40.6d -40 F: '%s'", big_text(mfb, 0));
        sen_command("UNIT C");
        feed("-2.527", " mV", 300);
        mfb = meter_frame();
        CHECK(!strcmp(big_text(mfb, 0), tc_text(TC_K, -2527, 25)) && big_text(mfb, 0)[0] == '-' && !strcmp(text_at(MM_UNIT_X + 11, MM_UNIT_Y), "C"), "40.6d -40 C: '%s'",
              big_text(mfb, 0));
        sen_command("UNIT K");
        feed("-2.527", " mV", 300);
        mfb = meter_frame();
        CHECK(!strcmp(big_text(mfb, 0), tc_text_in(TC_K, -2527, 25, TU_K)) && !strcmp(text_at(MM_UNIT_X, MM_UNIT_Y), "K"), "40.6d -40 C in K: '%s' unit '%s'",
              big_text(mfb, 0), text_at(MM_UNIT_X, MM_UNIT_Y));
    }

    /* 40.7 the clamp's screen (mockup 4), and the thermocouple on with the meter in Ohm (mockup 6) */
    {
        int col = -1;
        unsigned keep_range = dmm_range;
        meter_reset();
        sensor_to("CLAMP");
        dmm_func = 1;
        dmm_vsel = 0;
        settle("124.7", " mV");
        feed("124.7", " mV", 300);
        mfb = meter_frame();
        for (unsigned k = 0; k < n_draws && k < MAXD; k++)
            if (!strcmp(drawn[k], "CLAMP") && drawn_y[k] < MM_HDR_H)
                col = drawn_col[k];
        CHECK(!strcmp(big_text(mfb, 0), "12.47") && !strcmp(text_at(MM_UNIT_X, MM_UNIT_Y), "A") && !strcmp(text_at(MM_UNIT_X, MM_SIDE_Y), "AC") &&
              !strcmp(text_at(MM_RD_X0, MM_RD_Y + 8), "124.7 mV") && !strcmp(text_at(MM_RD_X0, MM_RD_Y + 23), "10 mV/A") && col == MM_C_WARN,
              "40.7 the clamp: '%s' '%s' '%s' '%s' '%s', tag colour %d", big_text(mfb, 0), text_at(MM_UNIT_X, MM_UNIT_Y), text_at(MM_UNIT_X, MM_SIDE_Y),
              text_at(MM_RD_X0, MM_RD_Y + 8), text_at(MM_RD_X0, MM_RD_Y + 23), col);
        CHECK(!strcmp(text_at(MM_BAR_X + MM_BAR_W - (int)f_text_width("20A", 0), MM_SC_Y), "20A") && layout_faults("40.7 clamp") == 0, "40.7 the clamp's bar top");
        meter_reset();
        sensor_to("TC");
        dmm_func = 5;
        settle("1.234", " k\xCE\xA9");
        feed("1.234", " k\xCE\xA9", 300);
        mfb = meter_frame();
        col = -1;
        for (unsigned k = 0; k < n_draws && k < MAXD; k++)
            if (!strcmp(drawn[k], "TC K") && drawn_y[k] < MM_HDR_H)
                col = drawn_col[k];
        CHECK(!strcmp(text_at(MM_RD_X0, MM_RD_Y + 8), "Thermocouple:") && !strcmp(text_at(MM_RD_X0, MM_RD_Y + 23), "set DC mV") && col == MM_C_DIM &&
              layout_faults("40.7 wrong function") == 0, "40.7 wrong function: '%s' '%s', tag colour %d", text_at(MM_RD_X0, MM_RD_Y + 8), text_at(MM_RD_X0, MM_RD_Y + 23), col);
        dmm_func = 2;
        dmm_range = (uint8_t)keep_range;
    }
    /* 40.8a the METER list's rows for each sensor: Sensor second, the sensor's own rows indented under it */
    {
        static const struct { const char *cmd; unsigned rows; const char *lab[3], *val[3]; } c[] = {
            {"", 13, {"Limit alarm", "Voltage warning", "Log to file"}, {"Off", "<off>", "<off>"}},
            {"TC", 16, {"  Type", "  Cold junction", "  Unit"}, {"K", "25 \1C", "\1C"}},
            {"CLAMP", 14, {"  Factor", "Limit alarm", "Voltage warning"}, {"10 mV/A >", "Off", "<off>"}},
        };
        static const char *const kind[3] = {"Off", "Thermocouple", "Clamp / shunt"};
        for (unsigned i = 0; i < 3; i++) {
            const menu_def_t *d;
            meter_reset();
            sensor_to(c[i].cmd);
            d = mm_menu();
            CHECK(d->nrows == c[i].rows && !strcmp(d->label(0), "Reset statistics") && !strcmp(d->label(1), "Sensor") && !strcmp(lv(d, 1), kind[i]) &&
                  !strcmp(d->label(d->nrows - 1), "Log on / off"), "40.8a %s: %u rows, '%s' '%s'", kind[i], d->nrows, d->label(1), lv(d, 1));
            for (unsigned k = 0; k < 3 && c[i].lab[k][0]; k++)
                CHECK(!strcmp(d->label(2 + k), c[i].lab[k]) && !strcmp(lv(d, 2 + k), c[i].val[k]), "40.8a %s row %u: '%s' '%s'", kind[i], 2 + k, d->label(2 + k),
                      lv(d, 2 + k));
            for (unsigned r = 0; r < d->nrows; r++)      /* label and value side by side in the side panel, in the real font */
                CHECK(lv(d, r)[0] == '<' || f_text_width(d->label(r), 0) + text_w(lv(d, r), 0) + 8 <= 162, "40.8a %s row %u '%s' '%s' is too wide", kind[i], r,
                      d->label(r), lv(d, r));
        }
    }

    /* 40.8b the keys on the rows: Sensor round both ways (the selection stays on it), Type round, Cold junction
     * +-1 within 0 .. 50, Unit round; Factor: right the pad (section 42), left down through the steps 0.1, 1, 10, 100,
     * 200, 300, 400, 500, 1000 mV/A from any factor, round from the lowest to 1000; each change starts the
     * numbers again and is written 3 s later (sen_dirty 1), one at an end is none */
    {
        unsigned g;
        meter_reset();
        sensor_to("");
        meter_menu_to(1);
        deckey(14);
        CHECK(sen.kind == SEN_TC && sen_dirty == 1 && MM.menu.sel == 1 && mm_menu()->nrows == 16, "40.8b Sensor right: %u, dirty %u, row %u", sen.kind, sen_dirty,
              MM.menu.sel);
        mfb = meter_frame();
        CHECK(text_anywhere("2/16") && text_anywhere("Thermocouple"), "40.8b the list's title count with the thermocouple's rows");
        deckey(14);
        CHECK(sen.kind == SEN_CLAMP && mm_menu()->nrows == 14, "40.8b ... right: %u", sen.kind);
        deckey(14);
        CHECK(sen.kind == SEN_SCALE, "40.8b ... right to Scale: %u", sen.kind);
        deckey(14);
        deckey(14);
        deckey(14);
        CHECK(sen.kind == SEN_LOOP, "40.8b ... RTD, dB, 4-20 mA: %u", sen.kind);
        deckey(14);
        CHECK(sen.kind == SEN_OFF, "40.8b ... round to Off: %u", sen.kind);
        deckey(13);
        CHECK(sen.kind == SEN_LOOP && MM.menu.sel == 1, "40.8b ... left from Off: %u", sen.kind);
        for (int k = 0; k < 4; k++)
            deckey(13);
        CHECK(sen.kind == SEN_CLAMP && MM.menu.sel == 1, "40.8b ... left to the clamp: %u", sen.kind);
        deckey(12);                                      /* the Factor */
        g = sen_gen;
        deckey(14);
        CHECK(kp_where() == KP_METER && kp.key == SK_MVA && !strcmp(kp.t, "10") && sen.uva == 10000 && sen_gen == g && !strcmp(lv(mm_menu(), 2), "10 mV/A >"),
              "40.8b Factor right: the pad %u, '%s', %u uV/A, '%s'", kp_where(), kp.t, (unsigned)sen.uva, lv(mm_menu(), 2));
        deckey(8);
        {
            static const uint32_t down[] = {1000, 100, 1000000, 500000, 400000, 300000, 200000, 100000, 10000};
            for (unsigned k = 0; k < 9; k++) {
                deckey(13);
                CHECK(sen.uva == down[k] && kp_where() == KP_CLOSED, "40.8b ... left down the steps, round from 0.1 to 1000: %u, want %u", (unsigned)sen.uva,
                      (unsigned)down[k]);
            }
        }
        sen.uva = 150000;                                /* (150 mV/A from the app: between two steps) */
        deckey(13);
        CHECK(sen.uva == 100000, "40.8b left from 150: %u", (unsigned)sen.uva);
        sen.uva = 66700;
        deckey(13);
        CHECK(sen.uva == 10000, "40.8b left from 66.7: %u", (unsigned)sen.uva);
        sen.uva = 5000000;                               /* (5000 mV/A from the app: above the last step) */
        deckey(13);
        CHECK(sen.uva == 1000000, "40.8b left from 5000 mV/A: %u", (unsigned)sen.uva);
        sen.uva = 50;                                    /* (below the lowest: round to the top) */
        deckey(13);
        CHECK(sen.uva == 1000000, "40.8b left from 0.05 mV/A: %u", (unsigned)sen.uva);
        sen.kind = SEN_TC;                               /* (the thermocouple's rows) */
        meter_menu_to(2);
        for (unsigned k = 0; k < 5; k++)
            deckey(14);
        CHECK(sen.tc == TC_K, "40.8b Type round: %u", sen.tc);
        deckey(14);
        CHECK(sen.tc == TC_J && !strcmp(lv(mm_menu(), 2), "J"), "40.8b Type right: %s", lv(mm_menu(), 2));
        deckey(13);
        deckey(13);
        CHECK(sen.tc == TC_N, "40.8b Type left round: %u", sen.tc);
        meter_menu_to(3);
        deckey(14);
        CHECK(sen.cj == 26 && !strcmp(lv(mm_menu(), 3), "26 \1C"), "40.8b Cold junction right: %s", lv(mm_menu(), 3));
        sen.cj = 50;
        g = sen_gen;
        deckey(14);
        CHECK(sen.cj == 50 && sen_gen == g, "40.8b ... not past 50: %u", sen.cj);
        sen.cj = 0;
        deckey(13);
        CHECK(sen.cj == 0 && sen_gen == g, "40.8b ... not below 0: %u", sen.cj);
        meter_menu_to(4);
        deckey(14);
        CHECK(sen.tunit == TU_F && !strcmp(lv(mm_menu(), 4), "\1F"), "40.8b Unit right: %s", lv(mm_menu(), 4));
        deckey(14);
        CHECK(sen.tunit == TU_K && !strcmp(lv(mm_menu(), 4), "K"), "40.8b ... %s", lv(mm_menu(), 4));
        deckey(14);
        CHECK(sen.tunit == TU_C, "40.8b ... round: %u", sen.tunit);
        deckey(8);
    }

    /* 40.8c the old "Thermocouple K" switch (options bit 0x10): at the first start without a settings file it
     * becomes Sensor = thermocouple K, cold junction 25 C, in C, and the bit is cleared */
    {
        meter_reset();
        memset(&sen, 0, sizeof sen);
        sen_gen = sen_dirty = 0;
        f_set_meter = 0x10 << 2 | 0x04;                  /* (and the log interval 10 s, which stays) */
        meter_sensor_migrate();
        CHECK(sen.kind == SEN_TC && sen.tc == TC_K && sen.cj == 25 && sen.tunit == TU_C && f_set_meter == 0x04 && sen_dirty == 2, "40.8c the old switch: %u %u %u %u, byte %02X, dirty %u",
              sen.kind, sen.tc, sen.cj, sen.tunit, f_set_meter, sen_dirty);
        sen_dirty = 0;
        f_set_meter = 0x04;
        meter_sensor_migrate();
        CHECK(sen.kind == SEN_TC && !sen_dirty && f_set_meter == 0x04, "40.8c without the switch nothing happens");
        f_set_meter = 0;
    }
    /* 40.9 the settings file 1:/METER.TXT, from the main loop: read once after the start (when the theme files are
     * done), and again after the scope was a USB drive; a change on the scope written 3 s after the last one, one
     * by a command on the next pass; the log closed first (they share the firmware's one FIL); one action a pass */
    {
        char want[512];
        unsigned r0, w0, c0;
        meter_reset();
        f_mode = 0;
        theme_loaded = 0xFF;                             /* (the theme files have been read: their tick does nothing) */
        theme_save = theme_del = 0;
        meter_file = 0;
        n_meter_reads = n_meter_writes = 0;
        f_set_meter = 0;
        for (int k = 0; k < 3; k++)
            decode_task(2);
        CHECK(n_meter_reads == 1 && !n_meter_writes && sen.kind == SEN_OFF && sen.cj == 25 && !sen_file && sen_loaded, "40.9a no file: %u reads, %u writes, kind %u, file %u",
              n_meter_reads, n_meter_writes, sen.kind, sen_file);

        /* 40.9b a change on the scope: written 3 s later, the log closed first, the file the settings' text */
        S.logging = 1;
        log_toggled();
        CHECK(log_ready(LOG_DECODE), "40.9b the log file did not open");
        log_done(0);
        sen.kind = SEN_TC;
        sen_changed(1);
        f_ms += 1000;
        decode_task(2);
        CHECK(!n_meter_writes, "40.9b written after 1 s");
        c0 = n_log_close;
        f_ms += 2100;
        decode_task(2);
        sen_text(&sen, want, sizeof want);
        CHECK(n_meter_writes == 1 && !strcmp(meter_file_w, want) && n_log_close == c0 + 1 && !sen_dirty && n_meter_reads == 1, "40.9b after 3 s: %u writes, '%s', %u closes",
              n_meter_writes, meter_file_w, n_log_close - c0);
        S.logging = 0;
        log_toggled();

        /* 40.9c a command: written on the next pass */
        set("SEN CJ 30");
        decode_task(2);
        CHECK(n_meter_writes == 2 && strstr(meter_file_w, "cj=30\r\n") && sen_file == 1, "40.9c the command's change: %u writes, '%s'", n_meter_writes, meter_file_w);

        /* 40.9d the scope a USB drive: nothing read or written; a change made meanwhile is written when it is back
         * (the scope's change wins); without one the file is read again, as the PC may have changed it */
        f_usb_hid = 0;
        set("SEN UNIT F");
        r0 = n_meter_reads;
        w0 = n_meter_writes;
        for (int k = 0; k < 3; k++)
            decode_task(2);
        CHECK(n_meter_reads == r0 && n_meter_writes == w0 && !sen_loaded, "40.9d as a drive: %u reads, %u writes", n_meter_reads - r0, n_meter_writes - w0);
        f_usb_hid = 1;
        for (int k = 0; k < 10; k++)                     /* (the eight theme files are read first, one a pass) */
            decode_task(2);
        CHECK(n_meter_writes == w0 + 1 && n_meter_reads == r0 && strstr(meter_file_w, "unit=F\r\n"), "40.9d back with a change: %u writes, %u reads", n_meter_writes - w0,
              n_meter_reads - r0);
        f_usb_hid = 0;
        decode_task(2);
        meter_file = "sensor=clamp\r\nmva=66.7\r\n";       /* (the PC wrote the file) */
        f_usb_hid = 1;
        {
            unsigned g = sen_gen;
            for (int k = 0; k < 10; k++)
                decode_task(2);
            CHECK(n_meter_reads == r0 + 1 && sen.kind == SEN_CLAMP && sen.uva == 66700 && sen.cj == 25 && sen_gen != g && sen_file == 1, "40.9d back without one: %u reads, kind %u, %u uV/A",
                  n_meter_reads - r0, sen.kind, (unsigned)sen.uva);
        }

        /* 40.9e a file with a bad value: the rest counts, the bad one is its default, the file says so */
        meter_reset();
        theme_loaded = 0xFF;
        meter_file = "sensor=tc\r\ntc=J\r\ncj=99\r\n";
        decode_task(2);
        CHECK(sen.kind == SEN_TC && sen.tc == TC_J && sen.cj == 25 && sen_file == 2, "40.9e a bad cold junction: %u %u %u, file %u", sen.kind, sen.tc, sen.cj, sen_file);

        /* 40.9f the old Thermocouple K switch at the first start without a file: the sensor, and the file written */
        meter_reset();
        theme_loaded = 0xFF;
        meter_file = 0;
        f_set_meter = 0x10 << 2;
        w0 = n_meter_writes;
        decode_task(2);
        decode_task(2);
        CHECK(sen.kind == SEN_TC && sen.tc == TC_K && f_set_meter == 0 && n_meter_writes == w0 + 1 && strstr(meter_file_w, "sensor=tc\r\n"), "40.9f the old switch: kind %u, byte %02X, %u writes",
              sen.kind, f_set_meter, n_meter_writes - w0);
        f_set_meter = 0;
    }

    /* 40.10 the command and the query over USB: `:DEC SEN ...` (STOP is still STOP), `:DEC? S` */
    {
        meter_reset();
        theme_loaded = 0xFF;
        meter_file = 0;
        S.status = ST_OK;
        set("SEN TC");
        CHECK(sen.kind == SEN_TC && S.status == ST_OK, "40.10a SEN TC: kind %u, status %u", sen.kind, S.status);
        set("SENX TC");
        set("SEN");
        CHECK(sen.kind == SEN_TC && S.status == ST_OK, "40.10a near misses: kind %u, status %u", sen.kind, S.status);
        set("STOP");
        CHECK(S.status == ST_NONE, "40.10a STOP: status %u", S.status);
        set("SEN OFF");
        decode_task(2);
        CHECK(!strcmp(mq_arg("S"), "# sensor kind=off type=K cj=25 tunit=C mva=10.000 rtd=100 ref=600 ma0=4.000 ma100=20.000 m=1 b=0 sunit=- alarm=off hi=0 lo=0 scope=off hv=off hvdc=60 hvac=30 fits=0 val=- vunit=- trip=0 hvwarn=0 file=ok\n# end\n"), "40.10b off: '%s'", mq_arg("S"));
        set("SEN TC");
        f_mode = 2;
        f_set_meter = 0;
        dmm_func = 2;
        dmm_vsel = 0;
        settle("4.136", " mV");
        feed("4.136", " mV", 300);
        {
            char want[260];
            snprintf(want, sizeof want, "# sensor kind=tc type=K cj=25 tunit=C mva=10.000 rtd=100 ref=600 ma0=4.000 ma100=20.000 m=1 b=0 sunit=- alarm=off hi=0 lo=0 scope=off hv=off hvdc=60 hvac=30 fits=1 val=%s vunit=C trip=0 hvwarn=0 file=ok\n# end\n", tc_text(TC_K, 4136, 25));
            CHECK(!strcmp(mq_arg("S"), want), "40.10b TC: '%s'", mq_arg("S"));
        }
        set("SEN CLAMP");
        dmm_func = 1;
        settle("124.7", " mV");
        feed("124.7", " mV", 300);
        CHECK(!strcmp(mq_arg("S"), "# sensor kind=clamp type=K cj=25 tunit=C mva=10.000 rtd=100 ref=600 ma0=4.000 ma100=20.000 m=1 b=0 sunit=- alarm=off hi=0 lo=0 scope=off hv=off hvdc=60 hvac=30 fits=1 val=12.47 vunit=A trip=0 hvwarn=0 file=ok\n# end\n"), "40.10b clamp: '%s'", mq_arg("S"));
        set("SEN MVA 66.7");
        CHECK(strstr(mq_arg("S"), " mva=66.700 ") && strstr(mq_arg("S"), " file=pending\n"), "40.10b a change not yet written: '%s'", mq_arg("S"));
        dmm_func = 2;
        sensor_to("");
    }
    /* 40.11a the log with a thermocouple: the head line names it, two more columns (the meter's own reading of the
     * interval's last frame, in V), min / max / avg in the temperature's unit */
    {
        char want[64];
        int32_t mc = 0;
        unsigned heads;
        meter_reset();
        theme_loaded = 0xFF;
        sensor_to("TC");
        dmm_vsel = 0;
        dmm_range = 0;
        settle("4.136", " mV");
        S.logging = 1;
        sys_pass(250);
        CHECK(!strcmp(log_text, "# DMM log, one row per 1 s, thermocouple K, cold junction 25 C\r\nt_s,function,n,min,max,avg,unit,flags,raw,raw_unit\r\n"),
              "40.11a the head with a thermocouple: '%s'", log_text);
        for (int k = 0; k < 5; k++)
            feed("4.136", " mV", 250);
        sen_tc_temp(TC_K, 4136, 25, &mc);
        snprintf(want, sizeof want, ",DCV,4,%d.%03d,%d.%03d,%d.%03d,C,,0.004136,V", (int)mc / 1000, (int)mc % 1000, (int)mc / 1000, (int)mc % 1000, (int)mc / 1000,
                 (int)mc % 1000);
        CHECK(strstr(last_row(), want) != 0, "40.11a a row: '%s', wanted '...%s'", last_row(), want);

        /* 40.11b the sensor off while logging: the open row is written in degrees, then the plain head and rows in V */
        feed("4.136", " mV", 250);
        heads = count_str(log_text, "# DMM log");
        sen_command("OFF");
        feed("4.136", " mV", 250);
        CHECK(strstr(last_row(), ",C,,0.004136,V") != 0, "40.11b the open row in degrees: '%s'", last_row());
        settle("4.136", " mV");
        for (int k = 0; k < 6; k++)
            feed("4.136", " mV", 250);
        {                                                /* (the settings file written meanwhile closed the log: its row opened it again, with a head) */
            const char *lh = log_text, *at;
            while ((at = strstr(lh + 1, "# DMM log")) != 0)
                lh = at;
            CHECK(count_str(log_text, "# DMM log") >= heads + 1 && !strncmp(lh, "# DMM log, one row per 1 s\r\nt_s,function,n,min,max,avg,unit,flags\r\n", 66) &&
                  strstr(last_row(), ",0.004136,0.004136,0.004136,V,") != 0 && !strstr(last_row(), ",V,,"), "40.11b after: %u heads, the last '%.70s', last row '%s'",
                  count_str(log_text, "# DMM log") - heads, lh, last_row());
        }

        /* 40.11c a clamp's head */
        sen_command("CLAMP");
        settle("4.136", " mV");
        for (int k = 0; k < 6; k++)
            feed("4.136", " mV", 250);
        CHECK(strstr(log_text, "# DMM log, one row per 1 s, clamp 10 mV/A\r\nt_s,function,n,min,max,avg,unit,flags,raw,raw_unit\r\n") &&
              strstr(last_row(), ",0.413600,0.413600,0.413600,A,,0.004136,V") != 0, "40.11c a clamp: last row '%s'", last_row());
        S.logging = 0;
        log_toggled();
        sys_pass(30);
    }
    /* 40.7b the thermocouple on with the meter in DC V: the five digits leave no room at the left for the note, so
     * the header's tag says what the sensor needs (seen in the emulator, 2026-12-04: only a grey "TC K" was left) */
    big_glyphs();
    {
        int col = -1;
        meter_reset();
        sensor_to("TC");
        dmm_func = 2;
        dmm_vsel = 1;
        settle("1.2340", " V");
        feed("1.2340", " V", 300);
        mfb = meter_frame();
        for (unsigned k = 0; k < n_draws && k < MAXD; k++)
            if (!strcmp(drawn[k], "TC K: DC mV") && drawn_y[k] < MM_HDR_H)
                col = drawn_col[k];
        CHECK(col == MM_C_WARN && !text_anywhere("Thermocouple:") && !text_anywhere("TC K") && layout_faults("40.7b") == 0,
              "40.7b DC V with a thermocouple: the tag's note in colour %d", col);
        meter_reset();
        sensor_to("TC");
        dmm_func = 5;                                    /* (with room at the left: the note there, the tag grey and short) */
        settle("1.234", " k\xCE\xA9");
        feed("1.234", " k\xCE\xA9", 300);
        mfb = meter_frame();
        CHECK(text_anywhere("Thermocouple:") && text_anywhere("TC K") && !text_anywhere("TC K: DC mV"), "40.7b with room: the note at the left");
        meter_reset();
        sensor_to("CLAMP");
        dmm_func = 7;
        dmm_asel = 2;
        settle("-10.000", " A");
        feed("-10.000", " A", 300);
        mfb = meter_frame();
        CHECK(text_anywhere("CLAMP: V or mV") && layout_faults("40.7b clamp") == 0, "40.7b a clamp in DC A: the tag's note");
        dmm_func = 2;
    }
    /* 40.12a (final review) a sensor change by a command while logging: the settings file's write closes the log and
     * the open row opens it again. That row keeps the unit its numbers are in, and the head line written for it
     * does not name the new settings (no "clamp" for Off, no new type) */
    {
        static const char *const cmd[3] = {"SEN UNIT F", "SEN TYPE J", "SEN OFF"};
        for (unsigned c = 0; c < 3; c++) {
            char *line, *next, head[96] = "";
            unsigned bad = 0, rows = 0;
            meter_reset();
            theme_loaded = 0xFF;
            sensor_to("TC");
            dmm_vsel = 0;
            dmm_range = 0;
            settle("4.136", " mV");
            S.logging = 1;
            sys_pass(250);
            for (int k = 0; k < 7; k++)
                feed("4.136", " mV", 250);
            set(cmd[c]);
            feed("4.136", " mV", 250);                   /* (the file is written, the log closed; the open row goes out) */
            settle("4.136", " mV");
            for (int k = 0; k < 6; k++)
                feed("4.136", " mV", 250);
            for (line = log_text; *line; line = next) {  /* every row against the head line above it */
                size_t len = strcspn(line, "\r\n");
                char one[160];
                snprintf(one, sizeof one, "%.*s", (int)(len < sizeof one - 1 ? len : sizeof one - 1), line);
                next = line + len;
                while (*next == '\r' || *next == '\n')
                    next++;
                if (!strncmp(one, "# DMM log", 9)) {
                    snprintf(head, sizeof head, "%s", one);
                    continue;
                }
                if (one[0] < '0' || one[0] > '9')
                    continue;
                rows++;
                if (strstr(one, ",125.") && !strstr(one, ",C,"))          /* type K's degrees C under another unit */
                    bad++, printf("  40.12a %s: '%s'\n", cmd[c], one);
                if (strstr(one, ",125.") && !strstr(head, "thermocouple K"))   /* ... under a head that is not K's */
                    bad++, printf("  40.12a %s: '%s' under '%s'\n", cmd[c], one, head);
                if (strstr(head, "clamp"))
                    bad++, printf("  40.12a %s: a clamp in '%s'\n", cmd[c], head);
            }
            CHECK(!bad && rows >= 3, "40.12a %s while logging: %u rows labelled wrongly of %u", cmd[c], bad, rows);
            S.logging = 0;
            log_toggled();
            sys_pass(30);
        }
    }

    /* 40.12a' ... and from F back to C: the open row's degrees F stay labelled F (C is also the start's unit, so the
     * change away from C alone would not show a row that forgot its unit) */
    {
        char want[48];
        int32_t mc = 0;
        meter_reset();
        theme_loaded = 0xFF;
        sensor_to("UNIT F");
        sen.kind = SEN_TC;
        dmm_vsel = 0;
        dmm_range = 0;
        settle("4.136", " mV");
        S.logging = 1;
        sys_pass(250);
        for (int k = 0; k < 7; k++)
            feed("4.136", " mV", 250);
        set("SEN UNIT C");
        feed("4.136", " mV", 250);
        sen_tc_temp(TC_K, 4136, 25, &mc);
        mc = sen_temp_out(mc, TU_F);
        snprintf(want, sizeof want, ",%d.%03d,F,", (int)mc / 1000, (int)mc % 1000);
        CHECK(strstr(log_text, want) != 0, "40.12a' F to C: no row '...%s' (last '%s')", want, last_row());
        {
            char wrong[48];
            snprintf(wrong, sizeof wrong, ",%d.%03d,C,", (int)mc / 1000, (int)mc % 1000);
            CHECK(!strstr(log_text, wrong), "40.12a' F to C: degrees F labelled C: '%s'", wrong);
        }
        S.logging = 0;
        log_toggled();
        sys_pass(30);
    }

    /* 40.12b (final review) a clamp of 1 mV/A at 3.0000 V is 3000 A: the trend and its scale show it (they stopped at
     * 2147 A, the trend's 32 bits in uA) */
    {
        const char *lab;
        meter_reset();
        sensor_to("CLAMP");
        sen_command("MVA 1");
        dmm_func = 2;
        dmm_vsel = 1;
        settle("3.0000", " V");
        for (int k = 0; k < 6; k++)
            feed("3.0000", " V", 300);
        mfb = meter_frame();
        lab = text_at(MM_ST_X0, MM_TR_Y0 - 2);
        CHECK(!strcmp(big_text(mfb, 0), "3000") && !strncmp(lab, "30", 2) && !strstr(lab, "2147") && !strncmp(text_at(MM_ST_X0, MM_TR_Y1 - 13), "29", 2),
              "40.12b 3000 A: big '%s', the trend's scale '%s' .. '%s'", big_text(mfb, 0), text_at(MM_ST_X0, MM_TR_Y1 - 13), lab);
    }

    /* 40.12c (final review) the longest clamp row of the log keeps its raw columns: 5 digits of seconds, 999 readings,
     * -19999 A, overload and hold */
    {
        meter_reset();
        theme_loaded = 0xFF;
        sensor_to("CLAMP");
        sen_command("MVA 1");
        sen_dirty = 0;
        dmm_func = 2;
        dmm_vsel = 1;
        settle("-19.999", " V");
        S.logging = 1;
        sys_pass(250);
        feed("-19.999", " V", 250);
        MM.l_n = 999;
        MM.l_flags = MM_L_OL | MM_L_HOLD;
        mm_log_row(86400, 0);
        CHECK(strstr(last_row(), "86400,DCV,999,-19999.000000,-19999.000000,") == last_row() && strstr(last_row(), ",A,OL hold,-19.999000,V") != 0,
              "40.12c the longest row: '%s'", last_row());
        S.logging = 0;
        log_toggled();
        sys_pass(30);
    }

    /* 40.12d (final review) METER.TXT saved with a UTF-8 byte order mark (older Notepad): its first key counts; a file
     * with text but no setting in it at all is "bad" */
    {
        struct sen_set b;
        int ok = sen_parse("\xEF\xBB\xBFsensor=tc\r\ntc=J\r\n", 20, &b);
        CHECK(ok && b.kind == SEN_TC && b.tc == TC_J, "40.12d a BOM: ok %d, kind %u, type %u", ok, b.kind, b.tc);
        ok = sen_parse("hello\r\n", 7, &b);
        CHECK(!ok && b.kind == SEN_OFF, "40.12d no setting at all: ok %d", ok);
        ok = sen_parse("\xFF\xFEs\0e\0n\0", 8, &b);
        CHECK(!ok, "40.12d UTF-16: ok %d", ok);
    }
    /* 40.13 (the user, 2026-12-04: "the meter menu in multimeter mode is quite unstable. it closes randomly") the METER
     * list stays open through a long pass of the main loop - a screenshot over USB holds it about 5.5 s, writing
     * METER.TXT can take a second - and still closes when the multimeter is left, however briefly */
    {
        meter_reset();
        sensor_to("TC");
        dmm_vsel = 0;
        settle("4.136", " mV");
        meter_menu_to(2);
        CHECK((MM.menu.flags & MENU_OPEN) && MM.menu.sel == 2, "40.13 the list open on row 2");
        f_ms += 5500;                                    /* (one pass that took 5.5 s: `:SNAP?`) */
        feed("4.136", " mV", 30);
        mfb = meter_frame();
        CHECK((MM.menu.flags & MENU_OPEN) && MM.menu.sel == 2 && meter_listed(), "40.13 after a 5.5 s pass: list %s, row %u",
              MM.menu.flags & MENU_OPEN ? "open" : "closed", MM.menu.sel);
        f_ms += 1500;                                    /* (and a long settings-file write) */
        feed("4.136", " mV", 30);
        CHECK((MM.menu.flags & MENU_OPEN) && MM.menu.sel == 2, "40.13 after a 1.5 s pass: list %s", MM.menu.flags & MENU_OPEN ? "open" : "closed");
        f_mode = 0;                                      /* one pass in scope mode, and back */
        sys_pass(30);
        f_mode = 2;
        feed("4.136", " mV", 30);
        CHECK(!(MM.menu.flags & MENU_OPEN), "40.13 the multimeter left for one pass: the list stayed open");
        meter_menu_to(2);
        dmm_hold = 1;                                    /* hold through a long pass: the trend's clock stands still */
        feed("4.136", " mV", 30);
        {
            uint32_t t0 = MT.t_t0;
            f_ms += 4000;
            feed("4.136", " mV", 30);
            CHECK(MT.t_t0 - t0 >= 4000, "40.13 hold through a 4 s pass: the trend's clock moved on by %u ms", (unsigned)(MT.t_t0 - t0));
        }
        dmm_hold = 0;
        deckey(8);
    }
    /* 40.14 (the user, 2026-12-04: with the old meter screen there was no way back to the new one in multimeter mode)
     * Meter screen = Stock: the System key still opens the System list, over the stock screen, and its Meter screen
     * row brings the new screen back (safe mode leaves it: there Stock is the careful choice) */
    {
        dmm_lists_reset();
        f_set_meter = 1;
        tap(9);
        CHECK(sm_shown(&S.menu) == SM_SYSTEM && !strcmp(title_drawn(), "SYSTEM"), "40.14 Meter screen = Stock, System: list %d", sm_shown(&S.menu));
        {                                                /* (the stock System bar under the list offers Default setting on F3: */
            unsigned nk = n_dmm_keys;                    /* F1..F4 must not reach the stock handler while the list is open) */
            for (int k = 1; k <= 4; k++)
                tap(k);
            CHECK(n_dmm_keys == nk && sm_shown(&S.menu) == SM_SYSTEM, "40.14 F1..F4 with the list over the stock screen: %u to the stock handler, list %d",
                  n_dmm_keys - nk, sm_shown(&S.menu));
        }
        dmm_row(SY_METER);
        tap(14);
        sys_pass(30);
        CHECK(f_set_meter != 1 && meter_on(), "40.14 the row back to New: byte %02X", f_set_meter);
        tap(8);
        sys_pass(30);
        f_set_meter = 32;
    }
    /* 40.15 (the user, 2026-12-04: room for the alarm - "remove those, keep the streaming ones") the developer
     * experiments are gone: `:DECode X 6` / `X 7` (the strip timing runs), `X 300` / `X 301` (the readout's settle
     * switch) and `TEST` (the colour swatches) change nothing; the readout always settles; the report keeps its
     * sf= / sp= figures (0/0, for the readers of the report). The streaming ones (X 400 .. 411, X 500 .. 512) stay */
    {
        unsigned before;
        uint8_t warn;
        memset(&S, 0, sizeof S);
        decode_menu_enter(0);
        f_mode = 0;
        f_set_menus = 0;
        set("X 6");
        set("X 7");
        CHECK(!strip_st && f_set_menus == 0, "40.15 X 6 / X 7: strip state %u, Menus %u", strip_st, f_set_menus);
        set("X 301");
        before = delay_total;
        readout_open(0, 1);
        readout_close();
        CHECK(delay_total - before == READ_SETTLE_MS, "40.15 X 301: the readout waited %u ms", delay_total - before);
        set("X 300");
        warn = S.warn;
        set("TEST");
        CHECK(S.warn == warn, "40.15 TEST changed the warnings: %02X -> %02X", warn, S.warn);
        CHECK(strstr(report(), " sf=0/0 sp=0/0 st=") != 0, "40.15 the report's figures: %s", reply);
        memset(&S, 0, sizeof S);
        decode_menu_enter(0);
    }
    /* 40.16 (plan2, task 1) the settings of Scale and the alarm: texts for m, b, the unit and the limits (what the
     * app sent, shown as given), their file keys and commands; the decimal reader; m x + b with four significant
     * digits; the alarm's test of a value against its limits */
    {
        static char t[512];
        struct sen_set a, b2;
        int64_t micro;
        uint8_t dec;
        sen_defaults(&a);
        CHECK(!strcmp(a.m, "1") && !strcmp(a.b, "0") && !a.su[0] && a.alarm == AL_OFF && !strcmp(a.hi, "0") && !strcmp(a.lo, "0"), "40.16 the defaults");
        memset(&sen, 0x55, sizeof sen);                  /* every byte: a file read into a copy on the stack must not */
        sen_defaults(&sen);                              /* leave bytes past a text's end that sen_ready takes for bad */
        sen.kind = SEN_SCALE;
        sen_ready();
        CHECK(sen.kind == SEN_SCALE, "40.16 the defaults clear every byte (sen_ready keeps them)");
        CHECK(sen_num("2.5") == 2.5f && sen_num("-1.25") == -1.25f && sen_num("6250") == 6250.0f && sen_num("0.000123") > 0.000122f &&
              sen_num("0.000123") < 0.000124f && sen_num("-0") == 0.0f, "40.16 the decimal reader");
        a.kind = SEN_SCALE;                              /* file round trip with every new key */
        strcpy(a.m, "6250");
        strcpy(a.b, "-25");
        strcpy(a.su, "%");
        a.alarm = AL_OUTSIDE;
        strcpy(a.hi, "90.5");
        strcpy(a.lo, "-0.001");
        sen_text(&a, t, sizeof t);
        CHECK(strstr(t, "sensor=scale\r\n") && strstr(t, "m=6250\r\nb=-25\r\nsunit=%\r\nalarm=outside\r\nhi=90.5\r\nlo=-0.001\r\n") && sen_parse(t, (unsigned)strlen(t), &b2) &&
              b2.kind == SEN_SCALE && !strcmp(b2.m, "6250") && !strcmp(b2.b, "-25") && !strcmp(b2.su, "%") && b2.alarm == AL_OUTSIDE && !strcmp(b2.hi, "90.5") &&
              !strcmp(b2.lo, "-0.001") && sen_equal(&a, &b2), "40.16 the new keys' round trip: '%s'", t);
        CHECK(!sen_parse("m=1e3\r\n", 7, &b2) && !strcmp(b2.m, "1") && !sen_parse("sunit=abcde\r\n", 13, &b2) && !b2.su[0] && !sen_parse("alarm=up\r\n", 10, &b2) &&
              b2.alarm == AL_OFF, "40.16 bad values in the file keep their defaults");
        /* the commands */
        {
            static const struct { const char *w; int ok; } c[] = {
                {"SCALE", 1}, {"M 2", 1}, {"B -1.25", 1}, {"SU bar", 1}, {"ALARM ABOVE", 1}, {"HI 130", 1}, {"LO -40.5", 1}, {"ALARM outside", 1},
                {"M", 0}, {"M 1e3", 0}, {"M 1.2.3", 0}, {"M -", 0}, {"M 1234567890", 0}, {"B 1.1234567", 0}, {"SU", 0}, {"SU abcde", 0}, {"SU a b", 0},
                {"SU =", 0}, {"SU a#", 0}, {"ALARM", 0}, {"ALARM UP", 0}, {"HI", 0}, {"HI x", 0}, {"SCALES", 0},
            };
            sen_defaults(&sen);
            for (unsigned i = 0; i < sizeof c / sizeof c[0]; i++)
                CHECK(sen_command(c[i].w) == c[i].ok, "40.16 command '%s': wanted %d", c[i].w, c[i].ok);
            CHECK(sen.kind == SEN_SCALE && !strcmp(sen.m, "2") && !strcmp(sen.b, "-1.25") && !strcmp(sen.su, "bar") && sen.alarm == AL_OUTSIDE && !strcmp(sen.hi, "130") &&
                  !strcmp(sen.lo, "-40.5"), "40.16 after the commands: %u '%s' '%s' '%s' %u '%s' '%s'", sen.kind, sen.m, sen.b, sen.su, sen.alarm, sen.hi, sen.lo);
            CHECK(sen_command("SU -") && !sen.su[0] && sen_command("SU   V/m") && !strcmp(sen.su, "V/m") && sen_command("su -") && !sen.su[0],
                  "40.16 SU - is no unit (as the words write it): '%s'", sen.su);
            sen_dirty = 0;                                  /* a command that changes nothing: taken, no write */
            CHECK(sen_command("HI 130") && !sen_dirty && sen_set_limit(1, "130") && !sen_dirty && sen_set_limit(1, "131.5") && sen_dirty == 1 &&
                  !strcmp(sen.hi, "131.5") && !sen_set_limit(0, "1e3") && !strcmp(sen.lo, "-40.5"), "40.16 no change, no write; Set limit: dirty %u", sen_dirty);
        }
        /* m x + b: 1.710 V (nV, e -9) at m 2, b 0 is 3.420 (4 significant digits); 14.000 mA at m 6250, b -25 is
         * 62.50; 0.5 at m 1 b 0 is 0.5000; 12345 is 12345; 1e9 and more OL */
        strcpy(sen.m, "2");
        strcpy(sen.b, "0");
        CHECK(sen_scaled(1710000000ll, -9, -9, &micro, &dec) && micro == 3420000 && dec == 3, "40.16 2 x 1.710 V: %lld, dec %u", (long long)micro, dec);
        strcpy(sen.m, "6250");
        strcpy(sen.b, "-25");
        CHECK(sen_scaled(14000000ll, -9, -9, &micro, &dec) && micro == 62500000 && dec == 2, "40.16 4-20 mA at 14 mA: %lld, dec %u", (long long)micro, dec);
        strcpy(sen.m, "1");
        strcpy(sen.b, "0");
        CHECK(sen_scaled(500000000ll, -9, -9, &micro, &dec) && micro == 500000 && dec == 4, "40.16 0.5: %lld, dec %u", (long long)micro, dec);
        CHECK(sen_scaled(12345000000000ll, -9, -9, &micro, &dec) && micro == 12345000000ll && dec == 0, "40.16 12345: %lld, dec %u", (long long)micro, dec);
        CHECK(sen_scaled(-2500000000ll, -9, -9, &micro, &dec) && micro == -2500000 && dec == 3, "40.16 -2.5: %lld, dec %u", (long long)micro, dec);
        strcpy(sen.m, "1000000");
        CHECK(!sen_scaled(1000000000000ll, -9, -9, &micro, &dec), "40.16 10^9 and more is OL");
        /* the alarm: above 130, below -40.5, outside both; a value in m degrees (e -3) */
        strcpy(sen.hi, "130");
        strcpy(sen.lo, "-40.5");
        sen.alarm = AL_ABOVE;
        CHECK(sen_alarm(130100, -3) && !sen_alarm(129900, -3) && !sen_alarm(-50000, -3), "40.16 above 130");
        sen.alarm = AL_BELOW;
        CHECK(sen_alarm(-40600, -3) && !sen_alarm(-40400, -3) && !sen_alarm(200000, -3), "40.16 below -40.5");
        sen.alarm = AL_OUTSIDE;
        CHECK(sen_alarm(130100, -3) && sen_alarm(-40600, -3) && !sen_alarm(25000, -3), "40.16 outside");
        sen.alarm = AL_OFF;
        CHECK(!sen_alarm(1000000000, -3), "40.16 off");
        sen_defaults(&sen);
    }
    /* 40.17a (plan2, task 2) Scale: m x + b of the reading, in any function, in the scale's unit with four significant
     * digits (MM_U, micro-units); the numbers too; the meter's own reading and "m x + b" small beside the digits;
     * the header's tag SCALE */
    {
        static const struct { const char *m, *b, *su; uint8_t func, vsel; const char *v, *u, *want, *line2; } c[] = {
            {"2", "0", "bar", 2, 1, "1.710", " V", "3.420", "2x + 0"},
            {"6250", "-25", "%", 2, 0, "14.000", " mV", "62.50", "6250x - 25"},
            {"0.001", "0", "kg", 5, 0, "1.234", " k\xCE\xA9", "1.234", "0.001x + 0"},
            {"-1", "0.5", "-", 1, 1, "2.000", " V", "-1.500", "-1x + 0.5"},
        };
        char cmd[40];
        for (unsigned i = 0; i < sizeof c / sizeof c[0]; i++) {
            int col = -1;
            meter_reset();
            sensor_to("SCALE");
            snprintf(cmd, sizeof cmd, "M %s", c[i].m);
            sen_command(cmd);
            snprintf(cmd, sizeof cmd, "B %s", c[i].b);
            sen_command(cmd);
            snprintf(cmd, sizeof cmd, "SU %s", c[i].su);
            sen_command(cmd);
            dmm_func = c[i].func;
            dmm_vsel = c[i].vsel;
            settle(c[i].v, c[i].u);
            feed(c[i].v, c[i].u, 300);
            mfb = meter_frame();
            for (unsigned k = 0; k < n_draws && k < MAXD; k++)
                if (!strcmp(drawn[k], "SCALE") && drawn_y[k] < MM_HDR_H)
                    col = drawn_col[k];
            CHECK(!strcmp(big_text(mfb, 0), c[i].want) && !strcmp(stat(1), c[i].want) && MM.base == MM_U && MM.n == 1 && col == MM_C_WARN &&
                      (c[i].su[0] == '-' || !strcmp(text_at(MM_UNIT_X, MM_UNIT_Y), c[i].su)) && text_anywhere(c[i].line2) && layout_faults("40.17a") == 0,
                  "40.17a %s x + %s: big '%s', AVG '%s', base %u n %u, tag colour %d, unit '%s', line2 %d", c[i].m, c[i].b, big_text(mfb, 0), stat(1), MM.base, MM.n,
                  col, text_at(MM_UNIT_X, MM_UNIT_Y), text_anywhere(c[i].line2));
        }
        CHECK(text_anywhere("2.000 V"), "40.17a the meter's own reading beside the digits");
        /* 10^9 and more is OL; `:DEC? S` gives the value and the scale's unit */
        meter_reset();
        sensor_to("SCALE");
        sen_command("M 1000000");
        dmm_func = 2;
        dmm_vsel = 1;
        settle("1000.0", " V");
        feed("1000.0", " V", 300);
        mfb = meter_frame();
        CHECK(!strcmp(big_text(mfb, 0), "OL") && MM.n == 0, "40.17a 10^9 is OL: '%s', n %u", big_text(mfb, 0), MM.n);
        sensor_to("SCALE");
        sen_command("M 2");
        sen_command("SU bar");
        settle("1.710", " V");
        feed("1.710", " V", 300);
        CHECK(strstr(mq_arg("S"), "# sensor kind=scale ") && strstr(mq_arg("S"), " m=2 b=0 sunit=bar alarm=off ") && strstr(mq_arg("S"), " fits=1 val=3.420 vunit=bar "),
              "40.17a `:DEC? S`: '%s'", mq_arg("S"));
        {                                                /* the bar: the meter's own 1.710 V in its range, not the scaled value */
            const char *rg = mm_range(2, dmm_range);
            unsigned fill = 0, num, want;
            int64_t fs = mm_fs(rg, MM_V, &num);
            mfb = meter_frame();
            for (int x = MM_BAR_X; x < MM_BAR_X + MM_BAR_W; x++)
                fill += fb_pixel(mfb, x, MM_BAR_Y + 3) == MM_C_GOOD;
            want = (unsigned)((1710000000ll * MM_BAR_W + fs / 2) / fs);
            CHECK(fs > 0 && want > 0 && fill + 1 >= want && fill <= want + 1, "40.17a Scale's bar: %u pixels, wanted %u (range %s)", fill, want, rg);
        }
        sen_command("SU -");
        CHECK(strstr(mq_arg("S"), " fits=1 val=3.420 vunit=- "), "40.17a `:DEC? S` with no unit: '%s'", mq_arg("S"));
    }

    /* 40.17b the log with Scale: the head names it, the rows in the scale's unit, the raw columns in the function's
     * own unit (Ohm for a resistance, not V) */
    {
        meter_reset();
        theme_loaded = 0xFF;
        sensor_to("SCALE");
        sen_command("M 2");
        sen_command("SU bar");
        dmm_func = 2;
        dmm_vsel = 1;
        settle("1.710", " V");
        S.logging = 1;
        sys_pass(250);
        for (int k = 0; k < 6; k++)
            feed("1.710", " V", 250);
        CHECK(strstr(log_text, "# DMM log, one row per 1 s, scale 2x + 0 bar\r\nt_s,function,n,min,max,avg,unit,flags,raw,raw_unit\r\n") &&
                  strstr(last_row(), ",3.420000,3.420000,3.420000,bar,,1.710000,V"),
              "40.17b the head and a row: last row '%s'", last_row());
        dmm_func = 5;
        sen_command("M 0.001");
        settle("1.234", " k\xCE\xA9");
        for (int k = 0; k < 6; k++)
            feed("1.234", " k\xCE\xA9", 250);
        CHECK(strstr(last_row(), ",1.234000,1.234000,1.234000,bar,,1234.000,Ohm"), "40.17b a resistance's raw columns: '%s'", last_row());
        S.logging = 0;
        log_toggled();
        sys_pass(30);
        dmm_func = 2;
    }

    /* 40.17c the METER list: Limit alarm after the sensor's rows; Scale's m, b and Unit (">": the pad, section 42); the
     * limits' rows by the alarm (Above: high, Below: low, Outside: both), in the unit of what is shown; every row fits */
    {
        static const struct { const char *cmd, *al; unsigned rows; const char *lab[7], *val[7]; } c[] = {
            {"", "OFF", 13, {"Reset statistics", "Sensor", "Limit alarm", "Voltage warning", "Log to file"}, {">", "Off", "Off", "<off>", "<off>"}},
            {"SCALE", "OFF", 16, {"Reset statistics", "Sensor", "  m", "  b", "  Unit", "Limit alarm", "Voltage warning"}, {">", "Scale", "2 >", "-1.25 >", "bar >", "Off", "<off>"}},
            {"", "ABOVE", 15, {"Reset statistics", "Sensor", "Limit alarm", "  High", "  High = reading", "Voltage warning", "Log to file"},
             {">", "Off", "Above", "130 V >", ">", "<off>", "<off>"}},
            {"", "BELOW", 15, {"Reset statistics", "Sensor", "Limit alarm", "  Low", "  Low = reading", "Voltage warning", "Log to file"},
             {">", "Off", "Below", "-40.5 V >", ">", "<off>", "<off>"}},
            {"TC", "OUTSIDE", 20, {"  Unit", "Limit alarm", "  High", "  High = reading", "  Low", "  Low = reading", "Voltage warning"},
             {"\1C", "Outside", "130 \1C >", ">", "-40.5 \1C >", ">", "<off>"}},
        };
        char cmd[40];
        for (unsigned i = 0; i < sizeof c / sizeof c[0]; i++) {
            const menu_def_t *d;
            unsigned at = c[i].lab[0][0] == ' ' ? 4u : 0u;   /* (the thermocouple's: from its Unit row on) */
            meter_reset();
            sensor_to(c[i].cmd);
            sen_command("M 2");
            sen_command("B -1.25");
            sen_command("SU bar");
            sen_command("HI 130");
            sen_command("LO -40.5");
            snprintf(cmd, sizeof cmd, "ALARM %s", c[i].al);
            sen_command(cmd);
            dmm_func = 2;
            dmm_vsel = at ? 0 : 1;                       /* (the thermocouple in DC mV, where it applies: the limits in its unit) */
            mm_ready();                                  /* (the block takes the function, as the meter running would) */
            d = mm_menu();
            CHECK(d->nrows == c[i].rows && !strcmp(d->label(d->nrows - 1), "Log on / off"), "40.17c %s %s: %u rows", c[i].cmd, c[i].al, d->nrows);
            for (unsigned k = 0; k < 7 && c[i].lab[k]; k++)
                CHECK(!strcmp(d->label(at + k), c[i].lab[k]) && !strcmp(lv(d, at + k), c[i].val[k]), "40.17c %s %s row %u: '%s' '%s', wanted '%s' '%s'", c[i].cmd, c[i].al,
                      at + k, d->label(at + k), lv(d, at + k), c[i].lab[k], c[i].val[k]);
            for (unsigned r = 0; r < d->nrows; r++)
                CHECK(lv(d, r)[0] == '<' || f_text_width(d->label(r), 0) + text_w(lv(d, r), 0) + 8 <= 162, "40.17c %s %s row %u '%s' '%s' is too wide", c[i].cmd,
                      c[i].al, r, d->label(r), lv(d, r));
        }
        sensor_to("");
    }

    /* 40.17d the keys: Limit alarm round both ways (a change, written 3 s later; the selection stays); m, b and Unit
     * open the pad (section 42), Back leaves it with no change; "= reading" sets the limit from the last valid reading, in the base unit (none: nothing) */
    {
        meter_reset();
        sensor_to("");
        dmm_func = 2;
        dmm_vsel = 1;
        meter_menu_to(2);
        deckey(14);
        CHECK(sen.alarm == AL_ABOVE && sen_dirty == 1 && MM.menu.sel == 2 && mm_menu()->nrows == 15, "40.17d Limit alarm right: %u, dirty %u, row %u", sen.alarm, sen_dirty,
              MM.menu.sel);
        deckey(14);
        deckey(14);
        CHECK(sen.alarm == AL_OUTSIDE && mm_menu()->nrows == 17, "40.17d ... Outside: %u", sen.alarm);
        deckey(14);
        CHECK(sen.alarm == AL_OFF, "40.17d ... round to Off: %u", sen.alarm);
        deckey(13);
        CHECK(sen.alarm == AL_OUTSIDE && MM.menu.sel == 2, "40.17d ... left from Off: %u", sen.alarm);
        sen_command("HI 5");
        meter_menu_to(4);                                /* "  High = reading", with no reading yet */
        deckey(14);
        CHECK(!strcmp(sen.hi, "5"), "40.17d no reading, no limit: '%s'", sen.hi);
        settle("1.710", " V");
        feed("1.710", " V", 300);
        meter_menu_to(4);
        sen_dirty = 0;
        deckey(14);
        CHECK(!strcmp(sen.hi, "1.71") && sen_dirty == 1, "40.17d High = reading at 1.710 V: '%s', dirty %u", sen.hi, sen_dirty);
        meter_menu_to(6);
        deckey(14);
        CHECK(!strcmp(sen.lo, "1.71"), "40.17d Low = reading: '%s'", sen.lo);
        meter_reset();                                   /* a temperature: in its unit */
        sensor_to("TC");
        sen_command("ALARM ABOVE");
        dmm_vsel = 0;
        settle("4.136", " mV");
        feed("4.136", " mV", 300);
        meter_menu_to(7);
        deckey(14);
        CHECK(!strcmp(sen.hi, tc_text(TC_K, 4136, 25)), "40.17d High = reading of a thermocouple: '%s', wanted '%s'", sen.hi, tc_text(TC_K, 4136, 25));
        meter_reset();                                   /* Scale's rows: right opens the pad, Back closes it, nothing changes */
        sensor_to("SCALE");
        sen_command("M 2");
        meter_menu_to(2);
        sen_dirty = 0;
        deckey(14);
        CHECK(kp_where() == KP_METER && kp.key == SK_M, "40.17d right on m: the pad %u, key %u", kp_where(), kp.key);
        deckey(8);
        deckey(13);
        meter_menu_to(4);
        deckey(14);
        deckey(8);
        CHECK(!strcmp(sen.m, "2") && !sen.su[0] && !sen_dirty && kp_where() == KP_CLOSED && MM.menu.sel == 4, "40.17d m and Unit unchanged: '%s' '%s', dirty %u",
              sen.m, sen.su, sen_dirty);
        dmm_vsel = 1;
        sensor_to("");
    }
    /* 40.18a (plan2, task 3) the alarm: a valid reading beyond a limit puts the reading and the bar in the alert
     * colour and a filled badge in the header ("ALARM >1.5 V"); back inside, as before; Below: "<"; OL is no alarm */
    {
        int col = -1;
        meter_reset();
        sensor_to("");
        sen_command("HI 1.5");
        sen_command("LO 1.3");
        sen_command("ALARM ABOVE");
        dmm_func = 2;
        dmm_vsel = 1;
        settle("1.710", " V");
        feed("1.710", " V", 300);
        mfb = meter_frame();
        CHECK(MM.alarm == 1 && !strcmp(big_text(mfb, &col), "1.710") && col == MM_C_ALERT && fb_pixel(mfb, MM_BAR_X + 1, MM_BAR_Y + 3) == MM_C_ALERT &&
                  text_anywhere("ALARM >1.5 V") && layout_faults("40.18a") == 0,
              "40.18a above 1.5 V at 1.710 V: state %u, colour %d, bar %d, badge %d", MM.alarm, col, fb_pixel(mfb, MM_BAR_X + 1, MM_BAR_Y + 3), text_anywhere("ALARM >1.5 V"));
        feed("1.234", " V", 300);
        mfb = meter_frame();
        CHECK(MM.alarm == 0 && !strcmp(big_text(mfb, &col), "1.234") && col == MM_C_TEXT && fb_pixel(mfb, MM_BAR_X + 1, MM_BAR_Y + 3) == MM_C_GOOD &&
                  !text_anywhere("ALARM >1.5 V"),
              "40.18a back inside: state %u, colour %d", MM.alarm, col);
        sen_command("ALARM BELOW");
        feed("1.234", " V", 300);
        mfb = meter_frame();
        CHECK(MM.alarm == 2 && text_anywhere("ALARM <1.3 V"), "40.18a below 1.3 V at 1.234 V: state %u", MM.alarm);
        feed("OL", "", 300);
        mfb = meter_frame();
        CHECK(MM.alarm == 0 && !text_anywhere("ALARM <1.3 V"), "40.18a OL is no alarm: state %u", MM.alarm);
        sen_command("ALARM OUTSIDE");                    /* a thermocouple: in its unit, the badge with the ring */
        sen_command("TC");
        sen_command("HI 100");
        dmm_vsel = 0;
        settle("4.136", " mV");
        feed("4.136", " mV", 300);
        mfb = meter_frame();
        CHECK(MM.alarm == 1 && text_anywhere("ALARM >100 "), "40.18a a thermocouple at 125 C over 100: state %u", MM.alarm);   /* (the ring and C after it) */
        dmm_vsel = 1;
    }

    /* 40.18a' a capacitance: its limits are in nF (as the log and the app have it); "= reading" gives nF too */
    {
        meter_reset();
        sensor_to("");
        sen_command("HI 2000");
        sen_command("ALARM ABOVE");
        dmm_func = 4;
        settle("2.345", "uF");
        feed("2.345", "uF", 300);
        CHECK(MM.alarm == 1 && MM.base == MM_F, "40.18a' 2.345 uF above 2000 nF: state %u, base %u", MM.alarm, MM.base);
        sen_command("HI 3000");
        feed("2.345", "uF", 300);
        CHECK(MM.alarm == 0, "40.18a' ... not above 3000 nF: state %u", MM.alarm);
        meter_menu_to(4);
        deckey(14);
        CHECK(!strcmp(sen.hi, "2345"), "40.18a' High = reading of 2.345 uF: '%s' (nF)", sen.hi);
        dmm_func = 2;
        sensor_to("");
    }

    /* 40.18b the beep: about 0.1 s once a second while a limit is broken (the buzzer, FPGA 0xAB), whatever the key-click
     * setting; none while inside; off at once when the multimeter is left */
    {
        meter_reset();
        sensor_to("");
        sen_command("HI 1.5");
        sen_command("ALARM ABOVE");
        dmm_func = 2;
        dmm_vsel = 1;
        settle("1.710", " V");
        buzz_state = 0;
        n_buzz_on = 0;
        {
            unsigned d0 = delay_total, on_between = 0;
            for (int k = 0; k < 60; k++) {
                feed("1.710", " V", 50);
                on_between += buzz_state != 0;
            }
            CHECK(n_buzz_on >= 2 && n_buzz_on <= 4 && !on_between && delay_total - d0 == 100u * n_buzz_on,
                  "40.18b 3 s beyond the limit: %u beeps, the buzzer on between passes %u times, %u ms waited", n_buzz_on, on_between, delay_total - d0);
        }
        meter_reset();
        sensor_to("");
        settle("1.234", " V");
        n_buzz_writes = 0;
        for (int k = 0; k < 60; k++)
            feed("1.234", " V", 50);
        CHECK(!n_buzz_writes, "40.18b no alarm: %u buzzer writes", n_buzz_writes);
    }

    /* 40.18c the alarm's settings keep the numbers: its mode and limits are no new quantity (no new statistics, trend or
     * log head), but they are written to the file and the screen shows them */
    {
        unsigned g;
        meter_reset();
        sensor_to("");
        dmm_func = 2;
        dmm_vsel = 1;
        settle("1.710", " V");
        for (int k = 0; k < 3; k++)
            feed("1.710", " V", 300);
        g = sen_gen;
        sen_command("ALARM ABOVE");
        sen_command("HI 1.5");
        CHECK(sen_dirty == 2, "40.18c a limit set: to be written, dirty %u", sen_dirty);
        feed("1.710", " V", 300);
        CHECK(sen_gen == g && MM.n == 4 && MM.alarm == 1, "40.18c a limit set: gen %u -> %u, n %u, state %u", g, sen_gen, MM.n, MM.alarm);
        meter_menu_to(4);                                /* "  High = reading" */
        deckey(14);
        feed("1.710", " V", 300);
        CHECK(sen_gen == g && MM.n == 5 && !strcmp(sen.hi, "1.71") && MM.alarm == 0, "40.18c High = reading: gen %u -> %u, n %u, '%s', state %u", g, sen_gen, MM.n, sen.hi,
              MM.alarm);
        sen_command("TC");
        CHECK(sen_gen != g, "40.18c the sensor is a new quantity: gen %u", sen_gen);
        sensor_to("");
    }

    /* 40.18d the limits in the trend: a dashed line in the alert colour where a limit lies inside the plotted range */
    {
        unsigned red = 0;
        struct box tr = {MM_TR_X0 + 1, MM_TR_Y0 + 1, MM_TR_X1 - 1, MM_TR_Y1 - 1};
        meter_reset();
        sensor_to("");
        sen_command("HI 1.5");
        sen_command("ALARM ABOVE");
        dmm_func = 2;
        dmm_vsel = 1;
        settle("1.000", " V");
        for (int k = 0; k < 40; k++)
            feed(k & 1 ? "1.000" : "2.000", " V", 300);
        mfb = meter_frame();
        colour_box(mfb, MM_C_ALERT, tr, &red);
        CHECK(red >= 60, "40.18d a limit inside the trend: %u pixels of the alert colour", red);
        sen_command("HI 50");
        mfb = meter_frame();
        red = 0;
        colour_box(mfb, MM_C_ALERT, tr, &red);
        CHECK(red == 0, "40.18d a limit outside it: %u pixels", red);
        sensor_to("");
    }
    /* 40.19 (the final review of delivery 2a) */
    {
        int64_t micro;
        uint8_t dec;
        int col = -1;
        /* a: a small negative reading converts exactly (its low word as unsigned lost the last 7 bits as a float) */
        sen_defaults(&sen);
        CHECK(sen_scaled(-5000ll, -3, -3, &micro, &dec) && micro == -5000000 && dec == 3, "40.19a -5.000: %lld, dec %u", (long long)micro, dec);
        CHECK(sen_scaled(-123ll, -3, -3, &micro, &dec) && micro == -123000 && dec == 3, "40.19a -0.123: %lld, dec %u", (long long)micro, dec);
        /* b: a reading equal to a limit is not beyond it; negative limits */
        strcpy(sen.hi, "130");
        strcpy(sen.lo, "-5.1");
        sen.alarm = AL_OUTSIDE;
        CHECK(!sen_alarm(130000, -3) && sen_alarm(130001, -3) == 1 && !sen_alarm(-5000, -3) && !sen_alarm(-5100, -3) && sen_alarm(-5101, -3) == 2,
              "40.19b at the limits: %d %d %d %d %d", sen_alarm(130000, -3), sen_alarm(130001, -3), sen_alarm(-5000, -3), sen_alarm(-5100, -3), sen_alarm(-5101, -3));
        strcpy(sen.lo, "0");
        CHECK(sen_alarm(-100, -3) == 2 && !sen_alarm(0, -3), "40.19b -0.1 below 0: %d", sen_alarm(-100, -3));
        strcpy(sen.hi, "1.71");
        CHECK(!sen_alarm(1710000000ll, -9) && sen_alarm(1710000001ll, -9) == 1, "40.19b 1.710 V against 1.71: %d", sen_alarm(1710000000ll, -9));
        sen_defaults(&sen);
        /* c: "= reading" on a steady reading: the reading as shown equals the limit - no alarm (a thermocouple has more
         * digits inside than the screen shows) */
        meter_reset();
        sensor_to("TC");
        sen_command("ALARM ABOVE");
        dmm_vsel = 0;
        settle("4.136", " mV");
        feed("4.136", " mV", 300);
        meter_menu_to(7);
        deckey(14);
        feed("4.136", " mV", 300);
        feed("4.136", " mV", 300);
        CHECK(!strcmp(sen.hi, tc_text(TC_K, 4136, 25)) && MM.alarm == 0, "40.19c High = reading, steady: '%s', state %u", sen.hi, MM.alarm);
        dmm_vsel = 1;
        /* d: a Scale value from 10^7 on has a 'k' the large digits do not have: the reading is drawn small, whole */
        meter_reset();
        sensor_to("SCALE");
        sen_command("M 10000000");
        dmm_func = 2;
        settle("1.710", " V");
        feed("1.710", " V", 300);
        mfb = meter_frame();
        CHECK(!big_text(mfb, &col)[0] && text_anywhere("17100k"), "40.19d 17 100 000: big '%s', small %d", big_text(mfb, 0), text_anywhere("17100k"));
        /* e: Hold, then the alarm off or a limit moved: the state follows at once (no new reading needed) */
        meter_reset();
        sensor_to("");
        sen_command("HI 1.5");
        sen_command("ALARM ABOVE");
        settle("1.710", " V");
        feed("1.710", " V", 300);
        dmm_hold = 1;
        feed("1.710", " V", 300);
        sen_command("HI 2");
        feed("1.710", " V", 300);
        CHECK(MM.alarm == 0, "40.19e a limit moved during Hold: state %u", MM.alarm);
        sen_command("HI 1.5");
        feed("1.710", " V", 300);
        CHECK(MM.alarm == 1, "40.19e ... back: state %u", MM.alarm);
        sen_command("ALARM OFF");
        n_buzz_on = 0;
        for (int k = 0; k < 30; k++)
            feed("1.710", " V", 100);
        CHECK(MM.alarm == 0 && !n_buzz_on, "40.19e the alarm off during Hold: state %u, %u beeps", MM.alarm, n_buzz_on);
        dmm_hold = 0;
        /* f: no decimals the input does not resolve: 4.000 mA in 4-20 mA to % is 0.000, not float noise */
        meter_reset();
        sensor_to("SCALE");
        sen_command("M 6250");
        sen_command("B -25");
        dmm_func = 7;
        dmm_asel = 1;
        settle("4.000", "mA");
        feed("4.000", "mA", 300);
        mfb = meter_frame();
        CHECK(!strcmp(big_text(mfb, 0), "0.000"), "40.19f 4.000 mA: '%s'", big_text(mfb, 0));
        feed("14.000", "mA", 300);
        mfb = meter_frame();
        CHECK(!strcmp(big_text(mfb, 0), "62.50"), "40.19f 14.000 mA: '%s'", big_text(mfb, 0));
        dmm_func = 2;
        dmm_asel = 2;
        /* g: the longest head line (10 s, 13-character m and b, a 4-character unit) and a row of large values are
         * written whole: a line longer than the buffer goes out in pieces */
        meter_reset();
        theme_loaded = 0xFF;
        sensor_to("SCALE");
        sen_command("M 123456789.123");
        sen_command("B 123456789.123");
        sen_command("SU abcd");
        mm_set_opts((mm_opts() & ~3u) | 1u);
        {
            uint32_t sig_keep;
            settle("1.710", " V");
            sig_keep = MM.sig;
            S.logging = 1;
            sys_pass(250);
            CHECK(strstr(log_text, "# DMM log, one row per 10 s, scale 123456789.123x + 123456789.123 abcd\r\nt_s,") != 0, "40.19g the long head: '%.120s'", log_text);
            (void)sig_keep;
        }
        S.logging = 0;
        log_toggled();
        sys_pass(30);
        mm_set_opts(mm_opts() & ~3u);
        meter_reset();
        theme_loaded = 0xFF;
        sensor_to("SCALE");
        sen_command("M 100000");
        settle("1.710", " V");
        S.logging = 1;
        sys_pass(250);
        for (int k = 0; k < 6; k++)
            feed("1.710", " V", 250);
        CHECK(strstr(last_row(), ",171000.000000,171000.000000,171000.000000,,,1.710000,V") != 0, "40.19g a long row: '%s'", last_row());
        S.logging = 0;
        log_toggled();
        sys_pass(30);
        sensor_to("");
    }
    /* 40.20 (plan3, task 1) RTD, dB, 4-20 mA in sensor.c: their settings (file keys, commands, words), the RTD's
     * temperature (IEC 60751: PT100 / PT1000), dB (dBV, or dBm against a load), the loop's percent */
    {
        static char t[512];
        struct sen_set a, b2;
        int32_t mc, mdb;
        int64_t micro;
        uint8_t dec;
        sen_defaults(&a);
        CHECK(a.rtd == 0 && a.ref == 0 && a.ma0 == 4000 && a.ma100 == 20000, "40.20 the defaults: rtd %u ref %u %u %u", a.rtd, a.ref, (unsigned)a.ma0, (unsigned)a.ma100);
        a.kind = SEN_LOOP;
        a.rtd = 1;
        a.ref = 5;
        a.ma0 = 0;
        a.ma100 = 10000;
        sen_text(&a, t, sizeof t);
        CHECK(strstr(t, "sensor=loop\r\n") && strstr(t, "rtd=1000\r\nref=v\r\nma0=0.000\r\nma100=10.000\r\n") && sen_parse(t, (unsigned)strlen(t), &b2) && sen_equal(&a, &b2),
              "40.20 the new keys' round trip: '%s'", t);
        CHECK(!sen_parse("rtd=500\r\n", 9, &b2) && b2.rtd == 0 && !sen_parse("ref=10\r\n", 8, &b2) && b2.ref == 0 && !sen_parse("ma0=60\r\n", 8, &b2) && b2.ma0 == 4000,
              "40.20 bad values keep their defaults");
        {
            static const struct { const char *w; int ok; } c[] = {
                {"RTD", 1}, {"PT 1000", 1}, {"DB", 1}, {"REF 50", 1}, {"REF v", 1}, {"LOOP", 1}, {"MA0 0", 1}, {"MA100 10.5", 1},
                {"PT 500", 0}, {"PT", 0}, {"REF 10", 0}, {"REF", 0}, {"MA0 50.001", 0}, {"MA0 -1", 0}, {"MA100 1.2345", 0}, {"LOOPS", 0},
            };
            sen_defaults(&sen);
            for (unsigned i = 0; i < sizeof c / sizeof c[0]; i++)
                CHECK(sen_command(c[i].w) == c[i].ok, "40.20 command '%s': wanted %d", c[i].w, c[i].ok);
            CHECK(sen.kind == SEN_LOOP && sen.rtd == 1 && sen.ref == 5 && sen.ma0 == 0 && sen.ma100 == 10500, "40.20 after the commands: %u %u %u %u %u", sen.kind, sen.rtd,
                  sen.ref, (unsigned)sen.ma0, (unsigned)sen.ma100);
        }
        /* the RTD: IEC 60751 table values (R in mOhm -> m C), within 5 m C; outside -200 .. 850 C: none */
        {
            static const struct { unsigned type; int64_t mohm; int32_t mc; } r[] = {
                {0, 100000, 0}, {0, 138506, 100000}, {0, 18520, -200000}, {0, 390481, 850000}, {0, 80306, -50000}, {0, 119397, 50000},
                {0, 247092, 400000}, {1, 1385055, 100000}, {1, 1000000, 0}, {1, 803063, -50000},
            };
            for (unsigned i = 0; i < sizeof r / sizeof r[0]; i++) {
                int ok = sen_rtd_temp(r[i].type, r[i].mohm, &mc);
                CHECK(ok && mc >= r[i].mc - 5 && mc <= r[i].mc + 5, "40.20 RTD %s at %lld mOhm: %d, %d m C, wanted %d", r[i].type ? "PT1000" : "PT100",
                      (long long)r[i].mohm, ok, (int)mc, (int)r[i].mc);
            }
            CHECK(!sen_rtd_temp(0, 18000, &mc) && !sen_rtd_temp(0, 400000, &mc) && !sen_rtd_temp(1, 4000000, &mc), "40.20 RTD outside its range");
        }
        /* dB: dBV and dBm (600, 50, 75, 8, 4 Ohm), in m dB, within 1 m dB; 0 V none */
        {
            static const struct { int64_t nv; unsigned ref; int32_t mdb; } d[] = {
                {1000000000, 5, 0}, {100000000, 5, -20000}, {10000000000ll, 5, 20000}, {774597000, 0, 0}, {1000000000, 0, 2218},
                {223607000, 1, 0}, {1000000000, 3, 20969}, {1000000000, 4, 23979}, {1000000000, 2, 11249}, {1000, 5, -120000},
            };
            for (unsigned i = 0; i < sizeof d / sizeof d[0]; i++) {
                int ok = sen_db(d[i].nv, d[i].ref, &mdb);
                CHECK(ok && mdb >= d[i].mdb - 1 && mdb <= d[i].mdb + 1, "40.20 dB of %lld nV, ref %u: %d, %d m dB, wanted %d", (long long)d[i].nv, d[i].ref, ok, (int)mdb,
                      (int)d[i].mdb);
            }
            CHECK(!sen_db(0, 0, &mdb) && !sen_db(-5, 5, &mdb), "40.20 dB of 0 V: none");
        }
        /* 4-20 mA: % with four significant digits, no decimal finer than the input (12.000 mA: 1 uA = 0.00625 %) */
        sen_defaults(&sen);
        CHECK(sen_loop(12000000ll, -6, &micro, &dec) && micro == 50000000 && dec == 2, "40.20 12 mA: %lld, dec %u", (long long)micro, dec);
        CHECK(sen_loop(4000000ll, -6, &micro, &dec) && micro == 0 && dec == 3, "40.20 4 mA: %lld, dec %u", (long long)micro, dec);
        CHECK(sen_loop(20000000ll, -6, &micro, &dec) && micro == 100000000 && dec == 1, "40.20 20 mA: %lld, dec %u", (long long)micro, dec);
        CHECK(sen_loop(3000000ll, -6, &micro, &dec) && micro == -6250000 && dec == 3, "40.20 3 mA: %lld, dec %u", (long long)micro, dec);
        sen.ma100 = sen.ma0;
        CHECK(!sen_loop(12000000ll, -6, &micro, &dec), "40.20 equal points: none");
        sen_defaults(&sen);
    }
    /* 40.21a (plan3, task 2) RTD, dB, 4-20 mA on the meter: the quantity, its unit, the tag, the setting small at the
     * left; each in its function */
    {
        static const struct { const char *cmd, *cmd2; uint8_t func, vsel, asel; const char *v, *u, *want, *unit, *tag; uint8_t base; } c[] = {
            {"RTD", "", 5, 1, 2, "138.51", " \xCE\xA9", "100.0", "C", "PT100", MM_T},
            {"RTD", "PT 1000", 5, 1, 2, "1.3851", "k\xCE\xA9", "100.0", "C", "PT1000", MM_T},
            {"DB", "", 1, 1, 2, "1.0000", " V", "2.22", "dBm", "dBm", MM_DB},
            {"DB", "REF V", 1, 0, 2, "100.00", "mV", "-20.00", "dBV", "dBV", MM_DB},
            {"LOOP", "", 7, 1, 1, "12.000", "mA", "50.00", "%", "4-20", MM_U},
        };
        for (unsigned i = 0; i < sizeof c / sizeof c[0]; i++) {
            int col = -1;
            meter_reset();
            sensor_to(c[i].cmd);
            if (c[i].cmd2[0])
                sen_command(c[i].cmd2);
            dmm_func = c[i].func;
            dmm_vsel = c[i].vsel;
            dmm_asel = c[i].asel;
            settle(c[i].v, c[i].u);
            feed(c[i].v, c[i].u, 300);
            mfb = meter_frame();
            for (unsigned k = 0; k < n_draws && k < MAXD; k++)
                if (!strncmp(drawn[k], c[i].tag, strlen(c[i].tag)) && drawn_y[k] < MM_HDR_H)
                    col = drawn_col[k];
            CHECK(!strcmp(big_text(mfb, 0), c[i].want) && MM.base == c[i].base && MM.n == 1 && col == MM_C_WARN && (c[i].base == MM_T || strstr(text_at(MM_UNIT_X, MM_UNIT_Y), c[i].unit)) &&
                      layout_faults("40.21a") == 0,
                  "40.21a %s %s at %s%s: big '%s', base %u, n %u, tag colour %d, unit '%s'", c[i].cmd, c[i].cmd2, c[i].v, c[i].u, big_text(mfb, 0), MM.base, MM.n, col,
                  text_at(MM_UNIT_X, MM_UNIT_Y));
        }
        /* 0 V in dB, and an RTD beyond 850 C: OL */
        meter_reset();
        sensor_to("DB");
        dmm_func = 1;
        dmm_vsel = 1;
        settle("0.0000", " V");
        feed("0.0000", " V", 300);
        mfb = meter_frame();
        CHECK(!strcmp(big_text(mfb, 0), "OL"), "40.21a 0 V in dB: '%s'", big_text(mfb, 0));
        /* the wrong function: the note says which one */
        meter_reset();
        sensor_to("RTD");
        dmm_func = 2;
        settle("1.000", " V");
        feed("1.000", " V", 300);
        mfb = meter_frame();
        CHECK(text_anywhere("RTD:") && text_anywhere("set Ohm"), "40.21a an RTD in DC V says: set Ohm");
        sensor_to("LOOP");
        feed("1.000", " V", 300);
        mfb = meter_frame();
        CHECK(text_anywhere("4-20 mA:") && text_anywhere("set DC A"), "40.21a 4-20 mA in DC V says: set DC A");
        dmm_func = 2;
        dmm_vsel = 1;
        dmm_asel = 2;
        sensor_to("");
    }

    /* 40.21b the list: RTD's Type and Unit, dB's Reference, 4-20 mA's points (shown); the keys */
    {
        static const struct { const char *cmd; unsigned rows; const char *lab[3], *val[3]; } c[] = {
            {"RTD", 15, {"  Type", "  Unit", "Limit alarm"}, {"PT100", "\1C", "Off"}},
            {"DB", 14, {"  Reference", "Limit alarm", "Voltage warning"}, {"dBm 600 Ohm", "Off", "<off>"}},
            {"LOOP", 18, {"  Range low", "  Range high", "  Unit"}, {"0 >", "100 >", "% >"}},
        };
        for (unsigned i = 0; i < 3; i++) {
            const menu_def_t *d;
            meter_reset();
            sensor_to(c[i].cmd);
            d = mm_menu();
            CHECK(d->nrows == c[i].rows, "40.21b %s: %u rows", c[i].cmd, d->nrows);
            for (unsigned k = 0; k < 3 && c[i].lab[k][0]; k++)
                CHECK(!strcmp(d->label(2 + k), c[i].lab[k]) && !strcmp(lv(d, 2 + k), c[i].val[k]), "40.21b %s row %u: '%s' '%s'", c[i].cmd, 2 + k, d->label(2 + k),
                      lv(d, 2 + k));
            for (unsigned r = 0; r < d->nrows; r++)
                CHECK(lv(d, r)[0] == '<' || f_text_width(d->label(r), 0) + text_w(lv(d, r), 0) + 8 <= 162, "40.21b %s row %u '%s' '%s' is too wide", c[i].cmd, r,
                      d->label(r), lv(d, r));
        }
        meter_reset();
        sensor_to("RTD");
        meter_menu_to(2);
        deckey(14);
        CHECK(sen.rtd == 1 && sen_dirty == 1, "40.21b Type right: PT1000 %u", sen.rtd);
        deckey(14);
        CHECK(sen.rtd == 0, "40.21b ... round: %u", sen.rtd);
        sensor_to("DB");
        meter_menu_to(2);
        deckey(13);
        CHECK(sen.ref == 5, "40.21b Reference left from 600 Ohm: dBV %u", sen.ref);
        deckey(14);
        deckey(14);
        CHECK(sen.ref == 1, "40.21b ... right twice: 50 Ohm %u", sen.ref);
        sensor_to("LOOP");
        meter_menu_to(2);
        sen_dirty = 0;
        deckey(14);
        CHECK(sen.ma0 == 4000 && !sen_dirty, "40.21b the 0 %% point is shown, not changed: %u", (unsigned)sen.ma0);
        sensor_to("");
    }

    /* 40.21c the log's head names each; `:DEC? S` says whether the alarm is tripped */
    {
        static const struct { const char *cmd; uint8_t func, vsel, asel; const char *v, *u, *head; } c[] = {
            {"RTD", 5, 1, 2, "138.51", " \xCE\xA9", ", RTD PT100\r\n"},
            {"DB", 1, 1, 2, "1.0000", " V", ", dBm 600 Ohm\r\n"},
            {"LOOP", 7, 1, 1, "12.000", "mA", ", 4-20 mA 4 .. 20 mA\r\n"},
        };
        for (unsigned i = 0; i < 3; i++) {
            meter_reset();
            theme_loaded = 0xFF;
            sensor_to(c[i].cmd);
            dmm_func = c[i].func;
            dmm_vsel = c[i].vsel;
            dmm_asel = c[i].asel;
            settle(c[i].v, c[i].u);
            S.logging = 1;
            sys_pass(250);
            CHECK(strstr(log_text, c[i].head) != 0, "40.21c the head for %s: '%.90s'", c[i].cmd, log_text);
            S.logging = 0;
            log_toggled();
            sys_pass(30);
        }
        meter_reset();
        sensor_to("");
        f_mode = 2;
        f_set_meter = 0;
        dmm_func = 2;
        dmm_vsel = 1;
        dmm_asel = 2;
        sen_command("HI 1.5");
        sen_command("ALARM ABOVE");
        settle("1.710", " V");
        feed("1.710", " V", 300);
        CHECK(strstr(mq_arg("S"), " trip=1 "), "40.21c `:DEC? S` with the alarm tripped: '%s'", mq_arg("S"));
        sensor_to("");
    }
    /* 40.22 (plan3, task 3) a change of the meter's settings not yet written (made on the scope: 3 s later) when an
     * update or a restart is asked for: written first, while the scope is still the command device */
    for (int k = 0; k < 2; k++) {
        struct sen_set c;
        unsigned w0;
        meter_reset();
        theme_loaded = 0xFF;
        meter_file = "sensor=off\r\n";
        sensor_to("");
        decode_task(2);
        c = sen;
        c.cj = 30;
        sen_set(&c, 1);
        w0 = n_meter_writes;
        n_reboot = 0;
        set(k ? "REBOOT" : "UPDATE");
        decode_task(2);
        CHECK(n_meter_writes == w0 + 1 && strstr(meter_file_w, "cj=30\r\n") && !sen_dirty, "40.22 %s with a change not yet written: %u writes, dirty %u", k ? "REBOOT" : "UPDATE",
              n_meter_writes - w0, sen_dirty);
        S.hunt = HUNT_OFF;
    }
    sensor_to("");
    /* 40.21d (the mutation check) each sensor fits its own function only (`:DEC? S` fits=); the RTD's limits are in
     * degrees; a reference out of range makes the settings the defaults */
    {
        static const struct { const char *cmd; uint8_t func, vsel; int fits; } c[] = {
            {"RTD", 5, 1, 1}, {"RTD", 2, 1, 0}, {"RTD", 6, 1, 0}, {"DB", 1, 1, 1}, {"DB", 2, 1, 0}, {"LOOP", 7, 1, 1},
            {"LOOP", 6, 1, 0}, {"LOOP", 2, 1, 0},
        };
        meter_reset();
        f_mode = 2;
        f_set_meter = 0;
        for (unsigned i = 0; i < sizeof c / sizeof c[0]; i++) {
            sensor_to(c[i].cmd);
            dmm_func = c[i].func;
            dmm_vsel = c[i].vsel;
            CHECK(strstr(mq_arg("S"), c[i].fits ? " fits=1 " : " fits=0 ") != 0, "40.21d %s in function %u: '%s'", c[i].cmd, c[i].func, mq_arg("S"));
        }
        meter_reset();
        sensor_to("RTD");
        sen_command("HI 130");
        sen_command("ALARM ABOVE");
        dmm_func = 5;
        mm_ready();
        {
            const menu_def_t *d = mm_menu();
            CHECK(!strcmp(d->label(5), "  High") && !strcmp(lv(d, 5), "130 \1C >"), "40.21d the RTD's high limit: '%s' '%s'", d->label(5), lv(d, 5));
        }
        sen.ref = 9;
        sen.kind = SEN_DB;
        sen_ready();
        CHECK(sen.kind == SEN_OFF && sen.ref == 0, "40.21d a reference out of range: the defaults (%u %u)", sen.kind, sen.ref);
        dmm_func = 2;
        dmm_vsel = 1;
        sensor_to("");
    }
    /* 40.23 (the review of delivery 2b) */
    {
        int32_t mc;
        /* a: an RTD's resistance beyond 850 C has no temperature: OL, never a made-up one (a PT1000 read as PT100) */
        CHECK(!sen_rtd_temp(0, 1090000, &mc) && !sen_rtd_temp(0, 1863000, &mc) && !sen_rtd_temp(0, 9300000, &mc) && !sen_rtd_temp(1, 93000000, &mc) &&
                  !sen_rtd_temp(0, 761700, &mc) && !sen_rtd_temp(0, 0, &mc),
              "40.23a high resistances: no temperature");
        {
            unsigned got = 0;
            for (int64_t mohm = 1000000; mohm < 10000000; mohm += 1000)
                got += (unsigned)sen_rtd_temp(0, mohm, &mc);
            CHECK(!got, "40.23a 1 .. 10 kOhm on a PT100: %u temperatures", got);
        }
        /* b: the charge counter (DC A) adds up the meter's current, also with 4-20 mA or Scale on: 12 mA for 36 s */
        meter_reset();
        sensor_to("LOOP");
        dmm_func = 7;
        dmm_asel = 1;
        settle("12.000", "mA");
        for (int k = 0; k < 120; k++)
            feed("12.000", "mA", 300);
        {
            int64_t uah = mm_div(MM.charge, 3600000000u);
            CHECK(uah >= 118 && uah <= 122, "40.23b 12 mA for 36 s with 4-20 mA on: %lld uAh, wanted 120", (long long)uah);
        }
        /* c: a row ended by a change of the unit (dBm -> dBV) is written in its own unit */
        meter_reset();
        theme_loaded = 0xFF;
        sensor_to("DB");
        dmm_func = 1;
        dmm_vsel = 1;
        dmm_asel = 2;
        settle("1.0000", " V");
        S.logging = 1;
        sys_pass(250);
        for (int k = 0; k < 5; k++)
            feed("1.0000", " V", 250);
        feed("1.0000", " V", 150);
        sen_command("REF V");
        feed("1.0000", " V", 300);
        {
            const char *row = strstr(log_text, ",dBm,");
            CHECK(row != 0 && strstr(log_text, "2.218,2.218,2.218,dBm,") != 0 && !strstr(log_text, "2.218,2.218,2.218,dBV,"), "40.23c the dBm row: '%s'",
                  log_text + (strlen(log_text) > 300 ? strlen(log_text) - 300 : 0));
        }
        S.logging = 0;
        log_toggled();
        sys_pass(30);
        /* d: the RTD's own reading at the left has its unit: Ohm */
        meter_reset();
        sensor_to("RTD");
        dmm_func = 5;
        settle("138.51", " \xCE\xA9");
        feed("138.51", " \xCE\xA9", 300);
        mfb = meter_frame();
        CHECK(text_anywhere("138.51 Ohm"), "40.23d the RTD's own reading: 138.51 Ohm");
        dmm_func = 2;
        dmm_asel = 2;
        sensor_to("");
    }
    /* 40.24 (the user 2026-12-05: "it closes and stalls when I pick between sensors", "you send to the stock while also
     * doing the new") the meter screen's keys are its own: the arrows never reach OWON's handler, Back only while the
     * list is closed; a tap that comes and goes while the screen is painted is kept; the list stays open until Back */
    {
        unsigned d0;
        meter_reset();
        sensor_to("");
        dmm_func = 2;
        dmm_vsel = 1;
        settle("1.234", " V");
        d0 = n_dmm_keys;
        tap(12);                                         /* opens the list */
        tap(12);                                         /* Sensor */
        tap(14);                                         /* Thermocouple */
        tap(13);                                         /* back to Off */
        CHECK((MM.menu.flags & MENU_OPEN) && MM.menu.sel == 1 && sen.kind == SEN_OFF && n_dmm_keys == d0,
              "40.24a the arrows: list %s, row %u, sensor %u, %u to OWON's handler", MM.menu.flags & MENU_OPEN ? "open" : "closed", MM.menu.sel, sen.kind,
              n_dmm_keys - d0);
        tap(8);
        CHECK(!(MM.menu.flags & MENU_OPEN) && n_dmm_keys == d0, "40.24b Back with the list open: list %s, %u to OWON's handler",
              MM.menu.flags & MENU_OPEN ? "open" : "closed", n_dmm_keys - d0);
        tap(8);
        CHECK(n_dmm_keys == d0 + 1, "40.24b Back with the list closed: OWON's (%u)", n_dmm_keys - d0);
        /* a tap inside a pass: down at a sample while the screen is painted, up before meter_tick looks */
        tap(12);
        tap(12);
        CHECK((MM.menu.flags & MENU_OPEN) && MM.menu.sel == 1, "40.24c the list on Sensor: row %u", MM.menu.sel);
        f_key_raw = key_code[14];
        meter_keys_poll();
        f_key_raw = 0x3FF;
        sys_pass(30);
        sys_pass(30);
        CHECK(sen.kind == SEN_TC && (MM.menu.flags & MENU_OPEN), "40.24c a tap seen only while painting: sensor %u", sen.kind);
        f_key_raw = key_code[14];                        /* ... held across meter_tick: one step, not two */
        meter_keys_poll();
        sys_pass(30);
        f_key_raw = 0x3FF;
        meter_keys_poll();
        sys_pass(30);
        sys_pass(30);
        CHECK(sen.kind == SEN_CLAMP, "40.24c a press seen by both: one step (sensor %u)", sen.kind);
        /* the list stays open past the Menu Time (10 s here) until Back */
        wait_ms(15000);
        CHECK((MM.menu.flags & MENU_OPEN) && MM.menu.sel == 1, "40.24d 15 s without a key: list %s", MM.menu.flags & MENU_OPEN ? "open" : "closed");
        tap(8);
        sensor_to("");
    }
    /* 40.25 (the user 2026-12-05: "make sure that what happened in multimeter cant happen in scope") scope mode: an open
     * list's arrows and Back never reach OWON's handler; a list key tapped inside a long pass (a decode, the frame's
     * push) is kept and handed to the key task as a remote key; one the key task saw too counts once */
    {
        memset(&S, 0, sizeof S);
        f_ms = 2000000;
        decode_menu_enter(0);
        menus_reset();
        f_set_menus = 0;
        f_mode = 0;
        f_stopped = 0;
        tap(17);
        CHECK(sm_shown(&S.menu) == SM_TRIGGER && S.menu.sel == 0, "40.25 the Trigger list: %d", sm_shown(&S.menu));
        n_keys = 0;
        tap(12);
        tap(12);
        tap(11);
        CHECK(sm_shown(&S.menu) == SM_TRIGGER && S.menu.sel == 1 && n_keys == 0, "40.25a arrows in the list: row %u, %u to OWON's handler", S.menu.sel, n_keys);
        f_key_raw = key_code[12];                        /* down and up again inside a long pass */
        key_sample();
        f_key_raw = 0x3FF;
        key_sample();
        sys_pass(30);
        sys_pass(30);
        CHECK(S.menu.sel == 2 && n_keys == 0, "40.25b a tap seen only during a long pass: row %u, %u to OWON's handler", S.menu.sel, n_keys);
        tap(12);
        CHECK(S.menu.sel == 3, "40.25c a tap the key task saw too: one step (row %u)", S.menu.sel);
        tap(8);
        CHECK(!sm_shown(&S.menu) && n_keys == 0, "40.25a Back: list %d, %u to OWON's handler", sm_shown(&S.menu), n_keys);
        f_mode = 2;                                      /* the multimeter samples its own keys (meter_keys_poll): not this */
        sys_pass(30);
        f_key_raw = key_code[12];
        key_sample();
        f_key_raw = 0x3FF;
        key_sample();
        CHECK(!ks_tap && !ks_kb, "40.25d the scope's sampler in multimeter mode: tap %u, key %u", ks_tap, ks_kb);
    }
    /* 40.26 (the user 2026-12-05 on step35: "when in strip it can skip several menu entries, 3-4 even") with strips a
     * frame takes 0.25 .. 0.37 s, and a held arrow stepped every 0.1 s after 0.6 s: rows went by between two frames, and
     * a press held while the slow screen caught up repeated. A held arrow's next step waits until the last one is on
     * the screen; the first repeat counts from when the first step was seen. */
    {
        uint32_t t;
        unsigned sel, shown, steps = 0, jump = 0, n;
        memset(&S, 0, sizeof S);
        f_ms = 2000000;
        decode_menu_enter(0);
        menus_reset();
        strips_set(1);
        f_stopped = 0;
        render_ms = 60;                                  /* the dry pass and four strips: a frame of 0.3 s */
        phys_key = 17;
        strip_sys_pass();
        phys_key = 0;
        for (int i = 0; i < 12; i++)
            strip_sys_pass();
        n = sm_def(SM_TRIGGER)->nrows;
        CHECK(sm_shown(&S.menu) == SM_TRIGGER && S.menu.sel == 0 && strip_on() && HEAD->n_frames, "40.26 the Trigger list with strips: %d row %u, strips %d, %u frames",
              sm_shown(&S.menu), S.menu.sel, strip_on(), HEAD->n_frames);
        phys_key = 12;                                   /* a press of 0.7 s: one row */
        for (t = f_ms; f_ms - t < 700;)
            strip_sys_pass();
        phys_key = 0;
        for (int i = 0; i < 6; i++)
            strip_sys_pass();
        CHECK(S.menu.sel == 1, "40.26a a press of 0.7 s with strips: row %u", S.menu.sel);
        phys_key = 12;                                   /* held 3 s: no frame shows more than one row moved */
        shown = sel = S.menu.sel;
        for (t = f_ms; f_ms - t < 3000;) {
            unsigned frames = HEAD->n_frames;
            strip_sys_pass();
            steps += (S.menu.sel + n - sel) % n;
            sel = S.menu.sel;
            if (HEAD->n_frames != frames) {
                if ((sel + n - shown) % n > 1)
                    jump++;
                shown = sel;
            }
        }
        phys_key = 0;
        for (int i = 0; i < 6; i++)
            strip_sys_pass();
        CHECK(!jump && steps >= 3, "40.26b held 3 s with strips: %u steps, %u frames that skipped rows", steps, jump);
        render_ms = 0;
        tap(8);
        strips_set(0);
    }
    memcpy(dmm_digits, big_keep, sizeof dmm_digits);
    sensor_to("");
    meter_reset();
}

/* ---- section 41: the multimeter's reading on the scope screen (step 38, fw/meter.c meter_scope_*) ---- */
static void ms_reset(void)                               /* scope mode as after a start: the meter board off, not listened to */
{
    meter_reset();                                       /* (the meter's blocks and readings as a start leaves them) */
    menus_reset();
    f_mode = 0;
    f_factory_menu = 0;
    f_usart_ctl0 = f_dmm_timer = 0;
    f_dmm_power = 0;
    n_dmm_start = n_dmm_step = n_step_bad = n_usart_on = n_usart_off = n_dmm_click = n_dmm_alive = 0;
    dmm_cmds[0] = 0;
    ms_pend = 0;
    delay_total = 0;
    sensor_to("");
}

static int ms_at(const char *s, int y)                   /* x of the text s drawn at y by the last drawing, -1 = none */
{
    for (unsigned k = 0; k < MAXD && k < n_draws; k++)
        if (drawn_y[k] == y && !strcmp(drawn[k], s))
            return drawn_x[k];
    return -1;
}

static int ms_col(const char *s)                         /* ... its colour */
{
    for (unsigned k = 0; k < MAXD && k < n_draws; k++)
        if (!strcmp(drawn[k], s))
            return drawn_col[k];
    return -1;
}

static void ms_frame(const char *v, const char *u)       /* the chip's next frame: the stock step of the next pass takes it */
{
    snprintf(ms_pend_v, sizeof ms_pend_v, "%s", v);
    snprintf(ms_pend_u, sizeof ms_pend_u, "%s", u);
    ms_pend = 1;
}

static void section41(void)
{
    printf("section 41\n");
    /* 41.1 the setting: scope=off|on in the file, after the alarm (no new quantity: the numbers go on), the words of
     * `:DEC? S`, the command SCOPE ON|OFF; a value that is neither is the default */
    {
        static char t[512];
        struct sen_set a, b;
        uint8_t gen;
        unsigned n;
        sen_defaults(&a);
        CHECK(a.scope == 0, "41.1 the default: scope %u", a.scope);
        a.scope = 1;
        n = sen_text(&a, t, sizeof t);
        CHECK(n == strlen(t) && strstr(t, "\r\nlo=0\r\nscope=on\r\nhv=") && !strcmp(t + n - 9, "hvac=30\r\n"), "41.1 the file: '%s'", t);
        memset(&b, 0x55, sizeof b);
        CHECK(sen_parse(t, n, &b) && b.scope == 1, "41.1 the file read back: scope %u", b.scope);
        CHECK(!sen_parse("scope=maybe\n", 12, &b) && b.scope == 0, "41.1 a bad value: scope %u", b.scope);
        CHECK(sen_parse("SCOPE = ON\n", 11, &b) && b.scope == 1, "41.1 by hand: scope %u", b.scope);
        sensor_to("");
        gen = sen_gen;
        CHECK(sen_command("SCOPE ON") && sen.scope == 1 && sen_gen == gen && sen_dirty == 2, "41.1 the command: scope %u, gen %u -> %u, dirty %u", sen.scope,
              gen, sen_gen, sen_dirty);
        *sen_words(t) = 0;
        CHECK(strstr(t, " lo=0 scope=on hv=") && !strcmp(t + strlen(t) - 8, " hvac=30"), "41.1 the words: '%s'", t);
        CHECK(!sen_command("SCOPE") && !sen_command("SCOPE 2") && sen.scope == 1, "41.1 near misses: scope %u", sen.scope);
        CHECK(sen_command("scope off") && sen.scope == 0, "41.1 off again: scope %u", sen.scope);
        sen.scope = 7;
        sen_ready();
        CHECK(sen.scope == 0 && sen.uva == SEN_UVA_DEF, "41.1 a value out of range: the defaults (scope %u)", sen.scope);
    }

    /* 41.2 the tick in scope mode. Off: nothing. On: listening, the stock start once (the timer was 0), the timer kept,
     * the stock step on every pass with the mode byte 2 for its call only; a frame is one sample (the first two after a
     * new function left out). A mode switch turned listening off: on again, no start; the 5 minutes over: the start
     * again. Off: not listening any more. Multimeter mode and the factory state: nothing of this. */
    {
        static const char *const v[5] = {"12.000", "12.000", "12.310", "12.620", "12.470"};
        unsigned n, m;
        ms_reset();
        sys_pass(30);
        CHECK(!n_dmm_step && !n_dmm_start && !n_usart_on && !n_usart_off && !f_usart_ctl0 && f_mode == 0, "41.2a off: %u steps, %u starts, %u on %u off",
              n_dmm_step, n_dmm_start, n_usart_on, n_usart_off);
        sensor_to("SCOPE ON");
        sys_pass(30);
        CHECK(n_usart_on == 1 && (f_usart_ctl0 & 0x20) && n_dmm_start == 1 && (f_dmm_power & 1) && f_dmm_timer == 300000 && n_dmm_step == 1 && !n_step_bad &&
              f_mode == 0 && !strcmp(dmm_cmds, "start c0 "), "41.2b on: %u on, ctl0 %X, %u starts, power %u, timer %u, %u steps (%u bad), mode %u, '%s'",
              n_usart_on, (unsigned)f_usart_ctl0, n_dmm_start, f_dmm_power, (unsigned)f_dmm_timer, n_dmm_step, n_step_bad, f_mode, dmm_cmds);
        for (int i = 0; i < 5; i++)
            sys_pass(30);
        CHECK(n_usart_on == 1 && n_dmm_start == 1 && n_dmm_step == 6 && !n_step_bad && f_mode == 0, "41.2c on: %u on, %u starts, %u steps (%u bad)", n_usart_on,
              n_dmm_start, n_dmm_step, n_step_bad);
        for (int i = 0; i < 5; i++) {
            ms_frame(v[i], " V");
            sys_pass(300);
        }
        CHECK(MM.n == 3 && MM.min == 12310000000ll && MM.max == 12620000000ll && MM.last == 12470000000ll && !dmm_frame && !strcmp(MM.val, "12.470"),
              "41.2d readings: n %u, min %lld max %lld last %lld, frame %u, '%s'", MM.n, (long long)MM.min, (long long)MM.max, (long long)MM.last,
              (unsigned)dmm_frame, MM.val);
        f_usart_ctl0 = 0;                                /* the Mode key went round: the stock switch turned listening off */
        sys_pass(30);
        CHECK(n_usart_on == 2 && (f_usart_ctl0 & 0x20) && n_dmm_start == 1, "41.2e after a mode switch: %u on, %u starts", n_usart_on, n_dmm_start);
        f_usart_ctl0 = 0;                                /* ... and back after more than 5 min: the display task switched the board off */
        f_dmm_timer = 0;
        f_dmm_power = 0;
        sys_pass(30);
        CHECK(n_usart_on == 3 && n_dmm_start == 2 && (f_dmm_power & 1) && MM.n == 3, "41.2f the 5 minutes over: %u on, %u starts, power %u, n %u", n_usart_on,
              n_dmm_start, f_dmm_power, MM.n);
        sen_command("SCOPE OFF");
        n = n_dmm_step;
        sys_pass(30);
        sys_pass(30);
        CHECK(n_usart_off == 1 && !(f_usart_ctl0 & 0x20) && n_dmm_step == n && f_mode == 0, "41.2g off: %u off, ctl0 %X, %u steps", n_usart_off,
              (unsigned)f_usart_ctl0, n_dmm_step - n);
        sen_command("SCOPE ON");
        f_factory_menu = 1;
        sys_pass(30);
        CHECK(n_dmm_step == n && !(f_usart_ctl0 & 0x20), "41.2h the factory state: %u steps, ctl0 %X", n_dmm_step - n, (unsigned)f_usart_ctl0);
        f_factory_menu = 0;
        f_mode = 2;                                      /* multimeter mode: the stock main loop's own step, the stock switch's listening */
        f_menu_cur = 7;
        f_usart_ctl0 = 0x20;
        m = n_usart_off;
        sys_pass(30);
        CHECK(n_dmm_step == n && n_usart_off == m && (f_usart_ctl0 & 0x20) && f_mode == 2, "41.2i multimeter mode: %u steps, %u off", n_dmm_step - n,
              n_usart_off - m);
    }

    /* 41.3 the Measure list's first row "Multimeter" opens the MULTIMETER list; Back returns to it. Its rows: Show on
     * screen, then the meter's own (greyed while Show is off), then the METER list's sensor and alarm rows and Reset
     * statistics. Function steps through the eight functions in both directions with the stock soft keys' commands
     * (a configuration, SELECT; the click after Ohm and Cap.; the stock wait after it, the step on the pass's tick); Input, Range, Hold,
     * Relative as the stock keys of multimeter mode */
    {
        static const char *const lab[10] = {"Show on screen", "Function", "Input", "Range", "Hold", "Relative", "Sensor", "Limit alarm", "Voltage warning",
                                            "Reset statistics"};
        static const struct { int key; const char *cmds, *after; } fn[16] = {
            {14, "b0 ", "AC V"}, {14, "c2 ", "DC A"}, {14, "b0 ", "AC A"}, {14, "c5 ", "Ohm"}, {14, "b0 ", "Cont."}, {14, "b0 ", "Diode"},
            {14, "c6 ", "Cap."}, {14, "c0 ", "DC V"}, {13, "c6 ", "Cap."}, {13, "c5 b0 b0 ", "Diode"}, {13, "b0 b0 ", "Cont."}, {13, "b0 b0 ", "Ohm"},
            {13, "c2 b0 ", "AC A"}, {13, "b0 ", "DC A"}, {13, "c0 b0 ", "AC V"}, {13, "b0 ", "DC V"}};
        const menu_def_t *m = sm_def(SM_MEASURE), *f;
        unsigned clicks = 0, steps;
        ms_reset();
        menu_pass(15, 30);
        CHECK(sm_shown(&S.menu) == SM_MEASURE && S.menu.sel == 0 && !strcmp(m->label(0), "Multimeter") && !strcmp(lv(m, 0), "Off >") && m->nrows == 9 &&
              drawn_is("1/9"), "41.3a the Measure list: %d, sel %u, '%s' '%s', %u rows", sm_shown(&S.menu), S.menu.sel, m->label(0), lv(m, 0), m->nrows);
        menu_pass(14, 30);
        f = sm_def(SM_METER);
        CHECK(sm_shown(&S.menu) == SM_METER && S.menu.sel == 0 && !strcmp(title_drawn(), "MULTIMETER") && f->nrows == 10 && drawn_is("1/10"),
              "41.3b right on it: list %d, sel %u, title '%s', %u rows", sm_shown(&S.menu), S.menu.sel, title_drawn(), f->nrows);
        for (unsigned r = 0; r < 10; r++)
            CHECK(!strcmp(f->label(r), lab[r]), "41.3b row %u is '%s'", r, f->label(r));
        CHECK(!strcmp(lv(f, 0), "<off>") && !strcmp(lv(f, 1), "~-") && !strcmp(lv(f, 3), "~-") && !strcmp(lv(f, 4), "~<off>") && !strcmp(lv(f, 6), "Off") &&
              !strcmp(lv(f, 9), ">"), "41.3c off: %s | %s | %s | %s | %s | %s", lv(f, 0), lv(f, 1), lv(f, 3), lv(f, 4), lv(f, 6), lv(f, 9));
        S.menu.sel = 1;
        menu_pass(14, 30);
        CHECK(!dmm_cmds[0] && !strcmp(note_drawn(), "Show on screen is off"), "41.3c Function while off: '%s', notice '%s'", dmm_cmds, note_drawn());
        S.menu.sel = 0;
        menu_pass(14, 30);
        menu_pass(0, 30);
        CHECK(sen.scope == 1 && sen_dirty == 1 && !strcmp(lv(f, 0), "<on>") && n_dmm_start == 1 && !strcmp(lv(f, 1), "DC V") && !strcmp(lv(f, 2), "V") &&
              !strcmp(lv(f, 3), "Auto 20V") && !strcmp(lv(f, 4), "<off>") && !strcmp(lv(f, 5), "<off>"), "41.3d on: %u, dirty %u, start %u: %s | %s | %s | %s | %s",
              sen.scope, sen_dirty, n_dmm_start, lv(f, 1), lv(f, 2), lv(f, 3), lv(f, 4), lv(f, 5));
        S.menu.sel = 1;
        for (unsigned i = 0; i < 16; i++) {
            dmm_cmds[0] = 0;
            delay_total = 0;
            steps = n_dmm_step;
            n_dmm_click = 0;
            menu_pass(fn[i].key, 30);
            clicks += n_dmm_click;
            CHECK(!strcmp(dmm_cmds, fn[i].cmds) && !strcmp(lv(f, 1), fn[i].after) && delay_total >= 500 && n_dmm_step - steps == 1 && !n_step_bad && f_mode == 0,
                  "41.3e Function %u (%s): '%s' -> %s, %u ms, %u steps", i, fn[i].key == 14 ? "right" : "left", dmm_cmds, lv(f, 1), delay_total, n_dmm_step - steps);
        }
        CHECK(clicks == 4, "41.3e the clicks after Ohm and Cap. (from another group): %u", clicks);
        S.menu.sel = 2;                                  /* Input */
        dmm_cmds[0] = 0;
        menu_pass(14, 30);
        CHECK(!strcmp(dmm_cmds, "c1 ") && !strcmp(lv(f, 2), "mV") && !strcmp(lv(f, 1), "DC V") && !strcmp(lv(f, 3), "~200mV"), "41.3f Input in DC V: '%s' %s %s %s",
              dmm_cmds, lv(f, 2), lv(f, 1), lv(f, 3));
        dmm_cmds[0] = 0;
        menu_pass(13, 30);
        CHECK(!strcmp(dmm_cmds, "c0 ") && !strcmp(lv(f, 2), "V"), "41.3f and back: '%s' %s", dmm_cmds, lv(f, 2));
        dmm_func = 1;
        dmm_cmds[0] = 0;
        menu_pass(14, 30);
        CHECK(!strcmp(dmm_cmds, "c1 b0 ") && !strcmp(lv(f, 2), "mV") && !strcmp(lv(f, 1), "AC V"), "41.3f Input in AC V: '%s' %s %s", dmm_cmds, lv(f, 2), lv(f, 1));
        dmm_func = 7;
        dmm_range = 0;                                   /* (the parser reports 200mA in mA) */
        dmm_cmds[0] = 0;
        menu_pass(14, 30);
        CHECK(!strcmp(dmm_cmds, "c3 ") && !strcmp(lv(f, 2), "mA") && !strcmp(lv(f, 3), "~200mA"), "41.3f Input in DC A: '%s' %s %s", dmm_cmds, lv(f, 2), lv(f, 3));
        dmm_func = 3;
        dmm_cmds[0] = 0;
        menu_pass(14, 30);
        CHECK(!dmm_cmds[0] && !strcmp(lv(f, 2), "~-") && !strcmp(lv(f, 3), "~-") && !strcmp(note_drawn(), "Only in V and A"), "41.3f Input in Diode: '%s' %s %s '%s'",
              dmm_cmds, lv(f, 2), lv(f, 3), note_drawn());
        dmm_func = 2;                                    /* Range: right = the next range (manual), left = Auto */
        dmm_vsel = 1;
        dmm_auto = 1;
        dmm_range = 2;
        S.menu.sel = 3;
        dmm_cmds[0] = 0;
        menu_pass(14, 30);
        CHECK(!strcmp(dmm_cmds, "b3 ") && !strcmp(lv(f, 3), "200V"), "41.3g Range right: '%s' %s", dmm_cmds, lv(f, 3));
        dmm_cmds[0] = 0;
        menu_pass(13, 30);
        CHECK(!strcmp(dmm_cmds, "b6 ") && !strcmp(lv(f, 3), "Auto 200V"), "41.3g Range left: '%s' %s", dmm_cmds, lv(f, 3));
        dmm_func = 5;
        dmm_range = 3;
        CHECK(!strcmp(lv(f, 3), "Auto 200k Ohm"), "41.3g Range in Ohm: %s", lv(f, 3));
        dmm_func = 2;
        S.menu.sel = 5;                                  /* Relative, then Hold: Relative is not during Hold, nor in AC */
        dmm_cmds[0] = 0;
        menu_pass(14, 30);
        CHECK(!strcmp(dmm_cmds, "b2 ") && !strcmp(lv(f, 5), "<on>"), "41.3h Relative: '%s' %s", dmm_cmds, lv(f, 5));
        dmm_cmds[0] = 0;
        menu_pass(14, 30);
        CHECK(!strcmp(dmm_cmds, "b2 ") && !strcmp(lv(f, 5), "<off>"), "41.3h Relative off: '%s' %s", dmm_cmds, lv(f, 5));
        S.menu.sel = 4;
        dmm_cmds[0] = 0;
        menu_pass(14, 30);
        CHECK(!strcmp(dmm_cmds, "b1 ") && dmm_hold == 1 && !strcmp(lv(f, 4), "<on>") && !strcmp(lv(f, 5), "~<off>"), "41.3h Hold: '%s' %u %s %s", dmm_cmds,
              dmm_hold, lv(f, 4), lv(f, 5));
        S.menu.sel = 5;
        dmm_cmds[0] = 0;
        menu_pass(14, 30);
        CHECK(!dmm_cmds[0] && !strcmp(note_drawn(), "Not during Hold"), "41.3h Relative during Hold: '%s' '%s'", dmm_cmds, note_drawn());
        S.menu.sel = 4;
        menu_pass(14, 30);
        CHECK(dmm_hold == 0 && !strcmp(lv(f, 4), "<off>"), "41.3h Hold off: %u", dmm_hold);
        dmm_func = 1;
        S.menu.sel = 5;
        dmm_cmds[0] = 0;
        menu_pass(14, 30);
        CHECK(!dmm_cmds[0] && !strcmp(lv(f, 5), "~<off>") && !strcmp(note_drawn(), "Not in AC"), "41.3h Relative in AC: '%s' %s '%s'", dmm_cmds, lv(f, 5),
              note_drawn());
        dmm_func = 2;
        S.menu.sel = 6;                                  /* the METER list's rows: a thermocouple adds its three */
        menu_pass(14, 30);
        f = sm_def(SM_METER);                            /* (one definition per number of rows, in flash) */
        CHECK(sen.kind == SEN_TC && f->nrows == 13 && !strcmp(f->label(7), "  Type") && !strcmp(f->label(10), "Limit alarm") &&
              !strcmp(f->label(12), "Reset statistics") && !strcmp(lv(f, 7), "K"), "41.3i Sensor: kind %u, %u rows, '%s' '%s' '%s' %s", sen.kind, f->nrows,
              f->label(7), f->label(10), f->label(12), lv(f, 7));
        menu_pass(13, 30);
        f = sm_def(SM_METER);
        CHECK(sen.kind == SEN_OFF && f->nrows == 10, "41.3i Sensor off: %u, %u rows", sen.kind, f->nrows);
        MM.n = 5;
        S.menu.sel = 9;
        menu_pass(14, 30);
        CHECK(MM.n == 0, "41.3i Reset statistics: n %u", MM.n);
        menu_pass(8, 30);
        CHECK(sm_shown(&S.menu) == SM_MEASURE && S.menu.sel == 0 && !strcmp(lv(m, 0), "On >") && !strcmp(title_drawn(), "MEASURE"), "41.3j Back: list %d, sel %u, %s",
              sm_shown(&S.menu), S.menu.sel, lv(m, 0));
        menu_pass(8, 30);
        CHECK(!sm_shown(&S.menu), "41.3j Back again: list %d", sm_shown(&S.menu));
    }

    /* 41.4 the line on the plot's bottom edge: the function, the reading and its unit, MIN and MAX. Above a decoder's
     * line when there is one; the stock messages go above it (draw_ours' result). The reading red while the alarm is
     * tripped; HOLD; a clamp's current and its factor. A side list open: the function and the reading left of it; Menu
     * style = Full: none. Off: none */
    {
        static const char *const v[5] = {"12.000", "12.000", "12.310", "12.620", "12.470"};
        uint8_t *fb = FW_FB;
        int y;
        ms_reset();
        sensor_to("SCOPE ON");
        sys_pass(30);
        for (int i = 0; i < 5; i++) {
            ms_frame(v[i], " V");
            sys_pass(300);
        }
        n_draws = 0;
        y = draw_ours(fb);
        CHECK(y == Y_LAST - DY && ms_at("DC V", Y_LAST) == 8 && ms_col("DC V") == 6 && ms_at("12.470", Y_LAST) > 40 && ms_col("12.470") == 1 &&
              ms_at("V", Y_LAST) > ms_at("12.470", Y_LAST) && ms_at("MIN", Y_LAST) > ms_at("V", Y_LAST) && ms_at("12.310", Y_LAST) > ms_at("MIN", Y_LAST) &&
              ms_at("MAX", Y_LAST) > ms_at("12.310", Y_LAST) && ms_at("12.620", Y_LAST) > ms_at("MAX", Y_LAST) && ms_at("12.620", Y_LAST) + 42 <= 316,
              "41.4a the line: y %d; DC V at %d (colour %d), 12.470 at %d, V %d, MIN %d %d, MAX %d %d", y, ms_at("DC V", Y_LAST), ms_col("DC V"),
              ms_at("12.470", Y_LAST), ms_at("V", Y_LAST), ms_at("MIN", Y_LAST), ms_at("12.310", Y_LAST), ms_at("MAX", Y_LAST), ms_at("12.620", Y_LAST));
        S.place = PLACE_BOTTOM;                          /* a decoder's line (a status) at the edge: the reading above it */
        S.status = ST_NO_LEVELS;
        n_draws = 0;
        y = draw_ours(fb);
        CHECK(y == Y_LAST - 2 * DY && ms_at("No signal levels found", Y_LAST) == 8 && ms_at("DC V", Y_LAST - DY) == 8, "41.4b with a decoder's line: y %d, %d %d", y,
              ms_at("No signal levels found", Y_LAST), ms_at("DC V", Y_LAST - DY));
        S.status = ST_NONE;
        sen_command("ALARM ABOVE");                      /* the alarm: the reading red */
        sen_command("HI 12");
        ms_frame("12.470", " V");
        sys_pass(300);
        dmm_hold = 1;
        n_draws = 0;
        draw_ours(fb);
        CHECK(MM.alarm == 1 && ms_col("12.470") == 9 && ms_at("HOLD", Y_LAST) > ms_at("V", Y_LAST), "41.4c alarm %u: colour %d; HOLD at %d", MM.alarm, ms_col("12.470"),
              ms_at("HOLD", Y_LAST));
        dmm_hold = 0;
        sen_command("ALARM OFF");
        sen_command("CLAMP");                            /* a clamp at 10 mV/A on mV: its current, and its factor */
        dmm_vsel = 0;
        for (int i = 0; i < 3; i++) {
            ms_frame("32.14", " mV");
            sys_pass(300);
        }
        n_draws = 0;
        draw_ours(fb);
        CHECK(ms_at("DC mV", Y_LAST) == 8 && ms_at("3.214", Y_LAST) > 8 && ms_at("A", Y_LAST) > ms_at("3.214", Y_LAST) && ms_at("clamp 10 mV/A", Y_LAST) > ms_at("A", Y_LAST),
              "41.4d a clamp: %d %d %d %d", ms_at("DC mV", Y_LAST), ms_at("3.214", Y_LAST), ms_at("A", Y_LAST), ms_at("clamp 10 mV/A", Y_LAST));
        sen_command("OFF");
        dmm_vsel = 1;
        for (int i = 0; i < 3; i++) {
            ms_frame("12.470", " V");
            sys_pass(300);
        }
        menu_pass(15, 30);                               /* the Measure list (side): the function and the reading, left of it */
        n_draws = 0;
        y = draw_ours(fb);
        CHECK(y == Y_LAST && ms_at("DC V", Y_LAST) == 8 && ms_at("V", Y_LAST) > 8 && ms_at("V", Y_LAST) + 7 <= 136 && ms_at("MIN", Y_LAST) < 0 &&
              !strcmp(title_drawn(), "MEASURE"), "41.4e a side list: y %d, DC V %d, V %d, MIN %d", y, ms_at("DC V", Y_LAST), ms_at("V", Y_LAST), ms_at("MIN", Y_LAST));
        f_set_style = 1;
        n_draws = 0;
        draw_ours(fb);
        CHECK(ms_at("DC V", Y_LAST) < 0, "41.4f Menu style Full: DC V at %d", ms_at("DC V", Y_LAST));
        f_set_style = 0;
        menu_pass(8, 30);
        sen_command("SCOPE OFF");
        n_draws = 0;
        y = draw_ours(fb);
        CHECK(y == Y_LAST && ms_at("DC V", Y_LAST) < 0, "41.4g off: y %d, DC V at %d", y, ms_at("DC V", Y_LAST));
    }
    sensor_to("");
    meter_reset();
}

/* ---- section 42: typing values on the scope - the keypad (analysis/keypad_plan.md) ------------------------------- */

static void (*t42_press)(int key);
static void t42_tap_meter(int key) { tap(key); }
static void t42_tap_scope(int key) { menu_pass(key, 30); }

static int t42_find(char code, int *r, int *c)            /* the first cell of the key with this code on the open pad */
{
    int w = kp.key == SK_SUNIT ? KP_TXT_W : KP_NUM_W;
    for (int i = 0; i < 4; i++)
        for (int j = 0; j < w; j++)
            if ((kp.key == SK_SUNIT ? KP_TXT[i][j] : KP_NUM[i][j]) == code) {
                *r = i;
                *c = j;
                return 1;
            }
    return 0;
}

static void t42_to(char code)                              /* the cursor on that key, by the arrows */
{
    int r = 0, c = 0;
    if (!t42_find(code, &r, &c))
        return;
    for (int k = 0; k < 8 && (kp.at >> 4) != r; k++)
        t42_press((kp.at >> 4) < r ? 12 : 11);
    for (int k = 0; k < 16 && kp.at != (r << 4 | c); k++)
        t42_press(14);
}

static void t42_type(const char *s)                       /* each code typed with Save: digits, letters, '.', D(el), C(lear), S(ign), A(a), K (OK) */
{
    for (; *s; s++) {
        t42_to(*s);
        t42_press(10);
    }
}

/* Colour runs of the frame on the display (shown_fb), row by row in screen order and on from one row into the next:
 * the FPGA keeps the UI layer as such runs, about 8192 of them (2026-12-06, step 42: the frame's own first pixels
 * from there on). rows: from row y0, n rows; one_row: runs inside each row only (a row's first pixel starts one). */
static unsigned t42_runs(int y0, int n, int one_row)
{
    unsigned r = 0, prev = 99;
    for (int y = y0; y < y0 + n; y++)
        for (int x = 0; x < 320; x++) {
            unsigned v = (shown_fb[y * 160 + x / 2] >> (x & 1 ? 0 : 4)) & 15u;
            r += v != prev || (one_row && x == 0);
            prev = v;
        }
    return r;
}

static int t42_col_in(const char *s, int x0, int y0, int x1, int y1)   /* the colour of the text s drawn inside that box, -1 = none */
{
    for (unsigned k = 0; k < MAXD && k < n_draws; k++)
        if (!strcmp(drawn[k], s) && drawn_x[k] >= x0 && drawn_x[k] <= x1 && drawn_y[k] >= y0 && drawn_y[k] <= y1)
            return drawn_col[k];
    return -1;
}

static void section42(void)
{
    printf("section 42\n");
    char t[24];

    /* 42.1 sensor.c: a setting's value as the pad starts with it, and a text set as the file and the commands check it */
    sensor_to("SCALE");
    CHECK((sen_key_text(SK_M, t), !strcmp(t, "1")) && (sen_key_text(SK_MVA, t), !strcmp(t, "10")) && (sen_key_text(SK_MA0, t), !strcmp(t, "4")) &&
          (sen_key_text(SK_MA100, t), !strcmp(t, "20")) && (sen_key_text(SK_CJ, t), !strcmp(t, "25")) && (sen_key_text(SK_SUNIT, t), !t[0]) &&
          (sen_key_text(SK_HI, t), !strcmp(t, "0")), "42.1a the texts");
    sen.uva = 66700;
    sen.ma0 = 3500;
    CHECK((sen_key_text(SK_MVA, t), !strcmp(t, "66.7")) && (sen_key_text(SK_MA0, t), !strcmp(t, "3.5")), "42.1a 66.7 mV/A, 3.5 mA: '%s'", t);
    sensor_to("SCALE");
    CHECK(sen_key_set(SK_M, "6250") && !strcmp(sen.m, "6250") && sen_dirty == 1, "42.1b m = 6250: '%s', dirty %u", sen.m, sen_dirty);
    CHECK(!sen_key_set(SK_M, "1.") && !sen_key_set(SK_M, "") && !sen_key_set(SK_M, "-") && !sen_key_set(SK_M, "1.1234567") && !strcmp(sen.m, "6250"),
          "42.1b no values: m '%s'", sen.m);
    CHECK(sen_key_set(SK_B, "-25") && !strcmp(sen.b, "-25") && sen_key_set(SK_MVA, "66.7") && sen.uva == 66700 && !sen_key_set(SK_MVA, "0.05") &&
          !sen_key_set(SK_MVA, "10001") && sen_key_set(SK_MA100, "19.5") && sen.ma100 == 19500 && !sen_key_set(SK_MA0, "51") && sen_key_set(SK_CJ, "30") &&
          sen.cj == 30 && !sen_key_set(SK_CJ, "51") && sen_key_set(SK_SUNIT, "psi") && !strcmp(sen.su, "psi") && sen_key_set(SK_SUNIT, "") && !sen.su[0] &&
          sen_key_set(SK_SUNIT, "kPa2") && !sen_key_set(SK_SUNIT, "kPa22") && !sen_key_set(SK_SUNIT, "a b") && !strcmp(sen.su, "kPa2") && sen_key_set(SK_HI, "2.5") && !strcmp(sen.hi, "2.5"), "42.1c b, factor, 100 %%, cold junction, unit, high");
    CHECK(sizeof kp == 16, "42.1d the pad's state: %u bytes", (unsigned)sizeof kp);

    /* 42.2 multimeter mode: right on m opens the number pad with m's value; the first key replaces it; OK sets it */
    meter_reset();
    sensor_to("SCALE");
    settle("1.234", " V");
    t42_press = t42_tap_meter;
    meter_menu_to(2);
    CHECK(MM.menu.sel == 2 && !strcmp(MM_MENU.label(0), "Reset statistics") && !strcmp(mm_menu()->label(2), "  m") && !strcmp(lv(mm_menu(), 2), "1 >") &&
          !strcmp(lv(mm_menu(), 3), "0 >") && !strcmp(lv(mm_menu(), 4), "- >"), "42.2a the rows: '%s' '%s' '%s'", lv(mm_menu(), 2), lv(mm_menu(), 3), lv(mm_menu(), 4));
    tap(14);
    CHECK(kp_where() == KP_METER && kp.key == SK_M && !strcmp(kp.t, "1") && kp.fresh && kp.at == 0x11, "42.2b right on m: where %u, key %u, '%s', fresh %u, at %02x",
          kp_where(), kp.key, kp.t, kp.fresh, kp.at);
    meter_frame();
    CHECK(ms_at("m", KP_TITLE_Y) == KP_X0 + 6 && ms_at("1", KP_FIELD_Y) > 0 && text_anywhere("Del") && text_anywhere("+/-") && text_anywhere("OK") &&
          t42_col_in("5", KP_X0, KP_KEYS_Y, KP_X0 + KP_W, KP_HINT_Y) == 5 && t42_col_in("4", KP_X0, KP_KEYS_Y, KP_X0 + KP_W, KP_HINT_Y) == 1 &&
          text_anywhere(KP_HINT), "42.2c the pad drawn: title %d, field %d, '5' colour %d", ms_at("m", KP_TITLE_Y), ms_at("1", KP_FIELD_Y),
          t42_col_in("5", KP_X0, KP_KEYS_Y, KP_X0 + KP_W, KP_HINT_Y));
    CHECK(f_text_width(KP_HINT, 0) <= 162, "42.2c the hint is %u px", f_text_width(KP_HINT, 0));
    t42_type("6250");
    CHECK(!strcmp(kp.t, "6250") && !kp.fresh && kp_where() == KP_METER && !strcmp(sen.m, "1"), "42.2d typed: '%s', m still '%s'", kp.t, sen.m);
    meter_frame();
    CHECK(ms_at("6250", KP_FIELD_Y) > 0, "42.2d the field shows it");
    sen_dirty = 0;
    t42_type("K");
    CHECK(kp_where() == KP_CLOSED && !strcmp(sen.m, "6250") && sen_dirty == 1 && (MM.menu.flags & MENU_OPEN) && MM.menu.sel == 2 && !S.logging,
          "42.2e OK: '%s', dirty %u, list %s on %u", sen.m, sen_dirty, MM.menu.flags & MENU_OPEN ? "open" : "closed", MM.menu.sel);
    meter_frame();
    CHECK(meter_listed() && !text_anywhere("Del"), "42.2e the list again, no pad");

    /* 42.3 Back closes the pad without a change, the list stays; Del edits the old value; C clears it */
    meter_menu_to(3);                                    /* b */
    tap(14);
    t42_type("D5");
    CHECK(!strcmp(kp.t, "5"), "42.3a Del on the old value '0', then 5: '%s'", kp.t);
    tap(8);
    CHECK(kp_where() == KP_CLOSED && !strcmp(sen.b, "0") && (MM.menu.flags & MENU_OPEN) && MM.menu.sel == 3, "42.3b Back: b '%s', list %s", sen.b,
          MM.menu.flags & MENU_OPEN ? "open" : "closed");
    tap(14);
    t42_type("S2.5");
    CHECK(!strcmp(kp.t, "-2.5"), "42.3c sign on the old value, then 2.5: '%s'", kp.t);
    t42_type("S");
    CHECK(!strcmp(kp.t, "2.5"), "42.3c the sign off again: '%s'", kp.t);
    t42_type("S.");
    CHECK(!strcmp(kp.t, "-2.5"), "42.3c a second point is not typed: '%s'", kp.t);
    t42_type("K");
    CHECK(kp_where() == KP_CLOSED && !strcmp(sen.b, "-2.5"), "42.3d b = '%s'", sen.b);

    /* 42.4 OK on a text that is no value: the rule in red in the title, the pad stays; the next key takes it away */
    meter_menu_to(2);
    tap(14);
    t42_type("CK");
    CHECK(kp_where() == KP_METER && kp.bad && !strcmp(sen.m, "6250"), "42.4a empty: bad %u, m '%s'", kp.bad, sen.m);
    meter_frame();
    CHECK(ms_col("9 digits . 6 decimals") == MM_C_ALERT, "42.4a the rule in red: colour %d", ms_col("9 digits . 6 decimals"));
    t42_type("3");
    CHECK(!kp.bad && !strcmp(kp.t, "3"), "42.4b typed again: bad %u '%s'", kp.bad, kp.t);
    t42_type("K");
    CHECK(!strcmp(sen.m, "3"), "42.4b m '%s'", sen.m);
    {                                                    /* no more than 6 decimals, 9 digits before the point */
        tap(14);
        t42_type("C1.12345678");
        CHECK(!strcmp(kp.t, "1.123456"), "42.4c 6 decimals: '%s'", kp.t);
        t42_type("C1234567890");
        CHECK(!strcmp(kp.t, "123456789"), "42.4c 9 digits: '%s'", kp.t);
        tap(8);
    }

    /* 42.5 Factor: right opens the pad, left steps down (the user, 2026-12-06: "add the keyboard to the clamp/shunt");
     * Cold junction steps with left / right as before; Save opens the pad on both (and on every pad row); on any other
     * row Save is the log switch, as before */
    meter_reset();
    sensor_to("CLAMP");
    settle("1.234", " mV");
    meter_menu_to(2);                                    /* Factor */
    tap(13);
    CHECK(sen.uva == 1000 && kp_where() == KP_CLOSED, "42.5a left on Factor steps down: %u uV/A, pad %u", (unsigned)sen.uva, kp_where());
    tap(14);
    CHECK(kp_where() == KP_METER && kp.key == SK_MVA && !strcmp(kp.t, "1"), "42.5a right on Factor: the pad, '%s'", kp.t);
    tap(8);
    tap(10);
    CHECK(kp_where() == KP_METER && kp.key == SK_MVA && !strcmp(kp.t, "1") && !S.logging, "42.5b Save on Factor: '%s', logging %u", kp.t, S.logging);
    t42_type("66.7K");
    CHECK(kp_where() == KP_CLOSED && sen.uva == 66700, "42.5b 66.7 mV/A: %u", (unsigned)sen.uva);
    tap(10);
    t42_type("C0.05K");
    CHECK(kp_where() == KP_METER && kp.bad && sen.uva == 66700, "42.5c 0.05: bad %u", kp.bad);
    meter_frame();
    CHECK(text_anywhere("0.1 to 10000 mV/A") && text_anywhere("+/-"), "42.5c its rule");
    t42_type("S");
    CHECK(!strcmp(kp.t, "0.05"), "42.5c no sign for a factor: '%s'", kp.t);
    tap(8);
    sensor_to("TC");
    settle("4.136", " mV");
    meter_menu_to(3);                                    /* Cold junction */
    tap(13);
    CHECK(sen.cj == 24, "42.5d left on Cold junction: %u", sen.cj);
    tap(10);
    t42_type(".30");
    CHECK(!strcmp(kp.t, "30"), "42.5d no point for whole degrees: '%s'", kp.t);
    t42_type("K");
    CHECK(sen.cj == 30 && kp_where() == KP_CLOSED, "42.5d cold junction %u", sen.cj);
    meter_menu_to(0);
    tap(10);
    CHECK(S.logging && kp_where() == KP_CLOSED, "42.5e Save on Reset statistics: logging %u, pad %u", S.logging, kp_where());
    tap(10);
    CHECK(!S.logging, "42.5e and off");

    /* 42.6 the unit: the letters across the screen under the reading; Aa for capitals; OK */
    meter_reset();
    sensor_to("SCALE");
    settle("1.234", " V");
    meter_menu_to(4);                                    /* Unit */
    tap(14);
    CHECK(kp_where() == KP_METER && kp.key == SK_SUNIT && !kp.t[0] && kp.at == 0, "42.6a the letters: '%s', at %02x", kp.t, kp.at);
    meter_frame();
    {
        unsigned above = 0;                              /* the reading and the header stay above the letters */
        for (unsigned k = 0; k < MAXD && k < n_draws; k++)
            above += drawn_y[k] < KP_TXT_TOP_METER && strcmp(drawn[k], "METER") != 0;
        CHECK(ms_at("Unit", KP_TXT_TOP_METER + 4) == 6 && text_anywhere("Aa") && text_anywhere("z") && text_anywhere("%") && text_anywhere("OK") && above >= 3,
              "42.6b drawn from y %d: Unit at %d, %u texts above", KP_TXT_TOP_METER, ms_at("Unit", KP_TXT_TOP_METER + 4), above);
        /* ... in few colour runs (the FPGA's limit, t42_runs): a row through the keys above their labels changes colour
         * twice a key (gap, key), the selected key's frame two more times; the whole frame stays far below 8192 */
        unsigned row = t42_runs(KP_TXT_TOP_METER + 24 + 2, 1, 1), all = t42_runs(0, 240, 0);
        CHECK(row >= 26 && row <= 30 && all <= 4000, "42.6b' the letters' colour runs: %u in a row of keys, %u in the frame", row, all);
    }
    t42_type("kAp");
    t42_type("Aa");
    CHECK(!strcmp(kp.t, "kPa"), "42.6c capitals: '%s'", kp.t);
    t42_type("rr");
    CHECK(!strcmp(kp.t, "kPar"), "42.6c four at most: '%s'", kp.t);
    t42_type("DK");
    CHECK(kp_where() == KP_CLOSED && !strcmp(sen.su, "kPa"), "42.6d unit '%s'", sen.su);
    tap(14);
    t42_type("CK");
    CHECK(!sen.su[0], "42.6e an empty unit is none: '%s'", sen.su);

    /* 42.7 a held arrow moves on in the pad (left and right too, unlike a list's row); the pad closes with its list
     * (the multimeter left) */
    tap(14);                                             /* Unit again: the letters, from 'a' */
    phys_key = 14;
    wait_ms(990);
    phys_key = 0;
    wait_ms(60);
    CHECK(kp.at == HELD_STEPS, "42.7a right held 0.99 s: at %02x (expected %02x)", kp.at, HELD_STEPS);
    f_mode = 0;
    sys_pass(30);
    f_mode = 2;
    feed("1.234", " V", 30);
    CHECK(kp_where() == KP_CLOSED, "42.7b the multimeter left: pad %u", kp_where());

    /* 42.8 scope mode: the MULTIMETER list's m row opens the same pad; Save types; Back closes it and keeps the list;
     * another menu key closes it and opens its list */
    ms_reset();
    sensor_to("SCALE");
    t42_press = t42_tap_scope;
    menu_pass(15, 30);
    menu_pass(14, 30);
    S.menu.sel = 7;                                      /* Show, Function, Input, Range, Hold, Relative, Sensor, m */
    CHECK(sm_shown(&S.menu) == SM_METER && !strcmp(sm_def(SM_METER)->label(7), "  m") && !strcmp(lv(sm_def(SM_METER), 7), "1 >"), "42.8a the m row: '%s' '%s'",
          sm_def(SM_METER)->label(7), lv(sm_def(SM_METER), 7));
    menu_pass(14, 30);
    CHECK(kp_where() == KP_SCOPE && kp.key == SK_M && text_anywhere("OK") && text_anywhere("Del"), "42.8b right: where %u, key %u", kp_where(), kp.key);
    t42_type("7K");
    CHECK(kp_where() == KP_CLOSED && !strcmp(sen.m, "7") && sm_shown(&S.menu) == SM_METER && S.menu.sel == 7, "42.8c OK: m '%s', list %d on %u", sen.m,
          sm_shown(&S.menu), S.menu.sel);
    menu_pass(14, 30);
    menu_pass(8, 30);
    CHECK(kp_where() == KP_CLOSED && sm_shown(&S.menu) == SM_METER && !strcmp(sen.m, "7"), "42.8d Back: list %d", sm_shown(&S.menu));
    menu_pass(14, 30);
    menu_pass(6, 30);
    CHECK(kp_where() == KP_CLOSED && sm_shown(&S.menu) == SM_CHANNEL, "42.8e CH: pad %u, list %d", kp_where(), sm_shown(&S.menu));
    menu_pass(8, 30);
    menu_pass(15, 30);
    menu_pass(14, 30);
    S.menu.sel = 9;                                      /* Unit: the letters from y KP_TXT_TOP_SCOPE */
    menu_pass(14, 30);
    CHECK(kp_where() == KP_SCOPE && kp.key == SK_SUNIT && ms_at("Unit", KP_TXT_TOP_SCOPE + 4) == 6, "42.8f the letters in scope mode");
    t42_type("barK");
    CHECK(!strcmp(sen.su, "bar") && sm_shown(&S.menu) == SM_METER, "42.8f unit '%s'", sen.su);
    sensor_to("CLAMP");
    S.menu.sel = 7;                                      /* Factor: Save opens the pad, not the Save list */
    menu_pass(10, 30);
    CHECK(kp_where() == KP_SCOPE && kp.key == SK_MVA && sm_shown(&S.menu) == SM_METER, "42.8g Save on Factor: pad %u, list %d", kp_where(), sm_shown(&S.menu));
    menu_pass(8, 30);
    S.menu.sel = 0;
    menu_pass(10, 30);
    CHECK(kp_where() == KP_CLOSED && sm_shown(&S.menu) == SM_SAVE, "42.8h Save on another row: the Save list (%d)", sm_shown(&S.menu));
    menu_pass(8, 30);

    /* 42.9 :SNAP? in multimeter mode: the FPGA's read-back of the screen is not reliable there (NOTES 2026-11-30; the
     * user's garbled pictures, 2026-12-06), and the screen is all the MCU's own picture: the framebuffer in the colours
     * of the theme (index 0 and 2 black, 1 white, 3..15 the theme's), no FPGA register; in scope mode the read-back */
    {
        static uint8_t got[320 * 240 * 2 + 64];
        unsigned bad = 0, a5 = 0;
        f_mode = 2;
        f_set_theme = 1;                                 /* Matrix */
        for (unsigned i = 0; i < 38400; i++)
            FW_FB[i] = (uint8_t)(i * 7u);
        usb_tap = got;
        usb_tap_n = 0;
        usb_tap_max = sizeof got;
        n_fpga_writes = 0;
        delay_total = 0;
        f_scpi_query = 1;
        scpi_snap("");
        f_scpi_query = 0;
        usb_tap = 0;
        a5 = n_fpga_writes;
        for (unsigned i = 0; i < 76800 && usb_tap_n == 4 + 153600; i++) {
            unsigned idx = i & 1 ? FW_FB[i / 2] & 15u : FW_FB[i / 2] >> 4;
            unsigned want = idx == 1 ? 0xFFFFu : idx == 0 || idx == 2 ? 0u : PALETTE[1][idx - 3];
            bad += (got[4 + 2 * i] | got[5 + 2 * i] << 8) != want;
        }
        CHECK(usb_tap_n == 4 + 153600 && got[0] == 0 && got[1] == 0x58 && got[2] == 2 && !bad && !a5 && delay_total == 0,
              "42.9a multimeter mode: %u bytes, %u pixels wrong, %u read-back writes, %u ms", usb_tap_n, bad, a5, delay_total);
        f_mode = 0;
        delay_total = 0;
        f_scpi_query = 1;
        scpi_snap("");
        f_scpi_query = 0;
        CHECK(delay_total == 100 + 40 * 50, "42.9b scope mode: the read-back as before (%u ms)", delay_total);
        f_set_theme = 0;
    }
    sensor_to("");
    meter_reset();
}

/* ---- section 43: 4-20 mA in the sensor's own range and unit; the loop warning (NAMUR NE43) ------------------------
 * The user, 2026-12-06: "A with the loop warning, build it": the range in Scale's m, b and unit (m x % + b, one sensor
 * at a time), the rows Range low / Range high / Unit / Low current / High current, a LOOP LOW / LOOP HIGH badge below
 * 3.6 mA and above 21 mA when the currents are 4 and 20 mA. */
static void section43(void)
{
    printf("section 43\n");
    char t[24];
    uint8_t *mfb;

    /* 43.1 the range's two ends as text and as settings: m x % + b, the defaults 0 .. 100 */
    sensor_to("LOOP");
    CHECK((sen_key_text(SK_LOOP_LO, t), !strcmp(t, "0")) && (sen_key_text(SK_LOOP_HI, t), !strcmp(t, "100")), "43.1a the defaults: '%s'", t);
    sen_dirty = 0;
    CHECK(sen_key_set(SK_LOOP_HI, "10") && !strcmp(sen.m, "0.1") && !strcmp(sen.b, "0") && sen_dirty == 1, "43.1b 0 .. 10: m '%s' b '%s'", sen.m, sen.b);
    CHECK(sen_key_set(SK_LOOP_LO, "-50") && !strcmp(sen.m, "0.6") && !strcmp(sen.b, "-50"), "43.1c -50 .. 10: m '%s' b '%s'", sen.m, sen.b);
    CHECK(sen_key_set(SK_LOOP_HI, "150") && !strcmp(sen.m, "2") && !strcmp(sen.b, "-50") && (sen_key_text(SK_LOOP_HI, t), !strcmp(t, "150")) &&
          (sen_key_text(SK_LOOP_LO, t), !strcmp(t, "-50")), "43.1d -50 .. 150: m '%s' b '%s', high '%s'", sen.m, sen.b, t);
    CHECK(sen_key_set(SK_LOOP_LO, "0.5") && sen_key_set(SK_LOOP_HI, "2.25") && !strcmp(sen.m, "0.0175") && !strcmp(sen.b, "0.5") &&
          (sen_key_text(SK_LOOP_HI, t), !strcmp(t, "2.25")), "43.1e 0.5 .. 2.25: m '%s' b '%s'", sen.m, sen.b);
    CHECK(!sen_key_set(SK_LOOP_HI, "") && !sen_key_set(SK_LOOP_HI, "1.") && !strcmp(sen.m, "0.0175"), "43.1f no values");
    sen_command("M 999999999");
    sen_command("B 999999999");
    CHECK((sen_key_text(SK_LOOP_HI, t), strlen(t) <= SEN_NUM_MAX), "43.1g the longest high end fits the pad: '%s'", t);

    /* 43.2 the reading: 14 mA on 0 .. 10 bar is 6.250 bar; no unit: % as before */
    meter_reset();
    sensor_to("LOOP");
    sen_key_set(SK_LOOP_HI, "10");
    sen_key_set(SK_SUNIT, "bar");
    dmm_func = 7;
    dmm_asel = 1;
    settle("14.000", "mA");
    feed("14.000", "mA", 300);
    mfb = meter_frame();
    CHECK(!strcmp(big_text(mfb, 0), "6.250") && !strcmp(text_at(MM_UNIT_X, MM_UNIT_Y), "bar"), "43.2a 14 mA on 0 .. 10 bar: '%s' '%s'", big_text(mfb, 0),
          text_at(MM_UNIT_X, MM_UNIT_Y));
    meter_reset();
    sensor_to("LOOP");
    dmm_func = 7;
    dmm_asel = 1;
    settle("14.000", "mA");
    feed("14.000", "mA", 300);
    mfb = meter_frame();
    CHECK(!strcmp(big_text(mfb, 0), "62.50") && !strcmp(text_at(MM_UNIT_X, MM_UNIT_Y), "%"), "43.2b no range set: '%s' '%s'", big_text(mfb, 0),
          text_at(MM_UNIT_X, MM_UNIT_Y));

    /* 43.3 the rows, and the pad on them: Range high = 10 by keys */
    {
        static const char *const lab[5] = {"  Range low", "  Range high", "  Unit", "  Low current", "  High current"};
        static const char *const val[5] = {"0 >", "100 >", "% >", "4 mA >", "20 mA >"};
        const menu_def_t *d = mm_menu();
        CHECK(d->nrows == MR_ROWS + 5, "43.3a %u rows", d->nrows);
        for (unsigned k = 0; k < 5; k++)
            CHECK(!strcmp(d->label(2 + k), lab[k]) && !strcmp(lv(d, 2 + k), val[k]), "43.3a row %u: '%s' '%s'", 2 + k, d->label(2 + k), lv(d, 2 + k));
        for (unsigned r = 0; r < d->nrows; r++)
            CHECK(lv(d, r)[0] == '<' || f_text_width(d->label(r), 0) + text_w(lv(d, r), 0) + 8 <= 162, "43.3a row %u '%s' '%s' is too wide", r, d->label(r),
                  lv(d, r));
        t42_press = t42_tap_meter;
        meter_menu_to(3);
        tap(14);
        CHECK(kp_where() == KP_METER && kp.key == SK_LOOP_HI && !strcmp(kp.t, "100"), "43.3b right on Range high: the pad %u, key %u, '%s'", kp_where(),
              kp.key, kp.t);
        t42_type("10K");
        CHECK(kp_where() == KP_CLOSED && !strcmp(sen.m, "0.1") && !strcmp(sen.b, "0") && !strcmp(lv(mm_menu(), 3), "10 >"), "43.3c 10: m '%s', row '%s'",
              sen.m, lv(mm_menu(), 3));
        tap(14);
        t42_type("1.23456");
        CHECK(!strcmp(kp.t, "1.2345"), "43.3d four decimals for a range end: '%s'", kp.t);
        tap(8);
        meter_menu_to(4);                                /* Unit: "%" while there is none */
        tap(14);
        CHECK(kp_where() == KP_METER && kp.key == SK_SUNIT, "43.3e the unit's letters");
        tap(8);
    }

    /* 43.4 the loop warning: below 3.6 mA LOOP LOW, above 21 mA LOOP HIGH (red, in the header); only with the currents
     * 4 and 20 mA; none inside, none with another sensor */
    {
        static const struct { const char *v; const char *want; } c[] = {{"2.000", "LOOP LOW"}, {"3.590", "LOOP LOW"}, {"3.610", ""}, {"12.000", ""},
                                                                         {"20.990", ""}, {"21.010", "LOOP HIGH"}, {"0.000", "LOOP LOW"}};
        for (unsigned i = 0; i < sizeof c / sizeof c[0]; i++) {
            meter_reset();
            sensor_to("LOOP");
            dmm_func = 7;
            dmm_asel = 1;
            settle(c[i].v, "mA");
            feed(c[i].v, "mA", 300);
            mfb = meter_frame();
            CHECK(c[i].want[0] ? ms_col(c[i].want) == MM_C_BG && !text_anywhere(c[i].want[5] == 'L' ? "LOOP HIGH" : "LOOP LOW")
                               : !text_anywhere("LOOP LOW") && !text_anywhere("LOOP HIGH"),
                  "43.4a %s mA: '%s' %s", c[i].v, c[i].want, text_anywhere("LOOP LOW") ? "LOW" : text_anywhere("LOOP HIGH") ? "HIGH" : "none");
        }
        meter_reset();
        sensor_to("LOOP");
        sen_command("MA0 0");                            /* a 0-20 mA sensor: no NE43 */
        dmm_func = 7;
        dmm_asel = 1;
        settle("2.000", "mA");
        feed("2.000", "mA", 300);
        mfb = meter_frame();
        CHECK(!text_anywhere("LOOP LOW"), "43.4b 0 .. 20 mA: no warning at 2 mA");
        sensor_to("SCALE");
        feed("2.000", "mA", 300);
        mfb = meter_frame();
        CHECK(!text_anywhere("LOOP LOW"), "43.4c Scale: no warning");
    }

    /* 43.5 the probes for the keyboard's bottom rows (`:DECode X 600 + d`; none after a start) */
    {
        CHECK(ui_probe() == 0, "43.5a none: %u", ui_probe());
        set("X 603");
        CHECK(ui_probe() == 3 && (stream_x & 7u) == 0, "43.5b X 603: %u", ui_probe());
        f_mode = 2;
        delay_total = 0;
        f_scpi_query = 1;
        scpi_snap("");
        f_scpi_query = 0;
        CHECK(delay_total == 100 + 40 * 50, "43.5c probe 1: the read-back in multimeter mode (%u ms)", delay_total);
        set("X 401");
        CHECK(ui_probe() == 3 && (stream_x & 7u) == 1, "43.5d the bench instrument's bits apart: %02x", stream_x);
        set("X 400");
        set("X 600");
        CHECK(stream_x == 0, "43.5e all off: %02x", stream_x);
        f_mode = 0;
    }

    dmm_func = 2;
    dmm_vsel = 1;
    dmm_asel = 2;
    sensor_to("");
    meter_reset();
}

/* ---- section 44: from the OpenOSC comparison (analysis/openosc_2026-12-06): a noise band on I2C / SPI, the guard on
 * the stock SCPI dispatch, the multimeter's high-voltage warning -------------------------------------------------------
 * The user, 2026-12-06: "yes, build all five". */

/* I2C at 10 samples a half clock: SCL on CH1, SDA on CH2, +-40 codes about each zero line. SDA changes 3 samples after
 * SCL falls (its hold time). After every falling SCL edge the clock rings: one sample later it is back up at `ring`
 * codes (above the middle), then low again (0: a clean clock). */
static void make_i2c(const uint8_t *bytes, unsigned nb, int ring)
{
    static uint8_t scl[8000], sda[8000];
    unsigned i = 0;
    memset(scl, 1, sizeof scl);
    memset(sda, 1, sizeof sda);
#define LV(c, d, cnt) do { for (unsigned q_ = 0; q_ < (cnt) && i < 8000; q_++, i++) { scl[i] = (uint8_t)(c); sda[i] = (uint8_t)(d); } } while (0)
    i = 1000;
    LV(1, 0, 10);                                        /* START: SDA falls while SCL is high */
    for (unsigned b = 0; b < nb; b++)
        for (int k = 0; k < 9; k++) {                    /* 8 bits MSB first, then ACK (SDA low) */
            int bit = k < 8 ? (bytes[b] >> (7 - k)) & 1 : 0, prev = sda[i - 1];
            LV(0, prev, 3);
            LV(0, bit, 7);
            LV(1, bit, 10);
        }
    LV(0, 0, 10);
    LV(1, 0, 10);
    LV(1, 1, 10);                                        /* STOP: SDA rises while SCL is high */
#undef LV
    for (unsigned k = 0; k < 8000; k++) {
        int a = scl[k] ? 40 : -40, d = sda[k] ? 40 : -40;
        if (ring && k > 1 && scl[k - 2] && !scl[k - 1] && !scl[k])
            a = ring;                                    /* the second low sample rings up past the middle */
        sig[0][k] = (int8_t)(a + ch_pos[0]);
        sig[1][k] = (int8_t)(d + ch_pos[1]);
    }
}

static unsigned i2c_bytes(uint8_t *out, unsigned max)    /* the good bytes decoded, in order */
{
    unsigned n = 0;
    for (unsigned k = 0; k < S.dec.nev; k++)
        if (dec_type(&S.dec, k) == EV_BYTE && n < max)
            out[n++] = (uint8_t)S.dec.val[k];
    return n;
}

static void section44(void)
{
    printf("section 44\n");
    hv_at_start = SEN_HV_DEF;
    uint8_t *mfb;
    uint8_t got[8];
    const uint8_t want[2] = {0xA0, 0x5A};

    /* 44.1 I2C with a ringing clock: each ring crosses the middle but stays inside the noise band (+-1/16 of the
     * swing: 5 codes here), so it is no clock edge; a clean clock decodes the same */
    ch_pos[0] = 0;
    ch_pos[1] = 0;
    set("PROTO I2C");
    CHECK(S.proto == P_I2C, "PROTO I2C: %u", S.proto);
    make_i2c(want, 2, 0);
    run_decode();
    unsigned n = i2c_bytes(got, 8);
    CHECK(S.status == ST_OK && n == 2 && got[0] == 0xA0 && got[1] == 0x5A, "44.1 clean I2C: status %u, %u bytes %02X %02X", S.status,
          n, n ? got[0] : 0, n > 1 ? got[1] : 0);
    make_i2c(want, 2, 3);
    run_decode();
    n = i2c_bytes(got, 8);
    CHECK(S.status == ST_OK && n == 2 && got[0] == 0xA0 && got[1] == 0x5A && S.dec.nev <= 4,
          "44.1 I2C with a ringing clock: status %u, %u good bytes %02X %02X, %u events", S.status, n, n ? got[0] : 0, n > 1 ? got[1] : 0,
          S.dec.nev);
    set("PROTO DMX");

    /* 44.2 the stand-ins for the handlers the stock SCPI tree lacks (tools/build_patch.py, step 8b, fills them into the
     * command table): the stock dispatcher calls a missing handler at address 0 and the scope switches off; through
     * these, a set is refused as an unknown node (status 2) and a query sends nothing */
    CHECK(scpi_no_set("1") == 2 && scpi_no_set("") == 2, "44.2 scpi_no_set: %d", scpi_no_set("1"));
    CHECK(scpi_no_query() == NULL, "44.2 scpi_no_query sends something");

    /* 44.3 the high-voltage warning: on by default at DC 60 V and AC 30 V (METER.TXT hv, hvdc, hvac; `:DECode SENsor
     * HV ON|OFF`, `HVDC <V>`, `HVAC <V>`, whole volts 10 .. 1000); the meter's own reading in DC V or AC V at or above
     * it: the reading and the bar red, "HIGH V" filled red in the header; it ends below 95 % of the threshold; an
     * overload in V (or mV) warns too (the voltage is not known); not in A; nothing with it off */
    {
        struct sen_set t;
        char k[24];
        int col = 0;
        sen_defaults(&t);
        CHECK(SEN_HV_DEF == 1 && t.hv == 1 && t.hvdc == 60 && t.hvac == 30, "44.3a defaults: %u %u %u", t.hv, t.hvdc, t.hvac);
        const char *f1 = "hv=off\r\nhvdc=48\r\nhvac=25\r\n";
        CHECK(sen_parse(f1, (unsigned)strlen(f1), &t) && t.hv == 0 && t.hvdc == 48 && t.hvac == 25, "44.3b the file: %u %u %u", t.hv, t.hvdc,
              t.hvac);
        const char *f2 = "hvdc=5\r\n";
        CHECK(!sen_parse(f2, (unsigned)strlen(f2), &t) && t.hvdc == 60, "44.3b a threshold below 10 V is refused: %u", t.hvdc);
        sensor_to("");
        CHECK(sen_command("HVDC 120") && sen.hvdc == 120 && !sen_command("HVAC 2000") && sen.hvac == 30 && sen_command("HV OFF") && sen.hv == 0,
              "44.3c commands: hvdc %u hvac %u hv %u", sen.hvdc, sen.hvac, sen.hv);
        sensor_to("");
        sen_key_text(SK_HVDC, k);
        CHECK(!strcmp(k, "60") && sen_key_set(SK_HVAC, "50") && sen.hvac == 50 && !sen_key_set(SK_HVAC, "9") && !sen_key_set(SK_HVDC, "1001"),
              "44.3d the pad: '%s', hvac %u", k, sen.hvac);
        CHECK(strstr(mq_arg("S"), " hv=on hvdc=60 hvac=50 ") != NULL, "44.3e `:DEC? S`: %s", mq_arg("S"));

        static const struct { unsigned func; const char *v; int warn; } c[] = {
            {2, "59.900", 0}, {2, "60.000", 1}, {2, "57.100", 1}, {2, "56.900", 0}, {2, "-61.000", 1},    /* DC: on at 60, off below 57 */
            {1, "29.900", 0}, {1, "30.000", 1}, {1, "28.600", 1}, {1, "28.400", 0}};                     /* AC: on at 30, off below 28.5 */
        unsigned last = 99;
        for (unsigned i = 0; i < sizeof c / sizeof c[0]; i++) {
            if (c[i].func != last) {
                meter_reset();
                sensor_to("");
                dmm_func = (uint8_t)c[i].func;
                dmm_vsel = 1;
                settle("1.000", " V");
                last = c[i].func;
            }
            feed(c[i].v, " V", 300);
            mfb = meter_frame();
            CHECK(MM.hv == c[i].warn && (c[i].warn ? text_anywhere("HIGH V") && ms_col("HIGH V") == MM_C_BG && !strcmp(big_text(mfb, &col), c[i].v[0] == '-' ? c[i].v : c[i].v) &&
                                                     col == MM_C_ALERT
                                                   : !text_anywhere("HIGH V")),
                  "44.3f %s %s V: warning %u (want %d), badge %d, reading colour %d", c[i].func == 2 ? "DC" : "AC", c[i].v, MM.hv, c[i].warn,
                  text_anywhere("HIGH V"), col);
        }
        CHECK(strstr(mq_arg("S"), " hvwarn=0") != NULL, "44.3g `:DEC? S` hvwarn after the warning ended: %s", mq_arg("S"));
        meter_reset();                                   /* an overload in V: the voltage is not known */
        sensor_to("");
        dmm_func = 2;
        dmm_vsel = 1;
        settle("1.000", " V");
        feed("OL", "", 300);
        mfb = meter_frame();
        CHECK(MM.hv == 1 && text_anywhere("HIGH V") && !strcmp(big_text(mfb, &col), "OL") && col == MM_C_ALERT && strstr(mq_arg("S"), " hvwarn=1"),
              "44.3h OL in V: warning %u, colour %d", MM.hv, col);
        meter_reset();                                   /* off: nothing at 230 V */
        sensor_to("HV OFF");
        dmm_func = 1;
        dmm_vsel = 1;
        settle("230.00", " V");
        feed("230.00", " V", 300);
        mfb = meter_frame();
        CHECK(MM.hv == 0 && !text_anywhere("HIGH V") && !strcmp(big_text(mfb, &col), "230.00") && col == MM_C_TEXT, "44.3i off: %u, colour %d", MM.hv,
              col);
        meter_reset();                                   /* not in A */
        sensor_to("");
        dmm_func = 7;
        dmm_asel = 2;
        settle("9.000", " A");
        feed("99.00", " A", 300);
        meter_frame();
        CHECK(MM.hv == 0 && !text_anywhere("HIGH V"), "44.3j DC A: warning %u", MM.hv);

        /* the METER list: "Voltage warning" after Limit alarm, its two thresholds below it while it is on (the pad) */
        meter_reset();
        sensor_to("");
        const menu_def_t *d = mm_menu();
        unsigned r = 0;
        while (r < d->nrows && strcmp(d->label(r), "Voltage warning"))
            r++;
        char v1[MENU_VALUE_MAX + 1] = "", v2[MENU_VALUE_MAX + 1] = "";
        int kind = r < d->nrows ? d->value(r, v1) : -1;
        d->value(r + 1, v2);
        CHECK(r < d->nrows && !strcmp(d->label(r - 1), "Limit alarm") && kind == MV_ON && !strcmp(d->label(r + 1), "  DC above") &&
                  !strcmp(v2, "60 V >") && !strcmp(d->label(r + 2), "  AC above") && mm_row_key(mm_row_id(r + 1)) == SK_HVDC,
              "44.3k the rows: at %u of %u, kind %d, '%s' '%s' '%s'", r, d->nrows, kind, r + 1 < d->nrows ? d->label(r + 1) : "", v2,
              r + 2 < d->nrows ? d->label(r + 2) : "");
        kp_close();                                      /* right on "  DC above": the number pad, its own title and rule */
        meter_menu_to(r + 1);
        deckey(14);
        CHECK(kp.where == KP_METER && kp.key == SK_HVDC && !kp_letters() && !strcmp(KP_RULE[kp_rule()].title, "DC above, V") &&
                  !strcmp(kp.t, "60"), "44.3k the pad on DC above: where %u, key %u, letters %d, title '%s', text '%s'", kp.where, kp.key, kp_letters(),
              KP_RULE[kp_rule()].title, kp.t);
        kp_close();
        d = mm_menu();
        d->change(r, 1);                                 /* off: its two rows go */
        CHECK(sen.hv == 0 && mm_menu()->nrows == d->nrows - 2 && !strcmp(mm_menu()->label(r + 1), "Log to file"), "44.3l off: %u rows, then '%s'",
              mm_menu()->nrows, mm_menu()->label(r + 1));

        /* the line on the scope screen: the reading red while the warning is on */
        uint8_t *fb = FW_FB;
        ms_reset();
        sensor_to("SCOPE ON");
        sys_pass(30);
        for (int i = 0; i < 5; i++) {
            ms_frame("75.00", " V");
            sys_pass(300);
        }
        n_draws = 0;
        draw_ours(fb);
        CHECK(MM.hv == 1 && ms_col("75.00") == MM_C_ALERT, "44.3m the scope screen's line at 75 V DC: warning %u, colour %d", MM.hv, ms_col("75.00"));
    }
    hv_at_start = 0;

    /* 44.4 the bit time from the signal, and its harmonics: a DMX universe with every slot at 0 has no run of one bit
     * (start bit + 8 zeros = 9 bits low, then the two stop bits high), so the shortest common run is two bits and the
     * estimate can land on twice the bit time; the decoder then tries half and a third of it and keeps what decodes
     * best. Single wire on CH1 at 1 MSa/s: 4 samples a bit */
    {
        static uint8_t lv[8000];
        unsigned i = 0;
        memset(lv, 1, sizeof lv);
#define RUNL(v, c) do { for (unsigned q_ = 0; q_ < (c) && i < 8000; q_++) lv[i++] = (uint8_t)(v); } while (0)
        i = 2000;
        RUNL(0, 176);                                    /* BREAK 176 us */
        RUNL(1, 12);                                     /* MAB 12 us */
        for (unsigned b = 0; b < 25; b++) {              /* start code 0, then 24 slots at 0 */
            RUNL(0, 36);                                 /* start bit and eight zeros */
            RUNL(1, 8);                                  /* two stop bits */
        }
#undef RUNL
        ch_pos[0] = 0;
        ch_pos[1] = 0;
        for (unsigned k = 0; k < 8000; k++) {
            sig[0][k] = (int8_t)(lv[k] ? 40 : -40);
            sig[1][k] = 0;
        }
        set("PROTO DMX");
        set("CH1");
        run_decode();
        unsigned zeros = 0, bytes = 0;
        for (unsigned k = 0; k < S.dec.nev; k++)
            if (dec_type(&S.dec, k) == EV_BYTE) {
                bytes++;
                zeros += S.dec.val[k] == 0;
            }
        CHECK(S.status == ST_OK && bytes == 25 && zeros == 25 && S.spb_q8 >= 0x3C0 && S.spb_q8 <= 0x440,
              "44.4 a DMX universe of zeros: status %u, %u bytes (%u zero), %u.%02u samples a bit", S.status, bytes, zeros, S.spb_q8 >> 8,
              (S.spb_q8 & 255) * 100 / 256);
        /* ... and UART 8N2 at 8 samples a bit, every byte 0 (the same: no run of one bit): half the estimate */
        memset(lv, 1, sizeof lv);
        i = 1000;
        for (unsigned b = 0; b < 20; b++) {
            for (unsigned q = 0; q < 72 && i < 8000; q++)
                lv[i++] = 0;                             /* start bit and eight zeros */
            i += 16;                                     /* two stop bits */
        }
        for (unsigned k = 0; k < 8000; k++)
            sig[0][k] = (int8_t)(lv[k] ? 40 : -40);
        set("PROTO UART");
        S.baud = 0;                                      /* Auto */
        S.fmt = 1;                                       /* 8N2 */
        run_decode();
        bytes = zeros = 0;
        for (unsigned k = 0; k < S.dec.nev; k++)
            if (dec_type(&S.dec, k) == EV_BYTE) {
                bytes++;
                zeros += S.dec.val[k] == 0;
            }
        CHECK(S.status == ST_OK && bytes == 20 && zeros == 20 && S.spb_q8 >= 0x780 && S.spb_q8 <= 0x880,
              "44.4b UART 8N2 of zeros: status %u, %u bytes (%u zero), %u.%02u samples a bit", S.status, bytes, zeros, S.spb_q8 >> 8,
              (S.spb_q8 & 255) * 100 / 256);
        S.fmt = 0;
        set("PROTO DMX");
    }

    /* 44.5 not in sync yet: a capture that starts inside a stream of back-to-back bytes can take a data edge for a
     * start bit; its bytes carry the "?" (EV_WEAK, the long list) until the line has been idle for a whole frame or a
     * BREAK has been seen. UART 8N1 at 8 samples a bit: 3 bits of a byte's end, 8 bytes 0x55 back to back, 30 bits of
     * idle, 6 bytes 0x55 */
    {
        static uint8_t lv[8000];
        unsigned i = 0;
        memset(lv, 1, sizeof lv);
        for (unsigned q = 0; q < 24; q++)
            lv[i++] = 0;
        for (unsigned part = 0; part < 2; part++) {
            for (unsigned b = 0; b < (part ? 6u : 8u); b++) {
                unsigned frame = 0x55u << 1 | 0x200u;    /* start 0, data LSB first, stop 1 */
                for (unsigned k = 0; k < 10; k++)
                    for (unsigned q = 0; q < 8; q++)
                        lv[i++] = (uint8_t)(frame >> k & 1u);
            }
            if (!part)
                i += 240;                                /* 30 bits of idle (the misframed last byte may run into it) */
        }
        static dec_t d;                                  /* the decoder itself, with a long list of its own */
        static ev_t evs[64];
        dec_init(&d, 0, 8 << 8, 8, 1);
        dec_long(&d, evs, 64, 0);
        for (unsigned k = 0; k < 8000; k++)
            dec_feed(&d, (int8_t)(lv[k] ? 40 : -40));
        unsigned n = ev_count(&d), weak_before = 0, clean_after = 0, weak_after = 0;
        for (unsigned k = 0; k < n; k++) {
            unsigned ty = ev_type(&d, k);
            if (ty != EV_BYTE && ty != EV_BYTE_ERR)
                continue;
            if (ev_pos(&d, k) < 24 + 640 + 120)
                weak_before += ev_weak(&d, k);
            else if (ev_weak(&d, k))
                weak_after++;
            else
                clean_after += ty == EV_BYTE && ev_val(&d, k) == 0x55;
        }
        CHECK(weak_before > 0 && weak_after == 0 && clean_after == 6,
              "44.5 not in sync yet: %u events, '?' before the gap %u, after it %u, clean 0x55 after it %u", n, weak_before, weak_after,
              clean_after);
        set("PROTO DMX");
    }

    /* 44.6 CAN samples a bit at 75 % (after a falling edge: the bus driven dominant), not at the middle: a recessive edge
     * is slow (only resistors pull the bus back) and can cross the threshold late. The synthetic frame at 8 samples a bit
     * with every rising edge 5 samples late (62 % of a bit) decodes as the clean one */
    {
        static int8_t clean[20000], late[20000];
        static dec_t dc, dl;
        static proto_t pc, pl;
        unsigned n = load_any("synth_can.bin", clean, sizeof clean);
        CHECK(n > 0, "44.6 synth_can.bin missing");
        memcpy(late, clean, n);
        for (unsigned k = 1; k < n; k++)
            if (clean[k - 1] <= 0 && clean[k] > 0)
                for (unsigned q = 0; q < 5 && k + q < n; q++)
                    late[k + q] = -40;
        dec_init(&dc, 0, 0x100, 8, 1);
        dec_init(&dl, 0, 0x100, 8, 1);
        proto_init(&pc, P_CAN, 1000000, 8 << 8);
        proto_init(&pl, P_CAN, 1000000, 8 << 8);
        for (unsigned k = 0; k < n; k++) {
            proto_feed1(&pc, P_CAN, &dc, clean[k] > 0);
            proto_feed1(&pl, P_CAN, &dl, late[k] > 0);
        }
        snapshot(&dc, snap_a);
        snapshot(&dl, snap_b);
        CHECK(ev_count(&dc) >= 4 && !strcmp(snap_a, snap_b), "44.6 CAN with late recessive edges: %u / %u events", ev_count(&dc), ev_count(&dl));
    }

    /* 44.7 WS2812 at 50 MSa/s: a new frame after a reset gap of 50 us (the datasheet's; it was 20 us), so a 30 us pause
     * goes on in the frame and a 60 us one starts the next; a high time between 0.55 and 0.65 us is neither a 0
     * (0.25 .. 0.55 us) nor a 1 (0.65 .. 0.95 us): its byte carries the "?" (EV_WEAK, the long list) */
    {
        static uint8_t lv[20000];
        static dec_t d;
        static proto_t pr;
        static ev_t evs[64];
        unsigned i = 0;
        memset(lv, 0, sizeof lv);
        i = 100;
        for (unsigned part = 0; part < 3; part++) {
            for (unsigned b = 0; b < 3; b++)
                for (int k = 7; k >= 0; k--) {
                    unsigned one = (0xA5u >> k) & 1u, hi = one ? 40 : 20;   /* 0.8 us / 0.4 us high at 20 ns a sample */
                    if (part == 2 && b == 1 && k == 3)
                        hi = 30;                         /* 0.6 us: the ambiguous band */
                    for (unsigned q = 0; q < hi; q++)
                        lv[i++] = 1;
                    i += 62 - hi;                        /* 1.25 us a bit */
                }
            i += part == 0 ? 1500 : 3000;               /* 30 us, then 60 us */
        }
        dec_init(&d, 0, 0x100, 8, 1);
        dec_long(&d, evs, 64, 0);
        proto_init(&pr, P_WS2812, 50000000, 0);
        for (unsigned k = 0; k < i; k++)
            proto_feed1(&pr, P_WS2812, &d, lv[k]);
        unsigned brk = 0, bytes = 0, weak = 0;
        for (unsigned k = 0; k < ev_count(&d); k++) {
            brk += ev_type(&d, k) == EV_BREAK;
            bytes += ev_type(&d, k) == EV_BYTE;
            weak += ev_weak(&d, k);
        }
        CHECK(brk == 2 && bytes == 9 && weak == 1, "44.7 WS2812: %u frames (want 2), %u bytes, %u with '?' (want 1)", brk, bytes, weak);
    }

    /* 44.8 Meas says when a value is not to be trusted: "~" before the frequency and the duty with fewer than two whole
     * periods in the record, ">" before the overshoot (preshoot) when the record reaches the top (bottom) of the ADC's
     * range - the real peak was higher. A square wave of 8 periods: neither */
    {
        char l0[PKT_LINE], l1[PKT_LINE];
        set("CH1");
        set("PROTO MEAS");
        ch_pos[0] = 0;
        for (int k = 0; k < 8000; k++)
            sig[0][k] = (int8_t)(k % 1000 < 500 ? 50 : -50);
        run_decode();
        ana_line(ANA, M_MEAS, 0, S.ch, 0, l0);
        ana_line(ANA, M_MEAS, 0, S.ch, 1, l1);
        CHECK(!strchr(l0, '~') && !strchr(l1, '>'), "44.8a 8 periods: '%s' | '%s'", l0, l1);
        for (int k = 0; k < 8000; k++)                   /* two rising edges: one whole period between them */
            sig[0][k] = (int8_t)(k % 3500 < 1750 ? 50 : -50);
        run_decode();
        ana_line(ANA, M_MEAS, 0, S.ch, 0, l0);
        CHECK(strstr(l0, " ~") != NULL, "44.8b one period between two rising edges: '%s'", l0);
        for (int k = 0; k < 8000; k++)                   /* 8 periods, the top clipped (with an overshoot cut off) */
            sig[0][k] = (int8_t)(k % 1000 < 500 ? (k % 1000 < 20 ? 127 : 100) : -50);
        run_decode();
        ana_line(ANA, M_MEAS, 0, S.ch, 1, l1);
        CHECK(strstr(l1, "over >") != NULL && strstr(l1, "pre >") == NULL, "44.8c clipped at the top: '%s'", l1);
        unsigned empty = 0;                              /* Meas has four lines of the eight: no empty rows after them */
        for (unsigned l = 0; l < ANA_LINES; l++)
            empty += ana_line(ANA, M_MEAS, 0, S.ch, l, l1) && !l1[0];
        CHECK(!empty, "44.8d Meas gives %u empty lines", empty);
        set("PROTO DMX");
    }

    /* (Rect: its slow leakage of the fundamental pulls the harmonics' estimates by up to about 0.2 bin) */
    /* 44.9 FFT: the peak's frequency between the bins (parabola through the log power of the three bins at the top), a
     * Blackman window besides Hann and Rect, THD from H2 .. H9 (the harmonics' lobes against the fundamental's; none with
     * Rect, whose leakage would count as harmonics, nor for a fundamental near DC, with H2 past half the sample rate, a
     * weak or a clipped record: the line says which), and the five strongest peaks as rows of their own (Details).
     * A sine between bins 20 and 21 (1 MSa/s: 976.6 Hz a bin) of 110 codes, H2 3 %, H3 1.5 %: THD 3.35 % */
    {
        const double bin = 1e6 / 1024.0, f0 = 20.3 * bin;
        char l0[PKT_LINE], l2[PKT_LINE], l3[PKT_LINE];
        ana_t *A = (ana_t *)ANA;
        set("CH1");
        set("PROTO FFT");
        ch_pos[0] = 0;
        for (int k = 0; k < 8000; k++) {
            double t = 2.0 * M_PI * f0 * k / 1e6;
            double v = 110.0 * sin(t) + 3.3 * sin(2.0 * t + 0.4) + 1.65 * sin(3.0 * t + 1.1);
            sig[0][k] = (int8_t)lround(v);
        }
        for (unsigned w = 0; w < 3; w++) {               /* 0 Hann, 1 Rect, 2 Blackman */
            static const char *const wn[3] = {"Hann", "Rect", "Blackman"};
            S.aopt = (uint8_t)w;
            run_decode();
            ana_line(ANA, M_FFT, S.aopt, S.ch, 0, l0);
            ana_line(ANA, M_FFT, S.aopt, S.ch, 2, l2);
            int row3 = ana_line(ANA, M_FFT, S.aopt, S.ch, 3, l3);
            CHECK(ana_opts(M_FFT) == 3 && strstr(l0, w == 1 ? "rect" : w ? "Blackman" : "Hann") && fabs(A->peak_f - f0) < 0.05 * bin,
                  "44.9a %s: '%s', peak %.1f Hz (true %.1f)", wn[w], l0, A->peak_f, f0);
            if (w == 1)
                CHECK(A->thd < 0.0f && strstr(l2, "THD --") && strstr(l2, "Rect"), "44.9b Rect: no THD: '%s'", l2);
            else
                CHECK(fabs(A->thd - 3.354) < 0.3 && strstr(l2, "THD 3."), "44.9b %s: THD %.3f %% (want 3.35): '%s'", wn[w], A->thd, l2);
            CHECK(row3 && fabs(A->pkf[0] - f0) < 0.1 * bin && fabs(A->pkf[1] - 2 * f0) < (w == 1 ? 0.3 : 0.1) * bin && fabs(A->pkf[2] - 3 * f0) < (w == 1 ? 0.3 : 0.1) * bin &&
                      A->pkdb[0] > A->pkdb[1] && A->pkdb[1] > A->pkdb[2],
                  "44.9c %s peaks: %.0f %.1f / %.0f %.1f / %.0f %.1f; row 3 '%s'", wn[w], A->pkf[0], A->pkdb[0], A->pkf[1], A->pkdb[1], A->pkf[2],
                  A->pkdb[2], row3 ? l3 : "(none)");
        }
        for (int k = 0; k < 8000; k++)                   /* clipped: no THD */
            sig[0][k] = (int8_t)(sin(2.0 * M_PI * f0 * k / 1e6) > 0 ? 127 : -100);
        S.aopt = 0;
        run_decode();
        ana_line(ANA, M_FFT, S.aopt, S.ch, 2, l2);
        CHECK(A->thd < 0.0f && strstr(l2, "clipped"), "44.9d a clipped record: '%s'", l2);
        set("PROTO DMX");
    }
}

/* ---- section 46: DMX frame times and the glitch count (step 46, from the OpenOSC comparison) ----------------------
 * With the long list (positions): a DMX frame's length (its BREAK to the end of its last slot, when something follows it or
 * all 512 slots are there) and the time to the next BREAK of a frame with the same start code (b2b; '!' under 1196 us,
 * E1.11's least), as the refresh rate on the result line ("120.2Hz") and as len= / b2b= in the report. More than 512 slots:
 * '!'. Glitches: pulses the slicer drops (under a quarter bit) and starts that are no start bit at their middle; the result
 * line and the report's header (glitch=) count them. */
static void section46(void)
{
    static char rep[20000];
    static uint8_t bytes[520];
    printf("section 46\n");
    sen_command("SCOPE OFF");                            /* (section 44 leaves the meter's line on the scope screen, */
    f_scpi_arg[0] = 0;                                   /* and `:DEC? S`'s argument) */
    f_mode = 0;
    f_stopped = 1;
    for (unsigned k = 0; k < sizeof bytes; k++)
        bytes[k] = (uint8_t)k;
    set("PROTO DMX");
    set("BAUD 250000");

    /* 46.1 four frames of 180 slots, the long list: 2079 bits from BREAK to BREAK (8316 us), 2019 from the BREAK to the
     * last slot's end (8076 us); the last frame has nothing after it and fewer than 512 slots: no length */
    strips_set(1);
    deep_n = syn_dmx(deep, sizeof deep, 4 << 8, 40, bytes, 181, 20, 4);
    depth_table[1] = deep_n;
    set("RUN");
    sdraw();
    CHECK(S.status == ST_OK && S.dec.use_ll && pkt_count(&S.dec) == 4 && drawn_is("1/4 DMX  180 slots  brk 100 mab 12  120.2Hz"),
          "46.1 four frames, the first one's line: status %u, %u packets, '%s'", S.status, pkt_count(&S.dec), drawn[0]);
    S.pkt = 3;
    sdraw();
    CHECK(drawn_is("4/4 DMX  180 slots  brk 100 mab 12"), "46.1 the last frame: no next BREAK: '%s'", drawn[0]);
    S.pkt = 0;
    untrig((unwrap(report(), rep), rep));
    CHECK(count_str(rep, "\nDMX n=180 brk=100us mab=12us len=8076us b2b=8316us: 1 2 3 ") == 3 &&
          count_str(rep, "\nDMX n=180 brk=100us mab=12us: 1 2 3 ") == 1 && strstr(rep, " glitch=0 build="),
          "46.1 the report:\n%.400s", rep);

    /* 46.2 a whole frame of 512 slots (nothing after it) has a length; 513 slots get a '!' */
    deep_n = syn_dmx(deep, sizeof deep, 4 << 8, 40, bytes, 513, 20, 1);
    depth_table[1] = deep_n;
    set("RUN");
    untrig((unwrap(report(), rep), rep));
    CHECK(strstr(rep, "\nDMX n=512 brk=100us mab=12us len=22684us: 1 2 3 ") != NULL, "46.2 512 slots: %.200s", strchr(rep, '\n'));
    deep_n = syn_dmx(deep, sizeof deep, 4 << 8, 40, bytes, 514, 20, 1);
    depth_table[1] = deep_n;
    set("RUN");
    sdraw();
    untrig((unwrap(report(), rep), rep));
    CHECK(drawn_is("1/1 DMX  513 slots!  brk 100 mab 12") && strstr(rep, "\nDMX n=513! brk=100us mab=12us len=22728us: 1 2 3 ") != NULL,
          "46.2 513 slots: '%s' / %.200s", drawn[0], strchr(rep, '\n'));
    deep_n = 0;
    depth_table[1] = 8000;

    /* 46.3 frames of 9 slots, 198 bits apart (792 us): under E1.11's 1196 us; the short list has no positions, no times */
    memset(sig[0], 26, sizeof sig[0]);
    syn_dmx(sig[0], 8000, 4 << 8, 40, bytes, 10, 20, 10);
    set("RUN");
    sdraw();
    untrig((unwrap(report(), rep), rep));
    CHECK(S.dec.use_ll && drawn_is("1/10 DMX  9 slots  brk 100 mab 12  1262.6Hz!") &&
          strstr(rep, "\nDMX n=9 brk=100us mab=12us len=552us b2b=792us!: 1 2 3 4 5 6 7 8 9\n") != NULL,
          "46.3 frames 792 us apart: '%s' / %.200s", drawn[0], strchr(rep, '\n'));
    strips_set(0);
    set("RUN");
    sdraw();
    untrig((unwrap(report(), rep), rep));
    CHECK(!S.dec.use_ll && drawn_is("1/10 DMX  9 slots  brk 100 mab 12") && strstr(rep, "\nDMX n=9 brk=100us mab=12us: 1 2 3 4 5 6 7 8 9\n") != NULL,
          "46.3 the short list: '%s' / %.200s", drawn[0], strchr(rep, '\n'));

    /* 46.4 glitches in the mark before the first BREAK: two of one sample (the slicer drops them: under a quarter bit at 4
     * samples a bit) and one of two samples (it passes the slicer; at its middle the line is a mark again: no start bit) */
    sig[0][40] = sig[0][80] = -24;
    sig[0][120] = sig[0][121] = -24;
    set("RUN");
    sdraw();
    CHECK(S.status == ST_OK && S.dec.glitch == 3 && drawn_is("1/10 DMX  9 slots  brk 100 mab 12  3 glitches") && strstr(report(), " glitch=3 build="),
          "46.4 three glitches: %u counted, '%s'", S.dec.glitch, drawn[0]);
    sig[0][80] = sig[0][120] = sig[0][121] = 26;
    set("RUN");
    sdraw();
    CHECK(S.dec.glitch == 1 && drawn_is("1/10 DMX  9 slots  brk 100 mab 12  1 glitch"), "46.4 one glitch: %u, '%s'", S.dec.glitch, drawn[0]);
    S.view = VIEW_HEX;
    sdraw();
    CHECK(strstr(drawn[0], " ev 1 glitch") != NULL, "46.4 the Hex view's header: '%s'", drawn[0]);
    S.view = VIEW_AUTO;

    /* 46.5 parity still right after its flag moved into need_idle (8E1: a byte with a wrong parity bit is an error) */
    {
        static const uint8_t two[2] = {0x41, 0x43};
        syn_t s = {sig[0], 8000, 0, 0, 4 << 8};
        memset(sig[0], 26, sizeof sig[0]);
        set("PROTO UART");
        set("FORMAT 8E1");
        set("BAUD 250000");
        for (unsigned r = 0; r < 20; r++) {               /* (twenty pairs: enough low samples for the level search) */
            syn_run(&s, 1, 20);
            for (unsigned k = 0; k < 2; k++) {            /* 0x41: two ones, parity 0; 0x43: three ones, parity 1 - sent as 0 */
                syn_run(&s, 0, 1);
                for (unsigned b = 0; b < 8; b++)
                    syn_run(&s, (two[k] >> b) & 1, 1);
                syn_run(&s, 0, 1);
                syn_run(&s, 1, 1);
            }
        }
        syn_run(&s, 1, 40);
        set("RUN");
        unsigned ok = ev_count(&S.dec) == 40;
        for (unsigned k = 0; ok && k < 40; k++)
            ok = ev_type(&S.dec, k) == (k & 1 ? EV_BYTE_ERR : EV_BYTE) && ev_val(&S.dec, k) == two[k & 1];
        CHECK(S.status == ST_OK && ok && S.dec.glitch == 0, "46.5 parity: status %u, format %u, spb %x, %u events, types %u %u", S.status, S.fmt,
              S.spb_q8, ev_count(&S.dec), ev_type(&S.dec, 0), ev_type(&S.dec, 1));
        set("FORMAT 8N1");
        set("PROTO DMX");
    }
    set("BAUD AUTO");
    memset(sig[0], 0, sizeof sig[0]);
}

/* ---- section 47: what this build has, and the list menus' rows, over USB (step 47, from the OpenOSC comparison) -----
 * `:DECode? C`: one line of words naming what the build has, so that a client asks for a feature instead of comparing
 * build numbers. `:DECode? R <list>`: the rows of a list menu as the scope shows them, "row|label|value", "|grey" for a
 * greyed row; Channel and Items are those of the selected channel (ch=). Reading changes nothing. */
static const char *query(const char *arg)
{
    snprintf(f_scpi_arg, sizeof f_scpi_arg, "%s", arg);
    report();
    f_scpi_arg[0] = 0;
    return reply;
}

static void section47(void)
{
    static char rep[8000];
    const char *r;
    printf("section 47\n");
    f_scpi_arg[0] = 0;
    f_mode = 0;
    f_stopped = 1;
    set("PROTO DMX");

    /* 47.1 the capabilities */
    snprintf(rep, sizeof rep, "%s", query("C"));
    CHECK(!strncmp(rep, "# caps build=", 13) && strstr(rep, " model=HDS2202S_LS ") &&
          strstr(rep, " modes=DMX,UART,LIN,I2C,SPI,CAN,WS2812,IR,Modbus,Meas,Math,FFT,Mask,Pulse ") && strstr(rep, " fft=Hann,Rect,Blackman ") &&
          strstr(rep, " queries=C,L,M,R,S,T ") && strstr(rep, " has=") && strstr(rep, "\n# end\n") && count_str(rep, "\n") == 2,
          "47.1 the capabilities:\n%s", rep);
    {
        static const char *const want[] = {"strips", "lane", "plog", "themes", "sensors", "scope", "meter", "hv", "keypad", "guard",
                                           "glitch", "dmxtimes", "lowrate", "rows", "flash"};
        const char *h = strstr(rep, " has=");
        char list[300];
        unsigned missing = 0;
        snprintf(list, sizeof list, ",%.*s,", h ? (int)strcspn(h + 5, " \n") : 0, h ? h + 5 : "");
        for (unsigned k = 0; k < sizeof want / sizeof want[0]; k++) {
            char w[24];
            snprintf(w, sizeof w, ",%s,", want[k]);
            missing += !strstr(list, w);
        }
        CHECK(h && !missing, "47.1 has=: %u of the features missing in '%s'", missing, list);
    }

    /* 47.2 the trigger list's rows, and nothing changed by reading them */
    {
        unsigned writes = n_fpga_writes, src = FW_TRIG_SRC, sel = FW_SEL_CH;
        menu_state_t before = S.menu;
        snprintf(rep, sizeof rep, "%s", query("R TRIG"));
        CHECK(!strncmp(rep, "# rows list=TRIGGER n=7 title=TRIGGER\n0|Level|", 46) && strstr(rep, "\n1|Set level to 50 %|>\n") &&
              strstr(rep, "\n2|Source|CH1\n") && strstr(rep, "\n4|Sweep|") && strstr(rep, "\n6|Force trigger|>|grey\n# end\n") &&
              count_str(rep, "\n") == 9, "47.2 the trigger list:\n%s", rep);
        CHECK(n_fpga_writes == writes && FW_TRIG_SRC == src && FW_SEL_CH == sel && !memcmp(&before, &S.menu, sizeof before),
              "47.2 reading the rows changed something: %u FPGA writes", n_fpga_writes - writes);
    }

    /* 47.3 Channel: the selected one; the Decode list; the multimeter's list */
    snprintf(rep, sizeof rep, "%s", query("R CH"));
    CHECK(!strncmp(rep, "# rows list=CH n=10 ch=1 title=CH1\n0|V/div|", 43) && strstr(rep, "\n9|Channel|") && count_str(rep, "\n") == 12,
          "47.3 the channel list:\n%s", rep);
    snprintf(rep, sizeof rep, "%s", query("R DECODE"));
    CHECK(!strncmp(rep, "# rows list=DECODE n=13 title=DECODE\n0|Mode|DMX\n1|Source|CH1\n", 61) && strstr(rep, "\n12|Packet log|"),
          "47.3 the Decode list:\n%.300s", rep);
    snprintf(rep, sizeof rep, "%s", query("R METER"));
    CHECK(!strncmp(rep, "# rows list=METER n=", 20) && strstr(rep, "|Voltage warning|") && strstr(rep, "\n# end\n"), "47.3 the meter list:\n%.400s", rep);
    for (const char *c = rep; *c; c++)
        if ((unsigned char)*c < 0x20 && *c != '\n') {
            CHECK(0, "47.3 a control character %u in the meter list's rows", (unsigned char)*c);
            break;
        }

    /* 47.4 no list, or one that is not offered (the service list): the names */
    r = query("R");
    CHECK(!strcmp(r, "# lists TRIGGER CH HORIZONTAL MEASURE ITEMS MULTIMETER SAVE REFERENCES SYSTEM ABOUT DECODE METER\n# end\n"),
          "47.4 R alone: '%s'", r);
    r = query("R SERVICE");
    CHECK(!strncmp(r, "# lists TRIGGER ", 16), "47.4 R SERVICE: '%.60s'", r);

    /* 47.5 a sender a little fast (1.2 %) at 4 samples a bit: the stop bit is decided at the sample after its centre, and
     * the next start bit can begin on that very sample - it must not be missed (found by the app's decoder review) */
    {
        static int8_t line[1200];
        uint8_t data[16];
        dec_t d;
        unsigned good = 0, bad = 0;
        for (unsigned k = 0; k < 16; k++)
            data[k] = (uint8_t)(0x30 + k);
        unsigned n = syn_uart(line, sizeof line, 1012, 20, data, 16, 20);    /* 1012 / 256 = 3.953 samples a bit */
        dec_init(&d, 0, 4 << 8, 8, 1);
        for (unsigned i = 0; i < n; i++)
            dec_feed(&d, line[i]);
        for (unsigned k = 0; k < d.nev; k++) {
            unsigned ok = dec_type(&d, k) == EV_BYTE && k < 16 && d.val[k] == data[k];
            good += ok;
            bad += !ok;
        }
        CHECK(good == 16 && !bad && d.nev == 16, "47.5 a fast sender: %u of 16 bytes right, %u events in all", good, d.nev);
    }
}

/* ---- section 48: the slicer counts the samples past the threshold (step 48) --------------------------------------
 * On an RS-485 bus a weaker transmitter's low level can lie only a few codes past the threshold (which sits between the
 * lowest level and the released one); one noisy sample of its start bit inside the hysteresis band cancelled the
 * pending change: the start was found late and every bit read at a boundary (a
 * framing error, the next byte lost). Now a change needs `minrun` samples past the threshold, at least one of them past
 * the band; a sample in the band on the new side of the threshold no longer cancels it. A short spike past the band
 * and back over the threshold is still dropped (a glitch). */
static void section48(void)
{
    printf("section 48\n");
    /* 48.1 the slicer: threshold -20, band 4 (-24 .. -15), minrun 2 (made-up levels: high +14, the weak low -28) */
    {
        static const int8_t in[] = {14, 14, -28, -23, -28, -28, -28};
        slice_t sl;
        int got[8];
        slice_init(&sl, -20, 4, 2);
        for (unsigned i = 0; i < sizeof in; i++)
            got[i] = slice_feed(&sl, in[i]);
        CHECK(got[2] == 1 && got[3] == 0 && got[4] == 0 && sl.drops == 0, "48.1 the change after two samples past the threshold: %d %d %d %d, %u drops",
              got[2], got[3], got[4], got[5], sl.drops);
        static const int8_t spike[] = {14, 14, -28, 14, 14, -23, 14, 14, -23, -22, 14};
        slice_init(&sl, -20, 4, 2);
        unsigned low = 0;
        for (unsigned i = 0; i < sizeof spike; i++)
            low += !slice_feed(&sl, spike[i]);
        CHECK(low == 0 && sl.drops == 1, "48.1 a spike past the band is dropped, one in the band is no glitch: %u low, %u drops", low, sl.drops);
    }
    /* 48.2 a weak transmitter's byte 0x4C with -23 as the second sample of its start bit, then 0xA5, through the slicer
     * into the decoder as uart_pass feeds it (4 samples a bit, 8N2) */
    {
        static int8_t line[200];
        static const uint8_t data[2] = {0x4C, 0xA5};
        unsigned n = 0;
        for (unsigned k = 0; k < 20; k++)
            line[n++] = 14;
        for (unsigned b = 0; b < 2; b++) {
            for (unsigned bit = 0; bit < 11; bit++) {
                int v = bit == 0 ? 0 : bit <= 8 ? (data[b] >> (bit - 1)) & 1 : 1;
                for (unsigned q = 0; q < 4; q++)
                    line[n++] = (int8_t)(v ? 14 : -28);
            }
        }
        for (unsigned k = 0; k < 20; k++)
            line[n++] = 14;
        line[21] = -23;                                  /* (the start bit of 0x4C: samples 20 .. 23) */
        dec_t d;
        slice_t sl;
        dec_init(&d, 0, 4 << 8, 8, 2);
        slice_init(&sl, -20, 4, 2);
        for (unsigned i = 0; i < n; i++)
            dec_feed(&d, slice_feed(&sl, line[i]) ? 127 : -128);
        CHECK(d.nev == 2 && dec_type(&d, 0) == EV_BYTE && d.val[0] == 0x4C && dec_type(&d, 1) == EV_BYTE && d.val[1] == 0xA5,
              "48.2 the weak transmitter's bytes: %u events, %u:%02X %u:%02X", d.nev, dec_type(&d, 0), d.val[0], d.nev > 1 ? dec_type(&d, 1) : 9,
              d.nev > 1 ? d.val[1] : 0);
    }
}

/* ---- section 49: the internal flash over USB, read only (step 49) -------------------------------------------------
 * `:MEMory? F <start> <count>`: the length (u32), then <count> bytes of the MCU's flash from 0x08000000 + <start>; 1 to
 * 32768 bytes, all within the 512 KB of flash, else the length 0 and nothing more. A backup without a probe: the
 * bootloader, the program, the settings and the factory calibration. Nothing but the flash can be read through it, and
 * in safe mode it answers 0 like the rest of `:MEMory?`. In any mode, running or stopped: it does not touch the capture. */
static int flash_is(uint32_t start, uint32_t count)
{
    if (host_n != 4 + count || rx_len() != count)
        return 0;
    return !memcmp(host_rx + 4, f_flash + start, count);
}

static void section49(void)
{
    printf("section 49\n");
    for (uint32_t k = 0; k < sizeof f_flash; k++)
        f_flash[k] = (uint8_t)(k * 7u + (k >> 9) + 3u);
    f_mode = 0;
    f_stopped = 1;
    mem_query_arg("F 0 64", -1);
    CHECK(flash_is(0, 64), "49.1 the first 64 bytes: %u received, length %u", host_n, rx_len());
    mem_query_arg("F 0 32768", -1);
    CHECK(flash_is(0, 32768) && data_packets_full(), "49.1 32768 bytes: %u received, length %u", host_n, rx_len());
    mem_query_arg("F 524224 64", -1);
    CHECK(flash_is(524224, 64), "49.1 the last 64 bytes: %u received, length %u", host_n, rx_len());
    mem_query_arg("F 491520 32768", -1);
    CHECK(flash_is(491520, 32768), "49.1 the last 32 KB: %u received, length %u", host_n, rx_len());
    {
        static const char *const bad[] = {"F 524225 64", "F 0 32769", "F 0 0", "F -1 4", "F 524288 1", "F", "F 0", "F 12 4x", "F 99999999 4"};
        unsigned wrong = 0;
        for (unsigned k = 0; k < sizeof bad / sizeof bad[0]; k++) {
            mem_query_arg(bad[k], -1);
            if (host_n != 4 || rx_len() != 0) {
                printf("  49.2 '%s': %u bytes, length %u\n", bad[k], host_n, rx_len());
                wrong++;
            }
        }
        CHECK(!wrong, "49.2 %u requests outside the flash or malformed were not answered with the length 0", wrong);
    }
    f_stopped = 0;                                       /* running, and in multimeter mode: the flash all the same */
    mem_query_arg("F 4096 100", -1);
    CHECK(flash_is(4096, 100), "49.3 while running: %u received, length %u", host_n, rx_len());
    f_mode = 2;
    mem_query_arg("F 4096 100", -1);
    CHECK(flash_is(4096, 100), "49.3 in multimeter mode: %u received, length %u", host_n, rx_len());
    f_mode = 0;
    f_stopped = 1;
    {
        uint32_t m = S.magic;                            /* safe mode: the length 0 */
        S.magic = MAGIC_SAFE;
        mem_query_arg("F 0 64", -1);
        CHECK(host_n == 4 && rx_len() == 0, "49.4 safe mode: %u received, length %u", host_n, rx_len());
        S.magic = m;
    }
}

/* ---- section 50: CAN finds its polarity (step 50) -----------------------------------------------------------------
 * On CAN RX (or one wire against ground) dominant is the low level; on the pair CANH - CANL it is the high one, and CAN
 * mode had no way to turn the line over. Now a decode that finds no frame with a right CRC is run once more with the
 * other polarity and kept when that reads more frames right (pol=inv in the report), as UART does. */
static void section50(void)
{
    static int8_t can[20000];
    static char rep[16384];
    printf("section 50\n");
    unsigned n = load_any("synth_can.bin", can, sizeof can), good;
    CHECK(n > 1000, "50 synth_can.bin missing");
    f_mode = 0;
    f_stopped = 1;
    f_scpi_arg[0] = 0;
    set("PROTO CAN");
    set("BAUD 125000");
    memcpy(deep, can, n);
    deep_n = n;
    depth_table[1] = n;
    set("RUN");
    unwrap(report(), rep);
    good = count_str(rep, " CRC OK");
    CHECK(S.status == ST_OK && good >= 2 && strstr(rep, " pol=norm "), "50.1 CAN as CAN RX gives it: %u frames right\n%.300s", good, rep);
    for (unsigned k = 0; k < n; k++)                     /* CANH - CANL: dominant high */
        deep[k] = (int8_t)(can[k] == -128 ? 127 : -can[k]);
    set("RUN");
    unwrap(report(), rep);
    CHECK(S.status == ST_OK && count_str(rep, " CRC OK") == good && strstr(rep, " pol=inv "),
          "50.2 the pair, dominant high: %u of %u frames right\n%.300s", count_str(rep, " CRC OK"), good, rep);
    deep_n = 0;
    depth_table[1] = 8000;
    set("BAUD AUTO");
    set("PROTO DMX");
}

/* ---- section 51: Modbus RTU (step 51, from the OpenOSC comparison) --------------------------------------------------
 * The UART decoder reads the bytes in the Format row's format (RTU: 8E1); a silence of 3.5 characters before a start bit
 * begins a frame. A frame's line: its address, its function by name or an exception reply with its code, and whether its
 * CRC-16 is right; "cut" for one the record does not hold from its start. A wrong CRC is an error for the hunt. */
static uint16_t mb_crc(const uint8_t *b, unsigned n)
{
    uint16_t c = 0xFFFF;
    for (unsigned i = 0; i < n; i++) {
        c ^= b[i];
        for (int k = 0; k < 8; k++)
            c = c & 1 ? (uint16_t)(c >> 1 ^ 0xA001) : (uint16_t)(c >> 1);
    }
    return c;
}

static unsigned mb_put(uint8_t *f, const uint8_t *b, unsigned n)   /* the frame with its CRC, low byte first */
{
    uint16_t c = mb_crc(b, n);
    memcpy(f, b, n);
    f[n] = (uint8_t)c;
    f[n + 1] = (uint8_t)(c >> 8);
    return n + 2;
}

static void mb_frame(syn_t *s, const uint8_t *f, unsigned n)       /* 8E1, back to back */
{
    for (unsigned k = 0; k < n; k++) {
        unsigned ones = 0;
        syn_run(s, 0, 1);
        for (unsigned b = 0; b < 8; b++) {
            syn_run(s, (f[k] >> b) & 1, 1);
            ones += (f[k] >> b) & 1;
        }
        syn_run(s, ones & 1, 1);
        syn_run(s, 1, 1);
    }
}

/* the line: `lead` bits of mark, then each frame and 100 bits of silence after it */
static void mb_line(unsigned lead, const uint8_t *const *f, const unsigned *n, unsigned frames)
{
    syn_t s = {sig[0], 8000, 0, 0, 2222};                 /* 115200 baud at 1 MSa/s: 8.68 samples a bit */
    memset(sig[0], 26, sizeof sig[0]);
    syn_run(&s, 1, lead);
    for (unsigned k = 0; k < frames; k++) {
        mb_frame(&s, f[k], n[k]);
        syn_run(&s, 1, 100);
    }
}

static void section51(void)
{
    static const uint8_t req[] = {0x01, 0x03, 0x00, 0x6B, 0x00, 0x03}, rep_[] = {0x01, 0x03, 0x06, 0x02, 0x2B, 0x00, 0x00, 0x00, 0x64},
                         exc[] = {0x01, 0x83, 0x02};
    static char rep[8000];
    uint8_t fa[16], fb[16];
    const uint8_t *f[2] = {fa, fb};
    unsigned n[2];
    char line[PKT_LINE], want[120];
    printf("section 51\n");
    f_mode = 0;
    f_stopped = 1;
    f_scpi_arg[0] = 0;
    deep_n = 0;
    depth_table[1] = 8000;
    set("CH1");

    /* 51.1 the mode: after IR, before Meas; PROTO MOD; the capabilities name it */
    set("PROTO IR");
    row_change(ROW_MODE, 1);
    CHECK(S.proto == P_MODBUS && !strcmp(mode_name(S.proto), "Modbus"), "51.1 after IR: %u '%s'", S.proto, mode_name(S.proto));
    row_change(ROW_MODE, 1);
    CHECK(S.proto == M_MEAS, "51.1 after Modbus: %u", S.proto);
    set("PROTO MODBUS");
    CHECK(S.proto == P_MODBUS && strstr(query("C"), ",IR,Modbus,Meas,"), "51.1 PROTO MODBUS: %u", S.proto);

    /* 51.2 a request and its reply, 8E1 at 115200 */
    set("FORMAT 8E1");
    set("BAUD 115200");
    n[0] = mb_put(fa, req, sizeof req);
    n[1] = mb_put(fb, rep_, sizeof rep_);
    mb_line(100, f, n, 2);
    set("RUN");
    unwrap(report(), rep);
    pkt_line(&S.dec, 0, PKT_HEAD, VIEW_AUTO, 0, line);
    snprintf(want, sizeof want, "\nModbus 1 Read Holding Registers CRC OK : 01 03 00 6B 00 03 %02X %02X\n", fa[6], fa[7]);
    CHECK(S.status == ST_OK && pkt_count(&S.dec) == 2 && !strcmp(line, "1/2 Modbus 1 Read Holding Registers CRC OK") && strstr(rep, want) &&
              count_str(rep, " CRC OK : ") == 2 && pkt_match(&S.dec, 0, F_ANY, 0, 0) && !pkt_match(&S.dec, 1, F_ERR, 0, 0),
          "51.2 request and reply: %u packets, '%s'\n%.400s", pkt_count(&S.dec), line, rep);

    /* 51.3 an exception reply; a wrong CRC (an error for the hunt) */
    n[1] = mb_put(fb, exc, sizeof exc);
    fa[n[0] - 1] ^= 0x10;
    mb_line(100, f, n, 2);
    set("RUN");
    pkt_line(&S.dec, 1, PKT_HEAD, VIEW_AUTO, 0, line);
    CHECK(!strcmp(line, "2/2 Modbus 1 exception 2 Illegal Data Address CRC OK"), "51.3 the exception: '%s'", line);
    pkt_line(&S.dec, 0, PKT_HEAD, VIEW_AUTO, 0, line);
    CHECK(!strcmp(line, "1/2 Modbus 1 Read Holding Registers CRC BAD") && pkt_match(&S.dec, 0, F_ERR, 0, 0) && !pkt_match(&S.dec, 0, F_ANY, 0, 0),
          "51.3 the wrong CRC: '%s'", line);
    fa[n[0] - 1] ^= 0x10;

    /* 51.4 no silence before the first frame: the record does not show where it began */
    mb_line(2, f, n, 2);
    set("RUN");
    pkt_line(&S.dec, 0, PKT_HEAD, VIEW_AUTO, 0, line);
    CHECK(!strcmp(line, "1/2 Modbus cut, 8 bytes"), "51.4 a frame without silence before it: '%s'", line);

    /* 51.5 the same line in UART mode: one packet, as before (the frames are Modbus's alone) */
    mb_line(100, f, n, 2);
    set("PROTO UART");
    set("RUN");
    CHECK(S.status == ST_OK && pkt_count(&S.dec) == 1, "51.5 UART: %u packets", pkt_count(&S.dec));
    set("FORMAT 8N1");
    set("BAUD AUTO");
    set("PROTO DMX");
    memset(sig[0], 0, sizeof sig[0]);
}

/* ---- section 52: a hunt that ends without a find puts the sweep back (step 52) ---------------------------------------
 * A hunt arms single shots (the trigger sweep Single). Found on the device: `:DECode STOP` left it on Single, the scope
 * at "Ready" instead of where it was. Now a hunt stopped by hand (STOP, the Stop key, a new Mode) sets the sweep it began
 * with again; a find keeps Single, so that its capture stays on the screen. */
static void section52(void)
{
    static const uint8_t frame_[4] = {0, 1, 2, 3};
    printf("section 52\n");
    f_mode = 0;
    f_scpi_arg[0] = 0;
    deep_n = 0;
    depth_table[1] = 8000;
    set("PROTO DMX");
    set("BAUD AUTO");
    memset(sig[0], 0, sizeof sig[0]);                    /* a flat line: the hunt finds nothing */

    f_trig[3] = 0;                                       /* 52.1 Auto before, STOP during the hunt */
    f_stopped = 0;
    set("HUNT");
    decode_task(2);
    decode_task(2);
    CHECK(S.hunt != HUNT_OFF && f_trig[3] == 2, "52.1 the hunt arms single shots: hunt %u, sweep %u", S.hunt, f_trig[3]);
    set("STOP");
    CHECK(S.hunt == HUNT_OFF && f_trig[3] == 0, "52.1 STOP: hunt %u, sweep %u (Auto before)", S.hunt, f_trig[3]);

    f_trig[3] = 1;                                       /* 52.2 Normal before, a new Mode during the hunt */
    f_stopped = 0;
    set("HUNT");
    decode_task(2);
    decode_task(2);
    set("PROTO UART");
    CHECK(S.hunt == HUNT_OFF && f_trig[3] == 1, "52.2 a new Mode: hunt %u, sweep %u (Normal before)", S.hunt, f_trig[3]);
    set("PROTO DMX");

    f_trig[3] = 2;                                       /* 52.3 Single before: Single after, and no call for it */
    f_stopped = 0;
    set("HUNT");
    decode_task(2);
    decode_task(2);
    unsigned sweeps = n_sweeps;
    set("STOP");
    CHECK(S.hunt == HUNT_OFF && f_trig[3] == 2 && n_sweeps == sweeps, "52.3 Single before: sweep %u, %u calls", f_trig[3], n_sweeps - sweeps);

    f_trig[3] = 0;                                       /* 52.4 a find: its capture stays, the sweep Single */
    f_stopped = 0;
    syn_dmx(sig[0], 8000, 4 << 8, 40, frame_, 4, 200, 1);
    set("HUNT");
    for (unsigned k = 0; k < 6 && S.hunt != HUNT_OFF; k++) {
        decode_task(2);
        f_stopped = 1;                                   /* (the single shot is taken) */
    }
    CHECK(S.hunt == HUNT_OFF && S.status == ST_OK && f_trig[3] == 2, "52.4 a find: hunt %u, status %u, sweep %u, tries %u, packets %u", S.hunt, S.status,
          f_trig[3], S.tries, pkt_count(&S.dec));
    set("STOP");                                         /* (STOP after a find: only the result goes) */
    CHECK(f_trig[3] == 2, "52.4 STOP after a find: sweep %u", f_trig[3]);
    f_trig[3] = 0;
    f_stopped = 1;
    memset(sig[0], 0, sizeof sig[0]);
}

/* ---- section 53: a waveform from the PC in the generator (step 53) -------------------------------------------------
 * `:DECode GEN CLEAR`, then `GEN L <code> <count>`: runs of a table code (0 = the low output level, 16383 the high one,
 * between them in proportion), then `GEN PLAY <ns>`: the rest of the table at the last code, played at one table sample
 * per <ns> nanoseconds (40 .. 1000000; the DDS step 2^38 / ns). The registers and the table are the ones GEN DMX writes;
 * the output switch, amplitude and offset stay as set. So the PC can play any one-wire protocol into CH1. */
static uint64_t gen_step(void)
{
    return (uint64_t)gen_step_w[2] << 32 | (uint64_t)(gen_step_w[1] & 0xFFFF) << 16 | (gen_step_w[0] & 0xFFFF);
}

static void section53(void)
{
    printf("section 53\n");
    f_mode = 0;
    f_scpi_arg[0] = 0;
    strcpy(f_model, "HDS2202S_LS");

    /* 53.1 runs, then PLAY at 1 us a sample (the DMX frame's rate) */
    gen_n = 0;
    set("GEN CLEAR");
    set("GEN L 0 100");
    set("GEN L 16383 50");
    set("GEN L 8000 10");
    CHECK(gen_n == 160 && gen_table[0] == 0 && gen_table[99] == 0 && gen_table[100] == 16383 && gen_table[149] == 16383 && gen_table[150] == 8000,
          "53.1 the runs: %u samples", gen_n);
    gen_mode_w = 0;
    memset(gen_step_w, 0, sizeof gen_step_w);
    set("GEN PLAY 1000");
    CHECK(gen_n == 8192 && gen_table[8191] == 8000 && gen_step() == 274877907u && gen_mode_w == 1, "53.1 PLAY 1000: %u samples, last %u, step %llu, mode %u",
          gen_n, gen_table[8191], (unsigned long long)gen_step(), gen_mode_w);

    /* 53.2 the step for 50 ns (WS2812) needs the third word; 1 ms a sample (IR) */
    set("GEN CLEAR");
    set("GEN L 16383 8192");
    set("GEN PLAY 50");
    CHECK(gen_step() == 5497558139ull, "53.2 PLAY 50: step %llu (5497558139)", (unsigned long long)gen_step());
    set("GEN PLAY 1000000");
    CHECK(gen_step() == 274878u, "53.2 PLAY 1000000: step %llu (274878)", (unsigned long long)gen_step());

    /* 53.3 what is refused: a code past 16383, a count of 0, a rate outside 40 .. 1000000 ns; runs stop at 8192 */
    set("GEN CLEAR");
    set("GEN L 16384 1");
    set("GEN L 5 0");
    set("GEN L 5 x");
    CHECK(gen_n == 0, "53.3 refused runs wrote %u samples", gen_n);
    set("GEN L 7 9000");
    CHECK(gen_n == 8192, "53.3 a run past the table's end: %u samples", gen_n);
    memset(gen_step_w, 0, sizeof gen_step_w);
    gen_mode_w = 0;
    set("GEN PLAY 39");
    set("GEN PLAY 1000001");
    set("GEN PLAY");
    CHECK(!gen_step() && !gen_mode_w, "53.3 refused rates set step %llu, mode %u", (unsigned long long)gen_step(), gen_mode_w);

    /* 53.4 a model without a generator: nothing */
    strcpy(f_model, "HDS2202_LS");
    gen_n = 0;
    gen_mode_w = 0;
    set("GEN CLEAR");
    set("GEN L 0 10");
    set("GEN PLAY 1000");
    CHECK(gen_n == 0 && !gen_mode_w, "53.4 no generator: %u samples, mode %u", gen_n, gen_mode_w);
    strcpy(f_model, "HDS2202S_LS");

    /* 53.5 GEN DMX and GEN OFF as before */
    gen_n = 0;
    set("GEN DMX");
    CHECK(gen_n == 8192 && gen_table[0] == 0 && gen_table[176] == 0x3FFF, "53.5 GEN DMX: %u samples", gen_n);
    set("GEN OFF");
}

/* ---- section 54: each packet's time from the trigger (item 10) ---------------------------------------------------
 * "trig=<time> " in front of a packet's line in `:DECode?` and DECODE.TXT (and on USART0): the packet's first sample (its
 * BREAK, else its first byte) less the trigger's index (ana_trig_index: n/2 - K - offset x samples per division, from the
 * settings at the decode), over the sample rate; in us, with ns as three decimals above 1 MSa/s, a sign always. Only with
 * positions (Screen memory = Strips) and settings it can read: not in roll mode, not for a time base name it cannot read. */
static void section54(void)
{
    static char rep[20000];
    static uint8_t bytes[16];
    const char *keep_tb = tb_text[f_tb_idx];
    printf("section 54\n");
    f_mode = 0;
    f_stopped = 1;
    f_roll = 0;
    f_hpos = 0;
    f_rate_idx = 13;                                     /* 1 MSa/s */
    f_depth_idx = 1;
    depth_table[1] = 8000;
    tb_text[f_tb_idx] = "500us";
    for (unsigned k = 0; k < sizeof bytes; k++)
        bytes[k] = (uint8_t)k;
    set("PROTO DMX");
    set("BAUD 250000");

    /* 54.1 ten frames 792 us apart, the first BREAK at sample 160 (40 bits of lead at 4 samples a bit); 8K, 500 us/div,
     * offset 0: the trigger at 3936 */
    strips_set(1);
    memset(sig[0], 26, sizeof sig[0]);
    syn_dmx(sig[0], 8000, 4 << 8, 40, bytes, 10, 20, 10);
    set("RUN");
    unwrap(report(), rep);
    CHECK(S.status == ST_OK && S.dec.use_ll && strstr(rep, "\ntrig=-3776us DMX n=9 brk=100us mab=12us len=552us b2b=792us!: 1 2 3 ") &&
          strstr(rep, "\ntrig=-2984us DMX n=9 ") && strstr(rep, "\ntrig=+184us DMX n=9 ") && count_str(rep, "\ntrig=") == pkt_count(&S.dec),
          "54.1 the frames' times: %.300s", strchr(rep, '\n'));

    /* 54.2 offset +2 div (hpos 50): the trigger 1000 samples earlier. The times are the decode's: a change of the offset after
     * it (a pan of the stopped capture) does not move them */
    f_hpos = 50;
    set("RUN");
    f_hpos = 0;
    unwrap(report(), rep);
    CHECK(strstr(rep, "\ntrig=-2776us DMX n=9 ") && strstr(rep, "\ntrig=+1184us DMX n=9 "), "54.2 offset +2 div: %.200s", strchr(rep, '\n'));

    /* 54.3 4K: K = 48, the trigger at 1952 */
    f_depth_idx = 0;
    set("RUN");
    unwrap(report(), rep);
    CHECK(strstr(rep, "\ntrig=-1792us DMX n=9 ") != NULL, "54.3 4K: %.200s", strchr(rep, '\n'));
    f_depth_idx = 1;

    /* 54.4 none: the short list (no positions), roll mode, a time base name it cannot read */
    strips_set(0);
    set("RUN");
    CHECK(S.status == ST_OK && !strstr(report(), "trig="), "54.4 the short list: %.200s", strchr(reply, '\n'));
    strips_set(1);
    f_roll = 1;
    set("RUN");
    CHECK(S.status == ST_OK && !strstr(report(), "trig="), "54.4 roll mode: %.200s", strchr(reply, '\n'));
    f_roll = 0;
    tb_text[f_tb_idx] = "?";
    set("RUN");
    CHECK(S.status == ST_OK && !strstr(report(), "trig="), "54.4 a time base it cannot read: %.200s", strchr(reply, '\n'));
    tb_text[f_tb_idx] = "500us";

    /* 54.5 the text: us, three decimals (ns) above 1 MSa/s, a sign always */
    {
        char t[24];
        static const struct { int32_t d; uint8_t rate; const char *want; } c[] = {
            {-3776, 13, "-3776us"}, {0, 13, "+0us"}, {184, 13, "+184us"}, {-3776, 5, "-60.416us"}, {7, 3, "+0.056us"},
            {-1, 0, "-0.001us"}, {4000, 22, "+800000us"}, {-1234, 9, "-123.400us"},
        };
        for (unsigned i = 0; i < sizeof c / sizeof c[0]; i++) {
            *trig_text(t, c[i].d, RATES[c[i].rate]) = 0;
            CHECK(!strcmp(t, c[i].want), "54.5 %d samples at %u Sa/s: '%s' ('%s')", (int)c[i].d, (unsigned)RATES[c[i].rate], t, c[i].want);
        }
    }

    /* 54.6 DECODE.TXT: "t=<s since power-on> trig=<time> DMX ..." */
    log_len = 0;
    log_text[0] = 0;
    set("FILTER DMX");
    set("LOG ON");
    f_stopped = 0;
    set("HUNT");
    decode_task(2);
    f_stopped = 1;
    decode_task(2);
    CHECK(S.logged >= 1 && strstr(log_text, " trig=-3776us DMX n=9 ") != NULL, "54.6 the log: %u rows, %.200s", S.logged, log_text);
    set("STOP");
    set("LOG OFF");
    set("FILTER ANY");

    /* 54.7 the Details list's title has the packet's time ("PACKET 1/10 -3776us"); the Hex view's (every event) has none */
    set("RUN");
    S.view = VIEW_AUTO;
    S.pkt = 0;
    res_toggle();
    sdraw();
    CHECK(list_open() && any_drawn("PACKET 1/10 -3776us"), "54.7 Details of the first frame: '%s'", drawn[0]);
    res_toggle();
    S.pkt = 5;
    res_toggle();
    sdraw();
    CHECK(list_open() && any_drawn("PACKET 6/10 +184us"), "54.7 Details of the sixth frame: '%s'", drawn[0]);
    res_toggle();
    S.pkt = 0;
    S.view = VIEW_HEX;
    res_toggle();
    sdraw();
    {
        int timed = 0;
        for (unsigned i = 0; i < n_draws; i++)
            timed |= strstr(drawn[i], "EVENTS ") && strstr(drawn[i], "us");
        CHECK(list_open() && any_drawn("EVENTS ") && !timed, "54.7 the Hex view's Details: '%s'", drawn[0]);
    }
    res_toggle();
    S.view = VIEW_AUTO;

    strips_set(0);
    tb_text[f_tb_idx] = keep_tb;
    set("BAUD AUTO");
}

/* ---- section 55: the polarity of a UART-type decode (step 55) ---------------------------------------------------
 * Records of the generator's DMX frames (50 slots, 4096 us apart, a long idle between them) taken on the scope at 1 MSa/s
 * (tools/gen_protocol_test.py dmx_1M_refresh, 2026-12-07): two that begin inside a frame and one that begins in the
 * idle. Read the right way up, the bytes before the decoder is in step (no idle of a whole frame, no BREAK yet) have
 * framing errors; read upside down the rest is rubbish without framing errors. The polarity is chosen by the bytes after
 * the decoder got in step: both clean = the set polarity stays. Before step 55 the two first records came out pol=inv. */
static void section55(void)
{
    static char rep[20000];
    static const char *const rec[] = {"data/gen_dmx50_1M_pol_inv_0.bin", "data/gen_dmx50_1M_pol_inv_1.bin",
                                      "data/gen_dmx50_1M_pol_norm.bin"};
    printf("section 55\n");
    f_mode = 0;
    f_stopped = 1;
    f_rate_idx = 13;                                     /* 1 MSa/s */
    f_depth_idx = 1;
    depth_table[1] = 8000;
    set("PROTO DMX");
    set("BAUD 250000");
    set("FORMAT 8N1");
    for (unsigned r = 0; r < 3; r++) {
        if (!load(rec[r], 0)) {
            SKIP("55 %s missing", rec[r]);
            continue;
        }
        for (int strips = 1; strips >= 0; strips--) {
            strips_set(strips);
            set("RUN");
            unwrap(report(), rep);
            untrig(rep);
            CHECK(S.status == ST_OK && !S.dec.invert && strstr(rep, " pol=norm ") && strstr(rep, "\nDMX n=50 brk=176us mab=12us") &&
                  !strstr(rep, "\nSC "), "55 %s, strips %s: pol=%s\n%.300s", rec[r], strips ? "on" : "off", S.dec.invert ? "inv" : "norm",
                  strchr(rep, '\n'));
        }
    }
    strips_set(0);
    set("BAUD AUTO");
}
