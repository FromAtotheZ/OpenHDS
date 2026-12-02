"""Build the preview screens of tools/theme_editor.html from the real screenshots in analysis/.

Every pixel of a :SNAP? screenshot is one of the 16 palette colours or the grid grey (#989898, FPGA
register 0xCD). The screenshots are turned into palette-index maps (grid -> index 1, the fixed
white), the list panel is cut out or moved, the noisy flat traces are replaced by a drawn serial
signal, and the result is run-length encoded: a letter a..p for index 0..15, then the run length
when it is more than 1.

    python -B compose.py        writes screens.json and stock-coloured PNGs next to this file
    python -B inject.py         then puts screens.json and the presets (themes/*.json) into the page

Needs Pillow.
"""
import json
import os
import sys

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from analyse import STOCK, index_map, load  # noqa: E402

W, H = 320, 240
GRID = 1                                   # the grid is drawn with the fixed white
PX0, PX1, PY0, PY1 = 10, 311, 19, 220      # plot frame (full height; the soft keys cover y > 186)
MENU_Y1 = 186
RGB = {i: c for c, i in STOCK.items()}
RGB[0] = (0, 0, 0)


def plot_pixel(x, y):
    """Frame, ticks and grid of the plot as the scope draws them (traces and markers not included)."""
    if x in (PX0, PX1) or y in (PY0, PY1):
        return 10
    col_tick = (x - 10) % 5 == 0 and x <= 305          # x = 10, 15, ... 305
    row_tick = (y - 24) % 5 == 0 and 24 <= y <= 214     # y = 24, 29, ... 214
    if col_tick and (y in (20, 21) or y in (218, 219)):
        return 10
    if row_tick and (x in (11, 12) or x in (309, 310)):
        return 10
    if row_tick and ((x - 35) % 25 == 0 and 35 <= x <= 285 or 159 <= x <= 161):
        return GRID
    if col_tick and x >= 15 and ((y - 44) % 25 == 0 and 44 <= y <= 194 or 118 <= y <= 120):
        return GRID
    return 2


def verify_plot(name, m, x_max, y_max, skip_rows=()):
    bad = []
    for y in range(PY0, y_max + 1):
        if y in skip_rows:
            continue
        for x in range(PX0, x_max + 1):
            v = m[y][x]
            if v in (5, 6, 13):                # traces and the trigger marker lie over the plot
                continue
            want = plot_pixel(x, y)
            if (GRID if v < 0 else v) != want or (v < 0) != (want == GRID):
                bad.append((x, y, v, want))
    print(f"plot model vs {name}: {len(bad)} differences", bad[:8])
    return not bad


def trace_levels():
    """CH1 level (1 = high) for x = 11..310: a serial line, 12 px per bit, rising edge at x = 160."""
    cells = [1, 1, 1, 0, 1, 0, 0, 1, 1, 0, 1, 0, 1, 1, 0, 0, 1, 1, 0, 1, 0, 1, 0, 1, 1]
    return {x: cells[max(0, (x - 16) // 12 + 0) if x >= 16 else 0] for x in range(11, 311)}


def draw_trace(m, index, zero_row, levels, invert, x_max=310):
    hi, lo = zero_row - 35, zero_row            # the trace is 2 px thick: rows y - 1 and y
    prev = None
    for x in range(11, x_max + 1):
        lvl = levels[x] ^ invert
        y = hi if lvl else lo
        m[y - 1][x] = m[y][x] = index
        if prev is not None and prev != lvl:    # an edge: 2 px wide, from one level to the other
            for yy in range(hi - 1, lo + 1):
                m[yy][x - 1] = m[yy][x] = index
        prev = lvl


def rle(values):
    out, i = [], 0
    while i < len(values):
        j = i
        while j < len(values) and values[j] == values[i]:
            j += 1
        out.append("abcdefghijklmnop"[values[i]] + (str(j - i) if j - i > 1 else ""))
        i = j
    return "".join(out)


def patch(m, x0, y0, x1, y1):
    return {"x": x0, "y": y0, "w": x1 - x0 + 1, "h": y1 - y0 + 1,
            "px": rle([m[y][x] for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)])}


def save_png(m, name):
    im = Image.new("RGB", (W, H))
    im.putdata([RGB[v] for row in m for v in row])
    im.resize((W * 3, H * 3), Image.NEAREST).save(os.path.join(HERE, name))


def main():
    t, _ = index_map(load("palette_test_2026-12-01.png"))
    s, _ = index_map(load("list_menu_side_2026-12-01.png"))
    f, _ = index_map(load("list_menu_full_2026-12-01.png"))

    ok = verify_plot("colour test (outside the swatch band)", t, PX1, PY1, skip_rows=range(96, 137))
    ok &= verify_plot("side list (left of the panel)", s, 139, MENU_Y1)
    assert ok, "the plot model does not match the screenshots"

    # -- colour test: the screenshot itself
    test = [[GRID if v < 0 else v for v in row] for row in t]

    # -- scope screen: the side-list screenshot with the panel taken away
    scope = [[GRID if v < 0 else v for v in row] for row in s]
    for y in range(PY0, MENU_Y1 + 1):
        for x in range(PX0, 314):
            # right of the frame: the colour test has the trigger level marker there, and its
            # own swatch band in rows 96..136 (background colour instead)
            scope[y][x] = plot_pixel(x, y) if x <= PX1 else 3 if 96 <= y <= 136 else t[y][x]
    for y in range(PY0, 32):                       # the trigger position marker
        for x in range(150, 171):
            if t[y][x] == 13:
                scope[y][x] = 13
    assert all(scope[y][x] in (3, 5) for y in range(PY0, MENU_Y1 + 1) for x in (312, 313))
    levels = trace_levels()
    draw_trace(scope, 5, 69, levels, 0)
    draw_trace(scope, 6, 169, levels, 1)
    # above the swatch band the result must equal the colour-test screenshot, traces aside
    diff = [(x, y) for y in range(0, 96) for x in range(W)
            if scope[y][x] != test[y][x] and 5 not in (scope[y][x], t[y][x])]
    print("scope screen vs colour test, rows 0..95:", len(diff), diff[:8])
    assert not diff

    # -- side list: rows 2..9 of the menu, Source selected, Log to file on, Serial out off
    side = [row[:] for row in s]
    X0, X1, Y0, ROWS, ROW_H = 140, 313, 22, 40, 18
    assert all(s[y][285 + dx] == (8 if 1 <= dx <= 8 and 171 <= y <= 178 else 10)
               for y in range(170, 180) for dx in range(22)), "the off switch is where menu.c puts it"
    for i in range(7):                             # rows 1..7 move up one row
        for y in range(ROW_H):
            for x in range(X0 + 1, X1):
                side[ROWS + ROW_H * i + y][x] = s[ROWS + ROW_H * (i + 1) + y][x]
    y7, yf = ROWS + ROW_H * 7, ROWS + ROW_H * 6    # "Serial out" is row 6 of the full-width screenshot
    assert all(v == 2 for y in range(yf, yf + ROW_H) for v in f[y][285 - 132:285]), "label fits"
    for y in range(ROW_H):
        for x in range(X0 + 1, X1):
            side[y7 + y][x] = f[yf + y][x - 132] if x < 285 else f[yf + y][x]
    y6 = ROWS + ROW_H * 6                          # Log to file: on (menu.c: track 5, knob 2 at +13)
    for y in range(10):
        for dx in range(22):
            side[y6 + 4 + y][285 + dx] = 2 if 13 <= dx <= 20 and 1 <= y <= 8 else 5
    assert all(side[y][x] == s[y][x] for y in range(H) for x in range(W)
               if not (X0 < x < X1 and ROWS <= y < ROWS + 8 * ROW_H))

    full = f
    out = {
        "scope": rle([v for row in scope for v in row]),
        "side": patch(side, X0, Y0, X1, MENU_Y1),
        "full": patch(full, 8, Y0, X1, MENU_Y1),
        "test": rle([v for row in test for v in row]),
    }
    with open(os.path.join(HERE, "screens.json"), "w", encoding="ascii") as fh:
        json.dump(out, fh)
    for k, v in out.items():
        print(k, len(v if isinstance(v, str) else v["px"]), "chars")

    def with_patch(p_src, p):
        m = [row[:] for row in scope]
        for y in range(p["y"], p["y"] + p["h"]):
            for x in range(p["x"], p["x"] + p["w"]):
                m[y][x] = p_src[y][x]
        return m
    screens = {"scope": scope, "side": with_patch(side, out["side"]), "full": with_patch(full, out["full"]), "test": test}
    for k, m in screens.items():
        save_png(m, f"composed_{k}.png")
        used = sorted({v for row in m for v in row})
        print(k, "indices used:", used)
    with open(os.path.join(HERE, "screens_maps.json"), "w", encoding="ascii") as fh:
        json.dump({k: "".join("0123456789abcdef"[v] for row in m for v in row) for k, m in screens.items()}, fh)


if __name__ == "__main__":
    main()
