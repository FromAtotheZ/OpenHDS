"""The start (step 65, issue 10) in the emulator: how long the stock screens show before the patch sets itself up, and
that Back held while switching on is still safe mode. PC only; nothing is sent to a scope.

    python tools/emu/tests/start_up.py [PACKAGE [MODEL VERSION]]     (default fw/build/usb/Scope.upp; MODEL = HDS242S_1 ...)
    python tools/emu/tests/start_up.py OLD.upp --time               only the times (an older build waits 10 s)

A first machine starts on an erased drive (factory defaults, self-calibration) and is switched off with the power key,
which saves the settings; every start below is a power-on with that drive, the RAM full of noise. The times are the
program's own clock: the emulator does not model how long the FPGA needs before the program can start."""
import os
import random
import sys
sys.path.insert(0, '.')
from tools.emu import Machine

args = [a for a in sys.argv[1:] if not a.startswith("--")]
PKG = args[0] if args else 'fw/build/usb/Scope.upp'
KW = {"model": (args[1], args[1].split("_")[0]), "version": args[2]} if len(args) > 2 else {}
ONLY_TIME = "--time" in sys.argv
MAGIC, MAGIC_SAFE = 0xDEC0DE09, 0x5AFE5AFE
POWER, BACK, MODE, TRIGGER = ("A", 0), 8, 5, 17
bad = []


def check(ok, text):
    print(("ok     " if ok else "FAIL   ") + text)
    if not ok:
        bad.append(text)


def state(m):
    return m.rd32(m.t.PATCH_STATE)


def switch_off(m):
    """The power key as a user presses it: the press saves the settings. -> what a power-off leaves (drive, data pages)"""
    m.gpio.ext[POWER] = 1
    m.wait_ms(200)
    m.gpio.ext[POWER] = 0
    m.wait_ms(200)
    B = m.board
    return bytes(m.disk), m.rd(B.DATA_PAGES, 0x08000000 + B.FLASH_SIZE - B.DATA_PAGES)


def start(left, events, until):
    """Power on with what switch_off left. events: (ms, what(m)); run to `until` ms. -> (machine, ms of the set-up or None)"""
    m = Machine(PKG, boot=False, log=open(os.devnull, "w"), **KW)
    m.disk[:] = left[0]
    m.wr(m.board.DATA_PAGES, left[1])
    rnd = random.Random(65)
    m.wr(0x20000000, rnd.randbytes(m.board.RAM_SIZE))
    m._fresh = False
    for at, what in events:
        if at == 0:
            what(m)
    m.reset()
    m._skip = None
    if m._run() != m.t.MAIN_LOOP:
        raise SystemExit("the start did not reach the main loop")
    m.booted = True
    todo, up = sorted((e for e in events if e[0]), key=lambda e: e[0]), None
    advance = m.advance

    def with_finger(n):                          # the events at their time, also inside the long pass of the ADC alignment
        end = m.ms + n
        while todo and todo[0][0] <= end:
            at, what = todo.pop(0)
            if at > m.ms:
                advance(at - m.ms)
            what(m)
        if end > m.ms:
            advance(end - m.ms)
    m.advance = with_finger
    m.loop_at = m.ms
    while m.ms < until:
        m.run_pass()
        if up is None and state(m) == MAGIC:
            up = m.ms
    return m, up


def down(k):
    return lambda m: m.gpio.keys.add(k)


def release(k):
    return lambda m: m.gpio.keys.discard(k)


def power(v):
    return lambda m: m.gpio.ext.__setitem__(POWER, v)


first = Machine(PKG, log=open(os.devnull, "w"), **KW)
left = {"scope": switch_off(first)}
first.key(MODE, settle_ms=2500)
left["multimeter"] = switch_off(first)

for mode in ("scope", "multimeter"):
    m, up = start(left[mode], [], 12000 if ONLY_TIME else 2500)
    text = f"{mode}: nobody holds a key: the main loop runs from {m.loop_at} ms, OpenHDS is up at {up} ms"
    if ONLY_TIME:
        print("       " + text)
        continue
    check(up is not None and up <= max(600, m.loop_at + 100), text)
    reply = m.scpi(":DECode?").splitlines()[0]
    check("build=" in reply and "safe" not in reply, f"{mode}: `:DECode?` answers as usual")
    if mode == "scope":
        before = m.screenshot().fb
        m.key(TRIGGER, settle_ms=400)
        check(m.scpi(":DECode? R TRIG").startswith("# rows list=TRIGGER") and m.screenshot().fb != before and (m.t.name != "A05" or m.rd8(0x2000279A) == 0)
              if not KW else m.screenshot().fb != before, "scope: the Trigger key opens the list 2.5 s after the start")
        m.key(BACK, settle_ms=400)
        check(state(m) == MAGIC, f"scope: Back at {m.ms} ms closes it and is no safe mode (state {state(m):#x})")
    m, up = start(left[mode], [(0, power(1)), (1200, power(0))], 8000)
    check(up is not None and 1200 <= up <= 5800, f"{mode}: the power key held until 1200 ms: OpenHDS is up at {up} ms (the ADC alignment ends then)")
    m, up = start(left[mode], [(0, down(BACK)), (4000, release(BACK))], 12000)
    check(up is None and state(m) == MAGIC_SAFE and m.scpi(":DECode?").startswith("# safe mode"),
          f"{mode}: Back held from the start to 4000 ms: safe mode, still at 12 s (state {state(m):#x})")
    m, up = start(left[mode], [(0, down(BACK)), (0, power(1)), (900, power(0)), (1000, release(BACK))], 12000)
    check(up is None and state(m) == MAGIC_SAFE, f"{mode}: Back and the power key together, both let go at 1 s: safe mode")
    m, up = start(left[mode], [(0, power(1)), (1100, down(BACK)), (1300, power(0)), (7000, release(BACK))], 12000)
    check(up is None and state(m) == MAGIC_SAFE, f"{mode}: Back pressed only at 1100 ms, the power key still down, and held to 7 s: safe mode")
    m, up = start(left[mode], [(0, down(TRIGGER))], 11000)
    check(up is not None and 10000 <= up <= 10100, f"{mode}: another key stuck down: OpenHDS is up at {up} ms, as before step 65")

if not ONLY_TIME:
    print("all as expected" if not bad else f"{len(bad)} NOT as expected")
sys.exit(1 if bad else 0)
