"""`:MEMory? F <start> <count>`, the flash read (fw/decode_ui.c flash_send, step 49; builds from 29354375 on, named in
`:DECode? C` from 29359584 on): a framed reply of `count` bytes of the scope's 512 KB internal flash from byte `start`,
the length 0 for anything else and in safe mode. Only the app's own backup asks it: the table builds it for
build_flash_read alone, so the typed line and the SCPI bridge cannot. The link's read_flash() reads the whole flash
twice and compares. Every flash image here is the simulator's made-up pattern."""
import os
import struct
import threading
import time
import unittest

import helpers  # noqa: F401  (puts desktop/ on the import path)
from helpers import WAIT, LinkCase

from scopelink import SimScope, gate, table
from scopelink import sim as sim_module
from scopelink.errors import BadArgument, Cancelled, FlashError, FrameError, GateError, LinkLost, NotAvailable
from scopelink.link import Firmware, Identity, flash_refusal
from scopelink.parsers import parse_caps
from scopelink.table import Reply

os.environ["SCOPEAPP_FORBID_REAL"] = "1"

SIZE, PIECE = 0x80000, 32768


class TableAndGate(unittest.TestCase):
    def test_the_constants(self):
        self.assertEqual((table.FLASH_BUILD, table.FLASH_CAPS_BUILD), (29354375, 29359584))
        self.assertEqual((table.FLASH_SIZE, table.FLASH_PIECE), (SIZE, PIECE))

    def test_one_piece_of_the_backup(self):
        command = table.build_flash_read(0, PIECE)
        self.assertEqual(command.data, b":MEMory? F 0 32768")
        self.assertEqual((command.kind, command.arg, command.entry.path), (table.QUERY, "F 0 32768", ":MEMory"))
        self.assertEqual(gate.check(command.data), (":MEMory", "query", "F 0 32768"))
        self.assertIsNone(gate.denied(command.data))
        self.assertEqual(table.build_flash_read(491520).data, b":MEMory? F 491520 32768")    # count: a piece by default
        self.assertEqual(table.build_flash_read(524287, 1).data, b":MEMory? F 524287 1")

    def test_its_reply_is_framed_and_it_reads_in_any_mode(self):
        """The length then that many bytes, or the length 0 (refused); no `stopped` precondition as for `:MEMory?`."""
        command = table.build_flash_read(32768, 100)
        entry = command.entry
        self.assertEqual(entry.reply, Reply.FRAMED)
        self.assertEqual(entry.lengths, (0, 100))
        self.assertEqual(command.requires, ())
        self.assertEqual(table.build_query(":MEMory").requires, (("run", "STOP"),))       # the samples: as before
        self.assertEqual(command.needs, table.PATCH)                                      # not in safe mode
        self.assertGreaterEqual(entry.timeout, table.framed_timeout(100))
        self.assertGreaterEqual(table.build_flash_read(0).entry.timeout, table.framed_timeout(PIECE))
        self.assertFalse(command.caution)
        self.assertIsNone(command.merge_key)

    def test_every_piece_of_the_backup_passes_the_gate(self):
        for start in range(0, SIZE, PIECE):
            data = table.build_flash_read(start).data
            self.assertLessEqual(len(data), gate.MAX_LEN)
            self.assertEqual(gate.check(data), (":MEMory", "query", f"F {start} {PIECE}"))

    def test_what_is_no_piece_of_the_flash_is_not_built(self):
        for start, count in ((0, 0), (0, PIECE + 1), (-1, 100), (SIZE, 1), (SIZE - PIECE + 1, PIECE), (1.5, 100),
                             (0, 1.0), (True, 100), (0, True), ("0", "100"), (None, 100), (0, None), (10 ** 6, 1)):
            with self.assertRaises(BadArgument, msg=(start, count)):
                table.build_flash_read(start, count)

    def test_the_typed_line_and_the_bridge_cannot_build_it(self):
        """build_query, which the typed line, the bridge and Link.query use, never takes the text: only
        build_flash_read makes it."""
        for text in ("F", "F 0 100", "F 0 32768", "F 0"):
            with self.assertRaises(BadArgument, msg=text):
                table.build_query(":MEMory", text)
        self.assertEqual(table.TABLE[":MEMory"].query_args, ())
        self.assertEqual(table.query_arguments(table.TABLE[":MEMory"]), [None])

    def test_the_gate_takes_the_one_form_and_nothing_near_it(self):
        for data in (b":MEMory? F", b":MEMory? F 0", b":MEMory? F 0 0", b":MEMory? F 0 32769", b":MEMory? F 524288 1",
                     b":MEMory? F 491521 32768", b":MEMory? f 0 100", b":MEMory? F 00 100", b":MEMory? F 0 0100",
                     b":MEMory? F -1 100", b":MEMory? F +0 100", b":MEMory? F 0  100", b":MEMory?  F 0 100",
                     b":MEMory? F 0 100 ", b":MEMory? F 0 100 1", b":MEMory? F 0 1e3", b":MEMory? F 0 100#",
                     b":MEMory? F 0 100;*RST", b":MEMory? F 1000000 1", b":MEMory? FF 0 100", b":MEMory? W 0 100",
                     b":MEMory? F 0x10 100", b":MEMory? F 0.5 100", b":MEMory F 0 100", b":MEMory? F 0 100?",
                     b":DECode? F 0 100", b":SNAP? F 0 100", b":CH1:SCALe? F 0 100", b"*IDN? F 0 100",
                     b":MEMORY? F 0 100", b":MEM? F 0 100", b":MEMory:F? 0 100"):
            with self.assertRaises(GateError, msg=repr(data)):
                gate.check(data)

    def test_the_lexical_stage_takes_a_letter_and_two_numbers_and_the_table_decides(self):
        self.assertEqual(gate.lexical(b":MEMory? F 0 32768"), (":MEMory", "query", "F 0 32768"))
        self.assertEqual(gate.lexical(b":CH1:SCALe? F 0 100"), (":CH1:SCALe", "query", "F 0 100"))   # (the table refuses)
        for data in (b":MEMory? F 0", b":MEMory? F 0 1 2", b":MEMory? M 1", b":MEMory? F 1234567 1", b":MEMory? F 0 123456",
                     b":MEMory? F -1 1", b":MEMory? F 0 1 ", b":MEMory? F  0 1"):
            with self.assertRaises(GateError, msg=repr(data)):
                gate.lexical(data)

    def test_no_other_command_came_with_it(self):
        """The one form behind `:MEMory?` that only the app builds; the setter keeps its four words."""
        own = [path for path, e in table.TABLE.items() if e.app_query is not None]
        self.assertEqual(own, [":MEMory"])
        self.assertEqual(table.TABLE[":MEMory"].arg.choices, ("CH1", "CH2", "DIFF", "BOTH"))
        for word in ("F 0 100", "F"):
            with self.assertRaises(BadArgument):
                table.build_set(":MEMory", word)


def frame(sim, text):
    """What the simulated scope sends for `:MEMory? <text>`: (announced length, the bytes after it)."""
    sim.feed(f":MEMory? {text}".encode("ascii"))
    reply = sim.take()
    return struct.unpack_from("<I", reply)[0], reply[4:]


class Simulator(unittest.TestCase):
    def test_the_constants_agree_with_the_table(self):
        """The simulator keeps its own (it is written from the firmware, not from the table): the two must agree."""
        self.assertEqual((sim_module.FLASH_BUILD, sim_module.FLASH_CAPS_BUILD, sim_module.FLASH_SIZE),
                         (table.FLASH_BUILD, table.FLASH_CAPS_BUILD, table.FLASH_SIZE))

    def test_the_made_up_flash(self):
        """A pattern of its own: a line that says so, every 32-bit word its own address, the last 64 KB erased. Never
        bytes of a real scope."""
        image = sim_module.sim_flash()
        self.assertIsInstance(image, bytes)
        self.assertEqual(len(image), SIZE)
        self.assertTrue(image.startswith(b"OpenHDS simulator"))
        self.assertIn(b"made up", image[:64])
        for offset in (64, 0x1000, 0x40000, SIZE - 0x10004):
            self.assertEqual(struct.unpack_from("<I", image, offset)[0], 0x08000000 + offset, hex(offset))
        self.assertEqual(image[SIZE - 0x10000:], b"\xff" * 0x10000)
        self.assertEqual(sim_module.sim_flash(), image)                        # the same every time
        self.assertEqual(SimScope(build=table.FLASH_BUILD).flash, image)

    def test_a_build_with_it_answers_any_piece(self):
        sim = SimScope(build=table.FLASH_BUILD)
        self.assertEqual(frame(sim, "F 0 16"), (16, sim.flash[:16]))
        self.assertEqual(frame(sim, "F 32768 32768"), (32768, sim.flash[32768:65536]))
        self.assertEqual(frame(sim, f"F {SIZE - 1} 1"), (1, sim.flash[-1:]))
        self.assertEqual(frame(sim, "f 100 3"), (3, sim.flash[100:103]))       # the first letter in either case
        self.assertEqual(sim.crashes + sim.rejected, [])

    def test_the_length_alone_comes_first(self):
        """As for `:MEMory?`: the four bytes of the length are a packet of their own."""
        sim = SimScope(build=table.FLASH_BUILD)
        sim.feed(b":MEMory? F 0 64")
        self.assertEqual(sim.read_chunk(8192), struct.pack("<I", 64))
        self.assertEqual(sim.read_chunk(8192), sim.flash[:64])

    def test_what_it_does_not_take_gets_the_length_0(self):
        sim = SimScope(build=table.FLASH_BUILD)
        for text in ("F", "F 0", "F 0 0", "F 0 32769", f"F {SIZE} 1", f"F {SIZE - 10} 11", "F 0 100 1", "F 0 100x",
                     "F -1 100", "F 1234567 1"):
            self.assertEqual(frame(sim, text), (0, b""), text)
        self.assertEqual(sim.crashes, [])

    def test_in_any_mode_running_or_not(self):
        sim = SimScope(build=table.FLASH_BUILD)
        self.assertFalse(sim.s["stopped"])
        self.assertEqual(frame(sim, "F 0 8"), (8, sim.flash[:8]))
        self.assertEqual(frame(sim, ""), (0, b""))                             # the samples: only when stopped
        sim.feed(b":RUNNing STOP")
        self.assertEqual(frame(sim, "F 8 8"), (8, sim.flash[8:16]))
        sim.feed(b":MODe DMM")
        self.assertEqual(sim.s["mode"], "DMM")
        self.assertEqual(frame(sim, "F 16 8"), (8, sim.flash[16:24]))
        sim.feed(b":MODe OSC")
        sim.feed(b":DECode HUNT")
        self.assertEqual(frame(sim, "F 24 8"), (8, sim.flash[24:32]))

    def test_safe_mode_gets_the_length_0(self):
        safe = SimScope(firmware="safe", build=table.FLASH_CAPS_BUILD)
        self.assertEqual(frame(safe, "F 0 16"), (0, b""))
        self.assertEqual(safe.crashes, [])

    def test_an_older_build_answers_as_the_firmware_did_then(self):
        """Before 29354375 the F was not looked at: the samples of a stopped capture, else the length 0."""
        old = SimScope(build=table.FLASH_BUILD - 1)
        self.assertEqual(frame(old, "F 0 16"), (0, b""))                       # running: no capture to send
        old.feed(b":RUNNing STOP")
        length, data = frame(old, "F 0 16")
        self.assertEqual(length, 4000)                                         # the capture, whatever F asked for
        self.assertEqual(len(data), 4000)
        self.assertEqual(old.crashes, [])

    def test_the_caps_name_it_from_its_build_on(self):
        def has(build):
            sim = SimScope(build=build)
            sim.feed(b":DECode? C")
            return parse_caps(sim.take()).has
        self.assertIn("flash", has(table.FLASH_CAPS_BUILD))
        self.assertIn("flash", has(table.FLASH_CAPS_BUILD + 1000))
        self.assertNotIn("flash", has(table.FLASH_CAPS_BUILD - 1))             # has it, does not say so
        self.assertNotIn("flash", has(table.FLASH_BUILD - 1))
        sim = SimScope(build=table.FLASH_CAPS_BUILD + 5)
        sim.caps_has = tuple(name for name in sim.caps_has if name != "flash")  # a later build without it
        sim.feed(b":DECode? C")
        self.assertNotIn("flash", parse_caps(sim.take()).has)


PIECES = [f":MEMory? F {start} {PIECE}".encode("ascii") for start in range(0, SIZE, PIECE)]


def flash_sent(sim):
    return [p for p in sim.received if p.startswith(b":MEMory? F")]


class NoCaps(SimScope):
    """A build from 29350435 on whose `:DECode? C` brought no capabilities line (it answered with its report)."""

    def _has_caps(self):
        return False


class ReadFlash(LinkCase):
    def test_the_whole_flash_twice_in_pieces_and_nothing_else(self):
        link, sim = self.make(SimScope(build=table.FLASH_CAPS_BUILD))
        start = len(sim.received)
        seen = []
        data = link.read_flash(progress=lambda done, total: seen.append((done, total))).result(WAIT)
        self.assertEqual(data, sim.flash)
        self.assertEqual(len(data), SIZE)
        self.assertEqual(sim.received[start:], PIECES * 2)                     # only the flash read, 16 pieces, twice
        self.assertEqual(seen, [(k, 32) for k in range(1, 33)])
        self.assertEqual(sim.crashes + sim.rejected, [])
        self.assertIn(":MEMory? F 0 32768", self.log_text())                   # in the link's log like every command

    def test_in_any_mode(self):
        link, sim = self.make(SimScope(build=table.FLASH_CAPS_BUILD))
        self.assertFalse(sim.s["stopped"])
        self.assertEqual(link.read_flash().result(WAIT), sim.flash)            # running
        link.set(":MODe", "DMM", confirmed=True).result(WAIT)
        self.assertEqual(link.read_flash().result(WAIT), sim.flash)            # a multimeter
        self.assertNotIn(b":TRIGger:STATus?", sim.received)                    # no precondition was asked

    def test_which_builds_are_asked(self):
        """`flash` in what the build says it has; where it says nothing, a build from 29354375 on."""
        for sim in (SimScope(build=table.FLASH_CAPS_BUILD), NoCaps(build=table.FLASH_BUILD)):
            link, sim = self.make(sim)
            self.assertEqual(link.read_flash().result(WAIT), sim.flash, sim.build)
        for sim in (SimScope(build=table.FLASH_BUILD - 1),            # (caps, no flash: it has none)
                    NoCaps(build=table.FLASH_BUILD - 1),              # (no caps: the build tells)
                    SimScope(build=table.FLASH_BUILD + 10),           # it has F but its caps do not say so: caps win
                    SimScope(build=29185394)):                        # an older build
            link, sim = self.make(sim)
            with self.assertRaises(NotAvailable, msg=sim.build) as caught:
                link.read_flash().result(WAIT)
            self.assertIn("flash", str(caught.exception))
            self.assertEqual(flash_sent(sim), [], sim.build)

    def test_a_build_whose_caps_leave_it_out_is_believed(self):
        sim = SimScope(build=table.FLASH_CAPS_BUILD + 5)
        sim.caps_has = tuple(name for name in sim.caps_has if name != "flash")
        link, sim = self.make(sim)
        with self.assertRaises(NotAvailable):
            link.read_flash().result(WAIT)
        self.assertEqual(flash_sent(sim), [])

    def test_safe_mode_and_stock_are_not_asked(self):
        link, sim = self.make(SimScope(firmware="safe", build=table.FLASH_CAPS_BUILD))
        with self.assertRaises(NotAvailable) as caught:
            link.read_flash().result(WAIT)
        self.assertIn("safe mode", str(caught.exception))
        self.assertEqual(flash_sent(sim), [])
        link, sim = self.make(SimScope(firmware="stock", build=None))
        with self.assertRaises(NotAvailable):
            link.read_flash().result(WAIT)
        self.assertEqual(flash_sent(sim), [])

    def test_the_worker_refuses_a_piece_where_there_is_no_flash_read(self):
        """Also a piece that went around read_flash: the link's own check before it is sent, as for every command."""
        link, sim = self.make(SimScope(build=table.FLASH_BUILD - 1))
        with self.assertRaises(NotAvailable):
            link._submit(table.build_flash_read(0)).result(WAIT)
        self.assertEqual(flash_sent(sim), [])

    def test_the_two_reads_differ(self):
        link, sim = self.make(SimScope(build=table.FLASH_CAPS_BUILD))

        def progress(done, total):
            if done == 20:                     # in the middle of the second read, a byte it has not read yet
                sim.flash = sim.flash[:0x60010] + b"\x00" + sim.flash[0x60011:]
        with self.assertRaises(FlashError) as caught:
            link.read_flash(progress=progress).result(WAIT)
        self.assertIn("differ", str(caught.exception))
        self.assertIn("0x60010", str(caught.exception))
        self.assertEqual(len(flash_sent(sim)), 32)

    def test_a_blank_flash(self):
        for byte in (b"\xff", b"\x00"):
            link, sim = self.make(SimScope(build=table.FLASH_CAPS_BUILD))
            sim.flash = byte * SIZE
            with self.assertRaises(FlashError) as caught:
                link.read_flash().result(WAIT)
            self.assertIn("blank", str(caught.exception))

    def test_a_piece_refused_with_the_length_0_ends_it(self):
        link, sim = self.make(SimScope(build=table.FLASH_CAPS_BUILD))
        sim.wrong_length(0)                                                    # the scope answers the first with 0
        with self.assertRaises(FlashError) as caught:
            link.read_flash().result(WAIT)
        self.assertIn("0 bytes", str(caught.exception))
        self.assertIn("safe mode", str(caught.exception))
        self.assertEqual(len(flash_sent(sim)), 1)                              # nothing more is asked

    def test_a_reply_of_another_length_is_a_frame_error(self):
        """A build that answers F with a capture (4000 samples) instead: the frame is dropped, nothing more asked."""
        link, sim = self.make(SimScope(build=table.FLASH_CAPS_BUILD))
        sim.wrong_length(4000)
        with self.assertRaises(FrameError):
            link.read_flash().result(WAIT)
        self.assertEqual(len(flash_sent(sim)), 1)
        self.assertEqual(link.query("*IDN").result(WAIT)[:5], "OWON,")            # the link goes on

    def test_cancel_with_the_event_after_the_piece_on_its_way(self):
        link, sim = self.make(SimScope(build=table.FLASH_CAPS_BUILD))
        cancel = threading.Event()

        def progress(done, total):
            if done == 3:
                cancel.set()
        with self.assertRaises(Cancelled):
            link.read_flash(progress=progress, cancel=cancel).result(WAIT)
        self.assertEqual(flash_sent(sim), PIECES[:3])
        self.assertEqual(link.query("*IDN").result(WAIT)[:5], "OWON,")

    def test_cancel_the_future(self):
        link, sim = self.make(SimScope(build=table.FLASH_CAPS_BUILD))
        holder = {}

        def progress(done, total):
            if done == 2:
                holder["future"].cancel()
        holder["future"] = future = link.read_flash(progress=progress)
        self.wait_for(future.done, "the read to end")
        self.assertTrue(future.cancelled())
        time.sleep(0.05)
        self.assertLessEqual(len(flash_sent(sim)), 3)                         # the piece on its way at most
        self.assertEqual(link.query("*IDN").result(WAIT)[:5], "OWON,")

    def test_a_lost_link_ends_it(self):
        link, sim = self.make(SimScope(build=table.FLASH_CAPS_BUILD))

        def progress(done, total):
            if done == 5:
                sim.disappear()
        with self.assertRaises(LinkLost):
            link.read_flash(progress=progress).result(WAIT)
        with self.assertRaises(LinkLost):                                     # and a new one is not started
            link.read_flash().result(WAIT)

    def test_a_progress_callback_that_raises_does_not_stop_it(self):
        link, sim = self.make(SimScope(build=table.FLASH_CAPS_BUILD))

        def progress(done, total):
            raise RuntimeError("a GUI bug")
        self.assertEqual(link.read_flash(progress=progress).result(WAIT), sim.flash)


class Refusal(unittest.TestCase):
    """flash_refusal(identity): why a scope's flash cannot be read over USB, or ""."""

    def ident(self, build, caps=None, firmware=Firmware.PATCHED, patch=True, safe=False):
        return Identity("OWON,HDS2202S,SIM00001,V2.5.1", "HDS2202S_LS", firmware, build, patch, safe, False, None, caps)

    def caps(self, *names):
        return parse_caps(f"# caps build=29360000 has={','.join(names)}\n# end")

    def test_who_may(self):
        self.assertEqual(flash_refusal(self.ident(table.FLASH_BUILD)), "")
        self.assertEqual(flash_refusal(self.ident(table.FLASH_BUILD + 9, self.caps("rows", "flash"))), "")
        self.assertEqual(flash_refusal(self.ident(1, self.caps("flash"))), "")            # its own words count

    def test_who_may_not(self):
        for ident_, word in ((None, "no scope"),
                             (self.ident(table.FLASH_BUILD - 1), str(table.FLASH_BUILD)),
                             (self.ident(table.FLASH_BUILD + 9, self.caps("rows")), "does not say"),
                             (self.ident(None), str(table.FLASH_BUILD)),
                             (self.ident(table.FLASH_CAPS_BUILD, firmware=Firmware.SAFE_MODE, patch=False, safe=True),
                              "safe mode"),
                             (self.ident(table.FLASH_CAPS_BUILD, firmware=Firmware.SAFE_MODE, patch=False), "safe mode"),
                             (self.ident(None, firmware=Firmware.STOCK, patch=False), "OpenHDS"),
                             (self.ident(table.FLASH_CAPS_BUILD, patch=False), "accepted")):
            why = flash_refusal(ident_)
            self.assertIn(word, why, ident_)


class Features(unittest.TestCase):
    """scopeapp.features asks for `flash` as for any other name: the build's own words, else the build number - the
    same rule as flash_refusal."""

    def ident(self, build, caps=None, **kw):
        return Refusal.ident(self, build, caps, **kw)

    def test_by_name_and_by_build(self):
        from scopeapp import features
        self.assertEqual(features.SINCE["flash"], table.FLASH_BUILD)
        caps = Refusal.caps
        for ident_ in (self.ident(table.FLASH_BUILD), self.ident(table.FLASH_BUILD + 1, caps(self, "flash")),
                       self.ident(table.FLASH_BUILD - 1), self.ident(table.FLASH_BUILD + 1, caps(self, "rows")),
                       self.ident(table.FLASH_CAPS_BUILD, firmware=Firmware.SAFE_MODE, patch=False, safe=True),
                       self.ident(None, firmware=Firmware.STOCK, patch=False)):
            self.assertEqual(features.has(ident_, "flash"), flash_refusal(ident_) == "", ident_)
        self.assertTrue(features.has(self.ident(table.FLASH_BUILD), "flash"))
        self.assertFalse(features.has(self.ident(table.FLASH_BUILD + 1, caps(self, "rows")), "flash"))


if __name__ == "__main__":
    unittest.main()
