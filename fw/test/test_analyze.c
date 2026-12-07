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
static void fake_write(int reg, int v)
{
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

#include "../analyze.c"
#include "packets.h"

static int8_t sig[2][8000];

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
    CHECK(M_PULSE == M_MASK + 1 && M_END == M_PULSE + 1, "Pulse is the last mode: the others keep their numbers");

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

int main(int argc, char **argv)
{
    if (argc > 3)
        return run_file(argc, argv);
    printf("Trigger index:\n");
    test_trig();
    printf("Meas:\n");
    test_meas();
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
