"""Step 5, first stage (fw/build/step5a/Scope.upp): the flash reclaim and `:DECode? M`, against the
build that is on the scope (fw/build/step4/Scope.upp, build 28892151) and against the stock image.

    python -m unittest discover -s tools/emu/tests

What changed in the image and has to be shown here, because it runs before or under everything:
the 154 English strings that only the string tables point at were moved; code now lives in the
string pool, in the 14-px 2-byte glyph entries 2..112 and may live at the end of the slot; the two
CJK code-point lists start with their end mark; the application is 0x70800 bytes long.
  Start       the long image boots and draws what the reference and the stock image draw; the
              initialised data the start-up code unpacks is the stock data (extracted/sram_init.bin)
  Strings     every string the firmware can reach reads the same in the old and the new image: the
              8 x 188 table entries, every other pointer into the string pool, the initialised data's
  Omega       the ohm sign on the meter screen, on the stock multimeter screen and in the stock
              replies: the pictures of the reference
  Lists       the six lists, About and Service, the Decode menu: the pictures of the reference
  MeterQuery  `:DECode? M` in every mode (the emulated chip reports 1.234 V; a resistance; an overload)
  Commands    every other command answers as in the reference, `:DECode?` but for its build number
  SafeMode    Back held while switching on: stock menus, stock drawing, commands answer
  About       the build number and the checksum the About list shows; the checksum the scope must show
  FuzzSmoke   a short run of fuzz5.py (the long runs are made from the command line)
"""
import os
import random
import struct
import sys
import unittest
import zlib

import emu_support as S
import fuzz5
from tools.emu import Machine
from tools.emu import firmware as F
from unicorn import UC_HOOK_CODE

NEW, REF = "step5a", "step4"
MODE, MENUS, METER_BYTE, CRC_WORD, S_BLOCK = 0x20001C60, 0x20001E4E, 0x20001E4F, 0x200019E8, 0x2000FDE8
LANGUAGE = 0x20001C68                                                # settings: 1 = English (analysis/memory_reclaim.md 6.3)
MAGIC_SAFE = 0x5AFE5AFE
STR_TABLES, LANG_WORDS, ENGLISH = 0x08048A70, 188, 1
POOL = (0x08076E10, 0x0807C4F0)
CJK_LISTS = {0x20000534: 0x0807A8F8, 0x20000530: 0x0807B390}        # the word of the initialised data: the list it points at
CODE_REGIONS = [(0x0804A498, 0x0804D7A0), (0x0804E404, 0x08050B60), (0x080627D0, 0x08063FA8), (0x08064EF4, 0x0806EB34),
                (0x08077888, 0x0807A8F8), (0x0807A8FC, 0x0807B390), (0x0807B394, 0x0807B9D4), (0x0807BCC8, 0x0807C068),
                (0x08063FE4, 0x08064C74), (0x0807C7BC, 0x0807D000)]   # fw/link.ld FLASH .. FLASH10
OHM_2K = bytes([0xB1, 0x30, 0x34, 0x08, 0x00, 0x20, 0x11, 0x00])     # resistance, range 2 k, 12340 / 10000, auto, k + ohm
OHM_OL = bytes([0xB6, 0xFF, 0xFF, 0x20, 0x00, 0x20, 0x14, 0x00])     # resistance, range 100 M, overload, M + ohm
CFG_FLASH_LEN = 0x177000                                             # what the firmware's CRC reads of the FPGA's configuration flash


def pair(device=False):
    new, _ = S.machine(NEW, device)
    ref, _ = S.machine(REF, device)
    return new, ref


def both(ms, fn):
    return [fn(m) for m in ms]


def same_picture(test, a, b, what):
    pa, pb = a.screenshot(), b.screenshot()
    n = sum(1 for x, y in zip(pa.indices, pb.indices) if x != y)
    test.assertEqual(n, 0, f"{what}: {n} pixels differ")
    test.assertEqual(pa.palette565, pb.palette565, what)


def text_at(img, addr):
    return img[addr - F.BASE:img.index(b"\0", addr - F.BASE) + 1]


def restart(m, back_ms=0, until=14000, seed=20261201):
    """Power off and on again (as experiments/ram/strips/phase2/safe4.py does it): the RAM holds anything,
    then the start from reset, with Back held for the first back_ms."""
    m.wr(F.RAM_LO, random.Random(seed).randbytes(F.RAM_SIZE))
    m.reset()
    if back_ms:
        m.gpio.keys.add(8)
    m._skip = None
    if m._run() != F.MAIN_LOOP:
        raise RuntimeError("start-up did not reach the main loop")
    m.booted = True
    while m.ms < until:
        if back_ms and m.ms >= back_ms:
            m.gpio.keys.discard(8)
            back_ms = 0
        m.run_pass()
    m.gpio.keys.discard(8)


def fields(reply):
    """The words of a `:DECode? M` reply as a dict; the line must be one line of ASCII and '# end'."""
    line, _, rest = reply.partition("\n")
    assert rest == "# end\n" and line.startswith("# dmm ") and all(" " <= c <= "~" for c in line), repr(reply)
    return dict(w.split("=", 1) for w in line.split(" ")[2:] if "=" in w)


class Start(unittest.TestCase):
    def test_the_whole_slot_is_the_image_and_it_boots(self):
        new, ref = pair()
        stock, _ = S.machine("stock")
        self.assertEqual(len(new.image.data), S.SLOT_LEN)
        self.assertEqual(len(ref.image.data), F.APP_LEN)
        self.assertTrue(new.image.patched and new.image.has_decode_node)
        self.assertEqual(bytes(new.rd(F.BASE, S.SLOT_LEN)), new.image.data)          # the emulated flash holds all of it
        self.assertEqual(new.notes, [])
        self.assertEqual(new.fpga.unknown, set())
        self.assertEqual((new.ms, new.passes, new.fpga.frames), (ref.ms, ref.passes, ref.fpga.frames))
        self.assertTrue(new.patch_ready)
        same_picture(self, new, ref, "booted, nothing pressed: new against the reference")
        same_picture(self, new, stock, "booted, nothing pressed: new against the stock image")
        self.assertEqual(new.fpga.w, ref.fpga.w)                                     # every FPGA register's last value

    def test_initialised_data_is_the_stock_data(self):
        """What the start-up code has unpacked to 0x20000000 when main begins, read in the emulated RAM:
        extracted/sram_init.bin for the stock image, the reference and the new image. The build takes
        the pointers of the initialised data into the string pool from that file."""
        want = F.read_file(os.path.join(S.ROOT, "extracted", "sram_init.bin"))
        self.assertEqual(len(want), 0x834)
        for name in ("stock", REF, NEW):
            S.need(S.PACKAGES[name])
            m = Machine(S.image(S.PACKAGES[name]), boot=False, cache=False, log=open(os.devnull, "w"))
            got = []
            m.uc.hook_add(UC_HOOK_CODE, lambda uc, a, s, _: got.append(bytes(uc.mem_read(F.RAM_LO, len(want)))) if not got else None,
                          begin=F.MAIN, end=F.MAIN)
            m._skip = None
            self.assertEqual(m._run(), F.MAIN_LOOP, name)
            self.assertEqual(len(got), 1, name)
            self.assertEqual(got[0], want, f"{name}: the initialised data at main's entry is not extracted/sram_init.bin")


class Strings(unittest.TestCase):
    def test_every_string_reads_the_same_in_the_old_and_the_new_image(self):
        new, ref = pair()
        old, img = ref.image.data, new.image.data
        data = F.read_file(os.path.join(S.ROOT, "extracted", "sram_init.bin"))
        lo, hi = POOL

        def word(image, a):
            return struct.unpack_from("<I", image, a - F.BASE)[0]
        # 1. the string tables: 8 languages x 188 entries
        texts, moved = set(), 0
        for i in range(8 * LANG_WORDS):
            a = STR_TABLES + 4 * i
            po, pn = word(old, a), word(img, a)
            if lo <= po < hi:
                self.assertTrue(lo <= pn < hi, f"entry {i}")
                self.assertEqual(text_at(img, pn), text_at(old, po), f"table {i // LANG_WORDS} entry {i % LANG_WORDS}")
                self.assertGreater(len(text_at(old, po)), 1)
                texts.add(text_at(old, po))
                moved += pn != po
            else:
                self.assertEqual(pn, po, f"entry {i}")                    # the four About lines: pointers into RAM
                self.assertTrue(F.RAM_LO <= po < F.RAM_LO + F.RAM_SIZE)
        self.assertEqual(moved, 8 * 169)                                  # 154 moved strings, 169 of the 188 entries point at one
        self.assertEqual(len(texts), 154 + 13)                            # 154 moved strings and 13 that something else points at too
        # 2. every other aligned word of the old image with a value inside the pool, outside the tables
        #    and outside what is patch code in either build: the same word in the new image, the same text
        tables = range(STR_TABLES, STR_TABLES + 8 * LANG_WORDS * 4)
        refs = [(F.BASE + off, v) for off in range(0, len(old) - 3, 4) for v in struct.unpack_from("<I", old, off)
                if lo <= v < hi and F.BASE + off not in tables and not any(x <= F.BASE + off < y for x, y in CODE_REGIONS)]
        self.assertEqual(len(refs), 322)
        for a, v in refs:
            self.assertEqual(word(img, a), v, f"{a:#x}")
            self.assertEqual(text_at(img, v), text_at(old, v), f"{a:#x} -> {v:#x}")
        # 3. the initialised data's pointers into the pool (unit names, option names, wave names, the lists)
        drefs = [(F.RAM_LO + off, v) for off in range(0, len(data) - 3, 4) for v in struct.unpack_from("<I", data, off) if lo <= v < hi]
        self.assertEqual(len(drefs), 49)
        for a, v in drefs:
            if a in CJK_LISTS:                    # the two lists of the 3-byte characters: they end at once now
                self.assertEqual(v, CJK_LISTS[a])
                self.assertEqual(img[v - F.BASE:v - F.BASE + 4], bytes(4))
                self.assertGreater(len(text_at(old, v)), 700)
            else:
                self.assertEqual(text_at(img, v), text_at(old, v), f"{a:#x} -> {v:#x}")
        print(f"\n  strings, old image against new: {8 * LANG_WORDS} table entries ({moved} point at a moved string), {len(refs)} other "
              f"pointers of the image, {len(drefs) - 2} of the initialised data: the same text; the 2 CJK lists empty", file=sys.stderr)

    def test_no_stock_pointer_reaches_a_code_region(self):
        """Nothing of the stock firmware points into what the patch took in step 5: no aligned word outside
        the patch's own regions and the string tables, and no word of the initialised data but the two
        list pointers (whose lists end in their first entry)."""
        new, _ = pair()
        img = new.image.data
        data = F.read_file(os.path.join(S.ROOT, "extracted", "sram_init.bin"))
        took = CODE_REGIONS[4:]
        tables = range(STR_TABLES, STR_TABLES + 8 * LANG_WORDS * 4)
        hits = [(F.BASE + off, v) for off in range(0, F.APP_LEN - 3, 4) for v in struct.unpack_from("<I", img, off)
                if any(x <= v < y for x, y in took) and not any(x <= F.BASE + off < y for x, y in CODE_REGIONS) and F.BASE + off not in tables]
        self.assertEqual(hits, [(0x0807C500, 0x0807C7BC)])        # the unused source field of the start-up table's zero-fill entry
        dhits = [v for off in range(0, len(data) - 3, 4) for v in struct.unpack_from("<I", data, off) if any(x <= v < y for x, y in took)]
        self.assertEqual(dhits, [])
        for i in range(8 * LANG_WORDS):
            v = struct.unpack_from("<I", img, STR_TABLES + 4 * i - F.BASE)[0]
            self.assertFalse(any(x <= v < y for x, y in CODE_REGIONS), f"table entry {i} -> {v:#x}")


class Omega(unittest.TestCase):
    def test_ohm_sign_on_both_multimeter_screens(self):
        new, ref = pair()
        ms = (new, ref)
        both(ms, lambda m: m.key(5, settle_ms=300))
        self.assertEqual(new.rd8(MODE), 2)
        for frame, name in ((OHM_2K, "1.2340 k ohm"), (OHM_OL, "overload, 100 M ohm")):
            for m in ms:
                m.dmm.reading = frame
                m.wait_ms(1500)
            same_picture(self, new, ref, f"meter screen, {name}")
            both(ms, lambda m: m.key(12, settle_ms=200))             # the METER list over it
            same_picture(self, new, ref, f"meter screen with its list, {name}")
            both(ms, lambda m: m.key(8, settle_ms=200))
            both(ms, lambda m: m.wr(METER_BYTE, b"\x01"))            # Meter screen = Stock
            both(ms, lambda m: m.wait_ms(900))
            same_picture(self, new, ref, f"stock multimeter screen, {name}")
            both(ms, lambda m: m.wr(METER_BYTE, b"\x00"))
            both(ms, lambda m: m.wait_ms(600))
        # the sign in the stock replies (two bytes that are not ASCII), and "ohm" in ours
        self.assertEqual(new.scpi(":DMM:RANGe?", raw=True), ref.scpi(":DMM:RANGe?", raw=True))
        self.assertEqual(fields(new.scpi(":DECode? M"))["range"], "100Mohm")

    def test_generator_screen(self):
        new, ref = pair()
        ms = (new, ref)
        both(ms, lambda m: m.key(5, settle_ms=300))
        both(ms, lambda m: m.key(5, settle_ms=300))
        self.assertEqual(new.rd8(MODE), 1)
        same_picture(self, new, ref, "generator screen")
        for k in (1, 2, 3, 4, 9, 8):
            both(ms, lambda m: m.key(k, settle_ms=200))
            same_picture(self, new, ref, f"generator screen after key {k}")
        self.assertEqual(new.scpi(":FUNCtion:LOAD?", raw=True), ref.scpi(":FUNCtion:LOAD?", raw=True))


class Lists(unittest.TestCase):
    def test_every_list_and_every_row(self):
        """With the scope's settings: each menu key, every row of its list (down, and right / left on it),
        the second lists (Items, References, About, Service) and the Decode menu: the reference's pictures."""
        new, ref = pair(device=True)
        ms = (new, ref)
        n = 0
        for key, rows in ((17, 7), (6, 10), (7, 8), (15, 8), (10, 9), (9, 12)):
            both(ms, lambda m: m.key(key))
            same_picture(self, new, ref, f"list of key {key}")
            for row in range(rows):
                if not (key == 9 and row in (4, 7, 8, 9)) and not (key == 10 and row in (0, 4, 5, 7, 8)):
                    both(ms, lambda m: m.key(14, settle_ms=150))          # (not: USB to the drive, Menus = Stock, About - a test of its own -, the second lists, the Save actions)
                    same_picture(self, new, ref, f"key {key}, row {row}, right")
                    both(ms, lambda m: m.key(13, settle_ms=150))
                    same_picture(self, new, ref, f"key {key}, row {row}, left")
                    n += 2
                both(ms, lambda m: m.key(12, settle_ms=80))
                same_picture(self, new, ref, f"key {key}, row {row + 1}")
                n += 1
            both(ms, lambda m: m.key(8))
        for seq, name in (([9] + [12] * 9 + [14], "Service"), ([10, 14], "the Decode menu"), ([10, 14, 4], "the Decode list"),
                          ([10] + [12] * 5 + [14], "References"), ([15, 12, 14], "Items CH1")):
            both(ms, lambda m: [m.key(8), m.key(8)])
            for k in seq:
                both(ms, lambda m: m.key(k, settle_ms=150))
            same_picture(self, new, ref, name)
            for _ in range(12):
                both(ms, lambda m: m.key(12, settle_ms=80))
                same_picture(self, new, ref, name + ", a row down")
                n += 1
        print(f"\n  lists: {n} pictures equal to the reference's", file=sys.stderr)


class MeterQuery(unittest.TestCase):
    def test_outside_the_multimeter(self):
        new, ref = pair()
        self.assertEqual(new.scpi(":DECode? M"), "# dmm off mode=0\n# end\n")
        self.assertTrue(ref.scpi(":DECode? M").startswith("# proto="))           # (the reference answers with its report)
        both((new, ref), lambda m: [m.key(5, settle_ms=300), m.key(5, settle_ms=300)])
        self.assertEqual(new.scpi(":DECode? M"), "# dmm off mode=1\n# end\n")
        self.assertEqual(new.scpi(":DECode? m"), "# dmm off mode=1\n# end\n")

    def test_the_emulated_meter_reports_1_234_volts(self):
        new, ref = pair()
        ms = (new, ref)
        both(ms, lambda m: m.key(5, settle_ms=300))
        both(ms, lambda m: m.wait_ms(1500))
        f = fields(both(ms, lambda m: m.scpi(":DECode? M"))[0])
        self.assertEqual({k: f[k] for k in ("fn", "range", "auto", "hold", "rel", "val", "unit", "ol", "scr", "min", "avg", "max", "su", "q", "log", "rows")},
                         {"fn": "DCV", "range": "2V", "auto": "1", "hold": "0", "rel": "0", "val": "1.2340", "unit": "V", "ol": "0", "scr": "new",
                          "min": "1.234000", "avg": "1.234000", "max": "1.234000", "su": "V", "q": "-", "log": "off", "rows": "0"})
        self.assertEqual(list(f), ["fn", "range", "auto", "hold", "rel", "val", "unit", "ol", "seq", "scr", "n", "min", "avg", "max", "su", "q", "log", "rows"])
        seq, n = int(f["seq"]), int(f["n"])
        self.assertGreaterEqual(seq, 3)
        self.assertEqual(new.scpi(":DMM:MEAS?"), "1.2340e+00\n")                  # the stock query, for comparison
        ref.scpi(":DMM:MEAS?")
        # the counter: one per frame of the chip (every 300 ms), and the same number while no frame came
        t0 = new.ms
        f1 = fields(both(ms, lambda m: m.scpi(":DECode? M", settle_ms=0))[0])
        f2 = fields(both(ms, lambda m: m.scpi(":DECode? M", settle_ms=0))[0])
        self.assertLess(new.ms - t0, 300)
        self.assertLessEqual(int(f2["seq"]) - int(f1["seq"]), 1)
        both(ms, lambda m: m.wait_ms(3000))
        f3 = fields(both(ms, lambda m: m.scpi(":DECode? M"))[0])
        self.assertIn(int(f3["seq"]) - int(f2["seq"]), (10, 11))
        self.assertEqual(int(f3["n"]) - int(f2["n"]), int(f3["seq"]) - int(f2["seq"]))
        self.assertGreater(int(f3["n"]), n)
        # the query changes nothing: the reference, which answered each with its report, shows the same screen
        same_picture(self, new, ref, "multimeter after the queries")
        self.assertEqual(new.ms, ref.ms)
        # the log: Save starts it, a row a second
        both(ms, lambda m: m.key(10, settle_ms=200))
        both(ms, lambda m: m.wait_ms(3500))
        f4 = fields(both(ms, lambda m: m.scpi(":DECode? M"))[0])
        self.assertEqual(f4["log"], "on")
        self.assertIn(int(f4["rows"]), (3, 4))
        same_picture(self, new, ref, "multimeter, recording")
        # hold: Run/Stop
        both(ms, lambda m: m.key(18, settle_ms=300))
        self.assertEqual(fields(both(ms, lambda m: m.scpi(":DECode? M"))[0])["hold"], "1")

    def test_resistance_overload_and_the_stock_screen(self):
        new, ref = pair()
        ms = (new, ref)
        both(ms, lambda m: m.key(5, settle_ms=300))
        for m in ms:
            m.dmm.reading = OHM_2K
            m.wait_ms(1500)
        f = fields(both(ms, lambda m: m.scpi(":DECode? M"))[0])
        self.assertEqual((f["fn"], f["range"], f["val"], f["unit"], f["ol"], f["min"], f["su"]), ("OHM", "2kohm", "1.2340", "kohm", "0", "1234.000", "ohm"))
        for m in ms:
            m.dmm.reading = OHM_OL
            m.wait_ms(1500)
        f = fields(both(ms, lambda m: m.scpi(":DECode? M"))[0])
        self.assertEqual((f["fn"], f["range"], f["val"], f["ol"], f["max"]), ("OHM", "100Mohm", "OL", "1", "1234.000"))
        self.assertEqual(new.scpi(":DMM:MEAS?"), "0.0000e+00\n")                  # why the query exists: the stock answer to an overload
        ref.scpi(":DMM:MEAS?")
        both(ms, lambda m: m.wr(METER_BYTE, b"\x01"))                             # Meter screen = Stock
        both(ms, lambda m: m.wait_ms(900))
        f = fields(both(ms, lambda m: m.scpi(":DECode? M"))[0])
        self.assertEqual((f["scr"], f["val"], f["ol"], f["n"], f["min"], f["su"]), ("stock", "OL", "1", "0", "-", "-"))
        s0 = int(f["seq"])
        both(ms, lambda m: m.wait_ms(1500))
        self.assertIn(int(fields(both(ms, lambda m: m.scpi(":DECode? M"))[0])["seq"]) - s0, (5, 6))
        same_picture(self, new, ref, "stock multimeter screen after the queries")


class Commands(unittest.TestCase):
    def test_every_command_answers_as_in_the_reference(self):
        new, ref = pair(device=True)
        for cmd in fuzz5.QUERIES + ["*IDN?", ":MEMory?", ":MEMory? W 0 100", ":MEMory? W -40 64", ":CH1:COUPling?",
                                    ":TRIGger:SINGle:EDGe:SOURce?", ":MEASurement:CH1:FREQuency?", ":PRACTISE:KEYSET 18", ":MEMory?",
                                    ":MEMory BOTH", ":MEMory?", ":MEMory CH1", ":DECode RUN", ":DECode?", ":SERial 12345678", ":MODel?"]:
            a, b = new.scpi(cmd, raw=True), ref.scpi(cmd, raw=True)
            if cmd == ":DECode?":
                self.assertIn(b"build=" + new.image.build_id().encode(), a)
                a = a.replace(new.image.build_id().encode(), b"N")
                b = b.replace(ref.image.build_id().encode(), b"N")
            self.assertEqual(a, b, cmd)
        same_picture(self, new, ref, "after the commands")

    def test_snap(self):
        new, ref = pair(device=True)
        both((new, ref), lambda m: m.key(17))
        a, b = new.scpi(":SNAP?", raw=True, settle_ms=300), ref.scpi(":SNAP?", raw=True, settle_ms=300)
        self.assertEqual(len(a), 4 + 153600)
        self.assertEqual(a, b)


class SafeMode(unittest.TestCase):
    def test_back_held_while_switching_on(self):
        """The new image, the reference and the stock image are switched on with Back held for 4 s (the
        same RAM contents, the settings as an install leaves them). The two patched builds must be in
        safe mode; every key then draws what the stock image draws, and commands answer.
        The language: an install leaves the settings' language byte at 0, with which the stock image
        draws its multimeter and generator screens in Chinese and every patched build in English (all
        eight string tables are the English one). For the comparison with the stock image the byte is
        set to 1 = English on the three machines; that every English string then reads on the new
        image as on the stock image is the point of it (the 154 moved strings are among them)."""
        ms = {}
        for name in (NEW, REF, "stock"):
            S.need(S.PACKAGES[name])
            m = Machine(S.image(S.PACKAGES[name]), log=open(os.devnull, "w"))
            restart(m, back_ms=4000, until=14000)
            ms[name] = m
        new, ref, stock = ms[NEW], ms[REF], ms["stock"]
        for m in ms.values():
            self.assertEqual(m.rd8(LANGUAGE), 0)
            m.wr(LANGUAGE, b"\x01")
        self.assertEqual(new.rd32(S_BLOCK), MAGIC_SAFE)
        self.assertEqual(ref.rd32(S_BLOCK), MAGIC_SAFE)
        reply = new.scpi(":DECode?")
        self.assertTrue(reply.startswith("# safe mode: patch off until power-off build=" + new.image.build_id()) and reply.endswith("# end\n"), reply)
        self.assertEqual(new.scpi(":DECode? M"), reply)                          # the new query: the safe-mode line too
        ref.scpi(":DECode?")
        ref.scpi(":DECode? M")
        stock.wait_ms(new.ms - stock.ms)
        self.assertEqual((new.ms, ref.ms), (stock.ms, stock.ms))
        for cmd in ("*IDN?", ":CH1:DISPlay?", ":HORizontal:SCALe?", ":TRIGger:STATus?", ":MEASurement:CH1:MAX?", ":RUNNing?"):
            a = new.scpi(cmd)
            self.assertTrue(a and a == ref.scpi(cmd) == stock.scpi(cmd), f"{cmd}: {a!r}")
        new.scpi(":DECode X 1")                                                  # not accepted in safe mode
        ref.scpi(":DECode X 1")
        stock.scpi(":NOSUCH 1")
        self.assertEqual(new.rd8(MENUS), 0)
        n = 0
        rng = random.Random(5)
        for step in range(72):                                                   # stock menus, stock drawing: every key
            # (the stock System menu is only looked at, in the last steps: its soft keys make the scope a
            # USB drive or reset it, on every build alike)
            k = 5 if step % 9 == 0 else rng.choice([17, 6, 7, 15, 10, 1, 2, 3, 4, 11, 12, 13, 14, 8, 18, 16]) if step < 68 else (9, 8, 9, 8)[step - 68]
            if step == 68:
                while new.rd8(MODE) != 0:                                        # (back in scope mode first, the three alike)
                    for m in ms.values():
                        m.key(5, settle_ms=250)
            for m in ms.values():
                m.key(k, settle_ms=250 if k in (5, 16) else 120)
            same_picture(self, new, stock, f"safe mode, step {step}, key {k}: new against the stock image")
            same_picture(self, new, ref, f"safe mode, step {step}, key {k}: new against the reference")
            self.assertEqual(new.rd32(S_BLOCK), MAGIC_SAFE)
            n += 1
        self.assertEqual(new.fpga.w, stock.fpga.w)
        for m in ms.values():                                                    # ... and commands still answer after all that
            self.assertTrue(m.scpi("*IDN?").startswith("OWON,HDS2202S,"))
        self.assertTrue(new.scpi(":DECode?").startswith("# safe mode"))
        print(f"\n  safe mode: {n} keys, every picture the stock image's", file=sys.stderr)


class About(unittest.TestCase):
    def test_build_number_and_checksum(self):
        """The two things of the About list that belong to the image. The checksum is the firmware's CRC-32
        of the application slot (0x70800 bytes) continued over 0x177000 bytes of the FPGA's configuration
        flash (experiments/ram/strips/phase2/static4.py; the model gave the number the scope showed for
        the builds 2c and step 4). In the emulator that flash reads 0xFF."""
        new, ref = pair()
        want = zlib.crc32(b"\xff" * CFG_FLASH_LEN, zlib.crc32(new.image.data))
        self.assertEqual(new.rd32(CRC_WORD), want)
        self.assertEqual(ref.rd32(CRC_WORD), zlib.crc32(b"\xff" * CFG_FLASH_LEN, zlib.crc32(ref.image.data + b"\xff" * (S.SLOT_LEN - F.APP_LEN))))
        bit = F.read_file(os.path.join(S.ROOT, "extracted", "fpga_bitstream.bin"))

        def on_the_scope(app):
            return zlib.crc32(bit + b"\xff" * (CFG_FLASH_LEN - len(bit)), zlib.crc32(app + b"\xff" * (S.SLOT_LEN - len(app))))
        self.assertEqual(on_the_scope(ref.image.data), 0xB0AAB047)                # step 4: analysis/ui_menu_ledger.md
        for m in (new, ref):
            for k in [9] + [12] * 8 + [14]:                                      # System list, About >
                m.key(k, settle_ms=120)
        a, b = new.screenshot(), ref.screenshot()
        rows = sorted({i // 320 for i, (x, y) in enumerate(zip(a.indices, b.indices)) if x != y})
        cols = sorted({i % 320 for i, (x, y) in enumerate(zip(a.indices, b.indices)) if x != y})
        # only the values of the list's rows Checksum (text rows y 99..106) and Build (y 117..124) differ
        self.assertTrue(rows and set(rows) <= set(range(96, 110)) | set(range(114, 128)), rows)
        self.assertTrue(any(r < 110 for r in rows) and any(r > 110 for r in rows), rows)
        self.assertGreaterEqual(cols[0], S.PANEL[0])
        self.assertRegex(new.scpi(":DECode?"), r" build=" + new.image.build_id() + r"\n")
        print(f"\n  About: build {new.image.build_id()}; checksum in the emulator {want:08x}; on the scope "
              f"(FPGA flash = extracted/fpga_bitstream.bin) {on_the_scope(new.image.data):08x}", file=sys.stderr)


class FuzzSmoke(unittest.TestCase):
    def test_a_short_fuzz_run_each_way(self):
        S.need(S.PACKAGES[NEW], S.PACKAGES[REF])
        for strips in (False, True):
            lines = []
            c = fuzz5.run(S.PACKAGES[NEW], S.PACKAGES[REF], seed=77, steps=25, strips=strips, say=lines.append)
            self.assertEqual(c["bad"], 0, "\n".join(lines))
            self.assertEqual(c["ram_ranges"], {}, lines)
            self.assertGreater(c["pictures"], 200)


if __name__ == "__main__":
    unittest.main()
