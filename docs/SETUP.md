# Setting up

From a fresh checkout to a built firmware package, the tests, the emulator and the desktop app. Everything was
developed on Windows 10; the paths and the USB driver below are for Windows. The parts that do not touch USB
(host tests, patch tool, emulator) need nothing Windows-specific.

If you only want to install the patch on your scope, you do not need any of this: see
[release/INSTALL.md](../release/INSTALL.md).

## 1. What to install

| For | You need |
|---|---|
| Everything | Python 3.12 |
| The firmware build | The Arm GNU toolchain (`arm-none-eabi-gcc`; the xPack build 15.2.1 was used). Put its `bin` folder on the PATH or name it in the variable `ARM_GCC_BIN` |
| The firmware's host tests | A C compiler for the PC named `gcc` (MinGW-w64 on Windows), or name another in `CC` |
| The emulator and its tests | `pip install unicorn capstone pillow` |
| The USB tools | `pip install pyusb libusb-package`, and the WinUSB driver for the scope (step 7) |
| The desktop app | The packages in [desktop/requirements.txt](../desktop/requirements.txt) (step 8) |
| The patcher page's tests (optional) | Node 22 or newer; Edge or Chrome for the browser test |
| Reading the firmware yourself (optional) | Ghidra and a Java runtime (step 9) |

## 2. Bring in OWON's update file

The project holds no OWON firmware. Get OWON's `Scope.upp` for the HDS2202S, version V2.5.1, from OWON, then:

    python tools/setup_stock.py path\to\Scope.upp

It checks that the file is the exact one the patch was worked out on (1,201,321 bytes, SHA-256
`b9e43a92cac33164d4affb9817406eafe28b4de599d1bfce6d4484150a42d0d7`), copies it to the project folder and unpacks
it into `extracted/`. Both are listed in `.gitignore`. Never commit them.

## 3. Run the host tests

    python fw/test/run_tests.py

The patch's C code is compiled for the PC and run against a fake of the stock firmware. Expected: five tests
say `all passed`. Lines that start with `skipped:` name recordings of a real bus, which are not published; the
parts of the tests that replay them are left out. Put your own recordings into `fw/test/data` to use them.

These tests need neither the scope nor OWON's file.

## 4. Build the firmware package

    python tools/build_patch.py
    python tools/stack_check.py
    python tools/check_package.py

- `build_patch.py` compiles `fw/`, places the code in the freed parts of the image, checks that every place it
  changes still holds the stock bytes it expects, applies the changes and writes `fw/build/usb/Scope.upp`
  (the application only: it does not touch the scope's FPGA part).
- `stack_check.py` prints the deepest call chains of the patch. The limit is 520 bytes; a build over it must
  not be installed.
- `check_package.py` reads the finished image back and checks it against the stock one without using the
  build's own bookkeeping. Expected: only `ok` lines.

## 5. Look at the build in the emulator

    python tools/emu_screen.py --package fw/build/usb/Scope.upp --out shot.png
    python tools/emu_screen.py --package fw/build/usb/Scope.upp --key 9 --wait-ms 500 --out system_menu.png

The image boots in a Cortex-M4 emulator with stand-ins for the hardware, and the picture it draws is written as
a PNG. Keys and USB commands go through the firmware's own code. More in [tools/emu/README.md](../tools/emu/README.md).

Run the emulator's tests from the project folder:

    python -m unittest discover -s tools/emu/tests -p "test_*.py"

Several of them compare against packages of earlier builds (`fw/build/stepN/`), which are not in the repository
because they contain OWON's firmware. Those tests need adapting to the builds you have.

## 6. Make a patch for other people

    python tools/fwpatch.py make Scope.upp fw/build/usb/Scope.upp release/my_build.hdspatch --name "my build"
    python tools/fwpatch.py page release/my_build.hdspatch release/my_build_patcher.html

For every model at once, with OWON's files for each model unpacked into folders of their own:

    python tools/make_release.py fw/build/usb/Scope.upp path/to/owon_files release/
    python -B tools/test_fwpatch.py

The patch file and the page hold only the bytes your build adds. `make` checks that, applies the patch to
OWON's file and compares the result with your package. Hand out the page (or the patch file) and
[release/INSTALL.md](../release/INSTALL.md), never a `Scope.upp`.

## 7. Talk to the scope over USB

1. On the scope, set USB to its PC-connection mode (not the USB-drive mode).
2. Install the WinUSB driver for the device with VID 5345 / PID 1234 once, with Zadig.
3. Try it: `python tools/scope_usb.py info`

Only one program can hold the USB link at a time. Read [CONTINUING.md](CONTINUING.md#rules-that-keep-a-scope-alive)
before you send your own commands: a malformed command can crash the stock firmware, and a few commands can
damage the scope for good.

To install a package on a scope that already runs the patch, without pressing keys:

    python tools/usb_update.py fw/build/usb/Scope.upp

The first install on a scope with OWON's firmware is done by hand: [release/INSTALL.md](../release/INSTALL.md).

## 8. The desktop app

    cd desktop
    python -m venv .venv
    .venv\Scripts\python -m pip install -r requirements.txt
    .venv\Scripts\python -m scopeapp --sim

`--sim` starts it with a simulated scope. Without it, the app looks for the scope on USB. The app is described
in [desktop/README.md](../desktop/README.md).

Its tests (about five minutes, no scope needed):

    set SCOPEAPP_FORBID_REAL=1
    set QT_QPA_PLATFORM=offscreen
    .venv\Scripts\python -m unittest discover -s tests

## 9. Reading the firmware yourself

The repository has no decompiled code, but everything to make your own from your own file:

- [tools/ghidra_scripts/](../tools/ghidra_scripts/): `OwonSetup.java` sets up the memory map, the chip's
  register names and the known symbols; `ExportDecomp.java` writes the decompiled C and a function list.
- [analysis/known_symbols.tsv](../analysis/known_symbols.tsv) and [analysis/functions.tsv](../analysis/functions.tsv):
  the names this project gave to the firmware's routines and variables.
- [analysis/gd32f30x_xd.tsv](../analysis/gd32f30x_xd.tsv): the chip's peripheral registers.

With Ghidra's headless analyzer: import `extracted/mcu_app.bin` as `ARM:LE:32:Cortex` with the binary loader at
base address `0x0800C800`, with `OwonSetup.java` as pre-script (arguments: the two TSV files above with the
chip registers first, then `extracted/sram_init.bin`) and `ExportDecomp.java` as post-script (arguments: the
output C file and the function list). The notes refer to routines by their Ghidra names (`FUN_0803FE94`), so
your decompile lines up with them. Keep the output out of the repository: `.gitignore` lists `*_decomp.c`.
