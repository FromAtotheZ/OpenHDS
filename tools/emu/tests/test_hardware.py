"""The hardware stubs, each through the firmware's own code: key matrix, acquisition state, multimeter
chip, drive, USB endpoints, FPGA registers the model does not know.

    python -m unittest discover -s tools/emu/tests
"""
import io
import struct
import unittest

import emu_support as S
from tools.emu import Machine
from tools.emu import firmware as F

KEY_TABLE = 0x200004C8                  # the firmware's raw scan value per key code (initialised data)
FPGA_READ, FPGA_WRITE = 0x080155EA, 0x0801561A
DMM_VALUE, DMM_FUNC = 0x20002ABE, 0x20001944


class Keys(unittest.TestCase):
    def test_matrix_gives_the_raw_codes_of_the_firmware_table(self):
        """Every key held down on the emulated wires, one SysTick scan (every 20 ms): the raw value the
        firmware's scan stores is the one its own table has for that key - the two chords too."""
        m, _ = S.machine("stock")
        for key in range(1, 21):
            m.gpio.keys = {key}
            m.advance(25)
            self.assertEqual(m.rd32(F.KEY_RAW), m.rd16(KEY_TABLE + 2 * key), f"key {key}")
        m.gpio.keys = set()
        m.advance(25)
        self.assertEqual(m.rd32(F.KEY_RAW), 0x3FF)

    def test_panel_key_and_remote_key_open_the_same_list(self):
        m, snap = S.machine("step2b")
        plain = m.screenshot().fb
        m.key(17)
        panel = m.screenshot().fb
        m.restore(snap)
        m.inject_key(17)                                        # :DECode KEY 17
        self.assertEqual(m.screenshot().fb, panel)
        m.restore(snap)
        m.inject_key(17, via="keyset")                          # :PRACTISE:KEYSET 17
        self.assertEqual(m.screenshot().fb, panel)
        self.assertNotEqual(panel, plain)

    def test_stock_image_takes_keyset(self):
        m, snap = S.machine("stock")
        m.key(15)
        panel = m.screenshot().fb
        m.restore(snap)
        m.inject_key(15)                                        # no :DECode node: :PRACTISE:KEYSET
        self.assertEqual(m.screenshot().fb, panel)
        self.assertEqual(m.rd8(0x2000279A), 1)                  # the stock menu bar is showing

    def test_arrow_steps_once_per_short_press(self):
        m, _ = S.machine("step2b")
        m.key(17)                                               # Trigger list, row 1
        before = m.screenshot().fb
        m.key(12)                                               # down
        one = m.screenshot().fb
        m.key(11)                                               # up
        self.assertNotEqual(one, before)
        self.assertEqual(m.screenshot().fb, before)

    def test_back_held_at_switch_on_gives_safe_mode(self):
        m = Machine(S.PACKAGES["step2b"], boot=False)
        m.gpio.keys.add(8)
        m.boot(3000, cache=False)
        m.gpio.keys.clear()
        m.wait_ms(9000)
        self.assertEqual(m.rd32(F.PATCH_STATE), 0x5AFE5AFE)     # MAGIC_SAFE (fw/decode_ui.c)
        self.assertIn("safe mode", m.scpi(":DECode?"))
        m.key(17)                                               # the stock Trigger menu, not our list
        self.assertEqual(m.rd8(0x2000279A), 1)


class Acquisition(unittest.TestCase):
    def test_running_stopped_and_trigger_states(self):
        m, _ = S.machine("stock")
        status = lambda: m.scpi(":TRIGger:STATus?").strip()
        self.assertEqual(status(), "AUTo")                      # running, nothing triggers
        running = m.screenshot()
        m.key(18)                                               # Run/Stop: FPGA 0x2D = 1, 0x3E reads 1
        self.assertEqual(m.fpga.w[0x2D], 1)
        self.assertEqual(m.rd32(F.STOPPED), 1)
        self.assertEqual(status(), "STOP")
        stopped = m.screenshot()
        box = lambda p: p.region(0, 0, 60, 17)                  # the status box, top left
        self.assertNotEqual(box(running), box(stopped))
        self.assertEqual(running.region(100, 30, 300, 200), stopped.region(100, 30, 300, 200))
        m.key(18)
        self.assertEqual(status(), "AUTo")
        self.assertEqual(box(m.screenshot()), box(running))
        m.fpga.trigger = True                                   # a signal that triggers: 0x3C reads 3
        m.wait_ms(200)
        self.assertEqual(status(), "TRIG")
        m.scpi(":TRIGger:SWEep SINGle")                         # the single shot is taken at once
        m.wait_ms(300)
        self.assertEqual(status(), "STOP")
        m.fpga.trigger = False
        m.scpi(":TRIGger:SWEep SINGle")                         # armed, waits
        m.wait_ms(300)
        self.assertEqual(status(), "READy")
        m.scpi(":TRIGger:SWEep NORMal")
        m.wait_ms(300)
        self.assertEqual(status(), "READy")
        self.assertEqual(m.fpga.unknown, set())

    def test_auto_key_and_slow_time_base_do_not_hang(self):
        m, _ = S.machine("stock")
        m.key(16)                                               # Autoset: waits on the trigger status
        m.wait_ms(3000)
        m.scpi(":HORizontal:SCALe 200ms")                       # roll mode: reads "samples so far"
        m.wait_ms(1000)
        self.assertEqual(m.scpi(":TRIGger:STATus?"), "SCAN\n")
        self.assertEqual(m.fpga.w[0x26], 1)
        self.assertEqual(m.notes, [])


class Multimeter(unittest.TestCase):
    def test_reading_of_the_chip_model_is_shown(self):
        m, _ = S.machine("step2b")
        scope = m.screenshot().fb
        m.key(5)                                                # Mode: scope -> multimeter
        m.wait_ms(1500)
        self.assertEqual(m.mode, 2)
        self.assertEqual(m.dmm.commands[0], 0xEE)               # the start byte on USART1
        self.assertEqual(m.fpga.w[0xAA] & 1, 1)                 # DMM board power
        self.assertEqual(m.cstr(DMM_VALUE), "1.2340")           # 1.234 V DC from the chip model
        self.assertEqual(m.rd8(DMM_FUNC), 2)                    # DCV
        self.assertNotEqual(m.screenshot().fb, scope)
        m.key(5)                                                # generator
        m.wait_ms(1000)
        self.assertEqual(m.mode, 1)
        m.key(5)
        m.wait_ms(1000)
        self.assertEqual(m.mode, 0)


class Drive(unittest.TestCase):
    def test_empty_drive_is_formatted_and_defaults_are_loaded(self):
        m, _ = S.machine("stock")
        d = m.disk
        self.assertEqual(bytes(d[0x1FE:0x200]), b"\x55\xaa")                # MBR written by f_mkfs
        self.assertEqual(bytes(d[63 * 4096 + 3:63 * 4096 + 11]), b"MSDOS5.0")   # FAT12 boot sector at LBA 63
        root = bytes(d[65 * 4096:66 * 4096])
        self.assertEqual(root[:11], b"SYSTEM     ")                         # 1:/system
        self.assertEqual(m.scpi(":HORizontal:SCALe?"), "1e-03\n")           # factory default 1 ms/div
        self.assertEqual(m.scpi(":ACQuire:DEPMem?"), "4K\n")

    def test_save_reference_writes_its_file(self):
        m, _ = S.machine("step2b")
        self.assertNotIn(b"R1      BIN", bytes(m.disk))
        S.steps(m, [10] + [12] * 5 + [14, 12, 12, 14, "w1000"])             # Save > References > Save reference
        self.assertIn(b"R1      BIN", bytes(m.disk))                       # 1:/system/R1.bin
        self.assertEqual(m.rd32(0x20002914), 1)                             # FW_REF_VALID(0)


class Usb(unittest.TestCase):
    def test_commands_and_replies(self):
        m, _ = S.machine("step2b")
        self.assertEqual(m.scpi(":CH1:SCALe?"), "1e+00\n")
        self.assertEqual(m.scpi(":CH1:SCALe 2V"), "")
        self.assertEqual(m.scpi(":CH1:SCALe?"), "2e+00\n")
        self.assertEqual(m.scpi(":CH1:SCALe 5V\n:CH1:SCALe?\n"), "5e+00\n")     # two commands in one packet
        report = m.scpi(":DECode?")
        self.assertIn(" build=28873518\n", report)
        self.assertTrue(report.endswith("# end\n"))
        self.assertGreater(len(report), 64)                     # more than one IN packet
        with self.assertRaises(ValueError):
            m.usb_out(b"x" * 65)

    def test_snap_reads_back_the_composed_screen(self):
        """`:SNAP?` (our patch): the firmware reads the screen back through FPGA registers 0xA0..0xA5 and
        sends it over EP1 IN. The model answers with the UI layer over black."""
        m, _ = S.machine("step2b")
        S.steps(m, [":DECode THEme 3", 17])
        reply = m.scpi(":SNAP?", raw=True)
        self.assertEqual(struct.unpack_from("<I", reply)[0], 153600)
        self.assertEqual(list(struct.unpack_from("<76800H", reply, 4)), m.screenshot().rgb565())

    def test_host_is_seen(self):
        m, _ = S.machine("stock")
        self.assertEqual(m.rd8(0x200003DC), 1)                  # set by the USB interrupt (start of frame)


class EveryFrame(unittest.TestCase):
    """The FPGA model keeps every picture the firmware pushes, so a test can look at each frame, not
    only at the last one."""

    def frames(self, m, fn):
        seen, push = [], m.fpga.push

        def keep(picture):
            push(picture)
            seen.append(bytes(picture))
        m.fpga.push = keep
        try:
            fn()
        finally:
            del m.fpga.push
        return seen

    def test_a_list_opens_without_a_frame_of_the_stock_bar(self):
        """Trigger / CH / Hori / Measure / Save with our lists: the stock handler runs first and its
        soft-key bar is hidden again in the same call (analysis/ui_menu_ledger.md, step 2a). Every
        frame after the key is either the picture before it or the picture with the list."""
        m, snap = S.machine("step2b")
        for key in (17, 6, 7, 15, 10):
            m.restore(snap)
            before = m.screenshot().fb
            seen = self.frames(m, lambda: m.key(key))
            self.assertGreaterEqual(len(seen), 4)
            self.assertNotEqual(seen[-1], before)
            self.assertEqual(set(seen) - {before, seen[-1]}, set(), f"key {key}: a frame that is neither")
            self.assertEqual(m.rd8(0x2000279A), 0)              # the stock "menu visible" flag

    def test_usb_icon_does_not_blink(self):
        m, _ = S.machine("stock")
        box = m.screenshot().region(270, 0, 295, 18)            # the USB sign left of the battery
        seen = self.frames(m, lambda: m.run_pass(300))
        self.assertEqual(len(seen), 300)                        # one picture per pass
        for f in seen:
            self.assertEqual(S.Picture(f, m.fpga.palette).region(270, 0, 295, 18), box)


class Stack(unittest.TestCase):
    def test_high_water_mark(self):
        """paint_stack() / stack_used(): how deep the 1024-byte stock stack goes. The Auto key is the
        deepest stock path found so far (972 bytes when this was written)."""
        m, _ = S.machine("stock")
        m.paint_stack()
        m.wait_ms(300)
        idle = m.stack_used()
        self.assertTrue(300 < idle < 700, idle)
        m.paint_stack()
        S.steps(m, ["k16", "w3000"])
        auto = m.stack_used()
        self.assertTrue(idle < auto <= 1024, auto)
        print(f"  stack: idle {idle} bytes, Auto key {auto} bytes of 1024", file=S.sys.stderr)


class FpgaRegisters(unittest.TestCase):
    def test_unknown_register_is_logged_once(self):
        log = io.StringIO()
        m = Machine(S.PACKAGES["stock"], log=log)
        self.assertEqual(log.getvalue(), "")
        self.assertEqual(m.irq(FPGA_READ, (0x99,)), 0xFFFFFFFF)     # the firmware's fpga_read(0x99): 0xFFFF, signed
        m.irq(FPGA_READ, (0x99,))
        m.irq(FPGA_WRITE, (0x9A, 5))
        m.irq(FPGA_WRITE, (0x9A, 6))
        lines = log.getvalue().splitlines()
        self.assertEqual(len(lines), 2, lines)
        self.assertIn("0x99 read", lines[0])
        self.assertIn("0x9a written", lines[1])
        self.assertEqual(m.fpga.w[0x9A], 6)
        self.assertEqual(m.irq(FPGA_READ, (0x4A,)), 1)          # a wait register: ready


if __name__ == "__main__":
    unittest.main()
