/* Colour themes; see theme.h. Row 0 is what the stock palette loader FUN_0802FD38 writes to
 * 0xC0..0xCC (it also writes 0xCD, which no framebuffer index shows and no theme touches). */
#include <stdint.h>
#include "fw_api.h"
#include "ram2.h"
#include "theme.h"

RAM2 struct theme_own theme_slot[THEME_OWN];

static const uint16_t PALETTE[THEME_BUILTIN][13] = {
    {0x3A0C, 0x10A3, 0xFF20, 0x6E3E, 0x07E0, 0xCE9B, 0xF8E0, 0x4A69, 0x2187, 0x7431, 0xFBE4, 0x17DE, 0xB9F7},   /* stock */
    {0x09C2, 0x00C1, 0x3FE2, 0xB7F9, 0x07E8, 0x2DE9, 0xFA69, 0x12E4, 0x0121, 0x1C67, 0xCFED, 0x7FF6, 0x9FF3},   /* Matrix */
    {0x38AC, 0x1045, 0xFA77, 0x2F1F, 0x6FF6, 0xD5DF, 0xFAAE, 0x59D1, 0x1867, 0x9BF9, 0xFF09, 0x5F9F, 0xFC5C},   /* Synthwave */
    {0x396C, 0x18A6, 0xFCF9, 0x9F9F, 0xBFF6, 0xE6BF, 0xFBD2, 0x5A71, 0x20E8, 0xA49A, 0xFF11, 0xA7FE, 0xD53F},   /* Vaporwave */
    {0x3306, 0x09C1, 0x9DE1, 0xE7D9, 0x8D61, 0x8D61, 0xD2C6, 0x3306, 0x09C1, 0x5C45, 0xCEF3, 0x9DE1, 0xCEF3},   /* Game Boy */
    {0x3900, 0x1060, 0xFD80, 0xFF36, 0xFE27, 0xDCC5, 0xFAA6, 0x6A22, 0x20A0, 0xABA5, 0xFBC3, 0xFED1, 0xED0D},   /* Amber */
    {0x0988, 0x00C4, 0xEFDF, 0x2D5F, 0x7F9C, 0x9EBD, 0xFA47, 0x2ACE, 0x0926, 0x5CD7, 0xFB47, 0xB79F, 0xBD3F},   /* Ice */
    {0x09F5, 0x0000, 0xFF60, 0x06DF, 0x07EB, 0xFFFF, 0xF965, 0x6B6D, 0x18E3, 0xA514, 0xFCC0, 0x07FC, 0xFAFE},   /* High contrast */
};

static const struct theme_own *own(unsigned n)   /* the own slot of theme n, if it holds a theme */
{
    return n >= THEME_BUILTIN && n < THEME_COUNT && theme_slot[n - THEME_BUILTIN].used ? &theme_slot[n - THEME_BUILTIN] : 0;
}

void theme_write(unsigned n)
{
    const struct theme_own *t = own(n);
    const uint16_t *c = t ? t->c : PALETTE[n < THEME_BUILTIN ? n : 0];
    if (n >= THEME_COUNT)
        return;
    for (unsigned k = 0; k < 13; k++)
        fw_fpga_write(0xC0 + (int)k, c[k]);
}

void theme_palette(unsigned n, uint16_t *pal)
{
    const struct theme_own *t = own(n);
    const uint16_t *c = t ? t->c : PALETTE[n < THEME_BUILTIN ? n : 0];
    pal[0] = pal[2] = 0;
    pal[1] = 0xFFFF;
    for (unsigned k = 0; k < 13; k++)
        pal[3 + k] = c[k];
}

const char *theme_name(unsigned n)
{
    static const char *const name[THEME_BUILTIN] = {"Stock", "Matrix", "Synthwave", "Vaporwave", "Game Boy", "Amber", "Ice", "High contrast"};
    static const char *const empty[THEME_OWN] = {"Own 1", "Own 2", "Own 3", "Own 4", "Own 5", "Own 6", "Own 7", "Own 8"};
    const struct theme_own *t = own(n);
    if (t)
        return t->name;
    return n < THEME_BUILTIN ? name[n] : n < THEME_COUNT ? empty[n - THEME_BUILTIN] : name[0];
}

unsigned theme_step(unsigned cur, int dir)
{
    unsigned n = cur < THEME_COUNT ? cur : 0;
    for (unsigned k = 0; k < THEME_COUNT; k++) {
        n = (n + (dir > 0 ? 1u : THEME_COUNT - 1u)) % THEME_COUNT;
        if (n < THEME_BUILTIN || own(n))
            return n;
    }
    return 0;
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
    return b & 0xC0u ? 0 : b;
}

unsigned theme_cur(void)
{
    unsigned b = theme_byte();
    return (b & 0x20u ? THEME_BUILTIN : 0u) + (b & 7u);
}

unsigned theme_grid(void)
{
    return theme_byte() >> 3 & 3u;
}

static unsigned theme_bits(unsigned n)            /* bits 0..2 and 5 of the byte for theme n */
{
    return n >= THEME_COUNT ? 0 : n >= THEME_BUILTIN ? 0x20u | (n - THEME_BUILTIN) : n;
}

void theme_set(unsigned n)
{
    FW_SET_THEME = (uint8_t)(theme_grid() << 3 | theme_bits(n));
}

void theme_grid_write(unsigned g)
{
    static const uint16_t colour[GRID_COUNT] = {GRID_STOCK, 0x4A69, 0x0000, 0xCE79};
    if (g != GRID_NORMAL && g < GRID_COUNT)
        fw_fpga_write(GRID_REG, colour[g]);
}

void theme_grid_set(unsigned g)
{
    FW_SET_THEME = (uint8_t)((g < GRID_COUNT ? g : 0) << 3 | theme_bits(theme_cur()));
    if (!theme_grid())
        fw_fpga_write(GRID_REG, GRID_STOCK);      /* back to the stock grey: written once, here */
}

const char *theme_grid_name(unsigned g)
{
    static const char *const name[GRID_COUNT] = {"Normal", "Dim", "Off", "Bright"};
    return name[g < GRID_COUNT ? g : 0];
}

/* ---- the theme file ------------------------------------------------------------------------------ */

struct jscan {
    const char *p, *end;
};

static int js_ws(struct jscan *j)                 /* past blanks and line ends: the next character, or -1 (a UTF-8 BOM is */
{                                                 /* skipped by theme_parse's loop, as everything that starts no key) */
    while (j->p < j->end) {
        unsigned c = (uint8_t)*j->p;
        if (c != ' ' && c != '\t' && c != '\r' && c != '\n')
            return (int)c;
        j->p++;
    }
    return -1;
}

/* The string that starts at j->p (a '"'): up to max - 1 of its characters into out; "\x" is x; outside
 * 0x20..0x7E is '?'. 1 = it ended with its '"'. */
static int js_str(struct jscan *j, char *out, unsigned max)
{
    unsigned n = 0;
    j->p++;
    while (j->p < j->end) {
        unsigned c = (uint8_t)*j->p++;
        if (c == '"') {
            out[n] = 0;
            return 1;
        }
        if (c == '\\') {
            if (j->p >= j->end)
                break;
            c = (uint8_t)*j->p++;
        }
        if (c < 0x20 || c > 0x7E)
            c = '?';
        if (n + 1 < max)
            out[n++] = (char)c;
    }
    out[n] = 0;
    return 0;
}

static int same(const char *a, const char *b)
{
    while (*a && *a == *b)
        a++, b++;
    return *a == *b;
}

static int hex(int c)                             /* 0..15, or -1 */
{
    return c >= '0' && c <= '9' ? c - '0' : (c | 0x20) >= 'a' && (c | 0x20) <= 'f' ? (c | 0x20) - 'a' + 10 : -1;
}

static int rgb565(const char *v)                  /* "#RRGGBB" -> RGB565, or -1 */
{
    unsigned rgb = 0;
    if (v[0] != '#')
        return -1;
    for (unsigned i = 1; i <= 6; i++) {
        int d = hex(v[i]);
        if (d < 0)
            return -1;
        rgb = rgb << 4 | (unsigned)d;
    }
    if (v[7])
        return -1;
    return (int)((rgb >> 19 & 31u) << 11 | (rgb >> 10 & 63u) << 5 | (rgb >> 3 & 31u));
}

int theme_parse(const char *text, unsigned len, struct theme_own *out)
{
    struct jscan j = {text, text + len};
    struct theme_own t;
    char key[8], val[16];
    unsigned depth = 0, got = 0, format = 0, version = 0, colours = 0;
    int c;
    for (unsigned i = 0; i < sizeof t.name; i++)
        t.name[i] = 0;
    while ((c = js_ws(&j)) >= 0) {
        if (c == '{' || c == '}') {
            depth += c == '{' ? 1u : -1u;
            if (depth < 2)
                colours = 0;
            j.p++;
            continue;
        }
        if (c != '"') {                           /* , : and whatever is not a key */
            j.p++;
            continue;
        }
        if (!js_str(&j, key, sizeof key))
            return 0;
        if (js_ws(&j) != ':')
            continue;
        j.p++;
        c = js_ws(&j);
        if (c == '{') {
            colours = depth == 1 && same(key, "colours");
            continue;
        }
        if (c >= '0' && c <= '9') {
            unsigned v = 0;
            while (j.p < j.end && *j.p >= '0' && *j.p <= '9' && v < 1000)
                v = v * 10 + (unsigned)(*j.p++ - '0');
            if (depth == 1 && same(key, "version"))
                version = v;
            continue;
        }
        if (c != '"')
            continue;
        if (!js_str(&j, val, sizeof val))
            return 0;
        if (depth == 1 && same(key, "format")) {
            format = same(val, "hds2202s-theme");
        } else if (depth == 1 && same(key, "name")) {
            unsigned i = 0;
            for (; val[i] && i < sizeof t.name - 1; i++)
                t.name[i] = val[i];
            for (; i < sizeof t.name; i++)        /* (the rest zero: a slot is the same whatever was there before) */
                t.name[i] = 0;
        } else if (depth == 2 && colours) {     /* a key that is no entry 3..15 is left alone (a later page may add one); */
            unsigned n = (unsigned)hex(key[0]);   /* a value that is no #RRGGBB leaves its entry missing: then no theme */
            int v = rgb565(val);
            if (key[0] && key[1])
                n = n * 10 + (unsigned)hex(key[1]);
            if (n < 3 || n > 15 || (key[0] && key[1] && key[2]) || v < 0)
                continue;
            t.c[n - 3] = (uint16_t)v;
            got |= 1u << (n - 3);
        }
    }
    if (!format || version != 1 || got != 0x1FFFu)
        return 0;
    for (unsigned k = 0; k < 13; k++)
        out->c[k] = t.c[k];
    for (unsigned i = 0; i < sizeof t.name; i++)
        out->name[i] = t.name[i];
    out->used = 1;
    return 1;
}

static char *jput(char *p, const char *end, const char *s)   /* (never past end; p may run past it to say "too long") */
{
    for (; *s; s++, p++)
        if (p < end)
            *p = *s;
    return p;
}

unsigned theme_json(const struct theme_own *t, char *out, unsigned max)
{
    static const char digits[] = "0123456789ABCDEF";
    const char *end = out + max;
    char *p = jput(out, end, "{\n  \"format\": \"hds2202s-theme\",\n  \"version\": 1,\n  \"name\": \"");
    for (unsigned i = 0; i < sizeof t->name && t->name[i]; i++) {
        char e[3] = {'\\', t->name[i], 0};
        p = jput(p, end, t->name[i] == '"' || t->name[i] == '\\' ? e : e + 1);
    }
    p = jput(p, end, "\",\n  \"author\": \"\",\n  \"colours\": {\n");
    for (unsigned k = 0; k < 13; k++) {
        unsigned v = t->c[k], r = v >> 11, g = v >> 5 & 63u, b = v & 31u, n = k + 3;
        unsigned rgb = (r << 3 | r >> 2) << 16 | (g << 2 | g >> 4) << 8 | (b << 3 | b >> 2);
        char e[24] = "    \"", *q = e + 5;      /* (the longest line: 4 blanks, "15": "#RRGGBB" = 19 characters) */
        if (n >= 10)
            *q++ = '1';
        *q++ = (char)('0' + n % 10);
        *q++ = '"';
        *q++ = ':';
        *q++ = ' ';
        *q++ = '"';
        *q++ = '#';
        for (int s = 20; s >= 0; s -= 4)
            *q++ = digits[rgb >> s & 15u];
        *q++ = '"';
        *q = 0;
        p = jput(p, end, e);
        p = jput(p, end, k < 12 ? ",\n" : "\n");
    }
    p = jput(p, end, "  }\n}\n");
    if (p >= end)
        return 0;
    *p = 0;
    return (unsigned)(p - out);
}

void theme_slot_named(unsigned s)
{
    if (s < THEME_OWN && !theme_slot[s].name[0]) {
        const char *n = "Own 1";
        for (unsigned i = 0; i < 6; i++)
            theme_slot[s].name[i] = i == 4 ? (char)('1' + s) : n[i];
    }
}

void theme_slot_new(unsigned s)
{
    if (s >= THEME_OWN)
        return;
    for (unsigned k = 0; k < 13; k++)
        theme_slot[s].c[k] = PALETTE[0][k];
    for (unsigned i = 0; i < sizeof theme_slot[s].name; i++)
        theme_slot[s].name[i] = 0;
    theme_slot_named(s);
    theme_slot[s].used = 1;
}

