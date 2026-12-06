# HDS2202S firmware V2.5.1 — reverse-engineering notes

App image `extracted/mcu_app.bin`, GD32F30x (Cortex-M4F), Keil/armcc, linked at `0x0800C800`.
Bootloader (not in the .upp) occupies `0x08000000–0x0800C7FF`. Code ends ~`0x08047600`;
`0x08048000–0x0807C7BC` is data (fonts, bitmaps, strings).

Regenerate everything: `tools\run_ghidra.bat` → `ghidra/` project, `analysis/mcu_app_decomp.c`,
`analysis/functions.tsv`. Query with `python tools/fn.py show|grep|callers ...`.
Names below are from pass 3; add confirmed ones to `known_symbols.tsv` so they survive re-runs.

## Hardware (from board photos, unit SN 12345678, running V2.3.0)
| Part | Role |
|---|---|
| GD32F303VET6 (U1, LQFP100, 12 MHz xtal) | main MCU — **512 KB flash, 64 KB RAM** |
| Anlogic EG4X20BG256 (10 MHz osc) | FPGA; JTAG header CO6 (3V/TDI/TDO/TCK/TMS/GND) |
| GD25Q16E (U5, 2 MB SPI NOR) next to FPGA | FPGA configuration flash (bitstream) |
| GD25Q64E (U2, 8 MB SPI NOR) next to MCU | the `1:/` FAT drive exposed over USB ("Nand Flash") |
| Linsi LS08D1500 (U51) | 8-bit 1.5 GSa/s ADC — the "_LS" in `HDS2202S_LS` |
| IDT 8V97051 | RF synthesizer — ADC sample clock |
| TI DAC904E (U53) | 14-bit 165 MSPS DAC — signal generator |
| U56 (48-pin, marking lasered off) + K24C08 + LM385-1.2 + SGM3157 + 5× UMW 1018 | multimeter section; U56 talks to the MCU over **USART1** (RX IRQ only enabled in mode 2) |
| header **CO4** (8 pads next to U2, labelled on the other side) | MCU JTAG/SWD: 1 3V3 (square), 2 TRST, 3 TDI, 4 TMS=**SWDIO**, 5 TCK=**SWCLK**, 6 TDO, 7 NRST, 8 **GND** (confirmed) |

Firmware kicks the independent watchdog every main-loop pass (`FUN_080394CC`: FWDGT_CTL = 0xAAAA),
so halting the CPU without the debug freeze bit would reboot the scope. `tools/mcu_backup.py` never halts.

## USB (PC-connection mode)
- `5345:1234`, bulk OUT 0x01 / IN 0x81 (64 B). Needs WinUSB (installed with Zadig 2.9 on this PC;
  OWON's own PC software expects libusb instead). USB-drive mode is a separate identity `28E9:0285`.
- Commands: raw ASCII, no terminator, ≥10 ms apart. `*IDN?` → `OWON,HDS2202S,12345678,V2.3.0`.
- `:DATa:WAVe:SCReen:HEAD?` → u32 length + JSON (timebase, sample rate, depth, per-channel
  scale/probe/offset/coupling, trigger; `"MODEL":"HDS2202S_LS"`).
- `:DATa:WAVe:SCReen:CH1?` / `CH2?` → u32 length + 600 signed 8-bit samples. First ~8–10 samples
  read as 0 (pad). Flat CH1 trace at 1 ms/div, 100 mV/div ×10: values 113–117.
- `tools/scope_usb.py info|query|send|capture` (run with `%USERPROFILE%\re-tools\pyenv\Scripts\python.exe`).
- Screen data at 20 µs/div and 200 ms/div is **300 columns × (max, min)** pairs (even ≥ odd in every
  pair) — a min/max envelope, not 600 consecutive samples. Check other timebases before relying on it.
- User's DMX/RDM bus uses a **3.3 V transceiver**: A is 0 V low, 3.3 V high, ≈1.6 V idle (bus
  released). Idle sits mid-swing, so threshold near 0.8 V: below = 0, idle or high = 1 (mark).
  At 1 V/div (×10) the idle line read ≈38–40 counts, i.e. roughly 24–25 counts per volt.
- One 2.0 ms/div capture read ≈0 instead of ≈38 — unexplained (line state vs. timebase quirk), re-check.
- Counts: 25 per division, zero at channel OFFSET (in counts). Column = 12 × timebase / 300
  (0.8 µs at 20 µs/div) — confirmed: every DMX run was an exact multiple of 5.00 columns.
- `:HORIzontal:OFFSet 10` = 10 divisions of post-trigger delay (header HOFFSET 250 = 10 × 25).
- `tools/uart_decode.py` (column midpoint vs 1.0 V; max/min carry ~0.7 V ringing spikes, midpoints
  don't) decodes the user's DMX: 250 kbit/s 8N2, back-to-back slots 44 µs apart, BREAK > 200 µs.
  Window at 20 µs/div is 240 µs ≈ 5 bytes.
- **Whole-packet decode (`uart_decode.py packet`), verified by RDM checksums:**
  1. Trigger: rising edge ~2.8 V, Single (idle 1.6 V can't reach it, so it fires on the MAB).
  2. Acquire at 200 µs/div → 4K @ 1.25 MSa/s = 3.3 ms, still 5 samples per DMX bit. The trigger sits
     mid-memory, so set `:HORIzontal:OFFSet 4` before arming to push the window later.
  3. Arm with `:RUNNing RUN`; `:RUNNing?` → `RUN`/`STOP` (STOP = triggered).
  4. While stopped, `:HORIzontal:SCALe 20us` zooms into stored memory: views are then **300 plain
     samples** (header DATALEN 300, not max/min pairs) and `:HORIzontal:OFFSet` pans it, clamped to
     the stored data; one HOFFSET unit = one 0.8 µs sample.
  5. Rebuild one sample stream from all views (overlaps match exactly) and decode once — decoding
     views separately misreads bytes cut by a view's left edge.
- `:ACQuire:DEPMem 8K` is only accepted while running, and it raises the sample rate rather than
  lengthening the window, so 4K at a slow timebase is better for long packets.
- User's bus: RDM GET, PID 0xAFFF (manufacturer-specific), PD `12 02 08 24`, from controller
  7FF2:00000045 to device 7FF1:00000101; transaction number increments per request.
- Header channel `SCALE` is before the probe factor ("100mV" with 10X = 1 V/div at the tip).
- Setting syntax: `:HORIzontal:SCALe 20us`, but values < 10 need a decimal (`2.0ms`, not `2ms`);
  `:CH1:SCALe 1V`, `:CH1:COUPling DC`, `:TRIGger:SINGle:EDGe FALL`, `:TRIGger:SINGle:EDGe:LEVel 0.8V`,
  `:TRIGger:SINGle:SWEep NORMal|AUTO`.

## Budget for added code
- RAM: 0x2000FDE8–0x2000FFFF = **536 bytes** unused above the initial stack pointer.
- Flash: 0x0807C7BC–0x0807CFFF = **2,116 bytes** free. 0x0807D000–0x0807FFFF is runtime data
  (FUN_08040190/0804075c use 0x0807D000, FUN_0801c0c8/08040730 use 0x0807D800–0x0807FFFF).
- Debug printf `FUN_08021F7C` is an empty stub in this build (logging compiled out).

## Memory map
| Range | What |
|---|---|
| `0x20000000–0x20000834` | initialized data (Keil-compressed; `tools/keil_rwdata.py`) |
| `0x20000834–0x2000FDE8` | .bss + stack — **62.5 KB of RAM used in total** |
| `0x20001C60` (0x868 B) | settings struct, saved as `1:/system/table.bin`; byte 0 = device mode (0/1/2) |
| `0x20002BD2` (38400 B) | **UI framebuffer**, 320×240, 4 bpp, row-major, high nibble = even x |
| `0x2000C1D2` (604 B) | scratch buffer 1 — holds 600 raw samples during on-demand readouts |
| `0x60000000 + reg*0x20000` | FPGA register bus (EXMC bank 0, 16-bit) |
| `0x0807D000…` | flash beyond the image — runtime data (calibration/settings) |

## Functions
| Address | Meaning |
|---|---|
| `0x0803D498` | `main` — init, then superloop of ~15 task calls |
| `0x0801858C` | display task: per-mode render, then flush |
| `0x0802EB2C` | `get_buffer(n)`: 0 = framebuffer, 1 = 0x2000C1D2, 2 = 0x2000C42E |
| `0x0803CC5C` | flush framebuffer to FPGA (FPGA reg 2 = 1, 0x4B00 halfwords → `0x60020000`) |
| `0x08033774` | `set_pixel(y, x, color4, fb)` |
| `0x0802E2EC` | `draw_glyph(x, y, bytes_per_row, w, h, bits, fg, bg_mode, fb)` — 1 bpp blitter |
| `0x0802E3B4` | big-digit number renderer (DMM/AWG readouts), fonts at `0x080488E8` |
| `0x08024A94` | `sprintf` |
| `0x08021F7C` | debug printf (`"%s(%d): ..."`, `__FILE__`, `__LINE__`) |
| `0x08028474` | SCPI command-tree builder (`node, "NAME", ?, handler`) — **not** the UI menu |
| `0x0801D7B8` | builds the SCPI tree |
| `0x080155EA` / `0x0801560E` / `0x080155F6` | FPGA reg read s16 / u16 / u32 |
| `0x0801561A` | FPGA reg write 16 |
| `0x08023B18` | wait until FPGA reg == 1 (≤1000 polls) |
| `0x080400B0` | `read_samples(ch, n≤600, dst)`: reg 0x3A=1, wait 0x3B, read FIFO, reg 0x4D=1 |
| `0x0801A4B4` | `scpi_SCReen` (`:DATA:WAVE:SCREEN`): `read_samples(0, points, buf1+4)` then USB send |
| `0x0802FAA4` | histogram of 600 samples → top/base levels (autoset/cal); samples are **signed 8-bit** |
| `0x080407A8` | save reference waveform to `1:/system/%s.bin` |
| `0x08039D7C`, `0x08040CBC` | Acquisition.c: timebase/decimation setup, 300-point window maths |
| `0x0804312C` | USART init (main calls it with USART1 unless mode == 2) |

## FPGA sample-memory readout (basis for an on-device decoder)
The FPGA has a general read-window engine. Registers (32-bit = pair `n`, `n+1`, via `FUN_08015626`):
| Reg | Meaning | Screen setup (`FUN_080421DC`) | Deep export (`FUN_080424BC(start,len)`) |
|---|---|---|---|
| `0x1C` | start sample | `DAT_20000140` (trigger-relative) | start |
| `0x1E` | step | `FUN_08039BA8()` (decimation) | 1 |
| `0x20` | count | screen points for timebase | len |
| `0x22` | phase / fine offset | `FUN_08039D7C()` (zip/interp ratio) | 0 |
| `0x25` (16-bit) | mode, then apply | `FUN_08039C4C()` (likely max/min envelope) | 1 (plain samples) |
Depth table `0x08047B48` = {4000, 8000}, index `DAT_20001D09`. Channel FIFO register table
`0x08047EFF` = {0x4B, 0x4C, 0x4D} (index = channel; 0-based likely → CH1 0x4B, CH2 0x4C — unverified).

Full-memory read, as the CSV export does it (`FUN_080242C4` → `FUN_08023CD4`):
```c
fpga_write(0x39, 1); fpga_wait(0x4E);      // enter readout mode
FUN_080424BC(0, depth);                    // window: start 0, step 1, len depth
fpga_write(0x3A, 1); fpga_wait(0x3B);      // request, wait ready
loop 600 at a time: FUN_0803FE94(ch, idx, n) -> buffer 1 (0x2000C1D2)   // ignores idx: FIFO streams
fpga_write(0x39, 0); fpga_write(0x4D, 1);  // leave readout mode, release
```
`FUN_0803FE94` does 2 dummy FIFO reads per 600-chunk — unverified whether that drops samples.
Check by exporting CSV on the scope and comparing it with a `uart_decode.py packet` stream.
No SCPI command exposes deep memory (`:DATa:WAVe` has only `SCReen`).
An on-device decoder doesn't need `FUN_0803FE94` or the 600-sample buffer: after the window setup it
can read the channel FIFO one sample at a time (`FUN_080155EA(reg)`) into a streaming decoder.

## Remote control
- `:PRACTISE:KEYSET <n>` (n < 19) = remote button press: `FUN_0803F5F8` stores n in `DAT_20000500`;
  the key task `FUN_080203BC` uses it instead of the physical key scan, then dispatches to the mode's
  key handler (scope `FUN_0803E4C4`, mode 1 `FUN_0802A5D8`, mode 2 `FUN_08035B7C`). Codes 1–4 look
  like the soft keys; the rest are unmapped. The Save menu handler is `FUN_0801C99C`.
- USB-drive mode replaces the SCPI device, so it can't be reached and left again remotely.

## Menu system (scope mode)
- Current menu `DAT_2000C76C` (0–10); sub-page per menu `DAT_2000C76D[menu]` (0–2).
  `menu_open(n)` = `FUN_080412D0`.
- Two tables, `[sub-page][menu]`, 11 words per sub-page row (names in known_symbols.tsv):
  - `0x08048968` soft-key handlers, called `handler(key 0..3)` by `menu_softkey_dispatch` (`FUN_0802E9E4`)
  - `0x080489EC` "enter" functions, called by `menu_enter_dispatch` (`FUN_0802E808`); they set
    soft-key enable flags (12-byte records; key 1–4 enabled = `DAT_200027A6/B2/BE/CA`,
    menu visible = `DAT_2000279A`)
- **Menu 6 is empty in both tables (all 3 sub-pages) and no key opens it** — a free slot.
  Its table words are `0x08048980` (handler) and `0x08048A04` (enter), currently 0.
- Scope key codes (`scope_key_handler` `FUN_0803E4C4`, likely meanings): 1–4 soft keys, 5 mode,
  6→menu 1, 7→menu 3, 8 back, 9→menu 5/8, 0x0A→menu 4 (Save/Ref), 0x0B–0x0E arrows,
  0x0F→menu 2, 0x10 probably Auto, 0x11→menu 0, 0x12 Run/Stop. Menus 6, 7, 9, 10 not on a key.
- Third table, label drawers, `0x0804805C` (11 per row, same `[row][menu]` layout; Save = menu 4
  `FUN_0801CBC0`). Menu 6 is empty here too (`0x08048074`). Rows from `0x080480E0` look like a
  different table.
- Label drawer pattern: `FUN_0801BB10(slot, str, id, row, ...)` draws a title at row 0x1F and the
  current value at 0x21/0x22/0x23. Strings: `strings[lang * 188 + id]`, base `0x08048A70`,
  lang = `DAT_20001C68`. **id 0xBC = use the raw string pointer argument instead** (custom labels
  without touching the language tables). Same in `FUN_08015310`. Text renderer is `FUN_08034C78`.
- `FUN_0801B044` is the popup-message renderer (switch on `DAT_2000051F`), not the soft-key bar.

So a complete new menu = fill menu 6 in the three tables (label drawer `0x08048074`, enter
`0x08048A04`, key handler `0x08048980`) with new code, plus one hook that calls `menu_open(6)`.

## Freeing flash: English only (user only needs English)
- 8 languages, `strings[lang * 188 + id]`, tables at `0x08048A70 + lang * 752`:
  0 Simplified Chinese, 1 **English** (pure ASCII), 2 Russian, 3–6 Latin-script European,
  7 Japanese. Strings of all languages are interleaved in one pool (`0x08076E10`–`0x0807C3CC`).
- Text renderer (`FUN_080340C4`): bytes < 0xC1 → ASCII font `DAT_2000049C[size]`; 2-byte UTF-8 →
  code list `*DAT_20000528` (113 chars), glyphs `0x08063FA8` (size 3: `0x08062762`); 3-byte UTF-8
  (CJK + ẞ/€ at indices 0–1, which use the 2-byte glyphs) → lists `*DAT_20000530` (420, small)
  / `*DAT_20000534` (276, size 3).
- **Large CJK font `0x0804A496`–`0x0804D7A2` (13,068 B): only reference is the glyph base literal
  at `0x080344CC`, used only for 3-byte chars at size 3. Free once no CJK text can be drawn.**
- Small CJK font `0x0804E402`–`0x08050B22` (~10 KB) shares its base with font #2 (12 px, first char 0,
  stride 25 vs CJK stride 24). No call passes size 2 (sizes used: 0, 1, 3, 4, 5, 7), so likely free
  too — confirm on the device.
- Guarantee no CJK text: point the Chinese (0) and Japanese (7) string tables at the English
  strings (or all 7 non-English tables, which also frees the 2-byte glyph tables).
- Code placed in these regions runs from flash above 256 KB (GD32F303 wait-state region), like the
  existing code at 0x08040000–0x08047600 already does.

## RAM
| Address | Size | Use |
|---|---|---|
| `0x20002BD2` | 38,400 | framebuffer |
| `0x2000C7DC` | 4,144 | FatFs `FATFS` for `1:` (`f_mount`, 4 KB sector window) — keep |
| `0x2000D80C` | 4,132 | FatFs `FIL`, the only file object (+4 KB buffer); idle between f_open/f_close |
| `0x2000E8D4` | 4,096 | SPI-flash sector buffer (`FUN_0803F640`) during drive writes |
| `0x20000D78` + `0x20001550` | ~3,000 | SCPI command tree |
| `0x2000C1D2` / `0x2000C42E` | 604 / 650 | scratch buffers 1 / 2 |
| `0x2000F9E8`–`0x2000FDE8` | ~1,024 | stack (Keil default 0x400 — small, keep patch frames shallow) |
| `0x2000FDE8`–`0x20010000` | 536 | unused by the firmware → patch state (484 B) |
Nothing large is removable; the patch borrows the `FIL` buffer as 4 KB scratch inside a key
handler and zeroes it afterwards (FatFs then sees an invalid/closed object).

## Patch (fw/, tools/build_patch.py) — built and checked offline, NOT yet run on hardware
- Code in the 18×18 CJK font area (0x0804A498, ~2.4 KB of 13 KB); state in the 536 free bytes.
- All 7 non-English string tables point at English.
- Save menu page 1: key 4 = "Decode" (wrapped enter/label/key table entries) → opens menu 6.
- Menu 6 "Decode": Run / CH1-CH2 / Show-Hide / Next. Run requires STOP (Single); reads the stored
  memory once (CSV-export register sequence) into the borrowed `FIL` buffer, auto-threshold,
  auto-baud, decodes 8N2, checks RDM checksum.
- Display task `bl flush` (0x08018638) → `overlay_flush`: draws status + up to 36 bytes, then flushes.
- Guesses to tune on the device: overlay position (x 8, y 132), font 0, colour 1.

## FPGA bitstream (tools/fpga_bits.py, Project Tang in ~/re-tools/prjtang)
- Not encrypted, not compressed. Parses end to end with every CRC16 matching:
  preamble @0x20; DEVICEID 0x00014C35 (EG4X20BG256); CFG_1 0x69010500; CFG_2 0xD4B04BB0;
  1259 frames × 488 bytes; BRAM frame 1152 bytes; usercode 0x00750000; CA 0x03F00000; C4 0x38.
- 14 small groups (F1 reset-CRC, F3 158-byte one-hot frame mask, EC 1–2 frames), then EC with
  all 1259 frames, PROGRAM_DONE, 90 block-RAM init blocks (all zero) and 2 PLL blocks.
- 666,836 of 4,915,136 configuration bits set (13.6%). Images: analysis/fpga_cram.png (every bit),
  analysis/fpga_cram_density.png (bits per byte; 4 dark bands ≈ BRAM/clock columns).
- Bit-level meaning needs Project Tang's database: decode TD's encrypted chipdb with
  prjtang/tools/unlogic.py, then run the fuzzers (needs Anlogic Tang Dynasty installed).
  User declined a TD licence, so the FPGA is studied from the outside (register interface) instead.

## FPGA register interface (analysis/fpga_registers.txt: all 110 registers and their users)
- 0x1C–0x25 read window (start/step/count/phase/mode), 0x10 start acquisition, 0x11 refresh,
  0x39/0x3A/0x3B/0x4D/0x4E readout handshake, 0x4B/0x4C channel FIFOs, 0x2D run/stop
  (`FUN_08040598`), 0x3C status (polled by the acquisition state machine), 0x02 framebuffer push.
- 0x80/0x85/0x88 48-bit writes (incl. AG_driver.c) — likely signal-generator frequency words.
- 0xA0–0xA5 screenshot path (`FUN_080410A0`, reads 0xA3/0xA4) — likely framebuffer readback.
- **0xC0–0xCD: UI palette, RGB565** (`FUN_0802FD38`, called from main): 3A0C navy, 10A3 near-black,
  FF20 yellow (CH1), 6E3E light blue, 07E0 green, CE9B light grey, F8E0 red, 4A69 grey,
  2187 dark slate, 7431 grey-blue, FBE4 orange, 17DE cyan (CH2), B9F7 magenta, 9CD3 grey.
  analysis/fpga_palette.png. Mapping of 4-bit colour index → register unknown: if direct,
  index 1 is near-black and the patch's overlay colour (1) would be invisible — check on device.

## Open questions
- Exact chip (RAM 64 KB vs 96 KB decides how much RAM a decoder may use) — read the chip marking.
- UI menu system and key handling — not located yet.
- Does the FPGA draw the live traces? (MCU only seems to read samples on demand.)
- SWD pads / readout state for a full-flash backup before flashing anything.

## Screen capture without the vendor software (2026-10-30)

- **SWD framebuffer read** (read-only, core keeps running): J-Link Commander `connect`,
  `mem8 20002BD2, 9600` (0.7 s at 4 MHz) -> `tools/fb_dump.py log out.png` renders the 320x240
  4bpp UI framebuffer in false colours and counts pixels per index.
- `set_pixel(y, x, colour, fb)` stores the colour argument directly as the nibble, so a text
  colour argument *is* the framebuffer index. `draw_glyph` bg_mode: 0 = transparent,
  0xD = fill index 13, anything else = fill index 8.
- Index use seen on the DMM screen (cross-checked with the user's photo): 1 = menu text (white),
  2 = background (black), 3 = panel fill, 4 = button fill, 5 = big readout digits (yellow),
  7 = "Auto" (magenta), 8 = grey highlight boxes. 0, 6, 9-15 unused there. The FPGA palette
  regs 0xC0-0xCD do not map linearly onto these indices.
- **FPGA screen readback** (Save -> image, `FUN_080410a0`, filenames `1:/image%d.bmp`,
  `1:/HDS2XX.bmp`): write 0xA5=1, then 40 chunks of 1920 pixels (6 lines): 0xA1 = pixel
  offset (step 0x780), 0xA0=1, wait 0xA4 != 0, 1920 reads of 0xA3 (RGB565 of the composed
  screen, 0x2A4A substituted by 0x3ACF); 0xA5=0 afterwards, then wave redraw. Not driven over
  SWD: it would interleave with the firmware's own EXMC traffic.
- Bootloader initial SP is 0x2000FA68, so the patch RAM at 0x2000FDE8+ survives warm resets
  untouched; `overlay_flush` still bounds-checks it before drawing.

## Restarting / upgrading without the scope switching off (2026-10-30)

- Power latch = **PA1** (GPIOA output, high = stay on); power key = **PA0** (input). Any *system*
  reset (SYSRESETREQ, watchdog) returns the GPIOs to inputs, PA1 drops and the scope switches off.
- Upgrade trigger = word **0x0807D008 == 1** (16-byte block at 0x0807D000, loaded by the bootloader
  into 0x2000F58C). The bootloader clears it, sets PA1 and installs `1:/Scope.upp`. The app sets it
  from System (sub-page 1) page 2/2, soft key 2 "Upgrade" (`menu5_sub1_key`, `DAT_200019F0`).
  Holding key 9 (System) ~3.5 s does the same plus USB -> MSC (`FUN_08037594`).
- USB mode toggle (HID = SCPI 5345:1234 / MSC = drive 28E9:0285): top System page 2/2 soft key 1
  (`menu5_sub0_key`), `DAT_20001DC5` (1 = HID); re-init pulses the D+ pull-up so no replug needed.
- Remote menu walk used on 2026-10-30 from DMM mode, System menu open (`:PRACTISE:KEYSET n`,
  codes 1-4 = soft keys, 8 = back, 9 = System): 4 (page 2/2), 2 (Upgrade), 8 (back), 4, 1 (USB).
- **Core-only reset keeps power**: `tools/jlink/core_reset.jlink` (freeze FWDGT in DBG_CTL0, J-Link
  reset type 1 = VECTRESET, go). Peripherals keep their state, so PA1 stays high; DMA is unused
  (AHBEN DMA bits 0). The bootloader re-arms its own watchdog (PSC /256, RLD 3000 = ~19 s).
  Tested: scope stayed on and came back in scope mode.
- With DBG_CTL0 = 0x300 (cleared at power-on) halting is safe too, so the app can also be flashed
  directly over SWD and started with the core reset, skipping the .upp route.
- Patched build installed 2026-10-30 via Scope.upp; read back over SWD: app CRC 0xd8a2778c, matches.

## FPGA readable registers, checked live (2026-10-30, `tools/fpga_live.py`)

SWD reads of the EXMC addresses while the scope runs, next to a USB screen capture
(flat traces: CH1 zero 50, CH2 zero -50). Per-channel registers come from flash tables
0x08047F13-0x08047F87 (`[ch1, ch2]`), which the constant-only scan in fpga_registers.txt missed.

| reg (CH1 / CH2) | content | evidence |
|---|---|---|
| 0x62 / 0x65 | max of the screen record (signed counts) | = USB max (51 / -49) |
| 0x63 / 0x66 | min of the screen record | = USB min |
| 0x68-69 / 0x6A-6B | 32-bit sum of the 600 screen points (mean = /600, `FUN_08039A24`) | ~= USB sum |
| 0xF4-F5 / 0xF6-F7 | 32-bit sum of squares about the zero line; RMS = sqrt(/300 or /600) (`FUN_0803AF64`) | order of magnitude matches; FPGA zero ~0.5 count off header OFFSET |
| 0xDA, 0xDB / 0xDC, 0xDD | max / min again (separate window, used by `FUN_0803982C` / `FUN_08042EB0`) | 51/45, -49/-54 |
| 0xB2 / 0xB3 | DC level (~mean) | 48 / -51 |
| 0xE8 / 0xF1 | 8-bit level in both bytes (0x30/0x31, 0xCD) - mid level for the timing units; firmware then writes thresholds 0xD6-D9, 0xF2/0xF3 (`FUN_080465C8`) | |
| 0x41-42 / 0x43-44 | frequency counter A (periods counted) | CH1 flat: 1 |
| 0x45-46 / 0x47-48 | frequency counter B (reference-clock ticks; 0x04000000 = gate timed out) | |
| 0xD4, 0xDE / 0xD5, 0xDF | alternative frequency count pair (used when `DAT_20002039 == 'U'`) | 0 |
| 0xE0-E7 / 0xE9-F0 | four (sum, edge count 1..40) pairs -> averaged times (widths / rise / fall, `FUN_08013340`) | 0 without edges |
| 0x3E | acquisition stopped (= `fw_is_stopped`) | 0 while running |
| 0x3F | samples acquired so far (roll / slow timebase) | |
| 0x3B, 0x4E, 0x4A, 0x49, 0xA4 | handshake / ready flags | 1,0,0,1,1 |
| 0x3C | trigger / signal-valid flag (freq code treats != 1 as "no signal") | 0 (Auto, no signal) |

Not read live on purpose: 0x4B-0x4D (sample FIFOs) and 0xA3 (screen readback data) - reads pop data.
Open: frequency counter reference clock and the four timing pairs need a real periodic signal.

## FPGA write-side map from the live tracer (2026-10-30)

Build with `fw/trace.c` (the four FPGA write helpers -> `b.w trace_*`, identical bus writes plus a
shadow table `u16 val[256], u8 cnt[256]` at FW_FILE_SCRATCH + 64 while `trace_magic` (0x2000FFCC)
= 0x7ACE0001). Flashed directly with `tools/jlink_flash_app.py` (watchdog frozen, core-only reset;
3 ranges / 10 KB rewritten in 0.6 s, scope stayed on). Driven by `tools/fpga_trace.py start|try|stop`;
raw output in captures/fpga_trace_settings.txt. **Stop tracing before saving files on the scope**
(the shadow shares the file buffer).

Every-frame writes (~26/s): 0x02 (flush 1/0), 0x7F, 0xAA, 0xAD (=310), 0xAE (meaning open),
0xD6/0xD7 + 0xD8/0xD9 = CH1/CH2 hysteresis thresholds for the frequency/timing units
(FPGA mid level 0xE8/0xF1 +-4), 0xF2/0xF3 = the mid levels written back.
0xFE/0xFF ~4x/s: front-end relay/attenuator word (bits follow V/div and coupling of both channels).

| setting (SCPI) | registers |
|---|---|
| timebase `:HORizontal:SCALe` | 0x12/0x13 sample-clock divider of 125 MHz (20 us/div -> 10, 1 ms/div -> 500); also rewritten: 0x03=3, 0x10=1, 0x14=1, 0x15/0x17=2016, 0x1A=4000 (depth), readout window 0x1C=500 start / 0x1E=10 samples per min-max pair / 0x20=600 values, 0x22=-70, 0x25=1 apply, 0x27=3, 0x60=299, 0x6C/0x6D=0x400 |
| CH1/CH2 zero line (offset) | 0x37 / 0x38 = zero in counts (+50 / -50; 25 after `:CH1:OFFSet 1`) - the RMS unit's reference |
| CH1/CH2 position DAC | 0x50 / 0x51 (0x3746 at 1 V/div, ~434 per division) |
| V/div gain select | 0x58 (CH1 1 V 0x36, 2 V 0x26, 200 mV 0x0E; CH2 2 V -> 0x34) + relay word 0xFE/0xFF |
| `:CH1:COUPling AC` | 0x29 = 4 (+ relay word) |
| `:CH1:BANDwidth ON` | 0x2E bit0 = 0 (active-low, per channel) |
| trigger level / hysteresis | CH1 0x33 (upper) / 0x34 (lower), CH2 0x35 / 0x36; 1.2 V at 1 V/div, zero 50 -> 80 / 68 |
| trigger control | 0x31: bit0 falling edge, bit12 Normal sweep, bit14 source CH2 |
| `:TRIGger:COUPling AC` | 0x2F = 1 (thresholds re-centred on 0) |
| `:ACQuire:MODe PEAK` | 0x2B = 1 |
| generator frequency | 0x80-0x82: 48-bit DDS increment at 125 MHz (2 kHz -> 0x00010C6F7A0B) |
| generator waveform | table upload: 0x83 = 1 (reset address) then 8192 x 14-bit samples to 0x84 (`FUN_08015678`, arb shapes from flash 0x0806EB34 stride 4 in `FUN_0800F15C`); 0x85/0x88 = 0xF41A, 0x8B, 0x90 also set |
| first writes seen (meaning open) | 0xB4/0xB5 = 127, 0xB6/0xB7 = -127 (clip limits?), 0x54, 0x56, 0x5B, 0x86, 0x87, 0x89, 0x8A, 0xB8 |

So one 125 MHz clock drives the sample clock divider, the frequency counter (8 ns ticks) and the DDS.
SCPI tree with setter/query handlers: registration calls `FUN_08028474(parent, name, set, query)` in the
decompile; argument lists via `FUN_0801FE10(arg, table)` (coupling DC/AC/GND 0x080475A8, trigger
CH1/CH2, RISe/FALL, DC/AC, AUTo/NORMal/SINGle at 0x08047568.., acquire SAMPle/PEAK 0x08047D7C, depth
4K/8K 0x08047D88, generator SINe/SQUare/RAMP/PULSe/AMPalt/ATTalt/STairD/STairUD/STairUp/BESSelJ/
BESSelY/SINC from RAM 0x200007C8). `:MEAS?` is not in the tree (that was the crash); the real one is
`:MEASurement:CH1:<MAX|MIN|PKPK|VAMP|AVERage|PERiod|FREQuency|RTime|FTime|PWIDth|NWIDth|RMS>?`.

## On-scope decoder: first device test (2026-10-30)

Run entirely remotely with `tools/device_decode_test.py` (capture, keys 10 Save / 4 Decode / 1 Run,
S read-back and screen over SWD). Result on a real RDM DISC_UNIQUE_BRANCH request:
status OK, 5.000 samples/bit, threshold 4, 39 events, overlay "spb 5.00 thr 4 39 ev RDM OK" + hex rows.
Bugs found and fixed on the way (both now in fw/test/data):
- `cluster()` used -1 as "none" although level centres can be negative (CH1 zero line moved down)
  -> NO_CLUSTER sentinel (packet_5_below_zero.bin).
- auto-baud took noise runs (1-3 samples on the noisy idle bus) as the bit length -> 2.5 instead of
  5.0; now a candidate needs >= 1/16 of all runs, glitch runs of 1 are ignored, search 0.75-1.5 m
  (packet_6_noisy_idle.bin: a 139-byte GET response from fixture 7FF1:00000101, cut off by the
  3.2 ms window, decodes cleanly).
- overlay moved to y 118, 14 px pitch (text ~12 px; the old third row hit the channel bar at ~y 188).

Scope behaviour learned:
- `:RUNNing RUN` does not re-arm a finished single shot; re-arm = `:TRIGger:SWEep AUTo`, RUN,
  `:TRIGger:SWEep SINGle`, RUN. FPGA 0x31 bit13 = Single sweep.
- The idle bus here carries fast noise (~1.0-1.9 V around 1.48 V idle, spikes past 2.6 V and
  below 0.84 V at full ADC rate, not removed by the 20 MHz limit). Edge triggers fire on it; at
  2.76 V rising roughly 1 in 12-80 single shots holds a packet. Levels on A seen: controller
  drives ~0.68 / 2.5-2.8 V, a fixture ~0.52 / 2.3-2.4 V, released bus ~1.48 V.
- A soft key press only wakes the menu once it has timed out (`DAT_2000279A` = 0); the next press acts.
- Settings changed over SCPI are not saved immediately; a core reset brings back the last saved set.
- Trigger level is clamped to the top of the screen (zero line + 4 div).
- Ideas: re-read FPGA memory once per pass (threshold, baud, decode) instead of buffering -> no
  file-buffer borrowing and full 8K depth (6.4 ms, long RDM responses); an on-scope
  "arm until a packet" loop for noisy buses.

## FPGA map, static pass 2 (2026-10-30)

**The firmware's own register list**: flash 0x08047EC8-0x08047F91 is a byte table of FPGA register
addresses in driver order (per-channel pairs indexed `[ch]`); entries the constant scan missed:
0x0A, 0x0B, 0x19, 0x64/0x67, 0x77-0x7E, 0x8F, 0xAC, 0xB0/0xB1, 0xF8. Order (groups):
(the table's bytes are not reproduced here: read them from your own image at that address).

Menus (label drawers 0x0804805C, strings: analysis/strings_en.txt = English table, lang 1):
menu 0 Trigger (key 0x11), 1 Channel (6), 2 Measure/Cursor/Wave Calc (0xF), 3 Acquire (7: Acqu Mode,
Length, XY Mode; page 2 Refresh Low/High, Hor center, Counter), 4 Save (10), 5 System (9: Display =
Brightness / Backlight time / Menu Time), 7 DMM, 9 generator.

Write registers identified from the code (W = write, R = read):
| reg | meaning | from |
|---|---|---|
| W 0x03 | acquisition/trigger re-arm control: 3 = re-arm (Normal triggered / restart), 1 = slow-timebase wait | FUN_080217B0, FUN_080421DC |
| W 0x14 | ADC interpolation factor at the fastest timebases (1/2/4/8, depends on channel count) | FUN_08015F48 |
| W 0x24 | trigger-position correction from per-timebase calibration tables (DAT_20000164) | FUN_080421DC |
| W 0x26 | roll mode (slow timebase, not XY) | FUN_08040A3C |
| W 0x27 | channel enable mask: bit0 CH1 on, bit1 CH2 on | FUN_0802F54C |
| W 0x2A | per-channel range bit (bit ch) from the V/div table; 0x58 = 3-bit gain per channel | FUN_08012960 |
| W 0x2C | XY mode | FUN_080247B4 (menu 3 key 3) |
| W 0x30 | force trigger (1, or 2 when source CH2) - Trigger menu "Force"; also used by auto-calibration | FUN_08015C94 |
| W 0x59/0x5A | per-channel gain trim (<=0x3FF, 0x400 = GND) - other hardware variant only; the LS board sends it to the ADC over 0xFE | FUN_08023344 |
| W 0x60/0x61 | first / last screen column drawn (0..299; roll mode moves 0x60) | FUN_080421DC |
| W 0x6C/0x6D | per-channel vertical rescale of a stored trace, Q10 (0x400 = 1.0; ratio of V/div at capture to now) | FUN_080232BC |
| W 0x6E/0x6F | per-channel current position; 0x70/0x71 = -position at capture | FUN_080232BC |
| W 0x72/0x73/0x74 | reference-waveform upload: 0x72 = slot 0-3, 0x73 = 1 write window, 0x74 = 300 (max,min) byte pairs | FUN_08042B8C |
| W 0x75 | reference waveforms shown: bit n = R(n+1) displayed and loaded | FUN_08033B60 |
| W 0x77/79/7B/7D, 0x78/7A/7C/7E | per reference slot: two values from the R%d.bin header (position / scale) | FUN_0803FF98 |
| W 0x76 | Acquire page 2 "Refresh" Low/High (DAT_20001D34) | menu3_sub0_key |
| W 0x7F, 0xAE | set to 1 after a front-end change (FUN_08016048(0)), back to 0 after a 400-tick countdown; 0 during auto-offset calibration | FUN_08016048 |
| W 0x8B | generator mode: 0 table (sine/arb), 1 square, 2 ramp, 3 pulse | FUN_08013DF0 |
| W 0x8C/0x8D/0x8E | generator 48-bit word computed /3600 * 2^32 (phase/duty of pulse & ramp) | FUN_08021FA4 |
| W 0x54 | generator output range (from amplitude band table) | FUN_0801E70C |
| W 0x5B | generator amplitude DAC (with flatness correction vs frequency) | FUN_0801E70C |
| W 0x56 | generator offset DAC (calibrated zero when output off) | FUN_0801E70C |
| W 0x90 | generator output on (`:CHANnel ON`); W 0xB8 = 1 - on (output mute) | FUN_0802C3D8 |
| W 0xA6 | progress bar drawn by the FPGA: (percent << 1) | 1, 0 = hide (save/export/autoset) | FUN_08033B40 |
| W 0xAA | DMM board control bits: bit0 power/reset (pulsed around USART1 init), bit1 mode | FUN_08019744, FUN_08014FE8 |
| W 0xAB | buzzer (1 = on); key click 50 ms if Buzzer setting on; SCPI-settable | FUN_0802EAF4 |
| W 0xAD | LCD backlight PWM 0..1000: b*(b/10)+60 with b = Brightness*10 (310 = setting 5); 0 = off | FUN_080329F0 |
| W 0xB2-0xB7 | interleaved single-channel mode: 0xB2/0xB3 per-ADC-core offset trim, 0xB4-0xB7 per-core clip limits (+127/-127 default) | FUN_08023574 |
| W 0xD0 | ADC interleave timing trim, signed -64..64 (factory knob mode); 0xD1 = 1 applies | FUN_0803069C |
| W 0xF8 | written 1 once at start-up | FUN_0803F250 |
| W 0xF9 | clock/converter control bits (pulsed at clock init); Wave Calc control on other models (gated off here) | live |
| W 0xFA/0xFB | 32-bit word to the 8V97051 sample-clock synthesizer, R7..R0 (1.000 GHz config) | live |
| W 0xFC/0xFD | serial word to a converter chip: 0x70001E then 0x7200xx (factory knob, `:VIDEO`) | FUN_0804453C |
| W 0xFE/0xFF | serial command to the ADC: bit24 = channel (1 = CH1), bits 16-23 = ADC register, bits 0-15 = data. V/div writes ADC regs 2,5,8,0xB,0xE (gain) and 0x11 | FUN_0803D460/FUN_0803D3A8 |
Read registers: 0xB0/0xB1 per channel (FUN_08039628), 0xB2/0xB3 per channel (FUN_08039654) -
read and write meanings differ at the same address.
Two hardware variants are coded (`FUN_08016E00`, `DAT_20002037 == 'U'`); this unit takes the LS path.

## FPGA map complete (2026-10-30) -> analysis/fpga_map.md
Halted-bus read scan (unimplemented addresses read 0xFFFF; while running they echo framebuffer data),
two traced experiment batches (`tools/fpga_probe.py captures/probe_batch*.txt`), Force via menu walk
(`tools/menu_state.py` prints mode/menu/sub-page/page over SWD and can press keys). Extra SCPI found in
the tree: `:HORizontal:XY`, `:HORizontal:REFResh HIGH|LOW`, `:DISPlay:BRIGhtness 10..100`,
`:SHUTdown:TIMe 10|30|60|UNLIMITED` (auto power-off; 30 min here), `:FUNCtion:BUZZer`.
Mode key (KEYSET 5) cycles scope -> DMM -> generator -> scope. Selecting a generator waveform over
SCPI switches the generator output on.

## The UI layer holds about 8192 colour runs a frame (2026-12-06, steps 41-43)
The FPGA does not keep the pushed 4-bit picture as it is but as runs of one colour, row after row and on from one row
into the next, with room for about 8192 runs. A frame with more: the runs beyond are lost, and from that point A to the
screen's end the display shows the frame again from its pixel 0 (the top bar in the last rows, sideways by A's column;
A anywhere, not on a 4-pixel word). The FPGA read-back (`:SNAP?` with `:DECode X 601` in multimeter mode) shows the same.
Found with the letter keyboard over the meter screen (52 keys, each with a 1-pixel frame): in every read-back the
picture up to A had 8155 runs (RGB565 runs: indices with one colour count once), whatever A was; without the labels
7552 runs and right. Timing is not it: a frame sent twice, 2 or 20 ms before register 2 = 0, 20 ms after register 2 = 1
all gave the same A. Counts in the emulator (tools/emu_screen.py --scale 1 --no-grid --no-margin, runs of the PNG):
meter screen 4802, with its list 5943, the old letter keyboard 8163, the keyboard without key frames (step 43) 5875.
On the device step 43 (29300615) reads back right: 6306 runs (RGB565) with the keyboard open, the FPGA's picture
identical to the framebuffer in all three read-backs.
So: every screen of ours stays well below 8192 runs - few thin frames and lines, flat fills; a 1-pixel vertical line
costs two runs in each row it crosses. The stock scope screens are designed within it (the plot is transparent, one
long run a row). Ledger: analysis/ui_menu_ledger.md, steps 41-43.

## Full screenshots over SWD (2026-10-30)
`tools/screen_grab.py out.png` - halts the CPU (watchdog frozen), runs the FPGA screen readback
(0xA5/0xA1/0xA0/0xA4/0xA3, as Save -> Image does), resumes; ~2 s, nothing written to the drive.
Gives the real composed screen including traces (the 4bpp framebuffer dump only has the UI).
Needs >= 50 ms per chunk before reading (0xA4 ready); `--pre`/`--post` run J-Link commands while
halted (used to test register effects without the firmware rewriting them).
Results added to analysis/fpga_map.md: 0xAE = acquisition hold (confirmed), 0x7F no visible effect,
0xFC = LCD controller SPI.

## Decoder v2: direct 8K decode + packet hunt (2026-10-30)
- `run_decode` reads the FPGA FIFO three times (threshold, baud, decode) instead of buffering:
  full 4K/8K depth, no borrowed file buffer. Events packed (value byte + 2-bit type, 240 max,
  `dec_type()`), positions dropped. S = 480 bytes at 0x2000FDE8 (layout pinned by _Static_asserts).
- Decode menu "Run": scope stopped -> decode the capture; running -> **hunt**: `decode_task`
  (main loop, replaces `bl FUN_08016048` at 0x0803D52A) arms Single via the `:TRIGger:SWEep` setter
  `FUN_0801C800("SING")`, decodes each capture, re-arms until BREAK + 3 clean bytes. Key shows "Stop".
  On the user's bus: packet on the first try in 0.2-3.5 s (8K @ 500 us/div = 1 MSa/s, 4 samples/bit).
- Each pass stores a hash (h = h*31 + byte) in S.sum[3]; `tools/device_decode_test.py --bin` grabs a
  wide window over SWD (`tools/mem_grab.py`), finds the scope's exact samples by hash and decodes
  them on the host (`fw/test/dump_events.exe`): identical every time.
- FPGA readout base: a halted SWD readout lands ~975 samples later than the firmware's own readout
  (and skipping 0x11 moves it again): the window start is relative to an internal base that depends
  on FPGA state. Memory continues past the record end (stale data). The firmware's view ends where
  writing stopped (seen as fixture replies "cut off" exactly at sample ~7975).
- Build: `tools/build_patch.py` (tracer only with `--trace`). App crc32 0x79340fa7.

## Incident: interrupted SWD flash (2026-10-30)
A flash of an identical build (crc 0x79340fa7) failed with the log filtered away; the scope then only
stayed on while the power key was held (bootloader never latches PA1 on a cold boot; a crashing app
ends in a watchdog reset = power off). Recovered by flashing extracted/mcu_app.bin while the key was
held. Cause unknown: auto-off ruled out (KEYSET reloads the timer), battery ruled out (ADC 3420,
charging). `tools/jlink_flash_app.py` now logs every session to fw/build/flash_logs/, programs
0x08048000.. (patch code) before the call sites, arms the vector catch so a crashing app halts with
power latched, health-checks after 8 s and rolls back to the official app on a crash.
Corrections from analysis/device/scpi.md: `:TRIGger:SINGle:SWEep` does not exist (use
`:TRIGger:SWEep`); malformed SCPI (query of a set-only node, set of a query-only node, any branch
node) jumps to address 0 and powers the scope off; never send '#'.

## Live checks 2026-10-30 (after the device analysis)
- Header/`:CHx:SCALe` V/div is at the **probe tip** on V2.5.1 ("1.00 V" at 10X, 1 V/div tip).
- `:TRIGger:SWEep SINGle` on its own re-arms a finished single shot (the decoder's hunt relies on it).
- KEYSET arrows: only the first injected arrow acts (hold counter never released). Emulating the
  release over SWD (0x20000084 = 0, 0x20000494 = 100, 0x20000498 = 0) gives one step per press.
  Scope mode, CH1 selected: 11/12 = position up/down, 13/14 = V/div up/down.
- Live settings block saved over SWD: backups/settings_ram_20261030/ (+ table.bin-equivalent with
  checksum). Its calibration equals the flash copy at 0x0807D800 (only +0x118 default language differs).

## Decoder v3: packet views, placement, serial output (2026-10-30)
- `fw/packets.c` (pure C, host-tested by `fw/test/show_packets.c` on real captures and on synthetic
  `fw/test/data/synth_dmx.bin` / `synth_dub.bin`): splits events into packets (bytes between BREAKs),
  classifies RDM (SC 0xCC: command class, response type, src > dst UID, transaction, PID with ~50 E1.20
  names, port/msg count, sub-device, PD, checksum OK/BAD/cut), RDM discovery replies (no BREAK,
  FE..AA + doubled UID bytes, checksum), DMX (SC 0x00: slots 30 per page, decimal) and raw hex.
- Menu page 1: Run/Stop | CH1/CH2 | Next | More. Page 2: View Auto/Hex/RDM/DMX | Place Bottom/Top/Off |
  Serial Off/On | Back. Hex view = the old event grid with spb/threshold. Overlay drawn on a black
  panel (colour index 2 written straight into the 4 bpp framebuffer) at y 118 or y 20.
- Serial On: after each decode (Run on a stopped capture, or a successful hunt, or when switched on)
  a `# decode spb=… events=… packets=…` line and one line per packet go out on USART0 (PA9, 115200 8N1)
  via the firmware's putchar `FUN_08021F08`, e.g.
  `RDM GET <controller>><fixture> tn=.. pid=.. pd=.. cs=OK`.
  Not yet observed on a wire (pads not located).
- Build 2026-10-30: code 8392 bytes (4672 free), RAM 488/536, app crc32 0xfa8c6dd8, S magic 0xDEC0DE03.
  Flashed with the hardened jlink_flash_app.py; all menu steps checked with screen_grab (analysis/v_*.png).

## Decoder v4: filters, timing analysis, logger, BREAK de-glitch (2026-10-30)
- Decoder: new event EV_MAB (type 3) after each BREAK = mark-after-break in quarter bits (= us at
  250 kbit/s). BREAK end now needs the line high for max(2, spb/2) samples: 1-sample noise spikes
  inside a BREAK no longer split it (they had turned the fixture's replies into "BREAK 68-148 us,
  MAB 1 us, junk byte"; de-glitched they read BREAK 180 us / MAB 21 us + `CC 01 8B` = a 139-byte
  GET_RESPONSE, i.e. the fixture is in spec and the bus noise was the problem).
- Timing shown in RDM/DMX views and serial/log lines ("brk 180 mab 21", '!' outside the limits:
  DMX512-A receiver BREAK >= 88 / MAB >= 8 us; RDM request 176-352 / 12-88; RDM reply 88-352 / 8-88).
  User's controller: BREAK 180-204 us, MAB 20-21 us.
- Menu page 3: Stop on Any / RDM / Resp / NACK / Error / PID / UID / DMX / Disc, Learn (PID + the
  device UID of the shown packet; sets "PID xxxx"), Log Off/On.
- Logger: with Log On, Run hunts forever and appends every passing packet to `1:/DECODE.TXT` as
  `t=<s since power-on> <same line as serial>`. Keeps the FatFs FIL open (FatFs buffers a 4 KB
  sector), f_sync every 30 s, reopens if the firmware used the FIL meanwhile (fs/sclust/dir_sect
  check), refuses while USB is in drive mode (DAT_20001DC5 != 1). Verified: 22 lines in 40 s, read
  back over USB mass storage (captures/drive_20261030/DECODE.TXT).
- Remote USB drive round trip: System menu page 2/2 key 1 toggles HID/MSC; while in MSC mode keys
  can still be pressed via SWD (`w1 20000500, <code>`). Menus hide after the Menu Time; a press on a
  hidden menu only wakes it (soft-key enables 0x200027A6/B2/BE/CA are 0 while hidden).
  System menu traps: page 1 key 3 = Default setting, page 2 key 3 = Auto Calibration (confirm popups).
- Build: code 10648 bytes (region 1 has 2416 left), RAM 516/536, crc 0x36660f6a, S magic 0xDEC0DE04.
- Hunt speed: with traffic ~1 try per 2.5 s (trigger waits for a packet); on noise-only triggers ~9/s.
- 2026-10-30 ~14:00: the controller's traffic stopped (bus max 2.0 V over 5 s); hunts then only see noise.

## Bus noise and hidden trigger types

*(A section about measurements on a private DMX / RDM bus is left out of the published notes.)*

## Decoder v5: USB commands, second code region, restart fix (2026-10-30)
- SCPI tree is full (125 of 126 node records, parent index <= 123, FUN_08028474). New commands reuse
  dangerous setter-only root nodes: the builder's `movs r3,#0 ... mov r0,r3` pair is swapped to
  `movs r0,#0 ... mov r3,r2` (query = setter), the setter literal points at our handler (which checks
  the query flag 0x20000B14), and the inline name is overwritten:
  `:SECurity` -> `:DECode`, `:VIDEO` -> `:SNAP`, `:VOLFULL` -> `:MEMory`, `:SERial` -> no-op
  (so `:SECurity`, `:SERial`, `:VIDEO`, `:VOLFULL` can no longer lock/overwrite anything, and
  `:SERial?` no longer crashes).
  - `:DECode?` status line + packet lines; `:DECode RUN|HUNT|STOP|CH1|CH2|LOG ON|LOG OFF|FILTER <f>`
  - `:MEMory?` u32 n + n int8 samples (stopped, no hunt; USB only) - matched the scope's decode exactly
  - `:SNAP?` u32 153600 + RGB565 screen (FPGA readback from the SCPI context), 4.1 s
  - host: `tools/decode_remote.py status|hunt|run|stop|log|filter|mem|snap`; `Scope.query_text()`
- Second code region 0x0804E404-0x08050B60 (unused 12x12 CJK glyphs) holds packets.o (link.ld places
  it by object name; build_patch now compiles per file). Now 6316 + 5700 bytes, 6748 + 4376 free.
  RAM 528/536 - nearly full.
- S survives core resets: decode_task now detects a restart (FW_MS went backwards) and stops a hunt /
  forgets the FIL; decoding refuses < 2.5 samples/bit ("try a faster timebase").
- Fixture replies (GET_RESPONSE, ACK, PID AFFF, 0x71 = 113-byte message) arrive with the first two
  bytes corrupted (`CE C0` instead of `CC 01`, framing errors) in several captures - open: bus noise or
  the responder's driver turn-on (would make the controller reject every reply).

## Decoder v6: eight protocols (2026-10-30)
- `fw/proto.c` (+ `fw/test/gen_proto.py` synthetic signals, `fw/test/test_proto.c`): I2C (SCL CH1,
  SDA CH2; START/Sr/STOP, ACK/NACK), SPI mode 0 (CLK CH1, MOSI CH2, frames split by idle gaps), CAN
  (unstuffing, std/ext ID, RTR, DLC, CRC-15, ACK; status event), WS2812 (0.6 us pulse threshold,
  GRB -> RGB view, needs >= 5 MSa/s), NEC IR (leader, 32 bits LSB first, repeat code). decoder.c:
  UART parity (even/odd), 7 data bits, inverted line. LIN view (sync 0x55, ID parity, classic/enhanced
  checksum), UART text view (>= 80 % printable). All synthetic tests decode exactly (CAN CRC from an
  independent Python implementation).
- Sample rate for absolute timing: index `0x20001BE8` into the firmware's MSa/s table 0x08047B50
  (integer copy RATES[] in decode_ui.c).
- Two channels in one readout session: CH1/CH2 FIFOs (0x4B/0x4C) read alternately give exactly the
  same samples as separate reads (SWD test) -> I2C/SPI need no buffer (`read_pass2`).
- Menu page 4: Proto / Baud (Auto, 9600 .. 1M) / Fmt (8N1 8N2 8E1 8O1 7E1 7O1, + inv) / Back.
  SCPI: `:DECode PROTO <name>`, `BAUD <n|AUTO>`, `FORMAT <8N1..>[I]`.
- Device check: DMX hunt OK; same capture as UART 250000 8N2 OK (spb 4.00 from the rate);
  I2C with nothing on CH2 -> "no signal levels".
- Build: 7932 + 9148 bytes (5132 + 928 free), RAM 533/536.

## Fixture reply quality

*(A section about measurements on a private DMX / RDM bus is left out of the published notes.)*

## Batch D: analysis modes, generator test signal, DMM logger, Bode tool (2026-10-30)
- Flash region 3: font-3 2-byte UTF-8 glyphs 2..112 (0x080627D0-0x08063FA8, 6104 B). The glyph table
  (0x08062762, 113 x 55 B) and the next table (0x08063FA9) are reached only through 7 literals
  (build_patch.py GLYPH_LITERALS checks them). Outside the string pool, 2-byte UTF-8 occurs only as
  Omega (CE A9, glyph kept) and in Russian-only strings at 0x0807C3D8.. (referenced from the
  Russian table, which now points at English).
- FPU: the firmware uses VFP single precision (vmul.f32 ...), so `fw/analyze.c` is built with
  `-mfpu=fpv4-sp-d16 -mfloat-abi=softfp` (hardware floats, integer calling convention) and
  `-ffunction-sections`; link.ld puts its text formatter, generator and strings in FLASH, the rest in
  FLASH3.
- New firmware facts used:
  - channel records 0x20001C70 / 0x20001CA0 (0x30 each): +0 on, +4 zero line in codes (s16,
    FUN_08012A54 -> FPGA 0x37/0x38), +0x18 tip V/div (double), +0x20 V/div index.
  - screen window: first sample `0x20000140` (u64 low word), samples per column `0x20001BE0` (float),
    columns `0x2000015C`..`0x20000160` (FUN_08040CBC / FUN_080421DC: FPGA 0x1C start, 0x1E step,
    0x20 count 300 or 600, 0x25 mode).
  - reference traces: upload FUN_08042B8C (0x72 slot, 0x73 = 1, first word twice, 300 x (hi << 8 | lo),
    0x73 = 0), header 0x77+2s / 0x78+2s = first / last column (from 0x2000015C / 0x20000160), shown
    mask 0x75 = shown (u8 0x20001DBC[i]) AND loaded (u32 0x20002914[i]) via FUN_08033B60. A REF stores
    the screen-trace codes unchanged (Save REF = FUN_0803FEE0 readout + upload) [to confirm on screen].
  - generator: FUN_08013DF0 programs the current waveform; `DAT_2000F9CC` (u32) = sine table cached.
  - DMM: displayed value `0x20002ABE`, unit `0x200003C1` (UTF-8, leading space), function
    `0x20001944` (1 ACV 2 DCV 3 diode 4 C 5 R 6 ACA 7 DCA 8 cont), hold `0x200003C9`.
- Decode menu page 4 "Mode": DMX UART LIN I2C SPI CAN WS2812 IR + Meas Math FFT Mask; key 3 = "Opt"
  for the analysis modes. Run on a stopped capture = once; Run while running = every capture
  (statistics / average restart at Run).
  - Meas: 3 passes per channel (min/max + 64-bin histogram -> top/base refined by a second pass ->
    edges with 10/90 % hysteresis, interpolated 10/50/90 % crossings). Frequency from first..last
    rising edge, +W/-W, duty, rise/fall (10-90 %), overshoot/preshoot vs top/base, the other channel
    if it is on, delay to its nearest rising edge (-T/2..T/2) and phase; min..max over the run.
    Log On: one line per capture to DECODE.TXT.
  - Math: CH1-CH2 / CH1+CH2 (CH2 rescaled to CH1's V/div, drawn at CH1's zero) or the running average
    (1/n up to 16) of the decode channel, per screen column from the deep memory, as R4.
  - FFT: 1024-point real FFT (512-point complex Q15 + split), Hann or rectangular, power-averaged over
    the record's 1024-sample blocks (7 at 8K), 300 columns over 0..fs/2, 10 dB/div, top = 0 dB = sine
    of 4 div amplitude; peak frequency and level in the text.
  - Mask: Learn = column min/max of the capture +-1 column, +-2/4/8/16 codes; each capture is
    compared, the hunt stops at the first failure ("at div x"). Envelope kept in the FIL buffer with
    a checksum (a file save there invalidates it: "Learn again").
  - Work buffers (Math, FFT, Mask) = the FIL sector buffer 0x2000D830 while no file is open (FIL.fs
    == 0), else "File in use". State lives in the decoder's event arrays.
- Generator test signal `:DECode GEN DMX|RDM|OFF`: table at 4 samples per bit, DDS 2^48/(8192*125)
  = 1 sample per us -> 8.192 ms frames: BREAK 176 us, MAB 12 us, then DMX start code + 180 slots
  (slot k = k) or an RDM DISC_UNIQUE_BRANCH (broadcast, 7FF0:00000001). OFF re-programs the user's
  waveform. Table code 0 assumed = output high (to confirm with a loopback).
- DMM logger: Log On + DMM mode -> "t=12.345 DCV 1.2345 V" every second to 1:/DMM.TXT (Omega -> Ohm).
- `tools/bode.py`: generator -> circuit -> CH1 (in) / CH2 (out); per point timebase for ~8 periods,
  Single, both channels via :MEMory?, sine fit at the known frequency, V/div ranging, CSV + PNG.
- Host test `fw/test/test_analyze.c` (fake firmware): Meas, FFT (0 dB and -40 dB tones), Math,
  Mask and the generator tables decoded back by decoder.c/packets.c (DMX 180 slots; RDM DUB cs OK)
  all pass. Build: 11136 + 9188 + 5968 bytes (1928 + 888 + 136 free), RAM 533/536, worst stack path
  ~500 B (measure frame 168 B).

### Batch D on the device (2026-10-30 evening, crc 0xc2ea4d09)
- R4 calibration (ramp uploaded over SWD): **1 code = 1 pixel, code 0 = screen centre (y ~120),
  column 0 at x = 11** - the same scale as live samples (CH1 zero at -25 codes sits on its marker),
  so raw sample codes drawn into R4 land on the live trace. Header 0x7D/0x7E = 0/299 = full width.
- **Old bug found and fixed**: every memory readout (decode, :MEMory?, analysis) left the FPGA read
  window at (start 0, step 1, n), and a *stopped* screen is redrawn through that window - the trace
  then showed the record's first samples instead of the screen window (the packet "vanished" from
  the yellow trace). The firmware's own CSV export (FUN_080242C4) has the same flaw (it re-arms only
  when running). Fix: `readout_done()` calls FUN_080421DC(1) (the stopped-timebase re-apply) after
  every readout. Confirmed: after the fix the live trace and R4 (CH1-CH2 with CH2 idle) coincide.
- Meas: device output == host run of `fw/test/test_analyze meas` on the :MEMory? download of the same
  capture (identical text). Continuous run ~2 captures/s with min..max statistics. Rise/fall under
  one sample are shown as "<1 sample time". The user's RS485 A line has three levels (bias idle ~1.4 V,
  driven high ~2.5 V, driven low ~-0.6 V) + PWM spikes, so over/preshoot there are not meaningful.
- FFT: device == host (peak 68.36 kHz -27.3 dB on a DMX capture). Mask: learn, pass on the same
  capture, the hunt stops at the first differing capture ("at div 0.5", a PWM spike). Math Env
  (option 4) = min/max envelope over the run = software infinite persistence (verified on live
  traffic, 5 captures).
- DMM logger: "t=252.502 DCV 0.0000 V" lines every ~1.04 s (read from the FIL buffer over SWD while
  open), file closed cleanly on Log Off (936 B); status line "Log N readings -> DMM.TXT" under the
  DMM header. Log On resets the count.
- Menus: page 4 shows "Mode Meas | Baud - | Opt - | Back", "Mode FFT ... Opt Hann".
- Persistence in the FPGA: none found. With the CPU halted 2.5 s in Auto the trace does not pile up
  (trace pixel count unchanged), and no menu string mentions persistence. A bare framebuffer push
  (0x02 = 1 then 0 with no data) shifts the UI layer sideways until the next full push.
- Not yet tested (needs the generator output on CH2): `:DECode GEN DMX|RDM|OFF` output polarity and
  timing on a real channel, `tools/bode.py`.
- Restored afterwards: Mode DMX, Single sweep, 500 us/div, 8K, CH1 offset -1 div. Generator left as
  square 1 kHz 2 Vpp with the output OFF (it was 1 kHz, 0 Vpp before; waveform type unknown).

## OpenOSC (github.com/bve/OpenOSC) as an idea source (looked at 2026-11-30, v0.22.12, GPL-3.0)
**Newer, full comparison (2026-12-06, v0.23.18): analysis/openosc_2026-12-06/README.md** (area by area, their screens, a ranked list of what to take).
Clean-slate replacement firmware for the ZT703S / ZT706S (STM32H7B0, Cortex-M7, ~1.4 MB RAM, MCU ADCs
with DMA, LVGL UI, own Recovery bootloader). Not portable as code or architecture: the HDS2202S has a
GD32F303 (64 KB RAM) and a closed FPGA that does acquisition, triggering and trace drawing. Ideas that
fit our patch (own code, hunt loop + R4 + overlay):
- RS-485 / DMX512 decoded as CH1 - CH2 (per-channel V/div and zero, threshold 0 V, hysteresis = 10 %
  of the swing, polarity option) - `docs/DECODER_RS485_DMX512.md`, `src/decode/threshold.cpp`.
- Slicer with a hysteresis band and a minimum pulse length (glitch counted, not decoded); status
  flags for AC coupling ("AC: USE DC"), clipping at the ADC limits, sample rate too low; DMX
  BREAK-to-BREAK >= 1196 us.
- Qualified triggers done in software on the captured samples, re-arming after a rejected candidate:
  pulse width (< > inside outside), runt, rise/fall time - `docs/SCOPE_TRIGGERS.md`. Same principle
  as our hunt loop (ours re-arms 2-9 times/s).
- DMM: MIN/MAX/AVG, mAh/Ah counter in DC current, auto hold (stable window), session log in interval
  rows (count/min/max/avg) or event records (new record when the reading leaves a % band) -
  `docs/DMM_SESSION_LOGGING.md`; thermocouple types from the mV reading.
- Decoded bytes annotated on the waveform; trigger level to the signal midpoint; file transfer and
  arbitrary generator tables over SCPI; Bode corner / centre / margin analysis (`bode_analysis.cpp`,
  for tools/bode.py); FFT Blackman window and an "unresolved peak" rule.
Not reachable here: deeper memory, higher sample rate, density / fading persistence, hardware trigger
types and video, USBTMC / Rigol-compatible SCPI, firmware update over USB, the LVGL UI.

## Batch E (2026-11-30): built and host-tested, NOT installed (crc 0x13f0b6fe)
- State of the bench: the J-Link is no longer wired to the scope (it sits on another board), so
  updates go over USB: `fw/build/usb/Scope.upp` = **app-only package** (FPGA slot type 0; the
  bootloader only handles slots of type 1, checked in bootloader_decomp.c `upgrade_from_package`).
  Procedure: hold System 3.5 s (USB -> drive, upgrade flag) or System p2 "Upgrade"; copy the file to the
  drive root as `Scope.upp`; power-cycle. From this build on `:DECode UPDATE` does the first step.
  No rollback without SWD: the patch must stay inert at power-on (hooks return while S.magic is not
  the build's MAGIC; `fw/test/test_ui.c` checks it, also for the previous build's block).
- Flash region 4 = generator Bessel J / Y tables (0x08064EF4-0x0806EB34, 40 KB; user does not use the
  generator). Their four literals (0x0800F574, 0x08031B28, 0x0800F578, 0x08031B30) now point at the
  AmpALT table. analyze.o lives there; decoder.o in region 3. Free: 3140 + 888 + 4988 + 31852 B.
- RAM: DEC_MAX_EVENTS 232 (was 240), ANA_STATE_SIZE 288; 529 of 536 B. MAGIC 0xDEC0DE07.
- Source = CH1 / CH2 / **CH1-CH2** (`S.ch`, `fifo_read(ch = 2)`: both FIFOs, decoder.h `diff_sample`,
  CH2 scaled by the V/div ratio `ana_vratio_q8`). Every single-line consumer gets it (decoders, Meas,
  FFT, Mask, Math Avg/Env, :MEMory?). A pair is sliced at 0 V when its levels straddle 0.
- Slicer in front of the bit decoders (decoder.c `slice_feed`): hysteresis +-1/16 of the swing
  (`th_range`), minimum pulse a quarter bit (>= 2 samples). UART-type decodes retry with the other
  polarity when a pass with activity has no more good bytes than bad ones.
- Warnings (`S.warn`, a line on the far side of the screen, `warn=` in :DECode?): clipped at the ADC
  limits, channel not DC coupled (record +8: 0 DC, 1 AC, 2 GND), needed channel off.
- `:DECode DIFF`, `:MEMory DIFF`, `:DECode UPDATE`; report gained `src=`, `pol=`, `warn=`.
- Host test `fw/test/test_ui.c`: decode_ui.c + analyze.c against a fake firmware. Real captures
  (data/meas_ch1.bin, fft_ch1.bin) decode to the same packets as on the device; synthetic pair with
  +-22 codes common-mode: one wire 6 of 25 bytes, CH1-CH2 25 of 25; swapped pair recovered.
- Stack: analysis path ~512 B, decode path ~420 B (run_decode split from decode_capture).

## UI redesign (started 2026-11-30)
- The user's main wish: a full menu system like OpenOSC's (a key opens a full list menu) instead of
  soft-key pages. Mockups: https://claude.ai/artifact/4z1ouLCm496C7AcFEXMM1U (sources in the session
  scratchpad `ui_mockups/project/`).
- What is ours to draw: everything in the 4 bpp framebuffer (bars, markers, menus, text, the whole
  DMM screen). The FPGA draws only the 300 x 200 plot (x 11..310, y 20..219) with its grid and traces
  where the framebuffer is transparent (`analysis/fb_decode_run.png`: no grid in the framebuffer).
- Keys (mcu_peripherals.md 5.2): F1-F4, Mode, CH, Hori/Acquire, Back, System, Save, 4 arrows,
  Measure, Auto, Trigger, Run/Stop. No OK key: arrows select / change, Back closes.
- Plan for a table-driven menu: each row = label + the firmware's own setter / query (the SCPI
  handlers take and return strings), so no stock logic is re-implemented. Needs: arrow-key
  interception while the menu is open (key dispatcher 0x0803E4C4 / key_task 0x080203BC).

### Stock System menu (menu 5), to be kept in full by any new menu (user requirement, 2026-11-30)
From the label functions 0x080228B0 (sub 0) and 0x08022B8C (sub 1, not in the Ghidra output; string ids
read from its `bl 0x0801BB10` calls) and a USB screenshot of page 2/2:
- Top level 1/2: Display (sub-menu) | System (sub-menu) | Default setting | 1/2
- Top level 2/2: USB HID / MSC | Default (string 0x30) | Auto Calibration (scope mode; generator
  mode: Load + High Z) | 2/2. **"Default" is the factory reset** (static analysis 2026-12-01,
  `analysis/stock_menus.md` section System): after a confirm with F2 it formats drive 1:, deletes
  1:/system (the calibration table lives there) and loads defaults. Never press it.
- Full inventory of every stock menu, with the RAM variable and the apply function per setting:
  `analysis/stock_menus.md` (from code only, nothing checked on the screen). Sub-page slots (0,2),
  (3,1), (3,2), (4,2), (5,2) have no table entries: selecting one jumps to address 0.
- Display: Brightness | Backlight time (.., Unlimited) | Menu Time | "Turned on" + a time text
- System 1/2: Language | Shutdown Time (10 / 30 / 60 min, Unlimited) | Buzzer ON / OFF;
  2/2: About | Upgrade

### :SNAP? over USB is unreliable in DMM mode (2026-11-30, installed build crc 0xc2ea4d09)
Clean in scope mode (also with a menu open); scrambled in DMM mode (whole 1920-pixel blocks of one
value = blocks read before the FPGA had them). The SWD tool, which sleeps 50 ms per block, grabbed
the DMM screen fine in October, so in DMM mode the ready flag 0xA4 is not usable as the only wait.
Fix for the next build: a fixed delay per block. USB key presses: `:PRACTISE:KEYSET n` leaves a
status reply in the IN buffer - drain it before a framed query. An injected F4 on the System menu
did not turn the page (same quirk as before: some injected presses are swallowed).

### Step 1 build: list menu for Decode, safe mode, hands-off updates (2026-12-01, not yet on the device)
Design `analysis/ui_menu_design.md`, plan `analysis/ui_menu_plan.md`, decisions `analysis/ui_menu_ledger.md`.
- **List menu engine** `fw/menu.c` / `menu.h` (in FLASH3 next to decoder.o): a panel of rows, label
  left, value right; Side layout x 140..313 (default) or Full x 8..313, y 22..186, 8 rows of 18 px,
  title + "sel/rows". Knows nothing about the rows: a `menu_def_t` gives labels, values, changes.
- **Decode menu** is now a bar (Run/Stop | Next | Learn | Settings) plus the list (Mode, Source,
  Baud, Format, Stop on, View, Place, Log, Serial out, Menu style). State: `S.menu` (flags, sel,
  top) at S+517; Menu style is not saved over power-off yet.
- **Patch site 5b**: `key_task` 0x08020476 `bl scope_key_handler (0x0803E4C4)` -> `bl key_hook`.
  While the list is open (scope mode, menu 6 visible) key_hook takes up 11 / down 12 (row), 13 / 14
  (value +/-) and Back 8 (close); every other key and every other state goes to the stock handler.
  Which of 13 / 14 is the right arrow is not confirmed.
- **How the stock firmware delivers keys** (final review, read from the image): the scan
  FUN_0803A67C returns an arrow (11..14) on *every* main-loop pass while it is down and every other
  key once, on release; `0x2000050A` holds the key the scan sees down (an arrow's code stays there
  after its release). The stock arrow handlers pace a held arrow with FUN_0803A5CC(0) (first step at
  once, which also hides the menu; repeats after 0.6 s) on `0x20000084` (ms since the first step,
  counted by the tick while non-zero), `0x20000494` (last 100 ms slot) and `0x20000498` (first step
  taken); the scan resets them on release (FUN_0803A5CC(1)). `:PRACTISE:KEYSET` delivers one event
  and never a release, which is why remote arrows turn into a held key. key_hook does the same
  pacing itself on those variables (no menu hiding) and takes a KEYSET arrow (latch != key) as one
  step each. After every soft key the stock handler also calls the menu's *enter* routine
  (0x0803E5C2 -> FUN_0802E830(5) -> FUN_0802E808 -> table 0x080489EC), so an enter routine must
  not reset anything; the list is closed from decode_task when the Decode bar is not on screen.
- **Safe mode**: Back held down (scan latch 0x2000050A == 8) at any main-loop pass within 10 s of
  the start sets S.magic = 0x5AFE5AFE, in every mode and whatever the block held: all hooks and
  handlers act as stock until power-off; `:DECode?` answers `# safe mode: patch off until power-off
  build=N`; only `:DECode UPDATE`, `:DECode REBOOT` and `:SNAP?` still do something. Not confirmed
  on the device: that the first main-loop pass comes within 10 s, and that Back reads as key 8
  while the power key is still down. A Back press in the first 10 s of normal use also triggers it.
- **Hands-off update**: `:DECode UPDATE [s]` (default 45, 10..240) arms the update from the main
  loop (`FUN_08037594`: USB -> drive, flag, parameter block), then after s seconds jumps to the
  bootloader (`fw/reboot.c`: interrupts off, SysTick and all NVIC lines off and cleared, VTOR =
  0x08000000, MSP and PC from the bootloader's vectors). `:DECode REBOOT` is the jump alone. The
  state block is dropped before the jump (S.magic = 0), so a new build never reads an old block
  and a restart ends safe mode. The stock app never writes BASEPRI / CONTROL / PSP (no MSR in the
  image), so nothing else needs restoring. States: S.hunt 3 = update pending, 4 = waiting for the
  restart (deadline in S.log_sync, delay in S.tries); in safe mode S.magic 0x5AFE5AFF / 0x5AFE5B00.
  The jump is untested on the device: if it hangs, the watchdog switches the scope off within ~20 s.
  Host side: `tools/usb_update.py`.
- **Report**: `:DECode?` first line gained `up=<ms since start>` and `build=<seconds since
  2026-01-01, set by build_patch.py>`. `:DECode TEST` shows / hides 16 numbered colour squares
  (the palette indices are still unmapped apart from 1, 2, 3, 4, 5, 8).
- **:SNAP?** waits a fixed 50 ms per block before polling the ready flag (the DMM-mode fix above).
- **Checks**: `python tools/check_package.py` (image against stock, package fields, FPGA slot
  empty), `python tools/stack_check.py` (deepest chain 488 B of the 520 B limit: decode_task ->
  run_decode -> ana_run -> measure -> fifo_read; decode_report is kept out of scpi_decode's frame,
  which had made the SCPI path 568 B since batch D; it is 452 B now). Host tests: test_menu, test_ui, test_analyze
  all pass; test_decoder baseline unchanged.
- `:DECode UPDATE` and `:DECode REBOOT` need their first three letters (UPD, REB); every other
  word is still taken by its first letter. The jump kicks the watchdog first.
- Final review (fresh agent, 2026-12-01): nothing that can stop booting or remove an update route;
  fixed afterwards: the list could never open (enter after every soft key), held arrows repeated
  every pass, the safe-mode trigger needed a timed release in scope mode, one letter armed an
  update, panel fill was pixel by pixel. Deferred: see `analysis/ui_menu_ledger.md`.
- Sizes: RAM 529 of 536 (S itself 520: dec at +144, sum at +464, warn +516, menu +517). MAGIC
  0xDEC0DE08. Code sizes, build id and crc of the package: see the ledger's last "package" line
  (the build id is the build time, so every rebuild changes the crc).
- `tools/device_decode_test.py` constants follow (S_LEN 520, MAX_EV 232); it needs the SWD probe.

### USB throughput measured (2026-12-01, installed build crc 0xc2ea4d09, depth 4K, stopped)
`:MEMory?` (4004 bytes): first bytes 25-28 ms after the command, complete after 41-42 ms. Inside
the transfer 258-272 kB/s = about 4 packets of 64 bytes per millisecond (the bus allows 19). So
the fixed cost per request is ~26 ms and the per-byte cost ~3.7 us (FPGA FIFO read + packing +
the firmware's busy-wait send). `:DATa:WAVe:SCReen:CH1?` (600 bytes, stock handler): 48-49 ms.
The 75 kB/s quoted before came from `:SNAP?`, which mostly waits on the FPGA. Script: session
scratchpad `link_speed2.py` (TRIGger:STATus?, RUNNing STOP, MEMory CH1, MEMory?, RUNNing RUN).

### Auto shut-off default: Unlimited (2026-12-01, user request for the development period)
- Every firmware install is followed by the stock factory-init on the first start: the bootloader
  sets param word 1, and the app (FUN_0803F250) then runs FUN_080388BC, which formats drive 1:,
  recreates 1:/system, reloads the factory block from flash 0x0807D800 and sets the system defaults
  (brightness 60 %, backlight Unlimited, menu time 10 s, shut-off 30 min, buzzer on, USB = control).
  So after each install the settings are back at defaults and files on the scope's drive are gone.
- `tools/build_patch.py` step 6b (`AUTO_OFF_UNLIMITED = True`): at 0x080388E8 the stores are
  reordered so the shut-off byte 0x20001DC4 gets 3 (Unlimited) instead of 1 (30 min). Ten bytes,
  same length; the build checks the 18 original bytes, prints the patched instructions, and
  `tools/check_package.py` pins the site. This is the only change to stock code that runs at
  start-up; set the constant to False for a build with the stock 30 minutes.
- On the running scope the setting was already Unlimited (`:SHUTdown:TIMe?`).

### Step 1 on the device (2026-12-01, build 28856347, app crc 0x9d846ff2)
- Installed by hand (System hold, copy 7.9 s incl. uncached read-back, power cycle); `:DECode?`
  reports `build=28856347`; `:SHUTdown:TIMe?` = Unlimited after the factory-init (default patch works).
- Palette (`:DECode TEST` + `:SNAP?`, 5.5 s per screenshot now, clean): 0 transparent, 1 #F8FCF8
  white, 2 #000000 black, 3 #384060 slate (panel fill), 4 #101418 near-black (button fill), 5 #F8E400
  yellow (CH1), 6 #68C4F0 light blue (CH2), 7 #00FC00 green, 8 #C8D0D8 light grey, 9 #F81C00 red,
  10 #484C48 dark grey, 11 #203038, 12 #708488, 13 #F87C20 orange, 14 #10F8F0 cyan, 15 #B83CB8 purple.
- List menu over KEYSET (10, 4, 4 then arrows, all inside the 10 s Menu Time): opens and stays
  open, 12 = one row down per event, 13 = value forward (Source CH1 -> CH2), 14 = back, 8 closes
  the list and leaves the bar. Selection colour 4 is invisible on black; the switch is white on
  light grey: fixed in the next build. Physical arrows, held arrows and safe mode: user to try.
- Menu Time is 10 s after an install: an arrow sent later goes to the stock handler (it changed
  CH1 scale and position in my first try; restored with :CH1:SCALe 1V / :CH1:OFFSet 2.00).
- `:DECode REBOOT` (tools/usb_update.py --reboot): back on USB after 3 s, `up=7557`, same build.
  The jump to the bootloader works.
- Patch code runs at full speed: one packet `:TRIGger:STATus?\n:DECode RUN\n:TRIGger:STATus?\n`
  on a flat input, gap between the replies 3.8 ms at 4K and 6.5 ms at 8K = 0.68 us per sample for
  fifo_read + th_feed (about 81 cycles). So flash above 256 KB is not slow here.
- USB packets of `:MEMory?` arrive 244-252 us apart whatever the read size (64-byte reads: median
  gap 242-246 us; 1024-byte reads: 3906 us per 16 packets): the device NAKs once per packet and the
  host asks again about 125 us later (analysis/usb_speed.md, case b). Filling the next packet while
  the previous one is in flight should about double the rate; not built yet.
- First hands-off update (`tools/usb_update.py --delay 90`, build 28856347 -> 28856937, app crc
  0x5c73741c): drive letter within 1 s of the command, copy + uncached read-back 8.6 s, flush and
  dismount accepted without elevation, scope back on USB 97 s after the command (so restart,
  install and start take about 7 s), `build=` changed. A delay of 20-30 s is enough.
- Build 28856937 = selection fill colour 3 (slate) and switch colours 10 / 8 (off), 5 / 2 (on):
  both layouts checked on screenshots (Side at row 2, Full at row 10 with the list scrolled).
- **Palette index <-> FPGA register, settled**: framebuffer index n = 3..15 shows the RGB565 value
  of FPGA register 0xC0 + (n - 3) (`FUN_0802FD38` loads 0xC0..0xCD at start; the Auto key reloads
  them): the 13 measured colours equal the 13 values written to 0xC0..0xCC in order. Index 0 is
  transparent, 1 white and 2 black are fixed. 0xCD (0x9CD3 grey) is no framebuffer index (use
  unknown; perhaps the grid). So 13 of the 16 UI colours can be any RGB565 value at run time; not
  yet known: whether the FPGA-drawn traces take their colours from 0xC2 (CH1) / 0xC3 (CH2) too.
  Screenshots: analysis/palette_test_2026-12-01.png, list_menu_side / list_menu_full_2026-12-01.png.

### Desktop app layer on the real scope (2026-12-01, desktop/scopelink, build 28856937)
- `desktop/check_real.py` (read-only): identity gate ok (HDS2202S_LS, patched, build 28856937);
  75 line queries, 35.9 ms each on average; header, both screen channels and the decode report
  parse; live loop (header + CH1 + CH2) 7.6 updates per second (39 + 43 + 49 ms). 148 queries, no
  setter sent. One reply the table does not know: `:FUNCtion:DTYCycle?` -> `500.000`.
- The real header writes rates as `250KSa/s` (upper-case K) and a zero trigger level as `0.00pV`;
  screen frames start with data (no leading zeros); `*IDN?` now ends `V2.5.1`. Real replies are
  kept as test data in desktop/tests/data/real_2026-12-01/.
- Themes: palettes as files in themes/*.json (format hds2202s-theme v1, colours for index 3..15);
  editor tools/theme_editor.html; mockups https://claude.ai/artifact/Q7fJpC4gA7tFMHKrhngDVc. The
  user's favourites: Matrix, Synthwave, Vaporwave, Game Boy.

### Step 1b on the device: app support (2026-12-01, build 28859066, app crc 0xc61b0046, MAGIC 0xDEC0DE09)
Built by an agent test-first (fw/build/step1b_base = sources before), diff read by me, installed
with tools/usb_update.py --delay 30 (38 s in all). Code 11788 / 9188 / 1904 / 8148, RAM 529, stack 488.
- `:DECode?` ends with the line `# end` (safe mode too).
- `:DECode KEY n` (1..18, not 9): 3 x KEY 13 took CH1 from 1 V to 10 V/div, 3 x KEY 14 back, 3 x
  KEY 11 moved the position 0.12 div, 3 x KEY 12 back: every remote arrow is one step now.
  Key codes: 11 up, 12 down, **13 left, 14 right** (user, on the stock screen: right = V/div down).
  In the list menu right = next value, left = previous (build 28859066; physical check pending).
- `:MEMory?` with fill and send overlapped: 379-410 kB/s (was 255), median packet gap 161 us; 8000
  samples complete 52 ms after the command, `:MEMory BOTH` 16000 bytes after 50 ms. An abandoned
  read (644 bytes taken, then nothing): the next query answers in 27 ms and the next read is whole.
- **Readout alignment**: two `:MEMory?` reads of one stopped capture are equal, or equal with a
  one-sample shift (6 of 20 and 6 of 10 reads started one sample off). Not known whether that is new.
- **`:MEMory BOTH` is not verified**: its reads are reproducible among themselves, the channels are
  not swapped (means match), but neither stream equals the single-channel read at any shift of
  +-6 samples or as every second sample. With a flat input (4 code values) the relation cannot be
  found: needs a real signal on both channels. The pair decode (DIFF), I2C / SPI and Math use the
  same alternating FIFO read (fifo_read2 / fifo_read ch 2), so this must be settled.
- `:DECode COL n hhhh`: index 5 -> F800 and 6 -> 07E0 turned both **traces** red / green as well as
  the channel chips and the trigger readout (analysis/palette_traces_follow_2026-12-01.png): the
  FPGA draws the traces with palette registers 0xC2 / 0xC3. Themes can recolour everything but
  black and white. Restored with FF20 / 6E3E.
- **`:MEMory BOTH` alignment, settled as far as a flat input allows** (noise pattern of a stopped
  capture used as a fingerprint; session scratchpad mem_diag6.py / mem_diag7.py): the pair read
  holds exactly the single-channel samples, starting **312 samples earlier** (ev[i + 312] ==
  single[i]), for both channels alike, at 4K and at 8K, 4 of 4 repeats; single reads before and
  after are unchanged (0 or -1 sample). Its first 312 samples are neither the start nor the end of
  the single read (not a loop). So CH1 and CH2 of a pair read are aligned with each other (pair
  decode, I2C / SPI, Math are consistent), but a pair read and a single read differ by 312 samples
  against the trigger. Which one has the trigger at n / 2 is open: one capture of a real edge
  decides. (The October note "alternate reads give exactly the same samples as separate reads" does
  not hold for build 28859066.)

### Peak-detect mode and sample rates, measured on a flat input (2026-12-01, build 28859066)
`:ACQuire:MODe PEAK`, 8K, `:MEMory?` of CH1: the 8000 stored values are 4000 pairs, one value of
every pair above the other in 4000 of 4000 pairs (mean difference 3.4-4.3 codes on noise; SAMPle
mode: 0.00). So PEAK stores (min, max) per two sample periods; which comes first follows the
one-sample start offset of the read. The header reports the same rate in both modes, so the time
window per timebase is the same and PEAK halves the time resolution of the record:
500us -> 1 MSa/s (8 ms at 8K), 1.0ms -> 500 kSa/s (16 ms), 2.0ms -> 250 kSa/s (32 ms), 5.0ms ->
100 kSa/s (80 ms). For 250 kbaud: 4, 2 and 1 samples per bit; a whole 512-slot DMX frame (22.7 ms)
needs the 2.0ms timebase = 1 sample per bit. Settings restored (1.0ms, SAMPle, 4K).

### Generator loopback (2026-12-01, build 28859066): CH1 probe on the generator output via clips
- The generator runs in scope mode. After an install its amplitude field is 0: nothing comes out
  until `:FUNCtion:AMPLitude 2V` (then 2.12 Vpp, 1.0000 kHz square measured on CH1, 10X probe).
  `:FUNCtion SQUare` (any waveform name) switches the output on.
- `:DECode GEN DMX` works electrically but **inverted**: decoded as UART 250000 8N2I the capture
  reads break 176 us, MAB 12 us, 00 01 02 03 ... exactly as generated (first on-device check of a
  decoder against known content); as DMX it reads garbage. So table code 0 = output LOW: swap the
  levels in gen_level. And the DMX decoder kept "pol=norm" with 80 of 174 bytes in error instead of
  trying the other polarity: fix the auto-polarity rule (a swapped A/B pair on a real bus).
- **The single-channel FIFO read is wrong, the pair read is right** (1 kHz square, falling-edge
  trigger, no H offset). 8K, 1 MSa/s: pair read CH1 falling edges at 936, 1936, ... 7936 (regular,
  one at 3936 = 64 samples before the middle); single read at 624, 1624, ... 7624 **and 7816**: it
  starts 312 samples late and its last 312 samples are not the continuation of the record. 4K,
  500 kSa/s: pair 452 ... 1952 (48 before the middle) ...; single 139, 639, ... So every
  single-channel decode / `:MEMory CH1|CH2` so far read record[312 .. n-1] plus 312 bad samples.
  Fix: read both FIFOs alternately always and drop the unused channel. The files in fw/test/data
  were taken with single reads: their last 312 samples are invalid.
- Trigger position in the true record: 64 samples before n/2 at 8K / 1 MSa/s, 48 before at 4K /
  500 kSa/s. **Characterised 2026-12-06** (tools/trigger_position.py, build 29362076, the generator's pulse on CH1,
  one rising edge per record, pair read, 94 single-shot captures: 4K and 8K, time bases 5, 10, 20, 50, 100, 200,
  500 us and 1, 2, 5, 10, 20, 50 ms, horizontal offset 0, +-2 and +-6 div):
  **index of the trigger = n/2 - K - offset_div x rate x timebase**, K = 64 at 8K (n 8000), 48 at 4K (n 4000);
  rate x timebase = samples per division (500 / 250 where the record is 16 div; 625 / 312.5 where it is 12.8 div:
  8K at 5, 10 and 50 us, 4K at 5 us). A positive offset (later) puts the trigger earlier in the record. Every
  capture on the line within 1 sample except two (both at 10 us, in the second run: the edge 311 samples early,
  3625 for 3936 and 3141 for 3452 - the size of the old single-read misalignment); 16 more captures at 10 us, each
  read three times, were all on the line and every reread equal: not reproduced, cause unknown. The firmware has
  every term: depth (FW_DEPTH_IDX), rate (FW_RATE_IDX), the time base (FW_TB_IDX, its name FW_TB_TEXT) and the
  offset (FW_HPOS, 25 counts per division). Not measured: offsets past the record (|offset| over about 7.9 div,
  the trigger outside it), roll mode (>= 100 ms/div with Auto sweep forces 2 div), time bases under 5 us (the
  generator's 40 ns per table sample is too coarse for the pulse) and over 50 ms. FPGA registers 0x15-16 /
  0x17-18 (pre- / post-trigger samples, fpga_map.md) were not read: a cross-check for later.
- Real captures of the generator frame at 1 MSa/s, 500 kSa/s and 250 kSa/s (6 each, pair read) in
  experiments/low_rate/device/. A plain fixed-timing decoder gets 575 / 577 slots right at 4
  samples per bit, 1243 / 1245 at 2 and **3590 / 3596 at 1 sample per bit** (misses = slots cut
  off by the end of a capture). Best case: generator and scope share a clock, so no drift.
- Theme editor published: https://claude.ai/artifact/NBVHH13imj8SUc28TKjmBA (tools/theme_editor.html,
  themes/*.json, tools/theme_apply.py). Its agent's note: the grid colour #989898 = 0x9CD3 = the
  value of FPGA register 0xCD, so 0xCD is very likely the grid (the COL command stops at 0xCC).
- `tools/theme_apply.py themes/matrix.json --send` on the device (build 28859066): all 13 colours
  taken; the main screen and the Decode list are green throughout
  (analysis/theme_matrix_on_device_2026-12-01.png). At that moment the scope was at 500 ns/div,
  CH1 10 V/div, CH2 off, trigger level 13.6 V: not settings any of my scripts left (they ended at
  500 us/div, 1 V/div) - changed at the scope itself, cause not known.
- First try on the bench RS-485 bus (user: "i believe channel 1 is connected to A and Gnd", clip
  leads, 1X): no serial data. CH1 shows a slowly drifting level between about 0.1 V and 2.5 V with
  single-sample spikes at every sample rate from 250 kSa/s to 125 MSa/s
  (analysis/bus_clip_attempt_2026-12-01.png); the scope's DMX decode says "no-levels". Looks like an
  undriven or badly contacted line. The files experiments/low_rate/device/bus_A_*.bin are that
  noise, not data. CH1 probe factor is now 1X (was 10X); the generator output is switched off.

### Real bench bus on CH1, 10X probe

*(A section about measurements on a private DMX / RDM bus is left out of the published notes.)*

### Bench bus after "ok try now"

*(A section about measurements on a private DMX / RDM bus is left out of the published notes.)*

### Build "1c" (2026-12-01): built, host-tested, checked by me, NOT installed
- Package kept at fw/build/step1c/Scope.upp (app crc 0x58b8986a, sha256 fdb5b77d02e7338b...;
  the agent's own build of the same sources was 28864062 / 0xbaa831eb, the build id is the time).
  Host tests: test_menu, test_ui, test_analyze all passed, test_decoder 4 FAILURES (baseline);
  check_package 13 ok lines; stack_check worst 496 of 520; test_usb_update and test_theme passed.
  Sizes: region 1 12456 B (free 608), 2 9188 (888), 3 1948 (4156), 4 8436 (31564); RAM 529 of 536.
- Contents: (A) every sample read pops CH1 and CH2 in turn (the 312-sample error of single reads
  is gone); (B) generator DMX frame idles high, `:DECode GEN INV` = upside down; (C) polarity:
  any bad byte triggers a try of the other polarity, fewer errors wins; (D) themes: byte
  0x20001E4C (theme 0..4) and 0x20001E4D (menu style) in the stock settings structure, both
  shown unused by a scan of the whole image, palette written on every decode_task pass (not in
  safe mode), "Theme" row, `:DECode THEme <0..4>`, ` theme=<n>` in the report, `COLour` 16 =
  register 0xCD; (F) `:MEMory? W <start> <count>` window read (experimental, for the memory depth
  probe); (G) result and status text placed by its line count at the screen edge (Bottom: last
  line at y 174, Top: first at y 20), `:DECode STOP` with no hunt clears it, new status
  no-packet "No packet in this capture".
- Open: the keys cannot clear a result when no hunt runs (first soft key reads "Run"); a theme
  survives only a clean power-off; `COLour` 3..15 is overwritten while a theme is on.
- Device tests still to do after the install: single read == its half of BOTH; GEN DMX / GEN INV
  polarity (needs the generator looped to CH1); theme on, Auto key, power cycle, safe mode;
  `:MEMory? W 0 8000` == BOTH and `W -12000 20000`; text placement screenshot.

### Low-rate decoding experiment (2026-12-01): analysis/low_rate_decode.md
- 2 samples per bit (500 kSa/s, 16 ms per 8K record) works with the two-sample decoder `amp2`:
  generator 1240 of 1240 slots; live-bus captures thinned 2:1 98.5 % of bytes right and no wrong
  byte without a flag, 21 of 22 RDM messages with a right checksum. The existing decoder is not
  usable at 2.0 (3 of 22).
- 1 sample per bit (250 kSa/s, 32 ms) works only on a clean crystal-timed source: generator 3583
  of 3583; live bus thinned 4:1 93.5 % right, 0.16 % wrong without a flag, 32 of 44 messages.
  Spikes and two transmitters with different levels are what breaks it.
- Drift over a whole 22.7 ms frame is modelled only. Still wanted: a console sending a static,
  known 512-slot frame, 20 single shots each at 2.0 ms/div and 1.0 ms/div, 5 at 500 us/div.
- Code and results: experiments/low_rate/ (lowrate.py, 01..04 scripts, results/).

### Builds 1c and 1d on the device (2026-12-01)
- 1c installed hands-off as build 28864325 (38 s), then 1d as build 28864980 (38 s; package
  fw/build/step1d/Scope.upp, app crc 0xfc0dfbed). 1d = 1c + the Back key: with the list closed,
  no hunt running and a result or status line on screen (Result text not Off), Back takes the line
  off and is not passed on; the next Back is the firmware's (key_hook; test_ui section 23, RED 4
  failures -> green; two older checks in section 9 now state "nothing of ours on screen").
- Seen on the device, no probe connected: report ends ` theme=1 build=28864980` + `# end`;
  "No signal levels found" is one line directly above the channel bar
  (analysis/text_bottom_status_2026-12-01.png); `:DECode STOP` takes it off
  (text_cleared_2026-12-01.png); `:DECode KEY 8` (Back) takes it off too, a second one changes
  nothing of ours; `:DECode THEme 1` gives the Matrix colours.
- After each install the settings were put back from a saved list (CH1 10X DC 2 V/div -2.88 div,
  CH2 off, 200 us/div, trigger rising 3.60 V, Auto, 8K, Sample). CH2's scale can only be set
  while CH2 is displayed.
- Not yet tried on the device (user: no channel tests until the rest is done): single read == its
  half of BOTH, GEN DMX / GEN INV polarity, `:MEMory? W` window read and the memory depth probe,
  theme across a power cycle / Auto key / safe mode.

### Picture transfer experiment (2026-12-01, build 28866986 = 1d + `:DECode X <n>`, sources experiments/ram/strips/ws)
Question: can the 38400-byte UI picture be drawn and sent in strips from a small buffer (the stock
firmware keeps the whole picture in RAM, 59 % of all RAM, and pushes it about 26 times a second:
register 2 = 1, 19200 halfwords to the data port 0x60020000, register 2 = 0, FUN_0803CC5C)?
Method: acquisition stopped (static screen), each variant on for some frames, screenshot by FPGA
readback (`:SNAP?`) compared pixel by pixel with a baseline (two baselines were identical).
- X 2, the frame in eight strips with 2 ms between them, one push: identical.
- X 3, eight strips with another FPGA register written between them (0xCD = its stock value):
  identical.
- X 1, nothing sent while a new status line was drawn into the MCU's buffer: identical, the line
  did not appear; after X 0 it appeared. The FPGA keeps the last picture, so nothing needs to be
  sent while nothing changes.
- X 4, only the top quarter sent, then the push ended: 5096 pixels differ, the lower part is kept
  but disturbed (the bottom bar looks shifted by a few pixels). Not usable as it is.
- X 5, each strip inside its own push: every push starts again at the top (the last strip, the
  bottom bar, shows at the top of the screen). So: one push per frame, rows in order.
Screenshots: experiments/ram/strips/results/. Conclusion: the FPGA side allows strips. Open is the
MCU side: every stock routine that writes into the buffer must respect a row range, and the
incremental drawing (dirty flags) becomes a full redraw per strip.
- Slip: the "save settings before the install" step failed (a file dis.py in the scratchpad
  shadowed the standard module; device scripts now live in scratchpad\dev) and the install ran
  anyway; settings were restored from the list saved before build 1c. Chain such steps with &&.

### Unattended run (user away about 8 h from 2026-12-01 ~03:40): rules and queue
- User: continue alone; finish everything planned including everything in the mockups; when
  stuck, go on with the next item. "i will not connect the debug probe unless you brick the
  device"; "just try all 3" RAM reworks; "try out strips and check if it works".
- Nobody can press the power key: a crash that powers the scope off ends all device work until the
  user is back. So device steps go from safe to risky: list-menu builds first, the SCPI-table
  rework and the strip rework last. A risky rework must stay off with Back held at power-on.
- Queue: (1) memory study -> analysis/memory_reclaim.md; (2) step 2a list menus (Trigger, Channel,
  Horizontal), then 2b Measure / Cursor / Save, 2c System; (3) SCPI table to flash
  (experiments/ram/scpi_table/); (4) screen buffer in strips; (5) file-system buffers;
  (6) PC decoding library desktop/scopedecode + scopelink follow-ups; (7) desktop app GUI from the
  mockups v2 (scratchpad app_mockups/project, 12 screens); (8) scope UI mockups: status bars,
  bytes under the waveform, packet list, measurement table, multimeter screen; (9) multimeter
  features (min / max / avg, hold modes, mAh, thermocouple, session log), software triggers
  (pulse width, runt, rise / fall), trigger level to midpoint. Not during this run: tests that
  need a signal on the channels (user: no channel tests until the rest is done).

### Memory study (2026-12-01): analysis/memory_reclaim.md, scripts analysis/memscan/
- RAM, no stock change: the USB mass-storage sector buffer 0x2000E8D4-0x2000F8D3 (4,096 B, one
  literal 0x0803FA5C, used only by FUN_0803F640 from the USB interrupt in drive mode) is free
  while 0x20001DC5 == 1 (SCPI identity) and keeps its contents: 536 -> 4,632 B persistent.
  Volatile scratch inside one main-loop step: the framebuffer (38,400 B; stock CSV export,
  screenshot, CRC and settings I/O do the same; clear it and set 0x20002618 = 1 afterwards), the
  FATFS window 0x2000C80C (4,096 B, invalidate after use), scratch buffers at 0x2000C1D2 (1,254 B).
- RAM, small stock patches: SCPI tree 0x20000D6C-0x2000193B (3,024 B; literals 0x08012F7C and
  0x08019FFC, builder call at 0x0801E3D0, about 250 internal pointers to relocate), time/div
  tables 456 B (12 literals).
- Framebuffer: one buffer, one literal (0x0802EB4C in get_buffer 0x0802EB2C), one pixel writer
  set_pixel 0x08033774 (y, x, colour, buffer) with 30 callers; drawing is retained with redraw
  flags; seven stock functions use the buffer as scratch. Strips: a row window in set_pixel plus
  a full redraw per strip; prototype in experiments/ram/strips/ws.
- File-system buffers: FATFS window and FIL buffer cannot be merged in a binary; the mass-storage
  buffer could share the FIL buffer (one literal) at the price of corruption risk in drive mode.
  Better: the patch takes the mass-storage buffer in SCPI mode (first item).
- Stack: 1,024 B at 0x2000F9E8-0x2000FDE7, no heap, and too small for the stock firmware itself:
  a volts/div change reaches 816 B (FUN_0803D3A8 has a 528-byte frame), with a USB command
  interrupt about 1,050-1,400 B; the overflow lands in multimeter and generator state. Possible
  cause of settings found changed without a key press (noted earlier, cause unknown).
- Flash: about 23 KB safe now (strings of other languages 14,112 B, best reclaimed by moving the
  154 English strings: 0x08077886-0x0807A8F8 = 12,402 B in one piece; 2-byte glyphs
  0x08063FE3-0x08064C76 3,219 B; slot end 0x0807C7BC-0x0807CFFF 2,116 B; CJK code-point lists
  1,980 B keeping 4 zero bytes at each start); about 61 KB with trades (language pointer tables
  5,264 B, AmpALT generator table 32,768 B).
- Do not use the lock flag 0x20000538: its state machine can rewrite the factory block.

### SCPI tree to flash: built and proven in emulation, NOT integrated, NOT installed (2026-12-01)
- experiments/ram/scpi_table/ (README.md, ram_scpi.py `apply(image, base, table_addr)`, Unicorn
  harness scpi_emu.py, tests, results/). The tree is constant after start-up.
- Frees one block 0x20000D6C..0x2000193B = 3,024 B (in .bss: still zeroed before main, then
  untouched). Costs 3,016 B of flash, 4-byte aligned, inside the image (tests used 0x0806DF6C, the
  top of region 4).
- Stock changes: `bl builder` at 0x0801E3D2 -> two nops (the only change on the start-up path);
  literals 0x08019FFC (dispatcher) and 0x08012F7C (child lookup) -> the table.
- Emulation: 12,708 dispatch runs on the stock image and 12,722 on build 1d, original against
  reworked, stopped at the handler entry: 0 mismatches, every handler entry reached (164 / 168);
  start-up through main's init plus 10 main-loop passes identical; no access to the freed RAM.
- Unverified: a start that finds its settings file (the emulated drive was empty); 26 query
  handlers copy r1 (now a flash address) into a local buffer at entry; real hardware paths.
- To integrate: run apply() as the last build step, reserve the table range in fw/link.ld (shorten
  region 4), pin the three sites and the table range in tools/check_package.py, name the code that
  uses the freed RAM in ignore_refs. Device risk: a mistake leaves USB commands dead (keys still
  work), which ends remote work while nobody is at the scope: install it late in the run.

### Desktop side (2026-12-01, unattended run)
- desktop/scopedecode: port of the low-rate experiment's decoders (reference for 4 or more samples
  per bit, amp2 for 2, mid1 for 1), equal to experiments/low_rate/lowrate.py on all generator and
  bus captures; `decode(samples, sample_rate, inverted=False)`. scopelink knows `:MEMory BOTH`,
  `:DECode THEme / COLour / KEY (never 9) / GEN INV`, reads the report up to `# end`.
  pytest is not installed in desktop/.venv: tests run with
  `desktop/.venv/Scripts/python.exe -m unittest discover -s tests` from desktop/.
- desktop/scopeapp, first half (simulator only so far, 450 tests): shell, Bench with live view,
  capture loop with history and session save, decode drawn under the waveform, packet table,
  timing / level measurements against the DMX / RDM limits, statistics, hunt, session log,
  compact mode. Start: `python -m scopeapp --sim` from desktop/ (README.md there). Screenshots of
  each mockup state: desktop/shots/ (made by desktop/tools/shoot.py).
  `SCOPEAPP_FORBID_REAL=1` makes opening the real USB link raise.
- Second half in progress: Remote (scope screen and keys), Device dialog with command log,
  firmware update dialogs, library gaps (traffic hook, simulator records, byte positions and
  per-sender levels in scopedecode, decode off the GUI thread), connection policy (no reconnect
  after a manual Disconnect), and desktop/tools/realcheck.py for a check on the real scope.
- Second half done (2026-12-01): Remote (scope screen from `:SNAP?` and panel keys through
  `:DECode KEY`, no System key), Device dialog (facts, Disconnect / Connect, Restart, command log,
  typed commands through the allow-list, link speed), firmware update dialogs (sequence copied
  from tools/usb_update.py, tested only against a simulated scope and drive), connection policy
  (auto-connect, but not after a manual Disconnect), decode off the GUI thread.
  scopelink: `Link(..., observer=fn)`, `SimScope.load_records`; scopedecode: packets carry
  sample spans, `decode_senders()` for records with two senders or shifting levels.
  639 tests pass (`SCOPEAPP_FORBID_REAL=1`, unittest discover, about 2 min). 12 PNGs in
  desktop/shots/, one per mockup board.
- First run on the real scope, read-only (`desktop/tools/realcheck.py logs/realcheck`, build
  28873518): PASS. Identity and model read, 61 settings read, live view 58 updates in 5 s
  (11.6 per second with CH2 off), screen picture 153600 bytes in 2.6 s. Outputs in
  desktop/logs/realcheck/. NOT yet run: phase 2 (`--loop 10`, the capture loop on the real
  scope: it holds sweep Single and the pair read while it runs). It needs a signal that triggers,
  and my attempt to lower the trigger level for it was refused by the permission system (the
  user had objected to trigger changes): do it with the user present.

### Emulator screenshot tool (2026-12-01): tools/emu/, tools/emu_screen.py
- Boots a package (or raw app image) from the reset vector in Unicorn, runs the stock main loop,
  takes panel keys through the emulated key matrix (`--key N[:HOLD_MS]`), injected keys
  (`--inject N` = `:DECode KEY N`), SCPI lines (`--scpi`), waits, and writes the MCU's UI layer
  as a PNG with the palette the firmware wrote (themes show). About 5 s for the first run of a
  package, about 1 s afterwards (boot snapshot cache in tools/emu/.cache/).
  Example: `python tools/emu_screen.py --package fw/build/step2c/Scope.upp --key 9 --out s.png`.
  Library: `from tools.emu import Machine` (key, inject_key, scpi, wait_ms, screenshot()).
- Validated against the device: 30 real screenshots (9 of step 2a, 21 of step 2b) reproduced
  with 0 differing UI pixels; 70 tests (`python -m unittest discover -s tools/emu/tests`).
  Not modelled: traces and grid (a stand-in grid is drawn), real signals, cycle timing, the
  bootloader, saved settings (every boot starts from factory defaults). The multimeter chip is a
  stub reporting 1.234 V. Needs backups/mcu_after_v2.5.1/flash.bin for the factory block.
- Things it showed: the stock stack is nearly full (the Auto key reaches 972 of 1024 bytes on
  stock and patched alike; patched Save reference 784, setup save + recall 868, interrupts not
  counted); reference traces keep their stock colour under a theme; the stock level setter
  truncates (3.6 V asked at 2 V/div gives 3.52 V).
- Used at once for what needs a hand on the real scope (analysis/emu_shots/service_check.py,
  build 2c): Service list with PHYSICAL keys: first right arms ("Press right again to reset all
  settings"), second right after 0.6 s brings the stock System bar with the stock confirmation
  ("Press <F3> for default setting / Otherwise press the Return key"), Back cancels, a physical F3
  runs the stock routine ("Default setting complete"); an injected right is refused. Emulation
  only: the real key matrix word and soft-key highlight are still unverified on hardware.

### Strip rendering prototype ON THE DEVICE (2026-12-01, build 28873036 from experiments/ram/strips/ws)
- Design: set_pixel 0x08033774 gets a row window (one static patch at its entry, `b.w sp_entry`,
  fw/strip_pixel.S; the window travels in the buffer pointer: the real address = whole picture,
  odd offsets = a strip; no RAM state, so stale RAM cannot change stock drawing). In strip mode
  the flush hook runs, per strip: 0x20002618 = 1 (full redraw), the stock scope renderer with the
  strip pointer, our overlays clipped, the strip's rows sent; all strips inside one push.
  A full redraw paints every pixel through set_pixel only (no memset), so nothing in the renderer
  stops the buffer from shrinking. Phase 1 keeps the full buffer (nothing is freed yet).
  Proofs before the install: 2.6 M set_pixel calls identical to stock in emulation, strip frames
  equal to the stock picture on six screens, mode off identical in RAM and FPGA traffic.
- Result on the scope (acquisition stopped, screenshots by FPGA read-back, results/s_*.png):
  `:DECode X 7` (4 strips of 60 rows): picture identical to the normal one, frame 190-191 ms,
  one stock render pass 48-49 ms. `:DECode X 6` (8 strips of 30 rows): picture identical, frame
  366-368 ms, pass 47-48 ms. After `X 0` identical again; uptime continuous, no fault. The FPGA
  accepts the stock renderer's own register reads and writes inside the push.
- Meaning: strips WORK. With 4 strips the buffer would be 9,600 B (28,800 B freed), with 8 strips
  4,800 B (33,600 B freed). The price as built: every frame is a full redraw per strip, about
  5 frames/s (4 strips) or 2.7 frames/s (8 strips) against about 26 today, and the main loop
  (keys, acquisition handling) runs at that pace while frames are being drawn.
- What would make it practical (not built): (1) redraw only when something changed (the FPGA
  keeps the last picture; needs the stock redraw flags as the "changed" signal); (2) early
  rejection in the heavy primitives (fill, glyph) so a strip only pays for what lies in it, which
  brings a frame back towards one render pass; (3) move the seven stock users of the buffer as
  scratch (CSV export wants all 38,400 B) before anything is freed. Each is a static patch in
  stock drawing code: provable with tools/emu, but risky without a debug probe.
- The scope is back on the step 2c build (28878848) with its settings.

### Decisions and queue after the user came back (2026-12-01, about 08:40)
- Strips: user "even 2.7 frames a second is more than enough for the mostly static menus" ->
  build it for real. My choices: 4 strips of 60 rows (9,600 B buffer, 28,800 B freed), redraw
  only on change, off with Back held at power-on, proven by fuzzing in tools/emu first.
  Groundwork running in experiments/ram/strips/phase2 (workspace refreshed to the 2c sources);
  the port into fw/ waits for the multimeter build (step 3), which edits the same files.
- User asked whether the seven stock scratch users of the framebuffer can be changed: screenshot
  (5,760 B), settings load (0x868) and setup save / recall (0x1EC) should fit the 9,600 B strip
  buffer as they are (to be confirmed in code); the flash CRC uses about 10 KB chunks; the CSV
  export fills all 38,400 B and should become a streaming writer to the file; the two factory
  commands (`:PRACTISE:TXT?` reads the factory block out, `:DOWNload:TXT` writes a new one and
  triggers a factory reset; a `#` in any packet starts an unbounded copy into the framebuffer)
  can be made harmless. User does not care about model / variant changes (has the top model):
  keep the write command working unless it is in the way.
- What the freed memory is for, in the agreed order: (1) whole capture of both channels held in
  RAM (16 KB), (2) long packet lists with sample positions (full DMX frame, 257-byte RDM packet),
  (3) packet log on the scope; these are the mockup screens DecodeLane and DecodeList. Later:
  DMX slot table and RDM device list, a real 1024 / 2048-point FFT, statistics / trends /
  averaging, screen history.
- Desktop app: user asked for multimeter and signal generator screens (not in the mockups; the
  command layer already has `:DMM:*` and `:FUNCtion:*`). Queue after the running desktop job:
  multimeter panel (live reading, function / range, min / avg / max, long trend, CSV log) and
  generator panel (waveform, frequency, amplitude, offset, duty with read-back, output on / off,
  the DMX / RDM test frames `:DECode GEN ...`).

### Desktop app: more features, multimeter and generator panels (2026-12-01)
- Bench additions (simulator only): window choice 8 / 16 / 32 ms (timebase set as a user action,
  decoder follows the sample rate, uncertain bytes of the low-rate decoders are marked and never
  counted as bus errors), DMX slot table and map, RDM transactions and device list, long-run
  recorder with autosave, exports (waveform CSV, packets CSV, RDM CSV, single-file HTML report).
- New Multimeter and Generator pages (the mode is changed only by an explicit button, `:MODe`).
  946 tests pass (`SCOPEAPP_FORBID_REAL=1`, unittest discover from desktop/, about 4 min).
  PNGs desktop/shots/Meter-*.png, Gen-*.png, New-*.png.
- Read-only on the real scope (`desktop/tools/realcheck.py OUT --meter-read`, build 28890337):
  in scope mode it reports the mode and reads nothing (exit 3); in multimeter mode (I pressed
  Mode by `:DECode KEY 5`) it read "DC voltage, range 2 V, REL off, HOLD off". Facts from the
  raw replies (desktop/logs/realcheck_meter_v, _ohm):
  - every query takes about 220 ms in multimeter mode (about 36 ms in scope mode), so the app
    got 8 readings in 5 s, because it re-confirms function, REL, range and HOLD between readings;
  - with open leads in the resistance function `:DMM:MEAS?` answers `0.0000e+00`: an overload is
    indistinguishable from zero (confirmed); `:DMM:RANGe?` answers `100M` plus two bytes that are
    not UTF-8 (the ohm sign); `:DMM:CONFigure:VOLTage?` answers `error` there;
  - the script crashed printing the ohm sign to a cp1252 console: fixed (test first).
- To do in the firmware, after the strip port: one combined multimeter query of our own (function,
  range text, auto / manual, hold, relative, the reading exactly as displayed incl. "OL" and its
  unit, our min / avg / max / n, charge, log state) so the PC panel needs one round trip per
  reading and can tell overload from zero. Then switch the panel to it.

### Strips for real: build 28892151 on the scope, strips ON (2026-12-01, about 11:50)
- fw/build/step4/Scope.upp (do not rebuild it: the proofs ran on this image). Record: "Step 4:
  strips" in analysis/ui_menu_ledger.md; groundwork and proofs experiments/ram/strips/phase2/.
- How it works: set_pixel has a row window (patch 0x08033774); the display task's renderer call
  goes through render_hook (0x08018604): the stock renderer runs once per pass with a pointer that
  draws nothing while every pixel call and our overlays go into a fingerprint; only when the
  fingerprint changes are four strips of 60 rows rendered and pushed. Scope mode only; multimeter
  and generator modes use the full buffer, and the freed area is given up and taken again.
- Freed: 64-byte head at 0x20005154, then 28,734 bytes at 0x20005194 (`fa_claim`, `fa_check`,
  `fa_lose`; magic and generation). No consumer yet. Static RAM is 536 of 536, full.
- Stock scratch users: the wave file goes through our streaming writer while strips are on (call
  at 0x0802433E; byte-identical files in emulation); the flash CRC reads 0x1800-byte pieces (9
  constant bytes; same CRC value); the `#` branch at 0x0801D699 is never taken (not tried on the
  device: the rule is never to send `#`).
- Switch: System list row "Screen memory: Full / Strips" = value 2 of the Menus byte
  0x20001E4E = `:DECode X 1` / `X 0`; Menus = Stock means off; safe mode (Back held at power-on)
  sets it back to Full for good. `:DECode?` has ` st=<on>/<generation>/<frames>/<ms>/<passes>`.
- On the device: picture identical with strips on and off; a changed picture costs one frame of
  238-278 ms (render pass 60 ms); an idle screen sends nothing (frames stay, passes about 20-31
  a second). Flash free: 216 / 888 / 3,760 / 6,636 bytes: the next features need the flash
  reclaim of analysis/memory_reclaim.md section 6 (strings of other languages etc.).
- Before any firmware update: send `:DECode X 0` (an update started with strips on is untested).

### Generator looped to CH1 (2026-12-01 about 11:30, build 28892151, strips on)
- Fixes of build 1c confirmed with a signal: `:DECode GEN DMX` decodes as DMX (pol=norm, brk 176 us,
  mab 12 us, slots 1 2 3 ...); `:DECode GEN INV` decodes the same slots with pol=inv; a
  single-channel read equals its half of the pair read (0 of 8000 samples differ).
- MEMORY DEPTH, settled: `:MEMory? W 0 8000` equals the pair read. Reading outside the record
  returns data that wraps: with a 1.37 kHz square (period 730 samples) the edge spacing breaks
  (162 = 8192 mod 730) at one position that repeats every 8192 samples (-8433, -241, 7951 ...,
  16143, 24335). The capture memory is a ring of exactly 8192 samples per channel; there is no
  deeper memory. (A first try with the DMX test frame looked like 30,000 good samples only
  because its period is exactly 8192 samples.) After window reads far outside the record one
  read came back shifted by about 311 samples and the following pair read differed; a fresh
  capture read normally again. Captures in analysis/step4_dev/*.bin.
- Strips and capture rate: a continuous Meas run (every capture decoded, its text redrawn) makes
  1.6 captures a second with strips on and 2.7 with strips off: the worst case costs about 40 %.
- Desktop app on the real scope: `desktop/tools/realcheck.py OUT --loop N` PASS three times:
  500 us/div 1 MSa/s, 10 captures in 4.1 s (2.4 per second), 2 packets per capture; 1.0 ms/div
  500 kSa/s, 3 packets; 2.0 ms/div 250 kSa/s, 6 packets (the generator's DMX frame, decoded by
  the app at 4, 2 and 1 samples per bit); 62 settings read before and after, 0 differ. Live view
  9 updates a second with a signal.
- Generator after an install: SINe, 1 kHz, amplitude 0, output off. Put back to SINe 1 kHz,
  output off; the amplitude stays at the 2 V set for the test.

### Plan after the user's questions on speed and on the external flash (2026-12-01, about 12:30)
- Way of working: smaller deliveries (one installable thing each), proofs scaled to risk (UI
  changes: host tests + tools/emu screenshots; stock-code changes keep fuzz and equivalence
  proofs), small things done directly instead of by a background worker. The user found one to
  three hours per task too slow.
- Step 5 runs in two stages: 5a flash reclaim (safe set, about 22 KB) + the combined multimeter
  query `:DECode? M` (image to fw/build/step5a/Scope.upp); 5b SCPI tree to flash with the freed
  3,024 B as static RAM. tools/usb_update.py already switches strips off before an update
  (`:DECode X 0`, confirmed by st=0; 36 tests).
- Decode work in three installable pieces: (1) long event list with sample positions in the
  freed area (about 2,000 events instead of 232, fallback to the small list with strips off),
  then the low-rate decoders amp2 / mid1 ported into the firmware so the scope itself decodes a
  whole DMX frame at 2.0 ms/div; (2) packet log on the scope; (3) bytes under the waveform, zoom.
- External flash (user: "we have 8mb external flash so why not use it?"): cannot execute in
  place. Agreed order: finish the flash reclaim; take more MCU flash where cheap (AmpALT table
  32 KB, unused glyphs of the multimeter font up to 38 KB: ask the user before either); move
  constant data (RDM names, help texts) and our own settings to files on the drive; code modules
  loaded into the freed RAM only if still short. To look at: stop the factory reset that the
  stock firmware runs after every install (it formats drive 1: and wipes the settings), which
  would also let files survive updates. The 2 MB FPGA configuration flash is off limits.

### Evening of 2026-12-01: step 11 on the scope, the app's Scope log tab, step 12 (Pulse) built
- Step 11 (keys while strips draw, build 28918724) is installed and shown on the device: 12 "down"
  keys into the System list arrive as 12 at 0.30 s, 0.15 s and 0.05 s spacing (before: 10 of 12 at
  0.30 s). Ledger: "Step 11 on the device". tools/scpi_proof.py needs mcu_app_pre_scpi.bin in the
  step folder: copy it with the package when a step is frozen.
- Desktop app: a "Scope log" tab in the Bench's results panel reads the scope's own packet log
  (`:DECode? L`, builds from 28915367 on) when the tab is opened and on "Read from scope", empties
  it with "Clear on scope" (`:DECode LOG CLEAR`) and writes it as CSV. Neither command is sent to an
  older build (it would read LOG CLEAR as LOG OFF). scopelink: parsers.parse_packet_log, the query
  text L and the word LOG CLEAR in the table, the simulator keeps a log from that build on.
  scopeapp/scopelog.py, views/scopelogpage.py; tests test_packet_log.py, test_app_scopelog.py. The
  caption beside the tabs now shortens itself with an ellipsis (one more tab left it less room).
  On the real scope: the query through scopelink answered "packets=0 ..." (the log was empty after
  the install); a filled log through the app has not been seen on the hardware yet (the format is
  the reply captured in step 9, which the parser's test uses word for word).
- Step 12: the analysis mode "Pulse", a software pulse trigger (Learn the normal high and low
  times on a good capture, then the hunt stops on a short or long time or a runt). Built by the
  main session directly in about 10 minutes (18:42 to 18:52), host tests first; ledger "Step 12". Package
  fw/build/step12/Scope.upp, build 28921840. `PROTO Pulse` is in the desktop table.
- A lesson for editing from the shell: a here-document in this Git Bash can change backslashes
  (a "\n" inside a Python string became a line break twice today). For text with backslashes,
  write the script with the Write tool and run the file.
- Desktop app, a gap found and closed (2026-12-01 about 19:00): the Update dialog armed an update
  without switching strips off first; tools/usb_update.py always does (an update while strips draw
  the screen is untested). scopeapp/updater.py now does the same in its first step: with st= in the
  report it sends `:DECode X 0`, reads the report until it says st=0 (the set's own read-back, then
  up to four more, 0.5 s apart) and arms nothing if it never does ("Not started. The update was not
  armed."). When strips were drawing, the outcome ends with where to switch them back (System >
  Screen memory); the app never sends X 1 by itself. `X 0` / `X 1` are in scopelink's table (no
  other number), the simulator reports st= and takes X from build 28892151 on. Tests:
  tests/test_app_update_strips.py. New tool desktop/tools/realupdate.py: the dialog's sequence
  without a window (`--sim` for the simulated scope), for checking the app's update on hardware.

### The capture memory's readout: three facts measured on 2026-12-01 (steps 12 to 17 of analysis/ui_menu_ledger.md)
Found while testing the new Pulse mode on the scope with the generator on CH1; each is older than
the mode and touched every reader of the record (decodes, Meas / FFT / Mask, the lane's positions,
`:MEMory?` and with it the desktop app).
1. **The record's last samples are not part of the capture.** A sine at 250 samples a period, every
   time base from 2 ms to 1 us per division, 4K and 8K, after Stop and as single shots, single and
   pair read: one seam 3 to 22 samples before the end of the 4000 / 8000 samples, and behind it
   samples from somewhere else (analysis/step12_dev/device/seam_by_timebase.txt). The firmware now
   reads the depth less 32 (fw/decode_ui.c REC_TAIL, record_len); the desktop app has always cut 32
   from a pair record (scopedecode.TAIL_SAMPLES). `:MEMory?` still sends the whole depth.
2. **About one readout in fifty came back as a read of one FIFO register alone does** - the record
   from sample 312 on, and its last 312 samples no part of it - though both registers were popped
   in turn. One stopped capture of a 100 Hz sine read hundreds of times: 25 of 1,400 reads. In a
   hunt that was a false find at the record's end, in a decode a wrong last byte and positions 312
   samples off. Cure: 2 ms (fw_delay_ms) after the write that enters readout mode (reg 0x39 = 1),
   before the stock wait for 0x4E: 0 of 1,100 reads (fw/decode_ui.c readout_open; `:DECode X 301`
   leaves the wait out, `X 300` puts it back). The stock wait polls its register at once and goes
   on at 1, and a 1 from the readout before would explain it; that is a guess, the numbers are not.
   A wait after the sample request, a wait before the first sample, a wait after the stop (0 to
   56 ms) and a slower read (up to 255 ms a pass) each changed nothing.
3. **One to three readouts in a hundred are one sample early or late as a whole.** No wait changes it; the
   record is whole. Cause not known.
Also measured: a pass over 3,968 samples takes 154 ms (39 us a sample: the FPGA paces the pops; a
decode's own work per sample is small against that), so a Meas at 8K, six passes, is about 1.9 s.
The FPGA's "data ready" register (0x3B) read 1 at every look during a read.
An episode without an explanation: for about three minutes (21:08 to 21:11) Pulse hunts stopped on
single samples at the wrong level anywhere in the record, 46 times in 300 captures; not before, not
after, not tied to any setting (ledger, "Step 16 on the device").
How I got there, for the next time: two explanations of mine (the record is not there yet after
the stop; the read outruns the FPGA) were each built into a firmware step with a bench setting and
then disproved by counting on the scope. What found it was the cheapest test, last: one stopped
capture read 200 times over USB with the firmware as it was. Start with that kind of test.
- New in the same evening: the analysis mode Pulse (a software pulse trigger: Learn the normal high
  and low times, the hunt stops on a short or long time or a runt), shown on the scope: Learn
  "Pulse  +W 500.0us  -W 500.0us"; the generator set to 1.5 kHz during a hunt: "short -W 332.0us at
  div 4.8". The desktop app's update sequence ran on the real scope for the first time, six
  installs in a row, each confirmed (desktop/tools/realupdate.py).

### Streaming samples out of the FPGA: how it works, measured (2026-12-01 late evening, steps 20 and 21)
The owner's question: why must the FPGA be switched into readout, it should stream; find out how to get
data streamed from the FPGA to the MCU. Earlier answer from the code alone (analysis/usb_speed.md section
4): "no continuous sample path". Tested on the scope now; raw reads and analysis in analysis/stream_dev/.
- What the stock firmware has (its whole code, the factory functions included): one "window engine" in
  the FPGA (start / step / count in 0x1C..0x25, request 0x3A, ready 0x3B) that hands a window of the
  ONE capture memory out through two FIFOs (0x4B / 0x4C). Everything that reads samples uses it: the
  screen queries (at most 600 values, while running, no readout mode), the CSV export and the reference
  save. The factory ADC test only watches the trigger flag (0x3C), self-calibration and the calibrator
  protocol use the FPGA's measurement registers. There is no second path and no hidden stream.
- Roll mode is the FPGA's free-running mode: no trigger, the memory is written round and round. The
  stock firmware uses it from 100 ms/div on (2.5 kSa/s at 4K), because it compares the time base
  index with one byte of its RAM (0x20000120). Lowered (`:DECode X 500 + k`, step 21), the firmware
  runs its own roll mode at faster time bases: status SCAN at every one tried, down to 200 us/div
  (1.25 MSa/s).
- Read while it rolls (`:DECode X 401` lets `:MEMory? W` answer while running): WITH readout mode a
  read is a snapshot - its first 3,061 .. 3,072 samples are one unbroken stretch that ends "now" (a ring
  of 4,096, read from 1,024 behind the write position; the 928 samples behind the newest are the ring's
  oldest), clean at every rate up to 500 kSa/s. WITHOUT readout mode the same read is in pieces (seams
  at 792 and elsewhere). So readout mode is what makes a read consistent; it does not stop the roll.
- Two reads continue each other bit for bit: the later one repeats the earlier one's end and adds the
  samples since. Stitched by that overlap, 30 reads back to back gave one sine with a residual of
  0.7 counts rms (worst 3): no sample lost, none repeated. Measured gap-free at 2.5, 5, 12.5 and
  25 kSa/s (28 of 28 reads after the first, 190 / 381 / 952 / 1,905 new samples a read). The first
  read after a pause has its "now" at about index 2,123, not 3,066; its stretch is as good.
- The limit is the read, not the FPGA: `:MEMory? W 0 4000` over USB comes once every 75 ms, and a
  snapshot reaches back 3,070 samples, so 40 kSa/s is the ceiling this way and 50 kSa/s did not overlap.
  A read of 4,000 pairs takes 32 .. 77 ms; samples come off the FIFOs and through USB at about 10 us a
  pair, which puts any gap-free stream under about 100 kSa/s. DMX at 250 kbit/s needs 250 kSa/s at the
  least: not as a stream. Above the limit a snapshot is still a capture without stopping, arming or a
  trigger: at 250 kSa/s 12 ms of signal every 75 ms.
- On the scope itself one pass over 4,000 samples costs 30 .. 100 ms and a DMX decode about 200 ms
  (part D of t20b), so the scope's own decoders could follow a stream of some 15 kSa/s at the most.
- Not done: anything that uses this. The build on the scope (28935677) has the bench commands only,
  all off after a start: X 400..407 (reads while running, without readout mode, without restoring the
  display window), X 410 / 411 (the FPGA's roll flag written directly: at 10 ms/div this did NOT give a
  rolling record - use the threshold), X 500..512 (the roll threshold), fp= in the report.
- A side finding that still wants an explanation: forcing the roll flag alone (X 411) at 25 kSa/s left
  most of the record standing still; and the first read of a series sits differently in the ring.
