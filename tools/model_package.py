#!/usr/bin/env python3
"""Our patched package for another model of the family.

    python tools/model_package.py PATCHED.upp OWON_MODEL.upp OUT.upp [--full-slot]

OWON's current firmware for the HDS2102/2202, HDS242/272 and the HDS300 models all carry the same program as the
HDS2202S V2.5.1 (analysis/firmware_compare/README.md); only the header (model name, version) and the FPGA
bitstream differ. A scope's bootloader takes only a package with its own model name and the same major version, so
our patched program needs one package per model: OUT.upp is PATCHED.upp (our build: app-only, the FPGA slot empty, so
the scope keeps its own bitstream) with the model name and version of OWON_MODEL.upp, and new checksums.

The program is cut to the length of OWON's own program when everything behind it is the build's filler (TAIL_FILL of
tools/build_patch.py: no code of ours there), so that the package is as long as the ones that model's bootloader
already installs. Our bootloader erases the whole slot whatever the length; the bootloaders of the other boards were
never seen. --full-slot keeps the whole slot. If code of ours lies behind OWON's length, the tool refuses unless
--full-slot is given.

Refuses unless OWON_MODEL.upp carries exactly the stock program our patch was built on, and checks OUT.upp the way
the bootloader would (checksums, magic, sections). Standard library only. Nothing here was tried on any scope but an
HDS2202S.
"""
import hashlib
import os
import struct
import sys
import zlib

KEY = bytes.fromhex("949490a191899192")
HEAD = 0xC8
STOCK_APP_SHA256 = "23f322cc4e8a143450fb2d9317530d2cc31cbee430ed073ee417b1fd859151c8"
TAIL_FILL = 0xDE                     # tools/build_patch.py: what is not code behind the stock image
APP_SLOT = 4


class PackageError(Exception):
    """what is wrong, in words"""


def decode(b):
    return bytes((x - KEY[i % 8]) & 0xFF for i, x in enumerate(b))


def encode(b):
    return bytes((x + KEY[i % 8]) & 0xFF for i, x in enumerate(b))


def text(b):
    return b.split(b"\0", 1)[0].decode("ascii", "replace")


def sections(plain):
    return {n: struct.unpack_from("<IIII", plain, 0x20 + 16 * n) for n in range(8)}


def check(plain, what):
    """the bootloader's checks that do not need the scope: file CRC, magic, section CRCs and bounds"""
    if len(plain) < HEAD or zlib.crc32(plain[4:]) != struct.unpack_from("<I", plain, 0)[0]:
        raise PackageError(f"{what}: not an OWON update file (its checksum is wrong)")
    if text(plain[0x14:0x20]) != "UpgradePack":
        raise PackageError(f"{what}: not an UpgradePack")
    for n, (typ, off, size, crc) in sections(plain).items():
        if typ == 1 and (off + size > len(plain) or zlib.crc32(plain[off:off + size]) != crc):
            raise PackageError(f"{what}: section {n} is damaged")


def name_field(model_name):
    """the header's model field (0xA0..0xC8) for a model name: printable ASCII without spaces, zero-filled"""
    if not (isinstance(model_name, str) and 0 < len(model_name) < HEAD - 0xA0
            and all(0x21 <= ord(c) <= 0x7E for c in model_name)):
        raise PackageError(f"not a model name the bootloader can compare: {model_name!r}")
    return model_name.encode().ljust(HEAD - 0xA0, b"\0")


def rename(model_file, model_name):
    """OWON's own file (bytes as on disk) under another model name: the name and the file checksum change, nothing
    else. For a model OWON offers no file of its own for, whose files of every other version are this one renamed."""
    field = name_field(model_name)
    plain = decode(model_file)
    check(plain, "OWON's file")
    out = bytearray(plain)
    out[0xA0:HEAD] = field
    struct.pack_into("<I", out, 0, zlib.crc32(bytes(out[4:])))
    out = bytes(out)
    check(out, "the renamed file")
    return encode(out)


def make(ours_file, model_file, full_slot=False, stock_sha256=STOCK_APP_SHA256, model_name=None):
    """the package for the model of model_file (bytes as on disk) from our package ours_file; model_name puts another
    model's name on it (a model OWON has no file of its own for)"""
    field = None if model_name is None else name_field(model_name)
    ours, model = decode(ours_file), decode(model_file)
    check(ours, "our package")
    check(model, "OWON's file")
    typ, off, size, _ = sections(model)[APP_SLOT]
    stock_app = model[off:off + size]
    if typ != 1 or hashlib.sha256(stock_app).hexdigest() != stock_sha256:
        raise PackageError("OWON's file does not carry the stock program our patch is built on")
    s = sections(ours)
    if s[0][0] != 0:
        raise PackageError("our package is not app-only (its FPGA slot is in use)")
    t, o, n, _ = s[APP_SLOT]
    if t != 1 or o != HEAD or o + n != len(ours):
        raise PackageError("our package does not have the layout of our builds (header, then the program)")
    app = ours[o:o + n]
    if not full_slot and len(app) > len(stock_app):
        tail = app[len(stock_app):]
        if tail.count(TAIL_FILL) != len(tail):
            raise PackageError(f"our program has code behind OWON's length ({len(tail) - tail.count(TAIL_FILL)} bytes are not "
                               "filler): give --full-slot to keep the whole slot")
        app = app[:len(stock_app)]
    out = bytearray(ours[:HEAD] + app)
    out[0x04:0x14] = model[0x04:0x14]                    # version
    out[0xA0:HEAD] = model[0xA0:HEAD] if field is None else field          # model name
    struct.pack_into("<IIII", out, 0x20 + 16 * APP_SLOT, 1, HEAD, len(app), zlib.crc32(app))
    struct.pack_into("<I", out, 0, zlib.crc32(bytes(out[4:])))
    out = bytes(out)
    check(out, "the new package")
    return encode(out)


def describe(package):
    p = decode(package)
    typ, off, size, _ = sections(p)[APP_SLOT]
    return f"model {text(p[0xA0:HEAD])}, version {text(p[4:0x14])}, program {size:,} bytes, FPGA slot {'empty' if sections(p)[0][0] == 0 else 'in use'}"


def main(argv):
    full = "--full-slot" in argv
    a = [x for x in argv if x != "--full-slot"]
    if len(a) != 3:
        print(__doc__)
        return 2
    try:
        out = make(open(a[0], "rb").read(), open(a[1], "rb").read(), full)
    except (PackageError, OSError) as e:
        print(f"Not done. {e}")
        return 1
    with open(a[2], "wb") as f:
        f.write(out)
    print(f"{a[2]}: {describe(out)}; {len(out):,} bytes, SHA-256 {hashlib.sha256(out).hexdigest()[:16]}...")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
