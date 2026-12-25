#!/usr/bin/env python3
"""The patch built for OWON's V4.10.0 program ("A08", tools/build_patch.py --target a08) in the emulator, against
stock A08 and against the patch on its own program ("A05"). PC only; not a unittest (the unittests of this folder
are A05's and stay what they are); nothing is sent to a scope.

    python tools/emu/tests/a08_patched.py [section ...] [--out analysis/emu_a08/patched] [--steps N] [--no-cache]

    --p8 fw/build_a08/usb/Scope.upp            the patched A08 package
    --p5 fw/build_targets_check/usb/Scope.upp  the patched A05 package, built from the same sources (the same build id:
                                               build_patch.py --out fw/build_targets_check --build-id <p8's id>)
    --s8 owon_firmwares/Scope.upp              stock A08
    --no-cache                                 boot every machine from the reset vector (tools/emu/.cache not used)

The run starts by naming both patched packages (path, build id, SHA-256). Their build ids must be the same: a pair
from different sources (a stale --p5) is a failure of its own, named first, and every difference below may then be
the sources' and not the programs'. (2026-12-12: the default --p5 still held build 29377627 while --p8 was 29860315.)

All machines are an HDS2102S (factory block HDS2102S_LS / HDS2102S, version text V4.10.0, serial 00000000, language
English), so that the same model runs both programs. Sections (all by default):

  boot     patched A08 starts, sets itself up, and with nothing pressed draws stock A08's picture
  safe     switched on with Back held: safe mode; 72 keys, every picture stock A08's; the same FPGA registers
  walk     the lists and screens, patched A05 beside patched A08: every picture compared
  stockmenus  Menus = Stock: the stock soft-key menus and our Decode menu drawn into the stock bar (label regions)
  fuzz     random keys (panel and `:DECode KEY`), strips off and on: every picture compared
  strips   patched A08 with strips on beside itself with strips off: the same pictures; set_pixel calls per frame
  probe    the probe ratio rows against the stock program's own names (A08 has 20X and 0.05 V/A)
  keys     `:DECode KEY` arrows with no list open; a key that arrives while a stock confirmation waits
  files    wave file with strips on (our writer) and off (the stock routine): the same drive; setup save / recall
  keep     the first start after an install: settings kept (keepset), against stock A08's reset; a settings file
           of the other program is refused by the stock load
  decode   plog_shots / details_shots / pulse_shots / lane_shots / key_frames (recorded captures fed to the emulated
           sample FIFOs and decoded by the ARM code) on both packages: the same pictures and reports?
  update   `:DECode REBOOT` and `:DECode UPDATE`: armed (parameter page, USB as the drive, settings saved), then the jump
           into the bootloader, where the emulator ends
  stack    how deep the stock stack goes: idle, Auto, a decode, the lists with strips

Writes <out>/summary.txt (what this run printed) and a picture pair for every step that differs
(<out>/diff_<section>_<n>.png: left patched A05 or stock A08, right patched A08, below the pixels that differ).
Exit code 0 = no fault and no difference that is not on the expected list, 1 otherwise.
"""
import argparse
import os
import random
import re
import struct
import sys
import zlib

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.dont_write_bytecode = True

from PIL import Image, ImageDraw                              # noqa: E402
from unicorn import UC_HOOK_CODE                              # noqa: E402
from tools.emu import Machine, FirmwareFault, load_image      # noqa: E402
from tools.emu import firmware as F                           # noqa: E402
import targets                                                # noqa: E402

MODEL, VERSION, SERIAL = ("HDS2102S_LS", "HDS2102S"), "V4.10.0", "00000000"
T8 = targets.load("a08")
MAGIC_SAFE = 0x5AFE5AFE
PARAM = 0x0807D000
SLOT_LEN = 0x70800
CFG_FLASH_LEN = 0x177000                 # what the firmware's checksum reads of the FPGA's configuration flash (0xFF here)
LOG = open(os.devnull, "w")
START = __import__("time").time()
OUT, LINES, FAILS = None, [], []
CACHE = True                             # --no-cache: every machine boots from the reset vector


def say(text=""):
    print(text, flush=True)
    LINES.append(text)


def fail(text):
    FAILS.append(text)
    say("  ** " + text)


def addr(m, a05):
    """An address the sources name as a05 has it, in this machine's program (tools/targets/a08.py)."""
    if m.t.name == "A05":
        return a05
    for table in (T8.FW_RAM, T8.FW_ROUTINES, T8.FW_FLASH, T8.FW_EXTRA):
        if a05 in table:
            return table[a05]
    raise KeyError(hex(a05))


def mk(path, boot=True, cache=True):
    m = Machine(load_image(path), model=MODEL, version=VERSION, serial=SERIAL, log=LOG, boot=boot, cache=cache and CACHE)
    if boot:
        english(m)
    return m


def english(m):
    m.wr(m.t.SETTINGS + 8, b"\x01")      # the language byte: an install leaves 0, with which the stock program draws Chinese


def power_on(m, hold=(), hold_ms=4000, until=14000, seed=7):
    """Switch off and on: noise in all of the RAM, the start from the reset vector, these keys held for the first hold_ms."""
    m.wr(F.RAM_LO, random.Random(seed).randbytes(F.RAM_SIZE))
    m.reset()
    hold = tuple(hold)
    for k in hold:
        m.gpio.keys.add(k)
    m._skip = None
    if m._run() != m.t.MAIN_LOOP:
        raise RuntimeError("start-up did not reach the main loop")
    m.booted = True
    while m.ms < until:
        if hold and m.ms >= hold_ms:
            for k in hold:
                m.gpio.keys.discard(k)
            hold = ()
        m.run_pass()
    for k in hold:
        m.gpio.keys.discard(k)


def differ(a, b):
    pa, pb = a.screenshot(), b.screenshot()
    n = sum(1 for x, y in zip(pa.indices, pb.indices) if x != y)
    return n, pa, pb, pa.palette565 == pb.palette565


def save_pair(name, label, pa, pb, names):
    w, h = 640, 480
    img = Image.new("RGB", (2 * w + 30, h + 240 + 70), "white")
    d = ImageDraw.Draw(img)
    d.text((10, 6), label, fill="black")
    for j, (pic, title) in enumerate(zip((pa, pb), names)):
        d.text((10 + j * (w + 10), 22), title, fill="black")
        img.paste(pic.image().convert("RGB").resize((w, h)), (10 + j * (w + 10), 38))
    diff = bytes(255 if x != y else 0 for x, y in zip(pa.indices, pb.indices))
    d.text((10, h + 46), f"UI layer: {sum(1 for v in diff if v)} of 76800 pixels differ (white below)", fill="black")
    img.paste(Image.frombytes("L", (320, 240), diff).convert("RGB"), (10, h + 62))
    img.save(os.path.join(OUT, name))


class Pair:
    """Two machines taking the same steps; every picture compared."""

    def __init__(self, section, a, b, names, expected=None):
        self.section, self.a, self.b, self.names = section, a, b, names
        self.steps = self.bad = self.saved = self.transient = 0
        self.expected = expected or (lambda label: False)
        self.worst = []

    def do(self, fn, label, compare=True):
        for m in (self.a, self.b):
            fn(m)
        if compare:
            self.compare(label)

    def key(self, k, label=None, settle=None, compare=True):
        settle = settle or (250 if k in (5, 16) else 120)
        self.do(lambda m: m.key(k, settle_ms=settle), label or f"key {k}", compare)

    def inject(self, k, label=None, compare=True):
        self.do(lambda m: m.inject_key(k), label or f":DECode KEY {k}", compare)

    def scpi(self, text, compare=True):
        ra, rb = self.a.scpi(text), self.b.scpi(text)
        if compare:
            self.compare(text)
        return ra, rb

    def wait(self, ms, label=None, compare=True):
        self.do(lambda m: m.wait_ms(ms), label or f"wait {ms} ms", compare)

    def compare(self, label):
        self.steps += 1
        n, pa, pb, pal = differ(self.a, self.b)
        if n or not pal:
            exp = self.expected(label)
            if not exp:                   # the same picture 1.5 s later, from this very state? Then the two only differ in when
                sa, sb = self.a.snapshot(), self.b.snapshot()
                for m in (self.a, self.b):
                    m.wait_ms(1500)
                later = differ(self.a, self.b)
                self.a.restore(sa)
                self.b.restore(sb)
                if not later[0] and later[3]:
                    exp = "transient"
                    self.transient += 1
            if not exp:
                self.bad += 1
                self.worst.append((n, label))
            if self.saved < 12:
                self.saved += 1
                name = f"diff_{self.section}_{self.steps:03d}.png"
                save_pair(name, f"{self.section} step {self.steps}: {label}", pa, pb, self.names)
                say(f"    step {self.steps:3} {label}: {n} pixels differ{'' if pal else ', palettes differ'}"
                    f"{' (gone 1.5 s later: a matter of when)' if exp == 'transient' else ' (expected)' if exp else ''} -> {name}")
            elif not exp:
                say(f"    step {self.steps:3} {label}: {n} pixels differ")
        return n

    def done(self, what):
        say(f"  {what}: {self.steps} pictures compared, {self.bad} differ" + (" unexpectedly" if self.bad else "") +
            (f"; {self.transient} more differed for a moment (equal again 1.5 s later from the same state)" if self.transient else ""))
        if self.bad:
            fail(f"{self.section}: {self.bad} of {self.steps} pictures differ ({what})")


# ---- sections ------------------------------------------------------------------------------------------------------

def sec_boot(a):
    say("boot: patched A08 from the reset vector")
    p8, s8 = mk(a.p8), mk(a.s8)
    say(f"  image {os.path.relpath(a.p8, ROOT)}: {len(p8.image.data)} bytes, crc32 {p8.image.crc32:#010x}, build {p8.image.build_id()}, "
        f"program {p8.image.target.name}, patched {p8.image.patched}, :DECode node {p8.image.has_decode_node}")
    say(f"  booted {p8.booted}, patch set up {p8.patch_ready} (state block at {p8.t.PATCH_STATE:#x}: {p8.rd32(p8.t.PATCH_STATE):#010x}), "
        f"emulator notes {p8.notes or 'none'}, FPGA registers outside the model {sorted(p8.fpga.unknown) or 'none'}")
    if not (p8.booted and p8.patch_ready and p8.image.patched and p8.image.has_decode_node) or p8.notes or p8.fpga.unknown:
        fail("boot: patched A08 did not come up clean")
    say(f"  ms / passes / frames: patched {p8.ms} / {p8.passes} / {p8.fpga.frames}, stock {s8.ms} / {s8.passes} / {s8.fpga.frames}")
    say(f"  *IDN? {p8.scpi('*IDN?').strip()!r} (stock {s8.scpi('*IDN?').strip()!r})")
    say(f"  :DECode? {p8.scpi(':DECode?').splitlines()[0]}")
    for m in (p8, s8):
        m.wait_ms(600)
    n, pa, pb, pal = differ(s8, p8)
    say(f"  nothing pressed: {n} pixels differ from stock A08, palettes {'equal' if pal else 'DIFFER'}")
    if n or not pal:
        save_pair("diff_boot.png", "booted, nothing pressed", pa, pb, ["stock A08", "patched A08"])
        fail("boot: the idle picture is not stock A08's")
    w8, ws = list(p8.fpga.w), list(s8.fpga.w)
    d = [r for r in range(len(w8)) if w8[r] != ws[r]]
    say(f"  FPGA registers whose last written value differs from stock A08's: {[hex(r) for r in d] or 'none'}")


def sec_safe(a):
    say("safe: switched on with Back held for 4 s (the same RAM noise, an empty drive: a first start)")
    p8, s8 = mk(a.p8, boot=False, cache=False), mk(a.s8, boot=False, cache=False)
    for m in (p8, s8):
        power_on(m, hold=(8,), hold_ms=4000, until=14000)
        english(m)
    magic = p8.rd32(p8.t.PATCH_STATE)
    reply = p8.scpi(":DECode?")
    say(f"  state block {magic:#010x} ({'MAGIC_SAFE' if magic == MAGIC_SAFE else 'NOT safe mode'}); :DECode? -> {reply.splitlines()[0]!r}")
    if magic != MAGIC_SAFE or not reply.startswith("# safe mode"):
        fail("safe: not in safe mode")
    s8.wait_ms(p8.ms - s8.ms)
    for cmd in ("*IDN?", ":CH1:DISPlay?", ":HORizontal:SCALe?", ":TRIGger:STATus?", ":MEASurement:CH1:MAX?", ":RUNNing?", ":CH1:PROBe?"):
        x, y = p8.scpi(cmd), s8.scpi(cmd)
        if x != y or not x:
            fail(f"safe: {cmd} -> {x!r}, stock {y!r}")
    p8.scpi(":DECode X 1")                # not accepted in safe mode
    s8.scpi(":NOSUCH 1")
    pr = Pair("safe", s8, p8, ["stock A08", "patched A08, safe mode"])
    rng = random.Random(5)
    for step in range(72):
        k = 5 if step % 9 == 0 else rng.choice([17, 6, 7, 15, 10, 1, 2, 3, 4, 11, 12, 13, 14, 8, 18, 16]) if step < 68 else (9, 8, 9, 8)[step - 68]
        if step == 68:
            while p8.mode != 0:
                pr.key(5, compare=False)
        pr.key(k, f"key {k} ({F.KEY_NAMES[k]})")
        if p8.rd32(p8.t.PATCH_STATE) != MAGIC_SAFE:
            fail(f"safe: left safe mode at step {step}")
            break
    pr.done("safe mode, every key, against stock A08")
    w8, ws = list(p8.fpga.w), list(s8.fpga.w)
    d = [r for r in range(len(w8)) if w8[r] != ws[r]]
    say(f"  FPGA registers whose last written value differs from stock A08's after the walk: {[hex(r) for r in d] or 'none'}")
    if d:
        fail("safe: FPGA register values differ from stock A08's")
    say(f"  commands still answer: *IDN? {p8.scpi('*IDN?').strip()!r}; :DECode? {p8.scpi(':DECode?').splitlines()[0][:40]!r}")
    # a warm restart: on a08 the state block is in RAM that the start-up code zeroes, so safe mode does not outlive it
    p8.reset()
    p8._skip = None
    p8._run()
    p8.booted = True
    while p8.ms < 14000:
        p8.run_pass()
    say(f"  after a restart without power-off and without Back: state block {p8.rd32(p8.t.PATCH_STATE):#010x} "
        f"(a05 keeps MAGIC_SAFE over a restart: its block is above the stack, not zeroed)")


WALK = [
    ("Trigger list", [17]), ("down", [12]), ("down", [12]), ("Source: right", [14]), ("Source: left", [13]), ("down", [12]),
    ("Slope: right", [14]), ("down", [12]), ("Sweep: right", [14]), ("Sweep: right", [14]), ("Sweep: right", [14]), ("up x4", [11] * 4),
    ("Level: right", [14]), ("Level: left", [13]), ("Back", [8]),
    ("CH list", [6]), ("V/div: right", [14]), ("V/div: left", [13]), ("down", [12]), ("Position: right", [14]), ("down", [12]),
    ("Zero: right", [14]), ("down", [12]), ("Coupling: right", [14]), ("Coupling: left", [13]), ("down x4", [12] * 4),
    ("down x2", [12] * 2), ("right", [14]), ("left", [13]), ("Back", [8]),
    ("CH again (CH2)", [6, 6]), ("Back", [8]),
    ("Hori list", [7]), ("Time base: right", [14]), ("Time base: left", [13]), ("down", [12]), ("Position: right", [14]),
    ("down x2", [12] * 2), ("right", [14]), ("left", [13]), ("down x2", [12] * 2), ("right", [14]), ("left", [13]), ("Back", [8]),
    ("Measure list", [15]), ("right", [14]), ("down", [12]), ("right", [14]), ("down", [12]), ("right", [14]), ("down x3", [12] * 3),
    ("right", [14]), ("Back", [8]), ("Back", [8]),
    ("Save list", [10]), ("down", [12]), ("down", [12]), ("right", [14]), ("down x3", [12] * 3), ("Back", [8]),
    ("System list", [9]), ("down x3", [12] * 3), ("Brightness: left", [13]), ("Brightness: right", [14]), ("down x3", [12] * 3),
    ("down x4", [12] * 4), ("Back", [8]),
    ("F1 (stock soft key bar?)", [1]), ("Back", [8]), ("F4", [4]), ("Back", [8]),
    ("Run/Stop", [18]), ("Run/Stop", [18]),
    ("arrows, no list: right", [14]), ("left", [13]), ("up", [11]), ("down", [12]),
    ("Mode: multimeter", [5]), ("meter: down", [12]), ("meter: right", [14]), ("meter: F1", [1]), ("meter: F2", [2]), ("meter: F3", [3]),
    ("meter: F4", [4]), ("meter: Save", [10]), ("meter: Back", [8]), ("meter: System", [9]), ("down x2", [12] * 2), ("Back", [8]),
    ("Mode: generator", [5]), ("generator: F1", [1]), ("generator: right", [14]), ("generator: F4", [4]), ("Back", [8]),
    ("Mode: scope", [5]),
    ("Auto", [16]),
]


def walk(pr, steps=WALK):
    for label, keys in steps:
        for k in keys[:-1]:
            pr.key(k, compare=False)
        pr.key(keys[-1], label)


def sec_walk(a):
    say("walk: the lists and screens, patched A05 beside patched A08 (same sources, same build id)")
    p5, p8 = mk(a.p5), mk(a.p8)
    pr = Pair("walk", p5, p8, ["patched A05", "patched A08"])
    pr.compare("booted")
    walk(pr)
    pr.done("lists, multimeter, generator, Auto")
    # About: the version text and serial are the same here; the checksum is each image's own
    pr2 = Pair("about", p5, p8, ["patched A05", "patched A08"], expected=lambda label: label.startswith("About"))
    about = next(i for i, l in enumerate(rows(p8, "SYSTEM")) if l.split("|")[1] == "About")
    for label, keys in [("System list", [9]), ("down to About", [12] * about), ("About (right)", [14]), ("About: down", [12]), ("Back", [8]), ("Back", [8])]:
        for k in keys[:-1]:
            pr2.key(k, compare=False)
        pr2.key(keys[-1], label)
    say(f"  rows of the open lists read over USB (`:DECode? R`), A05 against A08:")
    for name in ("TRIGGER", "CH", "HORIZONTAL", "MEASURE", "SAVE", "REFERENCES", "SYSTEM", "ABOUT", "DECODE", "METER"):
        ra, rb = pr2.scpi(f":DECode? R {name}", compare=False)
        if ra != rb:
            la, lb = ra.splitlines(), rb.splitlines()
            d = [(x, y) for x, y in zip(la, lb) if x != y]
            say(f"    {name}: {len(d)} rows differ: " + "; ".join(f"{x!r} / {y!r}" for x, y in d[:6]))
        else:
            say(f"    {name}: {len(ra.splitlines()) - 1} lines, equal")
    pr2.done("System list and About (the About picture may differ: the checksum line)")
    # themes and the Decode list
    pr3 = Pair("decode", p5, p8, ["patched A05", "patched A08"])
    pr3.scpi(":DECode THEme 1")
    pr3.wait(300)
    for label, keys in [("Save, F4: Decode", [10]), ("stock Save bar?", [8])]:
        for k in keys:
            pr3.key(k, label)
    for cmd in (":DECode MENU 1", ":DECode RUN", ":DECode MENU 0", ":DECode THEme 0"):
        ra, rb = pr3.scpi(cmd)
    pr3.wait(600)
    ra, rb = pr3.scpi(":DECode?", compare=False)
    strip = lambda r: re.sub(r" up=\d+", "", r)
    say(f"  :DECode? after it: {'equal but for up=' if strip(ra) == strip(rb) else 'DIFFERS: ' + ra.splitlines()[0] + ' / ' + rb.splitlines()[0]}")
    pr3.done("theme, Decode menu, a decode with no signal")


def sec_stockmenus(a):
    say("stockmenus: Menus = Stock (the settings byte 1): the stock soft-key menus with our Decode menu in them, A05 beside A08")
    p5, p8 = mk(a.p5), mk(a.p8)
    pr = Pair("stockmenus", p5, p8, ["patched A05, Menus = Stock", "patched A08, Menus = Stock"])
    pr.do(lambda m: m.wr(addr(m, 0x20001E4E), bytes([1])), "Menus = Stock", compare=False)
    pr.wait(500, "Menus = Stock")
    for label, keys in [("Save: the stock Save menu, F4 = Decode", [10]), ("F4: the Decode menu (title and four soft keys of ours)", [4]),
                        ("F1", [1]), ("F1 again", [1]), ("F2", [2]), ("F3", [3]), ("F4", [4]), ("down", [12]), ("right", [14]), ("Back", [8]),
                        ("Back", [8]), ("Trigger menu", [17]), ("F1", [1]), ("F2", [2]), ("F4", [4]), ("Back", [8]), ("CH menu", [6]),
                        ("F1", [1]), ("F2", [2]), ("F3", [3]), ("F4", [4]), ("RATIO", [2]), ("Back", [8]), ("Back", [8]), ("Hori menu", [7]),
                        ("F1", [1]), ("F4", [4]), ("Back", [8]), ("Measure menu", [15]), ("F1", [1]), ("F2", [2]), ("F4", [4]), ("F1", [1]),
                        ("Back", [8]), ("Back", [8]), ("arrows: up", [11]), ("right", [14]), ("left", [13]), ("System menu (looked at only)", [9]),
                        ("Back", [8])]:
        if label == "RATIO":              # the stock probe page's ratio key: the next ratio is 100X in A05 and 20X in A08
            pr.key(2, compare=False)
            n, pa, pb, _ = differ(p5, p8)
            ra, rb = pr.scpi(":CH2:PROBe?", compare=False)
            say(f"    the stock ratio key: A05 {ra.strip()}, A08 {rb.strip()} ({n} pixels differ: the stock programs' own tables); both set back to 10X")
            pr.scpi(":CH2:PROBe 10X", compare=False)
            pr.wait(300, "ratio back to 10X on both")
            continue
        for k in keys[:-1]:
            pr.key(k, compare=False)
        pr.key(keys[-1], label)
    stock = mk(a.s8)
    walk = [10, 8, 17, 1, 8, 6, 2, 8, 8, 7, 8, 15, 8]
    ps = Pair("stockmenus_s8", stock, mk(a.p8), ["stock A08", "patched A08, Menus = Stock"], expected=lambda label: "Save" in label)
    ps.b.wr(addr(ps.b, 0x20001E4E), bytes([1]))
    ps.wait(500, "Menus = Stock")
    for k in walk:
        ps.key(k, f"key {k} ({F.KEY_NAMES[k]}){' : the Save menu has our Decode key' if k == 10 else ''}")
    pr.done("stock menus and the Decode menu in the stock bar, A05 against A08")
    ps.done("patched A08 with Menus = Stock against stock A08 (the Save menu differs by design: F4 is Decode)")


def sec_fuzz(a):
    say(f"fuzz: {a.steps} random keys each, patched A05 beside patched A08")
    keys = [17, 6, 7, 15, 10, 1, 2, 3, 4, 11, 12, 13, 14, 8, 18, 5]
    # (each run its own section name: before 2026-12-12 the second and third were both "fuzz_strips_on", so their
    # failure lines and difference pictures could not be told apart)
    for tag, name, setup, seed in (("strips_off", "strips off", [], 11), ("strips_on", "strips on", [":DECode X 1"], 12),
                                   ("strips_on_theme2", "strips on, stock menus byte untouched, theme 2",
                                    [":DECode X 1", ":DECode THEme 2"], 13)):
        p5, p8 = mk(a.p5), mk(a.p8)
        pr = Pair("fuzz_" + tag, p5, p8, ["patched A05", "patched A08"])
        for cmd in setup:
            pr.scpi(cmd, compare=False)
        pr.wait(900, "set up")
        rng = random.Random(seed)
        for step in range(a.steps):
            k = rng.choice(keys)
            r = rng.random()
            if r < 0.2 and k != 5:
                pr.inject(k, f"step {step}: :DECode KEY {k} ({F.KEY_NAMES[k]})")
            elif r < 0.3 and 11 <= k <= 14:
                pr.do(lambda m: m.key(k, hold_ms=700, settle_ms=200), f"step {step}: key {k} held 0.7 s")
            else:
                pr.key(k, f"step {step}: key {k} ({F.KEY_NAMES[k]})")
            if step % 25 == 24:
                pr.wait(3200, f"step {step}: 3.2 s without a key")
        ra, rb = pr.scpi(":DECode?", compare=False)
        st = lambda r: re.search(r" st=(\S+)", r).group(1)
        say(f"  {name}: st= (strips / generation / frames / ms / passes) A05 {st(ra)}, A08 {st(rb)}; modes {p5.mode} / {p8.mode}")
        pr.done(name)


def sec_strips(a):
    say("strips: patched A08 with Screen memory = Strips (`:DECode X 1`) beside itself without: the same pictures?")
    off, on = mk(a.p8), mk(a.p8)
    on.scpi(":DECode X 1")
    off.scpi(":DECode X 0")
    pr = Pair("strips", off, on, ["patched A08, strips off", "patched A08, strips on"])
    pr.wait(1500, "set up")
    steps = [s for s in WALK if not s[0].startswith(("Mode", "meter", "generator", "Auto", "down x", "Run"))][:60]
    for label, keys in steps:
        for k in keys[:-1]:
            pr.key(k, compare=False)
        pr.key(keys[-1], label, compare=False)
        pr.wait(700, label)               # (a strip frame follows the key by up to 0.4 s)
    st = re.search(r" st=(\S+)", on.scpi(":DECode?")).group(1)
    say(f"  strips on: st= {st} (1 = strips draw / generation of the freed area / frames sent / ms of the last frame / display passes)")
    if not st.startswith("1/"):
        fail("strips: strips did not draw")
    pr.done("lists in scope mode, strips off against on")
    # what a frame costs: calls of set_pixel while one list opens (the stock renderer runs once per strip, a full redraw each)
    for path, label in ((a.p5, "patched A05"), (a.p8, "patched A08")):
        m = mk(path)
        m.scpi(":DECode X 1")
        m.wait_ms(1500)
        T = m.t
        site = T8.PIXEL_SITE if T.name == T8.PROGRAM else 0x08033774
        count = [0]
        h = m.uc.hook_add(UC_HOOK_CODE, lambda uc, x, sz, _: count.__setitem__(0, count[0] + 1), begin=site, end=site)
        m.uc.ctl_flush_tb()               # (blocks translated before the hook was there do not call it)
        f0 = int(re.search(r" st=\d+/\d+/(\d+)", m.scpi(":DECode?")).group(1))
        count[0] = 0
        m.key(17)
        m.wait_ms(900)
        f1 = int(re.search(r" st=\d+/\d+/(\d+)", m.scpi(":DECode?")).group(1))
        m.uc.hook_del(h)
        say(f"  {label}: Trigger list opened with strips on: {f1 - f0} frames, {count[0]} calls of set_pixel in 0.9 s "
            f"(the emulator does not count time: on the scope a frame took 0.25 - 0.37 s on a05)")


def rows(m, name):
    return [l for l in m.scpi(f":DECode? R {name}").splitlines() if not l.startswith("#")]


def sec_probe(a):
    say("probe: the Ratio row of the CH list against the stock program's own answer (`:CH1:PROBe?`)")
    for path, label in ((a.p5, "patched A05"), (a.p8, "patched A08")):
        m = mk(path)
        m.wr(addr(m, 0x20001E4D), bytes([2]))
        m.key(6, settle_ms=300)
        m.wait_ms(300)
        before = rows(m, "CH")
        ratio = next(i for i, l in enumerate(before) if l.split("|")[1] == "Probe ratio")
        for _ in range(ratio):
            m.key(12)
        seen = []
        for _ in range(7):
            ours = rows(m, "CH")[ratio]
            seen.append((ours.strip(), m.scpi(":CH1:PROBe?").strip(), m.rd8(addr(m, 0x20001C80))))
            m.key(14)
            m.wait_ms(200)
        say(f"  {label}: row / stock reply / index: " + ", ".join(f"{o.split('|')[-1]} / {s} / {i}" for o, s, i in seen))
        bad = [x for x in seen if x[0].split("|")[-1] != x[1]]
        if bad:
            fail(f"probe: {label}: the row and the stock reply disagree: {bad}")
        n = len({i for _, _, i in seen})
        if n != (T8.PROBE_V_RATIOS if m.t.name == T8.PROGRAM else 5):
            fail(f"probe: {label}: {n} ratios reached")
        # the unit row: A, then the current ratios
        say(f"    (rows: {[l.split('|')[1] for l in before]})")
        unit = next(i for i, l in enumerate(before) if l.split("|")[1].startswith(("Unit", "Probe unit")))
        for _ in range(ratio - unit):
            m.key(11)
        m.key(14)
        m.wait_ms(200)
        for _ in range(ratio - unit):
            m.key(12)
        amps = []
        for _ in range(5):
            amps.append((rows(m, "CH")[ratio].split("|")[-1], m.rd8(addr(m, 0x20001C98)), struct.unpack("<f", m.rd(addr(m, 0x20001C70) + 0x14, 4))[0]))
            m.key(14)
            m.wait_ms(200)
        say(f"  {label}: current: row / index / the stock factor (V/A): " + ", ".join(f"{r} / {i} / {f:g}" for r, i, f in amps))
        for r, i, f in amps:
            if abs(float(r.replace("V/A", "")) - f) > 1e-6:
                fail(f"probe: {label}: row {r} with factor {f:g}")


def state(m):
    """(time base index, horizontal position, CH1 position, trigger source, selected channel, focus, menu, key latch, remote)"""
    return (m.rd8(addr(m, 0x20001D20)), struct.unpack("<i", m.rd(addr(m, 0x20001D10), 4))[0],
            struct.unpack("<h", m.rd(addr(m, 0x20001C74), 2))[0], m.rd8(addr(m, 0x20001CD0)), m.rd8(addr(m, 0x200001CA)),
            m.rd8(addr(m, 0x20000501)), m.rd8(addr(m, 0x2000C76C)), m.rd8(addr(m, 0x2000050A)), m.rd8(addr(m, 0x20000500)))


def sec_keys(a):
    say("keys: remote keys (`:DECode KEY n`), patched A05 beside patched A08")
    p5, p8 = mk(a.p5), mk(a.p8)
    pr = Pair("keys", p5, p8, ["patched A05", "patched A08"])
    say("  state = (time base, horizontal position, CH1 position, trigger source, selected channel, focus, menu, key latch, remote key)")
    for label, fn in [("as booted", lambda m: None),
                      ("KEY 14 (right), no list open", lambda m: m.inject_key(14)), ("KEY 13 (left)", lambda m: m.inject_key(13)),
                      ("KEY 11 (up)", lambda m: m.inject_key(11)), ("KEY 12 (down)", lambda m: m.inject_key(12)),
                      ("KEY 14 x3", lambda m: [m.inject_key(14) for _ in range(3)]),
                      ("panel right arrow", lambda m: m.key(14)), ("panel left arrow x2", lambda m: [m.key(13) for _ in range(2)]),
                      ("stock :PRACTISE:KEYSET 14", lambda m: (m.scpi(":PRACTISE:KEYSET 14"), m.wait_ms(200))),
                      ("KEY 7 (Hori list), KEY 12, KEY 14, KEY 8", lambda m: [m.inject_key(k) for k in (7, 12, 14, 8)]),
                      ("KEY 14 after it", lambda m: m.inject_key(14))]:
        pr.do(fn, label)
        sa, sb = state(p5), state(p8)
        say(f"    {label:44} A05 {sa}  A08 {sb}{'' if sa == sb else '   <-- differ'}")
        if sa != sb:
            fail(f"keys: {label}: states differ")
    pr.done("remote and panel arrows")
    # a stock confirmation waits, and a key arrives over USB that is neither Back nor the confirming key
    say("  a stock confirmation (Service > Default setting, first press) and a stray remote key:")
    for path, label in ((a.p5, "patched A05"), (a.p8, "patched A08")):
        m = mk(path)
        confirm, remote = addr(m, 0x200004F2), addr(m, 0x20000500)
        m.key(9)
        m.wait_ms(300)
        sysrows = rows(m, "SYSTEM")
        say(f"    (System rows: {[l.split('|')[1] for l in sysrows]})")
        svc = next((i for i, l in enumerate(sysrows) if "ervice" in l), None)
        for _ in range(svc if svc is not None else 0):
            m.key(12)
        m.key(14)
        m.wait_ms(300)
        m.key(14)                         # first press of the first Service row: armed
        m.wait_ms(1200)
        m.key(14)                         # second press: the stock confirmation
        m.wait_ms(500)
        c0 = m.rd8(confirm)
        m.scpi(":DECode KEY 6")           # a key that is neither
        seq = []
        for _ in range(4):
            m.wait_ms(120)
            seq.append((m.rd8(confirm), m.rd8(remote)))
        m.key(8)                          # Back on the panel must get through and cancel
        m.wait_ms(300)
        c1, r1, menu = m.rd8(confirm), m.rd8(remote), m.rd8(addr(m, 0x2000C76C))
        say(f"    {label}: confirmation byte {c0:#04x} after the second press; after `:DECode KEY 6` (confirmation, remote byte) per 120 ms: {seq}; "
            f"after the panel's Back: confirmation {c1:#04x}, remote byte {r1}, menu {menu}")
        if not c0 & 1:
            say(f"      (no confirmation was raised: rows {sysrows[:3]} ...)")
        if c0 & 1 and (c1 & 1 or r1):
            fail(f"keys: {label}: the panel's Back did not cancel the confirmation")
        m.scpi(":DECode KEY 8")
        m.wait_ms(400)
        say(f"      then `:DECode KEY 8`: confirmation {m.rd8(confirm):#04x}, remote byte {m.rd8(remote)}, menu {m.rd8(addr(m, 0x2000C76C))}")


def sec_files(a):
    say("files: the wave file (Save list, Save file), strips off (the stock routine) and on (fw/wave_csv.c), per program")
    for path, label in ((a.p5, "patched A05"), (a.p8, "patched A08")):
        disks, texts = {}, {}
        for strips in (0, 1):
            m = mk(path)
            m.scpi(":HORizontal:SCALe 200us")
            m.scpi(":CH1:SCALe 2V")
            if strips:
                m.scpi(":DECode X 1")
                m.wait_ms(800)
            m.key(18)
            m.key(10)
            for _ in range(4):
                m.key(12, settle_ms=60)
            m.key(14, settle_ms=300)
            m.wait_ms(2500)
            d = bytes(m.disk)
            at = d.find(b"CH1")           # (the file's text starts with the channel's name)
            i = d.find(b"index,")
            texts[strips] = d[d.rfind(b"\xff", 0, i) + 1:i + 200] if i >= 0 else b""
            disks[strips] = d
            if b"WAVE1   CSV" not in d:
                fail(f"files: {label}, strips {strips}: no wave1.csv on the drive")
        same = disks[0] == disks[1]
        head = texts[1].decode("latin-1", "replace")
        say(f"  {label}: the whole drive after the save is {'the same' if same else 'NOT the same'} with strips off and on; "
            f"sample interval line and first rows: {re.findall(r'[^,]*uS', head)[:1]} {head[head.find('index'):][:60]!r}")
        if not same:
            n = sum(1 for x, y in zip(disks[0], disks[1]) if x != y)
            fail(f"files: {label}: the drives differ in {n} bytes")
    say("  setup save and recall (Save list), patched A05 beside patched A08:")
    p5, p8 = mk(a.p5), mk(a.p8)
    pr = Pair("files", p5, p8, ["patched A05", "patched A08"])
    pr.scpi(":HORizontal:SCALe 200us")
    pr.key(10, "Save list")
    names = rows(p8, "SAVE")
    say(f"    rows: {[r.split('|')[1] for r in names]}")
    save_row = next(i for i, l in enumerate(names) if l.split("|")[1].lower().startswith("save setup"))
    recall_row = next(i for i, l in enumerate(names) if "ecall" in l)
    for _ in range(save_row):
        pr.key(12, compare=False)
    pr.key(14, "Save setup: right", settle=600)
    pr.wait(800, "after the save")
    pr.scpi(":HORizontal:SCALe 1ms")
    pr.key(10, "Save list again (the save closed it)")
    for _ in range(recall_row):
        pr.key(12, compare=False)
    pr.key(14, "Recall setup: right", settle=600)
    pr.wait(800, "after the recall")
    ra, rb = pr.scpi(":HORizontal:SCALe?", compare=False)
    say(f"    time base after the recall: A05 {ra.strip()}, A08 {rb.strip()} (saved at 2e-04, changed to 1e-03 before the recall)")
    if ra != rb or "2e-04" not in rb:
        fail("files: the recall did not bring the saved time base back")
    files = [n for n in (b"S1      BIN", b"WAVE1   CSV") if n in bytes(p8.disk)]
    say(f"    on A08's drive: {files}")
    pr.key(8, "Back")
    pr.wait(3500, "3.5 s later (the popup line is gone)")
    pr.done("setup save, recall")


def model_crc(m):
    return zlib.crc32(b"\xff" * CFG_FLASH_LEN, zlib.crc32(bytes(m.rd(F.BASE, SLOT_LEN))))


def keepset_address(build):
    for line in open(os.path.join(build, "patch.map"), encoding="utf-8", errors="replace"):
        mo = re.match(r"\s+0x([0-9a-f]{8,16})\s+keepset\s*$", line)
        if mo:
            return int(mo.group(1), 16)
    raise AssertionError("keepset is not in the map")


def start(path, disk, flag, names, hold=()):
    m = mk(path, boot=False, cache=False)
    if disk is not None:
        m.disk[:] = disk
    if flag:                              # the parameter page as the bootloader leaves it after an install
        slot = bytes(m.rd(F.BASE, SLOT_LEN))
        m.wr(PARAM, struct.pack("<4I", zlib.crc32(slot), 1, 0, 0xFFFFFFFF) + bytes((7 * i + 1) & 0xFF for i in range(0x7F0)))
    seq = []
    for at, name in names.items():
        m.uc.hook_add(UC_HOOK_CODE, lambda uc, x, s, n: seq.append(n), name, begin=at, end=at)
    power_on(m, hold=hold)
    return m, seq


def sec_keep(a):
    say("keep: the first start after an install (the bootloader's mark in the parameter page)")
    build = os.path.dirname(os.path.dirname(os.path.abspath(a.p8)))
    r8 = T8.FW_ROUTINES
    names8 = {T8.KEEP_STOCK[1][0]: "load", T8.KEEP_STOCK[5][0]: "RESET", r8[0x0801C860] if 0x0801C860 in r8 else T8.FW_FLASH[0x0801C860]: "spi1",
              T8.FW_FLASH[0x0802FEA4]: "crc", T8.FW_FLASH[0x0804075C]: "save"}
    # the drive of a scope that has run the patched A08: settings changed, saved as the power key does
    m = mk(a.p8)
    for cmd in (":HORizontal:SCALe 200us", ":CH1:SCALe 2V", ":CH2:DISPlay OFF", ":DECode THEme 2", ":ACQuire:DEPMem 8K"):
        m.scpi(cmd)
    m.irq(r8[0x08047480])                 # fw_settings_save: 1:/system/table.bin
    disk8 = bytes(m.disk)
    saved = bytes(m.rd(m.t.SETTINGS, T8.SETTINGS_N - 4))
    say(f"  drive made by patched A08's own power-off save: table.bin {'there' if b'TABLE   BIN' in disk8 else 'MISSING'}, "
        f"the {T8.SETTINGS_N - 4:#x} settings bytes {'found in it' if saved in disk8 else 'NOT found'}")
    names8k = dict(names8)
    names8k[keepset_address(build) & ~1] = "keepset"
    k, seq = start(a.p8, disk8, True, names8k)
    q = [k.scpi(c).strip() for c in (":HORizontal:SCALe?", ":CH1:SCALe?", ":CH2:DISPlay?", ":ACQuire:DEPMem?")]
    param = struct.unpack("<3I", k.rd(PARAM, 12))
    say(f"  patched A08, install mark set, that drive: start-up calls {seq}; settings {q}; theme {re.search(r'theme=(.)', k.scpi(':DECode?')).group(1)}; "
        f"parameter page crc {param[0]:#010x} (the firmware's own checksum would be {model_crc(k):#010x}), upgraded {param[1]}; "
        f"drive {'untouched' if bytes(k.disk) == disk8 else 'WRITTEN'}; USB byte {k.rd8(k.t.SETTINGS + k.t.USB_MODE_OFF)}")
    if seq != ["load", "keepset", "save", "spi1", "crc", "save"] or q != ["2e-04", "2e+00", "OFF", "8K"] or param[:2] != (model_crc(k), 0) or \
            bytes(k.disk) != disk8:
        fail("keep: the settings were not kept as on a05")
    s, seq = start(a.s8, disk8, True, names8)
    q = [s.scpi(c).strip() for c in (":HORizontal:SCALe?", ":CH1:SCALe?", ":CH2:DISPlay?", ":ACQuire:DEPMem?")]
    say(f"  stock A08, the same mark and drive: start-up calls {seq}; settings {q} (the stock reset: defaults, the drive formatted: "
        f"table.bin {'still there' if b'TABLE   BIN' in bytes(s.disk) else 'gone'})")
    o, seq = start(a.p8, disk8, False, names8k)
    q = [o.scpi(c).strip() for c in (":HORizontal:SCALe?", ":CH1:SCALe?")]
    say(f"  patched A08, no mark (an ordinary start), that drive: start-up calls {seq}; settings {q}")
    if "RESET" in seq or q != ["2e-04", "2e+00"]:
        fail("keep: an ordinary start did not keep the settings")
    c, seq = start(a.p8, disk8, True, names8k, hold=(8,))
    say(f"  ... with Back held as well: start-up calls {seq}; state block {c.rd32(c.t.PATCH_STATE):#010x} (safe mode keeps the settings like any start)")
    # a settings file written by the other program (only refused when SETTINGS_N differs, as on a08)
    if T8.SETTINGS_N != 0x868:
        m5 = mk(a.p5)
        m5.scpi(":HORizontal:SCALe 200us")
        m5.irq(0x08047480)
        x, seq = start(a.p8, bytes(m5.disk), True, names8k)
        say(f"  patched {T8.PROGRAM}, install mark, a drive whose table.bin patched A05 saved: start-up calls {seq}; time base {x.scpi(':HORizontal:SCALe?').strip()} "
            f"(the stock load refuses the file: the stock reset, as after installing OWON's own {T8.VERSION} over V4.7.1)")
        if "RESET" not in seq or "keepset" in seq:
            fail("keep: a settings file of the other program was not refused by the stock load")


def sec_decode(a):
    say("decode: the scripts of this folder that lend recorded captures to the emulated sample FIFOs (so that the ARM code reads")
    say("  and decodes real records), run unchanged on both packages; their pictures compared, and what they print")
    import subprocess
    here = os.path.dirname(os.path.abspath(__file__))
    for script in ("plog_shots.py", "details_shots.py", "pulse_shots.py", "lane_shots.py", "key_frames.py"):
        res = {}
        t_script = __import__("time").time() - 1
        for tag, package in (("a05", a.p5), ("a08", a.p8)):
            out = os.path.join(OUT, "decode_" + tag)
            os.makedirs(out, exist_ok=True)
            cmd = [sys.executable, "-B", os.path.join(here, script), "--package", package] + ([] if script == "key_frames.py" else ["--out", out])
            r = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT)
            text = "\n".join(l for l in r.stdout.splitlines() if not l.startswith("wrote") and out not in l)
            res[tag] = (r.returncode, text, out, r.stderr[-300:] if r.returncode else "")
        (c5, t5, o5, e5), (c8, t8, o8, e8) = res["a05"], res["a08"]
        mine = sorted(f for f in os.listdir(o8) if f.endswith(".png") and os.path.exists(os.path.join(o5, f)) and
                      os.path.getmtime(os.path.join(o8, f)) > t_script)
        diff = []
        for f in mine:
            x, y = Image.open(os.path.join(o5, f)).convert("RGB"), Image.open(os.path.join(o8, f)).convert("RGB")
            w, h = x.size
            # (the strip under each PNG names its package and build: only the picture above it is compared)
            if x.size != y.size or x.crop((0, 0, w, h - 26)).tobytes() != y.crop((0, 0, w, h - 26)).tobytes():
                diff.append(f)
        l5, l8 = t5.splitlines(), t8.splitlines()
        tdiff = [(p, q) for p, q in zip(l5, l8) if p != q]
        say(f"  {script}: exit code a05 {c5}, a08 {c8}; {len(mine)} pictures, {len(diff)} differ {diff or ''}; "
            f"{len(l8)} lines printed, {len(tdiff)} differ" + (f" (lines: {len(l5)} / {len(l8)})" if len(l5) != len(l8) else ""))
        for p, q in tdiff[:4]:
            say(f"      a05: {p[:150]}")
            say(f"      a08: {q[:150]}")
        if e8:
            say(f"      a08 stderr: {e8}")
        if c8 != c5 or c8 or diff or tdiff:
            fail(f"decode: {script}: a08 is not a05's result")


def sec_update(a):
    say("update: `:DECode REBOOT` and `:DECode UPDATE 10` as far as the emulator goes (the bootloader is not emulated)")
    for path, label in ((a.p5, "patched A05"), (a.p8, "patched A08")):
        m = mk(path)
        try:
            m.scpi(":DECode REBOOT")
            m.wait_ms(1500)
            got = "no restart within 1.5 s"
        except FirmwareFault as e:
            got = f"{e.kind} (pc {e.pc:#x})"
        m = mk(path)
        before = struct.unpack("<3I", m.rd(PARAM, 12))
        try:
            r = m.scpi(":DECode UPDATE 10")
            m.wait_ms(3000)
            mid = (struct.unpack("<3I", m.rd(PARAM, 12)), m.rd8(m.t.SETTINGS + m.t.USB_MODE_OFF), b"TABLE   BIN" in bytes(m.disk))
            m.wait_ms(12000)
            end = "no restart within 15 s"
        except FirmwareFault as e:
            mid = locals().get("mid")
            end = f"{e.kind} (pc {e.pc:#x}) at {m.ms} ms"
        say(f"  {label}: REBOOT -> {got}; UPDATE 10 -> reply {r.strip()[:60]!r}; 3 s later the parameter page is "
            f"{mid and tuple(hex(v) for v in mid[0])} (before: {tuple(hex(v) for v in before)}), USB byte {mid and mid[1]}, table.bin on the drive "
            f"{mid and mid[2]}; then {end}")
        if not got.startswith("bootloader") or not end.startswith("bootloader") or not mid or mid[0][2] != 1 or mid[1] != 0 or not mid[2]:
            fail(f"update: {label}: not armed / not restarted as expected")


def sec_stack(a):
    say("stack: how deep the stock stack goes in the emulator (paint, act, look), bytes below the initial stack pointer")
    say("  (the emulator delivers interrupts between passes and inside delay() only: on the scope they come on top anywhere)")
    acts = [("idle, 2 s", lambda m: m.wait_ms(2000)),
            ("Auto key", lambda m: (m.key(16, settle_ms=250), m.wait_ms(3000))),
            ("Trigger list, arrows", lambda m: [m.key(k) for k in (17, 12, 14, 12, 14, 8)]),
            ("Save list: image (stopped)", lambda m: ([m.key(k) for k in (18, 10)], [m.key(12, settle_ms=60) for _ in range(3)], m.key(14, settle_ms=300), m.wait_ms(2500), m.key(8), m.key(18))),
            ("Save list: wave file", lambda m: ([m.key(k) for k in (18, 10)], [m.key(12, settle_ms=60) for _ in range(4)], m.key(14, settle_ms=300), m.wait_ms(2500), m.key(8), m.key(18))),
            (":DECode RUN (no signal)", lambda m: (m.scpi(":DECode RUN"), m.wait_ms(800))),
            ("multimeter and back", lambda m: [m.key(5, settle_ms=400) for _ in range(3)]),
            ("System list to About", lambda m: ([m.key(9)], [m.key(12) for _ in range(12)], m.key(14), m.wait_ms(500), m.key(8), m.key(8)))]
    cols = [("stock A08", a.s8, []), ("patched A08", a.p8, []), ("patched A08, strips", a.p8, [":DECode X 1"]), ("patched A05", a.p5, []),
            ("patched A05, strips", a.p5, [":DECode X 1"])]
    table = {}
    for name, path, setup in cols:
        m = mk(path)
        for cmd in setup:
            m.scpi(cmd)
        m.wait_ms(900)
        size = m.t.STACK_TOP - m.t.STACK_LO
        for label, fn in acts:
            if name == "stock A08" and label.startswith((":DECode", "Save list", "Trigger list", "System list")):
                continue                  # (our lists and commands: the stock program has other screens behind these keys)
            m.paint_stack()
            try:
                fn(m)
                table[(label, name)] = m.stack_used()
            except FirmwareFault as e:
                table[(label, name)] = f"FAULT {e}"
                fail(f"stack: {name}, {label}: {e}")
                break
        table[("size", name)] = size
    say(f"  {'':30}" + "".join(f"{n:>22}" for n, _, _ in cols))
    for label, _ in acts:
        say(f"  {label:30}" + "".join(f"{str(table.get((label, n), '-')):>22}" for n, _, _ in cols))
    worst = max(v for (l, n), v in table.items() if l != "size" and isinstance(v, int) and n.startswith("patched A08"))
    say(f"  the emulator takes the stack as {table[('size', 'patched A08')]} bytes below {mk(a.p8).t.STACK_TOP:#x} for A08 (a guess carried over from a05: "
        f"the highest static address A08's code names is 0x2000FAC2, 1,038 bytes below); deepest seen on patched A08: {worst}")


SECTIONS = {"boot": sec_boot, "safe": sec_safe, "walk": sec_walk, "stockmenus": sec_stockmenus, "fuzz": sec_fuzz, "strips": sec_strips, "probe": sec_probe, "keys": sec_keys,
            "files": sec_files, "keep": sec_keep, "decode": sec_decode, "update": sec_update, "stack": sec_stack}


def main():
    global OUT, CACHE, T8, VERSION
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sections", nargs="*", help="which sections (default: all): " + " ".join(SECTIONS))
    ap.add_argument("--target", default="a08", choices=("a07", "a08"), help="512 KB target to verify (default a08)")
    ap.add_argument("--p8", default=None)
    ap.add_argument("--p5", default=os.path.join(ROOT, "fw", "build_targets_check", "usb", "Scope.upp"))
    ap.add_argument("--s8", default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--steps", type=int, default=150, help="keys per fuzz run")
    ap.add_argument("--no-cache", action="store_true", help="boot every machine from the reset vector")
    a = ap.parse_args()
    T8 = targets.load(a.target)
    VERSION = T8.VERSION
    a.p8 = a.p8 or os.path.join(ROOT, "fw", f"build_{a.target}", "usb", "Scope.upp")
    a.s8 = a.s8 or (os.path.join(ROOT, "fw", f"build_{a.target}", "stock", "Scope.upp") if T8.STOCK_UPP is None else os.path.join(ROOT, "owon_firmwares", "Scope.upp"))
    a.out = a.out or os.path.join(ROOT, "analysis", f"emu_{a.target}", "patched")
    CACHE = not a.no_cache
    OUT = a.out
    os.makedirs(OUT, exist_ok=True)
    say(f"packages ({'no boot cache' if a.no_cache else 'booted states from tools/emu/.cache where there is one'}):")
    ids = {}
    for flag, path in (("--p5", a.p5), ("--p8", a.p8), ("--s8", a.s8)):
        im = load_image(path)
        ids[flag] = im.build_id()
        say(f"  {flag} {os.path.relpath(path, ROOT)}: build {ids[flag]}, sha256 {im.sha256[:16]}, program {im.target.name}")
    if ids["--p5"] != ids["--p8"]:
        fail(f"packages: --p5 is build {ids['--p5']}, --p8 build {ids['--p8']}: not built from the same sources (rebuild "
             f"--p5 with build_patch.py --build-id {ids['--p8']}, or name another --p5); differences below may be the sources'")
    say()
    for name in a.sections or list(SECTIONS):
        try:
            SECTIONS[name](a)
        except FirmwareFault as e:
            fail(f"{name}: firmware fault: {e}\n{e.report}")
        say()
    say(f"{len(FAILS)} failures" + "".join("\n  " + f for f in FAILS))
    mode = "w" if not a.sections else "a"
    with open(os.path.join(OUT, "summary.txt"), mode, encoding="utf-8", newline="\n") as f:
        f.write("\n".join(LINES) + "\n")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
