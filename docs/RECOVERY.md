# Backups and recovery

OpenHDS installs over USB through OWON's own bootloader, which an update never touches. Most problems can be
undone without opening the scope (part 2). The one that cannot is a scope that stays dark after an install: its
program then has to be written back with a debug probe. If you have a probe, **take a backup before your first
install** (part 4). With it, everything OpenHDS or an update can change can be put back exactly as it was.
Without a probe, take the same backup over USB once OpenHDS runs (part 1, `tools/usb_backup.py`), before the
next install.

Everything here was done on one HDS2202S. The other models run the same program, but their boards have not been
looked at: check the header and the pads on yours before you connect anything.

## 1. Backups that need no tools

- **The scope's drive.** System list: USB = MSC; the scope shows up on the PC as a drive. Copy all of it: the
  folder `system` holds the settings and the calibration the scope works with, and OpenHDS keeps its own files
  and logs there too. Set USB back to HID. Some failures (and OWON's factory reset) format this drive; with the
  copy you put the files back the same way.
- **The internal flash, over USB** (OpenHDS build 29354375 on, not in safe mode): `python tools/usb_backup.py`
  reads the chip's whole flash twice over the same USB link as `tools/scope_usb.py`, checks that both reads are the
  same, and writes `backups/usb_<date>_<time>/flash.bin`, the same file the probe backup of part 4 makes. The scope
  keeps running and nothing on it changes. Writing it back still needs a probe (part 5), but you have the file before
  anything goes wrong. It holds OWON's code and your scope's calibration and serial number: keep it on your PC and
  never attach it to an issue. The desktop app does the same without Python: Device dialog, Backup page, "Back up the
  scope's flash..." writes the same three files into `usb_<date>_<time>` in a folder you choose.
- **OWON's update file** for your model, from OWON's site ([release/INSTALL.md](../release/INSTALL.md) says which
  one). Keep it on the PC: the scope deletes the copy on its drive after every install.
- **The OpenHDS release** you installed.

## 2. Ways back without opening the scope

1. **Safe mode**: hold **Back** while switching on and keep it down for 10 seconds. OpenHDS stays off until the
   next power-off, and the scope works as with OWON's firmware.
2. **Install again**, or **install OWON's own firmware**: [release/INSTALL.md](../release/INSTALL.md). In safe
   mode OWON's own Upgrade route in the System menu works too.
3. Only if the screen stays dark and neither works: the probe (part 5).

## 3. What you need for the probe

- **A probe that speaks SWD.** A SEGGER J-Link with SEGGER's J-Link software (a free download; this is what was
  used on the scope), or an open alternative: an ST-Link or a CMSIS-DAP probe (a Raspberry Pi Pico running
  Raspberry Pi's debugprobe firmware is one) with [OpenOCD](https://openocd.org). The OpenOCD route uses
  OpenOCD's own configuration for this chip family and **has not been tried on the scope**.
- **Python 3** for the two scripts in `tools/`.
- **Thin wires** soldered to the pads, or a pin header held against them.

**The header.** Open the scope. On the main board, next to the chip U2, there is a row of eight pads labelled
**CO4** (the label is on the other side of the board). Pad 1 has a square pad. On the HDS2202S:

| CO4 pad | Signal | J-Link (20-pin) | ST-Link / CMSIS-DAP |
|---|---|---|---|
| 1 (square) | 3.3 V of the scope | 1 VTref | VTref / VCC sense, if the probe has one |
| 4 | SWDIO | 7 | SWDIO |
| 5 | SWCLK | 9 | SWCLK |
| 8 | GND | 4 | GND |

Leave pads 2, 3, 6 and 7 (TRST, TDI, TDO, NRST) unconnected.

**Power.** The scope runs on its own battery or USB charger. **The probe must never power the scope**: pad 1 goes
only to the probe's voltage sense input. The scope keeps itself switched on only while its program runs. If the
chip is stopped or restarted from the probe, the scope switches off unless you **hold the power key**, so hold it
whenever you write or restart anything (part 5).

## 4. Take a backup

The backup reads the scope's whole internal flash: OWON's bootloader, the program, the settings and the factory
calibration. It writes nothing and does not stop the chip, so the scope can keep running while you do it.

```
python tools/mcu_backup.py jlink                 (or: stlink, cmsis-dap)
```

**How much flash a scope has depends on its hardware version: 512 KB or 1 MB.** The script asks the chip first and
reads all of it (`summary.txt` says what the chip reports). Until 2026-12-12 it read 512 KB whatever the chip had: a
`flash.bin` of 524,288 bytes from a scope with 1 MB is **not whole** (its calibration and part of its program are in
the second half) and cannot restore that scope. If you took a backup before that date, run the script again and
check the size it reports. Scopes known to have 512 KB: those on V2.5.1, V4.7.1, V4.9.0 and V8.8.2.

The script reads the flash twice, checks that both reads are the same and not blank, and ends with
**BACKUP OK** and the folder it wrote to (`backups/mcu_<date>_<time>/flash.bin`; git ignores `backups/`). It
finds J-Link Commander or OpenOCD on the PATH or in the usual place; else set `JLINK` or `OPENOCD` to the
program.

By hand with J-Link Commander, if you prefer:

```
JLink -device CORTEX-M4 -if SWD -speed 1000
connect
mem16 1FFFF7E0, 1
savebin flash.bin, 0x08000000, 0x80000
savebin flash2.bin, 0x08000000, 0x80000
exit
```

`mem16 1FFFF7E0, 1` prints the flash size in KB as a hex number: `0200` is 512 KB and the lines above are right;
`0400` is 1 MB, and both `savebin` lines then need `0x100000` in place of `0x80000`. Then compare the two files (`fc /b flash.bin flash2.bin` on Windows, `cmp` elsewhere).

- Connect as **CORTEX-M4**, not as the GD32 chip, for reading: a chip profile may offer to "unlock" or
  "unsecure" a chip it cannot read, and that **erases** it. Answer **no** to any such offer, here and later.
- If the read comes back blank (all `FF` or all `00`) or fails: **stop**. Do not let any tool unlock, erase or
  "recover" the chip.
- **Keep the backup private.** It is OWON's firmware and your own scope's calibration. OpenHDS never publishes
  such files, and nobody else's backup is a substitute for yours.

What is where in `flash.bin` (a scope with 512 KB; one with 1 MB has its program from 0x0800D000 and its calibration near the end):

| Address | Offset in the file | What |
|---|---|---|
| 0x08000000 | 0x00000 | OWON's bootloader (not in OWON's update file: only your backup has it) |
| 0x0800C800 | 0x0C800 | the program (what an update writes) |
| 0x0807D000 | 0x7D000 | settings and the factory calibration (12 KB) |

## 5. Write the scope back

Start with the smallest repair that fits. Hold the power key from before you start until the scope's screen is
on again.

### A. The screen stays dark after an install (the program is broken)

This is the usual case, and the one that has been done on the scope. `tools/jlink_flash_app.py` writes a program
image, checks it, and restarts only the processor core, so the scope stays on. Then it checks 8 seconds later
that the program runs.

1. Make OWON's program image from OWON's update file:
   `python tools/upp_tool.py unpack <OWON's file>.upp extracted/` writes `extracted/mcu_app.bin`.
2. Tell the script where J-Link Commander is: set `JLINK` to it (for example
   `set JLINK=C:\Program Files\SEGGER\JLink_V812\JLink.exe` on Windows).
3. Hold the power key and run `python tools/jlink_flash_app.py extracted/mcu_app.bin`.
4. Let go of the key when the screen is on. The scope now runs OWON's firmware; install OpenHDS again over USB
   whenever you like.

Instead of OWON's program you can write the program part of your own backup. Cut it out with
`python -c "d=open('flash.bin','rb').read(); open('app.bin','wb').write(d[0xC800:0x7D000])"`.

The script needs a J-Link. With OpenOCD, write `extracted/mcu_app.bin` to 0x0800C800 with OpenOCD's
`flash write_image` and restart the core only (not a system reset). This has not been tried on the scope.

### B. Settings or calibration damaged

Signs: every update stops with "upgrade error 3", the calibration is gone, or the model name or version shows
garbage. Write back the settings part of your backup (12 KB at 0x0807D000). Cut it out with
`python -c "d=open('flash.bin','rb').read(); open('settings.bin','wb').write(d[0x7D000:])"`, then hold the power
key and run in J-Link Commander:

```
JLink -device GD32F303VE -if SWD -speed 1000
connect
w4 E0042004, 00000300
halt
loadbin settings.bin, 0x0807D000
verifybin settings.bin, 0x0807D000
rsettype 1
r
g
exit
```

`w4 E0042004, 00000300` stops the watchdog from restarting the scope while the core is halted. `rsettype 1`
makes `r` a core-only restart, so the scope stays on. Writing needs the chip's own profile (`GD32F303VE`),
because the generic one does not know how to write its flash. If J-Link offers to unlock or unsecure the chip,
answer **no**. Not needed on the scope so far.

### C. The bootloader damaged too

This can only happen through a mistake with the probe: nothing OpenHDS or an update does writes there. Write
back the whole backup the same way as in B, with `flash.bin` at 0x08000000 in both the `loadbin` and the
`verifybin` line. It puts the scope back exactly as it was when you made the backup. Not needed on the scope so
far.

## Never

- **Never mass-erase the chip, and never let a tool "unlock" or "unsecure" it or change its protection
  settings.** OWON's bootloader is not in any update file: without your own backup it cannot be put back.
- Never restart the chip with a system reset from the probe (J-Link's default `r`): the scope switches off in the
  middle. Use a core-only restart (`rsettype 1`).
- Never power the scope from the probe.
- Never write the scope's other flash chips (the FPGA's configuration, the drive) with a programmer: OWON's
  update writes the FPGA's, and the drive is reached over USB.
- Never share your backup.

Opening the scope and connecting a probe is your own call; the [disclaimer](../README.md#disclaimer) applies here too.
