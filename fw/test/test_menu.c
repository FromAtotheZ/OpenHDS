/* Host test for the list-menu engine fw/menu.c.
 *
 *   gcc -O2 -Wall -Wno-unused-function -I.. -o test_menu test_menu.c && ./test_menu
 *
 * The firmware's text routines are faked (every character is 7 pixels wide, draw calls are
 * recorded); the framebuffer has canary bytes on both sides.
 */
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define FW_API_H
struct draw { int x, y, colour; char text[32]; };
static struct draw drawn[64];
static unsigned n_draws;
static void f_draw_text(int x, int y, const char *s, int font, int colour, int bg, void *fb)
{
    (void)font; (void)bg; (void)fb;
    if (n_draws < 64) {
        drawn[n_draws].x = x;
        drawn[n_draws].y = y;
        drawn[n_draws].colour = colour;
        snprintf(drawn[n_draws].text, sizeof drawn[0].text, "%s", s);
    }
    n_draws++;
}
static unsigned f_text_width(const char *s, int font) { (void)font; return 7u * (unsigned)strlen(s); }
#define fw_draw_text  f_draw_text
#define fw_text_width f_text_width

#define FB_BYTES 38400
static uint8_t mem[64 + FB_BYTES + 64];
#define FW_FB (mem + 64)                          /* the framebuffer: strip pointers are FW_FB + 1, 3 .. 25 (fw/strip.h) */
static uint32_t f_hash;
#define STRIP_HASH (f_hash)

#include "../menu.c"

static int failures;
#define CHECK(cond, ...) do { if (!(cond)) { failures++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

static uint8_t *const fb = mem + 64;

static int pixel(int x, int y)
{
    uint8_t b = fb[y * 160 + x / 2];
    return x & 1 ? b & 15 : b >> 4;
}

static int canaries_ok(void)
{
    for (int i = 0; i < 64; i++)
        if (mem[i] != 0x5A || mem[64 + FB_BYTES + i] != 0x5A)
            return 0;
    return 1;
}

static const struct draw *find(const char *text)
{
    for (unsigned i = 0; i < n_draws && i < 64; i++)
        if (!strcmp(drawn[i].text, text))
            return &drawn[i];
    return 0;
}

/* a 12-row menu: row 3 is a switch that is on, row 4 one that is off, the rest show "v<row>" */
static int last_row = -1, last_dir;
static const char *t_label(unsigned row)
{
    static char b[12];
    snprintf(b, sizeof b, "row %u", row);
    return b;
}
static int t_value(unsigned row, char *out)
{
    if (row == 3)
        return MV_ON;
    if (row == 4)
        return MV_OFF;
    snprintf(out, MENU_VALUE_MAX, "v%u", row);
    return MV_TEXT;
}
static void t_change(unsigned row, int dir) { last_row = (int)row; last_dir = dir; }
static const menu_def_t def = {"TEST", 12, t_label, t_value, t_change};
/* the same values, but rows 1, 3, 4 and 6 do not apply right now */
static int g_value(unsigned row, char *out)
{
    int kind = t_value(row, out);
    return row == 1 || row == 3 || row == 4 || row == 6 ? kind | MV_GREY : kind;
}

int main(void)
{
    menu_state_t st = {MENU_OPEN, 0, 0};

    /* keys */
    CHECK(menu_key(&st, &def, KEY_UP) == 1 && st.sel == 0 && st.top == 0, "up at the top: sel %u top %u", st.sel, st.top);
    for (int i = 0; i < 9; i++)
        menu_key(&st, &def, KEY_DOWN);
    CHECK(st.sel == 9 && st.top == 2, "after 9 down: sel %u top %u", st.sel, st.top);
    for (int i = 0; i < 9; i++)
        menu_key(&st, &def, KEY_DOWN);
    CHECK(st.sel == 11 && st.top == 4, "at the bottom: sel %u top %u", st.sel, st.top);
    for (int i = 0; i < 8; i++)
        menu_key(&st, &def, KEY_UP);
    CHECK(st.sel == 3 && st.top == 3, "back up: sel %u top %u", st.sel, st.top);
    st.sel = 11;
    st.top = 4;
    /* on the device key 14 is the right arrow and 13 the left one: right = next value, left = previous */
    CHECK(KEY_LEFT == 13 && KEY_RIGHT == 14 && KEY_UP == 11 && KEY_DOWN == 12, "arrow key codes");
    CHECK(menu_key(&st, &def, KEY_RIGHT) == 1 && last_row == 11 && last_dir == 1, "right (14): row %d dir %d", last_row, last_dir);
    CHECK(menu_key(&st, &def, KEY_LEFT) == 1 && last_row == 11 && last_dir == -1, "left (13): row %d dir %d", last_row, last_dir);
    CHECK(menu_key(&st, &def, 1) == 0 && menu_key(&st, &def, 18) == 0 && (st.flags & MENU_OPEN), "other keys are not ours");
    CHECK(menu_key(&st, &def, KEY_BACK) == 1 && !(st.flags & MENU_OPEN), "back closes");
    last_row = -1;
    CHECK(menu_key(&st, &def, KEY_BACK) == 0 && menu_key(&st, &def, KEY_DOWN) == 0 && menu_key(&st, &def, KEY_RIGHT) == 0 &&
          menu_key(&st, &def, KEY_LEFT) == 0 && st.sel == 11 && last_row == -1, "closed: nothing handled");

    /* closed: nothing drawn */
    memset(mem, 0x5A, sizeof mem);
    memset(fb, 0xEE, FB_BYTES);
    n_draws = 0;
    menu_draw(&st, &def, fb);
    int touched = 0;
    for (int i = 0; i < FB_BYTES; i++)
        touched |= fb[i] != 0xEE;
    CHECK(!touched && !n_draws, "closed menu drew something");

    /* open, both layouts: rows 2..9 visible, row 5 selected */
    for (int full = 0; full < 2; full++) {
        int x0 = full ? 8 : 140;
        st = (menu_state_t){(uint8_t)(MENU_OPEN | (full ? MENU_FULL : 0)), 5, 2};
        memset(mem, 0x5A, sizeof mem);
        memset(fb, 0xEE, FB_BYTES);
        n_draws = 0;
        menu_draw(&st, &def, fb);
        CHECK(canaries_ok(), "layout %d wrote outside the framebuffer", full);
        CHECK(pixel(x0 - 1, 100) == 0xE && pixel(314, 100) == 0xE && pixel(200, 21) == 0xE && pixel(200, 187) == 0xE,
              "layout %d: pixels outside the panel changed", full);
        CHECK(pixel(x0, 100) == 8 && pixel(313, 100) == 8 && pixel(200, 22) == 8 && pixel(200, 186) == 8, "layout %d: border", full);
        CHECK(pixel(x0 + 3, 59) == 2, "layout %d: row background %d", full, pixel(x0 + 3, 59));
        CHECK(pixel(x0 + 3, 95) == 3 && pixel(310, 110) == 3, "layout %d: selected row fill %d", full, pixel(x0 + 3, 95));
        const struct draw *d = find("TEST");
        CHECK(d && d->colour == 5 && d->x == x0 + 6 && d->y == 24, "layout %d: title", full);
        d = find("6/12");
        CHECK(d && d->x + 7 * 4 == 307, "layout %d: position text", full);
        CHECK(!find("row 1") && !find("row 10"), "layout %d: rows outside the window drawn", full);
        for (unsigned r = 2; r <= 9; r++) {
            char name[12], val[8];
            snprintf(name, sizeof name, "row %u", r);
            snprintf(val, sizeof val, "v%u", r);
            d = find(name);
            CHECK(d && d->x == x0 + 6 && d->y == 40 + 18 * (int)(r - 2) + 2 && d->colour == 1, "layout %d: label %s", full, name);
            if (r == 3 || r == 4)
                continue;
            d = find(val);
            CHECK(d && d->x + 7 * (int)strlen(val) == 307 && d->colour == (r == 5 ? 5 : 1),
                  "layout %d: value %s at %d colour %d", full, val, d ? d->x : -1, d ? d->colour : -1);
        }
        /* switches: 22 x 10 track from x 285, 4 px below the row top; 8 x 8 knob */
        CHECK(pixel(287, 58 + 5) == 5 && pixel(300, 58 + 7) == 2, "layout %d: on switch %d %d", full, pixel(287, 63), pixel(300, 65));
        CHECK(pixel(303, 76 + 5) == 10 && pixel(288, 76 + 7) == 8, "layout %d: off switch %d %d", full, pixel(303, 81), pixel(288, 83));
        CHECK(!find("v3") && !find("v4"), "layout %d: switch rows also drew text", full);
    }
    st = (menu_state_t){MENU_OPEN, 0, 0};
    CHECK(menu_inner_width(&st) == 162, "side inner width %d", menu_inner_width(&st));
    st.flags |= MENU_FULL;
    CHECK(menu_inner_width(&st) == 294, "full inner width %d", menu_inner_width(&st));

    /* a short menu: no scrolling, nothing below the last row */
    static const menu_def_t small = {"S", 3, t_label, t_value, t_change};
    st = (menu_state_t){MENU_OPEN, 2, 0};
    CHECK(menu_key(&st, &small, KEY_DOWN) == 1 && st.sel == 2 && st.top == 0, "short menu: sel %u top %u", st.sel, st.top);
    n_draws = 0;
    menu_draw(&st, &small, fb);
    CHECK(find("row 2") && !find("row 3"), "short menu drew a row it does not have");

    /* greyed rows (a setting that does not apply right now): label and value in the dim colour,
     * also on the selected row, which then has an outline in place of the fill, so that it cannot be
     * taken for a row that works; a greyed switch has no yellow. Rows 1 and 6 of this menu are
     * greyed texts, row 3 a greyed switch that is on, row 4 one that is off. */
    static const menu_def_t greyed = {"G", 8, t_label, g_value, t_change};
    for (int full = 0; full < 2; full++)
        for (unsigned sel = 0; sel < 8; sel++) {
            int x0 = full ? 8 : 140;
            st = (menu_state_t){(uint8_t)(MENU_OPEN | (full ? MENU_FULL : 0)), (uint8_t)sel, 0};
            memset(mem, 0x5A, sizeof mem);
            memset(fb, 0xEE, FB_BYTES);
            n_draws = 0;
            menu_draw(&st, &greyed, fb);
            CHECK(canaries_ok(), "greyed, layout %d sel %u: wrote outside the framebuffer", full, sel);
            for (unsigned r = 0; r < 8; r++) {
                char name[12], val[8];
                int grey = r == 1 || r == 3 || r == 4 || r == 6, want = grey ? 10 : 1, y = 40 + 18 * (int)r;
                int fill = r == sel && !grey ? 3 : 2;    /* the row's background: the fill only on a selected row that applies */
                /* the outline of a selected greyed row: one pixel, light grey, two pixels inside the panel's frame */
                int ring = r == sel && grey ? 8 : fill;
                snprintf(name, sizeof name, "row %u", r);
                snprintf(val, sizeof val, "v%u", r);
                const struct draw *d = find(name);
                CHECK(d && d->colour == want, "sel %u: label of row %u in colour %d, want %d", sel, r, d ? d->colour : -1, want);
                CHECK(pixel(x0 + 4, y + 9) == fill && pixel(250, y + 16) == fill, "layout %d sel %u: background of row %u is %d, want %d", full, sel, r,
                      pixel(x0 + 4, y + 9), fill);
                CHECK(pixel(x0 + 2, y + 9) == ring && pixel(311, y + 9) == ring && pixel(200, y) == ring && pixel(200, y + 17) == ring,
                      "layout %d sel %u: outline of row %u is %d %d %d %d, want %d", full, sel, r, pixel(x0 + 2, y + 9), pixel(311, y + 9),
                      pixel(200, y), pixel(200, y + 17), ring);
                CHECK(pixel(x0 + 1, y + 9) == fill && pixel(312, y + 9) == fill && pixel(200, y + 1) == fill,
                      "layout %d sel %u: the outline of row %u is thicker than a pixel or touches the frame", full, sel, r);
                if (r == 3 || r == 4)
                    continue;
                d = find(val);
                CHECK(d && d->colour == (grey ? 10 : r == sel ? 5 : 1), "sel %u: value of row %u in colour %d", sel, r, d ? d->colour : -1);
            }
            /* row 3 (y 94): on, greyed - dim track, light knob at the right; row 4 (y 112): off, greyed */
            CHECK(pixel(287, 94 + 5) == 10 && pixel(300, 94 + 7) == 8, "sel %u: greyed on switch %d %d", sel, pixel(287, 99), pixel(300, 101));
            CHECK(pixel(303, 112 + 5) == 10 && pixel(288, 112 + 7) == 8, "sel %u: greyed off switch %d %d", sel, pixel(303, 117), pixel(288, 119));
            CHECK(!find("v3") && !find("v4"), "sel %u: a greyed switch drew text", sel);
            CHECK(pixel(x0, 100) == 8 && pixel(313, 100) == 8 && pixel(x0 - 1, 100) == 0xE, "layout %d sel %u: the panel's frame", full, sel);
        }
    /* a greyed row can be selected, and its keys still reach the menu's change routine (which then
     * does nothing): the engine does not decide what a row may do */
    st = (menu_state_t){MENU_OPEN, 0, 0};
    last_row = -1;
    CHECK(menu_key(&st, &greyed, KEY_DOWN) == 1 && st.sel == 1 && menu_key(&st, &greyed, KEY_RIGHT) == 1 && last_row == 1,
          "greyed row: sel %u, change for row %d", st.sel, last_row);

    /* bits 2..7 of the flags belong to whoever owns the state (which list it holds): the engine
     * neither reads nor changes them */
    st = (menu_state_t){(uint8_t)(MENU_OPEN | 0xFC), 1, 0};
    menu_key(&st, &def, KEY_DOWN);
    menu_key(&st, &def, KEY_RIGHT);
    CHECK(st.flags == (MENU_OPEN | 0xFC) && st.sel == 2 && menu_inner_width(&st) == 162, "owner bits: flags %02X", st.flags);
    memset(fb, 0xEE, FB_BYTES);
    n_draws = 0;
    menu_draw(&st, &def, fb);
    CHECK(find("TEST") && find("3/12") && pixel(140, 100) == 8, "owner bits set: the side panel was not drawn");
    CHECK(menu_key(&st, &def, KEY_BACK) == 1 && st.flags == 0xFC, "Back with owner bits: flags %02X", st.flags);

    /* a notice: a banner over the title line (in place of the title and the position), in both
     * layouts; the rows are left alone, nothing outside the panel, nothing while the menu is closed */
    for (int full = 0; full < 2; full++) {
        int x0 = full ? 8 : 140;
        st = (menu_state_t){(uint8_t)(MENU_OPEN | (full ? MENU_FULL : 0)), 0, 0};
        memset(mem, 0x5A, sizeof mem);
        memset(fb, 0xEE, FB_BYTES);
        n_draws = 0;
        menu_draw(&st, &def, fb);
        menu_note(&st, "Not while stopped", fb);
        const struct draw *d = find("Not while stopped");
        CHECK(canaries_ok(), "note, layout %d: wrote outside the framebuffer", full);
        CHECK(d && d->x == x0 + 6 && d->y == 24 && d->colour == 2, "note, layout %d: text at %d,%d colour %d", full, d ? d->x : -1, d ? d->y : -1,
              d ? d->colour : -1);
        CHECK(n_draws && !strcmp(drawn[(n_draws < 64 ? n_draws : 64) - 1].text, "Not while stopped"), "note, layout %d: not drawn last", full);
        CHECK(pixel(x0 + 1, 23) == 5 && pixel(312, 23) == 5 && pixel(x0 + 1, 38) == 5 && pixel(312, 38) == 5 && pixel(200, 30) == 5,
              "note, layout %d: banner %d %d %d %d", full, pixel(x0 + 1, 23), pixel(312, 23), pixel(x0 + 1, 38), pixel(312, 38));
        CHECK(pixel(x0, 30) == 8 && pixel(313, 30) == 8 && pixel(200, 22) == 8 && pixel(x0 - 1, 30) == 0xE && pixel(314, 30) == 0xE &&
              pixel(200, 21) == 0xE, "note, layout %d: the banner touched the frame or went outside", full);
        CHECK(pixel(x0 + 3, 39) == 2 && pixel(x0 + 3, 41) == 3 && pixel(x0 + 3, 59) == 2, "note, layout %d: the rows changed: %d %d %d", full,
              pixel(x0 + 3, 39), pixel(x0 + 3, 41), pixel(x0 + 3, 59));
    }
    st = (menu_state_t){0, 0, 0};
    memset(fb, 0xEE, FB_BYTES);
    n_draws = 0;
    menu_note(&st, "Not while stopped", fb);
    touched = 0;
    for (int i = 0; i < FB_BYTES; i++)
        touched |= fb[i] != 0xEE;
    CHECK(!touched && !n_draws, "a note was drawn for a closed menu");

    /* strips (fw/strip.h): a strip pointer makes menu_fill and menu_draw write that strip's rows only,
     * at the start of the buffer; all strips together are the picture the plain pointer gives; every
     * call with a strip pointer goes into the hash, drawn or not. The list in both layouts, then
     * 300 random rectangles (also off-screen and empty ones). */
    {
        static uint8_t ref[FB_BYTES], got[FB_BYTES];
        unsigned seed = 12345, bad_outside = 0, bad_canary = 0, bad_pic = 0, bad_hash = 0, cases = 0;
        for (int c = 0; c < 302; c++) {
            int x = 0, y = 0, w = 0, h = 0;
            unsigned col = 0;
            uint32_t hash0 = 0;
            if (c >= 2) {
                int r[5];
                for (int i = 0; i < 5; i++) {
                    seed = seed * 1103515245u + 12345u;
                    r[i] = (int)(seed >> 16 & 0x3FF);
                }
                x = r[0] % 400 - 40, y = r[1] % 320 - 40, w = r[2] % 200 - 10, h = r[3] % 150 - 10, col = (unsigned)r[4] & 15;
            }
            st = (menu_state_t){(uint8_t)(MENU_OPEN | (c == 1 ? MENU_FULL : 0)), 5, 2};
            for (int pass = 0; pass < 4; pass++) {       /* the plain pointer, 8 strips of 30 rows, 4 of 60, the one that draws nothing */
                int rows = pass == 0 ? 240 : pass == 1 ? 30 : pass == 2 ? 60 : 240, tag0 = pass == 0 ? 0 : pass == 1 ? 1 : pass == 2 ? 17 : 25;
                for (int k = 0; k < 240 / rows; k++) {
                    memset(mem, 0x5A, sizeof mem);
                    memset(fb, 0xEE, FB_BYTES);
                    f_hash = 0;
                    if (c < 2)
                        menu_draw(&st, &def, fb + tag0 + 2 * k);
                    else
                        menu_fill(fb + tag0 + 2 * k, x, y, w, h, col);
                    for (int i = pass == 3 ? 0 : rows * 160; i < FB_BYTES; i++)
                        bad_outside += fb[i] != 0xEE;
                    bad_canary += !canaries_ok();
                    if (pass == 0)
                        bad_hash += f_hash != 0;         /* the stock pointer: no hash */
                    else if (pass == 1 && k == 0)
                        hash0 = f_hash;
                    else
                        bad_hash += f_hash != hash0 || !hash0;   /* the same calls, whatever the strip */
                    if (pass < 3)
                        memcpy((pass ? got : ref) + k * rows * 160, fb, (size_t)rows * 160);
                }
                if (pass == 1 || pass == 2)
                    bad_pic += memcmp(got, ref, FB_BYTES) != 0;
            }
            cases++;
        }
        CHECK(!bad_outside && !bad_canary && !bad_pic && !bad_hash, "strips: %u bytes outside the strip buffer, %u canary hits, %u pictures differ, %u hashes wrong",
              bad_outside, bad_canary, bad_pic, bad_hash);
        /* pointers that are no strip: the whole picture at that pointer, as before */
        static const int plain[] = {2, 4, 16, 24, 26, 27, 29, 4801};
        for (unsigned i = 0; i < sizeof plain / sizeof plain[0]; i++) {
            memset(mem, 0x5A, sizeof mem);
            memset(fb, 0xEE, FB_BYTES);
            menu_fill(fb + plain[i], 10, 3, 20, 2, 7);
            CHECK(fb[plain[i] + 3 * 160 + 5] == 0x77 && fb[plain[i] + 4 * 160 + 14] == 0x77 && fb[plain[i] + 2 * 160 + 5] == 0xEE &&
                  fb[3 * 160 + 4] == 0xEE, "pointer + %d was taken for a strip", plain[i]);
        }
        printf("strips: %u cases, each as 8 strips, as 4 strips and as the pass that draws nothing\n", cases);
    }

    printf(failures ? "%d FAILURES\n" : "all passed\n", failures);
    return failures != 0;
}
