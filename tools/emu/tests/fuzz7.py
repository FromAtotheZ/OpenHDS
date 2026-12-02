"""Step 7 fuzz: the build with keepset (keep the settings across an install) against step 5b. PC only.

    python tools/emu/tests/fuzz7.py [--seed N] [--steps N] [--strips] [--new PATH] [--ref PATH]
                                    [--out DIR] [--explore] [--quiet]
    python tools/emu/tests/fuzz7.py --new PATH --make-ref FILE     (the same image without the call)

Two machines get the same random steps (the steps and the comparison of fuzz5.py):
  A  the new build, fw/build/step7/Scope.upp
  C  the reference, fw/build/step5b/Scope.upp (build 28902767, on the scope)
The two images differ in the four bytes of the start-up routine that are the call of keepset, in
keepset's own bytes and in the digits of the build number (checked before the first step). Unlike in
the other fuzzes the machines do not begin with the emulator's boot (an empty drive: the stock reset,
which never reaches keepset) but with a start of every day: a drive with settings saved by the
firmware (test_step7.drive), no install since, a power cycle. On A that start goes through keepset,
which returns at once (checked: the routines entered are load > keepset > menus).
After every step: the same picture and number of pictures, the same FPGA register writes in order,
the same reply to every command, the same RAM below the stock stack and in the patch's block but
for About's checksum word (copied from C after every step; the build number's digits in A's
emulated flash are replaced by C's, as in fuzz5.py).
"""
import argparse
import os
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import emu_support as S                            # noqa: E402
import fuzz5                                       # noqa: E402
import test_step7 as T7                            # noqa: E402
from tools.emu import firmware as F               # noqa: E402

EXPECTED = [(fuzz5.CRC_WORD, fuzz5.CRC_WORD + 4, "About's checksum: the CRC of the image itself (copied from C after every step)")]
SITE = (0x0803F294, 0x0803F298)


class Pair(fuzz5.Pair):
    compare_new_query = True

    def __init__(self, new, ref, strips=False, quiet=True):
        disk, _ = T7.drive()
        a, c = T7.Start(new, disk), T7.Start(ref, disk)             # a start of every day on both
        assert a.start_seq == T7.ORDINARY_NEW and c.start_seq == T7.ORDINARY_REF, (a.start_seq, c.start_seq)
        self.a, self.c = a.m, c.m
        same = self.a.image.build_id() == self.c.image.build_id()   # (a reference made by --make-ref: the same build)
        self.digits = [] if same else fuzz5.same_build_number(self.a, self.c)
        self.strips = strips
        self.boot = (self.a.snapshot(), self.c.snapshot())
        self.replies, self.new_queries, self.fault = [], 0, None
        self.start()


def start_check(p):
    a, c = p.a.image.data, p.c.image.data
    keep, size = T7.keepset_address(), T7.keepset_size()
    diff = [F.BASE + i for i in range(len(a)) if a[i] != c[i]]
    stray = [x for x in diff if not (SITE[0] <= x < SITE[1] or keep <= x < keep + size or any(d <= x < d + 8 for d in p.digits))]
    assert len(a) == len(c) and diff and not stray, [hex(x) for x in stray[:8]]


def run(new, ref, seed, steps, strips=False, explore=False, say=print, out_dir=None):
    return fuzz5.run(new, ref, seed, steps, strips=strips, explore=explore, say=say, out_dir=out_dir, pair=Pair, expected=EXPECTED,
                     patch_expected=[], start=start_check)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--steps", type=int, default=200)
    ap.add_argument("--strips", action="store_true", help="both machines start with Screen memory = Strips")
    ap.add_argument("--new", default=T7.NEW)
    ap.add_argument("--ref", default=T7.REF)
    ap.add_argument("--out", default=None, help="folder for the log and for pictures of differences")
    ap.add_argument("--explore", action="store_true", help="go on after a difference; list every RAM range that differed")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--make-ref", metavar="FILE", help="write --new's application image with the stock bytes in place of the "
                    "call of keepset (a reference for a build that has no other: STEP7_REF / --ref), and stop")
    args = ap.parse_args()
    if args.make_ref:
        with open(args.make_ref, "wb") as f:
            f.write(T7.without_the_call(args.new))
        print(f"wrote {args.make_ref}: {os.path.relpath(args.new, S.ROOT)} with {T7.SITE_STOCK.hex()} at {T7.SITE:#010x}")
        return 0
    log = None
    if args.out:
        os.makedirs(args.out, exist_ok=True)
        log = open(os.path.join(args.out, f"fuzz7_seed{args.seed}{'_strips' if args.strips else ''}.log"), "w", encoding="utf-8")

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
    say(f"build number: {len(c['digits'])} places in A's flash made the reference's ({', '.join(f'{a:#x}' for a in c['digits'])})")
    if args.explore or c["ram_ranges"]:
        say("RAM ranges outside the list that differed at the end of a step (first step, what it was):")
        for k, (i, what) in c["ram_ranges"].items():
            say(f"  {k}  step {i}: {what}")
    say(fuzz5.summary(args.seed, args.strips, c) + "; both machines began with a start that loaded saved settings")
    return 1 if c["bad"] else 0


if __name__ == "__main__":
    sys.exit(main())
