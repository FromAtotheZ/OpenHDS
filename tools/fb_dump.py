#!/usr/bin/env python3
"""Turn a J-Link `mem8 20002BD2, 9600` log of the 4bpp UI framebuffer into a PNG.

  fb_dump.py fb_read.log out.png [palette]
Pixel layout: 320 x 240, 160 bytes per row, high nibble = even x. Without a palette the
16 indices are drawn in distinct false colours and a per-index pixel count is printed.
"""
import re
import sys
from collections import Counter

from PIL import Image

W, H, ADDR = 320, 240, 0x20002BD2
FALSE = [(0, 0, 0), (255, 255, 255), (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0),
         (0, 255, 255), (255, 0, 255), (128, 128, 128), (128, 0, 0), (0, 128, 0), (0, 0, 128),
         (255, 128, 0), (128, 0, 255), (0, 128, 128), (192, 192, 128)]


def load(path):
    data = bytearray()
    for line in open(path, encoding="latin-1"):
        m = re.match(r"([0-9A-F]{8}) = ((?:[0-9A-F]{2} )+)", line)
        if m and int(m.group(1), 16) >= ADDR:
            data += bytes.fromhex(m.group(2))
    return bytes(data[:W * H // 2])


def main():
    fb = load(sys.argv[1])
    assert len(fb) == W * H // 2, len(fb)
    idx = [(b >> 4, b & 15)[x & 1] for b in fb for x in (0, 1)]
    print("index : pixels")
    for k, n in sorted(Counter(idx).items()):
        print(f"  {k:2}  : {n}")
    img = Image.new("RGB", (W, H))
    img.putdata([FALSE[i] for i in idx])
    img.resize((W * 3, H * 3), Image.NEAREST).save(sys.argv[2])
    print("wrote", sys.argv[2])


if __name__ == "__main__":
    main()
