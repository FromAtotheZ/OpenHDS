"""From step 5a on the patched application fills its whole flash slot (0x70800 bytes, the stock one has 458684):
the loader must take such a package, by path, as `emu_screen.py --package` hands it over."""
import os
import unittest

import emu_support as es

PACKAGE = os.path.join(es.ROOT, "fw", "build", "step5a", "Scope.upp")


@unittest.skipUnless(os.path.isfile(PACKAGE), "fw/build/step5a/Scope.upp is not there")
class LongApplication(unittest.TestCase):
    def test_a_package_whose_application_fills_the_slot_loads_by_path(self):
        img = es.F.load_image(PACKAGE)
        self.assertEqual(len(img.data), 0x70800)
        img.check()

    def test_an_image_longer_than_the_slot_is_refused(self):
        img = es.F.Image(es.F.load_image(PACKAGE).data + b"\0\0\0\0", "too long")
        with self.assertRaises(es.F.ImageError):
            img.check()
