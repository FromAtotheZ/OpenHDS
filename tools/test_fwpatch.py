#!/usr/bin/env python3
"""Self-test of tools/fwpatch.py: the patch file that turns OWON's own update file into a patched one.

    python -B tools/test_fwpatch.py        prints `all passed`, or the failures (exit 1)

Standard library only, no USB. Everything runs on made-up update files; the last test also runs on the real
ones (OWON's Scope.upp and a package of this project) when both are there, and is skipped when not.
"""
import contextlib
import io
import json
import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import traceback
import zlib

TOOLS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)
import fwpatch as fp  # noqa: E402

R = random.Random(20261202)
HEAD = 0xC8


def fake_upp(body, version="V2.5.1", model="HDS2202S_LS"):
    """A file shaped like an OWON update file (header with CRC, version, model; then `body`), as it is on disk."""
    h = bytearray(HEAD)
    h[0x04:0x04 + len(version)] = version.encode()
    h[0x14:0x14 + 11] = b"UpgradePack"
    struct.pack_into("<IIII", h, 0x60, 1, HEAD, len(body), zlib.crc32(body))
    h[0xA0:0xA0 + len(model)] = model.encode()
    plain = bytearray(h + body)
    struct.pack_into("<I", plain, 0, zlib.crc32(plain[4:]))
    return fp.encode(bytes(plain))


def pair():
    """(stock file, patched file, the 64 bytes that moved, the 300 new bytes): a patched file that drops the
    stock file's first 500 body bytes, moves a block, puts new bytes over two places and ends in blank fill."""
    stock_body = R.randbytes(6000)
    moved = stock_body[4000:4064]
    new = R.randbytes(300)
    body = bytearray(stock_body[500:])
    body[100:100 + 64] = moved                     # a block of the stock file at another place
    body[1000:1000 + 300] = new                    # our own bytes
    body[2000:2004] = b"\x12\xf0\x34\xf8"          # a patch site: four bytes
    body += b"\xff" * 300                          # the blank end of a slot
    return fake_upp(stock_body), fake_upp(bytes(body)), moved, new


def windows_in(data, stock_plain):
    grams = {stock_plain[i:i + fp.K] for i in range(len(stock_plain) - fp.K + 1)}
    return sum(1 for i in range(len(data) - fp.K + 1) if data[i:i + fp.K] in grams)


def rebuilt(meta, ops):
    """a patch file from a (changed) description and list of steps: what a damaged or made-up patch looks like"""
    return fp.write_patch(meta, ops)


def raises(text, fn, *a):
    try:
        fn(*a)
    except fp.PatchError as e:
        assert text.lower() in str(e).lower(), f"the message does not say {text!r}: {e}"
        return str(e)
    raise AssertionError(f"no PatchError (wanted one that says {text!r})")


def t_codec():
    for n in (0, 1, 7, 8, 9, 1000, 1001):
        d = R.randbytes(n)
        ref = bytes((b + fp.KEY[i % 8]) & 0xFF for i, b in enumerate(d))
        assert fp.encode(d) == ref, f"encode differs from the format's rule at {n} bytes"
        assert fp.decode(ref) == d, f"decode(encode(x)) != x at {n} bytes"


def t_round_trip():
    stock, patched, moved, new = pair()
    patch = fp.make(stock, patched, "test build")
    assert fp.apply(stock, patch) == patched, "stock + patch is not the patched file, byte for byte"


def t_only_our_bytes():
    """The point of the format: the patch file carries no piece of the stock file. Whatever of the patched file
    is in the stock file anywhere is a "copy from your file" step, not data."""
    stock, patched, moved, new = pair()
    patch = fp.make(stock, patched, "test build")
    meta, ops = fp.read_patch(patch)
    plain = fp.decode(stock)
    data = [op[1] for op in ops if op[0] == "D"]
    assert data, "no data steps at all"
    for d in data:
        assert windows_in(d, plain) == 0, f"{windows_in(d, plain)} runs of {fp.K} bytes of the stock file are in a data step"
    assert new in b"".join(data), "our 300 new bytes are not in the data steps as they are"
    for form in (moved, fp.encode(moved)):
        assert form not in patch, "the block that moved inside the stock file is in the patch file"
    assert meta["bytes"]["new"] == sum(len(d) for d in data), "the count of new bytes in the description is wrong"
    assert meta["bytes"]["new"] < 300 + 4 + HEAD, f"{meta['bytes']['new']} new bytes for 304 changed ones and a header"
    assert meta["bytes"]["new"] + meta["bytes"]["stock"] + meta["bytes"]["fill"] == len(patched), "the three counts do not add up to the file"


def t_fill():
    stock, patched, moved, new = pair()
    meta, ops = fp.read_patch(fp.make(stock, patched, "test build"))
    fills = [op for op in ops if op[0] == "F"]
    assert any(op[1] == 0xFF and op[2] >= 300 - fp.K for op in fills), f"the 300 blank bytes are not a fill step: {fills}"


def t_same_patch_every_time():
    stock, patched, moved, new = pair()
    assert fp.make(stock, patched, "test build") == fp.make(stock, patched, "test build"), "two makes of the same pair differ"


def t_description():
    stock, patched, moved, new = pair()
    meta, ops = fp.read_patch(fp.make(stock, patched, "test build"))
    assert meta["name"] == "test build"
    assert meta["stock"]["model"] == "HDS2202S_LS" and meta["stock"]["version"] == "V2.5.1", meta["stock"]
    assert meta["stock"]["size"] == len(stock) and meta["result"]["size"] == len(patched)
    text = fp.describe(fp.make(stock, patched, "test build"))
    for want in ("test build", "HDS2202S_LS", "V2.5.1", meta["stock"]["sha256"]):
        assert want in text, f"`info` does not show {want!r}:\n{text}"


def t_wrong_stock_file():
    stock, patched, moved, new = pair()
    patch = fp.make(stock, patched, "test build")
    other_version = fake_upp(R.randbytes(6000), version="V2.4.0")
    msg = raises("V2.4.0", fp.apply, other_version, patch)
    assert "V2.5.1" in msg, f"the message does not name the version the patch needs: {msg}"
    other_model = fake_upp(R.randbytes(6000), model="HDS272S_LS")
    raises("HDS272S_LS", fp.apply, other_model, patch)
    same_names = fake_upp(R.randbytes(6000))            # right model and version, other contents
    raises("not the file", fp.apply, same_names, patch)
    flipped = bytearray(stock)
    flipped[3000] ^= 1
    raises("not an OWON update file", fp.apply, bytes(flipped), patch)      # its own checksum is wrong now
    raises("not an OWON update file", fp.apply, b"hello", patch)
    raises("not an OWON update file", fp.apply, patched[:50], patch)
    raises("already", fp.apply, patched, patch)                             # the patched file given as the stock one


def t_damaged_patch():
    stock, patched, moved, new = pair()
    patch = fp.make(stock, patched, "test build")
    for at in (0, 5, 40, len(patch) // 2, len(patch) - 40, len(patch) - 1):
        bad = bytearray(patch)
        bad[at] ^= 0x10
        raises("patch", fp.apply, stock, bytes(bad))
    for n in (0, 5, 12, 100, len(patch) - 33, len(patch) - 1):
        raises("patch", fp.apply, stock, patch[:n])
    raises("not a patch file", fp.apply, stock, b"PK\x03\x04" + patch[4:])
    raises("patch", fp.apply, stock, patch + b"\0")


def t_made_up_steps():
    """A patch whose check sum is right but whose steps are wrong (a bug in a later maker, or bad intent) is
    refused with a message: no crash, no short or oversized file."""
    stock, patched, moved, new = pair()
    meta, ops = fp.read_patch(fp.make(stock, patched, "test build"))
    n = len(stock)
    for bad in ([("C", n - 10, 20)],                     # a copy that runs off the end of the stock file
                [("C", n + 5, 1)]):
        raises("outside", fp.apply, stock, rebuilt(meta, bad))
    for bad in (ops + [("D", b"x")],                     # one byte too many
                ops[:-1],                                # too short
                [("F", 0, 1 << 31)],                     # a fill of 2 GB
                [("C", 0, 0)]):                          # an empty step
        raises("patch", fp.apply, stock, rebuilt(meta, bad))
    wrong = json.loads(json.dumps(meta))
    wrong["result"]["sha256"] = "0" * 64
    raises("result", fp.apply, stock, rebuilt(wrong, ops))
    newer = json.loads(json.dumps(meta))
    newer["format"] = 2
    raises("newer", fp.apply, stock, rebuilt(newer, ops))
    for change in (lambda m: m["stock"].__setitem__("size", "big"),         # a size that is text
                   lambda m: m["result"].__setitem__("size", 1 << 40),      # a result of a terabyte
                   lambda m: m["result"].__setitem__("size", 0),
                   lambda m: m["stock"].pop("model"),
                   lambda m: m["result"].__setitem__("sha256", 5),
                   lambda m: m.__setitem__("stock", "HDS2202S")):
        odd = json.loads(json.dumps(meta))
        change(odd)
        raises("cannot be read", fp.apply, stock, rebuilt(odd, ops))
    raises("cannot be read", fp.apply, stock, rebuilt([1, 2], ops))          # the description is a list


def t_maker_checks_itself():
    """make() looks at what it made before it hands it out: data steps that hold pieces of the stock file
    (a maker gone wrong) are refused, they do not become a patch file."""
    stock, patched, moved, new = pair()
    real = fp.make_ops
    fp.make_ops = lambda src, dst: [("D", bytes(dst))]            # the whole result as "new bytes"
    try:
        raises("maker is wrong", fp.make, stock, patched, "x")
    finally:
        fp.make_ops = real


def t_make_refuses():
    stock, patched, moved, new = pair()
    raises("not an OWON update file", fp.make, b"junk" * 100, patched, "x")
    raises("not an OWON update file", fp.make, stock, b"junk" * 100, "x")
    raises("same file", fp.make, stock, stock, "x")


FORCED_CASES = (                       # (version on the scope, a part of the refusal; None: the file is made)
    ("V2.7.8", None), ("2.6.0", None), ("v2.5.2", None), ("V2.10", None),
    ("V2.5.1", "not needed"), ("V2.3.0", "not needed"), ("V2.5", "not needed"),
    ("V4.10.0", "first number"), ("V11.0.0", "first number"),
    ("", "about page"), ("newest", "about page"), ("V2.7.8zz", "about page"), ("2", "about page"),
)


def t_forced():
    """A forced file is the same file with `zz` after its version and the checksum set again: the bootloader then
    skips its version rule. It is only made for a scope on a newer version of the same first number."""
    stock, patched, moved, new = pair()
    for scope, refusal in FORCED_CASES:
        if refusal:
            raises(refusal, fp.forced, patched, scope)
            continue
        out = fp.forced(patched, scope)
        a, b = fp.decode(patched), fp.decode(out)
        assert fp.upp_names(b) == ("HDS2202S_LS", "V2.5.1zz"), f"{scope}: {fp.upp_names(b)}"
        assert len(a) == len(b) and a[0x14:] == b[0x14:], f"{scope}: more than the version and the checksum changed"
        assert a[4:10] == b[4:10] and b[10:0x14] == b"zz" + bytes(8), f"{scope}: the version field is {b[4:0x14]!r}"
    raises("already a forced", fp.forced, fp.forced(patched, "V2.7.8"), "V2.7.8")
    raises("not an OWON update file", fp.forced, patched[:-1], "V2.7.8")


def t_forced_command_line():
    stock, patched, moved, new = pair()
    with tempfile.TemporaryDirectory() as d:
        s, pf, o = (os.path.join(d, x) for x in ("Scope.upp", "x.hdspatch", "out.upp"))
        open(s, "wb").write(stock)
        open(pf, "wb").write(fp.make(stock, patched, "forced build"))
        code, text = run_cli("apply", s, pf, o, "--forced", "V2.7.8")
        assert code == 0 and open(o, "rb").read() == fp.forced(patched, "V2.7.8"), f"apply --forced: exit {code}\n{text}"
        assert "forced" in text.lower() and "V2.5.1zz" in text, f"the output does not say it is a forced file:\n{text}"
        o2 = os.path.join(d, "o2.upp")
        code, text = run_cli("apply", s, pf, o2, "--forced", "V11.0.0")
        assert code != 0 and not os.path.exists(o2) and "first number" in text, f"another line: exit {code}\n{text}"
        code, text = run_cli("apply", s, pf, o2, "--forced")
        assert code != 0 and not os.path.exists(o2), f"--forced without a version: exit {code}\n{text}"


def t_page_forced():
    """The page's code makes the same forced file as fwpatch.py and refuses the same cases in the same words."""
    if not NODE:
        return "skipped: no Node on this computer to run the page's code"
    stock, patched, moved, new = pair()
    with tempfile.TemporaryDirectory() as d:
        s, pf = os.path.join(d, "Scope.upp"), os.path.join(d, "x.hdspatch")
        open(s, "wb").write(stock)
        open(pf, "wb").write(fp.make(stock, patched, "forced build"))
        for n, (scope, refusal) in enumerate(FORCED_CASES):
            o = os.path.join(d, f"out{n}.upp")
            r = subprocess.run([NODE, RUNNER, PAGE, s, pf, o, "--forced", scope], capture_output=True, text=True)
            text = r.stdout + r.stderr
            if refusal:
                try:
                    fp.forced(patched, scope)
                except fp.PatchError as e:
                    said = str(e)
                assert r.returncode == 1 and not os.path.exists(o), f"{scope!r}: the page made a file (exit {r.returncode})\n{text}"
                assert said in text, f"{scope!r}: the page says something else than fwpatch.py:\n{text}\n{said}"
            else:
                assert r.returncode == 0 and open(o, "rb").read() == fp.forced(patched, scope), f"{scope!r}: exit {r.returncode}\n{text}"
                assert "V2.5.1zz" in text, f"{scope!r}: the page does not say it is a forced file:\n{text}"



def run_cli(*args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            code = fp.main(list(args))
        except SystemExit as e:
            code = e.code
    return (0 if code is None else code), out.getvalue()


def t_command_line():
    stock, patched, moved, new = pair()
    with tempfile.TemporaryDirectory() as d:
        s, p, pf, o = (os.path.join(d, x) for x in ("Scope.upp", "new.upp", "x.hdspatch", os.path.join("out", "Scope.upp")))
        open(s, "wb").write(stock)
        open(p, "wb").write(patched)
        code, text = run_cli("make", s, p, pf, "--name", "cli build")
        assert code == 0 and os.path.exists(pf), f"make: exit {code}\n{text}"
        code, text = run_cli("info", pf)
        assert code == 0 and "cli build" in text, f"info: exit {code}\n{text}"
        code, text = run_cli("apply", s, pf, o)
        assert code == 0 and open(o, "rb").read() == patched, f"apply: exit {code}\n{text}"
        assert open(s, "rb").read() == stock, "apply changed the stock file"
        code, text = run_cli("apply", s, pf, s)                       # the result would go over the stock file
        assert code != 0 and open(s, "rb").read() == stock, f"apply wrote over the stock file (exit {code})\n{text}"
        code, text = run_cli("apply", p, pf, os.path.join(d, "o2.upp"))
        assert code != 0 and not os.path.exists(os.path.join(d, "o2.upp")), f"apply on the wrong file: exit {code}\n{text}"
        assert "Traceback" not in text, f"a wrong file gives a traceback, not a message:\n{text}"
        code, text = run_cli("apply", os.path.join(d, "nothing.upp"), pf, os.path.join(d, "o3.upp"))
        assert code != 0 and "Traceback" not in text, f"a missing file: exit {code}\n{text}"
        code, text = run_cli()
        assert code != 0 and "apply" in text, f"no arguments: exit {code}\n{text}"


def t_real_files():
    stock_path = os.path.join(ROOT, "Scope.upp")
    ours_path = os.path.join(ROOT, "fw", "build", "usb", "Scope.upp")
    if not (os.path.exists(stock_path) and os.path.exists(ours_path)):
        return "skipped: OWON's Scope.upp or fw/build/usb/Scope.upp is not here"
    stock, ours = open(stock_path, "rb").read(), open(ours_path, "rb").read()
    patch = fp.make(stock, ours, "real")
    assert fp.apply(stock, patch) == ours, "the real pair: stock + patch is not our package, byte for byte"
    meta, ops = fp.read_patch(patch)
    plain = fp.decode(stock)
    grams = {plain[i:i + fp.K] for i in range(len(plain) - fp.K + 1)}
    shared = sum(1 for op in ops if op[0] == "D" for i in range(len(op[1]) - fp.K + 1) if op[1][i:i + fp.K] in grams)
    assert shared == 0, f"{shared} runs of {fp.K} bytes of OWON's file are in the patch's data"
    b = meta["bytes"]
    assert b["stock"] > 250_000, f"only {b['stock']} bytes come from the stock file"
    assert len(patch) < len(ours) // 2, f"the patch is {len(patch)} bytes for a {len(ours)} byte package"
    return f"real pair: patch {len(patch):,} bytes; {b['new']:,} new, {b['stock']:,} from the stock file, {b['fill']:,} fill; {len(ops):,} steps"


# ---------------------------------------------------------------- the page (tools/patcher.html): the same in a browser

PAGE = os.path.join(TOOLS, "patcher.html")
RUNNER = os.path.join(TOOLS, "patcher_node.js")
NODE = shutil.which("node")


def page_run(page, stock_path, patch_path, out_path, choice=None):
    """(exit code, text) of the page's own code run by Node on files: tools/patcher_node.js"""
    r = subprocess.run([NODE, RUNNER, page, stock_path, patch_path, out_path] + ([choice] if choice else []),
                       capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def t_page():
    """The page's code gives the same file as fwpatch.py, and refuses what fwpatch.py refuses, in the same words."""
    if not NODE:
        return "skipped: no Node on this computer to run the page's code"
    stock, patched, moved, new = pair()
    patch = fp.make(stock, patched, "page build")
    meta, ops = fp.read_patch(patch)
    with tempfile.TemporaryDirectory() as d:
        def put(name, data):
            path = os.path.join(d, name)
            open(path, "wb").write(data)
            return path
        s, pf, o = put("Scope.upp", stock), put("x.hdspatch", patch), os.path.join(d, "out.upp")
        code, text = page_run(PAGE, s, pf, o)
        assert code == 0 and open(o, "rb").read() == patched, f"the page's result is not the patched file (exit {code})\n{text}"
        for want in ("page build", "HDS2202S_LS", "V2.5.1", meta["stock"]["sha256"], meta["result"]["sha256"]):
            assert want in text, f"the page does not show {want!r}:\n{text}"
        flipped = bytearray(patch)
        flipped[len(patch) // 2] ^= 0x10
        wrong_sum = json.loads(json.dumps(meta))
        wrong_sum["result"]["sha256"] = "0" * 64
        newer = json.loads(json.dumps(meta))
        newer["format"] = 2
        text_size = json.loads(json.dumps(meta))
        text_size["stock"]["size"] = "big"
        huge = json.loads(json.dumps(meta))
        huge["result"]["size"] = 1 << 40
        for what, stock_file, patch_file, says in (
                ("another version", fake_upp(R.randbytes(6000), version="V2.4.0"), patch, "V2.4.0"),
                ("another model", fake_upp(R.randbytes(6000), model="HDS272S_LS"), patch, "HDS272S_LS"),
                ("same names, other contents", fake_upp(R.randbytes(6000)), patch, "not the file"),
                ("not an update file", b"hello" * 100, patch, "not an OWON update file"),
                ("the patched file as the stock one", patched, patch, "already"),
                ("a damaged patch", stock, bytes(flipped), "damaged"),
                ("a cut patch", stock, patch[:len(patch) - 7], "damaged"),
                ("not a patch", stock, b"PK\x03\x04" + patch[4:], "not a patch file"),
                ("a copy from outside", stock, rebuilt(meta, [("C", len(stock) - 10, 20)]), "outside"),
                ("too many bytes", stock, rebuilt(meta, ops + [("D", b"x")]), "more than"),
                ("too few bytes", stock, rebuilt(meta, ops[:-1]), "less than"),
                ("a fill of 2 GB", stock, rebuilt(meta, [("F", 0, 1 << 31)]), "longer than"),
                ("a wrong result", stock, rebuilt(wrong_sum, ops), "result"),
                ("a newer kind", stock, rebuilt(newer, ops), "newer"),
                ("a size that is text", stock, rebuilt(text_size, ops), "cannot be read"),
                ("a result of a terabyte", stock, rebuilt(huge, ops), "cannot be read"),
                ("a description that is a list", stock, rebuilt([1, 2], ops), "cannot be read")):
            o2 = os.path.join(d, "o2.upp")
            code, text = page_run(PAGE, put("s2.upp", stock_file), put("p2.hdspatch", patch_file), o2)
            assert code == 1 and not os.path.exists(o2), f"{what}: exit {code}, a file written: {os.path.exists(o2)}\n{text}"
            assert says.lower() in text.lower() and text.startswith("Not done."), f"{what}: the page does not say {says!r}:\n{text}"
            try:
                fp.apply(stock_file, patch_file)
                raise AssertionError(f"{what}: fwpatch.py accepts it")
            except fp.PatchError as e:
                assert text.strip() == f"Not done. {e}", f"{what}: the page and fwpatch.py say different things:\n{text}\n{e}"


def t_page_with_the_patch_inside():
    """`fwpatch.py page` makes one file to hand out: the page with the patch in it. The user picks OWON's file only."""
    if not NODE:
        return "skipped: no Node on this computer to run the page's code"
    stock, patched, moved, new = pair()
    patch = fp.make(stock, patched, "inside build")
    with tempfile.TemporaryDirectory() as d:
        s, pf, pg, o = (os.path.join(d, x) for x in ("Scope.upp", "x.hdspatch", "page.html", "out.upp"))
        open(s, "wb").write(stock)
        open(pf, "wb").write(patch)
        code, text = run_cli("page", pf, pg)
        assert code == 0 and os.path.exists(pg), f"page: exit {code}\n{text}"
        html = open(pg, encoding="utf-8").read()
        for form in (moved, fp.encode(moved)):
            assert form not in html.encode(), "a block of the stock file is in the page"
        code, text = page_run(pg, s, "-", o)
        assert code == 0 and open(o, "rb").read() == patched, f"the page with the patch inside: exit {code}\n{text}"
        code, text = page_run(PAGE, s, "-", os.path.join(d, "o2.upp"))          # the plain page has none
        assert code == 1 and "no patch" in text.lower(), f"the plain page without a patch file: exit {code}\n{text}"
        code, text = run_cli("page", s, os.path.join(d, "p2.html"))             # not a patch file
        assert code == 1 and not os.path.exists(os.path.join(d, "p2.html")), f"page from a file that is no patch: exit {code}\n{text}"


def t_page_several_models():
    """One page for every model: it picks the patch made from the OWON file the user chooses, and says in words which
    files it can patch when the file is none of them."""
    if not NODE:
        return "skipped: no Node on this computer to run the page's code"
    stock_a, patched_a, _, _ = pair()
    body_b = R.randbytes(6000)
    stock_b = fake_upp(body_b, version="V4.7.1", model="HDS2102S_LS")
    patched_b = fake_upp(body_b[:3000] + R.randbytes(200) + body_b[3200:], version="V4.7.1", model="HDS2102S_LS")
    pa, pb = fp.make(stock_a, patched_a, "model a"), fp.make(stock_b, patched_b, "model b")
    with tempfile.TemporaryDirectory() as d:
        def put(name, data):
            path = os.path.join(d, name)
            open(path, "wb").write(data)
            return path
        pg = os.path.join(d, "page.html")
        code, text = run_cli("page", put("a.hdspatch", pa), put("b.hdspatch", pb), pg)
        assert code == 0 and "2 patches inside" in text, f"page with two patches: exit {code}\n{text}"
        for stock, patched, model in ((stock_a, patched_a, "HDS2202S_LS"), (stock_b, patched_b, "HDS2102S_LS")):
            o = os.path.join(d, model + ".upp")
            code, text = page_run(pg, put(model + "_stock.upp", stock), "-", o)
            assert code == 0 and open(o, "rb").read() == patched, f"{model}: exit {code}\n{text}"
        for what, f, says in (("an OWON file of another version", fake_upp(R.randbytes(6000), version="V2.0.4", model="HDS2102S_LS"),
                               "OWON's file for HDS2102S_LS V2.0.4, but this page has no patch for it"),
                              ("a patched file", patched_b, "already a patched one"),
                              ("not an update file", b"hello" * 100, "not an OWON update file")):
            o = os.path.join(d, "x.upp")
            code, text = page_run(pg, put("s.upp", f), "-", o)
            assert code == 1 and not os.path.exists(o) and says in text, f"{what}: exit {code}\n{text}"
            assert "HDS2202S_LS V2.5.1" in text and "HDS2102S_LS V4.7.1" in text, f"{what}: the page does not list what it patches\n{text}"
        code, text = run_cli("page", put("a2.hdspatch", pa), put("a3.hdspatch", pa), os.path.join(d, "dup.html"))
        assert code == 1 and "same OWON file" in text, f"two patches of one OWON file: exit {code}\n{text}"


def t_page_choice():
    """Two patches made from one OWON file (the HDS272 V8 file makes the HDS272 and the HDS272S packages): the page
    does not guess, it lists them and makes the one chosen. Two patches that make the same file are still refused."""
    if not NODE:
        return "skipped: no Node on this computer to run the page's code"
    stock, patched_1, _, _ = pair()
    plain = bytearray(fp.decode(patched_1))
    plain[0xA0:0xC8] = b"HDS272S_1".ljust(0x28, b"\0")
    struct.pack_into("<I", plain, 0, zlib.crc32(bytes(plain[4:])))
    patched_2 = fp.encode(bytes(plain))
    p1 = fp.make(stock, patched_1, "OpenHDS for the HDS272")
    p2 = fp.make(stock, patched_2, "OpenHDS for the HDS272S, only for a scope that shows V8.x")
    body_b = R.randbytes(6000)
    stock_b = fake_upp(body_b, version="V4.7.1", model="HDS2102S_LS")
    pb = fp.make(stock_b, fake_upp(body_b[:100] + b"x" * 50 + body_b[150:], version="V4.7.1", model="HDS2102S_LS"), "model b")
    with tempfile.TemporaryDirectory() as d:
        def put(name, data):
            path = os.path.join(d, name)
            open(path, "wb").write(data)
            return path
        pg = os.path.join(d, "page.html")
        code, text = run_cli("page", put("1.hdspatch", p1), put("2.hdspatch", p2), put("b.hdspatch", pb), pg)
        assert code == 0 and "3 patches inside" in text, f"a page with two patches of one OWON file: exit {code}\n{text}"
        s = put("Scope.upp", stock)
        o = os.path.join(d, "o.upp")
        code, text = page_run(pg, s, "-", o)
        assert code == 1 and not os.path.exists(o), f"no choice made, yet: exit {code}\n{text}"
        for want in ("more than one", "OpenHDS for the HDS272", "OpenHDS for the HDS272S, only for a scope that shows V8.x"):
            assert want in text, f"without a choice the page does not say {want!r}:\n{text}"
        for choice, result in (("OpenHDS for the HDS272", patched_1), ("HDS272S", patched_2)):
            code, text = page_run(pg, s, "-", o, choice)
            assert code == 0 and open(o, "rb").read() == result, f"choice {choice!r}: exit {code}\n{text}"
            os.remove(o)
        code, text = page_run(pg, s, "-", o, "HDS2102")
        assert code == 1 and not os.path.exists(o) and "none of" in text, f"a choice that fits none: exit {code}\n{text}"
        code, text = page_run(pg, put("b.upp", stock_b), "-", o)
        assert code == 0, f"a file with one patch needs no choice: exit {code}\n{text}"
        code, text = run_cli("page", put("1b.hdspatch", p1), put("1c.hdspatch", p1), os.path.join(d, "dup.html"))
        assert code == 1 and "same file from the same OWON file" in text, f"two patches that make the same file: exit {code}\n{text}"


def t_page_real_files():
    stock_path = os.path.join(ROOT, "Scope.upp")
    ours_path = os.path.join(ROOT, "fw", "build", "usb", "Scope.upp")
    if not (NODE and os.path.exists(stock_path) and os.path.exists(ours_path)):
        return "skipped: no Node, or OWON's Scope.upp or fw/build/usb/Scope.upp is not here"
    ours = open(ours_path, "rb").read()
    with tempfile.TemporaryDirectory() as d:
        pf, pg, o = (os.path.join(d, x) for x in ("x.hdspatch", "page.html", "out.upp"))
        open(pf, "wb").write(fp.make(open(stock_path, "rb").read(), ours, "real"))
        assert run_cli("page", pf, pg)[0] == 0
        code, text = page_run(pg, stock_path, "-", o)
        assert code == 0 and open(o, "rb").read() == ours, f"the real pair through the page: exit {code}\n{text}"
    return "real pair through the page's code: our package, byte for byte"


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
