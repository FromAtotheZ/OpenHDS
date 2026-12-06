/* The multimeter's sensors (analysis/meter_sensors_design.md; plan analysis/meter_sensors_plan.md). Host test:
 * fw/test/test_ui.c section 40.
 *
 * Thermocouples. The meter measures the thermocouple's EMF less that of its cold junction, the meter's sockets:
 * E(t) - E(t_cj). So t = E^-1(measured + E(t_cj)). E is NIST's ITS-90 reference function of the type, as a table
 * of points with straight lines between them (fw/tc_tables.h, made by tools/tc_tables.py: within 0.1 C of the
 * reference). Integers only: the products below stay under 2^31 (a rise between two points is at most about
 * 4.1 mV, a block 50 C). */
#include <stdint.h>
#include "fw_api.h"
#include "ram2.h"
#include "sensor.h"
#include "tc_tables.h"

const uint16_t SEN_TC_TOP[TC_TYPES] = {1200, 1200, 400, 1000, 1200};

/* The EMF in uV at mc m C: 1, or 0 outside the table */
static int tc_uv(const struct tc_table *t, int32_t mc, int32_t *uv)
{
    int32_t e = t->e0, x = t->lo * 1000;
    const uint16_t *d = t->d;
    for (unsigned b = 0; b < t->blocks; b++) {
        int32_t span = (int32_t)t->s[b] * 1000;
        for (unsigned k = TC_BLOCK / t->s[b]; k; k--, d++) {
            if (mc >= x && mc <= x + span) {
                *uv = e + ((int32_t)*d * (mc - x) + span / 2) / span;
                return 1;
            }
            e += *d;
            x += span;
        }
    }
    return 0;
}

int sen_tc_temp(unsigned type, int32_t uv, int cj_c, int32_t *mc)
{
    const struct tc_table *t;
    const uint16_t *d;
    int32_t e, x, cj;
    if (type >= TC_TYPES)
        return 0;
    t = &TC_TAB[type];
    if (!tc_uv(t, cj_c * 1000, &cj))
        return 0;
    uv += cj;
    e = t->e0;
    x = t->lo * 1000;
    d = t->d;
    for (unsigned b = 0; b < t->blocks; b++) {
        int32_t span = (int32_t)t->s[b] * 1000;
        for (unsigned k = TC_BLOCK / t->s[b]; k; k--, d++) {
            if (uv >= e && uv <= e + *d) {
                *mc = x + ((uv - e) * span + *d / 2) / *d;
                return 1;
            }
            e += *d;
            x += span;
        }
    }
    return 0;
}

int32_t sen_temp_out(int32_t mc, unsigned tunit)
{
    int32_t v;
    if (tunit == TU_K)
        return mc + 273150;
    if (tunit != TU_F)
        return mc;
    v = mc * 9;
    return (v >= 0 ? v + 2 : v - 2) / 5 + 32000;  /* (C division truncates towards 0: halves go away from it) */
}

/* ---- the settings ----------------------------------------------------------------------------------------
 * In RAM2: zero after every start (no setting: sen_ready makes it the defaults on the first use), read from the
 * file 1:/METER.TXT by decode_ui.c's main loop, written there after a change. An exception to RAM2's rule
 * (link.ld): what is read from a file, as the own themes. Every byte of a setting is defined (the texts are filled
 * with NULs to their end): two settings are equal when their bytes are. */
RAM2 struct sen_set sen;
RAM2 uint8_t sen_gen, sen_dirty, sen_loaded, sen_file;
RAM2 uint32_t sen_dirty_ms;

void *memset(void *d, int c, unsigned n);         /* decode_ui.c */

/* The keys of the file (sensor.h SK_*): what kind of value each has, and where it is */
enum { V_KIND, V_ALARM, V_TC, V_UNIT, V_RTD, V_REF, V_SCOPE, V_CJ, V_VOLT, V_MVA, V_MA, V_NUM, V_SU };   /* (the first seven: a word of SEN_W) */
static const char *const SEN_KEY[SK_KEYS] = {"sensor", "tc", "cj", "unit", "mva", "rtd", "ref", "ma0", "ma100", "m", "b", "sunit", "alarm", "hi", "lo", "scope",
                                             "hv", "hvdc", "hvac"};
static const uint8_t SEN_V[SK_KEYS] = {V_KIND, V_TC, V_CJ, V_UNIT, V_MVA, V_RTD, V_REF, V_MA, V_MA, V_NUM, V_NUM, V_SU, V_ALARM, V_NUM, V_NUM, V_SCOPE,
                                       V_SCOPE, V_VOLT, V_VOLT};    /* (hv: off / on, the words of scope) */
#define SEN_AT(f) ((uint8_t)__builtin_offsetof(struct sen_set, f))
static const uint8_t SEN_AT[SK_KEYS] = {SEN_AT(kind), SEN_AT(tc), SEN_AT(cj), SEN_AT(tunit), SEN_AT(uva), SEN_AT(rtd), SEN_AT(ref), SEN_AT(ma0),
                                        SEN_AT(ma100), SEN_AT(m), SEN_AT(b), SEN_AT(su), SEN_AT(alarm), SEN_AT(hi), SEN_AT(lo), SEN_AT(scope),
                                        SEN_AT(hv), SEN_AT(hvdc), SEN_AT(hvac)};
/* The words of the seven word values, as the file and `:DEC? S` write them (either case is read) */
static const char *const SEN_W[29] = {"off", "tc", "clamp", "scale", "rtd", "db", "loop", "off", "above", "below", "outside", "K", "J", "T", "E", "N",
                                      "C", "F", "K", "100", "1000", "600", "50", "75", "8", "4", "v", "off", "on"};
static const uint8_t SEN_W0[7] = {0, 7, 11, 16, 19, 21, 27}, SEN_WN[7] = {SEN_KINDS, AL_MODES, TC_TYPES, 3, 2, 6, 2};

#ifndef SEN_HV_AT_START
#define SEN_HV_AT_START SEN_HV_DEF                /* (the host tests of the other features start with it off: fw/test/test_ui.c) */
#endif

void sen_defaults(struct sen_set *s)              /* (Off, K, C, the alarm off and an empty unit are 0) */
{
    memset(s, 0, sizeof *s);
    s->hv = SEN_HV_AT_START;
    s->hvdc = SEN_HVDC_DEF;
    s->hvac = SEN_HVAC_DEF;
    s->cj = SEN_CJ_DEF;
    s->uva = SEN_UVA_DEF;
    s->ma0 = 4000;
    s->ma100 = 20000;
    s->m[0] = '1';
    s->b[0] = s->hi[0] = s->lo[0] = '0';
}

void sen_ready(void)
{
    if (!sen.uva || sen.kind >= SEN_KINDS || sen.tc >= TC_TYPES || sen.cj > SEN_CJ_MAX || sen.tunit > TU_K || sen.uva < SEN_UVA_MIN ||
        sen.uva > SEN_UVA_MAX || sen.alarm >= AL_MODES || sen.rtd > 1 || sen.ref > 5 || sen.ma0 > SEN_MA_MAX || sen.ma100 > SEN_MA_MAX || sen.m[SEN_NUM_MAX] || sen.b[SEN_NUM_MAX] || sen.su[4] || sen.hi[SEN_NUM_MAX] ||
        sen.lo[SEN_NUM_MAX] || sen.scope > 1)
        sen_defaults(&sen);
}

void sen_changed(int how)
{
    sen_dirty = (uint8_t)(how == 2 || sen_dirty == 2 ? 2 : 1);
    sen_dirty_ms = FW_MS;
    sen_loaded = 1;                               /* (a file read still to come would undo the change) */
}

static int sen_lower(int c)
{
    return c >= 'A' && c <= 'Z' ? c + 32 : c;
}

static int sen_eq(const char *s, unsigned n, const char *lit)     /* s[0..n) is lit, either case */
{
    unsigned i = 0;
    for (; i < n && lit[i]; i++)
        if (sen_lower((uint8_t)s[i]) != sen_lower((uint8_t)lit[i]))
            return 0;
    return i == n && !lit[i];
}

/* A decimal [-]digits[.digits]: 1 to 9 digits before the point, 0 to dmax after it, the sign only if neg: 1 if it is
 * one, *x = its value x 10^dmax (all ones when that has more than 9 digits) */
static int sen_fixed(const char *v, unsigned n, unsigned dmax, int neg, uint32_t *x)
{
    unsigned i = neg && n && v[0] == '-', d = 0, f = 0, dot = 0;
    uint32_t a = 0;
    for (; i < n; i++) {
        if (v[i] == '.' && !dot && d) {
            dot = 1;
            continue;
        }
        if (v[i] < '0' || v[i] > '9')
            return 0;
        a = a * 10u + (uint32_t)(v[i] - '0');
        if (dot)
            f++;
        else
            d++;
    }
    for (i = f; i < dmax; i++)
        a *= 10u;
    *x = d + dmax > 9 ? ~0u : a;
    return d && d <= 9 && f <= dmax && (!dot || f);
}

/* key k's value v[0..n) into s: 1 if it is good (and set) */
static int sen_set_key(struct sen_set *s, unsigned k, const char *v, unsigned n)
{
    uint8_t *f = (uint8_t *)s + SEN_AT[k];
    unsigned t = SEN_V[k], i;
    uint32_t x;
    if (t == V_NUM || t == V_SU) {                /* a text: m, b, a limit (6 decimals: micro-units); the scale's unit */
        if (t == V_SU && n == 1 && v[0] == '-')
            n = 0;                                /* ("-", as the words write an empty unit, is none) */
        for (i = 0; i < n; i++)
            if (t == V_SU && (v[i] <= ' ' || v[i] > '~' || v[i] == '#' || v[i] == '='))
                return 0;
        if (t == V_SU ? n > 4 : n > SEN_NUM_MAX || !sen_fixed(v, n, 6, 1, &x))
            return 0;
        for (i = 0; i <= (t == V_SU ? 4u : SEN_NUM_MAX); i++)
            f[i] = (uint8_t)(i < n ? v[i] : 0);
        return 1;
    }
    if (t == V_MVA || t == V_MA) {                /* mV per A; a 4-20 mA point in mA: 3 decimals at most */
        if (!sen_fixed(v, n, 3, 0, &x) || (t == V_MVA ? x < SEN_UVA_MIN || x > SEN_UVA_MAX : x > SEN_MA_MAX))
            return 0;
        *(uint32_t *)(void *)f = x;
        return 1;
    }
    if (t == V_VOLT) {                            /* a threshold of the high-voltage warning: whole volts */
        if (!sen_fixed(v, n, 0, 0, &x) || x < SEN_HV_MIN || x > SEN_HV_MAX)
            return 0;
        *(uint16_t *)(void *)f = (uint16_t)x;
        return 1;
    }
    if (t == V_CJ) {
        if (!sen_fixed(v, n, 0, 0, &x) || x > SEN_CJ_MAX)
            return 0;
    } else {
        for (x = 0; x < SEN_WN[t] && !sen_eq(v, n, SEN_W[SEN_W0[t] + x]); x++)
            ;
        if (x == SEN_WN[t])
            return 0;
    }
    *f = (uint8_t)x;
    return 1;
}

static char *sen_put(char *p, const char *s)
{
    while (*s)
        *p++ = *s++;
    *p = 0;
    return p;
}

static char *sen_put_uint(char *p, uint32_t v)
{
    char t[10];
    unsigned n = 0;
    do
        t[n++] = (char)('0' + v % 10u);
    while (v /= 10u);
    while (n)
        *p++ = t[--n];
    *p = 0;
    return p;
}

static char *sen_put_mva(char *p, uint32_t uva, int trim)          /* "10.000", or trimmed "10" */
{
    uint32_t f = uva % 1000u;
    p = sen_put_uint(p, uva / 1000u);
    if (trim && !f)
        return p;
    *p++ = '.';
    for (uint32_t d = 100; d && (!trim || f); d /= 10u) {
        *p++ = (char)('0' + f / d % 10u);
        f %= d;
    }
    *p = 0;
    return p;
}

char *sen_factor_text(char *p, uint32_t uva)
{
    return sen_put_mva(p, uva, 1);
}

/* key k's name: in the file (how 0), the words of `:DEC? S` (1), a command (2) */
static const char *sen_name(unsigned k, int how)
{
    if (how && k == SK_TC)
        return "type";
    if (how == 1 && (k == SK_SENSOR || k == SK_UNIT))
        return k ? "tunit" : "kind";
    if (how == 2 && (k == SK_SUNIT || k == SK_RTD))
        return k == SK_RTD ? "pt" : "su";
    return SEN_KEY[k];
}

/* The settings as text: the file (words 0: "key=value" lines) or the words of `:DEC? S` (words 1: blanks between
 * them, an empty unit "-") */
static char *sen_list(const struct sen_set *s, char *p, int words)
{
    for (unsigned k = 0; k < SK_KEYS; k++) {
        const uint8_t *f = (const uint8_t *)s + SEN_AT[k];
        unsigned t = SEN_V[k];
        if (k)
            p = sen_put(p, words ? " " : "\r\n");
        p = sen_put(p, sen_name(k, words));
        *p++ = '=';
        if (t == V_MVA || t == V_MA)
            p = sen_put_mva(p, *(const uint32_t *)(const void *)f, 0);
        else if (t == V_CJ)
            p = sen_put_uint(p, *f);
        else if (t == V_VOLT)
            p = sen_put_uint(p, *(const uint16_t *)(const void *)f);
        else if (t >= V_NUM)
            p = sen_put(p, words && !*f ? "-" : (const char *)f);
        else
            p = sen_put(p, SEN_W[SEN_W0[t] + (*f < SEN_WN[t] ? *f : 0)]);
    }
    return p;
}

unsigned sen_text(const struct sen_set *s, char *out, unsigned size)
{
    char *p;
    if (size < 300)                               /* (the longest file is about 210 bytes) */
        return 0;
    p = sen_list(s, sen_put(out, "# OpenHDS meter settings\r\n"), 0);
    p = sen_put(p, "\r\n");
    return (unsigned)(p - out);
}

int sen_parse(const char *t, unsigned n, struct sen_set *s)
{
    unsigned i = 0, keys = 0;
    int ok = 1;
    sen_defaults(s);
    if (n >= 3 && (uint8_t)t[0] == 0xEF && (uint8_t)t[1] == 0xBB && (uint8_t)t[2] == 0xBF)
        i = 3;                                    /* (a UTF-8 byte order mark, as older Notepad writes one) */
    while (i < n) {
        unsigned k0, k1, v0, v1;
        while (i < n && (t[i] == ' ' || t[i] == '\t'))
            i++;
        k0 = i;
        while (i < n && t[i] != '=' && t[i] != ' ' && t[i] != '\t' && t[i] != '\r' && t[i] != '\n')
            i++;
        k1 = i;
        while (i < n && (t[i] == ' ' || t[i] == '\t'))
            i++;
        if (i < n && t[i] == '=' && k1 > k0 && t[k0] != '#') {
            for (i++; i < n && (t[i] == ' ' || t[i] == '\t'); i++)
                ;
            v0 = i;
            while (i < n && t[i] != '\r' && t[i] != '\n')
                i++;
            for (v1 = i; v1 > v0 && (t[v1 - 1] == ' ' || t[v1 - 1] == '\t'); v1--)
                ;
            for (unsigned k = 0; k < SK_KEYS; k++)
                if (sen_eq(t + k0, k1 - k0, SEN_KEY[k])) {
                    keys++;
                    if (!sen_set_key(s, k, t + v0, v1 - v0))
                        ok = 0;
                }
        }
        while (i < n && t[i] != '\n')             /* (the rest of the line: a comment, or what is no setting) */
            i++;
        i++;
    }
    return ok && (keys || !n);                    /* (a file with text but not one setting in it - UTF-16, another file - is bad) */
}

static int sen_bytes(const void *a, const void *b, unsigned n)   /* the first n bytes are the same */
{
    const uint8_t *x = a, *y = b;
    for (unsigned i = 0; i < n; i++)
        if (x[i] != y[i])
            return 0;
    return 1;
}

int sen_equal(const struct sen_set *a, const struct sen_set *b)
{
    return sen_bytes(a, b, sizeof *a);
}

int sen_set(const struct sen_set *s, int how)
{
    if (sen_equal(s, &sen)) {
        if (how == 2)
            sen_loaded = 1;                       /* (a command that changes nothing is taken: the file is moot) */
        return 0;
    }
    sen_gen += !sen_bytes(s, &sen, SEN_AT(alarm));    /* (the alarm, its limits and the scope switch come last: no new quantity) */
    sen = *s;
    if (how)
        sen_changed(how);
    return 1;
}

/* OFF | TC | CLAMP | SCALE | TYPE <K|J|T|E|N> | CJ <0..50> | UNIT <C|F|K> | MVA <0.1 .. 10000, 3 decimals at most> |
 * M <num> | B <num> | SU <unit, - for none> | ALARM <OFF|ABOVE|BELOW|OUTSIDE> | HI <num> | LO <num> | SCOPE <OFF|ON>, either case,
 * blanks between the word and its value; nothing after it */
int sen_command(const char *w)
{
    struct sen_set s;
    unsigned n = 0, k;
    sen_ready();
    s = sen;
    while (w[n] && w[n] != ' ')
        n++;
    for (k = 0; k < SEN_KINDS && !sen_eq(w, n, SEN_W[k]); k++)
        ;
    if (k < SEN_KINDS) {
        if (w[n])
            return 0;
        s.kind = (uint8_t)k;
    } else {
        for (k = 1; k < SK_KEYS && !sen_eq(w, n, sen_name(k, 2)); k++)
            ;
        if (k == SK_KEYS || w[n] != ' ')
            return 0;
        for (w += n; *w == ' '; w++)
            ;
        for (n = 0; w[n]; n++)
            ;
        if (!n || !sen_set_key(&s, k, w, n))
            return 0;
    }
    sen_set(&s, 2);
    return 1;
}

char *sen_words(char *p)
{
    sen_ready();
    return sen_list(&sen, p, 1);
}

/* ---- Scale and the alarm: floating point (sensor.c is built with the FPU, as analyze.c) ---------------------------
 * int64 -> float by its two 32-bit halves, float -> integer through int32 only: no routine of the compiler's library. */
float sen_num(const char *t)
{
    float x = 0.0f, d = 0.0f;                     /* d: 0 before the point, then 10^decimals */
    int neg = *t == '-';
    for (t += neg; *t; t++) {
        if (*t == '.') {
            d = 1.0f;
            continue;
        }
        x = x * 10.0f + (float)(*t - '0');
        d *= 10.0f;
    }
    if (d > 0.0f)
        x /= d;
    return neg ? -x : x;
}

static __attribute__((noinline)) float sen_f(int64_t v, int e)  /* v x 10^e */
{
    uint64_t a = v < 0 ? 0 - (uint64_t)v : (uint64_t)v;     /* (the magnitude: a small negative v's low word is a large number) */
    float x = (float)(uint32_t)(a >> 32) * 4294967296.0f + (float)(uint32_t)a;
    if (v < 0)
        x = -x;
    for (; e < 0; e++)
        x *= 0.1f;
    for (; e > 0; e--)
        x *= 10.0f;
    return x;
}

/* y (m x the input + b) in micro-units with dec decimals: four significant digits, no decimal finer than |m1| x 10^res
 * (the input's last digit, scaled); 0 = 10^9 and more, or no number */
static int sen_digits(float y, float m1, int res, int64_t *micro, uint8_t *dec)
{
    float a = y < 0.0f ? -y : y, p = 1.0f;
    unsigned k = 0, c = 0;
    int64_t m;
    if (!(a < 1e9f))                              /* (and not a number at all) */
        return 0;
    m1 = (m1 < 0.0f ? -m1 : m1) * sen_f(1, res) * 1.01f;   /* the input's last digit, scaled: no decimal finer than it */
    for (; c < 6 && p > m1; c++)
        p *= 0.1f;
    for (; k < c && a < 1000.0f; k++) {           /* four significant digits: k decimals */
        a *= 10.0f;
        y *= 10.0f;
    }
    m = (int32_t)(y + (y < 0.0f ? -0.5f : 0.5f));
    for (unsigned i = k; i < 6; i++)
        m *= 10;
    *micro = m;
    *dec = (uint8_t)k;
    return 1;
}

int sen_scaled(int64_t v, int e, int res, int64_t *micro, uint8_t *dec)
{
    float m1 = sen_num(sen.m);
    return sen_digits(m1 * sen_f(v, e) + sen_num(sen.b), m1, res, micro, dec);
}

int sen_loop(int64_t na, int res, int64_t *micro, uint8_t *dec)
{
    float m1, m = sen_num(sen.m);
    if (sen.ma100 == sen.ma0)
        return 0;
    m1 = 100.0f / ((float)((int32_t)sen.ma100 - (int32_t)sen.ma0) * 1e-6f);     /* % per A */
    return sen_digits((sen_f(na, -9) - (float)sen.ma0 * 1e-6f) * m1 * m + sen_num(sen.b), m1 * m, res, micro, dec);
}

int sen_rtd_temp(unsigned type, int64_t mohm, int32_t *mc)
{
    const float A = 3.9083e-3f, B = -5.775e-7f, C = -4.183e-12f;
    float r = sen_f(mohm, -3) / (type ? 1000.0f : 100.0f), t = (r - 1.0f) / A;   /* R / R0; the straight line as the start */
    if (!(r > 0.1850f && r < 3.9050f))            /* (outside -200 .. 850 C: beyond it the equation may have no root, and */
        return 0;                                 /* Newton would stop anywhere) */
    for (int i = 0; i < 6; i++) {                 /* Newton: R / R0 = 1 + A t + B t^2 + C (t - 100) t^3 (C below 0 C only) */
        float c = t < 0.0f ? C : 0.0f;
        float f = 1.0f + t * (A + t * (B + c * (t - 100.0f) * t)) - r;
        float d = A + t * (2.0f * B + c * (4.0f * t - 300.0f) * t);
        t -= f / d;
    }
    if (!(t >= -200.0005f && t <= 850.0005f))
        return 0;
    *mc = (int32_t)(t * 1000.0f + (t < 0.0f ? -0.5f : 0.5f));
    return 1;
}

static float sen_log10(float x)                   /* x > 0, a normal float: ln of the mantissa by the atanh series */
{
    union { float f; uint32_t u; } v = {x};
    int e = (int)(v.u >> 23) - 127;
    float z, z2;
    v.u = (v.u & 0x007FFFFFu) | 0x3F800000u;      /* the mantissa, 1 .. 2 */
    if (v.f > 1.41421356f) {
        v.f *= 0.5f;
        e++;
    }
    z = (v.f - 1.0f) / (v.f + 1.0f);
    z2 = z * z;
    return (2.0f * z * (1.0f + z2 * (1.0f / 3.0f + z2 * (0.2f + z2 * (1.0f / 7.0f + z2 * (1.0f / 9.0f))))) + (float)e * 0.69314718f) * 0.43429448f;
}

int sen_db(int64_t nv, unsigned ref, int32_t *mdb)
{
    static const float OFF[5] = {2.2184875f, 13.0103f, 11.2493874f, 20.9691001f, 23.9794001f};   /* -10 log10(R x 1 mW) */
    float db;
    if (nv <= 0)
        return 0;
    db = 20.0f * sen_log10(sen_f(nv, -9)) + (ref < 5 ? OFF[ref] : 0.0f);
    *mdb = (int32_t)(db * 1000.0f + (db < 0.0f ? -0.5f : 0.5f));
    return 1;
}

static int sen_limit_on(int hi)                   /* the limit applies: hi for Above / Outside, lo for Below / Outside */
{
    return sen.alarm < AL_MODES && (sen.alarm == AL_OUTSIDE || sen.alarm == (hi ? AL_ABOVE : AL_BELOW));
}

static int64_t sen_micro(const char *t)           /* a number's text (sen_fixed's form) in micro-units, exactly */
{
    int64_t m = 0;
    int neg = *t == '-', d = -1;
    for (t += neg; *t; t++) {
        if (*t == '.') {
            d = 0;
            continue;
        }
        m = m * 10 + (*t - '0');
        d += d >= 0;
    }
    for (d = d < 0 ? 0 : d; d < 6; d++)
        m *= 10;
    return neg ? -m : m;
}

int sen_alarm(int64_t v, int e)
{
    int64_t h = sen_micro(sen.hi), l = sen_micro(sen.lo);    /* (|limit| < 10^15 micro: x 1000 stays in 63 bits) */
    for (e += 6; e > 0; e--)                      /* (saturated: a reading of garbage must not overflow; huge stays huge) */
        v = v > INT64_MAX / 10 ? INT64_MAX : v < INT64_MIN / 10 ? INT64_MIN : v * 10;
    for (; e < 0; e++) {
        h *= 10;
        l *= 10;
    }
    return sen_limit_on(1) && v > h ? 1 : sen_limit_on(0) && v < l ? 2 : 0;
}

int sen_limit_trend(int hi, int e, unsigned unit, int32_t *t)
{
    float x = sen_num(hi ? sen.hi : sen.lo) / sen_f(unit, e);
    if (!sen_limit_on(hi) || !(x < 2e9f && x > -2e9f))
        return 0;
    *t = (int32_t)x;
    return 1;
}

static unsigned sen_len(const char *t)
{
    unsigned n = 0;
    while (t[n])
        n++;
    return n;
}

/* n / d and n % d (*rem) by shifts: the patch has no routine of the compiler's library for a 64-bit division */
static uint64_t sen_udiv(uint64_t n, uint32_t d, uint32_t *rem)
{
    uint64_t q = 0, r = 0;
    for (int i = 63; i >= 0; i--) {
        r = r << 1 | (n >> i & 1u);
        if (r >= d) {
            r -= d;
            q |= (uint64_t)1 << i;
        }
    }
    *rem = (uint32_t)r;
    return q;
}

/* micro-units as a decimal with no trailing zeros ("-2.5", "625"), at most max characters: decimals dropped to fit,
 * "OL" when the whole part does not */
static char *sen_put_micro(char *p, int64_t v, unsigned max)
{
    char w[24];
    uint32_t f, r;
    uint64_t i = sen_udiv(v < 0 ? 0 - (uint64_t)v : (uint64_t)v, 1000000u, &f);
    unsigned n = 0, dec = 6;
    do {
        i = sen_udiv(i, 10u, &r);
        w[n++] = (char)('0' + r);
    } while (i);
    while (dec && f % 10u == 0) {                  /* (trailing zeros) */
        f /= 10u;
        dec--;
    }
    if (n + (v < 0) > max)
        return sen_put(p, "OL");
    while (dec && n + (v < 0) + 1 + dec > max) {
        f /= 10u;
        dec--;
    }
    if (v < 0 && (n > 1 || w[0] != '0' || dec))
        *p++ = '-';
    while (n)
        *p++ = w[--n];
    if (dec) {
        *p++ = '.';
        for (unsigned k = dec; k--;) {
            p[k] = (char)('0' + f % 10u);
            f /= 10u;
        }
        p += dec;
    }
    *p = 0;
    return p;
}

char *sen_key_text(unsigned k, char *p)
{
    const uint8_t *f;
    sen_ready();
    if (k == SK_LOOP_LO || k == SK_LOOP_HI)       /* the range's ends: b, 100 m + b */
        return sen_put_micro(p, sen_micro(sen.b) + (k == SK_LOOP_HI ? 100 * sen_micro(sen.m) : 0), SEN_NUM_MAX);
    f = (const uint8_t *)&sen + SEN_AT[k < SK_KEYS ? k : SK_M];
    unsigned t = SEN_V[k < SK_KEYS ? k : SK_M];
    if (t == V_MVA || t == V_MA)
        return sen_put_mva(p, *(const uint32_t *)(const void *)f, 1);
    if (t == V_CJ)
        return sen_put_uint(p, *f);
    if (t == V_VOLT)
        return sen_put_uint(p, *(const uint16_t *)(const void *)f);
    return sen_put(p, t >= V_NUM ? (const char *)f : "");
}

int sen_key_set(unsigned k, const char *text)
{
    struct sen_set s;
    unsigned n = 0;
    uint32_t x;
    if (k >= SK_ALL)
        return 0;
    sen_ready();
    s = sen;
    while (text[n])
        n++;
    if (k == SK_LOOP_LO || k == SK_LOOP_HI) {     /* an end of the range: m = (high - low) / 100, b = low, to the micro-unit */
        int64_t lo, hi, d;
        char mt[24], bt[24];
        if (n > SEN_NUM_MAX || !sen_fixed(text, n, 6, 1, &x))
            return 0;
        lo = k == SK_LOOP_LO ? sen_micro(text) : sen_micro(sen.b);
        hi = k == SK_LOOP_HI ? sen_micro(text) : sen_micro(sen.b) + 100 * sen_micro(sen.m);
        d = hi - lo;
        d = d < 0 ? -(int64_t)sen_udiv((uint64_t)(50 - d), 100u, &x) : (int64_t)sen_udiv((uint64_t)(d + 50), 100u, &x);
        sen_put_micro(mt, d, SEN_NUM_MAX);
        sen_put_micro(bt, lo, SEN_NUM_MAX);
        if (mt[0] == 'O' || bt[0] == 'O' || !sen_set_key(&s, SK_M, mt, sen_len(mt)) || !sen_set_key(&s, SK_B, bt, sen_len(bt)))
            return 0;
        sen_set(&s, 1);
        return 1;
    }
    if (!sen_set_key(&s, k, text, n))
        return 0;
    sen_set(&s, 1);
    return 1;
}

int sen_set_limit(int hi, const char *text)
{
    struct sen_set s;
    unsigned n = 0;
    sen_ready();
    s = sen;
    while (text[n])
        n++;
    if (!sen_set_key(&s, hi ? SK_HI : SK_LO, text, n))
        return 0;
    sen_set(&s, 1);
    return 1;
}
