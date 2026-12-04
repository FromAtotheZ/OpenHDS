#!/usr/bin/env python3
"""The app's own firmware update, without a window: the Update dialog's sequence on the scope.

    desktop\\.venv\\Scripts\\python desktop\\tools\\realupdate.py PACKAGE [--delay 45] [--log-dir DIR]
    ... realupdate.py PACKAGE --sim                       the same on the simulated scope and a temp folder
    ... realupdate.py PACKAGE --sim --sim-model HDS2102S_LS      ... simulating another model of the family

It runs scopeapp.updater.Updater on a ScopeClient, as the Update dialog does, and prints every line
of the update's log as it is written, then the outcome. So what passes here is what the dialog's
Install button does: the package check (its header's model name must be the scope's internal model
name, its major version the one the scope runs: else the scope's bootloader refuses it, and the
check says why first), strips switched off and seen off (`:DECode X 0`, builds from
28892151 on), `:DECode UPDATE <delay>`, the copy to the scope's drive with the read-back, the wait
for the restart, and the build number read back at the end.

This installs firmware: the scope restarts, and its settings are reset as after every install.
Nothing is asked: starting the script is the confirmation. Close every other program that holds
the scope first (only one can). With SCOPEAPP_FORBID_REAL set the real scope is refused.

Exit code: 0 installed and confirmed. 1 no scope, or the update could not start (the reason is
printed; nothing was armed). 2 the update ran and was not confirmed.
"""
import argparse
import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")       # no window is ever shown
if os.name == "nt":
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
HERE = os.path.dirname(os.path.abspath(__file__))
DESKTOP = os.path.dirname(HERE)
if DESKTOP not in sys.path:
    sys.path.insert(0, DESKTOP)

from scopeapp import app as appmod, builds  # noqa: E402
from scopelink import models  # noqa: E402
from scopeapp.connection import ConnectionPolicy  # noqa: E402
from scopeapp.updater import Timing, Updater  # noqa: E402

CONNECT_SECONDS = 15.0


def pump(app, condition, seconds):
    end = time.perf_counter() + seconds
    while not condition():
        if time.perf_counter() > end:
            return False
        app.processEvents()
        time.sleep(0.005)
    return True


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("package")
    ap.add_argument("--delay", type=int, default=45, help="seconds from the command to the scope's restart (10..240)")
    ap.add_argument("--log-dir", default=None, help="where the update writes its log (default: desktop/logs)")
    ap.add_argument("--sim", action="store_true", help="the simulated scope and a temp folder for its drive")
    ap.add_argument("--sim-model", choices=sorted(models.MODELS), default=models.DEFAULT.name,
                    help="the model the simulated scope is (its internal name; default %(default)s)")
    args = ap.parse_args(argv)
    app = appmod.make_app()
    sim, speed = None, 1.0
    if args.sim:
        from scopeapp import simbench
        speed = 50.0
        sim = simbench.BenchSim(realistic=True, speed=speed, build=simbench.CURRENT_BUILD, model=args.sim_model)
        sim.dec["strips"] = True
    client = appmod.make_client(sim)
    client.open()
    if not pump(app, lambda: client.connected, CONNECT_SECONDS):
        print(f"no scope: {client.state} {client.reason}".rstrip())
        client.shutdown()
        return 1
    ident = client.identity
    fields = ident.idn.split(",")
    print(f"scope: {ident.display_name} ({ident.model_name}), build {builds.text(ident.build)}, runs "
          f"{fields[3].strip() if len(fields) > 3 else '?'}, patch commands {'on' if ident.patch else 'off'}")
    drives = client.make_drives() if hasattr(client, "make_drives") and client.make_drives else None
    if drives is None:
        from scopeapp.drive import WindowsDrives
        drives = WindowsDrives()
    seen = [0]
    up = Updater(client, drives, connection=ConnectionPolicy(auto=False), timing=Timing(delay=args.delay, speed=speed),
                 log_dir=args.log_dir or (tempfile.mkdtemp(prefix="realupdate_") if args.sim else None))

    def show():
        for line in up.lines[seen[0]:]:
            print("  " + line[1], flush=True)
        seen[0] = len(up.lines)
    up.changed.connect(show)
    if not up.choose(os.path.abspath(args.package)):
        print(f"package refused: {up.package_problem}")
        client.shutdown()
        return 1
    print(f"package: {up.package.path}, build {builds.text(up.package.build)} ({up.comparison() or 'not compared'})")
    why = up.why_not()
    if why or not up.start():
        print(f"not started: {why or 'the update refused to start'}")
        client.shutdown()
        return 1
    pump(app, lambda: up.phase == "done", (args.delay + 400) / speed)
    show()
    o = up.outcome
    if o is None:
        print("the update did not end in time; the scope restarts by itself whatever the PC does")
        code = 2
    else:
        print(("CONFIRMED: " if o.confirmed else "NOT CONFIRMED: ") + o.headline)
        print("  " + o.detail)
        for line in o.advice:
            print("  - " + line)
        code = 0 if o.confirmed else 1 if o.headline.startswith("Not started") else 2
    print(f"log: {up.log_path}")
    up.close()
    client.shutdown()
    pump(app, lambda: False, 0.3)
    return code


if __name__ == "__main__":
    sys.exit(main())
