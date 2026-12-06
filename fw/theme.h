/* Colour themes: the 13 palette entries the firmware can change (framebuffer colour indices 3..15 =
 * FPGA registers 0xC0..0xCC, RGB565; the FPGA draws the traces with entries 5 and 6 as well). The
 * chosen theme is a byte in the stock settings (fw_api.h FW_SET_THEME), so the firmware saves it at
 * power-off and loads it at the start; decode_ui.c writes the registers. The built-in colours are
 * those of the .json files in themes/ in the project root (tools/test_theme.py checks them).
 *
 * Theme numbers: 0..7 the built-in themes, 8..15 the own slots 1..8 (analysis/theme_design.md).
 * An own slot holds the colours and name of a file 1:/THEMEn.TXT on the scope's drive; decode_ui.c
 * loads the files and writes them. The slots live in RAM2, so they are empty after every start
 * until the files are read.
 */
#ifndef THEME_H
#define THEME_H

#include <stdint.h>

#define THEME_BUILTIN 8                            /* Stock, Matrix, Synthwave, Vaporwave, Game Boy, Amber, Ice, High contrast */
#define THEME_OWN     8                            /* own slots 1..8 = theme numbers 8..15 */
#define THEME_COUNT   (THEME_BUILTIN + THEME_OWN)

struct theme_own {
    uint16_t c[13];                                /* palette entries 3..15, RGB565 */
    char     name[16];                             /* up to 15 printable characters */
    uint8_t  used;                                 /* 0 = no theme in this slot */
};
extern struct theme_own theme_slot[THEME_OWN];

/* The 13 registers of theme n: a built-in palette, an own slot's colours, or for an own slot that
 * holds nothing the stock palette. Nothing for n >= THEME_COUNT. */
void        theme_write(unsigned n);
/* The 16 colours of theme n as the screen shows them, RGB565: 0 (transparent: black where nothing is under it) and
 * 2 black, 1 white (NOTES 2026-12-01, palette), 3..15 the theme's (:SNAP? in multimeter mode, decode_ui.c) */
void        theme_palette(unsigned n, uint16_t *pal);
/* The name of theme n: an own slot that holds nothing is "Own 1" .. "Own 8". */
const char *theme_name(unsigned n);
/* The theme after (dir > 0) or before cur in the Theme row: the built-in ones, then the own slots
 * that hold a theme, round. From an empty slot or a number that is none it steps as if it were there. */
unsigned    theme_step(unsigned cur, int dir);
/* Own slot s (0..7) anew: the stock colours, the name "Own s+1", used. */
void        theme_slot_new(unsigned s);
/* An own slot without a name gets "Own s+1". */
void        theme_slot_named(unsigned s);

/* The theme file (1:/THEMEn.TXT): the theme editor's JSON (tools/theme_editor.html, the files in themes/).
 * theme_parse: 1 = text[0..len) is a theme - "format" "hds2202s-theme", "version" 1, all 13 colours
 * "3".."15" as "#RRGGBB"; then out holds it (used = 1; the name, up to 15 characters, characters
 * outside ASCII as '?', "" if it has none). 0 = not one; out is untouched. Blanks, CR LF, a UTF-8
 * BOM, the order of the keys and other keys do not matter.
 * theme_json: t in the editor's layout, NUL-terminated; its length, or 0 if it does not fit in max. */
int         theme_parse(const char *text, unsigned len, struct theme_own *out);
unsigned    theme_json(const struct theme_own *t, char *out, unsigned max);

/* The theme byte of the settings (FW_SET_THEME): bits 0..2 the theme or the own slot, bits 3..4 the
 * grid brightness, bit 5 = an own slot. A byte with bit 6 or 7 set is not ours and reads as Stock /
 * Normal (an older build reads bit 5 that way too). */
enum { GRID_NORMAL, GRID_DIM, GRID_OFF, GRID_BRIGHT, GRID_COUNT };
unsigned    theme_cur(void);                       /* 0..THEME_COUNT-1 */
void        theme_set(unsigned n);                 /* keeps the grid level; a number that is none = Stock */
unsigned    theme_grid(void);                      /* GRID_* */
void        theme_grid_set(unsigned g);            /* keeps the theme; Normal writes the stock grey once */
void        theme_grid_write(unsigned g);          /* palette register 0xCD, the plot's grid; nothing for Normal */
const char *theme_grid_name(unsigned g);

#endif
