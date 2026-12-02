# List Menu Step 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The Decode menu of the patched HDS2202S firmware becomes a list menu (side panel by default, full-screen as an option) driven by the arrow keys, with a safe mode and two diagnostics, delivered as a USB update package.

**Architecture:** A small list-menu engine (`fw/menu.c`) draws a panel into the 4 bpp framebuffer and handles five keys; it knows nothing about decoding. `fw/decode_ui.c` describes the Decode rows to it, keeps three bytes of menu state in `S`, and gains a third hook (`key_hook`) in front of the stock key handler. Everything is host-tested against the fake firmware in `fw/test/` before one app-only package is built.

**Tech Stack:** C (arm-none-eabi-gcc, `-Os`, freestanding), Python build script `tools/build_patch.py`, host tests with mingw gcc in `fw/test/`. No git repository: "commit" steps are replaced by a full host-test run.

**Spec:** `analysis/ui_menu_design.md`

## Global Constraints

- The scope is updated over USB only. Never run a J-Link tool: the probe is on another board.
- All three hooks (`decode_task`, `overlay_flush`, `key_hook`) call the stock routine and nothing else while `S.magic != MAGIC`. `MAGIC` becomes `0xDEC0DE08`.
- With the list closed, every key code reaches `scope_key_handler` unchanged.
- No write outside the framebuffer: 320 x 240, 4 bpp, 160 bytes per row, 38,400 bytes, high nibble = even x.
- `.bss` stays at or below 536 bytes; `.data` stays empty.
- Colour indices to use: 1 white, 2 black, 4 button fill, 5 yellow, 8 grey. No others, except in the colour test of Task 5, which shows all sixteen on purpose.
- Host tests include the firmware sources into one translation unit after defining `FW_API_H` and the fakes (as `fw/test/test_ui.c` does today); `fw/menu.c` is included the same way, never compiled on its own for the host.
- Geometry: panel y 22..186; Side x 140..313, Full x 8..313; title line 16 px; 8 rows of 18 px.
- Rows, in order: Mode, Source, Baud, Format / Option, Stop on, View, Result text, Log to file, Serial out, Menu style.
- Keys while the list is open: 11 up, 12 down, 13 next value, 14 previous value, 8 close.
- Side layout is the default at every power-on.
- SCPI: send only forms documented in `analysis/device/scpi.md`; drain the reply of `:PRACTISE:KEYSET` before a framed query.
- The update package is `fw/build/usb/Scope.upp` (application slot only).

## Review Focus

1. The menu hides itself after Menu Time while the list is open: arrows must go back to the stock handler, and showing the menu again must not leave a list drawn without its bar. (Task 3)
2. Another menu key (CH, Trigger, System ...) is pressed while the list is open: the list must be closed when Decode is entered again. (Task 2)
3. A hunt is running while the list is open and a row is changed: Mode stops the hunt, the other rows do not, nothing is drawn outside the panel. (Task 2)
4. The widest value of every row must fit beside its label in the Side layout. (Task 2)
5. A warm restart (USB update, core reset) with the list open or safe mode set: the list must be closed; safe mode stays until power-off. (Tasks 3 and 4)

---

### Task 1: List-menu engine

**Files:**
- Create: `fw/menu.h`, `fw/menu.c`
- Modify: `fw/fw_api.h` (add `fw_text_width`), `fw/link.ld` (place `*menu.o` in `.text3`), `tools/build_patch.py` (add `menu.c` to `sources`)
- Test: `fw/test/test_menu.c`

**Interfaces:**
- Consumes: `fw_draw_text(x, y, text, font, colour, bg, fb)`; new `fw_text_width = FW_FN(0x08034B54, unsigned (*)(const char *, int))` (string width in pixels for a font).
- Produces (`fw/menu.h`):

```c
enum { MENU_OPEN = 1, MENU_FULL = 2 };            /* menu_state_t.flags */
enum { MV_TEXT, MV_OFF, MV_ON };                  /* what a row's value is */
enum { KEY_BACK = 8, KEY_UP = 11, KEY_DOWN = 12, KEY_NEXT = 13, KEY_PREV = 14 };
#define MENU_VISIBLE_ROWS 8
#define MENU_VALUE_MAX 20                         /* value text buffer, with the NUL */

typedef struct { uint8_t flags, sel, top; } menu_state_t;
typedef struct {
    const char *title;
    uint8_t nrows;
    const char *(*label)(unsigned row);
    int  (*value)(unsigned row, char *out);       /* MV_*; MV_TEXT fills out */
    void (*change)(unsigned row, int dir);        /* dir +1 / -1 */
} menu_def_t;

int  menu_key(menu_state_t *st, const menu_def_t *def, int key);   /* 1 = handled */
void menu_draw(const menu_state_t *st, const menu_def_t *def, uint8_t *fb);
int  menu_inner_width(const menu_state_t *st);    /* pixels available for label + gap + value */
```

- [ ] **Step 1: Write the failing tests** in `fw/test/test_menu.c` (fake `fw_draw_text` records x, y, text, colour; fake `fw_text_width` returns 7 per character; framebuffer = 38,400 bytes with 64 canary bytes before and after). A 12-row test menu whose row 3 is `MV_ON`, row 4 `MV_OFF`, the rest text `"v<row>"`.

```c
/* keys */
st = (menu_state_t){MENU_OPEN, 0, 0};
CHECK(menu_key(&st, &def, KEY_UP) == 1 && st.sel == 0);            /* clamps at the top */
for (i = 0; i < 9; i++) menu_key(&st, &def, KEY_DOWN);
CHECK(st.sel == 9 && st.top == 2);                                  /* scrolls to keep sel visible */
for (i = 0; i < 9; i++) menu_key(&st, &def, KEY_DOWN);
CHECK(st.sel == 11 && st.top == 4);                                 /* clamps at the bottom */
menu_key(&st, &def, KEY_NEXT); CHECK(last_change_row == 11 && last_change_dir == 1);
menu_key(&st, &def, KEY_PREV); CHECK(last_change_dir == -1);
CHECK(menu_key(&st, &def, KEY_BACK) == 1 && !(st.flags & MENU_OPEN));
CHECK(menu_key(&st, &def, KEY_BACK) == 0);                          /* closed: not handled */
CHECK(menu_key(&st, &def, KEY_DOWN) == 0 && menu_key(&st, &def, 1) == 0);
/* drawing, both layouts */
for (full = 0; full < 2; full++) {
    st = (menu_state_t){MENU_OPEN | (full ? MENU_FULL : 0), 5, 2};
    fill fb with 0xEE; menu_draw(&st, &def, fb);
    CHECK(canaries intact);
    CHECK(pixel(fb, full ? 7 : 139, 100) == 0xE && pixel(fb, 314, 100) == 0xE);   /* outside left / right */
    CHECK(pixel(fb, 200, 21) == 0xE && pixel(fb, 200, 187) == 0xE);               /* outside top / bottom */
    CHECK(pixel(fb, 200, 30) != 0xE);                                             /* inside */
    CHECK(8 labels drawn, the first is "row 2", all with x >= (full ? 8 : 140));
    CHECK(for every value text: x + 7 * strlen(text) <= 313 - 4);                 /* right-aligned */
    CHECK(the selected row's value is drawn in colour 5, the others in colour 1);
}
CHECK(menu_inner_width(&(menu_state_t){MENU_OPEN, 0, 0}) == 174 - 2 * 6);
```

- [ ] **Step 2: Run it to make sure it fails**

Run (from `fw/test`): `gcc -O2 -Wall -I.. -o test_menu test_menu.c 2>&1 | head -3`
Expected: an error that `menu.h` does not exist.

- [ ] **Step 3: Implement `fw/menu.h` and `fw/menu.c`**

`menu_draw`: nothing if `MENU_OPEN` is clear. Panel fill colour 2 with a 1-pixel border in colour 8; title at (x0 + 6, 24) in colour 5 with "n/N" (selected row / rows) right-aligned in colour 8; row r of the visible window at y = 40 + 18 r, the selected row filled with colour 4; label at x0 + 6, value right-aligned to x1 - 6 using `fw_text_width(text, 0)`; `MV_ON` / `MV_OFF` as a 22 x 10 switch at the right (track colour 5 / 8, a 8 x 8 knob in colour 1 at the right / left end). Font 0, text y = row y + 2. All pixel writes go through one `fill(fb, x, y, w, h, colour)` that clips to 0..319 / 0..239.

`menu_key`: 0 unless `MENU_OPEN`; UP / DOWN clamp `sel` to 0..nrows-1 and move `top` so that `top <= sel < top + MENU_VISIBLE_ROWS`; NEXT / PREV call `def->change(sel, +1 / -1)`; BACK clears `MENU_OPEN`; any other key returns 0.

- [ ] **Step 4: Run the tests and make sure they pass**

Run: `gcc -O2 -Wall -Wno-unused-function -I.. -o test_menu test_menu.c && ./test_menu`
Expected: `all passed`

- [ ] **Step 5: Build check**

Run (from the project root): `python tools/build_patch.py 2>&1 | grep -E "^code|rror"`
Expected: one `code ...` line, no error, `RAM` unchanged at 529.

---

### Task 2: Decode menu on the engine

**Files:**
- Modify: `fw/decode_ui.c` (state, bar, rows, flush integration; the four soft-key pages go away)
- Test: `fw/test/test_ui.c`

**Interfaces:**
- Consumes: Task 1's `menu_state_t`, `menu_def_t`, `menu_key`, `menu_draw`, `menu_inner_width`, `MV_*`, `MENU_*`.
- Produces: in `S`, `menu_state_t menu` replaces `uint8_t mpage` (two more bytes); `static const menu_def_t DECODE_MENU`; `static int list_open(void)` (1 when `S.menu.flags & MENU_OPEN`); soft keys of menu 6: 0 Run / Stop, 1 Next, 2 Learn, 3 Settings.

- [ ] **Step 1: Write the failing tests** (append to `main` in `fw/test/test_ui.c`; replace the old section 8 loop over `S.mpage` with a loop over the bar keys and the list rows).

```c
/* the bar */
decode_menu_enter(0);
CHECK(!list_open());
decode_menu_key(3);  CHECK(list_open() && S.menu.sel == 0 && S.menu.top == 0);   /* Settings opens */
decode_menu_key(3);  CHECK(!list_open());                                        /* and closes */
/* every row, both directions, returns to where it started */
for (row = 0; row < DECODE_MENU.nrows; row++) {
    uint8_t before[sizeof S]; memcpy(before, &S, sizeof S);
    DECODE_MENU.change(row, 1); DECODE_MENU.change(row, -1);
    CHECK(S.proto == saved proto && S.ch == ... S.baud, S.fmt, S.aopt, S.filter, S.view, S.place, S.logging, S.uart, layout bit unchanged, "row %u", row);
}
/* specific rows */
set_mode(P_DMX); DECODE_MENU.change(0, -1); CHECK(S.proto == M_END - 1);          /* Mode wraps */
DECODE_MENU.change(1, 1); CHECK(S.ch == SRC_CH2);                                 /* Source */
row "Menu style": change(9, 1) sets MENU_FULL, value text "Full" / "Side";
row 3 label is "Format" for P_UART, "Option" for M_MATH, "Format" otherwise;
/* Review Focus 4: the widest value of each row fits the Side layout (fake width 7 px per char) */
for every row, for every value reachable by repeated change(row, 1):
    CHECK(7 * (strlen(label) + strlen(value)) + 8 <= menu_inner_width(&side_state));
/* Review Focus 3: a hunt and the list */
S.menu.flags = MENU_OPEN; hunt_start(); DECODE_MENU.change(4, 1); CHECK(S.hunt);  /* Stop on: hunt goes on */
DECODE_MENU.change(0, 1); CHECK(!S.hunt);                                         /* Mode: hunt stops */
/* Review Focus 2: the list is closed when Decode is entered again */
S.menu.flags = MENU_OPEN; decode_menu_enter(0); CHECK(!list_open());
/* drawing: the list replaces the result text */
run_decode() on data/meas_ch1.bin; S.menu.flags = MENU_OPEN; counters_reset(); overlay_flush(fb);
CHECK(no drawn[] line starts with "1/2 RDM" && some drawn[] line equals "DECODE");
S.menu.flags = 0; counters_reset(); overlay_flush(fb);
CHECK(some drawn[] line starts with "1/2 RDM");
```

- [ ] **Step 2: Run to verify it fails**

Add `#include "../menu.c"` to `test_ui.c` before `#include "../decode_ui.c"`, and to the fake a `fw_text_width` that returns 7 per character.
Run (from `fw/test`): `gcc -O2 -Wall -Wno-unused-function -I.. -o test_ui test_ui.c ../decoder.c ../packets.c ../proto.c -lm 2>&1 | head -3`
Expected: compile errors for `S.menu`, `DECODE_MENU`, `list_open`.

- [ ] **Step 3: Implement in `fw/decode_ui.c`**

- `S.mpage` -> `menu_state_t menu`; bump `MAGIC` to `0xDEC0DE08`; `ensure_init` zeroes `S`, so the layout starts as Side.
- `decode_menu_enter`: as now, plus clear `MENU_OPEN`.
- `decode_menu_label(fb, key)`: title "Decode"; key 0 "Stop" / "Run", 1 "Next", 2 "Learn", 3 "Settings".
- `decode_menu_key(key)`: 0 = the existing Run / Stop / hunt logic, 1 = `next_page()`, 2 = the existing Learn logic (Mask learn or PID / UID learn), 3 = toggle `MENU_OPEN` (opening sets `sel = top = 0`). Keep the trailing `fw_redraw_wave()` and `FW_KEY_REDRAW`.
- Row callbacks: labels as in Global Constraints (row 3 "Format" / "Option" by mode); values from the same expressions the old labels used (`mode_name`, `src_name`, `BAUDS`, `FMTS` + " inv", `ana_opt`, `filter_name`, `view_name`, "Bottom" / "Top" / "Off", `MV_ON` / `MV_OFF` for Log and Serial, "Side" / "Full"); Baud shows "-" for analysis modes and "Auto" for index 0; Stop on shows "PID xxxx" / "UID xxxx" as the old label did. `change(row, dir)` steps the same fields modulo their counts (`dir` -1 adds count - 1), Mode through `set_mode`, Log through `log_toggled`, Serial with `emit_uart()` on switching on, each followed by `fw_redraw_wave()`.
- `overlay_flush`: when `S.magic == MAGIC`, `FW_MODE == 0`, menu 6 is current and visible (`FW_MENU_CUR == 6 && FW_MENU_VISIBLE == 1`, added to `fw_api.h` as `(*(volatile uint8_t *)0x2000C76C)` and `(*(volatile uint8_t *)0x2000279A)`) and the list is open: `menu_draw(&S.menu, &DECODE_MENU, fb)` instead of `draw_overlay(fb)`. The warning line and the DMM status line are unchanged.
- The `:DECode` SCPI commands are not changed by this task.

- [ ] **Step 4: Run the tests**

Run: the Step 2 command, then `./test_ui | tail -3`
Expected: `all passed`

- [ ] **Step 5: Full host-test run**

Run (from `fw/test`): `./test_menu && ./test_ui | tail -1 && ./test_analyze | tail -1 && ./test_decoder auto data/packet_*.bin | tail -1`
Expected: `all passed` three times, then `4 FAILURES` (the known baseline of test_decoder).

---

### Task 3: `key_hook` and its patch site

**Files:**
- Modify: `fw/decode_ui.c` (`key_hook`), `fw/fw_api.h` (`fw_scope_key`), `tools/build_patch.py` (patch 8)
- Test: `fw/test/test_ui.c`

**Interfaces:**
- Consumes: Task 2's `list_open`, `DECODE_MENU`, `S.menu`; Task 1's `menu_key`.
- Produces: `void key_hook(int key)` (exported symbol); `#define fw_scope_key FW_FN(0x0803E4C4, void (*)(int))`; in `build_patch.py`: `KEY_SITE, KEY_FN = 0x08020476, 0x0803E4C4`.

- [ ] **Step 1: Write the failing tests** (the fake gets `f_scope_key(int)` recording the last key and a call count, and `FW_MENU_CUR` / `FW_MENU_VISIBLE` variables).

```c
/* not initialised: every key goes to the stock handler, S is not touched */
memset(&S, 0xA5, sizeof S);
for (k = 0; k <= 20; k++) { n_keys = 0; key_hook(k); CHECK(n_keys == 1 && last_key == k); }
CHECK(every byte of S is still 0xA5);
/* list closed: unchanged */
decode_menu_enter(0); f_menu_cur = 6; f_menu_visible = 1;
for (k = 0; k <= 20; k++) { n_keys = 0; key_hook(k); CHECK(n_keys == 1 && last_key == k); }
/* list open: the five keys are ours, the rest are not */
decode_menu_key(3);
n_keys = 0; key_hook(12); CHECK(n_keys == 0 && S.menu.sel == 1);
key_hook(13); CHECK(n_keys == 0);
key_hook(1);  CHECK(n_keys == 1 && last_key == 1);            /* a soft key still reaches the menu */
key_hook(18); CHECK(n_keys == 2 && last_key == 18);           /* Run/Stop */
key_hook(8);  CHECK(n_keys == 2 && !list_open());             /* first Back closes the list */
key_hook(8);  CHECK(n_keys == 3 && last_key == 8);            /* second Back is the stock one */
/* Review Focus 1: hidden menu, other menu, other mode */
decode_menu_key(3); f_menu_visible = 0; n_keys = 0; key_hook(12); CHECK(n_keys == 1 && S.menu.sel == 0);
f_menu_visible = 1; f_menu_cur = 1; key_hook(12); CHECK(n_keys == 2);
f_menu_cur = 6; f_mode = 2; key_hook(12); CHECK(n_keys == 3); f_mode = 0;
/* Review Focus 5: a warm restart closes the list */
S.menu.flags |= MENU_OPEN; S.seen_ms = f_ms + 5000; decode_task(2); CHECK(!list_open());
```

- [ ] **Step 2: Run to verify it fails** (compile error: `key_hook` undeclared).

- [ ] **Step 3: Implement**

`key_hook(key)`: if `S.magic == MAGIC && FW_MODE == 0 && FW_MENU_CUR == 6 && FW_MENU_VISIBLE == 1 && list_open() && menu_key(&S.menu, &DECODE_MENU, key)`, then `fw_redraw_wave()`, set `FW_KEY_REDRAW(0..3) = 1` and return; otherwise `fw_scope_key(key)`. In `decode_task`'s restart branch (`FW_MS < S.seen_ms`) also clear `MENU_OPEN`.

`tools/build_patch.py`, after patch 5: check that the four bytes at `KEY_SITE` equal `bl(KEY_SITE, KEY_FN)` (exit with "key handler call not found - wrong firmware?" otherwise), then `put(KEY_SITE, bl(KEY_SITE, syms["key_hook"]))`; print the disassembly of the site like the other two; add the patch to the docstring list.

- [ ] **Step 4: Run the tests** (`./test_ui | tail -1` -> `all passed`).

- [ ] **Step 5: Build and inspect the hook**

Run: `python tools/build_patch.py 2>&1 | grep -E "^code|rror|8020476"`
Expected: no error; a line `8020476: ... bl 0x804....` whose target equals the address of `key_hook` in `arm-none-eabi-nm fw/build/patch.elf`.

---

### Task 4: Safe mode

**Files:**
- Modify: `fw/decode_ui.c`
- Test: `fw/test/test_ui.c`

**Interfaces:**
- Consumes: Task 3's `key_hook`.
- Produces: `#define MAGIC_SAFE 0x5AFE5AFEu`, `#define MAGIC_SAFE_UPDATE 0x5AFE5AFFu`, `#define SAFE_WINDOW_MS 4000u`; `static int ensure_init(void)` now returns 0 in safe mode (and does not initialise), 1 otherwise.

- [ ] **Step 1: Write the failing tests**

```c
/* Back inside the window at power-on */
memset(&S, 0xA5, sizeof S); f_ms = 1500; n_keys = 0; key_hook(8);
CHECK(S.magic == MAGIC_SAFE && n_keys == 1);                  /* and the key still reaches the firmware */
/* Back later, or another key early: no safe mode */
memset(&S, 0xA5, sizeof S); f_ms = 4000; key_hook(8); CHECK(S.magic != MAGIC_SAFE);
memset(&S, 0xA5, sizeof S); f_ms = 1500; key_hook(9); CHECK(S.magic != MAGIC_SAFE);
/* an initialised block is not thrown away by an early Back (warm restart with the patch in use) */
decode_menu_enter(0); f_ms = 1500; key_hook(8); CHECK(S.magic == MAGIC);
/* everything is stock in safe mode */
memset(&S, 0xA5, sizeof S); f_ms = 1500; key_hook(8); f_ms = 60000;
counters_reset(); decode_menu_enter(0); decode_menu_label(fb, 0); decode_menu_key(0);
save_menu_enter(0); CHECK(key_enabled[3] == 0 after setting it to 0 before the call);
save_menu_label(fb, 3); CHECK(n_save_label == 1);             /* the stock label routine drew key 4 */
save_menu_key(3);       CHECK(n_save_key == 1);               /* and the stock key routine got it */
decode_task(2); overlay_flush(fb); CHECK(S.magic == MAGIC_SAFE && !n_draws && !n_fpga_writes);
CHECK(strstr(report(), "# safe mode"));
set("HUNT"); set("PROTO MEAS"); CHECK(S.magic == MAGIC_SAFE);
/* an update can still be armed */
set("UPDATE"); CHECK(S.magic == MAGIC_SAFE_UPDATE && !n_update);
decode_task(2); CHECK(n_update == 1 && S.magic == MAGIC_SAFE);
decode_task(2); CHECK(n_update == 1);
/* Review Focus 5: safe mode survives a warm restart */
f_ms = 100; decode_task(2); CHECK(S.magic == MAGIC_SAFE);
```

- [ ] **Step 2: Run to verify it fails.**

- [ ] **Step 3: Implement**

- `key_hook`: first, `if (key == KEY_BACK && FW_MS < SAFE_WINDOW_MS && S.magic != MAGIC) S.magic = MAGIC_SAFE;` then the Task 3 logic.
- `ensure_init`: `if (S.magic == MAGIC_SAFE || S.magic == MAGIC_SAFE_UPDATE) return 0;` otherwise as now, returning 1.
- `decode_menu_enter / label / key`, `scpi_memory`: return at once when `ensure_init()` is 0 (`scpi_memory` in query form first sends a zero length with `send_len(0)` so the host is not left waiting).
- `save_menu_enter`: stock call only; `save_menu_label` and `save_menu_key`: pass key 3 to the stock routine too.
- `scpi_decode`: in safe mode, a query replies `"# safe mode: patch off until power-off\n"` through `fw_scpi_reply`; the set form accepts only `UPDATE` (first letter `u`), which sets `S.magic = MAGIC_SAFE_UPDATE`; everything else is ignored.
- `decode_task`: after `fw_settle_tick(arg)`, `if (S.magic == MAGIC_SAFE_UPDATE) { S.magic = MAGIC_SAFE; fw_update_arm(); return; }` before the `MAGIC` check.
- `scpi_snap` is left working in safe mode (it does not use `S`).

- [ ] **Step 4: Run the tests** (`./test_ui | tail -1` -> `all passed`).

---

### Task 5: Screenshot wait, colour test, uptime

**Files:**
- Modify: `fw/decode_ui.c`
- Test: `fw/test/test_ui.c`

**Interfaces:**
- Produces: `W_TEST = 0x80` in `S.warn`; `:DECode TEST` toggles it; `:DECode?` gains ` up=<ms>`; `#define SNAP_BLOCK_MS 50`.

- [ ] **Step 1: Write the failing tests**

```c
/* screenshot: a fixed wait for each of the 40 blocks (fake fw_delay_ms sums its arguments) */
delay_total = 0; f_scpi_query = 1; scpi_snap(""); f_scpi_query = 0;
CHECK(delay_total == 100 + 40 * 50);
/* colour test: 16 swatches with their numbers, kept across a decode, off again */
set("TEST"); CHECK(S.warn & W_TEST);
counters_reset(); overlay_flush(fb);
CHECK(pixel(fb, 12 + 19 * 5 + 4, 104) == 5 && pixel(fb, 12 + 19 * 15 + 4, 104) == 15);
CHECK(drawn[] contains "0" and "15");
run_decode(); CHECK(S.warn & W_TEST);
set("TEST"); CHECK(!(S.warn & W_TEST));
/* uptime */
f_ms = 123456; CHECK(strstr(report(), " up=123456"));
```

- [ ] **Step 2: Run to verify it fails.**

- [ ] **Step 3: Implement**

- `scpi_snap`: `fw_delay_ms(SNAP_BLOCK_MS)` after `fw_fpga_write(0xA0, 1)`, before the existing poll of 0xA4.
- `scpi_decode`: case `'t'` toggles `W_TEST`; `run_decode` starts with `S.warn &= W_TEST`. Every other use of `S.warn` as a truth value masks the bit out (`S.warn & ~W_TEST`).
- `overlay_flush`: when `S.magic == MAGIC && (S.warn & W_TEST) && FW_MODE == 0`, draw for i = 0..15 a 16 x 16 square of colour i at (12 + 19 i, 100) with a colour-8 frame and the number i below it at y 120 in colour 1, on a colour-2 backing from y 98 to 134.
- `decode_report`: append ` up=` and `FW_MS`.

- [ ] **Step 4: Run all host tests** (the Task 2 Step 5 command). Expected: as there.

---

### Task 5b: Hands-off update and restart

**Files:**
- Create: `fw/reboot.h`, `fw/reboot.c` (device only), `tools/usb_update.py`
- Modify: `fw/decode_ui.c`, `tools/build_patch.py` (add `reboot.c` to `sources`; pass `-DBUILD_ID=<seconds since 2026-01-01>` to every compile and print it), `fw/link.ld` (nothing: `reboot.o` falls into `.text`)
- Test: `fw/test/test_ui.c` (a fake `patch_reboot` that counts calls)

**Interfaces:**
- Produces: `void patch_reboot(void)` in `fw/reboot.h` (does not return on the device); `HUNT_REBOOT` state in `S.hunt` with the deadline in `S.log_sync`; `:DECode UPDATE [s]`, `:DECode REBOOT`; ` build=<BUILD_ID>` in the report; `#define UPDATE_DELAY_S 45`.

- [ ] **Step 1: Write the failing tests**

```c
/* UPDATE: armed at once from the main loop, restart at the deadline, hunts refused meanwhile */
decode_menu_enter(0); f_ms = 500000; counters_reset(); n_reboot = 0;
set("LOG ON"); set("UPDATE");
decode_task(2); CHECK(n_update == 1 && !n_reboot && S.hunt == HUNT_REBOOT && !S.logging);
set("HUNT"); CHECK(S.hunt == HUNT_REBOOT);
f_ms += 44000; decode_task(2); CHECK(!n_reboot);
f_ms += 1000;  decode_task(2); CHECK(n_reboot == 1 && n_update == 1);
/* a chosen delay, clamped to 10..240 s */
S.hunt = HUNT_OFF; n_reboot = 0; set("UPDATE 20"); decode_task(2);
f_ms += 19000; decode_task(2); CHECK(!n_reboot); f_ms += 1000; decode_task(2); CHECK(n_reboot == 1);
S.hunt = HUNT_OFF; n_reboot = 0; set("UPDATE 3"); decode_task(2);
f_ms += 9000; decode_task(2); CHECK(!n_reboot); f_ms += 1000; decode_task(2); CHECK(n_reboot == 1);
/* REBOOT: no arming */
S.hunt = HUNT_OFF; n_reboot = 0; n_update = 0; set("REBOOT"); CHECK(!n_reboot);
decode_task(2); CHECK(n_reboot == 1 && n_update == 0);
/* safe mode: both still work */
memset(&S, 0xA5, sizeof S); f_ms = 1500; key_hook(8); f_ms = 60000; n_reboot = n_update = 0;
set("UPDATE 10"); decode_task(2); CHECK(n_update == 1 && !n_reboot);
f_ms += 10000; decode_task(2); CHECK(n_reboot == 1);
/* the build id */
S.hunt = HUNT_OFF; decode_menu_enter(0); CHECK(strstr(report(), " build="));
```

- [ ] **Step 2: Run to verify it fails.**

- [ ] **Step 3: Implement**

- `fw/reboot.c`, exactly this sequence: `cpsid i`; `0xE000E010 = 0` (SysTick); for i in 0..7 `0xE000E180 + 4i = 0xFFFFFFFF` and `0xE000E280 + 4i = 0xFFFFFFFF` (NVIC disable, clear pending); `0xE000ED04 = (1 << 25) | (1 << 27)` (clear pending SysTick, PendSV); `0xE000ED08 = 0x08000000` (VTOR); read sp = `[0x08000000]`, pc = `[0x08000004]`; `msr control, 0; isb; msr msp, sp; cpsie i; bx pc`.
- `decode_task`: the `HUNT_UPDATE` branch now arms (`fw_update_arm()`), sets `S.hunt = HUNT_REBOOT` and `S.log_sync = FW_MS + delay * 1000`; a `HUNT_REBOOT` branch calls `patch_reboot()` once `FW_MS - S.log_sync < 0x80000000u` and returns otherwise (no hunting while it waits). `:DECode REBOOT` sets `HUNT_REBOOT` with the deadline at `FW_MS`. The delay travels from the SCPI handler in `S.tries` (seconds; `UPDATE_DELAY_S` when the argument has no number; clamped to 10..240). `hunt_start` does nothing while `S.hunt >= HUNT_UPDATE`.
- Safe mode (Task 4) uses the same two steps with `MAGIC_SAFE_UPDATE` and a new `MAGIC_SAFE_REBOOT 0x5AFE5B00u`, the deadline in `S.log_sync`, the delay in `S.tries`: neither needs an initialised block.
- `decode_report`: append ` build=` and `BUILD_ID` (0 when the macro is not defined, as in the host tests).
- `tools/usb_update.py [--delay 45] [file]`: default file `fw/build/usb/Scope.upp`; read `build=` before; send `:DECode UPDATE <delay>`; wait up to 30 s for a removable volume labelled like the scope's drive that contains a `system` folder; copy to `<drive>:\Scope.upp` with `os.fsync`; read back and compare SHA-256; dismount the volume (`mountvol <drive>: /p`); wait up to 150 s for the HID device and a `:DECode?` answer; print the old and new `build=` and fail if they are equal (unless `--same-ok`). Never deletes anything on the drive.

- [ ] **Step 4: Run all host tests** (the Task 2 Step 5 command). Expected: as there.

---

### Task 6: Build, verify the image, write it down

**Files:**
- Modify: `analysis/NOTES.md` (a section for this build), `tools/device_decode_test.py` (`MAGIC`, `S_LEN`, `MAX_EV`)
- Output: `fw/build/usb/Scope.upp`

- [ ] **Step 1: Build.** Run: `python tools/build_patch.py 2>&1 | grep -E "^code|rror|crc|wrote.*usb"`. Expected: no error; RAM at most 536; note the crc.

- [ ] **Step 2: The three hooks start with the magic check.** Run `arm-none-eabi-objdump -d fw/build/patch.elf --disassemble=<name>` for `decode_task`, `overlay_flush`, `key_hook`. Expected for each, within the first dozen instructions: a load of `[0x2000FDE8]`, a compare with the build's magic, and a branch whose target leads only to the stock routine (`0x08016049`, `0x0803CC5D`, `0x0803E4C5`). For `key_hook` the safe-mode test (`key == 8`, uptime below 4000) may come first; it must touch nothing but `S.magic`.

- [ ] **Step 3: Image and package.** Run the check used for batch E (vector table identical to `extracted/mcu_app.bin`, first word `& 0x2FFE0000 == 0x20000000`, length 458,684; package: file CRC valid, version `V2.5.1`, model `HDS2202S_LS`, FPGA slot all zero, slot 4 type 1 with a valid CRC and equal to the built image). Expected: every line True.

- [ ] **Step 4: Stack.** Compile `decode_ui.c`, `menu.c`, `analyze.c`, `decoder.c` with `-fstack-usage` and add up the deepest chains: `overlay_flush -> menu_draw -> value callback`, `key_hook -> menu_key -> change -> set_mode`, and the two chains recorded for batch E. Expected: none above 520 bytes.

- [ ] **Step 5: Notes.** Append to `analysis/NOTES.md`: the new patch site, the key codes, safe mode, the state bytes, region sizes, crc, and what is still unconfirmed (which arrow is "next", the boot-time window, the colour indices).

---

### Task 7: Upload and first try (with the user)

**Files:** none.

This first install is by hand, because the firmware on the scope has no update command yet. Later builds use `tools/usb_update.py`.

- [ ] **Step 1: Ask the user** to hold System about 3.5 s (the scope becomes a USB drive and arms the update).
- [ ] **Step 2: Copy** `fw/build/usb/Scope.upp` to the root of the drive, read it back and compare the SHA-256 with the local file. Expected: equal.
- [ ] **Step 3: Ask the user** to switch the scope off and on, and to say what the screen shows (install messages, then the normal scope screen).
- [ ] **Step 4: Check over USB** (the user sets USB back to HID if the scope comes up as a drive): `:DECode?` shows the new fields (`src=`, `up=`); `:DECode TEST`, one `:SNAP?` screenshot, read the 16 colours off it, `:DECode TEST` again.
- [ ] **Step 5: The user tries the menu:** Save -> F4 Decode -> F4 Settings; arrows; Menu style Side / Full; Back twice. Ask which arrow moved the value forward and which layout reads better.
- [ ] **Step 6: Safe mode:** the user switches off, holds Back, switches on. Expected: the Save menu has no Decode key and `:DECode?` answers `# safe mode`. Switch off and on normally: Decode is back.
- [ ] **Step 7: Remote restart and update:** `:DECode REBOOT` (expect the scope to come back within 20 s, `up=` small); then `python tools/usb_update.py` with the same package (expect the same `build=`, so run it with `--same-ok`, and `up=` small again). Tell the user beforehand that a hang means the scope switches itself off and needs the power key.
- [ ] **Step 8: Record** the results in `analysis/NOTES.md` and the project memory.
