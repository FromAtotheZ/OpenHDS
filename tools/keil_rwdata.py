#!/usr/bin/env python3
"""Reproduce Keil __scatterload for the HDS2202S app: write the initial SRAM image.

The region table (0x0807C4F0..0x0807C510 in V2.5.1) holds {src, dst, len, handler}
entries. The first region's handler (0x0800DCCE) is armlink's __decompress1; the
second region is zero-init (.bss + stack). Output = the initialized (non-zero-init)
part of RAM as it is right before main(), starting at 0x20000000.

Usage: python keil_rwdata.py mcu_app.bin sram_init.bin
"""
import struct
import sys

BASE = 0x0800C800
TABLE = (0x0807C4F0, 0x0807C510)
DECOMPRESS1 = 0x0800DCCE


def decompress1(src, i, out_len):
    out = bytearray()
    while len(out) < out_len:
        b = src[i]; i += 1
        lit = b & 7 or src[(i := i + 1) - 1]
        run = b >> 4 or src[(i := i + 1) - 1]
        out += src[i:i + lit - 1]; i += lit - 1
        if b & 8:
            back = len(out) - src[i]; i += 1
            for k in range(run + 2):
                out.append(out[back + k])
        else:
            out += bytes(run)
    return bytes(out[:out_len])


def main(app_path, out_path):
    fw = open(app_path, "rb").read()
    ram = bytearray()
    data_end = 0
    for entry in range(*TABLE, 16):
        src, dst, size, handler = struct.unpack_from("<4I", fw, entry - BASE)
        if dst != 0x20000000 + len(ram):
            sys.exit(f"unexpected region layout at {dst:#x}")
        if handler & ~1 == DECOMPRESS1:
            ram += decompress1(fw, src - BASE, size)
            data_end = len(ram)
        else:
            ram += bytes(size)
        print(f"{dst:#010x} +{size:#07x} via handler {handler:#010x}")
    open(out_path, "wb").write(ram[:data_end])
    print(f"wrote {data_end} initialized bytes; RAM in use up to {0x20000000 + len(ram):#010x}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
