/* The keypad (keypad.h, analysis/keypad_plan.md): the numbers in the side panel, the letters across the screen, the
 * arrows to move, Save to type, OK to set, Back to leave. Its state is 16 bytes of RAM2. */
#include <stdint.h>
#include "keypad.h"
#include "menu.h"
#include "ram2.h"
#include "sensor.h"

/* The two pads: rows of cells, a key is a run of equal cells. Digits, letters and . % / - + type themselves;
 * D = Del, C = clear, S = +/-, A = Aa (capitals), K = OK */
#define KP_NUM_W 4
#define KP_TXT_W 13
static const char KP_NUM[4][KP_NUM_W + 1] = {"789D", "456C", "123S", "0.KK"};
static const char KP_TXT[4][KP_TXT_W + 1] = {"abcdefghijklm", "nopqrstuvwxyz", "0123456789%/.", "AAA-+DDDCKKKK"};

/* where it is drawn */
#define KP_X0             140                     /* the side panel: x 140 .. 313, y 22 .. 186 (menu.c) */
#define KP_Y0             22
#define KP_W              174
#define KP_H              165
#define KP_TITLE_Y        24
#define KP_FIELD_Y        44                      /* the text's top */
#define KP_KEYS_Y         64
#define KP_HINT_Y         170
#define KP_HINT           "Save: type  Back: cancel"

#define K_TEXT  1
#define K_BACK  2
#define K_SEL   3                                 /* the key under the cursor; the old value, which a key replaces */
#define K_KEY   4
#define K_MARK  5
#define K_GOOD  7
#define K_FRAME 8
#define K_ALERT 9
#define K_DIM   12

static RAM2 struct kp_state {
    uint16_t key : 5;                             /* the setting (sensor.h SK_*, SK_LOOP_LO / HI) */
    uint16_t where : 2;                           /* KP_CLOSED, KP_METER, KP_SCOPE */
    uint16_t fresh : 1;                           /* the text is the old value: a key typed replaces it */
    uint16_t caps : 1;                            /* the letters are capitals */
    uint16_t bad : 1;                             /* OK on a text that is no value: the title says the rule */
    uint16_t at : 6;                              /* the key under the cursor: row x 16 + its first column (4 rows, 13 columns) */
    char     t[SEN_NUM_MAX + 1];                  /* the text */
} kp;
_Static_assert(sizeof(struct kp_state) == 16, "the pad's state");

/* each setting's rule: characters, digits before the point, decimals, a sign; the title; what OK refuses */
static const struct { uint8_t key, len, ints, decs, sign; const char *title, *rule; } KP_RULE[] = {
    {SK_M, SEN_NUM_MAX, 9, 6, 1, "m", "9 digits . 6 decimals"},
    {SK_B, SEN_NUM_MAX, 9, 6, 1, "b", "9 digits . 6 decimals"},
    {SK_HI, SEN_NUM_MAX, 9, 6, 1, "High", "9 digits . 6 decimals"},
    {SK_LO, SEN_NUM_MAX, 9, 6, 1, "Low", "9 digits . 6 decimals"},
    {SK_MVA, 9, 5, 3, 0, "Factor, mV/A", "0.1 to 10000 mV/A"},
    {SK_MA0, 6, 2, 3, 0, "Low current, mA", "0 to 50 mA"},
    {SK_MA100, 6, 2, 3, 0, "High current, mA", "0 to 50 mA"},
    {SK_LOOP_LO, SEN_NUM_MAX, 9, 4, 1, "Range low", "9 digits . 4 decimals"},
    {SK_LOOP_HI, SEN_NUM_MAX, 9, 4, 1, "Range high", "9 digits . 4 decimals"},
    {SK_CJ, 2, 2, 0, 0, "Cold junction, \1C", "0 to 50 \1C"},
    {SK_HVDC, 4, 4, 0, 0, "DC above, V", "10 to 1000 V"},
    {SK_HVAC, 4, 4, 0, 0, "AC above, V", "10 to 1000 V"},
    {SK_SUNIT, 4, 0, 0, 0, "Unit", "Unit"},       /* (last: kp_rule's fallback) */
};

static unsigned kp_rule(void)
{
    unsigned i = 0;
    while (i + 1 < sizeof KP_RULE / sizeof KP_RULE[0] && KP_RULE[i].key != kp.key)
        i++;
    return i;
}

static int kp_letters(void)
{
    return kp.key == SK_SUNIT;
}

static unsigned kp_cols(void)
{
    return kp_letters() ? KP_TXT_W : KP_NUM_W;
}

static char kp_cell(unsigned r, unsigned c)
{
    return kp_letters() ? KP_TXT[r & 3][c] : KP_NUM[r & 3][c];
}

static unsigned kp_first(unsigned r, unsigned c)  /* the first column of the key in that cell */
{
    while (c && kp_cell(r, c - 1) == kp_cell(r, c))
        c--;
    return c;
}

static unsigned kp_len(void)
{
    unsigned n = 0;
    while (n < SEN_NUM_MAX && kp.t[n])
        n++;
    return n;
}

void kp_open(unsigned key, unsigned where)
{
    kp.key = key & 31u;
    kp.where = where & 3u;
    kp.fresh = 1;
    kp.caps = kp.bad = 0;
    kp.at = kp_letters() ? 0 : 0x11;              /* the letters from a, the numbers from 5 */
    kp.t[SEN_NUM_MAX] = 0;
    sen_key_text(key, kp.t);
}

unsigned kp_where(void)
{
    return kp.where;
}

void kp_close(void)
{
    kp.where = KP_CLOSED;
}

static void kp_move(int key)
{
    unsigned r = kp.at >> 4, c = kp.at & 15u, w = kp_cols();
    char k = kp_cell(r, c);
    if (key == KEY_RIGHT) {                       /* behind the key's last cell, round at the end of the row */
        while (c + 1 < w && kp_cell(r, c + 1) == k)
            c++;
        c = c + 1 < w ? c + 1 : 0;
    } else if (key == KEY_LEFT) {
        c = kp_first(r, c ? c - 1 : w - 1);
    } else {                                      /* up / down: the key in the cell of that row, round */
        r = (r + (key == KEY_DOWN ? 1u : 3u)) & 3u;
        c = kp_first(r, c);
    }
    kp.at = (uint16_t)(r << 4 | c);
}

static void kp_put(char ch)                       /* at the end */
{
    unsigned n = kp_len();
    if (n < KP_RULE[kp_rule()].len && n < SEN_NUM_MAX) {
        kp.t[n] = ch;
        kp.t[n + 1] = 0;
    }
}

static void kp_type(char ch)
{
    unsigned i, n = kp_len(), ints = 0, decs = 0, dot = 0, rl = kp_rule();
    kp.bad = 0;
    if (ch == 'K') {
        if (sen_key_set(kp.key, kp.t))
            kp.where = KP_CLOSED;
        else
            kp.bad = 1;
        return;
    }
    if (ch == 'D' || ch == 'C') {                 /* (both edit the old value: no longer the one a key replaces) */
        kp.fresh = 0;
        if (ch == 'C')
            n = 0;
        else if (n)
            n--;
        kp.t[n] = 0;
        return;
    }
    if (ch == 'A') {
        kp.caps ^= 1u;
        return;
    }
    if (ch == 'S') {                              /* the sign: a new number from "-", or the sign of this one */
        if (!KP_RULE[rl].sign)
            return;
        if (kp.fresh || !n) {
            kp.t[0] = '-';
            kp.t[1] = 0;
            kp.fresh = 0;
        } else if (kp.t[0] == '-') {
            for (i = 0; i < n; i++)
                kp.t[i] = kp.t[i + 1];
        } else if (n < KP_RULE[rl].len) {
            for (i = n + 1; i; i--)
                kp.t[i] = kp.t[i - 1];
            kp.t[0] = '-';
        }
        return;
    }
    if (ch == '.' && !kp_letters() && !KP_RULE[rl].decs)
        return;                                   /* (whole degrees: the point is grey) */
    if (kp.fresh) {
        kp.t[0] = 0;
        kp.fresh = 0;
        n = 0;
    }
    if (kp_letters()) {
        kp_put(kp.caps && ch >= 'a' && ch <= 'z' ? (char)(ch - 32) : ch);
        return;
    }
    for (i = 0; i < n; i++) {
        if (kp.t[i] == '.')
            dot = 1;
        else if (kp.t[i] != '-' && dot)
            decs++;
        else if (kp.t[i] != '-')
            ints++;
    }
    if (ch == '.') {
        if (dot)
            return;
        if (!ints)
            kp_put('0');
        kp_put('.');
    } else if (!(dot ? decs >= KP_RULE[rl].decs : ints >= KP_RULE[rl].ints)) {
        kp_put(ch);
    }
}

int kp_key(int key)
{
    if (kp.where == KP_CLOSED)
        return 0;
    if (key == KEY_BACK) {
        kp.where = KP_CLOSED;
    } else if (key >= KEY_UP && key <= KEY_RIGHT) {
        kp_move(key);
    } else if (key == KP_SAVE) {
        kp_type(kp_cell(kp.at >> 4, kp.at & 15u));
    } else {
        return 0;
    }
    return 1;
}

uint32_t kp_sig(void)
{
    const uint8_t *b = (const uint8_t *)&kp;
    uint32_t h = 2166136261u;
    if (kp.where == KP_CLOSED)
        return 0;
    for (unsigned i = 0; i < sizeof kp; i++)
        h = (h ^ b[i]) * 16777619u;
    return h | 1u;
}

/* ---- drawing ----------------------------------------------------------------------------------- */

static void kp_frame(uint8_t *fb, int x, int y, int w, int h, unsigned colour)
{
    menu_fill(fb, x, y, w, 1, colour);
    menu_fill(fb, x, y + h - 1, w, 1, colour);
    menu_fill(fb, x, y, 1, h, colour);
    menu_fill(fb, x + w - 1, y, 1, h, colour);
}

static const char *kp_label(char k, char *one)
{
    switch (k) {
    case 'D': return "Del";
    case 'C': return "C";
    case 'S': return "+/-";
    case 'A': return "Aa";
    case 'K': return "OK";
    }
    one[0] = kp.caps && k >= 'a' && k <= 'z' ? (char)(k - 32) : k;
    one[1] = 0;
    return one;
}

static int kp_grey(char k)                        /* a key that types nothing for this setting */
{
    unsigned rl = kp_rule();
    return !kp_letters() && ((k == 'S' && !KP_RULE[rl].sign) || (k == '.' && !KP_RULE[rl].decs));
}

/* the keys of the pad: from (x0, y0), cells of cw x ch with a gap of 3 / of 2, label 4 / 6 pixels down */
static __attribute__((noinline)) void kp_keys(uint8_t *fb, int x0, int y0, int cw, int ch, int gap)
{
    char one[2];
    unsigned w = kp_cols();
    for (unsigned r = 0; r < 4; r++)
        for (unsigned c = 0; c < w; c = c + 1) {
            char k = kp_cell(r, c);
            unsigned span = 1, sel = kp.at == (r << 4 | c);
            const char *s;
            int x = x0 + (int)c * cw, y = y0 + (int)r * ch, kw;
            while (c + span < w && kp_cell(r, c + span) == k)
                span++;
            kw = (int)span * cw - gap;
            menu_fill(fb, x, y, kw, ch - gap, sel ? K_SEL : K_KEY);
            if (sel)                              /* (a frame on the selected key only: each frame is two more colour runs */
                kp_frame(fb, x, y, kw, ch - gap, K_MARK);   /* in every row, and the FPGA keeps about 8192 a frame) */
            s = kp_label(k, one);
            text_draw(fb, x + (kw - (int)text_w(s, 0)) / 2, y + (ch - gap - 14) / 2, s, 0,
                      sel ? K_MARK : kp_grey(k) ? K_DIM : k == 'K' ? K_GOOD : K_TEXT);
            c += span - 1;
        }
}

void kp_draw(uint8_t *fb, int top)
{
    unsigned rl = kp_rule();
    const char *title = kp.bad ? KP_RULE[rl].rule : KP_RULE[rl].title;
    int tw = (int)text_w(kp.t, 0), x;
    if (kp.where == KP_CLOSED)
        return;
    if (kp_letters()) {                           /* across the screen: title, field and hint in one line, the keys under it */
        menu_fill(fb, 0, top, 320, 144, K_BACK);
        menu_fill(fb, 0, top, 320, 1, K_FRAME);
        text_draw(fb, 6, top + 4, title, 0, kp.bad ? K_ALERT : K_MARK);
        menu_fill(fb, 44, top + 2, 60, 18, K_KEY);
        kp_frame(fb, 44, top + 2, 60, 18, K_FRAME);
        x = 48;
        if (kp.fresh && tw)
            menu_fill(fb, x - 1, top + 4, tw + 2, 14, K_SEL);
        text_draw(fb, x, top + 4, kp.t, 0, K_TEXT);
        if (!kp.fresh)
            menu_fill(fb, x + tw + 1, top + 4, 1, 14, K_MARK);
        text_draw(fb, 314 - (int)text_w(KP_HINT, 0), top + 4, KP_HINT, 0, K_DIM);
        kp_keys(fb, 4, top + 24, 24, 30, 2);
        return;
    }
    menu_fill(fb, KP_X0, KP_Y0, KP_W, KP_H, K_BACK);   /* over the side panel */
    kp_frame(fb, KP_X0, KP_Y0, KP_W, KP_H, K_FRAME);
    text_draw(fb, KP_X0 + 6, KP_TITLE_Y, title, 0, kp.bad ? K_ALERT : K_MARK);
    menu_fill(fb, KP_X0 + 6, KP_FIELD_Y - 2, KP_W - 12, 18, K_KEY);
    kp_frame(fb, KP_X0 + 6, KP_FIELD_Y - 2, KP_W - 12, 18, K_FRAME);
    x = KP_X0 + KP_W - 9 - tw;
    if (kp.fresh && tw)
        menu_fill(fb, x - 1, KP_FIELD_Y, tw + 2, 14, K_SEL);
    text_draw(fb, x, KP_FIELD_Y, kp.t, 0, K_TEXT);
    if (!kp.fresh)
        menu_fill(fb, KP_X0 + KP_W - 8, KP_FIELD_Y, 1, 14, K_MARK);
    kp_keys(fb, KP_X0 + 6, KP_KEYS_Y, 41, 26, 3);
    text_draw(fb, KP_X0 + 6, KP_HINT_Y, KP_HINT, 0, K_DIM);
}
