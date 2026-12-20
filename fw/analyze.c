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
#include <stddef.h>
#include <stdint.h>
#include "menu.h"
#include "strips.h"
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

enum { E_OK, E_FLAT, E_BUSY, E_NOMASK, E_NOLIM, E_MOVED, E_NOPULSE, E_NOGEN, E_CHOFF, E_SPAN, E_NOIN, E_LOST, E_NOIN2 };

#define FP_COLS 131                      /* the FFT plot's columns: one to two pixels of its 262 */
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
    union {
        struct {
            mres_t   m[2];               /* [0] decode channel, [1] the other one */
            float    delay;              /* samples, decode channel -> other channel */
            stat_t   st[4];              /* frequency, duty, rise time, delay over the run */
        };
        uint8_t spec[FP_COLS + 1];       /* FFT (Meas's numbers are not its): the plot screen's columns, half dB under 0 dB (0 .. 160); */
    };                                   /* [FP_COLS]: the marker, column + 1 (0 = none) */
    float    peak_f, peak_db;            /* FFT: the strongest peak (its frequency between the bins, its lobe's level) */
    float    thd;                        /* FFT: THD in % of the fundamental (H2 .. H9); < 0 = none, thd_why says why */
    float    pkf[5], pkdb[5];            /* FFT: the five strongest peaks, Hz and dB (pkf 0 = none) */
    uint8_t  thd_why;                    /* FFT: TW_* */
    uint8_t  gflag;                      /* Meas: GF_* of the gain and phase below */
    float    gain_db, phase;             /* Meas: CH2 against CH1 at the signal's frequency, dB and degrees (-180 .. 180; negative = CH2 lags) */
    uint32_t avg_n;                      /* Math Avg: captures in the average */
    uint8_t  pk;                         /* Pulse: the worst find of this capture, kind * 2 + polarity (PK_*); 0 = none */
    uint16_t pcol;                       /* ... its screen column; PCOL_LEFT / PCOL_RIGHT = not on the screen, and which side */
    float    pw;                         /* ... its width, samples */
    uint32_t pat;                        /* ... the sample it begins at */
    uint32_t t0;                         /* FFT on its screen: ms, force a trigger after it (ana_fft_wait) */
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
/* (a slot and the set of ours that are shown: Bode drew two until it got a screen of its own) */
static void ref_slot_show(int slot, const int8_t *hi, const int8_t *lo, int c0, int c1, unsigned ours)
{
    FW_REF_VALID(slot) = 0;
    fw_fpga_write(0x72, slot);
    fw_fpga_write(0x73, 1);
    fw_fpga_write(0x74, (uint8_t)hi[0] << 8 | (uint8_t)lo[0]);   /* first word twice, as FUN_08042B8C */
    for (int c = 0; c < COLS; c++)
        fw_fpga_write(0x74, (uint8_t)hi[c] << 8 | (uint8_t)lo[c]);
    fw_fpga_write(0x73, 0);
    fw_fpga_write(0x77 + 2 * slot, c0);
    fw_fpga_write(0x78 + 2 * slot, c1);
    unsigned mask = ours;
    for (int r = 0; r < 4; r++)           /* plus the firmware's own shown references */
        if (FW_REF_SHOWN(r) == 1 && FW_REF_VALID(r) == 1)
            mask |= 1u << r;
    fw_fpga_write(0x75, (int)mask);
}

static void ref_show(const int8_t *hi, const int8_t *lo, int c0, int c1)
{
    ref_slot_show(REF_SLOT, hi, lo, c0, c1, 1u << REF_SLOT);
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

static float tb_seconds(const char *tb)             /* a time base's name ("500us", "1.0ms", "5.0ns", "1.0s") in seconds; 0 = not read */
{
    float s = 0.0f, f = 1.0f;
    unsigned digits = 0;
    if (!tb)
        return 0.0f;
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
    default: return 0.0f;
    }
    return digits ? s : 0.0f;
}

int32_t ana_trig_index(uint32_t depth, uint32_t rate, const char *tb, int32_t hpos)
{
    float s = tb_seconds(tb);
    if (!rate || !(s > 0.0f))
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

static float db10(float p);
static float root(float r);

/* ---- Meas: gain and phase of CH2 against CH1 (2026-12-12, the first step of a Bode plot on the scope) -----------------
 * Both channels are correlated with a cosine and a sine of the period Meas found on the decode channel, over a whole
 * number of periods of the same capture: one bin of a Fourier transform at a frequency that is known. The oscillator
 * is a rotation by 2 pi / period per sample (no sine table), pulled back to length 1 every 256 samples. The mean of
 * each channel is taken out afterwards (sum x * sum cos / N), so an offset does not count where the periods do not
 * fill whole samples. Gain = the amplitudes' ratio with both V/div; phase = CH2's angle minus CH1's. */
enum { GF_OK, GF_LOW, GF_CLIP, GF_NONE = 0xFF };   /* LOW: CH2's sine is under 2 codes; CLIP: a channel reaches the ADC's range */
typedef struct {
    float c, s, cd, sd, sc, ss;          /* the oscillator, its step, the sums of cos and sin */
    float sx[2], ic[2], qs[2];           /* per channel: sum x, sum x cos, sum x sin */
    uint32_t i, n;
    int8_t mn[2], mx[2];
} gf_t;
typedef struct {
    float db, ph;                        /* CH2 against CH1: dB (-99.9 = nothing on CH2), degrees -180 .. 180 */
    float amp[2];                        /* each channel's sine, codes */
    uint8_t clip[2], span[2];            /* reaches the ADC's range; highest - lowest code */
} gres_t;

static void gf_feed(void *ctx, int8_t x, int8_t y)
{
    gf_t *g = ctx;
    if (g->i >= g->n)
        return;
    float c = g->c, s = g->s;
    g->sc += c;
    g->ss += s;
    g->sx[0] += (float)x;
    g->ic[0] += (float)x * c;
    g->qs[0] += (float)x * s;
    g->sx[1] += (float)y;
    g->ic[1] += (float)y * c;
    g->qs[1] += (float)y * s;
    if (x < g->mn[0]) g->mn[0] = x;
    if (x > g->mx[0]) g->mx[0] = x;
    if (y < g->mn[1]) g->mn[1] = y;
    if (y > g->mx[1]) g->mx[1] = y;
    g->c = c * g->cd - s * g->sd;
    g->s = s * g->cd + c * g->sd;
    if (!(++g->i & 255u)) {              /* rounding lets the length drift: 1 / sqrt(r) near r = 1 */
        float k = 1.5f - 0.5f * (g->c * g->c + g->s * g->s);
        g->c *= k;
        g->s *= k;
    }
}

static float atan_deg(float y, float x)              /* atan2 in degrees, -180 .. 180; within 0.001 degrees */
{
    float ax = x < 0.0f ? -x : x, ay = y < 0.0f ? -y : y, t, r = 0.0f;
    if (ax == 0.0f && ay == 0.0f)
        return 0.0f;
    int swap = ay > ax;
    t = swap ? ax / ay : ay / ax;                    /* 0 .. 1 */
    if (t > 0.26794919f) {                           /* over tan 15: atan t = 30 deg + atan((sqrt3 t - 1) / (sqrt3 + t)) */
        t = (1.7320508f * t - 1.0f) / (1.7320508f + t);
        r = 0.52359878f;
    }
    float t2 = t * t;
    r += t * (1.0f - t2 * (0.33333333f - t2 * (0.2f - t2 * 0.14285714f)));
    r *= 57.29578f;
    if (swap)
        r = 90.0f - r;
    if (x < 0.0f)
        r = 180.0f - r;
    return y < 0.0f ? -r : r;
}

/* the fit over the whole periods of `per` samples in the first n samples; 0 = not possible (a period under 4 samples
 * or longer than the record). Nothing of the frequency on CH1: amp[0] is 0 and db, ph mean nothing. */
/* The sums to a result. Its own routine, so that its locals are not on the stack while the record is read. */
static __attribute__((noinline)) int gain_out(const gf_t *g, gres_t *r, int in)
{
    int out = in ^ 1;
    float inv = 1.0f / (float)g->n, pw[2], ii[2], qq[2];
    for (int k = 0; k < 2; k++) {
        ii[k] = g->ic[k] - g->sx[k] * inv * g->sc;
        qq[k] = g->qs[k] - g->sx[k] * inv * g->ss;
        pw[k] = ii[k] * ii[k] + qq[k] * qq[k];
        r->amp[k] = 2.0f * root(pw[k]) * inv;
        r->clip[k] = g->mx[k] >= 127 || g->mn[k] <= -127;
        r->span[k] = (uint8_t)(g->mx[k] - g->mn[k]);
    }
    r->db = -99.9f;
    r->ph = 0.0f;
    if (!(pw[in] > 0.0f))
        return 1;
    float va = vdiv(in), vb = vdiv(out);
    r->db = pw[out] > 0.0f ? db10(pw[out] / pw[in]) : -99.9f;
    if (va > 0.0f && vb > 0.0f && r->db > -99.0f)
        r->db += db10(vb / va * (vb / va));
    r->ph = atan_deg(qq[in] * ii[out] - qq[out] * ii[in], ii[in] * ii[out] + qq[in] * qq[out]);
    if (r->ph > -0.05f && r->ph < 0.05f)             /* (no "-0.0") */
        r->ph = 0.0f;
    if (r->db > -0.05f && r->db < 0.05f)
        r->db = 0.0f;
    return 1;
}

static __attribute__((noinline)) int gain_fit(float per, uint32_t n, gres_t *r, int in)   /* in: the input's channel, 0 or 1 */
{
    gf_t g;
    if (!(per >= 4.0f) || per > (float)n)
        return 0;
    float th = 6.2831853f / per, t2 = th * th;       /* 0 .. pi / 2: the series are good to 1e-6 there */
    for (unsigned k = 0; k < sizeof g / 4; k++)
        ((uint32_t *)&g)[k] = 0;
    g.mn[0] = g.mn[1] = 127;
    g.mx[0] = g.mx[1] = -128;
    g.sd = th * (1.0f - t2 / 6.0f * (1.0f - t2 / 20.0f * (1.0f - t2 / 42.0f * (1.0f - t2 / 72.0f))));
    g.cd = 1.0f - t2 / 2.0f * (1.0f - t2 / 12.0f * (1.0f - t2 / 30.0f * (1.0f - t2 / 56.0f * (1.0f - t2 / 90.0f))));
    g.c = 1.0f;
    g.n = (uint32_t)((float)(uint32_t)((float)n / per) * per + 0.5f);      /* whole periods */
    if (g.n > n)
        g.n = n;
    fifo_read2(n, gf_feed, &g);
    return gain_out(&g, r, in);
}

static __attribute__((noinline)) void run_gain(ana_t *a, int ch, uint32_t n)
{
    gres_t r;
    a->gflag = GF_NONE;
    if (ch > 1 || !FW_CH_ON(ch ^ 1) || !gain_fit(a->m[0].per, n, &r, 0) || !(r.amp[0] > 0.0f))   /* (not has2: an output lost */
        return;                                      /* in the noise has no edges, and counts) */
    a->gain_db = r.db;
    a->phase = r.ph;
    a->gflag = r.clip[0] || r.clip[1] ? GF_CLIP : r.amp[1] < 2.0f ? GF_LOW : GF_OK;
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
        if (per > 0.0f) {                            /* nearest edge: -T/2 .. T/2 */
            while (d > 0.5f * per)
                d -= per;
            while (d < -0.5f * per)                  /* (2026-12-12: CH2's first edge well before CH1's gave -315 deg for +45) */
                d += per;
        }
        a->delay = d;
    }
    run_gain(a, ch, n);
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
    case 4:                                          /* always CH2 against CH1: the circuit's input on CH1, its output on CH2 */
        if (a->gflag == GF_NONE)
            return 0;
        p = put_s(p, "CH2/CH1 ");
        if (a->gain_db <= -99.0f) {                  /* nothing of the frequency on CH2: no number */
            p = put_eng(put_s(p, "no output at "), (float)a->rate / a->m[0].per, "Hz");
            break;
        }
        p = put_fix1(p, a->gain_db, "dB ");
        p = put_fix1(p, a->phase, "deg at ");
        p = put_eng(p, (float)a->rate / a->m[0].per, "Hz");
        p = put_s(p, a->gflag == GF_CLIP ? " clip" : a->gflag == GF_LOW ? " low" : "");
        break;
    default:                                         /* (five lines of ANA_LINES) */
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
#ifdef FW_OLD_GEN
    return (float)FW_CH_VDIV_I(ch) * 0.000025f;
#else
    const volatile uint32_t *w = FW_CH_VDIV_W(ch);
    uint32_t hi = w[1], lo = w[0];
    int e = (int)(hi >> 20 & 0x7FF) - 1023 + 127;
    if (e <= 0 || e >= 255 || (hi >> 31))
        return 0.0f;
    union { uint32_t u; float f; } v = {(uint32_t)e << 23 | (hi & 0xFFFFF) << 3 | lo >> 29};
    return v.f;
#endif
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
    f.win = (uint8_t)((opt & 3) < 3 ? opt & 3 : 0);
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
    unsigned avg = (unsigned)opt >> 4 & 3u, keep = a->runs + 1u;      /* (the plot screen) Average: off, over 4, over 16 captures */
    avg = avg == 1 ? 4u : avg == 2 ? 16u : 1u;
    if (keep > avg)
        keep = avg;
    for (unsigned k = 0; k < FP_COLS; k++) {         /* the plot's columns: the highest of the trace's columns in each, */
        int top = -100;                              /* as half dB under 0 dB; averaged as they are (in dB, as a "video" average) */
        for (unsigned c = k * COLS / FP_COLS; c < (k + 1u) * COLS / FP_COLS; c++)
            if (hi[c] > top)
                top = hi[c];
        unsigned v = (unsigned)(100 - top) * 4u / 5u;
        a->spec[k] = (uint8_t)((a->spec[k] * (keep - 1u) + v + keep / 2u) / keep);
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
            k = k * 31u +
#ifdef FW_OLD_GEN
                (uint32_t)FW_CH_VDIV_I(c) +
#else
                FW_CH_VDIV_W(c)[1] +
#endif
                (uint16_t)FW_CH_POS(c);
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

/* ---- Bode (2026-12-12; analysis/bode_design.md) ------------------------------------------------------------------------
 * The sweep is a hunt (decode_ui.c): ana_bode_begin sets the first frequency, then for every single shot ana_run fits
 * the point (gain_fit, at the frequency that was set: nothing is measured from edges), may ask for the shot again with
 * another V/div, stores the point, draws the curves and sets the next frequency; 1 at the end. The generator (from
 * 2026-12-13 the sweep's own business: the user stays on the Bode screen): begin notes its waveform and whether its
 * output is on, makes it a sine and switches the output on (decode_ui.c has asked); per point only the DDS word
 * (registers 0x80 .. 0x82) is written; end switches the output off again if it was off, gives the waveform back and
 * has fw_gen_program play the user's settings again. The amplitude is the generator's own setting (the Bode list's
 * Amplitude row steps it). "No signal on CH1" when CH1 shows no sine all the same. Time base: the fastest with 8 periods
 * in the record (16 divisions). The block is the analysis state seen another way (the same first 11 bytes). */
static char *pl_hz(char *p, float f);
#define BODE_MAX 58                      /* points kept in the state itself: 5.7 decades at 10 a decade */
#define BODE_BIG 251                     /* points kept in the area strips free (strips.h fa_claim): 5 decades at 50 a decade */
#define BODE_AREA (BODE_BIG * 6u + 2u)   /* its last bytes: gain, phase, and a word a point: bit 15 "low", bits 0 .. 14 its place */
#define RF_WANT 0x01u                    /* `rf`: Refine is Auto for this sweep */
#define RF_REF  0x02u                    /* the points have places of their own (the refinement has begun): not the even grid */
#define RF_NEW  0x04u                    /* a point was put in during this pass over the sweep */
#define RF_IN2  0x08u                    /* Input = CH2: the generator and the circuit's input are on CH2, its output on CH1 (option bit 3) */
#define RF_PASS 0x10u                    /* bits 4 .. 6: passes made */
#define POS_MAX 32767u                   /* a point's place, in 128ths of a step of the even grid: point k of that grid is at k x 128 exactly, */
#define POS_STEP 128u                    /* a point put in between two halves their distance (seven times, at most); 251 points reach 32000 */
#define BODE_START 0x5A                  /* in `tries` of a sweep just begun: the generator is not switched yet (ana_bode_tune) */
#define BODE_ZOOM 0xA5                   /* in `tries` of a finished sweep: the next one starts at v0[0] Hz and spans t0 / 1000 decades (ana_bode_zoom) */
enum { MK_OFF, MK_M, MK_A, MK_B };       /* the plot's markers: none, one (M), or the pair A (in mk) and B with one of them active */
#define BP_NONE  (-32768)                /* no fit at this frequency (under 4 samples a period) */
#define BP_NOOUT (-999)                  /* nothing of the frequency on CH2 */
typedef struct {
    uint32_t rate, runs;
    int8_t   err;
    uint8_t  f1, valid;                  /* (f1 where ana_t has has2) the index of Stop */
    uint8_t  n, cur;                     /* points of the sweep; the one being taken (== n: done) */
    uint8_t  f0, ppd;                    /* the index of Start; points a decade */
    uint8_t  tries;                      /* shots of this point so far */
    uint8_t  on;                         /* the sweep runs: time base, V/div and the DDS word are ours */
    uint8_t  tb0;                        /* the time base before */
    uint8_t  mk;                         /* the plot's marker: the point, from 1; 0 = none (a new sweep takes it off) */
    uint8_t  big;                        /* 1 = the points are in the freed area, under the generation `gen` */
    uint32_t t0;                         /* ms: not before this (arm), or force a trigger after it */
    float    v0[2];                      /* V/div before */
    float    fa;                         /* a zoomed sweep: its first frequency, Hz (one decade from it); 0 = Start .. Stop by their indexes */
    uint8_t  gsave;                      /* the generator before: its waveform, bit 7 = its output was on */
    uint8_t  gen;
    uint8_t  mkb, act;                   /* the second marker (with mk as "A": a pair); which the arrows move: MK_* */
    uint8_t  ri, rf;                     /* refining: the point being taken (cur stays n); RF_* */
    uint16_t spare;
    uint8_t  low[8];                     /* per point: CH2's sine under 2 codes */
    int16_t  g[BODE_MAX], p[BODE_MAX];   /* 0.1 dB, 0.1 degrees */
} bode_t;
_Static_assert(sizeof(bode_t) <= ANA_STATE_SIZE && offsetof(bode_t, valid) == offsetof(ana_t, valid) &&
               offsetof(bode_t, err) == offsetof(ana_t, err), "the Bode block is the analysis state");
/* Where the points are: in the state (BODE_MAX of them), or - a sweep begun with strips on - in the freed area, where
 * BODE_BIG fit. That area can be lost (strips off, another mode, a stock routine that used the framebuffer as scratch):
 * bode_cur then says 0 points, and the lines say so. */
static uint8_t *bode_area(const bode_t *b)
{
    uint8_t gen = 0, *a = b->big ? fa_claim(&gen) : 0;
    return a && gen == b->gen ? a + (FA_BYTES - BODE_AREA) : 0;
}
static int16_t *BG(const bode_t *b)
{
    uint8_t *a = bode_area(b);
    return a ? (int16_t *)a : (int16_t *)b->g;
}
static int16_t *BP(const bode_t *b)
{
    uint8_t *a = bode_area(b);
    return a ? (int16_t *)a + BODE_BIG : (int16_t *)b->p;
}
static uint16_t *BQ(const bode_t *b)                 /* (the area only) */
{
    uint8_t *a = bode_area(b);
    return a ? (uint16_t *)a + 2u * BODE_BIG : 0;
}
static unsigned pt_low(const bode_t *b, unsigned k)  /* CH2's sine was under 2 codes */
{
    const uint16_t *q = BQ(b);
    return q ? q[k] >> 15 : b->low[k >> 3] >> (k & 7u) & 1u;
}
static void pt_low_put(bode_t *b, unsigned k, unsigned low)
{
    uint16_t *q = BQ(b);
    if (q)
        q[k] = (uint16_t)((q[k] & POS_MAX) | (low ? 0x8000u : 0u));
    else if (low)
        b->low[k >> 3] |= (uint8_t)(1u << (k & 7u));
}
static unsigned bode_k(const bode_t *b)              /* the point a shot is for */
{
    return b->rf & RF_REF ? b->ri : b->cur;
}
static unsigned bode_cur(const bode_t *b)            /* the points there are */
{
    return b->big && !bode_area(b) ? 0u : b->cur;
}

static float bode_fidx(unsigned i)                   /* 10 Hz .. 20 MHz in 1-2-5 steps */
{
    static const uint8_t m[3] = {1, 2, 5};
    float f = (float)m[i % 3u] * 10.0f;
    for (unsigned k = 0; k < i / 3u; k++)
        f *= 10.0f;
    return f;
}

char *ana_bode_ftext(char *p, unsigned idx)          /* "100Hz", "2kHz", "20MHz" */
{
    static const char D[3] = {'1', '2', '5'};
    unsigned e = 1u + idx / 3u;                      /* the power of ten */
    *p++ = D[idx % 3u];
    for (unsigned k = 0; k < e % 3u; k++)
        *p++ = '0';
    return put_s(p, e >= 6 ? "MHz" : e >= 3 ? "kHz" : "Hz");
}

static float bode_freq(const bode_t *b, unsigned k)  /* point k: the first frequency x 10^(k / ppd), or x 10^(its place x the span) */
{
    float f = b->fa > 0.0f ? b->fa : bode_fidx(b->f0), f1 = bode_fidx(b->f1);
    float r = b->ppd == 5 ? 1.5848932f : b->ppd == 10 ? 1.2589254f : b->ppd == 20 ? 1.1220185f : 1.0471285f;
    const uint16_t *q = b->rf & RF_REF ? BQ(b) : 0;
    if (q) {                                         /* refined: 10^x by the whole decades, an eighth of one, and a series */
        static const float T8[8] = {1.0f, 1.3335214f, 1.7782794f, 2.3713737f, 3.1622777f, 4.2169650f, 5.6234133f, 7.4989421f};
        float x = (float)(q[k] & POS_MAX) / (float)(b->ppd * POS_STEP), y;      /* decades from the first frequency */
        unsigned d = (unsigned)x, e = (unsigned)((x - (float)d) * 8.0f);
        y = (x - (float)d - (float)e * 0.125f) * 2.3025851f;
        for (; d; d--)
            f *= 10.0f;
        return f * T8[e & 7u] * (1.0f + y * (1.0f + y * (0.5f + y * (0.16666667f + y * 0.041666667f))));
    }
    for (unsigned d = 0; d < k / b->ppd; d++)
        f *= 10.0f;
    for (unsigned d = 0; d < k % b->ppd; d++)
        f *= r;
    return b->fa > 0.0f ? f : k + 1u >= b->n || f > f1 ? f1 : f;
}
static float bode_fend(const bode_t *b)              /* the last frequency */
{
    return b->n ? bode_freq(b, b->n - 1u) : 0.0f;
}

static int vstep(int ch, int larger)                 /* one V/div step the wanted way; 1 = it changed */
{
    float v0 = vdiv(ch);
    int done = 0;
    for (int d = 1; d >= -1 && !done; d -= 2) {      /* (which sign is which: by what it does) */
        fw_ch_vdiv_step(ch, d, 1);
        float v1 = vdiv(ch);
        if (v1 != v0) {
            if ((v1 > v0) == (larger != 0))
                done = 1;
            else
                fw_ch_vdiv_step(ch, -d, 1);          /* the other way: back */
        }
    }
    fw_ch_vdiv_done(ch);
    fw_popup_clear();                                /* the value popup, or "Limit reached" of a step that was only a try */
    return done;
}

static void tb_goto(unsigned target)                 /* the time base to an index, by the stock steps */
{
    int d = 1, stuck = 0;
    for (int k = 0; k < 80 && FW_TB_IDX != target && stuck < 2; k++) {
        unsigned was = FW_TB_IDX;
        int want = target > was ? 1 : -1;
        fw_tb_step(want * d);
        unsigned now = FW_TB_IDX;
        if (now == was || (now > was) != (want > 0)) {   /* not allowed now, or the step's sign is the other one */
            stuck += now == was;
            d = -d;
        } else {
            stuck = 0;
        }
    }
    fw_popup_clear();
}

static __attribute__((noinline)) void bode_next(bode_t *b)   /* the frequency of point cur: DDS word, time base, settling time */
{
    float f = bode_freq(b, bode_k(b)), need = 0.5f / f, best = 0.0f;
    float v = f * 2251799.8f;                        /* x 2^48 / 125 MHz */
    uint32_t hi = (uint32_t)(v * (1.0f / 4294967296.0f)), lo = (uint32_t)(v - (float)hi * 4294967296.0f);
    unsigned target = FW_TB_IDX;
    fw_fpga_write(0x80, (int)(lo & 0xFFFFu));
    fw_fpga_write(0x81, (int)(lo >> 16));
    fw_fpga_write(0x82, (int)(hi & 0xFFFFu));
    for (unsigned i = 0; i < FW_TB_COUNT; i++) {     /* the fastest time base with 8 periods in its 16 divisions */
        float s = tb_seconds(FW_TB_TEXT(i));
        if (s >= need && (best == 0.0f || s < best)) {
            best = s;
            target = i;
        }
    }
    tb_goto(target);
    b->tries = 0;
    b->t0 = FW_MS + 30u + (uint32_t)(5000.0f / f);   /* five periods and 30 ms for the circuit */
}

int ana_bode_arm(void *st)
{
    bode_t *b = st;
    if (!b->on || (b->on & 0x80u) || b->tries == BODE_START || (int32_t)(FW_MS - b->t0) < 0)    /* (0x80: the last capture's point is not dealt with yet) */
        return 0;
    b->t0 = FW_MS + 400u + (uint32_t)(24000.0f * tb_seconds(FW_TB_TEXT(FW_TB_IDX)));   /* the record's time and half again */
    return 1;
}

int ana_bode_force(void *st)
{
    bode_t *b = st;
    if (!b->on || (int32_t)(FW_MS - b->t0) < 0)
        return 0;
    b->t0 = FW_MS + 1000u;
    return 1;
}

void ana_bode_end(void *st)
{
    bode_t *b = st;
    if (!b->on)
        return;
    b->on = 0;
    if (!(b->gsave & 0x80u))
        fw_gen_out("OFF");                           /* the output first: off again if it was off */
    if ((b->gsave & 7u) != 0) {
        FW_GEN_WAVE = b->gsave & 7u;
        FW_GEN_TABLE_OK = 0;                         /* (its table again) */
    }
    fw_gen_program();                                /* the generator's own waveform and frequency again */
    for (int k = 0; k < 2; k++)
        for (int i = 0; i < 12 && vdiv(k) != b->v0[k]; i++)
            if (!vstep(k, b->v0[k] > vdiv(k)))
                break;
    tb_goto(b->tb0);
}

int ana_bode_begin(void *st, unsigned f0, unsigned f1, int opt)
{
    static const uint8_t PPD[4] = {5, 10, 20, 50};
    static const uint16_t L3[3] = {0, 301, 699};     /* log10 of 1, 2, 5, x 1000 (as bode_lm, below) */
    bode_t *b = st;
    float zoom = b->valid && !b->on && b->tries == BODE_ZOOM ? b->v0[0] : 0.0f;  /* (ana_bode_zoom has asked for a sweep from there, */
    unsigned zspan = b->t0;                          /* over so many thousandths of a decade) */
    uint8_t gen = 0;
    unsigned max = fa_claim(&gen) ? BODE_BIG : BODE_MAX, pi = opt >= 0 ? (unsigned)opt & 3u : 1u;
    for (unsigned k = 0; k < ANA_STATE_SIZE / 4; k++)
        ((uint32_t *)st)[k] = 0;
    b->valid = 1;
    b->big = max == BODE_BIG;
    b->gen = gen;
    b->err = !fw_has_generator() ? E_NOGEN : !FW_CH_ON(0) || !FW_CH_ON(1) ? E_CHOFF
           : f0 >= f1 || f1 >= BODE_FREQS ? E_SPAN : E_OK;
    if (b->err)
        return 0;
    unsigned span = (f1 / 3u - f0 / 3u) * 1000u + L3[f1 % 3u] - L3[f0 % 3u];     /* decades x 1000 */
    if (zoom > 0.0f) {                               /* a decade around the marker, or A .. B, at the most points a decade */
        b->fa = zoom;
        span = zspan;
        pi = 3;
    }
    while (pi && (span * PPD[pi] + 500u) / 1000u + 1u > max)
        pi--;                                        /* fewer a decade, to fit */
    b->ppd = PPD[pi];
    b->n = (uint8_t)((span * b->ppd + 500u) / 1000u + 1u);
    b->f0 = (uint8_t)f0;
    b->f1 = (uint8_t)f1;
    b->tb0 = FW_TB_IDX;
    b->v0[0] = vdiv(0);
    b->v0[1] = vdiv(1);
    b->on = 1;
    b->rf = (uint8_t)(opt >= 0 ? (opt & 4 ? RF_WANT : 0u) | (opt & 8 ? RF_IN2 : 0u) : 0u);     /* Refine: Auto; Input: CH2 */
    b->gsave = (uint8_t)((FW_GEN_WAVE & 7u) | (FW_GEN_ON == 1 ? 0x80u : 0u));
    b->tries = BODE_START;                           /* (the generator and the first frequency: ana_bode_tune, next) */
    return 1;
}

static __attribute__((noinline)) void bode_gen_on(void)      /* a sine with its output on */
{
    if (FW_GEN_WAVE != 0) {                          /* the waveform byte, and its table uploaded by the program */
        FW_GEN_WAVE = 0;
        FW_GEN_TABLE_OK = 0;
    }
    fw_gen_clamp();                                  /* (an amplitude outside its limits: inside them) */
    FW_GEN_ON = 1;                                   /* (before the program: it then writes the real offset) */
    fw_gen_program();
    fw_gen_out("ON");
}

/* What ana_bode_begin and ana_bode_step leave to do with the instrument: the generator's start, and the frequency and
 * time base of the point that is next. A call of its own, made by decode_ui.c straight from the top of its main-loop
 * hook, and flat (one stock routine after the other, none under a frame of the sweep's own): each of them needs
 * hundreds of bytes of the 1024 the stack has. */
void ana_bode_tune(void *st)
{
    bode_t *b = st;
    unsigned start = b->tries == BODE_START;
    if (!b->on)
        return;
    if (start)
        bode_gen_on();
    bode_next(b);                                    /* (sets tries to 0) */
    if (start)
        b->t0 += 200u;                               /* the output has just come on */
}

/* ---- Refine (2026-12-13): more points where the curve bends -----------------------------------------------------------
 * After the sweep, with Refine = Auto and the points in the freed area: every point gets a place of its own (ref_begin:
 * the fraction of the span, as the even grid has it), and then, pass after pass over the sweep, a point is put in the
 * middle (in log f) of every pair of neighbours whose gain differs by more than 3 dB or whose phase by more than 20
 * degrees, and on both sides of a point that stands 1 dB over or under both its neighbours (a peak, a notch) -
 * until no pair asks for one, the pairs are a 200th of a decade apart, the store is full (BODE_BIG) or five passes
 * are made. The new point is taken like any other (run_bode fits it, ana_bode_step counts it). */
static __attribute__((noinline)) int ref_begin(bode_t *b)    /* 1 = the points have their places now */
{
    uint16_t *q = BQ(b);
    if (b->n < 3 || !q)                              /* the even grid's places, exact (seen on the scope: places worked out from */
        return 0;                                    /* the logarithm of the frequencies made a grid point read 6.313 kHz for 6.310) */
    for (unsigned k = 0; k < b->n; k++)
        q[k] = (uint16_t)((q[k] & 0x8000u) | k * POS_STEP);
    b->rf |= RF_REF;
    b->ri = 0;
    return 1;
}

static int ref_ask(const int16_t *g, const int16_t *p, unsigned i, unsigned n)   /* the pair i, i + 1 wants a point between */
{
    int dp = p[i + 1] - p[i];
    if (g[i] <= BP_NOOUT || g[i + 1] <= BP_NOOUT)
        return 0;
    dp = dp > 1800 ? dp - 3600 : dp < -1800 ? dp + 3600 : dp;
    if (g[i + 1] - g[i] > 30 || g[i] - g[i + 1] > 30 || dp > 200 || dp < -200)
        return 1;
    for (unsigned k = i; k <= i + 1u; k++)           /* a peak or a notch at one of the two */
        if (k && k + 1u < n && g[k - 1] > BP_NOOUT && g[k + 1] > BP_NOOUT &&
            ((g[k] - g[k - 1] > 10 && g[k] - g[k + 1] > 10) || (g[k - 1] - g[k] > 10 && g[k + 1] - g[k] > 10)))
            return 1;
    return 0;
}

static __attribute__((noinline)) int ref_next(bode_t *b)     /* 1 = a point was put in at ri: take it */
{
    int16_t *g = BG(b), *p = BP(b);
    uint16_t *q = BQ(b);
    unsigned gap = b->ppd * POS_STEP / 200u;         /* a 200th of a decade */
    if (!q)
        return 0;
    for (;;) {
        for (unsigned i = b->ri; i + 1u < b->n && b->n < BODE_BIG; i++) {
            unsigned a = q[i] & POS_MAX, z = q[i + 1] & POS_MAX;
            if (z - a <= gap || !ref_ask(g, p, i, b->n))
                continue;
            for (unsigned k = b->n; k > i + 1u; k--) {       /* room at i + 1 */
                g[k] = g[k - 1];
                p[k] = p[k - 1];
                q[k] = q[k - 1];
            }
            g[i + 1] = BP_NONE;
            p[i + 1] = 0;
            q[i + 1] = (uint16_t)((a + z) / 2u);
            b->n++;
            b->cur = b->n;
            b->ri = (uint8_t)(i + 1u);
            b->rf |= RF_NEW;
            return 1;
        }
        if (!(b->rf & RF_NEW) || (b->rf >> 4 & 7u) >= 4u || b->n >= BODE_BIG)
            return 0;
        b->rf = (uint8_t)((b->rf & ~RF_NEW) + RF_PASS);      /* once more over all of it */
        b->ri = 0;
    }
}

/* A point in two halves (2026-12-13: measured in the emulator, the stock routines for the time base, the V/div and the
 * generator need some 400 bytes of stack themselves, and under ana_run's chain that came to 1020 of the 1024 there are).
 * run_bode, under the hunt's chain, only fits the capture and leaves what it found: the point's numbers in their place
 * and flags in `on`. ana_bode_step, called by decode_ui.c from the top of its main-loop hook, then does everything
 * that calls a stock routine: another V/div and the shot again, or the point counted and the next frequency set. */
#define BO_ON    0x01u
#define BO_CLIP0 0x02u                   /* a channel reaches the ADC's range: a larger V/div */
#define BO_CLIP1 0x04u
#define BO_SMALL0 0x08u                  /* under two divisions: a smaller V/div */
#define BO_SMALL1 0x10u
#define BO_NOIN  0x20u                   /* CH1's sine under 2 codes */
#define BO_LOW   0x40u                   /* CH2's */
#define BO_FIT   0x80u                   /* a capture was fitted: ana_bode_step has work */
static __attribute__((noinline)) int run_bode(bode_t *b, uint32_t n, uint32_t rate)
{
    gres_t r;
    if (!b->on || (b->on & BO_FIT))                  /* a run on a stopped capture: the last sweep stays */
        return 0;
    if (b->big && !bode_area(b)) {                   /* the points' memory is gone (strips were switched off): the sweep ends */
        b->err = E_LOST;
        return 1;
    }
    b->rate = rate ? rate : 1;
    unsigned k = bode_k(b), f = BO_ON | BO_FIT;
    int in = b->rf & RF_IN2 ? 1 : 0;                 /* the input's channel; the other one is the output */
    int ok = gain_fit((float)b->rate / bode_freq(b, k), n, &r, in);
    BG(b)[k] = (int16_t)(!ok ? BP_NONE : r.db <= -99.0f ? BP_NOOUT : (int)(r.db * 10.0f + (r.db < 0.0f ? -0.5f : 0.5f)));
    BP(b)[k] = (int16_t)(ok ? (int)(r.ph * 10.0f + (r.ph < 0.0f ? -0.5f : 0.5f)) : 0);
    if (ok) {
        f |= (r.clip[0] ? BO_CLIP0 : r.span[0] < 50 ? BO_SMALL0 : 0u) | (r.clip[1] ? BO_CLIP1 : r.span[1] < 50 ? BO_SMALL1 : 0u);
        f |= (r.amp[in] < 2.0f ? BO_NOIN : 0u) | (r.amp[in ^ 1] < 2.0f ? BO_LOW : 0u);
    }
    b->on = (uint8_t)f;
    return 0;
}

int ana_bode_step(void *st)                          /* 1 = the sweep has ended (its last point, or nothing on CH1); 2 = call ana_bode_tune */
{
    bode_t *b = st;
    unsigned f = b->on, k = bode_k(b);
    int again = 0;
    if (!(f & BO_FIT))
        return 0;
    b->on = BO_ON;
    if (b->tries < 5) {                              /* V/div that fit: under the ADC's range, over two divisions */
        again |= f & BO_CLIP0 ? vstep(0, 1) : f & BO_SMALL0 ? vstep(0, 0) : 0;
        again |= f & BO_CLIP1 ? vstep(1, 1) : f & BO_SMALL1 ? vstep(1, 0) : 0;
    }
    if (again) {
        b->tries++;
        b->t0 = FW_MS + 30u;
        return 0;
    }
    if (f & BO_NOIN) {                               /* nothing to compare with (and no finer V/div to try) */
        b->err = b->rf & RF_IN2 ? E_NOIN2 : E_NOIN;
        return 1;                                    /* (the caller ends it: ana_bode_end, with the scope running) */
    }
    pt_low_put(b, k, f & BO_LOW);
    b->runs++;
    if (b->rf & RF_REF) {                            /* refining: on from behind the point that was put in */
        b->ri = (uint8_t)(k + 1u);
    } else if (++b->cur < b->n) {
        return 2;
    } else if (!(b->rf & RF_WANT) || !ref_begin(b)) {
        return 1;
    }
    if (ref_next(b))
        return 2;
    if (!(b->rf & (RF_NEW | 7u * RF_PASS)))          /* nothing asked for a point: the even grid as it was */
        b->rf &= (uint8_t)~RF_REF;
    return 1;
}

static char *bode_point(char *p, const bode_t *b, unsigned k)   /* "1.592kHz -3.0dB -45.0deg" */
{
    p = put_eng(p, bode_freq(b, k), "Hz ");
    if (BG(b)[k] == BP_NONE)
        return put_s(p, "--");
    if (BG(b)[k] == BP_NOOUT)
        return put_s(p, "no output");
    p = put_fix1(p, (float)BG(b)[k] * 0.1f, "dB ");
    p = put_fix1(p, (float)BP(b)[k] * 0.1f, "deg");
    return put_s(p, pt_low(b, k) ? " low" : "");
}

static int bode_line(const bode_t *b, unsigned line, char *o)
{
    char *p = o;
    unsigned pk = 0, have = 0, cur = bode_cur(b), lows;
    if (b->cur && !cur) {                            /* (the freed area was lost after the sweep) */
        if (line)
            return 0;
        *put_s(p, "The sweep's points are gone: Run again") = 0;
        return 1;
    }
    if (line < 2)                                    /* (not for each of the points' lines: the list asks for every one) */
        for (unsigned k = 0; k < cur; k++)           /* the highest gain */
            if (BG(b)[k] > BP_NOOUT && (!have || BG(b)[k] > BG(b)[pk])) {
                pk = k;
                have = 1;
            }
    switch (line) {
    case 0:
        p = put_u(put_s(p, "Bode "), cur);
        p = put_u(put_s(p, "/"), b->n);
        if (b->on) {                                 /* the point just taken */
            if (b->rf & RF_REF)
                p = put_s(p, " refining");
            else if (cur)
                p = bode_point(put_s(p, " "), b, cur - 1u);
            break;
        }
        if (cur < b->n) {
            p = put_s(p, " stopped");
            break;
        }
        /* Not one point with a sine on the output's channel: the numbers are that channel's noise against the input.
         * Say what to look at (a user, 2026-12-13: Gen Out on CH1 alone gave "-70" and a random phase). */
        for (lows = 0; lows < cur && pt_low(b, lows); lows++)
            ;
        if (lows == cur) {
            p = put_s(put_s(p, "  no signal on CH"), b->rf & RF_IN2 ? "1 (the output)" : "2 (the output)");
            break;
        }
        if (!have)
            break;
        char *p0 = p;
        for (unsigned k = pk; k + 1u < cur; k++) {       /* 3 dB under the highest, after it (else before it) */
            int tgt = BG(b)[pk] - 30, ga = BG(b)[k], gb = BG(b)[k + 1];
            if (ga <= BP_NOOUT || gb == BP_NONE || ga < tgt || gb >= tgt)
                continue;
            if (gb == BP_NOOUT)
                gb = -990;
            float fr = (float)(ga - tgt) / (float)(ga - gb);
            float y = fr * db10(bode_freq(b, k + 1u) / bode_freq(b, k)) * 0.23025851f;   /* ln of the frequency ratio, x fr */
            float m = 1.0f + y * (1.0f + y * (0.5f + y * (0.16666667f + y * 0.041666667f)));
            p = put_eng(put_s(p, "  -3dB "), bode_freq(b, k) * m, "Hz ");
            p = put_fix1(p, ((float)BP(b)[k] + fr * (float)(BP(b)[k + 1] - BP(b)[k])) * 0.1f, "deg");
            break;
        }
        if (p == p0) {                               /* no corner: the gain from its lowest to its highest */
            int lo = BG(b)[pk];
            for (unsigned k = 0; k < cur; k++)
                if (BG(b)[k] > BP_NOOUT && BG(b)[k] < lo)
                    lo = BG(b)[k];
            p = put_fix1(put_s(p, "  "), (float)lo * 0.1f, "..");
            p = put_fix1(p, (float)BG(b)[pk] * 0.1f, "dB");
        }
        break;
    case 1:
        if (!have)
            return 0;
        p = put_fix1(put_s(p, "highest "), (float)BG(b)[pk] * 0.1f, "dB at ");
        p = put_eng(p, bode_freq(b, pk), "Hz");
        break;
    case 2:
        if (!b->n)
            return 0;
        p = put_s(pl_hz(p, bode_freq(b, 0)), "Hz..");
        p = put_u(put_s(pl_hz(p, bode_fend(b)), "Hz  "), b->ppd);
        p = put_s(put_s(p, " a decade"), b->rf & RF_REF ? ", refined" : "");
        break;
    default:
        if (line - 3u >= cur)
            return 0;
        *p++ = '#';
        p = bode_point(put_s(put_u(p, line - 2u), " "), b, line - 3u);
    }
    *p = 0;
    return 1;
}

/* ---- Bode: the plot screen (2026-12-12; analysis/bode_design.md "screens of their own") -----------------------------------
 * Drawn by us over the scope screen (decode_ui.c plot_draw has filled it and draws the soft keys): the frame, a line a
 * division (10 dB, 45 degrees) and a line a decade, the scales left (dB, gain's colour) and right (degrees, phase's),
 * the two curves point to point, the marker and the line under the plot. Everything through menu_fill and the stock
 * text routine, the same calls in every strip (strips.c). Vertical lines cost two colour runs a row each (the display
 * chip takes about 8192 a frame): a line a decade only. */
#define PX0 30
#define PY0 24
#define PW  262
#define PH  144                          /* 8 divisions of 18 rows */
#define PC_GAIN  5                       /* CH1's colour */
#define PC_PHASE 6                       /* CH2's */
#define PC_GRID  12
#define PC_FRAME 8
#define PC_MARK  9

static void pl_text(uint8_t *fb, int x, int y, const char *s, int col, int right)
{
    if (right)
        x -= (int)fw_text_width(s, 0);
    fw_draw_text(x, y, s, 0, col, 0, fb);
}

static void pl_num(uint8_t *fb, int x, int y, int v, int col, int right)     /* a whole number, as a scale's label */
{
    char t[8], *p = t;
    if (v < 0)
        *p++ = '-';
    *put_u(p, (unsigned)(v < 0 ? -v : v)) = 0;
    pl_text(fb, x, y, t, col, right);
}

/* The dB at the top of the gain scale: 10, or the next ten over the highest gain of the sweep (seen on the scope
 * 2026-12-13: a 10X setting on a plain wire reads +20 dB, and the curve lay on the frame). */
static int pl_top(const bode_t *b)
{
    const int16_t *g = BG(b);                                    /* (once: where the points are is asked from the strips each time) */
    int mx = 0;
    for (unsigned k = 0, n = bode_cur(b); k < n; k++)
        if (g[k] > mx)
            mx = g[k];
    return mx >= 100 ? (mx / 100 + 1) * 10 : 10;       /* (a division of room over it) */
}

static int pl_x(const bode_t *b, unsigned k)
{
    const uint16_t *q = b->rf & RF_REF ? BQ(b) : 0;
    if (q)                                           /* refined: by its place */
        return PX0 + (int)((q[k] & POS_MAX) * (unsigned)PW / (q[b->n - 1u] & POS_MAX));
    return PX0 + (b->n > 1 ? (int)(k * PW / (b->n - 1u)) : 0);
}

/* a curve, point to point. (2026-12-13: the scale's top and the points' place are worked out once here, not for every
 * point: with 201 points that was 40,000 searches a curve, and a frame took seconds on the scope.) */
static __attribute__((noinline)) void pl_curve(uint8_t *fb, const bode_t *b, int ph, int top)
{
    const int16_t *g = BG(b), *v = ph ? BP(b) : g;
    int px = 0, py = 0, have = 0;
    for (unsigned k = 0, n = bode_cur(b); k < n; k++) {
        if (g[k] == BP_NONE || (ph && g[k] == BP_NOOUT))         /* (no output: no phase to draw either) */
            continue;
        int val = !ph && v[k] == BP_NOOUT ? -990 : v[k];
        int x = pl_x(b, k), y = ph ? PY0 + PH / 2 - val * PH / 3600 : PY0 + (top * 10 - val) * PH / 800, last = py;
        y = y < PY0 ? PY0 : y > PY0 + PH ? PY0 + PH : y;
        for (int xx = have && x > px ? px + 1 : x; xx <= x; xx++) {      /* a column's span reaches the column before it; points */
            int yy = have && x > px ? py + (y - py) * (xx - px) / (x - px) : y, a = yy < last ? yy : last, z = yy < last ? last : yy;   /* in one column: one span */
            if (!have)
                a = z = yy;
            menu_fill(fb, xx, a, 1, z - a + 2, ph ? PC_PHASE : PC_GAIN);     /* (two pixels: a level curve on a grid line still shows) */
            last = yy;
        }
        px = x;
        py = y;
        have = 1;
    }
}

/* The generator's amplitude, for the Bode list: its text ("500mVpp", "1.00Vpp"), and a step to the next of
 * 20 mV .. 5 V in 1-2-5 steps (the stock routine keeps it inside what the load and the offset allow). */
char *ana_gen_ampl_text(char *p)
{
    int mv = FW_GEN_AMPL;
    if (mv < 0)
        mv = 0;
    if (mv < 1000)
        return put_s(put_u(p, (unsigned)mv), "mVpp");
    p = put_u(p, (unsigned)mv / 1000u);
    *p++ = '.';
    *p++ = (char)('0' + (unsigned)mv / 100u % 10u);
    *p++ = (char)('0' + (unsigned)mv / 10u % 10u);
    return put_s(p, "Vpp");
}

void ana_gen_ampl_step(int dir)
{
    static const uint16_t A[8] = {20, 50, 100, 200, 500, 1000, 2000, 5000};
    int mv = FW_GEN_AMPL, k;
    if (dir > 0) {
        for (k = 0; k < 7 && A[k] <= mv; k++)
            ;
    } else {
        for (k = 7; k > 0 && A[k] >= mv; k--)
            ;
    }
    FW_GEN_AMPL = A[k];
    fw_gen_clamp();
    fw_gen_program();
}

/* ---- FFT: the plot screen (2026-12-13) -----------------------------------------------------------------------------------
 * The spectrum of the last run (run_fft keeps FP_COLS columns of it in the state), 0 Hz .. half the sample rate along
 * the bottom, 0 dB at the top and 5, 10 or 20 dB a division (opt bits 2, 3), the five peaks numbered, a marker on a
 * column and the line under the plot. opt: bits 0, 1 the window, 2, 3 the scale, 4, 5 the average (run_fft). */
static char *pl_hz(char *p, float f)                 /* three digits: "0", "500", "31.2k", "125k", "1.25M" */
{
    const char *u = "";
    if (f >= 999500.0f) {
        f *= 1e-6f;
        u = "M";
    } else if (f >= 999.5f) {
        f *= 1e-3f;
        u = "k";
    }
    unsigned v = (unsigned)(f * 100.0f + 0.5f), w = v / 100u;
    p = put_u(p, w);
    if (w < 100u && *u && v % 100u) {
        *p++ = '.';
        *p++ = (char)('0' + v / 10u % 10u);
        if (w < 10u)
            *p++ = (char)('0' + v % 10u);
    }
    return put_s(p, u);
}

/* The FFT of every capture, on its screen: a spectrum needs no trigger point, so a shot that does not come by itself
 * is forced. arm = 1: a shot was armed (the record's time and half again, as the Bode sweep); else 1 = force one now. */
int ana_fft_wait(void *st, int arm)
{
    ana_t *a = st;
    if (arm) {
        a->t0 = FW_MS + 400u + (uint32_t)(24000.0f * tb_seconds(FW_TB_TEXT(FW_TB_IDX)));
        return 0;
    }
    if ((int32_t)(FW_MS - a->t0) < 0)
        return 0;
    a->t0 = FW_MS + 1000u;
    return 1;
}

unsigned ana_fft_marker(void *st, int op)            /* as ana_bode_marker: 0 read, 1 on (the highest column) / off, 2 right, 3 left */
{
    ana_t *a = st;
    unsigned m = a->spec[FP_COLS], best = 0;
    if (!a->valid || a->err || !a->runs)
        return 0;
    if (m > FP_COLS)
        m = 0;
    if (op == 1) {
        for (unsigned k = 1; k < FP_COLS; k++)
            if (a->spec[k] < a->spec[best])
                best = k;
        m = m ? 0u : best + 1u;
    } else if (op >= 2 && m) {
        m = (m - 1u + (op == 2 ? 1u : FP_COLS - 1u)) % FP_COLS + 1u;
    }
    a->spec[FP_COLS] = (uint8_t)m;
    return m;
}

static void pl_grid(uint8_t *fb, int top, int step, int phase);
static __attribute__((noinline)) void pl_fft_axis(uint8_t *fb, float half)
{
    for (int i = 0; i <= 4; i++) {                   /* four parts of the span: three lines inside, five labels */
        char t[12];
        int x = PX0 + i * PW / 4;
        if (i && i < 4)
            menu_fill(fb, x, PY0 + 1, 1, PH - 1, PC_GRID);
        if (half > 0.0f) {
            *pl_hz(t, half * (float)i * 0.25f) = 0;
            pl_text(fb, x - (i == 4 ? (int)fw_text_width(t, 0) - 6 : i ? (int)fw_text_width(t, 0) / 2 : 0), PY0 + PH + 2, t, PC_FRAME, 0);
        }
    }
}

static __attribute__((noinline)) void pl_fft_curve(uint8_t *fb, const ana_t *a, int div, float half)
{
    int py = 0, n = 0, floor;
    for (unsigned k = 0; k < FP_COLS; k++) {         /* the spectrum, two pixels thick, each column joined to the one before */
        int y = PY0 + (int)a->spec[k] * (PH / 8) / (2 * div), x = PX0 + (int)k * 2, lo, hi;
        if (y > PY0 + PH - 1)
            y = PY0 + PH - 1;
        lo = k && py < y ? py : y;
        hi = k && py > y ? py : y;
        menu_fill(fb, x, lo, 2, hi - lo + 2, PC_GAIN);
        py = y;
        n += a->spec[k];
    }
    floor = -n / (2 * (int)FP_COLS);                 /* the columns' mean, dB: about the noise floor */
    for (unsigned k = 0; k < 5; k++)                 /* the numbers of the peaks that stand 15 dB out of it, over each */
        if (a->pkf[k] > 0.0f && a->pkf[k] <= half && a->pkdb[k] > (float)(floor + 15)) {
            char t[2] = {(char)('1' + k), 0};
            int x = PX0 + (int)(a->pkf[k] / half * (float)PW), y = PY0 + (int)(-a->pkdb[k] * (float)(PH / 8) / (float)div) - 14;
            pl_text(fb, x + 3 > PX0 + PW - 8 ? PX0 + PW - 8 : x + 3, y < PY0 ? PY0 : y > PY0 + PH - 14 ? PY0 + PH - 14 : y, t, PC_MARK, 0);
        }
}

static __attribute__((noinline)) void pl_fft_text(uint8_t *fb, const ana_t *a, float half)
{
    char t[PKT_LINE], *p = t;
    unsigned mk = a->spec[FP_COLS];
    if (a->valid && a->err) {
        if (!ana_line(a, M_FFT, 0, 0, 0, t))
            return;
    } else if (!(half > 0.0f)) {
        return;
    } else if (mk && mk <= FP_COLS) {
        menu_fill(fb, PX0 + (int)(mk - 1u) * 2, PY0 + 1, 1, PH - 1, PC_MARK);
        p = put_s(pl_hz(put_s(p, "M "), half * ((float)mk - 0.5f) / (float)FP_COLS), "Hz ");
        *put_fix1(p, -0.5f * (float)a->spec[mk - 1u], "dB") = 0;
    } else {
        p = put_eng(put_s(p, "peak "), a->peak_f, "Hz ");
        p = put_fix1(p, a->peak_db, "dB");
        if (a->thd >= 0.0f)
            p = put_fix1(put_s(p, "  THD "), a->thd, "%");
        *p = 0;
    }
    pl_text(fb, PX0, PY0 + PH + 16, t, 1, 0);
}

void ana_plot_fft(uint8_t *fb, const void *st, int opt)
{
    static const uint8_t DIV[4] = {10, 5, 20, 10};   /* dB a division, by the Scale row */
    const ana_t *a = st;
    int div = DIV[opt >> 2 & 3], have = a->valid && !a->err && a->runs;
    float half = have ? (float)a->rate * 0.5f : 0.0f;
    pl_grid(fb, 0, div, 0);
    pl_fft_axis(fb, half);
    if (have)
        pl_fft_curve(fb, a, div, half);
    pl_fft_text(fb, a, half);
}

unsigned ana_bode_points(const void *st)             /* the points a marker can stand on */
{
    const bode_t *b = st;
    return b->valid && !b->err && b->ppd ? bode_cur(b) : 0u;
}

/* The markers. The Marker key steps: none, M (at the middle of what was swept), the pair with A active (A where M was,
 * B a tenth of the sweep to its right), the pair with B active, none. op: 0 read (which is active, MK_*), 1 the key,
 * 2 right, 3 left (the active one, round the ends). */
unsigned ana_bode_marker(void *st, int op)
{
    bode_t *b = st;
    unsigned n = ana_bode_points(st), act = b->act;
    if (!n || b->mk > n || b->mkb > n || act > MK_B || (act && !b->mk) || (act >= MK_A && !b->mkb))
        act = MK_OFF;
    if (op == 1 && n) {
        act = (act + 1u) % 4u;
        if (act == MK_M)
            b->mk = (uint8_t)((n + 1u) / 2u);
        else if (act == MK_A)
            b->mkb = (uint8_t)(b->mk + n / 10u < n ? b->mk + n / 10u + (n < 10u) : n);
    } else if (op >= 2 && act) {
        uint8_t *m = act == MK_B ? &b->mkb : &b->mk;
        *m = (uint8_t)((*m - 1u + (op == 2 ? 1u : n - 1u)) % n + 1u);
    }
    if (n || op)
        b->act = (uint8_t)act;
    if (!act && (n || op))
        b->mk = b->mkb = 0;
    return act;
}

/* Zoom: the next sweep is one decade around the marker M (from its frequency / sqrt 10), or from A to B when the pair
 * is set, 50 points a decade (fewer if they do not fit); 0 = no marker to zoom to, the pair on one point, or a sweep
 * is running. ana_bode_zoomed: the sweep that is shown is such a one (the next plain Run is Start .. Stop again). */
int ana_bode_zoom(void *st)
{
    bode_t *b = st;
    unsigned act = ana_bode_marker(st, 0);
    if (b->on || !act)
        return 0;
    float f = bode_freq(b, b->mk - 1u), span = 10.0f;            /* decades x 10 */
    if (act == MK_M) {
        f *= 0.31622777f;
        f = f < 10.0f ? 10.0f : f > 2.0e6f ? 2.0e6f : f;
    } else {
        float g = bode_freq(b, b->mkb - 1u);
        if (b->mk == b->mkb)
            return 0;
        if (g < f) {
            float x = f;
            f = g;
            g = x;
        }
        span = db10(g / f);
    }
    b->v0[0] = f;                                                /* (in fields only a running sweep uses: what is shown stays as it is) */
    b->t0 = (uint32_t)(span * 100.0f + 0.5f);                    /* thousandths of a decade, for ana_bode_begin */
    b->tries = BODE_ZOOM;
    return 1;
}

int ana_bode_zoomed(const void *st)
{
    const bode_t *b = st;
    return b->valid && !b->err && b->ppd && b->fa > 0.0f && b->tries != BODE_ZOOM;
}

/* (2026-12-13) The plot in flat steps, each a function of its own with a small frame: the frames of a draw routine lie
 * under the stock text routine's own, and one big routine with a line buffer came to 884 of the stack's 1024 bytes. */
static __attribute__((noinline)) void pl_grid(uint8_t *fb, int top, int step, int phase)     /* the lines and labels of the divisions */
{
    for (int j = 0; j <= 8; j++) {
        int y = PY0 + j * (PH / 8);
        menu_fill(fb, PX0, y, PW + 1, 1, j == 0 || j == 8 ? PC_FRAME : PC_GRID);
        pl_num(fb, PX0 - 3, y - 7, top - step * j, PC_GAIN, 1);
        if (phase)
            pl_num(fb, PX0 + PW + 3, y - 7, 180 - 45 * j, PC_PHASE, 0);
    }
    menu_fill(fb, PX0, PY0, 1, PH + 1, PC_FRAME);
    menu_fill(fb, PX0 + PW, PY0, 1, PH + 1, PC_FRAME);
}

static __attribute__((noinline)) int pl_flabel(uint8_t *fb, float f, int x, int align)    /* a frequency under the plot; its width */
{
    char t[12];
    *put_s(pl_hz(t, f), "Hz") = 0;
    int w = (int)fw_text_width(t, 0);
    if (x >= 0)
        pl_text(fb, align < 0 ? x : align ? x - w : x - w / 2, PY0 + PH + 2, t, PC_FRAME, 0);
    return w;
}

static __attribute__((noinline)) void pl_bode_axis(uint8_t *fb, float fa, float fz)
{
    float span = db10(fz / fa);                                  /* decades x 10 */
    int left = PX0 - 8 + pl_flabel(fb, fa, PX0 - 8, -1) + 6;     /* the two ends, then what fits between them */
    int right = PX0 + PW + 14 - pl_flabel(fb, fz, PX0 + PW + 14, 1);
    for (unsigned i = 0; i < BODE_FREQS; i++) {                  /* a line at each 1, 2, 5 over two decades or less, else a decade */
        float f = bode_fidx(i);
        if (f <= fa * 1.001f || f >= fz * 0.999f || (span > 20.0f && i % 3u))
            continue;
        int x = PX0 + (int)(db10(f / fa) / span * (float)PW), w = pl_flabel(fb, f, -1, 0);
        menu_fill(fb, x, PY0 + 1, 1, PH - 1, PC_GRID);
        if (x - w / 2 >= left && x + w / 2 + 6 <= right) {
            pl_flabel(fb, f, x, 0);
            left = x + w / 2 + 6;
        }
    }
}

static __attribute__((noinline)) void pl_bode_text(uint8_t *fb, const bode_t *b)      /* the markers, and the line under the plot */
{
    char t[PKT_LINE], *p = t;
    unsigned act = b->act, n = bode_cur(b), mk = act == MK_B ? b->mkb : b->mk;
    if (b->valid && b->err) {                                    /* why there is no sweep */
        if (!ana_line(b, M_BODE, 0, 0, 0, t))
            return;
    } else if (act && act <= MK_B && mk && mk <= n && (act == MK_M || (b->mk <= n && b->mkb && b->mkb <= n))) {
        menu_fill(fb, pl_x(b, b->mk - 1u), PY0 + 1, 1, PH - 1, PC_MARK);     /* a line a marker, the pair with its letters */
        if (act != MK_M) {
            menu_fill(fb, pl_x(b, b->mkb - 1u), PY0 + 1, 1, PH - 1, PC_MARK);
            pl_text(fb, pl_x(b, b->mk - 1u) + 2, PY0 + 1, "A", PC_MARK, 0);
            pl_text(fb, pl_x(b, b->mkb - 1u) + 2, PY0 + 1, "B", PC_MARK, 0);
        }
        *p++ = act == MK_M ? 'M' : act == MK_A ? 'A' : 'B';      /* the active one's point, and what the arrows up and down do */
        p = bode_point(put_s(p, " "), b, mk - 1u);
        if (!b->on)
            p = put_s(put_s(p, act == MK_M ? "  Up:zoom" : "  Up:A..B"), b->fa > 0.0f ? " Dn:all" : "");
        *p = 0;
    } else if (!b->n || !bode_line(b, 0, t)) {
        return;
    }
    pl_text(fb, PX0, PY0 + PH + 16, t, 1, 0);
}

void ana_plot_bode(uint8_t *fb, const void *st, unsigned f0, unsigned f1)
{
    const bode_t *b = st;
    int swept = b->valid && !b->err && b->n && b->ppd;
    if (f1 <= f0 || f1 >= BODE_FREQS) {                          /* (a Stop under the Start: an axis all the same) */
        f0 = f0 < BODE_FREQS - 1u ? f0 : BODE_FREQS - 2u;
        f1 = f0 + 1u;
    }
    int top = swept ? pl_top(b) : 10;
    pl_grid(fb, top, 10, 1);
    pl_bode_axis(fb, swept ? bode_freq(b, 0) : bode_fidx(f0), swept ? bode_fend(b) : bode_fidx(f1));   /* the axis: of the sweep that is shown */
    if (swept) {
        pl_curve(fb, b, 1, top);
        pl_curve(fb, b, 0, top);
    }
    pl_bode_text(fb, b);
    if (b->on && b->n) {                                         /* a sweep runs: how far it is, as a bar over the soft keys (step 71) */
        int done = PW * (int)bode_cur(b) / b->n;
        menu_fill(fb, PX0, PY0 + PH + 33, PW, 4, 10);
        menu_fill(fb, PX0, PY0 + PH + 33, done, 4, PC_GAIN);
    }
}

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
    if (mode == M_BODE)                              /* (its own block; err stays what the sweep found) */
        return run_bode(st, n, rate);
    if (mode == M_FFT && a->rate != (rate ? rate : 1))
        a->runs = 0;                                 /* (another rate: the average starts again) */
    a->rate = rate ? rate : 1;
    a->err = E_OK;
    a->valid = 1;
    switch (mode) {
    case M_MEAS: return run_meas(a, ch, n);
    case M_MATH: return run_math(a, opt, ch, n);
    case M_FFT:  return run_fft(a, (opt & 3) | (opt & 0x30), ch, n);      /* the window; the plot's Average rides along */
    case M_MASK: return run_mask(a, ch, n);
    case M_PULSE: return run_pulse(a, opt, ch, n);
    }
    return 0;
}

/* Is there a line `line`? For the result list, which counts the lines and looks for its rows on every draw: Bode's
 * (254 at most) are told without writing one (seen on the scope 2026-12-13: with 201 points the list wrote some ten
 * thousand lines a frame, the scope stood still for seconds and the strips' memory with the points was given up);
 * the other modes have eight at most and write theirs into `scratch`. */
int ana_has(const void *st, int mode, int opt, int ch, unsigned line, char *scratch)
{
    if (mode == M_BODE) {
        const bode_t *b = st;
        unsigned cur = bode_cur(b);
        if (!b->valid || b->err || (b->cur && !cur))
            return b->valid && line == 0;
        return line < 3u ? line == 0 || (cur && b->n) : line - 3u < cur;
    }
    return line < 8u && ana_line(st, mode, opt, ch, line, scratch);
}

int ana_line(const void *st, int mode, int opt, int ch, unsigned line, char *out)
{
    static const char *const err[] = {"", "No signal (flat)", "File in use: stop logging first",
                                      "No mask yet: Learn on a good capture", "No limits yet: Learn on a good capture",
                                      "V/div or position changed: Learn again", "No whole pulse in this capture",
                                      "This model has no generator", "CH1 and CH2 must be on", "Stop must be above Start",
                                      "No signal on CH1: connect Gen Out to CH1", "The sweep's points are gone: Run again",
                                      "No signal on CH2: connect Gen Out to CH2", "", "", ""};
    const ana_t *a = st;
    char *p = out;
    if (mode == M_FFT)
        opt &= 3;                                    /* (the window; the other bits are the plot screen's) */
    if (!a->valid)
        return 0;
    if (a->err) {
        if (line)
            return 0;
        *put_s(p, err[a->err & 15]) = 0;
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
    case M_BODE:
        return bode_line(st, line, out);
    default:
        return 0;
    }
    *p = 0;
    return 1;
}

const char *ana_name(int mode)
{
    static const char *const n[] = {"Meas", "Math", "FFT", "Mask", "Pulse", "Bode"};      /* (below: Bode has four options) */
    return mode >= M_MEAS && mode < M_END ? n[mode - M_MEAS] : "?";
}

int ana_opts(int mode)
{
    return mode == M_MATH || mode == M_MASK || mode == M_PULSE || mode == M_BODE ? 4 : mode == M_FFT ? 3 : 1;
}

const char *ana_opt(int mode, int opt)
{
    static const char *const math[] = {"1-2", "1+2", "Avg", "Env"}, *const fft[] = {"Hann", "Rect", "Blackman"},
                             *const tol[] = {"Tol 2", "Tol 4", "Tol 8", "Tol 16"},
                             *const pulse[] = {"Any", "Short", "Long", "Runt"}, *const bode[] = {"5", "10", "20", "50"};
    switch (mode) {
    case M_MATH: return math[opt & 3];
    case M_FFT:  return fft[(opt & 3) < 3 ? opt & 3 : 0];
    case M_MASK: return tol[opt & 3];
    case M_PULSE: return pulse[opt & 3];
    case M_BODE: return bode[opt & 3];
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
