"""The point of the emulator is trust: screens of the two builds that were on the real scope,
reproduced in emulation from the same key presses and compared pixel by pixel with the screenshots
taken from the scope by FPGA read-back (analysis/step2a_dev, analysis/step2b_dev; the keys are in
analysis/ui_menu_ledger.md, "Step 2a on the device" / "Step 2b on the device", and in the file names).

A device screenshot is the composed screen: the MCU's UI layer over the FPGA's grid and traces. The
emulator has the UI layer only, so three things are checked for every screen:
  1. the list panel region (Side layout, x 140..313, y 22..186): every pixel, after the emulated colour
     indices have gone through the palette the firmware wrote and the RGB565 conversion of the
     screenshots. A list covers the region completely, so nothing of the FPGA shows there.
  2. every pixel of the whole screen that the emulated UI layer draws (index != 0): equal to the device.
  3. every pixel the emulated UI layer leaves transparent: on the device it shows nothing but the FPGA's
     own colours (black, frame, grid dots, CH1 trace, reference trace) - so the UI layer has the same
     shape as on the device.

What has to be right for a screen to match: the settings (emu_support.DEVICE_SETUP), which channel is
selected and what the arrows last belonged to (they decide which box of the bottom bar is
highlighted), and the time since the last key (the trigger level line stays 1 s, a stock popup 3 s,
a measurement read-out is filled in after about 0.6 s). The steps below say where that matters.

    python -m unittest discover -s tools/emu/tests            (the table of numbers goes to stderr)
"""
import os
import sys
import unittest

import emu_support as S

D4, D5, D6 = [12] * 4, [12] * 5, [12] * 6
# Step 2b, the Measure list as the scripts went through it: panel on, off, Items CH1 open
ITEMS = [15, 14, 13, 12, 14]
# ... Frequency on, Back, up, panel on; the stock firmware fills the read-out in within 0.6 s
PANEL_ON = ITEMS + [14, 8, 11, 14, "w800"]
CURSOR = PANEL_ON + [12, 12, 12, 14]            # Cursor = CH1 voltage
# Before step2b_dev/12 the scripts had been through the cursor rows, which hands the arrows to the
# cursors (stock focus byte 2): then no channel box of the bottom bar is highlighted. Measure,
# down x3, right (Cursor = CH1 voltage), left (None again), Back.
CURSOR_VISIT = [15, 12, 12, 12, 14, 13, 8]
# Before step2b_dev/20 the CH key had been used twice (step2b_dev/16, 17): CH1 is the selected channel
# and the arrows are the channel's. CH, CH, Back.
CH1_SELECTED = [6, 6, 8]
REFS = CH1_SELECTED + [10] + D5 + [14]          # Save > References
SAVED_R1 = REFS + [12, 12, 14, "w4000"]         # ... Save reference; its popup "Sucess" (3 s) gone

# (build, screenshot, steps, the panel region is covered by a list, a reference trace is on screen)
SCREENS = [
    ("step2a", "01_trigger_list", [17], True, False),
    ("step2a", "02_trigger_slope_row", [17, 14, 14, 13, 13, 12, 12, 12, 14, 14, "w1200"], True, False),
    ("step2a", "03_trigger_closed", [17, 17], False, False),               # stock popup "Channel 2 is off"
    ("step2a", "04_channel_list", [6], True, False),                       # CH2, off: greyed rows
    ("step2a", "05_channel_ch2", [6, 6, 12], True, False),                 # CH key again: CH1
    ("step2a", "06_hori_list", [7], True, False),
    ("step2a", "07_hori_depth_grey_stopped", [18, 7] + D4 + [14, "w3000"], True, False),    # Stop; depth refused
    ("step2a", "08_after_soft_keys", [7] + D4 + [1, 2, 3, 4, "w3000"], True, False),
    ("step2a", "09_after_menu_time", [7, "w11000"], False, False),         # Menu Time (10 s) closes the list
    ("step2b", "01_measure", [15], True, False),
    ("step2b", "02_measure_panel_on", [15, 14], True, False),
    ("step2b", "03_items_ch1", ITEMS, True, False),
    ("step2b", "04_items_ch1_freq_on", ITEMS + [14], True, False),
    ("step2b", "05_measure_after_items", ITEMS + [14, 8], True, False),
    ("step2b", "06_panel_with_item", PANEL_ON, True, False),               # stock read-out "F=  ?" under the plot
    ("step2b", "07_cursor_type", CURSOR, True, False),                     # read-outs 13.68 V, label "AB"
    ("step2b", "08_cursor_a_moved", CURSOR + [12, 12, 14], True, False),
    ("step2b", "09_cursor_after_close_up", CURSOR + [12, 12, 14, 15, 11], False, False),
    ("step2b", "12_save", CURSOR_VISIT + [10], True, False),
    ("step2b", "13_decode_bar", CURSOR_VISIT + [10, 14], False, False),    # the Decode soft-key bar
    ("step2b", "15_force_while_stopped", [18, 17] + D6 + [14], True, False),    # notice "Not while stopped"
    ("step2b", "16_channel_list", [6], True, False),                       # notice "CH2 off - CH key: CH1"
    ("step2b", "17_channel_other", [6, 6], True, False),
    ("step2b", "20_references", REFS, True, False),
    ("step2b", "21_reference_saved", REFS + [12, 12, 14, "w300"], False, True),     # stock popup "Sucess", label R1
    ("step2b", "22_r1_shown", SAVED_R1 + [10] + D5 + [14, 12, 12, 12, 13], True, False),    # (the file shows R1 off)
    ("step2b", "23_r1_hidden", SAVED_R1 + [10] + D5 + [14, 12, 12, 12, 13, 14], True, True),    # (... and R1 on)
    ("step2b", "24_save_setup_row", SAVED_R1 + [10] + [12] * 7, True, True),
    ("step2b", "25_setup_saved", SAVED_R1 + [10] + [12] * 7 + [14, "w300"], False, True),   # setup file written
    ("step2b", "34_references_show_r1", SAVED_R1 + [10] + D5 + [14, 12, 12, 12, 13, 14], True, True),
]
_lines = []


def tearDownModule():
    if _lines:
        print("\nemulated screen against the device screenshot (theme Matrix, the device's settings):", file=sys.stderr)
        for line in _lines:
            print("  " + line, file=sys.stderr)


class DeviceScreens(unittest.TestCase):
    pass


def _make(build, shot, seq, is_list, reference):
    def test(self):
        path = os.path.join(S.SHOTS[build], shot + ".png")
        S.need(path)
        m, _ = S.machine(build, device=True)
        S.steps(m, seq)
        c = S.Comparison(m.screenshot(), path)
        _lines.append(c.line(f"{build}/{shot}", is_list))
        if is_list:
            self.assertEqual(len(c.panel), 0, f"panel region differs: {c.panel[:5]}")
        self.assertEqual(len(c.opaque), 0, f"UI pixels differ at {S.Comparison.box(c.opaque)}: {c.opaque[:5]}")
        self.assertGreater(c.n_opaque, 15000)
        fpga = S.FPGA_COLOURS | ({S.REFERENCE_COLOUR} if reference else set())
        self.assertEqual(c.transparent - fpga, set(), "the device shows UI colours where the emulated UI layer is transparent")
        self.assertEqual(S.REFERENCE_COLOUR in c.transparent, reference)
        self.assertEqual(m.fpga.w[0x75] & 1, int(reference))   # "references shown", bit 0 = R1
        self.assertEqual(m.fpga.unknown, set())
    return test


for _build, _shot, _seq, _is_list, _ref in SCREENS:
    setattr(DeviceScreens, f"test_{_build}_{_shot}", _make(_build, _shot, _seq, _is_list, _ref))


class ComparisonCanFail(unittest.TestCase):
    """The control: the same comparison on things that are not the same."""

    def test_another_screen_another_theme_another_setting(self):
        shot = os.path.join(S.SHOTS["step2a"], "01_trigger_list.png")
        S.need(shot)
        m, snap = S.machine("step2a", device=True)
        S.steps(m, [7])                                         # the Horizontal list against the Trigger list
        self.assertGreater(len(S.Comparison(m.screenshot(), shot).panel), 1000)
        m.restore(snap)
        S.steps(m, [":DECode THEme 0", 17])                     # the right list in the stock colours: the
        self.assertGreater(len(S.Comparison(m.screenshot(), shot).panel), 2000)     # frame, title and selection differ
        m.restore(snap)
        S.steps(m, [":TRIGger:SINGle:EDGe:LEVel 3.7V", "w1500", 17])    # one step of the level: 3.68 V
        c = S.Comparison(m.screenshot(), shot)
        self.assertTrue(0 < len(c.panel) < 100, len(c.panel))  # a few pixels of one digit
        self.assertTrue(all(270 <= d[0] <= 313 and 40 <= d[1] <= 56 for d in c.panel), S.Comparison.box(c.panel))
        m.restore(snap)
        S.steps(m, [17, 12])                                    # one row further down
        self.assertGreater(len(S.Comparison(m.screenshot(), shot).panel), 500)


class Palette(unittest.TestCase):
    """Indices 3..15 take their colour from FPGA registers 0xC0..0xCC as the firmware last wrote them."""
    STOCK = (0x3A0C, 0x10A3, 0xFF20, 0x6E3E, 0x07E0, 0xCE9B, 0xF8E0, 0x4A69, 0x2187, 0x7431, 0xFBE4, 0x17DE, 0xB9F7)
    MATRIX = (0x09C2, 0x00C1, 0x3FE2, 0xB7F9, 0x07E8, 0x2DE9, 0xFA69, 0x12E4, 0x0121, 0x1C67, 0xCFED, 0x7FF6, 0x9FF3)

    def test_theme_command_changes_the_png_colours(self):
        m, _ = S.machine("step2b")
        before = m.screenshot()
        self.assertEqual(before.palette565, self.STOCK)                 # fw/theme.c row 0 = FUN_0802FD38
        m.scpi(":DECode THEme 1")
        after = m.screenshot()
        self.assertEqual(after.palette565, self.MATRIX)                 # fw/theme.c row 1
        self.assertEqual(before.indices, after.indices)                 # same picture, other colours
        self.assertNotEqual(before.rgb, after.rgb)
        self.assertEqual(after.colours[1], (248, 252, 248))             # white as the read-back shows it
        self.assertEqual(after.colours[2], (0, 0, 0))
        self.assertEqual(after.colours[5], (56, 252, 16))               # 0x3FE2
        m.scpi(":DECode THEme 0")
        self.assertEqual(m.screenshot().palette565, self.STOCK)


if __name__ == "__main__":
    unittest.main()
