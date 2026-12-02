/* Colour themes; see theme.h. Row 0 is what the stock palette loader FUN_0802FD38 writes to
 * 0xC0..0xCC (it also writes 0xCD, which no framebuffer index shows and no theme touches). */
#include <stdint.h>
#include "fw_api.h"
#include "theme.h"

static const uint16_t PALETTE[THEME_COUNT][13] = {
    {0x3A0C, 0x10A3, 0xFF20, 0x6E3E, 0x07E0, 0xCE9B, 0xF8E0, 0x4A69, 0x2187, 0x7431, 0xFBE4, 0x17DE, 0xB9F7},   /* stock */
    {0x09C2, 0x00C1, 0x3FE2, 0xB7F9, 0x07E8, 0x2DE9, 0xFA69, 0x12E4, 0x0121, 0x1C67, 0xCFED, 0x7FF6, 0x9FF3},   /* Matrix */
    {0x38AC, 0x1045, 0xFA77, 0x2F1F, 0x6FF6, 0xD5DF, 0xFAAE, 0x59D1, 0x1867, 0x9BF9, 0xFF09, 0x5F9F, 0xFC5C},   /* Synthwave */
    {0x396C, 0x18A6, 0xFCF9, 0x9F9F, 0xBFF6, 0xE6BF, 0xFBD2, 0x5A71, 0x20E8, 0xA49A, 0xFF11, 0xA7FE, 0xD53F},   /* Vaporwave */
    {0x3306, 0x09C1, 0x9DE1, 0xE7D9, 0x8D61, 0x8D61, 0xD2C6, 0x3306, 0x09C1, 0x5C45, 0xCEF3, 0x9DE1, 0xCEF3},   /* Game Boy */
};

void theme_write(unsigned n)
{
    if (n >= THEME_COUNT)
        return;
    for (unsigned k = 0; k < 13; k++)
        fw_fpga_write(0xC0 + (int)k, PALETTE[n][k]);
}

const char *theme_name(unsigned n)
{
    static const char *const name[THEME_COUNT] = {"Stock", "Matrix", "Synthwave", "Vaporwave", "Game Boy"};
    return name[n < THEME_COUNT ? n : 0];
}

/* The grid of the plot is drawn by the FPGA in the colour of palette register 0xCD (stock 0x9CD3, a
 * grey; seen on the device: setting it to red turns exactly the grid dots red). No theme writes it;
 * the grid level does, on every pass, because the firmware reloads its palette at the start and on
 * the Auto key. */
#define GRID_REG   0xCD
#define GRID_STOCK 0x9CD3

static unsigned theme_byte(void)
{
    unsigned b = FW_SET_THEME;
    return b & 0xE0u ? 0 : b;
}

unsigned theme_cur(void)
{
    unsigned n = theme_byte() & 7u;
    return n < THEME_COUNT ? n : 0;
}

unsigned theme_grid(void)
{
    return theme_byte() >> 3 & 3u;
}

void theme_set(unsigned n)
{
    FW_SET_THEME = (uint8_t)(theme_grid() << 3 | (n < THEME_COUNT ? n : 0));
}

void theme_grid_write(unsigned g)
{
    static const uint16_t colour[GRID_COUNT] = {GRID_STOCK, 0x4A69, 0x0000, 0xCE79};
    if (g != GRID_NORMAL && g < GRID_COUNT)
        fw_fpga_write(GRID_REG, colour[g]);
}

void theme_grid_set(unsigned g)
{
    FW_SET_THEME = (uint8_t)((g < GRID_COUNT ? g : 0) << 3 | theme_cur());
    if (!theme_grid())
        fw_fpga_write(GRID_REG, GRID_STOCK);      /* back to the stock grey: written once, here */
}

const char *theme_grid_name(unsigned g)
{
    static const char *const name[GRID_COUNT] = {"Normal", "Dim", "Off", "Bright"};
    return name[g < GRID_COUNT ? g : 0];
}
