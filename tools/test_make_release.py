#!/usr/bin/env python3
"""Self-test of tools/make_release.py on the real files (OWON's files are never part of the repository).

    python -B tools/test_make_release.py         prints `all passed`, or the failures (exit 1)

Needs our build package and a folder of OWON's files: OPENHDS_BUILD and OPENHDS_OWON, or fw/build/usb/Scope.upp and
owon_firmwares/ under the project folder. Without them it prints `skipped`. Runs the page's own code with Node when
Node is there. Standard library only, no USB."""
import glob
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import traceback

TOOLS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)
import fwpatch as fp  # noqa: E402
import make_release as mr  # noqa: E402
import model_package as mp  # noqa: E402

BUILD = os.environ.get("OPENHDS_BUILD", os.path.join(ROOT, "fw", "build", "usb", "Scope.upp"))
OWON = os.environ.get("OPENHDS_OWON", os.path.join(ROOT, "owon_firmwares"))
NODE = shutil.which("node")


def owon_file(model, version_start):
    for p in glob.glob(os.path.join(OWON, "*", "Scope.upp")):
        plain = mp.decode(open(p, "rb").read())
        if mp.text(plain[0xA0:0xC8]) == model and mp.text(plain[4:0x14]).startswith(version_start):
            return p
    return None


def t_hds272s_from_the_hds272_file():
    """OWON offers no V8 file for the HDS272S; its files of every other version are the HDS272's renamed. The release
    makes its package from the HDS272 V8 file, plus OWON's own firmware renamed (the way back), and the page asks."""
    src = owon_file("HDS272_1", "V8.")
    if not (os.path.isfile(BUILD) and src):
        return "skipped: no build package or no OWON HDS272 V8 file here"
    build, stock = open(BUILD, "rb").read(), open(src, "rb").read()
    n = re.search(rb"build=(\d+)", mp.decode(build)).group(1).decode()
    version = mp.text(mp.decode(stock)[4:0x14])
    with tempfile.TemporaryDirectory() as d:
        assert mr.main([BUILD, OWON, d]) == 0
        ours = os.path.join(d, f"HDS272S_1_{version}_build{n}.hdspatch")
        back = os.path.join(d, f"HDS272S_1_{version}_stock_renamed.hdspatch")
        assert os.path.isfile(ours) and os.path.isfile(back), sorted(os.listdir(d))
        want_ours = mp.make(build, stock, model_name="HDS272S_1")
        want_back = mp.rename(stock, "HDS272S_1")
        assert fp.apply(stock, open(ours, "rb").read()) == want_ours, "the HDS272S patch does not make our package"
        assert fp.apply(stock, open(back, "rb").read()) == want_back, "the way-back patch does not make OWON's file renamed"
        for path, name_has in ((ours, "only for a scope that already shows V8"), (back, "OWON's own")):
            meta, _ = fp.read_patch(open(path, "rb").read())
            assert name_has in meta["name"], meta["name"]
        others = [f for f in os.listdir(d) if f.endswith(".hdspatch") and "HDS272S_1" in f]
        assert sorted(others) == sorted([os.path.basename(ours), os.path.basename(back)]), others
        table = open(os.path.join(d, "models.md"), encoding="utf-8").read()
        assert re.search(r"\| HDS272S \(V8 only\) \| `HDS272S_1` \| HDS272 V8", table), table
        if not NODE:
            return "made; skipped the page check: no Node"
        page = os.path.join(d, f"OpenHDS_patcher_build{n}.html")
        run = lambda *choice: subprocess.run([NODE, os.path.join(TOOLS, "patcher_node.js"), page, src, "-",
                                              os.path.join(d, "out.upp")] + list(choice), capture_output=True, text=True)
        r = run()
        assert r.returncode == 1 and "more than one" in r.stdout, r.stdout
        r = run("for the HDS272S")                         # in two names: the page does not guess
        assert r.returncode == 1 and "fits more than one patch" in r.stdout, r.stdout
        for choice, want in ((f"build {n} for the HDS272 (", mp.make(build, stock)), (f"build {n} for the HDS272S", want_ours),
                             ("OWON's own", want_back)):
            r = run(choice)
            assert r.returncode == 0, f"{choice}: {r.stdout}"
            got = open(os.path.join(d, "out.upp"), "rb").read()
            assert got == want, f"choice {choice!r}: not the expected file"
        other = owon_file("HDS242_1", "V8.")
        if other:
            r = subprocess.run([NODE, os.path.join(TOOLS, "patcher_node.js"), page, other, "-", os.path.join(d, "o2.upp")],
                               capture_output=True, text=True)
            assert r.returncode == 0, f"a file with one patch needs no choice: {r.stdout}"
    return f"HDS272S package and way back from OWON's HDS272 {version} file; page asks and makes all three"


def main():
    failed = 0
    for name, fn in sorted((k, v) for k, v in globals().items() if k.startswith("t_")):
        try:
            note = fn()
            if note:
                print(f"{name}: {note}")
        except Exception:
            failed += 1
            print(f"FAILED {name}")
            traceback.print_exc()
    print("all passed" if not failed else f"{failed} FAILED")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
