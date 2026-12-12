/* The multimeter screen with statistics (step 3 of the UI rework). Host test: fw/test/test_ui.c
 * section 28.
 *
 * What is on screen. With "Meter screen" = New (the System list; FW_SET_METER) the display task's
 * frame is painted over in multimeter mode, every frame and every pixel, before it is flushed:
 *   header    function, AUTO / MAN, the range, HOLD, and while "Log to file" is on a red square
 *             with the recording time; the stock USB and battery icons stay where they are
 *   reading   the stock firmware's own text in its own 40 x 70 digits (FW_DMM_DIGITS), leading
 *             zeros blanked - or, with a sensor (fw/sensor.c: a thermocouple, a clamp / shunt), its
 *             value, with the meter's own reading and the sensor's setting small at the left (or the
 *             function the sensor needs) and its tag in the header; beside it the unit, DC / AC, REL,
 *             and one secondary value: the charge in the DC current functions, else the REL reference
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
 * flags = OL and / or hold if the interval had any. With a sensor the head line names it, the values
 * are in its unit (C F K, A) and two more columns, raw,raw_unit, hold the meter's own last reading of
 * the interval in V (mm_log_head, mm_log_row). With Meter screen = Stock the logger of before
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
 * Memory. Two blocks, each with a head word and an end word that are checked on every use; if either
 * is wrong (first use; a stack overflow from above; the drive) the block is set up again and its
 * numbers start from nothing, and its fields are put in range before they are used as an index.
 *   MM, the reading, the statistics, the log row and the list: about 250 bytes in RAM2 (fw/ram2.h),
 *     so they go on while the scope is a USB drive (the user, 2026-12-04). An exception to RAM2's
 *     rule (link.ld): the display hooks read it; its two words make damage a fresh start.
 *   MT, the trend: 240 columns, about 2 KB, in the sector buffer of the USB drive (FW_MSC_BUF), which
 *     no stock code touches while the scope is the command device. While it is a drive the PC has
 *     the buffer: the trend pauses (the screen says so) and starts again afterwards.
 * The options (log interval, trend span) are in the spare settings byte, so the stock firmware
 * remembers them with its own settings; its bit 0x10 was the old Thermocouple K switch
 * (meter_sensor_migrate). The sensor's settings are in 1:/METER.TXT (fw/sensor.c, decode_ui.c).
 *
 * The PC. `:DECode? M` (decode_ui.c) answers with the multimeter in one line: meter_reply gives its
 * words, and meter_count counts the readings of the chip for it, with either screen.
 */
#include <stddef.h>
#include <stdint.h>
#include "fw_api.h"
#include "fw_port.h"
#include "keypad.h"
#include "menu.h"
#include "meter.h"
#include "ram2.h"
#include "scope_lists.h"
#include "sensor.h"
#include "strip.h"
#include "strips.h"

void *memset(void *d, int c, unsigned n);         /* decode_ui.c */

#define MM_MAGIC       0x4D455437u                /* bump when the block changes layout */
#define MT_MAGIC       0x4D545231u                /* the trend block */
#define MM_GUARD       0x31544D45u
#define MM_COLS        240                        /* trend columns = pixels of the plot */
#define MM_SETTLE      2                          /* readings left out after a new function */
#define MM_GAP_MS      2000u                      /* charge: two readings further apart are not joined */
#define MM_SAVE_MAX_MS 3000u                      /* a Save press longer than this was the stock screenshot */
#define MM_BEEP_MS     100u                       /* the alarm's beep, once a second */
#define MM_AWAY_MS     30000u                     /* no meter_tick for this long: the scope was elsewhere (a mode, its leaving, sets
                                                   * MM.left: meter_away). Not 1 s as it was: one pass of the main loop can take
                                                   * that long without the multimeter being left - a screenshot over USB about 5.5 s,
                                                   * a settings file written - and closed the METER list (the user, 2026-12-04) */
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
    int64_t  last;                                /* the last valid reading */
    int64_t  raw_last;                            /* ... the meter's own (the charge counter joins two: the current, also with a sensor) */
    int64_t  charge;                              /* DC current: nA x ms since the function was selected */
    int64_t  l_min, l_max, l_sum;                 /* the log row that is being collected */
    int64_t  l_raw;                               /* ... with a sensor: the meter's own last valid reading of its interval (nV) */
    uint32_t n_sum;                               /* readings in sum: n, until sum had to be halved to stay in 64 bits */
    uint32_t last_ms;                             /* FW_MS of the last valid reading */
    uint32_t l_n;
    uint32_t l_t0;                                /* FW_MS at which the row's interval began */
    uint32_t rec_t0;                              /* FW_MS at which the recording began */
    uint32_t key_ms;                              /* FW_MS of the last key of ours */
    uint32_t latch_ms;                            /* FW_MS at which the key scan's latch last changed */
    uint32_t tick_ms;                             /* FW_MS of the last meter_tick */
    uint8_t  func, sub;                           /* what the numbers belong to: FW_DMM_FUNC, and V / mV, A / mA, REL */
    uint8_t  base, dec;                           /* the last valid reading's unit (MM_V ..), decimals */
    int8_t   pfx;                                 /* ... and prefix exponent: the numbers are printed like it */
    uint8_t  flags;                               /* MM_F_* */
    uint8_t  skip;                                /* readings still to be left out */
    uint8_t  l_flags;                             /* MM_L_*: what the row's interval saw */
    uint8_t  latch;                               /* the key scan's latch on the last pass */
    uint8_t  iv;                                  /* the log interval the log's head line was made with */
    uint8_t  hdr;                                 /* ... and its sensor (mm_hdr_id): 0x80 = the two raw columns */
    char     l_unit[5];                           /* the row's unit (mm_out_unit when its readings came: a change of it ends the row first) */
    uint8_t  left;                                /* the multimeter was left since the last meter_tick (meter_away) */
    uint8_t  alarm;                               /* the limit alarm: 0, 1 = the last reading above the high limit, 2 = below the low */
    uint8_t  hv;                                  /* the high-voltage warning: 1 = on (mm_hv_take; shown while sen.hv: MM_HV) */
    uint8_t  buzz;                                /* the second (FW_MS / 1000, low byte) of the alarm's last beep */
    uint8_t  kb;                                  /* the arrow the last sample saw down (meter_keys_poll), 0x80: not yet taken */
    uint8_t  tap;                                 /* an arrow that came and went between two looks of meter_tick: taken next */
    menu_state_t menu;                            /* the METER list */
    char     val[10];                             /* the reading on screen: the firmware's text, frozen while hold is on */
    char     unit[8];
    char     line[72];                            /* scratch: a line of the log */
    uint32_t sig;                                 /* what the screen showed when it was last painted, as one number (mm_sig) */
    uint32_t sig_new;                             /* ... and what it is to show now, from meter_render to meter_draw */
    uint32_t frame_ms;                            /* FW_MS of the last display pass that was the meter screen's */
    uint32_t paint_ms;                            /* FW_MS of the last pass that painted and sent it */
    uint32_t icon_ms;                             /* FW_MS at which the stock USB and battery signs were last drawn */
    uint32_t guard;                               /* the end of what is used: the stock stack is above */
};

static RAM2 struct mm_block mm_blk;
#define MM mm_blk
_Static_assert(offsetof(struct mm_block, guard) + 8 >= sizeof(struct mm_block), "the meter block");

/* The trend, in the drive's sector buffer (0x2000E8D4), 4 bytes in. It ends about 2 KB up: the rest of
 * the buffer, below the stock stack, is free while the scope is the command device. */
struct mm_trend {
    uint32_t magic;
    uint32_t t_t0;                                /* FW_MS at which the newest column began */
    uint8_t  t_head;                              /* the newest column */
    uint8_t  span;                                /* the span the columns were made with */
    struct mm_col col[MM_COLS];
    uint32_t guard;
};
#define MT (*(struct mm_trend *)(void *)(FW_MSC_BUF + 4))
_Static_assert(sizeof(struct mm_trend) + 4 <= 2048 && offsetof(struct mm_trend, guard) + 4 == sizeof(struct mm_trend), "the trend block");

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

/* trend span: 0 = 4 min, 1 = 10 min (the default), 2 = 1 h, 3 = 8 h - two bits, as stored since step 3 -
 * and 4 = 1 min, the option byte's bit 5 (the user, 2026-12-04) */
static unsigned mm_span(void)
{
    unsigned o = mm_opts();
    return o & 0x20u ? 4u : (o >> 2 & 3u) ^ 1u;
}

/* The options' bit 0x10 was "Thermocouple K" (a line beside the DC mV reading, cold junction 25 C) until the
 * sensors came: at the first start without a settings file (decode_ui.c) it becomes Sensor = thermocouple K,
 * 25 C, in C, written to the file, and the bit is free again. */
void meter_sensor_migrate(void)
{
    unsigned o = mm_opts();
    if (FW_SET_METER == 1 || !(o & 0x10u))
        return;
    mm_set_opts(o & ~0x10u);
    sen_defaults(&sen);
    sen.kind = SEN_TC;
    sen_gen++;
    sen_changed(2);
}

static const uint32_t MM_IV_MS[3] = {1000, 10000, 60000};
static const uint32_t MM_COL_MS[5] = {1000, 2500, 15000, 120000, 250};    /* x 240 columns = the span */
static const char *const MM_SPAN[5] = {"4 min", "10 min", "1 h", "8 h", "1 min"};

int meter_on(void)
{
    return FW_MODE == 2 && FW_SET_METER != 1 && !FW_FACTORY_MENU;   /* (as a USB drive too: the trend pauses, MT) */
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

/* base units; MM_T, a temperature, comes from a thermocouple or an RTD (fw/sensor.c): m degrees of the sensor's unit;
 * MM_U, Scale's m x + b or 4-20 mA's percent: micro-units of its own unit (sen.su, "%"); MM_DB: m dB (dBm or dBV) */
enum { MM_V, MM_A, MM_OHM, MM_F, MM_T, MM_U, MM_DB, MM_BASES };
static const int8_t MM_E[MM_BASES] = {-9, -9, -3, -13, -3, -6, -3};  /* the scale: nV, nA, mOhm, 0.1 pF, m degree, micro-unit, m dB */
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
    int e = pfx - (int)dec - MM_E[base < MM_BASES ? base : 0u];  /* the last digit shown is 10^e of the scale */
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

/* ---- the function, its range and full scale ----------------------------------------------------- */

/* The function f is what the sensor needs (fw/sensor.c): a thermocouple DC mV (the mV input of DC volts: its
 * 200 mV range resolves 1 uV), a clamp or shunt AC or DC volts, V or mV; Scale any; an RTD resistance, dB AC volts,
 * 4-20 mA DC current. */
static int mm_fits(unsigned f)
{
    sen_ready();
    switch (sen.kind) {
    case SEN_TC:
        return f == 2 && FW_DMM_VSEL != 1;
    case SEN_CLAMP:
        return f == 1 || f == 2;
    case SEN_SCALE:
        return f - 1u < 8u;
    case SEN_RTD:
        return f == 5;
    case SEN_DB:
        return f == 1;
    case SEN_LOOP:
        return f == 7;
    }
    return 0;
}

static unsigned mm_sub(unsigned f)                /* what else makes the readings another quantity */
{
    unsigned s = f == 1 || f == 2 ? FW_DMM_VSEL : f == 6 || f == 7 ? FW_DMM_ASEL : 0u;
    s = (s & 7u) | (FW_DMM_REL == 1 ? 8u : 0u);
    return mm_fits(f) ? s | 0x80u | (sen_gen & 7u) << 4 : s;      /* a sensor that applies, and its settings (fw/sensor.c sen_gen) */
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
    int e = -MM_E[base < MM_BASES ? base : 0u];
    for (; lab[i] >= '0' && lab[i] <= '9' && i < 4; i++)
        n = n * 10u + (unsigned)(lab[i] - '0');
    e += lab[i] == 'm' ? -3 : lab[i] == 'u' ? -6 : lab[i] == 'n' ? -9 : lab[i] == 'k' ? 3 : lab[i] == 'M' ? 6 : 0;
    *num = n;
    return (int64_t)n * mm_p10(e < 0 ? 0u : e > 9 ? 9u : (unsigned)e);
}

/* ---- the sensor: the chip's reading -> the sensor's quantity ------------------------------------------ */

enum { SQ_RAW,                                    /* no sensor (or the reading is no number): the reading as it is */
       SQ_OK,                                     /* out = the sensor's quantity */
       SQ_OL,                                     /* an overload, or outside what the sensor can be: OL */
       SQ_FUNC };                                 /* a sensor, but the meter is in a function it does not fit: the reading as it is */

/* A thermocouple: the temperature (MM_T, m degrees of the unit, shown with one decimal). A clamp or shunt: the
 * current (MM_A, nA = nV x 10^6 / uV per A), in A from 1 A up, else mA, with four significant digits (at most
 * three decimals); 100 000 A and more is OL. */
static int mm_sensor(const struct mm_rd *raw, int kind, unsigned f, struct mm_rd *out)
{
    int64_t a, q;
    int32_t mc;
    unsigned d = 1, need = sen.kind == SEN_RTD ? MM_OHM : sen.kind == SEN_LOOP ? MM_A : MM_V;
    *out = *raw;
    if (sen.kind == SEN_OFF)
        return SQ_RAW;
    if (!mm_fits(f) || (kind == MM_OK && raw->base != need && sen.kind != SEN_SCALE))
        return SQ_FUNC;
    if (kind == MM_OL)
        return SQ_OL;
    if (kind != MM_OK)
        return SQ_RAW;
    out->pfx = 0;
    if (sen.kind == SEN_SCALE || sen.kind == SEN_LOOP) {      /* m x + b of the reading in V, A, Ohm or F; a loop's % (fw/sensor.c) */
        out->base = MM_U;
        return (sen.kind == SEN_SCALE ? sen_scaled(raw->v, MM_E[raw->base], raw->pfx - raw->dec, &out->v, &out->dec)
                                      : sen_loop(raw->v, raw->pfx - raw->dec, &out->v, &out->dec)) ? SQ_OK : SQ_OL;
    }
    if (sen.kind == SEN_DB) {                     /* 0.01 dB (m dB inside) */
        if (!sen_db(raw->v, sen.ref, &mc))
            return SQ_OL;
        out->v = mc;
        out->base = MM_DB;
        out->dec = 2;
        return SQ_OK;
    }
    if (sen.kind == SEN_TC || sen.kind == SEN_RTD) {
        a = mm_div(raw->v, 1000);                 /* nV -> uV (a thermocouple) */
        if (sen.kind == SEN_RTD ? !sen_rtd_temp(sen.rtd, raw->v, &mc)
                                : a > 1000000 || a < -1000000 || !sen_tc_temp(sen.tc, (int32_t)a, sen.cj, &mc))
            return SQ_OL;
        out->v = sen_temp_out(mc, sen.tunit);
        out->base = MM_T;
        out->pfx = 0;
        out->dec = 1;
        return SQ_OK;
    }
    a = mm_div(raw->v * 1000000, sen.uva);       /* (|v| <= 10^12 nV: the product stays in 63 bits) */
    q = a < 0 ? -a : a;
    if (q >= 100000000000000ll)
        return SQ_OL;
    out->v = a;
    out->base = MM_A;
    out->pfx = (int8_t)(q >= 1000000000 ? 0 : -3);
    for (q = mm_div(q, q >= 1000000000 ? 1000000000u : 1000000u); q >= 10 && d < 4; q /= 10)
        d++;                                      /* the digits in front of the point */
    out->dec = (uint8_t)(4u - d);
    return SQ_OK;
}

static unsigned mm_qbase(void)                    /* the base the numbers are in: the sensor's while it applies */
{
    static const uint8_t q[SEN_KINDS] = {MM_V, MM_T, MM_A, MM_U, MM_T, MM_DB, MM_U};
    if (mm_fits(MM.func))
        return q[sen.kind];
    return mm_fbase(MM.func);
}

/* ---- the block: set up, and in range ---------------------------------------------------------- */

static int mt_ok(void)                            /* the trend block is there: the scope is the command device, the words are ours */
{
    return FW_USB_HID == 1 && MT.magic == MT_MAGIC && MT.guard == MM_GUARD && MT.t_head < MM_COLS;
}

static void mm_trend_clear(void)                  /* the trend starts again (nothing while the PC has the buffer) */
{
    if (FW_USB_HID != 1)
        return;
    for (unsigned k = 0; k < MM_COLS; k++) {
        MT.col[k].lo = 1;
        MT.col[k].hi = 0;
    }
    MT.t_head = 0;
    MT.t_t0 = FW_MS;
    MT.span = (uint8_t)mm_span();
    MT.magic = MT_MAGIC;
    MT.guard = MM_GUARD;
}

static void mm_clear(void)                        /* MIN / AVG / MAX / n, the charge and the trend start again */
{
    MM.n = MM.n_sum = 0;
    MM.hv = 0;
    MM.min = MM.max = MM.sum = MM.charge = 0;
    MM.flags &= (uint8_t)~(MM_F_LASTOK | MM_F_OL);
    mm_trend_clear();
}

/* The METER list's rows: with no sensor, the alarm off and the voltage warning off the first MR_ROWS in this order; a
 * sensor's own rows come after Sensor, the limits' after Limit alarm, the warning's thresholds after it (mm_row_id) */
enum { MR_RESET, MR_SENSOR, MR_ALARM, MR_HV, MR_LOG, MR_IV, MR_SPAN, MR_SCREEN, MR_K_RANGE, MR_K_AUTO, MR_K_REL, MR_K_HOLD, MR_K_LOG, MR_ROWS,
       MR_TC_TYPE = MR_ROWS, MR_TC_CJ, MR_TC_UNIT, MR_CL_FACTOR, MR_SC_M, MR_SC_B, MR_SC_UNIT, MR_HI, MR_SET_HI, MR_LO, MR_SET_LO,
       MR_RTD_TYPE, MR_DB_REF, MR_LOOP_0, MR_LOOP_100, MR_LOOP_LO, MR_LOOP_HI, MR_HV_DC, MR_HV_AC, MR_IDS };
#define MM_HV (MM.hv && sen.hv)                   /* the high-voltage warning is shown */
static const menu_def_t *mm_menu(void);
static unsigned mm_rows(int alarm);
static char *mm_unit_text(char *p, int pfx, unsigned base);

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
    if (!mt_ok())                                 /* (first use, or back from being a drive: the trend starts again) */
        mm_trend_clear();
    if ((MM.menu.flags & ~MENU_OPEN) || MM.menu.sel >= MR_ROWS + mm_rows(0) + mm_rows(1) + mm_rows(2) || MM.menu.top > MM.menu.sel ||   /* (not mm_menu: */
        MM.menu.sel - MM.menu.top >= MENU_VISIBLE_ROWS) {     /* its def is the MULTIMETER list's in scope mode) */
        MM.menu.flags = 0;
        MM.menu.sel = MM.menu.top = 0;
    }
    if (MM.base >= MM_BASES)
        MM.base = MM_V;
    if (MM.dec > 6)
        MM.dec = 0;
    if (MM.pfx < -12 || MM.pfx > 6)
        MM.pfx = 0;
    if (MM.skip > MM_SETTLE)
        MM.skip = MM_SETTLE;
    MM.val[sizeof MM.val - 1] = 0;
    MM.unit[sizeof MM.unit - 1] = 0;
    MM.l_unit[sizeof MM.l_unit - 1] = 0;
}

/* ---- the session log ---------------------------------------------------------------------------- */

/* A value outside the screen (the log's rows, the reply to the PC): in V, A, Ohm or nF whatever the
 * range was, the integer scale printed exactly */
static const uint16_t MM_OUT_DIV[MM_BASES] = {1000, 1000, 1, 1, 1, 1, 1};   /* nV -> uV, nA -> uA, mOhm, 0.1 pF, m degree, micro-unit, m dB */
static const uint8_t MM_OUT_DEC[MM_BASES] = {6, 6, 3, 4, 3, 6, 3};          /* ... with this many decimals */
static const uint16_t MM_TR_DIV[MM_BASES] = {1000, 1000, 100, 100, 10, 1000, 10}; /* the trend's unit in the scale */

static unsigned mm_tr_div(unsigned b)             /* ... a clamp's current: 0.1 mA (in uA 32 bits end at 2147 A) */
{
    return b == MM_A && sen.kind == SEN_CLAMP && mm_fits(MM.func) ? 100000u : MM_TR_DIV[b < MM_BASES ? b : 0u];
}

/* The exponent of a value's scale in the limits' unit: the base unit, nF for a capacitance */
static int mm_lim_e(unsigned b)
{
    return MM_E[b < MM_BASES ? b : 0u] + (b == MM_F ? 9 : 0);
}

static const char *mm_out_unit(unsigned b)        /* the unit of those values: V A Ohm nF, C F K, or Scale's own */
{
    static const char *const un[MM_T] = {"V", "A", "Ohm", "nF"};
    static const char *const tu[3] = {"C", "F", "K"};
    if (b == MM_DB)
        return sen.ref == 5 ? "dBV" : "dBm";
    return b == MM_U ? sen.kind == SEN_LOOP && !sen.su[0] ? "%" : sen.su : b == MM_T ? tu[sen.tunit <= TU_K ? sen.tunit : 0] : un[b < MM_T ? b : 0];
}

/* A 4-20 mA loop with the currents 4 and 20 mA: 1 below 3.6 mA (a broken wire, a fault), 2 above 21 mA (NAMUR NE43),
 * from the meter's own last valid current in DC A (nA); 0 otherwise */
static int mm_loop_fault(void)
{
    if (sen.kind != SEN_LOOP || sen.ma0 != 4000u || sen.ma100 != 20000u || FW_DMM_FUNC != 7 || !MM.n || !(MM.flags & MM_F_LASTOK))
        return 0;
    return MM.raw_last < 3600000 ? 1 : MM.raw_last > 21000000 ? 2 : 0;
}

/* Each sensor's name in a note, its tag (the thermocouple's, RTD's and dB's are made), and the function it needs */
static const char *const MM_NAME[SEN_KINDS] = {"", "Thermocouple", "Clamp", "Scale", "RTD", "dB", "4-20 mA"};
static const char *const MM_TAG[SEN_KINDS] = {"", "TC ", "CLAMP", "SCALE", "", "", "4-20"};
static const char *const MM_NEED[SEN_KINDS] = {"", "DC mV", "V or mV", "", "Ohm", "AC V", "DC A"};

/* dB's reference: "dBm 600 Ohm" .. "dBV" */
static const char *mm_db_text(void)
{
    static const char *const r[6] = {"dBm 600 Ohm", "dBm 50 Ohm", "dBm 75 Ohm", "dBm 8 Ohm", "dBm 4 Ohm", "dBV"};
    return r[sen.ref < 6 ? sen.ref : 0];
}

/* Scale's m x + b as text: "2x + 0", "6250x - 25" (sen.m and sen.b as given: 30 characters at most) */
static char *mm_scale_text(char *p)
{
    p = mm_cpy(mm_cpy(p, sen.m), sen.b[0] == '-' ? "x - " : "x + ");
    return mm_cpy(p, sen.b + (sen.b[0] == '-'));
}

/* What the log's head line says about a sensor: 0 = none applies, else 0x80 and its settings' count */
static unsigned mm_hdr_id(void)
{
    return mm_fits(MM.func) ? 0x80u | (sen_gen & 0x7Fu) : 0u;
}

/* The head line (between dmm_log_begin and dmm_log_end) for the rows of id (mm_hdr_id): with a sensor it names
 * the sensor (as it is set now), and the rows get the meter's own reading as two more columns */
/* s behind p in the log's line (MM.line): a full buffer goes to the file first (between dmm_log_begin and _end) */
static char *mm_lapp(char *p, const char *s)
{
    for (; *s; *p++ = *s++)
        if (p >= MM.line + sizeof MM.line - 1) {
            *p = 0;
            dmm_log_str(MM.line);
            p = MM.line;
        }
    *p = 0;
    return p;
}

static void mm_log_head(unsigned id)
{
    char *p = mm_cpy(MM.line, "# DMM log, one row per ");
    unsigned iv = mm_iv();
    p = mm_put_uint(p, MM_IV_MS[iv] / 1000u);
    p = mm_cpy(p, " s");
    if (id && sen.kind == SEN_TC) {               /* (the row of a sensor just switched off: its columns, no name) */
        p = mm_cpy(p, ", thermocouple ");
        *p++ = "KJTEN"[sen.tc < TC_TYPES ? sen.tc : 0];
        p = mm_put_uint(mm_cpy(p, ", cold junction "), sen.cj);
        p = mm_cpy(p, " C");
    } else if (id && sen.kind == SEN_CLAMP) {
        p = mm_cpy(sen_factor_text(mm_cpy(p, ", clamp "), sen.uva), " mV/A");
    } else if (id && sen.kind == SEN_RTD) {
        p = mm_cpy(p, sen.rtd ? ", RTD PT1000" : ", RTD PT100");
    } else if (id && sen.kind == SEN_DB) {
        p = mm_cpy(mm_cpy(p, ", "), mm_db_text());
    } else if (id && sen.kind == SEN_LOOP) {
        p = mm_cpy(sen_factor_text(mm_cpy(sen_factor_text(mm_cpy(p, ", 4-20 mA "), sen.ma0), " .. "), sen.ma100), " mA");
    } else if (id && sen.kind == SEN_SCALE) {       /* (up to 80 characters: in pieces) */
        p = mm_lapp(mm_lapp(mm_lapp(mm_lapp(p, ", scale "), sen.m), sen.b[0] == '-' ? "x - " : "x + "), sen.b + (sen.b[0] == '-'));
        p = mm_lapp(mm_lapp(p, " "), sen.su);
    }
    mm_lapp(p, "\r\n");
    dmm_log_str(MM.line);
    dmm_log_str(id ? "t_s,function,n,min,max,avg,unit,flags,raw,raw_unit\r\n" : "t_s,function,n,min,max,avg,unit,flags\r\n");
    MM.iv = (uint8_t)iv;
    MM.hdr = (uint8_t)id;
    MM.flags |= MM_F_HDR;
}

/* The row that was collected, for the time t_s; the next one starts empty. Without a file (an
 * error, which the header then shows) the row is dropped. old: the row of a quantity that has just ended (another
 * function or sensor): in its own unit, under the head line it was collected under. */
static __attribute__((noinline)) void mm_log_row(uint32_t t_s, int old)
{
    static const char *const fn[9] = {"?", "ACV", "DCV", "Diode", "C", "R", "ACA", "DCA", "Cont"};
    const uint16_t *div = MM_OUT_DIV;
    const uint8_t *dec = MM_OUT_DEC;
    unsigned b = MM.l_n ? MM.base : mm_qbase();   /* (the readings' own unit: a row is all of one quantity) */
    char t[24], *p = MM.line;
    int r = dmm_log_begin();
    if (r) {
        if (old && r == 2)
            ;                                     /* (the file opened again for the old row - the settings file's write closed it: the
                                                   * row goes under the head line above it, which is its own; the next one gets the new) */
        else if (r == 2 || !(MM.flags & MM_F_HDR) || MM.iv != mm_iv() || (!old && MM.hdr != mm_hdr_id()))
            mm_log_head(mm_hdr_id());
        mm_put_uint(t, t_s);                      /* (a line longer than the buffer goes out in pieces: mm_lapp) */
        p = mm_lapp(mm_lapp(p, t), ",");
        p = mm_lapp(mm_lapp(p, fn[MM.func <= 8 ? MM.func : 0]), ",");
        mm_put_uint(t, MM.l_n);
        p = mm_lapp(mm_lapp(p, t), ",");
        for (unsigned k = 0; k < 3; k++) {
            if (MM.l_n) {
                mm_put_dec(t, mm_div(k == 0 ? MM.l_min : k == 1 ? MM.l_max : mm_div(MM.l_sum, MM.l_n), div[b]), dec[b]);
                p = mm_lapp(p, t);
            }
            p = mm_lapp(p, ",");
        }
        p = mm_lapp(mm_lapp(p, MM.l_n ? MM.l_unit : mm_out_unit(b)), ",");
        p = mm_lapp(p, MM.l_flags & MM_L_OL ? MM.l_flags & MM_L_HOLD ? "OL hold" : "OL" : MM.l_flags & MM_L_HOLD ? "hold" : "");
        if (MM.hdr & 0x80u) {                     /* the meter's own reading, in its function's unit (V but for Scale): written */
            unsigned fb = mm_fbase(MM.func);      /* after the row, from a buffer of its own */
            dmm_log_str(MM.line);
            p = mm_cpy(t, ",");
            if (MM.l_n)
                p = mm_put_dec(p, mm_div(MM.l_raw, div[fb]), dec[fb]);
            mm_cpy(mm_cpy(mm_cpy(p, ","), mm_out_unit(fb)), "\r\n");
            dmm_log_str(t);
        } else {
            mm_lapp(p, "\r\n");
            dmm_log_str(MM.line);
        }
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
            mm_log_head(mm_hdr_id());
            dmm_log_end(0);
        }
    }
    if (now - MM.l_t0 >= iv) {                    /* (after a main loop that stood still: one row, then on the grid again) */
        k = (now - MM.rec_t0) / iv;
        mm_log_row(k * (iv / 1000u), 0);
        MM.l_t0 = MM.rec_t0 + k * iv;
    }
}

/* ---- one sample per frame of the chip ------------------------------------------------------------ */

/* The high-voltage warning (on by default, DC 60 V and AC 30 V: METER.TXT hv, hvdc, hvac): on while the chip's reading in
 * DC V or AC V is at or above the threshold, off again below 95 % of it (no flicker at the edge); an overload in V or mV
 * turns it on (the voltage is not known then). From the chip's own reading, before any sensor: the voltage at the jacks.
 * HOLD takes no readings, so the warning stays as the last one left it; a frame with no reading changes nothing
 * (2026-12-06, from the OpenOSC comparison: analysis/openosc_2026-12-06). */
static void mm_hv_take(unsigned f, int kind, const struct mm_rd *raw)
{
    int64_t v, t;
    if (!sen.hv || (f != 1 && f != 2)) {
        MM.hv = 0;
        return;
    }
    if (kind == MM_OL) {
        MM.hv = 1;
        return;
    }
    if (kind != MM_OK)
        return;
    v = raw->v < 0 ? -raw->v : raw->v;            /* nV */
    t = (int64_t)(f == 2 ? sen.hvdc : sen.hvac) * 1000000000;
    if (MM.hv)
        t = t / 20 * 19;
    MM.hv = (uint8_t)(v >= t);
}

static void mm_sample(uint32_t now)
{
    struct mm_rd raw, r;
    struct mm_col *col;
    unsigned f = FW_DMM_FUNC, sub = mm_sub(f);
    int kind;
    int32_t tv;
    if (f != MM.func || sub != MM.sub) {          /* another quantity: what was collected for the log goes out under its own name */
        if ((MM.flags & MM_F_REC) && (MM.l_n || MM.l_flags))
            mm_log_row((now - MM.rec_t0) / 1000u, 1);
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
    kind = mm_parse(FW_DMM_VALUE, FW_DMM_UNIT, &raw);
    mm_hv_take(f, kind, &raw);                    /* (the voltage at the jacks: before any sensor) */
    if (mm_sensor(&raw, kind, f, &r) == SQ_OL)    /* (with a sensor: its quantity from here on) */
        kind = MM_OL;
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
    if (f == 7 && (MM.flags & MM_F_LASTOK) && now - MM.last_ms <= MM_GAP_MS)       /* (the meter's own current, nA: a */
        MM.charge += (MM.raw_last + raw.v) * (int64_t)(now - MM.last_ms) / 2;    /* sensor's % or scale is no charge) */
    MM.last = r.v;
    MM.raw_last = raw.v;
    MM.last_ms = now;
    MM.flags |= MM_F_LASTOK;

    r.v = mm_div(r.v, mm_tr_div(r.base));         /* the trend: uV, uA, 0.1 Ohm, 10 pF, 0.01 degree, a clamp's 0.1 mA in 32 bits */
    tv = r.v > INT32_MAX ? INT32_MAX : r.v < -INT32_MAX ? -INT32_MAX : (int32_t)r.v;
    col = mt_ok() ? &MT.col[MT.t_head] : 0;       /* (no trend while the scope is a drive) */
    if (col && col->lo > col->hi)
        col->lo = col->hi = tv;
    if (col && tv < col->lo)
        col->lo = tv;
    if (col && tv > col->hi)
        col->hi = tv;

    if (!(MM.flags & MM_F_REC))                   /* the row of the log is only collected while a recording runs */
        return;
    r.v = MM.last;
    MM.l_raw = raw.v;
    mm_cpy(MM.l_unit, mm_out_unit(MM.base));      /* (the row's unit: a change of it ends the row first, which is written in it) */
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

/* The alarm: its state from the last valid reading as the screen shows it (OL, none yet: none); and once a second a
 * beep, the buzzer (FPGA 0xAB, as the stock key click) on for MM_BEEP_MS and off again in this call - whatever the
 * passes after it do, it is never left on (MM.buzz: the second of the last beep) */
static void mm_alarm(uint32_t now)
{
    int e = MM.pfx - (int)MM.dec - MM_E[MM.base < MM_BASES ? MM.base : 0u];
    int64_t v = MM.last;
    uint8_t s = (uint8_t)(now / 1000u);
    if (e > 0) {                                  /* (the digits the screen shows: mm_put_val rounds the same way) */
        uint32_t d = mm_p10(e > 9 ? 9u : (unsigned)e);
        v = mm_div(v, d) * d;
    }
    MM.alarm = (uint8_t)(MM.n && !(MM.flags & MM_F_OL) ? sen_alarm(v, mm_lim_e(MM.base)) : 0);
    if (!MM.alarm || s == MM.buzz)
        return;
    MM.buzz = s;
    fw_fpga_write(0xAB, 1);
    fw_delay_ms(MM_BEEP_MS);
    fw_fpga_write(0xAB, 0);
}

/* ---- the METER list -------------------------------------------------------------------------- */

/* Which row a place of the list is: Reset statistics, Sensor, the sensor's rows (a thermocouple's three, a clamp's
 * one, Scale's three), Limit alarm, the limits' rows (Above: the high limit's two, Below: the low's, Outside: both),
 * then the rest. mm_rows: how many rows the sensor (0) or the alarm (1) adds. */
static const uint8_t MM_SROWS[SEN_KINDS][6] = {    /* each sensor's rows: their count, then their ids (an RTD's Unit is the thermocouple's; */
                                                  /* 4-20 mA's Unit is Scale's: its range is m x % + b in Scale's m, b and unit) */
    {0}, {3, MR_TC_TYPE, MR_TC_CJ, MR_TC_UNIT}, {1, MR_CL_FACTOR}, {3, MR_SC_M, MR_SC_B, MR_SC_UNIT}, {2, MR_RTD_TYPE, MR_TC_UNIT},
    {1, MR_DB_REF}, {5, MR_LOOP_LO, MR_LOOP_HI, MR_SC_UNIT, MR_LOOP_0, MR_LOOP_100}};

static unsigned mm_rows(int which)                 /* 0 the sensor's, 1 the alarm's, 2 the voltage warning's */
{
    if (which == 2)
        return sen.hv ? 2u : 0u;
    return which ? sen.alarm == AL_OUTSIDE ? 4u : sen.alarm ? 2u : 0u : MM_SROWS[sen.kind < SEN_KINDS ? sen.kind : 0][0];
}

static unsigned mm_row_id(unsigned row)
{
    unsigned s = mm_rows(0), a = mm_rows(1), h = mm_rows(2);
    if (row <= MR_SENSOR)
        return row;
    if ((row -= 2u) < s)
        return MM_SROWS[sen.kind][1 + row];
    if ((row -= s) == 0)
        return MR_ALARM;
    if (--row < a)
        return row + (sen.alarm == AL_BELOW ? MR_LO : MR_HI);
    if ((row -= a) == 0)
        return MR_HV;
    if (--row < h)
        return MR_HV_DC + row;
    return row - h + MR_LOG;
}

static const char *mm_row_label(unsigned row)
{
    static const char *const n[MR_IDS] = {"Reset statistics", "Sensor", "Limit alarm", "Voltage warning", "Log to file", "Log interval",
                                          "Trend span", "Meter screen", "Range", "Auto range", "Relative", "Hold", "Log on / off", "  Type",
                                          "  Cold junction", "  Unit", "  Factor", "  m", "  b", "  Unit", "  High", "  High = reading", "  Low",
                                          "  Low = reading", "  Type", "  Reference", "  Low current", "  High current", "  Range low",
                                          "  Range high", "  DC above", "  AC above"};
    unsigned id = mm_row_id(row);
    return id < MR_IDS ? n[id] : "";
}

/* A limit with the unit of what is shown: "130 \1C", "1.71 V" */
static char *mm_limit_text(char *p, int hi)
{
    unsigned b = mm_qbase();
    p = mm_cpy(mm_cpy(p, hi ? sen.hi : sen.lo), " ");
    return b == MM_T ? mm_unit_text(p, 0, MM_T) : mm_cpy(p, mm_out_unit(b));
}

/* The setting a row's pad edits (sensor.h SK_*), or -1: right opens it on the rows that only showed their value; Save
 * on all of these (Factor and Cold junction keep their steps on left / right) */
static int mm_row_key(unsigned id)
{
    static const uint8_t ids[13] = {MR_SC_M, MR_SC_B, MR_SC_UNIT, MR_HI, MR_LO, MR_LOOP_0, MR_LOOP_100, MR_CL_FACTOR, MR_TC_CJ, MR_LOOP_LO,
                                    MR_LOOP_HI, MR_HV_DC, MR_HV_AC};
    static const uint8_t keys[13] = {SK_M, SK_B, SK_SUNIT, SK_HI, SK_LO, SK_MA0, SK_MA100, SK_MVA, SK_CJ, SK_LOOP_LO, SK_LOOP_HI, SK_HVDC,
                                     SK_HVAC};
    for (unsigned i = 0; i < 13; i++)
        if (ids[i] == id)
            return keys[i];
    return -1;
}

static int mm_more(char *out)                     /* " >" behind a value that right opens the pad for (when it fits) */
{
    char *e = out;
    while (*e)
        e++;
    if (e - out <= MENU_VALUE_MAX - 3)
        mm_cpy(e, " >");
    return MV_TEXT;
}

static int mm_row_value(unsigned row, char *out)
{
    static const char *const iv[3] = {"1 s", "10 s", "1 min"};
    static const char *const key[5] = {"Measure key", "Auto key", "Trigger key", "Run/Stop key", "Save key"};
    static const char *const kind[SEN_KINDS] = {"Off", "Thermocouple", "Clamp / shunt", "Scale", "RTD", "dB", "4-20 mA"};
    static const char *const type[TC_TYPES] = {"K", "J", "T", "E", "N"};
    static const char *const tu[3] = {"\1C", "\1F", "K"};
    static const char *const al[AL_MODES] = {"Off", "Above", "Below", "Outside"};
    unsigned id = mm_row_id(row);
    const char *s = "";
    switch (id) {
    case MR_RESET:
    case MR_SET_HI:
    case MR_SET_LO:
        s = ">";
        break;
    case MR_ALARM:
        s = al[sen.alarm];
        break;
    case MR_SC_M:
        mm_cpy(out, sen.m);
        return mm_more(out);
    case MR_SC_B:
        mm_cpy(out, sen.b);
        return mm_more(out);
    case MR_SC_UNIT:                              /* (4-20 mA with no unit: its %) */
        mm_cpy(out, sen.su[0] ? sen.su : sen.kind == SEN_LOOP ? "%" : "-");
        return mm_more(out);
    case MR_LOOP_LO:                              /* the range's ends: b, 100 m + b (fw/sensor.c) */
    case MR_LOOP_HI:
        sen_key_text(id == MR_LOOP_LO ? SK_LOOP_LO : SK_LOOP_HI, out);
        return mm_more(out);
    case MR_RTD_TYPE:
        s = sen.rtd ? "PT1000" : "PT100";
        break;
    case MR_DB_REF:
        s = mm_db_text();
        break;
    case MR_LOOP_0:                               /* "4 mA >": the pad (keypad.c) */
    case MR_LOOP_100:
        mm_cpy(sen_factor_text(out, id == MR_LOOP_0 ? sen.ma0 : sen.ma100), " mA");
        return mm_more(out);
    case MR_HI:                                   /* the limit in the unit of what is shown */
    case MR_LO:
        mm_limit_text(out, id == MR_HI);
        return mm_more(out);
    case MR_SENSOR:
        s = kind[sen.kind];
        break;
    case MR_LOG:
        return dmm_log_on() ? MV_ON : MV_OFF;
    case MR_HV:
        return sen.hv ? MV_ON : MV_OFF;
    case MR_HV_DC:                                /* "60 V >": right opens the pad */
    case MR_HV_AC:
        mm_cpy(mm_put_uint(out, id == MR_HV_DC ? sen.hvdc : sen.hvac), " V");
        return mm_more(out);
    case MR_IV:
        s = iv[mm_iv()];
        break;
    case MR_SPAN:
        s = MM_SPAN[mm_span()];
        break;
    case MR_SCREEN:
        s = FW_SET_METER == 1 ? "Stock" : "New";
        break;
    case MR_TC_TYPE:
        s = type[sen.tc];
        break;
    case MR_TC_CJ:                                /* "25 C" with the ring */
        mm_cpy(mm_put_uint(out, sen.cj), " \1C");
        return MV_TEXT;
    case MR_TC_UNIT:
        s = tu[sen.tunit];
        break;
    case MR_CL_FACTOR:                            /* right: the pad; left: the steps */
        mm_cpy(sen_factor_text(out, sen.uva), " mV/A");
        return mm_more(out);
    default:
        if (id >= MR_K_RANGE && id < MR_ROWS)
            s = key[id - MR_K_RANGE];
    }
    mm_cpy(out, s);
    return MV_TEXT;
}

/* The clamp's factor on the scope: 0.1, 1, 10, then 100 .. 500 in steps of 100, then 1000 mV/A (in uV/A); left = the
 * next below the factor (which the pad or the app may have set to anything), round from the lowest to 1000 (right opens
 * the pad: the user, 2026-12-06); dir > 0 = the next above, none = the factor */
static uint32_t mm_factor_step(uint32_t uva, int dir)
{
    static const uint32_t st[] = {100u, 1000u, 10000u, 100000u, 200000u, 300000u, 400000u, 500000u, 1000000u};
    unsigned i;
    if (dir > 0) {
        for (i = 0; i < sizeof st / sizeof st[0]; i++)
            if (st[i] > uva)
                return st[i];
        return uva;
    }
    for (i = sizeof st / sizeof st[0]; i--;)
        if (st[i] < uva)
            return st[i];
    return st[sizeof st / sizeof st[0] - 1];
}

/* "= reading": the last valid reading as a limit, in the base unit of what is shown (nF for a capacitance) with the
 * digits the screen shows (at most 6 decimals), no trailing zeros. 0 = none (no reading, or no limit's form). */
static int mm_set_limit(int hi)
{
    char t[24], *e;
    int d = MM.dec - MM.pfx - (MM.base == MM_F ? 9 : 0), x;
    if (!MM.n)
        return 0;
    d = d < 0 ? 0 : d > 6 ? 6 : d;
    x = mm_lim_e(MM.base) + d;                    /* the last digit, in 10^x of the scale */
    e = mm_put_dec(t, x >= 0 ? MM.last * (int64_t)mm_p10(x > 9 ? 9u : (unsigned)x) : mm_div(MM.last, mm_p10(-x > 9 ? 9u : (unsigned)-x)), (unsigned)d);
    while (d && e[-1] == '0')
        *--e = 0, d--;
    if (e[-1] == '.')
        *--e = 0;
    return sen_set_limit(hi, t);
}

static void mm_row_change(unsigned row, int dir)
{
    unsigned o = mm_opts(), v, id = mm_row_id(row);
    struct sen_set s = sen;
    if (mm_row_key(id) >= 0 && id != MR_TC_CJ && (dir > 0 || id != MR_CL_FACTOR)) {   /* the pad: the meter screen's or scope mode's list */
        if (dir > 0)
            kp_open((unsigned)mm_row_key(id), FW_MODE == 2 ? KP_METER : KP_SCOPE);
        return;
    }
    switch (id) {
    case MR_RESET:
        if (dir > 0)
            mm_clear();
        break;
    case MR_SENSOR:                               /* (round both ways; the selection stays on this row) */
        s.kind = (uint8_t)((s.kind + (dir > 0 ? 1u : SEN_KINDS - 1u)) % SEN_KINDS);
        break;
    case MR_LOG:
        dmm_log_switch();
        break;
    case MR_IV:
        v = (mm_iv() + (dir > 0 ? 1u : 2u)) % 3u;
        mm_set_opts((o & ~3u) | v);
        break;
    case MR_SPAN: {                               /* in the row's order 1 min, 4 min, 10 min, 1 h, 8 h (index 4, 0, 1, 2, 3); */
        unsigned at = (mm_span() + 1u) % 5u;      /* the trend starts again with its new columns: meter_tick */
        at = (at + (dir > 0 ? 1u : 4u)) % 5u;
        v = at ? at - 1u : 4u;
        mm_set_opts((o & ~0x2Cu) | (v == 4u ? 0x20u : (v ^ 1u) << 2));
        break;
    }
    case MR_SCREEN:                               /* to the stock screen; the way back is the row of the System list */
        FW_SET_METER = 1;
        MM.menu.flags = 0;
        break;
    case MR_TC_TYPE:
        s.tc = (uint8_t)((s.tc + (dir > 0 ? 1u : TC_TYPES - 1u)) % TC_TYPES);
        break;
    case MR_TC_CJ:                                /* 0 .. 50 C, no way round */
        if (dir > 0 ? s.cj < SEN_CJ_MAX : s.cj > 0)
            s.cj = (uint8_t)(s.cj + (dir > 0 ? 1 : -1));
        break;
    case MR_TC_UNIT:
        s.tunit = (uint8_t)((s.tunit + (dir > 0 ? 1u : 2u)) % 3u);
        break;
    case MR_CL_FACTOR:
        s.uva = mm_factor_step(s.uva, dir);
        break;
    case MR_ALARM:
        s.alarm = (uint8_t)((s.alarm + (dir > 0 ? 1u : AL_MODES - 1u)) % AL_MODES);
        break;
    case MR_HV:
        s.hv ^= 1u;
        break;
    case MR_RTD_TYPE:
        s.rtd ^= 1u;
        break;
    case MR_DB_REF:                               /* 600 / 50 / 75 / 8 / 4 Ohm, dBV, round both ways */
        s.ref = (uint8_t)((s.ref + (dir > 0 ? 1u : 5u)) % 6u);
        break;
    case MR_SET_HI:
    case MR_SET_LO:
        if (dir > 0)
            mm_set_limit(mm_row_id(row) == MR_SET_HI);   /* (a change of its own: fw/sensor.c sen_set_limit) */
        return;
    }                                             /* (m, b, the unit, the limits, the 4-20 mA points, the factor's right: the pad, above) */
    sen_set(&s, 1);                               /* (written to the file a few seconds after the last change: decode_ui.c) */
}

/* The METER list with the rows of the sensor (0 to 3) and the alarm (0, 2, 4): one table per count, in flash (keypad.c has
 * the RAM2 that a copy made anew at every use took). MM_MENU: the list with neither. */
#define MM_DEF(n) {"METER", MR_ROWS + (n), mm_row_label, mm_row_value, mm_row_change}
static const menu_def_t MM_DEFS[12] = {MM_DEF(0), MM_DEF(1), MM_DEF(2), MM_DEF(3), MM_DEF(4), MM_DEF(5), MM_DEF(6), MM_DEF(7), MM_DEF(8),
                                         MM_DEF(9), MM_DEF(10), MM_DEF(11)};
#define MM_MENU (MM_DEFS[0])

static const menu_def_t *mm_menu(void)            /* the list as the sensor and the alarm make it */
{
    sen_ready();
    unsigned n = mm_rows(0) + mm_rows(1) + mm_rows(2);   /* (the sensor's 0 .. 5, the alarm's 0, 2, 4, the warning's 0, 2) */
    return &MM_DEFS[n < 12u ? n : 0u];
}

const menu_def_t *meter_menu(void)                /* (for `:DECode? R METER`, decode_ui.c) */
{
    return mm_menu();
}

/* ---- keys ------------------------------------------------------------------------------------------ */

/* The meter screen is on the display: the multimeter's own menu (7) is current, or a System list of
 * ours stands over the screen (menu 5 current, scope_lists.c sm_dmm_key; its keys are the list's). */
static int mm_cur(void)
{
    return FW_MENU_CUR == 7 || ui_dmm_list();
}

static void mm_key(int key)                       /* an arrow, Back or Save */
{
    if ((FW_CONFIRM & 1) || FW_MENU_CUR != 7)     /* a stock confirmation waits (its key and Back are the stock firmware's), */
        return;                                   /* or the stock System menu is up, on the stock screen: no key is ours */
    MM.key_ms = FW_MS;
    if (kp_where() != KP_CLOSED) {                /* the pad: the arrows, Back and Save are its keys */
        if (kp_where() == KP_METER && (MM.menu.flags & MENU_OPEN)) {
            kp_key(key);
            return;
        }
        kp_close();
    }
    if (key == MM_KEY_SAVE) {                     /* the log switch; on a row with a pad, the pad */
        int k = (MM.menu.flags & MENU_OPEN) ? mm_row_key(mm_row_id(MM.menu.sel)) : -1;
        if (k >= 0)
            kp_open((unsigned)k, KP_METER);
        else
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
        if (MM.menu.sel + 1u < mm_menu()->nrows)
            MM.menu.sel++;
        if (MM.menu.sel >= MM.menu.top + MENU_VISIBLE_ROWS)
            MM.menu.top = (uint8_t)(MM.menu.sel - (MENU_VISIBLE_ROWS - 1));
    } else {
        mm_row_change(MM.menu.sel, key == KEY_RIGHT ? 1 : -1);
    }
}

static void mm_keys(uint32_t now)                 /* the keys of the panel, from the key scan's state */
{
    unsigned k;
    int step;
    meter_keys_poll();
    if (MM.tap) {                                 /* an arrow pressed and let go while the screen was painted */
        k = MM.tap;
        MM.tap = 0;
        mm_key((int)k);
    }
    k = FW_KEY_LATCH;
    if (k >= KEY_UP && k <= KEY_RIGHT && FW_KEY_RAW == FW_KEY_CODE(k)) {
        MM.kb = (uint8_t)k;                       /* (seen here: its release is no tap) */
        step = arrow_step((int)k);
        if (!(MM.menu.flags & MENU_OPEN)) {
            if (step == 1) {                      /* opens the list, and does nothing more however long it is held */
                mm_key((int)k);
                MM.flags |= MM_F_OPENER;
            }
        } else if (step && !(MM.flags & MM_F_OPENER)) {
            if (step == 1 || k <= KEY_DOWN || kp_where() == KP_METER)   /* held: up / down run on, right / left are one change (in the pad: all four) */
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
    if (FW_MODE == 2 && !FW_FACTORY_MENU && FW_DMM_FRAME == 1) {   /* (as a USB drive too: the meter screen goes on there) */
        FW_DMM_FRAME = 2;
        mm_seq++;
    }
}

/* What both modes do with the meter on every pass (meter_tick; meter_scope_tick, the reading on the scope screen):
 * the trend's clock, a frame of the chip as one sample, the alarm, the reading as the screen shows it. */
static __attribute__((noinline)) void mm_follow(uint32_t now, uint32_t prev, int away)
{
    uint32_t per, gone;
    unsigned span = mm_span();
    /* the trend moves on with the time, whether readings come or not, except during hold. A column
     * that got no reading while readings keep coming holds the one before it: at 1 min a column is
     * 250 ms and the chip sends a reading about every 300 ms. A pause of the chip stays a gap. */
    per = MM_COL_MS[span];
    if (FW_DMM_HOLD && mt_ok() && !away)
        MT.t_t0 += now - prev;                    /* hold pauses the trend: its clock stands (the user, 2026-12-04) */
    gone = now - MT.t_t0;
    if (!mt_ok())
        ;
    else if (span != MT.span || gone >= per * MM_COLS)
        mm_trend_clear();
    else
        for (; gone >= per; gone -= per) {
            struct mm_col *c = &MT.col[MT.t_head];
            if (c->lo > c->hi && (MM.flags & MM_F_LASTOK) && now - MM.last_ms <= MM_GAP_MS) {
                const struct mm_col *b = &MT.col[(MT.t_head + MM_COLS - 1u) % MM_COLS];
                c->lo = b->lo;
                c->hi = b->hi;
            }
            MT.t_head = (uint8_t)((MT.t_head + 1u) % MM_COLS);
            MT.col[MT.t_head].lo = 1;
            MT.col[MT.t_head].hi = 0;
            MT.t_t0 += per;
        }

    if (FW_DMM_FRAME) {                           /* the parser took a frame of the chip in this pass */
        FW_DMM_FRAME = 0;
        mm_sample(now);
    }
    mm_alarm(now);                                /* (also in Hold: the alarm off, a limit moved count at once) */
    if (FW_DMM_HOLD) {
        MM.flags &= (uint8_t)~MM_F_LASTOK;        /* (nothing is joined across a hold, however short) */
    } else {                                      /* the reading on screen follows the firmware's text */
        for (unsigned i = 0; i < sizeof MM.val - 1; i++)
            MM.val[i] = FW_DMM_VALUE[i];
        for (unsigned i = 0; i < sizeof MM.unit - 1; i++)
            MM.unit[i] = FW_DMM_UNIT[i];
    }
}

void meter_tick(void)
{
    uint32_t now = FW_MS, prev;
    int away;
    mm_ready();
    if (now < MM.tick_ms) {                       /* the tick went backwards: the scope has restarted, and the block is of the run before */
        MM.magic = 0;
        mm_ready();
    }
    away = MM.left || now - MM.tick_ms > MM_AWAY_MS;
    MM.left = 0;
    if (away || FW_MENU_CUR != 7) {
        if (now - MM.tick_ms > MM_AWAY_MS || !mm_cur())     /* (leaving cleared it already: meter_away) */
            MM.flags &= (uint8_t)~MM_F_SHOWN;     /* (and the next frame starts from the stock renderer's picture) */
        /* Not called for a while (another mode, the drive, the factory state), or the System menu is
         * up (the stock one, or a list of ours over this screen): no list of this file; and what the
         * key scan did meanwhile is not looked at afterwards. */
        MM.menu.flags = 0;
        MM.flags &= (uint8_t)~MM_F_OPENER;
        MM.latch = FW_KEY_LATCH;
        MM.latch_ms = now;
    }
    prev = MM.tick_ms;
    MM.tick_ms = now;
    if (!ui_dmm_list())                           /* (under a System list of ours the arrows are its own, paced once) */
        mm_keys(now);
    if (FW_SET_METER == 1)                        /* (the list's last row has just chosen the stock screen) */
        return;
    mm_follow(now, prev, away);
    mm_log_clock(now);
}

/* ---- the reading on the scope screen (step 38; analysis/meter_on_scope_plan.md) -------------------------------------
 * "Show on screen" (sen.scope, 1:/METER.TXT) in scope mode. The stock firmware listens to the chip in multimeter mode
 * only, and runs its step (parser and formatter, fw_dmm_step) only there. Here, on every pass while it is on:
 *   - listening: the receive interrupt is on, as the Mode key leaves it in multimeter mode (every switch to scope mode
 *     and every start turn it off); with it the stock start if the 5-minute timer has run out (the display task has
 *     switched the board off then, or it never was on since the start): exactly what entering multimeter mode does;
 *   - the timer reloaded, as the stock meter screen does on each pass: the board stays on;
 *   - the stock step, with the mode byte 2 for the length of its call (no interrupt handler reads the byte: the 1 ms
 *     tick, USART0, USART1, USB); a frame it takes is one sample of this file's numbers, as in multimeter mode.
 * Off: listening stops; the timer runs out and the stock display task switches the board off 5 min later, as after
 * leaving multimeter mode. The session log is the multimeter mode's: nothing is collected for it here. */
int meter_scope_on(void)
{
    sen_ready();
    return FW_MODE == 0 && sen.scope == 1 && !FW_FACTORY_MENU;
}

static void mm_scope_step(void)                   /* the stock step from scope mode */
{
    FW_MODE = 2;
    fw_dmm_step();
    FW_MODE = 0;
}

void meter_scope_tick(void)
{
    uint32_t now = FW_MS, prev;
    if (!meter_scope_on()) {
        if (FW_MODE == 0 && !FW_FACTORY_MENU && (FW_USART1_CTL0 & 0x20u))
            fw_usart_int_off(FW_USART1, FW_USART_RBNE);
        return;
    }
    if (!(FW_USART1_CTL0 & 0x20u)) {              /* as the Mode key enters multimeter mode (0x0801C520) */
        fw_usart_int_on(FW_USART1, FW_USART_RBNE);
        if (!FW_DMM_TIMER || !(FW_DMM_POWER & 1u)) {
            fw_dmm_alive();
            fw_dmm_start(1);
        }
    }
    fw_dmm_alive();
    mm_scope_step();
    mm_ready();
    if (now < MM.tick_ms) {                       /* (the scope has restarted: the block is of the run before) */
        MM.magic = 0;
        mm_ready();
    }
    prev = MM.tick_ms;
    MM.tick_ms = now;
    MM.flags &= (uint8_t)~(MM_F_REC | MM_F_HDR);  /* (no row of the log here; multimeter mode starts a recording afresh) */
    mm_follow(now, prev, now - prev > MM_AWAY_MS);
}

/* ---- the MULTIMETER list (scope mode; the Measure list's row "Multimeter" opens it: scope_lists.c) ----------------------
 * Show on screen, the meter's own rows - as the stock keys of multimeter mode work them - and then the METER list's
 * rows from Sensor to the alarm's, and Reset statistics. The meter's rows are greyed while Show is off: nothing listens
 * to the chip then, so nothing is known of it. */
enum { MS_SHOW, MS_FUNC, MS_INPUT, MS_RANGE, MS_HOLD, MS_REL, MS_ROWS };
enum { MSN_OFF = 1, MSN_VA, MSN_AC, MSN_HOLD, MSN_FIXED };       /* the notices of the greyed rows */
#define MS_WHY(n) (MV_GREY | (n) << 4)

const char *meter_scope_note(unsigned note)
{
    static const char *const t[6] = {"", "Show on screen is off", "Only in V and A", "Not in AC", "Not during Hold", "One range here"};
    return t[note < 6 ? note : 0];
}

int meter_scope_show(void)                        /* "Show on screen" (the Measure list's row says it) */
{
    sen_ready();
    return sen.scope == 1;
}

static unsigned ms_meter_row(unsigned row)        /* a row below the meter's own: the METER list's row */
{
    unsigned q = row - MS_ROWS, n = 3u + mm_rows(0) + mm_rows(1) + mm_rows(2);   /* Sensor, its rows, Limit alarm, its rows, Voltage
                                                                                     * warning, its rows */
    return q < n ? q + 1u : 0u;                   /* ... then Reset statistics (the METER list's row 0) */
}

/* The eight functions in the row's order, and FW_DMM_FUNC's place in it (the order is the stock soft keys': F1 V, F2 A,
 * F4 Ohm -> Cont. -> Diode -> Cap.) */
static const uint8_t MS_FN[8] = {2, 1, 7, 6, 5, 8, 3, 4};

static unsigned ms_fn_at(unsigned f)
{
    for (unsigned i = 0; i < 8; i++)
        if (MS_FN[i] == f)
            return i;
    return 0;
}

static unsigned ms_group(unsigned f)              /* 0 V, 1 A, 2 Ohm / Cont. / Diode, 3 Cap. */
{
    return f == 1 || f == 2 ? 0u : f == 6 || f == 7 ? 1u : f == 4 ? 3u : 2u;
}

static const char *ms_label(unsigned row)
{
    static const char *const n[MS_ROWS] = {"Show on screen", "Function", "Input", "Range", "Hold", "Relative"};
    return row < MS_ROWS ? n[row] : mm_row_label(ms_meter_row(row));
}

static int ms_value(unsigned row, char *out)
{
    static const char *const fn[9] = {"-", "AC V", "DC V", "Diode", "Cap.", "Ohm", "AC A", "DC A", "Cont."};
    static const char *const in[2][3] = {{"mV", "V", "V"}, {"uA", "mA", "A"}};
    unsigned f = FW_DMM_FUNC, g = ms_group(f), on = meter_scope_show() && f >= 1 && f <= 8;
    const char *r;
    if (row >= MS_ROWS)
        return mm_row_value(ms_meter_row(row), out);
    if (row == MS_SHOW)
        return meter_scope_show() ? MV_ON : MV_OFF;
    if (row == MS_HOLD || row == MS_REL) {
        int v = (row == MS_HOLD ? FW_DMM_HOLD != 0 : FW_DMM_REL == 1) ? MV_ON : MV_OFF;
        return !on ? v | MS_WHY(MSN_OFF) : row == MS_HOLD || v == MV_ON ? v : f == 1 || f == 6 ? v | MS_WHY(MSN_AC) :
               FW_DMM_HOLD ? v | MS_WHY(MSN_HOLD) : v;
    }
    mm_cpy(out, "-");
    if (!on)
        return MS_WHY(MSN_OFF);
    if (row == MS_FUNC) {
        mm_cpy(out, fn[f]);
        return MV_TEXT;
    }
    if (row == MS_INPUT) {
        if (g > 1)
            return MS_WHY(MSN_VA);
        mm_cpy(out, in[g][(g ? FW_DMM_ASEL : FW_DMM_VSEL) < 3 ? (g ? FW_DMM_ASEL : FW_DMM_VSEL) : 2]);
        return MV_TEXT;
    }
    r = mm_range(f, FW_DMM_RANGE);                /* Range: "Auto 20V", "200k Ohm"; one range in mV and mA, none in Diode / Cont. */
    if (f == 3 || f == 8 || !*r)
        return MS_WHY(MSN_FIXED);
    if ((g == 0 && FW_DMM_VSEL != 1) || (g == 1 && FW_DMM_ASEL != 2)) {
        mm_cpy(out, r);                           /* (the stock Measure key does nothing in mV and mA) */
        return MS_WHY(MSN_FIXED);
    }
    mm_cpy(mm_cpy(mm_cpy(out, FW_DMM_AUTO == 1 ? "Auto " : ""), r), f == 5 ? " Ohm" : "");
    return MV_TEXT;
}

/* The chip from one function to the next, as the stock soft keys of multimeter mode do it (menu7_sub0_key 0x08035458):
 * within V or A one SELECT turns DC <-> AC; within Ohm the SELECTs go Ohm -> Cont. -> Diode -> Ohm; another group is
 * its configuration (V and A at their own input, Ohm, Cap.; the stock click after the last two) and then the SELECTs
 * from where it starts (DC, Ohm). The stock waits between, and 500 ms at the end, as after F3 / F4; the stock step of
 * this pass's meter_scope_tick then takes the chip's new frame, and the list shows what the chip says it is now. */
static void ms_function(unsigned to)
{
    static const uint8_t cfg[4] = {0, 2, 5, 6}, at[9] = {0, 1, 0, 2, 0, 0, 1, 0, 1};   /* (each function's place in its group) */
    unsigned f = FW_DMM_FUNC, g = ms_group(to), k;
    if (f < 1 || f > 8 || to == f)
        return;
    FW_DMM_HOLD = 0;                              /* (every stock soft key ends the hold) */
    if (ms_group(f) == g) {
        k = g == 2 ? (at[to] + 3u - at[f]) % 3u : 1u;
    } else {
        fw_dmm_cmd((int)cfg[g]);
        if (g >= 2)
            fw_dmm_click();
        k = at[to];
        if (k)
            fw_delay_ms(g >= 2 ? 500 : 50);
    }
    for (; k; k--) {
        fw_dmm_cmd(8);                            /* SELECT */
        if (k > 1)
            fw_delay_ms(500);
    }
    fw_delay_ms(500);                             /* (the stock step itself runs on this pass's meter_scope_tick, from the main loop: */
}                                                 /* not here, under the key path, where its depth is not known) */

static void ms_change(unsigned row, int dir)
{
    unsigned f = FW_DMM_FUNC, g = ms_group(f);
    struct sen_set s;
    if (row >= MS_ROWS) {
        mm_row_change(ms_meter_row(row), dir);
        return;
    }
    if (row == MS_SHOW) {
        sen_ready();
        s = sen;
        s.scope ^= 1u;
        sen_set(&s, 1);                           /* (written to the file a few seconds later: decode_ui.c) */
        return;
    }
    switch (row) {
    case MS_FUNC:
        ms_function(MS_FN[(ms_fn_at(f) + (dir > 0 ? 1u : 7u)) % 8u]);
        break;
    case MS_INPUT:                                /* the stock F3: V <-> mV, A <-> mA, at the same DC / AC */
        fw_dmm_cmd(g ? FW_DMM_ASEL == 2 ? 3 : 2 : FW_DMM_VSEL == 1 ? 1 : 0);
        if (f == 1 || f == 6) {
            fw_delay_ms(50);
            fw_dmm_cmd(8);
        }
        fw_delay_ms(500);                         /* (the step: meter_scope_tick, as after Function) */
        break;
    case MS_RANGE:                                /* the stock Measure key: the next range (manual); Auto: the stock Auto key */
        fw_dmm_cmd(dir > 0 ? 11 : 14);
        break;
    case MS_HOLD:                                 /* the stock Run/Stop key: HOLD to the chip, the display holds */
        fw_dmm_cmd(9);
        FW_DMM_HOLD = !FW_DMM_HOLD;
        break;
    case MS_REL:                                  /* the stock Trigger key */
        fw_dmm_cmd(10);
        break;
    }
}

#define MS_DEF(n) {"MULTIMETER", MS_ROWS + 4 + (n), ms_label, ms_value, ms_change}
static const menu_def_t MS_DEFS[12] = {MS_DEF(0), MS_DEF(1), MS_DEF(2), MS_DEF(3), MS_DEF(4), MS_DEF(5), MS_DEF(6), MS_DEF(7), MS_DEF(8),
                                         MS_DEF(9), MS_DEF(10), MS_DEF(11)};

const menu_def_t *meter_scope_menu(void)          /* the list as the sensor and the alarm make it */
{
    sen_ready();
    unsigned n = mm_rows(0) + mm_rows(1) + mm_rows(2);
    return &MS_DEFS[n < 12u ? n : 0u];
}

int meter_scope_edit(unsigned row)                /* Save on a row of the MULTIMETER list: 1 = the pad opened for it */
{
    int k = row >= MS_ROWS ? mm_row_key(mm_row_id(ms_meter_row(row))) : -1;
    if (k < 0)
        return 0;
    kp_open((unsigned)k, KP_SCOPE);
    return 1;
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
    b = ours ? mm_qbase() : mm_fbase(0u);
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
    case MQ_SU:                                   /* (V A ohm nF, with a sensor A or the temperature's C F K) */
        if (have)
            s = b == MM_OHM ? "ohm" : mm_out_unit(b);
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

static char *mm_trip(char *p)                     /* " trip=0|1|2 hvwarn=0|1": the alarm (none, above, below) and the high-voltage */
{                                                 /* warning while the meter is on */
    p = mm_cpy(p, " trip=");
    *p++ = (char)('0' + (meter_on() && MM.alarm <= 2 ? MM.alarm : 0));
    return mm_cpy(p, meter_on() && MM_HV ? " hvwarn=1" : " hvwarn=0");
}

/* For `:DECode? S` (decode_ui.c): " fits=<0|1> val=<the sensor's value as the screen shows it | OL | -> vunit=<C F K
 * A mA | ->", from the reading on the meter screen (frozen while hold is on); fits=0 val=- outside it */
char *meter_sensor_words(char *p)
{
    struct mm_rd raw, r;
    unsigned f = FW_DMM_FUNC;
    int sq = SQ_RAW, fits = 0;
    const char *s;
    sen_ready();
    if (meter_on()) {
        mm_ready();
        fits = mm_fits(f);
        sq = mm_sensor(&raw, mm_parse(MM.val, MM.unit, &raw), f, &r);
    }
    p = mm_cpy(p, fits ? " fits=1 val=" : " fits=0 val=");
    if (sq != SQ_OK)
        return mm_trip(mm_cpy(p, sq == SQ_OL ? "OL vunit=-" : "- vunit=-"));
    p = mm_cpy(mm_put_val(p, r.v, r.base, r.pfx, r.dec), " vunit=");
    s = r.base == MM_A ? r.pfx ? "mA" : "A" : mm_out_unit(r.base);
    return mm_trip(mm_cpy(p, *s ? s : "-"));
}

/* ---- drawing -------------------------------------------------------------------------------------- */

static const char MM_OMEGA[] = "\xCE\xA9";        /* drawn in fonts 1 and 4 only: the stock glyph of font 0 is broken */

static const uint8_t MM_CELL[5] = {14, 14, 12, 18, 26};

/* A text, if all of it is on the screen; returns the x behind it. Fonts 0, 1, 3, 4. */
static int mm_text(uint8_t *fb, int x, int y, const char *s, int font, int col)
{
    int w = (int)fw_text_width(s, font);
    if (*s && x >= 0 && y >= 0 && x + w <= 320 && y + MM_CELL[font] <= 240)
        fw_draw_text(x, y, s, font, col, 0, fb);
    return x + w;
}

/* The same for a text that may hold the degree sign '\1' (menu.c text_draw): only where one can be, as the ring
 * is drawn deeper in the stack (tools/stack_check.py) */
static int mm_dtext(uint8_t *fb, int x, int y, const char *s, int font, int col)
{
    int w = (int)text_w(s, font);
    if (*s && x >= 0 && y >= 0 && x + w <= 320 && y + MM_CELL[font] <= 240)
        text_draw(fb, x, y, s, font, col);
    return x + w;
}

static int mm_ohm(uint8_t *fb, int x, int y, int font, int col)   /* the Omega: 9 pixels wide in font 1, 17 in font 4 */
{
    int w = font == 4 ? 18 : 10;
    if (x >= 0 && x + w <= 320)
        fw_draw_text(x, y, MM_OMEGA, font, col, 0, fb);
    return x + w;
}

/* The prefix letter and unit letter of a value (nothing for the Omega, which is drawn by mm_ohm; a temperature's
 * ring and C or F, or K) behind p; returns where the text now ends. */
static char *mm_unit_text(char *p, int pfx, unsigned base)
{
    if (base == MM_U || base == MM_DB)
        return mm_cpy(p, mm_out_unit(base));
    if (base == MM_T) {
        if (sen.tunit != TU_K)
            *p++ = '\1';
        *p++ = sen.tunit == TU_F ? 'F' : sen.tunit == TU_K ? 'K' : 'C';
        *p = 0;
        return p;
    }
    if (pfx)
        *p++ = pfx == -12 ? 'p' : pfx == -9 ? 'n' : pfx == -6 ? 'u' : pfx == -3 ? 'm' : pfx == 3 ? 'k' : 'M';
    if (base != MM_OHM)
        *p++ = base == MM_V ? 'V' : base == MM_A ? 'A' : 'F';
    *p = 0;
    return p;
}

/* A unit: its prefix and letter in `font`, the Omega in `ofont`. Returns the x behind it. */
static int mm_unit(uint8_t *fb, int x, int y, int pfx, unsigned base, int font, int ofont, int col)
{
    char t[6];
    mm_unit_text(t, pfx, base);
    x = mm_dtext(fb, x, y, t, font, col);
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

/* The reading t (leading zeros blanked) in the stock firmware's own digits, right-aligned, with the stock
 * spacing (a digit 40 pixels, 34 in front of the point, the point 22). The glyph table has "-./0123456789", a
 * blank, 'L' and 'O'; anything else is a blank. Returns the x of its first digit. */
static __attribute__((noinline)) int mm_reading(uint8_t *fb, const char *t, unsigned colour)
{
    int x = MM_RD_XR, w, x0;
    unsigned n = 0;
    while (t[n])
        n++;
    for (unsigned i = 0; i < n; i++) {
        unsigned c = (uint8_t)t[i];
        x -= c == '.' ? 22 : t[i + 1] == '.' ? 34 : 40;
        if (c - '-' > 12u && c != 'L' && c != 'O' && c != ' ')
            x = -1000;                            /* (a 'k' or 'M' of a large value: the digits have none) */
    }
    if (x < MM_RD_X0) {                           /* a text longer than any reading (sign, five digits, point), or one with a letter the
                                                   * digits do not have: all of it, small */
        mm_text(fb, MM_RD_X0, MM_RD_Y + 22, t, 4, (int)colour);
        return MM_RD_X0;
    }
    x0 = x;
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
    return x0;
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
static __attribute__((noinline)) void mm_header(uint8_t *fb, unsigned f, const char *range, int noted)
{
    char t[16], *p;
    int x = 3, w, xl;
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
            x = mm_ohm(fb, x, 4, 1, MM_C_SOFT);
    }
    xl = x;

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
    if (MM_HV) {                                  /* the high-voltage warning, filled as the alarm */
        w = (int)text_w("HIGH V", 0) + 8;
        if (x - w - 4 >= xl) {
            x -= w + 4;
            menu_fill(fb, x, 3, w, 16, MM_C_ALERT);
            mm_dtext(fb, x + 4, 4, "HIGH V", 0, MM_C_BG);
        }
    }
    if (mm_loop_fault()) {                         /* a current loop's fault (NAMUR NE43), filled as the alarm */
        const char *s = mm_loop_fault() == 1 ? "LOOP LOW" : "LOOP HIGH";
        w = (int)text_w(s, 0) + 8;
        if (x - w - 4 >= xl) {
            x -= w + 4;
            menu_fill(fb, x, 3, w, 16, MM_C_ALERT);
            mm_dtext(fb, x + 4, 4, s, 0, MM_C_BG);
        }
    }
    if (MM.alarm) {                               /* the alarm: "ALARM >130 C", filled (in the log's line: free while drawing) */
        mm_limit_text(mm_cpy(MM.line, MM.alarm == 1 ? "ALARM >" : "ALARM <"), MM.alarm == 1);
        w = (int)text_w(MM.line, 0) + 8;
        if (x - w - 4 >= xl) {
            x -= w + 4;
            menu_fill(fb, x, 3, w, 16, MM_C_ALERT);
            mm_dtext(fb, x + 4, 4, MM.line, 0, MM_C_BG);
        }
    }

    if (sen.kind != SEN_OFF) {                    /* the sensor, between the two where there is room: dim when the function does not fit it, */
        int fit = mm_fits(f), col = fit || !noted ? MM_C_WARN : MM_C_DIM;     /* and then with the function it needs if the */
        p = mm_cpy(t, sen.kind == SEN_TC ? "TC " : sen.kind == SEN_RTD ? sen.rtd ? "PT1000" : "PT100" :     /* reading left no room for that */
                      sen.kind == SEN_DB ? sen.ref == 5 ? "dBV" : "dBm" : MM_TAG[sen.kind]);                    /* note (noted 0) */
        if (sen.kind == SEN_TC)
            p = mm_cpy(p, sen.tc == TC_J ? "J" : sen.tc == TC_T ? "T" : sen.tc == TC_E ? "E" : sen.tc == TC_N ? "N" : "K");
        if (!fit && !noted)
            mm_cpy(mm_cpy(p, ": "), MM_NEED[sen.kind]);
        w = (int)text_w(t, 0) + 8;
        if (xl + 4 + w <= x - 4) {
            mm_box(fb, xl + 4, 3, w, 16, (unsigned)col);
            mm_text(fb, xl + 8, 4, t, 0, col);
        }
    }
}

/* Beside the reading: the unit; DC / AC and REL; and one secondary value in two small lines. */
static __attribute__((noinline)) void mm_side(uint8_t *fb, unsigned f, int kind, const struct mm_rd *r)
{
    char t[28], *u;
    int x = MM_UNIT_X;
    unsigned i, n;
    if (kind == MM_OK)
        mm_unit(fb, x, MM_UNIT_Y, r->pfx, r->base, 4, 4, MM_C_SOFT);
    else if (MM.n)                                /* no reading now: the unit the numbers below are in */
        mm_unit(fb, x, MM_UNIT_Y, MM.pfx, MM.base, 4, 4, MM_C_DIM);
    if ((f == 1 || f == 2 || f == 6 || f == 7) && !(sen.kind == SEN_TC && mm_fits(f)))      /* (a temperature is neither) */
        x = mm_text(fb, x, MM_SIDE_Y, f == 2 || f == 7 ? "DC" : "AC", 0, MM_C_SOFT) + 5;
    if (FW_DMM_REL == 1)
        mm_text(fb, x, MM_SIDE_Y, "REL", 0, MM_C_ACCENT);
    x = MM_UNIT_X;
    if (f == 7) {                                 /* the charge since the function was selected */
        u = mm_put_charge(t, MM.charge);
        mm_text(fb, x, MM_SIDE_Y + 24, u, 0, MM_C_DIM);
        *u = 0;
        mm_text(fb, x, MM_SIDE_Y + 12, t, 0, MM_C_TEXT);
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

static __attribute__((noinline)) void mm_stats(uint8_t *fb)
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

/* A sensor's bar: its top as a number (0 = no scale), its label in top ("1200\1C", "20A", "500mA"), and the full
 * scale in fs. A thermocouple: its type's SEN_TC_TOP in the unit (F and K rounded down to 100). A clamp: the
 * range's full scale through the factor, rounded up to 1, 2 or 5 x 10^k A (mA below 1 A). */
static __attribute__((noinline)) unsigned mm_sensor_scale(const char *range, char *top, int64_t *fs)
{
    unsigned num, c, p10 = 1;
    int pfx = 0;
    uint32_t unit = 1000;
    int64_t r, q;
    if (sen.kind == SEN_TC) {
        c = SEN_TC_TOP[sen.tc < TC_TYPES ? sen.tc : 0];
        num = sen.tunit == TU_F ? (c * 9u / 5u + 32u) / 100u * 100u : sen.tunit == TU_K ? (c + 273u) / 100u * 100u : c;
    } else {
        r = mm_fs(range, MM_V, &num);             /* nV */
        if (!num || r <= 0)
            return 0;
        q = mm_div(r * 1000000, sen.uva);        /* nA */
        unit = q >= 1000000000 ? 1000000000u : 1000000u;
        pfx = unit == 1000000u ? -3 : 0;
        q = (int64_t)mm_udiv((uint64_t)q + unit - 1u, unit);
        while (p10 <= 100000u && (uint64_t)p10 * 10u <= (uint64_t)q)
            p10 *= 10u;
        num = q <= p10 ? p10 : q <= 2 * p10 ? 2 * p10 : q <= 5 * p10 ? 5 * p10 : 10 * p10;
        if (num > 100000u)
            return 0;
    }
    *fs = (int64_t)num * unit;
    mm_unit_text(mm_put_uint(top, num), pfx, sen.kind == SEN_TC ? MM_T : MM_A);
    return num;
}

/* The bar: 0 .. the full scale fs, the reading's magnitude filled in; under it the scale, from the number of its
 * top num and the top's label ("20V" -> 0 5 10 15 20V; the Omega after it if ohm). */
static void mm_bar(uint8_t *fb, unsigned num, int64_t fs, const char *range, int ohm, int kind, int64_t v)
{
    char t[12], *p;
    unsigned ticks, h, w = 0;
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
        menu_fill(fb, MM_BAR_X, MM_BAR_Y, (int)w, MM_BAR_H, MM.alarm || MM_HV ? MM_C_ALERT : MM_C_GOOD);
    }
    if (!num)
        return;
    ticks = num == 750 ? 3 : 4;
    for (unsigned k = 0; k <= ticks; k++) {
        x = MM_BAR_X + (int)(MM_BAR_W * k / ticks);
        menu_fill(fb, x - (k == ticks), MM_BAR_Y + MM_BAR_H, 1, 2, MM_C_DIM);
        if (k == ticks) {                         /* the full scale: the range label itself, right-aligned */
            tw = (int)text_w(range, 0) + (ohm ? 10 : 0);
            x = mm_dtext(fb, MM_BAR_X + MM_BAR_W - tw, MM_SC_Y, range, 0, MM_C_SOFT);
            if (ohm)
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

/* A value of the trend's scale beside the plot, with the reading's prefix and unit (the Omega in font 1, as
 * in the range bar; the user, 2026-12-04). Without the unit if that does not fit beside the plot, and a
 * number that needed 'k' / 'M' to be short has none. */
static void mm_trend_label(uint8_t *fb, int y, int64_t v)
{
    char t[32], *e = mm_put_val(t, v, MM.base, MM.pfx, MM.dec);
    int room = MM_TR_X0 - MM_ST_X0 - 4, ohm = MM.base == MM_OHM;
    if (e > t && e[-1] != 'k' && e[-1] != 'M') {
        mm_unit_text(e, MM.pfx, MM.base);
        if ((int)text_w(t, 0) + (ohm ? 10 : 0) <= room) {
            int x = mm_dtext(fb, MM_ST_X0, y, t, 0, MM_C_SOFT);
            if (ohm)
                mm_ohm(fb, x, y, 1, MM_C_SOFT);
            return;
        }
        *e = 0;                                   /* too wide with its unit: the number alone, as before */
    }
    if ((int)text_w(t, 0) <= room)
        mm_dtext(fb, MM_ST_X0, y, t, 0, MM_C_SOFT);
}

/* The trend: the newest column at the right edge; scaled to what the columns hold, at least eight
 * steps of the reading's last digit high. Its range and span beside the plot. */
static __attribute__((noinline)) void mm_trend(uint8_t *fb)
{
    int32_t lo = INT32_MAX, hi = INT32_MIN, lsb;
    uint32_t range, sh = 0;
    int e = MM.pfx - (int)MM.dec - MM_E[MM.base], y0 = MM_TR_Y0 + 1, y1 = MM_TR_Y1 - 1, ptop = 1, pbot = 0;
    unsigned unit = mm_tr_div(MM.base);
    menu_fill(fb, MM_TR_X0 + 1, y0, MM_COLS, y1 - y0 + 1, MM_C_PANEL);
    mm_box(fb, MM_TR_X0, MM_TR_Y0, MM_TR_X1 - MM_TR_X0 + 1, MM_TR_Y1 - MM_TR_Y0 + 1, MM_C_LINE);
    mm_text(fb, MM_ST_X0, MM_TR_Y0 + 23, MM_SPAN[mm_span()], 0, MM_C_DIM);
    if (!mt_ok()) {                               /* the PC has the buffer the trend lives in */
        mm_text(fb, MM_TR_X0 + 8, MM_TR_Y0 + 23, "Trend paused: USB drive", 0, MM_C_DIM);
        return;
    }
    for (unsigned k = 0; k < MM_COLS; k++)
        if (MT.col[k].lo <= MT.col[k].hi) {
            lo = MT.col[k].lo < lo ? MT.col[k].lo : lo;
            hi = MT.col[k].hi > hi ? MT.col[k].hi : hi;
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
    for (int k = 0; k < 2; k++) {                 /* the alarm's limits inside the plotted range: dashed lines under the trace */
        int32_t lt;
        if (sen_limit_trend(k, mm_lim_e(MM.base), unit, &lt) && lt >= lo && lt <= hi) {
            int y = y1 - (int)((((uint32_t)lt - (uint32_t)lo) >> sh) * (uint32_t)(y1 - y0) / range);
            for (int x = MM_TR_X0 + 2; x < MM_TR_X1 - 3; x += 6)
                menu_fill(fb, x, y, 3, 1, MM_C_ALERT);
        }
    }
    for (unsigned age = 0; age < MM_COLS; age++) {
        const struct mm_col *c = &MT.col[(MT.t_head + MM_COLS - age) % MM_COLS];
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
    mm_trend_label(fb, MM_TR_Y0 - 2, (int64_t)hi * unit);
    mm_trend_label(fb, MM_TR_Y1 - 13, (int64_t)lo * unit);
}

/* A stock popup that belongs on this screen, in place of the trend: its own lines. */
static __attribute__((noinline)) void mm_banner(uint8_t *fb, const uint8_t *str)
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
static __attribute__((noinline)) void mm_softkeys(uint8_t *fb, unsigned f)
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

/* A sensor's two small lines, left of the digits that start at x0: the meter's own reading ("4.136 mV") and the
 * sensor's setting ("CJ 25 \1C", "10 mV/A"); or, in a function the sensor does not fit, which one it needs. If
 * they do not fit there, in the side column's two lines (not while REL has them); else not at all. 0 = a note
 * that found no room. */
static __attribute__((noinline)) int mm_sensor_lines(uint8_t *fb, int sq, int x0)
{
    char a[20], *b = MM.line, *p;                 /* (the log's line: free while the screen is drawn) */
    int col = MM_C_SOFT, w, x, y;
    if (sen.kind == SEN_OFF)
        return 1;
    if (sq == SQ_FUNC) {
        col = MM_C_WARN;
        mm_cpy(mm_cpy(a, MM_NAME[sen.kind]), ":");
        mm_cpy(mm_cpy(b, "set "), MM_NEED[sen.kind]);
    } else {
        mm_blank_zeros(a, MM.val);
        for (p = a; *p; p++)
            ;
        *p++ = ' ';
        for (unsigned i = 0; i < sizeof MM.unit - 1 && MM.unit[i] && p < a + sizeof a - 4; i++)
            if ((uint8_t)MM.unit[i] > ' ' && (uint8_t)MM.unit[i] < 0x7F)
                *p++ = MM.unit[i];
            else if ((uint8_t)MM.unit[i] == 0xCE)     /* (the Omega, CE A9: its glyph of font 0 is broken) */
                p = mm_cpy(p, "Ohm");
        *p = 0;
        if (sen.kind == SEN_TC) {
            p = mm_put_uint(mm_cpy(b, "CJ "), sen.cj);
            mm_cpy(p, " \1C");
        } else if (sen.kind == SEN_CLAMP) {
            mm_cpy(sen_factor_text(b, sen.uva), " mV/A");
        } else if (sen.kind == SEN_RTD) {
            mm_cpy(b, sen.rtd ? "PT1000" : "PT100");
        } else if (sen.kind == SEN_DB) {
            mm_cpy(b, mm_db_text());
        } else if (sen.kind == SEN_LOOP) {
            mm_cpy(sen_factor_text(mm_cpy(sen_factor_text(b, sen.ma0), " .. "), sen.ma100), " mA");
        } else {
            mm_scale_text(b);
        }
    }
    w = (int)text_w(a, 0) > (int)text_w(b, 0) ? (int)text_w(a, 0) : (int)text_w(b, 0);
    if (MM_RD_X0 + w + 4 <= x0) {
        x = MM_RD_X0;
        y = MM_RD_Y + 8;
    } else if (FW_DMM_REL != 1 && MM_UNIT_X + w <= 319) {
        x = MM_UNIT_X;
        y = MM_SIDE_Y + 12;
    } else {
        return sq != SQ_FUNC;                     /* (a note without room: the header's tag says it, mm_header) */
    }
    mm_text(fb, x, y, a, 0, col);
    mm_dtext(fb, x, y + (x == MM_RD_X0 ? 15 : 12), b, 0, col);
    return 1;
}

/* The whole screen but the list. Not inlined into meter_draw: its text buffers are off the stack
 * again before a list is drawn, whose rows call the stock text routine from deeper down. */
/* The reading, with what stands beside it, the numbers and the bar. Not inlined: its buffers are off the stack
 * again before the trend is drawn (tools/stack_check.py: the display task's deepest path). */
static __attribute__((noinline)) int mm_top(uint8_t *fb, unsigned f, const char *range)
{
    struct mm_rd raw, r;
    int kind = mm_parse(MM.val, MM.unit, &raw), sq = mm_sensor(&raw, kind, f, &r), x0, noted;
    char t[24];
    unsigned num;
    int64_t fs;
    if (sq == SQ_OL)                              /* (a sensor: its value in place of the reading, from the same frozen text) */
        kind = MM_OL;
    if (sq == SQ_OK)
        mm_put_val(t, r.v, r.base, r.pfx, r.dec);
    else if (sq == SQ_OL)
        mm_cpy(t, "OL");
    else
        mm_blank_zeros(t, MM.val);
    x0 = mm_reading(fb, t, MM_HV || (kind != MM_OL && MM.alarm) ? MM_C_ALERT : kind == MM_OL ? MM_C_WARN : MM_C_TEXT);
    mm_side(fb, f, kind, &r);
    noted = mm_sensor_lines(fb, sq, x0);
    mm_stats(fb);
    if ((sq == SQ_OK || sq == SQ_OL) && (sen.kind == SEN_TC || sen.kind == SEN_CLAMP)) {   /* the sensor's scale (none: the bar alone) */
        num = mm_sensor_scale(range, t, &fs);
        mm_bar(fb, num, num ? fs : 0, t, 0, kind, r.v);
    } else {                                      /* (Scale: the meter's own reading in its range) */
        fs = mm_fs(range, mm_fbase(f), &num);
        mm_bar(fb, num, fs, range, mm_fbase(f) == MM_OHM, kind, raw.v);
    }
    return noted;
}

static __attribute__((noinline)) void mm_screen(uint8_t *fb, const uint8_t *banner)
{
    unsigned f = FW_DMM_FUNC;
    const char *range = mm_range(f, FW_DMM_RANGE);
    menu_fill(fb, 0, MM_HDR_H + 1, 320, 239 - MM_HDR_H, MM_C_BG);
    mm_header(fb, f, range, mm_top(fb, f, range));    /* (the header after the reading: its tag may carry the sensor's note) */
    if (banner)
        mm_banner(fb, banner);
    else
        mm_trend(fb);
    if (!ui_dmm_list())                           /* (under a System list of ours F1..F4 do nothing: no labels) */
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
    if (mt_ok()) {                                                 /* the trend (paused: none, which is a change too) */
        w = (const uint32_t *)(const void *)MT.col;
        for (unsigned i = 0; i < sizeof MT.col / 4; i++)
            h = mm_mix(h, w[i]);
        h = mm_mix(h, MT.t_head);
    }
    h = mm_mix_bytes(h, (const uint8_t *)MM.val, sizeof MM.val);   /* the reading on screen (frozen while hold is on) */
    h = mm_mix_bytes(h, (const uint8_t *)MM.unit, sizeof MM.unit);
    h = mm_mix(h, MM.n_sum);
    h = mm_mix(h, (uint32_t)MM.base << 8 | (uint32_t)MM.dec << 16 | (uint32_t)(uint8_t)MM.pfx << 24);
    h = mm_mix(h, MM.menu.sel | (uint32_t)MM.menu.top << 8 | (uint32_t)MM.menu.flags << 16 | (uint32_t)(MM.flags & (MM_F_OL | MM_F_REC)) << 24);
    h = mm_mix(h, FW_DMM_FUNC | (uint32_t)FW_DMM_RANGE << 8 | (uint32_t)FW_DMM_AUTO << 16 | (uint32_t)FW_DMM_REL << 24);
    h = mm_mix(h, FW_DMM_VSEL | (uint32_t)FW_DMM_ASEL << 8 | (uint32_t)FW_DMM_HOLD << 16 | (uint32_t)FW_SET_METER << 24);
    h = mm_mix(h, FW_KEY_HILITE(0) | (uint32_t)FW_KEY_HILITE(1) << 8 | (uint32_t)FW_KEY_HILITE(2) << 16 | (uint32_t)FW_KEY_HILITE(3) << 24);
    h = mm_mix(h, FW_SET_THEME | (uint32_t)FW_SET_STYLE << 8 | (uint32_t)(FW_CONFIRM & 1) << 16 | log << 24);
    h = mm_mix(h, (uint32_t)ui_dmm_list());                         /* a System list of ours over the screen: the frame after it is painted */
    h = mm_mix(h, kp_where() == KP_METER ? kp_sig() : 0u);          /* the pad (keypad.c) */
    h = mm_mix(h, sen_gen | (uint32_t)sen.kind << 8 | (uint32_t)MM.alarm << 16 | (uint32_t)MM_HV << 24);   /* the sensor's settings (its tag
                                                                                                 * and lines), the alarm, the warning */
    h = mm_mix(h, (uint32_t)sen.hv | (uint32_t)sen.hvdc << 8 | (uint32_t)sen.hvac << 20);            /* ... its settings (the list) */
    h = mm_mix_bytes(h, (const uint8_t *)&sen.alarm, 1 + 2 * (SEN_NUM_MAX + 1));   /* ... its mode and limits (the list, the badge) */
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
    if (!(fl & MM_F_SHOWN) || !mm_cur() || FW_POPUP_ON == 1 || FW_POPUP_MS || (FW_CONFIRM & 1) || now - MM.frame_ms > MM_FRAME_MS)
        return fb;                                /* a frame as before: the stock renderer, then meter_draw over all of it (or not) */
    fw_dmm_alive();
    if (FW_MENU_CUR == 7)                         /* (not under a System list of ours: F1..F4 are its own, and do nothing) */
        fw_menu_showhide(1);                      /* (FUN_0803E05C: the display task hides the soft keys when the Menu Time is over, the stock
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
    /* (under a System list of ours every pass is painted and sent: the list's rows are not in the number) */
    MM.flags |= sig == MM.sig && now - MM.paint_ms < MM_BEAT_MS && !ui_dmm_list() ? MM_F_FAST | MM_F_QUIET : MM_F_FAST;
    return 0;
}

/* The reading on the scope screen: one line at y (decode_ui.c draw_ours: the plot's bottom edge, or above a decoder's
 * line), in the list font, on black like the decoder's. "DC V  12.470 V  HOLD REL  clamp 10 mV/A  MIN 12.310  MAX
 * 12.620": the function in the accent colour, the reading as the meter screen shows it (a sensor's quantity where it
 * applies; red while the alarm is tripped), then what fits of the rest. narrow: a side list stands right of x 140: the
 * function and the reading only. 1 = drawn. */
int meter_scope_draw(uint8_t *fb, int y, int narrow)
{
    struct mm_rd raw, r;
    unsigned f = FW_DMM_FUNC;
    int kind, sq, x, xr = narrow ? 136 : 316, col;
    char t[24], *p;
    if (!meter_scope_on() || !mm_ok())
        return 0;
    menu_fill(fb, 4, y - 1, xr - 4, 14, MM_C_BG);
    x = mm_text(fb, 8, y, mm_fname(f), 0, MM_C_ACCENT) + 8;
    kind = mm_parse(MM.val, MM.unit, &raw);
    sq = mm_sensor(&raw, kind, f, &r);
    col = MM.alarm || MM_HV ? MM_C_ALERT : MM_C_TEXT;
    if (sq == SQ_OL || kind == MM_OL) {
        x = mm_text(fb, x, y, "OL", 0, col);
    } else if (kind == MM_OK) {
        mm_put_val(t, r.v, r.base, r.pfx, r.dec);
        if (x + (int)fw_text_width(t, 0) + 24 > xr)
            return 1;
        x = mm_text(fb, x, y, t, 0, col) + 4;
        x = mm_unit(fb, x, y, r.pfx, r.base, 0, 1, col);
    } else {
        x = mm_text(fb, x, y, "-", 0, MM_C_DIM);
    }
    if (narrow)
        return 1;
    x += 8;
    if (FW_DMM_HOLD)
        x = mm_text(fb, x, y, "HOLD", 0, MM_C_WARN) + 6;
    if (FW_DMM_REL == 1)
        x = mm_text(fb, x, y, "REL", 0, MM_C_ACCENT) + 6;
    if (sen.kind != SEN_OFF) {                    /* the sensor: "clamp 10 mV/A", "TC K", ...; dim with the function it needs */
        int fit = mm_fits(f);
        if (sen.kind == SEN_CLAMP)
            p = mm_cpy(sen_factor_text(mm_cpy(t, "clamp "), sen.uva), " mV/A");
        else
            p = mm_cpy(t, sen.kind == SEN_TC ? "TC " : sen.kind == SEN_RTD ? sen.rtd ? "PT1000" : "PT100" :
                          sen.kind == SEN_DB ? sen.ref == 5 ? "dBV" : "dBm" : sen.kind == SEN_SCALE ? "scale" : MM_TAG[sen.kind]);
        if (sen.kind == SEN_TC)
            p = mm_cpy(p, sen.tc == TC_J ? "J" : sen.tc == TC_T ? "T" : sen.tc == TC_E ? "E" : sen.tc == TC_N ? "N" : "K");
        if (!fit)
            mm_cpy(mm_cpy(p, ": "), MM_NEED[sen.kind]);
        if (x + (int)fw_text_width(t, 0) <= xr)
            x = mm_text(fb, x, y, t, 0, fit ? MM_C_SOFT : MM_C_DIM) + 8;
    }
    if (!MM.n)
        return 1;
    for (unsigned k = 0; k < 2; k++) {            /* MIN, MAX: in the reading's unit */
        mm_put_val(t, k ? MM.max : MM.min, MM.base, MM.pfx, MM.dec);
        if (x + (int)fw_text_width(k ? "MAX" : "MIN", 0) + 4 + (int)fw_text_width(t, 0) > xr)
            break;
        x = mm_text(fb, x, y, k ? "MAX" : "MIN", 0, MM_C_DIM) + 4;
        x = mm_text(fb, x, y, t, 0, MM_C_TEXT) + 8;
    }
    return 1;
}

int meter_quiet(void)
{
    if (!meter_on() || !mm_ok() || !(MM.flags & MM_F_QUIET))
        return 0;
    MM.flags &= (uint8_t)~MM_F_QUIET;             /* (for this frame only) */
    return 1;
}

/* The keys are the meter screen's while it is on: the arrows always, Back while its list is open. OWON's handler
 * would clear its popup on every one of them and, for Back, open its menu again and redraw - over this screen. */
int meter_key_ours(int key)
{
    return meter_on() && mm_ok() && ((key >= KEY_UP && key <= KEY_RIGHT) || (key == KEY_BACK && (MM.menu.flags & MENU_OPEN)));
}

/* The key matrix while the screen is painted and sent: a pass in multimeter mode takes about 0.2 s, meter_tick looks at
 * the keys once in it, and an arrow tapped inside that was never seen (a missed step). A sample that finds an arrow
 * down marks it fresh; one that finds it up again while still fresh keeps it as a tap for meter_tick. */
void meter_keys_poll(void)
{
    uint32_t raw = FW_KEY_RAW;
    unsigned k = 0;
    if (!meter_on() || !mm_ok())
        return;
    for (unsigned c = KEY_UP; c <= KEY_RIGHT; c++)
        if (FW_KEY_CODE(c) == raw)
            k = c;
    if (k == (MM.kb & 15u))
        return;
    if ((MM.kb & 0x80u) && !k && !MM.tap)
        MM.tap = (uint8_t)(MM.kb & 15u);
    MM.kb = (uint8_t)(k ? k | 0x80u : 0u);
}

void meter_away(void)
{
    if (kp_where() == KP_METER)                   /* (its list closes too) */
        kp_close();
    if (mm_ok())
        MM.left = 1;                              /* (meter_tick, on the multimeter's next pass: its list closes, its keys start afresh) */
    if (FW_USB_HID == 1 && !FW_FACTORY_MENU && mm_ok())       /* (as a USB drive and in the factory state the block is left alone: MM_FRAME_MS) */
        MM.flags &= (uint8_t)~MM_F_SHOWN;
}

int meter_draw(uint8_t *fb)
{
    /* the stock popups that are shown here, each with its lines (FUN_0801B044): the F2 confirmation of
     * the current input, "Low Battery", "Shutdown...", "Multimeter is initializing..." */
    static const uint8_t pop[4][4] = {{FW_POP(0x1A), 0xAF, 0xB0, 0xB1}, {FW_POP(0x1B), 0xB2, 0, 0}, {FW_POP(0x12), 0xA7, 0, 0},
                                      {FW_POP(0x13), 0xA8, 0, 0}};      /* (ids and strings as a05 numbers them: fw_port.h) */
    const uint8_t *banner = 0;
    if (!meter_on())
        return 0;
    mm_ready();
    if (FW_POPUP_ON == 1)
        for (unsigned k = 0; k < 4; k++)
            if (pop[k][0] == FW_POPUP_ID)
                banner = pop[k] + 1;
    if (!mm_cur() || (FW_POPUP_ON == 1 && !banner)) {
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
    meter_keys_poll();                            /* (the keys while the screen is painted: a tap inside it is kept) */
    mm_screen(fb, banner);
    meter_keys_poll();
    if ((MM.menu.flags & MENU_OPEN) && !MM.left && FW_MS - MM.tick_ms <= MM_AWAY_MS) {   /* (not a list left open when the multimeter was) */
        if (kp_where() == KP_METER)               /* the pad in place of the list (keypad.c) */
            kp_draw(fb, KP_TXT_TOP_METER);
        else
            sm_draw_menu(&MM.menu, mm_menu(), fb);
    }
    meter_keys_poll();
    return 1;
}
