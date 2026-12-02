"""Map the real screenshots (analysis/*.png) onto palette indices; compose.py builds on it.

    python -B analyse.py <screenshot.png> [x0 y0 x1 y1]     colour counts, and a region as text

Needs Pillow.
"""
import os
import sys
from collections import Counter
from PIL import Image

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "analysis")
STOCK = {
    (0xF8, 0xFC, 0xF8): 1, (0, 0, 0): 2, (0x38, 0x40, 0x60): 3, (0x10, 0x14, 0x18): 4,
    (0xF8, 0xE4, 0x00): 5, (0x68, 0xC4, 0xF0): 6, (0x00, 0xFC, 0x00): 7, (0xC8, 0xD0, 0xD8): 8,
    (0xF8, 0x1C, 0x00): 9, (0x48, 0x4C, 0x48): 10, (0x20, 0x30, 0x38): 11, (0x70, 0x84, 0x88): 12,
    (0xF8, 0x7C, 0x20): 13, (0x10, 0xF8, 0xF0): 14, (0xB8, 0x3C, 0xB8): 15,
}
CH = ".123456789ABCDEF"


def load(name):
    im = Image.open(os.path.join(ROOT, name)).convert("RGB")
    return im


def index_map(im):
    w, h = im.size
    px = im.load()
    out = []
    other = Counter()
    for y in range(h):
        row = []
        for x in range(w):
            c = px[x, y]
            i = STOCK.get(c)
            if i is None:
                other[c] += 1
                row.append(-1)
            else:
                row.append(i)
        out.append(row)
    return out, other


def show(m, x0, y0, x1, y1):
    for y in range(y0, y1):
        print(f"{y:3d} " + "".join("?" if v < 0 else CH[v] for v in m[y][x0:x1]))


if __name__ == "__main__":
    name = sys.argv[1]
    im = load(name)
    m, other = index_map(im)
    print(im.size, "non-palette colours:", len(other), other.most_common(12))
    cnt = Counter(v for row in m for v in row)
    print(sorted(cnt.items()))
    if len(sys.argv) > 2:
        x0, y0, x1, y1 = map(int, sys.argv[2:6])
        show(m, x0, y0, x1, y1)
