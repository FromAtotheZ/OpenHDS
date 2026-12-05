# Multimeter sensors, delivery 1: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The meter screen shows a thermocouple (K/J/T/E/N, cold junction, °C/°F/K) or a current clamp / shunt (mV/A)
as its own quantity everywhere (big reading, MIN/AVG/MAX, bar, trend, log), set in the METER list, kept in
`1:/METER.TXT`, and set / read over USB with `:DEC SEN …` / `:DEC? S`.

**Architecture:** A new `fw/sensor.c` holds the settings (RAM2), the thermocouple tables and conversions, the file text
and the command parser, all pure and host-tested. `fw/meter.c` applies the sensor to each sample and to the
reading on screen, so the statistics, trend and log simply carry the sensor's quantity (a new base `MM_T` for
temperature; the clamp's output is an ordinary `MM_A` reading). `fw/decode_ui.c` does the file I/O from the main loop
(sharing the theme file buffer), the `SEN` command and the `S` query. `fw/menu.c` learns one character, `\1`, that
is drawn as a degree ring, for the list and the meter screen alike.

**Tech Stack:** C (arm-none-eabi-gcc 15.2 for the patch, host gcc for `fw/test/test_ui.c`), Python 3 for the table
generator.

**Spec:** [analysis/meter_sensors_design.md](meter_sensors_design.md) and the approved mockups
(https://claude.ai/artifact/S4KkWcAAZJyZM1ceP4rPNP, "they look good", 2026-12-04).

## Global Constraints

- No change to what the multimeter chip measures or how its keys work; a sensor only interprets the reading.
- No setting lost at an update: the sensor settings live in `1:/METER.TXT`; a missing or damaged file = all off, defaults.
- No number typed digit by digit on the scope: exact values come from the app (`:DEC SEN …`).
- A USB command is at most 35 characters; only documented forms; anything malformed changes nothing.
- File access only from the main loop, one file action per pass, only while `FW_USB_HID == 1`, `log_close()` first.
- RAM1 is full (536/536): nothing new there. RAM2 has 160 bytes free; this delivery may use at most 40.
- Flash: about 8.9 KB free (6.1 KB in FLASH5, 2.1 KB in FLASH10); the thermocouple tables at most 800 bytes.
- No text in the plot area ("no text mid-plot"); the degree sign is a drawn ring, not a font glyph.
- Document every visible change in `publish/OpenHDS/docs/USING.md` (and README lines), plus the ledger.
- Main project is not git: "commit" = the ledger line in `analysis/ui_menu_ledger.md`; builds frozen to `fw/build/step30`.

## Review Focus

1. **Hold with a sensor on:** the big sensor value freezes with the raw text, statistics pause; test 40.6c.
2. **Raw overload or a value outside the table:** shown as OL, not counted, bar in the alert colour; test 40.5d.
3. **Function or sensor change while logging:** the open row is written in the old quantity, the head line again; test 40.11b.
4. **A hand-edited `METER.TXT`** (CRLF, upper case, blanks around `=`, unknown keys, one bad value): the good keys
   count, the bad one keeps its default; test 40.2b.
5. **Below 0 °C and in °F:** "-12.5" in the big digits, rounding of negative tenths, the bar fills by magnitude;
   test 40.1d and 40.6d.

---

### Task 1: Thermocouple tables and conversions

**Files:**
- Create: `tools/tc_tables.py`, `tools/data/its90_tc.json` (NIST ITS-90 E(T) coefficients for K, J, T, E, N, from
  https://srdata.nist.gov/its90/download/allcoeff.tab, with that source in the file), `fw/tc_tables.h` (generated),
  `fw/sensor.h`, `fw/sensor.c`
- Modify: `tools/build_patch.py` (sources: `sensor.c` before `keepset.c`), `fw/test/test_ui.c` (`#include "../sensor.c"`)
- Test: `fw/test/test_ui.c` section 40.1

**Interfaces:**
- Produces: `enum { TC_K, TC_J, TC_T, TC_E, TC_N, TC_TYPES }`, `enum { TU_C, TU_F, TU_K }`;
  `int sen_tc_temp(unsigned type, int32_t uv, int cj_c, int32_t *mc)` (hot-junction temperature in m°C from the
  measured µV and the cold junction in whole °C; 0 = outside the table);
  `int32_t sen_temp_out(int32_t mc, unsigned tunit)` (m° of the unit; K = °C + 273.15, °F = °C × 9/5 + 32, halves
  away from 0); `extern const uint16_t SEN_TC_TOP[TC_TYPES]` (the bar's top in °C: 1200, 1200, 400, 1000, 1200).

- [ ] **Step 1: Generator.** `tools/tc_tables.py` evaluates each type's NIST E(T) polynomial (K with its exponential
  term) and emits, per type: the table's lowest °C (−200 for all), a step below 0 °C and a step from 0 °C up, the
  count of each, E at the first point (int32 µV) and uint16 µV deltas to each next point. It picks per segment the
  largest step from {5, 10, 20, 25, 50} for which linear interpolation of the rounded µV values is within 0.2 °C of
  the reference at every 0.1 °C, and fails otherwise. Tops: K 1370, J 1200, T 400, E 1000, N 1300 °C. It prints the
  table bytes and refuses more than 800 in total.
- [ ] **Step 2: Write the failing tests (40.1)**
  - a) For each type, NIST table points: `sen_tc_temp(type, E(T) − E(25), 25, &mc)` is within ±200 m°C of T, for
    K: (25, 1000), (100, 4096), (−100, −3554), (500, 20644), (1000, 41276); J: (25, 1277), (100, 5269),
    (−100, −4633), (500, 27393), (1000, 57953); T: (25, 992), (100, 4279), (−100, −3379), (400, 20872);
    E: (25, 1495), (100, 6319), (−100, −5237), (500, 36961), (1000, 76373); N: (25, 650), (100, 2774),
    (−100, −2407), (500, 16748), (1000, 36256) [°C, µV]. Before writing them, check each pair against the
    generator's reference; where one differs, the NIST table wins and the test uses its value.
  - b) Cold junction: K, raw 4136 µV, cj 25 → 125300 ± 200 m°C; cj 0 → the raw table temperature (101.1 °C ± 0.2).
  - c) Outside: K 60000 µV, K −7000 µV, T 25000 µV → 0.
  - d) `sen_temp_out`: 100000 m°C → F 212000, K 373150; −12345 → F 9779 (−12.345 °C = 9.779 °F), K 260805.
  - e) Monotonic: K from −5000 to 54000 µV in steps of 7 µV, the temperature never falls.
- [ ] **Step 3: Run** `python fw/test/run_tests.py` → expected: test_ui fails to build (no `sensor.c`).
- [ ] **Step 4: Implement** `fw/sensor.h`, `fw/sensor.c` (table walk: accumulate deltas to the segment, then one
  interpolation), generate `fw/tc_tables.h`.
- [ ] **Step 5: Run** the tests → 40.1 passes; test_decoder still "4 FAILURES" (baseline).

### Task 2: Settings, file text, commands

**Files:** Modify `fw/sensor.h`, `fw/sensor.c`; test 40.2–40.3.

**Interfaces:**
- Produces: `enum { SEN_OFF, SEN_TC, SEN_CLAMP, SEN_KINDS }`;
  `struct sen_set { uint8_t kind, tc, cj, tunit; uint32_t uva; }` (uva = clamp factor in µV per A,
  100 .. 10 000 000, default 10 000 = 10 mV/A; cj 0..50, default 25; tc default K; tunit default C);
  RAM2 `struct sen_set sen; uint8_t sen_gen, sen_dirty, sen_loaded, sen_file; uint32_t sen_dirty_ms;`
  (`sen_dirty`: 0 none, 1 = a key change (write 3 s after `sen_dirty_ms`), 2 = a command (write next pass);
  `sen_file`: 0 none, 1 ok, 2 read with a bad value);
  `void sen_defaults(struct sen_set *s)`; `void sen_changed(int how)` (gen + 1, dirty = how, ms = now);
  `unsigned sen_text(const struct sen_set *s, char *out, unsigned size)` (the file, returns its length);
  `int sen_parse(const char *t, unsigned n, struct sen_set *s)` (starts from defaults; returns 1 if every known key
  it found was valid); `int sen_command(const char *w)` (w = the text after `SEN`; 1 = applied, then
  `sen_changed(2)` done); `char *sen_words(char *p)` (`kind=tc type=K cj=25 tunit=C mva=10.000`);
  `char *sen_factor_text(char *p, uint32_t uva)` (`10`, `0.1`, `66.7`, `1000`: mV/A, no trailing zeros).

- [ ] **Step 1: Failing tests**
  - 40.2a The file of the defaults is exactly
    `# OpenHDS meter settings\r\nsensor=off\r\ntc=K\r\ncj=25\r\nunit=C\r\nmva=10.000\r\n`; text → parse → the same struct
    for every kind, type, unit, cj 0 / 50, uva 100 / 66700 / 10 000 000.
  - 40.2b A hand edit `SENSOR = TC\nTC=j\r\ncj=99\nfoo=1\nunit=f` → kind TC, type J, cj 25 (99 refused), unit F, and
    the return 0 (a bad value); an empty text → defaults, return 1.
  - 40.3a Each form applies and bumps `sen_gen`, `sen_dirty == 2`: `OFF`, `TC`, `CLAMP`, `TYPE N`, `CJ 0`, `CJ 50`,
    `UNIT K`, `MVA 0.1`, `MVA 66.7`, `MVA 10000`, lower case too.
  - 40.3b Near misses change nothing (gen, struct, dirty unchanged): `CJ 51`, `CJ -1`, `CJ`, `TYPE X`, `TYPE KK`,
    `UNIT R`, `MVA 0.09`, `MVA 10000.001`, `MVA 1.2345`, `MVA`, `MVA 1e3`, `TC 1`, `CLAMPS`, `T`, ``, `OFFX`.
- [ ] **Step 2: Run** → fails (missing functions). **Step 3: Implement.** **Step 4: Run** → 40.2–40.3 pass.

### Task 3: The degree ring in text

**Files:** Modify `fw/menu.c`, `fw/menu.h`; test 40.4.

**Interfaces:**
- Produces: `unsigned text_w(const char *s, int font)` and `int text_draw(uint8_t *fb, int x, int y, const char *s,
  int font, int colour)` (returns the x behind it): `\1` in s is a ring (fonts 0, 1: 4×4 at y+2, advance 6; font 3:
  5×5 at y+3, advance 7; font 4: 8×8 at y+4, two pixels thick, advance 11); the rest goes to `fw_draw_text` in parts.
  `menu_draw`'s value text uses them.
- [ ] **Step 1: Failing test 40.4:** a list value `"25 \1C"` draws "25 " and "C" with a ring's pixels between them,
  right-aligned so that "C" ends at the same x as a value "25 C" would; `text_w("\1C", 4) == 11 + width("C")`.
- [ ] **Step 2–4:** run (fail), implement, run (pass; every older list test unchanged).

### Task 4: The sensor's quantity in the meter

**Files:** Modify `fw/meter.c`; test 40.5–40.6 (and the old 28.19 removed with `mm_tc_k`).

**Interfaces:**
- Consumes: Task 1–2.
- Produces (static in meter.c): `MM_T` (base 4; scale m° of `sen.tunit`); `MM_BASES`; `MM_E`, `MM_OUT_DIV`
  {1000, 1000, 1, 1, 1}, `MM_OUT_DEC` {6, 6, 3, 4, 3}, `MM_TR_DIV` {1000, 1000, 100, 100, 10} replacing the trend's
  `tdiv` and the sample's `/ 1000` or `/ 100`; `int mm_fits(unsigned f)` (TC: DC mV, f == 2 and VSEL != 1; clamp: f 1 or
  2, V or mV); `enum { SQ_RAW, SQ_OK, SQ_OL, SQ_FUNC }`; `int mm_sensor(const struct mm_rd *raw, int kind, unsigned f,
  struct mm_rd *out)`; `unsigned mm_qbase(void)`; `mm_sub()` adds `(sen_gen & 15) << 4`.
- Rules: TC → `MM_T`, 1 decimal, pfx 0. Clamp → `MM_A` from nV × 10⁶ / uva: A from 1 A up, else mA; 4 significant
  digits, at most 3 decimals; |I| ≥ 100 000 A = OL. A raw OL or a TC outside its table = `SQ_OL`.
- [ ] **Step 1: Failing tests**
  - 40.5a TC K, cj 25, DC mV readings "4.136" mV → statistics in `MM_T`, AVG prints "125.3"; `:DEC? M` su=C, n counts.
  - 40.5b Clamp 10 mV/A: AC mV "124.7" → "12.47" (A); "0.5" mV → "50.00" (mA); 66.7 mV/A, "100.0" mV → "1.499" A;
    DC V "1.234" with 100 mV/A → "12.34" A.
  - 40.5c A sensor change (`sen_changed`) restarts n, MIN/MAX and the trend; the same change twice too.
  - 40.5d Raw "OL" and TC 60 mV → not counted, the bar in the alert colour, the big reading "OL".
  - 40.6a Wrong function (TC on, meter in Ω): statistics in Ω as without a sensor (`SQ_FUNC`).
  - 40.6c Hold: the big reading stays "125.3" while raw frames change; n does not grow.
- [ ] **Step 2–4:** run (fail), implement, run. Also update 38.7's trend label helper for `MM_T` and drop 28.19.

### Task 5: The screen (header tag, raw lines, unit, bar)

**Files:** Modify `fw/meter.c`; test 40.6b, 40.6d, 40.7.

**Interfaces:** `int mm_reading(uint8_t *fb, const char *text, unsigned colour)` (returns the left x of its digits);
`static void mm_bar(uint8_t *fb, unsigned num, int64_t fs, const char *top, int ohm, int kind, int64_t v)`;
`char *mm_unit_text(…)` writes `\1C`, `\1F` or `K` for `MM_T`; all of meter.c's `mm_text` goes through `text_draw`.

- Layout (from the mockups): header tag after the range, a one-pixel outline and font 0 text, "TC K" / "CLAMP",
  `MM_C_WARN`, `MM_C_DIM` when the function does not fit; drawn only if it ends left of HOLD / the recording.
  Raw lines at `MM_RD_X0`, y `MM_RD_Y + 8` and `+ 23`, font 0, `MM_C_SOFT`: the meter's text ("4.136 mV") and
  "CJ 25 \1C" / "10 mV/A"; if they do not fit left of the digits (4 px gap), in the side slot (`MM_UNIT_X`,
  `MM_SIDE_Y + 12 / + 24`) if they fit there, else not at all. Wrong function: "Thermocouple:" / "set DC mV" or
  "Clamp:" / "set V or mV" in `MM_C_WARN`, same places. Unit beside the digits: `\1C` etc. in font 4; clamp keeps
  DC / AC. Bar: TC 0 .. `SEN_TC_TOP` in the unit (°F, K: rounded down to 100), top label "1200\1C"; clamp 0 .. the
  range's full scale / factor rounded up to 1, 2 or 5 × 10ᵏ A (mA below 1 A), label "20A".
- [ ] **Step 1: Failing tests**
  - 40.6b TC K screen (mockup 1): digits "125.3"; "4.136 mV" at (`MM_RD_X0`, `MM_RD_Y + 8`); "CJ 25 " and "C" with a
    ring; header tag "TC K"; unit ring + "C" at `MM_UNIT_X`; bar top "1200" + ring + "C"; trend labels with ring + "C";
    `layout_faults == 0`.
  - 40.6d −12.5 °C in °F: digits "9.5"; at −40.0 °C: "-40.0" in both C and F.
  - 40.7 Clamp screen (mockup 4): digits "12.47", unit "A", "AC" below, "124.7 mV" and "10 mV/A", tag "CLAMP", bar
    top "20A"; wrong-function screen (mockup 6): "Thermocouple:" / "set DC mV", tag drawn in `MM_C_DIM`.
- [ ] **Step 2–4:** run (fail), implement, run.
- [ ] **Step 5: Docs:** USING.md "Sensors" section: what the screen shows, which function each needs, the wrong-
  function note, hold, REL (the sensor converts the shown, relative reading).

### Task 6: The METER list rows

**Files:** Modify `fw/meter.c`, `tools/stack_check.py` (if it lists `MM_MENU` by name); test 40.8, update 28.x row
tests (`MR_TC`, "1/11").

**Interfaces:** three `const menu_def_t` sharing `mm_row_label / mm_row_value / mm_row_change`: `MM_MENU` (no
sensor, 11 rows), `MM_MENU_TC` (14), `MM_MENU_CL` (12); `static const menu_def_t *mm_menu(void)`;
`static unsigned mm_row_id(unsigned row)`; ids `MR_SENSOR, MR_TC_TYPE, MR_TC_CJ, MR_TC_UNIT, MR_CL_FACTOR`
(`MR_TC` goes). `void meter_sensor_migrate(void)`: options bit 0x10 set → cleared, and the sensor becomes TC, K,
25 °C, °C with `sen_changed(2)`.

- Order: Reset statistics, Sensor, [Type, Cold junction, Unit | Factor] (labels indented with two blanks), Log to
  file, Log interval, Trend span, Meter screen, Range, Auto range, Relative, Hold, Log on / off.
- Values / changes: Sensor "Off" / "Thermocouple" / "Clamp / shunt", wraps both ways; Type K→J→T→E→N wraps; Cold
  junction "25 \1C", ±1 within 0..50 (no wrap); Unit "\1C" → "\1F" → "K" wraps; Factor `sen_factor_text` + " mV/A",
  right = the next of 0.1, 1, 10, 100, 1000 above the current factor, left = the next below, the ends stay. Every
  change: `sen_changed(1)`.
- [ ] **Step 1: Failing tests 40.8:** the rows for each kind (labels and values as above, title "2/14" with
  Sensor selected); every change and its limits; the selection stays on Sensor when the kind changes; migration
  (byte with 0x10 << 2 and no file → TC K, bit cleared, `sen_dirty == 2`). Tests find rows by label (a test helper
  `row_of(label)`), not by id.
- [ ] **Step 2–4:** run (fail), implement, run; update the older row tests on purpose and ledger each.
- [ ] **Step 5: Docs:** USING.md METER table: Sensor and its rows replace "Thermocouple K".

### Task 7: File, command and query wiring

**Files:** Modify `fw/decode_ui.c` (`theme_text` → `file_text`, shared; `theme_tick` returns 1 when it did a file
action; new `sen_file_tick`; `case 's'`: `SEN` before STOP; query `S`); `fw/meter.c` `char *meter_sensor_words(char
*p)`; test 40.9–40.10.

- File tick (only when `theme_tick` did nothing, `FW_USB_HID == 1`, else `sen_loaded = 0`): a dirty write first (2 at
  once, 1 when 3 s have passed) → `sen_text`, `log_close()`, write `1:/METER.TXT`, `sen_dirty = 0`, `sen_loaded = 1`;
  else if not loaded: `log_close()`, read; a file → `sen_parse`, a changed struct → `sen = new`, `sen_gen++`,
  `sen_file` 1 or 2; no file → defaults, `sen_file = 0`, and on the first load of this start `meter_sensor_migrate()`.
- `:DEC? S` → `# sensor kind=tc type=K cj=25 tunit=C mva=10.000 fits=1 val=125.3 vunit=C file=ok\n# end\n`
  (`val=-` without a reading, `OL`; `file=` none / ok / bad / pending).
- [ ] **Step 1: Failing tests:** 40.9a no file → defaults, nothing written; 40.9b a key change written after 3 s,
  not before, `log_close` first, one action per pass; 40.9c a command written on the next pass; 40.9d drive mode:
  nothing read or written, read again after, a pending change written before the read; 40.9e a file read at start
  sets the sensor and restarts the statistics; 40.10a `:DEC SEN TC` sets it, `:DEC STOP` still stops, `:DEC SENX`
  changes nothing; 40.10b the `S` line for off, TC and clamp; safe mode answers its own line.
- [ ] **Step 2–4:** run (fail), implement, run.
- [ ] **Step 5: Docs:** USING.md: `METER.TXT` (keys, values, editing it on the PC, read at start and after MSC) and
  the commands; `desktop/README.md` command list; `analysis/device/scpi.md` (our commands).

### Task 8: The log with a sensor

**Files:** Modify `fw/meter.c` (`MM.l_raw` int64, `MM.hdr` uint8 → `MM_MAGIC` bumped); test 40.11.

- With a sensor that fits: head `# DMM log, one row per 10 s, thermocouple K, cold junction 25 C` (or `, clamp
  10 mV/A`), columns `t_s,function,n,min,max,avg,unit,flags,raw,raw_unit`, rows with the interval's last raw
  reading in V (`raw_unit` V); min / max / avg / unit in the sensor's quantity (`C`, `F`, `K`, `A`). The head line is
  written again when `sen_gen` or the fit changes. Without a sensor: exactly as now.
- [ ] **Step 1: Failing tests:** 40.11a the TC head, columns and a row; 40.11b a sensor change while logging writes the
  open row in the old quantity, then the new head; 40.11c no sensor: the file is byte for byte as before.
- [ ] **Step 2–4:** run (fail), implement, run.
- [ ] **Step 5: Docs:** USING.md log paragraph.

### Task 9: Build, checks, docs, device

- [ ] **Step 1:** Full suite (`python fw/test/run_tests.py`: all passed, test_decoder 4 FAILURES); mutation check
  (scratchpad runner; each of: TC table off by one segment, cj sign, unit rounding, dirty delay, `SEN` before STOP,
  fits rule, row limits) must be caught.
- [ ] **Step 2:** Build (`tools/build_patch.py` with `ARM_GCC_BIN`), `tools/check_package.py`, `tools/stack_check.py`
  (worst ≤ 520); RAM2 used ≤ 2896; freeze `fw/build/step30`.
- [ ] **Step 3:** Desktop suite (`SCOPEAPP_FORBID_REAL=1`) still green (the firmware-source checks).
- [ ] **Step 4:** Emulator screenshots of the list rows (scratchpad only).
- [ ] **Step 5:** Docs pass: USING.md complete, README feature line, ledger entries, design status line.
- [ ] **Step 6:** Install only when the user says so; then on the device: `:DEC? S`, `:DEC SEN TC`, DC mV with the
  inputs shorted reads about the room / cold-junction temperature, screenshot, `:DEC SEN OFF`, settings restored.
