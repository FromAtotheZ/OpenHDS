/* Analysis modes (Meas, Math, FFT, Mask, Pulse) and the generator's DMX / RDM test signal; see analyze.h.
 * Built with the FPU enabled (-mfloat-abi=softfp: hardware single-precision maths, integer calling
 * convention, so it links with the rest of the patch). The firmware itself uses the FPU.
 *
 * Screen columns: the firmware shows memory samples from FW_WIN_START on, FW_WIN_SPC samples per
 * column (FUN_080421DC / FUN_08040CBC), in columns FW_WIN_C0..FW_WIN_C1 of 300. Math and Mask use
 * the same mapping, so R4 lines up with the live trace. Samples are the FPGA's 8-bit codes; a
 * reference trace stores the same codes (Save REF reads the screen trace and uploads it unchanged),
 * so a code drawn as R4 lands where a live sample of that value would.
 */
#include <stdint.h>
#include "analyze.h"
#include "fw_api.h"
#include "packets.h"                     /* PKT_LINE */
#include "sintab.h"

#define COLS     300
#define REF_SLOT 3                       /* R4 */
#define MAGIC_ENV 0x4D41534Bu            /* "MASK" */
#define MAGIC_AVG 0x41564731u            /* "AVG1" */
#define MAGIC_ENVL 0x454E5631u           /* "ENV1" */
#define AVG_MAX  16                      /* average over the last ~16 captures (exponential) */
#define DB_TOP   0.0f                    /* FFT: top of the screen, dB relative to a 4 div sine */
#define DB_DIV   10.0f                   /* FFT: dB per division (25 codes) */

#define MAGIC_PULSE 0x50554C53u          /* "PULS" */

enum { E_OK, E_FLAT, E_BUSY, E_NOMASK, E_NOLIM, E_MOVED, E_NOPULSE };

typedef struct { float lo, hi, sum; } stat_t;
typedef struct {                         /* Pulse: what Learn took from a good capture */
    uint32_t magic, sum;                 /* (the block is the decoder's event array: a decode writes over it) */
    float    w[2][2];                    /* [0] the low / [1] the high times: shortest, longest, in seconds; longest 0 = none seen whole */
    int8_t   top, base;                  /* the two levels, codes */
    uint16_t vkey;                       /* V/div and position then (pulse_vkey) */
} pref_t;
typedef struct {
    float   per, pw, nw, rise, fall;     /* samples (0 = not measured) */
    float   first;                       /* first rising 50 % crossing, sample index */
    float   top, base;                   /* codes */
    int8_t  mn, mx;
    uint16_t nr;                         /* rising edges */
} mres_t;
typedef struct {
    uint32_t rate, runs;
    int8_t   err;
    uint8_t  has2, valid;
    uint8_t  fail_col;                   /* Mask: first failing column / 2 (0..149) */
    uint32_t fails;                      /* Mask: failing captures */
    mres_t   m[2];                       /* [0] decode channel, [1] the other one */
    float    delay;                      /* samples, decode channel -> other channel */
    stat_t   st[4];                      /* frequency, duty, rise time, delay over the run */
    float    peak_f, peak_db;            /* FFT: the strongest peak (its frequency between the bins, its lobe's level) */
    float    thd;                        /* FFT: THD in % of the fundamental (H2 .. H9); < 0 = none, thd_why says why */
    float    pkf[5], pkdb[5];            /* FFT: the five strongest peaks, Hz and dB (pkf 0 = none) */
    uint8_t  thd_why;                    /* FFT: TW_* */
    uint32_t avg_n;                      /* Math Avg: captures in the average */
    uint8_t  pk;                         /* Pulse: the worst find of this capture, kind * 2 + polarity (PK_*); 0 = none */
    uint16_t pcol;                       /* ... its screen column; PCOL_LEFT / PCOL_RIGHT = not on the screen, and which side */
    float    pw;                         /* ... its width, samples */
    uint32_t pat;                        /* ... the sample it begins at */
    pref_t   pr;                         /* Pulse: the limits (last: ana_reset keeps them) */
} ana_t;
_Static_assert(sizeof(ana_t) <= ANA_STATE_SIZE, "analysis state too big");

/* ---- text ----------------------------------------------------------------------------------- */

static char *put_s(char *p, const char *s)
{
    while (*s)
        *p++ = *s++;
    return p;
}

static char *put_u(char *p, unsigned v)
{
    char t[10];
    int n = 0;
    do {
        t[n++] = (char)('0' + v % 10);
        v /= 10;
    } while (v);
    while (n)
        *p++ = t[--n];
    return p;
}

/* 4 significant digits with an SI prefix: "1.000kHz", "12.50us"; "--" if not > 0 */
static char *put_eng(char *p, float v, const char *unit)
{
    static const char pre[] = "pnum kMG";
    int e = 4;
    if (v < 0.0f) {
        *p++ = '-';
        v = -v;
    }
    if (!(v > 0.0f) || v > 1e15f)
        return put_s(p, "--");
    while (v >= 999.95f && e < 7) {
        v *= 0.001f;
        e++;
    }
    while (v < 0.99995f && e > 0) {
        v *= 1000.0f;
        e--;
    }
    unsigned scale = v < 9.9995f ? 1000 : v < 99.995f ? 100 : 10;
    unsigned iv = (unsigned)(v * (float)scale + 0.5f);
    p = put_u(p, iv / scale);
    *p++ = '.';
    for (unsigned d = scale / 10; d; d /= 10)
        *p++ = (char)('0' + iv / d % 10);
    if (pre[e] != ' ')
        *p++ = pre[e];
    return put_s(p, unit);
}

static char *put_fix1(char *p, float v, const char *unit)      /* one decimal: "-12.5%" */
{
    if (v < 0.0f) {
        *p++ = '-';
        v = -v;
    }
    unsigned iv = (unsigned)(v * 10.0f + 0.5f);
    p = put_u(p, iv / 10);
    *p++ = '.';
    *p++ = (char)('0' + iv % 10);
    return put_s(p, unit);
}

static const char *src(int ch)                     /* 2 = the pair CH1 - CH2 (decode_ui.c fifo_read) */
{
    return ch == 2 ? "CH1-CH2" : ch ? "CH2" : "CH1";
}

/* ---- firmware state ------------------------------------------------------------------------- */

static uint8_t *scratch(void)            /* the FIL sector buffer, if no file is open */
{
    return FW_FIL_U32(0) == 0 ? FW_FIL_BUF : 0;
}

typedef struct {
    float start, inv;                    /* first sample of column 0, columns per sample */
    int c0, c1;                          /* columns shown */
} cmap_t;

static void cmap_get(cmap_t *m, uint32_t n)
{
    float spc = FW_WIN_SPC;
    m->c0 = FW_WIN_C0;
    m->c1 = FW_WIN_C1;
    m->start = (float)FW_WIN_START;
    if (!(spc > 0.01f && spc < 1e6f) || m->c0 < 0 || m->c1 >= COLS || m->c0 > m->c1) {
        spc = (float)n / COLS;           /* unknown: the whole record across the screen */
        m->start = 0.0f;
        m->c0 = 0;
        m->c1 = COLS - 1;
    }
    m->inv = 1.0f / spc;
}

static int col_of(const cmap_t *m, uint32_t i)
{
    float c = ((float)i - m->start) * m->inv;
    return c >= 0.0f && c < (float)COLS ? (int)c : -1;
}

/* R4 = 300 columns of (hi, lo) codes, shown over columns c0..c1.
 * The slot no longer holds what the stock firmware may have saved or loaded as its reference R4,
 * so that one counts as not loaded from here on (its file 1:/system/R4.bin stays; it is loaded
 * again at the next start, or replaced when a reference is saved into R4): the stock firmware
 * then never shows our trace as its R4, also after the analysis mode has been left. */
static void ref_show(const int8_t *hi, const int8_t *lo, int c0, int c1)
{
    FW_REF_VALID(REF_SLOT) = 0;
    fw_fpga_write(0x72, REF_SLOT);
    fw_fpga_write(0x73, 1);
    fw_fpga_write(0x74, (uint8_t)hi[0] << 8 | (uint8_t)lo[0]);   /* first word twice, as FUN_08042B8C */
    for (int c = 0; c < COLS; c++)
        fw_fpga_write(0x74, (uint8_t)hi[c] << 8 | (uint8_t)lo[c]);
    fw_fpga_write(0x73, 0);
    fw_fpga_write(0x77 + 2 * REF_SLOT, c0);
    fw_fpga_write(0x78 + 2 * REF_SLOT, c1);
    unsigned mask = 1u << REF_SLOT;
    for (int r = 0; r < 4; r++)           /* plus the firmware's own shown references */
        if (FW_REF_SHOWN(r) == 1 && FW_REF_VALID(r) == 1)
            mask |= 1u << r;
    fw_fpga_write(0x75, (int)mask);
}

void ana_ref_off(void)
{
    fw_ref_mask_update();                /* the firmware's own R1..R4 state */
}

/* join neighbouring columns into a continuous line; empty columns (lo > hi) take the previous one */
static void connect(int8_t *hi, int8_t *lo, int c0, int c1)
{
    int prev = 0, have = 0;
    for (int c = c0; c <= c1; c++) {
        if (lo[c] > hi[c]) {
            if (!have)
                continue;
            hi[c] = lo[c] = (int8_t)prev;
        }
        int mid = (hi[c] + lo[c]) / 2;
        if (have) {
            if (prev > hi[c])
                hi[c] = (int8_t)prev;
            if (prev < lo[c])
                lo[c] = (int8_t)prev;
        }
        prev = mid;
        have = 1;
    }
}

static int8_t clamp8(int v)
{
    return (int8_t)(v > 127 ? 127 : v < -128 ? -128 : v);
}

static float vdiv(int ch);

/* CH2's V/div over CH1's, x256: scales CH2 codes to CH1 codes for the pair CH1 - CH2 */
int ana_col16(int32_t i)
{
    float spc = FW_WIN_SPC, c;
    if (!(spc > 0.001f && spc < 1e6f))
        return -32768;
    c = ((float)i - (float)(int32_t)FW_WIN_START) * 16.0f / spc;
    return c < -32000.0f ? -32000 : c > 32000.0f ? 32000 : (int)c;
}

int32_t ana_trig_index(uint32_t depth, uint32_t rate, const char *tb, int32_t hpos)
{
    float s = 0.0f, f = 1.0f;
    unsigned digits = 0;
    if (!tb || !rate)
        return ANA_NO_TRIG;
    for (; *tb >= '0' && *tb <= '9'; tb++, digits++)
        s = s * 10.0f + (float)(*tb - '0');
    if (*tb == '.')
        for (tb++; *tb >= '0' && *tb <= '9'; tb++)
            s += (float)(*tb - '0') * (f *= 0.1f);
    switch (*tb) {                                   /* the unit's first letter: ns us ms s */
    case 'n': s *= 1e-9f; break;
    case 'u': s *= 1e-6f; break;
    case 'm': s *= 1e-3f; break;
    case 's': break;
    default: return ANA_NO_TRIG;
    }
    if (!digits)
        return ANA_NO_TRIG;
    float at = (float)(depth / 2u) - (depth >= 8000u ? 64.0f : 48.0f) - (float)hpos / 25.0f * (float)rate * s;
    if (!(at > -2.0e9f && at < 2.0e9f))
        return ANA_NO_TRIG;
    return (int32_t)(at + (at >= 0.0f ? 0.5f : -0.5f));
}

int ana_vratio_q8(void)
{
    float va = vdiv(0), vb = vdiv(1);
    return va > 0.0f && vb > 0.0f && vb < 100.0f * va ? (int)(vb / va * 256.0f + 0.5f) : 256;
}

/* ---- Meas --------------------------------------------------------------------------------- */

typedef struct { int mn, mx; uint16_t h[64]; } p1_t;
typedef struct { int tl, th, bl, bh; int32_t st, sb; uint32_t nt, nb; } p2_t;
typedef struct {
    float l10, l50, l90, prev, t10, t50, t90;
    float first, last_r, last_f, s_rise, s_fall, s_pw, s_nw;
    uint32_t i;
    uint16_t nr, nf, n_rise, n_fall, n_pw, n_nw;
    int8_t state;                        /* -1 = first sample, 0 = low, 1 = high */
    uint8_t have;                        /* t10 (rising) / t90 (falling) seen in this transition */
} p3_t;

static void p1_feed(void *c, int8_t s)
{
    p1_t *p = c;
    if (s < p->mn)
        p->mn = s;
    if (s > p->mx)
        p->mx = s;
    p->h[(s + 128) >> 2]++;
}

static void p2_feed(void *c, int8_t s)
{
    p2_t *p = c;
    if (s >= p->tl && s <= p->th) {
        p->st += s;
        p->nt++;
    }
    if (s >= p->bl && s <= p->bh) {
        p->sb += s;
        p->nb++;
    }
}

/* Edges with 10 % / 90 % hysteresis; times are interpolated level crossings in samples. */
static void p3_feed(void *c, int8_t s)
{
    p3_t *p = c;
    float v = s, pv = p->prev, i = (float)p->i++;
    p->prev = v;
    if (p->state < 0) {
        p->state = v >= p->l50;
        return;
    }
#define CROSS(L) (i - 1.0f + ((L) - pv) / (v - pv))
    if (!p->state) {
        if (pv < p->l10 && v >= p->l10) {
            p->t10 = CROSS(p->l10);
            p->have = 1;
        }
        if (pv < p->l50 && v >= p->l50)
            p->t50 = CROSS(p->l50);
        if (v >= p->l90) {
            float t90 = pv < p->l90 ? CROSS(p->l90) : i;
            if (p->have) {
                p->s_rise += t90 - p->t10;
                p->n_rise++;
            }
            if (!p->nr)
                p->first = p->t50;
            if (p->nf) {
                p->s_nw += p->t50 - p->last_f;
                p->n_nw++;
            }
            p->last_r = p->t50;
            p->nr++;
            p->state = 1;
            p->have = 0;
        }
    } else {
        if (pv > p->l90 && v <= p->l90) {
            p->t90 = CROSS(p->l90);
            p->have = 1;
        }
        if (pv > p->l50 && v <= p->l50)
            p->t50 = CROSS(p->l50);
        if (v <= p->l10) {
            float t10 = pv > p->l10 ? CROSS(p->l10) : i;
            if (p->have) {
                p->s_fall += t10 - p->t90;
                p->n_fall++;
            }
            if (p->nr) {
                p->s_pw += p->t50 - p->last_r;
                p->n_pw++;
            }
            p->last_f = p->t50;
            p->nf++;
            p->state = 0;
            p->have = 0;
        }
    }
#undef CROSS
}

static int measure(mres_t *r, int ch, uint32_t n)
{
    union {                                          /* one pass at a time: keeps the frame small */
        p1_t a;
        p2_t b;
        p3_t e;
    } u;
    p1_t *a = &u.a;
    a->mn = 127;
    a->mx = -128;
    for (int k = 0; k < 64; k++)
        a->h[k] = 0;
    fifo_read(ch, n, p1_feed, a);
    int mn = a->mn, mx = a->mx;
    r->mn = (int8_t)mn;
    r->mx = (int8_t)mx;
    r->per = r->pw = r->nw = r->rise = r->fall = 0.0f;
    r->nr = 0;
    if (mx - mn < 8)
        return 0;                                    /* flat: no levels */
    int mid = ((mn + mx) / 2 + 128) >> 2, tb = mid + 1, bb = mid - 1;
    for (int k = mid + 1; k < 64; k++)
        if (a->h[k] > a->h[tb])
            tb = k;
    for (int k = mid - 1; k >= 0; k--)
        if (a->h[k] > a->h[bb])
            bb = k;
    p2_t *b = &u.b;
    b->tl = tb * 4 - 128 - 4;
    b->th = tb * 4 - 128 + 7;
    b->bl = bb * 4 - 128 - 4;
    b->bh = bb * 4 - 128 + 7;
    b->st = b->sb = 0;
    b->nt = b->nb = 0;
    fifo_read(ch, n, p2_feed, b);
    r->top = b->nt ? (float)b->st / (float)b->nt : (float)mx;
    r->base = b->nb ? (float)b->sb / (float)b->nb : (float)mn;
    if (r->top - r->base < 4.0f) {                   /* noise-like: use the extremes */
        r->top = mx;
        r->base = mn;
    }
    float amp = r->top - r->base;
    p3_t *ep = &u.e;
    for (unsigned k = 0; k < sizeof *ep; k++)
        ((uint8_t *)ep)[k] = 0;
#define e (*ep)
    e.l10 = r->base + 0.1f * amp;
    e.l50 = r->base + 0.5f * amp;
    e.l90 = r->base + 0.9f * amp;
    e.state = -1;
    fifo_read(ch, n, p3_feed, &e);
    r->nr = e.nr;
    r->first = e.first;
    if (e.nr >= 2)
        r->per = (e.last_r - e.first) / (float)(e.nr - 1);
    if (e.n_pw)
        r->pw = e.s_pw / e.n_pw;
    if (e.n_nw)
        r->nw = e.s_nw / e.n_nw;
    if (e.n_rise)
        r->rise = e.s_rise / e.n_rise;
    if (e.n_fall)
        r->fall = e.s_fall / e.n_fall;
#undef e
    return 1;
}

static void stat_add(stat_t *s, float v, uint32_t runs)
{
    if (runs == 1 || v < s->lo)
        s->lo = v;
    if (runs == 1 || v > s->hi)
        s->hi = v;
    s->sum = runs == 1 ? v : s->sum + v;
}

static float duty(const mres_t *r)
{
    return r->pw > 0.0f && r->nw > 0.0f ? 100.0f * r->pw / (r->pw + r->nw)
         : r->pw > 0.0f && r->per > 0.0f ? 100.0f * r->pw / r->per : -1.0f;
}

static int run_meas(ana_t *a, int ch, uint32_t n)
{
    if (!measure(&a->m[0], ch, n)) {
        a->err = E_FLAT;
        return 0;
    }
    a->has2 = ch < 2 && FW_CH_ON(ch ^ 1) != 0 && measure(&a->m[1], ch ^ 1, n);   /* not for the pair */
    a->delay = 0.0f;
    if (a->has2 && a->m[0].nr && a->m[1].nr) {
        float d = a->m[1].first - a->m[0].first, per = a->m[0].per;
        if (per > 0.0f)                              /* nearest edge: -T/2 .. T/2 */
            while (d > 0.5f * per)
                d -= per;
        a->delay = d;
    }
    float sp = 1.0f / (float)a->rate;
    a->runs++;
    if (a->m[0].per > 0.0f)
        stat_add(&a->st[0], (float)a->rate / a->m[0].per, a->runs);
    stat_add(&a->st[1], duty(&a->m[0]), a->runs);
    stat_add(&a->st[2], a->m[0].rise * sp, a->runs);
    stat_add(&a->st[3], a->delay * sp, a->runs);
    return 0;
}

/* Honest values (2026-12-06, from the OpenOSC comparison): "~" before the frequency and the duty when the record holds
 * fewer than two whole periods (under three rising edges); ">" before the overshoot (preshoot) when the record reaches
 * the top (bottom) of the ADC's range: the real peak was higher than what was captured. */
static int meas_line(const ana_t *a, int ch, unsigned line, char *o)
{
    const mres_t *r = &a->m[line == 2];
    float sp = 1.0f / (float)a->rate, amp = r->top - r->base;
    const char *few = r->nr < 3 ? "~" : "";
    char *p = o;
    switch (line) {
    case 0:
    case 2:
        if (line == 2 && !a->has2)
            return 0;
        p = put_s(put_s(p, src(line == 2 ? ch ^ 1 : ch)), " ");
        p = put_eng(r->per > 0.0f ? put_s(p, few) : p, r->per > 0.0f ? (float)a->rate / r->per : 0.0f, "Hz  ");
        if (line == 0)
            p = put_eng(put_s(p, "T "), r->per * sp, "s  ");
        p = put_s(p, "duty ");
        p = duty(r) >= 0.0f ? put_fix1(put_s(p, few), duty(r), "%") : put_s(p, "--");
        if (line == 0) {
            p = put_s(p, "  +W ");
            p = put_eng(p, r->pw * sp, "s");
        } else if (a->m[0].nr && r->nr) {
            p = put_s(p, "  dly ");
            p = put_eng(p, a->delay * sp, "s ");
            p = a->m[0].per > 0.0f ? put_fix1(p, 360.0f * a->delay / a->m[0].per, "deg") : p;
        }
        break;
    case 1:
        p = put_s(p, "rise ");                       /* under one sample: only a bound */
        p = put_eng(r->rise < 1.0f && r->rise > 0.0f ? put_s(p, "<") : p, r->rise < 1.0f && r->rise > 0.0f ? sp : r->rise * sp, "s  fall ");
        p = put_eng(r->fall < 1.0f && r->fall > 0.0f ? put_s(p, "<") : p, r->fall < 1.0f && r->fall > 0.0f ? sp : r->fall * sp, "s  over ");
        p = put_fix1(r->mx >= 127 ? put_s(p, ">") : p, amp > 0.0f ? 100.0f * ((float)r->mx - r->top) / amp : 0.0f, "%  pre ");
        p = put_fix1(r->mn <= -127 ? put_s(p, ">") : p, amp > 0.0f ? 100.0f * (r->base - (float)r->mn) / amp : 0.0f, "%");
        break;
    case 3:
        if (a->runs < 2)
            return 0;
        p = put_s(p, "n");
        p = put_u(p, a->runs);
        p = put_s(p, "  ");
        p = put_eng(p, a->st[0].lo, "Hz..");
        p = put_eng(p, a->st[0].hi, "Hz  rise ");
        if (a->st[2].hi < sp) {                      /* all under one sample */
            p = put_eng(put_s(p, "<"), sp, "s");
        } else {
            p = put_eng(p, a->st[2].lo, "s..");
            p = put_eng(p, a->st[2].hi, "s");
        }
        break;
    default:                                         /* (four lines of ANA_LINES) */
        return 0;
    }
    *p = 0;
    return 1;
}

/* ---- Math ------------------------------------------------------------------------------------ */

typedef struct {
    cmap_t   m;
    int8_t  *hi, *lo;
    int32_t *sum;                        /* Avg: per-column sums and counts */
    uint16_t *cnt;
    uint32_t i;
    int      za, zb, op;
    float    kb;                         /* CH2 codes -> CH1 codes (V/div ratio), signed by op */
} mx_t;

/* the firmware's double V/div as a float, by bits (no soft-double library); 0 if unusable */
static float vdiv(int ch)
{
    const volatile uint32_t *w = FW_CH_VDIV_W(ch);
    uint32_t hi = w[1], lo = w[0];
    int e = (int)(hi >> 20 & 0x7FF) - 1023 + 127;
    if (e <= 0 || e >= 255 || (hi >> 31))
        return 0.0f;
    union { uint32_t u; float f; } v = {(uint32_t)e << 23 | (hi & 0xFFFFF) << 3 | lo >> 29};
    return v.f;
}

static void mx_col(mx_t *x, int v)
{
    int c = col_of(&x->m, x->i++);
    if (c < 0)
        return;
    if (x->sum) {
        x->sum[c] += v;
        x->cnt[c]++;
        return;
    }
    if (v > x->hi[c])
        x->hi[c] = (int8_t)v;
    if (v < x->lo[c])
        x->lo[c] = (int8_t)v;
}

static void mx_feed2(void *c, int8_t a, int8_t b)
{
    mx_t *x = c;
    float d = (float)(a - x->za) + x->kb * (float)(b - x->zb);    /* op 0: 1-2, op 1: 1+2 */
    mx_col(x, clamp8((int)(d + (d < 0.0f ? -0.5f : 0.5f)) + x->za)); /* drawn around CH1's zero */
}

static void mx_feed1(void *c, int8_t s)
{
    mx_col(c, s);
}

static int run_math(ana_t *a, int opt, int ch, uint32_t n)
{
    uint8_t *w = scratch();
    if (!w) {
        a->err = E_BUSY;
        return 0;
    }
    /* scratch: [0] magic, [4] captures, [8] int16 average x16 [300], then hi/lo [300] each,
     * then (Avg) int32 sums [300] and u16 counts [300] */
    uint32_t *hdr = (uint32_t *)w;
    int16_t *avg = (int16_t *)(w + 8);
    mx_t x;
    x.hi = (int8_t *)(w + 8 + 2 * COLS);
    x.lo = x.hi + COLS;
    x.sum = 0;
    x.cnt = 0;
    x.i = 0;
    x.op = opt;
    x.za = FW_CH_POS(0);
    x.zb = FW_CH_POS(1);
    float va = vdiv(0), vb = vdiv(1);
    x.kb = va > 0.0f && vb > 0.0f ? vb / va : 1.0f;
    if (!opt)
        x.kb = -x.kb;
    cmap_get(&x.m, n);
    for (int c = 0; c < COLS; c++) {
        x.hi[c] = -128;
        x.lo[c] = 127;
    }
    if (opt == 2) {                                  /* average of the decode channel */
        x.sum = (int32_t *)(x.lo + COLS);
        x.cnt = (uint16_t *)(x.sum + COLS);
        for (int c = 0; c < COLS; c++)
            x.sum[c] = x.cnt[c] = 0;
        fifo_read(ch, n, mx_feed1, &x);
        if (hdr[0] != MAGIC_AVG || a->avg_n == 0) { /* new average (or the buffer was reused) */
            hdr[0] = MAGIC_AVG;
            a->avg_n = 0;
        }
        if (a->avg_n < AVG_MAX)
            a->avg_n++;
        for (int c = 0; c < COLS; c++) {
            if (!x.cnt[c])
                continue;
            int m16 = (int)(x.sum[c] * 16 / (int32_t)x.cnt[c]);
            avg[c] = (int16_t)(a->avg_n == 1 ? m16 : avg[c] + (m16 - avg[c]) / (int)a->avg_n);
            x.hi[c] = x.lo[c] = clamp8((avg[c] + 8) >> 4);
        }
    } else if (opt == 3) {                           /* envelope over the run = persistence */
        int8_t *eh = (int8_t *)avg, *el = eh + COLS;
        fifo_read(ch, n, mx_feed1, &x);
        connect(x.hi, x.lo, x.m.c0, x.m.c1);
        if (hdr[0] != MAGIC_ENVL || a->avg_n == 0) {
            hdr[0] = MAGIC_ENVL;
            a->avg_n = 0;
            for (int c = 0; c < COLS; c++) {
                eh[c] = -128;
                el[c] = 127;
            }
        }
        a->avg_n++;
        for (int c = 0; c < COLS; c++) {
            if (x.lo[c] <= x.hi[c]) {
                eh[c] = x.hi[c] > eh[c] ? x.hi[c] : eh[c];
                el[c] = x.lo[c] < el[c] ? x.lo[c] : el[c];
            }
            x.hi[c] = eh[c];
            x.lo[c] = el[c];
        }
    } else {
        fifo_read2(n, mx_feed2, &x);
    }
    connect(x.hi, x.lo, x.m.c0, x.m.c1);
    ref_show(x.hi, x.lo, x.m.c0, x.m.c1);
    a->runs++;
    return 0;
}

/* ---- FFT -------------------------------------------------------------------------------------- *
 * 1024-point real FFT (a 512-point complex FFT of the even/odd samples plus the split step),
 * fixed-point Q15 with a 1/2 scale per stage; power spectra of consecutive 1024-sample blocks of
 * the record are averaged (Welch, no overlap). Scratch: int16 x[1024] then float power[512].   */

static int q15_sin(unsigned k)
{
    k &= 1023;
    return k < 256 ? SIN_Q15[k] : k < 512 ? SIN_Q15[512 - k] : k < 768 ? -SIN_Q15[k - 512]
                                                                      : -SIN_Q15[1024 - k];
}

static int q15_cos(unsigned k)
{
    return q15_sin(k + 256);
}

static void fft512(int16_t *x)
{
    for (unsigned i = 1, j = 0; i < 512; i++) {      /* bit reversal */
        unsigned bit = 256;
        for (; j & bit; bit >>= 1)
            j ^= bit;
        j |= bit;
        if (i < j) {
            int16_t t0 = x[2 * i], t1 = x[2 * i + 1];
            x[2 * i] = x[2 * j];
            x[2 * i + 1] = x[2 * j + 1];
            x[2 * j] = t0;
            x[2 * j + 1] = t1;
        }
    }
    for (unsigned len = 2; len <= 512; len <<= 1) {
        unsigned half = len >> 1, step = 1024 / len;
        for (unsigned k = 0; k < half; k++) {
            int wr = q15_cos(k * step), wi = -q15_sin(k * step);
            for (unsigned i = k; i < 512; i += len) {
                int16_t *p = x + 2 * i, *q = x + 2 * (i + half);
                int tr = (q[0] * wr - q[1] * wi) >> 15, ti = (q[0] * wi + q[1] * wr) >> 15;
                int ar = p[0], ai = p[1];
                p[0] = (int16_t)((ar + tr) >> 1);
                p[1] = (int16_t)((ai + ti) >> 1);
                q[0] = (int16_t)((ar - tr) >> 1);
                q[1] = (int16_t)((ai - ti) >> 1);
            }
        }
    }
}

typedef struct {
    int16_t *x;
    float   *pw;
    uint32_t k;                          /* samples in the current block */
    int32_t  sum;                        /* for the block mean */
    uint16_t blocks;
    uint8_t  win;                        /* 0 Hann, 1 Rect, 2 Blackman */
    int8_t   mn, mx;                     /* the record's extremes (a clipped one gives no THD) */
} ff_t;

static void fft_block(ff_t *f)
{
    int16_t *x = f->x;
    int mean = f->sum / 1024;
    for (unsigned i = 0; i < 1024; i++) {
        int v = (x[i] - mean) * 128;                 /* codes -> Q15 / 2 */
        if (f->win == 0)
            v = v * (32768 - q15_cos(i)) >> 16;       /* 0.5 - 0.5 cos */
        else if (f->win == 2)                         /* 0.42 - 0.5 cos + 0.08 cos 2x */
            v = v * (13763 - (q15_cos(i) >> 1) + (q15_cos(2 * i) * 2621 >> 15)) >> 15;
        x[i] = (int16_t)v;
    }
    fft512(x);                                       /* Z[k] / 512 */
    for (unsigned k = 0; k < 512; k++) {             /* split: X[k] from Z[k], Z[512-k]* */
        unsigned m = (512 - k) & 511;
        float zr = x[2 * k], zi = x[2 * k + 1], cr = x[2 * m], ci = -x[2 * m + 1];
        float er = 0.5f * (zr + cr), ei = 0.5f * (zi + ci);       /* even part */
        float orr = 0.5f * (zi - ci), oi = -0.5f * (zr - cr);     /* odd part = -j/2 (Z - Z*) */
        float wr = q15_cos(k) * (1.0f / 32768), wi = -q15_sin(k) * (1.0f / 32768);
        float xr = er + wr * orr - wi * oi, xi = ei + wr * oi + wi * orr;
        f->pw[k] += xr * xr + xi * xi;
    }
    f->blocks++;
    f->k = 0;
    f->sum = 0;
}

static void ff_feed(void *c, int8_t s)
{
    ff_t *f = c;
    f->x[f->k++] = s;
    f->sum += s;
    if (s < f->mn)
        f->mn = s;
    if (s > f->mx)
        f->mx = s;
    if (f->k == 1024)
        fft_block(f);
}

static float db10(float p)                           /* 10 log10(p), p > 0; ~0.01 dB */
{
    union { float f; uint32_t u; } v = {p};
    float e = (float)((int)(v.u >> 23) - 127);
    v.u = (v.u & 0x7FFFFFu) | 0x3F800000u;           /* mantissa in 1..2 */
    float m = v.f - 1.0f;
    float l2 = e + m * (1.4234853f - m * (0.5877338f - m * 0.1655588f));   /* log2(1 + m) */
    return 3.0103f * l2;
}

/* ---- the FFT's numbers (2026-12-06, from the OpenOSC comparison) ----------------------------------------------------
 * A peak's frequency between the bins: a parabola through the log power of the three bins at its top. Its level: the
 * energy of its lobe (2 W + 1 bins) over the window's noise bandwidth, right wherever the tone falls between bins. THD:
 * H2 .. H9's lobes against the fundamental's, none with Rect (its leakage would count as harmonics), a fundamental near
 * DC, H2 past half the sample rate, a weak (under -26 dB) or a clipped record. The five strongest peaks, each at least
 * two lobes from a stronger one. */
enum { TW_OK, TW_RECT, TW_DC, TW_NOH2, TW_CLIP, TW_WEAK };
static const uint8_t FW_LOBE[3] = {2, 1, 3};             /* half a lobe in bins: Hann, Rect, Blackman */
static const float FW_ENBW[3] = {1.5f, 1.0f, 1.73f};     /* the noise bandwidth in bins */

static float lobe(const float *pw, int k, int w)        /* the energy of the bins k - w .. k + w within 1 .. 511 */
{
    float e = 0.0f;
    for (int i = k - w; i <= k + w; i++)
        if (i >= 1 && i < 512)
            e += pw[i];
    return e;
}

static float root(float r)                               /* the square root (no maths library in the patch): a first guess */
{                                                        /* from the exponent (within a few %), then Newton */
    union { float f; uint32_t u; } v = {r};
    if (r <= 0.0f)
        return 0.0f;
    v.u = (v.u >> 1) + 0x1FC00000u;
    for (int it = 0; it < 4; it++)
        v.f = 0.5f * (v.f + r / v.f);
    return v.f;
}

static float off_bin(const float *pw, int k, int rect)   /* -0.5 .. 0.5: where the peak at bin k lies between the bins */
{
    if (k < 2 || k > 510 || pw[k - 1] <= 0.0f || pw[k] <= 0.0f || pw[k + 1] <= 0.0f)
        return 0.0f;
    if (rect) {                                   /* Rect's sinc: the bigger neighbour's share of the two magnitudes */
        float m0 = root(pw[k]), mn = root(pw[k + 1] > pw[k - 1] ? pw[k + 1] : pw[k - 1]);
        float d = mn / (m0 + mn);
        return pw[k + 1] > pw[k - 1] ? d : -d;
    }
    float y0 = db10(pw[k - 1]), y1 = db10(pw[k]), y2 = db10(pw[k + 1]), den = y0 - 2.0f * y1 + y2;
    float d = den < 0.0f ? 0.5f * (y0 - y2) / den : 0.0f;
    return d > 0.5f ? 0.5f : d < -0.5f ? -0.5f : d;
}

static void fft_peaks(ana_t *a, const ff_t *f, float norm, unsigned best_k)
{
    const float *pw = f->pw, hz = (float)a->rate / 1024.0f;
    int w = FW_LOBE[f->win], k = (int)best_k;
    float d = off_bin(pw, k, f->win == 1), fund = lobe(pw, k, w);
    a->peak_f = ((float)k + d) * hz;
    a->peak_db = fund > 0.0f ? db10(fund / FW_ENBW[f->win] * norm) : -200.0f;
    for (unsigned j = 0; j < 5; j++) {                 /* the five strongest, each two lobes from a stronger one */
        int top = 0;
        for (int i = 2; i < 511; i++) {
            if (pw[i] <= pw[i - 1] || pw[i] < pw[i + 1] || (top && pw[i] <= pw[top]))
                continue;
            unsigned near = 0;
            for (unsigned q = 0; q < j; q++) {
                float c = a->pkf[q] / hz - (float)i;
                near |= c < 4.0f * (float)w + 1.0f && c > -4.0f * (float)w - 1.0f;
            }
            if (!near)
                top = i;
        }
        a->pkf[j] = top ? ((float)top + off_bin(pw, top, f->win == 1)) * hz : 0.0f;
        a->pkdb[j] = top ? db10(lobe(pw, top, w) / FW_ENBW[f->win] * norm) : -200.0f;
    }
    a->thd = -1.0f;
    a->thd_why = f->win == 1 ? TW_RECT : k < 3 * w + 1 ? TW_DC : 2.0f * ((float)k + d) + (float)w > 511.0f ? TW_NOH2
               : f->mx >= 127 || f->mn <= -127 ? TW_CLIP : a->peak_db < -26.0f || fund <= 0.0f ? TW_WEAK : TW_OK;
    if (a->thd_why != TW_OK)
        return;
    float h = 0.0f;
    for (int m = 2; m <= 9; m++) {
        int c = (int)((float)m * ((float)k + d) + 0.5f);
        if (c + w > 511)
            break;
        h += lobe(pw, c, w);
    }
    a->thd = 100.0f * root(h / fund);
}

static __attribute__((noinline)) int run_fft(ana_t *a, int opt, int ch, uint32_t n)   /* (a frame of its own: not under Meas) */
{
    uint8_t *w = scratch();
    if (!w) {
        a->err = E_BUSY;
        return 0;
    }
    ff_t f;
    f.x = (int16_t *)w;
    f.pw = (float *)(w + 2048);
    f.k = 0;
    f.sum = 0;
    f.blocks = 0;
    f.win = (uint8_t)(opt < 3 ? opt : 0);
    f.mn = 127;
    f.mx = -128;
    for (int k = 0; k < 512; k++)
        f.pw[k] = 0.0f;
    fifo_read(ch, n < 1024 ? 1024 : n - n % 1024, ff_feed, &f);
    if (!f.blocks) {
        a->err = E_FLAT;
        return 0;
    }
    /* 0 dB = a sine of 4 divisions (100 codes) amplitude: the split step leaves |X[k]| = the
     * windowed amplitude in input units (x128), window gain 0.5 (Hann) or 1 */
    float ref = 100.0f * 128.0f * (f.win == 0 ? 0.5f : f.win == 2 ? 0.42f : 1.0f), norm = 1.0f / (ref * ref * f.blocks);
    int8_t *hi = (int8_t *)w, *lo = hi + COLS;       /* x[] is free now */
    float best = -1.0f;
    unsigned best_k = 0;
    for (int c = 0; c < COLS; c++) {
        unsigned k0 = (unsigned)c * 512 / COLS, k1 = (unsigned)(c + 1) * 512 / COLS;
        float p = 0.0f;
        for (unsigned k = k0 ? k0 : 1; k < k1; k++) {   /* skip DC */
            if (f.pw[k] > p)
                p = f.pw[k];
            if (f.pw[k] > best && k > 1) {
                best = f.pw[k];
                best_k = k;
            }
        }
        float db = p > 0.0f ? db10(p * norm) : -200.0f;
        int code = 100 + (int)((db - DB_TOP) * (25.0f / DB_DIV));   /* top line = +100 codes */
        hi[c] = lo[c] = clamp8(code < -100 ? -100 : code);
    }
    connect(hi, lo, 0, COLS - 1);
    ref_show(hi, lo, 0, COLS - 1);
    fft_peaks(a, &f, norm, best_k);
    a->runs++;
    return 0;
}

/* ---- Mask --------------------------------------------------------------------------------- */

typedef struct { uint32_t magic, sum; int8_t hi[COLS], lo[COLS]; } env_t;

static uint32_t env_sum(const env_t *e)
{
    uint32_t s = 0;
    for (int c = 0; c < COLS; c++)
        s = s * 31u + (uint8_t)e->hi[c] * 257u + (uint8_t)e->lo[c];
    return s;
}

static void cols_of(int ch, uint32_t n, cmap_t *m, int8_t *hi, int8_t *lo)
{
    mx_t x;
    x.hi = hi;
    x.lo = lo;
    x.sum = 0;
    x.cnt = 0;
    x.i = 0;
    cmap_get(m, n);
    x.m = *m;
    for (int c = 0; c < COLS; c++) {
        hi[c] = -128;
        lo[c] = 127;
    }
    fifo_read(ch, n, mx_feed1, &x);
    connect(hi, lo, m->c0, m->c1);
}

static const uint8_t TOL[] = {2, 4, 8, 16};

int ana_learn(void *st, int opt, int ch, uint32_t n)
{
    ana_t *a = st;
    uint8_t *w = scratch();
    a->valid = 1;
    if (!w) {
        a->err = E_BUSY;
        return 0;
    }
    env_t *e = (env_t *)w;
    int8_t *hi = (int8_t *)(e + 1), *lo = hi + COLS;
    cmap_t m;
    int tol = TOL[opt & 3];
    cols_of(ch, n, &m, hi, lo);
    for (int c = 0; c < COLS; c++) {                 /* +-1 column and +-tol codes of slack */
        int h = -128, l = 127;
        for (int d = c - 1; d <= c + 1; d++)
            if (d >= m.c0 && d <= m.c1 && lo[d] <= hi[d]) {
                h = hi[d] > h ? hi[d] : h;
                l = lo[d] < l ? lo[d] : l;
            }
        e->hi[c] = h < l ? 127 : clamp8(h + tol);    /* no data: anything passes */
        e->lo[c] = h < l ? -128 : clamp8(l - tol);
    }
    e->magic = MAGIC_ENV;
    e->sum = env_sum(e);
    ref_show(e->hi, e->lo, m.c0, m.c1);
    a->runs = a->fails = 0;
    a->err = E_OK;
    a->valid = 1;
    return 1;
}

static int run_mask(ana_t *a, int ch, uint32_t n)
{
    uint8_t *w = scratch();
    env_t *e = (env_t *)w;
    if (!w) {
        a->err = E_BUSY;
        return 0;
    }
    if (e->magic != MAGIC_ENV || e->sum != env_sum(e)) {
        a->err = E_NOMASK;
        return 0;
    }
    int8_t *hi = (int8_t *)(e + 1), *lo = hi + COLS;
    cmap_t m;
    cols_of(ch, n, &m, hi, lo);
    int bad = -1;
    for (int c = m.c0; c <= m.c1 && bad < 0; c++)
        if (lo[c] <= hi[c] && (hi[c] > e->hi[c] || lo[c] < e->lo[c]))
            bad = c;
    ref_show(e->hi, e->lo, m.c0, m.c1);
    a->runs++;
    if (bad < 0)
        return 0;
    a->fails++;
    a->fail_col = (uint8_t)(bad / 2);
    return 1;
}

/* ---- Pulse ------------------------------------------------------------------------------------
 * The software pulse trigger. One pass over the record with the two learnt levels: an edge is
 * whole when the signal has gone from below 25 % to above 75 % of the swing (or back), and is
 * timed at its 50 % crossing; a time is the stretch between two edges. A stretch cut by the
 * record's start or end is never short, but it is long once it is longer than the longest allowed.
 * A runt leaves a level by 25 % of the swing and is back within 10 % of it without a whole edge.
 * Of several finds in one capture the first is kept, unless a later one is clearly worse (pu_find). */

enum { PK_SHORT = 1, PK_LONG, PK_RUNT };          /* a find: kind * 2 + polarity (1 = the high time, a bump from the low level) */
enum { PW_SHORT = 1, PW_LONG = 2, PW_RUNT = 4 };  /* what is looked for */
enum { PCOL_LEFT = 0xFFFE, PCOL_RIGHT = 0xFFFF }; /* ana_t.pcol of a find that is not on the screen */

typedef struct { int mn, mx; } pmm_t;
typedef struct {
    float l10, l25, l50, l75, l90, prev;
    float t50, edge;                     /* the 50 % crossing of the edge under way; the last whole edge (< 0: none yet) */
    float lim[2][2];                     /* [low, high][shortest, longest], samples: the limits (longest 0 = not judged);
                                          * while learning (want 0) the times seen */
    float score, kw;                     /* the worst find: how far outside, its width */
    uint32_t i, part_at, kat;
    uint32_t s0, s1;                     /* the samples the screen shows: s0 .. s1 - 1 */
    uint16_t n[2];                       /* whole times seen */
    int8_t state;                        /* -1 = first sample, 0 = low, 1 = high */
    uint8_t part, want, kind;            /* part: the level has been left by a quarter */
    uint8_t on;                          /* the find that is kept is on the screen */
} pu_t;

static void pmm_feed(void *c, int8_t s)
{
    pmm_t *p = c;
    if (s < p->mn)
        p->mn = s;
    if (s > p->mx)
        p->mx = s;
}

static void pu_init(pu_t *p, int base, int top)
{
    float amp = (float)(top - base);
    for (unsigned k = 0; k < sizeof *p; k++)
        ((uint8_t *)p)[k] = 0;
    p->l10 = (float)base + 0.10f * amp;
    p->l25 = (float)base + 0.25f * amp;
    p->l50 = (float)base + 0.50f * amp;
    p->l75 = (float)base + 0.75f * amp;
    p->l90 = (float)base + 0.90f * amp;
    p->edge = -1.0f;
    p->state = -1;
}

/* The find to show: the first one, unless a later one is clearly further outside its limit (by a
 * quarter). So a glitch wins over the cut time before it, and of many times that are all as short
 * as each other the first is shown, not a later one that is a hair shorter. The screen shows a part
 * of the record: a find on it takes the place of one that is not, unless that one is clearly the
 * worse of the two. */
static inline __attribute__((always_inline)) void pu_find(pu_t *p, unsigned kind, float score, float w, uint32_t at)
{
    int on = at >= p->s0 && at < p->s1;
    if (score > p->score * 1.25f || (on && !p->on && score * 1.25f >= p->score)) {
        p->score = score;
        p->kind = (uint8_t)kind;
        p->kw = w;
        p->kat = at;
        p->on = (uint8_t)on;
    }
}

/* the low (pol 0) or high time that began at the last edge ends at t; whole = by an edge, and it began with one */
static void pu_time(pu_t *p, int pol, float t, int whole)
{
    float from = p->edge < 0.0f ? 0.0f : p->edge, w = t - from;
    float *l = p->lim[pol];
    if (!p->want) {                               /* learning: the shortest and the longest */
        if (whole) {
            if (!p->n[pol] || w < l[0])
                l[0] = w;
            if (!p->n[pol] || w > l[1])
                l[1] = w;
            p->n[pol]++;
        }
        return;
    }
    if (!(l[1] > 0.0f))                           /* no whole time of this kind was learnt */
        return;
    if (whole) {
        p->n[pol]++;
        if ((p->want & PW_SHORT) && w < l[0])
            pu_find(p, PK_SHORT * 2 + (unsigned)pol, l[0] / (w > 0.25f ? w : 0.25f), w, (uint32_t)from);
    }
    if ((p->want & PW_LONG) && w > l[1])
        pu_find(p, PK_LONG * 2 + (unsigned)pol, w / l[1], w, (uint32_t)from);
}

static void pu_feed(void *c, int8_t s)
{
    pu_t *p = c;
    float v = s, pv = p->prev, i = (float)p->i++;
    p->prev = v;
    if (p->state < 0) {
        p->state = v >= p->l50;
        return;
    }
    if (!p->state) {
        if (pv < p->l50 && v >= p->l50)
            p->t50 = i - 1.0f + (p->l50 - pv) / (v - pv);
        if (!p->part && v >= p->l25) {
            p->part = 1;
            p->part_at = p->i - 1;
        }
        if (v >= p->l75) {                        /* a whole rising edge: the low time is over */
            pu_time(p, 0, p->t50, p->edge >= 0.0f);
            p->edge = p->t50;
            p->state = 1;
            p->part = 0;
        } else if (p->part && v <= p->l10) {      /* up by a quarter and back */
            if (p->want & PW_RUNT)
                pu_find(p, PK_RUNT * 2 + 1, 1.5f, 0.0f, p->part_at);
            p->part = 0;
        }
    } else {
        if (pv > p->l50 && v <= p->l50)
            p->t50 = i - 1.0f + (p->l50 - pv) / (v - pv);
        if (!p->part && v <= p->l75) {
            p->part = 1;
            p->part_at = p->i - 1;
        }
        if (v <= p->l25) {                        /* a whole falling edge: the high time is over */
            pu_time(p, 1, p->t50, p->edge >= 0.0f);
            p->edge = p->t50;
            p->state = 0;
            p->part = 0;
        } else if (p->part && v >= p->l90) {      /* down by a quarter and back */
            if (p->want & PW_RUNT)
                pu_find(p, PK_RUNT * 2, 1.5f, 0.0f, p->part_at);
            p->part = 0;
        }
    }
}

static uint32_t pref_sum(const pref_t *r)
{
    const uint8_t *b = (const uint8_t *)r->w;
    uint32_t s = MAGIC_PULSE;
    for (unsigned k = 0; k < sizeof *r - 8; k++)
        s = s * 31u + b[k];
    return s;
}

static int pref_ok(const pref_t *r)
{
    return r->magic == MAGIC_PULSE && r->sum == pref_sum(r);
}

/* V/div and position of the channels the source reads, as one number: the learnt levels are codes,
 * and a code is another voltage once either has changed. */
static unsigned pulse_vkey(int ch)
{
    unsigned k = 0;
    for (int c = 0; c < 2; c++)
        if (ch == 2 || c == ch)
            k = k * 31u + FW_CH_VDIV_W(c)[1] + (uint16_t)FW_CH_POS(c);
    return (k ^ k >> 16) & 0xFFFFu;
}

int ana_learn_pulse(void *st, int ch, uint32_t n, uint32_t rate)
{
    ana_t *a = st;
    pref_t *r = &a->pr;
    union {                                       /* one pass at a time: keeps the frame small */
        pmm_t a;
        p2_t b;
        pu_t e;
    } u;
    a->valid = 1;
    a->rate = rate ? rate : 1;
    a->pk = 0;
    a->runs = a->fails = 0;
    r->magic = 0;                                 /* a Learn that fails leaves no limits */
    u.a.mn = 127;
    u.a.mx = -128;
    fifo_read(ch, n, pmm_feed, &u.a);
    int mn = u.a.mn, mx = u.a.mx, q = (mx - mn) / 4;
    if (mx - mn < 16) {                           /* flat, or too small to tell a runt from noise */
        a->err = E_FLAT;
        return 0;
    }
    u.b.tl = mx - q;                              /* the levels: the mean of the upper and of the lower quarter */
    u.b.th = 127;
    u.b.bl = -128;
    u.b.bh = mn + q;
    u.b.st = u.b.sb = 0;
    u.b.nt = u.b.nb = 0;
    fifo_read(ch, n, p2_feed, &u.b);
    int top = u.b.nt ? (int)((float)u.b.st / (float)u.b.nt + 128.5f) - 128 : mx;
    int base = u.b.nb ? (int)((float)u.b.sb / (float)u.b.nb + 128.5f) - 128 : mn;
    pu_init(&u.e, base, top);
    fifo_read(ch, n, pu_feed, &u.e);
    if (!u.e.n[0] && !u.e.n[1]) {
        a->err = E_NOPULSE;
        return 0;
    }
    float sp = 1.0f / (float)a->rate;
    for (int pol = 0; pol < 2; pol++) {
        r->w[pol][0] = u.e.n[pol] ? u.e.lim[pol][0] * sp : 0.0f;
        r->w[pol][1] = u.e.n[pol] ? u.e.lim[pol][1] * sp : 0.0f;
    }
    r->top = (int8_t)top;
    r->base = (int8_t)base;
    r->vkey = (uint16_t)pulse_vkey(ch);
    r->magic = MAGIC_PULSE;
    r->sum = pref_sum(r);
    a->err = E_OK;
    return 1;
}

/* The samples the screen shows (s0 .. s1 - 1), and the column of a sample or which side of the screen
 * it is on. Frames of their own, so that the column map is not on the stack under the pass. */
static __attribute__((noinline)) void pulse_screen(uint32_t n, uint32_t *s0, uint32_t *s1)
{
    cmap_t m;
    float end;
    cmap_get(&m, n);
    end = m.start + (float)COLS / m.inv;
    *s0 = m.start > 0.0f ? (uint32_t)m.start : 0;
    *s1 = end > 0.0f ? (uint32_t)end : 0;
}

static __attribute__((noinline)) unsigned pulse_col(uint32_t n, uint32_t at, uint32_t s0)
{
    cmap_t m;
    int c;
    cmap_get(&m, n);
    c = col_of(&m, at);
    return c >= 0 ? (unsigned)c : at < s0 ? PCOL_LEFT : PCOL_RIGHT;
}

static __attribute__((noinline)) int run_pulse(ana_t *a, int opt, int ch, uint32_t n)   /* (a frame of its own: not under Meas) */
{
    static const uint8_t want[4] = {PW_SHORT | PW_LONG | PW_RUNT, PW_SHORT, PW_LONG, PW_RUNT};
    const pref_t *r = &a->pr;
    pu_t p;
    float rate = (float)a->rate;
    a->pk = 0;
    if (!pref_ok(r)) {
        a->err = E_NOLIM;
        return 0;
    }
    if (r->vkey != pulse_vkey(ch)) {
        a->err = E_MOVED;
        return 0;
    }
    pu_init(&p, r->base, r->top);
    p.want = want[opt & 3];
    pulse_screen(n, &p.s0, &p.s1);
    for (int pol = 0; pol < 2; pol++) {           /* an eighth and 1.5 samples of slack either way */
        p.lim[pol][0] = r->w[pol][0] * rate * 0.875f - 1.5f;
        p.lim[pol][1] = r->w[pol][1] > 0.0f ? r->w[pol][1] * rate * 1.125f + 1.5f : 0.0f;
    }
    fifo_read(ch, n, pu_feed, &p);
    if (p.state >= 0)
        pu_time(&p, p.state, (float)n, 0);        /* the time the record's end cuts */
    a->runs++;
    if (!p.kind)
        return 0;
    a->fails++;
    a->pk = p.kind;
    a->pw = p.kw;
    a->pat = p.kat;
    a->pcol = (uint16_t)pulse_col(n, p.kat, p.s0);
    return 1;
}

static int pulse_line(const ana_t *a, unsigned line, char *o)
{
    static const char *const kind[] = {"", "short ", "long ", "runt "};
    const pref_t *r = &a->pr;
    char *p = o;
    switch (line) {
    case 0:                                       /* the limits as learnt */
        p = put_s(p, "Pulse");
        for (int pol = 1; pol >= 0; pol--)
            if (r->w[pol][1] > 0.0f) {
                float lo = r->w[pol][0], hi = r->w[pol][1];
                p = put_s(p, pol ? "  +W " : "  -W ");
                if (hi - lo <= 0.02f * hi) {
                    p = put_eng(p, 0.5f * (lo + hi), "s");
                } else {
                    p = put_eng(p, lo, "s..");
                    p = put_eng(p, hi, "s");
                }
            }
        break;
    case 1:
        p = put_u(put_s(p, "pass "), a->runs - a->fails);
        p = put_u(put_s(p, "  hit "), a->fails);
        break;
    case 2:                                       /* this capture's find */
        if (!a->pk)
            return 0;
        p = put_s(p, kind[a->pk >> 1 & 3]);
        p = put_s(p, a->pk & 1 ? "+" : "-");
        if (a->pk >> 1 != PK_RUNT)
            p = put_eng(put_s(p, "W "), a->pw / (float)a->rate, "s");
        if (a->pcol < COLS)
            p = put_fix1(put_s(p, " at div "), (float)a->pcol / 25.0f, "");
        else
            p = put_s(p, a->pcol == PCOL_LEFT ? ", left of the screen" : ", right of the screen");
        break;
    default:
        return 0;
    }
    *p = 0;
    return 1;
}

/* ---- common ----------------------------------------------------------------------------------- */

void ana_reset(void *st)                          /* a new run or mode; the limits of Pulse stay if they are whole */
{
    ana_t *a = st;
    uint8_t *p = st;
    unsigned n = pref_ok(&a->pr) ? (unsigned)((uint8_t *)&a->pr - p) : sizeof(ana_t);
    for (unsigned k = 0; k < n; k++)
        p[k] = 0;
}

int ana_run(void *st, int mode, int opt, int ch, uint32_t n, uint32_t rate)
{
    ana_t *a = st;
    a->rate = rate ? rate : 1;
    a->err = E_OK;
    a->valid = 1;
    switch (mode) {
    case M_MEAS: return run_meas(a, ch, n);
    case M_MATH: return run_math(a, opt, ch, n);
    case M_FFT:  return run_fft(a, opt, ch, n);
    case M_MASK: return run_mask(a, ch, n);
    case M_PULSE: return run_pulse(a, opt, ch, n);
    }
    return 0;
}

int ana_line(const void *st, int mode, int opt, int ch, unsigned line, char *out)
{
    static const char *const err[] = {"", "No signal (flat)", "File in use: stop logging first",
                                      "No mask yet: Learn on a good capture", "No limits yet: Learn on a good capture",
                                      "V/div or position changed: Learn again", "No whole pulse in this capture", ""};
    const ana_t *a = st;
    char *p = out;
    if (!a->valid)
        return 0;
    if (a->err) {
        if (line)
            return 0;
        *put_s(p, err[a->err & 7]) = 0;
        return 1;
    }
    switch (mode) {
    case M_MEAS:
        return meas_line(a, ch, line, out);
    case M_MATH:
        if (line)
            return 0;
        p = put_s(p, "R4 = ");
        p = put_s(p, opt == 3 ? "envelope " : opt == 2 ? "average " : opt ? "CH1 + CH2" : "CH1 - CH2");
        if (opt >= 2) {
            p = put_s(p, src(ch));
            p = put_s(p, " x");
            p = put_u(p, a->avg_n);
        } else {
            p = put_s(p, " (in CH1 V/div, at CH1 zero)");
        }
        break;
    case M_FFT:
        if (line == 0) {
            p = put_s(put_s(put_s(p, "R4 = FFT "), src(ch)), " ");
            p = put_s(p, opt == 1 ? "rect  0.." : opt == 2 ? "Blackman  0.." : "Hann  0..");
            p = put_eng(p, (float)a->rate * 0.5f, "Hz  ");
            p = put_eng(p, (float)a->rate * 0.5f / 12.0f, "Hz/div");
        } else if (line == 1) {
            p = put_s(p, "10dB/div top 0dB  peak ");
            p = put_eng(p, a->peak_f, "Hz ");
            p = put_fix1(p, a->peak_db, "dB");
        } else if (line == 2) {                      /* THD, or why there is none */
            static const char *const why[6] = {"", "(Rect window)", "(near DC)", "(no H2 below fs/2)", "(clipped)", "(weak)"};
            if (a->thd >= 0.0f) {
                p = put_fix1(put_s(p, "THD "), a->thd, "%  ");
                p = put_fix1(p, a->thd > 0.0f ? db10(a->thd * a->thd * 1e-4f) : -200.0f, "dB  H2..H9");
            } else {
                p = put_s(put_s(p, "THD -- "), why[a->thd_why < 6 ? a->thd_why : 0]);
            }
        } else if (line - 3 < 5 && a->pkf[line - 3] > 0.0f) {     /* the five peaks (Details) */
            *p++ = '#';
            p = put_u(p, line - 2);
            p = put_eng(put_s(p, " "), a->pkf[line - 3], "Hz ");
            p = put_fix1(p, a->pkdb[line - 3], "dB");
        } else {
            return 0;
        }
        break;
    case M_MASK:
        if (line)
            return 0;
        p = put_s(p, "Mask +-");
        p = put_u(p, TOL[opt & 3]);
        p = put_s(p, "  pass ");
        p = put_u(p, a->runs - a->fails);
        p = put_s(p, "  fail ");
        p = put_u(p, a->fails);
        if (a->fails) {
            p = put_s(p, "  at div ");
            p = put_fix1(p, (float)a->fail_col * 2.0f / 25.0f, "");
        }
        break;
    case M_PULSE:
        return pulse_line(a, line, out);
    default:
        return 0;
    }
    *p = 0;
    return 1;
}

const char *ana_name(int mode)
{
    static const char *const n[] = {"Meas", "Math", "FFT", "Mask", "Pulse"};
    return mode >= M_MEAS && mode < M_END ? n[mode - M_MEAS] : "?";
}

int ana_opts(int mode)
{
    return mode == M_MATH || mode == M_MASK || mode == M_PULSE ? 4 : mode == M_FFT ? 3 : 1;
}

const char *ana_opt(int mode, int opt)
{
    static const char *const math[] = {"1-2", "1+2", "Avg", "Env"}, *const fft[] = {"Hann", "Rect", "Blackman"},
                             *const tol[] = {"Tol 2", "Tol 4", "Tol 8", "Tol 16"},
                             *const pulse[] = {"Any", "Short", "Long", "Runt"};
    switch (mode) {
    case M_MATH: return math[opt & 3];
    case M_FFT:  return fft[opt < 3 ? opt : 0];
    case M_MASK: return tol[opt & 3];
    case M_PULSE: return pulse[opt & 3];
    }
    return "-";
}

/* ---- generator: DMX / RDM test frames --------------------------------------------------------- *
 * The table (8192 x 14 bit) holds one frame at 4 table samples per bit; the DDS plays it at
 * 1 us per sample (frame period 8.192 ms, 122 Hz). Amplitude, offset and output on/off stay as
 * set in the generator menu. Table code 0 is the LOW output level and 0x3FFF the high one (seen in
 * a loopback to CH1, analysis/NOTES.md "Generator loopback"). A DMX line idles high: the mark
 * (idle, a 1 bit, the stop bits, the mark after break) is the high level, which is also what the
 * decoder takes as mark on a single wire (decoder.h: sample > threshold); the break, the start bit
 * and a 0 bit are low. GEN_INV plays the DMX frame with the two levels swapped, as a line probed
 * the wrong way round would look, for testing the automatic polarity.                           */

#define GEN_SPB  4
#define GEN_INC  274877907u              /* 2^48 / (8192 * 125): 1 table sample per us at 125 MHz */
#define GEN_HIGH 0x3FFFu                 /* table code of the high level; the low one is 0 */

static void gen_level(unsigned *i, unsigned code, unsigned n)
{
    for (; n && *i < 8192; n--, ++*i)
        fw_fpga_write(0x84, (int)code);
}

static void gen_byte(unsigned *i, unsigned b, unsigned mark)     /* mark: the table code of a 1 */
{
    gen_level(i, mark ^ GEN_HIGH, GEN_SPB);                      /* start bit: space */
    for (int k = 0; k < 8; k++)                                  /* LSB first */
        gen_level(i, (b >> k) & 1 ? mark : mark ^ GEN_HIGH, GEN_SPB);
    gen_level(i, mark, 2 * GEN_SPB);                             /* two stop bits */
}

void gen_signal(int kind)
{
    if (kind == GEN_OFF) {
        FW_GEN_TABLE_OK = 0;                         /* the firmware re-uploads its table */
        fw_gen_program();
        return;
    }
    /* RDM DISC_UNIQUE_BRANCH request, broadcast, whole UID range, from a prototype-range UID */
    static const uint8_t dub[36] = {
        0xCC, 0x01, 36, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0x7F, 0xF0, 0x00, 0x00, 0x00, 0x01,
        0x00, 0x01, 0x00, 0x00, 0x00, 0x10, 0x00, 0x01, 12,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF};
    unsigned i = 0, mark = kind == GEN_INV ? 0 : GEN_HIGH;
    fw_fpga_write(0x83, 1);                          /* table address 0 */
    gen_level(&i, mark ^ GEN_HIGH, 176);             /* BREAK 176 us */
    gen_level(&i, mark, 12);                         /* MAB 12 us */
    if (kind != GEN_RDM) {
        for (unsigned k = 0; k <= 180; k++)          /* start code 0, slot k = k */
            gen_byte(&i, k, mark);
    } else {
        unsigned cs = 0;
        for (unsigned k = 0; k < sizeof dub; k++) {
            gen_byte(&i, dub[k], mark);
            cs += dub[k];
        }
        gen_byte(&i, cs >> 8 & 0xFF, mark);
        gen_byte(&i, cs & 0xFF, mark);
    }
    gen_level(&i, mark, 8192);                       /* mark until the end of the table */
    fw_fpga_write(0x80, GEN_INC & 0xFFFF);
    fw_fpga_write(0x81, GEN_INC >> 16);
    fw_fpga_write(0x82, 0);
    fw_fpga_write(0x8B, 0);                          /* table mode */
    FW_GEN_TABLE_OK = 0;
}

/* ---- generator: a waveform from the PC (step 53) ---------------------------------------------------------------------
 * The same table and registers as gen_signal, filled run by run over USB (`:DECode GEN CLEAR`, `GEN L <code> <count>`,
 * `GEN PLAY <ns>`): any one-wire protocol, at any rate, and levels between low and high. */
void gen_clear(void)
{
    fw_fpga_write(0x83, 1);                          /* table address 0 */
}

unsigned gen_run(unsigned at, unsigned code, unsigned n)
{
    gen_level(&at, code, n);                         /* (stops at the table's end) */
    return at;
}

void gen_play(unsigned at, unsigned code, uint32_t ns)
{
    uint32_t r = 0, lo = 0, hi = 0;                  /* the DDS step 2^38 / ns (rounded), bit by bit: no 64-bit division */
    for (int b = 38; b >= 0; b--) {
        r = r << 1 | (b == 38);
        hi = hi << 1 | lo >> 31;
        lo <<= 1;
        if (r >= ns) {
            r -= ns;
            lo |= 1;
        }
    }
    if (2 * r >= ns && ++lo == 0)
        hi++;
    gen_level(&at, code, 8192);                      /* the rest of the table at the last level */
    fw_fpga_write(0x80, (int)(lo & 0xFFFF));
    fw_fpga_write(0x81, (int)(lo >> 16));
    fw_fpga_write(0x82, (int)(hi & 0xFFFF));
    fw_fpga_write(0x8B, 0);                          /* table mode */
    FW_GEN_TABLE_OK = 0;                             /* (the firmware's own waveform again at its next programming) */
}
