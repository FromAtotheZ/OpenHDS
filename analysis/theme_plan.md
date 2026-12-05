# Themes, delivery 1 (firmware) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** the scope gets 3 more built-in themes and 8 named own themes kept as files on its drive, chosen in the Theme rows and managed over USB.

**Architecture:** theme.c grows from 5 fixed palettes to 8 built-in ones plus 8 own slots held in RAM2; it also parses and writes the theme editor's JSON. decode_ui.c loads the slot files in the main loop (at start and after drive mode), runs saves and deletes left by the USB commands, and answers `:DEC? T`. The theme byte gets bit 5 for "own slot".

**Tech Stack:** C for the GD32 (arm-none-eabi-gcc 15.2.1), host tests in fw/test/test_ui.c (gcc), tools/test_theme.py (Python, standard library).

**Spec:** analysis/theme_design.md (approved 2026-12-04, names up to 15 characters, 8 slots).

## Global Constraints

- A USB command is at most 35 characters (fw_api.h FW_SCPI_ARG). Arguments keep their letter case.
- The scope's file system has 8.3 names only: slot n is `1:/THEMEn.TXT`, n = 1..8.
- No new variable in the first RAM region (536 of 536 used). New state lives in RAM2 (`static RAM2 ...`, zeroed at every start).
- File access only from decode_task (never from a key handler or the SCPI handler), only with `FW_USB_HID == 1`, never in safe mode; the logger's FIL is closed first (`log_close()`), as the firmware shares one FIL.
- Stack: tools/stack_check.py worst stays <= 520 bytes; the parser and the JSON writer are never under a stock file call.
- The theme file format is the editor's: `"format": "hds2202s-theme"`, `"version": 1`, `"name"`, `"author"`, `"colours"` with keys "3".."15" and values "#RRGGBB". RGB888 -> RGB565: `(r >> 3) << 11 | (g >> 2) << 5 | (b >> 3)`; back: `r = r5 << 3 | r5 >> 2`, `g = g6 << 2 | g6 >> 4`, `b = b5 << 3 | b5 >> 2` (a round trip is exact).
- Theme byte (FW_SET_THEME): bits 0..2 theme or slot, bits 3..4 grid, bit 5 = own slot, bits 6..7 must be 0 (else: not ours, reads as Stock / Normal).
- Theme numbers everywhere (rows, `:DEC THE n`, report `theme=`): 0..7 built-in, 8..15 = own slots 1..8.
- Names: up to 15 printable ASCII characters (0x20..0x7E); longer is cut; anything else becomes `?`.
- Built-in themes, in this order: Stock, Matrix, Synthwave, Vaporwave, Game Boy, Amber, Ice, High contrast (the last three from themes/amber-terminal.json, ice.json, high-contrast.json).

## Review Focus

- A theme file saved by a PC editor with a UTF-8 BOM and CRLF line ends: loads (Task 2 test `t_parse_bom_crlf`).
- Log to file running when a save comes: the log is closed, the theme is written, the log reopens on its next row; no row lost (Task 3 test 37.9).
- A file bigger than the read buffer (a long "author", extra spaces): no write past the buffer; it loads if the colours and name are inside the buffer, else the slot stays empty (Task 3 test 37.8).
- A name with quotes, a backslash or UTF-8 letters: kept as `?` / escaped, and the file written for it parses back to the same name (Task 2 test `t_name_odd`).
- The chosen own theme's file deleted on the PC while the scope was a drive: after the reload the slot is empty, Stock colours show, the row says "Own n" (Task 3 test 37.10).

---

### Task 1: built-in themes and own slots in theme.c

**Files:**
- Modify: `fw/theme.h`, `fw/theme.c`
- Modify: `fw/scope_lists.c` (SY_THEME value/change), `fw/decode_ui.c` (Theme row of the Decode list, `set_theme`, `theme()`)
- Test: `fw/test/test_ui.c` (new section 37; section 21's theme steps updated), `tools/test_theme.py`

**Interfaces:**
- Produces (theme.h):
  - `#define THEME_BUILTIN 8`, `#define THEME_OWN 8`, `#define THEME_COUNT 16` (numbers 0..15)
  - `struct theme_own { uint16_t c[13]; char name[16]; uint8_t used; };`
  - `extern struct theme_own theme_slot[THEME_OWN];` (RAM2, in theme.c)
  - `unsigned theme_cur(void)` -> 0..15; `void theme_set(unsigned n)` (keeps the grid); `void theme_write(unsigned n)` (own: its colours; empty or out of range: Stock row);
    `const char *theme_name(unsigned n)` (own used: its name; own empty: "Own 1".."Own 8");
    `unsigned theme_step(unsigned cur, int dir)` (next / previous of 0..7 and the used own slots, wrapping; from an empty own slot as if it were there)
  - grid functions unchanged in name and meaning.

- [ ] **Step 1: Write the failing tests** (section 37 of test_ui.c, `section37()` called after `section36()`):
  - `37.1` byte decoding: `f_set_theme` 0x00..0x07 -> `theme_cur()` 0..7; 0x20|s -> 8+s; 0x18|0x25 -> 13 with grid 3; 0x40, 0x80, 0xC5 -> 0 and grid 0.
  - `37.2` `theme_set(13)` with grid 2 -> byte `0x10|0x20|5`; `theme_set(3)` -> `0x10|3`; `theme_grid_set(1)` on an own theme keeps bit 5 and the slot.
  - `37.3` `theme_write(5)` writes PALETTE "Amber" (13 values from amber-terminal.json converted); `theme_write(9)` with slot 2 used writes its `c[]`; with slot 2 empty writes the Stock row.
  - `37.4` `theme_name(5..7)` = "Amber", "Ice", "High contrast"; `theme_name(10)` = slot 3's name when used, "Own 3" when empty.
  - `37.5` `theme_step`: no own slots: 7 +1 -> 0, 0 -1 -> 7; slots 2 and 5 used: 7 +1 -> 9, 9 +1 -> 12, 12 +1 -> 0, 0 -1 -> 12; from empty slot 11 (+1) -> 12.
  - section 21: "left from Stock" now gives 7 (High contrast) and names include the three new ones (the changed assertions are the point of the task).
  - `tools/test_theme.py` `t_firmware_palettes`: the 8 PALETTE rows in fw/theme.c equal the converted colours of stock, matrix, synthwave, vaporwave, game-boy, amber-terminal, ice, high-contrast .json, in that order, and theme_name's list equals the 8 names above.

- [ ] **Step 2: Run them to see them fail.** Run: `python fw/test/run_tests.py` and `python -B tools/test_theme.py`. Expected: test_ui does not compile (`theme_step`, `theme_slot` missing); test_theme FAILED t_firmware_palettes.

- [ ] **Step 3: Implement** theme.h / theme.c per the interface (`#include "ram2.h"`, `RAM2 struct theme_own theme_slot[8]`), the three new PALETTE rows converted from the json files, and switch both Theme rows to `theme_step` / `theme_name`.

- [ ] **Step 4: Run** `python fw/test/run_tests.py`, `python -B tools/test_theme.py`. Expected: all host tests as expected (test_decoder 4 = baseline); test_theme all passed.

- [ ] **Step 5: Ledger line** (analysis/ui_menu_ledger.md, "Themes delivery 1, task 1").

### Task 2: the theme file: parse and write (theme.c, pure)

**Files:** Modify `fw/theme.h`, `fw/theme.c`; Test `fw/test/test_ui.c` (section 37)

**Interfaces:**
- Consumes: `struct theme_own` (Task 1).
- Produces:
  - `int theme_parse(const char *text, unsigned len, struct theme_own *out)` -> 1 = a theme (out filled, `used = 1`), 0 = not one (out untouched). Needs the format string, all 13 colours; name optional (missing / empty -> `name[0] = 0`, the loader then names it); ignores BOM, whitespace, CRLF, key order, unknown keys.
  - `unsigned theme_json(const struct theme_own *t, char *out, unsigned max)` -> length written (0 if it does not fit); the editor's layout (2-space indent, one key per line, as themes/matrix.json); `"` and `\` in the name escaped.

- [ ] **Step 1: Write the failing tests:** `t_parse_presets` (all 15 themes/*.json files parse; colours equal the conversion; names equal the json names cut to 15); `t_parse_bad` (format missing / other, a colour missing, "#12345", "#GG0000", version 2 -> 0, out untouched); `t_parse_bom_crlf`; `t_name_long` (40 characters -> first 15); `t_name_odd` (name `a"b\c` and UTF-8 `Æ` -> stored `a"b\c` / `??`, json escapes `\"` `\\`, parse(json) gives the same struct); `t_json_roundtrip` (every preset: parse -> json -> parse is equal; json of matrix equals themes/matrix.json byte for byte with author "").
- [ ] **Step 2: Run, see them fail** (functions missing).
- [ ] **Step 3: Implement** the two functions (a small scanner: find `"key"`, skip `:` and blanks, read a string with `\"` / `\\` escapes).
- [ ] **Step 4: Run** `python fw/test/run_tests.py`. Expected: as expected.

### Task 3: the slot files on the scope (decode_ui.c, main loop)

**Files:** Modify `fw/decode_ui.c`, `fw/fw_api.h` (`#define FA_CREATE_ALWAYS 0x08`); Test `fw/test/test_ui.c` (fake `f_file_read` serves `1:/THEMEn.TXT` from an array of 8 strings; fake `f_open` with FA_CREATE_ALWAYS truncates the named file; writes go to it)

**Interfaces:**
- Consumes: `theme_parse`, `theme_json`, `theme_slot` (Tasks 1-2).
- Produces (decode_ui.c, static): RAM2 `theme_loaded` (bit per slot loaded this session), `theme_save`, `theme_del` (bits of pending actions), `theme_buf[640]`; `static void theme_tick(void)` called from decode_task after `sm_tick`, one file action per pass: a pending delete, else a pending save, else the next slot not yet loaded. With `FW_USB_HID != 1`: `theme_loaded = 0`, nothing else.
- Load: `memset(theme_buf, 0, 640)`, `fw_file_read(path, theme_buf, 639)`; result 0 and `theme_parse` -> slot used (no name -> "Own n"); anything else -> slot empty. Save: `log_close()`, `fw_f_open(FW_FIL, path, FA_CREATE_ALWAYS | FA_WRITE)`, `fw_f_write` of `theme_json`, `fw_f_close`; an error leaves the RAM slot as it is. Delete: the same open, nothing written (an empty file = an empty slot), RAM slot emptied.

- [ ] **Step 1: Failing tests** (section 37): `37.6` after start-up 8 passes load files 1..8 (fake has 1, 3 and 8; 2 is damaged) -> used 1, 3, 8; 2 empty; one read per pass. `37.7` save of slot 4 writes `1:/THEME4.TXT` = `theme_json(slot 4)`; delete of slot 3 writes an empty `1:/THEME3.TXT` and empties slot 3. `37.8` a 2,000-byte file: no write past `theme_buf` (canaries around it in the fake RAM2), slot empty; a 600-byte valid file with a long author loads. `37.9` Log to file on: a save closes the log first; the next log row reopens it and is in log_text. `37.10` USB to MSC: nothing read or written; back to HID: all 8 read again; a file gone meanwhile -> that slot empty, the chosen theme (that slot) writes the Stock row, its row reads "Own n". `37.11` safe mode: no file call at all.
- [ ] **Step 2: Run, see them fail.**
- [ ] **Step 3: Implement** `theme_tick` and its three helpers (each file call in its own noinline function; parse / json outside them).
- [ ] **Step 4: Run** host tests; `python tools/stack_check.py` (with ARM_GCC_BIN on PATH). Expected: as expected; worst <= 520.

### Task 4: the USB commands

**Files:** Modify `fw/decode_ui.c` (`case 't'`, the `:DECode?` query letter dispatch, the command comment block); Test `fw/test/test_ui.c` (section 37)

**Interfaces:**
- Consumes: Tasks 1-3 (`theme_slot`, `theme_save` / `theme_del` bits, `set_theme`).
- Produces, the command forms (all <= 35 characters with `:DEC`):
  - `:DEC THE n` n = 0..15.
  - `:DEC THE PUT s e hhhh[hhhh[hhhh[hhhh]]]` s 1..8, e 3..15, 1..4 colours of exactly 4 hex digits with no blank between them, all inside e..15. An empty slot becomes used with the Stock colours as its base and name "Own s".
  - `:DEC THE NAME s text` text = the rest of the line, 1..15 characters kept (longer cut, others `?`).
  - `:DEC THE SAVE s` / `:DEC THE DEL s` set the pending bit (theme_tick does the file).
  - `:DEC? T`: `# themes cur=<0..15>` then for s = 1..8 `# own <s> used=<0|1> c=<13 x hhhh, comma-separated> name=<name>` then `# end`.
  - Anything malformed (slot 0 / 9, entry 2 / 16, 3 or 5 hex digits, colours past 15, no name) changes nothing.

- [ ] **Step 1: Failing tests** (section 37): `37.12` the four PUTs of a theme then NAME, SAVE -> slot and file; `:DEC THE 12` chooses slot 5 and the next pass writes its colours; `37.13` each malformed form above leaves slot, byte and files as they were; `37.14` `:DEC? T` text for a known state, exactly; `37.15` the longest legal forms are <= 35 characters (computed in the test); `37.16` safe mode: no THE command acts.
- [ ] **Step 2: Run, see them fail.**
- [ ] **Step 3: Implement** in `case 't'` (sub-word by its first letter after THE: P, N, S, D, else a number) and the `T` query (`theme_report`, noinline, as `meter_report`).
- [ ] **Step 4: Run** host tests. Expected: as expected.

### Task 5: build, check on the scope, docs

**Files:** `fw/build/step26/` (frozen package), `analysis/ui_menu_ledger.md`, `fw/decode_ui.c` comment block (already in Task 4), publish copies later with delivery 3.

- [ ] **Step 1:** mutation check of the new code (scratchpad script as for the multimeter fix: copies with the low-rate recordings, failures over the unmutated baseline); add tests for what is missed or rule it equivalent.
- [ ] **Step 2:** `tools/build_patch.py` (re-tools pyenv Python, ARM_GCC_BIN), `tools/check_package.py` (40 ok), `tools/stack_check.py` (<= 520).
- [ ] **Step 3:** emulator: the Theme row through all 8 built-ins and two own slots (files put on the emulated drive), `:DEC THE PUT/NAME/SAVE` then a restart of the emulator: the slot is back.
- [ ] **Step 4:** install with `desktop/tools/realupdate.py` (say first what it does; read settings before and after); on the scope: `:DEC? T`, a PUT/NAME/SAVE to slot 1 and its choice, a screenshot, then the theme byte back to 4 (Game Boy) as it was; slot 1 left with the test theme only if the user wants it.
