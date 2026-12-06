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
import zipfile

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
        ours = os.path.join(d, "patches", f"HDS272S-on-V8_build{n}_needs-OWON-HDS272_V8.hdspatch")
        back = os.path.join(d, "patches", "HDS272S-on-V8_back-to-OWON-firmware_needs-OWON-HDS272_V8.hdspatch")
        assert os.path.isfile(ours) and os.path.isfile(back), sorted(os.listdir(d))
        want_ours = mp.make(build, stock, model_name="HDS272S_1")
        want_back = mp.rename(stock, "HDS272S_1")
        assert fp.apply(stock, open(ours, "rb").read()) == want_ours, "the HDS272S patch does not make our package"
        assert fp.apply(stock, open(back, "rb").read()) == want_back, "the way-back patch does not make OWON's file renamed"
        for path, name_has in ((ours, "only for a scope that already shows V8"), (back, "OWON's own")):
            meta, _ = fp.read_patch(open(path, "rb").read())
            assert name_has in meta["name"], meta["name"]
        others = [f for f in os.listdir(os.path.join(d, "patches")) if "HDS272S" in f]
        assert sorted(others) == sorted([os.path.basename(ours), os.path.basename(back)]), others
        table = open(os.path.join(d, "models.md"), encoding="utf-8").read()
        assert re.search(r"\| HDS272S \(V8 only\) \| HDS272_V8 \(V8\.[\d.]+\) \| "
                         r"`HDS272S-on-V8_build\d+_needs-OWON-HDS272_V8\.hdspatch` \| `HDS272S_1` \|", table), table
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


def t_file_names_say_the_model_and_owons_file():
    """A patch file's name says the model as it is sold (not OWON's internal name: the HDS3202S is HDS2202SE_LS inside)
    and the entry of OWON's download page whose file it needs, so a user can tell which one to take. They sit in
    patches/ and, for the release page, in one zip whose name sorts below the app zip and the patcher page (GitHub lists
    a release's files by name, case ignored): most people need only the page."""
    if not (os.path.isfile(BUILD) and os.path.isdir(OWON)):
        return "skipped: no build package or no OWON files here"
    n = re.search(rb"build=(\d+)", mp.decode(open(BUILD, "rb").read())).group(1).decode()
    want = {f"{m}_build{n}_needs-OWON-{m}_V{v}.hdspatch"
            for m, v in (("HDS2202S", 2), ("HDS3202S", 2), ("HDS2202", 2), ("HDS2102S", 4), ("HDS2102", 4), ("HDS310S", 4),
                         ("HDS242S", 8), ("HDS242", 8), ("HDS272", 8), ("HDS307S", 8))}
    want |= {f"HDS272S-on-V8_build{n}_needs-OWON-HDS272_V8.hdspatch",
             "HDS272S-on-V8_back-to-OWON-firmware_needs-OWON-HDS272_V8.hdspatch"}
    with tempfile.TemporaryDirectory() as d:
        assert mr.main([BUILD, OWON, d]) == 0
        got = set(os.listdir(os.path.join(d, "patches")))
        assert got == want, f"missing {sorted(want - got)}, unexpected {sorted(got - want)}"
        page, pzip = f"OpenHDS_patcher_build{n}.html", f"patch-files-for-python_build{n}.zip"
        assert set(os.listdir(d)) == {"patches", page, pzip, "models.md"}, sorted(os.listdir(d))
        with zipfile.ZipFile(os.path.join(d, pzip)) as z:
            names = set(z.namelist())
            assert names == {f"patches/{f}" for f in want} | {"models.md", "README.txt"}, sorted(names)
            for f in want:
                assert z.read(f"patches/{f}") == open(os.path.join(d, "patches", f), "rb").read(), f
            assert "fwpatch.py apply" in z.read("README.txt").decode()
        order = sorted([pzip, page, "OpenHDS-Desktop-windows.zip"], key=str.lower)
        assert order == ["OpenHDS-Desktop-windows.zip", page, pzip], f"a release page would list {order}"
        table = open(os.path.join(d, "models.md"), encoding="utf-8").read()
        assert "| Patch file |" in table.splitlines()[0], table.splitlines()[0]
        for f in want - {"HDS272S-on-V8_back-to-OWON-firmware_needs-OWON-HDS272_V8.hdspatch"}:
            assert f"`{f}`" in table, f"models.md does not name {f}"
    return f"{len(want)} patch files named by model and OWON's file, in patches/ and one zip; models.md names them"


LIST_JS = r"""
const fs = require("fs");
const html = fs.readFileSync(process.argv[1], "utf8");
const part = (id) => new RegExp(`<script id="${id}">([\\s\\S]*?)</script>`).exec(html)[1];
const api = new Function(part("logic") + "\nreturn { describePatches, readPatch, fromBase64 };")();
const E = new Function(part("embedded") + "\nreturn EMBEDDED;")();
(async () => {
  const metas = [];
  for (const e of E) metas.push((await api.readPatch(api.fromBase64(e))).meta);
  console.log(api.describePatches(metas));
})();
"""


def t_page_names_the_models_as_sold():
    """The page lists the scopes by the names they are sold under and OWON's file by its download-page entry (not
    OWON's internal names, which say HDS2202SE_LS for the HDS3202S), one line per OWON file; a refusal names them so."""
    if not (os.path.isfile(BUILD) and os.path.isdir(OWON) and NODE):
        return "skipped: no build package, no OWON files or no Node"
    n = re.search(rb"build=(\d+)", mp.decode(open(BUILD, "rb").read())).group(1).decode()
    with tempfile.TemporaryDirectory() as d:
        assert mr.main([BUILD, OWON, d]) == 0
        page = os.path.join(d, f"OpenHDS_patcher_build{n}.html")
        r = subprocess.run([NODE, "-e", LIST_JS, page], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        lines = r.stdout.strip().splitlines()
        assert lines[0].startswith("This page holds patches for 10 OWON files"), lines[0]
        assert len(lines) == 11, lines
        body = "\n".join(lines[1:])
        for internal in ("HDS2202SE_LS", "HDS2102SE_LS", "HDS272SE_1", "HDS2202S_LS"):
            assert internal not in body, f"{internal} in the list:\n{body}"
        for sold, entry in (("HDS3202S", "HDS3202S_V2"), ("HDS310S", "HDS310S_V4"), ("HDS307S", "HDS307S_V8"),
                            ("HDS2202S", "HDS2202S_V2")):
            assert any(l.split()[0] == sold and f"OWON's file {entry} " in l for l in lines[1:]), f"{sold}:\n{body}"
        assert any(l.split()[0] == "HDS272," and "HDS272S" in l and "OWON's file HDS272_V8 " in l for l in lines[1:]), body
        wrong = owon_file("HDS2102S_1", "V1.")
        if wrong:
            r = subprocess.run([NODE, os.path.join(TOOLS, "patcher_node.js"), page, wrong, "-", os.path.join(d, "x.upp")],
                               capture_output=True, text=True)
            assert r.returncode == 1 and "HDS3202S_V2" in r.stdout and "HDS2202SE_LS V2.5.1" not in r.stdout, r.stdout
    return "the page and its refusal name the scopes as sold and OWON's files by their download-page entries"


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
