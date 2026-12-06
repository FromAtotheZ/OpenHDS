"""Image.build_id: the patch's build number out of the image's text. Since step 47 the first ` build=` in an image
can be the capability line's (`# caps build=<N> model=...`), with more words behind the number."""
import importlib.util
import os
import unittest

# firmware.py alone, by its path: the tools.emu package would load the whole emulator, which needs unicorn (not on CI)
_spec = importlib.util.spec_from_file_location(
    "emu_firmware", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "firmware.py"))
_firmware = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_firmware)
Image = _firmware.Image


def build_id(data):
    image = Image.__new__(Image)                     # (only the bytes: no image check)
    image.data = data
    return image.build_id()


class BuildId(unittest.TestCase):
    def test_the_report_text(self):
        self.assertEqual(build_id(b"\0\0 build=29344263\n\0"), "29344263")

    def test_the_capability_line_first(self):
        self.assertEqual(build_id(b"# caps build=29349815 model=\0 glitch= build=29349815\n\0"), "29349815")

    def test_no_number(self):
        self.assertIsNone(build_id(b"stock text, build= and nothing behind it\0"))


if __name__ == "__main__":
    unittest.main()
