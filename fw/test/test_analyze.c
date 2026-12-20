/* Host test for fw/analyze.c with synthetic signals.
 *
 *   gcc -O2 -Wall -I.. -o test_analyze test_analyze.c ../decoder.c ../packets.c ../proto.c -lm
 *   test_analyze
 *
 * The firmware interface is replaced by a fake: the "FIFO" serves arrays, FPGA writes are
 * recorded (reference trace R4, generator table), the FIL buffer is a static array.
 * Checks: Meas on a trapezoid wave pair (frequency, duty, widths, rise / fall, delay, overshoot),
 * FFT peak position and level, Math CH1-CH2 columns, Mask pass / fail, and the generator's DMX and
 * RDM tables decoded back with the real UART decoder (decoder.c + packets.c).
 */
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* ---- fake firmware (replaces fw_api.h) ---- */
#define FW_API_H
static uint32_t fil_fs;                                  /* FIL.fs: 0 = no file open */
static uint8_t fil_buf[4096];
static uint8_t ch_on[2] = {1, 1};
static int16_t ch_pos[2];
static uint32_t ch_vdiv[2][2] = {{0, 0x3FF00000u}, {0, 0x3FF00000u}};   /* 1.0 V/div (double) */
static uint32_t win_start;
static float win_spc = 8000.0f / 300.0f;
static int32_t win_c0 = 0, win_c1 = 299;
static uint32_t gen_table_ok = 1;
static uint16_t gen_tab[8192];
static unsigned gen_n, ref_n, ref_c0, ref_c1, reg75;
static uint8_t ref_hi[301], ref_lo[301];
static uint32_t dds_inc;
static uint32_t dds48_lo;                                /* (Bode) the whole 48-bit word, and the columns of each reference slot */
static uint16_t dds48_hi;
static int ref_slot;
static int8_t bode_ref[4][301];
static void fake_write(int reg, int v)
{
    if (reg == 0x80) dds48_lo = (dds48_lo & ~0xFFFFu) | (uint16_t)v;
    if (reg == 0x81) dds48_lo = (dds48_lo & 0xFFFFu) | (uint32_t)(uint16_t)v << 16;
    if (reg == 0x82) dds48_hi = (uint16_t)v;
    if (reg == 0x72) ref_slot = v & 3;
    if (reg == 0x74 && ref_n >= 1 && ref_n < 301) bode_ref[ref_slot][ref_n - 1] = (int8_t)(v >> 8);
    switch (reg) {
    case 0x83: gen_n = 0; break;
    case 0x84: if (gen_n < 8192) gen_tab[gen_n++] = (uint16_t)v; break;
    case 0x80: dds_inc = (dds_inc & ~0xFFFFu) | (uint16_t)v; break;
    case 0x81: dds_inc = (dds_inc & 0xFFFFu) | (uint32_t)(uint16_t)v << 16; break;
    case 0x73: if (v) ref_n = 0; break;
    case 0x74: if (ref_n < 301) { ref_hi[ref_n] = (uint8_t)(v >> 8); ref_lo[ref_n] = (uint8_t)v; ref_n++; } break;
    case 0x7D: ref_c0 = (unsigned)v; break;
    case 0x7E: ref_c1 = (unsigned)v; break;
    case 0x75: reg75 = (unsigned)v; break;
    }
}
static void fake_nop(void) {}
#define FW_FIL_U32(off)    (fil_fs)
#define FW_FIL_BUF         (fil_buf)
#define FW_CH_ON(ch)       (ch_on[(ch) & 1])
#define FW_CH_POS(ch)      (ch_pos[(ch) & 1])
#define FW_CH_VDIV_W(ch)   (ch_vdiv[(ch) & 1])
#define FW_WIN_START       (win_start)
#define FW_WIN_SPC         (win_spc)
#define FW_WIN_C0          (win_c0)
#define FW_WIN_C1          (win_c1)
static uint8_t ref_shown[4];                             /* the stock firmware's own references: shown, loaded */
static uint32_t ref_valid[4];
#define FW_REF_SHOWN(i)    (ref_shown[(i) & 3])
#define FW_REF_VALID(i)    (ref_valid[(i) & 3])
#define fw_fpga_write      fake_write
#define fw_ref_mask_update fake_nop
#define fw_gen_program     fake_nop
#define FW_GEN_TABLE_OK    (gen_table_ok)

/* (Bode) the scope the sweep drives: time base and V/div by steps, the millisecond tick, the forced trigger.
 * The fake's time bases run 5 ns .. 1000 s in 1-2-5 steps, index 0 the fastest; fw_tb_step(+1) goes slower.
 * V/div 10 mV .. 10 V in 1-2-5 steps; fw_ch_vdiv_step(ch, +1, 1) goes to the smaller V/div (as scope_lists.c's row
 * shows: right = -1 = larger). */
static uint8_t tb_idx = 18, vd_idx[2] = {6, 6};
static char tb_names[37][8];
static uint32_t fake_ms;
static unsigned gen_programs, tb_steps, vd_steps, forces;
static const double VD[10] = {0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10};
static double tb_sec(int i) { static const double m[3] = {5, 10, 20}; return m[i % 3] * pow(10, i / 3) * 1e-9; }
static void vd_put(int ch)
{
    double v = VD[vd_idx[ch]];
    memcpy(ch_vdiv[ch], &v, 8);
}
static void fake_tb_step(int d)
{
    int i = tb_idx + (d > 0 ? 1 : -1);
    tb_steps++;
    if (i >= 0 && i < 37)
        tb_idx = (uint8_t)i;
}
static void fake_vdiv_step(int ch, int d, int one)
{
    int i = vd_idx[ch & 1] - (d > 0 ? 1 : -1);
    vd_steps++;
    if (i >= 0 && i < 10)
        vd_idx[ch & 1] = (uint8_t)i;
    vd_put(ch & 1);
}
static void fake_vdiv_done(int ch) {}
static int fake_force(int x) { forces++; return 1; }
static void fake_gen_program(void) { gen_programs++; }
static int has_gen = 1;
static int fake_has_gen(void) { return has_gen; }
#define FW_TB_IDX          (tb_idx)
#define FW_TB_COUNT        37u
#define FW_TB_TEXT(i)      ((const char *)tb_names[(i) < 37 ? (i) : 0])
#define FW_MS              (fake_ms)
#define fw_tb_step         fake_tb_step
#define fw_ch_vdiv_step    fake_vdiv_step
#define fw_ch_vdiv_done    fake_vdiv_done
#define fw_trig_force      fake_force
#define fw_has_generator   fake_has_gen
#define fw_popup_clear     fake_nop
static uint8_t gen_wave;
static int32_t gen_ampl = 1000;
static uint32_t gen_on;
static char gen_outs[64];
static int fake_gen_out(const char *s)                    /* the log holds the first calls only: the tests that read it empty it first */
{
    gen_on = s[1] == 'N';
    if (strlen(gen_outs) + strlen(s) + 2 <= sizeof gen_outs) {
        strcat(gen_outs, s);
        strcat(gen_outs, " ");
    }
    return 3;
}
static void fake_gen_clamp(void) { if (gen_ampl > 5000) gen_ampl = 5000; if (gen_ampl < 20) gen_ampl = 20; }
#define FW_GEN_WAVE        (gen_wave)
#define FW_GEN_AMPL        (gen_ampl)
#define FW_GEN_ON          (gen_on)
#define fw_gen_out         fake_gen_out
#define fw_gen_clamp       fake_gen_clamp
/* (the Bode plot screen) what it draws: the texts with their places, and the fills */
static char pl_texts[64][40];
static int pl_tx[64], pl_ty[64], pl_tcol[64], pl_n, pl_fills;
static unsigned char pl_fb[240][320];
static void fake_text(int x, int y, const char *s, int font, int col, int bg, void *fb)
{
    if (pl_n < 64) {
        snprintf(pl_texts[pl_n], 40, "%s", s);
        pl_tx[pl_n] = x; pl_ty[pl_n] = y; pl_tcol[pl_n] = col; pl_n++;
    }
}
static unsigned fake_text_w(const char *s, int font) { return 6u * (unsigned)strlen(s); }
#define fw_draw_text       fake_text
#define fw_text_width      fake_text_w
#undef fw_gen_program
#define fw_gen_program     fake_gen_program

#include "../analyze.c"
#include "packets.h"

static int8_t sig[2][8000];

/* (Bode) the area strips free: there (fa_on) or not; a new generation when it is "lost" */
static uint8_t fa_mem[FA_BYTES], fa_gen_v = 1;
static int fa_on;
uint8_t *fa_claim(uint8_t *gen) { *gen = fa_gen_v; return fa_on ? fa_mem : 0; }

void menu_fill(uint8_t *fb, int x, int y, int w, int h, unsigned colour)
{
    pl_fills++;
    for (int yy = y; yy < y + h; yy++)
        for (int xx = x; xx < x + w; xx++)
            if (xx >= 0 && xx < 320 && yy >= 0 && yy < 240)
                pl_fb[yy][xx] = (unsigned char)colour;
}

uint32_t fifo_read(int ch, uint32_t n, feed_fn feed, void *ctx)
{
    for (uint32_t i = 0; i < n; i++)
        feed(ctx, sig[ch & 1][i]);
    return 0;
}

uint32_t fifo_read2(uint32_t n, feed2_fn feed, void *ctx)
{
    for (uint32_t i = 0; i < n; i++)
        feed(ctx, sig[0][i], sig[1][i]);
    return 0;
}

static int failures;
#define CHECK(cond, ...) do { if (!(cond)) { failures++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

static double noise(void)
{
    static uint32_t s = 12345;
    s = s * 1664525u + 1013904223u;
    return ((s >> 8) & 0xFFFF) / 65536.0 - 0.5;
}

/* trapezoid: period P samples, high for H (between 50 % points), 10-90 % rise R, base..top */
static int8_t trap(double t, double P, double H, double R, int base, int top, double ovs)
{
    double ramp = R / 0.8, x = fmod(t, P);
    if (x < 0)
        x += P;
    double v;                                             /* 50 % points at ramp/2 and H + ramp/2 */
    if (x < ramp)
        v = x / ramp;
    else if (x < H)
        v = 1;
    else if (x < H + ramp)
        v = 1 - (x - H) / ramp;
    else
        v = 0;
    if (x >= ramp && x < ramp + 3)
        v += ovs;                                         /* short overshoot after the rise */
    double s = base + v * (top - base) + noise();
    return (int8_t)lrint(s);
}

static void print_lines(ana_t *a, int mode, int opt, int ch)
{
    char line[PKT_LINE];
    for (unsigned l = 0; l < 4; l++)
        if (ana_line(a, mode, opt, ch, l, line))
            printf("  | %s\n", line);
}

static void test_meas(void)
{
    static uint32_t st[ANA_STATE_SIZE / 4];
    ana_t *a = (ana_t *)st;
    /* 1 MSa/s, 1 kHz (P 1000 samples), 30 % duty, rise 8 us, CH2 delayed 50 us, 10 % overshoot */
    for (int i = 0; i < 8000; i++) {
        sig[0][i] = trap(i - 100, 1000, 300, 8, -50, 50, 0.1);
        sig[1][i] = trap(i - 150, 1000, 300, 8, -40, 60, 0);
    }
    ana_reset(a);
    ana_run(a, M_MEAS, 0, 0, 8000, 1000000);
    print_lines(a, M_MEAS, 0, 0);
    float f = 1e6f / a->m[0].per;
    CHECK(fabsf(f - 1000) < 1, "freq %f", f);
    CHECK(fabsf(duty(&a->m[0]) - 30) < 0.5f, "duty %f", duty(&a->m[0]));
    CHECK(fabsf(a->m[0].rise - 8) < 1.0f, "rise %f", a->m[0].rise);
    CHECK(fabsf(a->m[0].fall - 8) < 1.0f, "fall %f", a->m[0].fall);
    CHECK(fabsf(a->delay - 50) < 1.0f, "delay %f", a->delay);
    CHECK(a->has2, "CH2 not measured");
    float over = 100.0f * (a->m[0].mx - a->m[0].top) / (a->m[0].top - a->m[0].base);
    CHECK(over > 7 && over < 13, "overshoot %f", over);
    /* CH2 leading CH1: negative delay */
    for (int i = 0; i < 8000; i++)
        sig[1][i] = trap(i - 70, 1000, 300, 8, -40, 60, 0);
    ana_run(a, M_MEAS, 0, 0, 8000, 1000000);
    CHECK(fabsf(a->delay + 30) < 1.0f, "negative delay %f", a->delay);
    CHECK(a->runs == 2 && a->st[0].lo > 999 && a->st[0].hi < 1001, "stats");
    /* CH2's first edge more than half a period before CH1's: still the nearest edge, +150 (it was -850) */
    for (int i = 0; i < 8000; i++) {
        sig[0][i] = trap(i - 900, 1000, 300, 8, -50, 50, 0);
        sig[1][i] = trap(i - 50, 1000, 300, 8, -40, 60, 0);
    }
    ana_reset(a);
    ana_run(a, M_MEAS, 0, 0, 8000, 1000000);
    CHECK(fabsf(a->delay - 150) < 1.0f, "delay past half a period back: %f", a->delay);
    ana_reset(a);
    for (int i = 0; i < 8000; i++)
        sig[1][i] = trap(i - 150, 1000, 300, 8, -40, 60, 0), sig[0][i] = trap(i - 100, 1000, 300, 8, -50, 50, 0.1);
    ana_run(a, M_MEAS, 0, 0, 8000, 1000000);
    ana_run(a, M_MEAS, 0, 0, 8000, 1000000);
    /* flat */
    memset(sig[0], 5, sizeof sig[0]);
    ana_run(a, M_MEAS, 0, 0, 8000, 1000000);
    CHECK(a->err == E_FLAT, "flat not detected");
}

static void test_fft(void)
{
    static uint32_t st[ANA_STATE_SIZE / 4];
    ana_t *a = (ana_t *)st;
    double fbin = 100.0;                                 /* bin 100 of 1024 */
    for (int opt = 0; opt < 2; opt++) {
        for (int i = 0; i < 8000; i++)
            sig[0][i] = (int8_t)lrint(10 + 100 * sin(2 * M_PI * fbin * i / 1024) + noise());
        ana_reset(a);
        ana_run(a, M_FFT, opt, 0, 8000, 1024000);       /* 1 kHz per bin */
        print_lines(a, M_FFT, opt, 0);
        CHECK(fabsf(a->peak_f - 100000) < 1100, "peak f %f", a->peak_f);
        CHECK(fabsf(a->peak_db) < 1.0f, "peak level %f dB (opt %d)", a->peak_db, opt);
        int col = 0;
        while ((unsigned)(col + 1) * 512 / 300 <= 100)  /* the column holding bin 100 */
            col++;
        CHECK((int8_t)ref_hi[1 + col] > 95, "R4 at the peak column: %d", (int8_t)ref_hi[1 + col]);
        CHECK((int8_t)ref_lo[1 + 250] < 0, "R4 far from the peak: %d", (int8_t)ref_lo[1 + 250]);
    }
    /* -40 dB tone */
    for (int i = 0; i < 8000; i++)
        sig[0][i] = (int8_t)lrint(1.0 * sin(2 * M_PI * 50.0 * i / 1024) + noise() * 0.2);
    ana_reset(a);
    ana_run(a, M_FFT, 0, 0, 8000, 1024000);
    printf("  -40 dB tone: peak %.0f Hz %.1f dB\n", a->peak_f, a->peak_db);
    CHECK(fabsf(a->peak_db + 40) < 3, "small tone %f dB", a->peak_db);
    fil_fs = 1;                                          /* a file is open: no scratch */
    ana_run(a, M_FFT, 0, 0, 8000, 1024000);
    CHECK(a->err == E_BUSY, "busy not reported");
    fil_fs = 0;
}

static void test_math_mask(void)
{
    static uint32_t st[ANA_STATE_SIZE / 4];
    ana_t *a = (ana_t *)st;
    ch_pos[0] = 25;                                      /* CH1 zero at +1 div, CH2 at -2 div */
    ch_pos[1] = -50;
    for (int i = 0; i < 8000; i++) {
        sig[0][i] = (int8_t)(25 + (i < 4000 ? 40 : 0));
        sig[1][i] = (int8_t)(-50 + (i < 2000 ? 20 : 0));
    }
    ana_reset(a);
    ref_shown[1] = ref_shown[3] = 1;                     /* the stock firmware shows its R2 and its R4 */
    ref_valid[1] = ref_valid[3] = 1;
    ana_run(a, M_MATH, 0, 0, 8000, 1000000);
    /* our trace takes slot R4: the stock R4 is no longer loaded (it would show our trace), R2 stays */
    CHECK(ref_valid[3] == 0 && ref_valid[1] == 1 && ref_shown[3] == 1 && (reg75 & 0xF) == 0xA, "stock references after a Math run: loaded %u %u, mask %X",
          (unsigned)ref_valid[1], (unsigned)ref_valid[3], reg75);
    ref_shown[1] = ref_shown[3] = 0;
    ref_valid[1] = 0;
    /* columns: 0..74 -> 40-20 = 20, 75..149 -> 40, 150.. -> 0; drawn around CH1 zero (25) */
    CHECK((int8_t)ref_hi[1 + 10] == 45 && (int8_t)ref_lo[1 + 10] == 45, "col 10: %d %d", (int8_t)ref_hi[11], (int8_t)ref_lo[11]);
    CHECK((int8_t)ref_hi[1 + 100] == 65, "col 100: %d", (int8_t)ref_hi[101]);
    CHECK((int8_t)ref_hi[1 + 200] == 25, "col 200: %d", (int8_t)ref_hi[201]);
    CHECK(ref_c0 == 0 && ref_c1 == 299 && (reg75 & 8), "R4 header / shown");
    ana_run(a, M_MATH, 1, 0, 8000, 1000000);              /* 1+2 */
    CHECK((int8_t)ref_hi[1 + 10] == 85, "1+2 col 10: %d", (int8_t)ref_hi[11]);
    ch_vdiv[1][1] = 0x40000000u;                         /* CH2 at 2 V/div: its 20 codes = 40 of CH1 */
    ana_run(a, M_MATH, 0, 0, 8000, 1000000);
    CHECK((int8_t)ref_hi[1 + 10] == 25, "1-2 scaled col 10: %d", (int8_t)ref_hi[11]);
    ch_vdiv[1][1] = 0x3FF00000u;
    for (int k = 0; k < 4; k++)                          /* average converges to the mean */
        ana_run(a, M_MATH, 2, 0, 8000, 1000000);
    CHECK((int8_t)ref_hi[1 + 10] == 65 && a->avg_n == 4, "avg col 10: %d n %u", (int8_t)ref_hi[11], a->avg_n);
    print_lines(a, M_MATH, 2, 0);
    ana_reset(a);                                        /* envelope: widest of two captures */
    ana_run(a, M_MATH, 3, 0, 8000, 1000000);
    sig[0][300] = 100;                                   /* column 11 */
    sig[0][3000] = -100;                                 /* column 112 */
    ana_run(a, M_MATH, 3, 0, 8000, 1000000);
    sig[0][300] = sig[0][3000] = 65;
    ana_run(a, M_MATH, 3, 0, 8000, 1000000);
    CHECK((int8_t)ref_hi[1 + 11] == 100 && (int8_t)ref_lo[1 + 112] == -100 && a->avg_n == 3,
          "envelope %d %d n %u", (int8_t)ref_hi[12], (int8_t)ref_lo[113], a->avg_n);
    print_lines(a, M_MATH, 3, 0);

    /* mask: learn a sine, pass the same with noise, fail with a glitch */
    for (int i = 0; i < 8000; i++)
        sig[0][i] = (int8_t)lrint(60 * sin(2 * M_PI * i / 2000.0));
    ana_reset(a);
    CHECK(ana_run(a, M_MASK, 1, 0, 8000, 1000000) == 0 && a->err == E_NOMASK, "mask before learn");
    CHECK(ana_learn(a, 1, 0, 8000), "learn");
    for (int i = 0; i < 8000; i++)
        sig[0][i] = (int8_t)lrint(60 * sin(2 * M_PI * i / 2000.0) + noise() * 4);
    CHECK(ana_run(a, M_MASK, 1, 0, 8000, 1000000) == 0, "noisy copy should pass");
    sig[0][5000] = 100;
    CHECK(ana_run(a, M_MASK, 1, 0, 8000, 1000000) == 1, "glitch should fail");
    CHECK(a->fail_col == (5000 * 300 / 8000) / 2, "fail column %u", a->fail_col * 2);
    print_lines(a, M_MASK, 1, 0);
    fil_buf[100] ^= 1;                                   /* buffer reused by a file save */
    ana_run(a, M_MASK, 1, 0, 8000, 1000000);
    CHECK(a->err == E_NOMASK, "clobbered mask not detected");
    ch_pos[0] = ch_pos[1] = 0;
}

/* ---- Pulse: the software pulse trigger (step 12) ---- */

/* 1 kHz at `spp` samples a period, `high` samples high, -50..50, on CH1 */
static void pulses(int phase, int spp, int high)
{
    for (int i = 0; i < 8000; i++)
        sig[0][i] = trap(i - phase, spp, high, 8, -50, 50, 0);
}

static void level(int from, int to, int code)
{
    for (int i = from; i < to; i++)
        sig[0][i] = (int8_t)code;
}

static double after(const char *line, const char *key)       /* the number behind key in a line; -1 = the key is not there */
{
    const char *at = strstr(line, key);
    return at ? atof(at + strlen(key)) : -1.0;
}

#define PK(kind, pol) ((kind) * 2 + (pol))        /* as analyze.c: kind 1 short, 2 long, 3 runt; pol 1 = the high one */
#define PRUN(opt) ana_run(a, M_PULSE, (opt), 0, 8000, 1000000)

static void test_pulse(void)
{
    static uint32_t st[ANA_STATE_SIZE / 4];
    ana_t *a = (ana_t *)st;
    char line[PKT_LINE];
    ch_pos[0] = ch_pos[1] = 0;
    ana_reset(a);
    CHECK(!strcmp(ana_name(M_PULSE), "Pulse") && ana_opts(M_PULSE) == 4, "name %s, %d options", ana_name(M_PULSE), ana_opts(M_PULSE));
    CHECK(!strcmp(ana_opt(M_PULSE, 0), "Any") && !strcmp(ana_opt(M_PULSE, 1), "Short") && !strcmp(ana_opt(M_PULSE, 2), "Long") &&
          !strcmp(ana_opt(M_PULSE, 3), "Runt"), "option names");
    CHECK(M_PULSE == M_MASK + 1 && M_BODE == M_PULSE + 1 && M_END == M_BODE + 1, "Bode (2026-12-12) came after Pulse: the others keep their numbers");

    /* before Learn: nothing stops, and the line says what to do */
    pulses(100, 1000, 300);
    CHECK(PRUN(0) == 0 && a->err == E_NOLIM, "before learn: err %d", a->err);
    CHECK(ana_line(a, M_PULSE, 0, 0, 0, line) && strstr(line, "Learn"), "the line before learn: %s", line);
    CHECK(!ana_line(a, M_PULSE, 0, 0, 1, line), "a second line before learn");

    /* Learn on a good capture: 300 us high, 700 us low */
    CHECK(ana_learn_pulse(a, 0, 8000, 1000000) == 1 && a->err == E_OK, "learn: err %d", a->err);
    CHECK(fabsf(a->pr.w[1][0] - 300e-6f) < 2e-6f && fabsf(a->pr.w[1][1] - 300e-6f) < 2e-6f, "+W %g..%g", a->pr.w[1][0], a->pr.w[1][1]);
    CHECK(fabsf(a->pr.w[0][0] - 700e-6f) < 2e-6f && fabsf(a->pr.w[0][1] - 700e-6f) < 2e-6f, "-W %g..%g", a->pr.w[0][0], a->pr.w[0][1]);
    CHECK(a->pr.top > 45 && a->pr.top < 55 && a->pr.base < -45 && a->pr.base > -55, "levels %d %d", a->pr.top, a->pr.base);
    CHECK(ana_line(a, M_PULSE, 0, 0, 0, line) && fabs(after(line, "+W ") - 300) < 1 && fabs(after(line, "-W ") - 700) < 1 &&
          !strstr(line, ".."), "the limits' line: %s", line);
    print_lines(a, M_PULSE, 0, 0);

    /* the same signal passes at any phase, with every option; the cut pulses at the ends are no alarm */
    for (int ph = 0; ph < 1000; ph += 37) {
        pulses(ph, 1000, 300);
        for (int opt = 0; opt < 4; opt++)
            CHECK(PRUN(opt) == 0 && a->err == E_OK, "good capture, phase %d, option %d: kind %d width %f at %u", ph, opt, a->pk, a->pw, (unsigned)a->pat);
    }
    CHECK(a->runs == 28 * 4 && a->fails == 0, "runs %u fails %u", (unsigned)a->runs, (unsigned)a->fails);
    CHECK(ana_line(a, M_PULSE, 0, 0, 1, line) && strstr(line, "pass 112") && strstr(line, "hit 0"), "the counts' line: %s", line);
    CHECK(!ana_line(a, M_PULSE, 0, 0, 2, line), "a hit line without a hit: %s", line);

    /* the tolerance: 5 % wider passes, 17 % wider is long, 17 % narrower is short */
    pulses(100, 1000, 315);
    CHECK(PRUN(0) == 0, "5 %% wider: kind %d", a->pk);
    pulses(100, 1000, 350);
    CHECK(PRUN(0) == 1 && a->pk == PK(2, 1) && fabsf(a->pw - 350) < 2, "17 %% wider: kind %d width %f", a->pk, a->pw);
    CHECK(PRUN(2) == 1 && PRUN(1) == 0 && PRUN(3) == 0, "17 %% wider: Long only");
    pulses(100, 1000, 250);
    CHECK(PRUN(1) == 1 && a->pk == PK(1, 1) && PRUN(2) == 0 && PRUN(3) == 0, "17 %% narrower: kind %d", a->pk);

    /* a glitch of 20 samples in a low stretch: the glitch itself is what is reported, not the cut low time around it */
    pulses(100, 1000, 300);
    level(2600, 2620, 50);
    CHECK(PRUN(0) == 1 && a->pk == PK(1, 1) && fabsf(a->pw - 20) < 2 && a->pat >= 2598 && a->pat <= 2601,
          "glitch: kind %d width %f at %u", a->pk, a->pw, (unsigned)a->pat);
    CHECK(a->pcol == 2600 * 300 / 8000, "glitch column %u", a->pcol);
    CHECK(ana_line(a, M_PULSE, 0, 0, 2, line) && fabs(after(line, "short +W ") - 20) < 0.5 && strstr(line, "us at div 3.9"),
          "the hit's line: %s", line);
    print_lines(a, M_PULSE, 0, 0);
    CHECK(PRUN(1) == 1 && PRUN(2) == 0 && PRUN(3) == 0, "glitch: Short only");

    /* a pulse that is missing: the low time is long */
    pulses(100, 1000, 300);
    level(3090, 3420, -50);
    CHECK(PRUN(0) == 1 && a->pk == PK(2, 0) && fabsf(a->pw - 1700) < 3 && a->pat >= 2403 && a->pat <= 2407,
          "missing pulse: kind %d width %f at %u", a->pk, a->pw, (unsigned)a->pat);
    CHECK(PRUN(2) == 1 && PRUN(1) == 0 && PRUN(3) == 0, "missing pulse: Long only");
    CHECK(PRUN(2) == 1 && ana_line(a, M_PULSE, 2, 0, 2, line) && fabs(after(line, "long -W ") - 1.7) < 0.01 && strstr(line, "ms at div"),
          "the hit's line: %s", line);

    /* a runt: a bump to 60 % in a low stretch, a dip to 40 % in a high one */
    pulses(100, 1000, 300);
    level(2600, 2650, 10);
    CHECK(PRUN(0) == 1 && a->pk == PK(3, 1) && a->pat >= 2598 && a->pat <= 2601, "runt up: kind %d at %u", a->pk, (unsigned)a->pat);
    CHECK(PRUN(3) == 1 && PRUN(1) == 0 && PRUN(2) == 0, "runt up: Runt only");
    CHECK(PRUN(3) == 1 && ana_line(a, M_PULSE, 3, 0, 2, line) && !strncmp(line, "runt + at div 3.9", 18), "the hit's line: %s", line);
    pulses(100, 1000, 300);
    level(2200, 2230, -10);
    CHECK(PRUN(3) == 1 && a->pk == PK(3, 0) && a->pat >= 2198 && a->pat <= 2201, "runt down: kind %d at %u", a->pk, (unsigned)a->pat);
    CHECK(PRUN(1) == 0 && PRUN(2) == 0, "runt down: Runt only");

    /* a full dip of 10 samples in a high stretch: the dip is the worst of the three short times */
    pulses(100, 1000, 300);
    level(2200, 2210, -50);
    CHECK(PRUN(0) == 1 && a->pk == PK(1, 0) && fabsf(a->pw - 10) < 2 && a->pat >= 2198 && a->pat <= 2201,
          "dip: kind %d width %f at %u", a->pk, a->pw, (unsigned)a->pat);

    /* many times that are all as short as each other (the signal changes for good in mid-record, as on the scope
     * on 2026-12-01: the generator set from 1 kHz to 1.5 kHz): the first of them is the one to show, not whichever
     * of the later ones is a hair shorter - that one can be beyond the screen's edge */
    pulses(100, 1000, 300);
    for (int i = 4000; i < 8000; i++)                    /* (the later ones four samples shorter still: a hair) */
        sig[0][i] = trap(i - 4000, 667, i < 6000 ? 200 : 196, 8, -50, 50, 0);
    CHECK(PRUN(0) == 1 && a->pk >> 1 == 1 && a->pat >= 3990 && a->pat <= 4680, "the first of many short times: kind %d width %f at %u",
          a->pk, a->pw, (unsigned)a->pat);
    CHECK(PRUN(1) == 1 && a->pat >= 3990 && a->pat <= 4680, "the first of many short times, option Short: at %u", (unsigned)a->pat);
    /* ... but a later one that is clearly worse still takes its place: a 20-sample glitch behind them */
    level(7000, 7020, 50);
    level(7020, 7100, -50);
    level(6900, 7000, -50);
    CHECK(PRUN(0) == 1 && a->pk == PK(1, 1) && fabsf(a->pw - 20) < 2 && a->pat >= 6998 && a->pat <= 7001, "a clearly worse later find: kind %d width %f at %u",
          a->pk, a->pw, (unsigned)a->pat);

    /* The screen shows a part of the record (on the scope 3,000 of 4,000 samples). Of finds that are as bad as
     * each other one that is on the screen is the one to show; a find that is not says which side it is on. Seen
     * on the scope on 2026-12-01: a record at 1.5 kHz all through, and the line said "off screen". */
    win_start = 2000;                                    /* columns 0 .. 299 show samples 2000 .. 4999 */
    win_spc = 10.0f;
    for (int i = 0; i < 8000; i++)
        sig[0][i] = trap(i - 100, 667, 200, 8, -50, 50, 0);
    CHECK(PRUN(0) == 1 && a->pk >> 1 == 1 && a->pat >= 2000 && a->pat < 2700 && a->pcol < 70,
          "short all through: kind %d at %u, column %u", a->pk, (unsigned)a->pat, a->pcol);
    CHECK(ana_line(a, M_PULSE, 0, 0, 2, line) && strstr(line, " at div ") && !strstr(line, "screen"), "the line: %s", line);
    pulses(100, 1000, 300);                              /* one glitch, left of what the screen shows */
    level(1000, 1020, 50);
    CHECK(PRUN(0) == 1 && a->pk == PK(1, 1) && a->pat >= 998 && a->pat <= 1001, "a glitch left of the screen: kind %d at %u", a->pk, (unsigned)a->pat);
    CHECK(ana_line(a, M_PULSE, 0, 0, 2, line) && strstr(line, ", left of the screen") && !strstr(line, "at div"), "the line: %s", line);
    pulses(100, 1000, 300);                              /* ... and right of it */
    level(6600, 6620, 50);
    CHECK(PRUN(0) == 1 && a->pk == PK(1, 1) && a->pat >= 6598 && a->pat <= 6601, "a glitch right of the screen: kind %d at %u", a->pk, (unsigned)a->pat);
    CHECK(ana_line(a, M_PULSE, 0, 0, 2, line) && strstr(line, ", right of the screen"), "the line: %s", line);
    pulses(100, 1000, 300);                              /* a clearly worse find off the screen still wins over one on it */
    level(1000, 1020, 50);                               /* (20 samples, left of the screen) */
    level(3600, 3840, 50);                               /* (240 samples of 300, on the screen: 8 % under the limit) */
    level(3840, 4100, -50);
    CHECK(PRUN(0) == 1 && fabsf(a->pw - 20) < 2 && a->pat >= 998 && a->pat <= 1001, "the worse one off the screen: width %f at %u", a->pw, (unsigned)a->pat);
    win_start = 0;
    win_spc = 8000.0f / 300.0f;

    /* the line stuck low from sample 4500 on, and a capture with no edge at all: long, though no pulse ends */
    pulses(100, 1000, 300);
    level(4500, 8000, -50);
    CHECK(PRUN(2) == 1 && a->pk == PK(2, 0) && a->pat >= 4403 && a->pat <= 4407, "stuck low: kind %d at %u", a->pk, (unsigned)a->pat);
    level(0, 8000, 50);
    CHECK(PRUN(0) == 1 && a->pk == PK(2, 1) && a->pat == 0, "flat high: kind %d at %u", a->pk, (unsigned)a->pat);
    CHECK(PRUN(1) == 0 && PRUN(3) == 0, "flat high: neither short nor a runt");
    CHECK(a->fails > 0 && a->runs > a->fails, "counts %u of %u", (unsigned)a->fails, (unsigned)a->runs);

    /* the limits are times: the same signal at half the sample rate passes, one twice as wide does not */
    pulses(100, 500, 150);
    CHECK(ana_run(a, M_PULSE, 0, 0, 8000, 500000) == 0 && a->err == E_OK, "500 kSa/s: kind %d width %f", a->pk, a->pw);
    pulses(100, 1000, 300);
    CHECK(ana_run(a, M_PULSE, 0, 0, 8000, 500000) == 1 && a->pk >> 1 == 2, "600 us at 500 kSa/s: kind %d", a->pk);

    /* V/div or the position changed since Learn: the levels are no longer these, so nothing is judged */
    pulses(100, 1000, 300);
    ch_pos[0] = 25;
    CHECK(PRUN(0) == 0 && a->err == E_MOVED, "moved: err %d", a->err);
    CHECK(ana_line(a, M_PULSE, 0, 0, 0, line) && strstr(line, "Learn again"), "the line after a move: %s", line);
    ch_pos[0] = 0;
    CHECK(PRUN(0) == 0 && a->err == E_OK, "back: err %d", a->err);

    /* a new run (ana_reset) keeps the limits and starts the counts again; a block written over has none */
    ana_reset(a);
    CHECK(a->runs == 0 && PRUN(0) == 0 && a->err == E_OK && a->runs == 1, "after reset: err %d runs %u", a->err, (unsigned)a->runs);
    memset(st, 0x55, sizeof st);
    ana_reset(a);
    CHECK(PRUN(0) == 0 && a->err == E_NOLIM, "after a decode used the block: err %d", a->err);
    CHECK(ana_learn_pulse(a, 0, 8000, 1000000) == 1, "learn again");
    ((uint8_t *)&a->pr)[9] ^= 4;                         /* one bit of a limit */
    CHECK(PRUN(0) == 0 && a->err == E_NOLIM, "damaged limits: err %d", a->err);

    /* what Learn refuses: a flat line, a swing too small to tell a runt from noise, a capture with no whole pulse */
    level(0, 8000, 0);
    CHECK(ana_learn_pulse(a, 0, 8000, 1000000) == 0 && a->err == E_FLAT, "learn on a flat line: err %d", a->err);
    for (int i = 0; i < 8000; i++)
        sig[0][i] = trap(i - 100, 1000, 300, 8, -5, 5, 0);
    CHECK(ana_learn_pulse(a, 0, 8000, 1000000) == 0 && a->err == E_FLAT, "learn on 10 codes: err %d", a->err);
    level(0, 4000, -50);
    level(4000, 8000, 50);
    CHECK(ana_learn_pulse(a, 0, 8000, 1000000) == 0 && a->err == E_NOPULSE, "learn on one edge: err %d", a->err);
    CHECK(ana_line(a, M_PULSE, 0, 0, 0, line) && strstr(line, "whole pulse"), "the line: %s", line);
    CHECK(PRUN(0) == 0 && a->err == E_NOLIM, "a failed learn leaves no limits: err %d", a->err);

    /* one whole high pulse and no whole low one: only the high time is judged */
    level(0, 8000, -50);
    level(3000, 3300, 50);
    CHECK(ana_learn_pulse(a, 0, 8000, 1000000) == 1 && a->pr.w[0][1] == 0.0f && fabsf(a->pr.w[1][1] - 300e-6f) < 2e-6f,
          "learn on one pulse: -W max %g, +W max %g", a->pr.w[0][1], a->pr.w[1][1]);
    CHECK(PRUN(0) == 0, "the capture it was learnt on: kind %d", a->pk);
    CHECK(ana_line(a, M_PULSE, 0, 0, 0, line) && fabs(after(line, "+W ") - 300) < 1 && !strstr(line, "-W"), "the limits' line: %s", line);
    level(3000, 3400, 50);
    CHECK(PRUN(0) == 1 && a->pk == PK(2, 1), "400 us: kind %d", a->pk);
    ch_pos[0] = ch_pos[1] = 0;
}
#undef PRUN

/* play the generator table at 1 us per sample into the DMX decoder. Table code 0 is the LOW output
 * level (measured in a loopback on 2026-12-01, analysis/NOTES.md "Generator loopback"); this test
 * used to assume the opposite, as gen_level did. */
static void test_gen(int kind)
{
    static dec_t d;
    gen_signal(kind);
    CHECK(gen_n == 8192, "table length %u", gen_n);
    CHECK(gen_table_ok == 0, "sine cache flag not cleared");
    CHECK(dds_inc == 274877907u, "dds %u", dds_inc);
    dec_init(&d, 0, 4 * 256, 8, 2);
    for (int i = 0; i < 300; i++)                        /* idle, one frame, idle */
        dec_feed(&d, 50);
    for (int i = 0; i < 8192; i++)
        dec_feed(&d, gen_tab[i] ? 50 : -50);
    for (int i = 0; i < 300; i++)
        dec_feed(&d, 50);
    pkt_proto(0);
    unsigned np = pkt_count(&d);
    CHECK(np == 1, "packets %u", np);
    pkt_t p;
    pkt_get(&d, 0, &p);
    printf("  gen %s: %u packets, frame: %u bytes, brk %u bits, mab %u us, errs %u\n",
           kind == GEN_DMX ? "DMX" : "RDM", np, p.n, p.brk_bits, p.mab_us, p.errs);
    char line[PKT_LINE];
    for (unsigned l = 0; l < 4; l++)
        if (pkt_line(&d, 0, 0, VIEW_AUTO, l, line))
            printf("  | %s\n", line);
    if (kind == GEN_DMX) {
        CHECK(p.n == 181 && !p.errs, "DMX frame %u bytes %u errs", p.n, p.errs);
        CHECK(d.val[p.first] == 0 && d.val[p.first + 100] == 100, "slot values");
    } else {
        CHECK(p.n == 38 && !p.errs && pkt_rdm_cs(&d, &p) == 1, "RDM frame %u bytes cs %d", p.n, pkt_rdm_cs(&d, &p));
    }
}

/* test_analyze <mode> ch1.bin [ch2.bin] rate [opt]: run an analysis on downloaded :MEMory? data */
static int run_file(int argc, char **argv)
{
    static uint32_t st[ANA_STATE_SIZE / 4];
    static const char *const names[] = {"meas", "math", "fft", "mask"};
    int mode = -1;
    for (int k = 0; k < 4; k++)
        if (!strcmp(argv[1], names[k]))
            mode = M_MEAS + k;
    int two = argc > 4;
    uint32_t n = 0;
    for (int c = 0; c <= two; c++) {
        FILE *fp = fopen(argv[2 + c], "rb");
        if (!fp || mode < 0)
            return 2;
        n = (uint32_t)fread(sig[c], 1, sizeof sig[c], fp);
        fclose(fp);
    }
    if (!two)
        memset(sig[1], 0, sizeof sig[1]);
    ch_on[1] = (uint8_t)two;
    uint32_t rate = (uint32_t)atol(argv[2 + two + 1]);
    int opt = argc > 4 + two ? atoi(argv[4 + two]) : 0;
    ana_reset(st);
    ana_run(st, mode, opt, 0, n, rate);
    print_lines((ana_t *)st, mode, opt, 0);
    return 0;
}

/* item 10: the trigger's index, against captures measured on the scope (tools/trigger_position.py, 2026-12-06: the one
 * rising edge of the generator's pulse in a single-shot record) */
static void test_trig(void)
{
    static const struct { uint32_t depth, rate; const char *tb; int32_t hpos, at; } m[] = {
        {8000, 1000000, "500us", 0, 3936},       {8000, 1000000, "500us", 50, 2936},     {8000, 1000000, "500us", -50, 4936},
        {4000, 500000, "500us", 0, 1952},        {4000, 500000, "500us", -50, 2452},     {8000, 5000000, "100us", 50, 2936},
        {8000, 62500000, "10us", 150, 186},      {8000, 62500000, "10us", -150, 7686},   {4000, 62500000, "5.0us", 150, 77},
        {4000, 62500000, "5.0us", -150, 3827},   {8000, 125000000, "5.0us", 0, 3936},    {8000, 12500000, "50us", -150, 7686},
        {8000, 10000, "50ms", -150, 6936},       {4000, 12500, "20ms", 150, 452},        {8000, 250000, "2.0ms", -50, 4936},
    };
    for (unsigned i = 0; i < sizeof m / sizeof m[0]; i++) {
        int32_t at = ana_trig_index(m[i].depth, m[i].rate, m[i].tb, m[i].hpos);
        CHECK(at == m[i].at, "trigger %u: %u samples, %u Sa/s, %s, hpos %d: %d (measured %d)", i, (unsigned)m[i].depth,
              (unsigned)m[i].rate, m[i].tb, (int)m[i].hpos, (int)at, (int)m[i].at);
    }
    /* a whole second, nanoseconds; what it cannot read */
    CHECK(ana_trig_index(8000, 100, "1.0s", 25) == 3836, "1.0s: %d", (int)ana_trig_index(8000, 100, "1.0s", 25));
    CHECK(ana_trig_index(8000, 1000000000, "500ns", 25) == 3436, "500ns: %d", (int)ana_trig_index(8000, 1000000000, "500ns", 25));
    CHECK(ana_trig_index(8000, 1000000, "", 0) == ANA_NO_TRIG && ana_trig_index(8000, 1000000, "us", 0) == ANA_NO_TRIG &&
          ana_trig_index(8000, 1000000, "500xs", 0) == ANA_NO_TRIG && ana_trig_index(8000, 1000000, NULL, 0) == ANA_NO_TRIG &&
          ana_trig_index(8000, 0, "500us", 0) == ANA_NO_TRIG, "an unreadable time base or no rate gave an index");
    CHECK(ana_trig_index(8000, 1000000000, "1000s", -2000000000) == ANA_NO_TRIG, "an index past 2^31 was given");
}

/* (Bode step 1) Meas: the gain and phase of CH2 against CH1 at the signal's frequency, by a sine fit over whole
 * periods. sine pair: CH1 amplitude a1, CH2 amplitude a2 and phase ph degrees (negative = CH2 lags), period P samples */
static void sine_pair(double P, double a1, double a2, double ph, double dc2, double nz)
{
    for (int i = 0; i < 8000; i++) {
        double w = 2 * M_PI * i / P;
        double x = a1 * sin(w) + nz * noise(), y = dc2 + a2 * sin(w + ph * M_PI / 180) + nz * noise();
        sig[0][i] = (int8_t)lrint(x > 127 ? 127 : x < -128 ? -128 : x);
        sig[1][i] = (int8_t)lrint(y > 127 ? 127 : y < -128 ? -128 : y);
    }
}

static void gain_case(const char *what, double P, double a1, double a2, double ph, double dc2, double nz, uint32_t v1, uint32_t v2,
                      double want_db, double want_ph, double tol_db, double tol_ph, int want_flag)
{
    static uint32_t st[ANA_STATE_SIZE / 4];
    ana_t *a = (ana_t *)st;
    char line[PKT_LINE];
    ch_vdiv[0][1] = v1;
    ch_vdiv[1][1] = v2;
    sine_pair(P, a1, a2, ph, dc2, nz);
    ana_reset(a);
    ana_run(a, M_MEAS, 0, 0, 8000, 1000000);
    int has = ana_line(a, M_MEAS, 0, 0, 4, line);
    printf("  | %-28s %s\n", what, has ? line : "(no line)");
    CHECK(has, "%s: no gain line", what);
    CHECK(a->gflag == want_flag, "%s: flag %d, wanted %d", what, a->gflag, want_flag);
    CHECK(fabs(a->gain_db - want_db) < tol_db, "%s: gain %f dB, wanted %f", what, a->gain_db, want_db);
    double d = fmod(a->phase - want_ph + 540.0, 360.0) - 180.0;
    CHECK(fabs(d) < tol_ph, "%s: phase %f deg, wanted %f", what, a->phase, want_ph);
    ch_vdiv[0][1] = ch_vdiv[1][1] = 0x3FF00000u;
}

static void test_gain(void)
{
    const uint32_t V1 = 0x3FF00000u, V01 = 0x3FB99999u;      /* 1.0 and (nearly) 0.1 V/div as the high word of a double */
    gain_case("the corner: -3.01 dB -45", 628.0, 100, 70.71, -45, 0, 1, V1, V1, -3.0103, -45, 0.1, 0.5, 0);
    gain_case("unity, in phase", 1000.0, 80, 80, 0, 0, 1, V1, V1, 0, 0, 0.1, 0.5, 0);
    gain_case("-20 dB, -84.3 deg, with DC", 100.0, 100, 10, -84.3, 30, 1, V1, V1, -20, -84.3, 0.3, 1.5, 0);
    gain_case("CH2 leads by 90", 250.0, 60, 60, 90, 0, 1, V1, V1, 0, 90, 0.1, 0.5, 0);
    gain_case("+-180", 400.0, 60, 30, 180, 0, 1, V1, V1, -6.0206, 180, 0.1, 0.5, 0);
    gain_case("a period between samples", 37.3, 90, 45, -120, 0, 1, V1, V1, -6.0206, -120, 0.1, 0.5, 0);
    gain_case("few periods (2.6)", 3000.0, 100, 50, -30, 0, 1, V1, V1, -6.0206, -30, 0.2, 1.0, 0);
    gain_case("CH2 at 0.1 V/div: -20 dB more", 500.0, 100, 100, 0, 0, 1, V1, V01, -20, 0, 0.1, 0.5, 0);
    gain_case("CH2 lost in the noise: low", 500.0, 100, 0.8, -60, 0, 1, V1, V1, -41.9, -60, 6, 60, 1);
    gain_case("CH1 clipped: clip", 500.0, 200, 50, -10, 0, 1, V1, V1, 0, -10, 99, 5, 2);
    /* no second channel, and a pair: no line */
    static uint32_t st[ANA_STATE_SIZE / 4];
    ana_t *a = (ana_t *)st;
    char line[PKT_LINE];
    sine_pair(500.0, 100, 50, -30, 0, 1);
    ch_on[1] = 0;
    ana_reset(a);
    ana_run(a, M_MEAS, 0, 0, 8000, 1000000);
    CHECK(!ana_line(a, M_MEAS, 0, 0, 4, line), "a gain line with CH2 off");
    ch_on[1] = 1;
    /* decoded on CH2: still CH2 against CH1 */
    ana_reset(a);
    ana_run(a, M_MEAS, 0, 1, 8000, 1000000);
    CHECK(ana_line(a, M_MEAS, 0, 1, 4, line) && fabs(a->gain_db + 6.0206) < 0.1 && fabs(a->phase + 30) < 0.5,
          "decode channel CH2: %f dB %f deg", a->gain_db, a->phase);
    /* the text */
    sine_pair(628.0, 100, 70.71, -45, 0, 0);
    ana_reset(a);
    ana_run(a, M_MEAS, 0, 0, 8000, 1000000);
    ana_line(a, M_MEAS, 0, 0, 4, line);
    CHECK(!strcmp(line, "CH2/CH1 -3.0dB -45.0deg at 1.592kHz"), "text: '%s'", line);
    /* no output at all: no made-up number */
    sine_pair(500.0, 100, 0, 0, 0, 0);
    ana_reset(a);
    ana_run(a, M_MEAS, 0, 0, 8000, 1000000);
    CHECK(ana_line(a, M_MEAS, 0, 0, 4, line) && !strcmp(line, "CH2/CH1 no output at 2.000kHz"), "no output: '%s'", line);
}

/* ---- Bode: the sweep ------------------------------------------------------------------------------------------------
 * The circuit is an RC low-pass with its corner at FC, or what `circuit` says. The fake scope: the generator plays the
 * frequency of the DDS word (registers 0x80 .. 0x82), 1 V amplitude; a capture is n samples at (n / 16) / the time
 * base, in codes of 25 per division of each channel's V/div. bode_loop is what decode_ui.c's hunt does: arm when
 * ana_bode_arm says so, "capture", ana_run, until that returns 1. */
static double bode_fc = 1591.55, bode_in = 1.0;
static int bode_mode;                                     /* 0 low-pass, 1 no input (the output is off), 2 no output, 3 a sharp band-pass */
static int bode_swap;                                     /* 1: wired the other way round - Gen Out and the circuit's input on CH2, its output on CH1 */
static double dds_hz(void) { return ((double)dds48_hi * 4294967296.0 + dds48_lo) * 125e6 / 281474976710656.0; }

static uint32_t bode_capture(uint32_t n)
{
    double rate = (n / 16.0) / tb_sec(tb_idx), f = dds_hz(), w = f / bode_fc;
    double g = bode_mode == 2 ? 0 : 1 / sqrt(1 + w * w), ph = -atan(w), in = bode_mode == 1 ? 0 : bode_in;
    if (bode_mode == 3) {                                 /* a band-pass, Q = 30 at 22.4 kHz: a sharp peak of 0 dB */
        double x = f / 22400.0, re = 1 - x * x, im = x / 30.0;
        g = im / hypot(re, im);
        ph = M_PI / 2 - atan2(im, re);
    }
    for (uint32_t i = 0; i < n; i++) {
        double x = 2 * M_PI * f * i / rate + 0.3;
        int ci = bode_swap ? 1 : 0, co = ci ^ 1;
        double a = in * sin(x) / VD[vd_idx[ci]] * 25 + noise(), b = in * g * sin(x + ph) / VD[vd_idx[co]] * 25 + noise();
        sig[ci][i] = (int8_t)lrint(a > 127 ? 127 : a < -128 ? -128 : a);
        sig[co][i] = (int8_t)lrint(b > 127 ? 127 : b < -128 ? -128 : b);
    }
    return (uint32_t)rate;
}

static int bode_begin_t(void *st, unsigned f0, unsigned f1, int opt)     /* as decode_ui.c's bode_work: the begin, then the tune */
{
    int r = ana_bode_begin(st, f0, f1, opt);
    if (r)
        ana_bode_tune(st);
    return r;
}

static int bode_step_t(void *st)                          /* ... the step, and the tune it asks for; 1 = the sweep has ended */
{
    int r = ana_bode_step(st);
    if (r == 2)
        ana_bode_tune(st);
    return r == 1;
}

static int bode_loop(void *st, int *shots)
{
    for (*shots = 0; *shots < 2000; ) {
        fake_ms += 7;
        if (!ana_bode_arm(st))
            continue;
        uint32_t rate = bode_capture(8000 - 32);
        fake_ms += 3;
        ++*shots;
        if (ana_run(st, M_BODE, 0, 0, 8000 - 32, rate) || bode_step_t(st)) {       /* the fit, then (from decode_task) the step */
            ana_bode_end(st);                             /* as decode_ui.c's bode_finish does, with the scope running */
            return 1;
        }
    }
    return 0;
}

static void test_bode(void)
{
    static uint32_t st[ANA_STATE_SIZE / 4];
    bode_t *b = (bode_t *)st;
    char line[PKT_LINE];
    int shots;
    for (int i = 0; i < 37; i++) {                        /* "5.0ns" "10ns" "20ns" "50ns" ... "1.0ms" ... "1000s" */
        static const char *const u[4] = {"ns", "us", "ms", "s"};
        double s = tb_sec(i);
        int e = s >= 0.9999 ? 3 : s >= 0.9999e-3 ? 2 : s >= 0.9999e-6 ? 1 : 0;
        double v = s / (e == 3 ? 1 : e == 2 ? 1e-3 : e == 1 ? 1e-6 : 1e-9);
        if (v < 9.99)
            sprintf(tb_names[i], "%.1f%s", v, u[e]);
        else
            sprintf(tb_names[i], "%.0f%s", v, u[e]);
    }
    CHECK(fabsf(tb_seconds(tb_names[18]) - 5e-3f) < 1e-9f && !strcmp(tb_names[18], "5.0ms"), "the fake's time bases: %s", tb_names[18]);
    vd_idx[0] = vd_idx[1] = 6;
    vd_put(0);
    vd_put(1);
    /* the frequency names and values */
    static const char *const fn[BODE_FREQS] = {"10Hz", "20Hz", "50Hz", "100Hz", "200Hz", "500Hz", "1kHz", "2kHz", "5kHz", "10kHz",
                                               "20kHz", "50kHz", "100kHz", "200kHz", "500kHz", "1MHz", "2MHz", "5MHz", "10MHz", "20MHz"};
    for (unsigned i = 0; i < BODE_FREQS; i++) {
        *ana_bode_ftext(line, i) = 0;
        CHECK(!strcmp(line, fn[i]), "frequency name %u: %s", i, line);
    }
    /* 100 Hz .. 1 MHz, 10 points per decade: 41 points */
    tb_idx = 20;
    vd_idx[0] = 6;                                        /* CH1 1 V/div: 1 V is one division, too small: the sweep makes it fit */
    vd_idx[1] = 8;                                        /* CH2 5 V/div */
    vd_put(0);
    vd_put(1);
    gen_programs = forces = 0;
    gen_wave = 1;                                         /* the generator plays a square, its output off: the sweep makes it */
    gen_on = 0;                                           /* a sine with the output on, and puts both back */
    gen_table_ok = 1;
    gen_outs[0] = 0;
    ana_reset(st);
    CHECK(bode_begin_t(st, 3, 15, 1), "begin");
    CHECK(gen_wave == 0 && gen_on == 1 && gen_programs == 1 && !strcmp(gen_outs, "ON ") && gen_table_ok == 0,
          "the generator at the start: wave %u, on %u, %u programs, '%s'", gen_wave, gen_on, gen_programs, gen_outs);
    CHECK(b->n == 41 && b->on, "points %u", b->n);
    CHECK(fabs(dds_hz() - 100) < 0.001, "the first frequency: %f", dds_hz());
    CHECK(ana_line(st, M_BODE, 1, 0, 0, line) && !strncmp(line, "Bode 0/41", 9), "progress line: %s", line);
    CHECK(bode_loop(st, &shots), "the sweep did not end");
    printf("  %d shots for 41 points\n", shots);
    CHECK(shots < 41 + 30, "too many shots: %d", shots);
    CHECK(!b->on && b->cur == 41, "not finished");
    CHECK(tb_idx == 20 && vd_idx[0] == 6 && vd_idx[1] == 8, "not put back: tb %u, V/div %u %u", tb_idx, vd_idx[0], vd_idx[1]);
    CHECK(gen_programs == 2 && gen_wave == 1 && gen_on == 0 && !strcmp(gen_outs, "ON OFF "),
          "the generator as before: %u programs, wave %u, on %u, '%s'", gen_programs, gen_wave, gen_on, gen_outs);
    gen_wave = 0;                                         /* a sine with the output on already: the output stays on */
    gen_on = 1;
    gen_outs[0] = 0;
    double worst_db = 0, worst_ph = 0;
    for (unsigned k = 0; k < 41; k++) {
        double f = 100 * pow(10, k / 10.0), w = f / bode_fc, db = -10 * log10(1 + w * w), ph = -atan(w) * 180 / M_PI;
        if (db > -35) {                                   /* (under it the output is a code or two) */
            worst_db = fmax(worst_db, fabs(b->g[k] / 10.0 - db));
            worst_ph = fmax(worst_ph, fabs(b->p[k] / 10.0 - ph));
        }
    }
    printf("  worst error above -35 dB: %.2f dB, %.2f deg\n", worst_db, worst_ph);
    CHECK(worst_db < 0.3 && worst_ph < 1.5, "the points: %.2f dB %.2f deg off", worst_db, worst_ph);
    for (unsigned l = 0; l < 6; l++)
        if (ana_line(st, M_BODE, 1, 0, l, line))
            printf("  | %s\n", line);
    CHECK(ana_line(st, M_BODE, 1, 0, 0, line) && !strncmp(line, "Bode 41/41  -3dB 1.5", 20), "the corner: %s", line);
    CHECK(ana_line(st, M_BODE, 1, 0, 3, line) && !strcmp(line, "#1 100.0Hz 0.0dB -3.6deg"), "the first point: %s", line);
    CHECK(ana_line(st, M_BODE, 1, 0, 2 + 41, line) && !strncmp(line, "#41 1.000MHz -5", 15), "the last point: %s", line);
    CHECK(!ana_line(st, M_BODE, 1, 0, 3 + 41, line), "a line after the last point");
    /* a run on a stopped capture, without a sweep: the result stays */
    CHECK(!ana_run(st, M_BODE, 1, 0, 7968, 250000) && b->cur == 41 && ana_line(st, M_BODE, 1, 0, 3, line), "a run without a sweep");
    /* stopped by hand in the middle: put back, the points so far stay */
    tb_idx = 12;
    ana_reset(st);
    bode_begin_t(st, 6, 12, 0);                         /* 1 kHz .. 100 kHz, 5 a decade: 11 points */
    CHECK(b->n == 11, "points %u", b->n);
    for (shots = 0; b->cur < 4 && shots < 100; shots++) {
        fake_ms += 50;
        if (ana_bode_arm(st)) {
            ana_run(st, M_BODE, 0, 0, 7968, bode_capture(7968));
            bode_step_t(st);
        }
    }
    ana_bode_end(st);
    CHECK(tb_idx == 12 && !b->on && b->cur == 4 && gen_programs == 4 && gen_on == 1 && gen_wave == 0 && !strcmp(gen_outs, "ON "),
          "stopped by hand: tb %u cur %u, %u programs, on %u, '%s'", tb_idx, b->cur, gen_programs, gen_on, gen_outs);
    CHECK(ana_line(st, M_BODE, 0, 0, 0, line) && !strncmp(line, "Bode 4/11 stopped", 17), "stopped line: %s", line);
    ana_bode_end(st);
    CHECK(gen_programs == 4, "ended twice");
    /* the generator's amplitude: its text, and steps of 1-2-5 inside 20 mV .. 5 V */
    gen_ampl = 1000;
    *ana_gen_ampl_text(line) = 0;
    CHECK(!strcmp(line, "1.00Vpp"), "amplitude text: %s", line);
    ana_gen_ampl_step(1);
    CHECK(gen_ampl == 2000, "amplitude up: %d", (int)gen_ampl);
    ana_gen_ampl_step(1);
    ana_gen_ampl_step(1);
    CHECK(gen_ampl == 5000, "amplitude at the top: %d", (int)gen_ampl);
    gen_ampl = 330;
    ana_gen_ampl_step(-1);
    *ana_gen_ampl_text(line) = 0;
    CHECK(gen_ampl == 200 && !strcmp(line, "200mVpp"), "amplitude down from 330: %d %s", (int)gen_ampl, line);
    for (int k = 0; k < 5; k++)
        ana_gen_ampl_step(-1);
    CHECK(gen_ampl == 20, "amplitude at the bottom: %d", (int)gen_ampl);
    gen_ampl = 1000;
    /* the shot does not come: force a trigger, again after a while */
    ana_reset(st);
    bode_begin_t(st, 6, 9, 0);
    forces = 0;
    while (!ana_bode_arm(st))
        fake_ms += 5;
    CHECK(!ana_bode_force(st), "forced at once");
    fake_ms += 5000;
    CHECK(ana_bode_force(st) && !ana_bode_force(st), "not forced after 5 s");
    ana_bode_end(st);
    /* nothing on CH1: the sweep ends and says what to check */
    bode_mode = 1;
    ana_reset(st);
    bode_begin_t(st, 6, 9, 0);
    CHECK(bode_loop(st, &shots) && shots <= 8, "no input: %d shots", shots);
    CHECK(ana_line(st, M_BODE, 0, 0, 0, line) && !strcmp(line, "No signal on CH1: connect Gen Out to CH1"), "no input: %s", line);
    CHECK(!b->on && vd_idx[0] == 6, "no input: not put back (%u)", vd_idx[0]);
    /* nothing on CH2: every point "low", no corner */
    bode_mode = 2;
    ana_reset(st);
    bode_begin_t(st, 6, 9, 0);
    CHECK(bode_loop(st, &shots), "no output: no end");
    CHECK(ana_line(st, M_BODE, 0, 0, 3, line) && !strcmp(line, "#1 1.000kHz no output"), "no output: %s", line);
    /* ... and the sweep's own line says what to check, in place of a range of numbers that mean nothing (a user,
     * 2026-12-13: Gen Out on CH1 alone gave "-70" and a random phase, with nothing to say why) */
    CHECK(ana_line(st, M_BODE, 0, 0, 0, line) && !strcmp(line, "Bode 6/6  no signal on CH2 (the output)"), "no output, the summary: %s", line);
    bode_mode = 0;
    /* Input = CH2 (option bit 3): the same circuit wired the other way round gives the same curve */
    {
        char normal[64], other[64];
        ana_reset(st);
        bode_begin_t(st, 3, 9, 1);
        CHECK(bode_loop(st, &shots), "Input CH1: no end");
        ana_line(st, M_BODE, 0, 0, 0, normal);
        bode_swap = 1;
        ana_reset(st);
        bode_begin_t(st, 3, 9, 1 | 8);
        CHECK(bode_loop(st, &shots), "Input CH2: no end");
        ana_line(st, M_BODE, 0, 0, 0, other);
        CHECK(strstr(normal, "-3dB 1.5") && !strncmp(normal, other, 22), "Input CH2: '%s' against '%s'", other, normal);
        ana_line(st, M_BODE, 0, 0, 1, line);
        CHECK(!strncmp(line, "highest 0.0dB", 13) || !strncmp(line, "highest -0.0dB", 14), "Input CH2, the highest gain: %s", line);
        bode_mode = 1;                                    /* nothing on the input, which is CH2 now */
        ana_reset(st);
        bode_begin_t(st, 6, 9, 8);
        CHECK(bode_loop(st, &shots) && shots <= 8, "Input CH2, no input: %d shots", shots);
        CHECK(ana_line(st, M_BODE, 0, 0, 0, line) && !strcmp(line, "No signal on CH2: connect Gen Out to CH2"), "Input CH2, no input: %s", line);
        bode_mode = 2;                                    /* nothing on the output, which is CH1 now */
        ana_reset(st);
        bode_begin_t(st, 6, 9, 8);
        CHECK(bode_loop(st, &shots), "Input CH2, no output: no end");
        CHECK(ana_line(st, M_BODE, 0, 0, 0, line) && !strcmp(line, "Bode 6/6  no signal on CH1 (the output)"), "Input CH2, no output: %s", line);
        bode_mode = 0;
        bode_swap = 0;                                    /* wired as usual with Input = CH2: the curve upside down, no error */
        ana_reset(st);
        bode_begin_t(st, 3, 9, 1 | 8);
        CHECK(bode_loop(st, &shots), "Input CH2, wired the usual way: no end");
        ana_line(st, M_BODE, 0, 0, 1, line);
        CHECK(!strncmp(line, "highest ", 8) && atof(line + 8) > 10.0, "Input CH2, wired the usual way: %s", line);
    }
    /* what cannot start */
    ana_reset(st);
    CHECK(!bode_begin_t(st, 9, 9, 0) && ana_line(st, M_BODE, 0, 0, 0, line) && !strcmp(line, "Stop must be above Start"), "span: %s", line);
    ch_on[1] = 0;
    CHECK(!bode_begin_t(st, 3, 9, 0) && ana_line(st, M_BODE, 0, 0, 0, line) && !strcmp(line, "CH1 and CH2 must be on"), "channel off: %s", line);
    ch_on[1] = 1;
    has_gen = 0;
    CHECK(!bode_begin_t(st, 3, 9, 0) && ana_line(st, M_BODE, 0, 0, 0, line) && !strcmp(line, "This model has no generator"), "no generator: %s", line);
    has_gen = 1;
    /* 20 a decade over 6 decades would be 121 points: fewer a decade, to fit */
    ana_reset(st);
    CHECK(bode_begin_t(st, 0, 18, 2) && b->n <= BODE_MAX && b->n > 30, "the most points: %u", b->n);
    ana_bode_end(st);
    /* ---- with the area strips free: 251 points, 50 a decade */
    fa_on = 1;
    vd_idx[0] = vd_idx[1] = 6;
    vd_put(0);
    vd_put(1);
    ana_reset(st);
    CHECK(bode_begin_t(st, 3, 15, 3) && b->n == 201 && b->ppd == 50 && b->big, "50 a decade over 4 decades: %u points, %u a decade", b->n, b->ppd);
    CHECK(bode_loop(st, &shots) && b->cur == 201, "the long sweep: %u of %u", b->cur, b->n);
    {
        double worst_db = 0, worst_ph = 0;
        for (unsigned k = 0; k < 201; k++) {
            double f = 100 * pow(10, k / 50.0), w = f / bode_fc, db = -10 * log10(1 + w * w), ph = -atan(w) * 180 / M_PI;
            if (db > -35) {
                worst_db = fmax(worst_db, fabs(BG(b)[k] / 10.0 - db));
                worst_ph = fmax(worst_ph, fabs(BP(b)[k] / 10.0 - ph));
            }
        }
        printf("  201 points in %d shots; worst error above -35 dB: %.2f dB, %.2f deg\n", shots, worst_db, worst_ph);
        CHECK(worst_db < 0.3 && worst_ph < 1.5, "the 201 points: %.2f dB %.2f deg off", worst_db, worst_ph);
    }
    CHECK((uint8_t *)BG(b) >= fa_mem && (uint8_t *)BG(b) < fa_mem + sizeof fa_mem && b->g[5] == 0, "the points are in the freed area");
    CHECK(ana_line(st, M_BODE, 3, 0, 2, line) && !strcmp(line, "100Hz..1MHz  50 a decade"), "the settings line: %s", line);
    CHECK(ana_line(st, M_BODE, 3, 0, 2 + 201, line) && !strncmp(line, "#201 1.000MHz", 13) && !ana_line(st, M_BODE, 3, 0, 3 + 201, line), "the last line: %s", line);
    CHECK(bode_begin_t(st, 0, 18, 3) && b->n == 121 && b->ppd == 20, "6 decades: %u points, %u a decade", b->n, b->ppd);
    ana_bode_end(st);
    /* zoom: a decade around the marker, 50 points; then Start .. Stop again */
    ana_reset(st);
    bode_begin_t(st, 6, 12, 1);                         /* 1 kHz .. 100 kHz, 10 a decade: 21 points */
    CHECK(!ana_bode_zoom(st), "zoom while it sweeps");
    CHECK(bode_loop(st, &shots) && b->cur == 21, "the sweep before the zoom");
    CHECK(!ana_bode_zoom(st) && !ana_bode_zoomed(st), "zoom without a marker");
    CHECK(ana_bode_marker(st, 1) == MK_M && b->mk == 11 && ana_bode_zoom(st), "the marker at 10 kHz, zoom asked");
    CHECK(bode_begin_t(st, 6, 12, 1) && b->n == 51 && b->ppd == 50 && fabsf(b->fa - 3162.28f) < 1.0f && fabs(dds_hz() - 3162.28) < 0.5,
          "the zoomed sweep: %u points, from %f, DDS %f", b->n, b->fa, dds_hz());
    CHECK(bode_loop(st, &shots) && b->cur == 51 && ana_bode_zoomed(st), "the zoomed sweep ran: %u", b->cur);
    CHECK(ana_line(st, M_BODE, 1, 0, 2, line) && !strcmp(line, "3.16kHz..31.6kHz  50 a decade"), "the zoom's settings line: %s", line);
    CHECK(fabs(BG(b)[25] / 10.0 + 10 * log10(1 + pow(10000 / bode_fc, 2))) < 0.3, "the zoom's middle point is 10 kHz: %d", BG(b)[25]);
    CHECK(bode_begin_t(st, 6, 12, 1) && b->n == 21 && b->fa == 0.0f, "the next sweep is Start .. Stop again: %u", b->n);
    ana_bode_end(st);
    /* two markers: the key steps none, M, A (B a tenth to its right), B, none; the arrows move the active one; up
     * sweeps from A to B at 50 a decade */
    ana_reset(st);
    bode_begin_t(st, 6, 12, 1);                         /* 1 kHz .. 100 kHz, 21 points */
    bode_loop(st, &shots);
    CHECK(ana_bode_marker(st, 0) == MK_OFF && ana_bode_marker(st, 1) == MK_M && b->mk == 11, "M: %u", b->mk);
    CHECK(ana_bode_marker(st, 1) == MK_A && b->mk == 11 && b->mkb == 13, "the pair: A %u, B %u", b->mk, b->mkb);
    ana_bode_marker(st, 3);
    ana_bode_marker(st, 3);
    CHECK(b->mk == 9 && b->mkb == 13, "left twice moves A: %u %u", b->mk, b->mkb);
    CHECK(ana_bode_marker(st, 1) == MK_B, "B active");
    ana_bode_marker(st, 2);
    CHECK(b->mk == 9 && b->mkb == 14, "right moves B: %u %u", b->mk, b->mkb);
    CHECK(ana_bode_zoom(st), "zoom to the pair");          /* A = 6.31 kHz, B = 19.95 kHz: half a decade, 26 points */
    CHECK(bode_begin_t(st, 6, 12, 1) && b->n == 26 && b->ppd == 50 && fabsf(b->fa - 6309.6f) < 2.0f, "A .. B: %u points from %f", b->n, b->fa);
    CHECK(bode_loop(st, &shots) && fabs(bode_freq(b, 25) - 19952.6) < 30 && ana_bode_zoomed(st), "A .. B ran: to %f", bode_freq(b, 25));
    CHECK(ana_line(st, M_BODE, 1, 0, 2, line) && !strcmp(line, "6.31kHz..19.9kHz  50 a decade"), "A .. B's settings line: %s", line);
    CHECK(ana_bode_marker(st, 0) == MK_OFF, "a new sweep has no marker");
    ana_bode_marker(st, 1);
    ana_bode_marker(st, 1);
    ana_bode_marker(st, 2);                               /* A onto B's point (two to its right): no sweep */
    ana_bode_marker(st, 2);
    CHECK(b->mk == b->mkb && !ana_bode_zoom(st), "A on B: no zoom (%u %u)", b->mk, b->mkb);
    ana_bode_marker(st, 2);                               /* A to the right of B: the sweep runs from the lower one */
    {
        float shown = bode_freq(b, 0);
        CHECK(b->mk > b->mkb && ana_bode_zoom(st) && fabsf(b->v0[0] - bode_freq(b, b->mkb - 1u)) < 1.0f, "A over B: from B");
        CHECK(bode_freq(b, 0) == shown, "asking for a zoom moved the sweep that is shown: %f -> %f", shown, bode_freq(b, 0));
    }
    b->tries = 0;
    CHECK(ana_bode_marker(st, 1) == MK_B && ana_bode_marker(st, 1) == MK_OFF && !b->mk && !b->mkb, "the key's last step: none");
    /* Refine: on a sharp peak the even grid of 10 a decade misses it by 17 dB; with Refine = Auto points are put in
     * around it until it is found, and nowhere else */
    bode_mode = 3;
    ana_reset(st);
    bode_begin_t(st, 3, 15, 1);                         /* plain: 41 points */
    bode_loop(st, &shots);
    {
        int best = -9999;
        for (unsigned k = 0; k < b->n; k++)
            best = BG(b)[k] > best ? BG(b)[k] : best;
        CHECK(b->n == 41 && best < -100, "the even grid on the peak: %u points, highest %d", b->n, best);
    }
    ana_reset(st);
    CHECK(bode_begin_t(st, 3, 15, 1 | 4) && (b->rf & RF_WANT), "Refine asked");
    CHECK(bode_loop(st, &shots) && (b->rf & RF_REF), "the refined sweep ended");
    {
        int best = -9999, sorted = 1, low_part = 0, near = 0;
        unsigned bk = 0;
        for (unsigned k = 0; k < b->n; k++) {
            if (BG(b)[k] > best) {
                best = BG(b)[k];
                bk = k;
            }
            sorted &= !k || bode_freq(b, k) > bode_freq(b, k - 1);
            low_part += bode_freq(b, k) < 1000.5f;
            near += bode_freq(b, k) > 20000.0f && bode_freq(b, k) < 25000.0f;
        }
        printf("  refined: %u points in %d shots, highest %.1f dB at %.2f kHz, %d points in 20 .. 25 kHz\n", b->n, shots, best / 10.0,
               bode_freq(b, bk) / 1000, near);
        CHECK(b->n > 41 && b->n <= BODE_BIG && b->cur == b->n, "the points: %u (cur %u)", b->n, b->cur);
        CHECK(best > -15 && fabs(bode_freq(b, bk) - 22400) < 22400 * 0.012, "the peak: %.1f dB at %f", best / 10.0, bode_freq(b, bk));
        CHECK(sorted, "the points are not in the order of their frequencies");
        {
            int grid = 0;                                 /* the grid's own points keep their frequencies: 1 kHz and 10 kHz are there */
            for (unsigned k = 0; k < b->n; k++)
                grid += fabs(bode_freq(b, k) - 1000) < 0.2 || fabs(bode_freq(b, k) - 10000) < 2.0;
            CHECK(grid == 2, "the grid's points moved: %d of 2 found", grid);
        }
        CHECK(low_part == 11 && near >= 8, "where the points went: %d under 1 kHz, %d near the peak", low_part, near);
        CHECK(fabs(bode_freq(b, 0) - 100) < 0.05 && fabs(bode_freq(b, b->n - 1) - 1e6) < 1e6 * 0.002, "the ends: %f %f", bode_freq(b, 0), bode_freq(b, b->n - 1));
        CHECK(ana_line(st, M_BODE, 1, 0, 2, line) && !strcmp(line, "100Hz..1MHz  10 a decade, refined"), "the settings line: %s", line);
        CHECK(ana_line(st, M_BODE, 1, 0, 2 + b->n, line) && !strncmp(line, "#", 1) && !ana_line(st, M_BODE, 1, 0, 3 + b->n, line), "the last line");
        CHECK(pl_x(b, 0) == PX0 && pl_x(b, b->n - 1) == PX0 + PW && pl_x(b, bk) > PX0 + PW / 2 && pl_x(b, bk) < PX0 + PW * 2 / 3, "the peak's column: %d", pl_x(b, bk));
    }
    bode_mode = 0;                                        /* a plain low-pass asks for no more points: 2 dB and 13 degrees a step at most */
    ana_reset(st);
    bode_begin_t(st, 3, 15, 1 | 4);
    CHECK(bode_loop(st, &shots) && b->n == 41 && !(b->rf & RF_REF), "a smooth curve refined: %u points, rf %02X", b->n, b->rf);
    CHECK(ana_line(st, M_BODE, 1, 0, 2, line) && !strcmp(line, "100Hz..1MHz  10 a decade"), "nothing put in: not called refined: %s", line);
    fa_on = 0;                                            /* without the area: Refine does nothing */
    bode_mode = 3;
    ana_reset(st);
    bode_begin_t(st, 3, 15, 1 | 4);
    CHECK(bode_loop(st, &shots) && b->n == 41 && !(b->rf & RF_REF), "Refine without the area: %u points", b->n);
    bode_mode = 0;
    fa_on = 1;
    /* the area is lost after a sweep: no points, and the line says so */
    ana_reset(st);
    bode_begin_t(st, 6, 9, 0);
    bode_loop(st, &shots);
    fa_gen_v++;
    CHECK(ana_bode_points(st) == 0 && ana_line(st, M_BODE, 0, 0, 0, line) && !strcmp(line, "The sweep's points are gone: Run again") &&
          !ana_line(st, M_BODE, 0, 0, 3, line), "the area lost: %s", line);
    /* ... and in the middle of one: the sweep ends */
    ana_reset(st);
    bode_begin_t(st, 6, 9, 0);
    fake_ms += 500;
    ana_bode_arm(st);
    fa_gen_v++;
    CHECK(ana_run(st, M_BODE, 0, 0, 7968, bode_capture(7968)) == 1 && ana_line(st, M_BODE, 0, 0, 0, line) &&
          !strcmp(line, "The sweep's points are gone: Run again"), "the area lost in a sweep: %s", line);
    ana_bode_end(st);
    fa_on = 0;
    /* without the area a zoom fits the state: 51 points */
    ana_reset(st);
    bode_begin_t(st, 6, 12, 1);
    bode_loop(st, &shots);
    ana_bode_marker(st, 1);
    ana_bode_zoom(st);
    CHECK(bode_begin_t(st, 6, 12, 1) && b->n == 51 && !b->big, "a zoom without the area: %u points", b->n);
    ana_bode_end(st);
    vd_idx[0] = vd_idx[1] = 6;
    vd_put(0);
    vd_put(1);
}

int main(int argc, char **argv)
{
    if (argc > 3)
        return run_file(argc, argv);
    printf("Trigger index:\n");
    test_trig();
    printf("Meas:\n");
    test_meas();
    printf("Meas, gain and phase:\n");
    test_gain();
    printf("Bode:\n");
    test_bode();
    printf("FFT:\n");
    test_fft();
    printf("Math / Mask:\n");
    test_math_mask();
    printf("Pulse:\n");
    test_pulse();
    printf("Generator:\n");
    test_gen(GEN_DMX);
    test_gen(GEN_RDM);
    printf(failures ? "%d FAILURES\n" : "all passed\n", failures);
    return failures != 0;
}
