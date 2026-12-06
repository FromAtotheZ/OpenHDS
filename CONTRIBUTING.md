# Contributing to OpenHDS

Thank you for helping. Reports from scopes other than the HDS2202S help the most right now: the
[model report form](https://github.com/FromAtotheZ/OpenHDS/issues/new?template=model_report.yml) takes two minutes.
Code, decoders, app pages, pictures and corrections to the docs are welcome too. For anything larger than a fix,
open a [Discussion](https://github.com/FromAtotheZ/OpenHDS/discussions) or an issue first, so that we can agree on the
way before you spend the time.

Read [docs/SETUP.md](docs/SETUP.md) (from a checkout to a build, the tests and the emulator) and
[docs/CONTINUING.md](docs/CONTINUING.md) (how the patch is put together) first.

A problem that could hurt a scope or its owner (a command that switches the scope off or writes its flash, a
patcher page that makes the wrong file) goes to [SECURITY.md](SECURITY.md), not to a public issue.

## The rules that keep a scope alive

A mistake in this project can leave someone's scope dark, and most owners have no debug probe to bring it back.
These rules come from the firmware's code and from mistakes made here; a change that breaks one is not merged.
[CONTINUING.md](docs/CONTINUING.md#rules-that-keep-a-scope-alive) gives the reasons.

1. **The patch stays inert in safe mode.** Every hook does nothing unless the state block carries the build's magic
   number, which is never set when Back is held at power-on. New code that runs from a hook checks it too. Anything
   risky must be off in safe mode: it is the only way back without a probe.
2. **The stack: 520 bytes at most** for the patch's call chains. `python tools/stack_check.py` measures them on a
   build; the deepest chain is close to the limit already.
3. **Nothing of OWON's, ever.** No update file, flash image, decompile, Ghidra project, or text or table lifted from
   the firmware. The patch files and the patcher page hold only bytes this project adds (`tools/fwpatch.py` checks
   that). Refer to stock routines by address, in your own words. `python tools/publish_guard.py` catches the usual
   files; it cannot judge what a text says.
4. **No factory commands.** Never send, and never make code that sends, `:SECurity`, `:DOWNload`, `:DMMCAL`,
   `:Selfcorrec`, `:AUTocalibration`, `:CRC`, `:ADCTest`, anything else on the do-not-send list, or a `#`. Never
   trigger Default setting, the factory reset, Auto Calibration or Upgrade from a program. Send only documented
   forms ([docs/SCPI.md](docs/SCPI.md) for ours).
5. **The chip.** No system reset (it switches the scope off; `fw/reboot.c` restarts without one), no write to the
   flash from the patch's code, no change to the chip's protection settings, no mass erase, nothing that writes the
   FPGA's configuration flash. `tools/check_package.py` fails a build whose code names the flash controller, its
   unlock keys, a stock erase or program routine, or a system reset.
6. **Private things stay out.** No serial numbers (the About page shows one), no recordings of a real bus with
   device IDs, no names, e-mail addresses or local paths. Device IDs in tests and examples are made up.

## How we work

- **Tests first.** Write the test, watch it fail for the reason you expect, then write the code. The firmware's host
  tests run the patch's C code against a fake of the stock firmware (`fw/test/`); the app has its own simulated
  scope.
- **From cheap to dear.** Host tests, then the build, the stack check, the package check, the emulator, and only
  then a scope. On a scope, start with the cheapest test that can repeat many times.
- **Docs with every change.** A change users can see goes into [docs/USING.md](docs/USING.md) (or
  [docs/DECODING.md](docs/DECODING.md)) and, if it is a feature, the list in the [README](README.md); a USB command
  or reply into [docs/SCPI.md](docs/SCPI.md); the app's pages into [desktop/README.md](desktop/README.md); how it
  works inside into [docs/CONTINUING.md](docs/CONTINUING.md).
- **One topic per pull request**, with what you tested and on what (host tests, emulator, which scope and build).

## Running the tests

Without a scope and without OWON's files:

    python fw/test/run_tests.py                       the firmware's host tests (gcc)
    python -B tools/test_fwpatch.py                   the patch tool and the patcher page's code (Node for the page)
    python -B tools/test_model_package.py
    python -B tools/test_make_release.py              its tests on OWON's files say `skipped`
    python -B tools/test_check_package.py             the package's code checks on made-up images
    python -B tools/test_theme.py
    python -B tools/test_ram2.py                      needs the Arm GNU toolchain
    python -B tools/test_usb_update.py                Windows: the update tool against a simulated scope
    python -B tools/test_usb_backup.py                the flash backup's checks against a stand-in for the scope
    python -B tools/emu/tests/test_build_id.py          the emulator's build-number reader (no unicorn needed)
    python tools/publish_guard.py                     what must never be published

The host tests also run under the sanitizers:
`CFLAGS_EXTRA="-fsanitize=address,undefined -fno-sanitize-recover=all -g" python fw/test/run_tests.py`.

The desktop app's tests, on its simulated scope (they never open USB):

    cd desktop
    python -m pip install -r requirements.txt
    SCOPEAPP_FORBID_REAL=1 QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests

(In PowerShell: `$env:SCOPEAPP_FORBID_REAL = "1"; $env:QT_QPA_PLATFORM = "offscreen"` first.)

With OWON's file for your scope (never in the repository; [docs/SETUP.md](docs/SETUP.md) steps 2 to 5): the build
(`tools/build_patch.py`), `tools/stack_check.py`, `tools/check_package.py` (only `ok` lines) and the emulator's
tests (`python -m unittest discover -s tools/emu/tests -p "test_*.py"`).

## The CI

GitHub Actions runs [.github/workflows/ci.yml](.github/workflows/ci.yml) on every push and pull request: the
firmware's host tests with gcc and again with AddressSanitizer and UndefinedBehaviorSanitizer, the app's tests, the
tool tests (Linux and Windows) and the publication guard. It cannot run what needs OWON's firmware: the build, the
stack and package checks, the emulator. Run those yourself before you ask for a merge of firmware changes, and say
so in the pull request. A green CI run is not a tested build.

## On a real scope

Only on a scope you are willing to risk, and with the way back ready: safe mode, OWON's own `Scope.upp`, and if you
have a probe, a backup ([docs/RECOVERY.md](docs/RECOVERY.md)). With USB connected the scope's ground is the PC's
earth: never put a probe's ground clip on a signal wire. Only one program can hold the USB link.

## Licence

OpenHDS is under the [MIT licence](LICENSE). By sending a contribution you agree that it is published under it, and
you confirm that you may: do not copy code or text from projects whose licence does not allow that (GPL code, for
example), and nothing of OWON's.
