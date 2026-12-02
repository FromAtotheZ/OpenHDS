"""The scope's screen as :SNAP? sends it, turned into a picture.

:SNAP? returns 320 x 240 pixels, row by row from the top left, each pixel RGB565 as two bytes with
the low byte first (fw/decode_ui.c). `to_rgb` is the arithmetic (numpy only); `to_image` wraps the
result in a QImage for drawing and saving.
"""
import numpy as np

WIDTH, HEIGHT = 320, 240
BYTES = WIDTH * HEIGHT * 2


class NotAScreen(ValueError):
    """The bytes are not one 320 x 240 RGB565 picture."""


def to_rgb(data):
    """The picture as a numpy array of shape (240, 320, 3), 8 bits per colour. 5 and 6 bit values
    are spread over 0..255 the usual way (the top bits repeated below), so white stays white."""
    if not isinstance(data, (bytes, bytearray, memoryview)) or len(data) != BYTES:
        size = len(data) if hasattr(data, "__len__") else "no"
        raise NotAScreen(f"a screen picture is {BYTES} bytes, not {size}")
    v = np.frombuffer(bytes(data), dtype="<u2").astype(np.uint32)
    r, g, b = (v >> 11) & 0x1F, (v >> 5) & 0x3F, v & 0x1F
    rgb = np.stack(((r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2)), axis=-1)
    return rgb.astype(np.uint8).reshape(HEIGHT, WIDTH, 3)


def from_rgb(rgb):
    """The other way round, for the simulator: (240, 320, 3) of 8-bit colours -> the :SNAP? bytes."""
    a = np.asarray(rgb, dtype=np.uint32)
    if a.shape != (HEIGHT, WIDTH, 3):
        raise NotAScreen(f"a screen picture is {HEIGHT} x {WIDTH} x 3, not {a.shape}")
    v = ((a[..., 0] >> 3) << 11) | ((a[..., 1] >> 2) << 5) | (a[..., 2] >> 3)
    return v.astype("<u2").tobytes()


def to_image(data):
    """The picture as a QImage (RGB888, its own copy of the pixels)."""
    from PySide6 import QtGui
    rgb = np.ascontiguousarray(to_rgb(data))
    return QtGui.QImage(rgb.data, WIDTH, HEIGHT, 3 * WIDTH, QtGui.QImage.Format_RGB888).copy()
