# HDS2202S V2.5.1: storage, files, settings struct and calibration

Static analysis of `extracted/mcu_app.bin` (app V2.5.1 at 0x0800C800) plus this unit's flash
backups. Nothing was run on the scope for this note.

**Evidence tags**
- **code (FUN_x)**: read in the Ghidra decompile, or in the objdump disassembly of that function.
- **dump**: read from `backups/…`.
- **inferred**: interpretation, not proven.
- **[sib]**: taken from a sibling note in `analysis/device/`: `bootloader.md`, `scpi.md` or
  `dmm_and_generator.md`.

Decoder: `analysis/device/decode_cal_flash.py` (stdlib only, read-only). Its output for this unit is
in §6.

---------------------------------------------------------------------------------------------------
## 0. Summary

| Thing | Where | Size | Persisted as |
|---|---|---|---|
| User settings + identity + calibration | RAM 0x20001C60 | 0x868 | `1:/system/table.bin` (0x86C B = struct + 32-bit checksum) |
| Identity + calibration ("factory block") | RAM 0x20001E50 = struct +0x1F0 | 0x674 | internal flash 0x0807D800 (master copy) **and** inside table.bin |
| Param block | RAM 0x200019E8 (app), 0x2000F58C (bootloader) | 12 B (app) / 16 B (bootloader) | internal flash 0x0807D000 |
| Drive `1:` | GD25Q64E on SPI0, whole chip | 8 MB = 2048 × 4 KB | FatFs R0.10-family, FAT12, 4 KB sectors |

**Which copy of the calibration is used** (code FUN_0803F250, FUN_080388BC):
- Normal boot: the whole struct comes from **table.bin**, including the factory block.
- Flash 0x0807D800 is loaded only on the "factory init" path (FUN_080388BC). That path runs when any
  of these holds:
  - table.bin is missing or bad;
  - the flag word 0x0807D004 is set (after every firmware upgrade and after every factory-block save);
  - key code 0x359 is held at power-on.
- The same path also **reformats the drive** (§1.5).

---------------------------------------------------------------------------------------------------
## 1. External 8 MB SPI NOR and the `1:` FAT drive

### 1.1 Hardware and driver

| Item | Value | Evidence |
|---|---|---|
| Bus | SPI0: PA5 SCK, PA6 MISO, PA7 MOSI; CS = **PA4**, software-driven, low active; master, mode 0, 8-bit, MSB first, prescaler /8 | code FUN_0801C8E8, FUN_08041A28 |
| Expected JEDEC ID | **0xC22017** (Macronix MX25L64). The fitted part is a GD25Q64E (0xC84017). A mismatch only calls the empty debug printf; there is no functional effect. | code FUN_08031104 (checked) |
| Opcodes | 0x03 read (one 0xA5 dummy byte clocked out with the address), 0x02 page program (256 B, split at page boundaries), **0x20 4 KB sector erase**, 0x05 status (WIP poll), 0x06 WREN, 0x9F JEDEC ID. Not used: 0x0B, 0x52, 0xD8, 0xC7, 0x90, 0xB9, 0xAB. | code FUN_08041A28/A78/BA8/C50/CC8/CFC/C00 |
| Erase unit | 4 KB, the same as a FatFs sector and a USB block, so there is no read-modify-write anywhere | code FUN_0803116C, FUN_08038D38 |
| Raw (non-FAT) areas | **none**. Only diskio and the USB SCSI handler call the driver. | code (callers) |
| Driver names | `08041C90` spi0_xfer, `08041A28` read(buf, addr, len16), `08041A78` write, `08041BA8` page_program, `08041C50` erase4k, `08041CC8` wait_busy, `08041CFC` wren, `08041C00` jedec_id, `0801C8E8` init | code |

**The other flash.** The GD25Q16 FPGA configuration flash sits on SPI1 (PB13/14/15, CS PB12). The
app only **reads** it, with 0x03, via `FUN_08041984`, for the CRC in §5.1. The bootloader programs it
(0x06 / 0x02 / 0xC7) [sib bootloader.md]. `FUN_080394DC` releases PB12–PB15 to the FPGA at start-up;
`FUN_0801C860` (SPI1 init) is called only from the factory-init path FUN_080388BC (code).

### 1.2 diskio (drive 1 only)
| Function | Address | Behaviour (code) |
|---|---|---|
| disk_initialize | 0x0803105C | drv 1: SPI0 init + read ID; returns 0 |
| disk_status | 0x08031104 | drv 1: returns 0 (ID mismatch only logged) |
| disk_read | 0x080310D0 | reads `(count<<12)&0xFFFF` bytes at `sector<<12`; never fails |
| disk_write | 0x0803116C | erases **only the first** sector, then programs `(count<<12)&0xFFFF` bytes. No verify. |
| disk_ioctl | 0x0803108C | SYNC → OK; **GET_SECTOR_COUNT = 0x800**; **GET_SECTOR_SIZE = 0x1000**; GET_BLOCK_SIZE = 1 (checked) |

Drive "0:" is not implemented: FatFs slot 0 is never mounted, so a path without "1:" gives
FR_NOT_ENABLED (code FUN_0803BA44).

### 1.3 FatFs version and configuration
**Version: R0.10 family (R0.10–R0.11a)** (code FUN_080381FC, FUN_08038542, FUN_08038940, FUN_08037B1C). Evidence:
- `f_mount(fs, path, opt)` takes 3 arguments, and so does `f_mkfs(path, sfd, au)`;
- FIL flags FA__WRITTEN 0x20 and FA__DIRTY 0x40, and no FA_OPEN_APPEND;
- no `_FDID` in FIL.

| Option | Value | Evidence |
|---|---|---|
| _USE_LFN | 0: 8.3 names, using the illegal-character table `"*+,:;<=>?[]\|\x7F` at 0x08030120 | code FUN_08030018 |
| _CODE_PAGE | 1 (ASCII only; bytes ≥ 0x80 give FR_INVALID_NAME) | code FUN_08030018 |
| _VOLUMES / _STR_VOLUME_ID / _MULTI_PARTITION | 2 / 0 / 0 | code FUN_0803BA44 |
| _FS_RPATH, _FS_TINY, _FS_LOCK, _FS_REENTRANT, _USE_FASTSEEK | 0 | struct layouts |
| _MIN_SS / _MAX_SS | 512 / **4096** | code (range check 0x200–0x1000) |
| _USE_MKFS / _USE_ERASE / _FS_NOFSINFO / _WORD_ACCESS | 1 / 0 / 0 / 0 | code |
| get_fattime | **returns 0**: every timestamp and the volume ID are 0 | code FUN_0803BA02 |
| FATFS / FIL size | 0x30 + 4096 = 4144 at 0x2000C7DC / 0x24 + 4096 = 4132 at 0x2000D80C (the only file object) | code |
| f_mkfs constants | 1 FAT, 512 root entries, media 0xF8, 63 sectors/track, 255 heads, OEM "MSDOS5.0", label "NO NAME" | code 0x08037D7C–0x08037F48 |

API by address (code): `080381A0` f_mount, `080381FC` f_open, `08038372` f_read,
`08038698` f_write, `08038542` f_sync, `08037800` f_close, `08037820` f_lseek (one call, offset 0),
`080379BA` f_mkdir (only "1:/system"), `080385F2` f_unlink (one call), `08037B1C` f_mkfs.
Internals: `08038940` find_volume, `0803BA44` get_ldnumber, `08039108` follow_path,
`08030D1C` dir_find, `0802F9FC` check_fs.

**Not linked:** f_opendir, f_readdir, f_stat, f_getfree, f_rename. So **there is no directory
listing and no file browser**: every file has a fixed name (code: callers of find_volume).

### 1.4 Volume layout
FUN_08015500 runs at boot (main → FUN_080394DC):
1. `f_mount(&fs, "1:", 1)`.
2. On FR_NO_FILESYSTEM: `f_mkfs("1:", 0, 0)` and remount.

FUN_08015594 formats unconditionally (code). The firmware's own f_mkfs gives (code path, computed):

| LBA (4 KB) | Content |
|---|---|
| 0 | MBR. One partition, type 0x01 (FAT12), start LBA 63, 1985 sectors. |
| 1–62 | unused gap (248 KB) |
| 63 | FAT12 boot sector: 4096 B/sector, 1 sector/cluster, 1 reserved sector, 1 FAT, 512 root entries |
| 64 | FAT |
| 65–68 | root directory |
| 69–2047 | clusters 2–1980 (≈ 7.7 MiB usable) |

**Confirmed on this unit (dump).** The bootloader's last `info_save` left a FatFs object in flash at
0x0807E0B0 (§5.4). It shows the drive with this exact layout at the time of the V2.5.1 upgrade:
- `fs_type 1` (FAT12), `ssize 4096`, `csize 1`, `n_fatent 1981`;
- `volbase 63`, `fatbase 64`, `dirbase 65`, `database 69`.

Next to it the bootloader's FIL describes the open `1:/Scope.upp`:
- `fsize 1,201,321` (the size of `Scope.upp` in the workspace root);
- first cluster 6, directory sector 65.

### 1.5 USB mass storage (identity 28E9:0285)
| Item | Value | Evidence |
|---|---|---|
| Descriptors | VID 0x28E9 PID 0x0285, USB 2.00, all three strings "oscilloscope" (SCPI mode: 5345:1234) | data 0x08064D20 / 0x08064D9C |
| INQUIRY | vendor `GD32    `, product `Nand Flash      `, revision `1.00`, removable | sram_init 0x200006F4 |
| READ CAPACITY | last LBA 0x7FF, **block 4096** (the whole 8 MB chip, MBR included) | sram_init 0x20000724 |
| READ(10) / WRITE(10) | LBA = CDB bytes 3–5 (byte 2 ignored) × 4096. 4 KB at a time through the buffer at **0x2000E8D4**. A write is erase + 16 page programs. | code FUN_0803F640 (SCSI), FUN_08038D1C/D38 |
| Mode switch | settings byte **+0x165** (`DAT_20001DC5`): 1 = SCPI, 0 = drive, so it is saved in table.bin. Re-enumeration pulses PB1 (D+ pull-up). | code FUN_08021E70 → FUN_08021DF4 / FUN_08021E8C |
| Drive mode entered by | System p2 F1; holding System for 3.5 s (also sets the upgrade flag, FUN_08037594); factory "save table" | code |

FatFs does not remount after the PC has written the drive, and there is no locking between USB
access and FatFs on SPI0 (inferred).

---------------------------------------------------------------------------------------------------
## 2. Files

All file I/O goes through the single FIL at 0x2000D80C (code). Helpers:
- `FUN_0801C048(path, buf, len)`: open (read), read, close;
- `FUN_08047424(path, ptr[], len[], n)`: create-always, then write + sync for each segment, then close;
- `FUN_0803E498` / `FUN_0803E4B0`: open for read / open create-always;
- `FUN_080473F8`: write + sync.

| Path | Size (B) | Written by | Read by | When |
|---|---|---|---|---|
| `1:/system/` | dir | FUN_080388BC (f_mkdir) | — | factory init only |
| `1:/system/table.bin` | 2156 | FUN_08047480 | FUN_08040138 | read at boot; written at power-off (§2.1) |
| `1:/system/S1..S4.bin` (S8 if model contains 'E') | 492 | FUN_080409C4 | FUN_080403A4 | Save → Configure → Save / Recall |
| `1:/system/R1..R4.bin` | 336 or 636 | FUN_080407A8 | FUN_0803FF98 (boot) | Save → Ref wave → Save |
| `1:/image1..4.bmp` (8 with 'E') | 230,454 | FUN_0803C3B0 → FUN_080410A0 | — | Save → File → Image → Save |
| `1:/HDS2XX.bmp` | 230,454 | FUN_08040780 → FUN_080410A0 | — | hold Save ≈3.5 s (FUN_0803CE98) |
| `1:/wave1..4.csv` (8 with 'E') | ≈ 0.3 KB + 4000/8000 rows | FUN_08023CD4 (from FUN_080242C4) | — | Save → File → Wave → Save |
| `1:/txt.bin` | 0x674 read | PC / factory | FUN_0801C094 | factory menu 8 |
| `1:/<last 8 chars of serial>.bin` (here `1:/12345678.bin`) | 0x674 | FUN_080474F8 | cb_0803B7AC (opens it as `1:XXXXXXXX.BIN`) | factory paths, `:PRACTISE:TXT?` |
| `1:/Scope.upp` | — | PC | **bootloader only** (install, then f_unlink) | System → Upgrade sets flag word 0x0807D008 |

Notes on the table:
- Name tables (checked in the image): `"S1".."S8"` at 0x080481E0, `"R1".."R4"` at 0x08048200,
  `"wave1".."wave8"` at 0x08048210.
- The app's RW data has an unreferenced `"1:/HDS200.upp"` at 0x200000E8 (code/xref).

### 2.1 `table.bin` (settings struct)
**Format:** bytes 0x000–0x867 = RAM 0x20001C60–0x200024C7 (§4), then u32 LE checksum (§3) of
those 0x868 bytes (code FUN_08040138, FUN_08047480).

**Load** (boot only): if the checksum matches, 0x868 bytes are copied into RAM. Otherwise the
factory-init path runs.

**Save** (FUN_08047480) writes only when the checksum differs from `DAT_200024C8`. That value is not
reloaded at boot, so the first save after each boot always writes. Callers (code):
- the power key (FUN_08042AD0; the first press saves, holding switches off);
- auto power-off (FUN_0803F464);
- low battery (FUN_080375F4);
- factory "save table" (menu8_sub0_key);
- txt.bin import (FUN_0801C094).

There is **no periodic save**: settings changed over SCPI or in the UI survive only a clean power-off.

### 2.2 `S1..S8.bin` (Save → Configure)
**Format:** RAM 0x20001C60–0x20001E47 (0x1E8 bytes = struct +0x000..+0x1E7, i.e. user settings
without the factory block), then u32 checksum (§3) at +0x1E8. The checksum is also stored in RAM
0x20001E48 (code FUN_080409C4).

**Recall** (FUN_080403A4):
- File not found → popup only.
- Good checksum → copy and re-apply.
- Any other error → **full default settings** (FUN_08030468) (code).

### 2.3 `R1..R4.bin` (reference waveforms)
File = 0x24-byte header + n signed 8-bit samples. The header is RAM `0x20002928 + slot*0x24`, built
by FUN_0804091C (code):

| Off | Type | Content |
|---|---|---|
| 0x00 | u8 | source channel (0 CH1, 1 CH2) |
| 0x01 | char[10] | V/div text (FUN_08039B34; unit V or A), unbounded strcpy |
| 0x0B | u8 | timebase index (`DAT_20001D20`) |
| 0x0C | s16 | channel zero position in counts (`0x20001C74 + ch*0x30`) |
| 0x0E | 2 B | padding (not written) |
| 0x10 | f32 | `DAT_20001BE0` (points per column). **< 2.0 → n = 300 plain samples, else n = 600 = 300 (max, min) pairs** (FUN_0803B288) |
| 0x14 | u32 | first screen column (`DAT_2000015C`). Low 16 bits → FPGA 0x77/0x79/0x7B/0x7D (slot n → 0x77 + 2n) |
| 0x18 | u32 | last screen column (`DAT_20000160`). Low 16 bits → FPGA 0x78/0x7A/0x7C/0x7E |
| 0x1C | u32 | checksum (§3) of the n payload bytes |
| 0x20 | u32 | checksum (§3) of header bytes 0x00–0x1F |

**Save** (FUN_080407A8):
1. Refuses with a popup if the source channel is off.
2. Reads n samples from the FPGA. FUN_0803FEE0: reg 0x3A = 1, wait 0x3B, 1 dummy FIFO read, n reads, 0x4D = 1.
3. Writes [header][payload] and uploads the trace.

**Load** (FUN_0803FF98, normal boot via FUN_080394A8): both checksums must match. Then it writes the
column registers and uploads through FUN_08042B8C:
- 0x72 = slot, 0x73 = 1, then 301 words to 0x74, then 0x73 = 0;
- 600-sample case: words are `(s[2i+1]<<8)|s[2i]`;
- 300-sample case: words are `(s[i]<<8)|s[i]`;
- finally 0x75 = bitmask of slots shown (struct +0x15C..0x15F).

UI text: `"R%d:CH%d %s %s"` or `"R%d is empty"` (FUN_0803B170).

### 2.4 BMP screenshots (FUN_080410A0)
Fixed 54-byte header from 0x0802CBBC (checked in the image; hex `42 4d 36 84 03 00 … 40 01 00 00 10 ff ff ff 01 00 18 00`):

| Field | Value |
|---|---|
| bfSize | 230,454 |
| bfOffBits | 54 |
| biSize | 40 |
| width × height | 320 × **−240 (top-down)** |
| planes / bits | 1 / **24 bpp**, BI_RGB, no palette |
| biSizeImage | **0x00308400** (wrong; should be 0x38400) |
| resolution | 5000 × 5000 px/m |

**Pixels:** the FPGA screen readback, top row first.
1. 0xA5 = 1.
2. 40 chunks of 1920 pixels: 0xA1 = offset (step 0x780), 0xA0 = 1, wait for 0xA4, 1920 reads of 0xA3.
3. Each RGB565 word: 0x2A4A is replaced by 0x3ACF, then it is written as bytes
   B = (c & 0x1F) << 3, G = ((c >> 5) & 0x3F) << 2, R = (c >> 11) << 3.
4. 5760 bytes per write + sync.

Names: `1:/image%d.bmp` with %d = selected slot + 1, or the fixed `1:/HDS2XX.bmp`; both overwrite the
old file (code). FUN_0803C3B0 strcats an uninitialised 16-byte stack buffer onto the path (code, bug).

### 2.5 CSV export (FUN_080242C4 → FUN_08023CD4)
Name `1:/waveN.csv`. Source channel = `DAT_200002F8`. Lines end in CRLF. The text is built in the
framebuffer and written in ≤ 5000-byte chunks (code).

```
Channel\t\t\t  :,CH1                    (label strings: table 0x08048268, checked)
Frequency\t\t\t  :,<UI string>
Period \t\t\t  :,<UI string>
PK-PK\t\t\t\t  :,<UI string>
Average\t\t\t  :,<UI string>
Vertical pos\t\t  :,<eng(pos*Vdiv/25)>V
Probe attenuation\t  :,10X                 ("%.6fV/A" in current-probe mode)
Voltage per ADC value:,<eng(Vdiv/25)>V
Time interval\t\t  :,<"%.2f"uS of 1/sample rate>
<empty line>
index,CH1_Voltage(V)                       (or CH2_Voltage(V), CH1_Current(A), CH2_Current(A))
0,<value>                                   "%d,%.2f\r\n", 4000 or 8000 rows
```

**Value** = `(int8 sample − zero_pos[ch]) × V/div[ch] / 25`, using the double at `0x20001C88 + ch*0x30`
(code).

**FPGA sequence:**
1. 0x39 = 1, wait 0x4E.
2. Window (0, depth).
3. 0x3A = 1, wait 0x3B.
4. 600-sample chunks through FUN_0803FE94, which does 2 dummy FIFO reads per chunk.
5. 0x39 = 0, 0x4D = 1.

Values are printed with 2 decimals, so small V/div settings are quantised to 10 mV in the file
(inferred).

### 2.6 Factory-block files and transfers (contents in §5)

**`1:/txt.bin` import** (FUN_0801C094; factory menu 8, page 2, F3):
1. Saves table.bin.
2. Reads 0x674 bytes into 0x20001E50 **with no validation**.
3. FUN_08040730 (flash save + re-init flag), then FUN_080474F8 (export).

**Export `1:/%s.bin`** (FUN_080474F8):
- `%s` = `0x20001E70 + strlen(serial)`, i.e. the last 8 characters of the serial;
- content = the 0x674-byte factory block.

**`:PRACTISE:TXT?`** (cb_0803B7AC):
1. Calls FUN_08040730 and FUN_080474F8.
2. Sends `"%s.BIN,%d"`, then the raw 0x674 bytes over USB.
3. f_unlinks the file.

Its FIL lives on the stack (4 KB).

**`:DOWNload:TXT`** (cb_0802021C, practise.c):
1. Expects an IEEE-488.2 block in the framebuffer.
2. Checks "HDS200" at +0 and alphanumerics at +0x28 / +0x50.
3. Copies 0x674 bytes to 0x20001E50.

A timer (FUN_08020134) then calls **FUN_08040730 + FUN_080388BC (drive format)** about 3000 display
passes later, whether or not the check passed. `:DOWNload:STARt?` starts the same timer (code).

### 2.7 `1:/Scope.upp`
The app never opens it.
- System → Upgrade and the 3.5 s System hold only set word 0x0807D008 = 1 (code FUN_08037594,
  menu5_sub1_key).
- The bootloader installs and deletes the file [sib bootloader.md].
- Container (tools/upp_tool.py): bytes de-obfuscated by adding the repeating key 949490A191899192;
  CRC-32 at 0; "UpgradePack" at 0x14; 64-byte section entries at 0x20/0x60; model "HDS2202S_LS"
  at 0xA0.

---------------------------------------------------------------------------------------------------
## 3. The checksum used by table.bin, S*.bin and R*.bin (code FUN_08015C14, checked in disassembly)

```python
def owon_sum(data):                       # stored as u32 little-endian
    r = 0
    for b in data:
        r ^= ((b - 256 if b > 127 else b) << 8) & 0xFFFFFFFF   # LDRSB: byte is sign-extended
        for _ in range(8):
            r = ((r << 1) ^ 0x1021) if r & 0x8000 else (r << 1)
            r &= 0xFFFFFFFF                                  # never truncated to 16 bits
    return r
```
- The low 16 bits equal CRC-16/XMODEM. "123456789" → 0xB5A331C3 (XMODEM 0x31C3).
- All 32 bits are compared.
- The factory block in internal flash has **no checksum of its own**.

---------------------------------------------------------------------------------------------------
## 4. Settings struct 0x20001C60 (0x868 bytes)

Offsets are relative to 0x20001C60.
- Widths come from the load/store instructions: a disassembly scan of every literal-pool base +
  immediate offset in the code. They are "code" unless marked.
- Defaults come from FUN_08030468 and its callees (FUN_0802F580 channels, FUN_08042E2C trigger,
  FUN_08027B9C acquire/timebase, FUN_0803DA60 measure, FUN_0803946C refs, FUN_0802A37C generator,
  FUN_080448DC math).
- Bytes not listed are never accessed (padding or unused).

### 4.1 General
| Off | RAM | Type | Meaning | Evidence |
|---|---|---|---|---|
| +000 | 1C60 | u8 | device mode: 0 scope, 1 generator, 2 DMM (default 0) | code FUN_0801C520, FUN_08030468 |
| +008 | 1C68 | u8 | UI language: 0 zh-CN, 1 English, 2 Russian, 3–6 Latin-script European, 7 Japanese. Skips languages disabled at +0x2B8 | code FUN_080416BC, FUN_0803F250 |

### 4.2 Channels: CH1 at +0x010, CH2 at +0x040 (stride 0x30)
| Off (CH1/CH2) | Type | Meaning (default) | Evidence |
|---|---|---|---|
| +010 / +040 | u8 | display on (1) | code scpi_DISPlay, FUN_0802F580 |
| +014 / +044 | s32 | zero position in ADC counts, 25 per division (+50 / −50) | code scpi_OFFSet, FUN_0802F580 |
| +018 / +048 | s32 | coupling 0 DC, 1 AC, 2 GND (0) | code scpi_COUPling, FUN_08023344 |
| +01C / +04C | s32 | bandwidth limit 0 off, 1 on (0) | code scpi_BANDwidth |
| +020 / +050 | u8 | voltage probe index: 0 1X, 1 10X, 2 100X, 3 1000X, 4 10000X (1 = 10X) | code FUN_0802ED9C, table 0x08047E94 = {1,10,100,1000,10000} |
| +024 / +054 | f32 | 1/probe factor (V mode), or sensitivity in A mode | code FUN_0802ED9C, cb_0801A0E4 |
| +028 / +058 | f64 | V/div at the probe tip [sib scpi.md: possible conflict with NOTES, open] | code scpi_SCALe, FUN_08023A2C |
| +030 / +060 | u8 | V/div index. µV per count = table 0x08047F94[i]; usable 4..13 = 10 mV..10 V/div at 1X (7 = 100 mV) | code FUN_08023804, FUN_0802D26C |
| +034 / +064 | u32 | derived: probe factor × µV per count | code FUN_08023804, FUN_0802ED9C |
| +038 / +068 | u8 | current-probe index (used instead of +020 in A mode) | code FUN_0802ED9C |
| +039 / +069 | u8 | probe unit: 0 V, 1 A | code FUN_0801A1AC |

### 4.3 Trigger
| Off | Type | Meaning (default) | Evidence |
|---|---|---|---|
| +070 | u8 | source 0 CH1, 1 CH2 (0) | code scpi_SOURce, FUN_08042E2C |
| +071 | u8 | coupling 0 DC, 1 AC (0) | code |
| +072 | u8 | edge 0 rise, 1 fall (0) | code FUN_08021468 |
| +073 | u8 | sweep 0 auto, 1 normal, 2 single (0) | code scpi_SWEep |
| +074 | s32[2][2] | level in counts `[source][coupling]`: +074 CH1 DC, +078 CH1 AC, +07C CH2 DC, +080 CH2 AC. FPGA 0x33–0x36 = level and level − 12 (rise) or level + 12 and level (fall) | code FUN_08021654, FUN_08021468, disasm FUN_08042E2C |
| +088 | f64[2][2] | the same levels in volts: +088, +090, +098, +0A0 | code FUN_08021654 |

### 4.4 Acquire and horizontal
| Off | Type | Meaning (default) | Evidence |
|---|---|---|---|
| +0A8 | u8 | acquire mode 0 sample, 1 peak (0) | code scpi_MODe 0x0801C410 |
| +0A9 | u8 | depth 0 = 4K, 1 = 8K (0) | code scpi_DEPMem |
| +0B0 | s32 | horizontal offset in counts, 25 per division (0) | code FUN_08027B9C |
| +0B8 | s64 | +0B0 × `DAT_20000100` (derived, 64-bit) | code FUN_08027B9C |
| +0C0 | u8 | timebase index into the RAM table 0x20001B48 (default `DAT_2000011A`) | code |
| +0C8 | 64-bit | cached value from FUN_0803C608 (readout-window setup) | code; meaning inferred |
| +0D0 | u8 | XY mode (0) | code |
| +0D4 | s32 | refresh 0 High, 1 Low → FPGA 0x76 (0) | code |
| +0D8 | s32 | on-screen frequency counter (0) | code |

### 4.5 Measure and cursors
| Off | Type | Meaning | Evidence |
|---|---|---|---|
| +0E0 / +0E4 | s32 | voltage cursors Y1 / Y2 (screen rows, clamped 1..199) | code FUN_08013FA8 |
| +0E8 / +0EC | s32 | time cursors X1 / X2 (columns 0..300) | code FUN_08013E64 |
| +0F0 | u8 | cursor channel (0 CH1, 1 CH2) | code menu2_sub2_key |
| +0F1 | u8 | cursor type: 0 voltage on CH1, 1 voltage on CH2, 2 time, 3 off (default 3) | code menu2_sub2_key, FUN_0803DA60 |
| +0F4 | s32 | measurement panel shown (0) | code scpi :MEASurement:DISPlay |
| +0F8 / +128 | u32[12] ×2 | CH1 / CH2 measurement items shown (stride 0x30) | code FUN_0803DA60 (disasm), FUN_0802CC48 |
| +158..+15B | u8 ×4 | Wave Calc (math) settings, clamped ≤1, ≤1, ≤4, ≤7 (defaults 0, 1, 4, 0). Only on models with feature flag +0x2CF (not this one) | code FUN_08044694, FUN_080448DC; meaning inferred |
| +15C..+15F | u8 ×4 | R1–R4 shown | code FUN_08033B60 |

### 4.6 System and DMM
| Off | Type | Meaning | Evidence |
|---|---|---|---|
| +160 | u8 | brightness index n → (n+1)×10 % (factory init 5) | code FUN_080413C4, FUN_080388BC |
| +161 | u8 | backlight time index (3) | code FUN_0804135C |
| +162 | u8 | menu time index (1) | code FUN_080415A0 |
| +163 | u8 | buzzer / key click (1) | code FUN_0804148C |
| +164 | u8 | auto power-off index (1) | code FUN_0804180C |
| +165 | u8 | USB mode: 1 SCPI, 0 drive (1) | code FUN_08021E70 |
| +166 / +167 | u8 | DMM state flags (+167 cleared when DMM mode is entered) | code FUN_080196E4; meaning open |
| +168 | u8 | DMM voltage function 0 mV, 1 V | code; [sib dmm_and_generator.md] |
| +169 | u8 | DMM current function 0 µA, 1 mA, 2 A | code; [sib] |

### 4.7 Signal generator block (+0x170 = 0x20001DD0, pointer `DAT_200007C4`)
Field meanings are code-verified in [sib dmm_and_generator.md §2.1]; the widths were checked here.

| Off | Type | Meaning (default from FUN_0802A37C) |
|---|---|---|
| +170 | u8 | waveform 0 sine, 1 square, 2 ramp, 3 pulse, 4 arbitrary (0) |
| +178 | f64 | frequency in µHz (1e9 = 1 kHz) |
| +180 | f64 | period in ns |
| +188 / +18C / +190 | s32 | amplitude mVpp (1000) / mVrms / dBm-type |
| +194 / +198 / +19C | s32 | offset (0) / high (+500) / low (−500), mV |
| +1A0..+1AC | s32 | working copies used when the load changes |
| +1B0 / +1B4 | s32 | ramp symmetry / pulse duty. The default duty is 5000, so the unit is probably 0.01 % (inferred); [sib] says ‰ |
| +1B8 / +1C0 / +1C8 | f64 | pulse width / rise / fall, ns |
| +1D0 | u32 | output on (0) |
| +1D4 | u32 | High-Z load (1) |
| +1D8 | s32 | square duty (stored, never used) |
| +1DC | s32 | load in Ω (50) |
| +1E1 | u8 | arbitrary waveform index |

### 4.8 Tail
| Off | Type | Meaning | Evidence |
|---|---|---|---|
| +1E8 | u32 | checksum of the last S*.bin saved or recalled | code FUN_080409C4 |
| **+1F0..+863** | 0x674 B | **factory block (§5.3)**, saved with the settings in table.bin | code |
| +864 | u32 | save counter: incremented per table.bin save only while the factory flag `DAT_20000324` is set | code FUN_08047480 |
| (+868) | u32 | table.bin checksum (RAM 0x200024C8; not reloaded at boot) | code |

---------------------------------------------------------------------------------------------------
## 5. Internal flash 0x0807D000–0x0807FFFF

| Range | Content | Writer | Reader |
|---|---|---|---|
| 0x0807D000–0x0807D00F | param block (§5.1) | app FUN_0804075C: erase 2 KB page, program 12 B. Bootloader `param_save`: 2 KB from RAM 0x2000F58C | app FUN_08040190 (12 B, boot); bootloader `param_load` (16 B) |
| 0x0807D010–0x0807D7FF | 0xFF (the app erases the page and writes only 12 B) | — | — |
| 0x0807D800–0x0807DE73 | **factory block**, 0x674 B = RAM 0x20001E50 (§5.3) | app FUN_08040730 → FUN_0804069C; bootloader `info_save` | app FUN_0801C080 (only inside FUN_080388BC); bootloader `info_load` |
| 0x0807DE74–0x0807FFFF | stale RAM, never read (§5.4) | the same writers | — |

Page size 2 KB (FUN_08038E00 steps 0x800). FUN_0804069C issues one erase per 1 KB, so each page is
erased twice (code). Interrupts are off during the save (code).

### 5.1 Param block (0x0807D000)
| Word | App RAM | Meaning | Evidence |
|---|---|---|---|
| 0 | 0x200019E8 | **CRC-32** (zlib, init −1, final xor) over app flash 0x0800C800–0x0807CFFF, then FPGA flash 0x000000–0x176FFF (1.5 MB) | code FUN_0802FEA4. Dump: V2.5.1 value 0x55E508C1 = CRC of the dump's app region + `extracted/fpga_bitstream.bin` padded with 0xFF (verified by the script) |
| 1 | 0x200019EC | **re-init flag**. Set by FUN_08040730 and by the bootloader after an upgrade [sib]. When non-zero at boot: clear it, then FUN_080388BC | code FUN_0803F250, FUN_08040730 |
| 2 | 0x200019F0 | **upgrade flag**: 1 → bootloader installs `1:/Scope.upp` | code menu5_sub1_key, FUN_08037594; [sib] |
| 3 | (bootloader only) | serial hook. If in [1e4, 3.5e4), [1e5, 3.5e5), … the bootloader writes it as the serial string at factory block +0x28, sets word 1 and resets it to 0xFFFFFFFF | [sib bootloader.md §1.2] |

Word 0 is recomputed only inside FUN_080388BC (factory init). It is shown as "CRC:%X" in About and
by `:PRACTISE:CRC?` (code FUN_080276A4, cb_0803BE60). The bootloader writes the app-only CRC after an
install and never checks it [sib].

### 5.2 Lifecycle (who copies what, when)
1. **Boot** (FUN_0803F250):
   1. Read the param block.
   2. If (key code `DAT_200000C8` == 0x359) **or** table.bin is missing or bad **or** word 1 ≠ 0:
      - word 1 = 0 (rewrite block);
      - **FUN_080388BC** = `f_mkfs("1:")` + mount, mkdir `1:/system`, factory block ← flash 0x0807D800,
        default settings (FUN_08030468), display/system defaults (5, 3, 1, 1, 1, USB = SCPI), SPI1 init,
        CRC (word 0 rewritten if it changed).
   3. Otherwise apply the table.bin settings (which include its copy of the factory block).
2. **Factory-block save** FUN_08040730:
   - word 1 = 1, rewrite the param block;
   - erase 0x0807D800–0x0807FFFF and program 10 KB from RAM 0x20001E50 (**the 0x674 length argument
     is ignored**, verified in disassembly 0x0804069C/0x0804073C).
   - So the **next boot runs the factory-init path** (drive formatted, user settings reset).
   - Callers (code): `:SERial` (FUN_0801C6A8), `:PRACTISE:TXT?`, the `:DOWNload` timer
     (FUN_08020134), factory menu 8, txt.bin import, factory temperature-coefficient sequence
     (FUN_0800EC9C), DMM/AWG PC calibration (FUN_0802FBA0), factory knob-mode exit (FUN_08019618),
     FUN_0802EB58.
3. **User Auto-Calibration** (FUN_0802D26C; System menu; SCPI `:Selfcorrec` 0x0801ABB4 and `AUT` 0x08041350 [sib scpi.md]):
   - re-measures the four offset tables (§5.3) and the temperature reference;
   - then loads defaults (FUN_08030468);
   - writes **no flash**. The result persists only through table.bin (next clean power-off) and is lost
     at the next factory init. The flash copy holds the factory values.
4. **Upgrade** [sib]: the bootloader writes the new version string at block +0x14, `info_save`s 10 KB
   from its RAM and sets word 1. The app's first boot then runs FUN_080388BC, so **every firmware
   upgrade formats the drive** and resets the settings (code path; consistent with word 1 = 0 in the
   post-upgrade dump).

### 5.3 Factory block layout (RAM 0x20001E50, flash 0x0807D800, struct +0x1F0)
Offsets relative to the block (add 0x1F0 for the struct offset).

**Identity**

| Off | Type | Meaning | Evidence |
|---|---|---|---|
| 000 | char[8] | "HDS200 " magic (checked by `:DOWNload:TXT`) | code cb_0802021C |
| 008 | u16[6] | "F3A41-" stored one char per u16; no code reads it | dump; meaning open |
| 014 | char[20] | firmware version, `*IDN?` and About (written by the bootloader on upgrade) | code FUN_0801D708, FUN_080276A4; [sib] |
| 028 | char[20] | serial (`:SERial` strcpy has no length check → can overrun 03C) | code FUN_0801C6A8 |
| 03C | char[20] | hardware model "HDS2202S_LS". Every variant test reads chars 4–6 / "_LS" / 'S' / 'E' / 'U' | code FUN_08016C90..FUN_08016EA8 |
| 050 | char[20] | display model (`*IDN?`) | code FUN_0801D708 |
| 064 | char[20] | vendor "OWON" | code FUN_0801D708 |
| 119 | char[] | front-end revision "V1" / "V2" → selects the V/div relay/gain table 0x08048001 (V1) or 0x0804802E (V2) on HDS2x2 LS boards | code FUN_0803BA08, FUN_08012960 |
| 12D | 6 B | `4c 4c 50 ab f6 8d`, not referenced | dump |
| 133 | char[20] | alternate version text (if +079) | code FUN_080276A4 |
| 147 | char[] | alternate CRC text (if +078) | code FUN_080276A4 |

**Flags and variant bytes**

| Off | Type | Meaning | Evidence |
|---|---|---|---|
| 078 / 079 / 07A | u8 | About: show alt CRC text / use alt version / hide model line | code FUN_080276A4 |
| 07B | u8 | run the LS ADC alignment (FUN_080282B8) when scope mode starts; cleared by the power-on key combo | code FUN_0800DF18, FUN_0803F250 |
| 07C / 07D | u8 | display-controller init variant: FUN_08041F50(0) / FUN_08041F50(1), else FUN_0803C344 | code FUN_0803F250; meaning inferred |
| 07E | u8 | AWG flatness model (1 = multiplicative, 0.01 % units) | code FUN_0801E70C |
| 07F | u8 | math / Wave Calc enable for models 4 / 5 / 7 / −5 | code FUN_080449A4 |
| 080 | u8 | temperature compensation override (0 → off on _LS boards) | code FUN_08016544 |
| 082 | u8 | set to 1 by FUN_08016DC4 (stub called from the channel menu) | code |
| 08C | u8 | 1, not referenced | dump |
| 0C8..0CF | u8[8] | language enabled, per language | code FUN_0803F250, FUN_080416BC |
| 118 | u8 | factory default language (copied from +008 of the struct at factory init) | code FUN_080388BC |
| 1E6 | u8 | 'U' → alternate variant (FUN_08016E44) | code |
| 1E7 | u8 | LCD variant 'U' / 'Z' / other (SPI form of FPGA 0xFC) | code FUN_0803C344, FUN_0804453C |
| 1E8 | u8 | LCD register 0x1E value (knob-adjustable) | code FUN_0803069C |
| 1E9 | u8 | 'U' → frequency display from FPGA 0xD4/0xDE | code FUN_08042EB0 |
| 1EA | s8 | ADC data-capture delay, packed (hi 3 bits, lo 3 bits) → FPGA 0xD0 (signed) | code FUN_0800E080, FUN_08027B9C |

**Scope front end** (u16[16] per channel, indexed by V/div index; entries 4..13 used)

| Off | RAM | Meaning | Evidence |
|---|---|---|---|
| 1FA / 21A | 204A / 206A | CH1 / CH2 position-DAC code with the zero line at **−3 div** (position −75) | code FUN_0802D26C, FUN_0803F020 |
| 23A / 25A | 208A / 20AA | CH1 / CH2 DAC code at **+3 div** | code FUN_0802D26C, FUN_0803F020 |
| 27A / 29A | 20CA / 20EA | CH1 / CH2 **ADC gain index** (LS: low byte 0..0x7F) → serial words to ADC regs 2/5/8/0xB/0xE (table 0x080487E8) and reg 0x11 (table 0x080486E8). Other boards: FPGA gain word | code FUN_08023344, FUN_0803D3A8 |
| 4BC / 4DC | 230C / 232C | non-LS only: alternative −3 div tables with one channel on | code FUN_08023804, FUN_0803F020 |
| 4FC / 51C | 234C / 236C | non-LS only: gain trim → FPGA 0x59 / 0x5A (0x400 = GND) | code FUN_08023344 |

**Position-DAC formula** (code FUN_08023574 + FUN_08023804), written to FPGA 0x50 / 0x51:
`DAC = lo[v] + (hi[v] − lo[v]) × (75 + pos) / 150 + tempcomp(ch)`, with pos = struct +014/+044
in counts. Knob calibration clamps both tables to 10..30000 (FUN_0803F020).

**Interleave / matching** (one channel on uses both ADC cores)

| Off | RAM | Type | Meaning | Evidence |
|---|---|---|---|---|
| 4B0 / 4B8 | 2300 / 2308 | s16 | core offset trim at −3 / +3 div. Interpolated by \|pos+75\|/150 → FPGA 0xB3 (CH1 only) or −value → 0xB2 (CH2 only); clip limits 0xB4–0xB7 derived | code FUN_08023574, FUN_0803EE30 |
| 4BA / 4BB | 230A / 230B | u8 | non-LS ADC parameter (both channels / one channel) → FUN_0800E004(4) | code FUN_0800E040 |
| 668 | 24B8 | s16 | CH2 − CH1 gain difference ('U' variant only) | code FUN_08023344 |

**Trigger-position tables**: 5 tables × 36 entries {s16 coarse, s16 fine} (code FUN_08039D7C).
- Table by "ADC samples per FPGA clock" (0x08047E80 = {0, 1, 2, 4}):

  | Off | RAM | Samples per clock |
  |---|---|---|
  | 2BA | 210A | 0 |
  | 34A | 219A | 1 |
  | 3DA | 222A | 2 |
  | 53C | 238C | 4 |
  | 5CC | 241C | none of these |

- Entry 0..21 = decimation ratio from 0x08047E54 {2, 3, 4, 5, 8, 10, 13, 20, … 2000}. The fine value is
  forced to 0 when decimating.
- Entry 22..35 = interpolation ratio from 0x08047E44 {0, 1, 2, 3, 4, 5, 7, 8, 10, 13, 20, 25, 40, 50}.
  Ratios 80 / 100 (index 36 / 37) would run into the next table.
- Use: coarse (+ an interpolation term) → FPGA 0x24 (the return value of FUN_08039D7C); fine is added
  to `DAT_20000164`.
- Knob mode (`DAT_2000016C`) edits the current entry with a ±5000 clamp.
- **FUN_08027C68 overwrites** the entries for decimation ≥ 40 (table 0), ≥ 50 (table 2), ≥ 80
  (tables 3, 4) with coarse = 2 × ratio, fine = 0, at every settings apply. On this board it also
  sets table 0 entry "i7" to (−47, 150). So only the fast-timebase entries are real calibration.

**Signal generator** (meanings in [sib dmm_and_generator.md §2.6]; code FUN_0801E70C, FUN_0802A0CC)

| Off | RAM | Type | Meaning |
|---|---|---|---|
| 1EC | 203C | s16 | flatness at 30 MHz (0.01 %) |
| 1EE..1F8 | 203E..2048 | s16[6] | flatness at 1 / 5 / 10 / 15 / 20 / 25 MHz |
| 46A | 22BA | u16 | number of amplitude ranges (forced to 2 at boot) |
| 46C | 22BC | u16[5] | range code → FPGA 0x54 |
| 476 | 22C6 | {u16 mVpp, u16 code}[10] | amplitude points → FPGA 0x5B (interpolated within a range) |
| 4A0..4AC | 22F0..22FC | s32 ×4 | offset points P0, C0, P1, C1 → FPGA 0x56 |
| 4B4 | 2304 | s32 | square edge length N (100..2500, else 1800) |

**Temperature, DMM, misc**

| Off | RAM | Type | Meaning | Evidence |
|---|---|---|---|---|
| 65C | 24AC | s32 | temperature reference (raw reading from FUN_08040374) at the last auto-cal | code FUN_0802D26C |
| 660 / 664 | 24B0 / 24B4 | s32 | CH1 / CH2 position-DAC temperature coefficient: ΔDAC × 1000 / ΔT from a two-temperature factory sequence. Compensation = coef/1000 × (T − Tref), \|c\| ≤ 100, forced to 0 on _LS boards unless +080 is set | code FUN_0800EC9C, FUN_08016544 |
| 66C | 24BC | s32 | DMM zero offset for function 4 (×1e-4; capacitance per [sib]); set in factory mode | code FUN_08014460, FUN_08035B7C |
| 670 | 24C0 | s32 | 0x55 → the LS ADC timing init uses the high 3-bit field of +1EA instead of the low one | code FUN_0803CF60, menu8_sub0_key |

### 5.4 The tail after 0x674 (dump)
Neither firmware reads past the factory block. What sits there depends on the last writer:
- **App FUN_08040730**: a raw image of RAM 0x20001E50–0x2000464F, i.e. the rest of the struct, UI
  state and the top rows of the 4-bpp framebuffer.
  - The V2.3.0 backup has this. Its 0x22 / 0x33 / 0x44 runs at flash +0x10E0.. are framebuffer pixels.
  - So the last writer before the upgrade was the app: a factory cal / serial save.
- **Bootloader `info_save`**: its RAM 0x20000DC0 + 10 KB [sib].
  - The V2.5.1 backup has this: a FATFS object at 0x0807E0B0, its FAT sector window (winsect 64), and
    the FIL of `Scope.upp` at 0x0807F0E0.
  - This is how §1.4 knows the drive layout.

---------------------------------------------------------------------------------------------------
## 6. This unit decoded

Command (read-only; the second file is the full post-upgrade dump):
```
python -I analysis/device/decode_cal_flash.py backups/mcu_20261030_024731/settings_cal_0x0807D000.bin \
       backups/mcu_after_v2.5.1/flash.bin --fpga extracted/fpga_bitstream.bin
```
The script also decodes a `table.bin` copied off the drive in USB-drive mode. It recognises the file
by size and verifies its checksum.

Output for the **post-upgrade (V2.5.1) dump**:
```
== file
  type                                                           internal flash 0x0807D000-0x0807FFFF (from full dump)

== 0x0807D000 block
  word0 CRC-32 (app 0x0800C800-0x0807CFFF + FPGA flash 0-0x176FFF) 0x55E508C1
  word1 re-init flag (DAT_200019EC; 1 = reload cal from flash + defaults + format drive) 0
  word2 upgrade flag (DAT_200019F0; 1 = bootloader installs 1:/Scope.upp) 0
  word3 bootloader serial hook (0xFFFFFFFF = none)               0xFFFFFFFF
  bytes 0x010-0x7FF                                              all 0xFF
  word0 check vs app region + fpga_bitstream.bin                 0x55E508C1 MATCH
  CRC-32 of app region alone (bootloader-style)                  0x08BEBF02

== identity
  +000 magic                                                     'HDS200 '
  +008 6 x u16 (unreferenced)                                    0046 0033 0041 0034 0031 002D  as text: 'F3A41-'
  +014 firmware version (*IDN?, About)                           'V2.5.1'
  +028 serial                                                    '12345678'
  +03C hardware model (variant checks)                           'HDS2202S_LS'
  +050 display model                                             'HDS2202S'
  +064 vendor                                                    'OWON'
  +119 "V1"/"V2" variant text                                    'V2'
  +12D unreferenced bytes                                        4c 4c 50 ab f6 8d
  +133 alternate version text                                    ''
  +147 alternate CRC text                                        ''

== flags
  +078 About shows alt CRC text                                  0
  +079 use alt version text                                      0
  +07A hide model line in About                                  0
  +07B LS ADC alignment at boot (FUN_080282B8)                   1
  +07C display init A (FUN_08041F50(0))                          1
  +07D display init B                                            0
  +07E AWG flatness mode (1 = multiplicative)                    1
  +07F math feature flag (models 4/5/7/-5)                       0
  +080 temperature-comp override                                 0
  +082 flag set by FUN_08016DC4                                  0
  +08C unreferenced byte                                         1
  +0C8 languages enabled                                         zh-CN=1 en=1 ru=1 eu3=1 eu4=1 eu5=1 eu6=1 ja=1
  +118 factory default language                                  1
  +1E6 'U' variant byte                                          0x00 '\x00'
  +1E7 LCD variant                                               0x5A 'Z'
  +1E8 LCD register 0x1E value                                   0x70
  +1E9 frequency-counter variant ('U' = 0xD4/0xDE pair)          0x55 'U'
  +1EA ADC capture delay (FPGA 0xD0), packed hi3:lo3             6  (hi 0, lo 6)

== front end per V/div (u16; index 4..13 used)
  idx V/div    CH1@-3  CH1@+3  span  CH2@-3  CH2@+3  span | gainidx CH1 CH2 | CH1 g2/g11   CH2 g2/g11
   0  5mV          0       0      0       0       0      0 |     0   950 |  1592/ 9998   1607/10478
   1  5mV          0       0      0       0       0      0 |     0     0 |  1592/ 9998   1592/ 9998
   2  5mV          0       0      0       0       0      0 |     0     0 |  1592/ 9998   1592/ 9998
   3  5mV          0       0      0       0       0      0 |     0     0 |  1592/ 9998   1592/ 9998
   4  10mV     15165   14904   -261   15155   14894   -261 |    92    71 |  1588/ 9870   1632/11278
   5  20mV     15296   14767   -529   15313   14792   -521 |   102    81 |  1573/ 9390   1617/10798
   6  50mV     15682   14377  -1305   15724   14427  -1297 |    97    77 |  1619/10862   1649/11822
   7  100mV    16318   13716  -2602   16418   13825  -2593 |    97    77 |  1619/10862   1649/11822
   8  200mV    17638   12371  -5267   17791   12585  -5206 |    96    77 |  1556/ 8846   1649/11822
   9  500mV    15166   14906   -260   15154   14896   -258 |    92    71 |  1588/ 9870   1632/11278
  10  1V       15295   14768   -527   15312   14792   -520 |    99    81 |  1603/10350   1617/10798
  11  2V       15548   14503  -1045   15597   14544  -1053 |    99    81 |  1603/10350   1617/10798
  12  5V       16332   13709  -2623   16414   13822  -2592 |    98    77 |  1540/ 8334   1649/11822
  13  10V      17631   12348  -5283   17801   12550  -5251 |    99    78 |  1603/10350   1570/ 9294
  14  10V          0       0      0       0       0      0 |     0     0 |  1592/ 9998   1592/ 9998
  15  10V          0       0      0       0       0      0 |     0     0 |  1592/ 9998   1592/ 9998

== non-LS tables (not used on _LS boards)
  +4BC CH1 alt offset @-3div (1 ch on)                           0 0 0 0 15180 15325 15740 16445 17774 15179 15323 15601 16424 17830 -1 -1
  +4DC CH2 alt offset @-3div                                     1981 0 1 0 15169 15310 15731 16401 17752 15170 15313 15589 16405 17781 -8 -1
  +4FC CH1 gain trim FPGA 0x59                                   -1 -1 -1 143 1014 1008 1012 128 1008 128 128 128 128 128 5889 384
  +51C CH2 gain trim FPGA 0x5A                                   950 6913 448 -8163 40 1010 1008 1008 1008 128 128 128 128 990 704 -8147
  +4BA / +4BB ADC param (both ch / one ch)                       32 / 32

== interleave / channel matching
  +4B0 one-channel core offset trim @-3div (s16)                 0
  +4B8 one-channel core offset trim @+3div (s16)                 0
  +668 CH2-CH1 gain difference (s16, U variant)                  -1

== trigger-position tables {coarse, fine} (s16)
  +2BA adc/clk=0 [00..08]                                        z2:-6/0  z3:-5/0  z4:0/0  z5:0/0  z8:5/0  z10:10/0  z13:16/0  z20:30/0  z25:40/0
  +2BA adc/clk=0 [09..17]                                        z40:80/0  z50:100/0  z80:160/0  z100:200/0  z125:250/0  z200:400/0  z250:500/0  z400:800/0  z500:1000/0
  +2BA adc/clk=0 [18..26]                                        z800:1600/0  z1000:2000/0  z1250:2500/0  z2000:4000/0  i0:-7/0  i1:45/1592  i2:-110/1  i3:-88/1  i4:-59/1
  +2BA adc/clk=0 [27..35]                                        i5:-49/0  i7:-47/150  i8:-32/7  i10:-28/5  i13:-24/0  i20:-39/5  i25:-33/0  i40:-23/19  i50:-20/25
  +34A adc/clk=1 [00..08]                                        z2:0/0  z3:-6/0  z4:0/0  z5:0/0  z8:0/0  z10:9/0  z13:0/0  z20:0/0  z25:39/0
  +34A adc/clk=1 [09..17]                                        z40:80/0  z50:100/0  z80:160/0  z100:200/0  z125:250/0  z200:400/0  z250:500/0  z400:800/0  z500:1000/0
  +34A adc/clk=1 [18..26]                                        z800:1600/0  z1000:2000/0  z1250:2500/0  z2000:4000/0  i0:0/0  i1:-12/0  i2:-112/0  i3:0/0  i4:-60/1
  +34A adc/clk=1 [27..35]                                        i5:0/0  i7:0/0  i8:0/0  i10:-29/5  i13:0/0  i20:-40/5  i25:0/0  i40:-24/19  i50:0/0
  +3DA adc/clk=2 [00..08]                                        z2:-16/0  z3:0/0  z4:0/0  z5:-8/0  z8:0/0  z10:3/0  z13:0/0  z20:22/0  z25:0/0
  +3DA adc/clk=2 [09..17]                                        z40:0/0  z50:100/0  z80:160/0  z100:200/0  z125:250/0  z200:400/0  z250:500/0  z400:800/0  z500:1000/0
  +3DA adc/clk=2 [18..26]                                        z800:1600/0  z1000:2000/0  z1250:2500/0  z2000:4000/0  i0:0/0  i1:-20/0  i2:-119/0  i3:0/0  i4:0/0
  +3DA adc/clk=2 [27..35]                                        i5:-58/0  i7:0/0  i8:0/0  i10:-37/4  i13:0/0  i20:-48/4  i25:0/0  i40:-33/19  i50:-29/22
  +53C adc/clk=4 [00..08]                                        z2:-26/0  z3:0/0  z4:-20/0  z5:0/0  z8:-36/0  z10:-6/0  z13:0/0  z20:11/0  z25:0/0
  +53C adc/clk=4 [09..17]                                        z40:65/0  z50:0/0  z80:160/0  z100:200/0  z125:250/0  z200:400/0  z250:500/0  z400:800/0  z500:1000/0
  +53C adc/clk=4 [18..26]                                        z800:1600/0  z1000:2000/0  z1250:2500/0  z2000:4000/0  i0:11008/9728  i1:-30/0  i2:13365/54  i3:-80/66  i4:14848/19259
  +53C adc/clk=4 [27..35]                                        i5:-44/120  i7:-74/165  i8:8730/7708  i10:-48/-5  i13:-67/-64  i20:-61/4  i25:-52/0  i40:29297/29811  i50:-39/14
  +5CC other [00..08]                                            z2:-46/0  z3:25214/0  z4:-42/0  z5:-20374/0  z8:-35/0  z10:-24411/0  z13:-21853/0  z20:7/0  z25:32686/-32384
  +5CC other [09..17]                                            z40:41/0  z50:-31909/0  z80:160/0  z100:200/0  z125:250/0  z200:400/0  z250:500/0  z400:800/0  z500:1000/0
  +5CC other [18..26]                                            z800:1600/0  z1000:2000/0  z1250:2500/0  z2000:4000/0  i0:-3343/0  i1:-6675/0  i2:-6161/0  i3:-126/0  i4:0/0
  +5CC other [27..35]                                            i5:-88/0  i7:-118/109  i8:-30976/915  i10:0/0  i13:-68/-64  i20:0/0  i25:-72/0  i40:0/0  i50:0/0

== signal generator
  flatness 1/5/10/15/20/25/30 MHz (0.01 %)                       67 166 371 690 1107 1618 2312
  +46A range count                                               2
  +46C range codes FPGA 0x54 (u16[5])                            7800 2700 65535 65535 0
  +476 amplitude points (first 2n used)                          20 mVpp->1326, 500 mVpp->32799, 501 mVpp->5686, 5000 mVpp->56848
  +4A0 offset points (mV->DAC)                                   -1000->7807, 1000->4698, 0 V -> 6253
  +4B4 square edge N (samples)                                   1800

== temperature / DMM / misc
  +65C temperature reference (raw, at last auto-cal)             983
  +660 / +664 offset-DAC temp coefficient CH1 / CH2 (x1000 per raw unit) -1 / -1
  +66C DMM capacitance zero (x1e-4)                              130
  +670 ADC timing select (0x55 = use high field)                 0x55

== tail 0x0807DE74-0x0807FFFF (not read by either firmware)
  origin                                                         bootloader info_save (RAM 0x20000DC0 + 10 KB): FATFS object at +0x8B0
  FATFS @0x0807E0B0                                              fs_type 1 drv 1 csize 1 n_fats 1 n_rootdir 512 ssize 4096 n_fatent 1981 fsize 1 volbase 63 fatbase 64 dirbase 65 database 69 winsect 64
  FIL @0x0807F0E0                                                flag 0x03 fptr 1201321 fsize 1201321 sclust 6 clust 299 dsect 366 dir_sect 65
  size                                                           8588 bytes
```
The **V2.3.0 backup** decodes identically except for these rows (the script's diff section):
```
  [file] type
      old: internal flash 0x0807D000-0x0807FFFF
      new: internal flash 0x0807D000-0x0807FFFF (from full dump)
  [0x0807D000 block] word0 CRC-32 (app 0x0800C800-0x0807CFFF + FPGA flash 0-0x176FFF)
      old: 0x316AC87C
      new: 0x55E508C1
  [identity] +014 firmware version (*IDN?, About)
      old: 'V2.3.0'
      new: 'V2.5.1'
  [tail 0x0807DE74-0x0807FFFF (not read by either firmware)] origin
      old: app FUN_0804069C: RAM 0x20001E50-0x2000464F image (stale app RAM)
      new: bootloader info_save (RAM 0x20000DC0 + 10 KB): FATFS object at +0x8B0
```

### 6.1 Reading the numbers
- **Offset DAC**:
  - The span (+3 div code − −3 div code) is negative: a higher DAC code moves the trace down.
  - It scales with the attenuator gain step: about −261 / −529 / −1305 / −2602 / −5267 for
    10 / 20 / 50 / 100 / 200 mV.
  - The pattern repeats for 0.5–10 V (second attenuator range).
  - DAC counts per division = span / 6. For example 100 mV/div ≈ 434 per division, which matches the
    "~434 per division" in NOTES (at 1 V/div with 10X).
  - Cross-check: CH1 at index 7 with the default position +50 gives
    16318 + (−2602 × 125) / 150 = 14150 = **0x3746**. That is exactly the FPGA 0x50 value NOTES recorded
    live (temperature compensation is 0).
- **ADC gain index**:
  - CH1 92–102, CH2 71–81.
  - Each maps to a pair of serial words (reg 2/5/8/B/E, reg 0x11). The column "g2/g11" shows them,
    taken from `extracted/mcu_app.bin`.
- **Generator**:
  - 0 V offset = 6253 (C integer division).
  - The live trace `0x56 = 0x186D` matches [sib].
- **Temperature**:
  - The coefficients are −1 / −1. They look unprogrammed (0xFFFFFFFF), but the _LS path forces the
    compensation to 0 anyway (FUN_08016544).
  - Tref 983.
- **Trigger tables**:
  - Tables 0–2 hold small, plausible coarse values for the fast timebases.
  - Some entries of tables 3 / 4 (0x2000238C / 0x2000241C) and of the non-LS tables hold values such
    as 0x2B00 / 0x2600, 0x3534 / 0x0036, 0x3B3A / 0x4B, … These are **byte pairs from the firmware's
    FPGA register list** (0x08047EC8: `… 2b 26 31 33 35 34 36 … 3a 3b 4b 4c 4d …`), plus a 1981 (=
    `n_fatent`) at block +0x4DC.
  - So those bytes are stale RAM from whichever firmware first wrote the block, and the factory
    calibration never touched them (inferred). Whether any reachable timebase selects one of them is
    open.

### 6.2 V2.3.0 backup vs post-upgrade dump
| What | V2.3.0 backup | After V2.5.1 upgrade | Why |
|---|---|---|---|
| word 0 (CRC) | 0x316AC87C | 0x55E508C1 | recomputed by FUN_080388BC on the first boot after the upgrade. The V2.3.0 value ≠ CRC(V2.3.0 app ‖ V2.5.1 bitstream), so the FPGA flash content also differed then (inferred: bitstream changed between versions) |
| words 1–3 | 0, 0, 0xFFFFFFFF | same | flag cleared by the app on the first boot |
| factory block | — | **only bytes +0x17 / +0x19 differ**: version "V2.3.0" → "V2.5.1" | bootloader `strcpy(info+0x14, version)` [sib] |
| offset / gain / timing / generator / temperature tables | identical | identical | the upgrade does not touch calibration |
| tail (from +0x8B1 on, 4786 bytes differ) | app RAM image (framebuffer fragments) | bootloader RAM (FATFS, FAT window, FIL) | different last writer (§5.4) |

Byte-level check: `cmp` of the two 12 KB regions differs at offsets 0x0–0x3, 0x817, 0x819, then only
from 0x10B1 on (dump).

---------------------------------------------------------------------------------------------------
## 7. Practical consequences
1. **Things that format the drive** (all images, CSVs, references, S-files and table.bin are lost):
   - every firmware upgrade;
   - System → Factory setting;
   - a missing or corrupt table.bin at boot (for example after deleting it or reformatting from a PC);
   - the next boot after `:SERial`, `:PRACTISE:TXT?`, `:DOWNload:*` (≈ 3000 passes later, even
     without a reboot), factory calibration, or txt.bin import;
   - FR_NO_FILESYSTEM at mount.
2. Copy anything worth keeping off the drive (USB-drive mode) before upgrading.
3. Auto-Calibration results live only in table.bin, which is written at power-off. Any of the events
   above brings back the **factory** offsets from flash 0x0807D800.
4. **Restoring this unit's calibration**:
   - The 0x674 bytes at 0x0807D800 are byte-identical in both backups except the version string.
   - Restoring them (plus word 1 = 1 so the next boot reloads them) recovers identity and calibration.
   - The block has no checksum, so a wrong image is accepted silently.
5. A `table.bin` taken off the drive over USB carries the *current* calibration (including
   Auto-Calibration results). `decode_cal_flash.py` decodes and checks it.

## 8. Quirks and bugs (code unless noted)
1. FUN_0804069C ignores its length argument and programs 10 KB of RAM.
2. disk_write erases only the first sector of a multi-sector write, and lengths are masked to 16 bits.
   This is safe only with 1-sector clusters (impact inferred).
3. `:SERial` strcpy can overrun into the hardware model string. That changes every variant decision,
   and the bootloader's model check for .upp files [sib].
4. BMP biSizeImage is wrong. FUN_0803C3B0 strcats an uninitialised buffer onto the image path.
5. The table.bin checksum cache is not reloaded at boot, so the first save after each boot always
   writes.
6. Timestamps are 0 (get_fattime stub). The JEDEC check expects a Macronix ID.
7. The trigger-table index can reach 36 / 37 and read the next table (FUN_08039D7C bounds).
8. CSV export does 2 dummy FIFO reads per 600-sample chunk; whether samples are lost is open
   (NOTES).

## 9. Open questions
- Do the stale-looking entries in trigger tables 3 / 4 (0x2000238C / 0x2000241C) get selected at
  any timebase (1 GSa/s single channel)? A live read of FPGA 0x24 at 2 / 5 ns/div with one channel on
  would tell.
- Meaning of block +0x008 ("F3A41-" as u16), +0x08C, +0x12D, and the exact display-init variants
  +0x07C / +0x07D.
- Exact meaning of struct +0x0C8 (cached 64-bit value), +0x166 / +0x167 (DMM), +0x158..+0x15B (math,
  inactive here), and the order of the 12 measurement items at +0x0F8.
- Is struct +0x028 (V/div double) the tip or the ADC V/div? [sib scpi.md] flags a conflict with
  NOTES.
- The raw temperature source (FUN_08040374) and its units.
- Popup IDs for the save/recall messages, and the physical keys behind scan code 0x359.
- Whether OSes handle 4096-byte logical blocks over USB well (may explain odd drive behaviour).
