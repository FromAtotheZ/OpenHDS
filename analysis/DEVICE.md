# OWON HDS2202S (SN 12345678, "HDS2202S_LS") — device reference

Entry point to everything known about this unit. Firmware V2.5.1 (app) + original bootloader.
Each topic file marks its claims as code (with address), live (measured on this unit), backup
(read from this unit's flash dumps) or inferred, and ends with open questions.

| Topic | File | Status |
|---|---|---|
| Working notes, chronology, decoder project | [NOTES.md](NOTES.md) | ongoing |
| FPGA register map (read and write side) | [fpga_map.md](fpga_map.md) | complete except 0x7F effect, 0xFE chip |
| MCU clocks, pin map, peripherals, keys, power, battery | [device/mcu_peripherals.md](device/mcu_peripherals.md) | static |
| SCPI command reference (164 handlers) incl. the do-not-send list | [device/scpi.md](device/scpi.md) | static + earlier live use |
| DMM (USART1 chip protocol, relays) and generator (DDS, amplitude/offset path) | [device/dmm_and_generator.md](device/dmm_and_generator.md) | static, generator cross-checked live |
| Drive 1:, file formats, settings struct, calibration layout + decoder script | [device/storage_and_calibration.md](device/storage_and_calibration.md), [device/decode_cal_flash.py](device/decode_cal_flash.py) | static + backups |
| Bootloader: boot flow, upgrade path, recovery | [device/bootloader.md](device/bootloader.md) (+ decompile) | static |
| English UI strings | strings_en.txt (not in the repository: it is a list of OWON's texts; make it from your own image) | |

## The device in one page
- **MCU** GD32F303VET6, 120 MHz (12 MHz crystal ×10), 512 KB flash / 64 KB RAM, no DMA or hardware timers in use
  (SysTick 1 kHz drives everything). Bootloader 0x08000000–0x0800C7FF, app 0x0800C800–0x0807C7BB,
  0x0807D000 block (app+FPGA CRC, re-init flag, upgrade flag), 0x0807D800 factory calibration copy.
- **FPGA** Anlogic EG4X20 on a 16-bit EXMC bus (NE0, register = A16–A23, 256 registers, ~130 ns/access),
  configured from a GD25Q16 on SPI1 (written only by the bootloader). It owns acquisition, trigger,
  measurement statistics, frequency counters, trace drawing (incl. reference waves, XY, roll, progress
  bar), screen composition/readback, the generator DDS, the LCD SPI port, the ADC serial port and the
  sample-clock synthesizer port. 125 MHz core clock; ADC LS08D1500 sampled at 1 GSa/s (8V97051 at 1.000 GHz).
- **Storage** 8 MB GD25Q64 on SPI0 = drive `1:` (FAT12, 4 KB sectors, MBR at LBA 0, volume at 63),
  exported over USB as mass storage. `1:/system/table.bin` = settings + the calibration actually used.
- **DMM** separate 20000-count chip on USART1 9600 8N1 (single-byte commands, `f …\r\n` readings),
  relays via PB5–PB8, PD3, PD6 + FPGA 0xAA. **Generator** DAC904, 8192-point table, 48-bit DDS at 125 MHz.
- **Host links** USB (SCPI device 5345:1234 / mass storage 28E9:0285) and an undocumented second SCPI
  console on USART0 (PA9/PA10, 115200 8N1). **Debug** SWD on header CO4 (J-Link works; app may be
  halted only after DBG_CTL0 = 0x300).
- **Keys** 4×4 matrix (PC14/PC13/PE1/PE0 × PC0/PC1/PC2/PC15) + System/Save direct + power key PA0,
  scanned every 20 ms; power latch PA1 (app sets it; the bootloader does not on a cold boot).

## Safety rules learned the hard way
- Patched firmware: `:SECurity`, `:SERial`, `:VIDEO`, `:VOLFULL` are replaced (`:DECode`, no-op,
  `:SNAP`, `:MEMory`); the other do-not-send commands still exist.
- Never send malformed SCPI: a query to a set-only node, a set to a query-only node, or anything to a
  branch node jumps to address 0 → fault → watchdog reset → **power off** (dispatcher 0x08019F80).
  Never send `#` (binary download mode). Never send the do-not-send list in device/scpi.md
  (`:SECurity` would lock SWD; others rewrite calibration or flash).
- A system reset (SYSRESETREQ, watchdog) drops PA1 = power off. Use core-only resets.
- SWD flashing: `tools/jlink_flash_app.py` (logs, patch-before-call-sites order, vector catch,
  health check, automatic rollback). A dead app is recovered by holding the power key while flashing
  `extracted/mcu_app.bin` (2026-10-30 incident, NOTES.md).
- Drive `1:` is reformatted by the factory-init path (firmware upgrade re-init, Factory setting,
  missing table.bin, some factory SCPI). On this unit the live calibration equals the flash copy
  (checked 2026-10-30), so nothing unique is lost — backups in `backups/`.

## Tools (all in tools/)
scope_usb.py (SCPI over USB), screen_grab.py (full screenshot over SWD), fb_dump.py (UI framebuffer),
mem_grab.py (raw sample memory over SWD), fpga_live.py / fpga_probe.py / fpga_trace.py (FPGA probing;
tracer needs a `--trace` build), menu_state.py (menu state + key presses), device_decode_test.py
(end-to-end decoder test), jlink_flash_app.py (safe SWD flashing), build_patch.py (patched firmware),
upp_tool.py (.upp pack/unpack), uart_decode.py (host-side DMX/RDM decode), decode_remote.py
(patched firmware's :DECode/:MEMory/:SNAP over plain USB).

## Open questions that need the device (non-destructive checks)
1. Header `SCALE` / settings V/div: probe tip or ADC side? (compare 1X vs 10X; scpi.md §7)
2. Does `:TRIGger:SWEep SINGle` alone re-arm a finished single shot? (code says yes)
3. Physical labels of key codes 13/14 (◄/►) and 6, 7, 15–17 (KEYSET walk + screen_grab).
4. KEYSET arrow repeat caveat (mcu_peripherals.md §5.5).
5. FPGA 0x7F effect; chip behind the 0xFE serial port; trigger tables 3/4 use at 2/5 ns/div (read 0x24
   with the `--trace` build).
6. DMM frame length/checksum and relay mapping (logic analyser on PA3 / PB5–PB8 would settle it).
7. Generator modes 2/3 (ramp/pulse) vs table mode; square plateau model (measure the output).
8. Battery divider ratio / VDDA (thresholds to volts); what is on PC3 (drift sensor).
9. Location of the USART0 pads (PA9/PA10) and BOOT0 on the board (needs a board photo).
10. Is the bootloader's upgrade console visible on the LCD? (photo during the next .upp install)
