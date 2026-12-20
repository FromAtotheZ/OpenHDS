"""The cursor bar (step 64, issue 8) in the emulator. PC only; nothing is sent to a scope.

    python tools/emu/tests/cursor_bar.py [PACKAGE]        (default fw/build/usb/Scope.upp)

With no list open and cursors on, the bottom edge of the plot holds the bar: the type and the readings A, B and
their difference; F1 steps the type, F2 / F3 / F4 give the arrows to cursor A / B / both. With cursors off F1 switches them
on and F2 gives the arrows to the time base (step 71; before, the two were the other way round), and F4 steps the
trigger sweep (step 67). Back switches the cursors off, and F1 then brings their type back (step 71). Checked here on the real program: the stock cursor state after each key, that an arrow moves only the chosen cursor, that the bar's pixels
change with it, that the bar is the same with Screen memory = Strips and Full, that it is gone with cursors off, and
how deep the stack goes. Pictures: analysis/quick_keys/emu_bar/."""
import os
import sys
sys.path.insert(0, '.')
from tools.emu import Machine

PKG = sys.argv[1] if len(sys.argv) > 1 else 'fw/build/usb/Scope.upp'
OUT = 'analysis/quick_keys/emu_bar'
TYPE, MODE, SEL, FOCUS = 0x20001D51, 0x2000024C, 0x20002540, None
TIME = (0x20002520, 0x20002528)
SWEEP = 0x20001CD3                               # 0 auto, 1 normal, 2 single
os.makedirs(OUT, exist_ok=True)
bad = []


def check(ok, text):
    print(("ok     " if ok else "FAIL   ") + text)
    if not ok:
        bad.append(text)


def bar(img):                                    # the bar's rows of the picture (320 x 240: y 205..218)
    return b"".join(img.indices[320 * y + 4:320 * y + 316] for y in range(205, 219))


def t64(m, i):
    return int.from_bytes(bytes(m.rd8(TIME[i] + k) for k in range(8)), 'little', signed=True)


def run(strips):
    global TYPE, MODE, SEL, TIME, SWEEP
    m = Machine(PKG)
    if m.t.name != "A05":                        # (the addresses above are a05's)
        sys.path.insert(0, 'tools')
        import targets
        ram = targets.load(m.t.name.lower()).FW_RAM
        TYPE, MODE, SEL, SWEEP = (ram.get(a, a) for a in (0x20001D51, 0x2000024C, 0x20002540, 0x20001CD3))
        TIME = (ram[0x20002520], ram[0x20002520] + 8)
    m.scpi(":DECode X %d" % strips)
    m.wait_ms(800)
    m.paint_stack()
    m.wait_ms(1200)
    tag = "strips" if strips else "full"
    off = m.screenshot()
    off.save(f"{OUT}/{tag}_0_off.png")
    check(m.rd8(TYPE) == 3, f"{tag}: cursors are off at the start (type {m.rd8(TYPE)})")
    start = m.rd8(SWEEP)                         # F4 with cursors off (step 67): Auto, Normal, Single, Auto
    steps, lines = [], []
    for k in range(3):
        m.key(4, settle_ms=700)
        steps.append(m.rd8(SWEEP))
        shot = m.screenshot()
        shot.save(f"{OUT}/{tag}_f4_{k + 1}.png")
        lines.append(bar(shot))
    check(start == 0 and steps == [1, 2, 0] and len(set(lines)) == 3, f"{tag}: F4 steps the sweep from {start}: {steps}, and the name on the line each time")
    m.wait_ms(3600)
    check(bar(m.screenshot()) == bar(off), f"{tag}: 3.6 s later the line is empty again")
    m.key(1, settle_ms=700)                      # F1: cursors on, CH1 voltage
    on = m.screenshot()
    on.save(f"{OUT}/{tag}_1_ch1.png")
    check(m.rd8(TYPE) == 0 and m.rd8(MODE) == 0 and bar(on) != bar(off), f"{tag}: F1 switches the cursors on (type {m.rd8(TYPE)}) and the bar is drawn")
    m.wait_ms(4000)
    check(bar(m.screenshot()) == bar(on), f"{tag}: 4 s later the bar is still there, unchanged")
    m.key(1, settle_ms=500)                      # F1: the type, CH2 then time
    check(m.rd8(TYPE) == 1, f"{tag}: F1 steps the type to CH2 ({m.rd8(TYPE)})")
    m.key(1, settle_ms=500)
    check(m.rd8(TYPE) == 2 and m.rd8(MODE) == 1, f"{tag}: F1 again: time ({m.rd8(TYPE)}, mode {m.rd8(MODE)})")
    for key, sel, name in ((3, 1, "F3: cursor B"), (2, 0, "F2: cursor A"), (4, 2, "F4: both")):
        m.key(key, settle_ms=500)
        a, b = t64(m, 0), t64(m, 1)
        before = m.screenshot()
        for _ in range(3):
            m.key(14, settle_ms=250)
        m.wait_ms(600)
        a2, b2 = t64(m, 0), t64(m, 1)
        after = m.screenshot()
        after.save(f"{OUT}/{tag}_2_time_sel{sel}.png")
        moved = (a2 != a, b2 != b)
        want = {0: (True, False), 1: (False, True), 2: (True, True)}[sel]
        check(m.rd8(SEL) == sel and moved == want and bar(after) != bar(before),
              f"{tag}: {name}: selected {m.rd8(SEL)}, three right arrows moved A {moved[0]} B {moved[1]}, the bar's readings changed")
    m.key(1, settle_ms=500)                      # F1: off; the four names for 3 s, then nothing
    names = m.screenshot()
    names.save(f"{OUT}/{tag}_3_names.png")
    check(m.rd8(TYPE) == 3 and bar(names) != bar(off), f"{tag}: F1 at time switches the cursors off (type {m.rd8(TYPE)}); the four key names show")
    m.wait_ms(3600)
    check(bar(m.screenshot()) == bar(off), f"{tag}: 3.6 s later the line is as before the cursors")
    tb = m.scpi(":HORizontal:SCALe?").strip()
    m.key(2, settle_ms=700)                      # F2 with cursors off: the arrows are the time base's
    m.key(11, settle_ms=700)
    now = m.scpi(":HORizontal:SCALe?").strip()
    m.key(12, settle_ms=700)
    check(m.rd8(TYPE) == 3 and now != tb and m.scpi(":HORizontal:SCALe?").strip() == tb, f"{tag}: F2 with cursors off: up and down step the time base: {tb}, {now}, back")
    for t, name in enumerate(("CH1", "CH2", "time")):
        for _ in range(4):                       # F1 until that type is on
            if m.rd8(TYPE) == t:
                break
            m.key(1, settle_ms=500)
        m.wait_ms(400)
        was = m.screenshot()
        had = m.rd8(TYPE)
        m.key(8, settle_ms=700)                  # Back: off, whatever the type
        names = m.screenshot()
        names.save(f"{OUT}/{tag}_4_back_{t}.png")
        away = m.rd8(TYPE), m.rd8(MODE)
        m.wait_ms(3600)
        empty = bar(m.screenshot()) == bar(off)
        m.key(1, settle_ms=900)                  # F1: that type again, and the bar as it was
        check(had == t and away == (3, 2) and empty and m.rd8(TYPE) == t and bar(m.screenshot()) == bar(was),
              f"{tag}: Back with the {name} cursors: type {had} -> {away[0]}, the line empty {empty}, F1 -> type {m.rd8(TYPE)}")
    m.key(1, settle_ms=500)                      # from time to off by F1 itself: nothing is remembered
    m.key(1, settle_ms=500)
    check(m.rd8(TYPE) == 0, f"{tag}: F1 at time, F1 again: CH1 ({m.rd8(TYPE)})")
    m.key(17, settle_ms=800)                     # Back with a list open closes the list only
    m.key(17, settle_ms=800)
    m.key(8, settle_ms=800)
    check(m.rd8(TYPE) == 0, f"{tag}: Back with a list open: the cursors stay (type {m.rd8(TYPE)})")
    used = m.stack_used()
    check(used <= 900, f"{tag}: stack used {used} of 1024")
    return bar(on)


a = run(1)
b = run(0)
check(a == b, "the bar is pixel for pixel the same with Strips and with Full")
print("all as expected" if not bad else f"{len(bad)} NOT as expected")
sys.exit(1 if bad else 0)
