#!/usr/bin/env python3
"""Self-test of the static checks in tools/check_package.py: the patch's own code holds no way to write the flash and
no system reset.

    python -B tools/test_check_package.py         prints `all passed`, or the failures (exit 1)

The checks work on bytes alone, so most tests make a slot of their own: a made-up "stock" image and the patch's code
put into the code regions. Two tests read OWON's files when they are there (extracted/mcu_app.bin, the build in
fw/build/usb/Scope.upp) and say `skipped` otherwise. Standard library only, no USB, nothing is sent anywhere."""
import os
import struct
import sys
import traceback

TOOLS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)
import check_package as cp  # noqa: E402
import upp_tool  # noqa: E402

BASE = cp.BASE
STOCK_BIN = os.path.join(ROOT, "extracted", "mcu_app.bin")
BUILD = os.environ.get("OPENHDS_BUILD", os.path.join(ROOT, "fw", "build", "usb", "Scope.upp"))
FLASH5 = 0x08077888                                   # a code region (fw/link.ld FLASH5): where the made-up code goes
KEEPSET = 0x08078388                                  # keepset's place in build 29344263 (FLASH5)


def bl(src, dst, link=True):
    """Thumb-2 BL (T1), or B.W (T4) with link=False, from src to dst (as tools/build_patch.py writes them)."""
    off = dst - (src + 4)
    s = (off >> 24) & 1
    i1, i2 = (off >> 23) & 1, (off >> 22) & 1
    j1, j2 = (~(i1 ^ s)) & 1, (~(i2 ^ s)) & 1
    return struct.pack("<HH", 0xF000 | (s << 10) | ((off >> 12) & 0x3FF),
                       (0xD000 if link else 0x9000) | (j1 << 13) | (j2 << 11) | ((off >> 1) & 0x7FF))


def mov16(top, rd, imm):
    """MOVW (top=False) or MOVT (top=True) rd, #imm (Thumb-2, T3 / T1)."""
    hw1 = (0xF2C0 if top else 0xF240) | ((imm >> 11) & 1) << 10 | (imm >> 12) & 0xF
    hw2 = ((imm >> 8) & 7) << 12 | rd << 8 | imm & 0xFF
    return struct.pack("<HH", hw1, hw2)


def word(v):
    return struct.pack("<I", v)


def made_up_stock():
    """A stock image of the right length: a pattern of Thumb no-ops (0xBF00), which matches none of the checks."""
    return bytes(b"\x00\xbf" * (cp.STOCK_LEN // 2))


def slot(stock, code=None, keep_to=KEEPSET):
    """The application slot: the stock image, erased flash behind it, the start-up's `bl keepset` (unless keep_to is
    None), and code = {address: bytes} put in."""
    img = bytearray(stock + b"\xff" * (cp.APP_LEN - len(stock)))
    if keep_to is not None:
        img[cp.KEEP_SITE - BASE:cp.KEEP_SITE - BASE + 4] = bl(cp.KEEP_SITE, keep_to)
    for a, b in (code or {}).items():
        img[a - BASE:a - BASE + len(b)] = b
    return bytes(img)


# keepset as the build makes it: push, a few instructions, pop, its literals (the parameter page save among them)
KEEPSET_CODE = (bytes.fromhex("f8b5144b" "00bf00bf" "0d4f" "b847" "f8bd" "00bf") + word(0x20001000) + word(0x0804075D)
                + word(0x0801C861) + word(0x0802FEA5))
BENIGN = bytes.fromhex("10b5" "024b" "9847" "10bd") + word(0x20001000) + word(0x0801561B) + word(0x40021000)


def problems(img, stock):
    return cp.forbidden_refs(img, stock)


def t_clean_code_passes():
    """Ordinary code (stock helpers by address, RAM, another peripheral) and keepset with the parameter page save."""
    stock = made_up_stock()
    img = slot(stock, {FLASH5: BENIGN, KEEPSET: KEEPSET_CODE})
    got = problems(img, stock)
    assert got == [], got
    pieces = cp.own_code(img, stock)
    assert any(lo == FLASH5 and hi >= KEEPSET + len(KEEPSET_CODE) for lo, hi in pieces), pieces
    return f"no finding; own code {sum(hi - lo for lo, hi in pieces)} bytes in {len(pieces)} piece(s)"


def t_flash_controller_address_fails():
    """A literal that names a register of the flash controller (FMC, 0x40022000..0x400223FF on the GD32F303)."""
    stock = made_up_stock()
    for v in (0x40022000, 0x40022010, 0x40022044, 0x400223FC):
        got = problems(slot(stock, {FLASH5: BENIGN + word(v)}), stock)
        assert len(got) == 1 and got[0][0] == FLASH5 + len(BENIGN) and "flash controller" in got[0][1], (hex(v), got)
    for v in (0x40021000, 0x40021FFC, 0x40022400):             # RCC, the last word before the FMC, the first behind it
        assert problems(slot(stock, {FLASH5: BENIGN + word(v)}), stock) == [], hex(v)
    return "0x40022000..0x400223FF found, the addresses around it not"


def t_flash_keys_fail():
    """The two unlock keys of the flash controller: no erase or program without them."""
    stock = made_up_stock()
    for v in (0x45670123, 0xCDEF89AB):
        got = problems(slot(stock, {FLASH5 + 8: word(v)}), stock)
        assert len(got) == 1 and "unlock key" in got[0][1], (hex(v), got)
    return "both keys found"


def t_movw_movt_pairs_are_read():
    """A 32-bit value built by MOVW + MOVT (as GCC does with -mslow-flash-data or -mpure-code) counts like a literal."""
    stock = made_up_stock()
    fmc = mov16(False, 3, 0x2004) + bytes.fromhex("00bf") + mov16(True, 3, 0x4002)
    got = problems(slot(stock, {FLASH5: BENIGN + fmc}), stock)
    assert len(got) == 1 and "flash controller" in got[0][1], got
    rcc = mov16(False, 3, 0x1000) + mov16(True, 3, 0x4002)
    assert problems(slot(stock, {FLASH5: BENIGN + rcc}), stock) == []
    other = mov16(False, 2, 0x2004) + mov16(True, 3, 0x4002)        # two registers: no value of 0x40022004
    assert problems(slot(stock, {FLASH5: BENIGN + other}), stock) == []
    key = mov16(False, 1, 0x0123) + mov16(True, 1, 0x4567)
    got = problems(slot(stock, {FLASH5: BENIGN + key}), stock)
    assert len(got) == 1 and "unlock key" in got[0][1], got
    return "FMC address and key from MOVW/MOVT found; another peripheral and two registers not"


def t_stock_flash_routines_fail():
    """A call (BL, B.W) or a function pointer to a stock routine that erases or programs the flash."""
    stock = made_up_stock()
    at = FLASH5 + len(BENIGN)
    for target in (0x08038EAC, 0x08038E00, 0x08039004, 0x0803E34C, 0x080155CC, 0x0804069C, 0x08040730):
        for code in (bl(at, target), bl(at, target, link=False), word(target | 1)):
            got = problems(slot(stock, {FLASH5: BENIGN, at: code}), stock)
            assert len(got) == 1 and got[0][0] == at and "stock flash routine" in got[0][1], (hex(target), code.hex(), got)
    for target in (0x08038FE2, 0x0802FEA4, 0x0801C860):         # the word copy that reads flash, the CRC, SPI1: reads
        assert problems(slot(stock, {FLASH5: BENIGN, at: bl(at, target)}), stock) == [], hex(target)
        assert problems(slot(stock, {FLASH5: BENIGN, at: word(target | 1)}), stock) == [], hex(target)
    return "7 routines as BL, B.W and pointer; the flash reads not"


def t_parameter_page_save_only_from_keepset():
    """fw/keepset.c calls the stock parameter page save (FUN_0804075C) on purpose; nothing else of ours may."""
    stock = made_up_stock()
    assert problems(slot(stock, {KEEPSET: KEEPSET_CODE}), stock) == []
    got = problems(slot(stock, {KEEPSET: KEEPSET_CODE, FLASH5: BENIGN + word(0x0804075D)}), stock)
    assert len(got) == 1 and got[0][0] == FLASH5 + len(BENIGN) and "parameter page" in got[0][1], got
    at = FLASH5 + len(BENIGN)
    got = problems(slot(stock, {KEEPSET: KEEPSET_CODE, FLASH5: BENIGN, at: bl(at, 0x0804075C)}), stock)
    assert len(got) == 1 and "parameter page" in got[0][1], got
    # the start-up's call no longer leads to that code: then it is not keepset, and the save is refused
    got = problems(slot(stock, {KEEPSET: KEEPSET_CODE}, keep_to=FLASH5), stock)
    assert len(got) == 1 and "parameter page" in got[0][1], got
    got = problems(slot(stock, {KEEPSET: KEEPSET_CODE}, keep_to=None), stock)
    assert len(got) == 1 and "parameter page" in got[0][1], got
    # keepset is short: a literal far behind its entry is not keepset's
    far = KEEPSET + cp.KEEPSET_MAX
    got = problems(slot(stock, {KEEPSET: KEEPSET_CODE, far: word(0x0804075D)}), stock)
    assert len(got) == 1 and got[0][0] == far, got
    return "allowed inside keepset only (found from the start-up's bl, at most %d bytes)" % cp.KEEPSET_MAX


def t_system_reset_fails():
    """AIRCR's key 0x05FA (SYSRESETREQ: the power latch drops and the scope switches off), in the forms a compiler
    makes, and the stock NVIC_SystemReset."""
    stock = made_up_stock()
    at = FLASH5 + len(BENIGN)
    for code in (word(0x05FA0004), word(0x05FA0000), mov16(False, 0, 0x0004) + mov16(True, 0, 0x05FA),
                 mov16(True, 1, 0x05FA)):
        got = problems(slot(stock, {FLASH5: BENIGN, at: code}), stock)
        assert len(got) == 1 and "system reset" in got[0][1], (code.hex(), got)
    for code, name in ((bl(at, 0x08041958), "NVIC_SystemReset"), (word(0x08041959), "NVIC_SystemReset"),
                       (bl(at, 0x0803E324), "AIRCR write"), (word(0x0803E325), "AIRCR write")):
        got = problems(slot(stock, {FLASH5: BENIGN, at: code}), stock)
        assert len(got) == 1 and got[0][1].startswith("system reset") and name in got[0][1], (code.hex(), got)
    # what fw/reboot.c does write is allowed: ICSR, VTOR (from 0xE000E000 by offsets), the watchdog
    reboot = (bytes.fromhex("72b6" "4ff0e023" "c2f8043d" "00bf") + word(0x40003000) + word(0xE000E1A0)
              + word(0xE000ED08))
    assert problems(slot(stock, {FLASH5: BENIGN, at: reboot}), stock) == []
    return ("0x05FA0004, 0x05FA0000, MOVW/MOVT, MOVT alone, NVIC_SystemReset and the stock AIRCR write found; "
            "reboot.c's writes not")


def t_only_the_patch_code_is_read():
    """Behind the patch's code a region still holds what the stock image had there (glyphs, tables, strings), never
    run: a value there is no finding. Bytes outside the code regions are not the patch's code either."""
    stock = bytearray(made_up_stock())
    behind = FLASH5 + 0x400
    stock[behind - BASE:behind - BASE + 4] = word(0x40022000)       # stock data inside the region, behind our code
    outside = 0x08038DA8                                             # (the stock flash driver's own literal)
    stock[outside - BASE:outside - BASE + 4] = word(0x40022000)
    stock = bytes(stock)
    img = slot(stock, {FLASH5: BENIGN})
    assert problems(img, stock) == [], problems(img, stock)
    pieces = cp.own_code(img, stock)
    mine = [(lo, hi) for lo, hi in pieces if lo == FLASH5]
    assert mine == [(FLASH5, FLASH5 + len(BENIGN))], [(hex(a), hex(b)) for a, b in pieces]
    img = slot(stock, {FLASH5: BENIGN, behind + 8: b"\x01"})        # the code now reaches past the stock value
    got = problems(img, stock)
    assert len(got) == 1 and got[0][0] == behind, got
    return "stock data behind the code and outside the regions not read; read once the code reaches over it"


def t_branch_decoder_round_trip():
    """check_package reads BL and B.W the way build_patch writes them, forwards and backwards."""
    img = bytearray(cp.APP_LEN)
    for src, dst in ((0x08077888, 0x08038EAC), (0x08038000, 0x0807C000), (0x0804A498, 0x0804A49C)):
        for link in (True, False):
            img[src - BASE:src - BASE + 4] = bl(src, dst, link)
            assert cp.branch_target(bytes(img), src) == dst, (hex(src), hex(dst), link)
    assert cp.branch_target(bytes(img), 0x08000000 + 0xC800 + 0x100) is None
    return "6 branches"


def t_the_stock_routines_are_what_the_list_says():
    """On OWON's image: every routine the list names holds one of the patterns (the FMC, a key, a call into the driver)
    or is the reset; outside the listed ranges no code holds an FMC literal or a key. So a copy of any of them in our
    code would be found, and the list misses no routine that touches the flash controller directly."""
    if not os.path.isfile(STOCK_BIN):
        return "skipped: no extracted/mcu_app.bin here"
    stock = open(STOCK_BIN, "rb").read()
    hits = [(BASE + o, v) for o in range(0, len(stock) - 3, 4) for v in struct.unpack_from("<I", stock, o)
            if cp.FMC[0] <= v < cp.FMC[1] or v in cp.FMC_KEYS or v >> 16 == cp.VECTKEY]
    assert hits, "no FMC literal at all: not the image the list was made from"
    outside = [f"{a:08X}={v:08X}" for a, v in hits if not any(lo <= a < hi for lo, hi, _ in cp.STOCK_FLASH)]
    assert not outside, f"FMC / key / reset literals outside the listed routines: {outside}"
    for lo, hi, what in cp.STOCK_FLASH:
        inside = [v for a, v in hits if lo <= a < hi]
        calls = [cp.branch_target(stock, a) for a in range(lo, hi - 3, 2)]
        into_driver = [t for t in calls if t is not None and any(a <= t < b for a, b, w in cp.STOCK_FLASH if w == cp.DRIVER)]
        assert inside or into_driver or lo == cp.PARAM_SAVE[0], f"{what}: neither an FMC literal nor a call into the driver"
    return f"{len(hits)} literals, all inside the {len(cp.STOCK_FLASH)} listed ranges"


def t_the_build_passes():
    """The current build (fw/build/usb/Scope.upp): no finding, and keepset's parameter page save is the one allowed."""
    if not (os.path.isfile(BUILD) and os.path.isfile(STOCK_BIN)):
        return "skipped: no build package or no extracted/mcu_app.bin here"
    plain = upp_tool.decode(open(BUILD, "rb").read())
    _, off, size, _ = struct.unpack_from("<IIII", plain, 0x60)
    app, stock = plain[off:off + size], open(STOCK_BIN, "rb").read()
    got = problems(app, stock)
    assert got == [], [f"{a:08X} {w}" for a, w in got]
    keep = cp.branch_target(app, cp.KEEP_SITE)
    window = app[keep - BASE:keep - BASE + cp.KEEPSET_MAX]
    assert word(0x0804075D) in window, "keepset does not name the parameter page save: the allowance is not used"
    return f"no finding in {sum(hi - lo for lo, hi in cp.own_code(app, stock))} bytes of own code; keepset at {keep:08X}"


def main():
    failed = 0
    for name, fn in sorted((k, v) for k, v in globals().items() if k.startswith("t_")):
        try:
            note = fn()
            if note:
                print(f"{name}: {note}")
        except Exception:
            failed += 1
            print(f"FAILED {name}")
            traceback.print_exc()
    print("all passed" if not failed else f"{failed} FAILED")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
