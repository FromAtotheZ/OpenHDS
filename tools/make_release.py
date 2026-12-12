#!/usr/bin/env python3
"""Release files for every model: one patch file per model and one patcher page that holds them all.

    python tools/make_release.py BUILD.upp OWON_FOLDER OUT_FOLDER
    python tools/make_release.py --sha256 FILE...      only the release notes' SHA-256 block for these files

BUILD.upp      our patched package for the HDS2202S (fw/build/usb/Scope.upp of tools/build_patch.py)
OWON_FOLDER    OWON's own update files, each `Scope.upp` in a folder of its own (as OWON's zips unpack); files whose
               program is not the one our patch is built on are listed and left out
OUT_FOLDER     gets OpenHDS_patcher_build<N>.html (all patches inside: the one file most people need), models.md (the
               table for the install notes), patches/<model>_build<N>_needs-OWON-<OWON's entry>.hdspatch per model (the
               model as it is sold, the entry of OWON's download page whose file it needs, e.g.
               HDS3202S_build<N>_needs-OWON-HDS3202S_V2.hdspatch), and patch-files-for-python_build<N>.zip (patches/,
               models.md, a README) to attach to a release in their place. GitHub lists a release's files by name, case
               ignored: OpenHDS-Desktop-windows.zip, the page, then this zip. Last, sha256_build<N>.md: the SHA-256 of
               the page and the zip as a block for the release notes (not a release file: a release has exactly three).
               The SHA-256 of every file written is printed at the end. `--sha256` makes the same block for any files:
               the app zip is made after this, and the notes list all three of a release's files.

The HDS2202S package is used as it is (the one installed on the scope this project is developed on); every other
model's package comes from tools/model_package.py (the same program, that model's name and version, cut to the
length of OWON's own program). Each patch file is checked by tools/fwpatch.py: it holds only our bytes and gives its
package back. Nothing of OWON's goes into OUT_FOLDER. Standard library only."""
import hashlib
import os
import re
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fwpatch  # noqa: E402
import model_package  # noqa: E402

# Statuses hold for the exact version of OWON's file that was installed (as the file's header says it): a newer file
# of the same line is untried until someone installs it.
TESTED = {"HDS2202S_LS": "V2.5.1"}                               # installed and used here: model -> OWON's version
# models a user installed OpenHDS on and reported working: model -> (OWON's version, the report)
REPORTED = {"HDS242S_1": ("V8.8.2", "https://github.com/FromAtotheZ/OpenHDS/issues/2")}
# what OWON's download page calls each model's current file (en.owon.com.cn/download.html, Exact Search: category,
# series, model; the version box holds "V" and the wanted major version, e.g. V8; tab "Latest Firmware")
DISPLAY = {"HDS2202S_LS": "HDS2202S", "HDS2202SE_LS": "HDS3202S", "HDS2202_LS": "HDS2202", "HDS2102S_LS": "HDS2102S",
           "HDS2102SE_LS": "HDS310S", "HDS2102_LS": "HDS2102", "HDS242S_1": "HDS242S", "HDS242_1": "HDS242",
           "HDS272S_1": "HDS272S", "HDS272_1": "HDS272", "HDS272SE_1": "HDS307S"}
# models OWON offers no current file of their own for: name -> (the model whose file it is made from, its version start,
# the condition shown with it). OWON's files of one version differ only in the model name (S or not, 42 or 72: same
# program, same FPGA bitstream; analysis in analysis/firmware_compare), and there is no HDS272S V8 file. A scope on
# another major version refuses the file ("upgrade error 4"), so on an HDS272S that runs V6 nothing happens.
DERIVED = {"HDS272S_1": ("HDS272_1", "V8.", "only for a scope that already shows V8.x")}


def entry(model, version):
    """The entry of OWON's download page for a model's file: the model as it is sold and the major version, HDS3202S_V2."""
    return f"{DISPLAY.get(model, model)}_V{version.lstrip('V').split('.')[0]}"


TESTED_TEXT = "tested: developed and used on one"
REPORTED_TEXT = "works: installed by a user, who reported back ([report]({}))"
SAME_FILE_TEXT = "should work: the same file as the {}'s but for the name"
UNTRIED_TEXT = "should work; not tried on one yet"


def tier(model, version, made_from=None):
    """The status column, for OWON's file of this exact version. OWON's files of one version differ only in the model
    name (the program and the FPGA part the same: analysis/firmware_compare), so a model whose file has the version of
    a tested or reported one gets SAME_FILE_TEXT naming that one. made_from: the model whose OWON file this model's
    package is made from (DERIVED); its row names that model and never takes that model's "tested" or "works"."""
    if TESTED.get(model) == version:
        return TESTED_TEXT
    if REPORTED.get(model, ("",))[0] == version:
        return REPORTED_TEXT.format(REPORTED[model][1])
    if made_from:
        return SAME_FILE_TEXT.format(DISPLAY.get(made_from, made_from))
    known = [m for m, v in TESTED.items() if v == version] + [m for m, (v, _) in REPORTED.items() if v == version]
    return SAME_FILE_TEXT.format(DISPLAY.get(known[0], known[0])) if known else UNTRIED_TEXT


def rank(status):
    """Where a row goes in models.md: tested first, then works, then the rest (by name), so no row cites one below it."""
    return 0 if status.startswith(TESTED_TEXT) else 1 if status.startswith(REPORTED_TEXT.split("(")[0]) else 2


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_block(paths):
    """The release notes' block: each file's SHA-256 in sha256sum's format (file names only, no folders), in a code
    block, and how to check a download."""
    lines = "\n".join(f"{sha256_file(p)}  {os.path.basename(p)}" for p in paths)
    return ("**Check your download.** The SHA-256 of each file of this release is below. To see a file's: on Windows "
            "`certutil -hashfile <file> SHA256` in a Command Prompt, on macOS `shasum -a 256 <file>`, on Linux "
            "`sha256sum <file>`. The long number it prints must be the one here (upper or lower case does not matter); "
            "if it is not, the file is not the one released: do not use it.\n\n"
            f"```\n{lines}\n```\n")


def main(argv):
    if argv[:1] == ["--sha256"]:
        missing = [p for p in argv[1:] if not os.path.isfile(p)]
        if missing or len(argv) < 2:
            print("Not done. No such file: " + ", ".join(missing) if missing else "Not done. Name the files.")
            return 1
        print(sha256_block(argv[1:]), end="")
        return 0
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
    os.makedirs(os.path.join(out, "patches"), exist_ok=True)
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
        name = f"{DISPLAY.get(model, model)}_build{n}_needs-OWON-{entry(model, version)}"
        patch = fwpatch.make(stock, package, f"OpenHDS build {n} for the {DISPLAY.get(model, model)} ({model}, OWON {version})")
        open(os.path.join(out, "patches", name + ".hdspatch"), "wb").write(patch)
        patches.append(patch)
        rows.append((DISPLAY.get(model, model), model, f"{entry(model, version)} ({version})", len(stock),
                     hashlib.sha256(stock).hexdigest(), tier(model, version), name))
        print(f"  {name}.hdspatch  {len(patch):,} bytes  ({tier(model, version)})")
        for derived, (source, start, when) in sorted(DERIVED.items()):
            if model != source or not version.startswith(start):
                continue
            disp = DISPLAY.get(derived, derived)
            head, tail = f"{disp}-on-{start[:-1]}", f"_needs-OWON-{entry(model, version)}"
            for file_name, made, patch_name in (
                    (f"{head}_build{n}{tail}", model_package.make(build, stock, model_name=derived),
                     f"OpenHDS build {n} for the {disp} ({derived}, OWON {version}): {when}"),
                    (f"{head}_back-to-OWON-firmware{tail}", model_package.rename(stock, derived),
                     f"OWON's own firmware {version} for the {disp} ({derived}), no OpenHDS: the way back, {when}")):
                p2 = fwpatch.make(stock, made, patch_name)
                open(os.path.join(out, "patches", file_name + ".hdspatch"), "wb").write(p2)
                patches.append(p2)
                print(f"  {file_name}.hdspatch  {len(p2):,} bytes  (from OWON's {DISPLAY.get(model, model)} file; {when})")
            rows.append((f"{disp} ({start[:-1]} only)", derived, f"{entry(model, version)} ({version})", len(stock),
                         hashlib.sha256(stock).hexdigest(), f"{tier(derived, version, made_from=model)} ({when})",
                         f"{head}_build{n}{tail}"))
    if not patches:
        print("Not done. No OWON file in the folder carries the program our patch is built on.")
        return 1
    html = fwpatch.page(patches)
    page = os.path.join(out, f"OpenHDS_patcher_build{n}.html")
    open(page, "w", encoding="utf-8", newline="\n").write(html)
    print(f"  {os.path.basename(page)}  {len(html):,} bytes, {len(patches)} patches")
    with open(os.path.join(out, "models.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("| Model | OWON's file (download page entry) | Patch file | Internal name | Its size | Its SHA-256 | Status |\n"
                "|---|---|---|---|---|---|---|\n")
        for disp, model, version, size, sha, t, name in sorted(rows, key=lambda r: (rank(r[5]), r[0])):
            f.write(f"| {disp} | {version} | `{name}.hdspatch` | `{model}` | {size:,} | `{sha}` | {t} |\n")
        for derived, (source, start, when) in sorted(DERIVED.items()):
            if any(r[1] == derived for r in rows):
                d, s = DISPLAY.get(derived, derived), DISPLAY.get(source, source)
                f.write(f"\nThe {d} ({start[:-1]} only) is made from OWON's {s} file: OWON offers no {d} {start[:-1]} file, and "
                        f"its files of every other version are the {s}'s with another name. Its page entry and patch files "
                        f"come in two: OpenHDS, and OWON's own firmware under the {d} name (no OpenHDS: the way back, "
                        f"`{d}-on-{start[:-1]}_back-to-OWON-firmware_needs-OWON-{s}_{start[:-1]}.hdspatch`). "
                        f"{when[0].upper() + when[1:]}: a scope on another version refuses both (\"upgrade error 4\") and "
                        "stays as it is.\n")
    pzip = os.path.join(out, f"patch-files-for-python_build{n}.zip")
    with zipfile.ZipFile(pzip, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.txt", README.format(n=n))
        z.write(os.path.join(out, "models.md"), "models.md")
        for f in sorted(os.listdir(os.path.join(out, "patches"))):
            z.write(os.path.join(out, "patches", f), "patches/" + f)
    print(f"  {os.path.basename(pzip)}  {os.path.getsize(pzip):,} bytes")
    sums = os.path.join(out, f"sha256_build{n}.md")
    with open(sums, "w", encoding="utf-8", newline="\n") as f:
        f.write(sha256_block([page, pzip]))
    print(f"  {os.path.basename(sums)}  the SHA-256 block for the release notes (the page and the zip; add the app zip's"
          f" with --sha256)")
    for x in left_out:
        print(f"  left out: {x}")
    print("SHA-256 of the files written:")
    for p in [page, os.path.join(out, "models.md")] + \
            [os.path.join(out, "patches", f) for f in sorted(os.listdir(os.path.join(out, "patches")))] + [pzip]:
        print(f"  {sha256_file(p)}  {os.path.relpath(p, out).replace(os.sep, '/')}")
    return 0


README = """OpenHDS build {n}: the patch files, one per model, for the Python tool.

You do not need these if you use the patcher page (OpenHDS_patcher_build{n}.html): it holds the same patches.

Each name says the model it is for and the file of OWON's download page it needs, e.g.
  HDS3202S_build{n}_needs-OWON-HDS3202S_V2.hdspatch  ->  an HDS3202S, OWON's file "HDS3202S_V2"
models.md lists OWON's exact file (size, SHA-256) for each.

    python tools/fwpatch.py apply Scope.upp patches/<the file for your model>

writes patched/Scope.upp (tools/fwpatch.py is in the repository: https://github.com/FromAtotheZ/OpenHDS).
Install it as release/INSTALL.md in the repository says.
"""


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
