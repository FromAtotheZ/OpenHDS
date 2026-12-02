/* List menu engine; see menu.h. Draws with the firmware's font 0 (14 x 14 cell) and writes the
 * panel straight into the framebuffer: 320 x 240, 4 bits per pixel, 160 bytes per row, the high
 * nibble is the even x. Colour indices as measured on the device (analysis/NOTES.md, palette):
 * 1 white, 2 black, 3 slate #384060, 5 yellow, 8 light grey #C8D0D8, 10 dark grey #484C48. */
#include <stdint.h>
#include "fw_api.h"
#include "menu.h"
#include "strip.h"

#define FONT     0
#define X_SIDE   140                     /* left edge of the side panel */
#define X_FULL   8
#define X1       313                     /* right edge, both layouts */
#define Y0       22
#define Y1       186
#define Y_TITLE  24
#define Y_ROWS   40
#define ROW_H    18
#define PAD      6
#define C_TEXT   1
#define C_BACK   2
#define C_SEL    3                       /* 4, the button fill, is near-black: invisible on the panel */
#define C_MARK   5
#define C_FRAME  8
#define C_OFF    10                      /* track of a switch that is off */

void menu_fill(uint8_t *fb, int x, int y, int w, int h, unsigned colour)
{
    int x0 = x < 0 ? 0 : x, x1 = x + w > 320 ? 320 : x + w;      /* columns x0 .. x1 - 1 */
    int y0, y1;                                   /* the rows fb stands for: all, or one strip (strip.h) */
    uint8_t both = (uint8_t)(colour << 4 | colour);
    strip_mix(fb, (uint32_t)x << 16 ^ (uint32_t)y, (uint32_t)w << 20 ^ (uint32_t)h << 8 ^ colour);
    fb = strip_view(fb, &y0, &y1);
    if (x0 >= x1)
        return;
    for (int yy = y < y0 ? y0 : y; yy < y + h && yy < y1; yy++) {
        uint8_t *row = fb + (yy - y0) * 160;
        int a = x0, b = x1;
        if (a & 1) {                              /* a lone odd pixel on the left: low nibble */
            row[a / 2] = (uint8_t)((row[a / 2] & 0xF0) | colour);
            a++;
        }
        if (a < b && (b & 1)) {                   /* a lone even pixel on the right: high nibble */
            b--;
            row[b / 2] = (uint8_t)((row[b / 2] & 0x0F) | colour << 4);
        }
        for (int i = a / 2; i < b / 2; i++)       /* whole bytes in between */
            row[i] = both;
    }
}

static int left_edge(const menu_state_t *st)
{
    return st->flags & MENU_FULL ? X_FULL : X_SIDE;
}

int menu_inner_width(const menu_state_t *st)
{
    return X1 - left_edge(st) + 1 - 2 * PAD;
}

static void text_right(uint8_t *fb, int y, const char *s, int colour)
{
    fw_draw_text(X1 - PAD - (int)fw_text_width(s, FONT), y, s, FONT, colour, 0, fb);
}

static char *put_num(char *p, unsigned v)
{
    if (v >= 10)
        p = put_num(p, v / 10);
    *p++ = (char)('0' + v % 10);
    return p;
}

void menu_draw(const menu_state_t *st, const menu_def_t *def, uint8_t *fb)
{
    if (!(st->flags & MENU_OPEN))
        return;
    int x0 = left_edge(st);
    char t[MENU_VALUE_MAX], *p;

    menu_fill(fb, x0, Y0, X1 - x0 + 1, Y1 - Y0 + 1, C_BACK);
    menu_fill(fb, x0, Y0, X1 - x0 + 1, 1, C_FRAME);
    menu_fill(fb, x0, Y1, X1 - x0 + 1, 1, C_FRAME);
    menu_fill(fb, x0, Y0, 1, Y1 - Y0 + 1, C_FRAME);
    menu_fill(fb, X1, Y0, 1, Y1 - Y0 + 1, C_FRAME);
    fw_draw_text(x0 + PAD, Y_TITLE, def->title, FONT, C_MARK, 0, fb);
    p = put_num(t, st->sel + 1u);                 /* "6/12": where the selection is */
    *p++ = '/';
    *put_num(p, def->nrows) = 0;
    text_right(fb, Y_TITLE, t, C_FRAME);

    for (unsigned i = 0; i < MENU_VISIBLE_ROWS && st->top + i < def->nrows; i++) {
        unsigned row = st->top + i;
        int y = Y_ROWS + ROW_H * (int)i, sel = row == st->sel;
        int kind = def->value(row, t), grey = kind & MV_GREY;
        /* A row that does not apply now is dim. When it is the selected one it has no fill either,
         * only an outline: with the fill it looked like a row that works (seen on the device). */
        int ink = grey ? C_OFF : C_TEXT;
        kind &= MV_KIND;
        if (sel && !grey) {
            menu_fill(fb, x0 + 1, y, X1 - x0 - 1, ROW_H, C_SEL);
        } else if (sel) {
            menu_fill(fb, x0 + 2, y, X1 - x0 - 3, 1, C_FRAME);
            menu_fill(fb, x0 + 2, y + ROW_H - 1, X1 - x0 - 3, 1, C_FRAME);
            menu_fill(fb, x0 + 2, y, 1, ROW_H, C_FRAME);
            menu_fill(fb, X1 - 2, y, 1, ROW_H, C_FRAME);
        }
        fw_draw_text(x0 + PAD, y + 2, def->label(row), FONT, ink, 0, fb);
        if (kind == MV_TEXT) {
            text_right(fb, y + 2, t, grey ? ink : sel ? C_MARK : C_TEXT);
        } else {                                  /* a switch: 22 x 10 track, 8 x 8 knob */
            int sx = X1 - PAD - 22, on = kind == MV_ON, lit = on && !grey;
            menu_fill(fb, sx, y + 4, 22, 10, lit ? C_MARK : C_OFF);
            menu_fill(fb, sx + (on ? 13 : 1), y + 5, 8, 8, lit ? C_BACK : C_FRAME);
        }
    }
}

void menu_note(const menu_state_t *st, const char *text, uint8_t *fb)
{
    if (!(st->flags & MENU_OPEN))
        return;
    int x0 = left_edge(st);
    menu_fill(fb, x0 + 1, Y0 + 1, X1 - x0 - 1, Y_ROWS - Y0 - 2, C_MARK);
    fw_draw_text(x0 + PAD, Y_TITLE, text, FONT, C_BACK, 0, fb);
}

int menu_key(menu_state_t *st, const menu_def_t *def, int key)
{
    if (!(st->flags & MENU_OPEN))
        return 0;
    switch (key) {
    case KEY_UP:
        if (st->sel)
            st->sel--;
        break;
    case KEY_DOWN:
        if (st->sel + 1u < def->nrows)
            st->sel++;
        break;
    case KEY_RIGHT:                               /* next value */
        def->change(st->sel, 1);
        break;
    case KEY_LEFT:                                /* previous value */
        def->change(st->sel, -1);
        break;
    case KEY_BACK:
        st->flags &= (uint8_t)~MENU_OPEN;
        return 1;
    default:
        return 0;
    }
    if (st->sel < st->top)                        /* keep the selection in the window */
        st->top = st->sel;
    if (st->sel >= st->top + MENU_VISIBLE_ROWS)
        st->top = (uint8_t)(st->sel - (MENU_VISIBLE_ROWS - 1));
    return 1;
}
