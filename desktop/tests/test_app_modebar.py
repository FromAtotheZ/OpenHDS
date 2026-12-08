"""The mode strip's layout (the user's screenshots 2026-12-07): a long note - "The switch to oscilloscope mode failed:
..." - was one unwrapped line beside the text, which squeezed the text into a column a word wide and made the strip half
the window tall. The note goes under the text and wraps there."""
import unittest

import app_helpers as ah

from scopeapp import instmode
from scopeapp.views.modebar import ModeBar

TEXT = ("The scope is in oscilloscope mode. Its multimeter answers only in multimeter mode, so nothing is read or set "
        "from this panel now; the numbers, the trend and the log below are what was taken before.")
NOTE = ("The switch to oscilloscope mode failed: :MODe OSC was sent once; no answer to the read-back :MODe?; the scope "
        "does not answer *IDN? either")


class Layout(unittest.TestCase):
    def setUp(self):
        ah.qapp()
        self.bar = ModeBar()
        self.addCleanup(self.bar.close)

    def laid_out(self, width):
        self.bar.resize(width, 60)
        self.bar.show()
        ah.pump_for(0.05)
        self.bar.resize(width, self.bar.heightForWidth(width) if self.bar.hasHeightForWidth() else self.bar.sizeHint().height())
        ah.pump_for(0.05)

    def test_a_long_note_does_not_squeeze_the_text(self):
        self.bar.set_state(instmode.OSC, False, TEXT, instmode.DMM, note=NOTE, note_ok=False)
        self.laid_out(1500)
        self.assertGreater(self.bar.text.width(), 600, "the text was squeezed")
        self.assertLess(self.bar.minimumSizeHint().height(), 140, "the strip grew tall")
        self.assertGreater(self.bar.note.width(), 600, "the note was squeezed")

    def test_without_a_note_it_stays_one_line_high(self):
        self.bar.set_state(instmode.OSC, True, "The scope is in oscilloscope mode.", None)
        self.laid_out(1500)
        self.assertLess(self.bar.minimumSizeHint().height(), 70)


if __name__ == "__main__":
    unittest.main()
