/* List menu: a panel of rows (label left, value right) drawn into the 4 bpp framebuffer and moved
 * through with the arrow keys. Two layouts: a side panel that leaves the left of the plot visible,
 * and a full-width one. The engine knows nothing about what the rows mean; a menu_def_t supplies
 * labels, values and what a change does. Host test: fw/test/test_menu.c.
 */
#ifndef MENU_H
#define MENU_H

#include <stdint.h>

/* menu_state_t.flags. Bits 2..7 belong to whoever owns the state: the engine neither reads nor
 * changes them. (The state decode_ui.c keeps has no MENU_FULL either: scope_lists.h uses bits 1..7,
 * and draws from a copy that has the layout bit of the Menu style setting.) */
enum { MENU_OPEN = 1, MENU_FULL = 2 };
/* What a row's value is. MV_GREY added to it: the row does not apply right now; it is drawn dim,
 * with an outline in place of the fill while it is the selected row (the menu's change routine is
 * still called for it, and does nothing). Bits 4 and up of a value routine's result are the
 * owner's (scope_lists.c: why the row is greyed); the engine ignores them. */
enum { MV_TEXT, MV_OFF, MV_ON, MV_KIND = 3, MV_GREY = 4 };
/* key codes as the firmware's key task delivers them (analysis/device/mcu_peripherals.md 5.2).
 * Seen on the device: 13 is the left arrow, 14 the right one (11 up, 12 down). */
enum { KEY_BACK = 8, KEY_UP = 11, KEY_DOWN = 12, KEY_LEFT = 13, KEY_RIGHT = 14 };
#define MENU_VISIBLE_ROWS 8
#define MENU_VALUE_MAX 20                         /* value text buffer, with the NUL */

typedef struct {
    uint8_t flags;
    uint8_t sel;                                  /* selected row */
    uint8_t top;                                  /* first visible row */
} menu_state_t;

typedef struct {
    const char *title;
    uint8_t nrows;
    const char *(*label)(unsigned row);
    int  (*value)(unsigned row, char *out);       /* MV_*; MV_TEXT fills out (MENU_VALUE_MAX) */
    void (*change)(unsigned row, int dir);        /* dir +1 (right arrow) / -1 (left arrow) */
} menu_def_t;

/* 1 if the key was used (only while open: up / down move the selection, right / left change the
 * selected row's value forward / backward, back closes) */
int  menu_key(menu_state_t *st, const menu_def_t *def, int key);
void menu_draw(const menu_state_t *st, const menu_def_t *def, uint8_t *fb);
/* A notice in place of the title line of an open menu: a banner in the marker colour with the text
 * in the background colour (call it after menu_draw). The text has the whole inner width. */
void menu_note(const menu_state_t *st, const char *text, uint8_t *fb);
int  menu_inner_width(const menu_state_t *st);    /* pixels for label + value in the current layout */
/* fill a rectangle of the 4 bpp framebuffer with a colour index, clipped to the screen, or to the
 * strip when fb is a strip pointer (strip.h) */
void menu_fill(uint8_t *fb, int x, int y, int w, int h, unsigned colour);

/* Text with the degree sign: one '\1' in s is drawn as a small ring in the text's colour (the stock fonts have no
 * degree sign), "25 \1C" = 25 degrees C; at most 15 characters in front of it. Fonts 0 to 4; the rest of s goes to
 * the stock routine (a text without a ring whole, as before). text_draw returns the x behind the text. */
unsigned text_w(const char *s, int font);
int  text_draw(uint8_t *fb, int x, int y, const char *s, int font, int colour);

#endif
