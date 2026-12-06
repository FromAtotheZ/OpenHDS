# The tools

What each tool is for. Every script has a longer description at its top; start it with no arguments, or read
the first lines, for its options. Run them from the project folder.

"Needs the stock file" means: run `python tools/setup_stock.py Scope.upp` once first
([SETUP.md](SETUP.md), step 2).

## Building and checking a firmware package

| Tool | What it does | Needs |
|---|---|---|
| `tools/setup_stock.py` | Checks OWON's update file and unpacks it into `extracted/` | OWON's `Scope.upp` |
| `tools/build_patch.py` | Compiles `fw/`, applies the patch to the stock image, writes `fw/build/usb/Scope.upp` | stock file, Arm toolchain |
| `tools/stack_check.py` | Deepest stack use of the patch's call chains (limit 520 bytes) | a build |
| `tools/check_package.py` | Checks the finished image and package independently of the build script | a build |
| `tools/scpi_proof.py` | Runs the reworked SCPI command tree in emulation against the stock one | a build, `unicorn`, `capstone` |
| `tools/test_ram2.py` | Checks that the linker script places the second RAM region as it says | Arm toolchain |
| `tools/upp_tool.py` | Unpacks and repacks `.upp` update files | |
| `tools/keil_rwdata.py` | Works out the firmware's initial RAM contents from the image | stock file |
| `tools/tc_tables.py` | Writes `fw/tc_tables.h`, the thermocouple tables of the meter's sensors, from NIST's ITS-90 coefficients (`tools/data/its90_tc.json`); `--check` only checks them | |
| `fw/test/run_tests.py` | Compiles and runs the firmware's host tests on the PC | `gcc` |

## Making a release for other people

| Tool | What it does |
|---|---|
| `tools/fwpatch.py make` | Makes a patch file from OWON's file and your package. It holds only your bytes |
| `tools/fwpatch.py apply` | OWON's file + patch file -> the patched update file |
| `tools/fwpatch.py info` | Says what a patch file needs and makes |
| `tools/fwpatch.py page` | Puts one or more patches into the patcher page: one HTML file to hand out. With one patch per model the page picks the right one from the OWON file the user chooses; when one OWON file has several patches (the HDS272 V8 file: HDS272, HDS272S, HDS272S way back) the page asks which to make |
| `tools/model_package.py` | Our package for another model: the same program with that model's name and version, cut to the length of OWON's program. `model_name=` puts another name on it, `rename()` puts another name on OWON's own file |
| `tools/make_release.py` | One build and a folder of OWON's files: the page with all patches, a table of the OWON files they need (`models.md`), a patch file per model in `patches/` (`<model>_build<N>_needs-OWON-<OWON's entry>.hdspatch`), and `patch-files-for-python_build<N>.zip` of them. Attach the app zip, the page and that zip to a release: GitHub lists a release's files by name, so they show in that order. `DERIVED` lists models made from another model's file (the HDS272S on V8) |
| `tools/patcher.html` | The patcher page: the same as `apply`, in a browser, with nothing sent anywhere |
| `tools/patcher_node.js` | Runs the page's code on files with Node; a fifth argument chooses when the OWON file has several patches |
| `tools/test_fwpatch.py` | Tests of the patch tool and of the page's code |
| `tools/test_patcher_browser.js` | Drives the page in headless Edge or Chrome and in headless Firefox, and compares the saved file |
| `tools/test_model_package.py` | Tests of the package tool |
| `tools/test_make_release.py` | The release tool on the real files (yours; never in the repository): the HDS272S entries and the page's choice |

## The emulator (no scope needed)

| Tool | What it does |
|---|---|
| `tools/emu_screen.py` | Boots an image, presses keys, sends commands, writes the screen as a PNG |
| `tools/emu/` | The emulator itself: the machine, the hardware stand-ins, the picture |
| `tools/emu/tests/` | Its tests, and step-for-step comparisons of one build against another |

Needs the stock file, `unicorn` and `pillow`. See [tools/emu/README.md](../tools/emu/README.md).

## Over USB (the scope connected, WinUSB driver installed)

| Tool | What it does |
|---|---|
| `tools/scope_usb.py` | Sends commands and queries; reads the screen's samples |
| `tools/decode_remote.py` | Drives the on-scope decoder: set it up, start a hunt, read the report |
| `tools/usb_update.py` | Installs a package on a scope that runs the patch, without key presses |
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
| `tools/mcu_backup.py` | A read-only backup of the chip's whole flash, read twice and compared (J-Link, or ST-Link / CMSIS-DAP through OpenOCD) |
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

To build it into a stand-alone Windows program (no Python needed to run it): `python tools/build_exe.py`
from the `desktop` folder, with PyInstaller installed; see "Running without Python" in the app's README.

Pages: Oscilloscope (live view, recordings, DMX / RDM checks), Remote (the scope's screen and keys), Multimeter (with
the sensor and the limit alarm), Generator, Themes, Device, Update. [desktop/README.md](../desktop/README.md) describes them; `desktop/tools/shoot.py`
makes screenshots of every page for review.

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
