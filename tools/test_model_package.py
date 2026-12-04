#!/usr/bin/env python3
"""Self-test of tools/model_package.py.

    python -B tools/test_model_package.py        prints `all passed`, or the failures (exit 1)

Made-up packages only, then the real files when they are here (OWON's files are never part of the repository).
Standard library only, no USB."""
import hashlib
import os
import random
import struct
import sys
import traceback
import zlib

TOOLS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)
import model_package as mp  # noqa: E402

R = random.Random(24)
HEAD = 0xC8


def upp(sections, version="V2.5.1", model="HDS2202S_LS"):
    """an update file as on disk; sections: {slot: (type, bytes)} laid out behind the header in slot order"""
    h = bytearray(HEAD)
    h[0x04:0x04 + len(version)] = version.encode()
    h[0x14:0x14 + 11] = b"UpgradePack"
    h[0xA0:0xA0 + len(model)] = model.encode()
    body = b""
    for n, (typ, data) in sorted(sections.items()):
        struct.pack_into("<IIII", h, 0x20 + 16 * n, typ, HEAD + len(body) if typ else 0, len(data) if typ else 0,
                         zlib.crc32(data) if typ else 0)
        body += data if typ else b""
    plain = bytearray(h + body)
    struct.pack_into("<I", plain, 0, zlib.crc32(plain[4:]))
    return mp.encode(bytes(plain))


STOCK = R.randbytes(5000)
SHA = hashlib.sha256(STOCK).hexdigest()
FPGA = R.randbytes(3000)
PATCHED = bytearray(STOCK)
PATCHED[100:140] = R.randbytes(40)
OURS = upp({0: (0, b""), 4: (1, bytes(PATCHED) + bytes([mp.TAIL_FILL]) * 300)})
MODEL = upp({0: (1, FPGA), 4: (1, STOCK)}, version="V4.7.1", model="HDS2102S_LS")


def raises(text, fn, *a, **k):
    try:
        fn(*a, **k)
    except mp.PackageError as e:
        assert text.lower() in str(e).lower(), f"the message does not say {text!r}: {e}"
        return
    raise AssertionError(f"no PackageError (wanted {text!r})")


def t_header_and_program():
    out = mp.decode(mp.make(OURS, MODEL, stock_sha256=SHA))
    assert mp.text(out[0xA0:HEAD]) == "HDS2102S_LS" and mp.text(out[4:0x14]) == "V4.7.1", (mp.text(out[0xA0:HEAD]), mp.text(out[4:0x14]))
    mp.check(out, "out")
    s = mp.sections(out)
    assert s[0][0] == 0, "the FPGA slot is in use"
    typ, off, size, crc = s[4]
    assert out[off:off + size] == bytes(PATCHED), "the program is not ours, cut to OWON's length"
    assert size == len(STOCK), f"program {size} bytes, OWON's {len(STOCK)}"


def t_full_slot():
    out = mp.decode(mp.make(OURS, MODEL, full_slot=True, stock_sha256=SHA))
    typ, off, size, crc = mp.sections(out)[4]
    assert size == len(PATCHED) + 300 and out[off + len(PATCHED):off + size] == bytes([mp.TAIL_FILL]) * 300


def t_code_behind_owon_length():
    ours = upp({0: (0, b""), 4: (1, bytes(PATCHED) + bytes([mp.TAIL_FILL]) * 100 + b"\x00\xbf" + bytes([mp.TAIL_FILL]) * 198)})
    raises("full-slot", mp.make, ours, MODEL, stock_sha256=SHA)
    out = mp.decode(mp.make(ours, MODEL, full_slot=True, stock_sha256=SHA))
    assert mp.sections(out)[4][2] == len(PATCHED) + 300


def t_refusals():
    raises("stock program", mp.make, OURS, upp({0: (1, FPGA), 4: (1, R.randbytes(5000))}, model="HDS2102S_LS"), stock_sha256=SHA)
    raises("app-only", mp.make, upp({0: (1, FPGA), 4: (1, bytes(PATCHED))}), MODEL, stock_sha256=SHA)
    bad = bytearray(MODEL)
    bad[HEAD + 10] ^= 1
    raises("checksum", mp.make, OURS, bytes(bad), stock_sha256=SHA)
    raises("not an OWON update file", mp.make, b"junk" * 50, MODEL, stock_sha256=SHA)
    raises("stock program", mp.make, OURS, MODEL)                 # the real stock program's SHA-256: not this one


def t_model_name_given():
    """a package for a model OWON has no file for (HDS272S V8): our program, OWON's version, the name given"""
    out = mp.decode(mp.make(OURS, MODEL, stock_sha256=SHA, model_name="HDS2102X_LS"))
    assert mp.text(out[0xA0:HEAD]) == "HDS2102X_LS" and mp.text(out[4:0x14]) == "V4.7.1", (mp.text(out[0xA0:HEAD]), mp.text(out[4:0x14]))
    assert out[0xA0 + len("HDS2102X_LS"):HEAD] == bytes(HEAD - 0xA0 - len("HDS2102X_LS")), "the rest of the name field is not zero"
    mp.check(out, "out")
    plain = mp.decode(mp.make(OURS, MODEL, stock_sha256=SHA))
    assert out[HEAD:] == plain[HEAD:], "the program differs from the one made under OWON's name"


def t_rename():
    """OWON's own file under another model name: only the name and the file checksum change"""
    model = mp.decode(MODEL)
    out = mp.decode(mp.rename(MODEL, "HDS2102SX_LS"))
    mp.check(out, "out")
    assert mp.text(out[0xA0:HEAD]) == "HDS2102SX_LS"
    assert len(out) == len(model)
    changed = [i for i in range(len(out)) if out[i] != model[i]]
    assert all(i < 4 or 0xA0 <= i < HEAD for i in changed), f"bytes outside the checksum and the name changed: {changed[:10]}"


def t_model_name_refusals():
    for bad in ("", "H" * 40, "HDS272S 1", "HDS272S_é1", "HDS\x00272"):
        raises("model name", mp.rename, MODEL, bad)
        raises("model name", mp.make, OURS, MODEL, stock_sha256=SHA, model_name=bad)
    mp.rename(MODEL, "H" * 39)                                   # 39 characters and the closing zero fit


def t_real_files():
    ours = os.path.join(ROOT, "fw", "build", "usb", "Scope.upp")
    models = os.path.join(ROOT, "owon_firmwares")
    if not (os.path.isfile(ours) and os.path.isdir(models)):
        return "skipped: no build or no OWON files here"
    n = 0
    for d in sorted(os.listdir(models)):
        p = os.path.join(models, d, "Scope.upp")
        if not os.path.isfile(p):
            continue
        try:
            out = mp.decode(mp.make(open(ours, "rb").read(), open(p, "rb").read()))
        except mp.PackageError as e:
            assert "stock program" in str(e), f"{d}: {e}"
            continue
        model = mp.decode(open(p, "rb").read())
        assert out[0xA0:HEAD] == model[0xA0:HEAD] and out[4:0x14] == model[4:0x14], d
        assert mp.sections(out)[4][2] == mp.sections(model)[4][2], f"{d}: not cut to OWON's length"
        n += 1
    return f"real files: {n} models made"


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
