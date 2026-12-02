/* The multimeter screen with statistics (step 3 of the UI rework). Host test: fw/test/test_ui.c
 * section 28.
 *
 * What is on screen. With "Meter screen" = New (the System list; FW_SET_METER) the display task's
 * frame is painted over in multimeter mode, every frame and every pixel, before it is flushed:
 *   header    function, AUTO / MAN, the range, HOLD, and while "Log to file" is on a red square
 *             with the recording time; the stock USB and battery icons stay where they are
 *   reading   the stock firmware's own text in its own 40 x 70 digits (FW_DMM_DIGITS), leading
 *             zeros blanked; beside it the unit, DC / AC, REL, and one secondary value: the charge
 *             in the DC current functions, the type K temperature in DC mV (if switched on), else
 *             the REL reference
 *   numbers   MIN  AVG  MAX  n
 *   bar       0 .. full scale of the active range, with its scale
 *   trend     240 columns, each from the lowest to the highest reading of its interval; the range
 *             of the plot and its span stand beside it, never in it
 *   soft keys the four stock functions with the current choice marked
 * The stock renderer still runs first (FUN_0803DEA8 flags every region of its multimeter screen for
 * redraw on every pass, so its picture is complete in every frame and ours replaces it whole: no
 * mix, no flicker). The stock screen is left as it is while another menu than the multimeter's own
 * is current (the stock System menu), while a stock popup is up that has no banner here, in the
 * stock factory state, and while the scope is a USB drive.
 *
 * Where the numbers come from. The stock parser FUN_08019784 sets the word FW_DMM_FRAME each time
 * it takes a frame of the multimeter chip, and FUN_0801509C then formats the reading in the same
 * main-loop step. meter_tick, later in that step, takes the formatted text and its unit as one
 * sample and clears the word: one sample per frame, exactly what the screen shows ("OL", the
 * capacitance offset and the limits of FUN_08014460 included). A sample is an integer in a fixed
 * scale per quantity (nV, nA, mOhm, 0.1 pF), so readings of different ranges and unit prefixes
 * compare and add without rounding; 64 bits, no floating point, no library routine.
 *   - Only valid readings count. "OL" and anything that is no number stay out of MIN / AVG / MAX / n.
 *   - A range change does not start the numbers again; another function does, and so do V <-> mV,
 *     A <-> mA and REL on / off (the readings are no longer the same quantity). The first two
 *     readings after such a change are left out (relays, the chip settling).
 *   - Hold: the reading on screen is frozen and the statistics, the trend and the charge counter
 *     pause, as on a meter whose MIN / MAX recording pauses with HOLD (the stock firmware also
 *     sends HOLD to the chip, so the frames that arrive meanwhile are not new measurements).
 *   - Charge, DC current only: trapezoids between two valid readings that are at most 2 s apart.
 *     Overload, hold or a longer gap: nothing is added, nothing is made up.
 *   - "Reset statistics" in the list clears MIN / AVG / MAX / n, the trend and the charge.
 *
 * The session log. "Log to file" is decode_ui.c's switch and file handling, as before (1:/DMM.TXT,
 * appended, synced every 30 s, closed when the mode is left; never while the scope is a drive).
 * With the meter screen on, the file gets a head line and one row per interval (1 s, 10 s, 1 min):
 *   # DMM log, one row per 10 s
 *   t_s,function,n,min,max,avg,unit,flags
 *   10,DCV,31,12.301000,12.388000,12.344120,V,
 * t_s = seconds since the recording began; the values in V, A, Ohm or nF whatever the range was;
 * flags = OL and / or hold if the interval had any. With Meter screen = Stock the logger of before
 * runs unchanged (one line per second, decode_ui.c log_dmm).
 *
 * The keys. The stock multimeter handler FUN_08035B7C is not patched. It does nothing on the four
 * arrows and on Save, and Back there only re-opens the menu that is current, so these keys are
 * free; they are read from the key scan's own state, once per main-loop pass:
 *   an arrow   is down while the scan's latch holds it and the key matrix shows it (as key_real of
 *              scope_lists.c); paced by arrow_step, which nothing else uses in this mode
 *   Back, Save are delivered when they are let go: the latch goes from the key back to 0
 * and a key that came over USB (`:DECode KEY`) is handed over by decode_ui.c (meter_key). Any arrow
 * opens the METER list (fw/menu.c); up / down move, right / left change, Back or the stock Menu Time
 * without a key closes it. Save switches "Log to file" (not after the 3.5 s hold that is the stock
 * screenshot). While a stock confirmation waits (F2 for the current input) no key is ours.
 *
 * Memory. Everything is in the sector buffer of the USB drive (FW_MSC_BUF), which no stock code
 * touches while the scope is the command device: a block of about 2.1 KB at its low end, with a
 * head word and an end word that are checked on every use. If either is wrong (first use; the
 * scope has been a drive; a stack overflow from above) the block is set up again and the numbers
 * start from nothing. Its fields are put in range before they are used as an index. The three
 * options (log interval, trend span, thermocouple) are in the spare settings byte, so the stock
 * firmware remembers them with its own settings.
 *
 * The PC. `:DECode? M` (decode_ui.c) answers with the multimeter in one line: meter_reply gives its
 * words, and meter_count counts the readings of the chip for it, with either screen.
 */
#include <stddef.h>
#include <stdint.h>
#include "fw_api.h"
#include "menu.h"
#include "meter.h"
#include "scope_lists.h"
#include "strip.h"
#include "strips.h"

void *memset(void *d, int c, unsigned n);         /* decode_ui.c */

#define MM_MAGIC       0x4D455431u                /* bump when the block changes layout */
#define MM_GUARD       0x31544D45u
#define MM_COLS        240                        /* trend columns = pixels of the plot */
#define MM_SETTLE      2                          /* readings left out after a new function */
#define MM_GAP_MS      2000u                      /* charge: two readings further apart are not joined */
#define MM_SAVE_MAX_MS 3000u                      /* a Save press longer than this was the stock screenshot */
#define MM_AWAY_MS     1000u                      /* no meter_tick for this long: the multimeter was left meanwhile */
#define MM_KEY_SAVE    10

/* ---- the picture: 320 x 240, colour indices (themes change what 3..15 look like, fw/theme.c) --- */
#define MM_C_TEXT   1                             /* white */
#define MM_C_BG     2                             /* black */
#define MM_C_STOCK  3                             /* the stock header's background, around its icons */
#define MM_C_PANEL  4
#define MM_C_WARN   5
#define MM_C_ACCENT 6
#define MM_C_GOOD   7
#define MM_C_SOFT   8                             /* secondary text */
#define MM_C_ALERT  9
#define MM_C_TRACK  10
#define MM_C_LINE   11
#define MM_C_DIM    12                            /* captions, scale, what is not chosen */

#define MM_HDR_H    22                            /* header: rows 0..21, a line in row 22 */
#define MM_ICON_X0  280                           /* the stock USB and battery icons (drawn at x 282..315, y 8..19) */
#define MM_ICON_X1  317
#define MM_ICON_Y0  7
#define MM_ICON_Y1  20
#define MM_HDR_XR   276                           /* our header ends here */
#define MM_RD_X0    4                             /* the reading: its digits end at MM_RD_XR, cells of 70 rows from MM_RD_Y */
#define MM_RD_XR    268
#define MM_RD_Y     24
#define MM_UNIT_X   272                           /* the column beside it */
#define MM_UNIT_Y   26
#define MM_SIDE_Y   50                            /* its small lines: DC / AC and REL, then two more */
#define MM_ST_X0    4                             /* MIN AVG MAX n: four cells */
#define MM_ST_DX    79
#define MM_ST_YL    93
#define MM_ST_YV    104
#define MM_BAR_X    4
#define MM_BAR_W    312
#define MM_BAR_Y    124
#define MM_BAR_H    8
#define MM_SC_Y     132                           /* its scale */
#define MM_TR_X0    74                            /* the frame of the plot; MM_COLS columns inside */
#define MM_TR_X1    315
#define MM_TR_Y0    146
#define MM_TR_Y1    206
#define MM_KEY_Y    209                           /* soft keys: rows 209..239 */

_Static_assert(MM_TR_X1 - MM_TR_X0 - 1 == MM_COLS, "one trend column per pixel of the plot");

/* ---- the block ------------------------------------------------------------------------------- */

struct mm_col {
    int32_t lo, hi;                               /* lowest and highest reading of the interval; lo > hi: none */
};

struct mm_block {
    uint32_t magic;
    uint32_t n;                                   /* readings in MIN / AVG / MAX */
    int64_t  min, max, sum;
    int64_t  last;                                /* the last valid reading (the charge counter joins two) */
    int64_t  charge;                              /* DC current: nA x ms since the function was selected */
    int64_t  l_min, l_max, l_sum;                 /* the log row that is being collected */
    uint32_t n_sum;                               /* readings in sum: n, until sum had to be halved to stay in 64 bits */
    uint32_t last_ms;                             /* FW_MS of the last valid reading */
    uint32_t l_n;
    uint32_t l_t0;                                /* FW_MS at which the row's interval began */
    uint32_t rec_t0;                              /* FW_MS at which the recording began */
    uint32_t t_t0;                                /* FW_MS at which the newest trend column began */
    uint32_t key_ms;                              /* FW_MS of the last key of ours */
    uint32_t latch_ms;                            /* FW_MS at which the key scan's latch last changed */
    uint32_t tick_ms;                             /* FW_MS of the last meter_tick */
    uint8_t  t_head;                              /* the newest trend column */
    uint8_t  func, sub;                           /* what the numbers belong to: FW_DMM_FUNC, and V / mV, A / mA, REL */
    uint8_t  base, dec;                           /* the last valid reading's unit (MM_V ..), decimals */
    int8_t   pfx;                                 /* ... and prefix exponent: the numbers are printed like it */
    uint8_t  flags;                               /* MM_F_* */
    uint8_t  skip;                                /* readings still to be left out */
    uint8_t  l_flags;                             /* MM_L_*: what the row's interval saw */
    uint8_t  latch;                               /* the key scan's latch on the last pass */
    uint8_t  span, iv;                            /* the options the trend / the log's head line were made with */
    menu_state_t menu;                            /* the METER list */
    char     val[10];                             /* the reading on screen: the firmware's text, frozen while hold is on */
    char     unit[8];
    char     line[72];                            /* scratch: a line of the log */
    struct mm_col col[MM_COLS];
    uint32_t sig;                                 /* what the screen showed when it was last painted, as one number (mm_sig) */
    uint32_t sig_new;                             /* ... and what it is to show now, from meter_render to meter_draw */
    uint32_t frame_ms;                            /* FW_MS of the last display pass that was the meter screen's */
    uint32_t paint_ms;                            /* FW_MS of the last pass that painted and sent it */
    uint32_t icon_ms;                             /* FW_MS at which the stock USB and battery signs were last drawn */
    uint32_t guard;                               /* the end of what is used: the stock stack is above */
};

/* The buffer starts at 0x2000E8D4; the block 4 bytes in, where 64-bit fields are aligned. It ends
 * about 2.1 KB up: the 1.9 KB between it and the stock stack stay unused. */
#define MM (*(struct mm_block *)(void *)(FW_MSC_BUF + 4))
_Static_assert(sizeof(struct mm_block) + 4 <= 2560 && offsetof(struct mm_block, guard) + 8 >= sizeof(struct mm_block), "the meter block");

enum { MM_F_LASTOK = 1,                           /* MM.last is a reading the next one may be joined to */
       MM_F_OL = 2,                               /* the latest frame was an overload */
       MM_F_REC = 4,                              /* a recording is running (Log to file was seen on) */
       MM_F_HDR = 8,                              /* ... and its head line is in the file */
       MM_F_OPENER = 16,                          /* the arrow that opened the list is still down */
       MM_F_SHOWN = 32,                           /* the last frame that was sent is the meter screen (and the framebuffer holds it) */
       MM_F_FAST = 64,                            /* this display pass: the stock renderer was not run (meter_render) */
       MM_F_QUIET = 128 };                        /* ... and nothing has changed: no paint, no flush (meter_quiet takes it) */
enum { MM_L_OL = 1, MM_L_HOLD = 2 };

/* ---- options (bits 2..7 of the settings byte; 0 = the defaults) --------------------------------- */

static unsigned mm_opts(void)
{
    unsigned v = FW_SET_METER;
    return v == 1 ? 0 : v >> 2;
}

static void mm_set_opts(unsigned o)
{
    FW_SET_METER = (uint8_t)(o << 2);
}

static unsigned mm_iv(void)                       /* log interval: 0 = 1 s, 1 = 10 s, 2 = 1 min */
{
    unsigned i = mm_opts() & 3u;
    return i < 3 ? i : 0;
}

static unsigned mm_span(void)                     /* trend span: 0 = 4 min, 1 = 10 min (the default), 2 = 1 h, 3 = 8 h */
{
    return (mm_opts() >> 2 & 3u) ^ 1u;
}

static unsigned mm_tc(void)                       /* the thermocouple line */
{
    return mm_opts() >> 4 & 1u;
}

static const uint32_t MM_IV_MS[3] = {1000, 10000, 60000};
static const uint32_t MM_COL_MS[4] = {1000, 2500, 15000, 120000};     /* x 240 columns = the span */

int meter_on(void)
{
    return FW_MODE == 2 && FW_SET_METER != 1 && !FW_FACTORY_MENU && FW_USB_HID == 1;
}

/* ---- arithmetic: 64 bits by hand (no division routine of the compiler's library is linked) ------- */

static uint64_t mm_udiv(uint64_t n, uint32_t d)   /* n / d, d != 0 */
{
    uint64_t q = 0, r = 0;
    if (!(n >> 32))
        return (uint32_t)n / d;
    for (int i = 0; i < 64; i++) {
        r = r << 1 | n >> 63;
        n <<= 1;
        q <<= 1;
        if (r >= d) {
            r -= d;
            q |= 1;
        }
    }
    return q;
}

static int64_t mm_div(int64_t v, uint32_t d)      /* to the nearest, halves away from 0 */
{
    uint64_t a = v < 0 ? 0 - (uint64_t)v : (uint64_t)v;
    a = mm_udiv(a + d / 2, d);
    return v < 0 ? -(int64_t)a : (int64_t)a;
}

static uint32_t mm_p10(unsigned k)                /* 10^k, k <= 9 */
{
    uint32_t p = 1;
    while (k--)
        p *= 10u;
    return p;
}

static char *mm_cpy(char *p, const char *s)
{
    while (*s)
        *p++ = *s++;
    *p = 0;
    return p;
}

static char *mm_put_uint(char *p, uint32_t v)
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

/* m with its last `dec` digits behind the point: "-12.345". At most 22 characters. */
static char *mm_put_dec(char *p, int64_t m, unsigned dec)
{
    char t[20];
    unsigned n = 0;
    uint64_t a = m < 0 ? 0 - (uint64_t)m : (uint64_t)m;
    if (m < 0)
        *p++ = '-';
    do {
        uint64_t q = mm_udiv(a, 10);
        t[n++] = (char)('0' + (unsigned)(a - q * 10u));
        a = q;
    } while ((a || n <= dec) && n < sizeof t);
    while (n) {
        *p++ = t[--n];
        if (n == dec && dec)
            *p++ = '.';
    }
    *p = 0;
    return p;
}

/* ---- a reading: the firmware's text and unit -> one integer scale per quantity -------------------- */

enum { MM_V, MM_A, MM_OHM, MM_F };                /* base units */
static const int8_t MM_E[4] = {-9, -9, -3, -13};  /* the scale: nV, nA, mOhm, 0.1 pF */
enum { MM_NONE, MM_OL, MM_OK };

struct mm_rd {
    int64_t v;
    int8_t  pfx;                                  /* exponent of the unit's prefix: m = -3, k = 3 ... */
    uint8_t dec;                                  /* decimals of the text */
    uint8_t base;
};

static int mm_parse(const char *text, const char *unit, struct mm_rd *r)
{
    static const char pf[6] = {'p', 'n', 'u', 'm', 'k', 'M'};
    static const int8_t pe[6] = {-12, -9, -6, -3, 3, 6};
    unsigned i = 0, digits = 0, dot = 0, neg = 0, c;
    uint32_t m = 0;
    int e;
    r->v = 0;
    r->pfx = 0;
    r->dec = 0;
    r->base = MM_V;
    while (i < 10 && text[i] == ' ')
        i++;
    if (i < 9 && text[i] == 'O' && text[i + 1] == 'L')
        return MM_OL;
    if (i < 10 && text[i] == '-') {
        neg = 1;
        i++;
    }
    for (; i < 10 && text[i]; i++) {
        c = (uint8_t)text[i];
        if (c == '.' && !dot) {
            dot = 1;
            continue;
        }
        if (c - '0' > 9u || ++digits > 9)
            return MM_NONE;
        m = m * 10u + (c - '0');
        r->dec = (uint8_t)(r->dec + dot);
    }
    if (!digits || i >= 10)                       /* (a text is 9 characters at most and ends) */
        return MM_NONE;
    for (i = 0; i < 8 && unit[i] == ' '; i++)
        ;
    if (i >= 8)
        return MM_NONE;
    c = (uint8_t)unit[i];
    for (unsigned k = 0; k < 6; k++)
        if (c == (uint8_t)pf[k] && i + 1 < 8 && unit[i + 1]) {
            r->pfx = pe[k];
            c = (uint8_t)unit[i + 1];
            break;
        }
    if (c == 'V')
        r->base = MM_V;
    else if (c == 'A')
        r->base = MM_A;
    else if (c == 0xCE)                           /* the Omega of the stock unit strings (UTF-8 CE A9) */
        r->base = MM_OHM;
    else if (c == 'F')
        r->base = MM_F;
    else
        return MM_NONE;
    e = r->pfx - (int)r->dec - MM_E[r->base];
    if (e > 9 || e < -9)
        return MM_NONE;
    r->v = e >= 0 ? (int64_t)m * mm_p10((unsigned)e) : mm_div(m, mm_p10((unsigned)-e));
    if (neg)
        r->v = -r->v;
    return MM_OK;
}

static int mm_long(int64_t v)                     /* more than seven digits */
{
    return v >= 10000000 || v <= -10000000;
}

/* A value as the reading is printed: in the unit with prefix exponent pfx, with dec decimals. If
 * that needs more than seven digits decimals are dropped, then thousands ('k', 'M' behind the
 * number). At most 22 characters. */
static char *mm_put_val(char *p, int64_t v, unsigned base, int pfx, unsigned dec)
{
    int e = pfx - (int)dec - MM_E[base & 3u];     /* the last digit shown is 10^e of the scale */
    char suffix = 0;
    if (e > 0)
        v = mm_div(v, mm_p10(e > 9 ? 9u : (unsigned)e));
    else if (e < 0 && e >= -9 && v < 9000000000ll && v > -9000000000ll)
        v *= mm_p10((unsigned)-e);
    for (; mm_long(v) && dec; dec--)
        v = mm_div(v, 10);
    if (mm_long(v)) {
        v = mm_div(v, 1000);
        suffix = 'k';
    }
    if (mm_long(v)) {
        v = mm_div(v, 1000);
        suffix = 'M';
    }
    p = mm_put_dec(p, v, dec);
    if (suffix) {
        *p++ = suffix;
        *p = 0;
    }
    return p;
}

/* The charge, nA x ms -> "12.345mAh" below 100 mAh, "123.45mAh" below 1000 mAh, then "1.234Ah".
 * Returns where the unit starts. */
static char *mm_put_charge(char *p, int64_t c)
{
    int64_t uah = mm_div(c, 3600000000u), a = uah < 0 ? -uah : uah;      /* 1 uAh = 3.6e9 nA ms */
    if (a < 100000)
        p = mm_put_dec(p, uah, 3);
    else if (a < 1000000)
        p = mm_put_dec(p, mm_div(uah, 10), 2);
    else
        p = mm_put_dec(p, mm_div(uah, 1000), 3);
    mm_cpy(p, a < 1000000 ? "mAh" : "Ah");
    return p;
}

/* Type K: the thermocouple voltage in uV (reference junction at 0 C), ITS-90 table values: every
 * 25 C from -200 C to 0 C (9 values), then every 50 C up to 1350 C. Between two of them a straight
 * line, which is within 0.8 C of the table below -100 C and within 0.3 C above. The cold junction
 * is taken as 25 C (1.000 mV): how far the meter's sockets are from 25 C is the error that counts. */
static int mm_tc_k(int32_t uv, int *deg)
{
    static const int32_t t[36] = {-5891, -5454, -4913, -4276, -3554, -2755, -1889, -968, 0, 2023, 4096, 6138, 8138, 10153, 12209, 14293, 16397,
                                  18516, 20644, 22776, 24905, 27025, 29129, 31213, 33275, 35313, 37326, 39314, 41276, 43211, 45119, 46995,
                                  48838, 50644, 52410, 54138};
    uv += 1000;
    for (int i = 0; i < 35; i++)
        if (uv >= t[i] && uv <= t[i + 1]) {                       /* tenths of a degree: the point below, and the way to the next */
            int32_t span = t[i + 1] - t[i], step = i < 8 ? 250 : 500;
            int32_t t10 = (i < 8 ? i * 250 - 2000 : (i - 8) * 500) + ((uv - t[i]) * step + span / 2) / span;
            *deg = t10 >= 0 ? (t10 + 5) / 10 : -((5 - t10) / 10);
            return 1;
        }
    return 0;
}

/* ---- the function, its range and full scale ----------------------------------------------------- */

static unsigned mm_sub(unsigned f)                /* what else makes the readings another quantity */
{
    unsigned s = f == 1 || f == 2 ? FW_DMM_VSEL : f == 6 || f == 7 ? FW_DMM_ASEL : 0u;
    return (s & 7u) | (FW_DMM_REL == 1 ? 8u : 0u);
}

static unsigned mm_fbase(unsigned f)              /* the unit a function measures in */
{
    return f == 6 || f == 7 ? MM_A : f == 5 || f == 8 ? MM_OHM : f == 4 ? MM_F : MM_V;
}

static const char *mm_fname(unsigned f)
{
    static const char *const v[2][2] = {{"AC mV", "AC V"}, {"DC mV", "DC V"}};
    static const char *const a[2][3] = {{"AC uA", "AC mA", "AC A"}, {"DC uA", "DC mA", "DC A"}};
    static const char *const o[4] = {"DIODE", "CAP", "OHM", "CONT"};
    unsigned s;
    switch (f) {
    case 1:
    case 2:
        return v[f - 1][FW_DMM_VSEL == 1];
    case 6:
    case 7:
        s = FW_DMM_ASEL;
        return a[f - 6][s < 3 ? s : 2];
    case 3:
    case 4:
    case 5:
        return o[f - 3];
    case 8:
        return o[3];
    }
    return "DMM";
}

/* The label of the active range, as the stock tables have it (0x080484C0 ..: this model, no 'U'),
 * the Omega left to whoever draws it; the full scale of the bar where the stock screen has no range
 * (diode 2 V, continuity 200 Ohm). "" = none. */
static const char *mm_range(unsigned f, unsigned idx)
{
    static const char *const v[5] = {"200mV", "2V", "20V", "200V", "1000V"};
    static const char *const a[3] = {"200mA", "2A", "10A"};
    static const char *const r[7] = {"200", "2k", "20k", "200k", "2M", "20M", "100M"};
    static const char *const c[8] = {"20nF", "20nF", "200nF", "2uF", "20uF", "200uF", "2mF", "20mF"};
    switch (f) {
    case 1:
    case 2:
        if (FW_DMM_VSEL != 1)
            return v[0];
        return idx > 4 ? "" : f == 1 && idx == 4 ? "750V" : v[idx];
    case 6:
    case 7:
        return idx < 3 ? a[idx] : "";
    case 5:
        return idx < 7 ? r[idx] : "";
    case 4:
        return idx < 8 ? c[idx] : "";
    case 3:
        return v[1];
    case 8:
        return r[0];
    }
    return "";
}

/* A range label -> its number, and the full scale in the function's scale */
static int64_t mm_fs(const char *lab, unsigned base, unsigned *num)
{
    unsigned n = 0, i = 0;
    int e = -MM_E[base & 3u];
    for (; lab[i] >= '0' && lab[i] <= '9' && i < 4; i++)
        n = n * 10u + (unsigned)(lab[i] - '0');
    e += lab[i] == 'm' ? -3 : lab[i] == 'u' ? -6 : lab[i] == 'n' ? -9 : lab[i] == 'k' ? 3 : lab[i] == 'M' ? 6 : 0;
    *num = n;
    return (int64_t)n * mm_p10(e < 0 ? 0u : e > 9 ? 9u : (unsigned)e);
}

/* ---- the block: set up, and in range ---------------------------------------------------------- */

static void mm_trend_clear(void)
{
    for (unsigned k = 0; k < MM_COLS; k++) {
        MM.col[k].lo = 1;
        MM.col[k].hi = 0;
    }
    MM.t_head = 0;
    MM.t_t0 = FW_MS;
    MM.span = (uint8_t)mm_span();
}

static void mm_clear(void)                        /* MIN / AVG / MAX / n, the charge and the trend start again */
{
    MM.n = MM.n_sum = 0;
    MM.min = MM.max = MM.sum = MM.charge = 0;
    MM.flags &= (uint8_t)~(MM_F_LASTOK | MM_F_OL);
    mm_trend_clear();
}

enum { MR_RESET, MR_LOG, MR_IV, MR_SPAN, MR_TC, MR_SCREEN, MR_K_RANGE, MR_K_AUTO, MR_K_REL, MR_K_HOLD, MR_K_LOG, MR_ROWS };

/* Before every use. The two words say whether the block is ours: if not - first use, the scope has
 * been a drive, something from above ran into it - it starts from nothing. Then every field that is
 * used as an index, a count or a text is put in range, whatever it holds. */
static int mm_ok(void)
{
    return MM.magic == MM_MAGIC && MM.guard == MM_GUARD;
}

static void mm_ready(void)
{
    if (!mm_ok()) {
        memset(&MM, 0, sizeof MM);
        MM.magic = MM_MAGIC;
        MM.guard = MM_GUARD;
        MM.func = FW_DMM_FUNC;
        MM.sub = (uint8_t)mm_sub(MM.func);
        MM.skip = MM_SETTLE;
        MM.latch = FW_KEY_LATCH;
        MM.latch_ms = MM.key_ms = MM.l_t0 = MM.rec_t0 = MM.tick_ms = FW_MS;
        mm_clear();
    }
    if (MM.t_head >= MM_COLS)
        MM.t_head = 0;
    if ((MM.menu.flags & ~MENU_OPEN) || MM.menu.sel >= MR_ROWS || MM.menu.top > MM.menu.sel || MM.menu.sel - MM.menu.top >= MENU_VISIBLE_ROWS) {
        MM.menu.flags = 0;
        MM.menu.sel = MM.menu.top = 0;
    }
    if (MM.base > MM_F)
        MM.base = MM_V;
    if (MM.dec > 6)
        MM.dec = 0;
    if (MM.pfx < -12 || MM.pfx > 6)
        MM.pfx = 0;
    if (MM.skip > MM_SETTLE)
        MM.skip = MM_SETTLE;
    MM.val[sizeof MM.val - 1] = 0;
    MM.unit[sizeof MM.unit - 1] = 0;
}

/* ---- the session log ---------------------------------------------------------------------------- */

/* A value outside the screen (the log's rows, the reply to the PC): in V, A, Ohm or nF whatever the
 * range was, the integer scale printed exactly */
static const uint16_t MM_OUT_DIV[4] = {1000, 1000, 1, 1};         /* nV -> uV, nA -> uA, mOhm, 0.1 pF */
static const uint8_t MM_OUT_DEC[4] = {6, 6, 3, 4};                /* ... with this many decimals */

static char *mm_app(char *p, const char *end, const char *s)      /* as much of s as fits */
{
    while (*s && p < end)
        *p++ = *s++;
    *p = 0;
    return p;
}

static void mm_log_head(void)                     /* (between dmm_log_begin and dmm_log_end) */
{
    char *p = mm_cpy(MM.line, "# DMM log, one row per ");
    unsigned iv = mm_iv();
    p = mm_put_uint(p, MM_IV_MS[iv] / 1000u);
    mm_cpy(p, " s\r\n");
    dmm_log_str(MM.line);
    dmm_log_str("t_s,function,n,min,max,avg,unit,flags\r\n");
    MM.iv = (uint8_t)iv;
    MM.flags |= MM_F_HDR;
}

/* The row that was collected, for the time t_s; the next one starts empty. Without a file (an
 * error, which the header then shows) the row is dropped. */
static __attribute__((noinline)) void mm_log_row(uint32_t t_s)
{
    static const char *const fn[9] = {"?", "ACV", "DCV", "Diode", "C", "R", "ACA", "DCA", "Cont"};
    static const char *const un[4] = {"V", "A", "Ohm", "nF"};
    const uint16_t *div = MM_OUT_DIV;
    const uint8_t *dec = MM_OUT_DEC;
    unsigned b = mm_fbase(MM.func);
    char t[24], *p = MM.line;
    const char *end = MM.line + sizeof MM.line - 3;
    int r = dmm_log_begin();
    if (r) {
        if (r == 2 || !(MM.flags & MM_F_HDR) || MM.iv != mm_iv())
            mm_log_head();
        mm_put_uint(t, t_s);
        p = mm_app(mm_app(p, end, t), end, ",");
        p = mm_app(mm_app(p, end, fn[MM.func <= 8 ? MM.func : 0]), end, ",");
        mm_put_uint(t, MM.l_n);
        p = mm_app(mm_app(p, end, t), end, ",");
        for (unsigned k = 0; k < 3; k++) {
            if (MM.l_n) {
                mm_put_dec(t, mm_div(k == 0 ? MM.l_min : k == 1 ? MM.l_max : mm_div(MM.l_sum, MM.l_n), div[b]), dec[b]);
                p = mm_app(p, end, t);
            }
            p = mm_app(p, end, ",");
        }
        p = mm_app(mm_app(p, end, un[b]), end, ",");
        p = mm_app(p, end, MM.l_flags & MM_L_OL ? MM.l_flags & MM_L_HOLD ? "OL hold" : "OL" : MM.l_flags & MM_L_HOLD ? "hold" : "");
        mm_cpy(p, "\r\n");
        dmm_log_str(MM.line);
        dmm_log_end(1);
    }
    MM.l_n = 0;
    MM.l_flags = 0;
}

static void mm_log_clock(uint32_t now)
{
    uint32_t iv = MM_IV_MS[mm_iv()], k;
    if (!dmm_log_on()) {
        MM.flags &= (uint8_t)~(MM_F_REC | MM_F_HDR);
        return;
    }
    if (!(MM.flags & MM_F_REC)) {                 /* the recording begins: the file is opened now, so that an error shows at once */
        MM.flags = (uint8_t)((MM.flags | MM_F_REC) & ~MM_F_HDR);
        MM.rec_t0 = MM.l_t0 = now;
        MM.l_n = 0;
        MM.l_flags = 0;
        if (dmm_log_begin()) {
            mm_log_head();
            dmm_log_end(0);
        }
    }
    if (now - MM.l_t0 >= iv) {                    /* (after a main loop that stood still: one row, then on the grid again) */
        k = (now - MM.rec_t0) / iv;
        mm_log_row(k * (iv / 1000u));
        MM.l_t0 = MM.rec_t0 + k * iv;
    }
}

/* ---- one sample per frame of the chip ------------------------------------------------------------ */

static void mm_sample(uint32_t now)
{
    struct mm_rd r;
    struct mm_col *col;
    unsigned f = FW_DMM_FUNC, sub = mm_sub(f);
    int kind;
    int32_t tv;
    if (f != MM.func || sub != MM.sub) {          /* another quantity: what was collected for the log goes out under its own name */
        if ((MM.flags & MM_F_REC) && (MM.l_n || MM.l_flags))
            mm_log_row((now - MM.rec_t0) / 1000u);
        MM.func = (uint8_t)f;
        MM.sub = (uint8_t)sub;
        MM.skip = MM_SETTLE;
        mm_clear();
    }
    if (FW_DMM_HOLD) {
        MM.flags &= (uint8_t)~MM_F_LASTOK;
        MM.l_flags |= MM_L_HOLD;
        return;
    }
    kind = mm_parse(FW_DMM_VALUE, FW_DMM_UNIT, &r);
    if (kind != MM_OK) {
        MM.flags = (uint8_t)((MM.flags & ~(MM_F_LASTOK | MM_F_OL)) | (kind == MM_OL ? MM_F_OL : 0));
        if (kind == MM_OL)
            MM.l_flags |= MM_L_OL;
        return;
    }
    MM.flags &= (uint8_t)~MM_F_OL;
    MM.base = r.base;
    MM.pfx = r.pfx;
    MM.dec = r.dec;
    if (MM.skip) {
        MM.skip--;
        return;
    }
    if (!MM.n) {
        MM.min = MM.max = r.v;
        MM.sum = 0;
        MM.n_sum = 0;
    }
    if (r.v < MM.min)
        MM.min = r.v;
    if (r.v > MM.max)
        MM.max = r.v;
    if (MM.n_sum == 0xFFFFFFFFu || (r.v > 0 && MM.sum > INT64_MAX - r.v) || (r.v < 0 && MM.sum < INT64_MIN - r.v)) {
        MM.sum /= 2;                              /* (the average stays what it was) */
        MM.n_sum /= 2;
    }
    MM.sum += r.v;
    MM.n_sum++;
    if (MM.n != 0xFFFFFFFFu)
        MM.n++;
    if (f == 7 && (MM.flags & MM_F_LASTOK) && now - MM.last_ms <= MM_GAP_MS)
        MM.charge += (MM.last + r.v) * (int64_t)(now - MM.last_ms) / 2;
    MM.last = r.v;
    MM.last_ms = now;
    MM.flags |= MM_F_LASTOK;

    r.v = mm_div(r.v, r.base >= MM_OHM ? 100u : 1000u);           /* the trend: uV, uA, 0.1 Ohm, 10 pF in 32 bits */
    tv = r.v > INT32_MAX ? INT32_MAX : r.v < -INT32_MAX ? -INT32_MAX : (int32_t)r.v;
    col = &MM.col[MM.t_head];
    if (col->lo > col->hi)
        col->lo = col->hi = tv;
    if (tv < col->lo)
        col->lo = tv;
    if (tv > col->hi)
        col->hi = tv;

    if (!(MM.flags & MM_F_REC))                   /* the row of the log is only collected while a recording runs */
        return;
    r.v = MM.last;
    if (!MM.l_n) {
        MM.l_min = MM.l_max = r.v;
        MM.l_sum = 0;
    }
    if (r.v < MM.l_min)
        MM.l_min = r.v;
    if (r.v > MM.l_max)
        MM.l_max = r.v;
    MM.l_sum += r.v;
    MM.l_n++;
}

/* ---- the METER list -------------------------------------------------------------------------- */

static const char *mm_row_label(unsigned row)
{
    static const char *const n[MR_ROWS] = {"Reset statistics", "Log to file", "Log interval", "Trend span", "Thermocouple K", "Meter screen",
                                           "Range", "Auto range", "Relative", "Hold", "Log on / off"};
    return row < MR_ROWS ? n[row] : "";
}

static int mm_row_value(unsigned row, char *out)
{
    static const char *const iv[3] = {"1 s", "10 s", "1 min"}, *const span[4] = {"4 min", "10 min", "1 h", "8 h"};
    static const char *const key[5] = {"Measure key", "Auto key", "Trigger key", "Run/Stop key", "Save key"};
    const char *s = "";
    switch (row) {
    case MR_RESET:
        s = ">";
        break;
    case MR_LOG:
        return dmm_log_on() ? MV_ON : MV_OFF;
    case MR_IV:
        s = iv[mm_iv()];
        break;
    case MR_SPAN:
        s = span[mm_span()];
        break;
    case MR_TC:
        return mm_tc() ? MV_ON : MV_OFF;
    case MR_SCREEN:
        s = FW_SET_METER == 1 ? "Stock" : "New";
        break;
    default:
        if (row < MR_ROWS)
            s = key[row - MR_K_RANGE];
    }
    mm_cpy(out, s);
    return MV_TEXT;
}

static void mm_row_change(unsigned row, int dir)
{
    unsigned o = mm_opts(), v;
    switch (row) {
    case MR_RESET:
        if (dir > 0)
            mm_clear();
        break;
    case MR_LOG:
        dmm_log_switch();
        break;
    case MR_IV:
        v = (mm_iv() + (dir > 0 ? 1u : 2u)) % 3u;
        mm_set_opts((o & ~3u) | v);
        break;
    case MR_SPAN:                                 /* (the trend starts again with its new columns: meter_tick) */
        v = (mm_span() + (dir > 0 ? 1u : 3u)) & 3u;
        mm_set_opts((o & ~0x0Cu) | (v ^ 1u) << 2);
        break;
    case MR_TC:
        mm_set_opts(o ^ 0x10u);
        break;
    case MR_SCREEN:                               /* to the stock screen; the way back is the row of the System list */
        FW_SET_METER = 1;
        MM.menu.flags = 0;
        break;
    }
}

static const menu_def_t MM_MENU = {"METER", MR_ROWS, mm_row_label, mm_row_value, mm_row_change};

/* ---- keys ------------------------------------------------------------------------------------------ */

static void mm_key(int key)                       /* an arrow, Back or Save */
{
    if ((FW_CONFIRM & 1) || FW_MENU_CUR != 7)     /* a stock confirmation waits (its key and Back are the stock firmware's), */
        return;                                   /* or the stock System menu is up, on the stock screen: no key is ours */
    MM.key_ms = FW_MS;
    if (key == MM_KEY_SAVE) {
        dmm_log_switch();
    } else if (!(MM.menu.flags & MENU_OPEN)) {
        if (key >= KEY_UP && key <= KEY_RIGHT) {
            MM.menu.flags = MENU_OPEN;
            MM.menu.sel = MM.menu.top = 0;
        }
    } else if (key == KEY_BACK) {                 /* the open list, as menu_key of fw/menu.c moves through one */
        MM.menu.flags = 0;
    } else if (key == KEY_UP) {
        if (MM.menu.sel)
            MM.menu.sel--;
        if (MM.menu.sel < MM.menu.top)
            MM.menu.top = MM.menu.sel;
    } else if (key == KEY_DOWN) {
        if (MM.menu.sel + 1u < MR_ROWS)
            MM.menu.sel++;
        if (MM.menu.sel >= MM.menu.top + MENU_VISIBLE_ROWS)
            MM.menu.top = (uint8_t)(MM.menu.sel - (MENU_VISIBLE_ROWS - 1));
    } else {
        mm_row_change(MM.menu.sel, key == KEY_RIGHT ? 1 : -1);
    }
}

static void mm_keys(uint32_t now)                 /* the keys of the panel, from the key scan's state */
{
    unsigned k = FW_KEY_LATCH;
    int step;
    if (k >= KEY_UP && k <= KEY_RIGHT && FW_KEY_RAW == FW_KEY_CODE(k)) {
        step = arrow_step((int)k);
        if (!(MM.menu.flags & MENU_OPEN)) {
            if (step == 1) {                      /* opens the list, and does nothing more however long it is held */
                mm_key((int)k);
                MM.flags |= MM_F_OPENER;
            }
        } else if (step && !(MM.flags & MM_F_OPENER)) {
            if (step == 1 || k <= KEY_DOWN)       /* held: up / down run on, right / left are one change */
                mm_key((int)k);
            else
                MM.key_ms = now;
        } else if (step) {
            MM.key_ms = now;
        }
    } else {
        MM.flags &= (uint8_t)~MM_F_OPENER;
    }
    if (k != MM.latch) {                          /* any other key is delivered when it is let go: the latch is 0 again */
        if (!k && (MM.latch == KEY_BACK || (MM.latch == MM_KEY_SAVE && now - MM.latch_ms < MM_SAVE_MAX_MS)))
            mm_key(MM.latch);
        MM.latch = (uint8_t)k;
        MM.latch_ms = now;
    }
}

void meter_key(int key)
{
    if (!meter_on() || !(key == KEY_BACK || key == MM_KEY_SAVE || (key >= KEY_UP && key <= KEY_RIGHT)))
        return;
    mm_ready();
    mm_key(key);
}

/* ---- the main loop -------------------------------------------------------------------------------- */

/* Readings the chip has sent since the start, for the PC (`:DECode? M`: seq=). The patch's own RAM
 * is full, so the count is kept in a word of the stock .bss that the stock firmware never uses
 * (fw_api.h FW_SCPI_SPARE): 0 at every start. */
#define mm_seq FW_SCPI_SPARE

/* Has the parser taken a frame of the chip? It stores 1 in the frame word then; a frame that has been
 * counted is marked with a 2. With the meter screen meter_tick, later in the same pass, takes the
 * frame as its sample and clears the word, as it always did. With the stock screen the 2 stays until
 * the parser stores its next 1 - and is not cleared: the meter screen, chosen later, then finds a
 * frame waiting exactly as it did before this counter existed. Nothing is counted, and the word is
 * left alone, outside multimeter mode, in the stock factory state and while the scope is a USB drive
 * (no command comes over USB then), as before. */
void meter_count(void)
{
    if (FW_MODE == 2 && !FW_FACTORY_MENU && FW_USB_HID == 1 && FW_DMM_FRAME == 1) {
        FW_DMM_FRAME = 2;
        mm_seq++;
    }
}

void meter_tick(void)
{
    uint32_t now = FW_MS, per, gone;
    unsigned span = mm_span(), t;
    mm_ready();
    if (now < MM.tick_ms) {                       /* the tick went backwards: the scope has restarted, and the block is of the run before */
        MM.magic = 0;
        mm_ready();
    }
    if (now - MM.tick_ms > MM_AWAY_MS || FW_MENU_CUR != 7) {
        MM.flags &= (uint8_t)~MM_F_SHOWN;         /* (and the next frame starts from the stock renderer's picture) */
        /* Not called for a while (another mode, the drive, the factory state), or the stock System menu
         * is up: no list of ours; and what the key scan did meanwhile is not looked at afterwards. */
        MM.menu.flags = 0;
        MM.flags &= (uint8_t)~MM_F_OPENER;
        MM.latch = FW_KEY_LATCH;
        MM.latch_ms = now;
    }
    MM.tick_ms = now;
    mm_keys(now);
    if (FW_SET_METER == 1)                        /* (the list's last row has just chosen the stock screen) */
        return;
    t = FW_SET_MENUTIME;
    if ((MM.menu.flags & MENU_OPEN) && now - MM.key_ms > (t < 5 ? FW_MENU_RELOAD : 10000u))
        MM.menu.flags = 0;

    /* the trend moves on with the time, whether readings come or not */
    per = MM_COL_MS[span];
    gone = now - MM.t_t0;
    if (span != MM.span || gone >= per * MM_COLS)
        mm_trend_clear();
    else
        for (; gone >= per; gone -= per) {
            MM.t_head = (uint8_t)((MM.t_head + 1u) % MM_COLS);
            MM.col[MM.t_head].lo = 1;
            MM.col[MM.t_head].hi = 0;
            MM.t_t0 += per;
        }

    if (FW_DMM_FRAME) {                           /* the parser took a frame of the chip in this pass */
        FW_DMM_FRAME = 0;
        mm_sample(now);
    }
    if (FW_DMM_HOLD) {
        MM.flags &= (uint8_t)~MM_F_LASTOK;        /* (nothing is joined across a hold, however short) */
    } else {                                      /* the reading on screen follows the firmware's text */
        for (unsigned i = 0; i < sizeof MM.val - 1; i++)
            MM.val[i] = FW_DMM_VALUE[i];
        for (unsigned i = 0; i < sizeof MM.unit - 1; i++)
            MM.unit[i] = FW_DMM_UNIT[i];
    }
    mm_log_clock(now);
}

/* ---- the multimeter in one line, for the PC (`:DECode? M`) ----------------------------------------- */

static char mm_ascii(unsigned c)                  /* a character of a firmware text as a character of a word of the line */
{
    return c > 0x20 && c < 0x7F ? (char)c : '?';
}

static void mm_blank_zeros(char *out, const char *text);         /* (with the drawing, below) */

enum { MQ_FN, MQ_RANGE, MQ_AUTO, MQ_HOLD, MQ_REL, MQ_VAL, MQ_UNIT, MQ_OL, MQ_SEQ, MQ_SCR, MQ_N, MQ_MIN, MQ_AVG, MQ_MAX, MQ_SU, MQ_Q,
       MQ_WORDS };

/* fn     the function as the header names it, without its blank: DCV DCmV ACV ACmV DCA DCmA DCuA ACA
 *        ACmA ACuA OHM CAP DIODE CONT
 * range  the range text as displayed, "ohm" for the sign: 200mV 2V .. 1000V, 200mA 2A 10A, 200ohm
 *        2kohm .. 100Mohm, 20nF .. 20mF; "-" where the screen shows none (diode, continuity)
 * auto   1 auto range, 0 manual        hold, rel   1 = on
 * val    the reading as the screen shows it: with the meter screen its own text (leading zeros
 *        blanked, frozen while hold is on), with the stock screen the firmware's; "OL" = overload
 * unit   its unit with the prefix: V mV A mA uA ohm kohm Mohm nF uF mF; "-" = none
 * ol     1 = the reading is an overload
 * seq    the readings the chip has sent since the start: unchanged = the same reading again (not
 *        counted in the stock factory state and while the scope is a USB drive)
 * scr    new = the meter screen with its numbers, stock = the stock screen (no numbers of ours)
 * n      readings in min / avg / max; those in V, A, ohm or nF (su) whatever the range was, "-" with n=0
 * q      the charge counted in DC current, as displayed: 12.345mAh, 123.45mAh, 1.234Ah; "-" = not counted */
int meter_reply(unsigned k, char *out)
{
    static const char *const key[MQ_WORDS] = {"fn=", "range=", "auto=", "hold=", "rel=", "val=", "unit=", "ol=", "seq=", "scr=",
                                              "n=", "min=", "avg=", "max=", "su=", "q="};
    static const char *const su[4] = {"V", "A", "ohm", "nF"};
    unsigned f = FW_DMM_FUNC, ours = (unsigned)meter_on(), have, b, i, n = 0;
    const char *val = FW_DMM_VALUE, *unit = FW_DMM_UNIT, *s = "-";
    char t[12], *p;
    struct mm_rd r;
    if (FW_MODE != 2) {                           /* not the multimeter: "off mode=<n>" */
        if (k > 1)
            return 0;
        p = mm_cpy(out, k ? "mode=" : "off");
        if (k)
            mm_put_uint(p, FW_MODE);
        return 1;
    }
    if (k >= MQ_WORDS)
        return 0;
    if (ours) {                                   /* the meter screen: its block, and the reading it shows */
        mm_ready();
        val = MM.val;
        unit = MM.unit;
    }
    have = ours && MM.n;
    b = mm_fbase(ours ? MM.func : 0u);
    p = mm_cpy(out, key[k]);
    switch (k) {
    case MQ_FN:
        for (s = mm_fname(f); *s; s++)
            if (*s != ' ')
                *p++ = *s;
        *p = 0;
        return 1;
    case MQ_RANGE:
        s = f == 3 || f == 8 ? "" : mm_range(f, FW_DMM_RANGE);
        p = mm_cpy(p, *s ? s : "-");
        s = *s && f == 5 ? "ohm" : "";
        break;
    case MQ_AUTO:
        s = FW_DMM_AUTO == 1 ? "1" : "0";
        break;
    case MQ_HOLD:
        s = FW_DMM_HOLD ? "1" : "0";
        break;
    case MQ_REL:
        s = FW_DMM_REL == 1 ? "1" : "0";
        break;
    case MQ_VAL:
        if (ours) {
            mm_blank_zeros(t, val);
        } else {                                  /* (a text is 10 bytes and need not end) */
            for (i = 0; i < 9 && val[i] == ' '; i++)
                ;
            for (; i < 10 && val[i]; i++)
                t[n++] = val[i];
            t[n] = 0;
        }
        for (i = 0; t[i]; i++)
            *p++ = mm_ascii((uint8_t)t[i]);
        *p = 0;
        s = i ? "" : "-";
        break;
    case MQ_UNIT:
        for (i = 0; i < 8 && unit[i]; i++) {
            unsigned c = (uint8_t)unit[i];
            if (c == ' ')
                continue;
            n = 1;
            if (c == 0xCE && i < 7 && (uint8_t)unit[i + 1] == 0xA9) {
                p = mm_cpy(p, "ohm");
                i++;
            } else {
                *p++ = mm_ascii(c);
            }
        }
        *p = 0;
        s = n ? "" : "-";
        break;
    case MQ_OL:
        s = mm_parse(val, unit, &r) == MM_OL ? "1" : "0";
        break;
    case MQ_SEQ:
        mm_put_uint(p, mm_seq);
        return 1;
    case MQ_SCR:
        s = ours ? "new" : "stock";
        break;
    case MQ_N:
        mm_put_uint(p, ours ? MM.n : 0u);
        return 1;
    case MQ_MIN:
    case MQ_AVG:
    case MQ_MAX:
        if (have) {
            mm_put_dec(p, mm_div(k == MQ_MIN ? MM.min : k == MQ_MAX ? MM.max : mm_div(MM.sum, MM.n_sum ? MM.n_sum : 1u), MM_OUT_DIV[b]),
                       MM_OUT_DEC[b]);
            return 1;
        }
        break;
    case MQ_SU:
        if (have)
            s = su[b];
        break;
    default:                                      /* MQ_Q */
        if (ours && f == 7) {
            mm_put_charge(p, MM.charge);
            return 1;
        }
    }
    mm_cpy(p, s);
    return 1;
}

/* ---- drawing -------------------------------------------------------------------------------------- */

static const char MM_OMEGA[] = "\xCE\xA9";        /* drawn in fonts 1 and 4 only: the stock glyph of font 0 is broken */

/* A text, if all of it is on the screen; returns the x behind it. Fonts 0, 1, 3, 4. */
static int mm_text(uint8_t *fb, int x, int y, const char *s, int font, int col)
{
    static const uint8_t cell[5] = {14, 14, 12, 18, 26};
    int w = (int)fw_text_width(s, font);
    if (*s && x >= 0 && y >= 0 && x + w <= 320 && y + cell[font] <= 240)
        fw_draw_text(x, y, s, font, col, 0, fb);
    return x + w;
}

static int mm_ohm(uint8_t *fb, int x, int y, int font, int col)   /* the Omega: 9 pixels wide in font 1, 17 in font 4 */
{
    int w = font == 4 ? 18 : 10;
    if (x >= 0 && x + w <= 320)
        fw_draw_text(x, y, MM_OMEGA, font, col, 0, fb);
    return x + w;
}

/* A unit: its prefix and letter in `font`, the Omega in `ofont`. Returns the x behind it. */
static int mm_unit(uint8_t *fb, int x, int y, int pfx, unsigned base, int font, int ofont, int col)
{
    char t[4], *p = t;
    if (pfx)
        *p++ = pfx == -12 ? 'p' : pfx == -9 ? 'n' : pfx == -6 ? 'u' : pfx == -3 ? 'm' : pfx == 3 ? 'k' : 'M';
    if (base != MM_OHM)
        *p++ = base == MM_V ? 'V' : base == MM_A ? 'A' : 'F';
    *p = 0;
    x = mm_text(fb, x, y, t, font, col);
    return base == MM_OHM ? mm_ohm(fb, x, y, ofont, col) : x;
}

static void mm_box(uint8_t *fb, int x, int y, int w, int h, unsigned colour)     /* a frame, one pixel */
{
    menu_fill(fb, x, y, w, 1, colour);
    menu_fill(fb, x, y + h - 1, w, 1, colour);
    menu_fill(fb, x, y, 1, h, colour);
    menu_fill(fb, x + w - 1, y, 1, h, colour);
}

static void mm_blank_zeros(char *out, const char *text)          /* "012.34" -> "12.34", "000.03" -> "0.03"; out: 12 bytes */
{
    unsigned i = 0, n = 0;
    while (i < 9 && text[i] == ' ')
        i++;
    if (i < 9 && text[i] == '-')
        out[n++] = text[i++];
    while (i < 8 && text[i] == '0' && text[i + 1] >= '0' && text[i + 1] <= '9')
        i++;
    for (; i < 10 && text[i]; i++)
        out[n++] = text[i];
    out[n] = 0;
}

/* The reading in the stock firmware's own digits, right-aligned, with the stock spacing (a digit 40
 * pixels, 34 in front of the point, the point 22). The glyph table has "-./0123456789", a blank,
 * 'L' and 'O'; anything else is a blank. */
static void mm_reading(uint8_t *fb, unsigned colour)
{
    char t[12];
    int x = MM_RD_XR, w;
    unsigned n = 0;
    mm_blank_zeros(t, MM.val);
    while (t[n])
        n++;
    for (unsigned i = 0; i < n; i++)
        x -= t[i] == '.' ? 22 : t[i + 1] == '.' ? 34 : 40;
    if (x < MM_RD_X0) {                           /* a text longer than any reading (sign, five digits, point): all of it, small */
        mm_text(fb, MM_RD_X0, MM_RD_Y + 22, t, 4, (int)colour);
        return;
    }
    for (unsigned i = 0; i < n; i++, x += w) {
        unsigned c = (uint8_t)t[i], g = c - '-' <= 12u ? c - '-' : c == 'L' ? 14u : c == 'O' ? 15u : 13u;
        const uint8_t *b = FW_DMM_DIGITS + 350u * g;
        w = c == '.' ? 22 : t[i + 1] == '.' ? 34 : 40;
        for (int r = 0; r < 70; r++, b += 5) {
            uint8_t *row = fb + (MM_RD_Y + r) * 160;
            for (int k = 0; k < 40; k++) {
                if (!b[k >> 3]) {
                    k |= 7;
                    continue;
                }
                if (b[k >> 3] & (0x80 >> (k & 7))) {
                    int px = x + k;
                    row[px >> 1] = px & 1 ? (uint8_t)((row[px >> 1] & 0xF0) | colour) : (uint8_t)((row[px >> 1] & 0x0F) | colour << 4);
                }
            }
        }
    }
}

/* The rectangle of the stock USB and battery signs: the stock header's slate becomes our header's colour. */
static void mm_icon_tint(uint8_t *fb)
{
    for (int y = MM_ICON_Y0; y <= MM_ICON_Y1; y++)
        for (int k = MM_ICON_X0 / 2; k <= MM_ICON_X1 / 2; k++) {
            uint8_t *b = fb + y * 160 + k;
            if ((*b & 0xF0) == MM_C_STOCK << 4)
                *b = (uint8_t)((*b & 0x0F) | MM_C_PANEL << 4);
            if ((*b & 0x0F) == MM_C_STOCK)
                *b = (uint8_t)((*b & 0xF0) | MM_C_PANEL);
        }
}

/* The header. The stock renderer has drawn its USB and battery icons into this frame, on its slate
 * header: that rectangle is kept, slate turned into our header's colour; everything else is ours. */
static void mm_header(uint8_t *fb, unsigned f, const char *range)
{
    char t[16], *p;
    int x = 3, w;
    uint32_t s, h;
    menu_fill(fb, 0, 0, MM_ICON_X0, MM_HDR_H, MM_C_PANEL);
    menu_fill(fb, MM_ICON_X1 + 1, 0, 319 - MM_ICON_X1, MM_HDR_H, MM_C_PANEL);
    menu_fill(fb, MM_ICON_X0, 0, MM_ICON_X1 - MM_ICON_X0 + 1, MM_ICON_Y0, MM_C_PANEL);
    menu_fill(fb, MM_ICON_X0, MM_ICON_Y1 + 1, MM_ICON_X1 - MM_ICON_X0 + 1, MM_HDR_H - 1 - MM_ICON_Y1, MM_C_PANEL);
    mm_icon_tint(fb);
    menu_fill(fb, 0, MM_HDR_H, 320, 1, MM_C_LINE);

    w = (int)fw_text_width(mm_fname(f), 1);       /* the function, on the accent colour */
    menu_fill(fb, x, 3, w + 8, 16, MM_C_ACCENT);
    mm_text(fb, x + 4, 4, mm_fname(f), 1, MM_C_BG);
    x += w + 14;
    x = mm_text(fb, x, 4, FW_DMM_AUTO == 1 ? "AUTO" : "MAN", 1, FW_DMM_AUTO == 1 ? MM_C_GOOD : MM_C_WARN) + 6;
    if (f != 3 && f != 8) {
        x = mm_text(fb, x, 4, range, 1, MM_C_SOFT);
        if (f == 5 && *range)
            mm_ohm(fb, x, 4, 1, MM_C_SOFT);
    }

    x = MM_HDR_XR;                                /* from the right: the recording, then hold */
    if (dmm_log_on()) {
        if (dmm_log_error()) {
            mm_cpy(t, "file error");
        } else {
            s = MM.flags & MM_F_REC ? (FW_MS - MM.rec_t0) / 1000u : 0;
            h = s / 3600u;
            p = t;
            if (h < 10)
                *p++ = '0';
            p = mm_put_uint(p, h);
            *p++ = h < 100 ? ':' : 'h';           /* "00:12:41", from 100 hours on "123h45m" */
            *p++ = (char)('0' + s / 600u % 6u);
            *p++ = (char)('0' + s / 60u % 10u);
            *p++ = h < 100 ? ':' : 'm';
            if (h < 100) {
                *p++ = (char)('0' + s / 10u % 6u);
                *p++ = (char)('0' + s % 10u);
            }
            *p = 0;
        }
        x -= (int)fw_text_width(t, 1);
        mm_text(fb, x, 4, t, 1, MM_C_ALERT);
        menu_fill(fb, x - 12, 7, 8, 8, MM_C_ALERT);
        x -= 18;
    }
    if (FW_DMM_HOLD) {
        w = (int)fw_text_width("HOLD", 1);
        x -= w + 8;
        menu_fill(fb, x, 3, w + 8, 16, MM_C_WARN);
        mm_text(fb, x + 4, 4, "HOLD", 1, MM_C_BG);
    }
}

/* Beside the reading: the unit; DC / AC and REL; and one secondary value in two small lines. */
static void mm_side(uint8_t *fb, unsigned f, int kind, const struct mm_rd *r)
{
    char t[28], *u;
    int x = MM_UNIT_X, deg;
    unsigned i, n;
    if (kind == MM_OK)
        mm_unit(fb, x, MM_UNIT_Y, r->pfx, r->base, 4, 4, MM_C_SOFT);
    else if (MM.n)                                /* no reading now: the unit the numbers below are in */
        mm_unit(fb, x, MM_UNIT_Y, MM.pfx, MM.base, 4, 4, MM_C_DIM);
    if (f == 1 || f == 2 || f == 6 || f == 7)
        x = mm_text(fb, x, MM_SIDE_Y, f == 2 || f == 7 ? "DC" : "AC", 0, MM_C_SOFT) + 5;
    if (FW_DMM_REL == 1)
        mm_text(fb, x, MM_SIDE_Y, "REL", 0, MM_C_ACCENT);
    x = MM_UNIT_X;
    if (f == 7) {                                 /* the charge since the function was selected */
        u = mm_put_charge(t, MM.charge);
        mm_text(fb, x, MM_SIDE_Y + 24, u, 0, MM_C_DIM);
        *u = 0;
        mm_text(fb, x, MM_SIDE_Y + 12, t, 0, MM_C_TEXT);
    } else if (f == 2 && FW_DMM_VSEL != 1 && mm_tc() && kind == MM_OK) {
        if (mm_tc_k((int32_t)mm_div(r->v, 1000), &deg)) {         /* DC mV as a type K thermocouple */
            u = mm_cpy(t, "K ");
            if (deg < 0)
                *u++ = '-';
            mm_cpy(mm_put_uint(u, (uint32_t)(deg < 0 ? -deg : deg)), " C");
            mm_text(fb, x, MM_SIDE_Y + 12, t, 0, MM_C_TEXT);
        }
    } else if (FW_DMM_REL == 1) {                 /* the reference, as the firmware prints it: "1.2345 V" */
        const char *ref = FW_DMM_REL_TEXT;
        for (n = 0; n < 9 && ref[n] && ref[n] != ' '; n++)
            t[n] = ref[n];
        t[n] = 0;
        mm_text(fb, x, MM_SIDE_Y + 12, t, 0, MM_C_SOFT);
        for (i = 0; n < 12 && ref[n] == ' '; n++)
            ;
        for (; n < 12 && ref[n] > ' ' && (uint8_t)ref[n] < 0x7F && i < 3; n++)
            t[i++] = ref[n];
        t[i] = 0;
        x = mm_text(fb, x, MM_SIDE_Y + 24, t, 0, MM_C_DIM);
        if (n < 12 && (uint8_t)ref[n] == 0xCE)
            mm_ohm(fb, x, MM_SIDE_Y + 24, 1, MM_C_DIM);
    }
}

static void mm_stats(uint8_t *fb)
{
    static const char *const lab[4] = {"MIN", "AVG", "MAX", "n"};
    char t[28];
    for (unsigned k = 0; k < 4; k++) {
        int x = MM_ST_X0 + MM_ST_DX * (int)k;
        mm_text(fb, x, MM_ST_YL, lab[k], 0, MM_C_DIM);
        if (k == 3)
            mm_put_uint(t, MM.n > 9999999u ? 9999999u : MM.n);
        else if (!MM.n)
            mm_cpy(t, "-");
        else
            mm_put_val(t, k == 0 ? MM.min : k == 2 ? MM.max : mm_div(MM.sum, MM.n_sum ? MM.n_sum : 1u), MM.base, MM.pfx, MM.dec);
        if ((int)fw_text_width(t, 3) <= MM_ST_DX - 3)
            mm_text(fb, x, MM_ST_YV, t, 3, k == 3 ? MM_C_SOFT : MM_C_TEXT);
    }
}

/* The bar: 0 .. the full scale of the active range, the reading's magnitude filled in; under it
 * the scale, from the range label ("20V" -> 0 5 10 15 20V). */
static void mm_bar(uint8_t *fb, unsigned f, const char *range, int kind, int64_t v)
{
    char t[12], *p;
    unsigned num = 0, ticks, h, w = 0;
    int64_t fs = mm_fs(range, mm_fbase(f), &num);
    uint64_t a = v < 0 ? 0 - (uint64_t)v : (uint64_t)v, s = (uint64_t)fs;
    int x, tw;
    menu_fill(fb, MM_BAR_X, MM_BAR_Y, MM_BAR_W, MM_BAR_H, MM_C_TRACK);
    if (kind == MM_OL) {
        menu_fill(fb, MM_BAR_X, MM_BAR_Y, MM_BAR_W, MM_BAR_H, MM_C_ALERT);
    } else if (kind == MM_OK && fs > 0) {
        for (; s >> 22; s >>= 1)                  /* (both below 2^32 for the division) */
            a >>= 1;
        a = a >= s ? MM_BAR_W : mm_udiv(a * MM_BAR_W + s / 2, (uint32_t)s);
        w = (unsigned)a;
        menu_fill(fb, MM_BAR_X, MM_BAR_Y, (int)w, MM_BAR_H, MM_C_GOOD);
    }
    if (!num)
        return;
    ticks = num == 750 ? 3 : 4;
    for (unsigned k = 0; k <= ticks; k++) {
        x = MM_BAR_X + (int)(MM_BAR_W * k / ticks);
        menu_fill(fb, x - (k == ticks), MM_BAR_Y + MM_BAR_H, 1, 2, MM_C_DIM);
        if (k == ticks) {                         /* the full scale: the range label itself, right-aligned */
            tw = (int)fw_text_width(range, 0) + (mm_fbase(f) == MM_OHM ? 10 : 0);
            x = mm_text(fb, MM_BAR_X + MM_BAR_W - tw, MM_SC_Y, range, 0, MM_C_SOFT);
            if (mm_fbase(f) == MM_OHM)
                mm_ohm(fb, x, MM_SC_Y, 1, MM_C_SOFT);
            break;
        }
        h = num * 100u * k / ticks;               /* hundredths: 2 V / 4 = "0.5" */
        p = mm_put_uint(t, h / 100u);
        if (h % 100u) {
            *p++ = '.';
            *p++ = (char)('0' + h / 10u % 10u);
            if (h % 10u)
                *p++ = (char)('0' + h % 10u);
            *p = 0;
        }
        mm_text(fb, k ? x - (int)fw_text_width(t, 0) / 2 : x, MM_SC_Y, t, 0, MM_C_DIM);
    }
}

/* The trend: the newest column at the right edge; scaled to what the columns hold, at least eight
 * steps of the reading's last digit high. Its range and span beside the plot. */
static void mm_trend(uint8_t *fb)
{
    static const char *const span[4] = {"4 min", "10 min", "1 h", "8 h"};
    static const uint8_t tdiv[4] = {250, 250, 25, 25};            /* x 4: the trend's unit in the scale (1000, 1000, 100, 100) */
    char t[28];
    int32_t lo = INT32_MAX, hi = INT32_MIN, lsb;
    uint32_t range, sh = 0;
    int e = MM.pfx - (int)MM.dec - MM_E[MM.base], y0 = MM_TR_Y0 + 1, y1 = MM_TR_Y1 - 1, ptop = 1, pbot = 0;
    unsigned unit = 4u * tdiv[MM.base];
    menu_fill(fb, MM_TR_X0 + 1, y0, MM_COLS, y1 - y0 + 1, MM_C_PANEL);
    mm_box(fb, MM_TR_X0, MM_TR_Y0, MM_TR_X1 - MM_TR_X0 + 1, MM_TR_Y1 - MM_TR_Y0 + 1, MM_C_LINE);
    mm_text(fb, MM_ST_X0, MM_TR_Y0 + 23, span[mm_span()], 0, MM_C_DIM);
    for (unsigned k = 0; k < MM_COLS; k++)
        if (MM.col[k].lo <= MM.col[k].hi) {
            lo = MM.col[k].lo < lo ? MM.col[k].lo : lo;
            hi = MM.col[k].hi > hi ? MM.col[k].hi : hi;
        }
    if (lo > hi)
        return;
    lsb = e <= 0 ? 1 : (int32_t)(mm_p10(e > 9 ? 9u : (unsigned)e) / unit);       /* the reading's last digit in trend units */
    if (lsb < 1)
        lsb = 1;
    if (lsb > 100000)
        lsb = 100000;
    if ((uint32_t)hi - (uint32_t)lo < 8u * (uint32_t)lsb) {       /* a steady reading is a line in the middle, not noise top to bottom */
        int32_t mid = lo / 2 + hi / 2, half = 4 * lsb;
        lo = mid < INT32_MIN + half ? INT32_MIN : mid - half;
        hi = mid > INT32_MAX - half ? INT32_MAX : mid + half;
    }
    range = (uint32_t)hi - (uint32_t)lo;
    for (; range >> 24; range >>= 1)
        sh++;
    if (!range)
        range = 1;
    for (unsigned age = 0; age < MM_COLS; age++) {
        const struct mm_col *c = &MM.col[(MM.t_head + MM_COLS - age) % MM_COLS];
        if (c->lo <= c->hi) {
            int top = y1 - (int)((((uint32_t)c->hi - (uint32_t)lo) >> sh) * (uint32_t)(y1 - y0) / range);
            int bot = y1 - (int)((((uint32_t)c->lo - (uint32_t)lo) >> sh) * (uint32_t)(y1 - y0) / range);
            top = top < y0 ? y0 : top > y1 ? y1 : top;
            bot = bot < top ? top : bot > y1 ? y1 : bot;
            if (ptop <= pbot && top > pbot + 1)   /* joined to the column beside it (the one after it in time), */
                top = pbot + 1;                   /* so that a reading on the move is a line and not dots */
            if (ptop <= pbot && bot < ptop - 1)
                bot = ptop - 1;
            menu_fill(fb, MM_TR_X1 - 1 - (int)age, top, 1, bot - top + 1, MM_C_TEXT);
            ptop = top;
            pbot = bot;
        } else {
            ptop = 1;                             /* nothing is drawn across a column without a reading */
            pbot = 0;
        }
    }
    mm_put_val(t, (int64_t)hi * unit, MM.base, MM.pfx, MM.dec);
    if ((int)fw_text_width(t, 0) <= MM_TR_X0 - MM_ST_X0 - 4)
        mm_text(fb, MM_ST_X0, MM_TR_Y0 - 2, t, 0, MM_C_SOFT);
    mm_put_val(t, (int64_t)lo * unit, MM.base, MM.pfx, MM.dec);
    if ((int)fw_text_width(t, 0) <= MM_TR_X0 - MM_ST_X0 - 4)
        mm_text(fb, MM_ST_X0, MM_TR_Y1 - 13, t, 0, MM_C_SOFT);
}

/* A stock popup that belongs on this screen, in place of the trend: its own lines. */
static void mm_banner(uint8_t *fb, const uint8_t *str)
{
    unsigned lines = !str[1] ? 1u : !str[2] ? 2u : 3u;
    int y = (MM_TR_Y0 + MM_TR_Y1) / 2 - 8 * (int)lines - 3;
    menu_fill(fb, MM_ST_X0, MM_TR_Y0, MM_BAR_W, MM_TR_Y1 - MM_TR_Y0 + 1, MM_C_PANEL);
    mm_box(fb, MM_ST_X0, MM_TR_Y0, MM_BAR_W, MM_TR_Y1 - MM_TR_Y0 + 1, MM_C_WARN);
    for (unsigned k = 0; k < lines; k++, y += 16) {
        const char *s = FW_STR(str[k]);
        mm_text(fb, 160 - (int)fw_text_width(s, 1) / 2, y, s, 1, MM_C_TEXT);
    }
}

/* One choice of a soft key: the current one dark on the accent colour, the others dim. Returns the
 * x for the next. */
static int mm_choice(uint8_t *fb, int x, int y, const char *s, int on)
{
    int w = (int)fw_text_width(s, 0);
    if (on)
        menu_fill(fb, x - 2, y + 2, w + 4, 12, MM_C_ACCENT);
    mm_text(fb, x, y, s, 0, on ? MM_C_BG : MM_C_DIM);
    return x + w + 7;
}

/* The four soft keys do what they do on the stock screen (menu7_sub0_key): Voltage (again: DC <->
 * AC), Current (the same), the input V <-> mV or A <-> mA, and Ohm -> Cont -> Diode -> Cap. */
static void mm_softkeys(uint8_t *fb, unsigned f)
{
    static const char *const name[3] = {"Voltage", "Current", "Input"};
    int y1 = MM_KEY_Y - 1, y2 = MM_KEY_Y + 13, x, volt = f == 1 || f == 2, amp = f == 6 || f == 7;
    for (unsigned k = 0; k < 4; k++) {
        x = 2 + 80 * (int)k;
        menu_fill(fb, x, MM_KEY_Y, 76, 240 - MM_KEY_Y, FW_KEY_HILITE(k) == 1 ? MM_C_STOCK : MM_C_PANEL);
        mm_box(fb, x, MM_KEY_Y, 76, 240 - MM_KEY_Y, k == 1 && (FW_CONFIRM & 1) ? MM_C_WARN : MM_C_LINE);
        x += 6;
        if (k < 3)
            mm_text(fb, x, y1, name[k], 0, k == 2 && !volt && !amp ? MM_C_DIM : MM_C_TEXT);
        if (k == 0) {
            mm_choice(fb, mm_choice(fb, x, y2, "DC", f == 2), y2, "AC", f == 1);
        } else if (k == 1) {
            mm_choice(fb, mm_choice(fb, x, y2, "DC", f == 7), y2, "AC", f == 6);
        } else if (k == 2) {
            if (volt)
                mm_choice(fb, mm_choice(fb, x, y2, "V", FW_DMM_VSEL == 1), y2, "mV", FW_DMM_VSEL != 1);
            else if (amp)
                mm_choice(fb, mm_choice(fb, x, y2, "A", FW_DMM_ASEL == 2), y2, "mA", FW_DMM_ASEL != 2);
        } else {
            mm_choice(fb, mm_choice(fb, x, y1, "Ohm", f == 5), y1, "Cont", f == 8);
            mm_choice(fb, mm_choice(fb, x, y2, "Diode", f == 3), y2, "Cap", f == 4);
        }
    }
}

/* The whole screen but the list. Not inlined into meter_draw: its text buffers are off the stack
 * again before a list is drawn, whose rows call the stock text routine from deeper down. */
static __attribute__((noinline)) void mm_screen(uint8_t *fb, const uint8_t *banner)
{
    struct mm_rd r;
    unsigned f = FW_DMM_FUNC;
    const char *range = mm_range(f, FW_DMM_RANGE);
    int kind = mm_parse(MM.val, MM.unit, &r);
    menu_fill(fb, 0, MM_HDR_H + 1, 320, 239 - MM_HDR_H, MM_C_BG);
    mm_header(fb, f, range);
    mm_reading(fb, kind == MM_OL ? MM_C_WARN : MM_C_TEXT);
    mm_side(fb, f, kind, &r);
    mm_stats(fb);
    mm_bar(fb, f, range, kind, r.v);
    if (banner)
        mm_banner(fb, banner);
    else
        mm_trend(fb);
    mm_softkeys(fb, f);
}

/* ---- a frame only when something has changed ----------------------------------------------------------
 *
 * The stock multimeter renderer draws its whole screen on every pass (3.5 million instructions) and
 * the frame is sent whether anything changed or not. While the meter screen is on the display, the
 * stock renderer is not run (strip_pixel.S dmm_hook asks meter_render) and a frame is painted and
 * sent only when something that the screen shows has changed. The display keeps the last picture.
 *
 * What the screen shows is put into one number, mm_sig: every input of mm_screen and of the list.
 * The stock USB and battery signs are drawn into the framebuffer by the stock routines themselves,
 * every MM_ICON_MS, and their pixels are part of the number, so a change of either is a change.
 * Whatever the number misses is put right by a whole paint every MM_BEAT_MS.
 *
 * The stock renderer still draws, and the whole meter screen is painted over its picture, as before:
 * on the first frame (MM_F_SHOWN is clear: after the start, another mode, another menu, the stock
 * screen, the drive, more than MM_FRAME_MS without a frame of ours), and on every pass while a stock
 * popup is up or due or a stock confirmation waits (the popup's state lives in the stock renderer's
 * pass).
 *
 * What the stock renderer does besides drawing, and who does it on a pass without it (meter_render):
 *   FUN_0804048C, the reload of the chip's 5-minute timer: called;
 *   FUN_08010628(1), the soft keys shown again after the display task hid them: called;
 *   the USB and battery signs, and with the battery sign the firmware's battery watch (level, the Low
 *   Battery popup, switching off when empty): the stock routines are called, at the stock pace;
 *   FUN_0801B044, the popups: a popup that is up or due has the stock renderer running;
 *   its redraw flags: all set by itself at the start of every pass. */
#define MM_FRAME_MS 1000u
#define MM_BEAT_MS  2000u
#define MM_ICON_MS  200u

static uint32_t mm_mix(uint32_t h, uint32_t v)
{
    return (h + v) * 0x9E3779B1u;
}

static uint32_t mm_mix_bytes(uint32_t h, const uint8_t *b, unsigned n)
{
    while (n--)
        h = mm_mix(h, *b++);
    return h;
}

static uint32_t mm_sig(const uint8_t *fb, uint32_t now)
{
    uint32_t h = MM_MAGIC;
    const uint32_t *w = (const uint32_t *)(const void *)&MM.n;     /* n, min, max, sum, the last reading, the charge */
    unsigned log = dmm_log_on() ? dmm_log_error() ? 2u : 1u : 0u;
    for (unsigned i = 0; i < (offsetof(struct mm_block, l_min) - offsetof(struct mm_block, n)) / 4; i++)
        h = mm_mix(h, w[i]);
    w = (const uint32_t *)(const void *)MM.col;                    /* the trend */
    for (unsigned i = 0; i < sizeof MM.col / 4; i++)
        h = mm_mix(h, w[i]);
    h = mm_mix_bytes(h, (const uint8_t *)MM.val, sizeof MM.val);   /* the reading on screen (frozen while hold is on) */
    h = mm_mix_bytes(h, (const uint8_t *)MM.unit, sizeof MM.unit);
    h = mm_mix(h, MM.n_sum);
    h = mm_mix(h, MM.t_head | (uint32_t)MM.base << 8 | (uint32_t)MM.dec << 16 | (uint32_t)(uint8_t)MM.pfx << 24);
    h = mm_mix(h, MM.menu.sel | (uint32_t)MM.menu.top << 8 | (uint32_t)MM.menu.flags << 16 | (uint32_t)(MM.flags & (MM_F_OL | MM_F_REC)) << 24);
    h = mm_mix(h, FW_DMM_FUNC | (uint32_t)FW_DMM_RANGE << 8 | (uint32_t)FW_DMM_AUTO << 16 | (uint32_t)FW_DMM_REL << 24);
    h = mm_mix(h, FW_DMM_VSEL | (uint32_t)FW_DMM_ASEL << 8 | (uint32_t)FW_DMM_HOLD << 16 | (uint32_t)FW_SET_METER << 24);
    h = mm_mix(h, FW_KEY_HILITE(0) | (uint32_t)FW_KEY_HILITE(1) << 8 | (uint32_t)FW_KEY_HILITE(2) << 16 | (uint32_t)FW_KEY_HILITE(3) << 24);
    h = mm_mix(h, FW_SET_THEME | (uint32_t)FW_SET_STYLE << 8 | (uint32_t)(FW_CONFIRM & 1) << 16 | log << 24);
    if (FW_DMM_REL == 1)
        h = mm_mix_bytes(h, (const uint8_t *)FW_DMM_REL_TEXT, 12);
    if (log && (MM.flags & MM_F_REC))                              /* the recording time in the header, in seconds */
        h = mm_mix(h, (now - MM.rec_t0) / 1000u);
    for (int y = MM_ICON_Y0; y <= MM_ICON_Y1; y++)                 /* the stock signs as they were last drawn */
        h = mm_mix_bytes(h, fb + y * 160 + MM_ICON_X0 / 2, (MM_ICON_X1 - MM_ICON_X0 + 1) / 2);
    return h;
}

uint8_t *meter_render(uint8_t *fb)
{
    uint32_t now = FW_MS, sig;
    unsigned fl;
    if (!ui_magic() || fb != FW_FB || !meter_on())               /* nothing of ours: the stock firmware as it is */
        return fb;
    mm_ready();
    fl = MM.flags;
    MM.flags = (uint8_t)(fl & ~(MM_F_FAST | MM_F_QUIET));
    if (!(fl & MM_F_SHOWN) || FW_MENU_CUR != 7 || FW_POPUP_ON == 1 || FW_POPUP_MS || (FW_CONFIRM & 1) || now - MM.frame_ms > MM_FRAME_MS)
        return fb;                                /* a frame as before: the stock renderer, then meter_draw over all of it (or not) */
    fw_dmm_alive();
    fw_menu_showhide(1);                          /* (FUN_0803E05C: the display task hides the soft keys when the Menu Time is over, the stock
                                                   * renderer shows them again in the same pass - without that F1..F4 are dead from then on) */
    if (now - MM.icon_ms >= MM_ICON_MS) {
        /* The stock header's slate in the rectangle and the two signs on it, as the stock renderer leaves
         * it, then our header's colour. Not on every pass: the battery routine is the firmware's battery
         * watch, and it counts its calls (200 samples to a level; 400 calls from "empty" to switching
         * off). The stock firmware calls it once per pass of this mode: about every 200 ms. */
        MM.icon_ms = now;
        menu_fill(fb, MM_ICON_X0, MM_ICON_Y0, MM_ICON_X1 - MM_ICON_X0 + 1, MM_ICON_Y1 - MM_ICON_Y0 + 1, MM_C_STOCK);
        FW_ICON_USB_DRAW = 1;
        FW_ICON_BAT_DRAW = 1;
        fw_icon_usb(fb);
        fw_icon_bat(fb);
        mm_icon_tint(fb);
    }
    sig = mm_sig(fb, now);
    MM.frame_ms = now;
    MM.sig_new = sig;
    MM.flags |= sig == MM.sig && now - MM.paint_ms < MM_BEAT_MS ? MM_F_FAST | MM_F_QUIET : MM_F_FAST;
    return 0;
}

int meter_quiet(void)
{
    if (!meter_on() || !mm_ok() || !(MM.flags & MM_F_QUIET))
        return 0;
    MM.flags &= (uint8_t)~MM_F_QUIET;             /* (for this frame only) */
    return 1;
}

void meter_away(void)
{
    if (FW_USB_HID == 1 && !FW_FACTORY_MENU && mm_ok())       /* (as a USB drive and in the factory state the block is left alone: MM_FRAME_MS) */
        MM.flags &= (uint8_t)~MM_F_SHOWN;
}

int meter_draw(uint8_t *fb)
{
    /* the stock popups that are shown here, each with its lines (FUN_0801B044): the F2 confirmation of
     * the current input, "Low Battery", "Shutdown...", "Multimeter is initializing..." */
    static const uint8_t pop[4][4] = {{0x1A, 0xAF, 0xB0, 0xB1}, {0x1B, 0xB2, 0, 0}, {0x12, 0xA7, 0, 0}, {0x13, 0xA8, 0, 0}};
    const uint8_t *banner = 0;
    if (!meter_on())
        return 0;
    mm_ready();
    if (FW_POPUP_ON == 1)
        for (unsigned k = 0; k < 4; k++)
            if (pop[k][0] == FW_POPUP_ID)
                banner = pop[k] + 1;
    if (FW_MENU_CUR != 7 || (FW_POPUP_ON == 1 && !banner)) {
        MM.flags &= (uint8_t)~MM_F_SHOWN;         /* another menu, or a popup that is the stock firmware's to show: its screen, as it is */
        return 0;
    }
    MM.frame_ms = FW_MS;
    if (MM.flags & MM_F_FAST) {                   /* painted because it has changed: this is what the display shows from here on */
        MM.sig = MM.sig_new;
        MM.paint_ms = MM.frame_ms;
    } else {                                      /* painted over the stock renderer's frame: the next pass may be the first without it, */
        MM.paint_ms = MM.frame_ms - MM_BEAT_MS;   /* and paints once more (its number is taken there) */
        MM.icon_ms = MM.frame_ms;                 /* (the stock renderer has just drawn the signs) */
    }
    MM.flags |= MM_F_SHOWN;
    mm_screen(fb, banner);
    if ((MM.menu.flags & MENU_OPEN) && FW_MS - MM.tick_ms <= MM_AWAY_MS)     /* (not a list that was left open when the multimeter was) */
        sm_draw_menu(&MM.menu, &MM_MENU, fb);
    return 1;
}
