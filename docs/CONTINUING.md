# Continuing the work

How the patch is put together, where the findings are, the rules that keep a scope alive, and what is open.
Read [SETUP.md](SETUP.md) first.

## The scope in one paragraph

The main chip is a GD32F303VET6 (Cortex-M4, 512 KB flash, 64 KB RAM). An Anlogic EG4X20 FPGA does the
acquisition, holds the sample memory and draws the traces. The main chip draws a 320 x 240 layer with 16
colours for bars, labels and menus, and hands it to the FPGA, which lays it over the traces. The first 50 KB of
flash hold a bootloader that installs update files from the scope's internal drive; the application sits
behind it at `0x0800C800` in a slot of `0x70800` bytes. The stock application is built with Keil and uses
458,684 bytes of the slot.

## How the patch is put together

The patch is not a new firmware. It is new code placed inside the stock image, and a small number of places
where the stock code is made to call it.

- **Room.** The patch needs English only, so it takes the flash that held the fonts and texts of the other
  languages, tables only the generator's rarely used waveforms need, the letters of the large 60-pixel font that
  the firmware never draws, and the unused end of the slot. These are the regions `FLASH` to `FLASH21` in
  [fw/link.ld](../fw/link.ld). The build script decides which function goes into which region.
- **Hooks.** Each is one changed call or table entry, listed at the top of
  [tools/build_patch.py](../tools/build_patch.py): the main loop (the decoder's task), the key task (list menus:
  its calls of the scope's and of the multimeter's key handler),
  the display task (overlays and strip drawing), the pixel routine, menu tables, four SCPI command nodes, and
  one place in the start-up code (keep the settings across an install).
- **The stock firmware as a library.** [fw/fw_api.h](../fw/fw_api.h) names the stock routines and variables the
  patch uses, by address. It is the place to look first when you want to call something.
- **State.** One struct (`S`, 520 bytes at the top of RAM). Every hook does nothing unless the struct carries
  the build's magic number. That is what safe mode uses: with Back held at power-on the magic is never set.
- **RAM.** The stock firmware leaves almost none. The patch has a second small region (`RAM2`), and "strips":
  the screen layer is drawn in horizontal strips through a small buffer instead of a full 38 KB frame, which
  frees about 28 KB while it is on.
- **Stack.** The stock stack is 1 KB and the patch runs on it. The patch's own call chains may use 520 bytes at
  most; `tools/stack_check.py` measures them.
- **Keys.** The stock key task looks at the keys once per main-loop pass and knows only a key that is down at
  that moment, but a pass can take 0.2 to 0.4 s (a decode, the multimeter screen, a frame with strips). So the
  patch looks at the key matrix during the long work as well (`key_sample` in `fw/decode_ui.c`,
  `meter_keys_poll` in `fw/meter.c`, `kb_poll` in `fw/strips.c`) and hands a tap the key task missed over as a
  remote key. The keys of an open list go to the list only, never also to OWON's handler (`our_key`,
  `dmm_key_hook`): OWON's handler would act on them as well (in the multimeter it clears its popup and redraws
  its menu over the screen). With strips a held arrow's next
  step waits until the last one is on the screen (`strip_unseen`).

The source files:

| File | What is in it |
|---|---|
| `fw/decode_ui.c` | The hub: hooks, the Decode menu, the packet hunt, the SCPI commands |
| `fw/decoder.c`, `fw/proto.c`, `fw/packets.c` | Bit and byte recovery, the protocols, packet views and the log |
| `fw/analyze.c` | Measure, Math, FFT, Mask and Pulse modes |
| `fw/menu.c`, `fw/scope_lists.c` | The list-menu engine and the stock menus as lists |
| `fw/meter.c` | The multimeter screen, its METER list and the limit alarm |
| `fw/sensor.c`, `fw/tc_tables.h` | The multimeter's sensors: the conversions, their settings, `METER.TXT`, `:DECode SENsor`; the thermocouple tables come from `tools/tc_tables.py` |
| `fw/strips.c`, `fw/strip_pixel.S` | Strip drawing |
| `fw/theme.c` | Colour themes |
| `fw/keepset.c` | Keeping the settings across an install |
| `fw/reboot.c` | Restart and update without the scope switching off |
| `fw/wave_csv.c` | A wave-file writer that works with strips on |
| `fw/trace.c` | A tracer of FPGA register writes, for mapping work (not in normal builds) |
| `fw/test/` | Host tests: the code above against a fake of the stock firmware |

## Where the findings are

Everything in [analysis/](../analysis/) is this project's own description of the scope. It refers to stock
routines by address and Ghidra name; make your own decompile to follow along ([SETUP.md](SETUP.md), step 9).

| File | What it covers |
|---|---|
| [DEVICE.md](../analysis/DEVICE.md) | Start here: an index of the hardware findings |
| [NOTES.md](../analysis/NOTES.md) | The working notes in the order things were found: hardware, USB, memory map, menus, readout, every decoder version, device tests, streaming |
| [fpga_map.md](../analysis/fpga_map.md), [fpga_registers.txt](../analysis/fpga_registers.txt) | The FPGA's registers: what each does and which routines use it |
| [device/bootloader.md](../analysis/device/bootloader.md) | Boot flow, the update file format, what an update checks and writes, recovery |
| [device/storage_and_calibration.md](../analysis/device/storage_and_calibration.md) | Where settings and calibration live and what resets them |
| [device/scpi.md](../analysis/device/scpi.md) | The stock command tree, including the factory commands that must not be sent |
| [device/dmm_and_generator.md](../analysis/device/dmm_and_generator.md) | The multimeter chip and the signal generator |
| [device/mcu_peripherals.md](../analysis/device/mcu_peripherals.md) | Which peripheral of the chip does what |
| [stock_menus.md](../analysis/stock_menus.md) | Every stock menu: its items, handlers and state |
| [memory_reclaim.md](../analysis/memory_reclaim.md) | Where flash and RAM were found |
| [long_capture.md](../analysis/long_capture.md), [low_rate_decode.md](../analysis/low_rate_decode.md), [usb_speed.md](../analysis/usb_speed.md) | Studies: longer recordings, decoding at few samples per bit, USB throughput |
| [ui_menu_design.md](../analysis/ui_menu_design.md), [ui_menu_plan.md](../analysis/ui_menu_plan.md), [ui_menu_ledger.md](../analysis/ui_menu_ledger.md) | The menu redesign: design, plan, and a log of every step with its decisions and proofs |
| [meter_sensors_design.md](../analysis/meter_sensors_design.md), [meter_sensors_plan.md](../analysis/meter_sensors_plan.md) (and `_plan2`, `_plan3`) | The multimeter's sensors and limit alarm: design and build plans |
| [theme_design.md](../analysis/theme_design.md), [theme_plan.md](../analysis/theme_plan.md) | Colour themes: the scope's own slots, the commands, the app's page |
| [desktop_app.md](../analysis/desktop_app.md), [desktop_app_features.md](../analysis/desktop_app_features.md) | The desktop app's design and feature list |
| [mockups/](../analysis/mockups/) | Mockups of the scope's screens and of the app |
| [stream_dev/](../analysis/stream_dev/) | The streaming measurements: the test scripts' output and analysis (the signal was the scope's own generator) |
| [memscan/](../analysis/memscan/) | The scripts of the memory study |
| [experiments/ram/strips/phase2/README.md](../experiments/ram/strips/phase2/README.md) | Why and how the screen is drawn in strips, and what in the stock firmware had to change for it |
| [experiments/ram/scpi_table/](../experiments/ram/scpi_table/) | Moving the stock command tree from RAM to flash, with its equivalence tests |
| [experiments/low_rate/](../experiments/low_rate/) | Decoding at few samples per bit: the reference decoders and the recordings made with the scope's generator |

The reasons for decisions are in two places: [NOTES.md](../analysis/NOTES.md) says what was tried, what failed
and why a direction was chosen; the ledger ([ui_menu_ledger.md](../analysis/ui_menu_ledger.md)) has a "Ruling"
line for every decision of a build step, with what it costs if it is wrong, and a "not verified" line for what
was left unproven.

Some notes name files that are not in the repository (a backup, a decompile, an earlier build, a screenshot, a
recording, a device log). Those hold OWON's firmware, one scope's private data or traffic of a private DMX / RDM
bus, or are simply large, and stay out. Device IDs in notes, examples and tests are made up.

## Rules that keep a scope alive

These come from the firmware's code and from mistakes. They apply to anything you send or build.

**Commands**

- **The commands OpenHDS adds**, their forms and replies: [SCPI.md](SCPI.md). Send those forms only.
- **Factory commands.** The stock firmware has commands that erase calibration, rewrite the chip's protection
  settings or start factory procedures. Never send `:SECurity`, `:DOWNload`, `:DMMCAL`, `:Selfcorrec`,
  `:AUTocalibration`, `:CRC` or `:ADCTest`, nor anything on the do-not-send list in
  [device/scpi.md](../analysis/device/scpi.md). Never send a `#`: it starts a factory block download.
- **Malformed commands crash the stock firmware.** A query to a node that only sets, a set to a node that only
  answers, or anything sent to a branch node: OWON's dispatcher calls the missing handler at address 0, and the
  scope switches off. Since build 29344263 the patch fills every missing handler in its command table with a
  stand-in (`scpi_no_set` refuses, `scpi_no_query` sends nothing; `tools/build_patch.py` step 8b), so such a
  command is refused, also in safe mode. Older builds and OWON's own firmware still crash: send documented forms
  only. Several commands in one packet are allowed only if each ends with a line feed.
- **Never trigger these from a program**: "Default setting", the factory default (it formats the drive and
  deletes the calibration copy on it), "Auto Calibration", "Upgrade".

**The chip**

- **Never cause a system reset.** A reset releases the power latch and the scope switches off. `fw/reboot.c`
  shows the way that works.
- **Never change the chip's protection settings and never mass-erase it.** The bootloader and the calibration
  go with it.
- **Leave the FPGA's configuration flash alone.** The patch's package rewrites the application only.
- `tools/check_package.py` fails a package whose own code names the flash controller or its unlock keys, reaches a
  stock routine that erases or programs the flash (keepset's parameter page save is the one allowed), or holds a
  system reset (AIRCR's key, the stock reset routines).

**Builds**

- **A build must be inert in safe mode.** Anything risky has to be off with Back held at power-on. That is the
  only way back without a debug probe.
- **Keep the stack within 520 bytes** and check it before a build goes anywhere.
- **Go from cheap to dear**: host tests, build, stack check, package check, emulator, and only then the scope.
  On the scope, run the cheapest test that can repeat many times first. Two wrong theories were built into
  firmware here before a five-minute repeat test found the real cause.

**The bench**

- With USB connected, the scope's ground is the PC's earth. Never put a probe's ground clip on a signal wire.
- Only one program can hold the USB link.

## State of the work

The current build is in [release/](../release/). What it does is in the [README](../README.md).

**Measured but not built into a feature**

- **Streaming.** The FPGA has no stream output; every sample leaves through one windowed reader. Roll mode is
  the free-running mode, and one byte of the stock firmware's RAM limits it to slow time bases. With that byte
  lowered the scope rolls at every time base, reads of the memory while it rolls are consistent snapshots, and
  consecutive reads continue each other sample for sample. Over USB this gave a gap-free stream up to
  25 kSa/s; the path cannot exceed about 100 kSa/s. Details: the last sections of [NOTES.md](../analysis/NOTES.md).

**Seen working on the real scope, on one unit**

- Keeping the settings across a firmware install: three installs in a row left every setting as it was; the
  later installs were compared before and after in the same way.
- The multimeter's METER list with all seven sensors, and the limit alarm with its red reading, badge and beep.
  The conversions (thermocouple, RTD, dB, 4-20 mA, Scale) are checked by the host tests against reference
  values.
- The key handling above: the METER list, the scope's lists during a decode, and a held arrow with strips.

**Known and unexplained**

- With Screen memory = Strips, Up and Down in the Details list of a decode result cost two screen redraws
  (about 0.25 s each) on the real scope. Every other list and key costs one. Neither the emulator nor the
  host test shows it: both count one redraw. Measure such things on the scope, with no USB traffic between
  the key and the reading (a status query during a redraw changes the figures).
- A frame now waits while a soft key is drawn pressed (`soft_key_shown_down` in `fw/strips.c`). In the
  emulator that saves a redraw per soft key; on the real scope no difference could be measured.

- Seen once, with Screen memory = Full: for a while the top part of the picture was drawn again, moving, at the
  bottom of the screen, then the screen went back to normal by itself. Not reproduced; the emulator shows nothing
  like it.
- About one read of the sample memory in a hundred is one sample early or late as a whole.
- One three-minute episode of single-sample glitches in the record, which did not come back.
- Setting the FPGA's roll flag by hand does not start a roll; the stock routine does more than that.

**Limits to plan around**

- Flash: about 21.1 KB are free (build 29377627), most of it in the regions `FLASH5`, `FLASH11` and `FLASH16`;
  the others are full to a few dozen bytes. `tools/build_patch.py` prints the figures for each region.
- RAM: the state struct is full, and so is `RAM2` (3,008 of 3,016 bytes). New state needs room found first; the
  area strips free is there only while strips draw.
- Stack: the deepest chain uses 508 of the 520 bytes.
- One pass over 4,000 samples takes 30 to 100 ms on the scope. A DMX decode takes about 200 ms.

**Ideas not started**

- A stream mode in the app for slow buses, and free-running snapshots for fast ones.
- More software triggers (rise and fall time), a real FFT, decoders that work at few samples per bit.
- The packet log to a file; a DMX slot table and an RDM device list on the scope.
- File transfer over USB, a rescue mode, a waveform editor for the generator.
- Taking over more of the stock firmware piece by piece. The more of it is replaced by code of this project,
  the less depends on OWON's file.

## Other models of the family

OWON's current firmware for the HDS2102/2202, HDS242/272 and the HDS300 models (HDS3202S, HDS310S, HDS307S) runs
the same program as the HDS2202S V2.5.1, byte for byte; only the update file's header (model name, version) and
the FPGA bitstream differ. The program decides every model difference at run time from the model name in the
factory block (tests at 0x08016C90..0x08016EA8: 100 / 200 MHz, generator, the HDS300 "E" variants, board type).

**How a release covers them:** `tools/make_release.py` turns one build and a folder of OWON's files into one patch
file per model and one patcher page that holds them all. Each model's package comes from `tools/model_package.py`:
our program, that model's name and version, cut to the length of OWON's program.

**S and non-S, and the HDS272S.** OWON's files of one version differ only in the model name and the file checksum,
across every version seen (25 files, 8 versions): with or without generator ("S"), 70 or 100 MHz (42 / 72), the
program and the FPGA bitstream are the same. OWON offers no V8 file for the HDS272S, so `make_release.py` makes its
entries from the HDS272 V8 file (`DERIVED`): OpenHDS under the name `HDS272S_1`, and OWON's own firmware renamed
(`model_package.rename`) as the way back. The page then has three patches for one OWON file and asks which to make.
A scope takes only files of its own first version number (our bootloader: "upgrade error 4"; owners report the same
on HDS272S scopes), so an HDS272S on V6 refuses both and stays as it is. A V6 HDS272S runs an older program and an
older FPGA design: OpenHDS for it would be a port to that program, not a patch.

**What was checked:**
- **The program side.** Our code reads the values the stock program chose per model (sample-rate index, depth,
  zoom window, roll threshold) rather than computing them.
- **The emulator as each model.** It can pretend to be any model (`Machine(model=...)`,
  `tools/emu_screen.py --model`). `tools/emu/tests/model_shots.py` runs the stock and the patched program as each
  model through every menu, the meter, the generator and a decode: no faults, and the patch follows the stock
  program where the models differ.
- **The time bases per model,** measured there (`tools/emu/tests/model_limits.py`): 1 ns .. 1000 s on the 200 MHz
  boards, 2 ns on the 100 MHz boards, 5 ns on the older boards.
- **The generator.** Models without one get no generator signal from our `:DECode GEN`.

**What was not checked:** on real hardware, anything beyond one HDS2202S (developed and used here) and one
HDS242S, which a user installed and reported working: menus, the multimeter with a current clamp, the scope and
the PC app; decoding was not tried there ([report](https://github.com/FromAtotheZ/OpenHDS/issues/2)). The capture-memory facts the decoder
relies on (the junk tail of a record, the readout settle, roll mode) were measured on the HDS2202S's FPGA design
only. The 100 MHz boards and the older boards have other designs, and the older boards' bootloader was never seen.

## Continuous integration

GitHub Actions runs [.github/workflows/ci.yml](../.github/workflows/ci.yml) on every push and pull request, with
read-only rights and no secrets:

| Job | What it runs |
|---|---|
| Firmware host tests | `python fw/test/run_tests.py` with gcc on Linux, and a second time with AddressSanitizer and UndefinedBehaviorSanitizer (`CFLAGS_EXTRA`, see the script's head) |
| Desktop app tests | `python -m unittest discover -s tests` in `desktop/` on Python 3.12, on the simulated scope (`SCOPEAPP_FORBID_REAL=1`, `QT_QPA_PLATFORM=offscreen`) |
| Tool tests | `tools/test_fwpatch.py`, `test_model_package.py`, `test_make_release.py`, `test_theme.py`, `test_ram2.py` (with Ubuntu's Arm GCC), `test_check_package.py`, `test_usb_backup.py`, `test_trigger_position.py` (with numpy) and the emulator's `tools/emu/tests/test_build_id.py` on Linux; `test_usb_update.py` on Windows |
| Publication guard | `tools/publish_guard.py` (below) |

**What it cannot run:** everything that needs OWON's firmware, which is never in this repository. That is the
build (`tools/build_patch.py` patches the stock image in `extracted/`), the stack check and the package check (they
read a build), the emulator and its tests (`tools/emu/tests`), the release tool and the patcher page in browsers on
real files, and the parts of the tool tests that say `skipped` without OWON's files. The decoder test on real-bus
recordings (`test_decoder`) and the app tests marked `not_published` need data that is not published either. Run
those on a PC that has the files, in the order of "Go from cheap to dear" above: a green CI run is not a tested build.

## Before you publish anything

Check that nothing of OWON's firmware goes out with it: no update file, no image, no decompile, no long byte
or text table lifted from the firmware. `.gitignore` covers the usual files. Give builds to others as a patch
([SETUP.md](SETUP.md), step 6).

`python tools/publish_guard.py` checks the generic part of this on the files git tracks, the ones you have just
added included: no update file, no flash image, no file that `.gitignore` keeps out, nothing over 5 MB (20 MB in
`release/`), no names a decompiler gives its variables, no e-mail address. The CI runs it on every push. It cannot
judge what a text says: read what you publish as well.
