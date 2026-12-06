## What and why

<!-- What the change does, and the issue or discussion it comes from. -->

## How it was tested

<!-- Host tests, app tests, emulator; on a scope: which model and build. "Not on a scope" is a fine answer. -->

## Checklist

See [CONTRIBUTING.md](https://github.com/FromAtotheZ/OpenHDS/blob/main/CONTRIBUTING.md) for the reasons.

- [ ] Tests first: a test that failed before the change and passes with it (or why there is none)
- [ ] `python fw/test/run_tests.py`, the app's tests and the tool tests pass (the CI runs them)
- [ ] Firmware: nothing new runs in safe mode (Back held at power-on)
- [ ] Firmware: `tools/stack_check.py` within 520 bytes and `tools/check_package.py` only `ok` (they need OWON's file: say if you could not run them)
- [ ] No system reset, no flash write, no factory command, nothing on the do-not-send list, no `#`
- [ ] Nothing of OWON's: no update file, flash image, decompile, or text or table from the firmware
- [ ] Nothing private: no serial number, no recording of a real bus or device ID, no name or e-mail address
- [ ] Docs updated where it applies: docs/USING.md, README, docs/SCPI.md, docs/CONTINUING.md, desktop/README.md
- [ ] My contribution is mine to give under the MIT licence (no GPL or other incompatible code or text)
