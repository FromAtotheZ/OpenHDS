"""Step 5b: the SCPI tree in flash - the rework's own equivalence tests, run on the image that ships.

    python tools/scpi_proof.py [--quick] [--step DIR] [--out FILE]      (unicorn and capstone: ~/re-tools/pyenv)

Takes the build's two images from fw/build/step5b/ (copies of what tools/build_patch.py wrote):
  mcu_app_pre_scpi.bin   the image as built without step 8: the stock builder makes the tree in RAM
  mcu_app_patched.bin    the image that ships: table in flash, two literals, the builder's call -> nops
and shows, with the harness and the tests of experiments/ram/scpi_table (used as they are, read
only; nothing is written there):
  0. the first is the image of step 5a (fw/build/step5a, on the scope) but for the digits of the
     build number, the second differs from the first in the four ranges of step 8 and nowhere else,
     and ram_scpi.apply on the first gives the second byte for byte (so the tests below, which
     compare "original" and "reworked", compare exactly these two files);
     builds from step 44 on add step 8b (tools/build_patch.py fill_missing_handlers, the guard): every
     empty query / setter of a named record of the table points at a stand-in of ours (scpi_no_query,
     scpi_no_set: refuse, send nothing) instead of address 0, where the stock dispatcher faults. Then
     the stand-ins are read off the second image (one query, one setter, code in the patch's regions),
     ram_scpi.apply plus that fill must give the second image byte for byte, the stand-ins are run
     (the setter returns 2, the query NULL, neither writes RAM nor touches a peripheral), and the
     original's tree in RAM gets the same fill before the dispatch runs of 2, so that those compare the
     table with the tree it was made from. Without the fill each command that reaches an empty
     handler (the original would fault) is a mismatch, and the proof failed so on every build from
     step 44 to 2026-12-12;
  1. start-up: from the reset vector through main's initialisation and 10 passes of the main loop,
     twice (with the system block as the bootloader leaves it after an install, and as it is
     otherwise): executed blocks, RAM writes and peripheral writes equal but for the builder's run;
     registers equal again after the wrapper; no access to the freed RAM or to the table by the
     start-up code of the reworked image (test_equivalence.compare_start_up);
  2. dispatch: every command string of commands.command_set through the firmware's own queue and
     command loop up to the call of the handler, original against reworked: the same handler, the
     same registers, RAM and writes; the reworked image reads the table where the original read
     the tree and never touches the freed RAM (test_equivalence.compare_dispatch).
The package fw/build/step5b/Scope.upp must hold the second image. Exit status 1 if anything fails.
"""
import hashlib
import os
import struct
import sys
import time

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import build_patch as bp                            # noqa: E402
sys.path.insert(0, bp.SCPI_DIR)
import scpi_emu as E                                # noqa: E402
import ram_scpi as R                                # noqa: E402
import commands                                     # noqa: E402
import test_equivalence as T                        # noqa: E402

STEP = os.path.join(ROOT, "fw", "build", "step5b")
STEP5A = os.path.join(ROOT, "fw", "build", "step5a", "mcu_app_patched.bin")
QUERY, SETTER = 4, 8                                # offsets of the two handlers in a 16-byte node record


def fill_empty(rd32, wr32, records, stand):
    """Step 8b on a node array at `records` (flash table or RAM tree): each named record's empty handler (offset in
    `stand`) gets that stand-in. Returns {offset: how many}."""
    n = dict.fromkeys(stand, 0)
    for i in range(bp.SCPI_MAX_NODES):
        at = records + 16 * i
        if rd32(at):
            for k, h in stand.items():
                if not rd32(at + k):
                    wr32(at + k, h)
                    n[k] += 1
    return n


def stand_ins(applied, shipped, lo):
    """The stand-ins of step 8b as the shipped table has them: {QUERY: addr, SETTER: addr} for the handlers that are
    empty after ram_scpi.apply but not in the shipped image ({} for a build without step 8b), and how many handler
    words differ otherwise (another value where apply gave one, an unnamed record, two different stand-ins)."""
    w = lambda img, a: struct.unpack_from("<I", img, a - bp.BASE)[0]
    stand, odd = {}, 0
    for i in range(bp.SCPI_MAX_NODES):
        at = lo + 16 * i
        for k in (QUERY, SETTER):
            a, s = w(applied, at + k), w(shipped, at + k)
            if a != s and not (a == 0 and w(applied, at) and stand.setdefault(k, s) == s):
                odd += 1
    return stand, odd


def run_stand_in(image, func, args):
    """Call a stand-in in a fresh machine: (it returned, r0, RAM writes outside the top 256 bytes of the stack,
    peripheral accesses)."""
    m = E.Machine(image)
    sp = struct.unpack_from("<I", image, 0)[0]
    m.set_reg(13, sp)
    writes = []
    m.watch(E.RAM_LO, sp - 256, writes, reads=False)
    at = m.call(func, args, max_insns=10_000)
    return at == E.TRAP, m.reg(0), len(writes), m.periph_reads + m.periph_writes


def main():
    global STEP
    quick = "--quick" in sys.argv[1:]
    out_path = sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else None
    if "--step" in sys.argv:                        # a later build's folder (the same three files); not compared with step 5a
        STEP = os.path.abspath(sys.argv[sys.argv.index("--step") + 1])
    name = os.path.relpath(STEP, ROOT).replace("\\", "/")
    out, ok = [], True
    t0 = time.time()

    def say(text):
        out.append(text)
        print(text, flush=True)

    def check(cond, text):
        nonlocal ok
        ok &= bool(cond)
        say(("ok    " if cond else "FAIL  ") + text)

    pre = open(os.path.join(STEP, "mcu_app_pre_scpi.bin"), "rb").read()
    new = open(os.path.join(STEP, "mcu_app_patched.bin"), "rb").read()
    packed = E.load_image(os.path.join(STEP, "Scope.upp"))
    say(f"original  {name}/mcu_app_pre_scpi.bin  {len(pre)} bytes, sha256 {hashlib.sha256(pre).hexdigest()[:16]}")
    say(f"reworked  {name}/mcu_app_patched.bin   {len(new)} bytes, sha256 {hashlib.sha256(new).hexdigest()[:16]}")
    check(bytes(packed) == new, f"the package {name}/Scope.upp holds the reworked image")
    # 0. what the two images are
    if name == "fw/build/step5b":
        a = open(STEP5A, "rb").read()
        d = [i for i in range(len(a)) if a[i] != pre[i]] if len(a) == len(pre) else None
        check(d is not None and 0 < len(d) <= 24 and all(0x30 <= a[i] <= 0x39 and 0x30 <= pre[i] <= 0x39 for i in d),
              f"the original is the image of step 5a (fw/build/step5a/mcu_app_patched.bin) but for {len(d or [])} bytes, all digits of the build number")
    else:
        say(f"      (the original is this build without its last step, as tools/build_patch.py wrote it; not an image that was on the scope)")
    lo, hi = bp.SCPI_TABLE
    nop = bp.SCPI_NOP[0]
    planned = [(lo, hi), (nop, nop + 4)] + [(x, x + 4) for x in bp.SCPI_LITERALS]
    d = [bp.BASE + i for i in range(len(pre)) if pre[i] != new[i]]
    check(len(pre) == len(new) and d and all(any(x <= i < y for x, y in planned) for i in d),
          f"the reworked image differs from the original in {len(d)} bytes, all in the table {lo:#x}..{hi - 1:#x}, the two literals and the call at {nop:#x}")
    again = bytearray(pre)
    rep = R.apply(again, E.BASE, lo, ignore_refs=[(x, y) for _, _, x, y in bp.REGIONS])
    # step 8b (the guard, builds from step 44 on): the stand-ins in the empty handlers of the table
    stand, odd = stand_ins(again, new, lo)
    if stand:
        names = {QUERY: "query", SETTER: "setter"}
        check(not odd and all(h & 1 and any(x <= h < y for _, _, x, y in bp.REGIONS) for h in stand.values()),
              "step 8b: where the table has no handler after ram_scpi.apply, the reworked image has one stand-in per kind, "
              "code of the patch: " + ", ".join(f"{names[k]} {h:#x}" for k, h in sorted(stand.items()))
              + (f" ({odd} other handler words differ)" if odd else ""))
        filled = fill_empty(lambda a: struct.unpack_from("<I", again, a - bp.BASE)[0],
                            lambda a, v: struct.pack_into("<I", again, a - bp.BASE, v), lo, stand)
        check(bytes(again) == new, "ram_scpi.apply on the original, then step 8b (" + ", ".join(
            f"{n} empty {names[k]} handlers -> the stand-in" for k, n in sorted(filled.items())) + "), gives the reworked image byte for byte")
        for k, args, want in ((SETTER, (E.ARG_BUF,), 2), (QUERY, (), 0)):
            if k in stand:
                ret, r0, w, p = run_stand_in(new, stand[k], args)
                check(ret and r0 == want and not w and not p,
                      f"the {names[k]} stand-in {stand[k]:#x} returns {r0:#x} (want {want:#x}: "
                      f"{'refused, status 2' if k == SETTER else 'no reply'}), {w} RAM writes, {p} peripheral accesses")
    else:
        filled = {}
        check(bytes(again) == new, "ram_scpi.apply on the original gives the reworked image byte for byte (no step 8b stand-ins in this build)")
    say(R.format_report(rep))
    orig, new = bytearray(pre), bytearray(new)
    # 1. start-up, twice
    if not quick:
        say("\n-- start-up A: the scope's runtime data, 'upgraded' word set to 1 as the bootloader leaves it --")
        ok1, _, _, _ = T.compare_start_up(orig, new, rep, out, quick, E.device_runtime_data(upgraded=1))
        ok &= ok1
    say("\n-- start-up B: the scope's runtime data as read over SWD after the V2.5.1 install ('upgraded' word 0) --")
    ok1, mo, mr, facts = T.compare_start_up(orig, new, rep, out, quick, E.device_runtime_data())
    ok &= ok1
    # 2. dispatch, from the state start-up B ends in
    b = E.tree_bases(orig)
    if stand:                                       # the tree the table was made from: the original's, with step 8b
        n = fill_empty(mo.rd32, lambda a, v: mo.wr(a, struct.pack("<I", v)), b["nodes"], stand)
        check(n == filled, f"step 8b on the original's tree in RAM ({b['nodes']:#x}) before the dispatch runs: " + ", ".join(
            f"{c} empty {names[k]} handlers -> the stand-in" for k, c in sorted(n.items())) + ", as in the table")
    tree = E.read_tree(mo.rd32, b["nodes"], mo.cstr)
    cmds = commands.command_set(tree)
    if quick:
        cmds = cmds[::25]
    say("\n-- dispatch (from the main-loop state that start-up B ends in) --")
    mark = len(out)
    ok2, counts = T.compare_dispatch(mo, mr, tree, rep, cmds, out, facts.get("checksum_words", ()))
    print("\n".join(out[mark:]), flush=True)
    ok &= ok2
    say(f"\nRESULT: {'PASS' if ok else 'FAIL'}  ({time.time() - t0:.0f} s"
        + (", --quick: a partial proof - start-up B only as far as the registers agree after the wrapper (no init, no "
           "main-loop pass: RAM2 in the idle loop is not checked), no start-up A, every 25th command; run it without "
           "--quick before an install)" if quick else ")"))
    if out_path:
        with open(out_path, "w", encoding="utf-8") as f:
            f.write("\n".join(out) + "\n")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
