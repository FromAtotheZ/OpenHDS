#!/usr/bin/env python3
"""Extract build inputs (mcu_app.bin, sram_init.bin, header.bin) from a read-only MCU flash backup.

    python tools/extract_dump.py path/to/flash.bin                     # auto-detect target (e.g. a07, c11)
    python tools/extract_dump.py --target a07 path/to/flash.bin        # verify against target table
    python tools/extract_dump.py path/to/flash.bin --out DIR           # any version (even without a target table)

All locations are detected from the dump itself:
  1. mcu_app.bin   scans 2 KB flash pages after the bootloader for a Cortex-M vector table whose Keil scatter
                   region table (tools/keil_rwdata.region_table + __decompress1) confirms its load address, then
                   slices up to the second region-table entry's source word (end of packed RW data, word-aligned;
                   remaining slot bytes must be blank 0xFF). The bootloader and the unit's parameter, calibration
                   and serial pages are left out.
  2. sram_init.bin unpacked from mcu_app.bin by tools/keil_rwdata.py.
  3. header.bin    a 200-byte app-only UpgradePack header built from the version (+0x14) and model (+0x3C) strings
                   of the factory block found in the tail pages of the dump; CRCs and slot metadata are filled in
                   by tools/upp_tool.py when packing.

Nothing extracted is ever committed: .gitignore keeps backups/ and external/ out. Standard library only.
"""
import argparse
import hashlib
import os
import re
import struct
import subprocess
import sys

TOOLS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)
import keil_rwdata  # noqa: E402
import targets      # noqa: E402
import upp_tool     # noqa: E402

PAGE_ALIGN = 0x800
APP_SCAN_START = 0x8000                # skip OWON's bootloader at 0x08000000
FACTORY_MAGIC = b"HDS200 \x00"
FACTORY_VER_OFF = 0x14
FACTORY_VER_LEN = 16
FACTORY_MODEL_OFF = 0x3C
FACTORY_MODEL_LEN = 40
HEADER_MAGIC = b"UpgradePack"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def read_ascii_field(buf, off, max_len):
    raw = buf[off:off + max_len].split(b"\0", 1)[0]
    if not raw or any(b < 0x20 or b >= 0x7F for b in raw):
        return None
    return raw.decode("ascii")


def detect_app(flash):
    """Locate (app_base, os_len, table_lo, table_hi) in a full MCU flash dump via its vector table and Keil region table."""
    flash_lo = targets.FLASH_LO
    flash_end = flash_lo + len(flash)
    hits = []
    for off in range(APP_SCAN_START, len(flash) - 0x1000, PAGE_ALIGN):
        sp, reset = struct.unpack_from("<II", flash, off)
        if not (targets.RAM_LO < sp <= targets.RAM_LO + 0x40000 and sp % 4 == 0
                and (reset & 1) and flash_lo + off < reset < flash_end):
            continue
        found = keil_rwdata.region_table(flash[off:])
        if not found or found[0] != flash_lo + off:
            continue
        base, lo, hi, unpacker = found
        if hi - lo < 32:
            continue
        unp_off = off + unpacker - base
        if sha256(flash[unp_off:unp_off + 92]) != keil_rwdata.DECOMPRESS1_SHA256:
            continue
        # OWON's OS section length rule: second region-table entry's source word = end of packed RW data, word-aligned.
        e1_src = struct.unpack_from("<I", flash, off + lo + 16 - base)[0]
        os_len = (e1_src - base + 3) & ~3
        if 0 < os_len <= len(flash) - off:
            hits.append((base, os_len, lo, hi))
    if not hits:
        sys.exit("Not done. Could not find a Keil application image with a valid region table in this dump.")
    if len(hits) > 1:
        addrs = ", ".join(f"{b:#x}" for b, *_ in hits)
        sys.exit(f"Not done. Found more than one candidate application in this dump ({addrs}).")
    return hits[0]


def detect_factory_block(flash, min_off):
    """Locate the factory block offset in flash.bin (page-aligned behind the application)."""
    start = ((min_off + PAGE_ALIGN - 1) // PAGE_ALIGN) * PAGE_ALIGN
    for off in range(start, len(flash) - 0x100, PAGE_ALIGN):
        if flash[off:off + len(FACTORY_MAGIC)] == FACTORY_MAGIC:
            return off
    # Fallback: check the standard board tail offsets if a variant uses a different magic prefix.
    for off in (len(flash) - 0x2800, len(flash) - 0x3000):
        if off >= start:
            ver = read_ascii_field(flash, off + FACTORY_VER_OFF, FACTORY_VER_LEN)
            model = read_ascii_field(flash, off + FACTORY_MODEL_OFF, FACTORY_MODEL_LEN)
            if ver and re.match(r"^V\d+\.", ver) and model:
                return off
    return None


def match_target(base, app_len, app_sha):
    for name in targets.names():
        t = targets.load(name)
        if t.BASE == base and t.STOCK_LEN == app_len and t.STOCK_SHA256 == app_sha:
            return t
    return None


def make_header(version, model):
    vb = version.encode("ascii")
    mb = model.encode("ascii")
    if not 0 < len(vb) < FACTORY_VER_LEN:
        sys.exit(f"Not done. Version string {version!r} does not fit in the header.")
    if not 0 < len(mb) < FACTORY_MODEL_LEN:
        sys.exit(f"Not done. Model string {model!r} does not fit in the header.")
    hdr = bytearray(upp_tool.HEADER_SIZE)
    hdr[0x04:0x04 + len(vb)] = vb
    hdr[0x14:0x14 + len(HEADER_MAGIC)] = HEADER_MAGIC
    struct.pack_into("<I", hdr, upp_tool.ENTRY_OFFSETS[1], 1)  # slot 4 = MCU app (slot 0 FPGA stays 0: app-only)
    hdr[0xA0:0xA0 + len(mb)] = mb
    return bytes(hdr)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("dump", help="Path to the full MCU flash.bin backup")
    ap.add_argument("--target", help="Verify against this target table in tools/targets/ and write to its paths")
    ap.add_argument("--out", help="Output directory for mcu_app.bin, sram_init.bin and header.bin")
    ap.add_argument("--version", help="Override version string (default: read from factory block +0x14)")
    ap.add_argument("--model", help="Override model string (default: read from factory block +0x3C)")
    args = ap.parse_args(argv)

    if not os.path.isfile(args.dump):
        sys.exit(f"Not done. There is no file {args.dump}.")
    flash = open(args.dump, "rb").read()
    if len(flash) < 0x40000 or len(flash) % PAGE_ALIGN:
        sys.exit(f"Not done. Expected a full MCU flash backup (512 KB or 1 MB), got {len(flash):,} bytes.")

    base, os_len, _, _ = detect_app(flash)
    app_off = base - targets.FLASH_LO
    app = flash[app_off:app_off + os_len]
    app_sha = sha256(app)

    t = targets.load(args.target) if args.target else match_target(base, os_len, app_sha)
    b = targets.board(t) if t else None
    if args.target:
        if len(flash) != b.FLASH_SIZE:
            sys.exit(f"Not done. Expected a {b.FLASH_SIZE // 1024} KB flash backup for target {t.NAME}, "
                     f"got {len(flash):,} bytes.")
        if base != b.APP_BASE:
            sys.exit(f"Not done. Application in dump starts at {base:#x}; target {t.NAME} expects {b.APP_BASE:#x}.")
        if os_len != t.STOCK_LEN or app_sha != t.STOCK_SHA256:
            sys.exit(f"Not done. Application in dump ({os_len:,} bytes) does not match target {t.NAME} ({t.VERSION}).")

    fb_off = detect_factory_block(flash, app_off + os_len)
    if b and fb_off is not None and targets.FLASH_LO + fb_off != b.FACTORY_BLOCK:
        sys.exit(f"Not done. Factory block found at {targets.FLASH_LO + fb_off:#x}; "
                 f"target {t.NAME} expects {b.FACTORY_BLOCK:#x}.")

    # Check that bytes behind the stock application up to the slot end (or parameter page) are erased 0xFF.
    if b:
        tail_end = b.SLOT_END - targets.FLASH_LO
    elif fb_off is not None:
        param_gap = 0x1000 if len(flash) > 0x80000 else 0x800
        tail_end = max(app_off + os_len, fb_off - param_gap)
    else:
        tail_end = ((app_off + os_len + PAGE_ALIGN - 1) // PAGE_ALIGN) * PAGE_ALIGN
    if any(byte != 0xFF for byte in flash[app_off + os_len:tail_end]):
        sys.exit(f"Not done. Bytes behind the application ({base + os_len:#x}..{targets.FLASH_LO + tail_end:#x}) "
                 "are not blank 0xFF (is a patch already installed on this dump?).")

    ver = args.version or (read_ascii_field(flash, fb_off + FACTORY_VER_OFF, FACTORY_VER_LEN) if fb_off else None)
    model = args.model or (read_ascii_field(flash, fb_off + FACTORY_MODEL_OFF, FACTORY_MODEL_LEN) if fb_off else None)
    if not ver or not model:
        sys.exit("Not done. Could not read version/model from the factory block; pass --version and --model.")
    if t and args.version is None and ver != t.VERSION:
        sys.exit(f"Not done. Factory block version {ver!r} does not match target {t.NAME} ({t.VERSION!r}).")
    hdr = make_header(ver, model)

    if args.out:
        out_dir = os.path.abspath(args.out)
        app_path = os.path.join(out_dir, "mcu_app.bin")
        data_path = os.path.join(out_dir, "sram_init.bin")
        hdr_path = os.path.join(out_dir, "header.bin")
    elif t:
        app_path = os.path.join(ROOT, t.STOCK_APP)
        data_path = os.path.join(ROOT, t.STOCK_DATA)
        hdr_path = os.path.join(ROOT, t.STOCK_HEADER)
    else:
        sys.exit(f"Detected {ver} ({model}) at {base:#x} ({os_len:,} bytes), which matches no existing target "
                 f"in tools/targets/.\nPass --out DIR to extract it anyway.")

    for p in (app_path, data_path, hdr_path):
        os.makedirs(os.path.dirname(p), exist_ok=True)
    open(app_path, "wb").write(app)
    r = subprocess.run([sys.executable, os.path.join(TOOLS, "keil_rwdata.py"), app_path, data_path],
                       capture_output=True, text=True)
    if r.returncode:
        sys.exit("Not done. tools/keil_rwdata.py failed:\n" + r.stdout + r.stderr)
    data = open(data_path, "rb").read()
    if t and (len(data) != t.DATA_LEN or sha256(data) != t.DATA_SHA256):
        sys.exit(f"Not done. Unpacked sram_init.bin does not match target {t.NAME}.")
    open(hdr_path, "wb").write(hdr)

    label = f"target {t.NAME}" if t else "unmapped firmware"
    print(f"extracted {label} ({ver}, model {model}, base {base:#x}, {os_len:,} bytes):")
    for p in (app_path, data_path, hdr_path):
        print(f"  {os.path.relpath(p, ROOT) if os.path.commonpath([ROOT, os.path.abspath(p)]) == ROOT else p}")
    if t:
        print(f"next: python tools/build_patch.py --target {t.NAME}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
