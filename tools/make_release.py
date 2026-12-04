#!/usr/bin/env python3
"""Release files for every model: one patch file per model and one patcher page that holds them all.

    python tools/make_release.py BUILD.upp OWON_FOLDER OUT_FOLDER

BUILD.upp      our patched package for the HDS2202S (fw/build/usb/Scope.upp of tools/build_patch.py)
OWON_FOLDER    OWON's own update files, each `Scope.upp` in a folder of its own (as OWON's zips unpack); files whose
               program is not the one our patch is built on are listed and left out
OUT_FOLDER     gets <model>_<version>_build<N>.hdspatch per model, OpenHDS_patcher_build<N>.html, and models.md (the
               table for the install notes)

The HDS2202S package is used as it is (the one installed on the scope this project is developed on); every other
model's package comes from tools/model_package.py (the same program, that model's name and version, cut to the
length of OWON's own program). Each patch file is checked by tools/fwpatch.py: it holds only our bytes and gives its
package back. Nothing of OWON's goes into OUT_FOLDER. Standard library only."""
import hashlib
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fwpatch  # noqa: E402
import model_package  # noqa: E402

TESTED = {"HDS2202S_LS"}                                         # installed and used on real hardware
# what OWON's download page calls each model's current file (en.owon.com.cn/download.html, "Latest Firmware";
# the page shows an entry once the version box holds the scope's own version as digits)
DISPLAY = {"HDS2202S_LS": "HDS2202S", "HDS2202SE_LS": "HDS3202S", "HDS2202_LS": "HDS2202", "HDS2102S_LS": "HDS2102S",
           "HDS2102SE_LS": "HDS310S", "HDS2102_LS": "HDS2102", "HDS242S_1": "HDS242S", "HDS242_1": "HDS242",
           "HDS272S_1": "HDS272S", "HDS272_1": "HDS272", "HDS272SE_1": "HDS307S"}


def tier(model):
    if model in TESTED:
        return "tested on real hardware"
    if model.startswith("HDS2202"):
        return "not tested: same FPGA design as the tested model"
    if model.endswith("_LS"):
        return "not tested: 100 MHz board, other FPGA design"
    return "not tested: older board generation, other FPGA design"


def main(argv):
    if len(argv) != 3:
        print(__doc__)
        return 2
    build_file, owon, out = argv
    build = open(build_file, "rb").read()
    b = model_package.decode(build)
    m = re.search(rb"build=(\d+)", b)
    if not m:
        print("Not done. The build package has no build number in it.")
        return 1
    n = m.group(1).decode()
    own_model = model_package.text(b[0xA0:0xC8])
    os.makedirs(out, exist_ok=True)
    rows, patches, left_out = [], [], []
    for d in sorted(os.listdir(owon)):
        p = os.path.join(owon, d, "Scope.upp")
        if not os.path.isfile(p):
            continue
        stock = open(p, "rb").read()
        sp = model_package.decode(stock)
        model, version = model_package.text(sp[0xA0:0xC8]), model_package.text(sp[4:0x14])
        try:
            package = build if model == own_model else model_package.make(build, stock)
        except model_package.PackageError as e:
            left_out.append(f"{model} {version}: {e}")
            continue
        name =f"{model}_{version}_build{n}"
        patch = fwpatch.make(stock, package, f"OpenHDS build {n} for the {DISPLAY.get(model, model)} ({model}, OWON {version})")
        open(os.path.join(out, name + ".hdspatch"), "wb").write(patch)
        patches.append(patch)
        rows.append((DISPLAY.get(model, model), model, version, len(stock), hashlib.sha256(stock).hexdigest(), tier(model), name))
        print(f"  {name}.hdspatch  {len(patch):,} bytes  ({tier(model)})")
    if not patches:
        print("Not done. No OWON file in the folder carries the program our patch is built on.")
        return 1
    html = fwpatch.page(patches)
    page = os.path.join(out, f"OpenHDS_patcher_build{n}.html")
    open(page, "w", encoding="utf-8", newline="\n").write(html)
    print(f"  {os.path.basename(page)}  {len(html):,} bytes, {len(patches)} models")
    with open(os.path.join(out, "models.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write(f"| Model | Internal name | OWON's file | Its size | Its SHA-256 | Status |\n|---|---|---|---|---|---|\n")
        for disp, model, version, size, sha, t, name in sorted(rows, key=lambda r: (r[5] != "tested on real hardware", r[0])):
            f.write(f"| {disp} | `{model}` | {version} | {size:,} | `{sha}` | {t} |\n")
    for x in left_out:
        print(f"  left out: {x}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
