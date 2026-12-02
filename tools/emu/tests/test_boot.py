"""Start-up: the stock image boots and draws its scope screen; a patched build with nothing pressed
draws the same; a state loaded from the cache is the state a boot gives; the quick picture push is
the bus writes it stands for.

    python -m unittest discover -s tools/emu/tests
"""
import os
import time
import unittest

import emu_support as S
from tools.emu import Machine, Picture
from tools.emu import firmware as F

MATRIX = (0x09C2, 0x00C1, 0x3FE2, 0xB7F9, 0x07E8, 0x2DE9, 0xFA69, 0x12E4, 0x0121, 0x1C67, 0xCFED, 0x7FF6, 0x9FF3)


def state_differences(a, b):
    sa, sb = a.snapshot(), b.snapshot()
    return [k for k in sa if sa[k] != sb[k]]


class StockImage(unittest.TestCase):
    def test_boots_and_renders_its_scope_screen(self):
        m, _ = S.machine("stock")
        self.assertFalse(m.image.patched)
        self.assertFalse(m.image.has_decode_node)
        self.assertGreaterEqual(m.ms, 12000)
        self.assertEqual(m.fw_ms, m.ms)                         # the firmware's own tick counter
        self.assertEqual(m.mode, 0)                             # oscilloscope
        self.assertGreater(m.fpga.frames, 100)                  # one picture per main-loop pass
        self.assertEqual(m.fpga.partial, 0)
        self.assertEqual(m.fpga.unknown, set())                 # no FPGA register outside the model
        self.assertEqual(m.notes, [])
        self.assertTrue(m.fpga.palette_written)
        p = m.screenshot()
        self.assertEqual(p.palette565, tuple(m.fpga.w[0xC0:0xCD]))
        self.assertEqual(p.fb, m.rd(F.FB, F.FB_SIZE))           # what was pushed is what the buffer holds
        # status bar and channel bar are drawn solid, the plot is left to the FPGA but for the markers
        self.assertTrue(all(p.pixel(x, y) for y in range(0, 18) for x in range(320)))
        self.assertTrue(all(p.pixel(x, y) for y in range(222, 240) for x in range(320)))
        plot = sum(1 for y in range(20, 220) for x in range(11, 311) if p.pixel(x, y) == 0)
        self.assertGreater(plot, 59000)
        self.assertEqual(len(p.indices), 76800)
        self.assertEqual(len(p.rgb), 230400)
        reply = m.scpi("*IDN?")
        self.assertTrue(reply.startswith("OWON,HDS2202S,") and reply.endswith(",V2.5.1\n"), reply)
        self.assertEqual(m.scpi(":TRIGger:STATus?"), "AUTo\n")

    def test_stock_screen_is_what_the_device_shows(self):
        """The stock image with the scope's settings, Hori key, Menu Time over: the device screenshot of
        that state exists (taken with build 2a, whose list had closed by then, in theme Matrix). The
        stock firmware knows no theme, so its indices are coloured with the Matrix palette here."""
        shot = os.path.join(S.SHOTS["step2a"], "09_after_menu_time.png")
        S.need(shot)
        m, _ = S.machine("stock")
        for cmd in S.DEVICE_SETUP[1:]:
            m.scpi(cmd)
        m.wait_ms(1500)
        S.steps(m, ["k7", "w11000"])
        c = S.Comparison(Picture(m.screenshot().fb, MATRIX), shot)
        self.assertEqual(len(c.opaque), 0, c.line("stock"))
        self.assertEqual(c.transparent - S.FPGA_COLOURS, set())


class PatchedAgainstStock(unittest.TestCase):
    """With nothing pressed the patch draws nothing: no list, no result text, no status line (its
    overlay_flush then only calls the stock flush). So the whole UI layer must be the stock one."""

    def test_same_picture_with_nothing_pressed(self):
        stock, _ = S.machine("stock")
        want = stock.screenshot()
        for name in ("step1d", "step2a", "step2b"):
            m, _ = S.machine(name)
            self.assertTrue(m.image.patched and m.image.has_decode_node, name)
            got = m.screenshot()
            diff = sum(1 for a, b in zip(got.indices, want.indices) if a != b)
            self.assertEqual(diff, 0, f"{name}: {diff} pixels differ from stock")
            self.assertEqual(got.palette565, want.palette565, name)
            self.assertEqual(m.ms, stock.ms, name)

    def test_patch_sets_itself_up_after_ten_seconds(self):
        m, _ = S.machine("step2b")
        self.assertTrue(m.patch_ready)                          # decode_task: FW_MS >= 10000
        early = Machine(S.PACKAGES["step2b"], boot_ms=5000)
        self.assertFalse(early.patch_ready)
        early.wait_ms(6000)
        self.assertTrue(early.patch_ready)

    def test_same_picture_after_keys_the_patch_leaves_alone(self):
        stock, _ = S.machine("stock")
        m, _ = S.machine("step2b")
        for x in (stock, m):
            S.steps(x, ["k18", "w300"])                          # Run/Stop goes to the stock handler
        self.assertEqual(stock.scpi(":TRIGger:STATus?"), "STOP\n")
        self.assertEqual(m.screenshot().indices, stock.screenshot().indices)

    def test_trigger_key_differs_only_where_list_and_stock_menu_are(self):
        """Trigger key: the patch draws its list in the panel region; stock draws its soft-key bar at the
        bottom (and moves the channel bar up). Above the stock bar, outside the panel, both are equal
        but for the arrow legend popup of the stock firmware, which the patch takes off."""
        stock, _ = S.machine("stock")
        m, _ = S.machine("step2b")
        for x in (stock, m):
            S.steps(x, ["k17"])
        a, b = m.screenshot(), stock.screenshot()
        x0, y0, x1, y1 = S.PANEL
        in_panel = sum(1 for y in range(y0, y1 + 1) for x in range(x0, x1 + 1) if a.pixel(x, y) != b.pixel(x, y))
        self.assertGreater(in_panel, 5000)                      # the list is there
        self.assertTrue(all(a.pixel(x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)))
        self.assertEqual(sum(1 for y in range(0, 18) for x in range(320) if a.pixel(x, y) != b.pixel(x, y)), 0)


class CacheAndFlush(unittest.TestCase):
    def test_cached_state_is_the_booted_state(self):
        t0 = time.time()
        cold = Machine(S.PACKAGES["step2b"], cache=False)
        t_cold = time.time() - t0
        self.assertFalse(cold.from_cache)
        Machine(S.PACKAGES["step2b"])                           # makes sure the cache file exists
        t0 = time.time()
        warm = Machine(S.PACKAGES["step2b"])
        t_warm = time.time() - t0
        self.assertTrue(warm.from_cache)
        self.assertTrue(os.path.exists(warm.cache_path(12000)))
        self.assertEqual(state_differences(cold, warm), [])
        for m in (cold, warm):
            S.steps(m, [17, "k12", ":DECode THEme 2", "w400"])
        self.assertEqual(state_differences(cold, warm), [])
        self.assertLess(t_cold, 120)
        self.assertLess(t_warm, t_cold)
        print(f"\n  boot from the reset vector {t_cold:.1f} s, from the cache {t_warm:.2f} s", file=S.sys.stderr)

    def test_quick_flush_is_the_bus_writes(self):
        """fast_flush (default) applies the stock flush() at once; without it every one of the 19200
        halfwords goes over the emulated bus. Same machine state either way, bus-write count included."""
        m, _ = S.machine("step2b")
        self.assertTrue(m.image.stock_flush and m.fast_flush)
        slow = Machine(S.PACKAGES["step2b"], cache=False, fast_flush=False)
        self.assertFalse(slow.fast_flush)
        self.assertEqual(state_differences(m, slow), [])
        for x in (m, slow):
            S.steps(x, [15, 14, "w300"])
        self.assertEqual(state_differences(m, slow), [])
        self.assertEqual(m.fpga.writes, slow.fpga.writes)


if __name__ == "__main__":
    unittest.main()
