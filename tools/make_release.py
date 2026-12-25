#!/usr/bin/env python3
"""Release files for every model: one patch file per model and one patcher page that holds them all.

    python tools/make_release.py BUILD.upp OWON_FOLDER OUT_FOLDER [--pair STOCK.upp PATCHED.upp STATUS]...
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
               the page and the zip as a block for the release notes (not a release file: a release has the two, and the app
               for Windows and for Linux).
               The SHA-256 of every file written is printed at the end. `--sha256` makes the same block for any files:
               the app's files are made after this, and the notes list all of a release's files.

--pair         one more patch, for a program that is not BUILD.upp's: PATCHED.upp is our build for exactly STOCK.upp
               (another board or firmware line, built with its own target: tools/build_patch.py --target). Both must
               say the same model and version, PATCHED.upp must leave the FPGA slot empty and be built on STOCK.upp's
               program. STATUS is its text in models.md and behind the patch's name, which the page shows ("untried on a
               real scope"). The page finds every patch by the
               SHA-256 of the file it is given, so two files of one model name (two versions) never get each other's.
               `--pair` is for a STOCK.upp that is not OWON's file (the scope's own program packed from a backup): the
               page and models.md say so. `--pair-owon` takes the same three and is for a STOCK.upp that is OWON's
               own package: it is named like every other OWON file.

BUILD.upp is only ever paired with an OWON file of the program it is built on: a file whose program is another one is
left out, also when it carries BUILD.upp's own model name (an HDS242S on V8 and one on V11 are different programs).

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
REPORTED = {"HDS242S_1": ("V8.8.2", "https://github.com/FromAtotheZ/OpenHDS/issues/2"),
            "HDS242_1": ("V8.8.2", "https://github.com/FromAtotheZ/OpenHDS/issues/13"),
            "HDS252_1": ("V8.8.2", "https://github.com/FromAtotheZ/OpenHDS/discussions/18"),
            "HDS2102S_LS": ("V4.7.1", "https://github.com/FromAtotheZ/OpenHDS/issues/21"),
            "HDS272_1": ("V8.8.2", "https://github.com/FromAtotheZ/OpenHDS/issues/22")}
# what OWON's download page calls each model's current file (en.owon.com.cn/download.html, Exact Search: category,
# series, model; the version box holds "V" and the wanted major version, e.g. V8; tab "Latest Firmware")
DISPLAY = {"HDS2202S_LS": "HDS2202S", "HDS2202SE_LS": "HDS3202S", "HDS2202_LS": "HDS2202", "HDS2102S_LS": "HDS2102S",
           "HDS2102SE_LS": "HDS310S", "HDS2102_LS": "HDS2102", "HDS242S_1": "HDS242S", "HDS242_1": "HDS242",
           "HDS272S_1": "HDS272S", "HDS272_1": "HDS272", "HDS272SE_1": "HDS307S",
           "HDS2202SE_LSc": "HDS320S", "HDS252_1": "HO52", "HDS2102S_1": "HDS2102S", "HDS2102_1": "HDS2102"}
# models OWON offers no current file of their own for: name -> (the model whose file it is made from, its version start,
# the condition shown with it, why that file is its own). OWON's files of one version differ only in the model name (S or not, 42 or 72: same
# program, same FPGA bitstream; analysis in analysis/firmware_compare), and there is no HDS272S V8 file. A scope on
# another major version refuses the file ("upgrade error 4"), so on an HDS272S that runs V6 nothing happens.
# The HDS252_1 is sold by Hanmatek as the HO52, without any update file. Its owner installed the HDS242's V8.8.2 under its
# name, then our package made the same way, and reported both (Discussions 18, 2026-12-20); OWON's program knows the name
# (FUN_08016D44: a '5' at its fifth character).
DERIVED = {"HDS272S_1": ("HDS272_1", "V8.", "only for a scope that already shows V8.x",
                         "OWON offers no HDS272S V8 file, and its files of every other version are the HDS272's with another name"),
           "HDS252_1": ("HDS242_1", "V8.", "only for a scope that already shows V8.x",
                        "Hanmatek, who sells it, offers no update file, and an owner has installed the HDS242's under its name")}


# the old program generation's files (V1.5.1 .. V6.1.0): OWON names their entries otherwise, as the folders in its zips show
OLD_ENTRY = {"V1.5.1": "{}v1.5.1", "V2.0.4": "{}_v2.0.4", "V3.3.3": "{}V3", "V4.6.1": "{}V4", "V5.7.1": "{}v5.7.1", "V6.1.0": "{}v6.1.0"}


def entry(model, version):
    """The entry of OWON's download page for a model's file: the model as it is sold and the major version, HDS3202S_V2
    (the old generation's: OLD_ENTRY, HDS242SV3)."""
    if version in OLD_ENTRY and not model.endswith("_LSc"):
        return OLD_ENTRY[version].format(DISPLAY.get(model, model))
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


def program(plain):
    """The program section (slot 4) of a decoded update file, or None."""
    typ, off, size, _ = model_package.sections(plain)[model_package.APP_SLOT]
    return plain[off:off + size] if typ == 1 and size and off + size <= len(plain) else None


BUILT_ON_SHARE = 0.5         # a build keeps most of its stock program's bytes; two different programs share next to none


def built_on(patched_plain, stock_plain):
    """Is this package's program a patched copy of that stock file's program? At least as long, and more than half of
    the stock program's bytes still in their places (a patch changes sites and fills free areas; another program, also
    another version for the same model name, has other code everywhere)."""
    ours, stock = program(patched_plain), program(stock_plain)
    if not ours or not stock or len(ours) < len(stock):
        return False
    same = sum(a == b for a, b in zip(ours, stock))
    return same > BUILT_ON_SHARE * len(stock)


def pair_patch(stock, patched, owon_file=False, status=""):
    """--pair: -> (model, version, build number, patch) for our build `patched` of exactly `stock` (bytes as on disk).
    `owon_file` (--pair-owon): `stock` is OWON's own package, so the patch is named like every other OWON file's.
    `status` goes behind the patch's name, which the page shows before it makes the file."""
    sp, pp = model_package.decode(stock), model_package.decode(patched)
    model_package.check(sp, "the pair's stock file")
    model_package.check(pp, "the pair's patched file")
    ids = [(model_package.text(x[0xA0:0xC8]), model_package.text(x[4:0x14])) for x in (sp, pp)]
    if ids[0] != ids[1]:
        raise model_package.PackageError(f"the pair's files say {ids[0][0]} {ids[0][1]} and {ids[1][0]} {ids[1][1]}: "
                                         "a scope takes only its own model and version line")
    if model_package.sections(pp)[0][0] != 0:
        raise model_package.PackageError("the pair's patched file has its FPGA slot in use: an install would erase the "
                                         "scope's FPGA flash")
    if not built_on(pp, sp):
        raise model_package.PackageError("the pair's patched file is not built on its stock file's program")
    m = re.search(rb"build=(\d+)", pp)
    if not m:
        raise model_package.PackageError("the pair's patched file has no build number in it")
    model, version = ids[0]
    n = m.group(1).decode()
    disp = DISPLAY.get(model, model)
    source = f"OWON {version}" if owon_file else f"{version} stock package"
    return model, version, n, fwpatch.make(stock, patched, f"OpenHDS build {n} for the {disp} ({model}, {source})" + (f": {status}" if status else ""))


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
    pairs = []
    while "--pair" in argv or "--pair-owon" in argv:
        k = min(argv.index(o) for o in ("--pair", "--pair-owon") if o in argv)
        if len(argv) < k + 4:
            print(f"Not done. {argv[k]} needs STOCK.upp PATCHED.upp STATUS.")
            return 2
        pairs.append(tuple(argv[k + 1:k + 4]) + (argv[k] == "--pair-owon",))
        argv = argv[:k] + argv[k + 4:]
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
    own_model, own_version = model_package.text(b[0xA0:0xC8]), model_package.text(b[4:0x14])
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
            if not built_on(b, sp):
                raise model_package.PackageError("OWON's file does not carry the stock program our patch is built on")
            package = build if (model, version) == (own_model, own_version) else model_package.make(build, stock)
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
        for derived, (source, start, when, _) in sorted(DERIVED.items()):
            if model != source or not version.startswith(start):
                continue
            disp = DISPLAY.get(derived, derived)
            head, tail = f"{disp}-on-{start[:-1]}", f"_needs-OWON-{entry(model, version)}"
            for file_name, made, patch_name in (
                    (f"{head}_build{n}{tail}", model_package.make(build, stock, model_name=derived),
                     f"OpenHDS build {n} for the {disp} ({derived}, OWON {version}): {when}"),
                    (f"{head}_back-to-OWON-firmware{tail}", model_package.rename(stock, derived),
                     f"OWON's own firmware {version} for the {disp} ({derived}), no OpenHDS: the first step if the "
                     f"scope shows an older {start}x, and the way back ({when})")):
                p2 = fwpatch.make(stock, made, patch_name)
                open(os.path.join(out, "patches", file_name + ".hdspatch"), "wb").write(p2)
                patches.append(p2)
                print(f"  {file_name}.hdspatch  {len(p2):,} bytes  (from OWON's {DISPLAY.get(model, model)} file; {when})")
            rows.append((f"{disp} ({start[:-1]} only)", derived, f"{entry(model, version)} ({version})", len(stock),
                         hashlib.sha256(stock).hexdigest(), f"{tier(derived, version, made_from=model)} ({when})",
                         f"{head}_build{n}{tail}"))
    if not patches:
        print("Not done. No OWON file in the folder carries the program our patch is built on.")
        for x in left_out:
            print(f"  left out: {x}")
        return 1
    for stock_file, patched_file, status, owon_file in pairs:
        try:
            stock = open(stock_file, "rb").read()
            model, version, n2, patch = pair_patch(stock, open(patched_file, "rb").read(), owon_file, status)
        except (model_package.PackageError, fwpatch.PatchError, OSError) as e:
            print(f"Not done. --pair {stock_file}: {e}")
            return 1
        disp = DISPLAY.get(model, model)
        name = (f"{disp}_build{n2}_needs-OWON-{entry(model, version)}" if owon_file
                else f"{disp}_build{n2}_needs-{version}-stock-package")
        open(os.path.join(out, "patches", name + ".hdspatch"), "wb").write(patch)
        patches.append(patch)
        rows.append((f"{disp} ({version})", model, f"OWON's {version} package" if owon_file
                     else f"the {version} stock package (not an OWON download)", len(stock),
                     hashlib.sha256(stock).hexdigest(), status, name))
        print(f"  {name}.hdspatch  {len(patch):,} bytes  ({status})")
    html = fwpatch.page(patches)
    page = os.path.join(out, f"OpenHDS_patcher_build{n}.html")
    open(page, "w", encoding="utf-8", newline="\n").write(html)
    print(f"  {os.path.basename(page)}  {len(html):,} bytes, {len(patches)} patches")
    with open(os.path.join(out, "models.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("| Model | OWON's file (download page entry) | Patch file | Internal name | Its size | Its SHA-256 | Status |\n"
                "|---|---|---|---|---|---|---|\n")
        for disp, model, version, size, sha, t, name in sorted(rows, key=lambda r: (rank(r[5]), r[0])):
            f.write(f"| {disp} | {version} | `{name}.hdspatch` | `{model}` | {size:,} | `{sha}` | {t} |\n")
        for derived, (source, start, when, why) in sorted(DERIVED.items()):
            if any(r[1] == derived for r in rows):
                d, s = DISPLAY.get(derived, derived), DISPLAY.get(source, source)
                f.write(f"\nThe {d} ({start[:-1]} only) is made from OWON's {s} file: {why}. Its page entry and patch files "
                        f"come in two: OpenHDS, and OWON's own firmware under the {d} name (no OpenHDS: the first step if the scope "
                        f"shows an older {start}x, and the way back, "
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
