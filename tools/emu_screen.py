#!/usr/bin/env python3
"""See a firmware build's screen without the scope: boot the image in emulation, press keys, send
commands, write the UI picture as a PNG. PC only - nothing here talks to the device.

    python tools/emu_screen.py --package fw/build/step2b/Scope.upp --out shot.png
    python tools/emu_screen.py --package fw/build/step2b/Scope.upp --scpi ":DECode THEme 1" --inject 17 --out trigger.png
    python tools/emu_screen.py --package extracted/mcu_app.bin --key 15 --wait-ms 500 --out stock_measure.png

Actions run in the order they are given:
    --key N[:HOLD_MS]   a panel key, through the emulated key matrix and the firmware's own scan
                        (1-4 F1-F4, 5 Mode, 6 CH, 7 Hori, 8 Back, 9 System, 10 Save, 11 up, 12 down,
                        13 left, 14 right, 15 Measure, 16 Auto, 17 Trigger, 18 Run/Stop)
    --inject N          a remote key: `:DECode KEY N` if the image has our patch, else `:PRACTISE:KEYSET N`
    --scpi "TEXT"       a command line through the USB command path; a reply is printed
    --wait-ms N         let the main loop run for N ms of firmware time
    --shot FILE         write the picture as it is at this point (besides --out at the end)

The picture is the MCU's UI layer only. Where it is transparent the real scope shows the FPGA's grid
and traces; here a plain dotted grid stands in (the strip under the picture says so). See
tools/emu/README.md for what is modelled and what is not.
Exit code: 0 = picture written, 1 = the firmware faulted (report on stderr), 2 = bad arguments.
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tools.emu import BOOT_MS, FirmwareFault, ImageError, KEY_NAMES, Machine     # noqa: E402


class Step(argparse.Action):
    """Collect --key / --inject / --scpi / --wait-ms / --shot in command-line order."""

    def __call__(self, parser, namespace, values, option_string=None):
        namespace.steps = list(getattr(namespace, "steps", None) or []) + [(option_string.lstrip("-"), values)]


def run(args, trace):
    t0 = time.time()
    m = Machine(args.package, boot_ms=args.boot_ms, cache=not args.no_cache, pass_ms=args.pass_ms, model=args.model,
                version=args.version, serial=args.serial,
                fast_flush=not args.slow_flush, trace=trace)
    if not args.quiet:
        how = "booted state loaded from the cache" if m.from_cache else "booted from the reset vector"
        print(f"{m.image.source}: build {m.image.build_id() or 'stock'}, crc32 {m.image.crc32:#010x}; {how} in "
              f"{m.boot_seconds:.1f} s; firmware time {m.ms} ms"
              + (", patch set up" if m.patch_ready else ", patch not set up" if m.image.patched else ""))
    for kind, value in args.steps or []:
        if kind == "key":
            n, _, hold = value.partition(":")
            m.key(int(n), int(hold) if hold else 60)
        elif kind == "inject":
            m.inject_key(int(value))
        elif kind == "scpi":
            reply = m.scpi(value)
            if reply and not args.quiet:
                print(f"{value} -> {reply.rstrip()}")
        elif kind == "wait-ms":
            m.wait_ms(int(value))
        elif kind == "shot":
            m.screenshot().save(value, scale=args.scale, margin=not args.no_margin, grid=not args.no_grid)
    pic = m.screenshot()
    pic.save(args.out, scale=args.scale, margin=not args.no_margin, grid=not args.no_grid)
    if not args.quiet:
        print(f"wrote {args.out} ({pic.describe()}) in {time.time() - t0:.1f} s")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--package", required=True, help="Scope.upp or a raw application image (.bin)")
    ap.add_argument("--out", required=True, help="PNG to write at the end")
    ap.add_argument("--boot-ms", type=int, default=BOOT_MS,
                    help=f"firmware time to run before the first action (default {BOOT_MS}: our patch sets itself up at 10000)")
    ap.add_argument("--key", action=Step, metavar="N[:HOLD_MS]")
    ap.add_argument("--inject", action=Step, metavar="N")
    ap.add_argument("--scpi", action=Step, metavar="TEXT")
    ap.add_argument("--wait-ms", action=Step, metavar="N")
    ap.add_argument("--shot", action=Step, metavar="FILE")
    ap.add_argument("--scale", type=int, default=2, help="enlargement of the PNG (default 2; 1 = 320 x 240)")
    ap.add_argument("--no-margin", action="store_true", help="no explaining strip under the picture")
    ap.add_argument("--no-grid", action="store_true", help="transparent pixels plain black, no stand-in grid")
    ap.add_argument("--no-cache", action="store_true", help="boot from the reset vector, do not read or write the cache")
    ap.add_argument("--pass-ms", type=int, default=30, help="firmware time per main-loop pass (default 30)")
    ap.add_argument("--slow-flush", action="store_true", help="emulate every bus write of a picture push")
    ap.add_argument("--trace", action="store_true", help="record every call from the start (slow)")
    ap.add_argument("--no-retrace", action="store_true", help="after a fault, do not run again to collect the last calls")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--model", nargs=2, metavar=("INTERNAL", "DISPLAY"),
                    help="pretend to be another model, e.g. --model HDS2202SE_LS HDS3202S (factory block +03C / +050)")
    ap.add_argument("--version", metavar="TEXT",
                    help="firmware version text of the factory block (+014), as the bootloader writes it at an install, "
                         "e.g. --version V4.10.0 for OWON's V4.10.0 package (the flash backup's says V2.5.1)")
    ap.add_argument("--serial", metavar="TEXT", help="serial number text of the factory block (+028) in place of the unit's")
    ap.set_defaults(steps=[])
    args = ap.parse_args(argv)
    for kind, value in args.steps or []:
        try:
            if kind == "key":
                n, _, hold = value.partition(":")
                if int(n) not in KEY_NAMES or (hold and int(hold) < 1):
                    raise ValueError
            elif kind in ("inject", "wait-ms") and int(value) < 0:
                raise ValueError
        except ValueError:
            ap.error(f"--{kind} {value}: not understood")
    try:
        return run(args, args.trace)
    except ImageError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except FirmwareFault as e:
        print(e.report, file=sys.stderr)
        if not args.trace and not args.no_retrace and e.kind not in ("power-off",):
            print("\nrunning the same steps again with call tracing, for the calls that led there ...", file=sys.stderr)
            try:
                run(args, True)
                print("the fault did not happen again with tracing on", file=sys.stderr)
            except FirmwareFault as e2:
                print(e2.report, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
