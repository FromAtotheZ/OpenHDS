"""Deepest stack chains of the patch: python tools/stack_check.py [limit, default 520] [--target NAME]

Compiles fw/*.c with -fstack-usage -fcallgraph-info=su and walks the call graph from every entry
point the firmware calls (hooks, menu handlers, SCPI handlers). Calls through pointers are added
by hand: the callback of each fifo_read / fifo_read2 / pkt_emit call is read from its call site,
the slicer's inner feeds from the `sc.inner = ...` lines, the list menu's callbacks from
DECODE_MENU, from the LISTS of fw/scope_lists.c and from MM_MENU of fw/meter.c. Firmware routines called by address are not in the graph. The stock stack is 1024
bytes for everything (analysis/NOTES.md), so the patch keeps every chain at or below the limit.
The stock stack of each target (STOCK_STACK): 1024 bytes on a05 (read), a08 (taken as a05's) and c06 (read from its
start-up, analysis/firmware_compare/c06_tools_port.md: OWON's V6.1.0 on the 1 MB / 96 KB board). The limit is the
patch's share of it and stays 520 while the stack is 1024; for another stack the default limit is scaled and said.
"""
import glob
import os
import re
import sys
import tempfile

import build_patch as bp

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ARGS = [a for a in sys.argv[1:] if a != "--target" and (sys.argv.index(a) == 0 or sys.argv[sys.argv.index(a) - 1] != "--target")]
# the stock stack of each target: (bytes, how it is known). The stack is the last thing of the zero-initialised RAM, below
# the initial stack pointer (vector 0); Keil's microlib start-up names no stack size, so it is the distance from the
# highest object the stock code names to the SP.
STOCK_STACK = {
    "a05": (0x400, "read: the highest .bss object ends at 0x2000F9E8, 0x400 below the SP 0x2000FDE8 (analysis/memory_reclaim.md 2)"),
    "a07": (0x400, "read: highest .bss object ends at 0x2000FA48 (a05 + 0x60), 0x400 below SP 0x2000FE48; Auto reaches 972 B in emu"),
    "a08": (0x400, "taken as a05's (SP 0x2000FED0; not derived: analysis/emu_a08/README.md STACK_LO)"),
    "c06": (0x400, "read: microlib start-up, no heap; the highest object the code names, a 16-byte sprintf buffer at "
                   "0x20017BB8 (V6 0x08049D5A), ends 0x400 below the SP 0x20017FC8; the Auto key reaches 972 bytes of it "
                   "in the emulator, as on a05 (analysis/firmware_compare/c06_tools_port.md)"),
    "c11": (0x400, "INFERRED as c06: microlib start-up, no heap; the highest object the code names, the Wave Calc text "
                   "0x20017BE8 (sprintf at 0x08049C90), ends 0x400 below the SP 0x20017FF8 if it has 16 bytes; in the emulator "
                   "the stock program reached 776 bytes, the patched one 832 (analysis/firmware_compare/c11_port.md)"),
    "o07": (0x400, "read: the zero-initialised RAM ends at the SP 0x2000FF48 (region table 0x08075ECC); the highest object the code "
                   "names, 0x2000FB30, ends 0x400 below it, as on a05"),
}
TARGET_NAME = sys.argv[sys.argv.index("--target") + 1] if "--target" in sys.argv else bp.targets.DEFAULT
STACK, STACK_HOW = STOCK_STACK.get(TARGET_NAME) or getattr(bp.targets.load(TARGET_NAME), "STOCK_STACK", (None, "not known: add the target to STOCK_STACK"))
LIMIT = int(ARGS[0]) if ARGS else (520 if STACK in (None, 0x400) else 520 * STACK // 0x400)
SU = tempfile.mkdtemp(prefix="stack_check_")
os.chdir(ROOT)                                    # the .ci files then name sources as fw/x.c
if "--target" in sys.argv:                        # the stock image the sources are compiled for (tools/targets; default a05)
    bp.select(TARGET_NAME)
    print(f"target {TARGET_NAME}: stock stack {STACK} bytes ({STACK_HOW}); limit {LIMIT}")
bp.write_target_header(SU)                        # fw_target.h, which fw/fw_port.h includes
for name in ("decode_ui", "decoder", "packets", "proto", "menu", "reboot", "analyze", "theme", "scope_lists", "strips", "wave_csv", "meter", "sensor"):
    flags = bp.CFLAGS + bp.FPU_FLAGS if name in ("analyze", "wave_csv", "sensor") else bp.CFLAGS
    bp.run(bp.tool("gcc"), *flags, "-DBUILD_ID=1", "-I", SU, "-fstack-usage", "-fcallgraph-info=su",
           "-c", f"fw/{name}.c", "-o", os.path.join(SU, name + ".o"))
SLICE_INNER = sorted(set(re.findall(r"\.inner = (\w+);", open("fw/decode_ui.c", encoding="utf-8").read())))
sites = {}
RECURSION_FRAMES = 10                 # put_num / put_uint: one frame per decimal digit
size, edges, indirect = {}, {}, set()


def bare(title):
    return title.split(':')[-1]


for path in glob.glob(os.path.join(SU, '*.ci')):
    text = open(path, encoding='utf-8', errors='replace').read()
    for m in re.finditer(r'node: \{ title: "([^"]+)" label: "([^"]*)"', text):
        name = bare(m.group(1))
        b = re.search(r'(\d+) bytes', m.group(2))
        if b:
            size[name] = max(size.get(name, 0), int(b.group(1)))
    for m in re.finditer(r'edge: \{ sourcename: "([^"]+)" targetname: "([^"]+)" label: "([^"]+)"', text):
        a, b = bare(m.group(1)), bare(m.group(2))
        if b == '__indirect_call':
            indirect.add(a)
            continue
        if b in ('fifo_read', 'fifo_read2', 'pkt_emit'):   # the callback is the call's argument
            f, line = m.group(3).split(':')[:2]
            src = open(os.path.join(ROOT, f), encoding='utf-8').read().splitlines()[int(line) - 1]
            arg = re.search(b + r'\((.*)\)', src).group(1).split(',')
            cb = arg[-1].strip() if b == 'pkt_emit' else arg[-2].strip()
            sites.setdefault(b, set()).add(cb)
            b = f'{b}#{cb}'
        edges.setdefault(a, set()).add(b)

SM_LISTS = ['trig', 'ch', 'hori', 'meas', 'item', 'save', 'refs', 'sys', 'about', 'svc']    # the lists of fw/scope_lists.c (LISTS)
SM_VALUE = [f'{n}_value' for n in SM_LISTS]
SM_LABEL_VALUE = [f'{n}_label' for n in SM_LISTS] + SM_VALUE
SM_CHANGE = [f'{n}_change' for n in SM_LISTS[:8]] + ['no_change']    # About and Service: nothing to change
CALLBACKS = {
    'menu_draw': ['row_label', 'row_text', 'plog_label', 'plog_value', 'mm_row_label', 'mm_row_value'] + SM_LABEL_VALUE,
    'menu_key': ['row_change', 'plog_change'] + SM_CHANGE,          # (meter.c moves through its list itself: no pointer call)
    'sm_list_key': SM_CHANGE,                       # left / right: sm_def(id)->change
    'row_kind': SM_VALUE,                           # ... after a look at the row: sm_def(id)->value
    'feed_slice': SLICE_INNER,                      # `sc.inner = ...` in decode_ui.c
    'rows_report': ['row_label', 'row_text', 'mm_row_label', 'mm_row_value'] + SM_LABEL_VALUE,   # `:DECode? R`: every list but Service
}
# c06 (OWON's V6.1.0): fw/meter.c's lists are not built for it (the end of meter.c): its METER list's callbacks are not
# there, and its one-row stand-in list (mc_label / mc_value) is what `:DECode? R` and the list engine may call instead
if TARGET_NAME == "c06":
    for a in ('menu_draw', 'rows_report'):
        CALLBACKS[a] = [b for b in CALLBACKS[a] if b not in ('mm_row_label', 'mm_row_value')] + ['mc_label', 'mc_value']
def subtree(name, seen=()):
    """A function's own frame plus the deepest chain of direct calls below it."""
    if name in seen:
        return 0
    return size.get(name, 0) + max([subtree(c, seen + (name,)) for c in edges.get(name, ())] or [0])


# pkt_emit's put() is reached through packets.c's small writers: charge the put, with what it
# calls (reply_putc -> reply_flush), to pkt_emit itself
PUT_COST = {'fw_uart0_putc': 0}
for fn, cbs in sites.items():
    for cb in cbs:
        v = f'{fn}#{cb}'
        size[v] = size[fn]
        edges[v] = set(edges.get(fn, ()))
        if fn == 'pkt_emit':
            size[v] += PUT_COST[cb] if cb in PUT_COST else subtree(cb)
        else:
            assert cb in size, cb
            edges[v].add(cb)
for a, bs in CALLBACKS.items():
    for name in [n for n in size if n == a or n.startswith(a + '.')] or [a]:    # (also a copy gcc made: rows_report.constprop.0)
        for b in bs:
            assert b in size, b
            edges.setdefault(name, set()).add(b)

memo = {}


def depth(name, path=()):
    if name in path:                                # recursion: handled by the caller's frame count
        return 0, []
    if name in memo:
        return memo[name]
    own = size.get(name, 0)
    if name in edges.get(name, ()):
        own *= RECURSION_FRAMES
    best, chain = 0, []
    for callee in sorted(edges.get(name, ())):
        if callee == name:
            continue
        d, c = depth(callee, path + (name,))
        if d > best:
            best, chain = d, c
    memo[name] = (own + best, [f'{name}({own})'] + chain)
    return memo[name]


# render_hook is assembly (fw/strip_pixel.S) and has no frame: its two C calls are roots of their own
roots = ['decode_task', 'overlay_flush', 'strip_poll', 'strip_step', 'meter_render', 'csv_hook', 'key_hook', 'dmm_key_hook', 'scpi_decode', 'scpi_memory', 'scpi_snap',
         'decode_menu_enter', 'decode_menu_label', 'decode_menu_key',
         'save_menu_enter', 'save_menu_label', 'save_menu_key']
missing = [r for r in roots if r not in size]
print('callbacks by call site:', {k: sorted(v) for k, v in sites.items()})
print('functions with pointer calls:', ' '.join(sorted(indirect)))
if missing:
    print('MISSING ROOTS', missing)
worst = 0
for r in roots:
    if r in size:
        d, c = depth(r)
        worst = max(worst, d)
        print(f'{d:4d}  {" > ".join(c)}')
print(f'worst {worst} bytes, limit {LIMIT}')
sys.exit(worst > LIMIT or bool(missing))
