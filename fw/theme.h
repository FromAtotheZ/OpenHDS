/* Colour themes: the 13 palette entries the firmware can change (framebuffer colour indices 3..15 =
 * FPGA registers 0xC0..0xCC, RGB565; the FPGA draws the traces with entries 5 and 6 as well). The
 * chosen theme is a byte in the stock settings (fw_api.h FW_SET_THEME), so the firmware saves it at
 * power-off and loads it at the start; decode_ui.c writes the registers. The colours are those of
 * the .json files in themes/ in the project root.
 */
#ifndef THEME_H
#define THEME_H

#define THEME_COUNT 5                              /* 0 = the stock palette, then Matrix, Synthwave, Vaporwave, Game Boy */

void        theme_write(unsigned n);               /* the 13 registers of theme n; nothing if n >= THEME_COUNT */
const char *theme_name(unsigned n);

/* The theme byte of the settings (FW_SET_THEME): bits 0..2 the theme, bits 3..4 the grid brightness.
 * A byte with any of bits 5..7 set is not ours and reads as Stock / Normal. */
enum { GRID_NORMAL, GRID_DIM, GRID_OFF, GRID_BRIGHT, GRID_COUNT };
unsigned    theme_cur(void);                       /* 0..THEME_COUNT-1 */
void        theme_set(unsigned n);                 /* keeps the grid level */
unsigned    theme_grid(void);                      /* GRID_* */
void        theme_grid_set(unsigned g);            /* keeps the theme; Normal writes the stock grey once */
void        theme_grid_write(unsigned g);          /* palette register 0xCD, the plot's grid; nothing for Normal */
const char *theme_grid_name(unsigned g);

#endif
