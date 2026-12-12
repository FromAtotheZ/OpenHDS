#!/usr/bin/env python3
"""Self-test of tools/make_release.py on the real files (OWON's files are never part of the repository).

    python -B tools/test_make_release.py         prints `all passed`, or the failures (exit 1)

Needs our build package and a folder of OWON's files: OPENHDS_BUILD and OPENHDS_OWON, or fw/build/usb/Scope.upp and
owon_firmwares/ under the project folder. Without them those tests print `skipped`; the status tests (t_status_*) run on
stand-in files and need neither. Runs the page's own code with Node when Node is there. Standard library only, no USB."""
import contextlib
import glob
import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import traceback
import zipfile
from unittest import mock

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
        sums = f"sha256_build{n}.md"
        assert set(os.listdir(d)) == {"patches", page, pzip, "models.md", sums}, sorted(os.listdir(d))
        block = open(os.path.join(d, sums), encoding="utf-8").read()
        want_lines = [f"{hashlib.sha256(open(os.path.join(d, f), 'rb').read()).hexdigest()}  {f}" for f in (page, pzip)]
        got_lines = [l for l in block.splitlines() if re.fullmatch(r"[0-9a-f]{64}  \S+", l)]
        assert got_lines == want_lines, f"the release notes' block:\n{block}"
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


def t_sha256_block_for_the_release_notes():
    """The block the release notes include: each file's SHA-256 in sha256sum's format (so `sha256sum -c` takes it), in
    a code block, and how to check a download on Windows, macOS and Linux. Needs no OWON file."""
    with tempfile.TemporaryDirectory() as d:
        files = []
        for name, body in (("OpenHDS-Desktop-windows.zip", b"app"), ("OpenHDS_patcher_build1.html", b"<!doctype html>")):
            files.append(os.path.join(d, name))
            open(files[-1], "wb").write(body)
        block = mr.sha256_block(files)
        lines = block.splitlines()
        want = [f"{hashlib.sha256(b).hexdigest()}  {n}" for n, b in (("OpenHDS-Desktop-windows.zip", b"app"),
                                                                     ("OpenHDS_patcher_build1.html", b"<!doctype html>"))]
        assert lines[lines.index("```") + 1:][:3] == want + ["```"], block
        for how in ("certutil -hashfile", "SHA256", "shasum -a 256", "sha256sum"):
            assert how in block, f"{how!r} missing:\n{block}"
        assert d not in block and d.replace("\\", "/") not in block, "the block names a local folder"
    return "sha256sum lines in a code block, with the commands for Windows, macOS and Linux"


def t_sha256_from_the_command_line():
    """`make_release.py --sha256 FILE...` prints the same block for any files: the app zip is made after the patch
    files, and the release notes list all three of a release's files. A missing file is refused."""
    import contextlib
    import io
    with tempfile.TemporaryDirectory() as d:
        a = os.path.join(d, "a.zip")
        open(a, "wb").write(b"zip")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            assert mr.main(["--sha256", a]) == 0
        assert out.getvalue() == mr.sha256_block([a]), out.getvalue()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            assert mr.main(["--sha256", a, os.path.join(d, "missing.html")]) == 1
        assert "missing.html" in out.getvalue() and "```" not in out.getvalue(), out.getvalue()
    return "prints the block; a missing file: exit 1, no block"


REPORT = "https://github.com/FromAtotheZ/OpenHDS/issues/2"


def t_status_of_a_model():
    """tier(): "tested" and "works" only for the exact version that was installed (a newer OWON file of the same line
    is untried); "the same file as X's" only where X's file of that exact version was tried; a model whose package is
    made from another model's file (DERIVED) names that model and never takes its "tested" or "works". Needs no OWON
    file."""
    same = mr.SAME_FILE_TEXT.format
    assert mr.tier("HDS2202S_LS", "V2.5.1") == mr.TESTED_TEXT
    assert mr.tier("HDS242S_1", "V8.8.2") == mr.REPORTED_TEXT.format(REPORT)
    assert mr.tier("HDS2202SE_LS", "V2.5.1") == same("HDS2202S")
    assert mr.tier("HDS242_1", "V8.8.2") == mr.tier("HDS272_1", "V8.8.2") == same("HDS242S")
    assert mr.tier("HDS2102S_LS", "V4.7.1") == mr.UNTRIED_TEXT
    for model, version in (("HDS2202S_LS", "V2.5.2"), ("HDS2202S_LS", "V2.6"), ("HDS242S_1", "V8.9.0"),
                           ("HDS242_1", "V8.9.0"), ("HDS2202SE_LS", "V2.5.2"), ("HDS272_1", "V8.8.20")):
        assert mr.tier(model, version) == mr.UNTRIED_TEXT, f"{model} {version}: {mr.tier(model, version)}"
    assert mr.tier("HDS272S_1", "V8.8.2", made_from="HDS272_1") == same("HDS272")
    assert mr.tier("HDS272S_1", "V8.9.0", made_from="HDS272_1") == same("HDS272")      # the file is the HDS272's anyway
    with mock.patch.dict(mr.TESTED, {"HDS272_1": "V8.8.2"}), \
            mock.patch.dict(mr.REPORTED, {"HDS272_1": ("V8.8.2", "https://example.invalid/272")}):
        assert mr.tier("HDS272_1", "V8.8.2") == mr.TESTED_TEXT
        derived = mr.tier("HDS272S_1", "V8.8.2", made_from="HDS272_1")
        assert derived == same("HDS272"), derived
    with mock.patch.dict(mr.REPORTED, {"HDS272S_1": ("V8.8.2", "https://example.invalid/272s")}):
        assert mr.tier("HDS272S_1", "V8.8.2", made_from="HDS272_1") == mr.REPORTED_TEXT.format("https://example.invalid/272s")
    return "tested / works on the exact version only; a derived row names its source and takes none of its status"


def fake_upp(model, version, extra=b""):
    """An update file as model_package reads it: the version at 4, the model at 0xA0 (nothing else of OWON's)."""
    plain = bytearray(0x100)
    plain[4:4 + len(version)] = version.encode()
    plain[0xA0:0xA0 + len(model)] = model.encode()
    return mp.encode(bytes(plain) + extra)


def models_table(files, **patches):
    """make_release.main on stand-in files (model, version) with model_package.make / rename and fwpatch.make / page
    stood in for: -> the rows of models.md as {model: status} in table order. patches: dicts to patch in mr."""
    with tempfile.TemporaryDirectory() as d, contextlib.ExitStack() as stack:
        build = os.path.join(d, "build.upp")
        open(build, "wb").write(fake_upp("HDS2202S_LS", "V2.5.1", b" build=123 "))
        owon = os.path.join(d, "owon")
        for k, (model, version) in enumerate(files):
            os.makedirs(os.path.join(owon, f"f{k}"))
            open(os.path.join(owon, f"f{k}", "Scope.upp"), "wb").write(fake_upp(model, version))
        stack.enter_context(mock.patch.object(mr.model_package, "make", lambda *a, **k: b"package"))
        stack.enter_context(mock.patch.object(mr.model_package, "rename", lambda *a, **k: b"renamed"))
        stack.enter_context(mock.patch.object(mr.fwpatch, "make", lambda stock, package, name: name.encode()))
        stack.enter_context(mock.patch.object(mr.fwpatch, "page", lambda patches: "<!doctype html>"))
        for name, values in patches.items():
            stack.enter_context(mock.patch.dict(getattr(mr, name), values))
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        assert mr.main([build, owon, os.path.join(d, "out")]) == 0
        lines = open(os.path.join(d, "out", "models.md"), encoding="utf-8").read().splitlines()
    rows = [line.split(" | ") for line in lines[2:] if line.startswith("| ")]
    return [(r[0][2:], r[-1][:-2]) for r in rows]


FILES = (("HDS2102S_LS", "V4.7.1"), ("HDS2202SE_LS", "V2.5.1"), ("HDS2202S_LS", "V2.5.1"), ("HDS242_1", "V8.8.2"),
         ("HDS242S_1", "V8.8.2"), ("HDS272_1", "V8.8.2"), ("HDS272SE_1", "V8.8.2"))


def t_status_column_of_models_md():
    """models.md (made from stand-ins: no OWON file needed): the tested and the working models first, then the rest by
    name, so no row cites one below it; the HDS272S row names the HDS272's file and takes none of its status; a newer
    OWON file than the one tried is untried."""
    rows = models_table(FILES)
    status = dict(rows)
    assert [m for m, _ in rows] == ["HDS2202S", "HDS242S", "HDS2102S", "HDS242", "HDS272", "HDS272S (V8 only)",
                                    "HDS307S", "HDS3202S"], rows
    assert status["HDS2202S"] == mr.TESTED_TEXT and status["HDS242S"] == mr.REPORTED_TEXT.format(REPORT), rows
    assert status["HDS272S (V8 only)"] == (mr.SAME_FILE_TEXT.format("HDS272") +
                                           " (only for a scope that already shows V8.x)"), status["HDS272S (V8 only)"]
    for m in ("HDS242", "HDS272", "HDS307S"):
        assert status[m] == mr.SAME_FILE_TEXT.format("HDS242S"), (m, status[m])
    status = dict(models_table(FILES, REPORTED={"HDS272_1": ("V8.8.2", "https://example.invalid/272")}))
    assert status["HDS272"].startswith("works") and "example.invalid" in status["HDS272"], status
    assert not status["HDS272S (V8 only)"].startswith(("works", "tested")), status["HDS272S (V8 only)"]
    assert "example.invalid" not in status["HDS272S (V8 only)"], status["HDS272S (V8 only)"]
    newer = [(m, "V8.9.0" if v.startswith("V8.") else "V2.5.2" if v == "V2.5.1" else v) for m, v in FILES]
    rows = models_table(newer)
    assert all(s.startswith(mr.UNTRIED_TEXT) or s.startswith(mr.SAME_FILE_TEXT.format("HDS272")) for _, s in rows), rows
    return "tested and works on top; HDS272S names the HDS272 and inherits nothing; newer versions are untried"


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
