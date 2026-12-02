"""Step 5b (fw/build/step5b/Scope.upp): the stock SCPI command tree as a table in flash, against the
build of step 5a (fw/build/step5a/Scope.upp, build 28899978, on the scope) and the stock image.

    python -m unittest discover -s tools/emu/tests

Step 5b changes one instruction of the start-up path (the call of the stock tree builder: two
nops), two literal words (dispatcher and child lookup read the table instead of the RAM) and adds
the table; the 3,016 bytes of RAM the builder wrote are free (fw/link.ld RAM2). The sources and
the placement of everything else are those of step 5a (tools/scpi_proof.py shows it byte for byte,
and runs the rework's own start-up and dispatch comparison, which is not repeated here).
  Start     the image boots and draws as step 5a does; during the start the freed RAM is only
            written by the start-up code's zero fill and the table is only read by the flash
            checksum; after a power cycle too
  Commands  every command answers as in step 5a, byte for byte; the watch sees the table read by
            the dispatcher and the child lookup only, and the freed RAM never
  Mistake   what a mistake in the table or in the two literals does: with a table of 0xFF, of noise,
            with the literals at the empty RAM or at the vector table the scope starts, draws,
            takes every key and changes mode exactly as the good image - and only then, at the
            first command, answers nothing or faults; after a fault it starts again as before
  FreedRam  noise in the freed RAM (what an overrun of the stock SCPI buffers in front of it would
            leave) changes no picture and no reply but the reading counter's
  SafeMode  Back held while switching on: stock menus, stock drawing, commands answer
  FuzzSmoke a short run of fuzz5b.py with the memory watch (the long runs are made from the command line)
"""
import os
import random
import struct
import sys
import unittest

import emu_support as S
import fuzz5
import fuzz5b
import test_step5 as T5
from tools.emu import FirmwareFault, Machine
from tools.emu import firmware as F
from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_PC

S.PACKAGES.setdefault("step5b", fuzz5b.NEW)
NEW, REF = "step5b", "step5a"
RAM2, TABLE = fuzz5b.RAM2, fuzz5b.TABLE
SPARE = (0x20001934, 0x2000193C)                   # the tree's last link record: fw_api.h FW_SCPI_SPARE (the reading counter)
COUNTERS = 0x2000009C                              # the builder's two counters (.data: 1, 0)
BSS_CLEAR = (0x08026DA4, 0x08026DB4)               # the start-up code's zero fill (the scatter-load handler)
POWER_OFF_SAVE = 0x08047480                        # the firmware saves its settings to the drive (called at power-off)
MODE, S_BLOCK, MAGIC_SAFE = T5.MODE, T5.S_BLOCK, T5.MAGIC_SAFE
# the harmless queries of experiments/ram/scpi_table/README.md ("Checking on the device after an install"):
# the first and the last node, the deepest path, long child lists, the handlers with a local buffer
README_QUERIES = ["*IDN?", ":MODel?", ":CH1:DISPlay?", ":CH2:OFFSet?", ":HORizontal:SCALe?", ":ACQuire:DEPMem?", ":TRIGger:STATus?",
                  ":TRIGger:SINGle:EDGe:LEVel?", ":MEASurement:CH1:MAX?", ":MEASurement:CH2:NWIDth?", ":HORizontal:COUNter?",
                  ":FUNCtion:FREQuency?", ":FUNCtion:LOAD?", ":DISPlay:BRIGhtness?", ":SHUTdown:TIMe?", ":RUNNing?", ":DECode?",
                  ":NOSUCH?", "*IDN?"]


def pair(device=False):
    new, _ = S.machine(NEW, device)
    ref, _ = S.machine(REF, device)
    return new, ref


def freed(m):
    return bytes(m.rd(RAM2[0], RAM2[1] - RAM2[0]))


class Start(unittest.TestCase):
    def test_boots_and_draws_as_step_5a(self):
        new, ref = pair()
        stock, _ = S.machine("stock")
        self.assertEqual(len(new.image.data), S.SLOT_LEN)
        self.assertEqual((new.ms, new.passes, new.fpga.frames), (ref.ms, ref.passes, ref.fpga.frames))
        self.assertTrue(new.patch_ready)
        self.assertEqual(new.notes, [])
        T5.same_picture(self, new, ref, "booted, nothing pressed: new against step 5a")
        T5.same_picture(self, new, stock, "booted, nothing pressed: new against the stock image")
        self.assertEqual(new.fpga.w, ref.fpga.w)
        # the RAM: the freed block is zero and the builder's counters are as the start-up data has them;
        # in step 5a the tree is there. Everything else below the stock stack is equal.
        self.assertEqual(freed(new), bytes(RAM2[1] - RAM2[0]))
        self.assertGreater(len(freed(ref).replace(b"\0", b"")), 1000)
        self.assertEqual(struct.unpack("<II", new.rd(COUNTERS, 8)), (1, 0))
        self.assertEqual(struct.unpack("<II", ref.rd(COUNTERS, 8)), (125, 124))
        new.wr(fuzz5.CRC_WORD, ref.rd(fuzz5.CRC_WORD, 4))
        self.assertEqual(fuzz5.ram_diff(new, ref, F.RAM_LO, fuzz5.STACK_LO, fuzz5b.EXPECTED), [])
        self.assertEqual(fuzz5.ram_diff(new, ref, *fuzz5.PATCH_BLOCK), [])

    def test_the_start_touches_freed_ram_and_table_as_little_as_it_may(self):
        """From the reset vector to 12 s of the main loop, and once more after a power cycle that leaves
        noise in all of the RAM: the freed block (and the 8 bytes behind it) are written by the
        start-up code's zero fill and by nothing else, and never read; the table is read by the word
        copy of the firmware's flash checksum and by nothing else."""
        S.need(S.PACKAGES[NEW])
        m = Machine(S.image(S.PACKAGES[NEW]), boot=False, cache=False, log=open(os.devnull, "w"))
        ram, table = {}, {}

        def on_ram(uc, access, addr, size, value, _):
            k = (uc.reg_read(UC_ARM_REG_PC), access == UC_MEM_WRITE, value if access == UC_MEM_WRITE else None)
            ram[k] = ram.get(k, 0) + 1

        def on_table(uc, access, addr, size, value, _):
            pc = uc.reg_read(UC_ARM_REG_PC)
            table[pc] = table.get(pc, 0) + 1
        m.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, on_ram, begin=RAM2[0], end=SPARE[1] - 1)
        m.uc.hook_add(UC_HOOK_MEM_READ, on_table, begin=TABLE[0], end=TABLE[1] - 1)
        seen = []
        for turn in ("first start", "power cycle"):
            ram.clear()
            table.clear()
            if turn == "first start":
                m.boot(12000, cache=False)
            else:
                T5.restart(m, until=12000)
            self.assertEqual(len(ram), 1, f"{turn}: {ram}")
            (pc, write, value), n = next(iter(ram.items()))
            self.assertTrue(BSS_CLEAR[0] <= pc < BSS_CLEAR[1] and write and value == 0 and n == (SPARE[1] - RAM2[0]) // 4, f"{turn}: {ram}")
            self.assertTrue(all(0x08038FE2 <= pc < 0x08039002 for pc in table), f"{turn}: {table}")
            self.assertIn(sum(table.values()), (0, (TABLE[1] - TABLE[0]) // 4), turn)      # (once, word by word, when the checksum is taken)
            seen.append(f"{turn}: {n} zero writes by the start-up code, {sum(table.values())} table reads by the checksum's copy")
            self.assertEqual(bytes(m.rd(RAM2[0], SPARE[1] - RAM2[0])), bytes(SPARE[1] - RAM2[0]), turn)
            self.assertTrue(m.scpi("*IDN?").startswith("OWON,HDS2202S,"), turn)
            self.assertEqual(m.scpi(":CH1:DISPlay?"), "ON\n", turn)
        print("\n  freed RAM and table during the start: " + "; ".join(seen), file=sys.stderr)

    def test_a_start_that_finds_its_settings(self):
        """The start of every day: not the first one after an install (an empty drive, the factory
        defaults), but one that loads the settings the firmware saved when it was switched off. On the
        new image and on step 5a: settings changed by commands, the firmware's own power-off save
        (FUN_08047480), a power cycle with noise in the RAM. Both must come up with those settings
        and the same picture; on the new image the freed RAM is zero and the commands answer."""
        ms = []
        for name in (NEW, REF):
            S.need(S.PACKAGES[name])
            m = Machine(S.image(S.PACKAGES[name]), log=open(os.devnull, "w"))
            for cmd in (":HORizontal:SCALe 200us", ":CH1:SCALe 2V", ":CH2:DISPlay OFF", ":DECode THEme 2", ":ACQuire:DEPMem 8K"):
                m.scpi(cmd)
            m.wait_ms(500)
            m.irq(POWER_OFF_SAVE)
            T5.restart(m, until=14000)
            ms.append(m)
        new, ref = ms
        for m in ms:
            self.assertEqual((m.scpi(":HORizontal:SCALe?"), m.scpi(":CH1:SCALe?"), m.scpi(":CH2:DISPlay?"), m.scpi(":ACQuire:DEPMem?")),
                             ("2e-04\n", "2e+00\n", "OFF\n", "8K\n"))        # (an install leaves 1 ms, 1 V, CH2 on, 4K)
            self.assertIn(" theme=2 ", m.scpi(":DECode?"))
        T5.same_picture(self, new, ref, "after a start with saved settings")
        self.assertEqual(new.fpga.w, ref.fpga.w)
        self.assertEqual(freed(new), bytes(RAM2[1] - RAM2[0]))
        for k in (17, 12, 14, 8, 9, 8, 5, 5, 5):
            for m in ms:
                m.key(k, settle_ms=250 if k == 5 else 120)
            T5.same_picture(self, new, ref, f"saved settings, key {k}")
        new.wr(fuzz5.CRC_WORD, ref.rd(fuzz5.CRC_WORD, 4))
        self.assertEqual(fuzz5.ram_diff(new, ref, F.RAM_LO, fuzz5.STACK_LO, fuzz5b.EXPECTED), [])


class Commands(unittest.TestCase):
    def test_every_command_answers_as_in_step_5a(self):
        new, ref = pair(device=True)
        w = fuzz5b.Watch(new)
        n = 0
        cmds = README_QUERIES + fuzz5.QUERIES + [":MEMory?", ":MEMory? W 0 100", ":MEMory? W -40 64", ":CH1:COUPling?",
                                                 ":TRIGger:SINGle:EDGe:SOURce?", ":MEASurement:CH1:FREQuency?", ":PRACTISE:KEYSET 18",
                                                 ":MEMory?", ":MEMory BOTH", ":MEMory?", ":MEMory CH1", ":DECode RUN", ":DECode?",
                                                 ":DECode? M", ":SERial 12345678", ":CH1:OFFSet 1", ":CH1:OFFSet?", ":CH1:OFFSet 0",
                                                 ":CH1:OFFSet?", ":HORizontal:SCALe 500us", ":HORizontal:SCALe?", ":DECode KEY 17",
                                                 ":DECode THEme 2", ":DECode?", ":DECode THEme 0"]
        for cmd in cmds:
            a, b = new.scpi(cmd, raw=True), ref.scpi(cmd, raw=True)
            if b"build=" in a:
                self.assertIn(b"build=" + new.image.build_id().encode(), a)
                a = a.replace(new.image.build_id().encode(), b"N")
                b = b.replace(ref.image.build_id().encode(), b"N")
            self.assertEqual(a, b, cmd)
            n += 1
        both = (new, ref)
        for m in both:                                              # the multimeter's line and the stock DMM queries
            m.key(5, settle_ms=300)
            m.wait_ms(1500)
        for cmd in (":DECode? M", ":DMM:MEAS?", ":DMM:RANGe?", ":DMM:CONFigure?", ":DECode? M"):
            self.assertEqual(new.scpi(cmd, raw=True), ref.scpi(cmd, raw=True), cmd)
            n += 1
        self.assertTrue(new.scpi(":DECode? M").startswith("# dmm fn=DCV range=2V auto=1 hold=0 rel=0 val=1.2340 unit=V ol=0 seq="))
        ref.scpi(":DECode? M")
        T5.same_picture(self, new, ref, "after the commands")
        self.assertEqual(w.ram, [])
        self.assertEqual(w.strangers(), {})
        self.assertGreater(w.table_reads, 10 * n)
        print(f"\n  commands: {n} replies equal to step 5a's; {w.summary()}", file=sys.stderr)

    def test_every_query_node_of_the_tree(self):
        """Every node of the table that has a query handler, as a query, in scope mode and in multimeter
        mode, with the handler run to its end: the reply of step 5a, byte for byte. (A query handler is
        called with the node's address in r1, which is a flash address now; six handlers were not shown
        to ignore it by the rework's static look at them: :FUNCtion:LOAD?, :DECode?,
        :DISPlay:BRIGhtness?, :DISPlay:MENutime?, :DMM:RANGe?, :DMM:AUTo?.) Left out: the factory's
        branches :PRACTISE and :DOWNload, the three calibration roots, and :SNAP (a test of its own)."""
        new, snap_new = S.machine(NEW, True)
        ref, snap_ref = S.machine(REF, True)
        img = new.image.data

        def word(a):
            return struct.unpack_from("<I", img, a - F.BASE)[0]
        table = word(fuzz5b.LITERALS[0])
        self.assertEqual(table, TABLE[0])
        queries = []

        def walk(node, path):
            link = word(table + 16 * node + 12)
            while link:
                child = img[link - F.BASE]
                name = img[word(table + 16 * child) - F.BASE:].split(b"\0", 1)[0].decode()
                if word(table + 16 * child + 4):
                    queries.append(f"{path}:{name}?")
                walk(child, f"{path}:{name}")
                link = word(link + 4)
        walk(0, "")
        self.assertEqual(len(queries), 104)
        skip = ("PRACTISE", "DOWNload", "AUTocalibration", "AUToseton", "Selfcorrec", "SNAP")
        queries = [q for q in queries if q.split(":")[1].rstrip("?") not in skip]
        w = fuzz5b.Watch(new)
        n = faults = 0
        for mode_keys in ((), (5,)):                                # scope mode, then multimeter mode
            new.restore(snap_new)
            ref.restore(snap_ref)
            for k in mode_keys:
                for m in (new, ref):
                    m.key(k, settle_ms=300)
                    m.wait_ms(1200)
            for q in queries:
                got = []
                for m in (new, ref):
                    try:
                        got.append(m.scpi(q, raw=True))
                    except FirmwareFault as e:
                        got.append("fault: " + str(e).splitlines()[0][:80])
                a, b = got
                if isinstance(a, bytes) and b"build=" in a:
                    a = a.replace(new.image.build_id().encode(), b"N")
                    b = b.replace(ref.image.build_id().encode(), b"N")
                self.assertEqual(a, b, f"{q} (mode keys {mode_keys})")
                n += 1
                if isinstance(a, str):                              # the same fault on both: start the two again where they were
                    faults += 1
                    new.restore(snap_new)
                    ref.restore(snap_ref)
                    for k in mode_keys:
                        for m in (new, ref):
                            m.key(k, settle_ms=300)
                            m.wait_ms(1200)
            T5.same_picture(self, new, ref, f"after every query (mode keys {mode_keys})")
        self.assertEqual(w.ram, [])
        self.assertEqual(w.strangers(), {})
        print(f"\n  every query node: {len(queries)} queries in scope and in multimeter mode, {n} replies equal to step 5a's "
              f"({faults} of them the same fault on both)", file=sys.stderr)

    def test_snap(self):
        new, ref = pair(device=True)
        for m in (new, ref):
            m.key(17)
        a, b = new.scpi(":SNAP?", raw=True, settle_ms=300), ref.scpi(":SNAP?", raw=True, settle_ms=300)
        self.assertEqual(len(a), 4 + 153600)
        self.assertEqual(a, b)


class Mistake(unittest.TestCase):
    def test_a_wrong_table_or_literal_breaks_commands_and_nothing_before(self):
        """Four damaged copies of the image, each started from the reset vector next to the good one."""
        S.need(S.PACKAGES[NEW])
        good_image = S.image(S.PACKAGES[NEW])
        data = good_image.data
        lo, hi = TABLE[0] - F.BASE, TABLE[1] - F.BASE
        lits = [a - F.BASE for a in fuzz5b.LITERALS]

        def with_literals(value):
            d = bytearray(data)
            for a in lits:
                struct.pack_into("<I", d, a, value)
            return bytes(d)
        cases = [("the table is erased flash (0xFF)", data[:lo] + b"\xff" * (hi - lo) + data[hi:]),
                 ("the table is noise", data[:lo] + random.Random(1).randbytes(hi - lo) + data[hi:]),
                 ("the literals still name the RAM, which stays empty", with_literals(RAM2[0])),
                 ("the literals name the vector table", with_literals(F.BASE))]
        keys = [17, 12, 14, 8, 9, 12, 12, 8, 6, 7, 15, 10, 8, 5, 12, 12, 8, 1, 5, 2, 11, 5, 18, 16]     # lists, the three modes, Auto
        good = Machine(good_image, cache=False, log=open(os.devnull, "w"))
        booted = (good.ms, good.passes, good.fpga.frames)
        want = [good.screenshot().indices]
        for k in keys:
            good.key(k, settle_ms=250 if k in (5, 16) else 120)
            want.append(good.screenshot().indices)
        idn = good.scpi("*IDN?")
        self.assertTrue(idn.startswith("OWON,HDS2202S,"))
        self.assertEqual(good.scpi(":CH1:DISPlay?"), "ON\n")
        T5.restart(good, until=12014)                               # ... and what the good image shows after the next start
        after = [good.screenshot().indices]
        good.key(17)
        after.append(good.screenshot().indices)
        self.assertNotEqual(after[0], after[1])
        lines = []
        for name, damaged in cases:
            self.assertNotEqual(damaged, data, name)
            m = Machine(F.Image(damaged, good_image.source), cache=False, log=open(os.devnull, "w"))
            self.assertEqual((m.ms, m.passes, m.fpga.frames), booted, name)
            self.assertEqual(m.screenshot().indices, want[0], f"{name}: the picture after the start")
            for i, k in enumerate(keys):
                m.key(k, settle_ms=250 if k in (5, 16) else 120)
                self.assertEqual(m.screenshot().indices, want[i + 1], f"{name}: the picture after key {k} (step {i})")
            self.assertEqual(m.scpi("*IDN?"), idn, f"{name}: *IDN? does not go through the tree")
            try:                                                    # ... and now a command of the tree
                reply = m.scpi(":CH1:DISPlay?")
                outcome = f"no answer ({reply!r})" if reply != "ON\n" else "THE RIGHT ANSWER"
                again = m.scpi("*IDN?") == idn
                outcome += "; *IDN? still answers" if again else "; *IDN? is silent too"
            except FirmwareFault as e:
                outcome = "fault: " + str(e).splitlines()[0][:90]
            self.assertNotIn("THE RIGHT ANSWER", outcome, name)
            T5.restart(m, until=12014)                              # the watchdog's restart, or off and on: it starts as before
            self.assertEqual(m.screenshot().indices, after[0], f"{name}: the picture after the next start")
            m.key(17)
            self.assertEqual(m.screenshot().indices, after[1], f"{name}: the Trigger list after the next start")
            lines.append(f"    {name}: starts, draws and takes {len(keys)} keys as the good image; `:CH1:DISPlay?` -> {outcome}; starts again")
        print("\n  a mistake in the table or its literals:\n" + "\n".join(lines), file=sys.stderr)


class FreedRam(unittest.TestCase):
    def test_noise_in_the_freed_ram_changes_nothing_but_the_reading_counter(self):
        """Two machines of the new image get the same keys and commands; on one the freed RAM and the 8
        bytes behind it are filled with new noise before every step."""
        clean, _ = S.machine(NEW)
        dirty = Machine(S.image(S.PACKAGES[NEW]), log=open(os.devnull, "w"))
        rng = random.Random(9)
        steps = [17, 12, 14, 8, ":DECode?", 9, 12, 8, ":CH1:DISPlay?", 6, 7, 15, 10, 14, 4, 12, 8, 8, ":DECode RUN", 5, 12, 12, 8,
                 ":DECode? M", 10, "w1500", ":DECode? M", 18, 5, 1, 2, ":FUNCtion:LOAD?", 5, 16, ":DECode X 1", "w800", 17, 12, 8,
                 ":DECode X 0", 9] + [12] * 11 + [14, 13, 8, ":MEASurement:CH1:MAX?", "*IDN?"]
        n = 0
        for i, s in enumerate(steps):
            dirty.wr(RAM2[0], rng.randbytes(SPARE[1] - RAM2[0]))
            replies = []
            for m in (clean, dirty):
                if isinstance(s, int):
                    m.key(s, settle_ms=250 if s in (5, 16) else 120)
                elif s[0] == "w":
                    m.wait_ms(int(s[1:]))
                else:
                    replies.append(m.scpi(s))
            if replies and s == ":DECode? M" and "seq=" in replies[0]:
                a, b = (dict(w.split("=", 1) for w in r.split("\n")[0].split(" ")[2:]) for r in replies)
                self.assertNotEqual(a.pop("seq"), b.pop("seq", None))          # (the counter is noise on that machine: the one thing that lives there)
                self.assertEqual(a, b, f"step {i}")
            elif replies:
                self.assertEqual(replies[0], replies[1], f"step {i}: {s}")
            self.assertEqual(clean.screenshot().indices, dirty.screenshot().indices, f"step {i}: {s}")
            self.assertEqual(clean.fpga.w, dirty.fpga.w, f"step {i}: {s}")
            n += 1
        self.assertEqual(freed(clean), bytes(RAM2[1] - RAM2[0]))
        print(f"\n  noise in the freed RAM before each of {n} steps: every picture and reply as without it (but seq=)", file=sys.stderr)


class SafeMode(unittest.TestCase):
    def test_back_held_while_switching_on(self):
        """As test_step5.SafeMode: the new image, step 5a and the stock image switched on with Back held,
        the language byte set to English on the three. Safe mode cannot undo step 5b (it is stock code
        that changed), so this is also the tree in flash under a firmware that is otherwise stock."""
        ms = {}
        for name in (NEW, REF, "stock"):
            S.need(S.PACKAGES[name])
            m = Machine(S.image(S.PACKAGES[name]), log=open(os.devnull, "w"))
            T5.restart(m, back_ms=4000, until=14000)
            self.assertEqual(m.rd8(T5.LANGUAGE), 0)
            m.wr(T5.LANGUAGE, b"\x01")
            ms[name] = m
        new, ref, stock = ms[NEW], ms[REF], ms["stock"]
        self.assertEqual((new.rd32(S_BLOCK), ref.rd32(S_BLOCK)), (MAGIC_SAFE, MAGIC_SAFE))
        self.assertEqual(freed(new), bytes(RAM2[1] - RAM2[0]))
        reply = new.scpi(":DECode?")
        self.assertTrue(reply.startswith("# safe mode: patch off until power-off build=" + new.image.build_id()) and reply.endswith("# end\n"), reply)
        self.assertEqual(new.scpi(":DECode? M"), reply)
        ref.scpi(":DECode?")
        ref.scpi(":DECode? M")
        stock.wait_ms(new.ms - stock.ms)
        for cmd in README_QUERIES:
            if cmd != ":DECode?":
                a, b, c = new.scpi(cmd), ref.scpi(cmd), stock.scpi(cmd)
                self.assertEqual(a, b, cmd)
                if cmd == ":SHUTdown:TIMe?":                             # (the patch's factory default since step 1: no auto shut-off)
                    self.assertEqual((a.strip(), c.strip() != a.strip()), ("Unlimited", True))
                else:
                    self.assertEqual(a, c, cmd)
        n = 0
        rng = random.Random(5)
        for step in range(72):
            k = 5 if step % 9 == 0 else rng.choice([17, 6, 7, 15, 10, 1, 2, 3, 4, 11, 12, 13, 14, 8, 18, 16]) if step < 68 else (9, 8, 9, 8)[step - 68]
            if step == 68:
                while new.rd8(MODE) != 0:
                    for m in ms.values():
                        m.key(5, settle_ms=250)
            for m in ms.values():
                m.key(k, settle_ms=250 if k in (5, 16) else 120)
            T5.same_picture(self, new, stock, f"safe mode, step {step}, key {k}: new against the stock image")
            T5.same_picture(self, new, ref, f"safe mode, step {step}, key {k}: new against step 5a")
            self.assertEqual(new.rd32(S_BLOCK), MAGIC_SAFE)
            n += 1
        self.assertEqual(new.fpga.w, stock.fpga.w)
        for m in ms.values():
            self.assertTrue(m.scpi("*IDN?").startswith("OWON,HDS2202S,"))
            self.assertEqual(m.scpi(":TRIGger:SINGle:EDGe:LEVel?"), new.scpi(":TRIGger:SINGle:EDGe:LEVel?"))
        self.assertEqual(freed(new), bytes(RAM2[1] - RAM2[0]))
        print(f"\n  safe mode (step 5b): {n} keys, every picture the stock image's; the freed RAM still zero", file=sys.stderr)


class FuzzSmoke(unittest.TestCase):
    def test_a_short_fuzz_run_each_way_with_the_watch(self):
        S.need(S.PACKAGES[NEW], S.PACKAGES[REF])
        for strips in (False, True):
            lines = []
            c = fuzz5b.run(S.PACKAGES[NEW], S.PACKAGES[REF], seed=78, steps=15, strips=strips, watch=True, say=lines.append)
            self.assertEqual(c["bad"], 0, "\n".join(lines))
            self.assertEqual(c["ram_ranges"], {}, lines)
            self.assertIn("freed RAM 0x20000d6c..0x20001933: 0 accesses", c["watch"])
            self.assertGreater(c["pictures"], 100)


if __name__ == "__main__":
    unittest.main()
