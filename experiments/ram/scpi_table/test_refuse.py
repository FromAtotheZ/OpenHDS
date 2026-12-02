"""ram_scpi.apply() must refuse, and leave the image untouched, when something is not as expected.

    python test_refuse.py        -> one line per case; exit status 1 if a case is accepted

Each case damages a copy of the stock image (or picks a bad table address) in one way.
"""
import struct
import sys

sys.dont_write_bytecode = True
import ram_scpi as R
import scpi_emu as E

TABLE = 0x0806DF6C
FREE = 0x0806C000                                    # scratch area for planted code (Bessel table, test only)


def poke(addr, data):
    def f(img):
        img[addr - E.BASE:addr - E.BASE + len(data)] = data
    return f


def plant_write(img):
    """New code that stores into the tree's RAM through a base outside it: ldr r0,=0x20000D00; str r1,[r0,#0x100]"""
    code = bytes.fromhex("0148" "c0f80011" "7047") + struct.pack("<I", 0x20000D00)
    img[FREE - E.BASE:FREE - E.BASE + len(code)] = code


def plant_pointer(img):
    """New code that hands a pointer into the tree to a function: ldr r0,=0x20000E00; bl 0x0800cb0a"""
    code = bytes.fromhex("0148") + E.bl_encode(FREE + 2, 0x0800CB0A) + bytes.fromhex("7047") + struct.pack("<I", 0x20000E00)
    img[FREE - E.BASE:FREE - E.BASE + len(code)] = code


def reworked(img):
    R.apply(img, E.BASE, TABLE)


CASES = [
    ("table address not 4-byte aligned", None, TABLE + 2),
    ("table outside the image", None, 0x0807C000),
    ("table over the vector table", None, E.BASE + 0x40),
    ("table over the builder (the node names live there)", None, 0x0801D800),
    ("table over the dispatcher", None, 0x08019800),
    ("table over a handler (:RUNNing?)", None, 0x0803B400),
    ("wrapper does not call the builder", poke(E.WRAPPER_BL, bytes.fromhex("00bf00bf")), TABLE),
    ("image already reworked (second apply)", reworked, 0x0806D000),
    ("wrapper prologue changed", poke(E.WRAPPER, bytes.fromhex("30b5")), TABLE),
    ("one byte of the dispatcher changed", poke(0x08019F8C, bytes.fromhex("c668")[::-1]), TABLE),
    ("one byte of the child lookup changed", poke(0x08012F40, bytes.fromhex("2c47")), TABLE),
    ("one byte of add_node changed", poke(0x080284A4, bytes.fromhex("4560")), TABLE),
    ("dispatcher literal points elsewhere", poke(E.LIT_DISPATCH, struct.pack("<I", 0x20000D7C)), TABLE),
    ("lookup literal points elsewhere", poke(E.LIT_LOOKUP, struct.pack("<I", 0x20000D70)), TABLE),
    ("builder literal points elsewhere", poke(E.LIT_BUILDER, struct.pack("<I", 0x20000D7C)), TABLE),
    ("a second call of the builder", poke(FREE, E.bl_encode(FREE, E.BUILDER)), TABLE),
    ("a function pointer to the builder", poke(FREE, struct.pack("<I", E.BUILDER | 1)), TABLE),
    ("a node name pointer that is not a string in the image", poke(0x0801D7D4, bytes.fromhex("0149")) , TABLE),
    ("a handler pointer that is not Thumb", poke(0x0801DBB8, struct.pack("<I", 0x0801A564)), TABLE),
    ("new code that writes into the tree's RAM (base + offset)", plant_write, TABLE),
    ("new code that passes a pointer into the tree's RAM to a function", plant_pointer, TABLE),
    ("wrong base address", None, TABLE),
]


def main():
    stock = E.load_image(E.STOCK_BIN)
    ok = True
    for what, damage, table in CASES:
        img = bytearray(stock)
        try:
            if damage:
                damage(img)
        except R.ReworkError as e:
            print(f"FAIL  {what}: could not prepare the case: {e}")
            ok = False
            continue
        before = bytes(img)
        try:
            R.apply(img, 0x08000000 if what == "wrong base address" else E.BASE, table)
            print(f"FAIL  {what}: accepted")
            ok = False
        except R.ReworkError as e:
            good = bytes(img) == before
            ok &= good
            print(f"{'ok  ' if good else 'FAIL'}  {what}: refused ({str(e)[:110]}){'' if good else ' BUT THE IMAGE CHANGED'}")
        except Exception as e:                           # anything else is a bug in apply()
            print(f"FAIL  {what}: {type(e).__name__}: {e}")
            ok = False
    img = bytearray(stock)
    R.apply(img, E.BASE, TABLE)
    print(f"ok    the undamaged image is accepted ({sum(a != b for a, b in zip(img, stock))} bytes changed)")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
