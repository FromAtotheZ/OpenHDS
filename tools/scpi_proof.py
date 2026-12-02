"""Step 5b: the SCPI tree in flash - the rework's own equivalence tests, run on the image that ships.

    python tools/scpi_proof.py [--quick] [--out FILE]      (unicorn and capstone: ~/re-tools/pyenv)

Takes the build's two images from fw/build/step5b/ (copies of what tools/build_patch.py wrote):
  mcu_app_pre_scpi.bin   the image as built without step 8: the stock builder makes the tree in RAM
  mcu_app_patched.bin    the image that ships: table in flash, two literals, the builder's call -> nops
and shows, with the harness and the tests of experiments/ram/scpi_table (used as they are, read
only; nothing is written there):
  0. the first is the image of step 5a (fw/build/step5a, on the scope) but for the digits of the
     build number, the second differs from the first in the four ranges of step 8 and nowhere else,
     and ram_scpi.apply on the first gives the second byte for byte (so the tests below, which
     compare "original" and "reworked", compare exactly these two files);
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
    check(bytes(again) == new, "ram_scpi.apply on the original gives the reworked image byte for byte")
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
    tree = E.read_tree(mo.rd32, b["nodes"], mo.cstr)
    cmds = commands.command_set(tree)
    if quick:
        cmds = cmds[::25]
    say("\n-- dispatch (from the main-loop state that start-up B ends in) --")
    mark = len(out)
    ok2, counts = T.compare_dispatch(mo, mr, tree, rep, cmds, out, facts.get("checksum_words", ()))
    print("\n".join(out[mark:]), flush=True)
    ok &= ok2
    say(f"\nRESULT: {'PASS' if ok else 'FAIL'}  ({time.time() - t0:.0f} s{', --quick' if quick else ''})")
    if out_path:
        with open(out_path, "w", encoding="utf-8") as f:
            f.write("\n".join(out) + "\n")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
