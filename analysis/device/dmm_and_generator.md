# HDS2202S V2.5.1: multimeter (DMM) and signal generator (AWG)

Static analysis of `extracted/mcu_app.bin` (app at 0x0800C800). Calibration values are read from
`backups/mcu_after_v2.5.1/flash.bin`. Nothing was run on the device for this note.

**Evidence tags.** `[code 0x0800xxxx]` means the statement is read directly from that function's
decompile or disassembly. `[code+live]` means it also matches the live FPGA trace already in
`captures/` (`fpga_trace_settings.txt`, `fpga_probe_mode.txt`). `[backup]` means the value was read
from the flash backup. `[inferred]` means it is an interpretation and is unconfirmed.

Helpers that are referred to by name below:

| addr | meaning |
|---|---|
| `FUN_0801561A(reg,v)` | FPGA register write (16-bit) |
| `FUN_08015644(reg,_,lo32,hi16)` | 48-bit write: reg = bits 0-15, reg+1 = bits 16-31, reg+2 = bits 32-47 |
| `FUN_080304D0(ms)` | busy delay; the SysTick runs at 1 ms (`FUN_08042A80`: LOAD = SystemCoreClock/1000-1) |
| `FUN_0800D01C/0800D100/0800D010/0800D016` | double mul / div / sub (a-b) / reverse-sub (b-a) |
| `FUN_0800D390/0800D3C0` | `__aeabi_cdcmple` / `__aeabi_cdrcmple` |
| `FUN_08025398` | pow |
| `FUN_08025FE8 / 08024BD8 / 08024DD0` | sin / cos / log |
| `FUN_08024CA0` | fabs |
| `FUN_0800CA90` | strstr |
| `FUN_08042556` | strncmp |

## 0. Device mode byte

`DAT_20001C60` (settings byte 0) is **0 = scope, 1 = generator (menu 9), 2 = DMM (menu 7)**
[code 0x0803DB70, 0x0801C520]. This confirms the guesses in the brief.

- The mode key cycles 0 -> 2 -> 1 -> 0 [code 0x0803DB70].
- The generator step is skipped unless the model string has an `S` before the `_`
  (`FUN_08016D8C`, "HDS2202S_LS" passes).
- If the System menu is open, the mode key reopens the current mode's menu instead of switching.
- When leaving DMM mode with REL active, the firmware first sends REL (0x02) to the DMM chip.
- SCPI `:MODe OSC|DMM|AG` maps to 0 / 2 / 1 [code 0x0801C520, word table 0x0804841C].
- USART1 RX interrupt state follows the mode [code main 0x0803D498, 0x0803DB70, 0x0801C520]:
  - enabled in DMM mode: `FUN_08043146(USART1, 0x305)` = usart_interrupt_enable(RBNE);
  - disabled in the other two: `FUN_0804312C` = usart_interrupt_disable.

---

# Part 1: Multimeter

## 1.1 Hardware interface

| item | detail | evidence |
|---|---|---|
| UART | USART1, **9600 baud, 8N1** (deinit; baud 0x2580; RX enable (CTL0 bit2) and TX enable (CTL0 bit3); no word-length/parity/stop calls); then enabled with the RBNE interrupt | code 0x0802EA60 |
| pins | PA2 = TX (AF push-pull), PA3 = RX (floating input) | code 0x080394DC |
| NVIC | IRQ 38 (USART1), priority 0 | code 0x0802EA60 -> 0x0803E260 |
| vector | `USART1_IRQHandler` = 0x08021D08 (vector table entry 54) | code |
| TX | one byte at a time, polled: write DATA, spin on STAT0 bit7 (TBE) | code 0x08021F5C |
| DMM board power | FPGA **0xAA bit0**. Shadow copy in `DAT_20001980`. | code 0x08019744 |
| per-function bit | FPGA **0xAA bit1**: written as 0xAA = 3 or 1 (bit0 forced to 1) | code 0x08014FE8 |
| control GPIOs | PB5, PB6, PB7, PB8, PD3, PD6 (push-pull outputs, 2 MHz) | code 0x080394DC |

Live check: 0xAA went 0 -> 1 when DMM mode was entered, and it is **never cleared when DMM mode is
left**, so the DMM board stays powered [code+live, fpga_probe_mode.txt].

The second UART, USART0 (PA9/PA10, 115200 baud, `FUN_0802EA14`, IRQ 0x08021C84), is a line-based
console (ends at `\r`, `\n`, `;` or a control character). It has nothing to do with the DMM [code].

## 1.2 Commands from the MCU to the DMM chip (USART1 TX)

There are no ASCII commands on USART1: every command is **one raw byte**.
`FUN_0801425C(n)` [code] works like this:
- n = 0..7 sets one of eight relay/GPIO configurations (see 1.4);
- n = 8..14 sends the byte `n-8`.

| byte | sent by | meaning |
|---|---|---|
| 0x00 | soft keys 1/3/4 (same function), SCPI CONF and RANGe sequences, Save key during the DMM-CAL handshake | **SELECT**: cycles DC<->AC within V/A, and R -> CONT -> Diode -> R in the R function [code 0x08035458, 0x08037000, 0x080367EC, 0x080366A4]; the button name is [inferred] |
| 0x01 | Run/Stop key (0x12) | **HOLD** on the chip. The MCU also toggles its own display hold `DAT_200003C9`, except in factory mode [code 0x08035B7C]; the chip-side meaning is [inferred] |
| 0x02 | Trigger key (0x11), SCPI `:DMM:REL` | **REL** (relative). The REL flag comes back in frame byte 7 bit6 [code 0x08035B7C, 0x08036F40, 0x08019784] |
| 0x03 | Measure key (0x0F), SCPI RANGe, automatic after some frames | **RANGE** (manual range step) [code 0x08035B7C, 0x08036A38]; the name is [inferred] |
| 0x04, 0x05 | never sent | - [code: no call site] |
| 0x06 | Autoset key (0x10), SCPI `:DMM:AUTo ON` | **AUTO range** [code 0x08035B7C, 0x08036564] |
| 0xEE | normal DMM start `FUN_08019EA4(1)` | power bit on, wait 500 ms, send 0xEE, then config 0 (V). Probably "normal mode / leave calibration" [code; meaning inferred] |
| 0xCC | DMM calibration entry `FUN_0801501C` (`:PRACTISE:DMMCAL ON`, factory menu 8 "DMM CAL") | enter the chip's calibration mode. See 1.9 [code; meaning inferred] |

The `$CLCSTART#`, `$CLCEND#`, `$%s,%s,...%d#`, `MEAS?\n`, `FUNC?\n`, `VAC\n` and `VDC\n` strings do
**not** go to the DMM chip. `FUN_080118AC` -> `FUN_08030420` -> `FUN_080302AC(DAT_20000014, ...)`
sends them over **USB** (64-byte chunks) to a factory PC that drives an external reference meter.
See 2.11 [code].

## 1.3 Data from the DMM chip to the MCU (USART1 RX)

The chip streams frames on its own; the MCU never polls it [code: the only USART1 TX call sites are
`FUN_0801425C`, `FUN_0801501C`, `FUN_08019EA4`].

**RX interrupt** `0x08021D08` [code]:
- Each received byte `c` is handled in this order:
  1. If `c` = 0xBB, set `DAT_200000B0` = 1. If `c` = 0xEE, set `DAT_200000B0` = 2. These are the
     calibration-handshake answers.
  2. Store `c` in a two-byte window `DAT_20000074/75`. The write index `DAT_20000070` alternates
     1,0,1,0,...
  3. If the window reads `'\r','\n'`: stop recording, set the slot's ready flag, and move to the next
     slot (6 slots).
  4. If recording, store `c` in the current slot `DAT_20001988 + slot*14 + idx` and increment idx
     (`DAT_20000068`).
  5. If the window reads `'f',' '` (0x66, 0x20): start recording with idx = 1.
- **The frame is `"f " <body> "\r\n"`.** Each slot is 14 bytes: byte 0 = ready flag, bytes 1.. =
  the body (the `\r` is stored too, the `\n` is not).
- Quirks [code]:
  - The two-byte window only matches when `'f'` and `'\r'` land in slot 0 of the window, so with an
    odd-length frame only every other frame would be caught [inferred consequence].
  - idx has no bounds check.
  - The parser takes the highest-numbered ready slot and drops the others.

**Parser** `FUN_08019784` (source file `..\User\multimeter.c`) runs from `FUN_0801509C` every
**100 ms**, only in mode 2 [code]. Body bytes `b1..b7` (b8 and later are not used):

| byte | bits | meaning (code 0x08019784) |
|---|---|---|
| b1 | 7:4 | chip function code (table below) |
| b1 | 3:0 | range index -> `DAT_2000193C` (debug name `MultiMeter.range_12p66`) |
| b2:b3 | 16 bit, big-endian | magnitude count -> `DAT_20001954`; **0xFFFF = overload ("OL")** |
| b4 | bit0 | minus sign |
| b4 | bit1 | "m" prefix (mV in V and diode) |
| b4 | bit3 / bit4 / bit5 / none | decimal point: value = count / 10000 / 1000 / 100 / 10 (checked in that order; `DAT_20001948` = 3/2/1/0) |
| b5 | bit0 / bit1 | DC / AC |
| b6 | bit5 | AUTO range (`DAT_20001964`; capacitance always counts as auto) |
| b6 | bit6 | "u" (uV in diode, uF in capacitance) |
| b6 | bit7 | "n" (nF) |
| b7 | bit0 / bit2 / bit4 | k / M / ohm |
| b7 | bit1 | diode |
| b7 | bit3 | continuity |
| b7 | bit6 | **REL active** (`DAT_20001965`) |
| b7 | bit7 | "F" (capacitance; becomes mF unless n or u is also set) |

Chip function codes (b1 high nibble) and what the firmware derives from them [code 0x08019784]:

| code | firmware function `DAT_20001944` | unit `DAT_2000194C` (strings at 0x08047690) | notes |
|---|---|---|---|
| 1 | 1 ACV / 2 DCV (from b5) | mV or V | **mV function** (`DAT_20001DC8` = 0). If range = 0 the MCU sends RANGE and waits 500 ms; the reported range is forced to "200mV" |
| 3 | 1 / 2 | mV or V | **V function, auto-ranging** (`DAT_20001DC8` = 1) |
| 5 | 6 ACA / 7 DCA | A | `DAT_20001DC9` = 2; the reported range is forced to index 2 ("10A") |
| 7 | 6 / 7 | mA | `DAT_20001DC9` = 1. If range = 0 the MCU sends RANGE and waits 500 ms; the reported range is "200mA" |
| 9 | 6 / 7 | uA | `DAT_20001DC9` = 0. No relay configuration selects it [inferred: unused on this board] |
| 0xB | 5 R; 8 CONT if b7.3; 3 Diode if b7.1 | ohm / k / M; diode uses V, mV or uV | one chip function, cycled with SELECT |
| 0xC | ignored | - | possibly frequency: the formatter has an unreachable Hz path (`DAT_20001985` is always 0) [inferred] |
| 0xE | 4 CAP | nF / uF / mF | range is capped at 6 on models without `E` in the name (this unit) |
| other | logged "ERROR FUNC PARSE" | | |

The firmware function numbers match the SCPI name table at 0x0804845C [code]:
1 AC, 2 DC, 3 DIODe, 4 CAPacitance, 5 RESistance, 6 AC (current), 7 DC (current), 8 CONTinuity.

While REL is off, every frame also latches value, range and unit into
`DAT_2000195C/40/58`. These become the REL reference shown on screen [code].

## 1.4 Relay and GPIO configurations (`FUN_0801425C(0..7)`)

The table gives the output level of each GPIO and of FPGA 0xAA bit1 [code 0x08014158..0x08014368
and the helpers 0x0801439C..0x0801443C; set = GPIO_BOP, reset = GPIO_BC].

| cfg | used for | PB7 | PB6 | PD6 | PB5 | PB8 | PD3 | 0xAA |
|---|---|---|---|---|---|---|---|---|
| 0 | V (DC; SELECT gives AC) -> chip code 3 | H | H | L | L | H | L | 1 |
| 1 | mV -> code 1 | H | H | H | L | L | L | 3 |
| 2 | A (10 A input) -> code 5 | H | L | H | L | H | L | 1 |
| 3 | mA -> code 7 | H | L | L | L | H | H | 1 |
| 4 | never used | L | H | H | L | H | H | 1 |
| 5 | R / CONT / Diode -> code 0xB | L | H | L | L | H | L | 3 |
| 6 | Capacitance -> code 0xE | L | L | L | H | H | L | 3 |
| 7 | never used | L | L | H | H | H | L | 3 |

- An eighth control call `FUN_08014FE4` is an empty stub [code].
- The configuration -> chip-code pairs are deduced from the key and SCPI sequences [inferred, but
  consistent everywhere].
- Which GPIO drives which relay or chip pin is not known. The four lines PB7/PB6/PD6/PB5 look like
  function-select inputs of the chip [inferred].

## 1.5 Ranges, auto/manual, scaling, "OL"

- **Scaling**: value = count / 10^k with k taken from the b4 decimal-point bits; the sign comes from
  b4.0 [code 0x08019784].
- **Range labels** come from `DAT_200003C8` and `FUN_08036E54` / `FUN_08035DA0`. Two sets exist; the
  set is chosen by `FUN_08016EA8` (model string contains `U`). This unit uses the first set
  [code; table contents read from flash]:
  - V: 200mV, 2V, 20V, 200V, 1000V (DC) / 750V (AC). `U` models: 240mV, 2.4V, 24V, 240V.
  - mA/A: 200mA, 2A, 10A. `U` models: 240mA, 2.4A, 10A.
  - R: 200 ohm, 2k, 20k, 200k, 2M, 20M, 100M ohm.
  - CAP: 20nF (listed twice), 200nF, 2uF, 20uF, 200uF, 2mF, 20mF.
- **Display format** (magnitude via fabs; a `-` is prefixed when negative) [code 0x08014460]:

| function | format by range |
|---|---|
| V (code 3) | 0 `%06.1f` (mV), 1 `%06.4f`, 2 `%06.3f`, 3 `%06.2f`, 4 `%06.1f`, i.e. a 20000-count meter: 2.0000 V ... 1000.0 V |
| mV (code 1) | ranges 0/1 `%06.2f` (200.00 mV) |
| A (code 5) | `%06.3f` |
| mA (code 7) | `%06.2f` |
| uA (code 9) | range 0 `%05.1f`, range 1 `%04d` |
| R / CONT | 0 `%06.2f`, 1 `%06.4f`, 2 `%06.3f`, 3 `%06.2f`, 4 `%06.4f`, 5 `%06.3f`, 6 `%06.2f` |
| Diode | `%6.4f`/`%06.3f`/`%06.2f` by range mod 3; readings below 0.003 are shown as 0 |
| CAP | by range mod 3: `%06.3f`/`%06.4f`, `%06.3f`, `%06.2f`, plus the zero offset (1.9) |

- **Auto / manual**: the chip ranges by itself. The MCU only shows "Auto" (string 0x21) or "Manual"
  (0x85) from frame bit b6.5, in colour 7 [code 0x08037130].
  - The Measure key (0x0F) sends RANGE, except in the mV function or in mA.
  - The Autoset key (0x10) sends AUTO [code 0x08035B7C].
  - SCPI `:DMM:RANGe <name>` sends AUTO, waits 600 ms, then sends RANGE 1-4 times, 100 ms apart
    (2V = 1 ... 1000V = 4). This assumes that RANGE from auto starts at the lowest range [code
    0x08036A38; the assumption is inferred].
- **Overload "OL"** (shown with no unit) [code 0x08014460, 0x0801509C], when any of these holds:
  - count = 0xFFFF;
  - ACV in V with \|v\| > 750 (760 on `U` models);
  - DCV in V with \|v\| > 1000;
  - A with \|v\| > 11;
  - R in Mohm with v > 110;
  - CAP range 7 (20 mF) on models without `E`.
- **"Limit Reached"** (string 0x89, popup 0 of `FUN_0801B044`) is **not used by the DMM or the
  generator**. It is raised by the scope-side clamp helper `FUN_080444E2` (offset, timebase,
  trigger position, Save menu) and by `FUN_0800FF30` (more than 10 measurement items)
  [code, all callers checked].
  - The DMM reports out-of-range as "OL".
  - The generator rejects an out-of-limit value with a 50 ms beep: `FUN_08016AE8(id)` ->
    `FUN_0802EAAC` pulses FPGA 0xAB when the buzzer is on. The id argument is discarded [code].

## 1.6 Keys in DMM mode (`FUN_08035B7C`, menu 7 = `menu7_sub0_key` 0x08035458)

**Soft keys** (labels from `0x08035690`, not a Ghidra function) [code]:

| key | label | action |
|---|---|---|
| F1 | "Voltage", value DC/AC | from another function: cfg 0. Already in V: SELECT (DC<->AC) |
| F2 | "Current", value DC/AC | first press: popup 0x1A "Please make sure to connect correctly / Press <F2>...". Second press: cfg 2 (A). Already in current: SELECT |
| F3 | V / mV, or A / mA | V/mV: swaps cfg 0 <-> 1. A/mA: swaps cfg 2 <-> 3. When the source is AC, sends SELECT again after 50 ms; then waits 500 ms. Disabled for R/CONT/Diode/CAP |
| F4 | icons R / CONT / Diode / CAP | R -> SELECT (gives CONT), CONT -> SELECT (gives Diode), Diode -> cfg 6 (CAP), anything else -> cfg 5 (R). cfg 5/6 are followed by a buzzer burst (`FUN_0801506C`) |

**Front keys** (scope-mode names from NOTES) [code]:

| key | action |
|---|---|
| 0x0F Measure | RANGE |
| 0x10 Autoset | AUTO |
| 0x11 Trigger | REL. Blocked in ACV/ACA and while HOLD is on; in factory mode it also clears the capacitance offset |
| 0x12 Run/Stop | HOLD |
| 7 | arms the capacitance-offset capture (factory mode only) |
| 10 Save | SELECT, only during the DMM-CAL handshake |
| 9 | System menu (menu 8 in factory mode) |
| 5 | mode |

## 1.7 SCPI `:DMM` tree (registered in `FUN_0801D7B8` via `FUN_08028474`)

| command | set handler | query handler | behaviour |
|---|---|---|---|
| `:DMM <RES\|DIOD\|CONT\|CAP>` | 0x0803661C | 0x08036664 (`scpi_CONFigure`) | same as `:DMM:CONFigure` |
| `:DMM:CONFigure <RESistance\|DIODe\|CONTinuity\|CAPacitance>` | 0x0803661C -> 0x08037000 / 0x080367EC / 0x080366A4 / 0x080365A4 | 0x08036664 | cfg 5 or 6 plus the right number of SELECTs. The query returns the function name, or "error" if not in the R group |
| `:DMM:CONFigure:VOLTage DC\|AC` | 0x08037090 | 0x08037100 | cfg 0, plus SELECT for AC |
| `:DMM:CONFigure:CURRent DC\|AC` | 0x0803674C | 0x080367BC | cfg 2, plus SELECT for AC |
| `:DMM:REL ON\|OFF` | 0x08036F40 | 0x08036FE0 | sends 0x02 only when the state must change. The query returns "OFF" or the reference value string |
| `:DMM:RANGe <name\|ON\|MV\|V\|MA\|A>` | 0x08036A38 | 0x08036E54 | range sequences (1.5). ON = RANGE; MV/V/MA/A = cfg switch. **Bug**: case 2 falls into case 3 and case 4 falls into the error return [code] |
| `:DMM:AUTo ON` | 0x08036564 | 0x0803659C | sends 0x06. OFF is rejected. The query returns the range name |
| `:DMM:MEAS?` | - | 0x080368E0 | parses the displayed string, scales to SI (kohm x1e3, Mohm x1e6, uA/uF/uV /1e6, mA/mF/mV /1e3, pF /1e12, nF /1e9), prints `%.04e`. "OL" becomes 0 [inferred from atof] |
| `:DMM:HOLD ON\|OFF` | 0x08036894 | 0x080368C4 | MCU display freeze only. **Nothing is sent to the chip** |

## 1.8 Display pipeline

`FUN_0801509C` runs every 100 ms in mode 2 [code]:
1. Calls the parser.
2. Formats the live value with `FUN_08014460` into `DAT_20002ABE`.
3. When REL is on, formats the reference value plus unit into `DAT_20002AC8`.
4. Writes the unit string to `DAT_200003C1`.

Drawn by [code]:
- `FUN_080360C0` / `FUN_08036074`: value and unit, font 5 (character pitch 22, 24 or 32 px depending
  on the function).
- `FUN_08036110`: function name (string ids 0x6B-0x6E DCV/ACV/DCA/ACA, 0x81 R, 0x82 CONT,
  0x83 Diode, 0x84 CAP).
- `FUN_08035DA0`: "Range" plus the range name.
- `FUN_08037130`: Auto/Manual.
- `FUN_08035A44` / `FUN_08035AA0`: REL reference.
- `FUN_08035B20`: "Hold" when frozen.

Every element except "Hold" is skipped while `DAT_200003C9` (hold) is set.

## 1.9 DMM calibration and the K24C08 (document only; never run)

- **The MCU never accesses the K24C08.** There is no I2C peripheral use and no I2C bit-banging in
  the app [code: search for I2C registers]. The EEPROM therefore belongs to the DMM chip, which keeps
  its own calibration there [inferred].
- **`:PRACTISE:DMMCAL ON`** (`FUN_08041644`) does the following [code]:
  1. Sets factory mode `DAT_200004F8` = 1, opens menu 8 (factory menu), mode = 2.
  2. Calls `FUN_0801501C`:
     - enables the RX interrupt;
     - `DAT_20001984` = 1 (handshake pending);
     - 0xAA bit0 off for 500 ms, then on for 500 ms (power-cycles the chip);
     - cfg 5 (R);
     - **sends 0xCC**.
  3. `FUN_08019E28` (main loop) shows an FPGA progress bar (0xA6) until the chip answers:
     - 0xBB = accepted (beep);
     - 0xEE = refused (popup 0x0C, which reuses the string "Recall failed").
  - Menu 8 soft key 1 "DMM CAL" calls the same `FUN_0801501C`.
- **Chip key bytes during calibration.** In factory mode the front keys still send the chip key
  bytes (SELECT, HOLD, REL, RANGE, AUTO), so the operator presumably steps the chip's own calibration
  procedure with them while applying reference inputs. The chip then writes its EEPROM [inferred].
- **MCU-side DMM constant: capacitance zero offset `DAT_200024BC`** (settings +0x85C, inside the
  factory block, see 3) [code 0x08014460, offsets 0x08014BBC..]:
  - Applied in CAP ranges 0 and 1 (both 20 nF) when the reading is above 0.02 (nF):
    shown = v - `DAT_200024BC`/10000.
  - Captured in factory mode by key 7: `DAT_200024BC` = (v - 1.0) x 10000. This implies a
    **1.000 nF reference capacitor** [inferred].
  - Reset by key 0x11 in factory mode.
  - This unit: **130**, i.e. 13 pF subtracted [backup].
- **SCPI that changes calibration storage** (listed so nobody runs them by accident):
  - `:PRACTISE:DMMCAL ON|OFF`;
  - `:SERial <sn>` (`FUN_0801C6A8`: writes the serial into the factory block **and reflashes**
    0x0807D800);
  - `:PRACTISE:TXT?` (`cb_0803B7AC`: reflashes the block and dumps `1:<serial>.BIN` over USB);
  - factory menu 8: "SAVE TXT" (reflash) and "READ TXT" (`FUN_0801C094`: loads `1:/txt.bin` into
    the block and reflashes).

---

# Part 2: Signal generator (`AG_driver.c`)

## 2.1 Parameter struct

`DAT_200007C4` is a constant pointer to **0x20001DD0** (settings +0x170); it is never reassigned
[code, sram_init]. Fields [code from the `scpi_*` getters 0x0802B014.. and `FUN_0802B3E8`]:

| off | RAM | type | meaning |
|---|---|---|---|
| +0x00 | 0x20001DD0 | u8 | waveform: 0 sine, 1 square, 2 ramp, 3 pulse, 4 arbitrary |
| +0x08 | 0x20001DD8 | double | frequency in **uHz** |
| +0x10 | 0x20001DE0 | double | period in **ns** (= 1e15 / f_uHz) |
| +0x18 | 0x20001DE8 | int | amplitude, mVpp, as shown (at the load) |
| +0x1C | | int | amplitude, mVrms = Vpp / crest factor. Crest factors at 0x20000760: sine 2.8284, square 2.0, ramp 3.4641 |
| +0x20 | | int | dBm-type value (sine only) [inferred] |
| +0x24 | 0x20001DF4 | int | offset, mV |
| +0x28 / +0x2C | | int | high / low level, mV |
| +0x30..+0x3C | | int | working copies used when the load changes |
| +0x40 | | int | ramp symmetry, permille |
| +0x44 | 0x20001E14 | int | pulse duty, permille |
| +0x48 / +0x50 / +0x58 | 0x20001E18 / 20 / 28 | double | pulse width / rise / fall, ns |
| +0x60 | 0x20001E30 | u32 | output on |
| +0x64 | 0x20001E34 | u32 | 1 = **High Z** load |
| +0x68 | | int | square duty, permille. Stored and range-checked but **never sent to the FPGA**; square is always 50 % [code: no use in `FUN_0801FCD8`/`FUN_08015678`; not selectable for square in `FUN_08019460`] |
| +0x6C | 0x20001E3C | int | load, ohms (1..10000, default 50) |
| +0x71 | 0x20001E41 | u8 | arbitrary waveform index 0..15 |

## 2.2 Programming sequence (`FUN_08013DF0`)

| waveform | function | steps | 0x8B |
|---|---|---|---|
| 0 sine | `FUN_0801FB50` | range check (f >= 0.1 Hz and f <= max, otherwise return), table, 0x80, phase word, amplitude | 0 |
| 1 square | `FUN_0801FCD8` | table, 0x85, 0x88, 0x80, amplitude | 1 |
| 2 ramp | `FUN_0801BFEC` | table, 0x80, phase, amplitude | 2 |
| 3 pulse | `FUN_080220E8` (width/duty), `FUN_08012C84` (edge clamps), `FUN_0801BE0C` (table, 0x80, amplitude) | | 3 |
| 4 arb | `FUN_0800F104` | table, 0x80, amplitude | **0** |

Register meanings (0x8B written last) [code 0x08013DF0; matches fpga_map]:
- **0x8B: 0 = table, 1 = square, 2 = ramp, 3 = pulse.**
- The generator's register addresses are read from the firmware's byte list at 0x08047EC8
  (offsets 0x7E..0x8E -> 0x80 0x81 0x82 0x8F 0x54 0x56 0x5B 0x83 0x84 0x8B 0x8C 0x8D 0x8E 0x90
  0xB8 0x85 0x88) [code].

## 2.3 Waveform table: 8192 samples x 14 bit (`FUN_08015678`)

Upload: **0x83 = 1** (reset the write address), then **8192 writes to 0x84** with values 0..0x3FFF.
Every waveform rebuilds the table on every change. Only the sine table is cached: `DAT_2000F9CC` = 1
after upload; it is cleared by any other waveform, by Run/Stop and by the defaults [code].

| type | table contents (i = 0..8191) | evidence |
|---|---|---|
| sine | `8192 - 8191*sin(2*pi*i/8192)` (computed on the MCU, not read from flash) | code |
| square, High Z | 4096-N zeros, ramp up N, 0x3FFF until 8192-N, ramp down N, with **N = "squ-slope" `DAT_20002304`** (calibration value 100..2500; reset to 1800 if outside; this unit 1800 [backup]) | code |
| square, other loads | fixed edges: 3296 zeros, 800 samples rising by 20 per step, 0x3FFF to 0x1CE3, 796 samples falling | code |
| ramp | k = floor(S*8192/2000), S = symmetry clamped 1..999. Falling segment 16383 -> 0 over 8191-2k samples, then rising over 2k samples. **Symmetry is baked into the table** | code |
| pulse | r = round(8192 x 1.25 x rise / P), f = round(8192 x 1.25 x fall / P), w = round(8192 x W / P - (r+f)/2). Table: ramp up r, high w, ramp down f, low for the rest. The 1.25 turns a 10-90 % time into a 0-100 % ramp [inferred] | code |
| arbitrary | `FUN_0800F15C`, indexed by `DAT_20001E41` (next table) | code |

Arbitrary waveforms (UI names from the RAM table 0x20000778; SCPI names from 0x200007C8)
[code 0x0800F15C, 0x08029634, 0x0802C470]:

| idx | UI / SCPI | source |
|---|---|---|
| 0 | AmpALT / `AMPalt` | **flash 0x0806EB34**, 8192 x s32, low halfword written |
| 1 | AttALT / `ATTalt` | same table read backwards |
| 2 | StairDn / `STairD` | 8 steps of 1024, descending (i x 16383/7) |
| 3 | StairUD / `STairUD` | 8 steps of 512 up, then 8 down |
| 4 | StairUp / `STairUp` | 8 steps of 1024, ascending |
| 5 | Besselj / `BESSelJ` | **flash 0x08064EF4**, u16 table (10000 entries stored, first 8192 used) |
| 6 | Bessely / `BESSelY` | **flash 0x08069D14**, u16 (10000 stored) |
| 7 | Sinc / `SINC` | computed: sin(40*pi*x)/x over +-4096 |
| 8 | ExpFall | computed with pow over x in -14..0 [code; exact formula uses pow arguments the decompiler dropped] |
| 9 | ExpRise | computed with pow (as above) |
| 10 | Gauss | computed with pow on -0.5*x*x, x = 2.5*i/N [code; exact form inferred] |
| 11 | HSine | (1 - cos(2*pi*i/8192)) x 16383/2 |
| 12 | Log | ln(1 + 19x) x 4680.86 |
| 13 | Lorentz | 245745 / ((200x - 100)^2 + 16) |
| 14 | ln | ln(1 + 19x) x 5461 |
| 15 | ARB_X2 | parabola x^2 over +-4096 |

Notes on the arbitrary list [code]:
- On models without `E` (this unit) the arbitrary menu offers only indices 0-7 (3 pages)
  [code `menu9_sub1_key` 0x08029634]. SCPI also knows only 0-7.
- The flash tables are contiguous: 0x08064EE0 holds the "parameters per waveform" byte list
  (sine 3, square 3, ramp 4, pulse 5, arb 4), followed by J [0x08064EF4..0x08069D14), Y
  [..0x0806EB34) and AmpALT [..0x08076B34).
- `FUN_080312F8` reuses the AmpALT table (divided by 0x8E) to draw the on-screen preview.

## 2.4 DDS frequency word (0x80-0x82)

- **inc = f_uHz x 2.251799813685248 = f x 2^48 / 125 MHz**, a 48-bit word (0x80 = bits 0-15,
  0x81 = 16-31, 0x82 = 32-47) [code 0x0801FB50 etc.; constant 0x400203AF9EE75616].
- Checks: 1 kHz -> 0x00008637BD05; 2 kHz -> 0x00010C6F7A0B [code+live].
- Resolution 125e6 / 2^48 = 0.44 uHz [inferred].
- The table address is probably the top 13 bits of the accumulator [inferred].

## 2.5 Square, pulse, ramp and phase registers

- **Square (0x8B = 1)** [code 0x0801FCD8]:
  - P = period in ns; N = floor((P-160)/8) / 2.
  - **0x85-0x87 = 0x88-0x8A = N** (48-bit); both halves use the same N, so the duty is 50 %.
  - **0x80 = 2^51 / (P - 16(N+1))**.
  - Reading [inferred from the arithmetic]: the FPGA holds each plateau for N+1 clocks of 8 ns and
    runs through the whole table in the remaining T = P - 16(N+1), about 144-160 ns. The edge time
    is then roughly constant: about 15 ns with the fixed 800-sample edge, about 33 ns with
    N_slope = 1800 in High Z.
  - Live check at 1 kHz: 0x85 = 0x88 = **0xF41A** and 0x80 = 0x0E38E38E38E3 (T = 144 ns), exactly
    as computed [code+live].
- **Phase word 0x8C-0x8E** [code 0x08021FA4]: the formula is phase x 2^48 / 3600 (phase in
  0.1-degree units), but the **phase is hard-coded to 0**. The function writes 0 twice; the trace
  shows 2 writes each [code+live].
- **Pulse (0x8B = 3) and ramp (0x8B = 2)** use an ordinary DDS word plus a shape table. What the FPGA
  does differently in modes 2 and 3 compared with mode 0 is not visible from the MCU (open question).

## 2.6 Amplitude and offset path (`FUN_0801E70C`, called after every change)

[code 0x0801E70C, 0x08018524]

1. **Load factor k** (`FUN_08018524`) = R/(R+50); k = 1.0 in High Z or factory mode.
   A_open = A/k and O_open = O/k: the source impedance is taken as 50 ohm.
2. **Range search** over the point table `{u16 mVpp, u16 code}` at 0x200022C6 + 4i, with 2 x n
   entries (n = `DAT_200022BA`): find the first i with mVpp_i >= A_open.
3. Write **0x54 = range code `DAT_200022BC[i/2]`** (u16[5]).
4. Amplitude DAC code:
   - i even: code = code_i;
   - i odd: interpolate linearly between points i-1 and i.
5. **Frequency flatness correction** c(f) uses the s16 calibration points "bw-1M ... bw-30M":
   `DAT_2000203E` 1 MHz, `2040` 5 MHz, `2042` 10 MHz, `2044` 15 MHz, `2046` 20 MHz, `2048` 25 MHz,
   `203C` 30 MHz.
   - Interpolated linearly in 10 kHz steps (/400 between 1 and 5 MHz, /500 elsewhere).
   - Constant above the top point; **0 below 1 MHz**.
   - Flag `DAT_20001ECE` (settings +0x26E, set only from the factory block) selects the model:
     - **= 1 (this unit [backup]): code = code x (1 + c/10000)**, i.e. c is in 0.01 % steps;
       the 30 MHz chain is used.
     - otherwise: code += c x (A_open - 500)/1500 for A_open > 500 mVpp; the top point is 25 MHz,
       or 30 MHz on `E`/`U` models.
6. Clamp 0..0xFFFF -> **0x5B**.
7. **0x56 = offset DAC**, linear through two calibration points (P0, C0) and (P1, C1)
   (s32 at 0x200022F0/F4/F8/FC). While the output is off the 0 V code is written.

The firmware fixes the table shape on every boot (`FUN_0802AD68`):
- n = 2 ranges with points **20, 500 | 501, 5000 mVpp**, offset points **-1000 / +1000 mV**;
- non-LS boards also get range codes 0x2134 / 0x0A8C.

The DAC codes (and the LS range codes) are calibration data. This unit [backup]:

| item | value |
|---|---|
| 0x54 range codes | **7800** (20-500 mVpp open circuit), **2700** (501-5000) |
| 0x5B points | 20 -> 1326, 500 -> 32799, 501 -> 5686, 5000 -> 56848 |
| 0x56 | -1000 mV -> 7807, +1000 mV -> 4698, so **0 V = 6253 (0x186D)** |
| flatness (0.01 %) | 1M 67, 5M 166, 10M 371, 15M 690, 20M 1107, 25M 1618, 30M 2312 |

Cross-check with the live trace (`:FUNCtion:FREQuency 2000`): 0x54 = 0x1E78 = 7800,
0x5B = 0x052E = 1326, 0x56 = 0x186D = 6253. These are exactly the range-0 / point-0 values and the
0 V offset code [code+live+backup]. The amplitude at the time is therefore below 20 mVpp open circuit
[inferred].

Worked example (code + backup, not measured): 1 kHz, 1 Vpp, High Z gives 0x54 = 2700,
0x5B = 5686 + 51162 x 499 / 4499 = 11360, 0x56 = 6253.

## 2.7 Output enable and mute

- **0x90 = output on, 0xB8 = 1 - on (mute)**, always written as a pair [code 0x0802C3D8, 0x0802A850,
  0x0802C470, 0x08029F88, 0x0802A37C, 0x0802AD68].
- Boot: 0xB8 = 1 first, then `FUN_0802AD68` writes 0x90 = 0 and 0xB8 = 1, so the output starts
  **off** [code 0x0803F250].
- Ways to switch it:
  - Run/Stop key (0x12) in generator mode toggles it and reprograms the waveform [code 0x0802A5D8];
  - SCPI `:CHANnel ON|OFF`;
  - **SCPI `:FUNCtion <wave>` always switches it on** [code+live].
- The mode key does not touch 0x90, so a running output keeps running in scope and DMM modes
  [code: no 0x90 write on the mode-switch paths; live probe showed no 0x90 change].

## 2.8 Load (High Z / ohms)

- UI location: System menu sub-page 2, soft key 3 "Load" (string 0x87) in generator mode
  (`menu5_sub0_key` -> `FUN_0803CD04`).
  - The first press selects the load field; the knob then edits the ohm value (knob parameter 13).
  - The next press toggles High Z (string 0x88) <-> ohms.
  - In scope mode the same key is "Auto Calibration" [code 0x080224DC, 0x080228B0].
- SCPI `:FUNCtion:LOAD <1..10000 | DEF | INF>` (DEF = 50 ohm). The query returns INF, DEF or the
  number [code 0x0802B3E8, 0x0802B1A4].
- Changing the load rescales the displayed amplitude, offset, high and low by (R+50)/R or R/(R+50),
  so the physical open-circuit signal stays the same [code 0x0803CD04, 0x0802B3E8].

## 2.9 Limits (this model: `HDS2202S_LS`, no `E`, `U` or `-5`)

| parameter | limit | evidence |
|---|---|---|
| frequency, all waveforms | >= 0.1 Hz (1e5 uHz) | code 0x08016118, 0x0801FB50 |
| sine | <= **25 MHz** (`FUN_08041884`: 1e12 uHz x 25; 30 MHz on `E`/`U` models, 10 MHz on `-5` models) | code |
| square | <= **5 MHz** (`FUN_08041DD8`; 6 MHz on `E`, 2 MHz on `-5`) | code |
| pulse, arbitrary | <= **5 MHz** | code 0x08016118, 0x08010130 |
| ramp | <= **1 MHz** | code |
| on waveform change | frequency clamped to the new waveform's maximum | code 0x08010130 |
| amplitude | >= max(10, 20k) mVpp and A + 2\|O\| <= 5000k mVpp, i.e. peaks within +-2.5 V x k. Into High Z: 20 mVpp-5 Vpp; into 50 ohm: 10 mVpp-2.5 Vpp | code 0x08016ED0 case 2, 0x0803EC00 |
| amplitude and offset step | quantised to 10 mV | code 0x0803EC00 |
| pulse width | 40 ns <= W <= P - 40 ns; duty 1..999 permille; at f >= 1 MHz duty is forced to 50 % | code 0x080220E8 |
| pulse rise/fall | minimum max(8 ns, P/10240); maximum about 0.625 x min(W, P-W) | code 0x08018330, 0x080183B0 |
| ramp symmetry | knob 0..1000 permille; table clamps to 1..999 | code 0x08016ED0 case 7, 0x08015678 |
| on violation | value rejected, 50 ms beep. No popup and no "Limit Reached" | code 0x08016AE8 |

Factory defaults (`FUN_0802A37C`, also run by Default setting): sine, 1 kHz, 1000 mVpp, 0 V, High Z,
load 50 ohm, width 500 us, rise/fall 1953 ns, output off. The duty is set to 5000, which looks like
a firmware slip; it is clamped later [code].

## 2.10 UI and SCPI

- **Menu 9**, page 0 [code 0x08029010]:
  - F1 cycles the waveform 0..4;
  - F2 toggles the selected field's alternative: freq/period, amplitude/high, offset/low,
    width/duty, rise/fall;
  - F3/F4 move between fields.
- Page 1: arbitrary waveform selection.
- The knob or arrow keys in generator mode call `FUN_08016ED0(+-1)` with the parameter id
  `DAT_2000F9D0` [code 0x08019460]:
  0 freq, 1 period, 2 amplitude, 3 high, 4 offset, 5 low, 6 square duty (unreachable),
  7 symmetry, 8 width, 9 duty, 10 rise, 11 fall, 12 arbitrary select, 13 load.
- SCPI (`FUN_0801D7B8`): `:FUNCtion <SINe|SQUare|RAMP|PULSe|AMPalt..SINC>`, with sub-nodes
  `:FREQuency`, `:PERiod`, `:AMPLitude`, `:OFFSet`, `:HIGHt`, `:LOW`, `:SYMMetry`, `:WIDTh`,
  `:DTYCycle`, `:RISing`, `:FALing`, `:LOAD`; plus `:CHANnel ON|OFF`.
  - Setters store the value, then validate it through `FUN_08016ED0(0)` and restore the old value
    on failure [code 0x0802B5F4, 0x0802B950].
  - Queries return SI values printed with `%e`.

## 2.11 Generator calibration (factory; document only)

**Manual: menu 10.** It is only reachable in factory mode (`DAT_200004F8` = 1, set by
`:PRACTISE:DMMCAL ON`); the mode key then toggles between menu 9 and menu 10 [code 0x0802A5D8].
Labels (`menu10_sub0_key` 0x0802865C; strings near 0x08028DD7):

| label | adjusts | notes |
|---|---|---|
| `amp-%d` | 0x5B point codes (sets the amplitude to each point in turn) | |
| `off-%d` | offset codes C0/C1 (amplitude 20 mVpp, offset P0/P1) | |
| `ref-%d` | 0x54 range codes | |
| `squ-slope` | square edge N | |
| `bw-1M` ... `bw-30M` | flatness points (sets the test frequency) | |

The knob adds `step x DAT_2000032A` [code 0x0802A0CC].

**Automatic, over USB with a PC and an external meter** [code 0x08012D78, 0x0802FBA0, 0x0800F00C]:
1. The PC sends `STARTCLCS`.
2. The scope answers `$CLCSTART#` (on USB) and runs the routine for the current mode.
3. In generator mode (`FUN_0800F00C`):
   - square, 1 kHz preset (`FUN_08029F88`);
   - 4 amplitude points: `VAC\n`, then `MEAS?\n` repeatedly, adjusting the code within 500..60000;
   - 2 offset points: `VDC\n`, codes within 4000..10000.
4. The scope sends `$CLCEND#`, then saves the factory block (`FUN_08040730`) and beeps twice.

PC answers: `STARTCLCT` = go, `STARTCLCG..#` / `CLCG..#` = acknowledge (with a checksum),
`DMM<value>` = the reading.

---

# Part 3: Where the calibration constants live

All of them sit in the **factory block, RAM 0x20001E50-0x200024C3 (0x674 bytes)**. This is the tail
of the settings struct 0x20001C60, which is 0x868 bytes plus a checksum and is saved as
`1:/system/table.bin`, 0x86C bytes [code 0x08040138, 0x08047480].

Layout and this unit's values [code for the meaning, backup for the values]:

| RAM | content | this unit |
|---|---|---|
| 0x20001E50 | hardware id string | "HDS200 F3A41-" |
| 0x20001E66 | firmware version | "V2.5.1" (only bytes that changed between the V2.3.0 and V2.5.1 backups) |
| 0x20001E78 | serial | "12345678" |
| 0x20001E8C | internal model; drives every `_LS`/`S`/`E`/`U`/`-5` check | "HDS2202S_LS" |
| 0x20001EA0 / 0x20001EB4 | display model / vendor | "HDS2202S" / "OWON" |
| 0x20001ECE | flatness model flag | 1 |
| 0x20001F18.. | languages enabled | 8 x 1 |
| 0x20002038 | LCD register 0x1E | 0x70 |
| 0x2000203A | ADC capture delay (FPGA 0xD0) | 6 |
| 0x2000203C..0x20002049 | AWG flatness bw-30M, bw-1M..bw-25M (s16) | see 2.6 |
| 0x200022BA | AWG range count | 2 |
| 0x200022BC | 0x54 range codes u16[5] | 7800, 2700 |
| 0x200022C6 | AWG amplitude points {mVpp, code} x 10 | see 2.6 |
| 0x200022F0..FF | AWG offset P0, C0, P1, C1 (s32) | -1000, 7807, 1000, 4698 |
| 0x20002304 | square edge N | 1800 |
| 0x200024BC | DMM capacitance zero offset (x1e-4 nF) | 130 |

Not in this block:
- the DMM chip's own calibration, which lives in the K24C08 and is never read by the MCU
  [inferred];
- the scope's per-channel and timebase calibration (other settings fields; out of scope here).

**Load at boot** [code 0x0803F250]:
1. Read `1:/system/table.bin` (`FUN_08040138`, checksum `FUN_08015C14`).
2. If it is valid **and** the factory-dirty flag `DAT_200019EC` = 0, use it. This includes its copy
   of the factory block.
3. Otherwise (missing or corrupt, dirty flag set, or `DAT_200000C8` = 0x359, a key-scan value
   from the SysTick task, probably a key held at power-on [inferred]), `FUN_080388BC` ->
   `FUN_0801C080` copies **0x674 bytes from flash 0x0807D800** into 0x20001E50, loads defaults for
   the rest, clears the flag and rewrites the 0x0807D000 block.

**Save** `FUN_08040730` [code]:
1. Set `DAT_200019EC` = 1.
2. Rewrite the 12-byte 0x0807D000 block. Its layout: 0x200019E8 checksum, 0x200019EC dirty flag,
   0x200019F0 upgrade flag. This unit: `c108e555 00000000 00000000` [backup].
3. Erase 0x0807D800-0x0807FFFF and program it from RAM 0x20001E50.
   - `FUN_0804069C` **ignores the 0x674 length** and copies the whole 10 KB, so the flash after
     0x0807DE74 holds unrelated RAM. Only the first 0x674 bytes are ever read back.
   - Because the dirty flag is set, the next boot reloads the block from flash, not from table.bin.

---

# Part 4: Open questions

1. **DMM chip identity.** It is a 48-pin, 20000-count chip; the 24000-count tables are used for
   `U` models. It has a UART key interface and its own 24C08. The debug field `range_12p66` hints at
   a "...12P66" part. Datasheet byte meanings (0x00/01/02/03/06/CC/EE/BB) are inferred from use.
2. Exact frame length: is `b8` a checksum, and are frames even-length? The two-byte `f `/`\r\n`
   window only works with even alignment. A logic-analyser capture of PA3 would settle it.
3. GPIO -> relay/chip-pin mapping, the meaning of 0xAA bit1, and what unused configs 4 and 7 (and
   chip codes 9 uA and 0xC) would select.
4. Why the firmware forces the chip out of range 0 in the mV and mA functions.
5. What FPGA modes 2 (ramp) and 3 (pulse) change compared with table mode 0. Confirm the square
   plateau model (hold counters 0x85/0x88, edges from the table) with the scope.
6. Whether 0x54 on the LS board is an attenuator/reference DAC (the values look like DAC codes) or
   a relay word.
7. Whether `1:/system/table.bin` on the drive holds the same calibration copy as flash 0x0807D800.
   It wins at boot unless the dirty flag is set.
8. Exact ExpFall/ExpRise/Gauss formulas (pow arguments lost in the decompile; recoverable from the
   disassembly if needed).
9. Square duty (+0x68, 20-80 %) is validated but never applied. Is it dead UI or a missing feature?
