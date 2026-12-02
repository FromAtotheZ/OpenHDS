#!/usr/bin/env python3
"""Draws the app's icon and writes it as desktop/scopeapp/icon.ico (16, 32, 48 and 256 px).

    python desktop/tools/make_icon.py [--out FILE] [--png FILE]

The drawing is the project's own: a dark rounded square with a scope trace on it, two bits of a
serial line followed by a ringing edge. Every size is drawn on its own (eight times too large, then
scaled down), so the small ones keep a thick trace and lose the grid instead of turning to mush.

Needs Pillow (`pip install pillow`); the app itself does not. The .ico is kept in the repository,
so this only has to run again when the drawing changes.
"""
import argparse
import math
import os

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_OUT = os.path.join(os.path.dirname(HERE), "scopeapp", "icon.ico")
SIZES = (16, 32, 48, 256)
OVERSAMPLE = 8

BACK = (16, 22, 29, 255)            # the plate
EDGE = (44, 58, 72, 255)            # its rim
GRID = (38, 50, 62, 255)
TRACE = (64, 222, 150, 255)         # channel 1
TRACE_2 = (255, 190, 70, 255)       # channel 2, only where there is room for it


def trace_points(size):
    """Channel 1 as (x, y) in 0..1: low, a high bit, low, then an edge that rings out."""
    pts = [(0.14, 0.62), (0.26, 0.62), (0.26, 0.30), (0.40, 0.30), (0.40, 0.62), (0.52, 0.62)]
    if size < 32:                   # too small for the ringing: one more plain bit
        return pts + [(0.52, 0.30), (0.70, 0.30), (0.70, 0.62), (0.86, 0.62)]
    steps = 60
    for k in range(steps + 1):
        t = k / steps
        y = 0.30 + 0.20 * math.exp(-4.0 * t) * math.cos(2 * math.pi * 3.0 * t) - 0.20 * math.exp(-4.0 * t)
        pts.append((0.52 + 0.34 * t, y))
    return pts


def draw(size):
    """One size of the icon as an RGBA image."""
    n = size * OVERSAMPLE
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = max(1, round(n * 0.04))
    radius = round(n * 0.20)
    rim = max(OVERSAMPLE, round(n * 0.025))
    d.rounded_rectangle((pad, pad, n - pad - 1, n - pad - 1), radius=radius, fill=BACK, outline=EDGE, width=rim)
    if size >= 48:                  # a grid only where its lines stay lines
        w = max(1, round(n * 0.008))
        for k in range(1, 4):
            p = round(n * (0.14 + 0.72 * k / 4))
            d.line((round(n * 0.14), p, round(n * 0.86), p), fill=GRID, width=w)
            d.line((p, round(n * 0.14), p, round(n * 0.86)), fill=GRID, width=w)
    if size >= 48:                  # channel 2: a slow sine under channel 1
        w = max(1, round(n * 0.03))
        pts = [(n * (0.14 + 0.72 * k / 80), n * (0.76 + 0.05 * math.sin(2 * math.pi * 1.5 * k / 80))) for k in range(81)]
        d.line(pts, fill=TRACE_2, width=w, joint="curve")
    w = round(n * (0.085 if size < 32 else 0.075 if size < 48 else 0.055))
    pts = [(n * x, n * y) for x, y in trace_points(size)]
    d.line(pts, fill=TRACE, width=w, joint="curve")
    for x, y in (pts[0], pts[-1]):  # round ends
        d.ellipse((x - w / 2, y - w / 2, x + w / 2, y + w / 2), fill=TRACE)
    return img.resize((size, size), Image.LANCZOS)


def main():
    parser = argparse.ArgumentParser(description="Draw the app icon.")
    parser.add_argument("--out", default=DEFAULT_OUT, help="the .ico to write (default: desktop/scopeapp/icon.ico)")
    parser.add_argument("--png", help="also write the 256 px picture as a PNG, to look at")
    args = parser.parse_args()
    images = {size: draw(size) for size in SIZES}
    largest = images[max(SIZES)]
    largest.save(args.out, format="ICO", sizes=[(s, s) for s in SIZES],
                 append_images=[images[s] for s in SIZES if s != max(SIZES)])
    if args.png:
        largest.save(args.png)
    with Image.open(args.out) as ico:
        found = sorted(ico.info.get("sizes", ()))
    print(f"{os.path.relpath(args.out)}: {os.path.getsize(args.out)} bytes, sizes {found}")


if __name__ == "__main__":
    main()
