#!/usr/bin/env python3
"""Patch files for the OWON HDS2202S update file (Scope.upp).

A patch file turns OWON's own update file into the patched one of this project. It holds the bytes this
project adds and a list of "take these bytes from your own file" steps, and no piece of OWON's file: you
need OWON's file to use it.

    python fwpatch.py apply Scope.upp PATCH [OUT]     OWON's file + patch -> the patched update file
                                                      (OUT: patched/Scope.upp if not given)
    python fwpatch.py apply Scope.upp PATCH [OUT] --forced VERSION
                                                      the same as a forced file, for a scope that shows a NEWER
                                                      version of the same first number (VERSION: what its About
                                                      page shows, e.g. V4.10.0). See `forced` below.
    python fwpatch.py info  PATCH                     what a patch file is for
    python fwpatch.py make  Scope.upp PATCHED.upp PATCH [--name TEXT]      (for whoever builds a release)
    python fwpatch.py page  PATCH... OUT.html         the patcher page (patcher.html) with these patches inside:
                                                      one file to hand out, for a browser, no Python needed. With
                                                      one patch per model, the page picks the one made from the
                                                      OWON file the user chooses.

`apply` checks OWON's file (size and SHA-256: it must be exactly the file the patch was made from), the
patch file (its own SHA-256) and the result (SHA-256 again) and writes nothing unless all three are right.
It never writes over the file it reads. Standard library only.

The patch file
    "HDSPATCH" 01 0A | u32 length, description (JSON) | steps | 00 | SHA-256 of everything before it
  steps, each making the next bytes of the result:
    01 u32 offset, u32 count     copy from OWON's file
    02 u32 count, bytes          new bytes
    03 u8 value, u32 count       the same byte `count` times
  All numbers little-endian. Offsets and bytes are those of the decoded file: an update file on disk has
  every byte shifted by a repeating 8-byte key (KEY), which `apply` takes off and puts back on.

`make` puts into a "new bytes" step only what is nowhere in OWON's file: no run of K bytes of a data step
occurs in it. It checks that on what it made, then applies the patch and compares the result.
"""
import base64
import hashlib
import json
import os
import struct
import sys
import zlib

KEY = bytes.fromhex("949490a191899192")
MAGIC = b"HDSPATCH\x01\n"
FORMAT = 1
K = 4                    # no K bytes in a row of a data step are anywhere in the stock file
FILL_MIN = 16
SIZE_MAX = 1 << 24       # no update file is larger (the stock one is 1.2 MB)
PAGE_MARK = "/*PATCH*/null"
HEAD = 0xC8              # an update file's header: CRC32 of the rest, version at 4, model at 0xA0
OP_END, OP_COPY, OP_DATA, OP_FILL = 0, 1, 2, 3

_DEC = [bytes((b - k) & 0xFF for b in range(256)) for k in KEY]
_ENC = [bytes((b + k) & 0xFF for b in range(256)) for k in KEY]


class PatchError(Exception):
    """what is wrong, in words for the person at the keyboard"""


def _shift(data, tables):
    out = bytearray(data)
    for phase in range(8):
        out[phase::8] = bytes(out[phase::8]).translate(tables[phase])
    return bytes(out)


def decode(data):
    return _shift(data, _DEC)


def encode(data):
    return _shift(data, _ENC)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def _text(buf):
    return buf.split(b"\0", 1)[0].decode("ascii", "replace")


def upp_names(plain):
    """(model, version) of a decoded update file, or None if it is not one (too short, or its CRC is wrong)"""
    if len(plain) < HEAD or zlib.crc32(plain[4:]) != struct.unpack_from("<I", plain, 0)[0]:
        return None
    return _text(plain[0xA0:HEAD]), _text(plain[0x04:0x14])


# ---------------------------------------------------------------- making the steps

def _common(a, i, b, j):
    """how many bytes a[i:] and b[j:] have in common at their start"""
    n = min(len(a) - i, len(b) - j)
    k = 0
    while k < n:
        step = min(1024, n - k)
        if a[i + k:i + k + step] == b[j + k:j + k + step]:
            k += step
            continue
        while a[i + k] == b[j + k]:
            k += 1
        return k
    return k


def _run(buf, p):
    v, q, n = buf[p], p + 1, len(buf)
    while q < n and buf[q] == v:
        q += 1
    return q - p


def make_ops(src, dst):
    """The steps that make `dst` out of `src` (both decoded). At every place: the longest of "the stock file goes
    on here as it did in the longest copy so far" and "these K bytes are in the stock file, first at ..." is a
    copy; a run of one byte value is a fill; whatever is left is new."""
    first = {}
    for i in range(len(src) - K, -1, -1):
        first[src[i:i + K]] = i
    ops, new = [], bytearray()
    main, main_len = None, 0                       # where the longest copy so far came from, as source - result
    p, n = 0, len(dst)

    def flush():
        if new:
            ops.append(("D", bytes(new)))
            new.clear()

    while p < n:
        at, m = None, 0
        if main is not None and 0 <= p + main < len(src):
            m = _common(src, p + main, dst, p)
            at = p + main
        run = _run(dst, p)
        if run >= FILL_MIN and run > m:
            flush()
            ops.append(("F", dst[p], run))
            p += run
            continue
        g = first.get(dst[p:p + K]) if p + K <= n else None
        if g is not None:
            m2 = _common(src, g, dst, p)
            if m2 > m:
                at, m = g, m2
        if m >= K:
            flush()
            ops.append(("C", at, m))
            if m > main_len:
                main, main_len = at - p, m
            p += m
        else:
            new.append(dst[p])
            p += 1
    flush()
    return ops


def count(ops):
    c = {"new": 0, "stock": 0, "fill": 0}
    for op in ops:
        c["new" if op[0] == "D" else "stock" if op[0] == "C" else "fill"] += len(op[1]) if op[0] == "D" else op[2]
    return c


def shared_runs(src, ops):
    """how many runs of K bytes inside the data steps are somewhere in `src` (make() wants 0)"""
    grams = {src[i:i + K] for i in range(len(src) - K + 1)}
    return sum(1 for op in ops if op[0] == "D" for i in range(len(op[1]) - K + 1) if op[1][i:i + K] in grams)


def run_ops(src, ops, size):
    out = bytearray()
    for op in ops:
        if op[0] == "C":
            _, at, m = op
            if at < 0 or m <= 0 or at + m > len(src):
                raise PatchError("The patch file is not right: a step copies from outside OWON's file.")
            out += src[at:at + m]
        elif op[0] == "D":
            if not op[1]:
                raise PatchError("The patch file is not right: an empty step.")
            out += op[1]
        else:
            _, v, m = op
            if m <= 0 or m > size - len(out):
                raise PatchError("The patch file is not right: a fill is longer than the result.")
            out += bytes([v]) * m
        if len(out) > size:
            raise PatchError("The patch file is not right: its steps make more than the result's size.")
    if len(out) != size:
        raise PatchError("The patch file is not right: its steps make less than the result's size.")
    return bytes(out)


# ---------------------------------------------------------------- the file

def write_patch(meta, ops):
    head = json.dumps(meta, sort_keys=True, separators=(",", ":")).encode()
    out = bytearray(MAGIC + struct.pack("<I", len(head)) + head)
    for op in ops:
        if op[0] == "C":
            out += struct.pack("<BII", OP_COPY, op[1] & 0xFFFFFFFF, op[2] & 0xFFFFFFFF)
        elif op[0] == "D":
            out += struct.pack("<BI", OP_DATA, len(op[1])) + op[1]
        else:
            out += struct.pack("<BBI", OP_FILL, op[1], op[2] & 0xFFFFFFFF)
    out.append(OP_END)
    return bytes(out) + hashlib.sha256(out).digest()


def read_patch(blob):
    """(description, steps) of a patch file; PatchError if it is not one, is damaged, or is of a newer kind"""
    if blob[:8] != MAGIC[:8]:
        raise PatchError("This is not a patch file of this tool.")
    if len(blob) < len(MAGIC) + 4 + 1 + 32 or blob[-32:] != hashlib.sha256(blob[:-32]).digest():
        raise PatchError("The patch file is damaged (cut short or changed): get it again.")
    body = blob[:-32]
    try:
        (n,) = struct.unpack_from("<I", body, len(MAGIC))
        p = len(MAGIC) + 4
        meta = json.loads(body[p:p + n].decode())
        p += n
        if not isinstance(meta, dict):
            raise TypeError
        if blob[8:10] != MAGIC[8:] or meta.get("format") != FORMAT:
            raise PatchError("The patch file is of a newer kind than this tool knows: get the newer tool.")
        ops = []
        while True:
            op = body[p]
            p += 1
            if op == OP_END:
                break
            if op == OP_COPY:
                ops.append(("C",) + struct.unpack_from("<II", body, p))
                p += 8
            elif op == OP_DATA:
                (m,) = struct.unpack_from("<I", body, p)
                p += 4
                if p + m > len(body):
                    raise IndexError
                ops.append(("D", body[p:p + m]))
                p += m
            elif op == OP_FILL:
                ops.append(("F",) + struct.unpack_from("<BI", body, p))
                p += 5
            else:
                raise PatchError("The patch file is not right: a step of an unknown kind.")
        if p != len(body):
            raise PatchError("The patch file is not right: something follows its last step.")
        for part, keys in (("stock", ("model", "version", "size", "sha256")), ("result", ("size", "sha256"))):
            for key in keys:
                v = meta[part][key]
                if not (type(v) is int and 0 < v <= SIZE_MAX if key == "size" else isinstance(v, str)):
                    raise TypeError
        return meta, ops
    except (IndexError, KeyError, TypeError, ValueError, struct.error):
        raise PatchError("The patch file is not right: it cannot be read.") from None


def make(stock_file, patched_file, name):
    """The patch file (bytes) that makes `patched_file` out of `stock_file`, both as they are on disk."""
    src, dst = decode(stock_file), decode(patched_file)
    names = upp_names(src)
    if names is None:
        raise PatchError("The stock file is not an OWON update file (its check sum is wrong).")
    if upp_names(dst) is None:
        raise PatchError("The patched file is not an OWON update file (its check sum is wrong).")
    if stock_file == patched_file:
        raise PatchError("The stock file and the patched file are the same file.")
    ops = make_ops(src, dst)
    left = shared_runs(src, ops)
    if left:
        raise PatchError(f"{left} runs of {K} bytes of the stock file are in the patch's data: the maker is wrong.")
    meta = {"format": FORMAT, "name": name,
            "stock": {"model": names[0], "version": names[1], "size": len(stock_file), "sha256": sha(stock_file)},
            "result": {"size": len(patched_file), "sha256": sha(patched_file)},
            "bytes": count(ops)}
    patch = write_patch(meta, ops)
    if apply(stock_file, patch) != patched_file:
        raise PatchError("The patch does not give the patched file back: the maker is wrong.")
    return patch


def apply(stock_file, patch):
    """The patched update file (bytes, as it goes on disk) from OWON's file and a patch file."""
    meta, ops = read_patch(patch)
    want = meta["stock"]
    need = f"{want['model']} {want['version']} ({want['size']:,} bytes, SHA-256 {want['sha256']})"
    if sha(stock_file) != want["sha256"] or len(stock_file) != want["size"]:
        if sha(stock_file) == meta["result"]["sha256"]:
            raise PatchError("This file is already the patched one. Give OWON's own update file: " + need + ".")
        names = upp_names(decode(stock_file))
        if names is None:
            raise PatchError("This is not an OWON update file (or it is damaged). The patch needs OWON's Scope.upp for "
                             + need + ".")
        if names != (want["model"], want["version"]):
            raise PatchError(f"This update file is for {names[0]} {names[1]}. The patch needs OWON's file for {need}.")
        raise PatchError(f"This is an update file for {names[0]} {names[1]}, but not the file the patch was made from "
                         f"({len(stock_file):,} bytes, SHA-256 {sha(stock_file)}). The patch needs {need}.")
    out = encode(run_ops(decode(stock_file), ops, meta["result"]["size"]))
    if sha(out) != meta["result"]["sha256"]:
        raise PatchError("The result is not the file the patch describes (its SHA-256 differs). Nothing was written.")
    return out


def describe(patch):
    meta, ops = read_patch(patch)
    s, r, b = meta["stock"], meta["result"], count(ops)
    name = meta.get("name")
    return "\n".join((
        f"patch:    {name if isinstance(name, str) else ''}",
        f"needs:    OWON's update file for {s['model']} {s['version']}, {s['size']:,} bytes",
        f"          SHA-256 {s['sha256']}",
        f"makes:    an update file of {r['size']:,} bytes",
        f"          SHA-256 {r['sha256']}",
        f"contains: {b['new']:,} new bytes in {sum(1 for op in ops if op[0] == 'D'):,} pieces; "
        f"{b['stock']:,} bytes of the result are copied from your own file, {b['fill']:,} are blank fill",
    ))


def page(patches):
    """The patcher page (patcher.html beside this file) with these patch files inside it (one, or one per model), as
    text. Several patches may be made from one OWON file (the page then asks which to make, by their names); two that
    make the same file from the same OWON file are refused."""
    if isinstance(patches, (bytes, bytearray)):
        patches = [patches]
    if not patches:
        raise PatchError("No patch to put into the page.")
    seen = {}
    for p in patches:
        meta, _ = read_patch(p)
        key = (meta["stock"]["sha256"], meta["result"]["sha256"])
        if key in seen:
            raise PatchError(f"Two patches make the same file from the same OWON file ({meta['stock']['model']} "
                             f"{meta['stock']['version']}).")
        seen[key] = True
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "patcher.html"), encoding="utf-8") as f:
        html = f.read()
    if html.count(PAGE_MARK) != 1:
        raise PatchError("patcher.html is not the page this tool knows: it has no place for a patch.")
    return html.replace(PAGE_MARK, "/*PATCH*/" + json.dumps([base64.b64encode(bytes(p)).decode() for p in patches]))


# ---------------------------------------------------------------- a forced file

def _version(text):
    """(a, b, c) of "V4.10.0" (the V and the third number may be missing), or None"""
    t = text.strip()
    if t[:1] in ("V", "v"):
        t = t[1:]
    parts = t.split(".")
    if len(parts) not in (2, 3) or not all(p.isdigit() and len(p) <= 3 for p in parts):
        return None
    return tuple(int(p) for p in parts) + (0,) * (3 - len(parts))


def forced(upp_file, scope_version):
    """`upp_file` (an update file as it is on disk) as a forced file: `zz` after its version, the checksum set again.

    A scope refuses an update file with an older version than its own ("upgrade error 4"). OWON's own way around that
    is a version that ends in `z`: the bootloader then skips its whole version rule, also the part that keeps a file
    of another first number (another board) off the scope. So this is only made when `scope_version`, the version the
    scope's About page shows, has the file's first number and is newer than the file's."""
    plain = decode(upp_file)
    names = upp_names(plain)
    if names is None:
        raise PatchError("This is not an OWON update file (or it is damaged): no forced file can be made from it.")
    version = names[1]
    have = _version(version)
    if version.endswith("z"):
        raise PatchError(f"This is already a forced file ({version}).")
    if have is None:
        raise PatchError(f"This file's version ({version}) is not one this tool can read: no forced file was made.")
    scope = _version(scope_version)
    if scope is None:
        raise PatchError("For a forced file, give the version your scope shows on its About page, for example V4.10.0.")
    if scope[0] != have[0]:
        raise PatchError(f"Your scope's version starts with {scope[0]}, this file's with {have[0]} ({version}). The first number "
                         "stands for the board inside, and a forced file would put a program on your scope that is "
                         "not made for its board. Nothing was made.")
    if scope <= have:
        raise PatchError(f"A forced file is not needed: a scope on V{scope[0]}.{scope[1]}.{scope[2]} takes this file ({version}) "
                         "as it is. Make it without the forced option.")
    field = version.encode("ascii") + b"zz"
    out = bytearray(plain)
    out[0x04:0x14] = field.ljust(16, b"\0")
    struct.pack_into("<I", out, 0, zlib.crc32(bytes(out[4:])))
    return encode(bytes(out))


# ---------------------------------------------------------------- command line

def _read(path, what):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError as e:
        raise PatchError(f"Cannot read {what} {path}: {e.strerror}.") from None


def main(argv=None):
    a = list(sys.argv[1:] if argv is None else argv)
    name = None
    scope_version = None
    if "--forced" in a:
        i = a.index("--forced")
        if i + 1 >= len(a) or a[0] != "apply":
            print("Not done. --forced goes with apply and needs the version your scope shows, for example: --forced V4.10.0")
            return 1
        scope_version = a[i + 1]
        del a[i:i + 2]
    if "--name" in a:
        i = a.index("--name")
        if i + 1 >= len(a):
            sys.exit(__doc__)
        name = a[i + 1]
        del a[i:i + 2]
    try:
        if len(a) in (3, 4) and a[0] == "apply":
            out_path = a[3] if len(a) == 4 else os.path.join("patched", "Scope.upp")
            if os.path.abspath(out_path) in (os.path.abspath(a[1]), os.path.abspath(a[2])):
                raise PatchError("The result would go over a file it is made from. Give another place for it.")
            patch = _read(a[2], "the patch file")
            out = apply(_read(a[1], "OWON's update file"), patch)
            if scope_version is not None:
                out = forced(out, scope_version)
            os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
            with open(out_path, "wb") as f:
                f.write(out)
            print(describe(patch))
            print(f"wrote:    {out_path}  ({len(out):,} bytes, checked)")
            if scope_version is not None:
                print(f"forced:   the file's version is {upp_names(decode(out))[1]}: a scope of this model takes it whatever "
                      "version it runs.\n          Only for a scope that shows a newer version with the same first number.")
        elif len(a) == 2 and a[0] == "info":
            print(describe(_read(a[1], "the patch file")))
        elif len(a) >= 3 and a[0] == "page":
            patches = [_read(x, "the patch file") for x in a[1:-1]]
            html = page(patches)
            with open(a[-1], "w", encoding="utf-8", newline="\n") as f:
                f.write(html)
            for p in patches:
                print(describe(p))
            print(f"wrote:    {a[-1]}  (the patcher page with {len(patches)} patch{'es' if len(patches) > 1 else ''} inside, {len(html):,} bytes)")
        elif len(a) == 4 and a[0] == "make":
            patch = make(_read(a[1], "the stock file"), _read(a[2], "the patched file"),
                         name or os.path.splitext(os.path.basename(a[3]))[0])
            with open(a[3], "wb") as f:
                f.write(patch)
            print(describe(patch))
            print(f"wrote:    {a[3]}  ({len(patch):,} bytes; applied to the stock file it gives the patched file back)")
        else:
            print(__doc__)
            return 2
    except PatchError as e:
        print(f"Not done. {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
