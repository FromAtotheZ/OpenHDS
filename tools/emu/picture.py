"""The firmware's 4 bpp UI layer as a picture. PC only.

The MCU draws menus, labels, markers and read-outs into a 320 x 240 buffer of colour indices and
pushes it to the FPGA, which lays it over what it draws itself (grid, traces, reference traces,
cursors lines). Only the MCU's layer exists in emulation:
  index 0      transparent: the FPGA's own picture shows through. Drawn here as black with a plain
               dotted grid where the scope has its plot (frame x 10..311, y 19..220, a line every 25
               pixels: measured on screenshots of the device), so that a screenshot can be read. It is
               a stand-in, not the FPGA's grid (no centre ticks, another grey), and there are no traces.
  index 1, 2   white, black
  index 3..15  the palette the firmware last wrote to FPGA registers 0xC0..0xCC (RGB565)
RGB565 becomes RGB the way tools/screen_grab.py converts the scope's own read-back, so a picture
from here and a screenshot from the device can be compared value for value.
"""
import struct

WIDTH, HEIGHT = 320, 240
PLOT = (10, 19, 311, 220)               # the frame of the plot on the device: 12 x 8 divisions of 25 pixels
GRID_RGB = (96, 96, 96)
BACK_RGB = (0, 0, 0)
NOTE = "UI layer only (emulation): the grid is a stand-in, traces are not emulated"


def rgb565_to_rgb(v):
    return ((v >> 11 & 31) << 3, (v >> 5 & 63) << 2, (v & 31) << 3)


def unpack_indices(fb):
    """38400 buffer bytes (high nibble = even x) -> 76800 colour indices, row by row."""
    out = bytearray(len(fb) * 2)
    out[0::2] = bytes(b >> 4 for b in fb)
    out[1::2] = bytes(b & 15 for b in fb)
    return bytes(out)


def _grid_mask():
    """Pixels of the stand-in grid: a frame, and a dotted line every division (a dot every 5 pixels)."""
    x0, y0, x1, y1 = PLOT
    mask = bytearray(WIDTH * HEIGHT)
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            frame = x in (x0, x1) or y in (y0, y1)
            on_v, on_h = (x - x0) % 25 == 0, (y - y0) % 25 == 0
            if frame or (on_v and (y - y0) % 5 == 0) or (on_h and (x - x0) % 5 == 0):
                mask[y * WIDTH + x] = 1
    return bytes(mask)


_GRID = None


class Picture:
    """One screen. `indices`: 76800 bytes, one colour index per pixel, row by row. `rgb`: 230400 bytes."""
    width, height = WIDTH, HEIGHT

    def __init__(self, fb, palette565, info=None):
        if len(fb) != WIDTH * HEIGHT // 2:
            raise ValueError(f"a picture is {WIDTH * HEIGHT // 2} bytes, not {len(fb)}")
        self.fb = bytes(fb)
        self.palette565 = tuple(palette565)                 # indices 3..15
        self.info = dict(info or {})
        self.indices = unpack_indices(self.fb)

    @property
    def colours565(self):
        """RGB565 per index 0..15 (index 0: black, see the module text)."""
        return (0x0000, 0xFFFF, 0x0000) + self.palette565

    @property
    def colours(self):
        """RGB per index 0..15."""
        return tuple(rgb565_to_rgb(v) for v in self.colours565)

    def rgb565(self):
        """76800 RGB565 values, index 0 as black (what the scope's screen read-back would give with no
        grid and no trace)."""
        table = self.colours565
        return [table[i] for i in self.indices]

    def _rgb(self, grid):
        global _GRID
        table = [bytes(c) for c in self.colours]
        if not grid:
            return b"".join(table[i] for i in self.indices)
        if _GRID is None:
            _GRID = _grid_mask()
        table[0] = bytes(BACK_RGB)
        g = bytes(GRID_RGB)
        return b"".join(g if not i and m else table[i] for i, m in zip(self.indices, _GRID))

    @property
    def rgb(self):
        """230400 bytes R, G, B per pixel; index 0 drawn as background with the stand-in grid."""
        return self._rgb(True)

    @property
    def rgb_plain(self):
        """As rgb, with index 0 plain black (no stand-in grid)."""
        return self._rgb(False)

    def pixel(self, x, y):
        return self.indices[y * WIDTH + x]

    def region(self, x0, y0, x1, y1):
        """Colour indices of the rectangle x0..x1, y0..y1 (inclusive), row by row."""
        return b"".join(self.indices[y * WIDTH + x0:y * WIDTH + x1 + 1] for y in range(y0, y1 + 1))

    def count(self, index=None):
        """Pixels with that index, or (index=None) a list of the 16 counts."""
        counts = [self.indices.count(bytes([i])) for i in range(16)]
        return counts if index is None else counts[index]

    def image(self, grid=True):
        """A 320 x 240 PIL image."""
        from PIL import Image
        return Image.frombytes("RGB", (WIDTH, HEIGHT), self._rgb(grid))

    def save(self, path, scale=2, margin=True, grid=True):
        """Write a PNG: the picture `scale` times enlarged; margin=True adds a strip below it that says
        what the picture is (never anything inside the picture itself)."""
        from PIL import Image, ImageDraw
        img = self.image(grid)
        if scale != 1:
            img = img.resize((WIDTH * scale, HEIGHT * scale), Image.NEAREST)
        if margin:
            lines = [NOTE, self.describe()]
            strip = 4 + 11 * len(lines)
            out = Image.new("RGB", (img.width, img.height + strip), (32, 32, 32))
            out.paste(img, (0, 0))
            draw = ImageDraw.Draw(out)
            for k, line in enumerate(lines):
                draw.text((3, img.height + 2 + 11 * k), line, fill=(220, 220, 220))
            img = out
        img.save(path)
        return path

    def describe(self):
        i = self.info
        parts = []
        if i.get("image"):
            parts.append(i["image"])
        parts.append(f"build {i['build']}" if i.get("build") else "stock")
        if "fw_ms" in i:
            parts.append(f"t={i['fw_ms'] / 1000:.2f}s")
        if "running" in i:
            parts.append("acq run" if i["running"] else "acq stop")
        if i.get("backlight") == 0:
            parts.append("BACKLIGHT OFF")
        return ", ".join(parts)


def load_device_screenshot(path):
    """A 320 x 240 RGB screenshot taken from the scope (tools/screen_grab.py, :SNAP?) as a list of rows
    of (r, g, b)."""
    from PIL import Image
    with Image.open(path) as f:
        img = f.convert("RGB")
    if img.size != (WIDTH, HEIGHT):
        raise ValueError(f"{path}: {img.size}, expected {WIDTH} x {HEIGHT}")
    data = img.tobytes()
    return [[tuple(data[3 * (y * WIDTH + x):3 * (y * WIDTH + x) + 3]) for x in range(WIDTH)] for y in range(HEIGHT)]


def compare_region(pic, device_rows, x0, y0, x1, y1):
    """Compare a Picture with a device screenshot over the rectangle (inclusive): the picture's indices
    go through its palette and the RGB565 conversion. Returns the list of (x, y, emulated rgb,
    device rgb, index) that differ."""
    table = pic.colours
    out = []
    for y in range(y0, y1 + 1):
        row = device_rows[y]
        base = y * WIDTH
        for x in range(x0, x1 + 1):
            i = pic.indices[base + x]
            if table[i] != row[x]:
                out.append((x, y, table[i], row[x], i))
    return out
