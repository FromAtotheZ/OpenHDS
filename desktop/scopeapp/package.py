"""A firmware package (`Scope.upp`) read and checked on the PC, before it goes near the scope.

Format, from tools/upp_tool.py and tools/check_package.py (reverse engineered from V2.5.1):

  the whole file is obfuscated with a repeating 8-byte additive key; decoded it is
    0x00  u32   CRC32 of everything after these four bytes
    0x04  char  version, `V2.5.1`
    0x14  char  `UpgradePack`
    0x20  slot 0: FPGA bit stream      } 64 bytes each: u32 type (1 = in use), u32 offset,
    0x60  slot 1: MCU application      }   u32 size, u32 CRC32 of the section
    0xA0  char  model, `HDS2202S_LS`
    0xC8  the sections, back to back

`read(path)` raises PackageError for a file that is no intact package: wrong size, file CRC,
magic, a slot that points outside the file or whose CRC is wrong, no application. What it returns
says what is in it; `mismatch(package, identity)` says whether it is for the scope that is
connected: the model name of the header against the scope's internal model name, the major
version against the one it runs (the two checks of its bootloader), then the whole version. The
bootloader makes its own checks before it erases anything; these are here so that a damaged or
foreign file is refused, with the reason, before the scope is even asked to restart. Packages of
every model of the family share this format; a file name says nothing, the header does.

The build number of a patched firmware is in the application as text (`build=28861502`, the
`:DECode?` report prints it); `build` is that number, None for a firmware without one.

`pack` makes a package from an application image: for the tests and the simulator.
"""
import datetime
import hashlib
import os
import re
import struct
import zlib
from dataclasses import dataclass
from typing import Optional

import numpy as np

from scopelink import models

KEY = bytes.fromhex("949490a191899192")
HEADER_SIZE = 0xC8
SLOTS = (0x20, 0x60)                           # FPGA, application
MAGIC = "UpgradePack"
MAX_BYTES = 64 << 20                           # the scope's drive is 8 MB (tools/usb_update.py)
NAME_ON_DRIVE = "Scope.upp"
_BUILD = re.compile(rb"build=(\d{1,12})(?!\d)")


class PackageError(Exception):
    """The file is not an intact firmware package; the text says what is wrong."""


@dataclass(frozen=True)
class Package:
    path: str
    size: int                                   # bytes of the file
    modified: datetime.datetime
    sha256: str                                 # of the file as it is
    version: str                                # `V2.5.1`: the stock firmware it is made from
    model: str                                  # `HDS2202S_LS`
    build: Optional[int]                        # build number of the patch in it; None: no patched firmware
    has_fpga: bool                              # it also carries an FPGA image (the bootloader then writes that too)
    app_size: int


def _crypt(data, sign):
    a = np.frombuffer(bytes(data), dtype=np.uint8).astype(np.int16)
    key = np.resize(np.frombuffer(KEY, dtype=np.uint8).astype(np.int16), len(a))
    return ((a + sign * key) & 0xFF).astype(np.uint8).tobytes()


def decode(data):
    return _crypt(data, -1)


def encode(data):
    return _crypt(data, +1)


def _text(raw):
    return raw.split(b"\0", 1)[0].decode("ascii", "replace")


def parse(data, path="", modified=None):
    """A Package from the bytes of a file. PackageError when they are no intact package."""
    size = len(data)
    if not HEADER_SIZE < size < MAX_BYTES:
        raise PackageError(f"{size} bytes is no package size (a package is a few hundred kB)")
    plain = decode(data)
    if zlib.crc32(plain[4:]) != struct.unpack_from("<I", plain, 0)[0]:
        raise PackageError("the file CRC is wrong: damaged, cut short, or not a package of this scope")
    if _text(plain[0x14:0x20]) != MAGIC:
        raise PackageError(f"not an UpgradePack (it says {_text(plain[0x14:0x20])!r})")
    sections = []
    for name, entry in zip(("FPGA", "application"), SLOTS):
        kind, offset, length, crc = struct.unpack_from("<IIII", plain, entry)
        if kind == 0 and not any(plain[entry:entry + 0x40]):
            sections.append(None)
            continue
        if kind != 1 or offset < HEADER_SIZE or length == 0 or offset + length > size:
            raise PackageError(f"the {name} slot does not describe a section of this file")
        section = plain[offset:offset + length]
        if zlib.crc32(section) != crc:
            raise PackageError(f"the CRC of the {name} section is wrong")
        sections.append((offset, section))
    if sections[1] is None:
        raise PackageError("there is no application in this package")
    offset, app = sections[1]
    if offset + len(app) != size:
        raise PackageError("there is something after the application that a package does not have")
    found = {int(n) for n in _BUILD.findall(app)}
    return Package(path, size, modified or datetime.datetime.now(), hashlib.sha256(data).hexdigest(),
                   _text(plain[0x04:0x14]), _text(plain[0xA0:HEADER_SIZE]), found.pop() if len(found) == 1 else None,
                   sections[0] is not None, len(app))


def read(path):
    """The package in a file. PackageError when the file cannot be read or is no intact package."""
    try:
        if not os.path.isfile(path):
            raise PackageError("not a file")
        size = os.path.getsize(path)
        if not 0 < size < MAX_BYTES:
            raise PackageError(f"{size} bytes is no package size")
        with open(path, "rb") as f:
            data = f.read()
        modified = datetime.datetime.fromtimestamp(os.path.getmtime(path))
    except OSError as e:
        raise PackageError(f"cannot be read: {e.strerror or e}") from None
    return parse(data, os.path.abspath(path), modified)


def mismatch(package, identity):
    """Why this package is not for the scope with this Identity, or "" when it is. What is
    compared is the header, never the file name:

      - its model name must be the scope's internal model name, its `:MODel?` reply;
      - its major version must be the major version the scope runs (field 4 of `*IDN?`). The
        scope's bootloader refuses a package that fails either of these two (and erases nothing),
        so the user hears why before anything is armed;
      - and its whole version must be the one the scope runs. The bootloader would take another
        minor version, but a patch made from one stock version on a scope that runs another (its
        FPGA image stays when the package carries none) has never been tried."""
    if identity is None:
        return "no scope to compare it with"
    said = (identity.model or "").strip()
    if package.model != said:
        return f"it is made for {package.model or 'another model'}, the scope says it is {said or 'unknown'}"
    fields = [f.strip() for f in identity.idn.split(",")]
    stock = fields[3] if len(fields) > 3 else ""
    made, runs = models.major(package.version), models.major(stock)
    if made is None or runs is None:
        return (f"the major version of the package's stock firmware ({package.version or '?'}) or of the scope's "
                f"({stock or '?'}) cannot be read, so it cannot be told whether the scope's bootloader takes it")
    if made != runs:
        return (f"it is made from stock firmware {package.version}, the scope runs {stock}: its bootloader takes only a "
                f"V{runs}.x package")
    if package.version != stock:
        return f"it is made from stock firmware {package.version}, the scope runs {stock}"
    return ""


def pack(app, version="V2.5.1", model="HDS2202S_LS", fpga=None):
    """The bytes of a package with this application image (and FPGA image, if any)."""
    header = bytearray(HEADER_SIZE)
    header[0x04:0x04 + len(version)] = version.encode("ascii")
    header[0x14:0x14 + len(MAGIC)] = MAGIC.encode("ascii")
    header[0xA0:0xA0 + len(model)] = model.encode("ascii")
    body = b""
    for entry, section in zip(SLOTS, (fpga, app)):
        if section is not None:
            struct.pack_into("<IIII", header, entry, 1, HEADER_SIZE + len(body), len(section), zlib.crc32(section))
            body += bytes(section)
    plain = bytearray(header + body)
    struct.pack_into("<I", plain, 0, zlib.crc32(bytes(plain[4:])))
    return encode(plain)


def app_with_build(build, size=4096, seed=1):
    """A made-up application image that reports this build number (None: none), for the simulator."""
    rng = np.random.default_rng(seed)
    image = bytearray(rng.integers(0, 256, size, dtype=np.uint8).tobytes().replace(b"build=", b"BUILD="))
    if build is not None:
        text = b" build=%d\n\0# safe mode: patch off until power-off build=%d\n# end\n\0" % (build, build)
        image[64:64 + len(text)] = text
    return bytes(image)
