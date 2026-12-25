# The tools

What each tool is for. Every script has a longer description at its top; start it with no arguments, or read
the first lines, for its options. Run them from the project folder.

"Needs the stock file" means: run `python tools/setup_stock.py Scope.upp` once first
([SETUP.md](SETUP.md), step 2).

## Building and checking a firmware package

| Tool | What it does | Needs |
|---|---|---|
| `tools/setup_stock.py` | Checks OWON's update file and unpacks it into `extracted/` | OWON's `Scope.upp` |
| `tools/extract_dump.py` | Slices `mcu_app.bin`, unpacks `sram_init.bin` and builds an app-only `header.bin` from a read-only MCU flash backup (for targets with no OWON `.upp`, such as `a07` or `c11`) | `flash.bin` backup |
| `tools/build_patch.py` | Compiles `fw/`, applies the patch to the stock image, writes `fw/build/usb/Scope.upp`. Options `--target NAME` (the stock image's table, default `a05`), `--out DIR`, `--build-id N`, `--trace` | stock file, Arm toolchain |
| `tools/targets/` | One table per stock image (`a05.py`: OWON's V2.5.1; `a07.py`: OWON's HDS2102S_LS V4.9.0 from a flash backup; `a08.py`: OWON's HDS2102S_LS V4.10.0; `c06.py` and `c11.py`: the newer 1 MB board; `o15.py` to `o61.py`: the old program generation; see below): every address, expected byte pattern, checksum, flash / RAM region and input file the build and the SCPI rework (`experiments/ram/scpi_table`) use, and what the sources' stock addresses and numbers are in that image | - |
| `tools/target_check.py` | Checks a build against its target's table: no stock address in `fw/` written past `fw/fw_port.h`, every address constant in the objects a value of the table, every patched site and call as planned. `build_patch.py` runs it; by hand: `--target a08` | a build |
| `tools/stack_check.py` | Deepest stack use of the patch's call chains (limit 520 bytes). `--target NAME` for another stock image | a build |
| `tools/check_package.py` | Checks the finished image and package independently of the build script; also that the patch's own code holds no way to write the flash (no flash controller register, no unlock key, no stock erase or program routine but keepset's parameter page save) and no system reset | a build |
| `tools/test_check_package.py` | Tests of those code checks on made-up images; two more on OWON's image and your build when they are there | |
| `tools/scpi_proof.py` | Runs the reworked SCPI command tree in emulation against the stock one. `--step DIR` for a build folder that holds `Scope.upp`, `mcu_app_patched.bin` and `mcu_app_pre_scpi.bin`; `--quick` is a partial proof that its last line names as such: one start-up, only as far as the registers agree again after the builder's call (no main-loop pass, so RAM2 in the idle loop is not checked), and every 25th command; run it without `--quick` before an install. Builds from step 44 on fill the table's empty handlers with two stand-ins (the guard: refuse, send nothing); the proof checks that this is the only change beyond the rework, runs the stand-ins, and gives the original's tree the same stand-ins before it compares the commands. Before 2026-12-12 it did not know of them, and every build from step 44 on ended in `RESULT: FAIL` with 49 "NULL handler" mismatches, which were not a fault of the build | a build, `unicorn`, `capstone` |
| `tools/test_ram2.py` | Checks that the linker script places the second RAM region as it says | Arm toolchain |
| `tools/upp_tool.py` | Unpacks and repacks `.upp` update files | |
| `tools/keil_rwdata.py` | Works out the firmware's initial RAM contents from the image | stock file |
| `tools/tc_tables.py` | Writes `fw/tc_tables.h`, the thermocouple tables of the meter's sensors, from NIST's ITS-90 coefficients (`tools/data/its90_tc.json`); `--check` only checks them | |
| `fw/test/run_tests.py` | Compiles and runs the firmware's host tests on the PC; `CFLAGS_EXTRA` adds compiler flags (the CI's sanitizer run) | `gcc` |

## Making a release for other people

| Tool | What it does |
|---|---|
| `tools/fwpatch.py make` | Makes a patch file from OWON's file and your package. It holds only your bytes |
| `tools/fwpatch.py apply` | OWON's file + patch file -> the patched update file. An update file that is OWON's under another model name, and differs in nothing else, is taken too; the result keeps that name. `--forced VERSION` makes it a forced file (`zz` after the version) for a scope that shows a newer version of the same first number; refused for any other version |
| `tools/fwpatch.py info` | Says what a patch file needs and makes |
| `tools/fwpatch.py page` | Puts one or more patches into the patcher page: one HTML file to hand out. With one patch per model the page picks the right one from the OWON file the user chooses; when one OWON file has several patches (the HDS272 V8 file: HDS272, HDS272S, HDS272S way back) the page asks which to make |
| `tools/model_package.py` | Our package for another model: the same program with that model's name and version, cut to the length of OWON's program. `model_name=` puts another name on it, `rename()` puts another name on OWON's own file |
| `tools/make_release.py` | One build and a folder of OWON's files: the page with all patches, a table of the OWON files they need (`models.md`), a patch file per model in `patches/` (`<model>_build<N>_needs-OWON-<OWON's entry>.hdspatch`), and `patch-files-for-python_build<N>.zip` of them. Attach the app's files (Linux, Windows), the page and that zip to a release: GitHub lists a release's files by name, so they show in that order. `DERIVED` lists models made from another model's file (the HDS272S on V8). It prints the SHA-256 of every file it writes and puts those of the page and the zip in `sha256_build<N>.md`, a block for the release notes (not a release file); `--sha256 FILE...` makes that block for any files, the app's with them. The Status column of `models.md`: "tested" / "works" only for the exact OWON version installed, "the same file as X's" only where X's file of that exact version was tried, "not tried" otherwise; a model made from another's file (the HDS272S) names that model and takes none of its status; tested and working rows come first |
| `tools/patcher.html` | The patcher page: the same as `apply`, in a browser, with nothing sent anywhere |
| `tools/patcher_node.js` | Runs the page's code on files with Node; a fifth argument chooses when the OWON file has several patches; `--forced VERSION` as for `apply` |
| `tools/test_fwpatch.py` | Tests of the patch tool and of the page's code |
| `tools/test_patcher_browser.js` | Drives the page in headless Edge or Chrome and in headless Firefox, and compares the saved file; `--forced` also tries the forced option |
| `tools/test_model_package.py` | Tests of the package tool |
| `tools/test_make_release.py` | The release tool on the real files (yours; never in the repository): the HDS272S entries and the page's choice; the SHA-256 block without them |
| `tools/publish_guard.py` | Before a push: fails on what must never be in the public repository (an update file, a flash image, a file `.gitignore` keeps out, a file over 5 MB, decompiler names, an e-mail address). The CI runs it too |

## The emulator (no scope needed)

| Tool | What it does |
|---|---|
| `tools/emu_screen.py` | Boots an image, presses keys, sends commands, writes the screen as a PNG |
| `tools/emu/` | The emulator itself: the machine, the hardware stand-ins, the picture |
| `tools/emu/tests/` | Its tests, and step-for-step comparisons of one build against another. `stack_plot_screens.py` measures the stack's real peak, stock routines included, through the plot screens (it needs the build folders it names); `menu_keys.py`, `cursor_bar.py` and `list_ends.py` press the keys of the scope screen and its lists on the real program and compare the settings and pictures; `bode_screen_shots.py`, `fft_screen_shots.py`, `bode_shots.py` and `gain_shots.py` run the Bode sweep, the FFT screen and Meas's gain line on made-up circuits and write pictures |

Needs the stock file, `unicorn` and `pillow`. See [tools/emu/README.md](../tools/emu/README.md).

### Building for another stock program (`--target a07`, `--target a08`)

The sources in `fw/` name every address, string number, popup number and label region of OWON's program as the
program the patch was written on has them ("a05" = V2.5.1 = V4.7.1 = V8.8.2), in the forms of `fw/fw_port.h`
(`FWA(0x...)`, `FW_FN(0x..., type)`, `FW_POP(id)`, `FW_STR(n)`, `REGION_KEY(k)`). The build writes
`fw_target.h` into its build folder from the target's table, and that header gives each its value in the target's
program. For a05 every value is the number in the sources, and the package is the same, byte for byte.

```
python tools/build_patch.py --target a07 --out fw/build_a07 --build-id N    # needs V4.9.0 extracted from a flash backup into external/a07_extracted/
python tools/emu/tests/a08_patched.py --target a07                          # the a07 build in the emulator, against stock V4.9.0 and the a05 build
python tools/build_patch.py --target a08 --out fw/build_a08 --build-id N    # needs OWON's V4.10.0 file unpacked into external/a08_extracted/
python tools/emu/tests/a08_patched.py                                       # the a08 build in the emulator, against stock V4.10.0 and the a05 build
```

`a07` is OWON's HDS2102S_LS V4.9.0 (512 KB board; installed and verified on a real HDS2102S). Because OWON does not
publish a V4.9.0 update file, the three build inputs in `external/a07_extracted/` (`mcu_app.bin`, `sram_init.bin` and
`header.bin`) are extracted locally from a read-only MCU flash backup of the scope:

1. Take a full, read-only SWD flash backup (`flash.bin`), read twice and compared ([RECOVERY.md](RECOVERY.md) part 4:
   `python tools/mcu_backup.py`, or a read-only `pyocd -t cortex_m -M attach` read over header `CO4`).
2. Extract the build inputs from `flash.bin`:
   ```
   python tools/extract_dump.py path/to/flash.bin
   ```
   The script auto-detects the application start and length directly from the dump's Cortex-M vector table and Keil
   scatter region table (checking that the rest of the slot is blank `0xFF` and leaving out the bootloader and the
   unit's settings, calibration and serial pages), unpacks `sram_init.bin` with `tools/keil_rwdata.py`, and finds the
   factory block in the tail pages to construct an app-only `UpgradePack` `header.bin` from its version and model
   strings. Known targets (such as `a07` or `c11`) are matched automatically (or enforced with `--target NAME`); for a
   newer or unmapped version, pass `--out DIR` to extract without a target table.
3. Build the packages:
   ```
   python tools/build_patch.py --target a07
   ```
   This writes the application-only OpenHDS update `fw/build_a07/usb/Scope.upp` and also packs the unmodified stock
   application as `fw/build_a07/stock/Scope.upp` (the way back over USB).

Keep `flash.bin` and `external/a07_extracted/` private and never commit or share them (`.gitignore` excludes
`backups/` and `external/`): the backup holds OWON's firmware and the scope's serial number and calibration.

a08 is OWON's HDS2102S_LS V4.10.0. **Its build has run in the emulator only and has never been on a scope; it is
not part of a release.** What it is, what was checked, the risks and a checklist for a first test:
[V4.10.0.md](V4.10.0.md). The step that unpacks OWON's V4.10.0 file is not in the repository yet; ask in an issue.

### The newer board with 1 MB of flash (`--target c06`, `--target c11`)

Newer scopes have another board: 1 MB of flash, 96 KB of RAM, the program at 0x0800D000. Two of its programs have a
table in `tools/targets/`:

| Target | Stock program | Emulator test |
|---|---|---|
| `c06` | OWON's V6.1.0 package for the HDS320S (model name inside: `HDS2202SE_LSc`) | `tools/emu/tests/c06_boot.py`, `c06_patched.py` |
| `c11` | V11.0.0 of the HDS242S, from a flash backup of one (OWON offers no V11 file) | `tools/emu/tests/c11_boot.py`, `c11_patched.py` |

```
python tools/build_patch.py --target c06 --build-id N      # -> fw/build_c06/usb/Scope.upp; needs the stock program unpacked into external/c06_extracted/
python tools/emu/tests/c06_patched.py                      # against stock V6.1.0 and against the a05 build of the same build id
```

**The c06 build has run in the emulator only and has never been on a scope. The c11 build was installed on an HDS242S
by its owner and works ([issue 10](https://github.com/FromAtotheZ/OpenHDS/issues/10)).** What differs from the other models:

- c06: the patch's multimeter features are compiled out (three of the stock meter's addresses were never found), so
  the multimeter is OWON's own. No bootloader of that scope has been read: `tools/targets/c06.py` takes the slot's
  end from the V11 scope's bootloader, and the package is longer than OWON's own, so it depends on that.
- c11: the stock package is packed from the backup by the build (there is none from OWON), and all of the patch's
  variables sit in a second RAM area.
- Both programs have OWON's own FFT and Wave Calc; the patch's plot screens stand back while one is on.

`tools/make_release.py --pair STOCK.upp PATCHED.upp STATUS` adds such a build to the patcher page as one more patch
(`--pair-owon` when STOCK.upp is OWON's own file). The main build is only ever paired with OWON files that carry the
program it is built on. The steps that unpack the two stock programs are not in the repository yet; ask in an issue.

### The old program generation (`--target o15`, `o20`, `o33`, `o46`, `o57`, `o61`)

OWON's older firmware for the HDS2102(S) (V1.5.1, V2.0.4) and the HDS242/272(S) (V3.3.3, V4.6.1, V5.7.1, V6.1.0) is
an older program than V2.5.1 / V4.7.1 / V8.8.2, on the same 512 KB board. The six tables were derived from one port to
that generation (V7.1.1 of an HDS272S, made from a flash backup: its table is not in the repository) by the
instruction pairing of the programs; the sources treat the whole generation alike (`FW_OLD_GEN` in fw_target.h).

| Target | Stock program | Models |
|---|---|---|
| `o15` / `o20` | V1.5.1 / V2.0.4 | HDS2102S, HDS2102 |
| `o33` / `o46` / `o57` / `o61` | V3.3.3 / V4.6.1 / V5.7.1 / V6.1.0 | HDS242S, HDS242, HDS272S, HDS272 |

```
python tools/build_patch.py --target o61 --build-id N      # -> fw/build_o61/usb/Scope.upp; needs OWON's file unpacked into external/o61_extracted/
python tools/check_package.py --target o61 --build fw/build_o61
python tools/stack_check.py --target o61
python tools/scpi_proof.py --target o61 --step fw/build_o61
```

**These builds have run in the emulator only and have never been on a scope.** What differs from the other models:

- the channel records, the command table (24-byte nodes with the name inside), the command queue and the time bases
  (35, or 36 from 2.0 ns on V1.5.1 / V2.0.4) are the old program's; there is no probe unit, no user ratio, no f_lseek and
  no remote key slot, so the patch has its own of each (`fw/decode_ui.c`, `FW_OLD_GEN`);
- V1.5.1, V3.3.3, V4.6.1 and V5.7.1 keep no raw key word: the patch calls their key matrix scan (`KEY_RAW_FN`);
- V4.6.1 has no routine that arms an update: the patch has its own (`og_update_arm`);
- V2.0.4 has too little room: its generator waveform AttALT is AmpALT read backwards, as OWON's V7.1.1 does it
  (`OG_PATCHES`);
- the stock keyword lookup of this generation reads past a list without an end marker when it is given a value that
  is not in it, and the scope stops (`:ACQuire:DEPMem 9K`, `:FUNCtion XX`): the calls with such a list go to the
  patch's `og_lookup`, which stops at the list's length (`OG_LOOKUPS`).

## Over USB (the scope connected, WinUSB driver installed)

| Tool | What it does |
|---|---|
| `tools/scope_usb.py` | Sends commands and queries; reads the screen's samples |
| `tools/decode_remote.py` | Drives the on-scope decoder: set it up, start a hunt, read the report |
| `tools/usb_update.py` | Installs a package on a scope that runs the patch, without key presses. Exit 0 only when the scope comes back with another `build=`; a reply without one is "cannot tell", exit 1 |
| `tools/usb_backup.py` | A read-only backup of the chip's whole flash without a probe (`:MEMory? F`, build 29354375 on), read twice and compared ([RECOVERY.md](RECOVERY.md) part 1); the app's Device dialog, Backup page, does the same. On OWON's own firmware or in safe mode it says so and exits 1, before it reads anything |
| `tools/usb_file.py` | Fetches a file from the scope's drive over USB without making the scope a drive (`:MEMory? D`, build 29977833 on): `python tools/usb_file.py wave1.csv`. Read twice and compared; nothing on the scope changes |
| `tools/gen_protocol_test.py` | Decode tests on a real scope with its own generator as the signal (CH1 wired to Gen Out; build 29362076 on): plays each protocol's signal (`:DECode GEN L`), lets the scope decode it and checks the result; puts every setting it changes back, the generator output off. Run it with the desktop app's Python (numpy, pyusb) |
| `tools/trigger_position.py` | Where the trigger lands in the capture record, measured with the scope's own generator (CH1 wired to Gen Out; build 29362076 on): one pulse per record, a single-shot capture per memory depth, time base and horizontal offset, the record read over USB, the index of its one rising edge, and a straight line through the offsets. The rule it found is in analysis/NOTES.md ("Trigger position in the true record"). Puts every setting it changes back, the generator output as it was; `--reads 3` reads each capture again to catch a read that differs. `tools/test_trigger_position.py` tests the parts that need no scope. Run it with the desktop app's Python (numpy, pyusb) |
| `tools/trig_time_test.py` | The time from the trigger in front of each decoded packet (`trig=`, build 29372294 on), checked on a real scope with its own generator (CH1 wired to Gen Out): one UART byte 0x00 per period, so the record holds one falling edge, the start bit the scope triggers on; that byte must read `trig=` within two samples of 0 at every depth, time base and offset it tries. Puts every setting it changes back, the generator output as it was. Run it with the desktop app's Python (numpy, pyusb) |
| `tools/theme_apply.py` | Sends a colour theme from `themes/` to the scope for a look (it lasts until power-off; the app's Themes page saves themes in the scope's own slots) |
| `tools/theme_editor.html` | Makes a theme in the browser, with a preview |
| `tools/bode.py` | Gain and phase against frequency, with the scope's own generator |
| `tools/uart_decode.py` | Decodes UART / RS485 / DMX bytes from a screen capture on the PC |
| `tools/device_decode_test.py` | Runs the decoder's C code on the PC on recordings |
| `desktop/check_real.py`, `desktop/tools/realcheck.py` | Read-only checks of the app's link layer against a real scope |
| `desktop/tools/realupdate.py` | The app's firmware update without a window |

## With a debug probe (SWD, J-Link)

These were used early on, before updates went over USB. They need the scope opened and a probe on its SWD
pins ([RECOVERY.md](RECOVERY.md) says how to wire it), and most hold a fixed path to the J-Link program that you
will have to change (`jlink_flash_app.py` also takes it from the `JLINK` environment variable).

| Tool | What it does |
|---|---|
| `tools/mcu_backup.py` | A read-only backup of the chip's whole flash, read twice and compared (J-Link, or ST-Link / CMSIS-DAP through OpenOCD). It asks the chip how much flash it has (512 KB or 1 MB) and reads all of it; `--size <KB>` reads a given amount. `tools/test_mcu_backup.py` checks it without a probe |
| `tools/jlink_flash_app.py` | Writes an application image and restarts it without the scope switching off. This is the way back from a failed install |
| `tools/screen_grab.py` | A screenshot of the whole screen, traces included |
| `tools/mem_grab.py` | The stopped acquisition's sample memory |
| `tools/menu_state.py` | The firmware's menu state, read while it runs |
| `tools/fb_dump.py` | Turns a memory dump of the UI layer into a PNG |
| `tools/fpga_live.py`, `tools/fpga_trace.py`, `tools/fpga_probe.py` | How the FPGA's registers were mapped: live reads, and a tracer of every write (`fw/trace.c`) |

Take a full backup of the chip's flash before the first install (`tools/mcu_backup.py`,
[RECOVERY.md](RECOVERY.md)). The scope's calibration is stored there, and OWON's bootloader, which no update file
holds.

## Reading the firmware

| Tool | What it does |
|---|---|
| `tools/ghidra_scripts/` | Ghidra setup and export scripts ([SETUP.md](SETUP.md), step 9) |
| `tools/svd2labels.py` | Flattens a CMSIS-SVD file into the register table the setup script reads |
| `tools/fn.py` | Looks up routines in your own decompile |
| `tools/fpga_bits.py` | Takes the FPGA bitstream of the update file apart (structure and usage, not a design) |
| `analysis/device/decode_cal_flash.py` | Decodes a dump of the settings and calibration storage |

## The desktop app

    cd desktop
    .venv\Scripts\python -m scopeapp --sim

(Linux: `.venv/bin/python`, see [On Linux](../desktop/README.md#on-linux).)
To build it into a stand-alone program for Windows or Linux (no Python needed to run it): `python tools/build_exe.py`
from the `desktop` folder, with PyInstaller installed; see "Running without Python" in the app's README.

Pages: Oscilloscope (live view, recordings, DMX / RDM checks), Remote (the scope's screen and keys), Multimeter (with
the sensor and the limit alarm), Generator, Themes, Device, Update. [desktop/README.md](../desktop/README.md) describes them; `desktop/tools/shoot.py`
makes screenshots of every page for review.

The Device dialog's Backup page backs up the scope's flash over USB as `tools/usb_backup.py` does (the same three
files; no Python needed). Keep the file on your PC: it holds OWON's code and your scope's calibration and serial number.

### The app's SCPI bridge (pyvisa, scripts)

With the app running and the bridge switched on (Device dialog, SCPI bridge page, or `python -m scopeapp --bridge
[PORT]`), programs on the same PC can send SCPI lines to the scope through the app: it listens on 127.0.0.1 only, port
5025 unless you choose another, one client at a time, and is off by default.

```python
import pyvisa
scope = pyvisa.ResourceManager("@py").open_resource("TCPIP0::127.0.0.1::5025::SOCKET")
scope.read_termination = scope.write_termination = "\n"
print(scope.query("*IDN?"))
```

Every line goes through the app's own gate, the same as a command typed in its Device dialog: only commands on the
app's list, in its spelling, and never the do-not-send list or anything the app would ask you about first (`*RST`,
Autoset, the mode, a waveform such as `:FUNCtion SINe` - it switches the generator's output on - and the like). A
refused line gets `ERR refused: <why>` and never reaches the scope; while the app is in the middle of a capture loop,
a Bode sweep or an update, a line gets `ERR busy: <why>`. A query's reply comes back with LF (a `:DECode?` report ends
with the line `# end`), a binary reply as an IEEE 488.2 block, a setting answers nothing. The details are under "SCPI
bridge" in [desktop/README.md](../desktop/README.md).

## Commands the patch adds to the scope

The patch reuses four dangerous factory commands of the stock firmware as its own:

| Command | What it does |
|---|---|
| `:DECode ...`, `:DECode?` | The decoder and everything around it: protocol, hunt, report, packet log, themes, the multimeter's sensor and limit alarm, remote keys, update, restart |
| `:SNAP?` | The screen's UI layer as a picture |
| `:MEMory ...`, `:MEMory?` | The sample memory of a stopped capture, whole or a window of it |

The full list with every argument is at "SCPI commands on repurposed nodes" in [fw/decode_ui.c](../fw/decode_ui.c),
and the app's table of them is [desktop/scopelink/table.py](../desktop/scopelink/table.py). The stock firmware's
own commands are in [analysis/device/scpi.md](../analysis/device/scpi.md).
