"""Emulated HDS2202S (firmware V2.5.1, stock or with our patch): see a build's screen without the scope.

    from tools.emu import Machine
    m = Machine("fw/build/step2b/Scope.upp")
    m.inject_key(17)
    m.screenshot().save("trigger.png")

README.md in this folder says what is modelled and what is not. Nothing in this package talks to the
real device.
"""
from .firmware import Image, ImageError, load_image, KEY_NAMES, STOCK_IMAGE
from .machine import Machine, FirmwareFault, BOOT_MS, CACHE_DIR
from .picture import Picture, rgb565_to_rgb, compare_region, load_device_screenshot

__all__ = ["Machine", "FirmwareFault", "Picture", "Image", "ImageError", "load_image", "KEY_NAMES",
           "STOCK_IMAGE", "BOOT_MS", "CACHE_DIR", "rgb565_to_rgb", "compare_region", "load_device_screenshot"]
