# Stock scope-mode menus (app V2.5.1): full inventory for the list-menu rebuild

Static analysis only (2026-11-30): `extracted/mcu_app.bin` (base 0x0800C800), `analysis/mcu_app_decomp.c`,
and objdump disassembly for the label functions that are missing from the decompile (0x080218DC, 0x080109C4,
0x08018AC0, 0x0802789C, 0x0801CC84, 0x08022B8C). Nothing was run on the device for this file.
Model assumed: `HDS2202S_LS` (factory block string at 0x20001E8C, seen earlier over USB). Several menu items
depend on that string; the model checks are listed where they matter.

Evidence tags: **(C)** read from code (decompile, checked in the disassembly where the decompile was
unclear); **(I)** inferred; **(S)** taken from `analysis/device/scpi.md`; **(N)** from NOTES.md (seen on the
device earlier).

Conventions:
- F1..F4 = soft keys, key index k = 0..3 as passed to the handlers (`handler(k)`), key codes 1..4.
- "ch" = the selected channel `DAT_200001CA` (byte, 0 = CH1, 1 = CH2). R = channel record
  `0x20001C70 + 0x30*ch`.
- String ids are indices into the English table (`analysis/strings_en.txt`); "text" = literal string pointer
  passed with id 0xBC.
- Label lines: the label routine `FUN_0801BB10(fb, text, id, region, line, ...)` is called with line 0 = one
  centred line (no value), 1 = upper line (name), 2 = lower line (value) (C for the call pattern, I for the
  meaning of the extra style arguments).

---

## 0. Summary

### 0.1 Setting -> best function to set it / read it

"Direct" = the lowest-level firmware function that takes the target value and applies it, exactly as the
menu or SCPI path does. Prefer these over the soft-key handlers (the handlers only toggle/cycle and depend on
menu context, see 1.4). Call `FUN_080391BC()` afterwards if the stock menu is visible (1.5).

| Setting | RAM (width, values) | Set (direct) | Read | Ev. |
|---|---|---|---|---|
| Trigger source | 0x20001CD0 (u8, 0 CH1 / 1 CH2) | write byte, `FUN_08042C5C()`, `FUN_08039238(1)` = SCPI `:TRIGger:SOURce` 0x0801C7CC `CH1`/`CH2` (same code) | byte; SCPI query 0x0801C468 (const string) | C |
| Trigger coupling | 0x20001CD1 (u8, 0 DC / 1 AC) | `FUN_08042C50(v)`, `FUN_08021468(src)`, `FUN_08042C5C()` = SCPI `:TRIGger:COUPling` 0x0801C6C0 `DC`/`AC` | byte; query 0x0801C430 | C |
| Trigger slope | 0x20001CD2 (u8, 0 rising / 1 falling) | write byte, `FUN_08021468(DAT_20001CD0)`, `FUN_08042C5C()` (menu path). SCPI `:TRIGger:EDGe` 0x0801C79C skips `FUN_08021468` (see 2) | byte; query 0x0801C450 `RISe`/`FALL` | C |
| Trigger sweep | 0x20001CD3 (u8, 0 Auto / 1 Normal / 2 Single) | SCPI setter 0x0801C800 `AUTo`/`NORMal`/`SINGle` (identical to the menu; **forces RUN**) | byte; query 0x0801C494 | C |
| Trigger level | counts i32 at 0x20001CD4 + 8*src + 4*coupling; volts f64 at 0x20001CE8 + 16*src + 8*coupling | absolute `FUN_08021654(counts)`; relative `FUN_080214B0(±counts)`; SCPI 0x0801C700 (volts text). **All hide the stock menu** | `FUN_0803B474()` text (static buffer 0x2000C758) | C |
| Trigger 50 % | - | `FUN_08042EB0()` | - | C |
| Force trigger | - | `FUN_08015C94(0)` (running only) | - | C |
| Channel on/off | R+0x00 (u8) | `FUN_08012B38(ch, on)` -> 1 done / 0 refused. Avoid the SCPI setter (writes the byte before the check) | byte; query 0x0801A564 / 0x0801A668 | C |
| Channel coupling | R+0x08 (i32, 0 DC / 1 AC / 2 GND) | `FUN_0802ED74(ch, v)` = SCPI 0x0801A02C / 0x0801A214 | i32; query 0x0801A550 / 0x0801A654 | C |
| Probe unit | R+0x29 (u8, 0 V / 1 A) | write byte, then `FUN_0802ED9C(ch, unit ? R+0x28 : R+0x10)` (menu path). SCPI 0x0801A1AC / 0x0801A394 does not recompute the factor | byte; query 0x0801A5F4 / 0x0801A6FC | C |
| Probe ratio (V) | R+0x10 (u8, 0..4 = 1X..10000X) | `FUN_0802ED9C(ch, idx)` (unit must be V) = SCPI 0x0801A0E4 / 0x0801A2CC | byte, text table 0x08047EA0; query 0x0801A5CC / 0x0801A6D4 | C |
| Probe ratio (A) | R+0x28 (s8, 0..2 = 1.0/0.1/0.01 V/A); user value R+0x14 (f32) | `FUN_0802ED9C(ch, idx)` + `FUN_0802E220(R+0x14, ch, 6)`; free value: SCPI `:CHx:PROBe <number>` in A mode | text table 0x08047EB8; user text 0x2000E854 + 15*ch | C |
| Bandwidth limit | R+0x0C (i32, 0 full / 1 20 MHz) | `FUN_0802ECEC(ch, v)` = SCPI 0x0801A008 / 0x0801A1F0 (`OFF` = full) | i32; query 0x0801A53C / 0x0801A640 | C |
| V/div | R+0x20 (u8 index 4..13 = 10 mV..10 V ADC V/div; displayed = x probe) | absolute `FUN_08023A2C(ch, idx, 1)` then `FUN_0803E3F4(ch)` **only if the channel is on**; relative `FUN_0802392C(ch, ±1, 1)` + `FUN_0803E3F4(ch)` | `FUN_08039B34(ch)` text (static 0x2000C758); tip V/div f64 R+0x18 | C |
| Vertical position | R+0x04 (i32 counts, 25 per div) | absolute `FUN_080128A0(ch, counts)` (popup 0x20) or write + `FUN_080126F0(ch, 0)` (SCPI path); relative `FUN_080126F0(ch, ±n)` | i32 | C |
| Acquire mode | 0x20001D08 (u8, 0 Sample / 1 Peak) | `FUN_0800EB0C(v)` = SCPI 0x0801C684 | byte; query 0x0801C410 | C |
| Memory depth | 0x20001D09 (u8, 0 4K / 1 8K) | `FUN_0800EA4C(v)` -> 1 done / 0 refused while stopped = SCPI 0x0801C658 | byte; query 0x0801C3F8 | C |
| XY mode | 0x20001D30 (u8) | `FUN_080247B4(v)` (menu path). Avoid SCPI 0x0801AB80 (see 5) | byte (query 0x0801A988 returns a dangling stack pointer) | C |
| Refresh | 0x20001D34 (i32, 0 High / 1 Low) | `FUN_0801E6EC(v)` = SCPI 0x0801AA5C | i32 (query 0x0801A7D4 dangling) | C |
| Counter | 0x20001D38 (i32) | write, `DAT_20002690 = 1` (= SCPI 0x0801A9C4) | i32 (query 0x0801A748 dangling) | C |
| Timebase | 0x20001D20 (u8 index 0..36) | absolute: write, `FUN_08020610(0)` (SCPI path); relative `FUN_08020610(±1)` | `*(char**)(0x20001B48 + 4*idx)`, or `FUN_0803B2E8()` = "M:1.0ms" | C |
| Horizontal position | 0x20001D10 (i32 counts) | absolute: write, `FUN_080167C0(0, 1)`; relative `FUN_080167C0(±n, 1)`; centre `FUN_080167C0(-DAT_20001D10, 1)` | `FUN_0803A39C()` "T:..." | C |
| Measurement panel | 0x20001D54 (i32) | `FUN_0800FFD8(v)` (refused in XY) = SCPI 0x0803DA1C | i32; query 0x0803DA48 | C |
| Measurement items | i32 flags at 0x20001D58 + 0x30*ch + 4*item (item 0..11) | set `DAT_20000250 = ch`, then `FUN_0800FF30(item)` (toggle, max 10 on) | i32 | C |
| Cursor type | 0x20001D51 (u8 0..3), 0x2000024C (u8 0 V / 1 T / 2 off), 0x20001D50 (u8 V-cursor channel) | write the three bytes as in 4.5, then `FUN_08013FA8(0)` | bytes | C |
| Cursor selection | 0x20002540 (u8, 0 A / 1 B / 2 AB) | write | byte | C |
| Cursor move | rows 0x20001D40/44 (i32 1..199), columns 0x20001D48/4C (i32 0..300) | `FUN_08013FA8(±n)` (rows), `FUN_08013E64(±n)` (columns) | values f64 0x20002510/18/30, i64 0x20002520/28/38 | C |
| Setup slot / save / recall | 0x200002F4 (u8 0..3) | `FUN_080409C4()` save, `FUN_080403A4()` recall | byte | C |
| Reference waveforms | source 0x20002910 (u8), slot 0x20002924 (s8 0..3), shown 0x20001DBC[4] (u8) | save `FUN_080407A8()`; show: write byte, `FUN_08033B60()`, `FUN_080392BC()`, `FUN_080391F8(slot)` | bytes | C |
| File save | type 0x200002F5, wave name 0x200002F6, image name 0x200002F7, wave source 0x200002F8 (u8) | wave `FUN_080242C4(name, src)`; image: as in 6.4 | bytes | C |
| Brightness | 0x20001DC0 (u8 0..9 = 10..100 %) | write, `FUN_080329F0((n+1)*10)` (= `:PRACTISE:BNESS` 0x0803F5B0) | byte; query 0x0803B738 | C |
| Backlight time | 0x20001DC1 (u8 0..3 = 30 s/60 s/120 s/unlimited) | write, `FUN_0804046C()` | byte; query 0x0803B6E8 | C |
| Menu time | 0x20001DC2 (u8 0..4 = 5/10/20/30/60 s) | write, `FUN_0804049C()` | byte; query 0x0803BAA0 | C |
| Shutdown time | 0x20001DC4 (u8 0..3 = 10/30/60 min/unlimited) | write, `FUN_080404D4()` | byte; query 0x0803BED0 | C |
| Buzzer | 0x20001DC3 (u8) | SCPI `:FUNCtion:BUZZer` 0x0804148C (any mode; also mirrors 0x2000E831) | byte; query 0x0803B8A8 | C |
| Language | 0x20001C68 (u8 0..7) | `:PRACTISE:LANGE` setter 0x080416BC (number text) | byte | C |
| USB mode | 0x20001DC5 (u8, 1 HID / 0 MSC) | write, `FUN_08021E70()` | byte | C |

### 0.2 Corrections to earlier notes found on the way
- System -> System page 1/2 key F3 **Buzzer exists only in generator mode**: the label, the enable flag and
  the handler all test device mode `DAT_20001C60 == 1`. In scope mode the key is blank and disabled. (C)
- System page 2/2 F2 "Default" (string 0x30) is the **factory reset**: confirm popup "Press <F2> for factory
  setting", then `FUN_080388BC`, which **formats drive 1:** (FatFs `f_mkfs`, `FUN_08037B1C` writes
  "NO NAME FAT32"; the caller `FUN_08015594` loops forever if formatting fails), deletes 1:/system, reloads
  the factory block from flash, loads defaults and preset system values. (C; "f_mkfs" identification I, from
  the boot-sector writes)
- `:HORizontal:XY ON` over SCPI stores 0x20001D30 = 1 **before** calling `FUN_080247B4`, so the two
  `FUN_08012B38(ch, 1)` calls inside are refused (popup 0x14) and the measurement panel is not hidden
  (popup 0x1D). Only the menu path forces both channels on. scpi.md says the SCPI command forces them on;
  the code says it does not. (C)
- `:CHx:DISPlay` writes R+0 before `FUN_08012B38` checks XY/stop state, so a refused change leaves the RAM
  byte changed while the hardware is not. (C)
- `:CHx:PROBe:UNIT` only calls `FUN_0802EEF4(ch)`; the menu recomputes the attenuation from the ratio index of
  the new unit (`FUN_0802ED9C`). After the SCPI change the factor of the old unit stays in R+0x14. (C)
- `:TRIGger:EDGe` does not call `FUN_08021468`, which writes the FPGA threshold pair (0x33/0x34 or
  0x35/0x36, level ±12 counts depending on the slope). The menu does. (C; visible effect I)
- Queries 0x0801A988 (XY), 0x0801A7D4 (REFResh), 0x0801A748 (COUNter) and 0x0801A814 (HORizontal:SCALe)
  `sprintf` into a local buffer and return its address (checked in the disassembly for 0x0801A988). The SCPI
  dispatcher copies it at once, so this works there; from our own code read the RAM variable instead. (C)

### 0.3 Could not determine (open points)
1. Nothing here was checked on the screen. In particular:
   - The Channel probe sub-page draws title string 0x09 "Coupling" (C), which looks like a firmware slip;
     whether a title row is visible at all on this LCD layout is unknown.
   - Which physical arrow is code 13 and which is 14 (left/right) is still open (mcu_peripherals.md 5.2).
2. The exact meaning of the style arguments of `FUN_0801BB10` (args 6..10: colour, highlight, greyed). The
   Cursor label is drawn with style 8 instead of 1 in XY mode (greyed, I); the cursor A/B/AB keys pass a
   "selected" flag (highlight, I).
3. `FUN_0801C048` returning 4 is read as "file not found" (popup "No saved setting") - I.
4. File names written by `FUN_080242C4` / `FUN_08023CD4` (Save -> File -> Wave) were not traced.
5. What exactly `FUN_0802D26C` (Auto Calibration) does after the table rewrite is taken from scpi.md, not
   re-read here.
6. The "Turned on" time format (`FUN_08042A28(*(u32*)0x200003A8)`) was not traced.
7. Popup 0x11 (About) uses string ids 0xA1..0xA4, which are not in strings_en.txt; the four lines are built
   by `FUN_080276A4` (Model / SN / Ver / Checksum) (C), how they are placed was not traced.
8. Whether anything other than the stock soft-key bar needs a redraw request after a direct apply call; the
   apply functions set their own flags (`FUN_080392D8`, `FUN_08039238`, ...), and the display task picks
   them up (I).
9. Wave Calc (menu 2) is listed but not analysed in depth: `FUN_080449A4()` returns 0 for this model, so it is
   unreachable here.

---

## 1. How the menu system works (scope mode)

### 1.1 State
| Address | Width | Meaning | Ev. |
|---|---|---|---|
| 0x2000C76C | u8 | current menu (0..10) | C |
| 0x2000C76D + menu | u8 | current sub-page of each menu (0..2); persists when the menu is closed | C |
| 0x2000C778 + 3*menu + sub | u8 | last soft key (0..3) pressed in that [menu][sub-page]; written by `FUN_0802FC54` inside `menu_softkey_dispatch`. `FUN_0803A78C()` reads [menu][0], `FUN_0803A7A0()` reads [menu][1]. Sub-pages 1 and 2 pick their content from these bytes | C |
| 0x2000C79C + 4*menu | u32 (read as u8) | page within the menu, shared by all sub-pages of that menu | C |
| 0x20000508 | u8 | page saved when the sub-page was last changed (`FUN_080412F4`); Back restores it | C |
| 0x2000279A | u8 | stock menu visible | C |
| 0x20000501 | u8 | arrow-key focus (0 Trigger, 1 Channel, 2 Cursor, 3 Hori, 9/10 generator) | C |
| 0x200004F2 | u8 | confirmation pending: bit 0 set, bits 4..7 = soft key index that confirms | C |
| 0x2000279C + 12*k (k = 0..3) | 12 B | soft-key record: +0..+7 geometry (I), +8 redraw (0x200027A4/B0/BC/C8), +0xA **enabled** (0x200027A6/B2/BE/CA), +0xB highlighted (0x200027A7/B3/BF/CB) | C (layout I) |
| 0x20002784 | 12 B | Back-key record: +8 redraw 0x2000278C, +0xA enabled 0x2000278E (Back highlight), +0xB highlight 0x2000278F | C |
| 0x20002790 | 12 B | whole menu: +8 redraw 0x20002798, +0xA visible 0x2000279A | C |

### 1.2 Tables (11 words per row, row = sub-page, column = menu; Thumb addresses shown even)
| menu | label sub0 / sub1 / sub2 | key sub0 / sub1 / sub2 | enter sub0 / sub1 / sub2 |
|---|---|---|---|
| 0 Trigger | 0x080218DC / 0x08021BB8 / **0** | 0x08042CE0 / 0x08042DC4 / 0x08042DC4 | 0x08021B98 / 0x08021C60 / 0x08021C60 |
| 1 Channel | 0x08010744 / 0x080109C4 / 0x08010BF8 | 0x0802EF74 / 0x0802F0B0 / 0x0802F0F4 | 0x0802F110 / 0x0802F14C / 0x0802F1D8 |
| 2 Measure | 0x080189B8 / 0x08018AC0 / 0x080192BC | 0x08018788 / 0x080187EC / 0x080188D8 | 0x08018A84 / 0x08019220 / 0x08019390 |
| 3 Hori | 0x0802789C / **0** / **0** | 0x080277C0 / **0** / **0** | 0x08027B58 (all three) |
| 4 Save | 0x0801CBC0 / 0x0801CC84 / 0x0801D13C | 0x0801C96A / 0x0801C99C / **0** | 0x0801CC60 / 0x0801D0C4 / 0x0801D500 |
| 5 System | 0x080228B0 / 0x08022B8C / **0** | 0x080224DC / 0x08022604 / **0** | 0x08022B2C / 0x080231F4 / 0x0802329C |

Neither the label dispatcher `FUN_080105F4` nor `menu_softkey_dispatch` checks for 0 (C). **Never set a
sub-page whose table entry is 0**: (0,2), (3,1), (3,2), (4,2), (5,2). Drawing or a soft key there jumps to
address 0 -> HardFault -> power off. Reachable (menu, sub) pairs in stock: (0,0) (0,1) (1,0) (1,1) (2,0)
(2,1) (2,2) (3,0) (4,0) (4,1) (5,0) (5,1). (1,2) is valid but nothing opens it.

### 1.3 Stock key flow (scope_key_handler 0x0803E4C4, key_task 0x080203BC)
- Soft key k (codes 1..4) **(C)**: `FUN_0802FCFC()` (clears the popup: 0x2000272E = 0, 0x2000008C = 0, sets
  0x20002690); if the menu is visible and key k is enabled: `menu_softkey_dispatch(k)` (0x0802E9E4: stores
  0x2000C778[3*menu+sub] = k, calls `key_table[sub][menu](k)`), then `FUN_0802E830(5)`. If the menu is hidden
  and the current menu is not 7: `FUN_08010628(1)` (show) + `menu_enter_dispatch(0)` - the press only wakes the
  menu.
- `FUN_0802E830(5)` (only when the menu is visible): `menu_enter_dispatch(0)` (re-runs the enter function of
  the now-current sub-page, which sets the four enable flags and 0x2000278E), clears the five highlight bytes,
  `FUN_080391BC()`.
- While a key is held, keys 1-4 and Back highlight their soft key (`FUN_0802E830(0..4)`) (C).
- Menu keys: `FUN_0801067C(n)` (if n is already the current menu: toggle visibility, else show), then
  `menu_open(n)` (0x080412D0: sets 0x2000C76C, enter dispatch, `FUN_0803928C()` redraw flags). The sub-page
  and page are kept from last time. (C)
- Back (code 8): `FUN_08040580()` (page := 0x20000508, then 0x20000508 := 0); if the sub-page is 0: hide
  the menu (`FUN_08010628(0)`); else `FUN_080412F4(sub-1)`, `FUN_0802E830(5)`, `FUN_080391BC()`. (C) So Back
  on sub-page 0 also resets the page to the saved value (normally 0). (C; not seen on the device)
- Confirmation: while `DAT_200004F2 & 1`, key_task drops every key except Back (cancels: 0x200004F2 = 0,
  popup cleared) and the soft key `(DAT_200004F2 >> 4) + 1`. The second press of that key runs the action in
  the same handler. (C)

### 1.4 Calling a stock handler directly
Handlers are context dependent (C):
- They read the page (`FUN_0803B0A8` = page of the **current** menu 0x2000C76C) and, in sub-pages 1/2, the
  last-key bytes 0x2000C778[...] to decide what the sub-page is.
- They change sub-page and page through `FUN_080412F4` / `FUN_08041318`, which act on the **current** menu. A
  handler of menu A called while 0x2000C76C = B corrupts menu B's sub-page.
- They do not check the enable flags. Some disabled keys do something harmful if called: `menu0_sub1_key(3)`
  stores sweep = 3 (invalid); `FUN_0802F1F8(ch, 2)` starts the user-ratio edit even in V mode.

Recipe that reproduces a stock press of key k on (menu M, sub S, page P) exactly:
1. 0x2000C76C = M; 0x2000C76D[M] = S; *(u32*)(0x2000C79C + 4*M) = P; for S >= 1 set 0x2000C778[3M] (and for
   S = 2 also 0x2000C778[3M+1]) to the key that opened the sub-page.
2. `FUN_0802FCFC()`.
3. `menu_softkey_dispatch(k)` (0x0802E9E4).
4. `FUN_0802E830(5)` (does nothing while the stock menu is hidden; then call `menu_enter_dispatch(0)`
   0x0802E808 yourself if you rely on the enable flags; note that `FUN_080246D0` clears the enable flags
   on every display pass while the menu is hidden).

Better for a list menu: call the "direct" functions of 0.1, then `FUN_080391BC()`.

### 1.5 Redraw requests
| Function | Sets | Use | Ev. |
|---|---|---|---|
| `FUN_080391BC` | if menu visible: 0x2000263C, 0x20002798 -> whole soft-key bar redrawn by `FUN_080246D0` | after any setting change (the SCPI dispatcher calls it after status 0, S) | C |
| `FUN_08039350` | 0x20002630, 0x2000263C, 0x20002798 | used when focus changes to the cursor | C |
| `FUN_08039330` | 0x20002630; if visible also 0x2000263C, 0x20002798 | after XY | C |
| `FUN_0803928C` | 0x20002654, 0x2000266C, 0x20002774, 0x20002750, 0x2000275C | menu_open | C |
| `FUN_080392EC` | 0x20002618 | after recall / defaults / file save (full-screen redraw, I) | C / I |
| `FUN_080391D8` | 0x20002690 | general (status area, I) | C / I |
| `FUN_08039368` | every redraw and enable flag, then `FUN_08010628(0)` (hides the menu) | defaults | C |
| `FUN_08010628(v)` | show (1) / hide (0) the stock menu | | C |

### 1.6 Popups (`FUN_0801AFE4(id, short)`; text from `FUN_0801B044`) (C)
| id | text (string ids) |
|---|---|
| 0 | Limit Reached (0x89) |
| 1 | Disconnect all inputs / Press <F3> to execute auto calibration / Otherwise press the Return key |
| 2 / 3 | Auto calibration is in progress... / Auto calibration complete |
| 4 / 5 | Press <F3> for default setting / Otherwise ... ; Default setting complete |
| 6 / 7 | Press <F2> for factory setting / Otherwise ... ; Factory setting completed |
| 8 / 10 | Saving waveform... ; Image saved |
| 0x0B / 0x0C / 0x0D | Save failed ; Recall failed ; Recall successful |
| 0x0E / 0x0F | No saved waveform ; No saved setting |
| 0x10 | Operation is restricted in stop state |
| 0x11 | About (4 lines from `FUN_080276A4`) |
| 0x14 | XY Mode (0x18) - channel switch refused in XY |
| 0x15 / 0x16 | Channel 1 is off / Channel 2 is off |
| 0x17 / 0x18 / 0x19 | arrow legends: Vertical Scale + Vertical Position ; Horizontal Position + Horizontal Time Base ; None + Trigger level |
| 0x1C | Restart the machine / to start the upgrade |
| 0x1D | XY mode is on, measurement is disabled |
| 0x20..0x24 | value popups: Vertical Position "x.xx div", Vertical Scale (V/div text), Horizontal Position, Horizontal Time Base, Trigger level |
| 0x25 / 0x26 / 0x27 | "Sucess" (string 0x97 / 0x9A / 0x99) after wave file / setup / reference save |

### 1.7 Arrow keys (codes 11..14) by focus 0x20000501 (C)
Focus is set by the menu keys: Trigger -> 0, CH -> 1, Hori -> 3, Measure -> 2 only if the last sub-page-0 key
of menu 2 was Cursor (otherwise unchanged), Measure F2 Cursor -> 2. Save and System do not change it.
Step n from `FUN_0803A5CC`: 1 at once, nothing until 600 ms, then 1 / 3 / 5 per 100 ms (only where repeat is
allowed, `DAT_20000490 = 1`). **The first arrow press hides the stock menu** unless focus = 2 or the probe
user-ratio edit is active (`FUN_0803A5CC`). A list menu must therefore keep the arrows away from
scope_key_handler while it is open.

| focus | 11 | 12 | 13 | 14 |
|---|---|---|---|---|
| 0 Trigger | level `FUN_080214B0(+n)` | `FUN_080214B0(-n)` | nothing | nothing (`FUN_0802FCFC` only) |
| 1 Channel | position `FUN_080126F0(ch,+n)`, popup 0x20 (user-ratio edit: digit +, `FUN_080106B0`) | `-n` | V/div `FUN_0802392C(ch,+1,1)` + `FUN_0803E3F4(ch)`, popup 0x21, no repeat (edit: cursor right/left `FUN_08010728(ch,+1)`) | `-1` |
| 2 Cursor | `FUN_08013FA8(-n)` (horizontal lines) | `FUN_08013FA8(+n)` | `FUN_08013E64(-n)` (vertical lines) | `FUN_08013E64(+n)` |
| 3 Hori | timebase `FUN_08020610(+1)`, popup 0x23 | `FUN_08020610(-1)` | H position `FUN_080167C0(+n,1)`, popup 0x22 | `FUN_080167C0(-n,1)` |

Chords: code 19 (13+14) with current menu 3 -> H position 0; code 20 (11+12) with current menu 1 ->
`FUN_080128A0(ch, 0)` (position 0). Factory/calibration modes (0x20000174, 0x20000320, 0x20000304,
0x2000030C/31C/31D, 0x20002782) redirect the arrows to calibration adjusters - not normal operation (C).

---

## 2. Menu 0 - Trigger

Opened by Trigger (code 17): `FUN_0801067C(0)`, `menu_open(0)`, popup 0x19 (arrow legend) or 0x15/0x16 if the
*selected* channel is off, focus := 0. (C)
Enter: sub 0 enables F1-F4; sub 1 enables F1-F3 (F4 disabled). (C)

### 2.1 Sub-page 0, page 0 - title 0x08 "Trigger"
| Key | Label (upper / lower) | Action | RAM | Direct / SCPI | Ev. |
|---|---|---|---|---|---|
| F1 | 0x20 Source / "CH1" or "CH2" | toggle source; `FUN_08042C5C()` (packs FPGA 0x31, writes 0x2F), `FUN_08039238(1)` | 0x20001CD0 u8 | SCPI `:TRIGger:SOURce` set 0x0801C7CC (`CH1`/`CH2`, table 0x08047568), query 0x0801C468 - same code | C |
| F2 | 0x09 Coupling / 0x1D DC or 0x1E AC | toggle; `FUN_08042C50(v)`, `FUN_08021468(src)` (threshold pair from the level stored for [src][coupling]), `FUN_08042C5C()` | 0x20001CD1 u8 | SCPI `:TRIGger:COUPling` 0x0801C6C0 (`DC`/`AC`), query 0x0801C430 - same code. The level is stored per [source][coupling], so changing the coupling recalls the other level | C |
| F3 | 0x5F Type / 0x21 Auto, 0x22 Normal, 0x23 Single | opens sub-page 1 (`FUN_080412F4(1)`) | 0x20001CD3 u8 | see 2.3 | C |
| F4 | "1/2" | page := 1 (`FUN_08041318(1)`) | 0x2000C79C | - | C |

### 2.2 Sub-page 0, page 1
| Key | Label | Action | RAM | Direct / SCPI | Ev. |
|---|---|---|---|---|---|
| F1 | 0x5C Slope / 0x5A Rising edge (0) or 0x5B Falling edge (1) | toggle; `FUN_08021468(src)`; `FUN_08042C5C()` | 0x20001CD2 u8 | SCPI `:TRIGger:EDGe` 0x0801C79C (`RISe`/`FALL`) does `FUN_08042C5C()` + `FUN_08039228()` but not `FUN_08021468` (0.2). Query 0x0801C450 | C |
| F2 | 0x60 Trigger center (one line) | `FUN_08042EB0()`: DC coupling: level := (max+min)/2 of the source signal; AC: level := 0; `FUN_08021468`, `FUN_08039238(0)`. Menu stays open | 0x20001CD4.. | no SCPI | C |
| F3 | 0x65 Force (one line) | `FUN_08015C94(0)`: only while running (STOP flag 0x20000158 = 0): FPGA 0x30 := 1 (source CH1) / 2 (CH2) | - | no SCPI | C |
| F4 | "2/2" | page := 0 | | | C |

### 2.3 Sub-page 1 - Sweep ("Type"), title 0x5F "Type"
Labels are drawn only when 0x2000C778 (last key of sub-page 0) == 2, which is always true when F3 opened it.
F1 0x21 Auto, F2 0x22 Normal, F3 0x23 Single (one line each, current value not marked), F4 blank/disabled. (C)
Handler `menu0_sub1_key(k)` 0x08042DC4 (C):
`DAT_20001CD3 = k; FUN_08042C5C(); FUN_08040598(1)` (**forces RUN**: FPGA 0x2D = 0, STOP flag cleared);
`FUN_08040A3C()` (roll mode on when timebase index >= 24 and Auto); if k == 2 and `FUN_080217B0(1) != 4`:
`FUN_08042520()` (arm); `FUN_080421DC(0)`; `FUN_080412F4(0)` (back to sub-page 0).
SCPI `:TRIGger:SWEep` 0x0801C800 (`AUTo`/`NORMal`/`SINGle`, table 0x0804758C) runs the same sequence without the
last step; query 0x0801C494. (C)

### 2.4 Trigger level (arrow keys, no soft key)
Counts: i32 at 0x20001CD4 + 8*src + 4*coupling, clamped to ±(DAT_200002D8/2)*DAT_200002DC (S: ±4 div). Volts:
f64 at 0x20001CE8 + 16*src + 8*coupling. Set: `FUN_08021654(counts)` (absolute) or `FUN_080214B0(±n)`
(relative, popup 0x24 with the value); SCPI `:TRIGger:EDGe:LEVel` 0x0801C700 takes volts at the tip with an SI
prefix. **All three end with `FUN_08010628(0)`, which hides the stock menu.** Read: `FUN_0803B474()` -> "1.20 V",
"800mV" (unit V or A) in the static buffer 0x2000C758, shared with the V/div text - copy before the next call;
SCPI query 0x0801C448 returns the same. (C)

---

## 3. Menu 1 - Channel (applies to the selected channel ch = 0x200001CA)

Opened by CH (code 6): if menu 1 is current and visible, swap the selected channel (`FUN_0802F7A4`); otherwise
`menu_open(1)`, focus := 1. Then popup 0x17 (legend) or 0x15/0x16 if ch is off, `FUN_08010628(1)`,
`FUN_080391BC()`. Title: text "CH1"/"CH2" by ch. (C)
Enter sub 0: F1-F3 enabled, F4 enabled iff `FUN_08016CF0() == 0` (model chars 4/6 are not '-'/'5': true here). (C)

### 3.1 Sub-page 0
| Key | Label | Action | RAM | Direct / SCPI | Ev. |
|---|---|---|---|---|---|
| F1 | 0x45 Switch / 0x29 ON or 0x2A OFF | `FUN_08012B38(ch, !on)`: refused in XY mode (popup 0x14) or when stopped and the channel has no captured data, `DAT_200001D8[ch] == 0` (popup 0x10). Otherwise stores R+0; when switching a channel off while the other channel is on it toggles the selection 0x200001CA (`FUN_0802F7A4`, a plain toggle: correct for the menu, which always acts on the selected channel; a direct call for the non-selected channel moves the selection onto the channel being switched off); re-applies the front end, FPGA 0x27, `FUN_080421DC`. Returns 1 / 0. (Then `FUN_08044784` on Wave Calc models only) | R+0x00 u8 | call `FUN_08012B38` directly. SCPI `:CH1:DISPlay` 0x0801A050 / `:CH2:` 0x0801A238 (`OFF`/`ON`) pre-writes the byte (0.2). Query 0x0801A564 / 0x0801A668 | C |
| F2 | 0x09 Coupling / 0x1D DC, 0x1E AC, 0x1F GND | cycles DC -> AC -> GND -> DC, then `FUN_0802ED74(ch, v)` (store, `FUN_08012A54`, `FUN_08023344(ch,0)` relays + ADC word, `FUN_080392D8`) | R+0x08 i32 | `FUN_0802ED74(ch, v)`; SCPI `:CHx:COUPling` 0x0801A02C / 0x0801A214 (`DC`/`AC`/`GND`, always status 3), query 0x0801A550 / 0x0801A654 | C |
| F3 | 0x0A Probe (one line, no value) | opens sub-page 1 (probe). `FUN_08016DC4()` always returns 1, so the alternative "cycle the ratio in place" branch is dead code | - | - | C |
| F4 | 0x0E Bandwidth / 0x58 Full band (0) or "20MHz" (1) | toggle, `FUN_0802ECEC(ch, v)` (bit ch of 0x200001DA, FPGA 0x2E, inverted on _LS boards) | R+0x0C i32 | `FUN_0802ECEC`; SCPI `:CHx:BANDwidth` 0x0801A008 / 0x0801A1F0 (`OFF` = full, `ON` = 20 MHz, status 3), query 0x0801A53C / 0x0801A640 | C |

### 3.2 Sub-page 1 - probe page (0x2000C77B, last sub-0 key of menu 1, == 2)
Title string 0x09 "Coupling" (C; see 0.3). Enter: F1, F2 enabled; F3 enabled iff unit = A; F4 disabled. All three
keys go through `FUN_0802F1F8(ch, k)`, which first cancels a running user-ratio edit (`FUN_0802E214`). (C)

| Key | Label | Action | RAM | Direct / SCPI | Ev. |
|---|---|---|---|---|---|
| F1 | 0x0B Unit / "V" or "A" | toggle unit, then `FUN_0802ED9C(ch, R+0x10)` (V) or `FUN_0802ED9C(ch, R+0x28)` (A): recomputes the attenuation R+0x14 = 1/factor (factor table 0x08047E94 = 1, 10, 100, 1000, 10000), R+0x24, tip V/div R+0x18, cursor values, redraw | R+0x29 u8 (0 V, 1 A) | menu path as direct call; SCPI `:CHx:PROBe:UNIT` 0x0801A1AC / 0x0801A394 (first char `V` = volts, anything else = amps) does not recompute R+0x14. Query 0x0801A5F4 / 0x0801A6FC | C |
| F2 | 0x0C "Radio" (= ratio) / V: "1X" "10X" "100X" "1000X" "10000X" (0x08047EA0[R+0x10]); A: "1.0V/A" "0.1V/A" "0.01V/A" (0x08047EB8[R+0x28]) | V: cycle R+0x10 0..4, `FUN_0802ED9C(ch, idx)`. A: cycle R+0x28 0..2, `FUN_0802ED9C(ch, idx)`, `FUN_0802E220(R+0x14, ch, 6)` (rebuilds the user text 0x2000E854 + 15*ch, "x.xxxxxV/A") | R+0x10 u8 / R+0x28 s8 | `FUN_0802ED9C(ch, idx)`; SCPI `:CHx:PROBe` 0x0801A0E4 / 0x0801A2CC: V mode keywords `1X`..`10000X` (same call); A mode takes a number (V/A, clamped 1e-5..1e5) into R+0x14. Query 0x0801A5CC / 0x0801A6D4 ("10X" or the user text) | C |
| F3 (A only) | 0x0D User / user value with edit cursor (`FUN_0802E574`) | `FUN_0802E220(...)`, `FUN_0802E2D8(ch)`: edit mode 0x20000541 := ch, digit 0x20000540 := 0. Arrows 11/12 change the digit (`FUN_0800EB5C`, clamp 1e-5..1e5, apply `FUN_0802EEF4(ch)`), 13/14 move the digit (0..5). Ends (0x20000541 := 2) on any probe-page soft key, Back, or any physical key other than the soft keys and arrows (`FUN_0803A67C`) | R+0x14 f32 | SCPI `:CHx:PROBe <number>` in A mode | C |
| F4 | - | disabled | | | C |

Dead code: a second sub-page-1 variant for "last key == 1" (DC / AC / GND list, handler `FUN_0802ED74` + back)
is never opened, because F2 cycles in place. Sub-page 2 (label 0x08010BF8 draws nothing, handler 0x0802F0F4
is empty) is never opened. (C)

### 3.3 Not on a soft key: V/div and position (arrows, 1.7)
- V/div index R+0x20 (u8), range `DAT_200001C8..C9` = 4..13 = 10 mV, 20, 50, 100, 200, 500 mV, 1, 2, 5, 10 V
  (ADC V/div; shown value = x probe factor) (C, list S). Absolute: `FUN_08023A2C(ch, idx, 1)` then
  `FUN_0803E3F4(ch)` (SCPI `:CHx:SCALe` path) - **only on an enabled channel**: on an OFF channel it zeroes
  R+0x20 and shows popup 0x15/0x16. Text: `FUN_08039B34(ch)` ("100mV", "1.00 V", unit V/A; static 0x2000C758).
- Position R+0x04 (i32, 25 counts per div, clamp ± `DAT_20001C58[ch]`*25). Absolute: `FUN_080128A0(ch, counts)`
  (zeroes, adds with clamp, popup 0x20) or write + `FUN_080126F0(ch, 0)` (SCPI `:CHx:OFFSet` 0x0801A088 /
  0x0801A270 path). Channel off -> popup 0x15/0x16, nothing changed.

---

## 4. Menu 2 - Measure / Cursor (/ Wave Calc)

Opened by Measure (code 15): `FUN_0801067C(2)`, `menu_open(2)`; focus := 2 only if 0x2000C77E (last sub-0 key
of menu 2) == 1 (Cursor). (C)

### 4.1 Sub-page 0 - title 0x02 "Measure"
Enter: F1, F2 enabled; F3 = Wave Calc availability; F4 disabled; Back highlight off (0x2000278E = 0). (C)
| Key | Label | Action | Ev. |
|---|---|---|---|
| F1 | 0x47 Measure (one line) | sub-page 1, measure variant (`FUN_080412F4(1)`) | C |
| F2 | 0x48 Cursor (one line; other style in XY mode) | XY on: popup 0x1D, nothing else. Else sub-page 1 cursor variant, focus := 2 (`FUN_080412E8(2)`), `FUN_08039350()` | C |
| F3 | 0xB6 Wave Calc, only if `FUN_080449A4() == 1` | needs model char 4 in {'4','5','7'} or chars 4/6 = '-'/'5', and factory flag 0x20001ECF == 1 -> **never on HDS2202S_LS**: no label, disabled, handler ignores it | C |
| F4 | - | disabled | C |

### 4.2 Sub-page 1, measure variant (0x2000C77E == 0) - title 0x47 "Measure"
Enter: F1-F3 enabled, F4 disabled. (C)
| Key | Label | Action | RAM | Direct / SCPI | Ev. |
|---|---|---|---|---|---|
| F1 | 0x47 Measure / 0x43 ON or 0x44 OFF (ON shown when the value is 1 and XY is off) | `FUN_0800FFD8(!v)` (refused in XY: popup 0x1D), `FUN_080391D8()` | 0x20001D54 i32 | `FUN_0800FFD8(v)`; SCPI `:MEASurement:DISPlay` 0x0803DA1C (`OFF`/`ON`, status 3), query 0x0803DA48 | C |
| F2 | 0x20 Source / "CH1" or "CH2" | toggles 0x20000250. Only selects which channel's item list F3 edits; reset to 0 by defaults and recall; not a measurement setting | 0x20000250 u8 | write | C |
| F3 | 0x24 Add Del (one line) | sub-page 2, item list (`FUN_080412F4(2)`) | | | C |
| F4 | - | disabled | | | C |

### 4.3 Sub-page 2, item list (0x2000C77E == 0 and 0x2000C77F == 2) - title 0x24 "Add Del"
Four pages (page word 0x2000C7A4; `FUN_08019458()` returns 1, so the 4-page layout is always used); all four
keys enabled. Each item: upper line = name, lower = a 10x10 check box (`FUN_08041214`) showing
`*(i32*)(0x20001D58 + 0x30*src + 4*item)` with src = 0x20000250. Press -> `FUN_0802D150(k)` ->
`FUN_0800FF30(item)`: toggles for src; switching ON is refused (popup 0 "Limit Reached") when 10 items are
already on across both channels. F4 cycles the page (`FUN_08041318`). (C)
| page | F1 | F2 | F3 | F4 |
|---|---|---|---|---|
| 0 | 0x35 Freq (item 0) | 0x34 Period (1) | 0x3B Amp (2) | "1/4" |
| 1 | 0x3A Min (3) | 0x39 Max (4) | 0x37 PK-PK (5) | "2/4" |
| 2 | 0x36 Mean (6) | 0x38 RMS (7) | 0x7E Rise Time (8) | "3/4" |
| 3 | 0x7F Fall Time (9) | 0x3C +PulseWidth (10) | 0x3D -PulseWidth (11) | "4/4" |

Item numbers equal the SCPI measurement item numbers (`FUN_08039674(ch, item)`, `:MEASurement:CHx:<item>?`
queries read values whether or not the item is shown). No SCPI selects items. (C)

### 4.4 Sub-page 1, cursor variant (0x2000C77E == 1) - title 0x48 "Cursor"
Enter: if the cursor type is None only F1 is enabled, else F1-F4. (C)
| Key | Label | Action | RAM | Ev. |
|---|---|---|---|---|
| F1 | 0x17 Type / 0x13 CH1 Voltage, 0x14 CH2 Voltage, 0x16 Time, 0x46 None | sub-page 2, type list | 0x20001D51 u8 (0..3) | C |
| F2 | "A" / cursor A value | 0x20002540 := 0 (arrows move A) | 0x20002540 | C |
| F3 | "B" / cursor B value | 0x20002540 := 1 | | C |
| F4 | "AB" / difference | 0x20002540 := 2 (arrows move both) | | C |

Values (F2-F4 lower lines; not drawn when 0x2000024C == 2 or type == None; the key matching 0x20002540 is drawn
highlighted): voltage mode (0x2000024C == 0): `FUN_0803B694(f64, ch=0x20001D50)` of 0x20002510 (A), 0x20002518
(B), 0x20002530 (dV); time mode (== 1): `FUN_0803B318(i64)` of 0x20002520 (A), 0x20002528 (B), 0x20002538 (dt).
Values are recomputed by `FUN_08013FA8` (rows) and `FUN_08013E64` (columns). (C)

### 4.5 Sub-page 2, cursor type list (0x2000C77E == 1) - title 0x17 "Type"
All keys enabled, one line each, current value not marked. Handler `menu2_sub2_key` 0x080188D8 (C):
| Key | Label | Action |
|---|---|---|
| F1 | 0x13 CH1 Voltage | CH1 on: 0x20001D51 := 0, 0x2000024C := 0, 0x20001D50 := 0, `FUN_08013FA8(0)`, back to sub-page 1, `FUN_080391D8()`. CH1 off: popup 0x15 only |
| F2 | 0x14 CH2 Voltage | CH2 on: 1 / 0 / 1, same calls. Off: popup 0x16 |
| F3 | 0x16 Time | 0x20001D51 := 2, 0x2000024C := 1, back, `FUN_080391D8()` |
| F4 | 0x46 None | 0x20001D51 := 3, 0x2000024C := 2, back, `FUN_080391D8()` |

### 4.6 Wave Calc variant (unreachable on this model, listed for completeness)
Sub-page 1 when 0x2000C77E == 2: title 0xBA; F1 0xB7 Param 1 / CH1|CH2 (`FUN_0803BF30`) -> `FUN_080447F4`;
F2 0xB8 Param 2 (`FUN_0803BF3C`) -> `FUN_08044868`; F3 0xB9 Calc Type / "+" "-" "*" "/" or OFF
(`FUN_0803BF5C`) -> `FUN_08044930`; F4 0x11 Voltage / `FUN_0803BAE8()` (hidden when 0x20001DBA == 4) ->
`FUN_08044714`. Opening it calls `FUN_08044694`. (C, not analysed further)

### 4.7 Arrow keys
Focus 2 (cursor): see 1.7. Rows (0x20001D40 A, 0x20001D44 B, 1..199) and columns (0x20001D48 A, 0x20001D4C B,
0..300) move regardless of the cursor type; only the drawing depends on it (C; drawing I). With the measure
variant open, focus is whatever it was before.

---

## 5. Menu 3 - Acquire / Hori

Opened by Hori/Acquire (code 7): `FUN_0801067C(3)`, popup 0x18 (legend) or 0x15/0x16 for the selected channel,
`menu_open(3)`, focus := 3. Only sub-page 0 exists. Enter 0x08027B58 enables all four keys on both pages.
Title 0x00 "Hori". Handler `menu3_sub0_key` 0x080277C0. (C)

### 5.1 Page 0
| Key | Label | Action | RAM | Direct / SCPI | Ev. |
|---|---|---|---|---|---|
| F1 | 0x0F Acqu Mode / 0x27 Sample (0) or 0x10 Peak Detect (1) | toggle, `FUN_0800EB0C(v)` (stores, FPGA 0x2B, re-apply when running and `FUN_0803B27C() == 1`) | 0x20001D08 u8 | `FUN_0800EB0C`; SCPI `:ACQuire:MODe` 0x0801C684 (`SAMPle`/`PEAK`), query 0x0801C410 | C |
| F2 | 0x28 Length / "4K" or "8K" (0x08047D88[v]) | `FUN_0800EA4C(!v)`: refused while stopped (popup 0x10), else store, `FUN_080421DC(0)`, `FUN_080391E8()` | 0x20001D09 u8 | `FUN_0800EA4C` (returns 1 done); SCPI `:ACQuire:DEPMem` 0x0801C658 (`4K`/`8K`), query 0x0801C3F8 | C |
| F3 | 0x18 XY Mode / 0x29 ON or 0x2A OFF | `FUN_080247B4(!v)`. ON: both channels on (`FUN_08012B38`), measurement panel saved to 0x20000198 and hidden (`FUN_0800FFD8(0)`), forces RUN (`FUN_08040598(1)`). OFF: panel restored, ... Then stores the byte, FPGA 0x2C, roll check, `FUN_08039330()` | 0x20001D30 u8 | `FUN_080247B4(v)`; avoid SCPI `:HORizontal:XY` 0x0801AB80 (0.2) | C |
| F4 | "1/2" | page := 1 | | | C |

### 5.2 Page 1
| Key | Label | Action | RAM | Direct / SCPI | Ev. |
|---|---|---|---|---|---|
| F1 | 0x59 Refresh / 0x5D High (0) or 0x5E Low (1) | `FUN_0801E6EC(!v)` (stores, FPGA 0x76) | 0x20001D34 i32 | `FUN_0801E6EC`; SCPI `:HORizontal:REFResh` 0x0801AA5C (first char H/h or L/l) | C |
| F2 | 0x6A Hor center (one line) | `FUN_080167C0(-DAT_20001D10, 1)` -> horizontal position 0 | 0x20001D10 | - | C |
| F3 | 0x3E Counter / ON or OFF | toggles the variable only; the display task draws the counter when 1 and XY is off (`FUN_080465C8`) | 0x20001D38 i32 | write + 0x20002690 = 1; SCPI `:HORizontal:COUNter` 0x0801A9C4 (`OFF`/`ON`) | C |
| F4 | "2/2" | page := 0 | | | C |

### 5.3 Not on a soft key: timebase and horizontal position (arrows, focus 3)
- Timebase index 0x20001D20 (u8, 0..36 = 1 ns .. 1000 s, list in scpi.md 3.2; running limits
  `DAT_20000108`..`DAT_2000012C`; while stopped only zooms of the stored record, refused with popup 0
  otherwise). Absolute: write the index, `FUN_08020610(0)` (SCPI `:HORizontal:SCALe` 0x0801AAA4 path).
  Text `*(char**)(0x20001B48 + 4*idx)` ("1.0ms") or `FUN_0803B2E8()` ("M:1.0ms", static 0x200001A5). (C)
- Horizontal position 0x20001D10 (i32, 25 counts per div; forced to 50 in roll mode). Absolute: write,
  `FUN_080167C0(0, 1)` (SCPI `:HORizontal:OFFSet` 0x0801A9FC path). Text `FUN_0803A39C()` ("T:...", static
  0x20001BEC). (C)

---

## 6. Menu 4 - Save

Opened by Save (code 10): `FUN_0801067C(4)`, `menu_open(4)`. Focus unchanged. (The 3.5 s long press is the
screenshot, not a menu item.) Sub-page 2 has a label (0x0801D13C) and an enter function but **no key handler
(0)**; nothing opens it - never select it. (C)

### 6.1 Sub-page 0 - title 0x06 "Save"
F1 0x1B Configure, F2 0x49 Ref wave, F3 0x4A File (one line each): `FUN_080412F4(1)`. F4 blank, disabled. (C)
Sub-page 1 handler `menu4_sub1_key` 0x0801C99C picks the variant from 0x2000C784 (last sub-0 key). Enter
0x0801D0C4: F1-F3 enabled; F4 enabled for Ref wave and File/Wave, disabled for Configure and File/Image. (C)

### 6.2 Sub-page 1, Configure (last key 0) - title 0x1B
| Key | Label | Action | RAM | Ev. |
|---|---|---|---|---|
| F1 | 0x4B Object / "S1".."S4" (0x080481E0[v]) | cycle 0..3 (0..7 on models whose name contains 'E') | 0x200002F4 u8 | C |
| F2 | 0x06 Save (one line) | `FUN_080409C4()`: CRC of the settings block -> 0x20001E48, writes 0x1EC bytes from 0x20001C60 to `1:/system/S<n>.bin`; popup 0x26 or 0x0B Save failed | | C |
| F3 | 0x33 Recall (one line) | `FUN_080403A4()`: reads `1:/system/S<n>.bin`; not found -> popup 0x0F (I: return 4 = not found); good CRC -> copies into 0x20001C60, re-applies (`FUN_0802F6D4`, `FUN_08027C68`, `FUN_08042E9C`, `FUN_0803DABC`), **hides the menu**, popup 0x0D, `FUN_080392EC()`; read error or bad CRC -> **`FUN_08030468()` (all settings to defaults)** and popup 0x0C | 0x20001C60.. | C |
| F4 | - | disabled | | C |

### 6.3 Sub-page 1, Ref wave (last key 1) - title 0x49
| Key | Label | Action | RAM | Ev. |
|---|---|---|---|---|
| F1 | 0x20 Source / "CH1" or "CH2" | cycle 0..1 | 0x20002910 u8 | C |
| F2 | 0x4B Object / "R1".."R4" (0x08048200[v]) | cycle 0..3, `FUN_080391F8(slot)` | 0x20002924 s8 | C |
| F3 | 0x04 Display / 0x29 ON or 0x2A OFF | toggle 0x20001DBC[slot], `FUN_08033B60()` (FPGA 0x75 = mask of refs shown and loaded), `FUN_080392BC()`, `FUN_080391F8(slot)` | 0x20001DBC[4] u8 | C |
| F4 | 0x06 Save (one line) | `FUN_080407A8()`: source channel must be on (popup 0x15/0x16); captures up to 600 points, uploads to the FPGA slot (0x72-0x74, 0x77-0x7E), sets Display ON, writes `1:/system/R<n>.bin`; popup 0x27 or 0x0B | | C |

### 6.4 Sub-page 1, File (last key 2) - title 0x4A
| Key | Label | Action | RAM | Ev. |
|---|---|---|---|---|
| F1 | 0x17 Type / 0x1A Wave (0) or 0x1C Image (1) | cycle 0..1 | 0x200002F5 u8 | C |
| F2 | 0x64 File name / Wave: "wave1".."wave4" (0x08048210[0x200002F6]); Image: "image1".."image4" (0x08048230[0x200002F7]) | cycle 0..3 (0..7 on 'E' models) of the one for the current type | 0x200002F6 s8 / 0x200002F7 u8 | C |
| F3 | Wave: 0x20 Source / "CH1"/"CH2" (0x08047568[v]); Image: 0x06 Save | Wave: cycle 0x200002F8 0..1. Image: `FUN_08010628(0)` (hide), `FUN_0801858C(1)`, `FUN_0803C3B0(idx+1)` (`1:/image<n>.bmp` screenshot), popup 10, `FUN_0801858C(1)` | 0x200002F8 u8 | C |
| F4 | Wave only: 0x06 Save | `FUN_080242C4(name, src)`: popup 8, reads the record, writes the file (`FUN_08023CD4`), popup 0x25, `FUN_080392EC()`. Disabled for Image | | C |

No SCPI exists for any Save item. (S)

---

## 7. Menu 5 - System

Opened by System (code 9): `FUN_0801067C(5)`, `menu_open(5)` (menu 8 instead when the factory menu is unlocked,
0x200004F8 == 1). Focus unchanged. (The 3.5 s long press = USB MSC + upgrade flag, not a menu item.) (C)
Enter sub 0 (0x08022B2C): F1, F2, F4 enabled; F3 enabled unless page 1 in DMM mode. (C)

### 7.1 Sub-page 0, page 0 - title 0x4C "System"
| Key | Label | Action | Ev. |
|---|---|---|---|
| F1 | 0x04 Display | sub-page 1, Display variant | C |
| F2 | 0x05 System | sub-page 1, System variant | C |
| F3 | 0x2F Default setting | confirm with F3: first press popup 4, 0x200004F2 := 0x21; second F3: `FUN_08030468()` (all scope settings to defaults, device mode 0, USB forced to HID), popup 5, `FUN_0801858C(1)` | C |
| F4 | "1/2" | page := 1 | C |

### 7.2 Sub-page 0, page 1
| Key | Label | Action | RAM | Ev. |
|---|---|---|---|---|
| F1 | "USB" / "MSC" (0) or "HID" (1) | toggle, `FUN_08021E70()` (HID `FUN_08021DF4` / MSC `FUN_08021E8C`). MSC removes the SCPI device | 0x20001DC5 u8 | C |
| F2 | 0x30 Default | **factory reset**, confirm with F2: popup 6, 0x200004F2 := 0x11; second F2: `FUN_080388BC()` = format drive 1: (`FUN_08015594`, hangs if it fails), delete 1:/system, reload the factory block from flash 0x0807D800 into RAM (`FUN_0801C080`), `FUN_08030468()`, then Brightness 60 %, Backlight Unlimited, Menu time 10 s, Shutdown 30 min, Buzzer ON, USB HID; re-init USB/timers/SPI1; rewrite the system block (flash 0x0807D000) if the firmware CRC changed. Popup 7 | - | C (format I) |
| F3 | scope: 0x31 Auto Calibration (one line). Generator: 0x87 Load / 0x88 High Z or the load value. DMM: blank, disabled | scope: confirm with F3: popup 1, 0x200004F2 := 0x21; second F3: popup 2, `FUN_0801858C(1)`, `FUN_0802D26C()` (self-calibration, rewrites the zero-offset tables in the RAM factory block; S: then a settings reset), popup 3. Generator: `FUN_0803CD04()` | - | C |
| F4 | "2/2" | page := 0 | | C |

### 7.3 Sub-page 1, Display (0x2000C787 == 0) - title 0x04 "Display", page 0 only
Enter: F1-F3 enabled, F4 disabled. (C)
| Key | Label | Action | RAM | Direct / SCPI | Ev. |
|---|---|---|---|---|---|
| F1 | 0x54 Brightness / "10%".."100%" | +1, 9 wraps to 0; `FUN_080329F0((n+1)*10)` (FPGA 0xAD PWM) | 0x20001DC0 u8 0..9 | write + `FUN_080329F0`. SCPI `:DISPlay:BRIGhtness` 0x080413C4 (10..100) sets only the index; `:PRACTISE:BNESS` 0x0803F5B0 sets both. Queries 0x0803B738, 0x0803BDB0 | C |
| F2 | 0x2E Backlight time / "30s" "60s" "120s" 0x53 Unlimited | cycle 0..3, 0x20000394 := 0x080483E8[n] (30000, 60000, 120000, 1e9 ms) | 0x20001DC1 u8 | write + `FUN_0804046C()`. SCPI `:DISPlay:BACKlighttime` 0x0804135C (`30`/`60`/`120`/`UNLIMITED`) sets the index; key_task reloads the timer on the next key press. Query 0x0803B6E8 | C |
| F3 | 0x55 Menu Time / "5s" "10s" "20s" "30s" "60s" | cycle 0..4, 0x20000398 := 0x080483F8[n] | 0x20001DC2 u8 | write + `FUN_0804049C()`. SCPI `:DISPlay:MENutime` 0x080415A0 (`5`..`60`). Query 0x0803BAA0 | C |
| F4 | 0x57 Turned on / uptime text `FUN_08042A28(*(u32*)0x200003A8)` | none (disabled) | | display only | C |

### 7.4 Sub-page 1, System (0x2000C787 == 1) - title 0x05 "System"
Enter: page 0: F1, F2, F4 enabled, F3 only in generator mode; page 1: F1, F2, F4 enabled, F3 disabled. (C)

Page 0:
| Key | Label | Action | RAM | Direct / SCPI | Ev. |
|---|---|---|---|---|---|
| F1 | 0x2B Language / language name (string 0x3F of the current table, 0x40 for language 0; "English" here) | +1 with wrap, skipping languages whose factory flag 0x20001F18+n is 0 | 0x20001C68 u8 | `:PRACTISE:LANGE` setter 0x080416BC (number 0..7, same skip rule); query 0x0803BE30 | C |
| F2 | 0x4F Shutdown Time / 0x50 10 min, 0x51 30 min, 0x52 60 min, 0x53 Unlimited | cycle 0..3, 0x2000039C := 0x0804840C[n] | 0x20001DC4 u8 | write + `FUN_080404D4()`. SCPI `:SHUTdown:TIMe` 0x0804180C (`10`/`30`/`60`/`UNLIMITED`); query 0x0803BED0 | C |
| F3 | generator mode only: 0x56 Buzzer / ON or OFF. Scope mode: blank, disabled | generator mode: turning ON beeps 50 ms (FPGA 0xAB) and sets 1; OFF sets 0. Scope mode: handler does nothing | 0x20001DC3 u8 | SCPI `:FUNCtion:BUZZer` 0x0804148C works in every mode (also sets 0x2000E831); query 0x0803B8A8 | C |
| F4 | "1/2" | page := 1 | | | C |

Page 1:
| Key | Label | Action | Ev. |
|---|---|---|---|
| F1 | 0x2C About (one line) | `FUN_080276A4()` (builds Model / SN / Ver / Checksum lines) + popup 0x11 | C |
| F2 | 0x6F Upgrade (one line) | 0x200019F0 := 1, `FUN_0804075C()` (rewrites the system block flash page with the upgrade flag), popup 0x1C. Next boot enters the bootloader upgrade mode (N). **Do not call casually** | C |
| F3 | blank | disabled | C |
| F4 | "2/2" | page := 0 | C |

Arrow keys in the System and Save menus act on the previous focus (1.7). The system block, factory reset and
auto-calibration keys write flash or calibration data; a rebuilt menu should keep the stock confirmation step.

---

## 8. RAM quick reference (scope settings block starts at 0x20001C60, 0x1EC bytes, saved by Save -> Configure)
| Address | Width | Content |
|---|---|---|
| 0x20001C60 | u8 | device mode (0 scope, 1 generator, 2 DMM) |
| 0x20001C68 | u8 | language |
| 0x20001C70 / 0x20001CA0 | 0x30 B | channel records: +0 on (u8), +4 position (i32), +8 coupling (i32), +0xC bandwidth (i32), +0x10 V-probe index (u8), +0x14 attenuation (f32, 1/factor or V/A), +0x18 tip V/div (f64), +0x20 V/div index (u8), +0x24 derived (i32), +0x28 A-probe index (s8), +0x29 unit (u8) |
| 0x20001CD0..CD3 | u8 | trigger source, coupling, slope, sweep |
| 0x20001CD4 | i32[2][2] | trigger level counts [source][coupling] |
| 0x20001CE8 | f64[2][2] | trigger level volts [source][coupling] |
| 0x20001D08 / D09 | u8 | acquire mode, depth |
| 0x20001D10 | i32 | horizontal position |
| 0x20001D20 | u8 | timebase index |
| 0x20001D30 / D34 / D38 | u8 / i32 / i32 | XY, refresh, counter |
| 0x20001D40..D4C | i32 | cursor rows A/B, columns A/B |
| 0x20001D50 / D51 | u8 | voltage-cursor channel, cursor type |
| 0x20001D54 | i32 | measurement panel |
| 0x20001D58 | i32[2][12] | measurement items per channel |
| 0x20001DBC | u8[4] | reference waveform shown |
| 0x20001DC0..DC5 | u8 | brightness, backlight time, menu time, buzzer, shutdown time, USB HID |
| 0x200001CA | u8 | selected channel (not in the block) |
| 0x2000024C / 0x20000250 / 0x20002540 | u8 | cursor mode, measure-item channel, cursor selection (not in the block) |
| 0x200002F4..F8, 0x20002910, 0x20002924 | u8 | Save menu selections (not in the block) |
