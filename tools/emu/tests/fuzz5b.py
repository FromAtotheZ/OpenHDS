"""Step 5b fuzz: the image with the SCPI tree in flash against the image of step 5a, step for step. PC only.

    python tools/emu/tests/fuzz5b.py [--seed N] [--steps N] [--strips] [--watch] [--new PATH] [--ref PATH]
                                     [--out DIR] [--explore] [--quiet]

Two machines get the same random steps (the steps and the comparison of fuzz5.py):
  A  the new build, fw/build/step5b/Scope.upp: the stock SCPI tree as a table in flash, the builder's
     call in the start-up path two nops, the 3,016 bytes of RAM it was built in free (fw/link.ld RAM2)
  C  the reference, fw/build/step5a/Scope.upp (build 28899978, on the scope): the same sources and the
     same placement, the tree built in RAM by the stock builder
After every step: the same picture and number of pictures, the same FPGA register writes in the same
order, the same reply to every command byte for byte (`:DECode? M` too: both builds have it), the
same RAM below the stock stack and in the patch's block but for the ranges of EXPECTED. And on A:
  - every byte of the freed RAM is still the zero the start-up code wrote (so nothing of the stock
    firmware and nothing of ours has written it; in this build no variable lives there);
  - with --watch (slower): a hook on the emulated memory counts every read and write of the freed RAM
    (there must be none) and notes the address of every instruction that reads the table (they must
    be the dispatcher FUN_08019F80, the child lookup FUN_08012F1C, or the firmware's flash checksum).
As in fuzz5.py the build number's digits in A's emulated flash are replaced by C's and About's
checksum word is copied from C after every step; nothing is masked in a picture or a reply.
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
from tools.emu import firmware as F               # noqa: E402
from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE     # noqa: E402
from unicorn.arm_const import UC_ARM_REG_PC       # noqa: E402

NEW = os.path.join(S.ROOT, "fw", "build", "step5b", "Scope.upp")
REF = os.path.join(S.ROOT, "fw", "build", "step5a", "Scope.upp")
RAM2 = (0x20000D6C, 0x20001934)                     # fw/link.ld: where the stock firmware built its SCPI tree
TABLE = (0x08063FE4, 0x08064BAC)                    # the tree in flash
NOP_SITE, LITERALS = 0x0801E3D2, (0x08019FFC, 0x08012F7C)
ATOI = 0x0800CEB4                                   # stock: text to number (its argument: the text)
# code that may read the table: the two routines that walk the tree, and the flash checksum (About's:
# FUN_0802FEA4 copies the whole application, piece by piece, through the word copy FUN_08038FE2)
TABLE_READERS = [(0x08019F80, 0x08019FFC, "dispatcher FUN_08019F80"), (0x08012F1C, 0x08012F7C, "child lookup FUN_08012F1C"),
                 (0x08038FE2, 0x08039002, "FUN_08038FE2 (the word copy of the firmware's flash checksum)")]
EXPECTED = [
    (RAM2[0], RAM2[1], "where the stock firmware builds its SCPI tree: the tree in C; in A the zeros of the start-up's .bss clear "
                       "(checked after every step), the patch's second RAM region, which has no user in this build"),
    (0x2000009C, 0x200000A4, "the tree builder's two counters (.data: 1 and 0 at the start); the builder, which A does not call, "
                             "leaves 125 and 124; nothing else uses them"),
    (fuzz5.CRC_WORD, fuzz5.CRC_WORD + 4, "About's checksum: the CRC of the image itself (copied from C after every step)"),
]


class Pair(fuzz5.Pair):
    compare_new_query = True


def start_check(p):
    """Before the first step: A is the reworked image, C is not, and they differ in nothing else."""
    a, c = p.a.image.data, p.c.image.data
    assert a[NOP_SITE - F.BASE:NOP_SITE - F.BASE + 4] == bytes.fromhex("00bf00bf") and c[NOP_SITE - F.BASE:NOP_SITE - F.BASE + 4] == bytes.fromhex("fff7f1f9")
    planned = [TABLE, (NOP_SITE, NOP_SITE + 4)] + [(x, x + 4) for x in LITERALS]
    diff = [F.BASE + i for i in range(len(a)) if a[i] != c[i]]
    stray = [x for x in diff if not any(lo <= x < hi for lo, hi in planned) and not any(d <= x < d + 8 for d in p.digits)]
    assert len(a) == len(c) and not stray, [hex(x) for x in stray[:8]]
    assert bytes(p.a.rd(RAM2[0], RAM2[1] - RAM2[0])) == bytes(RAM2[1] - RAM2[0]), "the freed RAM is not zero after the start"
    assert bytes(p.c.rd(RAM2[0], 16 * 126)).count(0) < 16 * 126 - 400, "the reference has no tree in RAM"


def freed_ram_is_zero(p):
    block = bytes(p.a.rd(RAM2[0], RAM2[1] - RAM2[0]))
    if block == bytes(len(block)):
        return []
    bad = [RAM2[0] + k for k in range(len(block)) if block[k]]
    return [f"FREED RAM WRITTEN on A: {len(bad)} bytes from {bad[0]:#x} to {bad[-1]:#x}"]


class Watch:
    """Counts every access to the freed RAM of a machine and notes who reads the table."""

    def __init__(self, m):
        self.m, self.ram, self.table_pcs, self.table_reads = m, [], {}, 0
        m.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self._ram, begin=RAM2[0], end=RAM2[1] - 1)
        m.uc.hook_add(UC_HOOK_MEM_READ, self._table, begin=TABLE[0], end=TABLE[1] - 1)
        m.uc.ctl_flush_tb()                         # code translated before the hooks were there would not call them
        # the watch must see an access that is made on purpose: the stock text-to-number routine
        # FUN_0800CEB4 reads the string it is given, here a byte of the freed RAM and one of the table
        for addr, seen in ((RAM2[0] + 100, lambda: len(self.ram)), (TABLE[0] + 16, lambda: self.table_reads)):
            m.irq(ATOI, (addr,))
            assert seen() >= 1, f"the watch did not see a read of {addr:#x}"
        self.ram, self.table_pcs, self.table_reads = [], {}, 0

    def _ram(self, uc, access, addr, size, value, _):
        if len(self.ram) < 50:
            self.ram.append((uc.reg_read(UC_ARM_REG_PC), access, addr, size))
        else:
            self.ram[-1] = self.ram[-1][:3] + (self.ram[-1][3] + 1,)

    def _table(self, uc, access, addr, size, value, _):
        pc = uc.reg_read(UC_ARM_REG_PC)
        self.table_reads += 1
        self.table_pcs[pc] = self.table_pcs.get(pc, 0) + 1

    def strangers(self):
        return {pc: n for pc, n in self.table_pcs.items() if not any(lo <= pc < hi for lo, hi, _ in TABLE_READERS)}

    def summary(self):
        by = {name: sum(n for pc, n in self.table_pcs.items() if lo <= pc < hi) for lo, hi, name in TABLE_READERS}
        return (f"freed RAM {RAM2[0]:#x}..{RAM2[1] - 1:#x}: {len(self.ram)} accesses; table: {self.table_reads} reads - "
                + ", ".join(f"{n} by {name}" for name, n in by.items()) + f", {sum(self.strangers().values())} by other code"
                + ("".join(f" [{pc:#x}: {n}]" for pc, n in list(self.strangers().items())[:6])))


def run(new, ref, seed, steps, strips=False, explore=False, watch=False, say=print, out_dir=None):
    w = []

    def start(p):
        start_check(p)
        if watch:
            w.append(Watch(p.a))

    def each_step(p):
        bad = freed_ram_is_zero(p)
        if w and w[0].ram:
            bad.append("ACCESS TO THE FREED RAM on A: " + ", ".join(f"pc {pc:#x} {'write' if acc & 1 or acc == 17 else 'access'} {addr:#x}" for pc, acc, addr, _ in w[0].ram[:4]))
        if w and w[0].strangers():
            bad.append("TABLE READ BY OTHER CODE on A: " + ", ".join(f"{pc:#x}" for pc in list(w[0].strangers())[:6]))
        return bad
    c = fuzz5.run(new, ref, seed, steps, strips=strips, explore=explore, say=say, out_dir=out_dir, pair=Pair, expected=EXPECTED,
                  patch_expected=[], start=start, each_step=each_step)
    c["watch"] = w[0].summary() if w else ""
    c["table_reads"] = w[0].table_reads if w else 0
    return c


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--steps", type=int, default=200)
    ap.add_argument("--strips", action="store_true", help="both machines start with Screen memory = Strips")
    ap.add_argument("--watch", action="store_true", help="hook every access to the freed RAM and every read of the table on A")
    ap.add_argument("--new", default=NEW)
    ap.add_argument("--ref", default=REF)
    ap.add_argument("--out", default=None, help="folder for the log and for pictures of differences")
    ap.add_argument("--explore", action="store_true", help="go on after a difference; list every RAM range that differed")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()
    log = None
    if args.out:
        os.makedirs(args.out, exist_ok=True)
        log = open(os.path.join(args.out, f"fuzz5b_seed{args.seed}{'_strips' if args.strips else ''}{'_watch' if args.watch else ''}.log"),
                   "w", encoding="utf-8")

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
    c = run(args.new, args.ref, args.seed, args.steps, strips=args.strips, explore=args.explore, watch=args.watch, say=say, out_dir=args.out)
    say(f"build number: {len(c['digits'])} places in A's flash made the reference's ({', '.join(f'{a:#x}' for a in c['digits'])})")
    if args.explore or c["ram_ranges"]:
        say("RAM ranges outside the list that differed at the end of a step (first step, what it was):")
        for k, (i, what) in c["ram_ranges"].items():
            say(f"  {k}  step {i}: {what}")
    if c["watch"]:
        say("watched on A, all steps: " + c["watch"])
    say(fuzz5.summary(args.seed, args.strips, c) + "; the freed RAM was zero after every step")
    return 1 if c["bad"] else 0


if __name__ == "__main__":
    sys.exit(main())
