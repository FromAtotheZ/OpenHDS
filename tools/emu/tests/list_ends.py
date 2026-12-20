"""A list goes on at its other end (step 71; discussion 14). PC only; nothing is sent to a scope.

    python tools/emu/tests/list_ends.py [PACKAGE]        (default fw/build/usb/Scope.upp)

On the real program, with Screen memory = Strips and Full, in the System list and the meter's list: up on the first
row goes to the last and down from there back to the first; an arrow that is held down stops at the last row
and stays there; the same by keys that come over USB. Compared as pictures. Pictures: analysis/list_ends/."""
import os
import sys
sys.path.insert(0, '.')
from tools.emu import Machine

PKG = sys.argv[1] if len(sys.argv) > 1 else 'fw/build/usb/Scope.upp'
OUT = 'analysis/list_ends'
UP, DOWN, BACK, SYSTEM = 11, 12, 8, 9
os.makedirs(OUT, exist_ok=True)
bad = []


def check(ok, text):
    print(("ok     " if ok else "FAIL   ") + text, flush=True)
    if not ok:
        bad.append(text)


def panel(img):                                  # the list's panel (x 140 .. 313, y 22 .. 186)
    return b"".join(img.indices[320 * y + 140:320 * y + 314] for y in range(22, 187))


def ends(m, tag, name, usb=True):
    def shot(what):
        m.wait_ms(700)
        s = m.screenshot()
        s.save(f"{OUT}/{tag}_{name}_{what}.png")
        return panel(s)
    first = shot("0_first")
    m.key(UP, settle_ms=300)
    last = shot("1_up")
    m.key(DOWN, settle_ms=300)
    again = shot("2_down")
    check(last != first and again == first, f"{tag} {name}: up on the first row goes to another one, down from there back to the first")
    m.key(DOWN, settle_ms=300)                   # row 2: so that the hold's first step does not start at an end
    m.gpio.keys.add(DOWN)
    m.wait_ms(9000)
    held = shot("3_held")
    check(held == last, f"{tag} {name}: down held for 9 s stands on the last row")
    m.wait_ms(1500)
    check(shot("4_held_on") == last, f"{tag} {name}: ... and stays there")
    m.gpio.keys.discard(DOWN)
    m.wait_ms(500)
    check(shot("5_let_go") == last, f"{tag} {name}: let go: still there")
    m.key(DOWN, settle_ms=300)
    check(shot("6_next") == first, f"{tag} {name}: the next press goes on to the first row")
    if usb:
        m.scpi(f":DECode KEY {UP}", settle_ms=500)
        check(shot("7_usb_up") == last, f"{tag} {name}: over USB: up goes to the last row")
        m.scpi(f":DECode KEY {DOWN}", settle_ms=500)
        check(shot("8_usb_down") == first, f"{tag} {name}: over USB: down goes to the first")


def run(strips):
    m = Machine(PKG)
    tag = "strips" if strips else "full"
    m.scpi(":DECode X %d" % strips)
    m.wait_ms(2000)
    plain = panel(m.screenshot())
    m.key(SYSTEM, settle_ms=900)
    check(panel(m.screenshot()) != plain, f"{tag}: the System list is open")
    ends(m, tag, "system")
    m.key(BACK, settle_ms=800)
    check(panel(m.screenshot()) == plain, f"{tag}: Back closed it")
    if m.t.name != "C06":                        # (c06 has no meter of ours)
        m.scpi(":MODe DMM", settle_ms=2500)
        if m.t.name.startswith("O"):             # (the old generation has no :MODe)
            m.key(5, settle_ms=2500)
        check(m.mode == 2, f"{tag}: multimeter mode ({m.mode})")
        m.key(DOWN, settle_ms=900)               # opens the meter's list
        ends(m, tag, "meter")


for strips in (1, 0):
    run(strips)
print("all as expected" if not bad else f"{len(bad)} NOT as expected")
sys.exit(1 if bad else 0)
