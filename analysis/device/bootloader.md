# HDS2202S bootloader (0x08000000–0x0800C7FF): static analysis

Image: `backups/mcu_20261030_024731/bootloader_0x08000000.bin` (51,200 B; CRC32 0x991670D5). It is byte-identical
in both full dumps (before and after the V2.5.1 install), so upgrades never touch it. Code and data end at
0x08008003; the rest up to 0x0800C7FF is 0xFF. Keil/armcc build (`main.c`, `bsp_iap.c`, `Flash.c`, `file.c`,
`diskio.c` + FatFs), 228 functions, 117 named.

Markers: **(code 0x…)** = read in the disassembly or decompile at that address. **(inferred)** = deduction
not directly visible in the code. **(dump)** = checked against the flash backups.

Reproduce: `ghidra_boot\run_ghidra_boot.bat` (new project `ghidra_boot/OWON_BOOT`; the app project in `ghidra/`
is not touched). It writes `analysis/device/bootloader_decomp.c` and `analysis/device/bootloader_functions.tsv`.
Names come from `ghidra_boot/boot_symbols.tsv`. The SRAM init image `ghidra_boot/boot_sram_init.bin` is the
decompressed RW region (region table 0x08007B8C: 0x08007BAC → 0x20000000, 0xCD4 B, `__decompress1`;
zero-init 0x20000CD4–0x2000FA68).

---------------------------------------------------------------------------------------------------------
## 0. Summary

* The bootloader validates the app only by its **initial-SP word**:
  `(*(u32*)0x0800C800 & 0x2FFE0000) == 0x20000000`. There is no CRC check. If the word is valid it jumps; if not,
  it idles forever with the screen dark (code 0x08000D78).
* It has **one way into an upgrade**: word **0x0807D008 == 1**. It **clears the flag in flash before it
  starts**, so an upgrade is one-shot and never retried (code 0x08004242–0x08004252).
* The upgrade reads `1:/Scope.upp` from the 8 MB SPI-flash FAT drive (its own FatFs + SPI0 driver). It
  decodes the file with the key string **"llp_owon"**, which is exactly `upp_tool.py`'s KEY with the sign
  flipped. Checks run in this order: magic, file CRC32, model string, version rule. Then it writes the
  sections: **FPGA → GD25Q16 over SPI1** (chip erase plus page program, no read-back), **TXT → device-info
  block**, **OS → 0x0800C800** (erase 0x0800C800–0x0807CFFF, word program, no read-back).
* **Progress is a plain text console** drawn on the LCD through the FPGA framebuffer port. Beeps: three
  500 ms beeps on error, one 100 ms beep on success.
* **There is no USB mode, no key combination, and no working UART recovery path.** A USB device stack is
  linked in but is never clocked or enabled. The "Enter usb downloader mode" message is only a text line.
* `Scope.upp` is **deleted after every attempt that managed to open it**, including rejected or corrupt
  packages.
* Simplest recovery for a dead app: **flash the app directly over SWD**
  (`tools/jlink_flash_app.py extracted/mcu_app.bin`) while holding the power key. A dead FPGA config flash
  **cannot** be repaired through the .upp route, because the upgrade path first waits for the FPGA to answer.

---------------------------------------------------------------------------------------------------------
## 1. Boot flow from reset

### 1.1 Reset to `main`
| Step | What | Evidence |
|---|---|---|
| Vectors | SP 0x2000FA68, Reset 0x08000145. Live IRQs: USBD_LP (vec 36 → 0x08001141), USART0 (vec 53 → 0x08000FBD), USART1 (vec 54 → 0x0800112D, only clears flags). All others → `Default_Handler` 0x0800015E (`b .`) | code (vector table) |
| `SystemInit` | FPU on (CPACR \|= 0xF00000). RCU reset to IRC8M. `system_clock_120m_hxtal`: 12 MHz HXTAL, PLL to 120 MHz, AHB /1, APB1 /2, APB2 /1, PMU high-drive. **If HXTAL never starts it spins forever**, before the watchdog is running | code 0x08000F4C, 0x08005320 |
| `__main` / `__scatterload` | decompress RW (font, USB tables, `"1:/Scope.upp"`, key pointer), zero .bss, jump to `main` | code 0x08000130, 0x08000674 |

### 1.2 `main` (code 0x080041F8)
1. `nvic_vector_table_set(0x08000000, 0)` (VTOR = 0x08000000).
2. `board_init` (0x08003DFC):
   * Clocks for GPIOA/B/D/E, EXMC, SPI0, USART0. SPI1 is clocked only on the upgrade path.
   * **PB12–PB15 floating inputs**: the FPGA config-flash bus is left alone (inferred: so the FPGA owns it).
   * SysTick 1 kHz (0x0800543C).
   * EXMC pins PD0/1/4/5/7–15 and PE2–15, then `exmc_fpga_init` (0x08002738, bank 0, 16-bit → FPGA register
     bus 0x60000000 + reg·0x20000).
   * USART0 PA9/PA10 at **115200 8N1** with the RX interrupt (0x08001A5C).
   * PA2/PA3 set to USART1 pins but USART1 is never clocked.
   * PB5, PB6, PE1 inputs with pull-down; PE0, PB7, PB9 open-drain outputs. These are never touched again
     (purpose unknown).
   * `spi0_drive_init` (0x08000EC0): SPI0 on PA5/6/7, CS PA4, /8 → 15 MHz (inferred from PSC field).
   * **`drive_mount_or_format`** (0x080008D4): `f_mount("1:")`. On FR_NO_FILESYSTEM it runs **`f_mkfs("1:")`**,
     so a drive with a broken FAT is **silently reformatted on every boot** (code). Consequence: files and
     `1:/system/table.bin` are lost (inferred).
3. GPIOA clock; **PA1 configured as push-pull output**. OCTL is not written (code 0x08004210):
   * Cold boot: OCTL resets to 0, so PA1 drives low and power is held only by the key (inferred hardware).
   * Core-only reset: OCTL keeps the app's 1, so PA1 stays high. This matches the VECTRESET test in NOTES.md.
4. `boot_state = 0`, `key_was_released = 0`. **NVIC disable IRQ 20 (USB LP)** (code 0x08004226). Inferred:
   defensive; after VECTRESET the NVIC is reset anyway.
5. `param_load`: 16 B from 0x0807D000 → `upgrade_param` 0x2000F58C (code 0x08004B5C).
6. **Flag**: if `param[2] (0x0807D008) == 1`, then `boot_state = 9`, `param[2] = 0`, `param_save()`. The flag is
   cleared before any upgrade work (code 0x08004242).
7. **Serial-number hook** (factory). If `param[3]` (0x0807D00C) lies in [10⁴, 3.5·10⁴), [10⁵, 3.5·10⁵),
   [10⁶, 3.5·10⁶), [10⁷, 3.5·10⁷) or [10⁸, 3.5·10⁸):
   * `info_load`, `sprintf(info+0x28, "%d", param[3])` (serial string, here "12345678"),
   * `param[3] = −1`, `param[1] = 1`, `info_save` (code 0x0800425A–0x080042DA).
   * Only the info block is saved here, not the param page (code). Inferred: the app's later param rewrite
     (erase plus 12 bytes) clears word 3.
8. **`watchdog_start`** (0x08003DD4): IRC40K on, FWDGT PSC /256 (6), RLD 3000. That is 19.2 s at 40 kHz,
   12.8–25.6 s over the IRC40K tolerance (inferred). Once started it cannot be stopped, so the app inherits it.
9. Main loop (code 0x080042E4):
   ```
   for (;;) {
     fwdgt_kick();
     if (PA0 high) { if (key_was_released) power_latch_set(0); }  // PA1 low -> scope off
     else key_was_released = 1;
     if (boot_state == 9) { ...upgrade, then boot_state = 8... ; continue; }
     if (boot_state == 10) break;          // unreachable: nothing sets 10
     jump_to_app();                        // returns only if the SP word is invalid
   }
   power_latch_set(0); for (;;);
   ```
   * PA0 polarity "high = key pressed" is inferred: the key is held at power-on, and only a *second* press
     switches off. This matters only while the bootloader idles (dead app, or a warm restart with PA1
     already high).

### 1.3 The jump (`jump_to_app`, code 0x08000D78)
* Condition: `(SP & 0x2FFE0000) == 0x20000000`, i.e. SP in 0x20000000–0x2001FFFF. The stock app has
  0x2000FDE8.
* It prints "jump to os" on the console, loads the reset vector from 0x0800C804, sets MSP (`msr MSP` at
  0x08000DB0, unconditional) and calls it.
* **No VTOR change, no IRQ disable, no SysTick, USART0 or SPI de-init** (code). The app sets
  VTOR = 0x0800C800 itself (app `FUN_0803E338(0x08000000, 0xC800)`).
* Inferred: a SysTick interrupt between the jump and the app's VTOR write runs the bootloader's tick
  handler. That handler decrements words at 0x20000060–0x20000070. This is harmless in practice.
* In a normal boot "jump to os" is drawn but cannot be seen:
  * The FPGA register table at 0x2000F59C is still zero, so the flush writes FPGA reg 0 instead of reg 2.
  * The backlight is off.
  * Inferred; it happens on every boot without visible effect.

### 1.4 The checksum word at 0x0807D000
* After an OS install the bootloader stores `param[0] = CRC32(0x0800C800..0x0807CFFF)` (45 × 10 KB, zlib CRC)
  (code 0x08006032 → `app_region_crc32` 0x08001BE4). It **never checks it**.
* The app overwrites the word with its own CRC: app region plus the first 1.5 MB (150 × 10 KB) of the FPGA
  config flash (app `FUN_0802FEA4`, About page "CRC:%X"). It recomputes this in its defaults path, which runs
  after an upgrade because `param[1] = 1` (app `FUN_0803F250` → `FUN_080388BC`).
* **(dump)** The V2.5.1 dump's 0x55E508C1 equals CRC32(app region ‖ `extracted/fpga_bitstream.bin` ‖ 0xFF up to
  1.5 MB). So the GD25Q16 holds exactly the V2.5.1 bitstream at offset 0, followed by erased flash. That file
  *is* a backup of the FPGA config flash, at least of its first 1.5 MB.

---------------------------------------------------------------------------------------------------------
## 2. Persistent data the bootloader uses

| Flash | RAM image | Layout | Evidence |
|---|---|---|---|
| 0x0807D000 (16 B used, 2 KB page) | `upgrade_param` 0x2000F58C | +0 CRC (above), +4 "upgraded" (bootloader sets 1; app clears it and resets settings), +8 **upgrade flag**, +0xC serial to program (0xFFFFFFFF = none) | code 0x08004B5C, 0x08004C1C; app 0x0804075C |
| 0x0807D800–0x0807FFFF (10 KB) | `info_block_ram` 0x20000DC0 | +0x00 "HDS200 ", +0x14 **installed version** "V2.5.1", +0x28 serial "12345678", +0x3C **model "HDS2202S_LS"**, +0x50 "HDS2202S", +0x64 "OWON"; the app uses the first 0x674 B (settings/cal) | code 0x08004B74, 0x08005760; dump; app `FUN_0801C0C8` |

Two save quirks (both harmless today):
* **`param_save` writes 2 KB from RAM 0x2000F58C** (16 B of param, then the FPGA register table, stack and stale
  RAM above the initial SP) into 0x0807D000–0x0807D7FF (code 0x08004C1C). The app later erases the page and
  writes 12 bytes back (app 0x0804075C). **(dump)** 0x0807D010+ is 0xFF.
* **`info_load` / `info_save` move 10 KB, but the RAM object is only 0x8B0 B**. The FatFs `FATFS` object sits at
  0x20001670 = 0x20000DC0 + 0x8B0, and `FIL` at 0x200026A0. Consequences:
  * The load clobbers the mounted volume. The upgrade path re-mounts afterwards (code: `info_load` 0x0800434A
    runs before `f_mount` 0x08004368).
  * The save writes FatFs RAM into flash 0x0807E0B0–0x0807FFFF.
  * **(dump)** At 0x0807E0B0 the V2.5.1 dump holds a `FATFS` struct: fs_type 1, drv 1, ssize 4096,
    n_fatent 1981, volbase 63, fatbase 64, dirbase 65, database 69. The two dumps differ from 0x0807E0B1 on.
  * Neither firmware reads past 0x0807D800 + 0x8B0. The app reads 0x674 B (inferred: harmless).

---------------------------------------------------------------------------------------------------------
## 3. Upgrade path (`boot_state == 9`, code 0x08004318–0x080043DA)

### 3.1 Sequence
1. `power_latch_set(1)`: **PA1 high**, so the scope stays on even if the key is released.
2. `fpga_reg_table_init` (0x08000980): the same register-index table as the app; used entries are listed in §7.
3. **`fpga_wait_ready`** (0x080075A8): busy-wait until FPGA reg **0x49 == 1**. **No watchdog kick, no timeout.**
   If the FPGA never configures, the watchdog resets after ~19 s; PA1 then drops and the scope switches off.
   The flag is already cleared, so the next boot is normal.
4. `delay_ms(1000)`; FPGA reg 0xAD (backlight PWM) = 100; FPGA reg 0x03 = 1 (inferred: hold acquisition).
5. `spi1_fpgaflash_init` (0x08000E38): SPI1 on PB13/14/15, CS PB12, /8.
6. `info_load`.
7. `fb_fill(2)` (colour index 2 = black), flush.
8. Console: **"Enter usb downloader mode"**. This is only text; there is no USB (§4).
9. `f_mount("1:")` and `f_open("1:/Scope.upp", FA_READ|FA_WRITE)`.
   * Fixed path in the drive root; the 8.3 name is case-insensitive (inferred, FatFs).
   * **A read-only file fails to open** (FR_DENIED, code in `f_open` 0x08003144).
10. Open fails → "Read upgrade package error", three error beeps; the file (if any) stays.
11. Open OK → "Read upgrade package ok", `upgrade_from_package(1)`, then **`f_unlink("1:/Scope.upp")`
    whatever the result**, then "upgrade finish" (code 0x08004384–0x080043AC).
12. `param[2] = 0`, `param[1] = 1`, `param_save()`, `boot_state = 8`. The next loop pass calls `jump_to_app`, which
    shows "jump to os".
   * Inferred: PA1 stays high, so the new app starts without a power cycle and without an FPGA reload (§3.4).

### 3.2 Package parsing (`upgrade_from_package`, code 0x08005760), tied to `tools/upp_tool.py`
* **Decode**: `plain[i] = enc[i] + "llp_owon"[i % 8]` with `i` = absolute file offset. "llp_owon" (0x08007B80,
  via pointer 0x20000BA4) is 6C 6C 70 5F 6F 77 6F 6E = −(94 94 90 A1 91 89 91 92) mod 256, which is
  `upp_tool.decode()` exactly.
* **Header** (200 B = `HEADER_SIZE` 0xC8, decoded into `upp_header` 0x2000F4C4):

| Offset | Field | Bootloader check / use |
|---|---|---|
| 0x00 | CRC32 of decoded bytes [4:EOF] | standard CRC32 (table 0x080075F4, = zlib); mismatch → "upgrade package crc error" |
| 0x04 | version string (16 B), optional trailing `z` | version rule below; copied into info+0x14 afterwards |
| 0x14 | "UpgradePack" | `strcmp`; mismatch → "upgrade error 1" |
| 0x20 + 16·n, n = 0..7 | slot `{u32 type, u32 offset, u32 size, u32 crc32}`; only `type == 1` is processed | **n=0 FPGA, n=1 TXT, n=4 OS**; n = 2,3,5,6,7 are ignored |
| 0xA0 | model string | `strcmp` with info+0x3C ("HDS2202S_LS"); mismatch → "upgrade error 3" |
| 0xC8 | section data | |

  Correction to `upp_tool.py`'s docstring: it describes two 64-byte entries at 0x20 and 0x60. They are
  actually **slots 0 and 4 of an 8 × 16-byte table**, and **slot 1 is a third section type, "TXT"**. `pack()`
  keeps slot 1 zero, which is correct.
* **Check order**: header magic, then file CRC (whole file read in 10 KB chunks), then model, then version.
  The model check comes *before* the force check, so **forcing cannot bypass the model**.
* **Version rule**: compares installed (info+0x15) and package (header+0x05) "a.b.c", each parsed with `atoi`.
  * Refused ("upgrade error 4") if `pkg.a ≠ inst.a`, or `pkg.b < inst.b`, or `pkg.b == inst.b && pkg.c < inst.c`.
  * **Equal versions are accepted** (re-install, as the patched V2.5.1 builds did).
  * **Force/downgrade**: if the last or second-to-last character of the package version is `z`, it shows
    "Forced upgrade" and skips the version rule. Trailing `z` characters are stripped before the version is
    stored. With upp_tool: edit `header.bin` 0x04 to e.g. `V2.3.0z`, then `pack`.
* `param != 1` would show "Manufacturer upgrade" and skip model and version checks. It is **unreachable**: the
  only caller passes 1.
* Every section is read **twice**: a CRC pass over the decoded data first, then a program pass that re-reads
  and re-decodes. A read error in the second pass is not detected (code).
* **No size checks**:
  * An OS section larger than 0x70800 B would run into the param/info pages, which are not erased (code
    0x08005DCC).
  * A TXT section larger than 10 KB overruns `chunk_buf` into the header and param RAM (code 0x080060C4).
  * Inferred: keep the app ≤ 460,800 B. The stock app is 458,684 B, which is the "2,116 B free" in NOTES.
* After the sections: `strcpy(info+0x14, pkg_version)`, `info_save`, `param_save`, one 100 ms beep. The success
  path runs even if a section reported a CRC error (code).

### 3.3 Section handlers
| Section | Function | Target and method | Verification |
|---|---|---|---|
| 0 FPGA | `upgrade_fpga_section` 0x0800548C | **GD25Q16 on SPI1** (PB12 CS): WREN 0x06 + **chip erase 0xC7** (whole 2 MB; WIP poll kicks the watchdog), then **page program 0x02** from address 0, 256-B pages, data = decoded section | section CRC before erasing; **no read-back** (there is no SPI1 read routine). CRC fail → "fpga crc error", nothing erased, the upgrade **continues** |
| 1 TXT | `upgrade_txt_section` 0x080060C4 | memcpy 500 B into `info_block_ram` (model/version/serial area); written by the final `info_save` | section CRC; fail → "upgrade TXT error". Inferred: this is how OWON re-brands or re-models a unit |
| 4 OS | `upgrade_os_section` 0x08005DCC | `fmc_erase_range(0x0800C800, 0x0807D000)` = 225 × 2 KB pages, then `fmc_program_range` word by word, 10 KB per chunk | section CRC before erasing. **FMC status codes are ignored, no read-back**. Afterwards `param[0] = app_region_crc32()` (not compared). CRC fail → "os crc error", nothing erased |

Order on disk and in the loop is FPGA first, then OS (slot 0 before slot 4).

Watchdog kicks:
* per 10 KB chunk in every CRC and program loop;
* inside the SPI1 busy poll;
* not inside the FMC erase/program loops. Inferred: 225 page erases plus about 115 k word programs stay far
  below 19 s per chunk.

### 3.4 Display and sound
* **Console only**: `console_print` (0x080026E8) draws a line with the 14-px font in RAM (0x20000074, 95
  glyphs × 29 B), colour index 1 on index 2. Lines are 14 px apart and wrap to the top after 17 lines without
  clearing.
* Every line flushes the whole 320×240 4-bpp framebuffer (0x200036C4, 38,400 B):
  FPGA reg 2 = 1, 0x4B00 halfwords → 0x60020000, reg 2 = 0 (`fb_flush_to_fpga` 0x080041A0). This is the app's
  mechanism too.
* There is **no progress bar**: FPGA reg 0xA6 is in the table but never written.
* Typical success screen: `Enter usb downloader mode / Read upgrade package ok / [Forced upgrade] /
  upgrade fpga / upgrade fpga finish / upgrade OS / upgrade OS finish / upgrade finish / jump to os`.
* Buzzer = FPGA reg 0xAB:
  * `beep_error_x3` (0x08001AA8): three 500 ms beeps with 500 ms gaps, for open error, error 1/3/4 and file
    CRC error.
  * Success: one 100 ms beep.
  * Section CRC errors give no beep.
* Inferred: the LCD controller itself is not initialised by the bootloader. Text is visible only if the FPGA
  and panel come up on their own (open question).
* Inferred: the FPGA is not told to reconfigure after its flash is rewritten (no PROGRAM/INIT pin activity
  anywhere). A new bitstream therefore becomes active only at the next cold power-on.

### 3.5 Failure handling
| Event | Result | Evidence |
|---|---|---|
| no file / read-only / FS error | "Read upgrade package error" + 3 beeps → app starts; file kept | code 0x080043AE |
| bad magic, file CRC, model, version | message + 3 beeps → **file deleted** → app starts unchanged (nothing was erased) | code 0x08005760, 0x08004396 |
| section CRC bad | that section skipped, others still written, version string still updated, success beep, file deleted | code |
| FPGA never ready | stuck in `fpga_wait_ready` → watchdog reset (~19 s) → PA1 drops → off; flag already 0 → next boot normal, file kept | code + inferred |
| power loss during FPGA erase/program | GD25Q16 partial → FPGA cannot configure → black screen. App probably unusable (it talks to the FPGA constantly); `.upp` route blocked by `fpga_wait_ready`; file still on the drive (unlink not reached) | inferred |
| power loss during OS erase/program | app partial. First 10 KB not yet written (SP word 0xFFFFFFFF) → bootloader idles (below). Otherwise it jumps into a half-written app → fault/hang → watchdog reset → off | code 0x08000D78 + inferred |
| power loss during `info_save` | info block partial → model string lost → every later `.upp` fails "upgrade error 3"; app settings/cal lost | inferred |
| power loss during final `param_save` | flag word ≠ 1 → normal boot | inferred |

### 3.6 When the app is corrupt
* **SP word invalid** (erased or garbage): `jump_to_app` returns and the loop spins (watchdog kicked, PA0 polled).
  * Nothing is drawn and the backlight stays off.
  * PA1 is low on a cold boot, so **the scope is on only while the power key is held** (inferred hardware).
  * After a warm restart with PA1 high, it stays on; a second key press switches it off (code).
* **SP word valid, code broken**: it jumps. If the app hangs before kicking the watchdog, it resets after
  ~19 s and switches off (PA1 drops) (code: FWDGT already running; inferred behaviour).
* The bootloader has **no automatic fallback**: no CRC check, no second image, no "app bad → enter upgrade".

---------------------------------------------------------------------------------------------------------
## 4. Other entry conditions

| Candidate | Status | Evidence |
|---|---|---|
| Key combination at power-on | **none**. Only PA0 is read, and only for power-off. No other GPIO input is read anywhere | code (`gpio_input_bit_get` has one caller, 0x080042EC) |
| USB mass storage / DFU in the bootloader | **none**. A GD32 USBD stack (0x08006390–0x08007574, ISR 0x08006FCC) is linked but the USBD clock is never enabled (`rcu_periph_clock_enable` only gets 0x508/0x602/0x603/0x605/0x606/0x60C/0x60E/0x70E), the USB IRQ is explicitly disabled, and no class init is called | code |
| UART (USART0 115200, PA9/PA10) | **dead**. The RX ISR (0x08000FBC) matches `start` → sets 0x20000BC8, which nothing reads. States 3/4/6/7 (byte count, 10 KB receive buffer = info-block size) are never entered because only 0, 8, 9, 10 are ever assigned. `dbg_printf` (0x08001148) is an empty stub, so nothing is ever sent | code |
| Serial programming via `param[3]` | factory hook (§1.2 step 7), not a mode | code |
| `boot_state == 10` (power off and halt) | unreachable | code |
| "Manufacturer upgrade" (no model/version checks) | unreachable | code |
| GD32 ROM ISP (BOOT0 = 1, USART0) | chip feature outside this code; whether BOOT0 is reachable on the board is unknown | inferred |

On the unit examined, a debug probe on the SWD pins can read and write the whole flash, bootloader included.

---------------------------------------------------------------------------------------------------------
## 5. Recovery procedures (least hands-on first)

General rules for every SWD step (from NOTES.md plus the code above):
* Keep the power latch alive. Either hold the power key for the whole session, or after `connect` do
  `w4 40010810, 00000002` (GPIOA_BOP, PA1 = 1). That works because both the bootloader (code 0x08004210) and the
  app configure PA1 as an output.
* Freeze the watchdog before halting: `w4 E0042004, 00000300` (the bootloader always starts FWDGT).
* Restart with VECTRESET (`rsettype 1`, `r`, `g`), never with a system reset.
* Prefer **V2.5.1 app images**. **(dump)** The GD25Q16 holds the V2.5.1 bitstream, and no V2.3.0 bitstream is
  backed up anywhere, so app V2.3.0 + FPGA V2.5.1 is an untested combination.

**R0. App still boots to its UI** (no tools; standard path)
1. Put a package in the drive root as `Scope.upp`. Requirements:
   * not read-only;
   * model `HDS2202S_LS`;
   * same major version and not older, or a version ending in `z`.
2. Set the flag: System, page 2/2, "Upgrade", or hold System ~3.5 s, which also switches USB to MSC so you can
   copy the file.
3. Power-cycle. The bootloader installs, deletes the file, and starts the app (code §3).

Keep a copy on the PC: a rejected package is deleted too.

**R1. App dead or crashing, J-Link on CO4** (least work once the app is gone)
1. Hold the power key.
2. Run `tools/jlink_flash_app.py extracted/mcu_app.bin` (stock V2.5.1), or a known-good patched build. It
   freezes the watchdog, halts, programs and verifies 0x0800C800+, then does a VECTRESET.
3. Release the key once the app is up (it sets PA1).

This works whatever the bootloader thinks of the app: it never needs the flag or the drive. Check the image's
first word with `(w & 0x2FFE0000) == 0x20000000`.

**R2. Param/info pages damaged too** (symptoms: "upgrade error 3" on every package, lost calibration, garbage
model/version)
* Restore 0x0807D000–0x0807FFFF from `backups/mcu_after_v2.5.1/flash.bin` (offset 0x7D000, 12 KB). The V2.3.0
  copy `settings_cal_0x0807D000.bin` also works; its version string then reads V2.3.0, which still passes the
  version rule.
* Or restore the whole 512 KB: `loadbin backups/mcu_after_v2.5.1/flash.bin, 0x08000000` (bootloader + app
  V2.5.1 + param + info/cal, matching the current FPGA flash).

**R3. Make the bootloader do the install over SWD** (for example to rewrite the FPGA flash from a .upp while
the app cannot set the flag)
1. Requirement: `Scope.upp` must already be on the drive. It survives an install that was interrupted before
   `f_unlink`, i.e. power lost in the FPGA/OS phase. Otherwise you need a working app for USB MSC.
2. Program 16 B at 0x0807D000: `00000000 00000000 01000000 FFFFFFFF`. Word 3 must stay 0xFFFFFFFF, or the
   serial hook fires.
3. Use `loadbin` + `verifybin`. Inferred: J-Link handles the 2 KB page erase; the rest of that page is unused
   anyway.
4. VECTRESET with power held.

**R4. FPGA config flash damaged** (black screen even though the MCU runs; an install hangs ~19 s and the
scope switches off)
The .upp route stops at `fpga_wait_ready` (0x080075A8). Options, least work first; all inferred:
* (a) R3 plus skipping the wait: J-Link `SetBP 08004322`; when it hits, `SetPC 08004326`, `g`. The bootloader
  then chip-erases and reprograms the GD25Q16 from `Scope.upp` and also re-installs the app.
  * Risk: an unconfigured FPGA may keep driving its config-SPI pins (bus contention). The console and beeps
    simply go nowhere.
* (b) J-Link-driven routine in RAM that reuses the bootloader's own SPI1 code (`spi1_fpgaflash_init` 0x08000E38,
  `fpgaflash_chip_erase` 0x08004D88, `fpgaflash_write(buf, addr, len)` 0x08004C64), feeding
  `extracted/fpga_bitstream.bin` in RAM-sized chunks to address 0.
* (c) External SPI programmer on U5 (for example CH341A + `flashrom`) with the board unpowered. Watch for
  back-powering and FPGA contention.
* (d) FPGA JTAG on CO6. This needs Anlogic tools, or `openFPGALoader` if it supports the EG4X20 (unverified).

Content to write: `extracted/fpga_bitstream.bin` at offset 0, rest erased. **(dump)** Proven by the CRC
match in §1.4.

**R5. Bootloader erased** (only possible through SWD/ISP mistakes; the bootloader never erases below
0x0800C800: its only erase calls are `param_save` 0x08004C1C, `info_save` 0x08004C40 and `upgrade_os_section`
0x08005F24)
* `loadbin backups/mcu_20261030_024731/bootloader_0x08000000.bin, 0x08000000`, then verify.
* If SWD itself is unusable: GD32 ROM ISP over USART0 with BOOT0 high, if BOOT0 can be reached (inferred).

---------------------------------------------------------------------------------------------------------
## 6. Open questions
1. PA0 polarity (pressed = high?) and whether PA0 is the same net as the power key. Both inferred from the
   loop logic.
2. Is the console text actually visible during an upgrade? (LCD panel init is not done by the bootloader.)
   A photo during the next `.upp` install would settle it.
3. After an FPGA-section install, does the new bitstream load only at the next cold power-on? The bootloader
   does no FPGA reconfigure. Does the app?
4. Does the EG4X20 release its config-SPI pins (PB12–15 net) after configuration, and what does it do when
   configuration fails? This decides whether R4(a)/(c) are safe.
5. Meaning of FPGA reg 0x03 = 1 in the bootloader, and of the unused GPIOs PB5, PB6, PE1 (pull-down inputs),
   PE0, PB7, PB9 (open-drain outputs).
6. `disk_status` expects JEDEC ID 0xC22017 (Macronix 64 Mbit) but the board has a GD25Q64E. Only a stubbed
   log uses it, so it is harmless.
7. `disk_write` erases only the first 4 KB sector of a multi-sector write (code 0x08002514). This could matter
   for `f_mkfs`, which only writes single sectors here (code), or for app-side drivers. Not checked.
8. Is BOOT0 (LQFP100 pin 94) reachable (pull-down resistor/pad) for GD32 ROM ISP?
9. The app's text protocol (`FUN_0801E424`, keywords at 0x08047618: `DOWNLOAD`, `SOFTWARERESET` → system reset,
   `CHECKSUM`, `MODEL`, `VERSION`, `PROduce`, …) is app-side and was not followed here.

---------------------------------------------------------------------------------------------------------
## 7. Reference

FPGA registers touched (table `fpga_reg_table` 0x2000F59C, filled only on the upgrade path; code):
* 0x02: framebuffer push
* 0x49: ready (read)
* 0xAD: backlight (100)
* 0x03: written 1
* 0xAB: buzzer

The table also lists 0xA0–0xA6 and 0xAE, but they are not used.

Key functions (all named in the decompile):
| Address | Name | Address | Name |
|---|---|---|---|
| 0x080041F8 | main | 0x08005760 | upgrade_from_package |
| 0x08003DFC | board_init | 0x0800548C | upgrade_fpga_section |
| 0x080008D4 | drive_mount_or_format | 0x080060C4 | upgrade_txt_section |
| 0x08003DD4 | watchdog_start (FWDGT /256, 3000) | 0x08005DCC | upgrade_os_section |
| 0x08000D78 | jump_to_app | 0x08001BE4 | app_region_crc32 |
| 0x080046A0 | power_latch_set (PA1) | 0x08000D10/0x08000D44 | crc32 / crc32_update |
| 0x08004B5C / 0x08004C1C | param_load / param_save | 0x08004D88 / 0x08004C64 | fpgaflash_chip_erase / fpgaflash_write (SPI1) |
| 0x08004B74 / 0x08004C40 | info_load / info_save | 0x08004EC0 / 0x08004F10 / 0x080050DC | driveflash read / write / 4 KB erase (SPI0) |
| 0x080039B0 / 0x08003B48 | fmc_erase_range / fmc_program_range | 0x080030E8/0x08003144/0x080032BA/0x080028C8/0x0800348A/0x08002A64 | f_mount/f_open/f_read/f_lseek/f_unlink/f_mkfs |
| 0x080075A8 | fpga_wait_ready (reg 0x49) | 0x080026E8 | console_print |
| 0x08000974 / 0x08000968 | fpga_write / fpga_read | 0x08001AA8 | beep_error_x3 |

Bootloader RAM:
| Range | Use |
|---|---|
| 0x20000000 | SystemCoreClock = 120 MHz |
| 0x2000001C | dead USB callbacks |
| 0x20000074 | font |
| 0x20000BA4 | key pointer |
| 0x20000BA8 | boot_state |
| 0x20000BD4 | path |
| 0x20000DC0 | info block (0x8B0 real) |
| 0x20001670 | FATFS |
| 0x200026A0 | FIL |
| 0x200036C4 | framebuffer |
| 0x2000CCC4 | 10 KB chunk buffer |
| 0x2000F4C4 | .upp header |
| 0x2000F58C | upgrade_param |
| 0x2000F59C | FPGA register table |
| below 0x2000FA68 | stack (0x2000FA68 = initial SP) |

RAM above 0x2000FA68 is untouched by the bootloader, as NOTES.md already uses.
