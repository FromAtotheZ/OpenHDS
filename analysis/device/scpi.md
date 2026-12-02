# HDS2202S (app V2.5.1) — SCPI remote-control reference

Static analysis of `extracted/mcu_app.bin` (base 0x0800C800) and `analysis/mcu_app_decomp.c`.
Initial RAM values are from `extracted/sram_init.bin`. Nothing here was run on the device.

**Evidence labels**
- **code @ADDR**: read directly from the handler or function at that address.
- **inferred**: deduced from code context or naming, not proven.
- **obs**: seen on the device earlier, as recorded in `analysis/NOTES.md`. The label only says where the fact came from; nothing new was run.

Handler addresses are function entry points (even). The tree stores them with bit 0 set (Thumb).
In the decompile, many handlers are named `scpi_*` or `cb_*`. These names are not unique: there are, for example, four functions called `scpi_SCALe`. Always use the address.

---

## 1. Transport and parser

### 1.1 USB link
- Device `5345:1234` (HID/SCPI identity). Bulk OUT EP 0x01, bulk IN EP 0x81, 64-byte packets. **obs**
- USB OUT callback `FUN_080301E4`: it NUL-terminates the received packet in `0x2000E881`, then passes it to two
  functions in turn. **code @0x080301E4**
  1. `FUN_08012D78`, a raw pre-filter for the factory calibration protocol. Packets that start with `STARTCLCS`,
     `STARTCLCG` or `CLCG`, or start with `DMM`, are consumed or flagged here (see §4).
     **code @0x08012D78**
  2. `FUN_0801D644`, the command splitter. It does not run when the pre-filter returned 1.
- Splitter `FUN_0801D644` **code @0x0801D644**:
  - `\r`, `\n`, `\0` and `;` end a command. One packet can carry several commands, and a terminator is
    optional ("no terminator" works because the end of the packet also ends the command).
  - **`#` anywhere in a packet switches the link into binary download mode** (see §4 and §6). Never send `#`.
  - While download mode is active (`DAT_2000E848 == 1`), every OUT packet is appended to the download buffer and none reach the
    parser.
  - Bug: when an unterminated command follows another one in the same packet, the final NUL is written at the
    wrong offset (`pcVar2[iVar1]`). Send one command per packet, or end every command with `\n`. **code**
- USART0 is a second input. Its IRQ handler `@0x08021C84` collects bytes until CR/LF/`;`/control character and queues
  them with source 0. Replies go out through `FUN_08021F08` on USART0, with `\n` sent as `\r\n`. The pins and whether this port is wired
  are unknown. **code / inferred**

### 1.2 Command queue
- `FUN_08015438`: accepts a command only if it is **3–35 characters** long and its first character is ≥ 0x20. It copies the command into
  one of **10 slots** of 44 bytes at `0x20000834` (text, length at +0x23, source at +0x24, ready flag at +0x28).
  **If the slot at the write index is still busy, the command is silently dropped.** **code @0x08015438**
- Main loop → `FUN_0801C4AC`: each pass processes every ready slot **in slot order 0..9, not arrival order**.
  When the write index wraps (for example slots 8, 9, 0, 1 are pending), the commands run out of order.
  **code @0x0801C4AC**
- Practical rule: send one command, wait for the reply (for queries) or at least one main-loop pass (≥10 ms has
  been sufficient, **obs**), then send the next.

### 1.3 Lexer and parser
Per slot: `FUN_0801D600` → `FUN_0801E538` → `FUN_0801D57C` → `FUN_0801E354`. **code**
1. `FUN_0801D600`: every character must be in 0x20..0x7A. Otherwise status = 1 (no `{|}~`, no UTF-8 `µ`).
2. `FUN_0801E538`:
   - The exact string `end` (case-sensitive) is a hidden command. It replies with the model string `DAT_20001E8C`.
   - `*xxx`: only the **3 characters after `*`** are compared, against `IDN`, `RST`, `ODN` (table 0x080475B8;
     `STARTDEBUGTXT` is listed there but cannot match). So `*IDN`, `*IDN?` and `*IDNxyz` behave the same.
     Anything else gives status 2.
   - Otherwise the command must start with `:`. Each segment is `:TOKEN`. Tokens are copied by `FUN_08016698` and may
     contain only `A–Z a–z 1 2 3` (so `CH1`/`CH2` work, `CH4` cannot). Only the first 13 characters are kept.
     At most 6 levels.
   - After the last token: `?` makes it a query (text after `? ` is copied as an argument but no query uses it). A space
     followed by a **non-empty** argument makes it a set. **A set command with no argument is a syntax error
     (status 2), so setters that take no argument still need a dummy one (for example `:AUToseton 1`).**
3. `FUN_0801D57C`: if token 0 matches `INTernal` (table 0x080475CC), the command goes to the hidden handler
   `FUN_0801E424` (§4). Otherwise it is dispatched through the tree (`FUN_08019F80`).
4. `FUN_08019F80`: walks the tree level by level (`FUN_08012F1C`, children are a linked list). When the path is
   consumed:
   - set: `status = setter(arg)`
   - query: `p = query()`. If `p != NULL`, it is copied into the reply buffer `0x20000B18`.
   - **There is no NULL check on the handler.** See §1.6.
5. `FUN_0801E354`: a non-zero status is pushed into a 16-entry error FIFO (`0x20000C1A`, count `0x20000C2A`) that
   **no command reads**. If the reply buffer is non-empty, `\n` is appended and it is sent (`FUN_0801E6A4`; source 1 =
   USB through `FUN_08030420`).

### 1.4 Name and keyword matching
- Node names: `FUN_0801FEF8`. Keyword arguments: `FUN_0801FE10`, with a table of string pointers ended by `"end"`, at most 50
  entries. **code**
- The input is upper-cased. It must equal either the **short form** or the **full long form**, both upper-cased:
  - short form = the pattern up to its first lower-case letter (`HORizontal` → `HOR`)
  - long form = the whole pattern upper-cased (`HORIZONTAL`)
  
  Intermediate abbreviations (`HORI`) fail. The first table entry that matches wins.
- Consequences (**code**):
  - Patterns that share a short form resolve to the first entry: `ST` → `STairD`, `BESS` → `BESSelJ`.
  - Node long forms are cut at 13 characters, and the token copier keeps only 13. So **`AUTOCALIBRATION` cannot match; only
    `AUT` reaches `:AUTocalibration`** (which is on the do-not-send list anyway).
  - Inputs ≥ 20 characters never match.

### 1.5 Replies and framing
- **Text replies**: the string followed by `\n`, sent in 64-byte IN packets. **code @0x0801E354, @0x08030420**
- **Binary replies** (`:DATa:WAVe:SCReen:*?`): the handler sends `u32 little-endian length` + payload itself and returns
  0, so no `\n` is added. **code @0x0801A4B4, @0x0801C380**
- Every 64-byte IN packet busy-waits for completion for up to 10^6 loop iterations (`FUN_080302AC`, which always
  returns 0). If the host does not read, the scope stalls for a while per packet and the data is lost.
  **code / inferred**
- A query returns nothing at all when its handler returns NULL. Examples: `:RUNNing?` in a race, `:SHUTdown:TIMe?` with an invalid
  stored value.

### 1.6 Status / return codes (never reported to the host)
| value | origin | meaning |
|---|---|---|
| 0 | setter | accepted. `FUN_080391BC` then asks for a menu redraw if a menu is open |
| 1 | lexer | illegal character, token nested > 7 levels, unknown or unsupported `:INTernal` sub-command, `:INTernal:TXT?` |
| 2 | parser | missing `:`, unknown node, extra path levels, no argument, > 6 levels, unknown `*` command |
| 3 | setter | usually "argument not in keyword list / out of range, nothing changed". **However**, these setters always return 3 even after acting: `:CHx:BANDwidth`, `:CHx:COUPling`, `:CHx:PROBe`, `:CHx:PROBe:UNIT`, `:MEASurement:DISPlay`, `:CHANnel`, `:Selfcorrec` |
| 4 | setter | value refused, or changed by clamping (channel display refused, offset clamped, timebase refused while stopped, depth while stopped, invalid brightness/shutdown value, …) |
| other | setter | incidental. For example `:PRACTISE:KEYSET` returns the key code, and `:DISPlay:MENutime`/`BACKlighttime` return the parsed number on a mismatch |

**code** (`FUN_0801E354` writes the FIFO; there are no other readers of `0x20000C1A`). The only way to check a setting is to
query it back.

### 1.7 Fatal: NULL handlers (HardFault → scope powers off)
`FUN_08019F80` calls the handler pointer with no check. A **query on a set-only node**, a **set on a query-only node**,
or **either on a pure branch node** calls address 0. That is a Thumb-state fault → HardFault, whose handler `@0x080167BC` is
`b .`. The watchdog then resets the MCU, and on this unit a system reset drops the PA1 power latch, so the scope switches off (NOTES).
**code**. This explains the old `:MEAS?` crash: `MEAS` is the short form of `MEASurement`, a branch with no query
handler.

Nodes with **no setter** (never send them with an argument):
- `:CH1`, `:CH2`, `:HORizontal`, `:ACQuire`, `:DATa`, `:DATa:WAVe`, all of `:DATa:WAVe:SCReen…`, `:TRIGger`, `:TRIGger:STATus`,
  `:TRIGger:SINGle`
- `:MEASurement`, `:MEASurement:CH1`, `:MEASurement:CH2` and every `:MEASurement:CHx:<item>`
- `:MODel`, `:SHUTdown`, `:DISPlay`, `:DMM:MEAS`, `:PRACTISE:KEY`, `:PRACTISE:CRC`, `:PRACTISE:TXT`, `:DOWNload`,
  `:DOWNload:STARt`

Nodes with **no query** (never send them with `?`):
- all the branches above
- `:SERial`, `:AUToseton`, `:Selfcorrec`, `:SECurity`, `:AUTocalibration`, `:VIDEO`, `:VOLFULL`,
  `:PRACTISE:KEYSET`, `:PRACTISE:ADCTest`, `:DOWNload:TXT`

---

## 2. Argument parsers

| parser | used by | behaviour | ev. |
|---|---|---|---|
| `FUN_0801FE10(arg, table)` | all keyword arguments | short/long-form match as in §1.4. Returns the index, or −1 | code |
| `FUN_0800CEB4` = `atoi` | KEYSET, BNESS, LANGE, brightness, times, LOAD | base-10 integer; trailing text ignored | code |
| `FUN_08024BA0` = `atof` | offsets, PROBe ratio, DTYCycle, SYMMetry | plain floating point | code |
| `FUN_08042578` | `:CHx:SCALe`, `:TRIGger:…:LEVel` | `atof`, then searches the argument for the **first** character from `p n u m k M G` (table 0x08048960) and scales by 1e-12…1e9. Unit letters (`V`) are ignored. `u` = micro | code |
| timebase rebuild (in `@0x0801AAA4`) | `:HORizontal:SCALe` | see §3.2 | code |
| generator parsers (`FUN_08019F08` + suffix checks) | `:FUNCtion:*` | an `e`/`E` anywhere → `sscanf "%lf"` in base units (Hz, s, V) and **any suffix is ignored**. Otherwise the unit is read from a **fixed position from the end** (see §3.7) | code |
| measurement normaliser `FUN_0802F368` | `:MEASurement:CHx:*?` | takes the on-screen text (`Vpp=1.23V`, `F=1.000kHz`, `T=12.0us`), drops everything up to `=`/`<`/`>`, applies the first SI prefix found (`pnumkMG`), and prints `%.4e` in base units. A `<` or `>` prefix is kept (`<1.0000e-03`). Texts like `  ?` or `OFF` become `0.0000e+00` | code |

---

## 3. Command reference

Tree built by `FUN_0801D7B8` through `FUN_08028474(parent, name, setter, query)`. The node record (16 bytes at `0x20000D6C + 16·n`)
holds: name, query, setter, child list. Columns:
- **Set** / **Query**: handler addresses
- **Args**: accepted arguments
- **Effect**: variables and FPGA registers, as in `analysis/fpga_map.md`
- **Reply**: query response
- **Ev.**: evidence label

Short form = the upper-case part of each name.

### 3.1 Channels `:CH1` / `:CH2` (branch only)
In each row, the CH2 address follows the slash.

| Command | Set | Query | Args | Effect | Reply | Ev. |
|---|---|---|---|---|---|---|
| `:CHx:DISPlay` | 0x0801A050 / 0x0801A238 | 0x0801A564 / 0x0801A668 | `OFF`\|`ON` (0x0804759C) | `DAT_20001C70`/`1CA0`, then `FUN_08012B38`. **Refused (status 4)** in XY mode (popup 0x14), or when stopped and the channel has no captured data (popup 0x10). Turning a channel off grounds its input relay (0x29) and clears its bit in 0x27. 0xAE/0x7F hold for 400 ms | `OFF`/`ON` | code; regs L |
| `:CHx:COUPling` | 0x0801A02C / 0x0801A214 | 0x0801A550 / 0x0801A654 | `DC`\|`AC`\|`GND` (0x080475A8) | `DAT_20001C78`/`1CA8`, then `FUN_08023344` (relays 0x29 and the ADC word 0xFE/0xFF) | `DC`/`AC`/`GND` | code; regs L |
| `:CHx:BANDwidth` | 0x0801A008 / 0x0801A1F0 | 0x0801A53C / 0x0801A640 | `OFF`\|`ON` | `DAT_20001C7C`/`1CAC`. FPGA 0x2E written as `~mask` on `_LS` boards (active-low, so ON = 20 MHz limit). Ignored on models whose name has `-`/`5` at positions 4/6 (`FUN_08016CF0`) | `OFF`/`ON` | code @0x0802ECEC |
| `:CHx:PROBe` | 0x0801A0E4 / 0x0801A2CC | 0x0801A5CC / 0x0801A6D4 | **UNIT V:** `1X`\|`10X`\|`100X`\|`1000X`\|`10000X` (0x08047EA0). **UNIT A:** a number, clamped to 1e-5…1e5 | V mode: index → `DAT_20001C80`/`1CB0` and `DAT_20001C84` = 1/factor, then the tip V/div `DAT_20001C88` is recomputed and the display redrawn (`FUN_0802ED9C`). A mode: `DAT_20001C84` = number (sensitivity, V/A, **inferred**). No FPGA write (**inferred**) | `10X` etc. In A mode, the ratio string at `0x2000E854 + 15·ch` | code |
| `:CHx:PROBe:UNIT` | 0x0801A1AC / 0x0801A394 | 0x0801A5F4 / 0x0801A6FC | first character `V` (**upper-case only**) = voltage; **anything else = current** | `DAT_20001C99`/`1CC9` | `V`/`A` | code |
| `:CHx:SCALe` | 0x0801A1D8 / 0x0801A3C0 | 0x0801A610 / 0x0801A718 | V/div **at the probe tip**, with SI prefix (`1V`, `200mV`, `0.5`). **Rounded up** to the next step of 10m 20m 50m 100m 200m 500m 1 2 5 10 V × probe factor. Index range `DAT_200001C8..C9` = 4..13, otherwise status 3 (so 5 mV is refused) | `FUN_0801A3D8` → `FUN_08023A2C`: index `DAT_20001C90`, tip V/div (double) `DAT_20001C88`. FPGA 0x58 gain, 0x2A, ADC gain words 0xFE/0xFF, position DAC 0x50/0x51, hold 0xAE/0x7F; the offset is re-clamped (`FUN_0803E3F4`). **On a channel that is OFF the index is first set to 0 and nothing is applied (bug)**, see §6 | `printf("%.le")` of the tip V/div. One significant digit: `1e+00`, `2e-01`, `5e-02` | code |
| `:CHx:OFFSet` | 0x0801A088 / 0x0801A270 | 0x0801A578 / 0x0801A680 | float, **in divisions** | `DAT_20001C74`/`1CA4` = (int)(arg·25) counts (truncated toward 0). `FUN_080126F0` clamps to ± a V/div-dependent limit (`DAT_20001C58[ch]·25`); status 4 if clamped. Position DAC 0x50/0x51, zero line 0x37/0x38. If the channel is OFF, the value is stored but not applied (popup) | `%.2f` divisions (`2.00`) | code; regs L; `:CH1:OFFSet 1` → zero 25 obs |

### 3.2 Horizontal `:HORizontal`
| Command | Set | Query | Args | Effect | Reply | Ev. |
|---|---|---|---|---|---|---|
| `:HORizontal:SCALe` | 0x0801AAA4 | 0x0801A814 | Timebase. The setter keeps the **leading digits** and **all lower-case letters**, then rebuilds `"%d.0%s"` (n < 10) or `"%d%s"`. The result must match the list below exactly (long form) | `DAT_20001D20` = index into the RAM table `0x20001B48` built by `FUN_08020784`. Apply `FUN_08020610`: while running, clamp to [`DAT_20000108`, `DAT_2000012C`] = [0, 36]; while stopped, only zooms the stored record allows (otherwise popup, old value kept, status 4). Index ≥ `DAT_20000120` = 24 (100 ms/div) with AUTo sweep = roll mode (`FUN_08040A3C`, FPGA 0x26). FPGA 0x12/0x13, 0x14, 0x15–0x18, 0x1A, 0x1C–0x25, 0x60/0x61 | seconds, `"%.0le"`: `2e-05` (20 µs), `1e-03`, `5e+00` | code; regs L |
| `:HORizontal:OFFSet` | 0x0801A9FC | 0x0801A780 | float, **in divisions** (post-trigger delay, positive = later) | `DAT_20001D10` = (int)(arg·25). `FUN_080167C0` clamps to limits from the depth and sample rate (running) or to the stored record (stopped); status 4 if clamped. In roll mode it is forced to 50 (2 div). FPGA 0x15/0x17 pre/post-trigger counts, readout window | `%.2f` divisions | code; `10` → HOFFSET 250 obs |
| `:HORizontal:COUNter` | 0x0801A9C4 | 0x0801A748 | `OFF`\|`ON` | `DAT_20001D38` (on-screen frequency counter), redraw flag | `OFF`, or the **raw** counter text for the trigger source from `FUN_08012FE4` item 0xC: `1.000kHz`, `  ?`, `<2Hz` (not normalised) | code |
| `:HORizontal:REFResh` | 0x0801AA5C | 0x0801A7D4 | first character `H`/`h` = HIGH, `L`/`l` = LOW, else status 4 | `DAT_20001D34`, FPGA 0x76 (1 = Low) via `FUN_0801E6EC` | `HIGH`/`LOW` | code |
| `:HORizontal:XY` | 0x0801AB80 | 0x0801A988 | `OFF`\|`ON` (bad keyword → 4) | `DAT_20001D30`; `FUN_080247B4`: ON forces both channels on and Run, and saves/hides the measurement panel. FPGA 0x2C | `ON`/`OFF` | code |

Timebase list on this model (`MODEL` = `HDS2202S_LS`; characters 4–5 = `20` → `FUN_08016CC0` true): **code @0x08020784**
`1.0ns 2.0ns 5.0ns 10ns 20ns 50ns 100ns 200ns 500ns 1.0us 2.0us 5.0us 10us 20us 50us 100us 200us 500us
1.0ms 2.0ms 5.0ms 10ms 20ms 50ms 100ms 200ms 500ms 1.0s 2.0s 5.0s 10s 20s 50s 100s 200s 500s 1000s`
(indices 0–36; the autoset default index `DAT_2000011A` = 18 = 1.0ms).

### 3.3 Acquisition `:ACQuire`
| Command | Set | Query | Args | Effect | Reply | Ev. |
|---|---|---|---|---|---|---|
| `:ACQuire:MODe` | 0x0801C684 | 0x0801C410 | `SAMPle`\|`PEAK` (0x08047D7C) | `DAT_20001D08`, FPGA 0x2B (peak detect) via `FUN_0800EB0C` | `SAMPle`/`PEAK` | code |
| `:ACQuire:DEPMem` | 0x0801C658 | 0x0801C3F8 | `4K`\|`8K` (0x08047D88) | `DAT_20001D09` (depth 4000/8000, table 0x08047B48), FPGA 0x1A via `FUN_080421DC`. **Refused while stopped** (popup 0x10, status 4) | `4K`/`8K` | code @0x0800EA4C; obs |

### 3.4 Waveform data `:DATa:WAVe:SCReen`
| Command | Query | Reply | Ev. |
|---|---|---|---|
| `:DATa:WAVe:SCReen?` | 0x0801A4B4 | same as `:CH1?` | code |
| `:DATa:WAVe:SCReen:CH1?` | 0x0801A4B4 | `u32 N` + N **signed 8-bit** samples. N = `FUN_0803B288(DAT_20001BE0)`: 300 if the samples-per-point factor is < 2.0, else 600. Read by `read_samples(ch, N, buf1+4)` (`FUN_080400B0`: FPGA 0x3A/0x3B/FIFO 0x4B or 0x4C/0x4D). 25 counts per division, zero at the channel OFFSET. At most timebases it is 300 (max, min) pairs (obs) | code; obs |
| `:DATa:WAVe:SCReen:CH2?` | 0x0801A4F8 | same, channel 2 | code |
| `:DATa:WAVe:SCReen:HEAD?` | 0x0801C380 | `u32 L` + L bytes of JSON (§5) | code |

There is no deep-memory export command; `:DATa:WAVe` has only `SCReen`. **code**

### 3.5 Trigger `:TRIGger`
| Command | Set | Query | Args | Effect | Reply | Ev. |
|---|---|---|---|---|---|---|
| `:TRIGger:STATus?` | — | 0x0801C480 | — | `FUN_080217B0(1)` → `DAT_20000190` | `AUTo` (0), `TRIG` (1), `STOP` (2), `SCAN` (3, roll), `READy` (4/5); table 0x08047550 | code |
| `:TRIGger:EDGe` (also `:TRIGger:SINGle:EDGe`) | 0x0801C79C | 0x0801C450 | `RISe`\|`FALL` (0x08047574) | `DAT_20001CD2`, then `FUN_08042C5C` → FPGA 0x31 bits 0–7 (bit0 = falling) | `RISe`/`FALL` | code |
| `:TRIGger:EDGe:LEVel` (also `:TRIGger:SINGle:EDGe:LEVel`) | 0x0801C700 | 0x0801C448 | volts at the tip, SI prefix (`0.8V`, `800mV`) | counts = V·25 / (tip V/div) + zero offset of the source channel → `FUN_08021654`: stored per **[source][coupling]** (`DAT_20001CD4`) and **clamped to ±4 div around screen centre**. FPGA thresholds CH1 0x33/0x34, CH2 0x35/0x36 (`FUN_08021468`) | `FUN_0803B474` text: `1.20 V`, `800mV`, `-1.20 V` (unit `V` or `A`) | code; regs L |
| `:TRIGger:SOURce` (also under `EDGe` and `SINGle:EDGe`) | 0x0801C7CC | 0x0801C468 | `CH1`\|`CH2` (0x08047568) | `DAT_20001CD0`, FPGA 0x31 bit 14 | `CH1`/`CH2` | code |
| `:TRIGger:COUPling` | 0x0801C6C0 | 0x0801C430 | `DC`\|`AC` (0x08047580) | `DAT_20001CD1`, FPGA 0x2F, thresholds re-applied | `DC`/`AC` | code |
| `:TRIGger:SWEep` | 0x0801C800 | 0x0801C494 | `AUTo`\|`NORMal`\|`SINGle` (0x0804758C) | `DAT_20001CD3`; FPGA 0x31 bits 12–13 (bit12 Normal, bit13 Single). Then `FUN_08040598(1)` (FPGA 0x2D = 0, clears the STOP flag `DAT_20000158`) and `FUN_08040A3C` (roll on/off). **If SINGle and status ≠ READy → `FUN_08042520` (arm)**. Then `FUN_080421DC(0)` | `AUTo`/`NORMal`/`SINGle` | code |

`FUN_08042C5C` (code) packs FPGA register 0x31: bits 0–7 edge, bits 8–11 type (0 = edge), bits 12–13 sweep, bits 14–16 source.
Register 0x2F = coupling.
`:TRIGger:SINGle` itself is a branch with only `EDGe`. **`:TRIGger:SINGle:SWEep` does not exist** (§6).

### 3.6 Measurements `:MEASurement`
| Command | Set | Query | Args / reply | Ev. |
|---|---|---|---|---|
| `:MEASurement:DISPlay` | 0x0803DA1C | 0x0803DA48 | `OFF`\|`ON` → `DAT_20001D54` (on-screen panel); refused in XY mode (popup 0x1D); always returns 3. Reply `OFF`/`ON` | code |
| `:MEASurement:CH1:<item>?` | — | see below | `FUN_08039674(ch, item)` text → `FUN_0802F368` → `%.4e` in V, A, s or Hz | code |

Each item calls `FUN_08039674` with the item number shown (formatter in brackets). The query address is CH1 / CH2.

| item | no. | query (CH1 / CH2) | on-screen text → reply |
|---|---|---|---|
| `FREQuency` | 0 | 0x0803D86C / 0x0803D98C | `F=1.000kHz` → `1.0000e+03` (`FUN_08012FE4`) |
| `PERiod` | 1 | 0x0803D8B4 / 0x0803D9D4 | `T=1.000ms` → `1.0000e-03` (`FUN_08013340`) |
| `VAMP` | 2 | 0x0803D8E4 / 0x0803DA04 | `Va=` amplitude, top−base (`FUN_080137F4`) |
| `MIN` | 3 | 0x0803D89C / 0x0803D9BC | `Mi=` |
| `MAX` | 4 | 0x0803D884 / 0x0803D9A4 | `Ma=` |
| `PKPK` | 5 | 0x0803D8CC / 0x0803D9EC | `Vpp=` |
| `AVERage` | 6 | 0x0803D854 / 0x0803D974 | `V=` (mean) |
| `RMS` | 7 | 0x0803D83C / 0x0803D95C | `Rms=` |
| `RTime` | 8 | 0x0803D824 / 0x0803D944 | `RT=` |
| `FTime` | 9 | 0x0803D7DC / 0x0803D8FC | `FT=` |
| `PWIDth` | 10 | 0x0803D80C / 0x0803D92C | `PW=` |
| `NWIDth` | 11 | 0x0803D7F4 / 0x0803D914 | `NW=` |

How the reply is formed (**code**):
- With a current probe the prefixes become `Ia=`, `Ipp=`, `I=`.
- Clipped values carry a `<` or `>` in front, for example `>1.2340e+00`.
- **A disabled channel (`OFF`) or no valid signal (`  ?`) both read `0.0000e+00`**, which cannot be told apart from a real zero.
- The FPGA sources of the values are listed in `fpga_map.md` (0x62–0x6B, 0xB0/0xB2, 0xD4–0xF7).

### 3.7 Signal generator `:FUNCtion`, `:CHANnel`
The parameter block is `*DAT_200007C4` (= `0x20001DD0`):

| field | offset | type and unit |
|---|---|---|
| frequency | +0x08 | double, µHz |
| period | +0x10 | double, ns |
| amplitude | +0x18 | int, mV |
| offset | +0x24 | int, mV |
| high | +0x28 | int, mV |
| low | +0x2C | int, mV |
| symmetry | +0x40 | int, ‰ |
| duty | +0x44 | int, ‰ |
| width | +0x48 | double, ns |
| rise | +0x50 | double, ns |
| fall | +0x58 | double, ns |
| load | +0x6C | int, Ω |

How a setter is applied (**code**):
1. Each setter writes the field and sets the edited-parameter index `DAT_2000F9D0`.
2. It then calls `FUN_08016ED0` (limit check per waveform). On failure the old value is restored silently.
3. `FUN_0801C11C` applies the result.

FPGA: 0x80–0x82 DDS increment, 0x83/0x84 table, 0x85–0x8E, 0x8B mode, 0x54/0x5B/0x56 range, amplitude and offset DACs
(fpga_map, L/S).

Unit parsing when there is no `e` in the argument (**code**):
- **frequency**: the 3rd character from the end selects the unit: `m`Hz, `u`/`U`Hz, `k`/`K`Hz, `M`Hz; anything else = Hz. For example `1kHz`, `2.5MHz`, `1000`.
- **times**: the 2nd character from the end: `n`s, `u`/`U`s, `m`s, `k`/`K`s; anything else = s.
- **voltages**: the 2nd character from the end: `m`V, `k`/`K`V; anything else = V.

| Command | Set | Query | Args | Effect / reply | Ev. |
|---|---|---|---|---|---|
| `:FUNCtion` | 0x0802C470 | 0x0802C440 | `SINe`\|`SQUare`\|`RAMP`\|`PULSe`\|`AMPalt`\|`ATTalt`\|`STairD`\|`STairUD`\|`STairUp`\|`BESSelJ`\|`BESSelY`\|`SINC` (RAM table 0x200007C8, strings at 0x0807C41C…) | waveform `DAT_20001DD0` (0–3) or arb `DAT_20001E41` (index − 4). `FUN_08013DF0` uploads the table and mode (0x8B, 0x83/0x84). **Always switches the output ON** (`DAT_20001E30` = 1, FPGA 0x90 = 1, 0xB8 = 0). Unknown keyword → 3. Switch cases for arb 8–15 exist but the table only has 12 names | code; obs |
| `:FUNCtion:FREQuency` | 0x0802B950 | 0x0802B104 | frequency | +0x08 (µHz). Reply `%e` Hz | code |
| `:FUNCtion:PERiod` | 0x0802BE98 | 0x0802B29C | time | +0x10 (ns). Reply `%e` s | code |
| `:FUNCtion:AMPLitude` | 0x0802B5F4 | 0x0802B014 | voltage | +0x18 (mV). Reply `%e` V | code |
| `:FUNCtion:OFFSet` | 0x0802BD58 | 0x0802B234 | voltage | +0x24 (mV). Reply `%e` V | code |
| `:FUNCtion:HIGHt` | 0x0802BAD8 | 0x0802B158 | voltage | +0x28 (mV). Reply `%e` V | code |
| `:FUNCtion:LOW` | 0x0802BC18 | 0x0802B1E8 | voltage | +0x2C (mV). Reply `%e` V | code |
| `:FUNCtion:SYMMetry` | 0x0802C1CC | 0x0802B344 | percent (`atof`) | +0x40 = %·10. Reply `%.1f` | code |
| `:FUNCtion:DTYCycle` | 0x0802B734 | 0x0802B060 | percent (`atof`) | +0x44 = %·10. Reply `%.3lf` | code |
| `:FUNCtion:WIDTh` | 0x0802C234 | 0x0802B394 | time | +0x48 (ns). Reply `%e` s | code |
| `:FUNCtion:RISing` | 0x0802C03C | 0x0802B2F0 | time | +0x50 (ns). Reply `%e` s. **Does not set `DAT_2000F9D0`**, so the limit check uses whichever parameter was edited last (**inferred** effect) | code |
| `:FUNCtion:FALing` | 0x0802B7B8 | 0x0802B0B0 | time | +0x58 (ns). Reply `%e` s | code |
| `:FUNCtion:LOAD` | 0x0802B3E8 | 0x0802B1A4 | `DEF`: sets 50 Ω, then exits with status 3 before rescaling or applying. `INF`: High-Z (`DAT_20001E34` = 1). `1..10000`: Ω | amplitude, offset, high and low are rescaled by the load ratio, then `FUN_0803EC00` applies. Reply `INF`, `DEF` (50 Ω) or `%d` | code |
| `:FUNCtion:BUZZer` | 0x0804148C | 0x0803B8A8 | `OFF`\|`ON` (0x08064C78) | key-click setting `DAT_20001DC3` (mirrored in `DAT_2000E831`). No FPGA write. Reply `OFF`/`ON` | code |
| `:CHANnel` | 0x0802C3D8 | 0x0802B280 | `OFF`\|`ON` | generator output: FPGA 0x90 = on, 0xB8 = 1 − on; `DAT_20001E30`. Always returns 3. Reply `OFF`/`ON` | code |

The generator commands also act outside generator mode: selecting a waveform turns the output on even in scope mode.
**code / inferred**

### 3.8 Device, display, run control
| Command | Set | Query | Args | Effect | Reply | Ev. |
|---|---|---|---|---|---|---|
| `:MODe` | 0x0801C520 | 0x0801C600 | `OSC`\|`DMM`\|`AG` (0x0804841C) | device mode `DAT_20001C60` (0 scope, 2 DMM, 1 generator). OSC: USART1 re-init, menu 1; on `_LS` boards the ADC is re-aligned (`FUN_080282B8`). DMM: DMM board power-up, menu 7. AG: only if the model has a generator (`FUN_08016D8C`), menu 9 | `OSC`/`DMM`/`AG` | code |
| `:MODel?` | — | 0x0801C428 | — | `DAT_20001E8C` from the factory block | `HDS2202S_LS` (obs via JSON) | code |
| `:AUToseton` | 0x0801C374 | — | any non-empty dummy argument | autoset `FUN_0802D510` (turns both channels on, searches V/div and timebase) | — | code |
| `:RUNNing` | 0x08041604 | 0x0803BD78 | `RUN`\|`STOP` (0x08047E88) | `FUN_08040598(0)`. STOP (only if running): FPGA 0x2D = 1. RUN (only if stopped): 0x2D = 0, `DAT_20000158` = 0, timebase re-applied; with SINGle sweep the status is set to READy (4). **No FPGA re-arm in this path** (see §6) | `RUN` if `DAT_20000158 == 0`, else `STOP` | code; obs |
| `:SHUTdown:TIMe` | 0x0804180C | 0x0803BED0 | `10`\|`30`\|`60` (minutes) or `UNLIMITED` (**upper-case**, substring match) | auto power-off `DAT_20001DC4`; other values → 4 | `10min`/`30min`/`60min`/`Unlimited` | code |
| `:DISPlay:BRIGhtness` | 0x080413C4 | 0x0803B738 | `10`,`20`,…,`100` | `DAT_20001DC0` = n/10 − 1. Other values → 4. The PWM (FPGA 0xAD) is written later by the UI (**inferred**; live trace showed 0xAD following it) | `10%`…`100%` | code |
| `:DISPlay:BACKlighttime` | 0x0804135C | 0x0803B6E8 | `30`\|`60`\|`120` (s) or `UNLIMITED` (upper-case) | `DAT_20001DC1` | `30s`/`60s`/`120s`/`Unlimited` | code |
| `:DISPlay:MENutime` | 0x080415A0 | 0x0803BAA0 | `5`\|`10`\|`20`\|`30`\|`60` (s) | `DAT_20001DC2` | `5s`…`60s` | code |
| `*IDN?` | — | `FUN_0801D708(0)` | — | `"%s,%s,%s,%s"` of manufacturer `0x20001EB4`, model `0x20001EA0`, serial `0x20001E78`, version `0x20001E64` (or `0x20001F83` if the flag `0x20001EC9` is set). All come from the factory block. The app image contains no `V2.5.1` string, so the version is factory text (**inferred**) | `OWON,HDS2202S,12345678,V2.3.0` (obs) | code |
| `*ODN?` | — | `FUN_0801D708(2)` | — | same, but with the full model `0x20001E8C` | `OWON,HDS2202S_LS,…` | code |
| `*RST` (also `*RST?`) | `FUN_08024B44` | — | — | **resets all scope settings to defaults** and goes to scope mode (`DAT_20001C60` = 0). Calibration untouched, no flash write; settings persist on the next normal settings save (**inferred**) | none | code |
| `end` | `FUN_0801D708(4)` | — | exact lower-case string | — | model string | code |

### 3.9 Multimeter `:DMM` (meaningful only in `:MODe DMM`)
The DMM is a separate MCU on USART1. `FUN_0801425C(n)` either selects a function (n = 0..7, `FUN_080141xx`) or sends key code
n − 8 to the DMM MCU (n = 8..14, `FUN_08021F5C`). The current function is `DAT_20001944`, named by table 0x0804845C: 1 ACV,
2 DCV, 3 DIODe, 4 CAPacitance, 5 RESistance, 6 ACA, 7 DCA, 8 CONTinuity. **code**

| Command | Set | Query | Args | Effect | Reply | Ev. |
|---|---|---|---|---|---|---|
| `:DMM`, `:DMM:CONFigure` | 0x0803661C | 0x08036664 | `RESistance`\|`DIODe`\|`CONTinuity`\|`CAPacitance` (0x08048448) | `FUN_08037000` / `FUN_080367EC` / `FUN_080366A4` / `FUN_080365A4`: function key 5, then key 8 / 6 presses until the wanted function | function name for 3/4/5/8, else `error` | code |
| `:DMM:CONFigure:VOLTage` | 0x08037090 | 0x08037100 | `DC`\|`AC` (0x08048484) | function 0, then key 8 toggles DC↔AC | `AC`/`DC` in a voltage function, else `error` | code |
| `:DMM:CONFigure:CURRent` | 0x0803674C | 0x080367BC | `DC`\|`AC` | function 2, then key 8 | `AC`/`DC` or `error` | code |
| `:DMM:REL` | 0x08036F40 | 0x08036FE0 | `ON`\|`OFF` (0x08048490, **ON is index 0**) | toggles relative mode (key 10) when the state differs (`DAT_20001965`) | `OFF`, or the reference value text `0x20002AC8` | code |
| `:DMM:RANGe` | 0x08036A38 | 0x08036E54 | `ON`\|`MV`\|`V`\|`MA`\|`A` (0x0804849C), or substrings `200mV`, `2V`, `20V`, `200V`, `1000V`, `200mA`, `10A` | sends key sequences: range key 0xE (600 ms), then 0xB × n steps; `MV`/`V`/`MA`/`A` switch the sub-range or input (**inferred** key meaning) | current range text (`200mV`, `2V`, …; tables 0x080484C0–0x080485AC) | code / inferred |
| `:DMM:AUTo` | 0x08036564 | 0x0803659C | `ON` → key 0xE; `OFF` → nothing (status 3) | auto range | current range text (same handler as `RANGe?`) | code |
| `:DMM:MEAS?` | — | 0x080368E0 | — | displayed reading `0x20002ABE` (`atof`), scaled by the unit index `DAT_2000194C` | `%.04e` in base units (V, A, Ω, F); `OL` → `0.0000e+00` (**inferred**) | code |
| `:DMM:HOLD` | 0x08036894 | 0x080368C4 | `OFF`\|`ON` (0x080484B4) | display hold `DAT_200003C9` | `OFF`/`ON` | code |

### 3.10 `:PRACTISE` (factory test branch) — safe parts only
| Command | Set | Query | Args | Effect | Reply | Ev. |
|---|---|---|---|---|---|---|
| `:PRACTISE:KEYSET` | 0x0803F5F8 | — | 0..18 | `DAT_20000500` = remote key press, used once by `key_task` `@0x080203BC`. Key codes: 1–4 soft keys, 5 mode, 6 Channel, 7 Acquire, 8 back, 9 System, 10 Save, 11–14 arrows, 15 Measure, 16 Auto, 17 Trigger, 18 Run/Stop. Returns the key code as status | — | code; codes obs/inferred |
| `:PRACTISE:BNESS` | 0x0803F5B0 | 0x0803BDB0 | 10..100 in steps of 10 | `DAT_20001DC0` and **immediate** backlight PWM: FPGA 0xAD = b·(b/10)+60 (`FUN_080329F0`) | `%d%%` | code |
| `:PRACTISE:LANGE` | 0x080416BC | 0x0803BE30 | 0..7 | UI language `DAT_20001C68`; skips languages disabled in the factory block (`0x20001F18`…) | `%d` | code |
| `:PRACTISE:BEEP` | 0x080417D0 | 0x0803BEA8 | `OFF`\|`ON` | **writes the buzzer register FPGA 0xAB directly: ON = continuous tone** until OFF | `OFF`/`ON` | code |
| `:PRACTISE` | 0x080417A4 | 0x0803BE8C | `OFF`\|`ON` | factory **key-test mode** `DAT_2000E830`. While ON, `key_task` sends every key, **including `KEYSET` codes**, to `FUN_0803F490`, which only sets bits in `DAT_2000E834`. The scope stops reacting to keys until `:PRACTISE OFF` | `OFF`/`ON` | code |
| `:PRACTISE:KEY?` | — | 0x0803BE08 | — | bit mask of keys pressed in key-test mode | `%d` | code |

---

## 4. DO NOT SEND — destructive, calibration or factory commands (documented from code only)

Never send any of these. The descriptions are for understanding only.

Background: the **factory block** is 0x674 bytes at RAM `0x20001E50`, stored in flash at `0x0807D800–0x0807FFFF`. It holds:
- the identity strings: `HDS200…` header, version, serial, model, IDN model, manufacturer
- the hardware-variant characters `0x20002037/38/39` (`U`/`Z`)
- ADC and LCD settings
- the zero-offset and gain calibration tables (`0x2000204A…`, `0x2000230A…`)

`FUN_08040730` writes it to flash. It first rewrites the 12-byte **system block** at `0x0807D000` (CRC word and the upgrade flag
`0x0807D008`) via `FUN_0804075C`, which erases that page. Then it erases and programs the factory area.

| Command | Handler | What it would do | Ev. |
|---|---|---|---|
| `:DOWNload:TXT` + binary block | set 0x0802021C; splitter 0x0801D644 | A packet `…:DOWNload:TXT #<n><len><data>` switches USB into download mode. The data goes **into the UI framebuffer** (`get_buffer(0)`, `FUN_08020064`); the text before `#` becomes `:DOWNload:TXT ON`. The setter waits up to about 5 s for `len` (≤ 2560) bytes, checks the `HDS200` header and that the serial and model are alphanumeric, then **replaces the whole factory block in RAM**. It replies `1` or `0`. A timer armed by the same packet then fires about 3 s later | code |
| that timer (also armed by `:DOWNload:STARt?`) | `FUN_08020134` (from display task `FUN_0801858C`) | **writes the factory block to flash** (`FUN_08040730`), then runs `FUN_080388BC`: **factory reset of user settings** (deletes `1:/system`, defaults) and rewrites the system block with a new firmware CRC. A wrong model string selects wrong hardware paths (`_LS`, `10`/`20` bandwidth variants, `U`/`Z` LCD/ADC) | code |
| `:DOWNload:STARt?` | query 0x08020048 | arms the timer above, replies `1`. About 3 s later: factory-block flash write and settings wipe | code |
| any packet containing `#` | 0x0801D644 | download mode (`DAT_2000E848` = 1): every later OUT packet is `memcpy`'d into the framebuffer at an advancing offset **with no bound check** (`FUN_08020080`). Unless a `:DOWNload:TXT` setter ends the mode, SCPI is dead and enough traffic overruns RAM, including the stack → crash | code |
| `:SECurity ON\|OFF` | set 0x0801C638 | rewrites the chip's protection settings: it can lock the debug port, and a later change erases the whole flash, bootloader included. **Never send it.** | code |
| `:Selfcorrec <x>` | set 0x0801ABB4 | self-calibration `FUN_0802D26C`: on both channels, for every V/div index 4..13, sets the offset to ±3 div and measures (`FUN_0800E3BC`). **Overwrites the zero-offset calibration tables** in the factory block (`0x2000204A/206A/208A/20AA`, plus `230C/232C` on other variants). Shows the FPGA progress bar, then `FUN_08030468` (settings reset, USB forced to HID). Made permanent at the next factory-block save. With a signal connected, the calibration is corrupted | code |
| `AUT <x>` (`:AUTocalibration`) | set 0x08041350 | same as `:Selfcorrec` (`FUN_0802D26C`). The long form cannot be matched (13-character limit) | code |
| `:PRACTISE:DMMCAL ON\|OFF` (and `?`, 0x0803BDEC) | set 0x08041644 | ON: DMM mode, menu 8; resets the DMM board (FPGA 0xAA pulses, `FUN_08019744`); sends DMM key 5 and byte 0xCC (**DMM calibration mode**, `FUN_0801501C`). OFF: back to scope mode, menu 5. The query only reads a flag | code |
| `:PRACTISE:ADCTest ON` | set 0x080414BC → `FUN_0802F7CC` | LS08D ADC interface-timing sweep: steps `DAT_2000203A` (ADC delay settings **in the factory block**), tests each value (`FUN_0803C1B4`), writes the chosen value back and re-initialises the clock (`FUN_0803CF60`). Changes the ADC calibration (permanent at the next factory save) | code |
| `:PRACTISE:CRC?` | query 0x0803BE60 | read-only: `CRC:%X` of `DAT_200019E8` (firmware checksum held in the system block, computed by `FUN_0802FEA4`). Harmless according to the code, but kept on this list as instructed | code |
| `:PRACTISE:TXT?` | query 0x0803B7AC | **writes the factory block to flash** (`FUN_08040730`), writes `1:/<last 8 characters of serial>.bin` to the drive, then streams `NAME.BIN,<size>` + the file over USB (using the framebuffer as buffer) and replies `TXT OK` | code |
| `:SERial <text>` | set 0x0801C6A8 | `strcpy` into the serial field (`0x20001E78`, 20 bytes) **with no length check**: more than 19 characters overwrite the model string `0x20001E8C`, which selects the hardware variant. Then **immediately writes the factory and system blocks to flash** | code |
| `:VIDEO RR,DDDD` | set 0x08040BD4 | raw LCD-controller register write through FPGA 0xFC/0xFD: `0x70rrrr` index, then `0x72dddd` data (2 hex digits register, 4 hex digits data). Other LCD variant: a 16-bit frame. Can blank or garble the LCD until power-cycle (**inferred**) | code |
| `:VOLFULL n,v` | set 0x08040C98 | `DAT_2000230A[n] = v`, where n is a single digit and v is a byte: a calibration table inside the factory block (offset 0x4BA). Permanent at the next factory save | code |
| `:INTernal:SOFTWARERESET <x>` (or `?`) | `FUN_0801E424` case 0xC → `FUN_08041958` | NVIC SYSRESETREQ → system reset → PA1 power latch drops → **scope switches off**; unsaved settings lost | code; PA1 behaviour obs |
| `:INTernal:COLOR:<n> <v>` | `FUN_0801E424` case 0x13 | writes FPGA register 0xBF+n (UI palette 0xC0–0xCC; n must use digits 1–3 only, so 1,2,3,11,12,13) with v: a chip register write. The other `:INTernal:*` keywords (table 0x08047618) do nothing or return status 1 | code |
| raw packet `STARTCLCS…` | `FUN_08012D78` → `FUN_0802FBA0` (main loop) | **factory calibration against an external calibrator**. In scope mode, `FUN_0803E894` exchanges `$CLC…#` messages, steps through all gains, then runs the self-calibration. In generator mode, `FUN_0800F00C`. Then **saves the factory block to flash** and beeps twice | code |
| raw packets `STARTCLCT`, `STARTCLCG…#`, `CLCG…#`, `DMM…` | `FUN_08012D78` | calibrator handshake replies: they set the calibration-step state `DAT_20000411` and copy calibrator readings into `0x20002ADF…`. Do not start any packet with these strings | code |

Caution, but not destructive:
- `*RST`: resets settings.
- `:PRACTISE ON`: disables all keys and `KEYSET`.
- `:PRACTISE:BEEP ON`: continuous buzzer.
- `:MODe`: switches the device mode.

---

## 5. `:DATa:WAVe:SCReen:HEAD?` JSON

How it is built (**code @0x0801C380**):
1. `FUN_0800FCAC` writes 23 values into 20-byte slots in scratch buffer 1.
2. `FUN_0801ABC0` replaces each `xxxxx` in the template at `0x0807736C` (pointer `DAT_20000300`) with the next slot, in order.
3. `FUN_0801BE64` appends the `Trig` object.
4. The result is framed as `u32 length` + JSON in buffer 2 (`0x2000C42E`, 650 bytes; a typical reply is ~590 bytes).

Example (reconstructed from the code paths, not captured):
```json
{"TIMEBASE":{"SCALE":"20us","HOFFSET":250},
 "SAMPLE":{"FULLSCREEN":600,"SLOWMOVE":-1,"DATALEN":600,"SAMPLERATE":"1GSa/s","TYPE":"SAMPle","DEPMEM":"4K"},
 "CHANNEL":[{"NAME":"CH1","DISPLAY":"ON","COUPLING":"DC","PROBE":"10X","SCALE":"100mV","OFFSET":50,"FREQUENCE":1000.00000},
            {"NAME":"CH2","DISPLAY":"ON","COUPLING":"DC","PROBE":"10X","SCALE":"100mV","OFFSET":-50,"FREQUENCE":0.00000}],
 "DATATYPE":"SCREEN","RUNSTATUS":"AUTo","IDN":"owon_v1.2","MODEL":"HDS2202S_LS",
 "Trig":{"Mode":"SINGle","Type":"Edge","Items":{"Channel":"CH1","Level":"1.20 V","Edge":"RISe","Coupling":"DC","Sweep":"AUTo"}}}
```
The real reply has no line breaks.

| Field | Slot | Source | Notes | Ev. |
|---|---|---|---|---|
| `TIMEBASE.SCALE` | 0x00 | `DAT_20001B48[DAT_20001D20]` | timebase text from §3.2 (`20us`, `1.0ms`) | code |
| `TIMEBASE.HOFFSET` | 0x14 | `DAT_20001D10` | horizontal offset in counts, 25 per division; 50 in roll mode | code; obs |
| `SAMPLE.FULLSCREEN` | 0x28 | `FUN_0803B288(DAT_20001BE0)` | 300 if samples/point < 2.0, else 600 | code |
| `SAMPLE.SLOWMOVE` | 0x3C | −1 unless roll mode (`DAT_20000130 == 1`); then `DAT_20000134` | roll progress, **inferred** | code |
| `SAMPLE.DATALEN` | 0x50 | same call as FULLSCREEN | equals N of `:CHx?` | code |
| `SAMPLE.SAMPLERATE` | 0x64 | table 0x08047D94`[DAT_20001BE8]` | `1GSa/s` … `0.025Sa/s` (44 entries) | code |
| `SAMPLE.TYPE` | 0x78 | `SAMPle`/`PEAK` `[DAT_20001D08]` | acquisition mode | code |
| `SAMPLE.DEPMEM` | 0x8C | `4K`/`8K` `[DAT_20001D09]` | memory depth | code |
| `CHANNEL[0].DISPLAY` / `[1]` | 0xA0 / 0x118 | `OFF`/`ON` `[DAT_20001C70 / 1CA0]` | | code |
| `.COUPLING` | 0xB4 / 0x12C | `DC`/`AC`/`GND` `[DAT_20001C78 / 1CA8]` | | code |
| `.PROBE` | 0xC8 / 0x140 | `1X`…`10000X` `[DAT_20001C80 / 1CB0]` | the X index, **even when the probe unit is A** | code |
| `.SCALE` | 0xDC / 0x154 | `FUN_08039B34(ch)` = `FUN_080371F8(DAT_20001C88)` + `V` or `A` | 3-digit SI text: `100mV`, `20.0mV`, `1.00 V` (space before the unit). By the code, `DAT_20001C88` = ADC V/div ÷ (1/probe) = **tip** V/div. NOTES recorded `100mV` with ×10 at 1 V/div; that contradicts this reading, so check it on the device with a 1X/10X pair | code; conflict with obs |
| `.OFFSET` | 0xF0 / 0x168 | `DAT_20001C74 / 1CA4` | zero line in counts (25 per division), integer | code; obs |
| `.FREQUENCE` | 0x104 / 0x17C | `FUN_0803A954(ch)`, `%.5f` Hz | from FPGA counter 0xD4/0xDE (`U` board) or 0x41–0x48. **While stopped, both channels return the same cached value** (`DAT_200002A8`). The CH1 slot is written twice (harmless) | code |
| `DATATYPE` | — | constant `"SCREEN"` | | code |
| `RUNSTATUS` | 0x190 | table 0x08047550`[FUN_080217B0(1)]` | `AUTo`/`TRIG`/`STOP`/`SCAN`/`READy` | code |
| `IDN` | 0x1A4 | constant `"owon_v1.2"` | protocol version, not `*IDN?` | code |
| `MODEL` | 0x1B8 | `DAT_20001E8C` | `HDS2202S_LS` | code; obs |
| `Trig.Mode` | — | constant `"SINGle"` | trigger *type family*, not the sweep | code @0x0801BE64 |
| `Trig.Type` | — | constant `"Edge"` | | code |
| `Trig.Items.Channel` | — | `CH1`/`CH2` `[DAT_20001CD0]` | | code @0x0801BF38 |
| `Trig.Items.Level` | — | `FUN_0803B474()` | same text as `:TRIGger:EDGe:LEVel?` | code |
| `Trig.Items.Edge` | — | `RISe`/`FALL` `[DAT_20001CD2]` | | code |
| `Trig.Items.Coupling` | — | `DC`/`AC` `[DAT_20001CD1]` | | code |
| `Trig.Items.Sweep` | — | `AUTo`/`NORMal`/`SINGle` `[DAT_20001CD3]` | inside `Items` | code |

---

## 6. Known pitfalls

1. **Querying a set-only node, setting a query-only node, or addressing a branch** (for example `:MEAS?`, `:TRIGger?`,
   `:SERial?`, `:CH1 ON`) jumps to address 0. The scope hangs, the watchdog resets it, and it switches off. **code @0x08019F80** (§1.7)
2. **Never put `#` in a packet**: it enters binary download mode, SCPI stops, and the RAM can be overrun. **code @0x0801D644**
   Do not start packets with `STARTCLC`, `CLCG` or `DMM`. **code @0x08012D78**
3. **Every setter needs a non-empty argument**: `:AUToseton` alone is a silent syntax error; use `:AUToseton 1`.
   **code @0x0801E538**
4. **No error reporting**: wrong commands are silently ignored. Verify by querying back. **code**
5. Each command must be 3–35 characters, ASCII 0x20–0x7A, and start with `:` (or `*`). Use the exact short or full long
   form (`:HORizontal` and `:HOR` work, `:HORI` does not). Node tokens may only contain the digits 1–3. **code**
6. Up to 10 commands are buffered; extras are dropped and, after a wrap, run out of order. Send one at a time and
   read every reply before the next query. ≥10 ms spacing has worked. **code @0x08015438, @0x0801C4AC; obs**
7. **Timebase**:
   - The unit must be **lower-case**. `20US`, `20` or `2MS` all lose their unit and match the `ns` entries (`20` → 20 ns/div, `2MS` → 2 ns/div).
   - Fractions are not possible: `0.5ms` becomes `0.0ms`, which is refused; use `500us`.
   - In V2.5.1 the setter turns `2ms` into `2.0ms`, so both forms are accepted. The NOTES rule "values < 10 need a
     decimal point" was found on the V2.3.0 firmware. Keep sending `2.0ms` to be safe.
   - While stopped, only zooms inside the captured record are accepted.
   
   **code @0x0801AAA4, @0x08020610**
8. **`:TRIGger:SINGle:SWEep` does not exist** (NOTES lists it). The sweep is `:TRIGger:SWEep AUTo|NORMal|SINGle`. Only
   `EDGe`, `EDGe:LEVel` and `EDGe:SOURce` exist under `SINGle`. **code @0x0801D7B8**
9. **`:RUNNing RUN` does not re-arm a finished single shot** (obs). The RUN path (`FUN_08040598(0)`) only clears 0x2D
   and the STOP flag and sets the status to READy; it never calls the arm routine `FUN_08042520`. Setting
   `:TRIGger:SWEep SINGle` does call it when the status is not READy, so on its own it is probably enough to re-arm
   (**inferred**). The tested recipe is `SWEep AUTo`, `RUN`, `SWEep SINGle`, `RUN` (obs).
10. **Selecting a generator waveform (`:FUNCtion <name>`) switches the generator output on** (FPGA 0x90 = 1, 0xB8 = 0), even
    in scope mode. **code @0x0802C470; obs**
11. `:ACQuire:DEPMem` is refused while stopped. **code @0x0800EA4C; obs**
12. `:CHx:SCALe` on a channel that is **OFF** zeroes the stored V/div index (an invalid 5 mV state) without applying it. Set
    V/div only on enabled channels. `:CHx:OFFSet` on an OFF channel stores the value without applying it.
    **code @0x08023A2C, @0x0801A088**
13. `:CHx:SCALe` takes **tip** V/div (it includes the probe factor) and rounds **up** to the next step; the valid range is
    10 mV–10 V × probe. The reply has one significant digit (`2e-01`). **code**
14. `:CHx:OFFSet` and `:HORizontal:OFFSet` are in **divisions** and truncated to 1/25 division. Clamping returns status 4
    silently. **code**
15. `:CHx:PROBe:UNIT v` (lower-case) selects **current** mode: only upper-case `V` means voltage. `UNLIMITED` in
    `:SHUTdown:TIMe` and `:DISPlay:BACKlighttime` must be upper-case. **code**
16. Measurements: a disabled channel and "no signal" both read `0.0000e+00`. Clipped values carry a `<` or `>` prefix.
    `:HORizontal:COUNter?` returns the raw display text (`1.000kHz`, `  ?`, `<2Hz`), not a number. **code**
17. The trigger level is clamped to ±4 div around screen centre, and is stored separately per source and per DC/AC
    coupling. Changing the coupling recalls the other level. **code @0x08021654**
18. Roll mode (≥ 100 ms/div with AUTo sweep) forces HOFFSET to 2 div and restores it when roll mode ends.
    **code @0x08040A3C**
19. `:CHx:DISPlay` and `:MEASurement:DISPlay` are refused in XY mode. `:HORizontal:XY ON` turns both channels on and
    starts acquisition. **code**
20. Out-of-range generator values are silently reverted (`FUN_08016ED0`). Frequency and time units are detected by
    character position, so `1k` is read as 1 Hz; use `1kHz`, `1000` or `1e3`. Any `e` in the argument switches to
    plain-number parsing and ignores the suffix. **code**
21. `:PRACTISE ON` blocks all keys, including `KEYSET`, until `:PRACTISE OFF`. `:PRACTISE:BEEP ON` leaves the buzzer
    sounding. **code**
22. Settings changed over SCPI are not saved immediately. `*RST` (also `*RST?`) resets every setting.
    **obs; code @0x08024B44**
23. The DMM commands drive the separate DMM MCU over USART1. Switch to `:MODe DMM` first (**inferred**). In `:DMM:REL`
    and `:DMM:AUTo`, `ON` is index 0 of the keyword list.
24. `*IDN?` reports the version stored in the factory block. It may differ from the running app (**inferred**). The
    JSON `IDN` is the constant `owon_v1.2`.

## 7. Open points to check on the device (read-only checks)
- Does the header `SCALE` show tip V/div or ADC V/div? The code says tip; NOTES says ADC. Compare 1X and 10X probe settings.
- Does `:TRIGger:SWEep SINGle` alone re-arm after a completed single shot?
- How long does one main-loop pass take, and so how many queued commands are safe?
