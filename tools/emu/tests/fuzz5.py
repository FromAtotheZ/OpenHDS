"""Step 5 fuzz: the new image against the image that is on the scope, step for step (tools/emu). PC only.

    python tools/emu/tests/fuzz5.py [--seed N] [--steps N] [--strips] [--new PATH] [--ref PATH]
                                    [--out DIR] [--explore] [--quiet]

Two machines get the same random steps:
  A  the new build (default fw/build/step5a/Scope.upp: strings moved, code in the string pool, the
     application 0x70800 bytes long, `:DECode? M`)
  C  the reference: build 28892151 (fw/build/step4/Scope.upp), the image that is on the scope
The steps (adapted from experiments/ram/strips/phase2/fuzz4.py and off4.py, which are left as they
are): single keys of the panel (all 20, short and held), keys over USB, waits up to 11 s, commands
(queries of the stock tree, every `:DECode` word that does no harm, `:DECode? M`), a signal that
comes and goes, each of the six lists with rows and values, the Decode menu, the actions of the
Save list (wave and image files, setup save and recall, a reference), the System list's last rows
with About and Service, round trips through the multimeter (METER list, soft keys, the log, the
stock System menu) and stays in the generator (soft keys, arrows, output). A step may end in
multimeter or generator mode; the next ones then run there. With --strips both machines start with
Screen memory = Strips, `:DECode X 0 / X 1` are among the commands and the switch is put back on now
and then; without it strips come on only when a step chooses them in the System list's last row.

After every step, with both machines run on for the same three passes:
  1. the picture the FPGA last got, and how many pictures the step pushed;
  2. every FPGA register write of the step, in order, and every register's last value;
  3. the reply to every command of the step, byte for byte;
  4. the RAM: everything below the stock stack and the patch's block above it, but for the ranges
     listed in EXPECTED with the reason each may differ.
Nothing is masked in a picture or a reply. Two things are made equal on machine A instead, because
they belong to the image's identity and not to its behaviour (a test of their own shows them:
test_step5.About):
  - the build number: its eight digits, wherever they stand in A's emulated flash (the report's
    build=, the safe-mode line, the About list's row), are replaced by the reference's;
  - About's checksum, the firmware's CRC of its own flash: the word in RAM is copied from C after
    every step (as fuzz4.py does).
The reply to `:DECode? M` is the one thing that is new (C answers it with its report): it is left out
of the reply comparison and counted; everything else of that step is compared.
"""
import argparse
import os
import random
import struct
import sys
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import emu_support as S                            # noqa: E402
from tools.emu import FirmwareFault, Machine      # noqa: E402
from tools.emu import firmware as F               # noqa: E402

MODE, MENUS, CRC_WORD, S_BLOCK = 0x20001C60, 0x20001E4E, 0x200019E8, 0x2000FDE8
HEAD, AREA_MAGIC = 0x20005154, 0x57A1F00D           # strips: the head of the freed area (fw/strips.c)
STACK_LO = 0x2000F9E8
NODES = (0x20000D6C, 0x2000154C)                    # the stock SCPI tree's node records: {name, query, setter, children}
MENU_KEYS = [17, 6, 7, 15, 10, 9]                   # Trigger, CH, Hori, Measure, Save, System
KEYS = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 17, 18]
INJECT = [1, 2, 3, 4, 5, 6, 7, 8, 10, 11, 12, 13, 14, 15, 17, 18]
QUERIES = ["*IDN?", ":MODel?", ":CH1:DISPlay?", ":CH2:OFFSet?", ":CH1:SCALe?", ":HORizontal:SCALe?", ":ACQuire:DEPMem?",
           ":TRIGger:STATus?", ":TRIGger:SINGle:EDGe:LEVel?", ":MEASurement:CH1:MAX?", ":MEASurement:CH2:NWIDth?",
           ":MEASurement:DISPlay?", ":HORizontal:COUNter?", ":FUNCtion:FREQuency?", ":FUNCtion:LOAD?", ":FUNCtion?",
           ":DISPlay:BRIGhtness?", ":SHUTdown:TIMe?", ":RUNNing?", ":DMM:MEAS?", ":DMM:RANGe?", ":DMM:CONFigure?",
           ":DECode?", ":DECode?", ":NOSUCH?"]
COMMANDS = [":DECode TEST", ":DECode THEme 1", ":DECode THEme 2", ":DECode THEme 3", ":DECode THEme 4", ":DECode THEme 0",
            ":DECode RUN", ":DECode STOP", ":DECode PROTO UART", ":DECode PROTO DMX", ":DECode PROTO Meas", ":DECode PROTO FFT",
            ":DECode PROTO Math", ":DECode PROTO Mask", ":DECode PROTO I2C", ":DECode HUNT", ":DECode CH1", ":DECode CH2",
            ":DECode DIFF", ":DECode FILTER Any", ":DECode FILTER RDM", ":DECode LOG ON", ":DECode LOG OFF", ":DECode OPT 1",
            ":DECode BAUD 250000", ":DECode FORMAT 8N2", ":DECode LEARN", ":DECode GEN DMX", ":DECode GEN OFF",
            ":DECode COLour 5 F800", ":MEMory BOTH", ":MEMory CH1", ":CH1:SCALe 2V", ":CH1:SCALe 1V", ":CH1:OFFSet 1",
            ":CH1:OFFSet 0", ":CH2:DISPlay OFF", ":CH2:DISPlay ON", ":HORizontal:SCALe 200us", ":HORizontal:SCALe 1.0ms",
            ":ACQuire:DEPMem 8K", ":ACQuire:DEPMem 4K", ":MEASurement:DISPlay ON", ":MEASurement:DISPlay OFF", ":SERial 1"]
STRIP_COMMANDS = [":DECode X 1", ":DECode X 1", ":DECode X 0"]
NEW_QUERY = ":DECode? M"

# (from, to, why): RAM that may differ between the two builds
EXPECTED = [
    (0x20001934, 0x20001938, "the reading counter of `:DECode? M`: a word of the stock .bss that the stock firmware never uses (the last "
                             "record of the SCPI tree's link array; fw_api.h FW_SCPI_SPARE), 0 in C"),
    (NODES[0], NODES[1], "the stock SCPI node table in RAM: the addresses of our four handlers (query and setter of :SERial, :DECode, "
                         ":SNAP, :MEMory) in this build"),
    (CRC_WORD, CRC_WORD + 4, "About's checksum: the CRC of the image itself (copied from C after every step)"),
    (0x20001970, 0x20001974, "the multimeter's frame word, which no stock instruction reads: with the stock multimeter screen A marks a "
                             "frame it has counted for `:DECode? M` with 2, C leaves the parser's 1"),
    (0x20001BE9, 0x20001BEC, "three bytes the stock firmware never initialises: FUN_080421DC copies a 12-byte record from its stack to "
                             "0x20001BE0; its padding is whatever earlier calls left on the stack (return addresses of another build)"),
    (0x2000067C, 0x20000681, "pointer to the text of the last USB reply's last packet (a constant of the patch, as the safe-mode line, "
                             "has another address in another build) and that packet's length (the answer to `:DECode? M` is another "
                             "text in A than in C)"),
]
# ... and in the patch's own block 0x2000FDE8..0x2000FFFF (the state block S, then the other statics)
PATCH_EXPECTED = [
    (0x2000FFF4, 0x2000FFF8, "rbuf, the address of the line buffer of the last report on the handler's stack: after `:DECode? M` that "
                             "is meter_report's in A and decode_report's in C, two frames of different size"),
    (0x2000FFF8, 0x2000FFF9, "g_proto (packets.c), the protocol the packet routines were last told: C's answer to `:DECode? M` is its "
                             "report, which tells them the mode that is set (pkt_proto), A's answer does not touch them; decode, "
                             "overlay, serial output and report each set it again before they use it"),
]
PATCH_BLOCK = (S_BLOCK, S_BLOCK + 0x218)


def owns(m):
    """Strips draw the screen on this machine now."""
    return m.rd32(HEAD + 4) == AREA_MAGIC and m.rd8(MODE) == 0


def patch_flash(m, addr, data):
    """Change bytes of the emulated application flash on this machine only."""
    m.uc.mem_write(addr, bytes(data))
    m.uc.ctl_flush_tb()


def same_build_number(a, c):
    """Replace A's build number by C's wherever its digits stand in A's emulated flash. Returns the
    addresses. Both numbers have eight digits and stand in as many places."""
    new, ref = a.image.build_id().encode(), c.image.build_id().encode()
    assert len(new) == len(ref) == 8 and new != ref, (new, ref)
    at, places = 0, []
    while (at := a.image.data.find(new, at)) >= 0:
        places.append(F.BASE + at)
        at += 1
    assert places and len(places) == c.image.data.count(ref), (places, c.image.data.count(ref))
    for addr in places:
        patch_flash(a, addr, ref)
    return places


def ranges(addrs):
    out = []
    for a in addrs:
        if out and a == out[-1][1]:
            out[-1][1] = a + 1
        else:
            out.append([a, a + 1])
    return out


def ram_diff(a, c, lo, hi, expected=()):
    ra, rc = a.rd(lo, hi - lo), c.rd(lo, hi - lo)
    if ra == rc:
        return []
    return [lo + k for k in range(hi - lo) if ra[k] != rc[k] and not any(x <= lo + k < y for x, y, _ in expected)]


class Pair:
    compare_new_query = False                       # (fuzz5b.py: both builds have `:DECode? M`, so its reply is compared too)

    def __init__(self, new, ref, strips=False, quiet=True):
        log = open(os.devnull, "w") if quiet else None
        self.a = Machine(S.image(new), log=log)
        self.c = Machine(S.image(ref), log=log)
        self.digits = same_build_number(self.a, self.c)
        self.strips = strips
        self.boot = (self.a.snapshot(), self.c.snapshot())
        self.replies, self.new_queries, self.fault = [], 0, None
        self.start()

    def start(self):
        self.a.restore(self.boot[0])
        self.c.restore(self.boot[1])
        self.fault = None
        self.scpi(":DECode X 1" if self.strips else ":DECode?")
        self.both(lambda m: m.wait_ms(600))

    # ---- doing the same on both; a fault on one machine only is a difference ---------------------
    def both(self, fn):
        if self.fault:
            return
        out = []
        for m in (self.a, self.c):
            try:
                out.append(("ok", fn(m)))
            except (FirmwareFault, RuntimeError) as e:
                out.append(("fault", str(e).splitlines()[0][:150]))
        if out[0][0] == "fault" or out[1][0] == "fault":
            self.fault = (out[0], out[1])
        return out

    def k(self, n, hold=60, settle=90):
        self.both(lambda m: m.key(n, hold_ms=hold, settle_ms=settle))
        return f"key {n}" + (f":{hold}" if hold != 60 else "")

    def inject(self, n):
        self.both(lambda m: m.inject_key(n))
        return f"inject {n}"

    def scpi(self, text):
        out = self.both(lambda m: m.scpi(text, raw=True))
        if out and out[0][0] == out[1][0] == "ok":
            if text == NEW_QUERY:
                self.new_queries += 1
            if text == NEW_QUERY and not self.compare_new_query:
                pass
            else:
                self.replies.append((text, out[0][1], out[1][1]))
        return f"scpi {text}"

    def wait(self, ms):
        self.both(lambda m: m.wait_ms(ms))
        return f"wait {ms}"

    def mode(self):
        return self.a.rd8(MODE)

    def to_scope(self, did):
        for _ in range(3):
            if self.mode() == 0 or self.fault:
                break
            did.append(self.k(5, settle=150))

    # ---- the steps -------------------------------------------------------------------------------
    def step(self, rng):
        r = rng.random()
        did = []
        if r < 0.15:                                # one key of the panel
            k = rng.choice(KEYS + [16, 19, 20])
            hold = 60 if rng.random() < 0.85 else rng.choice((400, 800, 1500))
            return self.k(k, hold=hold, settle=200 if k in (5, 16) else 90)
        if r < 0.22:                                # a key over USB
            return self.inject(rng.choice(INJECT))
        if r < 0.31:
            return self.wait(rng.choice((30, 100, 300, 1000, 1000, 3200, 3200, 6000, 11000)))
        if r < 0.48:                                # a command: a query, a setting, the new query, the strips switch
            x = rng.random()
            if x < 0.40:
                return self.scpi(rng.choice(QUERIES))
            if x < 0.52:
                return self.scpi(NEW_QUERY)
            if x < 0.62 and self.strips:
                return self.scpi(rng.choice(STRIP_COMMANDS))
            return self.scpi(rng.choice(COMMANDS))
        if r < 0.50:
            v = not self.a.fpga.trigger
            self.a.fpga.trigger = self.c.fpga.trigger = v
            return f"signal {'on' if v else 'off'}"
        if r < 0.62:                                # a list: its key, rows down, left / right, perhaps Back
            did.append(self.k(rng.choice(MENU_KEYS)))
            for _ in range(rng.randrange(0, 12)):
                did.append(self.k(12, settle=60))
            for _ in range(rng.randrange(0, 4)):
                did.append(self.k(rng.choice((13, 14, 14)), settle=120))
            if rng.random() < 0.35:
                did.append(self.k(8))
            return "list: " + " ".join(did)
        if r < 0.67:                                # the Decode menu: Save list, first row, right
            did.append(self.k(10))
            did.append(self.k(14, settle=150))
            for _ in range(rng.randrange(0, 12)):
                did.append(self.k(12, settle=60))
            for _ in range(rng.randrange(0, 4)):
                did.append(self.k(rng.choice((13, 14, 14)), settle=120))
            if rng.random() < 0.4:
                did.append(self.k(rng.choice((8, 1, 2, 3, 4))))
            return "decode menu: " + " ".join(did)
        if r < 0.73:                                # an action of the Save list (rows 4 file, 7 setup, 8 recall) or of References
            did.append(self.k(10))
            what = rng.choice(("file", "file", "setup", "recall", "ref"))
            if what == "file":
                for _ in range(rng.randrange(0, 3)):          # file type / name / source first
                    did.append(self.k(12, settle=60))
                    did.append(self.k(rng.choice((13, 14)), settle=100))
                    did.append(self.k(11, settle=60))
            row = {"file": 4, "setup": 7, "recall": 8, "ref": 5}[what]
            for _ in range(row):
                did.append(self.k(12, settle=60))
            did.append(self.k(14, settle=200))
            if what == "ref":
                for _ in range(rng.randrange(0, 4)):
                    did.append(self.k(12, settle=60))
                did.append(self.k(14, settle=200))
            did.append(self.wait(rng.choice((300, 900, 2500))))
            return f"save {what}: " + " ".join(did)
        if r < 0.84:                                # the multimeter: its list, soft keys, the log, the new query, the stock System menu
            if rng.random() < 0.3:                  # ... entered with a scope list open
                did.append(self.k(rng.choice(MENU_KEYS)))
                for _ in range(rng.randrange(0, 4)):
                    did.append(self.k(12, settle=60))
            self.to_scope(did)
            did.append(self.k(5, settle=200))
            for _ in range(rng.randrange(1, 5)):
                n = rng.random()
                if n < 0.35:                        # the METER list: an arrow opens it
                    did.append(self.k(rng.choice((11, 12)), settle=120))
                    for _ in range(rng.randrange(0, 8)):
                        did.append(self.k(12, settle=60))
                    for _ in range(rng.randrange(0, 3)):
                        did.append(self.k(rng.choice((13, 14)), settle=120))
                    if rng.random() < 0.4:
                        did.append(self.k(8))
                elif n < 0.60:                      # a function or its stock key (F1..F4, Save = log, Run/Stop = hold, Trigger = REL, Measure = range, Auto)
                    did.append(self.k(rng.choice((1, 2, 3, 4, 10, 18, 17, 15, 16)), settle=200))
                elif n < 0.72:
                    did.append(self.scpi(NEW_QUERY))
                elif n < 0.82:
                    did.append(self.scpi(rng.choice((":DMM:MEAS?", ":DMM:RANGe?", ":DECode?", ":DMM:CONFigure?"))))
                elif n < 0.90:                      # the stock System menu on the stock screen, and back
                    did.append(self.k(9, settle=150))
                    did.append(self.k(rng.choice((8, 1, 2, 8)), settle=150))
                    did.append(self.k(8, settle=150))
                else:
                    did.append(self.inject(rng.choice((11, 12, 13, 14, 8, 10))))
                did.append(self.wait(rng.choice((90, 300, 900, 2000))))
            if rng.random() < 0.75:
                did.append(self.k(5, settle=200))   # the generator
                did.append(self.k(5, settle=200))   # the scope again
                self.to_scope(did)
            return "meter: " + " ".join(did)
        if r < 0.92:                                # the generator: soft keys, arrows, output, its System menu
            self.to_scope(did)
            did.append(self.k(5, settle=200))
            did.append(self.k(5, settle=200))
            for _ in range(rng.randrange(1, 7)):
                n = rng.random()
                if n < 0.55:
                    did.append(self.k(rng.choice((1, 2, 3, 4, 11, 12, 13, 14, 8)), settle=150))
                elif n < 0.70:
                    did.append(self.k(rng.choice((18, 16, 6, 7, 15, 17, 10)), settle=200))
                elif n < 0.80:
                    did.append(self.k(9, settle=150))
                elif n < 0.92:
                    did.append(self.scpi(rng.choice((":FUNCtion?", ":FUNCtion:FREQuency?", ":FUNCtion:LOAD?", NEW_QUERY, ":DECode?"))))
                else:
                    did.append(self.wait(rng.choice((300, 1200))))
            if rng.random() < 0.75:
                did.append(self.k(5, settle=200))
                self.to_scope(did)
            return "generator: " + " ".join(did)
        self.to_scope(did)                          # the System list: its last rows (Meter screen, Screen memory), About, Service
        did.append(self.k(9))
        for _ in range(rng.choice((8, 9, 10, 10, 11, 11))):
            did.append(self.k(12, settle=50))
        for _ in range(rng.randrange(1, 4)):
            did.append(self.k(rng.choice((13, 14, 14, 12)), settle=150))
        if rng.random() < 0.5:
            did.append(self.k(8))
        return "system rows: " + " ".join(did)


def start_check(p):
    """Before the first step: the stock SCPI node table in RAM differs in our 8 handler words, no more."""
    nodes_a, nodes_c = p.a.rd(*[NODES[0], NODES[1] - NODES[0]]), p.c.rd(*[NODES[0], NODES[1] - NODES[0]])
    words = [k for k in range(0, len(nodes_a), 4) if nodes_a[k:k + 4] != nodes_c[k:k + 4]]
    assert len(words) == 8 and all(k % 16 in (4, 8) for k in words), words


def run(new, ref, seed, steps, strips=False, explore=False, say=print, out_dir=None, pair=Pair, expected=None,
        patch_expected=None, start=start_check, each_step=None):
    """pair, expected, patch_expected, start, each_step: for fuzz5b.py (another pair of builds, what may
    differ between them, a check before the first step, and one after every step that returns the
    names of what is wrong)."""
    expected = EXPECTED if expected is None else expected
    patch_expected = PATCH_EXPECTED if patch_expected is None else patch_expected
    """Returns a dict of counts; 'bad' = steps with a difference."""
    rng = random.Random(seed)
    p = pair(new, ref, strips=strips)
    start(p)
    c = {"steps": 0, "bad": 0, "ended": 0, "pictures": 0, "writes": 0, "replies": 0, "new_queries": 0, "strips": 0,
         "mode": [0, 0, 0], "kinds": {}, "saved": 0}
    seen = {}
    hist = []
    t0 = time.time()
    for i in range(steps):
        p.a.fpga.watch, p.c.fpga.watch = [], []
        fa, fc = p.a.fpga.frames, p.c.fpga.frames
        p.replies = []
        mode0 = p.mode()
        what = p.step(rng)
        if not p.fault:
            if p.mode() != 0 and rng.random() < 0.35:   # (most steps that end in another mode leave the next one there)
                extra = []
                p.to_scope(extra)
                what += " | back: " + " ".join(extra)
            menus = p.a.rd8(MENUS)
            if menus == 1 and rng.random() < 0.3:       # Menus = Stock: back to List on both after a while
                p.both(lambda m: m.wr(MENUS, bytes([0])))
            elif menus == 0 and strips and p.mode() == 0 and rng.random() < 0.3:
                what += " | " + p.scpi(":DECode X 1")
            p.both(lambda m: m.run_pass(3))
        hist.append(what)
        c["steps"] += 1
        c["mode"][mode0 if mode0 < 3 else 0] += 1
        kind = what.split(":")[0].split(" ")[0]
        c["kinds"][kind] = c["kinds"].get(kind, 0) + 1
        if p.fault:
            fault_a, fault_c = p.fault
            if fault_a != fault_c:
                c["bad"] += 1
                say(f"step {i}: DIFFERENCE: the machines did not end alike after {what[:200]!r}: A {fault_a}, C {fault_c}")
            else:
                c["ended"] += 1
                say(f"step {i}: both runs ended the same way ({fault_a[1]}) after {what[:120]!r}; both start again")
            p.start()
            hist.append("-- restart --")
            continue
        p.a.wr(CRC_WORD, p.c.rd(CRC_WORD, 4))
        wa, wc = p.a.fpga.watch, p.c.fpga.watch
        c["writes"] += len(wa)
        c["pictures"] += p.a.fpga.frames - fa
        c["replies"] += len(p.replies)
        c["strips"] += owns(p.a) and owns(p.c)
        same_pic = p.a.fpga.frame == p.c.fpga.frame and p.a.fpga.frames - fa == p.c.fpga.frames - fc
        same_fpga = wa == wc and p.a.fpga.w == p.c.fpga.w
        bad_replies = [(cmd, ra, rc) for cmd, ra, rc in p.replies if ra != rc]
        d = ram_diff(p.a, p.c, F.RAM_LO, STACK_LO, expected) + ram_diff(p.a, p.c, *PATCH_BLOCK, patch_expected)
        extra = each_step(p) if each_step else []
        for lo, hi in ranges(d):
            seen.setdefault((lo, hi), (i, what[:70]))
        if not (same_pic and same_fpga and not bad_replies and (explore or not d)) or owns(p.a) != owns(p.c) or extra:
            c["bad"] += 1
            first = next((k for k in range(min(len(wa), len(wc))) if wa[k] != wc[k]), None)
            where = ", ".join(f"{lo:#x}..{hi - 1:#x}" for lo, hi in ranges(d)[:8])
            say(f"step {i}: DIFFERENCE after {what[:220]!r}: picture {'=' if same_pic else 'DIFFERS'} "
                f"({p.a.fpga.frames - fa} / {p.c.fpga.frames - fc} pushed), FPGA traffic {'=' if same_fpga else 'DIFFERS'} "
                f"({len(wa)} / {len(wc)} writes{'' if first is None else f', first at write {first}: {wa[first]} / {wc[first]}'}), "
                f"replies {'=' if not bad_replies else 'DIFFER: ' + repr(bad_replies[0])[:300]}, RAM differs at [{where}], "
                f"strips {owns(p.a)} / {owns(p.c)}, mode {p.mode()}{'; ' + '; '.join(extra) if extra else ''}; "
                f"last steps: {[h[:80] for h in hist[-4:]]}")
            if out_dir and c["saved"] < 6 and not same_pic:
                c["saved"] += 1
                os.makedirs(out_dir, exist_ok=True)
                p.a.screenshot().save(os.path.join(out_dir, f"fuzz5_seed{seed}_step{i}_new.png"))
                p.c.screenshot().save(os.path.join(out_dir, f"fuzz5_seed{seed}_step{i}_ref.png"))
            if not explore:
                p.start()
                hist.append("-- restart --")
    c["new_queries"] = p.new_queries
    c["seconds"] = time.time() - t0
    c["ram_ranges"] = {f"{lo:#010x}..{hi - 1:#010x}": v for (lo, hi), v in sorted(seen.items())}
    c["digits"] = p.digits
    return c


def summary(seed, strips, c):
    return (f"seed {seed}{' strips' if strips else ''}: {c['steps']} steps (begun in scope / generator / multimeter mode: "
            f"{c['mode'][0]} / {c['mode'][1]} / {c['mode'][2]}; {c['strips']} ended with strips drawing), "
            f"{c['bad']} steps with a difference, {c['ended']} runs ended on both machines alike; compared: {c['pictures']} pictures, "
            f"{c['writes']} FPGA register writes, {c['replies']} replies; `:DECode? M` sent {c['new_queries']} times; "
            f"step kinds {dict(sorted(c['kinds'].items()))}; {c['seconds']:.0f} s")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--steps", type=int, default=200)
    ap.add_argument("--strips", action="store_true", help="both machines start with Screen memory = Strips")
    ap.add_argument("--new", default=S.PACKAGES["step5a"])
    ap.add_argument("--ref", default=S.PACKAGES["step4"])
    ap.add_argument("--out", default=None, help="folder for the log and for pictures of differences")
    ap.add_argument("--explore", action="store_true", help="go on after a difference; list every RAM range that differed")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()
    log = None
    if args.out:
        os.makedirs(args.out, exist_ok=True)
        log = open(os.path.join(args.out, f"fuzz5_seed{args.seed}{'_strips' if args.strips else ''}.log"), "w", encoding="utf-8")

    def say(text):
        if log:
            log.write(text + "\n")
            log.flush()
        if not args.quiet:
            print(text, flush=True)
    say(f"new {os.path.relpath(args.new, S.ROOT)}, reference {os.path.relpath(args.ref, S.ROOT)}")
    say("RAM left out of the comparison:")
    for lo, hi, why in EXPECTED + PATCH_EXPECTED:
        say(f"  {lo:#010x}..{hi - 1:#010x}  {why}")
    c = run(args.new, args.ref, args.seed, args.steps, strips=args.strips, explore=args.explore, say=say, out_dir=args.out)
    say(f"build number: {len(c['digits'])} places in A's flash made the reference's ({', '.join(f'{a:#x}' for a in c['digits'])})")
    if args.explore or c["ram_ranges"]:
        say("RAM ranges outside the list that differed at the end of a step (first step, what it was):")
        for k, (i, what) in c["ram_ranges"].items():
            say(f"  {k}  step {i}: {what}")
    say(summary(args.seed, args.strips, c))
    return 1 if c["bad"] else 0


if __name__ == "__main__":
    sys.exit(main())
