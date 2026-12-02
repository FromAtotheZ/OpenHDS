"""A firmware fault must be told clearly: what, the PC, the calls that led there.

    python -m unittest discover -s tools/emu/tests
"""
import io
import unittest

import emu_support as S
from tools.emu import FirmwareFault, Image, Machine
from tools.emu import firmware as F


class Faults(unittest.TestCase):
    def test_jump_to_zero(self):
        """`:MEAS?` on the stock firmware: a query on a branch node calls a NULL handler
        (analysis/device/scpi.md 1.7) - a HardFault on the scope."""
        m, _ = S.machine("stock")
        with self.assertRaises(FirmwareFault) as cm:
            m.scpi(":MEAS?")
        e = cm.exception
        self.assertEqual(e.kind, "fault")
        self.assertEqual(e.pc, 0)
        self.assertIn("instruction fetch", e.report)
        self.assertIn("0x00000000", e.report)
        self.assertIn("FUN_08019f80", e.report)                 # lr: the SCPI dispatcher
        self.assertIn("main+", e.report)                        # ... called from the main loop
        self.assertIn("12014 ms", e.report)
        self.assertEqual(str(e), e.report)

    def test_last_calls_with_trace(self):
        m = Machine(S.PACKAGES["stock"], trace=True)
        with self.assertRaises(FirmwareFault) as cm:
            m.scpi(":MEAS?")
        self.assertIn("calls (oldest first)", cm.exception.report)
        self.assertGreater(len(m.calls), 20)
        targets = [m.symbol(to) for to, ret, sp in m.calls]
        self.assertIn("FUN_0801fef8", targets)                  # the node-name matcher, called by the tree walk

    def test_fault_handler_reached(self):
        m, _ = S.machine("stock")
        with self.assertRaises(FirmwareFault) as cm:
            m.irq(m.image.vector(3))                            # the HardFault handler (`b .`)
        self.assertEqual(cm.exception.kind, "handler")
        self.assertIn("HardFault", cm.exception.report)

    def test_bad_write(self):
        m, _ = S.machine("stock")
        with self.assertRaises(FirmwareFault) as cm:
            m.irq(0x0801566C, (0x1000, 0))                      # fpga_write beyond the FPGA's address space
        self.assertIn("write of 2 bytes at 0x80000000", cm.exception.report)

    def test_watchdog(self):
        """An image whose main loop never comes round: the emulator feeds it ticks after guard_seconds and
        the watchdog's deadline (19.2 s of firmware time) ends it."""
        S.need(S.STOCK)
        data = bytearray(F.read_file(S.STOCK))
        at = F.MAIN_LOOP + 4 - F.BASE
        data[at:at + 2] = b"\xfe\xe7"                           # b . after the watchdog reload
        log = io.StringIO()
        with self.assertRaises(FirmwareFault) as cm:
            Machine(Image(bytes(data), "hang.bin"), cache=False, guard_seconds=1.0, log=log)
        e = cm.exception
        self.assertEqual(e.kind, "watchdog")
        self.assertEqual(e.pc, F.MAIN_LOOP + 4)
        self.assertIn("main+", e.report)
        self.assertIn("taken for a wait on the tick", log.getvalue())

    def test_restart_through_the_bootloader(self):
        m, _ = S.machine("step2b")
        with self.assertRaises(FirmwareFault) as cm:
            m.scpi(":DECode REBOOT")
            m.wait_ms(1000)
        self.assertEqual(cm.exception.kind, "bootloader")
        self.assertLess(cm.exception.pc, F.BASE)

    def test_power_off(self):
        m, _ = S.machine("stock")
        m.gpio.ext[("A", 0)] = 1                                # the power key, held
        with self.assertRaises(FirmwareFault) as cm:
            m.wait_ms(5000)
        self.assertEqual(cm.exception.kind, "power-off")
        m.gpio.ext[("A", 0)] = 0

    def test_not_v251(self):
        from tools.emu import ImageError
        with self.assertRaises(ImageError):
            Image(b"\0" * 1000, "x.bin").check()
        data = bytearray(F.read_file(S.STOCK))
        data[F.MAIN_LOOP - F.BASE] ^= 0xFF
        with self.assertRaises(ImageError):
            Image(bytes(data), "y.bin").check()


if __name__ == "__main__":
    unittest.main()
