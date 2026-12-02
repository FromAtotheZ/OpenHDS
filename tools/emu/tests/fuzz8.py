"""Step 8 fuzz: the integrated build against the feature branch's last build, step for step. PC only.

    python tools/emu/tests/fuzz8.py [--seed N] [--steps N] [--strips] [--new PATH] [--ref PATH]
                                    [--out DIR] [--explore] [--quiet]

Two machines get the same random steps (the steps and the comparison of fuzz5.py):
  A  the new build, fw/build/step8/Scope.upp: the feature branch's sources built with the main
     tree's scripts - the stock SCPI tree as a table in flash and the 3,016 bytes it was built in
     free (step 5b), keepset in the start-up routine (step 7)
  C  the reference, experiments/quick/ws/fw/build/meterfast/Scope.upp (build 28910460): the same
     sources but keepset, built with the scripts of step 5a (the tree built in RAM by the stock
     builder)
Checked before the first step: every symbol of the two builds has the same address (the placement
is the same, so a pointer in RAM is the same pointer), and the images differ only where they must:
the table, the two literals and the builder's call (step 5b), the call of keepset and keepset
itself (step 7), the digits of the build number. The emulator's boot is a start with an empty
drive: the stock reset, which never reaches keepset; keepset's own proofs are test_step7.py and
fuzz7.py.
After every step: the same picture and number of pictures, the same FPGA register writes in order,
the same reply to every command byte for byte, the same RAM below the stock stack and in the patch's
block but for fuzz5b.py's three ranges (the freed block, which must be zero on A; the builder's two
counters; About's checksum word, copied from C after every step). The build number's digits in A's
emulated flash are replaced by C's; nothing is masked in a picture or a reply.
"""
import argparse
import os
import subprocess
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import emu_support as S                            # noqa: E402
import fuzz5                                       # noqa: E402
import fuzz5b                                      # noqa: E402
import test_step7 as T7                            # noqa: E402
from tools.emu import firmware as F               # noqa: E402

NEW = os.path.join(S.ROOT, "fw", "build", "step8", "Scope.upp")
REF = os.path.join(S.ROOT, "experiments", "quick", "ws", "fw", "build", "meterfast", "Scope.upp")
NM = os.path.join(os.path.expanduser("~"), "re-tools", "xpack-arm-none-eabi-gcc-15.2.1-1.1", "bin", "arm-none-eabi-nm.exe")
EXPECTED = fuzz5b.EXPECTED


def symbols(package):
    """{(name, kind): sorted addresses} of the build's ELF (beside the package)."""
    elf = os.path.join(os.path.dirname(package), "patch.elf")
    out = {}
    for line in subprocess.run([NM, elf], capture_output=True, text=True, check=True).stdout.splitlines():
        parts = line.split()
        if len(parts) == 3:
            out.setdefault((parts[2], parts[1]), []).append(int(parts[0], 16))
    return {k: sorted(v) for k, v in out.items()}


def same_placement(new, ref):
    """Every symbol of the reference is at the same address in the new build, which has keepset more."""
    a, c = symbols(new), symbols(ref)
    moved = sorted(k for k in c if a.get(k) != c[k])
    more = sorted(k for k in a if k not in c)
    return moved, more, len(c)


def start_check(p, new=NEW, ref=REF):
    a, c = p.a.image.data, p.c.image.data
    nop = fuzz5b.NOP_SITE - F.BASE
    assert a[nop:nop + 4] == bytes.fromhex("00bf00bf") and c[nop:nop + 4] == bytes.fromhex("fff7f1f9")
    keep, size = T7.keepset_address(), T7.keepset_size()
    planned = ([fuzz5b.TABLE, (fuzz5b.NOP_SITE, fuzz5b.NOP_SITE + 4), (T7.SITE, T7.SITE + 4), (keep, keep + size)]
               + [(x, x + 4) for x in fuzz5b.LITERALS])
    diff = [F.BASE + i for i in range(len(a)) if a[i] != c[i]]
    stray = [x for x in diff if not any(lo <= x < hi for lo, hi in planned) and not any(d <= x < d + 8 for d in p.digits)]
    assert len(a) == len(c) and not stray, [hex(x) for x in stray[:12]]
    assert c[T7.SITE - F.BASE:T7.SITE - F.BASE + 4] == T7.SITE_STOCK
    assert bytes(p.a.rd(fuzz5b.RAM2[0], fuzz5b.RAM2[1] - fuzz5b.RAM2[0])) == bytes(fuzz5b.RAM2[1] - fuzz5b.RAM2[0]), "the freed RAM is not zero"
    assert bytes(p.c.rd(fuzz5b.RAM2[0], 16 * 126)).count(0) < 16 * 126 - 400, "the reference has no tree in RAM"
    if os.path.exists(NM):
        moved, more, n = same_placement(new, ref)
        assert not moved and more == [("keepset", "T")], (moved[:6], more[:6])
        p.placement = f"{n} symbols of the reference at the same addresses in the new build, which has keepset more"
    else:
        p.placement = "symbol addresses not compared (no nm)"
    p.image_diff = len(diff)


def run(new, ref, seed, steps, strips=False, explore=False, say=print, out_dir=None):
    seen = {}

    def start(p):
        start_check(p, new, ref)
        seen["placement"], seen["diff"] = p.placement, p.image_diff
    c = fuzz5.run(new, ref, seed, steps, strips=strips, explore=explore, say=say, out_dir=out_dir, pair=fuzz5b.Pair, expected=EXPECTED,
                  patch_expected=[], start=start, each_step=fuzz5b.freed_ram_is_zero)
    c.update(seen)
    return c


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--steps", type=int, default=200)
    ap.add_argument("--strips", action="store_true", help="both machines start with Screen memory = Strips")
    ap.add_argument("--new", default=NEW)
    ap.add_argument("--ref", default=REF)
    ap.add_argument("--out", default=None, help="folder for the log and for pictures of differences")
    ap.add_argument("--explore", action="store_true", help="go on after a difference; list every RAM range that differed")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()
    log = None
    if args.out:
        os.makedirs(args.out, exist_ok=True)
        log = open(os.path.join(args.out, f"fuzz8_seed{args.seed}{'_strips' if args.strips else ''}.log"), "w", encoding="utf-8")

    def say(text):
        if log:
            log.write(text + "\n")
            log.flush()
        if not args.quiet:
            print(text, flush=True)
    say(f"new {os.path.relpath(args.new, S.ROOT)}, reference {os.path.relpath(args.ref, S.ROOT)}")
    say("RAM left out of the comparison:")
    for lo, hi, why in EXPECTED:
        say(f"  {lo:#010x}..{hi - 1:#010x}  {why}")
    c = run(args.new, args.ref, args.seed, args.steps, strips=args.strips, explore=args.explore, say=say, out_dir=args.out)
    say(f"images: {c['diff']} bytes differ, all in the table, the two literals, the builder's call, the call of keepset, keepset and the "
        f"build number; {c['placement']}")
    say(f"build number: {len(c['digits'])} places in A's flash made the reference's ({', '.join(f'{a:#x}' for a in c['digits'])})")
    if args.explore or c["ram_ranges"]:
        say("RAM ranges outside the list that differed at the end of a step (first step, what it was):")
        for k, (i, what) in c["ram_ranges"].items():
            say(f"  {k}  step {i}: {what}")
    say(fuzz5.summary(args.seed, args.strips, c) + "; the freed RAM was zero after every step")
    return 1 if c["bad"] else 0


if __name__ == "__main__":
    sys.exit(main())
